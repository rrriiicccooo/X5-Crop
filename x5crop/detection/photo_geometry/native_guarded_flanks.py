"""Recheck the outside of a measured group of edge responses on the original scan."""

from dataclasses import dataclass
import math

import numpy as np

from ...domain import FiniteInterval, ObservationId
from .model import (
    NATIVE_CODE, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC, SPATIAL_SUPPORT_REGION_COUNT,
    independent_spatial_support_count,
)
from .native_compartment_work import NativeCompartmentStage
from .native_film_material import _distance
from .native_guarded_face_projection import _native_face_hull


@dataclass(frozen=True, slots=True)
class GuardedFlankRead:
    divider_ordinal: int
    increasing_side_dark: bool
    original_edge_ids: tuple[ObservationId, ...]
    trace_limits: tuple[tuple[int, int, int], ...]
    original_rgb_hex: str
    protected_limit_px: float | None


def _flank_envelope(aliases, edges, raw, span, trace_bounds, faces, dark, gap, local):
    # A shared band bounds the *set* of responses. The peaks need not be
    # identical. No individual edge gains a trace from a different edge.
    traces = tuple(t for t, _ in trace_bounds)
    if (not aliases or len(set(aliases)) != len(aliases) or len(traces) < SPATIAL_SUPPORT_REGION_COUNT
            or tuple(sorted(set(traces))) != traces
            or not span.contains(traces[0]) or not span.contains(traces[-1])):
        return None
    limits = {}
    for t, extent in trace_bounds:
        cut = extent.maximum if dark else extent.minimum
        limits[t] = [FiniteInterval(cut-gap, cut+gap)]
    for face in faces:
        # Incomplete connected rays may add uncertainty to a signed contour,
        # never stand in for missing stations.
        sites = tuple(sample.trace for sample in face.samples)
        if len(set(sites)) != len(sites) or not set(sites).issubset(limits):
            return None
        for sample in face.samples:
            limits[sample.trace].append(sample.observed_center_px)
    reach = 0.
    for key in aliases:
        edge = edges[key]
        angles = edge.full_direction_interval_degrees
        if (edge.sequence_connection_constraint is not None or angles is None
                or edge.physical_line_region is None or edge.polarity != (-1 if dark else 1)):
            return None
        points = tuple(raw[k] for k in edge.transition_ids)
        sites = sorted(p.trace_coordinate_px for p in points)
        if (len(set(sites)) != len(sites) or not set(sites).issubset(limits)
                or independent_spatial_support_count(traces, sites) != SPATIAL_SUPPORT_REGION_COUNT
                or any(p.polarity != edge.polarity for p in points)):
            return None
        for p in points:
            limits[p.trace_coordinate_px].append(p.physical_position_interval_px)
        distance = max(sites[0]-span.minimum, span.maximum-sites[-1],
                       max((b-a)/2 for a, b in zip(sites, sites[1:])))
        cap = max(SPEC.maximum_measurable_line_angle_degrees, abs(angles.minimum), abs(angles.maximum))
        reach = max(reach, distance*math.tan(math.radians(cap)))
    bands = []
    for trace, intervals in limits.items():
        ordered = sorted(intervals, key=lambda v: v.minimum)
        low, high = ordered[0].minimum, ordered[0].maximum
        for v in ordered[1:]:
            if v.minimum > high + local:
                return None
            high = max(high, v.maximum)
        bands.append((trace, math.floor(low+.5)-gap, math.ceil(high+.5)+gap))
    # Include the full response width and both guard strips, even at the
    # least sampled alias. This bound is additional to native projections.
    return tuple(bands), FiniteInterval(min(x for _, x, _ in bands)-.5-reach,
                                        max(y for _, _, y in bands)-.5+reach)


