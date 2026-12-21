"""The first sustained rise is a one-sided measurement, never a fitted boundary."""

from dataclasses import replace
from types import SimpleNamespace as Row
import unittest

import numpy as np

from x5crop.domain import FiniteInterval as Span
from x5crop.detection.photo_geometry.native_clipped_optical_ordinals import _rgb_bytes
from x5crop.detection.photo_geometry.native_compartment_work import NativeCompartmentBudget
from x5crop.detection.photo_geometry.native_profile_width import _first_rise, measure_profile_width


def budget(visits=10**8):
    return NativeCompartmentBudget("source", "lane", available_value_visits=visits,
                                   persistent_input_bytes=0, maximum_temporary_bytes=10**8)


class ProfileWidthTest(unittest.TestCase):
    def setUp(self):
        self.query = Row(query_id="profile", lane_id="lane", trace_positions_px=(25, 70, 115, 160))
        self.template = Row(count=4, direction=1, frame_width_px=Span(230., 280.), pitch_px=Span(280., 310.))
        self.source = np.full((1100, 186, 3), 6000, dtype=np.uint16)
        self.source[220:480] = 15000
        self.source[520:780] = 15000
        self.cores = tuple((x-6, x+6) for x in (200, 500, 800))
        self.walls = tuple(Row(material=np.ones((12, 186), dtype=bool)) for _ in self.cores)
        self.blocks = tuple(_rgb_bytes(self.source[a:b]) for a, b in self.cores)
        rail = np.full(6, 55000)
        self.rails = rail, rail+10000, rail[:3], rail[:3]

    def read(self, work, replay=None):
        rows = np.stack([np.median(self.source[:, t-3:t+4].reshape(550, -1, 3), axis=1)
                         for t in self.query.trace_positions_px])
        return measure_profile_width(self.source if replay is None else None, self.source.shape[:2],
            self.query, self.template, self.cores, self.walls, self.blocks, (rows*2).astype(np.uint32),
            (6, 10, 2), self.rails, work, replay)

    def test_shared_wall_but_separate_photos_and_inward_guards(self):
        work = budget()
        result = self.read(work)
        self.assertEqual(len(result.sites), 16)
        self.assertEqual(result.positions, (Span(193.5, 225.5), Span(473.5, 505.5),
                                            Span(493.5, 525.5), Span(773.5, 805.5)))
        self.assertEqual(tuple(p.width_px for p in result.evidence.pairs), (Span(248., 280.),)*2)
        self.assertTrue(all(a.cut < 494 if a.role_index == 3 else a.cut > 506
                            for a in result.sites if a.role_index in (3, 4)))
        replay = budget()
        self.assertEqual(self.read(replay, result), result)
        self.assertEqual(work.steps, replay.steps)
        self.assertIsNone(self.read(budget(sum(s.value_visit_bound for s in work.steps)-1)))
        with self.assertRaises(ValueError):
            replace(result, witnesses=result.witnesses[::-1])
        with self.assertRaises(ValueError):
            replace(result, positions=(Span(193.5, 224.5), *result.positions[1:]))
        with self.assertRaises(ValueError):
            self.read(budget(), replace(result, sites=result.sites[:-1]))
        with self.assertRaises(ValueError):
            self.read(budget(), replace(result, sites=(replace(result.sites[0], cut=222), *result.sites[1:])))
        self.source[220:222] += 1
        with self.assertRaises(ValueError):
            self.read(budget(), result)

    def test_one_wing_or_missing_stock_connection_stops_the_whole_pair(self):
        for t in self.query.trace_positions_px:
            self.source[220:230, t+4] = 6000
        failed = self.read(budget())
        self.assertTrue(failed.sites)
        self.assertFalse(any(s.confirmed for s in failed.sites if s.role_index == 2))
        self.assertIsNone(failed.evidence)
        self.source[220:230] = 15000
        self.walls[0].material[4:6, :90] = False
        self.assertIsNone(self.read(budget()).evidence)

    def test_no_second_try_or_crossing_of_read_ranges(self):
        rows = np.full((26, 3), 6000.)
        rows[12:] = 16000
        self.assertEqual(_first_rise(rows, rows[:4], 3, 5), 12)
        rows[6:9, 0] = 10000
        self.assertIsNone(_first_rise(rows, rows[:4], 3, 5))
        self.template.pitch_px = Span(280., 380.)
        self.assertIsNone(self.read(budget()))
        self.template.pitch_px = Span(280., 310.)
        self.query.trace_positions_px = (25, 33, 115, 160)
        self.assertIsNone(self.read(budget()))
