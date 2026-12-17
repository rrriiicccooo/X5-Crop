"""Joint transverse stock reads for scans where dark images resemble film base."""

from dataclasses import dataclass
import math

import numpy as np

from ...domain import Box, ObservationId
from .model import (
    NATIVE_CODE, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC, SPATIAL_SUPPORT_REGION_COUNT,
    spatial_support_region_index,
)
from .native_clipped_optical_ordinals import _read_rgb, _rgb_bytes
from .native_compartment_work import NativeCompartmentStage as Stage
from .native_film_material import twice_rgb_medians
from .native_stock_partition import stock_candidate_runs


@dataclass(frozen=True, slots=True)
class TransverseShoulder:
    trace: int
    left_start: int
    right_start: int
    length: int

    def __post_init__(self):
        if not (self.trace >= 0 and self.length > 0 and 0 <= self.left_start < self.left_start + self.length
                < self.right_start):
            raise ValueError("transverse contrast lost its disjoint full kernels")


def _first_bright_run(usable, length):
    if len(usable) < length:
        return None
    limits = np.flatnonzero(np.diff(usable, prepend=False, append=False))
    for first, past in zip(limits[::2], limits[1::2], strict=True):
        if past - first >= length:
            return int(first)
    return None


def _shoulder_range(step, low, high, width, gap):
    reach = math.floor(width / step)
    guard = math.ceil(gap / step)
    return low // step - reach + guard, math.ceil(high / step) + reach - guard


def _paired_shoulders(traces, rows, base, step, low, high, width, gap, broad, colors):
    # Use the full width of a broad kernel. Neither shoulder can use the
    # donor, the unknown rest of its gap or an adjacent possible divider.
    n = math.ceil(broad / step)
    guard = math.ceil(gap / step)
    first, past = low // step - base, math.ceil(high / step) - base
    start, stop = _shoulder_range(step, low, high, width, gap)
    a, b = start - base, first - guard
    c, d = past + guard, stop - base
    if n <= 0 or not 0 <= a < b < first < past < c < d <= rows.shape[1]:
        return ()
    ceiling = 2 * colors.astype(np.int32).max(axis=0)
    selected = []
    regions = [0] * SPATIAL_SUPPORT_REGION_COUNT
    for trace, row in zip(traces, rows, strict=True):
        limit = np.maximum(ceiling, row[first:past].max(axis=0)) + 2 * NATIVE_CODE
        left = _first_bright_run((row[a:b] > limit).all(axis=1), n)
        right = _first_bright_run((row[c:d] > limit).all(axis=1), n)
        if left is not None and right is not None:
            regions[spatial_support_region_index(traces, trace)] += 1
            selected.append(TransverseShoulder(trace, (base+a+left)*step, (base+c+right)*step, n*step))
    return tuple(selected) if min(regions) >= 2 else ()


@dataclass(frozen=True, slots=True)
class InterleavedShoulderRead:
    midpoint_medians_hex: str
    shoulders: tuple[TransverseShoulder, ...]

    def __post_init__(self):
        if (not self.midpoint_medians_hex or len(self.shoulders) < 2 * SPATIAL_SUPPORT_REGION_COUNT
                or any(a.trace >= b.trace for a, b in zip(self.shoulders, self.shoulders[1:]))):
            raise ValueError("incomplete interleaved transverse contrast")


