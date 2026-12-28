"""A through scan from an opaque leader to the last measured film/exterior interface."""

from dataclasses import dataclass
import math

import numpy as np

from ...domain import FiniteInterval, ObservationId
from .model import BoundaryAxis, BoundaryEvidenceState, BoundaryRole, NATIVE_CODE, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC
from .native_aperture_rim import rim_contact_regions
from .native_clipped_optical_ordinals import _read_rgb, _rgb_bytes
from .native_compartment_work import NativeCompartmentStage as Stage
from .native_exterior_contrast import outward_stock_contacts
from .native_optical_compartments import optical_compartment_rail_plan
from .native_optical_exterior import (
    _signed_cuts, connected_rail_ranges, decode_optical_prefixes, read_optical_prefixes, replay_optical_signed_cuts,
)
from .native_scan_sections import ConnectedRailCells, ScanSection, scan_sections
from .native_separated_coverage import FullScanProtection
from .observation_types import BoundaryEdgeMeasurementBasis


@dataclass(frozen=True, slots=True)
class StripAperture:
    ordinal: int
    length: FiniteInterval
    guaranteed: FiniteInterval
    supported_edges: tuple[tuple[ObservationId, tuple[int, ...]], ...]


@dataclass(frozen=True, slots=True)
class StripScanProtection(FullScanProtection):
    source_id: str
    lane_id: str
    width_axis: BoundaryAxis
    source_shape: tuple[int, int]
    intervals: tuple[tuple[FiniteInterval, FiniteInterval], ...]
    terminals: tuple[ObservationId, ObservationId]
    bands: tuple[ObservationId, ...]
    height_ids: tuple[ObservationId, ObservationId]
    height: FiniteInterval
    apertures: tuple[StripAperture, ...]
    guard: int

    def __post_init__(self):
        length, width = self.source_shape
        if (not self.source_id or not self.lane_id or self.guard <= 0 or len(self.intervals) < 3
                or len(self.terminals) != 2 or len(self.height_ids) != 2 or len(set(self.terminals+self.height_ids)) != 4
                or self.height.minimum <= 0 or not self.apertures or len(self.bands)+1 != len(self.intervals)
                or len(set(self.bands)) != len(self.bands)
                or any(not -.5 < x.minimum < x.maximum < length-.5
                       or not -.5 < y.minimum < y.maximum < width-.5 or y != self.intervals[0][1]
                       for x, y in self.intervals)
                or any(not x.minimum < y.minimum or not x.maximum < y.maximum
                       for (x, _), (y, _) in zip(self.intervals, self.intervals[1:]))
                or any(not 1 < a.ordinal < len(self.intervals) or a.guaranteed.width <= 0
                       or not self.intervals[0][1].minimum <= a.guaranteed.minimum
                       < a.guaranteed.maximum <= self.intervals[0][1].maximum for a in self.apertures)):
            raise ValueError("ordered scan lost its complete measured field, terminals or aperture")


@dataclass(frozen=True, slots=True)
class StripScanRead:
    rail_blocks: tuple[tuple[str, ...], ...]
    tail_ranges_hex: str = ""
    tail_traces_hex: str = ""
    leader_hex: str = ""
    entry_hex: str = ""
    prefixes: tuple[tuple[str, ...], ...] = ()
    protection: StripScanProtection | None = None
    sections: tuple[ScanSection | None, ...] = ()


def _anchored_rails(pixels, plan, first, walls, saved):
    groups, masks = [], []
    for i, rows in enumerate(plan.row_counts):
        masks.append(np.zeros((rows, plan.cell_count), dtype=bool))
        if pixels is None:
            blocks = saved.rail_blocks[i]
            mask = replay_optical_signed_cuts(blocks, plan, rows, cell_count=plan.cell_count-first)
        else:
            blocks = []
            mask = _signed_cuts(pixels[::-1] if i else pixels, plan, rows, observed_medians=blocks,
                                cell_interval=(first, plan.cell_count))
        masks[-1][:, first:] = mask
        groups.append(tuple(blocks))
    anchors = tuple((w.support, w.sides) for w in walls[1:])
    result = connected_rail_ranges(plan, masks, additional_anchors=anchors)
    if result is None:
        return tuple(groups), None
    (_, last), cuts = result
    # Both rails must reach every cell from the opaque barrier to the same terminal.
    if last < first+1 or any(np.any(c[first+1:last+1] >= rows) for c, rows in zip(cuts, plan.row_counts, strict=True)):
        return tuple(groups), None
    stride = plan.cell_stride
    return tuple(groups), ConnectedRailCells((first+1)*stride, (last+1)*stride, stride, cuts)


