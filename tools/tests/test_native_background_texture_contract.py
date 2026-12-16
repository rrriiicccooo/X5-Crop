from dataclasses import replace
from unittest.mock import patch
import unittest

import numpy as np

from tools.tests.template_test_support import cross_binding
from x5crop.domain import EvidenceState, FiniteInterval, PositiveInterval
from x5crop.image.gray import BaseGrayParameters, make_base_gray_u8
from x5crop.detection.photo_geometry.measurement_model import PhotoBoundaryMeasurementQuery
from x5crop.detection.photo_geometry.model import BoundaryAxis, BoundaryRole, QueryPurpose, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC
from x5crop.detection.photo_geometry.registered_measurement import make_photo_boundary_measurement_field, measure_registered_queries
from x5crop.detection.photo_geometry.native_background_texture import (
    native_background_texture_query, measure_native_background_texture, validate_native_background_textures,
    validate_native_background_texture_batches, native_texture_planning_visits,
)
from x5crop.detection.photo_geometry.template_registration import local_cross_refinement_anchors
from x5crop.detection.photo_geometry.output_model import SharedStripDirection
from tools.regression.report_validation import _read_common_proof
from x5crop.report.read_models import typed_read_model
from x5crop.detection.photo_geometry.measurement_model import PhotoBoundaryMeasurementSet
from x5crop.detection.photo_geometry.native_texture_batch import plan_native_texture_batch


def fixture(*, textured=True, vertical=False):
    rgb = np.full((120, 121, 3), 20 * 257, dtype=np.uint16)
    rgb[:50] += (np.arange(50, dtype=np.uint16)[:, None, None] % 2) * 50
    rgb[50:] = 140 * 257
    if textured:
        rgb[50:] += (np.arange(121, dtype=np.uint16)[None, :, None] % 2) * 300
    if vertical:
        rgb = rgb.transpose(1, 0, 2).copy()
    field = make_photo_boundary_measurement_field(make_base_gray_u8(rgb, BaseGrayParameters()),
        "vertical" if vertical else "horizontal", source_rgb=rgb)
    scale = PositiveInterval.exact(20.0)
    traces = (20, 40, 60, 80, 100)
    intervals = (FiniteInterval(0.0, 119.0),) * len(traces)
    query = PhotoBoundaryMeasurementQuery("native-texture:test", 0, "lane:0", QueryPurpose.TOP_CORRIDOR,
        BoundaryAxis.X if vertical else BoundaryAxis.Y, traces, intervals, intervals, 120.0,
        scale, scale, SPEC.measurement_halo_px(20.0), ("native-texture:source",))
    baseline = replace(query, query_id="native-texture:baseline", registration_index=1,
                       purpose=QueryPurpose.CROSS_BASELINE)
    return field, (query, baseline)


