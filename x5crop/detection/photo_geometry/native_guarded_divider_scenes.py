"""Verify original scenes inside measured film compartments."""

from dataclasses import dataclass

import numpy as np

from ..evidence.content_occupancy import _two_dimensional_structure
from ..evidence.content_occupancy_model import CONTENT_OCCUPANCY_MEASUREMENT_SPEC as CONTENT
from .model import NATIVE_CODE, SPATIAL_SUPPORT_REGION_COUNT
from .native_clipped_optical_ordinals import _read_rgb, _rgb_bytes
from .native_compartment_work import NativeCompartmentStage
from .native_film_material import _distance
from .native_paired_roles import InteriorSceneSideRead
from .native_photo_material_membership import _native_luma


@dataclass(frozen=True, slots=True)
class InteriorSceneCellRead:
    witness_index: int
    original_rgb_hex: str


@dataclass(frozen=True, slots=True)
class GuardedDividerSceneRead:
    original_reads: tuple[InteriorSceneCellRead, ...]
    supported_sides: tuple[InteriorSceneSideRead, ...]


def _inside_original_rails(box, plan, depths):
    first = box.top // plan.cell_stride
    past = (box.bottom - 1) // plan.cell_stride + 1
    if first < 0 or any(past > len(side) for side in depths):
        return False
    low, high = (int(side[first:past].max()) for side in depths)
    gap = plan.kernels[2]
    return (low < plan.row_counts[0] and high < plan.row_counts[1]
            and low + gap <= box.left < box.right <= plan.source_normal_length - high - gap)


def _verified_texture(rgb, original_color, planes, stock_limit, scanner_limit):
    if (not np.all(np.any(rgb > stock_limit, axis=2)) or not np.all(np.any(rgb < scanner_limit, axis=2))
            or not np.all(np.median(rgb.reshape(-1, 3), axis=0) == original_color)):
        return False
    return _scene_structure(rgb, original_color, planes)


def _scene_structure(rgb, original_color, planes):
    if _distance(original_color, planes) <= NATIVE_CODE:
        return False
    signal, fraction = _two_dimensional_structure(_native_luma(rgb), np.array((0, rgb.shape[1])),
        np.array((0, rgb.shape[0])), spec=CONTENT)
    return bool(signal.item() >= CONTENT.minimum_internal_gradient_signal_codes
                and fraction.item() >= CONTENT.minimum_second_eigenvalue_fraction)


def _positive_scene(pixels, stock, scanner, planes, *, original_color=None):
    # Every pixel has to leave the shared RGB hull, brighten relative to
    # material in its own column and remain below both exterior rails.
    median = np.median(pixels.reshape(-1, 3), axis=0) if original_color is None else original_color
    return (np.all(pixels < scanner) and np.all(np.any(pixels > stock, axis=2))
            and _scene_structure(pixels, median, planes)
            and np.all(_distance(pixels.reshape(-1, 3).astype(float), planes) > NATIVE_CODE))


def measure_guarded_divider_scenes(source, guards, roles, colors, stock_rgb, planes, rails, depths, work, *,
                                   replay=None, source_limits=None):
    """Read paid, separate original cells in each of the three spatial regions."""
    if len(guards) < 2:
        return None
    return _measure_scene_sides(source, tuple(guard.read_interval for guard in guards), roles,
        colors, stock_rgb, planes, rails, depths, work, replay=replay, source_limits=source_limits)


def _measure_scene_sides(source, intervals, roles, colors, stock_rgb, planes, rails, depths, work, *,
                         replay, source_limits, column_limit=None, live_bytes=0, sample_half=False):
    strict = column_limit is not None
    count = len(roles.original_witnesses)
    visits = 4096 + 128 * len(colors) + (128 + 32 * count.bit_length()) * count
    bytes_bound = 4096 + 512 * (len(colors) + count) + live_bytes
    if not work.reserve(NativeCompartmentStage.INTERIOR_SCENE_PLAN, visits, bytes_bound):
        return None
    if source is None and replay is None:
        raise ValueError('guarded scenes lost their original source reads')
    plan = rails.plan
    halo = plan.kernels[2] if strict else plan.kernels[1]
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
        visits = 4096 + 256 * sites + 64 * len(planes)
        temporary = recorded + 128 * sites
        if strict:
            visits += (512 + 24 * len(planes)) * sites
            temporary += bytes_bound + (256 + 32 * len(planes)) * sites
        if not work.reserve(NativeCompartmentStage.INTERIOR_SCENE_READ, visits, temporary, retain=recorded):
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
        if strict:
            median = np.median(pixels.reshape(-1, 3), axis=0)
            if not np.array_equal(median, by_cell[(box, parent)]):
                raise ValueError('connected scene disagrees with its original median')
            accepted[index] = _positive_scene(pixels, column_limit[box.left:box.right], scanner_limit, planes,
                                              original_color=median)
        else:
            accepted[index] = _verified_texture(pixels, by_cell[(box, parent)], planes, stock_limit, scanner_limit)
        return accepted[index]

    for index, part in enumerate(roles.compartments):
        if source_limits is None and index in (0, len(intervals)):
            continue
        first = (source_limits[0] if index == 0 else intervals[index - 1][1]) + halo
        past = (source_limits[1] if index == len(intervals) else intervals[index][0]) - halo
        min_trace, max_trace = part.original_trace_bounds[0][0], part.original_trace_bounds[-1][0]
        groups = [[] for _ in range(SPATIAL_SUPPORT_REGION_COUNT)]
        for index in part.witness_indices:
            box, region = roles.original_witnesses[index]
            color = by_cell[(box, roles.original_scene_parents[index])]
            if (first <= box.top < box.bottom <= past and min_trace <= box.left < box.right <= max_trace
                    and (strict or np.all((stock_limit < color) & (color < scanner_limit)))
                    and _inside_original_rails(box, plan, depths)):
                groups[region].append((index, box))
        for increasing in (False, True):
            witnesses = []
            for group in groups:
                ordered = sorted(group, key=lambda row: (-row[1].top if increasing else row[1].bottom, row[0]))
                limit = len(part.original_trace_bounds)
                if sample_half:
                    # A clipped compartment can have a long, unexposed shoulder.
                    # Sample each half of the occupied cells by rank. The
                    # caller still requires disjoint, strictly ordered boxes.
                    half = ordered[:len(ordered) // 2]
                    if len(half) > limit:
                        ordered = half[:limit] + [half[j * len(half) // limit] for j in range(1, limit)]
                        limit = len(ordered)
                    else:
                        ordered = half
                for index, _ in ordered[:limit]:
                    verified = observe(index)
                    if verified is None:
                        break
                    if verified:
                        witnesses.append(index)
                        break
            if len(witnesses) == SPATIAL_SUPPORT_REGION_COUNT:
                sides.append(InteriorSceneSideRead(part.ordinal, increasing, tuple(witnesses)))
    return GuardedDividerSceneRead(tuple(reads), tuple(sides))
