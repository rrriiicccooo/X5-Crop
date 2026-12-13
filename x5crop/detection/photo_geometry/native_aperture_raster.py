"""Recover original aperture order from registered material and true raster rails."""

from dataclasses import dataclass
from hashlib import sha256
import math

import numpy as np

from ...domain import Box, FiniteInterval, ObservationId
from ...run_local_identity import run_local_id
from .model import (
    BoundaryAxis, BoundaryEvidenceState, BoundaryRole,
    PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC, SPATIAL_SUPPORT_REGION_COUNT, independent_spatial_support_count,
    spatial_support_region_index,
)
from .native_aperture_compartments import NativeApertureCompartmentEvidence, _source_width_pairs
from .native_aperture_leader_connection import (
    NativeLeadingRasterTerminal, measure_native_leading_connection, registered_leading_band,
)
from .native_aperture_terminals import measure_native_aperture_terminals, measure_native_inward_aperture_end
from .native_compartment_work import NativeCompartmentStage
from .native_exterior_cross_support import NATIVE_CODE
from .native_film_material import (
    NativeFilmMaterialReference, _sample_interior_windows, _strict_interior_windows, paired_stock_color_planes,
)
from .native_material_compartments import observe_material_compartments
from .native_material_direct_rails import (
    NativeApertureRasterMeasurement, NativeLeaderDividerBound, NativeRasterDividerCertificate,
    NativeRasterDividerGroup, NativeRasterDonorAttempt, NativeRasterPlanAttempt,
    extend_measured_material_at_traces, observe_material_raster_divider,
)
from .native_material_face_connection import observe_native_material_face_connection
from .native_photo_material_membership import _pack
from .observation_types import (
    BoundaryEdgeMeasurementBasis, BoundaryEdgeObservation, SeparatorBandObservation, SeparatorMaterialPolarity,
)
from .template_frame_width import NativeCompartmentWidthEvidence
from .template_photo_support import native_sequence_projection


@dataclass(frozen=True, slots=True)
class RasterDividerPlan:
    first: int
    past: int
    starts: tuple[int, ...]
    stops: tuple[int, ...]
    edges: tuple[BoundaryEdgeObservation, ...]
    band: SeparatorBandObservation | None


def _material_bands(bands):
    return tuple(band for band in bands if band.evidence_state == BoundaryEvidenceState.SUPPORT
                 and band.material_polarity == SeparatorMaterialPolarity.DARK)


def _project_read(edge, trace):
    guard = SPEC.maximum_measurable_line_angle_degrees
    return native_sequence_projection(
        edge.effective_full_position_interval_px,
        edge.full_direction_interval_degrees or FiniteInterval(-guard, guard),
        edge.reference_trace_px, edge.physical_line_region, FiniteInterval.exact(float(trace)),
    )


def _divider_plan(pixels, edges, band, attempts, *, direction, maximum_material_gap, work_budget):
    rows, width = pixels.shape[:2]
    projection_terms = sum(1 + (0 if edge.physical_line_region is None else len(edge.physical_line_region.vertices))
                           for edge in edges)
    if not work_budget.reserve(NativeCompartmentStage.BARRIER_PLAN, 16 * width * projection_terms,
                               4096 + 256 * width, retain=4096 + 96 * width):
        return None
    starts = []
    stops = []
    for trace in range(width):
        if len(edges) == 2:
            left, right = (_project_read(edge, trace) for edge in edges)
            starts.append(math.floor(left.maximum) + 1)
            stops.append(math.ceil(right.minimum))
        else:
            face = _project_read(edges[0], trace)
            if direction > 0:
                starts.append(math.ceil(face.maximum - maximum_material_gap))
                stops.append(math.ceil(face.minimum))
            else:
                starts.append(math.floor(face.maximum) + 1)
                stops.append(math.floor(face.minimum + maximum_material_gap) + 1)
    first, past = min(starts), max(stops)
    accepted = 0 < first < past < rows and all(stop - start >= 2 for start, stop in zip(starts, stops, strict=True))
    attempts.append(NativeRasterPlanAttempt(
        tuple(edge.observation_id for edge in edges), (first, past) if accepted else None,
    ))
    if not accepted:
        return None
    return RasterDividerPlan(first, past, tuple(starts), tuple(stops), edges, band)


