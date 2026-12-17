"""Connect both original faces of a registered separator on the native raster."""

from dataclasses import dataclass, replace
import math

import numpy as np
from scipy.ndimage import label

from ...domain import FiniteInterval, ObservationId
from .cross_height_transition_measurement import spatial_region_trace_ordinals
from .line_observations import PhysicalLineRegion
from .model import BoundaryAxis, BoundaryEvidenceState, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC
from .native_exterior_cross_support import NATIVE_CODE, _signed_flank_contrast
from .native_frame_rails import (
    FrameRailRead, FrameRailSamplingEnclosure, frame_rail_plans, observe_frame_rail, validate_frame_rail_read,
)
from .native_photo_material_membership import _native_luma, _pack, _unpack
from .observation_types import NativeSeparatorGapBound
from .robust_line_fit import _clip_line_region


@dataclass(frozen=True, slots=True)
class SeparatorRailParent:
    observation_id: ObservationId
    polarity: int
    original_region: PhysicalLineRegion
    transition_ids: tuple[ObservationId, ...]
    original_samples: tuple[tuple[int, FiniteInterval], ...]

    def __post_init__(self) -> None:
        if (not isinstance(self.observation_id, ObservationId) or type(self.polarity) is not int
                or self.polarity not in (-1, 1) or not isinstance(self.original_region, PhysicalLineRegion)
                or not self.transition_ids or len(set(self.transition_ids)) != len(self.transition_ids)
                or not all(isinstance(identity, ObservationId) for identity in self.transition_ids)
                or len(self.original_samples) != len(self.transition_ids)
                or any(type(trace) is not int or not isinstance(position, FiniteInterval)
                       for trace, position in self.original_samples)):
            raise ValueError("native separator rail lost the original raw parent")


@dataclass(frozen=True, slots=True)
class NativeSeparatorRailPlan:
    band_id: ObservationId
    registration_query_id: str
    boundary_axis: BoundaryAxis
    lane_trace_interval: tuple[int, int]
    trace_interval: tuple[int, int]
    coordinate_interval: tuple[int, int]
    registered_traces: tuple[int, ...]
    trace_stride: int
    kernel: int
    left: SeparatorRailParent
    right: SeparatorRailParent

    def __post_init__(self) -> None:
        y0, y1 = self.trace_interval
        x0, x1 = self.coordinate_interval
        if (not isinstance(self.band_id, ObservationId) or not isinstance(self.boundary_axis, BoundaryAxis)
                or not isinstance(self.registration_query_id, str) or not self.registration_query_id
                or any(type(value) is not int for value in (
                    x0, x1, y0, y1, *self.lane_trace_interval, self.trace_stride, self.kernel))
                or not 0 <= x0 < x1 or not 0 <= y0 < y1
                or y0 != self.lane_trace_interval[0] or y1 > self.lane_trace_interval[1]
                or self.trace_stride <= 0 or (y1 - y0) % self.trace_stride
                or self.kernel <= 0 or x1 - x0 <= 2 * self.kernel
                or not spatial_region_trace_ordinals(self.registered_traces)
                or tuple(sorted(set(self.registered_traces))) != self.registered_traces
                or any(type(trace) is not int or not y0 <= trace < y1 for trace in self.registered_traces)
                or not isinstance(self.left, SeparatorRailParent) or not isinstance(self.right, SeparatorRailParent)
                or self.left.observation_id == self.right.observation_id or self.left.polarity != -self.right.polarity
                or self.left.original_region.reference_trace_px != self.right.original_region.reference_trace_px
                or any(trace not in self.registered_traces for parent in (self.left, self.right)
                       for trace, _position in parent.original_samples)):
            raise ValueError("native separator plan changed original measurement axes or raw scope")

    @property
    def raster_size(self) -> int:
        return ((self.trace_interval[1] - self.trace_interval[0])
                * (self.coordinate_interval[1] - self.coordinate_interval[0]))

    @property
    def value_visit_bound(self) -> int:
        trace_cells = (self.trace_interval[1] - self.trace_interval[0]) // self.trace_stride
        return 160 * self.raster_size + 128 * (trace_cells + 1) ** 2

    @property
    def channel_visits(self):
        cells = (self.trace_interval[1] - self.trace_interval[0]) // self.trace_stride
        return 192*self.raster_size + 512*(cells+1)**2

    @property
    def channel_bytes(self):
        return 128*self.raster_size + 65536

    @property
    def temporary_byte_bound(self) -> int:
        return 72 * self.raster_size + 65536 + self.metadata_byte_bound

    @property
    def metadata_byte_bound(self) -> int:
        return 4096 + 128 * sum(len(parent.original_samples) for parent in (self.left, self.right))


