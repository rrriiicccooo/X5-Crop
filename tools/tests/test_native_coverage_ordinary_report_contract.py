"""Ordinary coverage replay must use complete source-bound measurement parents.

The measured parent fixture is produced by the real registered measurement
owner. Source routing is tested separately from the private real-source
registration replay; the hand-grouped core fixture is never a replay positive.
"""

from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from tools.regression import native_coverage_retention_validation as owner
from tools.regression.report_validation import _read_common_proof, validate_current_report_record
from tools.tests.test_independent_cross_runner_review_contract import _registered_parent
from tools.tests.test_native_core_coverage_retention_contract import _case_with_consumed_core
from tools.tests import test_complete_phase_diagnostic_mode_contract as mode_fixture
from x5crop.domain import WorkspaceExtent
from x5crop.report.read_models import typed_read_model
from x5crop.detection.photo_geometry.native_photo_peak_association import native_photo_peak_origins_complete
from x5crop.detection.photo_geometry.template_cross_model import CrossBoundaryFamilyUse
from x5crop.detection.photo_geometry.template_photo_frame_registration import register_prepared_photo_frame_cross
from x5crop.report.summary import (
    _attach_native_coverage_replay_measurements, _photo_geometry_write_view,
    complete_native_coverage_measurements, existing_native_coverage_measurements, photo_geometry_summary,
)
from x5crop.runtime.outcome import CompletedInput
from x5crop.run_local_identity import source_identity_scope


def _parents():
    prepared = _registered_parent(material=True)
    raw = complete_native_coverage_measurements(typed_read_model(prepared.measurement_sets))
    parents = tuple(_read_common_proof(value, owner.PhotoBoundaryMeasurementSet) for value in raw)
    source = parents[0].peak_trace_sources[0]
    return prepared, parents, raw, source.source_id, source.source_extent


def _lane(raw):
    return {'lane_id': raw[0]['query']['lane_id'], 'native_continuity': None,
        'photo_frame_output_work': None, 'native_coverage_replay_measurements': list(raw)}


