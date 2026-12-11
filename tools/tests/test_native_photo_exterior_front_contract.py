"""An enclosing front needs original connected exterior and occupied photo evidence."""

from dataclasses import replace
from types import SimpleNamespace
import unittest

import numpy as np

from x5crop.domain import Box, FiniteInterval, ObservationId
from x5crop.detection.photo_geometry.model import BoundaryRole
from x5crop.detection.photo_geometry.native_photo_exterior_front import (
    PhotoExteriorCell, PhotoExteriorPlan, PhotoExteriorRay, measured_exterior_witness,
    observe_photo_exterior, replay_photo_exterior_read,
)
from x5crop.detection.photo_geometry.native_photo_material_membership import _pack, _unpack


class NativePhotoExteriorFrontTest(unittest.TestCase):
    def setUp(self):
        self.pixels = np.full((90, 84, 3), (62000, 63000, 61000), dtype=np.uint16)
        self.pixels[30:] = (12000, 13000, 14000)
        interval = FiniteInterval(29.5, 30.5)
        traces = (10, 36, 66)
        rays = tuple(PhotoExteriorRay(ObservationId(f'front-{trace}'), trace, interval) for trace in traces)
        cells = tuple(PhotoExteriorCell(ObservationId(f'scene-{index}'),
            Box(trace-3, 50, trace+3, 62), index) for index, trace in enumerate(traces))
        self.plan = PhotoExteriorPlan('source', 'scope', ObservationId('front-edge'), BoundaryRole.TOP,
            'top-query', 90, Box(0, 0, 84, 70), 4, 4, 6, rays, cells)

    def test_replay_requires_the_original_connected_front(self):
        read, _ = observe_photo_exterior(self.pixels, self.plan)
        self.assertIsNotNone(read.front)
        self.assertEqual(read.front.fronts, (FiniteInterval(29.5, 29.5),) * 3)
        self.assertEqual(replay_photo_exterior_read(read, self.plan)[0], read)

        shape = self.plan.read_box.height, self.plan.read_box.width
        disconnected = _unpack(read.classified_exterior_mask_hex, shape)
        disconnected[0] = False
        with self.assertRaisesRegex(ValueError, 'original front or connected scene'):
            replay_photo_exterior_read(replace(read, classified_exterior_mask_hex=_pack(disconnected)), self.plan)
        with self.assertRaisesRegex(ValueError, 'original front or connected scene'):
            replay_photo_exterior_read(replace(read, front=None), self.plan)

    def test_an_outside_response_cannot_discard_possible_material(self):
        identity = ObservationId('alternative-peak')
        alternative = SimpleNamespace(role=BoundaryRole.TOP, observation_id=ObservationId('alternative-edge'),
                                      transition_ids=(identity,))
        point = SimpleNamespace(query_id=self.plan.query_id, transition_id=identity, trace_coordinate_px=36, peak_source=(),
                                physical_position_interval_px=FiniteInterval(14.5, 15.5))
        self.pixels[14:17, 35:38] = (12000, 13000, 14000)
        _, exterior = observe_photo_exterior(self.pixels, self.plan)
        self.assertEqual(measured_exterior_witness(self.plan, alternative, (point,), exterior), identity)

        self.pixels[12:19, 35:38] = (12000, 13000, 14000)
        _, exterior = observe_photo_exterior(self.pixels, self.plan)
        self.assertIsNone(measured_exterior_witness(self.plan, alternative, (point,), exterior))

    def test_unseparated_rgb_preserves_a_negative_read(self):
        self.pixels[:] = self.pixels[0, 0]
        read, exterior = observe_photo_exterior(self.pixels, self.plan)
        self.assertIsNone(exterior)
        self.assertTrue(read.rgb_profiles)
        self.assertIsNone(read.classified_exterior_mask_hex)
        self.assertEqual(replay_photo_exterior_read(read, self.plan), (read, None))


if __name__ == '__main__':
    unittest.main()
