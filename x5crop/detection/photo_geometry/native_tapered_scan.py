"""Bound all visible film with four connected, measured scanner contacts."""

from dataclasses import dataclass
import math

import cv2
import numpy as np
from scipy.ndimage import label

from ...domain import FiniteInterval, ObservationId
from ...formats import OUTPUT_PROTECTION_SPEC
from .model import BoundaryAxis, NATIVE_CODE, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC
from .native_compartment_work import NativeCompartmentStage as Stage
from .native_profile_scan import ProfileBorder, _border
from .native_separated_coverage import FullScanProtection
from .native_seam_coverage import VisibleSeam
from .native_strip_scan import strip_background
from .native_wall_contacts import WallContactDivision, validate_divisions


def _column_ranges(spans, partial_ordinal, length, maximum_width):
    """Cover the union of *all* fixed windows containing each measured span.

    If [a,b] must fit in a window of width <= W, its left cannot precede
    b-W or its right exceed a+W. Keep even an over-wide span for Review.
    Include the two touching pixel cells, including exact half-pixel ties.
    """
    columns = []
    for x in spans:
        low = min(x.minimum, x.maximum-maximum_width)
        high = max(x.maximum, x.minimum+maximum_width)
        columns.append((max(0, math.ceil(low-.5)), min(length, math.floor(high+.5)+1)))
    # No complete through wall here. Neither side may exclude *any*
    # profile observation that could apply to the other photograph.
    i = partial_ordinal-1
    a, b = columns[i:i+2]
    columns[i] = columns[i+1] = (min(a[0], b[0]), max(a[1], b[1]))
    return tuple(columns)


@dataclass(frozen=True, slots=True)
class ThroughStockColumns:
    """One bit per complete material column between the two measured scanner contacts."""
    first: int
    columns: str

    def __post_init__(self):
        if (type(self.first) is not int or self.first < 0 or not isinstance(self.columns, str)
                or not self.columns or set(self.columns)-{"0", "1"}):
            raise ValueError("invalid full-height stock columns")

    def prediction_guard(self, x, guard, end):
        """Keep the entire center pixel and every column with even one unexplained pixel."""
        start, past = math.ceil(x-guard-.5), math.floor(x+guard+.5)+1
        if start < self.first or past > self.first+len(self.columns):
            return None
        a, b = math.ceil(x-.5), math.floor(x+.5)+1
        if '0' in self.columns[a-self.first:b-self.first]:
            return None
        field = self.columns[start-self.first:past-self.first]
        if end:
            last = max(b-1, start+field.rfind('0'))
            if last+.5 < x+guard:
                return FiniteInterval(x-guard, last+.5)
        else:
            missing = field.find('0')
            first = a if missing < 0 else min(a, start+missing)
            if first-.5 > x-guard:
                return FiniteInterval(first-.5, x+guard)
        return None


def _through_stock(wall, traces):
    # The registered wall already includes the two verified exterior contacts.
    # Its original, unextended interior must span every measured photo trace.
    lo, hi = getattr(wall, "original_stock_columns", (0, 0))
    if len(traces) < 3 or not 0 <= lo <= traces[0] < traces[-1] < hi <= wall.material.shape[1]:
        return None
    a, b = math.ceil(wall.support.minimum+.5), math.floor(wall.support.maximum+.5)
    if not wall.first <= a < b <= wall.first+len(wall.material):
        return None
    full = wall.material[a-wall.first:b-wall.first].all(axis=1)
    return ThroughStockColumns(a, "".join("1" if value else "0" for value in full))


