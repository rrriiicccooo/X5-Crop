"""Recheck native aperture evidence against the original report's observations."""

from functools import lru_cache
import math
import re
from types import SimpleNamespace

import numpy as np

from x5crop.domain import Box, FiniteInterval
from x5crop.detection.evidence.content_occupancy_model import (
    CONTENT_OCCUPANCY_MEASUREMENT_SPEC as CONTENT, ContentOccupancyObservationSet,
)
from x5crop.detection.photo_geometry.aggregate_edge_work import (
    AggregateEdgeWork, aggregate_edge_retained_byte_bound, aggregate_edge_value_visit_bound,
)
from x5crop.detection.photo_geometry.model import (
    BoundaryAxis, BoundaryRole, MINIMUM_INDEPENDENT_SUPPORT_REGIONS, QueryPurpose,
    SPATIAL_SUPPORT_REGION_COUNT, independent_spatial_support_count, spatial_support_region_index,
)
from x5crop.detection.photo_geometry.model import PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC
from x5crop.detection.photo_geometry.native_aperture_compartments import _original_side_anchors, _source_width_pairs
from x5crop.detection.photo_geometry.native_aperture_scene import _observed_strip_roles
from x5crop.detection.photo_geometry.native_compartment_work import NativeCompartmentStage
from x5crop.detection.photo_geometry.native_exterior_cross_support import NATIVE_CODE
from x5crop.detection.photo_geometry.native_material_face_connection import _original_face_intersection
from x5crop.detection.photo_geometry.native_leading_material import (
    _distances, _oriented, _positive_faces, _registered_leading_plate_faces,
)
from x5crop.detection.photo_geometry.native_source_material_reference import _source_material_reference_plans
from x5crop.detection.photo_geometry.observation_types import BoundaryEdgeObservation, SeparatorMaterialPolarity
from x5crop.detection.photo_geometry.robust_line_fit import intersect_physical_line_regions, physical_line_region_in_slopes
from x5crop.detection.photo_geometry.separator_observations import NativeSeparatorCoreWork
from x5crop.detection.photo_geometry.sequence_polarity_model import SequencePolarityProof
from x5crop.detection.photo_geometry.template_photo_support import native_sequence_projection
from x5crop.run_local_identity import run_local_id, source_identity_scope


def _contains(container, inner):
    return container.contains(inner.minimum) and container.contains(inner.maximum)


def _valid_box(box, normal, transverse):
    return 0 <= box.left < box.right <= transverse and 0 <= box.top < box.bottom <= normal


def validate_native_compartment_work(work, evidence, lane, measurement, bounds, *, read_proof):
    """Bind paid raw work to this measurement plan and installed evidence."""
    if work is None:
        if evidence is not None:
            raise ValueError("native aperture compartments have no original source work receipt")
        return
    if (work.source_id != measurement["source_id"] or work.lane_id != lane["lane_id"]
            or work.maximum_temporary_bytes != bounds.max_peak_temporary_bytes
            or work.available_value_visits > bounds.max_pixel_queries
            or work.source_peak_bytes > lane["peak_temporary_bytes"]
            or (work.retained_bytes > 0) != (evidence is not None)):
        raise ValueError("native aperture work changed its original source, lane or reservation")
    polarity = read_proof(lane["sequence_polarity_views"], SequencePolarityProof)
    aggregate = tuple(read_proof(item, AggregateEdgeWork) for item in lane["aggregate_edge_work"])
    core = (None if lane["native_separator_core_work"] is None else
            read_proof(lane["native_separator_core_work"], NativeSeparatorCoreWork))
    prior_visits = polarity.work.value_visit_bound + aggregate_edge_value_visit_bound(aggregate)
    prior_visits += 0 if core is None else core.value_visit_bound
    prior_retained = (polarity.work.persistent_input_bytes + polarity.work.retained_bytes
                      + aggregate_edge_retained_byte_bound(aggregate))
    broad_registration = lane["native_broad_registration"]
    if (polarity.source is None or work.available_value_visits != max(0, polarity.source.maximum_value_visits - prior_visits)
            or broad_registration is not None and work.persistent_input_bytes != (
                max(prior_retained, broad_registration["coverage_peak_temporary_bytes"])
                + (0 if core is None else core.retained_byte_bound))):
        raise ValueError("native aperture work borrowed an allowance from an unrelated source stage")
    if evidence is not None:
        stages = tuple(step.stage for step in work.steps)
        count = len(evidence.ordered_material_ids)
        if (stages.count(NativeCompartmentStage.BARRIER_PLAN) != count
                or stages.count(NativeCompartmentStage.BARRIERS) != count
                or stages.count(NativeCompartmentStage.APERTURE_COMPONENTS) != 1
                or stages.count(NativeCompartmentStage.SOURCE_MEMBERSHIP) != 1
                or stages.count(NativeCompartmentStage.MATERIAL_FACE_SAMPLE) < len(evidence.face_connections)
                or evidence.terminal_content is not None and NativeCompartmentStage.TERMINAL_CONTENT not in stages):
            raise ValueError("native aperture evidence omitted its original measured stages")


