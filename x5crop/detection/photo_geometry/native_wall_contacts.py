"""Resolve duplicate protection of scene cells across a measured through wall."""

from dataclasses import dataclass, replace

from scipy.ndimage import minimum_filter1d

from ...domain import FiniteInterval
from .native_compartment_work import NativeCompartmentStage as Stage


@dataclass(frozen=True, slots=True)
class WallContactDivision:
    """A full-width material path between two groups of one-sided contacts.

    The open components' entire intervening interval is kept by BOTH photos.
    Neither a scene vote nor a measurement of the actual aperture is produced.
    """
    ordinal: int
    first: int
    past: int
    guard: int
    shared: FiniteInterval

    def __post_init__(self):
        if (any(type(x) is not int or x <= 0 for x in (self.ordinal, self.first, self.past, self.guard))
                or not isinstance(self.shared, FiniteInterval)
                or self.past - self.first < self.guard
                or self.shared.width < 2*self.guard + 1
                or min(self.past-.5, self.shared.maximum) - max(self.first-.5, self.shared.minimum) < self.guard):
            raise ValueError("wall contacts lack a guarded interval between open components")


def _inventory_size(scene, partition, witnesses):
    return (len(partition.compartments)+len(scene.measured_indices)+len(scene.geometry.unassigned)
            +len(partition.unassigned)+len(witnesses))


def contact_replay_work(scan, divider):
    from .native_seam_coverage import seam_replay_work

    seam = seam_replay_work(scan, divider)
    if not scan.contact_divisions:
        return seam
    return seam+8192+256*_inventory_size(divider.connected_optical.bounded_scene_read, divider.partition,
                                         divider.roles.original_witnesses)


def registered_wall_cells(scan, scene, partition, witnesses, partial):
    """Recover both cells' exact positions in the original and retained inventories."""
    raw = scene.geometry.compartments
    if (len(scene.shared_wall_cells) != len(partition.unassigned)
            or len(raw) != len(partition.compartments) or len(raw) != len(scan.intervals)
            or len(scene.measured_indices) != len(scene.original_medians) or not 1 <= partial < len(raw)):
        return None
    hits = {p.witness_index: p.intersected_ordinals for p in scene.geometry.unassigned}
    boxes = {i: row[0] for i, row in zip(scene.measured_indices, scene.original_medians, strict=True)}
    if (len(hits) != len(scene.geometry.unassigned) or len(boxes) != len(scene.measured_indices)
            or len({i for i, _ in scene.shared_wall_cells}) != len(scene.shared_wall_cells)
            or len({item.witness_index for item in partition.unassigned}) != len(partition.unassigned)):
        return None
    result = []
    for (index, k), item in zip(scene.shared_wall_cells, partition.unassigned, strict=True):
        if (not 1 <= k < len(raw) or hits.get(index) != item.intersected_ordinals
                or not 0 <= item.witness_index < len(witnesses)):
            return None
        box = witnesses[item.witness_index][0]
        allowed = ((k, k+1),) if k == partial else ((k,), (k+1,))
        if box != boxes.get(index) or item.intersected_ordinals not in allowed:
            return None
        result.append((k, item, box))
    return result


def _candidates(scan, scene, partition, witnesses, partial, kernels):
    local, _, guard = kernels
    groups = {}
    raw = scene.geometry.compartments
    for k, item, box in registered_wall_cells(scan, scene, partition, witnesses, partial) or ():
        if k == partial:
            continue
        groups.setdefault(k, ([], []))[item.intersected_ordinals[0]-k].append(box)
    result = []
    for k in range(1, len(raw)):
        left, right = groups.get(k, ((), ()))
        if not left or not right:
            continue
        low = raw[k-1].source_normal_extent_px.maximum
        high = raw[k].source_normal_extent_px.minimum
        end = max(b.bottom for b in left)
        start = min(b.top for b in right)
        first, past = end+guard, start-guard
        # A cell may touch material. It cannot cross either extreme of the
        # original open components or supply the intervening material path.
        if (end-.5 > low or start-.5 < high or past-first < local or high-low < 2*guard+1
                or min(past-.5, high)-max(first-.5, low) < guard):
            continue
        a, b = (part.source_normal_extent_px for part in partition.compartments[k-1:k+1])
        if (a.maximum != max(box.bottom for box in right)-.5 or b.minimum != min(box.top for box in left)-.5
                or (a.maximum, b.minimum) != (scan.intervals[k-1][0].maximum, scan.intervals[k][0].minimum)
                or any(raw[i].ordinal != i+1 or partition.compartments[i].ordinal != i+1 for i in (k-1, k))):
            continue
        result.append((WallContactDivision(k, first, past, guard, FiniteInterval(low, high)), left+right))
    return tuple(result)


