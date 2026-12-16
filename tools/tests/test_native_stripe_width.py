"""Physical counterexamples for independent stripe width and shared output."""

from dataclasses import replace
from types import SimpleNamespace as Row
import unittest

import numpy as np

from x5crop.domain import Box, EvidenceState, FiniteInterval as Span, ObservationId
from x5crop.detection.photo_geometry.line_observations import PhysicalLineRegion
from x5crop.detection.photo_geometry.model import BoundaryAxis
from x5crop.detection.photo_geometry.native_stripe_face import _join, _same_line
from x5crop.detection.photo_geometry.native_stripe_width import (
    StripeSceneConflict, _all_channels, _joint_line, _width, stripe_window_contains_proof,
)
from x5crop.detection.photo_geometry.template_initial_projection import StripeAnchorCheck
from x5crop.detection.photo_geometry.template_model import SequenceBindingUse
from x5crop.detection.photo_geometry.template_phase_model import PhaseCandidateProjectionBasis


class StripeWidthTest(unittest.TestCase):
    ids = tuple(ObservationId(f"native-{n}") for n in range(4))
    positions = tuple(Span(p-1., p+1.) for p in (30, 130, 155, 255))

    def test_distinct_contact_colors_must_share_one_original_line(self):
        region = PhysicalLineRegion(20., ((100., -.05), (100., .05)))
        hits = {0: ((40, 100, Span(99., 99.75)),), 1: ((40, 101, Span(100.25, 101.)),)}
        edge = Row(observation_id=self.ids[0], polarity=1, physical_line_region=region)
        for hit in hits.values():
            self.assertTrue(_same_line(region, hit, 1))
        self.assertIsNone(_join(hits, (edge,), {}, None, {}, 1, False, None))

    def test_exit_must_agree_with_original_peak_and_span_both_sides(self):
        traces = (6, 14, 22, 30, 38, 46, 54)
        rgb = np.full((7, 40, 3), 4000.)
        rgb[:, 20:] = 50.
        def contacts():
            return _all_channels(rgb, rgb[:, :, 0] <= 50., traces, 0, True, 1, 1, 3, (10, 32), 30., 1)
        hits = contacts()
        self.assertEqual(len(hits), 3)
        peak = Row(trace_coordinate_px=30, physical_position_interval_px=Span(19., 21.))
        self.assertTrue(_joint_line(hits, 30., 1, (peak,)))
        peak.physical_position_interval_px = Span(21., 23.)
        self.assertFalse(_joint_line(hits, 30., 1, (peak,)))
        rgb[3, :, 2] = 50.
        self.assertFalse(contacts())
        rgb[:4] = 50.
        self.assertFalse(contacts())

    def test_two_distinct_strip_entries_are_not_ranked_by_proximity(self):
        traces = (6, 14, 22, 30, 38, 46, 54)
        rgb = np.full((7, 60, 3), 50.)
        rgb[:, 12:25] = 4000.
        def contacts():
            return _all_channels(rgb, rgb[:, :, 0] <= 50., traces, 0, False, 1, 1, 3, (9, 50), 30., 1)
        self.assertEqual(len(contacts()), 3)
        rgb[:, 38:] = 3000.
        self.assertFalse(contacts())

    def test_reversed_source_and_incompatible_widths(self):
        template = Row(frame_width_px=Span(90., 120.), direction=-1)
        def widths(positions):
            return _width(self.ids[:2], self.ids[2:], positions, Row(lane_id='lane'), template, 'source')
        evidence = widths(self.positions)
        self.assertEqual(tuple(p.start_observation_id for p in evidence.pairs), self.ids[1::2])
        self.assertIsNone(widths((*self.positions[:3], Span(265., 266.))))
        self.assertIsNone(widths((Span(20., 40.), *self.positions[1:])))

    def test_even_one_possible_center_pixel_blocks_rejection(self):
        conflict = StripeSceneConflict(0, self.ids[0], self.ids[1:], Span(10., 15.), 100., 3,
                                       ObservationId('scene'), Box(5, 95, 15, 120))
        with self.assertRaises(ValueError):
            replace(conflict, maximum_width=100.5)
        with self.assertRaises(ValueError):
            replace(conflict, first_boundary=Span(10., 16.))

    def test_only_an_existing_single_removed_anchor_can_be_rechecked(self):
        scope = Row(projection_evaluated=True, bound_exceeded=False, phase_authority_px=None,
            phase_anchor_authority_ceiling=None, adjacency_relations=(), source_domain=Row(native_ordinal_roles=object()),
            input_context=Row(sequence_measurement_query_ids=('original',), separator_phase_support_ids=(),
                              separator_center_source_ids=()))
        bindings = tuple(Row(observation_id=i, use=SequenceBindingUse.PHASE_ANCHOR)
                         if i != self.ids[1] else None for i in self.ids) + (None, None)
        def fit(slots):
            return Row(template=Row(direction=1, count=3), role_bindings=slots, adjacency_relations=(),
                frame_width_inference=None, calibrated_nominal_grid_fit_state=None,
                model_full_role_intervals_px=self.positions+(Span(290., 300.), Span(390., 400.)))
        member = Row(input_fit=fit(bindings), projected_fit=fit(bindings[:3]+(None, None, None)),
            holder_admitted=True, source_domain_admitted=True, phase_anchor_ceiling_satisfied=True,
            input_residual_compatible=True, projected_residual_compatible=True,
            projection=Row(eligible=True, basis=PhaseCandidateProjectionBasis.DIRECT_RANK_THREE,
                projected_out_bindings=(Row(role_index=3, observation_id=self.ids[3]),),
                input_direct_role_authority=Row(state=EvidenceState.UNAVAILABLE, unsupported_role_indices=(3,))))
        check = StripeAnchorCheck(self.ids, self.positions, ObservationId('face'))
        self.assertTrue(check.matches(scope, member, scope))
        self.assertFalse(check.matches(scope, member, Row(**vars(scope))))
        self.assertFalse(replace(check, edge_ids=self.ids[::-1]).matches(scope, member, scope))
        bindings[3].use = SequenceBindingUse.LOCAL_REFINEMENT
        self.assertFalse(check.matches(scope, member, scope))
        bindings[3].use = SequenceBindingUse.PHASE_ANCHOR
        member.projected_fit.role_bindings = (None,)*6
        self.assertFalse(check.matches(scope, member, scope))

    def test_window_must_cover_peak_uncertainty_and_actual_scene_in_its_own_slot(self):
        width = Row(scene_box=Box(8, 110, 15, 120), peak_protections=((self.ids[1], Span(120., 137.)),),
                    edge_ids=self.ids)
        ray = Row(ordinal=2, cell=Box(12, 173, 24, 203))
        divider = Row(width_axis=BoundaryAxis.Y, direction=1, roles=Row(compartments=(1, 2, 3)),
                      connected_optical=Row(stripe_width=width, paired_texture=Row(confirmed=(ray,))))
        def window(y):
            pts = ((0., y), (55., y), (55., y+140), (0., y+140))
            return Row(required_source_footprint=pts, requested_source_footprint=pts)
        slots = tuple(window(y) for y in (0., 145., 290.))
        bindings = tuple(Row(observation_id=i) if i != self.ids[1] else None for i in self.ids)+(None, None)
        fit = Row(template=Row(direction=1, count=3), role_bindings=bindings)
        proof = Row(common_outputs=slots, scopes=(Row(members=(Row(input_fit=fit, projection=None),)),),
                    members=(Row(physical_refutation=None, phase_assessment=Row(best=fit), initial_projection=None),))
        self.assertTrue(stripe_window_contains_proof(proof, divider))
        ray.ordinal = 1
        self.assertFalse(stripe_window_contains_proof(proof, divider))
        ray.ordinal = 2
        slots[0].requested_source_footprint = window(-1.).requested_source_footprint
        self.assertFalse(stripe_window_contains_proof(proof, divider))
        slots[0].requested_source_footprint = slots[0].required_source_footprint
        width.peak_protections = ((self.ids[1], Span(120., 140.001)),)
        self.assertFalse(stripe_window_contains_proof(proof, divider))
