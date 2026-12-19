"""First film-to-image contact from the visible end of a strip with a variable scanner background."""

from dataclasses import dataclass, replace
import math

import numpy as np

from ...domain import FiniteInterval, ObservationId
from .model import NATIVE_CODE, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC, SPATIAL_SUPPORT_REGION_COUNT, spatial_support_region_index
from .native_clipped_optical_ordinals import _read_rgb, _rgb_bytes
from .native_compartment_work import NativeCompartmentStage as Stage
from .native_film_material import _distance
from .native_registered_contacts import contact_extent, profile_batches
from .native_rim_types import NativeRimRead, RimSpectrum
from .native_separated_rim import _Rim
from .native_strip_departure import StripDeparture
from .native_strip_rim import _read_side
from .native_transverse_contact import TransverseContact
from .robust_line_fit import physical_line_region


@dataclass(frozen=True, slots=True)
class StripEndRead:
    rays: tuple[NativeRimRead, ...]
    spectra: tuple[RimSpectrum, ...]
    additional_medians_hex: str = ''
    through_traces: tuple[int, ...] = ()
    face: StripDeparture | None = None


@dataclass(frozen=True, slots=True)
class StripEntryRead:
    first: int
    original_rgb_hex: str
    barrier: FiniteInterval | None = None


