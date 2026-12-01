from __future__ import annotations

from dataclasses import replace
import unittest

from tools.tests.photo_geometry_support import make_side_measurement_set
from x5crop.detection.photo_geometry.line_observations import (
    TransitionRegionMeasurementBasis,
)
from x5crop.detection.photo_geometry.transition_tracking import (
    _track_transition_regions,
    track_side_transition_regions,
)
from x5crop.domain import ObservationId, PositiveInterval
from x5crop.run_local_identity import source_identity_scope


def _track(measurements, **kwargs):
    return _track_transition_regions(
        measurements,
        reference_trace_px=20.0,
        boundary_axis_scale_px_per_mm=PositiveInterval.exact(10.0),
        measurement_basis=TransitionRegionMeasurementBasis.DIRECT_TRACE,
        **kwargs,
    )


def _mixed_measurement(*, extra_short_track: bool = False):
    if extra_short_track:
        coordinates = ((100.0, 150.0),) + ((100.0,),) * 5
    else:
        coordinates = ((100.0,),) * 6
    measurement = make_side_measurement_set(coordinates)
    transitions = tuple(
        replace(
            transition,
            polarity=(
                0
                if transition.trace_ordinal == 5
                else (
                    1
                    if transition.canonical_coordinate_px == 150.0
                    or transition.trace_ordinal % 2 == 0
                    else -1
                )
            ),
        )
        for transition in measurement.transitions
    )
    return replace(measurement, transitions=transitions)


def _fresh_raw_signature(measurement):
    transitions = tuple(
        replace(
            transition,
            transition_id=ObservationId(f"transition:new:{index}"),
        )
        for index, transition in enumerate(measurement.transitions)
    )
    return replace(measurement, transitions=transitions)


def _weak_measurement(measurement):
    transitions = tuple(
        replace(
            transition,
            gradient_z=0.0,
            tone_z=0.0,
            texture_z=0.0,
        )
        for transition in measurement.transitions
    )
    return replace(measurement, transitions=transitions)


def _support_limited_measurement(measurement):
    transitions = tuple(
        replace(transition, polarity=1 if index == 0 else 0)
        for index, transition in enumerate(measurement.transitions)
    )
    return replace(measurement, transitions=transitions)


