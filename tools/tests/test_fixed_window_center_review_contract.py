from __future__ import annotations

from dataclasses import replace
import unittest
from unittest.mock import patch

from x5crop.domain import Box, EvidenceState, FiniteInterval
from x5crop.detection.gate_checks import GateGap
from x5crop.detection.photo_geometry.fixed_window_center_review import (
    FixedWindowCenterFailure,
    FixedWindowCenterPlan,
    evaluate_fixed_window_center_review,
    fixed_window_center_plan,
)
from x5crop.detection.photo_geometry.template_feasible_geometry import (
    project_format_placement,
)
from x5crop.detection.photo_geometry.template_output import (
    common_direct_use_budget_assessment,
    common_h_output_footprint,
    output_footprint_from_template_placement,
)
from tools.tests.output_fixture_support import (
    _contact_placement,
    _lane,
    _placement,
    native_output,
)


def _outputs(parent, *, lane=None):
    lane = _lane() if lane is None else lane
    projection = project_format_placement(parent)
    return tuple(
        output_footprint_from_template_placement(
            parent,
            projection,
            lane=lane,
            lane_ordinal=ordinal,
            layout="horizontal",
        )
        for ordinal in range(1, parent.output_slot_count + 1)
    )


def _plan(parent, outputs, **overrides):
    values = {
        "prior_retained_proposal_count": 0,
        "prior_source_value_visit_bound": 0,
        "prior_peak_temporary_bytes": 0,
    }
    values.update(overrides)
    return fixed_window_center_plan(parent, outputs, **values)


