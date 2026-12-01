from dataclasses import replace
import unittest

from tools.tests.photo_geometry_support import make_side_measurement_set
from x5crop.domain import PositiveInterval
from x5crop.run_local_identity import source_identity_scope
from x5crop.detection.photo_geometry.observation_types import BoundaryEdgeMeasurementBasis
from x5crop.detection.photo_geometry.observations import build_sequence_edge_observations
from x5crop.detection.photo_geometry.profile_adapters import sequence_profile_from_regions
from x5crop.detection.photo_geometry.sequence_edge_families import merge_sequence_edge_families
from x5crop.detection.photo_geometry.sequence_polarity_model import SequencePolarityRegionFailure, SequencePolarityState
from x5crop.detection.photo_geometry.sequence_polarity_views import prepare_sequence_polarity_views
from x5crop.detection.photo_geometry.transition_tracking import track_side_transition_regions


SCALE = PositiveInterval.exact(10.0)


def measurement(*, alternating=False):
    values = tuple(((99.0 if index%2==0 else 101.0) if alternating else 100.0,)
                   for index in range(12))
    result = make_side_measurement_set(values)
    return replace(result,transitions=tuple(replace(point,polarity=(-1 if index%2 else 1))
                                           for index,point in enumerate(result.transitions)))


def baseline(source):
    raw = {str(point.transition_id):point for point in source.transitions}
    regions = track_side_transition_regions((source,),reference_trace_px=55.0,boundary_axis_scale_px_per_mm=SCALE)
    profile = sequence_profile_from_regions(regions,coordinate_count=201,transition_by_id=raw)
    profile = merge_sequence_edge_families(profile,raw,reference_trace_px=55.0,boundary_axis_scale_px_per_mm=SCALE)
    edges = build_sequence_edge_observations(profile,raw,reference_trace_px=55.0,
        boundary_axis_scale_px_per_mm=SCALE,measurement_basis=BoundaryEdgeMeasurementBasis.DIRECT_TRACE,
        queried_trace_coordinates_px=source.query.trace_positions_px)
    return regions,profile,edges


def prepare(source, old, **limits):
    return prepare_sequence_polarity_views((source,),*old,reference_trace_px=55.0,
        boundary_axis_scale_px_per_mm=SCALE,maximum_value_visits=limits.get('visits',10**10),
        maximum_temporary_bytes=limits.get('bytes',10**8),persistent_input_bytes=0)


