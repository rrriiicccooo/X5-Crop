"""Source-only role rejection in the complete current phase competition."""

from dataclasses import replace
from types import SimpleNamespace as Record
import unittest

from tools.tests.template_test_support import phase_edge
from x5crop.domain import Box, FiniteInterval, ObservationId, PositiveInterval
from x5crop.detection.photo_geometry.line_observations import PhysicalLineRegion
from x5crop.detection.photo_geometry.model import BoundaryEvidenceState
from x5crop.detection.photo_geometry.native_material_compartments import NativeMaterialCompartment
from x5crop.detection.photo_geometry.native_ordinal_role_evidence import NativeOrdinalRoleEvidence
from x5crop.detection.photo_geometry.native_partition_anchor import refute_partition_anchor
from x5crop.detection.photo_geometry.native_paired_roles import (
    DividerScenePair, DividerSpanConflict, InteriorSceneSideRead,
    PairedExteriorConflict, PairedInteriorWidthConflict, PairedScannerBoundary, paired_scene_parents,
    projected_end_span_conflict,
)
from x5crop.detection.photo_geometry.observation_types import BoundaryEdgeMeasurementBasis
from x5crop.detection.photo_geometry.template_model import ContactRelation, SequenceBindingUse


class PairedRoleTest(unittest.TestCase):
    def setUp(self):
        self.traces = (10, 20, 30)
        self.key = ObservationId("direct")
        area = FiniteInterval(100., 220.)
        self.parts = tuple(NativeMaterialCompartment(i, area, tuple((t, area) for t in self.traces), ())
                           for i in range(1, 4))
        self.rays = tuple(Record(ordinal=i, trace=t, region=r, separate_from_stock=True,
                                 scene_parent_id=ObservationId(f"scene:{i}:{r}"))
                          for i in range(1, 4) for r, t in enumerate(self.traces))
        self.texture = Record(confirmed=self.rays, ends=tuple(
            Record(exterior_edge=ObservationId(side)) for side in ("head", "tail")))
        self.ids = tuple(ObservationId(f"peak:{t}") for t in self.traces)
        self.extent = FiniteInterval(175., 185.)
        self.positions = tuple((key, t, self.extent) for key, t in zip(self.ids, self.traces, strict=True))
        self.roles = NativeOrdinalRoleEvidence(1, self.parts, (), (), self.positions,
            allow_scene_role_refutation=False, paired_scene_parents=paired_scene_parents(self.texture, self.parts))
        self.line = Record(observation_id=self.key, physical_line_region=PhysicalLineRegion(20., ((180., 0.),)),
            reference_trace_px=20., sequence_connection_constraint=None, physical_position_offset_px=FiniteInterval.exact(0.),
            fit_direction_interval_degrees=FiniteInterval(-1., 1.))
        self.edge = Record(**vars(self.line), trace_coordinates_px=self.traces, transition_ids=self.ids,
            full_direction_interval_degrees=FiniteInterval(-1., 1.), measurement_basis=BoundaryEdgeMeasurementBasis.DIRECT_TRACE,
            evidence_state=BoundaryEvidenceState.SUPPORT, full_position_interval_px=self.extent,
            effective_full_position_interval_px=self.extent, position_protection_interval_px=None, canonical_position_px=180.)

    def fit(self, *, direction=1, width=100., index=3, use=SequenceBindingUse.PHASE_ANCHOR, relations=()):
        binding = Record(observation_id=self.key, line_evidence=self.line, use=use, full_position_interval_px=self.extent)
        roles = [None]*6
        roles[index] = binding
        return Record(template=Record(count=3, direction=direction, frame_width_px=PositiveInterval(width, 120.)),
                      role_bindings=tuple(roles[::direction]), adjacency_relations=relations)

    def check(self, *fits, roles=None, limit=10000, **options):
        return (roles or self.roles).role_conflicts(fits, {self.key: self.edge},
            transition_guard_px=5, work_limit=limit, **options)

    def test_local_wall_needs_the_same_anchor_and_every_original_and_model_position_outside(self):
        angle = FiniteInterval(-1., 1.)
        self.edge = replace(phase_edge(str(self.key), 180.), reference_trace_px=20.,
            transition_ids=self.ids, trace_coordinates_px=self.traces, canonical_direction_degrees=0.,
            full_direction_interval_degrees=angle, fit_direction_interval_degrees=angle,
            physical_line_region=self.line.physical_line_region)
        limit = (3, 20, FiniteInterval(100., 160.))
        parts = (*self.parts, replace(self.parts[-1], ordinal=4))
        owner = NativeOrdinalRoleEvidence(1, parts, (), (), self.positions, allow_scene_role_refutation=False,
                                          clear_wall_traces=(limit,))
        fit = self.fit()
        fit.template.count = 4
        fit.role_bindings += (None, None)
        fit.model_full_role_intervals_px = (self.extent,)*8
        binding = fit.role_bindings[3]
        self.assertTrue(owner.contradicts_local_binding(fit.template, 3, self.edge, binding, 5))
        self.assertFalse(replace(owner, clear_wall_traces=()).contradicts_local_binding(
            fit.template, 3, self.edge, binding, 5))
        # Force the measured-trace check even though the global cover still includes the edge.
        def check(*versions, roles=owner):
            return self.check(*versions, roles=roles, check_measured_trace_domains=True)[0]
        self.assertEqual(check(fit)[0].trace, 20)
        other = self.fit()
        other.template.count = 4
        other.role_bindings = fit.role_bindings
        other.model_full_role_intervals_px = (FiniteInterval(164., 185.),)*8
        self.assertFalse(check(fit, other))
        other.role_bindings = (None,)*8
        self.assertFalse(check(fit, other))
        self.assertFalse(check(fit, roles=replace(owner, raw_position_records=self.positions[1:])))
        wider = (*self.positions[:1], (*self.positions[1][:2], FiniteInterval(165., 185.)), self.positions[2])
        self.assertFalse(check(fit, roles=replace(owner, raw_position_records=wider)))
        with self.assertRaises(ValueError):
            replace(owner, clear_wall_traces=((3, 20, FiniteInterval(110., 160.)),))

    def test_profile_front_vetoes_only_the_local_line_and_checks_each_historical_peak(self):
        self.edge.raw_evidence_group_id = None
        parts = (*self.parts, replace(self.parts[-1], ordinal=4))
        face = (2, Box(15, 150, 25, 162), ObservationId("cell"))
        roles = NativeOrdinalRoleEvidence(1, parts, (), (), self.positions, allow_scene_role_refutation=False,
                                          profile_scene_faces=(face,))
        fit = self.fit(index=2)
        fit.template.count = 4
        fit.role_bindings += (None, None)
        binding = fit.role_bindings[2]
        def veto(domain=roles):
            return domain.contradicts_local_binding(fit.template, 2, self.edge, binding, 5)
        self.assertTrue(veto())
        facts, cost = self.check(fit, roles=roles)
        self.assertEqual(facts[0].observed_cell, face[1])
        self.assertFalse(self.check(fit, roles=roles, limit=cost-1)[0])
        self.assertFalse(veto(replace(roles, raw_position_records=self.positions[1:])))
        wider = ((*self.positions[0][:2], FiniteInterval(140., 190.)), *self.positions[1:])
        # An isolated peak can remain viable after its proposed joint line failed.
        self.assertFalse(self.check(fit, roles=replace(roles, raw_position_records=wider))[0])
        self.edge.position_protection_interval_px = FiniteInterval(165., 185.)
        self.assertFalse(veto())
        self.edge.position_protection_interval_px = None
        self.edge.raw_evidence_group_id = ObservationId("shared")
        self.assertFalse(veto())
        with self.assertRaises(ValueError):
            replace(roles, profile_scene_faces=((0, *face[1:]),))
        with self.assertRaises(ValueError):
            replace(roles, profile_scene_faces=(face, (3, *face[1:])))

    def divider_roles(self, sign, before=350):
        def cells(y):
            return tuple((Box(x, y, x+2, y+2), ObservationId(f"photo:{x}:{y}")) for x in (10, 20, 28))
        pair = DividerScenePair(1, (ObservationId("fall"), ObservationId("rise")), cells(before), cells(400))
        return replace(self.roles, paired_scene_parents=(), direction=sign, divider_scene_pairs=(pair,))

    def connected_roles(self, sign):
        cells = tuple((Box(x, y, x+2, y+2), r) for y in (110, 210)*3 for r, x in enumerate((10, 20, 28)))
        parts = tuple(replace(p, witness_indices=tuple(range(6*i, 6*i+6))) for i, p in enumerate(self.parts))
        sides = tuple(InteriorSceneSideRead(i//2+1, bool(i%2), (3*i, 3*i+1, 3*i+2)) for i in range(6))
        return replace(self.roles, direction=sign, compartments=parts, paired_scene_parents=(),
            original_witnesses=cells, connected_scene_sides=sides,
            original_scene_parents=tuple(ObservationId(f"cell:{i}") for i in range(len(cells))))

    def test_connected_scenes_require_every_region_and_keep_each_native_peak(self):
        for sign in (1, -1):
            roles = self.connected_roles(sign)
            cells, sides = roles.original_witnesses, roles.connected_scene_sides
            fit = self.fit(direction=sign, index=5)
            (fact,), spent = self.check(fit, fit, roles=roles)
            self.assertEqual(fact.role_index, 5 if sign > 0 else 0)
            self.assertFalse(self.check(fit, fit, roles=roles, limit=spent-1)[0])
            self.assertFalse(self.check(fit, self.fit(direction=sign, index=4), roles=roles)[0])
            expanded = ((self.ids[0], 10, FiniteInterval(175., 212.)), *self.positions[1:])
            self.assertFalse(self.check(fit, roles=replace(roles, raw_position_records=expanded))[0])
            moved = (*cells[:-1], (Box(28, 189, 30, 191), 2))
            self.assertFalse(self.check(fit, roles=replace(roles, original_witnesses=moved))[0])
            with self.assertRaises(ValueError):
                replace(roles, connected_scene_sides=sides[:-1])

    def test_single_partition_anchor_uses_complete_support_and_all_bound_models(self):
        basis = BoundaryEdgeMeasurementBasis
        raw = replace(phase_edge(str(self.key), 180.), reference_trace_px=20., physical_line_region=self.line.physical_line_region,
            trace_coordinates_px=self.traces, transition_ids=self.ids, full_position_interval_px=self.extent,
            canonical_direction_degrees=0., fit_direction_interval_degrees=self.line.fit_direction_interval_degrees,
            full_direction_interval_degrees=self.line.fit_direction_interval_degrees)
        tagged = replace(raw, measurement_basis=basis.DIRECT_WITH_AGGREGATE, aggregate_support_id=ObservationId("support"))
        regional = replace(raw, measurement_basis=basis.CROSS_HEIGHT_AGGREGATE)
        query = Record(query_id="registered", trace_positions_px=(9, 10, 19, 20, 29, 30))
        peaks = tuple(Record(transition_id=k, query_id=query.query_id, spatial_region_index=i, trace_coordinate_px=t,
            contributing_trace_coordinates_px=(t-1, t), contributing_trace_ordinals=(2*i, 2*i+1), polarity=1,
            polarity_support_count=2, physical_position_interval_px=self.extent) for i, (k, t) in enumerate(
                zip(self.ids, self.traces, strict=True)))

        def run(edge, sign=1, *, limit=100000, baseline=(raw,), observations=peaks, model=self.extent,
                roles=None, alternate=None):
            fit = self.fit(direction=sign, index=5)
            fit.model_full_role_intervals_px = (self.extent,)*6
            second = alternate or self.fit(direction=sign, index=5)
            second.model_full_role_intervals_px = (model,)*6
            divider = Record(roles=roles or self.connected_roles(sign), source_shape=(650, 41))
            return refute_partition_anchor(divider, (fit, second), {self.key: edge}, baseline,
                (Record(query=query, cross_height_transitions=observations),), guard=5, work_limit=limit)

        for edge in (tagged, regional):
            for sign in (1, -1):
                fact, cost = run(edge, sign)
                self.assertEqual((fact.role_index, fact.transition_ids), (5 if sign > 0 else 0, self.ids))
                self.assertEqual(len(fact.witnesses), 3)
                self.assertIsNone(run(edge, sign, limit=cost-1)[0])
                self.assertIsNone(run(edge, sign, model=FiniteInterval(175., 208.))[0])
                self.assertIsNone(run(edge, sign, alternate=self.fit(index=3, direction=sign))[0])
                with self.assertRaises(ValueError):
                    replace(fact, witnesses=fact.witnesses[:2])
        for baseline in ((), (raw, raw), (tagged,), (replace(raw, polarity=-1),)):
            self.assertIsNone(run(tagged, baseline=baseline)[0])
        self.assertIsNone(run(tagged, roles=replace(self.connected_roles(1), raw_position_records=self.positions[1:]))[0])
        for observations in (peaks[1:], (*peaks, peaks[0])):
            self.assertIsNone(run(regional, observations=observations)[0])
        for change in (dict(polarity_support_count=1), dict(contributing_trace_coordinates_px=(8, 10)),
                       dict(query_id="other"), dict(physical_position_interval_px=FiniteInterval(175., 208.))):
            changed = Record(**{**vars(peaks[0]), **change})
            self.assertIsNone(run(regional, observations=(changed, *peaks[1:]))[0])
        # A region's representative peak alone would miss the photo, but one
        # contributing trace can still reach it at a permissible inclination.
        query.trace_positions_px = (0, 10, 19, 20, 29, 30)
        near = Record(**{**vars(peaks[0]), "contributing_trace_coordinates_px": (0, 10),
                        "physical_position_interval_px": FiniteInterval(175., 202.8)})
        self.assertIsNone(run(regional, observations=(near, *peaks[1:]))[0])

    def test_two_sided_scenes_need_distinct_cells_and_a_real_pair(self):
        roles = self.divider_roles(1)
        pair, = roles.divider_scene_pairs
        for change in (dict(after=pair.after[:2]), dict(after=pair.before),
                       dict(edge_ids=(pair.edge_ids[0],)*2), dict(before=pair.before[:1]*3)):
            with self.assertRaises(ValueError):
                replace(pair, **change)
        with self.assertRaises(ValueError):
            replace(roles, divider_scene_pairs=(pair, pair))

    def test_raw_peaks_and_projected_variants_have_veto_over_an_apparent_interior_cut(self):
        for sign in (1, -1):
            roles = self.divider_roles(sign, 212)
            fit = self.fit(direction=sign, index=1)
            (fact,), _ = self.check(fit, fit, roles=roles)
            self.assertEqual(fact.observation_id, self.key)
            self.assertFalse(self.check(fit, self.fit(direction=sign, index=0), roles=roles)[0])
            self.assertFalse(self.check(fit, roles=self.divider_roles(sign, 190))[0])
            expanded = ((self.ids[0], 10, FiniteInterval(175., 210.)), *self.positions[1:])
            self.assertFalse(self.check(fit, roles=replace(roles, raw_position_records=expanded))[0])
            self.assertFalse(self.check(fit, roles=replace(roles, raw_position_records=self.positions[:-1]))[0])

    def test_far_scene_requires_full_width_and_all_role_variants_to_fall_short(self):
        for sign in (1, -1):
            roles = self.divider_roles(sign)
            fit = self.fit(direction=sign, index=0)
            fit.model_full_role_intervals_px = (self.extent,)*6
            fit.pitch_fit = Record(frame_width_px=fit.template.frame_width_px)
            (fact,), spent = self.check(fit, fit, roles=roles)
            self.assertIsInstance(fact, DividerSpanConflict)
            self.assertTrue(fact.increasing)
            self.assertFalse(self.check(fit, fit, roles=roles, limit=spent-1)[0])
            self.assertFalse(self.check(fit, roles=roles, target_role_indices=(fact.role_index,))[0])
            enlarged = Record(**vars(fit))
            enlarged.model_full_role_intervals_px = (FiniteInterval(175., 360.),)*6
            self.assertFalse(self.check(fit, enlarged, roles=roles)[0])
            fit.pitch_fit.frame_width_px = PositiveInterval(100., 168.)
            self.assertFalse(self.check(fit, roles=roles)[0])

    def projected_end(self, direction=1, high=False):
        def part(i, span):
            value = FiniteInterval(*span)
            return NativeMaterialCompartment(i, value, tuple((t, value) for t in self.traces), ())

        bounds = ((0., 365.), (385., 490.), (510., 660.)) if not high else (
            (0., 110.), (130., 300.), (320., 660.))
        parts = tuple(part(i, span) for i, span in enumerate(bounds, 1))
        rows = (350, 400, 550) if not high else (80, 280, 340)
        rays = tuple(Record(**vars(r), cell=Box(r.trace, rows[r.ordinal-1], r.trace+1, rows[r.ordinal-1]+3))
                     for r in self.rays)
        texture = Record(confirmed=rays, projected_chain=tuple(r.scene_parent_id for r in rays[::3]))
        span = FiniteInterval(515., 525.) if high else self.extent
        positions = tuple((key, t, span) for key, t, _ in self.positions)
        owner = Record(roles=replace(self.roles, direction=direction, compartments=parts, raw_position_records=positions),
                       source_shape=(700, 40), edge=self.edge,
                       connected_optical=Record(paired_texture=texture, paired_origins=(ObservationId("stock"),)),
                       partition=Record(unassigned=()))
        fit = self.fit(direction=direction, index=5 if high else 0)
        if high:
            owner.edge = Record(**vars(self.edge))
            binding = next(b for b in fit.role_bindings if b is not None)
            binding.line_evidence = Record(**vars(self.line))
            binding.line_evidence.physical_line_region = PhysicalLineRegion(20., ((520., 0.),))
            owner.edge.physical_line_region = binding.line_evidence.physical_line_region
            owner.edge.full_position_interval_px = owner.edge.effective_full_position_interval_px = span
            owner.edge.canonical_position_px = 520.
            binding.full_position_interval_px = span
        fit.model_full_role_intervals_px = (span,)*6
        fit.pitch_fit = Record(frame_width_px=fit.template.frame_width_px)
        return owner, fit

    def projected_check(self, owner, *fits, limit=100000):
        return projected_end_span_conflict(owner, fits, {self.key: owner.edge}, 5, limit)

    def test_end_span_uses_both_wall_sides_in_either_direction_and_has_a_hard_work_limit(self):
        for sign in (1, -1):
            for high in (False, True):
                owner, fit = self.projected_end(sign, high)
                fact, spent = self.projected_check(owner, fit, fit)
                self.assertIsInstance(fact, DividerSpanConflict)
                self.assertEqual(fact.increasing, not high)
                self.assertEqual(len(fact.wall_neighbors), 3)
                with self.assertRaises(ValueError):
                    replace(fact, wall_neighbors=fact.witnesses)
                self.assertFalse(self.projected_check(owner, fit, fit, limit=spent-1)[0])
                changed = Record(**vars(fit))
                changed.model_full_role_intervals_px = (FiniteInterval(0., 350.),)*6
                self.assertFalse(self.projected_check(owner, fit, changed)[0])
                changed = Record(**vars(fit))
                changed.adjacency_relations = (object(),)
                self.assertFalse(self.projected_check(owner, fit, changed)[0])

    def test_projected_order_alone_never_proves_the_outward_anchor_wrong(self):
        owner, fit = self.projected_end()
        texture = owner.connected_optical.paired_texture
        rays = texture.confirmed
        for skip in range(6):
            texture.confirmed = rays[:skip]+rays[skip+1:]
            self.assertFalse(self.projected_check(owner, fit)[0])
        texture.confirmed = rays
        owner.partition.unassigned = (object(),)
        self.assertFalse(self.projected_check(owner, fit)[0])
        owner.partition.unassigned = ()
        owner.roles = replace(owner.roles, raw_position_records=self.positions[:-1])
        self.assertFalse(self.projected_check(owner, fit)[0])
        owner.roles = replace(owner.roles, raw_position_records=self.positions)
        self.assertTrue(self.projected_check(owner, fit)[0])
        rays[0].cell = Box(10, 359, 11, 362)
        self.assertFalse(self.projected_check(owner, fit)[0])
        rays[0].cell = Box(10, 350, 11, 353)
        rays[0].scene_parent_id = rays[3].scene_parent_id
        self.assertFalse(self.projected_check(owner, fit)[0])
        rays[0].scene_parent_id = self.rays[0].scene_parent_id
        texture.projected_chain = ()
        self.assertFalse(self.projected_check(owner, fit)[0])

    def test_complete_interiors_only_in_both_source_directions(self):
        for sign, expected in ((1, 3), (-1, 2)):
            roles = replace(self.roles, direction=sign)
            fit = self.fit(direction=sign)
            (fact,), cost = self.check(fit, fit, roles=roles)
            self.assertIsInstance(fact, PairedInteriorWidthConflict)
            self.assertEqual(fact.role_index, expected)
            self.assertGreater(fact.native_reference_px.maximum, self.extent.maximum)
            self.assertFalse(self.check(fit, fit, roles=roles, limit=cost-1)[0])
            self.assertFalse(self.check(fit, roles=roles, target_role_indices=(expected,))[0])
            self.assertFalse(self.check(self.fit(direction=sign, index=5), roles=roles)[0])
            self.assertFalse(self.check(fit, roles=replace(roles, paired_scene_parents=()))[0])

    def test_missing_or_reused_original_parent_and_midpoint_do_not_confirm_order(self):
        for change in (dict(trace=15), dict(scene_parent_id=self.rays[1].scene_parent_id),
                       dict(separate_from_stock=False)):
            altered = Record(**(vars(self.rays[0]) | change))
            self.texture.confirmed = (altered, *self.rays[1:])
            self.assertFalse(paired_scene_parents(self.texture, self.parts))

    def test_full_trace_refutation_keeps_the_reference_and_each_original_peak(self):
        from x5crop.detection.photo_geometry.native_paired_roles import OriginalTraceWidthCrossing

        for sign in (1, -1):
            roles = replace(self.roles, direction=sign, original_scene_rays=self.rays)
            fit = self.fit(direction=sign, width=90.1)
            fit.pitch_fit = Record(frame_width_px=fit.template.frame_width_px)
            fit.model_full_role_intervals_px = (self.extent,)*6

            def scan(source=roles, *, active=True, limit=10000):
                return source.interior_width_conflicts((fit,), {self.key: self.edge},
                    transition_guard_px=5, work_limit=limit, raster_height=41, separate_raster_cells=active)

            (fact,), spent = scan()
            self.assertIsInstance(fact.crossing, OriginalTraceWidthCrossing)
            self.assertEqual(fact.crossing.traces, self.traces)
            self.assertFalse(scan(active=False)[0])
            self.assertFalse(scan(limit=spent-1)[0])
            last = self.ids[-1], self.traces[-1], FiniteInterval(175., 185.1)
            self.assertFalse(scan(replace(roles, raw_position_records=(*self.positions[:-1], last)))[0])
            self.assertFalse(scan(replace(roles, raw_position_records=self.positions[:-1]))[0])
            with self.assertRaises(ValueError):
                replace(fact, crossing=replace(fact.crossing, minimum_width_px=91.))
            with self.assertRaises(ValueError):
                replace(fact.crossing, traces=tuple(reversed(self.traces)))
            fit.model_full_role_intervals_px = (FiniteInterval(175., 185.1),)*6
            self.assertFalse(scan()[0])

    def test_partial_anchor_needs_a_whole_opposite_wall_and_both_scenes_in_each_region(self):
        parts = tuple(NativeMaterialCompartment(i, span, tuple((t, span) for t in self.traces), ())
                      for i, span in enumerate((FiniteInterval(0., 130.), FiniteInterval(150., 270.),
                                                FiniteInterval(290., 430.)), 1))
        def measured_ray(ray):
            y = (100, 200, 340)[ray.ordinal - 1]
            return Record(**vars(ray), cell=Box(ray.trace, y, ray.trace + 2, y + 6))
        rays = tuple(map(measured_ray, self.rays))
        self.edge.transition_ids = self.ids[1:]
        self.edge.trace_coordinates_px = self.traces[1:]
        for sign in (1, -1):
            roles = replace(self.roles, direction=sign, compartments=parts, original_scene_rays=rays)
            fit = self.fit(direction=sign)
            opposite = FiniteInterval(65., 85.)
            fit.model_full_role_intervals_px = (self.extent, self.extent, opposite, self.extent,
                                               self.extent, self.extent)[::sign]
            fit.pitch_fit = Record(frame_width_px=fit.template.frame_width_px)
            def scan(*fits, limit=10000, source=roles, height=41):
                return source.interior_width_conflicts(fits, {self.key: self.edge},
                    transition_guard_px=5, work_limit=limit, raster_height=height)
            (fact,), cost = scan(fit, fit)
            self.assertEqual(fact.crossing.traces, self.traces)
            self.assertEqual(fact.crossing.wall_px, FiniteInterval(130., 150.))
            self.assertFalse(scan(fit, fit, limit=cost-1)[0])
            self.assertFalse(scan(fit, height=None)[0])
            self.assertFalse(scan(fit, height=51)[0])
            self.assertFalse(scan(fit, source=replace(roles, original_scene_rays=rays[1:]))[0])
            reused = Record(**(vars(rays[0]) | dict(scene_parent_id=rays[3].scene_parent_id)))
            self.assertFalse(scan(fit, source=replace(roles, original_scene_rays=(reused, *rays[1:])))[0])
            self.assertFalse(scan(fit, source=replace(roles, raw_position_records=self.positions[:-1]))[0])
            for role, widened in ((fact.role_index ^ 1, FiniteInterval(80., 125.)),
                                  (fact.role_index, FiniteInterval(175., 230.))):
                alternate = Record(**vars(fit))
                values = list(fit.model_full_role_intervals_px)
                values[role] = widened
                alternate.model_full_role_intervals_px = tuple(values)
                self.assertFalse(scan(fit, alternate)[0])
            with self.assertRaisesRegex(ValueError, "too short"):
                replace(fact, crossing=replace(fact.crossing, opposite_px=FiniteInterval(95., 125.)))

            self.edge.position_protection_interval_px = FiniteInterval(175., 236.)
            self.assertFalse(scan(fit)[0])
            self.edge.position_protection_interval_px = None

            start = self.fit(direction=sign, index=2)
            start.template.frame_width_px = PositiveInterval(130., 170.)
            start.pitch_fit = Record(frame_width_px=start.template.frame_width_px)
            start.model_full_role_intervals_px = (self.extent, self.extent, self.extent,
                FiniteInterval(310., 340.), self.extent, self.extent)[::sign]
            (later,), _ = scan(start)
            self.assertEqual(later.crossing.wall_px, FiniteInterval(270., 290.))
            start.pitch_fit.frame_width_px = PositiveInterval(90., 170.)
            self.assertFalse(scan(start)[0])

    def test_all_peaks_and_protection_must_be_strictly_short(self):
        fit = self.fit()
        self.assertFalse(self.check(fit, roles=replace(self.roles, raw_position_records=self.positions[:-1]))[0])
        raw = ((self.ids[0], 10, FiniteInterval(175., 195.)), *self.positions[1:])
        self.assertFalse(self.check(fit, roles=replace(self.roles, raw_position_records=raw))[0])
        self.edge.position_protection_interval_px = FiniteInterval(175., 195.)
        self.assertFalse(self.check(fit)[0])
        self.edge.position_protection_interval_px = FiniteInterval(175., 195. - 5e-8)
        self.assertFalse(self.check(fit)[0])
        self.edge.position_protection_interval_px = FiniteInterval(175., 195. - 1e-5)
        self.assertTrue(self.check(fit)[0])

    def test_ambiguous_binding_contact_and_altered_member_cannot_refute(self):
        fit = self.fit()
        self.assertFalse(self.check(fit, self.fit(use=SequenceBindingUse.LOCAL_REFINEMENT))[0])
        self.assertFalse(self.check(fit, self.fit(width=102.))[0])
        self.assertFalse(self.check(fit, self.fit(index=2))[0])
        relation = ContactRelation(1, ObservationId("shared"), self.key, self.key,
                                   FiniteInterval.exact(-10.), -10., (self.key,))
        self.assertFalse(self.check(self.fit(relations=(relation,)))[0])
        self.line.physical_position_offset_px = FiniteInterval.exact(1.)
        self.assertFalse(self.check(fit)[0])

    def test_scanner_disproof_reaches_complete_role_scan_only(self):
        scanner = PairedScannerBoundary(True, ObservationId("band"), ObservationId("inner"), self.key)
        roles = replace(self.roles, paired_scanner_boundaries=(scanner,))
        fit = self.fit(index=5)
        (fact,), _ = self.check(fit, fit, roles=roles)
        self.assertIsInstance(fact, PairedExteriorConflict)
        self.assertFalse(self.check(fit, roles=roles, target_role_indices=(5,))[0])
        self.assertFalse(self.check(fit, self.fit(index=4), roles=roles)[0])
        self.assertFalse(self.check(fit, roles=roles, unowned_roles=(5,))[0])
        self.line.physical_position_offset_px = FiniteInterval.exact(.5)
        self.assertFalse(self.check(fit, roles=roles)[0])
