"""Contracts for one shared bounded native-photo Frame Cross collection.

All inputs are typed synthetic ledgers.  The test fixture uses distinct TOP=20
and BOTTOM=80 native queries, so the fixed-height Cross fit is 60 px.  No TIFF,
pixel detector, golden sample, Gate, or release conclusion is involved.
"""

from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace
import unittest

from tools.tests.test_photo_domain_support_contract import _measurement
from tools.tests.test_photo_frame_cross_scope_contract import (
    _rename_bottom_measurement,
)
from tools.tests.test_photo_frame_domain_contract import _fixture
from tools.tests.template_test_support import phase_template
from x5crop.domain import FiniteInterval, WorkspaceExtent
from x5crop.detection.photo_geometry.model import BoundaryAxis, BoundaryRole
from x5crop.detection.photo_geometry.profile_adapters import (
    cross_profile_from_regions,
)
from x5crop.detection.photo_geometry.template_cross import fit_template_cross
from x5crop.detection.photo_geometry.template_cross_model import TemplateCrossInput
from x5crop.detection.photo_geometry.template_family_membership import (
    MAXIMUM_MEMBERSHIP_VISITS,
)
from x5crop.detection.photo_geometry.template_phase_model import PhaseFitStatus
from x5crop.detection.photo_geometry.template_photo_frame_collection import (
    PhotoFrameCrossFailureKind,
    build_photo_frame_cross_collection,
)
from x5crop.detection.photo_geometry.template_photo_frame_measurement import (
    photo_frame_measurement_views,
)
from x5crop.detection.photo_geometry.template_photo_frame_support import (
    native_photo_frame_domains,
)
from x5crop.detection.photo_geometry.photo_frame_polarity_tracking import (
    photo_frame_tracking_preflight_bytes,
)
from x5crop.detection.photo_geometry.template_registration import (
    project_cross_solver_bindings,
    register_cross_evidence,
)
from x5crop.detection.photo_geometry.transition_tracking import (
    track_side_transition_regions,
)


SOURCE_EXTENT = WorkspaceExtent(300, 280)
FRAME_TRACES = (22, 25, 40, 55, 70, 79, 105, 120, 135, 150, 185, 200, 215, 230)
FRAME_COORDINATES = (20.0, 80.0, 100.0, 160.0, 180.0, 240.0)


def _rename_measurement(parent, query_id: str):
    """Rename the complete top query and every owned texture query together."""

    return replace(
        parent,
        query=replace(parent.query, query_id=query_id),
        coverage=replace(parent.coverage, query_id=query_id),
        transitions=tuple(
            replace(
                transition,
                query_id=query_id,
                native_background_texture=replace(
                    transition.native_background_texture,
                    query=replace(
                        transition.native_background_texture.query,
                        query_id=query_id,
                    ),
                ),
            )
            for transition in parent.transitions
        ),
    )


