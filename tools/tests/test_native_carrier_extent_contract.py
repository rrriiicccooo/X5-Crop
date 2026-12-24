"""Check independent exterior support and complete original carrier protection."""

from dataclasses import replace
from types import SimpleNamespace
import unittest

import numpy as np

from x5crop.domain import FiniteInterval, ObservationId
from x5crop.detection.robust_statistics import twice_native_rgb_medians
from x5crop.detection.photo_geometry.native_exterior_cross_support import _outside_exterior_tiles
from x5crop.detection.photo_geometry.line_observations import PhysicalLineRegion
from x5crop.detection.photo_geometry.model import BoundaryAxis, BoundaryRole
from x5crop.detection.photo_geometry.native_carrier_extent import (
    CarrierExteriorPlan, CarrierSidePlan, observe_carrier_extent, validate_carrier_extent,
)
from x5crop.detection.photo_geometry.native_joined_carrier_extent import (
    CarrierColorCalibration, JoinedCarrierExtentPlan, observe_joined_carrier_extent, validate_joined_carrier_extent,
)
from x5crop.detection.photo_geometry.native_photo_exterior_front import PhotoExteriorRay
from x5crop.detection.photo_geometry.output_model import OutputBoundaryUse
from x5crop.detection.photo_geometry.template_output import _carrier_observed_aperture_limits


