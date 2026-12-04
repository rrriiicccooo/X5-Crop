"""Formal Cross admission and replay for separately measured aperture edges."""

from dataclasses import replace
from types import SimpleNamespace
import unittest

from tools.regression.report_validation import _read_common_proof
from tools.tests.cross_fixture_support import aspect_input
from tools.tests.template_test_support import phase_template
from tools.tests.test_independent_native_cross_direction_contract import _scope, _pair
from tools.tests.test_photo_frame_output_replay_contract import _fixture, _produce, _validate, _changed
from x5crop.domain import FiniteInterval
from x5crop.detection.photo_geometry.model import BoundaryAxis, BoundaryRole
from x5crop.detection.photo_geometry.template_cross import fit_template_cross
from x5crop.detection.photo_geometry.template_cross_model import (
    CrossFitCompetition, CrossFitStatus, CrossLineProjectionBasis,
)
from x5crop.detection.photo_geometry.template_photo_frame_cross import photo_frame_native_direction_proof_bounds
from x5crop.detection.photo_geometry.template_native_cross_directions import verify_independent_native_cross_direction_proof
from x5crop.report.read_models import typed_read_model


def _inputs(*, scoped=True):
    scope = _scope()
    top, bottom = _pair(scope)
    if not scoped:
        top, bottom = (replace(binding, measurement_scope_id=None) for binding in (top, bottom))
    return aspect_input(
        template=phase_template(3), fixed_height_px=FiniteInterval(98.0, 102.0),
        canonical_fixed_height_px=100.0,
        lane_reference_trace_px=scope.domain.common_interior_px.center,
        boundary_axis=BoundaryAxis.Y, top_bindings=(top,), bottom_bindings=(bottom,),
        registered_trace_coordinates_px=scope.registered_trace_coordinates_px,
        longitudinal_support_domain_groups_px=((scope.domain.common_interior_px,),) if scoped else (),
        photo_frame_measurement_scope=scope if scoped else None,
    )


class IndependentNativeCrossOutputAuthorityContractTest(unittest.TestCase):
    def test_complete_scoped_nonparallel_pair_resolves_with_original_native_geometry(self):
        inputs = _inputs()
        result = fit_template_cross(inputs)
        self.assertEqual(result.status, CrossFitStatus.RESOLVED)
        self.assertIsNone(result.best.selected_direction)
        self.assertIsNone(result.best.parallel_direction_interval_degrees)
        self.assertIsNotNone(result.best.independent_native_direction_proof)
        self.assertTrue(result.best.has_complete_direction_authority)
        self.assertEqual(result.best.direct_bindings, (*inputs.top_bindings, *inputs.bottom_bindings))
        self.assertEqual(result.best.fixed_height_px, inputs.fixed_height_px)
        self.assertEqual(result.best.top_full_interval_px, inputs.top_bindings[0].full_interval_px)
        self.assertEqual(result.best.bottom_full_interval_px, inputs.bottom_bindings[0].full_interval_px)

    def test_unscoped_pair_keeps_the_existing_shared_direction_requirement(self):
        result = fit_template_cross(_inputs(scoped=False))
        self.assertNotEqual(result.status, CrossFitStatus.RESOLVED)
        self.assertFalse(any(group.fit.independent_native_direction_proof is not None
                             for group in (*result.fit_groups, *result.conditional_fit_groups)))

    def test_lost_native_role_or_support_never_gets_the_new_authority(self):
        inputs = _inputs()
        top, bottom = inputs.top_bindings[0], inputs.bottom_bindings[0]
        for changed in (replace(top, role_authorized=False),
                        replace(top, independent_support_region_count=2),
                        replace(top, source_spanning_continuous=False)):
            with self.subTest(binding=changed), self.assertRaises(ValueError):
                original = fit_template_cross(inputs).best
                replace(original, direct_bindings=(changed, bottom))

    def test_proof_cannot_be_rebound_to_changed_reference_or_native_geometry(self):
        fit = fit_template_cross(_inputs()).best
        with self.assertRaises(ValueError):
            replace(fit, lane_reference_trace_px=fit.lane_reference_trace_px + 1.0)
        top, bottom = fit.direct_bindings
        raw = list(top.trace_position_intervals_px)
        raw[1] = FiniteInterval(raw[1].minimum - 0.001, raw[1].maximum)
        with self.assertRaises(ValueError):
            replace(fit, direct_bindings=(replace(top, trace_position_intervals_px=tuple(raw)), bottom))
        review = replace(fit, line_projection_basis=CrossLineProjectionBasis.RETAINED_REVIEW_STATISTICAL_FIT)
        self.assertFalse(review.has_complete_direction_authority)

    def test_complete_typed_replay_rejects_tampered_marker_and_missing_field(self):
        cross = fit_template_cross(_inputs())
        value = typed_read_model(cross)
        self.assertEqual(_read_common_proof(value, CrossFitCompetition), cross)
        changed = typed_read_model(cross)
        changed['best']['independent_native_direction_proof']['top_geometry_fingerprint'] = '0' * 64
        with self.assertRaises(ValueError):
            _read_common_proof(changed, CrossFitCompetition)
        # CrossFit authenticates its parents; the complete Frame owner also
        # binds the span. Even a smaller span with unchanged extreme bands
        # must fail that second check against the original scope.
        proof = cross.best.independent_native_direction_proof
        changed_proof = replace(proof, sequence_span_px=FiniteInterval(
            proof.sequence_span_px.minimum, proof.sequence_span_px.maximum - 0.01))
        with self.assertRaises(ValueError):
            verify_independent_native_cross_direction_proof(
                changed_proof, *cross.best.direct_bindings,
                scope=_inputs().photo_frame_measurement_scope,
            )
        changed = typed_read_model(cross)
        del changed['best']['independent_native_direction_proof']
        with self.assertRaises(ValueError):
            _read_common_proof(changed, CrossFitCompetition)

    def test_failed_attempts_keep_reservation_and_full_collection_replays_it(self):
        inputs = _inputs()
        def registration(top):
            return SimpleNamespace(registered=SimpleNamespace(
                top_bindings=(top,), bottom_bindings=inputs.bottom_bindings))
        before = photo_frame_native_direction_proof_bounds((registration(inputs.top_bindings[0]),), ())
        failed = replace(inputs.top_bindings[0], role_authorized=False)
        self.assertEqual(photo_frame_native_direction_proof_bounds((registration(failed),), ()), before)
        self.assertGreater(before[0], 0)
        case = _fixture()
        batch, attempt = _produce(case)
        self.assertGreater(batch.work.native_direction_proof_visit_bound, 0)
        _validate(case, batch, attempt)
        tampered = _changed(batch, work=_changed(batch.work, native_direction_proof_visit_bound=0))
        with self.assertRaises(ValueError):
            _validate(case, tampered, attempt)


if __name__ == '__main__':
    unittest.main()
