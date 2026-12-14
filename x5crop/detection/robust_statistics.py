"""Shared robust-statistics primitives with explicit measurement units."""

from __future__ import annotations

import math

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
_REGISTERED_DIFFERENCE_BIN_COUNT = 512
_REGISTERED_DIFFERENCE_BINS_PER_CODE = 32
_REGISTERED_DIFFERENCE_LAST_BIN = (
    (_REGISTERED_DIFFERENCE_BIN_COUNT - 1) / _REGISTERED_DIFFERENCE_BINS_PER_CODE
)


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
    # Row responses can be column-contiguous views. Partition one private
    # row-contiguous buffer, then reuse it for deviations and the final result.
    # Neither partition changes the caller's measurements or normalization
    # domain, and no extra median copy remains live beside this workspace.
    result = np.array(numeric, dtype=np.float64, copy=True, order="C")
    use_buckets = registered_differences and numeric.shape[1] >= UINT8_MAD_HISTOGRAM_MINIMUM_COLUMNS
    if use_buckets:
        center = _registered_difference_row_medians(result)
    else:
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


def _registered_difference_row_medians(values, *, pinned=None):
    """Use every value to locate the middle ranks, then select original floats."""
    _, columns = values.shape
    lower_rank, upper_rank = (columns - 1) // 2, columns // 2
    medians = np.zeros(values.shape[0], dtype=np.float64)
    rows = range(len(values)) if pinned is None else np.flatnonzero(~pinned)
    for index in rows:
        row = values[index]
        # Saturating indices are monotone. Select the actual float64 ranks
        # within the chosen bucket, including either saturated tail.
        workspace = np.empty(columns, dtype=np.float64)
        np.clip(row, 0.0, _REGISTERED_DIFFERENCE_LAST_BIN, out=workspace)
        np.multiply(workspace, _REGISTERED_DIFFERENCE_BINS_PER_CODE, out=workspace)
        indices = workspace.astype(np.intp)
        del workspace
        counts = np.bincount(indices, minlength=_REGISTERED_DIFFERENCE_BIN_COUNT)
        np.cumsum(counts, out=counts)
        first, last = np.searchsorted(counts, (lower_rank, upper_rank), side="right")
        if first != last:
            medians[index] = np.median(row, overwrite_input=True)
        else:
            prior = int(counts[first - 1]) if first else 0
            lower, upper = lower_rank - prior, upper_rank - prior
            selected = row[indices == first]
            selected.partition((lower, upper))
            medians[index] = np.mean(selected[lower:upper + 1])
            del selected
        del indices, counts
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
        counts = np.bincount(row, minlength=256)
        middle = np.searchsorted(np.cumsum(counts), ranks, side='right')
        doubled_center = int(middle[0])+int(middle[1])
        center[index] = doubled_center/2.0
        distances = np.abs(doubled_codes-doubled_center)
        deviations = np.zeros(511, dtype=np.int64)
        np.add.at(deviations, distances, counts)
        middle = np.searchsorted(np.cumsum(deviations), ranks, side='right')
        mad[index] = (int(middle[0])+int(middle[1]))/4.0
        del counts, distances, deviations, middle
    scale = np.maximum(minimum_scale, NORMAL_MAD_SCALE*mad)
    valid = scale > np.finfo(np.float64).eps
    result = np.array(values, dtype=np.float64, copy=True, order='C')
    np.subtract(result, center[:, None], out=result)
    if valid.all():
        np.divide(result, scale[:, None], out=result)
    else:
        result[~valid] = 0.0
        np.divide(result, scale[:, None], out=result, where=valid[:, None])
    np.maximum(result, 0.0, out=result)
    return result
