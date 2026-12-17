"""Counterexamples for variable scanner fields, terminal plates and measured stock faces."""

from dataclasses import replace
from types import SimpleNamespace as NS
import unittest

import numpy as np

from x5crop.domain import FiniteInterval, ObservationId
from x5crop.detection.photo_geometry.native_film_material import paired_stock_color_planes
from x5crop.detection.photo_geometry.native_registered_contacts import (
    _departure, _face, _independent_widths, _profiles, independent_end_relations,
)
from x5crop.detection.photo_geometry.native_registered_strip import RegisteredStripRead, _exterior
from x5crop.detection.photo_geometry.template_model import SeparatorRelation, SeparatorRelationKind


class RegisteredStripContract(unittest.TestCase):
    def test_scanner_upper_limit_uses_actual_outer_pixels_and_replays_each_original_median(self):
        image = np.full((12, 5, 3), 65400, dtype=np.uint16)
        image[1, 1, 1] = 65532
        p = NS(outer_rows=((65400,)*3,)*3, inner_rows=((4000,)*3,))
        end = NS(plan=NS(rays=(NS(trace=2),)), profiles=(p,))
        args = ((end, end), 1, np.full(3, 3000), NS(reserve=lambda *a, **kw: True), 0)
        encoded, limits = _exterior(image, *args, None)
        self.assertEqual(tuple(limits[1]), (65400, 65532, 65400))
        replay = RegisteredStripRead("ff", encoded)
        repeated = _exterior(None, *args, replay)
        self.assertEqual(encoded, repeated[0])
        np.testing.assert_array_equal(limits, repeated[1])
        with self.assertRaises(ValueError):
            _exterior(None, *args, replace(replay, exterior_rgb_hex="00"*(len(encoded)//2)))
        image[1, 1, 0] = 2000
        self.assertIsNone(_exterior(image, *args, None)[1])
        self.assertEqual(_exterior(None, *args[:3], NS(reserve=lambda *a, **kw: False), 0, None), ("", None))

    def test_plate_does_not_hide_earlier_scene_or_replace_the_stock_contact(self):
        row = np.full((32, 3), 65000.)
        row[4:14] = (500., 0., 0.)
        row[14:20] = 3000.
        row[20:] = 7000.
        def read(data, extent=(3, 5)):
            return _departure(data, (data == 3000).all(axis=1), 3, 5, np.full(3, 3300.), extent, 1)
        self.assertEqual(read(row)[0], 20)
        self.assertIsNone(read(row, (5, 8)))
        for index in (7, 12, 16):
            changed = row.copy()
            changed[index] = 8500.
            self.assertIsNone(read(changed))
        row[20:, 2] = 3001.
        self.assertIsNone(read(row))

    def test_both_radii_and_every_region_must_locate_the_same_front(self):
        traces = tuple(range(5, 95, 10))
        planes = np.asarray(paired_stock_color_planes(np.array([[1000., 1000., 1000.]])))
        colors = np.full((2, len(traces), 25, 3), 1000.)
        colors[:, :, 10:] = 8000.
        def face(start, batch=colors):
            return _face(batch, traces, (start, start+25), 3, 2, 3, 5, planes, np.full(3, 1300),
                         45., False, None)
        query = NS(query_id='q', lane_id='lane')
        def widths(locations):
            return _independent_widths(tuple(face(x) for x in locations), 91,
                                       FiniteInterval(190., 250.), query, "source")
        width = widths((0, 100, 250, 352))
        self.assertEqual(len(width.pairs), 2)
        self.assertNotEqual(width.pairs[0].width_px, width.pairs[1].width_px)
        self.assertIsNone(widths((0, 100, 250, 374)))
        self.assertIsNone(widths((0, 100, 100, 200)))
        mismatch = colors.copy()
        mismatch[1, 0, 10:12] = 1000.
        self.assertIsNone(face(0, mismatch))
        mismatch = colors.copy()
        mismatch[:, :3, 10, 0] = 1000.
        self.assertIsNone(face(0, mismatch))

    def test_registered_medians_are_reused_and_only_missing_ranges_are_replayed(self):
        pixels = np.arange(40*20*3, dtype=np.uint16).reshape(40, 20, 3)
        intervals = ((1, 4), (6, 9))
        old = np.full((2, 6, 3), 100, dtype="<u4").tobytes().hex()
        args = (((0, 5), (6, 10)), 2, (4, 12), (1, 2), intervals, old)
        batches, encoded = _profiles(pixels, *args, None)
        self.assertEqual(len(encoded), 24*2*(9+3))
        self.assertTrue(np.all(batches[0][0, :, 1:4] == 50))
        replay, saved = _profiles(None, *args, NS(additional_medians_hex=encoded))
        self.assertEqual(saved, encoded)
        for a, b in zip(batches, replay, strict=True):
            np.testing.assert_array_equal(a, b)
        with self.assertRaises(ValueError):
            _profiles(None, *args, NS(additional_medians_hex=encoded[:-1]))

    def test_remote_gap_must_keep_both_registered_identities_and_not_touch_checked_end(self):
        a, b, band = map(ObservationId, ("left", "right", "gap"))
        wall = NS(original_face_pairs=((a, b),))
        plain = SeparatorRelation(1, SeparatorRelationKind.NOMINAL, FiniteInterval.exact(0.), 0.)
        gap = SeparatorRelation(2, SeparatorRelationKind.WIDE, FiniteInterval.exact(1.), 1.,
                                band, a, b, FiniteInterval(5., 8.), 6.)
        fit = NS(adjacency_relations=(plain, gap))
        self.assertTrue(independent_end_relations(fit, (wall, wall), False))
        self.assertFalse(independent_end_relations(fit, (wall, wall), True))
        self.assertFalse(independent_end_relations(fit, (wall, NS(original_face_pairs=((b, a),))), False))
        self.assertFalse(independent_end_relations(fit, (wall,), False))
        self.assertFalse(independent_end_relations(NS(adjacency_relations=(plain, object())), (wall, wall), False))
