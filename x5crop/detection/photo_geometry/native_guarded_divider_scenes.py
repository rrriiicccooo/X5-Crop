"""Verify original scenes inside the measured span of internal photos."""

from dataclasses import dataclass

import numpy as np

from ..evidence.content_occupancy import _two_dimensional_structure
from ..evidence.content_occupancy_model import CONTENT_OCCUPANCY_MEASUREMENT_SPEC as CONTENT
from .model import NATIVE_CODE, SPATIAL_SUPPORT_REGION_COUNT
from .native_clipped_optical_ordinals import _read_rgb, _rgb_bytes
from .native_compartment_work import NativeCompartmentStage
from .native_film_material import _distance
from .native_photo_material_membership import _native_luma


@dataclass(frozen=True, slots=True)
class InteriorSceneCellRead:
    witness_index: int
    original_rgb_hex: str


@dataclass(frozen=True, slots=True)
class InteriorSceneSideRead:
    ordinal: int
    increasing_side: bool
    witnesses: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class GuardedDividerSceneRead:
    original_reads: tuple[InteriorSceneCellRead, ...]
    supported_sides: tuple[InteriorSceneSideRead, ...]


def _inside_original_rails(box, plan, depths):
    first = box.top // plan.cell_stride
    past = (box.bottom - 1) // plan.cell_stride + 1
    low, high = (int(side[first:past].max()) for side in depths)
    gap = plan.kernels[2]
    return (low < plan.row_counts[0] and high < plan.row_counts[1]
            and low + gap <= box.left < box.right <= plan.source_normal_length - high - gap)


def _verified_texture(rgb, original_color, planes, stock_limit, scanner_limit):
    if (not np.all(np.any(rgb > stock_limit, axis=2)) or not np.all(np.any(rgb < scanner_limit, axis=2))
            or not np.all(np.median(rgb.reshape(-1, 3), axis=0) == original_color)
            or _distance(original_color, planes) <= NATIVE_CODE):
        return False
    signal, fraction = _two_dimensional_structure(_native_luma(rgb), np.array((0, rgb.shape[1])),
        np.array((0, rgb.shape[0])), spec=CONTENT)
    return bool(signal.item() >= CONTENT.minimum_internal_gradient_signal_codes
                and fraction.item() >= CONTENT.minimum_second_eigenvalue_fraction)


def measure_guarded_divider_scenes(source, guards, roles, colors, stock_rgb, planes, rails, depths, work, *,
                                   replay=None, source_limits=None):
    """Read paid, separate original cells in each of the three spatial regions."""
    if len(guards) < 2:
        return None
    count = len(roles.original_witnesses)
    visits = 4096 + 128 * len(colors) + (128 + 32 * count.bit_length()) * count
    bytes_bound = 4096 + 512 * (len(colors) + count)
    if not work.reserve(NativeCompartmentStage.INTERIOR_SCENE_PLAN, visits, bytes_bound):
        return None
    if source is None and replay is None:
        raise ValueError('guarded scenes lost their original source reads')
    plan = rails.plan
    halo = plan.kernels[1]
    stock_limit = stock_rgb.max(axis=0).astype(np.int32) + NATIVE_CODE
    scanner_limit = np.min(tuple(side.outward_rgb_minimum for side in plan.rails), axis=0) - NATIVE_CODE
    by_cell = {(box, parent): np.asarray(median) for box, parent, median in colors}
    accepted, reads, sides = {}, [], []
    retained = iter(()) if replay is None else iter(replay.original_reads)

    def observe(index):
        if index in accepted:
            return accepted[index]
        box, _ = roles.original_witnesses[index]
        parent = roles.original_scene_parents[index]
        sites = box.width * box.height
        recorded = 512 + 12 * sites
        if not work.reserve(NativeCompartmentStage.INTERIOR_SCENE_READ, 4096 + 256 * sites + 64 * len(planes),
                            recorded + 128 * sites, retain=recorded):
            return None
        if replay is None:
            pixels = source[box.top:box.bottom, box.left:box.right]
            read = InteriorSceneCellRead(index, _rgb_bytes(pixels))
        else:
            read = next(retained, None)
            if read is None or read.witness_index != index:
                raise ValueError('guarded scene changed the order of original cells')
            pixels = _read_rgb(read.original_rgb_hex, (box.height, box.width))
        reads.append(read)
        accepted[index] = _verified_texture(pixels, by_cell[(box, parent)], planes, stock_limit, scanner_limit)
        return accepted[index]

    for index, part in enumerate(roles.compartments):
        if source_limits is None and index in (0, len(guards)):
            continue
        first = (source_limits[0] if index == 0 else guards[index - 1].read_interval[1]) + halo
        past = (source_limits[1] if index == len(guards) else guards[index].read_interval[0]) - halo
        min_trace, max_trace = part.original_trace_bounds[0][0], part.original_trace_bounds[-1][0]
        groups = [[] for _ in range(SPATIAL_SUPPORT_REGION_COUNT)]
        for index in part.witness_indices:
            box, region = roles.original_witnesses[index]
            color = by_cell[(box, roles.original_scene_parents[index])]
            if (first <= box.top < box.bottom <= past and min_trace <= box.left < box.right <= max_trace
                    and np.all((stock_limit < color) & (color < scanner_limit))
                    and _inside_original_rails(box, plan, depths)):
                groups[region].append((index, box))
        for increasing in (False, True):
            witnesses = []
            for group in groups:
                ordered = sorted(group, key=lambda row: (-row[1].top if increasing else row[1].bottom, row[0]))
                for index, _ in ordered[:len(part.original_trace_bounds)]:
                    verified = observe(index)
                    if verified is None:
                        break
                    if verified:
                        witnesses.append(index)
                        break
            if len(witnesses) == SPATIAL_SUPPORT_REGION_COUNT:
                sides.append(InteriorSceneSideRead(part.ordinal, increasing, tuple(witnesses)))
    return GuardedDividerSceneRead(tuple(reads), tuple(sides))
