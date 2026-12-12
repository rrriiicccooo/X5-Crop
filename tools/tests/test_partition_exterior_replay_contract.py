"""Contract checks for exact original-stock partition exterior replay."""

from dataclasses import replace
from types import SimpleNamespace
import unittest

import numpy as np

from x5crop.domain import FiniteInterval, WorkspaceExtent
from x5crop.detection.photo_geometry.native_contact_separator import _exact_exterior_anchor
from x5crop.detection.photo_geometry.native_exterior_cross_support import (
    ExteriorCrossReplay, ExteriorCrossStage,
)
from x5crop.detection.photo_geometry.native_partition_exterior import (
    PartitionExteriorObservation, PartitionExteriorPlan, PartitionExteriorRead,
    PartitionExteriorSide, observe_partition_exterior,
    replay_partition_exterior, validate_partition_exterior_observation,
)


class PartitionExteriorReplayTest(unittest.TestCase):
    def setUp(self):
        self.color = (100, 100, 100)
        self.plan = PartitionExteriorPlan(
            20, (0, 8), FiniteInterval(1, 6), self.color, 2,
            (PartitionExteriorSide(5, ((2, 3),)), PartitionExteriorSide(5, ((2, 3),))),
        )
        self.pixels = np.full((20, 8, 3), self.color, dtype=np.uint16)
        self.pixels[3, 2] = (1, 1, 1)
        self.pixels[16, 2] = (1, 1, 1)

    def test_exact_prefix_and_typed_replay(self):
        observation = observe_partition_exterior(self.pixels, self.plan)
        self.assertIsInstance(observation, PartitionExteriorObservation)
        validate_partition_exterior_observation(observation, self.plan)
        self.assertEqual(replay_partition_exterior(self.plan, observation.original_prefix_lengths_hex), observation)
        stage = ExteriorCrossStage(
            "source", WorkspaceExtent(8, 20), 100000, 1000000, 1,
            (PartitionExteriorRead(1, 1, self.plan, observation),), (1,),
        )
        replay = ExteriorCrossReplay(stage)
        self.assertEqual(replay.observe(1, 1, self.plan), observation)
        replay.finish()

    def test_noncanonical_or_changed_prefix_is_rejected(self):
        observation = observe_partition_exterior(self.pixels, self.plan)
        self.assertIsNotNone(observation)
        with self.assertRaises(ValueError):
            replay_partition_exterior(self.plan, (
                observation.original_prefix_lengths_hex[0].replace("0", "A", 1),
                observation.original_prefix_lengths_hex[1],
            ))
        with self.assertRaises(ValueError):
            replace(observation, protected_normal_interval_px=FiniteInterval(1, 18))

    def test_exact_exterior_stops_outward_of_the_measured_stock(self):
        plan = SimpleNamespace(core_interval=(50, 60), exterior_kernels=(2, 4, 1))
        ray = np.full((20, 3), self.color, dtype=np.uint16)
        ray[4:15] = (90, 90, 90)
        signed = (np.asarray([14]), np.asarray([13]))
        anchor = _exact_exterior_anchor(plan, 2, ray, signed)
        self.assertEqual((anchor.trace_px, anchor.exterior_rgb, anchor.prefix_lengths),
                         (52, self.color, (4, 5)))
        self.assertIsNone(_exact_exterior_anchor(plan, 2, ray, (np.asarray([17]), signed[1])))
        self.assertIsNone(_exact_exterior_anchor(plan, 2, ray, (np.asarray([11]), signed[1])))

if __name__ == "__main__":
    unittest.main()
