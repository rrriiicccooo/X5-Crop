from dataclasses import replace
from types import SimpleNamespace as Row
import unittest

from x5crop.domain import Box, FiniteInterval, ObservationId
from x5crop.detection.photo_geometry.model import BoundaryRole
from x5crop.detection.photo_geometry.native_connected_partition_scenes import PartitionCrossCell
from x5crop.detection.photo_geometry.native_rim_membership import (
    _collision_traces, _scene_collision, measured_rim_reduction, validate_rim_membership,
)
from x5crop.detection.photo_geometry.native_rim_types import NativeRimRead, NativeRimRayPair
from x5crop.detection.photo_geometry.native_uniform_scan_end import UniformScanEnd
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

    def test_uniform_end_only_excludes_isolated_weak_roles_outside_all_photo_domains(self):
        end = UniformScanEnd(ObservationId("scan:end"), True, Box(82, 10, 180, 71), 9, (0, 40, 100))
        self.divider.connected_optical = None
        texture = self.divider.separated_scenes = Row(chain=('verified',), regional=Row(chains=(1, 2, 3)),
                                                      uniform_ends=(end,))
        self.row.role = BoundaryRole.TOP
        self.binding.source_spanning_continuous = False
        protected = ('enclosing_pair_id', 'native_continuity_constraint', 'coarse_native_constraint',
                     'coarse_side_fact', 'coarse_side_track', 'photo_domain_support', 'coherent_role_support')
        for key in protected:
            setattr(self.binding, key, None)
        proof = self._proof()
        proof.validate_scopes((self.scope,))
        self.assertEqual(proof.collisions, ((self.b, (20, 60)),))
        self.assertIsNone(self._proof_when_limited(proof.peak_temporary_bytes-1))
        for key in protected:
            setattr(self.binding, key, 'preserve')
            self.assertIsNone(self._proof())
            setattr(self.binding, key, None)
        self.binding.source_spanning_continuous = True
        self.assertIsNone(self._proof())
        self.binding.source_spanning_continuous = False
        self.row.role = BoundaryRole.BOTTOM
        self.assertIsNone(self._proof())
        self.row.trace_position_intervals_px = (FiniteInterval(208, 215),)*3
        self.assertEqual(self._proof(), proof)
        self.row.trace_coordinates_px = (20, 41, 60)
        self.assertIsNone(self._proof())
        self.row.trace_coordinates_px = self.traces
        texture.uniform_ends = (replace(end, box=Box(82, 12, 180, 71)),)
        self.assertIsNone(self._proof())
        texture.uniform_ends = (end,)
        texture.regional.chains = ()
        self.assertIsNone(self._proof())
        texture.regional.chains = (1, 2, 3)
        self.scope.anchor_observation_ids = (self.a, self.b)
        self.assertIsNone(self._proof())

    def test_weak_global_role_needs_two_disjoint_scene_cells_and_both_extreme_intervals(self):
        raw = tuple(PartitionCrossCell(1, x, False, Box(18, x-3, 25, x+4), 'rgb', True) for x in self.traces)
        self.row.role = BoundaryRole.TOP
        self.divider.roles = Row(connected_scene_sides=('verified',))
        scene = self.divider.connected_optical.partition_scenes = Row(cross_cells=raw)
        proof = self._proof()
        proof.validate_scopes((self.scope,))
        self.assertIsNone(proof.physical_ordinal)
        self.assertFalse(proof.rim_ids)
        self.assertEqual(proof.collisions, ((self.b, (20, 40)),))
        self.assertEqual(proof.projected_groups, (((self.a, self.c),),))
        for altered in (replace(proof, physical_ordinal=1), replace(proof, rim_ids=(self.a, self.c)),
                        replace(proof, collisions=((self.b, self.traces),))):
            with self.assertRaises(ValueError):
                altered.validate_scopes((self.scope,))
        self.assertIsNone(self._proof_when_limited(proof.peak_temporary_bytes-1))
        for bad in (raw[:1], (raw[0], raw[0]), (raw[0], replace(raw[1], confirmed=False)),
                    (raw[0], replace(raw[1], high_side=True)), (raw[0], replace(raw[1], trace=41)),
                    (raw[0], replace(raw[1], box=Box(18, 23, 25, 44))),
                    (raw[0], replace(raw[1], box=Box(18, 38, 25, 45)))):
            scene.cross_cells = bad
            self.assertIsNone(self._proof())
        scene.cross_cells = raw
        self.row.trace_position_intervals_px = (FiniteInterval(20, 65),) * 3
        self.assertIsNone(self._proof())
        self.row.trace_position_intervals_px = (FiniteInterval(60, 65),) * 3
        self.scope.anchor_observation_ids = (self.a, self.b)
        self.assertIsNone(self._proof())
        self.scope.anchor_observation_ids = (self.a,)
        self.binding.role_authorized = True
        self.assertIsNone(self._proof())

    def _proof_when_limited(self, peak):
        previous = self.scope.cache_temporary_bytes
        try:
            self.scope.cache_temporary_bytes = peak
            return self._proof()
        finally:
            self.scope.cache_temporary_bytes = previous

    def test_cell_projection_uses_longitudinal_distance_and_both_corners_for_either_role(self):
        self.row.trace_coordinates_px = (4000, 4020, 4040)
        for role, start in ((BoundaryRole.TOP, 27), (BoundaryRole.BOTTOM, 90)):
            self.row.role = role
            def cells(traces):
                return tuple(PartitionCrossCell(1, x, role == BoundaryRole.BOTTOM, Box(start, x-4, start+9, x+5),
                                                'rgb', True) for x in traces)
            self.assertEqual(_scene_collision(self.row, cells((4000, 4020)), 8), (4000, 4020))
            self.assertFalse(_scene_collision(self.row, cells((4000, 4500)), 8))
            self.assertFalse(_scene_collision(self.row, cells((4000, 4009)), 8))
        self.row.role = BoundaryRole.TOP
        tight = tuple(PartitionCrossCell(1, x, False, Box(42, x-4, 53, x+5), 'rgb', True) for x in (4000, 4020))
        # At the first center 60 - 7.25 > 52.5, but the far corner can reach the scene.
        self.assertFalse(_scene_collision(self.row, tight, 7.25))
        self.assertEqual(_scene_collision(self.row, tight, 7), (4000, 4020))

    def test_short_terminal_needs_registered_strips_and_two_separated_supports(self):
        self.row.role = BoundaryRole.TOP
        cells = tuple(PartitionCrossCell(2, x, False, Box(18, x-3, 25, x+4), 'rgb', True) for x in (35, 45))
        strip = Row(ordinal=2, trace=40, high_side=False, contacts=cells)
        self.divider.connected_optical.terminal_texture = Row(chain=(1, 2, 3), transverse=(strip,))
        self.assertEqual(self._proof().collisions, ((self.b, (35, 45)),))
        strip.contacts = cells[:1]
        self.assertIsNone(self._proof())
        strip.contacts = cells
        strip.trace = 41
        self.assertIsNone(self._proof())
        strip.trace = 40
        strip.ordinal = 1
        self.assertIsNone(self._proof())
        strip.ordinal = 2
        self.scope.anchor_observation_ids = (self.a, self.b)
        self.assertIsNone(self._proof())

    def test_one_slope_must_respect_both_endpoint_intervals(self):
        self.row.role = BoundaryRole.TOP
        self.row.trace_coordinates_px = (1000, 2000)
        cells = tuple(PartitionCrossCell(1, x, False, Box(42, x-5, 53, x+6), 'rgb', True)
                      for x in (1420, 1480))
        self.row.trace_position_intervals_px = (FiniteInterval(45, 55), FiniteInterval(85, 95))
        self.assertEqual(_scene_collision(self.row, cells, 8), (1420, 1480))
        self.row.trace_position_intervals_px = (FiniteInterval(45, 55), FiniteInterval(80, 95))
        self.assertFalse(_scene_collision(self.row, cells, 8))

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
