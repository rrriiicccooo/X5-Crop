"""Compact production report facts for one completed local crop."""

from __future__ import annotations

from dataclasses import fields
from typing import Any

from ..detection.photo_geometry.native_separator_rails import native_separator_rail_bands
from ..detection.photo_geometry.observation_types import SeparatorBandMeasurementBasis
from ..detection.photo_geometry.template_alignment_diagnostic import (
    template_alignment_diagnostic,
)
from ..detection.photo_geometry.template_cross_model import CrossBoundaryFamilyUse
from ..detection.photo_geometry.template_phase_membership import padded_terminal_projection_ordinals
from ..detection.photo_geometry.template_pitch import reported_separator_pitch_input
from ..detection.photo_geometry.template_registration import NativePhotoPathFit
from .read_models import _report_write_view, _report_write_view_with_marker_presence, typed_read_model


NATIVE_COVERAGE_REPLAY_PURPOSES = ('cross_baseline', 'top_corridor', 'bottom_corridor')


def contains_native_coverage_replay(value):
    """Inspect the complete already bounded report tree, including all copies."""
    pending = [value]
    seen = set()
    while pending:
        item = pending.pop()
        kind = type(item)
        if kind is dict:
            if item.get('use') == 'canonical_coverage_retention' or item.get('native_path_fits'):
                return True
            children = item.values()
        elif kind is list or kind is tuple:
            children = item
        else:
            continue
        identity = id(item)
        if identity not in seen:
            seen.add(identity)
            pending.extend(children)
    return False


def complete_native_coverage_measurements(records):
    """Select only the three unchanged, complete original query parents."""
    if not isinstance(records, (tuple, list)):
        return None
    selected = []
    for purpose in NATIVE_COVERAGE_REPLAY_PURPOSES:
        matches = tuple(item for item in records if isinstance(item, dict)
            and isinstance(item.get('query'), dict) and item['query'].get('purpose') == purpose)
        if (len(matches) != 1 or matches[0].get('state') != 'supported'
                or not isinstance(matches[0].get('coverage'), dict)
                or matches[0]['coverage'].get('complete') is not True):
            return None
        selected.append(matches[0])
    if len({item['query'].get('query_id') for item in selected}) != 3:
        return None
    return tuple(selected)


def existing_native_coverage_measurements(lane):
    """Reuse full ordinary parents without choosing between conflicting owners."""
    continuity = lane.get('native_continuity')
    work = lane.get('photo_frame_output_work')
    connection = work.get('support_connection_evidence') if isinstance(work, dict) else None
    parents = tuple(value for owner in (continuity, connection) if isinstance(owner, dict)
        and (value := complete_native_coverage_measurements(owner.get('measurements'))) is not None)
    if parents and any(value != parents[0] for value in parents[1:]):
        raise ValueError('ordinary native coverage parents disagree between original owners')
    return None if not parents else parents[0]


def _attach_native_coverage_replay_measurements(snapshot, detection, convert, *, replay_possible=True):
    """Add three borrowed parents only when no ordinary owner already has them.

    Detection -> reconstruction -> prepared -> registered keeps the original
    measurement_sets alive until this report snapshot. This adds at most
    three references per lane before the normal typed-to-report conversion;
    no detector DTO, pixel, response array, query or numerical fit is copied.
    Tree inspection visits the existing bounded report containers once. The
    extra conversion visits only the three complete retained metadata bodies;
    report serialization and I/O remain in normal production CLI timing.
    """
    reconstructions = detection.candidate.geometry.lane_reconstructions
    if len(snapshot['lanes']) != len(reconstructions):
        raise ValueError('native coverage report lost its original lane order')
    for row, lane in zip(snapshot['lanes'], reconstructions, strict=True):
        row['native_coverage_replay_measurements'] = None
        if (not replay_possible or not contains_native_coverage_replay(row)
                or existing_native_coverage_measurements(row) is not None):
            continue
        parents = []
        for purpose in NATIVE_COVERAGE_REPLAY_PURPOSES:
            matches = tuple(item for item in lane.prepared.measurement_sets if item.query.purpose.value == purpose)
            if len(matches) != 1:
                raise ValueError('native coverage report lost its unique original measurement parents')
            parents.append(matches[0])
        parents = tuple(parents)
        converted = convert(parents)
        if complete_native_coverage_measurements(converted) is None:
            raise ValueError('native coverage report lost its complete original measurement parents')
        row['native_coverage_replay_measurements'] = converted
    return snapshot


