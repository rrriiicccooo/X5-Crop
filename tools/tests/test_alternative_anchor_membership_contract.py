"""Whole-atom alternative anchors preserve every maximal raw interpretation."""

from dataclasses import replace
import itertools
import math
import random
import unittest
from unittest.mock import patch

from scipy.optimize import linprog

from tools.tests.cross_fixture_support import _problem
from x5crop.domain import FiniteInterval, ObservationId
from x5crop.detection.photo_geometry.model import BoundaryRole
from x5crop.detection.photo_geometry import template_family_membership as owner
from x5crop.detection.photo_geometry.template_family_membership import (
    MembershipAnchorPolicy, MembershipAtom, MembershipState, MembershipTransition,
    enumerate_membership_scope, new_membership_groups,
)


def _star_problem():
    shared = (ObservationId('shared:left'), ObservationId('shared:right'))
    alternatives = tuple(ObservationId(f'choice:{name}') for name in 'BCD')
    atoms = (MembershipAtom(ObservationId('A'), shared, 2), *(
        MembershipAtom(ObservationId(name), (*shared, raw_id), 2)
        for name, raw_id in zip('BCD', alternatives, strict=True)
    ))
    raw = (
        MembershipTransition(shared[0], 100.0, FiniteInterval(-1.0, 1.0)),
        MembershipTransition(shared[1], 110.0, FiniteInterval(-1.0, 1.0)),
        *(MembershipTransition(identity, 0.0, FiniteInterval(-1.0, 1.0))
          for identity in alternatives),
    )
    return dict(parent_family_id='star-parent', role=BoundaryRole.TOP, atoms=atoms,
                transitions=raw, query_trace_positions_px=(0, 100, 110),
                scale_px_per_mm=1.0, remaining_visits=4096)


def _alternatives(problem):
    return enumerate_membership_scope(**problem, anchor_policy=MembershipAnchorPolicy.ALTERNATIVES)


def _lp_feasible(problem, names):
    """Independent two-variable feasibility, including exact raw identity."""
    raw_ids = {identity for atom in problem['atoms'] if atom.observation_id in names
               for identity in atom.transition_ids}
    points = [point for point in problem['transitions'] if point.transition_id in raw_ids]
    if not points or len({point.trace_coordinate_px for point in points}) != len(points):
        return False
    allowance = .1 * problem['scale_px_per_mm']
    coefficients, limits = [], []
    for point in points:
        trace = point.trace_coordinate_px
        coefficients.extend(((1.0, trace), (-1.0, -trace)))
        limits.extend((point.physical_position_interval_px.maximum + allowance,
                       -(point.physical_position_interval_px.minimum - allowance)))
    cap = math.tan(math.radians(4.0))
    return linprog((0.0, 0.0), A_ub=coefficients, b_ub=limits,
                   bounds=((None, None), (-cap, cap)), method='highs').success


def _lp_maximal_groups(problem):
    names = tuple(sorted(atom.observation_id for atom in problem['atoms']))
    feasible = [frozenset(group) for count in range(1, len(names) + 1)
                for group in itertools.combinations(names, count) if _lp_feasible(problem, group)]
    return {group for group in feasible if not any(group < other for other in feasible)}


