"""Exact, bounded association on a registered physical trace lattice.

This module owns only the numeric association search.  Material-specific
authority and public validation remain in broad_material_association; future
photo adapters can provide PhysicalTracePeak directly.
"""

from __future__ import annotations

from bisect import bisect_right
from dataclasses import dataclass, fields
from enum import Enum
import math
import sys

import numpy as np

from ...domain import FiniteInterval, ObservationId
from .cross_height_transition_measurement import spatial_region_trace_ordinals
from .measurement_points import TransitionPoint
from .model import spatial_support_region_index
from .physical_trace_interval_sweep import sweep_native_trace_paths
from .robust_line_fit import LINE_REGION_ARITHMETIC_EPSILON_PX, _clip_line_region


_SET_BIT_OFFSETS = tuple(
    tuple(offset for offset in range(8) if value & (1 << offset))
    for value in range(256)
)


class PhysicalAssociationState(str, Enum):
    COMPLETE = "complete"
    BOUND_EXCEEDED = "bound_exceeded"


@dataclass(frozen=True)
class PhysicalAssociationWork:
    point_pair_check_count: int = 0
    seed_count: int = 0
    extension_attempt_count: int = 0
    polygon_clip_count: int = 0
    polygon_vertex_evaluation_count: int = 0
    dominance_member_check_count: int = 0
    quota_region_check_count: int = 0
    created_path_count: int = 0
    peak_search_depth: int = 0
    peak_completed_path_count: int = 0
    peak_point_reference_count: int = 0
    peak_polygon_vertex_count: int = 0

    def __post_init__(self) -> None:
        if any(type(getattr(self, field.name)) is not int or getattr(self, field.name) < 0
               for field in fields(self)):
            raise ValueError("physical association work must be nonnegative integers")
        if (self.created_path_count > self.seed_count + self.extension_attempt_count
                or self.peak_search_depth > self.created_path_count):
            raise ValueError("physical association work contains unattempted paths")

    @property
    def charged_work(self) -> int:
        return (self.point_pair_check_count + self.polygon_vertex_evaluation_count
                + self.dominance_member_check_count)


@dataclass(frozen=True)
class PhysicalTracePeak:
    query_id: str
    transition_id: ObservationId
    trace_ordinal: int
    trace_coordinate_px: int
    canonical_coordinate_px: float
    physical_position_interval_px: FiniteInterval
    polarity: int
    background_side: str
    spatial_region_index: int

    def __post_init__(self) -> None:
        canonical = self.canonical_coordinate_px
        if (
            not isinstance(self.query_id, str)
            or not self.query_id
            or not isinstance(self.transition_id, ObservationId)
            or type(self.trace_ordinal) is not int
            or self.trace_ordinal < 0
            or type(self.trace_coordinate_px) is not int
            or type(canonical) not in (int, float)
            or not math.isfinite(canonical)
            or not isinstance(self.physical_position_interval_px, FiniteInterval)
            or not self.physical_position_interval_px.contains(canonical, epsilon=1.0e-12)
            or type(self.polarity) is not int
            or self.polarity not in {-1, 1}
            or type(self.background_side) is not str
            or self.background_side not in {"left", "right"}
            or type(self.spatial_region_index) is not int
            or not 0 <= self.spatial_region_index <= 2
        ):
            raise ValueError("physical trace peak has invalid numeric identity")

    @property
    def coordinate_px(self) -> float:
        return float(self.canonical_coordinate_px)

    @property
    def coordinate(self) -> float:
        return float(self.canonical_coordinate_px)

    @property
    def trace(self) -> float:
        return float(self.trace_coordinate_px)

    @property
    def transition(self) -> "PhysicalTracePeak":
        return self


def _validate_physical_point(
    point: TransitionPoint | PhysicalTracePeak,
    queried_traces: tuple[int, ...],
):
    if isinstance(point, PhysicalTracePeak):
        point.__post_init__()
        raw = point
    elif isinstance(point, TransitionPoint):
        raw = point.transition
        required = (
            "transition_id", "query_id", "trace_ordinal", "trace_coordinate_px",
            "canonical_coordinate_px", "coordinate_px", "physical_position_interval_px",
            "polarity", "background_side", "spatial_region_index",
        )
        if any(not hasattr(raw, name) for name in required):
            raise TypeError("physical association requires structured trace peaks")
        # The actual source model owns its numeric contract. In particular,
        # do not narrow already-valid Broad scalar types or replace its
        # interval-containment rules while extracting the numerical search.
        validator = getattr(raw, '__post_init__', None)
        if not callable(validator):
            raise TypeError('physical association requires a validated numeric source')
        validator()
    else:
        raise TypeError("physical association requires typed trace peaks")
    return raw


@dataclass(frozen=True)
class PhysicalAssociationResult:
    state: PhysicalAssociationState
    input_transition_ids: tuple[ObservationId, ...]
    queried_traces: tuple[int, ...]
    reference_trace_px: float
    paths: tuple[tuple[ObservationId, ...], ...]
    work: PhysicalAssociationWork
    failure_reason: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.state, PhysicalAssociationState) or not isinstance(self.work, PhysicalAssociationWork):
            raise TypeError("physical association requires typed state and work")
        if (not isinstance(self.input_transition_ids, tuple)
                or any(not isinstance(identity, ObservationId) for identity in self.input_transition_ids)
                or tuple(sorted(set(self.input_transition_ids), key=str)) != self.input_transition_ids
                or not isinstance(self.queried_traces, tuple) or not self.queried_traces
                or any(type(trace) is not int for trace in self.queried_traces)
                or tuple(sorted(set(self.queried_traces))) != self.queried_traces
                or not math.isfinite(self.reference_trace_px)):
            raise ValueError("physical association input identity is invalid")
        inputs = set(self.input_transition_ids)
        if (not isinstance(self.paths, tuple)
                or any(not isinstance(path, tuple) or not path
                       or any(not isinstance(identity, ObservationId) for identity in path)
                       or len(set(path)) != len(path) or not set(path).issubset(inputs)
                       for path in self.paths)
                or tuple(sorted(set(self.paths), key=lambda path: tuple(map(str, path)))) != self.paths):
            raise ValueError("physical association paths changed input identities")
        if self.state == PhysicalAssociationState.BOUND_EXCEEDED:
            if self.paths or not isinstance(self.failure_reason, str) or not self.failure_reason:
                raise ValueError("bounded physical association cannot retain partial paths")
        elif self.failure_reason is not None:
            raise ValueError("complete physical association cannot retain a failure")
        p, t = len(inputs), len(self.queried_traces)
        work = self.work
        if (work.charged_work > 5 * p * p
                or work.seed_count > p
                or work.peak_search_depth > min(p, t)
                or work.peak_completed_path_count > p
                or len(self.paths) > work.peak_completed_path_count
                or work.peak_point_reference_count > 2 * p * t + 2 * t
                or work.peak_polygon_vertex_count > min(p, t) * (2 * t + 4) + 4 * t + 10
                or work.quota_region_check_count > 3 * (
                    work.seed_count + work.extension_attempt_count + work.created_path_count
                )):
            raise ValueError("physical association work exceeds its input bounds")

    @property
    def temporary_numeric_bytes(self) -> int:
        return (16 * self.work.peak_polygon_vertex_count
                + 8 * self.work.peak_point_reference_count
                + 64 * len(self.input_transition_ids) + 80 * len(self.queried_traces))


