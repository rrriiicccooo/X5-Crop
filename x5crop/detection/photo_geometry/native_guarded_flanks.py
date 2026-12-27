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
from .native_photo_material_membership import _unpack
from .template_photo_support import native_sequence_projection


@dataclass(frozen=True, slots=True)
class GuardedFlankRead:
    divider_ordinal: int
    increasing_side_dark: bool
    original_edge_ids: tuple[ObservationId, ...]
    trace_limits: tuple[tuple[int, int, int], ...]
    original_rgb_hex: str
    protected_limit_px: float | None
    prior_projection_limit_px: float | None = None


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


def _stock_windows(material, local):
    """Every window on every trace must belong predominantly to the same connected stock."""
    if len(material) < local:
        return False
    counts = np.zeros((len(material)+1, *material.shape[1:]), dtype=np.int64)
    np.cumsum(material, axis=0, out=counts[1:])
    return all(np.all(counts[k:] - counts[:-k] > k//2) for k in (local//2, local))


def _stock_projection_limit(divider, dark, aliases, edges, span, bands, reach, opposite, gap, local,
                            shape, previous, stop, work):
    """Test just the extra offset × tilt combinations against the certified material field."""
    if divider is None:
        return previous
    # Keep both error axes, all joint vertices, and the complete measured
    # transition band with the worst unsampled reach of any of its edges.
    cap = SPEC.maximum_measurable_line_angle_degrees
    limits = [reach]
    for key in aliases:
        edge = edges[key]
        angle = edge.full_direction_interval_degrees
        fit = edge.fit_direction_interval_degrees
        if (fit is None or edge.position_protection_interval_px is None
                or not span.contains(edge.reference_trace_px)
                or not angle.minimum <= fit.minimum <= fit.maximum <= angle.maximum):
            return previous
        cap = max(cap, abs(angle.minimum), abs(angle.maximum))
        for position, direction in ((edge.fit_position_interval_px, angle),
                                    (edge.full_position_interval_px, fit),
                                    (edge.effective_full_position_interval_px, fit),
                                    (edge.position_protection_interval_px, fit)):
            limits.append(native_sequence_projection(position, direction, edge.reference_trace_px,
                                                      edge.physical_line_region, span))
    # A line outside the surveyed traces must still pass the nearest
    # measured trace within this distance. Include that entire sweep.
    start, end = bands[0][0], bands[-1][0]
    tail = math.tan(math.radians(cap))*max(start-span.minimum, span.maximum-end)
    if dark:
        inner = max(stop, max(b.maximum for b in limits)+gap)
        shift = math.floor(previous-inner)
        near, far = previous-shift-gap-tail, previous
    else:
        inner = min(stop, min(b.minimum for b in limits)-gap)
        shift = math.floor(inner-previous)
        near, far = previous, previous+shift+gap+tail
    if shift < 1:
        return previous
    first, past = divider.plan.read_interval
    low, high = math.floor(near)-local//2, math.ceil(far)+local//2+1
    if (not first <= low < high <= past
            or (high-.5+gap > min(b.minimum for _, b in opposite) if dark
                else low-.5-gap < max(b.maximum for _, b in opposite))):
        return previous
    bridges = tuple((trace, right, high) if dark else (trace, low, left) for trace, left, right in bands)
    if any(not first <= a < b <= past or b-a < local for _, a, b in bridges):
        return previous
    # Decode once. Only the swept rectangle and its individual links to
    # the signed contacts enter the two rolling sums, including failed reads.
    sites = (past-first)*shape[1]
    tested = (high-low)*(end-start+1) + sum(b-a for _, a, b in bridges)
    visits = 4096 + 8*sites + 48*tested + 512*len(bridges)
    temporary = 8192 + 4*sites + 48*tested + 512*len(bridges)
    if (visits > work.remaining_visits or temporary > work.remaining_bytes
            or not work.reserve(NativeCompartmentStage.GUARDED_FLANKS, visits, temporary)):
        return previous
    stock = _unpack(divider.material_mask_hex, (past-first, shape[1]))
    if not _stock_windows(stock[low-first:high-first, start:end+1], local):
        return previous
    # Do not bridge a second feature between this strip and a measured
    # stock flank. The mask excludes artificial joins to the scanner rails.
    for trace, a, b in bridges:
        if not _stock_windows(stock[a-first:b-first, trace], local):
            return previous
    return previous-shift if dark else previous+shift


def measure_flanks(pixels, ordinal, dark, aliases, edges, raw, span, own, opposite, faces, references,
                   gap, local, shape, current, witness, work, *, divider=None, replay):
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
    limit = prior = None
    if _verified_flanks(patches, references, dark):
        stop = (max(witness.maximum, current.maximum-imbalance) if dark
                else min(witness.minimum, current.minimum+imbalance))
        limit = _stock_projection_limit(divider, dark, aliases, edges, span, bands, reach, opposite, gap,
                                         local, shape, candidate, stop, work)
        if limit != candidate:
            prior = candidate
    return GuardedFlankRead(ordinal, dark, aliases, bands, patches.astype("<u2", copy=False).tobytes().hex(),
                            limit, prior)
