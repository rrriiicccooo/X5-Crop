"""Opposite photo edges backed by the continuous film base of a terminal compartment."""

from dataclasses import dataclass
import math

import numpy as np
from scipy.ndimage import label

from ...domain import FiniteInterval, ObservationId
from .model import (NATIVE_CODE, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC,
                    SPATIAL_SUPPORT_REGION_COUNT, spatial_support_region_index)
from .native_aperture_rim import NativeRimHeightRead, _fit_rim_height, _rim_material, native_rim_rgb_profiles
from .native_clipped_optical_ordinals import _read_rgb, _rgb_bytes
from .native_compartment_work import NativeCompartmentStage as Stage
from .native_contact_spectral_faces import spectral_face_contrast
from .native_film_material import _distance
from .native_raster_rim_height import _RimPlan, _read_edge
from .native_rim_types import NativeApertureRimContact, NativeRimRayPair, NativeRimRead


@dataclass(frozen=True, slots=True)
class TerminalRimSection:
    ordinal: int
    registered: tuple[int, ...]
    strip_rgb_hex: str
    connected: bool = False
    rays: tuple[NativeRimRayPair, ...] = ()
    measured_height_px: FiniteInterval | None = None

    def __post_init__(self):
        traces = tuple(r.trace for r in self.rays)
        if (not self.strip_rgb_hex or self.ordinal < 1 or len(self.registered) < 2*SPATIAL_SUPPORT_REGION_COUNT
                or self.registered != tuple(sorted(set(self.registered)))
                or traces and (not self.connected or traces != tuple(sorted(set(traces)))
                               or not set(self.registered) <= set(traces))
                or self.measured_height_px is not None and not self.rays):
            raise ValueError("terminal rim lost its original trace set or continuous film base")


@dataclass(frozen=True, slots=True)
class TerminalRimHeightRead:
    interior: NativeRimHeightRead
    sections: tuple[TerminalRimSection, ...]
    observation_ids: tuple[ObservationId, ...]
    measured_height_px: FiniteInterval | None

    def __post_init__(self):
        measured = tuple(s.measured_height_px for s in self.sections if s.measured_height_px is not None)
        if (self.interior.measured_height_px is not None or len(self.sections) > 2
                or any(a.measured_height_px is not None for a in self.interior.attempts)
                or tuple(s.ordinal for s in self.sections) != (1, len(self.interior.attempts)+2)[:len(self.sections)]
                or self.measured_height_px is not None and (len(self.sections) != 2
                    or measured != (self.measured_height_px,) or len(self.observation_ids) != 2
                    or len(set(self.observation_ids)) != 2 or any(s.connected and not s.rays for s in self.sections)
                    or any(r.top.budget_limited or r.bottom.budget_limited for s in self.sections for r in s.rays))
                or bool(self.observation_ids) != (self.measured_height_px is not None)):
            raise ValueError("terminal rim requires a single independent height from the complete strip")


def _attached_stock(strip, references, wall_slice, local, gap):
    """One actual connected body, from every signed wall column through the last measured trace."""
    pixels = strip[:, :local]
    mask = _rim_material((pixels,)*len(references), references)
    components, _ = label(mask, np.ones((3, 3), dtype=np.uint8))
    keys = np.unique(components[wall_slice, 0])
    if len(keys) != 1 or not keys[0] or len(components[wall_slice]) < gap:
        return None
    attached = components == keys[0]
    return attached if attached.any(axis=1).all() else None


