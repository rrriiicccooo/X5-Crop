"""The source-bound exterior preserves all unexplained original pixels."""

from dataclasses import replace
import unittest

import numpy as np

from x5crop.domain import Box, FiniteInterval, ObservationId
from x5crop.detection.photo_geometry.model import BoundaryAxis
from x5crop.detection.photo_geometry.native_clipped_optical_ordinals import _opaque_prefix
from x5crop.detection.photo_geometry.native_compartment_work import NativeCompartmentBudget
from x5crop.detection.photo_geometry.native_contact_separator_model import NativeOpticalRailSide
from x5crop.detection.photo_geometry.native_exterior_contrast import outward_stock_contacts
from x5crop.detection.photo_geometry.native_optical_compartments import (
    OpticalStockCorePlan, optical_stock_wall, optical_terminal_columns, optical_terminal_limits,
)
from x5crop.detection.photo_geometry.native_optical_exterior import (
    OpticalExteriorPlan, _signed_cuts, connected_rail_ranges, observe_optical_exterior,
    optical_frame_protection, replay_optical_signed_cuts, validate_optical_exterior,
)
from x5crop.detection.photo_geometry.native_optical_terminal_collar import (
    _TerminalCollarPlan, _terminal_scene_contacts,
)
from x5crop.detection.photo_geometry.native_film_material import _distance, paired_stock_color_planes
from x5crop.detection.photo_geometry.native_scoped_optical_coverage import _literal_prefix
from x5crop.detection.photo_geometry.native_signed_terminal_contour import observe_terminal_contour
from x5crop.detection.photo_geometry.native_stock_front_model import StockFrontRay