def _divider_plans(pixels, query, terminals, sequence_edges, bands, original_bands, source_edges,
                   resolutions, *, direction, maximum_material_gap, work_budget):
    by_id = {edge.observation_id: edge for edge in sequence_edges}
    aliases = {item.support_observation_id: item.final_edge_observation_id for item in resolutions
               if item.final_edge_observation_id is not None}
    projected = {}
    for candidate in _material_bands(original_bands):
        original = (candidate.left_edge_observation_id, candidate.right_edge_observation_id)
        pair = tuple(aliases.get(identity) for identity in original)
        if all(pair) and all(source_edges[identity].physical_line_region is not None for identity in original):
            projected.setdefault(pair, []).append(candidate)
    planned = []
    attempts = []
    consumed = {item.observation_id for item in terminals}
    roles = (BoundaryRole.END, BoundaryRole.START) if direction > 0 else (BoundaryRole.START, BoundaryRole.END)
    for band in _material_bands(bands):
        identities = band.left_edge_observation_id, band.right_edge_observation_id
        faces = tuple(by_id.get(identity) for identity in identities)
        if any(face is None or role not in face.qualified_anchor_roles
               for face, role in zip(faces, roles, strict=True)):
            continue
        plan = _divider_plan(pixels, faces, band, attempts, direction=direction,
                             maximum_material_gap=maximum_material_gap, work_budget=work_budget)
        alternatives = projected.get(identities, ())
        if plan is None and len(alternatives) == 1 and not work_budget.exhausted:
            original = alternatives[0]
            original_faces = (source_edges[original.left_edge_observation_id],
                              source_edges[original.right_edge_observation_id])
            plan = _divider_plan(pixels, original_faces, None, attempts, direction=direction,
                                 maximum_material_gap=maximum_material_gap, work_budget=work_budget)
        if plan is not None:
            planned.append(plan)
            consumed.update(identities)
    for edge in sequence_edges:
        if (edge.observation_id in consumed or BoundaryRole.START not in edge.qualified_anchor_roles
                or edge.trace_coordinates_px != query.trace_positions_px
                or edge.measurement_basis not in (BoundaryEdgeMeasurementBasis.DIRECT_TRACE,
                                                   BoundaryEdgeMeasurementBasis.DIRECT_WITH_AGGREGATE)):
            continue
        plan = _divider_plan(pixels, (edge,), None, attempts, direction=direction,
                             maximum_material_gap=maximum_material_gap, work_budget=work_budget)
        if plan is not None:
            planned.append(plan)
    return tuple(sorted(planned, key=lambda item: item.first)), tuple(attempts)


def stock_reference_sampling(shape, band, edges, transitions, traces, radius):
    windows = _strict_interior_windows(shape, band, edges, transitions, radius)
    if independent_spatial_support_count(traces, tuple(row[2] for row in windows)) != SPATIAL_SUPPORT_REGION_COUNT:
        return None
    count = sum(last - first for _, _, _, first, last in windows)
    retained = 4096 + 1024 * count
    area = (2 * radius + 1) * count
    return windows, 24 * area + 64 * count**2, retained + 64 * area, retained


def stock_reference_fits(shape, band, edges, transitions, traces, radius, budget):
    planned = stock_reference_sampling(shape, band, edges, transitions, traces, radius)
    if planned is None:
        return False
    _, visits, temporary, _ = planned
    return visits <= budget.remaining_visits and temporary <= budget.remaining_bytes


def _read_stock(pixels, band, edges, transitions, traces, radius, stage, budget):
    planned = stock_reference_sampling(pixels.shape[:2], band, edges, transitions, traces, radius)
    if planned is None:
        return None
    windows, visits, temporary, retained = planned
    if not budget.reserve(stage, visits, temporary, retain=retained):
        return None
    cores = _sample_interior_windows(pixels, windows, radius)
    colors = np.asarray([value for core in cores for value in core.transverse_median_rgb], dtype=float)
    planes = paired_stock_color_planes(colors)
    if not planes:
        return None
    return NativeFilmMaterialReference(radius, cores, planes)


