"""Resolve the first stock-to-scene departure inside an ordered pair of optical walls."""

import math

import numpy as np

from ...domain import FiniteInterval
from .broad_material_transition_measurement import broad_material_trace_support_qualified
from .model import NATIVE_CODE, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC, SPATIAL_SUPPORT_REGION_COUNT
from .native_aperture_rim import NativeRimHeightAttempt, NativeRimHeightRead
from .native_clipped_optical_ordinals import _read_rgb, _rgb_bytes
from .native_compartment_work import NativeCompartmentStage as Stage
from .native_film_material import _distance
from .native_rim_types import NativeApertureRimContact, NativeRimRayPair, NativeRimRead
from .native_separated_rim import _Rim, _transverse_chord_height, _transverse_chords, consistent_rim_height


def _departure(pixels, floor, ceiling):
    outside = ((pixels >= floor) & (pixels <= ceiling)).reshape(len(pixels), -1).all(axis=1)
    return len(pixels) if outside.all() else int(outside.argmin())


def _plateau(patch, plan, floor, hull):
    local, broad, gap = plan.kernels
    window = math.ceil(local/gap)
    # No local edge search from the interior. The complete literal prefix
    # precedes the first film read at each of the two spatial scales.
    edge = _departure(patch, floor, plan.exterior_ceiling) // gap
    if edge*gap < broad:
        return None
    offset = edge-window
    past = min(len(patch)//gap, edge+math.ceil((3*broad+2*gap)/gap))
    area = patch[offset*gap:past*gap]
    rows = np.median(area.reshape(past-offset, gap*area.shape[1], 3), axis=1)
    distance = _distance(rows, hull)
    stock = (distance == 0) & (rows > NATIVE_CODE).all(axis=1)
    starts = np.flatnonzero(stock[window:])
    if not starts.size or int(starts[0])*gap > 2*broad:
        return None
    first = window+int(starts[0])
    last = first+int(stock[first:].argmin())
    if last-first < window:
        return None
    film, fringe = rows[first:last], rows[window:first]
    transition = np.flatnonzero(np.any(2*fringe <= film.max(axis=0)+NATIVE_CODE+floor, axis=1))
    if (np.any(film >= floor-NATIVE_CODE)
            or transition.size and (len(fringe)-transition[0] > window
                or np.any(np.all(fringe[transition[0]:] >= floor, axis=1)))):
        return None
    # A bright image may exceed the global minimum of the scanner rails.
    # Require the ENTIRE new run to separate from the scanner at this
    # very ray and from both the film plateau and its measured colour hull.
    dark = film[-window:].max(axis=0)
    light = rows[:window].min(axis=0)
    for start in range(last, last+3):
        end = start+2*window
        if end > len(rows) or stock[last:start].any():
            return None
        scene = rows[start:end]
        contrast = min(float((scene.min(axis=0)-dark).min()), float((light-scene.max(axis=0)).min()))
        if contrast > NATIVE_CODE and np.all(distance[start:end] > NATIVE_CODE):
            break
    else:
        return None
    # RGB channels need not cross in the same bin. A reversal, a second
    # plateau or a missing signed transition cannot be bridged.
    delta = np.diff(rows[last-1:start+1], axis=0)
    if (np.any(delta < -NATIVE_CODE) or np.any(delta.max(axis=0) <= NATIVE_CODE)
            or np.any(delta.max(axis=1) <= NATIVE_CODE)):
        return None
    lo, hi = (last+offset)*gap, (start+offset)*gap
    return ((first+offset)*gap, lo, FiniteInterval(lo-(gap+1)*.5, hi+(gap-1)*.5), contrast)


def _contact(pixels, plan, floor, hull, high):
    mid = pixels.shape[1]//2
    radius = (plan.kernels[0]-1)//2
    readings = (_plateau(pixels[:, mid-radius:mid+radius+1], plan, floor, hull),
                _plateau(pixels, plan, floor, hull))
    if any(r is None for r in readings):
        return None
    a, b = readings
    first, past = max(a[0], b[0]), min(a[1], b[1])
    if (past-first < plan.kernels[0] or max(a[2].minimum, b[2].minimum) > min(a[2].maximum, b[2].maximum)):
        return None
    low, upper = min(a[2].minimum, b[2].minimum), max(a[2].maximum, b[2].maximum)
    if high:
        low, upper = plan.length-1-upper, plan.length-1-low
    return NativeApertureRimContact(FiniteInterval(low, upper), (first, past), (), min(a[3], b[3]))


def _read_side(source, x, high, plan, floor, hull, work, saved):
    local, broad, gap = plan.kernels
    radius = (broad-1)//2
    depth = plan.depth
    keep = 4096+12*depth
    if not work.reserve(Stage.STOCK_OPTICAL_RIM_PLAN, 4096+64*depth, keep+128*depth, retain=keep):
        return NativeRimRead('', '', None, budget_limited=True)
    if source is None:
        if saved is None:
            raise ValueError("strip rim lost its original scanner column")
        column = _read_rgb(saved.original_column_hex, (depth,))
    else:
        oriented = source[:, ::-1] if high else source
        column = oriented[x, :depth]
    encoded = _rgb_bytes(column)
    edge = _departure(column, floor, plan.exterior_ceiling)
    if not broad <= edge < depth:
        return NativeRimRead(encoded, '', None)
    past = min(depth, edge+3*broad+3*gap)
    sites = (2*radius+1)*past
    bins = math.ceil(local/gap)+math.ceil((3*broad+2*gap)/gap)
    keep = 4096+12*sites
    # Prefix comparisons cover every original pixel. Only the bounded
    # region on both sides of that first exit needs order statistics.
    cost = 8192+64*sites+320*bins*gap*(2*radius+1)+bins*(512+128*len(hull))
    if not work.reserve(Stage.STOCK_OPTICAL_RIM, cost, keep+32768+192*sites+128*bins*len(hull), retain=keep):
        return NativeRimRead(encoded, '', None, budget_limited=True)
    if source is None:
        patch = _read_rgb(saved.original_patch_hex, (past, 2*radius+1))
        if not np.array_equal(patch[:, radius], column[:past]):
            raise ValueError("strip rim changed the original centre of its broad footprint")
    else:
        patch = oriented[x-radius:x+radius+1, :past].transpose(1, 0, 2)
    return NativeRimRead(encoded, _rgb_bytes(patch), _contact(patch, plan, floor, hull, high))


def _measure_cell(source, ordinal, group, extra, plan, floor, hull, template, work, saved):
    rays = []
    for i, x in enumerate(group+extra):
        prior = saved[i] if source is None and i < len(saved) else None
        if source is None and (prior is None or prior.trace != x):
            raise ValueError("ordered strip changed its original or supplemental height rays")
        top = _read_side(source, x, False, plan, floor, hull, work, None if prior is None else prior.top)
        bottom = _read_side(source, x, True, plan, floor, hull, work, None if prior is None else prior.bottom)
        rays.append(NativeRimRayPair(x, top, bottom))
        if top.budget_limited or bottom.budget_limited:
            break
        if i < len(group) and (top.contact is None or bottom.contact is None):
            # Neither end can be extrapolated, nor can denser sampling
            # replace failed original observations.
            if (i in (0, len(group)-1)
                    or sum(r.top.contact is None for r in rays) > SPEC.maximum_missing_lattice_steps
                    or sum(r.bottom.contact is None for r in rays) > SPEC.maximum_missing_lattice_steps):
                break
    original, supplemental = tuple(rays[:len(group)]), tuple(rays[len(group):])
    height = None
    if len(supplemental) == len(extra) and extra:
        positions = tuple(sorted(group+extra))
        paired = tuple(r.trace for r in rays if r.top.contact and r.bottom.contact)
        if broad_material_trace_support_qualified(positions, paired):
            height = _transverse_chord_height(original, supplemental, template, plan)
    return NativeRimHeightAttempt(ordinal, original, height, supplemental)


def measure_strip_rim(source, shape, query, template, traces, partition, walls, hull, work, saved):
    """All independently enclosed interiors are considered. No template position is a measurement."""
    if (not traces or template.frame_height_px is None or len(walls)+1 != len(partition.compartments)
            or len(walls) < 2 or template.direction != 1):
        return None
    scale = query.trace_axis_scale_px_per_mm.maximum
    local, broad, gap = SPEC.local_window_px(scale), SPEC.broad_material_window_px(scale), SPEC.transition_gap_px(scale)
    depth = math.ceil((shape[1]-template.frame_height_px.minimum+broad)/gap)*gap
    if not 0 < gap < local < broad or depth < 2*broad or depth*2 >= shape[1]:
        return None
    n = len(walls)*(1+len(traces))
    if not work.reserve(Stage.STOCK_OPTICAL_RIM_PLAN, 8192+256*n, 16384+1024*n):
        return None
    sides = [side for wall in walls for side in wall.sides]
    floor = np.min([side.outward_rgb_minimum for side in sides], axis=0).astype(np.int32)
    ceiling = np.max([side.outward_rgb_maximum for side in sides], axis=0).astype(np.int32)+NATIVE_CODE
    plan = _Rim((local, broad, gap), depth, shape[1], tuple(map(int, ceiling)))
    radius = (broad-1)//2
    guard = radius+.5+shape[1]*.5*math.tan(math.radians(SPEC.maximum_measurable_line_angle_degrees))
    width = template.frame_width_px.minimum
    attempts = []
    for part in partition.compartments[1:-1]:
        span = part.source_normal_extent_px
        group = tuple(x for x in traces if span.maximum-width+guard < x < span.minimum+width-guard)
        if len(group) < 2*SPATIAL_SUPPORT_REGION_COUNT or group[0] < radius or group[-1]+radius >= shape[0]:
            continue
        size = 2*radius+1
        limit = 1+(group[-1]-group[0])//size
        if limit < len(group) or not work.reserve(Stage.STOCK_OPTICAL_RIM_PLAN,
                8192+256*limit**2, 16384+2048*limit, retain=4096):
            return None
        extra = _transverse_chords(group, size)
        if not extra:
            continue
        earlier = saved.attempts[len(attempts)] if saved and len(saved.attempts) > len(attempts) else None
        recorded = () if earlier is None else earlier.original_rays+earlier.supplemental_rays
        attempt = _measure_cell(source, part.ordinal, group, extra, plan, floor, hull, template, work, recorded)
        attempts.append(attempt)
        if any(r.top.budget_limited or r.bottom.budget_limited for r in attempt.original_rays+attempt.supplemental_rays):
            return NativeRimHeightRead(tuple(attempts), (), None)
    return consistent_rim_height(query, attempts, "strip-rim")