def _build_inputs(
    *,
    traces: tuple[int, ...] = FRAME_TRACES,
    phase_fixture_kwargs: dict | None = None,
    maximum_compatible_pairs: int = 4096,
    maximum_evaluated_fits: int = 4096,
):
    """Build original registration and solver output through current owners."""

    _, top_parent = _measurement(
        traces,
        width_axis=BoundaryAxis.X,
        source_extent=SOURCE_EXTENT,
        boundary=20,
        role=BoundaryRole.TOP,
    )
    _, bottom_parent = _measurement(
        traces,
        width_axis=BoundaryAxis.X,
        source_extent=SOURCE_EXTENT,
        boundary=80,
        role=BoundaryRole.BOTTOM,
    )
    top_measurement = _rename_measurement(top_parent, "photo:collection:top:query")
    bottom_measurement = _rename_bottom_measurement(bottom_parent)

    original_fit, original_direct, original_edges = _fixture(
        count=3,
        width_axis=BoundaryAxis.X,
        coordinates=FRAME_COORDINATES,
    )
    phase_fit, phase_direct, phase_edges = (
        (original_fit, original_direct, original_edges)
        if phase_fixture_kwargs is None
        else _fixture(
            count=3,
            width_axis=BoundaryAxis.X,
            coordinates=FRAME_COORDINATES,
            **phase_fixture_kwargs,
        )
    )
    domains = native_photo_frame_domains(
        original_fit,
        original_direct,
        original_edges,
        source_extent=SOURCE_EXTENT,
        width_axis=BoundaryAxis.X,
    )
    if len(domains) != 3 or any(domain.common_interior_px is None for domain in domains):
        raise AssertionError("collection fixture lost its three native domains")
    reference = domains[0].common_interior_px.center

    regions = (
        track_side_transition_regions(
            (top_measurement,),
            reference_trace_px=reference,
            boundary_axis_scale_px_per_mm=(
                top_measurement.query.boundary_axis_scale_px_per_mm
            ),
            minimum_independent_support_regions=1,
        ),
        track_side_transition_regions(
            (bottom_measurement,),
            reference_trace_px=reference,
            boundary_axis_scale_px_per_mm=(
                bottom_measurement.query.boundary_axis_scale_px_per_mm
            ),
            minimum_independent_support_regions=1,
        ),
    )
    transition_by_id = {
        str(point.transition_id): point
        for measurement in (top_measurement, bottom_measurement)
        for point in measurement.transitions
    }
    profile = cross_profile_from_regions(
        *regions,
        coordinate_count=SOURCE_EXTENT.height,
        transition_by_id=transition_by_id,
    )
    original_registration = register_cross_evidence(
        profile=profile,
        top_measurement=top_measurement,
        bottom_measurement=bottom_measurement,
        width_axis=BoundaryAxis.X,
        height_axis=top_measurement.query.boundary_axis,
        height_scale_px_per_mm=top_measurement.query.boundary_axis_scale_px_per_mm,
        lane_reference_trace_px=reference,
        maximum_runs_per_role=256,
    )
    original_input = TemplateCrossInput(
        template=phase_template(3),
        fixed_height_px=FiniteInterval.exact(60.0),
        lane_reference_trace_px=reference,
        top_bindings=original_registration.top_bindings,
        bottom_bindings=original_registration.bottom_bindings,
        registered_trace_coordinates_px=top_measurement.query.trace_positions_px,
        longitudinal_support_domain_groups_px=(
            tuple(domain.common_interior_px for domain in domains),
        ),
        boundary_axis=top_measurement.query.boundary_axis,
        registered_top_run_count=original_registration.registered_top_run_count,
        registered_bottom_run_count=original_registration.registered_bottom_run_count,
        fitted_observation_count=(
            len(original_registration.top_bindings)
            + len(original_registration.bottom_bindings)
        ),
        maximum_registered_runs_per_role=256,
        maximum_fitted_observations=4096,
        maximum_compatible_pairs=maximum_compatible_pairs,
        maximum_evaluated_fits=maximum_evaluated_fits,
    )
    original_competition = fit_template_cross(original_input)
    phase = SimpleNamespace(
        status=PhaseFitStatus.RESOLVED,
        best=phase_fit,
        direct_role_binding_authority=phase_direct,
        template=phase_fit.template,
    )
    return SimpleNamespace(
        phase=phase,
        phase_edges=phase_edges,
        top_measurement=top_measurement,
        bottom_measurement=bottom_measurement,
        measurement_sets=(top_measurement, bottom_measurement),
        original_input=original_input,
        original_competition=original_competition,
        original_registration_work=original_registration.work_receipt,
        source_extent=SOURCE_EXTENT,
        width_axis=BoundaryAxis.X,
        valid_domains=domains,
    )


