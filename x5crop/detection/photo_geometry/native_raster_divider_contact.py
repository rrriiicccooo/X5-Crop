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
    second_exterior_depths: tuple[tuple[int, int], ...] = ()
    narrow_exterior: bool = False

    @property
    def clipped(self):
        return any(depth for depth, _, _ in self.depths)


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


def _opposite_depth(row, mask, kernels, continuous):
    depth = _scanner_stock_contact(row, mask, row[0], kernels, continuous_edge=continuous)
    if not depth or depth >= len(row) // 2:
        return None
    changed = np.flatnonzero(np.any(row[:depth + 1] != row[0], axis=1))
    if not len(changed):
        return None
    prefix = int(changed[0])
    return prefix, depth - prefix


def _continuous_edge(columns, minimum):
    supported = np.zeros(len(columns), dtype=bool)
    for _, group in groupby(enumerate(columns), key=lambda entry: tuple(entry[1])):
        indices = tuple(i for i, _ in group)
        if len(indices) >= minimum:
            supported[indices[0]:indices[-1] + 1] = True
    return supported


def _contact_runs(rows, minimum):
    def run_key(entry):
        index, (row, increasing, color, _, _) = entry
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
    retained = 4096 + 512 * length
    if not work.reserve(NativeCompartmentStage.CONTACT_CLIPPED_RAIL,
            4096 + 96 * stock.size + 512 * length,
            retained + 4096 + 64 * stock.size + 2048 * length, retain=retained):
        return None
    left_edge = _continuous_edge(rgb[:, 0], local)
    right_edge = _continuous_edge(rgb[:, -1], local)
    rows = []
    for i, (row, mask) in enumerate(zip(rgb, stock, strict=True)):
        left = _opposite_depth(row, mask, plan.exterior_kernels, left_edge[i])
        right = _opposite_depth(row[::-1], mask[::-1], plan.exterior_kernels, right_edge[i])
        if left is not None and right is not None and not np.array_equal(row[0], row[-1]):
            # A repeated first sample inside a clipped transition may pass the
            # short plateau test. Only the opposite full plateau can supply
            # the palette. Recheck every clipped channel below.
            if left[0] < gap <= right[0] and sum(left) <= gap:
                left = None
            elif right[0] < gap <= left[0] and sum(right) <= gap:
                right = None
            else:
                return None
        if left is not None and right is not None:
            rows.append((i, None, tuple(map(int, row[0])), (0, *right), left))
        elif left is not None or right is not None:
            increasing = left is not None
            clipped = (_clipped_depth(row[::-1], mask[::-1], gap) if increasing
                       else _clipped_depth(row, mask, gap))
            if clipped is None or clipped and np.array_equal(row[0], row[-1]):
                continue
            color = tuple(map(int, row[0] if increasing else row[-1]))
            rows.append((i, increasing, color, (clipped, *(left or right)), ()))

    runs = _contact_runs(rows, plan.short_kernel)
    if len({run[0][1:3] for run in runs}) != 1:
        return None
    # Prefer direct stock over a clipped transition. Never close an
    # additional clipped row outside the exact span protected on both photos.
    direct = [row for row in rows if row[3][0] == 0]
    direct_runs = _contact_runs(direct, plan.short_kernel)
    if direct_runs:
        rows, runs = direct, direct_runs
    selected = max(runs, key=len)
    start, increasing, color, _, _ = selected[0]
    if not direct_runs:
        rows = selected
    material = stock.copy()
    oriented = material[:, ::-1] if increasing else material
    narrow = False
    for i, edge, palette, (depth, prefix, tail), second in rows:
        if (edge, palette) != (increasing, color):
            continue
        oriented[i, :sum(second) if second else depth] = True
        oriented[i, width - prefix - tail:] = True
        narrow |= prefix < gap or bool(second and second[0] < gap)
    first = plan.core_interval[0]
    contact = RasterDividerContact((first + start, first + start + len(selected)), bool(increasing), color,
        tuple(row[3] for row in selected), tuple(row[4] for row in selected if row[4]), narrow)
    return RasterDividerWall(first, material, contact)


def paired_raster_exteriors(contacts):
    return sum(bool(wall.second_exterior_depths) and not wall.narrow_exterior for wall in contacts) >= 2


def coherent_raster_contacts(contacts):
    if (len(contacts) < 2 or len({x.opposite_exterior_rgb for x in contacts}) != 1
            or any(a.normal_interval[1] >= b.normal_interval[0] for a, b in zip(contacts, contacts[1:]))):
        return False
    if any(wall.second_exterior_depths or wall.narrow_exterior for wall in contacts):
        return paired_raster_exteriors(contacts)
    return (len({x.raster_increasing for x in contacts}) == 1
            and sum(not wall.clipped for wall in contacts) >= 2)
