"""Registration is only a read schedule. Every wall still needs an original measurement."""

from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np

from x5crop.domain import FiniteInterval, ObservationId
from x5crop.detection.photo_geometry import native_connected_divider_ordinals as connected
from x5crop.detection.photo_geometry.model import BoundaryEvidenceState
from x5crop.detection.photo_geometry.native_compartment_work import NativeCompartmentBudget, NativeCompartmentStage
from x5crop.detection.photo_geometry.native_film_material import paired_stock_color_planes
from x5crop.detection.photo_geometry.native_divider_ordinal import (
    match_divider_stock_runs, measure_divider_barrier,
)
from x5crop.detection.photo_geometry.native_optical_compartments import OpticalStockCorePlan
from x5crop.detection.photo_geometry.observation_types import SeparatorMaterialPolarity


def _plan(first, past, key):
    pair = ObservationId(key + "-left"), ObservationId(key + "-right")
    return pair, OpticalStockCorePlan((512, 128), (first, past), (24, 64, 100), 2, (8, 16, 2))


def _budget(visits=1_000_000):
    return NativeCompartmentBudget("source:test", "lane:test", available_value_visits=visits,
                                   persistent_input_bytes=0, maximum_temporary_bytes=1_000_000)


class RegisteredDividerInteriorTest(unittest.TestCase):
    def test_failed_optical_wall_pays_join_work_without_classifying_twice(self):
        pair, plan = _plan(24, 54, "a")
        rgb = np.full((30, 128, 3), 65535, dtype=np.uint16)
        planes = np.asarray(paired_stock_color_planes(np.zeros((1, 3))))
        query = SimpleNamespace(trace_axis_scale_px_per_mm=FiniteInterval.exact(32))
        budget = _budget(20_000_000)
        self.assertIsNone(measure_divider_barrier(rgb, plan, (pair,), planes, query, budget, None))
        stages = [step.stage for step in budget.steps]
        self.assertEqual(stages.count(NativeCompartmentStage.BARRIER_COLOR_FILTER), 1)
        self.assertEqual(stages.count(NativeCompartmentStage.BARRIERS), 1)

    def test_complete_pair_keeps_the_whole_observed_read(self):
        pair, plan = _plan(38, 65, "a")
        matched = match_divider_stock_runs(((pair, plan),), ((35, 69),), 40, 8)
        self.assertEqual(matched, (((pair,), plan),))

    def test_partial_pair_uses_only_a_guarded_interior_on_every_wall(self):
        plans = _plan(35, 62, "a"), _plan(122, 149, "b")
        matches = match_divider_stock_runs(plans, ((32, 69), (126, 157)), 40, 8)
        self.assertEqual([plan.core_interval for _, plan in matches], [(44, 52), (133, 141)])
        self.assertEqual([pairs for pairs, _ in matches], [(plans[0][0],), (plans[1][0],)])

    def test_all_overlapping_original_pairs_must_share_the_same_read(self):
        plans = _plan(23, 68, "wide"), _plan(42, 60, "inside")
        ((pairs, plan),) = match_divider_stock_runs(plans, ((38, 71),), 50, 8)
        self.assertEqual(pairs, (plans[0][0], plans[1][0]))
        self.assertEqual(plan.core_interval, (47, 55))
        # A wholly contained pair must not hide a disjoint partial registration.
        self.assertFalse(match_divider_stock_runs((_plan(24, 43, "left"), _plan(46, 64, "right")),
                                                  ((31, 66),), 40, 8))

    def test_separate_stock_interiors_cannot_share_one_pair(self):
        self.assertFalse(match_divider_stock_runs((_plan(25, 93, "a"),), ((20, 48), (61, 95)), 80, 8))

    def test_measurement_needs_both_guards_and_a_closed_physical_gap(self):
        self.assertFalse(match_divider_stock_runs((_plan(10, 41, "a"),), ((30, 72),), 50, 8))
        self.assertFalse(match_divider_stock_runs((_plan(40, 58, "a"),), ((27, 78),), 50, 8))
        self.assertFalse(match_divider_stock_runs((_plan(40, 58, "a"),), (), 50, 8))

    def test_no_material_authority_when_either_read_or_screening_cannot_be_paid(self):
        pair, plan = _plan(24, 32, "a")
        rgb = np.zeros((8, 128, 3), dtype=np.uint16)
        planes = np.eye(4, dtype=float)
        for visits in (0, 256 * 8 * 128):
            with self.subTest(visits=visits):
                budget = _budget(visits)
                self.assertIsNone(measure_divider_barrier(rgb, plan, (pair,), planes, None, budget, None))
                self.assertTrue(budget.exhausted)
                self.assertEqual(budget.remaining_visits, 0)

    def test_conflicting_guard_is_unavailable_even_at_exact_count(self):
        scale = SimpleNamespace(maximum=50)
        query = SimpleNamespace(trace_positions_px=(24, 64, 100), trace_axis_scale_px_per_mm=scale,
                                boundary_axis_scale_px_per_mm=scale)
        template = SimpleNamespace(frame_width_px=SimpleNamespace(minimum=40), gap_prior_px=scale,
                                   count=2, direction=1)
        band = SimpleNamespace(material_support_region_count=3, evidence_state=BoundaryEvidenceState.SUPPORT,
                               material_polarity=SeparatorMaterialPolarity.DARK,
                               left_edge_observation_id="left", right_edge_observation_id="right")
        with patch.object(connected, "plan_raw_divider_guards", return_value=(None,)) as planner:
            self.assertIsNone(connected._guarded_stock_origin(
                (512, 128), query, {}, {}, (), (band,), (), template, _budget()))
        planner.assert_called_once()