class NativeBackgroundTextureContractTest(unittest.TestCase):
    def test_batch_binds_every_original_selection_once_and_checks_the_final_texture(self):
        from x5crop.detection.photo_geometry.measurement_model import PhotoBoundaryTransition
        from x5crop.detection.photo_geometry.registered_measurement import (
            _measure_query, _premeasure_registered_windows,
        )
        from x5crop.detection.photo_geometry.registered_transition_measurement import measured_transition_peaks

        for vertical in (False, True):
            field, (query, baseline) = fixture(vertical=vertical)
            arrays, _, _ = _premeasure_registered_windows(field, baseline, (query,), SPEC)
            raw = _measure_query(field, query, SPEC, premeasured=arrays[query.query_id])
            original = PhotoBoundaryTransition.__post_init__
            seen = []

            def checked(row):
                original(row)
                seen.append(row)

            with patch.object(PhotoBoundaryTransition, '__post_init__', checked):
                measured, _ = measure_registered_queries(field, (query, baseline))
            self.assertTrue(measured.transitions)
            self.assertEqual(tuple(seen), measured.transitions)
            self.assertEqual(tuple(replace(t, native_background_texture=None) for t in seen), raw.transitions)
            self.assertEqual(raw.peak_source_groups, measured.peak_source_groups)
            for row in measured.transitions:
                pairs = measured_transition_peaks(arrays[query.query_id][row.trace_ordinal], SPEC,
                                                  split_gradient_reversals=True)
                selected, = (p for p in pairs if p.localization_interval == row.localization_interval_px)
                self.assertEqual((row.gradient_z, row.tone_z, row.texture_z, row.left_tone_mean, row.right_tone_mean,
                                  row.left_texture_mean, row.right_texture_mean, row.polarity, row.peak_width_px,
                                  row.prominence, row.local_noise),
                                 (selected.gradient_z, selected.tone_z, selected.texture_z, selected.left_tone,
                                  selected.right_tone, selected.left_texture, selected.right_texture, selected.polarity,
                                  selected.peak_width_px, selected.prominence, selected.local_noise))
            with patch("x5crop.detection.photo_geometry.registered_measurement.measure_native_texture_batch",
                       return_value=tuple(row.native_background_texture for row in reversed(seen))):
                with self.assertRaisesRegex(ValueError, 'native texture changed'):
                    measure_registered_queries(field, (query, baseline))

    def test_sequence_uses_the_same_original_peak_kernel_in_both_axes(self):
        for vertical in (False, True):
            with self.subTest(vertical=vertical):
                field, queries = fixture(vertical=vertical)
                queries = (replace(queries[0], purpose=QueryPurpose.SEQUENCE_ANCHOR_WINDOW),
                           replace(queries[1], purpose=QueryPurpose.SEQUENCE_BASELINE))
                measured, baseline = measure_registered_queries(field, queries)
                self.assertTrue(measured.transitions)
                self.assertFalse(baseline.transitions)
                self.assertEqual(measured.coverage.native_texture_completed_count, len(measured.transitions))
                self.assertEqual(measured.coverage.native_texture_value_visit_bound,
                                 native_texture_planning_visits(len(measured.transitions)))
                for transition in measured.transitions:
                    self.assertEqual(transition.native_background_texture.query.boundary_coordinate_px,
                                     transition.texture_sample_coordinate_px)
                    self.assertEqual(transition.background_preference_side, -1)
                validate_native_background_texture_batches((measured, baseline), field.source_extent, SPEC,
                    max_pixel_query_count=128*120*121, max_peak_temporary_bytes=10*120*121+32*1024*1024)

    def test_metadata_admission_precedes_plan_allocation_and_pixels(self):
        field, queries = fixture()
        with patch('x5crop.detection.photo_geometry.registered_measurement.native_background_texture_queries',
                   side_effect=AssertionError('allocated a plan before metadata admission')), patch(
                'x5crop.detection.photo_geometry.registered_measurement.measure_native_texture_batch',
                side_effect=AssertionError('read pixels before metadata admission')):
            measured, _ = measure_registered_queries(field, queries, max_peak_temporary_bytes=1)
        self.assertTrue(measured.coverage.native_texture_bound_exceeded)
        self.assertEqual(measured.coverage.native_texture_value_visit_bound, 0)
        self.assertFalse(measured.transitions)

    def test_complete_batch_reader_rejects_missing_sibling_memory(self):
        from tools.tests.test_sequence_peak_source_contract import _case
        field, queries = _case(sequence_first=True)
        measurements = measure_registered_queries(field, queries)
        bounds = dict(max_pixel_query_count=128*200*201, max_peak_temporary_bytes=10*200*201+32*1024*1024)
        validate_native_background_texture_batches(measurements, field.source_extent, SPEC, **bounds)
        window = next(m for m in measurements if m.query.purpose == QueryPurpose.SEQUENCE_ANCHOR_WINDOW)
        scratch = plan_native_texture_batch(tuple(
            t.native_background_texture.query for t in window.transitions)).peak_temporary_bytes
        # Enough for this query alone; it omits Cross and the other Sequence window.
        forged = replace(window, coverage=replace(window.coverage,
            peak_temporary_bytes=window.coverage.retained_bytes+scratch))
        validate_native_background_textures(forged, field.source_extent, SPEC)
        with self.assertRaisesRegex(ValueError, 'sibling memory prefix'):
            validate_native_background_texture_batches(tuple(forged if m is window else m for m in measurements),
                field.source_extent, SPEC, **bounds)

    def test_native_planning_work_cannot_be_erased(self):
        field, queries = fixture()
        measured, _ = measure_registered_queries(field, queries)
        forged = replace(measured, coverage=replace(measured.coverage, native_texture_value_visit_bound=0))
        with self.assertRaisesRegex(ValueError, 'work receipt'):
            validate_native_background_textures(forged, field.source_extent, SPEC)

    def test_failed_batch_cannot_erase_performed_planning(self):
        from tools.tests.test_sequence_peak_source_contract import _case
        field, queries = _case(sequence_first=True)
        generous = measure_registered_queries(field, queries)
        limit = sum(m.coverage.pixel_query_count for m in generous) + sum(
            m.coverage.value_visit_bound for m in generous
            if m.query.purpose in (QueryPurpose.TOP_CORRIDOR, QueryPurpose.CROSS_BASELINE)) + 64
        limited = measure_registered_queries(field, queries, max_pixel_query_count=limit)
        failed = tuple(m for m in limited if m.coverage.native_texture_bound_exceeded)
        self.assertTrue(failed)
        self.assertTrue(all(m.coverage.native_texture_value_visit_bound > 0 for m in failed))
        bounds = dict(max_pixel_query_count=limit, max_peak_temporary_bytes=10*200*201+32*1024*1024)
        validate_native_background_texture_batches(limited, field.source_extent, SPEC, **bounds)
        erased = tuple(replace(m, coverage=replace(m.coverage, native_texture_value_visit_bound=0))
                       if m in failed else m for m in limited)
        with self.assertRaisesRegex(ValueError, 'original planning admission'):
            validate_native_background_texture_batches(erased, field.source_extent, SPEC, **bounds)

    def test_unobservable_kernels_still_pay_for_complete_metadata(self):
        field, queries = fixture()
        queries = tuple(replace(q, trace_positions_px=(0,), search_intervals_px=(q.search_intervals_px[0],),
            transition_ownership_intervals_px=(q.transition_ownership_intervals_px[0],)) for q in queries)
        measured, _ = measure_registered_queries(field, queries)
        self.assertTrue(measured.transitions)
        self.assertTrue(all(t.native_background_texture.state == EvidenceState.UNAVAILABLE for t in measured.transitions))
        self.assertEqual(measured.coverage.native_texture_pixel_query_count, 0)
        self.assertGreater(measured.coverage.native_texture_retained_bytes, 0)
        self.assertGreater(measured.coverage.native_texture_value_visit_bound, 0)
        self.assertTrue(all(t.background_preference_side == 0 for t in measured.transitions))

    def test_negative_sibling_prefix_cannot_buy_native_work(self):
        field, queries = fixture()
        for field_name in ('existing_peak_source_retained_bytes', 'existing_peak_source_value_visit_bound'):
            with self.subTest(field_name=field_name), self.assertRaisesRegex(ValueError, 'finite source work bounds'):
                measure_registered_queries(field, queries, **{field_name:-1})

    def test_native_two_axis_texture_adds_role_information_without_replacing_gray_facts(self):
        field, queries = fixture()
        before = field.source_rgb.copy()
        measured, _baseline = measure_registered_queries(field, queries)
        self.assertTrue(measured.transitions)
        for transition in measured.transitions:
            # The original centre-column sees no inside longitudinal texture.
            self.assertGreaterEqual(transition.left_texture_mean, transition.right_texture_mean)
            self.assertEqual(transition.background_preference_side, -1)
            self.assertEqual(transition.native_background_texture.state, EvidenceState.SUPPORTED)
        validate_native_background_textures(measured, field.source_extent, SPEC)
        self.assertGreater(measured.coverage.native_texture_pixel_query_count, 0)
        np.testing.assert_array_equal(field.source_rgb, before)
        decoded = _read_common_proof(typed_read_model(measured), PhotoBoundaryMeasurementSet)
        self.assertEqual(decoded, measured)

    def test_both_axes_transpose_with_the_registered_source(self):
        horizontal, hqueries = fixture()
        vertical, vqueries = fixture(vertical=True)
        h, _ = measure_registered_queries(horizontal, hqueries)
        v, _ = measure_registered_queries(vertical, vqueries)
        self.assertEqual(len(h.transitions), len(v.transitions))
        for left, right in zip(h.transitions, v.transitions, strict=True):
            self.assertEqual(left.native_background_texture.left_texture_mean,
                             right.native_background_texture.left_texture_mean)
            self.assertEqual(left.native_background_texture.right_texture_mean,
                             right.native_background_texture.right_texture_mean)
            self.assertEqual(left.background_preference_side, right.background_preference_side)

    def test_flat_interior_does_not_gain_an_outside_role(self):
        field, queries = fixture(textured=False)
        measured, _ = measure_registered_queries(field, queries)
        self.assertTrue(measured.transitions)
        self.assertTrue(all(t.background_preference_side != -1 for t in measured.transitions))

    def test_kernel_cannot_be_clipped_or_moved_to_another_transition(self):
        field, queries = fixture()
        measured, _ = measure_registered_queries(field, queries)
        transition = measured.transitions[0]
        query = native_background_texture_query(field.source_extent, queries[0], transition, SPEC)
        clipped = replace(query, trace_coordinate_px=0)
        evidence = measure_native_background_texture(field, clipped)
        self.assertEqual(evidence.state, EvidenceState.UNAVAILABLE)
        self.assertEqual(evidence.background_preference_side, 0)
        with self.assertRaisesRegex(ValueError, "original transition"):
            replace(transition, native_background_texture=evidence)
        changed = replace(measured, transitions=(replace(transition, native_background_texture=None),
                                                *measured.transitions[1:]))
        with self.assertRaisesRegex(ValueError, "complete registered pixel domain"):
            validate_native_background_textures(changed, field.source_extent, SPEC)

    def test_whole_batch_preflight_fails_before_native_reads(self):
        field, queries = fixture()
        for bounds in ({"max_pixel_query_count": 0}, {"max_peak_temporary_bytes": 0}):
            with self.subTest(bounds=bounds), patch(
                    "x5crop.detection.photo_geometry.registered_measurement.measure_native_texture_batch",
                    side_effect=AssertionError("native pixels read before whole-batch preflight")):
                measured, _ = measure_registered_queries(field, queries, **bounds)
            self.assertEqual(measured.state, EvidenceState.UNAVAILABLE)
            self.assertFalse(measured.transitions)
            self.assertFalse(measured.coverage.complete)
            self.assertTrue(measured.coverage.native_texture_bound_exceeded)
            self.assertGreater(measured.coverage.native_texture_query_count, 0)
            self.assertEqual(measured.coverage.native_texture_completed_count, 0)

    def test_whole_strip_direction_closes_only_a_complete_direct_pair(self):
        top = cross_binding(BoundaryRole.TOP, "top:full", 100., angle=-.15,
                            angle_interval=FiniteInterval(-.2, -.1))
        bottom = cross_binding(BoundaryRole.BOTTOM, "bottom:full", 340., angle=.15,
                               angle_interval=FiniteInterval(.1, .2))
        strip = SharedStripDirection("coarse", (top.observation_id, bottom.observation_id),
                                     FiniteInterval(-.05, .05), FiniteInterval(-.25, .25), 0.)
        def anchors(direction=strip, *, other=bottom, stock=(), height=FiniteInterval(238, 242)):
            return local_cross_refinement_anchors((top,), (other,), height, ((FiniteInterval(0, 100),),),
                                                  source_direction=direction, stock_cross_traces=stock)
        self.assertEqual(anchors(), ())
        self.assertEqual(anchors(None), (top, bottom))
        self.assertEqual(anchors(replace(strip, observed_angle_interval_degrees=FiniteInterval(-.25, .06))),
                         (top, bottom))
        self.assertEqual(anchors(stock=(0, 100)), (top, bottom))
        self.assertEqual(anchors(height=FiniteInterval(244, 246)), (top, bottom))
        local = replace(bottom, source_spanning_continuous=False)
        self.assertIn(top, anchors(other=local))

    def test_local_pair_cannot_suppress_a_complete_anchor_refinement(self):
        domains = ((FiniteInterval(0, 15), FiniteInterval(18, 32), FiniteInterval(35, 49),
                    FiniteInterval(52, 59), FiniteInterval(60, 75), FiniteInterval(80, 100)),)
        top = cross_binding(BoundaryRole.TOP, "top:complete", 100.0,
                            traces=tuple(range(0, 101, 4)), source_spanning=True)
        bottom = cross_binding(BoundaryRole.BOTTOM, "bottom:local", 340.0,
                               traces=(64, 68, 72), source_spanning=False, independent_regions=2)
        self.assertEqual(local_cross_refinement_anchors((top,), (bottom,), FiniteInterval(238, 242), domains),
                         (top,))
