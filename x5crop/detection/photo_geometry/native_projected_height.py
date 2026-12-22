"""One-sided photo height from positive interior pixels on an independently ordered strip."""

from dataclasses import dataclass
import math

import numpy as np

from ...domain import FiniteInterval, ObservationId
from .model import NATIVE_CODE, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC
from .native_aperture_rim import NativeRimHeightRead, rim_contact_regions
from .native_clipped_optical_ordinals import _read_rgb
from .native_compartment_work import NativeCompartmentStage as Stage
from .native_film_material import _distance
from .native_paired_exterior import _coordinates
from .native_profile_height import _inner_height, inner_height_limits
from .native_strip_rim import _departure, measure_strip_rim


@dataclass(frozen=True, slots=True)
class InteriorChord:
    trace: int
    top_depth: int | None
    bottom_depth: int | None


@dataclass(frozen=True, slots=True)
class ProjectedHeightRead:
    rim: NativeRimHeightRead
    chords: tuple[tuple[InteriorChord, ...], ...] = ()
    physical_ordinal: int | None = None
    observation_ids: tuple[ObservationId, ...] = ()
    measured_height_px: FiniteInterval | None = None

    def __post_init__(self):
        if (self.rim.measured_height_px is not None or self.rim.observation_ids
                or any(a.measured_height_px is not None for a in self.rim.attempts)
                or self.chords and len(self.chords) != len(self.rim.attempts)):
            raise ValueError("interior chords cannot register aperture lines")
        supported = self.measured_height_px is not None
        if (supported != (self.physical_ordinal is not None) or supported != bool(self.observation_ids)
                or supported and (len(self.observation_ids) != 2 or len(set(self.observation_ids)) != 2
                    or not 0 < self.measured_height_px.minimum < self.measured_height_px.maximum
                    or not self.chords or not any(a.physical_ordinal == self.physical_ordinal
                                                  for a in self.rim.attempts))):
            raise ValueError("interior height lost its source photo or measured pair")
        if not self.chords:
            return
        for a, row in zip(self.rim.attempts, self.chords, strict=True):
            rays = sorted(a.original_rays+a.supplemental_rays, key=lambda r: r.trace)
            if (tuple(c.trace for c in row) != tuple(r.trace for r in rays)
                    or any(d is not None and (type(d) is not int or d <= 0 or side.contact is None)
                           for c, ray in zip(row, rays, strict=True)
                           for d, side in ((c.top_depth, ray.top), (c.bottom_depth, ray.bottom)))
                    or a.physical_ordinal == self.physical_ordinal
                    and sum(bool(c.top_depth and c.bottom_depth) for c in row) < 4):
                raise ValueError("interior height changed a trace or assumed an unobserved side")


def _inside(side, high, normal, kernels, hull, stock_limit, limits, floor, ceiling):
    # The full contact uncertainty, plus a guard, precedes the only
    # permitted sample. A failed patch cannot schedule a later one.
    contact = side.contact
    if contact is None:
        return None
    local, broad, gap = kernels
    radius = (broad-1)//2
    width = 2*radius+1
    depth = len(side.original_patch_hex)//(12*width)
    interval = contact.position_px
    far = normal-1-interval.minimum if high else interval.maximum
    begin = math.floor(far)+1+gap
    first, past = contact.material_run
    if not (0 <= first <= past-local and past <= begin-gap and begin+broad <= depth and gap <= radius):
        return None
    patch = _read_rgb(side.original_patch_hex, (depth, width))
    end = _departure(patch, floor, ceiling)
    if not broad <= end <= first+gap:
        return None
    strip = patch[:, radius-gap:radius+gap+1]
    photo = strip[begin:begin+local]
    # All pixels must be distinct from both the local scanner and the
    # original wall references, including channel-order reversals.
    prefix = _coordinates(patch[:end])
    margin = NATIVE_CODE*np.array((1, 1, 1, 2, 2, 2))
    values = _coordinates(photo)
    for lower, upper in ((prefix.min(axis=0)-margin, prefix.max(axis=0)+margin), limits[:2]):
        if np.any(np.all((values >= lower) & (values <= upper), axis=1)):
            return None
    if np.any(_distance(photo, hull) <= NATIVE_CODE):
        return None
    # One common channel must clear every original stock sample and
    # stay above this same ray's initial film at both physical scales.
    threshold = stock_limit+NATIVE_CODE
    rising = photo.min(axis=(0, 1)) > threshold
    baseline = strip[first:past].mean(axis=(0, 1))
    for n in (local, broad):
        rising &= strip[begin:begin+n].mean(axis=(0, 1)) > np.maximum(threshold, baseline+NATIVE_CODE)
    return begin+local if rising.any() else None


