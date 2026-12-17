"""Protect the full original scan between measured stock walls, including all transverse alternatives."""

from dataclasses import dataclass, replace
import math

import numpy as np

from ...domain import Box, EvidenceState, FiniteInterval, ObservationId
from .model import BoundaryAxis, NATIVE_CODE, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC
from .native_clipped_optical_ordinals import _read_rgb, _rgb_bytes
from .native_compartment_work import NativeCompartmentStage as Stage


class FullScanProtection:
    """Shared obligations for full-scan extensions of the unmodified source projection."""

    __slots__ = ()

    def contains_scan(self, intervals):
        return (len(intervals) == len(self.intervals)
                and all(x.minimum <= a.minimum < a.maximum <= x.maximum and y == b
                        for (a, b), (x, y) in zip(self.intervals, intervals, strict=True)))

    def preserves_originals(self, placement, originals, budgets):
        n, t = self.source_shape
        w, h = (n, t) if self.width_axis == BoundaryAxis.X else (t, n)
        return (placement.lane_id == self.lane_id and placement.width_axis == self.width_axis
                and len(originals) == len(budgets) == len(self.intervals)
                and all(row.source_authority_supported and row.native_compartment_protection is None
                        and (row.source_extent.width, row.source_extent.height) == (w, h)
                        and row.sampling_authority_box == Box(0, 0, w, h)
                        and row.envelope.placement_id == placement.placement_id and row.lane_ordinal == i
                        and row.fixed_size == placement.source_scan_geometry.fixed_output_size
                        and budget.state == EvidenceState.SUPPORTED
                        for i, (row, budget) in enumerate(zip(originals, budgets, strict=True), 1)))


@dataclass(frozen=True, slots=True)
class SeparatedProtection(FullScanProtection):
    source_id: str
    lane_id: str
    width_axis: BoundaryAxis
    source_shape: tuple[int, int]
    direction: int
    intervals: tuple[tuple[FiniteInterval, FiniteInterval], ...]
    height_ids: tuple[ObservationId, ...]
    height: FiniteInterval
    cut_indices: tuple[int, ...]

    def __post_init__(self):
        n, t = self.source_shape
        if (not self.source_id or not self.lane_id or self.direction not in (-1, 1)
                or len(self.intervals) < 3
                or len(self.height_ids) != 2 or self.height_ids[0] == self.height_ids[1]
                or self.cut_indices != tuple(sorted(set(self.cut_indices)))
                or any(not -.5 <= x.minimum < x.maximum <= n-.5
                       or not -.5 <= y.minimum < y.maximum <= t-.5 or y != self.intervals[0][1]
                       for x, y in self.intervals)
                or any(not a.minimum < b.minimum < a.maximum < b.maximum for (a, _), (b, _) in
                       zip(self.intervals, self.intervals[1:]))):
            raise ValueError("separated coverage lost an original wall or its full scanner interval")

    def check_cost(self, context):
        return 8192+2048*len(self.intervals)+128*(len(context.membership_scope_states)+len(self.cut_indices))

    def with_original_models(self, scope, producer, initial, local, snapshot, propagation, final):
        """Only expand. Retain the outer roles even when a later projection dropped their bindings."""
        guard = SPEC.local_window_px(scope.input_context.scale_px_per_mm.maximum)//2
        fits = (producer.input_fit, producer.projected_fit, None if initial is None else initial.projected_fit,
                local, None if snapshot is None else snapshot.checked_fit,
                None if propagation is None else propagation.input_fit,
                None if propagation is None else propagation.output_fit, final)
        bounds = list(self.intervals)
        for fit in fits:
            if fit is None:
                continue
            if fit.template.direction != self.direction or fit.template.count != len(bounds):
                return ()
            spans = fit.model_full_role_intervals_px[::self.direction]
            if len(spans) != 2*len(bounds):
                return ()
            for i, (length, lateral) in enumerate(bounds):
                low = min(length.minimum, spans[2*i].minimum-guard)
                high = max(length.maximum, spans[2*i+1].maximum+guard)
                if not -.5 <= low < high <= self.source_shape[0]-.5:
                    return ()
                bounds[i] = FiniteInterval(low, high), lateral
        return tuple(bounds)

    def supports(self, context):
        from .template_cross_model import CrossFitStatus
        from .template_family_membership import MembershipState
        from .output_model import OutputBoundaryUse

        cross = context.competition
        pair = cross.best
        template = context.cross_input.template
        geometry = context.source_scan_geometry
        span = geometry.height_state.extent_projection_px()
        return (cross.status == CrossFitStatus.RESOLVED and pair is not None and pair.direct_pair
                and not cross.aperture_aspect_ratio_authority.blocks_cross_resolution
                and cross.runner_up is None and pair.boundary_use == OutputBoundaryUse.APERTURE_PAIR
                and len(pair.direct_bindings) == 2 and len(set(pair.bound_observation_ids)) == 2
                and set(pair.bound_observation_ids) == set(geometry.height_state.observation_ids)
                and set(self.height_ids).isdisjoint(pair.bound_observation_ids)
                and self.height.minimum <= span.minimum <= span.maximum <= self.height.maximum
                and context.membership_projection_complete and not context.local_refinements_closed
                and context.membership_state == MembershipState.COMPLETE and bool(context.membership_scope_states)
                and all(s == MembershipState.COMPLETE for s in context.membership_scope_states)
                and template.direction == self.direction and template.count == len(self.intervals))


