"""Robust representative lines for already-bound transition families."""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
import math

import numpy as np
from scipy.optimize import least_squares

from ...domain import FiniteInterval
from ...geometry.convex import convex_hull
from ..robust_statistics import measurement_median
from .measurement_points import TransitionPoint
from .line_observations import (
    CompleteTransitionLineEvaluation,
    CompleteTransitionLineFailureKind,
    CompleteTransitionLineSolution,
    CompleteTransitionLineWork,
    ConstrainedLineFitReceipt,
    PhysicalLineRegion,
    RobustLineFitReceipt,
)
from .model import PhotoBoundaryMeasurementSpec


# Existing closed-set arithmetic allowance, not additional physical support.
LINE_REGION_ARITHMETIC_EPSILON_PX = 1.0e-9


@dataclass(frozen=True)
class TransitionLineFit:
    slope: float
    intercept: float
    residuals: np.ndarray
    selected_points: tuple[TransitionPoint, ...]
    receipt: RobustLineFitReceipt | ConstrainedLineFitReceipt


def _clip_line_region(
    vertices: tuple[tuple[float, float], ...],
    position_coefficient: float,
    slope_coefficient: float,
    limit: float,
    *,
    _work: dict[str, int] | None = None,
) -> tuple[tuple[float, float], ...]:
    """Intersect a bounded line-parameter region with one closed half-plane."""

    if _work is not None:
        _work["polygon_clip_count"] += 1
    if not vertices:
        return ()
    result: list[tuple[float, float]] = []
    if _work is not None:
        _work["polygon_vertex_evaluation_count"] += len(vertices) + 1
    previous = vertices[-1]
    previous_value = position_coefficient * previous[0] + slope_coefficient * previous[1] - limit
    epsilon = LINE_REGION_ARITHMETIC_EPSILON_PX
    previous_inside = previous_value <= epsilon
    for current in vertices:
        current_value = position_coefficient * current[0] + slope_coefficient * current[1] - limit
        current_inside = current_value <= epsilon
        if previous_inside != current_inside:
            # Only crossings consume the epsilon-snapped signed distances.
            # Keep the original closed-set convention and interpolation order.
            first_distance = 0.0 if previous_inside and previous_value >= -epsilon else previous_value
            second_distance = 0.0 if current_inside and current_value >= -epsilon else current_value
            fraction = first_distance / (first_distance - second_distance)
            point = (
                previous[0] + fraction * (current[0] - previous[0]),
                previous[1] + fraction * (current[1] - previous[1]),
            )
            if not result or point != result[-1]:
                result.append(point)
        if current_inside and (not result or current != result[-1]):
            result.append(current)
        previous = current
        previous_value = current_value
        previous_inside = current_inside
    if len(result) > 1 and result[0] == result[-1]:
        result.pop()
    return tuple(result)


def physical_line_region(
    trace_intervals: tuple[tuple[float, FiniteInterval], ...],
    maximum_slope: float,
    reference_trace_px: float,
    *,
    work: dict[str, int] | None = None,
    prefix_preparation: LinePrefixPreparation | None = None,
) -> PhysicalLineRegion | None:
    """Retain all raw-physical straight-line states without another fit or LP.

    The first trace and the existing slope cap provide a bounded superset.
    Each of the 2N closed half-planes adds at most one vertex: O(N**2)
    work and O(N) storage, including valid point and segment degeneracies.
    Connection allowance does not make an infeasible physical family close.
    """

    if not math.isfinite(maximum_slope) or maximum_slope <= 0.0:
        raise ValueError("physical line inputs are invalid")
    return physical_line_region_in_slopes(
        trace_intervals, FiniteInterval(-maximum_slope, maximum_slope),
        reference_trace_px, work=work, prefix_preparation=prefix_preparation,
    )


def physical_line_region_in_slopes(
    trace_intervals: tuple[tuple[float, FiniteInterval], ...],
    slopes: FiniteInterval,
    reference_trace_px: float,
    *,
    work: dict[str, int] | None = None,
    prefix_preparation: LinePrefixPreparation | None = None,
) -> PhysicalLineRegion | None:
    """Shared clipping owner; optional counters do not alter its arithmetic."""

    if (
        not trace_intervals
        or not math.isfinite(reference_trace_px)
        or any(not math.isfinite(trace) for trace, _ in trace_intervals)
    ):
        raise ValueError("physical line inputs are invalid")
    remaining = trace_intervals
    if prefix_preparation is not None and len(trace_intervals) >= LINE_PREFIX_RAW_INTERVALS:
        vertices, consumed = prefix_preparation.clip(trace_intervals, slopes, reference_trace_px, work)
        remaining = remaining[consumed:]
    else:
        vertices = _line_region_seed(trace_intervals[0], slopes, reference_trace_px)
    if vertices:
        vertices = _clip_trace_intervals(vertices, remaining, reference_trace_px, work=work)
    return PhysicalLineRegion(reference_trace_px, vertices) if vertices else None


