"""Join a registered local edge to the first signed exit of a measured stock wall."""

from dataclasses import dataclass
import math

import numpy as np

from ...domain import FiniteInterval, ObservationId
from .model import (
    BoundaryEvidenceState, BoundaryRole, MINIMUM_INDEPENDENT_SUPPORT_REGIONS, NATIVE_CODE,
    PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC, SPATIAL_SUPPORT_REGION_COUNT, independent_spatial_support_count,
)
from .native_compartment_work import NativeCompartmentStage
from .native_film_material import _distance
from .native_stock_partition import _stock_trace_sampling
from .observation_types import BoundaryEdgeMeasurementBasis as Basis
from .physical_identity import physical_fact_id
from .robust_line_fit import _clip_line_region


@dataclass(frozen=True, slots=True)
class StripeFace:
    divider_ordinal: int
    stock_after: bool
    role_index: int
    edge_id: ObservationId
    observation_id: ObservationId
    channels: tuple[int, ...]
    # First contact and the contiguous signed step interval on every raw trace.
    contacts: tuple[tuple[int, int, FiniteInterval], ...]

    def __post_init__(self):
        if (not self.channels or not self.contacts or not self.edge_id or not self.observation_id
                or not 0 < self.role_index or self.divider_ordinal < 1
                or tuple(sorted(set(self.channels))) != self.channels or not set(self.channels) <= {0, 1, 2}
                or any(not span.contains(cut-.5) for _, cut, span in self.contacts)
                or any(a[0] >= b[0] for a, b in zip(self.contacts, self.contacts[1:]))):
            raise ValueError("a stock face needs an ordered complete signed crossing")


def _step_channels(row, i, small, broad):
    before, after = row[i-1-broad:i-1], row[i+1:i+1+broad]
    for n in (small, broad):
        delta = before[-n:].mean(axis=0) - after[:n].mean(axis=0)
        if np.any(delta <= 0) or delta.mean() <= NATIVE_CODE:
            return 0
    valid = ((before.min(axis=0) - after.max(axis=0) > NATIVE_CODE)
             & (row[i-1] - row[i] > NATIVE_CODE))
    return sum(1 << c for c in range(3) if valid[c])


def _steps(row, k, small, broad):
    """Row is in scene-to-stock order. Never step over a weak or missing bin."""
    if not broad + small + 1 <= k <= len(row) - broad - small - 1:
        return {}
    center = _step_channels(row, k, small, broad)
    if not center:
        return {}
    bounds = {c: [k, k] for c in range(3) if center & (1 << c)}
    for side, sign in enumerate((-1, 1)):
        active = center
        for j in range(1, small + 1):
            i = k + sign*j
            active &= _step_channels(row, i, small, broad)
            if not active:
                break
            for channel in bounds:
                if active & (1 << channel):
                    bounds[channel][side] = i
    return bounds


def _contacts(rows, mask, traces, start, wall, step, small, broad, high, reach):
    # Use whole bins inside the independently measured wall. Do not bridge
    # even one intervening non-stock median to reach a stronger transition.
    first = (wall.first + step-1)//step - start
    past = (wall.first + len(wall.material))//step - start
    if (not 0 < first < past < mask.shape[1] or not mask[:, first:past].all()
            or not wall.material[:, traces].all(axis=1).any()):
        return {}
    hits = {c: [] for c in range(3)}
    for trace, row, ok in zip(traces, rows, mask, strict=True):
        if high:
            anchor = first
        else:
            row, ok, anchor = row[::-1], ok[::-1], len(row)-past
        out = np.flatnonzero(~ok[max(0, anchor-reach):anchor])
        if not out.size:
            return {}
        k = max(0, anchor-reach) + int(out[-1]) + 1
        bounds = _steps(row, k, small, broad)
        for c in tuple(hits):
            if c not in bounds:
                del hits[c]
                continue
            a, b = bounds[c]
            cut = k if high else len(row)-k
            if not high:
                a, b = len(row)-b, len(row)-a
            # The only interpolation allowed is between adjacent bin centers.
            lo = (start+a)*step - (step+1)*.5
            hi = (start+b)*step + (step-1)*.5
            hits[c].append((trace, (start+cut)*step, FiniteInterval(lo, hi)))
        if not hits:
            return {}
    return {c: tuple(items) for c, items in hits.items()}


def _same_line(region, contacts, radius):
    vertices = region.vertices
    for t, _, span in contacts:
        for x in (t-radius-.5, t+radius+.5):
            dx = x - region.reference_trace_px
            vertices = _clip_line_region(vertices, 1., dx, span.maximum)
            vertices = _clip_line_region(vertices, -1., -dx, -span.minimum)
            if not vertices:
                return False
    return True