@dataclass(frozen=True, slots=True)
class NativeSeparatorRailObservation:
    plan: NativeSeparatorRailPlan
    left_mask: str
    right_mask: str
    left_region: PhysicalLineRegion
    right_region: PhysicalLineRegion
    gap_at_reference_px: FiniteInterval
    gap_across_lane_px: FiniteInterval
    channel_masks: tuple[tuple[str, ...], ...] = ()

    @property
    def retained_byte_bound(self) -> int:
        vertices = len(self.left_region.vertices) + len(self.right_region.vertices)
        return (8192 + 128 * vertices + len(self.left_mask) + len(self.right_mask)
                + sum(len(item) for side in self.channel_masks for item in side))


@dataclass(frozen=True, slots=True)
class NativeSeparatorRailRead:
    plan: NativeSeparatorRailPlan
    observation: NativeSeparatorRailObservation | None
    checked_channels: bool = False

    def __post_init__(self) -> None:
        if (type(self.checked_channels) is not bool or self.observation is not None and (
                self.observation.plan != self.plan or bool(self.observation.channel_masks) != self.checked_channels)):
            raise ValueError("native separator read changed its scoped request")

    @property
    def value_visit_bound(self):
        return self.plan.value_visit_bound + (self.plan.channel_visits if self.checked_channels else 0)

    @property
    def temporary_byte_bound(self):
        return self.plan.temporary_byte_bound + (self.plan.channel_bytes if self.checked_channels else 0)

    @property
    def retained_byte_bound(self) -> int:
        return self.plan.metadata_byte_bound + (0 if self.observation is None else self.observation.retained_byte_bound)


@dataclass(frozen=True, slots=True)
class NativeSeparatorRailStage:
    source_id: str
    maximum_value_visits: int
    maximum_temporary_bytes: int
    persistent_input_bytes: int
    planning_value_visits: int
    planning_bytes: int
    reads: tuple[NativeSeparatorRailRead, ...]
    frame_reads: tuple[FrameRailRead, ...] = ()

    def __post_init__(self) -> None:
        if (not isinstance(self.source_id, str) or not self.source_id
                or any(type(value) is not int or value < 0 for value in (
                    self.maximum_value_visits, self.maximum_temporary_bytes, self.persistent_input_bytes,
                    self.planning_value_visits, self.planning_bytes))
                or len({read.plan.band_id for read in (*self.reads,*self.frame_reads)})
                   != len(self.reads)+len(self.frame_reads)
                or self.value_visit_bound > self.maximum_value_visits
                or self.source_peak_bytes > self.maximum_temporary_bytes):
            raise ValueError("native separator read stage exceeds the source plan")
        direction_qualified=False
        pairs_started=False
        for read in self.frame_reads:
            if read.plan.directionless_target is None:
                if not direction_qualified:
                    raise ValueError('native Frame pair read lacks a recovered registration scope')
                pairs_started=True
            elif pairs_started:
                raise ValueError('native Frame rails changed the original scope recovery order')
            direction_qualified |= isinstance(read.proof,FrameRailSamplingEnclosure)

    @property
    def value_visit_bound(self) -> int:
        return (self.planning_value_visits + sum(read.value_visit_bound for read in self.reads)
                + sum(read.value_visit_bound for read in self.frame_reads))

    @property
    def retained_byte_bound(self) -> int:
        return 4096 + sum(read.retained_byte_bound for read in (*self.reads,*self.frame_reads))

    @property
    def source_peak_bytes(self) -> int:
        live = self.persistent_input_bytes + self.planning_bytes + 4096
        peak = live
        for read in self.reads:
            peak = max(peak, live + read.temporary_byte_bound)
            live += read.retained_byte_bound
        for read in self.frame_reads:
            peak = max(peak, live + read.plan.temporary_byte_bound)
            live += read.retained_byte_bound
        return max(peak, live)