@dataclass(frozen=True, slots=True)
class TaperedScanProtection(FullScanProtection):
    source_id: str
    lane_id: str
    width_axis: BoundaryAxis
    source_shape: tuple[int, int]
    intervals: tuple[tuple[FiniteInterval, FiniteInterval], ...]
    height_ids: tuple[ObservationId, ...]
    height: FiniteInterval
    terminals: tuple[ObservationId, ObservationId]
    partial_ordinal: int
    shared: FiniteInterval
    guard: int
    maximum_width_px: float
    column_ranges: tuple[tuple[int, int], ...]
    through_stock: tuple[ThroughStockColumns | None, ...]
    contact_divisions: tuple[WallContactDivision, ...] = ()
    visible_seam: VisibleSeam | None = None

    def __post_init__(self):
        validate_divisions(self, self.partial_ordinal)
        length, normal = self.source_shape
        if (len(self.through_stock) != len(self.intervals)-1
                or not 1 <= self.partial_ordinal <= len(self.through_stock)
                or self.through_stock[self.partial_ordinal-1] is not None
                or any(w is not None and w.first+len(w.columns) > length for w in self.through_stock)):
            raise ValueError("full-height stock lost the original wall or partial gap")
        if (not self.source_id or not self.lane_id or self.guard <= 0 or len(self.intervals) < 4
                or not 1 <= self.partial_ordinal < len(self.intervals)
                or len(self.terminals) != 2 or len(self.height_ids) != 2
                or len(set(self.terminals+self.height_ids)) != 4
                or not 0 < self.height.minimum < self.height.maximum
                or not 0 < self.maximum_width_px < math.inf
                or any(not -.5 < x.minimum < x.maximum < length-.5 or y.width < self.height.maximum
                       or not -.5 < y.minimum < y.maximum < normal-.5 for x, y in self.intervals)
                or self.column_ranges != _column_ranges((x for x, _ in self.intervals), self.partial_ordinal,
                                                        length, self.maximum_width_px)
                or self.intervals[self.partial_ordinal-1][1] != self.intervals[self.partial_ordinal][1]
                or any(a.minimum >= b.minimum or a.maximum >= b.maximum
                       for (a, _), (b, _) in zip(self.intervals, self.intervals[1:]))
                or any(not x.minimum <= self.shared.minimum < self.shared.maximum <= x.maximum
                       for x, _ in self.intervals[self.partial_ordinal-1:self.partial_ordinal+1])):
            raise ValueError("scanner coverage lost an end, a contact, or either side of the partial gap")

    def covers_windows(self, outputs):
        axis = int(self.width_axis == BoundaryAxis.Y)
        return (len(outputs) == len(self.column_ranges) and all(
            row.fixed_size.maximum_width_px <= self.maximum_width_px
            and row.required_source_footprint
            and all(a-.5 <= p[axis] <= b-.5 for p in row.required_source_footprint)
            for row, (a, b) in zip(outputs, self.column_ranges, strict=True)))


@dataclass(frozen=True, slots=True)
class TaperedScanRead:
    borders: tuple[ProfileBorder, ...]
    protection: TaperedScanProtection | None


def _connected_contact(first, starts, offset, broad, gap):
    """Require one through component of actual g-pixel runs. No closing or gap filling."""
    if (len(first) < 2 or first.min() < offset
            or first.max()+broad+gap > offset+starts.shape[1]):
        return None
    return _spanning_contact(first, starts, offset, broad, gap, 0, len(first))


def _spanning_contact(first, starts, offset, broad, gap, begin, past):
    """The unique original component reaching both ends of a required field."""
    x = np.arange(starts.shape[1])+offset
    starts &= (x >= first[:, None]) & (x <= first[:, None]+broad)
    ids, _ = label(starts)
    through = np.intersect1d(ids[begin], ids[past-1])
    through = through[through != 0]
    if len(through) != 1:
        return None
    # Recover exactly the original pixels of those runs, including
    # the last g-1 sites. Each marked pixel has an original dark sample.
    return cv2.dilate((ids == through[0]).astype(np.uint8), np.ones((1, gap), dtype=np.uint8),
                      anchor=(gap-1, 0), borderType=cv2.BORDER_CONSTANT, borderValue=0)


def _bonded(component, start, offset, walls, side, local):
    """Every wall row must share a strict majority of a local kernel with the through component."""
    for w in walls:
        mask = w.material[:, ::-1] if side else w.material
        low, last = w.sides[side].outer_depths
        i = w.first-start
        if (i < 0 or i+len(mask) > len(component) or not offset <= low <= last
                or last+local > min(offset+component.shape[1], mask.shape[1])):
            return False
        overlap = component[i:i+len(mask), low-offset:last+local-offset] & mask[:, low:last+local]
        sums = np.zeros((len(mask), overlap.shape[1]+1), dtype=np.int32)
        np.cumsum(overlap, axis=1, out=sums[:, 1:])
        if np.any((sums[:, local:]-sums[:, :-local]).max(axis=1)*2 <= local):
            return False
    return True


def _end_bond(component, start, offset, box, length, high, gap):
    a, b = (length-box.bottom, length-box.top) if high else (box.top, box.bottom)
    if (not start <= box.left < box.right <= start+len(component)
            or not offset <= a < b <= offset+component.shape[1]):
        return False
    actual = component[box.left-start:box.right-start, a-offset:b-offset]
    return bool(np.all(np.count_nonzero(actual, axis=1) >= gap))


