"""Same-role native fit-prefix contracts without output or reference authority.

The arithmetic fixtures describe bounded prefix counts.  Native producer
checks use complete typed synthetic Frame views and the production fitter;
the chronological collection owner separately proves the preceding Frames.
"""

from __future__ import annotations

from dataclasses import replace
import unittest

from tools.tests.test_native_alternative_anchor_registration_contract import _star_case
from x5crop.detection.photo_geometry.model import BoundaryRole
from x5crop.detection.photo_geometry.template_family_membership import (
    MembershipFitBudget,
    MembershipReceipt,
    MembershipState,
    NativeMembershipFitPrefix,
)
from x5crop.detection.photo_geometry.template_measurement_plan_model import (
    MAX_CROSS_REGISTERED_RUNS_PER_ROLE,
)
from x5crop.detection.photo_geometry.template_photo_frame_registration import (
    namespace_frame_registration,
)
from x5crop.detection.photo_geometry.template_registration import (
    register_cross_evidence,
    register_cross_membership,
)
from x5crop.run_local_identity import run_local_id, source_identity_scope


def _prefix(**updates):
    values = dict(
        scope_id='native-fit-prefix:frame:3',
        frame_ordinal=3,
        prior_registered_run_counts=(50, 0),
        prior_fit_attempt_counts=(95, 0),
        prior_constrained_fit_attempt_counts=(42, 0),
    )
    values.update(updates)
    return NativeMembershipFitPrefix(**values)


def _first_prefix(scope):
    return NativeMembershipFitPrefix(scope.scope_id, scope.domain.frame_ordinal,
                                     (0, 0), (0, 0), (0, 0))


def _registration_arguments(case, *, parent_measurements=False):
    top, bottom, scope, profile, top_parent, bottom_parent = case
    return dict(
        profile=profile,
        top_measurement=top_parent if parent_measurements else top,
        bottom_measurement=bottom_parent if parent_measurements else bottom,
        width_axis=scope.domain.width_axis,
        height_axis=top.query.boundary_axis,
        height_scale_px_per_mm=top.query.boundary_axis_scale_px_per_mm,
        lane_reference_trace_px=scope.domain.common_interior_px.center,
        maximum_runs_per_role=256,
        maximum_membership_visits=4096,
        photo_frame_scope=None if parent_measurements else scope,
    )


def _membership_arguments(case, **updates):
    arguments = _registration_arguments(case)
    arguments.pop('profile')
    arguments['native_fit_prefix'] = _first_prefix(case[2])
    arguments.update(updates)
    return arguments


def _without_prefix(registered):
    receipt = registered.membership_receipt
    return replace(registered, membership_receipt=replace(
        receipt,
        native_fit_prefix=None,
        fit_budgets=tuple(replace(item, native_fit_prefix=None) for item in receipt.fit_budgets),
    ))


