"""Native-only alternative-anchor registration contracts.

The fixture uses complete typed PhotoFrame views and the production boundary
fitter.  Its profile runs point only at real transitions; no fitter result or
output authority is mocked.  The test stops at registration/namespace and
membership receipts, before any output decision or image I/O.
"""

from __future__ import annotations

from dataclasses import replace
from copy import deepcopy
import unittest

from tools.tests.test_photo_frame_cross_scope_contract import (
    _multi_measurement,
    _rename_bottom_measurement,
)
from tools.tests.test_photo_frame_domain_contract import SOURCE_EXTENT, _fixture as _domain_fixture
from tools.tests.test_photo_domain_support_contract import _texture_coverage
from x5crop.domain import FiniteInterval
from x5crop.detection.photo_geometry.model import BoundaryAxis, BoundaryRole
from x5crop.detection.photo_geometry.observation_types import BasicAxisProfile, ProfileRun
from x5crop.detection.photo_geometry.template_family_membership import (
    MembershipAnchorPolicy,
    MembershipState,
)
from x5crop.detection.photo_geometry.template_photo_frame_measurement import (
    PhotoFrameMeasurementScope,
    photo_frame_measurement_views,
)
from x5crop.detection.photo_geometry.template_photo_frame_registration import (
    PhotoFrameCrossRegistration,
    namespace_frame_registration,
)
from x5crop.detection.photo_geometry.template_photo_frame_support import (
    native_photo_frame_domains,
)
from x5crop.detection.photo_geometry.template_registration import (
    register_cross_evidence,
    cross_membership_storage_bound,
)
from x5crop.run_local_identity import source_identity_scope


_TRACES = (25, 35, 50, 55, 70, 75)
_MAX_RUNS = 256
_MAX_VISITS = 4096


def _star_measurement(role: BoundaryRole):
    """Build complete native peaks for three pairwise-compatible lines.

    The primary peaks provide A=(25,50), C=(35,75); selected secondary peaks
    provide B=(55,70).  The physical intervals are intentionally narrow but
    retain complete native texture facts.  The resulting three raw unions are
    pairwise feasible and jointly infeasible under the production line-domain
    owner, which is the non-transitive anchor shape being tested.
    """

    parent = _multi_measurement(BoundaryAxis.X, role, traces=_TRACES)
    primary = {25: 20, 35: 20, 50: 21, 55: 20, 70: 20, 75: 23}
    secondary = {25: 21, 35: 21, 50: 21, 55: 21, 70: 22, 75: 21}
    transitions = []
    for transition in parent.transitions:
        coordinate = (
            secondary[transition.trace_coordinate_px]
            if ":second:" in str(transition.transition_id)
            else primary[transition.trace_coordinate_px]
        )
        texture = replace(
            transition.native_background_texture,
            query=replace(
                transition.native_background_texture.query,
                boundary_coordinate_px=int(coordinate),
            ),
        )
        transitions.append(
            replace(
                transition,
                canonical_coordinate_px=float(coordinate),
                localization_interval_px=FiniteInterval(
                    coordinate - 0.2, coordinate + 0.2
                ),
                physical_position_interval_px=FiniteInterval(
                    coordinate - 0.25, coordinate + 0.25
                ),
                texture_sample_coordinate_px=int(coordinate),
                native_background_texture=texture,
            )
        )
    transitions = tuple(transitions)
    return replace(
        parent,
        transitions=transitions,
        coverage=_texture_coverage(parent.coverage, transitions),
    )


