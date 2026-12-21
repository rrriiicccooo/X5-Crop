"""Partial separation on film recorded against a darker scanner surround."""

from dataclasses import dataclass
import math

import numpy as np
from scipy.ndimage import label

from ...domain import FiniteInterval, ObservationId
from .model import (
    BoundaryEvidenceState, BoundaryRole, NATIVE_CODE, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC,
    SPATIAL_SUPPORT_REGION_COUNT, independent_spatial_support_count,
)
from .native_clipped_optical_ordinals import _read_rgb, _rgb_bytes
from .native_compartment_work import NativeCompartmentStage as Stage
from .native_contact_separator import (
    _complete_stock_core, _observe_stock_color, reserve_spectral_contact_core, spectral_contact_core_preflight,
)
from .native_contact_separator_model import NativeOpticalRailSide
from .native_film_material import _distance
from .native_optical_compartments import OpticalStockCorePlan, _OpticalWall
from .observation_types import BoundaryEdgeMeasurementBasis as Basis


def _dark_side(rgb, stock, local, broad, step):
    """Every column must rise from its entire exterior to actual connected material."""
    if not stock.any(axis=1).all():
        return None
    first = stock.argmax(axis=1)
    near, far = int(first.min()), int(first.max())
    stop, start = near-step, far+step
    if far-near > step or stop < broad or start+broad > stock.shape[1]//2:
        return None
    prefix = rgb[:, :stop]
    sums = np.zeros((len(prefix), stop+1, 3), dtype=np.int64)
    np.cumsum(prefix, axis=1, dtype=np.int64, out=sums[:, 1:])
    for k in (local, broad):
        contact = stock[:, start:start+k]
        exterior = (sums[:, k:]-sums[:, :-k]).max(axis=1)
        interior = rgb[:, start:start+k].sum(axis=1, dtype=np.int64)
        if (np.any(2*contact.sum(axis=1) <= k) or np.any(2*contact.sum(axis=0) <= len(stock))
                or np.any(interior-exterior <= k*NATIVE_CODE)):
            return None
    return NativeOpticalRailSide((near, far), stop, tuple(map(int, prefix.min(axis=(0, 1)))),
                                 tuple(map(int, prefix.max(axis=(0, 1)))))


def dark_stock_wall(plan, rgb, classified, windows, work):
    area = classified.size
    if not work.reserve(Stage.STOCK_OPTICAL_BRIDGE, 8192+384*area, 16384+192*area, retain=area):
        return None
    stock = _complete_stock_core(plan, classified)
    first, past = plan.core_interval
    if (stock is None or tuple(t for t, _, _ in windows) != plan.original_trace_positions
            or any(not first <= a < b <= past or 2*stock[a-first:b-first, t].sum() <= b-a for t, a, b in windows)):
        return None
    sides = tuple(_dark_side(rgb[:, ::s], stock[:, ::s], *plan.exterior_kernels) for s in (1, -1))
    if not all(sides):
        return None
    # The extension belongs to the exterior, never to the reference sample.
    mask = stock.copy()
    for field in (mask, mask[:, ::-1]):
        boundary = field.argmax(axis=1)
        field |= np.arange(field.shape[1]) < boundary[:, None]
    limits = sides[0].outer_depths[1], stock.shape[1]-sides[1].outer_depths[1]
    return _OpticalWall(first, mask, FiniteInterval(first-.5, past-.5), sides, None, limits)


@dataclass(frozen=True, slots=True)
class StockSegment:
    """A real stock interval at measured traces. Never used as a full-height wall."""
    ordinal: int
    cores: tuple[tuple[int, int], ...]
    normal: int
    core: tuple[int, int]
    original_rgb_hex: str
    departure: ObservationId
    returns: tuple[tuple[int, tuple[ObservationId, ...]], ...]
    traces: tuple[int, ...]
    connected_depths: tuple[int, int] | None = None

    def __post_init__(self):
        a, b = self.core
        n = self.ordinal
        rows = tuple(t for t, _ in self.returns)
        peaks = tuple(p for _, group in self.returns for p in group)
        if (not 2 <= n <= len(self.cores) or any(not 0 <= lo < hi for lo, hi in self.cores)
                or any(y >= x for (_, y), (x, _) in zip(self.cores, self.cores[1:]))
                or not self.cores[n-2][1] < a < b < self.cores[n-1][0]
                or a != (sum(self.cores[n-2])+sum(self.cores[n-1]))//4-(b-a)//2
                or not self.departure or len(rows) < 2 or len(self.traces) < SPATIAL_SUPPORT_REGION_COUNT
                or rows != tuple(sorted(set(rows))) or len(set(peaks)) != len(peaks)
                or self.departure in peaks or not all(peaks)
                or self.traces != tuple(sorted(set(self.traces)))
                or not 0 < self.traces[0] <= (self.normal-1)*.5 <= self.traces[-1] < self.normal
                or any(t not in self.traces or not peaks for t, peaks in self.returns)
                or self.connected_depths is not None and not (
                    0 < self.connected_depths[0] <= self.traces[0] < self.traces[-1]
                    <= self.connected_depths[1] < self.normal-1)
                or len(self.original_rgb_hex) != 12*(b-a)*self.normal):
            raise ValueError("a partial contact requires its own stock and both measured flanks")

    def extent(self, transverse, first, last):
        if transverse != self.normal or not -.5 <= first <= last <= transverse-.5:
            raise ValueError("partial contact changed raster")
        # A material pixel can be anywhere in the observed core. Allow
        # either side to drift at the full physical angle beyond the reads.
        drift = max(0., self.traces[0]-first, last-self.traces[-1])
        drift *= math.tan(math.radians(SPEC.maximum_measurable_line_angle_degrees+1e-9))
        return FiniteInterval(self.core[0]-.5-drift, self.core[1]-.5+drift)

    @property
    def shared(self):
        return self.extent(self.normal, -.5, self.normal-.5)

    @property
    def span_count(self):
        return len(self.traces)

    def at_trace(self, trace):
        return self.extent(self.normal, trace-.5, trace+.5) if trace in self.traces else self.shared


