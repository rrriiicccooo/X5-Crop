"""Independent scan, paired separators and width propagation counterexamples."""

from dataclasses import replace
from types import SimpleNamespace as Row
import unittest

import numpy as np

from x5crop.domain import FiniteInterval as Span, ObservationId as Id
from x5crop.detection.photo_geometry.model import NATIVE_CODE
from x5crop.detection.photo_geometry.native_interior_pair_conflict import InteriorGapConflict
from x5crop.detection.photo_geometry.native_interior_scan import measure_interior_scan
from x5crop.detection.photo_geometry.native_opposite_stock_rim import _opposite
from x5crop.detection.photo_geometry.template_frame_width import _unbound_grid_projection


class WholeScanTest(unittest.TestCase):
    def setUp(self):
        self.data = np.full((1100, 300, 3), 65535, dtype=np.uint16)
        self.data[90:1010, 72:228] = 2000
        self.query = Row(boundary_axis_scale_px_per_mm=Span.exact(84.), trace_positions_px=tuple(range(90, 220, 10)))
        self.template = Row(frame_width_px=Span(175., 225.))
        rails = (Row(prefix_depth=68, outward_rgb_maximum=(65535,)*3, outer_depths=(72, 76)),)*2
        self.walls = tuple(Row(support=Span(x-.5, x+40-.5), sides=rails) for x in (290, 530, 770))
        self.scene = Row(unassigned=(), compartments=tuple(
            Row(ordinal=i, witness_indices=(i,), source_normal_extent_px=Span(a-.5, b-.5))
            for i, (a, b) in enumerate(((0, 305), (320, 545), (560, 785), (800, 1100)), 1)))

    def read(self, saved=None, budget=3, *, transverse=False):
        def reserve(*args, **kwargs):
            nonlocal budget
            budget -= 1
            return budget >= 0
        return measure_interior_scan(self.data if saved is None else None, self.data.shape[:2], self.query,
            self.template, self.walls, self.scene,
            Row(reserve=reserve, remaining_visits=10**8, remaining_bytes=10**8), saved, transverse=transverse)

    def test_visible_height_is_local_but_a_full_stock_wall_is_protected_twice(self):
        for i, wall in enumerate(self.walls):
            wall.first = 290+240*i
            wall.material = np.ones((40, 300), dtype=bool)
        self.data[110, 52, 2] = 2500
        self.data[970, 246, 0] = 2500
        read = self.read(transverse=True)
        self.assertEqual(self.read(read, transverse=True), read)
        self.assertFalse(read.grid_limits)
        first, second, third, last = read.frame_extents
        self.assertEqual(first[1], Span(51.5-read.guard, 227.5+read.guard))
        self.assertEqual(last[1], Span(71.5-read.guard, 246.5+read.guard))
        self.assertEqual(second[0].maximum, self.walls[1].support.maximum)
        self.assertEqual(third[0].minimum, self.walls[1].support.minimum)
        self.assertFalse(self.read(budget=1, transverse=True).frame_extents)
        self.walls[1].support = Span(545., 551.)
        self.data[533, 0:50] = 1000
        self.assertFalse(self.read(transverse=True).frame_extents)

    def test_one_ray_without_a_full_film_run_blocks_the_scan(self):
        for i, wall in enumerate(self.walls):
            wall.first = 290+240*i
            wall.material = np.ones((40, 300), dtype=bool)
        self.data[90:102, 90] = (65000, 65535, 65535)
        self.assertTrue(self.read(transverse=True).frame_extents)
        self.data[115, 90, 1] = 65535
        self.assertFalse(self.read(transverse=True).frame_extents)

    def test_first_departure_in_any_channel_is_protected_even_between_rays(self):
        scan = self.read()
        self.assertEqual(scan, self.read(scan))
        self.assertEqual(len(scan.sections), 4)
        self.assertEqual(self.read(budget=2), replace(scan, sections=()))
        self.assertEqual(scan.grid_limits[0].minimum, 89.5-scan.guard)
        self.assertEqual(scan.grid_limits[-1].maximum, 1009.5+scan.guard)
        self.data[400, 52, 2] = 65535-NATIVE_CODE-1
        self.assertEqual(self.read().transverse.minimum, 51.5-scan.guard)
        self.assertEqual(self.read().sections[1].material.minimum, 51.5-scan.guard)
        self.assertEqual(self.read().sections[-1], scan.sections[-1])
        self.data[310, 14, 0] = 0
        self.assertFalse(self.read().grid_limits)

    def test_unpaid_or_missing_ray_does_not_infer_a_terminal_from_the_others(self):
        self.assertIsNone(self.read(budget=0))
        self.assertFalse(self.read(budget=1).grid_limits)
        original = self.read()
        with self.assertRaises(ValueError):
            self.read(replace(original, terminal_rgb_hex=original.terminal_rgb_hex[12:]))
        self.data[:230, 150] = 65535
        self.assertFalse(self.read().grid_limits)
        self.scene.unassigned = (1,)
        self.assertIsNone(self.read())

    def test_rail_fringe_needs_a_connected_saturated_exterior(self):
        self.data[780:800, :105] = 65535
        self.assertFalse(self.read().grid_limits)
        self.data[780:800, :105] = 2000
        self.assertFalse(self.read().grid_limits)

    def test_unbound_prediction_keeps_walls_and_never_moves_its_representative(self):
        grid = Row(optical_compartment_limits=(Span(30., 85.), Span(90., 135.)), paired_advance=None)
        combined = Span(83., 155.)
        self.assertEqual(_unbound_grid_projection(grid, 3, combined, 125.), Span(90., 135.))
        self.assertEqual(_unbound_grid_projection(None, 3, combined, 125.), combined)
        for position, predicted in ((86., combined), (160., Span(150., 170.))):
            with self.assertRaises(ValueError):
                _unbound_grid_projection(grid, 3, predicted, position)


class OppositeContactTest(unittest.TestCase):
    def test_optical_wall_requires_a_connected_stock_path_and_each_region(self):
        traces = tuple(range(5, 95, 10))
        colors = np.full((len(traces), 19, 3), 1000.)
        colors[:, :9] = 25000.

        def read(data, high=False):
            return _opposite(data, traces, 200, high, 13, np.array([[1., 0., 0., -1100.]]),
                np.full(3, 60000.), 2, 5, 2, 4, 45., Span(95., 105.) if high else Span(295., 305.), Id("far"))

        self.assertEqual(read(colors).position, Span(189.5, 209.5))
        self.assertEqual(read(colors[:, ::-1], True).position, Span(189.5, 209.5))
        colors[0, 14] = 25000.
        self.assertIsNone(read(colors))
        colors[0, 14] = 1000.
        colors[:3, :9, 1:] = 1000.
        self.assertIsNone(read(colors))

    def test_a_shared_edge_that_might_reach_the_far_face_is_not_refuted(self):
        refutation = InteriorGapConflict(2, Id("edge"), Id("relation"), True, Id("far"), Id("near"),
            Span(195., 205.), Span(100., 135.), Span(90., 160.), 10)
        for change in (dict(shared=Span(90., 185.)), dict(inner=Span(100., 175.)), dict(shared_id=Id("far"))):
            with self.subTest(change=change), self.assertRaises(ValueError):
                replace(refutation, **change)
