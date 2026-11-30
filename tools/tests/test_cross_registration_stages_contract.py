"""Contracts for deferring canonical Cross registration membership work."""

from __future__ import annotations

from dataclasses import replace
from unittest.mock import patch
import unittest

from tools.tests.photo_geometry_support import make_side_measurement_set
from x5crop.domain import FiniteInterval, ObservationId, PositiveInterval
from x5crop.detection.photo_geometry.model import BoundaryAxis, BoundaryRole
from x5crop.detection.photo_geometry.observation_types import (
    BasicAxisProfile,
    ProfileRun,
)
from x5crop.detection.photo_geometry.template_cross_model import (
    CrossBoundaryFamilyUse,
)
from x5crop.detection.photo_geometry import template_registration as registration
from x5crop.report.read_models import typed_read_model
from x5crop.run_local_identity import source_identity_scope


def _registration_inputs(*, separated: bool = False):
    if separated:
        measurement = make_side_measurement_set(((98.0, 100.0, 102.0),) * 9)
        traces = (0, 1, 2, 500, 501, 502, 1000, 1001, 1002)
        measurement = replace(
            measurement,
            query=replace(measurement.query, trace_positions_px=traces),
            transitions=tuple(
                replace(item, trace_coordinate_px=traces[item.trace_ordinal])
                for item in measurement.transitions
            ),
        )
        groups = (
            tuple(ObservationId(f"transition:{index}:1") for index in range(3, 9)),
            tuple(ObservationId(f"transition:{index}:0") for index in range(3)),
            tuple(ObservationId(f"transition:{index}:2") for index in range(3)),
        )
    else:
        measurement = make_side_measurement_set(((100.0,),) * 12)
        groups = (
            tuple(ObservationId(f"transition:{index}:0") for index in (0, 1, 2)),
        )
    transitions = {item.transition_id: item for item in measurement.transitions}
    runs = tuple(
        ProfileRun(
            run_id=f"staged-registration:{ordinal}",
            coordinate_interval_px=FiniteInterval(
                min(transitions[identity].canonical_coordinate_px for identity in group) - 0.25,
                max(transitions[identity].canonical_coordinate_px for identity in group) + 0.25,
            ),
            transition_ids=group,
            trace_coordinates_px=tuple(
                transitions[identity].trace_coordinate_px for identity in group
            ),
            role_hint=BoundaryRole.TOP,
            qualified_anchor_roles=(BoundaryRole.TOP,),
            support_fraction=len(group) / len(measurement.query.trace_positions_px),
            continuous_support_fraction=0.5,
            fit_residual_px=0.0,
            evidence_strength=10.0,
            pair_qualified=True,
        )
        for ordinal, group in enumerate(groups)
    )
    profile = BasicAxisProfile(
        "cross",
        200,
        measurement.query.trace_positions_px,
        tuple(sorted(runs, key=lambda item: (item.coordinate_interval_px.center, item.run_id))),
    )
    return measurement, profile


def _registration_kwargs(measurement, profile):
    return dict(
        profile=profile,
        top_measurement=measurement,
        bottom_measurement=measurement,
        width_axis=BoundaryAxis.Y,
        height_axis=BoundaryAxis.X,
        height_scale_px_per_mm=PositiveInterval.exact(10.0),
        lane_reference_trace_px=55.0,
    )


def _deferred_with_membership_parent():
    measurement, profile = _registration_inputs(separated=True)
    with source_identity_scope():
        deferred = registration.register_cross_evidence(
            **_registration_kwargs(measurement, profile), defer_membership=True
        )
    # The production owner can receive this exact typed canonical state when
    # a conditional whole-union refit remains unavailable. Keep the fixture
    # immutable and let register_cross_membership own all augmentation.
    family = replace(
        deferred.family_resolutions[0],
        use=CrossBoundaryFamilyUse.CONDITIONAL_PROPOSAL,
        final_observation_ids=(),
    )
    return measurement, replace(deferred, family_resolutions=(family,))


