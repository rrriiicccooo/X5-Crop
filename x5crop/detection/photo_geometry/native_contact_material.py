"""Locate continued photo texture across a proposed shared native edge."""

from __future__ import annotations

from dataclasses import dataclass, replace
import math

import cv2
import numpy as np
from scipy.ndimage import label

from ...domain import FiniteInterval, ObservationId, PositiveInterval, WorkspaceExtent
from ...run_local_identity import source_identity_scope
from ..evidence.content_occupancy import SCHARR_DERIVATIVE_NORMALIZATION
from ..evidence.content_occupancy_model import CONTENT_OCCUPANCY_MEASUREMENT_SPEC as CONTENT, ContentOccupancyObservationSet
from .measurement_model import PhotoBoundaryMeasurementSet
from .model import (
    PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC,
    BoundaryAxis,
    BoundaryEvidenceState,
    BoundaryRole,
    MINIMUM_INDEPENDENT_SUPPORT_REGIONS,
    QueryPurpose,
    spatial_support_region_index,
)
from .native_photo_material_membership import (
    NativePhotoMaterialTextureCrossing,
    NativePhotoMaterialTextureWindow,
    _native_luma,
    _pack,
    _texture_crossings,
    _unpack,
)
from .native_contact_photo_span import (
    MeasuredPhotoSpan, collect_contact_photo_spans, measure_contact_photo_span,
    measured_span_refutes_original_edge, measured_span_texture_regions, photo_span_has_one_aperture_width,
    replay_measured_photo_span,
)
from .observation_types import (
    BoundaryEdgeMeasurementBasis, BoundaryEdgeObservation, SeparatorBandMeasurementBasis,
    SeparatorBandObservation, SeparatorMaterialPolarity,
)


@dataclass(frozen=True, slots=True)
class NativeContactExteriorLink:
    anchor_trace: int
    trace_interval: tuple[int, int]
    normal_interval: tuple[int, int]
    mask_hex: str


@dataclass(frozen=True, slots=True)
class NativeContactMaterialAnchor:
    trace: int
    core_start: int
    core_stop: int
    dark_cap: float
    contrast: float
    variation: float


@dataclass(frozen=True, slots=True)
class NativeContactMaterialBoundary:
    boundary_ids: tuple[ObservationId, ...]
    band_id: ObservationId | None
    trace_interval: tuple[int, int]
    material_extent: tuple[int, int]
    anchors: tuple[NativeContactMaterialAnchor, ...]
    dark_cap: float
    mask_hex: str
    outer_link: NativeContactExteriorLink | None = None


@dataclass(frozen=True, slots=True)
class NativeContactTextureObservation:
    raw_id: ObservationId
    query_id: str
    region: int
    window: NativePhotoMaterialTextureWindow
    polarity: int
    response_threshold: float
    connected_feature_hex: str
    cell_signals: tuple[tuple[float, float], ...]