class NativeMembershipFitPrefixContractTest(unittest.TestCase):
    def test_same_role_prefix_admits_the_whole_batch_under_both_original_prefix_caps(self):
        local = MembershipFitBudget(BoundaryRole.TOP, 25, 10, 8, 54)
        prefix = _prefix()
        self.assertFalse(local.admits_all)
        self.assertEqual(prefix.fit_credit(BoundaryRole.TOP), 55)
        self.assertEqual(prefix.constrained_fit_credit(BoundaryRole.TOP), 58)
        self.assertGreaterEqual(prefix.constrained_fit_credit(BoundaryRole.TOP),
                                prefix.fit_credit(BoundaryRole.TOP))
        admitted = replace(local, native_fit_prefix=prefix)
        self.assertTrue(admitted.admits_all)
        self.assertLessEqual(95 + 25 + 10 + 54, 3 * (50 + 25))
        self.assertLessEqual(42 + 8 + 54, 2 * (50 + 25))
        self.assertFalse(replace(admitted, role=BoundaryRole.BOTTOM).admits_all)
        no_fit_credit = _prefix(prior_fit_attempt_counts=(150, 0))
        self.assertFalse(replace(local, native_fit_prefix=no_fit_credit).admits_all)
        with self.assertRaises(ValueError):
            _prefix(prior_registered_run_counts=(55, 0),
                    prior_fit_attempt_counts=(110, 0),
                    prior_constrained_fit_attempt_counts=(110, 0))
        no_credit = _prefix(prior_fit_attempt_counts=(150, 0),
                            prior_constrained_fit_attempt_counts=(100, 0))
        self.assertEqual(no_credit.fit_credit(BoundaryRole.TOP), 0)
        self.assertEqual(no_credit.constrained_fit_credit(BoundaryRole.TOP), 0)
        at_both_limits = MembershipFitBudget(BoundaryRole.TOP, 10, 8, 8, 12, no_credit)
        self.assertTrue(at_both_limits.admits_all)
        self.assertEqual(10 + 8 + 12, 3 * 10)
        self.assertEqual(8 + 12, 2 * 10)
        self.assertFalse(replace(at_both_limits, additional_union_count=13).admits_all)

    def test_prefix_requires_strict_typed_role_counts_and_original_bounds(self):
        invalid = (
            dict(scope_id=''),
            dict(scope_id=1),
            dict(frame_ordinal=True),
            dict(frame_ordinal=0),
            dict(prior_registered_run_counts=[50, 0]),
            dict(prior_registered_run_counts=(50,)),
            dict(prior_registered_run_counts=(50, 0, 0)),
            dict(prior_registered_run_counts=(True, 0)),
            dict(prior_registered_run_counts=(50.0, 0)),
            dict(prior_registered_run_counts=(-1, 0)),
            dict(prior_fit_attempt_counts=[95, 0]),
            dict(prior_fit_attempt_counts=(95, -1)),
            dict(prior_fit_attempt_counts=(151, 0)),
            dict(prior_fit_attempt_counts=(49, 0), prior_constrained_fit_attempt_counts=(0, 0)),
            dict(prior_fit_attempt_counts=(0, 0), prior_constrained_fit_attempt_counts=(0, 0)),
            dict(prior_constrained_fit_attempt_counts=(42,)),
            dict(prior_constrained_fit_attempt_counts=(42, False)),
            dict(prior_constrained_fit_attempt_counts=(42, -1)),
            dict(prior_constrained_fit_attempt_counts=(101, 0)),
            dict(prior_constrained_fit_attempt_counts=(46, 0)),
            dict(prior_fit_attempt_counts=(41, 0)),
            dict(prior_registered_run_counts=(MAX_CROSS_REGISTERED_RUNS_PER_ROLE, 0),
                 prior_fit_attempt_counts=(0, 0), prior_constrained_fit_attempt_counts=(0, 0)),
            dict(prior_registered_run_counts=(MAX_CROSS_REGISTERED_RUNS_PER_ROLE + 1, 0),
                 prior_fit_attempt_counts=(MAX_CROSS_REGISTERED_RUNS_PER_ROLE + 1, 0),
                 prior_constrained_fit_attempt_counts=(0, 0)),
            dict(frame_ordinal=1),
        )
        for updates in invalid:
            with self.subTest(updates=updates), self.assertRaises(ValueError):
                _prefix(**updates)
        self.assertEqual(_prefix(frame_ordinal=1, prior_registered_run_counts=(0, 0),
                                 prior_fit_attempt_counts=(0, 0),
                                 prior_constrained_fit_attempt_counts=(0, 0)).fit_credit(BoundaryRole.TOP), 0)
        maximum = MAX_CROSS_REGISTERED_RUNS_PER_ROLE
        prefix = _prefix(prior_registered_run_counts=(maximum, 0),
                         prior_fit_attempt_counts=(maximum, 0),
                         prior_constrained_fit_attempt_counts=(0, 0))
        self.assertEqual(prefix.fit_credit(BoundaryRole.TOP), 2 * maximum)
        self.assertEqual(prefix.constrained_fit_credit(BoundaryRole.TOP), 2 * maximum)
        saturated = replace(prefix, prior_fit_attempt_counts=(3 * maximum, 0),
                            prior_constrained_fit_attempt_counts=(2 * maximum, 0))
        self.assertEqual(saturated.fit_credit(BoundaryRole.TOP), 0)
        self.assertEqual(saturated.constrained_fit_credit(BoundaryRole.TOP), 0)

    def test_role_index_and_combined_registered_run_allowance_cannot_be_forged(self):
        prefix = _prefix()
        for role in (BoundaryRole.START, BoundaryRole.END, 'top', None):
            with self.subTest(role=role), self.assertRaises(ValueError):
                prefix.fit_credit(role)
            with self.subTest(constrained_role=role), self.assertRaises(ValueError):
                prefix.constrained_fit_credit(role)
            with self.subTest(budget_role=role), self.assertRaises(ValueError):
                MembershipFitBudget(role, 1, 0, 0, 0, prefix)
        with self.assertRaises(ValueError):
            MembershipFitBudget(BoundaryRole.TOP, 1, 0, 0, 0, (50, 95, 42))
        maximum = MAX_CROSS_REGISTERED_RUNS_PER_ROLE
        prefix = _prefix(prior_registered_run_counts=(maximum - 1, maximum),
                         prior_fit_attempt_counts=(maximum - 1, maximum),
                         prior_constrained_fit_attempt_counts=(0, 0))
        MembershipFitBudget(BoundaryRole.TOP, 1, 0, 0, 0, prefix)
        MembershipFitBudget(BoundaryRole.BOTTOM, 0, 0, 0, 0, prefix)
        for role, count in ((BoundaryRole.TOP, 2), (BoundaryRole.BOTTOM, 1)):
            with self.subTest(role=role), self.assertRaises(ValueError):
                MembershipFitBudget(role, count, 0, 0, 0, prefix)

    def test_receipt_and_every_budget_must_share_the_exact_prefix(self):
        prefix = _prefix()
        budgets = tuple(MembershipFitBudget(role, 0, 0, 0, 0, prefix)
                        for role in (BoundaryRole.TOP, BoundaryRole.BOTTOM))
        receipt = MembershipReceipt(MembershipState.COMPLETE, (), budgets, (), native_fit_prefix=prefix)
        self.assertEqual(receipt.native_fit_prefix, prefix)
        for updates in (
            dict(native_fit_prefix=None),
            dict(native_fit_prefix=replace(prefix, scope_id='other:scope')),
            dict(fit_budgets=(replace(budgets[0], native_fit_prefix=None), budgets[1])),
            dict(fit_budgets=(budgets[0], replace(budgets[1], native_fit_prefix=None))),
            dict(native_fit_prefix=(50, 95, 42)),
        ):
            with self.subTest(updates=updates), self.assertRaises(ValueError):
                replace(receipt, **updates)

    def test_real_native_star_preserves_fitter_results_and_pre_namespace_identity(self):
        case = _star_case()
        scope = case[2]
        with source_identity_scope():
            baseline = register_cross_evidence(**_registration_arguments(case))
            baseline_next_scope = run_local_id(scope.identity_prefix, 'next-independent-scope')
            baseline_next_line = run_local_id('photo-boundary-line', 'next-independent-line')
        with source_identity_scope():
            canonical = register_cross_evidence(**_registration_arguments(case), defer_membership=True)
            prefixed = register_cross_membership(canonical, **_membership_arguments(case))
            prefixed_next_scope = run_local_id(scope.identity_prefix, 'next-independent-scope')
            prefixed_next_line = run_local_id('photo-boundary-line', 'next-independent-line')
        self.assertEqual(_without_prefix(prefixed), baseline)
        self.assertEqual(prefixed_next_scope, baseline_next_scope)
        self.assertEqual(prefixed_next_line, baseline_next_line)
        self.assertTrue(all(binding.measurement_scope_id is None
                            for binding in (*prefixed.top_bindings, *prefixed.bottom_bindings)))
        raw = tuple(sorted({point.transition_id for view in case[:2] for point in view.transitions}, key=str))
        namespaced = namespace_frame_registration(prefixed, scope, raw)
        baseline_namespaced = namespace_frame_registration(baseline, scope, raw)
        self.assertEqual(_without_prefix(namespaced), baseline_namespaced)
        self.assertEqual(namespaced.membership_receipt.native_fit_prefix, _first_prefix(scope))
        self.assertEqual(tuple(item.transition_ids for item in namespaced.observations),
                         tuple(item.transition_ids for item in prefixed.observations))
        changed_budget = replace(prefixed.membership_receipt.fit_budgets[0],
                                 registered_run_count=prefixed.registered_top_run_count + 1)
        changed_receipt = replace(prefixed.membership_receipt,
                                 fit_budgets=(changed_budget, prefixed.membership_receipt.fit_budgets[1]))
        with self.assertRaises(ValueError):
            replace(prefixed, membership_receipt=changed_receipt)

    def test_native_prefix_requires_matching_explicit_scope_and_real_views(self):
        case = _star_case()
        with source_identity_scope():
            canonical = register_cross_evidence(**_registration_arguments(case), defer_membership=True)
            global_canonical = register_cross_evidence(
                **_registration_arguments(case, parent_measurements=True), defer_membership=True)
        prefix = _first_prefix(case[2])
        other_query = replace(case[2].original_top_query,
                              query_id=case[2].original_top_query.query_id + ':other')
        invalid = (
            dict(photo_frame_scope=None),
            dict(photo_frame_scope=replace(case[2], scope_id='borrowed:scope')),
            dict(photo_frame_scope=replace(case[2], original_top_query=other_query)),
            dict(native_fit_prefix=replace(prefix, frame_ordinal=2)),
            dict(native_fit_prefix=replace(prefix, scope_id='borrowed:scope')),
            dict(top_measurement=case[4], bottom_measurement=case[5]),
            dict(native_fit_prefix=(0, 0)),
        )
        for updates in invalid:
            with self.subTest(updates=tuple(updates)), self.assertRaises(ValueError):
                register_cross_membership(canonical, **_membership_arguments(case, **updates))
        with self.assertRaises(ValueError):
            register_cross_membership(global_canonical, **_membership_arguments(
                case, top_measurement=case[4], bottom_measurement=case[5]))

    def test_search_exhaustion_keeps_the_prefix_and_emits_no_fit_budget_or_family_prefix(self):
        case = _star_case()
        with source_identity_scope():
            canonical = register_cross_evidence(**_registration_arguments(case), defer_membership=True)
            exhausted = register_cross_membership(canonical, **_membership_arguments(
                case, maximum_membership_visits=0))
        receipt = exhausted.membership_receipt
        self.assertEqual(receipt.state, MembershipState.SEARCH_BOUND_EXCEEDED)
        self.assertEqual(receipt.native_fit_prefix, _first_prefix(case[2]))
        self.assertEqual(receipt.fit_budgets, ())
        self.assertEqual(exhausted.family_resolutions, canonical.family_resolutions)
        self.assertEqual(exhausted.fit_attempt_count, canonical.fit_attempt_count)


if __name__ == '__main__':
    unittest.main()
