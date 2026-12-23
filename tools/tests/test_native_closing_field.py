"""A disappearing gap may be shared for output only by its two measured neighbours."""

from dataclasses import replace
from types import SimpleNamespace as Row
import unittest

import numpy as np

from x5crop.domain import EvidenceState as State, FiniteInterval as Span, ObservationId as Id
from x5crop.detection.photo_geometry.model import BoundaryAxis, BoundaryRole as Role, SPATIAL_SUPPORT_REGION_COUNT
from x5crop.detection.photo_geometry.native_closing_field import ClosingFieldProtection, continued_limit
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
