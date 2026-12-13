"""Replay complete variable-exterior compartments from original report measurements."""

import numpy as np

from x5crop.detection.evidence.content_occupancy_model import ContentOccupancyObservationSet
from x5crop.detection.photo_geometry.model import (
    BoundaryAxis, NATIVE_CODE, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC, spatial_support_region_index,
)
from x5crop.detection.photo_geometry.native_aperture_raster import (
    _scene_candidate_cells, reserve_scene_color_reads, reserve_scene_inventory,
)
from x5crop.detection.photo_geometry.native_compartment_work import NativeCompartmentBudget, NativeCompartmentStage
from x5crop.detection.photo_geometry.native_contact_separator import (
    reserve_spectral_contact_core, spectral_contact_core_preflight,
)
from x5crop.detection.photo_geometry.native_leading_role_front import NativeLeadingRoleStage
from x5crop.detection.photo_geometry.native_material_compartments import observe_material_partition
from x5crop.detection.photo_geometry.native_optical_compartments import (
    measured_compartment_normal_intervals, optical_compartment_intervals, optical_compartment_kernels,
    optical_compartment_rail_connections, optical_compartment_rail_plan, optical_stock_core_plans,
    optical_stock_wall, optical_terminal_limits, reserve_optical_compartment_plan,
    reserve_optical_compartment_prefixes, reserve_optical_compartment_rails, reserve_optical_compartment_terminals,
)
from x5crop.detection.photo_geometry.native_optical_exterior import (
    OpticalExteriorObservation, replay_optical_prefix_lengths, replay_optical_signed_cuts,
)
from x5crop.detection.photo_geometry.native_photo_material_membership import _pack
from x5crop.detection.photo_geometry.native_optical_stock_origin import anchored_stock_origin_wall, replay_optical_stock_origin
from x5crop.detection.photo_geometry.native_optical_terminal_collar import replay_optical_terminal_collar
from x5crop.detection.photo_geometry.native_stock_partition import reserve_stock_interval_registration, stock_candidate_runs
from x5crop.detection.photo_geometry.observation_types import SeparatorBandObservation
from x5crop.detection.photo_geometry.sequence_polarity_model import SequencePolarityProof

from .native_contact_separator_validation import _replay_core_color


def _replay_walls(proof, query, shape, reference, count, work, *, paired_terminals=False):
    if not reserve_stock_interval_registration(shape, query, reference, work):
        raise ValueError("optical stock lost its original stripe reservation")
    kernels = optical_compartment_kernels(query)
    narrow = 2 * SPEC.transition_gap_px(query.boundary_axis_scale_px_per_mm.maximum)
    candidates = stock_candidate_runs(query, shape, reference, proof.stock_medians_hex, minimum_length=narrow)
    if not count - 1 <= len(candidates) <= 2 * count or len(proof.stock_reads) != len(candidates):
        raise ValueError("optical stock lost a registered dark band")
    walls = []
    planes = np.asarray(reference.planes)
    origin = None if paired_terminals else proof.stock_origin
    donor_wall_closed = origin is None
    for span, reads in zip(candidates, proof.stock_reads, strict=True):
        plans = optical_stock_core_plans(query, shape, span, kernels)
        if not 1 <= len(reads) <= len(plans):
            raise ValueError("optical stock lost its extent of core reads")
        wall = None
        for plan, read in zip(plans, reads):
            if wall is not None or not spectral_contact_core_preflight(plan, planes, work):
                raise ValueError("optical stock did not follow its original bounded core search")
            held = reserve_spectral_contact_core(plan, work)
            rgb, classified = _replay_core_color(read, plan, planes, work, held)
            wall = optical_stock_wall(plan, rgb.astype(np.uint16, copy=False), classified, work)
        if wall is not None:
            walls.append(wall)
            if not donor_wall_closed:
                donor_wall_closed = anchored_stock_origin_wall(origin, span, plan.core_interval)
        elif len(reads) != len(plans):
            raise ValueError("optical stock skipped an original bounded core")
    complete = (count - 1 <= len(walls) <= count + 1 if paired_terminals else
                len(walls) == count - 1 + (proof.terminal_collar is not None
                    or proof.topology is not None and proof.topology.front is not None))
    if work.exhausted or not donor_wall_closed or not complete:
        raise ValueError("optical stock lost its complete source walls")
    return walls, kernels


def _replay_scenes(proof, occupancy, query, limits, planes, work):
    cells = _scene_candidate_cells(occupancy, (), query, source_limits=limits)
    if (not reserve_scene_inventory(work, occupancy.occupied_cell_count)
            or not reserve_scene_color_reads(work, cells, len(planes), record_colors=True)
            or len(cells) != len(proof.original_scene_colors)):
        raise ValueError("optical stock did not retain the complete scene inventory")
    return replay_measured_scene_cells(cells, proof.original_scene_colors, query, planes)


