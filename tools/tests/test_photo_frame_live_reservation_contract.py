"""Live native-Frame storage is distinct from the full pre-fit plan.

The main cases use the real three-Frame production builder/fitter.  A small
typed coherent-texture case exercises the witness-body de-duplication owner;
neither fixture grants output, TIFF, golden, or release authority.
"""

from __future__ import annotations

from copy import deepcopy
from dataclasses import replace
import unittest

from tools.regression.report_validation import _read_common_proof
from tools.tests.test_coherent_cross_role_support_contract import _measurement
from tools.tests.test_photo_frame_domain_contract import _fixture
from tools.tests.test_photo_frame_registration_order_replay_contract import (
    _case as _order_case,
)
from x5crop.domain import EvidenceState, WorkspaceExtent
from x5crop.detection.photo_geometry.measurement_model import (
    NATIVE_COHERENT_TEXTURE_REVISION,
)
from x5crop.detection.photo_geometry.model import (
    BoundaryAxis,
    BoundaryRole,
    PHOTO_BOUNDARY_MEASUREMENT_SPEC,
)
from x5crop.detection.photo_geometry.native_background_texture import (
    native_background_texture_query,
    native_texture_planning_visits,
)
from x5crop.detection.photo_geometry.native_texture_batch import (
    plan_native_texture_batch,
)
from x5crop.detection.photo_geometry.profile_adapters import (
    cross_profile_from_regions,
)
from x5crop.detection.photo_geometry.template_photo_frame_collection import (
    PhotoFrameCrossFailureKind,
    PhotoFrameCrossRegistrationStage,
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
    RegisteredCrossEvidence,
    apply_coherent_cross_roles,
    cross_registration_retained_byte_bound,
    register_cross_evidence,
)
from x5crop.detection.photo_geometry.transition_tracking import (
    track_side_transition_regions,
)
from x5crop.report.read_models import typed_read_model
from x5crop.run_local_identity import source_identity_scope


def _coherent_single_frame_registration():
    """Build one real typed Frame whose two bindings retain coherent witnesses."""

    fit, direct, edges = _fixture(
        count=1,
        coordinates=(50.0, 950.0),
        width_axis=BoundaryAxis.X,
    )
    source_extent = WorkspaceExtent(1000, 1000)
    domains = native_photo_frame_domains(
        fit,
        direct,
        edges,
        source_extent=source_extent,
        width_axis=BoundaryAxis.X,
    )
    parents = []
    for role in (BoundaryRole.TOP, BoundaryRole.BOTTOM):
        parent = _measurement(role)
        queries = []
        transitions = []
        for transition in parent.transitions:
            query = native_background_texture_query(
                source_extent,
                parent.query,
                transition,
                PHOTO_BOUNDARY_MEASUREMENT_SPEC,
            )
            queries.append(query)
            left, right = (
                (10.0, 20.0)
                if role == BoundaryRole.TOP
                else (20.0, 10.0)
            )
            native = replace(
                transition.native_background_texture,
                query=query,
                coherent_state=EvidenceState.SUPPORTED,
                coherent_left_texture_mean=left,
                coherent_right_texture_mean=right,
                coherent_basis=NATIVE_COHERENT_TEXTURE_REVISION,
            )
            transitions.append(replace(transition, native_background_texture=native))
        plan = plan_native_texture_batch(tuple(queries))
        coverage = replace(
            parent.coverage,
            pixel_query_count=max(parent.coverage.pixel_query_count, plan.pixel_query_count),
            native_texture_query_count=len(queries),
            native_texture_completed_count=len(queries),
            native_texture_pixel_query_count=plan.pixel_query_count,
            native_texture_value_visit_bound=native_texture_planning_visits(
                len(queries)
            ),
            peak_temporary_bytes=max(
                parent.coverage.peak_temporary_bytes,
                parent.coverage.retained_bytes + plan.peak_temporary_bytes,
            ),
        )
        parents.append(
            replace(parent, transitions=tuple(transitions), coverage=coverage)
        )
    views = photo_frame_measurement_views(parents[0], parents[1], domains)
    if len(views) != 1:
        raise AssertionError("coherent Frame fixture lost its one native domain")
    top, bottom = views[0]
    scope = PhotoFrameMeasurementScope.from_views(top, bottom)
    reference_trace = domains[0].common_interior_px.center
    regions = tuple(
        track_side_transition_regions(
            (view,),
            reference_trace_px=reference_trace,
            boundary_axis_scale_px_per_mm=view.query.boundary_axis_scale_px_per_mm,
            minimum_independent_support_regions=1,
        )
        for view in (top, bottom)
    )
    transition_by_id = {
        str(transition.transition_id): transition
        for view in (top, bottom)
        for transition in view.transitions
    }
    profile = cross_profile_from_regions(
        *regions,
        coordinate_count=source_extent.height,
        transition_by_id=transition_by_id,
    )
    with source_identity_scope():
        registered = register_cross_evidence(
            profile=profile,
            top_measurement=top,
            bottom_measurement=bottom,
            width_axis=BoundaryAxis.X,
            height_axis=BoundaryAxis.Y,
            height_scale_px_per_mm=top.query.boundary_axis_scale_px_per_mm,
            lane_reference_trace_px=reference_trace,
            maximum_runs_per_role=256,
            defer_membership=True,
            photo_frame_scope=scope,
        )
        registered = apply_coherent_cross_roles(
            registered,
            top_measurement=top,
            bottom_measurement=bottom,
            maximum_value_visits=10_000_000,
            maximum_temporary_bytes=10_000_000,
        )
    raw_ids = tuple(
        sorted(
            (transition.transition_id for view in (top, bottom) for transition in view.transitions),
            key=str,
        )
    )
    scoped_registered = namespace_frame_registration(registered, scope, raw_ids)
    return PhotoFrameCrossRegistration(
        scope,
        scoped_registered,
        raw_ids,
        tracking_work_bound=0,
        peak_associations=(),
    )


