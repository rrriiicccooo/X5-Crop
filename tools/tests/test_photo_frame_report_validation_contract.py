"""Report-boundary contracts for the native photo-Frame output owners.

The fixture is the real typed tracker/fitter/LP pipeline from the replay
contract. These tests stop at the report reader/source owner boundary: they do
not use TIFFs, gold data, or a second implementation of the Frame solver.
"""

from __future__ import annotations

from dataclasses import fields, replace
import unittest

from tools.regression.photo_frame_report_validation import (
    photo_frame_output_source,
    read_photo_frame_output_records,
)
from tools.regression.report_validation import _read_common_proof
from tools.tests.test_photo_frame_output_replay_contract import _fixture, _produce
from x5crop.domain import FiniteInterval, ObservationId
from x5crop.detection.photo_geometry.source_geometry import SourceScanGeometry
from x5crop.detection.photo_geometry.template_photo_frame_output import (
    PhotoFrameOutputAttempt,
)
from x5crop.report.read_models import typed_read_model


def _attempt_work(attempt: PhotoFrameOutputAttempt | None) -> dict | None:
    if attempt is None:
        return None
    omitted = {"common_output", "authority"}
    return {
        field.name: typed_read_model(getattr(attempt, field.name))
        for field in fields(PhotoFrameOutputAttempt)
        if field.name not in omitted
    }


def _report_lane(batch, attempt: PhotoFrameOutputAttempt | None) -> dict:
    common = None if attempt is None else attempt.common_output
    authority = None if attempt is None else attempt.authority
    return {
        "common_h_output": None if common is None else typed_read_model(common),
        "common_h_authority": (
            None if authority is None else typed_read_model(authority)
        ),
        # A complete common proof is the owner of its batch. Failed output
        # attempts retain the collection as the independent raw owner.
        "photo_frame_cross_attempt": (
            None if common is not None else typed_read_model(batch)
        ),
        "photo_frame_output_work": _attempt_work(attempt),
        "photo_frame_registration_stage": None,
    }


def _read(lane: dict, *, source_count: int):
    return read_photo_frame_output_records(
        lane,
        source_output_count=source_count,
        read_proof=_read_common_proof,
    )


def _foreign_height_source(source) -> SourceScanGeometry:
    """Make a distinct source fact with a changed observed native H interval."""
    height = source.height_state.intersect_observed_extent(
        FiniteInterval(60.5, 61.5),
        observation_ids=(ObservationId("report:foreign-height"),),
    )
    return SourceScanGeometry.from_axis_states(
        source.frame_spec, source.width_state, height,
        scale_authority=source.scale_authority,
    )


