"""Independent raster rails must close the whole measured material divider."""

from dataclasses import dataclass, replace
from hashlib import sha256
from types import SimpleNamespace
import unittest

import numpy as np

from x5crop.domain import FiniteInterval, ObservationId
from x5crop.detection.photo_geometry.model import BoundaryRole
from x5crop.detection.photo_geometry.native_aperture_raster import _registered_width_face_plans
from x5crop.detection.photo_geometry.native_compartment_work import NativeCompartmentBudget
from x5crop.detection.photo_geometry.native_material_direct_rails import (
    NativeRasterDividerCertificate, NativeRasterPlanAttempt, extend_measured_material_at_traces,
    observe_material_raster_divider,
)
from x5crop.detection.photo_geometry.native_photo_material_membership import _pack
from x5crop.detection.photo_geometry.observation_types import BoundaryEdgeMeasurementBasis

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

    def test_width_face_plan_requires_two_dividers_and_unique_direct_parents(self):
        def edge(key, basis, role):
            return SimpleNamespace(observation_id=ObservationId(key), measurement_basis=basis,
                qualified_anchor_roles=(role,), trace_coordinates_px=(30, 64, 90),
                physical_line_region=object(), full_direction_interval_degrees=FiniteInterval.exact(0))

        direct = BoundaryEdgeMeasurementBasis.DIRECT_TRACE
        aggregate = BoundaryEdgeMeasurementBasis.CROSS_HEIGHT_AGGREGATE
        first = edge("edge:1", direct, BoundaryRole.END)
        last = edge("edge:2", direct, BoundaryRole.START)
        first_peer = edge("edge:3", aggregate, BoundaryRole.END)
        last_peer = edge("edge:4", aggregate, BoundaryRole.START)
        edges = {item.observation_id: item for item in (first, last, first_peer, last_peer)}
        first_inside = ObservationId("edge:first-inner")
        last_inside = ObservationId("edge:last-inner")
        groups = (SimpleNamespace(original_plans=(
            NativeRasterPlanAttempt((first.observation_id, first_inside), (10, 12)),
            NativeRasterPlanAttempt((first_peer.observation_id, first_inside), (10, 12)),
        )), SimpleNamespace(original_plans=(
            NativeRasterPlanAttempt((last_inside, last_peer.observation_id), (30, 32)),
        )))
        first_link, last_link = (SimpleNamespace(support_observation_id=peer.observation_id,
            final_edge_observation_id=parent.observation_id, compatible_existing_edge_ids=(parent.observation_id,))
            for parent, peer in ((first, first_peer), (last, last_peer)))
        self.assertEqual(_registered_width_face_plans(groups, edges, (first_link, last_link), (),
            work_budget=self._budget()), ((0, True, first, first_peer), (1, False, last, last_peer)))
        self.assertEqual(_registered_width_face_plans(groups[:1], edges, (first_link, last_link), (),
            work_budget=self._budget()), ())
        last_link.compatible_existing_edge_ids = (last.observation_id, first.observation_id)
        self.assertEqual(_registered_width_face_plans(groups, edges, (first_link, last_link), (),
            work_budget=self._budget()), ())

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
