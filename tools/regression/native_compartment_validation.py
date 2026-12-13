"""Recheck native aperture evidence against the original report's observations."""

from dataclasses import replace
from functools import lru_cache
from hashlib import sha256
import math
import re
from types import SimpleNamespace

import numpy as np
from scipy.ndimage import label

from x5crop.domain import Box, FiniteInterval, ObservationId
from x5crop.detection.evidence.content_occupancy_model import (
    CONTENT_OCCUPANCY_MEASUREMENT_SPEC as CONTENT, ContentOccupancyObservationSet,
)
from x5crop.detection.photo_geometry.aggregate_edge_support import resolve_aggregate_separator_support
from x5crop.detection.photo_geometry.aggregate_edge_work import (
    AggregateEdgeWork, aggregate_edge_retained_byte_bound, aggregate_edge_value_visit_bound,
)
from x5crop.detection.photo_geometry.model import (
    BoundaryAxis, BoundaryRole, MINIMUM_INDEPENDENT_SUPPORT_REGIONS, QueryPurpose,
    SPATIAL_SUPPORT_REGION_COUNT, independent_spatial_support_count, spatial_support_region_index,
)
from x5crop.detection.photo_geometry.model import PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC
from x5crop.detection.photo_geometry.native_aperture_compartments import _original_side_anchors, _source_width_pairs
from x5crop.detection.photo_geometry.native_aperture_leader_connection import (
    NativeLeadingRasterTerminal, registered_leading_band,
)
from x5crop.detection.photo_geometry.native_aperture_raster import (
    _divider_plans, _leader_raster_groups, _material_bands, _raster_width_evidence, _registered_width_face_plans,
)
from x5crop.detection.photo_geometry.native_aperture_scene import _observed_strip_roles
from x5crop.detection.photo_geometry.native_compartment_work import (
    NativeCompartmentBudget, NativeCompartmentStage, NativeCompartmentWork,
)
from x5crop.detection.photo_geometry.native_exterior_cross_support import NATIVE_CODE
from x5crop.detection.photo_geometry.native_film_material import _strict_interior_windows, paired_stock_color_planes
from x5crop.detection.photo_geometry.native_material_compartments import (
    observe_material_compartments, observe_material_side_bridge,
)
from x5crop.detection.photo_geometry.native_material_direct_rails import extend_measured_material_at_traces
from x5crop.detection.photo_geometry.native_material_face_connection import (
    _original_face_intersection, observe_native_material_face_connection,
)
from x5crop.detection.photo_geometry.native_leading_material import (
    _distances, _oriented, _positive_faces, _registered_leading_plate_faces,
)
from x5crop.detection.photo_geometry.native_photo_material_membership import _unpack
from x5crop.detection.photo_geometry.native_source_material_reference import (
    _source_material_reference_plans, reserve_source_material_reference_work,
)
from x5crop.detection.photo_geometry.observation_types import (
    AggregateEdgeResolution, BoundaryEdgeMeasurementBasis, BoundaryEdgeObservation,
    SeparatorBandMeasurementBasis, SeparatorBandObservation, SeparatorMaterialPolarity,
)
from x5crop.detection.photo_geometry.robust_line_fit import intersect_physical_line_regions, physical_line_region_in_slopes
from x5crop.detection.photo_geometry.separator_observations import NativeSeparatorCoreWork
from x5crop.detection.photo_geometry.sequence_polarity_model import SequencePolarityProof
from x5crop.detection.photo_geometry.source_geometry import SourceScanGeometry
from x5crop.detection.photo_geometry.template_measurement_plan import _gap_interval_px, _scaled_extent
from x5crop.detection.photo_geometry.template_photo_support import native_sequence_projection
from x5crop.run_local_identity import run_local_id, source_identity_scope

from .material_registration_validation import _derived_physical_records, _replay_aggregate_stages
from .native_leading_raster_validation import replay_leading_connection, replay_mixed_terminal_start


def _contains(container, inner):
    return container.contains(inner.minimum) and container.contains(inner.maximum)


def _valid_box(box, normal, transverse):
    return 0 <= box.left < box.right <= transverse and 0 <= box.top < box.bottom <= normal