def _measured_contact(patch, attached, plan, references):
    """Observe the entire edge-side response. No padding or extension outside the TIFF."""
    local, _, gap = plan.kernels
    profiles = native_rim_rgb_profiles(patch, references)
    body = _rim_material(profiles, references)
    depth = int(np.argmax(~body))
    if not 2*gap <= depth <= len(body)-local or body[depth:depth+local].any():
        return None
    link = attached[:depth]
    if (not link[0] or not link[-gap:].any() or link.sum() < 2*gap
            or not np.lib.stride_tricks.sliding_window_view(link, gap).all(axis=1).any()):
        return None
    scanner = np.asarray(plan.scanner_rgb, dtype=np.int32) - NATIVE_CODE
    contrast = math.inf
    for profile, (_, hull) in zip(profiles, references, strict=True):
        if not np.any(_distance(profile[depth:depth+gap], hull) > 0.):
            return None
        # Check the signed change at two physical scales, the full
        # attached prefix, and one complete local kernel of image.
        value = spectral_face_contrast(profile[depth-2*gap:depth+2*gap], gap, 2*gap, hull, 1)
        photo = np.median(profile[depth:depth+local], axis=0)
        if (value is None or _distance(np.median(profile[:depth], axis=0), hull) != 0.
                or _distance(photo, hull) <= NATIVE_CODE or not np.all(photo < scanner)
                or not np.all(np.median(profile[depth:depth+gap], axis=0) < scanner)):
            return None
        contrast = min(contrast, value)
    x = depth if plan.scanner_increasing else plan.length-depth
    return NativeApertureRimContact(FiniteInterval(x-1., x), (0, depth), (), contrast)


def _full_support(rays, registered, kernels):
    """Count only disjoint transverse windows. Repeat reads are constraints, never independent votes."""
    local, broad, _ = kernels
    hits = tuple(r.trace for r in rays if r.top.contact is not None and r.bottom.contact is not None)
    if not hits or hits[0]-registered[0] > local or registered[-1]-hits[-1] > local:
        return False
    step = max(b-a for a, b in zip(registered, registered[1:]))
    missing = sum(max(0, math.ceil((b-a)/step)-1) for a, b in zip(hits, hits[1:]))
    if missing > SPEC.maximum_missing_lattice_steps:
        return False
    last = -math.inf
    support = [0]*SPATIAL_SUPPORT_REGION_COUNT
    for t in hits:
        group = spatial_support_region_index(registered, t)
        if t-last >= broad and support[group] < 2:
            support[group] += 1
            last = t
    return all(n == 2 for n in support)


