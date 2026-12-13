from unittest import TestCase
from unittest.mock import patch

import numpy as np

from x5crop.detection.photo_geometry import native_optical_stock_origin as owner
from x5crop.detection.photo_geometry.native_compartment_work import NativeCompartmentBudget
from x5crop.domain import ObservationId


def _plan(number, *, trace_count=2, tile_count=2, stride=2, coordinate_count=4):
    plan = object.__new__(owner.OpticalStockOriginPlan)
    object.__setattr__(plan, "band_id", ObservationId(f"band:{number}"))
    object.__setattr__(plan, "parent", object())
    object.__setattr__(plan, "trace_interval", (0, tile_count * stride))
    object.__setattr__(plan, "coordinate_interval", (0, coordinate_count))
    object.__setattr__(plan, "sample_interval", (coordinate_count, coordinate_count + 4))
    object.__setattr__(plan, "kernels", (1, 2))
    object.__setattr__(plan, "stride", stride)
    object.__setattr__(plan, "traces", tuple(range(2, 2 + trace_count)))
    return plan


def _budget(visits=10_000_000):
    return NativeCompartmentBudget("source", "lane", available_value_visits=visits,
                                   persistent_input_bytes=0, maximum_temporary_bytes=10_000_000_000)


class SignedStockOriginContractTest(TestCase):
    def setUp(self):
        generator = np.random.default_rng(7)
        self.source = generator.integers(0, 65535, size=(8, 12, 3), dtype="<u2")
        self.plans = (_plan(1), _plan(2))

    def test_multiple_signed_candidates_keep_the_origin_empty(self):
        with patch.object(owner, "optical_stock_origin_plans", return_value=self.plans), \
             patch.object(owner, "reserve_optical_stock_origin", return_value=True) as reserve, \
             patch.object(owner, "stock_origin_has_signed_end", side_effect=(True, True)):
            batch = owner.measure_signed_stock_origins(self.source, object(), object(), (), _budget())
        self.assertIsNotNone(batch)
        self.assertIsNone(batch.origin)
        self.assertEqual(batch.signed_end_results, (True, True))
        self.assertEqual(reserve.call_count, 2)
        self.assertEqual(len(batch.twice_median_rgb_hexes), 2)

    def test_unique_origin_replays_and_original_pixels_validate(self):
        with patch.object(owner, "optical_stock_origin_plans", return_value=self.plans), \
             patch.object(owner, "reserve_optical_stock_origin", return_value=True), \
             patch.object(owner, "stock_origin_has_signed_end", side_effect=(False, True)):
            batch = owner.measure_signed_stock_origins(self.source, object(), object(), (), _budget())
        self.assertIsNotNone(batch.origin)
        with patch.object(owner, "optical_stock_origin_plans", return_value=self.plans), \
             patch.object(owner, "reserve_optical_stock_origin", return_value=True), \
             patch.object(owner, "stock_origin_has_signed_end", side_effect=(False, True)):
            replayed = owner.replay_signed_stock_origins(
                batch, (12, 8), object(), object(), (), _budget())
        self.assertEqual(replayed.origin, batch.origin)
        with patch.object(owner, "stock_origin_has_signed_end", side_effect=(False, True)):
            owner.validate_signed_stock_origin_pixels(self.source, batch)
        altered = self.source.copy()
        altered[0, 0, 0] += 1
        with patch.object(owner, "stock_origin_has_signed_end", side_effect=(False, True)):
            with self.assertRaises(ValueError):
                owner.validate_signed_stock_origin_pixels(altered, batch)

    def test_missing_plan_or_source_is_withheld(self):
        with patch.object(owner, "optical_stock_origin_plans", return_value=()):
            self.assertIsNone(owner.measure_signed_stock_origins(
                self.source, object(), object(), (), _budget()))
        bad_source = self.source[:, :3]
        with patch.object(owner, "optical_stock_origin_plans", return_value=self.plans):
            self.assertIsNone(owner.measure_signed_stock_origins(
                bad_source, object(), object(), (), _budget()))

    def test_all_reservations_are_attempted_before_withholding_for_budget(self):
        with patch.object(owner, "optical_stock_origin_plans", return_value=self.plans), \
             patch.object(owner, "reserve_optical_stock_origin", side_effect=(True, False)) as reserve:
            self.assertIsNone(owner.measure_signed_stock_origins(
                self.source, object(), object(), (), _budget()))
        self.assertEqual(reserve.call_count, 2)

    def test_replay_does_not_trust_saved_signed_result(self):
        with patch.object(owner, "optical_stock_origin_plans", return_value=self.plans), \
             patch.object(owner, "reserve_optical_stock_origin", return_value=True), \
             patch.object(owner, "stock_origin_has_signed_end", side_effect=(False, True)):
            batch = owner.measure_signed_stock_origins(self.source, object(), object(), (), _budget())
        forged = object.__new__(owner.SignedStockOriginBatch)
        object.__setattr__(forged, "plans", batch.plans)
        object.__setattr__(forged, "twice_median_rgb_hexes", batch.twice_median_rgb_hexes)
        object.__setattr__(forged, "signed_end_results", (True, False))
        object.__setattr__(forged, "origin", batch.origin)
        with patch.object(owner, "optical_stock_origin_plans", return_value=self.plans), \
             patch.object(owner, "reserve_optical_stock_origin", return_value=True), \
             patch.object(owner, "stock_origin_has_signed_end", side_effect=(False, True)):
            with self.assertRaises(ValueError):
                owner.replay_signed_stock_origins(forged, (12, 8), object(), object(), (), _budget())
