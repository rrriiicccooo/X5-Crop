"""Complete per-Frame Cross sets, kept separate from the global competition."""

from __future__ import annotations

from dataclasses import dataclass, replace

from ...domain import EvidenceState
from .model import BoundaryRole
from .output_model import OutputBoundaryUse
from .template_cross import fit_template_cross
from .template_cross_model import (
    CrossFailureKind, CrossFit, CrossFitCompetition, CrossFitStatus,
    CrossHeightProjectionBasis, CrossLineProjectionBasis, CrossRoleBinding, TemplateCrossInput,
)
from .template_family_membership import MembershipProjectionCoverage, MembershipState
from .template_measurement_plan_model import MAX_CROSS_PAIRS
from .template_photo_frame_registration import PhotoFrameCrossRegistration
from .template_registration import membership_projection_coverage, project_cross_solver_bindings


def photo_frame_cross_input(original,registration,coarse_bindings,*,maximum_compatible_pairs,maximum_evaluated_fits):
    """Keep source count/H/direction and every original coarse obligation."""
    if not isinstance(original,TemplateCrossInput) or original.photo_frame_measurement_scope is not None:
        raise ValueError('Frame Cross requires the unchanged global input as its parent')
    if not isinstance(registration,PhotoFrameCrossRegistration):
        raise TypeError('Frame Cross input requires the complete scoped registration')
    if any(not isinstance(binding,CrossRoleBinding) or binding.coarse_side_fact is None
           or binding.measurement_scope_id is not None for binding in coarse_bindings):
        raise ValueError('Frame Cross borrowed or promoted another original coarse fact')
    scope=registration.scope
    registered=registration.registered
    return replace(original,
        top_bindings=project_cross_solver_bindings(registered.top_bindings)
            +tuple(binding for binding in coarse_bindings if binding.role==BoundaryRole.TOP),
        bottom_bindings=project_cross_solver_bindings(registered.bottom_bindings)
            +tuple(binding for binding in coarse_bindings if binding.role==BoundaryRole.BOTTOM),
        registered_trace_coordinates_px=scope.registered_trace_coordinates_px,
        lane_reference_trace_px=scope.domain.common_interior_px.center,
        longitudinal_support_domain_groups_px=((scope.domain.common_interior_px,),),
        review_support_domain_groups_px=(),
        registered_top_run_count=registered.registered_top_run_count,
        registered_bottom_run_count=registered.registered_bottom_run_count,
        fitted_observation_count=None,coarse_side_registration=None,photo_support_role_observation_ids=(),
        photo_frame_measurement_scope=scope,maximum_compatible_pairs=maximum_compatible_pairs,
        maximum_evaluated_fits=maximum_evaluated_fits)