class AlternativeAnchorMembershipContractTest(unittest.TestCase):
    def test_nontransitive_shared_anchor_star_keeps_all_three_complete_groups(self):
        problem = _star_problem()
        scope = _alternatives(problem)
        self.assertEqual(scope.state, MembershipState.COMPLETE)
        self.assertEqual(scope.maximal_member_groups, (
            (ObservationId('A'), ObservationId('B')),
            (ObservationId('A'), ObservationId('C')),
            (ObservationId('A'), ObservationId('D')),
        ))
        self.assertEqual({frozenset(group) for group in scope.maximal_member_groups},
                         _lp_maximal_groups(problem))
        self.assertEqual(scope.anchor_observation_ids, tuple(map(ObservationId, 'ABCD')))
        self.assertTrue(scope.has_only_anchored_maximal_groups)
        self.assertEqual(scope.work.anchor_check_count, 0)
        self.assertEqual(_alternatives({**problem, 'atoms': problem['atoms'][::-1],
                                       'transitions': problem['transitions'][::-1]}), scope)
        groups = new_membership_groups((scope,), {atom.observation_id: atom for atom in problem['atoms']}, set())
        self.assertEqual(len(groups), 3)
        self.assertEqual({parents for parents in groups.values()}, {('star-parent',)})

    def test_fixed_all_default_keeps_the_original_mandatory_problem(self):
        problem = _star_problem()
        implicit = enumerate_membership_scope(**problem)
        explicit = enumerate_membership_scope(**problem, anchor_policy=MembershipAnchorPolicy.FIXED_ALL)
        self.assertEqual(implicit, explicit)
        self.assertEqual(implicit.state, MembershipState.COMPLETE)
        self.assertEqual(implicit.maximal_member_groups, ())
        self.assertEqual(implicit.work.visited_count, 1)
        self.assertEqual(implicit.work.anchor_check_count, 1)
        self.assertEqual(implicit.work.trace_conflict_count, 1)
        self.assertEqual(implicit.work.search_node_count, 0)

    def test_pairwise_compatibility_does_not_replace_the_complete_joint_domain(self):
        groups = {'A': (0, 10), 'B': (100, 110), 'C': (50, 60)}
        intervals = {('A', 0): (0, 1), ('A', 10): (-100, 100),
                     ('B', 100): (0, 1), ('B', 110): (-100, 100),
                     ('C', 50): (-1, -.3), ('C', 60): (-100, 100)}
        problem = _problem(groups, groups, intervals)
        self.assertTrue(all(_lp_feasible(problem, pair) for pair in itertools.combinations(groups, 2)))
        self.assertFalse(_lp_feasible(problem, groups))
        scope = _alternatives(problem)
        self.assertEqual({frozenset(group) for group in scope.maximal_member_groups},
                         {frozenset(pair) for pair in itertools.combinations(groups, 2)})
        self.assertGreater(scope.work.empty_region_count, 0)

    def test_excluded_extension_does_not_emit_a_nonmaximal_singleton(self):
        problem = _problem({'A': (0, 10), 'B': (0, 20), 'C': (20, 30)}, {'A', 'B', 'C'})
        scope = _alternatives(problem)
        self.assertEqual(scope.maximal_member_groups, (
            (ObservationId('A'), ObservationId('C')), (ObservationId('B'),),
        ))
        self.assertGreater(scope.work.maximality_variable_visit_count, 0)
        self.assertEqual({frozenset(group) for group in scope.maximal_member_groups},
                         _lp_maximal_groups(problem))

    def test_maximal_group_without_an_independent_anchor_stays_in_the_raw_ledger(self):
        problem = _problem({'A': (0, 100), 'B': (0, 110)}, {'A'})
        scope = _alternatives(problem)
        self.assertEqual(scope.state, MembershipState.COMPLETE)
        self.assertEqual(scope.maximal_member_groups, ((ObservationId('A'),), (ObservationId('B'),)))
        self.assertEqual(scope.anchor_observation_ids, (ObservationId('A'),))
        self.assertFalse(scope.has_only_anchored_maximal_groups)
        self.assertEqual({frozenset(group) for group in scope.maximal_member_groups},
                         _lp_maximal_groups(problem))

    def test_scope_without_any_independent_anchor_remains_inapplicable(self):
        problem = _problem({'A': (0, 100), 'B': (40, 60)}, ())
        with patch.object(owner, 'physical_line_region', side_effect=AssertionError('searched without an anchor')):
            scope = _alternatives(problem)
        self.assertEqual(scope.state, MembershipState.NO_INDEPENDENT_ANCHOR)
        self.assertEqual(scope.maximal_member_groups, ())
        self.assertFalse(scope.has_only_anchored_maximal_groups)
        self.assertEqual(scope.work.visited_count, 0)
        self.assertEqual(scope.work.search_node_count, 0)
        self.assertEqual(scope.identity_plan.index_planned_retained_bytes, 0)

    def test_shared_raw_is_allowed_but_different_raw_on_the_same_trace_conflicts(self):
        problem = _problem({'A': (0, 100), 'B': (40, 60)}, {'A', 'B'})
        shared = replace(problem['atoms'][1], observation_id=ObservationId('C'))
        scope = _alternatives({**problem, 'atoms': (*problem['atoms'], shared)})
        self.assertEqual(scope.maximal_member_groups, (tuple(map(ObservationId, 'ABC')),))
        self.assertEqual(scope.work.identity_reject_count, 0)
        conflicting = _alternatives(_problem({'A': (0, 100), 'B': (0, 100)}, {'A', 'B'}))
        self.assertEqual(conflicting.maximal_member_groups,
                         ((ObservationId('A'),), (ObservationId('B'),)))
        self.assertGreater(conflicting.work.trace_conflict_count, 0)

    def test_exhaustion_withholds_every_alternative_including_previously_found_leaves(self):
        problem = _star_problem()
        complete = _alternatives(problem)
        self.assertGreater(complete.work.visited_count, 1)
        for limit in (0, 1, complete.work.visited_count - 1):
            with self.subTest(limit=limit):
                scope = _alternatives({**problem, 'remaining_visits': limit})
                self.assertEqual(scope.state, MembershipState.SEARCH_BOUND_EXCEEDED)
                self.assertEqual(scope.work.visited_count, limit)
                self.assertEqual(scope.work.anchor_check_count, 0)
                self.assertEqual(scope.maximal_member_groups, ())
                self.assertFalse(scope.has_only_anchored_maximal_groups)
        exact = _alternatives({**problem, 'remaining_visits': complete.work.visited_count})
        self.assertEqual(exact.maximal_member_groups, complete.maximal_member_groups)
        with self.assertRaises(ValueError):
            _alternatives({**problem, 'remaining_visits': 4097})

    def test_disabled_identity_index_preserves_the_same_complete_alternatives(self):
        problem = _star_problem()
        indexed = _alternatives(problem)
        memo_allowance = owner._cache_temporary_bytes(len(problem['atoms']), problem['remaining_visits'])
        with patch.object(owner, 'MAXIMUM_PEAK_TEMPORARY_FIXED_ALLOWANCE_BYTES', memo_allowance):
            unindexed = _alternatives(problem)
        self.assertEqual(unindexed.state, MembershipState.COMPLETE)
        self.assertEqual(unindexed.maximal_member_groups, indexed.maximal_member_groups)
        self.assertEqual(unindexed.work.identity_precheck_count, 0)
        self.assertGreater(unindexed.work.visited_count, indexed.work.visited_count)
        self.assertEqual(unindexed.work.anchor_check_count, 0)

    def test_empty_logical_root_never_becomes_a_physical_measurement_or_a_group(self):
        raw = (
            MembershipTransition(ObservationId('first'), 0.0, FiniteInterval(-1.0, 1.0)),
            MembershipTransition(ObservationId('second'), 0.0, FiniteInterval(-1.0, 1.0)),
        )
        problem = dict(parent_family_id='intrinsic-conflict', role=BoundaryRole.TOP,
                       atoms=(MembershipAtom(ObservationId('A'), tuple(point.transition_id for point in raw), 2),),
                       transitions=raw, query_trace_positions_px=(0,), scale_px_per_mm=1.0, remaining_visits=0)
        with patch.object(owner, 'physical_line_region', side_effect=AssertionError('measured an empty set')):
            scope = _alternatives(problem)
        self.assertEqual(scope.state, MembershipState.COMPLETE)
        self.assertEqual(scope.maximal_member_groups, ())
        self.assertFalse(scope.has_only_anchored_maximal_groups)
        self.assertEqual(scope.work.visited_count, 0)
        self.assertEqual(scope.work.physical_region_count, 0)
        self.assertEqual(scope.work.initial_identity_reject_count, 1)

    def test_all_optional_anchors_are_charged_as_variables_in_depth_and_identity_storage(self):
        count = 40
        problem = _problem({f'A{index:02}': (0, index + 1) for index in range(count)},
                           {f'A{index:02}' for index in range(count)})
        scope = _alternatives(problem)
        self.assertEqual(scope.state, MembershipState.COMPLETE)
        self.assertEqual(len(scope.maximal_member_groups), count)
        self.assertEqual(scope.work.initial_filter_count, count)
        self.assertEqual(scope.work.search_maximum_depth, count)
        words = ((scope.raw_transition_count + 29) // 30
                 + (scope.identity_plan.trace_identity_count + 29) // 30)
        self.assertEqual(scope.work.identity_index_zero_word_count, (count + 1) * words)
        self.assertEqual(scope.identity_plan.index_planned_retained_bytes,
                         256 + (count + 1) * (256 + 40 * words))
        fixed = enumerate_membership_scope(**problem)
        self.assertGreater(scope.identity_plan.index_planned_retained_bytes,
                           fixed.identity_plan.index_planned_retained_bytes)
        self.assertGreater(scope.work.identity_precheck_mask_limb_span_count,
                           scope.work.identity_precheck_atom_visit_count)
        self.assertLessEqual(scope.cache_temporary_bytes, scope.identity_plan.planned_peak_temporary_bytes)

    def test_policy_and_underpriced_index_plan_tampering_are_rejected(self):
        problem = _star_problem()
        scope = _alternatives(problem)
        fixed = enumerate_membership_scope(**problem)
        for change in (
                {'anchor_policy': 'alternatives'},
                {'anchor_policy': MembershipAnchorPolicy.FIXED_ALL},
                {'identity_plan': fixed.identity_plan},
                {'maximal_member_groups': ((),)},
                {'maximal_member_groups': (*scope.maximal_member_groups, scope.maximal_member_groups[0])}):
            with self.subTest(change=tuple(change)), self.assertRaises(ValueError):
                replace(scope, **change)
        with self.assertRaises(ValueError):
            enumerate_membership_scope(**problem, anchor_policy='alternatives')
        with self.assertRaises(ValueError):
            replace(scope, work=replace(scope.work,
                identity_index_zero_word_count=scope.work.identity_index_zero_word_count - 1))

    def test_small_alternative_scopes_match_an_independent_exhaustive_lp(self):
        source = random.Random(93017)
        for case in range(4):
            groups = {f'A{index}': tuple(sorted(source.sample(range(12), 2))) for index in range(5)}
            intervals = {}
            for name, traces in groups.items():
                for trace in traces:
                    center = source.choice((-2.0, 0.0, 2.0))
                    intervals[name, trace] = (center - 1.0, center + 1.0)
            problem = _problem(groups, {'A0', 'A2', 'A4'}, intervals)
            with self.subTest(case=case):
                scope = _alternatives(problem)
                self.assertEqual(scope.state, MembershipState.COMPLETE)
                self.assertEqual({frozenset(group) for group in scope.maximal_member_groups},
                                 _lp_maximal_groups(problem))


if __name__ == '__main__':
    unittest.main()
