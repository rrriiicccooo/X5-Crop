"""Contracts for source-scoped native-size Review evidence.

The fixture is entirely typed and synthetic.  It exercises the source Review
factory and the existing common-output owner without reading TIFFs, goldens,
references, or serialized reports.
"""

from __future__ import annotations

from dataclasses import replace
import unittest

from tools.tests.output_fixture_support import _lane
from tools.tests.template_test_support import placement_sequence
from tools.tests.test_native_photo_frame_height_contract import _source
from tools.tests.test_photo_frame_cross_collection_contract import (
    _build_collection,
    _build_inputs,
)
from tools.tests.test_native_photo_output_size_contract import _joint_shifted_fit
from x5crop.domain import FiniteInterval, ObservationId
from x5crop.detection.photo_geometry.model import BoundaryAxis
from x5crop.detection.photo_geometry.template_common_output import (
    common_h_output_footprint,
)
from x5crop.detection.photo_geometry.template_cross import fit_template_cross
from x5crop.detection.photo_geometry.template_photo_frame_collection import (
    PhotoFrameCrossFailureKind,
)
from x5crop.detection.photo_geometry.template_photo_frame_cross import (
    PhotoFrameCrossAssessment,
)
from x5crop.detection.photo_geometry.template_photo_frame_output_size import (
    NativeSourceOutputSizeAssessment,
    NativeSourceOutputSizeProof,
    NativeSourceSizeFailure,
    native_photo_frame_output_size_assessment,
    native_photo_frame_output_size_proof,
    native_source_output_size_assessment,
)
from x5crop.detection.photo_geometry.template_model import (
    PhaseLatticeAuthority,
    TemplateSpec,
)
from x5crop.detection.photo_geometry.template_output import (
    output_footprint_from_template_placement,
)
from x5crop.detection.photo_geometry.template_feasible_geometry import (
    project_format_placement,
)
from x5crop.detection.photo_geometry.template_placement import (
    compose_format_placement,
)


def _review_sequence(inputs):
    """Make a real SequenceFit with the fixture's original role identities.

    The older Frame collection fixture intentionally uses a lightweight phase
    view.  The source Review contract requires the typed SequenceFit, so this
    helper supplies the same role identities and direction with a small valid
    template whose W is the fixture's measured 60 px.
    """

    template = TemplateSpec(
        template_id="test-template",
        frame_width_px=60.0,
        pitch_px=120.0,
        count=3,
        phase_lattice_authority=PhaseLatticeAuthority(
            period_px=120.0,
            cycle_origin_px=0.0,
            minimum_slot_offset=-1,
            maximum_slot_offset=20,
        ),
        nominal_gap_px=60.0,
    )
    return replace(
        placement_sequence(template),
        role_bindings=inputs.phase.best.role_bindings,
    )


def _global_cross_fit(batch):
    """Remove Frame scope labels from one real fit for a source placement."""

    fit = batch.assessments[0].member_fits[0]
    return replace(
        fit,
        direct_bindings=tuple(
            replace(binding, measurement_scope_id=None)
            for binding in fit.direct_bindings
        ),
    )


def _case():
    inputs = _build_inputs()
    batch = _build_collection(inputs)
    source = _source()
    sequence = _review_sequence(inputs)
    fit = _global_cross_fit(batch)
    placement = compose_format_placement(
        lane_id="lane:source-native-size",
        frame_spec=source.frame_spec,
        source_scan_geometry=source,
        sequence_fit=sequence,
        global_lattice_authority=None,
        cross_fit=fit,
        width_axis=BoundaryAxis.X,
        height_axis=BoundaryAxis.Y,
        width_authority_px=FiniteInterval(0.0, 300.0),
        height_authority_px=FiniteInterval(0.0, 280.0),
        placement_id="placement:source-native-size",
    )
    return inputs, source, batch, placement


