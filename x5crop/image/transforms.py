from __future__ import annotations

import math
from bisect import bisect_left

import numpy as np

from ..domain import Box
from ..geometry.affine import AffineCoordinateTransform


AFFINE_ROW_CHUNK_SIZE = 256
# Black is the sampling primitive's explicit no-source-data value.  It appears
# only in the representational corners of the axis-aligned envelope around a
# rotated, already-safe source polygon; deskew never changes crop authority.
AFFINE_BACKGROUND_VALUE = 0

# Keep the original block divisions and border modes. Two index planes
# hold the base addresses and two cover neighbor checks and sparse repairs.
_AFFINE_RGB_ROW_CHUNK_SIZE = 64
_AFFINE_RGB_BLOCK_BYTES = 6 * 1024 * 1024
_AFFINE_RGB_SCRATCH_BYTES_PER_PIXEL = (
    7 * np.dtype("float64").itemsize
    + 4 * np.dtype("intp").itemsize
    + np.dtype("uint16").itemsize
)


def _flat_spatial_rgb(
    arr: np.ndarray,
) -> tuple[tuple[np.ndarray, ...], int, int, int] | None:
    """Borrow flat channel views only when spatial strides prove no copy."""
    # SciPy samples np.asarray(input), including the underlying data of masked
    # arrays.  Strip subclass dispatch with the same borrowed ndarray view.
    positive = np.asarray(arr)
    height, width = positive.shape[:2]
    reverse_rows = positive.strides[0] < 0
    reverse_columns = positive.strides[1] < 0
    if reverse_rows:
        positive = positive[::-1]
    if reverse_columns:
        positive = positive[:, ::-1]
    if positive.strides[1] > 0 and positive.strides[0] == width * positive.strides[1]:
        row_step, column_step = width, 1
    elif positive.strides[0] > 0 and positive.strides[1] == height * positive.strides[0]:
        positive = positive.transpose(1, 0, 2)
        row_step, column_step = 1, height
    else:
        return None
    # Each channel now has strides (N*s, s), so reshape only combines two
    # adjacent spatial dimensions; channel spacing and alignment are arbitrary.
    planes = tuple(positive[..., channel].reshape(-1) for channel in range(3))
    origin = 0
    if reverse_rows:
        origin += (height - 1) * row_step
        row_step = -row_step
    if reverse_columns:
        origin += (width - 1) * column_step
        column_step = -column_step
    return planes, row_step, column_step, origin


def _adjacent_taps(indices: np.ndarray, column_step: int):
    """Prove which right taps are the following left taps, even across row breaks."""
    count = indices[0].size
    if count < 4 or not indices.flags.c_contiguous:
        return None
    base, delta = indices.reshape(2, count)
    np.subtract(base[1:], base[:-1], out=delta[:-1])
    delta[-1] = 0  # the final right tap always requires an independent read
    jumps = np.flatnonzero(delta != column_step)
    if jumps.size > count // 4:
        return None
    # Reuse the retired second plane for one valid extra address. Its
    # gathered value is overwritten by the final right tap before use.
    starts = indices.reshape(-1)[:count + 1]
    starts[-1] = base[-1]
    return starts, jumps, base[jumps]


def _overlapping_row_taps(indices, row_step, column_step, low, jumps, missing):
    """Prove a sparse repair for the transition from upper right to lower left."""
    rows, width = indices[0].shape
    count = rows * width
    if indices.itemsize != 8 or rows < 8 or width < 2 or jumps.size > count // 16:
        return None
    base, scratch = indices.reshape(2, count)
    # Leave scratch[0] intact for the one-row path if this check fails.
    delta = scratch[1:count - width + 2]
    np.subtract(base[width - 1:], base[:delta.size], out=delta)
    repairs = np.flatnonzero(delta != row_step - column_step)
    if repairs.size > count // 16:
        return None

    # Switch from lowest-address indices to actual upper-left addresses.
    # The extra row contains just the final row's authorized lower taps.
    if low:
        base -= low
    starts = indices.reshape(-1)[:count + width + 1]
    np.add(base[-width:], row_step, out=starts[count:count + width])
    starts[-1] = starts[-2] + column_step
    missing += column_step - low
    return starts, repairs, base[repairs] + row_step, missing + row_step


