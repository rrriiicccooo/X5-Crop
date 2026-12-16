"""Verify both scene fronts in every stock compartment on the same connected scan rails."""

from dataclasses import dataclass

import numpy as np

from .model import NATIVE_CODE, SPATIAL_SUPPORT_REGION_COUNT
from .native_clipped_optical_ordinals import _read_rgb
from .native_compartment_work import NativeCompartmentStage
from .native_guarded_divider_scenes import GuardedDividerSceneRead, _measure_scene_sides
from .native_optical_exterior import _signed_cuts, replay_optical_signed_cuts


@dataclass(frozen=True, slots=True)
class ConnectedPartitionSceneRead:
    tail_medians: tuple[str, ...]
    scenes: GuardedDividerSceneRead | None


def _tail_depths(source, plan, depths, recorded):
    """Read one whole tile against the source end. Never extrapolate the last cut."""
    stride = plan.cell_stride
    # All three quarter-stride rays must land in the previously unread
    # suffix. A tiny remainder cannot borrow a majority from the old tile.
    if (not plan.cell_count or plan.source_trace_length % stride < stride - stride // 4
            or any(side[-1] >= rows for side, rows in zip(depths, plan.row_counts, strict=True))):
        return (), depths
    blocks, extended = [], []
    for side, (rows, prior) in enumerate(zip(plan.row_counts, depths, strict=True)):
        if source is None:
            if len(recorded) != 2:
                raise ValueError('connected tail needs both original rail reads')
            blocks.append(recorded[side])
            cuts = replay_optical_signed_cuts((blocks[-1],), plan, rows, cell_count=1)
        else:
            pixels = source[-stride:].transpose(1, 0, 2)
            cuts = _signed_cuts(pixels[::-1] if side else pixels, plan, rows,
                                observed_medians=blocks, cell_interval=(0, 1))
        # Same sign, same depth, touching the measured component on both rails.
        if cuts[prior[-1], 0]:
            # Include every possible inner cut on the new tile, not only
            # the depth that established optical continuity.
            extended.append(np.append(prior, np.uint32(np.flatnonzero(cuts[:, 0])[-1])))
    return tuple(blocks), tuple(extended) if len(extended) == 2 else depths


def complete_scene_sides(read, roles):
    if read is None or read.scenes is None:
        return ()
    sides = read.scenes.supported_sides
    parts = roles.compartments
    if (len(sides) != 2 * len(parts) or len(parts) < 3
            or tuple((r.ordinal, r.increasing_side) for r in sides)
                != tuple((p.ordinal, high) for p in parts for high in (False, True))):
        return ()
    parents = set()
    for part, low, high in zip(parts, sides[::2], sides[1::2], strict=True):
        for side in (low, high):
            if len(side.witnesses) != SPATIAL_SUPPORT_REGION_COUNT:
                return ()
            for region, i in enumerate(side.witnesses):
                if (not 0 <= i < len(roles.original_witnesses) or i >= len(roles.original_scene_parents)
                        or i not in part.witness_indices or roles.original_witnesses[i][1] != region
                        or roles.original_scene_parents[i] in parents):
                    return ()
                parents.add(roles.original_scene_parents[i])
        if max(roles.original_witnesses[i][0].bottom for i in low.witnesses) >= min(
                roles.original_witnesses[i][0].top for i in high.witnesses):
            return ()
    return sides


def measure_connected_partition_scenes(source, walls, divider_rgbs, roles, colors, stock_rgb, planes,
                                       rails, depths, work, *, replay=None, leader=False):
    """A complete partition can contradict a face, never certify its position or the scanner limit."""
    if len(walls) < 2 or len(walls) + 1 - int(leader) != len(roles.compartments):
        return None
    if not leader and (any(wall.exact_anchor is None for wall in walls)
                       or len({wall.exact_anchor.exterior_rgb for wall in walls}) != 1):
        return None
    plan = rails.plan
    across = plan.source_normal_length
    sites = sum(wall.material.size for wall in walls)
    scratch = 32768 + 48 * sites + 256 * (across + plan.cell_count + sum(plan.row_counts))
    retained = 4096 + 16 * sum(plan.row_counts) + 2048 * len(roles.compartments)
    visits = (8192 + 64 * sites + 64 * len(roles.original_witnesses)
              + (256 + 4 * plan.kernels[0]) * sum(plan.row_counts))
    if not work.reserve(NativeCompartmentStage.INTERIOR_SCENE_PLAN, visits, scratch + retained, retain=retained):
        return None
    if source is None and replay is None:
        raise ValueError('connected partition lost its original scene reads')
    tail, attached = ((), depths) if leader else _tail_depths(
        source, plan, depths, () if replay is None else replay.tail_medians)
    intervals = []
    ceiling = np.zeros((across, 3), dtype=np.int32)
    for wall, encoded in zip(walls, divider_rgbs, strict=True):
        mask = wall.material
        first, past = wall.first, wall.first + len(mask)
        intervals.append((first, past))
        pixels = source[first:past] if source is not None else _read_rgb(encoded, mask.shape)
        # Every compared column must have actual stock in every wall.
        limit = np.where(mask[:, :, None], pixels, 0).max(axis=0)
        limit[~mask.any(axis=0)] = 65535
        np.maximum(ceiling, limit, out=ceiling)
    start = intervals.pop(0)[1] if leader else 0
    read = _measure_scene_sides(source, intervals, roles, colors, stock_rgb, planes, rails, attached, work,
        replay=None if replay is None else replay.scenes, source_limits=(start, plan.source_trace_length),
        column_limit=ceiling + NATIVE_CODE, live_bytes=scratch, sample_half=leader)
    return ConnectedPartitionSceneRead(tail, read)
