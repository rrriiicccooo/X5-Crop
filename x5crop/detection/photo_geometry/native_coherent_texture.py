"""Exact paired raw/coherent native RGB texture profiles.

The paired kernel is an audit-ready numerical helper.  It has no role,
placement, candidate, or output authority and retains no caller-owned input.
It converts the source RGB rectangle to the registered native Rec.709 luma
once, returns the original raw profile, and optionally returns a valid-only
``K``-pixel coherent profile.  The coherent path uses fixed-point integer
window sums so an identical kernel has identical results regardless of tile
start or grouping.
"""

from __future__ import annotations

import math

import numpy as np

from ...image.gray import _luma_u16
from .native_texture_profile import (
    _NATIVE_GRAY,
    _positive_dimension,
    _texture_profile_from_luma,
    profile_peak_bytes,
    profile_value_visits,
)


FIXED_FRACTION_BITS = 27
MIN_GRID_ALIGNED_FLOAT32_LUMA = 2.0 ** (23 - FIXED_FRACTION_BITS)
MAX_FIXED = (1 << 16) * (1 << FIXED_FRACTION_BITS)
"""Largest fixed-point luma value allowed by the registered uint16 domain."""

COHERENT_AREA_BOUND = ((1 << 63) - 1) // MAX_FIXED
"""Largest prefix area whose int64 sum cannot overflow."""

class CoherentTextureDomainExceeded(OverflowError):
    """The exact int64 prefix-sum domain is too large for this kernel."""


def _positive_gap(value: object) -> int:
    if isinstance(value, (bool, np.bool_)) or not isinstance(value, (int, np.integer)):
        raise ValueError("gap_px must be a positive integer")
    value = int(value)
    if value <= 0:
        raise ValueError("gap_px must be a positive integer")
    return value


def _validate_rgb(rgb_axis_trace: np.ndarray) -> tuple[int, int]:
    if (
        not isinstance(rgb_axis_trace, np.ndarray)
        or rgb_axis_trace.dtype != np.dtype(np.uint16)
        or rgb_axis_trace.ndim != 3
        or rgb_axis_trace.shape[2] != 3
        or rgb_axis_trace.shape[0] < 2
        or rgb_axis_trace.shape[1] < 2
    ):
        raise ValueError(
            "paired native texture profile requires uint16 RGB[axis, trace, 3] "
            "with both dimensions >= 2"
        )
    return int(rgb_axis_trace.shape[0]), int(rgb_axis_trace.shape[1])


def _validated_geometry(height: int, trace_width: int, gap_px: int) -> tuple[int, int, int, int, int]:
    height = _positive_dimension("profile height", height)
    trace_width = _positive_dimension("profile trace width", trace_width)
    gap_px = _positive_gap(gap_px)
    kernel = 2 * gap_px + 1
    coherent_height = height - kernel + 1
    coherent_trace_width = trace_width - kernel + 1
    return height, trace_width, gap_px, coherent_height, coherent_trace_width


def _coherent_geometry_supported(height: int, trace_width: int, kernel: int) -> bool:
    # A final two-axis profile needs at least two valid mean rows and columns;
    # H<=K or T<=K therefore returns an unavailable coherent result.
    return height > kernel and trace_width > kernel


def _check_integer_prefix_domain(height: int, trace_width: int, kernel: int) -> None:
    if trace_width > COHERENT_AREA_BOUND:
        raise CoherentTextureDomainExceeded(
            "coherent trace prefix exceeds exact int64 domain: "
            f"trace_width={trace_width} area_bound={COHERENT_AREA_BOUND}"
        )
    if height * kernel > COHERENT_AREA_BOUND:
        raise CoherentTextureDomainExceeded(
            "coherent axis prefix exceeds exact int64 domain: "
            f"height={height} kernel={kernel} product={height * kernel} "
            f"area_bound={COHERENT_AREA_BOUND}"
        )


