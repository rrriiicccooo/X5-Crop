"""Alternative-anchor provenance and retained-storage contracts.

The fixture is a typed synthetic producer input.  It exercises the real native
measurement views, boundary fitter, Cross registrar, membership search and
Frame namespace; it grants no output or reference authority.
"""

from __future__ import annotations

from dataclasses import replace
from collections import defaultdict
import unittest

from tools.tests.test_photo_domain_support_contract import _measurement, _texture_coverage
from tools.tests.test_photo_frame_cross_scope_contract import _rename_bottom_measurement
from tools.tests.test_photo_frame_domain_contract import _fixture as _domain_fixture
from x5crop.domain import EvidenceState, FiniteInterval, ObservationId, PositiveInterval, WorkspaceExtent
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
    PreparedPhotoFrameCrossMeasurements,
    namespace_frame_registration,
)
from x5crop.detection.photo_geometry.template_photo_frame_support import native_photo_frame_domains
from x5crop.detection.photo_geometry.template_registration import (
    cross_registration_retained_byte_bound,
    register_cross_evidence,
)
from x5crop.run_local_identity import source_identity_scope


_TRACE_POSITIONS = (20, 140, 240, 380)
_SOURCE_EXTENT = WorkspaceExtent(600, 600)
_POINTS = {
    "U0": (20, 21.0),
    "U1": (140, 19.0),
    "U2": (240, 21.0),
    "U3": (380, 19.0),
    "H3_1": (140, 23.0),
    "H3_3": (380, 23.0),
    "D3_0": (20, 20.0 + 29.0 / 7.0),
    "D3_1": (140, 20.0 + 17.0 / 7.0),
}
_RUNS = {
    "H1": ("U0", "U2"),
    "H2": ("U1", "U3"),
    "H3": ("H3_1", "H3_3"),
    "D1": ("U0", "U1"),
    "D2": ("U2", "U3"),
    "D3": ("D3_0", "D3_1"),
}


def _measurement_for(role: BoundaryRole):
    _, base = _measurement(
        _TRACE_POSITIONS,
        width_axis=BoundaryAxis.X,
        source_extent=_SOURCE_EXTENT,
        role=role,
    )
    query = replace(
        base.query,
        boundary_axis_scale_px_per_mm=PositiveInterval.exact(10),
        trace_axis_scale_px_per_mm=PositiveInterval.exact(10),
        expected_support_px=400.0,
    )
    labels_by_trace = {
        20: ("U0", "D3_0"),
        140: ("U1", "H3_1", "D3_1"),
        240: ("U2",),
        380: ("U3", "H3_3"),
    }
    transitions = []
    for transition in base.transitions:
        for label in labels_by_trace[transition.trace_coordinate_px]:
            _trace, coordinate = _POINTS[label]
            texture_query = replace(
                transition.native_background_texture.query,
                boundary_coordinate_px=round(coordinate),
                window_px=3,
                trace_radius_px=3,
            )
            texture = replace(
                transition.native_background_texture,
                query=texture_query,
                coherent_state=EvidenceState.SUPPORTED,
                coherent_left_texture_mean=100.0,
                coherent_right_texture_mean=200.0,
            )
            transitions.append(
                replace(
                    transition,
                    transition_id=ObservationId(f"provenance:{role.value}:{label}"),
                    query_id=query.query_id,
                    canonical_coordinate_px=coordinate,
                    localization_interval_px=FiniteInterval(coordinate - 0.5, coordinate + 0.5),
                    physical_position_interval_px=FiniteInterval(coordinate - 0.5, coordinate + 0.5),
                    texture_sample_coordinate_px=round(coordinate),
                    native_background_texture=texture,
                )
            )
    coverage = _texture_coverage(
        replace(base.coverage, query_id=query.query_id),
        tuple(transitions),
    )
    return replace(base, query=query, transitions=tuple(transitions), coverage=coverage)


