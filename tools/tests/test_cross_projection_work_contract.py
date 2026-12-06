from __future__ import annotations

from dataclasses import replace
from unittest import TestCase
from unittest.mock import patch

from tools.tests.cross_fixture_support import (
    registration_bottom_measurement,
    registration_top_anchor,
)
from tools.tests.photo_geometry_support import make_side_measurement_set
from tools.tests.test_cross_registration_stages_contract import (
    _deferred_with_membership_parent,
)
from x5crop.domain import FiniteInterval, PositiveInterval
from x5crop.detection.photo_geometry import template_registration as registration
from x5crop.detection.photo_geometry.boundary_fitting import (
    fit_format_bound_boundary_observation,
)
from x5crop.detection.photo_geometry.line_observations import (
    PhysicalLineRegion,
)
from x5crop.detection.photo_geometry.model import BoundaryAxis, BoundaryRole
from x5crop.detection.photo_geometry.observation_types import (
    BasicAxisProfile,
    ProfileRun,
)
from x5crop.detection.photo_geometry.template_registration import (
    CrossRegistrationWorkReceipt,
    LocalCrossRefinementScope,
    LocalCrossRefinementTraceSelection,
    RegisteredCrossEvidence,
)
from x5crop.run_local_identity import source_identity_scope


class CrossProjectionWorkContractTest(TestCase):
    @staticmethod
    def _initial_profile(measurement) -> BasicAxisProfile:
        transitions = measurement.transitions
        transition_ids = tuple(item.transition_id for item in transitions)
        run = ProfileRun(
            run_id="projection-work:initial",
            coordinate_interval_px=FiniteInterval(99.75, 100.25),
            transition_ids=transition_ids,
            trace_coordinates_px=tuple(item.trace_coordinate_px for item in transitions),
            role_hint=BoundaryRole.TOP,
            qualified_anchor_roles=(BoundaryRole.TOP,),
            support_fraction=1.0,
            continuous_support_fraction=1.0,
            fit_residual_px=0.0,
            evidence_strength=10.0,
            pair_qualified=True,
        )
        return BasicAxisProfile(
            "cross",
            200,
            measurement.query.trace_positions_px,
            (run,),
        )

    @classmethod
    def _initial_registration(cls, *, joint: bool, duplicate: bool = False):
        measurement = make_side_measurement_set(((100.0,),) * 6)
        profile = cls._initial_profile(measurement)
        with source_identity_scope():
            observation = fit_format_bound_boundary_observation(
                measurement,
                transition_ids=tuple(item.transition_id for item in measurement.transitions),
                role=BoundaryRole.TOP,
                source_axis_long=BoundaryAxis.Y,
                boundary_axis_scale_px_per_mm=PositiveInterval.exact(10.0),
                minimum_independent_support_regions=1,
            )
            assert observation is not None
            if not joint:
                observation = replace(observation, physical_line_region=None)

            def passthrough(values, **_kwargs):
                return (*values, *values) if duplicate else values, 0, (), 0, ()

            with patch.object(
                registration,
                "fit_format_bound_boundary_observation",
                return_value=observation,
            ), patch.object(
                registration,
                "_merge_registered_cross_families",
                side_effect=passthrough,
            ):
                registered = registration.register_cross_evidence(
                    profile=profile,
                    top_measurement=measurement,
                    bottom_measurement=measurement,
                    width_axis=BoundaryAxis.Y,
                    height_axis=BoundaryAxis.X,
                    height_scale_px_per_mm=PositiveInterval.exact(10.0),
                    lane_reference_trace_px=25.0,
                    defer_membership=True,
                )
        return registered

    def test_initial_registration_counts_joint_vertices_but_not_missing_joint(self):
        joint = self._initial_registration(joint=True)
        self.assertEqual(joint.native_position_projection_count, 1)
        self.assertEqual(
            joint.native_position_projection_vertex_count,
            len(joint.observations[0].physical_line_region.vertices),
        )
        self.assertEqual(
            joint.work_receipt.native_position_projection_work_bound,
            64 * joint.native_position_projection_count
            + 16 * joint.native_position_projection_vertex_count,
        )

        without_joint = self._initial_registration(joint=False)
        self.assertEqual(without_joint.native_position_projection_count, 0)
        self.assertEqual(without_joint.native_position_projection_vertex_count, 0)
        self.assertEqual(without_joint.work_receipt.native_position_projection_work_bound, 0)

    def test_repeated_native_identity_uses_one_projection_and_the_same_result(self):
        normal = self._initial_registration(joint=True)
        repeated = self._initial_registration(joint=True, duplicate=True)
        self.assertEqual(repeated, normal)

    def test_membership_increment_counts_each_new_deduplicated_union(self):
        measurement, deferred = _deferred_with_membership_parent()
        joint = PhysicalLineRegion(
            reference_trace_px=55.0,
            vertices=((100.0, -0.1), (101.0, -0.1), (101.0, 0.1)),
        )
        original_complete = registration.complete_boundary_family_proposal
        original_fit = registration.fit_boundary_family

        def complete_with_joint(fitted):
            proposal, receipt = original_complete(fitted)
            if proposal is not None:
                proposal = replace(proposal, physical_line_region=joint)
            return proposal, receipt

        def fit_with_joint(*args, **kwargs):
            fitted = original_fit(*args, **kwargs)
            proposal = fitted.canonical_observation
            if proposal is not None:
                fitted = replace(
                    fitted,
                    canonical_observation=replace(proposal, physical_line_region=joint),
                )
            return fitted

        with source_identity_scope(), patch.object(
            registration,
            "complete_boundary_family_proposal",
            side_effect=complete_with_joint,
        ), patch.object(
            registration,
            "fit_boundary_family",
            side_effect=fit_with_joint,
        ):
            completed = registration.register_cross_membership(
                deferred,
                top_measurement=measurement,
                bottom_measurement=measurement,
                width_axis=BoundaryAxis.Y,
                height_axis=BoundaryAxis.X,
                height_scale_px_per_mm=PositiveInterval.exact(10.0),
                lane_reference_trace_px=55.0,
            )

        additional_union_count = completed.membership_receipt.fit_budgets[0].additional_union_count
        self.assertGreater(additional_union_count, 0)
        self.assertEqual(
            completed.native_position_projection_count,
            deferred.native_position_projection_count + additional_union_count,
        )
        self.assertEqual(
            completed.native_position_projection_vertex_count,
            deferred.native_position_projection_vertex_count
            + additional_union_count * len(joint.vertices),
        )

    @staticmethod
    def _local_scope(*, conflicting_direction: bool) -> tuple[object, LocalCrossRefinementScope]:
        measurement = registration_bottom_measurement(((100.0,),) * 6)
        with source_identity_scope():
            observation = fit_format_bound_boundary_observation(
                measurement,
                transition_ids=tuple(item.transition_id for item in measurement.transitions),
                role=BoundaryRole.BOTTOM,
                source_axis_long=BoundaryAxis.Y,
                boundary_axis_scale_px_per_mm=PositiveInterval.exact(10.0),
                minimum_independent_support_regions=3,
            )
            assert observation is not None
            run = registration._canonical_cross_run(observation, measurement)
            binding = registration.CrossRoleBinding.from_measurement(
                run,
                observation,
                lane_reference_trace_px=25.0,
                boundary_axis=BoundaryAxis.X,
            )
            if conflicting_direction:
                binding = replace(
                    binding,
                    canonical_direction_degrees=1.5,
                    fit_direction_interval_degrees=FiniteInterval(1.4, 1.6),
                    full_direction_interval_degrees=FiniteInterval(1.0, 2.0),
                    observed_direction_interval_degrees=FiniteInterval(0.5, 2.5),
                )
            selections = tuple(
                LocalCrossRefinementTraceSelection(
                    item.trace_coordinate_px,
                    item.transition_id,
                    False,
                )
                for item in measurement.transitions
            )
            scope = LocalCrossRefinementScope(
                registration_top_anchor(),
                measurement.query.query_id,
                True,
                selections,
                (),
                observation,
                binding,
            )
        return measurement, scope

    @staticmethod
    def _run_local(registered, measurement, scope):
        with source_identity_scope(), patch.object(
            registration,
            "local_cross_refinement_anchors",
            return_value=(scope.anchor,),
        ), patch.object(
            registration,
            "evaluate_local_cross_refinement",
            return_value=scope,
        ):
            return registration.register_template_local_cross_refinements(
                registered,
                top_measurement=measurement,
                bottom_measurement=measurement,
                width_axis=BoundaryAxis.Y,
                height_axis=BoundaryAxis.X,
                height_scale_px_per_mm=PositiveInterval.exact(10.0),
                lane_reference_trace_px=25.0,
                fixed_height_px=FiniteInterval(79.0, 81.0),
                canonical_height_px=80.0,
                longitudinal_support_domain_groups_px=((
                    FiniteInterval(0.0, 15.0),
                    FiniteInterval(15.1, 35.0),
                    FiniteInterval(35.1, 50.0),
                ),),
            )

    def test_local_failed_scope_still_charges_fitted_joint(self):
        measurement, scope = self._local_scope(conflicting_direction=True)
        base = RegisteredCrossEvidence(
            top_bindings=(scope.anchor,),
            bottom_bindings=(),
            observations=(),
            fit_attempt_count=0,
        )
        refined = self._run_local(base, measurement, scope)
        self.assertFalse(scope.can_register)
        self.assertEqual(refined.observations, ())
        self.assertEqual(refined.native_position_projection_count, 1)
        self.assertEqual(
            refined.native_position_projection_vertex_count,
            len(scope.fitted_observation.physical_line_region.vertices),
        )

    def test_local_duplicate_observation_id_charges_each_executed_scope(self):
        measurement, scope = self._local_scope(conflicting_direction=False)
        base = RegisteredCrossEvidence(
            top_bindings=(scope.anchor,),
            bottom_bindings=(),
            observations=(),
            fit_attempt_count=0,
        )
        first = self._run_local(base, measurement, scope)
        second = self._run_local(first, measurement, scope)
        self.assertEqual(len(first.observations), 1)
        self.assertEqual(len(second.observations), 1)
        self.assertEqual(second.local_refinement_scope_count, 2)
        self.assertEqual(len(second.local_refinement_scopes), 2)
        self.assertEqual(second.native_position_projection_count, 2)
        self.assertEqual(
            second.native_position_projection_vertex_count,
            2 * len(scope.fitted_observation.physical_line_region.vertices),
        )

    def test_projection_counters_are_strict_nonnegative_ints(self):
        registered = RegisteredCrossEvidence((), (), (), 0)
        receipt = CrossRegistrationWorkReceipt(0, 0, 0)
        for owner in (registered, receipt):
            for field in (
                "native_position_projection_count",
                "native_position_projection_vertex_count",
            ):
                for value in (-1, True, 1.0, None):
                    with self.subTest(owner=type(owner).__name__, field=field, value=value):
                        with self.assertRaises(ValueError):
                            replace(owner, **{field: value})

        counted = replace(
            receipt,
            native_position_projection_count=2,
            native_position_projection_vertex_count=5,
        )
        self.assertEqual(counted.native_position_projection_work_bound, 208)


if __name__ == "__main__":
    import unittest

    unittest.main()