def plan_separator_rails(band, left, right, transitions, query, *, trace_interval, coordinate_length):
    if (not spatial_region_trace_ordinals(query.trace_positions_px)
            or band.evidence_state != BoundaryEvidenceState.SUPPORT or band.material_support_region_count < 3
            or (band.left_edge_observation_id, band.right_edge_observation_id)
               != (left.observation_id, right.observation_id)
            or left.polarity not in (-1, 1) or left.polarity != -right.polarity
            or left.physical_line_region is None or right.physical_line_region is None
            or left.reference_trace_px != right.reference_trace_px
            or not left.qualified_anchor_roles or not right.qualified_anchor_roles):
        return None
    if right.effective_full_position_interval_px.minimum > left.effective_full_position_interval_px.maximum:
        return None
    stride = SPEC.local_window_px(query.trace_axis_scale_px_per_mm.maximum)
    kernel = SPEC.transition_gap_px(query.boundary_axis_scale_px_per_mm.maximum)
    trace_start, trace_stop = trace_interval
    # Only complete cells are read; the original role domain remains intact.
    measured_stop = trace_start+(trace_stop-trace_start)//stride*stride
    if (measured_stop <= trace_start or any(not trace_start <= trace < measured_stop
                                           for trace in query.trace_positions_px)):
        return None
    states = tuple(edge.physical_line_region.project(trace)
                   for edge in (left,right) for trace in (trace_start-.5,trace_stop-.5))
    lower = min(left.effective_full_position_interval_px.minimum, *(state.minimum for state in states))
    upper = max(right.effective_full_position_interval_px.maximum, *(state.maximum for state in states))
    coord_start = max(0,math.floor(lower)-2*kernel-2)
    coord_stop = min(coordinate_length,math.ceil(upper)+2*kernel+2)
    if coord_stop-coord_start <= 2*kernel:
        return None
    parents = []
    for edge in (left,right):
        points = tuple(transitions.get(identity) for identity in edge.transition_ids)
        if any(point is None or point.polarity != edge.polarity
               or point.trace_coordinate_px not in query.trace_positions_px for point in points):
            return None
        parents.append(SeparatorRailParent(edge.observation_id,edge.polarity,edge.physical_line_region,
            edge.transition_ids,tuple((point.trace_coordinate_px,point.physical_position_interval_px) for point in points)))
    return NativeSeparatorRailPlan(band.observation_id,query.query_id,query.boundary_axis,trace_interval,(trace_start,measured_stop),
        (coord_start,coord_stop),query.trace_positions_px,stride,kernel,*parents)


def _projected_rows(plan, parent):
    y0,y1 = plan.lane_trace_interval
    x0,x1 = plan.coordinate_interval
    projected = tuple(parent.original_region.project(trace) for trace in (y0-.5,y1-.5))
    low = min(item.minimum for item in projected)
    high = max(item.maximum for item in projected)
    values = np.arange(x0+plan.kernel,x1-plan.kernel+1)
    return (values >= low) & (values <= high)


def _original_anchor_slice(plan, trace, interval, height):
    x0 = plan.coordinate_interval[0]+plan.kernel
    y0 = plan.trace_interval[0]
    column = (trace-y0)//plan.trace_stride
    first = max(0,math.floor(interval.minimum)-x0-plan.kernel)
    stop = max(0,min(height,math.ceil(interval.maximum)-x0+plan.kernel+1))
    return slice(first,stop),column


def _select_native_rail(response, plan, parent):
    allowed = _projected_rows(plan,parent)
    return _anchored_component(allowed[:,None] & (-parent.polarity*response >= NATIVE_CODE), plan, parent)


def _anchored_component(mask, plan, parent):
    components,_ = label(mask)
    required = None
    for trace, interval in parent.original_samples:
        sample = _original_anchor_slice(plan,trace,interval,components.shape[0])
        matches = set(components[sample]) - {0}
        required = matches if required is None else required & matches
        if not required:
            return None
    if len(required) != 1:
        return None
    identity, = required
    return components == identity


