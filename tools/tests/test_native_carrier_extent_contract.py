"""Check independent exterior support and complete original carrier protection."""

from dataclasses import replace
import unittest

import numpy as np

from x5crop.domain import FiniteInterval, ObservationId
from x5crop.detection.photo_geometry.native_carrier_extent import (
    CarrierExteriorPlan, CarrierSidePlan, observe_carrier_extent, validate_carrier_extent,
)


class NativeCarrierExtentTest(unittest.TestCase):
    def setUp(self):
        self.pixels = np.full((180, 120, 3), (62000, 63000, 61000), dtype=np.uint16)
        self.pixels[35:145] = (3000, 4500, 6000)
        self.pixels[45:135, 20:87] = (21000, 23500, 25000)
        top = CarrierSidePlan("top-query", FiniteInterval(20, 60), 75, 15, 4)
        bottom = replace(top, query_id="bottom-query")
        self.plan = CarrierExteriorPlan(180, (0, 120), FiniteInterval(10, 85), 10, (2, 4, 6, 8),
            ((ObservationId("registered-end"), 10),), top, bottom)

    def test_both_margins_replay_and_keep_material_within_the_original_photo(self):
        original = observe_carrier_extent(self.pixels, self.plan)
        self.assertIsNotNone(original)
        validate_carrier_extent(original, self.plan)
        self.pixels[21:23, 45:51] = (22000, 22000, 22000)
        extended = observe_carrier_extent(self.pixels, self.plan)
        self.assertIsNotNone(extended)
        validate_carrier_extent(extended, self.plan)
        self.assertLess(extended.protected_normal_interval_px.minimum,
                        original.protected_normal_interval_px.minimum)
        with self.assertRaisesRegex(ValueError, "connected native material"):
            validate_carrier_extent(replace(extended, top=replace(extended.top, first_material_row_px=35)), self.plan)

    def test_a_ribbon_must_connect_to_the_measured_exterior_of_the_photo(self):
        self.pixels[125:145, 99:] = (62000, 63000, 61000)
        self.assertIsNone(observe_carrier_extent(self.pixels, self.plan))


if __name__ == "__main__":
    unittest.main()
