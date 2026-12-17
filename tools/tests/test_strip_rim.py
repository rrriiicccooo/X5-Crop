"""Ordered strip metrology must retain the dark stock and both true photo edges."""

from dataclasses import replace
from types import SimpleNamespace as Row
import unittest

import numpy as np

from x5crop.domain import FiniteInterval as Span
from x5crop.detection.photo_geometry.native_separated_rim import consistent_rim_height
from x5crop.detection.photo_geometry.native_strip_rim import measure_strip_rim


class OrderedStripRimTests(unittest.TestCase):
    def setUp(self):
        self.source = np.full((200, 300, 3), 60000, dtype=np.uint16)
        self.source[:, 30:270] = 5000
        # The image is brighter than the minimum of the general scanner
        # palette but strictly below the local scanner on every ray.
        self.source[:, 45:255] = 55000
        self.query = Row(query_id="registered", trace_axis_scale_px_per_mm=Span.exact(20.))
        self.template = Row(direction=1, frame_height_px=Span(200., 220.), frame_width_px=Span(181., 190.))
        self.traces = tuple(range(40, 161, 20))
        self.partition = Row(compartments=(None, Row(ordinal=2, source_normal_extent_px=Span(0., 199.)), None))
        side = Row(outward_rgb_minimum=(46000,)*3, outward_rgb_maximum=(64000,)*3)
        self.walls = (Row(sides=(side, side)),)*2
        self.hull = np.array([(1,0,0,-6000), (-1,0,0,4000), (0,1,0,-6000),
                              (0,-1,0,4000), (0,0,1,-6000), (0,0,-1,4000)], dtype=float)

    def measure(self, saved=None, *, limit=None):
        self.bill = []

        def reserve(*args, **kwargs):
            self.bill.append((args, kwargs))
            return limit is None or len(self.bill) <= limit

        return measure_strip_rim(self.source if saved is None else None, self.source.shape[:2], self.query,
            self.template, self.traces, self.partition, self.walls, self.hull, Row(reserve=reserve), saved)

    def test_real_rims_have_their_own_height_and_replay_cost(self):
        read = self.measure()
        self.assertTrue(read.measured_height_px.contains(210.))
        self.assertEqual(len(read.observation_ids), 2)
        self.assertEqual(len(read.attempts[0].supplemental_rays), len(self.traces)-1)
        paid = self.bill
        self.assertEqual(self.measure(read), read)
        self.assertEqual(self.bill, paid)
        attempt, = read.attempts
        ray = attempt.original_rays[0]
        column = ray.top.original_column_hex
        changed = replace(ray.top, original_column_hex=column[:600]+"0000"+column[604:])
        altered = replace(attempt, original_rays=(replace(ray, top=changed), *attempt.original_rays[1:]))
        with self.assertRaises(ValueError):
            self.measure(replace(read, attempts=(altered,)))

    def test_no_skipping_an_earlier_run_or_using_scanner_as_the_photo(self):
        for start, end, value in ((30,45,60000), (45,255,60000), (10,15,5000), (47,50,5000)):
            with self.subTest(start=start):
                saved = self.source.copy()
                self.source[:, start:end] = value
                self.assertIsNone(self.measure().measured_height_px)
                self.source = saved

    def test_supplements_cannot_replace_an_end_or_cover_a_missing_original_region(self):
        self.source[:50, :60] = 60000
        self.assertIsNone(self.measure().measured_height_px)
        self.source[:50] = self.source[60]
        self.source[70:110, 240:] = 60000
        self.assertIsNone(self.measure().measured_height_px)

    def test_unpaired_surviving_edges_must_also_fit(self):
        self.source[95:106, 240:] = 60000
        self.assertIsNotNone(self.measure().measured_height_px)
        self.source[95:106, 45:51] = 5000
        self.assertIsNone(self.measure().measured_height_px)

    def test_exhaustion_or_conflicting_second_measurement_supplies_no_height(self):
        self.assertIsNone(self.measure(limit=6).measured_height_px)
        first, = self.measure().attempts
        other = replace(first, physical_ordinal=3, measured_height_px=Span(210., 215.))
        result = consistent_rim_height(self.query, (first, other), "strip-rim")
        self.assertIsNone(result.measured_height_px)
        self.assertFalse(result.observation_ids)
