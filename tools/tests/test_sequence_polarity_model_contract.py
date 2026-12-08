from dataclasses import replace
import unittest

from x5crop.domain import ObservationId, PositiveInterval
from tools.tests.photo_geometry_support import make_side_measurement_set
from x5crop.detection.photo_geometry.observation_types import BasicAxisProfile
from x5crop.detection.photo_geometry.coherent_sequence_roles import coherent_role_projection_bounds
from x5crop.detection.photo_geometry.sequence_polarity_model import (
    SequencePolarityProof, SequencePolarityQueryProof, SequencePolarityState,
    SequencePolarityView, SequencePolarityWork, SequenceRawIdentityGroup, SequencePolaritySource,
)


def complete_work():
    role_units = 2 * (64 + 16) + 2 * coherent_role_projection_bounds((), 3, 3)[0]
    return SequencePolarityWork(SequencePolarityState.COMPLETE,
        registered_query_count=1, registered_view_count=2, completed_view_count=2,
        input_transition_count=3, planning_value_visit_bound=128,
        metadata_value_visit_bound=64, metadata_work_preflight_bound=256,
        metadata_preflight_completed=True, retained_bytes=512, peak_temporary_bytes=1024,
        coherent_role_value_visit_bound=role_units)


def source_proof():
    return SequencePolarityQueryProof('registered-query', (0, 10, 20),
        tuple(map(ObservationId, ('negative', 'positive', 'zero'))),
        (ObservationId('zero'),),
        (SequencePolarityView(-1, (ObservationId('negative'),), (), True),
         SequencePolarityView(1, (ObservationId('positive'),), (), True)))


def source_input():
    measured = make_side_measurement_set(((100.0,), (100.0,), (100.0,)))
    query = replace(measured.query, query_id='registered-query')
    measured = replace(measured, query=query,
        coverage=replace(measured.coverage, query_id=query.query_id),
        transitions=tuple(replace(point, query_id=query.query_id, transition_id=ObservationId(identity), polarity=polarity)
            for point, identity, polarity in zip(measured.transitions,
                ('negative', 'positive', 'zero'), (-1, 1, 0), strict=True)))
    return SequencePolaritySource((measured,), (), BasicAxisProfile('sequence',201,(0,10,20),()),
        10.0, PositiveInterval.exact(10.0),10**9,10**9)


class SequencePolarityModelContract(unittest.TestCase):
    def test_empty_input_is_completion_without_output_authority(self):
        work = SequencePolarityWork(SequencePolarityState.COMPLETE)
        proof = SequencePolarityProof((), (), (), (), work)
        self.assertEqual(proof.additional_region_ids, ())
        self.assertEqual(work.value_visit_bound, 0)

    def test_completed_search_can_admit_no_new_edge(self):
        work = complete_work()
        proof = SequencePolarityProof(('registered-query',), (source_proof(),), (), (), work,
            source=source_input(), coherent_role_projection=())
        self.assertFalse(work.bound_exceeded)
        self.assertEqual(proof.additional_region_ids, ())
        self.assertEqual(work.value_visit_bound, 192 + work.coherent_role_value_visit_bound)

    def test_completed_prefix_is_not_a_complete_source(self):
        with self.assertRaises(ValueError):
            replace(complete_work(), completed_view_count=1)

    def test_missing_partition_or_zero_peak_cannot_disappear(self):
        query = source_proof()
        with self.assertRaises(ValueError):
            replace(query, zero_polarity_transition_ids=())
        with self.assertRaises(ValueError):
            replace(query, views=(query.views[0],))
        with self.assertRaises(ValueError):
            replace(query, views=(replace(query.views[0], input_transition_ids=(ObservationId('positive'),)), query.views[1]))

    def test_boolean_counters_and_partition_flags_are_rejected(self):
        for name in ('completed_view_count', 'input_transition_count', 'retained_bytes'):
            with self.subTest(name=name), self.assertRaises(ValueError):
                replace(complete_work(), **{name:True})
        with self.assertRaises(ValueError):
            replace(source_proof().views[1], polarity=True)
        with self.assertRaises(ValueError):
            replace(source_proof().views[1], completed=1)

    def test_unreserved_or_unpaid_work_cannot_complete(self):
        for changes in ({'metadata_preflight_completed':False}, {'metadata_work_preflight_bound':63},
                        {'metadata_value_visit_bound':0}, {'planning_value_visit_bound':0}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                replace(complete_work(), **changes)

    def test_metadata_success_does_not_complete_requested_numeric_stage(self):
        with self.assertRaises(ValueError):
            replace(complete_work(), numerical_stage_requested=True)
        with self.assertRaises(ValueError):
            replace(complete_work(), numerical_value_visit_bound=1)

    def test_bound_failure_has_reason_and_no_published_region_prefix(self):
        work = SequencePolarityWork(SequencePolarityState.BOUND_EXCEEDED,
            registered_query_count=1, registered_view_count=2, input_transition_count=3,
            failure_reason='complete metadata preflight exceeds remaining source work')
        proof = SequencePolarityProof(('registered-query',), (), (), (), work, source=source_input())
        self.assertTrue(proof.work.bound_exceeded)
        with self.assertRaises(ValueError):
            replace(proof, additional_region_ids=('successful-prefix',))
        with self.assertRaises(ValueError):
            replace(work, failure_reason=None)

    def test_query_source_and_raw_count_cannot_be_borrowed(self):
        proof = SequencePolarityProof(('registered-query',), (source_proof(),), (), (), complete_work(),
            source=source_input(), coherent_role_projection=())
        with self.assertRaises(ValueError):
            replace(proof, registered_query_ids=('another-query',))
        with self.assertRaises(ValueError):
            replace(proof, work=replace(complete_work(), input_transition_count=4))

    def test_complete_source_requires_complete_coherent_projection_and_paid_replay(self):
        proof = SequencePolarityProof(('registered-query',), (source_proof(),), (), (), complete_work(),
            source=source_input(), coherent_role_projection=())
        with self.assertRaisesRegex(ValueError, 'projection changed'):
            replace(proof, coherent_role_projection=None)
        with self.assertRaisesRegex(ValueError, 'verification work'):
            replace(proof, work=replace(proof.work, coherent_role_value_visit_bound=0))

    def test_raw_correlation_cannot_count_one_observation_in_two_groups(self):
        group = SequenceRawIdentityGroup(ObservationId('group-a'),
            (ObservationId('edge-a'), ObservationId('edge-b')), (ObservationId('same-raw'),))
        other = SequenceRawIdentityGroup(ObservationId('group-b'),
            (ObservationId('edge-b'), ObservationId('edge-c')), (ObservationId('same-raw'),))
        with self.assertRaises(ValueError):
            SequencePolarityProof(('registered-query',), (source_proof(),), (), (group,other), complete_work(), source=source_input())


if __name__ == '__main__':
    unittest.main()
