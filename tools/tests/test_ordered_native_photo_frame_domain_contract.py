"""Independent ordering bounds separate measurement ranges from partial roles."""

from dataclasses import replace
import unittest

from scipy.optimize import linprog

from tools.tests.test_lattice_photo_frame_domain_contract import _fixture, _native_inputs
from x5crop.domain import FiniteInterval
from x5crop.detection.photo_geometry.template_lattice_photo_domain import (
    PhotoFrameSpatialDomainBasis,
    QualifiedLatticePhotoFrameInput,
    LatticePhotoFrameDomain,
    ordered_native_role_intervals,
    prepare_lattice_photo_frame_domains,
)


def _partial_fixture():
    return _fixture(bound_indices=tuple(range(6)), weak_indices=(2, 3))


def _lp_intervals(fixture, native):
    """Independent LP over physical W bounds and nonnegative, unbounded gaps."""
    fit = fixture['fit']
    size = len(fit.role_bindings)
    bounds = [(None, None)] * size
    for item in native:
        if not item.coordinate_authorized:
            continue
        edge = item.observation
        original = edge.full_position_interval_px
        vertices = edge.physical_line_region.vertices
        bounds[item.role_index] = (min(original.minimum, *(p for p, _ in vertices)),
                                  max(original.maximum, *(p for p, _ in vertices)))
    rows, limits = [], []
    for index in range(size - 1):
        row = [0.0] * size
        row[index], row[index + 1] = 1.0, -1.0
        rows.append(row)
        limits.append(-fit.template.frame_width_px.minimum if index % 2 == 0 else 0.0)
        if index % 2 == 0:
            rows.append([-v for v in row])
            limits.append(fit.template.frame_width_px.maximum)
    result = []
    for index in range(size):
        objective = [float(i == index) for i in range(size)]
        low = linprog(objective, A_ub=rows, b_ub=limits, bounds=bounds, method='highs')
        high = linprog([-v for v in objective], A_ub=rows, b_ub=limits,
                       bounds=bounds, method='highs')
        if not low.success or not high.success:
            return None
        result.append(FiniteInterval(low.fun, -high.fun))
    return tuple(result)


class OrderedNativePhotoFrameDomainContractTest(unittest.TestCase):
    def test_partial_anchors_are_protected_without_locating_the_measurement(self):
        fixture = _partial_fixture()
        fit, direct = fixture['fit'], fixture['direct']
        native = _native_inputs(fixture)
        expected = _lp_intervals(fixture, native)
        actual = ordered_native_role_intervals(fit, native)
        self.assertEqual(actual, expected)
        body, domains = prepare_lattice_photo_frame_domains(fit, direct, fixture['lattice'],
            fixture['edges'], source_extent=fixture['source_extent'], width_axis=fixture['width_axis'])
        self.assertEqual(body.basis, PhotoFrameSpatialDomainBasis.ORDERED_NATIVE_BOUNDARIES)
        self.assertEqual(body.native_inputs, native)
        self.assertEqual(body.direct_role_authority, direct)
        self.assertEqual(len(domains), 3)
        self.assertFalse(domains[1].start.coordinate_authorized)
        self.assertFalse(domains[1].end.coordinate_authorized)
        self.assertLess(domains[1].common_interior_px.minimum, domains[1].common_interior_px.maximum)
        with self.assertRaisesRegex(ValueError, 'original authority'):
            QualifiedLatticePhotoFrameInput(fit, fixture['lattice'], direct, native)

    def test_statistical_and_grid_intervals_cannot_shrink_ordered_ranges(self):
        fixture = _partial_fixture()
        native = _native_inputs(fixture)
        expected = ordered_native_role_intervals(fixture['fit'], native)
        fit = fixture['fit']
        changed = replace(fit,
            model_role_intervals_px=tuple(FiniteInterval(value.minimum - 500.0, value.maximum + 500.0)
                                         for value in fit.model_role_intervals_px),
            model_full_role_intervals_px=tuple(FiniteInterval(value.minimum - 500.0, value.maximum + 500.0)
                                              for value in fit.model_full_role_intervals_px))
        self.assertEqual(ordered_native_role_intervals(changed, native), expected)
        self.assertEqual(ordered_native_role_intervals(changed, native),
                         _lp_intervals(dict(fixture, fit=changed), native))

    def test_partial_native_expansion_only_removes_usable_interior(self):
        fixture = _partial_fixture()
        native = _native_inputs(fixture)
        expected = ordered_native_role_intervals(fixture['fit'], native)
        altered = tuple(replace(item, observation=replace(item.observation,
            full_position_interval_px=FiniteInterval(-1000.0, 1000.0)))
            if not item.coordinate_authorized else item for item in native)
        self.assertEqual(ordered_native_role_intervals(fixture['fit'], altered), expected)
        body = QualifiedLatticePhotoFrameInput(fixture['fit'], fixture['lattice'],
            fixture['direct'], altered, PhotoFrameSpatialDomainBasis.ORDERED_NATIVE_BOUNDARIES)
        domain = LatticePhotoFrameDomain(fixture['source_extent'], fixture['width_axis'], body, 2)
        self.assertIsNone(domain.common_interior_px)

    def test_no_independent_outer_anchor_keeps_an_unbounded_range_unavailable(self):
        fixture = _partial_fixture()
        native = _native_inputs(fixture)
        # Retaining only the last Frame's real positions cannot invent the
        # unmeasured leading gaps or the first photo's position.
        last = tuple(item for item in native if item.role_index >= 4)
        self.assertIsNone(ordered_native_role_intervals(fixture['fit'], last))
        self.assertIsNone(_lp_intervals(fixture, last))


if __name__ == '__main__':
    unittest.main()
