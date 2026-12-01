"""Connected width proof work is admitted before replay and retained on failure."""
from dataclasses import replace
import unittest
from unittest.mock import patch

from tools.tests import test_connected_native_frame_width_contract as native_contracts
from tools.regression.report_validation import _read_common_proof, _validate_source_width_chain_work
from tools.regression.report_sequence_validation import _validate_source_frame_width_authority
from x5crop.domain import EvidenceState
from x5crop.detection.photo_geometry.template_frame_width import (
    ConnectedFrameWidthEvidence, SourceFrameWidthAuthorityFailureKind,
    calibrate_source_frame_width, connected_frame_width_evidence_bounds,
)
from x5crop.detection.photo_geometry.template_runtime_model import TemplateMeasurementWorkReceipt
from x5crop.detection.photo_geometry.template_model import SeparatorRelation, SeparatorRelationKind
from x5crop.domain import FiniteInterval
from x5crop.report.read_models import typed_read_model


class ConnectedFrameWidthBudgetContractTest(unittest.TestCase):
    @staticmethod
    def fixture_and_bounds():
        fixture = native_contracts.ConnectedNativeFrameWidthContractTest._chain_fixture()
        work, retained = connected_frame_width_evidence_bounds(
            fixture['source'].width_state, fixture['phase'].direct_role_binding_authority.facts,
            fixture['edges'], fixture['bands'], fixture['phase'].best.adjacency_relations, 2)
        return fixture, work, retained

    def test_insufficient_budget_does_not_construct_or_replay_the_body(self):
        fixture, work, retained = self.fixture_and_bounds()
        for memory, units in ((retained-1, work), (retained, work-1)):
            with self.subTest(memory=memory, units=units), patch.object(
                    ConnectedFrameWidthEvidence, '__post_init__',
                    side_effect=AssertionError('unadmitted body was started')) as replay:
                source, authority = calibrate_source_frame_width(fixture['source'], fixture['phase'],
                    fixture['edges'], fixture['bands'], maximum_temporary_bytes=memory,
                    maximum_work_units=units)
                replay.assert_not_called()
                self.assertIs(source, fixture['source'])
                self.assertEqual(authority.state, EvidenceState.UNAVAILABLE)
                self.assertEqual(authority.failure_kind,
                    SourceFrameWidthAuthorityFailureKind.CONNECTED_NATIVE_CHAIN_WORK_BOUND_EXCEEDED)
                self.assertIsNone(authority.connected_native_evidence)

    def test_complete_exact_budget_is_sufficient(self):
        fixture, work, retained = self.fixture_and_bounds()
        _, authority = calibrate_source_frame_width(fixture['source'], fixture['phase'],
            fixture['edges'], fixture['bands'], maximum_temporary_bytes=retained, maximum_work_units=work)
        self.assertEqual(authority.state, EvidenceState.SUPPORTED)
        self.assertEqual(authority.connected_native_evidence.value_visit_bound, work)
        self.assertEqual(authority.connected_native_evidence.retained_byte_bound, retained)

    def test_lane_reuses_released_measurement_memory_and_keeps_following_reserve(self):
        import numpy as np
        from tools.tests.photo_geometry_support import make_native_test_field
        from tools.tests.template_runtime_test_support import runtime_lane
        from x5crop.configuration.registry import get_detection_configuration
        from x5crop.detection.photo_geometry import lane_preparation
        from x5crop.detection.photo_geometry.sequence_connection_model import (
            SequenceConnectionBudget, SequenceConnectionWork,
        )
        from x5crop.detection.photo_geometry.sequence_connections import SequenceConnectionEvidence

        class WidthBudgetCaptured(Exception):
            pass

        fixture, _, _ = self.fixture_and_bounds()
        for following_reserve, expected in ((0, EvidenceState.SUPPORTED),
                                            (10**12, EvidenceState.UNAVAILABLE)):
            with self.subTest(following_reserve=following_reserve):
                attempts = []

                def released_stage(_field, parents, _measurements, *, maximum_value_visits,
                                   maximum_temporary_bytes, persistent_input_bytes):
                    budget = SequenceConnectionBudget(maximum_value_visits,
                        maximum_temporary_bytes, persistent_input_bytes)
                    work = SequenceConnectionWork(retained_bytes=100,
                        peak_temporary_bytes=maximum_temporary_bytes-persistent_input_bytes-1,
                        persistent_input_bytes=persistent_input_bytes)
                    return SequenceConnectionEvidence(parents, (), (), None, (), work, False, budget)

                def capture_width_budget(*_args, **kwargs):
                    attempts.append(calibrate_source_frame_width(fixture['source'], fixture['phase'],
                        fixture['edges'], fixture['bands'], **kwargs)[1])
                    raise WidthBudgetCaptured

                with (
                    patch.object(lane_preparation, 'prepare_sequence_connections', side_effect=released_stage),
                    patch.object(lane_preparation, 'cross_membership_storage_bound', return_value=following_reserve),
                    patch.object(lane_preparation, 'calibrate_source_frame_width', side_effect=capture_width_budget),
                    self.assertRaises(WidthBudgetCaptured),
                ):
                    lane_preparation.prepare_template_lane(
                        make_native_test_field(np.zeros((322, 2320), dtype=np.uint8), 'horizontal'),
                        runtime_lane(), layout='horizontal', output_slot_count=3,
                        measurement_slot_count=6, configuration=get_detection_configuration('135'))
                self.assertEqual(len(attempts), 1)
                self.assertEqual(attempts[0].state, expected)
                if expected == EvidenceState.UNAVAILABLE:
                    self.assertEqual(attempts[0].failure_kind,
                        SourceFrameWidthAuthorityFailureKind.CONNECTED_NATIVE_CHAIN_WORK_BOUND_EXCEEDED)

    def test_unmeasured_nominal_adjacencies_are_not_added_to_the_original_chain(self):
        fixture, _, _ = self.fixture_and_bounds()
        _, authority = calibrate_source_frame_width(fixture['source'], fixture['phase'],
            fixture['edges'], fixture['bands'])
        original = authority.connected_native_evidence
        partial_source = replace(original, count=3)
        self.assertEqual(partial_source.adjacency_relations, original.adjacency_relations)
        self.assertEqual(partial_source.measurement.adjacency_ordinals, (1,))
        self.assertEqual(tuple(ordinal for ordinal, _ in partial_source.measurement.pairs), (1,2))

    def test_a_different_placement_cannot_drop_the_shared_measured_parent(self):
        fixture, _, _ = self.fixture_and_bounds()
        _, authority = calibrate_source_frame_width(fixture['source'], fixture['phase'],
            fixture['edges'], fixture['bands'])
        self.assertTrue(authority.matches_placement(fixture['phase'].best))
        nominal = SeparatorRelation(1, SeparatorRelationKind.NOMINAL, FiniteInterval.exact(0.0), 0.0)
        changed = replace(fixture['phase'].best, adjacency_relations=(nominal,))
        self.assertFalse(authority.matches_placement(changed))

    def test_failed_raw_parent_attempt_keeps_original_inputs_and_all_work(self):
        fixture, _, _ = self.fixture_and_bounds()
        edges = list(fixture['edges'])
        edges[2] = replace(edges[2], transition_ids=edges[0].transition_ids)
        source, authority = calibrate_source_frame_width(fixture['source'], fixture['phase'],
            tuple(edges), fixture['bands'])
        self.assertIs(source, fixture['source'])
        self.assertEqual(authority.state, EvidenceState.UNAVAILABLE)
        self.assertEqual(authority.failure_kind,
            SourceFrameWidthAuthorityFailureKind.CONNECTED_NATIVE_CHAIN_UNAVAILABLE)
        body = authority.connected_native_evidence
        self.assertIsNotNone(body)
        self.assertEqual(body.native_edges, tuple(edges))
        self.assertEqual(body.measurement.adjacency_ordinals, ())
        self.assertIsNone(body.measurement.width_state)
        raw = typed_read_model(authority)
        _validate_source_frame_width_authority(raw, read_proof=_read_common_proof)
        receipt = {'source_width_chain_retained_bytes':body.retained_byte_bound,
                   'source_width_chain_value_visit_bound':body.value_visit_bound}
        _validate_source_width_chain_work(raw, receipt)
        with self.assertRaises(ValueError):
            _validate_source_width_chain_work(raw, {key:0 for key in receipt})

    def test_measurement_work_charges_retention_once_and_preserves_value_visits(self):
        _, work, retained = self.fixture_and_bounds()
        receipt = TemplateMeasurementWorkReceipt(0, 0, 0, retained, (),
            source_width_chain_retained_bytes=retained, source_width_chain_value_visit_bound=work)
        self.assertEqual(receipt.late_stage_peak_temporary_bytes, retained)
        self.assertEqual(receipt.peak_source_value_visit_bound, work)
        with self.assertRaises(ValueError):
            replace(receipt, source_width_chain_retained_bytes=retained+1)
        with self.assertRaises(ValueError):
            replace(receipt, peak_temporary_bytes=0, source_width_chain_retained_bytes=False)


if __name__ == '__main__':
    unittest.main()
