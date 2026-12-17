"""Keep an unobserved slot distinct from a positive scene and its scanner boundary."""

from dataclasses import dataclass, replace
import math

import numpy as np

from ...domain import FiniteInterval, ObservationId
from .model import (
    BoundaryRole, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC, SPATIAL_SUPPORT_REGION_COUNT, spatial_support_region_index,
)
from .native_aperture_raster import _scene_candidate_cells
from .native_clipped_optical_ordinals import _read_rgb, _rgb_bytes
from .native_compartment_work import NativeCompartmentStage as Stage
from .native_film_material import _distance
from .native_guarded_scene_rays import GuardedSceneRay, _interior_scene_plan, _measure_scene_plan, separated_scene_rays
from .native_material_compartments import NativeMaterialCompartment, NativeMaterialPartition
from .native_stock_partition import _stock_trace_sampling, _twice_stripe_medians
from .native_stripe_face import _contacts, _join, _joint_contacts, registered_stripe_points, signed_stripe_edge
from .robust_line_fit import _clip_line_region


@dataclass(frozen=True, slots=True)
class ReservedStockPrefix:
    last_start_id: ObservationId
    channels: tuple[int, ...]
    contacts: tuple[tuple[int, int, FiniteInterval], ...]
    supplemental_medians: str
    last_start_px: FiniteInterval
    scan_limits: tuple[int, int]
    guard_px: int
    minimum_pitch_px: float
    scanner_exit_id: ObservationId
    scanner_rgb: str
    scene_rays: tuple[GuardedSceneRay, ...] = ()
    scanner_entry_px: FiniteInterval | None = None

    def __post_init__(self):
        if (not self.last_start_id or not self.scanner_exit_id or not self.scanner_rgb
                or self.scanner_exit_id == self.last_start_id
                or len(self.channels) < 2 or not set(self.channels) <= {0, 1, 2}
                or tuple(sorted(set(self.channels))) != self.channels
                or not self.contacts or any(not p.contains(x-.5) for _, x, p in self.contacts)
                or any(a[0] >= b[0] for a, b in zip(self.contacts, self.contacts[1:]))
                or not 0 < self.scan_limits[0] < self.last_start_px.minimum
                or self.last_start_px.maximum >= self.scan_limits[1]-.5
                or self.guard_px <= 0 or not math.isfinite(self.minimum_pitch_px) or self.minimum_pitch_px <= 0
                or self.next_start_minimum <= self.scan_limits[1]-.5+1e-7):
            raise ValueError('reserved prefix needs a registered last photo and measured scan end')

    @property
    def next_start_minimum(self):
        return self.last_start_px.minimum + self.minimum_pitch_px - self.guard_px


def _line_extent(region, contacts, radius, height):
    """The same raw line has to cross both edges of every measured stripe."""
    vertices = region.vertices
    for t, _, span in contacts:
        for y in (t-radius-.5, t+radius+.5):
            dy = y-region.reference_trace_px
            vertices = _clip_line_region(vertices, 1., dy, span.maximum)
            if not vertices:
                return None
            vertices = _clip_line_region(vertices, -1., -dy, -span.minimum)
            if not vertices:
                return None
    ends = [x + slope*(y-region.reference_trace_px) for x, slope in vertices for y in (-.5, height-.5)]
    return FiniteInterval(min(ends), max(ends))


def _complete_rows(source, traces, profile, first, past, radius, step, replay):
    block = profile[:, first:past].copy()
    missing = np.nonzero(block[:, :, 0] > 2*65535)
    n = len(missing[0])
    if source is not None:
        i = (first+missing[1])[:, None, None]*step + np.arange(step)[:, None]
        j = np.asarray(traces)[missing[0]][:, None, None]+np.arange(-radius, radius+1)
        extra = _twice_stripe_medians(source[i, j], n, step, 2*radius+1) if n else np.empty((0, 3), '<u4')
        encoded = extra.tobytes().hex()
    else:
        encoded = replay.supplemental_medians
        if len(encoded) != 24*n or encoded.strip('0123456789abcdef'):
            raise ValueError('terminal stock face lost its supplementary RGB samples')
        extra = np.frombuffer(bytes.fromhex(encoded), '<u4').reshape(n, 3)
        if np.any(extra > 2*65535):
            raise ValueError('invalid terminal stripe medians')
    block[missing] = extra
    return block*.5, encoded


