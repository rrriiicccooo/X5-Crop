from __future__ import annotations

import builtins
import math
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import numpy as np

from x5crop.domain import Box, WorkspaceExtent
from x5crop.geometry.affine import AffineCoordinateTransform
from x5crop.image import transforms


def _legacy_scipy_roi(
    arr: np.ndarray,
    transform: AffineCoordinateTransform,
    box: Box,
    *,
    sampling_authority_box: Box,
) -> np.ndarray:
    """Frozen d4c007c3 sampler, independent of production helpers/constants."""
    if arr.dtype != np.dtype("uint16") or arr.ndim != 3 or arr.shape[2] != 3:
        raise ValueError("affine sampling requires uint16 RGB YXS input")
    source_height, source_width = arr.shape[:2]
    if (source_width, source_height) != (
        transform.source_extent.width,
        transform.source_extent.height,
    ):
        raise ValueError("affine source array must match the transform extent")
    if (
        not box.valid()
        or box.left < 0
        or box.top < 0
        or box.right > transform.output_extent.width
        or box.bottom > transform.output_extent.height
    ):
        raise ValueError("affine ROI must lie inside the expanded output domain")
    if (
        not sampling_authority_box.valid()
        or sampling_authority_box.left < 0
        or sampling_authority_box.top < 0
        or sampling_authority_box.right > source_width
        or sampling_authority_box.bottom > source_height
    ):
        raise ValueError("sampling authority must lie inside the source extent")
    if (
        transform.is_identity
        and sampling_authority_box.left <= box.left
        and sampling_authority_box.top <= box.top
        and sampling_authority_box.right >= box.right
        and sampling_authority_box.bottom >= box.bottom
    ):
        return np.ascontiguousarray(arr[box.top:box.bottom, box.left:box.right])
    from scipy.ndimage import map_coordinates

    output = np.empty((box.height, box.width, 3), dtype=arr.dtype)
    inverse = transform.inverse_matrix
    authority = arr[
        sampling_authority_box.top:sampling_authority_box.bottom,
        sampling_authority_box.left:sampling_authority_box.right,
    ]
    expanded_x = np.arange(box.left, box.right, dtype=np.float64)[None, :]
    coordinates = np.empty((2, min(256, box.height), box.width), dtype=np.float64)
    value = np.empty((min(256, box.height), box.width), dtype=np.float64)
    for output_row in range(0, box.height, 256):
        row_end = min(box.height, output_row + 256)
        row_count = row_end - output_row
        expanded_y = np.arange(box.top + output_row, box.top + row_end,
                               dtype=np.float64)[:, None]
        chunk_coordinates = coordinates[:, :row_count]
        np.multiply(expanded_x, inverse[1][0], out=chunk_coordinates[0])
        chunk_coordinates[0] += inverse[1][1] * expanded_y
        chunk_coordinates[0] += inverse[1][2]
        chunk_coordinates[0] -= sampling_authority_box.top
        np.multiply(expanded_x, inverse[0][0], out=chunk_coordinates[1])
        chunk_coordinates[1] += inverse[0][1] * expanded_y
        chunk_coordinates[1] += inverse[0][2]
        chunk_coordinates[1] -= sampling_authority_box.left
        interior = all(
            0.0 <= plane[row, column] <= size - 1
            for plane, size in zip(chunk_coordinates, authority.shape[:2], strict=True)
            for row in (0, -1) for column in (0, -1)
        )
        chunk_value = value[:row_count]
        for channel in range(3):
            map_coordinates(
                authority[..., channel], chunk_coordinates, order=1,
                mode="constant" if interior else "grid-constant", cval=0.0,
                prefilter=False, output=chunk_value,
            )
            output[output_row:row_end, :, channel] = chunk_value
    return output


def _scalar_bilinear(arr: np.ndarray, y: float, x: float) -> np.ndarray:
    """Small independent 2-D order-1 reference with explicit zero taps."""
    y0, x0 = math.floor(y), math.floor(x)
    wy0, wx0 = 1.0 - (y - y0), 1.0 - (x - x0)
    wy, wx = (wy0, 1.0 - wy0), (wx0, 1.0 - wx0)
    result = []
    for channel in range(3):
        value = 0.0
        for dy in range(2):
            for dx in range(2):
                yy, xx = y0 + dy, x0 + dx
                coefficient = (
                    float(arr[yy, xx, channel])
                    if 0 <= yy < arr.shape[0] and 0 <= xx < arr.shape[1]
                    else 0.0
                )
                coefficient *= wy[dy]
                coefficient *= wx[dx]
                value += coefficient
        result.append(int(value))
    return np.asarray(result, dtype=np.uint16)


