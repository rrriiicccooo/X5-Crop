"""Check an unconfirmed side of a through-going separator on the original raster.

This reads the existing compartment contour, never a search around a proposed
crop. It can bound excess partition coverage but cannot grant an edge role.
"""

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
from .native_photo_material_membership import _unpack
from .robust_line_fit import intersect_physical_line_regions, physical_line_region_in_slopes


@dataclass(frozen=True, slots=True)
class GuardedContourRead:
    divider_ordinal: int
    increasing_side_dark: bool
    trace_cuts: tuple[tuple[int, int], ...]
    original_edge_ids: tuple[ObservationId, ...]
    original_rgb_hex: str
    matching_edge_ids: tuple[ObservationId, ...]
    protected_limit_px: float | None


def _registered_contacts(cuts, aliases, edges, raw, gap, slope):
    # Compare one and the same straight edge to every measured cut. No
    # adaptive choice of the best trace, lateral shift or second-best peak.
    intervals = {t: FiniteInterval(c-.5-gap, c-.5+gap) for t, c in cuts}
    traces = tuple(intervals)
    line = physical_line_region_in_slopes(tuple(intervals.items()), FiniteInterval(-slope, slope),
                                          .5*(traces[0]+traces[-1]))
    if line is None:
        return ()
    result = []
    for key in aliases:
        edge = edges[key]
        samples = tuple(raw[k] for k in edge.transition_ids)
        original = tuple(s.trace_coordinate_px for s in samples)
        if (len(set(original)) != len(samples) or not set(original).issubset(intervals)
                or independent_spatial_support_count(traces, original) != SPATIAL_SUPPORT_REGION_COUNT):
            continue
        if any(s.physical_position_interval_px.maximum < intervals[s.trace_coordinate_px].minimum
               or s.physical_position_interval_px.minimum > intervals[s.trace_coordinate_px].maximum for s in samples):
            continue
        joint = intersect_physical_line_regions(line, edge.physical_line_region)
        link = edge.sequence_connection_constraint
        if joint is not None and link is not None:
            joint = intersect_physical_line_regions(joint, link.original_physical_line_region)
            if joint is not None:
                joint = intersect_physical_line_regions(joint, link.physical_line_region)
        if joint is not None:
            result.append(key)
    return tuple(result)


