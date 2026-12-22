"""Post-Gate references to already measured, whole-request native outputs."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum

from ...domain import EvidenceState
from ..gate_checks import DetectionFailureFact, GateGap, failure_fact
from .output_model import DirectUseBudgetAssessment
from .template_common_output import CommonHOutput, CommonHOutputAuthority
from .template_output import template_direct_use_budget_assessment
from .template_retained_proposal_capacity import (
    MAX_RETAINED_SOURCE_PROPOSALS, retained_source_proposal_count,
)


class NativeMemberReviewFailure(str, Enum):
    BOUND_EXCEEDED = 'bound_exceeded'
    CAPACITY_EXCEEDED = 'capacity_exceeded'


@dataclass(frozen=True)
class NativeMemberReviewPlan:
    member_count: int
    frame_count: int
    native_output_count: int
    polygon_vertex_count: int
    identity_character_count: int
    prior_retained_proposal_count: int
    prior_source_value_visit_bound: int
    maximum_source_value_visits: int
    prior_peak_temporary_bytes: int
    maximum_temporary_bytes: int
    metadata_sized: bool = True
    preflight_visit_bound: int = field(init=False)
    preflight_peak_byte_bound: int = field(init=False)
    scan_visit_bound: int = field(init=False)
    assessment_visit_bound: int = field(init=False)
    retained_byte_bound: int = field(init=False)
    own_peak_byte_bound: int = field(init=False)

    def __post_init__(self):
        if (any(type(value) is not int or value < 0 for name, value in self.__dict__.items()
                if name != 'metadata_sized')
                or type(self.metadata_sized) is not bool
                or not self.metadata_sized and (self.polygon_vertex_count or self.identity_character_count)
                or min(self.member_count, self.frame_count, self.native_output_count) < 1
                or self.prior_retained_proposal_count > MAX_RETAINED_SOURCE_PROPOSALS):
            raise ValueError('native member Review lost its original bounded input sizes')
        m, f, u, v, i = (self.member_count, self.frame_count, self.native_output_count,
                         self.polygon_vertex_count, self.identity_character_count)
        preflight = 4096 + 128 * (m + f + u + self.prior_retained_proposal_count)
        preflight_peak = 8192 + 256 * (m + f + u + self.prior_retained_proposal_count)
        scan = preflight + 16 * i
        # Reserve construction, the runtime parent check and two external
        # replays. None of them reads pixels, fits lines or projects geometry.
        assessment = 4 * (4096 * u + 256 * (v + u) * max(1, (v + 1).bit_length()))
        retained = 4096 + 2048 * (m + u) + 4 * i
        peak = retained + 8192 + 256 * (m + f + u + self.prior_retained_proposal_count) + 64 * v
        for name, value in (('preflight_visit_bound', preflight), ('preflight_peak_byte_bound', preflight_peak),
                            ('scan_visit_bound', scan), ('assessment_visit_bound', assessment),
                            ('retained_byte_bound', retained), ('own_peak_byte_bound', peak)):
            object.__setattr__(self, name, value)
        if self.metadata_sized and not self.preflight_admitted:
            raise ValueError('native member Review sized metadata outside the original source allowance')

    @property
    def preflight_admitted(self):
        return (self.prior_source_value_visit_bound + self.preflight_visit_bound <= self.maximum_source_value_visits
                and self.prior_peak_temporary_bytes + self.preflight_peak_byte_bound <= self.maximum_temporary_bytes)

    @property
    def admitted(self):
        return (self.metadata_sized and self.preflight_admitted
                and self.prior_source_value_visit_bound + self.scan_visit_bound + self.assessment_visit_bound
                <= self.maximum_source_value_visits
                and self.prior_peak_temporary_bytes + self.own_peak_byte_bound <= self.maximum_temporary_bytes)


@dataclass(frozen=True)
class NativeMemberReviewReference:
    member_index: int
    placement_id: str
    output_member_indices: tuple[int, ...]
    output_geometry_ids: tuple[str, ...]
    direct_use_budget_assessments: tuple[DirectUseBudgetAssessment, ...]

    def __post_init__(self):
        if (type(self.member_index) is not int or self.member_index < 0
                or not isinstance(self.placement_id, str) or not self.placement_id
                or not isinstance(self.output_member_indices, tuple)
                or not isinstance(self.output_geometry_ids, tuple) or not self.output_geometry_ids
                or any(not isinstance(identity, str) or not identity for identity in self.output_geometry_ids)
                or not isinstance(self.direct_use_budget_assessments, tuple)
                or len(set(self.output_geometry_ids)) != len(self.output_geometry_ids)
                or len(self.output_member_indices) != len(self.output_geometry_ids)
                or any(type(index) is not int or index < 0 for index in self.output_member_indices)
                or len(self.direct_use_budget_assessments) != len(self.output_geometry_ids)
                or any(not isinstance(item, DirectUseBudgetAssessment)
                       for item in self.direct_use_budget_assessments)
                or tuple(item.geometry_id for item in self.direct_use_budget_assessments)
                    != self.output_geometry_ids):
            raise ValueError('native member Review lost its original footprint references or own budgets')


@dataclass(frozen=True)
class NativeMemberReviewWork:
    plan: NativeMemberReviewPlan
    scan_started: bool
    eligible_member_count: int
    budget_evaluation_count: int
    charged_value_visit_bound: int = field(init=False)
    peak_temporary_bytes: int = field(init=False)

    def __post_init__(self):
        if (not isinstance(self.plan, NativeMemberReviewPlan) or type(self.scan_started) is not bool
                or any(type(value) is not int or value < 0
                       for value in (self.eligible_member_count, self.budget_evaluation_count))
                or self.scan_started != self.plan.admitted
                or not self.scan_started and (self.eligible_member_count or self.budget_evaluation_count)
                or self.eligible_member_count > self.plan.member_count
                or self.budget_evaluation_count not in (0, self.eligible_member_count * self.plan.frame_count)):
            raise ValueError('native member Review changed its admitted complete work')
        visits = (0 if not self.plan.metadata_sized else self.plan.preflight_visit_bound)
        if self.scan_started:
            visits = self.plan.scan_visit_bound + (self.plan.assessment_visit_bound if self.budget_evaluation_count else 0)
        object.__setattr__(self, 'charged_value_visit_bound', visits)
        object.__setattr__(self, 'peak_temporary_bytes', self.plan.prior_peak_temporary_bytes
            + (self.plan.own_peak_byte_bound if self.scan_started else
               self.plan.preflight_peak_byte_bound if self.plan.metadata_sized else 0))


@dataclass(frozen=True)
class NativeMemberReviewPortfolio:
    parent_common_id: str
    reviews: tuple[NativeMemberReviewReference, ...]
    failure_kind: NativeMemberReviewFailure | None
    failure: DetectionFailureFact | None
    work: NativeMemberReviewWork
    scope: str = field(default='review_only', init=False)

    def __post_init__(self):
        if (not isinstance(self.parent_common_id, str) or not self.parent_common_id
                or not isinstance(self.work, NativeMemberReviewWork)
                or not isinstance(self.reviews, tuple)
                or any(not isinstance(item, NativeMemberReviewReference) for item in self.reviews)
                or (self.failure_kind is None) != (self.failure is None)
                or self.failure_kind is not None and not isinstance(self.failure_kind, NativeMemberReviewFailure)
                or self.failure is not None and not isinstance(self.failure, DetectionFailureFact)
                or self.failure is not None and self.reviews
                or len(self.reviews) != (0 if self.failure is not None else self.work.eligible_member_count)
                or self.work.budget_evaluation_count != len(self.reviews) * self.work.plan.frame_count
                or self.work.plan.prior_retained_proposal_count + len(self.reviews) > MAX_RETAINED_SOURCE_PROPOSALS
                or len({item.placement_id for item in self.reviews}) != len(self.reviews)
                or tuple(item.member_index for item in self.reviews)
                    != tuple(sorted({item.member_index for item in self.reviews}))
                or any(item.member_index >= self.work.plan.member_count
                       or len(item.output_geometry_ids) != self.work.plan.frame_count for item in self.reviews)
                or (not self.work.scan_started) != (self.failure_kind == NativeMemberReviewFailure.BOUND_EXCEEDED)
                or self.failure_kind == NativeMemberReviewFailure.CAPACITY_EXCEEDED
                    and self.work.plan.prior_retained_proposal_count + self.work.eligible_member_count
                        <= MAX_RETAINED_SOURCE_PROPOSALS):
            raise ValueError('native member Review changed its complete ordered retention or original allowance')

    @property
    def peak_temporary_bytes(self):
        return self.work.peak_temporary_bytes

    @property
    def own_retained_byte_bound(self):
        return self.work.plan.retained_byte_bound if self.work.scan_started else 0


def native_member_review_required(common, authority, *, source_output_count):
    if type(source_output_count) is not int or source_output_count < 1:
        raise ValueError('native member Review requires an exact requested slot count')
    return (isinstance(common, CommonHOutput) and common.failure is None
        and isinstance(authority, CommonHOutputAuthority) and authority.state == EvidenceState.SUPPORTED
        and authority.placement_id == common.placement_id
        and common.output_slot_count == source_output_count
        and len(common.output_footprints) == source_output_count
        and not common.budget_supported)


def native_member_review_plan(common, *, prior_retained_proposal_count,
        prior_source_value_visit_bound, prior_peak_temporary_bytes, occupied_placement_ids=()):
    outputs = common.output_footprints
    extent = outputs[0].source_extent
    pixels = extent.width * extent.height
    sizes = dict(member_count=common.work.member_count, frame_count=common.work.common_output_evaluation_count,
        native_output_count=common.work.member_budget_evaluation_bound,
        prior_retained_proposal_count=prior_retained_proposal_count,
        prior_source_value_visit_bound=prior_source_value_visit_bound, maximum_source_value_visits=128 * pixels,
        prior_peak_temporary_bytes=prior_peak_temporary_bytes, maximum_temporary_bytes=10 * pixels + 32 * 1024 * 1024)
    # Read already charged scalar receipts first. A full source pool must not
    # trigger even an identity/vertex-length walk and then charge past its cap.
    preflight = NativeMemberReviewPlan(**sizes, polygon_vertex_count=0, identity_character_count=0,
                                      metadata_sized=False)
    if not preflight.preflight_admitted:
        return preflight
    if callable(occupied_placement_ids):
        occupied_placement_ids = occupied_placement_ids()
    native_count = vertices = 0
    characters = sum(len(identity) for identity in occupied_placement_ids)
    for placement in common.placements:
        characters += len(placement.placement_id) + len(placement.lane_id)
    for output in outputs:
        native_count += len(output.members)
        for member in output.members:
            vertices += (len(member.mandatory_source_footprint) + len(member.requested_source_footprint)
                         + len(member.required_source_footprint) + len(member.envelope.canonical_source_footprint))
            characters += len(member.geometry_id) + len(member.envelope.placement_id) + len(member.lane_id)
    if native_count != sizes['native_output_count']:
        raise ValueError('native member Review lost its already measured native output count')
    return NativeMemberReviewPlan(**sizes, polygon_vertex_count=vertices, identity_character_count=characters)


def native_member_review_outputs(common, reference):
    """Dereference original objects; never synthesize or repeat a local frame."""
    if (not isinstance(common, CommonHOutput) or not isinstance(reference, NativeMemberReviewReference)
            or reference.member_index >= len(common.placements)
            or common.placements[reference.member_index].placement_id != reference.placement_id
            or len(reference.output_member_indices) != len(common.output_footprints)):
        raise ValueError('native member Review changed its complete original parent')
    result = []
    for ordinal, (output, member_index, identity) in enumerate(zip(common.output_footprints,
            reference.output_member_indices, reference.output_geometry_ids, strict=True), 1):
        if member_index >= len(output.members):
            raise ValueError('native member Review borrowed a missing footprint')
        member = output.members[member_index]
        if (member.envelope.placement_id != reference.placement_id or member.geometry_id != identity
                or (member.lane_id, member.lane_ordinal) != (common.lane_id, ordinal)):
            raise ValueError('native member Review changed original requested slot ownership')
        result.append(member)
    return tuple(result)


def evaluate_native_member_reviews(common, plan, *, occupied_placement_ids):
    """Freeze every complete unrepresented member before any own-budget check."""
    failure_kind = None
    references = []
    eligible = []
    if not plan.admitted:
        failure_kind = NativeMemberReviewFailure.BOUND_EXCEEDED
    else:
        if (any(not isinstance(identity, str) or not identity for identity in occupied_placement_ids)
                or len(set(occupied_placement_ids)) != len(occupied_placement_ids)
                or len(occupied_placement_ids) > plan.prior_retained_proposal_count):
            raise ValueError('native member Review changed its original occupied identities')
        by_placement = {placement.placement_id: [] for placement in common.placements}
        for slot_index, output in enumerate(common.output_footprints):
            for member_index, member in enumerate(output.members):
                by_placement[member.envelope.placement_id].append((slot_index, member_index, member))
        occupied = set(occupied_placement_ids)
        expected = tuple((common.lane_id, ordinal) for ordinal in range(1, plan.frame_count + 1))
        for index, placement in enumerate(common.placements):
            entries = by_placement[placement.placement_id]
            if (placement.placement_id not in occupied and len(entries) == plan.frame_count
                    and tuple(entry[0] for entry in entries) == tuple(range(plan.frame_count))
                    and tuple((entry[2].lane_id, entry[2].lane_ordinal) for entry in entries) == expected):
                eligible.append((index, placement, entries))
        # An incomplete capacity prefix would add an arbitrary selection rule.
        # Preserve all existing roots and either retain this whole view or none.
        if plan.prior_retained_proposal_count + len(eligible) > MAX_RETAINED_SOURCE_PROPOSALS:
            failure_kind = NativeMemberReviewFailure.CAPACITY_EXCEEDED
        else:
            for index, placement, entries in eligible:
                references.append(NativeMemberReviewReference(index, placement.placement_id,
                    tuple(entry[1] for entry in entries), tuple(entry[2].geometry_id for entry in entries),
                    tuple(template_direct_use_budget_assessment(placement, entry[2]) for entry in entries)))
    fact = (None if failure_kind is None else failure_fact(GateGap.PRODUCER_BOUND_EXCEEDED,
        detail='complete native-member Review exceeds the original source or retained-output allowance'))
    return NativeMemberReviewPortfolio(common.placement_id, tuple(references), failure_kind, fact,
        NativeMemberReviewWork(plan, plan.admitted, len(eligible), len(references) * plan.frame_count))


def native_member_review_occupied_ids(lane):
    return _occupied_ids(lane, lane.independent_phase_review, lane.source_native_size_review)


def _occupied_ids(lane, independent, sized):
    identities = tuple(item.placement_id for item in (lane.placement_proposal, *lane.alternative_placement_proposals)
                       if item.placement_id is not None)
    if independent is not None:
        identities += tuple(item.proposal.placement_id for item in independent.reviews
                            if item.proposal.placement_id is not None)
    if sized is not None and sized.work.plan.retention_available:
        identities += (sized.placement_id,)
    return identities


def build_native_member_review(lane, *, source_output_count):
    """Keep existing native windows for Review after every original producer."""
    return build_native_member_review_from_parents(lane, source_output_count=source_output_count,
        independent=lane.independent_phase_review, sized=lane.source_native_size_review)


def build_native_member_review_from_parents(lane, *, source_output_count, independent, sized):
    """Consume completed Review parents before the one final lane validation."""
    common = lane.common_h_output
    if not native_member_review_required(common, lane.placement_competition.common_h_authority,
                                         source_output_count=source_output_count):
        return None
    from .source_native_size_review import source_native_size_prior_value_visits
    from .template_runtime_model import (
        photo_frame_post_gate_retained_byte_bound, template_placement_peak_temporary_bytes,
    )
    recovery = lane.global_common_size_recovery
    # A failed retained H parent and the complete phase output can coexist.
    # Both have already occupied a position before Review starts.
    count = retained_source_proposal_count(
        (item.placement_id for item in (lane.placement_proposal, *lane.alternative_placement_proposals)),
        independent_review_count=0 if independent is None else len(independent.reviews),
        has_common_output=True,
        has_common_phase=getattr(lane.placement_competition, 'common_phase_output', None) is not None)
    count += int(sized is not None and sized.work.plan.retention_available)
    visits = source_native_size_prior_value_visits(lane)
    visits += 0 if sized is None else sized.work.charged_value_visit_bound
    visits += 0 if recovery is None else recovery.size_work.charged_value_visit_bound
    retained = (0 if independent is None else independent.peak_temporary_bytes)
    retained += 0 if sized is None else sized.own_retained_byte_bound
    retained += 0 if recovery is None else recovery.own_retained_byte_bound
    retained += photo_frame_post_gate_retained_byte_bound(lane.photo_frame_cross, lane.photo_frame_output_attempt)
    if common.photo_frame_cross is None and (recovery is None or recovery.failure is None):
        from .template_global_common_size import global_common_retained_byte_bound
        retained += global_common_retained_byte_bound(common)
    occupied = []
    def occupied_ids():
        identities = _occupied_ids(lane, independent, sized)
        occupied.extend(identities)
        return identities
    plan = native_member_review_plan(common, prior_retained_proposal_count=count,
        prior_source_value_visit_bound=visits, prior_peak_temporary_bytes=retained
            + template_placement_peak_temporary_bytes(lane.prepared, lane.photo_frame_cross,
                lane.photo_frame_output_attempt, getattr(lane, 'primary_output_qualification', None)),
        occupied_placement_ids=occupied_ids)
    return evaluate_native_member_reviews(common, plan, occupied_placement_ids=tuple(occupied))
