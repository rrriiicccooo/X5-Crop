"""A full-only pair must not suppress a separately checked Review recipe."""

from dataclasses import replace
import unittest
from unittest.mock import patch

from tools.tests.test_cross_review_context_contract import fixture
from tools.tests.template_test_support import cross_binding
from x5crop.domain import FiniteInterval, ObservationId
from x5crop.detection.photo_geometry.model import BoundaryRole
from x5crop.detection.photo_geometry import template_cross as cross
from x5crop.detection.photo_geometry.template_cross_model import (
    CrossFailureKind, CrossFitStatus, CrossHeightProjectionBasis, CrossLineProjectionBasis,
    CrossRetainedProposalBasis,
)


def _inputs(*, spanning=False, conditional=False):
    original = fixture()
    top = replace(cross_binding(BoundaryRole.TOP, 'full-only-top', 100.0,
                               source_spanning=spanning),
                  full_interval_px=FiniteInterval(90.0, 110.0))
    bottom = cross_binding(BoundaryRole.BOTTOM, 'full-only-bottom', 350.0,
                           source_spanning=spanning)
    bottom_bindings = (bottom, original.bottom_bindings[1])
    if conditional:
        bottom_bindings += (replace(bottom,
            observation_id=ObservationId('observation:conditional-bottom'),
            run_id='conditional-bottom', conditional_family_ids=('conditional-family',)),)
    return replace(original, top_bindings=(top, original.top_bindings[1]),
                   bottom_bindings=bottom_bindings)


def _before(inputs):
    with patch.object(cross, '_retain_single_side_review', side_effect=lambda result, *_: result):
        return cross.fit_template_cross(inputs)