def _g4_k3_case():
    top_parent = _measurement_for(BoundaryRole.TOP)
    bottom_parent = _rename_bottom_measurement(_measurement_for(BoundaryRole.BOTTOM))
    fit, direct, edges = _domain_fixture(
        count=1,
        coordinates=(10.0, 500.0),
        width_axis=BoundaryAxis.X,
    )
    domains = native_photo_frame_domains(
        fit,
        direct,
        edges,
        source_extent=_SOURCE_EXTENT,
        width_axis=BoundaryAxis.X,
    )
    views = photo_frame_measurement_views(top_parent, bottom_parent, domains)
    if len(views) != 1:
        raise AssertionError("expected one complete typed Frame view")
    top, bottom = views[0]
    scope = PhotoFrameMeasurementScope.from_views(top, bottom)

    def by_label(label):
        return next(
            item for item in top.transitions
            if str(item.transition_id).endswith(f":{label}")
        )

    runs = []
    for label, members in _RUNS.items():
        points = tuple(by_label(member) for member in members)
        runs.append(
            ProfileRun(
                run_id=f"provenance:{label}",
                coordinate_interval_px=FiniteInterval(
                    min(item.canonical_coordinate_px for item in points) - 1.0,
                    max(item.canonical_coordinate_px for item in points) + 1.0,
                ),
                transition_ids=tuple(item.transition_id for item in points),
                trace_coordinates_px=tuple(sorted(item.trace_coordinate_px for item in points)),
                role_hint=BoundaryRole.TOP,
                qualified_anchor_roles=(BoundaryRole.TOP,),
                support_fraction=0.5,
                continuous_support_fraction=0.5,
                fit_residual_px=0.0,
                evidence_strength=10.0,
                pair_qualified=True,
            )
        )
    bottom_points = tuple(
        next(
            item for item in bottom.transitions
            if item.trace_coordinate_px == trace and item.canonical_coordinate_px == coordinate
        )
        for trace, coordinate in ((20, 21.0), (140, 19.0), (240, 21.0), (380, 19.0))
    )
    runs.append(
        ProfileRun(
            run_id="provenance:bottom",
            coordinate_interval_px=FiniteInterval(18.0, 22.0),
            transition_ids=tuple(item.transition_id for item in bottom_points),
            trace_coordinates_px=_TRACE_POSITIONS,
            role_hint=BoundaryRole.BOTTOM,
            qualified_anchor_roles=(BoundaryRole.BOTTOM,),
            support_fraction=1.0,
            continuous_support_fraction=1.0,
            fit_residual_px=0.0,
            evidence_strength=10.0,
            pair_qualified=True,
        )
    )
    profile = BasicAxisProfile(
        "cross",
        400,
        _TRACE_POSITIONS,
        tuple(sorted(runs, key=lambda item: (item.coordinate_interval_px.center, item.run_id))),
    )
    return top, bottom, scope, profile, top_parent, bottom_parent


def _register(case):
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
            maximum_runs_per_role=256,
            maximum_membership_visits=4096,
            photo_frame_scope=scope,
        )


