"""Admit one complete native Frame batch under the lane's existing limits."""

from __future__ import annotations

from dataclasses import dataclass, replace
from enum import Enum
from types import SimpleNamespace

from .coherent_cross_roles import (
    coherent_cross_role_planning_bound, coherent_cross_role_resource_bounds,
)
from .model import BoundaryRole, QueryPurpose
from .native_photo_peak_association import (
    NativePhotoPeakAssociation, validate_native_photo_peak_association,
)
from .template_family_membership import (
    MAXIMUM_MEMBERSHIP_VISITS, MembershipReceipt, MembershipState, NativeMembershipFitPrefix,
)
from .template_measurement_plan_model import MAX_CROSS_PAIRS
from .template_lattice_photo_domain import (
    LatticePhotoFrameDomain, QualifiedLatticePhotoFrameInput,
    lattice_photo_frame_input_bounds, prepare_lattice_photo_frame_domains,
)
from .template_phase_model import PhaseFitStatus
from .template_cross_model import CrossFitStatus
from .template_photo_frame_cross import (
    PhotoFrameCrossAssessment, assess_photo_frame_cross, photo_frame_cross_input,
    photo_frame_native_direction_proof_bounds,
)
from .template_photo_frame_height import _validate_frame_scopes
from .template_photo_frame_measurement import PhotoFrameMeasurementScope, photo_frame_measurement_views
from .template_photo_frame_registration import (
    PhotoFrameCrossRegistration, prepare_photo_frame_cross_measurements, register_prepared_photo_frame_cross,
)
from .template_photo_frame_support import native_photo_frame_domains
from .native_photo_material_membership import NativePhotoMaterialStageEvidence
from .native_photo_exterior_stage import ScopedPhotoExteriorStage
from .native_scoped_texture_stage import ScopedPhotoTextureStage
from .native_stock_front_stage import ScopedStockFrontStage
from .template_registration import (
    apply_coherent_cross_roles, cross_registration_runs, project_cross_solver_bindings,
    cross_membership_storage_bound, cross_anchor_competition_parent_storage_bound,
)


class PhotoFrameCrossFailureKind(str,Enum):
    NATIVE_DOMAINS_UNAVAILABLE='native_domains_unavailable'
    REGISTERED_TRACES_UNAVAILABLE='registered_traces_unavailable'
    REGISTERED_RUN_BOUND_EXCEEDED='registered_run_bound_exceeded'
    MEMBERSHIP_UNAVAILABLE='membership_unavailable'
    SOLVER_OBSERVATION_BOUND_EXCEEDED='solver_observation_bound_exceeded'
    CROSS_BOUND_EXCEEDED='cross_bound_exceeded'
    MEMBER_AUTHORITY_UNAVAILABLE='member_authority_unavailable'
    MEMORY_BOUND_EXCEEDED='memory_bound_exceeded'
    METADATA_BOUND_EXCEEDED='metadata_bound_exceeded'
    SOURCE_VALUE_BOUND_EXCEEDED='source_value_bound_exceeded'
    PEAK_ASSOCIATION_INCOMPLETE='peak_association_incomplete'
    PEAK_REGISTRATION_UNAVAILABLE='peak_registration_unavailable'


class PhotoFrameInterpretationScope(str, Enum):
    RESOLVED_PHASE = 'resolved_phase'
    RETAINED_BEST_REVIEW = 'retained_best_review'
    CONDITIONAL_MEMBER = 'conditional_member'


def resolved_frame_dividers(batch, divider):
    """Only a complete resolved Frame batch can restrict its inferred Grid projection."""
    if (divider is None or not batch.complete
            or batch.interpretation_scope != PhotoFrameInterpretationScope.RESOLVED_PHASE
            or not divider.roles.divider_scene_pairs):
        return None
    return divider


def photo_frame_interpretation_scope(phase):
    """Measurement under a retained fit never confirms that interpretation."""
    if phase.best is None:
        return None
    return {
        PhaseFitStatus.RESOLVED: PhotoFrameInterpretationScope.RESOLVED_PHASE,
        PhaseFitStatus.AMBIGUOUS: PhotoFrameInterpretationScope.RETAINED_BEST_REVIEW,
    }.get(phase.status)


def photo_frame_collection_required(phase, cross, *, native_budget_failed, native_cross_incomplete=False):
    """Recover an unfinished Cross or window, without redoing a completed axis."""
    if type(native_budget_failed) is not bool or type(native_cross_incomplete) is not bool:
        raise TypeError('Frame recovery requires actual native budget and Cross completeness outcomes')
    return photo_frame_interpretation_scope(phase) is not None and (
        cross.status == CrossFitStatus.UNRESOLVED
        or cross.status == CrossFitStatus.RESOLVED and (native_budget_failed or native_cross_incomplete))


@dataclass(frozen=True)
class PhotoFrameCrossBudget:
    frame_count: int
    initial_top_run_count: int
    initial_bottom_run_count: int
    initial_solver_observation_count: int
    initial_membership_visit_count: int
    initial_compatible_pair_count: int
    initial_evaluated_fit_count: int
    initial_retained_scope_bytes: int
    prior_peak_temporary_bytes: int
    maximum_registered_runs_per_role: int
    maximum_fitted_observations: int
    maximum_compatible_pairs: int
    maximum_evaluated_fits: int
    maximum_temporary_bytes: int
    maximum_coherent_role_value_visits: int
    following_reserved_temporary_bytes: int = 0

    def __post_init__(self):
        if (any(type(value) is not int or value<0 for value in vars(self).values())
                or self.frame_count<=0 or min(self.maximum_registered_runs_per_role,self.maximum_fitted_observations,
                    self.maximum_compatible_pairs,self.maximum_evaluated_fits,self.maximum_temporary_bytes)<=0
                or self.initial_membership_visit_count>MAXIMUM_MEMBERSHIP_VISITS
                or self.initial_top_run_count>self.maximum_registered_runs_per_role
                or self.initial_bottom_run_count>self.maximum_registered_runs_per_role
                or self.initial_solver_observation_count>self.maximum_fitted_observations
                or self.initial_compatible_pair_count>self.maximum_compatible_pairs
                or self.initial_evaluated_fit_count>self.maximum_evaluated_fits):
            raise ValueError('Frame Cross batch changed the original lane allowance')


@dataclass(frozen=True)
class PhotoFrameCrossWork:
    planning_visit_bound: int
    tracking_work_bound: int
    tracked_frame_count: int
    registration_retained_byte_bounds: tuple[int,...]
    retained_byte_bound: int
    peak_temporary_byte_bound: int
    solver_retained_byte_bound: int = 0
    started_peak_temporary_byte_bound: int = 0
    domain_proof_visit_bound: int = 0
    domain_proof_retained_byte_bound: int = 0
    native_direction_proof_visit_bound: int = 0
    coherent_role_value_visit_bound: int = 0
    coherent_role_planning_value_visit_bound: int = 0
    native_peak_association_retained_byte_bound: int = 0
    anchor_competition_metadata_visit_bound: int = 0
    anchor_competition_metadata_plan_visit_bounds: tuple[int,...] = ()
    material_value_visit_bound: int = 0
    material_retained_byte_bound: int = 0

    @property
    def source_value_visit_bound(self):
        """One source pool pays role pixels and the additional anchor ledger."""
        return (self.coherent_role_value_visit_bound + self.anchor_competition_metadata_visit_bound
                + self.material_value_visit_bound)

    def __post_init__(self):
        if (any(type(value) is not int or value<0 for value in (
                self.planning_visit_bound,self.tracking_work_bound,self.tracked_frame_count,
                self.retained_byte_bound,self.peak_temporary_byte_bound,self.solver_retained_byte_bound,
                self.started_peak_temporary_byte_bound,self.domain_proof_visit_bound,
                self.domain_proof_retained_byte_bound,
                self.native_direction_proof_visit_bound,
                self.coherent_role_value_visit_bound,
                self.coherent_role_planning_value_visit_bound,
                self.native_peak_association_retained_byte_bound,
                self.anchor_competition_metadata_visit_bound,
                self.material_value_visit_bound,self.material_retained_byte_bound,
                *self.anchor_competition_metadata_plan_visit_bounds,
                *self.registration_retained_byte_bounds))
                or len(self.anchor_competition_metadata_plan_visit_bounds) not in (
                    0,len(self.registration_retained_byte_bounds))
                or self.planning_visit_bound < self.domain_proof_visit_bound + self.native_direction_proof_visit_bound
                or self.coherent_role_planning_value_visit_bound > self.coherent_role_value_visit_bound
                or self.peak_temporary_byte_bound<max(self.retained_byte_bound,self.started_peak_temporary_byte_bound)):
            raise ValueError('Frame Cross batch lost its started work or retained storage')


def _registration_live_bounds(base_bounds, registrations, *, include_coherent=True):
    """Keep unstarted profiles and the actual immutable returned bodies.

    Admission requests remain in the original plan ledger. Unused search
    reservations are not allocations that survive a completed Frame.
    """
    return tuple(bound if index>=len(registrations) else
        registrations[index].precoherent_retained_byte_bound
        +(0 if not include_coherent or registrations[index].registered.coherent_role_work is None
          else registrations[index].registered.coherent_role_work.requested_retained_byte_bound)
        for index,bound in enumerate(base_bounds))


