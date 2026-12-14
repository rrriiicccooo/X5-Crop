"""Read exact TIFF exterior joined to the original measured divider rails."""

from dataclasses import dataclass
import math

import numpy as np

from ...domain import FiniteInterval
from .model import PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC


@dataclass(frozen=True, slots=True)
class PartitionExteriorSide:
    row_count: int
    contacts: tuple[tuple[int, int], ...]

    def __post_init__(self):
        if (type(self.row_count) is not int or self.row_count <= 0
                or not isinstance(self.contacts, tuple) or not self.contacts
                or any(type(trace) is not int or type(prefix) is not int
                       or trace < 0 or prefix < 0 or prefix >= self.row_count
                       for trace, prefix in self.contacts)
                or len({trace for trace, _ in self.contacts}) != len(self.contacts)
                or tuple(sorted(self.contacts)) != self.contacts):
            raise ValueError("partition exterior side lost its ordered original contacts")


@dataclass(frozen=True, slots=True)
class PartitionExteriorPlan:
    source_normal_length: int
    source_trace_interval: tuple[int, int]
    protected_trace_interval_px: FiniteInterval
    exterior_rgb: tuple[int, int, int]
    native_guard_px: int
    sides: tuple[PartitionExteriorSide, PartitionExteriorSide]

    def __post_init__(self):
        first, past = self.source_trace_interval
        if (type(self.source_normal_length) is not int or self.source_normal_length <= 1
                or not isinstance(self.source_trace_interval, tuple) or len(self.source_trace_interval) != 2
                or type(first) is not int or type(past) is not int or not 0 <= first < past
                or not isinstance(self.protected_trace_interval_px, FiniteInterval)
                or self.protected_trace_interval_px.minimum < first - .5
                or self.protected_trace_interval_px.maximum > past - .5
                or not isinstance(self.exterior_rgb, tuple) or len(self.exterior_rgb) != 3
                or any(type(value) is not int or not 0 <= value <= 65535 for value in self.exterior_rgb)
                or type(self.native_guard_px) is not int or self.native_guard_px <= 0
                or self.native_guard_px >= self.source_normal_length
                or not isinstance(self.sides, tuple) or len(self.sides) != 2
                or any(not isinstance(side, PartitionExteriorSide) for side in self.sides)
                or any(side.row_count > self.source_normal_length for side in self.sides)
                or any(trace < first or trace >= past for side in self.sides for trace, _ in side.contacts)
                or sum(side.row_count for side in self.sides) >= self.source_normal_length):
            raise ValueError("partition exterior plan lost its bounded source geometry")

    @property
    def value_visit_bound(self):
        first, past = self.source_trace_interval
        return (24 * sum(side.row_count for side in self.sides) + 160) * (past - first)

    @property
    def temporary_byte_bound(self):
        first, past = self.source_trace_interval
        return 16 * max(side.row_count for side in self.sides) * min(64, past - first) + 96 * (past - first) + 8192


@dataclass(frozen=True, slots=True)
class PartitionExteriorObservation:
    plan: PartitionExteriorPlan
    original_prefix_lengths_hex: tuple[str, str]
    protected_normal_interval_px: FiniteInterval

    def __post_init__(self):
        if (not isinstance(self.plan, PartitionExteriorPlan)
                or not isinstance(self.original_prefix_lengths_hex, tuple)
                or len(self.original_prefix_lengths_hex) != 2
                or not isinstance(self.protected_normal_interval_px, FiniteInterval)
                or not -.5 <= self.protected_normal_interval_px.minimum <= self.protected_normal_interval_px.maximum
                    <= self.plan.source_normal_length - .5):
            raise ValueError("partition exterior observation lost its bounded original protection")
        expected = _protected_interval_from_prefixes(self.plan, self.original_prefix_lengths_hex)
        if expected is None or expected != self.protected_normal_interval_px:
            raise ValueError("partition exterior observation changed its exact source prefix")

    @property
    def retained_byte_bound(self):
        return 4096 + sum(map(len, self.original_prefix_lengths_hex))


