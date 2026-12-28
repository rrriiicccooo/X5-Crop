"""Gradient-tail observation is complete, bounded, and non-authoritative."""

from dataclasses import replace
import unittest
from unittest.mock import patch

import numpy as np

from tools.tests.test_native_trace_bridge_measurement_contract import (
    _field,
    _measure,
    _plan,
    _steps,
)
from x5crop.detection.photo_geometry import native_trace_bridge_measurement as bridge
from x5crop.detection.photo_geometry import registered_transition_measurement as transition
from x5crop.detection.photo_geometry.model import (
    BoundaryAxis,
    PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC,
)
from x5crop.detection.photo_geometry.registered_measurement import _slice_trace_measurement
from x5crop.detection.photo_geometry.registered_transition_measurement import (
    PEAK_LOCALIZATION_PROMINENCE_FRACTION,
    measure_trace,
    measured_transition_peaks,
)
from x5crop.domain import FiniteInterval


LIMITS = {
    "maximum_pixel_queries": 1_000_000_000,
    "maximum_temporary_bytes": 128 * 1024 * 1024,
}


def _axis_plan(field, axis, *, record_gradient_tail, split_gradient_reversals=False):
    return _plan(
        field,
        boundary_axis=axis,
        normalization_interval_px=FiniteInterval(0.0, 96.0),
        split_gradient_reversals=split_gradient_reversals,
        record_gradient_tail=record_gradient_tail,
    )


def _row_payload(batch, *, include_tail=False):
    payload = {}
    for strip in batch.strips:
        sources = {source.trace_coordinate_px: source for source in strip.original_trace_sources}
        for row, trace in enumerate(range(strip.trace_start_px, strip.trace_stop_px)):
            first_peak = strip.peak_row_offsets[row]
            last_peak = strip.peak_row_offsets[row + 1]
            fields = (
                bridge._mask_row_hex(strip, strip.positive_mask_hex, trace),
                bridge._mask_row_hex(strip, strip.negative_mask_hex, trace),
                bridge._mask_row_hex(strip, strip.credible_mask_hex, trace),
                bridge.peaks_at_row(strip, row),
                strip.localization_widths_hex[16 * first_peak : 16 * last_peak],
                sources.get(trace),
            )
            if include_tail:
                fields += (bridge._mask_row_hex(strip, strip.gradient_tail_mask_hex, trace),)
            payload[(strip.plan_index, trace)] = fields
    return payload


