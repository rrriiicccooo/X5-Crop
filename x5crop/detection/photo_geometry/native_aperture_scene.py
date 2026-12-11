"""Bind registered scene cells to measured aperture interiors."""

from dataclasses import dataclass
from functools import lru_cache

import numpy as np

from ...domain import Box, FiniteInterval, ObservationId
from ...run_local_identity import run_local_id
from .model import (
    BoundaryAxis,
    BoundaryRole,
    spatial_support_region_index,
)
from .native_exterior_cross_support import NATIVE_CODE
from .template_photo_support import native_sequence_projection


@dataclass(frozen=True, slots=True)
class NativeApertureSceneCell:
    content_observation_id: ObservationId
    source_box: Box
    transverse_region: int
    median_rgb: tuple[float, float, float]
    material_distance_codes: float


@dataclass(frozen=True, slots=True)
class NativeApertureScene:
    ordinal: int
    native_start_ids: tuple[ObservationId, ...]
    native_end_ids: tuple[ObservationId, ...]
    candidate_independent_cells: tuple[NativeApertureSceneCell, ...]


@dataclass(frozen=True, slots=True)
class NativeApertureSceneEvidence:
    observation_id: ObservationId
    source_id: str
    lane_id: str
    width_axis: BoundaryAxis
    direction: int
    trace_positions_px: tuple[int, ...]
    reference_trace_px: float
    scenes: tuple[NativeApertureScene, ...]
    planned_rgb_pixels: int
    role_cell_check_bound: int


def _oriented_cell(box, width_axis):
    if width_axis == BoundaryAxis.Y:
        return box.top, box.bottom, box.left, box.right
    return box.left, box.right, box.top, box.bottom


def _observed_strip_roles(outer_boundaries, bands, registration, by_id, direction):
    leading = {}
    terminal = {}
    for fact in outer_boundaries:
        if fact.role == BoundaryRole.START and fact.native_leading_material is not None:
            if fact.native_leading_material.source_id != registration.source_id:
                return ()
            leading[fact.boundary_edge_observation_id] = fact.evidence_group_id
        if fact.role == BoundaryRole.END and fact.native_source_exterior is not None:
            if fact.native_source_exterior.source_id != registration.source_id:
                return ()
            terminal[fact.boundary_edge_observation_id] = fact.evidence_group_id
    if not leading or not terminal:
        return ()
    allowed = {group.group_id for group in registration.shared_cores}
    by_group = {}
    for band in bands:
        group_id = band.native_film_material_group_id
        if group_id is None:
            continue
        if group_id not in allowed:
            return ()
        before, after = by_group.setdefault(group_id, ({}, {}))
        left, right = band.left_edge_observation_id, band.right_edge_observation_id
        if direction > 0:
            before[left], after[right] = group_id, group_id
        else:
            before[right], after[left] = group_id, group_id
    if not by_group:
        return ()
    ordered = tuple(sorted(by_group.values(), key=lambda item: min(
        direction * by_id[identity].canonical_position_px for identity in item[0]
    )))
    return tuple(zip((leading, *(after for _, after in ordered)),
                     (*(before for before, _ in ordered), terminal), strict=True))