def validate_native_compartment_summary(evidence, lane, measurement, extent):
    """Reject incomplete native ordinal, transition and material identity ledgers."""
    axis = BoundaryAxis.X if measurement["layout"] == "horizontal" else BoundaryAxis.Y
    shape = (extent.width, extent.height) if axis == BoundaryAxis.X else (extent.height, extent.width)
    count = lane["template_spec"]["count"]
    parts = evidence.compartments
    groups = evidence.ordered_material_ids
    reads = evidence.barrier_reads
    bridges = evidence.native_side_bridges
    if (evidence.source_id != measurement["source_id"] or evidence.lane_id != lane["lane_id"]
            or evidence.width_axis != axis or evidence.source_shape != shape
            or evidence.direction != lane["template_spec"]["direction"]
            or len(parts) != count or len(groups) != count - 1 or len(set(groups)) != len(groups)
            or len(reads) != len(groups) or len(bridges) != len(groups)
            or len(evidence.original_witnesses) != len(evidence.original_scene_parents)
            or not evidence.original_witnesses):
        raise ValueError("native aperture compartments changed their source or ordinal count")
    normal, transverse = shape
    normal_extent = FiniteInterval(-0.5, normal - 0.5)
    if (any(not 0 < first < stop < normal for first, stop in reads)
            or any(left[1] >= right[0] for left, right in zip(reads, reads[1:]))
            or tuple(part.ordinal for part in parts) != tuple(range(1, count + 1))
            or parts[0].source_normal_extent_px.minimum != normal_extent.minimum
            or parts[-1].source_normal_extent_px.maximum != normal_extent.maximum):
        raise ValueError("native aperture compartments lost their ordered physical dividers")
    registered_groups = {}
    for band in lane["separator_bands"]:
        group = band["native_film_material_group_id"]
        if group is not None:
            registered_groups.setdefault(group, set()).update(
                (band["left_edge_observation_id"], band["right_edge_observation_id"]))
    certified = sorted({identity for edge_ids in registered_groups.values() for identity in edge_ids})
    if set(groups) != registered_groups.keys() or list(evidence.certified_material_edge_ids) != certified:
        raise ValueError("native aperture compartments changed registered material groups or faces")
    if any(not _valid_box(box, normal, transverse) or region not in range(SPATIAL_SUPPORT_REGION_COUNT)
           for box, region in evidence.original_witnesses):
        raise ValueError("native aperture compartment witness changed its native domain")
    indices = sorted(index for part in parts for index in part.witness_indices)
    if indices != list(range(len(evidence.original_witnesses))):
        raise ValueError("native aperture compartments lost or duplicated an original ordinal witness")
    traces = tuple(trace for trace, _ in parts[0].original_trace_bounds)
    if not traces or traces != tuple(sorted(set(traces))) or any(not 0 < trace < transverse - 1 for trace in traces):
        raise ValueError("native aperture compartments lost their registered trace lattice")
    for part in parts:
        extent = part.source_normal_extent_px
        witnesses = tuple(evidence.original_witnesses[index] for index in part.witness_indices)
        if (not _contains(normal_extent, extent)
                or tuple(trace for trace, _ in part.original_trace_bounds) != traces
                or any(not _contains(extent, bound) for _, bound in part.original_trace_bounds)
                or part.witness_indices != tuple(sorted(part.witness_indices))
                or {region for _, region in witnesses} != set(range(SPATIAL_SUPPORT_REGION_COUNT))
                or any(not _contains(extent, FiniteInterval(box.top - 0.5, box.bottom - 0.5)) for box, _ in witnesses)):
            raise ValueError("native aperture compartment changed its physical ordinal envelope")
    for first, stop, before, after, sides in (
            (*cut, before, after, sides) for cut, before, after, sides in zip(reads, parts[:-1], parts[1:], bridges, strict=True)):
        cut = FiniteInterval(first - 0.5, stop - 0.5)
        if (not cut.contains(before.source_normal_extent_px.maximum)
                or not cut.contains(after.source_normal_extent_px.minimum) or not all(sides)
                or any(not first <= item.anchor.trace < stop or not _contains(item.anchor.full_position_px, item.bridge_px)
                    or len(item.true_exterior_rgb[0]) != 3 or len(item.true_exterior_rgb[1]) != 3
                    or any(not 0 <= low <= high <= 65535 or high - low > NATIVE_CODE
                           for low, high in zip(*item.true_exterior_rgb, strict=True))
                    for side in sides for item in side)):
            raise ValueError("native aperture divider lost its registered side bindings")
    positions = evidence.raw_position_records
    if (tuple(identity for identity, _, _ in positions) != tuple(sorted({identity for identity, _, _ in positions}))
            or any(not 0 <= trace < transverse or not _contains(normal_extent, interval)
                   for _, trace, interval in positions)):
        raise ValueError("native aperture proof changed original transition coordinates")
    width = evidence.width_evidence
    if width is not None and (width.source_id != evidence.source_id or width.lane_id != evidence.lane_id
                              or width.separator_material_ids != groups):
        raise ValueError("common width evidence borrowed another source or material divider")
    for link in evidence.face_connections:
        if (link.material_group_id not in registered_groups
                or link.material_edge_id not in registered_groups[link.material_group_id]
                or link.original_edge_id == link.material_edge_id or not link.samples):
            raise ValueError("native same-face evidence lost its registered material parent")


