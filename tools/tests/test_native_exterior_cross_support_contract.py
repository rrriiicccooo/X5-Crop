"""Exercise the exterior connection and dense source obligations."""

from dataclasses import replace
import unittest

import numpy as np

from x5crop.domain import FiniteInterval, ObservationId
from x5crop.detection.photo_geometry.native_exterior_cross_support import (
    ExteriorCrossAnchor,
    ExteriorCrossPlan,
    observe_exterior_cross,
    validate_exterior_cross_observation,
)


class NativeExteriorCrossSupportTest(unittest.TestCase):
    def setUp(self):
        self.pixels = np.full((180, 120, 3), (21000, 24000, 19000), dtype=np.uint16)
        self.pixels[75:] = (3000, 5000, 4000)
        boundary = ObservationId("native-bottom:1")
        anchors = tuple(ExteriorCrossAnchor(boundary, trace, FiniteInterval(35, 40), region)
                        for trace,region in ((85,0),(105,2)))
        self.plan = ExteriorCrossPlan(FiniteInterval(0,59),(0,120),(20,180),10,6,130,anchors)

    def test_transition_must_replay_its_outer_and_dense_samples(self):
        observation = observe_exterior_cross(self.pixels,self.plan)
        self.assertIsNotNone(observation)
        validate_exterior_cross_observation(observation,self.plan)
        self.assertGreater(observation.outer_limit_px,75)
        invalid = replace(observation,dense_signed_witnesses=observation.dense_signed_witnesses[:-1])
        with self.assertRaisesRegex(ValueError,"original source column"):
            validate_exterior_cross_observation(invalid,self.plan)

    def test_disconnected_or_contradicted_exterior_keeps_original_protection(self):
        self.pixels[:75,60:80] = self.pixels[75:,60:80][0]
        self.assertIsNone(observe_exterior_cross(self.pixels,self.plan))
        self.pixels[:75,60:80] = (21000,24000,19000)
        self.pixels[105:113,10:30] = (12000,15000,14000)
        self.assertIsNone(observe_exterior_cross(self.pixels,self.plan))

    def test_native_connected_feature_can_be_smaller_than_a_median_tile(self):
        self.pixels[108, 21] = (12000, 15000, 14000)
        observation = observe_exterior_cross(self.pixels, self.plan)
        self.assertIsNotNone(observation)
        validate_exterior_cross_observation(observation, self.plan)
        self.pixels[109, 22] = (12000, 15000, 14000)
        self.assertIsNone(observe_exterior_cross(self.pixels, self.plan))

    def test_complete_rail_accounts_for_every_outward_pixel_and_every_bridge_column(self):
        plan = replace(self.plan, complete_rail=True)
        self.pixels[108:110, 21:23] = (12000, 15000, 14000)
        observation = observe_exterior_cross(self.pixels, plan)
        self.assertIsNotNone(observation)
        self.assertGreaterEqual(observation.outer_limit_px, 109.5)
        self.assertEqual(len(observation.dense_signed_witnesses), 110)
        validate_exterior_cross_observation(observation, plan)

        shortened = replace(observation, outward_prefix_rows=observation.outward_prefix_rows - 1)
        with self.assertRaisesRegex(ValueError, "native feature outside its protection"):
            validate_exterior_cross_observation(shortened, plan)

        self.pixels[:75, 66] = self.pixels[75, 66]
        self.assertIsNone(observe_exterior_cross(self.pixels, plan))


if __name__ == "__main__":
    unittest.main()