class NativeCarrierExtentTest(unittest.TestCase):
    def setUp(self):
        self.pixels = np.full((180, 120, 3), (62000, 63000, 61000), dtype=np.uint16)
        self.pixels[35:145] = (3000, 4500, 6000)
        self.pixels[45:135, 20:87] = (21000, 23500, 25000)
        top = CarrierSidePlan("top-query", FiniteInterval(20, 60), 75, 15, 4)
        bottom = replace(top, query_id="bottom-query")
        self.plan = CarrierExteriorPlan(180, (0, 120), FiniteInterval(10, 85), 10, (2, 4, 6, 8),
            ((ObservationId("registered-end"), 10),), top, bottom)

    def test_native_cell_medians_match_original_rgb_for_both_spatial_orders(self):
        rng = np.random.default_rng(3826)
        for count in (1, 2, 21, 22, 127, 128, 129, 130):
            rgb = rng.integers(0, 65536, (4, 5, count, 3), dtype=np.uint16)
            rgb[:, 0] = 65535
            rgb[:, 1, ::2] = 0
            rgb[:, 1, 1::2] = 65535
            rgb.flags.writeable = False
            for tiles in (rgb, rgb[:, ::-1, ::-1], rgb.swapaxes(1, 2)):
                for area in (False, True):
                    expected = 2 * np.median(tiles, axis=(1, 2) if area else 2)
                    actual = twice_native_rgb_medians(tiles, area=area)
                    self.assertEqual(actual.tobytes(), expected.astype('<u4').tobytes())

    def test_exterior_mask_keeps_closed_signed_bounds_for_every_channel_and_cell(self):
        tiles = np.full((5, 2, 8, 3), 12345, dtype=np.uint16)
        low = np.array([(-257, 0, 12345), (12345, 12345, 12345)], dtype=np.int32)
        high = np.array([(12345, 12345, 65792), (65535, 65535, 65535)], dtype=np.int32)
        for channel in range(3):
            tiles[channel, 0, channel, channel] = 65535
            tiles[channel, 1, channel, channel] = 0
        outward = tiles[::-1, :, ::-1]
        expected = np.any((outward < low[:, None]) | (outward > high[:, None]), axis=3)
        np.testing.assert_array_equal(_outside_exterior_tiles(outward, low, high), expected)

    def test_both_margins_replay_and_keep_material_within_the_original_photo(self):
        original = observe_carrier_extent(self.pixels, self.plan)
        self.assertIsNotNone(original)
        validate_carrier_extent(original, self.plan)
        self.pixels[21:23, 45:51] = (22000, 22000, 22000)
        extended = observe_carrier_extent(self.pixels, self.plan)
        self.assertIsNotNone(extended)
        validate_carrier_extent(extended, self.plan)
        self.assertLess(extended.protected_normal_interval_px.minimum,
                        original.protected_normal_interval_px.minimum)
        with self.assertRaisesRegex(ValueError, "connected native material"):
            validate_carrier_extent(replace(extended, top=replace(extended.top, first_material_row_px=35)), self.plan)

    def test_a_ribbon_must_connect_to_the_measured_exterior_of_the_photo(self):
        self.pixels[125:145, 99:] = (62000, 63000, 61000)
        self.assertIsNone(observe_carrier_extent(self.pixels, self.plan))

    def test_composition_keeps_raw_contact_beyond_the_two_verified_carrier_limits(self):
        from x5crop.detection.photo_geometry.template_output import _carrier_protected_footprint

        carrier = observe_carrier_extent(self.pixels, self.plan)
        frame = SimpleNamespace(canonical_source_polygon=((10., 48.), (85., 132.)))
        cross = SimpleNamespace(boundary_use=OutputBoundaryUse.ENCLOSING_SUPPORT_PAIR)
        placement = SimpleNamespace(cross_fit=cross, width_axis=BoundaryAxis.X)
        original = ((10., 5.), (85., 5.), (85., 175.), (10., 175.))
        kept = _carrier_protected_footprint(placement, frame, original, carrier,
                                           retained=FiniteInterval(15., 167.))
        self.assertEqual(set(kept), {(x, y) for x in (10., 85.) for y in (15., 167.)})
        with self.assertRaisesRegex(ValueError, 'original measurement domain'):
            _carrier_protected_footprint(placement, frame, original, carrier,
                                         retained=FiniteInterval(3., 172.))

    def test_one_verified_margin_preserves_the_opposite_source_limit(self):
        original = observe_carrier_extent(self.pixels, self.plan)
        single = replace(self.plan, measured_sides=(BoundaryRole.BOTTOM,))
        self.pixels[:30] = self.pixels[35, 0]
        observation = observe_carrier_extent(self.pixels, single)
        self.assertEqual(observation.protected_normal_interval_px,
                         FiniteInterval(-.5, original.protected_normal_interval_px.maximum))
        self.assertEqual(observation.bottom, original.bottom)
        self.assertIsNone(observation.top)
        self.assertLess(single.value_visit_bound, self.plan.value_visit_bound)
        validate_carrier_extent(observation, single)
        with self.assertRaisesRegex(ValueError, 'original measured sides'):
            replace(observation, top=original.top)

    def test_distinct_full_edge_responses_in_one_carrier_share_one_protection_limit(self):
        self.pixels[22:35] = (42000, 43000, 41000)
        self.pixels[145:158] = (42000, 43000, 41000)
        proof = observe_carrier_extent(self.pixels, self.plan)
        self.assertIsNotNone(proof)
        self.assertEqual(proof.protected_normal_interval_px, FiniteInterval(17.5, 161.5))
        validate_carrier_extent(proof, self.plan)

    def test_detached_full_edge_response_cannot_explain_the_same_carrier(self):
        self.pixels[22:26] = (42000, 43000, 41000)
        self.assertIsNone(observe_carrier_extent(self.pixels, self.plan))

    def test_carrier_caps_unmeasured_line_extensions_but_keeps_all_original_intervals(self):
        measured = observe_carrier_extent(self.pixels, self.plan)
        limits = measured.protected_normal_interval_px
        scope = SimpleNamespace(scope_id='frame-scope', registered_trace_coordinates_px=(20, 40, 60, 80),
            original_top_query=SimpleNamespace(query_id=self.plan.top.query_id),
            original_bottom_query=SimpleNamespace(query_id=self.plan.bottom.query_id))

        def binding(low, high):
            region = PhysicalLineRegion(60, ((low, -.07), (high, -.07), (high, .07), (low, .07)))
            intervals = (FiniteInterval(low, high), FiniteInterval(low - .7, high + .7))
            return SimpleNamespace(measurement_scope_id=scope.scope_id, effective_physical_line_region=region,
                trace_coordinates_px=(60, 70), effective_trace_coordinates_px=(60, 70),
                trace_position_intervals_px=intervals, effective_trace_position_intervals_px=intervals,
                fit_direction_interval_degrees=None, fit_interval_px=intervals[0])

        top, bottom = binding(33.5, 34.5), binding(130., 134.)
        fit = SimpleNamespace(direct_pair=True, boundary_use=OutputBoundaryUse.APERTURE_PAIR,
                              lane_reference_trace_px=60, direct_bindings=(top, bottom))
        placement = SimpleNamespace(photo_frame_measurement_scope=scope, width_axis=BoundaryAxis.X, cross_fit=fit)
        frame = SimpleNamespace(canonical_source_polygon=((10, 34), (85, 34), (85, 132), (10, 132)))
        self.assertLess(top.effective_physical_line_region.project(10).minimum, limits.minimum)
        self.assertEqual(_carrier_observed_aperture_limits(placement, frame, measured, limits), limits)

        raw = top.trace_position_intervals_px
        top.trace_position_intervals_px = (FiniteInterval(limits.minimum - .5, 34.5), raw[1])
        self.assertIsNone(_carrier_observed_aperture_limits(placement, frame, measured, limits))

        top.trace_position_intervals_px = raw
        top.effective_physical_line_region = PhysicalLineRegion(60, ((33.5, .07), (34.5, .07), (34.5, .08), (33.5, .08)))
        self.assertIsNone(_carrier_observed_aperture_limits(placement, frame, measured, limits))

    def test_original_core_and_connected_bent_continuation_protect_the_full_carrier(self):
        for first, height in ((90, 31), (100, 27), (110, 23)):
            self.pixels[height:35, first:first+10] = (3000, 4500, 6000)
        proof = observe_carrier_extent(self.pixels, self.plan)
        self.assertIsNotNone(proof)
        validate_carrier_extent(proof, self.plan)

        self.pixels[15:145, 99:100] = (62000, 63000, 61000)
        self.pixels[15:145, 109:110] = (62000, 63000, 61000)
        self.pixels[15:145, 90:99] = (62000, 63000, 61000)
        self.assertIsNone(observe_carrier_extent(self.pixels, self.plan))

    def test_single_join_can_only_retry_the_other_side_from_the_same_original_seam(self):
        from x5crop.detection.photo_geometry.native_exterior_cross_support import _joined_measurement_options

        both = JoinedCarrierExtentPlan(self.plan, self.plan, 30, (None, None))
        self.assertEqual(tuple(_joined_measurement_options(None)), ())
        self.assertEqual(tuple(_joined_measurement_options(both)), (both,))
        for role, opposite in ((BoundaryRole.TOP, BoundaryRole.BOTTOM), (BoundaryRole.BOTTOM, BoundaryRole.TOP)):
            single = replace(both, target=replace(self.plan, measured_sides=(role,)))
            first, second = _joined_measurement_options(single)
            self.assertIs(first, single)
            self.assertEqual(second, replace(both, target=replace(self.plan, measured_sides=(opposite,))))
            self.assertGreater(first.value_visit_bound + second.value_visit_bound, both.value_visit_bound)

    def test_join_replays_both_paid_body_slices_and_keeps_a_detached_original_mark(self):
        pixels = np.tile(self.pixels[:, :90], (1, 2, 1))
        pixels[29:31, 115:121] = (24000, 26000, 28000)
        rail = ObservationId('real-join')
        previous_plan = replace(self.plan, source_trace_interval=(0, 100), external_trace_cells=((rail, 9),),
                                body_trace_coordinates_px=(40, 60, 80))
        previous = observe_carrier_extent(pixels, previous_plan)
        target = replace(self.plan, source_trace_interval=(80, 180), protected_trace_interval_px=FiniteInterval(85, 175),
                         core_trace_cells=tuple(range(10)), external_trace_cells=((rail, 1),))
        calibration = CarrierColorCalibration(ObservationId('original-top'), tuple(
            PhotoExteriorRay(ObservationId(f'original-peak:{trace}'), trace, FiniteInterval(34.5, 35.5))
            for trace in previous_plan.body_trace_coordinates_px), 4, 4, 10, 35)
        plan = JoinedCarrierExtentPlan(previous_plan, target, 90, (calibration, None))
        read = observe_joined_carrier_extent(pixels, plan, prior=previous)
        self.assertIsNotNone(read)
        self.assertEqual(read.extent.protected_normal_interval_px.minimum, 24.5)
        self.assertEqual(read.protected_normal_interval_px.minimum, 28.5)
        self.assertEqual(read.prefixes[0].proved_exterior_row_count, 29)
        validate_joined_carrier_extent(read, plan, prior=previous)

        forged = replace(read.prefixes[0], proved_exterior_row_count=30)
        with self.assertRaisesRegex(ValueError, 'original RGB source samples'):
            validate_joined_carrier_extent(replace(read, prefixes=(forged, None)), plan, prior=previous)
        self.assertIsNone(observe_joined_carrier_extent(pixels, replace(plan, seam_column=80), prior=previous))


if __name__ == "__main__":
    unittest.main()
