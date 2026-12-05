"""Production-stage and report-parent contracts for resolved Grid scopes."""

from copy import copy
from dataclasses import replace
import unittest
from unittest.mock import patch

from tools.regression.report_validation import _read_common_proof
from tools.tests.test_lattice_photo_frame_collection_replay_contract import _case
from tools.tests.test_resolved_grid_photo_domain_contract import _resolved_grid_fixture
from x5crop.domain import FiniteInterval
from x5crop.detection.photo_geometry.template_lattice_photo_domain import (
    QualifiedLatticePhotoFrameInput, lattice_photo_frame_input_bounds,
)
from x5crop.detection.photo_geometry.template_photo_frame_collection import (
    PhotoFrameCrossCollection, PhotoFrameCrossFailureKind,
    _validate_registration_original_inputs, build_photo_frame_cross_collection,
    register_photo_frame_cross_stage, validate_photo_frame_collection_parent,
)
from x5crop.detection.photo_geometry.template_registration import cross_membership_storage_bound
from x5crop.detection.photo_geometry.template_runtime_model import template_pre_frame_live_temporary_bytes
from x5crop.report.read_models import typed_read_model


def _late_collection(case, *, registration_stage=None):
    prepared = case.prepared
    return build_photo_frame_cross_collection(
        phase=prepared.phase_competition, source_width_authority=None,
        sequence_edges=prepared.sequence_edges, measurement_sets=prepared.measurement_sets,
        source_extent=case.geometry['source_extent'], width_axis=prepared.width_axis,
        original_cross_input=prepared.cross_input, original_cross=prepared.cross_competition,
        original_registration_work=prepared.cross_registration_work, coarse_bindings=(),
        maximum_temporary_bytes=case.stage.budget.maximum_temporary_bytes,
        maximum_coherent_role_value_visits=max(0, prepared.measurement_plan.pixel_bounds.max_pixel_queries
            - prepared.measurement_work.pixel_query_count
            - prepared.measurement_work.peak_source_value_visit_bound),
        prior_peak_temporary_bytes=template_pre_frame_live_temporary_bytes(prepared),
        registration_stage=registration_stage,
    )


class ResolvedGridFrameRegistrationContractTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.case = _case(geometry=_resolved_grid_fixture(bound_indices=(0, 4)))
        cls.case.prepared.source_frame_width_authority = None
        cls.case.prepared.photo_frame_registration_stage = None
        top, bottom = cls.case.prepared.measurement_sets
        cls.case.stage = replace(cls.case.stage, budget=replace(cls.case.stage.budget,
            following_reserved_temporary_bytes=cross_membership_storage_bound(
                cls.case.prepared.base_cross_registration, top, bottom)))
        cls.collection = _late_collection(cls.case)
        cls.resumed = _late_collection(cls.case, registration_stage=cls.case.stage)

    def test_pre_cross_stage_preserves_its_existing_scope_contract(self):
        # The Grid consumer starts only after the original Cross context has
        # finished; an early phase downgrade cannot validate its own scope.
        self.assertEqual(self.case.stage.failure_kind,
                         PhotoFrameCrossFailureKind.NATIVE_DOMAINS_UNAVAILABLE)
        self.assertIsNone(self.case.stage.lattice_domain_input)

    def test_late_stage_reuses_all_original_queries_and_round_trips(self):
        case, collection = self.case, self.collection
        self.assertIsInstance(collection, PhotoFrameCrossCollection)
        self.assertEqual(len(collection.frame_scopes), 3)
        self.assertEqual(len(collection.registrations), 3)
        self.assertIsNone(collection.early_registration_stage)
        body = collection.lattice_domain_input
        self.assertIsNotNone(body)
        self.assertTrue(all(scope.domain.lattice_input is body
                            for scope in collection.frame_scopes))
        self.assertTrue(all(scope.scope_id.startswith('calibrated-grid-photo-frame-cross-scope:')
                            for scope in collection.frame_scopes))
        _validate_registration_original_inputs(case.prepared, collection)
        decoded = _read_common_proof(typed_read_model(collection), PhotoFrameCrossCollection)
        self.assertEqual(decoded, collection)
        _validate_registration_original_inputs(case.prepared, decoded)

    def test_same_prior_and_anchor_names_cannot_borrow_a_changed_grid_parent(self):
        case = self.case
        original = case.prepared.phase_competition
        for field in ('fit_state', 'evidence'):
            with self.subTest(parent=field):
                prepared = copy(case.prepared)
                phase = copy(original)
                if field == 'fit_state':
                    state = phase.best.calibrated_nominal_grid_fit_state
                    changed = replace(state, pitch_mm=FiniteInterval(
                        state.pitch_mm.minimum, state.pitch_mm.maximum + 0.01))
                    phase.best = replace(phase.best, calibrated_nominal_grid_fit_state=changed)
                else:
                    phase.calibrated_nominal_grid_evidence = replace(
                        phase.calibrated_nominal_grid_evidence, evidence_id='different-original-grid-parent')
                prepared.phase_competition = phase
                with self.assertRaisesRegex(ValueError, 'original lattice proof|planning work'):
                    _validate_registration_original_inputs(prepared, self.collection)

    def test_full_metadata_preflight_runs_before_constructing_a_grid_body(self):
        case = self.case
        phase = case.prepared.phase_competition
        visits, retained = lattice_photo_frame_input_bounds(
            phase.best, phase.global_lattice_authority, case.prepared.sequence_edges,
            nominal_grid_evidence=phase.calibrated_nominal_grid_evidence,
            phase_status=phase.status)
        budget = replace(case.stage.budget,
            maximum_temporary_bytes=case.stage.budget.prior_peak_temporary_bytes + retained - 1)
        with patch.object(QualifiedLatticePhotoFrameInput, '__post_init__',
                          side_effect=AssertionError('unadmitted Grid proof started')):
            rejected = register_photo_frame_cross_stage(
                phase=phase, source_width_authority=None, sequence_edges=case.prepared.sequence_edges,
                measurement_sets=case.prepared.measurement_sets,
                source_extent=case.geometry['source_extent'], width_axis=case.prepared.width_axis,
                budget=budget, use_resolved_grid_scope=True)
        self.assertEqual(rejected.failure_kind, PhotoFrameCrossFailureKind.MEMORY_BOUND_EXCEEDED)
        self.assertEqual(rejected.work.domain_proof_visit_bound, visits)
        self.assertEqual(rejected.work.domain_proof_retained_byte_bound, 0)
        self.assertIsNone(rejected.lattice_domain_input)
        self.assertEqual(rejected.registrations, ())

    def test_empty_early_failure_resumes_once_under_the_late_remaining_budget(self):
        prior, fresh, resumed = self.case.stage, self.collection, self.resumed
        self.assertTrue(resumed.registration_checkpoint.resolved_grid_domain_completion)
        self.assertEqual(resumed.early_registration_stage, prior)
        self.assertEqual(resumed.early_registration_stage.frame_scopes, ())
        self.assertIsNone(resumed.early_registration_stage.lattice_domain_input)
        self.assertEqual(resumed.work.planning_visit_bound,
            prior.work.planning_visit_bound + fresh.work.planning_visit_bound)
        self.assertEqual(resumed.work.domain_proof_visit_bound, fresh.work.domain_proof_visit_bound)
        self.assertEqual(resumed.work.tracking_work_bound, fresh.work.tracking_work_bound)
        self.assertEqual(resumed.budget, fresh.budget)
        validate_photo_frame_collection_parent(self.case.prepared, resumed)
        decoded = _read_common_proof(typed_read_model(resumed), PhotoFrameCrossCollection)
        self.assertEqual(decoded, resumed)
        validate_photo_frame_collection_parent(self.case.prepared, decoded)

    def test_resumed_work_cannot_erase_the_prior_planning_or_chronological_marker(self):
        resumed = self.resumed
        erased = replace(resumed, work=replace(resumed.work, planning_visit_bound=
            resumed.work.planning_visit_bound - self.case.stage.work.planning_visit_bound))
        with self.assertRaisesRegex(ValueError, 'original lattice proof|planning work'):
            validate_photo_frame_collection_parent(self.case.prepared, erased)
        with self.assertRaises(ValueError):
            replace(resumed, registration_checkpoint=replace(resumed.registration_checkpoint,
                resolved_grid_domain_completion=False))

    def test_an_executed_domain_check_is_not_restarted(self):
        stage = self.case.stage
        examined = replace(stage, work=replace(stage.work, domain_proof_visit_bound=1,
            planning_visit_bound=stage.work.planning_visit_bound + 1))
        with patch('x5crop.detection.photo_geometry.template_photo_frame_collection.'
                   'register_photo_frame_cross_stage',
                   side_effect=AssertionError('executed domain work restarted')):
            result = _late_collection(self.case, registration_stage=examined)
        self.assertEqual(result.failure_kind, PhotoFrameCrossFailureKind.NATIVE_DOMAINS_UNAVAILABLE)
        self.assertFalse(result.registration_checkpoint.resolved_grid_domain_completion)
        self.assertEqual(result.work.planning_visit_bound, examined.work.planning_visit_bound)


if __name__ == '__main__':
    unittest.main()
