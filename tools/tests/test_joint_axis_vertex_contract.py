"""Source dimensions depend on geometric vertices, not clip multiplicity."""

from dataclasses import replace
import unittest

from x5crop.domain import FiniteInterval, ObservationId, PositiveInterval
from x5crop.detection.photo_geometry.joint_axis_geometry import JointAxisGeometry
from x5crop.detection.photo_geometry.source_geometry import SourceScanGeometry
from tools.tests.source_scale_fixture_support import shared_source_geometry
from x5crop.formats import FramePhysicalSpec


def axis(*, scale=PositiveInterval.exact(10.0), factor=PositiveInterval(.9, 1.1)):
    return JointAxisGeometry.create(axis_name='height', design_extent_mm=24.0,
                                   scale_interval_px_per_mm=scale, factor_interval=factor)


class JointAxisVertexContractTest(unittest.TestCase):
    def test_equivalent_measured_and_direct_segment_have_same_output_height(self):
        initial = axis()
        measured = initial.intersect_observed_extent(FiniteInterval(228.0, 264.0),
            observation_ids=(ObservationId('independent-height'),))
        equivalent = axis(factor=PositiveInterval(.95, 1.1))
        self.assertEqual(set(measured.vertices), set(equivalent.vertices))
        self.assertEqual(measured.canonical_state(), equivalent.canonical_state())
        self.assertEqual(measured.canonical_state()[1] * 24.0, 246.0)
        source = shared_source_geometry(FramePhysicalSpec(36.0, 24.0, 2.0),
            width_scale_px_per_mm=PositiveInterval.exact(10.0),
            height_scale_px_per_mm=PositiveInterval.exact(10.0))
        sized = SourceScanGeometry.from_axis_states(source.frame_spec, source.width_state, measured,
                                                    scale_authority=source.scale_authority)
        self.assertEqual(sized.fixed_output_size.frame_height_px, 246.0)
        self.assertEqual(measured.observation_ids, (ObservationId('independent-height'),))
        self.assertEqual(initial.observation_ids, ())

    def test_measured_inferred_and_joint_clips_keep_the_same_extreme_vertices(self):
        initial = axis()
        interval = FiniteInterval(228.0, 264.0)
        measured = initial.intersect_observed_extent(interval,
            observation_ids=(ObservationId('independent-height'),))
        inferred = initial.intersect_inferred_extent(interval)
        intersection = initial.intersect_state(axis(factor=PositiveInterval(.95, 1.1)))
        for result in (measured, inferred, intersection):
            with self.subTest(vertices=result.vertices):
                self.assertEqual(len(result.vertices), 2)
                self.assertEqual(result.extent_projection_px(), interval)
                self.assertEqual(result.canonical_state(), (10.0, 10.25, 1.025))
        self.assertEqual(inferred.observation_ids, ())
        self.assertEqual(intersection.observation_ids, ())

    def test_polygon_clip_through_existing_corner_does_not_weight_it_twice(self):
        initial = axis(scale=PositiveInterval(10.0, 12.0), factor=PositiveInterval(.75, 1.25))
        clipped = initial.intersect_inferred_extent(FiniteInterval(216.0, 400.0))
        self.assertEqual(len(clipped.vertices), 4)
        self.assertEqual(len(set(clipped.vertices)), 4)
        self.assertAlmostEqual(clipped.canonical_state()[0], 11.0)
        self.assertAlmostEqual(clipped.canonical_state()[1], 11.375)

    def test_redundant_clip_removes_only_exact_repeated_vertices(self):
        initial = axis(scale=PositiveInterval(10.0, 12.0))
        low, near, high = (10.0, 10.0), (10.0 + 1e-12, 10.0), (12.0, 12.0)
        represented = replace(initial, vertices=(low, low, near, high, high, low))
        clipped = represented.intersect_inferred_extent(FiniteInterval(216.0, 312.0))
        self.assertEqual(clipped.vertices, (low, near, high))
        self.assertEqual(set(represented.vertices), set(clipped.vertices))

    def test_exact_point_intersection_keeps_one_point_and_its_source_identity(self):
        initial = axis()
        point = initial.intersect_observed_extent(FiniteInterval.exact(240.0),
            observation_ids=(ObservationId('independent-height'),))
        self.assertEqual(point.vertices, ((10.0, 10.0),))
        self.assertEqual(point.canonical_state(), (10.0, 10.0, 1.0))
        self.assertEqual(point.observation_ids, (ObservationId('independent-height'),))


if __name__ == '__main__':
    unittest.main()
