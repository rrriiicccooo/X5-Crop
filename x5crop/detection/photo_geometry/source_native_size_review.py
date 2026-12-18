"""One post-Gate Review using measured size and unchanged source protection."""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum

from ...domain import EvidenceState
from ...run_local_identity import run_local_id
from ..gate_checks import DetectionFailureFact, GateGap, failure_fact
from .output_model import CommonOutputFootprint
from .template_output import common_h_output_footprint
from .template_photo_frame_output_size import (
    NativeSourceOutputSizeProof, NativeSourceOutputSizeAssessment, NativeSourceSizeFailure,
    native_photo_frame_output_size_bounds,
    native_source_output_size_assessment,
)
from .template_placement import FormatPlacement
from .template_retained_proposal_capacity import (
    MAX_RETAINED_SOURCE_PROPOSALS, retained_source_proposal_count,
    source_size_retention_visit_bound,
)


class SourceNativeSizeFailure(str, Enum):
    BOUND_EXCEEDED = 'bound_exceeded'
    INDEPENDENT_SIZE_UNAVAILABLE = 'independent_size_unavailable'
    SIZE_CONFLICT = 'size_conflict'
    OUTPUT_UNAVAILABLE = 'output_unavailable'


@dataclass(frozen=True)
class SourceNativeSizePlan:
    frame_count: int
    measurement_visit_bound: int
    window_visit_bound: int
    own_peak_byte_bound: int
    prior_source_value_visit_bound: int
    maximum_source_value_visits: int
    prior_peak_temporary_bytes: int
    maximum_temporary_bytes: int
    prior_retained_proposal_count: int = 0
    retention_visit_bound: int = 0

    def __post_init__(self):
        if (self.frame_count < 1 or any(type(value) is not int or value < 0
                for value in self.__dict__.values())
                or self.prior_retained_proposal_count > MAX_RETAINED_SOURCE_PROPOSALS
                or self.retention_visit_bound not in (0,
                    source_size_retention_visit_bound(self.prior_retained_proposal_count))):
            raise ValueError('source native size Review has invalid original work limits')

    @property
    def retention_available(self):
        return self.prior_retained_proposal_count < MAX_RETAINED_SOURCE_PROPOSALS

    @property
    def admitted(self):
        return (self.retention_available
                and self.prior_source_value_visit_bound+self.retention_visit_bound
                    +self.measurement_visit_bound+self.window_visit_bound
                <= self.maximum_source_value_visits
                and self.prior_peak_temporary_bytes+self.own_peak_byte_bound <= self.maximum_temporary_bytes)


@dataclass(frozen=True)
class SourceNativeSizeWork:
    plan: SourceNativeSizePlan
    measurement_started: bool
    donor_count: int
    output_evaluation_count: int
    charged_value_visit_bound: int = field(init=False)
    peak_temporary_bytes: int = field(init=False)

    def __post_init__(self):
        if (not isinstance(self.plan,SourceNativeSizePlan)
                or type(self.measurement_started) is not bool
                or any(type(value) is not int or value < 0 for value in (self.donor_count,self.output_evaluation_count))
                or self.donor_count > self.plan.frame_count or self.output_evaluation_count > self.plan.frame_count
                or self.measurement_started and not self.plan.admitted
                or not self.measurement_started and (self.donor_count or self.output_evaluation_count)):
            raise ValueError('source native size Review lost its bounded completed work')
        visits = self.plan.retention_visit_bound + (self.plan.measurement_visit_bound if self.measurement_started else 0)
        visits += self.plan.window_visit_bound if self.output_evaluation_count else 0
        object.__setattr__(self,'charged_value_visit_bound',visits)
        object.__setattr__(self,'peak_temporary_bytes',self.plan.prior_peak_temporary_bytes
            +(self.plan.own_peak_byte_bound if self.measurement_started else 0))


