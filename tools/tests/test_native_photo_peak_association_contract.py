"""Contracts for the independent native-photo raw-peak association owner."""

from dataclasses import replace
import math
from types import SimpleNamespace
import unittest

from tools.tests.test_photo_frame_polarity_tracking_contract import _case, _mixed
from x5crop.domain import FiniteInterval, ObservationId
from x5crop.run_local_identity import source_identity_scope
from x5crop.detection.photo_geometry import native_photo_peak_association as owner
from x5crop.detection.photo_geometry.line_observations import (
    PhotoBoundaryObservation,
    PhysicalLineRegion,
    RobustLineFitReceipt,
    SourceCoordinateLine,
)
from x5crop.detection.photo_geometry.model import (
    BoundaryAxis,
    BoundaryRole,
    PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC,
)
from x5crop.detection.photo_geometry.physical_trace_association import (
    PhysicalAssociationState,
    PhysicalTracePeak,
    associate_physical_trace_peaks,
)
from x5crop.detection.photo_geometry.template_cross_model import CrossRoleBinding


def _reference(view):
    return view.domain.common_interior_px.center


def _association_bounds(view):
    return dict(
        reference_trace_px=_reference(view),
        connection_px=SPEC.line_connection_allowance_px(
            view.query.boundary_axis_scale_px_per_mm.maximum,
        ),
        maximum_slope=math.tan(math.radians(SPEC.maximum_measurable_line_angle_degrees)),
        maximum_missing_lattice_steps=SPEC.maximum_missing_lattice_steps,
    )


def _replace_view_transition(view, predicate, replacement):
    parent = replace(
        view.parent,
        transitions=tuple(
            replacement if predicate(item) else item
            for item in view.parent.transitions
        ),
    )
    return replace(view, parent=parent)


def _binding_and_observation(view, association, role, path_index):
    raw = {item.transition_id: item for item in view.transitions}
    path = association.result.paths[path_index]
    points = tuple(raw[identity] for identity in path)
    traces = tuple(sorted(item.trace_coordinate_px for item in points))
    intervals = tuple(
        raw[identity].physical_position_interval_px
        for identity in path
    )
    position = FiniteInterval(
        min(item.minimum for item in intervals),
        max(item.maximum for item in intervals),
    )
    reference = _reference(view)
    physical = PhysicalLineRegion(
        reference,
        ((position.minimum, 0.0), (position.maximum, 0.0)),
    )
    observation_id = ObservationId(
        f"native-contract:{role.value}:{path_index}"
    )
    transition_ids = tuple(sorted(path, key=str))
    receipt = RobustLineFitReceipt(
        "scipy_least_squares_huber", True, 1, 1, 0.0, 0.0,
    )
    observation = PhotoBoundaryObservation(
        observation_id=observation_id,
        role=role,
        line=SourceCoordinateLine(
            1.0,
            0.0,
            position.center,
            FiniteInterval(traces[0], traces[-1]),
            BoundaryAxis.X,
        ),
        offset_interval_px=position,
        fit_residual_px=0.0,
        angle_interval_degrees=FiniteInterval(-1.0, 1.0),
        trace_support_count=len(points),
        queried_trace_count=len(view.query.trace_positions_px),
        independent_support_region_count=3,
        continuous_support_fraction=1.0,
        transition_ids=transition_ids,
        fit_receipt=receipt,
        left_background_preference_fraction=1.0,
        right_background_preference_fraction=0.0,
        fit_angle_interval_degrees=FiniteInterval(0.0, 0.0),
        source_spanning_continuous=True,
        trace_coordinates_px=traces,
        trace_position_intervals_px=intervals,
        physical_line_region=physical,
    )
    binding = CrossRoleBinding(
        role=role,
        run_id=f"native-contract-run:{role.value}:{path_index}",
        observation_id=observation_id,
        coordinate_interval_px=position,
        trace_coordinates_px=traces,
        support_fraction=1.0,
        continuous_support_fraction=1.0,
        fit_residual_px=0.0,
        fit_interval_px=position,
        full_interval_px=position,
        canonical_direction_degrees=0.0,
        fit_direction_interval_degrees=FiniteInterval(0.0, 0.0),
        full_direction_interval_degrees=FiniteInterval(0.0, 0.0),
        source_observation_ids=transition_ids,
        independent_support_region_count=3,
        source_spanning_continuous=True,
        role_authorized=True,
        trace_position_intervals_px=intervals,
        physical_line_region=physical,
        measurement_scope_id="native-contract-scope",
    )
    return observation, binding


