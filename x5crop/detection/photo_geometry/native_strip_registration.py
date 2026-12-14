"""Plan missing stock reads using the whole original strip, before assigning ordinals."""

import math
from bisect import bisect_left

import numpy as np

from .model import (
    NATIVE_CODE, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC, SPATIAL_SUPPORT_REGION_COUNT,
    independent_spatial_support_count, spatial_support_region_index,
)
from .native_aperture_raster import _material_bands, stock_reference_sampling
from .native_compartment_work import NativeCompartmentStage
from .native_divider_leader import _aliases
from .native_optical_compartments import OpticalStockCorePlan, optical_compartment_kernels
from .observation_types import BoundaryEdgeMeasurementBasis as Edge, SeparatorBandMeasurementBasis as Band


def paired_stock_origins(shape, query, template, bands, edges, raw, maximum_gap, work):
    """Schedule one original color read from the interior of a single paired dark band."""
    traces = query.trace_positions_px
    scale = query.boundary_axis_scale_px_per_mm.maximum
    local = SPEC.local_window_px(scale)
    width = template.frame_width_px.minimum
    n = len(bands)
    size = (1 + len(traces)) * n + len(raw)
    if (not n or not work.reserve(NativeCompartmentStage.STOCK_STRIP_PROFILE,
            8192 + 256 * size + 32 * n * n.bit_length(), 16384 + 512 * size)):
        return ()
    registered = frozenset(traces)
    candidates = []
    for band in _material_bands(bands):
        if (band.measurement_basis != Band.DIRECT_TRACE
                or band.material_support_region_count != SPATIAL_SUPPORT_REGION_COUNT
                or not 0 < band.gap_interval_px.minimum <= band.gap_interval_px.maximum <= maximum_gap):
            continue
        left, right = (edges.get(key) for key in (band.left_edge_observation_id, band.right_edge_observation_id))
        if (left is None or right is None or (left.polarity, right.polarity) != (-1, 1)
                or any(edge.measurement_basis not in (Edge.DIRECT_TRACE, Edge.DIRECT_WITH_AGGREGATE)
                       or edge.physical_line_region is None for edge in (left, right))):
            continue
        planned = stock_reference_sampling(shape, band, edges, raw, traces, 0)
        if planned is None:
            continue
        slots = planned[0]
        if (any(not width <= first < past <= shape[0] - width or past - first < local
                or trace not in registered for _, _, trace, first, past in slots)
                or len({raw[str(key)].query_id for a, b, *_ in slots for key in (a, b)}) != 1
                or any((raw[str(a)].polarity, raw[str(b)].polarity) != (-1, 1) for a, b, *_ in slots)):
            continue
        windows = []
        for _, _, trace, first, past in slots:
            start = (first + past - local) // 2
            windows.append((trace, start, start + local))
        candidates.append((band, tuple(windows)))
    # Rank before reading any colors. No alternate material fit is tried.
    return tuple(sorted(candidates, key=lambda pair: (-len(pair[1]), -pair[0].material_contrast_interval.minimum,
                                                       str(pair[0].observation_id))))


def paired_stock_cores(spans, windows, template, local, short, maximum_gap):
    """A nearby stripe can locate a sloping wall but cannot repair any of its pixels."""
    if len(spans) != template.count - 1:
        return ()
    first = min(start for _, start, _ in windows)
    past = max(end for _, _, end in windows)
    cores = []
    lower, upper = template.frame_width_px.minimum, template.frame_width_px.maximum
    donors = 0
    for a, b in spans:
        middle = (a + b) // 2
        left, right = middle - local, middle + local
        if a <= first < past <= b:
            left, right = min(left, first), max(right, past)
            donors += 1
        core = left - short, right + short
        if cores:
            start, end = cores[-1]
            if end >= core[0]:
                return ()
            lower = max(lower, core[0] - end - 2 * maximum_gap)
            upper = min(upper, core[1] - start)
        cores.append(core)
    return tuple(cores) if donors == 1 and lower <= upper else ()


