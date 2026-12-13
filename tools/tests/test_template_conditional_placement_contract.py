"""Routing guards for per-hypothesis constraints, independent of eligibility."""

from dataclasses import replace
from itertools import product
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from tools.tests.template_runtime_test_support import prepared_template_lane
from tools.tests.template_test_support import phase_edge
from x5crop.detection.photo_geometry.detector import _placements
from x5crop.detection.photo_geometry.template_phase_model import (
    PhaseCandidateProjectionOutcome as Projection,
    PhaseFailureKind,
    PhaseFitStatus,
)
from x5crop.domain import EvidenceState, ObservationId, PositiveInterval


class ConditionalPlacementContractTest(unittest.TestCase):
    def setUp(self) -> None:
        base = prepared_template_lane()
        self.primary_authority = SimpleNamespace(state=EvidenceState.SUPPORTED)
        self.runner_authority = SimpleNamespace(state=EvidenceState.SUPPORTED)
        self.runner_direct = SimpleNamespace(state=EvidenceState.SUPPORTED)
        self.phase = SimpleNamespace(
            best=object(), runner_up=object(),
            status=PhaseFitStatus.AMBIGUOUS,
            failure_kind=PhaseFailureKind.DISCRETE_PHASE_AMBIGUOUS,
            global_lattice_authority=self.primary_authority,
            direct_role_binding_authority=SimpleNamespace(state=EvidenceState.SUPPORTED),
            best_phase_candidate_authority_projection=SimpleNamespace(outcome=Projection.UNCHANGED),
            runner_phase_candidate_authority_projection=SimpleNamespace(outcome=Projection.PROJECTED),
        )
        self.width = SimpleNamespace(
            state=EvidenceState.SUPPORTED,
            width_px=PositiveInterval(90.0, 110.0),
            matches_placement=Mock(return_value=False),
        )
        phase_input = replace(
            base.phase_input,
            observations=(phase_edge("primary-only:W", 100.0),),
            global_lattice_evidence=replace(
                base.phase_input.global_lattice_evidence,
                frame_width_observation_ids=(ObservationId("primary-only:W"),),
            ),
        )
        # Only orchestration is mocked; physical projection and identity guards
        # have separate real-model coverage in feasible_geometry_contract.
        self.prepared = SimpleNamespace(
            phase_competition=self.phase,
            cross_competition=SimpleNamespace(best=object(), runner_up=None, conditional_proposal=None),
            source_frame_width_authority=self.width,
            phase_input=phase_input,
        )

    def route(self):
        with patch(
            "x5crop.detection.photo_geometry.detector._compose",
            side_effect=lambda prepared, **kwargs: SimpleNamespace(
                placement_id=id(kwargs["sequence_fit"]), **kwargs,
            ),
        ) as compose, patch(
            "x5crop.detection.photo_geometry.detector.assess_direct_role_binding_authority",
            return_value=self.runner_direct,
        ) as direct, patch(
            "x5crop.detection.photo_geometry.detector.assess_global_lattice_authority",
            return_value=self.runner_authority,
        ) as lattice:
            result = _placements(self.prepared, source_geometry=object())
        self.assertEqual(compose.call_count, 2)
        self.assertIs(result[0].sequence_fit, self.phase.best)
        self.assertIs(result[1].sequence_fit, self.phase.runner_up)
        self.assertIsNone(result[2])
        return result[:2], direct, lattice

    def test_each_hypothesis_uses_own_authority_and_foreign_width_is_removed(self) -> None:
        result, direct, lattice = self.route()
        self.assertIs(result[0].global_lattice_authority, self.primary_authority)
        self.assertIs(result[1].global_lattice_authority, self.runner_authority)
        direct.assert_called_once_with(
            self.phase.runner_up, self.prepared.phase_input.observations,
            self.prepared.phase_input.separator_bands,
            self.prepared.phase_input.sequence_measurement_sets,
            outer_material_boundaries=self.prepared.phase_input.outer_material_boundaries,
            authorized_source_frame_width_px=None,
        )
        lattice.assert_called_once()
        self.assertIs(lattice.call_args.args[0], self.phase.runner_up)
        self.assertEqual(lattice.call_args.args[1].global_lattice_evidence.frame_width_observation_ids, ())
        self.assertIs(lattice.call_args.kwargs["direct_role_authority"], self.runner_direct)
        self.assertEqual(len(self.prepared.phase_input.global_lattice_evidence.frame_width_observation_ids), 1)
        self.assertEqual(self.phase.status, PhaseFitStatus.AMBIGUOUS)
        self.assertEqual(self.phase.failure_kind, PhaseFailureKind.DISCRETE_PHASE_AMBIGUOUS)

    def test_matching_width_keeps_exact_input_and_registered_rank(self) -> None:
        self.width.matches_placement.return_value = True
        _, direct, lattice = self.route()
        self.width.matches_placement.assert_called_once_with(self.phase.runner_up)
        self.assertIs(direct.call_args.kwargs["authorized_source_frame_width_px"], self.width.width_px)
        self.assertIs(lattice.call_args.args[1], self.prepared.phase_input)

    def test_topology_ambiguity_keeps_each_hypothesis_constraints(self) -> None:
        self.phase.failure_kind = PhaseFailureKind.ADJACENCY_TOPOLOGY_AMBIGUOUS
        result, direct, lattice = self.route()
        self.assertIs(result[0].global_lattice_authority, self.primary_authority)
        self.assertIs(result[1].global_lattice_authority, self.runner_authority)
        self.assertIsNone(direct.call_args.kwargs["authorized_source_frame_width_px"])
        self.assertEqual(lattice.call_args.args[1].global_lattice_evidence.frame_width_observation_ids, ())
        self.assertEqual(self.phase.status, PhaseFitStatus.AMBIGUOUS)
        self.assertEqual(self.phase.failure_kind, PhaseFailureKind.ADJACENCY_TOPOLOGY_AMBIGUOUS)

    def test_other_phase_failures_do_not_consume_conditional_constraints(self) -> None:
        for failure in PhaseFailureKind:
            if failure in {
                PhaseFailureKind.DISCRETE_PHASE_AMBIGUOUS,
                PhaseFailureKind.ADJACENCY_TOPOLOGY_AMBIGUOUS,
            }:
                continue
            with self.subTest(failure=failure):
                self.phase.failure_kind = failure
                result, direct, lattice = self.route()
                self.assertTrue(all(item.global_lattice_authority is None for item in result))
                direct.assert_not_called()
                lattice.assert_not_called()

    def test_projected_direct_lattice_refit_keeps_independent_constraints(self) -> None:
        self.phase.best_phase_candidate_authority_projection.outcome = Projection.DIRECT_LATTICE_REFIT
        self.phase.runner_phase_candidate_authority_projection.outcome = Projection.DIRECT_LATTICE_REFIT
        result, direct, lattice = self.route()
        self.assertIs(result[0].global_lattice_authority, self.primary_authority)
        self.assertIs(result[1].global_lattice_authority, self.runner_authority)
        self.assertIsNone(direct.call_args.kwargs["authorized_source_frame_width_px"])
        lattice.assert_called_once()

    def test_failed_projection_cannot_supply_conditional_constraints(self) -> None:
        failures = set(Projection) - {
            Projection.UNCHANGED, Projection.DIRECT_SEPARATOR_REFIT, Projection.DIRECT_LATTICE_REFIT,
            Projection.PROJECTED, Projection.CALIBRATED_NOMINAL_GRID,
        }
        for failure, outcome in product(
            (PhaseFailureKind.DISCRETE_PHASE_AMBIGUOUS,
             PhaseFailureKind.ADJACENCY_TOPOLOGY_AMBIGUOUS), failures,
        ):
            with self.subTest(failure=failure, outcome=outcome):
                self.phase.failure_kind = failure
                self.phase.best_phase_candidate_authority_projection.outcome = outcome
                self.phase.runner_phase_candidate_authority_projection.outcome = outcome
                result, direct, lattice = self.route()
                self.assertTrue(all(item.global_lattice_authority is None for item in result))
                direct.assert_not_called()
                lattice.assert_not_called()

    def test_unavailable_direct_or_lattice_keeps_unconstrained_hypothesis(self) -> None:
        self.phase.direct_role_binding_authority.state = EvidenceState.UNAVAILABLE
        self.runner_direct.state = EvidenceState.UNAVAILABLE
        result, direct, lattice = self.route()
        self.assertTrue(all(item.global_lattice_authority is None for item in result))
        direct.assert_called_once()
        lattice.assert_not_called()
        self.runner_direct.state = EvidenceState.SUPPORTED
        self.runner_authority.state = EvidenceState.UNAVAILABLE
        result, _, lattice = self.route()
        self.assertIsNone(result[1].global_lattice_authority)
        lattice.assert_called_once()

    def test_resolved_phase_keeps_existing_primary_only_sequence_behavior(self) -> None:
        self.phase.status = PhaseFitStatus.RESOLVED
        self.phase.failure_kind = None
        result, direct, lattice = self.route()
        self.assertIs(result[0].global_lattice_authority, self.primary_authority)
        self.assertIsNone(result[1].global_lattice_authority)
        direct.assert_not_called()
        lattice.assert_not_called()

    def test_unusable_phase_runner_preserves_existing_cross_alternative(self) -> None:
        self.phase.status = PhaseFitStatus.UNRESOLVED
        self.phase.failure_kind = PhaseFailureKind.FIXED_TEMPLATE_MISMATCH
        cross_runner = object()
        self.prepared.cross_competition.runner_up = cross_runner
        primary = SimpleNamespace(placement_id="primary")
        alternative = SimpleNamespace(placement_id="cross-alternative")
        for phase_placement in (None, primary):
            with self.subTest(phase_placement=phase_placement), patch(
                "x5crop.detection.photo_geometry.detector._compose",
                side_effect=(primary, phase_placement, alternative),
            ) as compose:
                result = _placements(self.prepared, source_geometry=object())
                self.assertEqual(result, (primary, alternative, None, None))
            self.assertEqual(compose.call_count, 3)
            self.assertIs(compose.call_args.kwargs["sequence_fit"], self.phase.best)
            self.assertIs(compose.call_args.kwargs["cross_fit"], cross_runner)
            self.assertIsNone(compose.call_args.kwargs["global_lattice_authority"])
            self.assertEqual(self.phase.status, PhaseFitStatus.UNRESOLVED)
            self.assertEqual(self.phase.failure_kind, PhaseFailureKind.FIXED_TEMPLATE_MISMATCH)

    def test_phase_and_cross_runners_survive_together_without_cross_product(self) -> None:
        self.phase.status = PhaseFitStatus.RESOLVED
        cross_runner = object()
        family = object()
        self.prepared.cross_competition.runner_up = cross_runner
        self.prepared.cross_competition.conditional_proposal = family
        with patch(
            "x5crop.detection.photo_geometry.detector._compose",
            side_effect=lambda prepared, **kwargs: SimpleNamespace(
                placement_id=(id(kwargs["sequence_fit"]), id(kwargs["cross_fit"])), **kwargs,
            ),
        ) as compose:
            best, runner, cross_proposal, conditional = _placements(self.prepared, source_geometry=object())
        self.assertEqual(compose.call_count, 4)
        self.assertIs(runner.sequence_fit, self.phase.runner_up)
        self.assertIs(runner.cross_fit, self.prepared.cross_competition.best)
        for proposal, cross in ((best, self.prepared.cross_competition.best),
                                (cross_proposal, cross_runner), (conditional, family)):
            self.assertIs(proposal.sequence_fit, self.phase.best)
            self.assertIs(proposal.cross_fit, cross)
            self.assertIs(proposal.global_lattice_authority, self.primary_authority)
        self.assertIsNone(runner.global_lattice_authority)

    def test_cross_proposal_deduplicates_existing_geometry_and_keeps_compose_failure(self) -> None:
        self.phase.status = PhaseFitStatus.UNRESOLVED
        self.prepared.cross_competition.runner_up = object()
        primary = SimpleNamespace(placement_id="primary")
        phase_runner = SimpleNamespace(placement_id="phase-runner")
        for cross_proposal in (None, primary, phase_runner):
            with self.subTest(cross_proposal=cross_proposal), patch(
                "x5crop.detection.photo_geometry.detector._compose",
                side_effect=(primary, phase_runner, cross_proposal),
            ) as compose:
                self.assertEqual(_placements(self.prepared, source_geometry=object()),
                                 (primary, phase_runner, None, None))
            self.assertEqual(compose.call_count, 3)
