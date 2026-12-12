"""Complete slope sweeps for small sets of native peaks."""

import math
import sys


class _SweepUnavailable(Exception):
    pass


def _sort_slopes(values, charge):
    class _OrderedSlope(float):
        def __lt__(self, other):
            charge()
            return super().__lt__(other)

    return sorted(values, key=_OrderedSlope)


def _sweep_groups(points, lower, upper, quotas, components, charge):
    available = []
    use_sweep = False
    minimum = sum(quotas)
    for component in components:
        if len(component) < minimum:
            continue
        regions = ([], [], [])
        previous = {}
        competing_traces = set()
        overlapping = False
        for index in component:
            charge()
            point = points[index]
            trace = point.trace_ordinal
            prior = previous.get(trace)
            if prior is not None:
                competing_traces.add(trace)
                overlapping |= upper[prior] >= lower[index]
            previous[trace] = index
            regions[point.spatial_region_index].append(index)
        grouped = []
        for quota, indices in zip(quotas, regions, strict=True):
            charge(len(indices))
            traces = {points[index].trace_ordinal for index in indices}
            if len(traces) < quota:
                break
            grouped.append((len(traces) - quota, len(indices), quota, indices))
        else:
            if overlapping:
                return ()
            # Resolve the tightest physical trace quota before reading the
            # remaining regions of the same possibility.
            grouped.sort(key=lambda item: item[:2])
            available.append(grouped)
            use_sweep |= len(competing_traces) >= 3
    return tuple(available) if use_sweep else ()


def _anchor_intervals(points, lower, upper, anchor, grouped, slope_bounds, count_pair, charge, reserve):
    anchor_trace = points[anchor].trace_coordinate_px
    anchor_lower = lower[anchor]
    lo, hi = slope_bounds
    intervals = []

    for _, _, quota, indices in grouped:
        reserve(3 * (len(intervals) + len(indices)) + 5 * len(indices))
        hulls = {}
        for index in indices:
            point = points[index]
            distance = point.trace_coordinate_px - anchor_trace
            if distance:
                count_pair(2)
                left = math.nextafter(lower[index] - anchor_lower, -math.inf)
                right = math.nextafter(upper[index] - anchor_lower, math.inf)
                if distance < 0:
                    left, right = right, left
                left = max(lo, math.nextafter(left / distance, -math.inf))
                right = min(hi, math.nextafter(right / distance, math.inf))
                if left > right:
                    continue
            else:
                charge()
                # The enlarged intervals on this trace have been proved
                # disjoint, including their closed endpoints.
                if index != anchor:
                    continue
                left, right = lo, hi
            intervals.append((index, left, right))
            previous = hulls.get(point.trace_ordinal)
            hulls[point.trace_ordinal] = ((left, right) if previous is None else
                                           (min(previous[0], left), max(previous[1], right)))
        if len(hulls) < quota:
            return None
        charge(len(hulls))
        lo = max(lo, _sort_slopes((left for left, _ in hulls.values()), charge)[quota - 1])
        hi = min(hi, _sort_slopes((right for _, right in hulls.values()), charge)[-quota])
        if lo > hi:
            return None
    return intervals, lo, hi


def _admit_sweep_mask(maximal, active, first, last, region_masks, charge, reserve):
    charge()
    previous = maximal.get(active)
    if previous is not None:
        if last - first > previous[1] - previous[0]:
            maximal[active] = first, last
        return
    for quota, region_mask in region_masks:
        charge(2)
        if (active & region_mask).bit_count() < quota:
            return
    reserve(len(maximal))
    dominated = []
    for other in maximal:
        charge(2)
        shared = other & active
        if shared == active:
            return
        if shared == other:
            dominated.append(other)
    for other in dominated:
        charge()
        del maximal[other]
    reserve(len(dominated) + 3)
    maximal[active] = first, last


def _sweep_closed_events(intervals, low, high, bits, region_masks, maximal, charge, reserve):
    opens, closes = {}, {}
    active = 0
    reserve(8 * len(intervals) + 8)
    for index, start, stop in intervals:
        charge()
        if start > high or stop < low:
            continue
        bit = bits[index]
        if start <= low:
            charge()
            active |= bit
        elif start in opens:
            charge()
            opens[start] |= bit
        else:
            opens[start] = bit
        if stop < high:
            if stop in closes:
                charge()
                closes[stop] |= bit
            else:
                closes[stop] = bit

    live = 3 * len(intervals) + 5 * (len(opens) + len(closes) + 1)
    reserve(live)
    events = _sort_slopes({*opens, *closes, high}, charge)
    last_growth = low
    grew = True
    for moment in events:
        entering = opens.get(moment, 0)
        if entering:
            charge()
            active |= entering
            last_growth, grew = moment, True
        exiting = closes.get(moment, 0)
        if not exiting and moment != high:
            continue
        # Until the next exit, additions only grow the possible member set.
        # Keep that maximal closed event, including simultaneous starts.
        if grew:
            _admit_sweep_mask(maximal, active, last_growth, moment, region_masks, charge,
                              lambda extra: reserve(live + extra))
        if exiting:
            charge()
            active ^= exiting
            grew = False