def _joint_contacts(contacts, channels):
    for group in zip(*(contacts[c] for c in channels), strict=True):
        lo = max(row[2].minimum for row in group)
        hi = min(row[2].maximum for row in group)
        if lo > hi:
            return
        yield group[0][0], group[0][1], FiniteInterval(lo, hi)


def _join(contacts, edges, raw, query, registered, radius, high, role, *, local=True):
    # Resolve the physical identity before testing which edge needs help.
    matches = {}
    for e in edges:
        if e.polarity != (-1 if high else 1) or e.physical_line_region is None:
            continue
        channels = tuple(c for c, values in contacts.items() if _same_line(e.physical_line_region, values, radius))
        if channels:
            matches[e.observation_id] = e, channels
    if len(matches) != 1:
        return None
    edge, channels = next(iter(matches.values()))
    joint = contacts[channels[0]]
    if len(channels) > 1:
        joint = tuple(_joint_contacts(contacts, channels))
        if len(joint) != len(contacts[channels[0]]) or not _same_line(edge.physical_line_region, joint, radius):
            return None
    if not _supports_registered_edge(edge, joint, raw, query, registered, role, local):
        return None
    return edge.observation_id, channels


def _supports_registered_edge(edge, joint, raw, query, registered, role, local):
    points = tuple(raw.get(i) for i in edge.transition_ids)
    regions = independent_spatial_support_count(query.trace_positions_px, edge.trace_coordinates_px)
    if (edge.measurement_basis not in (Basis.DIRECT_TRACE, Basis.DIRECT_WITH_AGGREGATE)
            or edge.sequence_connection_constraint is not None
            or edge.evidence_state != BoundaryEvidenceState.SUPPORT or edge.qualified_anchor_roles != (role,)
            or regions < MINIMUM_INDEPENDENT_SUPPORT_REGIONS
            or local and (regions != MINIMUM_INDEPENDENT_SUPPORT_REGIONS or edge.measurement_basis != Basis.DIRECT_TRACE)
            or any(p is None or registered.get(i) != p or p.transition_id != i or local and p.polarity != edge.polarity
                   for p, i in zip(points, edge.transition_ids, strict=True))
            or len({p.query_id for p in points}) != 1
            or tuple(p.trace_coordinate_px for p in points) != edge.trace_coordinates_px):
        return False
    if not local:
        by_trace = {t: interval for t, _, interval in joint}
        for point in points:
            # The recorded polarity is the central gray gradient. A tone-
            # detected peak with a subthreshold gradient still has its raw
            # two-sided tone and interval. Never override a supported reversal.
            if edge.polarity * (point.right_tone_mean-point.left_tone_mean) <= 1:
                return False
            if point.polarity != edge.polarity:
                span = by_trace.get(point.trace_coordinate_px)
                if (point.gradient_z >= SPEC.gradient_z_minimum or point.tone_z < SPEC.tone_or_texture_z_minimum
                        or span is None or not span.contains(point.canonical_coordinate_px)):
                    return False
    return True


def signed_stripe_edge(edge, raw, registered, traces, polarity):
    """Require regional support and one completed, co-registered raw query for this edge."""
    if (edge.polarity != polarity or edge.measurement_basis != Basis.DIRECT_TRACE
            or edge.evidence_state != BoundaryEvidenceState.SUPPORT or edge.raw_evidence_group_id is not None
            or edge.added_regional_tone_role is not None or edge.native_broad_supports
            or edge.native_terminal_interface_id is not None
            or edge.sequence_connection_constraint is not None or edge.aggregate_support_id is not None
            or not set(edge.trace_coordinates_px) <= set(traces)
            or independent_spatial_support_count(traces, edge.trace_coordinates_px) != SPATIAL_SUPPORT_REGION_COUNT
            or len(edge.trace_coordinates_px) != len(edge.transition_ids)):
        return False
    if len({raw[i].query_id for i in edge.transition_ids if i in raw}) != 1:
        return False
    for t, identity in zip(edge.trace_coordinates_px, edge.transition_ids, strict=True):
        p = raw.get(identity)
        if (p is None or registered.get(identity) != p or p.transition_id != identity or p.trace_coordinate_px != t
                or p.polarity != polarity or p.gradient_z < SPEC.gradient_z_minimum
                or p.tone_z < SPEC.tone_or_texture_z_minimum or polarity*(p.right_tone_mean-p.left_tone_mean) <= 1):
            return False
    return True