def _verified_flanks(patches, references, dark):
    # Both kernel widths and both material references must agree at every
    # station. The observations describe one wall, never independent votes.
    mid, local = patches.shape[3]//2, patches.shape[2]
    for reference in references:
        r = reference.radius_px
        planes = np.asarray(reference.planes)
        rays = np.median(patches[:, :, :, mid-r:mid+r+1], axis=3)
        for width in (local//2, local):
            left = np.median(rays[:, 0, -width:], axis=1)
            right = np.median(rays[:, 1, :width], axis=1)
            stock, photo = (right, left) if dark else (left, right)
            inside = _distance(stock, planes)
            if (np.any(inside > NATIVE_CODE) or np.any(_distance(photo, planes)-inside <= NATIVE_CODE)
                    or np.any(photo.sum(axis=1) <= stock.sum(axis=1))):
                return False
    return True


def measure_flanks(pixels, ordinal, dark, aliases, edges, raw, span, own, opposite, faces, references,
                   gap, local, shape, current, witness, work, *, replay):
    """Bound extra angular search only inside an independently confirmed separator."""
    if (len(references) != 2 or any(x is None for x in references)
            or not 0 < references[0].radius_px < references[1].radius_px or local < 2
            or not aliases or len(own) < SPATIAL_SUPPORT_REGION_COUNT or len(own) != len(opposite)
            or any(edges[k].physical_line_region is None for k in aliases)):
        return None
    # Bound the plan before traversing original transitions or line regions.
    t = len(own)
    n = 1 + t + sum(1+len(face.samples) for face in faces) + sum(1+len(edges[k].transition_ids)
        + len(edges[k].physical_line_region.vertices) for k in aliases)
    visits = 4096 + 512*n*(1+n.bit_length())
    temporary = 8192 + 2048*n
    stage = NativeCompartmentStage.GUARDED_FLANKS
    if (visits > work.remaining_visits or temporary > work.remaining_bytes
            or not work.reserve(stage, visits, temporary)):
        return None
    # Require a wider side under every measured pair of ends. Neither
    # a central estimate nor the search envelope decides the direction.
    twice = current.minimum + current.maximum
    if dark:
        imbalance = twice-max(b.maximum for _, b in own)-max(b.minimum for _, b in own)-2*gap
    else:
        imbalance = min(b.maximum for _, b in own)+min(b.minimum for _, b in own)-2*gap-twice
    if imbalance <= 0:
        return None
    plan = _flank_envelope(aliases, edges, raw, span, own, faces, dark, gap, local)
    if plan is None:
        return None
    bands, reach = plan
    hull = _native_face_hull(aliases, dark, edges, raw, span, flank_reach=reach)
    if hull is None:
        return None
    if dark:
        candidate = max(witness.maximum, hull.maximum+gap, current.maximum-imbalance)
        if not current.minimum < candidate < current.maximum:
            return None
    else:
        candidate = min(witness.minimum, hull.minimum-gap, current.minimum+imbalance)
        if not current.minimum < candidate < current.maximum:
            return None
    radius = references[1].radius_px
    for (trace, low, high), (other, extent) in zip(bands, opposite, strict=True):
        # Leave a separate full kernel and transition margin for the
        # opposing photo. A read may never straddle the other wall.
        if (trace != other or not radius <= trace < shape[1]-radius
                or low-local < 0 or high+local > shape[0]
                or (high-.5+2*local+gap > extent.minimum if dark
                    else low-.5-2*local-gap < extent.maximum)):
            return None
    size = (t, 2, local, 2*radius+1, 3)
    pixels_read = math.prod(size[:-1])
    facets = sum(len(x.planes) for x in references)
    visits = 8192 + 256*pixels_read + 512*t*facets
    retained = 4096 + 16*pixels_read + 512*(t+len(aliases))
    peak = temporary + retained + 256*pixels_read + 512*t*facets
    if (visits > work.remaining_visits or peak > work.remaining_bytes
            or not work.reserve(stage, visits, peak, retain=retained)):
        return None
    if pixels is None:
        if replay is None or len(replay.original_rgb_hex) != 4*math.prod(size):
            raise ValueError("guarded flanks lost their original RGB samples")
        patches = np.frombuffer(bytes.fromhex(replay.original_rgb_hex), dtype="<u2").reshape(size)
    else:
        patches = np.empty(size, dtype=np.uint16)
        for i, (trace, low, high) in enumerate(bands):
            patches[i, 0] = pixels[low-local:low, trace-radius:trace+radius+1]
            patches[i, 1] = pixels[high:high+local, trace-radius:trace+radius+1]
    limit = candidate if _verified_flanks(patches, references, dark) else None
    return GuardedFlankRead(ordinal, dark, aliases, bands, patches.astype("<u2", copy=False).tobytes().hex(), limit)
