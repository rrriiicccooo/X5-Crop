"""A hidden position retains the full scan and cannot supply a missing size or a local role."""

from dataclasses import replace
from types import SimpleNamespace as Row
import unittest

import numpy as np

from x5crop.domain import EvidenceState, FiniteInterval as Span, ObservationId as Id
from x5crop.detection.photo_geometry.model import BoundaryAxis, BoundaryRole
from x5crop.detection.photo_geometry.native_interior_field import (
    InteriorFieldProtection, InteriorFieldRead, _attached_rows, _stock_targets,
)
from x5crop.detection.photo_geometry.native_partition_anchor import interior_wall_bounds
from x5crop.detection.photo_geometry.output_model import OutputBoundaryUse
from x5crop.detection.photo_geometry.template_common_source_size import _compatible_field_widths
from x5crop.detection.photo_geometry.template_cross_model import (
    CrossEvidence, CrossFitStatus, CrossHeightProjectionBasis, CrossLineProjectionBasis,
)
from x5crop.detection.photo_geometry.template_family_membership import MembershipState
from x5crop.detection.photo_geometry.template_interior_field import (
    _copied_then_removed, field_history, original_field_obligations, separated_side,
)
from x5crop.detection.photo_geometry.template_model import SequenceBindingUse as Use


class InteriorFieldTest(unittest.TestCase):
    def setUp(self):
        self.scan = InteriorFieldProtection('s', 'lane', BoundaryAxis.X, (680, 150),
            tuple((Span(10.+110*i, 120.+110*i), Span(5., 145.)) for i in range(6)),
            (Id('upper'), Id('lower')), Span(80., 120.), (Id('start'), Id('end')), 4, 4,
            ((130, 10., 140.), (210, 11., 139.)), Span(24., 120.))

    def test_bridge_uses_every_row_and_only_the_unextended_stock(self):
        pixels = np.ones((3, 90), dtype=bool)
        pixels[:, 20:35] = False
        wall = Row(first=2, material=pixels, original_stock_columns=(20, 70))
        targets = _stock_targets((wall,), 0, 44, 6)
        self.assertEqual(targets[0][1].tolist(), [39, 39, 39])
        self.assertEqual(_stock_targets((wall,), 0, 38, 6), ())
        self.assertEqual(_stock_targets((wall,), 1, 44, 6)[0][1].tolist(), [26]*3)
        starts = np.ones((7, 40), dtype=bool)
        body = np.zeros((5, 40), dtype=bool)
        body[:, 3:9] = True
        self.assertTrue(_attached_rows(starts, body, 1, 10, targets, 3, 6))
        for col in (3, 15, 26):
            starts[3, col] = False
            self.assertFalse(_attached_rows(starts, body, 1, 10, targets, 3, 6))
            starts[3, col] = True
        body[2] = False
        self.assertFalse(_attached_rows(starts, body, 1, 10, targets, 3, 6))
        pixels[0, 20:44] = False
        self.assertEqual(_stock_targets((wall,), 0, 44, 6), ())

    def test_run_cuts_and_partial_record_cannot_be_substituted(self):
        for changes in (dict(cuts=self.scan.cuts[:1]), dict(cuts=self.scan.cuts[::-1]),
                        dict(cuts=((99, 10., 140.), self.scan.cuts[1])),
                        dict(terminals=(Id('upper'), Id('end'))), dict(reserved=3),
                        dict(inside=Span(10., 120.)), dict(guard=0)):
            with self.assertRaises(ValueError):
                replace(self.scan, **changes)
        with self.assertRaises(ValueError):
            InteriorFieldRead((object(),)*3, self.scan)

    def context(self):
        def binding(high, x, traces, intervals):
            return Row(role=BoundaryRole.BOTTOM if high else BoundaryRole.TOP,
                evidence=CrossEvidence.DIRECT if high else CrossEvidence.TEMPLATE_LOCAL_REFINEMENT,
                observation_id=Id('base' if high else 'local'), trace_coordinates_px=traces,
                trace_position_intervals_px=intervals, full_interval_px=Span.exact(x),
                independent_support_region_count=3, full_direction_interval_degrees=Span.exact(0.),
                physical_line_region=object() if high else None, conditional_family_ids=(), role_authorized=True)
        top = binding(False, 34., (110, 250, 500), (Span(33., 35.),)*3)
        bottom = binding(True, 139., (130, 210, 500), (Span(138., 141.),)*3)
        ids = top.observation_id, bottom.observation_id
        pair = Row(direct_bindings=(top, bottom), bound_observation_ids=ids, direct_pair=True,
            measurement_scope_id=None, lane_reference_trace_px=339.5, boundary_use=OutputBoundaryUse.APERTURE_PAIR,
            height_compatibility_px=Span(101., 109.), longitudinal_projection_authority=Row(state=EvidenceState.SUPPORTED),
            line_projection_basis=CrossLineProjectionBasis.COMPLETE_PHYSICAL_DIRECTION,
            height_projection_basis=CrossHeightProjectionBasis.COMPLETE_PHYSICAL_INTERVAL)
        ratio = Row(blocks_cross_resolution=False, effective_height_px=Span(80., 125.))
        initial = Row(height_state=Row(observation_ids=(), extent_projection_px=lambda: Span(80., 125.)), width_state='W')
        return Row(competition=Row(best=pair, status=CrossFitStatus.RESOLVED,
                       aperture_aspect_ratio_authority=ratio, runner_up=None),
                   source_scan_geometry=Row(height_state=Row(observation_ids=ids), width_state='W'),
                   initial_source_scan_geometry=initial, registration_observation_ids=ids,
                   solver_top_observation_ids=ids[:1], solver_bottom_observation_ids=ids[1:],
                   terminal_protection=None, local_refinements_closed=False, membership_projection_complete=True,
                   membership_state=MembershipState.COMPLETE, membership_scope_states=(MembershipState.COMPLETE,))

    def test_scanner_cut_needs_every_direct_track_and_positive_picture_beyond_the_full_local_fit(self):
        ctx = self.context()
        pair = ctx.competition.best
        top, bottom = pair.direct_bindings
        self.assertEqual(separated_side(self.scan, ctx), 0)
        for obj, attr, value in (
                (top, 'trace_position_intervals_px', (Span(28., 34.),)*3),
                (top, 'full_direction_interval_degrees', Span(-2., 2.)),
                (top, 'trace_coordinates_px', (150, 250, 500)),
                (bottom, 'trace_position_intervals_px', (Span(139., 141.), Span(140., 141.), Span(139., 141.))),
                (bottom, 'role_authorized', False), (bottom, 'conditional_family_ids', (Id('condition'),)),
                (ctx, 'membership_projection_complete', False), (ctx, 'membership_scope_states', ()),
                (ctx, 'registration_observation_ids', (top.observation_id,)),
                (ctx.competition, 'runner_up', pair),
                (ctx.competition.aperture_aspect_ratio_authority, 'effective_height_px', Span(85., 125.)),
                (pair, 'height_projection_basis', CrossHeightProjectionBasis.RETAINED_REVIEW_CANONICAL_HEIGHT)):
            old = getattr(obj, attr)
            setattr(obj, attr, value)
            self.assertIsNone(separated_side(self.scan, ctx), attr)
            setattr(obj, attr, old)
        rows = [Row(mandatory_source_footprint=((0., 29.), (5., 139.))) for _ in range(6)]
        self.assertEqual(len(original_field_obligations(self.scan, rows, ctx)), 6)
        rows[1].mandatory_source_footprint += ((3., 28.),)
        self.assertFalse(original_field_obligations(self.scan, rows, ctx))

    def test_reserved_neighbors_cannot_supply_an_aggregate_wall_or_use_a_crossing_gap(self):
        parts = [Row(original_trace_bounds=((0, span),)) for span, _ in self.scan.intervals]
        plan = Row(ordinal=4, spans=((118, 122),)*5)
        self.assertEqual(interior_wall_bounds(plan, parts, 1), Span(117.5, 121.5))
        for ordinal in (0, 3, 4, 6):
            self.assertIsNone(interior_wall_bounds(plan, parts, ordinal))
        fit = Row(template='same', role_bindings=(None,)*12)
        facts = tuple(Row(relation_ordinal=i, signed_gap_interval_px=Span(1., 2.),
                          state=EvidenceState.SUPPORTED) for i in (3, 4))
        self.assertEqual(field_history(self.scan, (fit,), Row(facts=facts)), tuple(x for x, _ in self.scan.intervals))
        self.assertFalse(field_history(self.scan, (fit,), Row(facts=facts[1:])))
        facts[0].signed_gap_interval_px = Span(0., 2.)
        self.assertFalse(field_history(self.scan, (fit,), Row(facts=facts)))

    def test_removed_local_line_must_reproduce_both_unbound_hulls(self):
        anchor = Row(use=Use.PHASE_ANCHOR, observation_id=Id('edge'), line_evidence='original')
        b = Row(use=Use.LOCAL_REFINEMENT, observation_id=anchor.observation_id,
                line_evidence=anchor.line_evidence, full_position_interval_px=Span(21., 23.),
                fit_position_interval_px=Span(21., 22.))
        prior = Row(pitch_fit='p', phase_lattice_fit='g', adjacency_relations=(), model_role_positions_px=(15.,),
                    model_full_role_intervals_px=(Span(10., 30.),), model_role_intervals_px=(Span(14., 18.),),
                    role_bindings=(None,))
        local = Row(**vars(prior))
        local.role_bindings = (b,)
        local.model_role_intervals_px = (Span(14., 22.),)
        history = (Row(role_bindings=(anchor,)), prior, local, Row(role_bindings=(None,)))
        self.assertTrue(_copied_then_removed(history, local, 0, b))
        local.model_role_intervals_px = (Span(14., 23.),)
        self.assertFalse(_copied_then_removed(history, local, 0, b))
        local.model_role_intervals_px = (Span(14., 22.),)
        local.model_full_role_intervals_px = (Span(9., 30.),)
        self.assertFalse(_copied_then_removed(history, local, 0, b))
        local.model_full_role_intervals_px = prior.model_full_role_intervals_px
        anchor.observation_id = Id('other')
        self.assertFalse(_copied_then_removed(history, local, 0, b))

    def test_all_independent_width_controls_must_still_agree(self):
        controls = (Row(width_px=Span(90., 101.)), Row(width_px=Span(97., 110.)))
        measured = (Row(width_px=Span(96., 112.)), Row(width_px=Span(99., 112.)))
        self.assertTrue(_compatible_field_widths(controls, measured, 101.))
        self.assertFalse(_compatible_field_widths(controls, measured, 98.))
        self.assertFalse(_compatible_field_widths(controls, measured, 111.))
        self.assertFalse(_compatible_field_widths(controls+(Row(width_px=Span(90., 92.)),), measured, 101.))