def _face_region(link, edges, positions, traces):
    original = edges.get(link.original_edge_id)
    material = edges.get(link.material_edge_id)
    if original is None or material is None:
        return None
    originals = {positions[identity][0]: identity for identity in original.transition_ids if identity in positions}
    peers = {positions[identity][0]: identity for identity in material.transition_ids if identity in positions}
    comparable = tuple(sorted(originals.keys() & peers.keys()))
    trace_union = tuple(sorted(originals.keys() | peers.keys()))
    if (len(originals) != len(original.transition_ids) or len(peers) != len(material.transition_ids)
            or independent_spatial_support_count(traces, comparable) < MINIMUM_INDEPENDENT_SUPPORT_REGIONS
            or independent_spatial_support_count(traces, trace_union) != SPATIAL_SUPPORT_REGION_COUNT
            or tuple(sample.trace for sample in link.samples) != trace_union):
        return None
    region = _original_face_intersection(original, material)
    for sample in link.samples:
        ids = tuple(family[sample.trace] for family in (originals, peers) if sample.trace in family)
        low = math.ceil(max(positions[identity][1].minimum for identity in ids))
        high = math.floor(min(positions[identity][1].maximum for identity in ids))
        if (region is None or sample.source_transition_ids != ids or low > high
                or not _contains(FiniteInterval(low - 0.5, high + 0.5), sample.observed_center_px)
                or sample.minimum_signed_material_contrast_codes < NATIVE_CODE):
            return None
        slopes = [vertex[1] for vertex in region.vertices]
        ray = physical_line_region_in_slopes(((float(sample.trace), sample.observed_center_px),),
            FiniteInterval(min(slopes), max(slopes)), region.reference_trace_px)
        region = None if ray is None else intersect_physical_line_regions(region, ray)
    return region


