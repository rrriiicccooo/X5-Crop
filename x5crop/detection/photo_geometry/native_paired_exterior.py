"""Recheck raw scene texture against the actual colors of the registered scanner rails."""

import numpy as np

from .model import NATIVE_CODE, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC
from .native_clipped_optical_ordinals import _read_rgb, _rgb_bytes, _validate_rgb
from .native_compartment_work import NativeCompartmentStage as Stage
from .native_guarded_divider_scenes import _verified_texture
from .native_guarded_scene_rays import DarkSurround, GuardedSceneRay
from .native_optical_compartments import optical_compartment_kernels


def _coordinates(rgb):
    """Channel differences separate a colored transition from an equally bright neutral patch."""
    pixels = rgb.reshape(-1, 3).astype(np.int32)
    return np.concatenate((pixels, pixels - np.roll(pixels, 1, axis=1)), axis=1)


def rail_read_visits(walls, transverse):
    """Validate the complete original. Only the two prefixes become RGB arrays."""
    return sum(len(w.material)*(24*transverse+128+512*sum(s.prefix_depth for s in w.sides))
               for w in walls)


def _rail_prefix(block, height, transverse, n, high):
    stride, length = 12*transverse, 12*n
    offset = stride-length if high else 0
    data = ''.join(block[i:i+length] for i in range(offset, len(block), stride))
    prefix = _read_rgb(data, (height, n))
    return prefix[:, ::-1] if high else prefix


def _rail_limits(walls, blocks, transverse, local, broad, *, dark=False):
    """Include every possible registered exterior ray, also retaining its raw fringe pixels."""
    lower = upper = short = long = None
    for wall, block in zip(walls, blocks, strict=True):
        height = len(wall.material)
        _validate_rgb(block, (height, transverse))
        for side, high in zip(wall.sides, (False, True), strict=True):
            n = side.prefix_depth
            if not 0 < local < broad <= n <= transverse:
                return None
            raw = _rail_prefix(block, height, transverse, n, high)
            # The original signed run defined both extrema. Take a superset of
            # that run without needing to guess which rows supplied the cuts.
            inside = (raw >= side.outward_rgb_minimum) & (raw <= side.outward_rgb_maximum)
            rows = raw[inside.all(axis=(1, 2))]
            if (not len(rows) or not np.array_equal(rows.min(axis=(0, 1)), side.outward_rgb_minimum)
                    or not np.array_equal(rows.max(axis=(0, 1)), side.outward_rgb_maximum)):
                return None
            values = _coordinates(rows)
            lo, hi = values.min(axis=0), values.max(axis=0)
            lower = lo if lower is None else np.minimum(lower, lo)
            upper = hi if upper is None else np.maximum(upper, hi)
            sums = np.zeros((len(rows), n+1, 3), dtype=np.int64)
            np.cumsum(rows, axis=1, dtype=np.int64, out=sums[:, 1:])
            extreme, combine = (np.max, np.maximum) if dark else (np.min, np.minimum)
            a = extreme(sums[:, local:] - sums[:, :-local], axis=(0, 1))
            b = extreme(sums[:, broad:] - sums[:, :-broad], axis=(0, 1))
            short = a if short is None else combine(short, a)
            long = b if long is None else combine(long, b)
    if lower is None:
        return None
    margin = NATIVE_CODE * np.array((1, 1, 1, 2, 2, 2))
    if dark:
        return lower-margin, upper+margin, short/local+NATIVE_CODE, DarkSurround(long/broad+NATIVE_CODE)
    return lower-margin, upper+margin, short/local-NATIVE_CODE, long/broad-NATIVE_CODE


def _outside_rails(patch, color, limits):
    lower, upper, local, broad = limits
    if isinstance(broad, DarkSurround):
        if np.any(color <= local) or np.any(patch <= broad.ceiling):
            return False
    elif np.any(color >= local) or np.any(patch >= broad):
        return False
    values = _coordinates(patch)
    return bool(np.all(np.any((values < lower) | (values > upper), axis=1)))


def projected_texture(query, shape, walls, blocks, plan, samples, planes, stock, width, work, scratch):
    """Only already-paid patches may enter the full order proof. Never change either scan end."""
    from .native_paired_partition_texture import _separated_texture
    from .native_terminal_strip_texture import projected_scene_sequence

    count = len(walls)+1
    transverse = shape[1]
    sizes = tuple(len(w.material)*transverse for w in walls)
    if (not sizes or not plan or len(plan) != len(samples)
            or set(p[0] for p in plan) != set(range(1, count+1))):
        return ()
    local, broad, _ = optical_compartment_kernels(query)
    if not work.reserve(Stage.INTERIOR_SCENE_READ, 8192 + rail_read_visits(walls, transverse),
                        scratch + 32768 + 512*max(sizes)):
        return ()
    limits = _rail_limits(walls, blocks, transverse, local, broad)
    if limits is None:
        return ()
    scale = query.boundary_axis_scale_px_per_mm.maximum
    gap, guard = SPEC.transition_gap_px(scale), SPEC.local_window_px(scale)//2
    areas = tuple(box.width*box.height for _, _, _, box, _ in plan)
    n = len(plan)
    facets = sum(map(len, planes))
    retained = 4096 + 512*n
    memory = scratch + retained + 16384 + 4096*n + 4096*facets + (768+32*facets+32*guard)*max(areas)
    cost = 16384 + (8192+256*n.bit_length()+64*facets)*n + 768*sum(areas)
    if not work.reserve(Stage.INTERIOR_SCENE_READ, cost, memory, retain=retained):
        return ()
    pending = []
    for i, encoded in enumerate(samples):
        box = plan[i][3]
        patch = _read_rgb(encoded, (box.height, box.width))
        median = np.median(patch.reshape(-1, 3), axis=0)
        if (_outside_rails(patch, median, limits)
                and _verified_texture(patch, median, planes[0], stock, limits[3])):
            pending.append(i)
    visits = sum(32*facets*areas[i] + (256+96*facets+64*guard)*plan[i][3].height for i in pending)
    if not pending or not work.reserve(Stage.INTERIOR_SCENE_READ, visits, memory-retained):
        return ()
    rays = []
    for i in pending:
        ordinal, trace, parent, box, region = plan[i]
        patch = _read_rgb(samples[i], (box.height, box.width))
        column = patch[:, trace-box.left]
        if _separated_texture(patch, column, planes, limits[3], gap, guard):
            rays.append(GuardedSceneRay(ordinal, trace, parent, box, region, _rgb_bytes(column), True))
    sequence = projected_scene_sequence(rays, count, width, transverse, guard)
    return (*sequence, limits) if sequence else ()