def photo_frame_output_work(attempt: object) -> dict[str, Any] | None:
    """Keep bounded attempt work once; common output and authority own the proof."""
    if attempt is None:
        return None
    return {field.name: getattr(attempt, field.name) for field in fields(attempt)
            if field.name not in {"common_output", "authority"}}


def common_phase_selection(competition):
    output = competition.common_phase_output
    if output is None:
        return None
    return {
        "placement_id": output.placement_id,
        "output_geometry_ids": tuple(item.geometry_id for item in output.output_footprints),
        "ordinal_witness_counts": output.ordinal_witness_counts,
    }


def template_alignment_path(phase: object, alignment: object) -> str | None:
    if phase.retained_proposal_basis is not None:
        return "retained_phase_proposal"
    if phase.best is None or alignment.pattern.value == "unresolved":
        return None
    if any(relation.is_anomaly for relation in phase.best.adjacency_relations):
        return "adjacency_relations"
    return "normal"


def measurement_summary(detection: object, workspace: object) -> dict[str, Any]:
    field = workspace.boundary_measurement_field
    return {
        "owner": "PhotoBoundaryMeasurementField",
        "source_extent": typed_read_model(field.source_extent),
        "source_id": field.source_id,
        "layout": field.layout,
        "scan_canvas_state": detection.source_core.scan_canvas_state.value,
        "incomplete_reasons": list(detection.source_core.incomplete_reasons),
    }


def photo_geometry_summary(detection: object) -> dict[str, Any]:
    return _attach_native_coverage_replay_measurements(
        typed_read_model(_photo_geometry_facts(detection)), detection, typed_read_model)


def _photo_geometry_write_view(detection: object) -> tuple[dict[str, Any], list]:
    """Project both sections together, sharing only identical frozen facts."""
    # Both typed markers are found during conversion. A positive occurrence
    # still needs its precise lane and complete original measurement parents.
    (snapshot, final), replay_possible = _report_write_view_with_marker_presence(
        (_photo_geometry_facts(detection), detection.output_footprints),
        CrossBoundaryFamilyUse.CANONICAL_COVERAGE_RETENTION, NativePhotoPathFit)
    return _attach_native_coverage_replay_measurements(
        snapshot, detection, _report_write_view, replay_possible=replay_possible), final