def photo_frame_fit_members(cross,registration,inputs):
    """Cover every independent AP group and original enclosing fit or grant nothing."""
    if (not isinstance(cross,CrossFitCompetition) or not isinstance(registration,PhotoFrameCrossRegistration)
            or inputs.photo_frame_measurement_scope!=registration.scope
            or cross.template_id!=inputs.template.template_id):
        raise ValueError('Frame Cross fit set borrowed another measurement scope')
    if (cross.status not in (CrossFitStatus.RESOLVED,CrossFitStatus.UNRESOLVED)
            or cross.status==CrossFitStatus.UNRESOLVED and cross.failure_kind not in (
                CrossFailureKind.NON_EQUIVALENT_FITS,CrossFailureKind.FAMILY_ASSIGNMENT_UNRESOLVED)
            or cross.aperture_aspect_ratio_authority.blocks_cross_resolution
            or registration.registered.membership_receipt is None
            or registration.registered.membership_receipt.state!=MembershipState.COMPLETE):
        return None
    cross.receipt.validate_bounds()
    coverage=membership_projection_coverage(registration.registered.membership_receipt,
        registration.registered.observations,(*inputs.top_bindings,*inputs.bottom_bindings))
    if coverage is None:
        return None
    members=[];mapping=[]
    for view in (cross.fit_groups,cross.conditional_fit_groups):
        indices=[]
        for group in view:
            fit=group.fit
            if (not group.independently_supported or fit.measurement_scope_id!=registration.scope.scope_id
                    or fit.boundary_use!=OutputBoundaryUse.APERTURE_PAIR or fit.selected_direction is None
                    or fit.line_projection_basis!=CrossLineProjectionBasis.COMPLETE_PHYSICAL_DIRECTION
                    or fit.height_projection_basis!=CrossHeightProjectionBasis.COMPLETE_PHYSICAL_INTERVAL
                    or fit.longitudinal_projection_authority.state!=EvidenceState.SUPPORTED
                    or any(binding.measurement_scope_id!=registration.scope.scope_id
                           or not binding.has_aperture_role_authority or not binding.has_independent_spatial_support
                           for binding in fit.direct_bindings)):
                return None
            if fit not in members:
                members.append(fit)
            indices.append(members.index(fit))
        mapping.append(tuple(indices))
    support_indices=[]
    for fit in cross.enclosing_support_fits:
        # These fits were already materialized by this exact scoped solver.
        # Original coarse support keeps its global measurement identity; the
        # assessment ledger, not a forged native scope, owns its Frame use.
        if (fit.boundary_use!=OutputBoundaryUse.ENCLOSING_SUPPORT_PAIR
                or fit.measurement_scope_id not in (None,registration.scope.scope_id)
                or fit.selected_direction is None
                or fit.line_projection_basis!=CrossLineProjectionBasis.COMPLETE_PHYSICAL_DIRECTION
                or fit.height_projection_basis!=CrossHeightProjectionBasis.COMPLETE_PHYSICAL_INTERVAL
                or fit.longitudinal_projection_authority.state!=EvidenceState.SUPPORTED
                or any(binding.measurement_scope_id not in (None,registration.scope.scope_id)
                       or binding.measurement_scope_id is None and binding.coarse_side_fact is None
                       for binding in fit.direct_bindings)):
            return None
        if fit not in members:
            members.append(fit)
        support_indices.append(members.index(fit))
    if not 1<=len(members)<=MAX_CROSS_PAIRS or cross.best not in members:
        return None
    return tuple(members),(mapping[0],mapping[1]),coverage,tuple(support_indices)


@dataclass(frozen=True)
class PhotoFrameCrossAssessment:
    registration: PhotoFrameCrossRegistration
    cross_input: TemplateCrossInput
    competition: CrossFitCompetition
    member_fits: tuple[CrossFit,...] | None
    group_member_indices: tuple[tuple[int,...],tuple[int,...]]
    membership_coverage: tuple[MembershipProjectionCoverage,...] | None
    enclosing_member_indices: tuple[int,...] = ()

    def __post_init__(self):
        expected=photo_frame_fit_members(self.competition,self.registration,self.cross_input)
        actual=(self.member_fits,self.group_member_indices,self.membership_coverage,self.enclosing_member_indices)
        if actual!=((None,((),()),None,()) if expected is None else expected):
            raise ValueError('Frame Cross assessment changed its complete retained interpretation set')


def assess_photo_frame_cross(original,registration,coarse_bindings,*,maximum_compatible_pairs,maximum_evaluated_fits):
    inputs=photo_frame_cross_input(original,registration,coarse_bindings,
        maximum_compatible_pairs=maximum_compatible_pairs,maximum_evaluated_fits=maximum_evaluated_fits)
    cross=fit_template_cross(inputs)
    expected=photo_frame_fit_members(cross,registration,inputs)
    return PhotoFrameCrossAssessment(registration,inputs,cross,
        None if expected is None else expected[0],((),()) if expected is None else expected[1],
        None if expected is None else expected[2],() if expected is None else expected[3])
