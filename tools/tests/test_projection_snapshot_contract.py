from __future__ import annotations

from dataclasses import replace
import json
import unittest
from unittest.mock import patch

from tools.tests.template_test_support import placement_sequence, placement_template
from x5crop.detection.photo_geometry.template_direct_role_authority import (
    DirectRoleAuthorityBasis,
    DirectRoleAuthorityFact,
    DirectRoleBindingAuthority,
)
from x5crop.detection.photo_geometry.template_member_numeric_work import (
    MemberNumericWork,
    frozen_equality_work_bound,
)
from x5crop.detection.photo_geometry.template_model import (
    TemplateSearchReceipt,
)
from x5crop.detection.photo_geometry.template_phase_membership import (
    PhaseCompetitionMember,
    build_phase_competition_scope,
)
from x5crop.detection.photo_geometry.template_phase_model import (
    PhaseCandidateAuthorityProjection,
    PhaseCandidateProjectedBinding,
    PhaseCandidateProjectionBasis,
    PhaseCandidateProjectionOutcome,
)
from x5crop.detection.photo_geometry.template_projection_snapshots import (
    PhaseProjectionSnapshot,
    ProjectionSnapshotCapture,
    ProjectionSnapshotPlan,
)
from x5crop.domain import EvidenceState, FiniteInterval, ObservationId
from x5crop.detection.photo_geometry.model import BoundaryRole
from x5crop.report.read_models import typed_read_model


def _authority(fit) -> DirectRoleBindingAuthority:
    facts = tuple(
        DirectRoleAuthorityFact(
            role_index=index,
            lane_ordinal=index // 2 + 1,
            role=BoundaryRole.START if index % 2 == 0 else BoundaryRole.END,
            observation_id=binding.observation_id,
            evidence_group_id=binding.evidence_group_id,
            independent_support_region_count=3,
            bases=(DirectRoleAuthorityBasis.SOURCE_WIDE_EDGE,),
            blocking_material_conflict_ids=(),
            state=EvidenceState.SUPPORTED,
        )
        for index, binding in enumerate(fit.role_bindings)
        if binding is not None
    )
    return DirectRoleBindingAuthority(
        state=EvidenceState.SUPPORTED,
        facts=facts,
        unsupported_role_indices=(),
        reason=None,
    )


def _positive_projection(fit):
    return PhaseCandidateAuthorityProjection(
        input_direct_role_authority=_authority(fit),
        outcome=PhaseCandidateProjectionOutcome.UNCHANGED,
        basis=PhaseCandidateProjectionBasis.DIRECT_BINDINGS,
        projected_out_bindings=(),
        retained_direct_constraint_rank=3,
        reason=None,
    )


def _failed_projection(positive):
    return replace(
        positive,
        outcome=PhaseCandidateProjectionOutcome.ADJACENCY_MATERIAL_CONFLICT,
        basis=None,
        reason="typed failure fixture",
    )


def _partial_fixture():
    fit = placement_sequence(placement_template(3))
    missing_id = ObservationId("sequence:0")
    facts = tuple(
        DirectRoleAuthorityFact(
            role_index=index,
            lane_ordinal=index // 2 + 1,
            role=BoundaryRole.START if index % 2 == 0 else BoundaryRole.END,
            observation_id=binding.observation_id,
            evidence_group_id=binding.evidence_group_id,
            independent_support_region_count=3,
            bases=(
                ()
                if index == 0
                else (DirectRoleAuthorityBasis.SOURCE_WIDE_EDGE,)
            ),
            blocking_material_conflict_ids=(),
            state=(
                EvidenceState.UNAVAILABLE
                if index == 0
                else EvidenceState.SUPPORTED
            ),
        )
        for index, binding in enumerate(fit.role_bindings)
    )
    authority = DirectRoleBindingAuthority(
        state=EvidenceState.UNAVAILABLE,
        facts=facts,
        unsupported_role_indices=(0,),
        reason="one role has no direct coordinate",
    )
    positive = PhaseCandidateAuthorityProjection(
        input_direct_role_authority=authority,
        outcome=PhaseCandidateProjectionOutcome.CALIBRATED_NOMINAL_GRID,
        basis=PhaseCandidateProjectionBasis.CALIBRATED_NOMINAL_GRID,
        projected_out_bindings=(
            PhaseCandidateProjectedBinding(0, missing_id),
        ),
        retained_direct_constraint_rank=3,
        reason=None,
    )
    checked_fit = replace(
        fit,
        role_bindings=(None,) + fit.role_bindings[1:],
    )
    failed = replace(
        positive,
        outcome=PhaseCandidateProjectionOutcome.CALIBRATED_NOMINAL_GRID_CONFLICT,
        basis=None,
        reason="typed failed projection with declared removal",
    )
    member = _member(fit, failed)
    scope = _scope(fit, member)
    shape = frozen_equality_work_bound(
        (fit, checked_fit, positive), MemberNumericWork(10**9)
    )
    return fit, positive, checked_fit, failed, member, scope, shape