def _replace_assessment_fit(batch, index: int, fit):
    """Replace one member in a real PhotoFrameCrossAssessment."""

    assessment = batch.assessments[index]
    old = assessment.member_fits[0]
    competition = assessment.competition

    def replace_group(group):
        return replace(group, fit=fit) if group.fit == old else group

    competition = replace(
        competition,
        best=fit if competition.best == old else competition.best,
        runner_up=fit if competition.runner_up == old else competition.runner_up,
        conditional_proposal=(
            fit
            if competition.conditional_proposal == old
            else competition.conditional_proposal
        ),
        fit_groups=tuple(replace_group(group) for group in competition.fit_groups),
        conditional_fit_groups=tuple(
            replace_group(group) for group in competition.conditional_fit_groups
        ),
        support_pair_bindings=tuple(
            fit.direct_bindings
            if pair == old.direct_bindings
            else pair
            for pair in competition.support_pair_bindings
        ),
        enclosing_support_fits=tuple(
            replace(item, direct_bindings=fit.direct_bindings)
            if item == old
            else item
            for item in competition.enclosing_support_fits
        ),
    )
    updated = replace(assessment, competition=competition, member_fits=(fit,))
    return replace(
        batch,
        assessments=(
            *batch.assessments[:index],
            updated,
            *batch.assessments[index + 1 :],
        ),
    )


def _shifted_batch(batch, offsets=(0.0, 8.0, 10.0)):
    result = batch
    for index, offset in enumerate(offsets):
        if offset:
            fit = _joint_shifted_fit(
                result.assessments[index].member_fits[0], offset
            )
            result = _replace_assessment_fit(result, index, fit)
    return result


def _unresolved_batch(batch, ordinals):
    """Keep every typed slot while making selected Crosses unresolved."""

    assessments = list(batch.assessments)
    for ordinal in ordinals:
        index = ordinal - 1
        base = assessments[index]
        cross_input = replace(
            base.cross_input,
            top_bindings=(),
            bottom_bindings=(),
            fitted_observation_count=0,
        )
        competition = fit_template_cross(cross_input)
        # Keep the original collection's chronological pair/fit accounting;
        # this is an unresolved typed assessment, not a new search budget.
        competition = replace(
            competition,
            receipt=base.competition.receipt,
        )
        assessments[index] = PhotoFrameCrossAssessment(
            base.registration,
            cross_input,
            competition,
            None,
            ((), ()),
            None,
            (),
        )
    return replace(
        batch,
        assessments=tuple(assessments),
        failure_kind=PhotoFrameCrossFailureKind.MEMBER_AUTHORITY_UNAVAILABLE,
    )


def _incomplete_batch():
    return _build_collection(
        _build_inputs(maximum_compatible_pairs=2, maximum_evaluated_fits=2)
    )


def _proof(source, batch, placement):
    assessment = native_source_output_size_assessment(
        source,
        batch,
        placement,
        source_output_count=3,
    )
    if not assessment.proof:
        raise AssertionError(
            f"source Review fixture did not produce a proof: {assessment!r}"
        )
    return assessment


def _output(placement, lane_ordinal=1):
    lane = _lane(
        lane_id=placement.lane_id,
        long_axis_px=360,
        short_axis_px=100,
    )
    return output_footprint_from_template_placement(
        placement,
        project_format_placement(placement),
        lane=lane,
        lane_ordinal=lane_ordinal,
        layout="horizontal",
    )


