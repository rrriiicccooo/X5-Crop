"""Retain complete Frame metrology when one canonical path is uncovered.

The positive fixture is the production collection fixture with six traces per
Frame.  Six traces make the native association owner produce a real spanning
path.  The coverage loss is an explicit typed fault injection, not a claim
about a raw-pixel producer.  It does not edit the raw measurement, the native
association result, or the numerical work receipt.  Typed report
serialization is checked, but this file does not claim a complete report
replay.  The fault models a conservative canonical-materialization gap while
keeping the complete native proof alive.
"""

from __future__ import annotations

from dataclasses import replace
import unittest
from unittest.mock import patch

from tools.regression.photo_frame_report_validation import (
    read_photo_frame_registration_stage,
)
from tools.regression.report_validation import _read_common_proof
from tools.tests.test_native_photo_frame_height_contract import _source
from tools.tests.test_photo_frame_cross_collection_contract import (
    _build_collection,
    _build_inputs,
)
from tools.tests.test_photo_frame_output_replay_contract import EXTENT
from tools.tests.test_photo_frame_registration_order_replay_contract import _case
from tools.tests.test_source_native_output_size_contract import (
    _global_cross_fit,
    _review_sequence,
)
from x5crop.detection.photo_geometry.model import BoundaryAxis
from x5crop.detection.photo_geometry.template_family_membership import (
    MAXIMUM_MEMBERSHIP_VISITS,
)
from x5crop.detection.photo_geometry.template_photo_frame_collection import (
    PhotoFrameCrossFailureKind,
    PhotoFrameCrossRegistrationStage,
    assess_photo_frame_cross_stage,
    register_photo_frame_cross_stage,
)
from x5crop.detection.photo_geometry.template_photo_frame_output_size import (
    native_photo_frame_output_size_assessment,
    native_source_output_size_assessment,
)
from x5crop.detection.photo_geometry.template_placement import compose_format_placement
from x5crop.domain import FiniteInterval
from x5crop.report.read_models import typed_read_model


FRAME_TRACES = (
    25,
    35,
    45,
    55,
    65,
    75,
    105,
    115,
    125,
    135,
    145,
    155,
    185,
    195,
    205,
    215,
    225,
    235,
)


def _coverage_gap_registration(registration):
    """Inject one conservative typed coverage loss into a real registration."""

    binding = registration.registered.top_bindings[0]
    if binding.independent_support_region_count != 3:
        raise AssertionError("fixture no longer starts with full independent coverage")
    degraded_binding = replace(binding, independent_support_region_count=2)
    degraded_registered = replace(
        registration.registered,
        top_bindings=tuple(
            degraded_binding if item is binding else item
            for item in registration.registered.top_bindings
        ),
    )
    degraded_registration = replace(
        registration,
        registered=degraded_registered,
    )
    return degraded_registration


def _coverage_gap_stage(stage: PhotoFrameCrossRegistrationStage):
    """Withdraw one real binding's independent coverage, retaining its proof."""

    return replace(
        stage,
        registrations=tuple(
            _coverage_gap_registration(registration)
            if index == 1
            else registration
            for index, registration in enumerate(stage.registrations)
        ),
        failure_kind=PhotoFrameCrossFailureKind.PEAK_REGISTRATION_UNAVAILABLE,
    )


def _register_stage_with_coverage_gap(inputs, budget):
    """Run the actual stage loop while injecting one typed registration gap.

    The wrapper delegates every registration to the production factory.  It
    only withdraws one independent-support fact from the second returned
    registration; it never sets ``peak_associations_complete`` or replaces
    the native association result.
    """

    import x5crop.detection.photo_geometry.template_photo_frame_collection as owner

    original = owner.register_prepared_photo_frame_cross
    calls = []

    def wrapped(prepared, **kwargs):
        registration = original(prepared, **kwargs)
        calls.append(registration)
        return (
            _coverage_gap_registration(registration)
            if len(calls) == 2
            else registration
        )

    with patch.object(owner, "register_prepared_photo_frame_cross", wrapped):
        stage = register_photo_frame_cross_stage(
            phase=inputs.phase,
            source_width_authority=None,
            sequence_edges=inputs.phase_edges,
            measurement_sets=inputs.measurement_sets,
            source_extent=inputs.source_extent,
            width_axis=inputs.width_axis,
            budget=budget,
            use_resolved_grid_scope=True,
        )
    return stage, tuple(calls)