def _validate_registration_ledger(budget, scopes, registrations, work, lattice_domain_input,
                                  unregistered_peak_associations=(), *, failure_kind=None):
    """One owner for shared registration identity, membership and storage."""
    if not isinstance(budget, PhotoFrameCrossBudget) or not isinstance(work, PhotoFrameCrossWork):
        raise TypeError('Frame Cross collection requires its explicit lane budget and work')
    if scopes:
        _validate_frame_scopes(scopes)
    if (not isinstance(unregistered_peak_associations, tuple)
            or any(not isinstance(pair, tuple) or len(pair) != 2
                   or any(not isinstance(item, NativePhotoPeakAssociation) for item in pair)
                   for pair in unregistered_peak_associations)):
        raise TypeError('Frame peak association lost its complete unregistered batch')
    associations=tuple(item.peak_associations for item in registrations)+unregistered_peak_associations
    if ((work.tracked_frame_count and len(associations) != budget.frame_count)
            or not work.tracked_frame_count and associations
            or any(len(pair) != 2 for pair in associations)
            or len(associations) > len(scopes)
            or work.native_peak_association_retained_byte_bound != sum(
                item.retained_byte_bound for pair in associations for item in pair)):
        raise ValueError('Frame work dropped its original complete peak association results')
    for pair,scope in zip(associations,scopes):
        if any(item.result.queried_traces != scope.registered_trace_coordinates_px
               or item.result.reference_trace_px != scope.domain.common_interior_px.center for item in pair):
            raise ValueError('Frame peak association changed its original photo scope')
    if lattice_domain_input is not None:
        if (not isinstance(lattice_domain_input, QualifiedLatticePhotoFrameInput)
                or lattice_domain_input.fit.template.count != budget.frame_count
                or work.domain_proof_visit_bound != lattice_domain_input.planning_visit_bound
                or work.domain_proof_retained_byte_bound != lattice_domain_input.retained_byte_bound):
            raise ValueError('Frame Cross work lost its one shared original lattice proof')
    elif work.domain_proof_retained_byte_bound:
        raise ValueError('Frame Cross work retained no original lattice proof body')
    if scopes:
        if len(scopes) != budget.frame_count:
            raise ValueError('Frame Cross collection omitted a requested scope')
        lattice = tuple(scope.domain.lattice_input for scope in scopes
                        if isinstance(scope.domain, LatticePhotoFrameDomain))
        if lattice:
            if (len(lattice) != len(scopes) or lattice_domain_input is None
                    or any(item != lattice_domain_input for item in lattice)):
                raise ValueError('Frame Cross work lost its one shared original lattice proof')
        elif lattice_domain_input is not None or work.domain_proof_visit_bound:
            raise ValueError('native Frame Cross work contains an unrelated lattice proof')
    if (len(registrations) > len(scopes) or work.tracked_frame_count not in (0, budget.frame_count)
            or len(work.registration_retained_byte_bounds) not in (0, budget.frame_count)
            or registrations and not work.registration_retained_byte_bounds):
        raise ValueError('Frame Cross collection exposed an unplanned Frame prefix')
    coherent = tuple(item.registered.coherent_role_work for item in registrations)
    projected = tuple(item for item in coherent if item is not None)
    if projected and (len(projected) != budget.frame_count or len(projected) != len(registrations)
                      or any(item.bound_exceeded for item in projected)):
        raise ValueError('Frame Cross coherent roles exposed an incomplete batch')
    preview = sum(coherent_cross_role_planning_bound(len(item.registered.observations),
        len(item.registered.top_bindings)+len(item.registered.bottom_bindings)) for item in registrations)
    if (work.coherent_role_planning_value_visit_bound not in (0, preview)
            or work.coherent_role_value_visit_bound != work.coherent_role_planning_value_visit_bound
                + sum(item.value_visit_bound for item in projected)
            or work.coherent_role_value_visit_bound > budget.maximum_coherent_role_value_visits
            or (work.coherent_role_planning_value_visit_bound or projected) and (
                len(registrations) != budget.frame_count
                or any(item.registered.membership_receipt is None
                       or item.registered.membership_receipt.state != MembershipState.COMPLETE
                       for item in registrations))
            or projected and not work.coherent_role_planning_value_visit_bound):
        raise ValueError('Frame Cross coherent roles lost their one complete source fee')
    coherent_bounds = tuple(0 if item is None else item.requested_retained_byte_bound for item in coherent)
    bounds = work.registration_retained_byte_bounds
    original_bounds = tuple(bound-(coherent_bounds[index] if index<len(coherent_bounds) else 0)
                            for index,bound in enumerate(bounds))
    admissions=tuple(item.membership_admission for item in registrations)
    if any(item is None for item in admissions):
        raise ValueError('Frame batch lost its explicit frozen-parent membership admission')
    extras=tuple(item.retained_byte_bound if item.admitted else 0 for item in admissions)
    base_bounds=tuple(bound-(extras[index] if index<len(extras) else 0)
                      for index,bound in enumerate(original_bounds))
    if any(bound<0 for bound in base_bounds):
        raise ValueError('Frame membership reservation exceeds its complete retained plan')
    live_bounds=_registration_live_bounds(base_bounds,registrations)
    precoherent_bounds=_registration_live_bounds(base_bounds,registrations,include_coherent=False)
    base_metadata=sum(work.anchor_competition_metadata_plan_visit_bounds)
    expected_metadata=(base_metadata if registrations else 0)+sum(
        item.metadata_visit_bound for item in admissions if item.admitted)
    if (work.anchor_competition_metadata_visit_bound != expected_metadata
            or registrations and len(work.anchor_competition_metadata_plan_visit_bounds) != budget.frame_count
            or work.source_value_visit_bound > budget.maximum_coherent_role_value_visits):
        raise ValueError('Frame Cross anchor metadata reset its shared source allowance')
    missing=tuple(index for index,item in enumerate(registrations)
                  if item.registered.membership_receipt is None)
    if missing and (missing!=(len(registrations)-1,)
            or failure_kind not in (PhotoFrameCrossFailureKind.MEMORY_BOUND_EXCEEDED,
                                    PhotoFrameCrossFailureKind.SOURCE_VALUE_BOUND_EXCEEDED)
            or admissions[-1].failure_kind is None
            or admissions[-1].failure_kind.value!=failure_kind.value):
        raise ValueError('unstarted Frame membership requires its final explicit resource refusal')
    persistent=(budget.prior_peak_temporary_bytes+work.domain_proof_retained_byte_bound
                +work.native_peak_association_retained_byte_bound+sum(base_bounds)
                +max(base_bounds,default=0)+budget.following_reserved_temporary_bytes)
    if registrations and persistent>budget.maximum_temporary_bytes:
        raise ValueError('Frame canonical registration started before its whole original reservation')
    remaining = MAXIMUM_MEMBERSHIP_VISITS - budget.initial_membership_visit_count
    retained = (budget.initial_retained_scope_bytes + work.domain_proof_retained_byte_bound
                + work.native_peak_association_retained_byte_bound)
    pending_base_memory=sum(base_bounds)
    fixed_persistent=persistent-pending_base_memory
    returned_memory=extra_metadata=0
    fit_prefix_counts=((0,0),(0,0),(0,0))
    admission_peaks=[]
    for index, item in enumerate(registrations):
        receipt = item.registered.membership_receipt
        admission=admissions[index]
        expected_fit_prefix=NativeMembershipFitPrefix(item.scope.scope_id,item.scope.domain.frame_ordinal,
                                                      *fit_prefix_counts)
        runs=item.registered.registered_top_run_count+item.registered.registered_bottom_run_count
        peak_paths=sum(len(parent.eligible_path_indices) for parent in item.peak_associations)
        base_bound=_registration_cardinality_storage_bound(runs,len(item.original_transition_ids),peak_paths)
        if (item.scope != scopes[index] or admission.native_fit_prefix!=expected_fit_prefix
                or admission.initial_visit_budget!=remaining
                or admission.initial_retained_scope_prefix_bytes!=retained
                or admission.available_temporary_bytes!=max(0,budget.maximum_temporary_bytes
                    -fixed_persistent-pending_base_memory-returned_memory)
                or admission.available_metadata_visits!=budget.maximum_coherent_role_value_visits-base_metadata-extra_metadata
                or base_bounds[index]!=base_bound
                or work.anchor_competition_metadata_plan_visit_bounds[index]
                    !=_registration_metadata_work_bound(runs,len(item.original_transition_ids),peak_paths,
                        len(item.scope.registered_trace_coordinates_px))):
            raise ValueError('Frame Cross registration reset its shared membership allowance')
        if item.retained_byte_bound>bounds[index] or item.retained_byte_bound>live_bounds[index]:
            raise ValueError('returned Frame body exceeds its original pre-fit reservation')
        admission_peaks.append(fixed_persistent-budget.following_reserved_temporary_bytes
                               +pending_base_memory+returned_memory+admission.temporary_byte_bound)
        if receipt is not None:
            remaining -= sum(scope.work.visited_count for scope in receipt.scopes)
        if admission.admitted:
            extra_metadata+=admission.metadata_visit_bound
        pending_base_memory-=base_bounds[index]
        returned_memory+=item.precoherent_retained_byte_bound
        if receipt is not None and receipt.state==MembershipState.COMPLETE:
            fit_prefix_counts=_advance_native_fit_prefix(expected_fit_prefix,receipt)
        elif index+1<len(registrations):
            raise ValueError('Frame fit credit cannot pass an incomplete membership search')
        # Coherent proofs are appended only after every original membership
        # search; they did not occupy the earlier per-Frame search prefixes.
        retained += item.precoherent_retained_byte_bound
    raw_sets = tuple(set(item.original_transition_ids) for item in registrations)
    if any(left & right for index, left in enumerate(raw_sets) for right in raw_sets[index + 1:]):
        raise ValueError('Frame Cross batch counted the same original raw peak in different photos')
    if work.retained_byte_bound != (sum(live_bounds) + work.solver_retained_byte_bound
                                    + work.domain_proof_retained_byte_bound
                                    + work.native_peak_association_retained_byte_bound
                                    + work.material_retained_byte_bound):
        raise ValueError('Frame Cross work lost its live registration or solver storage')
    proof_peak = (budget.prior_peak_temporary_bytes + work.domain_proof_retained_byte_bound
                  + work.native_peak_association_retained_byte_bound)
    if lattice_domain_input is not None and work.started_peak_temporary_byte_bound < proof_peak:
        raise ValueError('Frame Cross work dropped its started shared lattice proof memory')
    required_peak = proof_peak
    if original_bounds:
        required_peak = max(required_peak, proof_peak + sum(base_bounds) + max(base_bounds),*admission_peaks)
    if work.solver_retained_byte_bound:
        required_peak = max(required_peak, proof_peak + sum(live_bounds)
                            + 2 * work.solver_retained_byte_bound)
    for index, item in enumerate(registrations):
        receipt=item.registered.membership_receipt
        if receipt is not None:
            required_peak = max(required_peak, proof_peak
                +sum(previous.precoherent_retained_byte_bound for previous in registrations[:index+1])
                + max((scope.cache_temporary_bytes for scope in receipt.scopes), default=0))
    if work.coherent_role_planning_value_visit_bound:
        preview_bytes=_coherent_role_preview_bytes(registrations)
        required_peak=max(required_peak,proof_peak+sum(precoherent_bounds)+preview_bytes)
    if projected:
        spent=work.coherent_role_planning_value_visit_bound+work.anchor_competition_metadata_visit_bound
        for item in projected:
            persistent=(proof_peak+budget.following_reserved_temporary_bytes+sum(precoherent_bounds)
                        +sum(coherent_bounds)-item.requested_retained_byte_bound+preview_bytes)
            if (item.maximum_value_visits != budget.maximum_coherent_role_value_visits-spent
                    or item.maximum_temporary_bytes != budget.maximum_temporary_bytes
                    or item.persistent_input_bytes != persistent):
                raise ValueError('Frame Cross coherent role projection reset its shared source allowance')
            required_peak=max(required_peak,item.persistent_input_bytes+item.peak_temporary_byte_bound
                              -budget.following_reserved_temporary_bytes)
            spent+=item.value_visit_bound
    if work.peak_temporary_byte_bound < required_peak:
        raise ValueError('Frame Cross work dropped a started registration or solver memory peak')
    if len(registrations) == budget.frame_count and work.tracking_work_bound != sum(
            item.tracking_work_bound for item in registrations):
        raise ValueError('Frame Cross work dropped a completed original-lattice tracking pass')
    top = budget.initial_top_run_count + sum(item.registered.registered_top_run_count for item in registrations)
    bottom = budget.initial_bottom_run_count + sum(item.registered.registered_bottom_run_count for item in registrations)
    observations = budget.initial_solver_observation_count + sum(len(project_cross_solver_bindings(
        (*item.registered.top_bindings, *item.registered.bottom_bindings))) for item in registrations)
    return top, bottom, observations, remaining


