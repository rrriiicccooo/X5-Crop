"""Contracts for Frame-scoped Cross registration and membership accounting.

The fixtures in this file are typed synthetic measurement ledgers.  They do
not read pixels or TIFFs, and they do not grant Cross or Gate authority.
"""

from __future__ import annotations

from dataclasses import replace
import unittest

from tools.tests.test_photo_domain_support_contract import _measurement
from tools.tests.test_photo_frame_domain_contract import SOURCE_EXTENT as DOMAIN_EXTENT
from tools.tests.test_photo_frame_measurement_view_contract import (
    FULL_TRACES,
    _domains,
    _rich_measurement,
)
from tools.tests.template_test_support import phase_template
from x5crop.domain import FiniteInterval, ObservationId
from x5crop.detection.photo_geometry.measurement_model import (
    PhotoBoundaryMeasurementSet,
)
from x5crop.detection.photo_geometry.model import BoundaryAxis, BoundaryRole
from x5crop.detection.photo_geometry.template_cross_candidates import (
    _fit_from_candidate,
    _single_candidate_geometry,
)
from x5crop.detection.photo_geometry.template_cross_model import (
    CrossHeightInferenceBasis,
    TemplateCrossInput,
    unavailable_cross_longitudinal_projection_authority,
)
from x5crop.detection.photo_geometry.template_family_membership import (
    MembershipAtom,
    MembershipFitBudget,
    MembershipReceipt,
    MembershipState,
    MembershipTransition,
    enumerate_membership_scope,
)
from x5crop.detection.photo_geometry.template_photo_frame_measurement import (
    photo_frame_measurement_views,
)
from x5crop.detection.photo_geometry.template_photo_frame_registration import (
    register_photo_frame_cross,
)
from x5crop.detection.photo_geometry.template_registration import (
    CrossRegistrationWorkReceipt,
)
from x5crop.run_local_identity import run_local_id, source_identity_scope


FRAME_REGISTRATION_LIMITS = {
    "maximum_runs_per_role": 256,
    "maximum_membership_visits": 4096,
}


def _rename_bottom_measurement(parent: PhotoBoundaryMeasurementSet):
    """Give the synthetic bottom query its own complete raw identity source."""

    query_id = "photo:frame-cross:bottom:query"
    query = replace(parent.query, query_id=query_id)
    transitions = []
    for transition in parent.transitions:
        texture = replace(
            transition.native_background_texture,
            query=replace(
                transition.native_background_texture.query,
                query_id=query_id,
            ),
        )
        transitions.append(
            replace(
                transition,
                transition_id=ObservationId(
                    f"photo:frame-cross:bottom:{transition.transition_id}"
                ),
                query_id=query_id,
                native_background_texture=texture,
            )
        )
    return replace(
        parent,
        query=query,
        transitions=tuple(transitions),
        coverage=replace(parent.coverage, query_id=query_id),
    )


def _frame_views(width_axis: BoundaryAxis, *, multi_peak: bool = False):
    factory = _multi_measurement if multi_peak else _rich_measurement
    top = factory(width_axis, BoundaryRole.TOP)
    bottom = _rename_bottom_measurement(factory(width_axis, BoundaryRole.BOTTOM))
    return photo_frame_measurement_views(top, bottom, _domains(width_axis))