def _constrain_existing_rail(mask, plan, parent):
    if label(mask)[1] != 1 or np.any(mask & ~_projected_rows(plan,parent)[:,None]):
        return None
    if not all(np.any(mask[_original_anchor_slice(plan,trace,interval,mask.shape[0])])
               for trace,interval in parent.original_samples):
        return None
    y0 = plan.trace_interval[0]
    span = set()
    registered = plan.registered_traces
    for index, trace in enumerate(registered):
        if np.any(mask[:,(trace-y0)//plan.trace_stride]):
            span.add(index)
    split = spatial_region_trace_ordinals(registered)
    if any(sum(int(index) in span for index in region) <= len(region)//2 for region in split):
        return None
    return _clip_rail(mask, plan, parent.original_region)


def _clip_rail(mask, plan, original):
    x0 = plan.coordinate_interval[0]+plan.kernel
    y0 = plan.trace_interval[0]
    vertices = original.vertices
    guard = (plan.trace_stride-1)/2*math.tan(math.radians(SPEC.maximum_measurable_line_angle_degrees))
    for column in np.flatnonzero(mask.any(axis=0)):
        rows = np.flatnonzero(mask[:,column])
        trace = y0+int(column)*plan.trace_stride+(plan.trace_stride-1)/2
        displacement = trace-original.reference_trace_px
        minimum = x0+int(rows[0])-.5-plan.kernel-guard
        maximum = x0+int(rows[-1])+.5+plan.kernel+guard
        vertices = _clip_line_region(vertices,1.,displacement,maximum)
        vertices = _clip_line_region(vertices,-1.,-displacement,-minimum)
        if not vertices:
            return None
    return PhysicalLineRegion(original.reference_trace_px,vertices)


def _gap(left, right, trace):
    a,b = left.project(trace),right.project(trace)
    return FiniteInterval(b.minimum-a.maximum,b.maximum-a.minimum)


def _channel_region(plan, parent, mask, original, encoded):
    if len(encoded) != 3:
        raise ValueError("separator lost a channel of its original rail")
    common = mask.copy()
    for data in encoded:
        channel = _unpack(data, mask.shape)
        if np.any(channel & ~mask):
            raise ValueError("channel support escaped its original luminance rail")
        common &= channel
    connected = _anchored_component(common, plan, parent)
    if connected is None or any(not connected[:, (t-plan.trace_interval[0])//plan.trace_stride].any()
                                for t in plan.registered_traces):
        return None
    # Keep all agreeing responses on a measured column, including islands
    # beside the component. Start with every original luminance constraint.
    return _clip_rail(common & connected.any(axis=0), plan, original)


def _channel_masks(patch, plan, left, right):
    rows = patch.reshape(len(patch), -1, plan.trace_stride, 3)
    response = _signed_flank_contrast(np.median(rows, axis=2), plan.kernel)
    return tuple(tuple(_pack(mask & (-parent.polarity*response[:, :, k] >= NATIVE_CODE))
                       for k in range(3)) for parent, mask in ((plan.left, left), (plan.right, right)))


def _gaps(plan, left, right):
    central = _gap(left,right,left.reference_trace_px)
    sides = tuple(_gap(left,right,trace-.5) for trace in plan.lane_trace_interval)
    return central, FiniteInterval(min(part.minimum for part in sides),max(part.maximum for part in sides))


def _read_pair(plan, left_mask, right_mask, *, patch=None, recorded=()):
    if np.any(left_mask & right_mask):
        return NativeSeparatorRailRead(plan, None)
    left = _constrain_existing_rail(left_mask,plan,plan.left)
    right = _constrain_existing_rail(right_mask,plan,plan.right)
    if left is None or right is None:
        return NativeSeparatorRailRead(plan, None)
    central, across = _gaps(plan, left, right)
    if central.minimum <= 0.:
        return NativeSeparatorRailRead(plan, None)
    channels = ()
    if across.minimum <= 0.:
        if patch is None and not recorded:
            return NativeSeparatorRailRead(plan, None)
        channels = recorded if patch is None else _channel_masks(patch, plan, left_mask, right_mask)
        if len(channels) != 2:
            raise ValueError("separator lost one original face")
        left = _channel_region(plan, plan.left, left_mask, left, channels[0])
        right = _channel_region(plan, plan.right, right_mask, right, channels[1])
        if left is None or right is None:
            return NativeSeparatorRailRead(plan, None, True)
        central, across = _gaps(plan, left, right)
        if across.minimum <= 0. or central.minimum <= 0.:
            return NativeSeparatorRailRead(plan, None, True)
    result = NativeSeparatorRailObservation(plan, _pack(left_mask), _pack(right_mask), left, right,
                                            central, across, channels)
    return NativeSeparatorRailRead(plan, result, bool(channels))


def _read_separator_rails(source_rgb, plan, allow_channels):
    raster = source_rgb.transpose(1,0,2) if plan.boundary_axis == BoundaryAxis.X else source_rgb
    x0,x1 = plan.coordinate_interval
    y0,y1 = plan.trace_interval
    native = _native_luma(raster[x0:x1,y0:y1])*NATIVE_CODE
    cells = np.median(native.reshape(x1-x0,-1,plan.trace_stride),axis=2)
    response = _signed_flank_contrast(cells[:,:,None],plan.kernel)[:,:,0]
    left = _select_native_rail(response,plan,plan.left)
    right = _select_native_rail(response,plan,plan.right)
    if left is None or right is None:
        return NativeSeparatorRailRead(plan, None)
    return _read_pair(plan, left, right, patch=raster[x0:x1,y0:y1] if allow_channels else None)


def observe_separator_rails(source_rgb, plan):
    return _read_separator_rails(source_rgb, plan, True).observation


def replay_separator_rails(observation, plan):
    if observation.plan != plan:
        raise ValueError("native separator changed its exact original edge and scan domain")
    x0,x1 = plan.coordinate_interval
    y0,y1 = plan.trace_interval
    shape = (x1-x0-2*plan.kernel+1,(y1-y0)//plan.trace_stride)
    left = _unpack(observation.left_mask,shape)
    right = _unpack(observation.right_mask,shape)
    expected = _read_pair(plan, left, right, recorded=observation.channel_masks).observation
    if observation != expected:
        raise ValueError("native separator lost its complete same-trace signed interval")
    return expected


def prepare_registered_separator_rails(
    field, bands, edges, transitions, query, *, trace_interval,
    maximum_value_visits, maximum_temporary_bytes, persistent_input_bytes,
):
    return _compile_separator_rail_stage(
        field.source_id,field.source_extent,bands,edges,transitions,query,
        trace_interval=trace_interval,maximum_value_visits=maximum_value_visits,
        maximum_temporary_bytes=maximum_temporary_bytes,persistent_input_bytes=persistent_input_bytes,
        observe=lambda plan, available: _read_separator_rails(field.source_rgb, plan, available),
        observe_frame=lambda plan: observe_frame_rail(field,plan),
    )


def _compile_separator_rail_stage(
    source_id, source_extent, bands, edges, transitions, query, *, trace_interval,
    maximum_value_visits, maximum_temporary_bytes, persistent_input_bytes, observe, observe_frame,
):
    if not bands:
        return None
    planning = 4096 + 256*len(bands) + 64*len(edges) + 128*sum(len(edge.transition_ids) for edge in edges)
    planning_bytes = 8192 + 128*len(edges) + 4096*len(bands)
    if (planning > maximum_value_visits
            or planning_bytes + persistent_input_bytes + 4096 > maximum_temporary_bytes):
        return None
    by_id = {edge.observation_id:edge for edge in edges}
    coordinate_length = (source_extent.width if query.boundary_axis == BoundaryAxis.X else source_extent.height)
    trace_length = source_extent.height if query.boundary_axis == BoundaryAxis.X else source_extent.width
    if not 0 <= trace_interval[0] < trace_interval[1] <= trace_length:
        raise ValueError("native separator trace interval exceeds the canonical TIFF")
    remaining = maximum_value_visits-planning
    live = persistent_input_bytes + planning_bytes + 4096
    reads = []
    for band in bands:
        left,right = (by_id.get(identity) for identity in (band.left_edge_observation_id,band.right_edge_observation_id))
        if left is None or right is None:
            continue
        plan = plan_separator_rails(band,left,right,transitions,query,
            trace_interval=trace_interval,coordinate_length=coordinate_length)
        if plan is None:
            continue
        # Temporary bound covers the entire read and its saved masks. Both
        # the failed observation and a successful prefix keep their charges.
        if plan.value_visit_bound > remaining or live+plan.temporary_byte_bound > maximum_temporary_bytes:
            continue
        available = (plan.value_visit_bound + plan.channel_visits <= remaining and
                     live + plan.temporary_byte_bound + plan.channel_bytes <= maximum_temporary_bytes)
        read = observe(plan, available)
        if read.retained_byte_bound > read.temporary_byte_bound or read.checked_channels and not available:
            raise ValueError("native separator observation exceeded its reserved storage")
        reads.append(read)
        remaining -= read.value_visit_bound
        live += read.retained_byte_bound
    frame_reads = []
    direction_qualified=False
    frame_plans = frame_rail_plans(bands,by_id,transitions,query,trace_interval,coordinate_length)
    for plan in sorted(frame_plans,key=lambda item:item.directionless_target is None):
        if plan.directionless_target is None and not direction_qualified:
            break
        if plan.value_visit_bound > remaining or live+plan.temporary_byte_bound > maximum_temporary_bytes:
            continue
        read = observe_frame(plan)
        if read.retained_byte_bound > plan.temporary_byte_bound or read.value_visit_bound > plan.value_visit_bound:
            raise ValueError("native Frame rail exceeded its reserved storage")
        frame_reads.append(read)
        direction_qualified |= isinstance(read.proof,FrameRailSamplingEnclosure)
        remaining -= read.value_visit_bound
        live += read.retained_byte_bound
    return NativeSeparatorRailStage(source_id,maximum_value_visits,maximum_temporary_bytes,
        persistent_input_bytes,planning,planning_bytes,tuple(reads),tuple(frame_reads))


def replay_registered_separator_rails(
    stage, source_id, source_extent, bands, edges, transitions, query, *, trace_interval,
):
    recorded = iter(stage.reads)
    frame_recorded = iter(stage.frame_reads)

    def observe(plan, available):
        read = next(recorded,None)
        if read is None or read.plan != plan:
            raise ValueError("native separator stage lost an originally admitted band")
        if read.observation is not None:
            replay_separator_rails(read.observation,plan)
        return read

    def observe_frame(plan):
        read = next(frame_recorded,None)
        if read is None:
            raise ValueError("native separator stage lost an originally admitted Frame rail")
        validate_frame_rail_read(read,plan)
        return read

    expected = _compile_separator_rail_stage(
        source_id,source_extent,bands,edges,transitions,query,trace_interval=trace_interval,
        maximum_value_visits=stage.maximum_value_visits,maximum_temporary_bytes=stage.maximum_temporary_bytes,
        persistent_input_bytes=stage.persistent_input_bytes,observe=observe,observe_frame=observe_frame,
    )
    if expected != stage:
        raise ValueError("native separator stage changed the source or complete read set")
    return expected


def attach_native_separator_bounds(bands, stage):
    if stage is None:
        return bands
    measured = {read.plan.band_id:read.observation for read in stage.reads if read.observation is not None}
    completed = []
    for band in bands:
        evidence = measured.get(band.observation_id)
        if (evidence is None or not evidence.gap_at_reference_px.contains(band.gap_interval_px.minimum,epsilon=1.e-9)
                or not evidence.gap_at_reference_px.contains(band.gap_interval_px.maximum,epsilon=1.e-9)):
            completed.append(band)
            continue
        bound = NativeSeparatorGapBound(stage.source_id,band.observation_id,
            evidence.plan.left.observation_id,evidence.plan.right.observation_id,
            evidence.left_region.reference_trace_px,evidence.gap_at_reference_px,evidence.gap_across_lane_px)
        completed.append(replace(band,native_gap_bound=bound))
    return tuple(completed)


def native_separator_rail_bands(bands, stage):
    if stage is None:
        return ()
    measured = {read.plan.band_id for read in (*stage.reads,*stage.frame_reads)}
    return tuple(band for band in bands if band.observation_id in measured)
