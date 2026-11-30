"""Complete connected-signal enclosures retain every physical uncertainty."""

from dataclasses import replace
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np

from tools.tests.test_sequence_connections_contract import _case
from x5crop.detection.photo_geometry import sequence_connections as sequence
from x5crop.detection.photo_geometry.model import QueryPurpose
from x5crop.detection.photo_geometry import registered_transition_measurement as transition
from x5crop.detection.photo_geometry.model import PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC
from x5crop.detection.photo_geometry.line_observations import PhysicalLineRegion
from x5crop.detection.photo_geometry.sequence_connection_model import (
    SequenceConnectionBasis,
    SequenceConnectionConstraint,
    SequenceConnectionMode,
    SequenceConnectionBudget,
)
from x5crop.detection.photo_geometry.sequence_signal_enclosure import _row_enclosure
from x5crop.domain import FiniteInterval, ObservationId


def _enclosure_budget(case, *, available_bytes=500_000, maximum_value_visits=10_000_000):
    field, parent, measurements = case
    persistent = sequence.sequence_connection_persistent_input_bound(measurements, 1, 180)
    relevant = tuple(
        measurement
        for measurement in measurements
        if measurement.query.purpose
        in {QueryPurpose.SEQUENCE_BASELINE, QueryPurpose.SEQUENCE_ANCHOR_WINDOW}
    )
    planning_memory = sequence._counts((parent,), relevant)[1]
    return {
        "maximum_value_visits": maximum_value_visits,
        "maximum_temporary_bytes": persistent + planning_memory + available_bytes,
        "persistent_input_bytes": persistent,
    }


def _prepare_enclosure(case, **changes):
    field, parent, measurements = case
    budget = _enclosure_budget(case)
    budget.update(changes)
    return sequence.prepare_sequence_connections(field, (parent,), measurements, **budget)


def _validate(case, evidence):
    field, _, _ = case
    return sequence.validate_sequence_connection_evidence(
        evidence,
        source_id=field.source_id,
        source_extent=field.source_extent,
        maximum_value_visits=evidence.budget.maximum_value_visits,
        maximum_temporary_bytes=evidence.budget.maximum_temporary_bytes,
        persistent_input_bytes=evidence.budget.persistent_input_bytes,
    )


def _point(source_coordinate, minimum, maximum):
    return SimpleNamespace(
        peak_source=SimpleNamespace(source_coordinate_px=source_coordinate),
        physical_position_interval_px=FiniteInterval(minimum, maximum),
    )


