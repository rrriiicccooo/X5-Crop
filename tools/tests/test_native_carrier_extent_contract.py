"""Check independent exterior support and complete original carrier protection."""

from dataclasses import replace
import unittest

import numpy as np

from x5crop.domain import FiniteInterval, ObservationId
from x5crop.detection.photo_geometry.model import BoundaryRole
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

    def test_one_verified_margin_preserves_the_opposite_source_limit(self):
        original = observe_carrier_extent(self.pixels, self.plan)
        single = replace(self.plan, measured_sides=(BoundaryRole.BOTTOM,))
        self.pixels[:30] = self.pixels[35, 0]
        observation = observe_carrier_extent(self.pixels, single)
        self.assertEqual(observation.protected_normal_interval_px,
                         FiniteInterval(-.5, original.protected_normal_interval_px.maximum))
        self.assertEqual(observation.bottom, original.bottom)
        self.assertIsNone(observation.top)
        self.assertLess(single.value_visit_bound, self.plan.value_visit_bound)
        validate_carrier_extent(observation, single)
        with self.assertRaisesRegex(ValueError, 'original measured sides'):
            replace(observation, top=original.top)

    def test_distinct_full_edge_responses_in_one_carrier_share_one_protection_limit(self):
        self.pixels[22:35] = (42000, 43000, 41000)
        self.pixels[145:158] = (42000, 43000, 41000)
        proof = observe_carrier_extent(self.pixels, self.plan)
        self.assertIsNotNone(proof)
        self.assertEqual(proof.protected_normal_interval_px, FiniteInterval(17.5, 161.5))
        validate_carrier_extent(proof, self.plan)

    def test_detached_full_edge_response_cannot_explain_the_same_carrier(self):
        self.pixels[22:26] = (42000, 43000, 41000)
        self.assertIsNone(observe_carrier_extent(self.pixels, self.plan))

    def test_original_core_and_connected_bent_continuation_protect_the_full_carrier(self):
        for first, height in ((90, 31), (100, 27), (110, 23)):
            self.pixels[height:35, first:first+10] = (3000, 4500, 6000)
        proof = observe_carrier_extent(self.pixels, self.plan)
        self.assertIsNotNone(proof)
        validate_carrier_extent(proof, self.plan)

        self.pixels[15:145, 99:100] = (62000, 63000, 61000)
        self.pixels[15:145, 109:110] = (62000, 63000, 61000)
        self.pixels[15:145, 90:99] = (62000, 63000, 61000)
        self.assertIsNone(observe_carrier_extent(self.pixels, self.plan))


if __name__ == "__main__":
    unittest.main()
