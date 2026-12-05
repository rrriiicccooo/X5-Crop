"""Report replay must independently bind the complete coherent Cross ledger."""

from dataclasses import fields, replace
from types import SimpleNamespace
import unittest

from tools.regression.coherent_cross_validation import (
    validate_coherent_cross_registration,
)
from tools.tests.test_coherent_cross_role_support_contract import _batch_fixture
from tools.tests.photo_geometry_support import make_side_measurement_set
from tools.tests.template_test_support import phase_template
from x5crop.domain import FiniteInterval, ObservationId, PositiveInterval
from x5crop.detection.photo_geometry import template_registration as registration
from x5crop.detection.photo_geometry.boundary_fitting import (
    fit_format_bound_boundary_observation,
)
from x5crop.detection.photo_geometry.coherent_cross_roles import (
    CoherentCrossRoleWork,
    project_coherent_cross_roles,
)
from x5crop.detection.photo_geometry.model import BoundaryAxis, BoundaryRole, QueryPurpose
from x5crop.detection.photo_geometry.template_cross_model import (
    CrossEvidence,
    CrossHeightInferenceBasis,
    CrossRoleBinding,
)
from x5crop.detection.photo_geometry.template_cross_candidates import (
    _fit_from_candidate, _single_candidate,
)
from x5crop.detection.photo_geometry.template_registration import RegisteredCrossEvidence
from x5crop.run_local_identity import source_identity_scope


def _malformed(value, **updates):
    """Make a typed payload inconsistent without invoking its constructor."""
    result = object.__new__(type(value))
    for field in fields(value):
        object.__setattr__(result, field.name, updates.get(field.name, getattr(value, field.name)))
    return result


def _complete_case():
    observations, bindings, measurements = _batch_fixture()
    projected, work = project_coherent_cross_roles(
        observations,
        bindings,
        measurements,
        maximum_value_visits=1_000_000,
        maximum_temporary_bytes=1_000_000,
    )
    return observations, bindings, measurements, projected, work


def _membership(observations):
    return SimpleNamespace(
        original_observation_ids=tuple(item.observation_id for item in observations),
    )


def _corridor_measurement(measurement, *, query_id, purpose, trace_coordinates):
    query = replace(
        measurement.query,
        query_id=query_id,
        purpose=purpose,
        boundary_axis=BoundaryAxis.Y,
        trace_positions_px=tuple(trace_coordinates),
    )
    transitions = tuple(
        replace(
            item,
            query_id=query_id,
            trace_ordinal=index,
            trace_coordinate_px=trace,
        )
        for index, (item, trace) in enumerate(
            zip(measurement.transitions, trace_coordinates, strict=True)
        )
    )
    return replace(
        measurement,
        query=query,
        transitions=transitions,
        coverage=replace(measurement.coverage, query_id=query_id),
    )


