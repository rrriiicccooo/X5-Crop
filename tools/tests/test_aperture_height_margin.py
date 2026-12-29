"""Independent stations, complete raw guards and delivery-only height reduction."""

from dataclasses import asdict, replace
import json
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock

from tools.regression.gold_geometry import _validate_fixed_size_outputs
from tools.tests.affine_tiff_support import sampling_footprint
from tools.tests.test_direct_composition import rectangle
from x5crop.domain import Box, FiniteInterval as Span, WorkspaceExtent
from x5crop.detection.photo_geometry.aperture_height_margin import (
    _confirmed_windows, _face_pair, _slot, _station_padding, _unobserved_reserve, measured_height_windows,
    reserve_phase_runout,
)
from x5crop.detection.photo_geometry.direct_composition import compose_source, WindowGuard
from x5crop.detection.photo_geometry.line_observations import PhysicalLineRegion
from x5crop.detection.photo_geometry.measured_transport import MeasuredTransportPair, _balanced_window
from x5crop.detection.photo_geometry.model import BoundaryRole
from x5crop.detection.photo_geometry.output_model import OutputBoundaryUse
from x5crop.detection.photo_geometry.template_common_output import CommonHOutput
from x5crop.detection.photo_geometry.template_cross_model import (
    CrossEvidence, CrossHeightProjectionBasis, CrossLineProjectionBasis, CrossPairSupportMode,
)


def example(index):
    x = 100 + (index-1)*1200
    image = rectangle(x, 100., 1000., 500.)
    row = sampling_footprint(Box(0, 0, 3800, 800), WorkspaceExtent(3800, 800),
        requested=rectangle(x-30., 85., 1060., 530.), mandatory=image)
    row = replace(row, geometry_id=f"output:{index}", envelope=replace(row.envelope,
        lane_ordinal=index, canonical_source_footprint=image, feasible_source_footprint=image))

    def edge(role, h):
        region = PhysicalLineRegion(x+500., ((h, 0.),))
        positions = (Span(h-1, h+1),)*10
        traces = tuple(range(x+50, x+1000, 100))
        return NS(role=role, observation_id=role.value, evidence=CrossEvidence.DIRECT, role_authorized=True,
            physical_line_region=region, effective_physical_line_region=region,
            conditional_family_ids=(), coarse_native_constraint=None, native_continuity_constraint=None,
            full_direction_interval_degrees=Span.exact(0.), full_interval_px=positions[0],
            trace_coordinates_px=traces, trace_position_intervals_px=positions,
            effective_trace_coordinates_px=traces, effective_trace_position_intervals_px=positions)

    fit = NS(direct_pair=True, boundary_use=OutputBoundaryUse.APERTURE_PAIR,
        direct_bindings=(edge(BoundaryRole.TOP, 100.), edge(BoundaryRole.BOTTOM, 600.)),
        height_projection_basis=CrossHeightProjectionBasis.COMPLETE_PHYSICAL_INTERVAL,
        line_projection_basis=CrossLineProjectionBasis.COMPLETE_PHYSICAL_DIRECTION,
        lane_reference_trace_px=x+500., pair_support_mode=CrossPairSupportMode.SHARED_TRACES)
    scale = NS(maximum=20.)
    geometry = NS(height_state=NS(extent_projection_px=lambda: Span(490., 510.)),
        scale_authority=NS(width_axis_px_per_mm=scale, height_axis_px_per_mm=scale))
    frame = NS(lane_ordinal=index, start=NS(line_evidence=None, full_position_interval_px=Span.exact(x)),
               end=NS(line_evidence=None, full_position_interval_px=Span.exact(x+1000)))
    placement = NS(cross_fit=fit, native_support_protections=(), native_support_connections=(),
                   placement_id=row.envelope.placement_id, source_scan_geometry=geometry,
                   photo_frame_measurement_scope=None, frames=(None,)*(index-1)+(frame,))
    return row, placement