@dataclass(frozen=True)
class PhotoFrameCrossRegistrationStage:
    """Complete raw registration facts; no Cross solve or output authority."""

    budget: PhotoFrameCrossBudget
    frame_scopes: tuple[PhotoFrameMeasurementScope, ...]
    registrations: tuple[PhotoFrameCrossRegistration, ...]
    work: PhotoFrameCrossWork
    failure_kind: PhotoFrameCrossFailureKind | None
    lattice_domain_input: QualifiedLatticePhotoFrameInput | None = None
    unregistered_peak_associations: tuple[tuple[NativePhotoPeakAssociation, ...], ...] = ()

    @property
    def peak_associations(self):
        return tuple(item.peak_associations for item in self.registrations)+self.unregistered_peak_associations

    @property
    def complete(self):
        return self.failure_kind is None

    @property
    def own_membership_visit_count(self):
        return sum(scope.work.visited_count for item in self.registrations
                   if item.registered.membership_receipt is not None
                   for scope in item.registered.membership_receipt.scopes)

    @property
    def retained_membership_scope_bytes(self):
        return sum(scope.retained_bytes for item in self.registrations
                   if item.registered.membership_receipt is not None
                   for scope in item.registered.membership_receipt.scopes)

    @property
    def started_retained_byte_bound(self):
        # A rejected preflight can plan all Frames without fitting any of
        # them. Only the actual registered prefix survives into later stages.
        return (self.work.domain_proof_retained_byte_bound
                + self.work.native_peak_association_retained_byte_bound
                + sum(item.retained_byte_bound for item in self.registrations)
                + sum(65536+128*len(scope.registered_trace_coordinates_px)
                      for scope in self.frame_scopes[len(self.registrations):]))

    def __post_init__(self):
        top, bottom, _observations, remaining = _validate_registration_ledger(
            self.budget, self.frame_scopes, self.registrations, self.work, self.lattice_domain_input,
            self.unregistered_peak_associations,failure_kind=self.failure_kind)
        if self.work.solver_retained_byte_bound or self.work.native_direction_proof_visit_bound:
            raise ValueError('Frame registration stage cannot claim a Cross solve')
        # A logical coverage gap can retain the entire registered measurement
        # batch for independent metrology. It cannot relax any numerical,
        # membership, coherent-projection or resource completeness condition.
        coverage_unavailable = self.failure_kind == PhotoFrameCrossFailureKind.PEAK_REGISTRATION_UNAVAILABLE
        if ((self.complete or coverage_unavailable)
                and self.work.started_peak_temporary_byte_bound!=self.work.peak_temporary_byte_bound):
            raise ValueError('complete Frame registration lost its admitted memory peak')
        if (self.complete or coverage_unavailable) and (len(self.registrations) != self.budget.frame_count
                or any(not association.complete for item in self.registrations
                       for association in item.peak_associations)
                or any(item.registered.coherent_role_work is None for item in self.registrations)
                or any(item.registered.membership_receipt is None
                       or item.registered.membership_receipt.state != MembershipState.COMPLETE
                       for item in self.registrations)
                or top > self.budget.maximum_registered_runs_per_role
                or bottom > self.budget.maximum_registered_runs_per_role or remaining < 0
                or self.work.peak_temporary_byte_bound + self.budget.following_reserved_temporary_bytes
                   > self.budget.maximum_temporary_bytes):
            raise ValueError('complete Frame registration stage lost its full bounded raw universe')
        if self.complete or coverage_unavailable:
            covered = all(item.peak_associations_complete for item in self.registrations)
            if covered != self.complete:
                raise ValueError('Frame registration changed its independent peak coverage outcome')


@dataclass(frozen=True)
class PhotoFrameRegistrationCheckpoint:
    """Small chronological root; registration bodies remain stored only once."""

    budget: PhotoFrameCrossBudget
    work: PhotoFrameCrossWork
    failure_kind: PhotoFrameCrossFailureKind | None


