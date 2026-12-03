"""Normal adjacency rows must be jointly ordered before numerical fitting."""

from dataclasses import replace
import math
import unittest

from tools.tests.template_test_support import phase_edge, phase_template
from x5crop.domain import FiniteInterval, ObservationId
from x5crop.detection.photo_geometry.model import BoundaryRole
from x5crop.detection.photo_geometry.template_model import OverlapRelation
from x5crop.detection.photo_geometry.template_phase_fitting import (
    _consistent_normal_adjacency_matches, _match_roles,
)
from x5crop.detection.photo_geometry.template_phase_observations import _facts


def _matches(end_interval=FiniteInterval(100.0, 102.0),
             start_interval=FiniteInterval(90.0, 92.0)):
    def measured(name, coordinate):
        return replace(phase_edge(name, coordinate), canonical_direction_degrees=0.0,
                       fit_direction_interval_degrees=FiniteInterval.exact(0.0),
                       full_direction_interval_degrees=FiniteInterval.exact(0.0))
    observations = (
        measured('outer', 0.0),
        replace(measured('end', end_interval.center),
                fit_position_interval_px=FiniteInterval.exact(end_interval.center),
                full_position_interval_px=end_interval),
        replace(measured('start', start_interval.center),
                fit_position_interval_px=FiniteInterval.exact(start_interval.center),
                full_position_interval_px=start_interval),
    )
    by_id = {fact.observation_id: fact for fact in _facts(observations)}
    roles = phase_template(2).roles
    return tuple((roles[i], by_id[ObservationId(name)])
                 for i, name in enumerate(('outer', 'end', 'start')))


class PhaseOptionalAdjacencyConsistencyContractTest(unittest.TestCase):
    def filter(self, matches, *, required=None, relations=(), direction=1):
        return _consistent_normal_adjacency_matches(matches,
            required_by_role={} if required is None else required,
            relations=relations, direction=direction)

    def test_conflicting_optional_pair_yields_neither_role_without_removing_other_rows(self):
        matches = _matches()
        self.assertEqual(self.filter(matches), matches[:1])
        self.assertEqual(matches[1][1].observation_id, ObservationId('end'))
        self.assertEqual(matches[2][1].observation_id, ObservationId('start'))

    def test_required_endpoint_is_not_removed_to_keep_an_optional_conflict(self):
        matches = _matches()
        for index in (1, 2):
            with self.subTest(index=index):
                required = {index: matches[index][1].observation_id}
                self.assertEqual(self.filter(matches, required=required), (matches[0], matches[index]))

    def test_incompatible_required_pair_rejects_only_this_normal_seed(self):
        matches = _matches()
        required = {i: matches[i][1].observation_id for i in (1, 2)}
        self.assertEqual(self.filter(matches, required=required), ())

    def test_full_ranges_take_precedence_over_reversed_representative_positions(self):
        matches = _matches(FiniteInterval(99.0, 103.0), FiniteInterval(90.0, 105.0))
        self.assertLess(matches[2][1].coordinate_px, matches[1][1].coordinate_px)
        self.assertIs(self.filter(matches), matches)

    def test_positive_and_zero_possible_gaps_are_not_rejected_by_nominal_gap(self):
        for interval in (FiniteInterval(103.0, 105.0), FiniteInterval(102.0, 102.0),
                         FiniteInterval(500.0, 502.0)):
            with self.subTest(interval=interval):
                matches = _matches(start_interval=interval)
                self.assertIs(self.filter(matches), matches)

    def test_reverse_source_direction_uses_the_same_ordering_rule(self):
        matches = _matches(FiniteInterval(-102.0, -100.0), FiniteInterval(-92.0, -90.0))
        self.assertEqual(self.filter(matches, direction=-1), matches[:1])

    def test_explicit_overlap_is_preserved(self):
        matches = _matches()
        end, start = (matches[i][1].observation_id for i in (1, 2))
        overlap = OverlapRelation(relation_ordinal=1,
            overlap_observation_id=ObservationId('overlap'),
            end_edge_observation_id=end, next_start_edge_observation_id=start,
            signed_gap_interval_px=FiniteInterval(-12.0, -8.0), canonical_signed_gap_px=-10.0,
            delta_interval_px=FiniteInterval(-32.0, -28.0), canonical_delta_px=-30.0,
            supporting_observation_ids=(end, start))
        self.assertIs(self.filter(matches, relations=(overlap,)), matches)

    def test_shared_contact_coordinate_is_preserved(self):
        matches = _matches()
        same = (matches[0], matches[1], (matches[2][0], matches[1][1]))
        self.assertIs(self.filter(same), same)

    def test_unknown_or_different_reference_does_not_establish_a_reversed_gap(self):
        matches = _matches(FiniteInterval(105.8, 106.2), FiniteInterval(104.8, 105.2))
        # E(t)=100+0.06t and S(t)=105+0.06t have a positive gap at every common t.
        # Their stored intercepts must not be compared at references 100 and 0.
        angle = math.degrees(math.atan(0.06))
        end = replace(matches[1][1], line_evidence=replace(matches[1][1].line_evidence,
            reference_trace_px=100.0, fit_direction_interval_degrees=FiniteInterval.exact(angle)))
        start = replace(matches[2][1], line_evidence=replace(matches[2][1].line_evidence,
            reference_trace_px=0.0, fit_direction_interval_degrees=FiniteInterval.exact(angle)))
        mixed = (matches[0], (matches[1][0], end), (matches[2][0], start))
        self.assertIs(self.filter(mixed), mixed)
        unknown = (matches[0], (matches[1][0], replace(end, line_evidence=None)), (matches[2][0], start))
        self.assertIs(self.filter(unknown), unknown)

    def test_near_zero_uses_existing_physical_numeric_boundary(self):
        for upper in (100.0, 100.0 - 0.5e-7):
            with self.subTest(upper=upper):
                matches = _matches(start_interval=FiniteInterval(99.0, upper))
                self.assertIs(self.filter(matches), matches)

    def test_matching_cannot_feed_a_reversed_normal_pair_to_the_fit(self):
        base = phase_template(2)
        spec = replace(base, frame_width_px=3000.0, pitch_px=3200.0, nominal_gap_px=200.0,
                       phase_lattice_authority=replace(base.phase_lattice_authority, period_px=3200.0))
        observations = (
            replace(phase_edge('start', 3080.0), qualified_anchor_roles=(BoundaryRole.START,),
                    canonical_direction_degrees=0.0, fit_direction_interval_degrees=FiniteInterval.exact(0.0),
                    full_direction_interval_degrees=FiniteInterval.exact(0.0)),
            replace(phase_edge('end', 3100.0), qualified_anchor_roles=(BoundaryRole.END,),
                    canonical_direction_degrees=0.0, fit_direction_interval_degrees=FiniteInterval.exact(0.0),
                    full_direction_interval_degrees=FiniteInterval.exact(0.0)),
        )
        facts = _facts(observations)
        args = dict(phase=0.0, width=3000.0, pitch=3200.0, direction=1, prefixes=(0.0, 0.0),
                    frame_width=spec.frame_width_px, fit_residual_limit_px=None)
        self.assertEqual(_match_roles(facts, spec.roles, (), **args), ())
        kept = _match_roles(facts, spec.roles, (), **args,
                            required_bindings=((1, ObservationId('end')),))
        self.assertEqual(tuple((r.role_index, a.observation_id) for r, a in kept),
                         ((1, ObservationId('end')),))


if __name__ == '__main__':
    unittest.main()
