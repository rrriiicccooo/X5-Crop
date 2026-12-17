"""Recheck a registered stock partition against both measured, nonuniform scanner ends."""

from dataclasses import dataclass, replace
import math

import numpy as np

from ...domain import FiniteInterval, ObservationId
from .model import BoundaryRole, NATIVE_CODE, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC, SPATIAL_SUPPORT_REGION_COUNT
from .native_aperture_raster import _scene_candidate_cells
from .native_aperture_rim import NativeRimHeightRead
from .native_clipped_optical_ordinals import _read_rgb, _rgb_bytes
from .native_compartment_work import NativeCompartmentStage as Stage
from .native_guarded_scene_rays import _interior_scene_plan
from .native_paired_partition_texture import _regional_chains
from .native_registered_contacts import RegisteredStripContacts, measure_registered_contacts
from .native_separated_partition import _donor
from .native_separated_rim import measure_enclosed_height
from .native_terminal_strip_texture import TerminalStripTexture, _screen_cells, _separate_photos


@dataclass(frozen=True, slots=True)
class RegisteredWallPeaks:
    role_index: int
    edge_id: ObservationId
    transition_ids: tuple[ObservationId, ...]
    span: FiniteInterval

    def __post_init__(self):
        if (self.role_index < 1 or not self.edge_id or not self.transition_ids or self.span.width <= 0
                or len(set(self.transition_ids)) != len(self.transition_ids)):
            raise ValueError("registered wall requires one original edge and its distinct trace peaks")


