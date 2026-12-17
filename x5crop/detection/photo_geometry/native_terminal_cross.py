"""Trace the transition from photograph texture to bare stock beside a short end."""

from dataclasses import dataclass

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view

from ...domain import Box
from ..evidence.content_occupancy_model import CONTENT_OCCUPANCY_MEASUREMENT_SPEC as CONTENT
from .model import PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC
from .native_clipped_optical_ordinals import _read_rgb, _rgb_bytes
from .native_compartment_work import NativeCompartmentStage as Stage
from .native_film_material import _distance
from .native_guarded_divider_scenes import _positive_scene
from .template_measurement_plan_model import MAX_CROSS_REGISTERED_RUNS_PER_ROLE


@dataclass(frozen=True, slots=True)
class TransverseContact:
    high_side: bool
    box: Box
    stock: Box

    @property
    def trace(self):
        return (self.box.top + self.box.bottom) // 2


@dataclass(frozen=True, slots=True)
class TransverseStrip:
    ordinal: int
    trace: int
    high_side: bool
    box: Box
    original_rgb_hex: str
    contacts: tuple[TransverseContact, ...] = ()

    def __post_init__(self):
        if (self.ordinal < 2 or self.trace != (self.box.top + self.box.bottom) // 2
                or len(self.original_rgb_hex) != 12 * self.box.width * self.box.height
                or any(item.high_side != self.high_side or
                       not self.box.top <= item.box.top == item.stock.top < item.box.bottom
                       == item.stock.bottom <= self.box.bottom or
                       not self.box.left <= min(item.box.left, item.stock.left)
                       < max(item.box.right, item.stock.right) <= self.box.right or
                       (item.stock.left < item.box.right if self.high_side else item.stock.right > item.box.left)
                       for item in self.contacts)):
            raise ValueError("transverse photograph contact changed its original support")


def _screen(pixels, size, depth, local, broad, planes, stock, scanner):
    # Strip runs from the inside out. At every step three adjoining
    # subcells must see the *same* continuous stock run further out.
    columns = len(pixels) // size
    rows = pixels.reshape(columns, size, -1, 3)
    medians = np.median(rows, axis=1)
    inside = _distance(medians, planes) == 0
    stock_runs = np.all(sliding_window_view(inside, local, axis=1), axis=-1)
    dark = np.all(rows < scanner, axis=(1, 3))
    bright = np.all(np.any(rows[:, :, :depth] > stock, axis=3), axis=1)
    possible = bright.reshape(columns, -1, size).all(axis=2)
    for j in range(depth // size):
        edge = (j + 1) * size
        contiguous = dark[:, edge-size:edge+broad+local].all(axis=1)
        valid = sliding_window_view(possible[:, j] & contiguous, 3).all(axis=1)
        for i in np.flatnonzero(valid).tolist():
            shared = np.all(stock_runs[i:i+3, edge:edge+broad+1], axis=0)
            if np.any(shared):
                yield i, edge-size, edge + int(np.argmax(shared))


def _read_strip(data, box, high, source):
    raw = (source[box.top:box.bottom, box.left:box.right] if source is not None
           else _read_rgb(data, (box.height, box.width)))
    return raw if high else raw[:, ::-1]


def _contacts(strip, candidates, size, local, stock, scanner, planes):
    box = strip.box
    pixels = _read_strip(strip.original_rgb_hex, box, strip.high_side, None)

    def region(i, j, length):
        start = box.left + j if strip.high_side else box.right - j - length
        return Box(start, box.top + i*size, start+length, box.top + (i+1)*size)

    hits = {}
    confirmed = {}
    for i, j, k in candidates:
        for col in range(i, i+3):
            key = col, j
            if key not in confirmed:
                patch = pixels[col*size:(col+1)*size, j:j+size]
                confirmed[key] = _positive_scene(patch, stock, scanner, planes)
            if not confirmed[key]:
                break
        else:
            # Retain both separated supports. The intervening tile is
            # required for continuity, never treated as another vote.
            for col in (i, i+2):
                hits[col, j] = TransverseContact(strip.high_side, region(col, j, size), region(col, k, local))
    return tuple(hits.values())


def transverse_strips(source, shape, query, parts, traces, planes, stock, scanner, work, scratch, replay):
    """Read beyond both extreme longitudinal rays, inside pairs of measured walls only."""
    if not traces or not query.trace_positions_px:
        return ()
    scale = query.trace_axis_scale_px_per_mm.maximum
    local, broad, gap = SPEC.local_window_px(scale), SPEC.broad_material_window_px(scale), SPEC.transition_gap_px(scale)
    size = local // 2
    if size < CONTENT.internal_subcells_per_axis or size > broad:
        return ()
    depth = 2*(broad//size)*size
    span, length = depth + size, depth + broad + local
    origins = query.trace_positions_px[0]-gap-length, query.trace_positions_px[-1]+1+gap
    if origins[0] < 0 or origins[1]+length > shape[1]:
        return ()
    planning = 8192 + 256*len(traces)*len(parts)
    scratch += 8192 + 2048*len(traces)
    if not work.reserve(Stage.INTERIOR_SCENE_PLAN, planning, scratch):
        return ()
    plan = []
    for ordinal, part in enumerate(parts[1:-1], 2):
        extent = part.source_normal_extent_px
        for trace in traces:
            first = trace-span//2
            if (first-.5-broad < extent.minimum or first+span-.5+broad > extent.maximum
                    or first < 0 or first+span > shape[0]):
                continue
            for side, start in enumerate(origins):
                plan.append((ordinal, trace, bool(side), Box(start, first, start+length, first+span)))
    if not plan:
        return ()
    area = span*length
    slots = (depth//size)*(span//size)
    count = len(plan)
    keep = 8192 + count*(1024 + 12*area + 768*slots)
    live = scratch + keep + (192 + 32*len(planes))*area + 512*slots*count
    visits = 8192 + count*(8192 + 128*area + 32*len(planes)*(span//size)*length + 512*slots)
    if not work.reserve(Stage.INTERIOR_SCENE_READ, visits, live, retain=keep):
        return ()
    if source is None and (replay is None or len(replay) != count):
        raise ValueError("transverse scan lost measured strips")
    batch = []
    total = 0
    for ix, (ordinal, trace, high, box) in enumerate(plan):
        saved = None if source is not None else replay[ix].original_rgb_hex
        samples = _read_strip(saved, box, True, source)
        strip = TransverseStrip(ordinal, trace, high, box, _rgb_bytes(samples) if source is not None else saved)
        candidates = tuple(_screen(samples if high else samples[:, ::-1], size, depth, local,
                                   broad, planes, stock, scanner))
        batch.append((strip, candidates))
        total += len({(col, j) for i, j, _ in candidates for col in range(i, i+3)})
    cost = total * (4096 + 64*len(planes) + size*size*(768 + 24*len(planes)))
    cost += 2*MAX_CROSS_REGISTERED_RUNS_PER_ROLE*(512 + 128*(total + len(traces)))
    if not work.reserve(Stage.INTERIOR_SCENE_READ, cost, live-keep):
        return tuple(strip for strip, _ in batch)
    return tuple(TransverseStrip(s.ordinal, s.trace, s.high_side, s.box, s.original_rgb_hex,
                                 _contacts(s, candidates, size, local, stock, scanner, planes))
                 for s, candidates in batch)
