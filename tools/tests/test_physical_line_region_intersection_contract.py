from __future__ import annotations

import math
import unittest

from scipy.optimize import linprog

from x5crop.detection.photo_geometry.line_observations import PhysicalLineRegion
from x5crop.detection.photo_geometry.robust_line_fit import (
    intersect_physical_line_regions,
    physical_line_region_intersection_work_bound,
)


def _region(vertices, reference=0.0):
    return PhysicalLineRegion(float(reference), tuple(tuple(point) for point in vertices))


def _sorted_vertices(region: PhysicalLineRegion):
    return tuple(sorted((round(position, 9), round(slope, 12)) for position, slope in region.vertices))


def _support(vertices, direction):
    values = tuple(direction[0] * point[0] + direction[1] * point[1] for point in vertices)
    return min(values), max(values)


def _ccw_constraints(vertices):
    area_twice = sum(
        left[0] * right[1] - right[0] * left[1]
        for left, right in zip(vertices, vertices[1:] + vertices[:1], strict=True)
    )
    orientation = 1.0 if area_twice > 0.0 else -1.0
    constraints = []
    for left, right in zip(vertices, vertices[1:] + vertices[:1], strict=True):
        dx = right[0] - left[0]
        dy = right[1] - left[1]
        # orientation * cross(edge, point - left) >= 0, in A_ub x <= b form.
        constraints.append((
            orientation * dy,
            -orientation * dx,
            orientation * (dy * left[0] - dx * left[1]),
        ))
    return constraints


def _lp_support(left_vertices, right_vertices, direction):
    constraints = _ccw_constraints(left_vertices) + _ccw_constraints(right_vertices)
    matrix = [[a, b] for a, b, _ in constraints]
    limits = [limit for _, _, limit in constraints]
    minimum = linprog(
        direction,
        A_ub=matrix,
        b_ub=limits,
        bounds=[(None, None), (None, None)],
        method="highs",
    )
    maximum = linprog(
        (-direction[0], -direction[1]),
        A_ub=matrix,
        b_ub=limits,
        bounds=[(None, None), (None, None)],
        method="highs",
    )
    if not minimum.success or not maximum.success:
        raise AssertionError((minimum.message, maximum.message))
    return minimum.fun, -maximum.fun