@dataclass(frozen=True, slots=True)
class FilmCut:
    # First sample of the constant plateau, and the two full kernels immediately before it.
    plateau_starts: tuple[int, ...]
    original_hex: str


@dataclass(frozen=True, slots=True)
class SeparatedScan:
    wall_hex: str
    exterior_depths_hex: str = ""
    cut: FilmCut | None = None
    protection: SeparatedProtection | None = None


def _outer_depths(pixels, palette):
    # Measure the whole field once. Never infer a straight border between scanner contacts.
    length, width = pixels.shape[:2]
    depths = np.empty((length, 2), dtype='<u4')
    for start in range(0, length, 64):
        active = np.any(pixels[start:start+64] != palette, axis=2)
        group = depths[start:start+len(active)]
        group[:, 0] = active.argmax(axis=1)
        group[:, 1] = active[:, ::-1].argmax(axis=1)
        group[~active.any(axis=1)] = width
    return depths.tobytes().hex()


def _visible(depths, length, width, offset, gap):
    if len(depths) != 16*length:
        raise ValueError("scanner protection lost its original columns")
    rows = np.frombuffer(bytes.fromhex(depths), dtype='<u4').reshape(length, 2).astype(np.int64)
    blank = (rows == width).all(axis=1)
    if np.any(rows[~blank].sum(axis=1) >= width):
        raise ValueError("inconsistent original exterior depths")
    active = np.flatnonzero(~blank)
    if not active.size or rows.min() < gap:
        return None
    lo, hi = map(int, rows.min(axis=0))
    return Box(lo, offset+int(active[0]), width-hi, offset+int(active[-1])+1)


def _cut_pixels(source, end, stop, broad):
    # Orient away from the pictures. Each column must connect with the already
    # verified constant scan, without stepping over another island of content.
    box = end.box
    field = (source[stop:box.top] if end.high else source[box.bottom:stop][::-1])[:, box.left:box.right]
    different = np.any(field != np.asarray(end.rgb, dtype=np.uint16), axis=2)
    counts = len(field)-different[::-1].argmax(axis=0)
    if (not different.any(axis=0).all() or counts.min() < 2*broad or counts.max()+broad > len(field)):
        return FilmCut((), "")
    pixels = field[counts[:, None]+np.arange(-2*broad, 0), np.arange(box.width)[:, None]]
    starts = stop+counts if end.high else stop-counts
    return FilmCut(tuple(map(int, starts)), _rgb_bytes(pixels))


def _cut_confirmed(cut, end, stop, kernels, stock_limit, witnesses):
    local, broad, gap = kernels
    box = end.box
    if len(cut.plateau_starts) != box.width or box.width < 2*broad or not 0 < gap <= local < broad:
        return False
    starts = np.asarray(cut.plateau_starts)
    depths = starts-stop if end.high else stop-starts
    span = box.top-stop if end.high else stop-box.bottom
    slope = math.tan(math.radians(SPEC.maximum_measurable_line_angle_degrees))
    # Reject even a potential photograph edge. The entire two end ribbons must
    # disagree with every admissible slope, allowing a broad kernel on each side.
    if (depths.min() < 2*broad or depths.max()+broad > span or np.abs(np.diff(depths)).max() >= local
            or max(depths[:broad].min()-depths[-broad:].max(), depths[-broad:].min()-depths[:broad].max())
               <= (box.width-1)*slope + 2*broad + 1e-7):
        return False
    raw = _read_rgb(cut.original_hex, (box.width, 2*broad))
    base, lip = raw[:, :broad], raw[:, broad:]
    bright = np.all(lip > stock_limit, axis=2)
    if (np.any(np.all(lip[:, -1] == end.rgb, axis=1))
            or not np.all(np.lib.stride_tricks.sliding_window_view(bright, gap, axis=1).all(axis=2).any(axis=1))
            or not np.all(np.median(base, axis=1) < stock_limit)
            or not np.all(np.median(lip, axis=1) - np.median(base, axis=1) > NATIVE_CODE)):
        return False
    for cell in witnesses:
        if not box.left <= cell.left < cell.right <= box.right:
            return False
        part = starts[cell.left-box.left:cell.right-box.left]
        if end.high:
            if not (part.max()-broad <= cell.top < cell.bottom <= part.min()):
                return False
        elif not part.max() <= cell.top < cell.bottom <= part.min()+broad:
            return False
    return True