def _terminal(edges, role, traces, bounds):
    eligible = [e for e in edges if e.qualified_anchor_roles == (role,)
                and e.measurement_basis == BoundaryEdgeMeasurementBasis.DIRECT_TRACE and e.polarity == 1
                and e.evidence_state == BoundaryEvidenceState.SUPPORT and e.sequence_connection_constraint is None
                and e.physical_line_region is not None and e.trace_coordinates_px == traces
                and bounds.contains(e.canonical_position_px)]
    return eligible[0] if len(eligible) == 1 else None


def _black_bridge(leader, blank, kernels):
    local, broad, gap = kernels
    opaque = ~leader.any(axis=(0, 2))
    if not opaque[blank.left:blank.right].all():
        return None
    limits = []
    for i, raw in enumerate((leader, leader[:, ::-1])):
        length = blank.left if not i else len(opaque)-blank.right
        mask = opaque if not i else opaque[::-1]
        light = np.flatnonzero(~mask[:length])
        if not light.size:
            return None
        start = int(light[-1])+1
        for k in (local, broad):
            radius = (k-1)//2
            center = broad//2
            ray = np.median(raw[center-radius:center+radius+1, :length], axis=0).astype(np.int32)
            depths = length-outward_stock_contacts(ray[::-1], *kernels)
            if not np.any(np.abs(depths-start) <= gap):
                return None
        limits.append(start)
    return limits[0], len(opaque)-limits[1]


def _entry_attached(entry, low, high, start, edge, kernels):
    _, broad, gap = kernels
    rows = entry[:, low:high]
    active = rows.any(axis=2)
    arrival = active.argmax(axis=0)
    if (not active.any(axis=0).all() or arrival.min() < gap or arrival.max()+gap+broad > len(entry)
            or np.any(np.abs(np.diff(arrival)) > gap)):
        return False
    # Every original row, including the unsupported ends beyond the registered rays.
    region = edge.physical_line_region
    for i, value in enumerate(arrival):
        span = region.project(low+i)
        if not span.minimum <= start+value-.5 <= start+value+.5 <= span.maximum:
            return False
    after = rows[arrival[:, None]+gap+np.arange(broad), np.arange(len(arrival))[:, None]]
    return bool(np.all(after > NATIVE_CODE))


def _exit_attached(limits, rays, floor, ceiling, first, traces, edge, kernels):
    local, broad, gap = kernels
    if np.any(limits[:, 0] > limits[:, 1]):
        return None
    outside = np.all((limits[:, 0] >= floor) & (limits[:, 1] <= ceiling), axis=1)
    inside = np.flatnonzero(~outside)
    if not inside.size or inside[-1] >= 2*broad or len(outside)-1-inside[-1] < local:
        return None
    if np.any((rays[-len(limits):] < limits[:, :1]) | (rays[-len(limits):] > limits[:, 1:])):
        return None
    for i, trace in enumerate(traces):
        rgb = rays[:, i]
        hits = np.flatnonzero(np.any((rgb < floor) | (rgb > ceiling), axis=1))
        if not hits.size or hits[-1] < broad+gap:
            return None
        last = int(hits[-1])
        span = edge.physical_line_region.project(trace)
        position = first+last
        patch = rgb[last-gap-broad+1:last-gap+1].astype(np.int32)
        if (not span.minimum <= position-.5 <= position+.5 <= span.maximum
                or not np.all(patch > NATIVE_CODE) or not np.all(patch+NATIVE_CODE < floor)):
            return None
    return int(inside[-1])+1