def _sample_interior_rgb(
    planes: tuple[np.ndarray, ...],
    row_step: int,
    column_step: int,
    origin: int,
    coordinates: np.ndarray,
    weights: np.ndarray,
    indices: np.ndarray,
    term: np.ndarray,
    output: np.ndarray,
) -> None:
    """Evaluate SciPy's order-1 operations with shared RGB weights/indices."""
    # The common interior has nonnegative, in-bounds coordinates, so
    # truncation to a spatial index is exactly floor on this branch.
    for axis in range(2):
        np.copyto(indices[axis], coordinates[axis], casting="unsafe")
        np.subtract(coordinates[axis], indices[axis], out=weights[axis])
        np.subtract(1.0, weights[axis], out=weights[axis])
        # SciPy obtains the last weight by subtraction from the first one,
        # rather than reusing the original fractional coordinate.
        np.subtract(1.0, weights[axis], out=weights[axis + 2])
    if row_step != 1:
        indices[0] *= row_step
    if column_step != 1:
        indices[1] *= column_step
    indices[0] += indices[1]
    # All four taps are interior. Anchor each index at the lowest storage
    # address, so even flipped/transposed input needs only forward slices.
    low = min(row_step, 0) + min(column_step, 0)
    if origin + low:
        indices[0] += origin + low
    gather = indices[0]
    value = coordinates[0]
    neighbors = _adjacent_taps(indices, column_step)
    if neighbors is not None:
        starts, jumps, missing = neighbors
        overlap = _overlapping_row_taps(indices, row_step, column_step, low, jumps, missing)
        if overlap is not None:
            starts, repairs, lower_left, lower_right = overlap
            count, width = gather.size, gather.shape[1]
            for channel, plane in enumerate(planes):
                taps = plane[starts].astype(np.float64)
                np.multiply(taps[:count].reshape(gather.shape), weights[0], out=value)
                value *= weights[1]
                taps[1:count + 1][jumps] = plane[missing]
                np.multiply(taps[1:count + 1].reshape(gather.shape), weights[0], out=term)
                term *= weights[3]
                value += term
                # All shared entries now hold the repaired upper-right
                # values. Compare with that sequence, including row breaks.
                taps[width:width + count][repairs] = plane[lower_left]
                np.multiply(taps[width:width + count].reshape(gather.shape), weights[2], out=term)
                term *= weights[1]
                value += term
                taps[width + 1:][jumps] = plane[lower_right]
                np.multiply(taps[width + 1:].reshape(gather.shape), weights[2], out=term)
                term *= weights[3]
                np.add(value, term, out=output[..., channel], casting="unsafe")
                del taps
            return
    for channel, plane in enumerate(planes):
        # Preserve source * row weight * column weight, then the C-order tap
        # sum.  Combining weights first changes truncation at integer ties.
        for offset, row_weight in ((-low, weights[0]), (row_step - low, weights[2])):
            if neighbors is None:
                left = plane[offset:][gather]
            else:
                taps = plane[offset:][starts]
                if indices.itemsize == 8:
                    # Both products use the same exact uint16 values in
                    # double precision. The sparse repairs also cast exactly.
                    taps = taps.astype(np.float64)
                left = taps[:-1].reshape(gather.shape)
            first = offset == -low
            product = value if first else term
            np.multiply(left, row_weight, out=product)
            product *= weights[1]
            if not first:
                value += term
            del left
            if neighbors is None:
                right = plane[offset + column_step:][gather]
            else:
                # All left products are complete. Repair only the proven
                # discontinuities in this private channel copy.
                taps[1:][jumps] = plane[offset + column_step:][missing]
                right = taps[1:].reshape(gather.shape)
                del taps
            np.multiply(right, row_weight, out=term)
            term *= weights[3]
            if first:
                value += term
            else:
                np.add(value, term, out=output[..., channel], casting="unsafe")
            del right


