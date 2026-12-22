"""Independent inward measurements on a strip with registered stock and two scene orders."""

from dataclasses import replace
from types import SimpleNamespace as Row
import unittest

import numpy as np

from x5crop.domain import Box, FiniteInterval as Span
from x5crop.detection.photo_geometry.native_clipped_optical_ordinals import _rgb_bytes
from x5crop.detection.photo_geometry.native_compartment_work import NativeCompartmentBudget
from x5crop.detection.photo_geometry.native_projected_width import (
    _first_positive, _terminal_sites, beyond_neighbor, measure_projected_width,
)


class ProjectedWidthTest(unittest.TestCase):
    def setUp(self):
        self.image = np.full((1400, 300, 3), 18000, dtype=np.uint16)
        self.walls = tuple(Row(first=x, material=np.ones((10, 300), bool), original_stock_columns=(20, 280))
                           for x in (100, 530, 960))
        for wall in self.walls:
            self.image[wall.first:wall.first+10] = 6000
        traces = (50, 100, 150, 200, 250)
        self.query = Row(query_id="width", lane_id="lane", trace_positions_px=traces,
                         boundary_axis_scale_px_per_mm=Span(39., 40.), trace_axis_scale_px_per_mm=Span(39., 40.))
        self.template = Row(count=4, direction=1, frame_width_px=Span(380., 440.),
                            pitch_px=Span(400., 455.), gap_prior_px=Span(1., 60.))
        self.planes = (np.column_stack((np.eye(3), np.full(3, -6500.))),)*3
        self.stock = np.full(3, 6500)
        self.rails = (np.array([54000]*3+[-2000]*3), np.array([62000]*3+[2000]*3),
                      np.full(3, 53000), np.full(3, 52000))
        self.texture = Row(projected_band=Row(columns=(0, 1400), transverse=Span(10., 290.)),
                           projected_chain=(1, 2, 3, 4), projected_height=Row(rim=Row(attempts=())),
                           projected_ends=Row(chains=tuple(
                               tuple(Row(cell=Box(t, x, t+5, x+5), scene_parent_id=(x, t))
                                     for x in (50, 300, 700, 1300)) for t in (90, 210))),
                           confirmed=tuple(Row(cell=Box(t-2, 1100, t+3, 1110), trace=t, region=r,
                                               ordinal=4, separate_from_stock=True, scene_parent_id=t)
                                           for r, t in enumerate(traces[::2])))

    def measure(self, replay=None, visits=10**9):
        self.work = NativeCompartmentBudget("source", "lane", available_value_visits=visits,
                                           persistent_input_bytes=0, maximum_temporary_bytes=10**8)
        return measure_projected_width(None if replay else self.image, self.image.shape[:2], self.query,
            self.template, self.texture, self.walls,
            tuple(_rgb_bytes(self.image[w.first:w.first+10]) for w in self.walls),
            self.planes, self.stock, self.rails, self.work, replay)

    def test_originals_two_distinct_photos_and_no_reselection(self):
        read = self.measure()
        self.assertEqual(tuple(f.ordinal for f in read.faces), (2, 3))
        self.assertEqual(tuple(p.width_px for p in read.evidence.pairs), (Span(400., 440.),)*2)
        self.assertEqual(read.terminal_sites, ((), (0, 1, 2)))
        self.assertEqual(read, self.measure(read))
        with self.assertRaises(ValueError):
            self.measure(replace(read, sites=read.sites[:-1]))
        with self.assertRaises(ValueError):
            replace(read, faces=read.faces[:1]*2)
        with self.assertRaises(ValueError):
            replace(read, terminal_sites=((), (0, 1, 1)))
        self.image[465:530] = 6000
        weak = self.measure()
        self.assertIsNone(weak.evidence)
        self.assertTrue(any(s.role_index == 3 and s.positive is None for s in weak.sites))
        self.assertEqual(weak.terminal_sites, ((), ()))

    def test_first_local_hit_must_pass_the_full_width_and_color_checks(self):
        strip = self.image[110:180, 48:53]
        def read():
            return _first_positive(strip, np.full(3, 6000), self.planes, self.stock, self.rails, (10, 20, 2))
        self.assertEqual(read(), 0)
        strip[15, 0] = 6100
        self.assertIsNone(read())
        strip[15, 0] = 57000
        self.assertIsNone(read())
        strip[:10] = (18000, 6000, 6000)
        strip[10:] = 18000
        self.assertIsNone(read())

    def test_disjoint_height_samples_and_limited_work(self):
        self.texture.projected_height.rim.attempts = (
            Row(physical_ordinal=3, original_rays=(), supplemental_rays=(Row(trace=560),)),)
        read = self.measure()
        self.assertIsNone(read.evidence)
        self.assertFalse(any(s.role_index == 4 for s in read.sites))
        planning = self.work.steps[0].value_visit_bound
        self.assertIsNone(self.measure(visits=planning))
        self.assertTrue(self.work.exhausted)
        self.assertIsNone(self.measure(visits=1))
        self.assertTrue(self.work.exhausted)

    def test_terminal_needs_three_regions_and_widest_tilted_neighbor(self):
        read = self.measure()
        box = self.texture.confirmed[0].cell
        face = read.faces[-1]
        self.assertTrue(beyond_neighbor(True, face, box, 300, 440., .07, 5))
        self.assertFalse(beyond_neighbor(True, face, box, 300, 540., .07, 5))
        self.assertFalse(beyond_neighbor(True, face, box, 300, 440., 1., 5))
        self.assertTrue(beyond_neighbor(False, read.faces[0], Box(40, 20, 45, 25), 300, 440., .07, 5))
        self.texture.confirmed = self.texture.confirmed[:2]
        self.assertFalse(_terminal_sites(True, read.faces, self.texture, self.query.trace_positions_px,
                                         300, self.template.frame_width_px, 5))
