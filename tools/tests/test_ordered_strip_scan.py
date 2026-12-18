"""An ordered strip must bound all visible pixels independently of the ranked Cross pairs."""

from dataclasses import replace
from types import SimpleNamespace as Row
import unittest

import numpy as np

from x5crop.domain import Box, EvidenceState, FiniteInterval as Span
from x5crop.detection.photo_geometry.line_observations import PhysicalLineRegion
from x5crop.detection.photo_geometry.model import BoundaryAxis
from x5crop.detection.photo_geometry.native_optical_compartments import _ridge_run
from x5crop.detection.photo_geometry.native_strip_scan import (
    StripAperture, StripScanProtection, _black_bridge, _entry_attached, _exit_attached,
)
from x5crop.detection.photo_geometry.template_photo_frame_collection import PhotoFrameInterpretationScope
from x5crop.detection.photo_geometry.template_retained_proposal_capacity import retained_source_proposal_count
from x5crop.detection.photo_geometry.template_strip_output import (
    StripMemberProtection, strip_history_bounds, strip_review_only, strip_witnesses_covered,
)


class StripScanTests(unittest.TestCase):
    def setUp(self):
        self.kernels = (6, 12, 2)
        self.blank = Box(48, 10, 152, 300)
        self.region = PhysicalLineRegion(100., ((307., 0.), (311., 0.)))
        self.edge = Row(physical_line_region=self.region)
        self.normal = Span(20., 180.)
        self.scan = StripScanProtection("source", "lane", BoundaryAxis.X, (800, 200),
            tuple((Span(i, i+149.), self.normal) for i in (290., 440., 590.)), ("left", "right"),
            ("first", "second"), ("top", "bottom"), Span(130., 145.),
            (StripAperture(2, Span(410., 618.), Span(42., 158.), ()),), 2)

    def test_ridge_extends_only_on_same_channel_and_stops_at_first_break(self):
        rgb = np.full((11, 200, 3), 60000, dtype=np.uint16)
        rgb[:, 30:170] = 4000
        rgb[:, 34:36, 0] = 9000
        stock = np.zeros(rgb.shape[:2], dtype=bool)
        stock[:, 36:170] = True
        classified = stock.copy()
        classified[:, 30:34] = True
        side = Row(outward_rgb_minimum=(55000,)*3, outer_depths=(28, 32))
        paid = []

        def observe():
            return _ridge_run(Row(short_kernel=2, exterior_kernels=self.kernels), rgb, stock, classified,
                (side, side), (65535,)*3, range(len(rgb)), Row(reserve=lambda *args: not paid.append(args)))

        self.assertEqual(observe(), tuple((r, 36, 30) for r in range(len(rgb))))
        self.assertLess(sum(step[1] for step in paid), 512*stock.size)
        rgb[6, 34:36] = (4000, 9000, 4000)
        self.assertEqual(observe(), tuple((r, 36, 30) for r in range(6)))
        stock[3] = False
        self.assertEqual(observe(), tuple((r, 36, 30) for r in range(3)))

    def test_black_bridge_needs_two_signed_rails_and_every_original_column(self):
        pixels = np.zeros((12, 200, 3), dtype=np.uint16)
        pixels[:, :30] = pixels[:, -30:] = 60000
        self.assertEqual(_black_bridge(pixels, self.blank, self.kernels), (30, 170))
        pixels[1, 99, 2] = 1
        self.assertIsNone(_black_bridge(pixels, self.blank, self.kernels))
        pixels[1, 99, 2] = 0
        pixels[:, -30:] = 0
        self.assertIsNone(_black_bridge(pixels, self.blank, self.kernels))

    def test_one_bad_entry_row_blocks_the_entire_field(self):
        entry = np.zeros((36, 200, 3), dtype=np.uint16)
        entry[9:] = 2000
        self.assertTrue(_entry_attached(entry, 30, 170, 300, self.edge, self.kernels))
        for i in (30, 111, 169):
            entry[4, i, 0] = 1
            self.assertFalse(_entry_attached(entry, 30, 170, 300, self.edge, self.kernels))
            entry[4, i, 0] = 0
        entry[15, 31, 1] = 0
        self.assertFalse(_entry_attached(entry, 30, 170, 300, self.edge, self.kernels))

    def test_tail_keeps_last_departure_even_off_the_registered_rays(self):
        pixels = np.full((56, 200, 3), 60000, dtype=np.uint16)
        pixels[:30] = 4000
        traces = (33, 98, 162)

        def measure():
            tail = pixels[24:]
            limits = np.stack((tail.min(axis=1), tail.max(axis=1)), axis=1)
            return _exit_attached(limits, pixels[:, traces], (50000,)*3, (63000,)*3,
                                  280, traces, self.edge, self.kernels)

        self.assertEqual(measure(), 6)
        pixels[42, 22, 0] = 49999
        self.assertEqual(measure(), 19)
        pixels[51, 22, 0] = 49999
        self.assertIsNone(measure())

    def test_unassigned_witness_must_be_protected_on_every_intersected_side(self):
        witness = Row(witness_index=0, intersected_ordinals=(1,))
        read = Row(partition=Row(unassigned=(witness,)), roles=Row(original_witnesses=((Box(50, 335, 60, 360), 0),)),
                   signed_strip_order=Row(confirmed=()))
        self.assertTrue(strip_witnesses_covered(self.scan, read))
        witness.intersected_ordinals = (1, 2)
        self.assertFalse(strip_witnesses_covered(self.scan, read))
        witness.intersected_ordinals = ()
        self.assertFalse(strip_witnesses_covered(self.scan, read))

    def test_changed_role_and_out_of_source_history_fail_closed(self):
        def binding(name, pos):
            line = Row(observation_id=name, physical_line_region=self.region,
                physical_position_offset_px=Span.exact(0.), sequence_connection_constraint=None,
                fit_direction_interval_degrees=Span(-1., 1.), reference_trace_px=100.)
            return Row(observation_id=name, line_evidence=line, full_position_interval_px=pos)

        first = binding("a", Span(299., 303.))
        old = Row(template=1, role_bindings=(binding("a", Span(282., 307.)), None))
        current = Row(template=1, role_bindings=(first, binding("b", Span(430., 436.))))
        bounds = strip_history_bounds(self.scan, (old, current), ())
        self.assertLess(bounds[0].minimum, 282.)
        old.role_bindings = (binding("a", Span(-1., 280.)), None)
        self.assertFalse(strip_history_bounds(self.scan, (old, current), ()))
        old.role_bindings = (binding("other", Span(299., 303.)), None)
        self.assertFalse(strip_history_bounds(self.scan, (old, current), ()))

    def test_alternate_can_only_expand_and_cannot_drop_a_slot(self):
        other = (((280., 10.), (410., 160.)), ((459., 25.), (575., 182.)), ((592., 25.), (755., 150.)))
        lengths = tuple(x for x, _ in self.scan.intervals)
        plan = StripMemberProtection(self.scan, lengths, other)
        self.assertEqual(plan.intervals, ((Span(280., 439.), Span(10., 180.)), (lengths[1], Span(20., 182.)),
                                          (Span(590., 755.), self.normal)))
        self.assertFalse(replace(plan, alternate_mandatory=other[:-1]).intervals)
        self.assertFalse(replace(plan, original_lengths=(Span(299., 439.), *lengths[1:])).intervals)

    def test_only_a_failed_review_can_coexist_and_both_count(self):
        divider = Row(connected_optical=Row(strip_scan=Row(protection=self.scan)))
        common = Row(placement_id="h", budget_supported=False, photo_frame_cross=Row(
            interpretation_scope=PhotoFrameInterpretationScope.RETAINED_BEST_REVIEW))
        authority = Row(placement_id="h", state=EvidenceState.UNAVAILABLE)
        self.assertTrue(strip_review_only(divider, common, authority))
        self.assertFalse(strip_review_only(None, common, authority))
        common.budget_supported = True
        self.assertFalse(strip_review_only(divider, common, authority))
        common.budget_supported = False
        authority.state = EvidenceState.SUPPORTED
        self.assertFalse(strip_review_only(divider, common, authority))
        self.assertEqual(retained_source_proposal_count(("a",), independent_review_count=0,
                                                        has_common_output=True, has_common_phase=True), 3)
        with self.assertRaises(ValueError):
            retained_source_proposal_count(tuple("abcd"), independent_review_count=30,
                                           has_common_output=True, has_common_phase=True)
