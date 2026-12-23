"""Replay a derived window against its unchanged full primary and old quotas."""

from types import SimpleNamespace

from x5crop.detection.photo_geometry.fixed_window_center_review import (
    FixedWindowCenterReview, evaluate_fixed_window_center_review, fixed_window_center_plan,
)
from x5crop.detection.photo_geometry.fixed_window_center_context import (
    build_fixed_window_center_review, fixed_window_center_prior_count,
)
from x5crop.detection.photo_geometry.native_member_review import NativeMemberReviewPortfolio
from x5crop.detection.photo_geometry.output_model import OutputFootprint
from x5crop.detection.photo_geometry.template_placement import FormatPlacement
from x5crop.report.read_models import typed_read_model
from x5crop.run_local_identity import source_identity_scope

from .native_member_review_validation import _context
from .phase_output_validation import assert_replayed_facts
from .source_native_size_validation import _identities, assert_original_review_output_protection


def _compare(expected, actual, preserved):
    assert_replayed_facts(typed_read_model(expected), actual,
        additional_allocated_prefixes={'fixed-window-center-review', 'common-h-footprint'},
        preserved_ids=preserved)


def validate_fixed_window_center_review(lane, *, source_output_count, source_geometry,
                                       expected_source_extent, read_proof):
    if 'fixed_window_center_review' not in lane:
        raise ValueError('lane lost its fixed-window center Review record')
    proposal = lane['placement_proposal']
    applicable = (lane['selected_placement_id'] is None and proposal['placement_id'] is not None
        and len(proposal['output_footprints']) == source_output_count)
    raw = lane['fixed_window_center_review']
    if applicable != (raw is not None):
        raise ValueError('window Review omitted or invented its complete unselected primary')
    if raw is None:
        return None
    review = read_proof(raw, FixedWindowCenterReview)
    parent = review.parent_placement
    native = tuple(read_proof(item, OutputFootprint) for item in proposal['output_footprints'])
    if (parent.lane_id != lane['lane_id'] or parent.placement_id != proposal['placement_id']
            or parent.source_scan_geometry != source_geometry
            or parent.output_slot_count != source_output_count
            or review.original_output_footprints != native
            or review.peak_temporary_bytes > lane['peak_temporary_bytes']
            or any(output.source_extent != expected_source_extent for output in native)):
        raise ValueError('window Review changed its original complete source or output authority')
    context = _context(lane, source_output_count=source_output_count, read_proof=read_proof)
    members = (None if lane['native_member_review'] is None else
               read_proof(lane['native_member_review'], NativeMemberReviewPortfolio))
    preserved = _identities(typed_read_model(parent), proposal)
    with source_identity_scope(reserved_ids=preserved):
        assert_original_review_output_protection(parent, native, expected_source_extent, lane=lane, read_proof=read_proof)
        plan = fixed_window_center_plan(parent, native,
            prior_retained_proposal_count=fixed_window_center_prior_count(context,
                independent=context.independent_phase_review, sized=context.source_native_size_review,
                members=members),
            prior_source_value_visit_bound=review.work.plan.prior_source_value_visit_bound,
            prior_peak_temporary_bytes=review.work.plan.prior_peak_temporary_bytes)
        if plan != review.work.plan:
            raise ValueError('window Review changed its original work, source limits or occupied positions')
        cross_id = lane.get("cross_runner_proposal_placement_id")
        alternative = next((tuple(read_proof(o, OutputFootprint) for o in a["output_footprints"])
                            for a in lane["alternative_placement_proposals"]
                            if cross_id is not None and a["placement_id"] == cross_id), ())
        _compare(evaluate_fixed_window_center_review(parent, native, plan, cross_alternative=alternative),
                 raw, preserved)
    return review


def validate_fixed_window_center_context(lane, production, prepared, *, source_output_count, read_proof):
    if ('fixed_window_center_review' not in lane or 'fixed_window_center_review' not in production
            or lane['fixed_window_center_review'] != production['fixed_window_center_review']):
        raise ValueError('development window Review changed production facts')
    original = _context(production, source_output_count=source_output_count, read_proof=read_proof,
        prepared=prepared,
        placements=tuple(read_proof(item, FormatPlacement) for item in lane['placement_competition']['placements']))
    original.selected_placement = production['selected_placement_id']
    cross_id = production.get("cross_runner_proposal_placement_id")
    original.placement_competition.cross_runner_proposal_placement_id = cross_id
    for item, raw in zip(original.alternative_placement_proposals,
                         production['alternative_placement_proposals'], strict=True):
        if cross_id is not None and item.placement_id == cross_id:
            item.output_footprints = tuple(read_proof(o, OutputFootprint) for o in raw['output_footprints'])
    proposal = production['placement_proposal']
    original.placement_proposal = SimpleNamespace(placement_id=proposal['placement_id'],
        output_footprints=tuple(read_proof(item, OutputFootprint) for item in proposal['output_footprints']))
    original.native_member_review = (None if production['native_member_review'] is None else
        read_proof(production['native_member_review'], NativeMemberReviewPortfolio))
    preserved = _identities(typed_read_model(original.placement_competition.placements), proposal)
    with source_identity_scope(reserved_ids=preserved):
        _compare(build_fixed_window_center_review(original, source_output_count=source_output_count),
            lane['fixed_window_center_review'], preserved)
