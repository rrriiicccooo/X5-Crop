"""Disprove a terminal photo role when a measured stock strip separates the scanner from the scene."""

from dataclasses import dataclass
import math

import numpy as np
from scipy.ndimage import label

from ...domain import Box, FiniteInterval, ObservationId
from .model import (
    BoundaryEvidenceState, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC, SPATIAL_SUPPORT_REGION_COUNT,
    independent_spatial_support_count,
)
from .native_clipped_optical_ordinals import _read_rgb, _rgb_bytes
from .native_compartment_work import NativeCompartmentStage as Stage
from .native_contact_source_faces import _flank_attached, _full_native_sign
from .native_film_material import _distance
from .observation_types import SeparatorMaterialPolarity
from .template_photo_support import native_sequence_projection


@dataclass(frozen=True, slots=True)
class PairedTerminalRead:
    high: bool
    band_id: ObservationId
    inner_edge_id: ObservationId
    outer_edge_id: ObservationId
    exterior_edge_id: ObservationId
    source_box: Box
    original_rgb_hex: str
    inner_contacts: tuple[tuple[int, int, int], ...]

    def __post_init__(self):
        keys = (self.band_id, self.inner_edge_id, self.outer_edge_id, self.exterior_edge_id)
        if (type(self.high) is not bool or not all(isinstance(key, ObservationId) for key in keys)
                or len(set(keys)) != len(keys) or not isinstance(self.source_box, Box)
                or len(self.original_rgb_hex) != 12 * self.source_box.width * self.source_box.height
                or self.inner_contacts and len(self.inner_contacts) < SPATIAL_SUPPORT_REGION_COUNT):
            raise ValueError('terminal stock lost its distinct original faces, scan edge or paid read')


@dataclass(frozen=True, slots=True)
class PairedExteriorConflict:
    role_index: int
    observation_id: ObservationId
    band_id: ObservationId
    inner_edge_id: ObservationId
    direction: int


def _points(edge, raw, sign, lattice):
    if (edge is None or edge.evidence_state != BoundaryEvidenceState.SUPPORT or edge.polarity != sign
            or edge.physical_line_region is None or edge.sequence_connection_constraint is not None
            or edge.full_direction_interval_degrees is None
            or not set(edge.trace_coordinates_px).issubset(lattice)
            or independent_spatial_support_count(lattice, edge.trace_coordinates_px) != SPATIAL_SUPPORT_REGION_COUNT):
        return ()
    points = tuple(raw.get(key) for key in edge.transition_ids)
    if (any(p is None or p.transition_id != key or p.polarity != sign
            or sign * (p.right_tone_mean - p.left_tone_mean) <= 0
            for key, p in zip(edge.transition_ids, points, strict=True))
            or tuple(p.trace_coordinate_px for p in points) != edge.trace_coordinates_px):
        return ()
    return points


def _at_departure(points, intervals):
    for point in points:
        left, right = intervals[point.trace_coordinate_px]
        bounds = point.physical_position_interval_px
        if not (bounds.minimum <= left <= point.canonical_coordinate_px <= right <= bounds.maximum):
            return False
    return bool(points)


def _registered_end(high, end, length, lattice, edges, bands, raw, donor):
    sign = 1 if high else -1
    intervals = {t: (length-far-.5, length-near-.5) if high else (near-.5, far-.5)
                 for t, (near, far) in zip(lattice, end.signed_depths, strict=True)}
    direct = _points(edges.get(end.exterior_edge), raw, sign, lattice)
    if not _at_departure(direct, intervals):
        return None
    choices = []
    for band in bands:
        if (band.observation_id == donor or band.evidence_state != BoundaryEvidenceState.SUPPORT
                or band.material_polarity != SeparatorMaterialPolarity.DARK
                or band.material_support_region_count != SPATIAL_SUPPORT_REGION_COUNT
                or band.gap_interval_px.minimum <= 0):
            continue
        a, b = (band.left_edge_observation_id, band.right_edge_observation_id)[::sign]
        inner, outer = edges.get(a), edges.get(b)
        if (inner is None or outer is None or end.exterior_edge in (a, b)
                or inner.trace_coordinates_px != outer.trace_coordinates_px
                or not set(outer.trace_coordinates_px).issubset(edges[end.exterior_edge].trace_coordinates_px)
                or not set(inner.transition_ids + outer.transition_ids).issubset(band.transition_ids)):
            continue
        outside = _points(outer, raw, sign, lattice)
        inside = _points(inner, raw, -sign, lattice)
        if inside and _at_departure(outside, intervals):
            choices.append((band, inner, outer, inside, outside + direct))
    return choices[0] if len(choices) == 1 else None


