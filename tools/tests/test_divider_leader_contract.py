"""A dark line at a film entrance must not consume a photo ordinal."""

from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch

import numpy as np

from x5crop.domain import EvidenceState, FiniteInterval
from x5crop.detection.photo_geometry.measurement_model import PhotoBoundaryTransition
from x5crop.detection.photo_geometry.model import BoundaryEvidenceState, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC
from x5crop.detection.photo_geometry.native_compartment_work import NativeCompartmentBudget
from x5crop.detection.photo_geometry.native_divider_leader import (
    entrance_confirmed, entrance_contact, entrance_plan, registered_stock_pairs,
)
from x5crop.detection.photo_geometry.native_divider_ordinal import (
    _signed_stock_pair, divider_reference_bands, plan_divider_stock, registered_stock_attached,
)
from x5crop.detection.photo_geometry.native_stock_partition import stock_registration_bounds
from x5crop.detection.photo_geometry.observation_types import (
    BoundaryEdgeMeasurementBasis, SeparatorBandMeasurementBasis as Basis, SeparatorMaterialPolarity,
)


def band(left, right, regions, *, aggregate=False, gap=10):
    return NS(left_edge_observation_id=left, right_edge_observation_id=right,
              measurement_basis=Basis.CROSS_HEIGHT_AGGREGATE if aggregate else Basis.DIRECT_TRACE,
              material_support_region_count=regions, material_polarity=SeparatorMaterialPolarity.DARK,
              gap_interval_px=FiniteInterval.exact(gap), observation_id=f"{left}-{right}",
              evidence_state=BoundaryEvidenceState.SUPPORT if regions else BoundaryEvidenceState.CONTRADICTION)


def alias(source, target):
    return NS(support_observation_id=source, final_edge_observation_id=target,
              compatible_existing_edge_ids=(target,), state=EvidenceState.SUPPORTED)


class StockRegistrationTests(unittest.TestCase):
    def test_free_pairs_need_a_stock_source_before_they_can_preempt_connected_measurement(self):
        plans = (object(), object())
        dark = band("a", "b", 3)
        dark.material_contrast_interval = FiniteInterval.exact(3.)
        outside = band("c", "d", 3, gap=21)
        outside.material_contrast_interval = FiniteInterval.exact(4.)
        incomplete = band("e", "f", 2)
        self.assertIsNone(divider_reference_bands(plans, (), (incomplete, outside), 20, 3))
        self.assertIsNone(divider_reference_bands(plans[:1], (), (dark,), 20, 3))
        self.assertEqual(divider_reference_bands(plans, (), (incomplete, dark), 20, 3), (dark,))
        self.assertEqual(divider_reference_bands(plans, ((0, outside),), (dark,), 20, 3), ())
        self.assertEqual(divider_reference_bands(plans, ((0, dark),), (), 20, 3), (dark,))

    def test_signed_stock_pair_requires_both_original_flanks_on_every_ray(self):
        query = NS(query_id="other-window", trace_positions_px=(10, 50, 90))
        donor = band("left", "right", 3)
        edges, raw = {}, {}
        for name, sign in (("left", -1), ("right", 1)):
            keys = tuple((name, trace) for trace in query.trace_positions_px)
            edges[name] = NS(measurement_basis=BoundaryEdgeMeasurementBasis.DIRECT_TRACE,
                             transition_ids=keys, trace_coordinates_px=query.trace_positions_px, polarity=sign)
            for key in keys:
                raw[key] = Mock(spec=PhotoBoundaryTransition, transition_id=key, trace_coordinate_px=key[1],
                                query_id="x", polarity=sign, peak_source=object())
        self.assertTrue(_signed_stock_pair(donor, edges, raw, query))
        point = raw["right", 50]
        for field, value in (("polarity", -1), ("trace_coordinate_px", 10), ("query_id", "y"),
                             ("transition_id", "other"), ("peak_source", None)):
            old = getattr(point, field)
            setattr(point, field, value)
            self.assertFalse(_signed_stock_pair(donor, edges, raw, query))
            setattr(point, field, old)

    def test_free_donor_needs_dark_interior_and_enough_work_for_the_stripes(self):
        scale = FiniteInterval.exact(20.)
        query = NS(trace_positions_px=(10, 50, 90), boundary_axis_scale_px_per_mm=scale,
                   trace_axis_scale_px_per_mm=scale)
        shape, intervals = (600, 100), ((50, 190),)
        candidates = [band(left, "right", 3) for left in ("bright", "leader", "dark")]
        candidates[0].material_polarity = SeparatorMaterialPolarity.LIGHT
        for i, candidate in enumerate(candidates):
            candidate.material_contrast_interval = FiniteInterval.exact(10 - i)
        def sample(shape, candidate, edges, points, traces, radius):
            self.assertNotEqual(candidate.left_edge_observation_id, "bright")
            start = 20 if candidate.left_edge_observation_id == "leader" else 128
            return (tuple(("a", "b", t, start, start + 2) for t in traces),)
        def choose(visits):
            budget = NativeCompartmentBudget("source", "lane", available_value_visits=visits,
                                            persistent_input_bytes=0, maximum_temporary_bytes=4_000_000)
            with patch("x5crop.detection.photo_geometry.native_divider_ordinal.stock_reference_sampling", sample):
                donors = divider_reference_bands((object(),), (), candidates, 20, 2)
                result = plan_divider_stock(shape, query, {}, {}, donors, budget, minimum_width=100,
                                            intervals=intervals)
            return result, budget
        result, budget = choose(1_000_000)
        self.assertEqual(result[0], candidates[-1].observation_id)
        minimum = stock_registration_bounds(shape, query, 4, intervals)[0]
        exact = budget.steps[0].value_visit_bound + minimum
        self.assertEqual(choose(exact)[0], result)
        rejected, unused = choose(exact - 1)
        self.assertIsNone(rejected)
        self.assertFalse(unused.steps)

    def test_free_donor_must_belong_to_a_measured_internal_wall(self):
        plans = (((), NS(core_interval=(12, 14))),)
        runs = ((10, 20), (40, 60))
        stock = NS(normal_windows=((2, 14, 20), (4, 12, 18)))
        self.assertTrue(registered_stock_attached((), plans, runs, stock))
        for invalid in ((), ((2, 44, 57),), ((2, 14, 20), (4, 44, 57))):
            stock.normal_windows = invalid
            self.assertFalse(registered_stock_attached((), plans, runs, stock))

    def test_both_faces_need_unique_registered_parents(self):
        bands = band("a", "b", 2), band("x", "y", 3, aggregate=True)
        links = alias("x", "a"), alias("y", "b")
        self.assertEqual(registered_stock_pairs(bands, links, 20), {("a", "b"): bands[1]})
        self.assertFalse(registered_stock_pairs(bands, links[:1], 20))
        self.assertFalse(registered_stock_pairs((*bands, bands[1]), links, 20))
        self.assertFalse(registered_stock_pairs(bands, links, 9))
        links[1].compatible_existing_edge_ids = ("b", "c")
        self.assertFalse(registered_stock_pairs(bands, links, 20))

    def test_cannot_supply_another_divider_or_bridge_a_missing_run(self):
        donor = band("x", "y", 3, aggregate=True)
        registered = ((("a", "b"), donor),)
        plans = (((("a", "b"),), NS(core_interval=(12, 14))),)
        runs = ((10, 20), (40, 60))
        stock = NS(band_id=donor.observation_id, normal_windows=((2, 14, 20),))
        self.assertTrue(registered_stock_attached(registered, plans, runs, stock))
        self.assertFalse(registered_stock_attached(registered, (), runs, stock))
        stock.normal_windows = ((2, 45, 58),)
        self.assertFalse(registered_stock_attached(registered, plans, runs, stock))


