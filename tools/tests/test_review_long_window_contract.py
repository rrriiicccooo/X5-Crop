"""A long-axis Review can add containment but never approve a photo order."""

from dataclasses import replace
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from tools.tests.output_fixture_support import _enclosing_support_placement, _lane
from x5crop.domain import EvidenceState
from x5crop.geometry.convex import convex_hull, mapped_half_open_box
from x5crop.detection.photo_geometry.review_long_window import (
    reconcile_long_windows, review_long_windows, review_window_cost,
)
from x5crop.detection.photo_geometry.template_feasible_geometry import project_format_placement
from x5crop.detection.photo_geometry.template_output import (
    _enclosing_support_aperture_risk, _rebuild_protected_window, output_footprint_from_template_placement,
)


class ReviewLongWindowTest(unittest.TestCase):
    def setUp(self):
        self.parent = _enclosing_support_placement(frame_count=2, frame_width_px=360., support_slope=.002)
        self.runner = replace(self.parent, placement_id='other')
        self.primary = self._outputs(self.parent)
        self.other = self._outputs(self.runner)

    @staticmethod
    def _outputs(placement):
        projection = project_format_placement(placement)
        return tuple(output_footprint_from_template_placement(placement, projection,
            lane=_lane(long_axis_px=1024), lane_ordinal=i, layout='horizontal') for i in (1, 2))

    @staticmethod
    def _extend(parent, outputs, point):
        original = outputs[0]
        hull = convex_hull((*original.mandatory_source_footprint, point))
        return (_rebuild_protected_window(parent, project_format_placement(parent),
                                         parent.frames[0], original, hull), outputs[1])

    def test_intersection_keeps_both_parents_and_fractional_margin_and_rechecks_tilt(self):
        other = self._extend(self.runner, self.other, (65.6, 150.))
        outputs, budgets, proof = reconcile_long_windows(self.parent, self.primary, self.runner, other)
        self.assertEqual(proof.originals, self.primary)
        self.assertFalse(proof.balanced)
        self.assertEqual(len(proof.runner_budgets), 2)
        self.assertTrue(all(b.state == EvidenceState.SUPPORTED for b in (*budgets, *proof.runner_budgets)))
        first = outputs[0]
        window = first.requested_source_footprint
        self.assertAlmostEqual(min(x for x, _ in window), 65.6)
        self.assertAlmostEqual(max(x for x, _ in window), 461.6)
        self.assertEqual({y for _, y in window}, {y for _, y in self.primary[0].requested_source_footprint})
        self.assertEqual(outputs[1].requested_source_footprint, self.primary[1].requested_source_footprint)
        self.assertEqual(first.mandatory_source_footprint, other[0].mandatory_source_footprint)
        self.assertEqual(first.enclosing_support_aperture_risk, _enclosing_support_aperture_risk(
            self.parent, self.parent.frames[0], project_format_placement(self.parent), requested=window))
        raster = mapped_half_open_box(first.required_source_footprint, lambda x, y: (x, y))
        self.assertLessEqual(raster.left - .5, 65.6)
        self.assertGreaterEqual(raster.right - .5, 461.6)

    def test_no_second_frame_or_wrong_order_cannot_be_used_as_a_complete_pair(self):
        for other in (self.other[:1], self.other[::-1], self.primary):
            self.assertIsNone(reconcile_long_windows(self.parent, self.primary, self.runner, other))

    def test_cross_motion_and_excessive_width_do_not_fall_back_to_single_center(self):
        for point in ((74., 19.), (64., 150.), (-1., 150.)):
            other = self._extend(self.runner, self.other, point)
            self.assertIsNone(reconcile_long_windows(self.parent, self.primary, self.runner, other))
        self.assertIsNone(reconcile_long_windows(self.parent, self.primary, self.runner, self.other))

    def test_unavailable_runner_centers_only_the_original_long_extent(self):
        primary = self._extend(self.parent, self.primary, (73., 150.))
        outputs, _, proof = reconcile_long_windows(self.parent, primary, self.runner, ())
        self.assertTrue(proof.balanced)
        self.assertEqual(proof.originals, primary)
        for old, new in zip(primary, outputs, strict=True):
            self.assertTrue(new.balanced_review_width)
            self.assertEqual(new.mandatory_source_footprint, old.mandatory_source_footprint)
            self.assertEqual(new.fixed_size, old.fixed_size)
            self.assertEqual({p[1] for p in new.requested_source_footprint},
                             {p[1] for p in old.requested_source_footprint})
        self.assertAlmostEqual(min(p[0] for p in outputs[0].requested_source_footprint), 69.)

    def test_original_limits_block_all_geometry_before_recomposition(self):
        units, peak, _ = review_window_cost(self.parent, self.primary, self.other)
        current = SimpleNamespace(output_footprints=self.primary, direct_use_budget_assessments=())
        alternate = SimpleNamespace(placement_id=self.runner.placement_id, output_footprints=self.other,
                                    direct_use_budget_assessments=())
        for available, memory in ((units - 1, peak), (units, peak - 1)):
            work = SimpleNamespace(work_units=0, maximum_work_units=available, maximum_temporary_bytes=memory,
                inferred_rim_work_bound=0, leader_work_bound=0, long_window_work_bound=0, retained_byte_bound=0)
            q = SimpleNamespace(work=work, evidence=None, scanner_stock_attempt=None)
            with patch('x5crop.detection.photo_geometry.review_long_window.reconcile_long_windows',
                       side_effect=AssertionError('unpaid Review')):
                self.assertEqual(review_long_windows(q, current, self.parent, self.runner, [alternate],
                                                     None, None, phase_bytes=0), (q, current))
