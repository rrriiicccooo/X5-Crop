"""Bind one post-Gate window recipe to the unchanged whole-source primary."""

from __future__ import annotations

from .fixed_window_center_review import (
    evaluate_fixed_window_center_review, fixed_window_center_plan,
)
from .source_native_size_review import source_native_size_prior_value_visits
from .template_retained_proposal_capacity import retained_source_proposal_count


def fixed_window_center_parent(lane, *, source_output_count):
    if type(source_output_count) is not int or source_output_count < 1:
        raise ValueError('window Review requires the complete requested source count')
    proposal = lane.placement_proposal
    if (lane.selected_placement is not None or proposal.placement_id is None
            or len(proposal.output_footprints) != source_output_count):
        return None
    parents = tuple(parent for parent in lane.placement_competition.placements
                    if parent.placement_id == proposal.placement_id)
    if len(parents) != 1:
        raise ValueError('window Review lost its original primary placement')
    parent = parents[0]
    return parent if parent.output_slot_count == source_output_count else None


def fixed_window_center_prior_count(lane, *, independent, sized, members):
    count = retained_source_proposal_count(
        (item.placement_id for item in (lane.placement_proposal, *lane.alternative_placement_proposals)),
        independent_review_count=0 if independent is None else len(independent.reviews),
        has_common_output=lane.common_h_output is not None,
        has_common_phase=getattr(lane.placement_competition, 'common_phase_output', None) is not None)
    count += int(sized is not None and sized.work.plan.retention_available)
    count += 0 if members is None else len(members.reviews)
    return count


def build_fixed_window_center_review_from_parents(lane, *, source_output_count,
                                                  independent, sized, members):
    parent = fixed_window_center_parent(lane, source_output_count=source_output_count)
    if parent is None:
        return None
    from .template_runtime_model import (
        current_output_retained_byte_bound, photo_frame_post_gate_retained_byte_bound,
        template_placement_peak_temporary_bytes,
    )
    recovery = lane.global_common_size_recovery
    visits = source_native_size_prior_value_visits(lane)
    visits += 0 if sized is None else sized.work.charged_value_visit_bound
    visits += 0 if members is None else members.work.charged_value_visit_bound
    visits += 0 if recovery is None else recovery.size_work.charged_value_visit_bound
    retained = 0 if independent is None else independent.peak_temporary_bytes
    retained += 0 if sized is None else sized.own_retained_byte_bound
    retained += 0 if members is None else members.own_retained_byte_bound
    retained += 0 if recovery is None else recovery.own_retained_byte_bound
    retained += photo_frame_post_gate_retained_byte_bound(lane.photo_frame_cross, lane.photo_frame_output_attempt)
    retained += current_output_retained_byte_bound(lane.prepared, lane.primary_output_qualification)
    common = lane.common_h_output
    if (common is not None and common.photo_frame_cross is None
            and (recovery is None or recovery.failure is None)):
        from .template_global_common_size import global_common_retained_byte_bound
        retained += global_common_retained_byte_bound(common)
    plan = fixed_window_center_plan(parent, lane.placement_proposal.output_footprints,
        prior_retained_proposal_count=fixed_window_center_prior_count(
            lane, independent=independent, sized=sized, members=members),
        prior_source_value_visit_bound=visits,
        prior_peak_temporary_bytes=retained + template_placement_peak_temporary_bytes(
            lane.prepared, lane.photo_frame_cross, lane.photo_frame_output_attempt,
            lane.primary_output_qualification))
    cross_id = lane.placement_competition.cross_runner_proposal_placement_id
    alternative = next((a.output_footprints for a in lane.alternative_placement_proposals
                        if cross_id is not None and a.placement_id == cross_id), ())
    return evaluate_fixed_window_center_review(parent, lane.placement_proposal.output_footprints, plan,
                                             cross_alternative=alternative)


def build_fixed_window_center_review(lane, *, source_output_count):
    return build_fixed_window_center_review_from_parents(lane, source_output_count=source_output_count,
        independent=lane.independent_phase_review, sized=lane.source_native_size_review,
        members=lane.native_member_review)
