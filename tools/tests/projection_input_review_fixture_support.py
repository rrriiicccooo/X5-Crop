"""Small typed fixtures for projection-input Review contract tests."""

from __future__ import annotations

from dataclasses import replace

from tools.tests.template_test_support import placement_sequence, placement_template
from x5crop.detection.photo_geometry.model import BoundaryRole, BoundaryAxis
from x5crop.detection.photo_geometry.template_direct_role_authority import (
    DirectRoleAuthorityBasis,
    DirectRoleAuthorityFact,
    DirectRoleBindingAuthority,
)
from x5crop.detection.photo_geometry.template_model import (
    SequenceBindingUse,
    SequenceFit,
    TemplateSearchReceipt,
    TemplateSpec,
)
from x5crop.detection.photo_geometry.template_phase_membership import (
    PhaseCompetitionMember,
    PhaseCompetitionScope,
    build_phase_competition_scope,
)
from x5crop.detection.photo_geometry.template_phase_model import (
    PhaseCandidateAuthorityProjection,
    PhaseCandidateProjectedBinding,
    PhaseCandidateProjectionBasis,
    PhaseCandidateProjectionOutcome,
)
from x5crop.detection.photo_geometry.template_source_domain import PhaseSourceDomain
from x5crop.domain import Box, EvidenceState, FiniteInterval, ObservationId, WorkspaceExtent


def review_template(count: int = 3, *, template_id: str = "projection-input-test") -> TemplateSpec:
    """Return a normal compiled template with a caller-controlled identity."""

    return replace(placement_template(count), template_id=template_id)


def review_source_domain(*, lane_id: str = "lane:projection-input") -> PhaseSourceDomain:
    """Return a complete source-domain registration for the synthetic lane."""

    return PhaseSourceDomain(
        lane_id,
        Box(0, 0, 800, 50),
        WorkspaceExtent(800, 50),
        BoundaryAxis.X,
    )


def review_fit(
    template: TemplateSpec,
    *,
    native_prefix: str = "native",
    residual_sum_px: float = 0.0,
    full_domain_delta_px: float = 0.0,
    local_role_indices: tuple[int, ...] = (),
) -> SequenceFit:
    """Create a complete fit while making identity and full-domain variants explicit."""

    fit = placement_sequence(template)
    bindings = tuple(
        None
        if binding is None
        else replace(
            binding,
            observation_id=ObservationId(f"{native_prefix}:{index}"),
            evidence_group_id=ObservationId(f"{native_prefix}:group:{index}"),
            use=(
                SequenceBindingUse.LOCAL_REFINEMENT
                if index in local_role_indices
                else SequenceBindingUse.PHASE_ANCHOR
            ),
        )
        for index, binding in enumerate(fit.role_bindings)
    )
    full_intervals = tuple(
        FiniteInterval(
            interval.minimum - full_domain_delta_px,
            interval.maximum + full_domain_delta_px,
        )
        for interval in fit.model_full_role_intervals_px
    )
    phase_support_locations = {
        (index + 1) // 2
        for index, binding in enumerate(bindings)
        if binding is not None and binding.use == SequenceBindingUse.PHASE_ANCHOR
    }
    return replace(
        fit,
        role_bindings=bindings,
        model_full_role_intervals_px=full_intervals,
        residual_sum_px=residual_sum_px,
        phase_support_coverage=float(len(phase_support_locations)),
    )


