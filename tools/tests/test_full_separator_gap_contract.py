"""Full native separator states survive statistical gap registration.

Fixtures compile complete raw families through the production Sequence edge
measurement owner. No TIFF, detector, golden label or output approval is used.
"""

from contextlib import ExitStack
from copy import deepcopy
from dataclasses import replace
import math
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np

from tools.regression import report_validation
from tools.tests.test_physical_line_region_contract import _points
from tools.tests.test_template_adjacency_topology_contract import _contact_fit
from tools.tests.template_test_support import phase_separator, phase_sequence_measurement, phase_template
from x5crop.domain import EvidenceState, FiniteInterval, ObservationId, PositiveInterval
from x5crop.detection.photo_geometry import template_adjacency_topology as topology_owner
from x5crop.detection.photo_geometry import template_residual as residual_owner
from x5crop.detection.photo_geometry.model import BoundaryAxis, BoundaryEvidenceState, BoundaryRole, PHOTO_BOUNDARY_MEASUREMENT_SPEC
from x5crop.detection.photo_geometry.native_separator_rails import (
    _read_separator_rails, NativeSeparatorRailRead,
    observe_separator_rails, plan_separator_rails, replay_separator_rails,
)
from x5crop.detection.photo_geometry.observation_types import (
    BasicAxisProfile, BoundaryEdgeMeasurementBasis, NativeSeparatorGapBound, ProfileRun, SeparatorMaterialRegionState,
)
from x5crop.detection.photo_geometry.observations import build_sequence_edge_observations
from x5crop.detection.photo_geometry.separator_material import registered_separator_signed_gap, separator_full_gap_interval
from x5crop.detection.photo_geometry.template_adjacency_coverage import assess_adjacency_observation_coverage
from x5crop.detection.photo_geometry.template_adjacency_topology import (
    AdjacencyContinuityFailureKind, AdjacencyContinuityKind, AdjacencyContinuityObservation,
    assess_phase_candidate_adjacency, observe_adjacency_continuity,
)
from x5crop.detection.photo_geometry.template_direct_role_authority import assess_direct_role_binding_authority
from x5crop.detection.photo_geometry.template_frame_width import (
    SourceFrameWidthAuthorityFailureKind, _failed_source_width_authority,
)
from x5crop.detection.photo_geometry.template_phase_competition import fit_template_phase
from x5crop.detection.photo_geometry.template_residual import (
    ResidualPattern, derive_adjacency_relations, derive_candidate_separator_relations,
)
from x5crop.report.read_models import typed_read_model


TRACES = (0, 10, 20)


def _reflect(interval, origin=300.0):
    return FiniteInterval(origin-interval.maximum,origin-interval.minimum)