def observe_native_aperture_scenes(
    field, content, registration, edges, separator_bands, outer_boundaries, *,
    direction, width_axis, output_slot_count, work_budget,
):
    """Attempt the full source-owned aperture set without reading a candidate."""
    if registration is None or registration.source_id != field.source_id or not registration.views:
        return None
    if content is None:
        return None
    by_id = {edge.observation_id: edge for edge in edges}
    roles = _observed_strip_roles(outer_boundaries, separator_bands, registration, by_id, direction)
    if len(roles) != output_slot_count:
        return None
    all_ids = {identity for pair in roles for side in pair for identity in side}
    if (len(all_ids) != sum(len(start) + len(end) for start, end in roles)
            or any(by_id[identity].full_direction_interval_degrees is None for identity in all_ids)):
        return None
    reference_traces = {by_id[identity].reference_trace_px for identity in all_ids}
    if len(reference_traces) != 1:
        return None
    reference_trace, = reference_traces
    trace_positions = registration.views[0].query.trace_positions_px
    if any(view.query.trace_positions_px != trace_positions for view in registration.views):
        return None
    cells = tuple(
        (observation.observation_id, box)
        for observation in content.observations for box in observation.source_cells
    )
    projection_checks = sum(len(start) + len(end) for start, end in roles) * len(cells)
    cross_intervals = {
        _oriented_cell(box, width_axis)[2:] for _, box in cells
    }
    projection_bytes = (1024 + 4096 * len(all_ids) + 1024 * len(cells)
                        + 256 * len(all_ids) * len(cross_intervals))
    from .native_compartment_work import NativeCompartmentStage
    if not work_budget.reserve(NativeCompartmentStage.APERTURE_SCENES,
            32 * projection_checks, projection_bytes):
        return None

    @lru_cache(maxsize=None)
    def projection(identity, first, last):
        edge = by_id[identity]
        constraint = edge.sequence_connection_constraint
        region = edge.physical_line_region if constraint is None else constraint.physical_line_region
        return native_sequence_projection(
            edge.effective_full_position_interval_px, edge.full_direction_interval_degrees,
            edge.reference_trace_px, region, FiniteInterval(first, last - 1),
        )

    first_trace, last_trace = trace_positions[0], trace_positions[-1] + 1
    ordered_roles = tuple(side for pair in roles for side in pair)
    if direction < 0:
        ordered_roles = ordered_roles[::-1]
    source_spans = tuple(
        [projection(identity, first_trace, last_trace) for identity in side]
        for side in ordered_roles
    )
    if any(max(item.maximum for item in left) >= min(item.minimum for item in right)
           for left, right in zip(source_spans, source_spans[1:])):
        return None

    planned = []
    pixel_count = 0
    for start, end in roles:
        candidates = []
        for parent, box in cells:
            near, far, cross_first, cross_last = _oriented_cell(box, width_axis)
            if not trace_positions[0] <= cross_first < cross_last <= trace_positions[-1]:
                continue
            domain_left, domain_right = (start, end) if direction > 0 else (end, start)
            if (max(projection(identity, cross_first, cross_last).maximum for identity in domain_left) >= near
                    or min(projection(identity, cross_first, cross_last).minimum for identity in domain_right) <= far - 1):
                continue
            candidates.append((parent, box, cross_first, cross_last))
            pixel_count += (box.right - box.left) * (box.bottom - box.top)
        if not candidates:
            return None
        planned.append(candidates)
    plane_count = len(registration.references[0].planes)
    # The projection cache remains live while the measured witness records grow.
    witness_bytes = 4096 + 768 * sum(map(len, planned))
    if not work_budget.reserve(NativeCompartmentStage.APERTURE_SCENES,
            (96 + 4 * plane_count) * pixel_count, projection_bytes + witness_bytes, retain=witness_bytes):
        return None
    planes = np.array(registration.references[0].planes)
    normal = planes[:, :3]
    offset = planes[:, 3] - NATIVE_CODE * np.abs(normal).sum(axis=1)
    native = field.source_rgb
    if native.dtype != np.uint16:
        return None
    scenes = []
    all_cells = set()
    for ordinal, ((start, end), candidates) in enumerate(zip(roles, planned, strict=True), 1):
        scene_cells = []
        for parent, box, low, high in candidates:
            pixels = native[box.top:box.bottom, box.left:box.right]
            median_rgb = np.median(pixels.reshape(-1, 3), axis=0)
            distance = float(max(median_rgb @ normal.T + offset))
            if distance <= 0.0:
                continue
            if box in all_cells:
                return None
            all_cells.add(box)
            scene_cells.append(NativeApertureSceneCell(
                parent, box, spatial_support_region_index(trace_positions, (low + high - 1) / 2),
                tuple(map(float, median_rgb)), distance,
            ))
        if {cell.transverse_region for cell in scene_cells} != {0, 1, 2}:
            return None
        ordered_start, ordered_end = tuple(sorted(start, key=str)), tuple(sorted(end, key=str))
        scenes.append(NativeApertureScene(ordinal, ordered_start, ordered_end, tuple(scene_cells)))
    identity = ObservationId(run_local_id("native-aperture-scenes", field.source_id, content.lane_id,
        tuple((scene.native_start_ids, scene.native_end_ids) for scene in scenes)))
    return NativeApertureSceneEvidence(
        identity, field.source_id, content.lane_id, width_axis, direction, trace_positions,
        reference_trace, tuple(scenes), pixel_count, projection_checks,
    )
