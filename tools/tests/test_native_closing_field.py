"""A disappearing gap may be shared for output only by its two measured neighbours."""

from dataclasses import replace
from types import SimpleNamespace as Row
import unittest

import numpy as np

from x5crop.domain import Box, EvidenceState as State, FiniteInterval as Span, ObservationId as Id
from x5crop.detection.photo_geometry.model import BoundaryAxis, BoundaryRole as Role, SPATIAL_SUPPORT_REGION_COUNT
from x5crop.detection.photo_geometry.native_closing_field import ClosingFieldProtection, ClosingFieldRead, continued_limit
from x5crop.detection.photo_geometry.native_closing_stock import ClosingStockContact
from x5crop.detection.photo_geometry.native_compartment_work import NativeCompartmentBudget
from x5crop.detection.photo_geometry.native_material_compartments import (
    NativeCompartmentUnassignedWitness as Hit, NativeMaterialCompartment as Part,
    NativeMaterialPartition as Partition,
)
from x5crop.detection.photo_geometry.native_partition_scene_inventory import NativePartitionSceneRead
from x5crop.detection.photo_geometry.native_seam_coverage import measure_visible_seam, seam_sides
from x5crop.detection.photo_geometry.native_tapered_stock import TaperedGap, _gap_extent, _shared_extent
from x5crop.detection.photo_geometry.native_wall_contacts import contact_replay_work, output_intervals
from x5crop.detection.photo_geometry.template_strip_output import strip_witnesses_covered
from x5crop.detection.photo_geometry.native_paired_advance import ClosingAdvance
from x5crop.detection.photo_geometry.output_model import OutputBoundaryUse
from x5crop.detection.photo_geometry.template_adjacency_coverage import AdjacencyCoverageState
from x5crop.detection.photo_geometry.template_adjacency_topology import (
    AdjacencyContinuityFailureKind, AdjacencyContinuityKind,
)
from x5crop.detection.photo_geometry.template_closing_field import (
    _local_copy, closing_continuity, closing_windows, exterior_obligations,
)
from x5crop.detection.photo_geometry.template_cross_model import (
    CrossHeightInferenceBasis, CrossLongitudinalProjectionFailureKind,
)
from x5crop.detection.photo_geometry.template_model import SequenceBindingUse