def _section(source, ordinal, registered, wall, core, block, plan, refs, template, work, saved):
    local, broad, gap = plan.kernels
    radius = refs[-1][0]
    first, past = wall.normal_interval
    low = min(first, registered[0]-radius)
    high = max(past, registered[-1]+radius+1)
    depth = 3*local
    sites = (high-low)*depth
    shared = (high-low)*local
    facets = sum(len(hull) for _, hull in refs)
    keep = 8192 + 12*sites
    cost = 8192 + 64*sites + (96+32*facets)*shared
    scratch = 8192 + 64*sites + (96+16*max(len(h) for _, h in refs))*shared
    if not work.reserve(Stage.STOCK_OPTICAL_RIM_CONNECTION, cost, keep+scratch, retain=keep):
        return None, False
    if source is None:
        if saved is None or (saved.ordinal, saved.registered) != (ordinal, registered):
            raise ValueError("terminal height lost a registered end or strip")
        strip = _read_rgb(saved.strip_rgb_hex, (high-low, depth))
    else:
        strip = (source if plan.scanner_increasing else source[:, ::-1])[low:high, :depth]
    wall_slice = slice(first-low, past-low)
    # The re-read must include the exact original wall pixels, not
    # merely a second region having similar film color.
    for x in range(first, past):
        offset = (x-core[0])*plan.length + (0 if plan.scanner_increasing else plan.length-depth)
        raw = block[12*offset:12*(offset+depth)]
        row = strip[x-low] if plan.scanner_increasing else strip[x-low, ::-1]
        if _rgb_bytes(row) != raw:
            raise ValueError("terminal height changed the registered stock pixels")
    encoded = _rgb_bytes(strip)
    link = _attached_stock(strip, refs, wall_slice, local, gap)
    if link is None:
        return TerminalRimSection(ordinal, registered, encoded), True

    stride = max(1, local//2)
    dense = range(registered[0], registered[-1], stride)
    n = len(registered)+len(dense)
    keep = 8192 + n*(4096 + 12*depth)
    cost = 8192 + 256*n*n + n*(8192 + 160*depth*(2*radius+1) + 32*facets*depth
                              + 128*(2*gap+1)*(local+facets))
    if not work.reserve(Stage.STOCK_OPTICAL_RIM_PLAN, cost, scratch+keep+2048*n, retain=keep):
        return TerminalRimSection(ordinal, registered, encoded, True), False
    traces = tuple(sorted(set(registered).union(dense)))
    if source is None and tuple(r.trace for r in saved.rays) != traces:
        raise ValueError("terminal rim changed its original or supplemental traces")
    near = []
    for t in traces:
        x = t-low
        patch = strip[x-radius:x+radius+1].transpose(1, 0, 2)
        near.append(NativeRimRead(_rgb_bytes(strip[x]), '', _measured_contact(patch, link[x], plan, refs)))
    del patch, link, strip
    rays = []
    for i, (t, edge) in enumerate(zip(traces, near, strict=True)):
        prior = None if source is not None else (saved.rays[i].bottom if plan.scanner_increasing else saved.rays[i].top)
        opposite = _read_edge(source, t, plan.scanner_increasing, plan, refs, work, prior)
        pair = (edge, opposite) if plan.scanner_increasing else (opposite, edge)
        rays.append(NativeRimRayPair(t, *pair))
    complete = not any(r.top.budget_limited or r.bottom.budget_limited for r in rays)
    height = None
    if complete and _full_support(rays, registered, plan.kernels):
        height = _fit_rim_height(rays, registered, template, plan)
    return TerminalRimSection(ordinal, registered, encoded, True, tuple(rays), height), complete


def measure_terminal_rims(source, query, transverse, cross_traces, extents, reach, template, contacts, cores,
                          blocks, planes, kernels, work, interior, replay=None):
    """Use a continuous edge-side film component only after all interior measurements are accounted for."""
    if (interior is None or not interior.attempts or interior.measured_height_px is not None
            or len(interior.attempts) != len(extents)-2
            or any(a.measured_height_px is not None for a in interior.attempts)
            or any(r.top.budget_limited or r.bottom.budget_limited for a in interior.attempts
                   for r in (*a.original_rays, *a.supplemental_rays))):
        return interior
    local, broad, gap = kernels
    # Both terminal searches share the original transverse registration.
    if not work.reserve(Stage.STOCK_OPTICAL_RIM_PLAN, 8192+512*len(cross_traces),
                        16384+4096*len(cross_traces), retain=8192+256*len(cross_traces)):
        return interior
    depth = math.ceil(transverse-template.frame_height_px.minimum)+broad
    if 3*local+depth >= transverse or not 2*gap <= local < broad:
        return interior
    plan = _RimPlan(transverse, depth, kernels, not contacts[0].raster_increasing, contacts[0].opposite_exterior_rgb)
    radii = (0, (local-1)//2, (broad-1)//2)
    refs = tuple(zip(radii, planes, strict=True))
    complete = True
    sections = []
    old = iter(() if replay is None else replay.sections)
    for index, ordinal in ((0, 1), (-1, len(extents))):
        extent = extents[index]
        registered = tuple(t for t in cross_traces if extent.maximum-reach < t-radii[2]-.5
                           and t+radii[2]+.5 < extent.minimum+reach)
        if len(registered) < 2*SPATIAL_SUPPORT_REGION_COUNT:
            complete = False
            break
        item, paid = _section(source, ordinal, registered, contacts[index], cores[index], blocks[index],
                              plan, refs, template, work, next(old, None))
        if item is not None:
            sections.append(item)
        if not paid:
            complete = False
            break
    valid = tuple(s for s in sections if s.measured_height_px is not None)
    ids, height = (), None
    if complete and len(valid) == 1:
        chosen, = valid
        ids = tuple(ObservationId(f"{query.query_id}:terminal-rim:{chosen.ordinal}:{side}") for side in ("top", "bottom"))
        height = chosen.measured_height_px
    result = TerminalRimHeightRead(interior, tuple(sections), ids, height)
    if source is None and replay != result:
        raise ValueError("terminal height changed the measured end, pairs or independent height")
    return result
