"""Bracket measured photos between bonded stock walls, without fitting a position or pitch."""

from dataclasses import dataclass
import math

import numpy as np

from ...domain import Box, FiniteInterval, ObservationId
from .model import (NATIVE_CODE, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC,
                    SPATIAL_SUPPORT_REGION_COUNT, spatial_support_region_index)
from .native_bracketed_size import BracketedPhotoWidth, bracket_cells
from .native_clipped_optical_ordinals import _read_rgb, _rgb_bytes
from .native_compartment_work import NativeCompartmentStage as Stage
from .native_paired_exterior import _outside_rails
from .native_projected_ends import _separate
from .template_frame_width import DirectFrameWidthObservation, NativeCompartmentWidthEvidence


@dataclass(frozen=True, slots=True)
class InwardWidthRead:
    role_index: int
    trace: int
    original_rgb_hex: str
    positive: Box | None


@dataclass(frozen=True, slots=True)
class ProjectedWidthRead:
    sites: tuple[InwardWidthRead, ...]
    faces: tuple[BracketedPhotoWidth, ...]
    evidence: NativeCompartmentWidthEvidence | None
    # Indices into the existing, independently measured image patches.
    terminal_sites: tuple[tuple[int, ...], tuple[int, ...]] = ((), ())

    def __post_init__(self):
        keys = tuple((s.role_index, s.trace) for s in self.sites)
        if (not keys or keys != tuple(sorted(set(keys))) or len(self.terminal_sites) != 2
                or any(group and (len(set(group)) != SPATIAL_SUPPORT_REGION_COUNT
                    or len(group) != SPATIAL_SUPPORT_REGION_COUNT or min(group) < 0) for group in self.terminal_sites)
                or any(not s.original_rgb_hex or s.role_index < 2 or s.positive is not None
                       and not s.positive.left <= s.trace < s.positive.right for s in self.sites)
                or self.evidence is None and any(self.terminal_sites)):
            raise ValueError("inward width lost an original strip or terminal region")
        ordinals = tuple(f.ordinal for f in self.faces)
        if ordinals != tuple(sorted(set(ordinals))):
            raise ValueError("each inner photo may supply width only once")
        for f in self.faces:
            for high, pair in enumerate((f.first, f.last)):
                if any(i >= len(self.sites) or self.sites[i].role_index != 2*f.ordinal-2+high
                       or self.sites[i].positive is None for i in pair):
                    raise ValueError("a width bracket needs two observations of its own face")
        if self.evidence is not None and (len(self.evidence.pairs) != len(self.faces) or any(
                p.width_px.minimum != f.end.minimum-f.start.maximum
                or p.width_px.maximum > f.end.maximum-f.start.minimum
                for f, p in zip(self.faces, self.evidence.pairs, strict=True))):
            raise ValueError("width must retain the measured inner and outer bounds")


def _control(wall, rgb, t, radius, g):
    low, high = wall.original_stock_columns
    if not low <= t-radius <= t+radius < high:
        return None
    mask = wall.material[:, t-radius:t+radius+1]
    centre = mask[:, radius-g:radius+g+1]
    if (not mask.any(axis=1).all() or any(2*np.count_nonzero(m) <= m.size
            for m in (mask, centre, mask[:, radius]))):
        return None
    return np.median(rgb[:, t-g:t+g+1][centre], axis=0)