def _strict_path(points, bits, mask, slopes, reference, maximum_slope, guard, linked, charge):
    left, right = slopes
    slope = left + (right - left) * 0.5
    if not -maximum_slope < slope < maximum_slope:
        return None
    low, high = -math.inf, math.inf
    path = []
    previous = None
    charge(len(points))
    for index, (point, bit) in enumerate(zip(points, bits, strict=True)):
        if not mask & bit:
            continue
        interval = point.physical_position_interval_px
        delta = slope * (point.trace_coordinate_px - reference)
        low = max(low, math.nextafter(interval.minimum + guard - delta, math.inf))
        high = min(high, math.nextafter(interval.maximum - guard - delta, -math.inf))
        if low >= high or previous is not None and not linked(previous, index):
            return None
        path.append(point.transition_id)
        previous = index
    return tuple(path)


def sweep_native_trace_paths(points, quotas, components, *, trace_count, reference, maximum_slope, magnitude, guard,
                             slope_bounds, linked, count_pair, charge, reference_peak, reference_limit,
                             reverse_search, attempted_path):
    """Return the full path set only when every outward maximum has a strict witness.

    At any feasible slope, translate a candidate line until it touches the
    largest enlarged lower bound of any of its members. The anchored line
    still covers all of those members. Every path is therefore contained in
    an upper mask from this sweep. A quota eliminates a mask only through
    necessary trace bounds. Disjoint intervals within a trace ensure that
    each active raw bit counts for a distinct trace. An upper maximum must
    independently satisfy the original links and have a line strictly
    inside every original interval. An unsupported maximum leaves the
    search to the original clipper, with the work already spent retained.
    """
    count = len(points)
    if (not 3 <= trace_count < count <= sys.int_info.bits_per_digit or not 0 < maximum_slope < 1
            or magnitude >= 2**31 or abs(reference) >= 2**31
            or any(not 0 <= point.trace_coordinate_px < 2**31 for point in points)):
        return None
    stable = 6 * count + 2 * trace_count + 24
    if 10 * count + 2 * trace_count + 24 > reference_limit:
        return None
    maximal = {}

    def reserve(extra):
        total = stable + 3 * len(maximal) + extra
        if total > reference_limit:
            raise _SweepUnavailable
        reference_peak(total)

    try:
        reserve(4 * count)
        bits = tuple(1 << index for index in range(count))
        charge(count)
        lower = tuple(math.nextafter(point.physical_position_interval_px.minimum - guard, -math.inf)
                      for point in points)
        upper = tuple(math.nextafter(point.physical_position_interval_px.maximum + guard, math.inf)
                      for point in points)
        groups = _sweep_groups(points, lower, upper, quotas, components, charge)
        if not groups:
            return None
        for grouped in groups:
            charge(sum(len(indices) for _, _, _, indices in grouped))
            region_masks = tuple((quota, sum(bits[index] for index in indices))
                                 for _, _, quota, indices in grouped)
            for _, _, _, indices in grouped:
                for anchor in indices:
                    charge()
                    candidate = _anchor_intervals(points, lower, upper, anchor, grouped, slope_bounds,
                                                  count_pair, charge, reserve)
                    if candidate is not None:
                        _sweep_closed_events(*candidate, bits, region_masks, maximal, charge, reserve)
                    candidate = None
        if not maximal or len(maximal) > count:
            return None
        paths = []
        emitted_references = 0
        for mask, slopes in maximal.items():
            members = mask.bit_count()
            reserve(emitted_references + 2 * members + len(paths))
            attempted_path()
            path = _strict_path(points, bits, mask, slopes, reference, maximum_slope, guard, linked, charge)
            if path is None:
                return None
            paths.append(tuple(reversed(path)) if reverse_search else path)
            emitted_references += members
        return tuple(sorted(paths, key=lambda path: tuple(map(str, path))))
    except _SweepUnavailable:
        return None