def _line_region_seed(first, slopes, reference_trace_px):
    first_trace, interval = first
    distance = first_trace - reference_trace_px
    offsets = (slopes.minimum * distance, slopes.maximum * distance)
    minimum = interval.minimum - max(offsets)
    maximum = interval.maximum - min(offsets)
    return (
        (minimum, slopes.minimum),
        (maximum, slopes.minimum),
        (maximum, slopes.maximum),
        (minimum, slopes.maximum),
    )


def _clip_trace_intervals(vertices, intervals, reference_trace_px, *, work):
    for trace, interval in intervals:
        distance = trace - reference_trace_px
        vertices = _clip_line_region(vertices, 1.0, distance, interval.maximum, _work=work)
        vertices = _clip_line_region(vertices, -1.0, -distance, -interval.minimum, _work=work)
        if not vertices:
            return ()
    return vertices


LINE_PREFIX_RAW_INTERVALS = 4
LINE_PREFIX_CACHE_MAXIMUM_ENTRIES = 32


def line_prefix_cache_bound(entry_count):
    # One unit covers four input pairs, tuple/slice scratch, <=12 vertices
    # and the dictionary entry. Eight pairs and <=20 vertices cost two units.
    return 512 + 3072 * entry_count if entry_count else 0


def line_prefix_capacities(units):
    extended = units // 4
    return units - 2*extended, extended


class LinePrefixPreparation:
    """Two bounded FIFO tables. Only a repeated prefix can extend by another block."""

    def __init__(self, capacity):
        self.capacity, self.extension_capacity = line_prefix_capacities(capacity)
        self.clipped = {}
        self.extended = {}

    @staticmethod
    def _store(table, capacity, key, vertices, work, field):
        if len(table) == capacity:
            del table[next(iter(table))]
        elif work is not None:
            work[field] += 1
        table[key] = vertices

    def clip(self, intervals, slopes, reference, work):
        n = LINE_PREFIX_RAW_INTERVALS
        prefix = intervals[:n]
        key = (prefix, slopes, reference)
        vertices = self.clipped.get(key)
        if work is not None:
            work["polygon_prefix_lookup_count"] += 1
        if vertices is None:
            initial = _line_region_seed(prefix[0], slopes, reference)
            vertices = _clip_trace_intervals(initial, prefix, reference, work=work)
            if self.capacity:
                self._store(self.clipped, self.capacity, key, vertices, work, "polygon_prefix_cache_entry_count")
            return vertices, n
        if work is not None:
            work["polygon_prefix_reuse_count"] += 1
        if not vertices or not self.extension_capacity or len(intervals) < 2*n:
            return vertices, n
        # The whole key is required even after the shorter entry is evicted.
        complete = (intervals[:2*n], slopes, reference)
        extended = self.extended.get(complete)
        if work is not None:
            work["polygon_extension_lookup_count"] += 1
        if extended is None:
            extended = _clip_trace_intervals(vertices, intervals[n:2*n], reference, work=work)
            self._store(self.extended, self.extension_capacity, complete, extended,
                        work, "polygon_extension_cache_entry_count")
        elif work is not None:
            work["polygon_extension_reuse_count"] += 1
        return extended, 2*n

    def clear(self):
        self.clipped.clear()
        self.extended.clear()


