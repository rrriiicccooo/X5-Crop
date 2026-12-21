"""Shared robust-statistics primitives with explicit measurement units."""

from __future__ import annotations

import math

import cv2
import numpy as np


# Consistency factor that maps Gaussian MAD to standard deviation.  This is a
# statistical identity, not a film-format or sample calibration.
NORMAL_MAD_SCALE = 1.4826

# Registered grayscale measurement is normalized to uint8 before this layer;
# one code value is therefore the smallest meaningful non-zero noise scale.
REGISTERED_UINT8_QUANTIZATION_STEP = 1.0

# Eight complete code alphabets cover the fixed histogram scratch within the
# existing four float64 median/MAD workspaces, even for a single row.
UINT8_MAD_HISTOGRAM_MINIMUM_COLUMNS = 8 * 256
_REGISTERED_DIFFERENCE_BIN_COUNT = 256
_REGISTERED_DIFFERENCE_BINS_PER_CODE = 16
_REGISTERED_DIFFERENCE_LAST_BIN = (
    (_REGISTERED_DIFFERENCE_BIN_COUNT - 1) / _REGISTERED_DIFFERENCE_BINS_PER_CODE
)


def twice_native_rgb_medians(cells: np.ndarray, *, area: bool = False) -> np.ndarray:
    """Exact doubled channel medians of uint16 RGB strips or rectangular cells."""
    axes = 2 if area else 1
    groups = cells.shape[:-axes-1]
    count = math.prod(cells.shape[-axes-1:-1])
    if cells.dtype != np.uint16 or cells.shape[-1] != 3 or count == 0:
        raise ValueError("native medians require nonempty uint16 RGB cells")
    # Move the channel before the sample axes before copying. A transposed
    # or reversed rectangle thus needs only one private contiguous array.
    channels = np.moveaxis(cells, -1, -axes-1)
    values = channels.copy(order="C").reshape(*groups, 3, count)
    left, right = (count - 1) // 2, count // 2
    if count <= 128:
        # Short unsigned rows can use the contiguous small-array sort.
        values.sort(axis=-1)
    else:
        values.partition(right if left == right else (left, right), axis=-1)
    result = np.add(values[..., left], values[..., right], dtype=np.uint32)
    return result.astype("<u4", copy=False)


def measurement_median(values: np.ndarray) -> float:
    """Median of small float64 fit vectors, retaining NumPy's other cases."""
    if (values.dtype == np.float64 and values.ndim == 1 and 0 < values.size <= 64):
        ordered = values.tolist()
        if all(map(math.isfinite, ordered)):
            ordered.sort()
            middle = len(ordered) // 2
            if len(ordered) % 2:
                return 0.0 + ordered[middle]
            total = ordered[middle - 1] + ordered[middle]
            if math.isfinite(total):
                return (0.0 + total) / 2.0
    return float(np.median(values))


def measurement_mad(values: np.ndarray) -> float:
    return measurement_median(np.abs(values - measurement_median(values)))


def positive_mad_z(
    values: np.ndarray,
    *,
    active_only: bool = False,
    minimum_scale: float = 0.0,
) -> np.ndarray:
    """Return the positive robust z-score in the caller's measurement units."""

    if not math.isfinite(minimum_scale) or minimum_scale < 0.0:
        raise ValueError("robust minimum scale must be finite and non-negative")
    numeric = values.astype(np.float64, copy=False)
    if numeric.size == 0:
        return numeric
    sample = numeric[np.isfinite(numeric)]
    if active_only:
        sample = sample[sample > np.finfo(np.float32).eps]
    if not sample.size:
        return np.zeros_like(numeric, dtype=np.float64)
    center = float(np.median(sample))
    mad = float(np.median(np.abs(sample - center)))
    scale = max(minimum_scale, NORMAL_MAD_SCALE * mad)
    if scale <= np.finfo(np.float64).eps:
        return np.zeros_like(numeric, dtype=np.float64)
    result = (numeric - center) / scale
    np.maximum(result, 0.0, out=result)
    result[~np.isfinite(result)] = 0.0
    return result


