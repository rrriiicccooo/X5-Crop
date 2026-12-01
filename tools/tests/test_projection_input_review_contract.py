from __future__ import annotations

from dataclasses import replace
import unittest
from unittest.mock import patch

from tools.tests.projection_input_review_fixture_support import (
    review_fit,
    review_member,
    review_scope,
    review_source_domain,
    review_template,
)
from tools.tests.template_runtime_test_support import prepared_template_lane
from x5crop.detection.photo_geometry import template_projection_input_review as projection_review
from x5crop.detection.photo_geometry.template_native_retention import _temporary_byte_bound
from x5crop.detection.photo_geometry.template_native_retention import select_native_phase_retention
from x5crop.detection.photo_geometry.template_phase_candidate_model import _BoundFit
from x5crop.detection.photo_geometry.template_phase_membership import PhaseCompetitionScope
from x5crop.detection.photo_geometry.template_phase_model import PhaseFitStatus
from x5crop.detection.photo_geometry.template_phase_review import (
    IndependentPhaseReviewKind,
    build_independent_phase_review,
)
from x5crop.domain import EvidenceState


class ProjectionInputReviewContractTests(unittest.TestCase):
    def test_success_and_failed_projection_keep_original_fit_and_unavailable_facts(self):
        template = review_template()
        success_fit = review_fit(template, native_prefix="success")
        failed_fit = review_fit(template, native_prefix="failed")
        success = review_member(
            success_fit,
            0,
            unavailable_role_indices=(1, 4),
        )
        failed = review_member(
            failed_fit,
            1,
            failed_projection=True,
            unavailable_role_indices=(1, 4),
        )
        scope = review_scope(
            template,
            (success, failed),
            source_domain=review_source_domain(),
        )

        retained = projection_review.select_projection_input_phase_retention(
            (scope,),
            template=template,
            maximum_diagnostics=2,
        )

        self.assertIsNotNone(retained)
        assert retained is not None
        self.assertEqual(len(retained.diagnostics), 2)
        by_fit = {item.fit: item for item in retained.diagnostics}
        for original in (success, failed):
            diagnostic = by_fit[original.input_fit]
            self.assertIs(diagnostic.member, original)
            self.assertIs(diagnostic.projection, original.projection)
            self.assertIs(diagnostic.fit, original.input_fit)
            self.assertEqual(
                diagnostic.projection.input_direct_role_authority.facts,
                original.projection.input_direct_role_authority.facts,
            )
            self.assertEqual(
                diagnostic.projection.input_direct_role_authority.facts[1].state,
                EvidenceState.UNAVAILABLE,
            )
            self.assertEqual(
                diagnostic.projection.input_direct_role_authority.facts[4].state,
                EvidenceState.UNAVAILABLE,
            )
        self.assertIsNotNone(by_fit[success_fit].member.projected_fit)
        self.assertIsNone(by_fit[failed_fit].member.projected_fit)

    def test_member_admission_rejects_holder_source_residual_and_non_intrinsic_inputs(self):
        template = review_template()
        valid = review_member(review_fit(template, native_prefix="valid"), 0)
        rejected = (
            review_member(
                review_fit(template, native_prefix="holder"),
                1,
                holder_admitted=False,
            ),
            review_member(
                review_fit(template, native_prefix="source"),
                2,
                source_domain_admitted=False,
            ),
            review_member(
                review_fit(template, native_prefix="residual"),
                3,
                input_residual_compatible=False,
            ),
            review_member(
                review_fit(template, native_prefix="partial"),
                4,
                partial_role_indices=tuple(range(len(template.roles))),
            ),
            review_member(
                review_fit(
                    template,
                    native_prefix="local",
                    local_role_indices=(0,),
                ),
                5,
                partial_role_indices=tuple(range(1, len(template.roles))),
            ),
            review_member(
                review_fit(template, native_prefix="contradicted"),
                6,
                failed_projection=True,
                contradicted_role_indices=tuple(range(len(template.roles))),
            ),
        )
        scope = review_scope(
            template,
            (valid, *rejected),
            source_domain=review_source_domain(),
        )

        retained = projection_review.select_projection_input_phase_retention(
            (scope,),
            template=template,
            maximum_diagnostics=2,
        )

        assert retained is not None
        self.assertEqual(tuple(item.fit for item in retained.diagnostics), (valid.input_fit,))
        self.assertEqual(retained.record_scan_count, len(scope.members))
        self.assertGreater(retained.fact_check_count, 0)

    def test_scope_identity_requires_same_template_completed_projection_and_source_domain(self):
        template = review_template()
        valid = review_member(review_fit(template, native_prefix="valid"), 0)
        unprojected = review_member(
            review_fit(template, native_prefix="unprojected"),
            0,
            projected=False,
        )
        foreign_template = review_template(template_id="foreign-template")
        foreign = review_member(review_fit(foreign_template, native_prefix="foreign"), 0)
        domain = review_source_domain()
        scopes = (
            review_scope(template, (valid,), source_domain=domain),
            review_scope(template, (unprojected,), source_domain=domain, projection_evaluated=False),
            review_scope(foreign_template, (foreign,), source_domain=domain),
            review_scope(template, (review_member(review_fit(template, native_prefix="no-domain"), 0),)),
            review_scope(template, (), source_domain=domain, projection_evaluated=False, bound_exceeded=True),
        )

        retained = projection_review.select_projection_input_phase_retention(
            scopes,
            template=template,
            maximum_diagnostics=2,
        )

        assert retained is not None
        self.assertEqual(len(retained.diagnostics), 1)
        self.assertIs(retained.diagnostics[0].member, valid)
        self.assertEqual(retained.planned_record_count, 1)
        self.assertEqual(retained.record_scan_count, 1)
        self.assertEqual(retained.scope_scan_count, 2 * len(scopes))

    def test_projection_count_zero_or_bound_exceeded_cannot_restore_history(self):
        template = review_template()
        domain = review_source_domain()
        unprojected = review_member(review_fit(template, native_prefix="history"), 0, projected=False)
        scopes = (
            review_scope(template, (unprojected,), source_domain=domain, projection_evaluated=False),
            review_scope(template, (), source_domain=domain, projection_evaluated=False, bound_exceeded=True),
        )

        retained = projection_review.select_projection_input_phase_retention(
            scopes,
            template=template,
            maximum_diagnostics=2,
        )

        assert retained is not None
        self.assertEqual(retained.diagnostics, ())
        self.assertEqual(retained.planned_record_count, 0)
        self.assertEqual(retained.record_scan_count, 0)

    def test_exact_duplicate_compresses_but_native_and_full_domain_variants_remain_distinct(self):
        template = review_template()
        duplicate_fit = review_fit(template, native_prefix="duplicate")
        duplicate_projection = review_member(duplicate_fit, 0)
        duplicate_again = review_member(duplicate_fit, 1)
        duplicate_scope = review_scope(
            template,
            (duplicate_projection, duplicate_again),
            source_domain=review_source_domain(),
        )
        retained_duplicate = projection_review.select_projection_input_phase_retention(
            (duplicate_scope,),
            template=template,
            maximum_diagnostics=2,
        )
        assert retained_duplicate is not None
        self.assertEqual(len(retained_duplicate.diagnostics), 1)

        native_a = review_fit(template, native_prefix="native-a")
        native_b = review_fit(template, native_prefix="native-b")
        native_scope = review_scope(
            template,
            (review_member(native_a, 0), review_member(native_b, 1)),
            source_domain=review_source_domain(),
        )
        retained_native = projection_review.select_projection_input_phase_retention(
            (native_scope,),
            template=template,
            maximum_diagnostics=2,
        )
        assert retained_native is not None
        self.assertEqual(len(retained_native.diagnostics), 2)
        self.assertNotEqual(
            retained_native.diagnostics[0].fit.bound_observation_ids,
            retained_native.diagnostics[1].fit.bound_observation_ids,
        )

        full_a = review_fit(template, native_prefix="same-native", full_domain_delta_px=0.0)
        full_b = review_fit(template, native_prefix="same-native", full_domain_delta_px=0.25)
        full_scope = review_scope(
            template,
            (review_member(full_a, 0), review_member(full_b, 1)),
            source_domain=review_source_domain(),
        )
        retained_full = projection_review.select_projection_input_phase_retention(
            (full_scope,),
            template=template,
            maximum_diagnostics=2,
        )
        assert retained_full is not None
        self.assertEqual(len(retained_full.diagnostics), 2)
        self.assertNotEqual(
            retained_full.diagnostics[0].fit.model_full_role_intervals_px,
            retained_full.diagnostics[1].fit.model_full_role_intervals_px,
        )

    def test_equal_rank_keeps_first_and_rank_role_receipt_matches_spy(self):
        template = review_template()
        first = review_fit(template, native_prefix="first", residual_sum_px=1.0)
        second = review_fit(template, native_prefix="second", residual_sum_px=1.0)
        scope = review_scope(
            template,
            (review_member(first, 0), review_member(second, 1)),
            source_domain=review_source_domain(),
        )
        with patch.object(projection_review, "_rank", wraps=projection_review._rank) as rank:
            retained = projection_review.select_projection_input_phase_retention(
                (scope,),
                template=template,
                maximum_diagnostics=1,
            )

        assert retained is not None
        self.assertEqual(len(retained.diagnostics), 1)
        self.assertIs(retained.diagnostics[0].fit, first)
        self.assertEqual(rank.call_count, retained.rank_evaluation_count)
        self.assertEqual(
            retained.rank_role_check_count,
            retained.rank_evaluation_count * len(template.roles),
        )
        self.assertGreater(retained.selection_comparison_count, 0)
        self.assertGreater(retained.fit_comparison_count, 0)

    def test_capacity_zero_does_not_scan_and_capacity_one_keeps_strongest_prefix(self):
        template = review_template()
        fit = review_fit(template, native_prefix="capacity")
        scope = review_scope(
            template,
            (review_member(fit, 0),),
            source_domain=review_source_domain(),
        )
        with patch.object(projection_review, "_rank", side_effect=AssertionError("capacity zero scanned")):
            self.assertIsNone(
                projection_review.select_projection_input_phase_retention(
                    (scope,),
                    template=template,
                    maximum_diagnostics=0,
                )
            )

        strong = review_fit(template, native_prefix="strong", residual_sum_px=1.0)
        weak = review_fit(template, native_prefix="weak", residual_sum_px=5.0)
        two = review_scope(
            template,
            (review_member(strong, 0), review_member(weak, 1)),
            source_domain=review_source_domain(),
        )
        retained = projection_review.select_projection_input_phase_retention(
            (two,),
            template=template,
            maximum_diagnostics=1,
        )
        assert retained is not None
        self.assertEqual(len(retained.diagnostics), 1)
        self.assertIs(retained.diagnostics[0].fit, strong)
        self.assertEqual(retained.maximum_diagnostics, 1)

    def test_materialized_rank_prefix_is_not_backfilled_by_weaker_fit(self):
        template = review_template()
        high = review_fit(template, native_prefix="high", residual_sum_px=1.0)
        middle = review_fit(template, native_prefix="middle", residual_sum_px=2.0)
        low = review_fit(template, native_prefix="low", residual_sum_px=3.0)
        scope = review_scope(
            template,
            (
                review_member(high, 0),
                review_member(middle, 1),
                review_member(low, 2),
            ),
            source_domain=review_source_domain(),
        )

        retained = projection_review.select_projection_input_phase_retention(
            (scope,),
            template=template,
            maximum_diagnostics=2,
            represented_fits=(high, middle),
        )

        assert retained is not None
        self.assertEqual(retained.diagnostics, ())
        self.assertEqual(retained.represented_input_count, 2)
        self.assertEqual(retained.rank_evaluation_count, 3)
        self.assertEqual(retained.diagnostic_construction_count, 2)

    def test_metadata_only_empty_portfolio_keeps_scan_facts_and_peak(self):
        template = review_template()
        members = tuple(
            review_member(
                review_fit(template, native_prefix=f"partial:{index}"),
                index,
                partial_role_indices=tuple(range(len(template.roles))),
            )
            for index in range(2)
        )
        scope = review_scope(template, members, source_domain=review_source_domain())

        retained = projection_review.select_projection_input_phase_retention(
            (scope,),
            template=template,
            maximum_diagnostics=2,
        )

        assert retained is not None
        self.assertEqual(retained.diagnostics, ())
        self.assertEqual(retained.planned_record_count, 2)
        self.assertEqual(retained.record_scan_count, 2)
        self.assertEqual(retained.fact_check_count, 2 * len(template.roles))
        self.assertEqual(retained.rank_evaluation_count, 0)
        self.assertEqual(
            retained.peak_temporary_bytes,
            projection_review.projection_input_selection_temporary_bound(
                len(template.roles), 0, 2,
            ),
        )
        self.assertGreater(retained.peak_temporary_bytes, 0)
        self.assertGreater(retained.retained_bytes, 0)

    def test_temporary_bound_is_below_existing_native_classifier_scratch(self):
        for role_count in (2, 4, 6, 8, 10, 12):
            with self.subTest(role_count=role_count):
                self.assertLessEqual(
                    projection_review.projection_input_selection_temporary_bound(
                        role_count, 2, 2,
                    ),
                    _temporary_byte_bound(role_count, role_count),
                )

    def test_phase_review_builder_appends_projection_input_after_existing_review_classes(self):
        lane = prepared_template_lane()
        fit = review_fit(lane.template_spec, native_prefix="lane-input")
        member = review_member(fit, 0)
        scope = review_scope(
            lane.template_spec,
            (member,),
            source_domain=review_source_domain(lane_id=lane.lane.domain.lane_id),
        )
        receipt = replace(
            lane.phase_competition.receipt,
            observation_count=len(lane.template_spec.roles),
            direct_observation_count=len(lane.template_spec.roles),
            role_binding_count=len(lane.template_spec.roles),
            phase_lookup_count=1,
            phase_hypothesis_count=1,
            phase_offset_lookup_count=1,
            candidate_direct_role_authority_evaluation_count=1,
            candidate_direct_role_authority_role_check_count=len(lane.template_spec.roles),
            candidate_direct_role_projection_evaluation_count=1,
            phase_producer_scope_count=1,
            phase_producer_record_count=1,
        )
        phase = replace(
            lane.phase_competition,
            receipt=receipt,
            competition_scopes=(scope,),
            competition_scope_evaluations=(scope.scope_id,),
            registered_direct_observation_ids=fit.bound_observation_ids,
            status=PhaseFitStatus.UNRESOLVED,
            best=None,
        )
        lane = replace(lane, phase_competition=phase)

        portfolio = build_independent_phase_review(lane)

        self.assertIsNotNone(portfolio)
        assert portfolio is not None
        self.assertEqual(len(portfolio.reviews), 1)
        self.assertEqual(portfolio.reviews[0].kind, IndependentPhaseReviewKind.PROJECTION_INPUT)
        self.assertIs(portfolio.reviews[0].phase_diagnostic.member, member)
        self.assertIsNotNone(portfolio.projection_input_retention)
        assert portfolio.projection_input_retention is not None
        self.assertEqual(portfolio.projection_input_retention.maximum_diagnostics, 2)

    def test_phase_review_builder_keeps_native_before_appended_projection_input(self):
        lane = prepared_template_lane()
        native_fit = review_fit(lane.template_spec, native_prefix="native-existing")
        native_member = review_member(native_fit, 0)
        native_retention = select_native_phase_retention(
            (
                (
                    _BoundFit(native_fit, True),
                    _BoundFit(native_member.projected_fit, True),
                    native_member.projection,
                ),
            ),
            template=lane.template_spec,
        )
        raw_fit = review_fit(lane.template_spec, native_prefix="raw-appended")
        raw_member = review_member(raw_fit, 0)
        scope = review_scope(
            lane.template_spec,
            (raw_member,),
            source_domain=review_source_domain(lane_id=lane.lane.domain.lane_id),
        )
        receipt = replace(
            lane.phase_competition.receipt,
            observation_count=len(lane.template_spec.roles),
            direct_observation_count=len(lane.template_spec.roles),
            role_binding_count=len(lane.template_spec.roles),
            phase_lookup_count=1,
            phase_hypothesis_count=1,
            phase_offset_lookup_count=1,
            candidate_direct_role_authority_evaluation_count=1,
            candidate_direct_role_authority_role_check_count=len(lane.template_spec.roles),
            candidate_direct_role_projection_evaluation_count=1,
            phase_producer_scope_count=1,
            phase_producer_record_count=1,
        )
        phase = replace(
            lane.phase_competition,
            receipt=receipt,
            competition_scopes=(scope,),
            competition_scope_evaluations=(scope.scope_id,),
            registered_direct_observation_ids=(
                *native_fit.bound_observation_ids,
                *raw_fit.bound_observation_ids,
            ),
            status=PhaseFitStatus.UNRESOLVED,
            best=None,
            _native_phase_retention=native_retention,
        )
        lane = replace(lane, phase_competition=phase)

        portfolio = build_independent_phase_review(lane)

        self.assertIsNotNone(portfolio)
        assert portfolio is not None
        self.assertEqual(
            tuple(item.kind for item in portfolio.reviews),
            (IndependentPhaseReviewKind.NATIVE_ENDPOINT, IndependentPhaseReviewKind.PROJECTION_INPUT),
        )
        self.assertIs(portfolio.reviews[0].phase_diagnostic.fit, native_member.projected_fit)
        self.assertIs(portfolio.reviews[1].phase_diagnostic.member, raw_member)
        assert portfolio.projection_input_retention is not None
        self.assertEqual(portfolio.projection_input_retention.represented_fit_count, 1)


if __name__ == "__main__":
    unittest.main()