def physical_line_region_intersection_work_bound(
    left_vertex_count: int,
    right_vertex_count: int,
) -> dict[str, int]:
    """Return a conservative bound for one complete region intersection.

    The left region is the polygon being clipped and the right region supplies
    the support slabs.  Four axis slabs and two slabs for each right edge give
    ``H = 2 * Vr + 4`` possible clips.  A clip can add at most one vertex, so
    the sum of the repeated closing-vertex evaluations is bounded by
    ``H * (Vl + 1) + H * (H - 1) // 2``.  The other entries keep the
    reference-change and support-projection work visible without adding fields
    to an existing numerical-work receipt.  The scratch bound counts borrowed
    input vertices separately from the simultaneously live polygon and support
    slots: a clip may retain the old tuple while its result list and returned
    tuple coexist, while the changed right tuple and support values remain live.
    """

    if (
        type(left_vertex_count) is not int
        or left_vertex_count < 1
        or type(right_vertex_count) is not int
        or right_vertex_count < 1
    ):
        raise ValueError("physical line intersection counts must be positive integers")
    half_plane_count = 2 * right_vertex_count + 4
    return {
        "half_plane_count": half_plane_count,
        "polygon_clip_count": half_plane_count,
        "polygon_vertex_evaluation_count": (
            half_plane_count * (left_vertex_count + 1)
            + half_plane_count * (half_plane_count - 1) // 2
        ),
        # Two axis projections plus one projection for every right vertex per
        # possible right edge.  Zero-length edges only reduce the actual work.
        "support_projection_evaluation_count": (
            2 * right_vertex_count + right_vertex_count * right_vertex_count
        ),
        "reference_change_vertex_count": right_vertex_count,
        # Three polygon slots cover the largest input tuple, result list, and
        # returned tuple during a clip.  Three right-domain slots cover the
        # borrowed input, changed-basis tuple, and support values.  The fixed
        # allowance covers one crossing vertex per result plus scalar/edge
        # temporaries; input vertices are not charged as newly allocated data.
        "scratch_vertex_bound": (
            3 * (left_vertex_count + half_plane_count)
            + 3 * right_vertex_count
            + 8
        ),
    }


def intersect_physical_line_regions(
    left: PhysicalLineRegion,
    right: PhysicalLineRegion,
    *,
    work: dict[str, int] | None = None,
) -> PhysicalLineRegion | None:
    """Intersect two complete correlated physical line regions.

    Both inputs are already-typed raw physical domains; this helper does not
    infer membership, roles, or any independent position/slope votes.  The
    returned region uses ``left.reference_trace_px``.  Right vertices are
    changed to that basis with ``p_new = p_old + slope * (new_ref - old_ref)``
    before the complete convex intersection is clipped.  Axis and edge-normal
    support slabs retain point, segment, tangent, and two-dimensional domains.
    """

    if not isinstance(left, PhysicalLineRegion) or not isinstance(right, PhysicalLineRegion):
        raise ValueError("physical line intersection requires typed regions")
    if work is not None:
        if not isinstance(work, dict):
            raise TypeError("physical line intersection work must be a mutable dictionary")
        for key in ("polygon_clip_count", "polygon_vertex_evaluation_count"):
            value = work.setdefault(key, 0)
            if type(value) is not int or value < 0:
                raise ValueError("physical line intersection work counts must be non-negative integers")

    reference = left.reference_trace_px
    reference_delta = reference - right.reference_trace_px
    right_vertices = tuple(
        (position + slope * reference_delta, slope)
        for position, slope in right.vertices
    )
    if any(
        not math.isfinite(value)
        for vertex in right_vertices
        for value in vertex
    ):
        raise ValueError("physical line intersection change of basis is non-finite")

    vertices = left.vertices

    def clip_support(normal_x: float, normal_y: float, values: tuple[float, ...]) -> bool:
        nonlocal vertices
        minimum = min(values)
        maximum = max(values)
        vertices = _clip_line_region(
            vertices, normal_x, normal_y, maximum, _work=work,
        )
        if not vertices:
            return False
        vertices = _clip_line_region(
            vertices, -normal_x, -normal_y, -minimum, _work=work,
        )
        return bool(vertices)

    # Axis slabs are necessary for point and segment regions, even when no
    # non-zero edge normal exists.
    for axis in (0, 1):
        values = tuple(vertex[axis] for vertex in right_vertices)
        if not clip_support(1.0 if axis == 0 else 0.0,
                            1.0 if axis == 1 else 0.0, values):
            return None

    previous = right_vertices[-1]
    for current in right_vertices:
        delta_position = current[0] - previous[0]
        delta_slope = current[1] - previous[1]
        previous = current
        length = math.hypot(delta_position, delta_slope)
        if length == 0.0:
            continue
        normal_x = -delta_slope / length
        normal_y = delta_position / length
        values = tuple(
            normal_x * position + normal_y * slope
            for position, slope in right_vertices
        )
        if not clip_support(normal_x, normal_y, values):
            return None
    return PhysicalLineRegion(reference, vertices) if vertices else None