@dataclass(frozen=True)
class SourceNativeSizeReview:
    placement_id: str
    parent_placement: FormatPlacement
    size_assessment: NativeSourceOutputSizeAssessment | None
    output_footprints: tuple[CommonOutputFootprint,...]
    failure_kind: SourceNativeSizeFailure | None
    failure: DetectionFailureFact | None
    work: SourceNativeSizeWork
    scope: str = field(default='review_only',init=False)

    def __post_init__(self):
        parent = self.parent_placement
        proof = self.size_proof
        if (not self.placement_id or not isinstance(parent,FormatPlacement)
                or self.placement_id == parent.placement_id
                or not isinstance(self.work,SourceNativeSizeWork)
                or self.work.plan.frame_count != parent.output_slot_count
                or (self.size_assessment is not None) != self.work.measurement_started
                or self.size_assessment is not None and (
                    not isinstance(self.size_assessment,NativeSourceOutputSizeAssessment)
                    or self.size_assessment.source_placement_id != parent.placement_id
                    or len(self.size_assessment.donors) != self.work.donor_count)
                or (self.failure is None) != (self.failure_kind is None)
                or self.failure_kind is not None and not isinstance(self.failure_kind,SourceNativeSizeFailure)
                or self.failure is not None and not isinstance(self.failure,DetectionFailureFact)
                or (proof is None and self.output_footprints)
                or proof is not None and (not isinstance(proof,NativeSourceOutputSizeProof)
                    or proof.source_placement_id != parent.placement_id
                    or proof.sequence_fit != parent.sequence_fit
                    or proof.physical_source_geometry != parent.source_scan_geometry
                    or len(proof.donors) != self.work.donor_count)
                or self.failure is None and (proof is None or len(self.output_footprints) != parent.output_slot_count)
                or self.output_footprints and (
                    len(self.output_footprints) != parent.output_slot_count
                    or self.work.output_evaluation_count != len(self.output_footprints)
                    or tuple(output.lane_ordinal for output in self.output_footprints)
                        != tuple(range(1,parent.output_slot_count+1))
                    or any(output.native_photo_output_size_proof != proof
                           or len(output.members)!=1
                           or output.members[0].envelope.placement_id != parent.placement_id
                           for output in self.output_footprints))):
            raise ValueError('source native size Review changed its parent or complete protected slot set')

    @property
    def lane_id(self):
        return self.parent_placement.lane_id

    @property
    def size_proof(self):
        return None if self.size_assessment is None else self.size_assessment.proof

    @property
    def peak_temporary_bytes(self):
        return self.work.peak_temporary_bytes

    @property
    def own_retained_byte_bound(self):
        return self.work.plan.own_peak_byte_bound if self.work.measurement_started else 0


def source_native_size_review_parent(lane, *, source_output_count):
    """Identify the original whole-source proposal without granting authority."""
    batch = lane.photo_frame_cross
    proposal = lane.placement_proposal
    if (batch is None
            or proposal.placement_id is None or not proposal.output_footprints
            or source_output_count != batch.budget.frame_count
            or len(proposal.output_footprints) != source_output_count
            or all(item.state == EvidenceState.SUPPORTED for item in proposal.direct_use_budget_assessments)):
        return None
    parents = tuple(item for item in lane.placement_competition.placements
                    if item.placement_id==proposal.placement_id)
    if len(parents)!=1:
        raise ValueError('source native size Review lost its exact original placement')
    parent=parents[0]
    if (parent.output_slot_count!=source_output_count
            or parent.source_scan_geometry.height_state.observation_ids
            or len(batch.frame_scopes)!=source_output_count
            or len(batch.assessments)!=source_output_count
            or len(batch.registrations)!=source_output_count):
        return None
    return parent


def source_native_size_review_plan(parent, batch, outputs, *, prior_source_value_visit_bound,
                                   prior_peak_temporary_bytes, prior_retained_proposal_count=None):
    """Price the complete existing measurements and every original protected slot."""
    count=parent.output_slot_count
    visits,storage=native_photo_frame_output_size_bounds(batch)
    vertices=sum(len(output.mandatory_source_footprint) for output in outputs)
    window_visits=4096*count+256*(vertices+count)*max(1,(vertices+1).bit_length())
    extent=outputs[0].source_extent
    pixels=extent.width*extent.height
    return SourceNativeSizePlan(count,visits,window_visits,
        storage+batch.work.domain_proof_retained_byte_bound+65536+8192*(vertices+count),
        prior_source_value_visit_bound,128*pixels,prior_peak_temporary_bytes,10*pixels+32*1024*1024,
        0 if prior_retained_proposal_count is None else prior_retained_proposal_count,
        0 if prior_retained_proposal_count is None else source_size_retention_visit_bound(prior_retained_proposal_count))


