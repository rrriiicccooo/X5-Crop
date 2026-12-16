"""A strip profile may request an original read, never substitute for a measured wall."""

from dataclasses import replace
from types import SimpleNamespace as Record
from unittest import TestCase

import numpy as np

from x5crop.domain import Box, EvidenceState, FiniteInterval, ObservationId
from x5crop.detection.photo_geometry.line_observations import PhysicalLineRegion
from x5crop.detection.photo_geometry.model import BoundaryAxis, BoundaryEvidenceState, BoundaryRole
from x5crop.detection.photo_geometry.native_compartment_work import NativeCompartmentBudget
from x5crop.detection.photo_geometry.native_connected_divider_ordinals import (
    _inside_registered_stock, _ordered_literal_stock_origins,
)
from x5crop.detection.photo_geometry.native_divider_terminal_scene import _attached_terminal_scenes
from x5crop.detection.photo_geometry.native_separator_face_extension import _original_face
from x5crop.detection.photo_geometry.native_strip_registration import (
    closed_dark_bands, missing_stock_windows, paired_stock_cores, paired_stock_origins,
    register_strip_windows, shared_width_possible, transverse_stock_contrast, transverse_stock_origins,
)
from x5crop.detection.photo_geometry.observation_types import (
    BoundaryEdgeMeasurementBasis, SeparatorBandMeasurementBasis, SeparatorMaterialPolarity,
)