def physical_line_alternative_work_bound(
    vertex_count: int, candidate_counts: tuple[int, ...],
) -> int:
    """Bound complete hull propagation before evaluating any line state."""
    if (type(vertex_count) is not int or vertex_count < 1 or type(candidate_counts) is not tuple
            or any(type(count) is not int or count < 0 for count in candidate_counts)):
        raise ValueError('physical alternatives require finite non-negative input counts')
    rows = len(candidate_counts)
    unique = sum(count == 1 for count in candidate_counts)
    ambiguous = sum(count > 1 for count in candidate_counts)
    candidates = sum(count for count in candidate_counts if count > 1)
    passes = 1 + sum(max(0, count - 1) for count in candidate_counts)
    # Single-choice rows have immutable constraints and are compiled once.
    # Every later nonterminal pass removes at least one ambiguous candidate.
    # Two clips per row add at most two vertices, including failed passes.
    return (4096 + 64 * (unique + 1) * (vertex_count + 2 * unique + 8)
            + 64 * passes * ((ambiguous + 1) * (vertex_count + 2 * rows + 8)
                             + candidates + 8))


def propagate_physical_line_alternatives(
    original: PhysicalLineRegion,
    rows: tuple[tuple[float, tuple[FiniteInterval, ...]], ...],
) -> tuple[PhysicalLineRegion | None, tuple[tuple[int, ...], ...], int]:
    """Remove only choices excluded by the complete common physical domain.

    Each row's interval hull is a necessary constraint, never a selected
    peak. Compile every row before testing any alternative; no favorable
    prefix, canonical line or marginal slope/location combination is used.
    A remaining multi-choice row is still unresolved. The result carries
    no measurement identity, role, connection or output permission.
    """
    if (not isinstance(original, PhysicalLineRegion)
            or type(rows) is not tuple
            or any(type(row) is not tuple or len(row) != 2 for row in rows)
            or any(type(choices) is not tuple or type(trace) not in (int, float) or not math.isfinite(trace)
                   or any(not isinstance(value, FiniteInterval) for value in choices)
                   for trace, choices in rows)):
        raise ValueError('physical alternatives require complete frozen interval rows')
    indices = tuple(tuple(range(len(choices))) for _, choices in rows)
    if any(not choices for choices in indices):
        return None, tuple(() for _ in rows), 0
    if not rows:
        return original, (), 0
    maximum_passes = 1 + sum(len(choices) - 1 for choices in indices)
    fixed = original.vertices
    ambiguous = []
    for index, (trace, choices) in enumerate(rows):
        if len(choices) != 1:
            ambiguous.append(index)
            continue
        distance = trace - original.reference_trace_px
        fixed = _clip_line_region(fixed, 1.0, distance, choices[0].maximum)
        fixed = _clip_line_region(fixed, -1.0, -distance, -choices[0].minimum)
        if not fixed:
            return None, tuple(() for _ in rows), 1
    for pass_count in range(1, maximum_passes + 1):
        vertices = fixed
        for index in ambiguous:
            trace, choices = rows[index]
            allowed = indices[index]
            distance = trace - original.reference_trace_px
            low = min(choices[index].minimum for index in allowed)
            high = max(choices[index].maximum for index in allowed)
            vertices = _clip_line_region(vertices, 1.0, distance, high)
            vertices = _clip_line_region(vertices, -1.0, -distance, -low)
            if not vertices:
                return None, tuple(() for _ in rows), pass_count
        common = PhysicalLineRegion(original.reference_trace_px, vertices)
        survivors = list(indices)
        for index in ambiguous:
            trace, choices = rows[index]
            allowed = indices[index]
            projection = common.project(trace)
            survivors[index] = tuple(choice for choice in allowed
                if choices[choice].maximum >= projection.minimum - LINE_REGION_ARITHMETIC_EPSILON_PX
                and choices[choice].minimum <= projection.maximum + LINE_REGION_ARITHMETIC_EPSILON_PX)
        retained = tuple(survivors)
        if any(not choices for choices in retained):
            return None, tuple(() for _ in rows), pass_count
        if retained == indices:
            return common, retained, pass_count
        indices = retained
    raise AssertionError('complete physical propagation exceeded its strict elimination bound')


