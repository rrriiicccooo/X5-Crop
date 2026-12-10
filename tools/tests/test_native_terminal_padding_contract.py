from dataclasses import replace
import unittest

import numpy as np

from x5crop.domain import Box, FiniteInterval, WorkspaceExtent
from x5crop.detection.photo_geometry.model import BoundaryAxis
from x5crop.detection.photo_geometry.native_photo_material_membership import _pack
from x5crop.detection.photo_geometry.native_terminal_padding_model import (
    NativeSourceTerminalPadding,
    NativeSourceTerminalWork,
    NativeTerminalTexture,
    padded_front_interval,
    validate_terminal_padding_measurement,
)


class NativeTerminalPaddingContractTest(unittest.TestCase):
    def _measurement(self):
        connected = _pack(np.ones((6, 3), dtype=bool))
        padding = NativeSourceTerminalPadding(
            increasing_side=True,
            pad_rgb=(63102, 64010, 64502),
            transition_px=padded_front_interval(150, 64, 55, 56, True),
            interior_trace_interval_px=FiniteInterval(8, 55),
            suffix_length_counts=((8, 40), (9, 8)),
            texture=(
                NativeTerminalTexture(0, 1, Box(12, 49, 15, 55), connected, Box(12, 47, 16, 51), 4.0, 0.5),
                NativeTerminalTexture(2, -1, Box(45, 49, 48, 55), connected, Box(44, 47, 48, 51), 4.0, 0.5),
            ),
        )
        return NativeSourceTerminalWork(
            "fixture-source", "baseline", WorkspaceExtent(64, 150), BoundaryAxis.Y, 4, 4,
            10_000_000, 10_000_000, 0, (True,), (padding,),
        )

    def test_replays_the_original_fill_and_two_connected_texture_regions(self):
        validate_terminal_padding_measurement(self._measurement())

    def test_disconnected_texture_cannot_qualify_a_terminal(self):
        work = self._measurement()
        padding, = work.padding
        first, second = padding.texture
        disconnected = np.ones((6, 3), dtype=bool)
        disconnected[3] = False
        changed = replace(padding, texture=(replace(first, component_mask=_pack(disconnected)), second))
        with self.assertRaisesRegex(ValueError, "does not reach"):
            validate_terminal_padding_measurement(replace(work, padding=(changed,)))

    def test_fill_front_must_match_the_original_suffix_lengths(self):
        work = self._measurement()
        padding, = work.padding
        with self.assertRaisesRegex(ValueError, "fill front"):
            validate_terminal_padding_measurement(replace(
                work, padding=(replace(padding, transition_px=FiniteInterval(142, 144)),),
            ))


if __name__ == "__main__":
    unittest.main()
