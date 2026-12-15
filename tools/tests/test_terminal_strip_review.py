"""A clipped scan end can recover a Review proposal, never a winner."""

from dataclasses import dataclass, replace
from types import SimpleNamespace as Record
import unittest

from tools.tests.test_template_source_clipped_contract import _domain, _fit, _record
from x5crop.domain import FiniteInterval
from x5crop.detection.photo_geometry.native_connected_divider_ordinals import terminal_strip_spans
from x5crop.detection.photo_geometry.native_ordinal_role_evidence import NativeOrdinalRoleEvidence
from x5crop.detection.photo_geometry.template_model import TemplateSearchReceipt
from x5crop.detection.photo_geometry.template_phase import _retain_clipped_grid_for_review
from x5crop.detection.photo_geometry.template_phase_model import (
    PhaseFailureKind, PhaseFitStatus, PhaseRetainedProposalBasis,
)
from x5crop.detection.photo_geometry.template_source_clipped import clipped_grid_review


def _scope(direction=1):
    phase = -50 if direction == 1 else 399
    original = _fit((1, 2, 3, 5), direction=direction, phase=phase)
    projected = _fit((1, 2, 5), direction=direction, phase=phase)
    projection = _record(original, output=projected, supported=(1, 2, 5))[2]
    fit = Record(template=original.template, role_bindings=projected.role_bindings,
        model_role_positions_px=projected.model_role_positions_px, adjacency_relations=(),
        model_full_role_intervals_px=projected.model_full_role_intervals_px,
        unbound_role_indices=projected.unbound_role_indices, calibrated_nominal_grid_fit_state=True)
    bounds = ((-.5, 60), (65, 177), (182, 349.5))
    if direction == -1:
        bounds = tuple((349 - b, 349 - a) for a, b in reversed(bounds))
    parts = tuple(Record(source_normal_extent_px=FiniteInterval(a, b)) for a, b in bounds)
    spans = ((55, 68), (174, 184)) if direction == 1 else ((165, 175), (281, 294))
    roles = NativeOrdinalRoleEvidence(direction, parts, (), (), (), terminal_strip_spans=spans)
    domain = replace(_domain(), native_ordinal_roles=roles)
    member = Record(input_fit=original, projected_fit=fit, projection=projection, holder_admitted=False,
        source_terminal_role_indices=(0,), input_residual_compatible=True, projected_residual_compatible=True,
        phase_anchor_ceiling_satisfied=True, source_domain_admitted=True, padded_terminal_admission=None)
    return Record(template=fit.template, source_domain=domain, bound_exceeded=False, projection_evaluated=True,
                  holder_span_px=FiniteInterval(0, 349), members=(member,), scope_id="original")


@dataclass(frozen=True)
class _FailedPhase:
    best: object
    best_phase_candidate_authority_projection: object
    receipt: TemplateSearchReceipt
    competition_scopes: tuple
    current_competition_scope_id: str = "original"
    runner_up: object = None
    runner_phase_candidate_authority_projection: object = None
    retained_proposal_basis: object = None
    status: PhaseFitStatus = PhaseFitStatus.UNRESOLVED
    failure_kind: PhaseFailureKind = PhaseFailureKind.NOMINAL_GRID_PHASE_ANCHOR_UNAVAILABLE
    winner_basis: object = None


