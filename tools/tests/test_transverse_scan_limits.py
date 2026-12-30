"""Only the two measured compartments may relinquish duplicate stock."""

from dataclasses import replace
from types import SimpleNamespace as NS
import unittest

from x5crop.domain import FiniteInterval as Span
from x5crop.detection.photo_geometry.line_observations import PhysicalLineRegion
from x5crop.detection.photo_geometry.native_compartment_work import NativeCompartmentBudget
from x5crop.detection.photo_geometry.native_interior_scan import (
    InteriorScanRead, PairedScanLimits, _paired_limits, trim_measured_excess,
)


class PairedLimitsTest(unittest.TestCase):
    def setUp(self):
        self.traces = (10, 50, 90)
        self.frames = tuple((Span(a, b), Span(0., 100.))
                            for a, b in ((0, 130), (100, 260), (215, 375), (350, 490)))
        self.parts = [NS(ordinal=i, source_normal_extent_px=Span(a, b),
                         original_trace_bounds=tuple((t, Span(a, b)) for t in self.traces))
                      for i, (a, b) in enumerate(((5, 99), (108, 225), (243, 368), (380, 480)), 1)]
        self.contacts = [NS(trace_intervals=(Span(x-1, x+1),)*3,
                            region=PhysicalLineRegion(50., ((x, .04),)))
                         for x in (115., 220., 250., 360.)]
        self.work = NativeCompartmentBudget("test", "lane", available_value_visits=1000000,
                                           persistent_input_bytes=0, maximum_temporary_bytes=1000000)

    def limits(self):
        return _paired_limits(self.frames, self.parts, self.traces, 2, self.contacts, 101, 2, 100, self.work)

    def test_full_compartments_and_slanted_alternatives_keep_their_own_sides(self):
        self.contacts[1].trace_intervals = (Span(219., 221.), Span(220., 231.), Span(221., 222.))
        self.contacts[2].region = PhysicalLineRegion(50., ((250., .04), (247., .06)))
        # Midline sum 248.5 + 360 stops trimming before the projected limit.
        self.assertEqual(self.limits().lengths[1], Span(233.5, 375))
        # Move the far edge. Project to the outside of the first pixel,
        # then include two pixels each for unsampled tilt and transition.
        self.contacts[3].region = PhysicalLineRegion(50., ((368., .04),))
        self.contacts[3].trace_intervals = (Span(367., 369.),)*3
        limits = self.limits()
        frames = limits.apply(self.frames)
        near = 247. + .06*(-.5-50.) - 2 - 2
        self.assertEqual([x for x, _ in frames], [Span(0, 130), Span(100, 235), Span(near, 375), Span(350, 490)])
        self.assertEqual([y for _, y in frames], [y for _, y in self.frames])
        scan = InteriorScanRead("00", "00", guard=2, frame_extents=self.frames, paired_limits=limits)
        self.assertEqual(scan.frame_extents, self.frames)
        with self.assertRaises(ValueError):
            replace(scan, paired_limits=replace(limits, first_ordinal=1))
        with self.assertRaises(ValueError):
            replace(scan, paired_limits=PairedScanLimits(2, (Span(99, 235), Span(240, 375))))

    def test_shared_content_cannot_be_reassigned_to_one_side(self):
        self.parts[1].source_normal_extent_px = Span(108, 260)
        self.parts[2].original_trace_bounds = tuple((t, Span(215, 368)) for t in self.traces)
        self.assertIsNone(self.limits())

    def test_no_trim_on_conflict_missing_traces_or_insufficient_budget(self):
        self.traces = (10, 51, 90)
        self.assertIsNone(self.limits())
        self.traces = (10, 50, 90)
        self.contacts[1].trace_intervals = (Span(219., 248.),)*3
        self.assertIsNone(self.limits())
        self.contacts[1].trace_intervals = (Span(219., 221.),)*2
        self.assertIsNone(self.limits())
        self.contacts[1].trace_intervals = (Span(219., 221.),)*3
        self.work.remaining_visits = 0
        self.assertIsNone(self.limits())
        self.assertFalse(self.work.exhausted)

    def test_do_not_take_space_from_narrower_side_when_wider_side_is_locked(self):
        old = Span(10., 160.)
        self.assertEqual(trim_measured_excess(old, Span(18., 160.), Span(20., 25.), Span(130., 134.)), old)
        self.assertEqual(trim_measured_excess(old, Span(18., 136.), Span(20., 25.), Span(130., 134.)),
                         Span(10., 144.5))
