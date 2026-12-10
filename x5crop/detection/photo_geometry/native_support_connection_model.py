"""Measured local coordinates for an unchanged enclosing-support parent.

These records do not change aperture roles, spatial rank, the original scope
lattice or source dimensions. Only an enclosing output may consume them.
"""
from __future__ import annotations

from dataclasses import dataclass
from functools import cached_property
import math

from ...domain import FiniteInterval, WorkspaceExtent
from .line_observations import PhotoBoundaryObservation
from .model import (BoundaryAxis, BoundaryRole, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC,
                    independent_spatial_support_count)
from .native_trace_continuity import _merge, _region
from .trace_support import source_spanning_continuous_trace_support


def registered_neighbour_intervals(query_traces, parent_traces, scope_interior_px=None):
    """One existing neighbour per endpoint, inside the independent Frame domain."""
    if (type(query_traces) is not tuple or type(parent_traces) is not tuple
            or not parent_traces
            or any(type(t) is not int or t < 0 for t in (*query_traces, *parent_traces))
            or tuple(sorted(set(query_traces))) != query_traces
            or tuple(sorted(set(parent_traces))) != parent_traces
            or not set(parent_traces).issubset(query_traces)):
        raise ValueError('support neighbours require the complete original query lattice')
    first, last = parent_traces[0], parent_traces[-1]
    low, high = query_traces.index(first), query_traces.index(last)
    intervals = []
    if low:
        intervals.append((query_traces[low - 1], first + 1))
    if high + 1 < len(query_traces):
        intervals.append((last, query_traces[high + 1] + 1))
    if scope_interior_px is not None:
        if (not isinstance(scope_interior_px, FiniteInterval)
                or not scope_interior_px.contains(first)
                or not scope_interior_px.contains(last)):
            raise ValueError('support neighbours leave the original Frame interior')
        start = math.ceil(scope_interior_px.minimum)
        stop = math.floor(scope_interior_px.maximum) + 1
        clipped = ((max(a, start), min(b, stop)) for a, b in intervals)
        return tuple((a, b) for a, b in clipped if b - a >= 2)
    return tuple(intervals)


def registered_interior_intervals(parent_traces, scope_interior_px):
    """The inward neighbour of each original terminal, with both ends observed."""
    if scope_interior_px is None or len(parent_traces) < 3:
        return ()
    edges = ((parent_traces[0], parent_traces[1]), (parent_traces[-2], parent_traces[-1]))
    return tuple((start, stop+1) for start, stop in edges if stop > start+1
                 and scope_interior_px.contains(start) and scope_interior_px.contains(stop))


def physical_trace_interval_envelope(traces, intervals):
    """Keep every extremum of the full raw ledger for any line direction.

    Finite binary endpoints share a power-of-two denominator. An integer
    monotone hull therefore makes exact orientation decisions, including
    collinear, point and segment cases. Retained traces keep their complete
    original interval. This representation is only for whole-span queries.
    """
    if (type(traces) is not tuple or type(intervals) is not tuple or not traces
            or tuple(sorted(set(traces))) != traces or len(traces) != len(intervals)
            or any(type(t) is not int for t in traces)
            or any(not isinstance(value, FiniteInterval) for value in intervals)
            or any(float(v) != v for value in intervals
                   for v in (value.minimum, value.maximum))):
        raise ValueError('physical envelope requires a complete finite native trace ledger')
    ratios = tuple((trace, float(endpoint).as_integer_ratio())
        for trace, value in zip(traces, intervals, strict=True)
        for endpoint in (value.minimum, value.maximum))
    exponent = max(denominator.bit_length() - 1 for _, (_, denominator) in ratios)
    points = sorted(set((trace, numerator << (exponent - (denominator.bit_length() - 1)))
                        for trace, (numerator, denominator) in ratios))
    def cross(a, b, c):
        return (b[0]-a[0])*(c[1]-a[1]) - (b[1]-a[1])*(c[0]-a[0])
    lower, upper = [], []
    for point in points:
        while len(lower) >= 2 and cross(lower[-2], lower[-1], point) <= 0:
            lower.pop()
        lower.append(point)
    for point in reversed(points):
        while len(upper) >= 2 and cross(upper[-2], upper[-1], point) <= 0:
            upper.pop()
        upper.append(point)
    critical = {trace for trace, _ in (*lower, *upper)}
    return tuple((trace, value) for trace, value in zip(traces, intervals, strict=True)
                 if trace in critical)


