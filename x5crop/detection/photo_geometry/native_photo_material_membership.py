"""Source measurements that can refute an original scoped Cross membership."""

from __future__ import annotations

from dataclasses import dataclass, replace
import math

import numpy as np
from scipy.ndimage import label

from ...domain import ObservationId, WorkspaceExtent
from ...image.gray import BaseGrayParameters, _luma_u16
from ..evidence.content_occupancy import _two_dimensional_structure
from ..evidence.content_occupancy_model import CONTENT_OCCUPANCY_MEASUREMENT_SPEC
from .measurement_model import PhotoBoundaryMeasurementSet
from .model import (
    PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC,
    BoundaryAxis,
    BoundaryRole,
    QueryPurpose,
    spatial_support_region_index,
)
from .robust_line_fit import LINE_REGION_ARITHMETIC_EPSILON_PX
from .template_family_membership import MembershipAnchorPolicy, MembershipState


@dataclass(frozen=True, slots=True)
class NativePhotoMaterialTextureWindow:
    raw_id: ObservationId
    trace_start: int
    trace_stop: int
    normal_start: int
    normal_stop: int
    normal_step: int

    def __post_init__(self):
        minimum = CONTENT_OCCUPANCY_MEASUREMENT_SPEC.internal_subcells_per_axis
        if (not isinstance(self.raw_id, ObservationId)
                or not 0 <= self.trace_start <= self.trace_stop - minimum
                or not 0 <= self.normal_start <= self.normal_stop - minimum
                or self.normal_step < minimum
                or (self.normal_stop - self.normal_start) % self.normal_step):
            raise ValueError('material texture read requires complete source cells')

    @property
    def sites(self):
        return (self.trace_stop - self.trace_start) * (self.normal_stop - self.normal_start)


@dataclass(frozen=True, slots=True)
class NativePhotoMaterialTextureCrossing:
    window: NativePhotoMaterialTextureWindow
    cell_signals: tuple[tuple[float, float], ...]

    def __post_init__(self):
        spec = CONTENT_OCCUPANCY_MEASUREMENT_SPEC
        window = self.window
        if (not isinstance(window, NativePhotoMaterialTextureWindow) or window.normal_step <= 0
                or window.normal_stop - window.normal_start != window.normal_step * len(self.cell_signals)
                or not self.cell_signals or any(
                    not (math.isfinite(signal) and signal >= spec.minimum_internal_gradient_signal_codes
                         and spec.minimum_second_eigenvalue_fraction <= fraction <= 1)
                    for signal, fraction in self.cell_signals)):
            raise ValueError('material refutation requires continuous measured two-direction content')


@dataclass(frozen=True, slots=True)
class NativePhotoMaterialGroupRefutation:
    parent_family_id: str
    role: BoundaryRole
    member_ids: tuple[ObservationId, ...]
    raw_ids: tuple[ObservationId, ...]
    rejected_raw_id: ObservationId

    def __post_init__(self):
        if (not self.parent_family_id or self.role not in (BoundaryRole.TOP, BoundaryRole.BOTTOM)
                or not self.member_ids or not self.raw_ids or self.rejected_raw_id not in self.raw_ids
                or any(tuple(sorted(set(ids), key=str)) != ids for ids in (self.member_ids, self.raw_ids))):
            raise ValueError('material refutation lost its original Cross group or measured raw crossing')

    @property
    def coverage_key(self):
        return self.parent_family_id, self.role, self.member_ids, self.raw_ids


@dataclass(frozen=True, slots=True)
class NativePhotoMaterialEdgeRefutation:
    scope_id: str
    role: BoundaryRole
    observation_id: ObservationId
    raw_ids: tuple[ObservationId, ...]
    rejected_raw_id: ObservationId

    def __post_init__(self):
        if (not self.scope_id or self.role not in (BoundaryRole.TOP, BoundaryRole.BOTTOM)
                or not isinstance(self.observation_id, ObservationId)
                or not self.raw_ids or self.rejected_raw_id not in self.raw_ids
                or self.raw_ids != tuple(sorted(set(self.raw_ids), key=str))):
            raise ValueError("short-edge contradiction lost its original source observation")