def source_native_size_prior_value_visits(lane):
    """Keep earlier native metrology charges when its common output is alive."""
    prior = lane.prepared.measurement_work.peak_source_value_visit_bound
    batch = lane.photo_frame_cross
    if batch is not None:
        additional = (batch.work.source_value_visit_bound
                      - lane.prepared.measurement_work.photo_frame_cross_role_value_visit_bound)
        if additional < 0:
            raise ValueError('native size review lost its preceding Frame role work')
        prior += additional
    attempt = lane.photo_frame_output_attempt
    if attempt is not None:
        support = attempt.support_connection_evidence
        if support is not None:
            prior += support.work.allocated_value_visit_bound + support.work.pixel_query_count
        exterior = None if attempt.common_output is None else attempt.common_output.exterior_cross_stage
        if exterior is not None:
            prior += exterior.value_visit_bound
        plan = attempt.plan
        prior += plan.native_height_measurement_visit_bound if attempt.height_measurement_started else 0
        prior += plan.native_output_size_measurement_visit_bound if attempt.output_size_measurement_started else 0
        prior += plan.native_partial_projection_visit_bound if attempt.composition_attempt_count else 0
    return prior


def build_source_native_size_review(lane, *, source_output_count, retained_review_bytes=0,
                                   independent_review_count=0):
    """Use an unoccupied original output position; start no pixels, fit or LP."""
    from .template_runtime_model import template_placement_peak_temporary_bytes
    parent=source_native_size_review_parent(lane,source_output_count=source_output_count)
    if parent is None:
        return None
    batch=lane.photo_frame_cross
    proposal=lane.placement_proposal
    prior_count=retained_source_proposal_count(
        (item.placement_id for item in (proposal,*lane.alternative_placement_proposals)),
        independent_review_count=independent_review_count,has_common_output=lane.common_h_output is not None,
        has_common_phase=getattr(lane.placement_competition, 'common_phase_output', None) is not None)
    plan=source_native_size_review_plan(parent,batch,proposal.output_footprints,
        prior_source_value_visit_bound=source_native_size_prior_value_visits(lane),
        prior_peak_temporary_bytes=template_placement_peak_temporary_bytes(
            lane.prepared,batch,lane.photo_frame_output_attempt,
            getattr(lane, 'primary_output_qualification', None))+retained_review_bytes,
        prior_retained_proposal_count=prior_count)
    return evaluate_source_native_size_review(parent,batch,proposal.output_footprints,plan)


def evaluate_source_native_size_review(parent, batch, native_outputs, plan):
    """Evaluate one already priced proposal, preserving failed measurements and work."""
    identity=run_local_id('source-native-size-review',parent.placement_id)
    if not plan.admitted:
        return SourceNativeSizeReview(identity,parent,None,(),SourceNativeSizeFailure.BOUND_EXCEEDED,
            failure_fact(GateGap.PRODUCER_BOUND_EXCEEDED,
                detail='measured source-size Review exceeds the original source or retained-output allowance'),
            SourceNativeSizeWork(plan,False,0,0))
    measurement=native_source_output_size_assessment(parent.source_scan_geometry,batch,parent,
                                                     source_output_count=plan.frame_count)
    proof=measurement.proof
    donors=len(measurement.donors)
    outputs=[];failure=None;detail=None
    if proof is None:
        failure=(SourceNativeSizeFailure.SIZE_CONFLICT
            if measurement.failure==NativeSourceSizeFailure.SIZE_EVIDENCE_CONFLICT
            else SourceNativeSizeFailure.INDEPENDENT_SIZE_UNAVAILABLE)
        detail=measurement.detail or measurement.failure.value
    evaluations=0
    if proof is not None:
        try:
            for output in native_outputs:
                evaluations+=1
                outputs.append(common_h_output_footprint((parent,),(output,),native_photo_output_size_proof=proof))
        except ValueError as error:
            outputs=[]
            failure,detail=SourceNativeSizeFailure.OUTPUT_UNAVAILABLE,str(error)
    fact=(None if failure is None else failure_fact(
        GateGap.OUTPUT_FOOTPRINT_UNAVAILABLE if failure==SourceNativeSizeFailure.OUTPUT_UNAVAILABLE
        else GateGap.SOURCE_SCAN_GEOMETRY_UNAVAILABLE,detail=detail))
    return SourceNativeSizeReview(identity,parent,measurement,tuple(outputs),failure,fact,
        SourceNativeSizeWork(plan,True,donors,evaluations))
