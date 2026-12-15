"""Signed gaps can order registered Review proposals, never authorize output."""

from dataclasses import replace
from types import SimpleNamespace as Record
import unittest

from x5crop.domain import FiniteInterval as Interval, ObservationId
from x5crop.detection.photo_geometry.model import BoundaryRole
from x5crop.detection.photo_geometry.template_contact_gap_review import (
    contact_gap_review, matches_gap_review,
)
from x5crop.detection.photo_geometry.template_model import (
    ContactRelation, SeparatorRelation, SeparatorRelationKind, SequenceBindingUse,
)
from x5crop.detection.photo_geometry.template_phase_model import (
    PhaseCandidateProjectionOutcome as Outcome, best_placement_lattice_authority,
)


def _fixture(sign=1):
    traces = tuple(range(9))
    query = Record(lane_id="lane", trace_positions_px=traces)
    template = Record(count=4, direction=sign, frame_width_px=Interval(95, 105), pitch_px=Interval(115, 125),
                      gap_prior_px=Interval(0, 30))
    ids = tuple(ObservationId(f"edge:{i}") for i in range(8))
    raw = []
    edges = []
    for i, key in enumerate(ids):
        coordinate = 500 + sign * (120 * (i // 2) + 100 * (i % 2))
        polarity = sign * (-1 if i % 2 else 1)
        position = Interval(coordinate - 1, coordinate + 1)
        points = []
        for ray in traces:
            identity = ObservationId(f"raw:{i}:{ray}")
            points.append(identity)
            raw.append(Record(transition_id=identity, trace_coordinate_px=ray, query_id="query",
                              canonical_coordinate_px=coordinate, physical_position_interval_px=position,
                              gradient_z=8, tone_z=9, polarity=polarity,
                              left_tone_mean=40 - 20 * polarity, right_tone_mean=40 + 20 * polarity))
        if i != 3:
            edges.append(Record(observation_id=key, effective_full_position_interval_px=position,
                                transition_ids=tuple(points), polarity=polarity,
                                qualified_anchor_roles=(BoundaryRole.END if i % 2 else BoundaryRole.START,)))

    def fit(keys, relations, calibrated=False):
        bindings = tuple(Record(observation_id=k, use=SequenceBindingUse.PHASE_ANCHOR,
                                correlated_binding_group_ids=()) if k else None for k in keys)
        return Record(binding_observation_ids=keys, role_bindings=bindings, adjacency_relations=relations,
                      calibrated_nominal_grid_fit_state=True if calibrated else None)

    def claim(i):
        key = ids[2*i]
        return ContactRelation(i, ObservationId(f"contact:{i}"), key, key, Interval.exact(-20), -20., (key,))

    measured = SeparatorRelation(3, SeparatorRelationKind.NORMAL, Interval.exact(0), 0.,
                                 ObservationId("separator"), ids[5], ids[6], Interval.exact(20), 20.)
    old = fit((None, ids[2], ids[2], None, *ids[4:]), (claim(1),))
    other = fit((*ids[:3], ids[4], *ids[4:]), (claim(2),))
    base = fit((*ids[:3], None, *ids[4:]), ())
    projected = fit((None, ids[1], None, None, *ids[4:]), (measured,), True)

    def member(i, original, final, outcome):
        return Record(record_ordinal=i, input_fit=original, projected_fit=final, holder_admitted=True,
                      source_domain_admitted=True, input_residual_compatible=True, projected_residual_compatible=True,
                      phase_anchor_ceiling_satisfied=True, source_terminal_role_indices=(),
                      projection=Record(eligible=final is not None, outcome=outcome))
    scope = Record(scope_id="one", template=template, projection_evaluated=True, bound_exceeded=False,
                   source_domain=Record(lane_id="lane"),
                   members=(member(0, old, old, Outcome.UNCHANGED),
                            member(1, other, None, Outcome.REFIT_UNAVAILABLE),
                            member(2, base, projected, Outcome.CALIBRATED_NOMINAL_GRID)))
    view = Record(query=query, coverage=Record(complete=True), transitions=tuple(raw))
    return scope, old, other, edges, (view,)


class ContactGapReviewTests(unittest.TestCase):
    def test_signed_pairs_replay_in_both_directions_and_carry_no_lattice_authority(self):
        for sign in (1, -1):
            fixture = _fixture(sign)
            scope, old, _, _, _ = fixture
            proof, work, peak = contact_gap_review(*fixture)
            self.assertGreater(min(work, peak), 0)
            self.assertEqual((proof.original_records, proof.proposed_record), ((0, 1), 2))
            self.assertEqual(len(proof.first_pairs), 9)
            self.assertEqual(len(proof.second_pairs), 9)
            self.assertTrue(matches_gap_review(scope, proof, scope.members[2].projected_fit, old))
            self.assertFalse(matches_gap_review(scope, proof, old, scope.members[2].projected_fit))
            self.assertIsNone(best_placement_lattice_authority(Record(contact_gap_review=proof)))
            with self.assertRaises(ValueError):
                replace(proof, second_pairs=proof.first_pairs)
            with self.assertRaises(ValueError):
                replace(proof, proposed_record=0)

    def test_single_face_unsigned_peak_touching_domains_and_wrong_source_are_not_gaps(self):
        for field, value in (("tone_z", 0), ("polarity", 1), ("gradient_z", 0),
                             ("right_tone_mean", 65), ("query_id", "foreign"),
                             ("physical_position_interval_px", Interval(719, 739))):
            fixture = _fixture()
            for point in fixture[-1][0].transitions:
                if point.canonical_coordinate_px == 720:
                    setattr(point, field, value)
            proof, work, _ = contact_gap_review(*fixture)
            self.assertIsNone(proof)
            self.assertGreater(work, 0)

    def test_one_sided_or_duplicate_rays_cannot_supply_the_missing_face(self):
        for excluded in ((0, 1, 2), (6, 7, 8), (1, 3, 4, 5, 7)):
            fixture = _fixture()
            view = fixture[-1][0]
            view.transitions += tuple(Record(**{**vars(p), "transition_id": ObservationId(f"extra:{p.trace_coordinate_px}")})
                                      for p in view.transitions if p.canonical_coordinate_px == 720
                                      and p.trace_coordinate_px in excluded)
            self.assertIsNone(contact_gap_review(*fixture)[0])

    def test_width_pitch_membership_and_measurement_limits_are_independent(self):
        fixture = _fixture()
        scope, _, _, edges, views = fixture
        edges[-1].effective_full_position_interval_px = Interval(990, 993)
        self.assertIsNone(contact_gap_review(*fixture)[0])
        for key in ("holder_admitted", "phase_anchor_ceiling_satisfied", "source_domain_admitted",
                    "projected_residual_compatible", "input_residual_compatible"):
            fixture = _fixture()
            setattr(fixture[0].members[2], key, False)
            self.assertIsNone(contact_gap_review(*fixture)[0])
        fixture = _fixture()
        fixture[0].members += (fixture[0].members[2],)
        self.assertIsNone(contact_gap_review(*fixture)[0])
        views[0].transitions *= 250
        self.assertEqual(contact_gap_review(scope, fixture[1], fixture[2], edges, views), (None, 0, 0))

    def test_measured_remaining_gap_and_exact_original_roles_are_required(self):
        fixture = _fixture()
        fixture[0].members[2].projected_fit.adjacency_relations = ()
        self.assertIsNone(contact_gap_review(*fixture)[0])
        fixture = _fixture()
        member = fixture[0].members[2]
        member.input_fit.binding_observation_ids = member.projected_fit.binding_observation_ids
        self.assertIsNone(contact_gap_review(*fixture)[0])
        fixture = _fixture()
        fixture[-1][0].coverage.complete = False
        self.assertIsNone(contact_gap_review(*fixture)[0])
