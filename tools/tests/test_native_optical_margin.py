"""Only the full-axis replacement is removable. All real measurements still veto."""

from dataclasses import replace
from types import SimpleNamespace
import unittest

import numpy as np

from tools.tests.test_direct_composition import rectangle
from tools.tests.test_raster_exterior import strip
from x5crop.domain import FiniteInterval, ObservationId
from x5crop.detection.photo_geometry.direct_composition import raster_target
from x5crop.detection.photo_geometry.model import BoundaryAxis
from x5crop.detection.photo_geometry.native_contact_separator_model import NativeOpticalRailSide
from x5crop.detection.photo_geometry.native_optical_exterior import OpticalExteriorPlan, _signed_cuts
from x5crop.detection.photo_geometry.native_optical_margin import (
    OpticalMarginPlan, _trims, optical_margin_limits, read_optical_margin,
)
from x5crop.detection.photo_geometry.native_raster_exterior import RasterExteriorRead, read_raster_exterior
from x5crop.detection.photo_geometry.source_geometry import SourceFixedOutputSize


def fixture(vertical=False):
    rgb = np.full((200, 400, 3), (65490, 63333, 62000), np.uint16)
    rgb[16:-10, 8:-8] = 4000
    rgb[:9, 5:387, 1] -= 160
    axis = BoundaryAxis.Y if vertical else BoundaryAxis.X
    sides = tuple(NativeOpticalRailSide((n, n+1), n-1, (63000, 62000, 60000),
                  (65500, 63300, 62100)) for n in (16, 10))
    rail = OpticalExteriorPlan("source", "lane:0", axis, ObservationId("wall"), 200, 400,
        FiniteInterval(93., 97.), FiniteInterval(95., 305.), (), (2, 4, 1), sides, 0)
    plan = OpticalMarginPlan(rail, (), ((25, 156), (245, 376)), 2, (sides, sides), 0)
    placement = SimpleNamespace(cross_fit=SimpleNamespace(direct_bindings=()))
    prior = rectangle(20., 10., 160., 180.) if vertical else rectangle(10., 20., 180., 160.)
    envelope = SimpleNamespace(canonical_source_footprint=prior, feasible_source_footprint=prior)
    row = SimpleNamespace(mandatory_source_footprint=prior, envelope=envelope,
                          fixed_size=SourceFixedOutputSize("calibration", 100., 180.))
    proof = SimpleNamespace(placement=placement, optical_original_outputs=(row, row))
    return plan, rgb, proof


def limits(plan, captured, proof):
    return list(optical_margin_limits(plan, captured, None, (None, proof), proof.optical_original_outputs))


