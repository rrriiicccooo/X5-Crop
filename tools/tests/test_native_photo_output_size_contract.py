"""Synthetic contracts for the independent native-photo output-size proof.

These tests use the typed Frame/Cross ledgers only.  They do not read TIFFs,
goldens, references, or budgets to infer a height.  The common output-size
proof is allowed to size one fixed source window; it is not allowed to rewrite
the physical source geometry or discard a retained member interpretation.
"""

from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from tools.tests.test_native_photo_frame_height_contract import _source
from tools.tests.test_photo_frame_cross_collection_contract import (
    _build_collection,
    _build_inputs,
)
from x5crop.domain import FiniteInterval, ObservationId
from x5crop.detection.photo_geometry.line_observations import PhysicalLineRegion
from x5crop.detection.photo_geometry.output_model import OutputBoundaryUse
from x5crop.detection.photo_geometry.template_cross_model import (
    CrossEvidence,
    CrossFitStatus,
    CrossRoleBinding,
)
from x5crop.detection.photo_geometry.template_photo_frame_output_size import (
    NativePhotoFrameOutputSizeProof,
    native_photo_frame_output_size_bounds,
    native_photo_frame_output_size_work,
    native_photo_frame_output_size_assessment,
    native_photo_frame_output_size_proof,
)
from x5crop.detection.photo_geometry.source_geometry import SourceScanGeometry


def _base_case():
    inputs = _build_inputs()
    batch = _build_collection(inputs)
    if not batch.complete or len(batch.assessments) != 3:
        raise AssertionError("synthetic Frame batch did not complete")
    return _source(), batch


def _joint_shifted_fit(fit, offset: float):
    """Move only the retained bottom raw/joint states, not the Cross fit H."""

    top, bottom = fit.direct_bindings
    region = bottom.physical_line_region
    if region is None:
        raise AssertionError("synthetic donor lost its original joint region")
    shifted = FiniteInterval
    shifted_bottom = replace(
        bottom,
        trace_position_intervals_px=tuple(
            shifted(item.minimum + offset, item.maximum + offset)
            for item in bottom.trace_position_intervals_px
        ),
        physical_line_region=PhysicalLineRegion(
            region.reference_trace_px,
            tuple((position + offset, slope) for position, slope in region.vertices),
        ),
    )
    return replace(fit, direct_bindings=(top, shifted_bottom))


def _loose_cross(base, fit, *, status=CrossFitStatus.RESOLVED):
    """Keep the owner-produced support groups while changing one test view."""

    return SimpleNamespace(
        status=status,
        best=fit,
        fit_groups=base.competition.fit_groups,
        conditional_fit_groups=base.competition.conditional_fit_groups,
        enclosing_support_fits=(),
        support_pair_bindings=(),
    )


def _view_batch(
    batch,
    fits,
    *,
    member_fits=None,
    statuses=None,
    registrations=None,
):
    """Make a complete synthetic read view over the real owner batch.

    The owner-created registrations, scopes, observations, and raw parent
    identities remain intact unless a test explicitly supplies one changed
    registration.  Only the selected typed fit view is varied here.
    """

    fits = tuple(fits)
    members = tuple(
        (fit,) if member_fits is None else tuple(local)
        for fit, local in zip(fits, member_fits or (), strict=False)
    )
    if member_fits is None:
        members = tuple((fit,) for fit in fits)
    if len(members) != len(batch.assessments):
        raise AssertionError("synthetic Frame view changed its parent count")
    statuses = tuple(statuses or (CrossFitStatus.RESOLVED,) * len(fits))
    regs = tuple(registrations or (None,) * len(fits))
    assessments = []
    for base, fit, local, status, registration in zip(
        batch.assessments, fits, members, statuses, regs, strict=True
    ):
        assessments.append(
            SimpleNamespace(
                competition=_loose_cross(base, fit, status=status),
                member_fits=local,
                registration=base.registration if registration is None else registration,
            )
        )
    return SimpleNamespace(
        complete=True,
        assessments=tuple(assessments),
        frame_scopes=batch.frame_scopes,
        frozen_member_fits=tuple(members),
    )


def _binding_variant(fit, *, top=None, bottom=None):
    current_top, current_bottom = fit.direct_bindings
    return replace(
        fit,
        direct_bindings=(top or current_top, bottom or current_bottom),
    )


def _loose_fit(fit, **changes):
    """Expose one deliberately incomplete typed binding without re-solving it."""

    return SimpleNamespace(**{**vars(fit), **changes})


