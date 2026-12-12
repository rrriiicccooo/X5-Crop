"""Replay complete variable-exterior compartments from original report measurements."""

import numpy as np

from x5crop.detection.evidence.content_occupancy_model import ContentOccupancyObservationSet
from x5crop.detection.photo_geometry.model import (
    BoundaryAxis, NATIVE_CODE, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC, spatial_support_region_index,
)
from x5crop.detection.photo_geometry.native_aperture_raster import (
    _scene_candidate_cells, reserve_scene_color_reads, reserve_scene_inventory,
)
from x5crop.detection.photo_geometry.native_compartment_work import NativeCompartmentBudget
from x5crop.detection.photo_geometry.native_contact_separator import (
    reserve_spectral_contact_core, spectral_contact_core_preflight,
)
from x5crop.detection.photo_geometry.native_leading_role_front import NativeLeadingRoleStage
from x5crop.detection.photo_geometry.native_material_compartments import observe_material_partition
from x5crop.detection.photo_geometry.native_optical_compartments import (
    measured_compartment_normal_intervals, optical_compartment_intervals, optical_compartment_kernels,
    optical_compartment_rail_connections, optical_compartment_rail_plan, optical_stock_core_plan,
    optical_stock_wall, optical_terminal_limits, reserve_optical_compartment_plan,
    reserve_optical_compartment_prefixes, reserve_optical_compartment_rails, reserve_optical_compartment_terminals,
)
from x5crop.detection.photo_geometry.native_optical_exterior import (
    OpticalExteriorObservation, replay_optical_prefix_lengths, replay_optical_signed_cuts,
)
from x5crop.detection.photo_geometry.native_photo_material_membership import _pack
from x5crop.detection.photo_geometry.native_stock_partition import reserve_stock_interval_registration, stock_candidate_runs
from x5crop.detection.photo_geometry.sequence_polarity_model import SequencePolarityProof

from .native_contact_separator_validation import _replay_core_color


def _replay_walls(proof, query, shape, reference, count, work):
    if not reserve_optical_compartment_plan(query, count, work) or not reserve_stock_interval_registration(
            shape, query, reference, work):
        raise ValueError("optical stock lost its original stripe reservation")
    kernels = optical_compartment_kernels(query)
    narrow = 2 * SPEC.transition_gap_px(query.boundary_axis_scale_px_per_mm.maximum)
    candidates = stock_candidate_runs(query, shape, reference, proof.stock_medians_hex, minimum_length=narrow)
    if not count - 1 <= len(candidates) <= 2 * count or len(proof.stock_reads) != len(candidates):
        raise ValueError("optical stock lost a registered dark band")
    walls = []
    planes = np.asarray(reference.planes)
    for span, read in zip(candidates, proof.stock_reads, strict=True):
        plan = optical_stock_core_plan(query, shape, span, kernels)
        if not spectral_contact_core_preflight(plan, planes, work):
            raise ValueError("optical stock exceeded its original core allowance")
        held = reserve_spectral_contact_core(plan, work)
        rgb, classified = _replay_core_color(read, plan, planes, work, held)
        wall = optical_stock_wall(plan, rgb.astype(np.uint16, copy=False), classified, work)
        if wall is not None:
            walls.append(wall)
    if work.exhausted or len(walls) != count - 1:
        raise ValueError("optical stock lost its complete source walls")
    return walls, kernels