class PhysicalLineRegionIntersectionContractTest(unittest.TestCase):
    def test_work_bound_covers_clips_evaluations_support_and_basis_change(self):
        left = _region(((0.0, 0.0), (10.0, 0.0), (10.0, 2.0), (0.0, 2.0)))
        right = _region(((2.0, 0.5), (7.0, 0.5), (6.0, 1.5)))
        work = {"polygon_clip_count": 0, "polygon_vertex_evaluation_count": 0}

        result = intersect_physical_line_regions(left, right, work=work)

        self.assertIsNotNone(result)
        bound = physical_line_region_intersection_work_bound(
            len(left.vertices), len(right.vertices),
        )
        self.assertEqual(bound["half_plane_count"], 2 * len(right.vertices) + 4)
        self.assertEqual(bound["polygon_clip_count"], bound["half_plane_count"])
        self.assertEqual(
            bound["polygon_vertex_evaluation_count"],
            bound["half_plane_count"] * (len(left.vertices) + 1)
            + bound["half_plane_count"] * (bound["half_plane_count"] - 1) // 2,
        )
        self.assertLessEqual(work["polygon_clip_count"], bound["polygon_clip_count"])
        self.assertLessEqual(
            work["polygon_vertex_evaluation_count"],
            bound["polygon_vertex_evaluation_count"],
        )
        self.assertEqual(bound["support_projection_evaluation_count"], 2 * 3 + 3 * 3)
        self.assertEqual(bound["reference_change_vertex_count"], 3)
        self.assertEqual(
            bound["scratch_vertex_bound"],
            3 * (len(left.vertices) + bound["half_plane_count"])
            + 3 * len(right.vertices) + 8,
        )

    def test_correlated_domains_can_have_overlapping_margins_but_no_joint_state(self):
        left = _region(((0.0, 0.0), (2.0, 2.0)))
        right = _region(((0.5, 0.0), (2.5, 2.0)))

        self.assertEqual(_support(left.vertices, (1.0, 0.0)), (0.0, 2.0))
        self.assertEqual(_support(right.vertices, (1.0, 0.0)), (0.5, 2.5))
        self.assertEqual(_support(left.vertices, (0.0, 1.0)), (0.0, 2.0))
        self.assertEqual(_support(right.vertices, (0.0, 1.0)), (0.0, 2.0))
        self.assertIsNone(intersect_physical_line_regions(left, right))

    def test_machine_measured_s059_regions_are_physically_disjoint(self):
        # These are raw machine physical-region vertices from S059 boundary
        # observations 85, 117 and 118; no label or image geometry is used.
        edge_85 = _region((
            (8416.16935483871, 0.016129032258064495),
            (8402.708165322581, -0.0010080645161290591),
            (8403.540826612903, -0.005040322580645086),
            (8423.475554435483, -0.021673387096774178),
            (8438.52041330645, -0.0025201612903225576),
        ), 1997.5)
        edge_117 = _region((
            (8484.767032967035, -0.00659340659340828),
            (8487.938053097343, -0.008849557522122999),
            (8489.332661290322, -0.004032258064516061),
            (8487.5, -8.248610128269718e-16),
            (8485.476670506912, 0.002880184331797707),
            (8485.278225806453, 0.002688172043012949),
            (8483.099193548389, -0.0048387096774208695),
        ), 1997.5)
        edge_118 = _region((
            (8490.425663716815, -0.010619469026549273),
            (8491.165322580646, -0.008064516129033153),
            (8489.943548387097, -0.005376344086020524),
            (8488.767256637168, -0.009439528023598091),
        ), 1997.5)

        self.assertEqual(edge_85.project(1997.5).minimum, 8402.708165322581)
        self.assertEqual(edge_85.project(1997.5).maximum, 8438.52041330645)
        self.assertEqual(edge_117.project(1997.5).minimum, 8483.099193548389)
        self.assertEqual(edge_117.project(1997.5).maximum, 8489.332661290322)
        self.assertEqual(edge_118.project(1997.5).minimum, 8488.767256637168)
        self.assertEqual(edge_118.project(1997.5).maximum, 8491.165322580646)
        self.assertIsNone(intersect_physical_line_regions(edge_85, edge_117))
        self.assertIsNone(intersect_physical_line_regions(edge_117, edge_118))

    def test_points_segments_tangent_and_containment_are_preserved(self):
        point = _region(((3.0, -0.25),))
        self.assertEqual(_sorted_vertices(intersect_physical_line_regions(point, point)), ((3.0, -0.25),))
        self.assertIsNone(intersect_physical_line_regions(point, _region(((4.0, -0.25),))))

        segment = _region(((0.0, 0.0), (4.0, 4.0)))
        inner_segment = _region(((1.0, 1.0), (3.0, 3.0)))
        self.assertEqual(
            _sorted_vertices(intersect_physical_line_regions(segment, inner_segment)),
            ((1.0, 1.0), (3.0, 3.0)),
        )

        outer = _region(((0.0, 0.0), (4.0, 0.0), (4.0, 4.0), (0.0, 4.0)))
        contained = _region(((1.0, 1.0), (2.0, 1.0), (2.0, 2.0), (1.0, 2.0)))
        self.assertEqual(_sorted_vertices(intersect_physical_line_regions(outer, contained)),
                         _sorted_vertices(contained))

        tangent = _region(((0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0)))
        touching = _region(((1.0, 1.0), (2.0, 1.0), (2.0, 2.0), (1.0, 2.0)))
        tangent_result = intersect_physical_line_regions(tangent, touching)
        self.assertIsNotNone(tangent_result)
        self.assertEqual(_sorted_vertices(tangent_result), ((1.0, 1.0),))

    def test_reference_change_preserves_large_coordinate_small_slope_states(self):
        canonical = (
            (1_000_000.0, 1.0e-7),
            (1_000_002.0, 1.0e-7),
            (1_000_002.0, 2.0e-7),
            (1_000_000.0, 2.0e-7),
        )
        left = _region(canonical, 1_000_000_000.0)
        right = _region(
            tuple((position - slope * 1_000_000_000.0, slope) for position, slope in canonical),
            0.0,
        )

        result = intersect_physical_line_regions(left, right)

        self.assertIsNotNone(result)
        self.assertEqual(result.reference_trace_px, left.reference_trace_px)
        self.assertEqual(_sorted_vertices(result), _sorted_vertices(left))
        for trace in (0.0, 1_000_000_000.0, 1_500_000_000.0):
            self.assertAlmostEqual(
                result.project(trace).minimum,
                left.project(trace).minimum,
                delta=1.0e-7,
            )
            self.assertAlmostEqual(
                result.project(trace).maximum,
                left.project(trace).maximum,
                delta=1.0e-7,
            )

    def test_multiple_support_directions_match_independent_lp_oracle(self):
        left = _region(((0.0, 0.0), (4.0, 0.0), (4.0, 4.0), (0.0, 4.0)))
        right = _region(((2.0, -1.0), (5.0, 2.0), (2.0, 5.0), (-1.0, 2.0)))
        result = intersect_physical_line_regions(left, right)
        self.assertIsNotNone(result)
        assert result is not None

        for direction in ((1.0, 0.0), (0.0, 1.0), (1.0, 2.0), (-2.0, 1.0)):
            expected_minimum, expected_maximum = _lp_support(
                left.vertices, right.vertices, direction,
            )
            actual_minimum, actual_maximum = _support(result.vertices, direction)
            self.assertTrue(math.isclose(actual_minimum, expected_minimum, abs_tol=2.0e-8))
            self.assertTrue(math.isclose(actual_maximum, expected_maximum, abs_tol=2.0e-8))


if __name__ == "__main__":
    unittest.main()
