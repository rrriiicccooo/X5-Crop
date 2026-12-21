"""Bound the visible film against a dark surround without fitting a common slope."""

from dataclasses import dataclass
import math

import cv2
import numpy as np

from ...domain import FiniteInterval, ObservationId
from .model import BoundaryAxis, NATIVE_CODE, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC
from .native_clipped_optical_ordinals import _read_rgb
from .native_compartment_work import NativeCompartmentStage as Stage
from .native_photo_material_membership import _pack, _unpack
from .native_profile_scan import ProfileBorder
from .native_separated_coverage import FullScanProtection


@dataclass(frozen=True, slots=True)
class SurroundProtection(FullScanProtection):
    source_id: str
    lane_id: str
    width_axis: BoundaryAxis
    source_shape: tuple[int, int]
    intervals: tuple[tuple[FiniteInterval, FiniteInterval], ...]
    domains: tuple[FiniteInterval, ...]
    walls: tuple[FiniteInterval, ...]
    partial_ordinal: int
    departure: ObservationId
    height_ids: tuple[ObservationId, ...]
    height: FiniteInterval
    guard: int

    def __post_init__(self):
        length, normal = self.source_shape
        n = len(self.intervals)
        if (not self.source_id or not self.lane_id or self.guard <= 0 or n < 5
                or len(self.walls) != n-1 or not 2 <= self.partial_ordinal <= n-2
                or not isinstance(self.width_axis, BoundaryAxis) or not isinstance(self.departure, ObservationId)
                or not self.departure or len(self.domains) != n
                or self.domains[0].minimum != -.5 or self.domains[-1].maximum != length-.5
                or any(not a.minimum < b.minimum < a.maximum < b.maximum
                       for a, b in zip(self.domains, self.domains[1:]))
                or len(self.height_ids) != 2 or len(set(self.height_ids)) != 2
                or any(not isinstance(k, ObservationId) or not k or k == self.departure for k in self.height_ids)
                or not 0 < self.height.minimum < self.height.maximum
                or any(not -.5 <= d.minimum <= x.minimum < x.maximum <= d.maximum <= length-.5
                       or not -.5 < y.minimum < y.maximum < normal-.5 or y.width < self.height.maximum
                       for (x, y), d in zip(self.intervals, self.domains, strict=True))
                or any(not a.minimum < b.minimum == w.minimum < w.maximum == a.maximum < b.maximum
                       for (a, _), (b, _), w in zip(self.intervals[:-1], self.intervals[1:], self.walls, strict=True))):
            raise ValueError("interrupted scan requires both complete sides of every shared interval")

    def preserves_originals(self, placement, originals, budgets):
        axis = 0 if self.width_axis == BoundaryAxis.X else 1
        return (FullScanProtection.preserves_originals(self, placement, originals, budgets)
                and all(row.mandatory_source_footprint and all(
                    domain.contains(p[axis]) for p in row.mandatory_source_footprint)
                    for row, domain in zip(originals, self.domains, strict=True)))


@dataclass(frozen=True, slots=True)
class SurroundReference:
    low: tuple[int, int, int]
    high: tuple[int, int, int]
    peak: tuple[int, int, int]


@dataclass(frozen=True, slots=True)
class SurroundRead:
    references: tuple[SurroundReference, ...]
    borders: tuple[ProfileBorder, ...]
    protection: SurroundProtection | None


def _tiles(length, depth, gap):
    stride = SPEC.maximum_streaming_block_pixels//depth-2*gap
    if stride < 1 or min(length, depth) < 2*gap+1:
        raise ValueError("a scanner tile must fit a complete original window")
    for first in range(0, length, stride):
        past = min(first+stride, length)
        # At either end reuse the nearest complete original window, even
        # when the final block has just one output row.
        a = min(max(0, first-gap), length-2*gap-1)
        b = max(min(length, past+gap), 2*gap+1)
        yield first, past, a, b


def _sums(data, gap):
    size = 2*gap+1
    if gap <= 0 or min(data.shape[:2]) < size:
        raise ValueError("incomplete surround window")
    # Only complete original windows, including at tile boundaries.
    return cv2.boxFilter(data, cv2.CV_32S, (size, size), anchor=(0, gap), normalize=False,
                         borderType=cv2.BORDER_CONSTANT)[gap:-gap, :-2*gap]


def _reference(field, depth, gap):
    lo, hi, peak = np.full(3, 65535), np.zeros(3, int), np.zeros(3, int)
    for _, _, a, b in _tiles(len(field), depth, gap):
        patch = np.ascontiguousarray(field[a:b, :depth])
        lo = np.minimum(lo, patch.min(axis=(0, 1)))
        hi = np.maximum(hi, patch.max(axis=(0, 1)))
        peak = np.maximum(peak, _sums(patch, gap).max(axis=(0, 1)))
    return SurroundReference(tuple(map(int, lo)), tuple(map(int, hi)), tuple(map(int, peak)))