def _translation(width: int, height: int, x: float, y: float):
    extent = WorkspaceExtent(width, height)
    return AffineCoordinateTransform(
        ((1.0, 0.0, -x), (0.0, 1.0, -y), (0.0, 0.0, 1.0)), extent, extent,
    )


def _layouts(source: np.ndarray):
    height, width = source.shape[:2]
    padded = np.empty((height * 2, width * 2, 3), dtype=np.uint16)
    padded[::2, ::2] = source
    planar = np.ascontiguousarray(source.transpose(2, 0, 1)).transpose(1, 2, 0)
    return (
        ("contiguous", source),
        ("reverse-rows", source[::-1]),
        ("reverse-columns", source[:, ::-1]),
        ("reverse-both", source[::-1, ::-1]),
        ("transpose", source.transpose(1, 0, 2)),
        ("transpose-reverse", source[::-1, ::-1].transpose(1, 0, 2)),
        ("reverse-channels", source[..., ::-1]),
        ("planar-channels", planar),
        ("spatial-gaps", padded[::2, ::2]),
        ("broadcast-rows", np.broadcast_to(source[:1], source.shape)),
    )


class RgbAffineSamplingEquivalenceContractTest(unittest.TestCase):
    def assert_equivalent(self, source, transform, box, authority):
        expected = _legacy_scipy_roi(
            source, transform, box, sampling_authority_box=authority,
        )
        actual = transforms.sample_affine_roi(
            source, transform, box, sampling_authority_box=authority,
        )
        np.testing.assert_array_equal(actual, expected)
        self.assertTrue(actual.flags.c_contiguous)
        self.assertEqual(actual.dtype, np.dtype("uint16"))

    def test_neighbor_reuse_checks_each_jump_and_the_last_tap(self):
        for step in (-101, -1, 1, 101):
            base = np.arange(24, dtype=np.intp) * step + 4000
            base[7:11] += step
            base[16:] -= step
            indices = np.empty((2, 4, 6), dtype=np.intp)
            indices[0].flat = base
            starts, jumps, missing = transforms._adjacent_taps(indices, step)
            np.testing.assert_array_equal(jumps, (6, 10, 15, 23))
            np.testing.assert_array_equal(starts[:-1], base)
            np.testing.assert_array_equal(missing, base[jumps])
            np.testing.assert_array_equal(indices[0].ravel(), base)
            self.assertTrue(np.shares_memory(starts, indices))
            indices[0].fill(42)
            self.assertIsNone(transforms._adjacent_taps(indices, step))
            self.assertIsNone(transforms._adjacent_taps(indices[:, :, ::2], step))

    def test_row_overlap_repairs_use_actual_upper_right_addresses(self):
        rng = np.random.default_rng(302)
        rgb = rng.integers(0, 65536, size=(88, 91, 3), dtype=np.uint16)
        original = transforms._overlapping_row_taps
        for source in (rgb, rgb[::-1], rgb[:, ::-1], rgb[::-1, ::-1], rgb.transpose(1, 0, 2)):
            height, width = source.shape[:2]
            extent = WorkspaceExtent(width, height)
            for scale, expect_reuse in ((1.0, True), (1.5, False)):
                transform = AffineCoordinateTransform(
                    ((1.0, 0.01, -1.5), (-0.009, scale, -2.1), (0.0, 0.0, 1.0)), extent, extent,
                )
                reuse = []

                def checked(*args):
                    result = original(*args)
                    reuse.append(result is not None)
                    if result is not None:
                        starts, repairs, lower_left, lower_right = result
                        indices, row_step, column_step, _, jumps, upper_right = args
                        base = indices[0].ravel().copy()
                        size, stride = base.size, indices.shape[2]
                        taps = starts.copy()
                        taps[1:size + 1][jumps] = upper_right
                        np.testing.assert_array_equal(taps[1:size + 1], base + column_step)
                        taps[stride:stride + size][repairs] = lower_left
                        np.testing.assert_array_equal(taps[stride:stride + size], base + row_step)
                        taps[stride + 1:][jumps] = lower_right
                        np.testing.assert_array_equal(taps[stride + 1:], base + row_step + column_step)
                    return result

                with patch.object(transforms, "_overlapping_row_taps", side_effect=checked):
                    self.assert_equivalent(source, transform, Box(2, 3, 81, 79), Box(1, 1, width - 2, height - 3))
                self.assertTrue(reuse)
                self.assertEqual(any(reuse), expect_reuse)

    def test_random_rotations_authority_and_noncontinuous_rgb(self):
        rng = np.random.default_rng(20261201)
        for height, width in ((9, 13), (73, 97), (289, 47), (519, 43)):
            original = rng.integers(0, 65536, (height, width, 3), dtype=np.uint16)
            for name, source in _layouts(original):
                h, w = source.shape[:2]
                for angle in (-1.7, 0.2, 3.0):
                    transform = AffineCoordinateTransform.expanded_rotation(w, h, angle)
                    ow, oh = transform.output_extent.width, transform.output_extent.height
                    for authority in (Box(0, 0, w, h), Box(2, 1, w - 1, h - 1),
                                      Box(w // 2, 1, w // 2 + 1, h - 1)):
                        for box in (Box(0, 0, ow, oh), Box(2, 2, ow - 2, oh - 2)):
                            with self.subTest(shape=source.shape, layout=name,
                                              angle=angle, box=box, authority=authority):
                                self.assert_equivalent(source, transform, box, authority)

    def test_extreme_channels_shears_scales_and_chunk_boundaries(self):
        values = np.asarray((0, 1, 2, 32767, 32768, 65534, 65535), dtype=np.uint16)
        source = np.resize(values, (547, 67, 3))
        extent = WorkspaceExtent(67, 547)
        matrices = (
            ((1.0, 0.03, 0.5), (-0.02, 1.0, -0.75), (0.0, 0.0, 1.0)),
            ((0.9, 0.0, 1.25), (0.0, 1.1, -2.5), (0.0, 0.0, 1.0)),
            ((1.0, 0.0, -0.25), (0.0, 1.0, 0.5), (0.0, 0.0, 1.0)),
        )
        for matrix in matrices:
            transform = AffineCoordinateTransform(matrix, extent, extent)
            for rows in (1, 2, 3, 4, 31, 63, 64, 65, 255, 256, 257, 513):
                for authority in (Box(0, 0, 67, 547), Box(7, 5, 61, 541)):
                    with self.subTest(matrix=matrix, rows=rows, authority=authority):
                        self.assert_equivalent(source, transform, Box(0, 0, 67, rows), authority)

    def test_nextafter_source_and_lane_boundaries_match_scalar_reference(self):
        source = np.resize(
            np.asarray((0, 65535, 1, 65534, 32768, 32767), dtype=np.uint16),
            (12, 16, 3),
        )
        for authority in (Box(0, 0, 16, 12), Box(3, 2, 13, 10)):
            authority_pixels = source[authority.top:authority.bottom,
                                      authority.left:authority.right]
            for axis, limits in (("x", (authority.left, authority.right - 1)),
                                 ("y", (authority.top, authority.bottom - 1))):
                points = [value for limit in limits for value in (
                    np.nextafter(float(limit), -np.inf), float(limit),
                    np.nextafter(float(limit), np.inf),
                )]
                for coordinate in points:
                    x = coordinate if axis == "x" else authority.left + 1.25
                    y = coordinate if axis == "y" else authority.top + 1.5
                    transform = _translation(16, 12, x, y)
                    box = Box(0, 0, 1 if axis == "x" else 3, 4)
                    with self.subTest(axis=axis, coordinate=coordinate, authority=authority):
                        self.assert_equivalent(source, transform, box, authority)
                        result = transforms.sample_affine_roi(
                            source, transform, box, sampling_authority_box=authority,
                        )
                        inverse = transform.inverse_matrix
                        # Same frozen affine arithmetic, followed by independent
                        # four-tap evaluation, checks every boundary pixel.
                        for yy in range(box.height):
                            for xx in range(box.width):
                                sy = inverse[1][0] * xx + inverse[1][1] * yy
                                sy += inverse[1][2]
                                sy -= authority.top
                                sx = inverse[0][0] * xx + inverse[0][1] * yy
                                sx += inverse[0][2]
                                sx -= authority.left
                                np.testing.assert_array_equal(
                                    result[yy, xx], _scalar_bilinear(authority_pixels, sy, sx),
                                )

    def test_integer_and_half_integer_truncation_has_independent_answers(self):
        source = np.asarray(
            (((0, 65535, 1), (1, 65534, 0)),
             ((65535, 0, 65534), (65534, 1, 65535))), dtype=np.uint16,
        )
        for y in (0.0, 0.5, 1.0):
            for x in (0.0, 0.5, 1.0):
                transform = _translation(2, 2, x, y)
                actual = transforms.sample_affine_roi(
                    source, transform, Box(0, 0, 1, 1),
                    sampling_authority_box=Box(0, 0, 2, 2),
                )
                np.testing.assert_array_equal(actual[0, 0], _scalar_bilinear(source, y, x))
        half = transforms.sample_affine_roi(
            source, _translation(2, 2, 0.5, 0.0), Box(0, 0, 1, 1),
            sampling_authority_box=Box(0, 0, 2, 2),
        )
        np.testing.assert_array_equal(half[0, 0], (0, 65534, 0))

    def test_shared_kernel_keeps_weight_subtraction_and_tap_multiply_order(self):
        source = np.zeros((8, 8, 3), dtype=np.uint16)
        source[:2, :2] = np.asarray(
            ((12106, 6660), (25430, 36872)), dtype=np.uint16,
        )[..., None]
        cases = [(source, np.nextafter(0.5, 1.0), np.nextafter(1.0, 0.0), 31150)]
        weight_source = np.zeros_like(source)
        weight_source[:, 1] = 10
        cases.append((weight_source, 0.1, 0.5, 0))
        for array, x, y, expected_first in cases:
            with self.subTest(x=x, y=y), \
                    patch.object(transforms, "_sample_interior_rgb", wraps=transforms._sample_interior_rgb) as kernel:
                transform = _translation(8, 8, x, y)
                self.assert_equivalent(array, transform, Box(0, 0, 1, 4), Box(0, 0, 8, 8))
                actual = transforms.sample_affine_roi(
                    array, transform, Box(0, 0, 1, 4),
                    sampling_authority_box=Box(0, 0, 8, 8),
                )
                self.assertGreater(kernel.call_count, 0)
                np.testing.assert_array_equal(actual[0, 0], (expected_first,) * 3)
                np.testing.assert_array_equal(actual[0, 0], _scalar_bilinear(array, y, x))

    def test_layout_dispatch_uses_shared_kernel_only_with_proven_flat_views(self):
        from scipy.ndimage import map_coordinates

        source = np.arange(90 * 120 * 3, dtype=np.uint16).reshape(90, 120, 3)
        for name, array in _layouts(source):
            h, w = array.shape[:2]
            transform = _translation(w, h, 0.25, 0.5)
            box, authority = Box(3, 4, w - 5, h - 6), Box(0, 0, w, h)
            expected = _legacy_scipy_roi(array, transform, box, sampling_authority_box=authority)
            with self.subTest(layout=name):
                if name in {"spatial-gaps", "broadcast-rows"}:
                    with patch.object(transforms, "_sample_interior_rgb", side_effect=AssertionError("unproven layout reached kernel")), \
                            patch("scipy.ndimage.map_coordinates", wraps=map_coordinates) as scipy_sampling:
                        actual = transforms.sample_affine_roi(array, transform, box, sampling_authority_box=authority)
                    self.assertGreater(scipy_sampling.call_count, 0)
                else:
                    with patch("scipy.ndimage.map_coordinates", side_effect=AssertionError("interior flat layout reached SciPy")), \
                            patch.object(transforms, "_sample_interior_rgb", wraps=transforms._sample_interior_rgb) as kernel:
                        actual = transforms.sample_affine_roi(array, transform, box, sampling_authority_box=authority)
                    self.assertGreater(kernel.call_count, 0)
                np.testing.assert_array_equal(actual, expected)

    def test_large_float64_row_origins_keep_original_arange_chunks(self):
        source = np.arange(40 * 17 * 3, dtype=np.uint16).reshape(40, 17, 3)
        for top in (2**53 - 8, 2**53, 2**53 + 4):
            transform = AffineCoordinateTransform(
                ((1.0, 0.0, 0.25), (0.0, 1.0, float(top - 2)), (0.0, 0.0, 1.0)),
                WorkspaceExtent(17, 40), WorkspaceExtent(17, top + 32),
            )
            box, authority = Box(1, top, 15, top + 12), Box(0, 0, 17, 40)
            with self.subTest(top=top), \
                    patch.object(transforms, "_sample_interior_rgb", side_effect=AssertionError("inexact row origin reached kernel")):
                self.assert_equivalent(source, transform, box, authority)

    def test_flat_views_borrow_storage_and_prove_spatial_order(self):
        source = np.arange(17 * 23 * 3, dtype=np.uint16).reshape(17, 23, 3)
        for name, array in _layouts(source):
            with self.subTest(layout=name):
                flat = transforms._flat_spatial_rgb(array)
                if name in {"spatial-gaps", "broadcast-rows"}:
                    self.assertIsNone(flat)
                    continue
                planes, row_step, column_step, origin = flat
                for plane in planes:
                    self.assertTrue(np.shares_memory(plane, array))
                for y, x in ((0, 0), (0, array.shape[1] - 1),
                             (array.shape[0] - 1, 0), (7, 9)):
                    index = origin + y * row_step + x * column_step
                    np.testing.assert_array_equal(
                        [plane[index] for plane in planes], array[y, x],
                    )

    def test_masked_arrays_sample_underlying_data_without_mask_dispatch(self):
        rng = np.random.default_rng(20261202)
        raw = rng.integers(0, 65536, (72, 96, 3), dtype=np.uint16)
        masks = (rng.random(raw.shape) < 0.5, np.ones(raw.shape, dtype=bool))
        for mask in masks:
            source = np.ma.array(raw, mask=mask, copy=False)
            source.fill_value = 65535
            for name, array in (
                ("masked", source), ("reverse-rows", source[::-1]),
                ("reverse-columns", source[:, ::-1]),
                ("transpose-reverse", source[::-1, ::-1].transpose(1, 0, 2)),
            ):
                h, w = array.shape[:2]
                transform = _translation(w, h, 0.25, 0.5)
                authority = Box(0, 0, w, h)
                with self.subTest(layout=name, all_masked=bool(mask.all())):
                    flat = transforms._flat_spatial_rgb(array)
                    for plane in flat[0]:
                        self.assertIs(type(plane), np.ndarray)
                        self.assertTrue(np.shares_memory(plane, array))
                    for box in (Box(3, 4, w - 5, h - 6), Box(0, 0, w, h)):
                        self.assert_equivalent(array, transform, box, authority)
                    self.assert_equivalent(
                        array, AffineCoordinateTransform.identity(w, h),
                        Box(3, 4, w - 5, h - 6), authority,
                    )

    def test_memmap_borrows_ndarray_channel_views_and_preserves_pixels(self):
        with tempfile.TemporaryDirectory(prefix="x5-rgb-affine-memmap-") as directory:
            path = Path(directory) / "pixels.bin"
            mapping = np.memmap(path, dtype=np.uint16, mode="w+", shape=(72, 96, 3))
            mapping[:] = np.arange(mapping.size, dtype=np.uint16).reshape(mapping.shape)
            mapping.flush()
            mapping._mmap.close()
            source = np.memmap(path, dtype=np.uint16, mode="r", shape=(72, 96, 3))
            try:
                for name, array in (
                    ("memmap", source), ("reverse-both", source[::-1, ::-1]),
                    ("transpose-reverse", source[::-1].transpose(1, 0, 2)),
                ):
                    h, w = array.shape[:2]
                    transform = _translation(w, h, 0.25, 0.5)
                    authority = Box(0, 0, w, h)
                    with self.subTest(layout=name):
                        flat = transforms._flat_spatial_rgb(array)
                        for plane in flat[0]:
                            self.assertIs(type(plane), np.ndarray)
                            self.assertTrue(np.shares_memory(plane, source))
                            self.assertFalse(plane.flags.writeable)
                        for box in (Box(3, 4, w - 5, h - 6), Box(0, 0, w, h)):
                            self.assert_equivalent(array, transform, box, authority)
            finally:
                source._mmap.close()

    def test_ndarray_subclass_ufunc_dispatch_is_stripped_like_scipy(self):
        class UfuncGuard(np.ndarray):
            def __array_ufunc__(self, *args, **kwargs):
                raise AssertionError("source subclass ufunc dispatch reached sampling")

        source = np.arange(72 * 96 * 3, dtype=np.uint16).reshape(72, 96, 3).view(UfuncGuard)
        for array in (source, source[::-1, ::-1].transpose(1, 0, 2)):
            h, w = array.shape[:2]
            with self.subTest(strides=array.strides):
                self.assert_equivalent(
                    array, _translation(w, h, 0.25, 0.5),
                    Box(3, 4, w - 5, h - 6), Box(0, 0, w, h),
                )

    def test_partial_taps_last_centres_and_nonflat_layout_use_scipy(self):
        from scipy.ndimage import map_coordinates

        source = np.arange(19 * 23 * 3, dtype=np.uint16).reshape(19, 23, 3)
        gapped = np.empty((38, 46, 3), dtype=np.uint16)[::2, ::2]
        gapped[:] = source
        cases = (
            (source, _translation(23, 19, 22.0, 5.0), Box(0, 0, 1, 4), "constant"),
            (source, _translation(23, 19, 5.0, 18.0), Box(0, 0, 1, 4), "grid-constant"),
            (source, _translation(23, 19, -0.25, 5.0), Box(0, 0, 1, 4), "grid-constant"),
            (gapped, _translation(23, 19, 5.25, 5.5), Box(0, 0, 3, 7), "constant"),
        )
        for array, transform, box, mode in cases:
            with self.subTest(strides=array.strides, transform=transform.matrix), \
                    patch.object(transforms, "_sample_interior_rgb", wraps=transforms._sample_interior_rgb) as kernel, \
                    patch("scipy.ndimage.map_coordinates", wraps=map_coordinates) as scipy_sampling:
                self.assert_equivalent(array, transform, box, Box(0, 0, 23, 19))
                self.assertEqual(kernel.call_count, 0)
                self.assertIn(mode, {call.kwargs["mode"] for call in scipy_sampling.call_args_list})

    def test_clipped_columns_keep_both_sampling_paths_pixel_exact(self):
        from scipy.ndimage import map_coordinates

        source = np.random.default_rng(602).integers(0, 65536, (137, 149, 3), dtype=np.uint16)
        authority = Box(4, 0, 144, 137)
        extent = WorkspaceExtent(149, 137)
        transforms_to_check = (
            AffineCoordinateTransform.expanded_rotation(149, 137, 0.62),
            AffineCoordinateTransform(
                ((-1.0, 0.0, 147.75), (0.0, 1.0, -0.25), (0.0, 0.0, 1.0)),
                extent,
                extent,
            ),
        )
        for transform in transforms_to_check:
            box = Box(0, 5, transform.output_extent.width, transform.output_extent.height - 6)
            with self.subTest(transform=transform.matrix):
                expected = _legacy_scipy_roi(source, transform, box, sampling_authority_box=authority)
                with (
                    patch.object(transforms, "_sample_interior_rgb", wraps=transforms._sample_interior_rgb) as kernel,
                    patch("scipy.ndimage.map_coordinates", wraps=map_coordinates) as scipy_sampling,
                ):
                    actual = transforms.sample_affine_roi(source, transform, box, sampling_authority_box=authority)
                np.testing.assert_array_equal(actual, expected)
                inside = sum(call.args[4][0].size for call in kernel.call_args_list)
                scipy_pixels = sum(call.args[1][0].size for call in scipy_sampling.call_args_list)
                self.assertGreater(inside, 0)
                self.assertGreater(scipy_pixels, 0)
                self.assertEqual(inside * 3 + scipy_pixels, box.width * box.height * 3)
                for call in kernel.call_args_list:
                    self.assertTrue(all(buffer.flags.c_contiguous for buffer in call.args[5:8]))
                self.assertEqual({call.kwargs["mode"] for call in scipy_sampling.call_args_list}, {"grid-constant"})

    def test_wide_crops_use_bounded_row_blocks_and_retain_all_taps(self):
        rng = np.random.default_rng(8812)
        source = rng.integers(0, 65536, (215, 3117, 3), dtype=np.uint16)
        transform = AffineCoordinateTransform.expanded_rotation(3117, 215, -0.7)
        box = Box(5, 33, 3078, 178)
        authority = Box(13, 11, 3041, 205)
        original = transforms._interior_rgb_columns
        with patch.object(transforms, "_interior_rgb_columns", wraps=original) as split:
            self.assert_equivalent(source, transform, box, authority)
        rows = [call.args[0].shape[1] for call in split.call_args_list]
        self.assertEqual(sum(rows), box.height)
        self.assertLess(max(rows), 64)
        self.assertLessEqual(max(rows) * box.width * transforms._AFFINE_RGB_SCRATCH_BYTES_PER_PIXEL,
                             transforms._AFFINE_RGB_BLOCK_BYTES)
        with patch.object(transforms, "_AFFINE_RGB_BLOCK_BYTES", 1):
            self.assert_equivalent(source, transform, box, authority)

    def test_kernel_scratch_never_exceeds_previous_chunk_bound(self):
        source = np.arange(560 * 31 * 3, dtype=np.uint16).reshape(560, 31, 3)
        transform = _translation(31, 560, 0.25, 0.5)
        real_empty = np.empty
        for height in (1, 2, 3, 4, 7, 31, 63, 64, 65, 255, 256, 257, 513):
            allocations = []

            def record_empty(shape, *args, **kwargs):
                result = real_empty(shape, *args, **kwargs)
                allocations.append(result)
                return result

            with self.subTest(height=height), patch.object(transforms.np, "empty", side_effect=record_empty):
                transforms.sample_affine_roi(
                    source, transform, Box(1, 1, 30, 1 + height),
                    sampling_authority_box=Box(0, 0, 31, 560),
                )
            output, *scratch = allocations
            self.assertEqual(output.shape, (height, 29, 3))
            # Two spare index planes cover the jump list, sparse addresses
            # and extra taps. Dense fallback retains a single channel gather.
            indices = next((buffer for buffer in scratch if buffer.dtype == np.dtype("intp")), None)
            if indices is not None:
                self.assertEqual(indices.shape[0], 2)
            gather = 0 if indices is None else (2 * indices.itemsize + 2) * indices[0].size
            self.assertLessEqual(
                sum(buffer.nbytes for buffer in scratch) + gather,
                24 * min(256, height) * 29,
            )

    def test_identity_slice_does_not_import_ndimage(self):
        source = np.arange(17 * 23 * 3, dtype=np.uint16).reshape(17, 23, 3)
        real_import = builtins.__import__

        def guard(name, *args, **kwargs):
            if name.startswith("scipy.ndimage"):
                raise AssertionError("identity slice imported scipy.ndimage")
            return real_import(name, *args, **kwargs)

        for name, array in _layouts(source):
            h, w = array.shape[:2]
            with self.subTest(layout=name), patch("builtins.__import__", side_effect=guard):
                actual = transforms.sample_affine_roi(
                    array, AffineCoordinateTransform.identity(w, h), Box(1, 1, w - 1, h - 1),
                    sampling_authority_box=Box(0, 0, w, h),
                )
            np.testing.assert_array_equal(actual, array[1:h - 1, 1:w - 1])
            self.assertTrue(actual.flags.c_contiguous)

    def test_existing_input_validation_is_preserved(self):
        source = np.zeros((7, 11, 3), dtype=np.uint16)
        transform = _translation(11, 7, 0.25, 0.5)
        cases = (
            (source.astype(np.float64), transform, Box(0, 0, 4, 4), Box(0, 0, 11, 7)),
            (source[..., 0], transform, Box(0, 0, 4, 4), Box(0, 0, 11, 7)),
            (source[:, :-1], transform, Box(0, 0, 4, 4), Box(0, 0, 11, 7)),
            (source, transform, Box(-1, 0, 4, 4), Box(0, 0, 11, 7)),
            (source, transform, Box(0, 0, 12, 4), Box(0, 0, 11, 7)),
            (source, transform, Box(0, 0, 4, 4), Box(-1, 0, 11, 7)),
            (source, transform, Box(0, 0, 4, 4), Box(0, 0, 12, 7)),
        )
        for args in cases:
            array, mapping, box, authority = args
            with self.subTest(shape=array.shape, box=box, authority=authority):
                with self.assertRaises(ValueError) as previous:
                    _legacy_scipy_roi(array, mapping, box, sampling_authority_box=authority)
                with self.assertRaisesRegex(ValueError, str(previous.exception)):
                    transforms.sample_affine_roi(array, mapping, box, sampling_authority_box=authority)


if __name__ == "__main__":
    unittest.main()