def _first_positive(strip, control, planes, stock, rails, kernels):
    from .native_paired_partition_texture import _separated_texture

    local, broad, g = kernels
    # Inspect the first full local footprint with a common rising
    # channel. No later location can replace a failed verification.
    above = np.all(strip > stock+NATIVE_CODE, axis=1)
    runs = np.lib.stride_tricks.sliding_window_view(above, local, axis=0)
    hits = np.flatnonzero(runs.all(axis=2).any(axis=1))
    if not hits.size:
        return None
    start = int(hits[0])
    if start+broad > len(strip):
        return None
    patch = strip[start:start+broad]
    inner = patch[:local]
    rising = inner.min(axis=(0, 1)) > np.maximum(control+NATIVE_CODE, stock+NATIVE_CODE)
    for block in (inner, patch):
        delta = block.mean(axis=(0, 1))-control
        if np.count_nonzero(delta > NATIVE_CODE) < 2 or delta.mean() <= NATIVE_CODE:
            return None
        rising &= delta > NATIVE_CODE
    if (not rising.any() or not _outside_rails(patch, np.median(inner.reshape(-1, 3), axis=0), rails)
            or not _separated_texture(patch, patch[:, g], planes, rails[-1], g, local//2)):
        return None
    return start


def _bracket(ordinal, sites, traces, reference, local, walls):
    ends = []
    regions = set()
    for high in (0, 1):
        role = 2*ordinal-2+high
        rows = tuple((i, s.positive, spatial_support_region_index(traces, s.trace), s.trace)
                     for i, s in enumerate(sites) if s.role_index == role and s.positive is not None)
        regions.update(row[2] for row in rows)
        pair = bracket_cells(rows, reference, local, high)
        if not pair:
            return None
        ends.append(pair)
    if len(regions) != SPATIAL_SUPPORT_REGION_COUNT:
        return None
    (start, a), (end, b) = ends
    left, right = walls[ordinal-2:ordinal]
    if not left.first+len(left.material)-.5 <= start < end <= right.first-.5:
        return None
    return BracketedPhotoWidth(ordinal, a, b, FiniteInterval(left.first-.5, start),
                               FiniteInterval(end, right.first+len(right.material)-.5))


def width_face_id(query, ordinal, high):
    side = 'end' if high else 'start'
    return ObservationId(f"{query.query_id}:projected-width:{ordinal}:{side}")


def _widths(faces, query, template, source_id):
    # No best-pair selection. Preserve every complete independent pair
    # that tightens the lower limit and reject any incompatible support.
    domain = template.frame_width_px
    pairs, identities = [], []
    for face in faces:
        low = face.end.minimum-face.start.maximum
        high = min(domain.maximum, face.end.maximum-face.start.minimum)
        if not domain.minimum < low < high:
            return None
        a, b = (width_face_id(query, face.ordinal, high) for high in (False, True))
        pairs.append(DirectFrameWidthObservation(a, b, a, b, FiniteInterval(low, high)))
        identities.extend((a, b))
    if len(pairs) < 2 or max(p.width_px.minimum for p in pairs) > min(p.width_px.maximum for p in pairs):
        return None
    return NativeCompartmentWidthEvidence(source_id, query.lane_id, tuple(identities), tuple(pairs))


def beyond_neighbor(high, face, box, normal, reach, slope, guard):
    pad = max(abs(box.left-normal*.5), abs(box.right-normal*.5))*slope+2*guard
    if high:
        return box.top-.5 > face.start.maximum+reach+pad+1e-7
    return box.bottom-.5 < face.end.minimum-reach-pad-1e-7


def _terminal_sites(high, faces, texture, traces, normal, width, guard):
    # A near-wall scene in the last photo must lie beyond even the widest
    # preceding exposure. Use the opposite end of that exposure, never
    # the proposed terminal edge, and keep the entire projected patch.
    count = len(texture.projected_chain)
    index = count-1 if high else 2
    face = next((f for f in faces if f.ordinal == index), None)
    if face is None:
        return ()
    chains = texture.projected_ends.chains
    band = texture.projected_band
    angle = math.radians(SPEC.maximum_measurable_line_angle_degrees)
    reach = width.maximum/math.cos(angle)
    choices = {}
    for i, ray in enumerate(texture.confirmed):
        b = ray.cell
        if (ray.ordinal != (count if high else 1) or ray.trace not in traces or not ray.separate_from_stock
                or not band.columns[0] <= b.top < b.bottom <= band.columns[1]
                or not band.transverse.minimum <= b.left-.5 < b.right-.5 <= band.transverse.maximum):
            continue
        if (not beyond_neighbor(high, face, b, normal, reach, math.tan(angle), guard)
                or any(ray.scene_parent_id == r.scene_parent_id or not _separate(b, r.cell)
                       for row in chains for r in row)
                or (b.bottom+guard >= min(row[-1].cell.top for row in chains) if high else
                    b.top-guard <= max(row[0].cell.bottom for row in chains))):
            continue
        region = spatial_support_region_index(traces, ray.trace)
        if region == ray.region:
            score = b.bottom if high else -b.top
            choices[region] = min(choices.get(region, (score, i)), (score, i))
    if len(choices) != SPATIAL_SUPPORT_REGION_COUNT:
        return ()
    selected = tuple(choices[i][1] for i in range(SPATIAL_SUPPORT_REGION_COUNT))
    if any(not _separate(texture.confirmed[i].cell, texture.confirmed[j].cell)
           for k, i in enumerate(selected) for j in selected[k+1:]):
        return ()
    return selected


def measure_projected_width(source, shape, query, template, texture, walls, blocks, planes, stock, rails, work, replay):
    band = texture.projected_band
    if (band is None or band.columns is None or len(walls) < 3 or template.direction != 1
            or len(walls)+1 != template.count or len(walls) != len(blocks)):
        return None
    scale = query.boundary_axis_scale_px_per_mm.maximum
    local, broad, g = SPEC.local_window_px(scale), SPEC.broad_material_window_px(scale), SPEC.transition_gap_px(scale)
    radius = (SPEC.broad_material_window_px(query.trace_axis_scale_px_per_mm.maximum)-1)//2
    traces = query.trace_positions_px
    depth = math.ceil(max(template.gap_prior_px.maximum, template.pitch_px.maximum-template.frame_width_px.minimum))
    count = template.count
    n = 2*(count-2)*len(traces)
    if (not traces or not 0 < g < local < broad <= depth or g > radius
            or any(a+2*radius >= b for a, b in zip(traces, traces[1:]))
            or traces[0]-radius < 0 or traces[-1]+radius >= shape[1]):
        return None
    cells = sum(len(w.material) for w in walls)
    total = sum(map(len, blocks))
    area = depth*(2*g+1)
    facets = sum(map(len, planes))
    height = texture.projected_height.rim.attempts
    cross = sum(len(a.original_rays)+len(a.supplemental_rays) for a in height)
    size = len(texture.confirmed)+n+cells+cross
    visits = 32768+4*total+256*size*(count+1)+128*n*(len(traces)+cells*(2*radius+1))
    scratch = 65536+2*total+2048*size+256*area
    if not work.reserve(Stage.MATERIAL_FACE_WIDTH, visits, scratch):
        return None
    rgb = tuple(_read_rgb(b, (len(w.material), shape[1])) for w, b in zip(walls, blocks, strict=True))
    controls = {(j, t): _control(wall, rgb[j], t, radius, g)
                for j, wall in enumerate(walls) for t in traces}
    planned = sum(controls[j, t] is not None for i in range(count-2) for j in (i, i+1) for t in traces)
    keep = 16384+planned*(1024+12*area)
    cost = planned*(128*area+broad*((512+32*facets)*(2*g+1)+256+96*facets+64*local))
    peak = keep+scratch+(1024+512*facets)*broad*(2*g+1)
    if not planned or not work.reserve(Stage.MATERIAL_FACE_WIDTH, cost, peak, retain=keep):
        return None
    sites, faces = [], []
    for ordinal in range(2, count):
        left, right = walls[ordinal-2:ordinal]
        start, past = left.first+len(left.material), right.first
        if (past-start < 2*depth or not band.columns[0] <= start < past <= band.columns[1]):
            return None
        # Do not use pixels of any height ray, including failed reads.
        fields = [r.trace for a in height if a.physical_ordinal == ordinal
                  for r in a.original_rays+a.supplemental_rays]
        for high in (0, 1):
            limit = ((past-max(fields)-radius-1 if high else min(fields)-radius-start)
                     if fields else depth)
            length = min(depth, limit)
            if length < broad:
                continue
            for t in traces:
                control = controls[ordinal-2+high, t]
                if control is None:
                    continue
                if source is None:
                    if replay is None or len(sites) >= len(replay.sites):
                        raise ValueError("missing original inward strip")
                    strip = _read_rgb(replay.sites[len(sites)].original_rgb_hex, (length, 2*g+1))
                else:
                    strip = (source[past-length:past][::-1] if high else source[start:start+length])[:, t-g:t+g+1]
                at = _first_positive(strip, control, planes, stock, rails, (local, broad, g))
                box = None
                if at is not None:
                    top = past-at-local if high else start+at
                    cell = Box(t-g, top, t+g+1, top+local)
                    footprint = Box(cell.left, past-at-broad if high else top, cell.right,
                                    past-at if high else top+broad)
                    if (band.transverse.minimum <= cell.left-.5 < cell.right-.5 <= band.transverse.maximum
                            and all(_separate(footprint, ray.cell) for row in texture.projected_ends.chains for ray in row)):
                        box = cell
                sites.append(InwardWidthRead(2*ordinal-2+high, t, _rgb_bytes(strip), box))
        face = _bracket(ordinal, sites, traces, (shape[1]-1)*.5, local, walls)
        if face is not None:
            faces.append(face)
    if not sites:
        return None
    evidence = _widths(faces, query, template, work.source_id)
    ends = ((), ()) if evidence is None else tuple(_terminal_sites(high, faces, texture, traces, shape[1],
            template.frame_width_px, local//2) for high in (False, True))
    return ProjectedWidthRead(tuple(sites), tuple(faces), evidence, ends)
