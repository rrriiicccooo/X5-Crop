"""Frozen native registration is reusable without another measurement or solve."""

from dataclasses import replace
import unittest
from unittest.mock import patch

from tools.tests.test_photo_frame_cross_collection_contract import _build_collection, _build_inputs
from tools.tests.test_cross_registration_stages_contract import _deferred_with_membership_parent
from x5crop.detection.photo_geometry import template_photo_frame_collection as owner
from x5crop.detection.photo_geometry import template_registration as registration
from x5crop.detection.photo_geometry.model import BoundaryAxis
from x5crop.detection.photo_geometry.template_phase_model import PhaseFitStatus
from x5crop.detection.photo_geometry.photo_frame_polarity_tracking import (
    photo_frame_tracking_preflight_bytes, photo_frame_tracking_storage_bound,
)
from x5crop.detection.photo_geometry.template_photo_frame_measurement import photo_frame_measurement_views
from x5crop.domain import PositiveInterval
from x5crop.report.read_models import typed_read_model
from x5crop.run_local_identity import source_identity_scope


def _stage(inputs, budget):
    return owner.register_photo_frame_cross_stage(
        phase=inputs.phase, source_width_authority=None,
        sequence_edges=inputs.phase_edges, measurement_sets=inputs.measurement_sets,
        source_extent=inputs.source_extent, width_axis=inputs.width_axis, budget=budget)