class FixedWindowCenterReviewContractTest(unittest.TestCase):
    def test_plan_formulas_and_metadata_preflight_are_exact(self):
        plan = FixedWindowCenterPlan(
            frame_count=2,
            polygon_vertex_count=10,
            identity_character_count=20,
            prior_retained_proposal_count=3,
            prior_source_value_visit_bound=0,
            maximum_source_value_visits=1_000_000,
            prior_peak_temporary_bytes=0,
            maximum_temporary_bytes=1_000_000,
        )
        self.assertEqual(plan.preflight_visit_bound, 4096 + 128 * (2 + 3 + 1))
        self.assertEqual(
            plan.preflight_peak_byte_bound,
            8192 + 256 * (2 + 3 + 1),
        )
        self.assertEqual(
            plan.window_visit_bound,
            4
            * (
                4096 * 2
                + 256 * (10 + 2) * max(1, (10 + 1).bit_length())
                + 128 * 2 * 2
            )
            + 16 * 20,
        )
        self.assertEqual(plan.retained_byte_bound, 16384 + 8192 * 2 + 256 * 10 + 8 * 20)
        self.assertEqual(
            plan.own_peak_byte_bound,
            plan.retained_byte_bound + 16384 + 512 * (2 + 3) + 256 * 10 + 32 * 2 * 2,
        )
        with self.assertRaises(ValueError):
            FixedWindowCenterPlan(
                frame_count=1,
                polygon_vertex_count=1,
                identity_character_count=0,
                prior_retained_proposal_count=0,
                prior_source_value_visit_bound=0,
                maximum_source_value_visits=10_000,
                prior_peak_temporary_bytes=0,
                maximum_temporary_bytes=10_000,
                metadata_sized=False,
            )

    def test_success_centers_using_original_mandatory_and_keeps_source_contract(self):
        parent = _placement()
        original = (native_output(parent),)
        plan = _plan(parent, original)
        review = evaluate_fixed_window_center_review(parent, original, plan)

        self.assertIsNone(review.failure)
        self.assertIsNone(review.failure_kind)
        self.assertEqual(review.scope, "review_only")
        self.assertIs(review.parent_placement, parent)
        self.assertEqual(review.lane_id, parent.lane_id)
        self.assertEqual(review.work.output_evaluation_count, 1)
        self.assertEqual(len(review.output_footprints), 1)
        centered = review.output_footprints[0]
        self.assertEqual(centered.members, original)
        self.assertIs(centered.members[0], original[0])
        self.assertEqual(centered.fixed_size, original[0].fixed_size)
        self.assertEqual(centered.source_extent, original[0].source_extent)
        self.assertEqual(
            centered.mandatory_source_footprint,
            original[0].mandatory_source_footprint,
        )
        self.assertIsNone(centered.source_size_proof)
        self.assertIsNone(centered.native_photo_output_size_proof)
        self.assertEqual(
            common_direct_use_budget_assessment(centered).state.value,
            "supported",
        )
        self.assertNotEqual(review.placement_id, parent.placement_id)
        self.assertEqual(review.peak_temporary_bytes, review.work.peak_temporary_bytes)
        self.assertEqual(review.own_retained_byte_bound, plan.retained_byte_bound)

    def test_complete_multi_slot_review_has_all_original_ordinals(self):
        parent = _contact_placement()
        original = _outputs(parent)
        review = evaluate_fixed_window_center_review(parent, original, _plan(parent, original))

        self.assertIsNone(review.failure)
        self.assertEqual(review.work.output_evaluation_count, parent.output_slot_count)
        self.assertEqual(
            tuple(output.lane_ordinal for output in review.output_footprints),
            (1, 2),
        )
        self.assertEqual(
            tuple(output.members for output in review.output_footprints),
            tuple((output,) for output in original),
        )

    def test_cross_hint_is_only_a_review_reference_and_preserves_pairing(self):
        parent = _contact_placement()
        original = _outputs(parent)
        plan = _plan(parent, original)
        review = evaluate_fixed_window_center_review(parent, original, plan, cross_alternative=original)
        self.assertEqual(review.scope, "review_only")
        self.assertEqual(review.original_output_footprints, original)
        self.assertEqual(len(review.cross_hints), 2)
        self.assertEqual(tuple(w.guard.cross for w in review.composition.windows), review.cross_hints)
        with self.assertRaisesRegex(ValueError, "ordinal"):
            evaluate_fixed_window_center_review(parent, original, plan, cross_alternative=original[::-1])

    def test_true_source_clipping_is_preserved_without_resizing(self):
        parent = _placement()
        lane = _lane()
        lane = replace(
            lane,
            domain=replace(lane.domain, work_box=Box(0, 0, 500, 80)),
            scan_canvas=replace(lane.scan_canvas, observed_short_axis_px=80),
        )
        original = _outputs(parent, lane=lane)
        review = evaluate_fixed_window_center_review(parent, original, _plan(parent, original))

        self.assertIsNone(review.failure)
        centered = review.output_footprints[0]
        self.assertEqual(centered.fixed_size, original[0].fixed_size)
        self.assertEqual(centered.mandatory_source_footprint, original[0].mandatory_source_footprint)
        self.assertEqual(centered.source_extent, original[0].source_extent)
        self.assertNotEqual(
            centered.requested_source_footprint,
            centered.required_source_footprint,
        )
        self.assertEqual(
            max(y for _x, y in centered.required_source_footprint),
            centered.source_extent.height - 0.5,
        )

    def test_preflight_and_capacity_refusal_do_not_construct_windows(self):
        parent = _placement()
        original = (native_output(parent),)
        pixels = original[0].source_extent.width * original[0].source_extent.height
        for overrides in (
            {"prior_source_value_visit_bound": 128 * pixels},
            {"prior_retained_proposal_count": 35},
        ):
            with self.subTest(overrides=overrides):
                plan = _plan(parent, original, **overrides)
                self.assertFalse(plan.metadata_sized)
                self.assertFalse(plan.admitted)
                with patch(
                    "x5crop.detection.photo_geometry.fixed_window_center_review.common_h_output_footprint",
                    side_effect=AssertionError("bound refusal must precede construction"),
                ):
                    review = evaluate_fixed_window_center_review(parent, original, plan)
                self.assertEqual(review.failure_kind, FixedWindowCenterFailure.BOUND_EXCEEDED)
                self.assertEqual(review.failure.gap, GateGap.PRODUCER_BOUND_EXCEEDED)
                self.assertEqual(review.work.output_evaluation_count, 0)
                self.assertEqual(review.work.charged_value_visit_bound, 0)

    def test_later_slot_failure_discards_prefix_and_keeps_actual_charge(self):
        parent = _contact_placement()
        original = _outputs(parent)
        plan = _plan(parent, original)
        real_common = common_h_output_footprint
        calls = 0

        def fail_second(placements, outputs):
            nonlocal calls
            calls += 1
            if calls == 2:
                raise ValueError("synthetic later output failure")
            return real_common(placements, outputs)

        with patch(
            "x5crop.detection.photo_geometry.fixed_window_center_review.common_h_output_footprint",
            side_effect=fail_second,
        ):
            review = evaluate_fixed_window_center_review(parent, original, plan)
        self.assertEqual(calls, 2)
        self.assertEqual(review.failure_kind, FixedWindowCenterFailure.OUTPUT_UNAVAILABLE)
        self.assertEqual(review.failure.gap, GateGap.OUTPUT_FOOTPRINT_UNAVAILABLE)
        self.assertEqual(review.output_footprints, ())
        self.assertEqual(review.work.output_evaluation_count, 2)
        self.assertEqual(
            review.work.charged_value_visit_bound,
            plan.preflight_visit_bound + plan.window_visit_bound,
        )
        self.assertEqual(
            review.work.peak_temporary_bytes,
            plan.prior_peak_temporary_bytes + plan.own_peak_byte_bound,
        )

    def test_budget_failures_are_retained_for_outer_annotation(self):
        parent = _contact_placement()
        top, bottom = parent.cross_fit.direct_bindings
        top_interval, bottom_interval = FiniteInterval.exact(-20.), FiniteInterval.exact(450.)
        top = replace(top, coordinate_interval_px=top_interval, fit_interval_px=top_interval,
            full_interval_px=top_interval)
        bottom = replace(bottom, coordinate_interval_px=bottom_interval, fit_interval_px=bottom_interval,
            full_interval_px=bottom_interval)
        parent = replace(parent, cross_fit=replace(parent.cross_fit,
            fixed_height_px=FiniteInterval.exact(470.), top_canonical_px=-20., bottom_canonical_px=450.,
            top_fit_interval_px=top_interval, bottom_fit_interval_px=bottom_interval,
            top_full_interval_px=top_interval, bottom_full_interval_px=bottom_interval,
            direct_bindings=(top, bottom)))
        original = _outputs(parent)
        plan = _plan(parent, original)
        review = evaluate_fixed_window_center_review(parent, original, plan)
        self.assertIsNone(review.failure)
        self.assertEqual(len(review.output_footprints), parent.output_slot_count)
        self.assertEqual(review.work.output_evaluation_count, parent.output_slot_count)
        budgets = tuple(
            common_direct_use_budget_assessment(output)
            for output in review.output_footprints
        )
        self.assertTrue(all(item.state == EvidenceState.CONTRADICTED for item in budgets))

    def test_value_equivalent_copy_and_foreign_geometry(self):
        parent = _placement()
        original = (native_output(parent),)
        plan = _plan(parent, original)
        review = evaluate_fixed_window_center_review(parent, original, plan)
        with self.assertRaises(ValueError):
            replace(review, placement_id=parent.placement_id)
        with self.assertRaises(ValueError):
            replace(review, output_footprints=())
        copied_original = replace(original[0])
        forged_common = replace(
            review.output_footprints[0],
            members=(copied_original,),
        )
        accepted = replace(review, output_footprints=(forged_common,))
        self.assertEqual(accepted.output_footprints[0].members, (copied_original,))

        changed_original = replace(original[0], geometry_id="foreign-geometry")
        changed_common = common_h_output_footprint((parent,), (changed_original,))
        with self.assertRaises(ValueError):
            replace(review, output_footprints=(changed_common,))

    def test_json_roundtrip_rejects_source_and_derived_work_tampering(self):
        from copy import deepcopy
        from tools.regression.report_validation import _read_common_proof
        from x5crop.report.read_models import typed_read_model
        from x5crop.detection.photo_geometry.fixed_window_center_review import FixedWindowCenterReview
        parent = _placement()
        original = (native_output(parent),)
        plan = _plan(parent, original)
        review = evaluate_fixed_window_center_review(parent, original, plan)
        encoded = typed_read_model(review)
        self.assertEqual(_read_common_proof(encoded, FixedWindowCenterReview), review)
        for field in ('window_visit_bound', 'maximum_source_value_visits', 'polygon_vertex_count'):
            with self.subTest(field=field):
                altered = deepcopy(encoded)
                altered['work']['plan'][field] += 1
                with self.assertRaises(ValueError):
                    _read_common_proof(altered, FixedWindowCenterReview)
        # A self-consistent forged plan must fail before allocating windows,
        # even when its derived accounting fields have all been recomputed.
        for field in ('maximum_source_value_visits', 'polygon_vertex_count'):
            with self.subTest(coherent_plan_field=field), patch(
                'x5crop.detection.photo_geometry.fixed_window_center_review.common_h_output_footprint'
            ) as construct:
                forged = replace(plan, **{field: getattr(plan, field) + 1})
                with self.assertRaises(ValueError):
                    evaluate_fixed_window_center_review(parent, original, forged)
                construct.assert_not_called()
        altered = deepcopy(encoded)
        altered['scope'] = 'production'
        with self.assertRaises(ValueError):
            _read_common_proof(altered, FixedWindowCenterReview)


if __name__ == "__main__":
    unittest.main()