@dataclass(frozen=True, slots=True)
class PartitionExteriorRead:
    frame_ordinal: int
    anchor_ordinal: int
    plan: PartitionExteriorPlan
    observation: PartitionExteriorObservation | None

    def __post_init__(self):
        if (type(self.frame_ordinal) is not int or self.frame_ordinal <= 0
                or type(self.anchor_ordinal) is not int or self.anchor_ordinal <= 0
                or not isinstance(self.plan, PartitionExteriorPlan)
                or self.observation is not None and (
                    not isinstance(self.observation, PartitionExteriorObservation)
                    or self.observation.plan != self.plan)):
            raise ValueError("partition exterior read lost its original plan or frame identity")

    @property
    def retained_byte_bound(self):
        return 4096 + (0 if self.observation is None else self.observation.retained_byte_bound)


def _decode_prefix(encoded, width, side):
    """Decode one exact little-endian prefix vector without accepting padding."""
    if (type(encoded) is not str or len(encoded) != width * 8
            or encoded.strip("0123456789abcdef")):
        raise ValueError(f"partition exterior {side} prefix has a non-canonical encoding")
    return np.frombuffer(bytes.fromhex(encoded), dtype="<u4", count=width)


def _protected_interval_from_prefixes(plan, prefixes):
    if type(prefixes) is not tuple or len(prefixes) != 2:
        raise ValueError("partition exterior requires both original sides")
    first, past = plan.source_trace_interval
    width = past - first
    limits = []
    for encoded, side in zip(prefixes, plan.sides, strict=True):
        lengths = _decode_prefix(encoded, width, "side")
        if np.any(lengths > side.row_count):
            raise ValueError("partition exterior changed its complete original column runs")
        leading = int(lengths.min())
        if leading < plan.native_guard_px:
            return None
        if any(lengths[trace - first] != prefix for trace, prefix in side.contacts):
            return None
        # A rail contact is required on each side; an all-exterior vector is
        # not a physical boundary, even when it happens to be long enough.
        if not np.any(lengths < side.row_count):
            return None
        limits.append(leading - plan.native_guard_px)
    try:
        interval = FiniteInterval(limits[0] - .5, plan.source_normal_length - .5 - limits[1])
    except ValueError:
        return None
    return interval


