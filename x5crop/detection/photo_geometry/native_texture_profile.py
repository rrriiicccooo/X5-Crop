"""Exact reusable profiles for native RGB texture measurements.

The profile is a local numerical fact only.  It does not retain its input or
make any measurement, placement, or output decision.
"""

from __future__ import annotations

import numpy as np

from ...image.gray import BaseGrayParameters, _luma_u16


_NATIVE_GRAY = BaseGrayParameters()


def _positive_dimension(name: str, value: object) -> int:
    """Return a Python integer after validating a positive dimension."""
    if isinstance(value, (bool, np.bool_)) or not isinstance(value, (int, np.integer)):
        raise ValueError(f"{name} must be a positive integer")
    value = int(value)
    if value <= 0:
        raise ValueError(f"{name} must be a positive integer")
    return value


def _texture_profile_from_luma(luma: np.ndarray) -> np.ndarray:
    """Apply the registered two-axis profile formula to an existing luma plane.

    Keeping this operation sequence in one owner is important: the raw path
    in ``native_texture_profile`` and the paired coherent path must produce
    identical raw float64 bytes.  The luma input is read only.
    """
    if (
        not isinstance(luma, np.ndarray)
        or luma.dtype != np.dtype(np.float32)
        or luma.ndim != 2
        or luma.shape[0] < 2
        or luma.shape[1] < 2
    ):
        raise ValueError(
            "native texture luma profile requires float32 [axis, trace] "
            "with both dimensions >= 2"
        )
    # Each difference plane is private. Keep float32 subtraction and the
    # original float64 add reduction followed by division by the row width.
    differences = np.subtract(luma[:, 1:], luma[:, :-1])
    np.abs(differences, out=differences)
    longitudinal = np.add.reduce(differences, axis=1, dtype=np.float64)
    longitudinal /= differences.shape[1]
    del differences
    differences = np.subtract(luma[1:], luma[:-1])
    np.abs(differences, out=differences)
    cross = np.add.reduce(differences, axis=1, dtype=np.float64)
    cross /= differences.shape[1]
    return 0.5 * (longitudinal[:-1] + longitudinal[1:]) + cross


def native_texture_profile(rgb_axis_trace: np.ndarray) -> np.ndarray:
    """Return the exact native16 Rec.709 two-axis texture profile.

    ``rgb_axis_trace`` is interpreted as ``[axis, trace, RGB]``.  The input is
    read only from this function's perspective; the returned ``float64`` array
    is newly allocated and contains one value for each adjacent axis pair.
    """
    if (
        not isinstance(rgb_axis_trace, np.ndarray)
        or rgb_axis_trace.dtype != np.dtype(np.uint16)
        or rgb_axis_trace.ndim != 3
        or rgb_axis_trace.shape[2] != 3
        or rgb_axis_trace.shape[0] < 2
        or rgb_axis_trace.shape[1] < 2
    ):
        raise ValueError("native texture profile requires uint16 RGB[axis, trace, 3] with both dimensions >= 2")

    luma = np.empty(rgb_axis_trace.shape[:2], dtype=np.float32)
    scratch = np.empty_like(luma)
    _luma_u16(rgb_axis_trace, luma, scratch, _NATIVE_GRAY)
    return _texture_profile_from_luma(luma)


def profile_value_visits(height: int, width: int) -> int:
    """Return the conservative value-visit bound for one profile call."""
    height = _positive_dimension("profile height", height)
    width = _positive_dimension("profile width", width)
    return 3 * height * width + 4 * (height * (width - 1) + (height - 1) * width) + 8 * height


def profile_peak_bytes(height: int, width: int) -> int:
    """Return the conservative temporary-byte bound for one profile call."""
    height = _positive_dimension("profile height", height)
    width = _positive_dimension("profile width", width)
    return 32 * height * width + 64 * height


__all__ = ("native_texture_profile", "profile_value_visits", "profile_peak_bytes")
