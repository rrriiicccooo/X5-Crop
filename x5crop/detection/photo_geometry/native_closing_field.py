"""Measure a whole scan when a stock component ends inside the image."""

from dataclasses import dataclass
import math

import numpy as np

from ...domain import FiniteInterval, ObservationId
from .model import BoundaryAxis, NATIVE_CODE, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC
from .native_compartment_work import NativeCompartmentStage as Stage
from .native_paired_advance import ClosingAdvance
from .native_profile_scan import ProfileBorder, _border
from .native_scan_sections import ScanSection, scan_sections
from .native_profile_width import ProfileWidthRead, measure_profile_width
from .native_separated_coverage import FullScanProtection
from .native_seam_coverage import VisibleSeam
from .native_wall_contacts import WallContactDivision, validate_divisions
from .native_stock_partition import _stock_trace_sampling
from .native_strip_scan import strip_background
from .native_tapered_scan import _bonded, _connected_contact
from .template_frame_width import NativeCompartmentWidthEvidence


@dataclass(frozen=True, slots=True)
class ContinuedWallLimit:
    """A one-sided constraint on an entirely inferred photo, never a new anchor."""
    role_index: int
    face_id: ObservationId
    edge_id: ObservationId
    peer_id: ObservationId
    original: FiniteInterval
    reference: FiniteInterval
    core: FiniteInterval
    through_column: int
    guard: int

    def __post_init__(self):
        if (type(self.role_index) is not int or self.role_index < 1 or not self.role_index%2
                or type(self.guard) is not int or self.guard <= 0 or type(self.through_column) is not int
                or len({self.face_id, self.edge_id, self.peer_id}) != 3
                or not all(isinstance(k, ObservationId) for k in (self.face_id, self.edge_id, self.peer_id))
                or not self.original.contains(self.core.minimum)
                or not self.reference.minimum <= self.core.minimum <= self.reference.maximum
                or self.core.width < 2*self.guard
                or not self.limit < self.through_column-.5 < self.through_column+.5 <= self.core.maximum):
            raise ValueError("a continued end must precede an actual through column")

    @property
    def limit(self):
        return max(self.original.maximum, self.reference.maximum+self.guard)