def _partition_dividers(pixels, query, plans, raw_bands, edges, transitions, *, work_budget):
    short_scale = query.trace_axis_scale_px_per_mm.maximum
    short_kernel = SPEC.transition_gap_px(short_scale)
    long_kernel = SPEC.local_window_px(short_scale) // 2
    candidates = sorted(
        (band for band in _material_bands(raw_bands)
         if band.material_support_region_count == SPATIAL_SUPPORT_REGION_COUNT),
        key=lambda band: (-band.material_contrast_interval.minimum, str(band.observation_id)),
    )
    attempts = []
    for donor in candidates:
        reference = _read_stock(pixels, donor, edges, transitions, query.trace_positions_px, 0,
                                NativeCompartmentStage.BARRIER_REFERENCE, work_budget)
        reads = []
        measured = []
        if reference is not None:
            planes = np.asarray(reference.planes)
            for plan in reversed(plans):
                reads.append((plan.first, plan.past))
                divider = observe_material_raster_divider(
                    pixels, plan, planes, query.trace_positions_px,
                    short_kernel=short_kernel, long_kernel=long_kernel, work_budget=work_budget,
                )
                if divider is None:
                    break
                measured.append(divider)
        attempts.append(NativeRasterDonorAttempt(donor, reference, tuple(reads), len(measured)))
        if len(measured) == len(plans):
            return donor, planes, tuple(reversed(measured)), tuple(attempts)
        if work_budget.exhausted:
            break
    return None


def _leader_raster_groups(pixels, bands, registered_bands, edges, photo_limits, *, maximum_material_gap, work_budget):
    """Find positive original corridors and group only their shared cores."""
    groups = []
    attempts = []
    for band in _material_bands(bands):
        if band.material_support_region_count != SPATIAL_SUPPORT_REGION_COUNT:
            continue
        raw_edges = tuple(edges.get(key) for key in (band.left_edge_observation_id, band.right_edge_observation_id))
        if any(edge is None or edge.physical_line_region is None for edge in raw_edges):
            continue
        if not (photo_limits[0] < raw_edges[0].canonical_position_px
                < raw_edges[1].canonical_position_px < photo_limits[1]):
            continue
        plan = _divider_plan(pixels, raw_edges, band, attempts, direction=1,
                             maximum_material_gap=maximum_material_gap, work_budget=work_budget)
        if plan is None or not photo_limits[0] < plan.first < plan.past < photo_limits[1]:
            return (), (), ()
        groups.append((plan, attempts[-1]))
    canonical_bands = {band.observation_id for band in registered_bands}
    clusters = []
    for plan, read in sorted(groups, key=lambda item: (item[0].first, item[0].past)):
        if clusters and plan.first < clusters[-1][0].past:
            matched, audits = clusters[-1]
            starts = tuple(max(one, other) for one, other in zip(matched.starts, plan.starts, strict=True))
            stops = tuple(min(one, other) for one, other in zip(matched.stops, plan.stops, strict=True))
            if any(stop - start < 2 for start, stop in zip(starts, stops, strict=True)):
                return (), (), ()
            representative = matched
            if plan.band.observation_id in canonical_bands and matched.band.observation_id not in canonical_bands:
                representative = plan
            clusters[-1] = (RasterDividerPlan(
                min(starts), max(stops), starts, stops, representative.edges, representative.band,
            ), (*audits, (plan.band.observation_id, read)))
        else:
            clusters.append((plan, ((plan.band.observation_id, read),)))
    final = tuple(item[0] for item in clusters)
    retained = tuple(NativeRasterDividerGroup(plan.band.observation_id, tuple(key for key, _ in audits),
                                      tuple(read for _, read in audits)) for plan, audits in clusters)
    reads = tuple(NativeRasterPlanAttempt(tuple(edge.observation_id for edge in plan.edges),
                                          (plan.first, plan.past)) for plan in final)
    return final, reads, retained


def _raster_material_ids(field, query, plans):
    return tuple(ObservationId(run_local_id(
        "native-raster-divider", field.source_id, query.query_id, plan.first, plan.past,
        *(edge.observation_id for edge in plan.edges),
    )) for plan in plans)


