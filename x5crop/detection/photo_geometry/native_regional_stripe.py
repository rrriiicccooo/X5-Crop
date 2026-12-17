"""Reconnect a partial edge to the original peaks at a measured stock front."""

from dataclasses import dataclass
import math

import numpy as np

from ...domain import FiniteInterval, ObservationId
from .model import (
    BoundaryRole, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC, SPATIAL_SUPPORT_REGION_COUNT,
    independent_spatial_support_count,
)
from .native_compartment_work import NativeCompartmentStage as Stage
from .native_film_material import _distance
from .native_stock_partition import _stock_trace_sampling
from .native_stripe_face import StripeFace, _same_line, _steps, _supports_registered_edge, registered_stripe_points
from .physical_identity import physical_fact_id


@dataclass(frozen=True, slots=True)
class RegionalStripeFace:
    face: StripeFace
    transition_ids: tuple[ObservationId, ...]

    def __post_init__(self):
        if (self.face.channels != (0, 1, 2) or len(self.transition_ids) != len(self.face.contacts)
                or len(set(self.transition_ids)) != len(self.transition_ids)):
            raise ValueError("regional stripe needs distinct raw peaks on all confirmed rays")


def _wall_contacts(rows, traces, boundary, step, small, broad, planes):
    """Rows point into the wall. Only the immediately attached signed front counts."""
    mask = _distance(rows, planes) == 0
    results = []
    for trace, row, inside in zip(traces, rows, mask, strict=True):
        # The whole registered wall starts at the central bin. One mixed
        # sample is possible at its outer edge, never jump a detached island.
        mid = len(row)//2
        if not inside[mid:mid+broad].all():
            return ()
        cut = mid - int(inside[mid-1])
        if inside[cut-1]:
            continue
        bounds = _steps(row, cut, small, broad)
        if len(bounds) != 3:
            continue
        low = max(a for a, _ in bounds.values())
        high = min(b for _, b in bounds.values())
        if not low <= mid <= high:
            continue
        offset = boundary - mid*step
        left = offset+low*step - (step+1)*.5
        right = offset+high*step + (step-1)*.5
        results.append((trace, offset+cut*step, FiniteInterval(min(left, right), max(left, right))))
    return tuple(results)


def _raw_link(edge, contacts, registered, radius, allowance):
    """No selection between alternative raw parents. All contacts share one physical line."""
    parents = {registered[key].trace_coordinate_px: key for key in edge.transition_ids}
    query_ids = {registered[key].query_id for key in edge.transition_ids}
    if (len(query_ids) != 1 or not set(parents) < {t for t, _, _ in contacts}
            or edge.raw_evidence_group_id is not None or edge.native_broad_supports
            or edge.added_regional_tone_role is not None or edge.aggregate_support_id is not None
            or edge.native_terminal_interface_id is not None):
        return ()
    region = edge.physical_line_region
    ids, points = [], []
    for trace, cut, span in contacts:
        candidates = []
        for p in registered.values():
            if (p.trace_coordinate_px != trace or p.query_id not in query_ids
                    or p.polarity != edge.polarity or p.gradient_z < SPEC.gradient_z_minimum
                    or p.polarity*(p.right_tone_mean-p.left_tone_mean) <= 1
                    or not span.contains(p.canonical_coordinate_px)):
                continue
            position = (trace, cut, p.physical_position_interval_px)
            allowance -= 1
            if allowance < 0:
                return ()
            if _same_line(region, (*contacts, position), radius):
                candidates.append((p.transition_id, position))
        if len(candidates) != 1:
            return ()
        identity, position = candidates[0]
        if trace in parents and identity != parents[trace]:
            return ()
        ids.append(identity)
        points.append(position)
    return tuple(ids) if _same_line(region, (*contacts, *points), radius) else ()