@dataclass(frozen=True)
class NativeSupportConnectionConstraint:
    connection_id: str
    original_observation: PhotoBoundaryObservation
    measurement_scope_id: str
    source_id: str
    source_extent: WorkspaceExtent
    boundary_axis: BoundaryAxis
    query_id: str
    query_trace_coordinates_px: tuple[int, ...]
    parent_registered_trace_coordinates_px: tuple[int, ...]
    trace_intervals_px: tuple[tuple[int, int], ...]
    trace_coordinates_px: tuple[int, ...]
    trace_position_intervals_px: tuple[FiniteInterval, ...]
    dense_peak_source_coordinates_px: tuple[int, ...]
    scope_interior_px: FiniteInterval | None = None
    interior_intervals_px: tuple[tuple[int, int], ...] = ()
    exterior_included: bool = True

    def __post_init__(self):
        parent = self.original_observation
        if (not isinstance(parent, PhotoBoundaryObservation)
                or parent.role not in (BoundaryRole.TOP, BoundaryRole.BOTTOM)
                or parent.physical_line_region is None
                or parent.independent_support_region_count < 3
                or not parent.source_spanning_continuous
                or any(type(value) is not str or not value for value in (
                    self.connection_id, self.measurement_scope_id, self.source_id, self.query_id))
                or not isinstance(self.source_extent, WorkspaceExtent)
                or not isinstance(self.boundary_axis, BoundaryAxis)
                or any(type(v) is not int for v in (self.source_extent.width, self.source_extent.height))):
            raise ValueError('support connection lost its original physical parent or source')
        exterior = registered_neighbour_intervals(self.query_trace_coordinates_px,
                                                  parent.trace_coordinates_px, self.scope_interior_px)
        interior = registered_interior_intervals(parent.trace_coordinates_px, self.scope_interior_px)
        if (type(self.exterior_included) is not bool or type(self.interior_intervals_px) is not tuple
                or tuple((a, b) for a, b in interior if (a, b) in self.interior_intervals_px)
                    != self.interior_intervals_px
                or not self.exterior_included and not self.interior_intervals_px):
            raise ValueError('support connection lost its independently measured interior legs')
        expected = _merge((*(exterior if self.exterior_included else ()), *self.interior_intervals_px))
        registered = self.parent_registered_trace_coordinates_px
        if (type(registered) is not tuple or not registered
                or any(type(t) is not int or t < 0 for t in registered)
                or tuple(sorted(set(registered))) != registered
                or not set(registered).issubset(self.query_trace_coordinates_px)
                or not set(parent.trace_coordinates_px).issubset(registered)
                or parent.queried_trace_count != len(registered)
                or independent_spatial_support_count(registered, parent.trace_coordinates_px)
                    != parent.independent_support_region_count
                or not source_spanning_continuous_trace_support(registered, parent.trace_coordinates_px, spec=SPEC)):
            raise ValueError('support connection changed its original registered parent lattice')
        if not expected or self.trace_intervals_px != expected:
            raise ValueError('support connection changed its complete registered neighbour obligation')
        dense = tuple(t for low, high in expected for t in range(low, high))
        merged = tuple(sorted(set((*parent.trace_coordinates_px, *dense))))
        if (type(self.trace_coordinates_px) is not tuple
                or any(type(t) is not int for t in self.trace_coordinates_px)
                or type(self.trace_position_intervals_px) is not tuple
                or type(self.dense_peak_source_coordinates_px) is not tuple
                or self.trace_coordinates_px != merged
                or len(self.trace_position_intervals_px) != len(merged)
                or any(not isinstance(value, FiniteInterval) for value in self.trace_position_intervals_px)
                or len(self.dense_peak_source_coordinates_px) != len(dense)):
            raise ValueError('support connection omitted an original or measured trace')
        coordinate_length, trace_length = ((self.source_extent.width, self.source_extent.height)
            if self.boundary_axis == BoundaryAxis.X else (self.source_extent.height, self.source_extent.width))
        if (merged[-1] >= trace_length
                or any(type(c) is not int or not 0 <= c < coordinate_length
                       for c in self.dense_peak_source_coordinates_px)
                or any(value.minimum < -.5 or value.maximum > coordinate_length - .5
                       or not float(2 * value.minimum).is_integer()
                       or not float(2 * value.maximum).is_integer()
                       for value in self.trace_position_intervals_px)):
            raise ValueError('support connection leaves its original source raster')
        positions = dict(zip(merged, self.trace_position_intervals_px, strict=True))
        if any(not positions[trace].contains(float(coordinate)) for trace, coordinate in zip(
                dense, self.dense_peak_source_coordinates_px, strict=True)):
            raise ValueError('support connection peak origin leaves its complete physical interval')
        if any(positions[trace] != interval for trace, interval in zip(
                parent.trace_coordinates_px, parent.trace_position_intervals_px, strict=True)):
            raise ValueError('support connection replaced an original physical interval')

    @property
    def observation_id(self):
        return self.original_observation.observation_id

    @property
    def role(self):
        return self.original_observation.role

    @cached_property
    def physical_line_region(self):
        region = _region(self.original_observation.physical_line_region,
            zip(self.trace_coordinates_px, self.trace_position_intervals_px, strict=True))
        if region is None:
            raise ValueError('support connection has no complete common physical line domain')
        return region

    @cached_property
    def protection_trace_intervals_px(self):
        return physical_trace_interval_envelope(self.trace_coordinates_px, self.trace_position_intervals_px)

    def whole_span_is_covered(self, support):
        return (support is not None and support.contains(float(self.trace_coordinates_px[0]))
                and support.contains(float(self.trace_coordinates_px[-1])))

    @property
    def retained_byte_bound(self):
        # The original observation and queries remain borrowed from their
        # existing owners. New row tuples, intervals, selected source indices,
        # cached polygon vertices and reference metadata are retained here.
        return (8192 + 1024 * len(self.trace_coordinates_px)
                + 128 * len(self.query_trace_coordinates_px)
                + 128 * len(self.parent_registered_trace_coordinates_px)
                + 4 * sum(len(value) for value in (self.connection_id, self.measurement_scope_id,
                    self.source_id, self.query_id)))

    def matches_binding(self, binding):
        parent = self.original_observation
        return (binding.observation_id == parent.observation_id and binding.role == parent.role
            and binding.evidence == 'direct' and not binding.conditional_family_ids
            and binding.native_continuity_constraint is None and binding.coarse_native_constraint is None
            and binding.measurement_scope_id == self.measurement_scope_id
            and binding.physical_line_region == parent.physical_line_region
            and binding.trace_coordinates_px == parent.trace_coordinates_px
            and binding.trace_position_intervals_px == parent.trace_position_intervals_px
            and binding.independent_support_region_count == parent.independent_support_region_count
            and binding.source_spanning_continuous == parent.source_spanning_continuous)

    def matches_scope(self, scope):
        query = (scope.original_top_query if self.role == BoundaryRole.TOP else scope.original_bottom_query)
        return (scope.scope_id == self.measurement_scope_id
            and scope.domain.source_extent == self.source_extent
            and (self.scope_interior_px is None or self.scope_interior_px == scope.domain.common_interior_px)
            and query.query_id == self.query_id and query.boundary_axis == self.boundary_axis
            and query.trace_positions_px == self.query_trace_coordinates_px
            and scope.registered_trace_coordinates_px == self.parent_registered_trace_coordinates_px
            and self.original_observation.queried_trace_count == len(scope.registered_trace_coordinates_px)
            and source_spanning_continuous_trace_support(scope.registered_trace_coordinates_px,
                self.original_observation.trace_coordinates_px, spec=SPEC))
