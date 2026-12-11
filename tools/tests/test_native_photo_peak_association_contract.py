"""Contracts for the independent native-photo raw-peak association owner."""

from dataclasses import replace
import math
import unittest

from tools.tests.test_photo_frame_cross_scope_contract import (
    FRAME_REGISTRATION_LIMITS,
    _rename_bottom_measurement,
)
from tools.tests.test_photo_frame_polarity_tracking_contract import _case, _mixed
from x5crop.domain import FiniteInterval, ObservationId
from x5crop.run_local_identity import source_identity_scope
from x5crop.detection.photo_geometry import native_photo_peak_association as owner
from x5crop.detection.photo_geometry.model import (
    BoundaryRole,
    PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC,
    spatial_support_region_index,
)
from x5crop.detection.photo_geometry.physical_trace_association import (
    PhysicalAssociationState,
    PhysicalTracePeak,
    associate_physical_trace_peaks,
)
from x5crop.detection.photo_geometry.template_photo_frame_measurement import (
    PhotoFrameMeasurementView,
)
from x5crop.detection.photo_geometry.template_photo_frame_registration import (
    register_photo_frame_cross,
)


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


def _real_frame_registration():
    """Register the complete pair through the production Frame owner."""

    top_view = _case(role=BoundaryRole.TOP)
    bottom_parent = _rename_bottom_measurement(
        _case(role=BoundaryRole.BOTTOM).parent,
    )
    bottom_view = PhotoFrameMeasurementView(bottom_parent, top_view.domain)
    with source_identity_scope():
        registration = register_photo_frame_cross(
            top_view,
            bottom_view,
            **FRAME_REGISTRATION_LIMITS,
        )
    return top_view, bottom_view, registration


def _path_binding(association, registered, bindings):
    """Find the real registered observation for one eligible native path."""

    observations = {
        item.observation_id: item for item in registered.observations
    }
    for path_index in association.eligible_path_indices:
        wanted = frozenset(association.result.paths[path_index])
        matches = tuple(
            binding for binding in bindings
            if frozenset(observations[binding.observation_id].transition_ids)
            == wanted
        )
        if len(matches) == 1:
            binding = matches[0]
            return (
                path_index,
                wanted,
                observations[binding.observation_id],
                binding,
            )
    raise AssertionError("real registration did not retain one native path")


def _replace_registered_pair(registered, observation, binding):
    """Replace one real observation/binding while retaining typed ownership."""

    observations = tuple(
        observation if item.observation_id == observation.observation_id else item
        for item in registered.observations
    )

    def replace_binding(item):
        return binding if item.observation_id == binding.observation_id else item

    return replace(
        registered,
        observations=observations,
        top_bindings=tuple(replace_binding(item) for item in registered.top_bindings),
        bottom_bindings=tuple(replace_binding(item) for item in registered.bottom_bindings),
    )


