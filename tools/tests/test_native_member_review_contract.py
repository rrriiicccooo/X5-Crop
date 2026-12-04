"""Synthetic contracts for post-Gate native-member Review retention."""

from dataclasses import replace
import unittest
from unittest.mock import patch

from x5crop.detection.photo_geometry.native_member_review import (
    NativeMemberReviewFailure,
    evaluate_native_member_reviews,
    native_member_review_outputs,
    native_member_review_plan,
    native_member_review_required,
)
from x5crop.detection.photo_geometry.template_common_output import materialize_common_h_output
from x5crop.detection.photo_geometry.template_output import template_direct_use_budget_assessment
from tools.tests.output_fixture_support import (
    _authority,
    _case,
    _lane,
    _placement,
    native_output,
    translated_h,
)


def _common_with_two_global_members():
    """A complete one-slot Common whose union window exceeds fixed coverage."""
    first = _placement()
    second = translated_h(first, 30)
    common = materialize_common_h_output(
        (first, second), ((0, 1), ()), lane=_lane(), layout="horizontal",
    )
    if common.failure is not None or len(common.output_footprints) != 1:
        raise AssertionError("synthetic Common did not produce one complete output")
    # Use a real typed authority produced by the existing fixture owner.  The
    # synthetic common uses the same two-member shape; only the run-local
    # parent/member identities differ.
    authority_case = _case()
    authority = _authority(authority_case)
    if len(authority.member_placement_ids) != len(common.placements):
        raise AssertionError("typed authority fixture has a different member shape")
    authority = replace(
        authority,
        placement_id=common.placement_id,
        member_placement_ids=tuple(item.placement_id for item in common.placements),
    )
    return common, authority


