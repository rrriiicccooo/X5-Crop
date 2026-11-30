"""Complete partial-role projection is reserved before output bodies start."""

from dataclasses import replace
import unittest
from unittest.mock import patch

from tools.regression.report_validation import _read_common_proof
from tools.tests.output_fixture_support import _lane, _placement, translated_h
from tools.tests.test_photo_frame_output_replay_contract import _changed, _fixture, _produce, _validate
from x5crop.detection.gate_checks import GateGap
from x5crop.detection.photo_geometry import template_photo_frame_output as output_owner
from x5crop.detection.photo_geometry.template_common_output import CommonHOutput, materialize_common_h_output
from x5crop.detection.photo_geometry.template_photo_frame_height import native_photo_frame_partial_projection_bounds
from x5crop.detection.photo_geometry.template_photo_frame_output import build_photo_frame_common_output
from x5crop.report.read_models import typed_read_model


PARTIAL_FIELDS = ('native_partial_projection_visit_bound','native_partial_projection_retained_byte_bound')
HEIGHT_FIELDS = ('native_height_measurement_visit_bound','native_height_measurement_retained_byte_bound')


def _build(case,batch,*,source=None,source_count=3):
    prepared = case.prepared
    return build_photo_frame_common_output(batch,phase=prepared.phase_competition,
        source_geometry=case.source if source is None else source,lane=prepared.lane,layout='horizontal',
        width_authority_px=prepared.width_authority_px,height_authority_px=prepared.height_authority_px,
        outer_placement=case.outer,source_output_count=source_count)


class PhotoFramePartialProjectionPlanningContractTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.case = _fixture(partial=True)
        cls.batch,cls.attempt = _produce(cls.case)
        if not cls.batch.complete or cls.attempt.common_output is None:
            raise AssertionError((cls.batch.failure_kind,cls.attempt.failure))
        cls.bounds = native_photo_frame_partial_projection_bounds(cls.batch.frame_scopes,cls.batch.frozen_member_fits)
        if not all(cls.bounds):
            raise AssertionError('real partial-role fixture has no planned physical projection')

    def test_complete_owner_forecast_is_retained_once_and_replays(self):
        batch,attempt = self.batch,self.attempt
        common = attempt.common_output
        self.assertEqual(tuple(getattr(attempt.plan,name) for name in PARTIAL_FIELDS),self.bounds)
        self.assertEqual(tuple(getattr(common.work,name) for name in PARTIAL_FIELDS),self.bounds)
        zero = replace(attempt.plan,**dict.fromkeys(PARTIAL_FIELDS,0))
        self.assertEqual(attempt.plan.retained_byte_bound,zero.retained_byte_bound+self.bounds[1])
        self.assertEqual(attempt.plan.peak_temporary_byte_bound,zero.peak_temporary_byte_bound+self.bounds[1])
        self.assertEqual(attempt.plan.member_storage_bound,zero.member_storage_bound)
        self.assertGreater(attempt.partial_role_evaluation_count,0)
        self.assertNotEqual(attempt.partial_role_evaluation_count,self.bounds[0])
        self.assertEqual(_read_common_proof(typed_read_model(common),CommonHOutput),common)
        _validate(self.case,batch,attempt)

    def test_partial_storage_memory_rejection_precedes_both_bodies(self):
        cap = self.attempt.plan.peak_temporary_byte_bound-self.bounds[1]
        case = _fixture(partial=True,maximum_bytes=cap)
        with (
            patch.object(output_owner,'native_photo_frame_height_calibration',
                side_effect=AssertionError('unadmitted H body started')) as height_body,
            patch.object(output_owner,'frame_partial_role_aperture_authority',
                side_effect=AssertionError('unadmitted partial body started')) as partial_body,
        ):
            batch,attempt = _produce(case)
            height_body.assert_not_called()
            partial_body.assert_not_called()
        self.assertTrue(batch.complete)
        self.assertFalse(attempt.plan.admitted)
        self.assertFalse(attempt.height_measurement_started)
        self.assertIsNone(attempt.common_output)
        self.assertEqual(attempt.failure.gap,GateGap.PRODUCER_BOUND_EXCEEDED)
        self.assertEqual(tuple(getattr(attempt.plan,name) for name in PARTIAL_FIELDS),self.bounds)
        self.assertGreater(attempt.plan.peak_temporary_byte_bound,cap)
        _validate(case,batch,attempt)

    def test_h_failure_preserves_the_whole_partial_plan(self):
        with (
            patch.object(output_owner,'native_photo_frame_height_calibration',
                side_effect=ValueError('H measurement unavailable')) as height_body,
            patch.object(output_owner,'frame_partial_role_aperture_authority',
                side_effect=AssertionError('partial body started after H failure')) as partial_body,
        ):
            attempt = _build(self.case,self.batch)
            height_body.assert_called_once()
            partial_body.assert_not_called()
        self.assertTrue(attempt.plan.admitted)
        self.assertTrue(attempt.height_measurement_started)
        self.assertIsNone(attempt.common_output)
        self.assertEqual(attempt.failure.gap,GateGap.CROSS_AUTHORITY_UNAVAILABLE)
        self.assertEqual(tuple(getattr(attempt.plan,name) for name in PARTIAL_FIELDS),self.bounds)
        without_partial = replace(attempt.plan,**dict.fromkeys(PARTIAL_FIELDS,0))
        self.assertEqual(attempt.plan.retained_byte_bound,without_partial.retained_byte_bound+self.bounds[1])

    def test_partial_forecast_still_runs_with_observed_h_or_multiple_source_lanes(self):
        observed = self.attempt.common_output.native_photo_height_calibration.source_geometry
        for source,count in ((observed,3),(self.case.source,4)):
            with (
                self.subTest(source_count=count),
                patch.object(output_owner,'native_photo_frame_height_calibration',
                    side_effect=AssertionError('H measurement restarted outside its domain')) as height_body,
                patch.object(output_owner,'native_photo_frame_height_measurement_bounds',
                    side_effect=AssertionError('unrequested H measurement was planned')) as height_forecast,
            ):
                attempt = _build(self.case,self.batch,source=source,source_count=count)
                height_body.assert_not_called()
                height_forecast.assert_not_called()
            self.assertFalse(attempt.height_measurement_started)
            self.assertEqual(tuple(getattr(attempt.plan,name) for name in HEIGHT_FIELDS),(0,0))
            self.assertEqual(tuple(getattr(attempt.plan,name) for name in PARTIAL_FIELDS),self.bounds)
            self.assertEqual(tuple(getattr(attempt.common_output.work,name) for name in PARTIAL_FIELDS),self.bounds)
            _validate(self.case,self.batch,attempt,source_count=count,source=source)

    def test_visit_storage_and_coupled_fee_deletion_are_rejected(self):
        common = self.attempt.common_output
        for name in PARTIAL_FIELDS:
            raw = typed_read_model(common)
            raw['work'][name] = 0
            with self.subTest(field=name),self.assertRaises(ValueError):
                _read_common_proof(raw,CommonHOutput)
        zero_plan = replace(self.attempt.plan,**dict.fromkeys(PARTIAL_FIELDS,0))
        zero_work = replace(common.work,**dict.fromkeys(PARTIAL_FIELDS,0),
            retained_byte_bound=zero_plan.retained_byte_bound,peak_temporary_byte_bound=zero_plan.peak_temporary_byte_bound)
        with self.assertRaises(ValueError):
            replace(common,work=zero_work)
        forged = _changed(self.attempt,plan=zero_plan,common_output=_changed(common,work=zero_work))
        with self.assertRaises(ValueError):
            _validate(self.case,self.batch,forged)
        changed_plan = replace(self.attempt.plan,native_partial_projection_visit_bound=self.bounds[0]+1)
        with self.assertRaises(ValueError):
            replace(self.attempt,plan=changed_plan)
        with self.assertRaises(ValueError):
            _validate(self.case,self.batch,self.attempt,source_count=4)

    def test_scalar_types_and_actual_body_count_cannot_replace_visit_work(self):
        common = self.attempt.common_output
        for model in (self.attempt.plan,common.work):
            for name in PARTIAL_FIELDS:
                for value in (False,-1):
                    with self.subTest(model=type(model).__name__,field=name,value=value),self.assertRaises(ValueError):
                        replace(model,**{name:value})
        changed_work = replace(common.work,native_partial_projection_visit_bound=self.attempt.partial_role_evaluation_count)
        with self.assertRaises(ValueError):
            replace(common,work=changed_work)

    def test_complete_alternative_member_set_is_included_in_the_forecast(self):
        case = _fixture(partial=True,alternate_top=2.0)
        batch,attempt = _produce(case)
        self.assertTrue(batch.complete)
        self.assertGreater(len(batch.frozen_member_fits[0]),len(self.batch.frozen_member_fits[0]))
        bounds = native_photo_frame_partial_projection_bounds(batch.frame_scopes,batch.frozen_member_fits)
        self.assertGreater(bounds[0],self.bounds[0])
        self.assertGreater(bounds[1],self.bounds[1])
        self.assertEqual(tuple(getattr(attempt.plan,name) for name in PARTIAL_FIELDS),bounds)
        self.assertEqual(tuple(getattr(attempt.common_output.work,name) for name in PARTIAL_FIELDS),bounds)
        _validate(case,batch,attempt)

    def test_no_partial_and_global_common_keep_zero_projection_fees(self):
        batch,attempt = _produce(_fixture())
        self.assertEqual(native_photo_frame_partial_projection_bounds(batch.frame_scopes,batch.frozen_member_fits),(0,0))
        self.assertEqual(tuple(getattr(attempt.plan,name) for name in PARTIAL_FIELDS),(0,0))
        self.assertEqual(tuple(getattr(attempt.common_output.work,name) for name in PARTIAL_FIELDS),(0,0))
        first = _placement()
        common = materialize_common_h_output((first,translated_h(first,5.0)),((0,1),()),lane=_lane(),layout='horizontal')
        self.assertEqual(tuple(getattr(common.work,name) for name in PARTIAL_FIELDS),(0,0))
        forged = replace(common.work,native_partial_projection_visit_bound=1,
            native_partial_projection_retained_byte_bound=100,retained_byte_bound=100,peak_temporary_byte_bound=100)
        with self.assertRaises(ValueError):
            replace(common,work=forged)


if __name__ == '__main__':
    unittest.main()
