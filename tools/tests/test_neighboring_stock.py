from dataclasses import replace
from types import SimpleNamespace as NS
import unittest

from x5crop.domain import Box, FiniteInterval, ObservationId, PositiveInterval
from x5crop.detection.photo_geometry.native_contact_separator_model import NativeOpticalRailSide
from x5crop.detection.photo_geometry.native_compartment_work import NativeCompartmentBudget
from x5crop.detection.photo_geometry.native_guarded_scene_rays import GuardedSceneRay
from x5crop.detection.photo_geometry.native_neighboring_stock import (
    NeighboringStockRead, StockRailAnchor, _scene_windows, _two_chains, neighboring_stock_plan,
)


class NeighboringStockTest(unittest.TestCase):
    runs = ((130, 150), (265, 285), (295, 315))
    windows = ((10, 138, 142), (30, 138, 142))
    width = PositiveInterval(100., 110.)

    def plan(self, runs=runs, windows=windows, count=3, direction=1, visits=10**6, height=60):
        work = NativeCompartmentBudget('source', 'lane', available_value_visits=visits,
            persistent_input_bytes=0, maximum_temporary_bytes=10**6)
        template = NS(count=count, direction=direction, frame_width_px=self.width)
        return neighboring_stock_plan(runs, windows, template, (500, height), 4, 1, 37, work)

    def test_later_core_has_to_leave_room_for_a_whole_cell_before_it(self):
        plan = self.plan()
        self.assertEqual(plan.selected, (0, 1))
        self.assertEqual(plan.cores, ((135, 145), (270, 280), (300, 310)))
        self.assertEqual(tuple(_scene_windows(plan, self.width, 37, 500, 2)),
                         ((27, 62), (147, 182), (282, 298)))
        self.assertEqual(plan.assemble(('first', 'second'), ('later',)), ('first', 'second', 'later'))
        with self.assertRaises(ValueError):
            plan.assemble(('first', 'second'), ())
        with self.assertRaises(ValueError):
            replace(plan, selected=(0, 2))

    def test_no_changing_count_donor_or_direction_to_select_a_wall(self):
        self.assertIsNone(self.plan(count=4))
        self.assertIsNone(self.plan(direction=-1))
        self.assertIsNone(self.plan(visits=1))
        self.assertIsNone(self.plan(windows=((10, 300, 304),)))
        self.assertIsNone(self.plan(windows=((10, 138, 142), (30, 300, 304))))
        self.assertIsNone(self.plan(height=900))  # Tilt could accommodate a whole photo.
        self.assertIsNone(self.plan(runs=((130, 150), (160, 180), (295, 315))))
        self.assertIsNone(self.plan(runs=(*self.runs[:2], (340, 360))))
        self.assertIsNone(self.plan(runs=(*self.runs[:2], (275, 279))))

    def test_two_successive_doublets_retain_both_competitors_in_source_order(self):
        plan = self.plan(runs=(*self.runs, (399, 419), (427, 447)), count=4)
        self.assertEqual(plan.selected, (0, 1, 3))
        self.assertEqual(plan.assemble(('a', 'b', 'd'), ('c', 'e')), tuple('abcde'))
        self.assertEqual(tuple(_scene_windows(plan, self.width, 37, 500, 2))[-2:],
                         ((282, 298), (416, 430)))

    def test_angular_projection_distinct_cells_and_independent_parents_are_required(self):
        rays = tuple(GuardedSceneRay(i, x, ObservationId(f'cell:{i}:{x}'),
            Box(x-2, y, x+2, y+6), k, '00'*36, True)
            for i, y in enumerate((38, 167, 291), 1) for k, x in enumerate((14, 42)))

        def chains(items):
            return _two_chains(items, 3, self.width, 60, 2)

        valid = chains(rays)
        self.assertEqual(len(valid), 2)
        side = NativeOpticalRailSide((12, 14), 10, (50,)*3, (100,)*3)
        anchors = tuple(StockRailAnchor(FiniteInterval(low, high-1), (side, side)) for low, high in self.plan().cores)
        read = NeighboringStockRead(self.plan(), ('00',), ('00',)*6, valid, anchors, (4, 8, 1))
        with self.assertRaises(ValueError):
            replace(read, anchors=anchors[:-1])
        with self.assertRaises(ValueError):
            replace(read, anchors=anchors[::-1])
        with self.assertRaises(ValueError):
            replace(read, chains=valid[:1])
        with self.assertRaises(ValueError):
            replace(read, chains=(valid[0], valid[0]))
        with self.assertRaises(ValueError):
            replace(read, other_rgb_hex=())
        self.assertFalse(chains(rays[:-1]))
        for changed in (replace(rays[-1], scene_parent_id=rays[-2].scene_parent_id),
                        replace(rays[-1], cell=rays[-2].cell, trace=rays[-2].trace),
                        replace(rays[-1], separate_from_stock=False),
                        replace(rays[-1], cell=Box(40, 288, 44, 294))):
            with self.subTest(changed=changed):
                self.assertFalse(chains((*rays[:-1], changed)))
