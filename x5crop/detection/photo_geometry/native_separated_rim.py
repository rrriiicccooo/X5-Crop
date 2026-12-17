"""Measure the stock-to-photo response after the scanner prefix on both sides of a complete frame."""

from dataclasses import dataclass
import math

import numpy as np

from ...domain import FiniteInterval, ObservationId
from .model import NATIVE_CODE, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC, SPATIAL_SUPPORT_REGION_COUNT
from .native_aperture_rim import NativeRimHeightAttempt, NativeRimHeightRead, _paired_rim_height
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
        if len(_steps(rows[::-1], len(rows)-i, 1, window)) == 3:
            break
        if not stock[i]:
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
    heights = [a for a in attempts if a.measured_height_px is not None]
    ids, height = (), None
    # Keep the first complete original pair, never a favourable intersection.
    # Any other full measurement has to support the same entire interval.
    if heights and all(a.measured_height_px.minimum <= heights[0].measured_height_px.minimum
                       and heights[0].measured_height_px.maximum <= a.measured_height_px.maximum for a in heights[1:]):
        item = heights[0]
        height = item.measured_height_px
        ids = tuple(ObservationId(f"{query.query_id}:separated-rim:{item.physical_ordinal}:{side}")
                    for side in ("top", "bottom"))
    return NativeRimHeightRead(tuple(attempts), ids, height)
