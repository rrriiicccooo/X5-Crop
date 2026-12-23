"""Observed photos can force a slot without supplying its outline or its content."""

from dataclasses import replace
from types import SimpleNamespace as Row
import unittest

from x5crop.domain import Box, FiniteInterval as Span, ObservationId as Id
from x5crop.detection.photo_geometry.line_observations import PhysicalLineRegion
from x5crop.detection.photo_geometry.native_compartment_work import NativeCompartmentBudget
from x5crop.detection.photo_geometry.native_guarded_scene_rays import GuardedSceneRay
from x5crop.detection.photo_geometry.native_interior_order import InteriorOrderRead, interior_probe_plan
from x5crop.detection.photo_geometry.native_interior_pair_conflict import (
    InteriorProfileConflict, _profile_layout_conflict, refute_transverse_cell,
)
from x5crop.detection.photo_geometry.native_material_compartments import NativeMaterialCompartment
from x5crop.detection.photo_geometry.native_ordinal_role_evidence import NativeOrdinalRoleEvidence
from x5crop.detection.photo_geometry.native_profile_height import _disjoint_field, _height
from x5crop.detection.photo_geometry.native_terminal_strip_texture import projected_scene_chain
from x5crop.detection.photo_geometry.observation_types import BoundaryEdgeMeasurementBasis as Basis, BoundaryEdgeObservation
from x5crop.detection.photo_geometry.template_model import SequenceBindingUse as Use