def continued_limit(wall, continuation, first, last, normal, edge, peer, local, broad):
    """Require a solid stock rectangle on the reference and a through column inside the signed gap."""
    mid = (normal-1)*.5
    if (continuation.face_id is None or not continuation.role_index%2
            or (edge.observation_id, peer.observation_id) != (continuation.edge_id, continuation.partner_id)
            or (edge.polarity, peer.polarity) != (-1, 1) or not first < mid < last
            or edge.reference_trace_px != mid or peer.reference_trace_px != mid
            or edge.physical_line_region is None or edge.sequence_connection_constraint is not None
            or edge.effective_full_position_interval_px != edge.full_position_interval_px):
        return None
    a, b = math.floor(mid-broad/2), math.ceil(mid+broad/2)+1
    if not first <= a < b <= last:
        return None
    span = edge.full_position_interval_px
    inner = edge.physical_line_region.project(mid)
    other = peer.effective_full_position_interval_px
    complete = wall.material[:, first:last+1].all(axis=1)
    indices = np.flatnonzero(complete)+wall.first
    between = indices[(indices-.5 > max(span.maximum, inner.maximum+local//2)) & (indices+.5 < other.minimum)]
    if not len(between):
        return None
    column = int(between[0])
    # Retain the entire uninterrupted rectangle containing this actual column.
    intact = wall.material[:, a:b].all(axis=1)
    i = column-wall.first
    holes = np.flatnonzero(~intact)
    left = int(holes[holes < i].max(initial=-1))+1
    right = int(holes[holes > i].min(initial=len(intact)))
    bound = FiniteInterval(wall.first+left-.5, wall.first+right-.5)
    if (not left or right == len(intact) or not span.contains(bound.minimum) or not inner.contains(bound.minimum)
            or bound.width < local or not other.contains(bound.maximum)):
        return None
    return ContinuedWallLimit(continuation.role_index, continuation.face_id, edge.observation_id,
        peer.observation_id, span, inner, bound, column, local//2)


@dataclass(frozen=True, slots=True)
class ClosingFieldProtection(FullScanProtection):
    source_id: str
    lane_id: str
    width_axis: BoundaryAxis
    source_shape: tuple[int, int]
    intervals: tuple[tuple[FiniteInterval, FiniteInterval], ...]
    height_ids: tuple[ObservationId, ...]
    height: FiniteInterval
    measured: NativeCompartmentWidthEvidence
    advance: ClosingAdvance
    shared: FiniteInterval
    guard: int
    limits: tuple[ContinuedWallLimit, ...]
    cuts: tuple[tuple[int, float, float], ...]
    contact_divisions: tuple[WallContactDivision, ...] = ()
    visible_seam: VisibleSeam | None = None

    def __post_init__(self):
        length, normal = self.source_shape
        k = self.advance.slot
        validate_divisions(self, k+1)
        if (not self.source_id or not self.lane_id or type(self.guard) is not int or self.guard <= 0
                or not 4 <= k <= len(self.intervals)-3
                or not self.cuts or tuple(t for t, _, _ in self.cuts) != tuple(sorted({t for t, _, _ in self.cuts}))
                or any(type(t) is not int or not 0 <= t < length
                       or not self.intervals[0][1].minimum < lo < hi < self.intervals[0][1].maximum
                       for t, lo, hi in self.cuts)
                or tuple(v.role_index for v in self.limits) != tuple(sorted({v.role_index for v in self.limits}))
                or any(v.guard != self.guard or not 0 < v.role_index < 2*k for v in self.limits)
                or len(self.height_ids) != 2 or len(set(self.height_ids)) != 2
                or not 0 < self.height.minimum < self.height.maximum
                or (self.source_id, self.lane_id) != (self.measured.source_id, self.measured.lane_id)
                or not set(self.height_ids).isdisjoint(self.measured.separator_material_ids+self.advance.face_ids)
                or any(not -.5 < x.minimum < x.maximum < length-.5
                       or not -.5 < y.minimum < y.maximum < normal-.5
                       or y.width < self.height.maximum or y != self.intervals[0][1] for x, y in self.intervals)
                or any(a.minimum >= b.minimum or a.maximum >= b.maximum
                       for (a, _), (b, _) in zip(self.intervals, self.intervals[1:]))
                or any(not x.minimum <= self.shared.minimum < self.shared.maximum <= x.maximum
                       for x, _ in self.intervals[k:k+2])
                or any(not self.shared.minimum <= x.minimum < x.maximum <= self.shared.maximum
                       for x in self.advance.positions[2:])):
            raise ValueError("closing scan lost an independent measurement or a side of its open interface")

    def grid_bounds(self, fit):
        from .template_native_grid_association import NativeCompartmentGridBound

        if fit.template.direction != 1 or fit.template.count != len(self.intervals):
            return ()
        return tuple(NativeCompartmentGridBound(i, item.face_id, item.limit)
            for item in self.limits for i in (item.role_index,) if not any(fit.role_bindings[i-1:i+1])
            and (peer := fit.role_bindings[i+1]) and peer.observation_id == item.peer_id
            and item.limit < peer.full_position_interval_px.minimum
            and peer.full_position_interval_px.contains(item.core.maximum))


@dataclass(frozen=True, slots=True)
class ClosingFieldRead:
    width: ProfileWidthRead
    borders: tuple[ProfileBorder, ...] = ()
    protection: ClosingFieldProtection | None = None
    sections: tuple[ScanSection, ...] = ()

    def __post_init__(self):
        if (len(self.borders) > 4 or self.borders and not self.width.evidence
                or self.protection is not None and (
                    len(self.borders) != 4 or self.width.evidence != self.protection.measured
                    or tuple(self.width.sites[i].role_index for i, _ in self.width.witnesses)
                       != (2, 3, 2*self.protection.advance.slot-2, 2*self.protection.advance.slot-1))):
            raise ValueError("the closing field requires both original controls and all four borders")


def _width(source, shape, query, template, gap, walls, fields, stripe, kernels, rails, partition, work, replay):
    intervals, encoded = stripe
    sampling = _stock_trace_sampling(query, shape)
    local, broad, step = kernels
    traces = len(query.trace_positions_px)
    if (not sampling or sampling[:2] != (local//2, step) or len(intervals) != 1 or not traces
            or len(walls) != len(fields) or len(fields) != len(gap.cores)):
        return None
    first, past = intervals[0]
    n = sampling[2]
    k = gap.ordinal-1
    if (not 4 <= k < len(walls) or not 0 <= first < past <= n or len(encoded) != 24*traces*(past-first)
            or not work.reserve(Stage.MATERIAL_FACE_PLAN, 8192+64*(traces*n+len(partition.unassigned)+len(walls)),
                                16384+64*n*traces, retain=4096+12*n*traces)):
        return None
    if any(i in (2, k) for cell in partition.unassigned for i in cell.intersected_ordinals):
        return None
    # The uninterrupted section ends at the last complete wall before
    # the closing pair. The original strip must cover every search bin.
    span = math.ceil((template.pitch_px.maximum-template.frame_width_px.minimum)/step)+math.ceil(broad/step)
    for j, i in enumerate((0, 1, k-2, k-1)):
        a, b = gap.cores[i]
        center = (a+b)//(2*step)
        start, stop = (center-span+1, center+1) if j%2 else (center, center+span)
        if (not first <= start < stop <= past
                or not first*step <= a < b <= past*step
                or walls[i].first != a or len(walls[i].material) != b-a
                or fields[i].shape != (b-a, shape[1], 3) or fields[i].dtype != np.uint16):
            return None
    rows = np.full((traces, n, 3), 2*65535+1, dtype=np.uint32)
    rows[:, first:past] = np.frombuffer(bytes.fromhex(encoded), dtype='<u4').reshape(traces, past-first, 3)
    return measure_profile_width(source, shape, query, template, gap.cores, walls, fields, rows, kernels,
        rails, work, None if replay is None else replay.width, closing=gap.ordinal)


def measure_closing_field(source, shape, query, template, gap, walls, fields, stripe, rails, kernels,
                          partition, rim, advance, work, replay, *, continuations, edges, traces):
    if (not advance or not fields or not stripe or not 5 <= gap.ordinal <= len(gap.cores)
            or not rim or rim.measured_height_px is None or advance.slot != gap.ordinal-1
            or template.direction != 1 or not query.trace_positions_px or gap.closing is None):
        return None
    width = _width(source, shape, query, template, gap, walls, fields, stripe, kernels, rails, partition, work, replay)
    if width is None:
        return None
    if not width.evidence:
        return ClosingFieldRead(width)
    length, normal = shape
    local, broad, g = kernels
    floor, ceiling, base = strip_background(walls)
    reach = math.ceil(template.pitch_px.maximum-template.frame_width_px.minimum)+3*broad
    offsets = (0, 0, base[0]-broad, base[1]-broad)
    depths = (reach, reach, *(max(w.sides[i].prefix_depth for w in walls)+2*broad for i in (0, 1)))
    sizes = normal, normal, length, length
    if (not 0 < g < local < broad or min(offsets[2:]) <= g or 2*reach >= length or sum(depths[2:]) >= normal
            or max(depths) > SPEC.maximum_streaming_block_pixels or min(floor) <= NATIVE_CODE):
        return ClosingFieldRead(width)
    prefix = sum(n*o for n, o in zip(sizes, offsets, strict=True))
    areas = tuple(n*(d-o) for n, d, o in zip(sizes, depths, offsets, strict=True))
    keep = 32768+prefix+sum(areas)+4096*template.count+256*len(traces)
    visits = (16384+12*prefix+64*sum(areas)+256*(length+normal)+512*template.count
              +16*sum(w.material.size for w in walls)
              +64*sum(len(w.material)*(local+b-a) for w in walls for a, b in (s.outer_depths for s in w.sides)))
    temporary = 65536+64*SPEC.maximum_streaming_block_pixels+32*max(areas)+256*(length+normal)
    if not work.reserve(Stage.STOCK_CONNECTED_PREFIX, visits, keep+temporary, retain=keep):
        return ClosingFieldRead(width)
    borders, limits, profiles, ends = [], [], [], []
    for i, (n, offset, depth) in enumerate(zip(sizes, offsets, depths, strict=True)):
        field = None if source is None else source.transpose(1, 0, 2) if i < 2 else source
        if field is not None and i % 2:
            field = field[:, ::-1]
        saved = None if replay is None or i >= len(replay.borders) else replay.borders[i]
        hits = np.empty((n, depth-offset), dtype=bool)
        border, first, _ = _border(field, n, offset, depth, floor, ceiling, g, saved, starts=hits)
        borders.append(border)
        limits.append(int(first.min()))
        if i >= 2:
            profiles.append(first)
        else:
            ends.append(first)
        a, b = ((query.trace_positions_px[0], query.trace_positions_px[-1]+1) if i < 2 else
                (limits[0]+2*broad, length-limits[1]-2*broad))
        if limits[-1] < max(g+1, offset) or not 0 <= a < b <= n:
            return ClosingFieldRead(width, tuple(borders))
        body = _connected_contact(first[a:b], hits[a:b], offset, broad, g)
        # The terminal fringe establishes only a conservative scan limit,
        # never a photo edge. Protect even isolated earlier departures.
        if (body is None or (np.any(body.argmax(axis=1)+offset-first[a:b] > local) if i < 2
                else not _bonded(body, a, offset, walls, i-2, local))):
            return ClosingFieldRead(width, tuple(borders))
        del hits, body
    cross = FiniteInterval(limits[2]-.5-g, normal-.5-limits[3]+g)
    bounds = []
    for part in partition.compartments:
        span = part.source_normal_extent_px
        low = limits[0]-.5-g if part.ordinal == 1 else span.minimum
        high = length-.5-limits[1]+g if part.ordinal == template.count else span.maximum
        if high-low < template.frame_width_px.minimum or cross.width < rim.measured_height_px.maximum:
            return ClosingFieldRead(width, tuple(borders))
        bounds.append((FiniteInterval(low, high), cross))
    if any(a.minimum >= b.minimum or a.maximum >= b.maximum for (a, _), (b, _) in zip(bounds, bounds[1:])):
        return ClosingFieldRead(width, tuple(borders))
    constraints = []
    for row in continuations:
        if row.role_index%2 and row.role_index < 2*advance.slot:
            limit = continued_limit(walls[row.role_index//2], row, query.trace_positions_px[0],
                query.trace_positions_px[-1], normal, edges[row.edge_id], edges[row.partner_id], local, broad)
            if limit is not None:
                constraints.append(limit)
    cuts = tuple((t, int(profiles[0][t])-.5, normal-.5-int(profiles[1][t])) for t in traces)
    if not cuts or any(not cross.minimum < lo < hi < cross.maximum for _, lo, hi in cuts):
        return ClosingFieldRead(width, tuple(borders))
    protection = ClosingFieldProtection(work.source_id, query.lane_id, query.boundary_axis, shape, tuple(bounds),
        rim.observation_ids, rim.measured_height_px, width.evidence, advance, gap.shared, local//2,
        tuple(constraints), cuts)
    sections = scan_sections(work, template, shape, tuple(x for x, _ in bounds), profiles, g,
                             joined=(advance.slot, advance.slot+1), depths=depths[2:], ends=ends, reach=reach)
    return ClosingFieldRead(width, tuple(borders), protection, sections)
