"""Released streaming scratch is history, while native evidence stays live."""

from dataclasses import replace
import unittest

from tools.regression.photo_frame_report_validation import validate_photo_frame_report
from tools.regression.global_common_size_validation import validate_global_common_size_context
from tools.regression.report_validation import _read_common_proof
from tools.tests import test_photo_frame_registration_order_replay_contract as fixture
from tools.tests import test_global_common_size_validation_contract as global_fixture
from x5crop.report.read_models import typed_read_model
from x5crop.run_local_identity import source_identity_scope
from x5crop.detection.photo_geometry.sequence_connection_model import SequenceConnectionWork
from x5crop.detection.photo_geometry.template_photo_frame_collection import (
    PhotoFrameCrossFailureKind,
    register_photo_frame_cross_stage, validate_photo_frame_registration_parent,
)
from x5crop.detection.photo_geometry.template_runtime_model import (
    combined_measurement_peak, photo_frame_early_live_temporary_bytes,
    template_placement_peak_temporary_bytes, template_pre_frame_live_temporary_bytes,
)


def _streaming_case(*, retained=20_000):
    case = fixture._case()
    prepared = case.prepared
    original = prepared.measurement_work
    cap = prepared.measurement_plan.pixel_bounds.max_peak_temporary_bytes
    sequence = SequenceConnectionWork(retained_bytes=retained,
        persistent_input_bytes=150_000, peak_temporary_bytes=cap - 151_024)
    historical = combined_measurement_peak(original.coverage_receipts, None, sequence)
    prepared.measurement_work = replace(original, sequence_connection_work=sequence,
        peak_temporary_bytes=historical)
    old_budget = case.stage.budget
    live = photo_frame_early_live_temporary_bytes(prepared.measurement_work,
        prepared.phase_competition.receipt.peak_temporary_bytes, prepared.base_cross_registration)
    budget = replace(old_budget, prior_peak_temporary_bytes=live)
    return case, budget, historical


def _stage(case, budget):
    prepared = case.prepared
    # Rebuild the same source facts with the exact saved identities. A new
    # allocator's longer ordinal changes real returned string storage.
    with source_identity_scope(registered_keys=tuple(
            (scope.identity_prefix,scope.identity_key,scope.scope_id) for scope in case.stage.frame_scopes)):
        return register_photo_frame_cross_stage(phase=prepared.phase_competition,
            source_width_authority=prepared.source_frame_width_authority,
            sequence_edges=prepared.sequence_edges, measurement_sets=prepared.measurement_sets,
            source_extent=fixture.EXTENT, width_axis=prepared.width_axis, budget=budget)


class PhotoFrameLiveMemoryContractTest(unittest.TestCase):
    def test_released_streaming_peak_does_not_block_complete_registration(self):
        case, budget, historical = _streaming_case()
        self.assertLess(historical, budget.maximum_temporary_bytes)
        rejected = _stage(case, replace(budget, prior_peak_temporary_bytes=historical))
        self.assertEqual(rejected.failure_kind, PhotoFrameCrossFailureKind.MEMORY_BOUND_EXCEEDED)
        stage = _stage(case, budget)
        self.assertIsNone(stage.failure_kind)
        self.assertEqual(len(stage.registrations), budget.frame_count)
        self.assertLess(stage.work.started_peak_temporary_byte_bound, historical)
        case.prepared.photo_frame_registration_stage = stage
        self.assertGreaterEqual(template_placement_peak_temporary_bytes(case.prepared), historical)
        validate_photo_frame_registration_parent(case.prepared, stage)

    def test_retained_evidence_and_chain_still_reduce_the_live_allowance(self):
        case, budget, _historical = _streaming_case()
        prepared = case.prepared
        before = template_pre_frame_live_temporary_bytes(prepared)
        work = prepared.measurement_work
        prepared.measurement_work = replace(work,
            sequence_connection_work=replace(work.sequence_connection_work,
                retained_bytes=work.sequence_connection_work.retained_bytes+12_345),
            source_width_chain_retained_bytes=work.source_width_chain_retained_bytes+49_280)
        self.assertEqual(template_pre_frame_live_temporary_bytes(prepared)-before, 12_345+49_280)
        self.assertEqual(photo_frame_early_live_temporary_bytes(prepared.measurement_work,
            prepared.phase_competition.receipt.peak_temporary_bytes, prepared.base_cross_registration)
            - budget.prior_peak_temporary_bytes, 12_345+49_280)
        full = replace(budget, prior_peak_temporary_bytes=budget.maximum_temporary_bytes)
        refused = _stage(case, full)
        self.assertEqual(refused.failure_kind, PhotoFrameCrossFailureKind.MEMORY_BOUND_EXCEEDED)
        self.assertEqual(refused.work.tracked_frame_count, 0)
        self.assertEqual(refused.registrations, ())

    def test_frame_report_cannot_erase_a_larger_preceding_history(self):
        case, budget, historical = _streaming_case()
        stage = _stage(case, budget)
        self.assertIsNone(stage.failure_kind)
        case.prepared.photo_frame_registration_stage = stage
        lane, production, measurement = fixture._global_records(case)
        # A legal live stage does not replace the independently recorded past peak.
        lane['work']['peak_temporary_bytes'] = historical-1
        production['peak_temporary_bytes'] = historical-1
        with self.assertRaisesRegex(ValueError, 'preceding historical memory'):
            validate_photo_frame_report(lane, production, measurement,
                layout='horizontal', source_geometry=case.source, source_output_count=3,
                read_proof=_read_common_proof)

    def test_global_metrology_cannot_bypass_history_without_a_canonical_batch(self):
        case, _budget, historical = _streaming_case()
        case.prepared.photo_frame_registration_stage = None
        recovery, common = global_fixture._metrology()
        self.assertIsNone(recovery.collection.early_registration_stage)
        self.assertIsNone(common.photo_frame_cross)
        raw = typed_read_model(recovery)
        lane = {'global_common_size_recovery': raw, 'common_h_output': typed_read_model(common),
            'common_h_authority': None, 'work': {'peak_temporary_bytes': historical-1}}
        production = {'global_common_size_recovery': raw, 'peak_temporary_bytes': historical-1}
        with self.assertRaisesRegex(ValueError, 'preceding historical memory'):
            validate_global_common_size_context(lane, production, case.prepared,
                source_output_count=3, source_geometry=case.source, layout='horizontal',
                read_proof=_read_common_proof)


if __name__ == '__main__':
    unittest.main()