def measure_strip_entry(source, shape, query, kernels, walls, texture, intervals, encoded, hull, work, saved):
    """A separate stock wall before both first images; no claim about content on the far side."""
    from .native_contact_separator import _observe_stock_color, reserve_spectral_contact_core, spectral_contact_core_preflight
    from .native_optical_compartments import OpticalStockCorePlan, optical_stock_wall

    traces = query.trace_positions_px
    local, broad, gap = kernels
    if (len(intervals) != 1 or not texture.strip_chain_sites or len(walls) < 2
            or gap != SPEC.transition_gap_px(query.boundary_axis_scale_px_per_mm.maximum)):
        return None
    base, last = intervals[0]
    n = len(traces)
    limit = min(walls[0].first//gap, last)
    bins = n*(limit-base)
    facets = len(hull)
    count = len(texture.confirmed)
    if bins <= 0 or not work.reserve(Stage.STOCK_OPTICAL_RIM_PLAN,
            16384+8*len(encoded)+64*bins*(facets+8)+128*count,
            32768+4*len(encoded)+128*bins*(facets+4)+256*count, retain=8192):
        return None
    rows = np.frombuffer(bytes.fromhex(encoded), dtype='<u4').reshape(n, last-base, 3)
    matched = np.all(_distance(rows[:, :limit-base]*.5, hull) == 0, axis=0)
    limits = np.flatnonzero(np.diff(matched, prepend=False, append=False))
    bands = [(int(a)+base, int(b)+base) for a, b in limits.reshape(-1, 2) if (b-a)*gap >= broad]
    if not bands:
        return None
    # The closest complete common plateau, including both transition
    # steps next to the photo. No searching past a failed optical bridge.
    low, high = bands[-1]
    past = high*gap
    first = past-2*gap
    guard = local//2
    if (low == base or high == limit or low*gap > first
            or any(r.cell.top <= past+guard for r in texture.confirmed if r.ordinal == 1)):
        return None
    plan = OpticalStockCorePlan(shape, (first, past), traces, gap, kernels)
    if not spectral_contact_core_preflight(plan, hull, work):
        return None
    held = reserve_spectral_contact_core(plan, work)
    if held is None:
        return None
    if source is None:
        if saved is None or saved.first != first:
            raise ValueError("entry stock lost the first image's registered wall")
        rgb = _read_rgb(saved.original_rgb_hex, (past-first, shape[1]))
    else:
        rgb = source[first:past]
    read = StripEntryRead(first, _rgb_bytes(rgb))
    classified, _ = _observe_stock_color(rgb, hull, work, held)
    if classified is None:
        return read
    wall = optical_stock_wall(plan, rgb, classified, work, include_exact_rails=True, retain_connected_contacts=True)
    if wall is None:
        return read
    # All registered traces and the central column(s) must pass through
    # the very same unpatched component for a complete transition step.
    sites = (*traces, (shape[1]-1)//2, shape[1]//2)
    a, b = wall.original_stock_columns
    if (min(sites) < a or max(sites) >= b or wall.support.minimum != first-.5 or wall.support.maximum != past-.5):
        return read
    joined = np.all(wall.material[:, sites], axis=1)
    runs = np.flatnonzero(np.diff(joined, prepend=False, append=False)).reshape(-1, 2)
    if not any(j-i >= gap for i, j in runs):
        return read
    return replace(read, barrier=wall.support)


def _supported(traces, accepted):
    counts = [0]*SPATIAL_SUPPORT_REGION_COUNT
    for t in accepted:
        counts[spatial_support_region_index(traces, t)] += 1
    return min(counts) >= 2 and 2*len(accepted) > len(traces)


def _closed_end(read, traces, shape, kernels):
    local, _, gap = kernels
    if (len(read.rays) != len(traces) or tuple(s.trace for s in read.spectra) != traces
            or any(r.contact is None or r.budget_limited for r in read.rays)
            or any(not s.high or s.conflict or s.bright_channel is not None or len(s.rising_channels) < 2
                   for s in read.spectra)):
        return None
    full = tuple(s.trace for s in read.spectra if len(s.rising_channels) == 3)
    contacts = tuple(r.contact for r in read.rays)
    if (not _supported(traces, full) or min(c.material_run[1] for c in contacts)
            - max(c.material_run[0] for c in contacts) < local):
        return None
    intervals = tuple(FiniteInterval(c.position_px.minimum-gap, c.position_px.maximum+gap) for c in contacts)
    slope = math.tan(math.radians(SPEC.maximum_measurable_line_angle_degrees))
    region = physical_line_region(tuple(zip(traces, intervals, strict=True)), slope, (shape[1]-1)*.5)
    if region is None:
        return None
    cuts = tuple((shape[0]-c.material_run[1],) for c in contacts)
    return TransverseContact(cuts, intervals, full, region)


def _through_image(source, shape, traces, radii, spectra, read, start, end, kernels, work, saved):
    """Follow the unbroken original image between two separately measured stock contacts."""
    _, broad, gap = kernels
    pairs = tuple((max(a), min(b)) for a, b in zip(start.sites, end.sites, strict=True))
    # The contact is measured from the far edge. Its pixel lattice can
    # be offset by a partial step from the original long-axis profile.
    # Stop inside its verified two-kernel scene run, with a full kernel
    # of overlap. Never round a near-side start toward the photo.
    if any(a % gap or b-a < 2*broad or b%gap > 2*math.ceil(kernels[0]/gap)*gap-broad for a, b in pairs):
        return read
    first, past = min(a for a, _ in pairs)//gap, max(b for _, b in pairs)//gap
    n = len(traces)
    bins = n*(past-first)
    sites = bins*gap*sum(2*r+1 for r in radii)
    facets = sum(map(len, spectra))
    if not 0 <= first < past <= shape[0]//gap:
        return read
    keep = 16384+48*bins+2048*n
    visits = 16384+96*sites+bins*(1024+64*facets)+128*n*gap*(2*radii[1]+1)*math.ceil(broad/gap)
    peak = keep+65536+128*sites+128*bins*(facets+8)
    if not work.reserve(Stage.STOCK_OPTICAL_RIM_CONNECTION, visits, peak, retain=keep):
        return read
    (profile,), encoded = profile_batches(source, ((first, past),), gap, traces, radii, (), None, saved)
    passed = []
    outer = math.ceil(broad/gap)
    for i, (a, b) in enumerate(pairs):
        patch = _read_rgb(read.rays[i].original_patch_hex,
                          (len(read.rays[i].original_patch_hex)//(12*(2*radii[1]+1)), 2*radii[1]+1))
        for scale, (radius, planes) in enumerate(zip(radii, spectra, strict=True)):
            offset = radii[1]-radius
            rim = patch[:outer*gap, offset:offset+2*radius+1]
            scanner = np.median(rim.reshape(outer, -1, 3), axis=1).min(axis=0)
            image = profile[scale, i, a//gap-first:b//gap-first]
            if (np.any(image <= NATIVE_CODE) or np.any(image >= scanner-NATIVE_CODE)
                    or np.any(_distance(image, planes) <= NATIVE_CODE)):
                break
        else:
            passed.append(traces[i])
    return replace(read, additional_medians_hex=encoded, through_traces=tuple(passed))


def measure_strip_end(source, shape, query, template, walls, departures, spectra, hull, work, saved):
    """A signed inner face schedules a finite suffix. Never choose the last fitted line as its end."""
    if not spectra or departures is None or len(walls)+1 != template.count or template.direction != 1:
        return None
    traces = query.trace_positions_px
    n = len(traces)
    role = 2*template.count-1
    inner = next((f for f in departures.faces if f.role_index == role-1), None)
    if inner is None or inner.contact.three_channel_traces != traces:
        return None
    scale = query.trace_axis_scale_px_per_mm.maximum
    local, broad, gap = SPEC.local_window_px(scale), SPEC.broad_material_window_px(scale), SPEC.transition_gap_px(scale)
    kernels = local, broad, gap
    normal = query.boundary_axis_scale_px_per_mm.maximum
    radii = (local-1)//2, (broad-1)//2
    if (kernels != (SPEC.local_window_px(normal), SPEC.broad_material_window_px(normal), SPEC.transition_gap_px(normal))
            or not 0 < gap < local < broad or not 0 < radii[0] < radii[1]
            or traces[0] < radii[1] or traces[-1]+radii[1] >= shape[1]
            or any(a+2*radii[1] >= b for a, b in zip(traces, traces[1:]))):
        return None
    charge = 16384+512*(n*n+len(walls)+len(inner.contact.region.vertices))
    if not work.reserve(Stage.STOCK_OPTICAL_RIM_PLAN, charge, charge*2, retain=charge):
        return None
    left = contact_extent(inner.contact, shape[1])
    physical = template.frame_width_px
    depth = math.ceil((shape[0]-left.minimum-physical.minimum+3*broad+3*gap)/gap)*gap
    if not 3*broad <= depth < shape[0]-left.maximum:
        return None
    sides = [side for wall in walls for side in wall.sides]
    floor = np.min([s.outward_rgb_minimum for s in sides], axis=0).astype(np.int32)
    ceiling = np.max([s.outward_rgb_maximum for s in sides], axis=0).astype(np.int32)+NATIVE_CODE
    plan = _Rim(kernels, depth, shape[0], tuple(map(int, ceiling)))
    rays, evidence = [], []
    oriented = None if source is None else source.transpose(1, 0, 2)
    for i, trace in enumerate(traces):
        prior = None if saved is None or i >= len(saved.rays) else saved.rays[i]
        ray = _read_side(oriented, trace, True, plan, floor, hull, work, prior, spectra, evidence)
        rays.append(ray)
        if ray.budget_limited or ray.contact is None:
            break
    read = StripEndRead(tuple(rays), tuple(evidence))
    end = _closed_end(read, traces, shape, kernels)
    if end is None:
        return read
    right = contact_extent(end, shape[1])
    if not physical.minimum <= right.minimum-left.maximum <= right.maximum-left.minimum <= physical.maximum:
        return read
    read = _through_image(source, shape, traces, radii, spectra, read, inner.contact, end, kernels, work, saved)
    if not _supported(traces, read.through_traces):
        return read
    key = ObservationId(f"{query.query_id}:strip-end:{role}")
    return replace(read, face=StripDeparture(role, key, end))