class PhotoFrameLiveReservationContractTest(unittest.TestCase):
    def test_full_plan_survives_but_live_work_uses_actual_prefix_and_future_coherent_request(self):
        case = _order_case()
        stage = case.stage
        self.assertTrue(stage.complete)
        self.assertEqual(len(stage.registrations), stage.budget.frame_count)

        planned = stage.work.registration_retained_byte_bounds
        self.assertEqual(len(planned), 3)
        self.assertGreater(
            planned[1], stage.registrations[1].retained_byte_bound
        )
        coherent_requested = sum(
            0
            if item.registered.coherent_role_work is None
            else item.registered.coherent_role_work.requested_retained_byte_bound
            for item in stage.registrations
        )
        expected_live = (
            stage.work.domain_proof_retained_byte_bound
            + stage.work.native_peak_association_retained_byte_bound
            + stage.work.solver_retained_byte_bound
            + sum(item.precoherent_retained_byte_bound for item in stage.registrations)
            + coherent_requested
        )
        self.assertEqual(stage.work.retained_byte_bound, expected_live)
        planned_live = (
            stage.work.domain_proof_retained_byte_bound
            + stage.work.native_peak_association_retained_byte_bound
            + stage.work.solver_retained_byte_bound
            + sum(planned)
        )
        self.assertLess(stage.work.retained_byte_bound, planned_live)
        self.assertGreater(
            stage.work.retained_byte_bound,
            stage.work.domain_proof_retained_byte_bound
            + stage.work.native_peak_association_retained_byte_bound
            + sum(item.retained_byte_bound for item in stage.registrations),
        )

    def test_membership_prefix_uses_returned_precoherent_body_not_admission_plan(self):
        stage = _order_case().stage
        prefix = (
            stage.budget.initial_retained_scope_bytes
            + stage.work.domain_proof_retained_byte_bound
            + stage.work.native_peak_association_retained_byte_bound
        )
        for index, registration in enumerate(stage.registrations):
            admission = registration.membership_admission
            self.assertEqual(admission.initial_retained_scope_prefix_bytes, prefix)
            if index:
                self.assertLess(
                    admission.initial_retained_scope_prefix_bytes,
                    stage.budget.initial_retained_scope_bytes
                    + stage.work.registration_retained_byte_bounds[index - 1],
                )
            prefix += registration.precoherent_retained_byte_bound

    def test_private_live_caches_recompute_from_typed_fields_and_cannot_be_injected(self):
        stage = _order_case().stage
        raw = typed_read_model(stage)
        self.assertTrue(
            all(
                not key.startswith("_")
                for registration in raw["registrations"]
                for key in registration
            )
        )
        replayed = _read_common_proof(raw, PhotoFrameCrossRegistrationStage)
        self.assertEqual(replayed, stage)
        self.assertEqual(
            tuple(item.precoherent_retained_byte_bound for item in replayed.registrations),
            tuple(item.precoherent_retained_byte_bound for item in stage.registrations),
        )
        for field in ("_retained_size_bound", "_precoherent_retained_size_bound"):
            with self.subTest(field=field), self.assertRaises(TypeError):
                replace(stage.registrations[0], **{field: 0})
        injected = deepcopy(raw)
        injected["registrations"][0]["_precoherent_retained_size_bound"] = 0
        with self.assertRaises(ValueError):
            _read_common_proof(injected, PhotoFrameCrossRegistrationStage)

    def test_old_plan_prefix_retained_overreport_and_metadata_refund_are_rejected(self):
        stage = _order_case().stage
        third = stage.registrations[2]
        old_plan_prefix = stage.work.registration_retained_byte_bounds[1]
        receipt = replace(
            third.registered.membership_receipt,
            initial_retained_scope_prefix_bytes=old_plan_prefix,
        )
        forged = replace(
            third,
            registered=replace(third.registered, membership_receipt=receipt),
            membership_admission=replace(
                third.membership_admission,
                initial_retained_scope_prefix_bytes=old_plan_prefix,
            ),
        )
        registrations = list(stage.registrations)
        registrations[2] = forged
        with self.assertRaisesRegex(ValueError, "shared membership allowance"):
            replace(stage, registrations=tuple(registrations))

        with self.assertRaisesRegex(ValueError, "live registration"):
            replace(
                stage,
                work=replace(
                    stage.work,
                    retained_byte_bound=stage.work.retained_byte_bound + 1,
                ),
            )

        # Started memory is historical evidence, not a refundable field.
        with self.assertRaises(ValueError):
            replace(
                stage,
                work=replace(
                    stage.work,
                    started_peak_temporary_byte_bound=(
                        stage.work.started_peak_temporary_byte_bound - 1
                    ),
                ),
            )

        for index, registration in enumerate(stage.registrations):
            coherent = registration.registered.coherent_role_work
            forged_work = replace(
                coherent,
                requested_retained_byte_bound=coherent.requested_retained_byte_bound + 1,
            )
            forged_registration = replace(
                registration,
                registered=replace(
                    registration.registered,
                    coherent_role_work=forged_work,
                ),
            )
            changed = list(stage.registrations)
            changed[index] = forged_registration
            with self.subTest(index=index), self.assertRaises(ValueError):
                replace(stage, registrations=tuple(changed))

        with self.assertRaisesRegex(ValueError, "anchor metadata"):
            replace(
                stage,
                work=replace(
                    stage.work,
                    anchor_competition_metadata_visit_bound=(
                        stage.work.anchor_competition_metadata_visit_bound + 1
                    ),
                ),
            )

    def test_real_memory_refusal_keeps_final_canonical_body_and_none_receipt(self):
        stage = _order_case(maximum_bytes=9_000_000).stage
        self.assertEqual(stage.failure_kind, PhotoFrameCrossFailureKind.MEMORY_BOUND_EXCEEDED)
        self.assertEqual(len(stage.registrations), 2)
        self.assertIsNotNone(stage.registrations[0].registered.membership_receipt)
        refused = stage.registrations[-1]
        self.assertIsNone(refused.registered.membership_receipt)
        self.assertGreater(refused.precoherent_retained_byte_bound, 0)
        self.assertFalse(refused.membership_admission.admitted)
        expected_live = (
            stage.work.domain_proof_retained_byte_bound
            + stage.work.native_peak_association_retained_byte_bound
            + stage.work.solver_retained_byte_bound
            + sum(item.precoherent_retained_byte_bound for item in stage.registrations)
            + sum(stage.work.registration_retained_byte_bounds[len(stage.registrations):])
        )
        self.assertEqual(stage.work.retained_byte_bound, expected_live)
        self.assertEqual(len(stage.work.registration_retained_byte_bounds), 3)

    def test_coherent_witness_body_is_counted_once_and_strictly_recomputed(self):
        frame = _coherent_single_frame_registration()
        coherent = frame.registered.coherent_role_work
        self.assertIsNotNone(coherent)
        witness_bytes = sum(
            binding.coherent_role_support.retained_byte_bound
            for binding in (*frame.registered.top_bindings, *frame.registered.bottom_bindings)
            if binding.coherent_role_support is not None
        )
        self.assertGreater(witness_bytes, 0)
        coherent_metadata = coherent.retained_byte_bound - witness_bytes
        self.assertGreater(coherent_metadata, 0)
        cross_body = cross_registration_retained_byte_bound(frame.registered)
        membership_body = sum(
            scope.retained_bytes
            for scope in (
                ()
                if frame.registered.membership_receipt is None
                else frame.registered.membership_receipt.scopes
            )
        )
        fixed_body = (
            16384
            + 64 * len(frame.original_transition_ids)
            + 16 * len(frame.scope.registered_trace_coordinates_px)
            + cross_body
            + membership_body
        )
        self.assertEqual(frame.retained_byte_bound, fixed_body + coherent_metadata)
        self.assertEqual(
            frame.precoherent_retained_byte_bound,
            fixed_body - witness_bytes,
        )
        self.assertLess(
            frame.retained_byte_bound,
            fixed_body + coherent.retained_byte_bound,
        )
        replayed_registered = _read_common_proof(
            typed_read_model(frame.registered), RegisteredCrossEvidence
        )
        replayed = PhotoFrameCrossRegistration(
            frame.scope,
            replayed_registered,
            frame.original_transition_ids,
            frame.tracking_work_bound,
            frame.peak_associations,
        )
        self.assertEqual(replayed.retained_byte_bound, frame.retained_byte_bound)
        self.assertEqual(
            replayed.precoherent_retained_byte_bound,
            frame.precoherent_retained_byte_bound,
        )
        for delta in (-1,1):
            changed=replace(coherent,
                retained_byte_bound=coherent.retained_byte_bound+delta,
                requested_retained_byte_bound=coherent.requested_retained_byte_bound+max(0,delta),
                peak_temporary_byte_bound=coherent.peak_temporary_byte_bound+max(0,delta))
            changed_registration=replace(frame.registered,coherent_role_work=changed)
            with self.subTest(metadata_delta=delta), self.assertRaisesRegex(ValueError,'Frame coherent storage'):
                replace(frame,registered=changed_registration)


if __name__ == "__main__":
    unittest.main()