def _case(*,end_physical=(108.0,112.0),start_physical=(126.0,138.0),direction=1):
    coordinates = (10.0,110.0,128.0,228.0)
    physical = ((8.0,12.0),end_physical,start_physical,(226.0,230.0))
    raw = []
    runs = []
    for index,(coordinate,bounds) in enumerate(zip(coordinates,physical,strict=True)):
        transitions = tuple(replace(point.transition,
            transition_id=ObservationId(f'full-gap:raw:{index}:{ordinal}'),query_id='query:full-gap-native',
            canonical_coordinate_px=coordinate,localization_interval_px=FiniteInterval(coordinate-.2,coordinate+.2),
            polarity=1 if index%2==0 else -1,left_tone_mean=10.0 if index%2==0 else 30.0,
            right_tone_mean=30.0 if index%2==0 else 10.0)
            for ordinal,point in enumerate(_points(TRACES,(bounds,)*len(TRACES))))
        raw.extend(transitions)
        runs.append(ProfileRun(run_id=f'full-gap:run:{index}',coordinate_interval_px=FiniteInterval(*bounds),
            transition_ids=tuple(point.transition_id for point in transitions),trace_coordinates_px=TRACES,
            role_hint=None,qualified_anchor_roles=(BoundaryRole.START,BoundaryRole.END),support_fraction=1.0,
            continuous_support_fraction=1.0,fit_residual_px=0.0,evidence_strength=10.0))
    edges = build_sequence_edge_observations(BasicAxisProfile('sequence',301,TRACES,tuple(runs)),
        {str(point.transition_id):point for point in raw},queried_trace_coordinates_px=TRACES,
        reference_trace_px=10.0,boundary_axis_scale_px_per_mm=PositiveInterval.exact(10.0),
        measurement_basis=BoundaryEdgeMeasurementBasis.DIRECT_TRACE)
    if len(edges)!=4 or any(edge.physical_line_region is None for edge in edges):
        raise AssertionError('complete synthetic raw did not produce four native joint families')
    spec = phase_template(2)
    if direction < 0:
        # Recompile reflected raw through the same native measurement owner;
        # do not hand-fill a reflected joint or a fitted role assignment.
        run_order = tuple(edge.run_id for edge in edges)
        raw = [replace(point,canonical_coordinate_px=300.0-point.canonical_coordinate_px,
            localization_interval_px=_reflect(point.localization_interval_px),
            physical_position_interval_px=_reflect(point.physical_position_interval_px),polarity=-point.polarity,
            left_tone_mean=point.right_tone_mean,right_tone_mean=point.left_tone_mean,
            left_texture_mean=point.right_texture_mean,right_texture_mean=point.left_texture_mean)
            for point in raw]
        reflected_runs = tuple(sorted((replace(run,coordinate_interval_px=_reflect(run.coordinate_interval_px)) for run in runs),
            key=lambda run:(run.coordinate_interval_px.center,run.run_id)))
        reflected_edges = build_sequence_edge_observations(BasicAxisProfile('sequence',301,TRACES,reflected_runs),
            {str(point.transition_id):point for point in raw},queried_trace_coordinates_px=TRACES,
            reference_trace_px=10.0,boundary_axis_scale_px_per_mm=PositiveInterval.exact(10.0),
            measurement_basis=BoundaryEdgeMeasurementBasis.DIRECT_TRACE)
        by_run = {edge.run_id:edge for edge in reflected_edges}
        edges = tuple(by_run[run_id] for run_id in run_order)
        spec = replace(spec,direction=-1,phase_lattice_authority=replace(spec.phase_lattice_authority,cycle_origin_px=300.0))
    measurement = replace(phase_sequence_measurement('full-gap-native',FiniteInterval(0.0,300.0)),transitions=tuple(raw))
    phase = fit_template_phase(edges,spec,sequence_measurement_sets=(measurement,))
    if phase.best is None or phase.best.binding_observation_ids!=tuple(edge.observation_id for edge in edges):
        raise AssertionError('real phase fitter did not retain the complete original role mapping')
    fit = phase.best
    end,start = edges[1:3]
    left,right = (end,start) if direction>0 else (start,end)
    statistical_gap = FiniteInterval(right.fit_position_interval_px.minimum-left.fit_position_interval_px.maximum,
        right.fit_position_interval_px.maximum-left.fit_position_interval_px.minimum)
    band = replace(phase_separator('full-gap:band',left,right,statistical_gap),
        transition_ids=(*left.transition_ids,*right.transition_ids))
    direct = assess_direct_role_binding_authority(fit,edges,(band,),(measurement,))
    if direct.state!=EvidenceState.SUPPORTED:
        raise AssertionError('native fixture did not retain its original direct-role authority')
    coverage = assess_adjacency_observation_coverage(fit,(measurement,),directly_observed_ordinals=())
    return SimpleNamespace(fit=fit,phase=phase,edges=edges,band=band,raw=tuple(raw),measurement=measurement,
        direct=direct,coverage=coverage)