def _photo_geometry_facts(detection: object) -> dict[str, Any]:
    core = detection.source_core
    geometry = detection.candidate.geometry
    holder = core.matched_holder
    selected_profile_id = None if holder is None else holder.profile.profile_id
    proposal = geometry.source_placement_proposal
    selection = geometry.source_placement_selection
    alignments = {
        lane.lane_id: template_alignment_diagnostic(
            lane.prepared.phase_competition,
            lane.prepared.sequence_edges,
            lane.prepared.separator_bands,
        )
        for lane in geometry.lane_reconstructions
    }
    return {
        "selected_scan_canvas_profile_id": selected_profile_id,
        "complete_phase_validation_requested": geometry.complete_phase_validation_requested,
        "matched_holder": holder,
        "resolved_slot_count": core.resolved_slot_count,
        "resolved_output_slots": detection.resolved_output_slots,
        "output_slot_count": detection.output_slot_count,
        "slot_identities": detection.output_slot_identities,
        "source_placement_proposal": proposal,
        "shared_scan_geometry": selection.shared_scan_geometry,
        "source_composition": geometry.source_composition,
        "source_placement_selection": {
            "state": selection.state.value,
            "failure": selection.failure,
            "selected_placement_ids": list(selection.selected_placement_ids),
            "runner_up_placement_ids": list(selection.runner_up_placement_ids),
        },
        "lanes": [
            {
                "lane_id": lane.lane_id,
                "template_id": lane.prepared.template_spec.template_id,
                "template_spec": lane.prepared.template_spec,
                "exterior_region_measurement": lane.prepared.exterior_region_measurement,
                "source_scan_geometry": (
                    lane.prepared.source_scan_geometry
                ),
                "complete_height_calibration": lane.prepared.complete_height_calibration,
                "initial_cross_source_input": lane.prepared.initial_cross_source_input,
                "initial_cross_source_input_work_bound": lane.prepared.initial_cross_source_input_work_bound,
                "primary_output_qualification": lane.primary_output_qualification,
                "primary_output_qualification_work": lane.work.primary_output_qualification_work,
                "coarse_native_associations": lane.prepared.coarse_native_associations,
                "base_cross_registration": (
                    lane.prepared.base_cross_registration if (
                        lane.prepared.coarse_native_associations or lane.prepared.native_continuity is not None
                        or lane.prepared.photo_frame_registration_stage is not None
                        or lane.prepared.measurement_work.coherent_cross_role_work is not None
                        or lane.independent_phase_review is not None
                            and lane.independent_phase_review.cross_runner_parent_context is not None) else None),
                "coherent_cross_role_work": lane.prepared.measurement_work.coherent_cross_role_work,
                "aggregate_edge_work": lane.prepared.measurement_work.aggregate_edge_work,
                "native_broad_registration": ({
                    "cross_height_edges": lane.prepared.cross_height_edges,
                    "broad_material_edges": lane.prepared.broad_material_edges,
                    "cross_height_edge_resolutions": lane.prepared.cross_height_edge_resolutions,
                    "broad_material_edge_resolutions": lane.prepared.broad_material_edge_resolutions,
                    "supported_edges": tuple(edge for edge in lane.prepared.sequence_edges
                                             if edge.native_broad_supports),
                    "material_profile": lane.prepared.broad_material_profile,
                    "raw_bands": tuple(band for band in lane.prepared.raw_material_bands
                                       if band.measurement_basis == SeparatorBandMeasurementBasis.BROAD_MATERIAL_TRACE),
                    "coverage_peak_temporary_bytes": max(receipt.peak_temporary_bytes
                        for receipt in lane.prepared.measurement_work.coverage_receipts),
                } if any(receipt.native_broad_pixel_query_count
                         for receipt in lane.prepared.measurement_work.coverage_receipts)
                    else None),
                "coarse_native_association_work": (
                    lane.prepared.measurement_work.coarse_native_association_work),
                "native_continuity": lane.prepared.native_continuity,
                "native_continuity_work": lane.prepared.measurement_work.native_continuity_work,
                "sequence_connections": lane.prepared.sequence_connections,
                "sequence_connection_work": lane.prepared.measurement_work.sequence_connection_work,
                "sequence_polarity_work": lane.prepared.measurement_work.sequence_polarity_work,
                "native_separator_core_work": lane.prepared.measurement_work.native_separator_core_work,
                "separator_bands": lane.prepared.separator_bands,
                "sequence_polarity_views": lane.prepared.sequence_polarity_views,
                "native_aperture_compartments": lane.prepared.native_aperture_compartments,
                "guarded_raster_ordinals": lane.prepared.guarded_raster_ordinals,
                "native_optical_ordinals": lane.prepared.native_optical_ordinals,
                "native_compartment_work": lane.prepared.measurement_work.native_compartment_work,
                "native_divider_work": lane.prepared.measurement_work.native_divider_work,
                "optical_topology_work": lane.prepared.measurement_work.optical_topology_work,
                **({"optical_stock_topology": lane.prepared.optical_stock_topology}
                   if lane.prepared.optical_stock_topology is not None else {}),
                **({"native_divider_ordinals":lane.prepared.native_divider_ordinals}
                   if lane.prepared.native_divider_ordinals is not None else {}),
                **({"native_single_aperture": lane.prepared.native_single_aperture}
                   if lane.prepared.native_single_aperture is not None else {}),
                **({"native_separator_face_stage":lane.prepared.native_separator_face_stage}
                   if lane.prepared.native_separator_face_stage is not None else {}),
                **({"native_stock_partition":lane.prepared.native_stock_partition}
                   if lane.prepared.native_stock_partition is not None else {}),
                **({"native_terminal_stock_faces": lane.prepared.native_terminal_stock_faces,
                    "native_contact_separator_reads": lane.prepared.native_contact_separator_reads}
                   if lane.prepared.native_terminal_stock_faces is not None else {}),
                **({
                    "native_raster_raw_bands": lane.prepared.raw_material_bands,
                    "native_raster_content": core.content_occupancy,
                }
                   if lane.prepared.native_stock_partition is not None or lane.prepared.guarded_raster_ordinals is not None
                   or lane.prepared.phase_competition.terminal_sequence_review is not None
                   or lane.prepared.native_optical_ordinals is not None
                   or lane.prepared.native_divider_ordinals is not None
                   or lane.prepared.optical_stock_topology is not None
                   or lane.prepared.native_terminal_stock_faces is not None
                   or lane.prepared.native_single_aperture is not None
                   or lane.prepared.native_aperture_compartments is not None
                   and lane.prepared.native_aperture_compartments.raster_measurement is not None else {}),
                **({
                    "native_leading_role_stage": lane.prepared.native_leading_role_stage,
                    "native_leading_role_content": core.content_occupancy,
                } if lane.prepared.native_leading_role_stage is not None else {}),
                **({"native_optical_content": core.content_occupancy}
                   if lane.prepared.native_leading_role_stage is None
                   and lane.primary_output_qualification is not None
                   and lane.primary_output_qualification.evidence is not None
                   and lane.primary_output_qualification.evidence.optical_attempt is not None
                   and lane.primary_output_qualification.evidence.optical_attempt.protection is not None else {}),
                **({"native_leading_role_raw_bands": lane.prepared.raw_material_bands}
                   if lane.prepared.native_leading_role_stage is not None
                   and lane.prepared.native_leading_role_stage.interior_separator_read is not None else {}),
                "source_frame_width_authority": (
                    lane.prepared.source_frame_width_authority
                ),
                "source_width_chain_retained_bytes": lane.prepared.measurement_work.source_width_chain_retained_bytes,
                "source_width_chain_value_visit_bound": lane.prepared.measurement_work.source_width_chain_value_visit_bound,
                "source_frame_width_topology_assessment": (
                    lane.prepared.phase_competition
                    .source_frame_width_topology_assessment
                ),
                "retained_adjacency_assessments": (
                    lane.prepared.phase_competition.retained_adjacency_assessments
                ),
                "terminal_frame_review": lane.prepared.phase_competition.terminal_frame_review,
                "terminal_sequence_review": lane.prepared.phase_competition.terminal_sequence_review,
                "contact_gap_review": lane.prepared.phase_competition.contact_gap_review,
                "terminal_review_work_bound": lane.prepared.phase_competition.receipt.terminal_review_work_bound,
                "separator_pitch_input": reported_separator_pitch_input(
                    lane.prepared.template_spec, lane.prepared.sequence_edges, lane.prepared.separator_bands,
                ),
                "phase_competition_scopes": lane.prepared.phase_competition.competition_scopes,
                "phase_projection_snapshots": lane.prepared.phase_projection_snapshots,
                "projection_snapshot_work": lane.prepared.measurement_work.projection_snapshot_work,
                "current_competition_scope_id": lane.prepared.phase_competition.current_competition_scope_id,
                "padded_terminal_projection_ordinals": padded_terminal_projection_ordinals(
                    lane.prepared.phase_competition.competition_scopes,
                    lane.prepared.phase_competition.current_competition_scope_id,
                    lane.primary_output_qualification.evidence.phase.best
                    if lane.primary_output_qualification is not None
                    and lane.primary_output_qualification.evidence is not None else None,
                ),
                "complete_phase_output": lane.complete_phase_output,
                "complete_phase_live_bytes": lane.complete_phase_live_bytes,
                "raster_exterior": lane.raster_exterior,
                "common_phase_selection": common_phase_selection(lane.placement_competition),
                "contact_edge_observations": (
                    lane.prepared.phase_input.contact_edge_observations
                ),
                "contact_material_stage": lane.prepared.measurement_work.contact_material_stage,
                "native_separator_rail_stage": lane.prepared.measurement_work.native_separator_rail_stage,
                "native_source_terminal_work": lane.prepared.measurement_work.native_source_terminal_work,
                "native_separator_rail_bands": native_separator_rail_bands(
                    lane.prepared.separator_bands,lane.prepared.measurement_work.native_separator_rail_stage,
                ),
                "overlap_edge_pair_observations": (
                    lane.prepared.phase_input.overlap_edge_pair_observations
                ),
                "aperture_aspect_ratio_authority": (
                    lane.prepared.cross_competition
                    .aperture_aspect_ratio_authority
                ),
                "coarse_strip_support": {
                    "long_authority": (
                        lane.prepared.coarse_support.long_axis.authority.value
                    ),
                    "short_authority": (
                        lane.prepared.coarse_support.short_axis.authority.value
                    ),
                    "long_interval_px": (
                        lane.prepared.coarse_support.long_axis.interval_px
                    ),
                    "short_interval_px": (
                        lane.prepared.coarse_support.short_axis.interval_px
                    ),
                },
                "phase_status": lane.prepared.phase_competition.status.value,
                "phase_failure_kind": (
                    None
                    if lane.prepared.phase_competition.failure_kind is None
                    else lane.prepared.phase_competition.failure_kind.value
                ),
                "phase_failure_reason": (
                    lane.prepared.phase_competition.ambiguity_reason
                ),
                "phase_retained_proposal_basis": (
                    None
                    if lane.prepared.phase_competition.retained_proposal_basis
                    is None
                    else lane.prepared.phase_competition
                    .retained_proposal_basis.value
                ),
                "cross_status": lane.prepared.cross_competition.status.value,
                "cross_direct_support_regions": [
                    {
                        "observation_id": str(binding.observation_id),
                        "role": binding.role.value,
                        "independent_support_region_count": binding.independent_support_region_count,
                        "photo_domain_support": binding.photo_domain_support,
                    }
                    for binding in (
                        () if lane.prepared.cross_competition.best is None
                        else lane.prepared.cross_competition.best.direct_bindings
                    )
                ],
                "cross_failure_kind": (
                    None
                    if lane.prepared.cross_competition.failure_kind is None
                    else lane.prepared.cross_competition.failure_kind.value
                ),
                "cross_failure_reason": lane.prepared.cross_competition.reason,
                "cross_retained_proposal_basis": (
                    None
                    if lane.prepared.cross_competition
                    .retained_proposal_basis is None
                    else lane.prepared.cross_competition
                    .retained_proposal_basis.value
                ),
                "cross_line_projection_basis": (
                    None
                    if lane.prepared.cross_competition.best is None
                    else lane.prepared.cross_competition.best
                    .line_projection_basis.value
                ),
                "cross_height_projection_basis": (
                    None
                    if lane.prepared.cross_competition.best is None
                    else lane.prepared.cross_competition.best
                    .height_projection_basis.value
                ),
                "cross_height_inference_basis": (
                    None
                    if lane.prepared.cross_competition.best is None
                    or lane.prepared.cross_competition.best
                    .height_inference_basis is None
                    else lane.prepared.cross_competition.best
                    .height_inference_basis.value
                ),
                "cross_longitudinal_projection_authority": (
                    None
                    if lane.prepared.cross_competition.best is None
                    else (
                        lane.prepared.cross_competition.best
                        .longitudinal_projection_authority
                    )
                ),
                "placement_state": lane.placement_competition.state.value,
                "placement_failure": (
                    lane.placement_competition.failure
                ),
                "placement_proposal": (
                    lane.placement_proposal
                ),
                "alternative_placement_proposals": (
                    lane.alternative_placement_proposals
                ),
                "independent_phase_review": (
                    lane.independent_phase_review
                ),
                "direct_role_aperture_domain_authority": (
                    lane.placement_competition
                    .direct_role_aperture_domain_authority
                ),
                "template_alignment": {
                    "path": template_alignment_path(
                        lane.prepared.phase_competition,
                        alignments[lane.lane_id],
                    ),
                    "pattern": alignments[lane.lane_id].pattern.value,
                    "absolute_phase_px": (
                        alignments[lane.lane_id].absolute_phase_px
                    ),
                    "canonical_pitch_px": (
                        alignments[lane.lane_id].canonical_pitch_px
                    ),
                    "pitch_delta_from_compiled_center_px": (
                        alignments[lane.lane_id]
                        .pitch_delta_from_compiled_center_px
                    ),
                    "maximum_absolute_role_residual_px": (
                        alignments[lane.lane_id]
                        .maximum_absolute_role_residual_px
                    ),
                    "adjacency_relations": (
                        alignments[lane.lane_id].adjacency_relations
                    ),
                    "global_lattice_authority": (
                        alignments[lane.lane_id].global_lattice_authority
                    ),
                    "calibrated_nominal_grid_evidence": (
                        alignments[lane.lane_id]
                        .calibrated_nominal_grid_evidence
                    ),
                    "adjacency_observation_coverage": (
                        alignments[lane.lane_id]
                        .adjacency_observation_coverage
                    ),
                    "adjacency_continuity_observations": (
                        alignments[lane.lane_id]
                        .adjacency_continuity_observations
                    ),
                    "direct_role_binding_authority": (
                        alignments[lane.lane_id]
                        .direct_role_binding_authority
                    ),
                    "outer_frame_observation_authority": (
                        alignments[lane.lane_id]
                        .outer_frame_observation_authority
                    ),
                    "frame_width_inference": (
                        alignments[lane.lane_id].frame_width_inference
                    ),
                    "unbound_direct_observation_count": len(
                        alignments[lane.lane_id]
                        .unbound_direct_observation_ids
                    ),
                    "unresolved_reason": (
                        alignments[lane.lane_id].unresolved_reason
                    ),
                },
                "selected_cross_boundary_use": (
                    None
                    if not lane.output_footprints
                    else 'enclosing_support_pair' if any(output.boundary_use.value=='enclosing_support_pair'
                        for output in lane.output_footprints) else 'aperture_pair'
                ),
                "common_h_output": lane.common_h_output,
                "source_native_size_review": lane.source_native_size_review,
                "fixed_window_center_review": lane.fixed_window_center_review,
                "native_member_review": lane.native_member_review,
                "global_common_size_recovery": lane.global_common_size_recovery,
                "common_h_authority": lane.placement_competition.common_h_authority,
                "photo_frame_cross_attempt": (
                    lane.photo_frame_cross if lane.common_h_output is None else None
                ),
                **({"native_scoped_occupancy": next(item for item in core.content_occupancy if item.lane_id == lane.lane_id)}
                   if lane.photo_frame_cross is not None and (
                       lane.photo_frame_cross.scoped_texture is not None or lane.photo_frame_cross.scoped_exterior is not None
                       or lane.photo_frame_cross.scoped_stock_front is not None)
                   else {}),
                "photo_frame_registration_stage": (
                    lane.prepared.photo_frame_registration_stage
                    if lane.photo_frame_cross is None or lane.photo_frame_cross.registration_checkpoint is None else None
                ),
                "photo_frame_output_work": photo_frame_output_work(lane.photo_frame_output_attempt),
                "selected_placement_id": (
                    None
                    if lane.selected_placement is None
                    else lane.selected_placement.placement_id
                ),
                "runner_up_placement_id": (
                    lane.placement_competition.runner_up_placement_id
                ),
                "cross_runner_proposal_placement_id": (
                    lane.placement_competition.cross_runner_proposal_placement_id
                ),
                "conditional_proposal_placement_id": (
                    lane.placement_competition.conditional_proposal_placement_id
                ),
                "conditional_proposal_failure_kind": (
                    None if lane.prepared.cross_competition.conditional_proposal_failure_kind is None
                    else lane.prepared.cross_competition.conditional_proposal_failure_kind.value
                ),
                "photo_group_outer": (
                    None
                    if lane.holder_fill_assessment is None
                    else lane.holder_fill_assessment.outer
                ),
                "holder_fill_assessment": (
                    lane.holder_fill_assessment
                ),
                "output_footprints": lane.output_footprints,
                "calibrated_nominal_grid_authority": (
                    lane.calibrated_nominal_grid_authority
                ),
                "enclosing_support_aperture_authority": (
                    lane.enclosing_support_aperture_authority
                ),
                "direct_use_budget_assessments": (
                    lane.direct_use_budget_assessments
                ),
                "peak_temporary_bytes": max(
                    lane.prepared.measurement_work.peak_temporary_bytes,
                    lane.work.peak_temporary_bytes,
                ),
            }
            for lane in geometry.lane_reconstructions
        ],
    }
