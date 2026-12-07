"""Complete-domain propagation cannot select a locally plausible peak."""
from itertools import product
import unittest

from x5crop.domain import FiniteInterval
from x5crop.detection.photo_geometry.line_observations import PhysicalLineRegion
from x5crop.detection.photo_geometry.robust_line_fit import (
    _clip_line_region, propagate_physical_line_alternatives,
)


def intervals(*values):
    return tuple(FiniteInterval(*value) for value in values)


class PhysicalLineAlternativesContractTest(unittest.TestCase):
    def test_all_other_rows_can_independently_exclude_one_local_branch(self):
        parent = PhysicalLineRegion(0., ((0., 0.), (10., 0.)))
        rows = ((0., intervals((0., 2.), (5., 7.))),
                (1., intervals((6., 6.))))
        common, choices, passes = propagate_physical_line_alternatives(parent, rows)
        self.assertEqual(choices, ((1,), (0,)))
        self.assertEqual(common.project(0.), FiniteInterval.exact(6.))
        self.assertEqual(passes, 2)
        self.assertEqual(parent.vertices, ((0., 0.), (10., 0.)))

    def test_real_competition_and_identical_intervals_remain_unresolved(self):
        parent = PhysicalLineRegion(0., ((0., 0.), (10., 0.)))
        for options in (intervals((0., 2.), (5., 7.)), intervals((2., 4.), (2., 4.))):
            with self.subTest(options=options):
                common, choices, _ = propagate_physical_line_alternatives(
                    parent, ((0., options), (1., intervals((0., 7.)))))
                self.assertIsNotNone(common)
                self.assertEqual(choices[0], (0, 1))

    def test_closed_touching_choices_are_not_removed(self):
        parent = PhysicalLineRegion(0., ((2., 0.),))
        common, choices, _ = propagate_physical_line_alternatives(
            parent, ((0., intervals((0., 2.), (2., 4.))),))
        self.assertEqual(common.vertices, ((2., 0.),))
        self.assertEqual(choices, ((0, 1),))

    def test_empty_joint_domain_and_missing_row_do_not_create_a_prefix(self):
        parent = PhysicalLineRegion(0., ((0., 0.), (10., 0.)))
        for rows in (((0., intervals((1., 2.))), (1., intervals((8., 9.)))),
                     ((0., intervals((1., 2.))), (1., ()))):
            with self.subTest(rows=rows):
                common, choices, _ = propagate_physical_line_alternatives(parent, rows)
                self.assertIsNone(common)
                self.assertEqual(choices, ((), ()))

    def test_joint_slope_and_position_cannot_be_replaced_by_marginals(self):
        parent = PhysicalLineRegion(0., ((0., 0.), (10., 1.)))
        rows = ((0., intervals((1., 2.))), (10., intervals((2., 4.), (11., 12.))))
        common, choices, _ = propagate_physical_line_alternatives(parent, rows)
        self.assertEqual(choices, ((0,), (0,)))
        self.assertEqual(common.project(0.), FiniteInterval(1., 2.))
        self.assertAlmostEqual(common.project(10.).minimum, 2., places=12)
        self.assertAlmostEqual(common.project(10.).maximum, 4., places=12)

    def test_no_exact_feasible_branch_is_lost_under_row_or_peak_permutations(self):
        parent = PhysicalLineRegion(0., ((0., -.5), (4., -.5), (4., .5), (0., .5)))
        source = ((-2., intervals((0., 1.), (2., 4.))),
                  (0., intervals((1., 2.), (3., 4.))),
                  (2., intervals((0., 2.), (3., 5.))))
        for rows in (source, source[::-1], tuple((t, choices[::-1]) for t, choices in source)):
            common, survivors, _ = propagate_physical_line_alternatives(parent, rows)
            for selected in product(*(range(len(choices)) for _, choices in rows)):
                exact = parent.vertices
                for (trace, choices), index in zip(rows, selected, strict=True):
                    value = choices[index]
                    exact = _clip_line_region(exact, 1., trace, value.maximum)
                    exact = _clip_line_region(exact, -1., -trace, -value.minimum)
                if not exact:
                    continue
                self.assertIsNotNone(common)
                self.assertTrue(all(index in allowed for index, allowed in zip(selected, survivors, strict=True)))
                for p, m in exact:
                    contained = common.vertices
                    for a, b, limit in ((1., 0., p), (-1., 0., -p), (0., 1., m), (0., -1., -m)):
                        contained = _clip_line_region(contained, a, b, limit)
                    self.assertTrue(contained)


if __name__ == '__main__':
    unittest.main()