def _registered_for(top_view, top_association, bottom_view, bottom_association):
    observations = []
    top_bindings = []
    bottom_bindings = []
    for view, association, role, bindings in (
        (top_view, top_association, BoundaryRole.TOP, top_bindings),
        (bottom_view, bottom_association, BoundaryRole.BOTTOM, bottom_bindings),
    ):
        for path_index in association.eligible_path_indices:
            observation, binding = _binding_and_observation(
                view, association, role, path_index,
            )
            observations.append(observation)
            bindings.append(binding)
    return SimpleNamespace(
        observations=tuple(observations),
        top_bindings=tuple(top_bindings),
        bottom_bindings=tuple(bottom_bindings),
    )


def _with_registered(registered, *, observations=None, top_bindings=None, bottom_bindings=None):
    return SimpleNamespace(
        observations=registered.observations if observations is None else tuple(observations),
        top_bindings=registered.top_bindings if top_bindings is None else tuple(top_bindings),
        bottom_bindings=registered.bottom_bindings if bottom_bindings is None else tuple(bottom_bindings),
    )


class NativePhotoPeakAssociationContractTest(unittest.TestCase):
    def test_complete_native_paths_recover_nearest_omitted_raw_line_and_preserve_old_regions(self):
        with source_identity_scope():
            view = _case()
            original = _mixed(view)
            combined, association = owner.add_native_photo_peak_regions(
                view, original, reference_trace_px=_reference(view),
            )
        self.assertTrue(association.complete)
        self.assertEqual(tuple(combined[:len(original)]), original)
        self.assertTrue(all(a is b for a, b in zip(combined, original)))
        self.assertEqual(association.result.queried_traces, view.query.trace_positions_px)
        native = owner._native_eligible_peaks(view)
        self.assertTrue(native)
        self.assertTrue(all(isinstance(item, PhysicalTracePeak) for item in native))
        self.assertEqual(
            set(association.result.input_transition_ids),
            {item.transition_id for item in native},
        )
        paths = {frozenset(path) for path in association.result.paths}
        inner = frozenset(
            item.transition_id for item in view.transitions
            if ":inner:" in str(item.transition_id)
        )
        stable = frozenset(
            item.transition_id for item in view.transitions
            if ":stable:" in str(item.transition_id)
        )
        self.assertTrue(inner)
        self.assertTrue(stable)
        self.assertIn(inner, paths)
        self.assertIn(stable, paths)
        self.assertTrue(all(len(path) == len(view.query.trace_positions_px) for path in paths))

    def test_weak_nearby_same_sign_noise_does_not_shrink_the_registered_lattice(self):
        clean = _case()
        opposite = next(
            item for item in clean.transitions
            if ":opposite:" in str(item.transition_id)
        )
        texture = replace(
            opposite.native_background_texture,
            left_texture_mean=1.0,
            right_texture_mean=4.0,
        )
        weak = replace(
            opposite,
            polarity=1,
            gradient_z=0.0,
            native_background_texture=texture,
        )
        noisy = _replace_view_transition(
            clean, lambda item: item is opposite, weak,
        )
        with source_identity_scope():
            _, clean_association = owner.add_native_photo_peak_regions(
                clean, (), reference_trace_px=_reference(clean),
            )
            _, noisy_association = owner.add_native_photo_peak_regions(
                noisy, (), reference_trace_px=_reference(noisy),
            )
        self.assertFalse(owner._eligible_peak(weak, -1))
        self.assertNotIn(weak.transition_id, noisy_association.result.input_transition_ids)
        self.assertEqual(
            noisy_association.result.queried_traces,
            clean.query.trace_positions_px,
        )
        self.assertEqual(noisy_association.result.paths, clean_association.result.paths)

    def test_wrong_background_and_missing_native_fact_cannot_create_native_candidates(self):
        wrong = _case(wrong_background=True)
        with source_identity_scope():
            original = ()
            combined, association = owner.add_native_photo_peak_regions(
                wrong, original, reference_trace_px=_reference(wrong),
            )
        self.assertIs(combined, original)
        self.assertEqual(association.result.input_transition_ids, ())
        self.assertEqual(association.result.paths, ())

        complete = _case()
        point = next(
            item for item in complete.transitions
            if ":inner:" in str(item.transition_id)
        )
        missing_native = replace(point, native_background_texture=None)
        self.assertFalse(owner._eligible_peak(missing_native, -1))

    def test_two_registered_support_regions_cannot_satisfy_three_region_majority(self):
        view = _case()
        native = owner._native_eligible_peaks(view)
        self.assertEqual({item.spatial_region_index for item in native}, {0, 1, 2})
        dropped_region = max(item.spatial_region_index for item in native)
        partial = tuple(
            item for item in native if item.spatial_region_index != dropped_region
        )
        result = associate_physical_trace_peaks(
            partial, view.query.trace_positions_px, **_association_bounds(view),
        )
        self.assertEqual(result.state, PhysicalAssociationState.COMPLETE)
        self.assertEqual(result.paths, ())
        self.assertEqual(
            set(result.input_transition_ids),
            {item.transition_id for item in partial},
        )

    def test_real_bound_exceeded_result_keeps_failure_and_never_emits_a_success_prefix(self):
        view = _case()
        native = owner._native_eligible_peaks(view)
        dense = tuple(
            replace(
                item,
                transition_id=ObservationId(f"native-bound:{slot}:{item.transition_id}"),
                canonical_coordinate_px=item.canonical_coordinate_px + 0.01 * slot,
            )
            for item in native
            for slot in (0, 1)
        )
        result = associate_physical_trace_peaks(
            dense, view.query.trace_positions_px, **_association_bounds(view),
        )
        self.assertEqual(result.state, PhysicalAssociationState.BOUND_EXCEEDED)
        self.assertEqual(result.paths, ())
        self.assertIsInstance(result.failure_reason, str)
        self.assertTrue(result.failure_reason)
        retained = owner.NativePhotoPeakAssociation(result, (), False)
        self.assertIs(retained.result, result)
        self.assertFalse(retained.complete)

    def test_parent_validation_rejects_foreign_lattice_id_and_dropped_eligible_path(self):
        view = _case()
        with source_identity_scope():
            _, association = owner.add_native_photo_peak_regions(
                view, (), reference_trace_px=_reference(view),
            )
        self.assertGreaterEqual(len(association.eligible_path_indices), 2)
        owner.validate_native_photo_peak_association(
            association,
            view.parent,
            registered_traces=view.query.trace_positions_px,
            reference_trace_px=_reference(view),
        )
        foreign_lattice = (*view.query.trace_positions_px[:-1], view.query.trace_positions_px[-1] + 1)
        with self.assertRaises(ValueError):
            owner.validate_native_photo_peak_association(
                association,
                view.parent,
                registered_traces=foreign_lattice,
                reference_trace_px=_reference(view),
            )

        first = next(
            item for item in view.parent.transitions
            if item.transition_id in association.result.input_transition_ids
        )
        foreign_measurement = replace(
            view.parent,
            transitions=tuple(
                replace(item, transition_id=ObservationId("foreign:native:id"))
                if item is first else item
                for item in view.parent.transitions
            ),
        )
        with self.assertRaises(ValueError):
            owner.validate_native_photo_peak_association(
                association,
                foreign_measurement,
                registered_traces=view.query.trace_positions_px,
                reference_trace_px=_reference(view),
            )

        dropped = replace(
            association,
            eligible_path_indices=association.eligible_path_indices[:-1],
        )
        with self.assertRaises(ValueError):
            owner.validate_native_photo_peak_association(
                dropped,
                view.parent,
                registered_traces=view.query.trace_positions_px,
                reference_trace_px=_reference(view),
            )

    def test_registered_coverage_requires_complete_nonconditional_native_raw_unions(self):
        with source_identity_scope():
            top_view = _case(role=BoundaryRole.TOP)
            bottom_view = _case(role=BoundaryRole.BOTTOM)
            _, top_association = owner.add_native_photo_peak_regions(
                top_view, (), reference_trace_px=_reference(top_view),
            )
            _, bottom_association = owner.add_native_photo_peak_regions(
                bottom_view, (), reference_trace_px=_reference(bottom_view),
            )
        registered = _registered_for(
            top_view, top_association, bottom_view, bottom_association,
        )
        associations = (top_association, bottom_association)
        self.assertTrue(owner.native_photo_peak_paths_registered(associations, registered))

        conditional = replace(
            registered.top_bindings[0],
            conditional_family_ids=("conditional-family",),
        )
        self.assertFalse(owner.native_photo_peak_paths_registered(
            associations,
            _with_registered(registered, top_bindings=(conditional, *registered.top_bindings[1:])),
        ))

        for field, value in (
            ("role_authorized", False),
            ("independent_support_region_count", 2),
            ("source_spanning_continuous", False),
            ("physical_line_region", None),
        ):
            with self.subTest(field=field):
                binding = replace(registered.top_bindings[0], **{field: value})
                self.assertFalse(owner.native_photo_peak_paths_registered(
                    associations,
                    _with_registered(
                        registered,
                        top_bindings=(binding, *registered.top_bindings[1:]),
                    ),
                ))

        observation = registered.observations[0]
        fragment = replace(
            observation,
            transition_ids=observation.transition_ids[:1],
            trace_support_count=1,
            trace_coordinates_px=observation.trace_coordinates_px[:1],
            trace_position_intervals_px=observation.trace_position_intervals_px[:1],
        )
        self.assertFalse(owner.native_photo_peak_paths_registered(
            associations,
            _with_registered(
                registered,
                observations=(fragment, *registered.observations[1:]),
            ),
        ))


if __name__ == "__main__":
    unittest.main()