def _wall_peaks(walls, edges, roles, limits, work):
    """Keep raw ends of the actual registered peaks, including wide or asymmetric tails."""
    wanted = sum(len(w.original_face_pairs) for w in walls)
    rows = len(roles.raw_position_records)
    traces = len(roles.compartments[0].original_trace_bounds)
    keep = 4096+2*wanted*(512+64*traces)
    visits = 4096+32*(len(edges)+rows)+128*wanted*(1+traces)
    space = keep+8192+256*(len(edges)+rows)
    if not work.reserve(Stage.MATERIAL_FACE_WIDTH, visits, space, retain=keep):
        return ()
    by_id = {edge.observation_id: edge for edge in edges}
    if len(by_id) != len(edges) or any(not w.original_face_pairs for w in walls):
        return ()
    raw = roles.positions_by_transition
    result = {}
    for i, wall in enumerate(walls, 1):
        for pair in wall.original_face_pairs:
            for index, identity in enumerate(pair, 2*i-1):
                if identity in result:
                    if result[identity].role_index != index:
                        return ()
                    continue
                edge = by_id.get(identity)
                if (edge is None or not 0 < len(edge.transition_ids) <= traces
                        or len(set(edge.transition_ids)) != len(edge.transition_ids)
                        or any(t not in raw for t in edge.transition_ids)
                        or tuple(raw[t][0] for t in edge.transition_ids) != edge.trace_coordinates_px):
                    return ()
                spans = (edge.full_position_interval_px, edge.effective_full_position_interval_px,
                         *(raw[t][1] for t in edge.transition_ids))
                limits_here = limits[index//2]
                peak = FiniteInterval(min(p.minimum for p in spans)-.5, max(p.maximum for p in spans)+.5)
                if not limits_here.minimum <= peak.minimum < peak.maximum <= limits_here.maximum:
                    return ()
                result[identity] = RegisteredWallPeaks(index, identity, edge.transition_ids, peak)
    return tuple(result.values())


@dataclass(frozen=True, slots=True)
class RegisteredScannerEnds:
    remaining_rgb_hex: tuple[str, str]
    photo_limits: tuple[FiniteInterval, ...] = ()
    shared_contacts: tuple[tuple[int, FiniteInterval], ...] = ()

    def __post_init__(self):
        if (len(self.remaining_rgb_hex) != 2 or not all(self.remaining_rgb_hex)
                or self.photo_limits and (len(self.photo_limits) < 3
                    or any(a.maximum >= b.minimum for a, b in zip(self.photo_limits, self.photo_limits[1:]))
                    or self.shared_contacts != tuple(
                    (i, FiniteInterval(a.maximum, b.minimum))
                    for i, (a, b) in enumerate(zip(self.photo_limits, self.photo_limits[1:]), 1)))
                or not self.photo_limits and self.shared_contacts):
            raise ValueError("registered scanner ends require every measured strip between the original photos")


def _complete_exterior_depth(stripes, remaining, starts):
    """Require one common saturated channel at entry and continuous background across every column."""
    first = np.minimum(stripes[starts].min(axis=(0, 1)), remaining[0].min(axis=0))
    if first.max() < 65535-NATIVE_CODE:
        return 0
    floor = stripes.min(axis=(0, 1))
    ceiling = stripes.max(axis=(0, 1)).astype(np.int32)+NATIVE_CODE
    incomplete = np.flatnonzero(((remaining.min(axis=1) < floor) | (remaining.max(axis=1) > ceiling)).any(axis=1))
    return int(incomplete[0]) if incomplete.size else len(remaining)


def _scanner_ends(source, shape, query, template, inventory, ends, read, work, scratch, saved):
    from .native_scanner_stock_partition import scanner_stock_photo_limits

    length, transverse = shape
    depths = tuple(min(len(p.outer_rows) for p in e.profiles) for e in ends)
    traces = query.trace_positions_px
    radius = ends[0].plan.radius
    columns = transverse-len(traces)*(2*radius+1)
    gap = SPEC.transition_gap_px(query.boundary_axis_scale_px_per_mm.maximum)
    if (columns <= 0 or min(depths) <= gap or sum(depths) >= length
            or traces[0] < radius or traces[-1]+radius >= transverse
            or any(b-a <= 2*radius for a, b in zip(traces, traces[1:]))):
        return None
    pixels = columns*sum(depths)
    keep = 8192+12*pixels+512*template.count
    size = len(read.exterior_rgb_hex)
    visits = 8192+64*pixels+4*size+256*(template.count+transverse+len(read.texture.confirmed))
    peak = scratch+keep+48*pixels+4*size+128*transverse
    if not work.reserve(Stage.SCANNER_STOCK_OPPOSITE_END, visits, peak, retain=keep):
        return None
    missing = np.ones(transverse, dtype=bool)
    for t in traces:
        missing[t-radius:t+radius+1] = False
    encoded = []
    offset = 0
    actual = []
    for i, (end, depth) in enumerate(zip(ends, depths, strict=True)):
        rows = sum(len(p.outer_rows) for p in end.profiles)
        stop = offset + 12*rows*(2*radius+1)
        stripes = _read_rgb(read.exterior_rgb_hex[offset:stop], (rows, 2*radius+1))
        offset = stop
        if source is None:
            if saved is None:
                raise ValueError("registered scanner lost the complete transverse read")
            raw = saved.remaining_rgb_hex[i]
            remaining = _read_rgb(raw, (depth, columns))
        else:
            remaining = (source if not i else source[::-1])[:depth, missing]
            raw = _rgb_bytes(remaining)
        encoded.append(raw)
        starts = np.cumsum([0, *(len(p.outer_rows) for p in end.profiles[:-1])])
        actual.append(_complete_exterior_depth(stripes, remaining, starts))
    blank = RegisteredScannerEnds(tuple(encoded))
    if min(actual) <= gap:
        return blank
    limits = scanner_stock_photo_limits(inventory.geometry,
        (actual[0]-gap-.5, length-actual[1]+gap-.5), template.frame_width_px.minimum)
    if (len(limits) != template.count or any(p.width < template.frame_width_px.minimum for p in limits)
            or any(a.maximum >= b.minimum for a, b in zip(limits, limits[1:]))
            or any(not limits[r.ordinal-1].minimum <= r.cell.top-.5 < r.cell.bottom-.5
                   <= limits[r.ordinal-1].maximum for r in read.texture.confirmed)):
        return blank
    shared = tuple((i, FiniteInterval(a.maximum, b.minimum))
                   for i, (a, b) in enumerate(zip(limits, limits[1:]), 1))
    return replace(blank, photo_limits=limits, shared_contacts=shared)


@dataclass(frozen=True, slots=True)
class RegisteredStripRead:
    donor_rgb_hex: str
    exterior_rgb_hex: str = ""
    texture: TerminalStripTexture | None = None
    regional_chains: tuple[tuple[int, ...], ...] = ()
    rim: NativeRimHeightRead | None = None
    fronts: RegisteredStripContacts | None = None
    ends: RegisteredScannerEnds | None = None
    wall_peaks: tuple[RegisteredWallPeaks, ...] = ()

    @property
    def confirmed(self):
        return self.texture.confirmed

    @property
    def scene_parents(self):
        return self.texture.scene_parents

    @property
    def rim_height(self):
        return self.rim

    def __post_init__(self):
        if (not self.donor_rgb_hex or self.texture is not None and not self.exterior_rgb_hex
                or (self.rim is not None or self.fronts is not None) and not self.regional_chains):
            raise ValueError("registered strip lost its original film, exterior or scene chain")
        if self.ends is not None and (self.fronts is None or self.fronts.evidence is None
                or self.rim is None or self.rim.measured_height_px is None):
            raise ValueError("complete scanner profiles require both independent widths and height")
        if self.wall_peaks:
            limits = self.ends.photo_limits if self.ends else ()
            if (len({p.edge_id for p in self.wall_peaks}) != len(self.wall_peaks)
                    or {p.role_index for p in self.wall_peaks} != set(range(1, 2*len(limits)-1))
                    or any(not limits[p.role_index//2].minimum <= p.span.minimum < p.span.maximum
                           <= limits[p.role_index//2].maximum for p in self.wall_peaks)):
                raise ValueError("registered strip lost a wall role or crossed a measured photo limit")
        if self.regional_chains:
            texture = self.texture
            if (texture is None or not texture.chain or texture.material_lines or texture.transverse
                    or len(self.regional_chains) != 2*SPATIAL_SUPPORT_REGION_COUNT
                    or any(len(chain) != len(texture.chain) or any(not 0 <= i < len(texture.confirmed)
                        or texture.confirmed[i].region != j//2 for i in chain)
                        for j, chain in enumerate(self.regional_chains))):
                raise ValueError("registered strip requires both orders in every original region")


def _exterior(source, ends, radius, stock_limit, work, scratch, saved):
    """Only the original outer profiles can supply background, never a proposed photo."""
    rows = sum(len(p.outer_rows) for end in ends for p in end.profiles)
    size = rows*(2*radius+1)
    keep = 8192+12*size
    if not rows or not work.reserve(Stage.TERMINAL_CONTENT, 8192+128*size, scratch+keep+128*size, retain=keep):
        return "", None
    if source is None:
        if saved is None:
            raise ValueError("registered strip lost its scanner samples")
        encoded = saved.exterior_rgb_hex
        pixels = _read_rgb(encoded, (rows, 2*radius+1))
    else:
        pixels = np.concatenate([field[:len(p.outer_rows), ray.trace-radius:ray.trace+radius+1]
            for field, end in zip((source, source[::-1]), ends, strict=True)
            for ray, p in zip(end.plan.rays, end.profiles, strict=True)])
        encoded = _rgb_bytes(pixels)
    medians = np.median(pixels, axis=1)
    if not np.array_equal(medians, np.concatenate([p.outer_rows for end in ends for p in end.profiles])):
        raise ValueError("registered scanner recheck changed its original median")
    inside = np.max([np.max(p.inner_rows, axis=0) for end in ends for p in end.profiles], axis=0)
    low = pixels.min(axis=(0, 1)).astype(np.int32)
    if (np.any(low <= np.maximum(stock_limit, inside+NATIVE_CODE))
            or any(max(p.outer_rows[0]) < 65535-NATIVE_CODE for end in ends for p in end.profiles)):
        return encoded, None
    return encoded, (medians.min(axis=0)-NATIVE_CODE, pixels.max(axis=(0, 1)))


def measure_registered_strip(source, shape, query, occupancy, inventory, walls, stock, template, roles,
                             ends, cross_traces, work, *, intervals, medians, edges, replay=None):
    parts = inventory.geometry.compartments
    count = len(parts)
    if (stock.sample_radius != 0 or count < 3 or count != template.count or len(walls) != count-1
            or inventory.geometry.unassigned or inventory.shared_wall_cells or roles.direction != 1
            or roles.verified_terminal_scenes or roles.original_scene_rays or roles.paired_scene_parents
            or any(len(w.optical_sides) != 2 for w in walls)
            or tuple(e.plan.role for e in ends) != (BoundaryRole.START, BoundaryRole.END)
            or ends[0].plan.observation_id == ends[1].plan.observation_id
            or any(not template.frame_width_px.minimum <= p.source_normal_extent_px.width <= template.pitch_px.maximum
                   or p.source_normal_extent_px != q.source_normal_extent_px
                   for p, q in zip(parts, roles.compartments, strict=True))):
        return None
    traces = query.trace_positions_px
    radius = (SPEC.local_window_px(query.trace_axis_scale_px_per_mm.maximum)-1)//2
    if any(e.plan.radius != radius or tuple(r.trace for r in e.plan.rays) != traces
           or len(e.profiles) != len(traces) for e in ends):
        return None
    n, k = occupancy.occupied_cell_count, len(traces)
    scratch = 32768+1024*n+65536*count*k+4096*len(stock.planes)
    charge = 16384+512*(n*(2*k+1)+32*count*k+len(stock.normal_windows))
    if not work.reserve(Stage.GUARDED_SCENE_RAYS, charge, scratch):
        return None
    donor, planes, limit = _donor(source, shape, query, stock, work, scratch, replay, point_reference=True)
    if not donor:
        return None
    read = RegisteredStripRead(donor)
    if not planes:
        return read
    scratch += 256*sum(map(len, planes[1:]))
    encoded, exterior = _exterior(source, ends, radius, limit, work, scratch, replay)
    read = replace(read, exterior_rgb_hex=encoded)
    if exterior is None:
        return read
    cells = _scene_candidate_cells(occupancy, (), query, source_limits=(0, shape[0]))
    lattice = tuple(sorted((*traces, *((a+b)//2 for a, b in zip(traces, traces[1:]) if b-a > 1))))
    plan = _interior_scene_plan(parts, cells, lattice, both_extremes=True)
    if len({item[0] for item in plan}) != count:
        return read
    batch = _screen_cells(source, plan, inventory, planes, limit, exterior[0], query, work, scratch,
                          None if replay is None else replay.texture)
    if batch is None:
        return read
    guard = SPEC.local_window_px(query.boundary_axis_scale_px_per_mm.maximum)//2
    width = template.frame_width_px
    texture = _separate_photos(*batch, count, width, shape[1], guard)
    read = replace(read, texture=texture)
    if not texture.chain:
        return read
    maximum = width.maximum/math.cos(math.radians(SPEC.maximum_measurable_line_angle_degrees))
    chains = _regional_chains(texture.confirmed, count, maximum, shape[1], guard)
    if not chains:
        return read
    sides = tuple(s for w in walls for s in w.optical_sides)
    ceiling = tuple(map(int, np.max([exterior[1], *(s.outward_rgb_maximum for s in sides)], axis=0)))
    rim = measure_enclosed_height(source, shape, query, template, cross_traces, 1,
        parts[0].source_normal_extent_px, sides, ceiling, planes[0], work,
        None if replay is None else replay.rim, interior=True, transverse=True)
    fronts = measure_registered_contacts(source, shape, query, template, walls, ends, intervals, medians,
        planes[0], limit, work, None if replay is None else replay.fronts)
    read = replace(read, regional_chains=chains, rim=rim, fronts=fronts)
    if fronts is None or fronts.evidence is None or rim is None or rim.measured_height_px is None:
        return read
    full = _scanner_ends(source, shape, query, template, inventory, ends, read, work, scratch,
                         None if replay is None else replay.ends)
    peaks = () if full is None or not full.photo_limits else _wall_peaks(walls, edges, roles, full.photo_limits, work)
    return replace(read, ends=full, wall_peaks=peaks)