def replay_measured_scene_cells(cells, colors, query, planes):
    normals = planes[:, :3]
    offsets = planes[:, 3] - NATIVE_CODE * np.abs(normals).sum(axis=1)
    witnesses = []
    for (parent, box), (original, identity, rgb) in zip(cells, colors, strict=True):
        if (original != box or identity != parent or len(rgb) != 3
                or any(not 0 <= value <= 65535 or 2 * value != int(2 * value) for value in rgb)):
            raise ValueError("optical stock changed an original scene cell read")
        if np.max(np.asarray(rgb) @ normals.T + offsets) > 0:
            region = spatial_support_region_index(query.trace_positions_px, (box.left + box.right - 1) / 2)
            witnesses.append((box, region, identity))
    return tuple(witnesses)


def validate_optical_compartment_attempt(attempt, lane, extent, *, source_id, read_proof, topology_roles=None):
    receipt, proof = attempt.work, attempt.protection
    signed = any(step.stage == NativeCompartmentStage.STOCK_OPTICAL_ORIGIN_PLAN for step in receipt.steps)
    polarity = read_proof(lane['sequence_polarity_views'], SequencePolarityProof)
    if (polarity.source is None or polarity.source.normalization_baseline is None
            or receipt.source_id != source_id or receipt.lane_id != lane['lane_id']
            or receipt.source_peak_bytes > lane['peak_temporary_bytes']):
        raise ValueError("optical stock lost its original source or paid measurements")
    donor_id = None
    reference = None
    if not signed and lane['cross_status'] == 'resolved':
        donor = read_proof(lane['native_leading_role_stage'], NativeLeadingRoleStage)
        read = donor.interior_separator_read
        if (read is None or read.reference is None or read.witness is None
                or donor.source_extent != extent or donor.lane_id != lane['lane_id']
                or receipt.source_id != donor.source_id or receipt.lane_id != donor.lane_id):
            raise ValueError("optical stock lost its independent original donor")
        donor_id, reference = donor.donor_band_id, read.reference
    if proof is None:
        return
    topology = proof.topology
    if (topology is None) != (topology_roles is None) or topology is not None and not signed:
        raise ValueError("optical stock lost its signed topology owner")
    query = polarity.source.normalization_baseline.query
    axis = query.boundary_axis
    shape = (extent.width, extent.height) if axis == BoundaryAxis.X else (extent.height, extent.width)
    count = lane['template_spec']['count']
    work = NativeCompartmentBudget(receipt.source_id, receipt.lane_id, available_value_visits=receipt.available_value_visits,
        persistent_input_bytes=receipt.persistent_input_bytes, maximum_temporary_bytes=receipt.maximum_temporary_bytes)
    if not reserve_optical_compartment_plan(query, count, work):
        raise ValueError("optical stock changed its original plan allowance")
    if signed:
        reference = proof.stock_origin
        bands = tuple(read_proof(row, SeparatorBandObservation) for row in lane['separator_bands'])
        if topology is not None:
            from x5crop.detection.photo_geometry.native_optical_stock_origin import replay_signed_stock_origins

            batch = replay_signed_stock_origins(topology.origins, shape, query, polarity, bands, work)
            if batch.origin is None or batch.origin != reference:
                raise ValueError("optical stock lost its unique signed donor")
        elif reference is None or not replay_optical_stock_origin(reference, shape, query, polarity, bands, work):
            raise ValueError("optical stock changed its independently signed donor")
        donor_id = reference.plan.band_id
    if (reference is None or (proof.stock_origin is not None) != signed
            or (proof.source_id, proof.lane_id, proof.query_id, proof.donor_band_id) != (
                source_id, lane['lane_id'], query.query_id, donor_id)):
        raise ValueError("optical stock changed its original source, query or donor")
    content = (lane['native_raster_content'] if topology is not None else
               lane.get('native_leading_role_content', lane.get('native_optical_content', ())))
    occupancy, = tuple(read_proof(row, ContentOccupancyObservationSet) for row in content
                       if row['lane_id'] == proof.lane_id)
    walls, kernels = _replay_walls(proof, query, shape, reference, count, work)
    plan = optical_compartment_rail_plan(shape, axis, source_id, lane['lane_id'], donor_id, walls, kernels)
    if not reserve_optical_compartment_rails(plan, work):
        raise ValueError("optical rails exceeded their original source allowance")
    masks = tuple(replay_optical_signed_cuts(groups, plan, rows)
                  for groups, rows in zip(proof.optical_median_blocks, plan.row_counts, strict=True))
    connected = optical_compartment_rail_connections(plan, walls, masks)
    if connected is None or not reserve_optical_compartment_terminals(plan, connected[0], work):
        raise ValueError("optical rails lost their two connected original TIFF ends")
    contacts, cuts = connected
    terminals = optical_terminal_limits(plan, contacts, proof.terminal_column_rgb_hex)
    if terminals is None:
        raise ValueError("optical rails lost their measured open source ends")
    limits, exterior_rgb = terminals
    scenes = _replay_scenes(proof, occupancy, query, limits, np.asarray(reference.planes), work)
    collar = proof.terminal_collar
    if topology is not None and topology.front is not None:
        from x5crop.detection.photo_geometry.native_signed_stock_front import measure_signed_stock_front

        front = measure_signed_stock_front(None, plan, walls, limits, scenes, query, polarity,
            np.asarray(reference.planes), work, replay=topology.front)
        if front is None:
            raise ValueError("optical stock lost its terminal connection to the measured wall")
        walls = walls[:-1] if front.increasing_side else walls[1:]
    if collar is not None:
        if not replay_optical_terminal_collar(collar, plan, walls, masks, contacts, limits, scenes, query,
                                             polarity, work):
            raise ValueError("optical terminal changed its original opaque strip and common rail contacts")
        walls = walls[:-1] if collar.increasing_side else walls[1:]
    partition = observe_material_partition(shape, tuple((wall.first, wall.material) for wall in walls),
        query.trace_positions_px, tuple((box, region) for box, region, _ in scenes),
        trace_guard_px=1, expected_photo_count=count, work_budget=work)
    if (partition is None or partition != proof.partition
            or any(len(item.intersected_ordinals) > 1 for item in partition.unassigned)):
        raise ValueError("optical stock changed the original connected photo compartments")
    plan, spans = optical_compartment_intervals(plan, partition, limits)
    if not reserve_optical_compartment_prefixes(plan, work):
        raise ValueError("optical rails exceeded their original per-column pixel allowance")
    prefixes = tuple(replay_optical_prefix_lengths(blocks, side, plan)
                     for blocks, side in zip(proof.exterior_prefix_masks, plan.rails, strict=True))
    exterior = OpticalExteriorObservation(plan, tuple(_pack(mask) for mask in masks),
        tuple(cut.tobytes().hex() for cut in cuts), tuple(prefix.tobytes().hex() for prefix in prefixes), exterior_rgb)
    if topology is not None:
        from x5crop.detection.photo_geometry.native_optical_topology import measure_optical_topology

        rebuilt = measure_optical_topology(None, batch, topology.front, walls, exterior, spans, scenes, cuts,
            polarity, bands, topology_roles.fit, topology_roles.direct_role_authority, work, replay=topology)
        if rebuilt is None:
            raise ValueError("optical stock lost its measured role and connected scene proof")
        intervals = tuple(zip(spans, rebuilt.columns.normal_intervals, strict=True))
    else:
        intervals = measured_compartment_normal_intervals(exterior, spans)
    if (exterior != proof.exterior or intervals != proof.photo_intervals
            or work.work(work.retained_bytes) != receipt):
        raise ValueError("optical stock changed its measured protection or paid source work")


