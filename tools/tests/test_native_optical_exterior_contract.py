"""The source-bound exterior preserves all unexplained original pixels."""

from dataclasses import replace
import unittest

import numpy as np

from x5crop.domain import FiniteInterval, ObservationId
from x5crop.detection.photo_geometry.model import BoundaryAxis
from x5crop.detection.photo_geometry.native_contact_separator_model import NativeOpticalRailSide
from x5crop.detection.photo_geometry.native_optical_exterior import (
    OpticalExteriorPlan, observe_optical_exterior, optical_frame_protection, validate_optical_exterior,
)


class NativeOpticalExteriorTest(unittest.TestCase):
    def setUp(self):
        self.plan = OpticalExteriorPlan(
            "source", "lane", BoundaryAxis.X, ObservationId("contact"), 180, 640,
            FiniteInterval(320.5, 325.5), FiniteInterval(132, 500), ((120, 520),), (4, 8, 2),
            (NativeOpticalRailSide((42, 42), 40, (50100, 49100, 48100), (50700, 49700, 48700)),
             NativeOpticalRailSide((50, 50), 48, (50100, 49100, 48100), (50700, 49700, 48700))),
            256,
        )
        row, col = np.indices((180, 640))
        shade = ((3 * row + 5 * col) % 201).astype(np.uint16)
        self.source = shade[:, :, None] + np.asarray((50300, 49300, 48300), dtype=np.uint16)
        self.source[42:130, 96:544] = (14000, 12000, 10000)

    def test_variable_exterior_replays_and_keeps_unexplained_original_pixel(self):
        dark_row, trace = 17, 253
        self.source[dark_row, trace] = (10000, 9990, 9810)
        observation = observe_optical_exterior(self.source, self.plan)
        self.assertIsNotNone(observation)
        validate_optical_exterior(observation, self.plan)
        evidence = optical_frame_protection(observation, FiniteInterval(120, 519), 2)
        self.assertEqual(evidence.protected_normal_interval_px, FiniteInterval(14.5, 133.5))
        self.assertIsNone(optical_frame_protection(observation, FiniteInterval(119, 519), 2))
        altered = replace(observation, first_connected_cuts_hex=(
            "f" + observation.first_connected_cuts_hex[0][1:], observation.first_connected_cuts_hex[1],
        ))
        with self.assertRaises(ValueError):
            validate_optical_exterior(altered, self.plan)

    def test_broken_stock_connection_and_other_material_at_tiff_end(self):
        original = self.source.copy()
        self.source[42:130, 160:192] = (50400, 49400, 48400)
        self.assertIsNone(observe_optical_exterior(self.source, self.plan))
        original[63, 12] = (14000, 12000, 10000)
        self.assertIsNone(observe_optical_exterior(original, self.plan))


if __name__ == "__main__":
    unittest.main()
