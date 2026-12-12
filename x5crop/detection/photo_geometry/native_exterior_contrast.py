"""Find signed contacts with the complete original TIFF exterior along a ray."""

import numpy as np

from .model import NATIVE_CODE


def outward_stock_contacts(original_rgb, short_kernel, long_kernel, gap):
    """Return cuts whose entire outward side remains brighter than the stock."""
    cuts, supported = outward_stock_contact_tests(original_rgb, short_kernel, long_kernel, gap)
    return cuts[supported]


def outward_stock_contact_tests(original_rgb, short_kernel, long_kernel, gap):
    """Apply the same native signed comparison to one ray or a block of rays."""
    original = original_rgb.astype(np.int32)
    cuts = np.arange(long_kernel + gap, len(original) - long_kernel - gap + 1)
    if not cuts.size:
        return cuts, np.zeros((0, *original.shape[1:-1]), dtype=bool)
    sums = np.concatenate((np.zeros((1, *original.shape[1:]), dtype=np.int64), original.cumsum(axis=0)), axis=0)
    outward_floor = np.minimum.accumulate(original[::-1], axis=0)[::-1]
    inward_ceiling = np.lib.stride_tricks.sliding_window_view(original, short_kernel, axis=0).max(axis=-1)
    supported = np.all(
        outward_floor[cuts + gap] - inward_ceiling[cuts - gap - short_kernel] > NATIVE_CODE, axis=-1)
    supported &= np.any(original[cuts] - original[cuts - 1] > NATIVE_CODE, axis=-1)
    for width in (short_kernel, long_kernel):
        outward = sums[cuts + gap + width] - sums[cuts + gap]
        inward = sums[cuts - gap] - sums[cuts - gap - width]
        supported &= np.all(outward - inward > width * NATIVE_CODE, axis=-1)
    return cuts, supported
