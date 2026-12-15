"""Bound the visible film with two source-measured rails on a variable RGB exterior."""

from dataclasses import dataclass
import math

import cv2
import numpy as np
from scipy.ndimage import label, maximum_filter1d

from ...domain import FiniteInterval, ObservationId
from .model import BoundaryAxis, NATIVE_CODE, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC
from .native_contact_separator_model import NativeOpticalRailSide
from .native_exterior_contrast import outward_stock_contacts
from .native_photo_material_membership import _pack, _unpack


@dataclass(frozen=True, slots=True)
class OpticalExteriorPlan:
    source_id: str
    lane_id: str
    width_axis: BoundaryAxis
    contact_id: ObservationId
    source_normal_length: int
    source_trace_length: int
    stock_traces: FiniteInterval
    required_photo_traces: FiniteInterval
    protected_trace_windows: tuple[tuple[int, int], ...]
    kernels: tuple[int, int, int]
    rails: tuple[NativeOpticalRailSide, NativeOpticalRailSide]
    maximum_terminal_columns: int

    @property
    def cell_stride(self):
        return 2 * self.kernels[1]

    @property
    def cell_count(self):
        return self.source_trace_length // self.cell_stride

    @property
    def row_counts(self):
        _, long, gap = self.kernels
        return tuple(side.outer_depths[1] + 2 * (long + gap) for side in self.rails)

    @property
    def terminal_value_visit_rate(self):
        return 16 * self.source_normal_length

    @property
    def exterior_rgb_maximum(self):
        return tuple(min(65535, max(pair) + NATIVE_CODE)
                     for pair in zip(*(rail.outward_rgb_maximum for rail in self.rails), strict=True))

    @property
    def rail_value_visit_bound(self):
        short, _, _ = self.kernels
        raw_width = sum(past - first for first, past in self.protected_trace_windows)
        raw_visits = 8 if self.width_axis == BoundaryAxis.X else 14
        return (raw_visits * raw_width * sum(side.prefix_depth for side in self.rails)
                + (160 + 4 * short) * self.cell_count * sum(self.row_counts))

    @property
    def value_visit_bound(self):
        return self.rail_value_visit_bound + self.terminal_value_visit_rate * self.maximum_terminal_columns

    @property
    def temporary_byte_bound(self):
        rows = max(self.row_counts)
        return 48 * self.source_normal_length * 64 + 32 * self.cell_count * rows + 64 * self.source_trace_length + 65536


@dataclass(frozen=True, slots=True)
class OpticalExteriorObservation:
    plan: OpticalExteriorPlan
    signed_cut_masks_hex: tuple[str, str]
    first_connected_cuts_hex: tuple[str, str]
    original_prefix_lengths_hex: tuple[str, str]
    terminal_rgb_ranges: tuple[tuple[tuple[int, int, int], tuple[int, int, int]], ...]

    @property
    def retained_byte_bound(self):
        return 8192 + sum(map(len, (
            *self.signed_cut_masks_hex, *self.first_connected_cuts_hex, *self.original_prefix_lengths_hex)))


@dataclass(frozen=True, slots=True)
class OpticalExteriorRead:
    frame_ordinal: int
    anchor_ordinal: int
    plan: OpticalExteriorPlan
    observation: OpticalExteriorObservation | None
    applied_frame_ordinals: tuple[int, ...]

    def __post_init__(self):
        if (type(self.frame_ordinal) is not int or not 0 < self.frame_ordinal == self.anchor_ordinal
                or not isinstance(self.plan, OpticalExteriorPlan)
                or self.observation is None and self.applied_frame_ordinals
                or self.observation is not None and (
                    not isinstance(self.observation, OpticalExteriorObservation) or self.observation.plan != self.plan)
                or self.applied_frame_ordinals != tuple(sorted(set(self.applied_frame_ordinals)))
                or any(type(ordinal) is not int or ordinal < self.frame_ordinal for ordinal in self.applied_frame_ordinals)):
            raise ValueError("optical exterior read lost its source plan or applied frames")

    @property
    def retained_byte_bound(self):
        return 8192 + (0 if self.observation is None else self.observation.retained_byte_bound)


@dataclass(frozen=True, slots=True)
class OpticalFrameProtection:
    plan: OpticalExteriorPlan
    protected_trace_interval_px: FiniteInterval
    protected_normal_interval_px: FiniteInterval


