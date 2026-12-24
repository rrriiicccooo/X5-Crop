"""Localize duplicate seam protection only after both scanner margins are measured."""

from dataclasses import dataclass, replace

from ...domain import FiniteInterval
from .native_compartment_work import NativeCompartmentStage as Stage
from .native_wall_contacts import output_intervals, registered_wall_cells


@dataclass(frozen=True, slots=True)
class VisibleSeam:
    ordinal: int
    projected: FiniteInterval
    shared: FiniteInterval

    def __post_init__(self):
        if (type(self.ordinal) is not int or self.ordinal < 1
                or not self.shared.minimum <= self.projected.minimum
                < self.projected.maximum <= self.shared.maximum):
            raise ValueError("both photos must keep the complete visible seam")

    def validate(self, scan, ordinal):
        (left, a), (right, b) = scan.intervals[ordinal-1:ordinal+1]
        if (self.ordinal != ordinal or a != b
                or not scan.shared.minimum <= self.projected.minimum < self.projected.maximum <= scan.shared.maximum
                or not right.minimum <= self.shared.minimum < self.shared.maximum <= left.maximum):
            raise ValueError("visible seam lost the measured pair, original envelope or scanner bounds")

    def preserve_adjacency(self, spans, phase):
        """A member's original interval can extend beyond the common optical measurement."""
        k = self.ordinal
        rows = phase.adjacency_continuity_observations
        if len(rows)+1 != len(spans) or k >= len(spans) or rows[k-1].relation_ordinal != k:
            return ()
        required = rows[k-1].required_interval_px
        result = list(spans)
        for i in (k-1, k):
            result[i] = FiniteInterval(min(spans[i].minimum, required.minimum),
                                       max(spans[i].maximum, required.maximum))
        return tuple(result)


def _cost(scene, partition, witnesses, gap):
    count = (len(scene.measured_indices)+len(scene.geometry.unassigned)+len(partition.unassigned)
             +len(witnesses)+len(partition.compartments))
    return (8192+256*count+256*gap.span_count*4,
            32768+1024*count+512*gap.span_count)


def seam_replay_work(scan, divider):
    if scan.visible_seam is None:
        return 0
    optical = divider.connected_optical
    return _cost(optical.bounded_scene_read, divider.partition, divider.roles.original_witnesses,
                 optical.tapered_stock.gap)[0]


def _single_sides(cells, gap, normal, guard, lo, hi):
    """Only cells extending beyond the visible seam can affect either crop.

    One projection over their full transverse hull per side encloses every
    local bound, including all intervening traces. Never infer a continuation.
    """
    contact = gap.closing
    single = {}
    if contact is None:
        return single
    first, last = contact.trace_extent
    for side in (0, 1):
        group = [(j, box) for j, box in cells if first <= box.left < box.right <= last+1
                 and (box.bottom-.5 > hi if side else box.top-.5 < lo)]
        if not group:
            continue
        local = gap.projected_extent(normal, min(b.left for _, b in group)-.5,
                                      max(b.right for _, b in group)-.5)
        for j, box in group:
            if (box.top-.5-guard > max(local.maximum, contact.material_extent.maximum) if side
                    else box.bottom-.5+guard < min(local.minimum, contact.material_extent.minimum)):
                single[j] = gap.ordinal+side
    return single


def _coverage(scan, scene, partition, witnesses, gap, kernels):
    k = gap.ordinal
    contacts = registered_wall_cells(scan, scene, partition, witnesses, k)
    if contacts is None:
        return None, {}
    normal = scan.source_shape[1]
    (left, a), (right, b) = scan.intervals[k-1:k+1]
    raw = scene.geometry.compartments
    if (a != b or scan.shared != gap.shared
            or any(raw[i].ordinal != i+1 or partition.compartments[i].ordinal != i+1 for i in (k-1, k))
            or raw[k-1].source_normal_extent_px.maximum != gap.shared.maximum
            or raw[k].source_normal_extent_px.minimum != gap.shared.minimum
            or not a.minimum <= gap.line_bounds[1][0]-.5 < gap.line_bounds[-2][0]+.5 <= a.maximum
            or not a.minimum <= gap.paired_bounds[0][0]-.5 < gap.paired_bounds[-1][0]+.5 <= a.maximum
            or gap.projected_extent(normal, -.5, normal-.5) != gap.shared):
        return None, {}
    projected = gap.projected_extent(normal, a.minimum, a.maximum)
    lo, hi = projected.minimum, projected.maximum
    if gap.closing is not None:
        contact = gap.closing
        first, last = contact.trace_extent
        if not a.minimum <= first-.5 < last+.5 <= a.maximum:
            return None, {}
        lo = min(lo, contact.material_extent.minimum)
        hi = max(hi, contact.material_extent.maximum)
    # Reconstruct exactly how the original seam was extended by the retained
    # cells. A remote extremum is not a local measurement of the other photo.
    old_lo, old_hi = gap.shared.minimum, gap.shared.maximum
    cells = []
    for wall, item, box in contacts:
        if wall != k:
            continue
        if not a.minimum <= box.left-.5 < box.right-.5 <= a.maximum:
            return None, {}
        old_lo, old_hi = min(old_lo, box.top-.5), max(old_hi, box.bottom-.5)
        cells.append((item.witness_index, box))
    single = _single_sides(cells, gap, normal, kernels[2], lo, hi)
    for j, box in cells:
        if j not in single:
            lo, hi = min(lo, box.top-.5), max(hi, box.bottom-.5)
    if ((old_lo, old_hi) != (right.minimum, left.maximum)
            or not old_lo <= lo < hi <= old_hi or (lo, hi) == (old_lo, old_hi)):
        return None, {}
    return VisibleSeam(k, projected, FiniteInterval(lo, hi)), single


def measure_visible_seam(read, scene, partition, witnesses, gap, kernels, template, work):
    if read is None or read.protection is None or not witnesses:
        return read
    cost, memory = _cost(scene, partition, witnesses, gap)
    if cost > work.remaining_visits or memory > work.remaining_bytes:
        return read
    work.reserve(Stage.APERTURE_COMPONENTS, cost, memory, retain=4096)
    scan = read.protection
    coverage, _ = _coverage(scan, scene, partition, witnesses, gap, kernels)
    if coverage is None:
        return read
    measured = replace(scan, visible_seam=coverage)
    if any(x.width < template.frame_width_px.minimum for x, _ in output_intervals(measured)):
        return read
    return replace(read, protection=measured)


def seam_sides(scan, divider, stock):
    if scan.visible_seam is None:
        return {}
    coverage, single = _coverage(scan, divider.connected_optical.bounded_scene_read, divider.partition,
                                 divider.roles.original_witnesses, stock.gap, stock.kernels)
    if coverage != scan.visible_seam:
        raise ValueError("visible seam changed original contacts or projection")
    return single