class ApertureHeightTest(unittest.TestCase):
    def test_unobserved_side_propagates_raw_intervals_with_both_signed_slopes(self):
        binding = NS(role=BoundaryRole.TOP, evidence=CrossEvidence.DIRECT, has_aperture_role_authority=True,
            trace_coordinates_px=(200, 250), trace_position_intervals_px=(Span(40., 45.), Span(36., 42.)),
            native_continuity_constraint=None, coarse_native_constraint=None,
            full_direction_interval_degrees=Span(-45., 0.))
        self.assertEqual(_unobserved_reserve(binding, Span(10., 100.), 3), 33.)
        binding.role = BoundaryRole.BOTTOM
        self.assertAlmostEqual(_unobserved_reserve(binding, Span(10., 100.), 3), 285.)
        self.assertIsNone(_unobserved_reserve(binding, Span(10., 200.), 3))
        binding.has_aperture_role_authority = False
        self.assertIsNone(_unobserved_reserve(binding, Span(10., 100.), 3))

    def setUp(self):
        self.rows, self.placements = zip(*(example(k) for k in (1, 2, 3)))
        self.plan = compose_source(self.rows)
        self.pairs = [_slot(r, w, (p,), 500.) for r, w, p in
                      zip(self.rows, self.plan.windows, self.placements, strict=True)]

    def test_registered_apertures_keep_the_same_centre_and_all_protection(self):
        out = _confirmed_windows(self.rows, self.plan, self.pairs)
        self.assertTrue(out.supported)
        for w, old in zip(out.windows, self.plan.windows, strict=True):
            self.assertIsNotNone(w.aperture_height)
            self.assertGreater(w.aperture_height.trim(), 0)
            self.assertNotEqual(w.aperture_height.peer_ordinal, w.lane_ordinal)
            self.assertEqual(w.mandatory_source_footprint, old.mandatory_source_footprint)
            self.assertEqual(w.joint_spans_px, w.expected_dimensions(0., w.fixed_size.raster_target(3800)))
            self.assertGreaterEqual(w.joint_spans_px[1], 510.)
            self.assertEqual(w.joint_spans_px[0], old.joint_spans_px[0])
            self.assertFalse(replace(w, aperture_height=replace(w.aperture_height,
                                                               peer_ordinal=w.lane_ordinal)).supported)
            self.assertFalse(replace(w, requested_source_footprint=old.requested_source_footprint).supported)
            with self.assertRaises(ValueError):
                w.expected_dimensions(10., w.fixed_size.raster_target(3800))

    def test_discontinuous_bottom_protects_interior_holes_and_distant_slots_without_moving_top(self):
        p = self.placements[0]
        top, bottom = p.cross_fit.direct_bindings
        top.source_spanning_continuous = True
        bottom.source_spanning_continuous = False
        bottom.physical_line_region = None
        bottom.has_aperture_role_authority = True
        bottom.trace_coordinates_px = (10, 1200)
        bottom.trace_position_intervals_px = (Span(599., 605.), Span(600., 608.))
        bottom.full_direction_interval_degrees = Span(-.01, .2)
        proof = NS(members=(NS(physical_refutation=True, placement=None), NS(physical_refutation=None, placement=p)))
        reserved = reserve_phase_runout(proof, self.plan)
        self.assertTrue(reserved.supported)
        first, _, last = reserved.windows
        self.assertGreater(first.guard.cross.maximum, 608.)
        self.assertEqual(first.guard.cross.minimum, 100.)
        self.assertEqual(last.guard.cross.maximum, max(y for _, y in last.required_source_footprint))
        for before, after in zip(self.plan.windows, reserved.windows, strict=True):
            self.assertEqual(replace(after, guard=before.guard), before)
        bottom.source_spanning_continuous = True
        self.assertIs(reserve_phase_runout(proof, self.plan), self.plan)

    def test_repeated_stations_or_incompatible_third_photo_do_not_confirm_height(self):
        a, b, c = self.pairs
        for pairs in ((a, None, None), (a, a, a), (a, b, replace(c, height=Span(505., 506.)))):
            self.assertIs(_confirmed_windows(self.rows, self.plan, pairs), self.plan)

    def test_uneven_spacing_keeps_outer_reach_and_both_halves_of_each_gap(self):
        stations = [100, 140, 160, 360, 400]
        pads = _station_padding(stations, Span(20., 600.), 2)
        self.assertEqual(pads, {100: 8, 140: 4, 160: 9, 360: 9, 400: 16})
        reflected = _station_padding([620-t for t in reversed(stations)], Span(20., 600.), 2)
        self.assertEqual(reflected, {620-t: pad for t, pad in pads.items()})

    def test_exterior_slots_are_neither_reduced_nor_used_as_witnesses(self):
        stage = NS(applied_frame_ordinals=(2,), reused_carrier_frame_ordinals=())
        owner = Mock(spec=CommonHOutput, output_slot_count=3, lane_id=self.plan.windows[0].lane_id,
            placements=self.placements, frame_member_indices=((0,), (1,), (2,)), photo_frame_cross=object(),
            budget_supported=True, exterior_cross_stage=stage, native_photo_output_size_proof=None)
        revised = measured_height_windows(owner, self.rows, self.plan)
        self.assertIs(revised.windows[1], self.plan.windows[1])
        self.assertEqual(revised.windows[0].aperture_height.peer_ordinal, 3)
        self.assertEqual(revised.windows[2].aperture_height.peer_ordinal, 1)
        stage.applied_frame_ordinals = (2, 3)
        stage.reused_carrier_frame_ordinals = (3,)
        self.assertIs(measured_height_windows(owner, self.rows, self.plan), self.plan)

    def test_dense_pair_keeps_local_slope_but_unmatched_peak_keeps_largest(self):
        p = self.placements[0]
        top, bottom = p.cross_fit.direct_bindings
        for face, peak in ((top, Span(94., 101.)), (bottom, Span(599., 606.))):
            values = face.trace_position_intervals_px
            face.trace_position_intervals_px = values[:4]+(peak,)+values[5:]
        def protected():
            return _slot(self.rows[0], self.plan.windows[0], (p,), 500.).protected
        self.assertEqual(protected(), Span(89., 611.))
        top.trace_coordinates_px = top.trace_coordinates_px[:5]+(551,)+top.trace_coordinates_px[5:]
        values = top.trace_position_intervals_px
        top.trace_position_intervals_px = values[:5]+(values[4],)+values[5:]
        self.assertEqual(protected(), Span(87., 611.))

    def test_both_axes_replay_the_full_window_before_either_reduction(self):
        row, w, p = self.rows[0], self.plan.windows[0], self.placements[0]
        xs = [x for x, _ in w.required_source_footprint]
        pair = MeasuredTransportPair("left", "right", Span(99., 110.), Span(1090., 1110.),
            (row.geometry_id,), 0., Span(min(xs), max(xs)), Span.exact(105.), Span.exact(1105.))
        target = w.fixed_size.raster_target(3800)
        narrow = _balanced_window(row, w, (row,), pair, target[0])
        self.assertLess(narrow.joint_spans_px[0], w.joint_spans_px[0])
        plan = self.plan.from_windows(0., (narrow, *self.plan.windows[1:]))
        out = _confirmed_windows(self.rows, plan, self.pairs)
        both = out.windows[0]
        self.assertTrue(out.supported)
        self.assertIs(both.measured_transport, pair)
        self.assertLess(both.joint_spans_px[1], w.joint_spans_px[1])
        self.assertEqual(both.expected_dimensions(0., target), both.joint_spans_px)
        gold = {"strip_orientation": "horizontal", "slots": [{}]}
        data = json.loads(json.dumps(asdict(both)))
        _validate_fixed_size_outputs(gold, [data])
        data["measured_transport"]["original_span_px"]["maximum"] += 1
        with self.assertRaises(ValueError):
            _validate_fixed_size_outputs(gold, [data])
        with self.assertRaises(ValueError):
            replace(both, measured_transport=replace(pair, end_fit_px=Span.exact(1090.))).expected_dimensions(0., target)
        for bad in (replace(pair, cycle_px=1010.), replace(pair, start_id=None),
                    replace(pair, guarded_contacts=(("left",), ("right",)))):
            self.assertFalse(replace(both, measured_transport=bad).supported)
        # This raw peak lies outside the adjusted length, inside the original.
        top = p.cross_fit.direct_bindings[0]
        top.trace_coordinates_px = (82,)+top.trace_coordinates_px
        top.trace_position_intervals_px = (Span(60., 101.),)+top.trace_position_intervals_px
        own = _slot(row, narrow, (p,), 500.)
        self.assertLess(own.protected.minimum, 60.)
        held = _confirmed_windows(self.rows, plan, [own, *self.pairs[1:]])
        self.assertIs(held.windows[0], narrow)

    def test_single_unpaired_peak_still_protects_the_whole_outward_interval(self):
        p = self.placements[0]
        top, bottom = p.cross_fit.direct_bindings
        top.trace_coordinates_px = (125,)+top.trace_coordinates_px
        top.trace_position_intervals_px = (Span(60., 101.),)+top.trace_position_intervals_px
        a = _slot(self.rows[0], self.plan.windows[0], (p,), 500.)
        self.assertLess(a.protected.minimum, 60.)
        out = _confirmed_windows(self.rows, self.plan, [a, *self.pairs[1:]])
        self.assertIs(out.windows[0], self.plan.windows[0])
        self.assertIsNot(out.windows[1], self.plan.windows[1])

    def test_pair_requires_both_raw_faces_across_three_regions_and_a_physical_line(self):
        p = self.placements[0]
        a, b = p.cross_fit.direct_bindings
        def pair():
            return _face_pair(p, Span(80., 1120.), Span(100., 1100.), 500.)
        self.assertIsNotNone(pair())
        b.role_authorized = False
        self.assertIsNone(pair())
        b.role_authorized = True
        a.physical_line_region = None
        self.assertIsNone(pair())
        a.physical_line_region = a.effective_physical_line_region
        b.trace_coordinates_px = tuple(t+1 for t in b.trace_coordinates_px)
        self.assertIsNone(pair())
        b.trace_coordinates_px = a.trace_coordinates_px
        # Both faces exist, but the local measured interval contradicts H.
        b.trace_position_intervals_px = (Span(650., 651.),)+b.trace_position_intervals_px[1:]
        self.assertIsNone(pair())

    def test_missing_member_or_extra_guard_is_never_spent(self):
        r, w, p = self.rows[0], self.plan.windows[0], self.placements[0]
        self.assertIsNone(_slot(r, w, (), 500.))
        self.assertIsNone(_slot(r, w, (p, p), 500.))
        self.assertIsNone(_slot(r, replace(w, guard=WindowGuard(cross=Span(95., 605.))), (p,), 500.))
        self.assertIsNone(_slot(r, w, (NS(placement_id="unrelated"),), 500.))

    def test_height_measurement_keeps_the_complete_independent_length_guard(self):
        row, first, placement = self.rows[0], self.plan.windows[0], self.placements[0]
        x = [p[0] for p in first.required_source_footprint]
        guard = WindowGuard(length=Span(min(x), max(x)))
        guarded = replace(first, guard=guard)
        self.assertEqual(_slot(row, guarded, (placement,), 500.), self.pairs[0])
        original = replace(self.plan, windows=(guarded, *self.plan.windows[1:]))
        proof = _confirmed_windows(self.rows, original, self.pairs).windows[0]
        self.assertEqual(proof.guard, guard)
        self.assertTrue(proof.aperture_height.covers(proof))
        self.assertFalse(proof.aperture_height.covers(replace(proof, guard=WindowGuard())))
        outside = WindowGuard(length=Span(min(x), max(x)+1))
        self.assertIsNone(_slot(row, replace(first, guard=outside), (placement,), 500.))
        self.assertFalse(proof.aperture_height.covers(replace(proof, guard=outside)))
