"""Contracts for the paired exact raw/coherent native texture kernel."""

import unittest
from unittest.mock import patch

import numpy as np

from x5crop.detection.photo_geometry.native_coherent_texture import (
    COHERENT_AREA_BOUND,
    CoherentTextureDomainExceeded,
    coherent_profile_domain_supported,
    coherent_profile_max_tile_height,
    coherent_profile_peak_bytes,
    coherent_profile_value_visits,
    paired_native_texture_profiles,
    paired_profile_peak_bytes,
    paired_profile_value_visits,
)
from x5crop.detection.photo_geometry.native_texture_profile import native_texture_profile
from x5crop.image.gray import BaseGrayParameters, _luma_u16


def _original_native_texture_profile(rgb_axis_trace):
    """Independent pre-extraction raw oracle."""
    luma = np.empty(rgb_axis_trace.shape[:2], dtype=np.float32)
    scratch = np.empty_like(luma)
    _luma_u16(rgb_axis_trace, luma, scratch, BaseGrayParameters())
    longitudinal = np.abs(np.diff(luma, axis=1)).mean(axis=1, dtype=np.float64)
    cross = np.abs(np.diff(luma, axis=0)).mean(axis=1, dtype=np.float64)
    return 0.5 * (longitudinal[:-1] + longitudinal[1:]) + cross


def _independent_coherent_oracle(rgb_axis_trace, gap_px):
    """Direct valid-window oracle with no integer prefix reuse."""
    luma = np.empty(rgb_axis_trace.shape[:2], dtype=np.float32)
    scratch = np.empty_like(luma)
    _luma_u16(rgb_axis_trace, luma, scratch, BaseGrayParameters())
    kernel = 2 * gap_px + 1
    height, trace_width = luma.shape
    if height <= kernel or trace_width <= kernel:
        return None
    means = np.empty((height - kernel + 1, trace_width - kernel + 1), dtype=np.float32)
    for axis_start in range(means.shape[0]):
        for trace_start in range(means.shape[1]):
            means[axis_start, trace_start] = np.float32(
                luma[axis_start : axis_start + kernel, trace_start : trace_start + kernel].mean(
                    dtype=np.float64
                )
            )
    longitudinal = np.abs(np.diff(means, axis=1)).mean(axis=1, dtype=np.float64)
    cross = np.abs(np.diff(means, axis=0)).mean(axis=1, dtype=np.float64)
    return 0.5 * (longitudinal[:-1] + longitudinal[1:]) + cross


