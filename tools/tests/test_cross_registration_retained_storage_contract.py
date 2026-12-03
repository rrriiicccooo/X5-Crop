"""Retained Cross metadata accounting on typed synthetic ledgers only."""

from dataclasses import replace
import math
import unittest
from unittest.mock import PropertyMock, patch

from tools.tests import test_cross_projection_work_contract as projection_fixtures
from tools.tests import test_cross_registration_stages_contract as stage_fixtures
from tools.tests import test_template_registration_contract as registration_fixtures
from x5crop.domain import EvidenceState, FiniteInterval, ObservationId, PositiveInterval
from x5crop.detection.photo_geometry import template_registration as owner
from x5crop.detection.photo_geometry.coarse_native_association_model import CoarseNativeLineConstraint
from x5crop.detection.photo_geometry.line_observations import (
    CompleteTransitionLineEvaluation, CompleteTransitionLineFailureKind,
    CompleteTransitionLineSolution, CompleteTransitionLineWork, PhysicalLineRegion,
)
from x5crop.detection.photo_geometry.model import BoundaryAxis, BoundaryRole
from x5crop.detection.photo_geometry.native_trace_continuity import NativeTraceContinuityConstraint
from x5crop.detection.photo_geometry.template_cross_model import CrossBoundaryFamilyUse
from x5crop.detection.photo_geometry.template_family_membership import MembershipScope
from x5crop.run_local_identity import source_identity_scope


def component_bound(registered, **changes):
    fields = dict(top_bindings=registered.top_bindings, bottom_bindings=registered.bottom_bindings,
        observations=registered.observations, family_resolutions=registered.family_resolutions,
        local_refinement_scopes=registered.local_refinement_scopes)
    return owner.cross_registration_components_retained_byte_bound(**(fields | changes))


class CrossRegistrationRetainedStorageContractTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.initial = projection_fixtures.CrossProjectionWorkContractTest._initial_registration(joint=True)
        cls.measurement, cls.deferred = stage_fixtures._deferred_with_membership_parent()
        with source_identity_scope():
            cls.completed = owner.register_cross_membership(cls.deferred,
                top_measurement=cls.measurement, bottom_measurement=cls.measurement,
                width_axis=BoundaryAxis.Y, height_axis=BoundaryAxis.X,
                height_scale_px_per_mm=PositiveInterval.exact(10.0), lane_reference_trace_px=55.0)
            cls.supported = registration_fixtures.TemplateRegistrationContractTest._role_scoped_registration(
                (BoundaryRole.TOP,) * 3, maximum_runs_per_role=3)
        cls.local_measurement, cls.rejected_scope = (
            projection_fixtures.CrossProjectionWorkContractTest._local_scope(conflicting_direction=True))

    def test_empty_and_component_channels_share_one_deterministic_bound(self):
        empty = owner.RegisteredCrossEvidence((), (), (), 0)
        self.assertGreater(owner.cross_registration_retained_byte_bound(empty), 0)
        for value in (empty, self.initial, self.deferred, self.completed, self.supported):
            with self.subTest(observations=len(value.observations)):
                self.assertEqual(owner.cross_registration_retained_byte_bound(value), component_bound(value))
                self.assertEqual(component_bound(value), component_bound(value))
        with patch.object(owner.RegisteredCrossEvidence, '__post_init__',
                          side_effect=AssertionError('components must not rebuild the full registration')):
            self.assertEqual(component_bound(self.initial), owner.cross_registration_retained_byte_bound(self.initial))
        with self.assertRaises(TypeError):
            owner.cross_registration_retained_byte_bound(object())
        with self.assertRaises(TypeError):
            owner.cross_registration_retained_byte_bound(empty, before_membership=1)

    def test_real_successful_and_failed_families_retain_their_metadata(self):
        self.assertTrue(any(f.state == EvidenceState.SUPPORTED for f in self.supported.family_resolutions))
        self.assertTrue(any(f.state == EvidenceState.UNAVAILABLE for f in self.deferred.family_resolutions))
        for value in (self.supported, self.deferred):
            self.assertGreater(component_bound(value), component_bound(value, family_resolutions=()))

    def test_pre_membership_view_matches_the_unchanged_early_snapshot(self):
        self.assertGreater(len(self.completed.observations), len(self.deferred.observations))
        self.assertGreater(len(self.completed.family_resolutions), len(self.deferred.family_resolutions))
        self.assertEqual(owner.cross_registration_retained_byte_bound(self.completed, before_membership=True),
                         owner.cross_registration_retained_byte_bound(self.deferred))
        self.assertEqual(owner.cross_registration_retained_byte_bound(self.deferred, before_membership=True),
                         owner.cross_registration_retained_byte_bound(self.deferred))
        self.assertGreater(owner.cross_registration_retained_byte_bound(self.completed),
                           owner.cross_registration_retained_byte_bound(self.completed, before_membership=True))

    def test_membership_scopes_and_cache_are_owned_outside_this_body(self):
        expected = component_bound(self.completed)
        with patch.object(MembershipScope, 'cache_temporary_bytes', new_callable=PropertyMock,
                          side_effect=AssertionError('membership cache is a separate owner')), patch.object(
                MembershipScope, 'retained_bytes', new_callable=PropertyMock,
                side_effect=AssertionError('returned membership scopes are a separate owner')):
            self.assertEqual(owner.cross_registration_retained_byte_bound(self.completed), expected)
            self.assertEqual(owner.cross_registration_retained_byte_bound(self.completed, before_membership=True),
                             component_bound(self.deferred))

    def test_failed_evaluation_and_successful_residuals_have_separate_storage(self):
        family = self.deferred.family_resolutions[0]
        count = len(family.member_transition_ids)
        bare = replace(family, refit_receipt=replace(family.refit_receipt, constrained_evaluation=None))
        failed = replace(bare, refit_receipt=replace(bare.refit_receipt,
            constrained_evaluation=CompleteTransitionLineEvaluation(None,
                CompleteTransitionLineFailureKind.PHYSICAL_REGION_UNAVAILABLE,
                CompleteTransitionLineWork(input_point_count=count))))
        success = replace(failed, state=EvidenceState.SUPPORTED, failure_kind=None,
            use=CrossBoundaryFamilyUse.CONDITIONAL_PROPOSAL,
            final_observation_ids=(ObservationId('storage:conditional-result'),),
            refit_receipt=replace(failed.refit_receipt, constrained_evaluation=CompleteTransitionLineEvaluation(
                CompleteTransitionLineSolution(0.0, 100.0, (0.0,) * count, 0.0, 0.0), None,
                CompleteTransitionLineWork(input_point_count=count))))
        measure = owner.cross_registration_components_retained_byte_bound
        self.assertGreater(measure(family_resolutions=(failed,)), measure(family_resolutions=(bare,)))
        self.assertGreater(measure(family_resolutions=(success,)), measure(family_resolutions=(failed,)))

    def test_failed_local_fit_counts_even_when_not_in_observation_ledger(self):
        base = owner.RegisteredCrossEvidence((self.rejected_scope.anchor,), (), (), 0)
        rejected = projection_fixtures.CrossProjectionWorkContractTest._run_local(
            base, self.local_measurement, self.rejected_scope)
        self.assertEqual(rejected.observations, ())
        self.assertIsNotNone(rejected.local_refinement_scopes[0].fitted_observation)
        self.assertGreater(component_bound(rejected), component_bound(base))
        scope = rejected.local_refinement_scopes[0]
        no_fit = replace(scope, fitted_observation=None, fitted_binding=None)
        self.assertGreater(component_bound(rejected), component_bound(rejected, local_refinement_scopes=(no_fit,)))
        self.assertGreater(component_bound(rejected, local_refinement_scopes=(scope, scope)), component_bound(rejected))
        # Early replay also excludes later local scopes, not just new union IDs.
        later = replace(self.completed, local_refinement_scope_count=1, local_refinement_scopes=(scope,))
        self.assertEqual(owner.cross_registration_retained_byte_bound(later, before_membership=True),
                         component_bound(self.deferred))

    def test_raw_growth_is_per_retained_tuple_not_source_size_times_observations(self):
        original = self.initial.observations[0]
        second = replace(original, observation_id=ObservationId('storage:other-observation'))
        expanded = replace(original, transition_ids=original.transition_ids + tuple(
            ObservationId(f'storage:raw:{i}') for i in range(200)))
        measure = owner.cross_registration_components_retained_byte_bound
        delta = measure(observations=(expanded,)) - measure(observations=(original,))
        self.assertGreaterEqual(delta, 8 * 200)
        self.assertEqual(delta, measure(observations=(expanded, second)) - measure(observations=(original, second)))

    def test_trace_interval_and_physical_vertex_growth_are_retained(self):
        original = self.initial.observations[0]
        traces = tuple(range(128))
        positions = (FiniteInterval(99.5, 100.5),) * len(traces)
        vertices = tuple((100.0 + .1 * math.cos(i * math.tau / 64),
                          .001 * math.sin(i * math.tau / 64)) for i in range(64))
        region = PhysicalLineRegion(original.physical_line_region.reference_trace_px, vertices)
        large = replace(original, trace_coordinates_px=traces, trace_position_intervals_px=positions,
                        physical_line_region=region)
        measure = owner.cross_registration_components_retained_byte_bound
        self.assertGreater(measure(observations=(large,)), measure(observations=(original,)))
        binding = replace(self.initial.top_bindings[0], trace_coordinates_px=traces,
                          trace_position_intervals_px=positions, physical_line_region=region)
        self.assertGreater(measure(top_bindings=(binding,)), measure(top_bindings=self.initial.top_bindings))
        self.assertGreaterEqual(measure(observations=(large,)) - measure(observations=(replace(large,
            physical_line_region=original.physical_line_region),)),
            16 * (len(vertices) - len(original.physical_line_region.vertices)))

    def test_family_flat_and_grouped_raw_references_grow_with_their_actual_payload(self):
        family = self.deferred.family_resolutions[0]
        bare = replace(family, refit_receipt=replace(family.refit_receipt, constrained_evaluation=None))
        extra = tuple(ObservationId(f'storage:family-raw:{i}') for i in range(200))
        groups = (tuple(sorted((*bare.member_transition_groups[0], *extra), key=str)),
                  *bare.member_transition_groups[1:])
        expanded = replace(bare, member_transition_groups=groups,
            member_transition_ids=tuple(sorted((*bare.member_transition_ids, *extra), key=str)))
        measure = owner.cross_registration_components_retained_byte_bound
        self.assertGreaterEqual(measure(family_resolutions=(expanded,)) - measure(family_resolutions=(bare,)),
                                2 * 8 * len(extra))

    def test_projection_constraint_geometry_is_counted_without_materializing_cache(self):
        binding = self.initial.top_bindings[0]
        traces = binding.trace_coordinates_px
        region = binding.physical_line_region
        coarse = CoarseNativeLineConstraint('storage:coarse', binding.observation_id,
            ObservationId('storage:native-source'), binding.role, traces, binding.trace_position_intervals_px,
            binding.full_direction_interval_degrees, region)
        continuity = NativeTraceContinuityConstraint('storage:continuity', binding.observation_id,
            binding.role, 'storage:query', traces, region, traces, binding.trace_position_intervals_px,
            tuple(sorted(self.initial.observations[0].transition_ids, key=str)))
        coarse_binding = replace(binding, role_authorized=False, enclosing_pair_id='storage:enclosing',
                                 coarse_native_constraint=coarse)
        native_binding = replace(binding, native_continuity_constraint=continuity)
        measure = owner.cross_registration_components_retained_byte_bound
        with patch.object(NativeTraceContinuityConstraint, 'physical_line_region', new_callable=PropertyMock,
                          side_effect=AssertionError('storage may not perform geometric clipping')):
            self.assertGreater(measure(top_bindings=(coarse_binding,)), measure(top_bindings=(binding,)))
            self.assertGreater(measure(top_bindings=(native_binding,)), measure(top_bindings=(binding,)))


if __name__ == '__main__':
    unittest.main()
