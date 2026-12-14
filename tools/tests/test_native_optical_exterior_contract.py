"""The source-bound exterior preserves all unexplained original pixels."""

from dataclasses import replace
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np

from x5crop.domain import Box, FiniteInterval, ObservationId
from x5crop.detection.photo_geometry.model import BoundaryAxis
from x5crop.detection.photo_geometry.native_aperture_rim import (
    NativeApertureRimContact, NativeRimRayPair, NativeRimRead,
    _half_step_rim_traces, _paired_rim_height, _physical_cell_rim_height,
)
from x5crop.detection.photo_geometry.native_clipped_optical_ordinals import _opaque_prefix
from x5crop.detection.photo_geometry.native_compartment_work import NativeCompartmentBudget
from x5crop.detection.photo_geometry.native_contact_separator_model import NativeOpticalRailSide
from x5crop.detection.photo_geometry.native_exterior_contrast import outward_stock_contacts
from x5crop.detection.photo_geometry.native_guarded_raster_height import _verify_overlapping_rail_medians
from x5crop.detection.photo_geometry.native_guarded_scene_aperture import _scene_reaches, _scene_root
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

    def test_multiple_pending_frames_keep_a_shared_optical_read_in_budget(self):
        from x5crop.detection.photo_geometry import native_exterior_cross_support as owner

        live = 123
        memory = live + 4096 + self.plan.temporary_byte_bound
        visits = self.plan.value_visit_bound
        span = FiniteInterval(120, 520)
        frame = SimpleNamespace(budget_supported=False)
        batch = SimpleNamespace(frame_scopes=(SimpleNamespace(domain=SimpleNamespace(source_extent=None)),))
        placement = SimpleNamespace(width_axis=BoundaryAxis.X)
        for n, capacity, reserved in ((2, memory, True), (2, memory - 1, False), (1, memory, False)):
            pending = tuple((i + 1, None, (placement,), span) for i in range(n))
            with (
                self.subTest(n=n, capacity=capacity),
                patch.object(owner, "_pending_optical_frames", return_value=pending),
                patch.object(owner, "optical_exterior_plan", return_value=self.plan),
                patch.object(owner, "apply_registered_exterior_support", return_value=(frame, (), False)) as local,
                patch.object(owner, "_collect_optical_exterior", return_value=None) as shared,
            ):
                _, stage = owner.collect_registered_exterior_support(batch, (placement,), (None,), ((0,),) * n,
                    (frame,) * n, size_proof=None, source_id="source", maximum_visits=visits + 7,
                    maximum_bytes=capacity, prior_live_bytes=live, observe=None, contact_separator_reads=(object(),))
                self.assertIsNone(stage)
                self.assertEqual(local.call_count, n)
                for call in local.call_args_list:
                    self.assertEqual(call.kwargs["maximum_visits"], 7 if reserved else visits + 7)
                    self.assertEqual(call.kwargs["maximum_bytes"], 0 if reserved else capacity - live - 4096)
                self.assertEqual(shared.call_args.args[7:9], (visits + 7, capacity - live - 4096))

    def test_literal_scan_rail_keeps_unknown_outward_pixels_and_unrelated_contacts(self):
        rgb = np.full((32, 3), 12000, dtype=np.uint16)
        rgb[16:] = (61000, 59000, 57000)
        self.assertEqual(_literal_prefix(rgb, 16, (2, 4, 1)), 15)
        self.assertIsNone(_literal_prefix(rgb, 12, (2, 4, 1)))
        rgb[-1, 2] = 12000
        self.assertIsNone(_literal_prefix(rgb, 16, (2, 4, 1)))

    def test_rim_height_uses_real_midpoints_and_withholds_an_uncovered_cell(self):
        def ray(trace, *, missing=False):
            contacts = tuple(NativeRimRead('', '', None if missing else NativeApertureRimContact(
                FiniteInterval(position - .1, position + .1), (0, 1), (), 256.0)) for position in (40, 70))
            return NativeRimRayPair(trace, *contacts)

        original_traces = tuple(range(40, 141, 10))
        original = tuple(ray(trace, missing=trace in (60, 120)) for trace in original_traces)
        shifted = _half_step_rim_traces(original)
        self.assertEqual(shifted, tuple(range(45, 136, 10)))
        template = SimpleNamespace(frame_height_px=FiniteInterval(25, 35))
        self.assertIsNone(_paired_rim_height(original, original_traces, template, self.plan))
        complete = tuple(ray(trace) for trace in shifted)
        self.assertIsNotNone(_physical_cell_rim_height(original, complete, template, self.plan))
        incomplete = tuple(ray(trace, missing=trace in (55, 65)) for trace in shifted)
        self.assertIsNone(_physical_cell_rim_height(original, incomplete, template, self.plan))
        self.assertIsNone(original[2].top.contact)
        self.assertIsNone(original[8].bottom.contact)

    def test_rim_height_checks_a_measured_side_even_when_its_opposite_is_missing(self):
        def contact(position):
            return NativeRimRead('', '', NativeApertureRimContact(
                FiniteInterval(position - .1, position + .1), (0, 1), (), 256.0))

        traces = tuple(range(40, 141, 10))
        rays = tuple(NativeRimRayPair(trace, contact(40), contact(70)) for trace in traces)
        only_top = replace(rays[2], bottom=NativeRimRead('', '', None))
        template = SimpleNamespace(frame_height_px=FiniteInterval(25, 35))
        self.assertIsNotNone(_paired_rim_height((*rays[:2], only_top, *rays[3:]), traces, template, self.plan,
                                               require_unpaired_consistency=True))
        inconsistent = replace(only_top, top=contact(56))
        self.assertIsNone(_paired_rim_height((*rays[:2], inconsistent, *rays[3:]), traces, template, self.plan,
                                            require_unpaired_consistency=True))

    def test_guarded_rim_rejects_a_rail_median_outside_shared_original_values(self):
        patch = np.full((3, 7, 3), 12000, dtype="<u2")
        patch[0, 4] = 13000
        medians = np.full((5, 2, 3), 12500, dtype="<u2")
        medians[3:5, 0] = 12000
        _verify_overlapping_rail_medians(patch, 2, 7, self.plan, 5, 0, 2, (medians.tobytes().hex(),))
        medians[2, 0, 0] = 11999
        with self.assertRaises(ValueError):
            _verify_overlapping_rail_medians(patch, 2, 7, self.plan, 5, 0, 2, (medians.tobytes().hex(),))

    def test_wide_aperture_scene_search_rejects_disconnected_pixels_on_both_sides(self):
        box = Box(0, 0, 120, 250)
        witnesses = (Box(10, 10, 15, 15), Box(54, 10, 59, 15), Box(98, 10, 103, 15))
        image = np.zeros((box.height, box.width, 3), dtype=np.uint16)
        image[5:109, 5:115] = 1000
        limits = np.zeros(3), np.full(3, 4000)
        for increasing in (True, False):
            with self.subTest(increasing=increasing):
                intervals = FiniteInterval(110, 200) if increasing else FiniteInterval(49, 139)
                oriented_witnesses = (witnesses if increasing else tuple(
                    Box(w.left, box.height - w.bottom, w.right, box.height - w.top) for w in witnesses))
                core = _scene_root(image if increasing else image[::-1], box, oriented_witnesses, *limits)
                self.assertIsNotNone(_scene_reaches(core, box, 60, intervals, increasing, 32, .07))
                disconnected = image.copy()
                disconnected[35:75] = 0
                rejected = _scene_root(disconnected if increasing else disconnected[::-1],
                                       box, oriented_witnesses, *limits)
                self.assertIsNone(_scene_reaches(rejected, box, 60, intervals, increasing, 32, .07))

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