class CrossSingleReviewRetentionContractTest(unittest.TestCase):
    def test_complete_review_lines_survive_a_statistically_incompatible_pair(self):
        inputs = _inputs()
        before, after = _before(inputs), cross.fit_template_cross(inputs)
        self.assertTrue(before.best.direct_pair)
        self.assertEqual(after.status, CrossFitStatus.UNRESOLVED)
        self.assertIsNone(after.winner_basis)
        self.assertEqual(after.failure_kind, before.failure_kind)
        self.assertEqual(after.reason, before.reason)
        self.assertEqual(after.fit_groups, before.fit_groups)
        self.assertEqual(after.conditional_fit_groups, before.conditional_fit_groups)
        self.assertEqual(after.support_pair_bindings, before.support_pair_bindings)
        self.assertEqual(after.enclosing_support_fits, before.enclosing_support_fits)
        self.assertEqual(after.retained_proposal_basis,
                         CrossRetainedProposalBasis.CALIBRATED_HEIGHT_FROM_COMPLETE_REVIEW_SUPPORT)
        self.assertEqual(after.receipt.evaluated_fit_count, before.receipt.evaluated_fit_count + 2)
        self.assertEqual(after.receipt.single_side_inference_count,
                         before.receipt.single_side_inference_count + 2)
        for fit, name in ((after.best, 'complete-top'), (after.runner_up, 'complete-bottom')):
            self.assertFalse(fit.direct_pair)
            self.assertEqual(fit.direct_provenance_ids, (ObservationId('observation:' + name),))
            self.assertFalse(fit.direct_bindings[0].role_authorized)
            self.assertEqual(fit.line_projection_basis,
                             CrossLineProjectionBasis.RETAINED_REVIEW_STATISTICAL_FIT)
            self.assertEqual(fit.height_projection_basis,
                             CrossHeightProjectionBasis.RETAINED_REVIEW_CANONICAL_HEIGHT)
            original = next(binding for binding in (*inputs.top_bindings, *inputs.bottom_bindings)
                            if binding.observation_id == fit.direct_provenance_ids[0])
            self.assertEqual(fit.direct_bindings, (original,))

    def test_statistically_compatible_pair_keeps_existing_presentations_and_work(self):
        inputs = _inputs()
        bottom = replace(inputs.bottom_bindings[0],
                         coordinate_interval_px=FiniteInterval.exact(340.0),
                         full_interval_px=FiniteInterval.exact(340.0),
                         fit_interval_px=FiniteInterval.exact(340.0))
        inputs = replace(inputs, bottom_bindings=(bottom, *inputs.bottom_bindings[1:]))
        self.assertEqual(cross.fit_template_cross(inputs), _before(inputs))

    def test_resolved_full_only_pair_is_not_replaced(self):
        inputs = _inputs(spanning=True)
        before = _before(inputs)
        self.assertEqual(before.status, CrossFitStatus.RESOLVED)
        self.assertEqual(cross.fit_template_cross(inputs), before)

    def test_physical_frame_scope_without_review_domains_is_unchanged(self):
        inputs = replace(_inputs(), review_support_domain_groups_px=())
        self.assertEqual(cross.fit_template_cross(inputs), _before(inputs))

    def test_both_physical_permission_views_finish_before_optional_work(self):
        inputs = _inputs(conditional=True)
        before, after = _before(inputs), cross.fit_template_cross(inputs)
        self.assertTrue(before.conditional_fit_groups)
        self.assertEqual(after.fit_groups, before.fit_groups)
        self.assertEqual(after.conditional_fit_groups, before.conditional_fit_groups)
        self.assertEqual(after.conditional_proposal, before.conditional_proposal)
        self.assertEqual(after.conditional_proposal_failure_kind,
                         before.conditional_proposal_failure_kind)
        self.assertEqual(after.receipt.evaluated_fit_count, before.receipt.evaluated_fit_count + 2)

    def test_insufficient_remaining_budget_preserves_complete_original_result(self):
        inputs = _inputs(conditional=True)
        baseline = _before(inputs)
        for remaining in (0, 1):
            with self.subTest(remaining=remaining):
                limited = replace(inputs,
                    maximum_evaluated_fits=baseline.receipt.evaluated_fit_count + remaining)
                self.assertEqual(cross.fit_template_cross(limited), _before(limited))

    def test_exact_remaining_budget_counts_every_new_fit(self):
        inputs = _inputs(conditional=True)
        baseline = _before(inputs)
        limited = replace(inputs,
            maximum_evaluated_fits=baseline.receipt.evaluated_fit_count + 2)
        after = cross.fit_template_cross(limited)
        self.assertEqual(after.status, CrossFitStatus.UNRESOLVED)
        self.assertFalse(after.best.direct_pair)
        self.assertEqual(after.receipt.evaluated_fit_count, limited.maximum_evaluated_fits)
        after.receipt.validate_bounds()

    def test_hard_vetoes_preserve_original_presentations(self):
        inputs = _inputs()
        result = _before(inputs)
        pairs = cross._enumerate_cross_pairs(inputs)
        for failure in (CrossFailureKind.OUTWARD_ROLE_COUNTEREVIDENCE,
                        CrossFailureKind.FIXED_HEIGHT_INCOMPATIBLE):
            with self.subTest(failure=failure):
                rejected = replace(result, failure_kind=failure)
                with patch.object(cross, '_fit_from_group', side_effect=AssertionError('must not fit')):
                    self.assertIs(cross._retain_single_side_review(rejected, inputs, pairs), rejected)

    def test_full_original_pair_record_must_remain_in_ledger(self):
        inputs = _inputs()
        result = _before(inputs)
        pairs = cross._enumerate_cross_pairs(inputs)
        variants = (
            replace(result, fit_groups=()),
            replace(result, fit_groups=tuple(replace(group,
                fit=replace(group.fit, residual_sum_px=group.fit.residual_sum_px + 1.0))
                for group in result.fit_groups)),
        )
        for changed in variants:
            with self.subTest(groups=len(changed.fit_groups)), patch.object(
                    cross, '_fit_from_group', side_effect=AssertionError('must not fit')):
                self.assertIs(cross._retain_single_side_review(changed, inputs, pairs), changed)

    def test_shared_direction_does_not_invent_an_anchor_statistical_direction(self):
        inputs = _inputs()
        directionless = replace(inputs.top_bindings[1], canonical_direction_degrees=None,
                                fit_direction_interval_degrees=None,
                                full_direction_interval_degrees=None,
                                observed_direction_interval_degrees=None)
        inputs = replace(inputs, top_bindings=(inputs.top_bindings[0], directionless))
        self.assertEqual(cross.fit_template_cross(inputs), _before(inputs))


if __name__ == '__main__':
    unittest.main()