@dataclass(frozen=True, slots=True)
class NativePhotoMaterialPlan:
    scope_id: str
    source_extent: WorkspaceExtent
    query_id: str
    role: BoundaryRole
    boundary_axis: BoundaryAxis
    inside_ids: tuple[ObservationId, ...]
    outside_ids: tuple[ObservationId, ...]
    trace_start: int
    trace_stop: int
    normal_start: int
    normal_stop: int
    maximum_value_visits: int
    maximum_temporary_bytes: int
    texture_windows: tuple[NativePhotoMaterialTextureWindow, ...]

    def __post_init__(self):
        if not isinstance(self.source_extent, WorkspaceExtent) or not isinstance(self.boundary_axis, BoundaryAxis):
            raise ValueError('material read requires the original source axes')
        axes = ((self.source_extent.height, self.source_extent.width) if self.boundary_axis == BoundaryAxis.Y
                else (self.source_extent.width, self.source_extent.height))
        if (not self.scope_id or not self.query_id or self.role not in (BoundaryRole.TOP, BoundaryRole.BOTTOM)
                or not self.inside_ids or not self.outside_ids or set(self.inside_ids) & set(self.outside_ids)
                or any(type(n) is not int or n < 0 for n in (self.trace_start,self.trace_stop,self.normal_start,
                    self.normal_stop,self.maximum_value_visits,self.maximum_temporary_bytes))
                or not 0 <= self.trace_start < self.trace_stop <= axes[1]
                or not 0 <= self.normal_start < self.normal_stop == axes[0]
                or not self.texture_windows):
            raise ValueError('material read lost its frozen source, exact query, or bound')

    @property
    def shape(self):
        return self.normal_stop-self.normal_start, self.trace_stop-self.trace_start


@dataclass(frozen=True, slots=True)
class MaterialAnchors:
    trace: int
    dark_core: tuple[int, int] | None
    dark_cap: float | None
    dark_contrast: float | None
    dark_variation: float | None
    exterior_window: tuple[int, int]
    exterior_floor: float


@dataclass(frozen=True, slots=True)
class NativePhotoMaterialObservation:
    plan: NativePhotoMaterialPlan
    anchors: tuple[MaterialAnchors, ...]
    dark_mask_hex: str
    exterior_mask_hex: str
    texture_crossings: tuple[NativePhotoMaterialTextureCrossing, ...]


@dataclass(frozen=True, slots=True)
class NativePhotoMaterialAttempt:
    plan: NativePhotoMaterialPlan
    observation: NativePhotoMaterialObservation | None
    refutations: tuple[NativePhotoMaterialGroupRefutation, ...]

    @property
    def retained_bytes(self):
        observation=self.observation
        return (2048+2048*len(self.refutations)+(0 if observation is None else
            384*len(observation.anchors)+len(observation.dark_mask_hex)+len(observation.exterior_mask_hex)
            + 512*len(observation.texture_crossings)
            + 128*sum(len(item.cell_signals) for item in observation.texture_crossings))
            + 512*len(self.plan.texture_windows))


@dataclass(frozen=True, slots=True)
class NativePhotoMaterialStageEvidence:
    source_id: str
    measurements: tuple[PhotoBoundaryMeasurementSet, ...]
    prior_peak_temporary_bytes: int
    prior_started_peak_temporary_bytes: int
    attempts: tuple[NativePhotoMaterialAttempt, ...]

    def __post_init__(self):
        if (not self.source_id or not self.attempts
                or len(self.measurements)!=3 or {m.query.purpose for m in self.measurements} != {
                    QueryPurpose.CROSS_BASELINE, QueryPurpose.TOP_CORRIDOR, QueryPurpose.BOTTOM_CORRIDOR}
                or not 0<=self.prior_started_peak_temporary_bytes<=self.prior_peak_temporary_bytes
                or len({(a.plan.scope_id,a.plan.role) for a in self.attempts})!=len(self.attempts)):
            raise ValueError('material membership lost its complete source and attempts')

    @property
    def value_visits(self):
        return sum(attempt.plan.maximum_value_visits for attempt in self.attempts)

    @property
    def retained_bytes(self):
        return sum(attempt.retained_bytes for attempt in self.attempts)


