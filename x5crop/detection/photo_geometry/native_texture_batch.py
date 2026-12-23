"""Reuse exact native texture profiles inside the complete frozen query set.

Only overlapping original RGB rectangles share work.  Tiles stay inside their
union and retain the original tangent width.  The overlap covers each complete
valid mean kernel while preserving the raw adjacent differences.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import cached_property

import numpy as np

from ...domain import EvidenceState
from .measurement_model import (
    NATIVE_COHERENT_TEXTURE_REVISION, NativeBackgroundTexture,
    NativeBackgroundTextureQuery, PhotoBoundaryMeasurementField,
)
from .model import BoundaryAxis
from .native_texture_profile import (
    native_texture_profile, profile_peak_bytes, profile_value_visits,
)
from .native_coherent_texture import (
    CoherentTextureDomainExceeded, coherent_profile_domain_supported,
    coherent_profile_max_tile_height,
    paired_native_texture_profiles, paired_profile_peak_bytes, paired_profile_value_visits,
)


@dataclass(frozen=True)
class _ProfileRun:
    query_indices: tuple[int, ...]
    axis_start: int
    axis_stop: int
    maximum_height: int
    trace_width: int
    gap_px: int
    coherent_enabled: bool
    maximum_query_height: int

    @property
    def kernel_px(self) -> int:
        return 2 * self.gap_px + 1 if self.coherent_enabled else 1

    @property
    def tile_values(self) -> int:
        return self.maximum_height - self.kernel_px

    @property
    def numeric_domain_supported(self) -> bool:
        if not self.coherent_enabled:
            return True
        if self.tile_values < self.maximum_query_height-1:
            return False
        try:
            return coherent_profile_domain_supported(
                min(self.maximum_height, self.axis_stop-self.axis_start), self.trace_width, self.gap_px)
        except CoherentTextureDomainExceeded:
            return False

    def _profile_visits(self, height: int) -> int:
        if self.coherent_enabled:
            return paired_profile_value_visits(height, self.trace_width, self.gap_px)
        return profile_value_visits(height, self.trace_width)

    @property
    def value_visits(self) -> int:
        length = self.axis_stop-self.axis_start
        count = (length-2)//self.tile_values+1
        complete = max(0, (length-self.maximum_height)//self.tile_values+1)
        visits = complete*self._profile_visits(self.maximum_height) if complete else 0
        if complete == count:
            return visits
        # K is smaller than the original query stride, so at most two tail
        # tiles are clipped by the registered union's far edge.
        return visits + sum(self._profile_visits(min(self.maximum_height, length-index*self.tile_values))
                            for index in range(complete, count))

    @property
    def peak_bytes(self) -> int:
        # The numerical helper already includes its returned profile. At most
        # one earlier tile and one stitched query profile coexist with it.
        height = min(self.maximum_height, self.axis_stop-self.axis_start)
        if self.coherent_enabled:
            return paired_profile_peak_bytes(height, self.trace_width, self.gap_px) + 32*self.tile_values
        return profile_peak_bytes(height, self.trace_width) + 16*self.tile_values


@dataclass(frozen=True)
class NativeTextureBatchPlan:
    queries: tuple[NativeBackgroundTextureQuery, ...]
    runs: tuple[_ProfileRun, ...]

    @cached_property
    def _run_bounds(self) -> tuple[bool, int, int]:
        # Only geometry determines the scalar domain, profile work and
        # workspace. Reuse the released sort slots, never a pixel result.
        costs = {}
        capacity = len(self.runs)//2
        total = peak = 0
        for run in self.runs:
            key = (run.axis_stop-run.axis_start, run.maximum_height, run.maximum_query_height,
                   run.trace_width, run.gap_px, run.coherent_enabled)
            bounds = costs.get(key)
            if bounds is None:
                if not run.numeric_domain_supported:
                    return False, 0, 0
                bounds = run.value_visits, run.peak_bytes
                if len(costs) < capacity:
                    costs[key] = bounds
            total += bounds[0]
            peak = max(peak, bounds[1])
        return True, total, peak

    @property
    def numeric_domain_supported(self) -> bool:
        return self._run_bounds[0]

    @cached_property
    def pixel_query_count(self) -> int:
        if not self.numeric_domain_supported:
            return 0
        return (self._run_bounds[1]
                + sum(4 * query.window_px for query in self.queries if query.observable)
                + sum(4*(query.window_px-2*query.gap_px) for query in self.queries
                      if query.coherent_observable)
                + sum(_splice_value_visits(run, self.queries[index])
                      for run in self.runs for index in run.query_indices))

    @property
    def peak_temporary_bytes(self) -> int:
        return self._run_bounds[2]


def _source_key(query: NativeBackgroundTextureQuery) -> tuple[object, ...]:
    return (query.source_extent.width, query.source_extent.height,
            query.boundary_axis.value, query.trace_coordinate_px, query.trace_radius_px, query.gap_px)


def _splice_value_visits(run: _ProfileRun, query: NativeBackgroundTextureQuery) -> int:
    start, stop = query.axis_bounds
    kernel = run.kernel_px
    stride = run.maximum_height - kernel
    first = (start - run.axis_start) // stride
    last = (stop - 2 - run.axis_start) // stride
    if first == last:
        # A valid coherent response is a subset of the raw differences.
        return 0
    # Concatenation reads and writes each copied float64 value. It is charged
    # per original query, even for repeated identical windows in one tile pair.
    visits = 2*(stop-start-1)
    if query.coherent_observable:
        last_coherent = (stop-kernel-1-run.axis_start)//stride
        if first != last_coherent:
            visits += 2*(stop-start-kernel)
    return visits


def plan_native_texture_batch(
    queries: tuple[NativeBackgroundTextureQuery, ...],
) -> NativeTextureBatchPlan:
    """Plan all original kernels before reading any pixel; omit no query."""
    # The final ordinal preserves the old stable order for equal windows.
    ordered = sorted((_source_key(q), q.axis_bounds, index)
                     for index, q in enumerate(queries) if q.observable)
    runs = []
    indices: list[int] = []
    source_key = None
    lower = upper = height = width = 0
    previous_shape = limit = None
    def finish_run():
        nonlocal previous_shape, limit
        coherent = any(queries[index].coherent_observable for index in indices)
        gap = queries[indices[0]].gap_px
        # Whole overlapping unions avoid repeating luma and mean fields for
        # each nearby peak. Exact integer prefix limits bound the tile height;
        # the full source memory preflight still occurs before any pixel read.
        halo = 2*gap if coherent else 0
        tile_height = height
        if coherent:
            tile_height = max(height+halo, upper-lower)
            if previous_shape != (width, gap):
                previous_shape = width, gap
                try:
                    limit = coherent_profile_max_tile_height(width, gap)
                except CoherentTextureDomainExceeded:
                    # Domain admission still checks every run before pixel access.
                    limit = None
            if limit is not None:
                tile_height = min(tile_height, limit)
        return _ProfileRun(tuple(indices), lower, upper, tile_height, width, gap, coherent, height)

    for key, (start, stop), index in ordered:
        query = queries[index]
        if indices and (key != source_key or start >= upper):
            runs.append(finish_run())
            indices = []
        if not indices:
            source_key, lower, upper = key, start, stop
            height, width = stop - start, 2 * query.trace_radius_px + 1
        else:
            upper = max(upper, stop)
            height = max(height, stop - start)
        indices.append(index)
    if indices:
        runs.append(finish_run())
    return NativeTextureBatchPlan(queries, tuple(runs))


def _query_profile(tiles, run, start, stop, *, coherent=False):
    kernel = run.kernel_px if coherent else 1
    first = (start-run.axis_start)//run.tile_values
    last = (stop-kernel-1-run.axis_start)//run.tile_values
    pieces = []
    for index in range(first, last+1):
        tile_start = run.axis_start+index*run.tile_values
        values = tiles[index][int(coherent)]
        if values is None:
            raise ValueError("native texture lost a required complete coherent tile")
        # Coherent tiles overlap by K source rows. Their raw profiles also
        # overlap by K-1 values, which belong to the next canonical stride.
        # Copy each original response once in both numerical views.
        pieces.append(values[max(start-tile_start, 0):min(
            stop-kernel-tile_start, values.size, run.tile_values)])
    result = pieces[0] if len(pieces) == 1 else np.concatenate(pieces)
    if result.size != stop-start-kernel:
        raise ValueError("native texture omitted part of an original profile")
    return result


def _measure_tile(field, run, exemplar, start, stop):
    trace_start = exemplar.trace_coordinate_px - exemplar.trace_radius_px
    trace_stop = exemplar.trace_coordinate_px + exemplar.trace_radius_px + 1
    rgb = (field.source_rgb[trace_start:trace_stop, start:stop].transpose(1, 0, 2)
           if exemplar.boundary_axis == BoundaryAxis.X else
           field.source_rgb[start:stop, trace_start:trace_stop])
    if run.coherent_enabled:
        return paired_native_texture_profiles(rgb, run.gap_px)
    return native_texture_profile(rgb), None


def measure_native_texture_batch(
    field: PhotoBoundaryMeasurementField, plan: NativeTextureBatchPlan,
) -> tuple[NativeBackgroundTexture, ...]:
    """Consume an admitted plan without changing per-query result order."""
    if any(query.source_extent != field.source_extent for query in plan.queries):
        raise ValueError("native texture batch left its original source")
    if not plan.numeric_domain_supported:
        raise CoherentTextureDomainExceeded("native texture batch exceeds its complete exact numeric domain")
    results: list[NativeBackgroundTexture | None] = [None] * len(plan.queries)
    for index, query in enumerate(plan.queries):
        if not query.observable:
            results[index] = NativeBackgroundTexture(query, EvidenceState.UNAVAILABLE, None, None,
                EvidenceState.UNAVAILABLE, None, None, NATIVE_COHERENT_TEXTURE_REVISION)
    for run in plan.runs:
        tiles: dict[int, tuple[np.ndarray, np.ndarray | None]] = {}
        exemplar = plan.queries[run.query_indices[0]]
        height = run.axis_stop - run.axis_start
        whole = run.maximum_height >= height
        raw_union = coherent_union = None
        if whole:
            raw_union, coherent_union = _measure_tile(field, run, exemplar, run.axis_start, run.axis_stop)
            if raw_union.shape != (height - 1,) or (run.coherent_enabled and (
                    coherent_union is None or coherent_union.shape != (height - run.kernel_px,))):
                raise ValueError("native texture omitted part of the original union profile")
        for index in run.query_indices:
            query = plan.queries[index]
            start, stop = query.axis_bounds
            coherent_profile = None
            if whole:
                # The first tile owns the entire measured union, including
                # raw differences in the overlapping kernel tail.
                lower, upper = start - run.axis_start, stop - run.axis_start
                profile = raw_union[lower:upper - 1]
                if query.coherent_observable:
                    coherent_profile = coherent_union[lower:upper - run.kernel_px]
            else:
                first = (start - run.axis_start) // run.tile_values
                last = (stop - 2 - run.axis_start) // run.tile_values
                for expired in tuple(tiles):
                    if expired < first:
                        del tiles[expired]
                for tile_index in range(first, last + 1):
                    if tile_index not in tiles:
                        tile_start = run.axis_start + tile_index * run.tile_values
                        tile_stop = min(tile_start + run.maximum_height, run.axis_stop)
                        tiles[tile_index] = _measure_tile(field, run, exemplar, tile_start, tile_stop)
                profile = _query_profile(tiles, run, start, stop)
                if query.coherent_observable:
                    coherent_profile = _query_profile(tiles, run, start, stop, coherent=True)
            center = query.window_px + query.gap_px + 1
            left_start, right_start = center - query.gap_px - query.window_px, center + query.gap_px
            left = profile[left_start:left_start + query.window_px]
            right = profile[right_start:right_start + query.window_px]
            coherent_left = coherent_right = None
            # NumPy mean uses the same add reduction and division for these
            # complete, one-dimensional float64 windows.
            if coherent_profile is not None:
                side_values = query.window_px - 2 * query.gap_px
                coherent_left = float(np.add.reduce(coherent_profile[left_start:left_start + side_values])) / side_values
                coherent_right = float(np.add.reduce(coherent_profile[right_start:right_start + side_values])) / side_values
            results[index] = NativeBackgroundTexture(
                query, EvidenceState.SUPPORTED, float(np.add.reduce(left)) / query.window_px,
                float(np.add.reduce(right)) / query.window_px,
                EvidenceState.SUPPORTED if query.coherent_observable else EvidenceState.UNAVAILABLE,
                coherent_left, coherent_right, NATIVE_COHERENT_TEXTURE_REVISION)
            # Query views must not keep expired tiles alive during the next
            # numerical kernel. Only the two explicit cache slots survive.
            del profile, left, right, coherent_profile
        tiles.clear()
        del raw_union, coherent_union
    if any(result is None for result in results):
        raise ValueError("native texture batch omitted an original kernel")
    return tuple(results)