def _remove_internal_trace(view, observation, binding, *, complete):
    """Keep a real line's endpoints and update raw trace provenance together."""

    points = {
        item.transition_id: item
        for item in view.transitions
        if item.transition_id in observation.transition_ids
    }
    ordered = tuple(
        sorted(
            observation.transition_ids,
            key=lambda identity: points[identity].trace_coordinate_px,
        )
    )
    if len(ordered) < 3:
        raise AssertionError("native path must contain an internal trace")
    dropped = ordered[len(ordered) // 2]
    retained_ids = tuple(
        identity for identity in observation.transition_ids if identity != dropped
    )
    retained_points = tuple(
        points[identity] for identity in ordered if identity != dropped
    )
    traces = tuple(item.trace_coordinate_px for item in retained_points)
    intervals = tuple(
        item.physical_position_interval_px for item in retained_points
    )
    retained_count = len(traces)
    observation_updates = dict(
        transition_ids=retained_ids,
        trace_support_count=retained_count,
        trace_coordinates_px=traces,
        trace_position_intervals_px=intervals,
    )
    binding_updates = dict(
        trace_coordinates_px=traces,
        trace_position_intervals_px=intervals,
        support_fraction=(
            binding.support_fraction * retained_count / len(ordered)
        ),
    )
    if not complete:
        observation_updates.update(
            independent_support_region_count=1,
            source_spanning_continuous=False,
            physical_line_region=None,
            continuous_support_fraction=0.0,
        )
        binding_updates.update(
            independent_support_region_count=1,
            source_spanning_continuous=False,
            physical_line_region=None,
            continuous_support_fraction=0.0,
        )
    return replace(observation, **observation_updates), replace(binding, **binding_updates)


def _local_fragment(view, observation, binding):
    """Retain only one real native support region as a typed local fragment."""

    native = {
        item.transition_id: item
        for item in owner._native_eligible_peaks(view)
    }
    selected = tuple(
        identity for identity in observation.transition_ids
        if native[identity].spatial_region_index == 0
    )
    if not selected:
        raise AssertionError("real native path lacks a local support region")
    points = tuple(
        sorted((native[identity] for identity in selected),
               key=lambda item: item.trace_coordinate_px)
    )
    traces = tuple(item.trace_coordinate_px for item in points)
    intervals = tuple(item.physical_position_interval_px for item in points)
    count = len(traces)
    fragment_observation = replace(
        observation,
        transition_ids=selected,
        trace_support_count=count,
        independent_support_region_count=1,
        continuous_support_fraction=0.0,
        source_spanning_continuous=False,
        trace_coordinates_px=traces,
        trace_position_intervals_px=intervals,
        physical_line_region=None,
    )
    fragment_binding = replace(
        binding,
        trace_coordinates_px=traces,
        trace_position_intervals_px=intervals,
        support_fraction=(
            binding.support_fraction * count / len(observation.transition_ids)
        ),
        continuous_support_fraction=0.0,
        independent_support_region_count=1,
        source_spanning_continuous=False,
        physical_line_region=None,
    )
    return fragment_observation, fragment_binding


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

    def test_disconnected_terminal_pair_retains_both_complete_prefix_extensions(self):
        traces = tuple(range(10, 81, 10))
        coordinates = (50, 50, 50, 50, 50, 50, 49, 51)
        peaks = tuple(PhysicalTracePeak('query', ObservationId(f'peak:{i}'), i, trace, value,
            FiniteInterval(value-2, value+2), 1, 'left', spatial_support_region_index(traces,trace))
            for i,(trace,value) in enumerate(zip(traces,coordinates,strict=True)))

        result = associate_physical_trace_peaks(peaks,traces,reference_trace_px=45,connection_px=1,
                                                maximum_slope=.05,maximum_missing_lattice_steps=1)

        expected = tuple(tuple(item.transition_id for item in (*peaks[:6],end)) for end in peaks[6:])
        self.assertEqual(result.state,PhysicalAssociationState.COMPLETE)
        self.assertEqual(result.paths,expected)
        self.assertLess(result.work.charged_work,5*len(peaks)**2)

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
        top_view, bottom_view, registration = _real_frame_registration()
        registered = registration.registered
        associations = registration.peak_associations
        self.assertEqual(len(associations), 2)
        self.assertTrue(registration.peak_associations_complete)
        # The fixture has three separated real direct lines per role.  No
        # family/proposal object is needed to make the complete positive.
        self.assertEqual(registered.family_resolutions, ())
        self.assertTrue(owner.native_photo_peak_paths_registered(associations, registered))

        top_association = associations[0]
        _path_index, wanted, observation, binding = _path_binding(
            top_association, registered, registered.top_bindings,
        )
        self.assertEqual(frozenset(observation.transition_ids), wanted)
        self.assertEqual(observation.independent_support_region_count, 3)
        self.assertTrue(observation.source_spanning_continuous)
        self.assertIsNotNone(observation.physical_line_region)

        subset_observation, subset_binding = _remove_internal_trace(
            top_view, observation, binding, complete=True,
        )
        subset_registered = _replace_registered_pair(
            registered, subset_observation, subset_binding,
        )
        self.assertEqual(
            frozenset(subset_observation.transition_ids),
            wanted - {
                next(
                    identity for identity in wanted
                    if identity not in subset_observation.transition_ids
                )
            },
        )
        self.assertEqual(
            subset_observation.physical_line_region,
            observation.physical_line_region,
        )
        self.assertEqual(subset_binding.trace_coordinates_px,
                         subset_observation.trace_coordinates_px)
        self.assertEqual(subset_binding.trace_position_intervals_px,
                         subset_observation.trace_position_intervals_px)
        self.assertEqual(subset_binding.independent_support_region_count, 3)
        self.assertTrue(subset_binding.source_spanning_continuous)
        self.assertTrue(owner.native_photo_peak_paths_registered(
            associations, subset_registered,
        ))

        conditional = replace(
            binding,
            conditional_family_ids=("conditional-family",),
        )
        # A conditional ID without its real family-resolution provenance is
        # not a valid registered fact and must be rejected by the typed owner.
        with self.assertRaisesRegex(ValueError, "conditional family permission"):
            _replace_registered_pair(registered, observation, conditional)

        for field, value in (
            ("role_authorized", False),
            ("independent_support_region_count", 2),
            ("source_spanning_continuous", False),
        ):
            with self.subTest(field=field):
                altered = replace(binding, **{field: value})
                self.assertFalse(owner.native_photo_peak_paths_registered(
                    associations,
                    replace(registered, top_bindings=tuple(
                        altered if item.observation_id == binding.observation_id else item
                        for item in registered.top_bindings
                    )),
                ))

        no_joint = _replace_registered_pair(
            registered,
            replace(observation, physical_line_region=None),
            replace(binding, physical_line_region=None),
        )
        self.assertFalse(owner.native_photo_peak_paths_registered(
            associations, no_joint,
        ))

        fragment_observation, fragment_binding = _local_fragment(
            top_view, observation, binding,
        )
        fragment_registered = _replace_registered_pair(
            registered, fragment_observation, fragment_binding,
        )
        self.assertEqual(fragment_binding.independent_support_region_count, 1)
        self.assertFalse(fragment_binding.source_spanning_continuous)
        self.assertIsNone(fragment_binding.physical_line_region)
        self.assertFalse(owner.native_photo_peak_paths_registered(
            associations, fragment_registered,
        ))


if __name__ == "__main__":
    unittest.main()