def _member(fit, failed, *, ordinal=0):
    return PhaseCompetitionMember(
        record_ordinal=ordinal,
        input_fit=fit,
        projected_fit=None,
        projection=failed,
        input_residual_compatible=True,
        projected_residual_compatible=None,
        holder_admitted=True,
        source_terminal_role_indices=(),
        phase_anchor_ceiling_satisfied=True,
    )


def _scope(fit, member, *, holder_span=None):
    receipt = TemplateSearchReceipt(
        observation_count=6,
        role_count=len(fit.role_bindings),
        phase_lookup_count=1,
        role_binding_count=len(fit.role_bindings),
        adjacency_relation_evaluation_count=0,
        local_refinement_lookup_count=0,
        local_refinement_binding_count=0,
        phase_hypothesis_count=1,
        phase_offset_lookup_count=1,
        direct_observation_count=6,
        inferred_role_count=0,
        candidate_direct_role_authority_evaluation_count=1,
        candidate_direct_role_authority_role_check_count=len(fit.role_bindings),
        candidate_direct_role_projection_evaluation_count=1,
    )
    return build_phase_competition_scope(
        template=fit.template,
        phase_authority_px=None,
        holder_span_px=holder_span,
        source_domain=None,
        adjacency_relations=(),
        phase_anchor_authority_ceiling=None,
        projection_evaluated=True,
        bound_exceeded=False,
        receipt=receipt,
        members=(member,),
    )


def _fixture():
    fit = placement_sequence(placement_template(3))
    positive = _positive_projection(fit)
    failed = _failed_projection(positive)
    member = _member(fit, failed)
    scope = _scope(fit, member)
    shape = frozen_equality_work_bound(
        (fit, fit, positive), MemberNumericWork(10**9)
    )
    return fit, positive, failed, member, scope, shape


def _plan(shape, *, maximum_value_visits=None, maximum_retained_bytes=None, count=4):
    body = 4096 + 64 * shape
    return ProjectionSnapshotPlan(
        maximum_value_visits=(4096 + 17 * shape if maximum_value_visits is None
                              else maximum_value_visits),
        maximum_retained_bytes=(body if maximum_retained_bytes is None
                                else maximum_retained_bytes),
        maximum_snapshot_count=count,
        planning_value_visits=0,
        prior_source_peak_bytes=13,
        original_phase_memory_bound=17,
    )