def _huber_edge_minimum(
    residuals: tuple[float, ...],
    changes: tuple[float, ...],
    delta: float,
    work: dict[str, int],
) -> float:
    """Minimize one closed edge using at most two kink events per point."""

    work["edge_count"] += 1
    work["gradient_point_evaluation_count"] += len(residuals)
    derivative = math.fsum(
        change * min(delta, max(-delta, residual))
        for residual, change in zip(residuals, changes, strict=True)
    )
    if derivative >= 0.0:
        return 0.0
    active: list[float] = []
    events: list[tuple[float, float, int]] = []
    for residual, change in zip(residuals, changes, strict=True):
        if change == 0.0:
            continue
        entry, leave = sorted(((-delta - residual) / change, (delta - residual) / change))
        square = change * change
        if entry <= 0.0 < leave:
            active.append(square)
        if 0.0 < entry < 1.0:
            events.append((entry, square, 1))
        if 0.0 < leave < 1.0:
            events.append((leave, -square, -1))
    work["event_count"] += len(events)
    events.sort()
    curvature = math.fsum(active)
    active_count = len(active)
    previous = 0.0
    index = 0
    while index < len(events):
        fraction = events[index][0]
        work["event_visit_count"] += 1
        next_derivative = math.fsum((derivative, curvature * (fraction - previous)))
        if curvature > 0.0 and next_derivative >= 0.0:
            return min(fraction, max(previous, previous - derivative / curvature))
        differences = []
        first_index = index
        while index < len(events) and events[index][0] == fraction:
            differences.append(events[index][1])
            active_count += events[index][2]
            if index != first_index:
                work["event_visit_count"] += 1
            index += 1
        curvature = math.fsum((curvature, *differences)) if active_count else 0.0
        derivative = next_derivative
        previous = fraction
    if curvature > 0.0 and derivative + curvature * (1.0 - previous) >= 0.0:
        return min(1.0, max(previous, previous - derivative / curvature))
    return 1.0