class PhotoFrameIncompleteRegistrationMetrologyContractTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # The existing typed fixture is reused only as a source of real phase,
        # query, domain, budget, and raw measurement owners.  Six traces per
        # Frame are required for each native association to have a real path.
        cls.inputs = _build_inputs(traces=FRAME_TRACES)
        cls.baseline = _build_collection(cls.inputs)
        cls.stage = register_photo_frame_cross_stage(
            phase=cls.inputs.phase,
            source_width_authority=None,
            sequence_edges=cls.inputs.phase_edges,
            measurement_sets=cls.inputs.measurement_sets,
            source_extent=cls.inputs.source_extent,
            width_axis=cls.inputs.width_axis,
            budget=cls.baseline.budget,
            use_resolved_grid_scope=True,
        )
        if cls.stage is None or not cls.stage.complete:
            raise AssertionError("complete typed Frame registration fixture was not built")
        if any(
            not registration.peak_associations_complete
            for registration in cls.stage.registrations
        ):
            raise AssertionError("positive fixture lost complete native coverage")
        if any(
            len(association.result.paths) != 1
            for registration in cls.stage.registrations
            for association in registration.peak_associations
        ):
            raise AssertionError("positive fixture did not retain a real native path")
        cls.incomplete_stage, cls.registration_calls = _register_stage_with_coverage_gap(
            cls.inputs,
            cls.baseline.budget,
        )
        if cls.incomplete_stage is None:
            raise AssertionError("coverage-gap stage was not constructed")
        cls.incomplete_collection = assess_photo_frame_cross_stage(
            cls.incomplete_stage,
            phase=cls.inputs.phase,
            original_cross_input=cls.inputs.original_input,
            coarse_bindings=(),
        )

        # Build a real parent placement and source geometry for the independent
        # source-size donor owner.  The placement Cross fit is a globalized copy
        # of Frame 1's actual fit, not a fabricated SimpleNamespace.
        cls.source = _source()
        cls.sequence = _review_sequence(cls.inputs)
        cls.placement = compose_format_placement(
            lane_id="lane:incomplete-registration-metrology",
            frame_spec=cls.source.frame_spec,
            source_scan_geometry=cls.source,
            sequence_fit=cls.sequence,
            global_lattice_authority=None,
            cross_fit=_global_cross_fit(cls.incomplete_collection),
            width_axis=BoundaryAxis.X,
            height_axis=BoundaryAxis.Y,
            width_authority_px=FiniteInterval(0.0, 300.0),
            height_authority_px=FiniteInterval(0.0, 280.0),
            placement_id="placement:incomplete-registration-metrology",
        )

    def test_full_native_registration_is_a_real_multi_frame_positive(self):
        self.assertIsNone(self.stage.failure_kind)
        self.assertEqual(len(self.stage.frame_scopes), 3)
        self.assertEqual(len(self.stage.registrations), 3)
        self.assertEqual(
            tuple(
                registration.scope.registered_trace_coordinates_px
                for registration in self.stage.registrations
            ),
            (FRAME_TRACES[:6], FRAME_TRACES[6:12], FRAME_TRACES[12:]),
        )
        self.assertTrue(
            all(
                association.result.state.value == "complete"
                for registration in self.stage.registrations
                for association in registration.peak_associations
            )
        )
        self.assertTrue(
            all(
                registration.registered.coherent_role_work is not None
                and registration.registered.membership_receipt.state.value == "complete"
                for registration in self.stage.registrations
            )
        )

    def test_peak_gap_keeps_all_registration_and_assessment_work(self):
        incomplete = self.incomplete_stage

        # This is the causal regression guard: all three real factory calls
        # happened inside register_photo_frame_cross_stage, including the
        # logically uncovered middle Frame.
        self.assertEqual(len(self.registration_calls), 3)
        self.assertTrue(
            all(registration.peak_associations_complete for registration in self.registration_calls)
        )
        self.assertEqual(len(incomplete.registrations), 3)
        self.assertEqual(
            tuple(
                registration.peak_associations_complete
                for registration in incomplete.registrations
            ),
            (True, False, True),
        )
        self.assertTrue(
            all(
                registration.registered.coherent_role_work is not None
                for registration in incomplete.registrations
            )
        )
        self.assertEqual(
            incomplete.work.native_peak_association_retained_byte_bound,
            self.stage.work.native_peak_association_retained_byte_bound,
        )
        self.assertEqual(len(incomplete.registrations), 3)
        self.assertTrue(
            all(
                association.result.state.value == "complete"
                for registration in incomplete.registrations
                for association in registration.peak_associations
            )
        )

        collection = assess_photo_frame_cross_stage(
            incomplete,
            phase=self.inputs.phase,
            original_cross_input=self.inputs.original_input,
            coarse_bindings=(),
        )
        self.assertEqual(
            collection.failure_kind,
            PhotoFrameCrossFailureKind.PEAK_REGISTRATION_UNAVAILABLE,
        )
        self.assertFalse(collection.complete)
        self.assertEqual(len(collection.registrations), 3)
        self.assertEqual(len(collection.assessments), 3)
        self.assertEqual(
            tuple(
                None if assessment.member_fits is None else len(assessment.member_fits)
                for assessment in collection.assessments
            ),
            (1, None, 1),
        )
        self.assertIsNotNone(collection.assessments[0].membership_coverage)
        self.assertIsNone(collection.assessments[1].membership_coverage)
        self.assertIsNotNone(collection.assessments[2].membership_coverage)
        self.assertEqual(collection.assessments[1].group_member_indices, ((), ()))
        self.assertEqual(collection.frozen_member_fits, ())

    def test_source_size_review_donates_only_closed_frames(self):
        assessment = native_source_output_size_assessment(
            self.source,
            self.incomplete_collection,
            self.placement,
            source_output_count=3,
        )

        self.assertEqual(
            tuple(donor.frame_ordinal for donor in assessment.donors),
            (1, 3),
        )
        self.assertIsNotNone(assessment.proof)
        self.assertEqual(assessment.proof.frame_scopes, self.incomplete_collection.frame_scopes)
        self.assertEqual(len(assessment.proof.frame_scopes), 3)
        self.assertEqual(
            tuple(donor.frame_ordinal for donor in assessment.proof.donors),
            (1, 3),
        )
        self.assertIsNone(assessment.failure)

        # The complete-output sizing consumer is intentionally stricter: the
        # unresolved Frame 2 must not be promoted into a complete batch.
        with self.assertRaises(ValueError):
            native_photo_frame_output_size_assessment(
                self.source,
                self.incomplete_collection,
            )

    def test_memory_search_and_membership_bounds_never_emit_output_prefix(self):
        memory_limited = _build_collection(
            self.inputs,
            maximum_temporary_bytes=1,
        )
        self.assertEqual(
            memory_limited.failure_kind,
            PhotoFrameCrossFailureKind.MEMORY_BOUND_EXCEEDED,
        )
        self.assertEqual(memory_limited.registrations, ())
        self.assertEqual(memory_limited.assessments, ())
        self.assertEqual(memory_limited.frozen_member_fits, ())

        search_inputs = _build_inputs(
            traces=FRAME_TRACES,
            maximum_compatible_pairs=1,
            maximum_evaluated_fits=1,
        )
        search_limited = _build_collection(search_inputs)
        self.assertEqual(
            search_limited.failure_kind,
            PhotoFrameCrossFailureKind.CROSS_BOUND_EXCEEDED,
        )
        self.assertEqual(len(search_limited.registrations), 3)
        self.assertEqual(search_limited.assessments, ())
        self.assertEqual(search_limited.frozen_member_fits, ())

        # This existing typed replay fixture has non-zero real membership work.
        # Exhausting the shared visit allowance therefore stops registration at
        # the bounded failure, rather than manufacturing a successful prefix.
        replay = _case()
        exhausted_budget = replace(
            replay.stage.budget,
            initial_membership_visit_count=MAXIMUM_MEMBERSHIP_VISITS,
            initial_retained_scope_bytes=0,
        )
        membership_limited = register_photo_frame_cross_stage(
            phase=replay.prepared.phase_competition,
            source_width_authority=replay.prepared.source_frame_width_authority,
            sequence_edges=replay.prepared.sequence_edges,
            measurement_sets=replay.prepared.measurement_sets,
            source_extent=EXTENT,
            width_axis=BoundaryAxis.X,
            budget=exhausted_budget,
        )
        self.assertEqual(
            membership_limited.failure_kind,
            PhotoFrameCrossFailureKind.MEMBERSHIP_UNAVAILABLE,
        )
        self.assertLess(len(membership_limited.registrations), exhausted_budget.frame_count)
        membership_collection = assess_photo_frame_cross_stage(
            membership_limited,
            phase=replay.prepared.phase_competition,
            original_cross_input=replay.prepared.cross_input,
            coarse_bindings=(),
        )
        self.assertEqual(
            membership_collection.failure_kind,
            PhotoFrameCrossFailureKind.MEMBERSHIP_UNAVAILABLE,
        )
        self.assertEqual(membership_collection.assessments, ())
        self.assertEqual(membership_collection.frozen_member_fits, ())

    def test_forged_failure_prefix_or_fee_is_rejected(self):
        with self.assertRaises(ValueError):
            replace(
                self.stage,
                failure_kind=PhotoFrameCrossFailureKind.PEAK_REGISTRATION_UNAVAILABLE,
            )

        incomplete = _coverage_gap_stage(self.stage)
        with self.assertRaises(ValueError):
            replace(incomplete, failure_kind=None)
        with self.assertRaises(ValueError):
            replace(incomplete, registrations=incomplete.registrations[:-1])

        retained = incomplete.work.native_peak_association_retained_byte_bound
        self.assertGreater(retained, 0)
        with self.assertRaises(ValueError):
            replace(
                incomplete,
                work=replace(
                    incomplete.work,
                    native_peak_association_retained_byte_bound=retained - 1,
                ),
            )

    def test_typed_report_readback_preserves_gap_and_work_receipt(self):
        incomplete = _coverage_gap_stage(self.stage)
        raw = typed_read_model(incomplete)
        decoded = _read_common_proof(raw, PhotoFrameCrossRegistrationStage)
        self.assertEqual(decoded, incomplete)
        self.assertEqual(
            raw["failure_kind"],
            PhotoFrameCrossFailureKind.PEAK_REGISTRATION_UNAVAILABLE.value,
        )
        self.assertEqual(
            raw["work"]["native_peak_association_retained_byte_bound"],
            incomplete.work.native_peak_association_retained_byte_bound,
        )
        self.assertEqual(len(raw["registrations"]), 3)

        lane = {
            "common_h_output": None,
            "photo_frame_cross_attempt": None,
            "photo_frame_registration_stage": raw,
        }
        self.assertEqual(
            read_photo_frame_registration_stage(
                lane,
                read_proof=_read_common_proof,
            ),
            incomplete,
        )


if __name__ == "__main__":
    unittest.main()
