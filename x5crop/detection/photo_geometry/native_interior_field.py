"""Retain the complete film between measured scanner contacts, including one unobserved slot."""

from dataclasses import dataclass

import numpy as np

from ...domain import Box, FiniteInterval, ObservationId
from .model import BoundaryAxis, NATIVE_CODE, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC
from .native_compartment_work import NativeCompartmentStage as Stage
from .native_profile_scan import ProfileBorder, _border
from .native_scan_sections import ScanSection, scan_sections
from .native_separated_coverage import FullScanProtection
from .native_strip_scan import strip_background
from .native_tapered_scan import _connected_contact, _end_bond


@dataclass(frozen=True, slots=True)
class InteriorFieldProtection(FullScanProtection):
    source_id: str
    lane_id: str
    width_axis: BoundaryAxis
    source_shape: tuple[int, int]
    intervals: tuple[tuple[FiniteInterval, FiniteInterval], ...]
    height_ids: tuple[ObservationId, ...]
    height: FiniteInterval
    terminals: tuple[ObservationId, ...]
    reserved: int
    guard: int
    # Exterior cuts on all paired original transverse tracks in the independently sized photo.
    cuts: tuple[tuple[int, float, float], ...]
    # Deepest upper and shallowest lower positive positions, including the entire kernel and tilt.
    inside: FiniteInterval

    def __post_init__(self):
        length, normal = self.source_shape
        if (not self.source_id or not self.lane_id or type(self.reserved) is not int
                or not 3 < self.reserved < len(self.intervals)
                or type(self.guard) is not int or self.guard <= 0
                or len(self.terminals) != 2 or len(self.height_ids) != 2
                or len(set(self.terminals+self.height_ids)) != 4
                or any(not isinstance(k, ObservationId) or not k for k in self.terminals+self.height_ids)
                or not 0 < self.height.minimum < self.height.maximum
                or any(not -.5 < x.minimum < x.maximum < length-.5
                       or not -.5 < y.minimum < y.maximum < normal-.5
                       or y != self.intervals[0][1] or y.width < self.height.maximum for x, y in self.intervals)
                or any(a.minimum >= b.minimum or a.maximum >= b.maximum
                       for (a, _), (b, _) in zip(self.intervals, self.intervals[1:]))
                or len(self.cuts) < 2 or tuple(t for t, _, _ in self.cuts) != tuple(sorted({t for t, _, _ in self.cuts}))
                or any(type(t) is not int or not self.intervals[1][0].contains(t)
                       or not -.5 < a < self.inside.minimum < self.inside.maximum < b < normal-.5
                       for t, a, b in self.cuts)):
            raise ValueError("the complete scanner field requires two measured ends and independent inner contacts")


@dataclass(frozen=True, slots=True)
class InteriorFieldRead:
    borders: tuple[ProfileBorder, ...]
    protection: InteriorFieldProtection | None
    sections: tuple[ScanSection, ...] = ()

    def __post_init__(self):
        if not 1 <= len(self.borders) <= 4 or self.protection is not None and len(self.borders) != 4:
            raise ValueError("an interior scan must retain every attempted border")


def _stock_targets(walls, side, last, local):
    """Find the first stock majority in each ORIGINAL row before the first measured photo trace."""
    rows = []
    for wall in walls:
        a, b = wall.original_stock_columns
        mask = wall.material
        if side:
            a, b = mask.shape[1]-b, mask.shape[1]-a
            mask = mask[:, ::-1]
        if not 0 <= a <= last < b <= mask.shape[1] or last-a < local:
            return ()
        strip = mask[:, a:last]
        sums = np.zeros((len(mask), strip.shape[1]+1), np.int32)
        np.cumsum(strip, axis=1, out=sums[:, 1:])
        solid = 2*(sums[:, local:]-sums[:, :-local]) > local
        if not solid.any(axis=1).all():
            return ()
        rows.append((wall.first, a+local+solid.argmax(axis=1)))
    return tuple(rows)


def _attached_rows(starts, body, first, offset, targets, gap, local):
    """Start inside the unique fringe component. No skipped bright pixel en route to the stock."""
    for row, stops in targets:
        i = row-first
        if i < 0 or i+len(stops) > len(body):
            return False
        connected = body[i:i+len(stops)]
        if not connected.any(axis=1).all():
            return False
        left = connected.argmax(axis=1)
        right = stops-offset
        if np.any(left > right-local) or np.any(right > starts.shape[1]):
            return False
        k = np.arange(starts.shape[1])
        path = (k >= left[:, None]) & (k <= (right-gap)[:, None])
        if not starts[row:row+len(stops)][path].all():
            return False
    return True