def fit_complete_transition_line(
    points: tuple[TransitionPoint, ...],
    boundary_scale_px_per_mm: float,
    spec: PhotoBoundaryMeasurementSpec,
    *,
    initial_fit: TransitionLineFit | None = None,
    exact_raw_intervals: bool = False,
) -> CompleteTransitionLineEvaluation:
    """Evaluate a complete raw family on its bounded physical line polygon.

    The equal-weight Huber delta and physical allowance are fixed by the
    original measurement spec, with zero allowance for a previously measured
    native path. A feasible complete initial fit can supply an
    interior optimum. Otherwise every polygon edge is scanned analytically;
    no optimizer, subset search, or iterative repair is added. If the best
    available candidate fails the full-domain first-order gap, it is withheld.
    This floating-point check is not a directed-rounding certificate.

    For N points, clipping has at most 2N half-planes and V <= 2N+4 vertices;
    the edge sweep costs O(N V log N), with O(N+V) temporary storage. Every
    returned solution is checked against all original raw intervals again.
    """

    work = {name: 0 for name in CompleteTransitionLineWork.__dataclass_fields__}
    work["input_point_count"] = len(points)

    def finish(solution=None, failure=None):
        return CompleteTransitionLineEvaluation(solution, failure, CompleteTransitionLineWork(**work))

    failure = CompleteTransitionLineFailureKind
    if (
        len(points) < 2
        or not isinstance(spec, PhotoBoundaryMeasurementSpec)
        or type(exact_raw_intervals) is not bool
        or not math.isfinite(boundary_scale_px_per_mm)
        or boundary_scale_px_per_mm <= 0.0
        or any(
            not isinstance(point, TransitionPoint)
            or not math.isfinite(point.trace)
            or not math.isfinite(point.coordinate)
            or point.trace != point.transition.trace_coordinate_px
            or point.coordinate != point.transition.coordinate_px
            for point in points
        )
        or len({point.transition.transition_id for point in points}) != len(points)
    ):
        return finish(failure=failure.INVALID_INPUT)
    if len({point.trace for point in points}) != len(points):
        return finish(failure=failure.TRACE_IDENTITY_CONFLICT)

    ordered = tuple(sorted(points, key=lambda point: point.trace))
    reference = float(np.median([point.trace for point in ordered]))
    maximum_slope = math.tan(math.radians(spec.maximum_measurable_line_angle_degrees))
    allowance = 0.0 if exact_raw_intervals else spec.inlier_minimum_threshold_mm * boundary_scale_px_per_mm
    delta = spec.robust_loss_minimum_scale_mm * boundary_scale_px_per_mm
    if (not all(math.isfinite(value) and value > 0.0 for value in (maximum_slope, delta))
            or not math.isfinite(allowance) or allowance < 0.0):
        return finish(failure=failure.INVALID_INPUT)
    try:
        intervals = tuple((point.trace, FiniteInterval(
            point.transition.physical_position_interval_px.minimum - allowance,
            point.transition.physical_position_interval_px.maximum + allowance,
        )) for point in ordered)
        work["raw_constraint_count"] = 2 * len(intervals)
        region = physical_line_region(intervals, maximum_slope, reference, work=work)
    except (OverflowError, ValueError):
        return finish(failure=failure.NONFINITE_NUMERICAL_RESULT)
    if region is None:
        return finish(failure=failure.PHYSICAL_REGION_UNAVAILABLE)
    work["polygon_vertex_count"] = len(region.vertices)
    trace_scale = max(point.trace for point in points) - min(point.trace for point in points)
    if not math.isfinite(trace_scale) or trace_scale <= 0.0:
        return finish(failure=failure.NONFINITE_NUMERICAL_RESULT)
    normalized_traces = tuple((point.trace - reference) / trace_scale for point in points)
    vertices = tuple((position, slope * trace_scale) for position, slope in region.vertices)

    def raw_recheck(slope: float, intercept: float) -> bool:
        valid = math.isfinite(slope) and math.isfinite(intercept) and abs(slope) <= maximum_slope
        for trace, interval in intervals:
            work["raw_recheck_point_count"] += 1
            value = math.fsum((slope * trace, intercept))
            point_valid = math.isfinite(value) and interval.contains(
                value, epsilon=LINE_REGION_ARITHMETIC_EPSILON_PX,
            )
            valid = valid and point_valid
        return valid

    def evaluate(slope: float, intercept: float, *, with_gap: bool):
        residuals = tuple(point.coordinate - math.fsum((slope * point.trace, intercept)) for point in points)
        work["loss_point_evaluation_count"] += len(points)
        cost = math.fsum(
            0.5 * residual * residual if abs(residual) <= delta
            else delta * (abs(residual) - 0.5 * delta)
            for residual in residuals
        )
        gap = 0.0
        if with_gap:
            work["gradient_point_evaluation_count"] += len(points)
            clipped = tuple(min(delta, max(-delta, -residual)) for residual in residuals)
            gradient = (
                math.fsum(clipped),
                math.fsum(value * trace for value, trace in zip(clipped, normalized_traces, strict=True)),
            )
            candidate = (math.fsum((intercept, slope * reference)), slope * trace_scale)
            work["gap_vertex_evaluation_count"] += len(vertices)
            gap = max(0.0, max(math.fsum((
                gradient[0] * (candidate[0] - position),
                gradient[1] * (candidate[1] - scaled_slope),
            )) for position, scaled_slope in vertices))
        return CompleteTransitionLineSolution(slope, intercept, residuals, cost, gap)

    def accepted(solution):
        return (
            all(math.isfinite(value) for value in (
                solution.slope, solution.intercept, solution.cost,
                solution.optimality_gap, *solution.residuals,
            ))
            and solution.optimality_gap <= spec.robust_fit_tolerance * solution.cost
            and (solution.cost != 0.0 or all(value == 0.0 for value in solution.residuals))
        )

    best = None
    if isinstance(initial_fit, TransitionLineFit):
        original = {point.transition.transition_id: point for point in points}
        complete_identity = len(initial_fit.selected_points) == len(points)
        checked_ids = set()
        if complete_identity:
            for point in initial_fit.selected_points:
                work["initial_fit_point_check_count"] += 1
                identity = point.transition.transition_id
                complete_identity = complete_identity and original.get(identity) == point and identity not in checked_ids
                checked_ids.add(identity)
        try:
            if (
                complete_identity
                and math.isfinite(initial_fit.slope)
                and math.isfinite(initial_fit.intercept)
                and raw_recheck(initial_fit.slope, initial_fit.intercept)
            ):
                work["candidate_count"] += 1
                best = evaluate(initial_fit.slope, initial_fit.intercept, with_gap=True)
                if accepted(best):
                    return finish(solution=best)
        except (OverflowError, ValueError):
            return finish(failure=failure.NONFINITE_NUMERICAL_RESULT)
    try:
        for index, left in enumerate(vertices):
            right = vertices[(index + 1) % len(vertices)]
            residuals = tuple(math.fsum((left[0], left[1] * trace, -point.coordinate))
                              for point, trace in zip(points, normalized_traces, strict=True))
            changes = tuple(math.fsum((right[0] - left[0], (right[1] - left[1]) * trace))
                            for trace in normalized_traces)
            fraction = _huber_edge_minimum(residuals, changes, delta, work)
            position = left[0] + fraction * (right[0] - left[0])
            left_slope = region.vertices[index][1]
            right_slope = region.vertices[(index + 1) % len(vertices)][1]
            slope = left_slope + fraction * (right_slope - left_slope)
            intercept = position - slope * reference
            work["candidate_count"] += 1
            candidate = evaluate(slope, intercept, with_gap=False)
            if best is None or candidate.cost < best.cost:
                best = candidate
        assert best is not None
        # Re-evaluate the reported native slope/intercept, including all raw
        # loss terms and every vertex of the same complete physical domain.
        best = evaluate(best.slope, best.intercept, with_gap=True)
        if not all(math.isfinite(value) for value in (best.cost, best.optimality_gap, *best.residuals)):
            return finish(failure=failure.NONFINITE_NUMERICAL_RESULT)
        if not raw_recheck(best.slope, best.intercept):
            return finish(failure=failure.RAW_CONSTRAINT_RECHECK_FAILED)
        if not accepted(best):
            return finish(failure=failure.NUMERICAL_OPTIMALITY_UNAVAILABLE)
        return finish(solution=best)
    except (OverflowError, ValueError):
        return finish(failure=failure.NONFINITE_NUMERICAL_RESULT)


