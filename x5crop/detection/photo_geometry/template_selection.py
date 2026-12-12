"""Select already fitted template placements without creating candidates."""

from __future__ import annotations

from dataclasses import replace

from ...domain import EvidenceState
from ..gate_checks import DetectionFailureFact, GateGap, failure_fact
from .content_veto_model import ContentVetoAssessment
from .template_current_output import CurrentOutputQualification
from .template_output_qualification import PhaseOutputGeometryFacts
from .source_geometry import SourceScanGeometry
from .template_direct_role_aperture_domain import (
    DirectRoleApertureDomainAuthority,
    assess_direct_role_aperture_domain_authority,
)
from .template_cross_model import CrossFitCompetition, CrossFitStatus
from .template_aspect_ratio_model import ApertureAspectRatioFailureKind
from .template_phase_model import PhaseFailureKind, PhaseFitResult, PhaseFitStatus
from .template_placement import FormatPlacement
from .template_common_output import CommonHOutput, CommonHOutputAuthority
from .template_runtime_model import (
    TemplatePlacementCompetition,
    TemplateSourceSelection,
)


def select_lane_template_placement(
    *,
    lane_id: str,
    best: FormatPlacement | None,
    runner_up: FormatPlacement | None,
    phase: PhaseFitResult,
    cross: CrossFitCompetition,
    content_assessment: ContentVetoAssessment | None,
    common_h_output: CommonHOutput | None = None,
    common_h_authority: CommonHOutputAuthority | None = None,
    common_phase_output=None,
    primary_output_qualification: CurrentOutputQualification | None = None,
) -> TemplatePlacementCompetition:
    """Publish the fit owners' winner while retaining one bounded runner."""

    if not lane_id:
        raise ValueError("template placement selection requires a lane identity")
    if not isinstance(phase, PhaseFitResult) or not isinstance(
        cross, CrossFitCompetition
    ):
        raise TypeError("template selection requires canonical fit competitions")
    placements = tuple(item for item in (best, runner_up) if item is not None)
    if any(not isinstance(item, FormatPlacement) for item in placements):
        raise TypeError("template selection requires format placements")
    if any(item.lane_id != lane_id for item in placements):
        raise ValueError("template placement crosses lane authority")
    if len({item.placement_id for item in placements}) != len(placements):
        raise ValueError("template winner and runner identities must differ")
    target = common_phase_output or common_h_output or best
    evidence = None if primary_output_qualification is None else primary_output_qualification.evidence
    independent_cross_coverage = evidence is not None and evidence.covers_unresolved_cross
    if independent_cross_coverage and (evidence.placement != best
            or evidence.phase != PhaseOutputGeometryFacts.from_phase(phase)):
        raise ValueError("independent Cross coverage belongs to another selected phase")
    if (common_h_output is None) != (common_h_authority is None):
        raise ValueError("common output requires its complete member authority")
    if content_assessment is not None and (
        not isinstance(content_assessment, ContentVetoAssessment)
        or target is None
        or content_assessment.placement_id != target.placement_id
        or common_phase_output is None and (phase.status != PhaseFitStatus.RESOLVED
            or common_h_output is None and cross.status != CrossFitStatus.RESOLVED and not independent_cross_coverage)
    ):
        raise ValueError("content veto requires the actual complete output selection")

    def result(
        state: EvidenceState, failure: DetectionFailureFact | None = None, *,
        selected: str | None = None,
        aperture_domain_authority: DirectRoleApertureDomainAuthority | None = None,
    ) -> TemplatePlacementCompetition:
        return TemplatePlacementCompetition(
            placements, selected, None if runner_up is None else runner_up.placement_id,
            state, failure, aperture_domain_authority,
            common_h_output=common_h_output, common_h_authority=common_h_authority,
            common_phase_output=common_phase_output,
        )

    bounds_exceeded = phase.status == PhaseFitStatus.BOUND_EXCEEDED or cross.status == CrossFitStatus.BOUND_EXCEEDED
    try:
        phase.receipt.validate_bounds(slot_count=phase.template.count)
        cross.receipt.validate_bounds()
    except ValueError:
        bounds_exceeded = True
    if bounds_exceeded:
        return result(EvidenceState.CONTRADICTED, failure_fact(GateGap.PRODUCER_BOUND_EXCEEDED))
    if common_phase_output is not None:
        if (phase.status == PhaseFitStatus.RESOLVED or phase.runner_up is None
                or common_phase_output.proof.scopes != phase.competition_scopes or common_phase_output.lane_id != lane_id
                or content_assessment is None):
            raise ValueError("common phase selection requires its original competition and final content check")
        return result(
            EvidenceState.CONTRADICTED if content_assessment.vetoed else EvidenceState.SUPPORTED,
            failure_fact(GateGap.CONTENT_VETO_REJECTED) if content_assessment.vetoed else None,
            selected=None if content_assessment.vetoed else common_phase_output.placement_id,
        )
    if phase.status != PhaseFitStatus.RESOLVED or phase.best is None:
        phase_gap = {
            PhaseFailureKind.DIRECT_PHASE_ANCHOR_UNAVAILABLE: (
                GateGap.PHASE_ANCHOR_UNAVAILABLE
            ),
            PhaseFailureKind.GLOBAL_LATTICE_AUTHORITY_UNAVAILABLE: (
                GateGap.GLOBAL_LATTICE_AUTHORITY_UNAVAILABLE
            ),
            PhaseFailureKind.CALIBRATED_NOMINAL_GRID_AUTHORITY_UNAVAILABLE: (
                GateGap.CALIBRATED_NOMINAL_GRID_AUTHORITY_UNAVAILABLE
            ),
            PhaseFailureKind.CALIBRATED_NOMINAL_GRID_CONFLICT: (
                GateGap.CALIBRATED_NOMINAL_GRID_CONFLICT
            ),
            PhaseFailureKind.DIRECT_LATTICE_CONFLICT: (
                GateGap.DIRECT_LATTICE_CONFLICT
            ),
            PhaseFailureKind.NOMINAL_GRID_PHASE_ANCHOR_UNAVAILABLE: (
                GateGap.NOMINAL_GRID_PHASE_ANCHOR_UNAVAILABLE
            ),
            PhaseFailureKind.ADJACENCY_OBSERVATION_COVERAGE_INCOMPLETE: (
                GateGap.ADJACENCY_OBSERVATION_COVERAGE_INCOMPLETE
            ),
            PhaseFailureKind.DIRECT_ROLE_BINDING_AUTHORITY_UNAVAILABLE: (
                GateGap.DIRECT_ROLE_BINDING_AUTHORITY_UNAVAILABLE
            ),
            PhaseFailureKind.SEPARATOR_MATERIAL_CONFLICT: (
                GateGap.SEPARATOR_MATERIAL_CONFLICT
            ),
            PhaseFailureKind.OUTER_FRAME_OBSERVATION_AUTHORITY_UNAVAILABLE: (
                GateGap.OUTER_FRAME_OBSERVATION_AUTHORITY_UNAVAILABLE
            ),
            PhaseFailureKind.SOURCE_FRAME_WIDTH_CONFLICT: (
                GateGap.SOURCE_FRAME_WIDTH_CONFLICT
            ),
            PhaseFailureKind.FIXED_TEMPLATE_MISMATCH: (
                GateGap.PHASE_TEMPLATE_MISMATCH
            ),
            PhaseFailureKind.CROSS_SUPPORT_DOMAIN_UNAVAILABLE: (
                GateGap.PHASE_TEMPLATE_MISMATCH
            ),
            PhaseFailureKind.DISCRETE_PHASE_AMBIGUOUS: (
                GateGap.PHASE_PLACEMENT_AMBIGUOUS
            ),
            PhaseFailureKind.ADJACENCY_RELATION_AMBIGUOUS: (
                GateGap.ADJACENCY_RELATION_UNRESOLVED
            ),
            PhaseFailureKind.ADJACENCY_CONTINUITY_UNRESOLVED: (
                GateGap.ADJACENCY_CONTINUITY_UNRESOLVED
            ),
            PhaseFailureKind.ADJACENCY_TOPOLOGY_AMBIGUOUS: (
                GateGap.ADJACENCY_TOPOLOGY_UNRESOLVED
            ),
            PhaseFailureKind.ADJACENCY_TOPOLOGY_UNRESOLVED: (
                GateGap.ADJACENCY_TOPOLOGY_UNRESOLVED
            ),
        }.get(phase.failure_kind, GateGap.PHASE_TEMPLATE_MISMATCH)
        return result(
            EvidenceState.UNAVAILABLE,
            failure_fact(
                phase_gap,
                detail=phase.ambiguity_reason,
            ),
        )
    if common_h_output is not None:
        if common_h_output.failure is not None or common_h_authority.state != EvidenceState.SUPPORTED:
            return result(
                EvidenceState.UNAVAILABLE, common_h_output.failure or common_h_authority.failure,
            )
        if content_assessment is None:
            raise ValueError("common output selection requires its own content check")
        return result(
            EvidenceState.CONTRADICTED if content_assessment.vetoed else EvidenceState.SUPPORTED,
            failure_fact(GateGap.CONTENT_VETO_REJECTED) if content_assessment.vetoed else None,
            selected=None if content_assessment.vetoed else common_h_output.placement_id,
        )
    if independent_cross_coverage:
        if primary_output_qualification.state != EvidenceState.SUPPORTED:
            return result(EvidenceState.UNAVAILABLE, failure_fact(GateGap.CURRENT_OUTPUT_GEOMETRY_UNAVAILABLE,
                detail=primary_output_qualification.detail))
        if content_assessment is None:
            raise ValueError("independent Cross coverage requires its own content check")
        return result(
            EvidenceState.CONTRADICTED if content_assessment.vetoed else EvidenceState.SUPPORTED,
            failure_fact(GateGap.CONTENT_VETO_REJECTED) if content_assessment.vetoed else None,
            selected=None if content_assessment.vetoed else best.placement_id,
        )
    if cross.status != CrossFitStatus.RESOLVED or cross.best is None:
        aspect = cross.aperture_aspect_ratio_authority
        aspect_gap = (
            {
                ApertureAspectRatioFailureKind.AUTHORITY_UNAVAILABLE: (
                    GateGap.APERTURE_ASPECT_RATIO_AUTHORITY_UNAVAILABLE
                ),
                ApertureAspectRatioFailureKind.PHYSICAL_PRIOR_CONFLICT: (
                    GateGap.APERTURE_ASPECT_RATIO_PHYSICAL_PRIOR_CONFLICT
                ),
                ApertureAspectRatioFailureKind.DIRECT_CONFLICT: (
                    GateGap.APERTURE_ASPECT_RATIO_DIRECT_CONFLICT
                ),
            }.get(aspect.failure_kind)
            if aspect.blocks_cross_resolution
            else None
        )
        return result(
            EvidenceState.UNAVAILABLE,
            failure_fact(
                aspect_gap
                or (
                    GateGap.PLACEMENT_UNRESOLVED
                    if cross.runner_up is not None
                    else GateGap.CROSS_AUTHORITY_UNAVAILABLE
                ),
                detail=(
                    aspect.failure_detail
                    if aspect_gap is not None
                    else cross.reason
                ),
            ),
        )
    if best is None:
        return result(EvidenceState.UNAVAILABLE, failure_fact(GateGap.COMPLETE_PLACEMENT_UNAVAILABLE))
    if best.sequence_fit != phase.best or best.cross_fit != cross.best:
        raise ValueError("template placement does not use the selected fits")
    direct_role_authority = phase.direct_role_binding_authority
    aperture_domain_required_roles = (
        ()
        if direct_role_authority is None
        else direct_role_authority.aperture_domain_required_role_indices
    )
    aperture_domain_authority = None
    if aperture_domain_required_roles:
        if direct_role_authority is None:
            raise AssertionError("partial-height roles lost direct authority")
        evidence = None if primary_output_qualification is None else primary_output_qualification.evidence
        if evidence is not None:
            if (evidence.placement != best or evidence.phase != PhaseOutputGeometryFacts.from_phase(phase)
                    or evidence.cross_context.competition.best != cross.best):
                raise ValueError('current aperture proof belongs to another selected input')
            aperture_domain_authority = evidence.check.aperture_domain_authority
        if aperture_domain_authority is None:
            aperture_domain_authority = assess_direct_role_aperture_domain_authority(
                phase.best, cross.best, direct_role_authority)
    if (
        aperture_domain_authority is not None
        and aperture_domain_authority.state != EvidenceState.SUPPORTED
    ):
        gap = (
            GateGap.DIRECT_ROLE_APERTURE_DOMAIN_CONFLICT
            if aperture_domain_authority.state == EvidenceState.CONTRADICTED
            else GateGap.DIRECT_ROLE_APERTURE_DOMAIN_UNAVAILABLE
        )
        return result(
            aperture_domain_authority.state,
            failure_fact(
                gap,
                detail=aperture_domain_authority.reason,
            ),
            aperture_domain_authority=aperture_domain_authority,
        )
    if content_assessment is not None and content_assessment.vetoed:
        return result(
            EvidenceState.CONTRADICTED,
            failure_fact(GateGap.CONTENT_VETO_REJECTED),
            aperture_domain_authority=aperture_domain_authority,
        )
    return result(
        EvidenceState.SUPPORTED, selected=best.placement_id,
        aperture_domain_authority=aperture_domain_authority,
    )


