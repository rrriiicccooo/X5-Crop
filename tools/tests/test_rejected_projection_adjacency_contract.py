from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace
import unittest

from tools.tests.test_template_adjacency_topology_contract import (
    _unbound_separator_case,
)
from tools.tests.template_test_support import (
    phase_sequence_measurement,
    unavailable_nominal_grid_prior,
)
from tools.tests.source_scale_fixture_support import shared_source_geometry
from x5crop.detection.photo_geometry.template_model import (
    TemplateSearchReceipt,
)
from x5crop.detection.photo_geometry.template_phase_membership import (
    PhaseCompetitionInputContext,
    PhaseCompetitionMember,
    build_phase_competition_scope,
)
from x5crop.detection.photo_geometry.template_phase_model import (
    PhaseCandidateAuthorityProjection,
    PhaseCandidateProjectionBasis,
    PhaseCandidateProjectionOutcome,
    PhaseFitStatus,
    TemplatePhaseInput,
)
from x5crop.detection.photo_geometry.template_phase_output import (
    PhaseMemberDisposition,
    PhaseMemberOutputGap,
    assess_phase_member_output,
)
from x5crop.detection.photo_geometry.template_projection_snapshots import (
    PhaseProjectionSnapshot,
    PhaseProjectionSnapshotPortfolio,
    ProjectionSnapshotPlan,
    ProjectionSnapshotWork,
)
from x5crop.detection.photo_geometry.template_member_numeric_work import (
    MemberNumericWork,
    frozen_equality_work_bound,
)
from x5crop.formats import FramePhysicalSpec
from x5crop.domain import EvidenceState, FiniteInterval, PositiveInterval


def _positive_projection(fit, direct):
    return PhaseCandidateAuthorityProjection(
        input_direct_role_authority=direct,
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
        reason="registered partner conflict",
    )


def _scope_and_member(
    fit,
    positive,
    failed,
    measurement,
    *,
    holder_span_px=FiniteInterval(0.0, 500.0),
):
    member = PhaseCompetitionMember(
        record_ordinal=0,
        input_fit=fit,
        projected_fit=None,
        projection=failed,
        input_residual_compatible=True,
        projected_residual_compatible=None,
        holder_admitted=True,
        source_terminal_role_indices=(),
        phase_anchor_ceiling_satisfied=True,
    )
    receipt = TemplateSearchReceipt(
        observation_count=4,
        role_count=len(fit.role_bindings),
        phase_lookup_count=1,
        role_binding_count=sum(binding is not None for binding in fit.role_bindings),
        adjacency_relation_evaluation_count=0,
        local_refinement_lookup_count=0,
        local_refinement_binding_count=0,
        phase_hypothesis_count=1,
        phase_offset_lookup_count=1,
        direct_observation_count=sum(binding is not None for binding in fit.role_bindings),
        inferred_role_count=len(fit.unbound_role_indices),
        candidate_direct_role_authority_evaluation_count=1,
        candidate_direct_role_authority_role_check_count=sum(
            binding is not None for binding in fit.role_bindings
        ),
        candidate_direct_role_projection_evaluation_count=1,
    )
    scope = build_phase_competition_scope(
        template=fit.template,
        phase_authority_px=None,
        holder_span_px=holder_span_px,
        source_domain=None,
        adjacency_relations=(),
        phase_anchor_authority_ceiling=None,
        projection_evaluated=True,
        bound_exceeded=False,
        receipt=receipt,
        members=(member,),
        input_context=PhaseCompetitionInputContext(
            scale_px_per_mm=None,
            sequence_measurement_query_ids=(measurement.query.query_id,),
            calibrated_nominal_grid_prior=unavailable_nominal_grid_prior(
                fit.template
            ),
            max_observations=512,
            contact_observation_ids=(),
            overlap_observation_ids=(),
        ),
    )
    return scope, member


def _snapshot_portfolio(
    scope,
    member,
    positive,
    checked_fit=None,
    *,
    snapshot_input_fit=None,
):
    snapshot_input_fit = (
        member.input_fit if snapshot_input_fit is None else snapshot_input_fit
    )
    checked_fit = member.input_fit if checked_fit is None else checked_fit
    shape = frozen_equality_work_bound(
        (snapshot_input_fit, checked_fit, positive), MemberNumericWork(10**9)
    )
    snapshot = PhaseProjectionSnapshot(
        scope.scope_id,
        member.record_ordinal,
        snapshot_input_fit,
        checked_fit,
        positive,
        shape,
    )
    plan = ProjectionSnapshotPlan(
        maximum_value_visits=snapshot.value_visit_bound,
        maximum_retained_bytes=snapshot.retained_byte_bound,
        maximum_snapshot_count=1,
        planning_value_visits=0,
        prior_source_peak_bytes=0,
        original_phase_memory_bound=0,
    )
    work = ProjectionSnapshotWork(
        plan=plan,
        charged_value_visit_bound=snapshot.value_visit_bound,
        peak_retained_byte_bound=snapshot.retained_byte_bound,
        retained_byte_bound=snapshot.retained_byte_bound,
        capture_attempt_count=1,
        capture_record_count=1,
        retained_snapshot_count=1,
        scope_commit_count=1,
        bound_exceeded=False,
    )
    return PhaseProjectionSnapshotPortfolio(plan, (snapshot,), work)