class FilmEntranceTests(unittest.TestCase):
    def setUp(self):
        self.query = NS(trace_positions_px=(3, 9, 15), boundary_axis_scale_px_per_mm=FiniteInterval.exact(60))
        k = SPEC.transition_gap_px(60)
        self.template = NS(count=3, gap_prior_px=FiniteInterval.exact(24*k), frame_width_px=FiniteInterval.exact(80*k))
        self.bands = band("a", "b", 0), band("x", "y", 3, aggregate=True, gap=56*k)
        self.edges = {name: NS(polarity=sign, full_position_interval_px=FiniteInterval(lo*k, hi*k))
                      for name, sign, lo, hi in (("x", -1, 3, 5), ("y", 1, 59, 61),
                                                ("a", -1, 39, 44), ("b", 1, 58, 62))}
        self.plans = ((("a", "b"), NS(core_interval=(48*k, 52*k))),)
        self.matched = (((("a", "b"),), self.plans[0][1]), (), ())
        self.plan = entrance_plan(self.plans, self.bands, (alias("y", "b"),), self.edges, 24*k)
        self.rgb = np.full((3, 80, 3), 400, dtype="<u4")
        self.rgb[:, :4, :] = np.array([60000, 58000, 40000, 2000])[None, :, None]
        self.runs = ((4*k, 40*k), (43*k, 60*k), (110*k, 118*k), (240*k, 252*k))

    def read(self, *, visits=100000):
        budget = NativeCompartmentBudget("source", "lane", available_value_visits=visits,
                                         persistent_input_bytes=0, maximum_temporary_bytes=100000)
        return entrance_contact(self.plan, self.query, self.runs, self.rgb.tobytes().hex(),
                                ((0, 80),), self.matched, self.template, budget)

    def test_entrance_needs_a_distinct_long_band_and_no_direct_divider_support(self):
        self.assertIsNotNone(self.plan)
        self.assertIsNone(entrance_plan(self.plans, self.bands, (), self.edges, 100))
        self.bands[0].material_support_region_count = 1
        self.assertIsNone(entrance_plan(self.plans, self.bands, (alias("y", "b"),), self.edges, 100))

    def test_one_broken_trace_or_one_extra_placement_keeps_the_competition(self):
        self.assertIsNotNone(self.read())
        self.assertIsNone(self.read(visits=0))
        self.rgb[1, 18, 0] += 1
        self.assertIsNone(self.read())
        self.rgb[1, 18, 0] -= 1
        self.rgb[1, 3, 1] = 52000
        self.assertIsNone(self.read())
        self.rgb[1, 3, 1] = 2000
        self.matched += ((),)
        self.assertIsNone(self.read())

    def test_scanner_color_and_actual_first_scene_must_agree(self):
        contact = self.read()
        end, color = contact
        records = [NS(exterior_anchor=NS(exterior_rgb=color)) for _ in range(2)]
        cells = ((NS(top=end), 0, "parent"),)
        partition = NS(compartments=(NS(witness_indices=(0,)),))
        self.assertTrue(entrance_confirmed(contact, records, cells, partition))
        cells[0][0].top -= 1
        self.assertFalse(entrance_confirmed(contact, records, cells, partition))
        cells[0][0].top += 1
        records[1].exterior_anchor.exterior_rgb = (1, 2, 3)
        self.assertFalse(entrance_confirmed(contact, records, cells, partition))