def _tips(order, length, normal, local, gap):
    face = order.terminals[0].face
    end = order.transverse_end
    stop = end.stock_depth[1]
    a, b = (length-stop, length-stop+local) if end.high else (stop-local, stop)
    other = Box(normal//2-gap, a, normal//2+gap+1, b)
    return (face.stock, other) if end.high else (other, face.stock)


def measure_interior_field(source, shape, query, template, order, walls, partition, traces, kernels, work, replay):
    if order.local_limit is None or order.size is None or not order.size.complete or len(walls)+1 != template.count:
        return None
    length, normal = shape
    local, broad, gap = kernels
    original = query.trace_positions_px
    if not 0 < gap < local < broad or not original or not traces:
        return None
    count = template.count
    sides = original[0], normal-1-original[-1]
    rows = sum(len(w.material) for w in walls)
    height = order.size.height
    sites = len(height.rays)+len(traces)+count
    planned = rows*(sum(sides)+2)
    cache = 8192+64*rows+256*sites
    if min(sides) < local or not work.reserve(Stage.STOCK_CONNECTED_PREFIX,
            8192+32*planned+256*sites, cache+32*planned):
        return None
    targets = tuple(_stock_targets(walls, i, last, local) for i, last in enumerate(sides))
    if not all(targets):
        return None
    tips = _tips(order, length, normal, local, gap)
    ends = tips[0].top, length-tips[1].bottom
    floor, ceiling, base = strip_background(walls)
    offsets = (*(d-2*broad for d in ends), *(d-broad for d in base))
    depths = (*(d+2*broad for d in ends), *(max(max(w.sides[i].prefix_depth for w in walls)+2*broad,
              max(int(d.max()) for _, d in targets[i])) for i in (0, 1)))
    if (min(offsets) <= gap or sum(depths[:2]) >= length or sum(depths[2:]) >= normal
            or max(depths) > SPEC.maximum_streaming_block_pixels or min(floor) <= NATIVE_CODE):
        return None
    sizes = normal, normal, length, length
    prefix = sum(n*o for n, o in zip(sizes, offsets, strict=True))
    areas = tuple(n*(d-o) for n, d, o in zip(sizes, depths, offsets, strict=True))
    keep = 32768+prefix+sum(areas)+4096*count+256*sites
    visits = 16384+12*prefix+64*sum(areas)+256*(length+normal)+32*rows*max(depths)+256*sites
    space = cache+keep+65536+64*SPEC.maximum_streaming_block_pixels+32*max(areas)+256*(length+normal)
    if not work.reserve(Stage.STOCK_CONNECTED_PREFIX, visits, space, retain=keep):
        return None
    borders, limits, profiles = [], [], []
    for i, (n, offset, depth) in enumerate(zip(sizes, offsets, depths, strict=True)):
        field = None if source is None else source.transpose(1, 0, 2) if i < 2 else source
        if field is not None and i % 2:
            field = field[:, ::-1]
        saved = None if replay is None or i >= len(replay.borders) else replay.borders[i]
        hits = np.empty((n, depth-offset), dtype=bool)
        border, first, _ = _border(field, n, offset, depth, floor, ceiling, gap, saved, starts=hits)
        borders.append(border)
        limits.append(int(first.min()))
        a, b = ((original[0], original[-1]+1) if i < 2 else
                (limits[0]+2*broad, length-limits[1]-2*broad))
        if limits[-1] < offset or not 0 <= a < b <= n:
            return InteriorFieldRead(tuple(borders), None)
        body = _connected_contact(first[a:b], hits[a:b].copy(), offset, broad, gap)
        if body is None or (not _end_bond(body, a, offset, tips[i], length, i, gap) if i < 2 else
                            not _attached_rows(hits, body, a, offset, targets[i-2], gap, local)):
            return InteriorFieldRead(tuple(borders), None)
        if i >= 2:
            profiles.append(first)
        del hits, body
    band = FiniteInterval(limits[2]-.5-gap, normal-.5-limits[3]+gap)
    bounds = []
    for part in partition.compartments:
        span = part.source_normal_extent_px
        low = limits[0]-.5-gap if part.ordinal == 1 else span.minimum
        high = length-.5-limits[1]+gap if part.ordinal == count else span.maximum
        if part.ordinal == order.plan.ordinal:
            # Neither probe locates the hidden exposure. Retain the complete original dark run.
            start, past = order.plan.runs[part.ordinal-2]
            low, high = min(low, start-.5), max(high, past-.5)
        if high-low < template.frame_width_px.minimum or band.width < height.measured_height_px.maximum:
            return InteriorFieldRead(tuple(borders), None)
        bounds.append((FiniteInterval(low, high), band))
    tracks = frozenset(traces)
    paired = tuple(r.trace for r in height.rays if r.trace in tracks and r.top.position_px and r.bottom.position_px)
    cuts = tuple((x, int(profiles[0][x])-.5, normal-.5-int(profiles[1][x])) for x in paired)
    top = max(r.top.position_px.maximum for r in height.rays if r.top.position_px)
    bottom = normal-1-max(r.bottom.position_px.maximum for r in height.rays if r.bottom.position_px)
    if (len(cuts) < 2 or any(not bounds[1][0].contains(x) or not a < top < bottom < b for x, a, b in cuts)
            or any(a.minimum >= b.minimum or a.maximum >= b.maximum for (a, _), (b, _) in zip(bounds, bounds[1:]))):
        return InteriorFieldRead(tuple(borders), None)
    protection = InteriorFieldProtection(work.source_id, query.lane_id, query.boundary_axis, shape, tuple(bounds),
        height.observation_ids, height.measured_height_px, (order.terminals[0].edge_id, order.local_limit.edge_id),
        order.plan.ordinal, local//2, cuts, FiniteInterval(top, bottom))
    reserved = order.plan.ordinal-1
    sections = scan_sections(work, template, shape, tuple(x for x, _ in bounds), profiles, gap,
                             joined=(reserved-1, reserved, reserved+1))
    return InteriorFieldRead(tuple(borders), protection, sections)