def _duplicate_raw_registration(batch, index: int):
    """Reuse the first Frame's role raw IDs in another typed observation view."""

    original = batch.registrations[0]
    source_raw = {
        observation.role: observation.transition_ids
        for observation in original.registered.observations
    }
    target = batch.registrations[index]
    observations = tuple(
        SimpleNamespace(
            observation_id=observation.observation_id,
            transition_ids=source_raw[observation.role],
        )
        for observation in target.registered.observations
    )
    registered = SimpleNamespace(observations=observations)
    raw = tuple(
        sorted(
            set(target.original_transition_ids)
            | set(original.original_transition_ids),
            key=str,
        )
    )
    return SimpleNamespace(
        scope=target.scope,
        registered=registered,
        original_transition_ids=raw,
    )


def _raw_parent_registration(registration, raw_ids):
    return SimpleNamespace(
        scope=registration.scope,
        registered=registration.registered,
        original_transition_ids=tuple(raw_ids),
    )


class NativePhotoOutputSizeFactoryContractTest(unittest.TestCase):
    def test_complete_donors_measure_raw_and_joint_states_at_one_reference(self):
        source, batch = _base_case()
        base_fits = tuple(assessment.member_fits[0] for assessment in batch.assessments)
        view = _view_batch(
            batch,
            tuple(_joint_shifted_fit(fit, offset) for fit, offset in zip(
                base_fits, (0.0, 8.0, 10.0), strict=True
            )),
        )

        proof = native_photo_frame_output_size_proof(source, view)

        self.assertIsInstance(proof, NativePhotoFrameOutputSizeProof)
        self.assertEqual(tuple(donor.frame_ordinal for donor in proof.donors), (1, 2, 3))
        self.assertEqual(proof.frame_scope_ids, tuple(scope.scope_id for scope in batch.frame_scopes))
        self.assertEqual(proof.frame_member_counts, (1, 1, 1))
        self.assertEqual(
            tuple(donor.height_px for donor in proof.donors),
            (
                FiniteInterval(58.0, 62.0),
                FiniteInterval(58.0, 70.0),
                FiniteInterval(58.0, 72.0),
            ),
        )
        self.assertEqual(proof.height_hull_px, FiniteInterval(58.0, 72.0))
        raw = tuple(identity for donor in proof.donors for identity in donor.raw_transition_ids)
        self.assertEqual(len(raw), len(set(raw)))
        self.assertGreater(proof.donors[1].height_px.maximum, proof.donors[0].height_px.maximum)
        self.assertGreater(proof.donors[2].height_px.maximum, proof.donors[1].height_px.maximum)

    def test_sizing_source_is_downstream_and_preserves_physical_source_fields(self):
        source, batch = _base_case()
        base_fits = tuple(assessment.member_fits[0] for assessment in batch.assessments)
        proof = native_photo_frame_output_size_proof(
            source,
            _view_batch(
                batch,
                tuple(_joint_shifted_fit(fit, offset) for fit, offset in zip(
                    base_fits, (0.0, 8.0, 10.0), strict=True
                )),
            ),
        )

        self.assertIs(proof.physical_source_geometry, source)
        self.assertEqual(proof.physical_source_geometry, source)
        self.assertEqual(source.height_state.observation_ids, ())
        self.assertEqual(proof.sizing_source_geometry.frame_spec, source.frame_spec)
        self.assertEqual(proof.sizing_source_geometry.width_state, source.width_state)
        self.assertNotEqual(proof.sizing_source_geometry.height_state, source.height_state)
        self.assertEqual(
            proof.sizing_source_geometry.height_state.observation_ids,
            tuple(sorted({
                binding.observation_id
                for donor in proof.donors
                for binding in (donor.top, donor.bottom)
            }, key=str)),
        )
        self.assertEqual(proof.fixed_size, proof.sizing_source_geometry.fixed_output_size)
        self.assertNotEqual(
            proof.fixed_size.frame_height_px,
            source.fixed_output_size.frame_height_px,
        )

    def test_ineligible_interpretations_are_not_donors_but_parent_scope_is_retained(self):
        source, batch = _base_case()
        first, second, third = (assessment.member_fits[0] for assessment in batch.assessments)
        top, bottom = first.direct_bindings
        cases = (
            ("ambiguous AP", first, CrossFitStatus.UNRESOLVED),
            (
                "enclosing support",
                SimpleNamespace(**{**vars(first), "boundary_use": OutputBoundaryUse.ENCLOSING_SUPPORT_PAIR}),
                CrossFitStatus.RESOLVED,
            ),
            (
                "conditional family",
                _binding_variant(
                    first,
                    top=replace(top, conditional_family_ids=("family:conditional",)),
                ),
                CrossFitStatus.RESOLVED,
            ),
            (
                "incomplete physical domain",
                _loose_fit(
                    first,
                    direct_bindings=(replace(top, measurement_scope_id=None), bottom),
                ),
                CrossFitStatus.RESOLVED,
            ),
            (
                "missing physical joint region",
                _binding_variant(first, bottom=replace(bottom, physical_line_region=None)),
                CrossFitStatus.RESOLVED,
            ),
            (
                "noncontinuous source span",
                _binding_variant(first, bottom=replace(bottom, source_spanning_continuous=False)),
                CrossFitStatus.RESOLVED,
            ),
            (
                "less than three independent regions",
                _binding_variant(first, top=replace(top, independent_support_region_count=2)),
                CrossFitStatus.RESOLVED,
            ),
            (
                "non-direct AP evidence",
                _binding_variant(first, bottom=replace(bottom, evidence=CrossEvidence.TEMPLATE_LOCAL_REFINEMENT)),
                CrossFitStatus.RESOLVED,
            ),
        )
        for label, invalid, status in cases:
            with self.subTest(case=label):
                proof = native_photo_frame_output_size_proof(
                    source,
                    _view_batch(batch, (invalid, second, third), statuses=(status,) + (CrossFitStatus.RESOLVED,) * 2),
                )
                self.assertIsNotNone(proof)
                self.assertEqual(tuple(donor.frame_ordinal for donor in proof.donors), (2, 3))
                self.assertEqual(proof.frame_scope_ids, tuple(scope.scope_id for scope in batch.frame_scopes))
                self.assertEqual(proof.frame_member_counts, (1, 1, 1))

    def test_only_one_eligible_donor_with_multiple_frames_withholds_the_proof(self):
        source, batch = _base_case()
        fits = tuple(assessment.member_fits[0] for assessment in batch.assessments)
        proof, donor_count = native_photo_frame_output_size_assessment(
            source,
            _view_batch(
                batch,
                fits,
                statuses=(CrossFitStatus.UNRESOLVED, CrossFitStatus.UNRESOLVED, CrossFitStatus.RESOLVED),
            ),
        )
        self.assertIsNone(proof)
        self.assertEqual(donor_count, 1)

    def test_zero_eligible_donors_report_zero_completed_measurements(self):
        source, batch = _base_case()
        fits = tuple(assessment.member_fits[0] for assessment in batch.assessments)
        proof, donor_count = native_photo_frame_output_size_assessment(
            source,
            _view_batch(
                batch,
                fits,
                statuses=(CrossFitStatus.UNRESOLVED,) * 3,
            ),
        )
        self.assertIsNone(proof)
        self.assertEqual(donor_count, 0)

    def test_observed_source_height_does_not_create_a_second_sizing_proof(self):
        source, batch = _base_case()
        observed = SourceScanGeometry.from_axis_states(
            source.frame_spec,
            source.width_state,
            source.height_state.intersect_observed_extent(
                FiniteInterval(59.0, 61.0),
                observation_ids=(ObservationId("preexisting:height"),),
            ),
            scale_authority=source.scale_authority,
        )
        self.assertIsNone(native_photo_frame_output_size_proof(observed, batch))

    def test_incompatible_member_remains_in_parent_ledger_and_does_not_shrink_physical_source(self):
        source, batch = _base_case()
        first, second, third = (assessment.member_fits[0] for assessment in batch.assessments)
        alternative = _joint_shifted_fit(first, 20.0)
        view = _view_batch(
            batch,
            (first, second, third),
            member_fits=((first, alternative), (second,), (third,)),
        )

        proof = native_photo_frame_output_size_proof(source, view)

        self.assertIsNotNone(proof)
        self.assertEqual(proof.frame_member_counts, (2, 1, 1))
        self.assertEqual(tuple(donor.frame_ordinal for donor in proof.donors), (2, 3))
        self.assertEqual(proof.physical_source_geometry, source)
        self.assertEqual(view.frozen_member_fits[0], (first, alternative))

    def test_duplicate_raw_parent_is_not_an_independent_donor(self):
        source, batch = _base_case()
        fits = tuple(assessment.member_fits[0] for assessment in batch.assessments)
        registrations = [None, _duplicate_raw_registration(batch, 1), None]
        with self.assertRaises(ValueError):
            native_photo_frame_output_size_proof(
                source,
                _view_batch(batch, fits, registrations=registrations),
            )

    def test_missing_raw_parent_is_rejected_before_donor_materialization(self):
        source, batch = _base_case()
        fits = tuple(assessment.member_fits[0] for assessment in batch.assessments)
        registration = batch.registrations[0]
        missing = registration.original_transition_ids[:-1]
        registrations = [_raw_parent_registration(registration, missing), None, None]
        with self.assertRaises(ValueError):
            native_photo_frame_output_size_proof(
                source,
                _view_batch(batch, fits, registrations=registrations),
            )


class NativePhotoOutputSizeProofIntegrityTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        source, batch = _base_case()
        fits = tuple(assessment.member_fits[0] for assessment in batch.assessments)
        cls.source = source
        cls.proof = native_photo_frame_output_size_proof(
            source,
            _view_batch(
                batch,
                tuple(_joint_shifted_fit(fit, offset) for fit, offset in zip(
                    fits, (0.0, 8.0, 10.0), strict=True
                )),
            ),
        )
        if cls.proof is None:
            raise AssertionError("synthetic donor proof did not materialize")

    def test_proof_rejects_height_scope_ordinal_raw_and_donor_set_tampering(self):
        proof = self.proof
        cases = (
            (
                "height hull",
                lambda: replace(
                    proof,
                    height_hull_px=FiniteInterval(58.0, 71.0),
                ),
            ),
            (
                "sizing dimensions",
                lambda: replace(
                    proof,
                    sizing_source_geometry=replace(
                        proof.sizing_source_geometry,
                        height_state=self.source.height_state,
                    ),
                ),
            ),
            (
                "scope",
                lambda: replace(
                    proof,
                    frame_scope_ids=("tampered:scope",) + proof.frame_scope_ids[1:],
                ),
            ),
            (
                "ordinal",
                lambda: replace(
                    proof,
                    donors=(
                        replace(proof.donors[0], frame_ordinal=4),
                        *proof.donors[1:],
                    ),
                ),
            ),
            (
                "raw provenance",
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
                "deleted donor",
                lambda: replace(proof, donors=proof.donors[:-1]),
            ),
        )
        for label, tamper in cases:
            with self.subTest(field=label):
                with self.assertRaises(ValueError):
                    tamper()