class TerminalStripReviewTests(unittest.TestCase):
    def test_review_preserves_failed_placement_and_never_establishes_a_winner(self):
        scope = _scope()
        old = _FailedPhase(object(), Record(eligible=False),
                           TemplateSearchReceipt(7, 6, 0, 0, 0, 0, 0, 0, 0, 4, 2), (scope,))
        phase = _retain_clipped_grid_for_review(old)
        self.assertIs(phase.best, scope.members[0].projected_fit)
        self.assertIs(phase.runner_up, old.best)
        self.assertIs(phase.runner_phase_candidate_authority_projection, old.best_phase_candidate_authority_projection)
        self.assertIs(phase.retained_proposal_basis,
                      PhaseRetainedProposalBasis.CALIBRATED_NOMINAL_GRID_AT_CLIPPED_TERMINAL)
        self.assertIs(phase.failure_kind, old.failure_kind)
        self.assertIs(phase.status, PhaseFitStatus.UNRESOLVED)
        self.assertIsNone(phase.winner_basis)
        self.assertIs(phase.competition_scopes, old.competition_scopes)
        self.assertGreater(phase.receipt.terminal_review_work_bound, 0)
        self.assertIs(_retain_clipped_grid_for_review(phase), phase)
        for other in (replace(old, runner_up=object()), replace(old, status=PhaseFitStatus.RESOLVED),
                      replace(old, best_phase_candidate_authority_projection=Record(eligible=True))):
            self.assertIs(_retain_clipped_grid_for_review(other), other)

    def test_closed_runs_need_every_divider_and_compatible_interior_width(self):
        template = Record(frame_width_px=FiniteInterval(98, 102), gap_prior_px=FiniteInterval(5, 15),
                          pitch_px=FiniteInterval(108, 118), count=3)
        spans = ((50, 60), (161, 175))
        self.assertEqual(terminal_strip_spans(spans, template, 300), spans)
        self.assertEqual(terminal_strip_spans(spans + ((252, 290),), template, 300), spans)
        for runs in (spans[:1], spans[::-1], spans + ((200, 210),), ((0, 10), spans[1]),
                     (spans[0], (118, 132)), (spans[0], (210, 225)), (spans[0], (293, 300)),
                     (spans[0], (90, 130), spans[1])):
            self.assertFalse(terminal_strip_spans(runs, template, 300))
        self.assertFalse(terminal_strip_spans(((100, 110), (220, 230)), template, 350))

    def test_both_directions_need_one_short_source_terminal_and_an_intrinsic_inner_edge(self):
        for direction in (1, -1):
            scope = _scope(direction)
            member, work, peak = clipped_grid_review(scope)
            self.assertIs(member, scope.members[0])
            self.assertGreater(min(work, peak), 0)
            index = 0 if direction > 0 else -1
            part = scope.source_domain.native_ordinal_roles.compartments[index]
            part.source_normal_extent_px = FiniteInterval(-.5, 99.5) if direction > 0 else FiniteInterval(249.5, 349.5)
            self.assertIsNone(clipped_grid_review(scope)[0])
            scope = _scope(direction)
            member = scope.members[0]
            member.projection = _record(member.input_fit, supported=(1, 2, 5), intrinsic=(2, 5))[2]
            self.assertIsNone(clipped_grid_review(scope)[0])

    def test_no_relaxed_ceiling_residual_source_or_work_limit(self):
        for key in ("phase_anchor_ceiling_satisfied", "source_domain_admitted", "input_residual_compatible",
                    "projected_residual_compatible", "holder_admitted"):
            scope = _scope()
            setattr(scope.members[0], key, key == "holder_admitted")
            self.assertIsNone(clipped_grid_review(scope)[0])
        scope = _scope()
        scope.members *= 1000
        self.assertEqual(clipped_grid_review(scope), (None, 0, 0))

    def test_disagreement_is_unresolved_and_repeated_records_are_not_votes(self):
        scope = _scope()
        other = _scope().members[0]
        # Identical placement can come from several different inputs.
        scope.members = (*scope.members, other)
        self.assertIs(clipped_grid_review(scope)[0], scope.members[0])
        other.projected_fit.model_role_positions_px = (-50, 50, 71, 171, 190, 290)
        self.assertIsNone(clipped_grid_review(scope)[0])
        other.projected_fit.model_role_positions_px = (-50, 50, 59, 159, 190, 290)
        scope.members = (other,)
        self.assertIsNone(clipped_grid_review(scope)[0])
