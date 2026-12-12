"""Sample stock beyond an independently measured original signed photo end."""

from dataclasses import dataclass
import math

import numpy as np
from scipy.spatial import ConvexHull, QhullError

from ...domain import ObservationId
from .model import (
    BoundaryEvidenceState, BoundaryRole, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC,
    SPATIAL_SUPPORT_REGION_COUNT, independent_spatial_support_count,
)
from .native_compartment_work import NativeCompartmentStage
from .native_frame_rails import FrameRailParent, _anchored_rail, _rail_coordinates, _rail_responses
from .native_separator_face_extension import _original_face
from .observation_types import (
    BoundaryEdgeMeasurementBasis, SeparatorBandMeasurementBasis, SeparatorMaterialPolarity,
)


@dataclass(frozen=True, slots=True)
class OpticalStockOriginPlan:
    band_id: ObservationId
    parent: FrameRailParent
    trace_interval: tuple[int, int]
    coordinate_interval: tuple[int, int]
    sample_interval: tuple[int, int]
    kernels: tuple[int, int]
    stride: int
    traces: tuple[int, ...]

    @property
    def directionless_target(self):
        return None

    @property
    def tile_count(self):
        return (self.trace_interval[1] - self.trace_interval[0]) // self.stride

    @property
    def coordinate_count(self):
        return self.coordinate_interval[1] - self.coordinate_interval[0]

    @property
    def sample_count(self):
        return 3 * len(self.traces) * (self.sample_interval[1] - self.sample_interval[0])


@dataclass(frozen=True, slots=True)
class OpticalStockOriginRead:
    plan: OpticalStockOriginPlan
    twice_median_rgb_hex: str
    sample_rgb_hex: str
    planes: tuple[tuple[float, ...], ...]


def anchored_stock_origin_wall(origin, band_interval, core_interval):
    low, high = origin.plan.sample_interval
    first, past = band_interval
    core_first, core_past = core_interval
    return first <= low < high <= past and max(low, core_first) < min(high, core_past)


def optical_stock_origin_plans(shape, query, polarity, bands, work):
    source = None if polarity is None else polarity.source
    if source is None or source.normalization_baseline is None or source.normalization_baseline.query != query:
        return ()
    native = polarity.coherent_role_projection
    if native is None:
        native = polarity.baseline_observations
    original = tuple(batch for batch in source.measurements if batch.coverage.complete)
    points = sum(len(batch.transitions) for batch in original)
    bound = 4096 + 128 * (len(native) + len(bands) * (1 + len(query.trace_positions_px))) + 32 * points
    if not work.reserve(NativeCompartmentStage.STOCK_OPTICAL_ORIGIN_PLAN, bound, bound):
        return ()
    edges = {edge.observation_id: edge for edge in native}
    raw = {point.transition_id: point for batch in original for point in batch.transitions}
    normal, transverse = shape
    scale = query.boundary_axis_scale_px_per_mm.maximum
    short, long = SPEC.transition_gap_px(scale), SPEC.local_window_px(scale)
    stride = SPEC.local_window_px(query.trace_axis_scale_px_per_mm.maximum)
    measured_transverse = transverse // stride * stride
    traces = query.trace_positions_px
    if not traces or not short <= traces[0] < traces[-1] < measured_transverse - short:
        return ()
    result = []
    seen = set()
    for band in bands:
        if (band.evidence_state != BoundaryEvidenceState.SUPPORT
                or band.measurement_basis != SeparatorBandMeasurementBasis.DIRECT_TRACE
                or band.material_polarity != SeparatorMaterialPolarity.DARK
                or band.material_support_region_count < 2):
            continue
        edge = edges.get(band.left_edge_observation_id)
        if (edge is None or edge.observation_id in seen or edge.polarity != -1
                or edge.measurement_basis != BoundaryEdgeMeasurementBasis.DIRECT_TRACE
                or edge.qualified_anchor_roles != (BoundaryRole.END,) or edge.physical_line_region is None
                or independent_spatial_support_count(traces, edge.trace_coordinates_px) != SPATIAL_SUPPORT_REGION_COUNT):
            continue
        face = _original_face(edge, raw)
        if face is None:
            continue
        outer = (edge.effective_full_position_interval_px, *(
            edge.physical_line_region.project(at) for at in (-.5, transverse - .5)))
        low = min(value.minimum for value in outer)
        high = max(value.maximum for value in outer)
        first, past = math.floor(low) - long - 1, math.ceil(high) + long + 1
        start = math.ceil(high) + short
        stop = start + 2 * long
        if not 0 <= first < past <= normal or not 0 <= start < stop <= normal:
            continue
        parent = FrameRailParent(edge, tuple((ray.trace_px, ray.position_px) for ray in face.rays))
        result.append(OpticalStockOriginPlan(band.observation_id, parent, (0, measured_transverse),
            (first, past), (start, stop), (short, long), stride, traces))
        seen.add(edge.observation_id)
    return tuple(result)


