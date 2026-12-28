"""Verify that optional exterior measurements can only tighten a common output."""

from dataclasses import replace
from types import SimpleNamespace as Row
import unittest
from unittest.mock import patch

from x5crop.domain import FiniteInterval as Span, ObservationId, WorkspaceExtent
from x5crop.detection.photo_geometry import native_composition_extent as owner
from x5crop.detection.photo_geometry.model import BoundaryAxis, BoundaryRole
from x5crop.detection.photo_geometry.native_carrier_extent import CarrierExteriorPlan, CarrierSidePlan
from x5crop.detection.photo_geometry.source_geometry import SourceFixedOutputSize
from x5crop.detection.photo_geometry.template_photo_frame_collection import PhotoFrameInterpretationScope


class CompositionExtentTest(unittest.TestCase):
    def setUp(self):
        top = CarrierSidePlan("top", Span(20, 60), 75, 15, 4)
        self.plan = CarrierExteriorPlan(180, (0, 120), Span(10, 85), 10, (2, 4, 6, 8),
            ((ObservationId("end"), 10),), top, replace(top, query_id="bottom"))
        self.size = SourceFixedOutputSize("scan", 70., 100.)
        self.axis = BoundaryAxis.X
        self.calls = []

    def output(self, height, width=75.):
        step = 1 if self.axis == BoundaryAxis.X else -1
        corners = tuple((x, y)[::step] for x in (10., 10.+width) for y in (35., 35.+height))
        return Row(width_axis=self.axis, source_extent=WorkspaceExtent(*(120, 180)[::step]),
                   fixed_size=self.size, mandatory_source_footprint=corners, enclosing_veto_indices=(),
                   compartment_window=None, members=(object(),), budget_supported=True)

    def refine(self, items, changes, *, visits=10**10, memory=10**10, unresolved=False):
        scopes = tuple(object() for _ in items)
        batch = Row(frame_scopes=scopes, interpretation_scope=(
            None if unresolved else PhotoFrameInterpretationScope.RESOLVED_PHASE))
        placements = tuple(Row(sequence_fit=None, photo_frame_measurement_scope=scope,
                               cross_fit=Row(direct_bindings=())) for scope in scopes)
        projections = tuple(Row(states_for_frame=lambda i: (i,)) for _ in items)
        def observe(axis, ordinal, anchor, plan):
            self.assertEqual(axis, self.axis)
            self.assertEqual(ordinal, anchor)
            self.calls.append((ordinal, plan))
            return Row(top=object(), bottom=object(), retained_byte_bound=1200)
        with (
            patch("x5crop.detection.photo_geometry.direct_composition.inferred_cycle", return_value=0.),
            patch.object(owner, "carrier_exterior_plan", return_value=self.plan),
            patch.object(owner, "common_photo_output_work_bound", return_value=160),
            patch.object(owner, "_rebuild", side_effect=changes),
        ):
            reads, applied = [], set()
            owner.refine_common_height(batch, placements, projections, tuple((i,) for i in range(len(items))),
                                        items, None, visits, memory, observe, reads, applied)
            return reads, applied

    def test_both_scan_directions_recheck_only_successive_limits(self):
        for self.axis in (BoundaryAxis.X, BoundaryAxis.Y):
            self.calls.clear()
            items = [self.output(height) for height in (108, 109, 107)]
            changes = [self.output(106), self.output(105), self.output(106)]
            reads, applied = self.refine(items, changes)
            self.assertEqual([r.frame_ordinal for r in reads], [2, 1, 3])
            self.assertEqual(applied, {1, 2, 3})
            self.assertEqual(items, [changes[1], changes[0], changes[2]])

    def test_tied_heights_have_independent_permissions_and_failed_reads_remain_charged(self):
        frames = [self.output(109), self.output(109), self.output(108)]
        before = frames.copy()
        measured = self.output(105)
        reads, applied = self.refine(frames, [measured, None, None])
        self.assertEqual(applied, {1})
        self.assertEqual(len(reads), 3)
        self.assertEqual(frames, [measured, *before[1:]])
        self.assertGreater(reads[0].plan.value_visit_bound, self.plan.value_visit_bound)
        self.assertGreater(reads[0].plan.temporary_byte_bound, self.plan.temporary_byte_bound)

    def test_only_a_local_height_excess_within_authority_is_remeasured(self):
        for height, width in ((100., 75.), (109., 78.), (111., 75.)):
            self.assertEqual(self.refine([self.output(height, width)], []), ([], set()))
        self.assertFalse(self.calls)
        frames = [self.output(109., 73.)]
        measured = self.output(105., 73.)
        reads, applied = self.refine(frames, [measured])
        self.assertEqual(len(reads), 1)
        self.assertEqual(applied, {1})
        self.assertIs(frames[0], measured)

    def test_unchanged_competition_and_source_domains_required(self):
        frame = self.output(109)
        self.assertEqual(self.refine([frame], [], unresolved=True), ([], set()))
        frame.enclosing_veto_indices = (0,)
        self.assertEqual(self.refine([frame], []), ([], set()))
        frame.enclosing_veto_indices = ()
        frame.mandatory_source_footprint = ((10., -1.), (85., 108.))
        self.assertEqual(self.refine([frame], []), ([], set()))
        self.assertFalse(self.calls)
        displaced = self.output(108)
        displaced.mandatory_source_footprint = ((10., 34.), (85., 142.))
        for changed in (self.output(104, 74), self.output(109), displaced):
            self.assertFalse(self.refine([self.output(109)], [changed])[1])

    def test_missing_rail_or_one_failed_member_cannot_supply_a_smaller_frame(self):
        for observation in (None, Row(top=object(), bottom=None), Row(top=None, bottom=object())):
            self.assertIsNone(owner._rebuild((), (), None, observation, None, 1))
        with (
            patch.object(owner, "_contacts", return_value=Span(12., 150.)),
            patch.object(owner, "reprotect_with_carrier", side_effect=[object(), ValueError("conflict")]),
            patch.object(owner, "common_h_output_footprint") as builder,
        ):
            carrier = Row(top=object(), bottom=object())
            self.assertIsNone(owner._rebuild((1, 2), (3, 4), Row(members=(5, 6)), carrier, None, 1))
            builder.assert_not_called()

    def test_actual_observation_must_fit_both_reserves_before_any_read(self):
        reads, _ = self.refine([self.output(109)], [None])
        plan = reads[0].plan
        self.assertGreater(plan.composition_work, 0)
        self.calls.clear()
        for args in (dict(visits=plan.value_visit_bound-1), dict(memory=plan.temporary_byte_bound-1)):
            self.assertEqual(self.refine([self.output(109)], [], **args), ([], set()))
        self.assertFalse(self.calls)
        for change in (dict(composition_work=0), dict(composition_scratch_bytes=-1),
                       dict(measured_sides=(BoundaryRole.TOP,))):
            with self.assertRaises(ValueError):
                replace(plan, **change)

    def test_original_native_and_connected_intervals_add_protection_without_a_vote(self):
        def raw(a, b):
            return Row(trace_position_intervals_px=(Span(a, b),))
        binding = raw(30., 137.)
        binding.observation_id = ObservationId('t')
        binding.native_continuity_constraint = raw(29., 138.)
        binding.coarse_native_constraint = raw(28., 139.)
        p = Row(cross_fit=Row(direct_bindings=(binding,)), support_connection_for=lambda _: raw(23., 141.),
                support_protection_for=lambda _: raw(26., 148.))
        member = Row(envelope=Row(feasible_source_footprint=((10., 26.), (85., 143.))))
        self.assertEqual(owner._contacts(p, member, 1), Span(22.5, 148.5))
        member.envelope.feasible_source_footprint = ((10., 21.), (85., 152.))
        self.assertEqual(owner._contacts(p, member, 1), Span(21., 152.))