class SequenceSignalEnclosureContractTest(unittest.TestCase):
    def test_row_enclosure_keeps_full_groups_excludes_incompatible_groups_and_hulls_multiple_groups(self):
        # One touched group is retained at its exact OR-group interval. A
        # second touched but incompatible group is excluded as a whole.
        credible = np.array([0, 0, 1, 1, 1, 1, 0, 0, 1, 1, 0], dtype=np.uint8)
        labels = np.array([0, 0, 0, 7, 0, 0, 0, 0, 7, 0, 0], dtype=np.int32)
        tail = np.array([0, 0, 0, 1, 0, 0, 0, 0, 0, 0, 0], dtype=np.uint8)
        one = _row_enclosure(
            labels,
            credible,
            tail,
            7,
            40,
            FiniteInterval(41.0, 44.0),
            (_point(43, 41.5, 45.5),),
        )
        self.assertEqual(one, (FiniteInterval(41.5, 45.5), FiniteInterval(41.5, 45.5), None))

        # Two complete, compatible groups are both retained; the returned
        # physical interval is their full hull, including the gap between.
        credible = np.array([0, 0, 1, 1, 0, 0, 0, 1, 1, 1, 0], dtype=np.uint8)
        labels = np.array([0, 0, 7, 7, 0, 0, 0, 7, 0, 0, 0], dtype=np.int32)
        tail = np.array([0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0], dtype=np.uint8)
        two = _row_enclosure(
            labels,
            credible,
            tail,
            7,
            40,
            FiniteInterval(41.0, 50.0),
            (_point(43, 41.5, 43.5), _point(48, 46.5, 49.5)),
        )
        self.assertEqual(two, (FiniteInterval(41.5, 49.5), FiniteInterval(41.5, 49.5), None))

        # The original raw point must carry the exact full-group identity;
        # a narrower replacement is a source-context conflict.
        bad_credible = np.array([0, 0, 1, 1, 1, 1, 0, 0], dtype=np.uint8)
        bad_labels = np.array([0, 0, 0, 7, 0, 0, 0, 0], dtype=np.int32)
        bad_tail = np.array([0, 0, 0, 1, 1, 0, 0, 0], dtype=np.uint8)
        bad_raw = _row_enclosure(
            bad_labels,
            bad_credible,
            bad_tail,
            7,
            40,
            FiniteInterval(41.0, 44.0),
            (_point(43, 42.0, 43.0),),
        )
        self.assertEqual(bad_raw[2], "source_context_conflict")

        empty = _row_enclosure(
            np.array([0, 0, 7, 7, 0, 0], dtype=np.int32),
            np.zeros(6, dtype=np.uint8),
            np.zeros(6, dtype=np.uint8),
            7,
            40,
            FiniteInterval(41.0, 44.0),
            (),
        )
        self.assertEqual(empty, (None, None, "physical_domain_unavailable"))

    def test_or_flank_complete_but_lower_tail_below_or_threshold_reaching_boundary_is_unavailable(self):
        # Credible OR support has observed zero flanks on both sides. The
        # gradient tail is weaker than the OR gradient threshold (3) but
        # still above its half-height lower bound (1.5), so it reaches the
        # query boundary and cannot be treated as a bounded localization.
        coordinates = np.arange(16, dtype=np.int32)
        gradient_z = np.array(
            [1.6, 1.8, 2.2, 3.1, 2.2, 1.8, 1.6, 0.0]
            + [0.0] * 8,
            dtype=np.float64,
        )
        secondary_z = np.zeros(16, dtype=np.float64)
        secondary_z[2:6] = SPEC.tone_or_texture_z_minimum + 0.5
        signed_gradient = np.ones(16, dtype=np.float64)
        signals = transition.TracePeakSignals(
            coordinates, gradient_z, secondary_z, np.zeros(16), signed_gradient
        )
        gradient_supported, secondary, credible = transition.transition_peak_support(signals, SPEC)
        tail = (gradient_z >= SPEC.gradient_z_minimum * 0.5).astype(np.uint8)
        labels = np.zeros(16, dtype=np.int32)
        labels[3] = 9
        self.assertEqual(tuple(np.flatnonzero(credible)), (2, 3, 4, 5))
        self.assertFalse(np.any(credible[[0, 1, 6]]))
        self.assertTrue(np.all(gradient_z[[0, 1, 6]] < SPEC.gradient_z_minimum))
        self.assertTrue(np.all(gradient_z[[0, 1, 6]] >= SPEC.gradient_z_minimum * 0.5))
        self.assertFalse(credible[0])
        self.assertFalse(credible[-1])
        self.assertTrue(tail[0])
        self.assertTrue(np.all(gradient_supported[[3]]))
        self.assertTrue(np.all(secondary[2:6] >= SPEC.tone_or_texture_z_minimum))
        self.assertEqual(
            transition.measured_transition_peak_geometry(
                signals, SPEC, split_gradient_reversals=False
            ),
            (),
        )
        result = _row_enclosure(
            labels,
            credible,
            tail,
            9,
            0,
            FiniteInterval(2.0, 4.0),
            (_point(3, 1.5, 5.5),),
        )
        self.assertEqual(result, (None, None, "dense_localization_unavailable"))

        # Remove only the below-OR-threshold gradient flank. Secondary OR
        # support keeps the same complete group, so the real selector now
        # sees the 3.1 peak and the enclosure becomes bounded.
        shortened_gradient = gradient_z.copy()
        shortened_gradient[[0, 1, 6]] = 0.0
        shortened = transition.TracePeakSignals(
            coordinates, shortened_gradient, secondary_z, np.zeros(16), signed_gradient
        )
        shortened_peaks = transition.measured_transition_peak_geometry(
            shortened, SPEC, split_gradient_reversals=False
        )
        self.assertEqual(len(shortened_peaks), 1)
        self.assertEqual(shortened_peaks[0].coordinate_index, 3)
        shortened_credible = transition.transition_peak_support(shortened, SPEC)[2]
        self.assertTrue(np.array_equal(shortened_credible, credible))
        shortened_tail = (
            shortened_gradient >= SPEC.gradient_z_minimum * 0.5
        ).astype(np.uint8)
        bounded = _row_enclosure(
            labels,
            shortened_credible,
            shortened_tail,
            9,
            0,
            FiniteInterval(2.0, 4.0),
            (_point(3, 1.5, 5.5),),
        )
        self.assertEqual(
            bounded,
            (FiniteInterval(1.5, 5.5), FiniteInterval(1.5, 5.5), None),
        )

    def test_each_row_can_intersect_a_line_while_the_joint_physical_line_is_empty(self):
        region = PhysicalLineRegion(0.0, ((0.0, -0.07), (10.0, 0.07)))
        traces = tuple(range(101))
        endpoint_intervals = {
            0: (0.0, 10.0),
            25: (0.0, 1.0),
            50: (9.0, 10.0),
            75: (0.0, 1.0),
            100: (0.0, 10.0),
        }
        intervals = tuple(
            FiniteInterval(*endpoint_intervals.get(trace, (0.0, 10.0)))
            for trace in traces
        )
        for trace, interval in zip(traces, intervals, strict=True):
            projected = region.project(float(trace))
            self.assertGreaterEqual(interval.maximum, projected.minimum)
            self.assertLessEqual(interval.minimum, projected.maximum)
        constraint = SequenceConnectionConstraint(
            ObservationId("native:joint-empty"),
            "sequence:window",
            (ObservationId("transition:joint-empty"),),
            region,
            traces,
            intervals,
            FiniteInterval(0.0, 10.0),
        )
        with self.assertRaisesRegex(ValueError, "no common native line state"):
            _ = constraint.physical_line_region

    def test_real_scalar_context_keeps_raw_component_source_sha_polarity_and_protection_on_both_axes(self):
        for transpose in (False, True):
            with self.subTest(transpose=transpose):
                case = _case(transpose=transpose)
                field, parent, measurements = case
                budget = _enclosure_budget(case)
                relevant = tuple(
                    measurement
                    for measurement in measurements
                    if measurement.query.purpose
                    in {QueryPurpose.SEQUENCE_BASELINE, QueryPurpose.SEQUENCE_ANCHOR_WINDOW}
                )
                planning_memory = sequence._counts((parent,), relevant)[1]
                requests = sequence.sequence_connection_requests(
                    (parent,), relevant, source_extent=field.source_extent
                )
                plans = sequence.sequence_connection_plans(field, requests, relevant)
                old = sequence._phased_reservation(
                    (parent,), requests, plans, relevant,
                    sequence._counts((parent,), relevant)[0], planning_memory,
                    SequenceConnectionBudget(**budget),
                )
                self.assertFalse(old.admitted)
                mode, enclosure = sequence._measurement_reservation(
                    (parent,), requests, plans, relevant,
                    sequence._counts((parent,), relevant)[0], planning_memory,
                    SequenceConnectionBudget(**budget),
                )
                self.assertEqual(mode, SequenceConnectionMode.CONNECTED_SIGNAL_ENCLOSURE)
                self.assertTrue(enclosure.admitted)

                with (
                    patch.object(
                        sequence,
                        "measure_native_trace_signals",
                        side_effect=AssertionError("old response-cache path was admitted"),
                    ),
                    patch.object(
                        sequence,
                        "measure_native_trace_bridges",
                        wraps=sequence.measure_native_trace_bridges,
                    ) as measure_bridges,
                ):
                    evidence = sequence.prepare_sequence_connections(
                        field, (parent,), measurements, **budget
                    )
                self.assertEqual(evidence.mode, SequenceConnectionMode.CONNECTED_SIGNAL_ENCLOSURE)
                self.assertIsNone(evidence.batch)
                self.assertIsNotNone(evidence.signal_batch)
                self.assertTrue(measure_bridges.called)
                self.assertTrue(
                    all(
                        not plan.record_peaks
                        and not plan.retain_responses
                        and plan.record_gradient_tail
                        for plan in evidence.signal_batch.plans
                    )
                )
                self.assertEqual(evidence.signal_batch.response_cache_bytes, 0)
                _validate(case, evidence)

                request = evidence.requests[0]
                context = sequence._connection_context(
                    parent, request, evidence.measurements, evidence.signal_batch
                )
                failure, labels, _, strips, _, original, component, coordinate_start = context
                self.assertIsNone(failure)
                self.assertNotEqual(component, 0)
                low, high = request.trace_interval_px
                baseline = next(
                    measurement
                    for measurement in evidence.measurements
                    if measurement.query.purpose == QueryPurpose.SEQUENCE_BASELINE
                )
                raw_sources = {
                    source.trace_coordinate_px: source for source in baseline.peak_trace_sources
                }
                window = next(
                    measurement
                    for measurement in evidence.measurements
                    if measurement.query.query_id == request.query_id
                )
                groups = {group.primitive_id: group for group in window.peak_source_groups}
                measured_sources = {
                    source.trace_coordinate_px: source
                    for strip in strips
                    for source in strip.original_trace_sources
                }
                for point in original:
                    row = point.trace_coordinate_px - low
                    column = point.peak_source.source_coordinate_px - coordinate_start
                    self.assertEqual(labels[row, column], component)
                    self.assertEqual(point.polarity, parent.polarity)
                    self.assertEqual(point.peak_source.polarity, point.polarity)
                    self.assertEqual(
                        groups[point.peak_source.group_id].source.signal_sha256,
                        raw_sources[point.trace_coordinate_px].signal_sha256,
                    )
                    self.assertEqual(
                        measured_sources[point.trace_coordinate_px].signal_sha256,
                        raw_sources[point.trace_coordinate_px].signal_sha256,
                    )

                assessment = evidence.assessments[0]
                constraint = assessment.constraint
                self.assertIsNone(assessment.failure_kind)
                self.assertIsNotNone(constraint)
                self.assertEqual(constraint.basis, SequenceConnectionBasis.CONNECTED_SIGNAL_ENCLOSURE)
                for physical, localization in zip(
                    constraint.trace_position_intervals_px,
                    constraint.localization_enclosure_intervals_px,
                    strict=True,
                ):
                    self.assertLessEqual(localization.minimum, physical.minimum)
                    self.assertGreaterEqual(localization.maximum, physical.maximum)
                    self.assertLessEqual(
                        constraint.position_protection_interval_px.minimum,
                        localization.minimum,
                    )
                    self.assertGreaterEqual(
                        constraint.position_protection_interval_px.maximum,
                        localization.maximum,
                    )
                self.assertLessEqual(
                    constraint.position_protection_interval_px.minimum,
                    parent.position_protection_interval_px.minimum,
                )
                self.assertGreaterEqual(
                    constraint.position_protection_interval_px.maximum,
                    parent.position_protection_interval_px.maximum,
                )

    def test_broken_dense_joint_and_old_signal_guard_remain_unavailable(self):
        broken_case = _case(broken=True)
        broken = _prepare_enclosure(broken_case)
        self.assertEqual(broken.mode, SequenceConnectionMode.CONNECTED_SIGNAL_ENCLOSURE)
        self.assertIsNone(broken.assessments[0].constraint)
        self.assertEqual(broken.assessments[0].failure_kind, "original_connection_unavailable")
        _validate(broken_case, broken)

        case = _case()
        evidence = _prepare_enclosure(case)
        guarded = sequence.guard_sequence_connections(
            evidence.parents, evidence.requests, evidence.measurements, evidence.signal_batch
        )
        self.assertEqual(guarded, evidence.requests)
        with self.assertRaises(ValueError):
            sequence.assess_sequence_connections(
                evidence.parents, guarded, evidence.measurements, evidence.signal_batch
            )

    def test_complete_admission_does_not_spend_an_unstarted_row_proof(self):
        case = _case(broken=True)
        with patch('x5crop.detection.photo_geometry.sequence_signal_enclosure._row_enclosure',
                   side_effect=AssertionError('a failed complete connection cannot start row proof')):
            evidence = _prepare_enclosure(case)
        field, _, _ = case
        visits, memory = sequence._counts(evidence.parents, evidence.measurements)
        original = sequence.sequence_connection_requests(evidence.parents, evidence.measurements,
                                                         source_extent=field.source_extent)
        plans = sequence.sequence_connection_plans(field, original, evidence.measurements)
        mode, reservation = sequence._measurement_reservation(evidence.parents, original, plans,
            evidence.measurements, visits, memory, evidence.budget)
        self.assertEqual(mode, SequenceConnectionMode.CONNECTED_SIGNAL_ENCLOSURE)
        context_work = 4096 + sequence._guard_value_bound(evidence.parents, original, plans,
                                                         evidence.measurements)
        row_bound = sequence._enclosure_row_value_bound(evidence.parents, original, plans)
        self.assertGreater(row_bound, 0)
        self.assertEqual(reservation.proof_visits, context_work + row_bound)
        signal = evidence.signal_batch
        completed = (reservation.planning_visits + signal.completed_value_visit_bound
                     + signal.preflight_value_visit_bound + context_work)
        self.assertEqual(evidence.work.value_visit_bound, completed)
        self.assertFalse(evidence.work.bound_exceeded)
        self.assertEqual(evidence.parents, (case[1],))
        self.assertIsNone(evidence.assessments[0].constraint)
        _validate(case, evidence)
        # Completion cannot be used as an optimistic admission estimate.
        # The unstarted worst-case stage is still reserved before any pixels.
        with (patch.object(sequence, 'measure_native_trace_bridges',
                           side_effect=AssertionError('unreserved pixels')),
              patch.object(sequence, 'measure_native_trace_signals',
                           side_effect=AssertionError('unreserved cached pixels'))):
            denied = _prepare_enclosure(case, maximum_value_visits=completed + signal.pixel_query_count)
        self.assertEqual(denied.mode, SequenceConnectionMode.UNAVAILABLE)
        self.assertTrue(denied.work.bound_exceeded)
        self.assertEqual(denied.work.pixel_query_count, 0)
        _validate(case, denied)

    def test_started_row_stage_keeps_its_full_charge_even_when_localization_fails(self):
        case = _case()
        evidence = _prepare_enclosure(case)
        signal = evidence.signal_batch
        strips = []
        for strip in signal.strips:
            sites = ((strip.trace_stop_px-strip.trace_start_px)
                     *(strip.coordinate_stop_px-strip.coordinate_start_px))
            strips.append(replace(strip, gradient_tail_mask_hex=np.packbits(
                np.ones(sites, dtype=np.uint8), bitorder='little').tobytes().hex()))
        unbounded_tail = replace(signal, strips=tuple(strips))
        _, completed = sequence._assess_signal_enclosure_batch(evidence.parents, evidence.requests,
                                                               evidence.measurements, unbounded_tail)
        plans = sequence.sequence_connection_plans(case[0], evidence.requests, evidence.measurements)
        reserved, _, _ = sequence._enclosure_proof_bounds(evidence.parents, evidence.requests, plans,
                                                         evidence.measurements)
        assessments = sequence.assess_sequence_signal_enclosures(evidence.parents, evidence.requests,
                                                                  evidence.measurements, unbounded_tail)
        self.assertEqual(assessments[0].failure_kind, 'dense_localization_unavailable')
        self.assertIsNone(assessments[0].constraint)
        self.assertEqual(completed, reserved)
        # A positive proof pays the same complete row-stage bound.
        _, successful = sequence._assess_signal_enclosure_batch(evidence.parents, evidence.requests,
                                                                evidence.measurements, signal)
        self.assertEqual(successful, reserved)

    def test_mode_basis_tail_and_complete_budget_replay_tampering_are_rejected(self):
        case = _case()
        evidence = _prepare_enclosure(case)
        field, _, _ = case
        with self.assertRaisesRegex(ValueError, "peak correspondence"):
            replace(evidence, mode=SequenceConnectionMode.PEAK_CORRESPONDENCE)

        constraint = evidence.assessments[0].constraint
        self.assertIsNotNone(constraint)
        with self.assertRaisesRegex(ValueError, "peak correspondence"):
            replace(constraint, basis=SequenceConnectionBasis.PEAK_CORRESPONDENCE)

        signal = evidence.signal_batch
        self.assertIsNotNone(signal)
        deleted = replace(signal.strips[0], gradient_tail_mask_hex="")
        with self.assertRaisesRegex(ValueError, "complete gradient-tail"):
            replace(signal, strips=(deleted, *signal.strips[1:]))

        budget = _enclosure_budget(case)
        with self.assertRaisesRegex(ValueError, "frozen caller budget"):
            sequence.validate_sequence_connection_evidence(
                evidence,
                source_id=field.source_id,
                source_extent=field.source_extent,
                maximum_value_visits=budget["maximum_value_visits"] + 1,
                maximum_temporary_bytes=budget["maximum_temporary_bytes"],
                persistent_input_bytes=budget["persistent_input_bytes"],
            )
        forged_work = replace(
            evidence,
            work=replace(
                evidence.work,
                value_visit_bound=evidence.work.value_visit_bound + 1,
            ),
        )
        with self.assertRaisesRegex(ValueError, "raw continuity result or work"):
            _validate(case, forged_work)


if __name__ == "__main__":
    unittest.main()