def _contrast(walls, blocks, normal, refs, gap, broad):
    # Choose only a channel physically separating every control from
    # every original exterior. No fit, requested crop or score participates.
    size = 2*gap+1
    area = size**2
    if len(refs) != 4 or any(any(not 0 <= lo <= hi <= 65535 or not lo*area <= peak <= hi*area
                                 for lo, hi, peak in zip(r.low, r.high, r.peak, strict=True)) for r in refs):
        raise ValueError("invalid full-strip background extrema")
    floor = np.min([r.low for r in refs], axis=0)-NATIVE_CODE
    ceiling = np.max([r.high for r in refs], axis=0)+NATIVE_CODE
    limit = np.max([r.peak for r in refs], axis=0)+area*NATIVE_CODE
    if floor.min() <= 0 or ceiling.max() >= 65535:
        return None
    inside = np.full(3, area*65535)
    for wall, block in zip(walls, blocks, strict=True):
        data = _read_rgb(block, (len(wall.material), normal))
        for side, view in zip(wall.sides, (data, data[:, ::-1]), strict=True):
            start = side.outer_depths[1]+gap
            if start < 0 or start+broad > normal:
                return None
            values = _sums(np.ascontiguousarray(view[:, start:start+broad]), gap)
            inside = np.minimum(inside, values.min(axis=(0, 1)))
    channel = int(np.argmax(inside-limit))
    if inside[channel]-limit[channel] <= area*NATIVE_CODE:
        return None
    return tuple(map(int, floor)), tuple(map(int, ceiling)), int(limit[channel]), channel


def _border(field, length, depth, contrast, broad, gap, saved):
    floor, ceiling, threshold, channel = contrast
    outside, signal = [], []
    first = np.empty(length, dtype=np.int32)
    run = np.empty(length, dtype=np.int32)
    kernel = np.ones((1, broad), dtype=np.uint8)
    for i, (start, stop, a, b) in enumerate(_tiles(length, depth, gap)):
        n = stop-start
        if field is None:
            if saved is None or min(len(saved.exterior), len(saved.interior)) <= i:
                raise ValueError("missing a full-strip background block")
            raw = _unpack(saved.exterior[i], (n, depth))
            rises = _unpack(saved.interior[i], (n, depth-2*gap)).astype(np.uint8)
        else:
            data = np.ascontiguousarray(field[a:b, :depth])
            raw = cv2.inRange(data[start-a:stop-a], floor, ceiling)
            sums = _sums(data[:, :, channel], gap)
            rows = np.clip(np.arange(start, stop)-a-gap, 0, len(sums)-1)
            rises = (sums[rows] > threshold).astype(np.uint8)
        outside.append(_pack(raw))
        signal.append(_pack(rises))
        # Preserve even an isolated pixel, with a further transition
        # guard. Window coordinates already refer to the outermost pixel.
        departure = np.where(raw.all(axis=1), depth, raw.argmin(axis=1))-gap
        contact = np.where(rises.any(axis=1), rises.argmax(axis=1), depth-2*gap)
        first[start:stop] = np.minimum(departure, contact)
        hits = cv2.erode(rises, kernel, anchor=(0, 0), borderType=cv2.BORDER_CONSTANT, borderValue=0)
        run[start:stop] = np.where(hits.any(axis=1), hits.argmax(axis=1), -1)
    return ProfileBorder(tuple(outside), tuple(signal)), first, run


def _joined(first, run, lo, hi, broad):
    inside = run[lo:hi]
    return (len(inside) > 1 and np.all(inside >= first[lo:hi])
            and np.all(inside-first[lo:hi] <= 2*broad) and np.all(np.abs(np.diff(inside)) < broad))


def _attached(walls, run, side, kernels):
    local, broad, gap = kernels
    for w in walls:
        rows = run[w.first:w.first+len(w.material)]
        low, high = w.sides[side].outer_depths
        # Attach to the measured stock itself, not a filled exterior.
        if (len(rows) != len(w.material) or rows.min() < low-2*gap or rows.max() > high+gap
                or rows.min()+broad < high+gap+local):
            return False
    return True


def _intervals(segment, visible, margins, cores, template):
    # Both halves have a continuous measured majority in this band.
    # Extend each side at the full tilt to the outermost possible film
    # row of either neighbour. Preserve the entire original core too.
    i = segment.ordinal
    low, high = segment.connected_depths
    a, b = segment.core
    mid = (a+b-1)*.5
    angle = math.radians(SPEC.maximum_measurable_line_angle_degrees+1e-9)
    span = visible[i-1:i+1]
    drift = max(0., low-min(y.minimum for y in span), max(y.maximum for y in span)-high)*math.tan(angle)
    shared = FiniteInterval(min(a-.5, mid-drift), max(b-.5, mid+drift))
    spans = tuple(FiniteInterval(x-.5, y-.5) if j != i else shared for j, (x, y) in enumerate(cores, 1))
    left = (margins[0]-.5, *(w.minimum for w in spans))
    right = (*(w.maximum for w in spans), margins[1]-.5)
    if any(b-a < template.frame_width_px.minimum for a, b in zip(left, right, strict=True)):
        return (), ()
    return spans, tuple((FiniteInterval(a, b), y) for a, b, y in zip(left, right, visible, strict=True))


