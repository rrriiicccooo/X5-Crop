"""Measure the stock-to-photo response after the scanner prefix on both sides of a complete frame."""

from dataclasses import dataclass
import math

import numpy as np

from ...domain import FiniteInterval, ObservationId
from .model import (
    NATIVE_CODE, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC, SPATIAL_SUPPORT_REGION_COUNT, spatial_support_region_index,
)
from .broad_material_transition_measurement import broad_material_trace_support_qualified
from .native_aperture_rim import (
    NativeRimHeightAttempt, NativeRimHeightRead, _fit_rim_height, _paired_rim_height, _physical_cell_rim_height,
)
from .native_clipped_optical_ordinals import _read_rgb, _rgb_bytes
from .native_compartment_work import NativeCompartmentStage as Stage
from .native_film_material import _distance
from .native_rim_types import NativeApertureRimContact, NativeRimRayPair, NativeRimRead
from .native_stripe_face import _steps


@dataclass(frozen=True, slots=True)
class _Rim:
    kernels: tuple[int, int, int]
    depth: int
    length: int
    exterior_ceiling: tuple[int, int, int] | None = None
    measure_first_rise: bool = False


def _first_shoulder(pixels, radius, reference, plan, scanner):
    # Only the end of the literal, continuous exterior can initiate the search.
    local, broad, step = plan.kernels
    window = math.ceil(local/step)
    mid = pixels.shape[1]//2
    patch = pixels[:, mid-radius:mid+radius+1]
    rows = np.median(patch.reshape(len(pixels)//step, step*(2*radius+1), 3), axis=1)
    if plan.exterior_ceiling is None:
        outside = np.all(rows == scanner, axis=1)
        edge = int(np.argmax(~outside))
        if edge <= window or not np.all(patch[:(edge-window)*step] == scanner):
            return None
        stop = edge+window+2
    else:
        # A measured variable background must be continuous over the
        # entire patch. Its first departure can precede the film itself.
        outside = np.all((patch >= scanner) & (patch <= plan.exterior_ceiling), axis=(1, 2))
        edge = int(np.argmax(~outside))//step
        if edge <= window:
            return None
        stop = edge + math.ceil(2*broad/step) + 1
    stock = (_distance(rows, reference[0]) == 0) & (rows > NATIVE_CODE).all(axis=1)
    first = next((i for i in range(edge, min(len(rows)-window, stop)) if stock[i:i+window].all()), None)
    if first is None:
        return None
    if plan.exterior_ceiling is not None:
        # A scanner fringe can undershoot in a colour channel. It must
        # fit inside one local transition, never across a previous stock
        # sample. Only the subsequent complete film run supports the rim.
        film = rows[first:first+window]
        outer = rows[edge:first]
        cutoff = film.max(axis=0)+NATIVE_CODE
        # Up to the final local transition, every channel of the fringe
        # must stay closer to scanner background than to the film. A
        # separate image plateau cannot be skipped to reach a later rim.
        transition = np.flatnonzero(np.any(2*outer <= cutoff+scanner, axis=1))
        if (stock[edge:first].any() or np.any(film >= scanner-NATIVE_CODE)
                or transition.size and (len(outer)-transition[0] > window
                    or np.any(np.all(outer[transition[0]:] >= scanner, axis=1)))):
            return None
    # Preserve the entire contiguous rise, not just the steepest step.
    limit = len(rows)-window-3
    for i in range(first+window, limit):
        channels = len(_steps(rows[::-1], len(rows)-i, 1, window))
        if channels == 3:
            break
        if not stock[i]:
            # At the very first eligible cut the outer comparison of
            # _steps still includes the scanner fringe. Require the entire
            # stock kernel to end below a monotone three-channel rise,
            # with the next cut independently clearing the full test.
            # Away from the scanner fringe two channels must already
            # clear the broad test and all three must rise twice.
            if (plan.measure_first_rise and plan.exterior_ceiling is not None and i+1 < limit
                    and (i == first+window and np.all(rows[i] > rows[first:i].max(axis=0)+NATIVE_CODE)
                         or channels == 2 and np.all(rows[i] > rows[i-1]))
                    and np.all(rows[i+1] > rows[i]+NATIVE_CODE)
                    and len(_steps(rows[::-1], len(rows)-i-1, 1, window)) == 3):
                break
            return None
    else:
        return None
    last = i
    while last+1 < limit and len(_steps(rows[::-1], len(rows)-last-1, 1, window)) == 3:
        last += 1
    if last+1 == limit:
        return None
    before, after = rows[i-window:i], rows[last:last+window]
    contrast = float(np.min(after.min(axis=0)-before.max(axis=0)))
    checks = reference if plan.exterior_ceiling is not None else reference[1:]
    if (contrast <= NATIVE_CODE or np.any(np.median(after, axis=0) >= scanner-NATIVE_CODE)
            or any(np.any(_distance(after, hull) <= NATIVE_CODE) for hull in checks)):
        return None
    return (first*step, i*step, FiniteInterval(i*step-(step+1)*.5, last*step+(step-1)*.5), contrast)


def _measure_rim(pixels, plan, scanner, planes, high):
    short, broad, _ = plan.kernels
    a, b = (_first_shoulder(pixels, (size-1)//2, planes, plan, scanner) for size in (short, broad))
    if a is None or b is None or max(a[2].minimum, b[2].minimum) > min(a[2].maximum, b[2].maximum):
        return None
    left, right = min(a[2].minimum, b[2].minimum), max(a[2].maximum, b[2].maximum)
    if high:
        left, right = plan.length-1-right, plan.length-1-left
    first, past = max(a[0], b[0]), min(a[1], b[1])
    if past-first < short:
        return None
    return NativeApertureRimContact(FiniteInterval(left, right), (first, past), (), min(a[3], b[3]))


def _rim_pair(source, x, plan, scanner, planes, saved):
    sides = []
    radius = (plan.kernels[1]-1)//2
    for high in (False, True):
        if source is None:
            side = saved.bottom if high else saved.top
            pixels = _read_rgb(side.original_patch_hex, (plan.depth, 2*radius+1))
        else:
            strip = source[x-radius:x+radius+1, ::-1] if high else source[x-radius:x+radius+1]
            pixels = strip[:, :plan.depth].transpose(1, 0, 2)
        sides.append(NativeRimRead(_rgb_bytes(pixels[:, radius]), _rgb_bytes(pixels),
                                  _measure_rim(pixels, plan, scanner, planes, high)))
    return NativeRimRayPair(x, *sides)


def _gap_traces(rays, width):
    original = tuple(r.trace for r in rays)
    paired = tuple(r.trace for r in rays if r.top.contact is not None and r.bottom.contact is not None)
    steps = tuple(b-a for a, b in zip(original, original[1:]))
    if (not steps or min(steps) < width or max(steps)-min(steps) > 1
            or not paired or paired[0] != original[0] or paired[-1] != original[-1]
            or not broad_material_trace_support_qualified(original, paired)):
        return ()
    # Keep at least one full broad footprint between independent checks,
    # including the original unpaired readings. Never replace a failed ray.
    support = set(paired)
    return tuple(a+(b-a)*i//parts for a, b in zip(original, original[1:])
                 if a not in support or b not in support
                 for parts in ((b-a)//(2*width),) for i in range(1, parts))


def _read_group(source, group, rim, floor, hull, work, recorded, trace_count, previous=0):
    local, broad, step = rim.kernels
    radius, depth = (broad-1)//2, rim.depth
    n = len(group)
    sites, bins, window = depth*(2*radius+1), depth//step, math.ceil(local/step)
    retained = 16384+2*n*(4096+12*(sites+depth))
    cost = 8192+256*(n+previous)**2+2*n*(320*sites+bins*(256+128*len(hull)+1024*window))
    peak = retained+32768+2048*(trace_count+previous)+256*sites+128*len(hull)*bins
    if not work.reserve(Stage.STOCK_OPTICAL_RIM, cost, peak, retain=retained):
        return ()
    if source is None and (not recorded or tuple(r.trace for r in recorded) != group):
        raise ValueError("enclosed height lost its original transverse sampling scope")
    return tuple(_rim_pair(source, x, rim, floor, (hull,), None if source is not None
                           else recorded[i]) for i, x in enumerate(group))


def _transverse_chords(group, width):
    # Fill the original lattice once, using all mutually disjoint broad
    # footprints. The plan does not depend on which shoulders succeeded.
    steps = tuple(b-a for a, b in zip(group, group[1:]))
    if not steps or max(steps)-min(steps) > 1 or min(steps) < 2*width:
        return ()
    n = min(steps)//width
    return tuple(a+(b-a)*i//n for a, b in zip(group, group[1:]) for i in range(1, n))


def _transverse_chord_height(original, extra, template, plan):
    # A size measurement, never a position estimate for a missing edge.
    # Keep the end-to-end uncertainty over the original field, including
    # every singly observed contact and the unsupported ends of both lines.
    traces = tuple(ray.trace for ray in original)
    rays = tuple(sorted(original+extra, key=lambda ray: ray.trace))
    paired = tuple(ray.trace for ray in rays if ray.top.contact and ray.bottom.contact)
    width = 2*((plan.kernels[1]-1)//2)+1
    if (not extra or len(traces) < 2*SPATIAL_SUPPORT_REGION_COUNT
            or tuple(ray.trace for ray in extra) != _transverse_chords(traces, width)
            or len(set(traces).intersection(paired)) < 2
            or any(ray.top.budget_limited or ray.bottom.budget_limited for ray in rays)):
        return None
    pitch = max(b-a for a, b in zip(traces, traces[1:]))
    counts = [0]*SPATIAL_SUPPORT_REGION_COUNT
    for x in paired:
        counts[spatial_support_region_index(traces, x)] += 1
    if (min(counts) < 2 or 2*(paired[-1]-paired[0]) <= traces[-1]-traces[0]
            or any(b-a > pitch for a, b in zip(paired, paired[1:]))):
        return None
    return _fit_rim_height(rays, traces, template, plan)


def measure_enclosed_height(source, shape, query, template, traces, ordinal, span, sides, ceiling, hull, work, saved,
                            *, interior=False, transverse=False):
    prior = template.frame_height_px
    if prior is None or not traces:
        return None
    scale = query.trace_axis_scale_px_per_mm.maximum
    local, broad, step = SPEC.local_window_px(scale), SPEC.broad_material_window_px(scale), SPEC.transition_gap_px(scale)
    depth = math.ceil((shape[1]-prior.minimum+broad)/step)*step
    radius = (broad-1)//2
    guard = radius+.5+shape[1]*.5*math.tan(math.radians(SPEC.maximum_measurable_line_angle_degrees))
    if (depth < 2*broad or depth*2 >= shape[1] or not 0 < step < local < broad
            or not work.reserve(Stage.STOCK_OPTICAL_RIM_PLAN, 8192+256*len(traces), 16384+1024*len(traces))):
        return None
    # Even at minimum W and maximum tilt both kernels must lie inside
    # the same complete photo for every possible placement in the stock span.
    lo = span.maximum - template.frame_width_px.minimum + guard
    hi = span.minimum + template.frame_width_px.minimum - guard
    group = tuple(x for x in traces if lo < x < hi)
    if len(group) < 2*SPATIAL_SUPPORT_REGION_COUNT or any(a+2*radius >= b for a, b in zip(group, group[1:])):
        return None
    rim = _Rim((local, broad, step), depth, shape[1], ceiling, measure_first_rise=interior)
    floor = np.min([s.outward_rgb_minimum for s in sides], axis=0)
    recorded = None if saved is None or len(saved.attempts) != 1 else saved.attempts[0]
    rays = _read_group(source, group, rim, floor, hull, work,
                       None if recorded is None else recorded.original_rays, len(traces))
    if not rays:
        return None
    extra = ()
    if interior and not all(r.top.contact and r.bottom.contact for r in rays):
        spacing = (2*radius+1) * (1 if transverse else 2)
        limit = (group[-1]-group[0])//spacing + len(group)
        if not work.reserve(Stage.STOCK_OPTICAL_RIM_PLAN, 8192+256*limit, 16384+1024*limit):
            height = None
        else:
            missing = _transverse_chords(group, 2*radius+1) if transverse else _gap_traces(rays, 2*radius+1)
            if missing:
                extra = _read_group(source, missing, rim, floor, hull, work,
                    None if recorded is None else recorded.supplemental_rays, limit, len(group))
            height = (_transverse_chord_height(rays, extra, template, rim) if transverse else
                      _physical_cell_rim_height(rays, extra, template, rim, require_unpaired_consistency=True))
    else:
        height = _paired_rim_height(rays, group, template, rim, require_unpaired_consistency=True)
    ids = () if height is None else tuple(ObservationId(f"{query.query_id}:interior-rim:{ordinal}:{side}")
                                        for side in ("top", "bottom"))
    return NativeRimHeightRead((NativeRimHeightAttempt(ordinal, rays, height, extra),), ids, height)


def measure_separated_rim(source, shape, width, query, template, traces, exterior, planes, work, scratch, replay):
    prior = template.frame_height_px
    if prior is None or not traces or len(planes) != 3 or exterior is None:
        return None
    scale = query.trace_axis_scale_px_per_mm.maximum
    local, broad, step = SPEC.local_window_px(scale), SPEC.broad_material_window_px(scale), SPEC.transition_gap_px(scale)
    depth = math.ceil((shape[1]-prior.minimum+broad)/step)*step
    if depth < 2*broad or depth*2 >= shape[1] or not 0 < step < local < broad:
        return None
    plan = _Rim((local, broad, step), depth, shape[1])
    radius = (broad-1)//2
    # The complete physical line may be tilted toward the interior. Keep
    # only original trace windows inside even at the worst allowed angle.
    guard = radius+.5+shape[1]*.5*math.tan(math.radians(SPEC.maximum_measurable_line_angle_degrees))
    if not work.reserve(Stage.STOCK_OPTICAL_RIM_PLAN, 8192+256*len(traces), scratch+8192+1024*len(traces)):
        return None
    groups = [tuple(t for t in traces if left.maximum+guard < t < right.minimum-guard)
              for left, right in zip(width.positions[::2], width.positions[1::2], strict=True)]
    if any(len(group) < 2*SPATIAL_SUPPORT_REGION_COUNT for group in groups):
        return None
    n = sum(map(len, groups))
    sites = depth*(2*radius+1)
    facets = sum(map(len, planes))
    bins, window = depth//step, math.ceil(local/step)
    keep = 16384+2*n*(4096+12*(sites+depth))
    cost = 8192+256*n*n+2*n*(256*sites+bins*(256+64*facets+1024*window))
    temporary = scratch+keep+8192+1024*len(traces)+256*sites+64*facets*bins
    if not work.reserve(Stage.STOCK_OPTICAL_RIM, cost, temporary, retain=keep):
        return None
    if source is None and (replay is None or len(replay.attempts) != len(groups)):
        raise ValueError("separated height lost its original photo domains")
    attempts = []
    scanner = np.asarray(exterior, dtype=np.int32)
    for i, group in enumerate(groups):
        saved = None if source is not None else replay.attempts[i].original_rays
        if saved is not None and tuple(r.trace for r in saved) != group:
            raise ValueError("separated height changed the original registered rays")
        rays = tuple(_rim_pair(source, x, plan, scanner, planes, None if saved is None else saved[j])
                     for j, x in enumerate(group))
        value = _paired_rim_height(rays, group, template, plan, require_unpaired_consistency=True)
        attempts.append(NativeRimHeightAttempt(width.first_ordinal+i, rays, value))
    return consistent_rim_height(query, attempts, "separated-rim")


def consistent_rim_height(query, attempts, origin):
    heights = [a for a in attempts if a.measured_height_px is not None]
    ids, height = (), None
    # Keep the first complete original pair, never a favourable intersection.
    # Any other full measurement has to support the same entire interval.
    if heights and all(a.measured_height_px.minimum <= heights[0].measured_height_px.minimum
                       and heights[0].measured_height_px.maximum <= a.measured_height_px.maximum for a in heights[1:]):
        item = heights[0]
        height = item.measured_height_px
        ids = tuple(ObservationId(f"{query.query_id}:{origin}:{item.physical_ordinal}:{side}")
                    for side in ("top", "bottom"))
    return NativeRimHeightRead(tuple(attempts), ids, height)
