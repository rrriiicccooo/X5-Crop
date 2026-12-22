"""Independent interior distances and the exact field of connected scanner rails."""

from dataclasses import replace
from types import SimpleNamespace as Row
import unittest

import numpy as np

from x5crop.domain import Box, FiniteInterval as Span, ObservationId
from x5crop.detection.photo_geometry.native_compartment_work import NativeCompartmentBudget
from x5crop.detection.photo_geometry.native_projected_band import _band, _linked, measure_projected_band
from x5crop.detection.photo_geometry.native_projected_height import _qualify, measure_projected_height
from x5crop.detection.photo_geometry.native_projected_head import ProjectedHeadRead


def budget(visits=10**9):
    return NativeCompartmentBudget("source", "lane", available_value_visits=visits,
                                   persistent_input_bytes=0, maximum_temporary_bytes=10**8)


class ProjectedBandTest(unittest.TestCase):
    def setUp(self):
        self.image = np.full((680, 1400, 3), 60000, dtype=np.uint16)
        self.image[:, 120:-120] = 6000
        self.image[130:510, 144:-144] = 18000
        self.query = Row(query_id="measured", trace_axis_scale_px_per_mm=Span(39., 40.))
        self.template = Row(count=3, direction=1, frame_width_px=Span(420., 445.), frame_height_px=Span(1020., 1140.))
        self.traces = tuple(range(190, 443, 42))
        self.partition = Row(compartments=(None, Row(ordinal=2, source_normal_extent_px=Span(108., 530.)), None))
        side = Row(prefix_depth=120, outward_rgb_minimum=(57000,)*3, outward_rgb_maximum=(61000,)*3)
        self.walls = tuple(Row(first=x, support=Span(x-.5, x+9.5), sides=(side, side),
                               material=np.ones((10, 1400), dtype=bool), original_stock_columns=(120, 1280))
                           for x in (100, 530))
        self.chains = tuple(tuple(Row(cell=Box(y, x, y+5, x+5)) for x in (60, 300, 620)) for y in (500, 700))

    def height(self, work, replay=None):
        plane = np.column_stack((np.eye(3), np.full(3, -6500.)))
        low = np.array([55000]*3+[-2000]*3)
        high = np.array([63000]*3+[2000]*3)
        return measure_projected_height(None if replay else self.image, self.image.shape[:2], self.query,
            self.template, self.traces, self.partition, self.walls, (plane,)*3, np.full(3, 6500),
            (low, high), work, 8192, replay)

    def band(self, height, work, replay=None):
        return measure_projected_band(None if replay else self.image, self.image.shape[:2], self.query,
                                     self.walls, self.chains, height, work, replay)

    def test_one_sided_inner_pixels_keep_the_physical_ceiling_and_replay(self):
        work = budget()
        h = self.height(work)
        self.assertEqual(h.physical_ordinal, 2)
        self.assertGreater(h.measured_height_px.minimum, 1070)
        self.assertLess(h.measured_height_px.minimum, 1086)
        self.assertEqual(h.measured_height_px.maximum, self.template.frame_height_px.maximum)
        self.assertIsNone(h.rim.measured_height_px)
        self.assertEqual(self.height(budget(), h), h)
        steps = sum(s.value_visit_bound for s in work.steps)
        self.assertIsNone(self.height(budget(steps-1)).measured_height_px)
        self.assertIsNone(self.height(budget(0)))
        # A single bad inner pixel cannot move the same read to a later patch.
        c = next(c for c in h.chords[0] if c.trace == self.traces[1])
        self.image[c.trace, c.top_depth-1] = 6000
        marked = self.height(budget())
        self.assertIsNone(next(v.top_depth for v in marked.chords[0] if v.trace == c.trace))
        self.assertEqual(self.height(budget(), marked), marked)

    def test_no_use_of_supplemental_rays_alone_or_a_favourable_subset(self):
        measured = self.height(budget())
        row = measured.chords[0]
        def qualify(items):
            return _qualify(measured.rim, (items,), "measured", 1400, self.template.frame_height_px, 2)
        self.assertIsNone(qualify(tuple(replace(c, top_depth=None) if c.trace in self.traces else c
                                        for c in row)).measured_height_px)
        self.assertIsNone(qualify((replace(row[0], top_depth=1), *row[1:])).measured_height_px)
        with self.assertRaises(ValueError):
            replace(measured, chords=(row[:-1],))
        with self.assertRaises(ValueError):
            replace(measured, observation_ids=(measured.observation_ids[0],)*2)

    def test_rail_extent_replay_guard_and_budget(self):
        h = self.height(budget())
        work = budget()
        scan = self.band(h, work)
        self.assertEqual(scan.columns, (0, 680))
        self.assertEqual(scan.transverse, Span(117.5, 1281.5))
        self.assertEqual(self.band(h, budget(), scan), scan)
        self.assertIsNone(self.band(h, budget(sum(s.value_visit_bound for s in work.steps)-1)))
        self.assertIsNone(self.band(None, budget()))
        self.image[180, 117] = 0
        self.assertEqual(self.band(h, budget()).transverse.minimum, 114.5)
        self.image[180, 117] = 60000
        self.image[19] = 60000
        self.assertEqual(self.band(h, budget()).columns, (20, 680))
        self.image[230] = 60000
        self.assertIsNone(self.band(h, budget()).columns)

    def test_only_shared_unextended_stock_can_bond_both_sides(self):
        h = self.height(budget())
        self.walls[0].material[:, 120:130] = False
        self.assertIsNone(self.band(h, budget()).columns)
        a = np.array([True, True, True, False, False])
        self.assertFalse(_linked(((a,), (a[::-1],)), 2))
        self.assertTrue(_linked(((a,), (a,)), 2))
        self.assertIsNone(_band(((10, 20, 120), (20, 30, 120)), 1400, 2, Span(1080, 1140)))
        self.assertIsNone(_band(((10, 20, 120), (11, 30, 120)), 1400, 2, Span(1020, 1140)))
        self.assertIsNone(_band(((10, 20, 120), (11, 30, 120)), 1400, 2, Span(1080, 1170)))

    def test_leading_cut_needs_both_original_contacts_in_verified_columns(self):
        self.query.boundary_axis_scale_px_per_mm = Span(39., 40.)
        self.query.trace_positions_px = tuple(range(180, 1250, 50))
        orders = tuple(tuple(ObservationId(f"cell:{i}:{k}") for k in range(3)) for i in range(2))
        head = ProjectedHeadRead((5, 50), (26, 50), "0000", (0,), orders)
        wall = Row(first=26, support=Span(25.5, 49.5), material=np.ones((24, 1400), dtype=bool),
                   original_stock_columns=(120, 1280))
        h = self.height(budget())

        def read():
            return measure_projected_band(self.image, self.image.shape[:2], self.query, self.walls, self.chains,
                                          h, budget(), None, head_reader=lambda *args, **kwargs: (head, wall))

        self.assertEqual(read().head.cut_indices, (0,))
        wall.material[:, 120:130] = False
        failed = read()
        self.assertEqual(failed.columns, (0, 680))
        self.assertEqual(failed.head.cut_indices, ())
        wall.material[:] = True
        self.image[38] = 60000
        self.assertEqual(read().head.cut_indices, ())
        with self.assertRaises(ValueError):
            replace(head, orders=(orders[0], orders[0]))