class SequencePolarityTrackingContractTest(unittest.TestCase):
    def test_default_identity_survives_charge_and_none_polarity(self):
        measurement = _mixed_measurement()
        baseline = track_side_transition_regions(
            (measurement,),
            reference_trace_px=20.0,
            boundary_axis_scale_px_per_mm=PositiveInterval.exact(10.0),
        )
        charged_units: list[int] = []

        def charge(units: int) -> None:
            self.assertIs(type(units), int)
            self.assertGreater(units, 0)
            charged_units.append(units)

        charged = _track(
            (measurement,),
            _direct_polarity=None,
            _charge=charge,
        )

        self.assertEqual(charged, baseline)
        self.assertTrue(charged_units)
        self.assertEqual(measurement, _mixed_measurement())

    def test_polarity_views_use_all_registered_traces_and_isolate_raw_ids(self):
        measurement = _mixed_measurement()
        default = track_side_transition_regions(
            (measurement,),
            reference_trace_px=20.0,
            boundary_axis_scale_px_per_mm=PositiveInterval.exact(10.0),
        )
        self.assertEqual(len(default), 1)
        default_ids = tuple(
            str(transition.transition_id)
            for transition in measurement.transitions
        )
        self.assertEqual(tuple(map(str, default[0].transition_ids)), default_ids)

        views = {}
        for polarity in (1, -1):
            with self.subTest(polarity=polarity):
                view = _track(
                    (measurement,),
                    _direct_polarity=polarity,
                )
                self.assertEqual(len(view), 1)
                region = view[0]
                expected_ids = tuple(
                    str(transition.transition_id)
                    for transition in measurement.transitions
                    if transition.polarity == polarity
                )
                self.assertEqual(tuple(map(str, region.transition_ids)), expected_ids)
                self.assertEqual(region.trace_support_count, len(expected_ids))
                self.assertEqual(
                    region.queried_trace_count,
                    len(measurement.query.trace_positions_px),
                )
                self.assertTrue(
                    region.region_id.startswith("sequence-polarity-region:")
                )
                self.assertNotIn("side-region:", region.region_id)
                self.assertNotEqual(region.region_id, default[0].region_id)
                views[polarity] = region

        self.assertNotEqual(views[1].region_id, views[-1].region_id)
        self.assertEqual(measurement, _mixed_measurement())

    def test_default_mixed_track_still_crosses_polarity(self):
        measurement = _mixed_measurement()
        regions = track_side_transition_regions(
            (measurement,),
            reference_trace_px=20.0,
            boundary_axis_scale_px_per_mm=PositiveInterval.exact(10.0),
        )

        self.assertEqual(len(regions), 1)
        self.assertEqual(regions[0].trace_support_count, 6)
        self.assertEqual(
            {transition.polarity for transition in measurement.transitions},
            {-1, 0, 1},
        )

    def test_failed_filtered_candidate_stays_in_the_private_namespace(self):
        measurement = _mixed_measurement(extra_short_track=True)
        regions = _track((measurement,), _direct_polarity=1)

        self.assertEqual(len(regions), 1)
        self.assertEqual(
            tuple(map(str, regions[0].transition_ids)),
            (
                "transition:0:0",
                "transition:2:0",
                "transition:4:0",
            ),
        )
        self.assertTrue(regions[0].region_id.startswith("sequence-polarity-region:"))
        self.assertNotIn("side-region:", regions[0].region_id)

    def test_polarity_views_do_not_consume_side_region_identity_numbers(self):
        base = _mixed_measurement()
        fresh_raw = _fresh_raw_signature(base)
        weak = _weak_measurement(base)
        support_limited = _support_limited_measurement(base)

        with source_identity_scope():
            expected_base = _track((base,))
            expected_fresh_raw = _track((fresh_raw,))

        with source_identity_scope():
            for polarity in (1, -1):
                with self.subTest(polarity=polarity):
                    polarity_view = _track(
                        (base,), _direct_polarity=polarity
                    )
                    self.assertEqual(len(polarity_view), 1)
                    self.assertTrue(
                        polarity_view[0].region_id.startswith(
                            "sequence-polarity-region:"
                        )
                    )
                    self.assertEqual(
                        _track((weak,), _direct_polarity=polarity),
                        (),
                    )
                    self.assertEqual(
                        _track((support_limited,), _direct_polarity=polarity),
                        (),
                    )
            actual_base = _track((base,))
            actual_fresh_raw = _track((fresh_raw,))

        self.assertEqual(actual_base, expected_base)
        self.assertEqual(actual_fresh_raw, expected_fresh_raw)
        self.assertNotEqual(
            expected_base[0].transition_ids,
            expected_fresh_raw[0].transition_ids,
        )
        self.assertNotEqual(
            expected_base[0].region_id,
            expected_fresh_raw[0].region_id,
        )
        self.assertTrue(
            all(
                region.region_id.startswith("side-region:")
                for region in actual_base + actual_fresh_raw
            )
        )

    def test_polarity_is_strict_and_only_direct_trace_accepts_it(self):
        measurement = _mixed_measurement()
        for invalid in (True, False, 0, 2, -2, 1.0, -1.0, "1"):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                _track((measurement,), _direct_polarity=invalid)

        with self.assertRaises(ValueError):
            _track_transition_regions(
                (measurement,),
                reference_trace_px=20.0,
                boundary_axis_scale_px_per_mm=PositiveInterval.exact(10.0),
                measurement_basis=TransitionRegionMeasurementBasis.CROSS_HEIGHT_AGGREGATE,
                _direct_polarity=1,
            )

    def test_charge_exception_propagates_without_a_result_prefix(self):
        measurement = _mixed_measurement()
        calls: list[int] = []

        class ChargeFailure(RuntimeError):
            pass

        def charge(units: int) -> None:
            calls.append(units)
            if len(calls) == 4:
                raise ChargeFailure("stop tracking")

        with self.assertRaises(ChargeFailure):
            _track((measurement,), _charge=charge)
        self.assertEqual(len(calls), 4)
        self.assertTrue(all(type(units) is int and units > 0 for units in calls))

    def test_no_region_and_rejected_region_work_are_charged(self):
        measurement = make_side_measurement_set(
            ((100.0,), (), (), (), (), ())
        )
        charged_units: list[int] = []

        regions = _track(
            (measurement,),
            _charge=charged_units.append,
        )

        self.assertEqual(regions, ())
        self.assertTrue(charged_units)
        self.assertGreater(sum(charged_units), 0)


if __name__ == "__main__":
    unittest.main()