def positive_mad_z_rows(
    values: np.ndarray,
    *,
    minimum_scale: float = 0.0,
    registered_differences: bool = False,
) -> np.ndarray:
    """Return one positive robust z-score normalization per matrix row.

    ``values`` must contain finite measurements.  The registered transition
    owner supplies finite float64 measurements; non-finite input is
    rejected rather than changing the finite-sample denominator.  Keeping the
    row reduction vectorized makes a batch of native traces avoid a Python call
    per trace while using the same median/MAD constants as
    :func:`positive_mad_z`.

    Registered tone and texture differences may use bounded rank buckets.
    The selected middle values still come from the original float64 row.
    """

    if not math.isfinite(minimum_scale) or minimum_scale < 0.0:
        raise ValueError("robust minimum scale must be finite and non-negative")
    if values.ndim != 2:
        raise ValueError("row robust normalization requires a two-dimensional array")
    numeric = values.astype(np.float64, copy=False)
    if not np.all(np.isfinite(numeric)):
        raise ValueError("row robust normalization requires finite values")
    if numeric.shape[1] == 0:
        return numeric
    use_buckets = registered_differences and numeric.shape[1] >= UINT8_MAD_HISTOGRAM_MINIMUM_COLUMNS
    if use_buckets:
        # Read source ranks directly. Only the selected values need to be
        # copied, leaving the one full workspace for deviations and scores.
        center = _registered_difference_row_medians(numeric)
        result = np.empty(numeric.shape, dtype=np.float64)
    else:
        result = np.array(numeric, dtype=np.float64, copy=True, order="C")
        center = np.median(result, axis=1, overwrite_input=True)
    np.subtract(numeric, center[:, None], out=result)
    np.abs(result, out=result)
    if use_buckets:
        threshold = minimum_scale / NORMAL_MAD_SCALE
        if threshold * NORMAL_MAD_SCALE > minimum_scale:
            threshold = math.nextafter(threshold, 0.0)
        # A strict majority bounds both middle ranks. Limit the shortcut to
        # values whose two-term mean cannot overflow in the original median.
        pinned = (np.count_nonzero(result <= threshold, axis=1) > result.shape[1] // 2
                  if threshold <= np.finfo(np.float64).max / 2.0 else None)
        mad = _registered_difference_row_medians(result, pinned=pinned)
    else:
        mad = np.median(result, axis=1, overwrite_input=True)
    scale = np.maximum(minimum_scale, NORMAL_MAD_SCALE * mad)
    valid = scale > np.finfo(np.float64).eps
    np.subtract(numeric, center[:, None], out=result)
    if valid.all():
        np.divide(result, scale[:, None], out=result)
    else:
        result[~valid] = 0.0
        np.divide(result, scale[:, None], out=result, where=valid[:, None])
    np.maximum(result, 0.0, out=result)
    return result


def _byte_histogram(row: np.ndarray) -> np.ndarray:
    # Float32 counts and all partial sums are exact through 2**24. Preserve
    # integer counting beyond that limit and for noncontiguous byte rows.
    if row.size <= 2**24 and row.flags.c_contiguous:
        return cv2.calcHist([row], [0], None, [256], [0, 256]).ravel()
    return np.bincount(row, minlength=256)


