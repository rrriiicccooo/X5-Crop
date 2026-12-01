"""A complete AP/enclosing union shares the original total member ceiling."""

from dataclasses import replace
import unittest
from unittest.mock import patch

from tools.tests.test_photo_frame_cross_collection_contract import _build_inputs, _build_collection
from tools.tests.test_photo_frame_registration_stage_contract import _stage
from x5crop.detection.photo_geometry import template_photo_frame_collection as owner


class PhotoFrameTotalMemberBoundContractTest(unittest.TestCase):
    def test_exact_member_ceiling_keeps_the_complete_assessment_set(self):
        inputs=_build_inputs()
        baseline=_build_collection(inputs)
        stage=_stage(inputs,baseline.budget)
        count=sum(len(item.member_fits) for item in baseline.assessments)
        with patch.object(owner,'MAX_CROSS_PAIRS',count):
            actual=owner.assess_photo_frame_cross_stage(stage,phase=inputs.phase,
                original_cross_input=inputs.original_input,coarse_bindings=())
        self.assertTrue(actual.complete)
        self.assertEqual(sum(len(item.member_fits) for item in actual.assessments),count)

    def test_overflow_keeps_all_completed_members_and_never_authorizes_a_prefix(self):
        inputs=_build_inputs()
        baseline=_build_collection(inputs)
        stage=_stage(inputs,baseline.budget)
        count=sum(len(item.member_fits) for item in baseline.assessments)
        with patch.object(owner,'MAX_CROSS_PAIRS',count-1), patch.object(
                owner,'assess_photo_frame_cross',wraps=owner.assess_photo_frame_cross) as solve:
            actual=owner.assess_photo_frame_cross_stage(stage,phase=inputs.phase,
                original_cross_input=inputs.original_input,coarse_bindings=())
            self.assertFalse(actual.complete)
            self.assertEqual(actual.failure_kind,owner.PhotoFrameCrossFailureKind.CROSS_BOUND_EXCEEDED)
            self.assertEqual(len(actual.assessments),len(stage.registrations))
            self.assertEqual(solve.call_count,len(stage.registrations))
            self.assertEqual(sum(len(item.member_fits) for item in actual.assessments),count)
            self.assertEqual(actual.frozen_member_fits,())
            self.assertGreater(actual.work.solver_retained_byte_bound,0)
            self.assertGreater(actual.evaluated_fit_count,actual.budget.initial_evaluated_fit_count)
            with self.assertRaisesRegex(ValueError,'full independent bounded coverage'):
                replace(actual,failure_kind=None)


if __name__=='__main__':
    unittest.main()
