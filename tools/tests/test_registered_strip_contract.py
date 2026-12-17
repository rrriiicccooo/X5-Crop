"""Counterexamples for variable scanner fields, terminal plates and measured stock faces."""

from dataclasses import replace
from types import SimpleNamespace as NS
import unittest

import numpy as np

from x5crop.domain import FiniteInterval, ObservationId
from x5crop.detection.photo_geometry.native_film_material import paired_stock_color_planes
from x5crop.detection.photo_geometry.native_registered_contacts import (
    _departure, _face, _independent_widths, _profiles, independent_end_relations,
)
from x5crop.detection.photo_geometry.model import BoundaryAxis, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC
from x5crop.detection.photo_geometry.native_registered_strip import (
    RegisteredStripRead, _complete_exterior_depth, _exterior, _scanner_ends, _wall_peaks,
)
from x5crop.detection.photo_geometry.template_bracketed_output import RegisteredEndWidth
from x5crop.detection.photo_geometry.template_initial_projection import RegisteredStripGrid
from x5crop.detection.photo_geometry.template_phase_output import _original_stock_spans
from x5crop.detection.photo_geometry.line_observations import PhysicalLineRegion
from x5crop.detection.photo_geometry.template_model import SeparatorRelation, SeparatorRelationKind


class RegisteredStripContract(unittest.TestCase):
    def test_prior_measured_sloped_corner_and_connection_still_count_when_replaced(self):
        spans = (FiniteInterval(0, 100), FiniteInterval(104, 200), FiniteInterval(204, 300))
        faces = tuple(FiniteInterval(x, x+2) for x in (10, 90, 210, 290))
        plan = RegisteredEndWidth(None, (1, 3), faces, spans, ((), ()), FiniteInterval(-.5, 99.5))
        identity = ObservationId("old")
        line = NS(observation_id=identity, physical_line_region=PhysicalLineRegion(50., ((90., 0.),)),
                  reference_trace_px=50., fit_position_interval_px=faces[1], fit_direction_interval_degrees=FiniteInterval(0, 1),
                  sequence_connection_constraint=None, physical_position_offset_px=FiniteInterval.exact(0))
        edge = NS(observation_id=identity, full_position_interval_px=faces[1], line_evidence=line)
        prior = NS(role_bindings=(None, edge, None, None, None, None), adjacency_relations=(),
                   template=NS(count=3, direction=1))
        later = NS(role_bindings=(None,)*6, adjacency_relations=(), template=prior.template)
        self.assertTrue(plan.contains_history((prior, None, later)))
        line.physical_line_region = PhysicalLineRegion(50., ((90., .25),))
        self.assertFalse(plan.contains_history((prior, later)))
        line.physical_line_region = PhysicalLineRegion(50., ((90., 0.),))
        line.sequence_connection_constraint = NS(position_protection_interval_px=FiniteInterval(89, 101))
        self.assertFalse(plan.contains_history((prior, later)))

    def test_registered_grid_cannot_inherit_a_missing_reversed_or_renumbered_separator(self):
        a, b, band = map(ObservationId, ("left", "right", "gap"))
        grid = RegisteredStripGrid((), (), ((1, a, b),), ())
        gap = SeparatorRelation(1, SeparatorRelationKind.WIDE, FiniteInterval.exact(1.), 1.,
                                band, a, b, FiniteInterval(5., 8.), 6.)
        self.assertTrue(grid.matches_relations((gap,)))
        self.assertFalse(grid.matches_relations(()))
        self.assertFalse(grid.matches_relations((replace(gap, relation_ordinal=2),)))
        self.assertFalse(grid.matches_relations((replace(gap, end_edge_observation_id=b,
                                                        next_start_edge_observation_id=a),)))

    def test_exterior_stops_at_first_changed_channel_in_any_column(self):
        stripes = np.full((8, 3, 3), (65534, 40000, 62000), dtype=np.uint16)
        missing = stripes[:4].copy()
        starts = [0, 4]
        missing[1, 0, 0] = 65535
        missing[2, 2, 1] += 257
        self.assertEqual(_complete_exterior_depth(stripes, missing, starts), 4)
        missing[2, 2, 1] += 1
        self.assertEqual(_complete_exterior_depth(stripes, missing, starts), 2)
        missing[1, 1, 2] -= 1
        self.assertEqual(_complete_exterior_depth(stripes, missing, starts), 1)
        stripes[4, 1] = (64000, 65535, 62000)
        self.assertEqual(_complete_exterior_depth(stripes, missing, starts), 0)

    def test_end_scan_reuses_registered_stripes_and_preserves_both_entire_dividers(self):
        image = np.full((300, 10, 3), 65532, dtype=np.uint16)
        query = NS(trace_positions_px=(2, 7), boundary_axis_scale_px_per_mm=FiniteInterval(50., 60.))
        gap = SPEC.transition_gap_px(60.)
        p = NS(outer_rows=((65532,)*3,)*20, inner_rows=((4000,)*3,))
        end = NS(plan=NS(rays=(NS(trace=2), NS(trace=7)), radius=1), profiles=(p, p))
        work = NS(reserve=lambda *a, **kw: True)
        encoded, _ = _exterior(image, (end, end), 1, np.full(3, 3000), work, 0, None)
        parts = tuple(NS(source_normal_extent_px=FiniteInterval(a, b))
                      for a, b in ((-.5, 99.5), (103.5, 196.5), (200.5, 299.5)))
        inventory = NS(geometry=NS(compartments=parts, unassigned=()))
        template = NS(frame_width_px=FiniteInterval(75., 100.), count=3)
        read = NS(exterior_rgb_hex=encoded, texture=NS(confirmed=()))
        args = (image.shape[:2], query, template, inventory, (end, end), read, work, 0)
        image[14, 5, 1] -= 1
        saved = _scanner_ends(image, *args, None)
        self.assertEqual(saved.photo_limits[0].minimum, 13.5-gap)
        self.assertEqual(saved.photo_limits[-1].maximum, 279.5+gap)
        self.assertEqual(saved.shared_contacts, ((1, FiniteInterval(99.5, 103.5)), (2, FiniteInterval(196.5, 200.5))))
        self.assertEqual(_scanner_ends(None, *args, saved), saved)
        with self.assertRaises(ValueError):
            _scanner_ends(None, *args, replace(saved, remaining_rgb_hex=("00", saved.remaining_rgb_hex[1])))
        with self.assertRaises(ValueError):
            replace(saved, shared_contacts=saved.shared_contacts[:1])
        image[-1, 9] = 0
        self.assertFalse(_scanner_ends(image, *args, None).photo_limits)

    def test_only_actual_bound_wall_peaks_can_extend_the_same_photo(self):
        a, b, t, u = map(ObservationId, ("left", "right", "t", "u"))
        limits = (FiniteInterval(0, 100), FiniteInterval(104, 200))
        raw = {t: (10, FiniteInterval(86, 96)), u: (10, FiniteInterval(107, 112))}
        roles = NS(raw_position_records=tuple(raw), positions_by_transition=raw, direction=1,
                   compartments=(NS(original_trace_bounds=((10, None),)),)*2)
        def edge(identity, transition, x):
            span = FiniteInterval(x, x+1)
            return NS(observation_id=identity, transition_ids=(transition,), trace_coordinates_px=(10,),
                      full_position_interval_px=span, effective_full_position_interval_px=span)
        edges = (edge(a, t, 87), edge(b, u, 110))
        def read(items):
            return _wall_peaks((NS(original_face_pairs=((a, b),)),), items, roles, limits,
                               NS(reserve=lambda *a, **kw: True))
        peaks = read(edges)
        self.assertEqual(len(peaks), 2)
        self.assertFalse(read(edges[:1]))
        self.assertFalse(read((*edges, edges[0])))
        self.assertFalse(read((edge(a, u, 87), edges[1])))
        scan = NS(wall_peaks=peaks, ends=NS(photo_limits=limits, shared_contacts=()))
        divider = NS(registered_scan=scan, roles=roles, width_axis=BoundaryAxis.X, lane_id="l", source_shape=(201, 40))
        fit = NS(template=NS(direction=1), role_bindings=(None, NS(observation_id=a), None, None))
        placement = NS(sequence_fit=fit, width_axis=BoundaryAxis.X, lane_id="l", output_slot_count=2)
        original = (FiniteInterval(2, 90), FiniteInterval(110, 190))
        inputs = NS(original_long_protection=original, measured_photo_limits=limits, shared_contacts=())
        def spans():
            return _original_stock_spans(divider, placement, inputs, NS(width=201, height=40))
        self.assertEqual(spans(), (FiniteInterval(2, 96.5), original[1]))
        fit.role_bindings[1].observation_id = b
        self.assertEqual(spans(), original)
        inputs.original_long_protection = (FiniteInterval(-1, 90), original[1])
        self.assertFalse(spans())

    def test_scanner_upper_limit_uses_actual_outer_pixels_and_replays_each_original_median(self):
        image = np.full((12, 5, 3), 65400, dtype=np.uint16)
        image[1, 1, 1] = 65532
        p = NS(outer_rows=((65400,)*3,)*3, inner_rows=((4000,)*3,))
        end = NS(plan=NS(rays=(NS(trace=2),)), profiles=(p,))
        args = ((end, end), 1, np.full(3, 3000), NS(reserve=lambda *a, **kw: True), 0)
        encoded, limits = _exterior(image, *args, None)
        self.assertEqual(tuple(limits[1]), (65400, 65532, 65400))
        replay = RegisteredStripRead("ff", encoded)
        repeated = _exterior(None, *args, replay)
        self.assertEqual(encoded, repeated[0])
        np.testing.assert_array_equal(limits, repeated[1])
        with self.assertRaises(ValueError):
            _exterior(None, *args, replace(replay, exterior_rgb_hex="00"*(len(encoded)//2)))
        image[1, 1, 0] = 2000
        self.assertIsNone(_exterior(image, *args, None)[1])
        self.assertEqual(_exterior(None, *args[:3], NS(reserve=lambda *a, **kw: False), 0, None), ("", None))

    def test_plate_does_not_hide_earlier_scene_or_replace_the_stock_contact(self):
        row = np.full((32, 3), 65000.)
        row[4:14] = (500., 0., 0.)
        row[14:20] = 3000.
        row[20:] = 7000.
        def read(data, extent=(3, 5)):
            return _departure(data, (data == 3000).all(axis=1), 3, 5, np.full(3, 3300.), extent, 1)
        self.assertEqual(read(row)[0], 20)
        self.assertIsNone(read(row, (5, 8)))
        for index in (7, 12, 16):
            changed = row.copy()
            changed[index] = 8500.
            self.assertIsNone(read(changed))
        row[20:, 2] = 3001.
        self.assertIsNone(read(row))

    def test_both_radii_and_every_region_must_locate_the_same_front(self):
        traces = tuple(range(5, 95, 10))
        planes = np.asarray(paired_stock_color_planes(np.array([[1000., 1000., 1000.]])))
        colors = np.full((2, len(traces), 25, 3), 1000.)
        colors[:, :, 10:] = 8000.
        def face(start, batch=colors):
            return _face(batch, traces, (start, start+25), 3, 2, 3, 5, planes, np.full(3, 1300),
                         45., False, None)
        query = NS(query_id='q', lane_id='lane')
        def widths(locations):
            return _independent_widths(tuple(face(x) for x in locations), 91,
                                       FiniteInterval(190., 250.), query, "source")
        width = widths((0, 100, 250, 352))
        self.assertEqual(len(width.pairs), 2)
        self.assertNotEqual(width.pairs[0].width_px, width.pairs[1].width_px)
        self.assertIsNone(widths((0, 100, 250, 374)))
        self.assertIsNone(widths((0, 100, 100, 200)))
        mismatch = colors.copy()
        mismatch[1, 0, 10:12] = 1000.
        self.assertIsNone(face(0, mismatch))
        mismatch = colors.copy()
        mismatch[:, :3, 10, 0] = 1000.
        self.assertIsNone(face(0, mismatch))

    def test_registered_medians_are_reused_and_only_missing_ranges_are_replayed(self):
        pixels = np.arange(40*20*3, dtype=np.uint16).reshape(40, 20, 3)
        intervals = ((1, 4), (6, 9))
        old = np.full((2, 6, 3), 100, dtype="<u4").tobytes().hex()
        args = (((0, 5), (6, 10)), 2, (4, 12), (1, 2), intervals, old)
        batches, encoded = _profiles(pixels, *args, None)
        self.assertEqual(len(encoded), 24*2*(9+3))
        self.assertTrue(np.all(batches[0][0, :, 1:4] == 50))
        replay, saved = _profiles(None, *args, NS(additional_medians_hex=encoded))
        self.assertEqual(saved, encoded)
        for a, b in zip(batches, replay, strict=True):
            np.testing.assert_array_equal(a, b)
        with self.assertRaises(ValueError):
            _profiles(None, *args, NS(additional_medians_hex=encoded[:-1]))

    def test_remote_gap_must_keep_both_registered_identities_and_not_touch_checked_end(self):
        a, b, band = map(ObservationId, ("left", "right", "gap"))
        wall = NS(original_face_pairs=((a, b),))
        plain = SeparatorRelation(1, SeparatorRelationKind.NOMINAL, FiniteInterval.exact(0.), 0.)
        gap = SeparatorRelation(2, SeparatorRelationKind.WIDE, FiniteInterval.exact(1.), 1.,
                                band, a, b, FiniteInterval(5., 8.), 6.)
        fit = NS(adjacency_relations=(plain, gap))
        self.assertTrue(independent_end_relations(fit, (wall, wall), False))
        self.assertFalse(independent_end_relations(fit, (wall, wall), True))
        self.assertFalse(independent_end_relations(fit, (wall, NS(original_face_pairs=((b, a),))), False))
        self.assertFalse(independent_end_relations(fit, (wall,), False))
        self.assertFalse(independent_end_relations(NS(adjacency_relations=(plain, object())), (wall, wall), False))