def _observe(case,*,bands=None,fit=None):
    return observe_adjacency_continuity(case.fit if fit is None else fit,case.edges,
        (case.band,) if bands is None else bands,case.coverage,direct_role_authority=case.direct)


def _parent_records(case):
    fits = tuple(fit for fit in (case.phase.best,case.phase.runner_up) if fit is not None)
    assessments = tuple(assess_phase_candidate_adjacency(fit,case.edges,(case.band,),(case.measurement,)) for fit in fits)
    phase = replace(case.phase,retained_adjacency_assessments=assessments)
    width = _failed_source_width_authority(phase,EvidenceState.UNAVAILABLE,
        SourceFrameWidthAuthorityFailureKind.SOURCE_WIDTH_CLOSURE_UNAVAILABLE,'fixture preserves no source-W closure')
    lane = {'lane_id':case.measurement.query.lane_id,'phase_competition':typed_read_model(phase),
        'phase_input':{'source_domain':None},
        'source_frame_width_authority':typed_read_model(width),
        'observations':{'sequence_edges':typed_read_model(case.edges),'separator_bands':typed_read_model((case.band,)),
            'overlap_edge_pair_observations':[],'outer_material_boundaries':[]}}
    production = {'retained_adjacency_assessments':deepcopy(lane['phase_competition']['retained_adjacency_assessments']),
                  'terminal_frame_review':typed_read_model(phase.terminal_frame_review),
                  'terminal_review_work_bound':phase.receipt.terminal_review_work_bound}
    return lane,production,[typed_read_model(case.measurement)]


class FullSeparatorGapContractTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.case = _case()

    def test_independent_endpoint_arithmetic_orientation_and_expansion(self):
        end,start,registered = FiniteInterval(10.0,14.0),FiniteInterval(22.0,31.0),FiniteInterval(13.0,15.0)
        self.assertEqual(separator_full_gap_interval(end,start,1,registered),FiniteInterval(8.0,21.0))
        self.assertEqual(separator_full_gap_interval(start,end,-1,registered),FiniteInterval(8.0,21.0))
        expanded = separator_full_gap_interval(FiniteInterval(8.0,16.0),FiniteInterval(20.0,34.0),1,registered)
        self.assertEqual(expanded,FiniteInterval(4.0,26.0))
        self.assertEqual(separator_full_gap_interval(FiniteInterval(20.0,34.0),FiniteInterval(8.0,16.0),-1,registered),expanded)
        for endpoint in (8.0,21.0):self.assertTrue(expanded.contains(endpoint))
        self.assertEqual(separator_full_gap_interval(end,start,1,FiniteInterval(0.0,40.0)),FiniteInterval(0.0,40.0))
        self.assertEqual(separator_full_gap_interval(FiniteInterval(10.0,30.0),start,1,registered).minimum,-8.0)
        for invalid in (True,0,2):
            with self.subTest(direction=invalid),self.assertRaises(TypeError):
                separator_full_gap_interval(end,start,invalid,registered)

    def test_complete_raw_four_degree_joint_witness_survives_full_gap(self):
        case = self.case
        end,start = case.edges[1:3]
        self.assertEqual(PHOTO_BOUNDARY_MEASUREMENT_SPEC.maximum_measurable_line_angle_degrees,4.0)
        maximum_slope = math.tan(math.radians(4.0))
        raw = {point.transition_id:point for point in case.raw}
        def satisfies_raw(edge,vertex):
            return all(point.physical_position_interval_px.minimum <= math.fsum((
                vertex[0],vertex[1]*(point.trace_coordinate_px-edge.reference_trace_px)))
                <= point.physical_position_interval_px.maximum
                for identity in edge.transition_ids for point in (raw[identity],))
        candidates = []
        for ev in end.physical_line_region.vertices:
            for sv in start.physical_line_region.vertices:
                gap = sv[0]-ev[0]
                endpoints = tuple((sv[0]+sv[1]*(trace-10.0))-(ev[0]+ev[1]*(trace-10.0)) for trace in (0,20))
                if (gap>case.band.gap_interval_px.maximum and min(endpoints)>0
                        and satisfies_raw(end,ev) and satisfies_raw(start,sv)):
                    candidates.append((gap,ev,sv))
        gap,ev,sv = max(candidates,key=lambda item:item[0])
        for edge,vertex in ((end,ev),(start,sv)):
            self.assertLessEqual(abs(vertex[1]),maximum_slope+1.0e-12)
            for identity in edge.transition_ids:
                point = raw[identity]
                value = math.fsum((vertex[0],vertex[1]*(point.trace_coordinate_px-edge.reference_trace_px)))
                self.assertGreaterEqual(value,point.physical_position_interval_px.minimum)
                self.assertLessEqual(value,point.physical_position_interval_px.maximum)
        full = separator_full_gap_interval(end.full_position_interval_px,start.full_position_interval_px,1,case.band.gap_interval_px)
        self.assertFalse(case.band.gap_interval_px.contains(gap))
        self.assertTrue(full.contains(gap))
        self.assertTrue(set(end.transition_ids).isdisjoint(start.transition_ids))

    def test_continuity_and_candidate_before_grid_keep_asymmetric_full_and_fitted_canonical(self):
        case = self.case
        before = case.fit.role_bindings
        expected = separator_full_gap_interval(case.edges[1].effective_full_position_interval_px,
            case.edges[2].effective_full_position_interval_px,1,case.band.gap_interval_px)
        (fact,) = _observe(case)
        self.assertEqual(fact.kind,AdjacencyContinuityKind.SEPARATOR_MATERIAL)
        self.assertEqual(fact.signed_gap_interval_px,expected)
        self.assertEqual(fact.canonical_signed_gap_px,case.band.gap_interval_px.center)
        self.assertNotAlmostEqual(expected.center,fact.canonical_signed_gap_px)
        (candidate,) = derive_candidate_separator_relations(case.fit,case.direct,(case.band,),FiniteInterval.exact(120.0))
        self.assertEqual(candidate.signed_gap_interval_px,expected)
        self.assertEqual(candidate.canonical_signed_gap_px,case.band.gap_interval_px.center)
        analysis = derive_adjacency_relations(case.fit,(fact,))
        self.assertEqual(analysis.adjacency_facts[0].gap_interval_px,expected)
        self.assertEqual(analysis.adjacency_facts[0].canonical_gap_px,case.band.gap_interval_px.center)
        self.assertEqual(analysis.relations[0].canonical_signed_gap_px,case.band.gap_interval_px.center)
        self.assertEqual(case.fit.role_bindings,before)
        self.assertEqual((fact.relation_ordinal,candidate.relation_ordinal),(1,1))

    def test_reverse_candidate_uses_same_band_pair_in_template_direction(self):
        case = _case(direction=-1)
        expected = separator_full_gap_interval(case.edges[1].full_position_interval_px,
            case.edges[2].full_position_interval_px,-1,case.band.gap_interval_px)
        (fact,) = _observe(case)
        self.assertEqual(fact.signed_gap_interval_px,expected)
        self.assertEqual(fact.canonical_signed_gap_px,case.band.gap_interval_px.center)
        # The band's left/right order is geometric; END/START is the fixed
        # role order. Reversing direction must swap the lookup, not the roles.
        self.assertEqual(case.band.right_edge_observation_id,case.fit.role_bindings[1].observation_id)
        self.assertEqual(case.band.left_edge_observation_id,case.fit.role_bindings[2].observation_id)
        relations = derive_candidate_separator_relations(case.fit,case.direct,(case.band,),FiniteInterval.exact(120.0))
        self.assertEqual(len(relations),1)
        self.assertEqual(relations[0].signed_gap_interval_px,expected)
        self.assertEqual(relations[0].end_edge_observation_id,case.edges[1].observation_id)
        self.assertEqual(relations[0].next_start_edge_observation_id,case.edges[2].observation_id)

    def test_native_raster_proves_a_gap_only_with_connected_original_rails(self):
        case = _case(end_physical=(99.0, 125.0), start_physical=(114.0, 140.0))
        end, start = case.edges[1:3]
        raw = {point.transition_id: point for point in case.raw}
        raster = np.full((24, 301, 3), 42000, dtype=np.uint16)
        raster[:, 110:128] = 1000
        request = dict(trace_interval=(0, 24), coordinate_length=301)
        self.assertIsNone(plan_separator_rails(case.band, end, start, raw, case.measurement.query, **request))
        measurement = phase_sequence_measurement(
            'full-gap-native', FiniteInterval(0.0, 300.0), trace_positions_px=tuple(range(0, 23, 2)),
        )
        plan = plan_separator_rails(case.band, end, start, raw, measurement.query, **request)
        self.assertIsNotNone(plan)
        proof = observe_separator_rails(raster, plan)
        self.assertIsNotNone(proof)
        self.assertGreater(proof.gap_across_lane_px.minimum, 0.0)
        self.assertTrue(proof.gap_at_reference_px.contains(18.0))
        self.assertEqual(replay_separator_rails(proof, plan), proof)

        vertical_query = replace(measurement.query, boundary_axis=BoundaryAxis.Y)
        vertical_plan = plan_separator_rails(case.band, end, start, raw, vertical_query, **request)
        self.assertIsNotNone(vertical_plan)
        vertical_proof = observe_separator_rails(raster.transpose(1, 0, 2), vertical_plan)
        self.assertIsNotNone(vertical_proof)
        self.assertEqual(vertical_proof.gap_across_lane_px, proof.gap_across_lane_px)

        raster[7:16] = 1000
        self.assertIsNone(observe_separator_rails(raster, plan))

    def test_joint_channels_need_two_connected_luma_faces_and_all_original_columns(self):
        case = _case(end_physical=(99., 125.), start_physical=(114., 140.))
        raw = {point.transition_id: point for point in case.raw}
        measurement = phase_sequence_measurement(
            'full-gap-native', FiniteInterval(0., 300.), trace_positions_px=tuple(range(0, 23, 2)),
        )
        plan = plan_separator_rails(case.band, *case.edges[1:3], raw, measurement.query,
                                    trace_interval=(0, 72), coordinate_length=301)
        # The green gradient broadens the luma response. The red and blue
        # transitions remain on the two original faces of the dark band.
        rgb = np.full((72, 301, 3), 42000, dtype=np.uint16)
        rgb[:, 110:128] = 1000
        rgb[:, 110:128, 1] += (np.maximum(np.abs(np.arange(18)-8)-2, 0)*640).astype(np.uint16)
        rgb[24:] = 1000
        initial = _read_separator_rails(rgb, plan, False)
        self.assertEqual(initial, NativeSeparatorRailRead(plan, None))
        read = _read_separator_rails(rgb, plan, True)
        proof = read.observation
        self.assertTrue(read.checked_channels)
        self.assertGreater(proof.gap_across_lane_px.minimum, 0.)
        self.assertTrue(proof.gap_at_reference_px.contains(18.))
        self.assertEqual(replay_separator_rails(proof, plan), proof)
        self.assertEqual(read.value_visit_bound, initial.value_visit_bound + plan.channel_visits)
        self.assertEqual(read.temporary_byte_bound, initial.temporary_byte_bound + plan.channel_bytes)
        left, right = proof.channel_masks
        for altered in ((), (left,), (left[:2], right), (right, left),
                        (('0'*len(left[0]), *left[1:]), right)):
            with self.assertRaises(ValueError):
                replay_separator_rails(replace(proof, channel_masks=altered), plan)
        with self.assertRaises(ValueError):
            replace(read, checked_channels=False)
        for channel in range(3):
            damaged = rgb.copy()
            damaged[9:12, :, channel] = 42000
            if channel == 1:
                damaged[9:12, 110:128, 0] = 1000 + 4*(rgb[9:12, 110:128, 1]-1000)
            failed = _read_separator_rails(damaged, plan, True)
            self.assertIsNone(failed.observation)
            self.assertTrue(failed.checked_channels)
            self.assertEqual(failed.value_visit_bound, read.value_visit_bound)

    def test_native_same_trace_bound_reaches_both_consumers_without_moving_either_role(self):
        case = _case(end_physical=(108.0,130.0),start_physical=(124.0,138.0))
        (original,) = _observe(case)
        self.assertEqual(original.failure_kind,AdjacencyContinuityFailureKind.SIGNED_GAP_CROSSES_ZERO)
        bound = NativeSeparatorGapBound("registered-source",case.band.observation_id,case.band.left_edge_observation_id,
            case.band.right_edge_observation_id,10.,FiniteInterval(8.,22.),FiniteInterval(6.,28.))
        band = replace(case.band,native_gap_bound=bound)
        before = case.fit.role_bindings
        (measured,) = _observe(case,bands=(band,))
        (candidate,) = derive_candidate_separator_relations(case.fit,case.direct,(band,),FiniteInterval.exact(120.0))
        self.assertEqual(measured.signed_gap_interval_px,bound.at_reference_px)
        self.assertEqual(candidate.signed_gap_interval_px,bound.at_reference_px)
        self.assertEqual(case.fit.role_bindings,before)
        with self.assertRaises(ValueError):
            replace(band,native_gap_bound=replace(bound,band_id=ObservationId("another-band")))

    def test_cross_zero_and_zero_endpoint_keep_failed_band_and_original_representative(self):
        for end_bounds,start_bounds,minimum in (((108.0,130.0),(124.0,138.0),-6.0),
                                                ((108.0,124.0),(124.0,138.0),0.0)):
            with self.subTest(minimum=minimum):
                case = _case(end_physical=end_bounds,start_physical=start_bounds)
                before = case.fit.role_bindings
                (fact,) = _observe(case)
                self.assertEqual(fact.state,EvidenceState.UNAVAILABLE)
                self.assertEqual(fact.kind,AdjacencyContinuityKind.UNRESOLVED)
                self.assertEqual(fact.failure_kind,AdjacencyContinuityFailureKind.SIGNED_GAP_CROSSES_ZERO)
                self.assertEqual(fact.signed_gap_interval_px.minimum,minimum)
                self.assertEqual(fact.separator_band_observation_ids,(case.band.observation_id,))
                self.assertEqual(fact.canonical_signed_gap_px,case.band.gap_interval_px.center)
                self.assertEqual(derive_adjacency_relations(case.fit,(fact,)).pattern,ResidualPattern.UNRESOLVED)
                assessment = assess_phase_candidate_adjacency(case.fit,case.edges,(case.band,),(case.measurement,))
                self.assertEqual(assessment.state,EvidenceState.UNAVAILABLE)
                self.assertFalse(assessment.registered_role_associations)
                self.assertEqual(derive_candidate_separator_relations(case.fit,case.direct,(case.band,),FiniteInterval.exact(120.0)),())
                self.assertEqual(case.fit.role_bindings,before)

    def test_contradiction_multiple_bands_and_missing_binding_are_not_revived(self):
        case = self.case
        contradicted = replace(case.band,evidence_state=BoundaryEvidenceState.CONTRADICTION,
            material_support_region_count=1,material_regions=tuple(region if i==0 else
                replace(region,state=SeparatorMaterialRegionState.TONE_UNRESOLVED)
                for i,region in enumerate(case.band.material_regions)))
        extra = replace(case.band,observation_id=ObservationId('full-gap:competing-band'))
        for bands,failure in (((contradicted,),AdjacencyContinuityFailureKind.SEPARATOR_MATERIAL_UNRESOLVED),
                              ((case.band,extra),AdjacencyContinuityFailureKind.MULTIPLE_SEPARATOR_BANDS)):
            with self.subTest(failure=failure):
                (fact,) = _observe(case,bands=bands)
                self.assertEqual(fact.state,EvidenceState.UNAVAILABLE)
                self.assertEqual(fact.failure_kind,failure)
                self.assertEqual(set(fact.separator_band_observation_ids),{band.observation_id for band in bands})
                self.assertEqual(derive_candidate_separator_relations(case.fit,case.direct,bands,FiniteInterval.exact(120.0)),())
        missing = replace(case.fit,role_bindings=(case.fit.role_bindings[0],None,*case.fit.role_bindings[2:]))
        self.assertEqual(derive_candidate_separator_relations(missing,case.direct,(case.band,),FiniteInterval.exact(120.0)),())
        (fact,) = _observe(case,fit=missing)
        self.assertNotEqual(fact.kind,AdjacencyContinuityKind.SEPARATOR_MATERIAL)
        self.assertIsNone(missing.role_bindings[1])

    def test_supported_canonical_deletion_or_outside_value_is_rejected_by_typed_reader(self):
        (fact,) = _observe(self.case)
        raw = typed_read_model(fact)
        self.assertEqual(report_validation._read_common_proof(raw,AdjacencyContinuityObservation),fact)
        for value in (None,False,fact.signed_gap_interval_px.maximum+1.0):
            changed = {**raw,'canonical_signed_gap_px':value}
            with self.subTest(value=value),self.assertRaises(ValueError):
                report_validation._read_common_proof(changed,AdjacencyContinuityObservation)
        del raw['canonical_signed_gap_px']
        with self.assertRaises(ValueError):
            report_validation._read_common_proof(raw,AdjacencyContinuityObservation)

    def test_failed_band_keeps_its_canonical_in_typed_readback(self):
        case = _case(end_physical=(108.0,130.0),start_physical=(124.0,138.0))
        (fact,) = _observe(case)
        self.assertEqual(fact.failure_kind,AdjacencyContinuityFailureKind.SIGNED_GAP_CROSSES_ZERO)
        self.assertEqual(fact.separator_band_observation_ids,(case.band.observation_id,))
        raw = typed_read_model(fact)
        for value in (None,fact.signed_gap_interval_px.maximum+1.0):
            with self.subTest(value=value),self.assertRaises(ValueError):
                report_validation._read_common_proof({**raw,'canonical_signed_gap_px':value},AdjacencyContinuityObservation)

    def test_terminal_order_and_work_require_original_parent_evidence(self):
        lane, production, queries = _parent_records(self.case)
        for changed in (dict(terminal_frame_review={}), dict(terminal_review_work_bound=1)):
            with self.subTest(changed=changed), self.assertRaisesRegex(ValueError, "terminal Review"):
                report_validation._validate_retained_adjacency_assessments(lane, {**production, **changed}, queries)

    def test_in_range_full_midpoint_requires_real_parent_replay(self):
        lane,production,queries = _parent_records(self.case)
        report_validation._validate_retained_adjacency_assessments(lane,production,queries)
        changed_lane,changed_production = deepcopy(lane),deepcopy(production)
        fact = changed_lane['phase_competition']['retained_adjacency_assessments'][0]['continuity'][0]
        interval = fact['signed_gap_interval_px']
        fact['canonical_signed_gap_px'] = (interval['minimum']+interval['maximum'])/2.0
        # A locally valid interval representative still needs its band parent.
        report_validation._read_common_proof(fact,AdjacencyContinuityObservation)
        changed_production['retained_adjacency_assessments'] = deepcopy(changed_lane['phase_competition']['retained_adjacency_assessments'])
        with patch.object(report_validation,'assess_phase_candidate_adjacency',wraps=assess_phase_candidate_adjacency) as replay:
            with self.assertRaisesRegex(ValueError,'candidate-owned physical evidence'):
                report_validation._validate_retained_adjacency_assessments(changed_lane,changed_production,queries)
            self.assertGreater(replay.call_count,0)

    def test_band_provenance_deletion_is_rejected_by_actual_original_parent_replay(self):
        case = _case(end_physical=(108.0,130.0),start_physical=(124.0,138.0))
        lane,production,queries = _parent_records(case)
        report_validation._validate_retained_adjacency_assessments(lane,production,queries)
        changed_lane,changed_production = deepcopy(lane),deepcopy(production)
        fact = changed_lane['phase_competition']['retained_adjacency_assessments'][0]['continuity'][0]
        fact['separator_band_observation_ids'] = []
        fact['canonical_signed_gap_px'] = None
        # Unresolved non-band gaps are legitimate DTOs. Only original-parent
        # replay can distinguish this attempted deletion of an actual band.
        report_validation._read_common_proof(fact,AdjacencyContinuityObservation)
        changed_production['retained_adjacency_assessments'] = deepcopy(changed_lane['phase_competition']['retained_adjacency_assessments'])
        without_parent = deepcopy(lane)
        without_parent['observations']['separator_bands'] = []
        for modified,recorded in ((changed_lane,changed_production),(without_parent,production)):
            with patch.object(report_validation,'assess_phase_candidate_adjacency',wraps=assess_phase_candidate_adjacency) as replay:
                with self.assertRaisesRegex(ValueError,'candidate-owned physical evidence'):
                    report_validation._validate_retained_adjacency_assessments(modified,recorded,queries)
                self.assertGreater(replay.call_count,0)

    def test_existing_contact_does_not_consume_a_separator_gap(self):
        fit,edges = _contact_fit()
        measurement = phase_sequence_measurement('contact-preserved',FiniteInterval(0.0,500.0))
        coverage = assess_adjacency_observation_coverage(fit,(measurement,),directly_observed_ordinals=())
        with patch.object(topology_owner,'registered_separator_signed_gap',side_effect=AssertionError('contact consumed separator gap')):
            (fact,) = observe_adjacency_continuity(fit,edges,(),coverage)
        self.assertEqual(fact.kind,AdjacencyContinuityKind.CONTACT)
        self.assertIsNone(fact.canonical_signed_gap_px)

    def test_gap_owners_add_no_pixel_fit_or_lp_calls(self):
        # Real raw/Sequence/phase fixture construction finished before these
        # spies. Only the arithmetic gap and its two consumers run below.
        case = self.case
        blocked = (
            'x5crop.detection.photo_geometry.registered_measurement.measure_registered_queries',
            'x5crop.detection.photo_geometry.robust_line_fit.fit_transition_line',
            'x5crop.detection.photo_geometry.template_phase_competition.fit_template_phase',
            'x5crop.detection.photo_geometry.template_feasible_geometry.linprog',
            'x5crop.detection.photo_geometry.template_nominal_grid_authority.linprog',
        )
        with ExitStack() as stack:
            spies = [stack.enter_context(patch(name,side_effect=AssertionError('gap owner requested new measurement or solve')))
                     for name in blocked]
            with (patch.object(topology_owner,'registered_separator_signed_gap',wraps=registered_separator_signed_gap) as continuity_gap,
                  patch.object(residual_owner,'registered_separator_signed_gap',wraps=registered_separator_signed_gap) as candidate_gap):
                (fact,) = _observe(case)
                derive_candidate_separator_relations(case.fit,case.direct,(case.band,),FiniteInterval.exact(120.0))
                derive_adjacency_relations(case.fit,(fact,))
                continuity_gap.assert_called_once()
                candidate_gap.assert_called_once()
            for spy in spies:spy.assert_not_called()


if __name__ == '__main__':
    unittest.main()