def _supported_segment(groups, profile, planes, traces, core, kernels):
    # Require one four-connected component all the way from the middle
    # of the original raster to an outer trace. No filled scan pixels.
    local, _, step = kernels
    mid = (groups.shape[1]-1)*.5
    first, past = core
    controls = profile[:, first//step:math.ceil(past/step)]
    inside = (_distance(controls.reshape(-1, 3)*.5, planes) == 0).reshape(controls.shape[:2])
    observed = []
    for t in traces:
        column = groups[:, t]
        root = np.partition(column, local//2)[local//2]
        observed.append(root if root and 2*np.count_nonzero(column == root) > local else 0)
    results = []
    for order in (range(len(traces)), range(len(traces)-1, -1, -1)):
        index = order[0]
        root = observed[index]
        if not root:
            continue
        keep = []
        for i in order:
            if observed[i] != root or not inside[i].all():
                break
            keep.append(traces[i])
        if (len(keep) < SPATIAL_SUPPORT_REGION_COUNT or not min(keep) <= mid <= max(keep)
                or independent_spatial_support_count(traces, tuple(sorted(keep))) < 2):
            continue
        continuous = groups[:, min(keep):max(keep)+1] == root
        if np.all(2*continuous.sum(axis=0) > local):
            results.append(tuple(sorted(keep)))
    return results[0] if len(results) == 1 else ()


def _connected_depths(groups, traces):
    """Both half cores must belong to the same actual component at every depth."""
    half = len(groups)//2
    if not half or not traces:
        return None
    root = np.partition(groups[:, traces[0]], half)[half]
    if not root:
        return None
    rows = np.logical_and(*(2*(part == root).sum(axis=0) > half
                            for part in (groups[:half], groups[-half:])))
    gaps = np.flatnonzero(~rows)
    if not len(gaps) or gaps[0] >= traces[0] or gaps[-1] <= traces[-1]:
        return None
    i = np.searchsorted(gaps, traces[0])
    if gaps[i] <= traces[-1]:
        return None
    return int(gaps[i-1])+1, int(gaps[i])-1


def _flanks(edge, group, raw, traces, segment, core, profile, kernels, gap):
    local, broad, step = kernels
    left = tuple(raw.get(k) for k in edge.transition_ids)
    if (not left or any(p is None or p.query_id != group.query.query_id or p.polarity != -1
                        or p.left_tone_mean <= p.right_tone_mean for p in left)
            or tuple(p.trace_coordinate_px for p in left) != edge.trace_coordinates_px
            or not set(edge.trace_coordinates_px) <= set(traces)
            or len(set(edge.trace_coordinates_px)) != len(left)
            or independent_spatial_support_count(traces, edge.trace_coordinates_px) != SPATIAL_SUPPORT_REGION_COUNT):
        return ()
    first, past = core
    small, wide = math.ceil(local/step), math.ceil(broad/step)
    registered = {p.transition_id: p for p in group.transitions}
    # A broad peak can schedule a colour check on the same original ray.
    # It is not an extra vote, and at least one direct return must agree.
    all_peaks = (*group.transitions, *group.broad_material_transitions)
    confirmed = []
    for p in left:
        t, bound = p.trace_coordinate_px, p.physical_position_interval_px
        line = edge.physical_line_region.project(t)
        if (registered.get(p.transition_id) != p or line.maximum < bound.minimum or line.minimum > bound.maximum):
            return ()
        if t not in segment or max(line.maximum, bound.maximum)+step >= first:
            continue
        rises = tuple(r for r in all_peaks if r.trace_coordinate_px == t and r.query_id == p.query_id
                      and r.polarity == 1 and r.right_tone_mean > r.left_tone_mean
                      and r.physical_position_interval_px.minimum > bound.maximum
                      and r.physical_position_interval_px.maximum-bound.minimum <= gap)
        if not rises:
            continue
        if (min(r.physical_position_interval_px.minimum for r in rises) <= past+step
                or any(raw.get(r.transition_id) != r for r in rises)):
            return ()
        values = profile[traces.index(t)].astype(np.int64)
        base = values[first//step:math.ceil(past/step)]
        before = math.floor((bound.minimum-step)/step)
        start = math.ceil(past/step)
        stop = math.floor((bound.minimum+gap)/step)
        if before < wide or not start+wide <= stop < len(values):
            continue
        level = base.sum(axis=1).max()+6*NATIVE_CODE
        lit = values[start:stop].sum(axis=1) > level
        hits = np.flatnonzero(np.lib.stride_tricks.sliding_window_view(lit, small).all(axis=1))
        if not len(hits):
            continue
        k = start+int(hits[0])
        peaks = tuple(r.transition_id for r in rises if r.physical_position_interval_px.minimum-step <= k*step
                      <= r.physical_position_interval_px.maximum+step)
        if not peaks or k+wide > stop:
            continue
        if all((side.sum(axis=1) > level).all()
               and np.sum(side.mean(axis=0)-base.mean(axis=0) > 2*NATIVE_CODE) >= 2
               for n in (small, wide) for side in (values[before-n:before], values[k:k+n])):
            confirmed.append((t, peaks))
    if (not any(k in registered for _, peaks in confirmed for k in peaks)
            or independent_spatial_support_count(traces, tuple(t for t, _ in confirmed)) < 2
            or not confirmed[0][0] <= (traces[0]+traces[-1])*.5 <= confirmed[-1][0]):
        return ()
    return tuple(confirmed)


def measure_profile_segment(source, shape, query, template, cores, ordinal, edges, raw, measurements,
                            profile, planes, kernels, work, saved, verify_stock_mask):
    from .native_profile_stock import _check_profile_core

    local, _, step = kernels
    traces = query.trace_positions_px
    left, right = cores[ordinal-2:ordinal]
    center = (sum(left)+sum(right))//4
    first = center-local//2
    past = first+local
    gap = template.pitch_px.maximum-template.frame_width_px.minimum
    size = sum(1+len(m.transitions)+len(m.broad_material_transitions)+len(m.query.trace_positions_px)
               for m in measurements)
    size += len(raw)+sum(1+len(e.transition_ids)+(len(e.physical_line_region.vertices)
                         if e.physical_line_region is not None else 0) for e in edges)
    area = local*shape[1]
    keep = 16384+24*area+512*(len(traces)+len(cores))
    if not work.reserve(Stage.STOCK_STRIP_PROFILE, 16384+256*size+384*area+128*profile.size,
                        keep+256*area+256*size+64*profile.size, retain=keep):
        return None
    width = template.frame_width_px.minimum
    candidates = tuple(e for e in edges if e.polarity == -1 and e.evidence_state == BoundaryEvidenceState.SUPPORT
                       and e.qualified_anchor_roles == (BoundaryRole.END,) and e.measurement_basis == Basis.DIRECT_TRACE
                       and e.raw_evidence_group_id is None and e.sequence_connection_constraint is None
                       and e.physical_line_region is not None
                       and left[1]+width <= e.canonical_position_px <= right[0]-width)
    if (len(candidates) != 1 or not left[1]+width < first < past < right[0]-width
            or not first-gap < candidates[0].canonical_position_px < first-step):
        return None
    edge, = candidates
    groups = tuple(m for m in measurements if m.coverage.complete and m.query.lane_id == query.lane_id
                   and m.query.boundary_axis == query.boundary_axis and m.query.trace_positions_px == traces
                   and m.query.trace_axis_scale_px_per_mm == query.trace_axis_scale_px_per_mm
                   and m.query.boundary_axis_scale_px_per_mm == query.boundary_axis_scale_px_per_mm
                   and edge.transition_ids and raw.get(edge.transition_ids[0]) is not None
                   and m.query.query_id == raw[edge.transition_ids[0]].query_id)
    count = len(traces)
    if len(groups) != 1 or not work.reserve(Stage.STOCK_STRIP_PROFILE,
            8192+128*size*(count+1)+128*count*(local+2*step)*len(planes),
            16384+1024*size+256*area+64*profile.size+128*count*(local+2*step)*len(planes)):
        return None
    core = first, past
    plan = OpticalStockCorePlan(shape, core, traces, step, kernels)
    if not spectral_contact_core_preflight(plan, planes, work):
        return None
    held = reserve_spectral_contact_core(plan, work)
    if source is None and (saved is None or saved.core != core):
        raise ValueError("partial stock segment lost its original reading")
    pixels = source[first:past] if source is not None else _read_rgb(saved.original_rgb_hex, (local, shape[1]))
    _check_profile_core(pixels, core, profile, traces, local, step)
    classified, _ = _observe_stock_color(pixels, planes, work, held)
    if classified is None:
        return None
    if verify_stock_mask is not None:
        verify_stock_mask(pixels, planes, classified)
    components, _ = label(classified)
    segment = _supported_segment(components, profile, planes, traces, core, kernels)
    if not segment:
        return None
    returns = _flanks(edge, groups[0], raw, traces, segment, core, profile, kernels, gap)
    if not returns:
        return None
    return StockSegment(ordinal, cores, shape[1], core, _rgb_bytes(pixels), edge.observation_id, returns, segment,
                        _connected_depths(components, segment))