def _multi_measurement(
    width_axis: BoundaryAxis,
    role: BoundaryRole,
    *,
    delta: float = 1.5,
    traces: tuple[int, ...] = FULL_TRACES,
):
    """Create two native peaks on every trace without changing the parent API."""

    _, base = _measurement(
        traces,
        width_axis=width_axis,
        source_extent=DOMAIN_EXTENT,
        role=role,
    )
    transitions = []
    for transition in base.transitions:
        coordinate = 20.0 + delta
        texture = replace(
            transition.native_background_texture,
            query=replace(
                transition.native_background_texture.query,
                boundary_coordinate_px=int(coordinate),
            ),
        )
        second = replace(
            transition,
            transition_id=ObservationId(
                f"photo:frame-cross:{role.value}:{transition.trace_coordinate_px}:second:{delta}"
            ),
            canonical_coordinate_px=coordinate,
            localization_interval_px=FiniteInterval(
                coordinate - 0.5, coordinate + 0.5
            ),
            physical_position_interval_px=FiniteInterval(
                coordinate - 1.0, coordinate + 1.0
            ),
            texture_sample_coordinate_px=int(coordinate),
            native_background_texture=texture,
        )
        transitions.extend((transition, second))

    transitions = tuple(transitions)
    texture_pixels = sum(
        item.native_background_texture.query.pixel_query_count
        for item in transitions
    )
    coverage = replace(
        base.coverage,
        pixel_query_count=texture_pixels,
        native_texture_query_count=len(transitions),
        native_texture_completed_count=len(transitions),
        native_texture_pixel_query_count=texture_pixels,
    )
    return PhotoBoundaryMeasurementSet(
        base.query,
        base.state,
        transitions,
        base.cross_height_transitions,
        coverage,
    )


def _registration(width_axis: BoundaryAxis, *, multi_peak: bool = False):
    views = _frame_views(width_axis, multi_peak=multi_peak)
    return tuple(
        register_photo_frame_cross(
            top,
            bottom,
            **FRAME_REGISTRATION_LIMITS,
        )
        for top, bottom in views
    )


def _membership_problem(
    parent_family_id: str,
    role: BoundaryRole,
    groups: dict[str, tuple[int, ...]],
    anchors: set[str],
    *,
    remaining_visits: int,
    retained_scope_prefix_bytes: int,
):
    atoms = tuple(
        MembershipAtom(
            ObservationId(name),
            tuple(ObservationId(f"{name}:{trace}") for trace in traces),
            2 if name in anchors else 1,
        )
        for name, traces in groups.items()
    )
    transitions = tuple(
        MembershipTransition(
            ObservationId(f"{name}:{trace}"),
            float(trace),
            FiniteInterval(-1.0, 1.0),
        )
        for name, traces in groups.items()
        for trace in traces
    )
    return dict(
        parent_family_id=parent_family_id,
        role=role,
        atoms=atoms,
        transitions=transitions,
        query_trace_positions_px=tuple(
            sorted({int(item.trace_coordinate_px) for item in transitions})
        ),
        scale_px_per_mm=1.0,
        remaining_visits=remaining_visits,
        retained_scope_prefix_bytes=retained_scope_prefix_bytes,
    )


