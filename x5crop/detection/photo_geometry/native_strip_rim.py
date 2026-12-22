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
from .native_rim_types import NativeApertureRimContact, NativeRimRayPair, NativeRimRead, RimSpectrum
from .native_separated_rim import _Rim, _transverse_chord_height, _transverse_chords, consistent_rim_height


def _departure(pixels, floor, ceiling):
    outside = ((pixels >= floor) & (pixels <= ceiling)).reshape(len(pixels), -1).all(axis=1)
    return len(pixels) if outside.all() else int(outside.argmin())


def _profile(patch, plan, floor, hull):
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
    return rows, stock, distance, offset, first


def _levels(rows, first, last, window, floor):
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
    return dark, light


def _plateau(profile, plan, floor):
    rows, stock, distance, offset, first = profile
    local, _, gap = plan.kernels
    window = math.ceil(local/gap)
    last = first+int(stock[first:].argmin())
    levels = _levels(rows, first, last, window, floor)
    if levels is None:
        return None
    dark, light = levels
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


def _combine(readings, plan, high):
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


def _spectral_plateau(profile, plan, floor, reference):
    """Test the first sustained colour change against the donor at this very scale."""
    rows, stock, _, offset, first = profile
    local, broad, gap = plan.kernels
    window = math.ceil(local/gap)
    wide = math.ceil(broad/gap)
    distance = _distance(rows, reference)
    changed = distance[first:] > NATIVE_CODE
    departures = np.flatnonzero(changed[:-1] & changed[1:])
    if not departures.size:
        return None
    last = first+int(departures[0])
    end = last+2*window
    if (last-first < window or wide > 2*window or end > len(rows)
            or not stock[first:last].all() or distance[last-1] > NATIVE_CODE
            or np.any(distance[last:last+wide] <= NATIVE_CODE) or np.any(distance[last:end] <= 0)):
        return None
    levels = _levels(rows, first, last, window, floor)
    if levels is None:
        return None
    dark, light = levels
    blocks = rows[last-window:end].reshape(3, window, 3)
    medians = _distance(np.median(blocks, axis=1), reference)
    scene = rows[last:end]
    if medians[0] != 0 or np.any(medians[1:] <= NATIVE_CODE):
        return None
    # A dark image can lose red while gaining green and blue. The
    # *same* channel must stay above the stock on both entire footprints.
    lo = (last+offset)*gap
    limits = (first+offset)*gap, lo, FiniteInterval(lo-(gap+1)*.5, lo+(gap-1)*.5)
    return limits, rows[:window], rows[last-window:last], scene, scene.min(axis=0)-dark, light-scene


def _colour_separation(readings):
    # Usually all three channels lie below the local scanner palette. A
    # highlight can reach ONE of them. In that case a common rising
    # channel must prove the opposite colour order to the scanner, and
    # lie outside every mixture of the local scanner and the stock.
    clearance = np.minimum(*(r[5].min(axis=0) for r in readings))
    bright = np.flatnonzero(clearance <= NATIVE_CODE)
    if len(bright) > 1:
        return None
    contrast = np.minimum(*(r[4] for r in readings))
    if not bright.size:
        return np.minimum(contrast, clearance.min()), None
    i = int(bright[0])
    contrast = np.minimum(contrast, np.delete(clearance, i).min())
    contrast[i] = 0
    for _, prefix, film, scene, _, left in readings:
        reached = scene[left[:, i] <= NATIVE_CODE]
        if len(reached):
            order = (prefix-prefix[:, i:i+1]).min(axis=0)
            base = np.maximum(0, (film[:, i:i+1]-film).max(axis=0))
            reversed_order = (reached[:, i:i+1]-reached).min(axis=0)-base
            # The difference of two channels carries both code uncertainties.
            contrast = np.minimum(contrast, .5*np.minimum(order, reversed_order))
    return contrast, i


