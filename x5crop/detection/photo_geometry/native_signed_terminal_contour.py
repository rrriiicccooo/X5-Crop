"""Track the original signed material exit along a source terminal."""

import numpy as np
from scipy.ndimage import label, maximum_filter1d

from ...domain import FiniteInterval
from .native_exterior_contrast import outward_stock_contact_tests


def observe_terminal_contour(original_rgb, first, *, increasing, original_rays, kernels):
    """Retain one connected family of actual outward-facing gradient responses."""
    if (original_rgb.dtype != np.uint16 or original_rgb.ndim != 3 or original_rgb.shape[2] != 3
            or not original_rays):
        return None
    positions = tuple(ray.trace_px for ray in original_rays)
    if (not 0 <= positions[0] < positions[-1] < original_rgb.shape[1]
            or tuple(sorted(set(positions))) != positions):
        return None
    local, broad, gap = kernels
    if not 0 < gap < local < broad:
        return None
    length = len(original_rgb)
    trace_count = original_rgb.shape[1]
    signed = np.zeros((length, trace_count), dtype=bool)
    outward = original_rgb if increasing else original_rgb[::-1]
    for start in range(0, trace_count, 32):
        stop = min(start + 32, trace_count)
        cuts, support = outward_stock_contact_tests(outward[:, start:stop], local, broad, gap)
        row = cuts if increasing else length - cuts
        signed[row, start:stop] = support
    expanded = maximum_filter1d(signed, size=2 * gap + 1, axis=0, mode="constant")
    families, _ = label(expanded, structure=np.ones((3, 3), dtype=bool))
    coordinates = first + np.arange(length) - .5
    roots = []
    for ray in original_rays:
        native = ray.position_px
        matched = signed[:, ray.trace_px] & (coordinates >= native.minimum) & (coordinates <= native.maximum)
        roots.append(set(families[matched, ray.trace_px]) - {0})
    common = set.intersection(*roots)
    if len(common) != 1:
        return None
    selected = signed & (families == common.pop())
    if not selected[:, positions[0]:positions[-1]+1].any(axis=0).all():
        return None
    observed = []
    for trace in positions:
        actual = coordinates[selected[:, trace]]
        observed.append((trace, FiniteInterval(float(actual[0]), float(actual[-1]))))
    return tuple(observed), selected