def _lane_fixture(*, partner=None, complete=True, with_snapshot=True):
    fit, edges, band, _coverage, direct = _unbound_separator_case(
        partner=partner
    )
    measurement = phase_sequence_measurement(
        "rejected-projection-adjacency",
        FiniteInterval(0.0, 600.0),
        complete=complete,
    )
    phase_input = TemplatePhaseInput(
        observations=edges,
        separator_bands=(band,),
        template=fit.template,
        calibrated_nominal_grid_prior=unavailable_nominal_grid_prior(fit.template),
        scale_px_per_mm=None,
        holder_span_px=FiniteInterval(0.0, 500.0),
        phase_authority_px=None,
        sequence_measurement_sets=(measurement,),
    )
    positive = _positive_projection(fit, direct)
    failed = _failed_projection(positive)
    scope, member = _scope_and_member(fit, positive, failed, measurement)
    source = shared_source_geometry(
        FramePhysicalSpec(36.0, 24.0, 2.0),
        width_scale_px_per_mm=PositiveInterval.exact(10.0),
        height_scale_px_per_mm=PositiveInterval.exact(10.0),
    )
    lane = SimpleNamespace(
        phase_competition=SimpleNamespace(
            status=PhaseFitStatus.UNRESOLVED,
            competition_scopes=(scope,),
            registered_direct_observation_ids=tuple(
                binding.observation_id
                for binding in fit.role_bindings
                if binding is not None
            ),
        ),
        phase_input=phase_input,
        source_scan_geometry=source,
        coarse_support=SimpleNamespace(enclosing_side_facts=()),
        lane=SimpleNamespace(
            scan_canvas=SimpleNamespace(axis_scales=source.scale_authority)
        ),
    )
    if with_snapshot:
        lane.phase_projection_snapshots = _snapshot_portfolio(
            scope, member, positive
        )
    return lane, scope, member, positive, fit


class RejectedProjectionAdjacencyContractTest(unittest.TestCase):
    def test_matching_snapshot_replays_real_adjacency_contradiction_only(self):
        lane, scope, member, _positive, _fit = _lane_fixture()
        proof = assess_phase_member_output(
            lane,
            scope,
            member,
            available_work_units=10**9,
            maximum_photo_support_temporary_bytes=10**9,
        )

        self.assertEqual(proof.disposition, PhaseMemberDisposition.PHYSICALLY_REFUTED)
        self.assertIsNotNone(proof.physical_refutation)
        self.assertIn(PhaseMemberOutputGap.PROJECTION_FAILED, proof.gaps)
        self.assertIn(
            PhaseMemberOutputGap.NATIVE_ADJACENCY_CONTRADICTED,
            proof.gaps,
        )
        self.assertIsNotNone(proof.adjacency)
        self.assertEqual(proof.adjacency.state, EvidenceState.CONTRADICTED)
        self.assertIsNotNone(proof.projection_snapshot)
        self.assertEqual(proof.output_footprints, ())
        self.assertIsNone(proof.placement)

    def test_without_snapshot_or_complete_physical_evidence_member_stays_unresolved(self):
        for kwargs in (
            {"with_snapshot": False},
            {"partner": 225.0},
            {"complete": False},
        ):
            with self.subTest(kwargs=kwargs):
                lane, scope, member, _positive, _fit = _lane_fixture(**kwargs)
                proof = assess_phase_member_output(
                    lane,
                    scope,
                    member,
                    available_work_units=10**9,
                    maximum_photo_support_temporary_bytes=10**9,
                )
                self.assertEqual(proof.disposition, PhaseMemberDisposition.UNRESOLVED)
                self.assertIsNone(proof.physical_refutation)
                self.assertEqual(proof.output_footprints, ())
                self.assertIsNone(proof.placement)
                if not kwargs.get("with_snapshot", True):
                    self.assertIsNone(proof.adjacency)

    def test_foreign_scope_member_or_projection_cannot_borrow_snapshot_refutation(self):
        lane, scope, member, positive, fit = _lane_fixture()

        foreign_scope, _foreign_member = _scope_and_member(
            fit,
            positive,
            _failed_projection(positive),
            lane.phase_input.sequence_measurement_sets[0],
            holder_span_px=FiniteInterval(0.0, 499.0),
        )
        lane.phase_projection_snapshots = _snapshot_portfolio(
            foreign_scope, member, positive
        )
        proof = assess_phase_member_output(
            lane,
            scope,
            member,
            available_work_units=10**9,
            maximum_photo_support_temporary_bytes=10**9,
        )
        self.assertEqual(proof.disposition, PhaseMemberDisposition.UNRESOLVED)
        self.assertIsNone(proof.physical_refutation)
        self.assertIsNone(proof.adjacency)

        foreign_fit = replace(fit, residual_sum_px=fit.residual_sum_px + 1.0)
        foreign_snapshot = _snapshot_portfolio(
            scope,
            member,
            positive,
            checked_fit=foreign_fit,
            snapshot_input_fit=foreign_fit,
        )
        lane.phase_projection_snapshots = foreign_snapshot
        with self.assertRaises(ValueError):
            assess_phase_member_output(
                lane,
                scope,
                member,
                available_work_units=10**9,
                maximum_photo_support_temporary_bytes=10**9,
            )

        foreign_projection = replace(
            positive,
            retained_direct_constraint_rank=2,
        )
        lane.phase_projection_snapshots = _snapshot_portfolio(
            scope,
            member,
            foreign_projection,
        )
        with self.assertRaises(ValueError):
            assess_phase_member_output(
                lane,
                scope,
                member,
                available_work_units=10**9,
                maximum_photo_support_temporary_bytes=10**9,
            )


if __name__ == "__main__":
    unittest.main()
