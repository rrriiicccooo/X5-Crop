"""Independent Review may reuse only a complete equivalent numerical Cross."""
from dataclasses import replace
import unittest
from unittest.mock import patch

from tools.tests import test_independent_cross_runner_review_contract as runner
from tools.tests.test_cross_review_context_contract import DOMAINS, fixture
from x5crop.detection.photo_geometry import template_cross as cross, template_phase_review as review
from x5crop.detection.photo_geometry.template_aspect_ratio_model import unavailable_aperture_aspect_ratio_authority
from x5crop.detection.photo_geometry.template_cross_longitudinal import covers_all_template_domains
from x5crop.detection.photo_geometry.template_cross_model import CrossFitStatus
from x5crop.detection.photo_geometry.template_cross_review import IndependentReviewCrossPreparation, _review_coverage
from x5crop.domain import FiniteInterval
from x5crop.report.read_models import typed_read_model
from x5crop.run_local_identity import source_identity_scope


def _direct():
    return replace(fixture(), aperture_aspect_ratio_authority=unavailable_aperture_aspect_ratio_authority())


def _domains(inputs, start):
    return replace(inputs, review_support_domain_groups_px=((FiniteInterval(start, 200), *DOMAINS[1:]),))


class IndependentReviewCrossPreparationTests(unittest.TestCase):
    def test_preserve_original_calls_receipts_and_runner_but_share_only_adjacent_numeric_work(self):
        with source_identity_scope():
            lane = runner._lane(two_parents=True)
            with patch.object(review, 'fit_template_cross', side_effect=lambda arg, **kw: cross.fit_template_cross(arg)):
                expected = runner._request(lane)
        with source_identity_scope():
            lane = runner._lane(two_parents=True)
            with patch.object(cross, '_fit_template_cross', wraps=cross._fit_template_cross) as numeric:
                actual = runner._request(lane)
                self.assertEqual(numeric.call_count, 1)
                # A second portfolio must start cold even for this very same lane.
                repeated = runner._request(lane)
                self.assertEqual(numeric.call_count, 2)
        self.assertEqual(typed_read_model(actual), typed_read_model(expected))
        self.assertEqual(typed_read_model(repeated), typed_read_model(expected))
        first, second, tail = actual.reviews
        self.assertIsNot(first.cross_input, second.cross_input)
        self.assertIsNot(first.source_scan_geometry, second.source_scan_geometry)
        self.assertIs(first.cross_input, tail.cross_input)
        self.assertEqual(tail.parent_review_index, 0)
        self.assertEqual([r.work.cross_call_count for r in actual.reviews], [1, 1, 0])
        self.assertNotEqual(first.placement.placement_id, second.placement.placement_id)

    def test_coverage_includes_each_conditional_binding_and_both_closed_half_pixel_limits(self):
        original = _direct()
        top = original.top_bindings
        for inputs in (original, replace(original, top_bindings=(
                top[0], replace(top[1], conditional_family_ids=('conditional:top',))))):
            cases = (inputs, _domains(inputs, 110.5), _domains(inputs, 110.5001),
                     _domains(inputs, 120.5), _domains(inputs, 120.5001), inputs)
            for case in cases:
                groups = case.review_support_domain_groups_px
                expected = int(bool(groups))
                for binding in (*case.top_bindings, *case.bottom_bindings):
                    expected = (expected << 1) | covers_all_template_domains(binding.trace_coordinates_px, groups)
                self.assertEqual(_review_coverage(case), expected)
            cold = tuple(cross.fit_template_cross(item) for item in cases)
            preparation = IndependentReviewCrossPreparation()
            with patch.object(cross, '_fit_template_cross', wraps=cross._fit_template_cross) as numeric:
                actual = tuple(cross.fit_template_cross(item, independent_review_preparation=preparation)
                               for item in cases)
                # Both context changes and A -> B -> A evict the sole live result.
                self.assertEqual(numeric.call_count, 4)
            self.assertEqual(actual, cold)

    def test_same_coverage_never_hides_different_registration_height_failure_or_budget(self):
        base = _direct()
        top = base.top_bindings
        limited = replace(base, maximum_fitted_observations=1)
        cases = (base, replace(base, maximum_evaluated_fits=40),
                 replace(base, fixed_height_px=FiniteInterval(238, 242)),
                 replace(base, top_bindings=(replace(top[0], conditional_family_ids=('family',)), top[1])),
                 replace(base, top_bindings=top[::-1]), limited, limited)
        cold = tuple(cross.fit_template_cross(item) for item in cases)
        self.assertEqual(cold[-1].status, CrossFitStatus.BOUND_EXCEEDED)
        preparation = IndependentReviewCrossPreparation()
        with patch.object(cross, '_fit_template_cross', wraps=cross._fit_template_cross) as numeric:
            actual = tuple(cross.fit_template_cross(item, independent_review_preparation=preparation)
                           for item in cases)
            self.assertEqual(numeric.call_count, len(cases))
        self.assertEqual(actual, cold)

    def test_longitudinal_or_calibrated_inputs_never_use_independent_preparation(self):
        self.assertIsNone(_review_coverage(fixture()))
        self.assertIsNone(_review_coverage(replace(_direct(), longitudinal_support_domain_groups_px=(DOMAINS,))))
        with self.assertRaisesRegex(ValueError, 'coarse'):
            cross.fit_template_cross(_direct(), coarse_geometry_preparation=object(),
                                     independent_review_preparation=IndependentReviewCrossPreparation())