def _build_collection(
    inputs,
    *,
    maximum_temporary_bytes: int = 2_000_000_000,
    prior_peak_temporary_bytes: int = 0,
):
    # This synthetic collection has no prepared measurement work object; its
    # declared source work box is SOURCE_EXTENT and owns the same 128N cap.
    source_pixel_query_bound = (
        128 * inputs.source_extent.width * inputs.source_extent.height
    )
    original_measurement_pixel_queries = sum(
        item.coverage.pixel_query_count for item in inputs.measurement_sets
    )
    original_measurement_source_value_visits = sum(
        item.coverage.value_visit_bound for item in inputs.measurement_sets
    )
    maximum_coherent_role_value_visits = max(
        0,
        source_pixel_query_bound
        - original_measurement_pixel_queries
        - original_measurement_source_value_visits,
    )
    return build_photo_frame_cross_collection(
        phase=inputs.phase,
        source_width_authority=None,
        sequence_edges=inputs.phase_edges,
        measurement_sets=inputs.measurement_sets,
        source_extent=inputs.source_extent,
        width_axis=inputs.width_axis,
        original_cross_input=inputs.original_input,
        original_cross=inputs.original_competition,
        original_registration_work=inputs.original_registration_work,
        coarse_bindings=(),
        maximum_temporary_bytes=maximum_temporary_bytes,
        maximum_coherent_role_value_visits=maximum_coherent_role_value_visits,
        prior_peak_temporary_bytes=prior_peak_temporary_bytes,
    )