def _contact(pixels, plan, floor, hull, high, x, spectra, evidence):
    mid = pixels.shape[1]//2
    radius = (plan.kernels[0]-1)//2
    profiles = tuple(_profile(area, plan, floor, hull) for area in (pixels[:, mid-radius:mid+radius+1], pixels))
    if any(profile is None for profile in profiles):
        return None
    original = _combine(tuple(_plateau(p, plan, floor) for p in profiles), plan, high)
    if not spectra:
        return original
    readings = tuple(_spectral_plateau(p, plan, floor, plane) for p, plane in zip(profiles, spectra, strict=True))
    if any(r is None for r in readings):
        return original
    separation = _colour_separation(readings)
    if separation is None:
        return original
    contrast, bright = separation
    channels = tuple(map(int, np.flatnonzero(contrast > NATIVE_CODE)))
    if not channels:
        return original
    measured = _combine(tuple((*r[0], float(contrast.max())) for r in readings), plan, high)
    if measured is None:
        return original
    conflict = False
    result = measured
    if original is not None:
        a, b = measured.position_px, original.position_px
        start = max(original.material_run[0], measured.material_run[0])
        past = min(original.material_run[1], measured.material_run[1])
        conflict = max(a.minimum, b.minimum) > min(a.maximum, b.maximum) or past-start < plan.kernels[0]
        if not conflict:
            result = NativeApertureRimContact(FiniteInterval(min(a.minimum, b.minimum), max(a.maximum, b.maximum)),
                (start, past), (), min(original.minimum_signed_contrast, measured.minimum_signed_contrast))
    evidence.append(RimSpectrum(x, high, channels, bright, measured, original, conflict))
    return None if conflict else result


def _read_side(source, x, high, plan, floor, hull, work, saved, spectra, evidence):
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
    facets = sum(map(len, spectra))
    if spectra:
        cost += 8192+128*(bins+3)*(facets+16)
        keep += 4096
    space = keep+32768+192*sites+128*bins*(len(hull)+facets)
    if not work.reserve(Stage.STOCK_OPTICAL_RIM, cost, space, retain=keep):
        return NativeRimRead(encoded, '', None, budget_limited=True)
    if source is None:
        patch = _read_rgb(saved.original_patch_hex, (past, 2*radius+1))
        if not np.array_equal(patch[:, radius], column[:past]):
            raise ValueError("strip rim changed the original centre of its broad footprint")
    else:
        patch = oriented[x-radius:x+radius+1, :past].transpose(1, 0, 2)
    contact = _contact(patch, plan, floor, hull, high, x, spectra, evidence)
    return NativeRimRead(encoded, _rgb_bytes(patch), contact)


def _bracketed_field(group, witnesses):
    """Require original texture in both outer thirds, in the same transverse region."""
    from .model import spatial_support_region_index

    sides = [set(), set()]
    for box, region, _ in witnesses:
        if not group[0] <= box.top-.5 < box.bottom-.5 <= group[-1]:
            continue
        sector = spatial_support_region_index((group[0], group[-1]), box.top-.5)
        if sector != spatial_support_region_index((group[0], group[-1]), box.bottom-.5):
            continue
        if sector == 0:
            sides[0].add(region)
        elif sector == SPATIAL_SUPPORT_REGION_COUNT-1:
            sides[1].add(region)
    return not sides[0].isdisjoint(sides[1])


