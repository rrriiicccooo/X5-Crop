"""Order a measured, clipped exposure only when both layouts miss a real scene."""

from dataclasses import replace
from types import SimpleNamespace as Record
import unittest

from tools.tests.test_template_source_clipped_contract import _domain, _fit, _record
from x5crop.domain import Box, FiniteInterval, ObservationId
from x5crop.detection.photo_geometry.template_model import SeparatorRelation, SeparatorRelationKind
from x5crop.detection.photo_geometry.template_phase_model import (
    PhaseCandidateProjectionBasis, PhaseCandidateProjectionOutcome,
)
from x5crop.detection.photo_geometry.template_terminal_sequence import (
    TerminalSequenceReview, sequence_review_cost, terminal_sequence_review,
)


def _example(direction=1):
    phase = 120 if direction == 1 else 309
    original = _fit((0, 1, 2, 4), phase=phase, direction=direction)
    left, right = original.role_bindings[1:3]
    relation = SeparatorRelation(1, SeparatorRelationKind.NORMAL, FiniteInterval.exact(0), 0.,
        ObservationId("measured"), left.observation_id, right.observation_id, FiniteInterval.exact(20), 20.)
    projected = replace(original, adjacency_relations=(relation,))
    projection = replace(_record(original)[2], outcome=PhaseCandidateProjectionOutcome.DIRECT_SEPARATOR_REFIT,
                         basis=PhaseCandidateProjectionBasis.DIRECT_SEPARATOR_GAP)
    candidate = Record(record_ordinal=2, projected_fit=projected, input_fit=original, projection=projection,
        holder_admitted=False, padded_terminal_admission=None, input_residual_compatible=True,
        projected_residual_compatible=True, source_domain_admitted=True, phase_anchor_ceiling_satisfied=True,
        source_terminal_role_indices=(5,))
    def prior(offset):
        start = offset if direction == 1 else 429 - offset
        fit = _fit((3, 4), phase=start, direction=direction)
        return Record(holder_admitted=True, projected_fit=Record(
            role_bindings=(None, None, None, left, right, None),
            model_full_role_intervals_px=fit.model_full_role_intervals_px))
    scope = Record(scope_id="original", source_domain=_domain(430), template=original.template,
                   projection_evaluated=True, bound_exceeded=False, members=(prior(0), prior(1), candidate))
    boxes = tuple(Record(observation_id=ObservationId(f"scene:{row}:{column}"),
                         source_box=Box(x, y, x+3, y+3))
                  for row in (175, 295, 410) for column in (5, 21, 38)
                  for x, y in ((row if direction == 1 else 429 - row, column),))
    return scope, Record(lane_id=scope.source_domain.lane_id, observations=boxes)


def _review(scope, occupancy):
    return terminal_sequence_review(scope, (0, 1), (1, 48), occupancy)


class TerminalSequenceReviewTests(unittest.TestCase):
    def test_measured_separator_and_texture_in_every_region_work_in_both_directions(self):
        for direction in (1, -1):
            scope, occupancy = _example(direction)
            proof = _review(scope, occupancy)
            self.assertIsInstance(proof, TerminalSequenceReview)
            self.assertEqual(proof.original_records, (0, 1))
            self.assertEqual(proof.proposed_record, 2)
            self.assertEqual(len(set(proof.scene_parents)), 9)
            self.assertFalse(scope.members[2].holder_admitted)
            self.assertIsNone(terminal_sequence_review(scope, (0, 0), (1, 48), occupancy))

    def test_missing_scene_repeated_parent_or_earlier_content_keep_the_original_order(self):
        for i in range(9):
            scope, occupancy = _example()
            occupancy.observations = occupancy.observations[:i] + occupancy.observations[i+1:]
            self.assertIsNone(_review(scope, occupancy))
        scope, occupancy = _example()
        occupancy.observations[-1].observation_id = occupancy.observations[0].observation_id
        self.assertIsNone(_review(scope, occupancy))
        scope, occupancy = _example()
        occupancy.observations += (Record(observation_id=ObservationId("earlier"), source_box=Box(20, 5, 25, 10)),)
        self.assertIsNone(_review(scope, occupancy))

    def test_both_originals_must_miss_the_last_photo_and_share_the_exact_shifted_pair(self):
        for i in (0, 1):
            scope, occupancy = _example()
            old = scope.members[i].projected_fit
            old.model_full_role_intervals_px = (*old.model_full_role_intervals_px[:-1], FiniteInterval(340, 415))
            self.assertIsNone(_review(scope, occupancy))
            scope, occupancy = _example()
            old = scope.members[i].projected_fit
            old.role_bindings = old.role_bindings[::-1]
            self.assertIsNone(_review(scope, occupancy))

    def test_unmeasured_contact_unsupported_anchor_and_excess_work_do_not_choose_a_photo(self):
        scope, occupancy = _example()
        candidate = scope.members[2]
        candidate.projected_fit = candidate.input_fit
        self.assertIsNone(_review(scope, occupancy))
        scope, occupancy = _example()
        candidate = scope.members[2]
        candidate.phase_anchor_ceiling_satisfied = False
        self.assertIsNone(_review(scope, occupancy))
        scope, occupancy = _example()
        candidate = scope.members[2]
        weaker = _record(candidate.input_fit, intrinsic=(0, 2))[2]
        candidate.projection = replace(candidate.projection,
                                       input_direct_role_authority=weaker.input_direct_role_authority)
        self.assertIsNone(_review(scope, occupancy))
        self.assertEqual(sequence_review_cost(scope, 100000), (0, 0))
