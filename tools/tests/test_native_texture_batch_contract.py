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
from x5crop.detection.photo_geometry.native_texture_profile import native_texture_profile, profile_value_visits
from x5crop.detection.photo_geometry.registered_measurement import make_photo_boundary_measurement_field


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

    def test_tiles_visit_only_original_rgb_rectangles_and_bound_the_live_row_count(self):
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
            def observe(rgb):
                offset = rgb.__array_interface__["data"][0] - base
                top, rest = divmod(offset, field.source_rgb.strides[0])
                left = rest // field.source_rgb.strides[1]
                height, width = ((rgb.shape[1], rgb.shape[0]) if axis == BoundaryAxis.X else rgb.shape[:2])
                self.assertTrue(allowed[top:top+height, left:left+width].all())
                self.assertLessEqual(rgb.shape[0], max(run.maximum_height for run in plan.runs))
                reads.append(rgb.shape)
                return native_texture_profile(rgb)
            with patch('x5crop.detection.photo_geometry.native_texture_batch.native_texture_profile', observe):
                actual = measure_native_texture_batch(field, plan)
            self.assertEqual(len(actual), len(queries))
            self.assertLess(len(reads), sum(query.observable for query in queries))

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
        queries = (first, *(replace(first, boundary_coordinate_px=11) for _ in range(duplicates)))
        plan = plan_native_texture_batch(queries)
        expected = (profile_value_visits(19, 11) + profile_value_visits(2, 11)
                    + 24 * (duplicates + 1) + 36 * duplicates)
        self.assertEqual(plan.pixel_query_count, expected)
        original_concatenate = np.concatenate
        copied_values = []
        def concatenate(pieces):
            copied_values.append(sum(piece.size for piece in pieces))
            return original_concatenate(pieces)
        with patch('x5crop.detection.photo_geometry.native_texture_batch.np.concatenate', concatenate):
            result = measure_native_texture_batch(field, plan)
        self.assertEqual(copied_values, [18] * duplicates)
        self.assertEqual(result, tuple(measure_native_background_texture(field, q) for q in queries))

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
