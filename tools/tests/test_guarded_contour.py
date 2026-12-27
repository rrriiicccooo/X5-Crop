"""A retained original compartment may tighten only on its own measured wall."""

from dataclasses import replace
from types import SimpleNamespace as NS
import unittest

import numpy as np

from x5crop.domain import FiniteInterval as Span, ObservationId
from x5crop.detection.photo_geometry.line_observations import PhysicalLineRegion
from x5crop.detection.photo_geometry.measurement_model import BroadMaterialTraceObservation, MaterialBackgroundSide
from x5crop.detection.photo_geometry.native_compartment_work import NativeCompartmentBudget
from x5crop.detection.photo_geometry.native_guarded_contour import measure_guarded_contour
from x5crop.detection.photo_geometry.native_guarded_face_projection import (
    _native_face_hull, reserve_face_projection, separated_contour_hull,
)
from x5crop.detection.photo_geometry.native_guarded_flanks import measure_flanks
from x5crop.detection.photo_geometry.native_photo_material_membership import _pack
from x5crop.detection.photo_geometry.observation_types import BoundaryEdgeMeasurementBasis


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

    def separated_read(self, dark=False, *, issue=None, replay=None, room=None):
        """One real wall and a registered same-polarity response inside the other photo."""
        near, far = (39.5, 93.5) if dark else (79.5, 25.5)
        start, end = Span(0., 39.5), Span(79.5, 119.)
        left, right = (NS(original_trace_bounds=tuple((t, v) for t in self.traces)) for v in (start, end))
        own, peer = (left, right) if dark else (right, left)
        contact = NS(original_edge_ids=("peer", "broad"), complete_face_pairs=(("peer", "broad"),),
                     increasing_side_dark=not dark)
        face = NS(original_edge_id="peer", material_edge_id="broad", increasing_side_dark=not dark,
                  samples=tuple(NS(trace=t, observed_center_px=Span.exact(119.-near)) for t in self.traces))
        edges, raw = {}, {}
        for name, x in (("near", near), ("far", far)):
            ids = tuple(ObservationId(f"{name}:{t}") for t in self.traces)
            for t, key in zip(self.traces, ids, strict=True):
                raw[key] = NS(transition_id=key, trace_coordinate_px=t, polarity=-1 if dark else 1,
                              physical_position_interval_px=Span.exact(x), query_id="query")
            edges[name] = NS(observation_id=name, transition_ids=ids, trace_coordinates_px=self.traces,
                physical_line_region=PhysicalLineRegion(28., ((x, 0.),)), reference_trace_px=28.,
                polarity=-1 if dark else 1, full_direction_interval_degrees=Span(-1., 1.),
                full_position_interval_px=Span.exact(x), effective_full_position_interval_px=Span.exact(x),
                measurement_basis=BoundaryEdgeMeasurementBasis.DIRECT_TRACE, sequence_connection_constraint=None,
                native_terminal_interface_id=None, added_regional_tone_role=None, native_broad_supports=(),
                position_protection_interval_px=None, raw_evidence_group_id=None)
        current = Span(0., 94.) if dark else Span(25., 119.)
        witness = Span(85.5, 115.) if dark else Span(5., 33.5)
        protected = end if dark else start
        linked = ()
        if issue == "peer":
            face.samples = face.samples[:-1]
        elif issue == "shared":
            linked = (NS(original_edge_id="far", material_edge_id="overlap"),)
        elif issue == "inside_guard":
            face.samples[1].observed_center_px = Span.exact(far)
        elif issue == "extrapolation":
            edges["far"].position_protection_interval_px = Span(24., 95.)
        elif issue == "aggregate":
            edges["far"].raw_evidence_group_id = "another"
        elif issue == "query":
            raw["far:28"].query_id = "second"
        elif issue == "peak":
            raw["far:28"].physical_position_interval_px = Span.exact(119.-near)
        elif issue == "no_overlap":
            witness = Span(96., 115.) if dark else Span(5., 21.)
            protected = witness
        elif issue == "no_contact":
            self.mask[79, 27:30] = False
        aliases = tuple(edges)
        divider = NS(material_mask_hex=_pack(self.mask),
            plan=NS(left_ids=aliases, right_ids=aliases, read_interval=(0, 120)))
        self.work = NativeCompartmentBudget("src", "lane", available_value_visits=self.limit if room is None else room,
                                            persistent_input_bytes=0, maximum_temporary_bytes=self.limit)
        by_edge = {}
        hull = _native_face_hull(aliases, dark, edges, raw, self.span, by_edge=by_edge)
        plan = separated_contour_hull(aliases, dark, edges, raw, self.span, own.original_trace_bounds,
            peer.original_trace_bounds, current, 2, 8, self.work, by_edge=by_edge, contact=contact,
            facts=(face,), same_side=linked, witness=witness, peer_protection=protected)
        return measure_guarded_contour(None if replay else self.image, divider, 1, dark, left, right,
            self.span, current, hull, edges, raw, self.refs, 2, 8, self.image.shape[:2], self.work,
            replay=replay, separated=plan)

    def test_verified_opposite_response_preserves_peer_overlap_and_replays_both_directions(self):
        for dark in (False, True):
            read = self.separated_read(dark)
            self.assertEqual(read.original_edge_ids, ("near", "far"))
            self.assertEqual(read.matching_edge_ids, ("near",))
            self.assertEqual(read.opposite_response_ids, ("far",))
            self.assertEqual(read.protected_limit_px, 81.5 if dark else 37.5)
            self.assertEqual(self.separated_read(dark, replay=read), read)
            projection, color = self.work.steps
            for cap in (projection.value_visit_bound-1, projection.value_visit_bound+color.value_visit_bound-1):
                self.assertIsNone(self.separated_read(dark, room=cap))
                self.assertFalse(self.work.exhausted)
            failed = self.separated_read(dark, replay=replace(read, original_rgb_hex="0"*len(read.original_rgb_hex)))
            self.assertIsNone(failed.protected_limit_px)
            self.assertFalse(failed.opposite_response_ids)

    def test_missing_or_conflicting_opposite_evidence_cannot_reduce_protection(self):
        for dark in (False, True):
            for issue in ("peer", "shared", "inside_guard", "extrapolation", "aggregate", "query", "peak", "no_overlap"):
                self.assertIsNone(self.separated_read(dark, issue=issue), (dark, issue))
        self.assertIsNone(self.separated_read(issue="no_contact"))

    def flanks(self, dark, *, shift=0., missing=False, replay=None, room=None, delta=0., other=None,
               projection=False, vertex=False, stock=None):
        x = 39.5 if dark else 79.5
        polarity = -1 if dark else 1
        first = Span(4., 39.5)
        last = Span(79.5, 115.)
        own = first if dark else last
        peer = other or (last if dark else first)
        edges, raw = {}, {}
        for i, position in enumerate((x, x+shift)):
            traces = self.traces[:-1] if i and missing else self.traces
            ids = tuple(ObservationId(f"peak:{i}:{t}") for t in traces)
            key = ObservationId(f"line:{i}")
            for t, identity in zip(traces, ids, strict=True):
                raw[identity] = NS(transition_id=identity, trace_coordinate_px=t, polarity=polarity,
                                   physical_position_interval_px=Span.exact(position))
            edges[key] = NS(transition_ids=ids, observation_id=key, polarity=polarity,
                physical_line_region=PhysicalLineRegion(28., ((position, 0.),)), reference_trace_px=28.,
                full_direction_interval_degrees=Span(-1., 1.), sequence_connection_constraint=None,
                full_position_interval_px=Span.exact(position), effective_full_position_interval_px=Span.exact(position),
                position_protection_interval_px=None)
            if projection:
                edge = edges[key]
                edge.full_position_interval_px = edge.effective_full_position_interval_px = Span(x-8, x+8)
                edge.position_protection_interval_px = edge.full_position_interval_px
                edge.fit_position_interval_px = Span.exact(x)
                edge.fit_direction_interval_degrees = Span.exact(0.)
                edge.full_direction_interval_degrees = Span(-4., 4.)
                if vertex and i:
                    edge.physical_line_region = PhysicalLineRegion(28., ((x+8, .069), (x-8, .069)))
        self.work = NativeCompartmentBudget("src", "lane", available_value_visits=self.limit if room is None else room,
                                            maximum_temporary_bytes=self.limit, persistent_input_bytes=0)
        current = Span(2., 60.+delta) if dark else Span(59.+delta, 117.)
        divider = None if stock is None else NS(plan=NS(read_interval=(0, 120)), material_mask_hex=_pack(stock))
        return measure_flanks(None if replay else self.image, 1, dark, tuple(edges), edges, raw, self.span,
            tuple((t, own) for t in self.traces), tuple((t, peer) for t in self.traces), (), self.refs,
            2, 8, self.image.shape[:2], current, own, self.work, divider=divider, replay=replay)

    def test_joint_sweep_preserves_the_full_projection_on_any_missing_stock_or_joint_corner(self):
        for dark in (False, True):
            full = self.flanks(dark, projection=True)
            read = self.flanks(dark, projection=True, stock=self.mask)
            cost = sum(step.value_visit_bound for step in self.work.steps)
            self.assertEqual(read.prior_projection_limit_px, full.protected_limit_px)
            self.assertEqual(read.protected_limit_px, full.protected_limit_px + (-1 if dark else 1))
            self.assertEqual(read, self.flanks(dark, projection=True, stock=self.mask, replay=read))
            self.assertEqual(full, self.flanks(dark, projection=True, stock=self.mask, room=cost-1))
            self.assertFalse(self.work.exhausted)
            self.assertEqual(full, self.flanks(dark, projection=True, stock=self.mask, vertex=True))
            # Between two of the original rays, not at any RGB patch centre.
            broken = self.mask.copy()
            center = 50 if dark else 69
            broken[center-1:center+1, 20] = False
            self.assertEqual(full, self.flanks(dark, projection=True, stock=broken, replay=read))
            self.assertEqual(sum(step.value_visit_bound for step in self.work.steps), cost)
            invalid = replace(read, original_rgb_hex="0"*len(read.original_rgb_hex))
            failed = self.flanks(dark, projection=True, stock=self.mask, replay=invalid)
            self.assertIsNone(failed.protected_limit_px)
            self.assertIsNone(failed.prior_projection_limit_px)

    def test_two_flanks_preserve_every_peak_and_do_not_spend_the_other_margin(self):
        for dark in (False, True):
            sign = 1 if dark else -1
            read = self.flanks(dark)
            self.assertIsNotNone(read.protected_limit_px)
            self.assertEqual(read, self.flanks(dark, replay=read))
            shifted = self.flanks(dark, shift=sign*6.)
            self.assertGreater(sign*(shifted.protected_limit_px-read.protected_limit_px), 3.)
            self.assertIsNone(self.flanks(dark, shift=sign*12.))
            self.assertIsNone(self.flanks(dark, missing=True))
            self.assertIsNone(self.flanks(dark, delta=-sign*18.))
            self.assertIsNone(self.flanks(dark, other=Span(45., 74.)))

    def test_mismatched_color_failed_reads_and_insufficient_allowance(self):
        read = self.flanks(False)
        cost = sum(s.value_visit_bound for s in self.work.steps)
        self.assertIsNone(self.flanks(False, room=cost-1))
        self.assertFalse(self.work.exhausted)
        self.assertEqual(len(self.work.steps), 1)
        with self.assertRaises(ValueError):
            self.flanks(False, replay=replace(read, original_rgb_hex=read.original_rgb_hex[:-4]))
        self.image[80:, 22:35, :] = 100
        self.assertIsNone(self.flanks(False).protected_limit_px)
        self.assertEqual(sum(s.value_visit_bound for s in self.work.steps), cost)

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

    def clipped_read(self, dark, index, *, wrong_peak=False, detached=False, replay=None):
        traces = (8, 18, 28, 38, 48)
        contact, clipped = (39.5, 19.5) if dark else (79.5, 99.5)
        first, past = (20, 120) if dark else (0, 100)
        material = self.mask[first:past].copy()
        if not detached:
            material[0 if dark else -1, traces[index]] = True
        left = NS(original_trace_bounds=tuple((t, Span(0., clipped if dark and j == index else 39.5))
                                              for j, t in enumerate(traces)))
        right = NS(original_trace_bounds=tuple((t, Span(clipped if not dark and j == index else 79.5, 119.5))
                                               for j, t in enumerate(traces)))
        divider = NS(material_mask_hex=_pack(material),
            plan=NS(left_ids=(self.edge,), right_ids=(self.edge,), read_interval=(first, past)))
        side = MaterialBackgroundSide.RIGHT if dark else MaterialBackgroundSide.LEFT
        a, b = (200., 100.) if dark else (100., 200.)
        raw = {}
        for j, t in enumerate(traces):
            pos = contact + (5 if wrong_peak and j == index else 0)
            key = ObservationId(f"peak:{t}")
            raw[key] = BroadMaterialTraceObservation(key, "registered", j//2, j, t, pos,
                Span.exact(pos), Span(pos-1, pos+1), (.25, .5), (100., 98.), 10., 90., 1., a, b,
                a/10, b/10, -1 if dark else 1, side, 1., 70., 1., True)
        edge = NS(physical_line_region=PhysicalLineRegion(28., ((contact, 0.),)),
                  sequence_connection_constraint=None, transition_ids=tuple(raw))
        work = NativeCompartmentBudget("src", "lane", available_value_visits=self.limit,
            persistent_input_bytes=0, maximum_temporary_bytes=self.limit)
        return measure_guarded_contour(None if replay else self.image, divider, 1, dark, left, right, self.span,
            Span(-.5, 119.5), Span(contact-10, contact+10), {self.edge: edge}, raw, self.refs, 2, 8,
            self.image.shape[:2], work, replay=replay)

    def test_clipped_end_requires_original_peak_and_one_fixed_midpoint(self):
        for dark in (False, True):
            for i, t, mid in ((0, 8, 13), (4, 48, 43)):
                read = self.clipped_read(dark, i)
                self.assertEqual(read.clipped_trace_cut, (t, 20 if dark else 100))
                self.assertEqual(read.trace_cuts[i], (mid, 40 if dark else 80))
                self.assertIsNotNone(read.protected_limit_px)
                self.assertEqual(read, self.clipped_read(dark, i, replay=read))
                self.assertIsNone(self.clipped_read(dark, i, wrong_peak=True))
                self.assertIsNone(self.clipped_read(dark, i, detached=True))
            self.assertIsNone(self.clipped_read(dark, 2))
        self.mask[76, 43] = False
        self.assertIsNone(self.clipped_read(False, 4))