def _interior_rgb_columns(
    coordinates: np.ndarray,
    shape: tuple[int, int],
) -> tuple[int, int]:
    """Find the columns with four authorized taps in every row of this block."""
    width = coordinates.shape[2]
    start, stop = 0, width
    for plane, size in zip(coordinates, shape, strict=True):
        limit = size - 1
        # The actual first and last rows bound each column by monotonicity.
        for row in (plane[0], plane[-1]):
            first, last = row[start], row[stop - 1]
            if not math.isfinite(first) or not math.isfinite(last):
                return 0, 0
            if 0.0 <= min(first, last) and max(first, last) < limit:
                continue
            if first <= last:
                start = bisect_left(row, 0.0, start, stop)
                stop = bisect_left(row, limit, start, stop)
            else:
                reverse = row[::-1]
                left = bisect_left(reverse, 0.0, width - stop, width - start)
                right = bisect_left(reverse, limit, left, width - start)
                start, stop = width - right, width - left
            if start == stop:
                return 0, 0
    return start, stop


def sample_affine_roi(
    arr: np.ndarray,
    transform: AffineCoordinateTransform,
    box: Box,
    *,
    sampling_authority_box: Box,
) -> np.ndarray:
    """Sample one half-open output ROI through the supplied affine transform."""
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
        return np.ascontiguousarray(
            arr[box.top : box.bottom, box.left : box.right]
        )
    # Keep SciPy out of the exact-slice path.  Review-only sources never reach
    # affine sampling, and an identity crop should not pay for ndimage import.
    from scipy.ndimage import map_coordinates

    output_shape = (box.height, box.width) + tuple(arr.shape[2:])
    background_value = AFFINE_BACKGROUND_VALUE
    # Every channel of every output row is filled below.  Initializing the
    # complete crop first only adds one full-memory write before sampling.
    output = np.empty(output_shape, dtype=arr.dtype)
    inverse = transform.inverse_matrix
    authority = arr[
        sampling_authority_box.top : sampling_authority_box.bottom,
        sampling_authority_box.left : sampling_authority_box.right,
    ]
    expanded_x = np.arange(
        box.left,
        box.right,
        dtype=np.float64,
    )[None, :]
    # A smaller arange chunk has the same coordinates only while integer row
    # origins are exactly representable.  Retain the original arange blocks
    # for unusually large legal output domains as well as unsupported strides.
    flat_rgb = _flat_spatial_rgb(arr) if box.bottom <= 2**53 else None
    chunk_rows = AFFINE_ROW_CHUNK_SIZE
    horizontal_terms = None
    if flat_rgb is not None:
        # Stay within the former two float64 coordinate planes plus one value
        # plane.  Tiny ROIs without room for one kernel row keep that path.
        scratch_bytes_per_column = 24 * min(AFFINE_ROW_CHUNK_SIZE, box.height)
        kernel_rows = min(
            _AFFINE_RGB_ROW_CHUNK_SIZE,
            # Prefer cache-sized row blocks on wide crops. The former scratch
            # limit below still applies, even when one row exceeds the target.
            max(1, _AFFINE_RGB_BLOCK_BYTES // (box.width * _AFFINE_RGB_SCRATCH_BYTES_PER_PIXEL)),
            scratch_bytes_per_column // _AFFINE_RGB_SCRATCH_BYTES_PER_PIXEL,
        )
        if kernel_rows:
            chunk_rows = kernel_rows
            # The horizontal factor is constant throughout the ROI. Keep two
            # float64 rows so each coordinate plane needs only one initial write.
            horizontal_bytes_per_column = 2 * np.dtype("float64").itemsize
            if (kernel_rows * _AFFINE_RGB_SCRATCH_BYTES_PER_PIXEL + horizontal_bytes_per_column
                    <= scratch_bytes_per_column):
                horizontal_terms = np.empty((2, 1, box.width), dtype=np.float64)
                np.multiply(expanded_x, inverse[1][0], out=horizontal_terms[0])
                np.multiply(expanded_x, inverse[0][0], out=horizontal_terms[1])
                expanded_x = None
        else:
            flat_rgb = None
    maximum_chunk_rows = min(chunk_rows, box.height)
    coordinates = np.empty(
        (2, maximum_chunk_rows, box.width),
        dtype=np.float64,
    )
    value = np.empty((maximum_chunk_rows, box.width), dtype=np.float64)
    weights = indices = None
    if flat_rgb is not None:
        weights = np.empty((4, maximum_chunk_rows, box.width), dtype=np.float64)
        indices = np.empty((2, maximum_chunk_rows, box.width), dtype=np.intp)
        planes, row_step, column_step, origin = flat_rgb
        origin += (
            sampling_authority_box.top * row_step
            + sampling_authority_box.left * column_step
        )
    for output_row in range(0, box.height, chunk_rows):
        row_end = min(box.height, output_row + chunk_rows)
        row_count = row_end - output_row
        expanded_y = np.arange(
            box.top + output_row,
            box.top + row_end,
            dtype=np.float64,
        )[:, None]
        chunk_coordinates = coordinates[:, :row_count]
        if horizontal_terms is None:
            np.multiply(expanded_x, inverse[1][0], out=chunk_coordinates[0])
            chunk_coordinates[0] += inverse[1][1] * expanded_y
            np.multiply(expanded_x, inverse[0][0], out=chunk_coordinates[1])
            chunk_coordinates[1] += inverse[0][1] * expanded_y
        else:
            np.add(horizontal_terms[0], inverse[1][1] * expanded_y, out=chunk_coordinates[0])
            np.add(horizontal_terms[1], inverse[0][1] * expanded_y, out=chunk_coordinates[1])
        chunk_coordinates[0] += inverse[1][2]
        if sampling_authority_box.top:
            chunk_coordinates[0] -= sampling_authority_box.top
        chunk_coordinates[1] += inverse[0][2]
        if sampling_authority_box.left:
            chunk_coordinates[1] -= sampling_authority_box.left
        chunk_value = value[:row_count]
        chunk_output = output[output_row:row_end]
        start, stop = 0, 0
        if flat_rgb is not None:
            start, stop = _interior_rgb_columns(chunk_coordinates, authority.shape[:2])
        if start > 0 or stop < box.width:
            # Freeze the original block mode before the shared kernel reuses
            # coordinate storage. Partial taps require grid-constant mode.
            interior = all(
                0.0 <= plane[row, column] <= size - 1
                for plane, size in zip(chunk_coordinates, authority.shape[:2], strict=True)
                for row in (0, -1) for column in (0, -1)
            )
            for left, right in ((0, start), (stop, box.width)):
                if left == right:
                    continue
                columns = slice(left, right)
                border_width = right - left
                border_value = chunk_value.reshape(-1)[:row_count * border_width]
                border_value = border_value.reshape(row_count, border_width)
                for channel in range(arr.shape[2]):
                    map_coordinates(
                        authority[..., channel],
                        chunk_coordinates[:, :, columns],
                        order=1,
                        mode="constant" if interior else "grid-constant",
                        cval=float(background_value),
                        prefilter=False,
                        output=border_value,
                    )
                    # Order-1 weights retain the uint16 range. Assignment
                    # preserves truncation without a second value buffer.
                    chunk_output[:, columns, channel] = border_value
        if start < stop:
            columns = slice(start, stop)
            # The border is complete. Pack the interior scratch into flat
            # prefixes even when its coordinate and output rows have padding.
            width = stop - start
            count = row_count * width
            _sample_interior_rgb(
                planes,
                row_step,
                column_step,
                origin,
                chunk_coordinates[:, :, columns],
                weights.reshape(-1)[:4 * count].reshape(4, row_count, width),
                indices.reshape(-1)[:2 * count].reshape(2, row_count, width),
                chunk_value.reshape(-1)[:count].reshape(row_count, width),
                chunk_output[:, columns],
            )
    return output
