"""Source sizing shares existing positions and never discards native proposals."""

from dataclasses import replace
import unittest
from unittest.mock import patch

from tools.tests.test_source_native_size_gold_labels_contract import _source_review
from x5crop.detection.photo_geometry.source_native_size_review import (
    SourceNativeSizeFailure, evaluate_source_native_size_review,
)
from x5crop.detection.photo_geometry.template_phase_review import MAX_INDEPENDENT_PHASE_REVIEWS
from x5crop.detection.photo_geometry.template_retained_proposal_capacity import (
    MAX_CANONICAL_RETAINED_PROPOSALS, MAX_RETAINED_SOURCE_PROPOSALS,
    retained_source_proposal_count, source_size_retention_visit_bound,
)


class SourceSizeRetentionCapacityContractTest(unittest.TestCase):
    def test_existing_full_native_pool_still_has_its_original_last_position(self):
        self.assertEqual(MAX_RETAINED_SOURCE_PROPOSALS,
                         MAX_CANONICAL_RETAINED_PROPOSALS+MAX_INDEPENDENT_PHASE_REVIEWS+1)
        ids=tuple(f'canonical:{i}' for i in range(MAX_CANONICAL_RETAINED_PROPOSALS))
        prior=retained_source_proposal_count(ids,independent_review_count=MAX_INDEPENDENT_PHASE_REVIEWS,
                                            has_common_output=False)
        original=_source_review().work.plan
        self.assertTrue(replace(original,prior_retained_proposal_count=prior,
                                retention_visit_bound=source_size_retention_visit_bound(prior)).admitted)
        self.assertEqual(prior+1,MAX_RETAINED_SOURCE_PROPOSALS)

    def test_full_pool_plus_common_refuses_measurement_but_keeps_scan_charge(self):
        ids=tuple(f'canonical:{i}' for i in range(MAX_CANONICAL_RETAINED_PROPOSALS))
        prior=retained_source_proposal_count(ids,independent_review_count=MAX_INDEPENDENT_PHASE_REVIEWS,
                                            has_common_output=True)
        review=_source_review()
        plan=replace(review.work.plan,prior_retained_proposal_count=prior,
                     retention_visit_bound=source_size_retention_visit_bound(prior))
        with patch('x5crop.detection.photo_geometry.source_native_size_review.native_source_output_size_assessment') as measure:
            refused=evaluate_source_native_size_review(review.parent_placement,None,(),plan)
        measure.assert_not_called()
        self.assertEqual(refused.failure_kind,SourceNativeSizeFailure.BOUND_EXCEEDED)
        self.assertFalse(refused.work.measurement_started)
        self.assertEqual(refused.work.charged_value_visit_bound,plan.retention_visit_bound)
        self.assertFalse(plan.retention_available)

    def test_vacant_position_can_keep_both_recipes_without_reducing_phase_quota(self):
        prior=retained_source_proposal_count(('primary','runner'),
            independent_review_count=MAX_INDEPENDENT_PHASE_REVIEWS,has_common_output=True)
        self.assertLess(prior,MAX_RETAINED_SOURCE_PROPOSALS)
        self.assertEqual(prior+1,34)

    def test_duplicate_unknown_and_over_cap_identity_ledgers_are_rejected(self):
        for ids,count,common in ((('p','p'),0,False),(('',),0,False),
                                 (('p',),MAX_INDEPENDENT_PHASE_REVIEWS+1,False),
                                 (('p',),True,False),(('p',),0,1)):
            with self.subTest(ids=ids,count=count,common=common),self.assertRaises(ValueError):
                retained_source_proposal_count(ids,independent_review_count=count,has_common_output=common)


if __name__=='__main__':
    unittest.main()
