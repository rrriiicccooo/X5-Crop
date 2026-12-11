"""Independent raster rails must close the whole measured material divider."""

from dataclasses import dataclass, replace
from hashlib import sha256
from types import SimpleNamespace
import unittest

import numpy as np

from x5crop.domain import FiniteInterval
from x5crop.domain import ObservationId
from x5crop.detection.photo_geometry.native_compartment_work import NativeCompartmentBudget
from x5crop.detection.photo_geometry.native_material_direct_rails import (
    NativeRasterDividerCertificate, extend_measured_material_at_traces, observe_material_raster_divider,
)
from x5crop.detection.photo_geometry.native_photo_material_membership import _pack

from tools.regression.native_compartment_validation import _replay_raster_mask


@dataclass(frozen=True)
class _NativeRead:
    first: int
    past: int
    starts: tuple[int, ...]
    stops: tuple[int, ...]


class NativeRasterDividerContractTest(unittest.TestCase):
    _STOCK_BOUNDS = np.concatenate(
        (np.column_stack((np.eye(3), np.full(3, -1200))),
         np.column_stack((-np.eye(3), np.full(3, 800)))),
    )

    def _budget(self):
        return NativeCompartmentBudget(
            "source:test", "lane:test",
            available_value_visits=10_000_000,
            persistent_input_bytes=0,
            maximum_temporary_bytes=5_000_000,
        )

    def _pixels(self):
        pixels = np.full((120, 128, 3), 24000, dtype=np.uint16)
        pixels[:, :24] = 65000
        pixels[:, 104:] = 65000
        pixels[50:78, 24:26] = np.array([48000, 16000], dtype=np.uint16)[None, :, None]
        pixels[50:78, 26:102] = 1000
        pixels[50:78, 102:104] = np.array([16000, 48000], dtype=np.uint16)[None, :, None]
        return pixels

    def _measure(self, pixels):
        transverse = pixels.shape[1]
        return observe_material_raster_divider(
            pixels, _NativeRead(50, 78, (50,) * transverse, (78,) * transverse),
            self._STOCK_BOUNDS, (30, 47, 64, 81, 90),
            short_kernel=2, long_kernel=4, work_budget=self._budget(),
        )

    def test_divider_requires_both_local_raster_connections(self):
        pixels = self._pixels()
        divider = self._measure(pixels)
        self.assertIsNotNone(divider)
        self.assertEqual(tuple(join.side_increasing for join in divider.joins), (False, True))
        self.assertTrue(divider.mask[:, 0].any())
        self.assertTrue(divider.mask[:, -1].any())
        self.assertFalse(divider.material[:, 0].any())
        self.assertFalse(divider.material[:, -1].any())

        pixels[50:78, 95:102] = 18000
        self.assertIsNone(self._measure(pixels))

    def test_face_extension_measures_only_stock_connected_to_the_original_divider(self):
        pixels = self._pixels()
        pixels[40:45, 26:102] = 1000
        pixels[48:50, 26:102] = 1000
        divider = self._measure(pixels)
        self.assertIsNotNone(divider)
        edges = tuple(SimpleNamespace(
            effective_full_position_interval_px=FiniteInterval.exact(position),
            full_direction_interval_degrees=FiniteInterval.exact(0.0),
            reference_trace_px=64.0,
            physical_line_region=None,
        ) for position in (40.0, 84.0))

        core = extend_measured_material_at_traces(
            pixels, divider, edges, self._STOCK_BOUNDS, (30, 64, 90),
            radius=2, work_budget=self._budget(),
        )
        self.assertIsNotNone(core)
        self.assertTrue(core.mask[48 - core.first_row, 64])
        self.assertFalse(core.mask[43 - core.first_row, 64])
        self.assertFalse(core.mask[48 - core.first_row, 55])

    def test_report_replay_rejects_an_altered_material_mask_with_the_same_outer_bounds(self):
        divider = self._measure(self._pixels())
        self.assertIsNotNone(divider)
        width = divider.material.shape[1]
        traces = (30, 47, 64, 81, 90)
        plan = _NativeRead(50, 78, (50,) * width, (78,) * width)
        terminals = tuple(SimpleNamespace(exterior=SimpleNamespace(
            side_increasing=side, rgb_minimum=(65000,) * 3, rgb_maximum=(65000,) * 3,
        )) for side in (False, True))
        self.assertTrue(all(join.matches_exterior(terminal.exterior)
                            for join, terminal in zip(divider.joins, terminals, strict=True)))
        self.assertFalse(divider.joins[0].matches_exterior(terminals[1].exterior))
        mask = _pack(divider.material)
        proof = NativeRasterDividerCertificate(
            ObservationId("divider:test"), (ObservationId("edge:test"),), (50, 78),
            divider.joins, mask, sha256(bytes.fromhex(mask)).hexdigest(),
        )
        first, replayed = _replay_raster_mask(proof, plan, traces, terminals, short_kernel=2, long_kernel=4)
        self.assertEqual(first, divider.first)
        np.testing.assert_array_equal(replayed, divider.mask)
        modified = divider.material.copy()
        modified[7, 57] = False
        with self.assertRaisesRegex(ValueError, "mask"):
            _replay_raster_mask(replace(proof, material_mask_hex=_pack(modified)), plan, traces, terminals,
                                short_kernel=2, long_kernel=4)
