"""Exercise the native material and complete texture predicates independently."""

from types import SimpleNamespace
import unittest

import numpy as np

from x5crop.domain import ObservationId
from x5crop.detection.photo_geometry.native_photo_material_membership import (
    MaterialAnchors,
    NativePhotoMaterialTextureWindow,
    _connected,
    _texture_crossings,
)


class NativePhotoMaterialMembershipTest(unittest.TestCase):
    def test_material_component_must_reach_every_anchor_and_real_source_edge(self):
        plan = SimpleNamespace(normal_start=0, trace_start=0)
        anchors = tuple(MaterialAnchors(trace, (1, 3), 5., 80., 1., (5, 7), 250.)
                        for trace in (2, 9, 14))
        dark = np.zeros((10, 16), dtype=bool)
        dark[2, 2:15] = True
        exterior = np.zeros_like(dark)
        exterior[6, 2:15] = True
        exterior[6:, 9] = True
        self.assertTrue(_connected(dark, plan, anchors, exterior=False))
        self.assertTrue(_connected(exterior, plan, anchors, exterior=True))
        dark[2, 5] = False
        exterior[8, 9] = False
        self.assertFalse(_connected(dark, plan, anchors, exterior=False))
        self.assertFalse(_connected(exterior, plan, anchors, exterior=True))

    def test_native_texture_crossing_requires_both_directions_in_every_cell(self):
        window = NativePhotoMaterialTextureWindow(ObservationId('raw:original'), 0, 24, 0, 72, 24)
        pixels = np.random.default_rng(21).integers(0, 65536, (72, 24, 3), dtype=np.uint16)
        crossing, = _texture_crossings(pixels, (window,))
        self.assertEqual(crossing.window, window)
        self.assertEqual(len(crossing.cell_signals), 3)
        pixels[24:48] = pixels[24:48, :1]
        self.assertEqual(_texture_crossings(pixels, (window,)), ())


if __name__ == '__main__':
    unittest.main()
