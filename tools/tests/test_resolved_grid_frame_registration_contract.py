"""Production-stage and report-parent contracts for resolved Grid scopes."""

from copy import copy
from dataclasses import replace
import unittest
from unittest.mock import patch

from tools.regression.photo_frame_output_validation import validate_photo_frame_registration_replay
from tools.regression.report_validation import _read_common_proof
from tools.tests.test_lattice_photo_frame_collection_replay_contract import _case
from tools.tests.test_resolved_grid_photo_domain_contract import _resolved_grid_fixture
from x5crop.domain import FiniteInterval
from x5crop.detection.photo_geometry.template_lattice_photo_domain import (
    QualifiedLatticePhotoFrameInput, lattice_photo_frame_input_bounds,
)
from x5crop.detection.photo_geometry.template_phase_model import PhaseFitStatus
from x5crop.detection.photo_geometry.template_photo_frame_collection import (
    PhotoFrameCrossCollection, PhotoFrameCrossFailureKind, PhotoFrameCrossRegistrationStage,
    _validate_registration_original_inputs, build_photo_frame_cross_collection,
    register_photo_frame_cross_stage, validate_photo_frame_collection_parent,
)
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
        with patch('x5crop.detection.photo_geometry.template_photo_frame_collection.'
                   'register_photo_frame_cross_stage',
                   side_effect=AssertionError('early registration should be reused')):
            cls.collection = _late_collection(cls.case, registration_stage=cls.case.stage)

    def test_pre_cross_stage_owns_the_complete_original_grid_scope(self):
        stage = self.case.stage
        self.assertTrue(stage.complete)
        self.assertEqual(len(stage.frame_scopes), 3)
        decoded = _read_common_proof(typed_read_model(stage), PhotoFrameCrossRegistrationStage)
        self.assertEqual(decoded, stage)
        validate_photo_frame_registration_replay(self.case.prepared, decoded)

    def test_late_stage_reuses_all_original_queries_and_round_trips(self):
        case, collection = self.case, self.collection
        self.assertIsInstance(collection, PhotoFrameCrossCollection)
        self.assertEqual(len(collection.frame_scopes), 3)
        self.assertEqual(len(collection.registrations), 3)
        self.assertEqual(collection.early_registration_stage, case.stage)
        body = collection.lattice_domain_input
        self.assertIsNotNone(body)
        self.assertTrue(all(scope.domain.lattice_input is body
                            for scope in collection.frame_scopes))
        self.assertTrue(all(scope.scope_id.startswith('calibrated-grid-photo-frame-cross-scope:')
                            for scope in collection.frame_scopes))
        validate_photo_frame_collection_parent(case.prepared, collection)
        decoded = _read_common_proof(typed_read_model(collection), PhotoFrameCrossCollection)
        self.assertEqual(decoded, collection)
        validate_photo_frame_collection_parent(case.prepared, decoded)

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
                    _validate_registration_original_inputs(prepared, self.case.stage)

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
                budget=budget)
        self.assertEqual(rejected.failure_kind, PhotoFrameCrossFailureKind.MEMORY_BOUND_EXCEEDED)
        self.assertEqual(rejected.work.domain_proof_visit_bound, visits)
        self.assertEqual(rejected.work.domain_proof_retained_byte_bound, 0)
        self.assertIsNone(rejected.lattice_domain_input)
        self.assertEqual(rejected.registrations, ())

    def test_a_withheld_phase_cannot_start_grid_registration(self):
        case = self.case
        phase = copy(case.prepared.phase_competition)
        phase.status = PhaseFitStatus.UNRESOLVED
        stage = register_photo_frame_cross_stage(
            phase=phase, source_width_authority=None, sequence_edges=case.prepared.sequence_edges,
            measurement_sets=case.prepared.measurement_sets,
            source_extent=case.geometry['source_extent'], width_axis=case.prepared.width_axis,
            budget=case.stage.budget)
        self.assertEqual(stage.failure_kind, PhotoFrameCrossFailureKind.NATIVE_DOMAINS_UNAVAILABLE)
        self.assertIsNone(stage.lattice_domain_input)
        self.assertEqual(stage.work.domain_proof_visit_bound, 0)

    def test_collection_cannot_erase_the_early_registration_work(self):
        collection = self.collection
        erased = replace(collection, work=replace(collection.work, planning_visit_bound=
            collection.work.planning_visit_bound - 1))
        with self.assertRaisesRegex(ValueError, 'original registration or direction planning'):
            validate_photo_frame_collection_parent(self.case.prepared, erased)


if __name__ == '__main__':
    unittest.main()
