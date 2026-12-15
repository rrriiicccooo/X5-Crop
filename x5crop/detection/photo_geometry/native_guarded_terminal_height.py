"""Measure an independently delimited terminal photo from the original scanner rails."""

import math

import numpy as np
from scipy.ndimage import label

from ...domain import FiniteInterval, ObservationId
from .model import NATIVE_CODE, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC
from .native_compartment_work import NativeCompartmentStage as Stage
from .native_contact_separator_model import NativeOpticalRailSide
from .native_exterior_contrast import outward_stock_contacts
from .native_film_material import _distance
from .native_guarded_raster_height import (
    GuardedRasterHeightAttempt, GuardedRasterHeightRead, GuardedRasterRailRead,
    _guarded_measured_rim_height, _rail_contact, _rim_ray, measured_rail_span,
)
from .native_optical_exterior import OpticalExteriorPlan
from .native_rim_types import NativeApertureRimContact, NativeRimRayPair


def _terminal_rail(rgb, join, exterior, kernels):
    """The terminal column must leave the same uninterrupted scanner background."""
    short, broad, gap = kernels
    lower = np.maximum(join.exterior_rgb_minimum, exterior.rgb_minimum).astype(np.int32) - NATIVE_CODE
    upper = np.minimum(join.exterior_rgb_maximum, exterior.rgb_maximum).astype(np.int32) + NATIVE_CODE
    departed = np.flatnonzero(np.any((rgb < lower) | (rgb > upper), axis=1))
    if not len(departed):
        return None
    depths = len(rgb) - outward_stock_contacts(rgb[::-1], short, broad, gap)
    valid = depths[depths - gap <= departed[0]]
    if not len(valid):
        return None
    near, far = int(valid.min()), int(valid.max())
    prefix = rgb[:near-gap]
    return NativeOpticalRailSide((near, far), len(prefix), tuple(map(int, prefix.min(axis=0))),
                                 tuple(map(int, prefix.max(axis=0))))


