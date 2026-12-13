"""Join a measured material wall to the sampled bounds of the original TIFF."""

from itertools import groupby

import numpy as np

from .model import NATIVE_CODE


def _scanner_stock_contact(profile, stock, palette, kernels, *, continuous_edge=False):
    local, broad, gap = kernels
    material = np.flatnonzero(stock)
    if not material.size:
        return None
    side = int(material[0])
    if side == 0 and stock[:broad + gap].all():
        return 0
    # A plateau beyond the first stock sample cannot be an exterior.
    exterior = np.all(profile[:side + 1] == palette, axis=1)
    if not exterior[0] or exterior.all():
        return None
    last_exterior = int(np.argmin(exterior))
    minimum = 1 if continuous_edge else gap
    if (not minimum <= last_exterior <= side <= last_exterior + 2 * gap or side + broad > len(profile)
            or not stock[side:side + gap].all()):
        return None
    # A near-edge scanner margin can be shorter than a wide kernel. The
    # inward half remains complete and the outward half uses every available
    # original sample in its window, including the measured true TIFF edge.
    first = max(0, last_exterior - broad)
    rgb = profile[first:side + broad]
    sums = np.vstack((np.zeros(3, dtype=np.int64), rgb.cumsum(axis=0, dtype=np.int64)))
    centers = np.arange(last_exterior - first, side - first + 1)
    for width in (local, broad):
        limits = np.maximum(0, centers - width)
        outward = sums[centers] - sums[limits]
        inward = sums[centers + width] - sums[centers]
        measured = (centers - limits)[:, None]
        if not np.all(width * outward - measured * inward > width * measured * NATIVE_CODE):
            return None
    return side


def close_scanner_stock_barrier(original, stock, palette, kernels):
    """Fill only verified native material-to-scanner contacts across a strip."""
    if (original.dtype != np.uint16 or stock.dtype != np.bool_
            or original.shape != (*stock.shape, 3) or stock.ndim != 2):
        return None
    material = stock.copy()
    closed = []
    for normal, (profile, row) in enumerate(zip(original, stock, strict=True)):
        before = _scanner_stock_contact(profile, row, palette, kernels)
        after = _scanner_stock_contact(profile[::-1], row[::-1], palette, kernels)
        if before is None or after is None:
            continue
        material[normal, :before] = True
        material[normal, len(row) - after:] = True
        closed.append(normal)
    # Four-connected observed material and opposed outer contacts have to
    # survive a physical gap kernel before they can separate two photos.
    for _, group in groupby(enumerate(closed), key=lambda item: item[1] - item[0]):
        run = tuple(item for _, item in group)
        if len(run) >= kernels[2]:
            return material
    return None