def _cell_apertures(rim, parts, shape, gap, edges, raw):
    result = []
    tilt = math.ceil(shape[1]*math.tan(math.radians(SPEC.maximum_measurable_line_angle_degrees)))
    for attempt in rim.attempts:
        if attempt.measured_height_px is None:
            continue
        i = attempt.physical_ordinal
        x = parts[i-1].source_normal_extent_px
        span = FiniteInterval(x.minimum-tilt-gap, x.maximum+tilt+gap)
        rays = tuple(sorted(attempt.original_rays+attempt.supplemental_rays, key=lambda r: r.trace))
        regions = rim_contact_regions(rays, gap)
        if regions is None:
            continue
        # Intersect only guaranteed interiors. Do not localize a new boundary
        # or use this interval to crop the exterior envelope.
        top, bottom = regions
        ends = span.minimum, span.maximum
        a = max(top.project(x).maximum for x in ends)
        b = min(bottom.project(x).minimum for x in ends)
        if a >= b:
            continue
        supported = []
        for edge in edges:
            if (not span.contains(edge.canonical_position_px) or edge.physical_line_region is None
                    or edge.sequence_connection_constraint is not None or not edge.transition_ids
                    or edge.measurement_basis != BoundaryEdgeMeasurementBasis.DIRECT_TRACE
                    or edge.evidence_state != BoundaryEvidenceState.SUPPORT):
                continue
            for identity, t in zip(edge.transition_ids, edge.trace_coordinates_px, strict=True):
                original = raw.get(identity)
                if (original is None or original.trace_coordinate_px != t or not a <= t-.5 < t+.5 <= b
                        or not span.minimum <= original.physical_position_interval_px.minimum
                        <= original.physical_position_interval_px.maximum <= span.maximum):
                    break
            else:
                supported.append((edge.observation_id, edge.trace_coordinates_px))
        result.append(StripAperture(i, span, FiniteInterval(a, b), tuple(supported)))
    return tuple(result)

def strip_background(walls):
    sides = [s for wall in walls for s in wall.sides]
    floor = tuple(map(int, np.min([s.outward_rgb_minimum for s in sides], axis=0)))
    ceiling = tuple(min(65535, int(v)+NATIVE_CODE) for v in np.max([s.outward_rgb_maximum for s in sides], axis=0))
    depth = tuple(min(w.sides[i].prefix_depth for w in walls) for i in range(2))
    return floor, ceiling, depth


def strip_prefixes(pixels, length, floor, ceiling, depth, begin, past, cuts, gap, saved_masks, *, profiles=None):
    groups, inset = [], []
    span = ((begin, past),)
    for i, n in enumerate(depth):
        if pixels is None:
            blocks = saved_masks[i]
            counts = decode_optical_prefixes(blocks, length, n, span)
        else:
            blocks = []
            counts = read_optical_prefixes(pixels, floor, ceiling, n, span, bool(i), observed_masks=blocks)
        groups.append(tuple(blocks))
        if profiles is not None:
            profiles.append(counts)
        inset.append(min(cuts[i], int(counts[begin:past].min()))-gap)
    return tuple(groups), tuple(inset)