class StripRegistrationTest(TestCase):
    def setUp(self):
        scale = FiniteInterval.exact(40.)
        self.query = Record(trace_positions_px=(10, 30, 50), query_id="query", lane_id="lane",
                            boundary_axis=BoundaryAxis.X, trace_axis_scale_px_per_mm=scale,
                            boundary_axis_scale_px_per_mm=scale)
        self.rgb = np.full((3, 120, 3), 40000, dtype='<u4')
        self.rgb[:, 52:68] = 4000
        self.groups = ((0,), (1,), (2,))
        self.template = Record(frame_width_px=FiniteInterval(118., 122.), gap_prior_px=FiniteInterval(0., 40.))
        self.shape = (240, 60)
        self.band = Record(measurement_basis=SeparatorBandMeasurementBasis.CROSS_HEIGHT_AGGREGATE,
                           material_polarity=SeparatorMaterialPolarity.DARK, evidence_state=BoundaryEvidenceState.SUPPORT,
                           material_support_region_count=3, left_edge_observation_id="a", right_edge_observation_id="b")
        self.edges, self.raw, self.aliases = [], {}, []
        for name, coordinate, sign in (("a", 105., -1), ("b", 135., 1)):
            identity = ObservationId("direct-" + name)
            self.aliases.append(Record(state=EvidenceState.SUPPORTED, support_observation_id=name,
                                       final_edge_observation_id=identity, compatible_existing_edge_ids=(identity,)))
            keys = tuple(name + str(t) for t in self.query.trace_positions_px)
            for key in keys:
                self.raw[key] = Record(query_id="anchor", polarity=sign)
            self.edges.append(Record(observation_id=identity, measurement_basis=BoundaryEdgeMeasurementBasis.DIRECT_TRACE,
                transition_ids=keys, polarity=sign, trace_coordinates_px=self.query.trace_positions_px,
                full_direction_interval_degrees=FiniteInterval.exact(0.),
                physical_line_region=PhysicalLineRegion(30., ((coordinate, 0.),))))

    def windows(self, plans=()):
        return missing_stock_windows(self.query, self.shape, self.edges, self.raw, (self.band,),
                                     self.aliases, plans, 40.)

    def measured_stock_band(self):
        band = self.band
        band.measurement_basis = SeparatorBandMeasurementBasis.DIRECT_TRACE
        band.observation_id = 'stock'
        band.material_contrast_interval = FiniteInterval(10, 14)
        band.gap_interval_px = FiniteInterval(26, 34)
        band.left_edge_observation_id, band.right_edge_observation_id = (e.observation_id for e in self.edges)
        band.transition_ids = tuple(self.raw)
        for key, ray in self.raw.items():
            ray.trace_coordinate_px = int(key[1:])
            ray.physical_position_interval_px = FiniteInterval.exact(105 if ray.polarity < 0 else 135)
            ray.transition_id = key
        return band

    def test_one_face_sample_stays_inside_every_registered_opposite_interval(self):
        band = self.measured_stock_band()
        edges = {e.observation_id: e for e in self.edges}
        for edge in self.edges:
            face = _original_face(edge, self.raw)
            def inside(first=106, past=135):
                windows = ((10, 107, 116), (30, first, past), (50, 121, 135))
                return _inside_registered_stock(self.shape, face, windows, (band,), edges, self.raw)
            self.assertTrue(inside())
            self.assertFalse(inside(105))
            self.assertFalse(inside(past=136))
            self.raw["b30"].physical_position_interval_px = FiniteInterval(134., 140.)
            self.assertFalse(inside())
            self.raw["b30"].physical_position_interval_px = FiniteInterval.exact(135.)
            self.raw["b30"].query_id = "other"
            self.assertFalse(inside())
            self.raw["b30"].query_id = "anchor"
            self.raw["b30"].polarity = -1
            self.assertEqual(inside(), face.polarity == -1)
            self.assertFalse(inside(past=136))
            self.raw["b30"].polarity = 1
            keys = band.transition_ids
            band.transition_ids = keys[:-1]
            self.assertFalse(inside())
            band.transition_ids = keys

    def test_unsafe_first_face_cannot_turn_second_face_into_a_unique_leader(self):
        band = self.measured_stock_band()
        edges = {e.observation_id: e for e in self.edges}
        for edge, x in zip(self.edges, (105., 135.), strict=True):
            edge.canonical_position_px = x
        left, right = (_original_face(e, self.raw) for e in self.edges)
        def plan(past, limit=10**6):
            origins = ((right, tuple((t, 112, 122) for t in self.query.trace_positions_px)),
                       (left, tuple((t, 121, past) for t in self.query.trace_positions_px)))
            work = NativeCompartmentBudget("source", "lane", available_value_visits=limit,
                persistent_input_bytes=0, maximum_temporary_bytes=10**6)
            return _ordered_literal_stock_origins(origins, (band,), edges, 40, self.shape, self.raw, work)
        self.assertEqual(tuple(f for f, _ in plan(135)), (left, right))
        self.assertEqual(plan(136), ())
        self.assertIsNone(plan(135, 0))
        self.assertIsNone(plan(136, 0))

    def test_local_reference_keeps_all_paired_rays_and_rejects_inconsistent_origins(self):
        band = self.measured_stock_band()
        def origins(limit=10**6):
            budget = NativeCompartmentBudget("source", "lane", available_value_visits=limit,
                persistent_input_bytes=0, maximum_temporary_bytes=10**6)
            return paired_stock_origins((420, 60), self.query, Record(frame_width_px=FiniteInterval(80, 106)),
                (band,), {e.observation_id: e for e in self.edges}, self.raw, 40, budget)
        self.assertFalse(origins(0))
        chosen, = origins()
        self.assertEqual(tuple(t for t, _, _ in chosen[1]), self.query.trace_positions_px)
        self.assertTrue(all(105 < x < y <= 135 for _, x, y in chosen[1]))
        self.raw['b30'].query_id = 'other'
        self.assertFalse(origins())
        self.raw['b30'].query_id = 'anchor'
        self.raw['b30'].polarity = -1
        self.assertFalse(origins())
        self.raw['b30'].polarity = 1
        band.material_support_region_count = 2
        self.assertFalse(origins())

    def test_regional_peaks_schedule_one_reread_only_on_the_complete_common_interior(self):
        band = self.measured_stock_band()
        band.measurement_basis = SeparatorBandMeasurementBasis.CROSS_HEIGHT_AGGREGATE
        band.material_support_region_count = 2
        self.query.trace_positions_px = (30, 50, 70)
        for edge in self.edges:
            edge.measurement_basis = BoundaryEdgeMeasurementBasis.CROSS_HEIGHT_AGGREGATE
            for i, key in enumerate(edge.transition_ids):
                ray = self.raw[key]
                ray.trace_coordinate_px = self.query.trace_positions_px[i]
                ray.trace_ordinal = ray.spatial_region_index = i
                ray.contributing_trace_ordinals = (i,)
                ray.contributing_trace_coordinates_px = (ray.trace_coordinate_px,)
        edges = {e.observation_id: e for e in self.edges}
        def plan(budget=10**6, extent=100, intervals=((0, 210),)):
            work = NativeCompartmentBudget("source", "lane", available_value_visits=budget,
                persistent_input_bytes=0, maximum_temporary_bytes=10**6)
            return transverse_stock_origins((420, extent), self.query, Record(frame_width_px=FiniteInterval(80, 106)),
                                            (band,), edges, self.raw, 40, work, stripe_intervals=intervals)
        self.assertFalse(plan(0))
        self.assertFalse(plan(extent=91))
        self.assertFalse(plan(intervals=((0, 80),)))
        self.assertFalse(plan(intervals=((40, 210),)))
        self.assertFalse(plan(intervals=((0, 80), (90, 210))))
        ((original, windows),) = plan()
        self.assertIs(original, band)
        self.assertEqual(tuple(t for t, _, _ in windows), (*range(10, 31, 2), 50, *range(70, 91, 2)))
        self.assertEqual(len({(a, b) for _, a, b in windows}), 1)
        self.assertTrue(all(105 < a < b <= 135 and b-a == 10 for _, a, b in windows))
        ray = self.raw["a30"]
        ray.query_id = "different"
        self.assertFalse(plan())
        ray.query_id, ray.polarity = "anchor", 1
        self.assertFalse(plan())
        ray.polarity, ray.contributing_trace_coordinates_px = -1, (30, 50)
        self.assertFalse(plan())
        ray.contributing_trace_coordinates_px = (50,)
        ray.physical_position_interval_px = FiniteInterval(105., 129.)
        self.assertFalse(plan())

    def test_transverse_donor_needs_both_raw_shoulders_on_the_same_ray_in_each_region(self):
        self.query.trace_positions_px = (10, 12, 30, 50)
        rgb = np.full((4, 100, 3), 40000, dtype='<u4')
        rgb[:, 42:47] = 600
        colors = np.full((60, 3), 400, dtype=np.uint16)
        windows = tuple((t, 104, 114) for t in (8, *self.query.trace_positions_px, 52))
        def check(budget=10**6):
            work = NativeCompartmentBudget("source", "lane", available_value_visits=budget,
                persistent_input_bytes=0, maximum_temporary_bytes=10**6)
            return transverse_stock_contrast(self.query, FiniteInterval.exact(80.), windows, colors,
                                              ((10, 110),), rgb.tobytes().hex(), work)
        self.assertTrue(check())
        self.assertFalse(check(0))
        rgb[0, 22, 0] = 802  # equality at the native-code guard
        self.assertTrue(check())
        rgb[1, 66, 1] = 802
        self.assertFalse(check())
        rgb[1, 66, 1] = 40000
        colors[-1, 2] = 65535
        self.assertFalse(check())
        colors[-1, 2] = 400
        rgb[2, 46, 2] = 40000
        self.assertFalse(check())

    def test_scheduled_cores_must_cover_the_reference_once_and_allow_a_shared_width(self):
        template = Record(frame_width_px=FiniteInterval(80, 100), count=3)
        windows = ((10, 93, 103), (30, 100, 110))
        def cores(other, donor=windows):
            return paired_stock_cores(((90, 111), other), donor, template, 10, 2, 25)
        self.assertEqual(cores((192, 208)), ((88, 112), (188, 212)))
        self.assertFalse(cores((120, 129)))
        self.assertFalse(cores((392, 408)))
        self.assertFalse(cores((192, 208), ((10, 80, 103),)))

    def test_unobserved_closure_single_channel_and_zone_loss_do_not_schedule(self):
        self.assertEqual(closed_dark_bands(self.rgb, self.groups, 2, 30), ((104, 136, 104, 136),))
        self.rgb[2, 52:68, 0] = 40000
        self.assertFalse(closed_dark_bands(self.rgb, self.groups, 2, 30))
        # Start exactly at the first valid centre. Keep the entire dark
        # interval shorter than the distance to either shoulder.
        self.rgb.fill(40000)
        self.rgb[:, 30:46] = 4000
        self.assertFalse(closed_dark_bands(self.rgb, self.groups, 2, 30))

    def test_split_or_merge_cannot_be_a_stable_band(self):
        for level in (15000, 25000):
            self.rgb[:, 58:62] = level
            self.assertFalse(closed_dark_bands(self.rgb, self.groups, 2, 30))

    def test_missing_reads_require_both_aliases_and_never_replace_an_existing_window(self):
        windows = self.windows()
        self.assertEqual(len(windows), 1)
        self.assertFalse(self.windows(windows))
        self.raw["a10"].query_id = "other"
        self.assertFalse(self.windows())
        self.raw["a10"].query_id = "anchor"
        self.raw["b30"].polarity = -1
        self.assertFalse(self.windows())
        self.raw["b30"].polarity = 1
        self.aliases[0].compatible_existing_edge_ids += ("rival",)
        self.assertFalse(self.windows())

    def test_profile_cost_precedes_decoding_and_real_gaps_must_allow_a_common_width(self):
        windows = self.windows()
        def register(visits, rgb):
            budget = NativeCompartmentBudget("source", "lane", available_value_visits=visits,
                persistent_input_bytes=0, maximum_temporary_bytes=2_000_000)
            return register_strip_windows(self.query, self.shape, self.template, rgb, (), windows, budget)
        self.assertEqual(register(0, "unreadable"), ())
        self.assertEqual(register(2_000_000, self.rgb.tobytes().hex()), windows)
        self.assertFalse(register(2_000_000, np.zeros_like(self.rgb).tobytes().hex()))
        plan = windows[0][1]
        def sequence(*starts):
            return tuple(((), replace(plan, core_interval=(a, a + 10))) for a in starts)
        self.assertTrue(shared_width_possible(sequence(0, 135, 300), self.template))
        self.assertFalse(shared_width_possible(sequence(0, 135, 360), self.template))
        self.assertFalse(shared_width_possible(sequence(0, 85, 220), self.template))