@dataclass(frozen=True, slots=True)
class NativeContactDenseTexturePlan:
    line_id: ObservationId
    query_id: str
    trace_interval: tuple[int, int]
    normal_interval: tuple[int, int]
    trace_step: int
    normal_step: int
    physical_vertex_count: int
    registered_normal_span: int | None = None

    @property
    def trace_sampling_step(self):
        return max(1, self.trace_step // CONTENT.internal_subcells_per_axis)

    @property
    def window_count_bound(self):
        return 2 * len(range(*self.trace_interval, self.trace_sampling_step))

    @property
    def sites(self):
        return ((self.trace_interval[1] - self.trace_interval[0] + 4)
                * (self.normal_interval[1] - self.normal_interval[0] + 4))

    @property
    def value_visits(self):
        trace_span = self.trace_interval[1] - self.trace_interval[0]
        normal_span = self.normal_interval[1] - self.normal_interval[0]
        # Preflight every alignment at full size. Charge both geometry passes
        # and every admissible window, even after an early successful crossing.
        bound = self.window_count_bound * normal_span
        span = self.registered_normal_span
        if span is not None and (type(span) is not int or not 0 <= span <= bound):
            raise ValueError("dense texture window extent exceeds its original line")
        return (8192 + 96 * self.sites + 32 * trace_span * self.physical_vertex_count
                + 512 * self.window_count_bound * self.physical_vertex_count
                + 128 * 4 * self.trace_step * (bound if span is None else span))

    @property
    def temporary_bytes(self):
        trace_span = self.trace_interval[1] - self.trace_interval[0]
        normal_span = self.normal_interval[1] - self.normal_interval[0]
        return (8192 + 72 * self.sites + 256 * self.trace_step * normal_span
                + (32 * trace_span + 64 * self.window_count_bound) * self.physical_vertex_count)


@dataclass(frozen=True, slots=True)
class NativeContactDenseTextureObservation:
    region: int
    window: NativePhotoMaterialTextureWindow
    polarity: int
    response_threshold: float
    connected_feature_hex: str
    cell_signals: tuple[tuple[float, float], ...]


@dataclass(frozen=True, slots=True)
class NativeContactInteriorProof:
    source_id: str
    shared_edge_id: ObservationId
    lower_photo_boundary: NativeContactMaterialBoundary
    upper_photo_boundary: NativeContactMaterialBoundary
    observations: tuple[NativeContactTextureObservation, ...]
    dense_observations: tuple[NativeContactDenseTextureObservation, ...] = ()

    def __post_init__(self):
        evidence = self.observations or self.dense_observations
        if (not self.source_id or not isinstance(self.shared_edge_id, ObservationId)
                or bool(self.observations) == bool(self.dense_observations)
                or len({item.raw_id for item in self.observations}) != len(self.observations)
                or len({item.region for item in evidence}) < 2
                or not any(item.cell_signals for item in evidence)
                or any(item.window.raw_id != self.shared_edge_id or not item.cell_signals
                       for item in self.dense_observations)):
            raise ValueError('contact refutation requires independent original image crossings')


@dataclass(frozen=True, slots=True)
class NativeContactBoundaryRead:
    edge_ids: tuple[ObservationId | None, ObservationId | None]
    value_visits: int
    temporary_bytes: int
    result: NativeContactMaterialBoundary | None

    @property
    def retained_bytes(self):
        result = self.result
        return 2048 if result is None else (4096 + 512*len(result.anchors) + len(result.mask_hex)
            + (0 if result.outer_link is None else 1024 + len(result.outer_link.mask_hex)))


@dataclass(frozen=True, slots=True)
class NativeContactTextureRead:
    shared_edge_id: ObservationId
    value_visits: int
    temporary_bytes: int
    observations: tuple[NativeContactTextureObservation, ...]

    @property
    def retained_bytes(self):
        return 2048+sum(1024+128*len(item.cell_signals)+len(item.connected_feature_hex) for item in self.observations)


@dataclass(frozen=True, slots=True)
class NativeContactDenseTextureRead:
    plan: NativeContactDenseTexturePlan
    observations: tuple[NativeContactDenseTextureObservation, ...]

    @property
    def value_visits(self):
        return self.plan.value_visits

    @property
    def retained_bytes(self):
        return 4096 + sum(1024 + 128 * len(item.cell_signals) + len(item.connected_feature_hex)
                          for item in self.observations)


@dataclass(frozen=True, slots=True)
class NativeContactMaterialStage:
    source_id: str
    source_extent: WorkspaceExtent
    width_range: PositiveInterval
    direction: int
    measurements: tuple[PhotoBoundaryMeasurementSet, ...]
    edges: tuple[BoundaryEdgeObservation, ...]
    bands: tuple[SeparatorBandObservation, ...]
    maximum_visits: int
    maximum_bytes: int
    prior_peak_bytes: int
    boundary_reads: tuple[NativeContactBoundaryRead, ...]
    texture_reads: tuple[NativeContactTextureRead, ...]
    peak_bytes: int
    normal_baseline: PhotoBoundaryMeasurementSet
    competing_contact_ids: tuple[ObservationId, ...]
    prior_snapshot_value_visits: int
    prior_snapshot_peak_bytes: int
    dense_texture_reads: tuple[NativeContactDenseTextureRead, ...] = ()
    photo_span_reads: tuple[MeasuredPhotoSpan, ...] = ()
    photo_span_occupancy: ContentOccupancyObservationSet | None = None
    photo_span_dense_reads: tuple[NativeContactDenseTextureRead, ...] = ()
    competing_overlap_edge_ids: tuple[ObservationId, ...] = ()

    @property
    def value_visit_bound(self):
        return sum(item.value_visits for item in (
            *self.boundary_reads, *self.texture_reads, *self.dense_texture_reads,
            *self.photo_span_reads, *self.photo_span_dense_reads))

    @property
    def retained_bytes(self):
        return (4096 + 512 * len(self.texture_reads)
                + sum(item.retained_bytes for item in (
                    *self.boundary_reads, *self.texture_reads, *self.dense_texture_reads, *self.photo_span_dense_reads))
                + sum(item.plan.retained_bytes for item in self.photo_span_reads)
                + (0 if self.photo_span_occupancy is None else _span_occupancy_bytes(self.photo_span_occupancy)))

    @property
    def source_peak_bytes(self):
        return self.prior_peak_bytes + self.peak_bytes

    def __post_init__(self):
        allowance = (self.maximum_visits, self.maximum_bytes, self.prior_peak_bytes, self.peak_bytes,
                     self.prior_snapshot_value_visits, self.prior_snapshot_peak_bytes)
        if (not isinstance(self.source_id, str) or not self.source_id
                or not isinstance(self.source_extent, WorkspaceExtent) or not isinstance(self.width_range, PositiveInterval)
                or type(self.direction) is not int or self.direction not in (-1, 1)
                or any(type(value) is not int or value < 0 for value in allowance)
                or self.normal_baseline.query.purpose != QueryPurpose.SEQUENCE_BASELINE
                or not self.measurements
                or any(item.query.purpose != QueryPurpose.SEQUENCE_ANCHOR_WINDOW for item in self.measurements)
                or not self.competing_contact_ids
                or tuple(sorted(set(self.competing_contact_ids))) != self.competing_contact_ids
                or not (self.boundary_reads or self.texture_reads or self.photo_span_reads)
                or bool(self.photo_span_reads) != (self.photo_span_occupancy is not None)
                or self.competing_overlap_edge_ids != tuple(sorted(set(self.competing_overlap_edge_ids)))
                or any(read.plan.line_id not in self.competing_overlap_edge_ids for read in self.photo_span_dense_reads)
                or not 0 <= self.retained_bytes <= self.peak_bytes <= self.maximum_bytes
                or not 0 < self.value_visit_bound <= self.maximum_visits
                or len({item.edge_ids for item in self.boundary_reads}) != len(self.boundary_reads)
                or len({item.shared_edge_id for item in self.texture_reads}) != len(self.texture_reads)
                or len({item.plan.line_id for item in self.dense_texture_reads}) != len(self.dense_texture_reads)
                or not {item.plan.line_id for item in self.dense_texture_reads} <= {
                    item.shared_edge_id for item in self.texture_reads if not item.observations}):
            raise ValueError('contact material lost its original source allocation')


def _measurements_by_raw(measurements):
    return {point.transition_id: (item.query, point) for item in measurements for point in item.transitions}


def _observed_points(edge, raw):
    return {point.trace_coordinate_px: (query, point.physical_position_interval_px)
            for identity in edge.transition_ids if (found := raw.get(identity)) is not None
            for query, point in (found,)}


def _limits(edge, traces):
    region = edge.physical_line_region
    position, slope = np.asarray(region.vertices, dtype=np.float64).T
    values = position[:, None] + slope[:, None] * (np.asarray(traces)[None, :] - region.reference_trace_px)
    return values.min(axis=0), values.max(axis=0)


def _dark_extent(ends, points, length, scale):
    """Bound one local strip, including both raw flank windows."""
    left, right = ends
    low = min(edge.full_position_interval_px.minimum for edge in ends if edge is not None)
    high = max(edge.full_position_interval_px.maximum for edge in ends if edge is not None)
    low = min((low, *(p.minimum for side in points for _, p in side.values())))
    high = max((high, *(p.maximum for side in points for _, p in side.values())))
    gap, window = SPEC.transition_gap_px(scale), SPEC.local_window_px(scale)
    start = max(0, math.floor(low) - gap - window*(3 if left is None else 1) - 2)
    stop = min(length, math.ceil(high) + gap + window*(3 if right is None else 1) + 2)
    return start, stop


def _link_exterior(pixels, component, anchors, cap, leading, start, stop, trace_interval, window, edge):
    """Reach the true raster extent through one bounded original trace corridor."""
    min_trace, max_trace = trace_interval
    a,b = (0,stop) if leading else (start,pixels.shape[0])
    for anchor in anchors:
        trace, core_start, core_stop = anchor.trace, anchor.core_start, anchor.core_stop
        lo,hi = max(min_trace,trace-window), min(max_trace,trace+window+1)
        tile = _native_luma(pixels[a:b,lo:hi])
        left, right = _limits(edge,np.arange(lo,hi))
        extent = np.arange(a,b)[:,None]
        if leading:
            tile[core_stop-a:] = np.inf
            tile[extent+.5>=left] = np.inf
        else:
            tile[:core_start-a] = np.inf
            tile[extent-.5<=right] = np.inf
        connected, _ = label(tile <= cap)
        touching_source = set(connected[0 if leading else -1]) - {0}
        if not touching_source:
            continue
        mouth = component[:,lo-min_trace:hi-min_trace]
        filled = connected[start-a:stop-a][mouth]
        common = touching_source.intersection(filled)
        if common:
            return NativeContactExteriorLink(trace,(lo,hi),(a,b),_pack(connected==min(common)))


def _material_geometry(left, right, trace_interval, length, raw, scale):
    min_trace, max_trace = trace_interval
    traces = np.arange(min_trace,max_trace)
    gap, window = SPEC.transition_gap_px(scale), SPEC.local_window_px(scale)
    points = tuple({} if edge is None else _observed_points(edge,raw) for edge in (left,right))
    lower = np.zeros_like(traces,dtype=np.float64) if left is None else _limits(left,traces)[1]
    upper = np.full_like(lower,length) if right is None else _limits(right,traces)[0]
    start, stop = _dark_extent((left,right),points,length,scale)
    if left is None:
        paired_traces = points[1].keys()
    elif right is None:
        paired_traces = points[0].keys()
    else:
        paired_traces = points[0].keys() & points[1].keys()
    windows = []
    for trace in sorted(paired_traces):
        if not min_trace <= trace < max_trace:
            continue
        index = trace - min_trace
        inner_start = start
        inner_stop = stop
        faces = []
        if left is not None:
            _, interval = points[0][trace]
            inner_start = math.floor(max(interval.maximum, lower[index] + .5)) + 1
            face_stop = math.ceil(interval.minimum) - gap
            faces.append((face_stop - window, face_stop))
        if right is not None:
            _, interval = points[1][trace]
            inner_stop = math.ceil(min(interval.minimum, upper[index] - .5))
            face_start = math.floor(interval.maximum) + gap + 1
            faces.append((face_start, face_start + window))
        if left is None:
            inner_start = max(start, inner_stop - window)
        if right is None:
            inner_stop = min(stop, inner_start + window)
        if not (start <= inner_start + 2 <= inner_stop <= stop and all(start <= a < b <= stop for a, b in faces)):
            continue
        windows.append((trace,inner_start,inner_stop,tuple(faces)))
    return start,stop,lower,upper,tuple(windows)


def _dark_domain(start, stop, lower, upper):
    normal_coordinates = np.arange(start,stop)[:,None]
    return (normal_coordinates - .5 > lower) & (normal_coordinates + .5 < upper)


def _dark_front(pixels, left, right, trace_interval, raw, scale, lattice):
    """Observe a belt of film material over the original trace lattice."""
    min_trace, max_trace = trace_interval
    start,stop,lower,upper,windows = _material_geometry(left,right,trace_interval,pixels.shape[0],raw,scale)
    if start>=stop or not windows:
        return None
    luma = _native_luma(pixels[start:stop, min_trace:max_trace])
    anchors = []
    for trace,inner_start,inner_stop,faces in windows:
        index = trace-min_trace
        middle = luma[inner_start-start:inner_stop-start,index]
        cap = float(np.quantile(middle, .90))
        nearest_face = min(float(np.quantile(luma[a-start:b-start, index], .10)) for a,b in faces)
        variation = float(np.mean(np.abs(np.diff(middle))))
        if nearest_face > cap+variation+1.:
            anchors.append(NativeContactMaterialAnchor(trace,inner_start,inner_stop,cap,nearest_face-cap,variation))
    if len({spatial_support_region_index(lattice,anchor.trace) for anchor in anchors}) < 2:
        return None
    cap = max(item.dark_cap for item in anchors)
    dark, _ = label((luma <= cap) & _dark_domain(start,stop,lower,upper))
    common = set.intersection(*(set(dark[a.core_start-start:a.core_stop-start,a.trace-min_trace])-{0} for a in anchors))
    for identity in sorted(common):
        component = dark == identity
        if not np.all(np.any(component, axis=0)):
            continue
        exterior = None
        if left is None or right is None:
            exterior = _link_exterior(pixels,component,anchors,cap,left is None,start,stop,
                                      trace_interval,SPEC.local_window_px(scale),left or right)
            if exterior is None:
                continue
        return tuple(anchors), cap, (start, stop), _pack(component), exterior
    return None


def _lateral_response(pixels, step):
    luma = _native_luma(pixels)
    smooth = cv2.GaussianBlur(luma, (0,0), step/(2*CONTENT.internal_subcells_per_axis),
                              borderType=cv2.BORDER_REFLECT_101)
    return cv2.Scharr(smooth, cv2.CV_32F, 1, 0, scale=SCHARR_DERIVATIVE_NORMALIZATION,
                      borderType=cv2.BORDER_REFLECT_101)[2:-2,2:-2]


def _texture_sites(normal_length, source_bounds, point, query, supported_photo):
    steps = tuple(max(CONTENT.internal_subcells_per_axis, math.floor(axis.minimum*CONTENT.cell_extent_mm))
                  for axis in (query.trace_axis_scale_px_per_mm, query.boundary_axis_scale_px_per_mm))
    stride, depth = steps
    trace = point.trace_coordinate_px
    lattice = query.trace_positions_px
    region = spatial_support_region_index(lattice, trace)
    trace_index = lattice.index(trace)
    adjacent = tuple(abs(trace-lattice[i]) for i in (trace_index-1,trace_index+1) if 0<=i<len(lattice))
    shifts = range(-1, 2) if not adjacent else range(-min(3, min(adjacent)//(2*stride)), min(3, min(adjacent)//(2*stride))+1)
    starts = tuple(dict.fromkeys(x + shift*stride for shift in shifts
                                 for x in (trace-stride+1, trace-stride//2, trace)))
    max_slope = math.tan(math.radians(SPEC.maximum_measurable_line_angle_degrees))
    for start in starts:
        stop = start + stride
        trace_low, trace_high = start-stride, stop+stride
        if not source_bounds[0] <= trace_low < trace_high <= source_bounds[1]:
            continue
        if any(spatial_support_region_index(lattice, x) != region for x in (trace_low,trace_high-1)):
            continue
        guard = max_slope * max(abs(trace-trace_low+.5),abs(trace-trace_high-.5))
        lower = point.physical_position_interval_px.minimum-guard-depth-.5
        upper = point.physical_position_interval_px.maximum+guard+depth+.5
        for offset in (0,(depth+1)//2):
            a = offset + depth*math.floor((lower-offset)/depth)
            b = offset + depth*math.ceil((upper-offset)/depth)
            if supported_photo.minimum < a-2.5 and b+2.5 < supported_photo.maximum and 2 <= a < b <= normal_length-2:
                yield region, NativePhotoMaterialTextureWindow(point.transition_id,start,stop,a,b,depth)


def _texture_plan(length, edge, raw, trace_interval, photo):
    if any(identity not in raw for identity in edge.transition_ids):
        return ()
    return tuple((query.query_id, tuple(_texture_sites(length,trace_interval,point,query,photo)))
                 for identity in edge.transition_ids for query,point in (raw[identity],))


def _texture_work_area(window):
    stride = window.trace_stop-window.trace_start
    return 8 * stride * (window.normal_stop-window.normal_start+4)


def _texture_exterior_key(window):
    return window.normal_start-2, window.normal_stop+2, window.trace_stop-window.trace_start


def _exterior_response_threshold(pixels, first, last, stride):
    flanks = tuple(np.abs(_lateral_response(pixels[first:last, side], stride))
                   for side in (slice(0, 2 * stride), slice(-2 * stride, None)))
    return max(1.0, *(float(np.quantile(flank, .99)) + 1 / 257 for flank in flanks))


def _crossing_component(response, stride, sign, cutoff):
    components, _ = label(sign * response >= cutoff)
    centre = components[:, stride-2:2*stride-2]
    shared = (set(components[0]) & set(components[-1]) & set(centre.ravel())) - {0}
    return None if not shared else components == min(shared)


def _observe_texture(pixels, plan):
    observed = []
    exterior_cutoffs = {}
    for query_id, candidates in plan:
        selected = None
        for region, candidate in candidates:
            stride = candidate.trace_stop - candidate.trace_start
            a, b = candidate.normal_start - 2, candidate.normal_stop + 2
            r = _lateral_response(
                pixels[a:b, candidate.trace_start - stride:candidate.trace_stop + stride], stride,
            )
            # The threshold uses the true border of the source raster. The
            # one-code floor also applies to saturated carrier pixels.
            key = _texture_exterior_key(candidate)
            cutoff = exterior_cutoffs.get(key)
            if cutoff is None:
                cutoff = _exterior_response_threshold(pixels, a, b, stride)
                exterior_cutoffs[key] = cutoff
            for sign in (-1, 1):
                feature = _crossing_component(r, stride, sign, cutoff)
                if feature is not None:
                    crossings = _texture_crossings(pixels,(candidate,))
                    signals = () if not crossings else crossings[0].cell_signals
                    if selected is None or signals:
                        selected = NativeContactTextureObservation(candidate.raw_id,query_id,region,candidate,
                            sign,cutoff,_pack(feature),signals)
                    break
            if selected is not None and selected.cell_signals:
                break
        if selected is not None:
            observed.append(selected)
    regions = {item.region for item in observed}
    return tuple(observed) if len(regions)>=2 and any(item.cell_signals for item in observed) else ()


def _dense_texture_plan(length, trace_length, edge, trace_interval, photo, query):
    stride, depth = (max(CONTENT.internal_subcells_per_axis, math.floor(axis.minimum * CONTENT.cell_extent_mm))
                     for axis in (query.trace_axis_scale_px_per_mm, query.boundary_axis_scale_px_per_mm))
    start = max(2, trace_interval[0], min(edge.trace_coordinates_px))
    stop = min(trace_length - 2, trace_interval[1], max(edge.trace_coordinates_px) + 1)
    if stop - start < 3 * stride:
        return None
    low, high = _limits(edge, (start - .5, stop - .5))
    first = math.floor(low.min()) - 2 * depth - 2
    last = math.ceil(high.max()) + 2 * depth + 2
    if not (2 <= first < last <= length - 2 and photo.minimum < first - 2.5 and last + 2.5 < photo.maximum):
        return None
    return NativeContactDenseTexturePlan(edge.observation_id, query.query_id, (start, stop), (first, last),
                                        stride, depth, len(edge.physical_line_region.vertices))


def _dense_texture_windows(plan, edge, lattice):
    stride, depth = plan.trace_step, plan.normal_step
    first_trace, last_trace = plan.trace_interval
    centers = np.arange(first_trace, last_trace, plan.trace_sampling_step)
    starts = centers - stride // 2
    endpoints = np.stack((starts - stride - .5, starts + 2 * stride - .5), axis=1)
    lower, upper = _limits(edge, endpoints.reshape(-1))
    lowers = lower.reshape(-1, 2).min(axis=1)
    uppers = upper.reshape(-1, 2).max(axis=1)
    for start, low, high in zip(starts.tolist(), lowers, uppers, strict=True):
        left = start - stride
        stop = start + stride
        right = stop + stride
        if not first_trace <= left < right <= last_trace:
            continue
        region = spatial_support_region_index(lattice, left)
        if spatial_support_region_index(lattice, right - 1) != region:
            continue
        for offset in (0, (depth + 1) // 2):
            first = offset + depth * math.floor((low - depth - .5 - offset) / depth)
            last = offset + depth * math.ceil((high + depth + .5 - offset) / depth)
            if plan.normal_interval[0] <= first < last <= plan.normal_interval[1]:
                yield region, NativePhotoMaterialTextureWindow(plan.line_id, start, stop, first, last, depth)


def _registered_dense_plan(plan, edge, lattice):
    span = sum(window.normal_stop - window.normal_start
               for _, window in _dense_texture_windows(plan, edge, lattice))
    return replace(plan, registered_normal_span=span)


def _dense_crossing_columns(response, plan, edge, cutoff):
    start, stop = plan.trace_interval
    first, last = plan.normal_interval
    lower, upper = _limits(edge, np.arange(start, stop))
    normal = np.arange(first, last)[:, None]
    before = normal + plan.normal_step + .5 < lower
    after = normal - plan.normal_step - .5 > upper
    for sign in (-1, 1):
        components, count = label(sign * response >= cutoff)
        before_ids = np.zeros(count + 1, dtype=bool)
        after_ids = np.zeros_like(before_ids)
        before_ids[components[before]] = True
        after_ids[components[after]] = True
        crosses_line = before_ids & after_ids
        crosses_line[0] = False
        yield sign, np.any(crosses_line[components], axis=0)


def _observe_dense_texture(pixels, plan, edge, lattice):
    start, stop = plan.trace_interval
    first, last = plan.normal_interval
    stride = plan.trace_step
    response = _lateral_response(pixels[first-2:last+2, start-2:stop+2], stride)
    cutoff = _exterior_response_threshold(pixels, first - 2, last + 2, stride)
    viable = tuple(_dense_crossing_columns(response, plan, edge, cutoff))
    observed = {}
    for region, window in _dense_texture_windows(plan, edge, lattice):
        if region in observed:
            continue
        left, right = window.trace_start - start, window.trace_stop - start
        top, bottom = window.normal_start - first, window.normal_stop - first
        local = response[top:bottom, left-stride+2:right+stride-2]
        for sign, columns in viable:
            if not np.any(columns[left:right]):
                continue
            feature = _crossing_component(local, stride, sign, cutoff)
            if feature is None:
                continue
            crossings = _texture_crossings(pixels, (window,))
            if crossings:
                observed[region] = NativeContactDenseTextureObservation(
                    region, window, sign, cutoff, _pack(feature), crossings[0].cell_signals)
                break
        if len(observed) >= 2:
            return tuple(observed.values())
    return ()


def _span_occupancy_bytes(occupancy):
    return 8192 + 768 * len(occupancy.observations) + 256 * occupancy.occupied_cell_count


def _contact_stage(source_id, source_extent, width_range, direction, contacts, edges, bands, measurements, normal_baseline, *,
                   competing_contact_ids, maximum_visits, maximum_bytes, prior_peak_bytes,
                   prior_snapshot_value_visits, prior_snapshot_peak_bytes, read_boundary, read_texture, read_dense_texture,
                   occupancy=None, read_photo_span=None, read_photo_span_dense=None, competing_overlap_edge_ids=()):
    from .template_direct_role_authority import intrinsic_direct_role_authority_bases

    if not set(competing_contact_ids) <= {item.observation_id for item in contacts}:
        raise ValueError('contact material borrowed an unregistered phase competitor')
    if not competing_contact_ids or not bands:
        return (),None
    baseline = next((m.query for m in measurements if m.query.purpose==QueryPurpose.SEQUENCE_ANCHOR_WINDOW),None)
    if baseline is None:
        return (),None
    if baseline.boundary_axis == BoundaryAxis.Y:
        length, trace_length = source_extent.height, source_extent.width
    else:
        length, trace_length = source_extent.width, source_extent.height
    trace_span = (baseline.trace_positions_px[0], baseline.trace_positions_px[-1]+1)
    if trace_span[1]-trace_span[0]<3*CONTENT.internal_subcells_per_axis:
        return (),None
    raw = _measurements_by_raw(measurements)
    direct = intrinsic_direct_role_authority_bases(edges,measurements)
    native = {e.observation_id:e for e in edges if e.physical_line_region is not None and e.observation_id in direct}
    source_edges = {edge.observation_id: edge for edge in edges
                    if edge.physical_line_region is not None
                    and edge.measurement_basis == BoundaryEdgeMeasurementBasis.DIRECT_TRACE}
    bracket_edges = dict(native)
    start_role, end_role = ((BoundaryRole.START,BoundaryRole.END) if direction>0
                            else (BoundaryRole.END,BoundaryRole.START))
    band_pairs = {}
    for band in bands:
        if (band.evidence_state != BoundaryEvidenceState.SUPPORT
                or band.material_polarity != SeparatorMaterialPolarity.DARK
                or band.material_support_region_count < MINIMUM_INDEPENDENT_SUPPORT_REGIONS):
            continue
        ids = band.left_edge_observation_id, band.right_edge_observation_id
        # A partial face can locate a measurement of its own registered
        # material band. The measured belt and the texture crossing the
        # proposed contact still have to qualify. Contact edges keep their own
        # full intrinsic coordinate check.
        pair = tuple(native.get(identity) or (
            source_edges.get(identity) if band.measurement_basis == SeparatorBandMeasurementBasis.DIRECT_TRACE else None)
            for identity in ids)
        if (all(pair)
                and pair[0].qualified_anchor_roles==(end_role,) and pair[1].qualified_anchor_roles==(start_role,)
                and pair[0].full_position_interval_px.maximum < pair[1].full_position_interval_px.minimum):
            band_pairs.setdefault(tuple(e.observation_id for e in pair), []).append(band)
            bracket_edges.update((edge.observation_id, edge) for edge in pair)
    if not band_pairs:
        return (),None
    endpoint_options = {}
    for key, same_pair in band_pairs.items():
        chosen = min(same_pair,key=lambda item:str(item.observation_id))
        for edge_id in key:
            endpoint_options.setdefault(edge_id,[]).append((key,chosen.observation_id))
    brackets = {key:options[0] for key,options in endpoint_options.items() if len(options)==1}
    extent_order = sorted(native.values(),key=lambda e:e.full_position_interval_px.minimum)
    if extent_order and extent_order[0].qualified_anchor_roles==(start_role,):
        edge = extent_order[0]
        if edge.observation_id not in endpoint_options:
            brackets[edge.observation_id] = ((None,edge.observation_id),None)
    if extent_order and extent_order[-1].qualified_anchor_roles==(end_role,):
        edge = extent_order[-1]
        if edge.observation_id not in endpoint_options:
            brackets[edge.observation_id] = ((edge.observation_id,None),None)

    boundary_cache = {}
    boundary_reads,texture_reads = [],[]
    dense_pending = []
    dense_reads = []
    spent,retained,peak = 0,4096,0
    scale = baseline.boundary_axis_scale_px_per_mm.maximum
    proof = []
    for contact in contacts:
        if contact.observation_id not in competing_contact_ids:
            continue
        edge = native.get(contact.physical_edge_id)
        if edge is None:
            continue
        domain = edge.full_position_interval_px
        prior = [bracket_edges[key] for key in brackets if bracket_edges[key].qualified_anchor_roles==(start_role,)
                 and bracket_edges[key].full_position_interval_px.maximum<domain.minimum]
        following = [bracket_edges[key] for key in brackets if bracket_edges[key].qualified_anchor_roles==(end_role,)
                     and bracket_edges[key].full_position_interval_px.minimum>domain.maximum]
        if not prior or not following:
            continue
        left = max(prior,key=lambda e:e.full_position_interval_px.maximum)
        right = min(following,key=lambda e:e.full_position_interval_px.minimum)
        original_width = FiniteInterval(right.full_position_interval_px.minimum-left.full_position_interval_px.maximum,
            right.full_position_interval_px.maximum-left.full_position_interval_px.minimum)
        if (original_width.minimum < width_range.minimum or original_width.minimum > width_range.maximum
                or original_width.maximum >= 2*width_range.minimum):
            continue
        trace_bounds = (trace_span[0]-.5,trace_span[1]+.5)
        low = float(_limits(left,trace_bounds)[1].max())
        high = float(_limits(right,trace_bounds)[0].min())
        if not low < domain.minimum < domain.maximum < high:
            continue
        witnesses=[]
        for member in (left,right):
            pair, band_id=brackets[member.observation_id]
            if pair not in boundary_cache:
                first,last=(bracket_edges.get(identity) for identity in pair)
                ends = (first,last)
                points = tuple({} if e is None else _observed_points(e,raw) for e in ends)
                outer_low, outer_high = _dark_extent(ends,points,length,scale)
                sites = max(0,outer_high-outer_low)*(trace_span[1]-trace_span[0])
                link_length = (outer_high if first is None else length-outer_low if last is None else 0)
                link_sites = link_length*(2*SPEC.local_window_px(scale)+1)
                visits = 32*(sites+link_sites*sum(len(side) for side in points))+8192
                temporary = 24*(sites+link_sites)+8192
                if spent+visits>maximum_visits or retained+temporary>maximum_bytes:
                    break
                stored = read_boundary(pair,band_id,first,last,trace_span,raw,scale,baseline.trace_positions_px)
                read = NativeContactBoundaryRead(pair,visits,temporary,stored)
                boundary_reads.append(read)
                boundary_cache[pair] = stored
                spent += visits
                peak = max(peak,retained+temporary)
                retained += read.retained_bytes
            result=boundary_cache[pair]
            if result is None:
                break
            witnesses.append(result)
        if len(witnesses)!=2:
            continue
        texture_plan = _texture_plan(length,edge,raw,trace_span,FiniteInterval(low,high))
        windows = tuple(window for _, cases in texture_plan for _, window in cases)
        areas = tuple(_texture_work_area(window) for window in windows)
        if not areas:
            continue
        # The central response and two-direction check can run for every
        # window. An identical pair of original TIFF flanks is read once
        # per edge and contributes one work reservation.
        unique_flanks = set(map(_texture_exterior_key, windows))
        flank_sites = sum(4 * stride * (b-a) for a, b, stride in unique_flanks)
        reserve = 8192 + 128 * (sum(areas)//2 + flank_sites)
        temporary = 8192+32*max(areas)+sum(1024+area//4 for area in areas)
        if spent+reserve>maximum_visits or retained+temporary>maximum_bytes:
            continue
        texture = read_texture(edge.observation_id,texture_plan)
        read = NativeContactTextureRead(edge.observation_id,reserve,temporary,texture)
        texture_reads.append(read)
        spent += reserve
        peak = max(peak,retained+temporary)
        retained += read.retained_bytes+512
        if texture:
            proof.append(NativeContactInteriorProof(source_id,contact.physical_edge_id,*witnesses,texture))
        else:
            dense_pending.append((edge, tuple(witnesses), FiniteInterval(low, high)))
    for edge, witnesses, interior in dense_pending:
        plan = _dense_texture_plan(length, trace_length, edge, trace_span, interior, baseline)
        if (plan is None or spent + plan.value_visits > maximum_visits
                or retained + plan.temporary_bytes > maximum_bytes):
            continue
        plan = _registered_dense_plan(plan, edge, baseline.trace_positions_px)
        dense = read_dense_texture(plan, edge, baseline.trace_positions_px)
        read = NativeContactDenseTextureRead(plan, dense)
        dense_reads.append(read)
        spent += read.value_visits
        peak = max(peak, retained + plan.temporary_bytes)
        retained += read.retained_bytes
        if dense:
            proof.append(NativeContactInteriorProof(source_id, edge.observation_id, *witnesses, (), dense))
    span_reads, span_dense = [], []
    if occupancy is not None and read_photo_span is not None:
        proved = {item.shared_edge_id for item in proof}
        unresolved = tuple(native[contact.physical_edge_id] for contact in contacts
                           if contact.observation_id in competing_contact_ids
                           and contact.physical_edge_id in native and contact.physical_edge_id not in proved)
        if unresolved:
            raw_positions = {identity: item[1] for identity, item in raw.items()}
            plans = collect_contact_photo_spans(source_id, source_extent, baseline, native, bands, raw_positions,
                                                width_range, unresolved, direction=direction)
            occupancy_bytes = _span_occupancy_bytes(occupancy)
            for plan, relevant in plans:
                remaining = maximum_visits - spent
                live = retained + (0 if span_reads else occupancy_bytes)
                if plan.initial_visits > remaining or live + plan.temporary_bytes > maximum_bytes:
                    continue
                measured = read_photo_span(plan, remaining)
                if measured.plan != plan:
                    raise ValueError('photo span read changed its registered original scope')
                span_reads.append(measured)
                components = replay_measured_photo_span(measured, remaining)
                retained = live + plan.retained_bytes
                peak = max(peak, live + plan.temporary_bytes)
                spent += measured.value_visits
                if components is None or not photo_span_has_one_aperture_width(
                        components, plan.registered_traces, width_range):
                    continue
                interior = FiniteInterval(max(value.maximum for _, value in components.open_faces),
                                          min(value.minimum for _, value in components.close_faces))
                interior_proofs = []
                for edge in relevant:
                    value = measured_span_refutes_original_edge(components, plan, edge, occupancy, raw_positions)
                    if value is None:
                        continue
                    dense_plan = (_dense_texture_plan(length, trace_length, edge, trace_span, interior, baseline)
                                  if edge.observation_id in competing_overlap_edge_ids else None)
                    live = retained + components.photo.nbytes
                    if (read_photo_span_dense is not None and dense_plan is not None
                            and spent + dense_plan.value_visits <= maximum_visits
                            and live + dense_plan.temporary_bytes <= maximum_bytes):
                        dense_plan = _registered_dense_plan(dense_plan, edge, baseline.trace_positions_px)
                        dense = read_photo_span_dense(dense_plan, edge, baseline.trace_positions_px)
                        read = NativeContactDenseTextureRead(dense_plan, dense)
                        span_dense.append(read)
                        spent += read.value_visits
                        peak = max(peak, live + dense_plan.temporary_bytes)
                        retained += read.retained_bytes
                        value = replace(value, dense_crossing_regions=measured_span_texture_regions(
                            components, plan, edge, dense))
                    interior_proofs.append(value)
                if interior_proofs:
                    proof.extend(interior_proofs)
                    # Recompute the original phase before using an unrelated
                    # contact predicted by the earlier competition.
                    break
    if not (boundary_reads or texture_reads or span_reads):
        return (),None
    stage = NativeContactMaterialStage(source_id,source_extent,width_range,direction,measurements,edges,bands,
        maximum_visits,maximum_bytes,prior_peak_bytes,tuple(boundary_reads),tuple(texture_reads),max(peak,retained),
        normal_baseline, competing_contact_ids, prior_snapshot_value_visits, prior_snapshot_peak_bytes,
        tuple(dense_reads), tuple(span_reads), occupancy if span_reads else None, tuple(span_dense),
        competing_overlap_edge_ids)
    return tuple(proof),stage


def observe_native_contact_interiors(field, contacts, edges, bands, measurements, template, normal_baseline, *,
                                     competing_contact_ids, maximum_visits, maximum_bytes, prior_peak_bytes,
                                     prior_snapshot_value_visits, prior_snapshot_peak_bytes, occupancy=None,
                                     competing_overlap_edge_ids=()):
    """Read the original film frames around registered shared edges once."""
    query = next((m.query for m in measurements if m.query.purpose==QueryPurpose.SEQUENCE_ANCHOR_WINDOW),None)
    if query is None:
        return (),None
    pixels = field.source_rgb if query.boundary_axis==BoundaryAxis.Y else field.source_rgb.transpose(1,0,2)

    def read_boundary(pair,band_id,first,last,trace_span,raw,scale,trace_positions):
        sample = _dark_front(pixels,first,last,trace_span,raw,scale,trace_positions)
        if sample is None:
            return None
        traces,cap,extent,mask,exterior = sample
        return NativeContactMaterialBoundary(tuple(identity for identity in pair if identity is not None),
                                             band_id,trace_span,extent,traces,cap,mask,exterior)

    return _contact_stage(field.source_id,field.source_extent,template.frame_width_px,template.direction,
        contacts,edges,bands,measurements,normal_baseline,maximum_visits=maximum_visits,maximum_bytes=maximum_bytes,
        prior_peak_bytes=prior_peak_bytes, competing_contact_ids=competing_contact_ids,
        prior_snapshot_value_visits=prior_snapshot_value_visits, prior_snapshot_peak_bytes=prior_snapshot_peak_bytes,
        read_boundary=read_boundary,
        read_texture=lambda _identity,plan: _observe_texture(pixels,plan),
        read_dense_texture=lambda plan, edge, lattice: _observe_dense_texture(pixels, plan, edge, lattice),
        occupancy=occupancy,
        read_photo_span=lambda plan, remaining: measure_contact_photo_span(field.source_rgb, plan, remaining),
        read_photo_span_dense=lambda plan, edge, lattice: _observe_dense_texture(pixels, plan, edge, lattice),
        competing_overlap_edge_ids=competing_overlap_edge_ids)


def _validate_boundary_read(saved,first,last,trace_span,length,raw,scale,lattice,band_id):
    if saved is None:
        return
    start, stop, lower, upper, windows = _material_geometry(first,last,trace_span,length,raw,scale)
    min_trace,max_trace = trace_span
    expected = {trace:(a,b) for trace,a,b,_ in windows}
    anchors = saved.anchors
    if (saved.boundary_ids != tuple(e.observation_id for e in (first,last) if e is not None)
            or saved.band_id != band_id or saved.trace_interval != trace_span or saved.material_extent != (start,stop)
            or len({spatial_support_region_index(lattice,a.trace) for a in anchors})<2
            or tuple(sorted({a.trace for a in anchors})) != tuple(a.trace for a in anchors)
            or any(expected.get(a.trace)!=(a.core_start,a.core_stop)
                   or not 0<=a.dark_cap<=255 or not 0<=a.variation<a.contrast-1.<=254 for a in anchors)
            or saved.dark_cap!=max(a.dark_cap for a in anchors)):
        raise ValueError('contact material changed its original source phase or anchor statistics')
    mask = _unpack(saved.mask_hex,(stop-start,max_trace-min_trace))
    if (np.any(mask & ~_dark_domain(start,stop,lower,upper)) or not np.all(np.any(mask,axis=0))
            or label(mask)[1]!=1 or any(not np.any(mask[a.core_start-start:a.core_stop-start,a.trace-min_trace])
                                      for a in anchors)):
        raise ValueError('contact material lost the observed boundary component')
    outer=saved.outer_link
    if (outer is not None)!=(first is None or last is None):
        raise ValueError('contact material changed the real exterior edge requirement')
    if outer is None:
        return
    leading=first is None
    a,b=(0,stop) if leading else (start,length)
    width=SPEC.local_window_px(scale)
    lo,hi=max(min_trace,outer.anchor_trace-width),min(max_trace,outer.anchor_trace+width+1)
    anchor=next((item for item in anchors if item.trace==outer.anchor_trace),None)
    if anchor is None or outer.trace_interval!=(lo,hi) or outer.normal_interval!=(a,b):
        raise ValueError('contact material moved its exterior corridor beyond its original anchor')
    connected=_unpack(outer.mask_hex,(b-a,hi-lo))
    edge_lo,edge_hi=_limits(first or last,np.arange(lo,hi))
    extent=np.arange(a,b)[:,None]
    outside = ((extent+.5<edge_lo)&(extent<anchor.core_stop) if leading else
               (extent-.5>edge_hi)&(extent>=anchor.core_start))
    if (np.any(connected & ~outside) or label(connected)[1]!=1 or not np.any(connected[0 if leading else -1])
            or not np.any(connected[start-a:stop-a] & mask[:,lo-min_trace:hi-min_trace])):
        raise ValueError('contact material lost the measured connection to the true TIFF edge')


def _validate_texture_read(observations,plan):
    if not observations:
        return
    entries = {(query_id,region,window) for query_id,cases in plan for region,window in cases}
    if (len({o.raw_id for o in observations})!=len(observations) or len({o.region for o in observations})<2
            or not any(o.cell_signals for o in observations)):
        raise ValueError('contact refutation lacks independent native texture regions')
    for item in observations:
        window=item.window
        if (item.query_id,item.region,window) not in entries or window.raw_id!=item.raw_id:
            raise ValueError('contact texture changed its original full raw window')
        _validate_texture_crossing(item)


def _validate_texture_crossing(item):
    if item.polarity not in (-1, 1) or not 1 <= item.response_threshold <= 255:
        raise ValueError('contact texture changed its measured polarity or cutoff')
    window = item.window
    stride = window.trace_stop - window.trace_start
    feature = _unpack(item.connected_feature_hex, (window.normal_stop - window.normal_start, 3 * stride - 4))
    if (label(feature)[1] != 1 or not (np.any(feature[0]) and np.any(feature[-1])
                                       and np.any(feature[:, stride-2:2*stride-2]))):
        raise ValueError('contact texture lost its measured same-sign crossing')
    if item.cell_signals:
        NativePhotoMaterialTextureCrossing(window, item.cell_signals)


def _validate_dense_texture_read(observations, plan, edge, lattice):
    if not observations:
        return
    if (len(observations) != 2 or len({item.region for item in observations}) != 2
            or len({item.response_threshold for item in observations}) != 1):
        raise ValueError('dense contact texture lost its independent regions or common source cutoff')
    expected = {(item.region, item.window) for item in observations}
    if len(expected.intersection(_dense_texture_windows(plan, edge, lattice))) != len(expected):
        raise ValueError('dense contact texture left its complete registered line')
    for item in observations:
        if not item.cell_signals:
            raise ValueError('dense contact texture lacks a full native content column')
        _validate_texture_crossing(item)


def replay_native_contact_material(stage, source_id, source_extent, contacts):
    """Recompile the recorded original measurement scopes, reads and costs."""
    from .template_contact import observe_contact_edges

    if stage is None:
        if any(item.interior_refutation is not None for item in contacts):
            raise ValueError('contact refutation borrowed an unrecorded source measurement')
        return
    if stage.source_id!=source_id or stage.source_extent!=source_extent:
        raise ValueError('contact stage borrowed another TIFF')
    registered_contacts = tuple(
        ("contact-edge", (item.physical_edge_id, tuple(basis.value for basis in item.authority_bases)),
         str(item.observation_id))
        for item in contacts
    )
    with source_identity_scope(registered_keys=registered_contacts):
        original = observe_contact_edges(stage.edges, stage.bands, stage.measurements)
    if original != tuple(replace(item, interior_refutation=None) for item in contacts):
        raise ValueError('contact stage changed the original shared-edge search')
    baseline = stage.measurements[0].query
    length = source_extent.height if baseline.boundary_axis==BoundaryAxis.Y else source_extent.width
    boundaries = iter(stage.boundary_reads)
    textures = iter(stage.texture_reads)
    dense_textures = iter(stage.dense_texture_reads)
    spans = iter(stage.photo_span_reads)
    span_dense = iter(stage.photo_span_dense_reads)

    def read_boundary(pair,band_id,first,last,trace_span,raw,scale,lattice):
        read = next(boundaries,None)
        if read is None or read.edge_ids!=pair:
            raise ValueError('contact material stage omitted or reordered a started read')
        _validate_boundary_read(read.result,first,last,trace_span,length,raw,scale,lattice,band_id)
        return read.result

    def read_texture(edge_id,plan):
        read = next(textures,None)
        if read is None or read.shared_edge_id!=edge_id:
            raise ValueError('contact material omitted or reordered an original texture read')
        _validate_texture_read(read.observations,plan)
        return read.observations

    def read_dense_texture(plan, edge, lattice):
        read = next(dense_textures, None)
        if read is None or read.plan != plan:
            raise ValueError('contact material omitted or reordered the dense line measurement')
        _validate_dense_texture_read(read.observations, plan, edge, lattice)
        return read.observations

    def read_span(plan, remaining):
        read = next(spans, None)
        if read is None or read.plan != plan or read.value_visits > remaining:
            raise ValueError('contact material omitted, reordered or overspent an original photo span')
        return read

    def read_span_dense(plan, edge, lattice):
        read = next(span_dense, None)
        if read is None or read.plan != plan:
            raise ValueError('contact material omitted or reordered an original photo span texture read')
        _validate_dense_texture_read(read.observations, plan, edge, lattice)
        return read.observations

    proofs, replayed = _contact_stage(source_id,source_extent,stage.width_range,stage.direction,original,
        stage.edges,stage.bands,stage.measurements,stage.normal_baseline,
        competing_contact_ids=stage.competing_contact_ids,
        maximum_visits=stage.maximum_visits,maximum_bytes=stage.maximum_bytes,
        prior_peak_bytes=stage.prior_peak_bytes, prior_snapshot_value_visits=stage.prior_snapshot_value_visits,
        prior_snapshot_peak_bytes=stage.prior_snapshot_peak_bytes, read_boundary=read_boundary,read_texture=read_texture,
        read_dense_texture=read_dense_texture, occupancy=stage.photo_span_occupancy,
        read_photo_span=read_span, read_photo_span_dense=read_span_dense,
        competing_overlap_edge_ids=stage.competing_overlap_edge_ids)
    actual = {item.shared_edge_id:item for item in proofs}
    if (replayed!=stage or next(boundaries,None) is not None or next(textures,None) is not None
            or next(dense_textures, None) is not None or next(spans, None) is not None or next(span_dense, None) is not None
            or any(item.interior_refutation!=actual.get(item.physical_edge_id) for item in contacts)):
        raise ValueError('contact material changed its original proof, source work or complete contact universe')