def measure_strip_scan(source, shape, query, template, strip, texture, rim, partition, walls, edges, raw, kernels, work, saved):
    if (strip is None or template.direction != 1 or len(texture.strip_chains) != 2
            or rim is None or rim.measured_height_px is None or not walls
            or len(partition.compartments) != template.count or len(walls)+1 != template.count):
        return None
    length, width = shape
    local, broad, gap = kernels
    blank = strip.zero_rgb_region
    origin = blank.bottom-local-broad
    plan = optical_compartment_rail_plan(shape, query.boundary_axis, work.source_id, query.lane_id,
                                        strip.band_ids[0], walls, kernels)
    first = origin//plan.cell_stride-1
    traces = query.trace_positions_px
    terms = len(traces)
    rays = sum(len(a.original_rays)+len(a.supplemental_rays) for a in rim.attempts if a.measured_height_px)
    if (not 0 <= first < plan.cell_count-1 or not blank.top <= origin < blank.bottom
            or max(plan.row_counts) >= width or blank.bottom+3*broad >= walls[0].first):
        return None
    sites = sum(plan.row_counts)*(plan.cell_count-first)
    keep = 16384+12*sites+1024*(len(walls)+rays)+len(rim.attempts)*len(edges)*(128+16*terms)
    visits = (16384+(224+4*local)*sites+32*sum(plan.row_counts)*plan.cell_count
              +128*(len(edges)*(terms+1)*len(rim.attempts)+rays*rays+len(walls)))
    if not work.reserve(Stage.STOCK_OPTICAL_RAILS, visits,
                        keep+plan.temporary_byte_bound+80*plan.cell_count*sum(plan.row_counts), retain=keep):
        return None
    if source is None and saved is None:
        raise ValueError("missing signed strip rail scan")
    pixels = source.transpose(1, 0, 2) if source is not None else None
    rails, anchored = _anchored_rails(pixels, plan, first, walls, saved)
    read = StripScanRead(rails)
    if anchored is None:
        return read
    stop, cuts = anchored.past, anchored.minima(anchored.first, anchored.past)
    floor, ceiling, depth = strip_background(walls)
    tail = length-stop
    low = stop-plan.cell_stride
    if not (local <= tail <= plan.maximum_terminal_columns and walls[-1].first+len(walls[-1].material) < low
            and sum(depth) < width and min(depth) > broad):
        return read
    start = _terminal(edges, BoundaryRole.START, traces, FiniteInterval(blank.bottom, blank.bottom+3*broad))
    end = _terminal(edges, BoundaryRole.END, traces, FiniteInterval(low, length-.5))
    if start is None or end is None or start.observation_id != strip.leader_ids[1]:
        return read
    samples = terms*(length-low)
    sites = width*broad
    # Terminal rays use the same linear allowance as the interior scan.
    # Their complete column extrema are charged separately.
    visits = (16384+16*tail*width+128*samples+128*sites+32*3*sites+256*width
              +32*width*len(start.physical_line_region.vertices))
    keep = 16384+24*tail+12*(samples+4*sites)
    if not work.reserve(Stage.STOCK_OPTICAL_TERMINALS, visits,
                        keep+65536+256*(samples+sites)+64*tail, retain=keep):
        return read
    if source is None:
        limits = _read_rgb(saved.tail_ranges_hex, (tail, 2))
        last = _read_rgb(saved.tail_traces_hex, (length-low, terms))
        leader = _read_rgb(saved.leader_hex, (broad, width))
        entry = _read_rgb(saved.entry_hex, (3*broad, width))
    else:
        field = source[stop:]
        limits = np.stack((field.min(axis=1), field.max(axis=1)), axis=1)
        last = source[low:, traces]
        leader = source[origin:origin+broad]
        entry = source[blank.bottom:blank.bottom+3*broad]
    read = StripScanRead(rails, _rgb_bytes(limits), _rgb_bytes(last), _rgb_bytes(leader), _rgb_bytes(entry))
    extent = _black_bridge(leader, blank, kernels)
    residual = _exit_attached(limits, last, floor, ceiling, low, traces, end, kernels)
    if extent is None or residual is None or not _entry_attached(entry, *extent, blank.bottom, start, kernels):
        return read
    # Protect everything from the last verified full black column through
    # the last departure in ANY channel at ANY height. Include both fringes.
    begin = origin+broad-gap
    past = stop+residual+gap
    columns = past-begin
    sites = columns*sum(depth)
    keep = 16384+sites+64*columns
    visits = 8192+(10 if query.boundary_axis == BoundaryAxis.X else 16)*sites+64*length+512*len(walls)
    if not work.reserve(Stage.STOCK_OPTICAL_PREFIX, visits, keep+plan.temporary_byte_bound+64*length, retain=keep):
        return read
    profiles = []
    groups, inset = strip_prefixes(pixels, length, floor, ceiling, depth, begin, past, cuts, gap,
                                  None if saved is None else saved.prefixes, profiles=profiles)
    read = StripScanRead(rails, read.tail_ranges_hex, read.tail_traces_hex, read.leader_hex, read.entry_hex,
                         groups)
    if min(inset) <= 0 or sum(inset) >= width:
        return read
    normal = FiniteInterval(inset[0]-.5, width-.5-inset[1])
    if (normal.width < rim.measured_height_px.maximum or not normal.minimum < extent[0] < extent[1] < normal.maximum
            or any(start.physical_line_region.project(t).minimum <= begin-.5
                   for t in (normal.minimum, normal.maximum))):
        return read
    parts = partition.compartments
    apertures = _cell_apertures(rim, parts, shape, gap, edges, raw)
    if not apertures:
        return read
    intervals = []
    for i, part in enumerate(parts):
        x = part.source_normal_extent_px
        left = x.minimum-gap if i else begin-.5
        right = x.maximum+gap if i+1 < len(parts) else past-.5
        if not -.5 < left < right < length-.5 or right-left < template.frame_width_px.minimum:
            return read
        intervals.append((FiniteInterval(left, right), normal))
    protection = StripScanProtection(work.source_id, query.lane_id, query.boundary_axis, shape, tuple(intervals),
        (start.observation_id, end.observation_id), strip.band_ids, rim.observation_ids, rim.measured_height_px,
        apertures, gap)
    sections = scan_sections(work, template, shape, tuple(x for x, _ in intervals), profiles, gap, rails=anchored)
    return StripScanRead(rails, read.tail_ranges_hex, read.tail_traces_hex, read.leader_hex, read.entry_hex,
                         read.prefixes, protection, sections)
