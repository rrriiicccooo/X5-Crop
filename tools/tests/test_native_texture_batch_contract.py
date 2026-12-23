from dataclasses import replace
from unittest.mock import patch
import unittest

import numpy as np

from x5crop.detection.photo_geometry.measurement_model import NativeBackgroundTextureQuery
from x5crop.detection.photo_geometry.model import BoundaryAxis
from x5crop.detection.photo_geometry.native_background_texture import measure_native_background_texture
from x5crop.detection.photo_geometry.native_texture_batch import (
    measure_native_texture_batch, plan_native_texture_batch,
)
from x5crop.detection.photo_geometry.native_texture_profile import native_texture_profile
from x5crop.detection.photo_geometry.native_coherent_texture import (
    CoherentTextureDomainExceeded, paired_native_texture_profiles, paired_profile_value_visits,
)
from x5crop.detection.photo_geometry.registered_measurement import make_photo_boundary_measurement_field
from x5crop.report.read_models import typed_read_model


def _field():
    rng = np.random.default_rng(85171)
    rgb = rng.integers(0, 65536, size=(180, 300, 3), dtype=np.uint16)
    return make_photo_boundary_measurement_field(np.zeros((180, 300), dtype=np.uint8),
                                                "horizontal", source_rgb=rgb)


def _queries(field, axis):
    return tuple(NativeBackgroundTextureQuery("original-window", axis, 90, coordinate,
        field.source_extent, window, gap, radius) for coordinate, window, gap, radius in (
            (70, 6, 2, 5), (38, 6, 2, 5), (43, 6, 2, 5), (47, 3, 1, 5),
            (55, 6, 2, 5), (90, 6, 2, 5), (96, 6, 2, 5), (96, 6, 2, 5),
            (120, 8, 3, 5), (125, 8, 3, 5), (135, 6, 2, 4), (1, 6, 2, 5)))