class NativeGradientTailContractTest(unittest.TestCase):
    def test_scalar_rows_on_both_axes_preserve_every_existing_field_and_source_sha(self):
        for axis, transpose in ((BoundaryAxis.X, False), (BoundaryAxis.Y, True)):
            field = _field(_steps().T.copy() if transpose else _steps())
            ordinary = _axis_plan(field, axis, record_gradient_tail=False)
            tail_plan = _axis_plan(field, axis, record_gradient_tail=True)
            ordinary_batch = _measure(field, (ordinary,))
            tail_batch = _measure(field, (tail_plan,))

            with self.subTest(axis=axis):
                self.assertFalse(ordinary_batch.bound_exceeded)
                self.assertFalse(tail_batch.bound_exceeded)
                self.assertEqual(
                    _row_payload(ordinary_batch),
                    _row_payload(tail_batch),
                )
                self.assertTrue(all(not strip.gradient_tail_mask_hex for strip in ordinary_batch.strips))

                for strip in tail_batch.strips:
                    tail = bridge.decode_gradient_tail_mask(strip)
                    plan = tail_batch.plans[strip.plan_index]
                    for row, trace in enumerate(range(strip.trace_start_px, strip.trace_stop_px)):
                        values = (
                            field.source_gray[trace]
                            if axis == BoundaryAxis.X
                            else field.source_gray[:, trace]
                        )
                        scalar = measure_trace(
                            values,
                            plan.normalization_interval_px,
                            plan.coordinate_scale_px_per_mm,
                            SPEC,
                            peak_source_context=(
                                field.source_id,
                                field.source_extent,
                                axis,
                                trace,
                            ),
                        )
                        view = _slice_trace_measurement(scalar, plan.coordinate_interval_px)
                        gradient_supported, secondary, credible = transition.transition_peak_support(
                            view, SPEC
                        )
                        connected = gradient_supported & (
                            secondary >= SPEC.tone_or_texture_z_minimum
                        )
                        np.testing.assert_array_equal(
                            bridge.decode_mask(strip, 1, trace_interval_px=(trace, trace + 1))[0],
                            connected & (view.signed_gradient > 0.0),
                        )
                        np.testing.assert_array_equal(
                            bridge.decode_mask(strip, -1, trace_interval_px=(trace, trace + 1))[0],
                            connected & (view.signed_gradient < 0.0),
                        )
                        np.testing.assert_array_equal(
                            bridge.decode_credible_mask(
                                strip, trace_interval_px=(trace, trace + 1)
                            )[0],
                            credible,
                        )
                        np.testing.assert_array_equal(
                            tail[row],
                            view.gradient_z
                            >= SPEC.gradient_z_minimum * PEAK_LOCALIZATION_PROMINENCE_FRACTION,
                        )
                        expected_peaks = tuple(
                            bridge.NativeTraceBridgePeak(
                                int(view.coordinates[peak.coordinate_index]),
                                peak.canonical_coordinate,
                                peak.physical_position_interval,
                                peak.polarity,
                                peak.gradient_z,
                                peak.tone_z,
                                peak.texture_z,
                                peak.localization_interval.width,
                            )
                            for peak in measured_transition_peaks(
                                view, SPEC, split_gradient_reversals=False
                            )
                        )
                        self.assertEqual(bridge.peaks_at_row(strip, row), expected_peaks)
                        for source in strip.original_trace_sources:
                            if source.trace_coordinate_px == trace:
                                self.assertEqual(source, scalar.peak_source)

    def test_gradient_selector_lower_bound_and_or_flank_tail_counterexample(self):
        rng = np.random.default_rng(20261130)
        coordinates = np.arange(24, dtype=np.int32)
        gradient = rng.uniform(0.0, 1.0, coordinates.size)
        gradient[[4, 5, 6, 15, 16, 17]] = (3.4, 5.2, 3.7, 3.5, 6.1, 3.4)
        tone = np.zeros(coordinates.size, dtype=np.float64)
        texture = np.zeros(coordinates.size, dtype=np.float64)
        signed = np.where(rng.integers(0, 2, coordinates.size), 1.0, -1.0)
        signals = transition.TracePeakSignals(coordinates, gradient, tone, texture, signed)
        repeat = transition.TracePeakSignals(
            coordinates.copy(), gradient.copy(), tone.copy(), texture.copy(), signed.copy()
        )
        peaks = transition.measured_transition_peak_geometry(
            signals, SPEC, split_gradient_reversals=True
        )
        self.assertEqual(
            peaks,
            transition.measured_transition_peak_geometry(
                repeat, SPEC, split_gradient_reversals=True
            ),
        )
        self.assertTrue(peaks)
        supported, secondary, credible = transition.transition_peak_support(signals, SPEC)
        self.assertFalse(np.any(credible & ~supported))
        for peak in peaks:
            self.assertTrue(supported[peak.coordinate_index])
            self.assertNotEqual(signals.signed_gradient[peak.coordinate_index], 0.0)
            self.assertGreaterEqual(peak.local_noise, 0.0)
            self.assertGreaterEqual(peak.gradient_z, SPEC.gradient_z_minimum)
            half_height = peak.local_noise + PEAK_LOCALIZATION_PROMINENCE_FRACTION * max(
                0.0, peak.gradient_z - peak.local_noise
            )
            self.assertGreaterEqual(
                half_height,
                PEAK_LOCALIZATION_PROMINENCE_FRACTION * SPEC.gradient_z_minimum,
            )
        del secondary

        # The OR group is supported by a gradient flank in the first signal
        # and by tone in the second, while only the central coordinate is in
        # the connected AND mask.  The two signals have identical AND/OR
        # masks, but only the first has a half-height tail reaching the query
        # boundary.
        coordinates = np.arange(8, dtype=np.int32)
        texture = np.zeros(8, dtype=np.float64)
        signed = np.ones(8, dtype=np.float64)
        with_tail = np.array([3.5, 3.2, 3.2, 6.0, 3.2, 3.2, 3.5, 0.0])
        without_tail = np.array([0.0, 0.0, 0.0, 6.0, 0.0, 0.0, 0.0, 0.0])
        first_tone = np.array([0.0, 0.0, 0.0, 3.5, 0.0, 0.0, 0.0, 0.0])
        second_tone = np.full(8, 3.5, dtype=np.float64)
        second_tone[-1] = 0.0
        first = transition.TracePeakSignals(coordinates, with_tail, first_tone, texture, signed)
        second = transition.TracePeakSignals(coordinates, without_tail, second_tone, texture, signed)
        first_gradient, first_secondary, first_credible = transition.transition_peak_support(first, SPEC)
        second_gradient, second_secondary, second_credible = transition.transition_peak_support(second, SPEC)
        first_and = first_gradient & (first_secondary >= SPEC.tone_or_texture_z_minimum)
        second_and = second_gradient & (second_secondary >= SPEC.tone_or_texture_z_minimum)
        first_tail = with_tail >= SPEC.gradient_z_minimum * PEAK_LOCALIZATION_PROMINENCE_FRACTION
        second_tail = without_tail >= SPEC.gradient_z_minimum * PEAK_LOCALIZATION_PROMINENCE_FRACTION
        np.testing.assert_array_equal(first_credible, second_credible)
        np.testing.assert_array_equal(first_and, second_and)
        self.assertTrue(first_credible[0])
        self.assertTrue(np.all(first_tail[:7]))
        self.assertFalse(np.any(second_tail[[0, 1, 2, 4, 5, 6]]))
        selected = transition.measured_transition_peak_geometry(
            first, SPEC, split_gradient_reversals=True
        )
        self.assertEqual(selected, ())
        del second_gradient, second_secondary

    def test_unaligned_tail_slices_and_response_refinement_copy_bits_without_remeasure(self):
        field = _field(_steps())
        plan = _axis_plan(field, BoundaryAxis.X, record_gradient_tail=True)
        direct = _measure(field, (plan,))
        source_plan = replace(plan, record_peaks=False, retain_responses=True)
        signal, cache = bridge.measure_native_trace_signals(field, (source_plan,), **LIMITS)

        for strip in signal.strips:
            width = strip.coordinate_stop_px - strip.coordinate_start_px
            self.assertNotEqual(width % 8, 0)
            full = bridge.decode_gradient_tail_mask(strip)
            low = strip.trace_start_px
            high = min(strip.trace_stop_px, low + 2)
            np.testing.assert_array_equal(
                bridge.decode_gradient_tail_mask(strip, trace_interval_px=(low, high)),
                full[: high - low],
            )
            for row, trace in enumerate(range(strip.trace_start_px, strip.trace_stop_px)):
                self.assertEqual(
                    bridge._mask_row_hex(strip, strip.gradient_tail_mask_hex, trace),
                    np.packbits(full[row], bitorder="little").tobytes().hex(),
                )

        with (
            patch.object(bridge, "measure_trace_rows", side_effect=AssertionError("duplicate normalization")),
            patch.object(bridge, "_source", side_effect=AssertionError("duplicate source SHA")),
            patch.object(bridge, "transition_signal_support", side_effect=AssertionError("rebuilt masks")),
        ):
            refined = bridge.refine_native_trace_responses(signal, cache, (plan,), **LIMITS)
        self.assertEqual(_row_payload(refined, include_tail=True), _row_payload(direct, include_tail=True))
        self.assertTrue(cache.closed)
        self.assertFalse(cache.rows)
        bridge.validate_native_trace_response_reuse(refined, signal)

    def test_tail_deletion_subset_padding_wrong_flag_and_false_request_are_rejected(self):
        field = _field(_steps())
        ordinary = _measure(field, (_axis_plan(field, BoundaryAxis.X, record_gradient_tail=False),))
        tail = _measure(field, (_axis_plan(field, BoundaryAxis.X, record_gradient_tail=True),))
        self.assertEqual(_row_payload(ordinary), _row_payload(tail))
        self.assertTrue(all(not strip.gradient_tail_mask_hex for strip in ordinary.strips))
        cross_ordinary = _measure(
            field,
            (_axis_plan(field, BoundaryAxis.X, record_gradient_tail=False,
                        split_gradient_reversals=True),),
        )
        cross_tail = _measure(
            field,
            (_axis_plan(field, BoundaryAxis.X, record_gradient_tail=True,
                        split_gradient_reversals=True),),
        )
        self.assertEqual(_row_payload(cross_ordinary), _row_payload(cross_tail))
        self.assertTrue(all(not strip.gradient_tail_mask_hex for strip in cross_ordinary.strips))

        strip = tail.strips[0]
        deleted = replace(strip, gradient_tail_mask_hex="")
        with self.assertRaisesRegex(ValueError, "complete gradient-tail"):
            replace(tail, strips=(deleted, *tail.strips[1:]))

        tail_bits = bridge.decode_gradient_tail_mask(strip).reshape(-1).copy()
        and_bits = (bridge.decode_mask(strip, 1) | bridge.decode_mask(strip, -1)).reshape(-1)
        site = int(np.flatnonzero(and_bits)[0])
        tail_bits[site] = 0
        with self.assertRaisesRegex(ValueError, "gradient-tail envelope"):
            replace(
                strip,
                gradient_tail_mask_hex=np.packbits(tail_bits, bitorder="little").tobytes().hex(),
            )

        unaligned = next(
            candidate
            for candidate in tail.strips
            if ((candidate.trace_stop_px - candidate.trace_start_px)
                * (candidate.coordinate_stop_px - candidate.coordinate_start_px)) % 8
        )
        padding_mask = 0xFF ^ ((1 << (
            ((unaligned.trace_stop_px - unaligned.trace_start_px)
             * (unaligned.coordinate_stop_px - unaligned.coordinate_start_px)) % 8
        )) - 1)
        malformed = unaligned.gradient_tail_mask_hex[:-2] + f"{int(unaligned.gradient_tail_mask_hex[-2:], 16) | padding_mask:02x}"
        with self.assertRaisesRegex(ValueError, "padding"):
            replace(unaligned, gradient_tail_mask_hex=malformed)

        with self.assertRaisesRegex(ValueError, "explicit boolean"):
            replace(tail.plans[0], record_gradient_tail=1)
        with self.assertRaisesRegex(ValueError, "omitted"):
            bridge.decode_gradient_tail_mask(ordinary.strips[0])
        all_ones = np.packbits(
            np.ones(
                (ordinary.strips[0].trace_stop_px - ordinary.strips[0].trace_start_px)
                * (ordinary.strips[0].coordinate_stop_px - ordinary.strips[0].coordinate_start_px),
                dtype=np.uint8,
            ),
            bitorder="little",
        ).tobytes().hex()
        forged_false = replace(ordinary.strips[0], gradient_tail_mask_hex=all_ones)
        with self.assertRaisesRegex(ValueError, "complete gradient-tail"):
            replace(ordinary, strips=(forged_false, *ordinary.strips[1:]))

    def test_tail_reservation_is_charged_before_pixels_and_tight_false_budget_has_no_true_prefix(self):
        field = _field(_steps())
        ordinary = _axis_plan(field, BoundaryAxis.X, record_gradient_tail=False)
        tail = _axis_plan(field, BoundaryAxis.X, record_gradient_tail=True)
        prepared_ordinary = bridge._prepare((ordinary,), 1_000_000_000)
        prepared_tail = bridge._prepare((tail,), 1_000_000_000)
        rows = sum(stop - start for start, stop in tail.trace_intervals_px)
        width = bridge._corridor_domain(tail)[1] - bridge._corridor_domain(tail)[0]
        sites = rows * width
        self.assertEqual(prepared_tail[2] - prepared_ordinary[2], 16 * sites + 64 * rows)
        self.assertEqual(prepared_tail[3] - prepared_ordinary[3], 16 * sites + 64 * rows)
        self.assertEqual(
            bridge.native_trace_bridge_retained_byte_bound((tail,))
            - bridge.native_trace_bridge_retained_byte_bound((ordinary,)),
            2 * rows * ((width + 7) // 8),
        )
        self.assertGreater(prepared_tail[4], prepared_ordinary[4])

        ordinary_limit = (
            prepared_ordinary[1]
            + prepared_ordinary[2]
            + bridge.native_trace_bridge_preflight_value_visit_bound((ordinary,))
        )
        ordinary_batch = _measure(
            field,
            (ordinary,),
            maximum_pixel_queries=ordinary_limit,
            maximum_temporary_bytes=prepared_ordinary[4],
        )
        self.assertFalse(ordinary_batch.bound_exceeded)
        with (
            patch.object(bridge, "measure_trace_rows", side_effect=AssertionError("unreserved source read")),
            patch.object(bridge.np, "empty", side_effect=AssertionError("unreserved array")),
            patch.object(bridge.np, "arange", side_effect=AssertionError("unreserved array")),
        ):
            failed = _measure(
                field,
                (tail,),
                maximum_pixel_queries=ordinary_limit,
                maximum_temporary_bytes=prepared_ordinary[4],
            )
        self.assertTrue(failed.bound_exceeded)
        self.assertEqual(failed.strips, ())
        self.assertEqual(
            (failed.pixel_query_count, failed.value_visit_bound, failed.mask_site_work_bound,
             failed.retained_bytes, failed.peak_temporary_bytes),
            (0, 0, 0, 0, 0),
        )
        self.assertGreater(failed.required_value_visit_bound, prepared_ordinary[2])
        self.assertGreater(failed.required_peak_temporary_bytes, 0)


if __name__ == "__main__":
    unittest.main()
