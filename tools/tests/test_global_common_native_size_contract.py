"""Typed contracts for resizing an existing global common H output.

The fixtures are synthetic but run through the real Frame collection, source
size assessment, common-output materializer, and report proof reader.  No
pixels, references, gold labels, or mocked authority are involved.
"""

from __future__ import annotations

from dataclasses import replace
import unittest

from tools.regression.report_validation import _read_common_proof
from tools.tests.test_photo_frame_output_replay_contract import _fixture, _produce
from tools.tests.test_source_native_output_size_contract import _unresolved_batch
from x5crop.detection.photo_geometry.template_common_output import (
    CommonHOutput,
    materialize_common_h_output,
)
from x5crop.detection.photo_geometry.template_global_common_size import (
    size_global_common_output,
)
from x5crop.detection.photo_geometry.template_output import (
    common_member_budget_assessment,
)
from x5crop.detection.photo_geometry.template_photo_frame_output_size import (
    NativeCommonOutputSizeProof,
    NativeSourceOutputSizeAssessment,
    NativeSourceSizeFailure,
    native_source_output_size_assessment,
)
from x5crop.report.read_models import typed_read_model
from x5crop.run_local_identity import source_identity_scope
from x5crop.domain import FiniteInterval


def _common_identity_values(common):
    """Return every run-local ID allocated by the original common output."""

    return (
        common.placement_id,
        *(placement.placement_id for placement in common.placements),
        *(output.geometry_id for output in common.output_footprints),
        *(
            member.geometry_id
            for output in common.output_footprints
            for member in output.members
        ),
    )


def _materialize(placements, *, lane, reserved_ids):
    """Materialize a real typed common output in a collision-free scope."""

    with source_identity_scope(reserved_ids=reserved_ids):
        return materialize_common_h_output(
            placements,
            ((0, 1), ()),
            lane=lane,
            layout="horizontal",
        )


class GlobalCommonNativeSizeContractTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        case = _fixture()
        batch, frame_attempt = _produce(case)
        if case.outer is None or frame_attempt is None or frame_attempt.common_output is None:
            raise AssertionError("replay fixture did not produce a typed placement")
        frame_common = frame_attempt.common_output

        parent = case.outer
        second = replace(parent, placement_id="placement:global-second")
        base_ids = (
            case.source.geometry_id,
            parent.placement_id,
            second.placement_id,
        )
        original = _materialize(
            (parent, second), lane=case.prepared.lane, reserved_ids=base_ids,
        )
        if original.failure is not None:
            raise AssertionError(original.failure)

        # The third typed slot remains present and unresolved.  The two closed
        # independent donors still form an output-size proof, while the local
        # collection remains incomplete and cannot become Frame authority.
        local = _unresolved_batch(batch, (3,))
        original_ids = (*base_ids, *_common_identity_values(original))
        with source_identity_scope(reserved_ids=original_ids):
            assessment = native_source_output_size_assessment(
                case.source, local, parent, source_output_count=3,
            )
            if assessment.proof is None:
                raise AssertionError(assessment)
            sized = size_global_common_output(original, assessment)

        cls.case = case
        cls.batch = batch
        cls.local = local
        cls.frame_common = frame_common
        cls.parent = parent
        cls.second = second
        cls.original = original
        cls.assessment = assessment
        cls.sized = sized

    def test_incomplete_local_collection_keeps_donors_and_sizes_given_common_set(self):
        self.assertFalse(self.local.complete)
        self.assertIsNotNone(self.local.failure_kind)
        self.assertIsNone(self.assessment.failure)
        self.assertEqual(
            tuple(donor.frame_ordinal for donor in self.assessment.donors),
            (1, 2),
        )
        self.assertIsNotNone(self.assessment.proof)
        proof = self.sized.native_photo_output_size_proof
        self.assertIsInstance(proof, NativeCommonOutputSizeProof)
        self.assertEqual(
            proof.member_placement_ids,
            (self.parent.placement_id, self.second.placement_id),
        )
        self.assertEqual(proof.original_common_placement_id, self.original.placement_id)
        self.assertIsNone(self.sized.failure)
        self.assertIsNone(self.sized.photo_frame_cross)

    def test_every_closed_donor_enters_the_source_height_or_hull(self):
        proof = self.assessment.proof
        self.assertIsNotNone(proof)
        donors = self.assessment.donors
        expected_hull = FiniteInterval(
            min(donor.height_px.minimum for donor in donors),
            max(donor.height_px.maximum for donor in donors),
        )
        self.assertEqual(proof.donors, donors)
        self.assertEqual(proof.height_hull_px, expected_hull)
        self.assertEqual(proof.donors, self.sized.native_photo_output_size_proof.measurement.donors)

    def test_resize_preserves_members_mandatory_physical_size_and_owner_budgets(self):
        self.assertEqual(self.sized.placements, self.original.placements)
        self.assertEqual(self.sized.group_member_indices, self.original.group_member_indices)
        self.assertEqual(self.sized.output_slot_count, self.original.output_slot_count)
        source_size = self.case.source.fixed_output_size
        measurement = self.sized.native_photo_output_size_proof.measurement
        self.assertEqual(measurement.physical_source_geometry, self.case.source)
        self.assertEqual(measurement.physical_source_geometry.fixed_output_size, source_size)
        self.assertEqual(measurement.fixed_size, measurement.sizing_source_geometry.fixed_output_size)
        self.assertNotEqual(measurement.fixed_size.source_geometry_id, source_size.source_geometry_id)
        self.assertEqual(measurement.fixed_size.frame_width_px, 100.0)
        self.assertEqual(measurement.fixed_size.frame_height_px, 60.0)
        self.assertEqual(measurement.fixed_size.margin_ratio_per_side, 0.05)

        for original, resized in zip(
            self.original.output_footprints,
            self.sized.output_footprints,
            strict=True,
        ):
            self.assertEqual(resized.members, original.members)
            self.assertEqual(resized.mandatory_source_footprint, original.mandatory_source_footprint)
            self.assertEqual(resized.requested_source_footprint, original.requested_source_footprint)
            self.assertEqual(resized.required_source_footprint, original.required_source_footprint)
            self.assertEqual(resized.fixed_size, measurement.fixed_size)
            self.assertTrue(all(member.fixed_size==source_size for member in resized.members))
            self.assertIs(resized.native_photo_output_size_proof, self.sized.native_photo_output_size_proof)
            self.assertEqual(
                tuple(member.envelope.placement_id for member in resized.members),
                (self.parent.placement_id, self.second.placement_id),
            )
            for placement, member, budget in zip(
                self.sized.placements,
                resized.members,
                resized.member_budgets,
                strict=True,
            ):
                self.assertEqual(
                    budget.assessment,
                    common_member_budget_assessment(
                        placement,
                        member,
                        resized.requested_source_footprint,
                        geometry_id=resized.geometry_id,
                    ),
                )

    def test_global_common_and_native_proofs_round_trip_as_strict_typed_models(self):
        raw = typed_read_model(self.sized)
        decoded = _read_common_proof(raw, CommonHOutput)
        self.assertEqual(decoded, self.sized)
        self.assertIsInstance(decoded.native_photo_output_size_proof, NativeCommonOutputSizeProof)
        proof = _read_common_proof(
            raw["native_photo_output_size_proof"],
            NativeCommonOutputSizeProof,
        )
        self.assertEqual(proof, self.sized.native_photo_output_size_proof)
        self.assertEqual(typed_read_model(decoded), raw)

    def test_wrong_physical_source_is_rejected_without_borrowing_measurement(self):
        foreign_source = replace(
            self.parent.source_scan_geometry,
            geometry_id="source-scan-geometry:foreign",
        )
        wrong_original = _materialize(
            (
                replace(self.parent, source_scan_geometry=foreign_source),
                replace(self.second, source_scan_geometry=foreign_source),
            ),
            lane=self.case.prepared.lane,
            reserved_ids=(
                self.case.source.geometry_id,
                self.parent.placement_id,
                self.second.placement_id,
            ),
        )
        self.assertIsNone(wrong_original.failure)
        with self.assertRaises(ValueError):
            size_global_common_output(wrong_original, self.assessment)

    def test_wrong_sequence_is_rejected_without_reinterpreting_members(self):
        wrong_sequence = replace(self.parent.sequence_fit, residual_sum_px=1.0)
        wrong_original = _materialize(
            (
                replace(self.parent, sequence_fit=wrong_sequence),
                replace(self.second, sequence_fit=wrong_sequence),
            ),
            lane=self.case.prepared.lane,
            reserved_ids=(
                self.case.source.geometry_id,
                self.parent.placement_id,
                self.second.placement_id,
            ),
        )
        self.assertIsNone(wrong_original.failure)
        with self.assertRaises(ValueError):
            size_global_common_output(wrong_original, self.assessment)

    def test_missing_or_reordered_or_foreign_member_ids_are_rejected(self):
        with self.assertRaises(ValueError):
            NativeCommonOutputSizeProof(
                self.original.placement_id,
                (self.parent.placement_id,),
                self.assessment.proof,
            )

        foreign_assessment = replace(
            self.assessment,
            source_placement_id="placement:foreign-parent",
            proof=replace(
                self.assessment.proof,
                source_placement_id="placement:foreign-parent",
            ),
        )
        with self.assertRaises(ValueError):
            size_global_common_output(self.original, foreign_assessment)

        reordered = replace(
            self.sized.native_photo_output_size_proof,
            member_placement_ids=tuple(
                reversed(self.sized.native_photo_output_size_proof.member_placement_ids)
            ),
        )
        with self.assertRaises(ValueError):
            replace(self.sized, native_photo_output_size_proof=reordered)

        foreign = replace(
            self.sized.native_photo_output_size_proof,
            member_placement_ids=(self.parent.placement_id, "placement:foreign-member"),
        )
        with self.assertRaises(ValueError):
            replace(self.sized, native_photo_output_size_proof=foreign)

    def test_frame_mode_common_output_is_not_accepted_by_global_sizer(self):
        self.assertIsNotNone(self.frame_common.photo_frame_cross)
        with self.assertRaises(ValueError):
            size_global_common_output(self.frame_common, self.assessment)

    def test_existing_sizing_proof_and_failed_common_output_are_not_resized(self):
        with self.assertRaises(ValueError):
            size_global_common_output(self.sized, self.assessment)

        failed = materialize_common_h_output(
            (self.parent, self.second),
            ((0, 1), ()),
            lane=self.case.prepared.lane,
            layout="horizontal",
            reusable=((self.parent, ()),),
        )
        self.assertIsNotNone(failed.failure)
        self.assertEqual(failed.output_footprints, ())
        with self.assertRaises(ValueError):
            size_global_common_output(failed, self.assessment)

    def test_assessment_without_independent_proof_is_rejected(self):
        incomplete = NativeSourceOutputSizeAssessment(
            source_placement_id=self.parent.placement_id,
            donors=self.assessment.donors[:1],
            proof=None,
            failure=NativeSourceSizeFailure.INDEPENDENT_DONORS_UNAVAILABLE,
            detail="one donor is not enough for this three-slot source",
        )
        with self.assertRaises(ValueError):
            size_global_common_output(self.original, incomplete)


if __name__ == "__main__":
    unittest.main()