def optical_exterior_plan(batch, reads, source_id, photo_spans, maximum_visits):
    from .native_contact_separator import NativeContactSeparatorRead

    scope = batch.frame_scopes[0]
    domain = scope.domain
    normal, traces = ((domain.source_extent.height, domain.source_extent.width) if domain.width_axis == BoundaryAxis.X
                      else (domain.source_extent.width, domain.source_extent.height))
    coordinates = tuple(trace for frame in batch.frame_scopes for trace in frame.registered_trace_coordinates_px)
    if not coordinates:
        return None
    required = FiniteInterval(min(coordinates), max(coordinates))
    windows = tuple(_trace_window(span) for span in photo_spans)
    if not windows or not all(0 <= first < past <= traces for first, past in windows):
        return None
    for read in reads:
        if (not isinstance(read, NativeContactSeparatorRead) or read.refutation is None
                or len(read.refutation.optical_rail_sides) != 2
                or (read.plan.source_id, read.plan.lane_id, read.plan.width_axis, read.plan.source_shape)
                != (source_id, scope.original_top_query.lane_id, domain.width_axis, (traces, normal))
                or (read.refutation.source_id, read.refutation.lane_id, read.refutation.query_id, read.refutation.contact_id)
                != (source_id, read.plan.lane_id, read.plan.query_id, read.plan.contact_id)):
            continue
        proof = read.refutation
        short, long, gap = read.plan.exterior_kernels
        if not (0 < gap < short < long and long >= 2
                and 0 <= round(proof.guaranteed_stock_interval.center) < traces // (2 * long) * (2 * long)):
            continue
        args = (source_id, read.plan.lane_id, domain.width_axis, proof.contact_id, normal, traces,
                proof.guaranteed_stock_interval, required, windows, read.plan.exterior_kernels, proof.optical_rail_sides)
        bare = OpticalExteriorPlan(*args, 0)
        allowance = (maximum_visits - bare.rail_value_visit_bound) // bare.terminal_value_visit_rate
        if (allowance > 1 and sum(bare.row_counts) < normal and bare.cell_count > 2
                and all(SPEC.transition_gap_px(q.boundary_axis_scale_px_per_mm.maximum) <= side.prefix_depth
                        for q, side in zip((scope.original_top_query, scope.original_bottom_query), bare.rails, strict=True))):
            return OpticalExteriorPlan(*args, min(traces, allowance, 2 * max(bare.row_counts)))
    return None


def _trace_window(span):
    return math.floor(span.minimum + .5), math.ceil(span.maximum + .5)


def connected_rail_ranges(plan, masks, *, additional_anchors=(), components=None):
    _, long, gap = plan.kernels
    stride = plan.cell_stride
    x = round(plan.stock_traces.center) // stride
    ranges, first_cuts = [], []
    for side, (cuts, rail, rows) in enumerate(zip(masks, plan.rails, plan.row_counts, strict=True)):
        margin = long + gap
        if cuts.shape != (rows, plan.cell_count) or cuts[:margin].any() or cuts[rows - margin + 1:].any():
            return None
        low, high = rail.outer_depths
        expanded = maximum_filter1d(cuts, size=2 * gap + 1, axis=0, mode="constant")
        shapes, _ = label(expanded, structure=np.ones((3, 3), dtype=bool))
        roots = set(shapes[low:high + 1, x]) - {0}
        if len(roots) != 1:
            return None
        attached = (shapes == roots.pop()) & cuts
        for interval, sides in additional_anchors:
            column = round(interval.center) // stride
            near, far = sides[side].outer_depths
            if (not 0 <= column < plan.cell_count
                    or not attached[max(0, near - gap):min(rows, far + gap + 1), column].any()):
                return None
        supported = attached.any(axis=0)
        cols = np.flatnonzero(supported)
        if (not cols.size or cols.size != cols[-1] - cols[0] + 1
                or not (cols[0] * stride <= plan.required_photo_traces.minimum
                        <= plan.required_photo_traces.maximum < (cols[-1] + 1) * stride)):
            return None
        ranges.append((int(cols[0]), int(cols[-1])))
        if components is not None:
            components.append(attached)
        first_cuts.append(np.where(supported, attached.argmax(axis=0), rows).astype("<u4"))
    left, right = zip(*ranges, strict=True)
    if max(left) - min(left) > 1 or max(right) - min(right) > 1:
        return None
    return (min(left), max(right)), tuple(first_cuts)


def _connected_rails(plan, masks):
    observed = connected_rail_ranges(plan, masks)
    if observed is None:
        return None
    (left, right), first_cuts = observed
    stride = plan.cell_stride
    # Keep the whole original tile at each bend around the short side.
    first, past = (left - 1) * stride, (right + 2) * stride
    if not 0 < first < past < plan.source_trace_length:
        return None
    if first + plan.source_trace_length - past > plan.maximum_terminal_columns:
        return None
    return (first, past), first_cuts


def _write_signed_cuts(masks, medians, first, row_count, kernels):
    short, long, gap = kernels
    for column, rgb in enumerate(medians.transpose(1, 0, 2), first):
        cuts = outward_stock_contacts(rgb[::-1], short, long, gap)
        masks[row_count - cuts, column] = True


def _signed_cuts(source, plan, row_count, *, observed_medians=None, cell_interval=None, subdivisions=4):
    short, long, gap = plan.kernels
    stride = plan.cell_stride
    first_cell, past_cell = (0, plan.cell_count) if cell_interval is None else cell_interval
    cells = past_cell - first_cell
    masks = np.zeros((row_count, cells), dtype=bool)
    offsets = np.arange(1, subdivisions) * stride // subdivisions
    for first in range(0, cells, 32):
        past = min(first + 32, cells)
        original = source[:row_count, (first + first_cell) * stride:(past + first_cell) * stride]
        rays = original.reshape(row_count, past - first, stride, 3)[:, :, offsets]
        median = np.median(rays, axis=2).astype(np.int32)
        if observed_medians is not None:
            observed_medians.append(median.astype("<u2").tobytes().hex())
        _write_signed_cuts(masks, median, first, row_count, (short, long, gap))
    return masks


def replay_optical_signed_cuts(groups, plan, rows, *, cell_count=None):
    cells = plan.cell_count if cell_count is None else cell_count
    masks = np.zeros((rows, cells), dtype=bool)
    for first, encoded in zip(range(0, cells, 32), groups, strict=True):
        width = min(32, cells - first)
        if len(encoded) != 12 * rows * width or encoded.strip('0123456789abcdef'):
            raise ValueError("optical rails lost their original RGB medians")
        medians = np.frombuffer(bytes.fromhex(encoded), dtype="<u2").reshape(rows, width, 3)
        _write_signed_cuts(masks, medians, first, rows, plan.kernels)
    return masks


def _prefix_lengths_for_columns(outward_columns):
    columns = np.ascontiguousarray(outward_columns.T)
    hits = columns.argmin(axis=1)
    return np.where(columns[np.arange(len(columns)), hits] == 0, hits, columns.shape[1])


def _original_prefix_lengths(pixels, side, maximum, windows, reverse, *, observed_masks=None):
    minimum = side.outward_rgb_minimum
    return read_optical_prefixes(pixels, minimum, maximum, side.prefix_depth, windows, reverse,
                                 observed_masks=observed_masks)


def read_optical_prefixes(pixels, minimum, maximum, n, windows, reverse, *, observed_masks=None):
    cap = pixels[-n:] if reverse else pixels[:n]
    lengths = np.zeros(pixels.shape[1], dtype="<u4")
    for start, stop in windows:
        for first in range(start, stop, 64):
            past = min(first + 64, stop)
            exterior = cv2.inRange(cap[:, first:past], minimum, maximum)
            if reverse:
                exterior = exterior[::-1]
            if observed_masks is not None:
                observed_masks.append(_pack(exterior))
            lengths[first:past] = _prefix_lengths_for_columns(exterior)
    return lengths


def replay_optical_prefix_lengths(groups, side, plan):
    return decode_optical_prefixes(groups, plan.source_trace_length, side.prefix_depth, plan.protected_trace_windows)


def decode_optical_prefixes(groups, length, depth, spans):
    lengths = np.zeros(length, dtype="<u4")
    windows = ((first, min(first + 64, stop)) for start, stop in spans for first in range(start, stop, 64))
    for (first, past), encoded in zip(windows, groups, strict=True):
        exterior = _unpack(encoded, (depth, past - first))
        lengths[first:past] = _prefix_lengths_for_columns(exterior)
    return lengths


def _terminal_range(pixels, first, past):
    minimum = np.full(3, 65535, dtype=np.uint16)
    maximum = np.zeros(3, dtype=np.uint16)
    for left in range(first, past, 64):
        original = pixels[:, left:min(left + 64, past)]
        minimum = np.minimum(minimum, original.min(axis=(0, 1)))
        maximum = np.maximum(maximum, original.max(axis=(0, 1)))
    return tuple(map(int, minimum)), tuple(map(int, maximum))


def _open_tiff_ends(plan, ranges):
    floor = tuple(min(pair) for pair in zip(*(rail.outward_rgb_minimum for rail in plan.rails), strict=True))
    ceiling = plan.exterior_rgb_maximum
    return len(ranges) == 2 and all(
        all(type(lo) is int and type(hi) is int and low <= lo <= hi <= high
            for lo, hi, low, high in zip(*codes, floor, ceiling, strict=True))
        for codes in ranges)


def observe_optical_exterior(pixels, plan):
    if (not isinstance(pixels, np.ndarray) or pixels.dtype != np.uint16
            or pixels.shape != (plan.source_normal_length, plan.source_trace_length, 3)):
        return None
    sides = (pixels, pixels[::-1])
    masks = tuple(_signed_cuts(side, plan, rows) for side, rows in zip(sides, plan.row_counts, strict=True))
    connection = _connected_rails(plan, masks)
    if connection is None:
        return None
    (first, past), first_cuts = connection
    ends = (_terminal_range(pixels, 0, first), _terminal_range(pixels, past, plan.source_trace_length))
    if not _open_tiff_ends(plan, ends):
        return None
    runs = tuple(_original_prefix_lengths(pixels, rail, plan.exterior_rgb_maximum, plan.protected_trace_windows, reverse)
                 for reverse, rail in zip((False, True), plan.rails, strict=True))
    return OpticalExteriorObservation(plan, tuple(_pack(mask) for mask in masks),
                                      tuple(cuts.tobytes().hex() for cuts in first_cuts),
                                      tuple(run.tobytes().hex() for run in runs), ends)


def _read_lengths(plan, encoded, side):
    if type(encoded) is not str or len(encoded) != plan.source_trace_length * 8 or encoded.strip("0123456789abcdef"):
        raise ValueError("optical exterior lost the complete original pixel columns")
    values = np.frombuffer(bytes.fromhex(encoded), dtype="<u4")
    requested = np.zeros(plan.source_trace_length, dtype=bool)
    for first, past in plan.protected_trace_windows:
        requested[first:past] = True
    if np.any(values > side.prefix_depth) or np.any(values[~requested]):
        raise ValueError("optical exterior prefix moved past the independently measured stock rail")
    return values


def validate_optical_exterior(observation, plan):
    if not isinstance(observation, OpticalExteriorObservation) or observation.plan != plan:
        raise ValueError("optical exterior changed its original stock or TIFF scope")
    masks = tuple(_unpack(encoded, (rows, plan.cell_count)) for encoded, rows in
                  zip(observation.signed_cut_masks_hex, plan.row_counts, strict=True))
    connected = _connected_rails(plan, masks)
    if (connected is None or not _open_tiff_ends(plan, observation.terminal_rgb_ranges)
            or tuple(cuts.tobytes().hex() for cuts in connected[1]) != observation.first_connected_cuts_hex):
        raise ValueError("optical exterior lost the measured rails or its two open TIFF ends")
    for encoded, rail in zip(observation.original_prefix_lengths_hex, plan.rails, strict=True):
        _read_lengths(plan, encoded, rail)


def optical_frame_protection(observation, trace_span, guard):
    plan = observation.plan
    first, past = _trace_window(trace_span)
    if (first, past) not in plan.protected_trace_windows:
        return None
    tile_first = first // plan.cell_stride
    tile_past = min(plan.cell_count, (past - 1) // plan.cell_stride + 1)
    outward_limits = []
    for prefix, cuts in zip(observation.original_prefix_lengths_hex, observation.first_connected_cuts_hex, strict=True):
        stop = int(np.frombuffer(bytes.fromhex(prefix[first * 8:past * 8]), dtype="<u4").min())
        if tile_first < tile_past:
            contact = np.frombuffer(bytes.fromhex(cuts[tile_first * 8:tile_past * 8]), dtype="<u4")
            stop = min(stop, int(contact.min()))
        outward_limits.append(max(0, stop - guard))
    top, bottom = outward_limits
    if not (top or bottom):
        return None
    limits = FiniteInterval(top - .5, plan.source_normal_length - .5 - bottom)
    return OpticalFrameProtection(plan, trace_span, limits)
