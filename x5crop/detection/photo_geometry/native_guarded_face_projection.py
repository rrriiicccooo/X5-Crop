"""Limit extra angular extrapolation only on a registered, fully sampled face."""

import math

from ...domain import FiniteInterval
from .model import (
    MINIMUM_INDEPENDENT_SUPPORT_REGIONS,
    PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC, SPATIAL_SUPPORT_REGION_COUNT, independent_spatial_support_count,
)
from .native_compartment_work import NativeCompartmentStage
from .observation_types import BoundaryEdgeMeasurementBasis
from .robust_line_fit import intersect_physical_line_regions
from .template_photo_support import native_sequence_projection


def _covers_face(edge, points, face):
    # A nearby peak that does not belong to this entire signed line must
    # retain its own full extrapolation. Never splice different faces.
    measured = {sample.trace: sample.observed_center_px for sample in face.samples}
    traces = tuple(p.trace_coordinate_px for p in points)
    if (len(set(traces)) != len(points) or not set(traces).issubset(measured)
            or independent_spatial_support_count(tuple(measured), traces) != SPATIAL_SUPPORT_REGION_COUNT):
        return False
    for p in points:
        site = measured[p.trace_coordinate_px]
        possible = p.physical_position_interval_px
        if site.maximum < possible.minimum or possible.maximum < site.minimum:
            return False
    return intersect_physical_line_regions(edge.physical_line_region, face.shared_native_region) is not None


def supported_face_reach(edge, points, faces, span, cap):
    """Enclose the nearest raw ray at every coordinate, including both outer tails."""
    if edge.sequence_connection_constraint is not None or not any(
            _covers_face(edge, points, face) for face in faces):
        return None
    traces = sorted(p.trace_coordinate_px for p in points)
    if traces[0] < span.minimum or traces[-1] > span.maximum:
        return None
    distance = max(traces[0]-span.minimum, span.maximum-traces[-1],
                   max((b-a)/2 for a, b in zip(traces, traces[1:])))
    reach = distance*math.tan(math.radians(cap))
    positions = [p.physical_position_interval_px for p in points]
    positions.extend(s.observed_center_px for face in faces for s in face.samples)
    return FiniteInterval(min(p.minimum for p in positions)-reach, max(p.maximum for p in positions)+reach)


def _native_face_hull(aliases, dark, edges, raw, span, *, faces=(), flank_reach=None, by_edge=None):
    if not aliases:
        return None
    native = [] if flank_reach is None else [flank_reach]
    for identity in aliases:
        offset = len(native)
        edge = edges.get(identity)
        if (edge is None or edge.observation_id != identity or edge.polarity != (-1 if dark else 1)
                or edge.physical_line_region is None or edge.full_direction_interval_degrees is None):
            return None
        originals = tuple(raw.get(key) for key in edge.transition_ids)
        if not originals or any(point is None or point.transition_id != key
                                for key, point in zip(edge.transition_ids, originals, strict=True)):
            return None
        angles = edge.full_direction_interval_degrees
        cap = max(SPEC.maximum_measurable_line_angle_degrees, abs(angles.minimum), abs(angles.maximum))
        directions = FiniteInterval(-cap, cap) if flank_reach is None else angles
        if faces:
            reach = supported_face_reach(edge, originals, faces, span, cap)
            if reach is not None:
                # Only the extra search angle is localized. The entire native
                # position x direction box and joint vertices still apply.
                native.append(reach)
                directions = angles
        regions = [(edge.full_position_interval_px, edge.physical_line_region),
                   (edge.effective_full_position_interval_px, edge.physical_line_region)]
        if edge.position_protection_interval_px is not None:
            regions.append((edge.position_protection_interval_px, edge.physical_line_region))
        link = edge.sequence_connection_constraint
        if link is not None:
            regions.extend(((link.position_protection_interval_px, link.original_physical_line_region),
                            (link.raw_position_interval_px, link.physical_line_region)))
        native.extend(native_sequence_projection(position, directions, edge.reference_trace_px, region, span)
                      for position, region in regions)
        native.extend(point.physical_position_interval_px for point in originals)
        if by_edge is not None:
            group = native[offset:]
            by_edge[identity] = FiniteInterval(min(x.minimum for x in group), max(x.maximum for x in group))
    return FiniteInterval(min(x.minimum for x in native), max(x.maximum for x in native))


