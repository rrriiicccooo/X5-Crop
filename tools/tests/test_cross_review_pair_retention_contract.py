"""Review positions must not lose compatible pairs as physical domains widen."""

from dataclasses import replace
import unittest
from unittest.mock import patch

from tools.tests.cross_fixture_support import aspect_input, binding, template
from x5crop.domain import FiniteInterval
from x5crop.detection.photo_geometry.model import BoundaryRole
from x5crop.detection.photo_geometry import template_cross as cross
from x5crop.detection.photo_geometry.template_cross_model import (
    CrossFitStatus, CrossLineProjectionBasis, CrossRetainedProposalBasis,
)


def _inputs(*, spanning=False, all_wide=False, conditional=False, conditional_index=1, limit=4096):
    tops, bottoms = [], []
    for index, start in enumerate((100.0, 500.0, 900.0)):
        full_only = all_wide or index == 0
        top = binding(BoundaryRole.TOP, f'top-{index}', start, source_spanning=spanning)
        bottom = binding(BoundaryRole.BOTTOM, f'bottom-{index}',
                         start + (250.0 if full_only else 240.0), source_spanning=spanning)
        if full_only:
            top = replace(top, full_interval_px=FiniteInterval(start, start + 10.0))
        if conditional and index == conditional_index:
            top = replace(top, conditional_family_ids=('test-family',))
        tops.append(top)
        bottoms.append(bottom)
    return aspect_input(template=template(), fixed_height_px=240.0,
                        top_bindings=tuple(tops), bottom_bindings=tuple(bottoms),
                        maximum_evaluated_fits=limit)


def _before(inputs):
    with patch.object(cross, '_review_pair_presentations',
                      side_effect=lambda groups, best, runner, basis, height: (best, runner, basis)):
        return cross.fit_template_cross(inputs)


class CrossReviewPairRetentionContractTest(unittest.TestCase):
    def test_full_only_pair_cannot_displace_two_statistically_compatible_review_pairs(self):
        inputs = _inputs()
        before = _before(inputs)
        after = cross.fit_template_cross(inputs)
        self.assertEqual(str(before.best.direct_bindings[0].observation_id), 'observation:top-0')
        self.assertEqual([str(fit.direct_bindings[0].observation_id)
                          for fit in (after.best, after.runner_up)],
                         ['observation:top-1', 'observation:top-2'])
        self.assertEqual(after.status, CrossFitStatus.UNRESOLVED)
        self.assertIsNone(after.winner_basis)
        self.assertEqual(after.failure_kind, before.failure_kind)
        self.assertEqual(after.fit_groups, before.fit_groups)
        self.assertEqual(after.receipt, before.receipt)
        self.assertEqual(after.enclosing_support_fits, before.enclosing_support_fits)
        self.assertEqual(after.retained_proposal_basis,
                         CrossRetainedProposalBasis.STATISTICAL_HEIGHT_PRIORITY_REGISTERED_ROLE_PAIR)
        for fit in (after.best, after.runner_up):
            self.assertEqual(fit.line_projection_basis, CrossLineProjectionBasis.RETAINED_REVIEW_STATISTICAL_FIT)
            original = next(group.fit for group in before.fit_groups
                            if group.fit.bound_observation_ids == fit.bound_observation_ids)
            self.assertEqual(fit.direct_bindings, original.direct_bindings)
            self.assertEqual(fit.top_full_interval_px, original.top_full_interval_px)
            self.assertEqual(fit.bottom_full_interval_px, original.bottom_full_interval_px)

    def test_supported_competitors_keep_full_projection_and_remain_unresolved(self):
        inputs = _inputs(spanning=True)
        before, after = _before(inputs), cross.fit_template_cross(inputs)
        self.assertEqual(after.status, CrossFitStatus.UNRESOLVED)
        self.assertIsNone(after.winner_basis)
        self.assertIsNone(after.retained_proposal_basis)
        self.assertEqual(after.fit_groups, before.fit_groups)
        self.assertEqual(after.receipt, before.receipt)
        self.assertEqual(str(after.best.direct_bindings[0].observation_id), 'observation:top-1')
        self.assertEqual(after.best.line_projection_basis, CrossLineProjectionBasis.COMPLETE_PHYSICAL_DIRECTION)

    def test_unique_full_only_physical_winner_does_not_enter_review_selection(self):
        inputs = _inputs(spanning=True)
        inputs = replace(inputs, top_bindings=inputs.top_bindings[:1],
                         bottom_bindings=inputs.bottom_bindings[:1])
        with patch.object(cross, '_review_pair_presentations', side_effect=AssertionError('resolved')):
            result = cross.fit_template_cross(inputs)
        self.assertEqual(result.status, CrossFitStatus.RESOLVED)
        self.assertIsNotNone(result.winner_basis)
        self.assertIsNone(result.retained_proposal_basis)

    def test_absent_statistical_match_retains_original_full_hypotheses(self):
        inputs = _inputs(all_wide=True)
        self.assertEqual(cross.fit_template_cross(inputs), _before(inputs))

    def test_selection_does_not_spend_or_erase_shared_fit_budget(self):
        inputs = _inputs(conditional=True)
        before, after = _before(inputs), cross.fit_template_cross(inputs)
        self.assertEqual(after.receipt, before.receipt)
        self.assertEqual(after.fit_groups, before.fit_groups)
        self.assertEqual(after.conditional_fit_groups, before.conditional_fit_groups)
        self.assertIsNotNone(after.conditional_proposal)
        for limit in (1, before.receipt.evaluated_fit_count - 1,
                      before.receipt.evaluated_fit_count):
            with self.subTest(limit=limit):
                limited = replace(inputs, maximum_evaluated_fits=limit)
                old, new = _before(limited), cross.fit_template_cross(limited)
                self.assertEqual(new.status, old.status)
                self.assertEqual(new.receipt, old.receipt)
                self.assertEqual(new.fit_groups, old.fit_groups)
                self.assertEqual(new.conditional_fit_groups, old.conditional_fit_groups)

    def test_two_compatible_canonical_pairs_cannot_erase_existing_conditional_proposal(self):
        inputs = _inputs(conditional=True, conditional_index=0)
        before, after = _before(inputs), cross.fit_template_cross(inputs)
        self.assertIsNotNone(before.conditional_proposal)
        self.assertIsNotNone(after.conditional_proposal)
        self.assertEqual(after.conditional_proposal.bound_observation_ids,
                         before.conditional_proposal.bound_observation_ids)
        self.assertEqual(after.conditional_fit_groups, before.conditional_fit_groups)
        self.assertEqual(after.receipt, before.receipt)


if __name__ == '__main__':
    unittest.main()