def regional_stripe_faces(query, shape, template, spans, stripe_intervals, medians, stock, edges, raw,
                          measurements, work, *, source, partition, anchors, replay):
    from .native_short_end import measure_short_end

    sampling = _stock_trace_sampling(query, shape)
    if sampling is None or len(stripe_intervals) != 1 or len(spans) != template.count-1:
        return (), None
    radius, step, _ = sampling
    scale = query.boundary_axis_scale_px_per_mm.maximum
    small = math.ceil(SPEC.local_window_px(scale)/step)
    broad = math.ceil(SPEC.broad_material_window_px(scale)/step)
    half = broad + small + 2
    first, past = stripe_intervals[0]
    traces = query.trace_positions_px
    n, length = len(traces), past-first
    if (n < 3 or not 0 < small < broad or length <= 0 or len(medians) != 24*n*length
            or any(a+2*radius >= b for a, b in zip(traces, traces[1:]))):
        return (), None
    count = 2*len(spans)
    peaks = sum(n+len(m.transitions) for m in measurements)
    facets = len(stock.planes)
    vertices = sum(len(e.physical_line_region.vertices) for e in edges if e.physical_line_region is not None)
    keep = 4096 + count*(2048 + 640*n)
    memory = (keep + 16384 + 64*n*length + 64*n*half*(facets+16)
              + 512*peaks + 1024*(vertices+len(edges)+n))
    cost = (8192 + 32*n*length + 64*peaks + count*n*(512*small*broad + 64*half*(facets+4)))
    if not work.reserve(Stage.MATERIAL_FACE_SAMPLE, cost, memory, retain=keep):
        return (), None
    rows = np.frombuffer(bytes.fromhex(medians), dtype='<u4').reshape(n, length, 3)*.5
    planes = np.asarray(stock.planes)
    plans = []
    for ordinal, (low, high) in enumerate(spans, 1):
        if high-low < broad*step:
            continue
        for after, boundary in ((True, low), (False, high)):
            if boundary % step:
                continue
            mid = boundary//step-first
            if mid < half or mid+half > length:
                continue
            view = rows[:, mid-half:mid+half]
            contacts = _wall_contacts(view if after else view[:, ::-1], traces, boundary,
                                      step if after else -step, small, broad, planes)
            if independent_spatial_support_count(traces, tuple(x for x, _, _ in contacts)) == SPATIAL_SUPPORT_REGION_COUNT:
                plans.append((ordinal, after, contacts))
    if not plans:
        return (), None
    interior = [(i, after, c) for i, after, c in plans if i != (1 if after else len(spans))]
    # The three color intervals are already intersected. Test every
    # competing line once, then pay for up to two parent checks per ray.
    largest = max((len(e.physical_line_region.vertices) for e in edges if e.physical_line_region is not None), default=0)
    checks = sum(32*4*len(c)*(vertices+(4*len(c)+1)*len(edges)) + 64*len(c)*peaks
                 + 32*4*((len(c)+1)*2*len(c)+2*len(c))*(largest+8*len(c)+1) for _, _, c in interior)
    if not work.reserve(Stage.MATERIAL_FACE_SAMPLE, checks, memory-keep):
        return (), None
    registered = registered_stripe_points(query, measurements)
    found = []
    for ordinal, after, contacts in interior:
        divider = ordinal if template.direction > 0 else template.count-ordinal
        end = after == (template.direction > 0)
        matches = [e for e in edges if e.polarity == (-1 if after else 1) and e.physical_line_region is not None
                   and _same_line(e.physical_line_region, contacts, radius)]
        if len(matches) != 1:
            continue
        edge, = matches
        identity = edge.observation_id
        role = BoundaryRole.END if end else BoundaryRole.START
        if not _supports_registered_edge(edge, contacts, raw, query, registered, role, local=True):
            continue
        ids = _raw_link(edge, contacts, registered, radius, 2*len(contacts))
        if ids:
            key = ObservationId(physical_fact_id("regional-stock-face", query.query_id, stock.observation_id,
                                                 ordinal, after, identity, *ids))
            face = StripeFace(ordinal, after, 2*divider-int(end), identity, key, (0, 1, 2), contacts)
            found.append(RegionalStripeFace(face, ids))
    short_end = measure_short_end(source, shape, query, template, partition, anchors, plans, edges, registered,
                                  radius, work, memory-keep, replay, spans)
    return (tuple(found) if len({r.face.edge_id for r in found}) == len(found) else ()), short_end