def validate_native_compartment_inputs(evidence, inputs, queries, base, measurement, observations, *, read_proof):
    """Replay the source bindings around the independently measured native raster facts."""
    if evidence.source_id != measurement["field"]["source_id"]:
        raise ValueError("native aperture replay borrowed another original TIFF")
    raw_content = [body for body in measurement["content_occupancy"] if body["lane_id"] == evidence.lane_id]
    if len(raw_content) != 1:
        raise ValueError("native aperture replay lost its original content observation set")
    content = read_proof(raw_content[0], ContentOccupancyObservationSet)
    by_purpose = {item.query.purpose: item for item in queries}
    traces = tuple(trace for trace, _ in evidence.compartments[0].original_trace_bounds)
    sequence_traces = {measure.query.trace_positions_px for measure in queries
                       if measure.query.purpose in {QueryPurpose.SEQUENCE_BASELINE, QueryPurpose.SEQUENCE_ANCHOR_WINDOW}}
    if traces not in sequence_traces:
        raise ValueError("native aperture replay changed the original registered sequence traces")
    registered = SimpleNamespace(source_id=evidence.source_id,
        shared_cores=tuple(SimpleNamespace(group_id=identity) for identity in evidence.ordered_material_ids))
    edges = {edge.observation_id: edge for edge in inputs.observations}
    roles = _observed_strip_roles(inputs.outer_material_boundaries, inputs.separator_bands, registered, edges,
                                 evidence.direction)
    if len(roles) != len(evidence.compartments):
        raise ValueError("native aperture replay lost the original start/end family for an ordinal")
    with source_identity_scope():
        scene_id = run_local_id("native-aperture-scenes", evidence.source_id, evidence.lane_id,
            tuple((tuple(sorted(starts, key=str)), tuple(sorted(ends, key=str))) for starts, ends in roles))
    if evidence.aperture_scene_id != scene_id:
        raise ValueError("native aperture evidence changed its original scene identity")
    expected_pairs = _source_width_pairs(roles, edges, evidence.direction, inputs.template.frame_width_px)
    if expected_pairs != (() if evidence.width_evidence is None else evidence.width_evidence.pairs):
        raise ValueError("native aperture common width changed its independent original pairs")

    @lru_cache(maxsize=None)
    def projection(identity, first, last):
        edge = edges[identity]
        constraint = edge.sequence_connection_constraint
        region = edge.physical_line_region if constraint is None else constraint.physical_line_region
        return native_sequence_projection(edge.effective_full_position_interval_px, edge.full_direction_interval_degrees,
            edge.reference_trace_px, region, FiniteInterval(first, last - 1))

    original_cells = {observation.observation_id: set(observation.source_cells) for observation in content.observations}
    for part, (starts, ends) in zip(evidence.compartments[::evidence.direction], roles, strict=True):
        low_side, high_side = (starts, ends) if evidence.direction > 0 else (ends, starts)
        for index in part.witness_indices:
            box, region = evidence.original_witnesses[index]
            parent = evidence.original_scene_parents[index]
            original = box if evidence.width_axis == BoundaryAxis.Y else Box(box.top, box.left, box.bottom, box.right)
            if (parent not in original_cells or original not in original_cells[parent]
                    or not traces[0] <= box.left < box.right <= traces[-1]
                    or region != spatial_support_region_index(traces, (box.left + box.right - 1) / 2)
                    or max(projection(identity, box.left, box.right).maximum for identity in low_side) >= box.top
                    or min(projection(identity, box.left, box.right).minimum for identity in high_side) <= box.bottom - 1):
                raise ValueError("native aperture ordinal witness changed original content or its physical photo")

    parents = {row.observation_id: row for row in base.observations}
    reference_anchors = (_original_side_anchors(base.top_bindings, parents, by_purpose[QueryPurpose.TOP_CORRIDOR]),
                         _original_side_anchors(base.bottom_bindings, parents, by_purpose[QueryPurpose.BOTTOM_CORRIDOR]))
    anchor_sets = tuple(map(set, reference_anchors))
    if any(bridge.anchor not in allowed for sides in evidence.native_side_bridges
           for side, allowed in zip(sides, anchor_sets, strict=True) for bridge in side):
        raise ValueError("native material divider changed its original signed Cross side anchors")

    positions = evidence.positions_by_transition
    physical_parents = (*edges.values(), *(read_proof(row, BoundaryEdgeObservation)
        for name in ("cross_height_edges", "broad_material_edges") for row in observations[name]))
    traces_by_id = {}
    for edge in physical_parents:
        for identity in edge.transition_ids:
            traces_by_id.setdefault(identity, set()).update(edge.trace_coordinates_px)
    if any(identity not in traces_by_id or trace not in traces_by_id[identity]
           for identity, (trace, _) in positions.items()):
        raise ValueError("native aperture replay introduced a foreign raw transition")
    for query in queries:
        for point in (*query.transitions, *query.broad_material_transitions):
            if point.transition_id in positions and positions[point.transition_id] != (
                    point.trace_coordinate_px, point.physical_position_interval_px):
                raise ValueError("native aperture replay changed an original transition interval")
    for link in evidence.face_connections:
        if _face_region(link, edges, positions, traces) != link.shared_native_region:
            raise ValueError("native same-face association changed its full independent line region")

    terminal = evidence.terminal_content
    if terminal is None:
        return
    part = evidence.compartments[-1] if terminal.increasing_side else evidence.compartments[0]
    registered_terminal = [boundary.native_source_exterior for boundary in inputs.outer_material_boundaries
                           if boundary.role == BoundaryRole.END and boundary.native_source_exterior is not None
                           and boundary.native_aperture_scene_id == evidence.aperture_scene_id]
    raw_end = next((item for item in registered_terminal if item.side_increasing == terminal.increasing_side), None)
    if raw_end is None or raw_end.source_id != evidence.source_id:
        raise ValueError("native terminal content lost its source exterior association")
    first, stop = raw_end.normal_read_interval
    extent = part.source_normal_extent_px
    expected = Box(traces[0], max(first, math.ceil(extent.minimum + 0.5)),
                   traces[-1] + 1, min(stop, math.floor(extent.maximum + 0.5)))
    originals = {evidence.original_witnesses[index][0] for index in part.witness_indices}
    observed = terminal.observed_region
    if (terminal.ordinal != part.ordinal or not observed.valid() or observed != expected or not terminal.cells
            or terminal.observed_cell_count < len(terminal.cells)
            or terminal.exterior_lower_rgb != tuple(value - NATIVE_CODE for value in raw_end.rgb_minimum)
            or any(not 0 <= dark < white for dark, white in zip(terminal.dark_upper_rgb, terminal.exterior_lower_rgb, strict=True))
            or any(cell.earlier_confirmed_scene not in originals or not cell.box.valid()
                   or not (observed.left <= cell.box.left < cell.box.right <= observed.right
                           and observed.top <= cell.box.top < cell.box.bottom <= observed.bottom)
                   or cell.second_direction_signal < CONTENT.minimum_internal_gradient_signal_codes
                   or not CONTENT.minimum_second_eigenvalue_fraction <= cell.second_direction_fraction <= 1
                   for cell in terminal.cells)):
        raise ValueError("native terminal texture changed its original exterior or scene witnesses")


