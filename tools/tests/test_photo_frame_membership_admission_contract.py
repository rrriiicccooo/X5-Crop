"""Contracts for the second-stage native membership resource admission.

The fixtures use typed photo views and the production Cross fitter. Stage
fixtures also construct their original solver context; resource-refused
batches must retain no assessments or output attempt. No TIFF, detector, or
Gate decision is exercised.
"""

from __future__ import annotations

from dataclasses import replace
import unittest

from tools.tests.test_cross_registration_stages_contract import (
    _registration_inputs,
    _registration_kwargs,
    _deferred_with_membership_parent,
)
from tools.tests.test_native_alternative_anchor_registration_contract import (
    _star_case,
)
from tools.tests.test_photo_frame_registration_order_replay_contract import (
    _case as _order_case,
)
from tools.regression.report_validation import _read_common_proof
from x5crop.detection.photo_geometry.model import BoundaryAxis
from x5crop.detection.photo_geometry.observation_types import BasicAxisProfile
from x5crop.detection.photo_geometry.template_family_membership import (
    MAXIMUM_MEMBERSHIP_VISITS,
    MembershipAnchorPolicy,
    MembershipState,
)
from x5crop.detection.photo_geometry.template_photo_frame_collection import (
    PhotoFrameCrossFailureKind, PhotoFrameCrossRegistrationStage,
)
from x5crop.detection.photo_geometry.template_photo_frame_registration import (
    PhotoFrameCrossRegistration,
    prepare_photo_frame_cross_measurements,
    register_prepared_photo_frame_cross,
)
from x5crop.detection.photo_geometry.template_photo_frame_resources import (
    PhotoFrameMembershipResourceFailure,
    photo_frame_membership_resource_bounds,
)
from x5crop.detection.photo_geometry.template_registration import (
    cross_membership_parents,
    register_cross_evidence,
)
from x5crop.report.read_models import typed_read_model
from x5crop.run_local_identity import source_identity_scope


MAX_RUNS = 256
LARGE_TEMPORARY_ALLOWANCE = 10**9
LARGE_METADATA_ALLOWANCE = 10**9


def _star_prepared():
    """Use real prepared views while retaining the fixture's real star profile.

    ``prepare_photo_frame_cross_measurements`` supplies the actual typed scope,
    tracking and native peak facts.  The existing star fixture contributes a
    small, real-typed profile whose canonical line fitter exposes one
    non-transitive alternative parent.  Peak associations are intentionally
    omitted from this membership-only fixture, so no output qualification is
    implied or exercised.
    """

    top, bottom, scope, profile, _top_parent, _bottom_parent = _star_case()
    prepared = prepare_photo_frame_cross_measurements(top, bottom)
    if prepared.scope != scope:
        raise AssertionError("prepared scope changed the complete typed Frame identity")
    return replace(prepared, profile=profile, peak_associations=())


def _deferred_star(prepared=None):
    prepared = _star_prepared() if prepared is None else prepared
    scope, top, bottom = prepared.scope, prepared.top, prepared.bottom
    with source_identity_scope():
        return register_cross_evidence(
            profile=prepared.profile,
            top_measurement=top,
            bottom_measurement=bottom,
            width_axis=scope.domain.width_axis,
            height_axis=top.query.boundary_axis,
            height_scale_px_per_mm=top.query.boundary_axis_scale_px_per_mm,
            lane_reference_trace_px=scope.domain.common_interior_px.center,
            maximum_runs_per_role=MAX_RUNS,
            maximum_membership_visits=MAXIMUM_MEMBERSHIP_VISITS,
            defer_membership=True,
            photo_frame_scope=scope,
        )


def _admit_star(
    *,
    prepared=None,
    maximum_membership_visits=MAXIMUM_MEMBERSHIP_VISITS,
    maximum_membership_temporary_bytes=LARGE_TEMPORARY_ALLOWANCE,
    maximum_membership_metadata_visits=LARGE_METADATA_ALLOWANCE,
    initial_retained_scope_prefix_bytes=0,
):
    prepared = _star_prepared() if prepared is None else prepared
    with source_identity_scope():
        return register_prepared_photo_frame_cross(
            prepared,
            maximum_runs_per_role=MAX_RUNS,
            maximum_membership_visits=maximum_membership_visits,
            initial_retained_scope_prefix_bytes=initial_retained_scope_prefix_bytes,
            maximum_membership_temporary_bytes=maximum_membership_temporary_bytes,
            maximum_membership_metadata_visits=maximum_membership_metadata_visits,
        )