class PhotoFrameCrossCollectionContractTest(unittest.TestCase):
    def test_complete_collection_preserves_explicit_three_frame_count(self):
        inputs = _build_inputs()
        collection = _build_collection(inputs)

        self.assertTrue(collection.complete)
        self.assertIsNone(collection.failure_kind)
        self.assertEqual(collection.budget.frame_count, 3)
        self.assertEqual(inputs.phase.template.count, 3)
        self.assertEqual(len(collection.frame_scopes), 3)
        self.assertEqual(len(collection.registrations), 3)
        self.assertEqual(len(collection.assessments), 3)
        self.assertEqual(
            tuple(scope.domain.frame_ordinal for scope in collection.frame_scopes),
            (1, 2, 3),
        )
        self.assertTrue(
            all(
                len(scope.domain.role_observation_ids) == 6
                for scope in collection.frame_scopes
            )
        )
        self.assertTrue(
            all(
                assessment.competition.status.value == "resolved"
                and assessment.member_fits
                for assessment in collection.assessments
            )
        )

    def test_runs_solver_observations_membership_pairs_and_fits_share_remaining_allowance(self):
        collection = _build_collection(_build_inputs())
        budget = collection.budget

        remaining_membership = (
            MAXIMUM_MEMBERSHIP_VISITS - budget.initial_membership_visit_count
        )
        retained_prefix = (budget.initial_retained_scope_bytes
                           + collection.work.native_peak_association_retained_byte_bound)
        for index, registration in enumerate(collection.registrations):
            receipt = registration.registered.membership_receipt
            self.assertIsNotNone(receipt)
            self.assertEqual(receipt.initial_visit_budget, remaining_membership)
            self.assertEqual(
                receipt.initial_retained_scope_prefix_bytes,
                retained_prefix,
            )
            remaining_membership -= sum(
                scope.work.visited_count for scope in receipt.scopes
            )
            coherent = registration.registered.coherent_role_work
            self.assertIsNotNone(coherent)
            retained_prefix += (
                collection.work.registration_retained_byte_bounds[index]
                - coherent.requested_retained_byte_bound
            )

        remaining_pairs = (
            budget.maximum_compatible_pairs - budget.initial_compatible_pair_count
        )
        remaining_fits = (
            budget.maximum_evaluated_fits - budget.initial_evaluated_fit_count
        )
        top_runs = budget.initial_top_run_count
        bottom_runs = budget.initial_bottom_run_count
        solver_observations = budget.initial_solver_observation_count
        observed_pair_caps = []
        observed_fit_caps = []
        for assessment in collection.assessments:
            observed_pair_caps.append(assessment.cross_input.maximum_compatible_pairs)
            observed_fit_caps.append(assessment.cross_input.maximum_evaluated_fits)
            self.assertEqual(
                assessment.cross_input.maximum_compatible_pairs,
                remaining_pairs,
            )
            self.assertEqual(
                assessment.cross_input.maximum_evaluated_fits,
                remaining_fits,
            )
            remaining_pairs -= assessment.competition.receipt.compatible_pair_count
            remaining_fits -= assessment.competition.receipt.evaluated_fit_count

        for registration in collection.registrations:
            top_runs += registration.registered.registered_top_run_count
            bottom_runs += registration.registered.registered_bottom_run_count
            solver_observations += len(
                project_cross_solver_bindings(
                    (
                        *registration.registered.top_bindings,
                        *registration.registered.bottom_bindings,
                    )
                )
            )
        self.assertEqual(observed_pair_caps, [4095, 4094, 4093])
        self.assertEqual(observed_fit_caps, [4095, 4094, 4093])
        self.assertEqual(collection.compatible_pair_count, 4)
        self.assertEqual(collection.evaluated_fit_count, 4)
        self.assertEqual(collection.membership_visit_count, 0)
        self.assertEqual(collection.work.tracked_frame_count, 3)
        self.assertLessEqual(top_runs, budget.maximum_registered_runs_per_role)
        self.assertLessEqual(bottom_runs, budget.maximum_registered_runs_per_role)
        self.assertLessEqual(solver_observations, budget.maximum_fitted_observations)
        self.assertLessEqual(collection.work.peak_temporary_byte_bound, budget.maximum_temporary_bytes)

    def test_missing_trace_or_role_fails_the_whole_batch_before_prefix_output(self):
        missing_frame_traces = tuple(
            trace for trace in FRAME_TRACES if trace not in {105, 120, 135, 150}
        )
        missing_trace = _build_collection(_build_inputs(traces=missing_frame_traces))
        self.assertFalse(missing_trace.complete)
        self.assertEqual(
            missing_trace.failure_kind,
            PhotoFrameCrossFailureKind.REGISTERED_TRACES_UNAVAILABLE,
        )
        self.assertGreater(missing_trace.work.planning_visit_bound, 0)
        self.assertEqual(missing_trace.registrations, ())
        self.assertEqual(missing_trace.assessments, ())

        missing_role = _build_collection(
            _build_inputs(phase_fixture_kwargs={"missing": (0,)}),
        )
        self.assertFalse(missing_role.complete)
        self.assertEqual(
            missing_role.failure_kind,
            PhotoFrameCrossFailureKind.NATIVE_DOMAINS_UNAVAILABLE,
        )
        self.assertGreater(missing_role.work.planning_visit_bound, 0)
        self.assertEqual(missing_role.registrations, ())

    def test_complete_tracking_storage_is_rejected_before_any_frame_runs(self):
        baseline_inputs = _build_inputs()
        baseline = _build_collection(baseline_inputs)
        views = photo_frame_measurement_views(
            *baseline_inputs.measurement_sets,
            tuple(scope.domain for scope in baseline.frame_scopes),
        )
        raw_counts = tuple(
            len(top.transitions) + len(bottom.transitions)
            for top, bottom in views
        )
        trace_counts = tuple(
            len(top.query.trace_positions_px) + len(bottom.query.trace_positions_px)
            for top, bottom in views
        )
        pre_tracking_peak = (
            baseline.budget.prior_peak_temporary_bytes
            + baseline.work.domain_proof_retained_byte_bound
            + photo_frame_tracking_preflight_bytes(raw_counts, trace_counts)
        )
        limited = _build_collection(
            _build_inputs(),
            maximum_temporary_bytes=pre_tracking_peak - 1,
        )
        self.assertFalse(limited.complete)
        self.assertEqual(
            limited.failure_kind,
            PhotoFrameCrossFailureKind.MEMORY_BOUND_EXCEEDED,
        )
        self.assertEqual(limited.work.tracked_frame_count, 0)
        self.assertEqual(limited.registrations, ())
        self.assertEqual(limited.assessments, ())
        self.assertGreater(limited.work.planning_visit_bound, 0)
        self.assertGreater(limited.work.peak_temporary_byte_bound, limited.budget.maximum_temporary_bytes)
        self.assertLess(limited.work.started_peak_temporary_byte_bound,
                        limited.work.peak_temporary_byte_bound)

    def test_started_work_tampering_is_rejected(self):
        collection = _build_collection(_build_inputs())
        tampered_values = {
            "tracking_work_bound": 0,
            "retained_byte_bound": 0,
            "peak_temporary_byte_bound": 0,
            "registration_retained_byte_bounds": tuple(
                max(0, value - 1)
                for value in collection.work.registration_retained_byte_bounds
            ),
        }
        for field, value in tampered_values.items():
            with self.subTest(field=field), self.assertRaises(ValueError):
                tampered_work = replace(collection.work, **{field: value})
                replace(collection, work=tampered_work)

    def test_pair_cap_exhaustion_keeps_registrations_but_never_completes(self):
        limited = _build_collection(
            _build_inputs(
                maximum_compatible_pairs=2,
                maximum_evaluated_fits=2,
            )
        )
        self.assertFalse(limited.complete)
        self.assertEqual(
            limited.failure_kind,
            PhotoFrameCrossFailureKind.CROSS_BOUND_EXCEEDED,
        )
        self.assertEqual(len(limited.registrations), 3)
        self.assertEqual(len(limited.assessments), 1)
        self.assertTrue(
            all(
                registration.registered.membership_receipt is not None
                for registration in limited.registrations
            )
        )

    def test_deleted_null_or_incomplete_member_frame_is_rejected(self):
        collection = _build_collection(_build_inputs())
        with self.assertRaises(ValueError):
            replace(collection, frame_scopes=collection.frame_scopes[:-1])
        with self.assertRaises(ValueError):
            replace(
                collection,
                frame_scopes=(None, *collection.frame_scopes[1:]),
            )
        with self.assertRaises(ValueError):
            replace(collection, assessments=collection.assessments[:-1])
        with self.assertRaises(ValueError):
            replace(collection.assessments[0], member_fits=())

    def test_raw_overlap_child_allowance_prefix_and_solver_cap_tampering_is_rejected(self):
        collection = _build_collection(_build_inputs())
        first, second, third = collection.registrations

        duplicated_raw = replace(
            second,
            original_transition_ids=tuple(
                sorted(
                    set(first.original_transition_ids)
                    | set(second.original_transition_ids),
                    key=str,
                )
            ),
        )
        with self.assertRaises(ValueError):
            replace(
                collection,
                registrations=(first, duplicated_raw, third),
            )

        receipt = second.registered.membership_receipt
        self.assertIsNotNone(receipt)
        for field, value in (
            ("initial_visit_budget", receipt.initial_visit_budget - 1),
            ("initial_retained_scope_prefix_bytes", receipt.initial_retained_scope_prefix_bytes + 1),
        ):
            tampered_receipt = replace(receipt, **{field: value})
            tampered_registered = replace(
                second.registered,
                membership_receipt=tampered_receipt,
            )
            with self.subTest(field=field):
                with self.assertRaises(ValueError):
                    replace(second, registered=tampered_registered)
                # Even a coordinated edit of the child receipt and its
                # admission cannot reset the collection's shared allowance.
                tampered_registration = replace(
                    second,
                    registered=tampered_registered,
                    membership_admission=replace(second.membership_admission, **{field: value}),
                )
                with self.assertRaises(ValueError):
                    replace(
                        collection,
                        registrations=(first, tampered_registration, third),
                    )

        for field in ("maximum_compatible_pairs", "maximum_evaluated_fits"):
            tampered_input = replace(
                collection.assessments[0].cross_input,
                **{
                    field: getattr(collection.assessments[0].cross_input, field) + 1,
                },
            )
            tampered_assessment = replace(
                collection.assessments[0],
                cross_input=tampered_input,
            )
            with self.subTest(field=field):
                with self.assertRaises(ValueError):
                    replace(
                        collection,
                        assessments=(
                            tampered_assessment,
                            *collection.assessments[1:],
                        ),
                    )


if __name__ == "__main__":
    unittest.main()