def measure_wall_contacts(read, walls, scene, partition, witnesses, partial, kernels, template, work):
    """Inspect already acquired masks, never extend them or take another pixel reading."""
    from .native_exterior_strip import _through

    if (read is None or read.protection is None or not witnesses or not scene.shared_wall_cells
            or len(walls)+2 != len(partition.compartments)):
        return read
    scan = read.protection
    count = _inventory_size(scene, partition, witnesses)
    keep = 4096+512*len(walls)
    visits, memory = 8192+256*count, keep+32768+1024*count
    if visits > work.remaining_visits or memory > work.remaining_bytes:
        return read
    work.reserve(Stage.APERTURE_COMPONENTS, visits, memory, retain=keep)
    candidates = _candidates(scan, scene, partition, witnesses, partial, kernels)
    if not candidates:
        return read
    areas = [(c.past-c.first)*scan.source_shape[1] for c, _ in candidates]
    visits, memory = 8192+64*sum(areas), 65536+1024*count+48*max(areas)
    if visits > work.remaining_visits or memory > work.remaining_bytes:
        return read
    work.reserve(Stage.APERTURE_COMPONENTS, visits, memory)
    cuts = []
    for c, boxes in candidates:
        wall = walls[c.ordinal-1-int(c.ordinal > partial)]
        begin, end = wall.original_stock_columns
        if (not 0 <= begin < end <= scan.source_shape[1] or wall.material.shape[1] != scan.source_shape[1]
                or not wall.first <= c.first < c.past <= wall.first+len(wall.material)
                or any(not begin <= b.left < b.right <= end for b in boxes)):
            continue
        material = wall.material[c.first-wall.first:c.past-wall.first]
        # Use the unfilled, four-connected component from one scanner rail to
        # the other. Every step must carry a genuine longitudinal kernel.
        component = _through(material)
        if component is None:
            continue
        thick = minimum_filter1d(component, c.guard, axis=0, mode="constant", cval=0)
        if _through(thick) is not None:
            cuts.append(c)
    if not cuts:
        return read
    measured = replace(scan, contact_divisions=tuple(cuts))
    if any(x.width < template.frame_width_px.minimum for x, _ in output_intervals(measured)):
        return read
    return replace(read, protection=measured)


def validate_divisions(scan, partial):
    if scan.visible_seam is not None:
        scan.visible_seam.validate(scan, partial)
    if not isinstance(scan.contact_divisions, tuple):
        raise ValueError("wall divisions require an immutable inventory")
    previous = 0
    for cut in scan.contact_divisions:
        if not isinstance(cut, WallContactDivision):
            raise ValueError("invalid wall division")
        k = cut.ordinal
        if (not previous < k < len(scan.intervals) or k == partial
                or not scan.intervals[k][0].minimum < cut.shared.minimum < cut.shared.maximum
                < scan.intervals[k-1][0].maximum):
            raise ValueError("wall division lost its original overlap or touched the unresolved seam")
        previous = k


def output_intervals(scan):
    """Keep the original registration and Grid bounds intact. Change only duplicate contact padding."""
    divisions = getattr(scan, "contact_divisions", ())
    seam = getattr(scan, "visible_seam", None)
    if seam is not None:
        divisions = (*divisions, seam)
    if not divisions:
        return scan.intervals
    bounds = list(scan.intervals)
    for cut in divisions:
        k = cut.ordinal
        (left, a), (right, b) = bounds[k-1:k+1]
        bounds[k-1] = FiniteInterval(left.minimum, cut.shared.maximum), a
        bounds[k] = FiniteInterval(cut.shared.minimum, right.maximum), b
    return tuple(bounds)


def divided_contacts(scan, divider, stock):
    """Bind every division to this exact stock, seam and original witness inventory."""
    if not scan.contact_divisions:
        return frozenset()
    candidates = _candidates(scan, divider.connected_optical.bounded_scene_read, divider.partition,
                             divider.roles.original_witnesses, stock.gap.ordinal, stock.kernels)
    allowed = {c.ordinal: c for c, _ in candidates}
    if any(allowed.get(c.ordinal) != c for c in scan.contact_divisions):
        raise ValueError("through wall does not match original scene contacts")
    return frozenset(c.ordinal for c in scan.contact_divisions)