def review_authority(
    fit: SequenceFit,
    *,
    unavailable_role_indices: tuple[int, ...] = (),
    intrinsic_basis: DirectRoleAuthorityBasis = DirectRoleAuthorityBasis.SOURCE_WIDE_EDGE,
    partial_role_indices: tuple[int, ...] = (),
    contradicted_role_indices: tuple[int, ...] = (),
) -> DirectRoleBindingAuthority:
    """Build the complete authority ledger used by one producer member."""

    facts = []
    unavailable = set(unavailable_role_indices)
    partial = set(partial_role_indices)
    contradicted = set(contradicted_role_indices)
    for role_index, binding in enumerate(fit.role_bindings):
        if binding is None:
            continue
        if role_index in unavailable:
            state = EvidenceState.UNAVAILABLE
            bases: tuple[DirectRoleAuthorityBasis, ...] = ()
            support_regions = 1
            traces: tuple[int, ...] = ()
            conflicts: tuple[ObservationId, ...] = ()
        elif role_index in contradicted:
            state = EvidenceState.CONTRADICTED
            bases = ()
            support_regions = 1
            traces = ()
            conflicts = (ObservationId(f"conflict:{role_index}"),)
        elif role_index in partial:
            state = EvidenceState.SUPPORTED
            bases = (DirectRoleAuthorityBasis.PARTIAL_HEIGHT_SEPARATOR_PAIR,)
            support_regions = 2
            traces = (1, 2)
            conflicts = ()
        else:
            state = EvidenceState.SUPPORTED
            bases = (intrinsic_basis,)
            support_regions = 3
            traces = ()
            conflicts = ()
        facts.append(
            DirectRoleAuthorityFact(
                role_index=role_index,
                lane_ordinal=role_index // 2 + 1,
                role=(BoundaryRole.START if role_index % 2 == 0 else BoundaryRole.END),
                observation_id=binding.observation_id,
                evidence_group_id=binding.evidence_group_id,
                independent_support_region_count=support_regions,
                bases=bases,
                blocking_material_conflict_ids=conflicts,
                state=state,
                trace_coordinates_px=traces,
            )
        )
    state = (
        EvidenceState.CONTRADICTED
        if contradicted
        else EvidenceState.UNAVAILABLE
        if unavailable
        else EvidenceState.SUPPORTED
    )
    unsupported = tuple(item.role_index for item in facts if item.state != EvidenceState.SUPPORTED)
    return DirectRoleBindingAuthority(
        state=state,
        facts=tuple(facts),
        unsupported_role_indices=unsupported,
        reason=None if state == EvidenceState.SUPPORTED else "synthetic retained projection fact",
    )


def review_projection(
    fit: SequenceFit,
    *,
    projected: bool,
    unavailable_role_indices: tuple[int, ...] = (),
    failed: bool = False,
    partial_role_indices: tuple[int, ...] = (),
    contradicted_role_indices: tuple[int, ...] = (),
) -> PhaseCandidateAuthorityProjection:
    """Create a typed successful or failed projection attached to ``fit``."""

    authority = review_authority(
        fit,
        unavailable_role_indices=unavailable_role_indices,
        partial_role_indices=partial_role_indices,
        contradicted_role_indices=contradicted_role_indices,
    )
    if failed:
        outcome = (
            PhaseCandidateProjectionOutcome.DIRECT_ROLE_CONTRADICTION
            if authority.state == EvidenceState.CONTRADICTED
            else PhaseCandidateProjectionOutcome.REFIT_UNAVAILABLE
        )
        return PhaseCandidateAuthorityProjection(
            input_direct_role_authority=authority,
            outcome=outcome,
            basis=None,
            projected_out_bindings=(
                tuple(
                    PhaseCandidateProjectedBinding(item.role_index, item.observation_id)
                    for item in authority.facts
                    if item.state == EvidenceState.UNAVAILABLE
                )
                if authority.state == EvidenceState.UNAVAILABLE
                else ()
            ),
            retained_direct_constraint_rank=0,
            reason="synthetic projection failure",
        )

    if unavailable_role_indices:
        output_bindings = tuple(
            None if index in unavailable_role_indices else binding
            for index, binding in enumerate(fit.role_bindings)
        )
        output = replace(fit, role_bindings=output_bindings, residual_sum_px=fit.residual_sum_px + 1.0)
        projected_out = tuple(
            PhaseCandidateProjectedBinding(index, fit.role_bindings[index].observation_id)
            for index in unavailable_role_indices
        )
        return PhaseCandidateAuthorityProjection(
            input_direct_role_authority=authority,
            outcome=PhaseCandidateProjectionOutcome.CALIBRATED_NOMINAL_GRID,
            basis=PhaseCandidateProjectionBasis.CALIBRATED_NOMINAL_GRID,
            projected_out_bindings=projected_out,
            retained_direct_constraint_rank=3,
            reason=None,
        )

    output = replace(fit, residual_sum_px=fit.residual_sum_px + 1.0)
    return PhaseCandidateAuthorityProjection(
        input_direct_role_authority=authority,
        outcome=PhaseCandidateProjectionOutcome.DIRECT_SEPARATOR_REFIT,
        basis=PhaseCandidateProjectionBasis.DIRECT_SEPARATOR_GAP,
        projected_out_bindings=(),
        retained_direct_constraint_rank=3,
        reason=None,
    )


