"""Complete per-Frame Cross sets, kept separate from the global competition."""

from __future__ import annotations

from dataclasses import dataclass, replace

from ...domain import EvidenceState, ObservationId
from .model import BoundaryRole
from .native_photo_material_membership import NativePhotoMaterialEdgeRefutation, NativePhotoMaterialGroupRefutation
from .output_model import OutputBoundaryUse
from .template_cross import fit_template_cross
from .template_cross_output_membership import complete_scoped_enclosing_output_members
from .template_cross_model import (
    CrossFailureKind, CrossFit, CrossFitCompetition, CrossFitStatus,
    CrossHeightProjectionBasis, CrossLineProjectionBasis, CrossRoleBinding, TemplateCrossInput,
)
from .template_family_membership import MembershipProjectionCoverage, MembershipState
from .template_measurement_plan_model import MAX_CROSS_PAIRS
from .template_photo_frame_registration import PhotoFrameCrossRegistration
from .template_registration import membership_projection_coverage, project_cross_solver_bindings
from .template_native_cross_directions import (
    independent_native_cross_direction_bounds,
    verify_independent_native_cross_direction_proof,
)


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
        stock_cross_traces=tuple(t for t in original.stock_cross_traces if t in scope.registered_trace_coordinates_px),
        scan_rail_witness=None,
        lane_reference_trace_px=scope.domain.common_interior_px.center,
        longitudinal_support_domain_groups_px=((scope.domain.common_interior_px,),),
        review_support_domain_groups_px=(),
        registered_top_run_count=registered.registered_top_run_count,
        registered_bottom_run_count=registered.registered_bottom_run_count,
        fitted_observation_count=None,coarse_side_registration=None,photo_support_role_observation_ids=(),
        photo_frame_measurement_scope=scope,maximum_compatible_pairs=maximum_compatible_pairs,
        maximum_evaluated_fits=maximum_evaluated_fits)


def photo_frame_native_direction_proof_bounds(registrations, coarse_bindings):
    """Reserve all potential pair attempts, including failed native proofs.

    Per-side weights sum algebraically: no Cartesian proof construction or
    lazy joint clipping occurs here. The fixed 64 reservations per potential
    pair cover the bounded producer, dataclass/group/member validation and
    subsequent retained fit copies; each reservation already covers two
    complete parent replays. Report replay repeats this same bound offline.
    """
    visits = retained = scratch = 0
    for registration in registrations:
        sides = tuple(project_cross_solver_bindings(bindings) + tuple(
            binding for binding in coarse_bindings if binding.role == role
        ) for bindings, role in (
            (registration.registered.top_bindings, BoundaryRole.TOP),
            (registration.registered.bottom_bindings, BoundaryRole.BOTTOM),
        ))
        if not all(sides):
            continue
        weights = []
        for side in sides:
            total = 0
            for binding in side:
                # The one-binding self-pair gives twice its additive weight.
                bound = independent_native_cross_direction_bounds(binding, binding)
                total += (bound.value_visit_bound - 1024) // 2
                retained = max(retained, bound.retained_byte_bound)
                scratch = max(scratch, bound.peak_temporary_byte_bound)
            weights.append(total)
        top_count, bottom_count = map(len, sides)
        visits += 64 * (1024 * top_count * bottom_count
                        + bottom_count * weights[0] + top_count * weights[1])
    return visits, retained, scratch