@dataclass(frozen=True, slots=True)
class _MaterialTrack:
    observation_id: ObservationId
    reference_trace_px: float
    directed_vertices: tuple[tuple[float, float], ...]
    points_by_trace: dict

    def bounds(self, traces):
        position, slope = np.asarray(self.directed_vertices, dtype=np.float64).T
        values = position[:, None] + slope[:, None] * (np.asarray(traces)[None, :] - self.reference_trace_px)
        return values.min(axis=0), values.max(axis=0)


def _tracks(registration, measurement, role, side, origin):
    by_id = {obs.observation_id: obs for obs in registration.registered.observations}
    raw = {point.transition_id: point for point in measurement.transitions}
    bindings = (registration.registered.top_bindings if role == BoundaryRole.TOP
                else registration.registered.bottom_bindings)
    inside, outside = [], []
    for binding in bindings:
        if (not binding.role_authorized or not binding.source_spanning_continuous
                or binding.independent_support_region_count < 3 or binding.conditional_family_ids
                or binding.physical_line_region is None):
            continue
        observation = by_id[binding.observation_id]
        points = tuple(raw[i] for i in observation.transition_ids)
        signs = {side*point.polarity for point in points}
        if signs not in ({-1}, {1}):
            return (), ()
        region = binding.physical_line_region
        vertices = tuple((origin+side*position, side*slope) for position,slope in region.vertices)
        track = _MaterialTrack(binding.observation_id, region.reference_trace_px, vertices,
                               {point.trace_coordinate_px: point for point in points})
        (inside if signs == {-1} else outside).append(track)
    return tuple(inside), tuple(outside)


def _unanchored(registration, role):
    receipt = registration.registered.membership_receipt
    if receipt is None or receipt.state != MembershipState.COMPLETE:
        return ()
    return tuple((family, members) for family in receipt.scopes
                 if family.role == role and family.anchor_policy == MembershipAnchorPolicy.ALTERNATIVES
                 for members in family.maximal_member_groups
                 if not set(family.anchor_observation_ids).intersection(members))


def _group_raw_ids(registration, groups):
    raw_by_observation = {item.observation_id: item.transition_ids for item in registration.registered.observations}
    return tuple((family.parent_family_id, members, tuple(sorted(
        {identity for member in members for identity in raw_by_observation[member]}, key=str)))
        for family, members in groups)