def _terminal_limit(link, transverse, start, until, local):
    # Keep the complete connected barrier plus a full kernel and maximum
    # centre-to-corner tilt. Independently keep every local peak's uncertainty.
    # Measured widths elsewhere on the strip never narrow this terminal.
    slope = math.tan(math.radians(SPEC.maximum_measurable_line_angle_degrees))
    guard = math.ceil(.5*transverse*slope)+local
    span = link.width.terminal.extent
    if link.high:
        return max(until+guard, math.ceil(span.maximum+.5)+local//2)
    return min(start-guard, math.floor(span.minimum+.5)-local//2)


def _inside(box, intervals):
    x, y = intervals
    return (x.minimum <= box.top-.5 < box.bottom-.5 <= x.maximum
            and y.minimum <= box.left-.5 < box.right-.5 <= y.maximum)


def measure_separated_scan(source, shape, query, template, scenes, walls, roles, planes, stock_limit,
                           work, saved, limits, verify_stock_mask):
    from .native_divider_ordinal import measure_divider_barrier

    rim = scenes.rim
    if (rim is None or rim.measured_height_px is None or len(scenes.uniform_ends) != 1
            or len(scenes.links) != 1 or scenes.measured_width is None or scenes.measured_width.terminal is None):
        return None
    link, = scenes.links
    end, = scenes.uniform_ends
    n, t = shape
    k = len(roles.compartments)
    count = len(roles.original_witnesses)
    size = count + len(scenes.confirmed) + len(scenes.regional.leading) + k*(1+len(scenes.regional.chains))
    if not work.reserve(Stage.STOCK_OPTICAL_PLAN, 16384+512*size, 16384+1024*size):
        return None
    a, b = link.width.runs[-1 if end.high else 0]
    scale = query.boundary_axis_scale_px_per_mm.maximum
    local, broad, gap = SPEC.local_window_px(scale), SPEC.broad_material_window_px(scale), SPEC.transition_gap_px(scale)
    # The extra material section must itself have two closed scanner contacts.
    # Measure one predetermined kernel only. This is not a new photo edge.
    start = a+gap if end.high else b-gap-local
    until = start+local
    if not a <= start < until <= b or end.high != link.high:
        return None
    prior = template.frame_width_px
    angle = math.radians(SPEC.maximum_measurable_line_angle_degrees)
    distance = prior.maximum/math.cos(angle)+2*(t*math.tan(angle)+local//2)+1e-7
    probes = tuple(r.cell for r in link.probes)
    if end.high:
        stop = math.ceil(max(c.bottom for c in probes)+distance)
        if not until <= stop <= b or start-min(c.top for c in probes) < prior.minimum:
            return None
    else:
        stop = math.floor(min(c.top for c in probes)-distance)
        if not a <= stop <= start or max(c.bottom for c in probes)-until < prior.minimum:
            return None
    plan = replace(walls[-1 if end.high else 0].plan, core_interval=(start, until))
    if not work.reserve(Stage.STOCK_OPTICAL_PLAN, 4096+24*local*t, 8192+24*local*t, retain=4096+12*local*t):
        return None
    if source is None and saved is None:
        raise ValueError("missing terminal stock measurement")
    pixels = source[start:until] if source is not None else _read_rgb(saved.wall_hex, (local, t))
    read = measure_divider_barrier(pixels, plan, (), planes, query, work, limits, verify_stock_mask=verify_stock_mask)
    result = SeparatedScan(_rgb_bytes(pixels))
    exterior = walls[0].exterior_anchor.exterior_rgb
    if (read is None or not read[0].used_optical_rails or read[0].exterior_anchor is None
            or read[0].exterior_anchor.exterior_rgb != exterior):
        return result
    # Scan even beyond the extra wall up to the worst physical width and tilt.
    first, past = (0, stop) if end.high else (stop, n)
    length = past-first
    hold = 16384+4096*k+64*count+16*length
    sites = sum((w.plan.core_interval[1]-w.plan.core_interval[0])*t for w in (*walls, read[0]))
    if not work.reserve(Stage.STOCK_OPTICAL_PREFIX, 8192+16*length*t+128*length+64*sites,
                        hold+256*length+2048*t+1024*size+32*sites, retain=hold):
        return result
    depths = (saved.exterior_depths_hex if source is None
              else _outer_depths(source[first:past], np.asarray(exterior, dtype=np.uint16)))
    result = replace(result, exterior_depths_hex=depths)
    lateral = SPEC.transition_gap_px(query.trace_axis_scale_px_per_mm.maximum)
    visible = _visible(depths, length, t, first, lateral)
    for wall in (*walls, read[0]):
        begin, finish = wall.plan.core_interval
        if not first <= begin < finish <= past:
            return result
        original = _read_rgb(wall.original_rgb_hex, (finish-begin, t))
        if _outer_depths(original, np.asarray(exterior, dtype=np.uint16)) != depths[16*(begin-first):16*(finish-first)]:
            raise ValueError("original wall and scan exterior disagree")
    if visible is None or visible.left > end.box.left or visible.right < end.box.right:
        return result
    limit = _terminal_limit(link, t, start, until, local)
    if end.high:
        if visible.top < gap or not until <= limit <= stop:
            return result
        low, high = visible.top-gap, limit
    else:
        if n-visible.bottom < gap or not stop <= limit <= start:
            return result
        low, high = limit, visible.bottom+gap
    # Cover the full core of each separating wall on BOTH adjacent frames.
    starts = (low, *(wall.plan.core_interval[0] for wall in walls))
    stops = (*(wall.plan.core_interval[1] for wall in walls), high)
    transverse = FiniteInterval(visible.left-lateral-.5, visible.right+lateral-.5)
    if any(y-x < prior.minimum for x, y in zip(starts, stops, strict=True)):
        return result
    intervals = tuple((FiniteInterval(x-.5, y-.5), transverse) for x, y in zip(starts, stops, strict=True))
    measured = scenes.measured_width
    for i, side in enumerate(measured.positions):
        domain = intervals[measured.first_ordinal-1+i//2][0]
        if not domain.minimum <= side.minimum <= side.maximum <= domain.maximum:
            return result
    reads = (*scenes.confirmed, *(r for group in (*scenes.regional.chains, scenes.regional.leading) for r in group),
             *link.probes, *link.anchors, *((link.continuation.ray,) if link.continuation else ()))
    def beyond_wall(cell):
        return cell.bottom > until if end.high else cell.top < start
    if any(not _inside(ray.cell, intervals[ray.ordinal-1]) or beyond_wall(ray.cell) for ray in reads):
        return result
    outside = []
    for part, bounds in zip(roles.compartments, intervals, strict=True):
        for index in part.witness_indices:
            box, _ = roles.original_witnesses[index]
            if _inside(box, bounds) and not beyond_wall(box):
                continue
            if part.ordinal != (k if end.high else 1) or (box.top <= stop if end.high else box.bottom >= stop):
                return result
            outside.append(index)
    if outside:
        strip = end.box.top-stop if end.high else stop-end.box.bottom
        m = end.box.width
        keep = 8192+64*m+24*m*broad
        if (strip <= 3*broad or not work.reserve(Stage.STOCK_OPTICAL_TERMINALS,
                8192+16*m*strip+256*m*broad+32*gap*broad*m+64*m*len(outside),
                keep+16*m*strip+512*m*broad+1024*size, retain=keep)):
            return result
        cut = saved.cut if source is None else _cut_pixels(source, end, stop, broad)
        if cut is None:
            raise ValueError("terminal witness lost its original film cut")
        result = replace(result, cut=cut)
        if not _cut_confirmed(cut, end, stop, (local, broad, gap), stock_limit,
                              tuple(roles.original_witnesses[i][0] for i in outside)):
            return result
    protection = SeparatedProtection(work.source_id, query.lane_id, query.boundary_axis, shape, template.direction,
        intervals, rim.observation_ids, rim.measured_height_px, tuple(sorted(outside)))
    return replace(result, protection=protection)