class _BoundExceeded(Exception):
    pass


def _mask_numeric_slots(raw_count: int) -> int:
    """Reserve actual Python numeric limbs in eight-byte accounting slots."""
    digits = (raw_count + sys.int_info.bits_per_digit - 1) // sys.int_info.bits_per_digit
    return (digits * sys.int_info.sizeof_digit + 7) // 8


def associate_physical_trace_peaks(
    points: tuple[TransitionPoint | PhysicalTracePeak, ...],
    queried_traces: tuple[int, ...],
    *,
    reference_trace_px: float,
    connection_px: float,
    maximum_slope: float,
    maximum_missing_lattice_steps: int,
) -> PhysicalAssociationResult:
    """Enumerate maximal feasible paths, or return a typed incomplete search.

    Search order never resolves a competition. A branch is discarded only
    when its complete possible raw-ID universe is contained in an already
    feasible qualified path. Connected components use the original local
    link rule; raw physical intervals independently constrain each path.
    All pair, clipping and membership operations share a 5 P² cap.
    """
    if (not isinstance(points, tuple) or not isinstance(queried_traces, tuple)
            or not queried_traces or any(type(trace) is not int for trace in queried_traces)
            or tuple(sorted(set(queried_traces))) != queried_traces
            or not math.isfinite(reference_trace_px)
            or not math.isfinite(connection_px) or connection_px < 0.0
            or not math.isfinite(maximum_slope) or maximum_slope < 0.0
            or type(maximum_missing_lattice_steps) is not int
            or maximum_missing_lattice_steps < 0):
        raise ValueError("physical association requires a registered lattice and finite bounds")
    trace_extent = (queried_traces[0], queried_traces[-1])
    for point in points:
        raw = _validate_physical_point(point, queried_traces)
        if (not isinstance(raw.transition_id, ObservationId)
                or not math.isfinite(point.trace) or not math.isfinite(point.coordinate)
                or point.trace != raw.trace_coordinate_px or point.coordinate != raw.coordinate_px
                or type(raw.trace_ordinal) is not int
                or not 0 <= raw.trace_ordinal < len(queried_traces)
                or queried_traces[raw.trace_ordinal] != point.trace
                or raw.spatial_region_index != spatial_support_region_index(trace_extent, point.trace)):
            raise ValueError("physical peak leaves its registered trace identity")
    identities = tuple(sorted((point.transition.transition_id for point in points), key=str))
    if len(set(identities)) != len(points) or len({point.transition.query_id for point in points}) > 1:
        raise ValueError("physical association requires unique peaks from one query")
    trace_peak_counts = [0] * len(queried_traces)
    for point in points:
        trace_peak_counts[point.transition.trace_ordinal] += 1
    # Visit the less populated lattice end first. This only schedules the
    # exhaustive search; it cannot choose among completed interpretations.
    reverse_search = tuple(reversed(trace_peak_counts)) < tuple(trace_peak_counts)

    def trace_order(point):
        ordinal = point.transition.trace_ordinal
        return len(queried_traces) - 1 - ordinal if reverse_search else ordinal

    ordered = tuple(sorted(points, key=lambda point: (
        trace_order(point), point.coordinate, str(point.transition.transition_id),
    )))
    p, t = len(ordered), len(queried_traces)
    counters = {field.name: 0 for field in fields(PhysicalAssociationWork)}
    charged = 0
    charged_limit = 5 * p * p

    def charge(field: str, count: int = 1) -> None:
        nonlocal charged
        if charged + count > charged_limit:
            raise _BoundExceeded("charged_work_bound")
        charged += count
        counters[field] += count

    def finish(paths=(), reason=None):
        return PhysicalAssociationResult(
            PhysicalAssociationState.COMPLETE if reason is None else PhysicalAssociationState.BOUND_EXCEEDED,
            identities, queried_traces, reference_trace_px, paths,
            PhysicalAssociationWork(**counters), reason,
        )

    regions = spatial_region_trace_ordinals(queried_traces)
    if not points or not regions:
        return finish()
    quotas = tuple(len(region) // 2 + 1 for region in regions)
    orders = tuple(trace_order(point) for point in ordered)
    raw_regions = tuple(point.transition.spatial_region_index for point in ordered)
    completed: list[tuple[list[int], int]] = []
    completed_references = 0
    frame_references = 0
    # Each raw has one component-local rank. Keep the same P-entry input
    # table across components so completed single-limb masks can reuse the
    # bit values already prepared and charged during search.
    ranks = {}
    # This expands arithmetic only for an impossibility certificate. Final
    # feasibility still uses the unchanged closed-set polygon clipper.
    magnitude = max(1.0, abs(reference_trace_px) * maximum_slope,
                    *(abs(value) for point in ordered for value in (
                        point.transition.physical_position_interval_px.minimum,
                        point.transition.physical_position_interval_px.maximum,
                        point.trace * maximum_slope)))
    guard = LINE_REGION_ARITHMETIC_EPSILON_PX + 16 * (p + 2) * math.ulp(magnitude)
    slope_guard = 16 * (p + 2) * math.ulp(maximum_slope)
    base_bounds = (-maximum_slope - slope_guard, maximum_slope + slope_guard, (), ())
    # Competing branches can reuse more pairs while their live state leaves
    # room in the same numeric pool. The extra cache yields to search scratch.
    physical_cache: dict[int, tuple[float, float]] = {}
    point_reference_limit = 2 * p * t + 2 * t

    def reference_peak(extra=0):
        value = completed_references + frame_references + 3 * len(physical_cache) + extra
        if value > point_reference_limit and len(physical_cache) > p:
            charge('dominance_member_check_count', len(physical_cache))
            value -= 3 * len(physical_cache)
            physical_cache.clear()
        if value > point_reference_limit:
            raise _BoundExceeded("point_reference_bound")
        counters['peak_point_reference_count'] = max(counters['peak_point_reference_count'], value)

    def linked(first: int, second: int) -> bool:
        charge('point_pair_check_count')
        a, b = ordered[first], ordered[second]
        return (0 < orders[second] - orders[first] <= maximum_missing_lattice_steps + 1
                and a.transition.polarity == b.transition.polarity
                and a.transition.background_side == b.transition.background_side
                and abs(a.coordinate - b.coordinate)
                <= abs(a.trace - b.trace) * maximum_slope + connection_px + 1.0e-12)

    def pair_bounds(first, second):
        charge('dominance_member_check_count')
        key = min(first, second) * p + max(first, second)
        if key in physical_cache:
            return physical_cache[key]
        charge('point_pair_check_count', 2)
        a, b = ordered[first], ordered[second]
        if a.trace > b.trace:
            a, b = b, a
        delta = b.trace - a.trace
        if delta <= 0.0:
            raise ValueError("physical certificate requires distinct traces")
        left, right = a.transition.physical_position_interval_px, b.transition.physical_position_interval_px
        al = math.nextafter(left.minimum - guard, -math.inf)
        ah = math.nextafter(left.maximum + guard, math.inf)
        bl = math.nextafter(right.minimum - guard, -math.inf)
        bh = math.nextafter(right.maximum + guard, math.inf)
        dlo, dhi = math.nextafter(delta, -math.inf), math.nextafter(delta, math.inf)
        nl, nh = math.nextafter(bl - ah, -math.inf), math.nextafter(bh - al, math.inf)
        bounds = (math.nextafter(nl / (dhi if nl >= 0 else dlo), -math.inf),
                  math.nextafter(nh / (dlo if nh >= 0 else dhi), math.inf))
        if ((limbs > 1 or len(physical_cache) < p)
                and completed_references + frame_references + 3 * (len(physical_cache) + 1)
                <= point_reference_limit):
            physical_cache[key] = bounds
            reference_peak()
        return bounds

    def add_required(required, bounds, additions, ranges):
        lower, upper, lower_owners, upper_owners = bounds
        # All callers pass distinct new members from the current pool.
        # Propagation excludes alternatives on required traces, and each
        # cached range already includes every old required pair constraint.
        # Check the extension before materializing the unchanged prefix.
        for position, index in enumerate(additions):
            charge('dominance_member_check_count')
            cached = ranges[index]
            lower, upper = max(lower, cached[0]), min(upper, cached[1])
            if lower > upper:
                return None
            for prior_position in range(position):
                prior = additions[prior_position]
                if orders[prior] == orders[index]:
                    return None
                lo, hi = pair_bounds(prior, index)
                if lo > lower:
                    lower, lower_owners = lo, (prior, index)
                if hi < upper:
                    upper, upper_owners = hi, (prior, index)
                if lower > upper:
                    return None
        # Successful construction pays the original prefix and additions;
        # a rejected extension retains its real checks without making copies.
        charge('dominance_member_check_count', len(required) + len(additions))
        changed = list(required)
        changed.extend(additions)
        # The immutable membership is shared by propagation and child entry;
        # rebuilding it there would scan the same required identities again.
        return frozenset(changed), (lower, upper, lower_owners, upper_owners)

    def initial_polygon(first_index):
        first = ordered[first_index]
        interval = first.transition.physical_position_interval_px
        allowance = maximum_slope * abs(first.trace - reference_trace_px)
        lower, upper = interval.minimum - allowance, interval.maximum + allowance
        return ((lower, -maximum_slope), (upper, -maximum_slope),
                (upper, maximum_slope), (lower, maximum_slope))

    def clip_raw(vertices, index, held_vertices=0):
        point = ordered[index]
        interval = point.transition.physical_position_interval_px
        delta = point.trace - reference_trace_px
        for a, b, limit in ((1.0, delta, interval.maximum), (-1.0, -delta, -interval.minimum)):
            charge('polygon_vertex_evaluation_count', len(vertices) + 1)
            counters['polygon_clip_count'] += 1
            counters['peak_polygon_vertex_count'] = max(counters['peak_polygon_vertex_count'],
                held_vertices + 2 * len(vertices) + 1)
            vertices = _clip_line_region(vertices, a, b, limit)
            if not vertices:
                break
        return vertices

    def physical_conflict(pool):
        vertices = initial_polygon(pool[0])
        # Preserve the original clip order for all physical certificates.
        for rank in range(len(pool)):
            index = pool[rank]
            if not unique_traces and rank:
                index = pool[-1] if rank == 1 else pool[rank - 1]
            vertices = clip_raw(vertices,index)
            if not vertices:
                # Pairwise intercept intervals characterize the slope
                # interval. Only after actual clipping failed do we seek
                # a smaller outward-certified conflict (at most 4 raw).
                # The new raw made the previously clipped prefix empty.
                # Try the raw that actually made this ordered clipping
                # pass empty before unrelated physical pairs.  This only
                # schedules the same outward certificates: the complete
                # original pool and OR/fallback behavior remain intact;
                # a smaller certificate is accepted only after the same
                # outward-conservative arithmetic recheck. One-peak-
                # per-trace components therefore use the actual failed
                # rank too; same-trace components retain the original
                # endpoint schedule for their competing alternatives.
                failed_rank = (rank if unique_traces
                               else len(pool) - 1 if rank == 1
                               else max(0, rank - 1))

                def certificate_owner(position):
                    if not failed_rank:
                        return pool[position]
                    if not position:
                        return pool[failed_rank]
                    if position == 1:
                        return pool[0]
                    if failed_rank == len(pool) - 1:
                        return pool[position - 1]
                    if position == 2:
                        return pool[-1]
                    original = position - 2
                    return pool[original + (original >= failed_rank)]

                lo_bound, hi_bound, lo_owners, hi_owners = base_bounds
                for pair_rank in range(len(pool)):
                    current = certificate_owner(pair_rank)
                    for previous_rank in range(pair_rank):
                        prior = certificate_owner(previous_rank)
                        lo, hi = pair_bounds(prior, current)
                        if lo > lo_bound:
                            lo_bound, lo_owners = lo, (prior, current)
                        if hi < hi_bound:
                            hi_bound, hi_owners = hi, (prior, current)
                        if lo_bound > hi_bound:
                            charge('dominance_member_check_count', len(lo_owners) + len(hi_owners))
                            conflict = tuple(sorted(set(lo_owners + hi_owners)))
                            if len(conflict) == 4:
                                # Four endpoint owners can describe a
                                # smaller strip contradiction. Certify a
                                # three-raw subset with the same outward
                                # arithmetic before creating its branches.
                                for omitted in range(4):
                                    lo_subset, hi_subset = base_bounds[:2]
                                    for right in range(4):
                                        if right == omitted:
                                            continue
                                        for left in range(right):
                                            if left == omitted:
                                                continue
                                            lo, hi = pair_bounds(conflict[left], conflict[right])
                                            lo_subset, hi_subset = max(lo_subset, lo), min(hi_subset, hi)
                                    if lo_subset > hi_subset:
                                        charge('dominance_member_check_count', 4)
                                        return tuple(index for rank, index in enumerate(conflict)
                                                     if rank != omitted)
                            return conflict
                # At arithmetic boundaries use the entire actually
                # clipped union, rather than infer a smaller conflict.
                return tuple(pool)
        if any(not math.isfinite(value) for vertex in vertices for value in vertex):
            raise ValueError("physical association produced nonfinite geometry")
        return None

    try:
        parent = list(range(p))

        def root(index):
            while parent[index] != index:
                parent[index] = parent[parent[index]]
                index = parent[index]
            return index

        # Batch the same float64 predicate without caching adjacency. Pair
        # charges and union order remain scalar-equivalent, even on overflow.
        reference_capacity = 2 * p * t + 2 * t
        pair_block = min(256, (8 * reference_capacity - 18 * p) // 26)
        use_vector = pair_block > 0 and all(
            type(value) is float
            for point in ordered for value in (point.coordinate, point.trace)
        ) and type(maximum_slope) is float and type(connection_px) is float
        pair_reference_count = (18 * p + 26 * pair_block + 7) // 8
        maximum_windows = min(t - 1, p - 1, maximum_missing_lattice_steps + 1)
        # More peaks than lattice rows guarantees repeated trace coordinates.
        # Use the same paid scratch bound for the original coordinate
        # references, compact roles and live neighbor windows.
        use_trace_windows = (
            use_vector
            and p > t
            and maximum_windows > 0
            and p + (p + 7) // 8 + 10 * maximum_windows + 8 <= pair_reference_count
            and all(
                type(point) in (TransitionPoint, PhysicalTracePeak)
                and type(point.transition.canonical_coordinate_px) is float
                and type(point.transition.polarity) is int
                and point.transition.polarity in (-1, 1)
                for point in ordered
            )
        )
        if use_trace_windows:
            reference_peak(pair_reference_count)
            coordinates = tuple(point.coordinate for point in ordered)
            roles = bytes(
                (int(point.transition.polarity == 1) << 1)
                | bool(point.transition.background_side == "left")
                for point in ordered
            )
            previous_order = -1
            windows = []
            stop = 0
            for first, order in enumerate(orders):
                if order != previous_order:
                    previous_order = order
                    windows.clear()
                    begin = bisect_right(orders, order, lo=first + 1)
                    stop = bisect_right(orders, order + maximum_missing_lattice_steps + 1, lo=begin)
                    while begin < stop:
                        end = bisect_right(orders, orders[begin], lo=begin + 1, hi=stop)
                        allowed = (
                            abs(ordered[first].trace - ordered[begin].trace)
                            * maximum_slope + connection_px + 1.0e-12
                        )
                        if not math.isnan(allowed):
                            windows.append([begin, begin, end, allowed])
                        begin = end

                # Charge all the same ordered pairs. The completed prefix
                # cannot survive an exhausted connection search.
                count = stop - first - 1
                if charged + count > charged_limit:
                    counters['point_pair_check_count'] += charged_limit - charged
                    charged = charged_limit
                    raise _BoundExceeded("charged_work_bound")
                charged += count
                counters['point_pair_check_count'] += count

                coordinate = coordinates[first]
                role = roles[first]
                for window in windows:
                    lower, upper, end, allowed = window
                    # Keep the exact closed distance predicate. Subtracting
                    # the threshold from a coordinate could round differently.
                    while lower < end and coordinate - coordinates[lower] > allowed:
                        lower += 1
                    upper = max(lower, upper)
                    while upper < end and coordinates[upper] - coordinate <= allowed:
                        upper += 1
                    window[0], window[1] = lower, upper
                    for second in range(lower, upper):
                        if roles[second] == role:
                            parent[root(second)] = root(first)
            del coordinates, roles, windows
            if 'window' in locals():
                del window
        elif use_vector:
            # Source columns: 18P bytes. Scratch and worst-case matching indices:
            # 2 float64 + 2 bool + 1 intp per element = 26B on supported 64-bit hosts.
            reference_peak(pair_reference_count)
            pair_coordinates = np.fromiter((point.coordinate for point in ordered), dtype=np.float64, count=p)
            pair_traces = np.fromiter((point.trace for point in ordered), dtype=np.float64, count=p)
            pair_polarities = np.fromiter((point.transition.polarity for point in ordered), dtype=np.int8, count=p)
            pair_backgrounds = np.fromiter((point.transition.background_side == "left" for point in ordered), dtype=np.bool_, count=p)
            pair_distance = np.empty(pair_block, dtype=np.float64)
            pair_allowance = np.empty(pair_block, dtype=np.float64)
            pair_mask = np.empty(pair_block, dtype=np.bool_)
            pair_predicate = np.empty(pair_block, dtype=np.bool_)
            for first in range(p):
                stop = bisect_right(orders, orders[first] + maximum_missing_lattice_steps + 1, lo=first+1)
                first_different = bisect_right(orders, orders[first], lo=first+1, hi=stop)
                same_count = first_different - first - 1
                if charged + same_count > charged_limit:
                    counters['point_pair_check_count'] += charged_limit - charged
                    charged = charged_limit
                    raise _BoundExceeded("charged_work_bound")
                charged += same_count
                counters['point_pair_check_count'] += same_count
                for begin in range(first_different, stop, pair_block):
                    end = min(stop, begin + pair_block)
                    count = end - begin
                    if charged + count > charged_limit:
                        counters['point_pair_check_count'] += charged_limit - charged
                        charged = charged_limit
                        raise _BoundExceeded("charged_work_bound")
                    charged += count
                    counters['point_pair_check_count'] += count
                    distance = pair_distance[:count]
                    allowance = pair_allowance[:count]
                    mask = pair_mask[:count]
                    predicate = pair_predicate[:count]
                    np.equal(pair_polarities[begin:end], pair_polarities[first], out=mask)
                    np.equal(pair_backgrounds[begin:end], pair_backgrounds[first], out=predicate)
                    np.logical_and(mask, predicate, out=mask)
                    # Separate ufuncs preserve scalar subtraction/abs/multiply/
                    # add/add ordering; no fused multiply-add or changed epsilon.
                    with np.errstate(over="ignore", invalid="ignore", under="ignore"):
                        np.subtract(pair_coordinates[first], pair_coordinates[begin:end], out=distance)
                        np.abs(distance, out=distance)
                        np.subtract(pair_traces[first], pair_traces[begin:end], out=allowance)
                        np.abs(allowance, out=allowance)
                        np.multiply(allowance, maximum_slope, out=allowance)
                        np.add(allowance, connection_px, out=allowance)
                        np.add(allowance, 1.0e-12, out=allowance)
                    np.less_equal(distance, allowance, out=predicate)
                    np.logical_and(mask, predicate, out=mask)
                    for relative in np.flatnonzero(mask):
                        second = begin + int(relative)
                        parent[root(second)] = root(first)
            # Views also retain their buffers. Release them with the owning arrays
            # before any DFS scratch becomes live; empty loops create no views.
            if 'distance' in locals():
                del distance, allowance, mask, predicate
            del pair_coordinates, pair_traces, pair_polarities, pair_backgrounds
            del pair_distance, pair_allowance, pair_mask, pair_predicate
        else:
            for first in range(p):
                a = ordered[first]
                a_polarity = a.transition.polarity
                a_background = a.transition.background_side
                a_coordinate, a_trace = a.coordinate, a.trace
                first_order = orders[first]
                for second in range(first + 1, p):
                    delta = orders[second] - first_order
                    if delta > maximum_missing_lattice_steps + 1:
                        break
                    if charged + 1 > charged_limit:
                        raise _BoundExceeded("charged_work_bound")
                    charged += 1
                    counters['point_pair_check_count'] += 1
                    if delta == 0:
                        continue
                    b = ordered[second]
                    if (a_polarity == b.transition.polarity
                            and a_background == b.transition.background_side
                            and abs(a_coordinate - b.coordinate)
                            <= abs(a_trace - b.trace) * maximum_slope + connection_px + 1.0e-12):
                        parent[root(second)] = root(first)
        components: dict[int, list[int]] = {}
        sweep_possible = (t < p <= sys.int_info.bits_per_digit
                          and all(isinstance(point, PhysicalTracePeak) for point in ordered))
        competing_traces = {}
        if sweep_possible:
            reference_peak(3 * p)
        for index in range(p):
            charge('dominance_member_check_count')
            component_id = root(index)
            members = components.setdefault(component_id, [])
            # These are the same ordered input indices already visited for
            # the component. Reject a sparse sweep before preparing bounds.
            if sweep_possible and members and orders[members[-1]] == orders[index]:
                competing_traces.setdefault(component_id, set()).add(orders[index])
            members.append(index)
        sweep_needed = any(len(traces) >= 3 and len(components[key]) > t
                           for key, traces in competing_traces.items())
        del competing_traces, members

        if sweep_needed:
            def note_sweep_attempt():
                counters['extension_attempt_count'] += 1

            paths = sweep_native_trace_paths(ordered, quotas, components.values(),
                trace_count=t, reference=reference_trace_px, maximum_slope=maximum_slope,
                magnitude=magnitude, guard=guard, slope_bounds=base_bounds[:2], linked=linked,
                count_pair=lambda count: charge('point_pair_check_count', count),
                charge=lambda count=1: charge('dominance_member_check_count', count),
                reference_peak=reference_peak, reference_limit=point_reference_limit,
                reverse_search=reverse_search, attempted_path=note_sweep_attempt)
            if paths is not None:
                counters['created_path_count'] = len(paths)
                counters['peak_completed_path_count'] = len(paths)
                return finish(paths)

        for component_id in components:
            component = components[component_id]
            q = len(component)
            if q < sum(quotas):
                # Distinct trace support cannot exceed the raw cardinality.
                # This rejects only components too small for the unchanged
                # three regional quotas, before materializing search scratch.
                counters['seed_count'] += 1
                counters['quota_region_check_count'] += 3
                continue
            # Components are disjoint under the original local-link rule.
            # No later component can query any of these old numeric pairs.
            physical_cache = {}
            component_start = len(completed)

            def words(operations=1):
                charge('dominance_member_check_count', operations * limbs)

            def bit(index):
                if cache_bits:
                    return ranks[index]
                words()
                return 1 << ranks[index]

            def contained(mask, other):
                words(2)
                return mask & other == mask

            def insert_endpoint(values, value, limit, bound, descending=False):
                # Endpoints no stronger than the current branch bound cannot
                # tighten its quota. Missing order-statistic positions retain
                # that bound; no array entry or shift is needed for them.
                if not (value > bound if descending else value < bound):
                    return
                position = len(values)
                if position == limit:
                    charge('dominance_member_check_count')
                    if not (value > values[-1] if descending else value < values[-1]):
                        return
                    position -= 1
                else:
                    values.append(value)
                while position:
                    charge('dominance_member_check_count')
                    previous = values[position - 1]
                    if not (value > previous if descending else value < previous):
                        break
                    charge('dominance_member_check_count')
                    values[position] = previous
                    position -= 1
                values[position] = value

            def quota_slope_bounds(lowers, uppers, bounds, region_counts):
                # One trace is one vote, even when it has multiple raw peaks.
                # Its interval hull over-approximates all remaining choices.
                # The q-th lower / q-th upper endpoints bound every slope
                # that can retain a regional quota of distinct traces.
                lower, upper = bounds[:2]
                for region, quota in enumerate(quotas):
                    counters['quota_region_check_count'] += 1
                    rank = region_counts[region] - quota
                    if len(lowers[region]) > rank:
                        lower = max(lower, lowers[region][rank])
                    if len(uppers[region]) > rank:
                        upper = min(upper, uppers[region][rank])
                    if lower > upper:
                        return None
                return lower, upper

            def viability(pool):
                """Retain every raw that can belong to a quota-qualified DAG path.

                Registered regions are consecutive along the ordered lattice.
                A prefix entering the next region must already satisfy the
                previous region's quota. For a fixed endpoint only the largest
                count in its current region matters. The suffix is symmetric;
                concatenating them proves local-link support, not a physical
                straight line. Physical feasibility remains search-owned.
                """
                forward = [0] * len(pool)
                backward = [0] * len(pool)
                first_region, last_region = (2, 0) if reverse_search else (0, 2)
                for rank, index in enumerate(pool):
                    region = raw_regions[index]
                    best = 1 if region == first_region else 0
                    for previous in range(rank - 1, -1, -1):
                        prior = pool[previous]
                        if orders[index] - orders[prior] > maximum_missing_lattice_steps + 1:
                            break
                        count = forward[previous]
                        if count and linked(prior, index):
                            previous_region = raw_regions[prior]
                            if previous_region == region:
                                best = max(best, count + 1)
                            elif abs(previous_region - region) == 1 and count >= quotas[previous_region]:
                                best = max(best, 1)
                    forward[rank] = best
                for rank in range(len(pool) - 1, -1, -1):
                    index = pool[rank]
                    region = raw_regions[index]
                    best = 1 if region == last_region else 0
                    for following in range(rank + 1, len(pool)):
                        later = pool[following]
                        if orders[later] - orders[index] > maximum_missing_lattice_steps + 1:
                            break
                        count = backward[following]
                        if count and linked(index, later):
                            following_region = raw_regions[later]
                            if following_region == region:
                                best = max(best, count + 1)
                            elif abs(following_region - region) == 1 and count >= quotas[following_region]:
                                best = max(best, 1)
                    backward[rank] = best
                result = []
                for rank, index in enumerate(pool):
                    charge('dominance_member_check_count')
                    before, after = forward[rank], backward[rank]
                    if before and after and before + after - 1 >= quotas[raw_regions[index]]:
                        result.append(index)
                return result

            def trace_grouping(bounds, compile_quota):
                """Collect ordered survivors and each trace's necessary slope hull."""
                pool, by_trace = [], {}
                lowers, uppers = (([], [], []), ([], [], [])) if compile_quota else (None, None)
                last_trace = None
                indices = None
                region = trace_lower = trace_upper = None

                def close_trace_group():
                    limit = len(regions[region]) - quotas[region] + 1
                    insert_endpoint(lowers[region], trace_lower, limit, bounds[0], True)
                    insert_endpoint(uppers[region], trace_upper, limit, bounds[1])

                def group_trace_member(index, interval):
                    nonlocal last_trace, indices, region, trace_lower, trace_upper
                    order = orders[index]
                    if order != last_trace:
                        if compile_quota:
                            if last_trace is not None:
                                close_trace_group()
                            region = raw_regions[index]
                            trace_lower, trace_upper = interval
                        last_trace = order
                        indices = by_trace[order] = []
                    elif compile_quota:
                        trace_lower = min(trace_lower, interval[0])
                        trace_upper = max(trace_upper, interval[1])
                    indices.append(index)
                    pool.append(index)

                def finish_trace_groups():
                    if compile_quota and last_trace is not None:
                        close_trace_group()

                return (pool, by_trace, lowers, uppers), group_trace_member, finish_trace_groups

            def propagate(mask, pool, ranges, required, bounds, additions, prepared,
                          omitted=None, selected=None):
                # The branch already supplies every requested addition to
                # add_required. Repeating an existing required raw is harmless:
                # its pair bounds are already present in ranges. No difference
                # of two required sets is needed to discover those additions.
                # Keep the mask coextensive with this same necessary upper
                # set, so the next visit can consume the dictionary directly.
                # A surviving pairwise range never certifies a common line;
                # final physical feasibility stays with physical_conflict().
                nonlocal frame_references
                prepared.clear()
                # The propagation result and the caller's current pool can
                # both be live. Reserve the additional ordered indices,
                # trace groups, endpoint buffers and running hull before
                # preparing the successor's quota check.
                grouping_slots = 3 * len(pool) + 2 * t + 2
                if (not late_dominance or unique_traces
                        or completed_references + frame_references + 3 * len(physical_cache)
                        + grouping_slots + 4 * mask_references > point_reference_limit):
                    grouping_slots = 0
                frame_references += grouping_slots
                try:
                    trace_groups = add_group = finish_groups = None
                    if grouping_slots:
                        reference_peak()
                        trace_groups, add_group, finish_groups = trace_grouping(bounds, True)
                    required_set = required
                    result = {}
                    result_mask = mask
                    rebuild_mask = False
                    selected_order = orders[selected] if selected is not None else None
                    for index in pool:
                        charge('dominance_member_check_count')
                        if (index == omitted
                                or orders[index] == selected_order and index != selected):
                            continue
                        if index in required_set:
                            interval = bounds[:2]
                        else:
                            old = ranges[index] if ranges is not None else base_bounds[:2]
                            lo, hi = max(old[0], bounds[0]), min(old[1], bounds[1])
                            for prior in additions:
                                if prior == index:
                                    continue
                                if orders[prior] == orders[index]:
                                    lo, hi = 1.0, 0.0
                                    break
                                pair_lo, pair_hi = pair_bounds(prior, index)
                                lo, hi = max(lo, pair_lo), min(hi, pair_hi)
                                if lo > hi:
                                    break
                            if lo > hi:
                                if cache_bits:
                                    reference_peak(4 * mask_references)
                                    words()
                                    result_mask ^= bit(index)
                                else:
                                    rebuild_mask = True
                                continue
                            interval = (lo, hi)
                        result[index] = interval
                        if add_group is not None:
                            add_group(index, interval)
                    if rebuild_mask:
                        # Pack the same surviving keys once, after all pair work.
                        # Reserve the live masks, packed bytes and conversion.
                        reference_peak(4 * mask_references)
                        words(2)
                        charge('dominance_member_check_count', len(result))
                        packed = bytearray((q + 7) // 8)
                        for index in result:
                            rank = ranks[index]
                            packed[rank // 8] |= 1 << (rank % 8)
                        result_mask = int.from_bytes(packed, 'little')
                    if finish_groups is not None:
                        finish_groups()
                        prepared.append((result, trace_groups))
                    return result_mask, result
                finally:
                    frame_references -= grouping_slots

            def visit(mask, required, bounds, depth, ranges, prepared=None):
                nonlocal completed_references, frame_references
                if prepared is None:
                    prepared = []
                # The entry mask is the largest live search pool for this
                # frame. Tail updates only remove candidates, while the
                # parent frame's suspended buffers are accounted separately
                # by descend(). Keep the q-wide mask limbs below; only the
                # index-container scratch scales with this entry cardinality.
                # Every range dictionary is coextensive with its mask. Reuse
                # that cardinality without traversing numeric limbs again.
                entry_count = len(ranges)
                quota_needed = True
                entry_required_count = len(required)
                entry_range_count = len(ranges or ())
                # An empty required set occurs only in the root's shared
                # base-interval map. Its keys borrow one endpoint tuple;
                # children have independently propagated per-raw intervals.
                entry_range_references = (3 * entry_range_count if required else
                                          entry_range_count + (2 if ranges else 0))
                # Every suspended frame retains its own scratch reservation.
                scratch_references = 8 * entry_count + 2 * t
                references = scratch_references + 2 * mask_references + len(required) + entry_range_references
                frame_references += references

                def descend(child_mask, child_required, child_bounds, child_ranges, schedule_count):
                    nonlocal frame_references, references
                    active_references = references
                    # Grouping has been released. Only the pool, schedule and
                    # six numeric bound/owner slots survive beside durable
                    # mask/required/range state. Child arguments alias entry
                    # state; stale entry buffers after child tail updates
                    # remain covered by its active scratch reservation.
                    range_references = (3 * len(ranges) if required else
                                        len(ranges) + (2 if ranges else 0))
                    references = (len(pool) + schedule_count + 6 + 2 * mask_references
                                  + len(required) + range_references)
                    frame_references += references - active_references
                    try:
                        visit(child_mask, child_required, child_bounds, depth + 1, child_ranges, prepared)
                    finally:
                        frame_references += active_references - references
                        references = active_references
                    reference_peak()

                try:
                    while True:
                        if depth > min(p, t):
                            raise _BoundExceeded("search_depth_bound")
                        counters['created_path_count'] += 1
                        counters['peak_search_depth'] = max(counters['peak_search_depth'], depth)
                        reference_peak()
                        required_set = required
                        dominance_forced = None
                        completed_stop = component_start if late_dominance else len(completed)
                        for rank in range(component_start, completed_stop):
                            old = completed[rank][1]
                            difference = 0
                            # Original mask plus both transient positive
                            # operands can coexist while XOR is evaluated.
                            reference_peak(mask_references)
                            words(2)
                            difference = mask ^ (mask & old)
                            if not difference:
                                return
                            words()
                            if difference.bit_count() == 1:
                                words()
                                charge('dominance_member_check_count')
                                index = component[difference.bit_length() - 1]
                                charge('dominance_member_check_count')
                                if index not in required_set:
                                    dominance_forced = index
                                    break
                        difference = 0
                        # Propagation owns an exact necessary upper set. Tail
                        # exclusions update this branch-owned dictionary with
                        # the mask. Each child receives a fresh dictionary,
                        # retaining the original ascending raw order.
                        pool = ranges
                        if dominance_forced is not None:
                            # Every explanation omitting this sole raw is
                            # already contained in a qualified completed path.
                            # Require it only in the remaining search branch;
                            # the completed path itself stays represented.
                            updated = add_required(required, bounds, (dominance_forced,), ranges)
                            if updated is None:
                                return
                            mask, ranges = propagate(mask, pool, ranges, *updated, (dominance_forced,), prepared)
                            frame_references -= references
                            required, bounds = updated
                            references = scratch_references + 2 * mask_references + len(required) + 3 * len(ranges)
                            frame_references += references
                            counters['extension_attempt_count'] += 1
                            quota_needed = True
                            continue
                        filter_quota = False
                        dominance_still_valid = not late_dominance
                        while True:
                            # Compile trace hulls during the existing grouping
                            # pass. A tightened quota is filtered in the next
                            # grouping pass, rather than scanning and then
                            # rebuilding the same surviving raw universe.
                            compile_quota = bool(required) and quota_needed
                            removed_by_quota = False
                            if prepared:
                                # Consume only the just-propagated branch.
                                # The shared handoff is empty while exploring
                                # descendants and when a quota needs filtering.
                                owner, groups = prepared.pop()
                                if owner is not ranges or not compile_quota or filter_quota:
                                    raise ValueError("trace grouping disagrees with propagated ranges")
                                pool, by_trace, lowers, uppers = groups
                                owner = groups = None
                            else:
                                source_pool = pool if filter_quota else ranges
                                pool = by_trace = None
                                trace_groups, add_group, finish_groups = trace_grouping(bounds, compile_quota)
                                for index in source_pool:
                                    charge('dominance_member_check_count')
                                    if filter_quota:
                                        lo, hi = ranges[index]
                                        lo, hi = max(lo, bounds[0]), min(hi, bounds[1])
                                        if lo > hi:
                                            charge('dominance_member_check_count')
                                            if index in required_set:
                                                return
                                            reference_peak(4 * mask_references)
                                            words()
                                            mask ^= bit(index)
                                            charge('dominance_member_check_count')
                                            del ranges[index]
                                            removed_by_quota = True
                                            dominance_still_valid = False
                                            continue
                                        ranges[index] = (lo, hi)
                                    add_group(index, ranges[index] if compile_quota else None)
                                finish_groups()
                                pool, by_trace, lowers, uppers = trace_groups
                                source_pool = trace_groups = add_group = finish_groups = None
                                lo = hi = None
                            if removed_by_quota:
                                frame_references -= references
                                references = (scratch_references + 2 * mask_references
                                              + len(required) + 3 * len(ranges))
                                frame_references += references
                            region_counts = [0, 0, 0]
                            for indices in by_trace.values():
                                region_counts[raw_regions[indices[0]]] += 1
                            counters['quota_region_check_count'] += 3
                            if any(count < quota for count, quota in zip(region_counts, quotas)):
                                return
                            if not compile_quota:
                                break
                            counters['extension_attempt_count'] += 1
                            quota_bounds = quota_slope_bounds(lowers, uppers, bounds, region_counts)
                            lowers = uppers = None
                            if quota_bounds is None:
                                return
                            lower, upper = quota_bounds
                            quota_tightened = lower > bounds[0] or upper < bounds[1]
                            bounds = (lower, upper,
                                      bounds[2] if lower == bounds[0] else (),
                                      bounds[3] if upper == bounds[1] else ())
                            quota_bounds = None
                            # Optional omissions cannot invalidate this
                            # necessary hull. New required raw invalidate the
                            # grouping metadata; a tighter hull is propagated
                            # to its fixed point before branching.
                            quota_needed = quota_tightened
                            if not quota_tightened:
                                break
                            counters['extension_attempt_count'] += 1
                            filter_quota = True
                        duplicates = None
                        forced = []
                        if len(pool) != len(by_trace):
                            # Resolve the trace with the fewest remaining peaks first.
                            # The same groups and raw peaks remain in the complete search.
                            for indices in by_trace.values():
                                count = len(indices)
                                if count > 1:
                                    charge('dominance_member_check_count')
                                    if (duplicates is None or count < len(duplicates)
                                            or late_dominance and count == len(duplicates)):
                                        duplicates = indices
                                elif (region_counts[raw_regions[indices[0]]]
                                        == quotas[raw_regions[indices[0]]]):
                                    charge('dominance_member_check_count')
                                    if indices[0] not in required_set:
                                        forced.append(indices[0])
                        if forced:
                            updated = add_required(required, bounds, forced, ranges)
                            if updated is None:
                                return
                            mask, ranges = propagate(mask, pool, ranges, *updated, forced, prepared)
                            frame_references -= references
                            required, bounds = updated
                            references = scratch_references + 2 * mask_references + len(required) + 3 * len(ranges)
                            frame_references += references
                            counters['extension_attempt_count'] += 1
                            quota_needed = True
                            continue
                        if duplicates:
                            # When raw peaks outnumber twice the registered
                            # traces, the propagated slope range better bounds
                            # the competing choices left in this frame. Small
                            # components retain the original width schedule.
                            choice_ranks = range(len(duplicates) - 1, -1, -1)
                            if q > 2 * t:
                                charge('dominance_member_check_count', 2 * len(duplicates))
                                last_choice = max(choice_ranks, key=lambda rank: (
                                    ranges[duplicates[rank]][1] - ranges[duplicates[rank]][0]
                                ))
                            else:
                                charge('dominance_member_check_count', len(duplicates))
                                last_choice = max(choice_ranks, key=lambda rank: (
                                    ordered[duplicates[rank]].transition.physical_position_interval_px.maximum
                                    - ordered[duplicates[rank]].transition.physical_position_interval_px.minimum
                                ))

                            def duplicate_choice(position):
                                rank = (last_choice if position == len(duplicates) - 1 else position
                                        if position < last_choice else position + 1)
                                return duplicates[rank]

                            removed = 0
                            for index in duplicates:
                                words()
                                removed |= bit(index)
                            words()
                            base = mask ^ removed
                            removed = 0
                            by_trace.clear()
                            required_set = None
                            forced = ()
                            optional = conflict = ()
                            indices = ()
                            region_counts = ()
                            for rank in range(len(duplicates) - 1):
                                index = duplicate_choice(rank)
                                updated = add_required(required, bounds, (index,), ranges)
                                if updated is None:
                                    continue
                                reference_peak(2 * mask_references)
                                words()
                                counters['extension_attempt_count'] += 1
                                child_mask, child_ranges = propagate(
                                    base | bit(index), pool, ranges, *updated, (index,), prepared, selected=index)
                                descend(child_mask, *updated, child_ranges, len(duplicates))
                                child_mask = 0
                                child_ranges = None
                                updated = None
                            # The final choice also contains the zero-peak
                            # case. Its frame is reused, so only branches that
                            # require a new trace increase the search depth.
                            words()
                            mask = base | bit(duplicate_choice(len(duplicates) - 1))
                            charge('dominance_member_check_count', len(duplicates) - 1)
                            for rank in range(len(duplicates) - 1):
                                del ranges[duplicate_choice(rank)]
                            counters['extension_attempt_count'] += 1
                            continue
                        conflict = next(((first, second) for first, second in zip(pool, pool[1:])
                                         if not linked(first, second)), None)
                        if (depth == 1 and unique_traces and not required and len(pool) >= 3
                                and len(completed) == component_start and conflict is not None and conflict == (pool[-2], pool[-1])
                                and all(region_counts[raw_regions[i]] > quotas[raw_regions[i]] for i in conflict)
                                and linked(pool[-3],pool[-1])):
                            # Both alternatives keep the complete linked prefix. An explanation
                            # cannot contain both consecutive non-linked original raws. Only
                            # if both complete leaves pass the unchanged closed clips is their
                            # maximal covering set known without required-range propagation.
                            prefix = initial_polygon(pool[0])
                            for rank in range(len(pool)-2):
                                prefix = clip_raw(prefix,pool[rank])
                                if not prefix:
                                    break
                            if prefix:
                                def closed_leaf(index):
                                    vertices = clip_raw(prefix,index,len(prefix))
                                    return bool(vertices) and all(math.isfinite(value) for vertex in vertices for value in vertex)
                                if all(closed_leaf(index) for index in conflict):
                                    if len(completed) + 2 > p:
                                        raise _BoundExceeded('completed_path_bound')
                                    reference_peak(2 * mask_references)
                                    words(2)
                                    completed.extend((component, mask ^ bit(index)) for index in conflict)
                                    completed_references += 2 * mask_references
                                    counters['peak_completed_path_count'] = max(counters['peak_completed_path_count'],len(completed))
                                    return
                            prefix = None
                        if conflict is None:
                            conflict = physical_conflict(pool)
                        if conflict is None:
                            remove = []
                            for rank in range(component_start, len(completed)):
                                old = completed[rank][1]
                                # Quota propagation may have tightened this
                                # mask since the entry dominance check. A
                                # completed superset already represents it.
                                if not dominance_still_valid and contained(mask, old):
                                    return
                                if contained(old, mask):
                                    remove.append(rank)
                            for rank in reversed(remove):
                                old_component, _ = completed.pop(rank)
                                completed_references -= _mask_numeric_slots(len(old_component))
                            if len(completed) == p:
                                raise _BoundExceeded("completed_path_bound")
                            # Complete-path handoff: release every local index
                            # buffer before its mask enters completed storage.
                            # Rebind rather than mutate branch dictionaries:
                            # suspended callers may still own the entry state.
                            pool = by_trace = required_set = required = bounds = ranges = None
                            forced = optional = conflict = indices = duplicates = region_counts = remove = None
                            updated = child_ranges = old_component = None
                            base = removed = difference = old = child_mask = 0
                            _ = index = rank = dominance_forced = None
                            # Parent descend arguments can retain the original
                            # immutable required set, entry interval storage,
                            # mask and up to six bound/endpoint-owner slots.
                            # Reserve the terminal mask independently as well;
                            # tail updates may have replaced every entry owner.
                            terminal_references = (
                                entry_required_count + entry_range_references
                                + 2 * mask_references + 6
                            )
                            frame_references += terminal_references - references
                            references = terminal_references
                            completed.append((component, mask))
                            completed_references += mask_references
                            counters['peak_completed_path_count'] = max(
                                counters['peak_completed_path_count'], len(completed),
                            )
                            reference_peak()
                            return
                        # Partition by the last omitted conflict owner. Each
                        # recursive branch requires at least one new trace;
                        # the optional final branch reuses the current frame.
                        charge('dominance_member_check_count', len(conflict))
                        optional = tuple(index for index in conflict if index not in required_set)
                        if not optional:
                            return
                        charge('dominance_member_check_count', len(optional))
                        optional = tuple(sorted(optional, key=lambda index: (
                            -(ordered[index].transition.physical_position_interval_px.maximum
                              - ordered[index].transition.physical_position_interval_px.minimum),
                            orders[index], index,
                        )))
                        by_trace.clear()
                        required_set = None
                        forced = ()
                        conflict = ()
                        indices = ()
                        region_counts = ()
                        base = removed = 0
                        for rank in range(len(optional) - 1):
                            index = optional[rank]
                            updated = add_required(required, bounds, optional[rank + 1:], ranges)
                            if updated is None:
                                continue
                            reference_peak(2 * mask_references)
                            words()
                            counters['extension_attempt_count'] += 1
                            child_mask, child_ranges = propagate(
                                mask ^ bit(index), pool, ranges, *updated, optional[rank + 1:], prepared, index)
                            descend(child_mask, *updated, child_ranges, len(optional))
                            child_mask = 0
                            child_ranges = None
                            updated = None
                        words()
                        mask ^= bit(optional[-1])
                        charge('dominance_member_check_count')
                        del ranges[optional[-1]]
                        counters['extension_attempt_count'] += 1
                finally:
                    prepared.clear()
                    frame_references -= references

            # DAG viability is an initial conservative upper set. Later
            # exclusions use exact conflict branching and fixed trace quotas;
            # recomputing this upper set cannot add a valid interpretation.
            region_counts = [0, 0, 0]
            unique_traces = True
            last_order = None
            for index in component:
                charge('dominance_member_check_count')
                if orders[index] != last_order:
                    region_counts[raw_regions[index]] += 1
                else:
                    unique_traces = False
                last_order = orders[index]
            counters['seed_count'] += 1
            counters['quota_region_check_count'] += 3
            if any(count < quota for count, quota in zip(region_counts, quotas)):
                continue
            reference_peak(8 * q + 2 * t)
            viable = component if unique_traces and all(
                linked(first, second) for first, second in zip(component, component[1:])
            ) else viability(component)
            if not viable:
                continue
            # Search ranks only represent raw points that passed the original
            # DAG viability proof. Reuse the existing component owner so the
            # original and compacted index lists do not survive together.
            viable_count = len(viable)
            if viable_count != q:
                charge('dominance_member_check_count')
                components[component_id] = component = viable
                q = viable_count
            viable = None
            limbs = (q + sys.int_info.bits_per_digit - 1) // sys.int_info.bits_per_digit
            mask_references = _mask_numeric_slots(q)
            ranks.update((index, rank) for rank, index in enumerate(component))
            # A stored raw bit occupies at most one existing numeric slot.
            cache_bits = mask_references == 1
            # Run maximality at path completion for multi-limb masks and
            # schedule duplicate traces from the other end.
            late_dominance = limbs > 1
            if cache_bits:
                for index in component:
                    charge('dominance_member_check_count', limbs)
                    ranks[index] = 1 << ranks[index]

            charge('dominance_member_check_count',
                   2 * ((q + sys.int_info.bits_per_digit) // sys.int_info.bits_per_digit))
            initial_mask = (1 << q) - 1
            # The root has the same unconstrained necessary interval for each
            # viable raw. Share that tuple in its existing branch-owned range
            # map, so tail exclusions use the same ordered membership as all
            # children instead of repeatedly decoding their numeric mask.
            reference_peak(q + 2)
            charge('dominance_member_check_count', q)
            visit(initial_mask, frozenset(), base_bounds, 1,
                  dict.fromkeys(component, base_bounds[:2]))
        # Numeric pair bounds are no longer consumed once search is complete.
        physical_cache = {}
        # Every qualified path has at most one raw per registered trace.
        # Use this scalar upper bound only when it fits the unchanged pool;
        # otherwise retain the exact charged count before materialization.
        output_scratch = max(t, (p + 63) // 64)
        output_references = len(completed) * t
        if completed_references + frame_references + output_references + output_scratch > point_reference_limit:
            output_references = 0
            for component, mask in completed:
                charge('dominance_member_check_count', (
                    len(component) + sys.int_info.bits_per_digit - 1) // sys.int_info.bits_per_digit)
                output_references += mask.bit_count()
        reference_peak(output_references + output_scratch)
        paths = []
        for component, mask in completed:
            selected = []
            output_limbs = (len(component) + sys.int_info.bits_per_digit - 1) // sys.int_info.bits_per_digit
            if output_limbs == 1:
                for index in component:
                    charge('dominance_member_check_count')
                    if mask & ranks[index]:
                        selected.append(ordered[index].transition.transition_id)
            else:
                # Decode only the selected ranks of a multi-limb mask. Each
                # byte lookup and each returned raw index pays its own visit.
                charge('dominance_member_check_count', output_limbs)
                data = mask.to_bytes((len(component) + 7) // 8, 'little')
                charge('dominance_member_check_count', len(data))
                for byte_rank, byte in enumerate(data):
                    offsets = _SET_BIT_OFFSETS[byte]
                    charge('dominance_member_check_count', len(offsets))
                    for offset in offsets:
                        index = component[byte_rank * 8 + offset]
                        selected.append(ordered[index].transition.transition_id)
                data = None
            # Component ranks already follow search trace order; a path has
            # no repeated trace. Only the reverse traversal needs reversal.
            paths.append(tuple(reversed(selected)) if reverse_search else tuple(selected))
        return finish(tuple(sorted(paths, key=lambda path: tuple(map(str, path)))))
    except _BoundExceeded as error:
        return finish(reason=str(error))