def reserve_optical_stock_origin(plan, work):
    sites = plan.coordinate_count * plan.tile_count * plan.stride
    retained = 8192 + 24 * plan.coordinate_count * plan.tile_count + 12 * plan.sample_count
    return work.reserve(NativeCompartmentStage.STOCK_OPTICAL_REFERENCE,
        160 * sites + 24 * plan.sample_count + 64 * plan.sample_count**2,
        80 * sites + 128 * plan.sample_count + retained, retain=retained)


def stock_origin_has_signed_end(plan, medians):
    coordinates = _rail_coordinates(plan)
    traces = plan.trace_interval[0] + (plan.stride - 1) / 2.0 + plan.stride * np.arange(plan.tile_count)
    return _anchored_rail(plan, plan.parent, _rail_responses(plan, medians), coordinates, traces) is not None


def stock_origin_planes(samples):
    colors = np.unique(samples, axis=0).astype(np.float64)
    try:
        return tuple(tuple(map(float, plane)) for plane in ConvexHull(colors).equations)
    except (ValueError, QhullError):
        return ()


def observe_optical_stock_origin(source, query, polarity, bands, work):
    plans = optical_stock_origin_plans((source.shape[1], source.shape[0]), query, polarity, bands, work)
    if len(plans) != 1:
        return None
    plan, = plans
    if not reserve_optical_stock_origin(plan, work):
        return None
    low, high = plan.trace_interval
    first, past = plan.coordinate_interval
    raw_values = source[low:high, first:past].reshape(plan.tile_count, plan.stride, plan.coordinate_count, 3)
    medians = np.median(raw_values, axis=1).transpose(1, 0, 2)
    if not stock_origin_has_signed_end(plan, medians):
        return None
    start, stop = plan.sample_interval
    short = plan.kernels[0]
    rays = tuple(trace + delta for trace in plan.traces for delta in (-short, 0, short))
    samples = source[np.asarray(rays), start:stop].reshape(-1, 3)
    planes = stock_origin_planes(samples)
    if not planes:
        return None
    return OpticalStockOriginRead(plan, np.asarray(2 * medians, dtype="<u4").tobytes().hex(),
                                  np.asarray(samples, dtype="<u2").tobytes().hex(), planes)


def replay_optical_stock_origin(read, shape, query, polarity, bands, work):
    plans = optical_stock_origin_plans(shape, query, polarity, bands, work)
    plan = read.plan
    if plans != (plan,) or not reserve_optical_stock_origin(plan, work):
        return False
    original, sample = read.twice_median_rgb_hex, read.sample_rgb_hex
    if (len(original) != 24 * plan.coordinate_count * plan.tile_count
            or len(sample) != 12 * plan.sample_count
            or original.strip("0123456789abcdef") or sample.strip("0123456789abcdef")):
        return False
    medians = np.frombuffer(bytes.fromhex(original), dtype="<u4").reshape(plan.coordinate_count, plan.tile_count, 3)
    samples = np.frombuffer(bytes.fromhex(sample), dtype="<u2").reshape(plan.sample_count, 3)
    return (bool(read.planes) and bool(np.all(medians <= 2 * 65535))
            and stock_origin_has_signed_end(plan, medians * .5) and stock_origin_planes(samples) == read.planes)
