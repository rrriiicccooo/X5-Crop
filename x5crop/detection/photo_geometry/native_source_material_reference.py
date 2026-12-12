"""Register material independently tied to the actual finish of the TIFF."""

from dataclasses import dataclass
import math

import numpy as np
from scipy.ndimage import label

from ...domain import ObservationId
from ...run_local_identity import run_local_id
from ..evidence.content_occupancy_model import CONTENT_OCCUPANCY_MEASUREMENT_SPEC as CONTENT
from .model import BoundaryAxis, BoundaryEvidenceState, BoundaryRole, SPATIAL_SUPPORT_REGION_COUNT
from .native_compartment_work import NativeCompartmentStage
from .native_exterior_cross_support import NATIVE_CODE
from .observation_types import (
    BoundaryEdgeMeasurementBasis, NativeSourceExteriorSupport, OuterMaterialBoundaryObservation,
    SeparatorBandMeasurementBasis,
)


@dataclass(frozen=True, slots=True)
class SourceMaterialReferencePlan:
    source_id: str
    query_id: str
    separator_band_id: ObservationId
    outer_edge_id: ObservationId
    increasing_side: bool
    normal_interval: tuple[int, int]
    transverse_size: int
    exterior_rail_width: int

    @property
    def raster_size(self) -> int:
        low, high = self.normal_interval
        return (high - low) * self.transverse_size

    @property
    def value_visit_bound(self) -> int:
        return 64 * self.raster_size

    @property
    def temporary_byte_bound(self) -> int:
        return 64 * self.raster_size + 128 * self.transverse_size + 8192


@dataclass(frozen=True, slots=True)
class SourceMaterialReference:
    plan: SourceMaterialReferencePlan
    exterior_rgb_min: tuple[int, int, int]
    exterior_rgb_max: tuple[int, int, int]
    measured_front: tuple[tuple[int, int, ObservationId], ...]

    def exterior_support(self):
        return NativeSourceExteriorSupport(self.plan.source_id, self.plan.query_id, self.plan.increasing_side,
            self.exterior_rgb_min, self.exterior_rgb_max, self.plan.normal_interval, self.plan.exterior_rail_width,
            self.measured_front)

    def outer_boundary(self, bands, edges, existing, *, direction):
        role = BoundaryRole.END if self.plan.increasing_side == (direction > 0) else BoundaryRole.START
        if any(item.role == role for item in existing):
            return None
        band = next(item for item in bands if item.observation_id == self.plan.separator_band_id)
        exterior = self.plan.outer_edge_id
        exterior_edge = next(edge for edge in edges if edge.observation_id == exterior)
        if role not in exterior_edge.qualified_anchor_roles:
            return None
        interior = band.left_edge_observation_id if self.plan.increasing_side else band.right_edge_observation_id
        identity = ObservationId(run_local_id('outer-material-boundary', role.value, interior, exterior))
        return OuterMaterialBoundaryObservation(identity, identity, role, interior, exterior,
            (band.observation_id,), (band.measurement_basis,), (band.material_polarity,), band.gap_interval_px,
            band.material_support_region_count, True, native_source_exterior=self.exterior_support())


def _source_material_reference_plans(field, query, bands, edges, maximum_gap_px, raster_shape):
    normal, transverse = raster_shape[:2]
    depth = 16 * max(CONTENT.internal_subcells_per_axis,
                     math.floor(query.boundary_axis_scale_px_per_mm.minimum * CONTENT.cell_extent_mm))
    rail = max(CONTENT.internal_subcells_per_axis,
               math.floor(query.trace_axis_scale_px_per_mm.minimum * CONTENT.cell_extent_mm))
    if (normal <= 2 * depth or not query.trace_positions_px
            or query.trace_positions_px[0] <= rail or query.trace_positions_px[-1] >= transverse - rail):
        return ()
    by_id = {edge.observation_id: edge for edge in edges}
    plans = []
    for band in bands:
        if (band.measurement_basis != SeparatorBandMeasurementBasis.DIRECT_TRACE
                or band.evidence_state != BoundaryEvidenceState.SUPPORT
                or band.material_support_region_count != SPATIAL_SUPPORT_REGION_COUNT
                or not 0 < band.gap_interval_px.minimum <= band.gap_interval_px.maximum <= maximum_gap_px):
            continue
        for increasing, identity in ((False, band.left_edge_observation_id),
                                     (True, band.right_edge_observation_id)):
            edge = by_id.get(identity)
            if edge is None or edge.measurement_basis != BoundaryEdgeMeasurementBasis.DIRECT_TRACE:
                continue
            low, high = (normal - depth, normal) if increasing else (0, depth)
            if low < edge.canonical_position_px < high - 1:
                plans.append((SourceMaterialReferencePlan(field.source_id, query.query_id, band.observation_id,
                    identity, increasing, (low, high), transverse, rail), edge.transition_ids))
    return tuple(plans)