def read_optical_topology(lane, read_proof):
    from x5crop.detection.photo_geometry.native_optical_compartments import NativeOpticalCompartmentProtection

    raw = lane.get("optical_stock_topology")
    return None if raw is None else read_proof(raw, NativeOpticalCompartmentProtection)


def validate_optical_topology_source_pixels(source, lane, *, read_proof):
    """Repeat the complete original observation including unsuccessful donor searches."""
    from types import SimpleNamespace
    from x5crop.io.tiff import read_tiff
    from x5crop.detection.photo_geometry.native_compartment_work import NativeCompartmentWork
    from x5crop.detection.photo_geometry.native_optical_compartments import (
        OpticalCompartmentAttempt, measure_optical_compartments,
    )
    from x5crop.detection.photo_geometry.template_adjacency_topology import PhaseCandidateAdjacencyAssessment

    proof = read_optical_topology(lane, read_proof)
    work = read_proof(lane["optical_topology_work"], NativeCompartmentWork)
    roles = read_proof(lane["retained_adjacency_assessments"][0], PhaseCandidateAdjacencyAssessment)
    phase = SimpleNamespace(best=roles.fit, direct_role_binding_authority=roles.direct_role_authority)
    polarity = read_proof(lane["sequence_polarity_views"], SequencePolarityProof)
    bands = tuple(read_proof(row, SeparatorBandObservation) for row in lane["separator_bands"])
    occupancy, = tuple(read_proof(row, ContentOccupancyObservationSet) for row in lane["native_raster_content"]
                       if row["lane_id"] == work.lane_id)
    rgb, _, _ = read_tiff(source)
    budget = NativeCompartmentBudget(work.source_id, work.lane_id, available_value_visits=work.available_value_visits,
        persistent_input_bytes=work.persistent_input_bytes, maximum_temporary_bytes=work.maximum_temporary_bytes)
    measured = measure_optical_compartments(SimpleNamespace(source_id=work.source_id, source_rgb=rgb),
        polarity.source.normalization_baseline.query, occupancy, None, None, phase.best.template.count, budget,
        polarity=polarity, bands=bands, topology_phase=phase)
    if measured != OpticalCompartmentAttempt(work, proof):
        raise ValueError("signed stock topology or its paid measurement differs from the original TIFF")
