"""Keep independently qualified native cores when an equal union consumes them."""

from dataclasses import replace
import unittest
from unittest.mock import patch

from tools.regression.report_validation import _read_common_proof, _validate_cross_measurement_support
from tools.regression.peak_source_validation import validate_ordinary_peak_associations
from tools.tests.test_photo_frame_polarity_tracking_contract import _case
from tools.tests.test_photo_frame_cross_scope_contract import _rename_bottom_measurement
from tools.tests.test_photo_frame_cross_collection_contract import _build_collection, _build_inputs
from tools.tests.test_photo_frame_registration_stage_contract import _stage
from tools.tests.template_test_support import phase_template
from x5crop.domain import EvidenceState, FiniteInterval, ObservationId
from x5crop.run_local_identity import source_identity_scope
from x5crop.report.read_models import typed_read_model
from x5crop.detection.photo_geometry.model import BoundaryAxis, BoundaryRole
from x5crop.detection.photo_geometry.line_observations import ConstrainedLineFitReceipt
from x5crop.detection.photo_geometry.measurement_points import TransitionPoint
from x5crop.detection.photo_geometry.model import PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC
from x5crop.detection.photo_geometry.robust_line_fit import fit_complete_transition_line, fit_transition_line
from x5crop.detection.photo_geometry.native_photo_peak_association import (
    native_photo_peak_coverage_retention_indices,
)
from x5crop.detection.photo_geometry.template_cross_model import (
    CrossBoundaryFamilyUse, TemplateCrossInput,
)
from x5crop.detection.photo_geometry.template_photo_frame_cross import assess_photo_frame_cross
from x5crop.detection.photo_geometry import template_photo_frame_collection as collection_owner
from x5crop.detection.photo_geometry.template_photo_frame_measurement import PhotoFrameMeasurementView
from x5crop.detection.photo_geometry.template_photo_frame_registration import (
    PhotoFrameCrossRegistration, namespace_frame_registration,
    prepare_photo_frame_cross_measurements,
)
from x5crop.detection.photo_geometry.template_photo_frame_collection import (
    _registration_cardinality_storage_bound, _registration_metadata_work_bound,
    _registration_storage_bound,
)
from x5crop.detection.photo_geometry.template_registration import (
    RegisteredCrossEvidence, cross_registration_runs,
    project_cross_solver_bindings, register_cross_evidence,
)


def _case_with_consumed_core(axis=BoundaryAxis.X, role=BoundaryRole.TOP, *, retain=True, third_core=False):
    """Real measured peaks, two synthetic registered run groupings.

    Both mixed groups use the same full source measurement. The nine-point
    core is a subset of the original complete native path. The eleven-point
    union replaces two internal peaks with nearby opposite-side originals;
    its raw and entire fitted object are already an individual observation.
    This fixture controls registration inputs, not the production tracker.
    """
    top = _case(axis, role=BoundaryRole.TOP)
    bottom = PhotoFrameMeasurementView(
        _rename_bottom_measurement(_case(axis, role=BoundaryRole.BOTTOM).parent), top.domain)
    prepared = prepare_photo_frame_cross_measurements(top, bottom)
    original = next(run for run in prepared.profile.runs
        if run.role_hint == role and ':inner:' in str(run.transition_ids[0]))
    raw = {point.transition_id: point for view in (top, bottom) for point in view.transitions}
    removed = frozenset(identity for identity in original.transition_ids
        if str(identity).rsplit(':', 1)[-1] in {'3', '7'})
    core = tuple(identity for identity in original.transition_ids if identity not in removed)
    union = tuple(sorted((*core, *(ObservationId(str(identity).replace(':inner:', ':opposite:'))
        for identity in removed)), key=str))
    runs = tuple(run for run in prepared.profile.runs if run is not original)
    groups = [('union', union), ('core', core)]
    if third_core:
        groups.append(('other-core', tuple(identity for identity in core
            if str(identity).rsplit(':', 1)[-1] != '5')))
    additions = tuple(replace(original, run_id=f'coverage-fixture:{kind}',
        transition_ids=ids, trace_coordinates_px=tuple(sorted(raw[key].trace_coordinate_px for key in ids)),
        support_fraction=len(ids)/len(original.transition_ids))
        for kind, ids in groups)
    prepared = replace(prepared, profile=replace(prepared.profile,
        runs=tuple(sorted((*runs, *additions), key=lambda run: (run.coordinate_interval_px.center, run.run_id)))))
    with source_identity_scope():
        registered = register_cross_evidence(profile=prepared.profile,
            top_measurement=top, bottom_measurement=bottom,
            width_axis=axis, height_axis=top.query.boundary_axis,
            height_scale_px_per_mm=top.query.boundary_axis_scale_px_per_mm,
            lane_reference_trace_px=prepared.scope.domain.common_interior_px.center,
            photo_frame_scope=prepared.scope,
            native_peak_associations=prepared.peak_associations if retain else (),
            defer_membership=False)
    available = tuple(sorted(raw, key=str))
    scoped = namespace_frame_registration(registered, prepared.scope, available)
    registration = PhotoFrameCrossRegistration(prepared.scope, scoped, available,
        prepared.tracking_work_bound, prepared.peak_associations)
    return prepared, registration, core, union