def _read_rail(pixels, guarded, high, side, kernels, work, saved, traces):
    from .native_clipped_optical_ordinals import _read_rgb, _rgb_bytes

    length, height = guarded.source_shape
    join = guarded.divider_reads[-1].joins[side]
    low = join.original_coordinate
    if low >= high:
        return None, None
    keep = 4096 + 24 * height
    front = guarded.terminal_reads[-1].front
    begin, past = front.plan.normal_interval
    shared = (past-begin) * len(traces)
    if not work.reserve(Stage.STOCK_OPTICAL_RIM_PLAN, 4096 + 256*height + 32*shared,
                        keep + 256*height + 24*shared, retain=keep):
        return None, None
    if pixels is None and saved is None:
        raise ValueError("terminal rim lost its original rail endpoints")
    left, first = _rail_contact(pixels, height, kernels, join, None if saved is None else saved.original_join_rgb[0])
    if pixels is None:
        right = saved.original_join_rgb[1]
        column = _read_rgb(right, (height // 2,))
    else:
        column = (pixels[::-1] if side else pixels)[:height // 2, high]
        right = _rgb_bytes(column)
    source = _read_rgb(front.relative_read.rgb_hex, (past-begin, len(traces)))
    for i, trace in enumerate(traces):
        row = height-1-trace if side else trace
        if row < len(column) and not np.array_equal(column[row], source[high-begin, i]):
            raise ValueError("terminal rail disagrees with the original end strip")
    last = _terminal_rail(column, join, front.exterior, kernels)
    if first is None or last is None:
        return GuardedRasterRailRead((left, right), ()), None
    span = FiniteInterval(low, high)
    plan = OpticalExteriorPlan(guarded.source_id, guarded.lane_id, guarded.width_axis, guarded.stock_band_id,
                               height, length, span, span, (), kernels, (first, last), 0)
    return measured_rail_span(pixels, plan, low, high, side, work, saved, (left, right))


def _spectral_cuts(profiles, ray, references, short, gap, floor):
    """Evaluate every complete window, retaining all cuts regardless of attachment."""
    cuts = np.arange(short, len(ray) - short + 1)
    strengths = np.full(len(cuts), np.inf)
    valid = np.ones(len(cuts), dtype=bool)
    literal = np.ones(len(cuts), dtype=bool)
    for index, rgb in enumerate((*profiles, ray)):
        for width in (gap, short):
            windows = np.lib.stride_tricks.sliding_window_view(rgb, width, axis=0)
            medians = np.median(windows, axis=-1)
            valid &= (medians[cuts] < floor).all(axis=1)
            if index < len(profiles):
                planes = references[index][1]
                distance = _distance(medians, planes)
                valid &= (distance[cuts-width] == 0.) & (distance[cuts] > NATIVE_CODE)
                strengths = np.minimum(strengths, distance[cuts])
        if index < len(profiles):
            rows = _distance(rgb, references[index][1])
            blocks = np.lib.stride_tricks.sliding_window_view(rows, gap)
            literal &= (blocks[cuts-gap] == 0.).all(axis=1) & (blocks[cuts] > NATIVE_CODE).all(axis=1)
    return cuts[valid], strengths[valid], literal[valid]


def terminal_rim_contact(column, patch, first, anchors, references, planes, plan, increasing, floor, work):
    """Require a four-connected path from every signed scanner cut to the original ray."""
    from .native_aperture_rim import native_rim_rgb_profiles

    short, broad, gap = plan.kernels
    radius = references[-1][0]
    depth = len(patch)
    overlap = min(len(column) - first, depth)
    if overlap <= 0 or not np.array_equal(column[first:first+overlap], patch[:overlap, radius]):
        raise ValueError("terminal rim changed the original rail column")
    if (radius < gap or first != min(anchors)-short-2*gap or first+depth != max(anchors)+3*broad
            or len(references) != 2 or not 0 < gap < short < broad):
        return None, False
    facets = sum(len(group) for _, group in references)
    sites = depth * (2*gap+1)
    visits = 8192 + (96+16*len(planes))*sites + 64*depth*(facets+6*short+2*radius+gap)
    scratch = 32768 + 128*depth*(2*radius+short+1) + (96+24*len(planes))*sites + 32*facets*depth
    if not work.reserve(Stage.STOCK_OPTICAL_RIM_CONNECTION, visits, scratch):
        return None, True
    profiles = native_rim_rgb_profiles(patch, references)
    cuts, strengths, literal = _spectral_cuts(profiles, patch[:, radius], references, short, gap, floor)
    if (not len(cuts) or cuts[-1]-cuts[0]+1 != len(cuts) or first+cuts[0] < max(anchors)+gap
            or first+cuts[-1] > min(anchors)+3*broad-short):
        return None, False
    if not work.reserve(Stage.STOCK_OPTICAL_RIM_CONNECTION, 4096 + 32*sites*len(cuts), scratch):
        return None, True
    raw = _distance(patch[:, radius-gap:radius+gap+1], planes) == 0.
    attached = []
    for at, measured in zip(cuts, literal, strict=True):
        # Label only the preceding material. The path cannot return through
        # another patch of stock colour inside the picture.
        components, _ = label(raw[:at])
        roots = set.intersection(*(set(components[a-first-gap:a-first+gap+1].flat) - {0} for a in anchors))
        if len(roots) != 1:
            continue
        root, = roots
        if (np.all(components[at-gap:at, gap] == root)
                and (not raw[at:at+gap, gap].any() or measured)):
            attached.append((int(np.nonzero(components == root)[0].min()), int(at)))
    if not attached:
        return None, False
    low, high = first + int(cuts[0]), first + int(cuts[-1])
    length = plan.source_normal_length
    interval = (FiniteInterval(length-high-1., length-low) if increasing else FiniteInterval(low-1., high))
    run = first + min(x for x, _ in attached), first + max(x for _, x in attached)
    return NativeApertureRimContact(interval, run, (), float(strengths.min())), False


def _supplement(rays, low, high, radius):
    steps = tuple(b.trace-a.trace for a, b in zip(rays, rays[1:]))
    if not steps or min(steps) < radius or max(steps)-min(steps) > 1 or radius <= 0:
        return ()
    missing = tuple(r.trace for r in rays if r.top.contact is None or r.bottom.contact is None)
    if (not missing or len(missing) == len(rays)
            or any(r.top.contact is None and r.bottom.contact is None for r in rays)):
        return ()
    original = {r.trace for r in rays}
    count = min(steps) // radius
    return tuple(sorted({t + j*radius for t in missing for j in range(-count, count+1)
                         if low <= t+j*radius <= high} - original))


def terminal_column(end, exterior):
    return math.floor((end.maximum + exterior.minimum) / 2)


def measure_guarded_terminal_height(pixels, guarded, query, edges, cross_traces, template, work, *, replay=None):
    """Read the last aperture only when two independent terminal widths are certified."""
    from .native_optical_compartments import optical_compartment_kernels

    width = guarded.terminal_width_evidence
    if width is None or guarded.face_read is None or guarded.direction != 1:
        return None
    refs = guarded.face_read.references
    if len(refs) != 2 or any(r is None for r in refs):
        return None
    kernels = optical_compartment_kernels(query)
    _, broad, gap = kernels
    radius = refs[-1].radius_px
    if not gap <= radius < broad:
        return None
    pair = width.pairs[-1]
    outer, = guarded.terminal_reads[-1].front.relative_read.associated_edges
    start = edges[pair.start_observation_id].effective_full_position_interval_px
    end = edges[pair.end_observation_id].effective_full_position_interval_px
    exterior = edges[outer].effective_full_position_interval_px
    if not start.maximum < end.minimum or end.maximum + 2*gap >= exterior.minimum:
        return None
    terminal = terminal_column(end, exterior)
    begin, past = guarded.terminal_reads[-1].front.plan.normal_interval
    if not 0 <= begin <= terminal < past <= guarded.source_shape[0]:
        return None
    halo = 2*(broad+gap) + radius
    low, high = math.ceil(start.maximum)+halo, math.floor(end.minimum)-halo
    count = len(cross_traces)
    cost = 4096 + 128 * (count + sum(len(r.planes) for r in refs) + len(guarded.stock_reference.planes))
    if not work.reserve(Stage.STOCK_OPTICAL_RIM_PLAN, cost, cost+16384):
        return None
    traces = tuple(x for x in cross_traces if low <= x <= high)
    if len(traces) < 2*SPEC.maximum_missing_lattice_steps + 3:
        return None
    if pixels is None and (replay is None or len(replay.attempts) != 1):
        raise ValueError("terminal height lost a planned read")
    saved = None if replay is None else replay.attempts[0]
    records, rails = zip(*(_read_rail(pixels, guarded, terminal, side, kernels, work,
                                      None if saved is None else saved.rails[side], query.trace_positions_px)
                           for side in (0, 1)), strict=True)
    references = tuple((r.radius_px, np.asarray(r.planes)) for r in refs)
    planes = np.asarray(guarded.stock_reference.planes)

    def read(positions, recorded):
        if recorded is not None and tuple(row.trace for row in recorded) != positions:
            raise ValueError("terminal height changed its planned source rays")
        result = []
        for i, x in enumerate(positions):
            previous = (None, None) if recorded is None else (recorded[i].top, recorded[i].bottom)
            top, bottom = (_rim_ray(pixels, x, side, rails[side], references, work, previous[side],
                                    records[side].original_median_blocks, terminal_planes=planes) for side in (0, 1))
            result.append(NativeRimRayPair(x, top, bottom))
        return tuple(result)

    original = extra = ()
    height = None
    if all(rail is not None for rail in rails) and not work.exhausted:
        original = read(traces, None if saved is None else saved.rays)
        steps = max(b-a for a, b in zip(traces, traces[1:]))
        bound = len(traces)*(1 + 2*(steps//radius))
        if not work.exhausted and work.reserve(Stage.STOCK_OPTICAL_RIM_PLAN,
                4096+128*bound*max(1, bound.bit_length()), 4096+256*bound):
            planned = _supplement(original, low, high, radius)
            size = len(original) + len(planned)
            if work.reserve(Stage.STOCK_OPTICAL_RIM_PLAN, 4096+256*size**2, 4096+256*size):
                extra = read(planned, None if saved is None else saved.supplemental_rays)
                if not work.exhausted:
                    height = _guarded_measured_rim_height(original, extra, traces, template, rails[0][0])
    attempt = GuardedRasterHeightAttempt(template.count, records, original, height, extra)
    identities = () if height is None else tuple(ObservationId(
        f'{query.query_id}:terminal-rim:{template.count}:{role}') for role in ('top', 'bottom'))
    return GuardedRasterHeightRead((attempt,), identities, height)