def _scanner_exit(source, plan, traces, edges, hull, raw, registered, high, work, replay):
    """The signed stock-to-scanner transition must end at the measured full-column exterior."""
    short, broad, gap = plan.kernels
    first, past = high-broad, high+short
    cells = len(traces)*(past-first)
    keep = 4096 + cells*12
    if (short < 2 or gap <= 0 or first < 0 or past > plan.source_trace_length or short+gap >= broad
            or not work.reserve(Stage.STOCK_OPTICAL_TERMINALS,
                8192 + cells*(512+128*short+64*len(hull)) + 128*len(edges)*len(traces),
                keep+16384+256*cells+128*broad*(short+len(hull)), retain=keep)):
        return None
    colors = (source[first:past, traces] if source is not None
              else _read_rgb(replay.scanner_rgb, (past-first, len(traces))))
    floor = np.minimum(*(s.outward_rgb_minimum for s in plan.rails))
    exterior = np.all((colors >= floor) & (colors <= plan.exterior_rgb_maximum), axis=-1)
    sites = []
    for row, mask in zip(colors.transpose(1, 0, 2), exterior.T, strict=True):
        if not mask.any():
            return None
        cut = int(mask.argmax())
        if not short+gap <= cut <= broad or not mask[cut:].all():
            return None
        stock = row[cut-gap-short:cut-gap].astype(float)
        local = np.median(np.lib.stride_tricks.sliding_window_view(stock, short//2, axis=0), axis=-1)
        if (not np.all(stock < floor) or np.any(_distance(local, hull) > 0)
                or _distance(np.median(stock, axis=0, keepdims=True), hull)[0] > 0):
            return None
        sites.append(first+cut)
    hits = [edge for edge in edges if edge.trace_coordinates_px == traces
            and signed_stripe_edge(edge, raw, registered, traces, 1)
            and all(cut-gap-.5 <= raw[i].canonical_coordinate_px <= cut-.5
                    for i, cut in zip(edge.transition_ids, sites, strict=True))]
    if len(hits) != 1:
        return None
    return hits[0].observation_id, _rgb_bytes(colors)


def measure_reserved_prefix(source, shape, query, template, edges, raw, measurements, hull, wall,
                            profile, limits, plan, work, replay):
    """Use the last measured wall, never a proposed crop or count-derived end position."""
    sampling = _stock_trace_sampling(query, shape)
    if sampling is None or profile is None or template.direction != 1:
        return None
    radius, step, _ = sampling
    scale = query.boundary_axis_scale_px_per_mm.maximum
    short = SPEC.local_window_px(scale)
    small = math.ceil(short/step)
    broad = math.ceil(SPEC.broad_material_window_px(scale)/step)
    reach = math.ceil(template.gap_prior_px.maximum/step)
    first = wall.first//step
    past = (wall.first+len(wall.material))//step + reach+broad+small+2
    traces = query.trace_positions_px
    n = len(traces)
    if (not 0 < small < broad or not 0 <= first < past <= profile.shape[1]
            or any(a+2*radius >= b for a, b in zip(traces, traces[1:]))):
        return None
    sites = n*(past-first)
    vertices = sum(len(e.physical_line_region.vertices) for e in edges if e.physical_line_region is not None)
    inputs = sum(len(m.transitions) for m in measurements) + len(raw) + len(edges)
    keep = 16384 + 24*sites + 1024*n
    samples = step*(2*radius+1)
    visits = (16384 + sites*(256+64*samples+16*len(hull)) + 512*inputs
              + 2048*n*(small*broad + vertices + (len(edges)+1)*(4*n+1)))
    scratch = keep + 65536 + 128*sites*(samples+len(hull)+1) + 1024*(vertices+inputs)
    if not work.reserve(Stage.MATERIAL_FACE_SAMPLE, visits, scratch, retain=keep):
        return None
    rows, encoded = _complete_rows(source, traces, profile, first, past, radius, step, replay)
    mask = np.stack([_distance(row, hull) == 0 for row in rows])
    hits = _contacts(rows, mask, traces, first, wall, step, small, broad, False, reach)
    if len(hits) < 2:
        return None
    registered = registered_stripe_points(query, measurements)
    result = _join(hits, edges, raw, query, registered, radius, False, BoundaryRole.START, local=False)
    if result is None or len(result[1]) < 2:
        return None
    identity, channels = result
    edge = next(e for e in edges if e.observation_id == identity)
    if (edge.physical_line_region is None or edge.trace_coordinates_px != traces
            or not signed_stripe_edge(edge, raw, registered, traces, 1)):
        return None
    contacts = tuple(_joint_contacts(hits, channels))
    extent = _line_extent(edge.physical_line_region, contacts, radius, shape[1])
    guard = short//2 + step
    if (extent is None or extent.minimum <= wall.first+len(wall.material)-.5
            or extent.maximum >= limits[1]-.5
            or extent.minimum + template.pitch_px.minimum - guard <= limits[1]-.5+1e-7):
        return None
    scanner = _scanner_exit(source, plan, traces, edges, hull, raw, registered, limits[1], work, replay)
    if scanner is None or scanner[0] == identity:
        return None
    return ReservedStockPrefix(identity, channels, contacts, encoded, extent, limits, guard,
                               template.pitch_px.minimum, *scanner)


def prefix_compartments(partition, coverage):
    """No scene is asserted for the first slot. Leave its possible contact with the next photo open."""
    first, *rest = partition.compartments
    leading = FiniteInterval(-.5, coverage.intervals[0][0].maximum)
    entry = NativeMaterialCompartment(1, leading, tuple((t, leading) for t, _ in first.original_trace_bounds), ())
    def bound(value):
        return FiniteInterval(coverage.head_core[0]-.5, value.maximum)
    picture = replace(first, ordinal=2, source_normal_extent_px=bound(first.source_normal_extent_px),
        original_trace_bounds=tuple((t, bound(p)) for t, p in first.original_trace_bounds))
    return NativeMaterialPartition((entry, picture, *(replace(p, ordinal=p.ordinal+1) for p in rest)), ())


def measure_picture_extremes(source, shape, occupancy, query, stock, plan, geometry, first, work, replay):
    """Revisit the two ends of each independently located picture, never the unassigned prefix."""
    traces = query.trace_positions_px
    size = occupancy.occupied_cell_count
    scratch = 16384 + 1024*size + 16384*len(traces)*len(geometry.compartments)
    if not work.reserve(Stage.APERTURE_SCENES, 8192 + 256*size*(1+size.bit_length()+len(traces)), scratch):
        return ()
    cells = _scene_candidate_cells(occupancy, (), query, source_limits=(0, shape[0]))
    groups = {}
    for part in geometry.compartments:
        for index in part.witness_indices:
            parent, box = cells[index]
            if box.top < first:
                continue
            t = (box.left+box.right-1)//2
            region = spatial_support_region_index(traces, t)
            groups.setdefault((part.ordinal+1, region), []).append((box.top, t, index))
    probes = {}
    for (ordinal, region), group in groups.items():
        group.sort()
        # Give a partition edge a range of axial positions. A single
        # transverse row can otherwise occupy an entire sampling budget.
        distinct = {}
        for row in group:
            distinct.setdefault(row[0], row)
        rows = tuple(distinct.values())
        for _, t, i in (*rows[:len(traces)], *rows[-len(traces):]):
            parent, box = cells[i]
            probes[i] = (ordinal, t, parent, box, region)
    # Keep the established eighths schedule for the interior, too. These
    # cells test whether consecutive pictures could really be a single one.
    for ordinal, t, parent, box, region in _interior_scene_plan(geometry.compartments, cells, traces):
        if box.top >= first:
            probes[ordinal, t, box] = (ordinal+1, t, parent, box, region)
    exterior = tuple(side.outward_rgb_minimum for side in plan.rails)
    unique = tuple(dict.fromkeys(probes.values()))
    return _measure_scene_plan(source, query, unique, (stock,), exterior, work, scratch, replay)


def confirmed_picture_sequence(rays, template, shape, prefix, work):
    count = template.count-1
    # Include the new slot and relabelled compartments, with their per-trace intervals.
    keep = 8192 * (count+1)
    if not rays or not work.reserve(Stage.GUARDED_SCENE_RAYS, 8192 + 256*(len(rays)+count),
                                    keep + 1024*len(rays), retain=keep):
        return False
    confirmed = tuple(replace(r, ordinal=r.ordinal-1) for r in rays if r.separate_from_stock)
    if {(r.ordinal, r.region) for r in confirmed} != {
            (i, j) for i in range(1, count+1) for j in range(SPATIAL_SUPPORT_REGION_COUNT)}:
        return False
    guard = prefix.guard_px
    width = template.frame_width_px
    chain = separated_scene_rays(confirmed, count, width.maximum, shape[1], guard, reverse=True)
    if not chain:
        return False
    # The missing slot could straddle a stock crossing even when neither
    # adjacent compartment fits two photos. Bound the entire distance
    # between first and last photographed starts at a common reference.
    # Use only the first witness of a complete chain, never a proposed frame.
    slope = math.tan(math.radians(SPEC.maximum_measurable_line_angle_degrees))
    first_minimum = chain[0].cell.top - .5 - width.maximum - shape[1]*slope - guard
    return prefix.last_start_px.maximum + guard - first_minimum + 1e-7 < count * width.minimum