class NativePhotoOutputSizeBoundsContractTest(unittest.TestCase):
    def test_bounds_include_parent_raw_and_joint_work_and_non_donor_members(self):
        source, batch = _base_case()
        del source
        fits = tuple(assessment.member_fits[0] for assessment in batch.assessments)
        baseline = native_photo_frame_output_size_bounds(batch)

        non_donor = _joint_shifted_fit(fits[0], 12.0)
        member_variant = _view_batch(
            batch,
            fits,
            member_fits=((fits[0], non_donor), (fits[1],), (fits[2],)),
        )
        member_bounds = native_photo_frame_output_size_bounds(member_variant)
        self.assertEqual(native_photo_frame_output_size_work(batch), (baseline, baseline[0]))
        reservation, charged = native_photo_frame_output_size_work(member_variant)
        self.assertEqual(reservation, member_bounds)
        self.assertLess(charged, baseline[0])
        unresolved = _view_batch(batch, fits, statuses=(
            CrossFitStatus.UNRESOLVED, CrossFitStatus.RESOLVED, CrossFitStatus.RESOLVED))
        self.assertEqual(native_photo_frame_output_size_work(unresolved), (baseline, charged - 128))

        registration = batch.registrations[0]
        extra_raw = ObservationId("parent:extra-raw")
        raw_variant = _view_batch(
            batch,
            fits,
            registrations=[
                _raw_parent_registration(
                    registration,
                    (*registration.original_transition_ids, extra_raw),
                ),
                None,
                None,
            ],
        )
        raw_bounds = native_photo_frame_output_size_bounds(raw_variant)

        top, bottom = fits[0].direct_bindings
        region = bottom.physical_line_region
        if region is None:
            raise AssertionError("synthetic donor lost its joint region")
        richer_bottom = replace(
            bottom,
            physical_line_region=PhysicalLineRegion(
                region.reference_trace_px,
                (*region.vertices, (region.vertices[0][0] + 0.25, 0.01)),
            ),
        )
        joint_variant = _view_batch(
            batch,
            (_binding_variant(fits[0], bottom=richer_bottom), fits[1], fits[2]),
        )
        joint_bounds = native_photo_frame_output_size_bounds(joint_variant)

        self.assertGreater(baseline[0], 0)
        self.assertGreater(baseline[1], 0)
        self.assertGreater(member_bounds[0], baseline[0])
        self.assertGreater(member_bounds[1], baseline[1])
        self.assertGreater(raw_bounds[0], baseline[0])
        self.assertGreater(raw_bounds[1], baseline[1])
        self.assertGreater(joint_bounds[0], baseline[0])
        self.assertGreater(joint_bounds[1], baseline[1])

    def test_bounds_do_not_read_lazy_effective_joint_regions(self):
        _source_geometry, batch = _base_case()
        expected = native_photo_frame_output_size_bounds(batch)

        def forbidden(_binding):
            raise AssertionError("bounds must not materialize effective joint geometry")

        with patch.object(
            CrossRoleBinding,
            "effective_physical_line_region",
            new=property(forbidden),
        ):
            self.assertEqual(native_photo_frame_output_size_bounds(batch), expected)


if __name__ == "__main__":
    unittest.main()
