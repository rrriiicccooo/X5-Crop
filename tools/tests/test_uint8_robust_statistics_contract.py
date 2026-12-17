"""Integer histograms preserve full-domain robust scores and source meaning."""
import math
import unittest
from unittest.mock import patch

import numpy as np

from x5crop.detection.robust_statistics import (
    _byte_histogram,
    positive_mad_z, positive_mad_z_rows, positive_mad_z_uint8_rows,
    UINT8_MAD_HISTOGRAM_MINIMUM_COLUMNS,
)
from x5crop.detection.photo_geometry import registered_transition_measurement as owner
from x5crop.detection.photo_geometry.model import PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC
from x5crop.domain import FiniteInterval


class Uint8RobustStatisticsContractTest(unittest.TestCase):
    def test_registered_original_ranks_survive_every_byte_boundary_and_signed_outliers(self):
        edges = np.arange(256, dtype=np.float64)/16
        row = np.stack((np.nextafter(edges, 0.), edges, np.nextafter(edges, np.inf)), axis=1).ravel()
        for n in (2048, 2049):
            data = np.resize(row, (5, n))
            data[1] += 239.
            data[2, ::2] = -1.e60
            data[3, ::2] = 1.e60
            data[4] = np.linspace(1., np.nextafter(1.+1/16, 1.), n)
            for value in (data, np.asfortranarray(data), data[:, ::-1]):
                value.flags.writeable = False
                expected = positive_mad_z_rows(value, minimum_scale=.125)
                actual = positive_mad_z_rows(value, minimum_scale=.125, registered_differences=True)
                np.testing.assert_array_equal(actual.view(np.uint64), expected.view(np.uint64))

    def test_histogram_never_rounds_away_one_sample_beyond_float32_limit(self):
        values = np.full(2**24 + 1, 255, dtype=np.uint8)
        for row in (values[:-1], values, values[::2]):
            counts = _byte_histogram(row)
            self.assertEqual(int(counts[-1]), len(row))
            self.assertEqual(np.count_nonzero(counts), 1)

    def test_neighboring_float_ranks_preserve_both_saturated_tails(self):
        for columns in (2048, 2049):
            data = np.zeros((6, columns), dtype=np.float64)
            for index, edge in enumerate((0., 1/16, 255/16, 16., 255., 1024.)):
                data[index, :columns // 2] = np.nextafter(edge, 0.)
                data[index, columns // 2:] = np.nextafter(edge, np.inf)
                data[index, -1] = 2000.
            expected = positive_mad_z_rows(data, minimum_scale=1.)
            actual = positive_mad_z_rows(data, registered_differences=True, minimum_scale=1.)
            np.testing.assert_array_equal(actual.view(np.uint64), expected.view(np.uint64))

    def test_integer_inventory_matches_both_original_statistics_owners_exactly(self):
        rng = np.random.default_rng(71953)
        for columns in (0, 1, 2, 2047, 2048, 2049, 8193):
            values = rng.integers(0, 256, size=(6, columns), dtype=np.uint8)
            values[0] = 0
            values[1] = 255
            values[2] = np.arange(columns) % 256
            values[3] = (np.arange(columns) % 2)*255
            for data in (values, np.asfortranarray(values), values[::-1, ::-1]):
                before = data.copy()
                data.flags.writeable = False
                for minimum in (0., .25, 1., 9.25):
                    with self.subTest(columns=columns, minimum=minimum):
                        actual = positive_mad_z_uint8_rows(data, minimum_scale=minimum)
                        self.assertTrue(actual.flags.c_contiguous)
                        np.testing.assert_array_equal(actual, positive_mad_z_rows(data, minimum_scale=minimum))
                        expected = np.vstack([positive_mad_z(row, minimum_scale=minimum) for row in data])
                        np.testing.assert_array_equal(actual, expected)
                        np.testing.assert_array_equal(data, before)
                        self.assertFalse(np.shares_memory(actual, data))

    def test_native_luma_never_enters_integer_normalization(self):
        values = np.tile(np.arange(4096, dtype=np.float64) % 256, (2, 1))*257+.125
        with patch.object(owner, 'positive_mad_z_uint8_rows',
                          side_effect=AssertionError('native luma retains its original floating statistics')):
            measured = owner.measure_trace_rows(values, FiniteInterval(0., 4095.), 10., SPEC,
                                                intensity_quantum=1.)
        self.assertTrue(np.all(np.isfinite(measured.gradient_z)))
        for bad in (values, values.astype(np.uint16), values[0]):
            with self.assertRaises(ValueError):
                positive_mad_z_uint8_rows(bad)
        for minimum in (-1., math.inf, math.nan):
            with self.assertRaises(ValueError):
                positive_mad_z_uint8_rows(values.astype(np.uint8), minimum_scale=minimum)

    def test_registered_difference_buckets_keep_exact_floating_values_and_scale(self):
        rng = np.random.default_rng(2653)
        for columns in (2047, 2048, 2049, 8200):
            different = rng.integers(0, 512, size=(7, columns)) / 32.0
            different[0] /= 64.0
            different[1] += 64.0
            different[2, ::2] = 0.0
            different[2, 1::2] = 1.0
            different[3] = 0.0
            different[4] = 1.0 / 32.0
            different[5, ::2] = 1.0 / 1.4826
            different[5, 1::2] = 0.0
            different[::2, ::2] = np.nextafter(different[::2, ::2], np.inf)
            different[1, 1::2] = np.nextafter(different[1, 1::2], 0.0)
            data = different[:, ::-1]
            original = data.copy()
            data.setflags(write=False)
            for minimum in (0.0, 0.125, 1.0, 5.0):
                with self.subTest(columns=columns, minimum=minimum):
                    actual = positive_mad_z_rows(data, minimum_scale=minimum, registered_differences=True)
                    expected = positive_mad_z_rows(data, minimum_scale=minimum)
                    np.testing.assert_array_equal(actual.view(np.uint64), expected.view(np.uint64))
                    np.testing.assert_array_equal(data, original)

    def test_histogram_constant_and_row_scratch_fit_the_existing_four_workspaces(self):
        # Input cast + result, one row's bincount conversion, <=16 KiB of
        # 256/511-bin integer arrays and <=128 bytes of reductions per row.
        for rows in (1, 2, 17, 64):
            for columns in (UINT8_MAD_HISTOGRAM_MINIMUM_COLUMNS, 8193, 20084):
                histogram = (9*rows+8)*columns+16384+128*rows
                self.assertLessEqual(histogram, 4*8*rows*columns)
