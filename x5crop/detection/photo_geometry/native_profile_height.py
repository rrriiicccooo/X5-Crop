"""One-sided aperture bounds on paired tracks of the first enclosed photo."""

from dataclasses import dataclass
import math

import numpy as np

from ...domain import FiniteInterval, ObservationId
from .model import NATIVE_CODE, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC, SPATIAL_SUPPORT_REGION_COUNT
from .native_clipped_optical_ordinals import _read_rgb, _rgb_bytes
from .native_compartment_work import NativeCompartmentStage as Stage
from .native_film_material import _distance, twice_rgb_medians
from .native_paired_exterior import _outside_rails
from .native_strip_scan import strip_background
from .robust_line_fit import physical_line_region


@dataclass(frozen=True, slots=True)
class ProfileHeightSide:
    prefix_extrema: str
    patch_rgb: str
    position_px: FiniteInterval | None


@dataclass(frozen=True, slots=True)
class ProfileHeightRay:
    trace: int
    top: ProfileHeightSide
    bottom: ProfileHeightSide


@dataclass(frozen=True, slots=True)
class ProfileHeightRead:
    rays: tuple[ProfileHeightRay, ...]
    observation_ids: tuple[ObservationId, ...]
    measured_height_px: FiniteInterval | None

    def __post_init__(self):
        if (not self.rays or any(a.trace >= b.trace for a, b in zip(self.rays, self.rays[1:]))
                or any(len(r.prefix_extrema) != 24 or not r.patch_rgb
                       for ray in self.rays for r in (ray.top, ray.bottom))
                or (self.measured_height_px is None) != (not self.observation_ids)
                or self.observation_ids and (len(self.observation_ids) != 2 or len(set(self.observation_ids)) != 2
                    or sum(bool(r.top.position_px and r.bottom.position_px) for r in self.rays) < 4)):
            raise ValueError("profile height lost the original transverse observations")


@dataclass(frozen=True, slots=True)
class ProfileChord:
    trace: int
    top_rgb: str
    bottom_rgb: str
    top_depth: int | None
    bottom_depth: int | None


@dataclass(frozen=True, slots=True)
class ProfileChordRead:
    """One-sided inner bounds on H, with no authority over border coordinates."""
    chords: tuple[ProfileChord, ...]
    observation_ids: tuple[ObservationId, ...]
    measured_height_px: FiniteInterval | None

    def __post_init__(self):
        sites = tuple(r.trace for r in self.chords)
        if (not sites or sites[0] < 0 or sites != tuple(sorted(set(sites)))
                or any(v is not None and (type(v) is not int or v <= 0)
                       for r in self.chords for v in (r.top_depth, r.bottom_depth))
                or any(not r.top_rgb or len(r.top_rgb) != len(r.bottom_rgb) or len(r.top_rgb) % 12
                       for r in self.chords)
                or (self.measured_height_px is None) != (not self.observation_ids)
                or self.observation_ids and (len(self.observation_ids) != 2 or len(set(self.observation_ids)) != 2
                    or not 0 < self.measured_height_px.minimum < self.measured_height_px.maximum
                    or any(not isinstance(k, ObservationId) or not k for k in self.observation_ids)
                    or sum(bool(r.top_depth and r.bottom_depth) for r in self.chords) < 4)):
            raise ValueError("height chords lost a scheduled read or a paired observation")


def _positive_depth(patch, limit, local, wide):
    # The entire original central strip must clear every channel of
    # both material and background. Never move to a later peak on failure.
    positive = (patch > limit).all(axis=(1, 2))
    hits = np.flatnonzero(np.lib.stride_tricks.sliding_window_view(positive, local).all(axis=1))
    if not len(hits):
        return None
    start = int(hits[0])
    if start < wide or start+wide > len(patch):
        return None
    for k in (local, wide):
        inside = patch[start:start+k].mean(axis=(0, 1))
        outside = patch[start-k:start].mean(axis=(0, 1))
        if np.any(inside <= np.maximum(limit, outside+NATIVE_CODE)):
            return None
    return start+local


def inner_height_limits(chords, normal, radius):
    # The footprints share the same columns but their extremal pixels
    # can be at opposite sides of the full measured strip.
    angle = math.radians(SPEC.maximum_measurable_line_angle_degrees+1e-9)
    return tuple((normal-r.top_depth-r.bottom_depth)*math.cos(angle)-(2*radius+1)*math.sin(angle)
                 for r in chords if r.top_depth and r.bottom_depth)


