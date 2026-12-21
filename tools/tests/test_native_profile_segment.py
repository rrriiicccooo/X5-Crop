"""A partial strip has authority only at measured sites and never fills an aperture."""

from dataclasses import replace
from types import SimpleNamespace as Row
import unittest

import numpy as np
from scipy.ndimage import label

from x5crop.domain import FiniteInterval as Span, ObservationId as Id
from x5crop.detection.photo_geometry.line_observations import PhysicalLineRegion
from x5crop.detection.photo_geometry.native_compartment_work import NativeCompartmentBudget
from x5crop.detection.photo_geometry.native_profile_segment import (
    StockSegment, _dark_side, _flanks, _supported_segment,
)
from x5crop.detection.photo_geometry.native_profile_stock import (
    ProfileSeed, _interrupted_bands, _observed_walls,
)
from x5crop.detection.photo_geometry.native_paired_exterior import _outside_rails, _rail_limits


class PartialStockTest(unittest.TestCase):
    def test_two_seed_searches_cannot_substitute_for_a_missing_wall(self):
        template = Row(count=5, frame_width_px=Span(80., 100.), pitch_px=Span(100., 140.))
        runs = ((100, 120), (220, 240), (460, 480))
        rgb = np.full((4, 600, 3), 25000, dtype=np.uint32)
        for a, b in runs:
            rgb[:, a:b] = (3000, 3000, 12000)
        seeds = tuple(ProfileSeed(Id(f"end:{a}"), (Id(f"start:{a}"),), (Id(f"rise:{a}"),), a+4, b-4)
                      for a, b in runs[1:])
        def read(pair=seeds, registered=runs):
            return _interrupted_bands(rgb, pair, template, 600, 4, 1, registered)
        self.assertEqual(read(), (runs, 3))
        self.assertFalse(read(seeds[::-1]))
        self.assertFalse(read(registered=((100, 120), (220, 230), (460, 480))))
        rgb[:, 340:360] = 4000
        self.assertFalse(read())

    def test_dark_exterior_requires_each_column_both_scales_and_all_channels(self):
        rgb = np.full((8, 70, 3), 1200, dtype=np.uint16)
        mask = np.zeros(rgb.shape[:2], dtype=bool)
        rgb[:, 20:50] = 9000
        mask[:, 20:50] = True
        def read():
            return _dark_side(rgb, mask, 4, 8, 2)
        self.assertEqual(read().outer_depths, (20, 20))
        rgb[4, 8:12, 2] = 9000
        self.assertIsNone(read())
        rgb[4, 8:12, 2] = 1200
        mask[4, 20:23] = False
        self.assertIsNone(read())

    def test_wall_replay_and_exterior_polarity(self):
        source = np.full((480, 180, 3), 1600, dtype=np.uint16)
        source[:, 42:130] = (14000, 12000, 10000)
        query = Row(trace_positions_px=(50, 80, 100, 125))
        profile = np.full((4, 240, 3), (28000, 24000, 20000), dtype=np.uint32)
        bands = ((100, 120), (220, 240), (340, 360))
        def read(saved=None, dark=True, visits=10**8):
            budget = NativeCompartmentBudget("s", "l", available_value_visits=visits,
                                            persistent_input_bytes=0, maximum_temporary_bytes=10**8)
            result = _observed_walls(source if saved is None else None, source.shape[:2], query,
                                     bands, (4, 8, 2), profile, budget, saved, None, dark_surround=dark)
            return result, budget.steps
        data, cost = read()
        self.assertIsNotNone(data)
        replay, charged = read(Row(divider_rgb_hex=data[2]))
        self.assertEqual(replay[2], data[2])
        self.assertEqual(charged, cost)
        self.assertIsNone(read(visits=sum(s.value_visit_bound for s in cost)-1)[0])
        self.assertIsNone(read(dark=False)[0])
        limits = _rail_limits(data[1], data[2], 180, 4, 8, dark=True)
        scene = np.full((8, 3), 30000)
        self.assertTrue(_outside_rails(scene, scene[0], limits))
        scene[5, 1] = 1600
        self.assertFalse(_outside_rails(scene, scene[0], limits))

    def test_one_component_requires_every_intervening_row_and_all_original_medians(self):
        traces = (10, 25, 40, 55, 70, 85)
        mask = np.zeros((6, 100), dtype=bool)
        mask[:, 35:90] = True
        rgb = np.full((6, 50, 3), 2000, dtype=np.uint32)
        planes = np.column_stack((np.eye(3), np.full(3, -1000.)))
        def read():
            return _supported_segment(label(mask)[0], rgb, planes, traces, (20, 26), (6, 12, 2))
        self.assertEqual(read(), traces[2:])
        mask[3:, 48] = False
        self.assertFalse(read())
        mask[:, 48] = True
        rgb[2, 10, 1] = 5000
        self.assertFalse(read())
        rgb[2, 10, 1] = 2000
        mask[:, :35] = True
        self.assertFalse(read())

    def test_real_return_peak_and_rise_are_both_required(self):
        traces = (10, 25, 40, 55, 70, 85)
        def peak(t, x, sign):
            return Row(query_id="q", trace_coordinate_px=t, transition_id=Id(f"{t}:{x}"),
                       physical_position_interval_px=Span(x-.5, x+.5), polarity=sign,
                       left_tone_mean=5000-sign, right_tone_mean=5000+sign)
        left = tuple(peak(t, 30, -1) for t in traces)
        right = tuple(peak(t, 60, 1) for t in traces[2:])
        edge = Row(transition_ids=tuple(p.transition_id for p in left), trace_coordinates_px=traces,
                   physical_line_region=PhysicalLineRegion(48., ((30., 0.),)))
        group = Row(query=Row(query_id="q"), transitions=left+right[:1], broad_material_transitions=right[1:])
        raw = {p.transition_id: p for p in left+right}
        profile = np.full((6, 100, 3), 30000, dtype=np.uint32)
        profile[:, 30:60] = 2000
        def read():
            return _flanks(edge, group, raw, traces, traces[2:], (42, 46), profile, (4, 8, 1), 50)
        self.assertEqual(tuple(t for t, _ in read()), traces[2:])
        profile[2, 60:70] = 2000
        self.assertFalse(read())
        profile[2, 60:70] = 30000
        group.transitions, group.broad_material_transitions = left, right
        self.assertFalse(read())
        group.transitions = left+right
        group.broad_material_transitions = (peak(70, 44, 1),)
        self.assertFalse(read())

    def test_no_unobserved_trace_inherits_a_local_bound(self):
        segment = StockSegment(2, ((20, 30), (100, 110), (140, 150)), 100, (62, 68), "0000"*1800,
                               Id("end"), ((40, (Id("a"),)), (85, (Id("b"),))), (40, 55, 70, 85))
        self.assertEqual(segment.at_trace(10), segment.shared)
        self.assertEqual(segment.at_trace(50), segment.shared)
        self.assertLess(segment.at_trace(55).width, segment.shared.width)
        self.assertLess(segment.shared.minimum, 61.5)
        self.assertGreater(segment.shared.maximum, 67.5)
        for attrs in (dict(ordinal=3), dict(core=(63, 69)), dict(traces=(55, 70, 85)),
                      dict(returns=segment.returns[:1]*2), dict(original_rgb_hex="0000")):
            with self.assertRaises(ValueError):
                replace(segment, **attrs)
        with self.assertRaises(ValueError):
            segment.extent(101, 10, 90)