def interleaved_shoulders(source, query, template, stock, colors, intervals, encoded, gap, work, saved):
    """Check the fixed midpoints without letting them create or remove a stock run."""
    traces = query.trace_positions_px
    windows = stock.normal_windows
    if len(intervals) != 1 or not windows or len(traces) < SPATIAL_SUPPORT_REGION_COUNT:
        return None
    scale = query.boundary_axis_scale_px_per_mm.maximum
    step = SPEC.transition_gap_px(scale)
    radius = SPEC.local_window_px(query.trace_axis_scale_px_per_mm.maximum) // 2
    _, low, high = windows[0]
    if step <= 0 or any((a, b) != (low, high) for _, a, b in windows):
        return None
    width = template.frame_width_px.minimum
    first, past = intervals[0]
    start, stop = _shoulder_range(step, low, high, width, gap)
    if not first <= start < stop <= past:
        return None
    count = stop-start
    points = count*(len(traces)-1)
    keep = 8192 + 24*points + 512*len(traces)
    sites = step*(2*radius+1)
    visits = 16384 + (512+64*sites)*points + 128*(len(colors)+len(traces)**2+(past-first)*len(traces))
    if not work.reserve(Stage.STOCK_STRIPE_PLAN, visits,
            keep + 128*(points + count*sites + (past-first)*len(traces) + len(colors)), retain=keep):
        return None
    midpoints = tuple((a+b)//2 for a, b in zip(traces, traces[1:]))
    positions = tuple(sorted((*traces, *midpoints)))
    if any(a+2*radius >= b for a, b in zip(positions, positions[1:])):
        return None
    if source is None:
        if (saved is None or len(saved.midpoint_medians_hex) != 24*points
                or saved.midpoint_medians_hex.strip('0123456789abcdef')):
            return None
        extra = np.frombuffer(bytes.fromhex(saved.midpoint_medians_hex), dtype='<u4').reshape(-1, count, 3)
        if np.any(extra > 2*65535):
            return None
    else:
        extra = np.stack([twice_rgb_medians(source[start*step:stop*step, t-radius:t+radius+1],
                                            count, step, 2*radius+1) for t in midpoints])
    rows = np.empty((len(positions), count, 3), dtype='<u4')
    original = np.frombuffer(bytes.fromhex(encoded), dtype='<u4').reshape(len(traces), past-first, 3)
    rows[::2] = original[:, start-first:stop-first]
    rows[1::2] = extra
    found = _paired_shoulders(positions, rows, start, step, low, high, width, gap,
                               SPEC.broad_material_window_px(scale), colors)
    regions = {spatial_support_region_index(traces, item.trace) for item in found if item.trace in traces}
    if len(regions) != SPATIAL_SUPPORT_REGION_COUNT:
        return None
    return InterleavedShoulderRead(extra.tobytes().hex(), found)


def transverse_plan(query, shape, template, stock, colors, intervals, encoded, gap, work):
    """Only schedule optical measurements. The two shoulders confer no ordinal authority."""
    traces = query.trace_positions_px
    windows = stock.normal_windows
    if len(intervals) != 1 or not windows or template.count < 3:
        return None
    scale = query.boundary_axis_scale_px_per_mm.maximum
    step = SPEC.transition_gap_px(scale)
    radius = SPEC.local_window_px(query.trace_axis_scale_px_per_mm.maximum) // 2
    if step <= 0 or any(a+2*radius >= b for a, b in zip(traces, traces[1:])):
        return None
    first, past = intervals[0]
    size = len(traces) * (past-first)
    facets = len(stock.planes)
    visits = 16384 + 128*(len(windows)+len(colors)+len(traces)**2) + (512+32*facets)*size
    keep = 8192 + 256*(len(traces)+past-first)
    if not work.reserve(Stage.STOCK_STRIPE_PLAN, visits, keep+128*size+128*(past-first)*facets
                        +64*len(colors), retain=keep):
        return None
    rows = np.frombuffer(bytes.fromhex(encoded), dtype="<u4").reshape(len(traces), past-first, 3)
    _, low, high = windows[0]
    if any((a, b) != (low, high) for _, a, b in windows):
        return None
    width = template.frame_width_px.minimum
    shoulders = _paired_shoulders(traces, rows, first, step, low, high, width, gap,
                                  SPEC.broad_material_window_px(scale), colors)
    if not shoulders:
        return None
    # No pooling across adjacent positions. Keep *all* measured runs for replay.
    runs = stock_candidate_runs(query, shape, stock, encoded, minimum_length=4*step, row_intervals=intervals)
    spans = tuple((a, b) for a, b in runs if width <= a < b <= shape[0]-width and b-a <= gap)
    from .native_sustained_stock import sustained_stock_plan
    plan = sustained_stock_plan(query, shape, template, spans, windows, step, first, rows, gap, work)
    return (runs, plan, shoulders) if plan else None


@dataclass(frozen=True, slots=True)
class MatchedStockCell:
    """Independent median comparison for one missing spatial region, without edge authority."""

    ordinal: int
    region: int
    index: int
    parent: ObservationId
    box: Box
    original_rgb_hex: str

    def __post_init__(self):
        if not (self.ordinal >= 1 and 0 <= self.region < SPATIAL_SUPPORT_REGION_COUNT
                and self.index >= 0 and self.box.valid() and self.original_rgb_hex):
            raise ValueError("matched scene cell lost its source identity")


def _matched_limits(windows, pixels, start, local, broad):
    # Retain the extremes of every patch of exactly the target shape,
    # including both offsets when the original donor has even width.
    limits = np.zeros((2, 3))
    length = 2*local+1
    for trace, low, high in windows:
        if not (broad <= trace < pixels.shape[1]-broad and start <= low
                and low+length <= high <= start+len(pixels)):
            return None
        for first in range(low-start, high-start-length+1):
            for i, radius in enumerate((local, broad)):
                patch = pixels[first:first+length, trace-radius:trace+radius+1]
                limits[i] = np.maximum(limits[i], np.median(patch, axis=(0, 1)))
    return limits + 2*NATIVE_CODE


def matched_region_cell(source, query, geometry, cells, indices, colors, observed, context, work, saved):
    stock, cores, blocks, shape, exterior = context
    traces = query.trace_positions_px
    scale = query.trace_axis_scale_px_per_mm.maximum
    local = (SPEC.local_window_px(scale)-1)//2
    broad = (SPEC.broad_material_window_px(scale)-1)//2
    length = 2*local+1
    windows = stock.normal_windows
    n = len(cells)
    plan = 4096+512*(n+len(cores)+len(windows))
    if (not 0 < local < broad or not windows or not work.reserve(Stage.APERTURE_SCENES,
            8192+256*(n*(1+len(traces))+len(cores)*len(windows)), plan)):
        return None
    present = {(parent, box) for box, _, parent in observed}
    missing = []
    for part in geometry.compartments:
        found = {spatial_support_region_index(traces, (box.left+box.right-1)/2)
                 for i in part.witness_indices for parent, box in (cells[i],) if (parent, box) in present}
        missing.extend((part, region) for region in range(SPATIAL_SUPPORT_REGION_COUNT) if region not in found)
    if len(missing) != 1:
        return None
    part, region = missing[0]
    donor = [i for i, (a, b) in enumerate(cores) if all(a <= low < high <= b for _, low, high in windows)]
    if len(donor) != 1:
        return None
    i, = donor
    first, past = cores[i]
    count = sum(b-a-length+1 for _, a, b in windows)
    if count < len(windows) or any(b-a < length for _, a, b in windows):
        return None
    sites = length*(2*broad+1)
    keep = 4096+24*sites
    pixels = (past-first)*shape[1]
    visits = 16384+64*pixels+256*(count+1)*sites+128*n*(1+len(traces))
    if not work.reserve(Stage.APERTURE_SCENES, visits, keep+plan+64*pixels+256*sites, retain=keep):
        return None
    limits = _matched_limits(windows, _read_rgb(blocks[i], (past-first, shape[1])), first, local, broad)
    if limits is None:
        return None
    # No uncertain cell or shared contact may supply this region. Select
    # once using the original medians, then require the same channels to
    # separate from every donor at the broader scale too.
    eligible = set(part.witness_indices)
    lo = 0 if part.ordinal == 1 else cores[part.ordinal-2][1]
    hi = shape[0] if part.ordinal > len(cores) else cores[part.ordinal-1][0]
    for index, (box, parent, color) in zip(indices, colors, strict=True):
        trace = (box.left+box.right-1)//2
        if (index not in eligible or spatial_support_region_index(traces, trace) != region
                or box.width != length or box.height != length or not broad <= trace < shape[1]-broad
                or box.top < lo or box.bottom > hi or np.count_nonzero(np.asarray(color) > limits[0]) < 2):
            continue
        if source is not None:
            block = source[box.top:box.bottom, trace-broad:trace+broad+1]
        else:
            if saved is None:
                return None
            block = _read_rgb(saved.original_rgb_hex, (length, 2*broad+1))
        inner = block[:, broad-local:broad+local+1]
        if not np.array_equal(np.median(inner, axis=(0, 1)), color):
            raise ValueError("matched scene cell changed its original registered median")
        pair = np.asarray((color, np.median(block, axis=(0, 1))))
        if np.any(pair >= exterior-2*NATIVE_CODE) or np.count_nonzero((pair > limits).all(axis=0)) < 2:
            return None
        return MatchedStockCell(part.ordinal, region, index, parent, box, _rgb_bytes(block))
    return None
