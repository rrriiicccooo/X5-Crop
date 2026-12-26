"""Limit extra angular extrapolation only on a registered, fully sampled face."""

import math

from ...domain import FiniteInterval
from .model import (
    PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC, SPATIAL_SUPPORT_REGION_COUNT, independent_spatial_support_count,
)
from .native_compartment_work import NativeCompartmentStage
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


def _native_face_hull(aliases, dark, edges, raw, span, *, faces=(), flank_reach=None):
    if not aliases:
        return None
    native = [] if flank_reach is None else [flank_reach]
    for identity in aliases:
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
    return FiniteInterval(min(x.minimum for x in native), max(x.maximum for x in native))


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