def physical_line_region_at_positions(
    region: PhysicalLineRegion,
    offset: FiniteInterval,
    positions: FiniteInterval,
) -> PhysicalLineRegion | None:
    """Project a bounded position offset, then restrict its reachable reference.

    The offset is a protective Minkowski envelope, not an independent width
    measurement. Clipping retains position/slope correlation and legal point
    or segment degeneracies without an additional LP.
    """
    if offset.width == 0.0:
        vertices = tuple((p + offset.minimum, m) for p, m in region.vertices)
    elif len({m for _, m in region.vertices}) == 1:
        slope = region.vertices[0][1]
        vertices = ((min(p for p, _ in region.vertices) + offset.minimum, slope),
                    (max(p for p, _ in region.vertices) + offset.maximum, slope))
    else:
        vertices = convex_hull(tuple(
            (p + value, m) for p, m in region.vertices
            for value in (offset.minimum, offset.maximum)
        ))
    vertices = _clip_line_region(vertices, 1.0, 0.0, positions.maximum)
    vertices = _clip_line_region(vertices, -1.0, 0.0, -positions.minimum)
    return PhysicalLineRegion(region.reference_trace_px, vertices) if vertices else None


def physical_slope_interval(
    points: tuple[TransitionPoint, ...],
    maximum_slope: float,
) -> FiniteInterval | None:
    """Return every straight-line slope allowed by measured intervals."""

    if not points or not math.isfinite(maximum_slope) or maximum_slope <= 0.0:
        raise ValueError("physical slope inputs are invalid")
    minimum = -maximum_slope
    maximum = maximum_slope
    ordered = tuple(sorted(points, key=lambda item: item.trace))
    for index, left in enumerate(ordered):
        left_interval = left.transition.physical_position_interval_px
        for right in ordered[index + 1 :]:
            delta = right.trace - left.trace
            if delta <= 0.0:
                continue
            right_interval = right.transition.physical_position_interval_px
            minimum = max(
                minimum,
                (right_interval.minimum - left_interval.maximum) / delta,
            )
            maximum = min(
                maximum,
                (right_interval.maximum - left_interval.minimum) / delta,
            )
            if minimum > maximum:
                return None
    return FiniteInterval(minimum, maximum)


def _stationary_huber_receipt(design, coordinates, initial, slope_bound, loss_scale, tolerance):
    """Recognize the interior quadratic case that terminates at the first evaluation."""
    lower_distance, upper_distance = initial[0] + slope_bound, slope_bound - initial[0]
    feasibility_margin = 1.0e-10 * max(1.0, slope_bound)
    if min(lower_distance, upper_distance) <= feasibility_margin or tolerance < np.finfo(float).eps:
        return None
    residuals = design @ initial - coordinates
    if not np.max(np.abs(residuals)) <= loss_scale:
        return None
    slope_gradient, intercept_gradient = design.T @ residuals
    if not (math.isfinite(slope_gradient) and math.isfinite(intercept_gradient)):
        return None
    # The Huber derivatives are exactly 1 and 0 inside this interval. With
    # unit x_scale, only the bounded slope gets Coleman--Li gradient scaling.
    scale = lower_distance if slope_gradient > 0 else upper_distance if slope_gradient < 0 else 1.0
    optimality = float(max(abs(slope_gradient * scale), abs(intercept_gradient)))
    if not optimality < tolerance:
        return None
    squared = (residuals / loss_scale) ** 2
    squared *= loss_scale ** 2
    return RobustLineFitReceipt("scipy_least_squares_huber", True, 1, 1, float(0.5 * np.sum(squared)), optimality)