def validate_native_compartment_material(evidence, native_edges, film_bands, native_outer, *,
                                          original_edges, direct_bands, query, transitions, registration_gap):
    """Replay new film pairs and strip ends alongside the unchanged legacy projection."""
    from .report_validation import _validate_separator_material_states
    from x5crop.report.read_models import typed_read_model

    _validate_separator_material_states(typed_read_model(film_bands))
    by_id = {edge.observation_id: edge for edge in native_edges}
    referenced = set()
    for band in film_bands:
        left = by_id.get(band.left_edge_observation_id)
        right = by_id.get(band.right_edge_observation_id)
        if (left is None or right is None or not re.fullmatch(r"native-film-separator:[1-9][0-9]*", band.observation_id)
                or band.material_polarity != SeparatorMaterialPolarity.DARK or left.polarity != -1 or right.polarity != 1
                or band.left_run_id != left.run_id or band.right_run_id != right.run_id
                or band.gap_interval_px != FiniteInterval(
                    right.fit_position_interval_px.minimum - left.fit_position_interval_px.maximum,
                    right.fit_position_interval_px.maximum - left.fit_position_interval_px.minimum)
                or band.continuous_support_fraction != min(left.continuous_support_fraction, right.continuous_support_fraction)
                or not set(band.transition_ids) <= set(left.transition_ids) | set(right.transition_ids)
                or not set(band.transition_ids).intersection(left.transition_ids)
                or not set(band.transition_ids).intersection(right.transition_ids)):
            raise ValueError("native film separator changed its measured raw edge pair")
        referenced.update((left.observation_id, right.observation_id))
    if referenced != by_id.keys():
        raise ValueError("native film material lost its complete registered edge set")
    original_by_id = {edge.observation_id: edge for edge in original_edges}
    plans = _source_material_reference_plans(SimpleNamespace(source_id=evidence.source_id), query,
                                             direct_bands, original_edges, registration_gap, evidence.source_shape)
    for boundary in native_outer:
        if (boundary.native_aperture_scene_id != evidence.aperture_scene_id
                or boundary.boundary_edge_observation_id not in original_by_id
                or boundary.exterior_edge_observation_id not in original_by_id):
            raise ValueError("native strip end borrowed another aperture, line or TIFF")
        if boundary.native_source_exterior is not None:
            _validate_native_exterior_end(boundary, plans, query, transitions)
        else:
            _validate_native_leading_end(boundary, evidence, query, direct_bands, original_edges,
                                         original_by_id, transitions, registration_gap)