def _local_refinement_case():
    _unused_observations, _unused_bindings, coherent_measurements = _batch_fixture()
    coherent_bottom = coherent_measurements[1]
    traces = coherent_bottom.query.trace_positions_px
    top = _corridor_measurement(
        make_side_measurement_set(((130.0,),) * len(traces)),
        query_id="local:top:query",
        purpose=QueryPurpose.TOP_CORRIDOR,
        trace_coordinates=traces,
    )

    bottom_transitions = []
    for index, transition in enumerate(coherent_bottom.transitions):
        bottom_transitions.append(
            replace(
                transition,
                transition_id=ObservationId(f"local:original:{index}"),
                canonical_coordinate_px=201.0,
                localization_interval_px=FiniteInterval(200.0, 202.0),
                physical_position_interval_px=FiniteInterval(200.0, 202.0),
            )
        )
        local_texture = replace(
            transition.native_background_texture,
            left_texture_mean=20.0,
            right_texture_mean=10.0,
        )
        bottom_transitions.append(
            replace(
                transition,
                transition_id=ObservationId(f"local:derived:{index}"),
                canonical_coordinate_px=210.0,
                localization_interval_px=FiniteInterval(200.0, 211.0),
                physical_position_interval_px=FiniteInterval(200.0, 211.0),
                left_tone_mean=20.0,
                right_tone_mean=10.0,
                left_texture_mean=20.0,
                right_texture_mean=10.0,
                native_background_texture=local_texture,
            )
        )
    bottom = replace(coherent_bottom, transitions=tuple(bottom_transitions))

    with source_identity_scope():
        top_observation = fit_format_bound_boundary_observation(
            top,
            transition_ids=tuple(item.transition_id for item in top.transitions),
            role=BoundaryRole.TOP,
            source_axis_long=BoundaryAxis.X,
            boundary_axis_scale_px_per_mm=PositiveInterval.exact(10.0),
            minimum_independent_support_regions=3,
        )
        original_bottom_ids = tuple(
            item.transition_id for item in bottom.transitions[::2]
        )
        bottom_observation = fit_format_bound_boundary_observation(
            bottom,
            transition_ids=original_bottom_ids,
            role=BoundaryRole.BOTTOM,
            source_axis_long=BoundaryAxis.X,
            boundary_axis_scale_px_per_mm=PositiveInterval.exact(10.0),
            minimum_independent_support_regions=3,
        )
        if top_observation is None or bottom_observation is None:
            raise AssertionError("local coherent refinement fixture lost a real fit")
        top_binding = CrossRoleBinding.from_measurement(
            registration._canonical_cross_run(top_observation, top),
            top_observation,
            lane_reference_trace_px=25.0,
            boundary_axis=BoundaryAxis.Y,
        )
        bottom_binding = CrossRoleBinding.from_measurement(
            registration._canonical_cross_run(bottom_observation, bottom),
            bottom_observation,
            lane_reference_trace_px=25.0,
            boundary_axis=BoundaryAxis.Y,
        )
        registered = RegisteredCrossEvidence(
            top_bindings=(top_binding,),
            bottom_bindings=(bottom_binding,),
            observations=(top_observation, bottom_observation),
            fit_attempt_count=2,
            registered_top_run_count=1,
            registered_bottom_run_count=1,
        )
        projected, coherent_work = project_coherent_cross_roles(
            registered.observations,
            (*registered.top_bindings, *registered.bottom_bindings),
            (top, bottom),
            maximum_value_visits=1_000_000,
            maximum_temporary_bytes=1_000_000,
        )
        registered = replace(
            registered,
            top_bindings=tuple(item for item in projected if item.role == BoundaryRole.TOP),
            bottom_bindings=tuple(item for item in projected if item.role == BoundaryRole.BOTTOM),
            coherent_role_work=coherent_work,
        )
        if not top_binding.role_authorized or bottom_binding.role_authorized:
            raise AssertionError("local fixture changed its measured role authorization")
        refined = registration.register_template_local_cross_refinements(
            registered,
            top_measurement=top,
            bottom_measurement=bottom,
            width_axis=BoundaryAxis.X,
            height_axis=BoundaryAxis.Y,
            height_scale_px_per_mm=PositiveInterval.exact(10.0),
            lane_reference_trace_px=25.0,
            fixed_height_px=FiniteInterval(79.0, 81.0),
            canonical_height_px=80.0,
            longitudinal_support_domain_groups_px=((
                FiniteInterval(100.0, 180.0),
                FiniteInterval(180.1, 250.0),
                FiniteInterval(250.1, 320.0),
            ),),
        )
    return registered, refined, coherent_work, bottom_observation