@dataclass(frozen=True)
class PhotoFrameCrossCollection:
    budget: PhotoFrameCrossBudget
    interpretation_scope: PhotoFrameInterpretationScope
    frame_scopes: tuple[PhotoFrameMeasurementScope,...]
    registrations: tuple[PhotoFrameCrossRegistration,...]
    assessments: tuple[PhotoFrameCrossAssessment,...]
    work: PhotoFrameCrossWork
    failure_kind: PhotoFrameCrossFailureKind | None
    registration_checkpoint: PhotoFrameRegistrationCheckpoint | None = None
    lattice_domain_input: QualifiedLatticePhotoFrameInput | None = None
    unregistered_peak_associations: tuple[tuple[NativePhotoPeakAssociation, ...], ...] = ()
    material_membership: NativePhotoMaterialStageEvidence | None = None
    scoped_texture: ScopedPhotoTextureStage | None = None
    scoped_exterior: ScopedPhotoExteriorStage | None = None
    scoped_stock_front: ScopedStockFrontStage | None = None

    @property
    def peak_associations(self):
        return tuple(item.peak_associations for item in self.registrations)+self.unregistered_peak_associations

    @property
    def live_retained_byte_bound(self):
        return (self.work.domain_proof_retained_byte_bound+self.work.native_peak_association_retained_byte_bound
                +self.work.material_retained_byte_bound
                +sum(item.retained_byte_bound for item in self.registrations)
                +sum(65536+128*len(scope.registered_trace_coordinates_px)
                     for scope in self.frame_scopes[len(self.registrations):])
                +self.work.solver_retained_byte_bound)

    @property
    def early_registration_stage(self):
        checkpoint = self.registration_checkpoint
        return None if checkpoint is None else PhotoFrameCrossRegistrationStage(
            checkpoint.budget, self.frame_scopes, self.registrations,
            checkpoint.work, checkpoint.failure_kind, self.lattice_domain_input,
            self.unregistered_peak_associations)

    @property
    def complete(self):
        return self.failure_kind is None

    @property
    def frozen_member_fits(self):
        return tuple(assessment.member_fits for assessment in self.assessments) if self.complete else ()

    @property
    def membership_visit_count(self):
        return self.budget.initial_membership_visit_count+sum(scope.work.visited_count
            for item in self.registrations if item.registered.membership_receipt is not None
            for scope in item.registered.membership_receipt.scopes)

    @property
    def compatible_pair_count(self):
        return self.budget.initial_compatible_pair_count+sum(item.competition.receipt.compatible_pair_count
                                                           for item in self.assessments)

    @property
    def evaluated_fit_count(self):
        return self.budget.initial_evaluated_fit_count+sum(item.competition.receipt.evaluated_fit_count
                                                         for item in self.assessments)

    def __post_init__(self):
        if not isinstance(self.interpretation_scope, PhotoFrameInterpretationScope):
            raise TypeError('Frame Cross collection requires its original interpretation scope')
        budget=self.budget
        material=self.material_membership
        texture = self.scoped_texture
        exterior = self.scoped_exterior
        stock_front = self.scoped_stock_front
        stages = tuple(item for item in (material, texture, exterior, stock_front) if item is not None)
        if (material is not None and not isinstance(material, NativePhotoMaterialStageEvidence)
                or texture is not None and not isinstance(texture, ScopedPhotoTextureStage)
                or exterior is not None and not isinstance(exterior, ScopedPhotoExteriorStage)
                or stock_front is not None and not isinstance(stock_front, ScopedStockFrontStage)
                or stages and self.interpretation_scope != PhotoFrameInterpretationScope.RESOLVED_PHASE
                or self.work.material_value_visit_bound != sum(item.value_visits for item in stages)
                or self.work.material_retained_byte_bound != sum(item.retained_bytes for item in stages)):
            raise ValueError("Frame Cross material proof changed its source pool")
        stage = self.early_registration_stage
        registration_budget = budget if stage is None else stage.budget
        _validate_registration_ledger(registration_budget, self.frame_scopes, self.registrations,
                                      self.work, self.lattice_domain_input, self.unregistered_peak_associations,
                                      failure_kind=self.failure_kind)
        original_scopes = {scope.scope_id for scope in self.frame_scopes}
        legacy_attempts = {} if material is None else {
            scope_id: tuple(proof for item in material.attempts if item.plan.scope_id == scope_id
                            for proof in item.refutations)
            for scope_id in {item.plan.scope_id for item in material.attempts}
        }
        texture_attempts = {} if texture is None else {item.scope_id: item for item in texture.attempts}
        exterior_scopes = set() if exterior is None else {read.plan.scope_id for read in exterior.reads}
        exterior_refutations = {} if exterior is None else {
            scope_id: tuple(item for item in exterior.edge_refutations if item.scope_id == scope_id)
            for scope_id in {item.scope_id for item in exterior.edge_refutations}
        }
        stock_scopes = set() if stock_front is None else {attempt.scope_id for attempt in stock_front.attempts}
        stock_refutations = {} if stock_front is None else {
            scope_id: tuple(item for item in stock_front.edge_refutations if item.scope_id == scope_id)
            for scope_id in {item.scope_id for item in stock_front.edge_refutations}
        }
        if (not (set(legacy_attempts) | set(texture_attempts) | exterior_scopes | stock_scopes) <= original_scopes
                or not set(exterior_refutations) <= exterior_scopes
                or not set(stock_refutations) <= stock_scopes):
            raise ValueError("Frame Cross material proof changed its original photo scopes")
        for assessment in self.assessments:
            scope_id = assessment.registration.scope.scope_id
            attempt = texture_attempts.get(scope_id)
            groups = legacy_attempts.get(scope_id, ())
            if attempt is not None:
                groups = tuple(dict.fromkeys((*groups, *attempt.group_refutations)))
            edges = (*(attempt.edge_refutations if attempt is not None else ()),
                     *exterior_refutations.get(scope_id, ()), *stock_refutations.get(scope_id, ()))
            measured = (() if scope_id not in exterior_refutations else tuple(read.plan.observation_id
                for read in exterior.reads if read.plan.scope_id == scope_id and read.front is not None))
            if (assessment.material_refutations and assessment.material_refutations != groups
                    or (assessment.edge_refutations or measured) and assessment.edge_refutations != edges
                    or assessment.independently_measured_enclosing_edges != measured):
                raise ValueError("Frame Cross borrowed material proof from another competition")
        top = budget.initial_top_run_count + sum(item.registered.registered_top_run_count for item in self.registrations)
        bottom = budget.initial_bottom_run_count + sum(item.registered.registered_bottom_run_count for item in self.registrations)
        observations = budget.initial_solver_observation_count + sum(len(project_cross_solver_bindings(
            (*item.registered.top_bindings, *item.registered.bottom_bindings))) for item in self.registrations)
        remaining = MAXIMUM_MEMBERSHIP_VISITS - self.membership_visit_count
        if stage is not None:
            _validate_following_budget(stage, budget)
            required = budget.prior_peak_temporary_bytes + stage.started_retained_byte_bound
            if self.work.solver_retained_byte_bound:
                required = max(required, budget.prior_peak_temporary_bytes
                    + self.work.retained_byte_bound+self.work.solver_retained_byte_bound)
            if self.work.peak_temporary_byte_bound < max(required, stage.work.peak_temporary_byte_bound):
                raise ValueError('Frame Cross collection dropped its chronological memory peak')
        if len(self.assessments)>len(self.registrations):
            raise ValueError('Frame Cross collection exposed an unplanned Frame prefix')
        pairs=budget.maximum_compatible_pairs-budget.initial_compatible_pair_count
        fits=budget.maximum_evaluated_fits-budget.initial_evaluated_fit_count
        for index,item in enumerate(self.assessments):
            if (item.registration!=self.registrations[index]
                    or item.cross_input.maximum_compatible_pairs!=pairs
                    or item.cross_input.maximum_evaluated_fits!=fits):
                raise ValueError('Frame Cross solver reset its shared pair or fit allowance')
            pairs-=item.competition.receipt.compatible_pair_count
            fits-=item.competition.receipt.evaluated_fit_count
        coverage_unavailable = self.failure_kind == PhotoFrameCrossFailureKind.PEAK_REGISTRATION_UNAVAILABLE
        if ((self.complete or coverage_unavailable)
                and self.work.started_peak_temporary_byte_bound!=self.work.peak_temporary_byte_bound):
            raise ValueError('complete Frame Cross collection lost its admitted memory peak')
        if (self.complete or coverage_unavailable) and (
                len(self.registrations)!=budget.frame_count or len(self.assessments)!=budget.frame_count
                or any(not association.complete for item in self.registrations
                       for association in item.peak_associations)
                or any(item.registered.coherent_role_work is None for item in self.registrations)
                or any(item.registered.membership_receipt.state!=MembershipState.COMPLETE for item in self.registrations)
                or top>budget.maximum_registered_runs_per_role or bottom>budget.maximum_registered_runs_per_role
                or observations>budget.maximum_fitted_observations or remaining<0 or pairs<0 or fits<0
                or self.work.peak_temporary_byte_bound>budget.maximum_temporary_bytes):
            raise ValueError('complete Frame Cross batch lacks full independent bounded coverage')
        if self.complete and (any(item.member_fits is None for item in self.assessments)
                or any(not item.peak_associations_complete for item in self.registrations)
                or sum(len(item.member_fits) for item in self.assessments)>MAX_CROSS_PAIRS):
            raise ValueError('complete Frame Cross batch lacks full independent bounded coverage')
        if coverage_unavailable and all(item.peak_associations_complete for item in self.registrations):
            raise ValueError('Frame Cross batch changed its independent peak coverage outcome')


def _validate_following_budget(stage, budget):
    original = stage.budget
    unchanged = ('frame_count', 'initial_top_run_count', 'initial_bottom_run_count',
        'maximum_registered_runs_per_role', 'maximum_fitted_observations',
        'maximum_compatible_pairs', 'maximum_evaluated_fits', 'maximum_temporary_bytes')
    if (not isinstance(budget, PhotoFrameCrossBudget)
            or any(getattr(budget, name) != getattr(original, name) for name in unchanged)
            or original.initial_membership_visit_count or original.initial_retained_scope_bytes
            or original.initial_compatible_pair_count or original.initial_evaluated_fit_count
            or budget.initial_solver_observation_count < original.initial_solver_observation_count
            or budget.initial_membership_visit_count + stage.own_membership_visit_count > MAXIMUM_MEMBERSHIP_VISITS
            or budget.maximum_coherent_role_value_visits > max(0,
                original.maximum_coherent_role_value_visits-stage.work.source_value_visit_bound)
            or budget.prior_peak_temporary_bytes < original.prior_peak_temporary_bytes):
        raise ValueError('later global Cross work reset its earlier native registration budget')


def validate_photo_frame_following_membership(stage, membership):
    """Bind the later full-query search to the actual earlier allocation."""
    if (not isinstance(stage, PhotoFrameCrossRegistrationStage) or not isinstance(membership, MembershipReceipt)
            or membership.native_fit_prefix is not None
            or membership.initial_visit_budget != MAXIMUM_MEMBERSHIP_VISITS-stage.own_membership_visit_count
            or membership.initial_retained_scope_prefix_bytes != stage.started_retained_byte_bound):
        raise ValueError('global membership lost the preceding native registration work')


def photo_frame_following_support_memory_bound(maximum_temporary_bytes, stage,
        late_measurement_temporary_bytes, phase_peak_temporary_bytes, membership_peak_temporary_bytes,
        *, projection_snapshot_bytes=0):
    """Reserve retained late inputs while earlier native registration stays alive."""
    if stage is None:
        return max(0, maximum_temporary_bytes-projection_snapshot_bytes)
    return max(0, maximum_temporary_bytes-stage.started_retained_byte_bound-max(
        late_measurement_temporary_bytes, phase_peak_temporary_bytes, membership_peak_temporary_bytes))


def _registration_storage_bound(prepared):
    # Inputs/raw identities are borrowed. Reserve all <=3R fitted lines and
    # family receipts, their complete raw/vertex tuples and membership output.
    # This bound is frozen before numerical fitting, including failed fits.
    runs=len(cross_registration_runs(prepared.profile))
    raw=len(prepared.top.transitions)+len(prepared.bottom.transitions)
    paths=sum(len(parent.eligible_path_indices) for parent in prepared.peak_associations)
    return _registration_cardinality_storage_bound(runs,raw,paths)


def _registration_cardinality_storage_bound(run_count,raw_count,native_peak_path_count):
    """Pre-fit bodies plus the full raw-set coverage guard and path indices.

    Canonical coverage retention reuses an equal original union object and
    keeps at most R observations. Original 3R bodies remain sufficient; the
    guard's R raw sets and all R*L returned path-index references are extra.
    """
    if any(type(value) is not int or value<0
           for value in (run_count,raw_count,native_peak_path_count)):
        raise ValueError('native registration storage requires complete cardinalities')
    fit_count = min(run_count, native_peak_path_count)
    extra=(4096+128*(run_count+1)*(raw_count+1)+64*run_count*native_peak_path_count
           +fit_count*(8192+256*raw_count)
           if native_peak_path_count else 0)
    return (65536+64*raw_count+3*run_count*(8192+512*raw_count+128*run_count)
            +cross_anchor_competition_parent_storage_bound(run_count,raw_count)+extra)


def _registration_metadata_work_bound(run_count, raw_count, native_peak_path_count=0, trace_count=0):
    """Prepay canonical registration/parent metadata; membership is separate."""
    if any(type(value) is not int or value<0
           for value in (run_count,raw_count,native_peak_path_count,trace_count)):
        raise ValueError('anchor metadata requires complete original run and raw counts')
    input_sort=max(1,(run_count+raw_count+1).bit_length())
    # The additional fixed 512 visits cover construction, both role-budget
    # comparisons and all chronological prefix checks/replays. Variable
    # parent/group metadata remains separately admitted after fitting.
    # At most R canonical members/groups inspect L complete native paths.
    # Each raw-set/whole-observation comparison reads O(P+R) bounded scalar
    # slots, including existing fit receipts and <=2P+4 joint vertices. This
    # pays structural equality and repeated typed checks.
    coverage=(128*(run_count+1)*(raw_count+run_count+1)*(native_peak_path_count+1)
              if native_peak_path_count else 0)
    # Each eligible path contributes at most one point per trace. Its exact
    # clipped polygon has at most 2T+4 edges, each sorted/swept once.
    path_size = min(raw_count, trace_count) + 2
    fits = min(run_count, native_peak_path_count)
    numerical = 256 * fits * path_size**2 * path_size.bit_length()
    return 1536+128*(run_count+1)*(raw_count+run_count+1)*input_sort+coverage+numerical