class NativeOpticalExteriorTest(unittest.TestCase):
    def setUp(self):
        self.plan = OpticalExteriorPlan(
            "source", "lane", BoundaryAxis.X, ObservationId("contact"), 180, 640,
            FiniteInterval(320.5, 325.5), FiniteInterval(132, 500), ((120, 520),), (4, 8, 2),
            (NativeOpticalRailSide((42, 42), 40, (50100, 49100, 48100), (50700, 49700, 48700)),
             NativeOpticalRailSide((50, 50), 48, (50100, 49100, 48100), (50700, 49700, 48700))),
            256,
        )
        row, col = np.indices((180, 640))
        shade = ((3 * row + 5 * col) % 201).astype(np.uint16)
        self.source = shade[:, :, None] + np.asarray((50300, 49300, 48300), dtype=np.uint16)
        self.source[42:130, 96:544] = (14000, 12000, 10000)

    def test_literal_scan_rail_keeps_unknown_outward_pixels_and_unrelated_contacts(self):
        rgb = np.full((32, 3), 12000, dtype=np.uint16)
        rgb[16:] = (61000, 59000, 57000)
        self.assertEqual(_literal_prefix(rgb, 16, (2, 4, 1)), 15)
        self.assertIsNone(_literal_prefix(rgb, 12, (2, 4, 1)))
        rgb[-1, 2] = 12000
        self.assertIsNone(_literal_prefix(rgb, 16, (2, 4, 1)))

    def test_clipped_leader_prefix_keeps_only_an_opaque_connected_domain(self):
        pixels = np.zeros((8, 8, 3), dtype=np.uint16)
        region = Box(0, 0, 8, 8)

        def budget():
            return NativeCompartmentBudget("source", "lane", available_value_visits=8192,
                persistent_input_bytes=0, maximum_temporary_bytes=8192)

        pixels[3, 3] = 3000
        measured = _opaque_prefix(pixels, None, region, budget())
        self.assertIsNotNone(measured)
        self.assertEqual(_opaque_prefix(None, measured, region, budget()), measured)
        pixels[4, 4] = 3000
        self.assertIsNone(_opaque_prefix(pixels, None, region, budget()))
        pixels[4, 4] = 0
        pixels[0, 3] = 3000
        self.assertIsNone(_opaque_prefix(pixels, None, region, budget()))

    def test_variable_exterior_replays_and_keeps_unexplained_original_pixel(self):
        dark_row, trace = 17, 253
        self.source[dark_row, trace] = (10000, 9990, 9810)
        observation = observe_optical_exterior(self.source, self.plan)
        self.assertIsNotNone(observation)
        validate_optical_exterior(observation, self.plan)
        evidence = optical_frame_protection(observation, FiniteInterval(120, 519), 2)
        self.assertEqual(evidence.protected_normal_interval_px, FiniteInterval(14.5, 133.5))
        self.assertIsNone(optical_frame_protection(observation, FiniteInterval(119, 519), 2))
        altered = replace(observation, first_connected_cuts_hex=(
            "f" + observation.first_connected_cuts_hex[0][1:], observation.first_connected_cuts_hex[1],
        ))
        with self.assertRaises(ValueError):
            validate_optical_exterior(altered, self.plan)

    def test_broken_stock_connection_and_other_material_at_tiff_end(self):
        original = self.source.copy()
        self.source[42:130, 160:192] = (50400, 49400, 48400)
        self.assertIsNone(observe_optical_exterior(self.source, self.plan))
        original[63, 12] = (14000, 12000, 10000)
        self.assertIsNone(observe_optical_exterior(original, self.plan))

    def test_same_rail_replay_requires_the_second_measured_anchor(self):
        measured = ([], [])
        masks = tuple(_signed_cuts(side, self.plan, rows, observed_medians=capture)
            for side, rows, capture in zip((self.source, self.source[::-1]), self.plan.row_counts, measured, strict=True))
        replayed = tuple(replay_optical_signed_cuts(groups, self.plan, rows)
                         for groups, rows in zip(measured, self.plan.row_counts, strict=True))
        for expected, actual in zip(masks, replayed, strict=True):
            np.testing.assert_array_equal(expected, actual)
        anchor = FiniteInterval(207, 211)
        self.assertIsNotNone(connected_rail_ranges(self.plan, replayed, additional_anchors=((anchor, self.plan.rails),)))
        displaced = (replace(self.plan.rails[0], outer_depths=(25, 25), prefix_depth=23), self.plan.rails[1])
        self.assertIsNone(connected_rail_ranges(self.plan, replayed, additional_anchors=((anchor, displaced),)))

    def test_divider_ray_must_intersect_original_stock_before_exterior_connection(self):
        plan = OpticalStockCorePlan((640, 180), (310, 340), (50, 80, 100, 125), 4, (4, 8, 2))
        rgb = self.source[:, 310:340].transpose(1, 0, 2)
        classified = np.all(rgb < 20000, axis=-1)

        def budget():
            return NativeCompartmentBudget("source", "lane", available_value_visits=4_000_000,
                persistent_input_bytes=0, maximum_temporary_bytes=2_000_000)

        wall = optical_stock_wall(plan, rgb, classified, budget(), include_exact_rails=True,
                                  original_ray_windows=((80, 318, 324),))
        self.assertIsNotNone(wall)
        start = round(wall.support.minimum + 0.5)
        stop = round(wall.support.maximum + 0.5)
        self.assertTrue(wall.material[start - wall.first:stop - wall.first, 3].any())
        for window in ((3, start, stop), (80, 280, 300)):
            with self.subTest(window=window):
                self.assertIsNone(optical_stock_wall(plan, rgb, classified, budget(), include_exact_rails=True,
                                                     original_ray_windows=(window,)))

    def test_exact_end_read_keeps_the_non_exterior_columns_in_a_terminal_tile(self):
        contacts = (104, 536)
        codes = optical_terminal_columns(self.source, contacts)
        result = optical_terminal_limits(self.plan, contacts, codes)
        self.assertIsNotNone(result)
        self.assertEqual(result[0], (96, 544))
        self.source[65, 628] = (10000, 9800, 9600)
        self.assertIsNone(optical_terminal_limits(self.plan, contacts, optical_terminal_columns(self.source, contacts)))

    def test_terminal_texture_must_follow_the_original_opaque_front_on_every_row(self):
        for increasing in (False, True):
            with self.subTest(increasing=increasing):
                collar = _TerminalCollarPlan(increasing, ObservationId("edge"), 10, 30, 13, 20,
                                             (3, 15), (FiniteInterval(14, 15),) * 2, (4, 8, 2))
                span = (623, 626) if increasing else (14, 17)
                scenes = ((Box(5, span[0], 9, span[1]), 1, ObservationId("texture")),)
                opaque = np.zeros((20, 19), dtype=bool)
                contour = opaque.copy()
                opaque[5:7, 5:9] = True
                contour[4, 5:9] = True
                self.assertTrue(_terminal_scene_contacts(collar, self.plan, scenes, opaque, contour))
                contour[4, 7] = False
                self.assertFalse(_terminal_scene_contacts(collar, self.plan, scenes, opaque, contour))

    def test_terminal_contour_requires_a_signed_connection_between_original_rays(self):
        source = np.empty((64, 13, 3), dtype=np.uint16)
        source[:28] = (1540, 0, 0)
        source[28:] = (51000, 49000, 47500)
        rays = tuple(StockFrontRay(ObservationId(f"native-ray:{trace}"), trace, FiniteInterval.exact(27.5))
                     for trace in (2, 6, 10))
        self.assertIsNotNone(observe_terminal_contour(
            source, 0, increasing=True, original_rays=rays, kernels=(4, 8, 2)))
        source[:, 8] = (51000, 49000, 47500)
        self.assertIsNone(observe_terminal_contour(
            source, 0, increasing=True, original_rays=rays, kernels=(4, 8, 2)))

    def test_local_contact_search_keeps_the_complete_outward_suffix(self):
        source = np.empty((64, 3), dtype=np.uint16)
        source[:28] = (1540, 0, 0)
        source[28:] = (51000, 49000, 47500)
        for short in (4, 5):
            np.testing.assert_array_equal(outward_stock_contacts(source, short, 8, 2, cut_limits=(28, 30)), (28,))
            self.assertFalse(outward_stock_contacts(source, short, 8, 2, cut_limits=(29, 30)).size)
        source[-1] = (51000, 255, 47500)
        self.assertFalse(outward_stock_contacts(source, 4, 8, 2, cut_limits=(28, 30)).size)

    def test_constant_terminal_palette_preserves_the_original_code_guard(self):
        palette = np.repeat([[1540, 0, 0]], 14, axis=0)
        planes = np.asarray(paired_stock_color_planes(palette))
        observed = _distance(np.asarray([(1540, 257, 0), (1540, 258, 0)]), planes)
        np.testing.assert_array_equal(observed, (0, 1))


if __name__ == "__main__":
    unittest.main()
