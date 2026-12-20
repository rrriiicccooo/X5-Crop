"""Plan missing stock reads using the whole original strip, before assigning ordinals."""

import math
from bisect import bisect_left
from typing import NamedTuple

import numpy as np

from ...domain import FiniteInterval, ObservationId
from .model import (
    NATIVE_CODE, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC, SPATIAL_SUPPORT_REGION_COUNT,
    independent_spatial_support_count, spatial_support_region_index,
)
from .native_aperture_raster import _material_bands, stock_reference_sampling
from .native_compartment_work import NativeCompartmentStage
from .native_divider_leader import _aliases
from .native_optical_compartments import OpticalStockCorePlan, optical_compartment_kernels
from .observation_types import (
    AggregateEdgeResolutionKind as Resolution, BoundaryEdgeMeasurementBasis as Edge,
    SeparatorBandMeasurementBasis as Band,
)
from .robust_line_fit import intersect_physical_line_regions, physical_line_region_intersection_work_bound
from .template_photo_support import native_sequence_projection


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


def transverse_stock_origins(shape, query, template, bands, edges, raw, maximum_gap, work, *, stripe_intervals):
    """Use paired regional peaks only to place a new transverse read, never as literal rays."""
    traces = query.trace_positions_px
    if len(traces) < SPATIAL_SUPPORT_REGION_COUNT or not bands:
        return ()
    local = SPEC.local_window_px(query.boundary_axis_scale_px_per_mm.maximum)
    _, broad, stride = optical_compartment_kernels(query)
    margin = broad // stride * stride
    if not margin or not 0 < traces[0] - margin < traces[-1] + margin < shape[1] - 1:
        return ()
    n = len(bands)
    size = (1 + len(traces) + 2 * (broad // stride)) * n + len(raw)
    if not work.reserve(NativeCompartmentStage.STOCK_STRIP_PROFILE,
            8192 + 512 * size + 32 * n * n.bit_length(), 16384 + 512 * size):
        return ()
    # The same three groups must account for the entire original lattice on both sides.
    groups = [[] for _ in range(SPATIAL_SUPPORT_REGION_COUNT)]
    for i, trace in enumerate(traces):
        groups[spatial_support_region_index((traces[0], traces[-1]), trace)].append(i)
    columns = (*range(traces[0] - margin, traces[0], stride), *traces,
               *range(traces[-1] + stride, traces[-1] + margin + 1, stride))
    width = template.frame_width_px.minimum
    candidates = []
    for band in _material_bands(bands):
        if (band.measurement_basis != Band.CROSS_HEIGHT_AGGREGATE
                or not 0 < band.gap_interval_px.minimum <= band.gap_interval_px.maximum <= maximum_gap
                or len(band.transition_ids) != 2 * len(groups)):
            continue
        pair = tuple(edges.get(key) for key in (band.left_edge_observation_id, band.right_edge_observation_id))
        if any(edge is None or edge.measurement_basis != Edge.CROSS_HEIGHT_AGGREGATE or edge.polarity != sign
               or len(edge.transition_ids) != len(groups) for edge, sign in zip(pair, (-1, 1), strict=True)):
            continue
        planned = stock_reference_sampling(shape, band, edges, raw, traces, 0)
        if planned is None or len(planned[0]) != len(groups):
            continue
        slots = planned[0]
        if (len({raw[str(key)].query_id for a, b, *_ in slots for key in (a, b)}) != 1
                or any(ray.transition_id != key or ray.polarity != sign or ray.spatial_region_index != index
                       or ray.trace_ordinal not in groups[index] or traces[ray.trace_ordinal] != ray.trace_coordinate_px
                       or ray.contributing_trace_ordinals != tuple(groups[index])
                       or ray.contributing_trace_coordinates_px != tuple(traces[i] for i in groups[index])
                       for index, (a, b, *_) in enumerate(slots)
                       for key, sign in ((a, -1), (b, 1)) for ray in (raw[str(key)],))):
            continue
        first = max(row[3] for row in slots)
        past = min(row[4] for row in slots)
        if not width <= first < past <= shape[0] - width or past - first < local:
            continue
        start = (first + past - local) // 2
        if _shoulder_rows(query, template.frame_width_px, start, start + local, stripe_intervals) is None:
            continue
        candidates.append((band, tuple((t, start, start + local) for t in columns)))
    return tuple(sorted(candidates, key=lambda pair: (-pair[0].material_contrast_interval.minimum,
                                                       str(pair[0].observation_id))))


def _shoulder_rows(query, width, low, high, stripe_intervals):
    """Only fully observable windows can compete for the single source read."""
    if len(stripe_intervals) != 1:
        return None
    step = SPEC.transition_gap_px(query.boundary_axis_scale_px_per_mm.maximum)
    delta = round((width.minimum + width.maximum) / (4 * step))
    (base, end), = stripe_intervals
    first, past = low // step - base, math.ceil(high / step) - base
    rows = end - base
    if not 0 <= first - delta < past - delta <= first < past <= first + delta < past + delta <= rows:
        return None
    return first, past, delta, rows


def transverse_stock_contrast(query, width, windows, colors, stripe_intervals, encoded, work):
    """Independently remeasure both shoulders on the registered, unpooled source profiles."""
    traces = query.trace_positions_px
    _, low, high = windows[0]
    planned = _shoulder_rows(query, width, low, high, stripe_intervals)
    if planned is None:
        return False
    first, past, delta, rows = planned
    size = rows * len(traces) + len(colors)
    if not work.reserve(NativeCompartmentStage.STOCK_STRIP_PROFILE, 4096 + 128 * size, 8192 + 64 * size):
        return False
    rgb = np.frombuffer(bytes.fromhex(encoded), dtype='<u4').reshape(len(traces), rows, 3)
    # Every original code, including the two marginal strips, must be darker than
    # every bin of both flanks on at least one and the same trace per region.
    ceiling = 2 * (colors.astype(np.int32).max(axis=0) + NATIVE_CODE)
    lower = np.minimum(rgb[:, first-delta:past-delta].min(axis=1), rgb[:, first+delta:past+delta].min(axis=1))
    donor = rgb[:, first:past].max(axis=1) + 2 * NATIVE_CODE
    selected = tuple(t for t, ok in zip(traces, (lower > np.maximum(ceiling, donor)).all(axis=1), strict=True) if ok)
    return independent_spatial_support_count(traces, selected) == SPATIAL_SUPPORT_REGION_COUNT


def paired_stock_probes(spans, windows, local, short):
    """Schedule every original probe, including the complete single donor."""
    first = min(start for _, start, _ in windows)
    past = max(end for _, _, end in windows)
    cores = []
    donors = 0
    for a, b in spans:
        middle = (a + b) // 2
        left, right = middle - local, middle + local
        if a <= first < past <= b:
            left, right = min(left, first), max(right, past)
            donors += 1
        core = left - short, right + short
        if cores and cores[-1][1] >= core[0]:
            return ()
        cores.append(core)
    return tuple(cores) if donors == 1 else ()


def paired_stock_cores(spans, windows, template, local, short, maximum_gap):
    """A nearby stripe can locate a sloping wall but cannot repair any of its pixels."""
    if len(spans) != template.count - 1:
        return ()
    cores = paired_stock_probes(spans, windows, local, short)
    lower, upper = template.frame_width_px.minimum, template.frame_width_px.maximum
    for (start, end), core in zip(cores, cores[1:]):
        lower = max(lower, core[0] - end - 2 * maximum_gap)
        upper = min(upper, core[1] - start)
    return cores if lower <= upper else ()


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


class UnboundStockWindow(NamedTuple):
    pair: tuple[ObservationId, ObservationId]
    plan: OpticalStockCorePlan
    regional_id: ObservationId
    side: int


def _paired_read_core(query, shape, direct, aggregate, raw, maximum_gap, work):
    """Use the shared geometry only to locate a read inside *both* original envelopes."""
    traces = query.trace_positions_px
    domain = FiniteInterval(traces[0] - .5, traces[-1] + .5)
    short = SPEC.transition_gap_px(query.boundary_axis_scale_px_per_mm.maximum)
    visits, scratch = 0, 0
    for edge, peer in zip(direct, aggregate, strict=True):
        if (edge.measurement_basis not in (Edge.DIRECT_TRACE, Edge.DIRECT_WITH_AGGREGATE)
                or peer.measurement_basis != Edge.CROSS_HEIGHT_AGGREGATE
                or edge.physical_line_region is None or peer.physical_line_region is None):
            return None
        cost = physical_line_region_intersection_work_bound(
            len(edge.physical_line_region.vertices), len(peer.physical_line_region.vertices))
        visits += 128 * (sum(cost.values()) + len(edge.transition_ids) + len(peer.transition_ids))
        scratch = max(scratch, 512 * cost["scratch_vertex_bound"])
    if (visits > work.remaining_visits or scratch > work.remaining_bytes
            or not work.reserve(NativeCompartmentStage.STOCK_STRIP_PROFILE, visits, scratch)):
        return None
    lower, upper = -math.inf, math.inf
    registered = frozenset(traces)
    origin = None
    for edge, peer, sign in zip(direct, aggregate, (-1, 1), strict=True):
        if (independent_spatial_support_count(traces, edge.trace_coordinates_px) < SPATIAL_SUPPORT_REGION_COUNT - 1
                or independent_spatial_support_count(traces, peer.trace_coordinates_px) != SPATIAL_SUPPORT_REGION_COUNT
                or intersect_physical_line_regions(edge.physical_line_region, peer.physical_line_region) is None):
            return None
        for face in (edge, peer):
            if (face.polarity != sign or not face.transition_ids or face.full_direction_interval_degrees is None
                    or len(face.trace_coordinates_px) != len(face.transition_ids)):
                return None
            for key, trace in zip(face.transition_ids, face.trace_coordinates_px, strict=True):
                point = raw.get(key)
                if (point is None or point.polarity != sign or trace not in registered or point.trace_coordinate_px != trace
                        or point.transition_id != key or origin is not None and origin != point.query_id):
                    return None
                origin = point.query_id
            box = face.full_position_interval_px
            guard = face.position_protection_interval_px
            if guard is not None:
                box = FiniteInterval(min(box.minimum, guard.minimum), max(box.maximum, guard.maximum))
            projection = native_sequence_projection(box, face.full_direction_interval_degrees,
                face.reference_trace_px, face.physical_line_region, domain)
            if sign < 0:
                lower = max(lower, projection.maximum)
            else:
                upper = min(upper, projection.minimum)
    first, past = math.ceil(lower) + short, math.floor(upper) - short + 1
    if not 0 < upper - lower <= maximum_gap or not 0 <= first < past <= shape[0] or past - first < 2 * short:
        return None
    return OpticalStockCorePlan(shape, (first, past), traces, short, optical_compartment_kernels(query))


def unbound_stock_windows(query, shape, edges, raw, bands, resolutions, plans, maximum_gap, work):
    """One common flank locates two dark bands. The other flank remains two separate observations."""
    if not any(b.measurement_basis == Band.DIRECT_TRACE and
               b.material_support_region_count == SPATIAL_SUPPORT_REGION_COUNT - 1 for b in bands):
        return ()
    size = len(bands) + len(resolutions) + len(plans) + len(query.trace_positions_px)
    visits, scratch = 8192 + 512 * size + 64 * len(bands) * size, 16384 + 1024 * size
    if (visits > work.remaining_visits or scratch > work.remaining_bytes
            or not work.reserve(NativeCompartmentStage.STOCK_STRIP_PROFILE, visits, scratch)):
        return ()
    aliases = _aliases(resolutions)
    standalone = {r.support_observation_id for r in resolutions if r.kind == Resolution.STANDALONE_EDGE}
    direct, regional = {}, {}
    for band in _material_bands(bands):
        if not 0 < band.gap_interval_px.minimum <= band.gap_interval_px.maximum <= maximum_gap:
            continue
        pair = band.left_edge_observation_id, band.right_edge_observation_id
        if (band.measurement_basis == Band.DIRECT_TRACE
                and band.material_support_region_count == SPATIAL_SUPPORT_REGION_COUNT - 1):
            for side, key in enumerate(pair):
                direct.setdefault((side, key), []).append(pair)
        if (band.measurement_basis == Band.CROSS_HEIGHT_AGGREGATE
                and band.material_support_region_count == SPATIAL_SUPPORT_REGION_COUNT):
            for side, key in enumerate(pair):
                if key in aliases and pair[1-side] in standalone:
                    regional.setdefault((side, aliases[key]), []).append(pair)
    requests = []
    for anchor, candidates in regional.items():
        if len(candidates) != 1 or len(direct.get(anchor, ())) != 1:
            continue
        pair, = direct[anchor]
        other, = candidates
        if len(set(pair + other)) != 4 or any(key not in edges for key in pair + other):
            continue
        plan = _paired_read_core(query, shape, tuple(edges[key] for key in pair),
            tuple(edges[key] for key in other), raw, maximum_gap, work)
        if plan is not None:
            a, b = plan.core_interval
            if all(b <= p.core_interval[0] or p.core_interval[1] <= a for _, p in plans):
                side = 1 - anchor[0]
                requests.append(UnboundStockWindow(pair, plan, other[side], side))
    return tuple(requests)


def unbound_stock_confirmed(requests, records):
    """Never use an inferred optical continuation to close a role-disputed pair."""
    return all(any(wall.original_face_pairs == (request.pair,) and wall.full_stock_barrier for wall in records)
               for request in requests)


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
