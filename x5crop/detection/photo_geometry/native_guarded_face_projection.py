"""Limit extra angular extrapolation only on a registered, fully sampled face."""

import math

from ...domain import FiniteInterval
from .model import SPATIAL_SUPPORT_REGION_COUNT, independent_spatial_support_count
from .native_compartment_work import NativeCompartmentStage
from .robust_line_fit import intersect_physical_line_regions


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