class NativeCoverageOrdinaryReportContractTest(unittest.TestCase):
    def test_existing_ordinary_owners_and_fallback_use_the_same_original_parents(self):
        _, parents, raw, source_id, extent = _parents()
        for key in ('native_continuity', 'support_connection_evidence', 'fallback'):
            with self.subTest(owner=key):
                lane = _lane(raw)
                if key == 'native_continuity':
                    lane['native_continuity'] = {'measurements': list(raw)}
                    lane['native_coverage_replay_measurements'] = None
                elif key == 'support_connection_evidence':
                    lane['photo_frame_output_work'] = {'support_connection_evidence': {'measurements': list(raw)}}
                    lane['native_coverage_replay_measurements'] = None
                self.assertEqual(owner._parents(lane, read_proof=_read_common_proof,
                    source_id=source_id, source_extent=extent), parents)
                self.assertEqual(existing_native_coverage_measurements(lane), None if key == 'fallback' else raw)

    def test_summary_borrows_only_three_real_prepared_parents_when_existing_owners_lack_them(self):
        prepared, _, raw, _, _ = _parents()
        detection = SimpleNamespace(candidate=SimpleNamespace(geometry=SimpleNamespace(
            lane_reconstructions=(SimpleNamespace(prepared=prepared),))))
        marker = {'use': 'canonical_coverage_retention'}
        row = _lane(raw)
        row['registered_family_marker'] = marker  # Routing marker, never a registration proof.
        row['native_coverage_replay_measurements'] = None
        snapshot = _attach_native_coverage_replay_measurements({'lanes': [row]}, detection, typed_read_model)
        self.assertEqual(tuple(snapshot['lanes'][0]['native_coverage_replay_measurements']), raw)
        row['native_continuity'] = {'measurements': list(raw)}
        reused = _attach_native_coverage_replay_measurements({'lanes': [row]}, detection, typed_read_model)
        self.assertIsNone(reused['lanes'][0]['native_coverage_replay_measurements'])
        row.pop('registered_family_marker')
        row['native_continuity'] = None
        unused = _attach_native_coverage_replay_measurements({'lanes': [row]}, detection, typed_read_model)
        self.assertIsNone(unused['lanes'][0]['native_coverage_replay_measurements'])

    def test_write_view_keeps_replay_parents_on_only_the_lanes_with_typed_retention(self):
        prepared, _, raw, _, _ = _parents()
        lane = SimpleNamespace(prepared=prepared)
        detection = SimpleNamespace(candidate=SimpleNamespace(geometry=SimpleNamespace(
            lane_reconstructions=(lane, lane))))
        for retains in (False, True):
            with self.subTest(retains=retains):
                first, second = _lane(raw), _lane(raw)
                if retains:
                    first['family'] = {'use': CrossBoundaryFamilyUse.CANONICAL_COVERAGE_RETENTION}
                with patch('x5crop.report.summary._photo_geometry_facts',
                           return_value={'lanes': [first, second]}):
                    detection.output_footprints = ()
                    result, final = _photo_geometry_write_view(detection)
                    self.assertEqual(final, [])
                    self.assertEqual(result, photo_geometry_summary(detection))
                actual = result['lanes'][0]['native_coverage_replay_measurements']
                self.assertEqual(actual, list(raw) if retains else None)
                self.assertIsNone(result['lanes'][1]['native_coverage_replay_measurements'])

    def test_fallback_cannot_omit_baseline_duplicate_a_purpose_or_hide_extra_items(self):
        _, _, raw, source_id, extent = _parents()
        for altered in (raw[1:], (*raw, raw[0]), (*raw[:2], object()),
                        (raw[0], raw[1], raw[1])):
            with self.subTest(count=len(altered)), self.assertRaises(ValueError):
                owner._parents(_lane(altered), read_proof=_read_common_proof,
                    source_id=source_id, source_extent=extent)
        conflicting = _lane(raw)
        conflicting['native_continuity'] = {'measurements': list(raw)}
        with self.assertRaisesRegex(ValueError, 'duplicated'):
            owner._parents(conflicting, read_proof=_read_common_proof, source_id=source_id, source_extent=extent)

    def test_parent_source_extent_query_and_owner_disagreement_are_rejected(self):
        _, _, raw, source_id, extent = _parents()
        for source, box in ((source_id+'-foreign', extent), (source_id, WorkspaceExtent(extent.width+1, extent.height))):
            with self.subTest(source=source), self.assertRaises(ValueError):
                owner._parents(_lane(raw), read_proof=_read_common_proof, source_id=source, source_extent=box)
        altered = deepcopy(raw)
        altered[1]['query']['lane_id'] = 'foreign-lane'
        with self.assertRaises(ValueError):
            owner._parents(_lane(altered), read_proof=_read_common_proof, source_id=source_id, source_extent=extent)
        lane = _lane(raw)
        lane['native_continuity'] = {'measurements': list(raw)}
        lane['photo_frame_output_work'] = {'support_connection_evidence': {'measurements': list(altered)}}
        lane['native_coverage_replay_measurements'] = None
        with self.assertRaisesRegex(ValueError, 'disagree'):
            owner._parents(lane, read_proof=_read_common_proof, source_id=source_id, source_extent=extent)

    def test_replay_does_not_accept_a_hand_grouped_profile_or_borrow_other_original_queries(self):
        _, parents, _, _, _ = _parents()
        with source_identity_scope():
            _, registration, _, _ = _case_with_consumed_core()
        with self.assertRaisesRegex(ValueError, 'original full query parents'):
            owner._replay(registration, 256, parents)

    def test_actual_scoped_orchestration_does_not_enable_retention_without_original_peak_origins(self):
        # The low-level grouping fixture supplies a numerical counterexample,
        # not source authority. Do not manufacture captured origins for it.
        with source_identity_scope():
            prepared, numerical, _, _ = _case_with_consumed_core()
            self.assertTrue(any(family.native_peak_coverage_path_indices
                for family in numerical.registered.family_resolutions))
            self.assertFalse(native_photo_peak_origins_complete(prepared.top.parent))
            self.assertFalse(native_photo_peak_origins_complete(prepared.bottom.parent))
            production = register_prepared_photo_frame_cross(prepared,
                maximum_runs_per_role=256, maximum_membership_visits=4096)
        self.assertEqual(production.peak_associations, prepared.peak_associations)
        self.assertFalse(production.peak_associations_complete)
        self.assertFalse(any(family.native_peak_coverage_path_indices
            for family in production.registered.family_resolutions))

    def test_ordinary_new_use_cannot_self_label_an_empty_origin_ledger(self):
        _, parents, _, source_id, extent = _parents()
        self.assertTrue(parents[0].peak_trace_sources)
        self.assertTrue(all(native_photo_peak_origins_complete(parent) for parent in parents[1:]))
        empty = tuple(replace(parent,
            transitions=tuple(replace(point, peak_source=None) for point in parent.transitions),
            peak_trace_sources=(), peak_source_groups=(), coverage=replace(parent.coverage,
                peak_source_capture_attempted=False, peak_source_bound_exceeded=False,
                peak_source_preflight_completed=False, peak_source_group_count=0,
                peak_source_reference_count=0, peak_source_retained_bytes=0,
                peak_source_value_visit_bound=0, peak_source_planning_value_visit_bound=0))
            for parent in parents)
        # This is a valid legacy uncaptured DTO shape, deliberately produced
        # as a negative mutation; it must not become a new-use proof.
        decoded = tuple(_read_common_proof(typed_read_model(parent), owner.PhotoBoundaryMeasurementSet)
                        for parent in empty)
        self.assertEqual(decoded, empty)
        with self.assertRaisesRegex(ValueError, 'captured original peak sources'):
            owner._parents(_lane(typed_read_model(empty)), read_proof=_read_common_proof,
                source_id=source_id, source_extent=extent)

    def test_root_discovery_keeps_nested_complete_stage_copies(self):
        # Discovery alone: these are structural report fragments, not valid
        # detector DTOs. Full decoding and producer replay are not mocked.
        inner = {'budget': {}, 'frame_scopes': [], 'registrations': [], 'work': {},
            'family': {'use': 'canonical_coverage_retention'}}
        outer = {'budget': {}, 'frame_scopes': [], 'registrations': [], 'work': {},
            'nested_stage': deepcopy(inner)}
        roots = list(owner._ordinary_roots({'saved': outer}))
        self.assertEqual(len(roots), 2)
        self.assertIs(roots[0][0], outer)
        self.assertIs(roots[1][0], outer['nested_stage'])
        for marker in ({'use': 'canonical_coverage_retention'}, {'native_path_fits': [{}]}):
            with self.subTest(marker=marker), self.assertRaisesRegex(ValueError, 'stage or batch parent'):
                list(owner._ordinary_roots({'orphan': marker}))

    def test_actual_ordinary_current_report_entry_calls_the_new_validator(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            outcome = mode_fixture._runtime_outcome(root, source=mode_fixture._write_source(root))
            self.assertIsInstance(outcome, CompletedInput)
            self.assertIsNone(outcome.result['development'])
            with patch.object(owner, 'validate_ordinary_native_coverage_retention',
                              wraps=owner.validate_ordinary_native_coverage_retention) as replay:
                validate_current_report_record(outcome.result)
            self.assertEqual(replay.call_count, 1)


if __name__ == '__main__':
    unittest.main()