def measure_tapered_scan(source, shape, query, template, walls, rim, ends, partial, partition, kernels, work, replay):
    if (not rim or rim.measured_height_px is None or len(ends) != 2 or not all(e.face for e in ends)
            or tuple(e.high for e in ends) != (False, True) or len(walls)+2 != template.count
            or len(partition.compartments) != template.count or template.direction != 1):
        return None
    length, normal = shape
    local, broad, gap = kernels
    floor, ceiling, base = strip_background(walls)
    tips = ends[0].face.stock.top, length-ends[1].face.stock.bottom
    offsets = (*(d-2*broad for d in tips), *(d-broad for d in base))
    depths = (*(d+2*broad for d in tips), *(max(w.sides[i].prefix_depth for w in walls)+2*broad for i in (0, 1)))
    sizes = normal, normal, length, length
    if (min(offsets) <= gap or sum(depths[:2]) >= length or sum(depths[2:]) >= normal
            or max(depths) > SPEC.maximum_streaming_block_pixels or min(floor) <= NATIVE_CODE):
        return None
    prefix = sum(n*d for n, d in zip(sizes, offsets, strict=True))
    areas = tuple(n*(d-o) for n, d, o in zip(sizes, depths, offsets, strict=True))
    wall_rows = sum(len(w.material) for w in walls)
    keep = 32768+prefix+sum(areas)+4096*template.count+8*wall_rows
    visits = (16384+12*prefix+64*sum(areas)+256*(length+normal)+template.count*(512+4*length)
              + (normal+64)*wall_rows
              +64*sum(len(w.material)*(local+b-a) for w in walls for a, b in (s.outer_depths for s in w.sides)))
    memory = keep+65536+64*SPEC.maximum_streaming_block_pixels+32*max(areas)+256*(length+normal)
    if not work.reserve(Stage.STOCK_CONNECTED_PREFIX, visits, memory, retain=keep):
        return None
    borders, limits, profiles = [], [], []
    for i, (n, offset, depth) in enumerate(zip(sizes, offsets, depths, strict=True)):
        field = None
        if source is not None:
            field = source.transpose(1, 0, 2) if i < 2 else source
            if i % 2:
                field = field[:, ::-1]
        saved = None if replay is None or i >= len(replay.borders) else replay.borders[i]
        hits = np.empty((n, depth-offset), dtype=bool)
        border, first, _ = _border(field, n, offset, depth, floor, ceiling, gap, saved, starts=hits)
        borders.append(border)
        limits.append(int(first.min()))
        if i >= 2:
            profiles.append(first)
        start, stop = ((query.trace_positions_px[0], query.trace_positions_px[-1]+1) if i < 2 else
                       (limits[0]+2*broad, length-limits[1]-2*broad))
        if limits[-1] < offset or not 0 <= start < stop <= n:
            return TaperedScanRead(tuple(borders), None)
        body = _connected_contact(first[start:stop], hits[start:stop], offset, broad, gap)
        if (body is None or (not _end_bond(body, start, offset, ends[i].face.stock, length, i, gap) if i < 2
                             else not _bonded(body, start, offset, walls, i-2, local))):
            return TaperedScanRead(tuple(borders), None)
        del body, hits
    # Only the two unbounded source faces may use the measured scanner
    # margins. Preserve every interior partition and the whole shared span.
    spans = []
    for part in partition.compartments:
        span = part.source_normal_extent_px
        low = limits[0]-.5-gap if part.ordinal == 1 else span.minimum
        high = length-.5-limits[1]+gap if part.ordinal == template.count else span.maximum
        if high-low < template.frame_width_px.minimum:
            return TaperedScanRead(tuple(borders), None)
        spans.append(FiniteInterval(low, high))
    width = template.frame_width_px.maximum*OUTPUT_PROTECTION_SPEC.maximum_protected_span_ratio
    columns = _column_ranges(spans, partial.ordinal, length, width)
    intervals = []
    for span, (a, b) in zip(spans, columns, strict=True):
        if a >= b:
            return TaperedScanRead(tuple(borders), None)
        top, bottom = (int(p[a:b].min()) for p in profiles)
        if normal-bottom-top+2*gap < rim.measured_height_px.maximum:
            return TaperedScanRead(tuple(borders), None)
        intervals.append((span, FiniteInterval(top-.5-gap, normal-.5-bottom+gap)))
    through = [_through_stock(w, query.trace_positions_px) for w in walls]
    through.insert(partial.ordinal-1, None)
    scan = TaperedScanProtection(work.source_id, query.lane_id, query.boundary_axis, shape, tuple(intervals),
                                  rim.observation_ids, rim.measured_height_px, tuple(e.edge_id for e in ends),
                                  partial.ordinal, partial.shared, local//2, width, columns, tuple(through))
    return TaperedScanRead(tuple(borders), scan)
