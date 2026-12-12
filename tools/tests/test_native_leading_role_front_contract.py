"""The conflicting original peak must lie inside the same measured photo."""

from dataclasses import replace
import unittest

import numpy as np

from x5crop.domain import Box, FiniteInterval, ObservationId
from x5crop.detection.photo_geometry.native_aperture_terminals import NativeTerminalSceneWitness
from x5crop.detection.photo_geometry.native_contact_photo_span import PhotoSpanFace
from x5crop.detection.photo_geometry.native_leading_role_front import (
    LeadingFrontPlan, _refutes_original_start, _signed_face,
)
from x5crop.detection.photo_geometry.native_stock_front_model import StockFrontRay


class NativeLeadingRoleFrontTest(unittest.TestCase):
    def test_an_opposite_peak_requires_all_rays_and_the_same_original_scene(self):
        box = Box(0, 0, 96, 95)
        pixels = np.full((box.height, box.width, 3), (33000, 39000, 41000), dtype=np.uint16)
        pixels[:40] = (2400, 4300, 3700)
        rays = tuple(StockFrontRay(ObservationId(f'positive:{x}'), x, FiniteInterval(37.5, 42.5))
                     for x in (12, 44, 76))
        opposite = StockFrontRay(ObservationId('opposite'), 76, FiniteInterval(52.5, 53.5))
        plan = LeadingFrontPlan(box, 8, 2, 4, PhotoSpanFace(ObservationId('front'), 1, rays),
                                ObservationId('conflicting'), opposite)
        witnesses = tuple(NativeTerminalSceneWitness(ObservationId(f'scene:{x}'), Box(x, 60, x + 4, 65), region)
                          for region, x in enumerate((12, 44, 76)))
        medians = np.median(pixels.reshape(box.height, plan.tile_count, plan.stride, 3), axis=2)
        material = np.all(pixels == pixels[0, 0], axis=2)
        signed = _signed_face(plan, medians)
        self.assertIsNotNone(signed)
        self.assertTrue(_refutes_original_start(plan, signed, material, witnesses))

        separated = material.copy()
        separated[47:58, 73:80] = True
        separated[53, 76] = False
        self.assertFalse(_refutes_original_start(plan, signed, separated, witnesses))
        self.assertFalse(_refutes_original_start(plan, signed, material, witnesses[:2]))
        unsupported = replace(plan, face=replace(plan.face, rays=(replace(rays[0],
            position_px=FiniteInterval(50.5, 51.5)), *rays[1:])))
        self.assertIsNone(_signed_face(unsupported, medians))