class GuardedFaceProjectionTest(unittest.TestCase):
    def setUp(self):
        self.span = Span(0., 1000.)
        self.line = PhysicalLineRegion(500., ((300., 0.),))
        self.raw = {t: NS(trace_coordinate_px=t, transition_id=t, physical_position_interval_px=Span(299., 301.))
                    for t in (100, 500, 900)}
        self.edge = NS(observation_id="A", polarity=1, physical_line_region=self.line, reference_trace_px=500.,
            full_direction_interval_degrees=Span(-1., 1.), transition_ids=tuple(self.raw),
            sequence_connection_constraint=None, full_position_interval_px=Span(298., 302.),
            effective_full_position_interval_px=Span(298., 302.), position_protection_interval_px=None)
        self.face = NS(samples=tuple(NS(trace=t, observed_center_px=Span(299., 301.)) for t in self.raw),
                       shared_native_region=self.line)

    def hull(self, faces=True):
        return _native_face_hull(("A",), False, {"A": self.edge}, self.raw, self.span,
                                 faces=(self.face,) if faces else ())

    def test_whole_domain_keeps_unmeasured_gaps_native_angles_and_extra_positions(self):
        original = self.hull(False)
        self.assertGreater(self.hull().minimum, original.minimum)
        self.assertLess(self.hull().minimum, 286.)  # half a trace pitch of unobserved reach
        self.edge.position_protection_interval_px = Span(280., 310.)
        self.assertLess(self.hull().minimum, 272.)  # independent full direction x position
        self.raw[500].physical_position_interval_px = Span(255., 390.)
        self.assertLessEqual(self.hull().minimum, 255.)
        self.assertGreaterEqual(self.hull().maximum, 390.)

    def test_mismatched_raw_joint_or_unobserved_zone_keeps_full_reach(self):
        self.face.shared_native_region = PhysicalLineRegion(500., ((303., 0.),))
        self.assertEqual(self.hull(), self.hull(False))
        self.face.shared_native_region = self.line
        self.raw[100].physical_position_interval_px = Span(302., 304.)
        self.assertEqual(self.hull(), self.hull(False))
        self.edge.transition_ids = (500, 900)
        self.assertEqual(self.hull(), self.hull(False))

    def test_no_room_for_optional_projection_preserves_the_existing_budget(self):
        work = NativeCompartmentBudget("src", "lane", available_value_visits=1,
                                       persistent_input_bytes=0, maximum_temporary_bytes=10**6)
        self.assertFalse(reserve_face_projection(work, ("A",), {"A": self.edge}, (self.face,), 3))
        self.assertFalse(work.exhausted)
        self.assertFalse(work.steps)

    def test_preflight_counts_each_edge_face_pair_without_crossing_unrelated_peaks(self):
        edges = {"A": self.edge, "B": self.edge}
        faces = (self.face, self.face, self.face)
        # Six pairs of point domains, each including the two axis supports.
        count = 1 + 3 + 6 + 2 + 3
        bound = 4096 + 512*(count + 4*(6+2*3) + 6*(1+1+2)**2)
        work = NativeCompartmentBudget("src", "lane", available_value_visits=bound,
                                       persistent_input_bytes=0, maximum_temporary_bytes=10**6)
        self.assertTrue(reserve_face_projection(work, tuple(edges), edges, faces, 3))
        self.assertEqual(work.remaining_visits, 0)
