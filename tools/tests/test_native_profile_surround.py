"""Independent sizing, original dark margins and the obligations they cannot remove."""

from dataclasses import replace
from types import SimpleNamespace as Row
import unittest
from unittest.mock import patch

import numpy as np
from scipy.ndimage import label

from x5crop.domain import EvidenceState, FiniteInterval as Span, ObservationId as Id
from x5crop.detection.photo_geometry import native_profile_surround as surround
from x5crop.detection.photo_geometry.model import BoundaryAxis
from x5crop.detection.photo_geometry.native_clipped_optical_ordinals import _rgb_bytes
from x5crop.detection.photo_geometry.native_compartment_work import NativeCompartmentBudget
from x5crop.detection.photo_geometry.native_profile_height import _measure_chords, _positive_depth
from x5crop.detection.photo_geometry.native_profile_segment import _connected_depths
from x5crop.detection.photo_geometry.native_profile_width import _first_rise, width_controls
from x5crop.detection.photo_geometry.template_cross_model import CrossLongitudinalProjectionFailureKind
from x5crop.detection.photo_geometry.template_strip_output import _covered_side


def budget(visits=10**9):
    return NativeCompartmentBudget("source", "lane", available_value_visits=visits,
        persistent_input_bytes=0, maximum_temporary_bytes=10**9)