def _texture_windows(query, same_photo, side, origin, inside, points, trace_start, trace_stop, normal_length, *,
                     all_normal_offsets=False):
    spec = CONTENT_OCCUPANCY_MEASUREMENT_SPEC
    trace_step, normal_step = (max(spec.internal_subcells_per_axis, math.floor(scale.minimum * spec.cell_extent_mm))
        for scale in (query.trace_axis_scale_px_per_mm, query.boundary_axis_scale_px_per_mm))
    max_slope = math.tan(math.radians(SPEC.maximum_measurable_line_angle_degrees))
    for point in points:
        trace = point.trace_coordinate_px
        low, high = _intervals((point,), side, origin)[0]
        for first in (trace - trace_step + 1, trace - trace_step // 2, trace):
            last = first + trace_step
            if not (trace_start < first and last < trace_stop and same_photo.minimum < first - .5
                    and last + .5 < same_photo.maximum):
                continue
            guard = max_slope * max(trace - first + .5, last - trace + .5)
            inside_limit = min(float(v) for track in inside for v in track.bounds((first - .5, last + .5))[0])
            offsets = range(normal_step) if all_normal_offsets else (0, (normal_step + 1) // 2)
            for offset in offsets:
                start = offset + normal_step * math.floor((low - guard - normal_step - offset) / normal_step)
                stop = offset + normal_step * math.ceil((high + guard + normal_step - offset) / normal_step)
                if 0 <= start < stop <= normal_length and stop + .5 < inside_limit:
                    yield NativePhotoMaterialTextureWindow(point.transition_id, first, last, start, stop, normal_step)


def _orientation(registration, role):
    scope = registration.scope
    query = scope.original_top_query if role == BoundaryRole.TOP else scope.original_bottom_query
    extent = scope.domain.source_extent
    length = extent.height if query.boundary_axis == BoundaryAxis.Y else extent.width
    side = 1 if role == BoundaryRole.BOTTOM else -1
    return query, length, side, 0 if side == 1 else length-1


def _plan(registration, measurement, role):
    scope = registration.scope
    query, length, side, origin = _orientation(registration, role)
    groups = _unanchored(registration, role)
    if (measurement.query != query or not groups or not registration.peak_associations_complete
            or scope.domain.start is None or scope.domain.end is None
            or not scope.domain.start.coordinate_authorized or not scope.domain.end.coordinate_authorized):
        return None
    inside, outside = _tracks(registration, measurement, role, side, origin)
    if not inside or not outside:
        return None
    same_photo = scope.domain.common_interior_px
    if same_photo is None:
        return None
    epsilon = LINE_REGION_ARITHMETIC_EPSILON_PX
    start = max(math.ceil(same_photo.minimum + .5 + epsilon), max(min(t.points_by_trace) for t in (*inside,*outside)))
    stop = min(math.floor(same_photo.maximum - .5 - epsilon), min(max(t.points_by_trace) for t in (*inside,*outside)))+1
    if start >= stop:
        return None
    gap = SPEC.transition_gap_px(query.boundary_axis_scale_px_per_mm.maximum)
    window = SPEC.local_window_px(query.boundary_axis_scale_px_per_mm.maximum)
    observed = tuple(point for track in inside for x,point in track.points_by_trace.items() if start <= x < stop)
    if not observed:
        return None
    low = min(min(float(v) for track in inside for v in track.bounds((start,stop-1))[0]),
              min(lo for lo,_ in _intervals(observed,side,origin)))
    normal_start = max(0, math.floor(low)-gap-window-2)
    sites = (stop-start)*(length-normal_start)
    vertices = sum(len(t.directed_vertices) for t in (*inside,*outside))
    raw = {point.transition_id: point for point in measurement.transitions}
    raw_ids = sorted({identity for _, _, ids in _group_raw_ids(registration, groups) for identity in ids}, key=str)
    texture_windows = tuple(_texture_windows(query, same_photo, side, origin, inside,
        (raw[identity] for identity in raw_ids), start, stop, length))
    if not texture_windows:
        return None
    # The same two source masks are replayed from the original planned box.
    # All allocation and work is charged before examining the TIFF region.
    value = (8192 + 96*sites + 16*vertices*(stop-start) + (512+64*vertices)*len(raw_ids)
             + sum(1024+96*item.sites for item in texture_windows))
    memory = (65536 + 64*sites + 32*vertices*(stop-start)
              + sum(1024+64*item.sites for item in texture_windows))
    plan = NativePhotoMaterialPlan(scope.scope_id, scope.domain.source_extent, query.query_id, role,
        query.boundary_axis, tuple(t.observation_id for t in inside), tuple(t.observation_id for t in outside),
        start, stop, normal_start, length, value, memory, texture_windows)
    return plan, inside, outside, side, origin, gap, window


def _intervals(points, side, origin):
    return tuple(tuple(sorted((origin+side*point.physical_position_interval_px.minimum,
                               origin+side*point.physical_position_interval_px.maximum))) for point in points)


def _domains(plan, inside, outside):
    xs = np.arange(plan.trace_start, plan.trace_stop)
    ys = np.arange(plan.normal_start, plan.normal_stop)
    epsilon = LINE_REGION_ARITHMETIC_EPSILON_PX
    last_inside = np.maximum.reduce([track.bounds(xs)[1] for track in inside])
    first_outside = np.minimum.reduce([track.bounds(xs)[0] for track in outside])
    last_outside = np.maximum.reduce([track.bounds(xs)[1] for track in outside])
    dark_domain = ((ys[:,None]-.5 > last_inside+epsilon) & (ys[:,None]+.5 < first_outside-epsilon))
    exterior_domain = ys[:,None]-.5 > last_outside+epsilon
    return last_inside, first_outside, last_outside, dark_domain, exterior_domain


def _anchor_windows(plan, lattice, inside, outside, side, origin, gap, window, bounds):
    last_inside,first_outside,last_outside,_,_=bounds
    epsilon=LINE_REGION_ARITHMETIC_EPSILON_PX
    for trace in lattice:
        if not plan.trace_start <= trace < plan.trace_stop:
            continue
        inside_raw = _intervals((t.points_by_trace[trace] for t in inside if trace in t.points_by_trace), side, origin)
        outside_raw = _intervals((t.points_by_trace[trace] for t in outside if trace in t.points_by_trace), side, origin)
        if not outside_raw:
            continue
        index = trace-plan.trace_start
        edge_start = math.floor(max(last_outside[index]+.5, *(hi for lo,hi in outside_raw)))+1+gap
        edge_end = edge_start+window
        if edge_end > plan.normal_stop:
            continue
        core = face = None
        if inside_raw:
            lo = max(math.floor(max(hi for lo,hi in inside_raw))+1,
                     math.floor(last_inside[index]+.5+epsilon)+1)
            hi = min(math.ceil(min(lo for lo,hi in outside_raw)), math.ceil(first_outside[index]-.5-epsilon))
            face_end = math.ceil(min(lo for lo,hi in inside_raw))-gap
            face_start = face_end-window
            if hi-lo >= 2 and lo >= plan.normal_start and face_start >= plan.normal_start:
                core,face=(lo,hi),(face_start,face_end)
        yield trace,core,face,(edge_start,edge_end)


def _independent_regions(anchors,lattice):
    return ({spatial_support_region_index(lattice,a.trace) for a in anchors if a.dark_core is not None} == {0,1,2}
            and {spatial_support_region_index(lattice,a.trace) for a in anchors} == {0,1,2})


def _material_levels(anchors):
    dark_cap = max(anchor.dark_cap for anchor in anchors if anchor.dark_core is not None)
    exterior_floor = min(anchor.exterior_floor for anchor in anchors)
    return (dark_cap, exterior_floor) if exterior_floor > dark_cap + 1.0 else None


def _observed_masks(luma, plan, lattice, inside, outside, side, origin, gap, window):
    bounds=_domains(plan,inside,outside)
    anchors=[]
    for trace,core,face,exterior in _anchor_windows(plan,lattice,inside,outside,side,origin,gap,window,bounds):
        index=trace-plan.trace_start

        def column(start, stop):
            return luma[start-plan.normal_start:stop-plan.normal_start,index]

        floor = float(np.quantile(column(*exterior),.10))
        cap = contrast = variation = None
        if core is not None:
            middle=column(*core)
            dark=float(np.quantile(middle,.90))
            delta=min(floor,float(np.quantile(column(*face),.10)))-dark
            texture=float(np.mean(np.abs(np.diff(middle))))
            if delta>texture+1.0:
                cap,contrast,variation=dark,delta,texture
            else:
                core=None
        anchors.append(MaterialAnchors(trace,core,cap,contrast,variation,exterior,floor))
    if not _independent_regions(anchors,lattice):
        return None
    if (levels := _material_levels(anchors)) is None:
        return None
    cap, floor = levels
    dark = bounds[3] & (luma <= cap)
    bright = bounds[4] & (luma >= floor)
    return tuple(anchors), dark, bright


def _connected(mask, plan, anchors, *, exterior):
    components, _ = label(mask)
    ids = []
    for a in anchors:
        pair = a.exterior_window if exterior else a.dark_core
        if pair is not None:
            start,stop = pair
            ids.append(set(components[start-plan.normal_start:stop-plan.normal_start,a.trace-plan.trace_start])-{0})
    if exterior:
        ids.append(set(components[-1])-{0})
    return bool(ids and set.intersection(*ids))


def _pack(mask):
    return np.packbits(mask,bitorder='little').tobytes().hex()


def _unpack(encoded,shape):
    if (type(encoded) is not str or encoded.strip('0123456789abcdef')
            or len(encoded)!=2*((math.prod(shape)+7)//8)):
        raise ValueError('material connectivity lost its complete captured source mask')
    values=np.frombuffer(bytes.fromhex(encoded),dtype=np.uint8)
    pad=-math.prod(shape)%8
    if pad and int(values[-1])>>(8-pad):
        raise ValueError('material connectivity has pixels outside its measured region')
    return np.unpackbits(values,bitorder='little',count=math.prod(shape)).reshape(shape).astype(bool)


def _observably_inward_windows(plan, anchors):
    core_traces = tuple(anchor.trace for anchor in anchors if anchor.dark_core is not None)
    return tuple(window for window in plan.texture_windows
                 if core_traces[0] < window.trace_start and window.trace_stop < core_traces[-1])


def _texture_crossings(pixels, windows):
    spec = CONTENT_OCCUPANCY_MEASUREMENT_SPEC
    measured = {}
    for window in windows:
        if window.raw_id in measured:
            continue
        luma = _native_luma(pixels[window.normal_start:window.normal_stop, window.trace_start:window.trace_stop])
        signals, fractions = _two_dimensional_structure(luma, np.array([0, luma.shape[1]]),
            np.arange(0, luma.shape[0]+1, window.normal_step), spec=spec)
        if (np.all(signals >= spec.minimum_internal_gradient_signal_codes)
                and np.all(fractions >= spec.minimum_second_eigenvalue_fraction)):
            measured[window.raw_id] = NativePhotoMaterialTextureCrossing(window,
                tuple((float(signal), float(fraction)) for signal, fraction in zip(
                    signals[:, 0], fractions[:, 0], strict=True)))
    return tuple(measured.values())


def _witness_groups(registration, role, crossings):
    crossed = {item.window.raw_id for item in crossings}
    refutations = []
    for family_id, members, union in _group_raw_ids(registration, _unanchored(registration, role)):
        raw_id = next((identity for identity in union if identity in crossed), None)
        if raw_id is not None:
            refutations.append(NativePhotoMaterialGroupRefutation(family_id, role, members, union, raw_id))
    return tuple(refutations)


def _native_luma(patch):
    luma = np.empty(patch.shape[:2], dtype=np.float32)
    _luma_u16(patch, luma, np.empty_like(luma), BaseGrayParameters())
    luma /= 257.0
    return luma


def _measure_prepared(field, registration, prepared):
    plan,inside,outside,side,origin,gap,window=prepared
    if field.source_extent!=plan.source_extent:
        raise ValueError('material membership left its registered source')
    pixels=field.source_rgb if plan.boundary_axis==BoundaryAxis.Y else field.source_rgb.transpose(1,0,2)
    if side<0:
        pixels=pixels[::-1]
    luma = _native_luma(pixels[plan.normal_start:plan.normal_stop,plan.trace_start:plan.trace_stop])
    observed=_observed_masks(luma,plan,registration.scope.registered_trace_coordinates_px,
                                      inside,outside,side,origin,gap,window)
    if observed is None:
        return NativePhotoMaterialAttempt(plan,None,())
    anchors,dark,bright=observed
    if not (_connected(dark,plan,anchors,exterior=False) and _connected(bright,plan,anchors,exterior=True)):
        return NativePhotoMaterialAttempt(plan,None,())
    crossings = _texture_crossings(pixels, _observably_inward_windows(plan, anchors))
    observation = NativePhotoMaterialObservation(plan, anchors, _pack(dark), _pack(bright), crossings)
    refutations = _witness_groups(registration, plan.role, crossings)
    return NativePhotoMaterialAttempt(plan,observation,refutations)


def replay_photo_material_membership(attempt,registration,measurement,role,*,visits,memory):
    prepared=_plan(registration,measurement,role)
    if (not isinstance(attempt,NativePhotoMaterialAttempt) or prepared is None or attempt.plan!=prepared[0]
            or attempt.plan.maximum_value_visits>visits or attempt.plan.maximum_temporary_bytes>memory):
        raise ValueError('material membership changed the frozen original request or work allowance')
    plan,inside,outside,side,origin,gap,window=prepared
    if attempt.observation is None:
        if attempt.refutations:
            raise ValueError('material membership borrowed a failed observation')
        return
    observed=attempt.observation
    lattice=registration.scope.registered_trace_coordinates_px
    bounds=_domains(plan,inside,outside)
    expected=tuple(_anchor_windows(plan,lattice,inside,outside,side,origin,gap,window,bounds))
    if (observed.plan!=plan or len(observed.anchors)!=len(expected)
            or not _independent_regions(observed.anchors,lattice)):
        raise ValueError('material membership dropped source regions or their exact plan')
    for anchor,(trace,core,_,exterior) in zip(observed.anchors,expected,strict=True):
        values=(anchor.dark_cap,anchor.dark_contrast,anchor.dark_variation)
        if (anchor.trace!=trace or anchor.exterior_window!=exterior or not 0<=anchor.exterior_floor<=255
                or anchor.dark_core is None and any(value is not None for value in values)
                or anchor.dark_core is not None and (anchor.dark_core!=core or any(
                    value is None or not 0<=value<=255 for value in values)
                    or anchor.dark_contrast<=anchor.dark_variation+1.0)):
            raise ValueError('material observation changed its original complete anchor samples')
    if _material_levels(observed.anchors) is None:
        raise ValueError('material observation no longer separates the strip from the TIFF exterior')
    dark=_unpack(observed.dark_mask_hex,plan.shape)
    bright=_unpack(observed.exterior_mask_hex,plan.shape)
    if (np.any(dark & ~bounds[3]) or np.any(bright & ~bounds[4])
            or not _connected(dark,plan,observed.anchors,exterior=False)
            or not _connected(bright,plan,observed.anchors,exterior=True)):
        raise ValueError('material membership omitted the complete observed connected components')
    windows = _observably_inward_windows(plan, observed.anchors)
    crossings = observed.texture_crossings
    indices = tuple(windows.index(item.window) if item.window in windows else -1 for item in crossings)
    if (-1 in indices or tuple(sorted(set(indices))) != indices
            or len({item.window.raw_id for item in crossings}) != len(crossings)):
        raise ValueError('material membership borrowed or changed a measured in-photo texture crossing')
    refutations = _witness_groups(registration, plan.role, crossings)
    if attempt.refutations!=refutations:
        raise ValueError('material membership changed its original group refutation or witnessed content')


def _apply_material_stage(collection, measurements, source_id, observe):
    from .template_photo_frame_collection import PhotoFrameCrossFailureKind, PhotoFrameInterpretationScope
    from .template_photo_frame_cross import photo_frame_fit_members
    from .template_measurement_plan_model import MAX_CROSS_PAIRS

    if (collection is None or collection.failure_kind!=PhotoFrameCrossFailureKind.MEMBER_AUTHORITY_UNAVAILABLE
            or collection.interpretation_scope!=PhotoFrameInterpretationScope.RESOLVED_PHASE):
        return collection
    work=collection.work
    budget=collection.budget
    remaining=budget.maximum_coherent_role_value_visits-work.source_value_visit_bound
    live=budget.prior_peak_temporary_bytes+collection.live_retained_byte_bound
    retained,peak=0,work.peak_temporary_byte_bound
    qualified_measurements=tuple(m for m in measurements if m.query.purpose in (
        QueryPurpose.CROSS_BASELINE, QueryPurpose.TOP_CORRIDOR, QueryPurpose.BOTTOM_CORRIDOR))
    by_query={m.query.query_id:m for m in qualified_measurements}
    assessments=[]
    attempts=[]
    for assessment in collection.assessments:
        refutations=[]
        registration=assessment.registration
        scope=registration.scope
        if assessment.member_fits is None:
            for role,query in ((BoundaryRole.TOP,scope.original_top_query),(BoundaryRole.BOTTOM,scope.original_bottom_query)):
                measurement=by_query[query.query_id]
                prepared=_plan(registration,measurement,role)
                if prepared is None:
                    continue
                plan=prepared[0]
                memory=budget.maximum_temporary_bytes-live-retained
                if plan.maximum_value_visits>remaining or plan.maximum_temporary_bytes>memory:
                    continue
                if any(s.source_id!=source_id or s.source_extent!=plan.source_extent
                       for s in measurement.peak_trace_sources):
                    raise ValueError('material membership left the original measured source')
                attempt=observe(registration,measurement,role,prepared,remaining,memory)
                attempts.append(attempt)
                remaining-=plan.maximum_value_visits
                peak=max(peak,live+retained+plan.maximum_temporary_bytes)
                retained+=attempt.retained_bytes
                refutations.extend(attempt.refutations)
        if refutations:
            refs=tuple(refutations)
            members=photo_frame_fit_members(assessment.competition,registration,assessment.cross_input,
                                           material_refutations=refs)
            if members is not None:
                fits,groups,coverage,enclosing=members
                assessment=replace(assessment,member_fits=fits,group_member_indices=groups,
                    membership_coverage=coverage,enclosing_member_indices=enclosing,material_refutations=refs)
        assessments.append(assessment)
    if not attempts:
        return collection
    evidence=NativePhotoMaterialStageEvidence(source_id,qualified_measurements,
        work.peak_temporary_byte_bound,work.started_peak_temporary_byte_bound,tuple(attempts))
    peak=max(peak,live+retained)
    if peak>budget.maximum_temporary_bytes:
        raise ValueError('material membership exceeded its complete source memory allocation')
    complete=all(a.member_fits is not None for a in assessments)
    failure=collection.failure_kind
    if complete:
        failure=(None if sum(len(a.member_fits) for a in assessments)<=MAX_CROSS_PAIRS
                 else PhotoFrameCrossFailureKind.CROSS_BOUND_EXCEEDED)
    updated=replace(work,material_value_visit_bound=evidence.value_visits,
        material_retained_byte_bound=retained,retained_byte_bound=work.retained_byte_bound+retained,
        peak_temporary_byte_bound=peak,started_peak_temporary_byte_bound=peak)
    return replace(collection,assessments=tuple(assessments),work=updated,
        failure_kind=failure,material_membership=evidence)


def apply_photo_material_membership(collection,measurements,field):
    return _apply_material_stage(collection,measurements,field.source_id,
        lambda registration,measurement,role,prepared,visits,memory:
            _measure_prepared(field, registration, prepared))


def replay_photo_material_stage(collection,measurements,saved):
    if saved is None:
        return collection
    expected=iter(saved.attempts)

    def observe(registration,measurement,role,prepared,visits,memory):
        attempt=next(expected,None)
        replay_photo_material_membership(attempt,registration,measurement,role,
                                         visits=visits,memory=memory)
        return attempt

    replayed=_apply_material_stage(collection,measurements,saved.source_id,observe)
    if next(expected,None) is not None or replayed.material_membership!=saved:
        raise ValueError('material membership dropped or borrowed a source measurement attempt')
    return replayed


def validate_photo_material_stage(collection, source_id):
    """Replay the same late proof from the ordinary source-owned records."""
    from .template_photo_frame_collection import PhotoFrameCrossFailureKind
    from .template_photo_frame_cross import photo_frame_fit_members

    saved=collection.material_membership
    if saved is None:
        return
    if saved.source_id!=source_id:
        raise ValueError('material membership borrowed another original source')
    base_work=replace(collection.work,material_value_visit_bound=0,material_retained_byte_bound=0,
        retained_byte_bound=collection.work.retained_byte_bound-saved.retained_bytes,
        peak_temporary_byte_bound=saved.prior_peak_temporary_bytes,
        started_peak_temporary_byte_bound=saved.prior_started_peak_temporary_bytes)
    assessments=[]
    for item in collection.assessments:
        if item.material_refutations:
            if photo_frame_fit_members(item.competition,item.registration,item.cross_input) is not None:
                raise ValueError('material membership borrowed an already complete original fit set')
            item=replace(item,member_fits=None,group_member_indices=((),()),
                         membership_coverage=None,enclosing_member_indices=(),material_refutations=())
        assessments.append(item)
    base=replace(collection,assessments=tuple(assessments),work=base_work,material_membership=None,
                 failure_kind=PhotoFrameCrossFailureKind.MEMBER_AUTHORITY_UNAVAILABLE)
    if replay_photo_material_stage(base,saved.measurements,saved)!=collection:
        raise ValueError('material membership changed the complete original Cross attempts or budgets')