def coherent_profile_domain_supported(height: int, trace_width: int, gap_px: int) -> bool:
    """Return whether a coherent profile has a valid exact integer domain.

    Geometry without at least two valid mean rows and columns returns ``False``
    and is intentionally not an error.  A geometry that would be measured but
    exceeds the fixed-point int64 prefix domain raises
    :class:`CoherentTextureDomainExceeded` before any allocation.
    """
    height, trace_width, gap_px, _, _ = _validated_geometry(height, trace_width, gap_px)
    kernel = 2 * gap_px + 1
    if not _coherent_geometry_supported(height, trace_width, kernel):
        return False
    _check_integer_prefix_domain(height, trace_width, kernel)
    return True


def coherent_profile_max_tile_height(trace_width: int, gap_px: int) -> int:
    """Return the largest height admitted by the second exact prefix bound.

    The trace width is checked against the first prefix bound.  The returned
    height is the derived ``COHERENT_AREA_BOUND // K``; callers still need to enforce
    valid geometry and may use smaller tiles for their own query windows.
    """
    trace_width = _positive_dimension("profile trace width", trace_width)
    gap_px = _positive_gap(gap_px)
    if trace_width > COHERENT_AREA_BOUND:
        raise CoherentTextureDomainExceeded(
            "coherent trace prefix exceeds exact int64 domain: "
            f"trace_width={trace_width} area_bound={COHERENT_AREA_BOUND}"
        )
    return COHERENT_AREA_BOUND // (2 * gap_px + 1)


def _luma_to_fixed(luma: np.ndarray) -> np.ndarray:
    """Convert native float32 luma to exact int64 units of 2**-27.

    Rec.709 native luma from the registered uint16 owner is non-negative and
    exactly representable at this scale. Range and precision are checked
    instead of silently rounding a changed input.
    """
    # At and above this lower bound the float32 ULP is a multiple of
    # 2**-27. The extrema then establish finiteness, range and alignment.
    if (luma.dtype == np.float32 and luma.min() >= MIN_GRID_ALIGNED_FLOAT32_LUMA
            and luma.max() <= 1 << 16):
        # The power of two is exact, and the checked exponent range rules
        # out overflow, underflow and a fractional fixed-point result.
        return np.multiply(luma, np.float32(1 << FIXED_FRACTION_BITS)).astype(np.int64)
    scaled = np.empty(luma.shape, dtype=np.float64)
    np.ldexp(luma, FIXED_FRACTION_BITS, out=scaled)
    minimum = float(scaled.min())
    maximum = float(scaled.max())
    # Both reductions propagate NaN. The two scalar checks therefore cover
    # every element without allocating and reducing a full finite mask.
    if not math.isfinite(minimum) or not math.isfinite(maximum):
        raise ValueError("native luma contains a non-finite value")
    if minimum < 0.0 or maximum > float(MAX_FIXED):
        raise CoherentTextureDomainExceeded(
            "native luma is outside the exact fixed uint16 domain"
        )
    # The cast is safe after the scalar range check. MAX_FIXED is 2**43,
    # below float64's exact integer limit, so mixed int64/float64 equality
    # verifies every scaled integer exactly. Scaling by 2**27 is exact;
    # equality here is equivalent to the former reverse-scale roundtrip.
    fixed = scaled.astype(np.int64)
    if not np.array_equal(fixed, scaled):
        raise ValueError("native luma is not exactly representable at 2**-27")
    return fixed


def _trace_window_sums(fixed: np.ndarray, kernel: int) -> np.ndarray:
    """Consume the owned fixed-point plane to form exact K-wide sums."""
    height, trace_width = fixed.shape
    output_width = trace_width - kernel + 1
    np.add.accumulate(fixed, axis=1, dtype=np.int64, out=fixed)
    windows = np.empty((height, output_width), dtype=np.int64)
    windows[:, 0] = fixed[:, kernel - 1]
    if output_width > 1:
        np.subtract(fixed[:, kernel:], fixed[:, :-kernel], out=windows[:, 1:])
    return windows


def _axis_window_sums(trace_windows: np.ndarray, kernel: int) -> np.ndarray:
    """Consume the owned trace sums to form exact K-high sums."""
    height, trace_width = trace_windows.shape
    output_height = height - kernel + 1
    np.add.accumulate(trace_windows, axis=0, dtype=np.int64, out=trace_windows)
    windows = np.empty((output_height, trace_width), dtype=np.int64)
    windows[0] = trace_windows[kernel - 1]
    if output_height > 1:
        np.subtract(trace_windows[kernel:], trace_windows[:-kernel], out=windows[1:])
    return windows