class ProjectionSnapshotContractTest(unittest.TestCase):
    def test_plan_snapshot_and_member_binding_are_numeric_only(self):
        fit, positive, failed, member, scope, shape = _fixture()
        snapshot = PhaseProjectionSnapshot(
            scope.scope_id, 0, fit, fit, positive, shape
        )
        self.assertEqual(snapshot.scope, "numeric_snapshot_only")
        self.assertEqual(snapshot.retained_byte_bound, 4096 + 64 * shape)
        self.assertEqual(snapshot.value_visit_bound, 4096 + 17 * shape)
        snapshot.validate_member(member)
        self.assertTrue(snapshot.projection.eligible)
        with self.assertRaises(ValueError):
            replace(snapshot, shape_node_count=shape + 1)
        changed_fit = replace(fit, residual_sum_px=fit.residual_sum_px + 1.0)
        wrong_member = replace(member, input_fit=changed_fit)
        with self.assertRaises(ValueError):
            snapshot.validate_member(wrong_member)
        changed_failure = replace(failed, reason="different typed failure")
        # Human-readable reason text is not a numeric identity or physical
        # authority. The complete scope binds the original failed record.
        snapshot.validate_member(replace(member, projection=changed_failure))
        with self.assertRaises(ValueError):
            snapshot.validate_member(replace(member, projection=replace(
                failed, retained_direct_constraint_rank=2)))

    def test_capture_commits_complete_snapshot_and_lookup(self):
        fit, positive, _failed, member, scope, shape = _fixture()
        plan = _plan(shape)
        capture = ProjectionSnapshotCapture(plan)
        capture.capture(0, fit, fit, positive)
        capture.commit_scope(scope)
        portfolio = capture.finish()
        self.assertEqual(portfolio.work.charged_value_visit_bound, 4096 + 17 * shape)
        self.assertEqual(portfolio.work.capture_record_count, 1)
        self.assertEqual(portfolio.work.retained_snapshot_count, 1)
        self.assertEqual(portfolio.lookup(scope.scope_id, 0), portfolio.snapshots[0])
        self.assertIsNone(portfolio.lookup(scope.scope_id, 1))
        self.assertIs(portfolio.snapshots[0].input_fit, fit)
        portfolio.snapshots[0].validate_member(member)

    def test_successful_snapshot_read_model_is_json_value_equivalent(self):
        fit, positive, _failed, _member_value, scope, shape = _fixture()
        snapshot = PhaseProjectionSnapshot(
            scope.scope_id, 0, fit, fit, positive, shape
        )
        encoded = typed_read_model(snapshot)
        self.assertEqual(json.loads(json.dumps(encoded)), encoded)
        self.assertEqual(encoded["scope"], "numeric_snapshot_only")
        self.assertEqual(encoded["shape_node_count"], shape)
        self.assertIn("projection", encoded)
        self.assertNotIn("output", encoded)
        self.assertNotIn("placement", encoded)

    def test_unadmitted_plan_does_not_construct_or_scan(self):
        fit, positive, _failed, _member_value, _scope_value, shape = _fixture()
        plan = replace(_plan(shape, maximum_value_visits=4095), planning_value_visits=4096)
        self.assertFalse(plan.admitted)
        capture = ProjectionSnapshotCapture(plan)
        with patch(
            "x5crop.detection.photo_geometry.template_projection_snapshots.frozen_equality_work_bound",
            side_effect=AssertionError("unadmitted capture must not scan"),
        ):
            capture.capture(0, fit, fit, positive)
        portfolio = capture.finish()
        self.assertTrue(portfolio.work.bound_exceeded)
        self.assertEqual(portfolio.snapshots, ())
        self.assertEqual(portfolio.work.charged_value_visit_bound, 0)
        self.assertEqual(portfolio.work.retained_byte_bound, 0)

    def test_forecast_bound_refusal_keeps_charge_and_no_prefix(self):
        fit, positive, _failed, _member_value, _scope_value, shape = _fixture()
        plan = _plan(shape, maximum_value_visits=4096 + 17 * (shape - 1))
        capture = ProjectionSnapshotCapture(plan)
        capture.capture(0, fit, fit, positive)
        work = capture.work
        self.assertTrue(work.bound_exceeded)
        self.assertEqual(work.capture_attempt_count, 1)
        self.assertEqual(work.capture_record_count, 0)
        self.assertEqual(work.retained_snapshot_count, 0)
        self.assertLessEqual(work.charged_value_visit_bound, plan.maximum_value_visits)
        self.assertEqual(capture.finish().snapshots, ())

    def test_memory_refusal_clears_prefix_but_preserves_peak_and_fees(self):
        fit, positive, _failed, _member_value, scope, shape = _fixture()
        body = 4096 + 64 * shape
        # The first snapshot fits.  The second scan can reserve its fixed
        # header, but its complete body is refused, leaving that header as the
        # conservative historical peak.
        plan = _plan(shape, maximum_value_visits=2 * (4096 + 17 * shape),
                     maximum_retained_bytes=2 * body - 1)
        capture = ProjectionSnapshotCapture(plan)
        capture.capture(0, fit, fit, positive)
        before = capture.work
        capture.commit_scope(scope)
        capture.capture(0, fit, fit, positive)
        after = capture.work
        self.assertTrue(after.bound_exceeded)
        self.assertEqual(after.retained_byte_bound, 0)
        self.assertEqual(after.retained_snapshot_count, 0)
        self.assertEqual(after.capture_record_count, 1)
        self.assertEqual(after.capture_attempt_count, 2)
        self.assertGreater(after.peak_retained_byte_bound, before.peak_retained_byte_bound)
        self.assertGreater(after.charged_value_visit_bound, before.charged_value_visit_bound)
        self.assertEqual(capture.finish().snapshots, ())

    def test_cleared_snapshot_peak_keeps_its_simultaneous_phase_parents(self):
        from x5crop.detection.photo_geometry.template_runtime_model import (
            TemplateMeasurementWorkReceipt, combined_measurement_peak, late_measurement_peak,
        )
        fit, positive, _failed, _member_value, scope, shape = _fixture()
        body = 4096 + 64 * shape
        plan = _plan(shape, maximum_value_visits=2 * (4096 + 17 * shape),
                     maximum_retained_bytes=2 * body - 1)
        capture = ProjectionSnapshotCapture(plan)
        capture.capture(0, fit, fit, positive)
        capture.commit_scope(scope)
        capture.capture(0, fit, fit, positive)
        portfolio = capture.finish()
        self.assertTrue(portfolio.work.bound_exceeded)
        self.assertEqual(portfolio.snapshots, ())
        self.assertEqual(late_measurement_peak((), None, projection_snapshot_work=portfolio.work), 0)
        peak = combined_measurement_peak((), None, projection_snapshot_work=portfolio.work)
        self.assertEqual(peak, plan.prior_source_peak_bytes + plan.original_phase_memory_bound
                         + portfolio.work.peak_retained_byte_bound)
        receipt = TemplateMeasurementWorkReceipt(0, 0, 0, peak, (),
                                                projection_snapshot_work=portfolio.work)
        self.assertEqual(receipt.peak_source_retained_bytes, 0)
        self.assertEqual(receipt.peak_source_value_visit_bound, portfolio.work.charged_value_visit_bound)

    def test_duplicate_scope_rows_do_not_refund_and_changed_state_is_rejected(self):
        fit, positive, _failed, _member_value, scope, shape = _fixture()
        plan = _plan(shape, count=2, maximum_value_visits=2 * (4096 + 17 * shape),
                     maximum_retained_bytes=2 * (4096 + 64 * shape))
        capture = ProjectionSnapshotCapture(plan)
        capture.capture(0, fit, fit, positive)
        capture.capture(0, fit, fit, positive)
        capture.commit_scope(scope)
        portfolio = capture.finish()
        self.assertEqual(len(portfolio.snapshots), 2)
        self.assertEqual(
            portfolio.work.retained_byte_bound,
            2 * (4096 + 64 * shape),
        )
        self.assertEqual(portfolio.lookup(scope.scope_id, 0), portfolio.snapshots[0])

        changed_fit = replace(fit, residual_sum_px=fit.residual_sum_px + 1.0)
        altered = ProjectionSnapshotCapture(plan)
        altered.capture(0, fit, fit, positive)
        altered.capture(0, fit, changed_fit, positive)
        altered.commit_scope(scope)
        with self.assertRaises(ValueError):
            altered.finish()

    def test_foreign_scope_member_and_role_removal_provenance_are_not_inferred(self):
        fit, positive, failed, member, scope, shape = _fixture()
        foreign_fit = replace(fit, residual_sum_px=fit.residual_sum_px + 2.0)
        foreign_member = _member(foreign_fit, failed)
        foreign_scope = _scope(
            foreign_fit,
            foreign_member,
            holder_span=FiniteInterval.exact(1.0),
        )
        capture = ProjectionSnapshotCapture(_plan(shape))
        capture.capture(0, fit, fit, positive)
        with self.assertRaises(ValueError):
            capture.commit_scope(foreign_scope)

        (
            partial_fit,
            partial_positive,
            partial_checked_fit,
            _partial_failed,
            partial_member,
            partial_scope,
            partial_shape,
        ) = (
            _partial_fixture()
        )
        partial_snapshot = PhaseProjectionSnapshot(
            partial_scope.scope_id,
            0,
            partial_fit,
            partial_checked_fit,
            partial_positive,
            partial_shape,
        )
        partial_snapshot.validate_member(partial_member)
        self.assertEqual(
            partial_snapshot.projection.projected_out_bindings,
            (PhaseCandidateProjectedBinding(0, ObservationId("sequence:0")),),
        )
        self.assertEqual(partial_snapshot.scope, "numeric_snapshot_only")


if __name__ == "__main__":
    unittest.main()