class PhotoFrameCrossScopeContractTest(unittest.TestCase):
    def test_namespacing_preserves_raw_peaks_values_and_work(self):
        views = _frame_views(BoundaryAxis.X)
        top_view, bottom_view = views[0]
        raw_transitions = (*top_view.transitions, *bottom_view.transitions)
        raw_snapshot = tuple(
            (
                item,
                item.transition_id,
                item.trace_coordinate_px,
                item.canonical_coordinate_px,
                item.localization_interval_px,
                item.physical_position_interval_px,
                item.native_background_texture,
                item.peak_source,
            )
            for item in raw_transitions
        )

        with source_identity_scope():
            before = tuple(
                run_local_id(prefix, "before")
                for prefix in (
                    "format-role-bound-line",
                    "membership-proposal-line",
                )
            )
            registration = register_photo_frame_cross(
                top_view,
                bottom_view,
                **FRAME_REGISTRATION_LIMITS,
            )
            after = tuple(
                run_local_id(prefix, "after")
                for prefix in (
                    "format-role-bound-line",
                    "membership-proposal-line",
                )
            )
        with source_identity_scope():
            expected_allocator = (
                run_local_id("format-role-bound-line", "before"),
                run_local_id("membership-proposal-line", "before"),
                run_local_id("format-role-bound-line", "after"),
                run_local_id("membership-proposal-line", "after"),
            )
        self.assertEqual((*before, *after), expected_allocator)

        self.assertEqual(
            registration.original_transition_ids,
            tuple(sorted((item.transition_id for item in raw_transitions), key=str)),
        )
        self.assertEqual(
            registration.tracking_work_bound,
            sum(
                len(view.transitions) ** 2
                + len(view.transitions) * len(view.query.trace_positions_px)
                for view in (top_view, bottom_view)
            ),
        )
        self.assertEqual(
            raw_snapshot,
            tuple(
                (
                    item,
                    item.transition_id,
                    item.trace_coordinate_px,
                    item.canonical_coordinate_px,
                    item.localization_interval_px,
                    item.physical_position_interval_px,
                    item.native_background_texture,
                    item.peak_source,
                )
                for item in raw_transitions
            ),
        )
        top_count = len(top_view.transitions)
        for retained, original in zip(
            top_view.transitions,
            raw_transitions[:top_count],
            strict=True,
        ):
            self.assertIs(retained, original)
        for retained, original in zip(
            bottom_view.transitions,
            raw_transitions[top_count:],
            strict=True,
        ):
            self.assertIs(retained, original)

        with source_identity_scope():
            repeated = register_photo_frame_cross(
                top_view,
                bottom_view,
                **FRAME_REGISTRATION_LIMITS,
            )
        self.assertEqual(
            registration.registered.work_receipt,
            repeated.registered.work_receipt,
        )
        self.assertEqual(
            registration.registered.observations,
            repeated.registered.observations,
        )

    def test_derived_observation_run_family_member_ids_are_frame_disjoint(self):
        registrations = _registration(BoundaryAxis.X, multi_peak=True)
        scopes = {registration.scope.scope_id for registration in registrations}
        self.assertEqual(len(scopes), 3)

        observation_sets = []
        run_sets = []
        family_sets = []
        raw_sets = []
        for registration in registrations:
            scope_id = registration.scope.scope_id
            registered = registration.registered
            observations = {item.observation_id for item in registered.observations}
            runs = {
                item.run_id
                for item in (*registered.top_bindings, *registered.bottom_bindings)
            }
            families = {item.family_id for item in registered.family_resolutions}
            raw = set(registration.original_transition_ids)
            observation_sets.append(observations)
            run_sets.append(runs)
            family_sets.append(families)
            raw_sets.append(raw)

            self.assertTrue(observations)
            self.assertTrue(runs)
            self.assertTrue(families)
            self.assertEqual(
                tuple(sorted(raw, key=str)), registration.original_transition_ids
            )
            for observation in registered.observations:
                self.assertTrue(
                    str(observation.observation_id).startswith(
                        f"photo-frame-observation:{scope_id}:"
                    )
                )
                self.assertTrue(set(observation.transition_ids) <= raw)
            for binding in (*registered.top_bindings, *registered.bottom_bindings):
                self.assertEqual(binding.measurement_scope_id, scope_id)
                self.assertTrue(
                    binding.run_id.startswith(f"photo-frame-run:{scope_id}:")
                )
                self.assertIn(binding.observation_id, observations)
                self.assertTrue(set(binding.source_observation_ids) <= observations)
            for family in registered.family_resolutions:
                self.assertTrue(
                    family.family_id.startswith(f"photo-frame-family:{scope_id}:")
                )
                self.assertTrue(set(family.member_observation_ids) <= observations)
                self.assertTrue(set(family.final_observation_ids) <= observations)
                self.assertTrue(set(family.member_transition_ids) <= raw)
                self.assertTrue(
                    all(set(group) <= raw for group in family.member_transition_groups)
                )

        for left, right in zip(observation_sets, observation_sets[1:]):
            self.assertTrue(left.isdisjoint(right))
        for left, right in zip(run_sets, run_sets[1:]):
            self.assertTrue(left.isdisjoint(right))
        for left, right in zip(family_sets, family_sets[1:]):
            self.assertTrue(left.isdisjoint(right))
        for left, right in zip(raw_sets, raw_sets[1:]):
            self.assertTrue(left.isdisjoint(right))

    def test_same_raw_points_in_shifted_slot_scope_get_disjoint_derived_ids(self):
        original_top, original_bottom = _frame_views(
            BoundaryAxis.X,
            multi_peak=True,
        )[0]
        shifted_top = replace(
            original_top,
            domain=replace(
                original_top.domain,
                integer_slot_offset=original_top.domain.integer_slot_offset + 1,
            ),
        )
        shifted_bottom = replace(
            original_bottom,
            domain=replace(
                original_bottom.domain,
                integer_slot_offset=original_bottom.domain.integer_slot_offset + 1,
            ),
        )
        self.assertIs(shifted_top.parent, original_top.parent)
        self.assertIs(shifted_bottom.parent, original_bottom.parent)
        self.assertEqual(
            shifted_top.query.trace_positions_px,
            original_top.query.trace_positions_px,
        )
        self.assertEqual(
            shifted_bottom.query.trace_positions_px,
            original_bottom.query.trace_positions_px,
        )

        original_points = (*original_top.transitions, *original_bottom.transitions)
        shifted_points = (*shifted_top.transitions, *shifted_bottom.transitions)
        self.assertEqual(
            tuple(item.transition_id for item in shifted_points),
            tuple(item.transition_id for item in original_points),
        )
        for shifted, original in zip(shifted_points, original_points, strict=True):
            self.assertIs(shifted, original)

        original_registration = register_photo_frame_cross(
            original_top,
            original_bottom,
            **FRAME_REGISTRATION_LIMITS,
        )
        shifted_registration = register_photo_frame_cross(
            shifted_top,
            shifted_bottom,
            **FRAME_REGISTRATION_LIMITS,
        )
        self.assertEqual(
            shifted_registration.original_transition_ids,
            original_registration.original_transition_ids,
        )
        self.assertNotEqual(
            shifted_registration.scope.scope_id,
            original_registration.scope.scope_id,
        )

        original_observations = {
            item.observation_id for item in original_registration.registered.observations
        }
        shifted_observations = {
            item.observation_id for item in shifted_registration.registered.observations
        }
        original_runs = {
            item.run_id
            for item in (
                *original_registration.registered.top_bindings,
                *original_registration.registered.bottom_bindings,
            )
        }
        shifted_runs = {
            item.run_id
            for item in (
                *shifted_registration.registered.top_bindings,
                *shifted_registration.registered.bottom_bindings,
            )
        }
        original_families = {
            item.family_id for item in original_registration.registered.family_resolutions
        }
        shifted_families = {
            item.family_id for item in shifted_registration.registered.family_resolutions
        }
        self.assertTrue(original_observations.isdisjoint(shifted_observations))
        self.assertTrue(original_runs.isdisjoint(shifted_runs))
        self.assertTrue(original_families.isdisjoint(shifted_families))

    def test_global_input_rejects_scoped_or_foreign_bindings_and_keeps_count(self):
        top_view, _bottom_view = _frame_views(BoundaryAxis.X)[0]
        registration = register_photo_frame_cross(
            *_frame_views(BoundaryAxis.X)[0],
            **FRAME_REGISTRATION_LIMITS,
        )
        scope = registration.scope
        binding = registration.registered.top_bindings[0]
        common = dict(
            template=phase_template(3),
            fixed_height_px=FiniteInterval.exact(100.0),
            lane_reference_trace_px=scope.domain.common_interior_px.center,
            boundary_axis=top_view.query.boundary_axis,
            top_bindings=(binding,),
            registered_trace_coordinates_px=scope.registered_trace_coordinates_px,
        )
        with self.assertRaisesRegex(
            ValueError, "Frame-scoped Cross bindings cannot enter a global fit"
        ):
            TemplateCrossInput(**common)

        scoped = TemplateCrossInput(
            **common,
            photo_frame_measurement_scope=scope,
        )
        self.assertEqual(scoped.template.count, 3)
        self.assertIs(scoped.photo_frame_measurement_scope, scope)

        with self.assertRaises(ValueError):
            TemplateCrossInput(
                **{
                    **common,
                    "top_bindings": (
                        replace(binding, measurement_scope_id="foreign"),
                    ),
                },
                photo_frame_measurement_scope=scope,
            )
        with self.assertRaises(ValueError):
            TemplateCrossInput(
                **{**common, "template": phase_template(1)},
                photo_frame_measurement_scope=scope,
            )

    def test_inferred_opposite_binding_retains_the_frame_scope(self):
        top_view, bottom_view = _frame_views(BoundaryAxis.X)[0]
        registration = register_photo_frame_cross(
            top_view,
            bottom_view,
            **FRAME_REGISTRATION_LIMITS,
        )
        direct = registration.registered.top_bindings[0]
        candidate = _single_candidate_geometry(
            direct,
            fixed_height=FiniteInterval.exact(100.0),
            canonical_height_px=100.0,
            height_inference_basis=CrossHeightInferenceBasis.APERTURE_ASPECT_RATIO,
            longitudinal_projection_authority=(
                unavailable_cross_longitudinal_projection_authority(
                    direct.observation_id
                )
            ),
            source_direction=None,
        )
        fit = _fit_from_candidate(
            candidate,
            template=phase_template(3),
            lane_reference_trace_px=registration.scope.domain.common_interior_px.center,
        )
        self.assertEqual(fit.direct_bindings, (direct,))
        self.assertEqual(len(fit.inferred_bindings), 1)
        inferred = fit.inferred_bindings[0]
        self.assertEqual(inferred.role, BoundaryRole.BOTTOM)
        self.assertEqual(
            inferred.measurement_scope_id,
            registration.scope.scope_id,
        )
        self.assertEqual(inferred.source_observation_ids, (direct.observation_id,))

    def test_membership_children_chain_shared_visits_and_prefix_and_receipt_is_tamperproof(self):
        initial_visits = 4096
        initial_prefix = 128
        first = enumerate_membership_scope(
            **_membership_problem(
                "child-top",
                BoundaryRole.TOP,
                {"A": (10, 20), "B": (10, 30)},
                {"A"},
                remaining_visits=initial_visits,
                retained_scope_prefix_bytes=initial_prefix,
            )
        )
        second = enumerate_membership_scope(
            **_membership_problem(
                "child-bottom",
                BoundaryRole.BOTTOM,
                {"C": (40, 50), "D": (40, 60)},
                {"C"},
                remaining_visits=initial_visits - first.work.visited_count,
                retained_scope_prefix_bytes=initial_prefix + first.retained_bytes,
            )
        )
        self.assertEqual(first.identity_plan.visit_budget, initial_visits)
        self.assertEqual(first.identity_plan.retained_scope_prefix_bytes, initial_prefix)
        self.assertEqual(
            second.identity_plan.visit_budget,
            initial_visits - first.work.visited_count,
        )
        self.assertEqual(
            second.identity_plan.retained_scope_prefix_bytes,
            initial_prefix + first.retained_bytes,
        )

        budgets = tuple(
            MembershipFitBudget(role, 0, 0, 0, 0)
            for role in (BoundaryRole.TOP, BoundaryRole.BOTTOM)
        )
        frozen = tuple(
            sorted(
                (*[atom.observation_id for atom in _membership_problem(
                    "child-top",
                    BoundaryRole.TOP,
                    {"A": (10, 20), "B": (10, 30)},
                    {"A"},
                    remaining_visits=initial_visits,
                    retained_scope_prefix_bytes=initial_prefix,
                )["atoms"]],
                 *[atom.observation_id for atom in _membership_problem(
                    "child-bottom",
                    BoundaryRole.BOTTOM,
                    {"C": (40, 50), "D": (40, 60)},
                    {"C"},
                    remaining_visits=initial_visits,
                    retained_scope_prefix_bytes=initial_prefix,
                )["atoms"]]),
                key=str,
            )
        )
        receipt = MembershipReceipt(
            MembershipState.COMPLETE,
            (first, second),
            budgets,
            frozen,
            initial_visit_budget=initial_visits,
            initial_retained_scope_prefix_bytes=initial_prefix,
        )
        work = CrossRegistrationWorkReceipt(0, 0, 0, membership=receipt)
        self.assertEqual(work.membership, receipt)
        self.assertEqual(
            work.membership_cache_peak_temporary_bytes,
            second.cache_temporary_bytes,
        )

        with self.assertRaises(ValueError):
            replace(receipt, initial_visit_budget=initial_visits - 1)
        with self.assertRaises(ValueError):
            replace(receipt, initial_retained_scope_prefix_bytes=0)


if __name__ == "__main__":
    unittest.main()