def _inner_height(chords, normal, prior, radius):
    mid = (chords[0].trace+chords[-1].trace)*.5
    pairs = tuple(r for r in chords if r.top_depth and r.bottom_depth)
    if (any(sum(sign*(r.trace-mid) > radius+.5 for r in pairs) < 2 for sign in (-1, 1))
            or 2*(pairs[-1].trace-pairs[0].trace) < chords[-1].trace-chords[0].trace):
        return None
    lows = inner_height_limits(pairs, normal, radius)
    if not prior.minimum < min(lows) < prior.maximum or max(lows) > prior.maximum:
        return None
    return FiniteInterval(min(lows), prior.maximum)


def _measure_chords(source, shape, query, traces, walls, blocks, prior, kernels, stop, work, replay):
    local, wide, _ = kernels
    radius = local//2
    normal = shape[1]
    n, area = len(traces), stop*(2*radius+1)
    stored = sum(len(b) for b in blocks)
    keep = 16384+n*(2048+24*area)
    if (not wide*2 < stop < normal//2
            or not work.reserve(Stage.STOCK_OPTICAL_RIM, 16384+8*stored+256*n*area,
                                keep+32768+2*stored+128*area, retain=keep)):
        return None
    if source is None and (not isinstance(replay, ProfileChordRead) or tuple(
            r.trace for r in replay.chords) != traces):
        raise ValueError("height chords lost original locations")
    first, last = query.trace_positions_px[0], query.trace_positions_px[-1]
    limit = np.max([side.outward_rgb_maximum for w in walls for side in w.sides], axis=0)
    for block, wall in zip(blocks, walls, strict=True):
        data = (source[wall.first:wall.first+len(wall.material)] if source is not None
                else _read_rgb(block, (len(wall.material), normal)))
        limit = np.maximum(limit, data[:, first:last+1].max(axis=(0, 1)))
    limit = limit.astype(np.int64)+NATIVE_CODE
    chords = []
    for i, t in enumerate(traces):
        if source is None:
            row = replay.chords[i]
            patches = tuple(_read_rgb(code, (stop, 2*radius+1)) for code in (row.top_rgb, row.bottom_rgb))
        else:
            strip = source[t-radius:t+radius+1].transpose(1, 0, 2)
            patches = strip[:stop], strip[::-1][:stop]
        chords.append(ProfileChord(t, *map(_rgb_bytes, patches),
                                   *(_positive_depth(p, limit, local, wide) for p in patches)))
    height = _inner_height(chords, normal, prior, radius)
    ids = () if height is None else tuple(ObservationId(f"{query.query_id}:profile-chord:2:{role}")
                                         for role in ("top", "bottom"))
    result = ProfileChordRead(tuple(chords), ids, height)
    if source is None and result != replay:
        raise ValueError("profile chords changed on replay")
    return result


def _profiles(patch, radius, step):
    wing = patch.shape[1]//2-radius
    return np.stack([twice_rgb_medians(p, len(p)//step, step, p.shape[1]) for p in (
        patch, patch[:, wing:-wing], patch[:, :wing], patch[:, -wing:])])*.5


def _rise(rows, controls, first, start, small, broad, stock, rails):
    # The broad footprint schedules just one check. An ambiguous reading
    # on the centre or either disjoint wing does not authorize a later cut.
    light = rows.mean(axis=2)
    for k in range(start+small, min(first+2*broad, rows.shape[1]-broad)+1):
        if not stock[k-1]:
            return None
        before = light[:, k-small:k].max(axis=1)
        after = light[:, k:k+small]
        reference = controls[:, k:k+small].mean(axis=2)
        clear = after > np.maximum(reference, before[:, None])+NATIVE_CODE
        if not clear[0].all():
            continue
        if not clear[1].all() or np.any(2*clear[2:].sum(axis=1) <= small):
            return None
        for band in rows:
            if not _outside_rails(band[k:k+broad], band[k:k+small].mean(axis=0), rails):
                return None
        main = rows[:2]
        rising = np.ones(3, dtype=bool)
        for size in (2, small):
            delta = main[:, k:k+size].mean(axis=1)-main[:, k-size:k].mean(axis=1)
            rising &= (delta > NATIVE_CODE).all(axis=0)
        ceiling = np.maximum(main[:, k-small:k].max(axis=1), controls[:2, k:k+small].max(axis=1))
        above = (main[:, k:k+small].min(axis=1) > ceiling+NATIVE_CODE).all(axis=0)
        return k if rising.sum() >= 2 and (above & rising).any() else None
    return None