class PhotoFrameRegistrationStageContractTest(unittest.TestCase):
    def test_returned_stage_releases_unused_reservation_and_preserves_its_original_peak(self):
        from tools.regression.report_validation import _read_common_proof

        inputs = _build_inputs()
        stage = _stage(inputs,_build_collection(inputs).budget)
        self.assertTrue(stage.complete)
        self.assertLess(stage.started_retained_byte_bound,stage.work.retained_byte_bound)
        self.assertGreater(stage.work.started_peak_temporary_byte_bound,stage.started_retained_byte_bound)
        with patch.object(owner,'prepare_photo_frame_cross_measurements',
                          side_effect=AssertionError('remeasured returned metadata')):
            replayed = _read_common_proof(typed_read_model(stage),owner.PhotoFrameCrossRegistrationStage)
        self.assertEqual(replayed.started_retained_byte_bound,stage.started_retained_byte_bound)
        self.assertEqual(replayed.work,stage.work)
        self.assertEqual(replayed.registrations,stage.registrations)

    def test_anchor_metadata_is_reserved_for_all_frames_before_any_registration(self):
        inputs = _build_inputs()
        complete = _build_collection(inputs)
        fee = sum(complete.work.anchor_competition_metadata_plan_visit_bounds)
        self.assertGreater(fee, 0)
        limited = replace(complete.budget, maximum_coherent_role_value_visits=fee-1)
        with patch.object(owner, 'register_prepared_photo_frame_cross',
                          side_effect=AssertionError('fit before complete anchor metadata admission')):
            stage = _stage(inputs, limited)
        self.assertEqual(stage.failure_kind, owner.PhotoFrameCrossFailureKind.SOURCE_VALUE_BOUND_EXCEEDED)
        self.assertEqual(stage.registrations, ())
        self.assertEqual(sum(stage.work.anchor_competition_metadata_plan_visit_bounds), fee)
        self.assertEqual(stage.work.anchor_competition_metadata_visit_bound, 0)
        self.assertEqual(stage.work.source_value_visit_bound, 0)
        self.assertEqual(stage.work.tracked_frame_count, limited.frame_count)

    def test_registered_batch_cannot_drop_paid_anchor_metadata_or_its_full_plan(self):
        inputs = _build_inputs()
        stage = _stage(inputs, _build_collection(inputs).budget)
        self.assertTrue(stage.complete)
        for changes in (
                {'anchor_competition_metadata_visit_bound': 0},
                {'anchor_competition_metadata_visit_bound': 0,
                 'anchor_competition_metadata_plan_visit_bounds': ()},
                {'anchor_competition_metadata_plan_visit_bounds':
                 tuple(value-1 for value in stage.work.anchor_competition_metadata_plan_visit_bounds)}):
            with self.subTest(changes=tuple(changes)), self.assertRaises(ValueError):
                replace(stage, work=replace(stage.work, **changes))

    def test_later_role_refusal_retains_all_started_anchor_metadata(self):
        inputs = _build_inputs()
        complete = _build_collection(inputs)
        fee = complete.work.anchor_competition_metadata_visit_bound
        preview = complete.work.coherent_role_planning_value_visit_bound
        self.assertGreater(preview, 0)
        stage = _stage(inputs, replace(complete.budget,
            maximum_coherent_role_value_visits=fee+preview-1))
        self.assertEqual(stage.failure_kind, owner.PhotoFrameCrossFailureKind.SOURCE_VALUE_BOUND_EXCEEDED)
        self.assertEqual(len(stage.registrations), stage.budget.frame_count)
        self.assertEqual(stage.work.anchor_competition_metadata_visit_bound, fee)
        self.assertEqual(stage.work.coherent_role_value_visit_bound, 0)
        self.assertEqual(stage.work.source_value_visit_bound, fee)

    def test_all_prepared_profiles_are_reserved_before_the_first_tracker(self):
        inputs = _build_inputs()
        complete = _build_collection(inputs)
        top,bottom = inputs.measurement_sets
        views = photo_frame_measurement_views(top,bottom,tuple(s.domain for s in complete.frame_scopes))
        raw = tuple(len(a.transitions)+len(b.transitions) for a,b in views)
        traces = tuple(len(a.query.trace_positions_px)+len(b.query.trace_positions_px) for a,b in views)
        prefix = complete.budget.prior_peak_temporary_bytes+complete.work.domain_proof_retained_byte_bound
        old_single = prefix+sum(65536+128*n+128*t for n,t in zip(raw,traces))+max(
            photo_frame_tracking_storage_bound(n,t) for n,t in zip(raw,traces))
        whole = prefix+photo_frame_tracking_preflight_bytes(raw,traces)
        self.assertGreater(whole,old_single)
        limited = replace(complete.budget, maximum_temporary_bytes=(old_single+whole)//2)
        with patch.object(owner,'prepare_photo_frame_cross_measurements',
                          side_effect=AssertionError('tracked before all profiles were reserved')):
            stage = _stage(inputs,limited)
        self.assertEqual(stage.failure_kind,owner.PhotoFrameCrossFailureKind.MEMORY_BOUND_EXCEEDED)
        self.assertEqual(stage.work.tracked_frame_count,0)
        self.assertFalse(stage.registrations)

    def test_replay_cannot_drop_the_simultaneous_tracking_prefix(self):
        from tools.tests.test_photo_frame_registration_order_replay_contract import _case
        case = _case()
        stage = case.stage
        owner._validate_registration_original_inputs(case.prepared,stage)
        top,bottom = case.prepared.measurement_sets
        views = photo_frame_measurement_views(top,bottom,tuple(s.domain for s in stage.frame_scopes))
        raw = tuple(len(a.transitions)+len(b.transitions) for a,b in views)
        traces = tuple(len(a.query.trace_positions_px)+len(b.query.trace_positions_px) for a,b in views)
        required = (stage.budget.prior_peak_temporary_bytes+stage.work.domain_proof_retained_byte_bound
                    +photo_frame_tracking_preflight_bytes(raw,traces))
        with self.assertRaisesRegex(ValueError,'admitted memory peak|simultaneous signed tracking'):
            forged = replace(stage,work=replace(stage.work,started_peak_temporary_byte_bound=required-1))
            owner._validate_registration_original_inputs(case.prepared,forged)

    def test_registration_then_assessment_matches_complete_owner(self):
        inputs = _build_inputs()
        with source_identity_scope():
            complete = _build_collection(inputs)
        with source_identity_scope():
            stage = _stage(inputs, complete.budget)
            replayed = owner.assess_photo_frame_cross_stage(stage, phase=inputs.phase,
                original_cross_input=inputs.original_input, coarse_bindings=())
        self.assertTrue(stage.complete)
        self.assertEqual(typed_read_model(complete), typed_read_model(replayed))
        self.assertFalse(hasattr(stage, 'frozen_member_fits'))

    def test_registration_does_not_run_cross_solver(self):
        inputs = _build_inputs()
        budget = _build_collection(inputs).budget
        with patch.object(owner, 'assess_photo_frame_cross',
                          side_effect=AssertionError('registration ran solver')) as solver:
            stage = _stage(inputs, budget)
        self.assertTrue(stage.complete)
        self.assertEqual(stage.work.solver_retained_byte_bound, 0)
        solver.assert_not_called()

    def test_retained_ambiguous_phase_keeps_the_same_raw_stage_and_review_scope(self):
        inputs = _build_inputs()
        budget = _build_collection(inputs).budget
        with source_identity_scope():
            resolved_stage = _stage(inputs, budget)
        inputs.phase.status = PhaseFitStatus.AMBIGUOUS
        with source_identity_scope():
            retained_stage = _stage(inputs, budget)
        self.assertEqual(retained_stage, resolved_stage)
        result = owner.assess_photo_frame_cross_stage(retained_stage, phase=inputs.phase,
            original_cross_input=inputs.original_input, coarse_bindings=())
        self.assertTrue(result.complete)
        self.assertEqual(result.interpretation_scope, owner.PhotoFrameInterpretationScope.RETAINED_BEST_REVIEW)
        self.assertEqual(result.budget, budget)
        self.assertEqual(inputs.phase.status, PhaseFitStatus.AMBIGUOUS)

    def test_late_assessment_does_not_repeat_registration(self):
        inputs = _build_inputs()
        stage = _stage(inputs, _build_collection(inputs).budget)
        with patch.object(owner, 'prepare_photo_frame_cross_measurements',
                          side_effect=AssertionError('repeated tracker')) as tracker, \
             patch.object(owner, 'register_prepared_photo_frame_cross',
                          side_effect=AssertionError('repeated registration')) as fitter:
            complete = owner.assess_photo_frame_cross_stage(stage, phase=inputs.phase,
                original_cross_input=inputs.original_input, coarse_bindings=())
        self.assertTrue(complete.complete)
        tracker.assert_not_called()
        fitter.assert_not_called()

    def test_later_solver_cannot_reset_registration_allowance(self):
        inputs = _build_inputs()
        stage = _stage(inputs, _build_collection(inputs).budget)
        with self.assertRaises(ValueError):
            owner.assess_photo_frame_cross_stage(stage, phase=inputs.phase,
                original_cross_input=inputs.original_input, coarse_bindings=(),
                solver_budget=replace(stage.budget, initial_top_run_count=0))

    def test_failed_registration_exposes_no_successful_solver_prefix(self):
        inputs = _build_inputs()
        stage = _stage(inputs, replace(_build_collection(inputs).budget,
                                      maximum_temporary_bytes=1))
        self.assertFalse(stage.complete)
        with patch.object(owner, 'assess_photo_frame_cross',
                          side_effect=AssertionError('solved rejected batch')) as solver:
            complete = owner.assess_photo_frame_cross_stage(stage, phase=inputs.phase,
                original_cross_input=inputs.original_input, coarse_bindings=())
        self.assertFalse(complete.complete)
        self.assertEqual(complete.assessments, ())
        self.assertEqual(complete.work, stage.work)
        solver.assert_not_called()

    def test_following_global_membership_must_retain_exact_earlier_storage(self):
        inputs = _build_inputs()
        budget = replace(_build_collection(inputs).budget, initial_membership_visit_count=0,
                         initial_retained_scope_bytes=0, initial_compatible_pair_count=0,
                         initial_evaluated_fit_count=0)
        stage = _stage(inputs, budget)
        self.assertFalse(inputs.original_registration_work.membership.scopes)
        receipt = replace(inputs.original_registration_work.membership,
            initial_visit_budget=4096-stage.own_membership_visit_count,
            initial_retained_scope_prefix_bytes=stage.started_retained_byte_bound)
        owner.validate_photo_frame_following_membership(stage, receipt)
        with self.assertRaises(ValueError):
            owner.validate_photo_frame_following_membership(stage,
                replace(receipt, initial_retained_scope_prefix_bytes=0))
        with self.assertRaises(ValueError):
            owner.validate_photo_frame_following_membership(stage,
                replace(receipt, initial_visit_budget=receipt.initial_visit_budget-1))

    def test_later_assessment_preserves_registration_checkpoint(self):
        inputs = _build_inputs()
        complete = _build_collection(inputs)
        stage = _stage(inputs, replace(complete.budget, initial_membership_visit_count=0,
            initial_retained_scope_bytes=0, initial_compatible_pair_count=0, initial_evaluated_fit_count=0))
        receipt = replace(inputs.original_registration_work.membership,
            initial_visit_budget=4096-stage.own_membership_visit_count,
            initial_retained_scope_prefix_bytes=stage.started_retained_byte_bound)
        budget = replace(
            complete.budget,
            initial_membership_visit_count=0,
            initial_retained_scope_bytes=0,
            maximum_coherent_role_value_visits=max(
                0,
                complete.budget.maximum_coherent_role_value_visits
                - stage.work.source_value_visit_bound,
            ),
        )
        result = owner.assess_photo_frame_cross_stage(stage, phase=inputs.phase, original_cross_input=inputs.original_input,
            coarse_bindings=(), solver_budget=budget, following_membership=receipt)
        self.assertTrue(result.complete)
        self.assertEqual(result.early_registration_stage, stage)
        self.assertEqual(result.work.tracking_work_bound, stage.work.tracking_work_bound)

    def test_future_search_reservation_is_admitted_before_tracking(self):
        inputs = _build_inputs()
        budget = _build_collection(inputs).budget
        stage = _stage(inputs, replace(budget,
            following_reserved_temporary_bytes=budget.maximum_temporary_bytes))
        self.assertEqual(stage.failure_kind, owner.PhotoFrameCrossFailureKind.MEMORY_BOUND_EXCEEDED)
        self.assertEqual(stage.work.tracked_frame_count, 0)
        self.assertEqual(stage.started_retained_byte_bound, 0)

    def test_withheld_final_phase_can_replay_already_measured_raw_without_output(self):
        inputs = _build_inputs()
        budget = _build_collection(inputs).budget
        with source_identity_scope():
            stage = _stage(inputs, budget)
        inputs.phase.status = PhaseFitStatus.UNRESOLVED
        with source_identity_scope():
            replayed = _stage(inputs, budget)
        self.assertEqual(stage, replayed)
        self.assertIsNone(_build_collection(inputs))

    def test_future_search_storage_preflight_covers_actual_prefix_and_is_recomputable(self):
        measurement, canonical = _deferred_with_membership_parent()
        reserve = registration.cross_membership_storage_bound(canonical, measurement, measurement)
        self.assertGreater(reserve, 0)
        prefix = 64*1024*1024
        completed = registration.register_cross_membership(canonical,
            top_measurement=measurement, bottom_measurement=measurement,
            width_axis=BoundaryAxis.Y, height_axis=BoundaryAxis.X,
            height_scale_px_per_mm=PositiveInterval.exact(10.0), lane_reference_trace_px=55.0,
            initial_retained_scope_prefix_bytes=prefix)
        self.assertLessEqual(completed.work_receipt.membership_cache_peak_temporary_bytes, prefix+reserve)
        self.assertEqual(reserve, registration.cross_membership_storage_bound(
            completed, measurement, measurement))


if __name__ == '__main__':
    unittest.main()
