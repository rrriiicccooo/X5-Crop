"""Orchestrate the bounded fixed-format template detector."""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .template_global_common_size import GlobalCommonSizeRecovery
    from .template_phase_output import CompletePhaseOutputProof

from ...configuration.model import DetectionConfiguration, ResolvedSlotCount
from ...domain import EvidenceState
from ..evidence.content_occupancy_model import ContentOccupancyObservationSet
from ..gate_checks import GateGap, failure_fact
from ..source_core import SourceLaneEvidence
from .content_topology import build_content_topology_index
from .content_veto import content_veto_assessment
from .content_veto_model import ContentVetoAssessment
from .corridors import source_lane_box
from .lane_preparation import (
    lane_measurement_capacity,
    prepare_template_lane,
    resolve_output_slots,
)
from .measurement_model import PhotoBoundaryMeasurementField
from .model import BoundaryAxis
from .broad_material_association import BroadAssociationState
from .output_model import OutputFootprint, OutputSlotIdentity
from .source_geometry import SourceScanGeometry, SourceGeometryReconciliation
from .template_current_output import (
    CurrentOutputQualification, qualify_current_primary, independent_cross_recovery_source,
)
from .template_cross_model import CrossFitStatus
from .template_common_output import (
    CommonHOutput, assess_common_h_output_authority, common_h_fit_members,
    materialize_common_h_output,
)
from .template_photo_frame_collection import (
    PhotoFrameCrossCollection, build_photo_frame_cross_collection, photo_frame_collection_required,
)
from .template_photo_frame_output import PhotoFrameOutputAttempt, build_photo_frame_common_output
from .template_registration import membership_projection_coverage
from .template_direct_role_authority import assess_direct_role_binding_authority
from .template_acceptability_features import build_placement_acceptability_features
from .template_feasible_geometry import project_format_placement
from .template_enclosing_support_aperture import (
    not_applicable_enclosing_support_aperture_authority,
)
from .template_gate import (
    build_template_gate,
    supported,
    unavailable,
)
from .template_holder_fill import (
    LaneLongAxisAuthority,
    assess_holder_fill_state,
    photo_group_outer_from_selected_placement,
)
from .template_output import (
    output_footprint_from_template_placement,
    template_direct_use_budget_assessment,
)
from .template_nominal_grid_authority import (
    assess_calibrated_nominal_grid_authority,
)
from .template_lattice_authority import assess_global_lattice_authority
from .template_phase_model import (
    PhaseCandidateProjectionOutcome,
    PhaseFailureKind,
    PhaseFitStatus,
    best_placement_lattice_authority,
)
from .template_phase_output import (
    CommonPhaseOutput, build_complete_phase_output, phase_output_ordinal_source, select_proven_phase_output,
)
from .template_placement import FormatPlacement, compose_format_placement
from .template_runtime_model import (
    PhotoGeometryDetectionResult,
    PreparedTemplateLane,
    TemplateLaneReconstruction,
    TemplatePlacementCompetition,
    TemplatePlacementProposal,
    TemplatePlacementWorkReceipt,
    TemplateProposalState,
    TemplateSourceProposal,
    TemplateSourceSelection,
    source_lane_proposal,
    template_placement_peak_temporary_bytes,
    current_output_parent_live_temporary_bytes,
    current_output_retained_byte_bound,
    photo_frame_post_gate_retained_byte_bound,
    template_pre_frame_live_temporary_bytes,
)
from .template_selection import (
    select_lane_template_placement,
    select_template_source,
    withhold_lane_winner,
)


def _output_identities(
    lanes: tuple[SourceLaneEvidence, ...],
    lane_counts: tuple[int, ...],
) -> tuple[OutputSlotIdentity, ...]:
    result: list[OutputSlotIdentity] = []
    for lane, count in zip(lanes, lane_counts, strict=True):
        for ordinal in range(1, count + 1):
            result.append(
                OutputSlotIdentity(
                    global_output_ordinal=len(result) + 1,
                    lane_id=lane.domain.lane_id,
                    lane_ordinal=ordinal,
                )
            )
    return tuple(result)


def _recover_global_partition_window(field, lane, common, authority, qualification, projections):
    if not projections or authority.state != EvidenceState.SUPPORTED or common.budget_supported:
        return common
    from .native_exterior_cross_support import collect_global_partition_exterior
    from .native_partition_exterior import observe_partition_exterior
    from .template_current_output import current_source_compartment_budget

    projection_bytes = 4096 + 512 * sum(len(states) for projection in projections for states in projection.frame_states)
    work = current_source_compartment_budget(lane, None, field.source_id,
        retained_primary_bytes=qualification.work.retained_byte_bound + 2 * common.native_output_retained_byte_bound
            + projection_bytes)
    axis = common.placements[0].width_axis
    pixels = field.source_rgb if axis == BoundaryAxis.X else field.source_rgb.transpose(1, 0, 2)
    outputs, stage = collect_global_partition_exterior(common, lane.native_divider_ordinals, projections,
        source_id=field.source_id, maximum_visits=work.remaining_visits, maximum_bytes=work.maximum_temporary_bytes,
        prior_live_bytes=work.persistent_input_bytes,
        observe=lambda _ordinal, plan: observe_partition_exterior(pixels, plan))
    return common if stage is None else replace(common, output_footprints=outputs, exterior_cross_stage=stage)


def _source_reconciliation(
    prepared: tuple[PreparedTemplateLane, ...],
) -> SourceGeometryReconciliation | None:
    if not prepared:
        return None
    return SourceGeometryReconciliation(
        tuple(lane.lane.domain.lane_id for lane in prepared),
        tuple(lane.source_scan_geometry for lane in prepared))


def _compose(
    prepared: PreparedTemplateLane,
    *,
    sequence_fit,
    global_lattice_authority,
    cross_fit,
    source_geometry,
) -> FormatPlacement | None:
    if sequence_fit is None or cross_fit is None:
        return None
    from .native_terminal_stock_protection import terminal_stock_protections

    try:
        return compose_format_placement(
            lane_id=prepared.lane.domain.lane_id,
            frame_spec=prepared.source_scan_geometry.frame_spec,
            source_scan_geometry=source_geometry,
            sequence_fit=sequence_fit,
            global_lattice_authority=global_lattice_authority,
            cross_fit=cross_fit,
            width_axis=prepared.width_axis,
            height_axis=prepared.height_axis,
            width_authority_px=prepared.width_authority_px,
            height_authority_px=prepared.height_authority_px,
            template=prepared.template_spec,
            terminal_stock_protections=terminal_stock_protections(prepared.phase_input.source_domain),
        )
    except ValueError:
        return None