def _qualify(rim, rows, query_id, normal, prior, gap):
    unavailable = ProjectedHeightRead(rim, rows)
    selected = None
    for a, row in zip(rim.attempts, rows, strict=True):
        bounds = inner_height_limits(row, normal, gap)
        if not bounds:
            continue
        if max(bounds) > prior.maximum:
            return unavailable
        height = _inner_height(row, normal, prior, gap)
        if height is None:
            continue
        # Include single-sided contacts, even those without a positive
        # interior patch. These lines never supply the height or a crop.
        rays = tuple(sorted(a.original_rays+a.supplemental_rays, key=lambda r: r.trace))
        mid = (row[0].trace+row[-1].trace)*.5
        original = {r.trace for r in a.original_rays}
        if rim_contact_regions(rays, gap) is None:
            return unavailable
        if not all(
                any(c.trace in original and c.top_depth and c.bottom_depth and sign*(c.trace-mid) > gap+.5
                    for c in row) for sign in (-1, 1)):
            continue
        if selected is None:
            selected = a.physical_ordinal, height
        elif height.minimum > selected[1].minimum:
            return unavailable
    if selected is None:
        return unavailable
    ordinal, height = selected
    ids = tuple(ObservationId(f"{query_id}:projected-chord:{ordinal}:{side}") for side in ("top", "bottom"))
    return ProjectedHeightRead(rim, rows, ordinal, ids, height)


def measure_projected_height(source, shape, query, template, traces, partition, walls, planes, stock_limit,
                             limits, work, scratch, saved):
    if not traces or not work.reserve(Stage.STOCK_OPTICAL_RIM_PLAN, 4096, scratch+8192, retain=scratch):
        return None
    hull = planes[0]
    rim = measure_strip_rim(source, shape, query, template, traces, partition, walls, hull, work,
                            None if saved is None else saved.rim, spectra=planes[1:], inner_only=True)
    if not rim or not rim.attempts:
        return None
    groups = tuple(a.original_rays+a.supplemental_rays for a in rim.attempts)
    if (any(s.conflict for a in rim.attempts for s in a.spectra)
            or any(r.top.budget_limited or r.bottom.budget_limited for group in groups for r in group)):
        return ProjectedHeightRead(rim)
    n = sum(map(len, groups))
    scale = query.trace_axis_scale_px_per_mm.maximum
    kernels = SPEC.local_window_px(scale), SPEC.broad_material_window_px(scale), SPEC.transition_gap_px(scale)
    local, broad, gap = kernels
    # A failed contact never decodes a patch a second time. The full
    # prefix needs only RGB extrema and differences, not hull distances.
    sizes = tuple(len(s.original_patch_hex)//12 for group in groups for r in group for s in (r.top, r.bottom)
                  if s.contact is not None)
    if not sizes:
        return ProjectedHeightRead(rim)
    facets = len(hull)*local*(2*gap+1)
    keep = 8192+1024*n
    visits = 16384+192*sum(sizes)+128*len(sizes)*facets+256*n*(n+8)
    if not work.reserve(Stage.STOCK_OPTICAL_RIM, visits, keep+65536+256*(max(sizes)+facets+n), retain=keep):
        return ProjectedHeightRead(rim)
    sides = tuple(side for wall in walls for side in wall.sides)
    floor = np.min([s.outward_rgb_minimum for s in sides], axis=0).astype(np.int32)
    ceiling = np.max([s.outward_rgb_maximum for s in sides], axis=0).astype(np.int32)+NATIVE_CODE
    args = shape[1], kernels, hull, stock_limit, limits, floor, ceiling
    rows = tuple(tuple(InteriorChord(r.trace, _inside(r.top, False, *args), _inside(r.bottom, True, *args))
                       for r in sorted(group, key=lambda r: r.trace)) for group in groups)
    return _qualify(rim, rows, query.query_id, shape[1], template.frame_height_px, gap)
