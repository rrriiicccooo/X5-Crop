from dataclasses import replace
from types import SimpleNamespace
import unittest

import numpy as np

from x5crop.domain import Box, FiniteInterval, ObservationId
from x5crop.detection.photo_geometry.model import BoundaryAxis, BoundaryRole
from x5crop.detection.photo_geometry.native_aperture_terminals import NativeTerminalSceneWitness
from x5crop.detection.photo_geometry.native_contact_photo_span import PhotoSpanFace
from x5crop.detection.photo_geometry.native_terminal_stock_faces import (
    TerminalStockFacePlan, terminal_median_rows, terminal_stock_reference_radii,
    terminal_stock_scene_contacts, terminal_stock_suffix_reaches_outer_face,
)


class NarrowTerminalStockTest(unittest.TestCase):
    def setUp(self):
        self.traces = (1, 4, 7, 10)
        self.rgb = np.full((160, 12, 3), 61000, dtype=np.uint16)
        self.rgb[70:82] = 900
        self.exterior = np.all(self.rgb == 61000, axis=2)
        self.stock = ~self.exterior

        def face(position, sign, traces):
            return PhotoSpanFace(ObservationId(f'edge:{position}'), sign, tuple(
                SimpleNamespace(trace_px=x, position_px=FiniteInterval.exact(position - .5))
                for x in traces))

        scenes = tuple(NativeTerminalSceneWitness(ObservationId(f'scene:{i}'), Box(x-1, 20, x+2, 26), i)
                       for i, x in enumerate(self.traces[:-1]))
        self.plan = TerminalStockFacePlan('field', 'query', 'lane', (160, 12), BoundaryAxis.X, 1,
            BoundaryRole.END, ObservationId('band'), face(70, -1, self.traces[:-1]), face(82, 1, self.traces),
            True, (0, 160), Box(0, 0, 12, 160), 3, 4, 16, scenes, narrow_band=True)

    def _contacts(self):
        rows = terminal_median_rows(self.plan)
        median = np.median(self.rgb[rows].reshape(-1, 4, 3, 3), axis=2)
        return terminal_stock_scene_contacts(self.plan, median, self.stock, self.exterior)

    def test_core_is_only_used_inside_a_measured_narrow_band(self):
        rays = self.rgb[:, self.traces].transpose(1, 0, 2)
        self.assertEqual(terminal_stock_reference_radii(self.plan), (0,))
        self.assertTrue(terminal_stock_suffix_reaches_outer_face(self.plan, rays, 64))
        self.assertFalse(terminal_stock_suffix_reaches_outer_face(replace(self.plan, narrow_band=False), rays, 64))
        rays[3, -2, 0] -= 1
        self.assertFalse(terminal_stock_suffix_reaches_outer_face(self.plan, rays, 64))

    def test_a_missing_outer_ray_or_split_paired_stock_prevents_attachment(self):
        self.assertLess(terminal_median_rows(self.plan).stop, self.rgb.shape[0])
        self.assertIsNotNone(self._contacts())
        self.stock[:, 9:] = False
        self.assertIsNone(self._contacts())
        self.stock = ~self.exterior
        self.stock[:, 5] = False
        self.assertIsNone(self._contacts())

    def test_all_longitudinal_trace_regions_and_the_exact_exterior_are_required(self):
        self.plan = replace(self.plan, scene_cells=self.plan.scene_cells[:-1])
        self.assertIsNone(self._contacts())
        self.setUp()
        self.exterior[-7, 3] = False
        self.assertIsNone(self._contacts())
