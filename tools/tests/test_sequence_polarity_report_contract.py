from copy import deepcopy
from dataclasses import replace
import unittest
from unittest.mock import patch

from tools.regression.material_registration_validation import validate_native_broad_registration
from tools.regression.report_validation import _read_common_proof
from tools.regression.sequence_polarity_validation import replay_sequence_polarity, validate_sequence_polarity
from tools.tests.test_sequence_polarity_views_contract import measurement, baseline, prepare
from x5crop.detection.photo_geometry.sequence_polarity_model import SequencePolarityProof, SequencePolarityWork, SequencePolarityState
from x5crop.detection.photo_geometry.template_gate import build_template_gate
from x5crop.detection.photo_geometry.template_output import template_direct_use_budget_assessment
from x5crop.detection.gate_checks import GateGap
from x5crop.domain import EvidenceState, WorkspaceExtent
from x5crop.detection.photo_geometry.registered_measurement import native_broad_baseline_pixel_queries
from x5crop.detection.photo_geometry.model import QueryPurpose
from tools.tests import output_fixture_support
from x5crop.report.read_models import typed_read_model
from x5crop.run_local_identity import source_identity_scope


class SequencePolarityReportContract(unittest.TestCase):
    def setUp(self):
        with source_identity_scope():
            source = measurement(alternating=True)
            self.result = prepare(source,baseline(source),visits=10**8,bytes=10**7)
        self.raw = typed_read_model(self.result.proof)

    def test_strict_round_trip_and_complete_replay_restore_physical_keys(self):
        proof = _read_common_proof(self.raw,SequencePolarityProof)
        self.assertEqual(proof,self.result.proof)
        self.assertEqual(replay_sequence_polarity(proof),self.result)
        with self.assertRaises(ValueError):
            _read_common_proof({**self.raw,'qualification_complete':True},SequencePolarityProof)

    def test_raw_measurement_and_representation_witness_cannot_be_self_declared(self):
        proof = self.result.proof
        source = proof.source
        measured = source.measurements[0]
        raw = measured.transitions[1]
        changed = replace(measured,transitions=(measured.transitions[0],replace(raw,gradient_z=2.99),
                                               *measured.transitions[2:]))
        forged = replace(proof,source=replace(source,measurements=(changed,)))
        with self.assertRaisesRegex(ValueError,'complete raw'):
            replay_sequence_polarity(forged)

    def test_completed_source_cost_cannot_be_reduced(self):
        proof = self.result.proof
        work = replace(proof.work,metadata_value_visit_bound=proof.work.metadata_value_visit_bound-1)
        with self.assertRaisesRegex(ValueError,'complete raw'):
            replay_sequence_polarity(replace(proof,work=work))

    def test_ordinary_and_consumer_raw_correlation_are_bound_to_one_proof(self):
        lane = {'lane_id':'lane:0','sequence_polarity_views':self.raw,
                'sequence_polarity_work':typed_read_model(self.result.proof.work),
                'native_broad_registration':None,'aggregate_edge_work':[],
                'native_separator_core_work':None,'separator_bands':[],'retained_adjacency_assessments':[],
                'observations':typed_read_model(self.result.sequence_edges)}
        record = {'measurement':{'source_id':'source:test','source_extent':{'width':2000,'height':2000}},
                  'photo_geometry':{'lanes':[lane]},'development':None}
        validate_sequence_polarity(record,read_proof=_read_common_proof)
        other_lane = deepcopy(record)
        other_lane['photo_geometry']['lanes'][0]['lane_id'] = 'lane:other'
        with self.assertRaisesRegex(ValueError,'another source lane'):
            validate_sequence_polarity(other_lane,read_proof=_read_common_proof)
        changed = deepcopy(record)
        changed['photo_geometry']['lanes'][0]['observations'][0]['raw_evidence_group_id'] = None
        with self.assertRaisesRegex(ValueError,'correlation changed'):
            validate_sequence_polarity(changed,read_proof=_read_common_proof)

    def test_native_broad_reads_require_the_original_registration_even_without_successes(self):
        source = self.result.proof.source
        original = source.measurements[0]
        query = replace(original.query, query_id='sequence-baseline', purpose=QueryPurpose.SEQUENCE_BASELINE)
        extent = WorkspaceExtent(2000, 2000)
        reads = native_broad_baseline_pixel_queries(query, extent.width)
        baseline = replace(original, query=query, transitions=(), coverage=replace(original.coverage, query_id=query.query_id,
            pixel_query_count=original.coverage.pixel_query_count + reads, native_broad_pixel_query_count=reads))
        proof = replace(self.result.proof, source=replace(source, normalization_baseline=baseline))
        lane = {'native_broad_registration':None, 'aggregate_edge_work':[]}
        with self.assertRaisesRegex(ValueError, 'lost its complete native broad registration'):
            validate_native_broad_registration(lane, proof, source_extent=extent, read_proof=_read_common_proof)

    def test_incomplete_native_evidence_blocks_gate_with_its_actual_failure_kind(self):
        placement = output_fixture_support._placement()
        output = output_fixture_support.native_output(placement)
        budget = template_direct_use_budget_assessment(placement,output)
        for state,expected_state,gap in (
            (SequencePolarityState.SOURCE_UNAVAILABLE,EvidenceState.UNAVAILABLE,
             GateGap.DIRECT_ROLE_BINDING_AUTHORITY_UNAVAILABLE),
            (SequencePolarityState.BOUND_EXCEEDED,EvidenceState.CONTRADICTED,
             GateGap.PRODUCER_BOUND_EXCEEDED),
        ):
            with self.subTest(state=state):
                proof = SequencePolarityProof((),(),(),(),SequencePolarityWork(state,failure_reason='incomplete evidence'))
                def with_proof(resolved,lanes,selection):
                    lanes[0].prepared.sequence_polarity_views = proof
                    return build_template_gate(resolved,lanes,selection)
                with patch.object(output_fixture_support,'build_template_gate',side_effect=with_proof):
                    fact = output_fixture_support._selected_output_gate_fact(output,budget,code='observation_completeness')
                self.assertEqual(fact.state,expected_state)
                self.assertEqual(fact.gap,gap)


if __name__ == '__main__':
    unittest.main()
