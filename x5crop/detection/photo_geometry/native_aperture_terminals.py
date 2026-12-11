"""Relate independently measured exterior terminals to native scene texture."""

from dataclasses import dataclass
import math

import numpy as np
from scipy.ndimage import label

from ...domain import Box, ObservationId
from ..evidence.content_occupancy_model import CONTENT_OCCUPANCY_MEASUREMENT_SPEC as CONTENT
from .model import BoundaryAxis, BoundaryRole, SPATIAL_SUPPORT_REGION_COUNT, spatial_support_region_index
from .native_compartment_work import NativeCompartmentStage
from .native_source_material_reference import _measure_reference_front
from .observation_types import BoundaryEdgeMeasurementBasis, NativeSourceExteriorSupport


@dataclass(frozen=True, slots=True)
class TerminalReadPlan:
    increasing_side: bool
    normal_interval: tuple[int, int]
    exterior_rail_width: int


@dataclass(frozen=True, slots=True)
class NativeTerminalSceneWitness:
    content_observation_id: ObservationId
    box: Box
    spatial_region: int

    def __post_init__(self):
        if (not isinstance(self.content_observation_id, ObservationId)
                or not isinstance(self.box, Box) or not self.box.valid()
                or type(self.spatial_region) is not int
                or self.spatial_region not in range(SPATIAL_SUPPORT_REGION_COUNT)):
            raise ValueError("native terminal witness lost its original scene cell")


@dataclass(frozen=True, slots=True)
class NativeApertureTerminal:
    observation_id: ObservationId
    role: BoundaryRole
    exterior: NativeSourceExteriorSupport
    scene_witnesses: tuple[NativeTerminalSceneWitness, ...]

    def __post_init__(self):
        if (not isinstance(self.observation_id, ObservationId) or self.role not in {BoundaryRole.START, BoundaryRole.END}
                or not isinstance(self.exterior, NativeSourceExteriorSupport)
                or any(not isinstance(witness, NativeTerminalSceneWitness) for witness in self.scene_witnesses)
                or {witness.spatial_region for witness in self.scene_witnesses} != set(range(SPATIAL_SUPPORT_REGION_COUNT))):
            raise ValueError("aperture terminal lacks native exterior and scene support")


def _scene_witnesses(occupancy, interior, component, *, query, first_row, increasing):
    bounds = query.trace_positions_px
    last_row = first_row + interior.shape[0]
    by_region = [[] for _ in range(SPATIAL_SUPPORT_REGION_COUNT)]
    for observation in occupancy.observations:
        for box in observation.source_cells:
            if query.boundary_axis == BoundaryAxis.X:
                box = Box(box.top, box.left, box.bottom, box.right)
            if not (first_row <= box.top < box.bottom <= last_row and bounds[0] <= box.left < box.right <= bounds[-1] + 1):
                continue
            raw = interior[box.top - first_row:box.bottom - first_row, box.left:box.right]
            if np.all(raw == component):
                region = spatial_support_region_index(bounds, (box.left + box.right - 1) / 2)
                by_region[region].append(NativeTerminalSceneWitness(observation.observation_id, box, region))
    if not all(by_region):
        return ()
    result = []
    for group in by_region:
        outward = (max(group, key=lambda witness: witness.box.top) if increasing
                   else min(group, key=lambda witness: witness.box.bottom))
        inward = (min(group, key=lambda witness: witness.box.bottom) if increasing
                  else max(group, key=lambda witness: witness.box.top))
        result.extend(dict.fromkeys((outward, inward)))
    return tuple(result)


def measure_native_aperture_terminals(rgb, *, source_id, query, observations, transitions, occupancy,
                                      direction, work_budget):
    """Measure both source ends without using a phase, template member, or reference."""
    if rgb.ndim != 3 or rgb.shape[2] != 3 or rgb.dtype != np.uint16 or occupancy is None:
        return ()
    pixels = rgb if query.boundary_axis == BoundaryAxis.Y else rgb.transpose(1, 0, 2)
    normal, transverse = pixels.shape[:2]
    step = max(CONTENT.internal_subcells_per_axis,
               math.floor(query.boundary_axis_scale_px_per_mm.minimum * CONTENT.cell_extent_mm))
    rail = max(CONTENT.internal_subcells_per_axis,
               math.floor(query.trace_axis_scale_px_per_mm.minimum * CONTENT.cell_extent_mm))
    depth = 24 * step
    traces = query.trace_positions_px
    if normal <= 2 * depth or not traces or not rail <= traces[0] < traces[-1] < transverse - rail:
        return ()
    plans = []
    for increasing, limits in ((False, (0, depth)), (True, (normal - depth, normal))):
        role = BoundaryRole.END if increasing == (direction > 0) else BoundaryRole.START
        candidates = tuple(edge for edge in observations if edge.measurement_basis in (
            BoundaryEdgeMeasurementBasis.DIRECT_TRACE, BoundaryEdgeMeasurementBasis.DIRECT_WITH_AGGREGATE)
            and role in edge.qualified_anchor_roles and limits[0] < edge.canonical_position_px < limits[1] - 1
            and len(edge.transition_ids) == len(traces))
        if not candidates:
            return ()
        plans.append((increasing, limits, role, candidates))
    result = []
    for increasing, limits, role, candidates in plans:
        sites = (limits[1] - limits[0]) * transverse
        if not work_budget.reserve(NativeCompartmentStage.SOURCE_EXTERIOR,
                96 * sites + 128 * occupancy.occupied_cell_count,
                96 * sites + 128 * occupancy.occupied_cell_count + 8192, retain=8192):
            return ()
        plan = TerminalReadPlan(increasing, limits, rail)
        front = _measure_reference_front(pixels, plan)
        if front is None:
            return ()
        lower, upper, positions = front
        low, high = limits
        image = pixels[low:high]
        in_source, _ = label(~np.all((image >= lower) & (image <= upper), axis=2))
        matching = []
        for edge in candidates:
            raw = tuple(transitions.get(identity) for identity in edge.transition_ids)
            if any(point is None for point in raw):
                continue
            by_trace = {point.trace_coordinate_px: point for point in raw}
            if tuple(sorted(by_trace)) != traces:
                continue
            samples = tuple((trace, int(positions[trace]), point.transition_id)
                            for trace in traces for point in (by_trace[trace],))
            if not all(low < coordinate < high - 1 and by_trace[trace].physical_position_interval_px.contains(coordinate)
                       for trace, coordinate, _ in samples):
                continue
            scene_ids = {int(in_source[coordinate - low + (-1 if increasing else 1), trace])
                         for trace, coordinate, _ in samples}
            if len(scene_ids) != 1 or 0 in scene_ids:
                continue
            witness = _scene_witnesses(occupancy, in_source, next(iter(scene_ids)),
                                       query=query, first_row=low, increasing=increasing)
            if witness:
                exterior = NativeSourceExteriorSupport(source_id, query.query_id, increasing, lower, upper, limits, rail, samples)
                matching.append(NativeApertureTerminal(edge.observation_id, role, exterior, witness))
        if len(matching) != 1:
            return ()
        result.extend(matching)
    return tuple(result)