def _observe_leader_raster(
    ordered, field, query, content, sequence_edges, bands, raw_bands, source_edges, transitions, polarity_source,
    *, work_budget, maximum_material_gap, output_slot_count,
):
    leader = registered_leading_band(
        query, raw_bands, source_edges, transitions, polarity_source, maximum_material_gap=maximum_material_gap,
    )
    if leader is None:
        return None
    end = measure_native_inward_aperture_end(
        ordered, source_id=field.source_id, query=query, observations=sequence_edges, transitions=transitions,
        occupancy=content, work_budget=work_budget,
    )
    if end is None:
        return None
    start_edge = source_edges[leader.right_edge_observation_id]
    inclusive_start = max(transitions[identity].physical_position_interval_px.maximum
                          for identity in start_edge.transition_ids)
    inclusive_end = min(position - .5 for _, position, _ in end.exterior.exact_front_samples)
    plans, attempts, groups = _leader_raster_groups(
        ordered, raw_bands, bands, source_edges, (inclusive_start, inclusive_end),
        maximum_material_gap=maximum_material_gap, work_budget=work_budget,
    )
    if (len(plans) != output_slot_count - 1 or work_budget.exhausted
            or any(a.past >= b.first for a, b in zip(plans, plans[1:]))):
        return None
    # Closed internal material is the donor population. An outer plate, or
    # an unresolved raw alias of that plate, cannot pay for a stock profile.
    measured = _partition_dividers(
        ordered, query, plans, tuple(plan.band for plan in plans), source_edges, transitions,
        work_budget=work_budget,
    )
    if measured is None:
        return None
    donor, _, dividers, donor_attempts = measured
    ids = _raster_material_ids(field, query, plans)
    first = NativeLeaderDividerBound(ids[0], (plans[0].first, plans[0].past), dividers[0].joins)
    connection = measure_native_leading_connection(
        ordered, source_id=field.source_id, query=query, leader_band=leader, donor_band=donor,
        reference=donor_attempts[-1].reference, divider=first, edges=source_edges, raw=transitions,
        polarity_source=polarity_source, content=content, work_budget=work_budget,
    )
    if connection is None:
        return None
    return (NativeLeadingRasterTerminal(start_edge.observation_id, connection), end), plans, attempts, groups, measured


def _scene_candidate_cells(content, terminals, query, *, source_limits=None):
    traces = query.trace_positions_px
    if source_limits is None:
        start, end = terminals
        minimum = (start.aperture_inner_limit if isinstance(start, NativeLeadingRasterTerminal)
                   else max(position for _, position, _ in start.exterior.exact_front_samples))
        maximum = min(position for _, position, _ in end.exterior.exact_front_samples)
        if end.inward_read is not None:
            maximum -= .5
    else:
        minimum, maximum = source_limits
    cells = []
    for parent in content.observations:
        for box in parent.source_cells:
            if query.boundary_axis == BoundaryAxis.X:
                box = Box(box.top, box.left, box.bottom, box.right)
            if (minimum <= box.top < box.bottom <= maximum
                    and traces[0] <= box.left < box.right <= traces[-1]):
                cells.append((parent.observation_id, box))
    return tuple(cells)


def reserve_scene_inventory(budget, occupied_count, *, retain_inventory=False):
    memory = 8192 + 256 * occupied_count
    return budget.reserve(NativeCompartmentStage.APERTURE_SCENES,
                          128 * occupied_count, memory, retain=memory if retain_inventory else 0)


def reserve_scene_color_reads(budget, cells, plane_count, *, record_colors):
    areas = tuple(box.width * box.height for _, box in cells)
    sites, largest_cell = sum(areas), max(areas, default=0)
    color_retained = 256 * len(cells) if record_colors else 0
    retained = 4096 + 192 * len(cells) + color_retained
    # Each original RGB cell has one median. The material hull is applied
    # once to that measured color, with no source-sized score array.
    return budget.reserve(NativeCompartmentStage.APERTURE_SCENES,
                          96 * sites + 64 * plane_count * len(cells),
                          8192 + 384 * len(cells) + 128 * largest_cell + 128 * plane_count + color_retained,
                          retain=retained)


def _scene_cells(pixels, content, terminals, query, planes, *, work_budget, record_colors=None, source_limits=None):
    if not reserve_scene_inventory(work_budget, content.occupied_cell_count):
        return ()
    cells = _scene_candidate_cells(content, terminals, query, source_limits=source_limits)
    return _measure_scene_cells(pixels, cells, query.trace_positions_px, planes,
                                work_budget=work_budget, record_colors=record_colors)


def _measure_scene_cells(pixels, cells, traces, planes, *, work_budget, record_colors=None):
    if not reserve_scene_color_reads(work_budget, cells, len(planes), record_colors=record_colors is not None):
        return ()
    normals = planes[:, :3]
    offsets = planes[:, 3] - NATIVE_CODE * np.abs(normals).sum(axis=1)
    witnesses = []
    for parent, box in cells:
        original = pixels[box.top:box.bottom, box.left:box.right].reshape(-1, 3)
        median = np.median(original, axis=0)
        if record_colors is not None:
            record_colors.append((box, parent, tuple(map(float, median))))
        if np.max(median @ normals.T + offsets) > 0:
            region = spatial_support_region_index(traces, (box.left + box.right - 1) / 2)
            witnesses.append((box, region, parent))
    return tuple(witnesses)