def missing_stock_windows(query, shape, edges, raw, bands, resolutions, plans, maximum_gap):
    """A joint line domain can schedule a read. It cannot replace the original protection box."""
    aliases = _aliases(resolutions)
    pairs = {}
    for band in _material_bands(bands):
        if (band.measurement_basis != Band.CROSS_HEIGHT_AGGREGATE
                or band.material_support_region_count != SPATIAL_SUPPORT_REGION_COUNT):
            continue
        pair = aliases.get(band.left_edge_observation_id), aliases.get(band.right_edge_observation_id)
        if None not in pair:
            pairs[pair] = pair not in pairs
    if not pairs:
        return ()
    traces = query.trace_positions_px
    domain = traces[0] - .5, traces[-1] + .5
    short = SPEC.transition_gap_px(query.boundary_axis_scale_px_per_mm.maximum)
    wanted = {identity for pair in pairs for identity in pair}
    sources = {}
    for edge in edges:
        if (edge.observation_id not in wanted
                or edge.measurement_basis not in (Edge.DIRECT_TRACE, Edge.DIRECT_WITH_AGGREGATE)
                or edge.physical_line_region is None or edge.full_direction_interval_degrees is None
                or independent_spatial_support_count(traces, edge.trace_coordinates_px) != SPATIAL_SUPPORT_REGION_COUNT):
            continue
        rays = tuple(raw.get(key) for key in edge.transition_ids)
        if (not rays or any(ray is None or ray.polarity != edge.polarity for ray in rays)
                or len({ray.query_id for ray in rays}) != 1):
            continue
        sources[edge.observation_id] = edge, rays[0].query_id
    # Existing requests always keep their exact interval and competition.
    ends = []
    for _, plan in plans:
        ends.append(max(ends[-1] if ends else 0, plan.core_interval[1]))
    starts = tuple(plan.core_interval[0] for _, plan in plans)
    requests = []
    for pair, unique in pairs.items():
        if not unique or not all(key in sources for key in pair):
            continue
        (left, origin), (right, peer) = (sources[key] for key in pair)
        if origin != peer or (left.polarity, right.polarity) != (-1, 1):
            continue
        a = max(left.physical_line_region.project(t).maximum for t in domain)
        b = min(right.physical_line_region.project(t).minimum for t in domain)
        first, past = math.ceil(a) + short, math.floor(b) - short + 1
        index = bisect_left(starts, past)
        if (not 0 < b - a <= maximum_gap or not 0 <= first < past <= shape[0] or past - first < 2 * short
                or index and first < ends[index - 1]):
            continue
        requests.append((pair, OpticalStockCorePlan(shape, (first, past), traces, short,
                                                    optical_compartment_kernels(query))))
    return tuple(requests)


def closed_dark_bands(rgb, groups, step, half_width):
    """Locate nested RGB troughs at three contrasts. Endpoints must be observed, never extrapolated."""
    if not 0 < 2 * half_width < rgb.shape[1] or not all(groups):
        return ()
    curves = np.stack([np.median(rgb[list(group)], axis=0) for group in groups], axis=1)
    middle = curves[half_width:-half_width]
    flank = np.minimum(curves[:-2 * half_width], curves[2 * half_width:])
    # Input channels store twice the actual 16-bit median. All regions
    # and channels must darken. Compare mean RGB intensity without division.
    colored = np.all(middle + 2 * NATIVE_CODE < flank, axis=(1, 2))
    level = 4 * middle.sum(axis=2)
    shoulder = flank.sum(axis=2)
    nested = ()
    for fraction in (1, 2, 3):
        dark = colored & np.all(level < fraction * shoulder, axis=1)
        cuts = np.flatnonzero(np.diff(dark, prepend=False, append=False)).tolist()
        current = []
        index = 0
        for start, end in zip(cuts[::2], cuts[1::2], strict=True):
            if not start or end == len(dark) or end - start < 2:
                continue
            if fraction == 1:
                current.append((start, end, start, end))
                continue
            while index < len(nested) and nested[index][0] < start:
                index += 1
            # Keep every long-enough predecessor, even a failed one, so a
            # merge cannot look stable at the next threshold.
            if (index < len(nested) and nested[index][1] <= end
                    and (index + 1 == len(nested) or nested[index + 1][0] >= end)):
                current.append((start, end, *nested[index][2:]))
            else:
                current.append((start, end))
        nested = current
    return tuple(tuple((p + half_width) * step for p in run) for run in nested if len(run) == 4)


def shared_width_possible(matched, template):
    """A wall can lie anywhere inside a read, not necessarily at the centre.

    Across [a,b) and [c,d), allow both gaps their full extent G. Keep
    the outer enclosure [c-b-2G, d-a] only for scheduling, never as W.
    """
    lower = template.frame_width_px.minimum
    upper = template.frame_width_px.maximum
    for (_, left), (_, right) in zip(matched, matched[1:]):
        a, b = left.core_interval
        c, d = right.core_interval
        lower = max(lower, c - b - 2 * template.gap_prior_px.maximum)
        upper = min(upper, d - a)
    return lower <= upper


def register_strip_windows(query, shape, template, encoded, plans, requests, work):
    """Schedule only previously uncovered probes. The native wall checks still own the partition."""
    if not requests:
        return plans
    traces = query.trace_positions_px
    step = requests[0][1].short_kernel
    rows = shape[0] // step
    size = rows * len(traces)
    capacity = len(plans) + len(requests)
    if not work.reserve(NativeCompartmentStage.STOCK_STRIP_PROFILE,
            16384 + 512 * size + 128 * capacity * (1 + rows.bit_length() + capacity.bit_length()),
            65536 + 256 * size + 1024 * rows + 512 * capacity):
        return ()
    groups = tuple(tuple(i for i, trace in enumerate(traces) if spatial_support_region_index(traces, trace) == region)
                   for region in range(SPATIAL_SUPPORT_REGION_COUNT))
    rgb = np.frombuffer(bytes.fromhex(encoded), dtype='<u4').reshape(len(traces), rows, 3)
    width = template.frame_width_px
    bands = closed_dark_bands(rgb, groups, step, round((width.minimum + width.maximum) / (4 * step)))
    starts = tuple(row[2] for row in bands)
    extra = []
    for pair, plan in requests:
        first, past = plan.core_interval
        index = bisect_left(starts, past) - 1
        if index >= 0:
            a, b, low, high = bands[index]
            if low <= first < past <= high and b - a <= template.gap_prior_px.maximum:
                extra.append((pair, plan))
    return tuple(sorted((*plans, *extra), key=lambda item: item[1].core_interval))
