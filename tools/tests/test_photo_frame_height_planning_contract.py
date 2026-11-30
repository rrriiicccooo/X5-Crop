"""Native H work is admitted before body construction and survives failure."""

from dataclasses import replace
import unittest
from unittest.mock import patch

from tools.regression.report_validation import _read_common_proof
from tools.tests.test_photo_frame_output_replay_contract import _fixture, _produce, _validate, _changed
from tools.tests.output_fixture_support import _lane, _placement, translated_h
from x5crop.detection.gate_checks import GateGap
from x5crop.detection.photo_geometry import template_photo_frame_output as output_owner
from x5crop.detection.photo_geometry.template_common_output import CommonHOutput, materialize_common_h_output
from x5crop.detection.photo_geometry.template_photo_frame_height import native_photo_frame_height_measurement_bounds
from x5crop.detection.photo_geometry.template_photo_frame_output import (
    PhotoFrameOutputAttempt, build_photo_frame_common_output,
)
from x5crop.report.read_models import typed_read_model


HEIGHT_FIELDS = ('native_height_measurement_visit_bound','native_height_measurement_retained_byte_bound')


def _build(case,batch,*,source=None,source_count=3):
    prepared = case.prepared
    return build_photo_frame_common_output(batch,phase=prepared.phase_competition,
        source_geometry=case.source if source is None else source,lane=prepared.lane,layout='horizontal',
        width_authority_px=prepared.width_authority_px,height_authority_px=prepared.height_authority_px,
        outer_placement=case.outer,source_output_count=source_count)


class PhotoFrameHeightPlanningContractTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.case = _fixture()
        cls.batch,cls.attempt = _produce(cls.case)

    def test_owner_forecast_is_charged_once_and_survives_typed_replay(self):
        batch,attempt = self.batch,self.attempt
        bounds = native_photo_frame_height_measurement_bounds(batch.frame_scopes,batch.frozen_member_fits)
        self.assertEqual(tuple(getattr(attempt.plan,name) for name in HEIGHT_FIELDS),bounds)
        self.assertEqual(tuple(getattr(attempt.common_output.work,name) for name in HEIGHT_FIELDS),bounds)
        base = replace(attempt.plan,**dict.fromkeys(HEIGHT_FIELDS,0))
        self.assertEqual(attempt.plan.retained_byte_bound,base.retained_byte_bound+bounds[1])
        self.assertEqual(attempt.plan.peak_temporary_byte_bound,base.peak_temporary_byte_bound+bounds[1])
        self.assertTrue(attempt.height_measurement_started)
        decoded = _read_common_proof(typed_read_model(attempt.common_output),CommonHOutput)
        self.assertEqual(decoded,attempt.common_output)
        _validate(self.case,batch,attempt)

    def test_h_storage_rejects_memory_before_the_body_can_start(self):
        bounds = tuple(getattr(self.attempt.plan,name) for name in HEIGHT_FIELDS)
        cap = self.attempt.plan.peak_temporary_byte_bound-bounds[1]
        case = _fixture(maximum_bytes=cap)
        with patch.object(output_owner,'native_photo_frame_height_calibration',
                          side_effect=AssertionError('unadmitted native H body started')) as body:
            batch,attempt = _produce(case)
            body.assert_not_called()
        self.assertTrue(batch.complete)
        self.assertFalse(attempt.plan.admitted)
        self.assertFalse(attempt.height_measurement_started)
        self.assertIsNone(attempt.common_output)
        self.assertEqual(tuple(getattr(attempt.plan,name) for name in HEIGHT_FIELDS),bounds)
        self.assertGreater(attempt.plan.peak_temporary_byte_bound,cap)
        _validate(case,batch,attempt)

    def test_failed_body_keeps_its_started_and_planned_resources(self):
        with patch.object(output_owner,'native_photo_frame_height_calibration',
                          side_effect=ValueError('native H physical proof unavailable')) as body:
            attempt = _build(self.case,self.batch)
            body.assert_called_once()
        self.assertTrue(attempt.plan.admitted)
        self.assertTrue(attempt.height_measurement_started)
        self.assertIsNone(attempt.common_output)
        self.assertEqual(attempt.failure.gap,GateGap.CROSS_AUTHORITY_UNAVAILABLE)
        self.assertEqual(tuple(getattr(attempt.plan,name) for name in HEIGHT_FIELDS),
                         tuple(getattr(self.attempt.plan,name) for name in HEIGHT_FIELDS))
        with self.assertRaises(ValueError):
            replace(attempt,height_measurement_started=False)

    def test_none_body_keeps_actual_upper_bounds_without_claiming_a_pair(self):
        # Fault injection exercises the API's legitimate no-donor return
        # independently from the fixture's successful physical H evidence.
        with patch.object(output_owner,'native_photo_frame_height_calibration',return_value=None) as body:
            attempt = _build(self.case,self.batch)
            body.assert_called_once()
        self.assertTrue(attempt.height_measurement_started)
        common = attempt.common_output
        self.assertIsNotNone(common)
        self.assertIsNone(common.native_photo_height_calibration)
        self.assertEqual(common.work.native_height_pair_evaluation_count,0)
        self.assertEqual(tuple(getattr(common.work,name) for name in HEIGHT_FIELDS),
                         tuple(getattr(attempt.plan,name) for name in HEIGHT_FIELDS))
        zero_plan = replace(attempt.plan,**dict.fromkeys(HEIGHT_FIELDS,0))
        zero_work = replace(common.work,**dict.fromkeys(HEIGHT_FIELDS,0),
            retained_byte_bound=zero_plan.retained_byte_bound,peak_temporary_byte_bound=zero_plan.peak_temporary_byte_bound)
        # A body alone lacks whole-source count. The complete Attempt has
        # that context and rejects an alleged unmeasured full-source tree.
        zero_common = replace(common,work=zero_work)
        with self.assertRaises(ValueError):
            PhotoFrameOutputAttempt(zero_plan,False,zero_common,attempt.authority,attempt.failure,
                attempt.composition_attempt_count,attempt.partial_role_evaluation_count)

    def test_observed_h_and_partial_lane_skip_body_forecast_and_all_new_fees(self):
        observed = self.attempt.common_output.native_photo_height_calibration.source_geometry
        for source,count in ((observed,3),(self.case.source,4)):
            with (
                self.subTest(source_count=count),
                patch.object(output_owner,'native_photo_frame_height_calibration',
                    side_effect=AssertionError('native H restarted outside its original whole-source domain')) as body,
                patch.object(output_owner,'native_photo_frame_height_measurement_bounds',
                    side_effect=AssertionError('unrequested native H forecast was charged')) as forecast,
            ):
                attempt = _build(self.case,self.batch,source=source,source_count=count)
                body.assert_not_called()
                forecast.assert_not_called()
            self.assertFalse(attempt.height_measurement_started)
            self.assertEqual(tuple(getattr(attempt.plan,name) for name in HEIGHT_FIELDS),(0,0))
            self.assertEqual(tuple(getattr(attempt.common_output.work,name) for name in HEIGHT_FIELDS),(0,0))

    def test_cleared_visit_or_storage_cannot_hide_in_a_complete_attempt(self):
        common = self.attempt.common_output
        for name in HEIGHT_FIELDS:
            raw = typed_read_model(common)
            raw['work'][name] = 0
            with self.subTest(field=name),self.assertRaises(ValueError):
                _read_common_proof(raw,CommonHOutput)
        zero_plan = replace(self.attempt.plan,**dict.fromkeys(HEIGHT_FIELDS,0))
        zero_work = replace(common.work,**dict.fromkeys(HEIGHT_FIELDS,0),
            retained_byte_bound=zero_plan.retained_byte_bound,peak_temporary_byte_bound=zero_plan.peak_temporary_byte_bound)
        with self.assertRaises(ValueError):
            replace(common,work=zero_work)
        forged = _changed(self.attempt,plan=zero_plan,height_measurement_started=False,
            common_output=_changed(common,work=zero_work))
        with self.assertRaises(ValueError):
            _validate(self.case,self.batch,forged)
        for model in (self.attempt.plan,common.work):
            for name in HEIGHT_FIELDS:
                with self.subTest(model=type(model).__name__,field=name),self.assertRaises(ValueError):
                    replace(model,**{name:False})

    def test_global_common_output_keeps_zero_native_h_measurement_work(self):
        first = _placement()
        common = materialize_common_h_output((first,translated_h(first,5.0)),((0,1),()),
                                             lane=_lane(),layout='horizontal')
        self.assertIsNone(common.photo_frame_cross)
        self.assertEqual(tuple(getattr(common.work,name) for name in HEIGHT_FIELDS),(0,0))
        forged = replace(common.work,native_height_measurement_visit_bound=1,
            native_height_measurement_retained_byte_bound=100,retained_byte_bound=100,peak_temporary_byte_bound=100)
        with self.assertRaises(ValueError):
            replace(common,work=forged)


if __name__ == '__main__':
    unittest.main()