class PairedOpticalMarginTest(unittest.TestCase):
    def test_original_medians_and_source_replay_agree_for_both_orientations(self):
        for vertical in (False, True):
            plan, rgb, proof = fixture(vertical)
            medians = ([], [])
            for face, count, data in zip((rgb, rgb[::-1]), plan.rail.row_counts, medians, strict=True):
                _signed_cuts(face, plan.rail, count, observed_medians=data)
            reserve = RasterExteriorRead(plan, plan.visits, 0, plan.temporary_bytes)
            source = np.ascontiguousarray(rgb.transpose(1, 0, 2)) if vertical else rgb
            read = read_raster_exterior(source, reserve, original_medians=medians)
            self.assertIsNotNone(read.optical)
            self.assertEqual(read, read_raster_exterior(source, reserve))
            result = limits(plan, read.optical, proof)
            self.assertEqual(len(result), 2)
            for _, low, high in result:
                self.assertEqual((low+.5)-(199.5-high), 4)
                self.assertLess(low, 15.5)
                self.assertGreater(high, 189.5)
            for change in (dict(profiles_hex="ab"), dict(high=True), dict(available_visits=plan.visits-1),
                           dict(live_bytes=1)):
                with self.assertRaises(ValueError):
                    replace(read, **change)
            with self.assertRaises(ValueError):
                read_raster_exterior(source, read)

    def test_first_pixel_in_any_channel_and_original_member_both_limit_trim(self):
        plan, rgb, proof = fixture()
        # One pixel outside the sampled rays, inside the angle halo.
        rgb[2, 25, 2] = 59999
        read = read_optical_margin(rgb, plan)
        result = limits(plan, read, proof)
        self.assertEqual(result[0][1], .5)
        self.assertGreater(result[1][1], result[0][1])
        first, second = proof.optical_original_outputs
        proof.optical_original_outputs = (
            SimpleNamespace(mandatory_source_footprint=rectangle(5., -.5, 170., 200.),
                            envelope=first.envelope, fixed_size=first.fixed_size), second)
        self.assertEqual(limits(plan, read, proof), result[1:])
        for bad in (replace(read, prefixes=("ff", read.prefixes[1])),
                    replace(read, signed_masks=("00", read.signed_masks[1])),
                    replace(read, prefixes=("ffffffff"*plan.length, read.prefixes[1]))):
            with self.assertRaises(ValueError):
                limits(plan, bad, proof)

    def test_terminal_contacts_only_tighten_the_same_side(self):
        plan, rgb, proof = fixture()
        first, second = plan.terminal_limits
        raised = replace(first[0], outward_rgb_minimum=(63000, 63200, 60000))
        narrowed = replace(plan, terminal_limits=((raised, first[1]), second))
        self.assertEqual(limits(narrowed, read_optical_margin(rgb, narrowed), proof), [])
        self.assertTrue(limits(plan, read_optical_margin(rgb, plan), proof))

    def test_missing_perimeter_or_rails_at_either_turn_prove_nothing(self):
        for variant in ("flat", "one", "broken", "ends", "centre"):
            plan, rgb, _ = fixture()
            if variant == "flat":
                rgb[:] = rgb[0, 0]
            elif variant == "one":
                rgb[-30:] = rgb[0, 0]
            elif variant == "broken":
                rgb[:, 172:204] = rgb[0, 0]
            elif variant == "centre":
                rgb[:, :72] = rgb[0, 0]
            else:
                rgb[130, -1, 0] = 900
            self.assertIsNone(read_optical_margin(rgb, plan), variant)

    def test_direction_reversal_spends_only_common_slack(self):
        self.assertEqual(_trims((20, 9), np.array([-2, 40]), 22, 2), (9, 9))
        self.assertEqual(_trims((8, 8), np.array([10, 40]), 12, 2), (8, 2))
        self.assertEqual(_trims((8, 8), np.array([-10, -40]), 12, 2), (2, 8))
        self.assertEqual(_trims((8, 8), np.array([10, 40]), 3, 2), (3, 0))

    def test_exact_parent_width_and_material_are_rebuilt(self):
        for vertical in (False, True):
            source, _, _ = strip(vertical)
            w = replace(source.windows[0], fixed_size=SourceFixedOutputSize("strip", 93., 185.))
            box = rectangle(4.5, 40., 193., 100.) if vertical else rectangle(40., 4.5, 100., 193.)
            from x5crop.geometry.convex import clip_convex_polygon_to_bounds
            bounds = (4.5, 40., 197.5, 140.) if vertical else (40., 4.5, 140., 197.5)
            material = clip_convex_polygon_to_bounds(w.mandatory_source_footprint, bounds)
            trial = replace(w, requested_source_footprint=box, required_source_footprint=box,
                mandatory_source_footprint=material, raster_source_footprint=w.mandatory_source_footprint,
                paired_rail_trim_px=(5, 2), joint_spans_px=(100., 193.))
            self.assertEqual(trial.before_rail_trim(), w)
            self.assertEqual(trial.expected_dimensions(0., raster_target(w)), (100., 193.))
            for change in (dict(paired_rail_trim_px=(4, 3)), dict(joint_spans_px=(99., 193.)),
                           dict(mandatory_source_footprint=w.mandatory_source_footprint),
                           dict(raster_source_footprint=None)):
                with self.assertRaises(ValueError):
                    replace(trial, **change).expected_dimensions(0., raster_target(w))