def registered_stripe_points(query, measurements):
    """Search windows may differ, but only completed queries on the original lattice can supply a peak."""
    def lattice(q):
        return (q.lane_id, q.boundary_axis, q.trace_positions_px,
                q.boundary_axis_scale_px_per_mm, q.trace_axis_scale_px_per_mm)

    return {p.transition_id: p for m in measurements if m.coverage.complete and lattice(m.query) == lattice(query)
            for p in m.transitions if p.query_id == m.query.query_id}


def measure_stripe_partition(query, shape, template, walls, stripe_intervals, medians, stock, texture, edges, raw,
                             measurements, work, *, source=None, replay=None):
    """Measure faces and, when both sides are available, two independent widths."""
    if texture is None or not texture.regional_chains or len(stripe_intervals) != 1:
        return (), None
    sampling = _stock_trace_sampling(query, shape)
    if sampling is None:
        return (), None
    radius, step, _ = sampling
    scale = query.boundary_axis_scale_px_per_mm.maximum
    small = math.ceil(SPEC.local_window_px(scale)/step)
    broad = math.ceil(SPEC.broad_material_window_px(scale)/step)
    first, past = stripe_intervals[0]
    traces = query.trace_positions_px
    n, length = len(traces), past-first
    if (len(medians) != 24*n*length or len(walls)+1 != template.count or not 0 < small < broad
            or any(a+2*radius >= b for a, b in zip(traces, traces[1:]))):
        return (), None
    faces = 2*(len(walls)-1)
    sites = n*length
    planes = len(stock.planes)
    size = 1 + len(edges) + sum(len(e.transition_ids) for e in edges)
    vertices = sum(len(e.physical_line_region.vertices) for e in edges if e.physical_line_region is not None)
    original = sum(n+len(m.transitions) for m in measurements)
    # Each convex half-plane adds at most one vertex. Account for both
    # ends of every stripe and all channels, including competing edges.
    clips = 3*4*n*(vertices + (4*n+1)*len(edges))
    visits = 8192 + 64*original + (64+16*planes)*sites + faces*(
        n*(32*length+512*small*broad) + 32*(clips + 4*n*(vertices+4*n+1)) + 128*size)
    keep = 4096 + faces*(2048 + 512*n)
    scratch = keep + 8192 + 128*sites + 32*planes*length + 1024*(size+vertices+n) + 256*original
    if not work.reserve(NativeCompartmentStage.MATERIAL_FACE_SAMPLE, visits, scratch, retain=keep):
        return (), None
    registered = registered_stripe_points(query, measurements)
    rows = np.frombuffer(bytes.fromhex(medians), dtype='<u4').reshape(n, length, 3)*.5
    hull = np.asarray(stock.planes)
    mask = np.stack([_distance(row, hull) == 0 for row in rows])
    reach = math.ceil(template.gap_prior_px.maximum/step)
    found = []
    first_start = None
    for ordinal, wall in enumerate(walls, 1):
        for high in (True, False):
            if ordinal == (1 if high else len(walls)):
                continue
            hits = _contacts(rows, mask, traces, first, wall, step, small, broad, high, reach)
            if not hits:
                continue
            divider = ordinal if template.direction > 0 else template.count-ordinal
            end = high == (template.direction > 0)
            index = 2*divider - int(end)
            match = _join(hits, edges, raw, query, registered, radius, high,
                          BoundaryRole.END if end else BoundaryRole.START)
            if ordinal == 1 and not high:
                first_start = hits
            if match is None:
                continue
            edge_id, channels = match
            # Each channel must identify the same edge. Store their envelope,
            # never use that envelope to join a line through an unsupported gap.
            contacts = tuple((t, cut, FiniteInterval(min(hits[c][i][2].minimum for c in channels),
                                                     max(hits[c][i][2].maximum for c in channels)))
                             for i, (t, cut, _) in enumerate(hits[channels[0]]))
            fact = ObservationId(physical_fact_id("stripe-material-face", query.query_id, stock.observation_id,
                ordinal, high, edge_id))
            found.append(StripeFace(ordinal, high, index, edge_id, fact, channels, contacts))
    if len({f.edge_id for f in found}) != len(found):
        return (), None
    end_face = next((f for f in found if f.divider_ordinal == 2 and f.stock_after), None)
    width = None
    if (end_face is not None and first_start and any(
            e.polarity == 1 and e.trace_coordinates_px == traces and e.measurement_basis == Basis.DIRECT_TRACE
            for e in edges)):
        from .native_stripe_width import measure_stripe_width
        width = measure_stripe_width(query, shape, template, walls[0], stock, texture, edges, raw, registered,
            rows, mask, first, first_start, end_face, work, scratch-keep, source=source, replay=replay)
    return tuple(found), width