class InteriorOrderTest(unittest.TestCase):
    runs = ((100, 120), (220, 370), (470, 490))
    width = Span(100., 120.)

    def plan(self, runs=runs, windows=((20, 105, 115),), *, visits=10**6, direction=1, count=5, length=600):
        budget = NativeCompartmentBudget('scan', 'lane', available_value_visits=visits,
            maximum_temporary_bytes=10**6, persistent_input_bytes=0)
        self.template = Row(count=count, direction=direction, frame_width_px=self.width,
                            gap_prior_px=Span(10., 20.), pitch_px=Span(120., 130.))
        return interior_probe_plan(runs, windows, self.template, (length, 100), 2, budget)

    def test_plan_keeps_whole_runs_and_cannot_assign_a_dark_position(self):
        plan = self.plan()
        self.assertEqual(plan.width_controls, ())
        self.assertEqual(plan.complete_runs, (self.runs[0], self.runs[1], self.runs[1], self.runs[2]))
        runs = ((100, 120), (220, 240), (340, 490), (590, 610))
        self.assertIsNone(self.plan(runs, count=6))  # Insufficient space after the last band.
        later = self.plan(runs, count=6, length=720)
        self.assertEqual(later.width_controls, ((2, 0), (3, 1)))
        self.assertEqual(later.complete_runs, (*runs[:2], runs[2], *runs[2:]))
        self.assertEqual(plan.ordinal, 3)
        self.assertEqual(plan.cores, ((102, 118), (222, 238), (352, 368), (472, 488)))
        self.assertEqual([plan.observed_neighbors(i) for i in range(1, 6)], [
            (None, 119.5), (99.5, None), (None, None), (None, 489.5), (469.5, None)])
        self.assertIsNone(self.plan(count=6))
        self.assertIsNone(self.plan(direction=-1))
        self.assertIsNone(self.plan(visits=1))
        self.assertIsNone(self.plan(windows=((20, 260, 275),)))
        self.assertIsNone(self.plan(windows=((20, 105, 110), (30, 475, 483))))
        for runs in (((100, 245), (260, 280), (470, 490)), ((100, 141), (220, 370), (470, 490)),
                     ((100, 120), (220, 359), (470, 490)), ((100, 120), (220, 401), (470, 490))):
            self.assertIsNone(self.plan(runs))
        with self.assertRaises(ValueError):
            replace(plan, spans=(*plan.spans[:2], (355, 370), plan.spans[-1]))

    def rays(self, trace, start=442):
        return tuple(GuardedSceneRay(i, trace, Id(f'parent:{i}:{trace}'), Box(trace-1, x, trace+1, x+3),
                                     1, '00'*36, True)
                     for i, x in zip((1, 2, 4, 5), (20, 150, start, 573), strict=True))

    def test_supplementary_height_reads_are_disjoint_and_cannot_replace_original_pairs(self):
        original = (20, 50, 80, 110, 140, 170)
        group = _disjoint_field(original, 9., 180., 10)
        self.assertEqual(group, tuple(range(10, 180, 10)))
        self.assertEqual(_disjoint_field(original, 20., 180., 10), ())
        self.assertEqual(_disjoint_field(original, 9., 180., 16), ())
        prior = Span(72., 90.)
        contact = Row(position_px=Span(8., 12.))
        def height(hits):
            rays = tuple(Row(trace=t, top=contact, bottom=contact if t in hits else Row(position_px=None)) for t in group)
            return _height(rays, original, 101, prior, 4)
        self.assertEqual(height((10, 20, 150, 170)), Span(76., 84.))
        self.assertIsNone(height((10, 30, 150, 170)))
        self.assertIsNone(height((20, 50, 170)))

    def test_gap_requires_a_full_extra_slot_in_each_direction_even_at_maximum_tilt(self):
        plan = self.plan()
        for reverse in (False, True):
            def select(rays):
                return projected_scene_chain(rays, 5, self.width, 100, 2, reverse=reverse, interior=plan)
            rays = self.rays(50)
            self.assertEqual(select(rays), rays)
            self.assertFalse(select(self.rays(50, 427)))
            self.assertFalse(select(self.rays(3, 431)))
            self.assertFalse(select((*rays, replace(rays[0], ordinal=3))))
            self.assertFalse(select((replace(rays[0], separate_from_stock=False), *rays[1:])))
            self.assertFalse(select((replace(rays[0], scene_parent_id=rays[1].scene_parent_id), *rays[1:])))
            self.assertFalse(projected_scene_chain(rays, 5, self.width, 100, 2, reverse=reverse))

    def setUp(self):
        plan = self.plan()
        self.order = InteriorOrderRead(plan, (None,)*4, ('00',)*16,
            (self.rays(31), self.rays(42)), (self.rays(53), self.rays(64)))
        parts, cells = [], []
        for i, (a, b) in enumerate(((0, 110), (110, 220), (239, 351), (370, 480), (480, 600)), 1):
            indices = () if i == 3 else tuple(range(len(cells), len(cells)+3))
            cells.extend((Box(t, a+10, t+2, a+12), t) for t in range(len(indices)))
            span = Span(float(a), float(b))
            parts.append(NativeMaterialCompartment(i, span, ((50, span),), indices))
        self.position = Span(136., 138.)
        self.key = Id('edge')
        self.roles = NativeOrdinalRoleEvidence(1, tuple(parts), tuple(cells),
            tuple(Id(str(i)) for i in range(len(cells))), ((Id('peak'), 50, self.position),),
            allow_scene_role_refutation=False, reserved_interior=3)
        angle = Span(-1., 1.)
        region = PhysicalLineRegion(50., ((136., -.01), (138., .01)))
        self.edge = BoundaryEdgeObservation(self.key, 'region', self.position, 50., 137., self.position,
            self.position, (Id('peak'),), (50,), -1, 1., 1., 0., 0., angle, angle, Basis.DIRECT_TRACE,
            physical_line_region=region)
        line = Row(reference_trace_px=50., observation_id=self.key, physical_line_region=region,
                   effective_physical_line_region=region, fit_direction_interval_degrees=angle,
                   sequence_connection_constraint=None, physical_position_offset_px=Span.exact(0.))
        self.binding = Row(observation_id=self.key, use=Use.PHASE_ANCHOR,
                           full_position_interval_px=self.position, line_evidence=line)

    def fit(self, index, *, model=None, gap=20., paired=None):
        return Row(template=self.template, adjacency_relations=(),
            pitch_fit=Row(frame_width_px=self.width, gap_interval_px=Span.exact(gap)),
            calibrated_nominal_grid_fit_state=Row(paired_advance=paired),
            role_bindings=tuple(self.binding if i == index else None for i in range(10)),
            model_full_role_intervals_px=(model or self.position,)*10)

    def measure(self, *fits, limit=10**6, roles=None, order=None):
        optical = Row(interior_order=order or self.order)
        divider = Row(direction=1, connected_optical=optical, roles=roles or self.roles, source_shape=(600, 101))
        return refute_transverse_cell(divider, fits, {self.key: self.edge}, 2, limit)

    def test_reused_cells_missing_regions_and_borrowed_permissions_fail_closed(self):
        with self.assertRaises(ValueError):
            replace(self.order, reverse=self.order.chains)
        with self.assertRaises(ValueError):
            replace(self.roles, reserved_interior=2)
        with self.assertRaises(ValueError):
            replace(self.roles, complete_optical_compartments=True)
        with self.assertRaises(ValueError):
            replace(self.roles, allow_scene_role_refutation=True)
        with self.assertRaises(ValueError):
            replace(self.roles, transverse_end_limit=object())
        self.assertEqual(self.roles.optical_grid_limits, ())
        self.assertEqual(self.roles.role_conflicts((self.fit(1),), {self.key: self.edge},
            transition_guard_px=2, work_limit=10**6), ((), 0))
        self.assertFalse(self.roles.contradicts_local_binding(self.template, 1, self.edge, self.binding, 2))

    def test_two_controls_must_disprove_the_same_side_for_all_registered_versions(self):
        evidence = Row(source_id='source', lane_id='lane')
        faces = (Span(184., 202.), Span(301., 319.), Span(322., 340.), Span(435., 455.))
        width = Row(evidence=evidence, positions=faces)
        order = Row(size=Row(complete=True, width=width))
        divider = Row(roles=self.roles, source_shape=(600, 101), source_id='source', lane_id='lane')
        early = self.fit(1)
        early.pitch_fit.pitch_interval_px = self.template.pitch_px
        early.model_full_role_intervals_px = tuple(Span.exact(28.+120*(i//2)+110*(i%2)) for i in range(10))

        def check(*variants, limit=10**6):
            return _profile_layout_conflict(order, divider, variants, {self.key: self.edge}, 2, limit)

        conflict, cost = check(early)
        self.assertIsInstance(conflict, InteriorProfileConflict)
        self.assertTrue(conflict.end)
        self.assertEqual(conflict.measured, faces[1::2])
        self.assertIsNone(check(early, limit=cost-1)[0])
        with self.assertRaises(ValueError):
            replace(conflict, projected=(conflict.projected[0], faces[3]))
        later = self.fit(1)
        later.pitch_fit.pitch_interval_px = self.template.pitch_px
        later.model_full_role_intervals_px = (*early.model_full_role_intervals_px[:5], faces[3],
                                              *early.model_full_role_intervals_px[6:])
        self.assertIsNone(check(early, later)[0])
        # A reachable native anchor is enough, even if both nominal model rows miss.
        early.pitch_fit.pitch_interval_px = Span(120., 175.)
        self.assertIsNone(check(early)[0])
        early.pitch_fit.pitch_interval_px = self.template.pitch_px
        early.adjacency_relations = (Row(),)
        self.assertIsNone(check(early)[0])
        early.adjacency_relations = ()
        self.assertIsNone(check(early, self.fit(3))[0])
        evidence.source_id = 'elsewhere'
        self.assertIsNone(check(early)[0])
        self.assertIsNone(self.measure(self.fit(4))[0])

    def test_full_neighboring_wall_closes_only_a_persistent_measured_role(self):
        fit = self.fit(1)
        conflict, work = self.measure(fit)
        self.assertEqual((conflict.role_index, conflict.possible_photo_position.maximum), (1, 121.5))
        self.assertIsNone(self.measure(fit, limit=work-1)[0])
        self.assertIsNone(self.measure(fit, self.fit(1, model=Span.exact(115.)))[0])
        self.assertIsNone(self.measure(fit, self.fit(1, gap=31.))[0])
        self.assertIsNone(self.measure(fit, self.fit(1, paired=object()))[0])
        self.assertIsNone(self.measure(fit, roles=replace(self.roles, raw_position_records=()))[0])
        contacts = replace(self.roles.compartments[0], original_trace_bounds=((50, Span(0., 152.)),))
        shared = replace(self.roles, compartments=(contacts, *self.roles.compartments[1:]))
        self.assertIsNone(self.measure(fit, roles=shared)[0])

    def test_two_scenes_in_the_same_direction_must_both_disprove_the_role(self):
        fit = self.fit(7)
        fact, cost = self.measure(fit)
        self.assertEqual(fact.scene_id, self.order.chains[1][-2].scene_parent_id)
        self.assertIsNone(self.measure(fit, limit=cost-1)[0])
        def single_hit(pair):
            a, b = pair
            t = b[-2].trace
            return a, (*b[:-2], replace(b[-2], cell=Box(t-1, 123, t+1, 126)), b[-1])
        mixed = replace(self.order, chains=single_hit(self.order.chains), reverse=single_hit(self.order.reverse))
        self.assertIsNone(self.measure(fit, order=mixed)[0])