class NativeMemberReviewContractTest(unittest.TestCase):
    def test_complete_global_members_are_retained_with_own_budget_facts(self):
        common, authority = _common_with_two_global_members()
        self.assertFalse(all(output.budget_supported for output in common.output_footprints))
        self.assertTrue(native_member_review_required(common, authority, source_output_count=1))
        self.assertFalse(native_member_review_required(common, authority, source_output_count=2))
        self.assertFalse(native_member_review_required(common, object(), source_output_count=1))

        plan = native_member_review_plan(
            common, prior_retained_proposal_count=0,
            prior_source_value_visit_bound=0, prior_peak_temporary_bytes=0,
        )
        portfolio = evaluate_native_member_reviews(common, plan, occupied_placement_ids=())

        self.assertIsNone(portfolio.failure_kind)
        self.assertEqual([item.placement_id for item in portfolio.reviews],
                         [item.placement_id for item in common.placements])
        for reference, placement in zip(portfolio.reviews, common.placements, strict=True):
            output = native_member_review_outputs(common, reference)
            expected = tuple(template_direct_use_budget_assessment(placement, item)
                             for item in output)
            self.assertEqual(reference.direct_use_budget_assessments, expected)
        self.assertGreater(portfolio.work.budget_evaluation_count, 0)

    def test_dereference_returns_original_native_objects_and_rejects_forged_slot(self):
        common, _authority_fixture = _common_with_two_global_members()
        plan = native_member_review_plan(
            common, prior_retained_proposal_count=0,
            prior_source_value_visit_bound=0, prior_peak_temporary_bytes=0,
        )
        portfolio = evaluate_native_member_reviews(common, plan, occupied_placement_ids=())
        reference = portfolio.reviews[0]
        returned = native_member_review_outputs(common, reference)
        self.assertIs(returned[0], common.output_footprints[0].members[0])
        self.assertEqual(returned[0].geometry_id, reference.output_geometry_ids[0])

        forged = replace(reference, output_member_indices=(1,))
        with self.assertRaisesRegex(ValueError, "slot ownership"):
            native_member_review_outputs(common, forged)

    def test_occupied_member_is_excluded_without_changing_the_other_member(self):
        common, _authority_fixture = _common_with_two_global_members()
        occupied = (common.placements[0].placement_id,)
        plan = native_member_review_plan(
            common, prior_retained_proposal_count=1,
            prior_source_value_visit_bound=0, prior_peak_temporary_bytes=0,
            occupied_placement_ids=occupied,
        )
        portfolio = evaluate_native_member_reviews(common, plan, occupied_placement_ids=occupied)
        self.assertEqual(len(portfolio.reviews), 1)
        self.assertEqual(portfolio.reviews[0].placement_id, common.placements[1].placement_id)

    def test_capacity_is_all_or_none_and_does_not_run_member_budget_checks(self):
        common, _authority_fixture = _common_with_two_global_members()
        plan = native_member_review_plan(
            common, prior_retained_proposal_count=34,
            prior_source_value_visit_bound=0, prior_peak_temporary_bytes=0,
        )
        with patch(
            "x5crop.detection.photo_geometry.native_member_review.template_direct_use_budget_assessment",
            side_effect=AssertionError("capacity refusal must precede own-budget evaluation"),
        ):
            portfolio = evaluate_native_member_reviews(common, plan, occupied_placement_ids=())
        self.assertEqual(portfolio.failure_kind, NativeMemberReviewFailure.CAPACITY_EXCEEDED)
        self.assertEqual(portfolio.reviews, ())
        self.assertEqual(portfolio.work.budget_evaluation_count, 0)

    def test_capacity_exactly_thirty_five_retains_the_complete_member_set(self):
        common, _authority_fixture = _common_with_two_global_members()
        plan = native_member_review_plan(
            common, prior_retained_proposal_count=33,
            prior_source_value_visit_bound=0, prior_peak_temporary_bytes=0,
        )
        portfolio = evaluate_native_member_reviews(common, plan, occupied_placement_ids=())
        self.assertIsNone(portfolio.failure_kind)
        self.assertEqual(len(portfolio.reviews), 2)
        self.assertEqual(plan.prior_retained_proposal_count + len(portfolio.reviews), 35)

    def test_source_budget_bound_refuses_before_any_member_evaluation(self):
        common, _authority_fixture = _common_with_two_global_members()
        unconstrained = native_member_review_plan(
            common, prior_retained_proposal_count=0,
            prior_source_value_visit_bound=0, prior_peak_temporary_bytes=0,
        )
        plan = replace(
            unconstrained,
            maximum_source_value_visits=(
                unconstrained.scan_visit_bound + unconstrained.assessment_visit_bound - 1
            ),
        )
        with patch(
            "x5crop.detection.photo_geometry.native_member_review.template_direct_use_budget_assessment",
            side_effect=AssertionError("bound refusal must precede own-budget evaluation"),
        ):
            portfolio = evaluate_native_member_reviews(common, plan, occupied_placement_ids=())
        self.assertEqual(portfolio.failure_kind, NativeMemberReviewFailure.BOUND_EXCEEDED)
        self.assertEqual(portfolio.reviews, ())
        self.assertFalse(portfolio.work.scan_started)

    def test_full_source_pool_stops_before_metadata_and_occupied_identity_scan(self):
        common, _authority_fixture = _common_with_two_global_members()
        pixels = common.output_footprints[0].source_extent.width * common.output_footprints[0].source_extent.height

        def forbidden_occupied_scan():
            raise AssertionError("occupied identity scan must not run after full source pool")

        plan = native_member_review_plan(
            common, prior_retained_proposal_count=0,
            prior_source_value_visit_bound=128 * pixels,
            prior_peak_temporary_bytes=0,
            occupied_placement_ids=forbidden_occupied_scan,
        )
        self.assertFalse(plan.metadata_sized)
        self.assertEqual(plan.polygon_vertex_count, 0)
        self.assertEqual(plan.identity_character_count, 0)
        self.assertFalse(plan.admitted)
        portfolio = evaluate_native_member_reviews(common, plan, occupied_placement_ids=())
        self.assertEqual(portfolio.failure_kind, NativeMemberReviewFailure.BOUND_EXCEEDED)
        self.assertEqual(portfolio.work.charged_value_visit_bound, 0)
        self.assertEqual(portfolio.work.peak_temporary_bytes, 0)

    def test_preflight_can_fit_while_full_member_budget_cannot(self):
        common, _authority_fixture = _common_with_two_global_members()
        pixels = common.output_footprints[0].source_extent.width * common.output_footprints[0].source_extent.height
        baseline = native_member_review_plan(
            common, prior_retained_proposal_count=0,
            prior_source_value_visit_bound=0, prior_peak_temporary_bytes=0,
        )
        prior = 128 * pixels - baseline.preflight_visit_bound
        plan = native_member_review_plan(
            common, prior_retained_proposal_count=0,
            prior_source_value_visit_bound=prior, prior_peak_temporary_bytes=0,
        )
        self.assertTrue(plan.metadata_sized)
        self.assertTrue(plan.preflight_admitted)
        self.assertFalse(plan.admitted)
        portfolio = evaluate_native_member_reviews(common, plan, occupied_placement_ids=())
        self.assertEqual(portfolio.failure_kind, NativeMemberReviewFailure.BOUND_EXCEEDED)
        self.assertFalse(portfolio.work.scan_started)
        self.assertEqual(portfolio.work.charged_value_visit_bound, plan.preflight_visit_bound)
        self.assertEqual(portfolio.work.peak_temporary_bytes, plan.preflight_peak_byte_bound)
        self.assertLessEqual(prior + portfolio.work.charged_value_visit_bound, 128 * pixels)

    def test_occupied_ids_are_part_of_identity_metadata_budget(self):
        common, _authority_fixture = _common_with_two_global_members()
        baseline = native_member_review_plan(
            common, prior_retained_proposal_count=0,
            prior_source_value_visit_bound=0, prior_peak_temporary_bytes=0,
        )
        occupied = (common.placements[0].placement_id,)
        with_occupied = native_member_review_plan(
            common, prior_retained_proposal_count=0,
            prior_source_value_visit_bound=0, prior_peak_temporary_bytes=0,
            occupied_placement_ids=occupied,
        )
        self.assertEqual(
            with_occupied.identity_character_count - baseline.identity_character_count,
            len(occupied[0]),
        )

    def test_reused_native_output_still_prices_every_member_budget(self):
        first = _placement()
        second = translated_h(first, 5)
        native = native_output(first)
        common = materialize_common_h_output(
            (first, second), ((0, 1), (0, 1)), lane=_lane(), layout="horizontal",
            reusable=((first, (native,)),),
        )
        self.assertEqual(common.work.reused_projection_count, 1)
        self.assertEqual(common.work.projection_count, 1)
        self.assertEqual(common.work.output_evaluation_count, 1)
        self.assertEqual(common.work.member_budget_evaluation_bound, 2)
        plan = native_member_review_plan(
            common, prior_retained_proposal_count=0,
            prior_source_value_visit_bound=0, prior_peak_temporary_bytes=0,
        )
        self.assertEqual(plan.native_output_count, common.work.member_budget_evaluation_bound)
        self.assertEqual(plan.frame_count, common.work.common_output_evaluation_count)

    def test_photo_scoped_members_cannot_be_spread_to_other_slots(self):
        """A local one-slot member is never promoted to a three-slot output."""
        from tools.tests.test_photo_frame_output_replay_contract import _fixture, _produce

        case = _fixture()
        _batch, attempt = _produce(case, source_count=3)
        self.assertIsNotNone(attempt)
        common = attempt.common_output
        plan = native_member_review_plan(
            common, prior_retained_proposal_count=0,
            prior_source_value_visit_bound=0, prior_peak_temporary_bytes=0,
        )
        portfolio = evaluate_native_member_reviews(common, plan, occupied_placement_ids=())
        self.assertEqual(portfolio.reviews, ())


if __name__ == "__main__":
    unittest.main()