class CoherentCrossReportContractTest(unittest.TestCase):
    def test_complete_work_replays_and_binding_order_is_independent(self):
        observations, _bindings, measurements, projected, work = _complete_case()
        replayed, replayed_work = validate_coherent_cross_registration(
            observations=observations,
            bindings=projected,
            measurements=measurements,
            work=work,
            base_work=work,
        )
        self.assertEqual(replayed, projected)
        self.assertEqual(replayed_work, work)

        reversed_bindings = tuple(reversed(projected))
        replayed, replayed_work = validate_coherent_cross_registration(
            observations=observations,
            bindings=reversed_bindings,
            measurements=measurements,
            work=work,
            base_work=work,
        )
        self.assertEqual(replayed, reversed_bindings)
        self.assertEqual(replayed_work, work)

    def test_missing_or_wrong_original_proof_is_rejected(self):
        observations, _bindings, measurements, projected, work = _complete_case()
        missing = replace(projected[0], coherent_role_support=None)
        with self.assertRaisesRegex(ValueError, "positive|witness"):
            validate_coherent_cross_registration(
                observations=observations,
                bindings=(missing, projected[1]),
                measurements=measurements,
                work=work,
            )

        wrong_role = _malformed(
            projected[1],
            coherent_role_support=projected[0].coherent_role_support,
        )
        with self.assertRaisesRegex(ValueError, "positive|witness"):
            validate_coherent_cross_registration(
                observations=observations,
                bindings=(projected[0], wrong_role),
                measurements=measurements,
                work=work,
            )

    def test_derived_proof_cannot_be_transferred_to_a_postmembership_binding(self):
        observations, _bindings, measurements, projected, work = _complete_case()
        derived = _malformed(
            projected[0],
            observation_id=ObservationId("cross:derived:binding"),
            run_id="cross:run:derived",
        )
        with self.assertRaisesRegex(ValueError, "derived"):
            validate_coherent_cross_registration(
                observations=observations,
                bindings=(*projected, derived),
                measurements=measurements,
                work=work,
            )

    def test_membership_original_ids_filter_extra_derived_members_but_not_subsets(self):
        observations, bindings, measurements, projected, work = _complete_case()
        derived_id = ObservationId("cross:derived:observation")
        derived_observation = SimpleNamespace(
            observation_id=derived_id,
            role=BoundaryRole.TOP,
            transition_ids=observations[0].transition_ids,
            trace_coordinates_px=observations[0].trace_coordinates_px,
            physical_line_region=observations[0].physical_line_region,
        )
        derived_binding = replace(
            bindings[0],
            observation_id=derived_id,
            run_id="cross:run:derived",
        )
        membership = _membership(observations)
        replayed, replayed_work = validate_coherent_cross_registration(
            observations=(*observations, derived_observation),
            bindings=(*projected, derived_binding),
            measurements=measurements,
            work=work,
            membership=membership,
            base_work=work,
        )
        self.assertEqual(replayed, projected)
        self.assertEqual(replayed_work, work)

        favorable_membership = SimpleNamespace(
            original_observation_ids=(observations[0].observation_id,),
        )
        with self.assertRaisesRegex(ValueError, "complete membership|original set"):
            validate_coherent_cross_registration(
                observations=(*observations, derived_observation),
                bindings=(*projected, derived_binding),
                measurements=measurements,
                work=work,
                membership=favorable_membership,
                base_work=work,
            )

    def test_missing_original_member_or_work_subset_is_rejected(self):
        observations, _bindings, measurements, projected, work = _complete_case()
        with self.assertRaisesRegex(ValueError, "omitted|original observation"):
            validate_coherent_cross_registration(
                observations=observations,
                bindings=projected[:-1],
                measurements=measurements,
                work=work,
            )

        subset_work = _malformed(
            work,
            input_observation_ids=work.input_observation_ids[:1],
        )
        with self.assertRaisesRegex(ValueError, "complete base set|original observation"):
            validate_coherent_cross_registration(
                observations=observations,
                bindings=projected,
                measurements=measurements,
                work=subset_work,
            )

    def test_raw_parent_native_scalar_and_lattice_changes_are_rejected(self):
        observations, _bindings, measurements, projected, work = _complete_case()

        raw_parent = replace(
            measurements[0].transitions[0],
            transition_id=ObservationId("cross:mutated:raw-parent"),
        )
        changed_raw = (
            replace(measurements[0], transitions=(raw_parent, *measurements[0].transitions[1:])),
            measurements[1],
        )
        with self.assertRaises(ValueError):
            validate_coherent_cross_registration(
                observations=observations,
                bindings=projected,
                measurements=changed_raw,
                work=work,
            )

        original_transition = measurements[0].transitions[0]
        changed_texture = replace(
            original_transition.native_background_texture,
            coherent_left_texture_mean=30.0,
        )
        changed_native = replace(
            original_transition,
            native_background_texture=changed_texture,
        )
        changed_native_measurements = (
            replace(
                measurements[0],
                transitions=(changed_native, *measurements[0].transitions[1:]),
            ),
            measurements[1],
        )
        with self.assertRaises(ValueError):
            validate_coherent_cross_registration(
                observations=observations,
                bindings=projected,
                measurements=changed_native_measurements,
                work=work,
            )

        shifted_traces = (
            measurements[0].query.trace_positions_px[0] + 1,
            *measurements[0].query.trace_positions_px[1:],
        )
        changed_lattice = (
            replace(
                measurements[0],
                query=replace(
                    measurements[0].query,
                    trace_positions_px=shifted_traces,
                ),
            ),
            measurements[1],
        )
        with self.assertRaises(ValueError):
            validate_coherent_cross_registration(
                observations=observations,
                bindings=projected,
                measurements=changed_lattice,
                work=work,
            )

    def test_tampered_work_fee_or_base_receipt_is_rejected(self):
        observations, _bindings, measurements, projected, work = _complete_case()
        tampered_work = _malformed(
            work,
            planning_value_visit_bound=work.planning_value_visit_bound - 1,
        )
        with self.assertRaisesRegex(ValueError, "reproducible|work"):
            validate_coherent_cross_registration(
                observations=observations,
                bindings=projected,
                measurements=measurements,
                work=tampered_work,
            )

        tampered_base = _malformed(
            work,
            peak_temporary_byte_bound=work.peak_temporary_byte_bound + 1,
        )
        with self.assertRaisesRegex(ValueError, "disagree"):
            validate_coherent_cross_registration(
                observations=observations,
                bindings=projected,
                measurements=measurements,
                work=work,
                base_work=tampered_base,
            )

    def test_incomplete_planning_with_empty_work_ids_replays_membership_originals(self):
        observations, bindings, measurements = _batch_fixture()
        projected, work = project_coherent_cross_roles(
            observations,
            bindings,
            measurements,
            maximum_value_visits=0,
            maximum_temporary_bytes=1_000_000,
        )
        self.assertIsInstance(work, CoherentCrossRoleWork)
        self.assertFalse(work.planning_complete)
        self.assertEqual(work.input_observation_ids, ())

        replayed, replayed_work = validate_coherent_cross_registration(
            observations=observations,
            bindings=bindings,
            measurements=measurements,
            work=work,
            membership=_membership(observations),
            base_work=work,
        )
        self.assertEqual(replayed, projected)
        self.assertEqual(replayed_work, work)
        self.assertEqual(len(replayed), len(observations))
        self.assertEqual(replayed_work.raw_transition_counts, (len(measurements[0].transitions),) * 2)

    def test_local_refinement_preserves_coherent_work_and_old_proof(self):
        registered, refined, coherent_work, original_bottom = _local_refinement_case()
        self.assertFalse(coherent_work.bound_exceeded)
        self.assertEqual(coherent_work.qualified_observation_count, 1)
        self.assertEqual(refined.coherent_role_work, coherent_work)
        self.assertEqual(refined.work_receipt.coherent_role_work, coherent_work)
        self.assertEqual(
            refined.work_receipt.local_refinement_scope_count,
            registered.work_receipt.local_refinement_scope_count + 1,
        )

        old_bottom = next(
            item for item in refined.bottom_bindings
            if item.observation_id == original_bottom.observation_id
        )
        self.assertIsNotNone(old_bottom.coherent_role_support)
        local_bindings = tuple(
            item
            for item in refined.bottom_bindings
            if item.evidence == CrossEvidence.TEMPLATE_LOCAL_REFINEMENT
        )
        self.assertEqual(len(local_bindings), 1)
        self.assertIsNone(local_bindings[0].coherent_role_support)

    def test_inferred_side_keeps_effective_parent_permission_and_explicit_inference(self):
        registered, _refined, _work, original_bottom = _local_refinement_case()
        parent = next(binding for binding in registered.bottom_bindings
                      if binding.observation_id == original_bottom.observation_id)
        self.assertFalse(parent.role_authorized)
        self.assertTrue(parent.has_aperture_role_authority)
        candidate = _single_candidate(parent,
            fixed_height=FiniteInterval(79.0, 81.0), canonical_height_px=80.0,
            height_inference_basis=CrossHeightInferenceBasis.CALIBRATED_FORMAT_HEIGHT)
        self.assertIsNotNone(candidate)
        fit = _fit_from_candidate(candidate, template=phase_template(1), lane_reference_trace_px=25.0)
        inferred = fit.inferred_bindings[0]
        self.assertEqual(inferred.role, BoundaryRole.TOP)
        self.assertEqual(inferred.evidence, CrossEvidence.CALIBRATED_FORMAT_HEIGHT_INFERRED)
        self.assertEqual(inferred.source_observation_ids, (parent.observation_id,))
        self.assertTrue(inferred.has_aperture_role_authority)
        self.assertIsNone(inferred.coherent_role_support)
        self.assertIsNotNone(inferred.projected_shift_px(source_trace_px=25.0, target_trace_px=200.0))
        self.assertFalse(fit.direct_bindings[0].role_authorized)


if __name__ == "__main__":
    unittest.main()