class SourceNativeOutputSizeFactoryContractTest(unittest.TestCase):
    def test_two_donors_size_a_source_with_another_unresolved_frame_retained(self):
        _, source, batch, placement = _case()
        unresolved = _unresolved_batch(batch, (3,))

        assessment = native_source_output_size_assessment(
            source, unresolved, placement, source_output_count=3
        )

        self.assertIsInstance(assessment, NativeSourceOutputSizeAssessment)
        self.assertFalse(unresolved.complete)
        self.assertEqual(len(unresolved.frame_scopes), 3)
        self.assertEqual(len(unresolved.registrations), 3)
        self.assertEqual(len(unresolved.assessments), 3)
        self.assertEqual(
            tuple(donor.frame_ordinal for donor in assessment.donors), (1, 2)
        )
        self.assertIsInstance(assessment.proof, NativeSourceOutputSizeProof)
        self.assertIsNone(assessment.failure)
        self.assertEqual(assessment.proof.frame_scopes, unresolved.frame_scopes)

    def test_legacy_complete_frame_path_still_rejects_incomplete_collection(self):
        _, source, batch, _ = _case()
        unresolved = _unresolved_batch(batch, (3,))

        with self.assertRaises(ValueError):
            native_photo_frame_output_size_proof(source, unresolved)
        with self.assertRaises(ValueError):
            native_photo_frame_output_size_assessment(source, unresolved)

    def test_one_donor_keeps_measurement_but_withholds_multi_frame_size(self):
        _, source, batch, placement = _case()
        unresolved = _unresolved_batch(batch, (2, 3))

        assessment = native_source_output_size_assessment(
            source, unresolved, placement, source_output_count=3
        )

        self.assertEqual(tuple(d.frame_ordinal for d in assessment.donors), (1,))
        self.assertIsNone(assessment.proof)
        self.assertEqual(
            assessment.failure, NativeSourceSizeFailure.INDEPENDENT_DONORS_UNAVAILABLE
        )

    def test_missing_assessment_count_keeps_any_measured_prefix(self):
        _, source, _, placement = _case()
        incomplete = _incomplete_batch()

        assessment = native_source_output_size_assessment(
            source, incomplete, placement, source_output_count=3
        )

        self.assertFalse(incomplete.complete)
        self.assertEqual(len(incomplete.assessments), 1)
        self.assertEqual(tuple(d.frame_ordinal for d in assessment.donors), (1,))
        self.assertIsNone(assessment.proof)
        self.assertEqual(
            assessment.failure, NativeSourceSizeFailure.SOURCE_SCOPE_UNAVAILABLE
        )

    def test_source_scope_parent_and_full_count_mismatches_retain_donors(self):
        inputs, source, batch, placement = _case()
        foreign_source = replace(source, geometry_id="source-foreign")
        wrong_parent = replace(placement, source_scan_geometry=foreign_source)
        foreign_roles = tuple(
            replace(
                binding,
                observation_id=ObservationId(f"foreign:{index}"),
                evidence_group_id=ObservationId(f"foreign-group:{index}"),
            )
            for index, binding in enumerate(placement.sequence_fit.role_bindings)
        )
        wrong_scope_sequence = replace(
            placement.sequence_fit,
            role_bindings=foreign_roles,
        )
        wrong_scope = compose_format_placement(
            lane_id=placement.lane_id,
            frame_spec=source.frame_spec,
            source_scan_geometry=source,
            sequence_fit=wrong_scope_sequence,
            global_lattice_authority=None,
            cross_fit=placement.cross_fit,
            width_axis=placement.width_axis,
            height_axis=placement.height_axis,
            width_authority_px=placement.width_authority_px,
            height_authority_px=placement.height_authority_px,
            placement_id="placement:wrong-scope",
        )
        cases = (
            ("source", foreign_source, placement, 3),
            ("parent", source, wrong_parent, 3),
            ("scope", source, wrong_scope, 3),
            ("source slot count", source, placement, 2),
        )
        for label, candidate_source, candidate_placement, count in cases:
            with self.subTest(case=label):
                assessment = native_source_output_size_assessment(
                    candidate_source,
                    batch,
                    candidate_placement,
                    source_output_count=count,
                )
                self.assertIsNone(assessment.proof)
                self.assertEqual(
                    assessment.failure, NativeSourceSizeFailure.SOURCE_SCOPE_UNAVAILABLE
                )
                self.assertEqual(len(assessment.donors), 3)

    def test_all_eligible_donors_enter_the_height_or_hull(self):
        _, source, batch, placement = _case()
        shifted = _shifted_batch(batch)

        assessment = _proof(source, shifted, placement)

        self.assertEqual(
            tuple(donor.frame_ordinal for donor in assessment.proof.donors),
            (1, 2, 3),
        )
        self.assertEqual(assessment.proof.height_hull_px, FiniteInterval(58.0, 72.0))
        self.assertEqual(
            assessment.proof.height_hull_px,
            FiniteInterval(
                min(d.height_px.minimum for d in assessment.donors),
                max(d.height_px.maximum for d in assessment.donors),
            ),
        )

    def test_physical_source_w_h_margin_and_only_sizing_height_change_are_preserved(self):
        _, source, batch, placement = _case()
        assessment = _proof(source, _shifted_batch(batch), placement)
        proof = assessment.proof

        self.assertIs(proof.physical_source_geometry, source)
        self.assertEqual(proof.physical_source_geometry.width_state, source.width_state)
        self.assertEqual(proof.physical_source_geometry.height_state, source.height_state)
        self.assertEqual(source.height_state.observation_ids, ())
        self.assertEqual(source.fixed_output_size.frame_width_px, 360.0)
        self.assertEqual(source.fixed_output_size.frame_height_px, 60.0)
        self.assertEqual(source.fixed_output_size.margin_ratio_per_side, 0.05)
        self.assertEqual(proof.sizing_source_geometry.frame_spec, source.frame_spec)
        self.assertEqual(proof.sizing_source_geometry.width_state, source.width_state)
        self.assertNotEqual(proof.sizing_source_geometry.height_state, source.height_state)
        self.assertNotEqual(proof.fixed_size.frame_height_px, source.fixed_output_size.frame_height_px)

    def test_cross_donor_raw_reuse_and_representative_or_hull_tampering_are_rejected(self):
        _, source, batch, placement = _case()
        assessment = _proof(source, _shifted_batch(batch), placement)
        proof = assessment.proof

        cases = (
            (
                "raw reuse",
                lambda: replace(
                    proof,
                    donors=(
                        proof.donors[0],
                        replace(
                            proof.donors[1],
                            raw_transition_ids=proof.donors[0].raw_transition_ids,
                        ),
                        proof.donors[2],
                    ),
                ),
            ),
            (
                "representative",
                lambda: replace(
                    proof,
                    sizing_source_geometry=source,
                ),
            ),
            (
                "hull",
                lambda: replace(
                    proof,
                    height_hull_px=FiniteInterval(58.0, 70.0),
                ),
            ),
            (
                "dropped donor",
                lambda: replace(proof, donors=proof.donors[:-1]),
            ),
        )
        for label, tamper in cases:
            with self.subTest(case=label), self.assertRaises(ValueError):
                tamper()
        self.assertEqual(len(assessment.donors), 3)
        self.assertEqual(assessment.proof, proof)