class AlternativeAnchorProvenanceStorageContractTest(unittest.TestCase):
    def test_g4_k3_preserves_canonical_sources_and_shares_same_union_receipt(self):
        top, bottom, scope, _profile, _top_parent, _bottom_parent = _g4_k3_case()
        registered = _register((top, bottom, scope, _profile, _top_parent, _bottom_parent))
        competitions = registered.anchor_competitions
        families = tuple(
            family for family in registered.family_resolutions
            if family.membership_parent_competition_ids
        )
        receipt = registered.membership_receipt

        self.assertEqual(len(competitions), 2)
        self.assertEqual(len(families), 4)
        self.assertIsNotNone(receipt)
        self.assertEqual(receipt.state, MembershipState.COMPLETE)
        self.assertTrue(all(scope.anchor_policy == MembershipAnchorPolicy.ALTERNATIVES
                            for scope in receipt.scopes))
        self.assertEqual(sum(len(scope.maximal_member_groups) for scope in receipt.scopes), 4)

        observations = {item.observation_id: item for item in registered.observations}
        for family in families:
            for observation_id, raw_group in zip(
                family.member_observation_ids,
                family.member_transition_groups,
                strict=True,
            ):
                # New family provenance borrows the still-live canonical atom tuple.
                self.assertIs(raw_group, observations[observation_id].transition_ids)

        by_union = defaultdict(list)
        for family in families:
            by_union[(family.role, family.member_transition_ids)].append(family)
        self.assertEqual(len(by_union), 3)
        shared = tuple(family for group in by_union.values() if len(group) == 2 for family in group)
        self.assertEqual(len(shared), 2)
        self.assertNotEqual(shared[0].member_observation_ids, shared[1].member_observation_ids)
        self.assertNotEqual(
            shared[0].membership_parent_competition_ids,
            shared[1].membership_parent_competition_ids,
        )
        self.assertIs(shared[0].refit_receipt, shared[1].refit_receipt)

    def test_actual_logical_retained_body_fits_pre_fit_provenance_reservation(self):
        from x5crop.detection.photo_geometry.template_photo_frame_collection import _registration_storage_bound
        from x5crop.detection.photo_geometry.template_photo_frame_resources import photo_frame_membership_resource_bounds

        top, bottom, scope, _profile, _top_parent, _bottom_parent = _g4_k3_case()
        pre_fit = _registration_storage_bound(PreparedPhotoFrameCrossMeasurements(
            scope,top,bottom,_profile,tracking_work_bound=0,peak_associations=()))
        registered = _register((top, bottom, scope, _profile, _top_parent, _bottom_parent))
        membership_scope, membership_family, borrowed_body, _metadata = photo_frame_membership_resource_bounds(
            registered, len(top.transitions)+len(bottom.transitions),
            len(scope.registered_trace_coordinates_px), 4096)
        before = cross_registration_retained_byte_bound(registered, before_membership=True)
        actual = cross_registration_retained_byte_bound(registered)

        self.assertGreater(actual, before)
        self.assertLessEqual(before, pre_fit)
        self.assertEqual(borrowed_body,0)
        self.assertLessEqual(actual, pre_fit+membership_scope+membership_family+borrowed_body)
        # Canonical fitting has a whole-batch reservation. Membership then
        # reserves every frozen parent, not K=3 unique numerical unions;
        # the actual ledger still retains G=4 family headers.
        self.assertEqual(
            len(tuple(
                family for family in registered.family_resolutions
                if family.membership_parent_competition_ids
            )),
            4,
        )

    def test_namespaced_g4_k3_keeps_all_source_groups(self):
        from tools.regression.report_validation import _read_common_proof
        from x5crop.detection.photo_geometry.template_registration import RegisteredCrossEvidence
        from x5crop.report.read_models import typed_read_model

        top, bottom, scope, _profile, _top_parent, _bottom_parent = _g4_k3_case()
        registered = _register((top, bottom, scope, _profile, _top_parent, _bottom_parent))
        raw_ids = tuple(sorted(
            (item.transition_id for item in (*top.transitions, *bottom.transitions)),
            key=str,
        ))
        namespaced = namespace_frame_registration(registered, scope, raw_ids)
        wrapped = PhotoFrameCrossRegistration(scope, namespaced, raw_ids, tracking_work_bound=0)
        replayed = _read_common_proof(typed_read_model(namespaced), RegisteredCrossEvidence)
        self.assertEqual(replayed,namespaced)
        self.assertEqual(cross_registration_retained_byte_bound(replayed),
                         cross_registration_retained_byte_bound(namespaced))
        replayed_frame = PhotoFrameCrossRegistration(scope,replayed,raw_ids,tracking_work_bound=0)
        self.assertEqual(replayed_frame.retained_byte_bound,wrapped.retained_byte_bound)
        self.assertNotIn('_retained_size_bound',typed_read_model(wrapped))

        self.assertEqual(wrapped.original_transition_ids, raw_ids)
        self.assertEqual(len(namespaced.anchor_competitions), 2)
        self.assertEqual(
            len(tuple(item for item in namespaced.family_resolutions
                      if item.membership_parent_competition_ids)),
            4,
        )
        for competition in namespaced.anchor_competitions:
            self.assertTrue(all(
                set(group).issubset(set(raw_ids))
                for group in competition.member_transition_groups
            ))
        self.assertTrue(all(
            item.membership_parent_competition_ids
            and all(parent.startswith(f"photo-frame-anchor-competition:{scope.scope_id}:")
                    for parent in item.membership_parent_competition_ids)
            for item in namespaced.family_resolutions
            if item.membership_parent_competition_ids
        ))


if __name__ == "__main__":
    unittest.main()