def _star_case():
    """Return real PhotoFrame views, scope, profile, and raw parents."""

    fit, direct, edges = _domain_fixture(
        count=1,
        coordinates=(20.0, 80.0),
        width_axis=BoundaryAxis.X,
    )
    domains = native_photo_frame_domains(
        fit,
        direct,
        edges,
        source_extent=SOURCE_EXTENT,
        width_axis=BoundaryAxis.X,
    )
    top_parent = _star_measurement(BoundaryRole.TOP)
    bottom_parent = _rename_bottom_measurement(
        _star_measurement(BoundaryRole.BOTTOM)
    )
    views = photo_frame_measurement_views(top_parent, bottom_parent, domains)
    if len(views) != 1:
        raise AssertionError("synthetic star did not produce one complete Frame view")
    top, bottom = views[0]
    scope = PhotoFrameMeasurementScope.from_views(top, bottom)

    def point(view, trace, secondary):
        return next(
            item
            for item in view.transitions
            if item.trace_coordinate_px == trace
            and (":second:" in str(item.transition_id)) == secondary
        )

    groups = (
        (BoundaryRole.TOP, ((25, False), (50, False))),  # A
        (BoundaryRole.TOP, ((55, True), (70, True))),   # B
        (BoundaryRole.TOP, ((35, False), (75, False))),  # C
        (
            BoundaryRole.BOTTOM,
            tuple((trace, False) for trace in bottom.query.trace_positions_px),
        ),
    )
    runs = []
    for ordinal, (role, members) in enumerate(groups):
        view = top if role == BoundaryRole.TOP else bottom
        points = tuple(point(view, trace, secondary) for trace, secondary in members)
        coordinates = tuple(sorted(item.trace_coordinate_px for item in points))
        values = tuple(item.canonical_coordinate_px for item in points)
        runs.append(
            ProfileRun(
                run_id=f"native-star:{role.value}:{ordinal}",
                coordinate_interval_px=FiniteInterval(
                    min(values) - 1.0, max(values) + 1.0
                ),
                transition_ids=tuple(item.transition_id for item in points),
                trace_coordinates_px=coordinates,
                role_hint=role,
                qualified_anchor_roles=(role,),
                support_fraction=len(coordinates)
                / len(view.query.trace_positions_px),
                continuous_support_fraction=1.0,
                fit_residual_px=0.0,
                evidence_strength=10.0,
                pair_qualified=True,
            )
        )
    profile = BasicAxisProfile(
        "cross",
        top.domain.source_extent.height,
        top.query.trace_positions_px,
        tuple(sorted(runs, key=lambda item: (
            item.coordinate_interval_px.center, item.run_id
        ))),
    )
    return top, bottom, scope, profile, top_parent, bottom_parent


def _register(case, *, maximum_runs_per_role=_MAX_RUNS, maximum_membership_visits=_MAX_VISITS):
    top, bottom, scope, profile, _top_parent, _bottom_parent = case
    with source_identity_scope():
        return register_cross_evidence(
            profile=profile,
            top_measurement=top,
            bottom_measurement=bottom,
            width_axis=scope.domain.width_axis,
            height_axis=top.query.boundary_axis,
            height_scale_px_per_mm=top.query.boundary_axis_scale_px_per_mm,
            lane_reference_trace_px=scope.domain.common_interior_px.center,
            maximum_runs_per_role=maximum_runs_per_role,
            maximum_membership_visits=maximum_membership_visits,
            photo_frame_scope=scope,
        )