def partition_exterior_plan(partition, scope, protected_trace, *, source_id=None):
    # Keep this branch tied to the one producer that owns the original stock
    # partition.  Duck-typed or template-generated candidates are not a
    # physical source proof.
    from .native_stock_partition import NativeStockPartition

    if (not isinstance(partition, NativeStockPartition)
            or not isinstance(protected_trace, FiniteInterval)
            or partition.width_axis != scope.domain.width_axis
            or partition.direction != scope.domain.direction
            or partition.lane_id != scope.original_top_query.lane_id
            or not isinstance(partition.source_id, str) or not partition.source_id
            or not isinstance(partition.query_id, str) or not partition.query_id
            or source_id is not None and partition.source_id != source_id
            or partition.source_shape != ((scope.domain.source_extent.width, scope.domain.source_extent.height)
                                          if scope.domain.width_axis.value == "x"
                                          else (scope.domain.source_extent.height, scope.domain.source_extent.width))
            or len(partition.partition.compartments) != len(scope.domain.role_observation_ids) // 2):
        return None
    trace_length, normal_length = partition.source_shape
    if (protected_trace.maximum < -.5 or protected_trace.minimum > trace_length - .5
            or protected_trace.minimum >= protected_trace.maximum):
        return None
    colors = {(end.front.exterior.rgb_minimum, end.front.exterior.rgb_maximum) for end in partition.terminal_reads}
    if len(partition.terminal_reads) != 2 or len(colors) != 1:
        return None
    ((color, upper),) = tuple(colors)
    if color != upper or len(color) != 3 or any(type(value) is not int for value in color):
        return None
    dividers = tuple(item for item in partition.divider_attempts if item is not None)
    count = len(partition.partition.compartments)
    if len(dividers) != count - 1 or not dividers:
        return None
    if any(len(divider.joins) != 2 for divider in dividers):
        return None
    intervals = tuple(divider.plan.read_interval for divider in dividers)
    if (any(type(first) is not int or type(past) is not int or not 0 <= first < past <= trace_length
            for first, past in intervals)
            or any(left[1] > right[0] for left, right in zip(intervals, intervals[1:]))):
        return None
    if any(join.side_increasing != increasing
           for divider in dividers for join, increasing in zip(divider.joins, (False, True), strict=True)):
        return None
    if any(join.original_coordinate < 0 or join.original_coordinate >= trace_length
           or len(join.oriented_source_rgb) > normal_length
           for divider in dividers for join in divider.joins):
        return None
    if any(len(run) != 2 or type(run[0]) is not int or type(run[1]) is not int
           or not 0 <= run[0] < run[1] <= trace_length
           for run in partition.candidate_runs):
        return None
    if any(left[1] > right[0] for left, right in zip(partition.candidate_runs, partition.candidate_runs[1:])):
        return None
    first = max(0, math.floor(protected_trace.minimum + .5))
    past = min(trace_length, math.ceil(protected_trace.maximum + .5))
    if not 0 <= first < past <= trace_length:
        return None
    ordinal = scope.domain.frame_ordinal
    photo = ordinal - 1 if partition.direction > 0 else count - ordinal
    if not 0 <= photo < count:
        return None
    adjacent = dividers[max(0, photo - 1):photo + 1]
    if not adjacent:
        return None
    sides = []
    guard = SPEC.transition_gap_px(scope.original_top_query.boundary_axis_scale_px_per_mm.maximum)
    for side in range(2):
        contacts, lengths = [], []
        for divider in adjacent:
            join = divider.joins[side]
            if join.exterior_rgb_minimum != color or join.exterior_rgb_maximum != color:
                return None
            start = next((i for i, pixel in enumerate(join.oriented_source_rgb) if pixel != color), None)
            if start is None or start < guard:
                return None
            contacts.append((join.original_coordinate, start))
            lengths.append(len(join.oriented_source_rgb))
            first, past = min(first, join.original_coordinate), max(past, join.original_coordinate + 1)
        contacts.sort()
        if len({trace for trace, _ in contacts}) != len(contacts):
            return None
        sides.append(PartitionExteriorSide(max(lengths), tuple(contacts)))
    if any(side.row_count > normal_length for side in sides):
        return None
    if sum(item.row_count for item in sides) >= normal_length:
        return None
    try:
        return PartitionExteriorPlan(normal_length, (first,past), protected_trace, color, guard, tuple(sides))
    except ValueError:
        return None


def contact_anchored_exterior_plan(reads, scope, protected_trace, *, source_id):
    """Read complete original exterior columns tied to independently measured stock rails."""
    domain = scope.domain
    shape = ((domain.source_extent.width, domain.source_extent.height) if domain.width_axis.value == "x"
             else (domain.source_extent.height, domain.source_extent.width))
    anchors = tuple(read.refutation.exterior_anchor for read in reads
        if read.refutation is not None and read.refutation.exterior_anchor is not None
        and (read.plan.source_id, read.plan.lane_id, read.plan.width_axis, read.plan.source_shape)
        == (source_id, scope.original_top_query.lane_id, domain.width_axis, shape))
    return _anchored_exterior_columns(anchors,scope,protected_trace,shape)


def divider_anchored_exterior_plan(assessment, scope, protected_trace, *, source_id):
    """Read original exterior columns from the same independently ordered strip."""
    from .native_divider_ordinal import DividerOrdinalMeasurement

    domain = scope.domain
    shape = ((domain.source_extent.width,domain.source_extent.height) if domain.width_axis.value == 'x'
             else (domain.source_extent.height,domain.source_extent.width))
    if (not isinstance(assessment,DividerOrdinalMeasurement)
            or (assessment.source_id,assessment.lane_id,assessment.width_axis,assessment.source_shape)
            != (source_id,scope.original_top_query.lane_id,domain.width_axis,shape)
            or assessment.roles.direction != domain.direction
            or len(assessment.roles.compartments) != len(domain.role_observation_ids)//2):
        return None
    anchors = divider_exterior_anchors(assessment)
    if assessment.single_scene is not None:
        guard = SPEC.transition_gap_px(scope.original_top_query.boundary_axis_scale_px_per_mm.maximum)
        return exact_exterior_columns(anchors, protected_trace, shape, guard, require_both=True)
    return _anchored_exterior_columns(anchors,scope,protected_trace,shape)


def divider_exterior_anchors(assessment):
    if assessment.single_scene is not None:
        return assessment.single_scene.exterior_anchors
    connected = assessment.connected_optical
    if connected is not None:
        return connected.exact_exterior_anchors
    return tuple(read.exterior_anchor for read in assessment.dividers if read.exterior_anchor is not None)


def _anchored_exterior_columns(anchors, scope, protected_trace, shape):
    guard = SPEC.transition_gap_px(scope.original_top_query.boundary_axis_scale_px_per_mm.maximum)
    return exact_exterior_columns(anchors, protected_trace, shape, guard)


def exact_exterior_columns(anchors, protected_trace, shape, guard, *, require_both=False):
    if (len({anchor.trace_px for anchor in anchors}) < 2
            or len({anchor.exterior_rgb for anchor in anchors}) != 1):
        return None
    trace_length,normal_length = shape
    first = max(0, math.floor(protected_trace.minimum + .5))
    past = min(trace_length, math.ceil(protected_trace.maximum + .5))
    if not 0 <= first < past <= trace_length:
        return None
    if require_both:
        if len(anchors) != 2 or not all(protected_trace.contains(item.trace_px) for item in anchors):
            return None
        selected = anchors
    else:
        anchor = min(anchors, key=lambda item: (abs(item.trace_px - protected_trace.center), item.trace_px))
        first, past = min(first, anchor.trace_px), max(past, anchor.trace_px + 1)
        selected = (anchor,)
    try:
        sides = tuple(PartitionExteriorSide(max(a.prefix_lengths[i] for a in selected) + guard + 1,
                        tuple((a.trace_px, a.prefix_lengths[i]) for a in selected)) for i in range(2))
        return PartitionExteriorPlan(normal_length, (first, past), protected_trace, selected[0].exterior_rgb, guard, sides)
    except ValueError:
        return None


def replay_partition_exterior(plan, prefixes):
    protected = _protected_interval_from_prefixes(plan, prefixes)
    return (None if protected is None else
            PartitionExteriorObservation(plan, prefixes, protected))


def validate_partition_exterior_observation(observation, plan):
    if (not isinstance(observation, PartitionExteriorObservation)
            or observation.plan != plan):
        raise ValueError("partition exterior replay changed its original source plan")
    protected = _protected_interval_from_prefixes(plan, observation.original_prefix_lengths_hex)
    if protected is None or protected != observation.protected_normal_interval_px:
        raise ValueError("partition exterior replay changed its exact source protection")


def observe_partition_exterior(pixels, plan):
    first, past = plan.source_trace_interval
    if (not isinstance(pixels, np.ndarray) or pixels.dtype != np.uint16 or pixels.ndim != 3
            or pixels.shape[0] != plan.source_normal_length or pixels.shape[2] != 3
            or past > pixels.shape[1]):
        return None
    prefixes = []
    for direction, side in zip((1,-1),plan.sides,strict=True):
        source = (pixels[:side.row_count] if direction > 0
                  else pixels[-1:-side.row_count-1:-1])
        lengths = np.empty(past - first,dtype='<u4')
        for lo in range(first,past,64):
            hi = min(lo+64,past)
            outside = np.all(source[:,lo:hi] == plan.exterior_rgb,axis=-1)
            lengths[lo-first:hi-first] = np.where(outside.all(axis=0),side.row_count,np.argmax(~outside,axis=0))
        prefixes.append(lengths.tobytes().hex())
    return replay_partition_exterior(plan,tuple(prefixes))