class NativeTextureBatchContractTest(unittest.TestCase):
    def test_native_axis_bounds_match_all_four_box_edges_without_clipping(self):
        field = _field()
        for axis in BoundaryAxis:
            original = _queries(field, axis)[0]
            width, height = field.source_extent.width, field.source_extent.height
            length, transverse = (width, height) if axis == BoundaryAxis.X else (height, width)
            for center in (8, 9, length - 10, length - 9):
                for trace in (4, 5, transverse - 6, transverse - 5):
                    query = replace(original, boundary_coordinate_px=center, trace_coordinate_px=trace)
                    allowed = query.observable
                    self.assertNotIn("requested_box", vars(query))
                    box = query.requested_box
                    self.assertEqual(query.axis_bounds, (center - 9, center + 10))
                    self.assertEqual(allowed, box.left >= 0 and box.top >= 0
                                     and box.right <= width and box.bottom <= height)

    def test_derived_pixel_domains_do_not_leak_into_reports_or_survive_a_replaced_kernel(self):
        field = _field()
        original = _queries(field, BoundaryAxis.X)[0]
        before = typed_read_model(original)
        self.assertTrue(original.observable)
        self.assertTrue(original.coherent_observable)
        self.assertGreater(original.requested_box.left, 0)
        self.assertEqual(typed_read_model(original), before)
        clipped = replace(original, boundary_coordinate_px=1)
        self.assertLess(clipped.requested_box.left, 0)
        self.assertFalse(clipped.observable)
        self.assertFalse(clipped.coherent_observable)
        restored = replace(clipped, boundary_coordinate_px=original.boundary_coordinate_px)
        self.assertEqual(restored.requested_box, original.requested_box)
        self.assertTrue(restored.observable)
        self.assertTrue(restored.coherent_observable)
        self.assertEqual(typed_read_model(restored), before)

    def test_reuse_is_bit_exact_for_complete_unsorted_original_queries(self):
        field = _field()
        before = field.source_rgb.copy()
        for axis in BoundaryAxis:
            with self.subTest(axis=axis):
                queries = _queries(field, axis)
                expected = tuple(measure_native_background_texture(field, query) for query in queries)
                plan = plan_native_texture_batch(queries)
                actual = measure_native_texture_batch(field, plan)
                self.assertEqual(actual, expected)
                self.assertLess(plan.pixel_query_count, sum(query.pixel_query_count for query in queries))
                self.assertEqual(tuple(item.query for item in actual), queries)
        np.testing.assert_array_equal(field.source_rgb, before)

    def test_complete_union_is_measured_once_inside_original_rgb_rectangles(self):
        field = _field()
        for axis in BoundaryAxis:
            queries = _queries(field, axis)
            plan = plan_native_texture_batch(queries)
            allowed = np.zeros(field.source_rgb.shape[:2], dtype=bool)
            for query in queries:
                if query.observable:
                    box = query.requested_box
                    allowed[box.top:box.bottom, box.left:box.right] = True
            reads = []
            base = field.source_rgb.__array_interface__["data"][0]
            def observe(rgb, gap=None):
                offset = rgb.__array_interface__["data"][0] - base
                top, rest = divmod(offset, field.source_rgb.strides[0])
                left = rest // field.source_rgb.strides[1]
                height, width = ((rgb.shape[1], rgb.shape[0]) if axis == BoundaryAxis.X else rgb.shape[:2])
                self.assertTrue(allowed[top:top+height, left:left+width].all())
                self.assertLessEqual(rgb.shape[0], max(run.maximum_height for run in plan.runs))
                reads.append(rgb.shape)
                return (native_texture_profile(rgb) if gap is None
                        else paired_native_texture_profiles(rgb, gap))
            with patch('x5crop.detection.photo_geometry.native_texture_batch.native_texture_profile', observe), patch(
                    'x5crop.detection.photo_geometry.native_texture_batch.paired_native_texture_profiles', observe):
                actual = measure_native_texture_batch(field, plan)
            self.assertEqual(len(actual), len(queries))
            self.assertEqual(reads, [(run.axis_stop - run.axis_start, run.trace_width, 3)
                                     for run in plan.runs])

    def test_touching_rectangles_do_not_measure_an_unregistered_crossing_pair(self):
        field = _field()
        query = NativeBackgroundTextureQuery("original-window", BoundaryAxis.X, 90, 40,
                                              field.source_extent, 3, 1, 5)
        # h=11; the second rectangle touches but shares no source pixel.
        adjacent = replace(query, boundary_coordinate_px=51)
        plan = plan_native_texture_batch((adjacent, query))
        self.assertEqual(len(plan.runs), 2)
        self.assertEqual(plan.pixel_query_count, query.pixel_query_count + adjacent.pixel_query_count)
        self.assertEqual(measure_native_texture_batch(field, plan), tuple(
            measure_native_background_texture(field, q) for q in (adjacent, query)))

    def test_duplicate_cross_tile_query_copies_are_individually_charged(self):
        field = _field()
        first = NativeBackgroundTextureQuery("original-window", BoundaryAxis.X, 90, 10,
                                            field.source_extent, 6, 2, 5)
        duplicates = 9
        queries = (first, replace(first, boundary_coordinate_px=20),
                   *(replace(first, boundary_coordinate_px=21) for _ in range(duplicates)))
        # Force the exact arithmetic tile cap to exercise both raw and
        # coherent stitching instead of the ordinary complete union tile.
        with patch('x5crop.detection.photo_geometry.native_texture_batch.coherent_profile_max_tile_height',
                   return_value=23):
            plan = plan_native_texture_batch(queries)
        expected = (paired_profile_value_visits(23, 11, 2) + paired_profile_value_visits(12, 11, 2)
                    + 32 * (duplicates + 2) + 64 * (duplicates + 1))
        self.assertEqual(plan.pixel_query_count, expected)
        original_concatenate = np.concatenate
        copied_values = []
        def concatenate(pieces):
            copied_values.append(sum(piece.size for piece in pieces))
            return original_concatenate(pieces)
        with patch('x5crop.detection.photo_geometry.native_texture_batch.np.concatenate', concatenate):
            result = measure_native_texture_batch(field, plan)
        self.assertEqual(copied_values, [18, 14] * (duplicates + 1))
        self.assertEqual(result, tuple(measure_native_background_texture(field, q) for q in queries))

    def test_equal_shape_costs_are_local_to_one_plan_and_each_region_is_measured(self):
        from x5crop.detection.photo_geometry import native_texture_batch as batch
        field = _field()
        query = NativeBackgroundTextureQuery("window", BoundaryAxis.X, 90, 22, field.source_extent, 6, 2, 5)
        queries = tuple(replace(query, boundary_coordinate_px=x) for x in (22, 52, 96, 165, 223, 268))
        plan = plan_native_texture_batch(queries)
        self.assertEqual(len(plan.runs), len(queries))
        one = plan_native_texture_batch((query,))
        with patch.object(batch, 'paired_profile_peak_bytes', wraps=batch.paired_profile_peak_bytes) as peaks:
            self.assertTrue(plan.numeric_domain_supported)
            self.assertEqual(plan.pixel_query_count, sum(q.pixel_query_count for q in queries))
            self.assertEqual(peaks.call_count, 1)
            self.assertEqual(plan.peak_temporary_bytes, one.peak_temporary_bytes)
            self.assertEqual(peaks.call_count, 2)
        result = measure_native_texture_batch(field, plan)
        self.assertEqual(result, tuple(measure_native_background_texture(field, q) for q in queries))
        self.assertGreater(len({v.left_texture_mean for v in result}), 1)

    def test_complete_union_and_capped_tiles_have_identical_raw_and_coherent_results(self):
        field = _field()
        for axis in BoundaryAxis:
            first = NativeBackgroundTextureQuery("original-window", axis, 90, 40,
                                                 field.source_extent, 6, 2, 5)
            queries = tuple(replace(first, boundary_coordinate_px=coordinate)
                            for coordinate in range(40, 75, 3))
            ordinary = plan_native_texture_batch(queries)
            with patch('x5crop.detection.photo_geometry.native_texture_batch.coherent_profile_max_tile_height',
                       return_value=23):
                capped = plan_native_texture_batch(queries)
            self.assertTrue(capped.numeric_domain_supported)
            self.assertLess(capped.runs[0].maximum_height, ordinary.runs[0].maximum_height)
            self.assertEqual(measure_native_texture_batch(field, capped),
                             measure_native_texture_batch(field, ordinary))

    def test_exact_domain_refuses_complete_batch_before_reading_a_favorable_prefix(self):
        field = _field()
        with patch('x5crop.detection.photo_geometry.native_texture_batch.coherent_profile_max_tile_height',
                   return_value=18):
            plan = plan_native_texture_batch(_queries(field, BoundaryAxis.X))
        self.assertFalse(plan.numeric_domain_supported)
        self.assertEqual(plan.pixel_query_count, 0)
        self.assertEqual(plan.peak_temporary_bytes, 0)
        with patch('x5crop.detection.photo_geometry.native_texture_batch.paired_native_texture_profiles',
                   side_effect=AssertionError('read a numerical prefix')):
            with self.assertRaises(CoherentTextureDomainExceeded):
                measure_native_texture_batch(field, plan)

    def test_empty_unobservable_and_wrong_source_are_explicit(self):
        field = _field()
        self.assertEqual(measure_native_texture_batch(field, plan_native_texture_batch(())), ())
        query = replace(_queries(field, BoundaryAxis.Y)[0], trace_coordinate_px=0)
        plan = plan_native_texture_batch((query,))
        self.assertEqual(plan.pixel_query_count, 0)
        self.assertEqual(plan.peak_temporary_bytes, 0)
        self.assertEqual(measure_native_texture_batch(field, plan), (measure_native_background_texture(field, query),))
        other = make_photo_boundary_measurement_field(np.zeros((181, 300), dtype=np.uint8), "horizontal",
            source_rgb=np.zeros((181, 300, 3), dtype=np.uint16))
        with self.assertRaisesRegex(ValueError, "original source"):
            measure_native_texture_batch(other, plan)