class OriginalMarginTest(unittest.TestCase):
    def setUp(self):
        self.source = np.full((660, 150, 3), 1500, dtype=np.uint16)
        self.source[50:610, 42:108] = 8000
        self.query = Row(lane_id="lane", query_id="q", boundary_axis=BoundaryAxis.X, trace_positions_px=(55, 75, 95))
        self.template = Row(count=6, frame_width_px=Span(70., 100.), pitch_px=Span(100., 130.))
        side = Row(prefix_depth=41, outer_depths=(42, 42), outward_rgb_maximum=(1500,)*3)
        cores = tuple((x, x+12) for x in (122, 222, 322, 522))
        self.walls = tuple(Row(first=x, material=np.ones((12, 150), bool), sides=(side, side)) for x, _ in cores)
        self.blocks = tuple(_rgb_bytes(self.source[a:b]) for a, b in cores)
        self.segment = Row(ordinal=4, cores=cores, core=(420, 424), connected_depths=(50, 100), departure=Id("end"))
        self.height = Row(measured_height_px=Span(48., 56.), observation_ids=(Id("high"), Id("low")))

    def measure(self, work=None, saved=None):
        return surround.measure_surround(self.source if saved is None else None, self.source.shape[:2],
            self.query, self.template, self.walls, self.blocks, self.segment, self.height, (4, 8, 1),
            work or budget(), saved)

    def test_replay_requires_all_masks_and_the_original_physical_order(self):
        work = budget()
        read = self.measure(work)
        scan = read.protection
        self.assertEqual(scan.intervals[1], (Span(121.5, 233.5), Span(39.5, 109.5)))
        self.assertEqual(scan.intervals[3][0].maximum, scan.walls[3].maximum)
        self.assertEqual(scan.intervals[4][0].minimum, scan.walls[3].minimum)
        self.assertEqual(read, self.measure(saved=read))
        self.assertIsNone(self.measure(budget(work.steps[0].value_visit_bound-1)))
        self.assertRaises(ValueError, self.measure, saved=replace(read, borders=read.borders[:-1]))
        self.assertRaises(ValueError, self.measure, saved=replace(read, borders=read.borders*2))
        self.assertRaises(ValueError, replace, scan, height_ids=(scan.departure, scan.height_ids[1]))
        self.assertRaises(ValueError, replace, scan, domains=scan.domains[::-1])
        self.assertRaises(ValueError, replace, scan, walls=scan.walls[::-1])
        self.segment.connected_depths = None
        self.assertIsNone(self.measure())

    def test_single_pixel_and_broken_contact_cannot_disappear_into_a_fit(self):
        # A weak departure trips just the pixel guard. A brighter one
        # also trips the complete 3x3 window starting one row earlier.
        self.source[150, 32, 0] = 1900
        self.assertEqual(self.measure().protection.intervals[1][1].minimum, 30.5)
        self.source[150, 32, 0] = 8200
        self.assertEqual(self.measure().protection.intervals[1][1].minimum, 29.5)
        self.source[145:157, :60] = 1500
        self.assertIsNone(self.measure().protection)
        self.source[145:157, 42:60] = 8000
        self.source[400:420, :20] = 8000
        self.assertIsNone(self.measure().protection)

    def test_tiled_windows_keep_the_original_last_row_and_cross_block_sums(self):
        field = self.source[:31, :60].copy()
        field[:, 30:] = 8000
        field[30, 23] = 9800
        args = (31, 60, ((1000,)*3, (2000,)*3, 25*3000, 0), 8, 2)
        ref = surround._reference(field, 60, 2)
        _, first, run = surround._border(field, *args, None)
        with patch.object(surround, "SPEC", Row(maximum_streaming_block_pixels=60*14)):
            self.assertEqual(ref, surround._reference(field, 60, 2))
            masks, a, b = surround._border(field, *args, None)
            self.assertEqual(len(masks.exterior), 4)
            self.assertEqual(a[-1], 21)
            for _, i, j in ((masks, a, b), surround._border(None, *args, masks)):
                np.testing.assert_array_equal(i, first)
                np.testing.assert_array_equal(j, run)
            self.assertRaises(ValueError, surround._border, None, *args, replace(masks, interior=masks.interior[:-1]))

    def test_local_side_needs_its_own_support_and_registered_domains(self):
        scan = self.measure().protection
        projection = Row(state=EvidenceState.UNAVAILABLE, template_domain_count=6, required_independent_domain_count=3,
            failure_kind=CrossLongitudinalProjectionFailureKind.COMPLETE_TEMPLATE_DOMAIN_SUPPORT_UNAVAILABLE,
            supported_domain_ordinals_by_candidate=((1, 2, 3),), supporting_observation_ids=(Id("side"),))
        side = Row(role_authorized=True, has_independent_spatial_support=True, observation_id=Id("side"))
        fit = Row(longitudinal_projection_authority=projection, direct_bindings=(side,))
        self.assertTrue(_covered_side(scan, fit))
        self.assertFalse(_covered_side(None, fit))
        side.has_independent_spatial_support = False
        self.assertFalse(_covered_side(scan, fit))
        side.has_independent_spatial_support = True
        projection.supported_domain_ordinals_by_candidate = ((1, 2),)
        self.assertFalse(_covered_side(scan, fit))
        projection.supported_domain_ordinals_by_candidate = ((1, 2, 3),)
        projection.failure_kind = CrossLongitudinalProjectionFailureKind.TEMPLATE_EXTENT_UNBRACKETED
        self.assertFalse(_covered_side(scan, fit))

    def test_chords_require_two_pairs_on_each_side_and_all_scheduled_reads(self):
        traces = (144, 154, 164, 184, 194, 204)
        self.source[140:210, 44:106] = 15000
        def measure(saved=None, work=None):
            return _measure_chords(self.source if saved is None else None, (660, 150), self.query, traces,
                self.walls, self.blocks, Span(48., 56.), (4, 8, 1), 60, work or budget(), saved)
        work = budget()
        read = measure(work=work)
        self.assertTrue(53 < read.measured_height_px.minimum < 54)
        self.assertEqual(read.measured_height_px.maximum, 56)
        self.assertEqual(read, measure(read))
        self.assertIsNone(measure(work=budget(work.steps[0].value_visit_bound-1)))
        self.assertRaises(ValueError, measure, replace(read, chords=read.chords[:-1]))
        self.source[140:160, 44:106] = 8000
        self.assertIsNone(measure().measured_height_px)
        self.source[140:210, 42:108] = 15000
        self.assertIsNone(measure().measured_height_px)

    def test_no_later_rise_can_replace_the_first_or_supply_a_missing_wall(self):
        self.assertEqual(width_controls(6, None), ((2, 0), (5, 3)))
        self.assertEqual(width_controls(6, 4), ((2, 0), (3, 1)))
        self.assertEqual(width_controls(6, 3), ((2, 0), (5, 2)))
        self.assertFalse(width_controls(5, 2))
        rgb = np.full((25, 3), 1000.)
        rgb[8:] = 2200.
        rgb[8:10] = ((1500., 1200., 1200.), (1700., 1500., 1500.))
        self.assertIsNone(_first_rise(rgb, rgb[:2], 4, 6))
        self.assertEqual(_first_rise(rgb, rgb[:2], 4, 6, allow_gradual=True), 8)
        rgb[9, 1:] = 1210.
        self.assertIsNone(_first_rise(rgb, rgb[:2], 4, 6, allow_gradual=True))
        raw = np.full((30, 5, 3), 1000.)
        raw[1:6] = 3000.
        raw[16:] = 4000.
        self.assertIsNone(_positive_depth(raw, np.full(3, 2000.), 4, 8))

    def test_half_cores_must_share_the_same_real_connected_material(self):
        mask = np.zeros((6, 80), bool)
        mask[:, 12:72] = True
        def depths():
            return _connected_depths(label(mask)[0], (16, 40, 62))
        self.assertEqual(depths(), (12, 71))
        mask[:2, 35] = False
        self.assertIsNone(depths())
        mask[:2, 35] = True
        mask[2:4, :] = False
        self.assertIsNone(depths())
