"""Confirm a continuous original scene across neighboring occupied cells near a film end."""

from dataclasses import dataclass

import numpy as np

from ...domain import Box
from ..evidence.content_occupancy_model import CONTENT_OCCUPANCY_MEASUREMENT_SPEC as CONTENT
from .model import PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC, spatial_support_region_index
from .native_clipped_optical_ordinals import _read_rgb, _rgb_bytes
from .native_compartment_work import NativeCompartmentStage as Stage
from .native_guarded_divider_scenes import _scene_structure
from .native_guarded_scene_rays import GuardedSceneRay, _read_scene_ray
from .native_paired_partition_texture import _texture_supported


@dataclass(frozen=True, slots=True)
class TerminalTextureRun:
    ray: GuardedSceneRay
    bands: tuple[Box, Box]

    def __post_init__(self):
        a, b = self.bands
        cell = self.ray.cell
        if (not self.ray.separate_from_stock or a.bottom != b.top or cell.top != a.top or cell.bottom != b.bottom
                or any(not cell.left <= band.left < self.ray.trace < band.right-1 < cell.right
                       or min(band.width, band.height) < CONTENT.internal_subcells_per_axis for band in self.bands)):
            raise ValueError("a terminal scene run must span both registered cells on the same original trace")


def _positive_band(box, pixels, colors, short, long):
    planes, limit, scanner = colors
    color = np.median(pixels.reshape(-1, 3), axis=0)
    if not np.all(pixels < scanner) or not _scene_structure(pixels, color, planes[0]):
        return None
    # Do not pick a convenient subwindow. Take the entire unique uninterrupted
    # run of clear columns through the full physical height of the original cell.
    valid = np.all(np.any(pixels > limit, axis=2), axis=0)
    cuts = np.flatnonzero(np.diff(np.r_[False, valid, False])).reshape(-1, 2)
    runs = [(int(lo), int(hi)) for lo, hi in cuts if hi-lo >= max(CONTENT.internal_subcells_per_axis, short)]
    if len(runs) != 1:
        return None
    lo, hi = runs[0]
    strip = pixels[:, lo:hi]
    if not _texture_supported(strip, strip[:, (hi-lo-1)//2], np.median(strip.reshape(-1, 3), axis=0),
                              planes, limit, scanner, short, long):
        return None
    return Box(box.left+lo, box.top, box.left+hi, box.bottom)


def _continuous_run(row, boxes, samples, colors, traces, short, long):
    ordinal, _, parent, _, region = row
    pixels = [_read_rgb(samples[b], (b.height, b.width)) for b in boxes]
    bands = tuple(_positive_band(b, p, colors, short, long) for b, p in zip(boxes, pixels, strict=True))
    if None in bands:
        return None
    a, b = bands
    left, right = max(a.left, b.left), min(a.right, b.right)
    # Both adjacent columns of the original gradient footprint must also
    # cross the join. A single shared pixel column is not a connection.
    if right-left < 3:
        return None
    trace = (left+right-1)//2
    cell = Box(boxes[0].left, a.top, boxes[0].right, b.bottom)
    column = np.concatenate([p[:, trace-cell.left] for p in pixels])
    if (not traces[0] <= trace <= traces[-1] or spatial_support_region_index(traces, trace) != region
            or not all(_read_scene_ray(np.concatenate([p[:, t-cell.left] for p in pixels]),
                                       colors[0], colors[2], short, long)
                       for t in (trace-1, trace, trace+1))):
        return None
    return TerminalTextureRun(GuardedSceneRay(ordinal, trace, parent, cell, region, _rgb_bytes(column), True), bands)


def terminal_texture_run(query, link, group, chains, used, samples, colors, work, memory):
    """Only extend the innermost end witness, never beyond either other complete regional chain."""
    if not link.probes:
        return None
    high = link.high
    cells = tuple(c[-1 if high else 0].cell for c in chains)
    size = len(group)
    if not work.reserve(Stage.INTERIOR_SCENE_PLAN, 8192+256*size*(2+size.bit_length()), memory+2048*size):
        return None
    k = min(range(len(cells)), key=lambda i: cells[i].bottom if high else -cells[i].top)
    other = [c for i, c in enumerate(cells) if i != k]
    start, stop = ((cells[k].bottom, min(c.top for c in other)) if high else
                   (max(c.bottom for c in other), cells[k].top))
    scale = query.boundary_axis_scale_px_per_mm.maximum
    short, long = SPEC.transition_gap_px(scale), SPEC.local_window_px(scale)//2
    rows = sorted((r for r in group if r[4] == k and r[2] not in used and r[3] in samples
                   and r[3].height >= max(long, CONTENT.internal_subcells_per_axis)
                   and start <= r[3].top and r[3].bottom <= stop), key=lambda r: (r[3].left, r[3].top))
    facets = sum(map(len, colors[0]))
    for row, following in zip(rows, rows[1:]):
        a, b = row[3], following[3]
        if row[2] != following[2] or a.bottom != b.top or (a.left, a.right) != (b.left, b.right):
            continue
        sites = a.width*(a.height+b.height)
        visits = 32768+(1024+32*facets)*sites+(1024+384*facets+256*long)*(a.height+b.height)
        keep = 4096+12*(a.height+b.height)
        if not work.reserve(Stage.INTERIOR_SCENE_READ, visits,
                memory+2048*size+keep+4096*facets+(512+32*facets+32*long)*sites, retain=keep):
            return None
        found = _continuous_run(row, (a, b), samples, colors, query.trace_positions_px, short, long)
        if found is not None:
            return found
    return None