def _placements(
    prepared: PreparedTemplateLane,
    *,
    source_geometry: SourceScanGeometry,
) -> tuple[FormatPlacement | None, FormatPlacement | None, FormatPlacement | None, FormatPlacement | None]:
    """Compose existing fits; conditional constraints do not select a winner."""

    phase = prepared.phase_competition
    cross = prepared.cross_competition
    conditional = (
        phase.status == PhaseFitStatus.AMBIGUOUS
        and phase.failure_kind in {
            PhaseFailureKind.DISCRETE_PHASE_AMBIGUOUS,
            PhaseFailureKind.ADJACENCY_TOPOLOGY_AMBIGUOUS,
        }
    )
    legal_projection_outcomes = {
        PhaseCandidateProjectionOutcome.UNCHANGED,
        PhaseCandidateProjectionOutcome.DIRECT_SEPARATOR_REFIT,
        PhaseCandidateProjectionOutcome.DIRECT_LATTICE_REFIT,
        PhaseCandidateProjectionOutcome.PROJECTED,
        PhaseCandidateProjectionOutcome.CALIBRATED_NOMINAL_GRID,
    }
    best_lattice_authority = best_placement_lattice_authority(phase)
    best = _compose(
        prepared,
        sequence_fit=phase.best,
        global_lattice_authority=best_lattice_authority,
        cross_fit=cross.best,
        source_geometry=source_geometry,
    )
    runner = None
    if phase.runner_up is not None:
        runner_lattice_authority = None
        runner_projection = phase.runner_phase_candidate_authority_projection
        if (
            conditional
            and runner_projection is not None
            and runner_projection.outcome in legal_projection_outcomes
        ):
            # Each discrete hypothesis owns its own native constraints. A W
            # measured from the primary's bindings is not transferable merely
            # because both fits belong to the same source.
            width = prepared.source_frame_width_authority
            width_matches = (
                width.state == EvidenceState.SUPPORTED
                and width.matches_placement(phase.runner_up)
            )
            phase_input = prepared.phase_input
            if not width_matches:
                phase_input = replace(
                    phase_input,
                    global_lattice_evidence=replace(
                        phase_input.global_lattice_evidence,
                        frame_width_observation_ids=(),
                    ),
                )
            direct = assess_direct_role_binding_authority(
                phase.runner_up, phase_input.observations,
                phase_input.separator_bands, phase_input.sequence_measurement_sets,
                outer_material_boundaries=phase_input.outer_material_boundaries,
                authorized_source_frame_width_px=width.width_px if width_matches else None,
            )
            if direct.state == EvidenceState.SUPPORTED:
                authority = assess_global_lattice_authority(
                    phase.runner_up, phase_input, direct_role_authority=direct,
                )
                if authority.state == EvidenceState.SUPPORTED:
                    runner_lattice_authority = authority
        runner = _compose(
            prepared,
            sequence_fit=phase.runner_up,
            global_lattice_authority=runner_lattice_authority,
            cross_fit=cross.best,
            source_geometry=source_geometry,
        )
    if best is not None and runner is not None and best.placement_id == runner.placement_id:
        runner = None
    # Preserve the existing Cross runner independently of the phase runner.
    # It uses only the primary phase's constraints; no Cartesian search or
    # additional Cross solve is needed to retain this orthogonal alternative.
    cross_runner = None
    if cross.runner_up is not None:
        cross_runner = _compose(
            prepared,
            sequence_fit=phase.best,
            global_lattice_authority=best_lattice_authority,
            cross_fit=cross.runner_up,
            source_geometry=source_geometry,
        )
    if cross_runner is not None and cross_runner.placement_id in {
        item.placement_id for item in (best, runner) if item is not None
    }:
        cross_runner = None
    if runner is None:
        runner, cross_runner = cross_runner, None
    family_proposal = None
    if cross.conditional_proposal is not None:
        family_proposal = _compose(
            prepared,
            sequence_fit=phase.best,
            global_lattice_authority=best_lattice_authority,
            cross_fit=cross.conditional_proposal,
            source_geometry=source_geometry,
        )
    return best, runner, cross_runner, family_proposal


def _materialize_placement_proposal(
    prepared: PreparedTemplateLane,
    placement: FormatPlacement,
    *,
    layout: str,
    capture_projection=None,
) -> tuple[TemplatePlacementProposal, int]:
    """Project one existing placement once, without granting output authority."""

    evaluations = 0
    outputs: list[OutputFootprint] = []
    failure = None
    try:
        projection = project_format_placement(placement)
        for ordinal in range(1, placement.output_slot_count + 1):
            evaluations += 1
            outputs.append(
                output_footprint_from_template_placement(
                    placement,
                    projection,
                    lane=prepared.lane,
                    lane_ordinal=ordinal,
                    layout=layout,
                )
            )
        if capture_projection is not None:
            capture_projection(projection)
    except ValueError as error:
        outputs = []
        failure = failure_fact(GateGap.OUTPUT_FOOTPRINT_UNAVAILABLE, detail=str(error))
    complete_outputs = tuple(outputs)
    budgets = tuple(
        template_direct_use_budget_assessment(placement, output)
        for output in complete_outputs
    )
    features = build_placement_acceptability_features(placement, complete_outputs, budgets)
    return (
        TemplatePlacementProposal(
            lane_id=prepared.lane.domain.lane_id,
            state=(
                TemplateProposalState.GENERATED
                if failure is None else TemplateProposalState.UNAVAILABLE
            ),
            placement_id=placement.placement_id,
            output_footprints=complete_outputs,
            direct_use_budget_assessments=budgets,
            acceptability_features=features,
            failure=failure,
        ),
        evaluations,
    )


