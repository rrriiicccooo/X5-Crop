"""Exact native texture profile and conservative resource contracts."""

import unittest

import numpy as np

from x5crop.detection.photo_geometry.native_texture_profile import (
    native_texture_profile,
    profile_peak_bytes,
    profile_value_visits,
)
from x5crop.image.gray import BaseGrayParameters, _luma_u16


def _original_native_texture_profile(rgb_axis_trace):
    """The pre-extraction kernel, kept local as the exact comparison oracle."""
    luma = np.empty(rgb_axis_trace.shape[:2], dtype=np.float32)
    scratch = np.empty_like(luma)
    _luma_u16(rgb_axis_trace, luma, scratch, BaseGrayParameters())
    longitudinal = np.abs(np.diff(luma, axis=1)).mean(axis=1, dtype=np.float64)
    cross = np.abs(np.diff(luma, axis=0)).mean(axis=1, dtype=np.float64)
    return 0.5 * (longitudinal[:-1] + longitudinal[1:]) + cross


class NativeTextureProfileContractTest(unittest.TestCase):
    def assert_exact(self, actual, expected):
        self.assertIsInstance(actual, np.ndarray)
        self.assertEqual(actual.dtype, np.dtype(np.float64))
        self.assertEqual(actual.shape, expected.shape)
        self.assertEqual(actual.tobytes(order="C"), expected.tobytes(order="C"))

    def test_full_range_constant_interleaved_transposed_and_non_contiguous_inputs_are_bit_exact(self):
        full_range = np.array(
            [
                [[0, 1, 2], [65535, 65534, 65533], [32768, 32769, 32770], [4, 5, 6]],
                [[65535, 0, 32768], [1, 65534, 32769], [32767, 2, 65530], [6, 7, 8]],
                [[8, 7, 6], [32767, 32766, 32765], [65535, 65534, 65533], [9, 10, 11]],
                [[12, 13, 14], [15, 16, 17], [18, 19, 20], [21, 22, 23]],
            ],
            dtype=np.uint16,
        )
        constant = np.full((3, 5, 3), 32123, dtype=np.uint16)
        alternating = np.empty((5, 6, 3), dtype=np.uint16)
        alternating[::2] = (0, 32768, 65535)
        alternating[1::2] = (65535, 32768, 0)
        transposed = full_range.transpose(1, 0, 2)
        padded = np.empty((8, 9, 3), dtype=np.uint16)
        padded[:] = 13
        padded[1::2, 2::2] = full_range
        non_contiguous = padded[1:7:2, 2:10:2]

        for name, values in (
            ("full_range", full_range),
            ("constant", constant),
            ("alternating", alternating),
            ("transposed", transposed),
            ("non_contiguous", non_contiguous),
        ):
            with self.subTest(name=name):
                before = values.tobytes(order="A")
                values.flags.writeable = False
                actual = native_texture_profile(values)
                expected = _original_native_texture_profile(values)
                self.assert_exact(actual, expected)
                self.assertEqual(values.tobytes(order="A"), before)
                self.assertFalse(np.shares_memory(actual, values))
                self.assertEqual(actual.shape, (values.shape[0] - 1,))

    def test_difference_means_retain_numpy_order_across_wide_rows(self):
        rng = np.random.default_rng(92137)
        for width in (2, 33, 128, 129, 257, 8193):
            with self.subTest(width=width):
                values = rng.integers(0, 65536, (13, width, 3), dtype=np.uint16)
                values[::4, ::2] = 0
                values[1::4, 1::2] = 65535
                self.assert_exact(native_texture_profile(values), _original_native_texture_profile(values))

    def test_every_axis_subdomain_matches_independent_kernel_byte_for_byte(self):
        values = np.random.default_rng(20261203).integers(
            0, 65536, size=(7, 8, 3), dtype=np.uint16
        )
        complete = native_texture_profile(values)
        for start in range(values.shape[0] - 1):
            for stop in range(start + 2, values.shape[0] + 1):
                with self.subTest(start=start, stop=stop):
                    subdomain = values[start:stop]
                    expected = _original_native_texture_profile(subdomain)
                    self.assert_exact(native_texture_profile(subdomain), expected)
                    self.assertEqual(
                        native_texture_profile(subdomain).tobytes(order="C"),
                        complete[start:stop - 1].tobytes(order="C"),
                    )

    def test_invalid_dtype_shape_and_dimensions_are_rejected(self):
        valid = np.zeros((2, 2, 3), dtype=np.uint16)
        for invalid in (
            np.zeros((2, 2, 3), dtype=np.uint8),
            np.zeros((2, 2), dtype=np.uint16),
            np.zeros((2, 2, 3, 1), dtype=np.uint16),
            np.zeros((1, 2, 3), dtype=np.uint16),
            np.zeros((2, 1, 3), dtype=np.uint16),
            np.zeros((2, 2, 4), dtype=np.uint16),
            [[(0, 0, 0), (0, 0, 0)], [(0, 0, 0), (0, 0, 0)]],
        ):
            with self.subTest(shape=getattr(invalid, "shape", None), dtype=getattr(invalid, "dtype", None)):
                with self.assertRaises(ValueError):
                    native_texture_profile(invalid)

        for helper in (profile_value_visits, profile_peak_bytes):
            for dimensions in ((0, 2), (2, 0), (-1, 2), (2, -1), (1.0, 2), (2, 1.0),
                               (True, 2), (2, False), ("2", 2), (2, None)):
                with self.subTest(helper=helper.__name__, dimensions=dimensions):
                    with self.assertRaises(ValueError):
                        helper(*dimensions)

    def test_resource_helpers_match_contract_for_positive_dimensions(self):
        for height, width in ((1, 1), (2, 2), (3, 7), (17, 19)):
            with self.subTest(height=height, width=width):
                self.assertEqual(
                    profile_value_visits(height, width),
                    3 * height * width + 4 * (height * (width - 1) + (height - 1) * width) + 8 * height,
                )
                self.assertEqual(profile_peak_bytes(height, width), 32 * height * width + 64 * height)


if __name__ == "__main__":
    unittest.main()