class PhotoFrameMembershipAdmissionContractTest(unittest.TestCase):
    def test_empty_parent_ledger_has_no_virtual_exponential_fee(self):
        measurement, _profile = _registration_inputs()
        empty_profile = BasicAxisProfile(
            "cross", 200, measurement.query.trace_positions_px, ()
        )
        with source_identity_scope():
            empty = register_cross_evidence(
                **_registration_kwargs(measurement, empty_profile),
                defer_membership=True,
            )
        self.assertEqual(empty.observations, ())
        self.assertEqual(cross_membership_parents(empty.family_resolutions, empty.anchor_competitions), ())
        self.assertEqual(
            photo_frame_membership_resource_bounds(
                empty,
                len(measurement.transitions) * 2,
                len(measurement.query.trace_positions_px),
                MAXIMUM_MEMBERSHIP_VISITS,
            ),
            (0, 0, 0, 0),
        )

    def test_fixed_all_and_alternative_parent_plans_use_every_real_parent(self):
        measurement, fixed = _deferred_with_membership_parent()
        fixed_parents = cross_membership_parents(
            fixed.family_resolutions, fixed.anchor_competitions
        )
        self.assertEqual(len(fixed_parents), 1)
        fixed_id, fixed_parent, fixed_policy = fixed_parents[0]
        self.assertEqual(fixed_policy, MembershipAnchorPolicy.FIXED_ALL)
        self.assertEqual(fixed_id, fixed.family_resolutions[0].family_id)
        self.assertGreater(len(fixed_parent.member_transition_groups), 0)
        fixed_bounds = photo_frame_membership_resource_bounds(
            fixed,
            len(measurement.transitions) * 2,
            len(measurement.query.trace_positions_px),
            MAXIMUM_MEMBERSHIP_VISITS,
        )
        self.assertTrue(all(fixed_bounds[index] > 0 for index in (0,1,3)))
        self.assertEqual(fixed_bounds[2],0)

        prepared = _star_prepared()
        alternative = _deferred_star(prepared)
        alternative_parents = cross_membership_parents(
            alternative.family_resolutions, alternative.anchor_competitions
        )
        self.assertEqual(len(alternative_parents), 1)
        competition = alternative.anchor_competitions[0]
        parent_id, parent, policy = alternative_parents[0]
        self.assertEqual(parent_id, competition.competition_id)
        self.assertEqual(policy, MembershipAnchorPolicy.ALTERNATIVES)
        self.assertEqual(parent.member_observation_ids, competition.member_observation_ids)
        self.assertEqual(parent.member_transition_ids, competition.member_transition_ids)
        self.assertEqual(
            {frozenset(group) for group in parent.member_transition_groups},
            {frozenset(group) for group in competition.member_transition_groups},
        )
        alternative_bounds = photo_frame_membership_resource_bounds(
            alternative,
            len(prepared.top.transitions) + len(prepared.bottom.transitions),
            len(prepared.scope.registered_trace_coordinates_px),
            MAXIMUM_MEMBERSHIP_VISITS,
        )
        self.assertTrue(all(alternative_bounds[index] > 0 for index in (0,1,3)))
        self.assertEqual(alternative_bounds[2],0)

    def test_admitted_membership_retains_all_alternative_groups_and_sources(self):
        registration = _admit_star()
        admission = registration.membership_admission
        self.assertIsNotNone(admission)
        self.assertTrue(admission.admitted)
        receipt = registration.registered.membership_receipt
        self.assertIsNotNone(receipt)
        self.assertEqual(receipt.state, MembershipState.COMPLETE)

        competition = registration.registered.anchor_competitions[0]
        scopes = tuple(
            item
            for item in receipt.scopes
            if item.parent_family_id == competition.competition_id
        )
        self.assertEqual(len(scopes), 1)
        scope = scopes[0]
        self.assertEqual(scope.anchor_policy, MembershipAnchorPolicy.ALTERNATIVES)
        self.assertEqual(
            {frozenset(group) for group in scope.maximal_member_groups},
            {
                frozenset(group)
                for group in (
                    competition.member_observation_ids[:2],
                    (competition.member_observation_ids[0], competition.member_observation_ids[2]),
                    competition.member_observation_ids[1:],
                )
            },
        )
        parent_families = tuple(
            item
            for item in registration.registered.family_resolutions
            if item.membership_parent_competition_ids
        )
        self.assertEqual(
            {frozenset(item.member_observation_ids) for item in parent_families},
            {frozenset(group) for group in scope.maximal_member_groups},
        )
        observation_to_raw = dict(
            zip(
                competition.member_observation_ids,
                competition.member_transition_groups,
                strict=True,
            )
        )
        self.assertEqual(
            {frozenset(item.member_transition_ids) for item in parent_families},
            {
                frozenset(
                    transition_id
                    for observation_id in group
                    for transition_id in observation_to_raw[observation_id]
                )
                for group in scope.maximal_member_groups
            },
        )

    def test_memory_refusal_keeps_canonical_and_parent_without_membership_prefix(self):
        registration = _admit_star(maximum_membership_temporary_bytes=0)
        admission = registration.membership_admission
        self.assertIsNotNone(admission)
        self.assertEqual(admission.failure_kind, PhotoFrameMembershipResourceFailure.MEMORY)
        self.assertFalse(admission.admitted)
        self.assertGreater(len(registration.registered.observations), 0)
        self.assertEqual(len(registration.registered.anchor_competitions), 1)
        self.assertIsNone(registration.registered.membership_receipt)
        self.assertIsNone(registration.registered.coherent_role_work)

    def test_source_value_refusal_keeps_canonical_and_parent_without_membership_prefix(self):
        registration = _admit_star(maximum_membership_metadata_visits=0)
        admission = registration.membership_admission
        self.assertIsNotNone(admission)
        self.assertEqual(admission.failure_kind, PhotoFrameMembershipResourceFailure.SOURCE_VALUE)
        self.assertFalse(admission.admitted)
        self.assertGreater(len(registration.registered.observations), 0)
        self.assertEqual(len(registration.registered.anchor_competitions), 1)
        self.assertIsNone(registration.registered.membership_receipt)
        self.assertIsNone(registration.registered.coherent_role_work)

    def test_admission_can_pass_while_membership_search_still_fails(self):
        registration = _admit_star(
            maximum_membership_visits=0,
            maximum_membership_temporary_bytes=LARGE_TEMPORARY_ALLOWANCE,
            maximum_membership_metadata_visits=LARGE_METADATA_ALLOWANCE,
        )
        admission = registration.membership_admission
        self.assertIsNotNone(admission)
        self.assertTrue(admission.admitted)
        receipt = registration.registered.membership_receipt
        self.assertIsNotNone(receipt)
        self.assertEqual(receipt.state, MembershipState.SEARCH_BOUND_EXCEEDED)
        self.assertIsNone(registration.registered.coherent_role_work)
        self.assertGreater(len(registration.registered.anchor_competitions), 0)

    def test_admission_typed_roundtrip_and_retained_bound_are_stable(self):
        registration = _admit_star()
        admission = registration.membership_admission
        self.assertIsNotNone(admission)
        raw = typed_read_model(admission)
        replayed = type(admission)(**raw)
        self.assertEqual(replayed, admission)
        self.assertEqual(replayed.retained_byte_bound, admission.retained_byte_bound)

        reconstructed = PhotoFrameCrossRegistration(
            registration.scope,
            registration.registered,
            registration.original_transition_ids,
            registration.tracking_work_bound,
            registration.peak_associations,
            replayed,
        )
        self.assertEqual(reconstructed.retained_byte_bound, registration.retained_byte_bound)

    def test_strict_stage_reader_rehydrates_nested_admission_and_none_receipt(self):
        case = _order_case(maximum_bytes=9_000_000)
        raw = typed_read_model(case.stage)
        replayed = _read_common_proof(raw, PhotoFrameCrossRegistrationStage)
        self.assertEqual(replayed, case.stage)
        self.assertIsNotNone(replayed.registrations[0].membership_admission)
        self.assertIsNotNone(replayed.registrations[0].registered.membership_receipt)
        self.assertIsNotNone(replayed.registrations[-1].membership_admission)
        self.assertIsNone(replayed.registrations[-1].registered.membership_receipt)
        self.assertEqual(replayed.failure_kind, PhotoFrameCrossFailureKind.MEMORY_BOUND_EXCEEDED)

    def test_forecast_quota_prefix_scope_and_failure_tampering_is_rejected(self):
        registration = _admit_star()
        admission = registration.membership_admission
        self.assertIsNotNone(admission)
        changes = (
            {"scope_id": "foreign-scope"},
            {"initial_visit_budget": 0},
            {"initial_retained_scope_prefix_bytes": admission.initial_retained_scope_prefix_bytes + 1},
            {"scope_storage_byte_bound": admission.scope_storage_byte_bound + 1},
            {"family_storage_byte_bound": admission.family_storage_byte_bound + 1},
            {"borrowed_fit_storage_byte_bound": admission.borrowed_fit_storage_byte_bound + 1},
            {"metadata_visit_bound": admission.metadata_visit_bound + 1},
            {"available_temporary_bytes": 0},
            {"available_metadata_visits": 0},
        )
        for change in changes:
            with self.subTest(change=change), self.assertRaises(ValueError):
                forged = replace(admission, **change)
                PhotoFrameCrossRegistration(
                    registration.scope,
                    registration.registered,
                    registration.original_transition_ids,
                    registration.tracking_work_bound,
                    registration.peak_associations,
                    forged,
                )

    def test_stage_memory_refusal_only_returns_last_registered_frame(self):
        case = _order_case(maximum_bytes=9_000_000)
        stage = case.stage
        self.assertEqual(stage.failure_kind, PhotoFrameCrossFailureKind.MEMORY_BOUND_EXCEEDED)
        self.assertEqual(len(stage.registrations), 2)
        self.assertIsNotNone(stage.registrations[0].registered.membership_receipt)
        last = stage.registrations[-1]
        self.assertIsNone(last.registered.membership_receipt)
        self.assertEqual(last.membership_admission.failure_kind, PhotoFrameMembershipResourceFailure.MEMORY)
        self.assertEqual(case.batch.failure_kind, stage.failure_kind)
        self.assertEqual(case.batch.assessments, ())
        self.assertIsNone(case.attempt)
        self.assertEqual(case.batch.work.solver_retained_byte_bound, 0)
        for failure in (None, PhotoFrameCrossFailureKind.SOURCE_VALUE_BOUND_EXCEEDED):
            with self.subTest(failure=failure), self.assertRaises(ValueError):
                replace(stage, failure_kind=failure)

    def test_stage_source_value_refusal_preserves_prior_membership_and_blocks_solver(self):
        case = _order_case()
        prepared = case.prepared
        metadata_plan = sum(case.stage.work.anchor_competition_metadata_plan_visit_bounds)
        limited_budget = replace(
            case.stage.budget,
            maximum_coherent_role_value_visits=metadata_plan + 1,
        )
        from x5crop.detection.photo_geometry.template_photo_frame_collection import (
            register_photo_frame_cross_stage,
        )

        stage = register_photo_frame_cross_stage(
            phase=prepared.phase_competition,
            source_width_authority=prepared.source_frame_width_authority,
            sequence_edges=prepared.sequence_edges,
            measurement_sets=prepared.measurement_sets,
            source_extent=prepared.phase_input.source_domain.source_extent,
            width_axis=BoundaryAxis.X,
            budget=limited_budget,
        )
        self.assertEqual(stage.failure_kind, PhotoFrameCrossFailureKind.SOURCE_VALUE_BOUND_EXCEEDED)
        self.assertEqual(len(stage.registrations), 2)
        self.assertIsNotNone(stage.registrations[0].registered.membership_receipt)
        last = stage.registrations[-1]
        self.assertIsNone(last.registered.membership_receipt)
        self.assertEqual(last.membership_admission.failure_kind, PhotoFrameMembershipResourceFailure.SOURCE_VALUE)
        self.assertIsNone(last.registered.coherent_role_work)
        self.assertEqual(stage.work.solver_retained_byte_bound, 0)


if __name__ == "__main__":
    unittest.main()