class CrossRegistrationStagesContractTest(unittest.TestCase):
    def test_default_and_deferred_then_completed_are_typed_identical(self):
        measurement, profile = _registration_inputs()
        kwargs = _registration_kwargs(measurement, profile)
        with source_identity_scope():
            default = registration.register_cross_evidence(**kwargs)
        with source_identity_scope():
            deferred = registration.register_cross_evidence(
                **kwargs, defer_membership=True
            )
            completed = registration.register_cross_membership(
                deferred,
                top_measurement=measurement,
                bottom_measurement=measurement,
                width_axis=BoundaryAxis.Y,
                height_axis=BoundaryAxis.X,
                height_scale_px_per_mm=PositiveInterval.exact(10.0),
                lane_reference_trace_px=55.0,
            )
        self.assertEqual(typed_read_model(default), typed_read_model(completed))
        self.assertEqual(
            typed_read_model(replace(default, membership_receipt=None)),
            typed_read_model(deferred),
        )

    def test_defer_returns_after_canonical_registration_without_membership_search(self):
        measurement, profile = _registration_inputs()
        with patch.object(
            registration,
            "register_cross_membership",
            side_effect=AssertionError("defer invoked membership owner"),
        ) as owner:
            deferred = registration.register_cross_evidence(
                **_registration_kwargs(measurement, profile),
                defer_membership=True,
            )
        self.assertIsNone(deferred.membership_receipt)
        owner.assert_not_called()

    def test_membership_budget_and_retained_prefix_are_shared_without_prefix_output(self):
        measurement, deferred = _deferred_with_membership_parent()
        with source_identity_scope():
            limited = registration.register_cross_membership(
                deferred,
                top_measurement=measurement,
                bottom_measurement=measurement,
                width_axis=BoundaryAxis.Y,
                height_axis=BoundaryAxis.X,
                height_scale_px_per_mm=PositiveInterval.exact(10.0),
                lane_reference_trace_px=55.0,
                maximum_membership_visits=0,
                initial_retained_scope_prefix_bytes=777,
            )
        receipt = limited.membership_receipt
        self.assertIsNotNone(receipt)
        self.assertEqual(receipt.initial_visit_budget, 0)
        self.assertEqual(receipt.initial_retained_scope_prefix_bytes, 777)
        self.assertEqual(receipt.scopes[0].work.visited_count, 0)
        self.assertEqual(receipt.state.value, "search_bound_exceeded")
        self.assertEqual(limited.family_resolutions, deferred.family_resolutions)
        self.assertEqual(limited.fit_attempt_count, deferred.fit_attempt_count)

    def test_complete_membership_materializes_once_and_rejects_duplicate_owner(self):
        measurement, deferred = _deferred_with_membership_parent()
        with source_identity_scope():
            completed = registration.register_cross_membership(
                deferred,
                top_measurement=measurement,
                bottom_measurement=measurement,
                width_axis=BoundaryAxis.Y,
                height_axis=BoundaryAxis.X,
                height_scale_px_per_mm=PositiveInterval.exact(10.0),
                lane_reference_trace_px=55.0,
            )
        self.assertIsNotNone(completed.membership_receipt)
        self.assertEqual(completed.membership_receipt.state.value, "complete")
        self.assertGreater(completed.fit_attempt_count, deferred.fit_attempt_count)
        with self.assertRaises(ValueError):
            registration.register_cross_membership(
                completed,
                top_measurement=measurement,
                bottom_measurement=measurement,
                width_axis=BoundaryAxis.Y,
                height_axis=BoundaryAxis.X,
                height_scale_px_per_mm=PositiveInterval.exact(10.0),
                lane_reference_trace_px=55.0,
            )

    def test_defer_membership_requires_exact_bool(self):
        measurement, profile = _registration_inputs()
        kwargs = _registration_kwargs(measurement, profile)
        for value in (1, 0, None, "false"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                registration.register_cross_evidence(
                    **kwargs, defer_membership=value
                )

    def test_membership_allowances_reject_invalid_types_and_values(self):
        measurement, deferred = _deferred_with_membership_parent()
        kwargs = dict(
            registered=deferred,
            top_measurement=measurement,
            bottom_measurement=measurement,
            width_axis=BoundaryAxis.Y,
            height_axis=BoundaryAxis.X,
            height_scale_px_per_mm=PositiveInterval.exact(10.0),
            lane_reference_trace_px=55.0,
        )
        for field, values in (
            ("maximum_membership_visits", (-1, True, 4097)),
            ("initial_retained_scope_prefix_bytes", (-1, True)),
            ("maximum_runs_per_role", (0, True)),
        ):
            for value in values:
                with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                    registration.register_cross_membership(
                        **kwargs, **{field: value}
                    )

    def test_over_bound_original_runs_are_not_materializable(self):
        measurement, over_bound_profile = _registration_inputs(separated=True)
        # The profile has three qualified top runs above a one-run bound.
        over_bound = registration.register_cross_evidence(
            **_registration_kwargs(measurement, over_bound_profile),
            maximum_runs_per_role=1,
            defer_membership=True,
        )
        default_over_bound = registration.register_cross_evidence(
            **_registration_kwargs(measurement, over_bound_profile),
            maximum_runs_per_role=1,
        )
        self.assertGreater(over_bound.registered_top_run_count, 1)
        self.assertIsNone(over_bound.membership_receipt)
        self.assertEqual(typed_read_model(default_over_bound), typed_read_model(over_bound))
        with self.assertRaises(ValueError):
            registration.register_cross_membership(
                over_bound,
                top_measurement=measurement,
                bottom_measurement=measurement,
                width_axis=BoundaryAxis.Y,
                height_axis=BoundaryAxis.X,
                height_scale_px_per_mm=PositiveInterval.exact(10.0),
                lane_reference_trace_px=55.0,
                maximum_runs_per_role=1,
            )

    def test_empty_registration_can_defer_but_never_invents_membership_work(self):
        measurement, _ = _registration_inputs()
        empty = BasicAxisProfile(
            "cross",
            200,
            measurement.query.trace_positions_px,
            (),
        )
        kwargs = _registration_kwargs(measurement, empty)
        with source_identity_scope():
            deferred = registration.register_cross_evidence(
                **kwargs, defer_membership=True
            )
            completed = registration.register_cross_membership(
                deferred,
                top_measurement=measurement,
                bottom_measurement=measurement,
                width_axis=BoundaryAxis.Y,
                height_axis=BoundaryAxis.X,
                height_scale_px_per_mm=PositiveInterval.exact(10.0),
                lane_reference_trace_px=55.0,
            )
        self.assertIsNone(deferred.membership_receipt)
        self.assertEqual(completed.membership_receipt.scopes, ())
        self.assertEqual(completed.membership_receipt.original_observation_ids, ())


if __name__ == "__main__":
    unittest.main()