class NativeCoherentTextureContractTest(unittest.TestCase):
    def assert_bytes_equal(self, actual, expected):
        self.assertIsInstance(actual, np.ndarray)
        self.assertEqual(actual.dtype, np.dtype(np.float64))
        self.assertEqual(actual.shape, expected.shape)
        self.assertEqual(actual.tobytes(order="C"), expected.tobytes(order="C"))

    def test_raw_profile_remains_bitwise_identical_for_strided_inputs(self):
        values = np.random.default_rng(20261205).integers(
            0, 65536, size=(13, 15, 3), dtype=np.uint16
        )
        padded = np.full((27, 31, 3), 17, dtype=np.uint16)
        padded[1::2, 2::2] = values
        cases = (values, values.transpose(1, 0, 2), padded[1::2, 2::2])
        for case in cases:
            with self.subTest(shape=case.shape, strides=case.strides):
                before = case.tobytes(order="A")
                case.flags.writeable = False
                raw, coherent = paired_native_texture_profiles(case, 2)
                expected = _original_native_texture_profile(case)
                self.assert_bytes_equal(raw, expected)
                self.assert_bytes_equal(raw, native_texture_profile(case))
                self.assertIsNotNone(coherent)
                self.assertEqual(case.tobytes(order="A"), before)

    def test_paired_kernel_converts_luma_once_and_matches_independent_valid_oracle(self):
        values = np.random.default_rng(17).integers(
            0, 65536, size=(12, 14, 3), dtype=np.uint16
        )
        with patch(
            "x5crop.detection.photo_geometry.native_coherent_texture._luma_u16",
            wraps=_luma_u16,
        ) as luma_owner:
            raw, coherent = paired_native_texture_profiles(values, 2)
        self.assertEqual(luma_owner.call_count, 1)
        self.assert_bytes_equal(raw, _original_native_texture_profile(values))
        self.assert_bytes_equal(coherent, _independent_coherent_oracle(values, 2))

    def test_coherent_profile_is_tile_start_invariant(self):
        values = np.random.default_rng(23).integers(
            0, 65536, size=(17, 13, 3), dtype=np.uint16
        )
        kernel = 5
        _, full_coherent = paired_native_texture_profiles(values, 2)
        for start in (0, 1, 3, 6):
            for stop in (start + 6, start + 9, 17):
                if stop > values.shape[0] or stop - start <= kernel:
                    continue
                with self.subTest(start=start, stop=stop):
                    _, tile_coherent = paired_native_texture_profiles(values[start:stop], 2)
                    self.assert_bytes_equal(
                        tile_coherent,
                        full_coherent[start : stop - kernel],
                    )

    def test_constant_zero_and_extreme_native_precision(self):
        constant = np.zeros((9, 11, 3), dtype=np.uint16)
        raw, coherent = paired_native_texture_profiles(constant, 1)
        self.assertTrue(np.all(raw == 0.0))
        self.assertTrue(np.all(coherent == 0.0))
        extreme = np.empty((8, 9, 3), dtype=np.uint16)
        extreme[::2] = (0, 0, 0)
        extreme[1::2] = (65535, 65535, 65535)
        raw, coherent = paired_native_texture_profiles(extreme, 1)
        self.assert_bytes_equal(raw, _original_native_texture_profile(extreme))
        self.assert_bytes_equal(coherent, _independent_coherent_oracle(extreme, 1))

    def test_geometry_without_two_valid_mean_rows_or_columns_is_unavailable(self):
        for shape, gap in (((5, 8, 3), 2), ((8, 5, 3), 2), ((3, 3, 3), 1)):
            with self.subTest(shape=shape, gap=gap):
                values = np.zeros(shape, dtype=np.uint16)
                raw, coherent = paired_native_texture_profiles(values, gap)
                self.assertEqual(raw.shape, (shape[0] - 1,))
                self.assertIsNone(coherent)
                self.assertFalse(coherent_profile_domain_supported(shape[0], shape[1], gap))

    def test_invalid_input_and_gap_are_rejected(self):
        valid = np.zeros((5, 6, 3), dtype=np.uint16)
        for invalid in (
            np.zeros((5, 6, 3), dtype=np.uint8),
            np.zeros((5, 6), dtype=np.uint16),
            np.zeros((5, 6, 4), dtype=np.uint16),
            np.zeros((1, 6, 3), dtype=np.uint16),
            np.zeros((5, 1, 3), dtype=np.uint16),
            [[(0, 0, 0)]],
        ):
            with self.subTest(dtype=getattr(invalid, "dtype", None), shape=getattr(invalid, "shape", None)):
                with self.assertRaises(ValueError):
                    paired_native_texture_profiles(invalid, 1)
        for gap in (0, -1, True, False, 1.0, "1", None):
            with self.subTest(gap=gap):
                with self.assertRaises(ValueError):
                    paired_native_texture_profiles(valid, gap)
                with self.assertRaises(ValueError):
                    coherent_profile_domain_supported(5, 6, gap)

    def test_non_native_luma_precision_is_rejected_before_coherent_result(self):
        def invalid_luma(_rgb, out, scratch, _params):
            out.fill(np.float32(0.01))
            scratch.fill(0.0)

        with patch(
            "x5crop.detection.photo_geometry.native_coherent_texture._luma_u16",
            side_effect=invalid_luma,
        ):
            with self.assertRaises(ValueError):
                paired_native_texture_profiles(np.zeros((8, 9, 3), dtype=np.uint16), 1)

    def test_integer_prefix_domain_is_checked_before_allocation(self):
        with self.assertRaises(CoherentTextureDomainExceeded):
            coherent_profile_domain_supported(4, COHERENT_AREA_BOUND + 1, 1)
        with self.assertRaises(CoherentTextureDomainExceeded):
            coherent_profile_domain_supported(COHERENT_AREA_BOUND + 1, 4, 1)
        with self.assertRaises(CoherentTextureDomainExceeded):
            coherent_profile_value_visits(COHERENT_AREA_BOUND + 1, 4, 1)
        self.assertEqual(coherent_profile_max_tile_height(4, 1), COHERENT_AREA_BOUND // 3)

    def test_finiteness_reductions_reject_a_bad_value_anywhere_in_the_native_field(self):
        from x5crop.detection.photo_geometry.native_coherent_texture import _luma_to_fixed
        for bad in (np.nan, np.inf, -np.inf):
            for offset in (0, 31, 62):
                with self.subTest(bad=bad, offset=offset):
                    luma = np.full((7, 9), 32768.0, dtype=np.float32)
                    luma.flat[offset] = bad
                    with self.assertRaisesRegex(ValueError, 'non-finite'):
                        _luma_to_fixed(luma)

    def test_exact_scaled_integer_check_preserves_native_limits_and_rejects_fractions(self):
        from x5crop.detection.photo_geometry.native_coherent_texture import _luma_to_fixed
        values = np.array([[0.0, 0.0625, 65535.0, 65536.0]], dtype=np.float32)
        expected = np.array([[0, 1 << 23, 65535 << 27, 1 << 43]], dtype=np.int64)
        np.testing.assert_array_equal(_luma_to_fixed(values), expected)
        for bad in (np.float32(0.01), np.nextafter(np.float32(0.0625), np.float32(0.0))):
            with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, 'exactly representable'):
                _luma_to_fixed(np.array([[bad, 1.0]], dtype=np.float32))

    def test_resource_helpers_are_geometry_sensitive_and_paired_retains_raw(self):
        unsupported = (5, 8, 2)
        self.assertEqual(coherent_profile_value_visits(*unsupported), 0)
        self.assertEqual(coherent_profile_peak_bytes(*unsupported), 0)
        supported = (17, 13, 2)
        self.assertGreater(coherent_profile_value_visits(*supported), 0)
        self.assertGreater(coherent_profile_peak_bytes(*supported), 0)
        self.assertGreaterEqual(
            paired_profile_value_visits(*supported),
            coherent_profile_value_visits(*supported),
        )
        self.assertGreaterEqual(
            paired_profile_peak_bytes(*supported),
            coherent_profile_peak_bytes(*supported),
        )


if __name__ == "__main__":
    unittest.main()