def _registered_difference_row_medians(values, *, pinned=None):
    """Use every value to locate the middle ranks, then select original floats."""
    _, columns = values.shape
    lower_rank, upper_rank = (columns - 1) // 2, columns // 2
    ranks = np.array((lower_rank, upper_rank), dtype=np.intp)
    medians = np.zeros(values.shape[0], dtype=np.float64)
    rows = range(len(values)) if pinned is None else np.flatnonzero(~pinned)
    indices = np.empty(columns, dtype=np.uint8)
    for index in rows:
        row = values[index]
        # These monotone byte buckets only locate ranks. Even a saturated
        # tail is partitioned in the original float64 coordinates.
        if columns <= 2**24 and row.min() >= 0.0 and row.max() <= 255.0:
            # Floor in the original precision. Every remaining integer
            # (0..4080) is exact even on a single-precision saturating path.
            workspace = row * _REGISTERED_DIFFERENCE_BINS_PER_CODE
            np.floor(workspace, out=workspace)
            cv2.convertScaleAbs(workspace, dst=indices.reshape(-1, 1))
        else:
            workspace = np.clip(row, 0.0, _REGISTERED_DIFFERENCE_LAST_BIN)
            np.multiply(workspace, _REGISTERED_DIFFERENCE_BINS_PER_CODE, out=indices, casting="unsafe")
        del workspace
        counts = _byte_histogram(indices)
        counts.cumsum(out=counts)
        first, last = counts.searchsorted(ranks, side="right")
        if first != last:
            selected = row.copy()
            lower, upper = lower_rank, upper_rank
        else:
            if first == 0 and np.count_nonzero(row) <= lower_rank:
                continue
            prior = int(counts[first - 1]) if first else 0
            lower, upper = lower_rank - prior, upper_rank - prior
            selected = row[(indices == first).nonzero()[0]]
        selected.partition((lower, upper))
        medians[index] = (selected[lower] if lower == upper else (selected[lower] + selected[upper]) * .5)
        del selected
    return medians


def positive_mad_z_uint8_rows(values: np.ndarray, *, minimum_scale: float = 0.0) -> np.ndarray:
    """Exactly normalize complete uint8 rows using their 256-code inventory.

    Registered uint8 gradients are absolute differences of integer samples.
    Histograms retain both middle ranks; doubled distances retain half-code
    medians and quarter-code MADs exactly. No signal, coordinate or tail is
    omitted. Short domains use the original row owner to keep fixed scratch
    inside the same reservation.
    """
    if values.ndim != 2 or values.dtype != np.uint8:
        raise ValueError('integer row normalization requires canonical uint8 measurements')
    if not math.isfinite(minimum_scale) or minimum_scale < 0.0:
        raise ValueError('robust minimum scale must be finite and non-negative')
    columns = values.shape[1]
    if columns < UINT8_MAD_HISTOGRAM_MINIMUM_COLUMNS:
        return positive_mad_z_rows(values, minimum_scale=minimum_scale)
    ranks = np.array(((columns-1)//2, columns//2), dtype=np.intp)
    doubled_codes = 2*np.arange(256, dtype=np.intp)
    center = np.empty(values.shape[0], dtype=np.float64)
    mad = np.empty_like(center)
    for index, row in enumerate(values):
        counts = _byte_histogram(row)
        middle = counts.cumsum().searchsorted(ranks, side='right')
        doubled_center = int(middle[0])+int(middle[1])
        center[index] = doubled_center/2.0
        distances = np.abs(doubled_codes-doubled_center)
        if columns <= 2**24:
            deviations = np.bincount(distances, weights=counts, minlength=511)
        else:
            deviations = np.zeros(511, dtype=np.int64)
            np.add.at(deviations, distances, counts)
        middle = deviations.cumsum().searchsorted(ranks, side='right')
        mad[index] = (int(middle[0])+int(middle[1]))/4.0
        del counts, distances, deviations, middle
    scale = np.maximum(minimum_scale, NORMAL_MAD_SCALE*mad)
    valid = scale > np.finfo(np.float64).eps
    result = np.empty(values.shape, dtype=np.float64)
    np.subtract(values, center[:, None], out=result)
    if valid.all():
        np.divide(result, scale[:, None], out=result)
    else:
        result[~valid] = 0.0
        np.divide(result, scale[:, None], out=result, where=valid[:, None])
    np.maximum(result, 0.0, out=result)
    return result