def _advance_native_fit_prefix(prefix,receipt):
    """Charge every completed union conservatively in its original role.

    New unions debit both fit categories even when no constrained fallback
    was needed. No future Frame or another role supplies credit.
    """
    if receipt.state!=MembershipState.COMPLETE or receipt.native_fit_prefix!=prefix:
        raise ValueError('native fit credit requires the exact complete earlier receipt')
    runs=tuple(prior+budget.registered_run_count for prior,budget in zip(
        prefix.prior_registered_run_counts,receipt.fit_budgets,strict=True))
    fits=tuple(prior+budget.original_fit_count+budget.additional_union_count
               for prior,budget in zip(prefix.prior_fit_attempt_counts,receipt.fit_budgets,strict=True))
    constrained=tuple(prior+budget.original_constrained_fit_count+budget.additional_union_count
                     for prior,budget in zip(prefix.prior_constrained_fit_attempt_counts,receipt.fit_budgets,strict=True))
    if any(not run<=fit<=3*run or con>2*run or con>fit-run
           for run,fit,con in zip(runs,fits,constrained,strict=True)):
        raise ValueError('native fit prefix exceeded its original cumulative 3R/2R allowance')
    return runs,fits,constrained


def _coherent_role_preview_bytes(registrations):
    return 8192+128*sum(len(item.registered.observations) for item in registrations)+1024*len(registrations)


def _coherent_role_source_allowance(prepared, *, before_membership=False):
    measurement=prepared.measurement_work
    remaining=(prepared.measurement_plan.pixel_bounds.max_pixel_queries-measurement.pixel_query_count
               -measurement.peak_source_value_visit_bound)
    if before_membership:
        # The current source receipt includes the earlier Frame batch and
        # later association/continuity. Restore exactly that chronological pool.
        remaining+=measurement.photo_frame_cross_role_value_visit_bound
        association=measurement.coarse_native_association_work
        continuity=measurement.native_continuity_work
        remaining+=0 if association is None else association.value_visit_bound
        remaining+=0 if continuity is None else continuity.value_visit_bound+continuity.pixel_query_count
    return max(0,remaining)


def _validate_coherent_role_original_inputs(batch, per_side_raw_counts):
    registrations=batch.registrations
    work=batch.work
    children=tuple(item.registered.coherent_role_work for item in registrations)
    preview=work.coherent_role_planning_value_visit_bound
    expected_preview=sum(coherent_cross_role_planning_bound(len(item.registered.observations),
        len(item.registered.top_bindings)+len(item.registered.bottom_bindings)) for item in registrations)
    allowance=batch.budget.maximum_coherent_role_value_visits-work.anchor_competition_metadata_visit_bound
    if not preview:
        if registrations and registrations[-1].registered.membership_receipt is None:
            # Its final canonical body survives an explicit second-stage
            # refusal. No coherent planning or membership was executed there.
            return
        if (batch.failure_kind == PhotoFrameCrossFailureKind.SOURCE_VALUE_BOUND_EXCEEDED
                and (registrations and expected_preview<=allowance
                     or not registrations and sum(work.anchor_competition_metadata_plan_visit_bounds)
                         <=batch.budget.maximum_coherent_role_value_visits)):
            raise ValueError('Frame coherent planning refused an available original source allowance')
        return
    original_bounds=tuple(bound-(0 if child is None else child.requested_retained_byte_bound)
        for bound,child in zip(work.registration_retained_byte_bounds,children,strict=True))
    base_bounds=tuple(bound-(item.membership_admission.retained_byte_bound
        if item.membership_admission.admitted else 0)
        for bound,item in zip(original_bounds,registrations,strict=True))
    live_bounds=_registration_live_bounds(base_bounds,registrations,include_coherent=False)
    metadata_bytes=_coherent_role_preview_bytes(registrations)
    preview_peak=(batch.budget.prior_peak_temporary_bytes+work.domain_proof_retained_byte_bound
                  +work.native_peak_association_retained_byte_bound
                  +sum(live_bounds)+metadata_bytes)
    if preview_peak+batch.budget.following_reserved_temporary_bytes>batch.budget.maximum_temporary_bytes:
        if (any(child is not None for child in children)
                or batch.failure_kind != PhotoFrameCrossFailureKind.MEMORY_BOUND_EXCEEDED
                or work.peak_temporary_byte_bound<preview_peak):
            raise ValueError('Frame coherent planning lost its complete metadata admission')
        return
    plans=[]
    for index,item in enumerate(registrations):
        # These are length-only forecast inputs, not measurement/proof inputs.
        # Raw identities and original queries are checked by the caller below.
        traces=item.scope.registered_trace_coordinates_px
        lengths=tuple(SimpleNamespace(transitions=range(count),
            query=SimpleNamespace(trace_positions_px=traces)) for count in per_side_raw_counts[index])
        bindings=(*item.registered.top_bindings,*item.registered.bottom_bindings)
        plans.append(coherent_cross_role_resource_bounds(item.registered.observations,bindings,lengths))
    total=expected_preview+sum(coherent_cross_role_planning_bound(len(item.registered.observations),
        len(item.registered.top_bindings)+len(item.registered.bottom_bindings))+plan[0]
        for item,plan in zip(registrations,plans,strict=True))
    if not any(child is not None for child in children):
        if total>allowance:
            if batch.failure_kind != PhotoFrameCrossFailureKind.SOURCE_VALUE_BOUND_EXCEEDED:
                raise ValueError('Frame coherent batch lost its complete source-value refusal')
            return
        requested_peak=preview_peak+sum(plan[1] for plan in plans)+max(plan[2] for plan in plans)
        if (requested_peak+batch.budget.following_reserved_temporary_bytes<=batch.budget.maximum_temporary_bytes
                or batch.failure_kind != PhotoFrameCrossFailureKind.MEMORY_BOUND_EXCEEDED
                or work.peak_temporary_byte_bound<requested_peak):
            raise ValueError('Frame coherent batch lost its complete memory refusal')
        return
    for index,(item,child,plan) in enumerate(zip(registrations,children,plans,strict=True)):
        scope=item.scope
        if (child.query_ids != (scope.original_top_query.query_id,scope.original_bottom_query.query_id)
                or child.input_observation_ids != tuple(value.observation_id for value in item.registered.observations)
                or child.raw_transition_counts != per_side_raw_counts[index]
                or child.trace_counts != (len(scope.registered_trace_coordinates_px),)*2
                or child.observation_counts != plan[3] or child.parent_reference_counts != plan[4]
                or child.requested_planning_value_visit_bound != coherent_cross_role_planning_bound(
                    len(item.registered.observations),len(item.registered.top_bindings)+len(item.registered.bottom_bindings))
                or child.requested_projection_value_visit_bound != plan[0]
                or child.requested_retained_byte_bound != plan[1]
                or child.requested_scratch_byte_bound != plan[2]):
            raise ValueError('Frame coherent work changed its complete original raw scope or resource forecast')
    if work.coherent_role_value_visit_bound != total:
        raise ValueError('Frame coherent batch changed its paid preview and child fees')


def validate_photo_frame_collection_parent(prepared,batch,*,additional_retained_temporary_bytes=0):
    """Check immutable provenance without repeating tracking or numerical fits."""
    from .template_runtime_model import template_pre_frame_live_temporary_bytes
    if type(additional_retained_temporary_bytes) is not int or additional_retained_temporary_bytes<0:
        raise ValueError('Frame Cross collection retained allocation must be nonnegative')
    phase=prepared.phase_competition
    original=prepared.cross_input
    cross=prepared.cross_competition
    work=prepared.cross_registration_work
    membership=work.membership
    expected=PhotoFrameCrossBudget(prepared.output_slot_count,original.registered_top_run_count,
        original.registered_bottom_run_count,original.fitted_observation_count,
        0 if membership is None else sum(scope.work.visited_count for scope in membership.scopes),
        cross.receipt.compatible_pair_count,cross.receipt.evaluated_fit_count,
        0 if membership is None else sum(scope.retained_bytes for scope in membership.scopes),
        template_pre_frame_live_temporary_bytes(prepared)+additional_retained_temporary_bytes,
        original.maximum_registered_runs_per_role,original.maximum_fitted_observations,
        original.maximum_compatible_pairs,original.maximum_evaluated_fits,
        prepared.measurement_plan.pixel_bounds.max_peak_temporary_bytes,
        _coherent_role_source_allowance(prepared))
    if (not isinstance(batch,PhotoFrameCrossCollection) or batch.budget!=expected
            or batch.interpretation_scope != photo_frame_interpretation_scope(phase)
            or prepared.phase_input.source_domain is None):
        raise ValueError('Frame Cross collection changed its original lane budget or interpretation scope')
    stage = batch.early_registration_stage
    if stage is None:
        _validate_registration_original_inputs(prepared, batch)
    else:
        validate_photo_frame_registration_parent(prepared, stage)
    coarse=tuple(binding for binding in (*prepared.top_cross_bindings,*prepared.bottom_cross_bindings)
                 if binding.coarse_side_fact is not None)
    proof_visits = (photo_frame_native_direction_proof_bounds(batch.registrations, coarse)[0]
                    if batch.work.solver_retained_byte_bound else 0)
    if batch.work.native_direction_proof_visit_bound != proof_visits:
        raise ValueError('Frame Cross work changed its full native direction proof reservation')
    checkpoint = batch.registration_checkpoint
    if (checkpoint is not None
            and batch.work.planning_visit_bound != checkpoint.work.planning_visit_bound + proof_visits):
        raise ValueError('Frame Cross work changed its original registration or direction planning')
    for item in batch.assessments:
        actual=item.cross_input
        expected_input=photo_frame_cross_input(original,item.registration,coarse,
            maximum_compatible_pairs=actual.maximum_compatible_pairs,maximum_evaluated_fits=actual.maximum_evaluated_fits)
        if actual!=expected_input:
            raise ValueError('Frame Cross input lost a local or original coarse interpretation')


def _registration_planning_bound(sequence_edges, measurements, frame_count):
    return 4*len(sequence_edges)+sum((8*frame_count+1)*len(item.query.trace_positions_px)
        +(2*frame_count+1)*len(item.transitions) for item in measurements)


