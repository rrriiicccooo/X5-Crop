"""Replay Review references against the unchanged complete Common parent."""

from types import SimpleNamespace

from x5crop.detection.photo_geometry.native_member_review import (
    NativeMemberReviewPortfolio, build_native_member_review,
    evaluate_native_member_reviews, native_member_review_occupied_ids,
    native_member_review_outputs, native_member_review_plan, native_member_review_required,
)
from x5crop.detection.photo_geometry.source_native_size_review import SourceNativeSizeReview
from x5crop.detection.photo_geometry.template_common_output import CommonHOutput, CommonHOutputAuthority
from x5crop.detection.photo_geometry.template_global_common_size import GlobalCommonSizeRecovery
from x5crop.detection.photo_geometry.template_phase_review import IndependentPhaseReviewPortfolio
from x5crop.detection.photo_geometry.template_placement import FormatPlacement
from x5crop.detection.photo_geometry.template_retained_proposal_capacity import retained_source_proposal_count
from x5crop.report.read_models import typed_read_model

from .photo_frame_report_validation import read_photo_frame_output_records


def _context(lane, *, source_output_count, read_proof, prepared=None, placements=None):
    def optional(name, kind):
        return None if lane[name] is None else read_proof(lane[name], kind)

    batch, attempt = read_photo_frame_output_records(lane,
        source_output_count=source_output_count, read_proof=read_proof)
    from .current_output_validation import read_current_output_records
    _, qualification = read_current_output_records(lane, read_proof=read_proof)
    if placements is None:
        # The existing report owner has already required exactly one proposal
        # for each canonical placement, including unavailable attempts.
        placements = tuple(SimpleNamespace(placement_id=item['placement_id'])
            for item in (lane['placement_proposal'], *lane['alternative_placement_proposals'])
            if item['placement_id'] is not None)
    return SimpleNamespace(
        prepared=prepared,
        primary_output_qualification=qualification,
        common_h_output=optional('common_h_output', CommonHOutput),
        placement_competition=SimpleNamespace(
            placements=placements,
            common_phase_output=lane.get("common_phase_selection"),
            common_h_authority=optional('common_h_authority', CommonHOutputAuthority)),
        placement_proposal=SimpleNamespace(placement_id=lane['placement_proposal']['placement_id']),
        alternative_placement_proposals=tuple(SimpleNamespace(placement_id=item['placement_id'])
            for item in lane['alternative_placement_proposals']),
        independent_phase_review=optional('independent_phase_review', IndependentPhaseReviewPortfolio),
        source_native_size_review=optional('source_native_size_review', SourceNativeSizeReview),
        global_common_size_recovery=optional('global_common_size_recovery', GlobalCommonSizeRecovery),
        photo_frame_cross=batch, photo_frame_output_attempt=attempt,
    )


def _prior_count(context):
    independent = context.independent_phase_review
    count = retained_source_proposal_count(
        (item.placement_id for item in (context.placement_proposal, *context.alternative_placement_proposals)),
        independent_review_count=0 if independent is None else len(independent.reviews),
        has_common_output=context.common_h_output is not None,
        has_common_phase=context.placement_competition.common_phase_output is not None)
    sized = context.source_native_size_review
    return count + int(sized is not None and sized.work.plan.retention_available)


def validate_native_member_review(lane, *, source_output_count, expected_source_extent, read_proof):
    """Ordinary reports preserve every eligible native member and its own budget.

    Native geometry is already owned and replayed by Common. Only references,
    complete requested-slot identity, old occupancy and pure budget checks are
    rebuilt here. Development subsequently binds the recorded resource priors.
    """
    if 'native_member_review' not in lane:
        raise ValueError('lane lost its native-member Review record')
    context = _context(lane, source_output_count=source_output_count, read_proof=read_proof)
    common = context.common_h_output
    required = native_member_review_required(common, context.placement_competition.common_h_authority,
        source_output_count=source_output_count)
    raw = lane['native_member_review']
    if required != (raw is not None):
        raise ValueError('native-member Review omitted or invented an applicable complete parent')
    if raw is None:
        return None
    portfolio = read_proof(raw, NativeMemberReviewPortfolio)
    if (portfolio.parent_common_id != common.placement_id or common.lane_id != lane['lane_id']
            or portfolio.work.peak_temporary_bytes > lane['peak_temporary_bytes']
            or lane['selected_placement_id'] in {item.placement_id for item in portfolio.reviews}
            or any(output.source_extent != expected_source_extent for output in common.output_footprints)):
        raise ValueError('native-member Review changed its original parent or automatic output authority')
    recorded = portfolio.work.plan
    occupied = native_member_review_occupied_ids(context)
    plan = native_member_review_plan(common, prior_retained_proposal_count=_prior_count(context),
        prior_source_value_visit_bound=recorded.prior_source_value_visit_bound,
        prior_peak_temporary_bytes=recorded.prior_peak_temporary_bytes,
        occupied_placement_ids=occupied)
    if plan != recorded:
        raise ValueError('native-member Review changed its complete input accounting or original source limits')
    expected = evaluate_native_member_reviews(common, plan,
        occupied_placement_ids=occupied)
    if typed_read_model(expected) != raw:
        raise ValueError('native-member Review changed complete member retention, references or own budgets')
    for reference in portfolio.reviews:
        outputs = native_member_review_outputs(common, reference)
        if (len(outputs) != source_output_count
                or any(output.source_extent != expected_source_extent for output in outputs)):
            raise ValueError('native-member Review borrowed an incomplete or different source')
    return portfolio


def validate_native_member_review_context(lane, production, prepared, *, source_output_count, read_proof):
    """Bind post-Gate priors to verified immutable parents without solving again."""
    if ('native_member_review' not in lane or 'native_member_review' not in production
            or lane['native_member_review'] != production['native_member_review']):
        raise ValueError('development native-member Review changed production facts')
    original = _context(production, source_output_count=source_output_count,
        read_proof=read_proof, prepared=prepared,
        placements=tuple(read_proof(item, FormatPlacement) for item in lane['placement_competition']['placements']))
    expected = build_native_member_review(original, source_output_count=source_output_count)
    if typed_read_model(expected) != lane['native_member_review']:
        raise ValueError('native-member Review changed its original post-Gate resource priors or applicability')
