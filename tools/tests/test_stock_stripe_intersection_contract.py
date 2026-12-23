from types import SimpleNamespace as Row
import unittest

import numpy as np

from x5crop.domain import Box, FiniteInterval, ObservationId, PositiveInterval
from x5crop.detection.photo_geometry.native_compartment_work import NativeCompartmentBudget
from x5crop.detection.photo_geometry.native_film_material import paired_stock_color_planes
from x5crop.detection.photo_geometry.native_guarded_scene_rays import _interior_scene_plan
from x5crop.detection.photo_geometry.native_interior_size import _complete_profile, _face_rows
from x5crop.detection.photo_geometry.native_stock_partition import (
    _stock_interval_registration, _stock_trace_sampling, intersect_stock_stripes, stock_candidate_runs, stock_stripe_medians,
)


class StripeIntersectionTests(unittest.TestCase):
    def setUp(self):
        scale = PositiveInterval(45., 50.)
        self.query = Row(trace_positions_px=(24, 68, 112, 156),
                         boundary_axis_scale_px_per_mm=scale, trace_axis_scale_px_per_mm=scale)
        self.stock = Row(planes=paired_stock_color_planes(np.full((2, 3), 8000.)))
        radius, self.step, _ = _stock_trace_sampling(self.query, (512, 184))
        self.pixels = np.full((36*self.step, 184, 3), 8000, dtype=np.uint16)
        for trace, rows in zip(self.query.trace_positions_px,
                               (range(0, 20, 2), (3, 6, 10, 19), (20, 21), (26, 30)), strict=True):
            for y in rows:
                self.pixels[y*self.step:(y+1)*self.step, trace-radius:trace+radius+1, 1] = 14000
        self.params = dict(minimum_length=self.step, row_intervals=((0, 16), (18, 36)))

    @staticmethod
    def budget(limit=10**9):
        return NativeCompartmentBudget('source', 'lane', available_value_visits=limit,
                                       maximum_temporary_bytes=10**8, persistent_input_bytes=0)

    def _read(self, work, replay=None):
        return intersect_stock_stripes(self.pixels if replay is None else None, self.pixels.shape[:2],
                                       self.query, self.stock, work, replay=replay, **self.params)

    def test_fill_only_unread_face_rows_and_verify_original_rgb_medians(self):
        intervals = ((1, 35),)
        shape = self.pixels.shape[:2]
        s = self.step
        radius = _stock_trace_sampling(self.query, shape)[0]
        kernels = (2*radius, 4*s, s)
        template = Row(pitch_px=FiniteInterval(8*s, 9*s), frame_width_px=FiniteInterval(7*s, 8*s))
        runs, encoded = intersect_stock_stripes(self.pixels, shape, self.query, self.stock, self.budget(),
            minimum_length=s, row_intervals=intervals)
        plan = Row(cores=tuple(((i-1)*s, (i+1)*s) for i in (5, 16, 27)), width_controls=((2, 0), (3, 1)), runs=runs)
        wanted = _face_rows(plan.cores, plan.width_controls, kernels, template, 36)

        def read(work, saved=None):
            return _complete_profile(self.pixels if saved is None else None, shape, self.query, template,
                self.stock, plan, kernels, intervals, encoded, s, work,
                None if saved is None else Row(extra_medians_hex=saved))

        work, replay = self.budget(), self.budget()
        rgb, extra = read(work)
        dense = stock_stripe_medians(self.pixels, self.query, None)
        self.assertTrue(extra)
        self.assertLess(len(extra), 24*int(wanted.sum())*len(self.query.trace_positions_px))
        np.testing.assert_array_equal(rgb[:, wanted], dense[:, wanted])
        self.assertTrue(wanted[0])
        self.assertTrue(np.all(rgb[:, -1] > 2*65535))
        restored, saved = read(replay, extra)
        np.testing.assert_array_equal(restored, rgb)
        self.assertEqual((saved, replay.steps), (extra, work.steps))
        for invalid in (extra[24:], extra+'0'*24, 'f'*24+extra[24:]):
            with self.assertRaises(ValueError):
                read(self.budget(), invalid)
        visits = sum(row.value_visit_bound for row in work.steps)
        self.assertIsNone(read(self.budget(visits-1)))
        plan.runs = (*runs, (999, 1000))
        self.assertIsNone(read(self.budget()))

    def test_original_row_numbers_and_every_surviving_or_first_failing_median_replay(self):
        expected, dense = _stock_interval_registration(self.pixels, self.query, self.stock, self.budget(),
                                                      **self.params)
        work = self.budget()
        runs, encoded = self._read(work)
        self.assertTrue(runs)
        self.assertEqual(runs, expected)
        self.assertLess(len(encoded), len(dense))
        replay = self.budget()
        self.assertEqual(self._read(replay, encoded), (runs, encoded))
        self.assertEqual(work.steps, replay.steps)
        for invalid in (encoded[:-24], encoded+'0'*24, 'f'*24+encoded[24:]):
            with self.assertRaises(ValueError):
                self._read(self.budget(), invalid)
        cost = sum(step.value_visit_bound for step in work.steps)
        self.assertIsNone(self._read(self.budget(cost-1)))

    def test_all_supported_or_all_rejected_and_mixed_width_stripes(self):
        random = np.random.default_rng(185)
        for array in (8000, 15000, random.integers(6800, 9200, self.pixels.shape, dtype=np.uint16)):
            self.pixels[:] = array
            runs, _ = _stock_interval_registration(self.pixels, self.query, self.stock, self.budget(),
                                                   **self.params)
            self.assertEqual(self._read(self.budget())[0], runs)

    def test_compressed_stripes_share_original_medians_with_the_sustained_read(self):
        def measure(replay=None):
            medians = np.full((4, 34, 3), 131071, dtype=np.uint32)
            runs, saved = intersect_stock_stripes(self.pixels if replay is None else None,
                self.pixels.shape[:2], self.query, self.stock, self.budget(), replay=replay,
                trace_medians=medians, **self.params)
            return runs, saved, medians
        runs, saved, medians = measure()
        self.assertEqual((runs, saved), self._read(self.budget()))
        self.assertEqual(medians[0, 0, 1], 28000)
        self.assertTrue(np.all(medians[1:, 0] == 131071))
        self.assertTrue(np.all(medians[:, 1] == 16000))
        self.assertTrue(np.array_equal(measure(saved)[2], medians))

    def test_a_sloping_band_only_schedules_reads_and_cannot_span_an_unseen_row(self):
        values = np.full((4, 36, 3), 48000, dtype='<u4')
        for i, first in enumerate((8, 9, 10, 11)):
            values[i, first:first+3] = 16000
        def runs(radius):
            return stock_candidate_runs(self.query, self.pixels.shape[:2], self.stock, values.tobytes().hex(),
                minimum_length=self.step, trace_search_radius=radius)
        self.assertFalse(runs(0))
        self.assertEqual(runs(2), ((9*self.step, 13*self.step),))
        values[:, 11] = 48000
        self.assertTrue(all(not a <= 11*self.step < b for a, b in runs(2)))
        values[2] = 48000
        self.assertFalse(runs(2))
        with self.assertRaises(ValueError):
            stock_candidate_runs(self.query, self.pixels.shape[:2], self.stock, values[:, :32].tobytes().hex(),
                row_intervals=((0, 16), (18, 34)), trace_search_radius=2)

    def test_only_registered_wholly_assigned_scene_cells_covering_the_trace_are_measured(self):
        part = Row(ordinal=2, source_normal_extent_px=FiniteInterval(0., 800.), witness_indices=(0, 1, 2, 3))
        cells = tuple((ObservationId(f'cell:{i}'), Box(60, y, 77, y + 18))
                      for i, y in enumerate((50, 20, 740, 770, 230)))
        plan = _interior_scene_plan((part,), cells, self.query.trace_positions_px)
        self.assertEqual([(ordinal, trace, identity) for ordinal, trace, identity, *_ in plan],
                         [(2, 68, cells[1][0]), (2, 68, cells[3][0])])
