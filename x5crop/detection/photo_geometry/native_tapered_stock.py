"""Bound a narrowing signed gap without drawing a material wall across unseen pixels."""

from dataclasses import dataclass, replace
import math

import numpy as np

from ...domain import FiniteInterval, ObservationId
from .model import (
    PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC, SPATIAL_SUPPORT_REGION_COUNT, spatial_support_region_index,
)
from .native_aperture_raster import _material_bands
from .native_aperture_rim import NativeRimHeightRead
from .native_clipped_optical_ordinals import _read_rgb, _rgb_bytes
from .native_closing_field import ClosingFieldRead, measure_closing_field
from .native_closing_scenes import measure_closing_scenes
from .native_closing_stock import ClosingStockContact, closing_contact
from .native_compartment_work import NativeCompartmentStage as Stage
from .native_film_material import _distance, _strict_interior_windows
from .native_guarded_scene_rays import GuardedSceneRay
from .native_material_compartments import NativeCompartmentUnassignedWitness, NativeMaterialPartition
from .native_neighboring_stock import StockRailAnchor, independent_inner_flanks, measure_stock_chains
from .native_paired_advance import ClosingAdvance, PairedAdvance, measure_closing_advance, measure_paired_advance
from .native_strip_rim import measure_strip_rim
from .native_strip_registration import paired_stock_probes
from .native_tapered_faces import TaperedFaceRead, measure_tapered_faces
from .native_tapered_scan import TaperedScanRead, measure_tapered_scan
from .native_tapered_terminal import StockEndRead, measure_stock_ends
from .native_wall_continuation import WallContinuation, measure_wall_continuations
from .native_wall_contacts import measure_wall_contacts
from .native_seam_coverage import measure_visible_seam
from .native_wall_scene import WallSceneRead
from .observation_types import BoundaryEdgeMeasurementBasis as Basis, SeparatorBandMeasurementBasis as Band
from .robust_line_fit import intersect_physical_line_regions, physical_line_region_intersection_work_bound
from .template_photo_support import native_sequence_projection


@dataclass(frozen=True, slots=True)
class TaperedGap:
    ordinal: int
    cores: tuple[tuple[int, int], ...]
    band_ids: tuple[ObservationId, ObservationId]
    original_rgb_hex: str
    paired_bounds: tuple[tuple[int, FiniteInterval], ...]
    line_bounds: tuple[tuple[float, FiniteInterval], ...]
    shared: FiniteInterval
    closing: ClosingStockContact | None = None
    joint_output_bounds: tuple[tuple[float, FiniteInterval], ...] = ()

    def __post_init__(self):
        if (self.closing is not None and (len(self.closing.reference.windows) != len(self.cores)
                or self.closing.missing_trace not in {t for t, _ in self.paired_bounds})):
            raise ValueError("closing component lost its paired stock walls or open end")
        if (not 1 <= self.ordinal <= len(self.cores)+1 or len(self.cores) < 2
                or len(self.band_ids) != 2 or len(set(self.band_ids)) != 2 or not self.original_rgb_hex
                or any(a >= b for a, b in self.cores)
                or any(b >= c for (_, b), (c, _) in zip(self.cores, self.cores[1:]))
                or len(self.line_bounds) < len(self.paired_bounds)+2
                or tuple(t for t, _ in self.line_bounds) != tuple(sorted({t for t, _ in self.line_bounds}))
                or self.line_bounds[0][0] != -.5
                or any(not self.shared.minimum <= b.minimum < b.maximum <= self.shared.maximum
                       for _, b in self.line_bounds)
                or len(self.paired_bounds) < SPATIAL_SUPPORT_REGION_COUNT
                or tuple(t for t, _ in self.paired_bounds) != tuple(sorted({t for t, _ in self.paired_bounds}))
                or any(not self.shared.minimum <= b.minimum < b.maximum <= self.shared.maximum
                       for _, b in self.paired_bounds)):
            raise ValueError("partial separation requires ordered signed measurements and a shared envelope")
        if self.joint_output_bounds and (
                len(self.joint_output_bounds) != len(self.line_bounds)
                or any(t != u or not a.minimum <= b.minimum <= b.maximum <= a.maximum
                       for (t, a), (u, b) in zip(self.line_bounds, self.joint_output_bounds, strict=True))):
            raise ValueError("joint output projection changed the measured seam domain")

    @property
    def span_count(self):
        return len(self.paired_bounds)+len(self.line_bounds)

    def extent(self, transverse, first, last):
        if self.closing is not None:
            return self.shared
        return _shared_extent(self.paired_bounds, self.line_bounds, transverse, first, last)

    def at_trace(self, trace):
        return self.shared

    def projected_extent(self, transverse, first, last):
        return _gap_extent(self.paired_bounds, self.line_bounds, transverse, self.closing, first, last)

    def visible_extent(self, transverse, first, last):
        return _gap_extent(self.paired_bounds, self.joint_output_bounds or self.line_bounds,
                           transverse, self.closing, first, last)