class AttachedTerminalTest(TestCase):
    def test_three_original_parents_must_reach_the_same_end_on_the_same_source(self):
        shape = (640, 60)
        query = Record(query_id="q", lane_id="lane", boundary_axis=BoundaryAxis.Y, trace_positions_px=(10, 30, 50))
        cells = tuple((ObservationId(str(t)), Box(t, 32, t + 2, 34)) for t in (12, 30, 46))
        scene = tuple(Record(content_observation_id=key, box=box, spatial_region=i) for i, (key, box) in enumerate(cells))
        plan = Record(source_id="source", source_shape=shape, query_id="q", lane_id="lane", width_axis=BoundaryAxis.Y,
                      role=BoundaryRole.START, direction=1, increasing=False, recovery=None, scene_cells=scene)
        proof = Record(original_scene_ids=tuple(p for p, _ in cells), attached_scene_boxes=tuple(b for _, b in cells),
                       scene_components=(9,))
        attempt = Record(plan=plan, supported=True, full_exterior=object(), original_exterior_mask_hex="",
                         original_clipped_exterior_rgb_hex="", stock_reads=(Record(evidence=proof),))
        part = Record(ordinal=1, witness_indices=(0, 1, 2))
        def witnesses(*attempts):
            return _attached_terminal_scenes(attempts, "source", shape, query, 1, cells, part, False)
        self.assertEqual(witnesses(attempt), tuple((1, box, parent) for parent, box in cells))
        self.assertFalse(witnesses(attempt, attempt))
        plan.direction = -1
        self.assertFalse(witnesses(attempt))
        plan.direction = 1
        plan.source_id = "other"
        self.assertFalse(witnesses(attempt))
        plan.source_id = "source"
        part.witness_indices = (0, 2)
        self.assertFalse(witnesses(attempt))
        part.witness_indices = (0, 1, 2)
        proof.scene_components = (8, 9)
        self.assertFalse(witnesses(attempt))