def review_member(
    fit: SequenceFit,
    ordinal: int,
    *,
    projected: bool = True,
    failed_projection: bool = False,
    output_fit: SequenceFit | None = None,
    input_residual_compatible: bool = True,
    holder_admitted: bool = True,
    source_domain_admitted: bool | None = True,
    unavailable_role_indices: tuple[int, ...] = (),
    partial_role_indices: tuple[int, ...] = (),
    contradicted_role_indices: tuple[int, ...] = (),
) -> PhaseCompetitionMember:
    """Create one complete typed competition member."""

    projection = None
    effective_output = None
    projected_residual = None
    if projected:
        projection = review_projection(
            fit,
            projected=True,
            unavailable_role_indices=unavailable_role_indices,
            failed=failed_projection,
            partial_role_indices=partial_role_indices,
            contradicted_role_indices=contradicted_role_indices,
        )
        if not failed_projection:
            if output_fit is not None:
                effective_output = output_fit
            elif unavailable_role_indices:
                effective_output = replace(
                    fit,
                    role_bindings=tuple(
                        None if index in unavailable_role_indices else binding
                        for index, binding in enumerate(fit.role_bindings)
                    ),
                    residual_sum_px=fit.residual_sum_px + 1.0,
                )
            else:
                effective_output = replace(fit, residual_sum_px=fit.residual_sum_px + 1.0)
            projected_residual = True
    return PhaseCompetitionMember(
        record_ordinal=ordinal,
        input_fit=fit,
        projected_fit=effective_output,
        projection=projection,
        input_residual_compatible=input_residual_compatible,
        projected_residual_compatible=projected_residual,
        holder_admitted=holder_admitted,
        source_terminal_role_indices=(),
        phase_anchor_ceiling_satisfied=True,
        source_domain_admitted=source_domain_admitted,
    )


def review_scope(
    template: TemplateSpec,
    members: tuple[PhaseCompetitionMember, ...],
    *,
    source_domain: PhaseSourceDomain | None = None,
    projection_evaluated: bool = True,
    bound_exceeded: bool = False,
) -> PhaseCompetitionScope:
    """Build an identity-bearing complete scope around the member tuple."""

    role_count = len(template.roles)
    count = len(members)
    observation_count = max(role_count, 1)
    receipt = TemplateSearchReceipt(
        observation_count=observation_count,
        role_count=role_count,
        phase_lookup_count=count,
        role_binding_count=count * role_count,
        adjacency_relation_evaluation_count=0,
        local_refinement_lookup_count=0,
        local_refinement_binding_count=0,
        phase_hypothesis_count=count,
        phase_offset_lookup_count=count,
        direct_observation_count=observation_count,
        inferred_role_count=0,
        candidate_direct_role_authority_evaluation_count=(count if projection_evaluated else 0),
        candidate_direct_role_authority_role_check_count=(count * role_count if projection_evaluated else 0),
        candidate_direct_role_projection_evaluation_count=(count if projection_evaluated else 0),
    )
    return build_phase_competition_scope(
        template,
        None,
        FiniteInterval(0.0, 800.0),
        source_domain,
        (),
        None,
        projection_evaluated,
        bound_exceeded,
        receipt,
        members,
    )


__all__ = [
    "review_authority",
    "review_fit",
    "review_member",
    "review_projection",
    "review_scope",
    "review_source_domain",
    "review_template",
]