def _replay_scenes(proof, occupancy, query, limits, shape, planes, walls, work):
    cells = _scene_candidate_cells(occupancy, (), query, source_limits=limits)
    if (not reserve_scene_inventory(work, occupancy.occupied_cell_count)
            or not reserve_scene_color_reads(work, cells, len(planes), record_colors=True)
            or len(cells) != len(proof.original_scene_colors)):
        raise ValueError("optical stock did not retain the complete scene inventory")
    normals = planes[:, :3]
    offsets = planes[:, 3] - NATIVE_CODE * np.abs(normals).sum(axis=1)
    witnesses = []
    for (parent, box), (original, identity, rgb) in zip(cells, proof.original_scene_colors, strict=True):
        if (original != box or identity != parent or len(rgb) != 3
                or any(not 0 <= value <= 65535 or 2 * value != int(2 * value) for value in rgb)):
            raise ValueError("optical stock changed an original scene cell read")
        if np.max(np.asarray(rgb) @ normals.T + offsets) > 0:
            region = spatial_support_region_index(query.trace_positions_px, (box.left + box.right - 1) / 2)
            witnesses.append((box, region))
    result = observe_material_partition(shape, tuple((wall.first, wall.material) for wall in walls),
        query.trace_positions_px, tuple(witnesses), trace_guard_px=1, expected_photo_count=len(walls)+1, work_budget=work)
    if result is None or result != proof.partition:
        raise ValueError("optical stock changed the original connected photo compartments")
    return result


def validate_optical_compartment_attempt(attempt, lane, extent, *, read_proof):
    receipt, proof = attempt.work, attempt.protection
    donor = read_proof(lane['native_leading_role_stage'], NativeLeadingRoleStage)
    read = donor.interior_separator_read
    polarity = read_proof(lane['sequence_polarity_views'], SequencePolarityProof)
    if (read is None or read.reference is None or read.witness is None or polarity.source is None
            or polarity.source.normalization_baseline is None
            or donor.source_extent != extent or donor.lane_id != lane['lane_id']
            or receipt.source_id != donor.source_id or receipt.lane_id != donor.lane_id
            or receipt.source_peak_bytes > lane['peak_temporary_bytes']):
        raise ValueError("optical stock lost its independent original donor or source")
    if proof is None:
        return
    query = polarity.source.normalization_baseline.query
    if (proof.source_id, proof.lane_id, proof.query_id, proof.donor_band_id) != (
            donor.source_id, donor.lane_id, query.query_id, donor.donor_band_id):
        raise ValueError("optical stock changed its original source, query or donor")
    occupancy, = tuple(read_proof(row, ContentOccupancyObservationSet) for row in lane['native_leading_role_content']
                       if row['lane_id'] == proof.lane_id)
    axis = query.boundary_axis
    shape = (extent.width, extent.height) if axis == BoundaryAxis.X else (extent.height, extent.width)
    count = lane['template_spec']['count']
    work = NativeCompartmentBudget(receipt.source_id, receipt.lane_id, available_value_visits=receipt.available_value_visits,
        persistent_input_bytes=receipt.persistent_input_bytes, maximum_temporary_bytes=receipt.maximum_temporary_bytes)
    walls, kernels = _replay_walls(proof, query, shape, read.reference, count, work)
    plan = optical_compartment_rail_plan(shape, axis, donor.source_id, donor.lane_id, donor.donor_band_id, walls, kernels)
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
    partition = _replay_scenes(proof, occupancy, query, limits, shape, np.asarray(read.reference.planes), walls, work)
    plan, spans = optical_compartment_intervals(plan, partition, limits)
    if not reserve_optical_compartment_prefixes(plan, work):
        raise ValueError("optical rails exceeded their original per-column pixel allowance")
    prefixes = tuple(replay_optical_prefix_lengths(blocks, side, plan)
                     for blocks, side in zip(proof.exterior_prefix_masks, plan.rails, strict=True))
    exterior = OpticalExteriorObservation(plan, tuple(_pack(mask) for mask in masks),
        tuple(cut.tobytes().hex() for cut in cuts), tuple(prefix.tobytes().hex() for prefix in prefixes), exterior_rgb)
    if (exterior != proof.exterior or measured_compartment_normal_intervals(exterior, spans) != proof.photo_intervals
            or work.work(work.retained_bytes) != receipt):
        raise ValueError("optical stock changed its measured protection or paid source work")