def _registration_domains(phase, source_width_authority, sequence_edges, *, source_extent, width_axis,
                          budget, separator_rails=None):
    """Admit the single new shared input before constructing or projecting it."""
    domains = native_photo_frame_domains(phase.best, phase.direct_role_binding_authority, sequence_edges,
        source_extent=source_extent, width_axis=width_axis, source_width_authority=source_width_authority,
        separator_rails=separator_rails)
    if domains:
        return None, domains, 0, 0, False
    lattice = getattr(phase, 'global_lattice_authority', None)
    bounds = lattice_photo_frame_input_bounds(phase.best, lattice, sequence_edges)
    scope_arguments = {}
    if bounds is None and phase.status == PhaseFitStatus.RESOLVED:
        # A supported pre-Cross Grid can own reference-coordinate ranges
        # without direct rank three. It supplies measurement scope only;
        # preserve every original direct/ordered path when already available.
        scope_arguments = {
            'nominal_grid_evidence': getattr(phase, 'calibrated_nominal_grid_evidence', None),
            'phase_status': phase.status,
        }
        bounds = lattice_photo_frame_input_bounds(
            phase.best, lattice, sequence_edges, **scope_arguments)
    visits, retained = (0, 0) if bounds is None else bounds
    if bounds is not None and (budget.prior_peak_temporary_bytes + retained
            + budget.following_reserved_temporary_bytes > budget.maximum_temporary_bytes):
        return None, (), visits, retained, True
    body, domains = prepare_lattice_photo_frame_domains(phase.best, phase.direct_role_binding_authority,
        lattice, sequence_edges, source_extent=source_extent, width_axis=width_axis,
        separator_rails=separator_rails, allow_direct_boundary_envelope=phase.status == PhaseFitStatus.RESOLVED,
        **scope_arguments)
    if body is not None and (body.planning_visit_bound, body.retained_byte_bound) != bounds:
        raise ValueError('Frame lattice proof changed its admitted original-input bounds')
    return body, domains, visits, retained, False


def _validate_registration_original_inputs(prepared, batch):
    phase = prepared.phase_competition
    body, expected_domains, visits, _retained, _memory_failure = _registration_domains(
        phase, prepared.source_frame_width_authority, prepared.sequence_edges,
        source_extent=prepared.phase_input.source_domain.source_extent, width_axis=prepared.width_axis,
        budget=batch.budget, separator_rails=prepared.measurement_work.native_separator_rail_stage)
    measurements={item.query.purpose:item for item in prepared.measurement_sets
                  if item.query.purpose in (QueryPurpose.TOP_CORRIDOR,QueryPurpose.BOTTOM_CORRIDOR)}
    if (batch.lattice_domain_input != body or batch.work.domain_proof_visit_bound != visits
            or batch.work.domain_proof_retained_byte_bound != (0 if body is None else body.retained_byte_bound)
            or batch.work.planning_visit_bound != (visits
                + batch.work.native_direction_proof_visit_bound) + _registration_planning_bound(
                prepared.sequence_edges, measurements.values(), batch.budget.frame_count)):
        raise ValueError('Frame Cross collection changed its original lattice proof or planning work')
    if batch.frame_scopes and tuple(scope.domain for scope in batch.frame_scopes)!=expected_domains:
        raise ValueError('Frame Cross collection changed its original native edges or role facts')
    if not batch.frame_scopes:
        return
    top,bottom=measurements[QueryPurpose.TOP_CORRIDOR],measurements[QueryPurpose.BOTTOM_CORRIDOR]
    for scope in batch.frame_scopes:
        if scope.original_top_query!=top.query or scope.original_bottom_query!=bottom.query:
            raise ValueError('Frame Cross collection replaced an original complete query')
    from .photo_frame_polarity_tracking import (
        photo_frame_tracking_work_bound, photo_frame_tracking_preflight_bytes,
    )
    tracking=0
    raw_counts=[];trace_counts=[];per_side_raw_counts=[]
    for scope in batch.frame_scopes:
        traces=frozenset(scope.registered_trace_coordinates_px)
        counts=tuple(sum(point.trace_coordinate_px in traces for point in measurement.transitions)
                     for measurement in (top,bottom))
        tracking+=sum(photo_frame_tracking_work_bound(count,len(traces)) for count in counts)
        raw_counts.append(sum(counts));trace_counts.append(2*len(traces))
        per_side_raw_counts.append(counts)
    if batch.work.tracked_frame_count and batch.work.tracking_work_bound!=tracking:
        raise ValueError('Frame Cross work changed the complete original-query tracking bound')
    if batch.work.tracked_frame_count:
        required=(batch.budget.prior_peak_temporary_bytes+batch.work.domain_proof_retained_byte_bound
                  +photo_frame_tracking_preflight_bytes(raw_counts,trace_counts))
        if min(batch.work.peak_temporary_byte_bound,batch.work.started_peak_temporary_byte_bound)<required:
            raise ValueError('Frame Cross work dropped simultaneous signed tracking profiles')
        if len(batch.frame_scopes) != len(batch.peak_associations):
            raise ValueError('Frame peak association lost one original complete photo view')
        for scope,pair in zip(batch.frame_scopes,batch.peak_associations,strict=True):
            for association,measurement in zip(pair,(top,bottom),strict=True):
                validate_native_photo_peak_association(association,measurement,
                    registered_traces=scope.registered_trace_coordinates_px,
                    reference_trace_px=scope.domain.common_interior_px.center)
    for item in batch.registrations:
        traces=frozenset(item.scope.registered_trace_coordinates_px)
        raw=tuple(sorted((point.transition_id for measurement in (top,bottom) for point in measurement.transitions
                          if point.trace_coordinate_px in traces),key=str))
        if item.original_transition_ids!=raw:
            raise ValueError('Frame Cross registration dropped or borrowed an original native raw peak')
    _validate_coherent_role_original_inputs(batch,per_side_raw_counts)


def photo_frame_registration_budget(*, frame_count, registration, maximum_registered_runs_per_role,
        maximum_fitted_observations, maximum_compatible_pairs, maximum_evaluated_fits,
        maximum_temporary_bytes, maximum_coherent_role_value_visits,
        prior_peak_temporary_bytes, following_reserved_temporary_bytes=0):
    """Freeze the pre-membership allowance without any Cross solve."""
    identities = (None if registration.membership_receipt is None
                  else frozenset(registration.membership_receipt.original_observation_ids))
    bindings = tuple(item for item in (*registration.top_bindings, *registration.bottom_bindings)
                     if identities is None or item.observation_id in identities)
    return PhotoFrameCrossBudget(frame_count, registration.registered_top_run_count,
        registration.registered_bottom_run_count, len(project_cross_solver_bindings(bindings)),
        0, 0, 0, 0, prior_peak_temporary_bytes, maximum_registered_runs_per_role,
        maximum_fitted_observations, maximum_compatible_pairs, maximum_evaluated_fits,
        maximum_temporary_bytes, maximum_coherent_role_value_visits, following_reserved_temporary_bytes)


def validate_photo_frame_registration_parent(prepared, stage):
    from .template_runtime_model import photo_frame_early_live_temporary_bytes

    original = prepared.cross_input
    measurement = prepared.measurement_work
    early_peak = photo_frame_early_live_temporary_bytes(measurement,
        prepared.phase_competition.receipt.peak_temporary_bytes, prepared.base_cross_registration)
    expected = photo_frame_registration_budget(frame_count=prepared.output_slot_count,
        registration=prepared.base_cross_registration,
        maximum_registered_runs_per_role=original.maximum_registered_runs_per_role,
        maximum_fitted_observations=original.maximum_fitted_observations,
        maximum_compatible_pairs=original.maximum_compatible_pairs,
        maximum_evaluated_fits=original.maximum_evaluated_fits,
        maximum_temporary_bytes=prepared.measurement_plan.pixel_bounds.max_peak_temporary_bytes,
        maximum_coherent_role_value_visits=_coherent_role_source_allowance(prepared,before_membership=True),
        prior_peak_temporary_bytes=early_peak,
        following_reserved_temporary_bytes=cross_membership_storage_bound(prepared.base_cross_registration,
            next(item for item in prepared.measurement_sets if item.query.purpose == QueryPurpose.TOP_CORRIDOR),
            next(item for item in prepared.measurement_sets if item.query.purpose == QueryPurpose.BOTTOM_CORRIDOR)))
    if stage.budget != expected:
        raise ValueError('native registration changed its pre-membership parent budget')
    validate_photo_frame_following_membership(stage, prepared.cross_registration_work.membership)
    _validate_registration_original_inputs(prepared, stage)


def build_photo_frame_cross_collection(*,phase,source_width_authority,sequence_edges,measurement_sets,
        source_extent,width_axis,original_cross_input,original_cross,original_registration_work,
        coarse_bindings,maximum_temporary_bytes,maximum_coherent_role_value_visits,
        prior_peak_temporary_bytes,registration_stage=None,separator_rails=None):
    """Use one remaining lane budget; no successful Frame prefix is output."""
    if photo_frame_interpretation_scope(phase) is None:
        return None
    measurements={item.query.purpose:item for item in measurement_sets
                  if item.query.purpose in (QueryPurpose.TOP_CORRIDOR,QueryPurpose.BOTTOM_CORRIDOR)}
    if set(measurements)!={QueryPurpose.TOP_CORRIDOR,QueryPurpose.BOTTOM_CORRIDOR}:
        return None
    original=original_cross_input
    membership=original_registration_work.membership
    initial_visits=0 if membership is None else sum(scope.work.visited_count for scope in membership.scopes)
    initial_retained=0 if membership is None else sum(scope.retained_bytes for scope in membership.scopes)
    budget=PhotoFrameCrossBudget(phase.template.count,original.registered_top_run_count,
        original.registered_bottom_run_count,original.fitted_observation_count,initial_visits,
        original_cross.receipt.compatible_pair_count,original_cross.receipt.evaluated_fit_count,
        initial_retained,prior_peak_temporary_bytes,original.maximum_registered_runs_per_role,
        original.maximum_fitted_observations,original.maximum_compatible_pairs,original.maximum_evaluated_fits,
        maximum_temporary_bytes,maximum_coherent_role_value_visits)
    if registration_stage is not None:
        return assess_photo_frame_cross_stage(registration_stage, phase=phase, original_cross_input=original,
            coarse_bindings=coarse_bindings, solver_budget=budget, following_membership=membership)
    stage = register_photo_frame_cross_stage(phase=phase, source_width_authority=source_width_authority,
        sequence_edges=sequence_edges, measurement_sets=measurement_sets, source_extent=source_extent,
        width_axis=width_axis, budget=budget, separator_rails=separator_rails)
    return assess_photo_frame_cross_stage(stage, phase=phase, original_cross_input=original,
        coarse_bindings=coarse_bindings)


