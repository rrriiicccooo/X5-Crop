"""Find signed contacts with the complete original TIFF exterior along a ray."""

import numpy as np
from scipy.ndimage import maximum_filter1d

from .model import NATIVE_CODE


def literal_return_limit(pixels, end, gap, depths, valid):
    """Keep a signed step until two disjoint windows on that same ray refute it."""
    sums = np.zeros((end+1, pixels.shape[1], 3), dtype=np.int64)
    np.cumsum(pixels[:end], axis=0, out=sums[1:])
    blocks = sums[gap:]-sums[:-gap]
    brighter = np.all(blocks[gap:]-blocks[:-gap] > gap*NATIVE_CODE, axis=2)
    last = np.where(brighter, np.arange(len(brighter))[:, None], -1).max(axis=0)
    veto = (depths < end) & np.any(valid & (depths[:, None] > last), axis=1)
    return int(depths[veto].min(initial=end))


def outward_stock_contacts(original_rgb, short_kernel, long_kernel, gap, *, cut_limits=None, inward_core=None):
    """Return cuts whose entire outward side remains brighter than the stock."""
    cuts, supported = outward_stock_contact_tests(original_rgb, short_kernel, long_kernel, gap,
                                                 cut_limits=cut_limits, inward_core=inward_core)
    return cuts[supported]


def outward_stock_contact_tests(original_rgb, short_kernel, long_kernel, gap, *, cut_limits=None, inward_core=None):
    """Apply the same native signed comparison to one ray or a block of rays."""
    first = long_kernel + gap
    past = len(original_rgb) - long_kernel - gap + 1
    if cut_limits is not None:
        first = max(first, cut_limits[0])
        past = min(past, cut_limits[1] + 1)
    cuts = np.arange(first, past)
    if not cuts.size:
        return cuts, np.zeros((0, *original_rgb.shape[1:-1]), dtype=bool)
    step = np.subtract(original_rgb[first:past], original_rgb[first - 1:past - 1], dtype=np.int32)
    supported = np.any(step > NATIVE_CODE, axis=-1)
    if not supported.any():
        return cuts, supported
    # Only the queried cuts need local flank windows. Keep the whole outward
    # suffix in the comparison, including pixels beyond the last queried cut.
    suffix = original_rgb[first + gap:past + gap]
    outward_floor = np.minimum.accumulate(suffix[::-1], axis=0)[::-1]
    exterior = original_rgb[past + gap:]
    if len(exterior):
        np.minimum(outward_floor, exterior.min(axis=0), out=outward_floor)
    core = short_kernel if inward_core is None else inward_core
    if not 0 < core <= short_kernel:
        raise ValueError("the measured stock core must fit the local flank")
    inward = original_rgb[first - gap - core:past - gap - 1]
    inward_ceiling = maximum_filter1d(inward, core, axis=0, origin=-(core // 2))[:cuts.size]
    supported &= np.all(np.subtract(outward_floor, inward_ceiling, dtype=np.int32) > NATIVE_CODE, axis=-1)
    if not supported.any():
        return cuts, supported
    # The full two-window comparison uses exact integer sums over the same
    # pixels. Offset the prefix sums by the first pixel any flank can read.
    base = long_kernel + gap
    flank = original_rgb[first - base:past - 1 + base]
    sums = np.concatenate((np.zeros((1, *flank.shape[1:]), dtype=np.int64),
                           flank.cumsum(axis=0, dtype=np.int64)), axis=0)
    left, right = base - gap, base + gap
    for width in (short_kernel, long_kernel):
        outward = sums[right + width:right + width + cuts.size] - sums[right:right + cuts.size]
        inward = sums[left:left + cuts.size] - sums[left - width:left - width + cuts.size]
        supported &= np.all(outward - inward > width * NATIVE_CODE, axis=-1)
    return cuts, supported
