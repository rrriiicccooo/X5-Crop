"""Check a registered Cross ray against a connected inter-photo film strip."""

from dataclasses import dataclass

import numpy as np

from .native_clipped_optical_ordinals import _read_rgb, _rgb_bytes
from .native_compartment_work import NativeCompartmentStage
from .native_contact_separator import (
    _observe_stock_color, reserve_spectral_contact_core, spectral_contact_core_preflight,
)
from .native_film_material import _distance
from .native_optical_compartments import OpticalStockCorePlan, optical_stock_wall


@dataclass(frozen=True, slots=True)
class CrossStockRead:
    divider_ordinal: int
    trace: int
    cut_rgb_hex: str
    link_rgb_hex: str
    connected: bool


def stock_cross_traces(divider):
    optical = None if divider is None else divider.connected_optical
    scenes = None if optical is None else optical.partition_scenes
    if scenes is None or not divider.roles.connected_scene_sides:
        return ()
    return tuple(row.trace for row in scenes.stock_reads if row.connected)


def _stock_links(pixels, planes, kernels):
    # The middle ray may contain isolated out-of-hull pixels. Require an
    # uninterrupted straight material path, full end bars joining the original
    # ray to it, a strict majority at every step and both original scales.
    local, broad, gap = kernels
    if len(pixels) < broad or pixels.shape[2] != 2 * gap + 1:
        return False
    stock = _distance(pixels.reshape(-1, 3).astype(float), planes).reshape(pixels.shape[:-1]) == 0
    if (not stock[[0, -1]].all() or not stock.all(axis=0).any(axis=1).all()
            or np.any(stock.sum(axis=2) <= gap)):
        return False
    for size in (local, broad):
        windows = np.lib.stride_tricks.sliding_window_view(pixels[:, :, gap], size, axis=0)
        if np.any(_distance(np.median(windows, axis=-1).reshape(-1, 3), planes) > 0):
            return False
    return True


def _touches(wall, trace, columns):
    return (wall.support.contains(trace) and wall.exact_anchor is not None
            and wall.material[trace - wall.first, columns].all())


def measure_cross_stock(source, walls, wall_rgb, bounds, traces, cross_traces, shape, kernels, planes, work,
                        *, replay=None):
    """A new full optical cut must join the original wall on *every* registered ray."""
    local, broad, gap = kernels
    if (not cross_traces or len(bounds) != len(walls) + 1 or not traces or min(traces) < gap
            or any(wall.exact_anchor is None for wall in walls)
            or len({wall.exact_anchor.exterior_rgb for wall in walls}) != 1
            or max(traces) + gap >= shape[1] or any(a + 2*gap >= b for a, b in zip(traces, traces[1:]))):
        return ()
    plan_size = (1 + len(cross_traces)) * len(walls) + len(traces) * (2*gap + 1)
    scratch = 16384 + 128 * plan_size
    if not work.reserve(NativeCompartmentStage.INTERIOR_SCENE_PLAN, 8192 + 128 * plan_size, scratch):
        return ()
    columns = np.asarray(traces)[:, None] + np.arange(-gap, gap+1)
    reads = []
    stored = iter(()) if replay is None else iter(replay.stock_reads)
    for i, wall in enumerate(walls):
        anchor = wall.exact_anchor.trace_px
        if not _touches(wall, anchor, columns):
            continue
        for trace in cross_traces:
            first = trace - local // 2
            past = first + local
            start, stop = min(anchor, trace), max(anchor, trace) + 1
            if (not bounds[i].extent.bottom <= min(start, first)
                    or max(stop, past) > bounds[i+1].extent.top or stop - start < broad
                    or not (past <= wall.first or first >= wall.first + len(wall.material))):
                continue
            plan = OpticalStockCorePlan(shape, (first, past), traces, gap, kernels)
            if not spectral_contact_core_preflight(plan, planes, work):
                continue
            held = reserve_spectral_contact_core(plan, work)
            if replay is None:
                rgb = source[first:past]
            else:
                prior = next(stored, None)
                if prior is None or (prior.divider_ordinal, prior.trace) != (i+1, trace):
                    raise ValueError('stock check lost its scheduled Cross trace')
                rgb = _read_rgb(prior.cut_rgb_hex, (local, shape[1]))
            classified, _ = _observe_stock_color(rgb, planes, work, held)
            cut = None if classified is None else optical_stock_wall(plan, rgb, classified, work,
                include_exact_rails=True, retain_connected_contacts=True)
            connected, link = False, ''
            if (cut is not None and _touches(cut, trace, columns)
                    and cut.exact_anchor.exterior_rgb == wall.exact_anchor.exterior_rgb):
                length = stop - start
                size = length * columns.size
                retained = 4096 + 12 * size
                visits = 8192 + (768 + 64 * len(planes) + 64 * broad) * size
                peak = scratch + retained + (512 + 32 * len(planes) + 64 * broad) * size
                peak += 128 * (len(wall.material) + local) * shape[1]
                if work.reserve(NativeCompartmentStage.INTERIOR_SCENE_READ, visits, peak, retain=retained):
                    if replay is None:
                        strip = source[start:stop, columns]
                    else:
                        strip = _read_rgb(prior.link_rgb_hex, (length, columns.size)).reshape(length, *columns.shape, 3)
                        original = _read_rgb(wall_rgb[i], wall.material.shape)
                        for origin, data in ((wall.first, original), (first, rgb)):
                            low, high = max(origin, start), min(origin + len(data), stop)
                            if not np.array_equal(strip[low-start:high-start], data[low-origin:high-origin, columns]):
                                raise ValueError('stock connection changed overlapping original RGB')
                    connected = _stock_links(strip, planes, kernels)
                    link = _rgb_bytes(strip)
                    del strip
                    if replay is not None:
                        del original, data
            reads.append(CrossStockRead(i+1, trace, _rgb_bytes(rgb), link, bool(connected)))
            del rgb, cut, classified
    if next(stored, None) is not None:
        raise ValueError('stock check added an unscheduled Cross trace')
    return tuple(reads)