class SourceNativeOutputCommonFootprintContractTest(unittest.TestCase):
    def test_common_footprint_keeps_mandatory_member_protection(self):
        _, source, batch, placement = _case()
        assessment = _proof(source, _shifted_batch(batch), placement)
        output = _output(placement)

        common = common_h_output_footprint(
            (placement,),
            (output,),
            native_photo_output_size_proof=assessment.proof,
        )

        self.assertEqual(common.fixed_size, assessment.proof.fixed_size)
        self.assertEqual(common.mandatory_source_footprint, output.mandatory_source_footprint)
        self.assertEqual(common.members, (output,))
        self.assertEqual(assessment.proof.physical_source_geometry, source)

    def test_common_footprint_rejects_other_parent_missing_slot_and_wrong_member(self):
        _, source, batch, placement = _case()
        proof = _proof(source, _shifted_batch(batch), placement).proof
        output = _output(placement)
        foreign = replace(placement, placement_id="placement:foreign")
        foreign_output = _output(foreign)
        wrong_member = replace(
            output,
            envelope=replace(
                output.envelope,
                placement_id="placement:wrong-member",
            ),
        )

        cases = (
            ("other parent", (placement,), (foreign_output,)),
            ("missing slot", (placement,), ()),
            ("wrong member", (placement,), (wrong_member,)),
        )
        for label, placements, outputs in cases:
            with self.subTest(case=label), self.assertRaises(ValueError):
                common_h_output_footprint(
                    placements,
                    outputs,
                    native_photo_output_size_proof=proof,
                )


if __name__ == "__main__":
    unittest.main()