class PhotoFrameReportValidationContractTest(unittest.TestCase):
    def test_complete_native_h_roundtrip_owns_common_proof_and_source(self):
        case = _fixture()
        batch, attempt = _produce(case)
        self.assertTrue(batch.complete)
        self.assertIsNotNone(attempt)
        self.assertIsNotNone(attempt.common_output)
        self.assertIsNotNone(attempt.authority)

        lane = _report_lane(batch, attempt)
        expected_work = {
            field.name
            for field in fields(PhotoFrameOutputAttempt)
            if field.name not in {"common_output", "authority"}
        }
        self.assertEqual(set(lane["photo_frame_output_work"]), expected_work)
        self.assertIsNotNone(lane["common_h_output"])
        self.assertIsNotNone(lane["common_h_authority"])
        self.assertIsNone(lane["photo_frame_cross_attempt"])

        decoded_batch, decoded_attempt = _read(lane, source_count=3)
        self.assertEqual(decoded_batch, batch)
        self.assertEqual(decoded_attempt, attempt)
        self.assertEqual(
            photo_frame_output_source(
                decoded_attempt.common_output,
                case.source,
                source_output_count=3,
            ),
            decoded_attempt.common_output.native_photo_height_calibration.source_geometry,
        )

    def test_incomplete_batch_roundtrips_without_an_output_attempt(self):
        case = _fixture(pair_limit=2)
        batch, attempt = _produce(case)
        self.assertFalse(batch.complete)
        self.assertIsNone(attempt)

        decoded_batch, decoded_attempt = _read(
            _report_lane(batch, attempt), source_count=3
        )
        self.assertEqual(decoded_batch, batch)
        self.assertIsNone(decoded_attempt)
        self.assertIs(
            photo_frame_output_source(None, case.source, source_output_count=3),
            case.source,
        )

    def test_memory_refusal_retains_work_but_has_no_common_output(self):
        complete_case = _fixture()
        _, complete_attempt = _produce(complete_case)
        case = _fixture(
            maximum_bytes=complete_attempt.plan.peak_temporary_byte_bound - 1
        )
        batch, attempt = _produce(case)
        self.assertTrue(batch.complete)
        self.assertIsNotNone(attempt)
        self.assertFalse(attempt.plan.admitted)
        self.assertFalse(attempt.height_measurement_started)
        self.assertIsNone(attempt.common_output)
        self.assertIsNotNone(attempt.failure)

        decoded_batch, decoded_attempt = _read(
            _report_lane(batch, attempt), source_count=3
        )
        self.assertEqual(decoded_batch, batch)
        self.assertEqual(decoded_attempt, attempt)
        self.assertIsNone(decoded_attempt.common_output)
        self.assertIs(
            photo_frame_output_source(None, case.source, source_output_count=3),
            case.source,
        )

    def test_missing_work_or_common_owner_is_rejected(self):
        case = _fixture()
        batch, attempt = _produce(case)
        lane = _report_lane(batch, attempt)

        missing_work = dict(lane)
        missing_work["photo_frame_output_work"] = None
        with self.assertRaises(ValueError):
            _read(missing_work, source_count=3)

        missing_common = dict(lane)
        missing_common["common_h_output"] = None
        with self.assertRaises(ValueError):
            _read(missing_common, source_count=3)

        missing_authority = dict(lane)
        missing_authority["common_h_authority"] = None
        with self.assertRaises(ValueError):
            _read(missing_authority, source_count=3)

    def test_competing_common_and_collection_owners_are_rejected(self):
        case = _fixture()
        batch, attempt = _produce(case)
        lane = _report_lane(batch, attempt)
        competing = dict(lane)
        competing["photo_frame_cross_attempt"] = typed_read_model(batch)
        with self.assertRaises(ValueError):
            _read(competing, source_count=3)

    def test_reader_and_source_reject_changed_whole_source_count(self):
        case = _fixture()
        batch, attempt = _produce(case)
        with self.assertRaises(ValueError):
            _read(_report_lane(batch, attempt), source_count=4)
        with self.assertRaises(ValueError):
            photo_frame_output_source(
                attempt.common_output,
                case.source,
                source_output_count=4,
            )

    def test_native_h_rejects_a_foreign_initial_source_fact(self):
        case = _fixture()
        batch, attempt = _produce(case)
        foreign = _foreign_height_source(case.source)
        self.assertNotEqual(foreign, case.source)
        with self.assertRaises(ValueError):
            photo_frame_output_source(
                attempt.common_output,
                foreign,
                source_output_count=3,
            )

    def test_changed_h_without_calibration_cannot_resize_the_source(self):
        case = _fixture()
        batch, attempt = _produce(case, source_count=6)
        common = attempt.common_output
        self.assertIsNone(common.native_photo_height_calibration)
        foreign = _foreign_height_source(case.source)
        changed_common = replace(
            common,
            placements=tuple(
                replace(placement, source_scan_geometry=foreign)
                for placement in common.placements
            ),
        )
        with self.assertRaises(ValueError):
            photo_frame_output_source(
                changed_common,
                case.source,
                source_output_count=6,
            )


if __name__ == "__main__":
    unittest.main()