@dataclass(frozen=True)
class _ProvisionalLanePlacement:
    content_assessment: ContentVetoAssessment | None
    competition: TemplatePlacementCompetition
    proposal: TemplatePlacementProposal
    alternatives: tuple[TemplatePlacementProposal, ...]
    proposal_output_evaluation_count: int
    common_h_composition_count: int
    primary_output_qualification: CurrentOutputQualification
    photo_frame_cross: PhotoFrameCrossCollection | None = None
    photo_frame_output_attempt: PhotoFrameOutputAttempt | None = None
    global_common_size_recovery: GlobalCommonSizeRecovery | None = None
    complete_phase_output: CompletePhaseOutputProof | None = None
    complete_phase_live_bytes: int | None = None


def _empty_result(
    *,
    lanes_available: bool,
    output_slot_gap: GateGap = GateGap.OUTPUT_SLOT_COUNT_UNAVAILABLE,
    complete_phase_validation_requested: bool = False,
) -> PhotoGeometryDetectionResult:
    proposal_failure = failure_fact(output_slot_gap)
    proposal = TemplateSourceProposal(
        (), (), TemplateProposalState.UNAVAILABLE, proposal_failure
    )
    selection = TemplateSourceSelection(
        (), (), None, EvidenceState.UNAVAILABLE, proposal_failure
    )
    facts = {
        "scan_canvas_authority": (
            supported()
            if lanes_available
            else unavailable(GateGap.SCAN_CANVAS_AUTHORITY_UNAVAILABLE)
        ),
        "output_slot_count": unavailable(output_slot_gap),
        "observation_completeness": unavailable(GateGap.PRODUCER_BOUND_EXCEEDED),
        "source_scan_geometry": unavailable(GateGap.SOURCE_SCAN_GEOMETRY_UNAVAILABLE),
        "complete_placement": unavailable(GateGap.COMPLETE_PLACEMENT_UNAVAILABLE),
        "producer_coverage": unavailable(GateGap.PRODUCER_BOUND_EXCEEDED),
        "adjacency_relation_authority": unavailable(
            GateGap.ADJACENCY_RELATION_UNRESOLVED
        ),
        "content_protection": supported(),
        "selected_placement": unavailable(GateGap.PLACEMENT_UNRESOLVED),
        "dual_lane_fill": unavailable(GateGap.DUAL_LANE_FILL_UNRESOLVED),
        "source_lane_authority": (
            supported()
            if lanes_available
            else unavailable(GateGap.SOURCE_LANE_AUTHORITY_INVALID)
        ),
        "selected_output_footprint": unavailable(GateGap.OUTPUT_FOOTPRINT_UNAVAILABLE),
        "calibrated_nominal_grid_authority": unavailable(
            GateGap.CALIBRATED_NOMINAL_GRID_AUTHORITY_UNAVAILABLE
        ),
        "enclosing_support_aperture_consistency": supported(),
        "direct_use_budget": unavailable(GateGap.DIRECT_USE_BUDGET_UNAVAILABLE),
    }
    return PhotoGeometryDetectionResult(None, (), proposal, selection, (), facts,
        complete_phase_validation_requested=complete_phase_validation_requested)