def _contact(patch, extrema, offset, kernels, bounds, hull, controls, rails):
    local, wide, step = kernels
    small, broad = math.ceil(local/step), math.ceil(wide/step)
    floor, ceiling = bounds
    if np.any(extrema[0] > extrema[1]) or np.any(extrema[0] < floor) or np.any(extrema[1] > ceiling):
        return None
    outside = np.all((patch >= floor) & (patch <= ceiling), axis=(1, 2))
    if outside.all() or not outside[0]:
        return None
    first = int(np.argmax(~outside))//step
    profiles = _profiles(patch, local//2, step)
    main = profiles[:2]
    stock = ((_distance(main.reshape(-1, 3), hull).reshape(2, -1) == 0).all(axis=0)
             & (main > NATIVE_CODE).all(axis=(0, 2)) & (main < floor-NATIVE_CODE).all(axis=(0, 2)))
    # Only a scanner fringe followed immediately by a complete stock kernel.
    start = next((s for s in range(first, min(first+small, len(stock)-small)+1) if stock[s:s+small].all()), None)
    if start is None or stock[first:start].any():
        return None
    k = _rise(profiles, controls, first, start, small, broad, stock, rails)
    if k is None:
        return None
    # Include the whole fringe, film, rise and one complete positive
    # kernel. Do not infer that all of the shoulder is unexposed film.
    tilt = patch.shape[1]*.5*math.tan(math.radians(SPEC.maximum_measurable_line_angle_degrees))
    return FiniteInterval(offset+first*step-.5-tilt, offset+(k+small)*step-.5+tilt)


def _height(rays, original, normal, prior, radius):
    mid = (original[0]+original[-1])*.5
    paired = tuple(r for r in rays if r.top.position_px and r.bottom.position_px)
    # Independent original pairs on either side; supplementary reads do
    # not replace either one. No extrapolation to a remote photo edge.
    for sign in (-1, 1):
        outer = [r.trace for r in paired if sign*(r.trace-mid) > radius+.5]
        if len(outer) < 2 or not set(outer).intersection(original):
            return None
    if 2*(paired[-1].trace-paired[0].trace) < original[-1]-original[0]:
        return None
    slope = math.tan(math.radians(SPEC.maximum_measurable_line_angle_degrees))
    for sides in ((r.top for r in rays), (r.bottom for r in rays)):
        rows = tuple((r.trace, side.position_px) for r, side in zip(rays, sides, strict=True) if side.position_px)
        if physical_line_region(rows, slope, mid) is None:
            return None
    # Every paired chord must independently improve the physical floor.
    # Take their full envelope, including the weakest observed lower bound.
    lo = min(normal-1-r.top.position_px.maximum-r.bottom.position_px.maximum for r in paired)
    hi = max(normal-1-r.top.position_px.minimum-r.bottom.position_px.minimum for r in paired)
    if not prior.minimum < lo < min(hi, prior.maximum):
        return None
    return FiniteInterval(lo, min(hi, prior.maximum))


def _disjoint_field(original, left, right, size):
    """Keep every original track. Fill the interior and both margins at one broad footprint per site."""
    from .native_separated_rim import _transverse_chords
    if size < 1 or not original or not left < original[0] <= original[-1] < right:
        return ()
    extra = _transverse_chords(original, size)
    if not extra:
        return ()
    first = range(original[0]-size, math.floor(left), -size)
    last = range(original[-1]+size, math.ceil(right), size)
    return (*reversed(first), *sorted((*original, *extra)), *last)


def measure_profile_height(source, shape, query, template, partition, traces, walls, blocks, hull, kernels,
                           rails, width, work, replay, *, dark_surround=False, interior=None):
    if width is None or width.evidence is None or not traces or template.frame_height_px is None:
        return None
    size = len(traces)+len(walls)+len(width.sites)
    if not work.reserve(Stage.STOCK_OPTICAL_RIM_PLAN, 8192+256*size, 16384+1024*size):
        return None
    local, wide, step = kernels
    radius = (wide-1)//2
    normal = shape[1]
    span = partition.compartments[1].source_normal_extent_px
    if interior is not None:
        if dark_surround or not interior.width_controls:
            return None
        # The full stock runs are alternative edge positions. The smaller
        # sampling cores alone cannot determine the common photo interior.
        span = FiniteInterval(min(span.minimum, interior.runs[0][0]-.5),
                              max(span.maximum, interior.runs[1][1]-.5))
    guard = radius+.5+normal*.5*math.tan(math.radians(SPEC.maximum_measurable_line_angle_degrees))
    minimum = template.frame_width_px.minimum
    left, right = span.maximum-minimum+guard, span.minimum+minimum-guard
    original = tuple(x for x in traces if left < x < right)
    if (len(original) < 2*SPATIAL_SUPPORT_REGION_COUNT or not 1 < local//2 < radius
            or local <= step or any(a >= b for a, b in zip(original, original[1:]))):
        return None
    if interior is None:
        group = tuple(t for x, y in zip(original, original[1:]) for t in (x, (x+y)//2)) + (original[-1],)
    else:
        maximum = 1+math.ceil((right-left)/(2*radius+1))
        if not work.reserve(Stage.STOCK_OPTICAL_RIM_PLAN, 4096+256*maximum, 8192+512*maximum):
            return None
        group = _disjoint_field(original, left, right, 2*radius+1)
        if not group or len(group) > maximum:
            return None
    floor, ceiling, depth = strip_background(walls)
    offset = (min(depth)-wide)//step*step
    stop = math.ceil((max(s.prefix_depth for w in walls for s in w.sides)+4*wide)/step)*step
    reach = math.ceil(wide/step)*step
    if (offset < wide or stop*2 >= normal or min(np.diff(group)) <= 2*radius
            or group[0] < radius or group[-1]+radius >= shape[0]
            or any(len(w.material) < 2*radius+1 for w in walls)
            or any(s.role_index == 2 and s.cut+reach > group[0]-radius
                   or s.role_index == 3 and s.cut-reach <= group[-1]+radius for s in width.sites)):
        return None
    if dark_surround:
        return _measure_chords(source, shape, query, original, walls, blocks, template.frame_height_px,
                               kernels, stop, work, replay)
    n, m = len(group), len(walls)
    bins = (stop-offset)//step
    area = (2*radius+1)*(stop-offset)
    total = 2*(n+m)*area
    stored = 0 if interior is not None else sum(len(block) for block in blocks)
    keep = 16384+n*(4096+24*area)
    visits = (32768+8*stored+384*total+64*n*offset*(2*radius+1)
              +n*bins*(4096+256*len(hull)+256*math.ceil(wide/step))+1024*n*n)
    scratch = keep+32768+2*stored+512*area+bins*(512*m+128*len(hull))
    if not work.reserve(Stage.STOCK_OPTICAL_RIM, visits, scratch, retain=keep):
        return None
    if source is None and (replay is None or tuple(r.trace for r in replay.rays) != group):
        raise ValueError("missing original and supplemental profile height readings")
    controls = []
    for block, wall in zip(blocks, walls, strict=True):
        pixels = (block if interior is not None else
                  source[wall.first:wall.first+len(wall.material)] if source is not None
                  else _read_rgb(block, (len(wall.material), normal)))
        center = len(pixels)//2
        strip = pixels[center-radius:center+radius+1].transpose(1, 0, 2)
        controls.append([_profiles(p[offset:stop], local//2, step) for p in (strip, strip[::-1])])
    base = np.max(controls, axis=0)
    bounds = np.asarray(floor), np.asarray(ceiling)
    rays = []
    for i, x in enumerate(group):
        sides = []
        for high in (False, True):
            if source is None:
                side = replay.rays[i].bottom if high else replay.rays[i].top
                extrema = _read_rgb(side.prefix_extrema, (2,))
                patch = _read_rgb(side.patch_rgb, (stop-offset, 2*radius+1))
            else:
                field = source[x-radius:x+radius+1].transpose(1, 0, 2)
                if high:
                    field = field[::-1]
                prefix = field[:offset]
                extrema = np.stack((prefix.min(axis=(0, 1)), prefix.max(axis=(0, 1))))
                patch = field[offset:stop]
            contact = _contact(patch, extrema, offset, kernels, bounds, hull, base[int(high)], rails)
            sides.append(ProfileHeightSide(_rgb_bytes(extrema), _rgb_bytes(patch), contact))
        rays.append(ProfileHeightRay(x, *sides))
    height = _height(rays, original, normal, template.frame_height_px, radius)
    ids = () if height is None else tuple(ObservationId(f"{query.query_id}:profile-height:2:{side}")
                                         for side in ("top", "bottom"))
    result = ProfileHeightRead(tuple(rays), ids, height)
    if source is None and result != replay:
        raise ValueError("profile height changed its contacts or paired bounds")
    return result
