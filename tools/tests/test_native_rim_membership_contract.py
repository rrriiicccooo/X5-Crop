from dataclasses import replace
from types import SimpleNamespace as Row
import unittest

from x5crop.domain import FiniteInterval, ObservationId
from x5crop.detection.photo_geometry.native_rim_membership import (
    _collision_traces, measured_rim_reduction, validate_rim_membership,
)
from x5crop.detection.photo_geometry.native_rim_types import NativeRimRead, NativeRimRayPair
from x5crop.detection.photo_geometry.template_cross_model import CrossEvidence
from x5crop.detection.photo_geometry.template_family_membership import (
    MembershipAnchorPolicy, MembershipState,
)


class RimMembershipContractTest(unittest.TestCase):
    def setUp(self):
        self.a, self.b, self.c = map(ObservationId, ('anchor', 'weak', 'alternate'))
        self.traces = (20, 40, 60)
        self.scope = Row(anchor_observation_ids=(self.a,), state=MembershipState.COMPLETE,
            anchor_policy=MembershipAnchorPolicy.FIXED_ALL, atom_count=3, cache_temporary_bytes=10**6,
            identity_plan=Row(retained_scope_prefix_bytes=0), retained_bytes=8192,
            maximal_member_groups=((self.a, self.b), (self.a, self.c)))
        self.binding = Row(observation_id=self.b, evidence=CrossEvidence.DIRECT,
                           independent_support_region_count=1, role_authorized=False)
        self.row = Row(observation_id=self.b, independent_support_region_count=1, trace_coordinates_px=self.traces,
                       trace_position_intervals_px=(FiniteInterval(60, 65),) * 3)
        self.registered = Row(top_bindings=(self.binding,), bottom_bindings=(), observations=(self.row,))
        top, bottom = (NativeRimRead('column', 'patch', Row(position_px=FiniteInterval.exact(y))) for y in (20, 100))
        self.pairs = tuple(NativeRimRayPair(x, top, bottom) for x in self.traces)
        self.attempt = Row(physical_ordinal=3, rays=self.pairs, height_px=FiniteInterval(78, 82),
                           supplemental_rays=(), original_connections=())
        height = Row(measured_height_px=self.attempt.height_px, attempts=(self.attempt,),
                     observation_ids=tuple(map(ObservationId, ('upper', 'lower'))))
        self.width = Row(evidence=Row(source_id='source', lane_id='lane'), references=(Row(radius_px=10),))
        self.divider = Row(source_id='source', lane_id='lane', query_id='query',
            partition=Row(compartments=(1, 2, 3)),
            connected_optical=Row(terminal_height=height, terminal_width=self.width))
        self.ids = (self.a, self.b, self.c)

    def _proof(self):
        return measured_rim_reduction(self.divider, (self.scope,), self.ids, self.registered, 50., self.traces)

    def test_replay_keeps_original_and_checks_complete_new_maxima(self):
        proof = self._proof()
        proof.validate_scopes((self.scope,))
        self.assertEqual(proof.collisions, ((self.b, self.traces),))
        self.assertEqual(proof.projected_groups, (((self.a, self.c),),))
        self.assertEqual(len(self.scope.maximal_member_groups), 2)
        with self.assertRaises(ValueError):
            replace(proof, projected_groups=(((self.a,),),)).validate_scopes((self.scope,))
        with self.assertRaises(ValueError):
            replace(proof, collisions=((self.a, self.traces),)).validate_scopes((self.scope,))
        self.registered.membership_receipt = Row(rim_reduction=proof, scopes=(self.scope,),
                                                original_observation_ids=self.ids)
        plan = Row(lane_id='lane', projected_queries=Row(cross_trace_positions_px=self.traces),
                   scale_authority=Row(height_axis_px_per_mm=Row(maximum=50.)))
        validate_rim_membership(self.registered, self.divider, plan)
        self.divider.query_id = 'other'
        with self.assertRaises(ValueError):
            validate_rim_membership(self.registered, self.divider, plan)

    def test_no_authority_from_one_ray_overlapping_patches_or_repaired_contacts(self):
        self.attempt.supplemental_rays = self.pairs
        self.attempt.original_connections = self.pairs
        for count in (1, 2):
            self.attempt.rays = tuple(r if i < count else replace(r, bottom=replace(r.bottom, contact=None))
                                      for i, r in enumerate(self.pairs))
            self.assertIsNone(self._proof())
        self.attempt.rays = (self.pairs[0], self.pairs[-1])
        self.assertIsNone(self._proof())
        self.attempt.rays = tuple(replace(r, top=replace(r.top, budget_limited=True)) for r in self.pairs)
        self.assertIsNone(self._proof())

    def test_no_reduction_of_authorized_or_multiregion_atoms_or_other_measurements(self):
        for obj, field, value in (
                (self.binding, 'role_authorized', True), (self.row, 'independent_support_region_count', 2),
                (self.scope, 'cache_temporary_bytes', 8192), (self.width.evidence, 'lane_id', 'other'),
                (self.scope, 'anchor_policy', MembershipAnchorPolicy.ALTERNATIVES),
                (self.scope, 'state', MembershipState.SEARCH_BOUND_EXCEEDED),
                (self.attempt, 'physical_ordinal', 2)):
            with self.subTest(field=field):
                prior = getattr(obj, field)
                setattr(obj, field, value)
                self.assertIsNone(self._proof())
                setattr(obj, field, prior)

    def test_both_interval_extremes_must_be_strictly_inside(self):
        contacts = {x: (FiniteInterval(10, 20), FiniteInterval(100, 110)) for x in self.traces}
        for bounds in ((28, 40), (60, 92), (19, 90), (90, 102)):
            self.row.trace_position_intervals_px = (FiniteInterval(*bounds),) * 3
            self.assertFalse(_collision_traces(self.row, contacts, 8, 2))
