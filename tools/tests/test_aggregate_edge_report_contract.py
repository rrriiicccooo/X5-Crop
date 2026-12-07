"""Aggregate work cannot disappear between source replay and automatic output."""
from copy import deepcopy
from dataclasses import replace
import unittest
from unittest.mock import patch

from tools.regression.material_registration_validation import replay_registered_aggregate_edges
from tools.regression.report_validation import (
    _read_aggregate_edge_work, _read_common_proof, _validate_aggregate_gate_binding,
)
from tools.tests import output_fixture_support
from tools.tests.test_aggregate_edge_work_contract import complete_work
from tools.tests.test_native_material_registration_contract import _fixture
from x5crop.detection.gate_checks import GateGap
from x5crop.detection.photo_geometry.aggregate_edge_work import AggregateEdgeWorkFailure
from x5crop.detection.photo_geometry.observation_types import BoundaryEdgeMeasurementBasis
from x5crop.detection.photo_geometry.template_gate import build_template_gate
from x5crop.detection.photo_geometry.template_output import template_direct_use_budget_assessment
from x5crop.domain import EvidenceState
from x5crop.report.read_models import typed_read_model


def failed_stages():
    failed = replace(complete_work(), numerical_value_visit_bound=0, numerical_complete=False,
        physical_pair_count=0, polygon_clip_count=0, polygon_vertex_evaluation_count=0,
        failure_kind=AggregateEdgeWorkFailure.NUMERICAL_WORK)
    broad = replace(complete_work(), aggregate_basis=BoundaryEdgeMeasurementBasis.BROAD_MATERIAL_TRACE,
                    bind_direct_edge=False)
    return failed, broad


class AggregateEdgeReportContractTest(unittest.TestCase):
    def test_both_original_stages_are_required_in_the_strict_reader(self):
        raw = typed_read_model(failed_stages())
        self.assertEqual(_read_aggregate_edge_work(raw), failed_stages())
        for changed in ([], raw[:1], list(reversed(raw))):
            with self.subTest(changed=changed), self.assertRaises(ValueError):
                _read_aggregate_edge_work(changed)

    def test_source_replay_rejects_inflated_allowance_and_omitted_raw_resolution(self):
        edges, _band, _outer, lane = _fixture()
        self.assertEqual(replay_registered_aggregate_edges(lane, read_proof=_read_common_proof), edges)
        changed = deepcopy(lane)
        changed['measurement_work']['aggregate_edge_work'][0]['maximum_value_visits'] += 1
        with self.assertRaisesRegex(ValueError, 'original work'):
            replay_registered_aggregate_edges(changed, read_proof=_read_common_proof)
        changed = deepcopy(lane)
        changed['observations']['cross_height_edges'] = [typed_read_model(replace(edges[0],
            measurement_basis=BoundaryEdgeMeasurementBasis.CROSS_HEIGHT_AGGREGATE))]
        with self.assertRaisesRegex(ValueError, 'original work'):
            replay_registered_aggregate_edges(changed, read_proof=_read_common_proof)

    def test_failed_or_omitted_stage_cannot_supply_supported_gate_facts(self):
        placement = output_fixture_support._placement()
        output = output_fixture_support.native_output(placement)
        budget = template_direct_use_budget_assessment(placement, output)
        for works, state, gap in (
                (failed_stages(), EvidenceState.CONTRADICTED, GateGap.PRODUCER_BOUND_EXCEEDED),
                ((), EvidenceState.UNAVAILABLE, GateGap.DIRECT_ROLE_BINDING_AUTHORITY_UNAVAILABLE)):
            for code in ('observation_completeness', 'producer_coverage'):
                def with_work(resolved, lanes, selection):
                    lanes[0].prepared.measurement_work.aggregate_edge_work = works
                    return build_template_gate(resolved, lanes, selection)
                with self.subTest(works=works, code=code), patch.object(
                        output_fixture_support, 'build_template_gate', side_effect=with_work):
                    fact = output_fixture_support._selected_output_gate_fact(output, budget, code=code)
                self.assertEqual((fact.state, fact.gap), (state, gap))

    def test_self_consistent_report_status_cannot_override_failed_physical_work(self):
        checks = [dict(code=code, evaluated=True, state='contradicted', gap='producer_bound_exceeded')
                  for code in ('observation_completeness', 'producer_coverage')]
        gate = dict(passed=False, checks=checks)
        record = dict(photo_geometry=dict(lanes=[dict(aggregate_edge_work=typed_read_model(failed_stages()),
                                                     selected_placement_id=None)]),
                      candidate_gate=gate, decision=dict(gate=deepcopy(gate), status='needs_review'))
        _validate_aggregate_gate_binding(record)
        for target, field, value in (
                ('candidate_gate', 'passed', True), ('decision', 'status', 'approved_auto'),
                ('lane', 'selected_placement_id', 'forged-output'), ('check', 'state', 'supported')):
            changed = deepcopy(record)
            parent = (changed['photo_geometry']['lanes'][0] if target == 'lane' else
                      changed['candidate_gate']['checks'][1] if target == 'check' else changed[target])
            parent[field] = value
            with self.subTest(target=target), self.assertRaises(ValueError):
                _validate_aggregate_gate_binding(changed)


if __name__ == '__main__':
    unittest.main()