def withhold_lane_winner(
    competition: TemplatePlacementCompetition,
    *,
    failure: DetectionFailureFact,
) -> TemplatePlacementCompetition:
    """Remove a lane-local winner when the source-level join is unresolved."""

    if not isinstance(failure, DetectionFailureFact):
        raise TypeError("withheld template winner requires a typed failure")
    return replace(
        competition,
        selected_placement_id=None,
        state=EvidenceState.UNAVAILABLE,
        failure=failure,
    )


def select_template_source(
    competitions: tuple[TemplatePlacementCompetition, ...],
    *,
    lane_ids: tuple[str, ...],
    shared_scan_geometry: SourceScanGeometry | None,
) -> TemplateSourceSelection:
    """Join one winner per lane under the shared source W/H state."""

    if not competitions or len(competitions) != len(lane_ids):
        raise ValueError("source selection requires every lane competition")
    if len(set(lane_ids)) != len(lane_ids) or any(not value for value in lane_ids):
        raise ValueError("source selection lane identities must be unique")
    runner_ids = tuple(item.runner_up_placement_id for item in competitions)
    failure = next((item.failure for item in competitions if item.state != EvidenceState.SUPPORTED), None)
    if failure is not None or shared_scan_geometry is None:
        return TemplateSourceSelection(
            lane_ids,
            (None,) * len(competitions),
            None,
            EvidenceState.UNAVAILABLE,
            failure or failure_fact(GateGap.SHARED_AUTHORITY_UNAVAILABLE),
            runner_ids,
        )
    selected = tuple(item.selected_output for item in competitions)
    if any(
        placement.source_scan_geometry != shared_scan_geometry
        for placement in selected
    ):
        raise ValueError("selected placements do not retain shared source authority")
    return TemplateSourceSelection(
        lane_ids,
        tuple(item.placement_id for item in selected),
        shared_scan_geometry,
        EvidenceState.SUPPORTED,
        None,
        runner_ids,
    )
