"""Derive CandidateGate facts from bounded template reconstruction."""

from __future__ import annotations
from .broad_material_association import BroadAssociationState

from ...domain import EvidenceState
from ..gate_checks import (
    DetectionFailureFact,
    GateGap,
    TypedAssessment,
    failure_fact,
)
from .output_model import ResolvedOutputSlots
from .template_cross_model import CrossFitStatus
from .template_holder_fill import HolderFillState
from .template_phase_model import PhaseFailureKind, PhaseFitStatus
from .template_runtime_model import TemplateLaneReconstruction, TemplateSourceSelection
from .sequence_polarity_model import SequencePolarityState
from .template_common_output import CommonHOutput
from .template_phase_output import CommonPhaseOutput
from .aggregate_edge_work import validate_aggregate_edge_work_stages


def _aggregate_complete(works):
    try:
        validate_aggregate_edge_work_stages(works)
    except (TypeError, ValueError):
        return False
    return all(work.qualification_complete for work in works)


def supported() -> TypedAssessment:
    return TypedAssessment(EvidenceState.SUPPORTED, None)


def unavailable(
    gap: GateGap,
    failure: DetectionFailureFact | None = None,
) -> TypedAssessment:
    return TypedAssessment(EvidenceState.UNAVAILABLE, gap, failure)


def contradicted(
    gap: GateGap,
    failure: DetectionFailureFact | None = None,
) -> TypedAssessment:
    return TypedAssessment(EvidenceState.CONTRADICTED, gap, failure)


