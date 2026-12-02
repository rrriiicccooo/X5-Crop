"""Reuse exact native texture profiles inside the complete frozen query set.

Only overlapping original RGB rectangles share work.  Tiles stay inside their
union, retain the original tangent width, and overlap by one source pixel so
that every adjacent difference remains identical to the individual kernel.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from ...domain import EvidenceState
from .measurement_model import (
    NativeBackgroundTexture, NativeBackgroundTextureQuery, PhotoBoundaryMeasurementField,
)
from .model import BoundaryAxis
from .native_texture_profile import (
    native_texture_profile, profile_peak_bytes, profile_value_visits,
)


@dataclass(frozen=True)
class _ProfileRun:
    query_indices: tuple[int, ...]
    axis_start: int
    axis_stop: int
    maximum_height: int
    trace_width: int

    @property
    def tile_values(self) -> int:
        return self.maximum_height - 1

    @property
    def value_visits(self) -> int:
        complete, tail = divmod(self.axis_stop - self.axis_start - 1, self.tile_values)
        return (complete * profile_value_visits(self.maximum_height, self.trace_width)
                + (profile_value_visits(tail + 1, self.trace_width) if tail else 0))

    @property
    def peak_bytes(self) -> int:
        # The numerical helper already includes its returned profile. At most
        # one earlier tile and one stitched query profile coexist with it.
        return (profile_peak_bytes(self.maximum_height, self.trace_width)
                + 16 * self.tile_values)


@dataclass(frozen=True)
class NativeTextureBatchPlan:
    queries: tuple[NativeBackgroundTextureQuery, ...]
    runs: tuple[_ProfileRun, ...]

    @property
    def pixel_query_count(self) -> int:
        return (sum(run.value_visits for run in self.runs)
                + sum(4 * query.window_px for query in self.queries if query.observable)
                + sum(_splice_value_visits(run, self.queries[index])
                      for run in self.runs for index in run.query_indices))

    @property
    def peak_temporary_bytes(self) -> int:
        return max((run.peak_bytes for run in self.runs), default=0)


def _axis_bounds(query: NativeBackgroundTextureQuery) -> tuple[int, int]:
    box = query.requested_box
    return ((box.left, box.right) if query.boundary_axis == BoundaryAxis.X
            else (box.top, box.bottom))


def _source_key(query: NativeBackgroundTextureQuery) -> tuple[object, ...]:
    return (query.source_extent.width, query.source_extent.height,
            query.boundary_axis.value, query.trace_coordinate_px, query.trace_radius_px)


def _splice_value_visits(run: _ProfileRun, query: NativeBackgroundTextureQuery) -> int:
    start, stop = _axis_bounds(query)
    first = (start - run.axis_start) // run.tile_values
    last = (stop - 2 - run.axis_start) // run.tile_values
    # Concatenation reads and writes each copied float64 value. It is charged
    # per original query, even for repeated identical windows in one tile pair.
    return 0 if first == last else 2 * (stop - start - 1)


def plan_native_texture_batch(
    queries: tuple[NativeBackgroundTextureQuery, ...],
) -> NativeTextureBatchPlan:
    """Plan all original kernels before reading any pixel; omit no query."""
    ordered = sorted((index for index, query in enumerate(queries) if query.observable),
                     key=lambda index: (*_source_key(queries[index]), *_axis_bounds(queries[index])))
    runs = []
    indices: list[int] = []
    source_key = None
    lower = upper = height = width = 0
    for index in ordered:
        query = queries[index]
        key = _source_key(query)
        start, stop = _axis_bounds(query)
        if indices and (key != source_key or start >= upper):
            runs.append(_ProfileRun(tuple(indices), lower, upper, height, width))
            indices = []
        if not indices:
            source_key, lower, upper = key, start, stop
            height, width = stop - start, 2 * query.trace_radius_px + 1
        else:
            upper = max(upper, stop)
            height = max(height, stop - start)
        indices.append(index)
    if indices:
        runs.append(_ProfileRun(tuple(indices), lower, upper, height, width))
    return NativeTextureBatchPlan(queries, tuple(runs))


def measure_native_texture_batch(
    field: PhotoBoundaryMeasurementField, plan: NativeTextureBatchPlan,
) -> tuple[NativeBackgroundTexture, ...]:
    """Consume an admitted plan without changing per-query result order."""
    if any(query.source_extent != field.source_extent for query in plan.queries):
        raise ValueError("native texture batch left its original source")
    results: list[NativeBackgroundTexture | None] = [None] * len(plan.queries)
    for index, query in enumerate(plan.queries):
        if not query.observable:
            results[index] = NativeBackgroundTexture(query, EvidenceState.UNAVAILABLE, None, None)
    for run in plan.runs:
        tiles: dict[int, np.ndarray] = {}
        exemplar = plan.queries[run.query_indices[0]]
        trace_start = exemplar.trace_coordinate_px - exemplar.trace_radius_px
        trace_stop = exemplar.trace_coordinate_px + exemplar.trace_radius_px + 1
        for index in run.query_indices:
            query = plan.queries[index]
            start, stop = _axis_bounds(query)
            first = (start - run.axis_start) // run.tile_values
            last = (stop - 2 - run.axis_start) // run.tile_values
            for expired in tuple(tiles):
                if expired < first:
                    del tiles[expired]
            pieces = []
            for tile_index in range(first, last + 1):
                tile_start = run.axis_start + tile_index * run.tile_values
                tile_stop = min(tile_start + run.maximum_height, run.axis_stop)
                if tile_index not in tiles:
                    rgb = (field.source_rgb[trace_start:trace_stop, tile_start:tile_stop].transpose(1, 0, 2)
                           if exemplar.boundary_axis == BoundaryAxis.X else
                           field.source_rgb[tile_start:tile_stop, trace_start:trace_stop])
                    tiles[tile_index] = native_texture_profile(rgb)
                pieces.append(tiles[tile_index][max(start - tile_start, 0):min(stop - 1, tile_stop - 1) - tile_start])
            profile = pieces[0] if len(pieces) == 1 else np.concatenate(pieces)
            center = query.window_px + query.gap_px + 1
            left = profile[center - query.gap_px - query.window_px:center - query.gap_px]
            right = profile[center + query.gap_px:center + query.gap_px + query.window_px]
            results[index] = NativeBackgroundTexture(
                query, EvidenceState.SUPPORTED, float(left.mean()), float(right.mean()))
            # Query views must not keep expired tiles alive during the next
            # numerical kernel. Only the two explicit cache slots survive.
            del profile, left, right, pieces
        tiles.clear()
    if any(result is None for result in results):
        raise ValueError("native texture batch omitted an original kernel")
    return tuple(results)
