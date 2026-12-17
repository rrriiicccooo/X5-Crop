"""Contracts for exact, bounded reuse of a frozen Frame Cross numeric problem.

The fixture is a complete typed synthetic Frame collection.  These tests do
not read TIFFs, references, goldens, or detector output, and they do not grant
phase or output authority to the numeric reuse helper.
"""

from __future__ import annotations

from dataclasses import replace
import math
import unittest
from unittest.mock import patch

from tools.tests.cross_fixture_support import _supported_aspect_ratio
from tools.tests.test_photo_frame_output_replay_contract import (
    _fixture as _frame_fixture,
    _produce as _produce_frame,
)
from x5crop.domain import EvidenceState, FiniteInterval, ObservationId
from x5crop.detection.photo_geometry.template_aspect_ratio_model import (
    ApertureAspectRatioFailureKind,
)
from x5crop.detection.photo_geometry.template_cross_model import (
    CrossFailureKind, CrossFitStatus,
)
from x5crop.detection.photo_geometry.template_cross import (
    resolved_cross_aperture_authority,
)
from x5crop.detection.photo_geometry.template_cross_numeric_reuse import (
    reuse_frame_cross_numbers,
)
from x5crop.detection.photo_geometry.template_member_numeric_work import (
    MemberNumericWork,
    MemberNumericWorkBoundExceeded,
    MemberNumericMemoryBoundExceeded,
    member_numeric_work_scope,
    exact_frozen_value_equal,
)
from x5crop.detection.photo_geometry.template_model import (
    SourceFrameWidthAuthorityBasis,
)


REUSE_WORK_LIMIT = 6_000_000


def _with_top_binding(cross_input, **updates):
    binding = cross_input.top_bindings[0]
    return replace(
        cross_input,
        top_bindings=(replace(binding, **updates), *cross_input.top_bindings[1:]),
    )


def _with_scope_identity(cross_input, scope_id: str):
    scope = cross_input.photo_frame_measurement_scope
    if scope is None:
        raise AssertionError("the Frame fixture must carry a typed measurement scope")

    def rename(binding):
        if binding.measurement_scope_id is None:
            return binding
        return replace(binding, measurement_scope_id=scope_id)

    return replace(
        cross_input,
        photo_frame_measurement_scope=replace(scope, scope_id=scope_id),
        top_bindings=tuple(rename(binding) for binding in cross_input.top_bindings),
        bottom_bindings=tuple(rename(binding) for binding in cross_input.bottom_bindings),
    )


class CrossNumericReuseContractTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        case = _frame_fixture()
        batch, _attempt = _produce_frame(case)
        if not batch.complete or len(batch.assessments) != 3:
            raise AssertionError(
                "numeric-reuse fixture did not produce the complete three-Frame collection"
            )
        cls.parent = batch.assessments[0]
        if (
            cls.parent.competition.status != CrossFitStatus.RESOLVED
            or cls.parent.competition.best is None
            or cls.parent.member_fits is None
        ):
            raise AssertionError("numeric-reuse fixture lost its resolved complete member set")

    def test_only_derived_authority_id_changes_and_current_authority_is_rebuilt(self):
        parent = self.parent
        previous = parent.cross_input.aperture_aspect_ratio_authority
        current_authority = replace(
            previous,
            authority_id=f"{previous.authority_id}:current-frame-input",
        )
        current_input = replace(
            parent.cross_input,
            aperture_aspect_ratio_authority=current_authority,
        )
        work = MemberNumericWork(REUSE_WORK_LIMIT)

        result = reuse_frame_cross_numbers(parent, current_input, work)

        self.assertIsNotNone(result)
        self.assertIs(result.registration, parent.registration)
        self.assertIs(result.cross_input, current_input)
        self.assertEqual(
            result.cross_input.aperture_aspect_ratio_authority.authority_id,
            current_authority.authority_id,
        )
        self.assertEqual(
            result.competition.aperture_aspect_ratio_authority.authority_id,
            current_authority.authority_id,
        )
        self.assertEqual(
            result.competition.aperture_aspect_ratio_authority,
            resolved_cross_aperture_authority(
                current_authority,
                parent.competition.best,
            ),
        )
        self.assertEqual(result.competition.best, parent.competition.best)
        self.assertEqual(result.competition.fit_groups, parent.competition.fit_groups)
        self.assertEqual(
            result.competition.conditional_fit_groups,
            parent.competition.conditional_fit_groups,
        )
        self.assertEqual(
            result.competition.enclosing_support_fits,
            parent.competition.enclosing_support_fits,
        )
        self.assertEqual(result.member_fits, parent.member_fits)
        self.assertEqual(result.group_member_indices, parent.group_member_indices)
        self.assertEqual(
            result.enclosing_member_indices,
            parent.enclosing_member_indices,
        )
        self.assertEqual(result.membership_coverage, parent.membership_coverage)
        self.assertGreater(work.charged_work_units, 0)

    def test_complete_alternatives_reuse_all_members_without_consuming_the_presentation_fit(self):
        batch, _ = _produce_frame(_frame_fixture(alternate_top=4.0, bridge=(60, 70)))
        parent = batch.assessments[0]
        self.assertTrue(parent.competition.conditional_fit_groups)
        self.assertGreater(len(parent.member_fits), 1)
        original = parent.cross_input.aperture_aspect_ratio_authority
        competition = replace(parent.competition, status=CrossFitStatus.UNRESOLVED, winner_basis=None,
            reason="several complete input fits", failure_kind=CrossFailureKind.NON_EQUIVALENT_FITS,
            aperture_aspect_ratio_authority=original)
        parent = replace(parent, competition=competition)
        current = replace(original, authority_id="aspect:conditional-current")
        inputs = replace(parent.cross_input, aperture_aspect_ratio_authority=current)
        with patch("x5crop.detection.photo_geometry.template_cross_numeric_reuse.resolved_cross_aperture_authority",
                   side_effect=AssertionError("no single fit owns H")):
            result = reuse_frame_cross_numbers(parent, inputs, MemberNumericWork(REUSE_WORK_LIMIT))
        self.assertIsNotNone(result)
        self.assertEqual(result.competition.status, CrossFitStatus.UNRESOLVED)
        self.assertIs(result.competition.aperture_aspect_ratio_authority, current)
        self.assertEqual(result.competition, replace(competition, aperture_aspect_ratio_authority=current))
        self.assertEqual(result.member_fits, parent.member_fits)
        self.assertEqual(result.group_member_indices, parent.group_member_indices)
        self.assertEqual(result.enclosing_member_indices, parent.enclosing_member_indices)
        self.assertEqual(result.membership_coverage, parent.membership_coverage)
        fewer = replace(inputs, maximum_evaluated_fits=inputs.maximum_evaluated_fits-1)
        self.assertIsNone(reuse_frame_cross_numbers(parent, fewer, MemberNumericWork(REUSE_WORK_LIMIT)))
        with self.assertRaises(MemberNumericWorkBoundExceeded):
            reuse_frame_cross_numbers(parent, inputs, MemberNumericWork(1))
        with self.assertRaises(ValueError):
            replace(parent, member_fits=parent.member_fits[:-1])

    def test_any_real_scoped_input_change_rejects_reuse_without_normalization(self):
        parent = self.parent
        original = parent.cross_input
        binding = original.top_bindings[0]
        self.assertIsNotNone(binding.full_interval_px)
        self.assertTrue(binding.trace_position_intervals_px)
        self.assertTrue(original.longitudinal_support_domain_groups_px)

        full = binding.full_interval_px
        raw = binding.trace_position_intervals_px[0]
        domain = original.longitudinal_support_domain_groups_px[0][0]
        assert full is not None
        variants = {
            "full interval nextafter": _with_top_binding(
                original,
                full_interval_px=FiniteInterval(
                    full.minimum,
                    math.nextafter(full.maximum, math.inf),
                ),
            ),
            "raw interval nextafter": _with_top_binding(
                original,
                trace_position_intervals_px=(
                    FiniteInterval(
                        math.nextafter(raw.minimum, -math.inf),
                        raw.maximum,
                    ),
                    *binding.trace_position_intervals_px[1:],
                ),
            ),
            "longitudinal domain nextafter": replace(
                original,
                longitudinal_support_domain_groups_px=(
                    (
                        FiniteInterval(
                            domain.minimum,
                            math.nextafter(domain.maximum, math.inf),
                        ),
                        *original.longitudinal_support_domain_groups_px[0][1:],
                    ),
                    *original.longitudinal_support_domain_groups_px[1:],
                ),
            ),
            "raw run identity": _with_top_binding(
                original,
                run_id=f"{binding.run_id}:changed",
            ),
            "raw observation identity": _with_top_binding(
                original,
                observation_id=ObservationId(f"{binding.observation_id}:changed"),
            ),
            "measurement scope identity": _with_scope_identity(
                original,
                f"{original.photo_frame_measurement_scope.scope_id}:changed",
            ),
            "compatible-pair limit": replace(
                original,
                maximum_compatible_pairs=original.maximum_compatible_pairs + 1,
            ),
            "evaluated-fit limit": replace(
                original,
                maximum_evaluated_fits=original.maximum_evaluated_fits + 1,
            ),
            "registered-run limit": replace(
                original,
                maximum_registered_runs_per_role=(
                    original.maximum_registered_runs_per_role + 1
                ),
            ),
            "fitted-observation limit": replace(
                original,
                maximum_fitted_observations=original.maximum_fitted_observations + 1,
            ),
        }

        supported = _supported_aspect_ratio(original.fixed_height_px)
        variants.update(
            {
                "aspect state": replace(
                    original,
                    aperture_aspect_ratio_authority=replace(
                        supported,
                        state=EvidenceState.CONTRADICTED,
                        failure_kind=ApertureAspectRatioFailureKind.DIRECT_CONFLICT,
                        failure_detail="changed aspect-ratio state",
                    ),
                ),
                "aspect consumed flag": replace(
                    original,
                    aperture_aspect_ratio_authority=replace(
                        supported,
                        consumed_for_cross_inference=True,
                    ),
                ),
                "aspect blocking flag": replace(
                    original,
                    aperture_aspect_ratio_authority=replace(
                        supported,
                        blocks_cross_resolution=True,
                    ),
                ),
                "aspect W basis": replace(
                    original,
                    aperture_aspect_ratio_authority=replace(
                        supported,
                        width_authority_basis=(
                            SourceFrameWidthAuthorityBasis.CONNECTED_COMPLETE_FRAMES
                        ),
                    ),
                ),
            }
        )

        for label, current_input in variants.items():
            with self.subTest(label=label):
                work = MemberNumericWork(REUSE_WORK_LIMIT)
                self.assertIsNone(
                    reuse_frame_cross_numbers(parent, current_input, work)
                )
                self.assertEqual(work.direction_verification_count, 0)

    def test_insufficient_member_budget_stops_before_any_numeric_proof_replay(self):
        parent = self.parent
        current_input = replace(
            parent.cross_input,
            aperture_aspect_ratio_authority=replace(
                parent.cross_input.aperture_aspect_ratio_authority,
                authority_id="aperture-aspect-ratio:budget-current",
            ),
        )
        work = MemberNumericWork(0)

        with self.assertRaises(MemberNumericWorkBoundExceeded):
            reuse_frame_cross_numbers(parent, current_input, work)

        self.assertEqual(work.charged_work_units, 0)
        self.assertEqual(work.comparison_units, 0)
        self.assertEqual(work.direction_units, 0)
        self.assertEqual(work.materialization_units, 0)
        self.assertEqual(work.direction_verification_count, 0)

    def test_same_budget_nests_but_new_budget_cannot_reset_and_exception_cleans_scope(self):
        outer = MemberNumericWork(3)
        other = MemberNumericWork(3)

        with member_numeric_work_scope(outer):
            with member_numeric_work_scope(outer):
                outer.charge(1)
            with self.assertRaises(ValueError):
                with member_numeric_work_scope(other):
                    pass
            outer.charge(1)

        with self.assertRaises(RuntimeError):
            with member_numeric_work_scope(outer):
                raise RuntimeError("synthetic proof replay failure")

        # The ContextVar must be restored even when the body raises; a fresh
        # budget can enter after the failed scope without inheriting outer.
        with member_numeric_work_scope(other):
            other.charge(1)
        self.assertEqual(outer.charged_work_units, 2)
        self.assertEqual(other.charged_work_units, 1)

    def test_comparison_receipt_is_independent_of_json_object_sharing_and_id_width(self):
        interval = FiniteInterval(1.0, 2.0)
        shared = (interval, interval)
        decoded = (FiniteInterval(1.0, 2.0), FiniteInterval(1.0, 2.0))
        first, second = MemberNumericWork(100), MemberNumericWork(100)
        self.assertTrue(exact_frozen_value_equal(shared, shared, first))
        self.assertTrue(exact_frozen_value_equal(shared, decoded, second))
        self.assertEqual(first.charged_work_units, second.charged_work_units)
        short, long = MemberNumericWork(100), MemberNumericWork(100)
        self.assertTrue(exact_frozen_value_equal(('allocated:2',), ('allocated:2',), short))
        self.assertTrue(exact_frozen_value_equal(('allocated:281',), ('allocated:281',), long))
        self.assertEqual(short.charged_work_units, long.charged_work_units)

    def test_direction_replay_reserves_existing_bound_before_rebuilding_geometry(self):
        from tools.tests.test_independent_native_cross_direction_contract import _scope, _pair
        from x5crop.detection.photo_geometry.template_native_cross_directions import (
            build_independent_native_cross_direction_proof, independent_native_cross_direction_bounds,
            verify_independent_native_cross_direction_proof,
        )
        scope = _scope()
        top, bottom = _pair(scope)
        proof = build_independent_native_cross_direction_proof(top, bottom, scope)
        self.assertIsNotNone(proof)
        bound = independent_native_cross_direction_bounds(top, bottom)
        insufficient = MemberNumericWork(bound.value_visit_bound - 1)
        with member_numeric_work_scope(insufficient), patch(
            'x5crop.detection.photo_geometry.template_native_cross_directions.rebuild_independent_native_cross_direction_proof',
            side_effect=AssertionError('unreserved geometry replay must not start')):
            with self.assertRaises(MemberNumericWorkBoundExceeded):
                verify_independent_native_cross_direction_proof(proof, top, bottom, scope=scope)
        self.assertEqual(insufficient.direction_verification_count, 0)
        memory_limited = MemberNumericWork(bound.value_visit_bound,
            maximum_temporary_bytes=bound.peak_temporary_byte_bound-1)
        with member_numeric_work_scope(memory_limited), patch(
            'x5crop.detection.photo_geometry.template_native_cross_directions.rebuild_independent_native_cross_direction_proof',
            side_effect=AssertionError('unreserved geometry replay must not start')):
            with self.assertRaises(MemberNumericMemoryBoundExceeded):
                verify_independent_native_cross_direction_proof(proof, top, bottom, scope=scope)
        self.assertEqual(memory_limited.direction_verification_count,0)
        self.assertEqual(memory_limited.charged_work_units,0)
        sufficient = MemberNumericWork(bound.value_visit_bound)
        with member_numeric_work_scope(sufficient):
            verify_independent_native_cross_direction_proof(proof, top, bottom, scope=scope)
        self.assertEqual(sufficient.direction_verification_count, 1)
        self.assertEqual(sufficient.charged_work_units, bound.value_visit_bound)


if __name__ == "__main__":
    unittest.main()