def register_photo_frame_cross_stage(*, phase, source_width_authority, sequence_edges, measurement_sets,
                                     source_extent, width_axis, budget, separator_rails=None):
    """Materialize the entire native registration before requesting a solver."""
    # Registration has no placement/output authority. A later Cross context
    # may withhold the phase while retaining these already measured facts.
    if phase.best is None:
        return None
    measurements = {item.query.purpose: item for item in measurement_sets
                    if item.query.purpose in (QueryPurpose.TOP_CORRIDOR, QueryPurpose.BOTTOM_CORRIDOR)}
    if set(measurements) != {QueryPurpose.TOP_CORRIDOR, QueryPurpose.BOTTOM_CORRIDOR}:
        return None
    if not isinstance(budget, PhotoFrameCrossBudget) or budget.frame_count != phase.template.count:
        raise ValueError('Frame registration stage changed its original complete count')
    prior_peak_temporary_bytes = budget.prior_peak_temporary_bytes
    maximum_temporary_bytes = budget.maximum_temporary_bytes
    planning=_registration_planning_bound(sequence_edges, measurements.values(), budget.frame_count)
    scopes=();registrations=[];all_associations=()
    tracked=tracking=0;bounds=();retained=solver_retained=0;peak=started_peak=prior_peak_temporary_bytes
    domain_proof_visits=domain_proof_bytes=peak_retained=0
    coherent_visits=coherent_planning=anchor_metadata_visits=0;anchor_metadata_plan=()
    lattice_domain_input=None
    def result(failure):
        return PhotoFrameCrossRegistrationStage(budget,scopes,tuple(registrations),
            PhotoFrameCrossWork(planning,tracking,tracked,bounds,retained,peak,solver_retained,started_peak,
                domain_proof_visits,domain_proof_bytes,
                coherent_role_value_visit_bound=coherent_visits,
                coherent_role_planning_value_visit_bound=coherent_planning,
                native_peak_association_retained_byte_bound=peak_retained,
                anchor_competition_metadata_visit_bound=anchor_metadata_visits,
                anchor_competition_metadata_plan_visit_bounds=anchor_metadata_plan),failure,lattice_domain_input,
                all_associations[len(registrations):])
    lattice_domain_input,domains,domain_proof_visits,planned_domain_bytes,memory_failure = _registration_domains(
        phase,source_width_authority,sequence_edges,source_extent=source_extent,width_axis=width_axis,budget=budget,
        separator_rails=separator_rails)
    planning+=domain_proof_visits
    peak=max(peak,prior_peak_temporary_bytes+planned_domain_bytes)
    if memory_failure:
        return result(PhotoFrameCrossFailureKind.MEMORY_BOUND_EXCEEDED)
    if lattice_domain_input is not None:
        domain_proof_bytes=lattice_domain_input.retained_byte_bound
        retained=domain_proof_bytes
        started_peak=max(started_peak,prior_peak_temporary_bytes+domain_proof_bytes)
    if not domains:
        return result(PhotoFrameCrossFailureKind.NATIVE_DOMAINS_UNAVAILABLE)
    if budget.frame_count*sum(len(item.query.trace_positions_px) for item in measurements.values())>MAX_CROSS_PAIRS:
        return result(PhotoFrameCrossFailureKind.METADATA_BOUND_EXCEEDED)
    views=photo_frame_measurement_views(measurements[QueryPurpose.TOP_CORRIDOR],
                                       measurements[QueryPurpose.BOTTOM_CORRIDOR],domains)
    if not views:
        return result(PhotoFrameCrossFailureKind.REGISTERED_TRACES_UNAVAILABLE)
    raw_counts=tuple(len(top.transitions)+len(bottom.transitions) for top,bottom in views)
    trace_counts=tuple(len(top.query.trace_positions_px)+len(bottom.query.trace_positions_px) for top,bottom in views)
    # Signed views share raw pixels but can retain overlapping point sets.
    # All earlier prepared profiles remain live while the next frame tracks.
    # Preflight their complete prefix, not only the largest single frame.
    from .photo_frame_polarity_tracking import photo_frame_tracking_preflight_bytes
    tracking_storage=photo_frame_tracking_preflight_bytes(raw_counts,trace_counts)
    peak=max(peak,prior_peak_temporary_bytes+domain_proof_bytes+tracking_storage)
    if peak+budget.following_reserved_temporary_bytes>maximum_temporary_bytes:
        return result(PhotoFrameCrossFailureKind.MEMORY_BOUND_EXCEEDED)
    started_peak=peak
    # Independent interiors partition the original source lattice. This
    # additional tracking batch is bounded by one original full-query pass,
    # rather than N full-source passes; all native peaks on each trace remain.
    prepared=[prepare_photo_frame_cross_measurements(top,bottom) for top,bottom in views]
    scopes=tuple(item.scope for item in prepared)
    all_associations=tuple(item.peak_associations for item in prepared)
    peak_retained=sum(item.retained_byte_bound for pair in all_associations for item in pair)
    tracking=sum(item.tracking_work_bound for item in prepared);tracked=budget.frame_count
    bounds=tuple(_registration_storage_bound(item) for item in prepared)
    retained=domain_proof_bytes+peak_retained+sum(bounds)
    peak=max(peak,prior_peak_temporary_bytes+retained+max(bounds,default=0))
    if any(not item.complete for pair in all_associations for item in pair):
        return result(PhotoFrameCrossFailureKind.PEAK_ASSOCIATION_INCOMPLETE)
    top=budget.initial_top_run_count;bottom=budget.initial_bottom_run_count
    for item in prepared:
        runs=cross_registration_runs(item.profile)
        top+=sum(run.role_hint==BoundaryRole.TOP for run in runs)
        bottom+=sum(run.role_hint==BoundaryRole.BOTTOM for run in runs)
    del item,runs
    if top>budget.maximum_registered_runs_per_role or bottom>budget.maximum_registered_runs_per_role:
        return result(PhotoFrameCrossFailureKind.REGISTERED_RUN_BOUND_EXCEEDED)
    if peak+budget.following_reserved_temporary_bytes>maximum_temporary_bytes:
        return result(PhotoFrameCrossFailureKind.MEMORY_BOUND_EXCEEDED)
    started_peak=peak
    anchor_metadata_plan=tuple(_registration_metadata_work_bound(
        len(cross_registration_runs(item.profile)),len(item.top.transitions)+len(item.bottom.transitions),
        sum(len(parent.eligible_path_indices) for parent in item.peak_associations),
        len(item.scope.registered_trace_coordinates_px))
        for item in prepared)
    metadata_visits=sum(anchor_metadata_plan)
    if metadata_visits>budget.maximum_coherent_role_value_visits:
        return result(PhotoFrameCrossFailureKind.SOURCE_VALUE_BOUND_EXCEEDED)
    anchor_metadata_visits=metadata_visits
    base_bounds=bounds
    live_bounds=base_bounds
    membership_persistent=(prior_peak_temporary_bytes+domain_proof_bytes+peak_retained
        +max(base_bounds,default=0)+budget.following_reserved_temporary_bytes)
    pending_base_memory=sum(base_bounds)
    returned_memory=0
    remaining=MAXIMUM_MEMBERSHIP_VISITS-budget.initial_membership_visit_count
    prefix=budget.initial_retained_scope_bytes+domain_proof_bytes+peak_retained
    fit_prefix_counts=((0,0),(0,0),(0,0))
    for index,item in enumerate(prepared):
        fit_prefix=NativeMembershipFitPrefix(item.scope.scope_id,item.scope.domain.frame_ordinal,*fit_prefix_counts)
        registered=register_prepared_photo_frame_cross(item,
            maximum_runs_per_role=budget.maximum_registered_runs_per_role,maximum_membership_visits=remaining,
            initial_retained_scope_prefix_bytes=prefix,
            maximum_membership_temporary_bytes=max(0,maximum_temporary_bytes
                -membership_persistent-pending_base_memory-returned_memory),
            maximum_membership_metadata_visits=budget.maximum_coherent_role_value_visits-anchor_metadata_visits,
            native_fit_prefix=fit_prefix)
        registrations.append(registered)
        admission=registered.membership_admission
        requested_peak=(membership_persistent-budget.following_reserved_temporary_bytes
                        +pending_base_memory+returned_memory+admission.temporary_byte_bound)
        peak=max(peak,requested_peak)
        # No later stage uses this prepared profile. Drop both owners before
        # charging only the immutable returned registration to the next Frame.
        prepared[index]=None
        del item
        pending_base_memory-=base_bounds[index]
        returned_memory+=registered.precoherent_retained_byte_bound
        live_bounds=_registration_live_bounds(base_bounds,registrations,include_coherent=False)
        retained=domain_proof_bytes+peak_retained+sum(live_bounds)
        if not admission.admitted:
            return result(PhotoFrameCrossFailureKind(admission.failure_kind.value))
        anchor_metadata_visits+=admission.metadata_visit_bound
        bounds=(*bounds[:index],bounds[index]+admission.retained_byte_bound,*bounds[index+1:])
        started_peak=max(started_peak,requested_peak)
        receipt=registered.registered.membership_receipt
        remaining-=sum(scope.work.visited_count for scope in receipt.scopes)
        peak=max(peak,prior_peak_temporary_bytes+domain_proof_bytes+peak_retained
            +sum(previous.precoherent_retained_byte_bound for previous in registrations)
            +max((scope.cache_temporary_bytes for scope in receipt.scopes),default=0))
        started_peak=max(started_peak,peak)
        prefix+=registered.precoherent_retained_byte_bound
        if receipt.state!=MembershipState.COMPLETE:
            return result(PhotoFrameCrossFailureKind.MEMBERSHIP_UNAVAILABLE)
        fit_prefix_counts=_advance_native_fit_prefix(fit_prefix,receipt)
        if peak+budget.following_reserved_temporary_bytes>maximum_temporary_bytes:
            return result(PhotoFrameCrossFailureKind.MEMORY_BOUND_EXCEEDED)
    # Original tracking, fits, membership and immutable namespacing finish
    # first. Admit every extra role proof before any Frame may acquire one.
    preview=sum(coherent_cross_role_planning_bound(len(item.registered.observations),
        len(item.registered.top_bindings)+len(item.registered.bottom_bindings)) for item in registrations)
    if preview+anchor_metadata_visits>budget.maximum_coherent_role_value_visits:
        return result(PhotoFrameCrossFailureKind.SOURCE_VALUE_BOUND_EXCEEDED)
    coherent_visits=coherent_planning=preview
    metadata_bytes=_coherent_role_preview_bytes(registrations)
    preview_peak=prior_peak_temporary_bytes+domain_proof_bytes+peak_retained+sum(live_bounds)+metadata_bytes
    peak=max(peak,preview_peak)
    if peak+budget.following_reserved_temporary_bytes>maximum_temporary_bytes:
        return result(PhotoFrameCrossFailureKind.MEMORY_BOUND_EXCEEDED)
    started_peak=peak
    plans=tuple(coherent_cross_role_resource_bounds(item.registered.observations,
        (*item.registered.top_bindings,*item.registered.bottom_bindings),(top,bottom))
        for item,(top,bottom) in zip(registrations,views,strict=True))
    required=preview+sum(coherent_cross_role_planning_bound(len(item.registered.observations),
        len(item.registered.top_bindings)+len(item.registered.bottom_bindings))+plan[0]
        for item,plan in zip(registrations,plans,strict=True))
    if required+anchor_metadata_visits>budget.maximum_coherent_role_value_visits:
        return result(PhotoFrameCrossFailureKind.SOURCE_VALUE_BOUND_EXCEEDED)
    role_retained=sum(plan[1] for plan in plans)
    peak=max(peak,preview_peak+role_retained+max(plan[2] for plan in plans))
    if peak+budget.following_reserved_temporary_bytes>maximum_temporary_bytes:
        return result(PhotoFrameCrossFailureKind.MEMORY_BOUND_EXCEEDED)
    started_peak=peak
    projected=[]
    for item,(top,bottom),plan in zip(registrations,views,plans,strict=True):
        persistent=(prior_peak_temporary_bytes+budget.following_reserved_temporary_bytes+domain_proof_bytes
                    +peak_retained
                    +sum(live_bounds)+role_retained-plan[1]+metadata_bytes)
        updated=apply_coherent_cross_roles(item.registered,top_measurement=top,bottom_measurement=bottom,
            maximum_value_visits=budget.maximum_coherent_role_value_visits-anchor_metadata_visits-coherent_visits,
            maximum_temporary_bytes=maximum_temporary_bytes,persistent_input_bytes=persistent)
        child=updated.coherent_role_work
        if (child is None or child.bound_exceeded
                or child.requested_retained_byte_bound != plan[1]
                or child.requested_scratch_byte_bound != plan[2]
                or child.requested_projection_value_visit_bound != plan[0]):
            raise ValueError('admitted complete Frame coherent batch changed its resource forecast')
        peak=max(peak,persistent+child.peak_temporary_byte_bound-budget.following_reserved_temporary_bytes)
        started_peak=peak
        coherent_visits+=child.value_visit_bound
        projected.append(replace(item,registered=updated))
    if coherent_visits!=required:
        raise ValueError('complete Frame coherent batch changed its paid source work')
    registrations=projected
    bounds=tuple(bound+item.registered.coherent_role_work.requested_retained_byte_bound
                 for bound,item in zip(bounds,registrations,strict=True))
    retained=domain_proof_bytes+peak_retained+sum(_registration_live_bounds(base_bounds,registrations))
    return result(None if all(item.peak_associations_complete for item in registrations)
        else PhotoFrameCrossFailureKind.PEAK_REGISTRATION_UNAVAILABLE)