def _crossing(mask):
    components, _ = label(mask)
    roots = set(components[:, 0]) & set(components[:, -1]) - {0}
    return components == next(iter(roots)) if len(roots) == 1 else None


def _separating_strip(stock, box, lattice, inner, high, depths, length, guard, radius):
    """Require one continuous strip beyond the complete photo envelope and before every scanner departure."""
    axis = np.arange(box.top, box.bottom)[:, None]
    first = max(far for _, far in depths)
    outer = length-first-.5 if high else first-.5
    position = inner.effective_full_position_interval_px
    limits = [native_sequence_projection(position, inner.full_direction_interval_degrees,
        inner.reference_trace_px, inner.physical_line_region, FiniteInterval(t-radius-.5, t+radius+.5))
        for t in range(lattice[0], lattice[-1]+1)]
    domain = ((axis-.5 > np.array([x.maximum for x in limits])) & (axis+.5 <= outer) if high else
              (axis+.5 < np.array([x.minimum for x in limits])) & (axis-.5 >= outer))
    piece = _crossing(domain & stock[:, lattice[0]-box.left:lattice[-1]-box.left+1])
    if piece is None:
        return False
    for trace in lattice:
        runs = np.flatnonzero(np.diff(np.r_[0, piece[:, trace-lattice[0]], 0]))
        if not np.any(runs[1::2] - runs[::2] >= guard):
            return False
    return True


def _inner_contacts(window, box, stock, scenes, body, inner, points, high, guard, width, radius):
    contacts = []
    side = -1 if high else 1
    for point in points:
        trace = point.trace_coordinate_px
        interval = point.physical_position_interval_px
        first = max(box.top + width, math.ceil(interval.minimum + .5))
        last = min(box.bottom - width, math.floor(interval.maximum + .5))
        for t in range(trace-radius, trace+radius+1):
            bounds = inner.physical_line_region.project(t)
            column = t-box.left
            for cut in range(first, last+1):
                row = cut-box.top
                if (bounds.contains(cut-.5) and _flank_attached(stock, scenes, body, row, column, side, guard)
                        and _full_native_sign(window[row-width:row+width, column], guard, width, side)):
                    contacts.append((trace, t, cut))
                    break
            else:
                continue
            break
        else:
            return ()
    return tuple(contacts)