def _coherent_from_luma(luma: np.ndarray, gap_px: int) -> np.ndarray | None:
    height, trace_width = map(int, luma.shape)
    kernel = 2 * gap_px + 1
    if not _coherent_geometry_supported(height, trace_width, kernel):
        return None
    _check_integer_prefix_domain(height, trace_width, kernel)
    fixed = _luma_to_fixed(luma)
    del luma
    trace_windows = _trace_window_sums(fixed, kernel)
    del fixed
    numerators = _axis_window_sums(trace_windows, kernel)
    del trace_windows
    # Each numerator is exact int64.  This is the only conversion/division
    # before the float32 luma field consumed by the common profile helper.
    coherent_luma64 = numerators.astype(np.float64)
    del numerators
    np.divide(
        coherent_luma64,
        float((1 << FIXED_FRACTION_BITS) * kernel * kernel),
        out=coherent_luma64,
    )
    coherent_luma = coherent_luma64.astype(np.float32)
    del coherent_luma64
    return _texture_profile_from_luma(coherent_luma)


def paired_native_texture_profiles(
    rgb_axis_trace: np.ndarray,
    gap_px: int,
) -> tuple[np.ndarray, np.ndarray | None]:
    """Return the bit-exact raw profile and a fixed-K coherent profile.

    ``rgb_axis_trace`` is interpreted as ``[axis, trace, RGB]``.  The raw
    profile always has length ``H-1``.  If ``H<=K`` or ``T<=K`` the coherent
    result is ``None``; otherwise it has length ``H-K``.  Only valid windows
    are used and no edge pixels are synthesized.
    """
    height, trace_width = _validate_rgb(rgb_axis_trace)
    _, _, gap_px, coherent_height, coherent_trace_width = _validated_geometry(
        height, trace_width, gap_px
    )
    kernel = 2 * gap_px + 1
    if _coherent_geometry_supported(height, trace_width, kernel):
        _check_integer_prefix_domain(height, trace_width, kernel)
    # The geometry/domain checks above deliberately precede allocation and
    # numerical work, allowing planners to reject an over-cap tile cheaply.
    luma = np.empty((height, trace_width), dtype=np.float32)
    scratch = np.empty_like(luma)
    _luma_u16(rgb_axis_trace, luma, scratch, _NATIVE_GRAY)
    raw = _texture_profile_from_luma(luma)
    # Scratch is needed only by _luma_u16; do not retain it during fixed-point
    # conversion or integer prefix work.
    del scratch
    if not _coherent_geometry_supported(height, trace_width, kernel):
        del luma
        return raw, None
    coherent = _coherent_from_luma(luma, gap_px)
    del luma
    # A supported geometry cannot return None; keep the explicit check so a
    # future change cannot silently turn a measured domain into an empty one.
    if coherent is None or coherent.shape != (coherent_height - 1,):
        raise RuntimeError("coherent profile lost its registered valid domain")
    return raw, coherent


def _coherent_value_terms(height: int, trace_width: int, gap_px: int) -> dict[str, int]:
    height, trace_width, gap_px, coherent_height, coherent_trace_width = _validated_geometry(
        height, trace_width, gap_px
    )
    kernel = 2 * gap_px + 1
    if not _coherent_geometry_supported(height, trace_width, kernel):
        return {
            "fixed_conversion_and_validation": 0,
            "trace_cumulative_and_window_difference": 0,
            "axis_cumulative_and_window_difference": 0,
            "float64_division_and_float32_cast": 0,
            "final_two_axis_profile": 0,
            "total": 0,
        }
    _check_integer_prefix_domain(height, trace_width, kernel)
    # Charge the original 17-visit allowance for fixed conversion, including
    # windows whose extrema establish exact float32 alignment.
    fixed_conversion = 17 * height * trace_width
    trace_window_width = coherent_trace_width
    trace_cumulative = 2 * height * trace_width
    trace_difference = 5 * height * trace_window_width
    axis_cumulative = 2 * height * trace_window_width
    axis_difference = 5 * (coherent_height) * trace_window_width
    division_cast = 6 * (coherent_height * trace_window_width)
    final_profile = profile_value_visits(coherent_height, trace_window_width)
    terms = {
        "fixed_conversion_and_validation": fixed_conversion,
        "trace_cumulative_and_window_difference": trace_cumulative + trace_difference,
        "axis_cumulative_and_window_difference": axis_cumulative + axis_difference,
        "float64_division_and_float32_cast": division_cast,
        "final_two_axis_profile": final_profile,
    }
    terms["total"] = sum(terms.values())
    return terms