def build_template_gate(
    resolved: ResolvedOutputSlots,
    reconstructions: tuple[TemplateLaneReconstruction, ...],
    source_selection: TemplateSourceSelection,
) -> dict[str, TypedAssessment]:
    if not reconstructions:
        raise ValueError("template gate requires every reconstructed lane")
    measurement_complete = all(
        lane.prepared.measurement_work.completed_query_count
        == lane.prepared.measurement_work.measurement_query_count
        for lane in reconstructions
    )
    bounds_valid = all(
        not lane.work.bound_exceeded
        and (lane.prepared.sequence_polarity_views is None
             or lane.prepared.sequence_polarity_views.work.state != SequencePolarityState.BOUND_EXCEEDED)
        and not any(work.bound_exceeded for work in lane.prepared.measurement_work.aggregate_edge_work)
        and all(
            item.broad_material_association is None
            or item.broad_material_association.state == BroadAssociationState.COMPLETE
            for item in lane.prepared.measurement_sets
        )
        and lane.prepared.phase_competition.status
        != PhaseFitStatus.BOUND_EXCEEDED
        and lane.prepared.cross_competition.status
        != CrossFitStatus.BOUND_EXCEEDED
        for lane in reconstructions
    )
    native_views_complete = all(
        lane.prepared.sequence_polarity_views is None
        or lane.prepared.sequence_polarity_views.qualification_complete
        for lane in reconstructions)
    aggregate_complete = all(_aggregate_complete(lane.prepared.measurement_work.aggregate_edge_work)
                             for lane in reconstructions)
    complete = all(lane.placement_competition.placements or isinstance(lane.selected_placement, CommonPhaseOutput)
                   for lane in reconstructions)
    content_rejected = any(lane.content_veto_facts for lane in reconstructions)
    selected = source_selection.state == EvidenceState.SUPPORTED
    fill_states = tuple(
        lane.holder_fill_assessment.state
        for lane in reconstructions
        if lane.holder_fill_assessment is not None
    )
    if not selected or len(fill_states) != len(reconstructions):
        dual_fill_fact = unavailable(GateGap.DUAL_LANE_FILL_UNRESOLVED)
    elif len(reconstructions) == 1:
        dual_fill_fact = supported()
    elif any(state == HolderFillState.NOT_FILLED for state in fill_states):
        dual_fill_fact = contradicted(GateGap.DUAL_LANE_NOT_FILLED)
    elif any(state == HolderFillState.UNRESOLVED for state in fill_states):
        dual_fill_fact = unavailable(GateGap.DUAL_LANE_FILL_UNRESOLVED)
    else:
        dual_fill_fact = supported()
    local_phase_failure = next(
        (
            lane.prepared.phase_competition
            for lane in reconstructions
            if not isinstance(lane.selected_placement, CommonPhaseOutput) and lane.prepared.phase_competition.failure_kind
            in {
                PhaseFailureKind.ADJACENCY_RELATION_AMBIGUOUS,
                PhaseFailureKind.ADJACENCY_CONTINUITY_UNRESOLVED,
                PhaseFailureKind.ADJACENCY_TOPOLOGY_AMBIGUOUS,
                PhaseFailureKind.ADJACENCY_TOPOLOGY_UNRESOLVED,
            }
        ),
        None,
    )
    adjacency_relation_unresolved = local_phase_failure is not None
    adjacency_relation_failure = (
        None
        if local_phase_failure is None
        else failure_fact(
            (
                GateGap.ADJACENCY_TOPOLOGY_UNRESOLVED
                if local_phase_failure.failure_kind
                in {
                    PhaseFailureKind.ADJACENCY_TOPOLOGY_AMBIGUOUS,
                    PhaseFailureKind.ADJACENCY_TOPOLOGY_UNRESOLVED,
                }
                else GateGap.ADJACENCY_CONTINUITY_UNRESOLVED
                if local_phase_failure.failure_kind
                == PhaseFailureKind.ADJACENCY_CONTINUITY_UNRESOLVED
                else GateGap.ADJACENCY_RELATION_UNRESOLVED
            ),
            detail=(
                local_phase_failure.ambiguity_reason
                or local_phase_failure.failure_kind.value
            ),
        )
    )
    output_count = sum(len(lane.output_footprints) for lane in reconstructions)
    output_complete = selected and output_count == resolved.output_slot_count
    from .direct_composition import compose_selected

    composition = compose_selected(reconstructions) if output_complete else None
    original = tuple(o for lane in reconstructions for o in lane.output_footprints)
    final = () if composition is None else composition.windows
    unsafe_saturations = tuple(fact for output in (*original, *final)
                               for fact in output.saturation_facts if not fact.source_boundary)
    output_safe = output_complete and not unsafe_saturations
    # A provisional selected placement is still subject to CandidateGate.
    # Complete common outputs retain their own complete-member authority;
    # an ordinary primary must carry its actually produced geometry proof.
    current_geometry_missing = next((lane for lane in reconstructions
        if lane.selected_placement is not None and not isinstance(lane.selected_placement, (CommonHOutput, CommonPhaseOutput))
        and (lane.primary_output_qualification is None
             or lane.primary_output_qualification.geometry_state != EvidenceState.SUPPORTED)), None)
    current_geometry_failure = None if current_geometry_missing is None else failure_fact(
        GateGap.CURRENT_OUTPUT_GEOMETRY_UNAVAILABLE,
        detail=('current primary lacks its independent geometry evidence'
            if current_geometry_missing.primary_output_qualification is None else
            current_geometry_missing.primary_output_qualification.detail
            or 'current primary geometry remains unqualified'))
    output_failure = (
        None
        if not unsafe_saturations
        else failure_fact(
            GateGap.OUTPUT_FOOTPRINT_UNAVAILABLE,
            detail=";".join(dict.fromkeys(
                f"{fact.authority_side.value}:{fact.kind.value}"
                for fact in unsafe_saturations
            )),
        )
    )
    budgets = tuple(
        item
        for lane in reconstructions
        for item in lane.direct_use_budget_assessments
    )
    budget_fact = (
        contradicted(GateGap.DIRECT_USE_BUDGET_EXCEEDED)
        if any(item.state == EvidenceState.CONTRADICTED for item in budgets)
        or composition is not None and not composition.supported
        else supported()
        if output_complete and composition is not None
        and len(budgets) == resolved.output_slot_count
        and all(item.state == EvidenceState.SUPPORTED for item in budgets)
        else unavailable(GateGap.DIRECT_USE_BUDGET_UNAVAILABLE)
    )
    nominal_authorities = tuple(
        lane.calibrated_nominal_grid_authority for lane in reconstructions
    )
    nominal_grid_fact = (
        contradicted(GateGap.CALIBRATED_NOMINAL_GRID_AUTHORITY_UNAVAILABLE)
        if any(
            item.state == EvidenceState.CONTRADICTED
            for item in nominal_authorities
        )
        else unavailable(GateGap.CALIBRATED_NOMINAL_GRID_AUTHORITY_UNAVAILABLE)
        if any(
            item.state == EvidenceState.UNAVAILABLE
            for item in nominal_authorities
        )
        else supported()
    )
    support_aperture_authorities = tuple(
        lane.enclosing_support_aperture_authority
        for lane in reconstructions
    )
    support_aperture_conflict = next(
        (
            item
            for item in support_aperture_authorities
            if item.state == EvidenceState.CONTRADICTED
        ),
        None,
    )
    support_aperture_fact = (
        contradicted(
            GateGap.ENCLOSING_SUPPORT_APERTURE_CONFLICT,
            failure_fact(
                GateGap.ENCLOSING_SUPPORT_APERTURE_CONFLICT,
                detail=(
                    support_aperture_conflict.failure_detail
                    or GateGap.ENCLOSING_SUPPORT_APERTURE_CONFLICT.value
                ),
            ),
        )
        if support_aperture_conflict is not None
        else supported()
    )
    selection_failure = source_selection.failure
    selection_gap = (
        selection_failure.gap
        if selection_failure is not None
        else GateGap.PLACEMENT_UNRESOLVED
        if complete
        else GateGap.COMPLETE_PLACEMENT_UNAVAILABLE
    )
    facts = {
        "scan_canvas_authority": supported(),
        "output_slot_count": supported(),
        "observation_completeness": (
            supported()
            if measurement_complete and bounds_valid and native_views_complete and aggregate_complete
            else contradicted(GateGap.PRODUCER_BOUND_EXCEEDED)
            if not measurement_complete or not bounds_valid
            else unavailable(GateGap.DIRECT_ROLE_BINDING_AUTHORITY_UNAVAILABLE)
        ),
        "source_scan_geometry": supported(),
        "complete_placement": (
            supported()
            if complete
            else unavailable(
                selection_gap,
                selection_failure,
            )
        ),
        "producer_coverage": (
            supported()
            if bounds_valid and aggregate_complete
            else contradicted(GateGap.PRODUCER_BOUND_EXCEEDED)
            if not bounds_valid
            else unavailable(GateGap.DIRECT_ROLE_BINDING_AUTHORITY_UNAVAILABLE)
        ),
        "adjacency_relation_authority": (
            unavailable(
                adjacency_relation_failure.gap,
                adjacency_relation_failure,
            )
            if adjacency_relation_unresolved
            else supported()
        ),
        "content_protection": (
            contradicted(GateGap.CONTENT_VETO_REJECTED)
            if content_rejected
            else supported()
        ),
        "selected_placement": (
            supported()
            if selected
            else unavailable(selection_gap, selection_failure)
        ),
        "dual_lane_fill": dual_fill_fact,
        "source_lane_authority": supported(),
        "selected_output_footprint": (
            supported()
            if output_safe and current_geometry_missing is None
            else unavailable(GateGap.CURRENT_OUTPUT_GEOMETRY_UNAVAILABLE, current_geometry_failure)
            if output_safe and current_geometry_missing is not None
            else contradicted(
                GateGap.OUTPUT_FOOTPRINT_UNAVAILABLE,
                output_failure,
            )
            if output_complete
            else unavailable(GateGap.OUTPUT_FOOTPRINT_UNAVAILABLE)
        ),
        "calibrated_nominal_grid_authority": nominal_grid_fact,
        "enclosing_support_aperture_consistency": (
            support_aperture_fact
        ),
        "direct_use_budget": budget_fact,
    }
    return facts