def _measure_reference_front(pixels, plan):
    captured = capture_source_exterior_rgb(pixels, plan)
    if captured is None:
        return None
    lower, upper, exterior_color = captured
    coordinates = source_exterior_front_coordinates(exterior_color, plan)
    return None if coordinates is None else (lower, upper, coordinates)


def _oriented_terminal_read(pixels, plan):
    low, high = plan.normal_interval
    original = pixels[low:high]
    return original if plan.increasing_side else original[::-1]


def source_exterior_palette(pixels, plan):
    raster = _oriented_terminal_read(pixels, plan)
    rail = plan.exterior_rail_width
    perimeter = (raster[:, :rail], raster[:, -rail:], raster[-1:])
    lower = np.minimum.reduce(tuple(window.min(axis=(0, 1)) for window in perimeter))
    upper = np.maximum.reduce(tuple(window.max(axis=(0, 1)) for window in perimeter))
    return tuple(map(int, lower)), tuple(map(int, upper))


def capture_source_exterior_rgb(pixels, plan, *, allow_measured_variation=False, palette=None):
    raster = _oriented_terminal_read(pixels, plan)
    lower, upper = source_exterior_palette(pixels, plan) if palette is None else palette
    varying_channels = sum(high - low > NATIVE_CODE for low, high in zip(lower, upper, strict=True))
    if varying_channels > int(allow_measured_variation):
        return None
    lower_codes = np.asarray(lower, dtype=raster.dtype)
    upper_codes = np.asarray(upper, dtype=raster.dtype)
    exterior_color = np.all((raster >= lower_codes) & (raster <= upper_codes), axis=2)
    return lower, upper, exterior_color


def source_exterior_front_coordinates(exterior_color, plan):
    low, high = plan.normal_interval
    rail = plan.exterior_rail_width
    labels, _ = label(exterior_color)
    connected = labels == labels[-1, 0]
    if not (connected[-1].all() and connected[:, :rail].all() and connected[:, -rail:].all()):
        return None
    suffix = np.where(connected.all(axis=0), len(exterior_color), np.argmax(~connected[::-1], axis=0))
    return high - suffix if plan.increasing_side else low + suffix - 1


def reserve_source_material_reference_work(work, plans, trace_count):
    if not plans:
        return False
    side_count = len({plan.increasing_side for plan, _ in plans})
    return work.reserve(NativeCompartmentStage.SOURCE_EXTERIOR,
        sum(plan.value_visit_bound for plan, _ in plans),
        max(plan.temporary_byte_bound for plan, _ in plans),
        retain=side_count * (2048 + 256 * trace_count))


def measure_source_material_references(
    field, query, bands, edges, transitions, *, maximum_gap_px, work_budget,
):
    """Keep a unique whole-source match or the two independently matched ends."""
    raster = field.source_rgb if query.boundary_axis == BoundaryAxis.Y else field.source_rgb.transpose(1, 0, 2)
    if raster.dtype != np.uint16 or raster.ndim != 3 or raster.shape[2] != 3:
        return None, ()
    plans = _source_material_reference_plans(field, query, bands, edges, maximum_gap_px, raster.shape)
    if not reserve_source_material_reference_work(work_budget, plans, len(query.trace_positions_px)):
        return None, ()
    measured = {}
    match_count = 0
    side_fronts = {}
    for plan, transition_ids in plans:
        native_points = tuple(transitions.get(str(identity)) for identity in transition_ids)
        if any(point is None for point in native_points):
            continue
        by_trace = {point.trace_coordinate_px: point for point in native_points}
        if len(native_points) != len(query.trace_positions_px) or tuple(sorted(by_trace)) != query.trace_positions_px:
            continue
        if plan.increasing_side not in side_fronts:
            side_fronts[plan.increasing_side] = _measure_reference_front(raster, plan)
        observation = side_fronts[plan.increasing_side]
        if observation is None:
            continue
        lower, upper, coordinates = observation
        first, stop = plan.normal_interval
        trace_front = tuple((trace, int(coordinates[trace]), by_trace[trace].transition_id)
                            for trace in query.trace_positions_px)
        if all(first < position < stop - 1 and by_trace[trace].physical_position_interval_px.contains(position)
               for trace, position, _ in trace_front):
            side = plan.increasing_side
            match_count += 1
            measured[side] = (None if side in measured
                              else SourceMaterialReference(plan, lower, upper, trace_front))
    if match_count == 1:
        return next(iter(measured.values())), ()
    if (match_count == 2 and len(measured) == 2
            and measured[False].plan.separator_band_id != measured[True].plan.separator_band_id):
        return None, (measured[False], measured[True])
    return None, ()
