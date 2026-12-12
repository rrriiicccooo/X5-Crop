"""The interior-start refutation requires complete independent stock and scene support."""

from dataclasses import replace
import unittest

import numpy as np

from x5crop.domain import Box, FiniteInterval, ObservationId
from x5crop.detection.photo_geometry.line_observations import PhysicalLineRegion
from x5crop.detection.photo_geometry.native_aperture_terminals import NativeTerminalSceneWitness
from x5crop.detection.photo_geometry.native_interior_separator import InteriorSeparatorPlan, interior_start_witness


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


if __name__ == "__main__":
    unittest.main()
