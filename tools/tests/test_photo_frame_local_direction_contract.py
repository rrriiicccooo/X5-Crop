"""Complete native photo pairs own local direction without a coarse fit veto."""

from dataclasses import replace
import unittest

from tools.tests.test_native_photo_frame_height_contract import _binding, _frame_fixture
from tools.tests.test_independent_native_cross_direction_contract import _scope, _binding as _native_binding
from x5crop.domain import FiniteInterval, ObservationId
from x5crop.detection.photo_geometry.line_observations import PhysicalLineRegion
from x5crop.detection.photo_geometry.model import BoundaryRole
from x5crop.detection.photo_geometry.output_model import SharedStripDirection
from x5crop.detection.photo_geometry.template_cross_candidates import _direct_candidate
from x5crop.detection.photo_geometry.template_cross_model import CrossFailureKind


class PhotoFrameLocalDirectionContractTest(unittest.TestCase):
    def setUp(self):
        self.scope = _frame_fixture()[3][0]
        sides = []
        for role, position, angle in ((BoundaryRole.TOP, 100.0, 0.05),
                                      (BoundaryRole.BOTTOM, 160.0, 0.65)):
            base = _binding(self.scope, role, position)
            sides.append(replace(base, canonical_direction_degrees=angle,
                fit_direction_interval_degrees=FiniteInterval(angle - 0.05, angle + 0.05),
                full_direction_interval_degrees=FiniteInterval(-1.0, 1.0),
                observed_direction_interval_degrees=FiniteInterval(-1.0, 1.0),
                physical_line_region=PhysicalLineRegion(10.0,
                    ((position - 0.5, -0.01), (position + 0.5, -0.01),
                     (position + 0.5, 0.01), (position - 0.5, 0.01))),
                trace_position_intervals_px=(FiniteInterval(position - 2.0, position + 2.0),)
                    * len(base.trace_coordinates_px)))
        self.top, self.bottom = sides
        self.source = SharedStripDirection('local-direction-test:coarse',
            (ObservationId('local-direction-test:coarse:top'), ObservationId('local-direction-test:coarse:bottom')),
            FiniteInterval(-0.1, 0.1), FiniteInterval(-0.2, 0.2), 0.0)

    def assess(self, *, top=None, bottom=None, scope=True):
        return _direct_candidate(top or self.top, bottom or self.bottom,
            fixed_height=FiniteInterval.exact(60.0), canonical_height_px=60.0,
            minimum_shared_trace_support=2,
            longitudinal_support_domain_groups_px=((self.scope.domain.common_interior_px,),),
            source_direction=self.source,
            photo_frame_measurement_scope=self.scope if scope else None)

    def test_complete_owned_pair_reuses_full_local_direction_closure(self):
        candidate, failure = self.assess()
        self.assertIsNone(failure)
        self.assertTrue(candidate.direction_ready)
        self.assertEqual(candidate.direction_interval, FiniteInterval(-1.0, 1.0))
        self.assertEqual(candidate.top, self.top)
        self.assertEqual(candidate.bottom, self.bottom)
        self.assertEqual(self.source.observed_angle_interval_degrees, FiniteInterval(-0.2, 0.2))

    def test_global_pair_retains_original_source_direction_membership(self):
        self.assertEqual(self.assess(scope=False), (None, CrossFailureKind.DIRECTION_INCOMPATIBLE))

    def test_incomplete_or_foreign_photo_pair_does_not_gain_the_local_bridge(self):
        for changed in (
            replace(self.bottom, physical_line_region=None),
            replace(self.bottom, source_spanning_continuous=False),
            replace(self.bottom, independent_support_region_count=2),
            replace(self.bottom, measurement_scope_id='different-photo-scope'),
        ):
            with self.subTest(changed=changed.observation_id):
                self.assertEqual(self.assess(bottom=changed),
                                 (None, CrossFailureKind.DIRECTION_INCOMPATIBLE))

    def test_distinct_full_directions_require_a_separate_complete_order_proof(self):
        top = replace(self.top, full_direction_interval_degrees=FiniteInterval(-1.0, 0.1))
        bottom = replace(self.bottom, full_direction_interval_degrees=FiniteInterval(0.6, 1.0))
        candidate, failure = self.assess(top=top, bottom=bottom)
        self.assertIsNone(failure)
        self.assertTrue(candidate.direction_ready)
        self.assertIsNone(candidate.direction_interval)
        self.assertIsNone(candidate.source_direction)
        self.assertIsNotNone(candidate.independent_native_direction_proof)
        self.assertEqual((candidate.top, candidate.bottom), (top, bottom))
        self.assertEqual(self.assess(top=top, bottom=replace(bottom, physical_line_region=None)),
                         (None, CrossFailureKind.DIRECTION_INCOMPATIBLE))

    def test_positive_reference_height_does_not_admit_crossing_frame_endpoints(self):
        scope = _scope()
        top = _native_binding(scope, BoundaryRole.TOP, 40.0, angle=3.0,
                              full=FiniteInterval(2.8, 3.2))
        bottom = _native_binding(scope, BoundaryRole.BOTTOM, 42.5, angle=-3.0,
                                 full=FiniteInterval(-3.2, -2.8))
        self.assertEqual(_direct_candidate(top, bottom,
            fixed_height=FiniteInterval.exact(2.5), canonical_height_px=2.5,
            minimum_shared_trace_support=2,
            longitudinal_support_domain_groups_px=((scope.domain.common_interior_px,),),
            photo_frame_measurement_scope=scope),
            (None, CrossFailureKind.DIRECTION_INCOMPATIBLE))


if __name__ == '__main__':
    unittest.main()