@dataclass(frozen=True, slots=True)
class TaperedStockRead:
    gap: TaperedGap
    original_cells: tuple[str, ...]
    chains: tuple[tuple[GuardedSceneRay, ...], ...]
    anchors: tuple[StockRailAnchor, ...]
    kernels: tuple[int, int, int]
    flanks: tuple[tuple[GuardedSceneRay, ...], ...]
    wall_scenes: tuple[tuple[WallSceneRead, ...], ...]
    faces: TaperedFaceRead | None
    terminals: tuple[StockEndRead, ...] = ()
    rim: NativeRimHeightRead | None = None
    scan: TaperedScanRead | None = None
    paired_advance: PairedAdvance | None = None
    closing_rim: NativeRimHeightRead | None = None
    closing_advance: ClosingAdvance | None = None
    wall_continuations: tuple[WallContinuation, ...] = ()
    closing_field: ClosingFieldRead | None = None

    def __post_init__(self):
        n = len(self.gap.cores)+2
        local, broad, short = self.kernels
        sites = tuple(r for row in (*self.chains, *self.flanks) for r in row)
        closing = self.gap.closing is not None
        if self.wall_continuations and (not closing or not self.closing_rim or self.closing_rim.measured_height_px is None
                or len({(r.role_index+1)//2 for r in self.wall_continuations}) != len(self.wall_continuations)
                or any(not 0 < r.role_index < 2*n-1 or (r.role_index+1)//2 == self.gap.ordinal
                       for r in self.wall_continuations)):
            raise ValueError("a continuation requires a distinct through wall with the original measured order")
        advance = self.closing_advance
        if self.closing_field is not None:
            field = self.closing_field.protection
            suppliers = {(r.role_index, r.face_id, r.edge_id, r.partner_id) for r in self.wall_continuations}
            if advance is None or field is not None and (
                    field.advance != advance or field.shared != self.gap.shared or field.guard != local//2
                    or any((v.role_index, v.face_id, v.edge_id, v.peer_id) not in suppliers for v in field.limits)
                    or len(field.intervals) != n or self.closing_rim is None
                    or field.height_ids != self.closing_rim.observation_ids
                    or field.height != self.closing_rim.measured_height_px):
                raise ValueError("closing field lost its original gap, height or paired advance")
        if advance is not None and (not closing or not self.closing_rim or self.closing_rim.measured_height_px is None
                or advance.slot+1 != self.gap.ordinal or advance.band_ids[1:] != self.gap.band_ids
                or advance.band_ids[0] != self.gap.closing.reference.band_ids[advance.slot-1]
                or self.gap.closing.missing_trace not in advance.traces):
            raise ValueError("interior advance lost its measured stock supplier or closing component")
        if (len(self.anchors) != n-2 or len(self.chains) != 2 or len(self.original_cells) < (n if closing else 2*n)
                or not 0 < short < local < broad
                or any(len(a.sides) != 2 or not low-.5 <= a.support.minimum < a.support.maximum <= past-.5
                       for a, (low, past) in zip(self.anchors, self.gap.cores, strict=True))
                or len(self.flanks) != n or not closing and (self.flanks[0] or self.flanks[-1])
                or any(len(group) > (1 if closing else 2) for group in self.flanks)
                or any(r.ordinal != i or not r.separate_from_stock
                       for i, group in enumerate(self.flanks, 1) for r in group)
                or any(tuple(r.ordinal for r in row) != tuple(range(1, n+1)) for row in self.chains)
                or any(not r.separate_from_stock for row in self.chains for r in row)
                or len({r.scene_parent_id for r in sites}) != len(sites)
                or len({r.cell for r in sites}) != len(sites)):
            raise ValueError("partial gap needs both independent complete photo orders")
        if self.wall_scenes and (len(self.wall_scenes) != n
                or any(len(group) > 2 or group and i in (1, n, self.gap.ordinal, self.gap.ordinal+1)
                       or any(item.origin.ordinal != i for item in group)
                       for i, group in enumerate(self.wall_scenes, 1))):
            raise ValueError("wall texture needs two actual neighboring separators")
        if closing and (self.faces is not None or self.wall_scenes):
            raise ValueError("a closing component cannot assign a face or a wall tip")
        if self.closing_rim is not None and (not closing or self.rim is not None or self.terminals or self.scan is not None
                or self.paired_advance is not None
                or any(not 1 < a.physical_ordinal < n or a.physical_ordinal in (self.gap.ordinal, self.gap.ordinal+1)
                       for a in self.closing_rim.attempts)):
            raise ValueError("a closing height requires two independent complete walls")
        if self.faces is not None and self.faces.traces != tuple(t for t, _ in self.gap.paired_bounds):
            raise ValueError("partial divider color check must include every measured pair")
        advance = self.paired_advance
        if advance is not None and (self.gap.ordinal != 1 or self.scan is None or not self.scan.protection
                or self.face_order != (1, *advance.face_ids[:2]) or self.gap.band_ids != advance.band_ids[:2]
                or self.faces.traces != advance.traces or not self.end_faces or not self.end_faces[0].photo_contact
                or self.end_faces[0].photo_contact.line.observation_id != advance.entry_id):
            raise ValueError("adjacent advances require the original entrance, shared stock and full scan")
        if self.terminals and (self.face_order is None
                or tuple(r.high for r in self.terminals) != tuple(sorted({r.high for r in self.terminals}))
                or len({r.edge_id for r in self.terminals}) != len(self.terminals)):
            raise ValueError("end observations must keep the complete original order")
        if self.rim is not None and (
                len(self.end_faces) != 2 or any(not 1 < item.physical_ordinal < n
                or item.physical_ordinal in (self.gap.ordinal, self.gap.ordinal+1) for item in self.rim.attempts)):
            raise ValueError("a height reading needs complete through walls on both sides")
        if self.scan is not None:
            scan = self.scan.protection
            if (self.rim is None or self.rim.measured_height_px is None
                    or not 1 <= len(self.scan.borders) <= 4 or scan is not None and (
                        len(self.scan.borders) != 4 or scan.terminals != tuple(t.edge_id for t in self.terminals)
                        or scan.height_ids != self.rim.observation_ids or scan.height != self.rim.measured_height_px
                        or scan.shared != self.gap.shared or scan.partial_ordinal != self.gap.ordinal
                        or scan.guard != local//2 or len(scan.intervals) != n)):
                raise ValueError("connected scan lost the original height, terminals or shared protection")

    @property
    def continued_faces(self):
        return tuple((r.role_index, r.edge_id, r.partner_id, r.face_id)
                     for r in self.wall_continuations if r.face_id is not None)

    @property
    def end_faces(self):
        return tuple(r.face for r in self.terminals if r.face is not None)

    @property
    def face_order(self):
        if self.faces is None or not self.faces.confirmed:
            return None
        return (self.gap.ordinal, *self.faces.direct_pair)

    def scene_tips(self, partition, shared):
        # A witness of the interrupted seam itself, or a photo with any
        # unresolved cell, cannot borrow an interior wall's assignment.
        if (self.face_order is None or not self.wall_scenes
                or any(not item.intersected_ordinals for item in partition.unassigned)):
            return ()
        blocked = {i for item in partition.unassigned for i in item.intersected_ordinals}
        blocked.update(i for _, wall in shared for i in (wall, wall+1))
        result = []
        for ordinal, group in enumerate(self.wall_scenes, 1):
            if ordinal in blocked or not group:
                continue
            domain = partition.compartments[ordinal-1].source_normal_extent_px
            for r in group:
                if r.tip is None:
                    continue
                high = r.outside.top >= r.origin.cell.bottom
                if (not r.scene_parent_id or r.tip.height != self.kernels[2]
                        or not domain.minimum <= r.tip.top-.5 < r.tip.bottom-.5 <= domain.maximum):
                    continue
                result.append((2*(ordinal-1)+int(high), r.tip, r.scene_parent_id))
        return tuple(result)


def _line_extent(projections, first, last):
    """All admitted lines are affine. Joining upper/lower extremes encloses every line between them."""
    low, high = math.inf, -math.inf
    for (a, left), (b, right) in zip(projections, projections[1:]):
        if b < first or a > last:
            continue
        for trace in (max(a, first), min(b, last)):
            fraction = (trace-a)/(b-a)
            low = min(low, left.minimum + fraction*(right.minimum-left.minimum))
            high = max(high, left.maximum + fraction*(right.maximum-left.maximum))
    return low, high


def _shared_extent(rows, projections, transverse, first=-.5, last=None):
    """Bound each interval up to its midpoint from BOTH raw flanks. Include both outer tips."""
    slope = math.tan(math.radians(SPEC.maximum_measurable_line_angle_degrees))
    if last is None:
        last = transverse-.5
    if not -.5 <= first <= last <= transverse-.5 or projections[-1][0] != transverse-.5:
        raise ValueError("partial gap lost the transverse raster")
    low, high = _line_extent(projections, first, last)
    for i, (trace, limits) in enumerate(rows):
        a = max(first, (trace+rows[i-1][0])*.5) if i else first
        b = min(last, (rows[i+1][0]+trace)*.5) if i+1 < len(rows) else last
        if a > b:
            continue
        drift = max(abs(trace-a), abs(b-trace))*slope
        low = min(low, limits.minimum-drift)
        high = max(high, limits.maximum+drift)
    return FiniteInterval(low, high)


def _gap_extent(bounds, original, transverse, closing, first=-.5, last=None):
    shared = _shared_extent(bounds, original, transverse, first, last)
    if closing is None:
        return shared
    # A peak at the open end cannot shorten the last intact pair's reach.
    intact = tuple(row for row in bounds if row[0] != closing.missing_trace)
    extended = _shared_extent(intact, original, transverse, first, last)
    return FiniteInterval(min(shared.minimum, extended.minimum), max(shared.maximum, extended.maximum))


def _registered_rays(shape, query, records, edges, raw, work):
    """The two groupings of one acquisition cannot vote as independent exposures."""
    traces = query.trace_positions_px
    origin = None
    pairs = tuple((edges.get(b.left_edge_observation_id), edges.get(b.right_edge_observation_id)) for b in records)
    for sign, faces in zip((-1, 1), zip(*pairs, strict=True), strict=True):
        if (any(f is None or f.polarity != sign or not f.physical_line_region or not f.full_direction_interval_degrees
                or f.sequence_connection_constraint is not None
                or len(f.trace_coordinates_px) != len(f.transition_ids) for f in faces)
                or faces[0].measurement_basis not in (Basis.DIRECT_TRACE, Basis.DIRECT_WITH_AGGREGATE)
                or faces[1].measurement_basis != Basis.CROSS_HEIGHT_AGGREGATE):
            return ()
        regions = tuple(f.physical_line_region for f in faces)
        cost = physical_line_region_intersection_work_bound(*(len(r.vertices) for r in regions))
        if (not work.reserve(Stage.STOCK_STRIP_PROFILE, 128*sum(cost.values()),
                             8192+512*cost["scratch_vertex_bound"])
                or intersect_physical_line_regions(*regions) is None):
            return ()
        for f in faces:
            for key, t in zip(f.transition_ids, f.trace_coordinates_px, strict=True):
                point = raw.get(key)
                if (point is None or point.transition_id != key or not point.query_id
                        or origin is not None and point.query_id != origin
                        or point.polarity != sign or t not in traces or point.trace_coordinate_px != t):
                    return ()
                origin = point.query_id
    result, common = [], set(traces)
    for b in records:
        rows = _strict_interior_windows(shape, b, edges, raw, 0)
        if (len(rows)*2 != len(b.transition_ids)
                or {k for a, z, *_ in rows for k in (a, z)} != set(b.transition_ids)
                or len({spatial_support_region_index(traces, t) for _, _, t, *_ in rows})
                   != SPATIAL_SUPPORT_REGION_COUNT):
            return ()
        result.extend(rows)
        common.intersection_update(t for _, _, t, *_ in rows)
    return tuple(result) if len({spatial_support_region_index(traces, t) for t in common}) >= 2 else ()


def _original_bounds(records, edges, raw, domain, *, independent=None):
    """Also protect unpaired peaks and the entire marginal and joint line families."""
    spans = []
    for b in records:
        for key in (b.left_edge_observation_id, b.right_edge_observation_id):
            edge = edges[key]
            spans.extend(raw[k].physical_position_interval_px for k in edge.transition_ids
                         if domain.contains(raw[k].trace_coordinate_px))
            angle = edge.full_direction_interval_degrees
            if independent is not None and key in independent:
                # Preserve every original direction at the fitted positions,
                # plus every joint vertex at its own offset and slope.
                spans.append(native_sequence_projection(edge.fit_position_interval_px, angle,
                    edge.reference_trace_px, edge.physical_line_region, domain))
                angle = independent[key]
            for p in (edge.full_position_interval_px, edge.effective_full_position_interval_px,
                      edge.position_protection_interval_px):
                if p is not None:
                    spans.append(native_sequence_projection(p, angle,
                                                           edge.reference_trace_px, edge.physical_line_region, domain))
    return FiniteInterval(min(s.minimum for s in spans), max(s.maximum for s in spans))


def _joint_output_bounds(records, edges, raw, original, query, work, live, sites):
    """Preserve registration. Only an independently verified visible strip can consume this projection."""
    from .sequence_direction_measurement import independent_residual_direction

    keys = tuple(k for b in records for k in (b.left_edge_observation_id, b.right_edge_observation_id))
    if any(edges[k].position_protection_interval_px is None for k in keys):
        return ()
    count = sum(len(edges[k].transition_ids)**2 for k in keys)
    retain = 4096 + 512*len(original)
    visits = 8192 + 512*(sites*len(original) + count)
    if not work.reserve(Stage.STOCK_STRIP_PROFILE, visits, live+retain+32768+2048*sites, retain=retain):
        return ()
    independent = {}
    for k in keys:
        edge = edges[k]
        angle = independent_residual_direction(edge, raw, query.boundary_axis_scale_px_per_mm.maximum)
        if angle != edge.full_direction_interval_degrees:
            independent[k] = angle
    if not independent:
        return ()
    measured = tuple((t, _original_bounds(records, edges, raw, FiniteInterval.exact(t),
                                          independent=independent)) for t, _ in original)
    if any(not a.minimum <= b.minimum <= b.maximum <= a.maximum
           for (_, a), (_, b) in zip(original, measured, strict=True)):
        return ()
    return measured if measured != original else ()


def measure_tapered_gap(source, shape, query, template, runs, windows, stock, bands, edges, raw,
                        local, short, maximum_gap, work, replay, *, paired=None):
    """Only one longer interval may remain, with one direct pair and its aggregate measurement."""
    n = template.count
    if n < 4 or len(runs) != n-2 or template.direction != 1:
        return None
    units = n + len(raw) + len(windows) + sum(1+len(b.transition_ids) for b in bands)
    live = 16384+512*units
    if not work.reserve(Stage.STOCK_STRIP_PROFILE, 8192+256*units*(1+len(query.trace_positions_px)), live):
        return None
    cores = paired_stock_probes(runs, windows, local, short)
    width = template.frame_width_px
    if not cores or cores[0][0] <= 0 or cores[-1][1] >= shape[0]:
        return None
    extra = [(i, a, b) for i, (a, b) in enumerate(zip((0, *(z for _, z in cores)),
             (*(x for x, _ in cores), shape[0]), strict=True), 1) if b-a >= 2*width.minimum]
    if len(extra) != 1:
        return None
    ordinal, start, stop = extra[0]
    observed = [b for b in _material_bands(bands) if b.left_edge_observation_id in edges
                and start+width.minimum <= edges[b.left_edge_observation_id].canonical_position_px <= stop-width.minimum]
    found = {b.measurement_basis: b for b in observed}
    if (len(observed) != 2 or set(found) != {Band.DIRECT_TRACE, Band.CROSS_HEIGHT_AGGREGATE}
            or any(not 0 < b.gap_interval_px.minimum <= b.gap_interval_px.maximum <= maximum_gap for b in observed)):
        return None
    records = (found[Band.DIRECT_TRACE], found[Band.CROSS_HEIGHT_AGGREGATE])
    rows = _registered_rays(shape, query, records, edges, raw, work)
    if not rows:
        return None
    size = sum(z-a for _, _, _, a, z in rows)
    keep = 8192+12*size+512*(len(rows)+n)
    if not work.reserve(Stage.STOCK_STRIP_PROFILE, 8192+(256+64*len(stock.planes))*size,
                        live+keep+(512+32*len(stock.planes))*size, retain=keep):
        return None
    if source is None:
        values = _read_rgb(replay.gap.original_rgb_hex, (size,))
    else:
        values = np.concatenate([source[a:z, t] for _, _, t, a, z in rows])
    closing = None
    if paired is not None:
        broad = SPEC.broad_material_window_px(query.boundary_axis_scale_px_per_mm.maximum)
        if max(z for _, _, _, _, z in rows)+broad > shape[0]:
            return None
        closing = closing_contact(source, query, rows, records, values, paired, broad, work, replay)
        if closing is None:
            return None
    hull = np.asarray(stock.planes)
    limits, seen = {}, {}
    offset = 0
    for left, right, t, a, z in rows:
        patch = values[offset:offset+z-a]
        offset += z-a
        if closing is None and (_distance(np.median(patch, axis=0)[None], hull)[0] != 0
                or not np.any(_distance(patch, hull) == 0)):
            return None
        if t in seen:
            x, y, prev = seen[t]
            lo, hi = max(a, x), min(z, y)
            if lo >= hi or not np.array_equal(prev[lo-x:hi-x], patch[lo-a:hi-a]):
                return None
        seen[t] = a, z, patch
        lo, hi = raw[left].physical_position_interval_px.minimum, raw[right].physical_position_interval_px.maximum
        if t in limits:
            lo, hi = min(lo, limits[t].minimum), max(hi, limits[t].maximum)
        limits[t] = FiniteInterval(lo, hi)
    bounds = tuple(sorted(limits.items()))
    sites = sum(32 + len(edges[k].transition_ids) + len(edges[k].physical_line_region.vertices)
                for b in records for k in (b.left_edge_observation_id, b.right_edge_observation_id))
    traces = (-.5, *query.trace_positions_px, shape[1]-.5)
    if not work.reserve(Stage.STOCK_STRIP_PROFILE, 8192+256*sites*len(traces),
                        live+1024*sites+512*len(traces), retain=512*len(traces)):
        return None
    original = tuple((t, _original_bounds(records, edges, raw, FiniteInterval.exact(t))) for t in traces)
    shared = _gap_extent(bounds, original, shape[1], closing)
    if not start < shared.minimum < shared.maximum < stop or shared.maximum-shared.minimum > maximum_gap:
        return None
    joint = _joint_output_bounds(records, edges, raw, original, query, work, live, sites)
    return TaperedGap(ordinal, cores, tuple(b.observation_id for b in records), _rgb_bytes(values), bounds,
                      original, shared, closing, joint)


def split_tapered_interval(geometry, gap, cells, transverse, work):
    """Keep the measured raster intact. No witness in the possible overlap belongs to just one photo."""
    parts, index = geometry.compartments, gap.ordinal-1
    if len(parts) != len(gap.cores)+1:
        return None
    original = parts[index]
    margin = gap.shared
    if not original.source_normal_extent_px.minimum < margin.minimum < margin.maximum < original.source_normal_extent_px.maximum:
        return None
    units = len(cells)+sum(len(p.original_trace_bounds) for p in parts)
    keep = 8192+512*units
    spans = gap.span_count
    if not work.reserve(Stage.APERTURE_COMPONENTS, 8192+128*units+128*spans*len(original.witness_indices),
                        2*keep, retain=keep):
        return None
    witnesses = ([], [])
    missing = []
    for i in original.witness_indices:
        box = cells[i][1]
        if box.bottom-.5 < margin.minimum or box.top-.5 > margin.maximum:
            local = margin
        else:
            local = gap.extent(transverse, box.left-.5, box.right-.5)
        if box.bottom-.5 < local.minimum:
            witnesses[0].append(i)
        elif box.top-.5 > local.maximum:
            witnesses[1].append(i)
        else:
            missing.append(NativeCompartmentUnassignedWitness(i, (gap.ordinal, gap.ordinal+1)))
    for row in geometry.unassigned:
        # An unresolved contact with a real wall cannot be assigned to the
        # new interface. Preserve its side using the entire original cell.
        ids = []
        for ordinal in row.intersected_ordinals:
            if ordinal == gap.ordinal:
                box = cells[row.witness_index][1]
                if box.top-.5 <= margin.maximum and box.bottom-.5 >= margin.minimum:
                    return None
                ids.append(ordinal+int(box.top-.5 > margin.maximum))
            else:
                ids.append(ordinal+int(ordinal > gap.ordinal))
        missing.append(replace(row, intersected_ordinals=tuple(ids)))
    def half(right):
        def limit(b, bound):
            return FiniteInterval(bound.minimum, b.maximum) if right else FiniteInterval(b.minimum, bound.maximum)
        return replace(original, ordinal=gap.ordinal+int(right), witness_indices=tuple(witnesses[right]),
                       source_normal_extent_px=limit(original.source_normal_extent_px, margin),
                       original_trace_bounds=tuple((t, limit(b, gap.at_trace(t))) for t, b in original.original_trace_bounds))
    expanded = (*parts[:index], half(False), half(True),
                *(replace(p, ordinal=p.ordinal+1) for p in parts[index+1:]))
    return NativeMaterialPartition(expanded, tuple(sorted(missing, key=lambda m: m.witness_index)))


def _separate_from_neighbor(ray, chains, ordinal, width, guard, transverse):
    """A secondary site beside an incomplete gap cannot rely on a wall that was never measured."""
    if ray.ordinal not in (ordinal, ordinal+1):
        return True
    angle = math.radians(SPEC.maximum_measurable_line_angle_degrees)
    for chain in chains:
        a, b = ((ray.cell, chain[ordinal].cell) if ray.ordinal == ordinal
                else (chain[ordinal-1].cell, ray.cell))
        drift = sum(max(abs(box.left-transverse*.5), abs(box.right-transverse*.5))
                    for box in (a, b))*math.tan(angle)
        if b.top-a.bottom <= width.maximum/math.cos(angle)+drift+2*guard+1e-7:
            return False
    return True


def measure_tapered_stock(source, shape, query, occupancy, template, stock, gap, walls, blocks,
                           inventory, kernels, maximum_gap, work, replay, *, bands, edges, raw, measurements,
                           cross_traces, partition, all_colors=None, cells=None, fields=(), stripe=None):
    """Spread the search across the strip. Neither search centers nor a chain alone can assign an edge."""
    count, width = template.count, template.frame_width_px.minimum
    if gap.closing is not None:
        measured = measure_closing_scenes(source, shape, query, occupancy, template, gap, walls, blocks,
                                          stock, all_colors, kernels, maximum_gap, work, replay, inventory.original_medians)
        if measured is None:
            return None
        samples, chains, later, planes, rails = measured
        anchors = tuple(StockRailAnchor(w.support, w.sides) for w in walls)
        rim = None if cells is None else measure_strip_rim(source, shape, query, template,
            cross_traces, partition, walls, planes[0], work, None if replay is None else replay.closing_rim,
            spectra=planes[1:], partial_gap=gap, closing_cells=cells)
        advance = None if rim is None or rim.measured_height_px is None else measure_closing_advance(
            shape, query, gap, bands, edges, raw, work)
        continuations = () if rim is None or rim.measured_height_px is None or template.direction != 1 else (
            measure_wall_continuations(source, shape, query, gap, walls, blocks, kernels, bands, edges,
                                       raw, measurements, work, None if replay is None else replay.wall_continuations))
        field = measure_closing_field(source, shape, query, template, gap, walls, fields, stripe, rails, kernels,
            partition, rim, advance, work, None if replay is None else replay.closing_field,
            continuations=continuations, edges=edges, traces=cross_traces)
        field = measure_wall_contacts(field, walls, inventory, partition, cells, gap.ordinal, kernels, template, work)
        field = measure_visible_seam(field, inventory, partition, cells, gap, kernels, template, work)
        return TaperedStockRead(gap, samples, chains, anchors, kernels, later, (), None,
                                 closing_rim=rim, closing_advance=advance, wall_continuations=continuations,
                                 closing_field=field)
    start = gap.cores[0][0]-width*(1+int(gap.ordinal == 1))
    stop = gap.cores[-1][1]+width*(1+int(gap.ordinal == count-1))
    step = (stop-start)/(count-1)
    windows = tuple((start+i*step-maximum_gap, start+i*step+maximum_gap) for i in range(count))
    keep = 8192+4096*count
    sites = occupancy.occupied_cell_count
    if not work.reserve(Stage.INTERIOR_SCENE_PLAN, 8192+sites*(512+32*sites.bit_length()+32*count),
                        keep+1024*sites, retain=keep):
        return None
    measured = measure_stock_chains(source, shape, query, occupancy, template, stock, gap.cores, walls,
        blocks, inventory, kernels, work, replay, windows, center_radius=maximum_gap, partial_gap=gap)
    if measured is None:
        return None
    chains = measured.chains
    eligible = tuple(r for r in measured.flank_reads if 1 < r.ordinal < count and _separate_from_neighbor(
        r, chains, gap.ordinal, template.frame_width_px, kernels[0]//2, shape[1]))
    flanks = independent_inner_flanks(chains, eligible)
    faces = measure_tapered_faces(source, shape, query, gap, bands, edges, raw, kernels,
                                  stock, measured.rail_limits, work, None if replay is None else replay.faces)
    terminals = () if faces is None or not faces.confirmed else measure_stock_ends(
        source, shape, query, width, edges, raw, stock, measured.rail_limits, kernels, chains, work, replay,
        measurements=measurements)
    rim = None
    if len(terminals) == 2 and all(t.face is not None for t in terminals):
        rim = measure_strip_rim(source, shape, query, template, cross_traces, partition,
                                walls, np.asarray(stock.planes), work, None if replay is None else replay.rim,
                                partial_gap=gap)
    scan = measure_tapered_scan(source, shape, query, template, walls, rim, terminals, gap, partition,
                                kernels, work, None if replay is None else replay.scan)
    advance = measure_paired_advance(shape, query, stock, gap, walls, faces, terminals, scan, bands, edges, raw, work)
    scan = measure_wall_contacts(scan, walls, inventory, partition, cells, gap.ordinal, kernels, template, work)
    scan = measure_visible_seam(scan, inventory, partition, cells, gap, kernels, template, work)
    return TaperedStockRead(gap, measured.samples, chains, measured.anchors, kernels, flanks,
                            measured.wall_scenes, faces, terminals, rim, scan, advance)