def assess_photo_frame_cross_stage(stage, *, phase, original_cross_input, coarse_bindings, solver_budget=None,
                                  following_membership=None):
    """Solve a frozen registration once, consuming the later remaining budget."""
    if stage is None:
        return None
    if not isinstance(stage, PhotoFrameCrossRegistrationStage):
        raise TypeError('Frame Cross assessment lost its complete registration stage')
    interpretation_scope = photo_frame_interpretation_scope(phase)
    if interpretation_scope is None or any(not scope.domain.matches_sequence(phase.best)
                                          for scope in stage.frame_scopes):
        raise ValueError('Frame Cross assessment changed its original retained interpretation')
    budget = stage.budget if solver_budget is None else solver_budget
    registration_fields = ('frame_count', 'initial_top_run_count', 'initial_bottom_run_count',
        'initial_membership_visit_count', 'initial_retained_scope_bytes', 'prior_peak_temporary_bytes',
        'maximum_registered_runs_per_role', 'maximum_temporary_bytes', 'maximum_coherent_role_value_visits')
    checkpoint = None
    if following_membership is not None:
        validate_photo_frame_following_membership(stage, following_membership)
        _validate_following_budget(stage, budget)
        if (budget.initial_membership_visit_count != sum(scope.work.visited_count for scope in following_membership.scopes)
                or budget.initial_retained_scope_bytes != sum(scope.retained_bytes for scope in following_membership.scopes)):
            raise ValueError('Frame Cross solver changed its later global membership work')
        checkpoint = PhotoFrameRegistrationCheckpoint(stage.budget, stage.work, stage.failure_kind)
    elif not isinstance(budget, PhotoFrameCrossBudget) or any(
                getattr(budget, name) != getattr(stage.budget, name) for name in registration_fields):
        raise ValueError('Frame Cross solver changed its frozen registration allowance')
    original = original_cross_input
    scopes, registrations = stage.frame_scopes, stage.registrations
    work = stage.work
    planning, tracking, tracked = work.planning_visit_bound, work.tracking_work_bound, work.tracked_frame_count
    bounds, retained = work.registration_retained_byte_bounds, work.retained_byte_bound
    peak, started_peak = work.peak_temporary_byte_bound, work.started_peak_temporary_byte_bound
    solver_retained = 0
    direction_proof_visits = 0
    assessments = []
    prior_peak_temporary_bytes = budget.prior_peak_temporary_bytes
    maximum_temporary_bytes = budget.maximum_temporary_bytes
    if checkpoint is not None:
        peak = max(peak, prior_peak_temporary_bytes+stage.started_retained_byte_bound)
        started_peak = max(started_peak, peak)

    def result(failure):
        return PhotoFrameCrossCollection(budget, interpretation_scope, scopes, registrations, tuple(assessments),
            PhotoFrameCrossWork(planning, tracking, tracked, bounds, retained, peak, solver_retained, started_peak,
                work.domain_proof_visit_bound,work.domain_proof_retained_byte_bound,
                direction_proof_visits,work.coherent_role_value_visit_bound,
                work.coherent_role_planning_value_visit_bound,
                work.native_peak_association_retained_byte_bound,
                work.anchor_competition_metadata_visit_bound,
                work.anchor_competition_metadata_plan_visit_bounds),
            failure, checkpoint, stage.lattice_domain_input,stage.unregistered_peak_associations)

    # Every photo has finished its own bounded registration in this logical
    # failure case. Retain all actual Cross evaluations so other independently
    # closed photos may donate metrology; the uncovered photo gains no members.
    if stage.failure_kind not in (None, PhotoFrameCrossFailureKind.PEAK_REGISTRATION_UNAVAILABLE):
        return result(stage.failure_kind)
    observations=budget.initial_solver_observation_count+sum(len(project_cross_solver_bindings(
        (*item.registered.top_bindings,*item.registered.bottom_bindings))) for item in registrations)
    if observations>budget.maximum_fitted_observations:
        return result(PhotoFrameCrossFailureKind.SOLVER_OBSERVATION_BOUND_EXCEEDED)
    pairs=budget.maximum_compatible_pairs-budget.initial_compatible_pair_count
    fits=budget.maximum_evaluated_fits-budget.initial_evaluated_fit_count
    input_counts=tuple((len(project_cross_solver_bindings(item.registered.top_bindings))
        +sum(binding.role==BoundaryRole.TOP for binding in coarse_bindings),
        len(project_cross_solver_bindings(item.registered.bottom_bindings))
        +sum(binding.role==BoundaryRole.BOTTOM for binding in coarse_bindings)) for item in registrations)
    candidate_bound=min(max(0,pairs)+max(0,fits),sum(2*top*bottom+top+bottom for top,bottom in input_counts))
    trace_bound=max((len(binding.effective_trace_coordinates_px) for item in registrations
        for binding in (*item.registered.top_bindings,*item.registered.bottom_bindings,*coarse_bindings)),default=0)
    direction_proof_visits, direction_proof_bytes, direction_proof_scratch = (
        photo_frame_native_direction_proof_bounds(registrations, coarse_bindings))
    # Reserve attempts that later fail too; successful fit counts alone do
    # not bound the native parent scans. All storage uses the original pool.
    if candidate_bound:
        planning += direction_proof_visits
    else:
        direction_proof_visits = 0
    solver_retained = (candidate_bound * (8192 + direction_proof_bytes + 256 * trace_bound)
                       + (direction_proof_scratch if candidate_bound else 0))
    retained+=solver_retained
    peak=max(peak,prior_peak_temporary_bytes+retained+solver_retained)
    if peak>maximum_temporary_bytes:
        return result(PhotoFrameCrossFailureKind.MEMORY_BOUND_EXCEEDED)
    started_peak=peak
    for item in registrations:
        if min(pairs,fits)<=0:
            return result(PhotoFrameCrossFailureKind.CROSS_BOUND_EXCEEDED)
        assessed=assess_photo_frame_cross(original,item,coarse_bindings,
            maximum_compatible_pairs=pairs,maximum_evaluated_fits=fits)
        assessments.append(assessed)
        pairs-=assessed.competition.receipt.compatible_pair_count
        fits-=assessed.competition.receipt.evaluated_fit_count
        if pairs<0 or fits<0:
            return result(PhotoFrameCrossFailureKind.CROSS_BOUND_EXCEEDED)
    if stage.failure_kind == PhotoFrameCrossFailureKind.PEAK_REGISTRATION_UNAVAILABLE:
        return result(stage.failure_kind)
    if any(item.member_fits is None for item in assessments):
        return result(PhotoFrameCrossFailureKind.MEMBER_AUTHORITY_UNAVAILABLE)
    if sum(len(item.member_fits) for item in assessments)>MAX_CROSS_PAIRS:
        return result(PhotoFrameCrossFailureKind.CROSS_BOUND_EXCEEDED)
    return result(None)