def photo_frame_fit_members(cross, registration, inputs, *, material_refutations=(), edge_refutations=(),
                            independently_measured_enclosing_edges=()):
    """Cover every independent AP group and original enclosing fit or grant nothing."""
    if (not isinstance(cross,CrossFitCompetition) or not isinstance(registration,PhotoFrameCrossRegistration)
            or inputs.photo_frame_measurement_scope!=registration.scope
            or cross.template_id!=inputs.template.template_id):
        raise ValueError('Frame Cross fit set borrowed another measurement scope')
    if not registration.peak_associations_complete:
        return None
    if (cross.status not in (CrossFitStatus.RESOLVED,CrossFitStatus.UNRESOLVED)
            or cross.aperture_aspect_ratio_authority.blocks_cross_resolution
            or registration.registered.membership_receipt is None
            or registration.registered.membership_receipt.state!=MembershipState.COMPLETE):
        return None
    cross.receipt.validate_bounds()
    denied = set()
    if edge_refutations:
        original_observations = {item.observation_id: item for item in registration.registered.observations}
        source_fits = tuple(group.fit for group in (*cross.fit_groups, *cross.conditional_fit_groups))
        available_edges = {(binding.role, binding.observation_id)
                           for fit in (*source_fits, *cross.enclosing_support_fits)
                           for binding in fit.direct_bindings if binding.measurement_scope_id == registration.scope.scope_id}
        for proof in edge_refutations:
            key = proof.role, proof.observation_id
            original = original_observations.get(proof.observation_id)
            if (proof.scope_id != registration.scope.scope_id or key in denied or key not in available_edges
                    or original is None or tuple(sorted(original.transition_ids, key=str)) != proof.raw_ids):
                raise ValueError("short-edge contradiction changed a complete original Frame binding")
            denied.add(key)

    # Keep the complete producer ledger and use every surviving enclosing
    # interpretation when all excluded uses have original physical witnesses.
    support_only = complete_scoped_enclosing_output_members(cross, refuted_edges=denied,
        measured_edges=independently_measured_enclosing_edges) is not None
    if independently_measured_enclosing_edges and not support_only:
        return None
    if (cross.status == CrossFitStatus.UNRESOLVED and cross.failure_kind not in (
            CrossFailureKind.NON_EQUIVALENT_FITS, CrossFailureKind.FAMILY_ASSIGNMENT_UNRESOLVED)
            and not support_only):
        return None
    coverage = membership_projection_coverage(registration.registered.membership_receipt,
        registration.registered.observations, (*inputs.top_bindings, *inputs.bottom_bindings),
        physically_refuted=material_refutations)
    if coverage is None:
        return None

    def contradicted(fit):
        return bool(denied and any(binding.measurement_scope_id == registration.scope.scope_id
                                  and (binding.role, binding.observation_id) in denied
                                  for binding in fit.direct_bindings))

    members=[];mapping=[];member_buckets={}
    def member_index(fit, *, append):
        # This frozen key only rules out impossible equality. Every collision
        # still compares the full fit; all per-occurrence authority checks run
        # before this lookup, preserving the complete original member order.
        key=(fit.direct_pair,fit.bound_observation_ids,fit.measurement_scope_id,fit.boundary_use)
        bucket=member_buckets.setdefault(key,[])
        for previous,index in bucket:
            if previous==fit:
                return index
        if not append:
            return None
        index=len(members)
        members.append(fit)
        bucket.append((fit,index))
        return index
    for view in (cross.fit_groups,cross.conditional_fit_groups):
        indices=[]
        for group in view:
            fit=group.fit
            if contradicted(fit):
                continue
            if (not group.independently_supported or fit.measurement_scope_id!=registration.scope.scope_id
                    or fit.boundary_use!=OutputBoundaryUse.APERTURE_PAIR or not fit.has_complete_direction_authority
                    or fit.line_projection_basis!=CrossLineProjectionBasis.COMPLETE_PHYSICAL_DIRECTION
                    or fit.height_projection_basis!=CrossHeightProjectionBasis.COMPLETE_PHYSICAL_INTERVAL
                    or fit.longitudinal_projection_authority.state!=EvidenceState.SUPPORTED
                    or any(binding.measurement_scope_id!=registration.scope.scope_id
                           or not binding.has_aperture_role_authority or not binding.has_independent_spatial_support
                           for binding in fit.direct_bindings)):
                return None
            if fit.independent_native_direction_proof is not None:
                top = next(binding for binding in fit.direct_bindings if binding.role == BoundaryRole.TOP)
                bottom = next(binding for binding in fit.direct_bindings if binding.role == BoundaryRole.BOTTOM)
                verify_independent_native_cross_direction_proof(
                    fit.independent_native_direction_proof, top, bottom,
                    scope=registration.scope, lane_reference_trace_px=fit.lane_reference_trace_px,
                )
            indices.append(member_index(fit,append=True))
        mapping.append(tuple(indices))
    support_indices=[]
    for fit in cross.enclosing_support_fits:
        if contradicted(fit):
            continue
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
        support_indices.append(member_index(fit,append=True))
    if (not 1<=len(members)<=MAX_CROSS_PAIRS or not support_only
            and (cross.best is None or not contradicted(cross.best) and member_index(cross.best,append=False) is None)):
        return None
    if material_refutations:
        refuted_keys={proof.coverage_key for proof in material_refutations}
        refuted_bindings={identity for item in coverage if (item.parent_family_id,item.role,
            item.member_observation_ids,item.member_transition_ids) in refuted_keys
            for identity in item.solver_observation_ids}
        if any(binding.observation_id in refuted_bindings for fit in members for binding in fit.direct_bindings):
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
    material_refutations: tuple[NativePhotoMaterialGroupRefutation,...] = ()
    edge_refutations: tuple[NativePhotoMaterialEdgeRefutation, ...] = ()
    independently_measured_enclosing_edges: tuple[ObservationId, ...] = ()

    def __post_init__(self):
        expected=photo_frame_fit_members(self.competition,self.registration,self.cross_input,
                                         material_refutations=self.material_refutations,
                                         edge_refutations=self.edge_refutations,
                                         independently_measured_enclosing_edges=self.independently_measured_enclosing_edges)
        actual=(self.member_fits,self.group_member_indices,self.membership_coverage,self.enclosing_member_indices)
        if actual!=((None,((),()),None,()) if expected is None else expected):
            raise ValueError('Frame Cross assessment changed its complete retained interpretation set')


def assess_photo_frame_cross(original,registration,coarse_bindings,*,maximum_compatible_pairs,maximum_evaluated_fits):
    if len(registration.peak_associations) != 2 or any(
            not association.complete for association in registration.peak_associations):
        raise ValueError('Frame Cross assessment requires its complete native peak search')
    inputs=photo_frame_cross_input(original,registration,coarse_bindings,
        maximum_compatible_pairs=maximum_compatible_pairs,maximum_evaluated_fits=maximum_evaluated_fits)
    cross=fit_template_cross(inputs)
    expected=photo_frame_fit_members(cross,registration,inputs)
    return PhotoFrameCrossAssessment(registration,inputs,cross,
        None if expected is None else expected[0],((),()) if expected is None else expected[1],
        None if expected is None else expected[2],() if expected is None else expected[3])