def separated_contour_hull(aliases, dark, edges, raw, span, own, peer, current, gap, local, work,
                           *, by_edge, contact, facts, same_side, witness, peer_protection):
    """Keep search responses across a proved divider out of this side's extrapolation.

    The opposite contact is already complete. An alias must be disjoint
    even with its full angular search, and each of its original peaks
    must be inside the neighboring photo on that very ray. This plan
    still requires the full signed contour on the target side.
    """
    if (not contact or not facts or len(aliases) < 2 or len(own) < SPATIAL_SUPPORT_REGION_COUNT
            or len(peer) != len(own) or len(by_edge) != len(aliases)):
        return None
    size = (1 + len(own) + len(aliases) + len(same_side) + len(contact.original_edge_ids)
            + sum(1 + len(f.samples) for f in facts)
            + sum(len(edges[k].transition_ids) for k in aliases))
    visits = 4096 + 512*size
    scratch = 8192 + 2048*size
    if (visits > work.remaining_visits or scratch > work.remaining_bytes
            or not work.reserve(NativeCompartmentStage.GUARDED_FACE_PROJECTION, visits, scratch)):
        return None
    traces = tuple(t for t, _ in own)
    if (set(aliases) != by_edge.keys() or not set(aliases).isdisjoint(contact.original_edge_ids)
            or any(b <= a for a, b in zip(traces, traces[1:]))
            or tuple(t for t, _ in peer) != traces or contact.increasing_side_dark == dark
            or not span.contains(traces[0]) or not span.contains(traces[-1])):
        return None
    # Reflect the strip so that the current photo always has the higher coordinates.
    def low(interval):
        return -interval.maximum if dark else interval.minimum

    def high(interval):
        return -interval.minimum if dark else interval.maximum

    center_sum = low(current) + high(current)
    balance = min(low(a) for _, a in own) + min(high(a) for _, a in own) - 2*gap - center_sum
    # The peer keeps its independently finalized coverage. Even after
    # trimming, the two protections must overlap by a transition guard.
    stop = min(high(peer_protection)-gap, low(current)+balance)
    if stop <= low(current):
        return None
    pairs = set(contact.complete_face_pairs)
    complete = set()
    limits = {t: high(r) for t, r in peer}
    for face in facts:
        pair = face.original_edge_id, face.material_edge_id
        if pair not in pairs:
            continue
        if face.increasing_side_dark == dark or tuple(s.trace for s in face.samples) != traces:
            return None
        complete.add(pair)
        for s in face.samples:
            limits[s.trace] = min(limits[s.trace], low(s.observed_center_px))
    if not pairs or pairs != complete:
        return None
    angle = math.tan(math.radians(SPEC.maximum_measurable_line_angle_degrees))
    distance = max(traces[0]-span.minimum, span.maximum-traces[-1],
                   max((b-a)/2 for a, b in zip(traces, traces[1:])))
    nearest = min(low(a) for _, a in own) - distance*angle - gap
    linked = {key for f in same_side for key in (f.original_edge_id, f.material_edge_id)}
    peer_bounds = dict(peer)
    remote = []
    kept = []
    for key in aliases:
        edge = edges[key]
        projected = by_edge[key]
        if (high(projected)+local < nearest and key not in linked
                and edge.measurement_basis == BoundaryEdgeMeasurementBasis.DIRECT_TRACE
                and edge.raw_evidence_group_id is None and not edge.native_broad_supports
                and edge.native_terminal_interface_id is None and edge.added_regional_tone_role is None
                and edge.sequence_connection_constraint is None):
            points = tuple(raw[k] for k in edge.transition_ids)
            sites = tuple(p.trace_coordinate_px for p in points)
            if (sites == edge.trace_coordinates_px and len(set(sites)) == len(sites)
                    and len({p.query_id for p in points}) == 1
                    and independent_spatial_support_count(traces, sites) >= MINIMUM_INDEPENDENT_SUPPORT_REGIONS
                    and all(p.polarity == edge.polarity and p.trace_coordinate_px in limits
                            and low(p.physical_position_interval_px) >= low(peer_bounds[p.trace_coordinate_px])
                            and high(p.physical_position_interval_px)+gap <= min(
                                limits[p.trace_coordinate_px], high(witness)) for p in points)):
                remote.append(key)
                continue
        kept.append(projected)
    if not remote or not kept:
        return None
    hull = FiniteInterval(min(x.minimum for x in kept), max(x.maximum for x in kept))
    if low(hull)-gap <= low(current):
        return None
    return hull, tuple(remote), -stop if dark else stop


def reserve_face_projection(work, identities, edges, faces, trace_count):
    """Charge every edge/face intersection. No two aliases are clipped together."""
    native = tuple(len(edges[k].physical_line_region.vertices) for k in identities)
    signed = tuple(len(face.shared_native_region.vertices) for face in faces)
    points = sum(len(edges[k].transition_ids) for k in identities)
    n = 1 + sum(native) + sum(signed) + points + trace_count
    # A polygon clip sees one pair of vertex lists. Bound both axis slabs
    # as well as all normals, even for disjoint or partially sampled faces.
    # Expand the sum of squared pair sizes so planning stays linear.
    pairs = (len(signed)*sum(a*a for a in native) + len(native)*sum((b+2)**2 for b in signed)
             + 2*sum(native)*sum(b+2 for b in signed))
    samples = (1+len(signed))*(points + len(native)*trace_count)
    visits = 4096 + 512*(n + samples + pairs)
    temporary = 8192 + 2048*n
    return (visits <= work.remaining_visits and temporary <= work.remaining_bytes
            and work.reserve(NativeCompartmentStage.GUARDED_FACE_PROJECTION, visits, temporary, retain=1024))
