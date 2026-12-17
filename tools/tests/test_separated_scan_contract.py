"""Photographic coverage must survive edge uncertainty and prove every apparent end cell."""

from dataclasses import replace
from types import SimpleNamespace as Row
import unittest

import numpy as np

from x5crop.domain import Box, FiniteInterval as Span, ObservationId
from x5crop.detection.photo_geometry.model import BoundaryAxis
from x5crop.detection.photo_geometry.native_separated_coverage import (
    SeparatedProtection, _cut_confirmed, _cut_pixels, _outer_depths, _terminal_limit, _visible,
)
from x5crop.detection.photo_geometry.output_model import OutputBoundaryUse
from x5crop.detection.photo_geometry.template_cross_model import CrossFitStatus
from x5crop.detection.photo_geometry.template_family_membership import MembershipState


class FilmEndContract(unittest.TestCase):
    def setUp(self):
        self.end = Row(box=Box(0, 120, 100, 180), high=True, rgb=(0, 8, 20))
        self.data = np.full((180, 100, 3), self.end.rgb, dtype=np.uint16)
        for i in range(100):
            start = 45+i//2
            self.data[:start-8, i] = 900
            self.data[start-8:start, i] = 9000
        self.cell = Box(40, 60, 44, 65)

    def confirmed(self, end, read, cell):
        return _cut_confirmed(read, end, 0 if end.high else 180, (5, 8, 2), np.full(3, 2000), (cell,))

    def test_entire_witness_must_belong_to_the_slanted_lip(self):
        cut = _cut_pixels(self.data, self.end, 0, 8)
        self.assertTrue(self.confirmed(self.end, cut, self.cell))
        self.assertFalse(self.confirmed(self.end, cut, Box(40, 57, 44, 65)))
        self.assertFalse(self.confirmed(self.end, cut, Box(40, 60, 44, 66)))
        other = Row(box=Box(0, 0, 100, 60), high=False, rgb=self.end.rgb)
        reverse = _cut_pixels(self.data[::-1], other, 180, 8)
        self.assertTrue(self.confirmed(other, reverse, Box(40, 115, 44, 120)))
        self.assertFalse(self.confirmed(other, reverse, Box(40, 114, 44, 120)))

    def test_possible_photo_edge_or_hole_in_the_plateau_keeps_the_cell(self):
        cut = _cut_pixels(self.data, self.end, 0, 8)
        self.assertFalse(self.confirmed(self.end, replace(cut, plateau_starts=(65,)*100), self.cell))
        self.data[96, 3, 2] += 1
        self.assertFalse(self.confirmed(self.end, _cut_pixels(self.data, self.end, 0, 8), self.cell))
        self.data[96, 3, 2] -= 1
        self.data[38:46, 3, 0] = 900
        self.assertFalse(self.confirmed(self.end, _cut_pixels(self.data, self.end, 0, 8), self.cell))

    def test_one_remote_non_background_pixel_expands_the_entire_transverse_requirement(self):
        palette = np.array([65000, 64400, 64000], dtype=np.uint16)
        source = np.full((134, 70, 3), palette, dtype=np.uint16)
        source[10:128, 10:62] = 30000
        def read():
            return _visible(_outer_depths(source, palette), 134, 70, 20, 3)
        self.assertEqual(read(), Box(10, 30, 62, 148))
        source[65, 65, 0] -= 1
        self.assertEqual(read(), Box(10, 30, 66, 148))
        source[65, 2, 1] -= 1
        self.assertIsNone(read())
        with self.assertRaises(ValueError):
            _visible("00", 134, 70, 0, 3)

    def test_terminal_wall_retains_physical_peaks_and_does_not_borrow_photo_width(self):
        response = Row(extent=Span(90., 108.))
        link = Row(width=Row(terminal=response), high=True)
        self.assertEqual(_terminal_limit(link, 100, 90, 110, 9), 123)
        response.extent = Span(62., 128.)
        self.assertEqual(_terminal_limit(link, 100, 90, 110, 9), 133)
        link.high = False
        self.assertEqual(_terminal_limit(link, 100, 90, 110, 9), 58)
        response.extent = Span(90., 108.)
        self.assertEqual(_terminal_limit(link, 100, 90, 110, 9), 77)


class FullScanCrossContract(unittest.TestCase):
    def test_original_and_later_model_intervals_only_expand_each_other(self):
        pairs = tuple((Span(float(a), float(a+100)), Span(2., 80.)) for a in (25, 110, 200))
        scan = SeparatedProtection("s", "lane", BoundaryAxis.X, (340, 84), 1, pairs,
            tuple(map(ObservationId, ("t", "u"))), Span(56., 62.), ())
        def fit(left, right):
            return Row(template=Row(count=3, direction=1), model_full_role_intervals_px=tuple(
                Span.exact(float(x)) for x in (left, 111, 122, 190, 220, right)))
        scope = Row(input_context=Row(scale_px_per_mm=Span.exact(74.)))
        producer = Row(input_fit=fit(22, 285), projected_fit=fit(39, 310))
        args = (scope, producer, None, None, None, None, fit(39, 285))
        result = scan.with_original_models(*args)
        self.assertTrue(scan.contains_scan(result))
        self.assertLess(result[0][0].minimum, 22.)
        self.assertGreater(result[-1][0].maximum, 310.)
        producer.projected_fit = fit(39, 339)
        self.assertEqual(scan.with_original_models(*args), ())

    def test_cannot_borrow_a_height_or_ignore_a_competing_cross(self):
        ids = tuple(map(ObservationId, ("a", "b")))
        pairs = tuple((Span(float(a), float(a+32)), Span(2., 80.)) for a in (0, 30, 60))
        scan = SeparatedProtection("s", "lane", BoundaryAxis.X, (100, 84), 1, pairs,
            tuple(map(ObservationId, ("t", "u"))), Span(56., 62.), ())
        pair = Row(direct_pair=True, boundary_use=OutputBoundaryUse.APERTURE_PAIR,
                   direct_bindings=(1, 2), bound_observation_ids=ids)
        cross = Row(status=CrossFitStatus.RESOLVED, best=pair, runner_up=None,
                    aperture_aspect_ratio_authority=Row(blocks_cross_resolution=False))
        height = Row(extent_projection_px=lambda: Span(56., 61.), observation_ids=ids)
        ctx = Row(competition=cross, membership_state=MembershipState.COMPLETE,
                  membership_scope_states=(MembershipState.COMPLETE,), membership_projection_complete=True,
                  local_refinements_closed=False, source_scan_geometry=Row(height_state=height),
                  cross_input=Row(template=Row(count=3, direction=1)))
        self.assertTrue(scan.supports(ctx))
        self.assertFalse(replace(scan, height=Span(57., 62.)).supports(ctx))
        self.assertFalse(replace(scan, height_ids=ids).supports(ctx))
        self.assertFalse(replace(scan, direction=-1).supports(ctx))
        with self.assertRaises(ValueError):
            replace(scan, intervals=pairs[::-1])
        cross.runner_up = pair
        self.assertFalse(scan.supports(ctx))
        cross.runner_up = None
        ctx.membership_scope_states = ()
        self.assertFalse(scan.supports(ctx))