def _signed_contacts(patches, references, gap, local, dark):
    # All scales see the exact same cut, on the original sweep. Reverse
    # the normal only, so the stock always precedes its own photograph.
    if dark:
        patches = patches[:, ::-1]
    mid, center = patches.shape[1]//2, patches.shape[2]//2
    raw = patches[:, mid-gap:mid+gap, center-1:center+2]
    if np.any(np.median(raw[:, gap:], axis=(1, 2)) <= np.median(raw[:, :gap], axis=(1, 2))):
        return False
    for ref in references:
        radius = ref.radius_px
        planes = np.asarray(ref.planes)
        rays = np.median(patches[:, :, center-radius:center+radius+1], axis=2)
        for kernel in (local//2, local):
            stock = np.median(rays[:, mid-gap-kernel:mid-gap], axis=1)
            photo = np.median(rays[:, mid+gap:mid+gap+kernel], axis=1)
            inside = _distance(stock, planes)
            if np.any(inside > NATIVE_CODE) or np.any(_distance(photo, planes) - inside <= NATIVE_CODE):
                return False
    return True


def _continuous_contact(mask, first, cuts, gap, half, dark):
    for trace, cut in cuts:
        offset = cut-first
        local = mask[offset-gap-half:offset+gap+half, trace-1:trace+2]
        if dark:
            local = local[::-1]
        mid = gap+half
        if (not np.any(local[mid-1] & ~local[mid])
                or 2*int(local[:half].sum()) <= 3*half
                or 2*int(local[-half:].sum()) >= 3*half):
            return False
    return True


def measure_guarded_contour(pixels, divider, ordinal, dark, left, right, span, original, hull,
                            edges, raw, references, gap, local, shape, work, *, replay):
    """The existing opposite face must already cover every registered trace."""
    length, width = shape
    first, past = divider.plan.read_interval
    aliases = divider.plan.left_ids if dark else divider.plan.right_ids
    if (not aliases or len(references) != 2 or any(ref is None for ref in references)
            or not 0 < references[0].radius_px < references[1].radius_px or not 0 < gap < local//2):
        return None
    radius = references[1].radius_px
    if (hull.maximum + gap >= original.maximum if dark else hull.minimum - gap <= original.minimum):
        return None
    trace_count = len(left.original_trace_bounds)
    # Only account for the optional work if it fits alongside all prior
    # stock, photos, contact profiles and prefix reads. A miss is charged.
    vertices = 0
    for key in aliases:
        edge = edges[key]
        vertices += len(edge.physical_line_region.vertices) + len(edge.transition_ids)
        link = edge.sequence_connection_constraint
        if link is not None:
            vertices += len(link.original_physical_line_region.vertices) + len(link.physical_line_region.vertices)
    facets = sum(len(ref.planes) for ref in references)
    sites = (past-first)*width
    pixels_read = trace_count * 2*(local+gap) * (2*radius+1)
    visits = (8192 + 12*sites + 128*pixels_read + 512*trace_count*facets
              + 512*(trace_count+vertices+1)**2)
    retain = 8192 + 16*pixels_read + 512*(trace_count+len(aliases))
    peak = retain + 8*sites + 128*pixels_read + 512*trace_count*facets + 2048*(vertices+trace_count)
    if (visits > work.remaining_visits or peak > work.remaining_bytes
            or not work.reserve(NativeCompartmentStage.GUARDED_CONTOUR, visits, peak, retain=retain)):
        return None
    cuts = []
    for (t, a), (u, b) in zip(left.original_trace_bounds, right.original_trace_bounds, strict=True):
        at = a.maximum if dark else b.minimum
        cut = math.ceil(at)
        if (t != u or not radius <= t < width-radius or cut-.5 != at or not span.contains(t)
                or b.minimum-a.maximum < 2*(local+gap)
                or not first+gap+local//2 <= cut <= past-gap-local//2
                or not local+gap <= cut <= length-local-gap):
            return None
        cuts.append((t, cut))
    cuts = tuple(cuts)
    if (not cuts or tuple(sorted(set(t for t, _ in cuts))) != tuple(t for t, _ in cuts)
            or cuts[0][0] + 2*radius >= cuts[-1][0]):
        return None
    mask = _unpack(divider.material_mask_hex, (past-first, width))
    if not _continuous_contact(mask, first, cuts, gap, local//2, dark):
        return None
    slope = math.tan(math.radians(SPEC.maximum_measurable_line_angle_degrees))
    matched = _registered_contacts(cuts, aliases, edges, raw, gap, slope)
    if not matched:
        return None
    patch_shape = (trace_count, 2*(local+gap), 2*radius+1, 3)
    if pixels is None:
        if replay is None or len(replay.original_rgb_hex) != 4*math.prod(patch_shape):
            raise ValueError("guarded separator contour lost the original RGB reads")
        patches = np.frombuffer(bytes.fromhex(replay.original_rgb_hex), dtype="<u2").reshape(patch_shape)
    else:
        patches = np.stack([pixels[c-local-gap:c+local+gap, t-radius:t+radius+1] for t, c in cuts])
    limit = None
    if _signed_contacts(patches, references, gap, local, dark):
        # Keep the full native hull, including unmatched aliases. Beyond
        # the end rays extend the entire measured band in both directions.
        reach = slope*max(0., cuts[0][0]-span.minimum, span.maximum-cuts[-1][0])
        if dark:
            limit = max(hull.maximum, max(c for _, c in cuts)-.5+gap+reach)+gap
        else:
            limit = min(hull.minimum, min(c for _, c in cuts)-.5-gap-reach)-gap
    return GuardedContourRead(ordinal, dark, cuts, aliases, patches.astype("<u2", copy=False).tobytes().hex(),
                              matched, limit)