def _read_face_references(pixels, query, donor, source_edges, transitions, work_budget):
    scale = query.trace_axis_scale_px_per_mm.maximum
    radii = ((SPEC.local_window_px(scale) - 1) // 2, (SPEC.broad_material_window_px(scale) - 1) // 2)
    references = tuple(
        _read_stock(pixels, donor, source_edges, transitions, query.trace_positions_px, radius,
                    NativeCompartmentStage.FILM_REFERENCE, work_budget)
        for radius in radii
    )
    return radii, references


def _measure_original_faces(pixels, query, plans, dividers, donor, planes, source_edges, transitions,
                            broad_resolutions, material_ids, *, work_budget):
    candidates = tuple(
        index for index, plan in enumerate(plans)
        if plan.band is not None and plan.band.material_support_region_count == SPATIAL_SUPPORT_REGION_COUNT
        and any(edge.measurement_basis == BoundaryEdgeMeasurementBasis.CROSS_HEIGHT_AGGREGATE for edge in plan.edges)
    )
    if not candidates:
        return {}, ()
    radii, references = _read_face_references(pixels, query, donor, source_edges, transitions, work_budget)
    if any(item is None for item in references) or radii[0] >= radii[1]:
        return {}, references
    by_parent = {}
    for item in broad_resolutions:
        if (item.final_edge_observation_id is not None and
                item.compatible_existing_edge_ids == (item.final_edge_observation_id,)):
            edge = source_edges[item.support_observation_id]
            if edge.physical_line_region is not None and edge.full_direction_interval_degrees is not None:
                by_parent.setdefault(item.final_edge_observation_id, []).append(edge)
    results = {}
    for index in candidates:
        plan, divider = plans[index], dividers[index]
        options = tuple(
            tuple(sorted(by_parent.get(edge.observation_id, ()),
                         key=lambda item: (-len(item.trace_coordinates_px), str(item.observation_id))))
            for edge in plan.edges
        )
        if any(not peers for peers in options):
            continue
        core = extend_measured_material_at_traces(
            pixels, divider, (*plan.edges, *(peer for peers in options for peer in peers)), planes,
            query.trace_positions_px, radius=radii[0], work_budget=work_budget,
        )
        if core is None:
            continue
        faces = []
        for increasing, edge, peers in zip((True, False), plan.edges, options, strict=True):
            for peer in peers:
                link = observe_native_material_face_connection(
                    pixels, core, material_ids[index], edge, peer, transitions, references, query,
                    increasing_side_dark=increasing, work_budget=work_budget,
                )
                if link is not None:
                    faces.append(link)
                    break
        if len(faces) == 2:
            results[index] = (plan.band.observation_id, tuple(faces))
    return results, references


def _registered_width_face_plans(groups, edges, cross_resolutions, broad_resolutions, *, work_budget):
    """Find the two outer divider faces whose original bands agree on one direct edge."""
    if len(groups) < 2:
        return ()
    outer = groups[0], groups[-1]
    count = len(cross_resolutions) + len(broad_resolutions) + sum(len(group.original_plans) for group in outer)
    if not work_budget.reserve(NativeCompartmentStage.MATERIAL_FACE_PLAN, 64 * count, 4096 + 192 * count):
        return ()
    parents = {row.support_observation_id: row.final_edge_observation_id
               for row in (*cross_resolutions, *broad_resolutions)
               if row.final_edge_observation_id is not None
               and row.compatible_existing_edge_ids == (row.final_edge_observation_id,)}
    direct_bases = (BoundaryEdgeMeasurementBasis.DIRECT_TRACE, BoundaryEdgeMeasurementBasis.DIRECT_WITH_AGGREGATE)
    plans = []
    for index, side, group in ((0, 0, outer[0]), (len(groups) - 1, 1, outer[1])):
        role = BoundaryRole.END if side == 0 else BoundaryRole.START
        originals = tuple(edges[plan.observation_ids[side]] for plan in group.original_plans)
        direct_ids = {edge.observation_id if edge.measurement_basis in direct_bases else parents.get(edge.observation_id)
                      for edge in originals}
        peers = tuple(edge for edge in originals
                      if edge.observation_id in parents and edge.physical_line_region is not None
                      and edge.full_direction_interval_degrees is not None and role in edge.qualified_anchor_roles)
        if len(direct_ids) != 1 or None in direct_ids or not peers:
            return ()
        direct = edges[next(iter(direct_ids))]
        if (direct.measurement_basis not in direct_bases or role not in direct.qualified_anchor_roles
                or direct.physical_line_region is None or direct.full_direction_interval_degrees is None):
            return ()
        peer = min(peers, key=lambda edge: (-len(edge.trace_coordinates_px), str(edge.observation_id)))
        plans.append((index, side == 0, direct, peer))
    return tuple(plans)


def _measure_width_faces(pixels, query, divider_groups, dividers, donor, planes, source_edges, transitions,
                         cross_resolutions, broad_resolutions, material_ids, *, work_budget):
    plans = _registered_width_face_plans(divider_groups, source_edges, cross_resolutions, broad_resolutions,
                                          work_budget=work_budget)
    if not plans:
        return (), ()
    radii, references = _read_face_references(pixels, query, donor, source_edges, transitions, work_budget)
    if any(item is None for item in references) or radii[0] >= radii[1]:
        return (), references
    links = []
    for index, increasing, direct, peer in plans:
        core = extend_measured_material_at_traces(pixels, dividers[index], (direct, peer), planes,
                                                   query.trace_positions_px, radius=radii[0], work_budget=work_budget)
        link = None if core is None else observe_native_material_face_connection(
            pixels, core, material_ids[index], direct, peer, transitions, references, query,
            increasing_side_dark=increasing, work_budget=work_budget,
        )
        links.append(link)
    return tuple(links), references


def _raster_width_evidence(source_id, lane_id, terminals, material_ids, width_faces, edges, physical_width):
    if not width_faces or any(link is None for link in width_faces):
        return None
    first, last = terminals
    first_face, last_face = width_faces
    roles = (({first.observation_id: first.observation_id}, {first_face.original_edge_id: material_ids[0]}),
             ({last_face.original_edge_id: material_ids[-1]}, {last.observation_id: last.observation_id}))
    pairs = _source_width_pairs(roles, edges, 1, physical_width)
    return NativeCompartmentWidthEvidence(source_id, lane_id, material_ids, pairs) if pairs else None


def observe_native_raster_apertures(
    field, query, content, sequence_edges, bands, original_bands, cross_edges, broad_edges,
    cross_resolutions, broad_resolutions, transitions, *, direction, maximum_material_gap, physical_width,
    output_slot_count, work_budget, polarity_source=None,
):
    """Measure a complete set of source compartments before qualifying any historical member."""
    if content is None or field.source_rgb.dtype != np.uint16 or output_slot_count < 2:
        return None
    ordered = field.source_rgb if query.boundary_axis == BoundaryAxis.Y else field.source_rgb.transpose(1, 0, 2)
    terminal_preflight_visits = work_budget.remaining_visits
    terminals = measure_native_aperture_terminals(
        field.source_rgb, source_id=field.source_id, query=query, observations=sequence_edges,
        transitions=transitions, occupancy=content, direction=direction, work_budget=work_budget,
    )
    original_edges = {edge.observation_id: edge for edge in sequence_edges}
    for edge in (*cross_edges, *broad_edges):
        original_edges.setdefault(edge.observation_id, edge)
    leader_groups = ()
    if len(terminals) != 2:
        # A paid bare-terminal read owns its result. The mixed path begins
        # only when the registered original edges cannot plan that read.
        if direction != 1 or work_budget.exhausted or work_budget.remaining_visits != terminal_preflight_visits:
            return None
        observed = _observe_leader_raster(
            ordered, field, query, content, sequence_edges, bands, original_bands, original_edges, transitions,
            polarity_source, work_budget=work_budget, maximum_material_gap=maximum_material_gap,
            output_slot_count=output_slot_count,
        )
        if observed is None:
            return None
        terminals, plans, plan_attempts, leader_groups, measured = observed
    else:
        plans, plan_attempts = _divider_plans(
            ordered, query, terminals, sequence_edges, bands, original_bands, original_edges, cross_resolutions,
            direction=direction, maximum_material_gap=maximum_material_gap, work_budget=work_budget,
        )
        if (len(plans) != output_slot_count - 1
                or any(first.past >= second.first for first, second in zip(plans, plans[1:]))
                or work_budget.exhausted):
            return None
        measured = _partition_dividers(
            ordered, query, plans, original_bands, original_edges, transitions, work_budget=work_budget,
        )
        if measured is None:
            return None
    donor, planes, dividers, donor_attempts = measured
    if any(not join.matches_exterior(terminal.exterior) for divider in dividers
           for join, terminal in zip(divider.joins, terminals, strict=True)):
        return None
    witnesses = _scene_cells(ordered, content, terminals, query, planes, work_budget=work_budget)
    compartments = observe_material_compartments(
        ordered.shape[:2], tuple((item.first, item.mask) for item in dividers), query.trace_positions_px,
        tuple((box, region) for box, region, _ in witnesses), trace_guard_px=1,
        expected_photo_count=output_slot_count, work_budget=work_budget,
    )
    if not compartments or work_budget.exhausted:
        return None
    ids = _raster_material_ids(field, query, plans)
    native_positions = {point.transition_id: point for point in transitions.values()}
    width_faces = ()
    if leader_groups:
        links = {}
        width_faces, face_references = _measure_width_faces(ordered, query, leader_groups, dividers, donor,
            planes, original_edges, native_positions, cross_resolutions, broad_resolutions, ids, work_budget=work_budget)
    else:
        links, face_references = _measure_original_faces(ordered, query, plans, dividers, donor, planes,
            original_edges, native_positions, broad_resolutions, ids, work_budget=work_budget)
    width_evidence = _raster_width_evidence(field.source_id, query.lane_id, terminals, ids, width_faces,
                                            original_edges, physical_width)
    source_ids = {identity for edge in sequence_edges for identity in edge.transition_ids if identity in native_positions}
    faces = (*width_faces, *(link for _, connections in links.values() for link in connections))
    source_ids.update(identity for link in faces if link is not None for sample in link.samples
                      for identity in sample.source_transition_ids)
    mask_sites = sum(divider.material.size for divider in dividers)
    fact_bound = 256 * (len(witnesses) + len(source_ids)) + 1024 * len(plans)
    # Include packing the complete captured mask and hashing its packed bytes.
    bytes_bound = 8192 + fact_bound + 2 * mask_sites
    if work_budget.exhausted or not work_budget.reserve(
            NativeCompartmentStage.SOURCE_MEMBERSHIP, fact_bound + 4 * mask_sites, bytes_bound, retain=bytes_bound):
        return None
    certificates = []
    for index, (identity, plan, divider) in enumerate(zip(ids, plans, dividers, strict=True)):
        band_id, connections = links.get(index, (None, ()))
        mask = _pack(divider.material)
        certificates.append(NativeRasterDividerCertificate(
            identity, tuple(edge.observation_id for edge in plan.edges),
            (plan.first, plan.past), divider.joins, mask, sha256(bytes.fromhex(mask)).hexdigest(),
            band_id, connections,
        ))
    measurement = NativeApertureRasterMeasurement(
        field.source_id, query.query_id, donor.observation_id, terminals,
        tuple(certificates), plan_attempts, donor_attempts, face_references,
        SPEC.transition_gap_px(query.trace_axis_scale_px_per_mm.maximum),
        SPEC.local_window_px(query.trace_axis_scale_px_per_mm.maximum) // 2,
        leader_groups,
        width_faces,
    )
    records = tuple((identity, native_positions[identity].trace_coordinate_px,
                     native_positions[identity].physical_position_interval_px)
                    for identity in sorted(source_ids, key=str))
    return NativeApertureCompartmentEvidence(
        source_id=field.source_id, lane_id=query.lane_id,
        ordered_material_ids=ids, barrier_reads=tuple(c.read_interval for c in certificates),
        native_side_bridges=tuple(((), ()) for _ in certificates), compartments=compartments,
        width_axis=query.boundary_axis, direction=direction, source_shape=ordered.shape[:2],
        original_witnesses=tuple((box, region) for box, region, _ in witnesses), raw_position_records=records,
        certified_material_edge_ids=(), terminal_content=None,
        original_scene_parents=tuple(parent for _, _, parent in witnesses), width_evidence=width_evidence,
        face_connections=(),
        aperture_scene_id=ObservationId(run_local_id("native-raster-aperture-scene", field.source_id, query.query_id, *ids)),
        raster_measurement=measurement,
    )