def reconstruct_photo_geometry(
    field: PhotoBoundaryMeasurementField,
    lanes: tuple[SourceLaneEvidence, ...],
    content_observations: tuple[ContentOccupancyObservationSet, ...],
    *,
    layout: str,
    configuration: DetectionConfiguration,
    resolved_slot_count: ResolvedSlotCount | None,
    complete_phase_validation_requested: bool = False,
) -> PhotoGeometryDetectionResult:
    if type(complete_phase_validation_requested) is not bool:
        raise TypeError("complete phase validation request must be a bool")
    lane_ids = tuple(lane.domain.lane_id for lane in lanes)
    if tuple(item.lane_id for item in content_observations) != lane_ids:
        raise ValueError("content observations must cover source lanes")
    resolved = resolve_output_slots(configuration, lanes, resolved_slot_count)
    if resolved is None:
        unsupported_dual_count = (
            configuration.physical_spec.layout.kind == "dual_lane"
            and resolved_slot_count is not None
            and resolved_slot_count.output_count
            != resolved_slot_count.holder_full_count
        )
        return _empty_result(
            lanes_available=bool(lanes),
            complete_phase_validation_requested=complete_phase_validation_requested,
            output_slot_gap=(
                GateGap.UNSUPPORTED_DUAL_COUNT
                if unsupported_dual_count
                else GateGap.OUTPUT_SLOT_COUNT_UNAVAILABLE
            ),
        )

    prepared = tuple(
        prepare_template_lane(
            field,
            lane,
            layout=layout,
            output_slot_count=count,
            measurement_slot_count=lane_measurement_capacity(
                configuration, lanes, lane
            ),
            configuration=configuration,
            content_observations=content,
        )
        for lane, count, content in zip(
            lanes, resolved.lane_output_slot_counts, content_observations, strict=True
        )
    )
    source_reconciliation = _source_reconciliation(prepared)
    shared_geometry = None if source_reconciliation is None else source_reconciliation.source_geometry
    from .template_phase_review import (
        build_independent_phase_review, IndependentPhaseReviewProducerStage, IndependentPhaseCrossRunnerBudget,
    )
    from .template_runtime_model import independent_phase_review_late_parent_byte_bound
    from .template_global_common_size import global_common_size_recovery_required, recover_global_common_size
    early_independent_reviews = {}
    provisional: list[_ProvisionalLanePlacement] = []
    pending = []
    plans = []
    physical_rows = []
    for lane, content in zip(
        prepared,
        content_observations,
        strict=True,
    ):
        geometry = shared_geometry or lane.source_scan_geometry
        best, runner, cross_runner, family_proposal = _placements(
            lane,
            source_geometry=geometry,
        )
        proposal = None
        proposal_output_evaluations = 0
        optical_projection = []
        if best is not None:
            ordinals = lane.native_divider_ordinals
            proposal, proposal_output_evaluations = _materialize_placement_proposal(
                lane, best, layout=layout,
                capture_projection=(optical_projection.append if ordinals is not None and ordinals.clipped_optical is not None
                                    else None),
            )
        alternatives = []
        for placement in (runner, cross_runner, family_proposal):
            if placement is None:
                continue
            alternative, evaluations = _materialize_placement_proposal(
                lane, placement, layout=layout,
            )
            alternatives.append(alternative)
            proposal_output_evaluations += evaluations
        primary_qualification = qualify_current_primary(lane, proposal, best, source_reconciliation,
            available_temporary_bytes=max(0, lane.measurement_plan.pixel_bounds.max_peak_temporary_bytes
                - current_output_parent_live_temporary_bytes(lane)),
            optical_projection=optical_projection[0] if optical_projection else None)
        proof = primary_qualification.evidence
        bounded_output = proof is not None and (proof.raster_axis_coverage is not None or bool(proof.optical_original_outputs))
        if bounded_output:
            proposal = replace(proposal, output_footprints=proof.outputs, direct_use_budget_assessments=proof.budgets,
                acceptability_features=build_placement_acceptability_features(best, proof.outputs, proof.budgets))
        common_h_output = None
        common_h_authority = None
        photo_frame_cross = None
        photo_frame_output_attempt = None
        global_size_recovery = None
        members = (
            common_h_fit_members(lane.cross_competition, lane.cross_registration_work)
            if best is not None and lane.phase_competition.status == PhaseFitStatus.RESOLVED
            else None
        )
        if members is not None:
            composed = tuple(_compose(lane, sequence_fit=best.sequence_fit,
                global_lattice_authority=best.global_lattice_authority, cross_fit=fit,
                source_geometry=geometry) for fit in members[0])
            if all(p is not None for p in composed):
                retained = {p.placement_id: p for p in (best, runner, cross_runner, family_proposal) if p is not None}
                reusable = tuple((retained[p.placement_id], p.output_footprints)
                                 for p in (proposal, *alternatives)
                                 if p is not None and p.state == TemplateProposalState.GENERATED)
                captured = []
                capture = captured.append if len(prepared) == 1 and lane.native_divider_ordinals is not None else None
                common_h_output = materialize_common_h_output(
                    composed, members[1], lane=lane.lane, layout=layout, reusable=reusable,
                    capture_projections=capture,
                )
                common_h_authority = assess_common_h_output_authority(
                    common_h_output, phase=lane.phase_competition,
                    cross=lane.cross_competition, registration=lane.cross_registration_work,
                    membership_coverage=membership_projection_coverage(
                        lane.cross_registration_work.membership, lane.raw_cross_observations,
                        (*lane.cross_input.top_bindings, *lane.cross_input.bottom_bindings),
                    ),
                    cross_input=lane.cross_input,
                )
                if captured:
                    common_h_output = _recover_global_partition_window(
                        field, lane, common_h_output, common_h_authority, primary_qualification, captured.pop())
        resolved_budget_failure = (lane.cross_competition.status == CrossFitStatus.RESOLVED
            and proposal is not None and proposal.state == TemplateProposalState.GENERATED
            and any(assessment.state != EvidenceState.SUPPORTED
                    for assessment in proposal.direct_use_budget_assessments))
        cross_recovery_source = independent_cross_recovery_source(primary_qualification,
            lane.initial_cross_source_input, source_output_count=resolved.output_slot_count)
        # Recover unfinished Cross/window evidence under the original phase.
        # A remaining phase ambiguity alone does not require another Cross.
        from .template_current_output import signed_stock_windows_complete

        if (members is None and not signed_stock_windows_complete(primary_qualification,
                lane.phase_competition, lane.cross_competition, source_output_count=resolved.output_slot_count)
                and photo_frame_collection_required(
                lane.phase_competition, lane.cross_competition, native_budget_failed=resolved_budget_failure,
                native_cross_incomplete=cross_recovery_source is not None)
                and lane.phase_input.source_domain is not None):
            photo_frame_cross=build_photo_frame_cross_collection(
                phase=lane.phase_competition,source_width_authority=lane.source_frame_width_authority,
                sequence_edges=lane.sequence_edges,measurement_sets=lane.measurement_sets,
                source_extent=lane.phase_input.source_domain.source_extent,width_axis=lane.width_axis,
                original_cross_input=lane.cross_input,original_cross=lane.cross_competition,
                original_registration_work=lane.cross_registration_work,
                coarse_bindings=tuple(binding for binding in (*lane.top_cross_bindings,*lane.bottom_cross_bindings)
                                      if binding.coarse_side_fact is not None),
                maximum_temporary_bytes=lane.measurement_plan.pixel_bounds.max_peak_temporary_bytes,
                maximum_coherent_role_value_visits=max(0, lane.measurement_plan.pixel_bounds.max_pixel_queries
                    - lane.measurement_work.pixel_query_count - lane.measurement_work.peak_source_value_visit_bound),
                prior_peak_temporary_bytes=(template_pre_frame_live_temporary_bytes(lane)
                    + primary_qualification.work.retained_byte_bound),
                registration_stage=lane.photo_frame_registration_stage,
                separator_rails=lane.measurement_work.native_separator_rail_stage)
            from .native_photo_material_membership import apply_photo_material_membership
            photo_frame_cross=apply_photo_material_membership(photo_frame_cross,lane.measurement_sets,field)
            from .native_scoped_texture_stage import apply_scoped_photo_texture
            photo_frame_cross = apply_scoped_photo_texture(photo_frame_cross, lane, field, content)
            from .native_photo_exterior_stage import apply_scoped_photo_exterior
            photo_frame_cross = apply_scoped_photo_exterior(photo_frame_cross, lane.measurement_sets, field, content)
            if photo_frame_cross is not None and photo_frame_cross.complete:
                from .native_terminal_stock_protection import terminal_stock_protections

                frame_output_inputs = dict(phase=lane.phase_competition, source_geometry=cross_recovery_source or geometry,
                    lane=lane.lane, layout=layout, width_authority_px=lane.width_authority_px,
                    height_authority_px=lane.height_authority_px, outer_placement=best,
                    source_output_count=resolved.output_slot_count,
                    terminal_stock_protections=terminal_stock_protections(lane.phase_input.source_domain))
                from .native_stock_front_stage import (
                    SourceStockFrontMeasurement, build_scoped_stock_front, stock_front_applicable, stock_front_width_limits,
                )
                bands, polarity = lane.phase_input.separator_bands, lane.sequence_polarity_views
                if stock_front_applicable(photo_frame_cross, polarity, bands, content):
                    from ...run_local_identity import source_identity_scope

                    with source_identity_scope():
                        preview = build_photo_frame_common_output(photo_frame_cross, **frame_output_inputs)
                    width_limited = stock_front_width_limits(preview.common_output, photo_frame_cross)
                    del preview
                    photo_frame_cross = build_scoped_stock_front(photo_frame_cross, lane.measurement_sets,
                        polarity, bands, field.source_id, content, width_limited, SourceStockFrontMeasurement(field))
                from .native_support_connections import native_support_connection_budget, prepare_native_support_connections
                support_connections = prepare_native_support_connections(field, lane, photo_frame_cross,
                    additional_retained_temporary_bytes=primary_qualification.work.retained_byte_bound)
                exterior_budget = native_support_connection_budget(lane, photo_frame_cross,
                    additional_retained_temporary_bytes=primary_qualification.work.retained_byte_bound)
                exterior_remaining = exterior_budget.maximum_value_visits - (
                    0 if support_connections is None else support_connections.work.source_visit_bound)
                exterior_retained = exterior_budget.prior_retained_byte_bound + (
                    0 if support_connections is None else support_connections.work.retained_bytes)
                from .native_frame_contact_stage import measure_native_frame_contacts
                from .native_support_connections import NativeSupportConnectionBudget

                contact_stage = measure_native_frame_contacts(field, lane, photo_frame_cross,
                    NativeSupportConnectionBudget(max(0, exterior_remaining),
                        exterior_budget.maximum_temporary_bytes, exterior_retained))
                from .native_exterior_cross_support import observe_exterior_cross
                def observe_frame_exterior(width_axis, _ordinal, _anchor, request, *, prior=None):
                    pixels = field.source_rgb if width_axis == BoundaryAxis.X else field.source_rgb.transpose(1, 0, 2)
                    return observe_exterior_cross(pixels, request, prior=prior)

                photo_frame_output_attempt=build_photo_frame_common_output(photo_frame_cross, **frame_output_inputs,
                    support_connection_evidence=support_connections, exterior_source_id=field.source_id,
                    exterior_observe=observe_frame_exterior,
                    exterior_value_visit_bound=max(0, exterior_remaining),
                    exterior_prior_retained_bytes=exterior_retained, partial_contact_stage=contact_stage,
                    native_stock_partition=lane.native_stock_partition,
                    contact_separator_reads=lane.native_contact_separator_reads,
                    divider_ordinals=lane.native_divider_ordinals)
                common_h_output=photo_frame_output_attempt.common_output
                common_h_authority=photo_frame_output_attempt.authority
        if global_common_size_recovery_required(lane,common_h_output,common_h_authority,
                source_output_count=resolved.output_slot_count):
            # Cache the ordinary independent Review before metrology so its
            # retained allocation is reserved once. It grants no authority.
            independent=build_independent_phase_review(lane,
                producer_stage=IndependentPhaseReviewProducerStage.BEFORE_GLOBAL_SIZE_RECOVERY,
                cross_runner_requested=False)
            early_independent_reviews[lane.lane.domain.lane_id]=independent
            global_size_recovery,common_h_output=recover_global_common_size(
                lane,common_h_output,common_h_authority,source_output_count=resolved.output_slot_count,
                retained_review_bytes=(0 if independent is None else independent.peak_temporary_bytes)
                    + primary_qualification.work.retained_byte_bound)
        if (len(prepared) == 1 and common_h_output is None and global_size_recovery is None
                and photo_frame_output_attempt is None):
            from .template_current_output import (
                qualify_optical_compartments, qualify_scanner_stock_partition, qualify_scoped_optical_compartments,
            )

            primary_qualification = qualify_scoped_optical_compartments(lane, primary_qualification, photo_frame_cross,
                                                                        field, content)
            if primary_qualification.state != EvidenceState.SUPPORTED:
                primary_qualification = qualify_optical_compartments(lane, primary_qualification, photo_frame_cross, field, content)
            primary_qualification = qualify_scanner_stock_partition(lane, primary_qualification,
                photo_frame_cross, field, content, proposal, best, source_reconciliation)
            proof = primary_qualification.evidence
            if proof is not None and (proof.optical_original_outputs
                    or primary_qualification.scanner_stock_attempt is not None and proof.raster_axis_coverage is not None):
                proposal = replace(proposal, output_footprints=proof.outputs, direct_use_budget_assessments=proof.budgets,
                    acceptability_features=build_placement_acceptability_features(best, proof.outputs, proof.budgets))
        complete = None
        complete_live = None
        common_phase_output = None
        from .template_strip_output import strip_review_only
        compartments = phase_output_ordinal_source(lane.native_aperture_compartments, lane.native_divider_ordinals,
                                                   lane.guarded_raster_ordinals)
        if (len(prepared) == 1 and (lane.guarded_raster_ordinals is not None or compartments is not None)
                and (common_h_output is None or strip_review_only(compartments, common_h_output, common_h_authority))
                and lane.phase_competition.runner_up is not None
                and lane.phase_competition.status not in {PhaseFitStatus.RESOLVED, PhaseFitStatus.BOUND_EXCEEDED}
                and lane.cross_competition.status != CrossFitStatus.BOUND_EXCEEDED):
            complete_live = (current_output_parent_live_temporary_bytes(lane)
                + primary_qualification.pre_complete_phase_retained_byte_bound
                + photo_frame_post_gate_retained_byte_bound(photo_frame_cross, photo_frame_output_attempt))
            complete = build_complete_phase_output(lane, retained_review_bytes=complete_live,
                native_measurement_parent=photo_frame_cross, source_output_count=resolved.output_slot_count)
            from .template_guarded_phase_output import recover_guarded_phase_output

            complete = recover_guarded_phase_output(lane, complete, complete_live)
            common_phase_output = select_proven_phase_output(complete, compartments)
        owner = common_phase_output or common_h_output or proposal
        plans.append(None if owner is None or not owner.output_footprints else owner.composition)
        if owner is not None:
            physical_rows.extend(owner.output_footprints)
        pending.append((lane, content, best, runner, cross_runner, family_proposal,
            proposal, alternatives, proposal_output_evaluations, primary_qualification,
            common_h_output, common_h_authority, common_phase_output, photo_frame_cross,
            photo_frame_output_attempt, global_size_recovery, complete, complete_live,
            0 if members is None else len(members[0])))

    # Both lanes must see the actual shared dimensions before either veto.
    joint_plan = None
    terminal_plan = None
    raster_exterior = None
    if (len(plans) > 1 and shared_geometry is not None and all(plans)
            and all(w.fixed_size == shared_geometry.fixed_output_size for plan in plans for w in plan.windows)):
        from .direct_composition import compose_source
        joint_plan = compose_source(tuple(physical_rows), max(plan.inferred_cycle_px for plan in plans))
    for inputs, plan in zip(pending, plans, strict=True):
        (lane, content, best, runner, cross_runner, family_proposal,
            proposal, alternatives, proposal_output_evaluations, primary_qualification,
            common_h_output, common_h_authority, common_phase_output, photo_frame_cross,
            photo_frame_output_attempt, global_size_recovery, complete, complete_live, member_count) = inputs
        target = common_phase_output or common_h_output or best
        if (len(prepared) == 1 and common_phase_output is None and target is not None
                and lane.phase_competition.status == PhaseFitStatus.RESOLVED and plan is not None):
            from .native_terminal_balance import balance_registered_ends

            balanced = balance_registered_ends(plan, tuple(physical_rows), lane)
            if balanced is not plan:
                terminal_plan = joint_plan = balanced
        if (len(prepared) == 1 and joint_plan is None and common_phase_output is None
                and common_h_output is not None and plan is not None):
            from .inferred_contact import registered_contacts

            joint_plan = common_h_output.delivery_composition(registered_contacts(lane))
        global_pair = (common_h_output is not None and common_phase_output is None
            and common_h_authority is not None and common_h_authority.state == EvidenceState.SUPPORTED
            and lane.phase_competition.status == PhaseFitStatus.RESOLVED
            and photo_frame_cross is None and complete is None and terminal_plan is None)
        if (len(prepared) == 1 and target is not None and primary_qualification is not None
                and (joint_plan is None and common_h_output is None or global_pair)
                and photo_frame_output_attempt is None and global_size_recovery is None and plan is not None):
            from .native_raster_exterior import compose_raster_material, measure_raster_exterior
            from .native_registered_margin import primary_exterior_parent

            rows = tuple(physical_rows)
            parent = joint_plan if global_pair else plan
            native = (primary_exterior_parent(primary_qualification.evidence, lane.native_optical_ordinals,
                                              lane.optical_stock_topology, lane.native_divider_ordinals)
                      if isinstance(target, FormatPlacement)
                      and lane.phase_competition.status == PhaseFitStatus.RESOLVED
                      and primary_qualification.state == EvidenceState.SUPPORTED else None)
            raster_exterior = measure_raster_exterior(parent, rows, lane, field.source_rgb,
                primary_qualification, photo_frame_cross, complete, complete_live,
                phase=common_phase_output, common=common_h_output, native=native)
            if raster_exterior is not None:
                joint_plan = compose_raster_material(parent, rows, raster_exterior,
                    lane.source_scan_geometry.scale_authority.height_axis_px_per_mm.maximum,
                    phase=common_phase_output, common=common_h_output, native=native)
        if len(prepared) == 1 and joint_plan is None and common_phase_output is not None:
            joint_plan = common_phase_output.delivery_composition
        if (len(prepared) == 1 and joint_plan is None and isinstance(target, FormatPlacement)
                and plan is not None and lane.phase_competition.status == PhaseFitStatus.RESOLVED
                and primary_qualification.state == EvidenceState.SUPPORTED):
            from .measured_transport import measured_transport_windows

            joint_plan = measured_transport_windows(target, plan, primary_rows=tuple(physical_rows))
        if (len(prepared) == 1 and common_phase_output is None and raster_exterior is None
                and joint_plan is not None and (common_h_output is not None
                    or primary_qualification is not None and primary_qualification.state == EvidenceState.SUPPORTED)):
            from .aperture_height_margin import measured_height_windows

            joint_plan = measured_height_windows(target, physical_rows, joint_plan)
        target_outputs = (() if plan is None else plan.windows) if joint_plan is None else tuple(
            w for w in joint_plan.windows if w.lane_id == lane.lane.domain.lane_id)
        proof = primary_qualification.evidence
        independent_cross_coverage = proof is not None and proof.covers_unresolved_cross
        content_assessment = (
            None if target is None or len(target_outputs) != target.output_slot_count
            or common_phase_output is None and (lane.phase_competition.status != PhaseFitStatus.RESOLVED
                or common_h_output is None and lane.cross_competition.status != CrossFitStatus.RESOLVED
                    and not independent_cross_coverage)
            or (common_phase_output is None and common_h_authority is not None
                and common_h_authority.state != EvidenceState.SUPPORTED)
            else content_veto_assessment(
                target, tuple(item.required_source_footprint for item in target_outputs),
                build_content_topology_index(content, layout=layout),
                primary_qualification=primary_qualification, resolved_slot_count=resolved_slot_count,
                joint_plan=joint_plan,
            )
        )
        competition = select_lane_template_placement(
            lane_id=lane.lane.domain.lane_id, best=best, runner_up=runner,
            phase=lane.phase_competition, cross=lane.cross_competition,
            content_assessment=content_assessment, common_h_output=common_h_output,
            common_h_authority=common_h_authority,
            common_phase_output=common_phase_output,
            primary_output_qualification=primary_qualification,
        )
        if any(not work.qualification_complete for work in lane.measurement_work.aggregate_edge_work) or any(
            item.broad_material_association is not None
            and item.broad_material_association.state == BroadAssociationState.BOUND_EXCEEDED
            for item in lane.measurement_sets
        ):
            competition = withhold_lane_winner(
                competition, failure=failure_fact(GateGap.PRODUCER_BOUND_EXCEEDED),
            )
        if (competition.state == EvidenceState.SUPPORTED and common_h_output is None and common_phase_output is None
                and proposal is not None and proposal.state == TemplateProposalState.UNAVAILABLE):
            assert proposal.failure is not None
            competition = withhold_lane_winner(competition, failure=proposal.failure)
        if cross_runner is not None or family_proposal is not None:
            competition = replace(
                competition, placements=(*competition.placements,
                    *(p for p in (cross_runner, family_proposal) if p is not None)),
                cross_runner_proposal_placement_id=None if cross_runner is None else cross_runner.placement_id,
                conditional_proposal_placement_id=None if family_proposal is None else family_proposal.placement_id,
            )
        if (len(prepared) == 1 and competition.selected_placement_id is None and common_h_output is not None
                and global_size_recovery is None and lane.phase_competition.status == PhaseFitStatus.AMBIGUOUS):
            from .native_inferred_rim import review_inferred_rim

            primary_qualification, proposal = review_inferred_rim(primary_qualification, proposal, common_h_output,
                photo_frame_output_attempt, lane.measurement_sets, field.source_id,
                phase_bytes=0 if complete is None else complete.peak_temporary_bytes)
        elif (len(prepared) == 1 and competition.selected_placement_id is None and common_h_output is None
                and common_phase_output is None and global_size_recovery is None
                and lane.phase_competition.status == PhaseFitStatus.AMBIGUOUS):
            from .native_leader_review import review_leading_sequence

            primary_qualification, proposal = review_leading_sequence(primary_qualification, proposal, best,
                lane, photo_frame_cross, photo_frame_output_attempt, field.source_id,
                phase_bytes=0 if complete is None else complete.peak_temporary_bytes)
        if (len(prepared) == 1 and competition.selected_placement_id is None
                and common_phase_output is None and global_size_recovery is None
                and lane.phase_competition.status == PhaseFitStatus.AMBIGUOUS):
            from .review_long_window import review_long_windows

            primary_qualification, proposal = review_long_windows(primary_qualification, proposal, best,
                runner, alternatives, photo_frame_cross, photo_frame_output_attempt,
                phase_bytes=0 if complete is None else complete.peak_temporary_bytes)
        if proposal is None:
            proposal = TemplatePlacementProposal(
                lane_id=lane.lane.domain.lane_id, state=TemplateProposalState.UNAVAILABLE,
                placement_id=None, output_footprints=(), direct_use_budget_assessments=(),
                acceptability_features=None,
                failure=competition.failure or failure_fact(GateGap.COMPLETE_PLACEMENT_UNAVAILABLE),
            )
        provisional.append(
            _ProvisionalLanePlacement(
                content_assessment, competition, proposal, tuple(alternatives),
                proposal_output_evaluations,
                (photo_frame_output_attempt.composition_attempt_count if photo_frame_output_attempt is not None
                 else member_count),
                primary_qualification,
                photo_frame_cross,photo_frame_output_attempt,
                global_size_recovery, complete, complete_live,
            )
        )

    lane_proposals = tuple(
        source_lane_proposal(
            item.proposal, item.alternatives,
            runner_id=item.competition.runner_up_placement_id,
            review_divider=(lane.native_divider_ordinals if item.competition.selected_placement_id is None
                and lane.phase_competition.status == PhaseFitStatus.AMBIGUOUS else None),
        )
        for lane, item in zip(prepared, provisional, strict=True)
    )
    source_proposal_failure = next(
        (
            item.failure
            for item in lane_proposals
            if item.state != TemplateProposalState.GENERATED
        ),
        None,
    )
    source_proposal = TemplateSourceProposal(
        lane_ids=lane_ids,
        placement_ids=tuple(
            item.placement_id
            if item.state == TemplateProposalState.GENERATED
            else None
            for item in lane_proposals
        ),
        state=(
            TemplateProposalState.GENERATED
            if source_proposal_failure is None and shared_geometry is not None
            else TemplateProposalState.UNAVAILABLE
        ),
        failure=(
            None
            if source_proposal_failure is None and shared_geometry is not None
            else source_proposal_failure
            or failure_fact(GateGap.SHARED_AUTHORITY_UNAVAILABLE)
        ),
    )

    output_geometry=shared_geometry
    if len(provisional)==1 and provisional[0].competition.selected_output is not None:
        output_geometry=provisional[0].competition.selected_output.source_scan_geometry
    source_selection = select_template_source(
        tuple(item.competition for item in provisional),
        lane_ids=lane_ids,
        shared_scan_geometry=output_geometry,
    )
    if source_selection.state != EvidenceState.SUPPORTED:
        failure = source_selection.failure
        if failure is None:
            raise ValueError("unresolved source selection requires a typed failure")
        competitions = tuple(
            withhold_lane_winner(item.competition, failure=failure)
            for item in provisional
        )
        source_selection = TemplateSourceSelection(
            lane_ids,
            tuple(None for _lane in lanes),
            None,
            EvidenceState.UNAVAILABLE,
            failure,
            tuple(item.runner_up_placement_id for item in competitions),
        )
    else:
        competitions = tuple(item.competition for item in provisional)

    reconstructions: list[TemplateLaneReconstruction] = []
    for lane, source_lane, values, competition in zip(
        prepared, lanes, provisional, competitions, strict=True
    ):
        selected = (
            competition.selected_output
            if source_selection.state == EvidenceState.SUPPORTED
            else None
        )
        output_footprints = ()
        if selected is not None:
            output_footprints = (
                selected.output_footprints if isinstance(selected, (CommonHOutput, CommonPhaseOutput))
                else values.proposal.output_footprints
            )
        budgets = (
            selected.direct_use_budget_assessments if isinstance(selected, (CommonHOutput, CommonPhaseOutput))
            else values.proposal.direct_use_budget_assessments if selected is not None else ()
        )
        nominal_grid_authority = assess_calibrated_nominal_grid_authority(
            None if isinstance(selected, CommonPhaseOutput) else lane.phase_competition.calibrated_nominal_grid_evidence,
            placement_id=(
                None if selected is None else selected.placement_id
            ),
            output_geometry_ids=tuple(
                item.geometry_id for item in output_footprints
            ),
        )
        enclosing_support_aperture_authority = (
            not_applicable_enclosing_support_aperture_authority()
            if selected is None
            else selected.enclosing_support_aperture_authority
        )
        holder_fill = (
            None
            if selected is None
            else assess_holder_fill_state(
                selected.photo_group_outer if isinstance(selected, CommonPhaseOutput)
                else photo_group_outer_from_selected_placement(selected),
                LaneLongAxisAuthority.from_box(
                    selected.lane_id,
                    selected.width_axis,
                    source_lane_box(source_lane, layout),
                ),
            )
        )
        bound_exceeded = (
            lane.phase_competition.status == PhaseFitStatus.BOUND_EXCEEDED
            or lane.cross_competition.status == CrossFitStatus.BOUND_EXCEEDED
            or any(work.bound_exceeded for work in lane.measurement_work.aggregate_edge_work)
        )
        content_assessment = values.content_assessment
        reconstructions.append(
            TemplateLaneReconstruction(
                lane_id=lane.lane.domain.lane_id,
                prepared=lane,
                placement_competition=competition,
                placement_proposal=values.proposal,
                alternative_placement_proposals=values.alternatives,
                selected_placement=selected,
                output_footprints=output_footprints,
                calibrated_nominal_grid_authority=nominal_grid_authority,
                enclosing_support_aperture_authority=(
                    enclosing_support_aperture_authority
                ),
                direct_use_budget_assessments=budgets,
                holder_fill_assessment=holder_fill,
                content_veto_facts=(
                    () if content_assessment is None else content_assessment.facts
                ),
                preceding_content=None if content_assessment is None else content_assessment.preceding_content,
                terminal_composition=terminal_plan if selected is not None else None,
                raster_exterior=raster_exterior,
                work=TemplatePlacementWorkReceipt(
                    placement_evaluation_count=len(competition.placements),
                    boundary_evaluation_count=sum(
                        4 * len(item.frames) for item in competition.placements
                    ),
                    content_evaluation_count=int(content_assessment is not None),
                    proposal_projection_count=len(competition.placements),
                    proposal_output_evaluation_count=values.proposal_output_evaluation_count,
                    proposal_budget_evaluation_count=sum(
                        len(item.direct_use_budget_assessments)
                        for item in (values.proposal, *values.alternatives)
                    ),
                    placement_feature_evaluation_count=sum(
                        len(item.acceptability_features.values)
                        for item in (values.proposal, *values.alternatives)
                        if item.acceptability_features is not None
                    ),
                    peak_temporary_bytes=max(template_placement_peak_temporary_bytes(
                        lane,values.photo_frame_cross,values.photo_frame_output_attempt,
                        values.primary_output_qualification),
                        0 if raster_exterior is None else raster_exterior.peak_bytes,
                        0 if competition.common_h_output is None
                             or competition.common_h_output.exterior_cross_stage is None else
                             competition.common_h_output.exterior_cross_stage.source_peak_byte_bound,
                        0 if values.global_common_size_recovery is None else values.global_common_size_recovery.peak_temporary_bytes,
                        0 if values.complete_phase_output is None else
                            values.complete_phase_live_bytes + values.complete_phase_output.peak_temporary_bytes),
                    bound_exceeded=bound_exceeded,
                    common_h_composition_count=values.common_h_composition_count,
                    primary_output_qualification_work=values.primary_output_qualification.work,
                ),
                primary_output_qualification=values.primary_output_qualification,
                photo_frame_cross=values.photo_frame_cross,photo_frame_output_attempt=values.photo_frame_output_attempt,
                global_common_size_recovery=values.global_common_size_recovery,
                complete_phase_output=values.complete_phase_output,
                complete_phase_live_bytes=values.complete_phase_live_bytes,
            )
        )
    reconstructed = tuple(reconstructions)
    gate = build_template_gate(
        resolved,
        reconstructed,
        source_selection,
    )
    # Independent Review proposals remain available in every run. Development
    # detail only adds a complete replay where production did not require it.
    from .source_native_size_review import build_source_native_size_review
    from .native_member_review import build_native_member_review_from_parents
    from .fixed_window_center_context import build_fixed_window_center_review_from_parents

    evidence_lanes = []
    for lane in reconstructed:
        independent = (early_independent_reviews[lane.lane_id] if lane.lane_id in early_independent_reviews
                       else build_independent_phase_review(lane.prepared,
                           producer_stage=IndependentPhaseReviewProducerStage.AFTER_GATE,
                           cross_runner_requested=True,
                           cross_runner_budget=IndependentPhaseCrossRunnerBudget(
                               independent_phase_review_late_parent_byte_bound(lane),
                               lane.prepared.measurement_plan.pixel_bounds.max_peak_temporary_bytes)))
        retained = (0 if independent is None else independent.peak_temporary_bytes)
        independent_source_peak = (retained if independent is None or independent.cross_runner_budget is None
            else independent.cross_runner_budget.prior_peak_temporary_bytes + retained)
        retained += (0 if lane.global_common_size_recovery is None else
                     lane.global_common_size_recovery.own_retained_byte_bound)
        sized=build_source_native_size_review(lane,source_output_count=resolved.output_slot_count,
            retained_review_bytes=retained,
            independent_review_count=0 if independent is None else len(independent.reviews))
        sized_peak=0 if sized is None else sized.peak_temporary_bytes
        retained += 0 if sized is None else sized.own_retained_byte_bound
        retained += photo_frame_post_gate_retained_byte_bound(lane.photo_frame_cross,lane.photo_frame_output_attempt)
        members = build_native_member_review_from_parents(lane, source_output_count=resolved.output_slot_count,
            independent=independent, sized=sized)
        member_peak = 0 if members is None else members.peak_temporary_bytes
        retained += 0 if members is None else members.own_retained_byte_bound
        retained += current_output_retained_byte_bound(lane.prepared, lane.primary_output_qualification)
        centered = build_fixed_window_center_review_from_parents(lane,
            source_output_count=resolved.output_slot_count, independent=independent, sized=sized, members=members)
        centered_peak = 0 if centered is None else centered.peak_temporary_bytes
        retained += 0 if centered is None else centered.own_retained_byte_bound
        complete = lane.complete_phase_output
        if complete is None and complete_phase_validation_requested:
            complete = build_complete_phase_output(lane.prepared, retained_review_bytes=retained,
                    native_measurement_parent=lane.photo_frame_cross, source_output_count=resolved.output_slot_count,
                    native_output_parent=lane.photo_frame_output_attempt)
        complete_peak = 0 if complete is None or lane.complete_phase_live_bytes is not None else complete.peak_temporary_bytes
        evidence_lanes.append(replace(lane, independent_phase_review=independent, source_native_size_review=sized,
            native_member_review=members,
            fixed_window_center_review=centered,
            complete_phase_output=complete, work=replace(lane.work,
                peak_temporary_bytes=max(lane.work.peak_temporary_bytes,independent_source_peak,sized_peak,member_peak,
                    centered_peak,retained + complete_peak))))
    reconstructed = tuple(evidence_lanes)
    return PhotoGeometryDetectionResult(
        resolved_output_slots=resolved,
        lane_reconstructions=reconstructed,
        source_placement_proposal=source_proposal,
        source_placement_selection=source_selection,
        output_slot_identities=_output_identities(
            lanes, resolved.lane_output_slot_counts
        ),
        assessment_facts=gate,
        complete_phase_validation_requested=complete_phase_validation_requested,
    )