@lru_cache(maxsize=1024)
def fit_transition_line(
    points: tuple[TransitionPoint, ...],
    boundary_scale_px_per_mm: float,
    spec: PhotoBoundaryMeasurementSpec,
) -> TransitionLineFit:
    """Fit one exact family with source-span-scaled Huber parameters.

    Both parameters use centered pixel displacement units. A raw source slope can be
    orders of magnitude smaller than the intercept, making the unchanged xtol
    stop early despite a large residual gradient. The equivalent slope bound
    and native coefficients retain the original physical model and loss.
    """

    traces = np.asarray([point.trace for point in points], dtype=np.float64)
    coordinates = np.asarray(
        [point.coordinate for point in points], dtype=np.float64
    )
    coordinate_reference = measurement_median(coordinates)
    coordinates -= coordinate_reference
    trace_reference = measurement_median(traces)
    centered_traces = traces - trace_reference
    trace_scale = max(1.0, float(np.ptp(traces)))
    centered_traces /= trace_scale
    design = np.column_stack((centered_traces, np.ones_like(traces)))
    initial, *_unused = np.linalg.lstsq(design, coordinates, rcond=None)
    maximum_slope = math.tan(
        math.radians(spec.maximum_measurable_line_angle_degrees)
    )
    scaled_slope_bound = maximum_slope * trace_scale
    initial[0] = min(scaled_slope_bound, max(-scaled_slope_bound, initial[0]))
    loss_scale = spec.robust_loss_minimum_scale_mm * boundary_scale_px_per_mm
    tolerance = spec.robust_fit_tolerance
    receipt = _stationary_huber_receipt(design, coordinates, initial, scaled_slope_bound, loss_scale, tolerance)
    coefficients = initial
    if receipt is None:
        result = least_squares(
            lambda candidate: design @ candidate - coordinates,
            initial,
            jac=lambda _candidate: design,
            bounds=(
                np.asarray((-scaled_slope_bound, -np.inf), dtype=np.float64),
                np.asarray((scaled_slope_bound, np.inf), dtype=np.float64),
            ),
            method="trf", ftol=tolerance, xtol=tolerance, gtol=tolerance, loss="huber", f_scale=loss_scale,
            max_nfev=spec.robust_fit_maximum_evaluations,
        )
        if not result.success or not np.all(np.isfinite(result.x)):
            raise ValueError("robust line fit did not converge")
        coefficients = result.x
        receipt = RobustLineFitReceipt("scipy_least_squares_huber", True, int(result.status),
                                       int(result.nfev), float(result.cost), float(result.optimality))
    slope = float(coefficients[0] / trace_scale)
    intercept = float(coordinate_reference + coefficients[1] - slope * trace_reference)
    # Restore exact raw coordinates rather than reconstructing them by adding
    # the reference: the final residual must use the original measured values.
    coordinates[:] = tuple(point.coordinate for point in points)
    residuals = coordinates - (slope * traces + intercept)
    residuals.flags.writeable = False

    def point_rank(index):
        transition = points[index].transition
        return (abs(float(residuals[index])),
                -(transition.gradient_z + max(transition.tone_z, transition.texture_z)),
                str(transition.transition_id))

    # Group once by original trace. Single-point groups need no ranking;
    # ties in a shared trace still retain the earliest original point.
    best_at_trace: dict[float, int] = {}
    for index, point in enumerate(points):
        previous = best_at_trace.get(point.trace)
        if previous is None or point_rank(index) < point_rank(previous):
            best_at_trace[point.trace] = index
    selected_indices = [best_at_trace[trace] for trace in sorted(best_at_trace)]
    selected = tuple(points[index] for index in selected_indices)
    if len(selected) != len(points):
        return fit_transition_line(
            selected, boundary_scale_px_per_mm, spec
        )
    # Point selection orders the family by trace. Keep every residual paired
    # with that same point's localization width in downstream protection.
    residuals = residuals[selected_indices]
    residuals.flags.writeable = False
    return TransitionLineFit(
        slope=slope,
        intercept=intercept,
        residuals=residuals,
        selected_points=selected,
        receipt=receipt,
    )