def _verify(window, box, high, length, lattice, end, planes, witnesses, inner, inside, outside, guard, width, radius):
    # The scanner can lie beyond a second sliver of material or a bright
    # seam. Never identify the first bright seam as the scanner edge.
    stored = _read_rgb(end.original_profiles, (len(lattice), len(end.original_profiles)//(12*len(lattice))))
    oriented = window[::-1] if high else window
    if (len(oriented) < stored.shape[1] or not np.array_equal(
            oriented[:stored.shape[1], np.array(lattice)-box.left].transpose(1, 0, 2), stored)):
        raise ValueError("terminal strip changed the signed scanner profiles")
    mask = np.empty(window.shape[:2], dtype=bool)
    for row in range(0, len(window), 16):
        mask[row:row+16] = _distance(window[row:row+16], planes) == 0
    stock = _crossing(mask)
    if stock is None or not _separating_strip(stock, box, lattice, inner, high, end.signed_depths,
                                             length, guard, radius):
        return ()
    scenes, _ = label(~stock)
    outward = scenes[::-1] if high else scenes
    exterior = outward[0, 0]
    if not exterior or not np.all(outward[0] == exterior):
        return ()
    for trace, (near, _) in zip(lattice, end.signed_depths, strict=True):
        if not np.all(outward[:near, trace-box.left] == exterior):
            return ()
    for point in outside:
        column = point.trace_coordinate_px-box.left
        a, b = math.floor(point.canonical_coordinate_px), math.ceil(point.canonical_coordinate_px)
        if not box.top <= a <= b < box.bottom or not np.all(
                scenes[a-box.top:b+1-box.top, column] == exterior):
            return ()
    body = None
    for ray in witnesses:
        cell = ray.cell
        rows = slice(cell.top-box.top, cell.bottom-box.top)
        patch = scenes[rows, cell.left-box.left:cell.right-box.left]
        if _rgb_bytes(window[rows, ray.trace-box.left]) != ray.original_rgb_hex:
            raise ValueError("terminal strip changed an original scene ray")
        if body is None:
            body = patch[0, 0]
        if not body or body == exterior or not np.all(patch == body):
            return ()
    return _inner_contacts(window, box, stock, scenes, body, inner, inside, high, guard, width, radius)


def measure_paired_terminals(source, shape, query, lattice, count, ends, confirmed, edges, bands, raw, stock,
                             work, scratch, *, replay=()):
    if len(ends) != 2 or any(e.exterior_edge is None for e in ends) or not confirmed:
        return ()
    size = (len(lattice) + len(confirmed) + len(edges) + len(bands)
            + sum(len(b.transition_ids) for b in bands))
    if not work.reserve(Stage.TERMINAL_STOCK_PLAN, 8192 + 512*size*(1+len(lattice)), scratch+8192+1024*size):
        return ()
    scale = query.boundary_axis_scale_px_per_mm.maximum
    guard = SPEC.transition_gap_px(scale)
    width = 2*((SPEC.local_window_px(scale)-1)//2)+1
    radius = (SPEC.local_window_px(query.trace_axis_scale_px_per_mm.maximum)-1)//2
    length, transverse = shape
    if not radius <= lattice[0] < lattice[-1] < transverse-radius:
        return ()
    reads = []
    for high, end in zip((False, True), ends, strict=True):
        match = _registered_end(high, end, length, lattice, edges, bands, raw, stock.observation_id)
        if match is None:
            continue
        band, inner, outer, inside, outside = match
        witnesses = {}
        for ray in confirmed:
            if ray.ordinal != (count if high else 1) or not ray.separate_from_stock:
                continue
            other = witnesses.get(ray.region)
            if other is None or (ray.cell.top > other.cell.top if high else ray.cell.bottom < other.cell.bottom):
                witnesses[ray.region] = ray
        if (len(witnesses) != SPATIAL_SUPPORT_REGION_COUNT
                or len({r.scene_parent_id for r in witnesses.values()}) != len(witnesses)):
            continue
        cells = tuple(ray.cell for ray in witnesses.values())
        depth = len(end.original_profiles)//(12*len(lattice))
        box = Box(min(lattice[0]-radius, *(c.left for c in cells)),
                  min(length-depth, *(c.top for c in cells)) if high else 0,
                  max(lattice[-1]+radius+1, *(c.right for c in cells)),
                  length if high else max(depth, *(c.bottom for c in cells)))
        n, facets = box.width*box.height, len(stock.planes)
        vertices = len(inner.physical_line_region.vertices)
        cuts = (2*radius+1)*sum(2+math.ceil(p.physical_position_interval_px.maximum
            - p.physical_position_interval_px.minimum) for p in inside)
        keep = 8192 + 12*n + 512*len(inside)
        visits = (65536 + (512+16*facets)*n + 256*(1+vertices)*box.width
                  + (128+16*vertices+32*(guard+width))*cuts)
        peak = scratch + keep + 65536 + 128*n + (1024+512*facets)*box.width + 1024*size
        if not work.reserve(Stage.STOCK_OPTICAL_TERMINAL_ATTACH, visits, peak, retain=keep):
            continue
        if source is None:
            if len(reads) >= len(replay):
                raise ValueError("missing registered terminal stock read")
            encoded = replay[len(reads)].original_rgb_hex
            window = _read_rgb(encoded, (box.height, box.width))
        else:
            window = source[box.top:box.bottom, box.left:box.right]
            encoded = _rgb_bytes(window)
        contacts = _verify(window, box, high, length, lattice, end, np.asarray(stock.planes),
                           witnesses.values(), inner, inside, outside, guard, width, radius)
        reads.append(PairedTerminalRead(high, band.observation_id, inner.observation_id,
                                       outer.observation_id, end.exterior_edge, box, encoded, contacts))
        del window
    return tuple(reads)


def paired_exterior_conflict(reads, variants, edges, *, work_limit):
    """Only the identical unshifted raw scanner edge in every variant can be contradicted."""
    if not reads or not variants:
        return None, 0
    count = variants[0].template.count
    direction = variants[0].template.direction
    spent = 0
    for read in reads:
        edge = edges.get(read.exterior_edge_id)
        if not read.inner_contacts or edge is None or edge.physical_line_region is None:
            continue
        cost = 16 + (32 + 4*len(edge.physical_line_region.vertices))*len(variants)
        if spent + cost > work_limit:
            break
        spent += cost
        index = 2*count-1 if read.high == (direction > 0) else 0
        for fit in variants:
            if fit.template.count != count or fit.template.direction != direction:
                break
            binding = fit.role_bindings[index]
            if binding is None or binding.observation_id != read.exterior_edge_id:
                break
            line = binding.line_evidence
            if (line is None or line.observation_id != edge.observation_id
                    or line.reference_trace_px != edge.reference_trace_px
                    or line.physical_line_region != edge.physical_line_region
                    or line.sequence_connection_constraint is not None
                    or line.physical_position_offset_px != FiniteInterval.exact(0.0)):
                break
        else:
            return PairedExteriorConflict(index, edge.observation_id, read.band_id,
                                          read.inner_edge_id, direction), spent
    return None, spent