def _native_path_stage_fixture():
    """Make original synthetic outward backgrounds explicitly independent."""
    inputs = _build_inputs(traces=(*range(25, 76, 5), *range(105, 156, 5), *range(185, 236, 5)))
    measured = []
    for measurement in inputs.measurement_sets:
        top = measurement is inputs.top_measurement
        points = tuple(replace(point, gradient_z=5.0, tone_z=5.0, texture_z=5.0,
            polarity=1 if top else -1,
            native_background_texture=replace(point.native_background_texture,
                left_texture_mean=1.0 if top else 4.0, right_texture_mean=4.0 if top else 1.0))
            for point in measurement.transitions)
        measured.append(replace(measurement, transitions=points))
    inputs.top_measurement, inputs.bottom_measurement = measured
    inputs.measurement_sets = tuple(measured)
    return inputs


class NativeCoreCoverageRetentionContractTest(unittest.TestCase):
    def test_equal_existing_union_keeps_every_independent_original_core(self):
        for axis in BoundaryAxis:
            for role in (BoundaryRole.TOP, BoundaryRole.BOTTOM):
                with self.subTest(axis=axis, role=role), source_identity_scope():
                    prepared, retained, core, union = _case_with_consumed_core(axis, role)
                    _, consumed, _, _ = _case_with_consumed_core(axis, role, retain=False)
                    self.assertFalse(consumed.peak_associations_complete)
                    self.assertTrue(retained.peak_associations_complete)
                    families = tuple(item for item in retained.registered.family_resolutions
                        if item.use == CrossBoundaryFamilyUse.CANONICAL_COVERAGE_RETENTION)
                    self.assertEqual(len(families), 1)
                    family = families[0]
                    self.assertEqual(family.state, EvidenceState.SUPPORTED)
                    self.assertIsNone(family.failure_kind)
                    self.assertEqual(family.refit_receipt.robust_retained_transition_ids, family.member_transition_ids)
                    self.assertIn(family.final_observation_ids[0], family.member_observation_ids)
                    observed = {item.observation_id: item for item in retained.registered.observations}
                    self.assertTrue(set(family.member_observation_ids).issubset(observed))
                    self.assertIn(core, tuple(item.transition_ids for item in observed.values()))
                    self.assertIn(union, tuple(item.transition_ids for item in observed.values()))
                    bindings = (*retained.registered.top_bindings, *retained.registered.bottom_bindings)
                    self.assertFalse(any(item.conditional_family_ids for item in bindings))
                    self.assertEqual(len(project_cross_solver_bindings(bindings)), len(bindings))
                    self.assertEqual(retained.registered.fit_attempt_count, consumed.registered.fit_attempt_count)
                    self.assertLessEqual(len(observed), len(cross_registration_runs(prepared.profile)))
                    decoded = _read_common_proof(typed_read_model(retained.registered), RegisteredCrossEvidence)
                    self.assertEqual(replace(retained, registered=decoded), retained)

    def test_core_qualification_and_entire_existing_identity_are_required(self):
        with source_identity_scope():
            prepared, registration, core, _ = _case_with_consumed_core()
        family = next(item for item in registration.registered.family_resolutions
            if item.use == CrossBoundaryFamilyUse.CANONICAL_COVERAGE_RETENTION)
        observations = {item.observation_id: item for item in registration.registered.observations}
        members = tuple(observations[key] for key in family.member_observation_ids)
        original_core = next(item for item in members if item.transition_ids == core)
        union = observations[family.final_observation_ids[0]]
        association = prepared.peak_associations[0]
        self.assertEqual(native_photo_peak_coverage_retention_indices(association, members, union),
                         family.native_peak_coverage_path_indices)
        for changes in ({'independent_support_region_count': 2},
                        {'source_spanning_continuous': False}, {'physical_line_region': None},
                        {'left_background_preference_fraction': 0.5}):
            with self.subTest(changes=changes):
                altered = tuple(replace(item, **changes) if item is original_core else item for item in members)
                self.assertEqual(native_photo_peak_coverage_retention_indices(association, altered, union), ())
        self.assertEqual(native_photo_peak_coverage_retention_indices(association, (union,), union), ())
        raw = {point.transition_id: point for point in prepared.top.transitions}
        points = tuple(TransitionPoint(raw[identity], raw[identity].trace_coordinate_px, raw[identity].coordinate_px)
            for identity in original_core.transition_ids)
        scale = prepared.top.query.boundary_axis_scale_px_per_mm.maximum
        initial = fit_transition_line(points, scale, SPEC)
        evaluation = fit_complete_transition_line(points, scale, SPEC, initial_fit=initial)
        self.assertIsNotNone(evaluation.solution)
        receipt = ConstrainedLineFitReceipt('physical_constraint_huber', evaluation.solution.cost,
            evaluation.solution.optimality_gap, evaluation.work)
        constrained = replace(original_core, fit_receipt=receipt)
        altered = tuple(constrained if item is original_core else item for item in members)
        self.assertEqual(native_photo_peak_coverage_retention_indices(association, altered, union), ())
        for changed in (replace(union, observation_id=ObservationId('different-union-id')),
                        replace(union, fit_residual_px=union.fit_residual_px+0.001)):
            with self.subTest(changed=changed.observation_id):
                self.assertEqual(native_photo_peak_coverage_retention_indices(association, members, changed), ())
        # A union that already covers the complete path needs no deferral.
        self.assertEqual(native_photo_peak_coverage_retention_indices(association, (original_core,), original_core), ())

    def test_no_eligible_paths_never_start_unpaid_member_or_geometry_access(self):
        with source_identity_scope():
            prepared, _, _, _ = _case_with_consumed_core()
        empty = replace(prepared.peak_associations[0], eligible_path_indices=())

        class UnpaidMembers:
            def __iter__(self):
                raise AssertionError('zero-path guard accessed an unpaid original observation')

        self.assertEqual(native_photo_peak_coverage_retention_indices(empty, UnpaidMembers(), object()), ())

    def test_path_parent_member_and_permission_tampering_is_rejected(self):
        with source_identity_scope():
            _, registration, core, _ = _case_with_consumed_core()
        registered = registration.registered
        family = next(item for item in registered.family_resolutions
            if item.use == CrossBoundaryFamilyUse.CANONICAL_COVERAGE_RETENTION)
        with self.assertRaises(ValueError):
            replace(family, native_peak_coverage_path_indices=())
        with self.assertRaises(ValueError):
            replace(family, state=EvidenceState.UNAVAILABLE)
        with self.assertRaisesRegex(ValueError, 'did not consume'):
            replace(registered, family_resolutions=tuple(replace(item,
                use=CrossBoundaryFamilyUse.CANONICAL_REGISTRATION,
                native_peak_coverage_path_indices=()) if item is family else item
                for item in registered.family_resolutions))
        with self.assertRaisesRegex(ValueError, 'canonical member'):
            replace(registered, observations=tuple(item for item in registered.observations
                if item.transition_ids != core), top_bindings=tuple(item for item in registered.top_bindings
                if item.observation_id not in {value.observation_id for value in registered.observations
                    if value.transition_ids == core}))
        with self.assertRaisesRegex(ValueError, 'path parents'):
            replace(registration, peak_associations=())
        with self.assertRaisesRegex(ValueError, 'raw view or scope'):
            replace(registration, scope=replace(registration.scope, scope_id='borrowed-scope'))
        parent = registration.peak_associations[0]
        foreign = replace(parent, result=replace(parent.result, input_transition_ids=tuple(sorted(
            (*parent.result.input_transition_ids, ObservationId('foreign-native-peak')), key=str))))
        with self.assertRaisesRegex(ValueError, 'original raw view'):
            replace(registration, peak_associations=(foreign, registration.peak_associations[1]))
        altered = replace(family, native_peak_coverage_path_indices=(10_000,))
        with self.assertRaisesRegex(ValueError, 'path obligations'):
            replace(registration, registered=replace(registered, family_resolutions=tuple(
                altered if item is family else item for item in registered.family_resolutions)))
        with self.assertRaisesRegex(ValueError, 'conditional family permission'):
            replace(registered, top_bindings=tuple(replace(item, conditional_family_ids=('borrowed',))
                if item.observation_id in family.member_observation_ids else item
                for item in registered.top_bindings))

    def test_global_registration_and_plain_reader_cannot_borrow_scoped_retention(self):
        with source_identity_scope():
            prepared, registration, _, _ = _case_with_consumed_core()
        with self.assertRaisesRegex(ValueError, 'complete photo scope'):
            register_cross_evidence(profile=prepared.profile,
                top_measurement=prepared.top, bottom_measurement=prepared.bottom,
                width_axis=prepared.scope.domain.width_axis, height_axis=prepared.top.query.boundary_axis,
                height_scale_px_per_mm=prepared.top.query.boundary_axis_scale_px_per_mm,
                lane_reference_trace_px=prepared.scope.domain.common_interior_px.center,
                native_peak_associations=prepared.peak_associations)
        registered = registration.registered
        lane = {'base_cross_registration': typed_read_model(registered), 'observations': {
            'raw_top_bottom_lines': typed_read_model(registered.observations),
            'registered_top_bottom_bindings': typed_read_model((*registered.top_bindings, *registered.bottom_bindings))}}
        with self.assertRaisesRegex(ValueError, 'scoped path parents'):
            _validate_cross_measurement_support(lane, [])
        # Exercise the actual ordinary owner with development entirely absent.
        ordinary = {'measurement': {'source_id': 'source'}, 'development': None,
            'photo_geometry': {'lanes': [{'lane_id': 'lane', 'coarse_native_associations': [],
                'native_continuity': {}, 'base_cross_registration': typed_read_model(registered),
                'coherent_cross_role_work': typed_read_model(registered.coherent_role_work)}]}}
        with self.assertRaisesRegex(ValueError, 'scoped path parents'):
            validate_ordinary_peak_associations(ordinary, read_proof=_read_common_proof,
                source_extent=prepared.scope.domain.source_extent)

    def test_complete_parent_cardinalities_pay_guard_before_registration(self):
        with source_identity_scope():
            prepared, registration, _, _ = _case_with_consumed_core()
        runs = len(cross_registration_runs(prepared.profile))
        raw = len(registration.original_transition_ids)
        paths = sum(len(item.eligible_path_indices) for item in prepared.peak_associations)
        self.assertGreater(_registration_metadata_work_bound(runs, raw, paths),
                           _registration_metadata_work_bound(runs, raw))
        self.assertGreater(_registration_storage_bound(prepared),
                           _registration_cardinality_storage_bound(runs, raw, 0))
        self.assertLessEqual(registration.retained_byte_bound, _registration_storage_bound(prepared))

    def test_full_cross_keeps_three_groups_and_output_cannot_keep_only_two(self):
        with source_identity_scope():
            prepared, registration, _, _ = _case_with_consumed_core(third_core=True)
            original = TemplateCrossInput(template=phase_template(3), fixed_height_px=FiniteInterval(37.0, 43.0),
                lane_reference_trace_px=prepared.scope.domain.common_interior_px.center,
                boundary_axis=prepared.top.query.boundary_axis)
            assessment = assess_photo_frame_cross(original, registration, (),
                maximum_compatible_pairs=4096, maximum_evaluated_fits=4096)
        self.assertEqual(len(assessment.competition.fit_groups), 3)
        self.assertEqual(len(assessment.member_fits), 3)
        self.assertEqual(assessment.group_member_indices, ((0, 1, 2), ()))
        self.assertTrue(all(group.fit.independent_support_region_count <= 3
                            for group in assessment.competition.fit_groups))
        self.assertEqual(len({group.fit.bound_observation_ids
                              for group in assessment.competition.fit_groups}), 3)
        with self.assertRaisesRegex(ValueError, 'complete retained interpretation set'):
            replace(assessment, member_fits=assessment.member_fits[:2], group_member_indices=((0, 1), ()))

    def test_old_registration_fee_is_refused_before_any_new_fit_and_cannot_be_repriced(self):
        with source_identity_scope():
            inputs = _native_path_stage_fixture()
            stage = _stage(inputs, _build_collection(inputs).budget)
        self.assertTrue(stage.complete)
        self.assertTrue(all(any(parent.eligible_path_indices for parent in item.peak_associations)
                            for item in stage.registrations))
        old = tuple(_registration_metadata_work_bound(
            item.registered.registered_top_run_count+item.registered.registered_bottom_run_count,
            len(item.original_transition_ids)) for item in stage.registrations)
        self.assertLess(sum(old), sum(stage.work.anchor_competition_metadata_plan_visit_bounds))
        with patch.object(collection_owner, 'register_prepared_photo_frame_cross',
                          side_effect=AssertionError('fit before full native coverage metadata admission')):
            refused = _stage(inputs, replace(stage.budget, maximum_coherent_role_value_visits=sum(old)))
        self.assertEqual(refused.failure_kind, collection_owner.PhotoFrameCrossFailureKind.SOURCE_VALUE_BOUND_EXCEEDED)
        self.assertEqual(refused.registrations, ())
        with self.assertRaises(ValueError):
            replace(stage, work=replace(stage.work, anchor_competition_metadata_plan_visit_bounds=old,
                anchor_competition_metadata_visit_bound=sum(old)))
        old_bounds = tuple(_registration_cardinality_storage_bound(
            item.registered.registered_top_run_count+item.registered.registered_bottom_run_count,
            len(item.original_transition_ids), 0) for item in stage.registrations)
        with self.assertRaises(ValueError):
            replace(stage, work=replace(stage.work, registration_retained_byte_bounds=old_bounds))


if __name__ == '__main__':
    unittest.main()