def coherent_profile_value_visits(height: int, trace_width: int, gap_px: int) -> int:
    """Return the coherent branch's complete fixed/cumsum/profile visit bound."""
    return _coherent_value_terms(height, trace_width, gap_px)["total"]


def paired_profile_value_visits(height: int, trace_width: int, gap_px: int) -> int:
    """Return one shared-luma raw+coherent visit bound."""
    height, trace_width, gap_px, _, _ = _validated_geometry(height, trace_width, gap_px)
    return profile_value_visits(height, trace_width) + coherent_profile_value_visits(
        height, trace_width, gap_px
    )


def _coherent_peak_components(
    height: int,
    trace_width: int,
    gap_px: int,
    *,
    retain_raw_output: bool,
) -> dict[str, int]:
    height, trace_width, gap_px, coherent_height, coherent_trace_width = _validated_geometry(
        height, trace_width, gap_px
    )
    kernel = 2 * gap_px + 1
    if not _coherent_geometry_supported(height, trace_width, kernel):
        return {"unsupported": 0, "total": 0}
    _check_integer_prefix_domain(height, trace_width, kernel)
    raw_output = 8 * (height - 1) if retain_raw_output else 0
    luma = 4 * height * trace_width
    comparison_mask = height * trace_width
    fixed = 8 * height * trace_width
    scaled = 8 * height * trace_width
    trace_windows = 8 * height * coherent_trace_width
    axis_prefix = 8 * height * coherent_trace_width
    numerators = 8 * coherent_height * coherent_trace_width
    coherent_float64 = 8 * coherent_height * coherent_trace_width
    coherent_luma = 4 * coherent_height * coherent_trace_width
    # Scratch has been released before the coherent branch.  The profile
    # helper bound includes its own difference arrays and returned profile.
    components = {
        "fixed_conversion": raw_output + luma + scaled + fixed + comparison_mask,
        "trace_cumulative_and_windows": raw_output + luma + fixed + 8 * height * trace_width + trace_windows,
        "axis_cumulative_and_windows": raw_output + luma + trace_windows + axis_prefix + numerators,
        "division_and_float32_luma": raw_output + luma + numerators + coherent_float64 + coherent_luma,
        "final_two_axis_profile": raw_output + luma + coherent_luma + profile_peak_bytes(
            coherent_height, coherent_trace_width
        ),
    }
    components["total"] = max(components.values())
    return components


def coherent_profile_peak_bytes(height: int, trace_width: int, gap_px: int) -> int:
    """Return coherent peak temporary bytes, including input luma and output."""
    return _coherent_peak_components(
        height, trace_width, gap_px, retain_raw_output=False
    )["total"]


def paired_profile_peak_bytes(height: int, trace_width: int, gap_px: int) -> int:
    """Return paired peak bytes, retaining raw output while coherent work runs."""
    height, trace_width, gap_px, _, _ = _validated_geometry(height, trace_width, gap_px)
    coherent_components = _coherent_peak_components(
        height, trace_width, gap_px, retain_raw_output=True
    )
    if not coherent_components["total"]:
        return profile_peak_bytes(height, trace_width)
    return max(profile_peak_bytes(height, trace_width), coherent_components["total"])


__all__ = (
    "COHERENT_AREA_BOUND",
    "CoherentTextureDomainExceeded",
    "FIXED_FRACTION_BITS",
    "MAX_FIXED",
    "coherent_profile_domain_supported",
    "coherent_profile_max_tile_height",
    "coherent_profile_peak_bytes",
    "coherent_profile_value_visits",
    "paired_native_texture_profiles",
    "paired_profile_peak_bytes",
    "paired_profile_value_visits",
)