def validate_native_compartment_work(work, evidence, lane, measurement, bounds, *, read_proof, guarded=None, leading=None,
                                     separator_face=None, terminal_stock=None, optical_ordinals=None, single_aperture=None):
    """Bind paid raw work to this measurement plan and installed evidence."""
    sources = sum(item is not None for item in (
        evidence, guarded, leading, separator_face, terminal_stock, optical_ordinals, single_aperture))
    if work is None:
        if sources:
            raise ValueError("native aperture compartments have no original source work receipt")
        return
    if (work.source_id != measurement["source_id"] or work.lane_id != lane["lane_id"]
            or work.maximum_temporary_bytes != bounds.max_peak_temporary_bytes
            or work.available_value_visits > bounds.max_pixel_queries
            or work.source_peak_bytes > lane["peak_temporary_bytes"]
            or sources > 1 or (work.retained_bytes > 0) != bool(sources)):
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
    if evidence is None:
        return
    stages = tuple(step.stage for step in work.steps)
    raster = evidence.raster_measurement
    count = len(evidence.ordered_material_ids)
    plans = count if raster is None else len(raster.plan_attempts)
    if raster is not None and raster.leader_divider_groups:
        plans = sum(len(group.original_plans) for group in raster.leader_divider_groups)
    reads = count if raster is None else sum(len(item.attempted_reads) for item in raster.donor_attempts)
    faces = len(evidence.face_connections) if raster is None else sum(len(item.face_connections) for item in raster.dividers)
    if (stages.count(NativeCompartmentStage.BARRIER_PLAN) != plans
            or stages.count(NativeCompartmentStage.BARRIERS) != reads
            or stages.count(NativeCompartmentStage.APERTURE_COMPONENTS) != 1
            or stages.count(NativeCompartmentStage.SOURCE_MEMBERSHIP) != 1
            or stages.count(NativeCompartmentStage.MATERIAL_FACE_SAMPLE) < faces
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
    raster = evidence.raster_measurement
    if raster is None and (set(groups) != registered_groups.keys() or list(evidence.certified_material_edge_ids) != certified):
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
                or not cut.contains(after.source_normal_extent_px.minimum)
                or raster is None and not all(sides)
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
    if raster is not None:
        _validate_raster_summary(evidence, lane, traces)


def _registered_raster_inputs(evidence, lane, read_proof, *, optical=False):
    polarity = read_proof(lane["sequence_polarity_views"], SequencePolarityProof)
    source = polarity.source
    registration = lane["native_broad_registration"]
    if source is None or source.normalization_baseline is None or registration is None:
        raise ValueError("native raster lost its registered source measurement")
    query = source.normalization_baseline.query
    measurements = (source.normalization_baseline, *source.measurements)
    points = _raster_points(measurements)
    sequence_edges = _replay_aggregate_stages(
        polarity, registration, lane["aggregate_edge_work"], read_proof=read_proof)
    source_edges = {edge.observation_id: edge for edge in sequence_edges}
    cross_edges, broad_edges = (
        tuple(read_proof(row, BoundaryEdgeObservation) for row in registration[name])
        for name in ("cross_height_edges", "broad_material_edges"))
    for edge in (*cross_edges, *broad_edges):
        source_edges.setdefault(edge.observation_id, edge)
    cross_resolutions, broad_resolutions = (
        tuple(read_proof(row, AggregateEdgeResolution) for row in registration[name])
        for name in ("cross_height_edge_resolutions", "broad_material_edge_resolutions"))
    bands = tuple(read_proof(row, SeparatorBandObservation) for row in lane["separator_bands"])
    raw_bands = tuple(read_proof(row, SeparatorBandObservation) for row in lane["native_raster_raw_bands"])
    original = (polarity.baseline_observations if polarity.coherent_role_projection is None
                else polarity.coherent_role_projection)
    projected = tuple(replace(band,native_material_separator_position=None,native_registered_compartment_group_id=None)
                      for band in bands if band.measurement_basis != SeparatorBandMeasurementBasis.NATIVE_FILM_MATERIAL
                      ) if optical else bands
    _validate_raster_bands(raw_bands, projected, (original, cross_edges, broad_edges),
                           (cross_resolutions, broad_resolutions), sequence_edges, points)
    geometry = read_proof(lane["source_scan_geometry"], SourceScanGeometry)
    frame, scale = geometry.frame_spec, geometry.width_state.scale_authority
    width = _scaled_extent(frame.frame_width_mm, scale, *frame.width_factor_bounds)
    maximum_gap = _gap_interval_px(frame, scale, width).maximum
    return SimpleNamespace(query=query, measurements=measurements, points=points, sequence_edges=sequence_edges,
                           source_edges=source_edges, cross_edges=cross_edges, broad_edges=broad_edges,
                           bands=projected, raw_bands=raw_bands, cross_resolutions=cross_resolutions,
                           broad_resolutions=broad_resolutions, maximum_gap=maximum_gap, physical_width=width,
                           polarity_source=source)


def _validate_raster_bands(raw, projected, edge_sources, resolutions, sequence_edges, points):
    bases = (SeparatorBandMeasurementBasis.DIRECT_TRACE, SeparatorBandMeasurementBasis.CROSS_HEIGHT_AGGREGATE,
             SeparatorBandMeasurementBasis.BROAD_MATERIAL_TRACE)
    if any(band.measurement_basis not in bases for band in raw) or len({band.observation_id for band in raw}) != len(raw):
        raise ValueError("native raster repeated or replaced an original raw material band")
    groups = []
    for basis, edges in zip(bases, edge_sources, strict=True):
        by_id = {edge.observation_id: edge for edge in edges}
        group = tuple(band for band in raw if band.measurement_basis == basis)
        for band in group:
            left, right = (by_id.get(identity) for identity in (band.left_edge_observation_id, band.right_edge_observation_id))
            if left is None or right is None:
                raise ValueError("native raster raw material left its original registered edge family")
            gap = FiniteInterval(max(0., right.fit_position_interval_px.minimum - left.fit_position_interval_px.maximum),
                                 max(0., right.fit_position_interval_px.maximum - left.fit_position_interval_px.minimum))
            polarity = {(-1, 1): SeparatorMaterialPolarity.DARK, (1, -1): SeparatorMaterialPolarity.LIGHT}
            if (band.left_run_id != left.run_id or band.right_run_id != right.run_id or band.gap_interval_px != gap
                    or band.material_polarity != polarity.get((left.polarity, right.polarity))
                    or band.continuous_support_fraction != min(left.continuous_support_fraction, right.continuous_support_fraction)
                    or left.fit_position_interval_px.center >= right.fit_position_interval_px.center
                    or band.native_film_material_group_id is not None or band.native_registered_compartment_group_id is not None
                    or band.native_gap_bound is not None or band.native_face_extensions):
                raise ValueError("native raster raw material changed its original geometry, run or signed support")
            sampled = frozenset(band.transition_ids)
            left_ids = sampled.intersection(left.transition_ids)
            right_ids = sampled.intersection(right.transition_ids)
            if not left_ids or not right_ids or left_ids | right_ids != sampled or not sampled <= points.keys():
                raise ValueError("native raster raw material borrowed another registered peak")
            left_samples, right_samples = ({points[identity].trace_coordinate_px: points[identity] for identity in ids}
                                           for ids in (left_ids, right_ids))
            if (len(left_samples) != len(left_ids) or len(right_samples) != len(right_ids)
                    or left_samples.keys() != right_samples.keys()
                    or any(left_samples[trace].canonical_coordinate_px >= right_samples[trace].canonical_coordinate_px
                           for trace in left_samples)):
                raise ValueError("native raster raw material lost its original paired traces")
        groups.append(group)
    direct, cross, broad = groups
    with source_identity_scope():
        cross = resolve_aggregate_separator_support(cross, resolutions[0], sequence_edges, direct, aggregate_basis=bases[1])
        broad = resolve_aggregate_separator_support(broad, resolutions[1], sequence_edges, (*direct, *cross), aggregate_basis=bases[2])
    undecorated = tuple(replace(item, native_face_extensions=()) if item.native_face_extensions else item
                       for item in projected)
    if _derived_physical_records((*direct, *cross, *broad)) != _derived_physical_records(undecorated):
        raise ValueError("native raster divider plans changed the original projected material bands")


def _raster_points(measurements):
    points = {}
    for measurement in measurements:
        for point in (*measurement.transitions, *measurement.cross_height_transitions,
                      *measurement.broad_material_transitions):
            if points.setdefault(point.transition_id, point) != point:
                raise ValueError("native raster lost the original registered peak identity")
    return points


def _validate_raster_query(evidence, query, traces):
    raster = evidence.raster_measurement
    if (query.purpose != QueryPurpose.SEQUENCE_BASELINE or query.lane_id != evidence.lane_id or query.query_id != raster.query_id
            or query.boundary_axis != evidence.width_axis or query.trace_positions_px != traces
            or raster.source_id != evidence.source_id
            or raster.short_kernel != SPEC.transition_gap_px(query.trace_axis_scale_px_per_mm.maximum)
            or raster.long_kernel != SPEC.local_window_px(query.trace_axis_scale_px_per_mm.maximum) // 2):
        raise ValueError("native raster changed its source, lane or registered sequence query")


def _terminal_dimensions(evidence, query):
    normal, transverse = evidence.source_shape
    traces = query.trace_positions_px
    depth = 24 * max(CONTENT.internal_subcells_per_axis,
                     math.floor(query.boundary_axis_scale_px_per_mm.minimum * CONTENT.cell_extent_mm))
    rail = max(CONTENT.internal_subcells_per_axis,
               math.floor(query.trace_axis_scale_px_per_mm.minimum * CONTENT.cell_extent_mm))
    if normal <= 2 * depth or not rail <= traces[0] < traces[-1] < transverse - rail:
        raise ValueError("native raster terminal changed its registered source dimensions")
    return depth, rail


def _validate_raster_terminals(evidence, query, sequence_edges, points, content):
    depth, rail = _terminal_dimensions(evidence, query)
    normal, transverse = evidence.source_shape
    traces = query.trace_positions_px
    positions = evidence.positions_by_transition
    edges = {edge.observation_id: edge for edge in sequence_edges}
    parent_cells = {item.observation_id: set(item.source_cells) for item in content.observations}
    for terminal, part in zip(evidence.raster_measurement.terminals,
                              (evidence.compartments[0], evidence.compartments[-1]), strict=True):
        exterior = terminal.exterior
        increasing = exterior.side_increasing
        limits = (normal - depth, normal) if increasing else (0, depth)
        role = BoundaryRole.END if increasing == (evidence.direction > 0) else BoundaryRole.START
        edge = edges.get(terminal.observation_id)
        samples = exterior.exact_front_samples
        if (terminal.role != role or exterior.normal_read_interval != limits
                or exterior.trace_rail_depth != rail or edge is None or role not in edge.qualified_anchor_roles
                or edge.measurement_basis not in (BoundaryEdgeMeasurementBasis.DIRECT_TRACE,
                                                  BoundaryEdgeMeasurementBasis.DIRECT_WITH_AGGREGATE)
                or not limits[0] < edge.canonical_position_px < limits[1] - 1
                or tuple(trace for trace, _, _ in samples) != traces
                or set(edge.transition_ids) != {identity for _, _, identity in samples}
                or any(high - low > NATIVE_CODE
                       for low, high in zip(exterior.rgb_minimum, exterior.rgb_maximum, strict=True))):
            raise ValueError("native raster terminal lost its independent exterior and original edge")
        for trace, normal_position, identity in samples:
            point = points.get(identity)
            if (point is None or not limits[0] < normal_position < limits[1] - 1
                    or point.trace_coordinate_px != trace
                    or not point.physical_position_interval_px.contains(normal_position)
                    or positions.get(identity) != (trace, point.physical_position_interval_px)):
                raise ValueError("native raster terminal changed an original registered peak")

        witnesses = terminal.scene_witnesses
        groups = tuple(witness.spatial_region for witness in witnesses)
        if (len(set(witnesses)) != len(witnesses) or groups != tuple(sorted(groups))
                or any(not 1 <= groups.count(region) <= 2 for region in range(SPATIAL_SUPPORT_REGION_COUNT))):
            raise ValueError("native raster terminal lost its spatially independent scene witnesses")
        for witness in witnesses:
            box = witness.box
            original = box if evidence.width_axis == BoundaryAxis.Y else Box(box.top, box.left, box.bottom, box.right)
            if (not _valid_box(box, normal, transverse) or not traces[0] <= box.left < box.right <= traces[-1] + 1
                    or not limits[0] <= box.top < box.bottom <= limits[1]
                    or spatial_support_region_index(traces, (box.left + box.right - 1) / 2) != witness.spatial_region
                    or not _contains(part.source_normal_extent_px, FiniteInterval(box.top - .5, box.bottom - .5))
                    or original not in parent_cells.get(witness.content_observation_id, ())):
                raise ValueError("native raster terminal borrowed a scene outside its original aperture")


def _validate_raster_join(join, material, first, terminal, *, short_kernel, long_kernel):
    rows, width = material.shape
    index = join.original_coordinate - first
    if not long_kernel <= index < rows - long_kernel:
        raise ValueError("native raster bridge left its independently measured read window")
    if any(high < original_low - NATIVE_CODE or low > original_high + NATIVE_CODE
           for low, high, original_low, original_high in zip(
               join.exterior_rgb_minimum, join.exterior_rgb_maximum,
               terminal.exterior.rgb_minimum, terminal.exterior.rgb_maximum, strict=True)):
        raise ValueError("native raster bridge changed its independently measured exterior side")
    row = material[index, ::-1] if join.side_increasing else material[index]
    dark = np.flatnonzero(row)
    if not len(dark):
        raise ValueError("native raster bridge lost its original material component")
    material_first = int(dark[0])
    stop = min(width, material_first + 2 * long_kernel + 1)
    if not 2 * (long_kernel + 1) + long_kernel < material_first <= width // 2 or len(join.oriented_source_rgb) != stop:
        raise ValueError("native raster bridge changed its original transverse read")
    source = np.asarray(join.oriented_source_rgb, dtype=np.uint16)
    lower = np.asarray(join.exterior_rgb_minimum, dtype=np.int32)
    upper = np.asarray(join.exterior_rgb_maximum, dtype=np.int32)
    exterior = np.all((source >= lower - NATIVE_CODE) & (source <= upper + NATIVE_CODE), axis=1)
    foreground = np.flatnonzero(~exterior)
    if not len(foreground) or not 0 < material_first - int(foreground[0]) <= short_kernel:
        raise ValueError("native raster bridge lost its signed exterior-to-material interval")
    raw_envelope = FiniteInterval(int(foreground[0]) - 1.5, material_first + .5)
    bridge = observe_material_side_bridge(source, exterior, row[:stop], raw_envelope,
                                          short_kernel=short_kernel, long_kernel=long_kernel)
    if bridge is not None and join.side_increasing:
        bridge = FiniteInterval(width - 1 - bridge.maximum, width - 1 - bridge.minimum)
    if bridge != join.transverse_bridge_px:
        raise ValueError("native raster bridge changed the two-scale response of its original samples")


def _replay_raster_mask(divider, plan, traces, terminals, *, short_kernel, long_kernel):
    first, past = divider.read_interval
    width = len(plan.starts)
    material = _unpack(divider.material_mask_hex, (past - first, width))
    if sha256(bytes.fromhex(divider.material_mask_hex)).hexdigest() != divider.material_mask_sha256:
        raise ValueError("native raster mask changed after the original material read")
    rows = np.arange(first, past)[:, None]
    if (np.any(material & ((rows < np.asarray(plan.starts)) | (rows >= np.asarray(plan.stops))))
            or not np.all(material[:, traces].any(axis=0)) or label(material)[1] != 1):
        raise ValueError("native raster divider changed its connected component or original read limits")
    barrier = material.copy()
    for join, terminal in zip(divider.joins, terminals, strict=True):
        _validate_raster_join(join, material, first, terminal, short_kernel=short_kernel, long_kernel=long_kernel)
        row = join.original_coordinate - first
        if join.side_increasing:
            barrier[row, int(join.transverse_bridge_px.minimum + .5):] = True
        else:
            barrier[row, :int(join.transverse_bridge_px.maximum) + 1] = True
    return first, barrier


class _RasterWorkReplay:
    def __init__(self, work):
        self.source_id = work.source_id
        self.steps = work.steps
        self.index = 0
        self.budget = NativeCompartmentBudget(
            work.source_id, work.lane_id, available_value_visits=work.available_value_visits,
            persistent_input_bytes=work.persistent_input_bytes, maximum_temporary_bytes=work.maximum_temporary_bytes)

    @property
    def next(self):
        return self.steps[self.index] if self.index < len(self.steps) else None

    @property
    def exhausted(self):
        return self.budget.exhausted

    @property
    def remaining_bytes(self):
        return self.budget.remaining_bytes

    @property
    def remaining_visits(self):
        return self.budget.remaining_visits

    def reserve(self, stage, visits, temporary, *, retain=0):
        step = self.next
        if (step is None or not self.budget.reserve(stage, visits, temporary, retain=retain)
                or step != self.budget.steps[-1]):
            raise ValueError(f"native raster {stage} changed its paid work or previous source allowance")
        self.index += 1
        return True


def _replay_prior_exterior_work(evidence, inputs, work):
    query = inputs.query
    field = SimpleNamespace(source_id=evidence.source_id)
    direct = tuple(band for band in inputs.raw_bands if band.measurement_basis == SeparatorBandMeasurementBasis.DIRECT_TRACE)
    prior_plans = _source_material_reference_plans(
        field, query, direct, inputs.sequence_edges, inputs.maximum_gap, evidence.source_shape)
    reserve_source_material_reference_work(work, prior_plans, len(query.trace_positions_px))


def _replay_terminal_work(evidence, inputs, work, content):
    depth, _ = _terminal_dimensions(evidence, inputs.query)
    sites = depth * evidence.source_shape[1]
    visits = 96 * sites + 128 * content.occupied_cell_count
    for _ in evidence.raster_measurement.terminals:
        work.reserve(NativeCompartmentStage.SOURCE_EXTERIOR, visits, visits + 8192, retain=8192)


def _replay_stock_work(band, reference, radius, evidence, inputs, work, stage):
    traces = inputs.query.trace_positions_px
    windows = _strict_interior_windows(evidence.source_shape, band, inputs.source_edges, inputs.points, radius)
    if independent_spatial_support_count(traces, tuple(trace for _, _, trace, _, _ in windows)) != SPATIAL_SUPPORT_REGION_COUNT:
        if reference is not None:
            raise ValueError("native raster borrowed an unmeasurable material core")
        return
    count = sum(last - first for _, _, _, first, last in windows)
    retained = 4096 + 1024 * count
    area = (2 * radius + 1) * count
    work.reserve(stage, 24 * area + 64 * count**2, retained + 64 * area, retain=retained)
    if reference is None:
        return
    if (reference.radius_px != radius or len(reference.cores) != len(windows)
            or any((core.left_id, core.right_id, core.trace, *core.coordinate_range) != window
                   or len(core.transverse_median_rgb) != window[-1] - window[-2]
                   or any(len(row) != 3 or any(type(code) is not int or not 0 <= code <= 65535
                                               for code in row) for row in core.transverse_median_rgb)
                   for core, window in zip(reference.cores, windows, strict=True))):
        raise ValueError("native raster stock contains a different original band or measured samples")
    colors = np.asarray([row for core in reference.cores for row in core.transverse_median_rgb], dtype=float)
    planes = paired_stock_color_planes(colors)
    if not planes or planes != reference.planes:
        raise ValueError("native raster changed the physical material reading")


def _replay_donor_work(evidence, inputs, work, donor_bands):
    raster = evidence.raster_measurement
    _, width = evidence.source_shape
    donors = tuple(sorted((band for band in _material_bands(donor_bands)
                           if band.material_support_region_count == SPATIAL_SUPPORT_REGION_COUNT),
                          key=lambda band: (-band.material_contrast_interval.minimum, str(band.observation_id))))
    attempts = raster.donor_attempts
    if (len({band.observation_id for band in inputs.raw_bands}) != len(inputs.raw_bands)
            or tuple(attempt.band for attempt in attempts) != donors[:len(attempts)]):
        raise ValueError("native raster used another raw donor or changed its measured donor order")
    reverse_reads = tuple(reversed(evidence.barrier_reads))
    rail = 2 * (raster.long_kernel + 1)
    join_bytes = 2 * 128 * (width // 2 + 2 * raster.long_kernel + 1)
    for attempt in attempts:
        _replay_stock_work(attempt.band, attempt.reference, 0, evidence, inputs, work,
                           NativeCompartmentStage.BARRIER_REFERENCE)
        reads = attempt.attempted_reads
        if (reads != reverse_reads[:len(reads)] or attempt.completed_reads > len(reads)
                or attempt.reference is not None
                and len(reads) - attempt.completed_reads != (attempt is not attempts[-1])):
            raise ValueError("native raster donor changed its previous completed and failed reads")
        for start, stop in reads:
            rows = stop - start
            sites = rows * width
            planes = len(attempt.reference.planes)
            visits = sites * (16 * planes + 256) + 128 * rail * raster.long_kernel * rows
            temporary = 24 * sites + 24 * rows * min(width, 32) * planes + 128 * width + 8192 + join_bytes
            work.reserve(NativeCompartmentStage.BARRIERS, visits, temporary, retain=2 * sites + join_bytes)


def _replay_scene_work(evidence, query, work, planes, content):
    occupied = content.occupied_cell_count
    work.reserve(NativeCompartmentStage.APERTURE_SCENES, 128 * occupied, 8192 + 256 * occupied)
    start, end = evidence.raster_measurement.terminals
    minimum = (start.aperture_inner_limit if isinstance(start, NativeLeadingRasterTerminal)
               else max(y for _, y, _ in start.exterior.exact_front_samples))
    maximum = min(y for _, y, _ in end.exterior.exact_front_samples)
    if end.inward_read is not None:
        maximum -= .5
    traces = query.trace_positions_px
    original = {}
    for item in content.observations:
        for box in item.source_cells:
            native = box if query.boundary_axis == BoundaryAxis.Y else Box(box.top, box.left, box.bottom, box.right)
            if minimum <= native.top < native.bottom <= maximum and traces[0] <= native.left < native.right <= traces[-1]:
                original[native, item.observation_id] = native.width * native.height
    witnesses = tuple((box, parent) for (box, _), parent in
                      zip(evidence.original_witnesses, evidence.original_scene_parents, strict=True))
    if (len(original) > occupied or len(set(witnesses)) != len(witnesses)
            or any((box, parent) not in original or region != spatial_support_region_index(
                    traces, (box.left + box.right - 1) / 2)
                   for (box, parent), (_, region) in zip(witnesses, evidence.original_witnesses, strict=True))):
        raise ValueError("native raster changed the originally measured aperture cells")
    cells, sites, largest = len(original), sum(original.values()), max(original.values(), default=0)
    work.reserve(NativeCompartmentStage.APERTURE_SCENES, 96 * sites + 64 * planes * cells,
                 8192 + 384 * cells + 128 * largest + 128 * planes, retain=4096 + 192 * cells)


def _planned_stage(operation, *args, **kwargs):
    paid = []

    def reserve(stage, visits, temporary, *, retain=0):
        paid.append((stage, visits, temporary, retain))
        return False

    operation(*args, **kwargs, work_budget=SimpleNamespace(reserve=reserve))
    return paid[0] if paid else None


def _available_stage(plan, work):
    if plan is None or work.next is None:
        return False
    stage, visits, temporary, retained = plan
    return (work.next.stage == stage and work.next.value_visit_bound == visits
            and work.next.live_byte_bound == work.budget.retained_bytes + temporary
            and work.next.new_retained_byte_bound == retained)


def _replay_width_face_work(evidence, inputs, work):
    raster = evidence.raster_measurement
    plans = _registered_width_face_plans(raster.leader_divider_groups, inputs.source_edges,
        inputs.cross_resolutions, inputs.broad_resolutions, work_budget=work)
    references, links = raster.face_references, raster.width_face_connections
    if not plans:
        if references or links or evidence.width_evidence is not None:
            raise ValueError("native raster width borrowed an unregistered material face")
        return
    scale = inputs.query.trace_axis_scale_px_per_mm.maximum
    radii = (SPEC.local_window_px(scale) - 1) // 2, (SPEC.broad_material_window_px(scale) - 1) // 2
    if len(references) != len(radii):
        raise ValueError("native raster width lost its original material scales")
    donor = raster.donor_attempts[-1]
    for radius, reference in zip(radii, references, strict=True):
        _replay_stock_work(donor.band, reference, radius, evidence, inputs, work, NativeCompartmentStage.FILM_REFERENCE)
    if any(reference is None for reference in references) or radii[0] >= radii[1]:
        if links or evidence.width_evidence is not None:
            raise ValueError("native raster width admitted an unmeasured material scale")
        return
    if len(links) != len(plans):
        raise ValueError("native raster width omitted a measured divider face")
    pixels = SimpleNamespace(shape=evidence.source_shape)
    traces = inputs.query.trace_positions_px
    for (index, increasing, direct, peer), link in zip(plans, links, strict=True):
        divider = raster.dividers[index]
        start, stop = divider.read_interval
        measured = SimpleNamespace(first=start, material=range(stop - start))
        core_work = _planned_stage(extend_measured_material_at_traces, pixels, measured, (direct, peer),
            donor.reference.planes, traces, radius=radii[0])
        if core_work is not None:
            stage, visits, temporary, retained = core_work
            work.reserve(stage, visits, temporary, retain=retained)
        face_work = _planned_stage(observe_native_material_face_connection, pixels, None, divider.material_id,
            direct, peer, inputs.points, references, inputs.query, increasing_side_dark=increasing)
        paid_face = core_work is not None and _available_stage(face_work, work)
        if paid_face:
            stage, visits, temporary, retained = face_work
            work.reserve(stage, visits, temporary, retain=retained)
        if link is not None and (not paid_face or link.original_edge_id != direct.observation_id
                or link.material_edge_id != peer.observation_id or direct.polarity != peer.polarity
                or direct.polarity != (-1 if increasing else 1)
                or _face_region(link, inputs.source_edges, evidence.positions_by_transition, traces)
                != link.shared_native_region):
            raise ValueError("native raster width changed its paid original material face")
    expected = _raster_width_evidence(evidence.source_id, evidence.lane_id, raster.terminals,
        evidence.ordered_material_ids, links, inputs.source_edges, inputs.physical_width)
    if evidence.width_evidence != expected:
        raise ValueError("native raster width changed its independently measured original photo pairs")


def _replay_face_work(evidence, inputs, plans, work):
    raster = evidence.raster_measurement
    if raster.leader_divider_groups:
        if any(divider.face_connections for divider in raster.dividers):
            raise ValueError("native raster leader borrowed the bare-terminal material face proof")
        _replay_width_face_work(evidence, inputs, work)
        return
    references = raster.face_references
    candidates = tuple((divider, plan) for divider, plan in zip(raster.dividers, plans, strict=True)
                       if plan.band is not None and plan.band.material_support_region_count == SPATIAL_SUPPORT_REGION_COUNT
                       and any(edge.measurement_basis == BoundaryEdgeMeasurementBasis.CROSS_HEIGHT_AGGREGATE
                               for edge in plan.edges))
    if not candidates:
        if references or any(divider.face_connections for divider in raster.dividers):
            raise ValueError("native raster surface association borrowed an unrelated material band")
        return
    scale = inputs.query.trace_axis_scale_px_per_mm.maximum
    radii = (SPEC.local_window_px(scale) - 1) // 2, (math.ceil(SPEC.broad_material_window_mm * scale) - 1) // 2
    if len(references) != len(radii):
        raise ValueError("native raster lost both independent scales of its measured material")
    donor = raster.donor_attempts[-1]
    for radius, reference in zip(radii, references, strict=True):
        _replay_stock_work(donor.band, reference, radius, evidence, inputs, work, NativeCompartmentStage.FILM_REFERENCE)
    if any(ref is None for ref in references) or radii[0] >= radii[1]:
        if any(divider.face_connections for divider in raster.dividers):
            raise ValueError("native raster accepted a face without independently measured material scales")
        return

    peers_by_edge = {}
    for resolution in inputs.broad_resolutions:
        parent = resolution.final_edge_observation_id
        peer = inputs.source_edges.get(resolution.support_observation_id)
        if (parent is not None and peer is not None
                and resolution.compatible_existing_edge_ids == (parent,)
                and peer.measurement_basis == BoundaryEdgeMeasurementBasis.BROAD_MATERIAL_TRACE
                and peer.physical_line_region is not None and peer.full_direction_interval_degrees is not None):
            peers_by_edge.setdefault(parent, []).append(peer)
    pixels = SimpleNamespace(shape=evidence.source_shape)
    traces = inputs.query.trace_positions_px
    recorded = {divider.material_id for divider, _ in candidates}
    if any(divider.face_connections and divider.material_id not in recorded for divider in raster.dividers):
        raise ValueError("native raster changed its association to the originally registered band")
    for divider, plan in candidates:
        links = divider.face_connections
        options = tuple(tuple(sorted(peers_by_edge.get(edge.observation_id, ()),
                                     key=lambda peer: (-len(peer.trace_coordinates_px), str(peer.observation_id))))
                        for edge in plan.edges)
        if any(not peers for peers in options):
            if links:
                raise ValueError("native raster face lost its independent registered original family")
            continue
        raw = SimpleNamespace(first=plan.first, material=range(plan.past-plan.first))
        paid = _planned_stage(extend_measured_material_at_traces, pixels, raw,
            (*plan.edges, *(peer for peers in options for peer in peers)), donor.reference.planes, traces, radius=radii[0])
        if paid is None:
            if links:
                raise ValueError("native raster face lost its paid original material component")
            continue
        stage, visits, temporary, retained = paid
        work.reserve(stage, visits, temporary, retain=retained)
        if links and divider.registered_band_id != plan.band.observation_id:
            raise ValueError("native raster face borrowed another original registered separator")
        for index, (edge, peers) in enumerate(zip(plan.edges, options, strict=True)):
            link = links[index] if links else None
            chosen = False
            for peer in peers:
                paid = _planned_stage(observe_native_material_face_connection, pixels, None, divider.material_id,
                    edge, peer, inputs.points, references, inputs.query, increasing_side_dark=index == 0)
                if paid is not None and (links or _available_stage(paid, work)):
                    stage, visits, temporary, retained = paid
                    work.reserve(stage, visits, temporary, retain=retained)
                if link is not None and link.material_edge_id == peer.observation_id:
                    if (paid is None or edge.polarity != peer.polarity or edge.polarity != (-1 if index == 0 else 1)
                            or _face_region(link, inputs.source_edges, evidence.positions_by_transition, traces)
                            != link.shared_native_region):
                        raise ValueError("native raster face changed its full original peak families or shared position")
                    chosen = True
                    break
            if link is not None and not chosen:
                raise ValueError("native raster face replaced its registered physical family")


def _replay_divider_plans(evidence, inputs, work, content, leader):
    raster = evidence.raster_measurement
    pixels = SimpleNamespace(shape=evidence.source_shape)
    query = inputs.query
    if leader is None:
        _validate_raster_terminals(evidence, query, inputs.sequence_edges, inputs.points, content)
        _replay_terminal_work(evidence, inputs, work, content)
        return _divider_plans(pixels, query, raster.terminals, inputs.sequence_edges, inputs.bands,
                              inputs.raw_bands, inputs.source_edges, inputs.cross_resolutions,
                              direction=evidence.direction, maximum_material_gap=inputs.maximum_gap, work_budget=work)

    depth, rail = _terminal_dimensions(evidence, query)
    replay_mixed_terminal_start(evidence, inputs, content, work, depth=depth, rail=rail)
    start = inputs.source_edges[leader.right_edge_observation_id]
    minimum = max(inputs.points[identity].physical_position_interval_px.maximum for identity in start.transition_ids)
    maximum = min(row - .5 for _, row, _ in raster.terminals[1].exterior.exact_front_samples)
    plans, attempts, groups = _leader_raster_groups(
        pixels, inputs.raw_bands, inputs.bands, inputs.source_edges, (minimum, maximum),
        maximum_material_gap=inputs.maximum_gap, work_budget=work,
    )
    if groups != raster.leader_divider_groups:
        raise ValueError("native leader changed its complete original divider aliases and their guarded reads")
    return plans, attempts


def _validate_raster_summary(evidence, lane, traces, *, content=None, read_proof=None):
    if read_proof is None:
        from .report_validation import _read_common_proof

        read_proof = _read_common_proof
    raster = evidence.raster_measurement
    if (lane["native_compartment_work"] is None or lane.get("native_raster_raw_bands") is None
            or lane.get("native_raster_content") is None
            or evidence.certified_material_edge_ids or (evidence.width_evidence is not None and not raster.leader_divider_groups)
            or evidence.terminal_content is not None or evidence.face_connections
            or any(any(sides) for sides in evidence.native_side_bridges)):
        raise ValueError("native raster aperture borrowed the older material proof or lost its original work")
    inputs = _registered_raster_inputs(evidence, lane, read_proof)
    raw_content = lane["native_raster_content"]
    if not isinstance(raw_content, list) or any(not isinstance(item, dict) for item in raw_content):
        raise ValueError("native raster lost its registered source content observation sets")
    matching = [item for item in raw_content if item.get("lane_id") == evidence.lane_id]
    if len(matching) != 1:
        raise ValueError("native raster lost its uniquely registered lane's content observations")
    registered_content = read_proof(matching[0], ContentOccupancyObservationSet)
    if content is not None and registered_content != content:
        raise ValueError("native raster changed the lane's complete original content observations")
    content = registered_content
    query = inputs.query
    _validate_raster_query(evidence, query, traces)
    actual_work = read_proof(lane["native_compartment_work"], NativeCompartmentWork)
    work = _RasterWorkReplay(actual_work)
    leader = None
    mixed = isinstance(raster.terminals[0], NativeLeadingRasterTerminal)
    if mixed:
        leader = registered_leading_band(query, inputs.raw_bands, inputs.source_edges, inputs.points,
                                         inputs.polarity_source, maximum_material_gap=inputs.maximum_gap)
        if leader is None or evidence.direction != 1 or raster.terminals[1].inward_read is None:
            raise ValueError("native raster lost its independent leader or opposite inward terminal")
    elif any(terminal.inward_read is not None for terminal in raster.terminals):
        raise ValueError("bare native raster borrowed a mixed terminal read")
    _replay_prior_exterior_work(evidence, inputs, work)
    plans, plan_attempts = _replay_divider_plans(evidence, inputs, work, content, leader)
    if (plan_attempts != raster.plan_attempts or len(plans) != len(raster.dividers)
            or tuple((plan.first, plan.past) for plan in plans) != evidence.barrier_reads):
        raise ValueError("native raster changed its complete registered divider plan")
    with source_identity_scope():
        material_ids = tuple(ObservationId(run_local_id("native-raster-divider", evidence.source_id, query.query_id,
            plan.first, plan.past, *(edge.observation_id for edge in plan.edges))) for plan in plans)
        scene_id = ObservationId(run_local_id("native-raster-aperture-scene", evidence.source_id, query.query_id, *material_ids))
    if (material_ids != evidence.ordered_material_ids or scene_id != evidence.aperture_scene_id
            or tuple(item.material_id for item in raster.dividers) != material_ids
            or any(divider.observation_ids != tuple(edge.observation_id for edge in plan.edges)
                   or divider.read_interval != (plan.first, plan.past)
                   for divider, plan in zip(raster.dividers, plans, strict=True))):
        raise ValueError("native raster changed its registered divider or scene identity")
    donor_bands = tuple(plan.band for plan in plans) if mixed else inputs.raw_bands
    _replay_donor_work(evidence, inputs, work, donor_bands)
    if mixed:
        depth, rail = _terminal_dimensions(evidence, query)
        replay_leading_connection(evidence, inputs, leader, content, work, depth=depth, rail=rail)
    barriers = tuple(_replay_raster_mask(divider, plan, traces, raster.terminals, short_kernel=raster.short_kernel,
                                        long_kernel=raster.long_kernel)
                     for divider, plan in zip(raster.dividers, plans, strict=True))
    planes = len(raster.donor_attempts[-1].reference.planes)
    _replay_scene_work(evidence, query, work, planes, content)
    compartments = observe_material_compartments(evidence.source_shape, barriers, traces, evidence.original_witnesses,
        trace_guard_px=1, expected_photo_count=len(evidence.compartments), work_budget=work)
    if compartments != evidence.compartments:
        raise ValueError("native raster changed the complete source aperture and ordinal result")
    _replay_face_work(evidence, inputs, plans, work)
    identities = {identity for edge in inputs.sequence_edges for identity in edge.transition_ids if identity in inputs.points}
    identities.update(identity for divider in raster.dividers for link in divider.face_connections
                      for sample in link.samples for identity in sample.source_transition_ids)
    identities.update(identity for link in raster.width_face_connections if link is not None
                      for sample in link.samples for identity in sample.source_transition_ids)
    if not identities <= inputs.points.keys() or evidence.positions_by_transition != {
            identity: (inputs.points[identity].trace_coordinate_px, inputs.points[identity].physical_position_interval_px)
            for identity in identities}:
        raise ValueError("native raster changed its complete registered original peak coordinates")
    sites = sum(barrier.size for _, barrier in barriers)
    facts = 256 * (len(evidence.original_witnesses) + len(identities)) + 1024 * len(plans)
    bound = 8192 + facts + 2 * sites
    work.reserve(NativeCompartmentStage.SOURCE_MEMBERSHIP, facts + 4 * sites, bound, retain=bound)
    if work.next is not None or work.budget.work(work.budget.retained_bytes) != actual_work:
        raise ValueError("native raster changed its complete original work and retained storage")
    return inputs


def _face_region(link, edges, positions, traces, *, verify_optical=None):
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
        minimum = max(positions[identity][1].minimum for identity in ids)
        maximum = min(positions[identity][1].maximum for identity in ids)
        low, high = math.ceil(minimum), math.floor(maximum)
        if (region is None or sample.source_transition_ids != ids or low > high
                or not _contains(FiniteInterval(low - 0.5, high + 0.5), sample.observed_center_px)
                or sample.minimum_signed_material_contrast_codes < NATIVE_CODE):
            return None
        if (sample.optical_read is not None and (verify_optical is None
                or not verify_optical(sample, FiniteInterval(minimum, maximum), region))):
            return None
        slopes = [vertex[1] for vertex in region.vertices]
        ray = physical_line_region_in_slopes(((float(sample.trace), sample.observed_center_px),),
            FiniteInterval(min(slopes), max(slopes)), region.reference_trace_px)
        region = None if ray is None else intersect_physical_line_regions(region, ray)
    return region


def _validate_raster_inputs(evidence, queries, content, observations, production_lane, read_proof):
    if production_lane is None:
        raise ValueError("native raster lost its coupled ordinary and original development reports")
    traces = tuple(trace for trace, _ in evidence.compartments[0].original_trace_bounds)
    registered = _validate_raster_summary(evidence, production_lane, traces, content=content, read_proof=read_proof)
    ids = {measurement.query.query_id for measurement in registered.measurements}
    original_queries = tuple(item for item in queries if item.query.query_id in ids)
    if (len(original_queries) != len(ids) or {item.query.query_id: item for item in original_queries}
            != {item.query.query_id: item for item in registered.measurements}):
        raise ValueError("native raster changed its complete queries or source peak IDs in the original measurements")
    for key, model, original in (
            ("raw_material_bands", SeparatorBandObservation, registered.raw_bands),
            ("cross_height_edges", BoundaryEdgeObservation, registered.cross_edges),
            ("broad_material_edges", BoundaryEdgeObservation, registered.broad_edges),
            ("cross_height_edge_resolutions", AggregateEdgeResolution, registered.cross_resolutions),
            ("broad_material_edge_resolutions", AggregateEdgeResolution, registered.broad_resolutions)):
        if tuple(read_proof(value, model) for value in observations[key]) != original:
            raise ValueError(f"native raster changed its original development registration in {key}")


def validate_native_compartment_inputs(evidence, inputs, queries, base, measurement, observations, *,
                                       read_proof, production_lane=None):
    """Replay the source bindings around the independently measured native raster facts."""
    if evidence.source_id != measurement["field"]["source_id"]:
        raise ValueError("native aperture replay borrowed another original TIFF")
    raw_content = [body for body in measurement["content_occupancy"] if body["lane_id"] == evidence.lane_id]
    if len(raw_content) != 1:
        raise ValueError("native aperture replay lost its original content observation set")
    content = read_proof(raw_content[0], ContentOccupancyObservationSet)
    if evidence.raster_measurement is not None:
        _validate_raster_inputs(evidence, queries, content, observations, production_lane, read_proof)
        return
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
    if len(plans) != 1:
        raise ValueError("native terminal exterior changed its registered TIFF read plan")
    _validate_source_exterior_samples(native, plans[0][1], query, transitions)


def _validate_source_exterior_samples(native, transition_ids, query, transitions):
    first, last = native.normal_read_interval
    if (tuple(trace for trace, _, _ in native.exact_front_samples) != query.trace_positions_px
            or {identity for _, _, identity in native.exact_front_samples} != set(transition_ids)
            or any(high - low > NATIVE_CODE for low, high in zip(native.rgb_minimum, native.rgb_maximum, strict=True))):
        raise ValueError("native terminal exterior changed its complete registered TIFF fronts")
    for trace, position, identity in native.exact_front_samples:
        point = transitions.get(str(identity))
        if (point is None or point.trace_coordinate_px != trace
                or not first < position < last - 1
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