class ClosingFieldTest(unittest.TestCase):
    def setUp(self):
        advance = ClosingAdvance(4, tuple(map(Id, ('a', 'b', 'c'))), tuple(map(Id, ('d', 'e', 'f', 'g'))),
            (Span(385., 388.), Span(409., 412.), Span(510., 517.), Span(514., 519.)),
            (10, 75, 140), (Span(12., 24.),)*3, 75.)
        measured = Row(source_id='scan', lane_id='lane', separator_material_ids=(Id('start'), Id('end')))
        self.scan = ClosingFieldProtection('scan', 'lane', BoundaryAxis.X, (750, 150),
            tuple((Span(5.+100*i, 125.+100*i), Span(5., 145.)) for i in range(7)),
            (Id('top'), Id('bottom')), Span(90., 110.), measured, advance, Span(509., 520.), 2, (),
            ((101, 12., 138.), (210, 13., 139.)))

    def seam_setup(self, *, end=116):
        pair = Span(510., 520.)
        full = Span(480., 550.)
        contact = ClosingStockContact(Row(windows=((),)*5), 'abcd', (30, end), 125, Span(511.5, 518.5))
        peaks = tuple((t, pair) for t in (30, 75, 110, 125))
        gap = TaperedGap(5, tuple((i, i+2) for i in range(100, 600, 100)), (Id('b'), Id('c')),
                         'abcd', peaks, ((-.5, full), *peaks, (149.5, full)), full, contact)
        spans = [x for x, _ in self.scan.intervals]
        spans[4:6] = Span(405., 550.), Span(480., 625.)
        raw = tuple(Part(i, x, (), ()) for i, x in enumerate(spans, 1))
        spans[4:6] = Span(405., 552.5), Span(478.5, 625.)
        intervals = tuple((x, Span(19.5, 129.5)) for x in spans)
        scan = replace(self.scan, intervals=intervals, shared=full, cuts=((101, 22., 127.), (210, 23., 128.)))
        width = Row(evidence=scan.measured, sites=tuple(Row(role_index=i) for i in (2, 3, 6, 7)),
                    witnesses=tuple(enumerate(range(4))))
        self.read = ClosingFieldRead(width, (None,)*4, scan)
        hits = tuple(Hit(i, (5, 6)) for i in range(3))
        boxes = Box(33, 479, 42, 490), Box(92, 540, 107, 553), Box(80, 507, 85, 534)
        witnesses = tuple((b, 0) for b in boxes)
        scene = NativePartitionSceneRead(Partition(raw, hits), (), (0, 1, 2),
            tuple((b, Id(str(i)), (0.,)*3) for i, b in enumerate(boxes)), ((0, 5), (1, 5), (2, 5)))
        self.stock = Row(gap=gap, kernels=(4, 8, 1), chains=(), flanks=())
        self.divider = Row(partition=Partition(tuple(Part(i, x, (), ()) for i, x in enumerate(spans, 1)), hits),
            connected_optical=Row(tapered_stock=self.stock, bounded_scene_read=scene),
            roles=Row(original_witnesses=witnesses), width_evidence=scan.measured)

    def remeasure(self, visits=10**6, memory=10**6, minimum=90.):
        d, s = self.divider, self.stock
        self.work = NativeCompartmentBudget('scan', 'lane', available_value_visits=visits,
            persistent_input_bytes=0, maximum_temporary_bytes=memory)
        s.closing_field = measure_visible_seam(self.read, d.connected_optical.bounded_scene_read, d.partition,
            d.roles.original_witnesses, s.gap, s.kernels, Row(frame_width_px=Span(minimum, 150.)), self.work)
        return s.closing_field.protection

    def test_visible_joint_projection_preserves_registration_and_all_measured_pairs(self):
        self.seam_setup()
        original = self.stock.gap
        rows = tuple((t, Span(max(a.minimum, 490.), min(a.maximum, 540.))) for t, a in original.line_bounds)
        gap = replace(original, joint_output_bounds=rows)
        self.assertEqual(gap.projected_extent(150, -.5, 149.5), original.shared)
        visible = gap.visible_extent(150, -.5, 149.5)
        self.assertLess(visible.width, original.shared.width)
        for _, span in gap.paired_bounds:
            self.assertLessEqual(visible.minimum, span.minimum)
            self.assertGreaterEqual(visible.maximum, span.maximum)
        for forged in (rows[:-1], ((0., rows[0][1]), *rows[1:]), ((-.5, Span(470., 550.)), *rows[1:])):
            with self.assertRaisesRegex(ValueError, "joint output projection"):
                replace(original, joint_output_bounds=forged)

    def test_unexplained_angle_or_changed_raw_trace_keeps_the_original_envelope(self):
        import math
        from x5crop.detection.photo_geometry import sequence_direction_measurement as owner

        spec = owner.PHOTO_BOUNDARY_MEASUREMENT_SPEC
        traces = (0., 100., 200.)
        points = {t: Row(trace_coordinate_px=t, coordinate_px=200., localization_interval_px=Span(199.5, 200.5),
                         physical_position_interval_px=Span(196., 204.)) for t in traces}
        region = owner.physical_line_region(tuple((t, p.physical_position_interval_px) for t, p in points.items()),
            math.tan(math.radians(spec.maximum_measurable_line_angle_degrees)), 100.)
        limit = math.degrees(math.atan(.04))
        full = Span(-limit, limit)
        allowance = spec.line_connection_allowance_px(100.)
        edge = Row(full_direction_interval_degrees=full, physical_line_region=region, reference_trace_px=100.,
                   canonical_position_px=200., canonical_direction_degrees=0., fit_direction_interval_degrees=Span(-.1, .1),
                   position_protection_interval_px=Span(199.5-allowance, 200.5+allowance),
                   transition_ids=traces, trace_coordinates_px=traces, native_broad_supports=(),
                   sequence_connection_constraint=None)
        reduced = owner.independent_residual_direction(edge, points, 100.)
        self.assertLess(reduced.width, full.width)
        self.assertLessEqual(reduced.minimum, -.1)
        self.assertGreaterEqual(reduced.maximum, .1)
        edge.full_direction_interval_degrees = Span(-limit, limit+.2)
        self.assertEqual(owner.independent_residual_direction(edge, points, 100.).maximum, limit+.2)
        edge.full_direction_interval_degrees = full
        edge.sequence_connection_constraint = object()
        self.assertEqual(owner.independent_residual_direction(edge, points, 100.), full)
        edge.sequence_connection_constraint = None
        points[0.].physical_position_interval_px = Span(197., 203.)
        self.assertEqual(owner.independent_residual_direction(edge, points, 100.), full)

    def test_connected_component_excludes_only_cells_wholly_on_its_measured_side(self):
        self.seam_setup()
        scan = self.remeasure()
        seam = scan.visible_seam
        self.assertEqual(scan.intervals, self.read.protection.intervals)
        self.assertEqual(seam_sides(scan, self.divider, self.stock), {0: 5, 1: 6})
        self.assertEqual(seam.shared, Span(seam.projected.minimum, 533.5))
        intervals = output_intervals(scan)
        self.assertEqual(intervals[4][0].maximum, 533.5)
        self.assertEqual(intervals[5][0].minimum, seam.projected.minimum)
        self.assertTrue(strip_witnesses_covered(scan, self.divider))
        self.assertEqual(contact_replay_work(scan, self.divider), self.work.steps[0].value_visit_bound)
        self.assertEqual(output_intervals(replace(scan, width_axis=BoundaryAxis.Y)), intervals)
        self.divider.roles.original_witnesses = self.divider.roles.original_witnesses[::-1]
        with self.assertRaisesRegex(ValueError, 'visible seam'):
            strip_witnesses_covered(scan, self.divider)

    def test_no_horizontal_or_vertical_continuation_past_actual_stock(self):
        self.seam_setup(end=105)
        scan = self.remeasure()
        self.assertEqual(seam_sides(scan, self.divider, self.stock), {0: 5})
        self.assertEqual(scan.visible_seam.shared.maximum, 552.5)
        self.stock.gap = replace(self.stock.gap, closing=replace(self.stock.gap.closing,
                                 material_extent=Span(490.5, 518.5)))
        self.assertIs(self.remeasure(), self.read.protection)

    def test_member_specific_adjacency_survives_in_both_windows(self):
        self.seam_setup()
        scan = self.remeasure()
        seam = scan.visible_seam
        rows = [Row(relation_ordinal=i, required_interval_px=Span(495., 534.)) for i in range(1, 7)]
        phase = Row(adjacency_continuity_observations=rows)
        original = tuple(x for x, _ in output_intervals(scan))
        protected = seam.preserve_adjacency(original, phase)
        self.assertEqual(protected[4:6], (Span(405., 534.), Span(495., 625.)))
        rows[4].relation_ordinal = 4
        self.assertFalse(seam.preserve_adjacency(original, phase))
        with self.assertRaises(ValueError):
            replace(scan, visible_seam=replace(seam, ordinal=4))
        with self.assertRaises(ValueError):
            replace(seam, shared=Span(510., 520.))

    def test_visible_seam_budget_and_original_contact_identity_are_mandatory(self):
        self.seam_setup()
        self.assertIsNotNone(self.remeasure().visible_seam)
        visits = self.work.steps[0].value_visit_bound
        for kw in (dict(memory=1), dict(visits=visits-1), dict(minimum=125.)):
            self.assertIs(self.remeasure(**kw), self.read.protection)
        optical = self.divider.connected_optical
        optical.bounded_scene_read = replace(optical.bounded_scene_read, measured_indices=(1, 0, 2))
        self.assertIs(self.remeasure(), self.read.protection)

    def test_missing_peak_does_not_stop_drift_at_the_last_intact_trace(self):
        peaks = ((10, Span(510., 520.)), (60, Span(510., 520.)), (125, Span(511., 519.)))
        lines = ((-.5, Span(510., 520.)), (149.5, Span(510., 520.)))
        closing = Row(missing_trace=125)
        actual = _gap_extent(peaks, lines, 150, closing, 120., 140.)
        self.assertEqual(actual, _shared_extent(peaks[:-1], lines, 150, 120., 140.))
        self.assertGreater(actual.width, _shared_extent(peaks, lines, 150, 120., 140.).width)

    def test_wall_must_reach_both_edges_and_cross_the_sampled_strip(self):
        pixels = np.zeros((22, 31), dtype=bool)
        pixels[3:19] = True
        wall = Row(first=100, material=pixels)
        row = Row(role_index=3, face_id=Id('face'), edge_id=Id('first'), partner_id=Id('peer'))
        edge = Row(observation_id=row.edge_id, polarity=-1, reference_trace_px=15.,
                   physical_line_region=Row(project=lambda _: Span(102., 103.)), sequence_connection_constraint=None,
                   full_position_interval_px=Span(101., 105.), effective_full_position_interval_px=Span(101., 105.))
        peer = Row(observation_id=row.partner_id, polarity=1, reference_trace_px=15.,
                   effective_full_position_interval_px=Span(116., 121.))

        def limit():
            return continued_limit(wall, row, 2, 28, 31, edge, peer, 4, 8)

        item = limit()
        self.assertEqual((item.limit, item.through_column), (105., 106))
        scan = replace(self.scan, limits=(item,))
        peer.full_position_interval_px = peer.effective_full_position_interval_px
        fit = Row(template=Row(count=7, direction=1), role_bindings=[None]*14)
        fit.role_bindings[4] = peer
        self.assertEqual(scan.grid_bounds(fit)[0].source_material_id, row.face_id)
        for role in (2, 3):
            fit.role_bindings[role] = edge
            self.assertEqual(scan.grid_bounds(fit), ())
            fit.role_bindings[role] = None
        for defect, index, value in (
                ('no through column', (slice(None), 4), False),
                ('broken central rectangle', (12, 15), False),
                ('missing far edge', (slice(19, None), slice(None)), True)):
            with self.subTest(defect=defect):
                wall.material = pixels.copy()
                wall.material[index] = value
                self.assertIsNone(limit())
        wall.material = pixels
        peer.observation_id = Id('another')
        self.assertEqual(scan.grid_bounds(fit), ())
        self.assertIsNone(limit())

    def test_either_slot_losing_shared_pixels_or_a_prior_corner_prevents_output(self):
        for i, bound in ((4, Span(405., 519.)), (5, Span(510., 625.))):
            spans = list(self.scan.intervals)
            spans[i] = bound, spans[i][1]
            with self.assertRaises(ValueError):
                replace(self.scan, intervals=tuple(spans))
        for axis in BoundaryAxis.X, BoundaryAxis.Y:
            row = Row(source_extent=Row(width=750, height=750), mandatory_source_footprint=((10., 10.),),
                      envelope=Row(canonical_source_footprint=((4.99, 10.),)))
            measured = Row(width_axis=axis, frames=(Row(),))
            self.assertEqual(closing_windows(replace(self.scan, width_axis=axis), measured, (row,),
                                             self.scan.intervals[:1]), ())

    def test_only_one_unresolved_seam_with_both_original_faces_and_complete_coverage(self):
        direct = Row(state=State.SUPPORTED)
        scan = self.scan
        pairs = tuple(Row(state=State.SUPPORTED, relation_ordinal=j+1) for j in range(6))
        seam = pairs[4]
        seam.__dict__.update(state=State.UNAVAILABLE, kind=AdjacencyContinuityKind.UNRESOLVED,
            failure_kind=AdjacencyContinuityFailureKind.SIGNED_GAP_CROSSES_ZERO,
            covering_query_ids=(Id('query'),), separator_band_observation_ids=(Id('b'),),
            end_observation_id=Id('f'), next_start_observation_id=Id('g'), required_interval_px=scan.shared,
            signed_gap_interval_px=scan.advance.second, canonical_signed_gap_px=0.)
        coverage = tuple(Row(state=AdjacencyCoverageState.COMPLETE, normal_inference_required=False) for _ in pairs)
        phase = Row(best=Row(frame_width_inference=None), direct_role_binding_authority=direct,
                    calibrated_nominal_grid_evidence=direct, global_lattice_authority=None,
                    outer_frame_observation_authority=None, adjacency_continuity_observations=pairs,
                    adjacency_observation_coverage=coverage)
        adj = Row(state=State.UNAVAILABLE, registered_role_associations=(), fit=phase.best,
                  direct_role_authority=direct, continuity=pairs, coverage=coverage)
        self.assertTrue(closing_continuity(scan, phase, adj))
        for obj, key, value in ((seam, 'end_observation_id', Id('g')), (seam, 'covering_query_ids', ()),
                (seam, 'separator_band_observation_ids', (Id('a'),)), (seam, 'signed_gap_interval_px', Span(0., 9.)),
                (seam, 'required_interval_px', Span(508., 520.)), (pairs[1], 'state', State.UNAVAILABLE),
                (adj, 'state', State.CONTRADICTED), (phase, 'adjacency_observation_coverage', coverage[:-1])):
            prior = getattr(obj, key)
            setattr(obj, key, value)
            self.assertFalse(closing_continuity(scan, phase, adj), key)
            setattr(obj, key, prior)

    def test_exterior_requires_strict_separation_on_each_registered_ray(self):
        def binding(name, role, span):
            return Row(observation_id=Id(name), role=role, trace_coordinates_px=(101, 210),
                       trace_position_intervals_px=(span, span), role_authorized=True,
                       independent_support_region_count=SPATIAL_SUPPORT_REGION_COUNT)

        first = binding('visible', Role.TOP, Span(13., 16.))
        top = binding('near', Role.TOP, Span(3., 11.))
        bottom = binding('far', Role.BOTTOM, Span(140., 147.))
        shared = dict(boundary_use=OutputBoundaryUse.APERTURE_PAIR, conditional_family_ids=(),
                      measurement_scope_id=None, height_compatibility_px=Span(85., 115.))
        primary = Row(**shared, single_side_inferred=True, direct_bindings=(first,),
                      height_inference_basis=CrossHeightInferenceBasis.APERTURE_ASPECT_RATIO,
                      longitudinal_projection_authority=Row(state=State.SUPPORTED))
        failure = CrossLongitudinalProjectionFailureKind.INDEPENDENT_DOMAIN_SUPPORT_UNAVAILABLE
        other = Row(**shared, direct_pair=True, direct_bindings=(top, bottom),
                    longitudinal_projection_authority=Row(failure_kind=failure))
        context = Row(competition=Row(best=primary, runner_up=other),
                      registration_observation_ids=(Id('visible'), Id('near'), Id('far')),
                      solver_top_observation_ids=(Id('visible'), Id('near')), solver_bottom_observation_ids=(Id('far'),))
        self.assertEqual(exterior_obligations(self.scan, context), Span(3., 147.))
        for obj, key, value in ((top, 'trace_coordinates_px', (101, 211)), (top, 'role_authorized', False),
                (top, 'trace_position_intervals_px', (Span(3., 12.), Span(3., 11.))),
                (bottom, 'trace_position_intervals_px', (Span(140., 147.), Span(139., 147.))),
                (context, 'solver_top_observation_ids', (Id('visible'),)), (other, 'measurement_scope_id', 'local')):
            prior = getattr(obj, key)
            setattr(obj, key, value)
            self.assertIsNone(exterior_obligations(self.scan, context), key)
            setattr(obj, key, prior)

    def test_both_copied_grid_ranges_must_reconstruct_exactly(self):
        binding = Row(use=SequenceBindingUse.LOCAL_REFINEMENT, full_position_interval_px=Span(11., 15.),
                      fit_position_interval_px=Span(12., 14.))
        common = dict(pitch_fit=1, phase_lattice_fit=2, adjacency_relations=(), model_role_positions_px=(13.,))
        prior = Row(**common, role_bindings=(None,), model_full_role_intervals_px=(Span(8., 16.),),
                    model_role_intervals_px=(Span(10., 13.),))
        fit = Row(**common, role_bindings=(binding,), model_full_role_intervals_px=(Span(8., 16.),),
                  model_role_intervals_px=(Span(10., 14.),))
        self.assertTrue(_local_copy((prior, fit), fit, 0, binding))
        self.assertFalse(_local_copy((fit, prior), fit, 0, binding))
        for key in ('model_full_role_intervals_px', 'model_role_intervals_px'):
            old = getattr(fit, key)
            setattr(fit, key, (Span(7., 17.),))
            self.assertFalse(_local_copy((prior, fit), fit, 0, binding))
            setattr(fit, key, old)
