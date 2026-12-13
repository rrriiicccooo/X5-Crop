"""A measured exterior can certify content, never a new crop boundary."""

from dataclasses import replace
import unittest

import numpy as np

from x5crop.domain import Box, FiniteInterval, ObservationId
from x5crop.detection.photo_geometry.model import BoundaryRole
from x5crop.detection.photo_geometry.native_compartment_work import NativeCompartmentBudget
from x5crop.detection.photo_geometry.native_divider_terminal_scene import _read_terminal
from x5crop.detection.photo_geometry.native_photo_exterior_front import (
    PhotoExteriorCell, PhotoExteriorPlan, PhotoExteriorRay,
)


class DividerTerminalSceneTest(unittest.TestCase):
    def setUp(self):
        self.pixels = np.full((30, 72, 3), (15000, 18000, 17000), dtype=np.uint16)
        self.pixels[:10] = (65400, 64000, 61000)
        self.upper = np.array([1000, 1000, 1000])
        rays = tuple(PhotoExteriorRay(ObservationId(f'edge:{t}'), t, FiniteInterval(8.5, 11.5))
                     for t in (6, 18, 31, 44, 57, 68))
        cells = tuple(PhotoExteriorCell(ObservationId(f'content:{i}'), Box(x, 17, x+4, 21), i)
                      for i, x in enumerate((9, 34, 61)))
        self.plan = PhotoExteriorPlan('source', 'lane', ObservationId('edge'), BoundaryRole.START,
            'trace', 150, Box(0, 0, 72, 30), 1, 2, 5, rays, cells)

    def measure(self, plan, pixels, saved, *, visits=10**7):
        budget = NativeCompartmentBudget('source', 'lane', available_value_visits=visits,
            persistent_input_bytes=0, maximum_temporary_bytes=10**7)
        return _read_terminal(plan, pixels, self.upper, saved, budget, 0)

    def read(self):
        return self.measure(self.plan, self.pixels, None)

    def test_unpaid_dense_read_does_not_assign_content(self):
        read = self.measure(self.plan, self.pixels, None, visits=0)
        self.assertFalse(read.confirmed)
        self.assertIsNone(read.scene_hex)

    def test_exterior_and_stock_free_cells_replay_without_reinterpreting_the_edge(self):
        read = self.read()
        self.assertEqual(read.confirmed, self.plan.occupied_cells)
        self.assertEqual(self.measure(self.plan, None, read), read)
        with self.assertRaises(ValueError):
            self.measure(replace(self.plan, query_id='different'), None, read)
        altered = replace(read, scene_hex='0' * len(read.scene_hex))
        self.assertFalse(self.measure(self.plan, None, altered).confirmed)

    def test_a_stock_break_or_foreign_content_parent_keeps_the_terminal_unproved(self):
        self.pixels[10:, 29] = 900
        self.assertFalse(self.read().confirmed)
        self.pixels[10:, 29] = 17000
        first, second, third = self.plan.occupied_cells
        self.plan = replace(self.plan, occupied_cells=(first, second, replace(third,
            content_observation_id=first.content_observation_id)))
        self.assertFalse(self.read().confirmed)

    def test_interior_stock_only_dim_exterior_and_a_displaced_ray_are_not_photo_evidence(self):
        original = self.pixels.copy()
        self.pixels[10:] = 900
        self.assertFalse(self.read().confirmed)
        self.pixels[:] = original
        self.pixels[:10] = 48000
        self.assertFalse(self.read().confirmed)
        self.pixels[:] = original
        self.pixels[10:14, 6] = self.pixels[0, 6]
        self.assertFalse(self.read().confirmed)