class SequencePolarityViewsContract(unittest.TestCase):
    def setUp(self):
        self.scope = source_identity_scope()
        self.scope.__enter__()

    def tearDown(self):
        self.scope.__exit__(None,None,None)

    def test_subset_of_a_complete_original_native_is_not_new_evidence(self):
        source = measurement()
        old = baseline(source)
        self.assertEqual(len(old[2]),1)
        self.assertIsNotNone(old[2][0].physical_line_region)
        result = prepare(source,old)
        self.assertTrue(result.proof.qualification_complete)
        self.assertEqual(result.sequence_edges,old[2])
        self.assertEqual(result.side_regions,old[0])
        self.assertEqual(result.proof.additional_region_ids,())
        assessments = [item for query in result.proof.query_proofs for view in query.views for item in view.assessments]
        self.assertTrue(assessments)
        self.assertTrue(all(item.failure_kind == SequencePolarityRegionFailure.ALREADY_REPRESENTED for item in assessments))
        self.assertTrue(all(old[2][0].observation_id in item.represented_by_observation_ids for item in assessments))
        self.assertEqual(result.proof.work.family_fit_attempt_count,0)

    def test_new_complete_groups_preserve_the_mixed_native_and_correlate_shared_raw(self):
        source = measurement(alternating=True)
        old = baseline(source)
        self.assertEqual(len(old[2]),1)
        self.assertIsNone(old[2][0].physical_line_region)
        result = prepare(source,old)
        self.assertTrue(result.proof.qualification_complete)
        self.assertEqual(len(result.proof.edge_assessments),2)
        self.assertEqual(len(result.sequence_edges),3)
        previous = next(edge for edge in result.sequence_edges if edge.observation_id == old[2][0].observation_id)
        self.assertEqual(replace(previous,raw_evidence_group_id=None),old[2][0])
        self.assertTrue(all(set(item.observation.transition_ids) == set(next(region for region in result.side_regions
            if region.region_id==item.region_id).transition_ids) for item in result.proof.edge_assessments))
        self.assertEqual(len(result.proof.raw_identity_groups),1)
        self.assertEqual({edge.raw_evidence_group_id for edge in result.sequence_edges},
                         {result.proof.raw_identity_groups[0].group_id})
        self.assertEqual(result.proof.work.family_fit_attempt_count,2)
        result.proof.validate_native_observations(result.sequence_edges)
        with self.assertRaisesRegex(ValueError,'omitted or added'):
            result.proof.validate_native_observations(result.sequence_edges[1:])
        changed = replace(result.sequence_edges[0],fit_residual_px=result.sequence_edges[0].fit_residual_px+1)
        with self.assertRaisesRegex(ValueError,'original native geometry'):
            result.proof.validate_native_observations((changed,*result.sequence_edges[1:]))

    def test_one_weak_original_point_cannot_be_removed_to_qualify_its_group(self):
        source = measurement(alternating=True)
        source = replace(source,transitions=tuple(replace(point,gradient_z=2.99) if index==3 else point
                                                  for index,point in enumerate(source.transitions)))
        result = prepare(source,baseline(source))
        failed = [item for query in result.proof.query_proofs for view in query.views for item in view.assessments
                  if item.failure_kind==SequencePolarityRegionFailure.RAW_STRENGTH_UNAVAILABLE]
        self.assertEqual(len(failed),1)
        self.assertIn(source.transitions[3].transition_id,failed[0].region.transition_ids)
        self.assertEqual(len(result.proof.edge_assessments),1)

    def test_profile_traces_are_actual_run_support_while_proof_keeps_missing_lattice_rows(self):
        source = measurement(alternating=True)
        source = replace(source,transitions=tuple(point for index,point in enumerate(source.transitions) if index != 5))
        result = prepare(source,baseline(source))
        self.assertTrue(result.proof.additional_region_ids)
        self.assertEqual(result.sequence_profile.trace_coordinates_px,
            tuple(sorted({trace for run in result.sequence_profile.runs for trace in run.trace_coordinates_px})))
        self.assertNotIn(50,result.sequence_profile.trace_coordinates_px)
        self.assertIn(50,result.proof.source.measurements[0].query.trace_positions_px)

    def test_zero_work_or_storage_never_returns_an_added_prefix(self):
        source = measurement(alternating=True)
        old = baseline(source)
        for limits in ({'visits':0},{'bytes':0}):
            with self.subTest(limits=limits):
                result = prepare(source,old,**limits)
                self.assertEqual(result.proof.work.state,SequencePolarityState.BOUND_EXCEEDED)
                self.assertFalse(result.proof.qualification_complete)
                self.assertEqual(result.proof.registered_query_ids,(source.query.query_id,))
                self.assertEqual(result.sequence_edges,old[2])
                self.assertEqual(result.proof.additional_region_ids,())
                self.assertEqual(result.proof.raw_identity_groups,())

    def test_late_numeric_budget_failure_keeps_completed_metadata_fees_and_no_outputs(self):
        source = measurement(alternating=True)
        old = baseline(source)
        complete = prepare(source,old)
        work = complete.proof.work
        limit = work.planning_value_visit_bound + work.metadata_work_preflight_bound
        result = prepare(source,old,visits=limit)
        failed = result.proof.work
        self.assertEqual(failed.state,SequencePolarityState.BOUND_EXCEEDED)
        self.assertTrue(failed.metadata_preflight_completed)
        self.assertEqual(failed.completed_view_count,2)
        self.assertGreater(failed.metadata_value_visit_bound,0)
        self.assertTrue(failed.numerical_stage_requested)
        self.assertFalse(failed.numerical_preflight_completed)
        self.assertEqual(failed.numerical_value_visit_bound,0)
        self.assertEqual(result.sequence_edges,old[2])


if __name__ == '__main__':
    unittest.main()
