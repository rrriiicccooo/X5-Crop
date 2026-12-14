from unittest import TestCase
from unittest.mock import patch
import numpy as np

from x5crop.domain import FiniteInterval
from x5crop.detection.photo_geometry import registered_transition_measurement as owner
from x5crop.detection.photo_geometry.model import PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC
from x5crop.detection.robust_statistics import measurement_mad, measurement_median


def original_noise(values, group, _statistics=None, *, contiguous=False):
    outside = np.ones(values.size, dtype=bool)
    outside[group] = False
    return float(np.median(values[outside]) if np.any(outside) else np.min(values[group]))


class TransitionNoiseExactnessTest(TestCase):
    def test_short_reliable_runs_keep_the_original_noncontiguous_indices_and_signs(self):
        signals = np.resize([0., -2., 4., -0., 7., np.nan, np.inf, -np.inf], 100)
        for size in range(1, 35):
            reliable = np.arange(1, 2 * size, 2)
            positive = signals[reliable] > 0.
            expected = np.split(reliable, np.flatnonzero(positive[1:] != positive[:-1]) + 1)
            actual = owner._gradient_polarity_runs(reliable, signals)
            self.assertEqual(tuple(map(tuple, actual)), tuple(map(tuple, expected)))

    def test_short_deleted_ranks_keep_adjacent_middles_and_signed_zero(self):
        for size in (31, 32, 33):
            for outside in ((-0.,), (-0., 0.), (-3., 2.), (-2., 0., 4.)):
                values = np.array([*outside, *np.resize([-1., -1., 0., 1.], size)])
                group = np.arange(len(outside), len(values))
                noise = owner._group_local_noise(values, group, owner._zero_median_statistics(values), contiguous=True)
                self.assertEqual(noise.hex(), original_noise(values, group).hex())

    def test_small_measurement_medians_are_bit_exact_including_ties_and_signed_zero(self):
        rng = np.random.default_rng(1733)
        maximum = np.finfo(np.float64).max
        for sample in ([-0.], [-0., -0.], [-5e-324, 0.], [maximum, maximum], [np.nan, 1.],
                       [np.inf, -np.inf], *[rng.normal(size=n) for n in range(1, 67)]):
            with self.subTest(size=len(sample)), np.errstate(over="ignore", invalid="ignore"):
                values = np.asarray(sample, dtype=np.float64)[::-1]
                before = values.tobytes()
                center = np.median(values)
                mad = np.median(np.abs(values - center))
                self.assertEqual(measurement_median(values).hex(), float(center).hex())
                self.assertEqual(measurement_mad(values).hex(), float(mad).hex())
                self.assertEqual(values.tobytes(), before)

    def test_group_middle_ranks_preserve_odd_even_sign_and_overflow(self):
        maximum = np.finfo(np.float64).max
        with np.errstate(over="ignore", invalid="ignore"):
            for sample in ([-5e-324, 0.], [-0., -0.], [maximum, maximum], [-2., 3., 4.]):
                values = np.asarray([1., *sample])
                group = np.array([0])
                result = owner._group_local_noise(values, group, owner._zero_median_statistics(values))
                self.assertEqual(result.hex(), original_noise(values, group).hex())

    def test_one_sorted_row_exactly_serves_all_complement_groups(self):
        rng = np.random.default_rng(32011)
        for size in (31,32,511,512):
            values = rng.integers(-17,18,size).astype(float)/7.
            statistics = owner._zero_median_statistics(values)
            groups = np.array_split(rng.permutation(size),11)
            with patch.object(owner.np,'argsort',wraps=np.argsort) as sort:
                for group in groups:
                    np.testing.assert_array_equal(owner._group_local_noise(values,group,statistics),
                                                  original_noise(values,group))
                self.assertEqual(sort.call_count,1)

    def test_full_peak_records_equal_original_median_path(self):
        rng = np.random.default_rng(81025)
        count = 0
        for index in range(32):
            values = rng.integers(0, 256, 2048, dtype=np.uint8)
            if index % 2:
                values = np.repeat(rng.integers(0, 256, 64, dtype=np.uint8), 32)
            measured = owner.measure_trace(values, FiniteInterval(0, 2047), 20.0, SPEC, include_broad_material=True)
            for split in (False, True):
                actual = owner.measured_transition_peaks(measured, SPEC, split_gradient_reversals=split)
                with patch.object(owner, '_group_local_noise', side_effect=original_noise):
                    expected = owner.measured_transition_peaks(measured, SPEC, split_gradient_reversals=split)
                self.assertEqual(actual, expected)
                count += len(actual)
            actual = owner.measured_broad_material_peaks(measured, SPEC)
            with patch.object(owner, '_group_local_noise', side_effect=original_noise):
                expected = owner.measured_broad_material_peaks(measured, SPEC)
            self.assertEqual(actual, expected)
            count += len(actual)
        self.assertGreater(count, 100)

    def test_finite_arrays_parity_zero_removal_and_empty_outside_are_exact(self):
        rng = np.random.default_rng(23902)
        for size in range(1, 81):
            for _ in range(20):
                values = rng.integers(-5, 6, size).astype(float)
                values[rng.random(size) < 0.7] = 0
                group = np.sort(rng.choice(size, size=rng.integers(1, size+1), replace=False))
                self.assertEqual(owner._group_local_noise(values, group, owner._zero_median_statistics(values)),
                                 original_noise(values, group))
        values = np.array([0., 0., 3., 5., 9.])
        group = np.array([4])
        self.assertEqual(owner._group_local_noise(values, group, owner._zero_median_statistics(values)), 1.5)

    def test_nonfinite_arrays_preserve_original_path(self):
        for special in (np.nan, np.inf, -np.inf):
            values = np.array([0., 0., 0., special, 7.])
            group = np.array([4])
            with patch.object(owner.np, 'median', wraps=np.median) as median:
                actual = owner._group_local_noise(values, group, owner._zero_median_statistics(values))
                self.assertEqual(median.call_count, 1)
            np.testing.assert_equal(actual, original_noise(values, group))