class NativeAlternativeAnchorRegistrationContractTest(unittest.TestCase):
    def test_typed_replay_recomputes_the_anchored_fact_and_rejects_parent_or_policy_tampering(self):
        from tools.regression.report_validation import _read_common_proof
        from x5crop.detection.photo_geometry.template_registration import RegisteredCrossEvidence
        from x5crop.report.read_models import typed_read_model

        registered = _register(_star_case())
        raw = typed_read_model(registered)
        replayed = _read_common_proof(raw, RegisteredCrossEvidence)
        self.assertEqual(replayed, registered)
        self.assertTrue(replayed.membership_receipt.scopes[0].has_only_anchored_maximal_groups)
        self.assertNotIn('_only_anchored_groups', raw['membership_receipt']['scopes'][0])
        for corruption in ('policy', 'cached_fact', 'parent'):
            body = deepcopy(raw)
            if corruption == 'policy':
                body['membership_receipt']['scopes'][0]['anchor_policy'] = 'fixed_all'
            elif corruption == 'cached_fact':
                body['membership_receipt']['scopes'][0]['_only_anchored_groups'] = True
            else:
                body['anchor_competitions'] = []
            with self.subTest(corruption=corruption), self.assertRaises(ValueError):
                _read_common_proof(body, RegisteredCrossEvidence)

    def test_scoped_star_keeps_all_complete_alternative_memberships(self):
        case = _star_case()
        top, bottom, scope, _profile, _top_parent, _bottom_parent = case
        registered = _register(case)

        self.assertEqual(len(registered.anchor_competitions), 1)
        competition = registered.anchor_competitions[0]
        self.assertEqual(competition.role, BoundaryRole.TOP)
        self.assertEqual(len(competition.member_observation_ids), 3)
        self.assertEqual(
            competition.anchor_observation_ids,
            competition.member_observation_ids,
        )
        self.assertTrue(
            set(competition.member_transition_ids).issubset(
                {item.transition_id for item in (*top.transitions, *bottom.transitions)}
            )
        )

        receipt = registered.membership_receipt
        self.assertIsNotNone(receipt)
        self.assertEqual(receipt.state, MembershipState.COMPLETE)
        scopes = tuple(
            item for item in receipt.scopes
            if item.parent_family_id == competition.competition_id
        )
        self.assertEqual(len(scopes), 1)
        self.assertEqual(scopes[0].anchor_policy, MembershipAnchorPolicy.ALTERNATIVES)
        self.assertEqual(
            {frozenset(group) for group in scopes[0].maximal_member_groups},
            {
                frozenset(pair)
                for pair in (
                    competition.member_observation_ids[:2],
                    (competition.member_observation_ids[0], competition.member_observation_ids[2]),
                    competition.member_observation_ids[1:],
                )
            },
        )

        parent_families = tuple(
            item for item in registered.family_resolutions
            if item.membership_parent_competition_ids
        )
        self.assertEqual(len(parent_families), 3)
        self.assertTrue(
            all(
                item.membership_parent_competition_ids
                == (competition.competition_id,)
                for item in parent_families
            )
        )
        self.assertEqual(
            {frozenset(item.member_observation_ids) for item in parent_families},
            {frozenset(group) for group in scopes[0].maximal_member_groups},
        )
        observation_to_raw = dict(
            zip(
                competition.member_observation_ids,
                competition.member_transition_groups,
                strict=True,
            )
        )
        self.assertEqual(
            {frozenset(item.member_transition_ids) for item in parent_families},
            {
                frozenset(
                    transition_id
                    for observation_id in group
                    for transition_id in observation_to_raw[observation_id]
                )
                for group in scopes[0].maximal_member_groups
            },
        )

    def test_global_registration_keeps_fixed_all_and_has_no_scoped_parent(self):
        _top, _bottom, scope, profile, top_parent, bottom_parent = _star_case()
        with source_identity_scope():
            registered = register_cross_evidence(
                profile=profile,
                top_measurement=top_parent,
                bottom_measurement=bottom_parent,
                width_axis=scope.domain.width_axis,
                height_axis=BoundaryAxis.Y,
                height_scale_px_per_mm=scope.original_top_query.boundary_axis_scale_px_per_mm,
                lane_reference_trace_px=scope.domain.common_interior_px.center,
                maximum_runs_per_role=_MAX_RUNS,
                maximum_membership_visits=_MAX_VISITS,
            )

        self.assertEqual(registered.anchor_competitions, ())
        self.assertTrue(
            all(
                not item.membership_parent_competition_ids
                for item in registered.family_resolutions
            )
        )
        if registered.membership_receipt is not None:
            self.assertTrue(
                all(
                    item.anchor_policy == MembershipAnchorPolicy.FIXED_ALL
                    for item in registered.membership_receipt.scopes
                )
            )

    def test_namespace_keeps_scoped_parent_and_raw_transition_identity(self):
        top, bottom, scope, _profile, _top_parent, _bottom_parent = _star_case()
        registered = _register((top, bottom, scope, _profile, _top_parent, _bottom_parent))
        raw_ids = tuple(
            sorted(
                (item.transition_id for item in (*top.transitions, *bottom.transitions)),
                key=str,
            )
        )
        namespaced = namespace_frame_registration(registered, scope, raw_ids)
        wrapped = PhotoFrameCrossRegistration(
            scope,
            namespaced,
            raw_ids,
            tracking_work_bound=0,
        )

        self.assertEqual(wrapped.original_transition_ids, raw_ids)
        self.assertEqual(len(namespaced.anchor_competitions), 1)
        competition = namespaced.anchor_competitions[0]
        self.assertTrue(
            competition.competition_id.startswith(
                f"photo-frame-anchor-competition:{scope.scope_id}:"
            )
        )
        self.assertTrue(
            all(
                str(identity).startswith(f"photo-frame-observation:{scope.scope_id}:")
                for identity in competition.member_observation_ids
            )
        )
        self.assertTrue(
            all(
                set(group).issubset(set(raw_ids))
                for group in competition.member_transition_groups
            )
        )
        self.assertTrue(
            all(
                item.membership_parent_competition_ids
                == (competition.competition_id,)
                for item in namespaced.family_resolutions
                if item.membership_parent_competition_ids
            )
        )

    def test_alternative_scope_storage_is_charged_beyond_fixed_global_work(self):
        top, bottom, scope, profile, top_parent, bottom_parent = _star_case()
        scoped = _register((top, bottom, scope, profile, top_parent, bottom_parent))
        with source_identity_scope():
            global_registration = register_cross_evidence(
                profile=profile,
                top_measurement=top_parent,
                bottom_measurement=bottom_parent,
                width_axis=scope.domain.width_axis,
                height_axis=BoundaryAxis.Y,
                height_scale_px_per_mm=scope.original_top_query.boundary_axis_scale_px_per_mm,
                lane_reference_trace_px=scope.domain.common_interior_px.center,
                maximum_runs_per_role=_MAX_RUNS,
                maximum_membership_visits=_MAX_VISITS,
            )
        scoped_bound = cross_membership_storage_bound(scoped, top, bottom)
        global_bound = cross_membership_storage_bound(
            global_registration, top_parent, bottom_parent
        )
        self.assertGreater(scoped_bound, global_bound)
        self.assertLessEqual(
            scoped.work_receipt.membership_cache_peak_temporary_bytes,
            scoped_bound,
        )

    def test_zero_membership_visits_withholds_every_alternative_prefix(self):
        case = _star_case()
        limited = _register(case, maximum_membership_visits=0)
        receipt = limited.membership_receipt
        self.assertIsNotNone(receipt)
        self.assertEqual(receipt.state, MembershipState.SEARCH_BOUND_EXCEEDED)
        self.assertTrue(all(not item.maximal_member_groups for item in receipt.scopes))
        self.assertFalse(
            any(item.membership_parent_competition_ids for item in limited.family_resolutions)
        )

    def test_run_bound_returns_no_alternative_success_prefix(self):
        limited = _register(_star_case(), maximum_runs_per_role=2)
        self.assertGreater(limited.registered_top_run_count, 2)
        self.assertEqual(limited.observations, ())
        self.assertEqual(limited.anchor_competitions, ())
        self.assertIsNone(limited.membership_receipt)

    def test_wrong_scope_or_raw_measurement_cannot_enable_alternatives(self):
        top, bottom, scope, profile, top_parent, bottom_parent = _star_case()
        shifted_top = replace(
            top,
            domain=replace(
                top.domain,
                integer_slot_offset=top.domain.integer_slot_offset + 1,
            ),
        )
        shifted_bottom = replace(
            bottom,
            domain=replace(
                bottom.domain,
                integer_slot_offset=bottom.domain.integer_slot_offset + 1,
            ),
        )
        wrong_scope = PhotoFrameMeasurementScope.from_views(
            shifted_top, shifted_bottom
        )
        kwargs = dict(
            profile=profile,
            width_axis=scope.domain.width_axis,
            height_axis=top.query.boundary_axis,
            height_scale_px_per_mm=top.query.boundary_axis_scale_px_per_mm,
            lane_reference_trace_px=scope.domain.common_interior_px.center,
            maximum_runs_per_role=_MAX_RUNS,
            maximum_membership_visits=_MAX_VISITS,
            photo_frame_scope=wrong_scope,
        )
        with self.assertRaises(ValueError):
            register_cross_evidence(
                top_measurement=top,
                bottom_measurement=bottom,
                **kwargs,
            )
        with self.assertRaises(ValueError):
            register_cross_evidence(
                top_measurement=top_parent,
                bottom_measurement=bottom_parent,
                **kwargs,
            )

    def test_incomplete_scope_lattice_is_rejected_before_registration(self):
        _top, _bottom, scope, _profile, _top_parent, _bottom_parent = _star_case()
        with self.assertRaises(ValueError):
            PhotoFrameMeasurementScope(
                scope.scope_id,
                scope.domain,
                scope.original_top_query,
                scope.original_bottom_query,
                scope.registered_trace_coordinates_px[:-1],
            )


if __name__ == "__main__":
    unittest.main()
