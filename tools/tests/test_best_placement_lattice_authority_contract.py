"""All best-placement consumers retain the same conditional permissions."""

from types import SimpleNamespace
import unittest

from tools.tests.test_lattice_photo_frame_collection_replay_contract import _case
from x5crop.domain import EvidenceState
from x5crop.detection.photo_geometry.template_phase_model import (
    PhaseCandidateProjectionOutcome, PhaseFailureKind, PhaseFitStatus,
    best_placement_lattice_authority,
)


class BestPlacementLatticeAuthorityContractTest(unittest.TestCase):
    def setUp(self):
        self.phase = _case().prepared.phase_competition
        self.phase.failure_kind = PhaseFailureKind.DISCRETE_PHASE_AMBIGUOUS
        self.phase.best_phase_candidate_authority_projection = SimpleNamespace(
            outcome=PhaseCandidateProjectionOutcome.UNCHANGED)

    def test_resolved_best_keeps_original_authority(self):
        self.assertIs(best_placement_lattice_authority(self.phase), self.phase.global_lattice_authority)

    def test_ambiguous_best_needs_its_own_legal_projection_and_direct_authority(self):
        self.phase.status = PhaseFitStatus.AMBIGUOUS
        self.assertIs(best_placement_lattice_authority(self.phase), self.phase.global_lattice_authority)
        self.phase.direct_role_binding_authority = SimpleNamespace(state=EvidenceState.CONTRADICTED)
        self.assertIsNone(best_placement_lattice_authority(self.phase))

    def test_failed_projection_cannot_borrow_supported_lane_lattice(self):
        self.phase.status = PhaseFitStatus.AMBIGUOUS
        self.phase.best_phase_candidate_authority_projection = SimpleNamespace(
            outcome=PhaseCandidateProjectionOutcome.DIRECT_ROLE_CONTRADICTION)
        self.assertEqual(self.phase.global_lattice_authority.state, EvidenceState.SUPPORTED)
        self.assertIsNone(best_placement_lattice_authority(self.phase))

    def test_unresolved_and_bounded_contexts_do_not_receive_lattice(self):
        for status in (PhaseFitStatus.UNRESOLVED, PhaseFitStatus.BOUND_EXCEEDED):
            with self.subTest(status=status):
                self.phase.status = status
                self.assertIsNone(best_placement_lattice_authority(self.phase))


if __name__ == '__main__':
    unittest.main()