def measure_surround(source, shape, query, template, walls, blocks, segment, height, kernels, work, replay):
    if height is None or height.measured_height_px is None or segment.connected_depths is None:
        return None
    length, normal = shape
    local, broad, gap = kernels
    size = 2*gap+1
    reach = math.ceil(template.pitch_px.maximum-template.frame_width_px.minimum)+2*broad
    sides = tuple(tuple(w.sides[i].prefix_depth for w in walls) for i in (0, 1))
    prefixes = (2*broad, 2*broad, *(min(r)-2*broad for r in sides))
    depths = (reach, reach, *(max(r)+2*broad for r in sides))
    lengths = normal, normal, length, length
    if (not 0 < gap or not size <= local <= broad or min(prefixes) < broad or size**2*65535 >= 2**31
            or any(2*b >= n for b, n in zip((reach, max(depths[2:])), shape, strict=True))
            or max(depths)*size > SPEC.maximum_streaming_block_pixels
            or any(len(w.material) < size for w in walls)):
        return None
    sites = sum(n*d for n, d in zip(lengths, prefixes, strict=True))
    pixels = sum(n*d for n, d in zip(lengths, depths, strict=True))
    # Charge overlapping rows too. Each tile uses at most 2g extra rows.
    overlap = sum(2*gap*d*math.ceil(n/(SPEC.maximum_streaming_block_pixels//d-2*gap))
                  for widths in (prefixes, depths) for n, d in zip(lengths, widths, strict=True))
    labels = sum(len(w.material) for w in walls)
    keep = 65536+pixels+8192*template.count
    cost = 32768+36*sites+48*pixels+64*overlap+128*labels*normal+512*(length+normal)
    live = keep+65536+64*SPEC.maximum_streaming_block_pixels+256*(length+normal)+64*labels*normal
    if not work.reserve(Stage.STOCK_OPTICAL_PREFIX, cost, live, retain=keep):
        return None
    fields = (None,)*4 if source is None else (source.transpose(1, 0, 2), source.transpose(1, 0, 2)[:, ::-1],
                                              source, source[:, ::-1])
    if source is None and replay is None:
        raise ValueError("missing original dark scanner readings")
    refs = (replay.references if source is None else tuple(_reference(f, p, gap)
            for f, p in zip(fields, prefixes, strict=True)))
    contrast = _contrast(walls, blocks, normal, refs, gap, broad)
    borders = []
    def finish(protection=None):
        read = SurroundRead(refs, tuple(borders), protection)
        if source is None and read != replay:
            raise ValueError("dark scanner support changed on replay")
        return read
    if contrast is None:
        return finish()
    margins, visible = [], []
    i = segment.ordinal
    cores = (*segment.cores[:i-1], segment.core, *segment.cores[i-1:])
    pad = local+math.ceil(normal*.5*math.tan(math.radians(SPEC.maximum_measurable_line_angle_degrees)))
    starts, stops = (0, *(x-pad for x, _ in cores)), (*(y+pad for _, y in cores), length)
    if min(starts) < 0 or max(stops) > length:
        return finish()
    for j, field in enumerate(fields):
        saved = None if replay is None or j >= len(replay.borders) else replay.borders[j]
        border, first, run = _border(field, lengths[j], depths[j], contrast, broad, gap, saved)
        borders.append(border)
        if first.min() < prefixes[j]:
            return finish()
        if j < 2:
            if not _joined(first, run, query.trace_positions_px[0], query.trace_positions_px[-1]+1, broad):
                return finish()
            margins.append(int(first.min()))
        else:
            if (not _joined(first, run, margins[0]+2*broad, length-margins[1]-2*broad, broad)
                    or not _attached(walls, run, j-2, kernels)):
                return finish()
            visible.append(tuple(int(first[x:y].min()) for x, y in zip(starts, stops, strict=True)))
    bands = tuple(FiniteInterval(a-.5, normal-b-.5) for a, b in zip(*visible, strict=True))
    spans, intervals = _intervals(segment, bands, (margins[0], length-margins[1]), cores, template)
    domains = tuple(FiniteInterval(x-.5, y-.5) for x, y in zip(starts, stops, strict=True))
    if (not intervals or any(y.width < height.measured_height_px.maximum or x.minimum < d.minimum
                             or x.maximum > d.maximum for (x, y), d in zip(intervals, domains, strict=True))):
        return finish()
    return finish(SurroundProtection(work.source_id, query.lane_id, query.boundary_axis, shape, intervals,
        domains, spans, i, segment.departure, height.observation_ids, height.measured_height_px, local//2))
