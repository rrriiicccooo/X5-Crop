"""Ordered strip metrology must retain the dark stock and both true photo edges."""

from dataclasses import replace
from types import SimpleNamespace as Row
import unittest

import numpy as np

from x5crop.domain import Box, FiniteInterval as Span, ObservationId
from x5crop.detection.photo_geometry.line_observations import PhysicalLineRegion
from x5crop.detection.photo_geometry.native_separated_rim import consistent_rim_height
from x5crop.detection.photo_geometry.native_strip_end import measure_strip_end
from x5crop.detection.photo_geometry.native_strip_rim import measure_strip_rim
from x5crop.detection.photo_geometry.native_transverse_contact import TransverseContact


class OrderedStripRimTests(unittest.TestCase):
    def setUp(self):
        self.source = np.full((200, 300, 3), 60000, dtype=np.uint16)
        self.source[:, 30:270] = 5000
        # The image is brighter than the minimum of the general scanner
        # palette but strictly below the local scanner on every ray.
        self.source[:, 45:255] = 55000
        self.query = Row(query_id="registered", trace_axis_scale_px_per_mm=Span.exact(20.))
        self.template = Row(direction=1, frame_height_px=Span(200., 220.), frame_width_px=Span(181., 190.))
        self.traces = tuple(range(40, 161, 20))
        self.partition = Row(compartments=(None, Row(ordinal=2, source_normal_extent_px=Span(0., 199.)), None))
        side = Row(outward_rgb_minimum=(46000,)*3, outward_rgb_maximum=(64000,)*3)
        self.walls = (Row(sides=(side, side)),)*2
        self.hull = np.array([(1,0,0,-6000), (-1,0,0,4000), (0,1,0,-6000),
                              (0,-1,0,4000), (0,0,1,-6000), (0,0,-1,4000)], dtype=float)

    def measure(self, saved=None, *, limit=None, spectra=()):
        self.bill = []

        def reserve(*args, **kwargs):
            self.bill.append((args, kwargs))
            return limit is None or len(self.bill) <= limit

        return measure_strip_rim(self.source if saved is None else None, self.source.shape[:2], self.query,
            self.template, self.traces, self.partition, self.walls, self.hull, Row(reserve=reserve), saved, spectra=spectra)

    def test_spectral_departure_retains_the_first_plateau_and_the_same_signed_channel(self):
        self.source[:, 45:255] = (2000, 34000, 29000)
        self.assertIsNone(self.measure().measured_height_px)
        spectra = self.hull, self.hull
        read = self.measure(spectra=spectra)
        self.assertTrue(read.measured_height_px.contains(210.))
        item = read.attempts[0].spectra[0]
        self.assertEqual(item.rising_channels, (1, 2))
        self.assertIsNone(item.original_contact)
        billed = self.bill
        self.assertEqual(self.measure(read, spectra=spectra), read)
        self.assertEqual(billed, self.bill)
        self.assertIsNone(self.measure(spectra=spectra, limit=5).measured_height_px)
        # Switch the only rising channel between the two kernels.
        self.source[:, 45:50] = (2000, 34000, 2000)
        self.source[:, 50:55] = (2000, 2000, 34000)
        self.assertIsNone(self.measure(spectra=spectra).measured_height_px)
        self.source[:, 50:55] = 5000
        self.assertIsNone(self.measure(spectra=spectra).measured_height_px)

    def test_bright_colour_requires_opposite_order_from_the_local_scanner(self):
        spectra = self.hull, self.hull
        self.source[:, 45:255] = (40000, 40000, 56000)
        self.source[:, :30] = self.source[:, 270:] = (61000, 60000, 55000)
        read = self.measure(spectra=spectra)
        self.assertTrue(read.measured_height_px.contains(210.))
        self.assertEqual(read.attempts[0].spectra[0].bright_channel, 2)
        self.source[:, :30] = (55000, 55000, 55000)
        self.assertIsNone(self.measure(spectra=spectra).measured_height_px)
        self.source[:, :30] = (61000, 60000, 55000)
        self.source[:, 45:255, 1] = 60000
        self.assertIsNone(self.measure(spectra=spectra).measured_height_px)

    def test_terminal_trace_requires_the_entire_image_back_to_the_inner_face(self):
        source = self.source.transpose(1, 0, 2)
        traces = self.traces
        normal = self.query.trace_axis_scale_px_per_mm
        query = Row(query_id=ObservationId('q'), trace_positions_px=traces,
                    trace_axis_scale_px_per_mm=normal, boundary_axis_scale_px_per_mm=normal)
        start = TransverseContact(((45,),)*len(traces), (Span(44., 45.),)*len(traces), traces,
                                  PhysicalLineRegion(99.5, ((44.5, 0.),)))
        template = Row(direction=1, count=3, frame_width_px=Span(200., 220.))
        departures = Row(faces=(Row(role_index=4, contact=start),))

        def measure(saved=None):
            self.bill = []
            def reserve(*args, **kwargs):
                self.bill.append((args, kwargs))
                return True
            return measure_strip_end(source if saved is None else None, source.shape[:2], query, template,
                self.walls, departures, (self.hull, self.hull), self.hull, Row(reserve=reserve), saved)

        read = measure()
        self.assertEqual(read.face.role_index, 5)
        self.assertEqual(read.through_traces, traces)
        paid = self.bill
        self.assertEqual(measure(read), read)
        self.assertEqual(self.bill, paid)
        source[150:153] = 5000
        self.assertIsNone(measure().face)
        source[150:153] = 55000
        source[270:, 38:43] = 5000
        self.assertIsNone(measure().face)
        self.assertIsNone(measure().rays[0].contact)

    def test_real_rims_have_their_own_height_and_replay_cost(self):
        read = self.measure()
        self.assertTrue(read.measured_height_px.contains(210.))
        self.assertEqual(len(read.observation_ids), 2)
        self.assertEqual(len(read.attempts[0].supplemental_rays), len(self.traces)-1)
        paid = self.bill
        self.assertEqual(self.measure(read), read)
        self.assertEqual(self.bill, paid)
        attempt, = read.attempts
        ray = attempt.original_rays[0]
        column = ray.top.original_column_hex
        changed = replace(ray.top, original_column_hex=column[:600]+"0000"+column[604:])
        altered = replace(attempt, original_rays=(replace(ray, top=changed), *attempt.original_rays[1:]))
        with self.assertRaises(ValueError):
            self.measure(replace(read, attempts=(altered,)))

    def test_height_beside_a_closing_gap_needs_two_other_walls_and_original_texture(self):
        gap = Row(ordinal=3, closing=object(), cores=((0, 10), (190, 200)))
        walls = tuple(Row(sides=wall.sides, first=a, material=range(a, b))
                      for (a, b), wall in zip(gap.cores, self.walls, strict=True))
        field = Row(ordinal=2, source_normal_extent_px=Span(9.5, 189.5), witness_indices=(0, 1))
        partition = Row(compartments=(None, field, Row(ordinal=3), None), unassigned=())
        witnesses = [(Box(50, 46, 60, 57), 1, None), (Box(50, 144, 60, 155), 1, None)]

        def read(saved=None):
            self.bill = []
            def reserve(*args, **kwargs):
                self.bill.append((args, kwargs))
                return True
            return measure_strip_rim(self.source if saved is None else None, self.source.shape[:2], self.query,
                self.template, self.traces, partition, walls, self.hull, Row(reserve=reserve), saved,
                spectra=(self.hull, self.hull), partial_gap=gap, closing_cells=witnesses)

        proof = read()
        self.assertTrue(proof.measured_height_px.contains(210.))
        self.assertEqual([a.physical_ordinal for a in proof.attempts], [2])
        paid = self.bill
        self.assertEqual(read(proof), proof)
        self.assertEqual(self.bill, paid)
        partition.unassigned = (Row(intersected_ordinals=(1, 2)),)
        self.assertIsNone(read().measured_height_px)
        partition.unassigned = ()
        witnesses[1] = (witnesses[1][0], 2, None)
        self.assertIsNone(read().measured_height_px)
        witnesses[1] = (Box(50, 118, 60, 155), 1, None)
        self.assertIsNone(read().measured_height_px)
        gap.ordinal = 2
        self.assertIsNone(read().measured_height_px)

    def test_extra_chords_cannot_replace_all_the_original_pairs_on_one_side(self):
        from x5crop.detection.photo_geometry.native_strip_rim import _measure_cell, _Rim, SPEC
        scale = self.query.trace_axis_scale_px_per_mm.maximum
        plan = _Rim((SPEC.local_window_px(scale), SPEC.broad_material_window_px(scale),
                    SPEC.transition_gap_px(scale)), 112, 300, (64000,)*3)
        rays = tuple(range(50, 160, 20))
        def attempt():
            return _measure_cell(self.source, 2, self.traces, rays, plan, np.array([46000]*3), self.hull,
                self.template, Row(reserve=lambda *a, **kw: True), (), (), inner_only=False, bracketed=True)
        self.assertTrue(attempt().measured_height_px.contains(210.))
        for trace in self.traces[:3]:
            self.source[trace, :60] = 60000
        result = attempt()
        self.assertEqual(len(result.supplemental_rays), len(rays))
        self.assertIsNone(result.measured_height_px)

    def test_no_skipping_an_earlier_run_or_using_scanner_as_the_photo(self):
        for start, end, value in ((30,45,60000), (45,255,60000), (10,15,5000), (47,50,5000)):
            with self.subTest(start=start):
                saved = self.source.copy()
                self.source[:, start:end] = value
                self.assertIsNone(self.measure().measured_height_px)
                self.source = saved

    def test_supplements_cannot_replace_an_end_or_cover_a_missing_original_region(self):
        self.source[:50, :60] = 60000
        self.assertIsNone(self.measure().measured_height_px)
        self.source[:50] = self.source[60]
        self.source[70:110, 240:] = 60000
        self.assertIsNone(self.measure().measured_height_px)

    def test_unpaired_surviving_edges_must_also_fit(self):
        self.source[95:106, 240:] = 60000
        self.assertIsNotNone(self.measure().measured_height_px)
        self.source[95:106, 45:51] = 5000
        self.assertIsNone(self.measure().measured_height_px)

    def test_exhaustion_or_conflicting_second_measurement_supplies_no_height(self):
        self.assertIsNone(self.measure(limit=6).measured_height_px)
        first, = self.measure().attempts
        other = replace(first, physical_ordinal=3, measured_height_px=Span(210., 215.))
        result = consistent_rim_height(self.query, (first, other), "strip-rim")
        self.assertIsNone(result.measured_height_px)
        self.assertFalse(result.observation_ids)
