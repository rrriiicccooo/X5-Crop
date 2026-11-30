"""Admit one complete native Frame batch under the lane's existing limits."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from .model import BoundaryRole, QueryPurpose
from .template_family_membership import MAXIMUM_MEMBERSHIP_VISITS, MembershipState
from .template_measurement_plan_model import MAX_CROSS_PAIRS
from .template_phase_model import PhaseFitStatus
from .template_photo_frame_cross import PhotoFrameCrossAssessment, assess_photo_frame_cross, photo_frame_cross_input
from .template_photo_frame_height import _validate_frame_scopes
from .template_photo_frame_measurement import PhotoFrameMeasurementScope, photo_frame_measurement_views
from .template_photo_frame_registration import (
    PhotoFrameCrossRegistration, prepare_photo_frame_cross_measurements, register_prepared_photo_frame_cross,
)
from .template_photo_frame_support import native_photo_frame_domains
from .template_registration import cross_registration_runs, project_cross_solver_bindings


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

    def __post_init__(self):
        if (any(type(value) is not int or value<0 for value in (
                self.planning_visit_bound,self.tracking_work_bound,self.tracked_frame_count,
                self.retained_byte_bound,self.peak_temporary_byte_bound,self.solver_retained_byte_bound,
                self.started_peak_temporary_byte_bound,
                *self.registration_retained_byte_bounds))
                or self.peak_temporary_byte_bound<max(self.retained_byte_bound,self.started_peak_temporary_byte_bound)):
            raise ValueError('Frame Cross batch lost its started work or retained storage')


@dataclass(frozen=True)
class PhotoFrameCrossCollection:
    budget: PhotoFrameCrossBudget
    frame_scopes: tuple[PhotoFrameMeasurementScope,...]
    registrations: tuple[PhotoFrameCrossRegistration,...]
    assessments: tuple[PhotoFrameCrossAssessment,...]
    work: PhotoFrameCrossWork
    failure_kind: PhotoFrameCrossFailureKind | None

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
        budget=self.budget
        if not isinstance(budget,PhotoFrameCrossBudget) or not isinstance(self.work,PhotoFrameCrossWork):
            raise TypeError('Frame Cross collection requires its explicit lane budget and work')
        if self.frame_scopes:
            _validate_frame_scopes(self.frame_scopes)
            if len(self.frame_scopes)!=budget.frame_count:
                raise ValueError('Frame Cross collection omitted a requested scope')
        if (len(self.registrations)>len(self.frame_scopes) or len(self.assessments)>len(self.registrations)
                or self.work.tracked_frame_count not in (0,budget.frame_count)
                or len(self.work.registration_retained_byte_bounds) not in (0,budget.frame_count)):
            raise ValueError('Frame Cross collection exposed an unplanned Frame prefix')
        remaining=MAXIMUM_MEMBERSHIP_VISITS-budget.initial_membership_visit_count
        retained=budget.initial_retained_scope_bytes
        for index,item in enumerate(self.registrations):
            receipt=item.registered.membership_receipt
            if (item.scope!=self.frame_scopes[index] or receipt is None
                    or receipt.initial_visit_budget!=remaining
                    or receipt.initial_retained_scope_prefix_bytes!=retained):
                raise ValueError('Frame Cross registration reset its shared membership allowance')
            remaining-=sum(scope.work.visited_count for scope in receipt.scopes)
            retained+=self.work.registration_retained_byte_bounds[index]
        pairs=budget.maximum_compatible_pairs-budget.initial_compatible_pair_count
        fits=budget.maximum_evaluated_fits-budget.initial_evaluated_fit_count
        for index,item in enumerate(self.assessments):
            if (item.registration!=self.registrations[index]
                    or item.cross_input.maximum_compatible_pairs!=pairs
                    or item.cross_input.maximum_evaluated_fits!=fits):
                raise ValueError('Frame Cross solver reset its shared pair or fit allowance')
            pairs-=item.competition.receipt.compatible_pair_count
            fits-=item.competition.receipt.evaluated_fit_count
        top=budget.initial_top_run_count+sum(item.registered.registered_top_run_count for item in self.registrations)
        bottom=budget.initial_bottom_run_count+sum(item.registered.registered_bottom_run_count for item in self.registrations)
        observations=budget.initial_solver_observation_count+sum(len(project_cross_solver_bindings(
            (*item.registered.top_bindings,*item.registered.bottom_bindings))) for item in self.registrations)
        raw_sets=tuple(set(item.original_transition_ids) for item in self.registrations)
        if any(left & right for index,left in enumerate(raw_sets) for right in raw_sets[index+1:]):
            raise ValueError('Frame Cross batch counted the same original raw peak in different photos')
        bounds=self.work.registration_retained_byte_bounds
        if self.work.retained_byte_bound!=sum(bounds)+self.work.solver_retained_byte_bound:
            raise ValueError('Frame Cross work dropped planned retained registration or solver storage')
        required_peak=budget.prior_peak_temporary_bytes
        if bounds:
            required_peak=max(required_peak,budget.prior_peak_temporary_bytes+sum(bounds)+max(bounds))
        if self.work.solver_retained_byte_bound:
            required_peak=max(required_peak,budget.prior_peak_temporary_bytes+sum(bounds)
                +2*self.work.solver_retained_byte_bound)
        for index,item in enumerate(self.registrations):
            required_peak=max(required_peak,budget.prior_peak_temporary_bytes+sum(bounds[:index+1])
                +max((scope.cache_temporary_bytes for scope in item.registered.membership_receipt.scopes),default=0))
        if self.work.peak_temporary_byte_bound<required_peak:
            raise ValueError('Frame Cross work dropped a started registration or solver memory peak')
        if len(self.registrations)==budget.frame_count and self.work.tracking_work_bound!=sum(
                item.tracking_work_bound for item in self.registrations):
            raise ValueError('Frame Cross work dropped a completed original-lattice tracking pass')
        if self.failure_kind is None and (
                len(self.assessments)!=budget.frame_count or any(item.member_fits is None for item in self.assessments)
                or any(item.registered.membership_receipt.state!=MembershipState.COMPLETE for item in self.registrations)
                or top>budget.maximum_registered_runs_per_role or bottom>budget.maximum_registered_runs_per_role
                or observations>budget.maximum_fitted_observations or remaining<0 or pairs<0 or fits<0
                or self.work.peak_temporary_byte_bound>budget.maximum_temporary_bytes):
            raise ValueError('complete Frame Cross batch lacks full independent bounded coverage')


def _registration_storage_bound(prepared):
    # Inputs/raw identities are borrowed. Reserve all <=3R fitted lines and
    # family receipts, their complete raw/vertex tuples and membership output.
    # This bound is frozen before numerical fitting, including failed fits.
    runs=len(cross_registration_runs(prepared.profile))
    raw=len(prepared.top.transitions)+len(prepared.bottom.transitions)
    return 65536+3*runs*(8192+512*raw+128*runs)


def validate_photo_frame_collection_parent(prepared,batch):
    """Check immutable provenance without repeating tracking or numerical fits."""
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
        max(prepared.measurement_work.peak_temporary_bytes,phase.receipt.peak_temporary_bytes,
            work.membership_cache_peak_temporary_bytes,work.photo_domain_support_peak_temporary_bytes),
        original.maximum_registered_runs_per_role,original.maximum_fitted_observations,
        original.maximum_compatible_pairs,original.maximum_evaluated_fits,
        prepared.measurement_plan.pixel_bounds.max_peak_temporary_bytes)
    if (not isinstance(batch,PhotoFrameCrossCollection) or batch.budget!=expected
            or phase.status!=PhaseFitStatus.RESOLVED or prepared.phase_input.source_domain is None):
        raise ValueError('Frame Cross collection changed its original lane budget or resolved phase')
    if not batch.frame_scopes:
        return
    expected_domains=native_photo_frame_domains(phase.best,phase.direct_role_binding_authority,prepared.sequence_edges,
        source_extent=prepared.phase_input.source_domain.source_extent,width_axis=prepared.width_axis,
        source_width_authority=prepared.source_frame_width_authority)
    if tuple(scope.domain for scope in batch.frame_scopes)!=expected_domains:
        raise ValueError('Frame Cross collection changed its original native edges or role facts')
    measurements={item.query.purpose:item for item in prepared.measurement_sets
                  if item.query.purpose in (QueryPurpose.TOP_CORRIDOR,QueryPurpose.BOTTOM_CORRIDOR)}
    top,bottom=measurements[QueryPurpose.TOP_CORRIDOR],measurements[QueryPurpose.BOTTOM_CORRIDOR]
    for scope in batch.frame_scopes:
        if scope.original_top_query!=top.query or scope.original_bottom_query!=bottom.query:
            raise ValueError('Frame Cross collection replaced an original complete query')
    tracking=0
    for scope in batch.frame_scopes:
        traces=frozenset(scope.registered_trace_coordinates_px)
        counts=tuple(sum(point.trace_coordinate_px in traces for point in measurement.transitions)
                     for measurement in (top,bottom))
        tracking+=sum(count*count+count*len(traces) for count in counts)
    if batch.work.tracked_frame_count and batch.work.tracking_work_bound!=tracking:
        raise ValueError('Frame Cross work changed the complete original-query tracking bound')
    for item in batch.registrations:
        traces=frozenset(item.scope.registered_trace_coordinates_px)
        raw=tuple(sorted((point.transition_id for measurement in (top,bottom) for point in measurement.transitions
                          if point.trace_coordinate_px in traces),key=str))
        if item.original_transition_ids!=raw:
            raise ValueError('Frame Cross registration dropped or borrowed an original native raw peak')
    coarse=tuple(binding for binding in (*prepared.top_cross_bindings,*prepared.bottom_cross_bindings)
                 if binding.coarse_side_fact is not None)
    for item in batch.assessments:
        actual=item.cross_input
        expected_input=photo_frame_cross_input(original,item.registration,coarse,
            maximum_compatible_pairs=actual.maximum_compatible_pairs,maximum_evaluated_fits=actual.maximum_evaluated_fits)
        if actual!=expected_input:
            raise ValueError('Frame Cross input lost a local or original coarse interpretation')


def build_photo_frame_cross_collection(*,phase,source_width_authority,sequence_edges,measurement_sets,
        source_extent,width_axis,original_cross_input,original_cross,original_registration_work,
        coarse_bindings,maximum_temporary_bytes,prior_peak_temporary_bytes):
    """Use one remaining lane budget; no successful Frame prefix is output."""
    if phase.status!=PhaseFitStatus.RESOLVED or phase.best is None:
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
    planning=4*len(sequence_edges)+sum((8*budget.frame_count+1)*len(item.query.trace_positions_px)
        +(2*budget.frame_count+1)*len(item.transitions) for item in measurements.values())
    scopes=();registrations=[];assessments=[]
    tracked=tracking=0;bounds=();retained=solver_retained=0;peak=started_peak=prior_peak_temporary_bytes
    def result(failure):
        return PhotoFrameCrossCollection(budget,scopes,tuple(registrations),tuple(assessments),
            PhotoFrameCrossWork(planning,tracking,tracked,bounds,retained,peak,solver_retained,started_peak),failure)
    domains=native_photo_frame_domains(phase.best,phase.direct_role_binding_authority,sequence_edges,
        source_extent=source_extent,width_axis=width_axis,source_width_authority=source_width_authority)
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
    # Track points and result regions partition this original raw universe.
    # Admit reference containers plus one current fitter's arrays/polygon
    # before invoking the tracker, without assuming its eventual run count.
    view_storage=sum(65536+128*raw+128*traces for raw,traces in zip(raw_counts,trace_counts,strict=True))
    track_scratch=max((65536+4096*raw+512*traces for raw,traces in zip(raw_counts,trace_counts,strict=True)),default=0)
    peak=prior_peak_temporary_bytes+view_storage+track_scratch
    if peak>maximum_temporary_bytes:
        return result(PhotoFrameCrossFailureKind.MEMORY_BOUND_EXCEEDED)
    started_peak=peak
    # Independent interiors partition the original source lattice. This
    # additional tracking batch is bounded by one original full-query pass,
    # rather than N full-source passes; all native peaks on each trace remain.
    prepared=tuple(prepare_photo_frame_cross_measurements(top,bottom) for top,bottom in views)
    scopes=tuple(item.scope for item in prepared)
    tracking=sum(item.tracking_work_bound for item in prepared);tracked=budget.frame_count
    bounds=tuple(_registration_storage_bound(item) for item in prepared)
    retained=sum(bounds)
    peak=max(peak,prior_peak_temporary_bytes+retained+max(bounds,default=0))
    top=budget.initial_top_run_count;bottom=budget.initial_bottom_run_count
    for item in prepared:
        runs=cross_registration_runs(item.profile)
        top+=sum(run.role_hint==BoundaryRole.TOP for run in runs)
        bottom+=sum(run.role_hint==BoundaryRole.BOTTOM for run in runs)
    if top>budget.maximum_registered_runs_per_role or bottom>budget.maximum_registered_runs_per_role:
        return result(PhotoFrameCrossFailureKind.REGISTERED_RUN_BOUND_EXCEEDED)
    if peak>maximum_temporary_bytes:
        return result(PhotoFrameCrossFailureKind.MEMORY_BOUND_EXCEEDED)
    started_peak=peak
    remaining=MAXIMUM_MEMBERSHIP_VISITS-initial_visits;prefix=initial_retained
    for index,item in enumerate(prepared):
        registered=register_prepared_photo_frame_cross(item,
            maximum_runs_per_role=budget.maximum_registered_runs_per_role,maximum_membership_visits=remaining,
            initial_retained_scope_prefix_bytes=prefix)
        registrations.append(registered)
        receipt=registered.registered.membership_receipt
        remaining-=sum(scope.work.visited_count for scope in receipt.scopes)
        peak=max(peak,prior_peak_temporary_bytes+sum(bounds[:index+1])
            +max((scope.cache_temporary_bytes for scope in receipt.scopes),default=0))
        started_peak=peak
        prefix+=bounds[index]
        if receipt.state!=MembershipState.COMPLETE:
            return result(PhotoFrameCrossFailureKind.MEMBERSHIP_UNAVAILABLE)
        if peak>maximum_temporary_bytes:
            return result(PhotoFrameCrossFailureKind.MEMORY_BOUND_EXCEEDED)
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
    return result(None if all(item.member_fits is not None for item in assessments)
                  else PhotoFrameCrossFailureKind.MEMBER_AUTHORITY_UNAVAILABLE)
