"""Admit one complete native Frame batch under the lane's existing limits."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from .model import BoundaryRole, QueryPurpose
from .template_family_membership import MAXIMUM_MEMBERSHIP_VISITS, MembershipReceipt, MembershipState
from .template_measurement_plan_model import MAX_CROSS_PAIRS
from .template_lattice_photo_domain import (
    LatticePhotoFrameDomain, QualifiedLatticePhotoFrameInput,
    lattice_photo_frame_input_bounds, prepare_lattice_photo_frame_domains,
)
from .template_phase_model import PhaseFitStatus
from .template_cross_model import CrossFitStatus
from .template_photo_frame_cross import PhotoFrameCrossAssessment, assess_photo_frame_cross, photo_frame_cross_input
from .template_photo_frame_height import _validate_frame_scopes
from .template_photo_frame_measurement import PhotoFrameMeasurementScope, photo_frame_measurement_views
from .template_photo_frame_registration import (
    PhotoFrameCrossRegistration, prepare_photo_frame_cross_measurements, register_prepared_photo_frame_cross,
)
from .template_photo_frame_support import native_photo_frame_domains
from .template_registration import cross_registration_runs, project_cross_solver_bindings, cross_membership_storage_bound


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


class PhotoFrameInterpretationScope(str, Enum):
    RESOLVED_PHASE = 'resolved_phase'
    RETAINED_BEST_REVIEW = 'retained_best_review'


def photo_frame_interpretation_scope(phase):
    """Measurement under a retained fit never confirms that interpretation."""
    if phase.best is None:
        return None
    return {
        PhaseFitStatus.RESOLVED: PhotoFrameInterpretationScope.RESOLVED_PHASE,
        PhaseFitStatus.AMBIGUOUS: PhotoFrameInterpretationScope.RETAINED_BEST_REVIEW,
    }.get(phase.status)


def photo_frame_collection_required(phase, cross, *, native_budget_failed):
    """Recover an unfinished Cross or window, without redoing a completed axis."""
    if type(native_budget_failed) is not bool:
        raise TypeError('Frame recovery requires the actual native budget outcome')
    return photo_frame_interpretation_scope(phase) is not None and (
        cross.status == CrossFitStatus.UNRESOLVED
        or cross.status == CrossFitStatus.RESOLVED and native_budget_failed)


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

    def __post_init__(self):
        if (any(type(value) is not int or value<0 for value in (
                self.planning_visit_bound,self.tracking_work_bound,self.tracked_frame_count,
                self.retained_byte_bound,self.peak_temporary_byte_bound,self.solver_retained_byte_bound,
                self.started_peak_temporary_byte_bound,self.domain_proof_visit_bound,
                self.domain_proof_retained_byte_bound,
                *self.registration_retained_byte_bounds))
                or self.planning_visit_bound < self.domain_proof_visit_bound
                or self.peak_temporary_byte_bound<max(self.retained_byte_bound,self.started_peak_temporary_byte_bound)):
            raise ValueError('Frame Cross batch lost its started work or retained storage')


def _validate_registration_ledger(budget, scopes, registrations, work, lattice_domain_input):
    """One owner for shared registration identity, membership and storage."""
    if not isinstance(budget, PhotoFrameCrossBudget) or not isinstance(work, PhotoFrameCrossWork):
        raise TypeError('Frame Cross collection requires its explicit lane budget and work')
    if lattice_domain_input is not None:
        if (not isinstance(lattice_domain_input, QualifiedLatticePhotoFrameInput)
                or lattice_domain_input.fit.template.count != budget.frame_count
                or work.domain_proof_visit_bound != lattice_domain_input.planning_visit_bound
                or work.domain_proof_retained_byte_bound != lattice_domain_input.retained_byte_bound):
            raise ValueError('Frame Cross work lost its one shared original lattice proof')
    elif work.domain_proof_retained_byte_bound:
        raise ValueError('Frame Cross work retained no original lattice proof body')
    if scopes:
        _validate_frame_scopes(scopes)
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
            or len(work.registration_retained_byte_bounds) not in (0, budget.frame_count)):
        raise ValueError('Frame Cross collection exposed an unplanned Frame prefix')
    remaining = MAXIMUM_MEMBERSHIP_VISITS - budget.initial_membership_visit_count
    retained = budget.initial_retained_scope_bytes + work.domain_proof_retained_byte_bound
    for index, item in enumerate(registrations):
        receipt = item.registered.membership_receipt
        if (item.scope != scopes[index] or receipt is None or receipt.initial_visit_budget != remaining
                or receipt.initial_retained_scope_prefix_bytes != retained):
            raise ValueError('Frame Cross registration reset its shared membership allowance')
        remaining -= sum(scope.work.visited_count for scope in receipt.scopes)
        retained += work.registration_retained_byte_bounds[index]
    raw_sets = tuple(set(item.original_transition_ids) for item in registrations)
    if any(left & right for index, left in enumerate(raw_sets) for right in raw_sets[index + 1:]):
        raise ValueError('Frame Cross batch counted the same original raw peak in different photos')
    bounds = work.registration_retained_byte_bounds
    if work.retained_byte_bound != (sum(bounds) + work.solver_retained_byte_bound
                                    + work.domain_proof_retained_byte_bound):
        raise ValueError('Frame Cross work dropped planned retained registration or solver storage')
    proof_peak = budget.prior_peak_temporary_bytes + work.domain_proof_retained_byte_bound
    if lattice_domain_input is not None and work.started_peak_temporary_byte_bound < proof_peak:
        raise ValueError('Frame Cross work dropped its started shared lattice proof memory')
    required_peak = proof_peak
    if bounds:
        required_peak = max(required_peak, proof_peak + sum(bounds) + max(bounds))
    if work.solver_retained_byte_bound:
        required_peak = max(required_peak, proof_peak + sum(bounds)
                            + 2 * work.solver_retained_byte_bound)
    for index, item in enumerate(registrations):
        required_peak = max(required_peak, proof_peak + sum(bounds[:index + 1])
            + max((scope.cache_temporary_bytes for scope in item.registered.membership_receipt.scopes), default=0))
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

    @property
    def complete(self):
        return self.failure_kind is None

    @property
    def own_membership_visit_count(self):
        return sum(scope.work.visited_count for item in self.registrations
                   for scope in item.registered.membership_receipt.scopes)

    @property
    def retained_membership_scope_bytes(self):
        return sum(scope.retained_bytes for item in self.registrations
                   for scope in item.registered.membership_receipt.scopes)

    @property
    def started_retained_byte_bound(self):
        # A rejected preflight can plan all Frames without fitting any of
        # them. Only the actual registered prefix survives into later stages.
        return (self.work.domain_proof_retained_byte_bound
                + sum(self.work.registration_retained_byte_bounds[:len(self.registrations)])
                + sum(65536+128*len(scope.registered_trace_coordinates_px)
                      for scope in self.frame_scopes[len(self.registrations):]))

    def __post_init__(self):
        top, bottom, _observations, remaining = _validate_registration_ledger(
            self.budget, self.frame_scopes, self.registrations, self.work, self.lattice_domain_input)
        if self.work.solver_retained_byte_bound:
            raise ValueError('Frame registration stage cannot claim a Cross solve')
        if self.complete and (len(self.registrations) != self.budget.frame_count
                or any(item.registered.membership_receipt.state != MembershipState.COMPLETE
                       for item in self.registrations)
                or top > self.budget.maximum_registered_runs_per_role
                or bottom > self.budget.maximum_registered_runs_per_role or remaining < 0
                or self.work.peak_temporary_byte_bound + self.budget.following_reserved_temporary_bytes
                   > self.budget.maximum_temporary_bytes):
            raise ValueError('complete Frame registration stage lost its full bounded raw universe')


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

    @property
    def early_registration_stage(self):
        checkpoint = self.registration_checkpoint
        return None if checkpoint is None else PhotoFrameCrossRegistrationStage(
            checkpoint.budget, self.frame_scopes, self.registrations,
            checkpoint.work, checkpoint.failure_kind, self.lattice_domain_input)

    @property
    def complete(self):
        return self.failure_kind is None

    @property
    def frozen_member_fits(self):
        return tuple(assessment.member_fits for assessment in self.assessments) if self.complete else ()

    @property
    def membership_visit_count(self):
        return self.budget.initial_membership_visit_count+sum(scope.work.visited_count
            for item in self.registrations for scope in item.registered.membership_receipt.scopes)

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
        stage = self.early_registration_stage
        registration_budget = budget if stage is None else stage.budget
        _validate_registration_ledger(registration_budget, self.frame_scopes, self.registrations,
                                      self.work, self.lattice_domain_input)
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
                    + self.work.domain_proof_retained_byte_bound
                    + sum(self.work.registration_retained_byte_bounds) + 2*self.work.solver_retained_byte_bound)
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
        if self.failure_kind is None and (
                len(self.assessments)!=budget.frame_count or any(item.member_fits is None for item in self.assessments)
                or sum(len(item.member_fits) for item in self.assessments if item.member_fits is not None)>MAX_CROSS_PAIRS
                or any(item.registered.membership_receipt.state!=MembershipState.COMPLETE for item in self.registrations)
                or top>budget.maximum_registered_runs_per_role or bottom>budget.maximum_registered_runs_per_role
                or observations>budget.maximum_fitted_observations or remaining<0 or pairs<0 or fits<0
                or self.work.peak_temporary_byte_bound>budget.maximum_temporary_bytes):
            raise ValueError('complete Frame Cross batch lacks full independent bounded coverage')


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
            or budget.prior_peak_temporary_bytes < original.prior_peak_temporary_bytes):
        raise ValueError('later global Cross work reset its earlier native registration budget')


def validate_photo_frame_following_membership(stage, membership):
    """Bind the later full-query search to the actual earlier allocation."""
    if (not isinstance(stage, PhotoFrameCrossRegistrationStage) or not isinstance(membership, MembershipReceipt)
            or membership.initial_visit_budget != MAXIMUM_MEMBERSHIP_VISITS-stage.own_membership_visit_count
            or membership.initial_retained_scope_prefix_bytes != stage.started_retained_byte_bound):
        raise ValueError('global membership lost the preceding native registration work')


def photo_frame_following_support_memory_bound(maximum_temporary_bytes, stage,
        late_measurement_temporary_bytes, phase_peak_temporary_bytes, membership_peak_temporary_bytes):
    """Reserve retained late inputs while earlier native registration stays alive."""
    if stage is None:
        return maximum_temporary_bytes
    return max(0, maximum_temporary_bytes-stage.started_retained_byte_bound-max(
        late_measurement_temporary_bytes, phase_peak_temporary_bytes, membership_peak_temporary_bytes))


def _registration_storage_bound(prepared):
    # Inputs/raw identities are borrowed. Reserve all <=3R fitted lines and
    # family receipts, their complete raw/vertex tuples and membership output.
    # This bound is frozen before numerical fitting, including failed fits.
    runs=len(cross_registration_runs(prepared.profile))
    raw=len(prepared.top.transitions)+len(prepared.bottom.transitions)
    return 65536+3*runs*(8192+512*raw+128*runs)


def validate_photo_frame_collection_parent(prepared,batch,*,additional_retained_temporary_bytes=0):
    """Check immutable provenance without repeating tracking or numerical fits."""
    from .template_runtime_model import template_pre_frame_peak_temporary_bytes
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
        template_pre_frame_peak_temporary_bytes(prepared)+additional_retained_temporary_bytes,
        original.maximum_registered_runs_per_role,original.maximum_fitted_observations,
        original.maximum_compatible_pairs,original.maximum_evaluated_fits,
        prepared.measurement_plan.pixel_bounds.max_peak_temporary_bytes)
    if (not isinstance(batch,PhotoFrameCrossCollection) or batch.budget!=expected
            or batch.interpretation_scope != photo_frame_interpretation_scope(phase)
            or prepared.phase_input.source_domain is None):
        raise ValueError('Frame Cross collection changed its original lane budget or interpretation scope')
    if batch.early_registration_stage is not None:
        validate_photo_frame_registration_parent(prepared, batch.early_registration_stage)
    if batch.early_registration_stage is None:
        _validate_registration_original_inputs(prepared, batch)
    coarse=tuple(binding for binding in (*prepared.top_cross_bindings,*prepared.bottom_cross_bindings)
                 if binding.coarse_side_fact is not None)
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
                          budget):
    """Admit the single new shared input before constructing or projecting it."""
    domains = native_photo_frame_domains(phase.best, phase.direct_role_binding_authority, sequence_edges,
        source_extent=source_extent, width_axis=width_axis, source_width_authority=source_width_authority)
    if domains:
        return None, domains, 0, 0, False
    lattice = getattr(phase, 'global_lattice_authority', None)
    bounds = lattice_photo_frame_input_bounds(phase.best, lattice, sequence_edges)
    visits, retained = (0, 0) if bounds is None else bounds
    if bounds is not None and (budget.prior_peak_temporary_bytes + retained
            + budget.following_reserved_temporary_bytes > budget.maximum_temporary_bytes):
        return None, (), visits, retained, True
    body, domains = prepare_lattice_photo_frame_domains(phase.best, phase.direct_role_binding_authority,
        lattice, sequence_edges, source_extent=source_extent, width_axis=width_axis)
    if body is not None and (body.planning_visit_bound, body.retained_byte_bound) != bounds:
        raise ValueError('Frame lattice proof changed its admitted original-input bounds')
    return body, domains, visits, retained, False


def _validate_registration_original_inputs(prepared, batch):
    phase = prepared.phase_competition
    body, expected_domains, visits, _retained, _memory_failure = _registration_domains(
        phase, prepared.source_frame_width_authority, prepared.sequence_edges,
        source_extent=prepared.phase_input.source_domain.source_extent, width_axis=prepared.width_axis,
        budget=batch.budget)
    measurements={item.query.purpose:item for item in prepared.measurement_sets
                  if item.query.purpose in (QueryPurpose.TOP_CORRIDOR,QueryPurpose.BOTTOM_CORRIDOR)}
    if (batch.lattice_domain_input != body or batch.work.domain_proof_visit_bound != visits
            or batch.work.domain_proof_retained_byte_bound != (0 if body is None else body.retained_byte_bound)
            or batch.work.planning_visit_bound != visits + _registration_planning_bound(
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
    raw_counts=[];trace_counts=[]
    for scope in batch.frame_scopes:
        traces=frozenset(scope.registered_trace_coordinates_px)
        counts=tuple(sum(point.trace_coordinate_px in traces for point in measurement.transitions)
                     for measurement in (top,bottom))
        tracking+=sum(photo_frame_tracking_work_bound(count,len(traces)) for count in counts)
        raw_counts.append(sum(counts));trace_counts.append(2*len(traces))
    if batch.work.tracked_frame_count and batch.work.tracking_work_bound!=tracking:
        raise ValueError('Frame Cross work changed the complete original-query tracking bound')
    if batch.work.tracked_frame_count:
        required=(batch.budget.prior_peak_temporary_bytes+batch.work.domain_proof_retained_byte_bound
                  +photo_frame_tracking_preflight_bytes(raw_counts,trace_counts))
        if min(batch.work.peak_temporary_byte_bound,batch.work.started_peak_temporary_byte_bound)<required:
            raise ValueError('Frame Cross work dropped simultaneous signed tracking profiles')
    for item in batch.registrations:
        traces=frozenset(item.scope.registered_trace_coordinates_px)
        raw=tuple(sorted((point.transition_id for measurement in (top,bottom) for point in measurement.transitions
                          if point.trace_coordinate_px in traces),key=str))
        if item.original_transition_ids!=raw:
            raise ValueError('Frame Cross registration dropped or borrowed an original native raw peak')


def photo_frame_registration_budget(*, frame_count, registration, maximum_registered_runs_per_role,
        maximum_fitted_observations, maximum_compatible_pairs, maximum_evaluated_fits,
        maximum_temporary_bytes, prior_peak_temporary_bytes, following_reserved_temporary_bytes=0):
    """Freeze the pre-membership allowance without any Cross solve."""
    identities = (None if registration.membership_receipt is None
                  else frozenset(registration.membership_receipt.original_observation_ids))
    bindings = tuple(item for item in (*registration.top_bindings, *registration.bottom_bindings)
                     if identities is None or item.observation_id in identities)
    return PhotoFrameCrossBudget(frame_count, registration.registered_top_run_count,
        registration.registered_bottom_run_count, len(project_cross_solver_bindings(bindings)),
        0, 0, 0, 0, prior_peak_temporary_bytes, maximum_registered_runs_per_role,
        maximum_fitted_observations, maximum_compatible_pairs, maximum_evaluated_fits,
        maximum_temporary_bytes, following_reserved_temporary_bytes)


def validate_photo_frame_registration_parent(prepared, stage):
    from .template_runtime_model import combined_measurement_peak

    original = prepared.cross_input
    measurement = prepared.measurement_work
    chain_bytes = measurement.source_width_chain_retained_bytes
    early_peak = max(combined_measurement_peak(measurement.coverage_receipts,
        measurement.exterior_work, measurement.sequence_connection_work,
        source_width_chain_retained_bytes=chain_bytes,sequence_polarity=measurement.sequence_polarity_work),
        prepared.phase_competition.receipt.peak_temporary_bytes + chain_bytes)
    expected = photo_frame_registration_budget(frame_count=prepared.output_slot_count,
        registration=prepared.base_cross_registration,
        maximum_registered_runs_per_role=original.maximum_registered_runs_per_role,
        maximum_fitted_observations=original.maximum_fitted_observations,
        maximum_compatible_pairs=original.maximum_compatible_pairs,
        maximum_evaluated_fits=original.maximum_evaluated_fits,
        maximum_temporary_bytes=prepared.measurement_plan.pixel_bounds.max_peak_temporary_bytes,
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
        coarse_bindings,maximum_temporary_bytes,prior_peak_temporary_bytes,registration_stage=None):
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
        maximum_temporary_bytes)
    if registration_stage is not None:
        return assess_photo_frame_cross_stage(registration_stage, phase=phase, original_cross_input=original,
            coarse_bindings=coarse_bindings, solver_budget=budget, following_membership=membership)
    stage = register_photo_frame_cross_stage(phase=phase, source_width_authority=source_width_authority,
        sequence_edges=sequence_edges, measurement_sets=measurement_sets, source_extent=source_extent,
        width_axis=width_axis, budget=budget)
    return assess_photo_frame_cross_stage(stage, phase=phase, original_cross_input=original, coarse_bindings=coarse_bindings)


def register_photo_frame_cross_stage(*, phase, source_width_authority, sequence_edges, measurement_sets,
                                     source_extent, width_axis, budget):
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
    scopes=();registrations=[]
    tracked=tracking=0;bounds=();retained=solver_retained=0;peak=started_peak=prior_peak_temporary_bytes
    domain_proof_visits=domain_proof_bytes=0
    lattice_domain_input=None
    def result(failure):
        return PhotoFrameCrossRegistrationStage(budget,scopes,tuple(registrations),
            PhotoFrameCrossWork(planning,tracking,tracked,bounds,retained,peak,solver_retained,started_peak,
                domain_proof_visits,domain_proof_bytes),failure,lattice_domain_input)
    lattice_domain_input,domains,domain_proof_visits,planned_domain_bytes,memory_failure = _registration_domains(
        phase,source_width_authority,sequence_edges,source_extent=source_extent,width_axis=width_axis,budget=budget)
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
    prepared=tuple(prepare_photo_frame_cross_measurements(top,bottom) for top,bottom in views)
    scopes=tuple(item.scope for item in prepared)
    tracking=sum(item.tracking_work_bound for item in prepared);tracked=budget.frame_count
    bounds=tuple(_registration_storage_bound(item) for item in prepared)
    retained=domain_proof_bytes+sum(bounds)
    peak=max(peak,prior_peak_temporary_bytes+retained+max(bounds,default=0))
    top=budget.initial_top_run_count;bottom=budget.initial_bottom_run_count
    for item in prepared:
        runs=cross_registration_runs(item.profile)
        top+=sum(run.role_hint==BoundaryRole.TOP for run in runs)
        bottom+=sum(run.role_hint==BoundaryRole.BOTTOM for run in runs)
    if top>budget.maximum_registered_runs_per_role or bottom>budget.maximum_registered_runs_per_role:
        return result(PhotoFrameCrossFailureKind.REGISTERED_RUN_BOUND_EXCEEDED)
    if peak+budget.following_reserved_temporary_bytes>maximum_temporary_bytes:
        return result(PhotoFrameCrossFailureKind.MEMORY_BOUND_EXCEEDED)
    started_peak=peak
    remaining=MAXIMUM_MEMBERSHIP_VISITS-budget.initial_membership_visit_count
    prefix=budget.initial_retained_scope_bytes+domain_proof_bytes
    for index,item in enumerate(prepared):
        registered=register_prepared_photo_frame_cross(item,
            maximum_runs_per_role=budget.maximum_registered_runs_per_role,maximum_membership_visits=remaining,
            initial_retained_scope_prefix_bytes=prefix)
        registrations.append(registered)
        receipt=registered.registered.membership_receipt
        remaining-=sum(scope.work.visited_count for scope in receipt.scopes)
        peak=max(peak,prior_peak_temporary_bytes+domain_proof_bytes+sum(bounds[:index+1])
            +max((scope.cache_temporary_bytes for scope in receipt.scopes),default=0))
        started_peak=peak
        prefix+=bounds[index]
        if receipt.state!=MembershipState.COMPLETE:
            return result(PhotoFrameCrossFailureKind.MEMBERSHIP_UNAVAILABLE)
        if peak+budget.following_reserved_temporary_bytes>maximum_temporary_bytes:
            return result(PhotoFrameCrossFailureKind.MEMORY_BOUND_EXCEEDED)
    return result(None)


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
        'maximum_registered_runs_per_role', 'maximum_temporary_bytes')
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
    assessments = []
    prior_peak_temporary_bytes = budget.prior_peak_temporary_bytes
    maximum_temporary_bytes = budget.maximum_temporary_bytes
    if checkpoint is not None:
        peak = max(peak, prior_peak_temporary_bytes+stage.started_retained_byte_bound)
        started_peak = max(started_peak, peak)

    def result(failure):
        return PhotoFrameCrossCollection(budget, interpretation_scope, scopes, registrations, tuple(assessments),
            PhotoFrameCrossWork(planning, tracking, tracked, bounds, retained, peak, solver_retained, started_peak,
                work.domain_proof_visit_bound,work.domain_proof_retained_byte_bound),
            failure, checkpoint, stage.lattice_domain_input)

    if stage.failure_kind is not None:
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
    solver_retained=candidate_bound*(8192+256*trace_bound)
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
    if any(item.member_fits is None for item in assessments):
        return result(PhotoFrameCrossFailureKind.MEMBER_AUTHORITY_UNAVAILABLE)
    if sum(len(item.member_fits) for item in assessments)>MAX_CROSS_PAIRS:
        return result(PhotoFrameCrossFailureKind.CROSS_BOUND_EXCEEDED)
    return result(None)
