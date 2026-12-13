"""Prove whole RGB intervals inside the measured stock hull, without quantizing a decision."""

import numpy as np

from .native_compartment_work import NativeCompartmentStage
from .native_exterior_cross_support import NATIVE_CODE


_KEY_COUNT = 256 * 256


def reserve_stock_index(work, guards, transverse, reference):
    """Use one table for the entire donor, only for sufficiently large reads."""
    sites = transverse * sum(guard.read_interval[1] - guard.read_interval[0] for guard in guards)
    plane_count = len(reference.planes)
    samples = sum(len(core.transverse_median_rgb) for core in reference.cores)
    return _reserve_index(work, sites, samples, len(reference.cores) + len(guards), plane_count,
                          lambda: stock_index_box(reference))


def reserve_wall_stock_index(work, intervals, transverse, samples, planes):
    sites = transverse * sum(last-first for first, last in intervals)
    return _reserve_index(work, sites, len(samples), len(intervals), len(planes),
                          lambda: _color_box(samples[:, :2].astype(np.int32)))


def _reserve_index(work, sites, samples, records, plane_count, make_box):
    planning = 4096 + 64 * (samples + records)
    if (not samples or sites < _KEY_COUNT or planning > work.remaining_visits
            or 2 * planning > work.remaining_bytes):
        return None
    work.reserve(NativeCompartmentStage.BARRIER_COLOR_INDEX_PLAN, planning, 2 * planning)
    box = make_box()
    keys = (box[1] - box[0]) * (box[3] - box[2])
    visits = _KEY_COUNT * 8 + keys * (64 + 64 * plane_count)
    retained = 8192 + 16 * _KEY_COUNT
    temporary = retained + 128 * keys + 256 * plane_count + 16384
    # The full plane test charges 16 accesses per plane per pixel. Avoid
    # the index when preparing it alone costs more than half of that.
    if (visits > 8 * plane_count * sites or visits > work.remaining_visits
            or temporary > work.remaining_bytes):
        return None
    work.reserve(NativeCompartmentStage.BARRIER_COLOR_INDEX, visits, temporary, retain=retained)
    return box


def stock_index_box(reference):
    # Limit construction to sampled colours. Every other key is left
    # undecided and takes the same full facet test as a boundary pixel.
    colors = np.asarray([item[:2] for core in reference.cores for item in core.transverse_median_rgb],
                        dtype=np.int32)
    return _color_box(colors)


def _color_box(colors):
    first = np.maximum(0, colors.min(axis=0) - NATIVE_CODE) // 256
    past = np.minimum(65535, colors.max(axis=0) + NATIVE_CODE) // 256 + 1
    return tuple(map(int, (first[0], past[0], first[1], past[1])))


def stock_blue_limits(planes, box):
    """For each high-byte R,G pair, intersect the allowed integer B intervals.

    Each facet uses its worst R and G corners independently. The division
    only proposes a range. Check its two extreme corners again against each
    original facet with a guard for both evaluation orders.
    """
    vectors = planes[:, :3]
    bias = planes[:, 3] - NATIVE_CODE * np.abs(vectors).sum(axis=1)
    error = 32 * np.finfo(np.float64).eps * (np.abs(bias) + 65535 * np.abs(vectors).sum(axis=1))
    r0, r1, g0, g1 = box
    reds, greens = 256. * np.arange(r0, r1), 256. * np.arange(g0, g1)
    low = np.zeros((256, 256))
    high = np.full((256, 256), -1.)
    lower, upper = low[r0:r1, g0:g1], high[r0:r1, g0:g1]
    upper.fill(65535.)

    def corners(r, g, offset):
        return (r * (reds + (255 if r > 0 else 0)))[:, None] + g * (greens + (255 if g > 0 else 0)) + offset

    for (red, green, blue), offset, margin in zip(vectors, bias, error, strict=True):
        if abs(blue) <= np.finfo(np.float64).eps:
            continue
        cut = -(corners(red, green, offset) + 2 * margin) / blue
        if blue > 0:
            np.minimum(upper, cut, out=upper)
        else:
            np.maximum(lower, cut, out=lower)
    np.ceil(lower, out=lower)
    np.floor(upper, out=upper)
    valid = lower <= upper
    for (red, green, blue), offset, margin in zip(vectors, bias, error, strict=True):
        worst = corners(red, green, offset) + blue * (upper if blue > 0 else lower)
        valid &= worst < -margin
    upper[~valid] = -1
    return low.ravel(), high.ravel()


def reserve_stock_interior(work, sites, *, held_bytes=0):
    return work.reserve(NativeCompartmentStage.BARRIER_COLOR_INTERIOR,
                        4096 + 64 * sites, held_bytes + 8192 + 40 * sites, retain=(sites + 3) // 4)


def stock_interior(pixels, limits):
    lower, upper = limits
    keys = (pixels[..., 0] & 0xff00) | (pixels[..., 1] >> 8)
    blue = pixels[..., 2]
    return (blue >= lower[keys]) & (blue <= upper[keys])