def _validate_native_exterior_end(boundary, plans, query, transitions):
    native = boundary.native_source_exterior
    plans = [(plan, ids) for plan, ids in plans
             if plan.outer_edge_id == boundary.exterior_edge_observation_id
             and (plan.separator_band_id,) == boundary.supporting_band_observation_ids
             and native.source_id == plan.source_id and native.query_id == plan.query_id
             and native.side_increasing == plan.increasing_side
             and native.normal_read_interval == plan.normal_interval
             and native.trace_rail_depth == plan.exterior_rail_width]
    if (len(plans) != 1 or tuple(trace for trace, _, _ in native.exact_front_samples) != query.trace_positions_px
            or {identity for _, _, identity in native.exact_front_samples} != set(plans[0][1])
            or any(high - low > NATIVE_CODE for low, high in zip(native.rgb_minimum, native.rgb_maximum, strict=True))):
        raise ValueError("native terminal exterior changed its complete registered TIFF fronts")
    for trace, position, identity in native.exact_front_samples:
        point = transitions.get(str(identity))
        if (point is None or point.trace_coordinate_px != trace
                or not point.physical_position_interval_px.contains(position)):
            raise ValueError("native terminal exterior changed its original trace peak")


def _validate_native_leading_end(boundary, evidence, query, direct_bands, original_edges,
                                 original_by_id, transitions, registration_gap):
    support = boundary.native_leading_material
    direction = evidence.direction
    normal, _ = evidence.source_shape
    plate = _registered_leading_plate_faces(original_edges, direct_bands, query.trace_positions_px, direction)
    radius = (SPEC.local_window_px(query.trace_axis_scale_px_per_mm.maximum) - 1) // 2
    scale = query.boundary_axis_scale_px_per_mm.maximum
    windows = SPEC.local_window_px(scale), SPEC.broad_material_window_px(scale)
    if (plate is None or support.source_id != evidence.source_id or support.query_id != query.query_id
            or support.direction != direction or support.source_normal_length != normal
            or support.transverse_radius != radius or support.normal_window_sizes != windows):
        raise ValueError("native leading material changed its source plate or measurement domain")
    band, first, exterior = plate
    inner = original_by_id[boundary.boundary_edge_observation_id]
    outer_interval = _oriented(exterior.effective_full_position_interval_px, direction, normal)
    inner_interval = _oriented(inner.effective_full_position_interval_px, direction, normal)
    width = FiniteInterval(inner_interval.minimum - outer_interval.maximum, inner_interval.maximum - outer_interval.minimum)
    if (support.source_plate_band_id != (None if band is None else band.observation_id)
            or support.source_plate_edge_ids != (first.observation_id, exterior.observation_id)
            or boundary.exterior_edge_observation_id != exterior.observation_id or boundary.material_interval_px != width
            or not 2 * windows[0] <= width.minimum <= width.maximum <= registration_gap
            or inner.observation_id not in support.associated_broad_observation_ids):
        raise ValueError("native leading material borrowed another physical plate or START edge")
    accepted = []
    for reading in support.material_traces:
        point = transitions.get(str(reading.inner_transition_id))
        outer_point = None if reading.exterior_transition_id is None else transitions.get(str(reading.exterior_transition_id))
        planes = np.asarray(reading.held_out_planes)
        distances = tuple(_distances(colors, planes) for colors in reading.face_rgb)
        if (point is None or point.transition_id not in inner.transition_ids or point.trace_coordinate_px != reading.trace
                or point.physical_position_interval_px != reading.inner_full_position
                or reading.exterior_transition_id is not None and (outer_point is None
                    or outer_point.transition_id not in exterior.transition_ids or outer_point.trace_coordinate_px != reading.trace
                    or reading.exterior_full_position != outer_point.physical_position_interval_px)
                or distances != reading.face_distances):
            raise ValueError("native leading material changed its paired raw traces or held-out face response")
        if _positive_faces(distances):
            accepted.append(reading.trace)
    if tuple(accepted) != support.paired_supported_traces:
        raise ValueError("native leading material changed its complete signed support")
