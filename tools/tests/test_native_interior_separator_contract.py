"""The interior-start refutation requires complete independent stock and scene support."""

from dataclasses import replace
from types import SimpleNamespace
import unittest

import numpy as np

from x5crop.domain import Box, FiniteInterval, ObservationId
from x5crop.detection.photo_geometry.line_observations import PhysicalLineRegion
from x5crop.detection.photo_geometry.model import BoundaryAxis
from x5crop.detection.photo_geometry.native_aperture_terminals import NativeTerminalSceneWitness
from x5crop.detection.photo_geometry.native_compartment_work import NativeCompartmentBudget
from x5crop.detection.photo_geometry.native_interior_separator import (
    InteriorSeparatorPlan, interior_separator_occupied_cells, interior_start_witness,
)


class NativeInteriorSeparatorTest(unittest.TestCase):
    def setUp(self):
        self.left = tuple(NativeTerminalSceneWitness(ObservationId(f"left:{i}"), Box(y, 6, y+1, 7), i)
                          for i, y in enumerate((2, 6, 11)))
        self.right = tuple(NativeTerminalSceneWitness(ObservationId(f"right:{i}"), Box(y, 22, y+1, 23), i)
                           for i, y in enumerate((2, 6, 11)))
        self.conflicting = NativeTerminalSceneWitness(ObservationId("earlier-photo"), Box(6, 15, 8, 17), 1)
        self.plan = InteriorSeparatorPlan(ObservationId("band"), ObservationId("start"),
            PhysicalLineRegion(7., ((19., 0.), (20., 0.))), Box(0, 4, 15, 28), (30, 15),
            (10, 13), (2, 6, 11), 1, 2, (2, 4, 1), (*self.left, self.conflicting, *self.right))
        self.classified = np.zeros((24, 15), dtype=bool)
        self.classified[6:9] = True
        self.core = np.ones((3, 15), dtype=bool)
        self.exterior = (FiniteInterval(9.5, 12.5), None, ())

    def test_actual_photo_excludes_the_raw_start_interval(self):
        witness = interior_start_witness(self.plan, self.core, self.exterior, self.classified)
        self.assertEqual(witness, self.conflicting)
        valid_start = replace(self.plan, start_region=PhysicalLineRegion(7., ((13., 0.), (14., 0.))))
        self.assertIsNone(interior_start_witness(valid_start, self.core, self.exterior, self.classified))

    def test_partial_content_or_missing_rail_supplies_no_refutation(self):
        missing = replace(self.plan, scene_cells=(*self.left[:-1], self.conflicting, *self.right))
        self.assertIsNone(interior_start_witness(missing, self.core, self.exterior, self.classified))
        self.assertIsNone(interior_start_witness(self.plan, self.core, None, self.classified))

    def test_source_read_preflight_requires_a_wholly_earlier_cell(self):
        plan = replace(self.plan, scene_cells=())
        query = SimpleNamespace(boundary_axis=BoundaryAxis.Y, trace_positions_px=plan.original_trace_positions)
        base = (*self.left, *self.right)
        touching = replace(self.conflicting, box=Box(6, 15, 8, 20))
        for cell, admitted in ((touching, False), (self.conflicting, True)):
            with self.subTest(admitted=admitted):
                cells = (*base, cell)
                occupancy = SimpleNamespace(occupied_cell_count=len(cells), observations=tuple(
                    SimpleNamespace(observation_id=witness.content_observation_id, source_cells=(witness.box,))
                    for witness in cells))
                work = NativeCompartmentBudget("source", "lane", available_value_visits=100_000,
                    persistent_input_bytes=0, maximum_temporary_bytes=100_000)
                observed = interior_separator_occupied_cells(plan, query, occupancy, work)
                self.assertEqual(bool(observed), admitted)
                self.assertEqual(bool(work.retained_bytes), admitted)
                self.assertEqual(len(work.steps), 2 if admitted else 1)


if __name__ == "__main__":
    unittest.main()
