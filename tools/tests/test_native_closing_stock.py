"""A gap ending inside a scan needs an actual connected component and independent photo order."""

from dataclasses import replace
from types import SimpleNamespace as Row
import unittest

import numpy as np

from x5crop.domain import Box, FiniteInterval, ObservationId
from x5crop.detection.photo_geometry.native_closing_scenes import _probe_pair
from x5crop.detection.photo_geometry.native_closing_stock import PairedStockReference, closing_contact
from x5crop.detection.photo_geometry.native_compartment_work import NativeCompartmentBudget
from x5crop.detection.photo_geometry.native_film_material import paired_stock_color_planes


def budget(visits):
    return NativeCompartmentBudget("source", "lane", available_value_visits=visits,
                                   persistent_input_bytes=0, maximum_temporary_bytes=10**8)


class ClosingStockTest(unittest.TestCase):
    def setUp(self):
        self.query = Row(query_id="local-probe", trace_positions_px=(10, 25, 40, 55, 70, 85, 100))
        self.rgb = np.full((60, 111, 3), 23000, dtype=np.uint16)
        self.rgb[25:30, 10:90] = 2000
        self.planes = paired_stock_color_planes(np.full((1, 3), 2000.))
        self.stock = PairedStockReference((ObservationId("a"), None, ObservationId("b")),
            (((10, 2, 7),), (), ((10, 44, 49),)), "00"*30, self.planes)
        self.rays = tuple((str(i), str(i+1), t, 26, 29) for i, t in enumerate(self.query.trace_positions_px))
        self.bands = (Row(transition_ids=tuple(row[0] for row in self.rays)), Row())
        self.rays += tuple(("aggregate", "end", t, 26, 28) for t in (10, 55, 85))

    def contact(self, replay=None, visits=10**8):
        work = budget(visits)
        values = np.concatenate([self.rgb[a:b, t] for _, _, t, a, b in self.rays])
        read = closing_contact(self.rgb if replay is None else None, self.query, self.rays, self.bands,
                               values, self.stock, 8, work, None if replay is None else Row(gap=Row(closing=replay)))
        return read, work.steps

    def test_cannot_bridge_unseen_stock_or_reuse_a_donor(self):
        measured, steps = self.contact()
        self.assertEqual((measured.trace_extent, measured.missing_trace), ((10, 89), 100))
        self.assertEqual(measured.material_extent, FiniteInterval(24.5, 29.5))
        self.assertEqual(self.contact(measured), (measured, steps))
        self.assertIsNone(self.contact(visits=sum(s.value_visit_bound for s in steps)-1)[0])
        with self.assertRaises(ValueError):
            replace(self.stock, band_ids=("a", None, "a"))
        self.rgb[25:30, 75] = 23000
        self.assertIsNone(self.contact()[0])

    def test_bright_break_open_end_and_original_interiors(self):
        measured, _ = self.contact()
        self.rgb[27, 55] = 23000
        with self.assertRaises(ValueError):
            self.contact(measured)
        self.assertIsNone(self.contact()[0])
        self.rgb[27, 55] = 2000
        self.rgb[25:30, 90:101] = 2000
        self.assertIsNone(self.contact()[0])
        self.rgb[26:29, 100] = 23000
        self.assertIsNone(self.contact()[0])

    def probe(self, rgb, prior=(0., 0.), replay=None, visits=10**9):
        work = budget(visits)
        saved = []
        rails = (np.full(6, 55000), np.full(6, 65535), np.full(3, 50000), np.full(3, 51000))
        pair = _probe_pair(rgb, replay, saved, work, 0, self.query, 1, (0, 100), (10, 100, 55.),
                           (12, 12), prior, {}, set(), (np.asarray(self.planes),)*3, np.full(3, 2500),
                           rails, (12, 24, 3))
        return pair, tuple(saved), work.steps

    def test_separate_cells_replay_and_no_partial_order_at_work_limit(self):
        rgb = np.random.default_rng(23).integers(5000, 45000, (100, 110, 3), dtype=np.uint16)
        rgb[:36] = 2000
        pair, saved, steps = self.probe(rgb)
        a, b = pair[0]
        self.assertNotEqual(a.trace, b.trace)
        self.assertTrue(a.cell.right <= b.cell.left or b.cell.right <= a.cell.left
                        or a.cell.bottom <= b.cell.top or b.cell.bottom <= a.cell.top)
        self.assertEqual(self.probe(None, replay=Row(original_cells=saved)), (pair, saved, steps))
        self.assertIsNone(self.probe(rgb, visits=sum(s.value_visit_bound for s in steps)-1)[0])
        self.assertIsNone(self.probe(rgb, prior=(90., 91.))[0])
        with self.assertRaises(ValueError):
            self.probe(None, replay=Row(original_cells=(saved[0], "0000"+saved[1][4:])))

    def test_flat_photo_colored_patch_cannot_supply_an_order(self):
        self.assertIsNone(self.probe(np.full((100, 110, 3), 18000, dtype=np.uint16))[0])
