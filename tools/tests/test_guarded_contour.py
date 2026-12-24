"""A retained original compartment may tighten only on its own measured wall."""

from dataclasses import replace
from types import SimpleNamespace as NS
import unittest

import numpy as np

from x5crop.domain import FiniteInterval as Span, ObservationId
from x5crop.detection.photo_geometry.line_observations import PhysicalLineRegion
from x5crop.detection.photo_geometry.native_compartment_work import NativeCompartmentBudget
from x5crop.detection.photo_geometry.native_guarded_contour import measure_guarded_contour
from x5crop.detection.photo_geometry.native_photo_material_membership import _pack


class GuardedContourTest(unittest.TestCase):
    def setUp(self):
        self.traces = (12, 28, 44)
        self.image = np.full((120, 57, 3), 2400, dtype=np.uint16)
        self.image[40:80] = 100
        self.mask = self.image[:, :, 0] == 100
        self.refs = tuple(NS(radius_px=r, planes=((1., 0., 0., -100.),)) for r in (3, 6))
        self.edge = ObservationId("edge")
        self.keys = tuple(ObservationId(f"point:{t}") for t in self.traces)
        self.span = Span(-.5, 56.5)
        self.limit = 10**8

    def run_read(self, dark=False, *, replay=None, visits=None, memory=None, shift=0, ignore_last=False):
        left = NS(original_trace_bounds=tuple((t, Span(0., 39.5)) for t in self.traces))
        right = NS(original_trace_bounds=tuple((t, Span(79.5, 119.5)) for t in self.traces))
        divider = NS(material_mask_hex=_pack(self.mask),
            plan=NS(left_ids=(self.edge,), right_ids=(self.edge,), read_interval=(0, 120)))
        coordinate = (39.5 if dark else 79.5) + shift
        region = PhysicalLineRegion(28., ((coordinate, 0.),))
        edge = NS(physical_line_region=region, sequence_connection_constraint=None,
                  transition_ids=self.keys[:-1] if ignore_last else self.keys)
        raw = {k: NS(trace_coordinate_px=t, physical_position_interval_px=Span.exact(coordinate))
               for t, k in zip(self.traces, self.keys, strict=True)}
        self.work = NativeCompartmentBudget("src", "lane",
            available_value_visits=self.limit if visits is None else visits, persistent_input_bytes=0,
            maximum_temporary_bytes=self.limit if memory is None else memory)
        return measure_guarded_contour(None if replay is not None else self.image, divider, 1, dark,
            left, right, self.span, Span(-.5, 119.5), Span(coordinate-12., coordinate+12.),
            {self.edge: edge}, raw, self.refs, 2, 8, self.image.shape[:2], self.work, replay=replay)

    def test_all_peaks_and_signed_reads_with_replay_in_both_directions(self):
        for dark, limit in ((False, 65.5), (True, 53.5)):
            read = self.run_read(dark)
            self.assertEqual(read.matching_edge_ids, (self.edge,))
            self.assertEqual(read.protected_limit_px, limit)
            self.assertEqual(self.run_read(dark, replay=read), read)
            with self.assertRaises(ValueError):
                self.run_read(dark, replay=replace(read, original_rgb_hex=read.original_rgb_hex[:-4]))
            altered = replace(read, original_rgb_hex="0"*len(read.original_rgb_hex))
            self.assertIsNone(self.run_read(dark, replay=altered).protected_limit_px)

    def test_every_region_requires_contact_and_consistent_raw_edges(self):
        self.assertIsNone(self.run_read(shift=5))
        self.assertIsNone(self.run_read(ignore_last=True))
        self.mask[79, 27:30] = False
        self.assertIsNone(self.run_read())

    def test_failed_reads_are_paid_and_missing_budget_keeps_the_old_protection(self):
        self.image[80:, 22:35, 1] = 100
        result = self.run_read()
        self.assertIsNone(result.protected_limit_px)
        step, = self.work.steps
        self.assertGreater(step.new_retained_byte_bound, 0)
        self.assertIsNone(self.run_read(visits=step.value_visit_bound-1))
        self.assertFalse(self.work.exhausted)
        self.assertIsNone(self.run_read(memory=step.live_byte_bound-1))
        self.assertEqual(self.work.steps, [])