def _measure_cell(source, ordinal, group, extra, plan, floor, hull, template, work, saved, spectra, *,
                  inner_only, bracketed=False):
    rays = []
    evidence = []
    for i, x in enumerate(group+extra):
        prior = saved[i] if source is None and i < len(saved) else None
        if source is None and (prior is None or prior.trace != x):
            raise ValueError("ordered strip changed its original or supplemental height rays")
        top = _read_side(source, x, False, plan, floor, hull, work, None if prior is None else prior.top, spectra, evidence)
        bottom = _read_side(source, x, True, plan, floor, hull, work, None if prior is None else prior.bottom, spectra, evidence)
        rays.append(NativeRimRayPair(x, top, bottom))
        if top.budget_limited or bottom.budget_limited:
            break
        if not inner_only and not bracketed and i < len(group) and (top.contact is None or bottom.contact is None):
            # Neither end can be extrapolated, nor can denser sampling
            # replace failed original observations.
            if (i in (0, len(group)-1)
                    or sum(r.top.contact is None for r in rays) > SPEC.maximum_missing_lattice_steps
                    or sum(r.bottom.contact is None for r in rays) > SPEC.maximum_missing_lattice_steps):
                break
    original, supplemental = tuple(rays[:len(group)]), tuple(rays[len(group):])
    height = None
    if not inner_only and len(supplemental) == len(extra) and extra and not any(item.conflict for item in evidence):
        positions = tuple(sorted(group+extra))
        paired = tuple(r.trace for r in rays if r.top.contact and r.bottom.contact)
        # A bracketed field can measure H without locating the two ends.
        # Supplemental readings cannot replace the original pair on either side.
        mid = (group[0]+group[-1])*.5
        both = not bracketed or all(any(r.top.contact and r.bottom.contact
            and sign*(r.trace-mid) > plan.kernels[2]+.5 for r in original) for sign in (-1, 1))
        if both and broad_material_trace_support_qualified(positions, paired):
            height = _transverse_chord_height(original, supplemental, template, plan)
    return NativeRimHeightAttempt(ordinal, original, height, supplemental, tuple(evidence))


def measure_strip_rim(source, shape, query, template, traces, partition, walls, hull, work, saved, *, spectra=(),
                      partial_gap=None, inner_only=False, closing_cells=None):
    """All independently enclosed interiors are considered. No template position is a measurement."""
    if (not traces or template.frame_height_px is None
            or len(walls)+1+int(partial_gap is not None) != len(partition.compartments)
            or len(walls) < 2 or template.direction != 1):
        return None
    if partial_gap is not None and (
            not 1 <= partial_gap.ordinal < len(partition.compartments)
            or tuple((w.first, w.first+len(w.material)) for w in walls) != partial_gap.cores):
        return None
    if closing_cells is not None and (not closing_cells or inner_only or not partial_gap
            or partial_gap.closing is None or len(spectra) != 2):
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
        if partial_gap is not None and part.ordinal in (partial_gap.ordinal, partial_gap.ordinal+1):
            continue
        span = part.source_normal_extent_px
        if closing_cells is not None:
            # Include both *whole* registered wall fields. A wall or a
            # shared scene cell at the interrupted gap cannot furnish H.
            j = part.ordinal-2-int(part.ordinal > partial_gap.ordinal)
            left, right = partial_gap.cores[j:j+2]
            span = FiniteInterval(min(left[0]-.5, span.minimum), max(right[1]-.5, span.maximum))
        group = tuple(x for x in traces if span.maximum-width+guard < x < span.minimum+width-guard)
        if len(group) < 2*SPATIAL_SUPPORT_REGION_COUNT or group[0] < radius or group[-1]+radius >= shape[0]:
            continue
        if closing_cells is not None:
            checks = 1024+64*(1+len(group))*(1+len(part.witness_indices)+len(partition.unassigned))
            if not work.reserve(Stage.STOCK_OPTICAL_RIM_PLAN, checks, 8192+512*len(part.witness_indices)):
                return NativeRimHeightRead(tuple(attempts), (), None)
            if (any(part.ordinal in u.intersected_ordinals for u in partition.unassigned)
                    or not _bracketed_field(group, (closing_cells[i] for i in part.witness_indices))):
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
        attempt = _measure_cell(source, part.ordinal, group, extra, plan, floor, hull, template, work, recorded, spectra,
                                inner_only=inner_only, bracketed=closing_cells is not None)
        attempts.append(attempt)
        if (any(r.top.budget_limited or r.bottom.budget_limited for r in attempt.original_rays+attempt.supplemental_rays)
                or any(item.conflict for item in attempt.spectra)):
            return NativeRimHeightRead(tuple(attempts), (), None)
    return consistent_rim_height(query, attempts, "closing-rim" if closing_cells is not None else "strip-rim")
