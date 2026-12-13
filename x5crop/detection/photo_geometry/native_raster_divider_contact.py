"""Join a connected stock divider to the actual short edge of the raster."""

from dataclasses import dataclass
from itertools import groupby

import numpy as np

from .model import NATIVE_CODE
from .native_compartment_work import NativeCompartmentStage
from .native_stock_raster_boundary import _scanner_stock_contact


@dataclass(frozen=True, slots=True)
class RasterDividerContact:
    normal_interval: tuple[int, int]
    raster_increasing: bool
    opposite_exterior_rgb: tuple[int, int, int]
    # From the two TIFF edges toward the original connected component.
    # Depths include the clipped transition, plateau and opposite transition.
    depths: tuple[tuple[int, int, int], ...]


@dataclass(slots=True)
class RasterDividerWall:
    first: int
    material: np.ndarray
    contact: RasterDividerContact
    exact_anchor: None = None


def _clipped_depth(row, mask, gap):
    depth = int(mask.argmax())
    if depth > gap or not mask[depth:depth + gap].all():
        return None
    if depth:
        # The raster may begin inside the terminal response. No missing
        # exterior is inferred. Every observed channel must descend to stock.
        transition = row[:depth + 1].astype(np.int32)
        if not (np.all(transition[:-1] >= transition[1:])
                and np.all(transition[-2] - transition[-1] > NATIVE_CODE)):
            return None
    return depth


def _opposite_depth(row, mask, kernels):
    depth = _scanner_stock_contact(row, mask, row[0], kernels)
    if not depth or depth >= len(row) // 2:
        return None
    changed = np.flatnonzero(np.any(row[:depth + 1] != row[0], axis=1))
    if not len(changed):
        return None
    prefix = int(changed[0])
    return prefix, depth - prefix


def _contact_runs(rows, minimum):
    def run_key(entry):
        index, (row, increasing, color, _) = entry
        return row - index, increasing, color

    runs = []
    for _, group in groupby(enumerate(rows), key=run_key):
        run = tuple(row for _, row in group)
        if len(run) >= minimum:
            runs.append(run)
    return runs


def measure_raster_divider(plan, rgb, stock, work):
    """Close a measured divider only. This never supplies a pair of scan rails."""
    length, width = stock.shape
    local, broad, gap = plan.exterior_kernels
    if (stock.dtype != np.bool_ or rgb.dtype != np.uint16 or rgb.shape != (*stock.shape, 3)
            or length != plan.core_interval[1] - plan.core_interval[0]
            or width != plan.source_shape[1] or width < 2 * (broad + gap)
            or not 0 < gap < local <= broad or not 0 < plan.short_kernel <= length):
        return None
    retained = 4096 + 256 * length
    if not work.reserve(NativeCompartmentStage.CONTACT_CLIPPED_RAIL,
            4096 + 96 * stock.size, retained + 4096 + 64 * stock.size + 1024 * length, retain=retained):
        return None
    rows = []
    for increasing in (False, True):
        pixels = rgb[:, ::-1] if increasing else rgb
        component = stock[:, ::-1] if increasing else stock
        for i, (row, mask) in enumerate(zip(pixels, component, strict=True)):
            clipped = _clipped_depth(row, mask, gap)
            if clipped is None:
                continue
            opposite = _opposite_depth(row[::-1], mask[::-1], plan.exterior_kernels)
            if opposite is not None:
                rows.append((i, increasing, tuple(map(int, row[-1])), (clipped, *opposite)))
    first = plan.core_interval[0]
    runs = _contact_runs(rows, plan.short_kernel)
    if len({run[0][1:3] for run in runs}) != 1:
        return None
    # A full run of direct contacts lets us keep every non-stock pixel
    # open on this edge. Mixed runs can only support ordinal measurements.
    direct = [row for row in rows if row[3][0] == 0]
    direct_runs = _contact_runs(direct, plan.short_kernel)
    if direct_runs:
        rows, runs = direct, direct_runs
    selected = max(runs, key=len)
    start, increasing, color, _ = selected[0]
    material = stock.copy()
    oriented = material[:, ::-1] if increasing else material
    for row, edge, palette, (depth, prefix, tail) in rows:
        if (edge, palette) != (increasing, color):
            continue
        oriented[row, :depth] = True
        oriented[row, width - prefix - tail:] = True
    contact = RasterDividerContact((first + start, first + start + len(selected)), increasing, color,
                                   tuple(row[3] for row in selected))
    return RasterDividerWall(first, material, contact)


def coherent_raster_contacts(contacts):
    # A clipped response alone cannot identify the other edge as scanner
    # background. Require independent walls to observe the same exact code.
    return (len(contacts) >= 2 and len({(x.raster_increasing, x.opposite_exterior_rgb) for x in contacts}) == 1
            and all(a.normal_interval[1] < b.normal_interval[0] for a, b in zip(contacts, contacts[1:]))
            and sum(all(depth == 0 for depth, _, _ in contact.depths) for contact in contacts) >= 2)
