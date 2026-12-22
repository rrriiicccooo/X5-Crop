"""Test registered photo roles against stock walls independently located in the original raster."""

from dataclasses import dataclass, replace
import math

from ...domain import Box, FiniteInterval, ObservationId
from .model import (
    BoundaryEvidenceState, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC, SPATIAL_SUPPORT_REGION_COUNT,
    MINIMUM_INDEPENDENT_SUPPORT_REGIONS, independent_spatial_support_count, spatial_support_region_index,
)
from .observation_types import BoundaryEdgeMeasurementBasis
from .native_signed_stock_crossing import (
    RegisteredWallCrossing, SignedStockCrossing, registered_peak_slope, signed_flank_conflict,
)
from .template_model import ContactRelation, OverlapRelation, SequenceBindingUse


@dataclass(frozen=True, slots=True)
class PairedScannerBoundary:
    """Foreign keys to a verified stock crossing, without copying its pixels into each scope."""
    high: bool
    band_id: ObservationId
    inner_edge_id: ObservationId
    exterior_edge_id: ObservationId

    def __post_init__(self):
        keys = (self.band_id, self.inner_edge_id, self.exterior_edge_id)
        if type(self.high) is not bool or len(set(keys)) != 3 or not all(isinstance(k, ObservationId) for k in keys):
            raise ValueError("scanner crossing requires the original distinct band, inner face and scanner edge")


def paired_scanner_boundaries(reads):
    return tuple(PairedScannerBoundary(read.high, read.band_id, read.inner_edge_id, read.exterior_edge_id)
                 for read in reads if read.inner_contacts)


@dataclass(frozen=True, slots=True)
class PairedExteriorConflict:
    role_index: int
    observation_id: ObservationId
    band_id: ObservationId
    inner_edge_id: ObservationId
    direction: int


def registered_exterior_conflict(boundaries, variants, edges, *, work_limit):
    """Only the identical unshifted raw scanner edge in every variant can be contradicted."""
    if not boundaries or not variants:
        return None, 0
    count = variants[0].template.count
    direction = variants[0].template.direction
    spent = 0
    for read in boundaries:
        edge = edges.get(read.exterior_edge_id)
        if (edge is None or edge.observation_id != read.exterior_edge_id or edge.physical_line_region is None
                or edge.sequence_connection_constraint is not None):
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


def paired_scene_parents(texture, parts):
    """Bind a complete sequence of original three-region scenes. No photo positions are inferred."""
    if getattr(texture, "projected_chain", ()):
        from .native_raster_strip_texture import _parents

        return _parents(texture.confirmed, len(parts))
    if (texture is None or len(parts) < 3 or len(texture.ends) != 2
            or any(end.exterior_edge is None for end in texture.ends)
            or texture.ends[0].exterior_edge == texture.ends[1].exterior_edge):
        return ()
    traces = {trace for trace, _ in parts[0].original_trace_bounds}
    parents = {}
    for ray in texture.confirmed:
        if ray.trace in traces and ray.separate_from_stock:
            parents.setdefault((ray.ordinal, ray.region), ray.scene_parent_id)
    keys = tuple((index, region) for index in range(1, len(parts)+1) for region in range(SPATIAL_SUPPORT_REGION_COUNT))
    if any(key not in parents for key in keys) or len(set(parents.values())) != len(keys):
        return ()
    return tuple(parents[key] for key in keys)


@dataclass(frozen=True, slots=True)
class OppositeWallCrossing:
    wall_px: FiniteInterval
    opposite_px: FiniteInterval
    traces: tuple[int, ...]
    scene_pairs: tuple[tuple[ObservationId, ObservationId], ...]

    def __post_init__(self):
        n = SPATIAL_SUPPORT_REGION_COUNT
        if (self.wall_px.width <= 0 or len(self.traces) != n or tuple(sorted(set(self.traces))) != self.traces
                or len(self.scene_pairs) != n or any(len(pair) != 2 for pair in self.scene_pairs)
                or len({p for pair in self.scene_pairs for p in pair}) != 2*n
                or any(not isinstance(p, ObservationId) for pair in self.scene_pairs for p in pair)):
            raise ValueError("stock crossing requires three separate pairs of original photo scenes")

    def beyond(self, high, guard):
        return (self.opposite_px.maximum + guard + 1e-7 < self.wall_px.minimum if high else
                self.opposite_px.minimum > self.wall_px.maximum + guard + 1e-7)


@dataclass(frozen=True, slots=True)
class OriginalTraceWidthCrossing:
    """Each raw peak and the far wall on its own trace, without cross-trace extrapolation."""
    traces: tuple[int, ...]
    peaks: tuple[FiniteInterval, ...]
    cells: tuple[FiniteInterval, ...]
    minimum_width_px: float

    def __post_init__(self):
        if (not len(self.traces) == len(self.peaks) == len(self.cells)
                or len(self.traces) < SPATIAL_SUPPORT_REGION_COUNT
                or self.traces != tuple(sorted(set(self.traces)))
                or not math.isfinite(self.minimum_width_px) or self.minimum_width_px <= 0.
                or any(not cell.minimum <= peak.minimum <= peak.maximum <= cell.maximum
                       for peak, cell in zip(self.peaks, self.cells, strict=True))):
            raise ValueError("native width test requires a complete ordered raw trace inventory")

    def beyond(self, high, guard):
        return all((peak.maximum - cell.minimum if high else cell.maximum - peak.minimum)
                   + guard + 1e-7 < self.minimum_width_px
                   for peak, cell in zip(self.peaks, self.cells, strict=True))


@dataclass(frozen=True, slots=True)
class PairedInteriorWidthConflict:
    role_index: int
    observation_id: ObservationId
    direction: int
    native_reference_px: FiniteInterval
    source_extent_px: FiniteInterval
    minimum_width_px: float
    guard_px: int
    crossing: OppositeWallCrossing | SignedStockCrossing | RegisteredWallCrossing | OriginalTraceWidthCrossing | None = None

    def __post_init__(self):
        high = bool(self.role_index % 2) == (self.direction > 0)
        span = (self.native_reference_px.maximum - self.source_extent_px.minimum if high
                else self.source_extent_px.maximum - self.native_reference_px.minimum)
        leading = self.role_index == 1 and self.direction == 1 and isinstance(self.crossing, OriginalTraceWidthCrossing)
        if (self.direction not in (-1, 1) or self.role_index < 2 and not leading or self.guard_px <= 0
                or not isinstance(self.observation_id, ObservationId)
                or not math.isfinite(self.minimum_width_px) or self.minimum_width_px <= 0.
                or span + self.guard_px + 1e-7 >= self.minimum_width_px
                or isinstance(self.crossing, OriginalTraceWidthCrossing)
                and self.crossing.minimum_width_px != self.minimum_width_px
                or self.crossing is not None and not self.crossing.beyond(high, self.guard_px)):
            raise ValueError("interior photo must be too short at every native position")


def _measured_wall_pairs(roles, part, high, guard):
    """Verify the entire wall and positive original scenes on both sides of the same three rays."""
    offset = part.ordinal - 1 - int(high)
    left, right = roles.compartments[offset:offset+2]
    traces = tuple(t for t, _ in left.original_trace_bounds)
    if (traces != tuple(t for t, _ in right.original_trace_bounds) or any(a >= b for a, b in zip(traces, traces[1:]))
            or left.ordinal != offset + 1 or right.ordinal != offset + 2):
        return None
    ends = [left.source_normal_extent_px.maximum, *(p.maximum for _, p in left.original_trace_bounds)]
    starts = [right.source_normal_extent_px.minimum, *(p.minimum for _, p in right.original_trace_bounds)]
    if max(ends) >= min(starts):
        return None
    wall = FiniteInterval(min(ends), max(starts))
    sides = ({}, {})
    registered = set(traces)
    for ray in roles.original_scene_rays:
        if (not ray.separate_from_stock or ray.trace not in registered
                or not ray.cell.left <= ray.trace < ray.cell.right):
            continue
        if ray.ordinal == left.ordinal and ray.cell.bottom - .5 + guard < wall.minimum:
            sides[0].setdefault(ray.trace, ray.scene_parent_id)
        if ray.ordinal == right.ordinal and ray.cell.top - .5 - guard > wall.maximum:
            sides[1].setdefault(ray.trace, ray.scene_parent_id)
    selected = {}
    for trace in traces:
        if trace in sides[0] and trace in sides[1]:
            selected.setdefault(spatial_support_region_index((traces[0], traces[-1]), trace), trace)
    if len(selected) != SPATIAL_SUPPORT_REGION_COUNT:
        return None
    sites = tuple(selected.values())
    pairs = tuple((sides[0][t], sides[1][t]) for t in sites)
    if len({p for pair in pairs for p in pair}) != 2 * len(pairs):
        return None
    return wall, sites, pairs


def _opposite_wall(roles, part, high, opposite, guard):
    evidence = _measured_wall_pairs(roles, part, high, guard)
    if evidence is None:
        return None
    wall, sites, pairs = evidence
    proof = OppositeWallCrossing(wall, opposite, sites, pairs)
    return proof if proof.beyond(high, guard) else None


def _trace_width_conflict(roles, part, variants, edge, index, high, guard, reference_boxes, minimum, *,
                          entry=None, enclosure=None):
    # Distinct tests: every reference-coordinate box must fail even against
    # the full raster extent, and every raw peak against its actual local wall.
    boxes = (*reference_boxes, *(fit.model_full_role_intervals_px[index] for fit in variants))
    reference = FiniteInterval(min(x.minimum for x in boxes), max(x.maximum for x in boxes))
    extent = part.source_normal_extent_px
    if enclosure is not None:
        if entry is not None or not enclosure.minimum <= extent.minimum < extent.maximum <= enclosure.maximum:
            return None
        extent = enclosure
    if entry is not None:
        # The barrier only limits a specific attempted complete first
        # photo. Do not move the partition or discard any earlier content.
        if (part.ordinal != 1 or not high or not extent.minimum < entry.minimum < entry.maximum < extent.maximum
                or any(f.model_full_role_intervals_px[0].maximum + guard + 1e-7 >= entry.minimum for f in variants)):
            return None
        extent = FiniteInterval(entry.minimum, extent.maximum)
    if (not extent.minimum <= reference.minimum <= reference.maximum <= extent.maximum
            or (reference.maximum - extent.minimum if high else extent.maximum - reference.minimum)
               + guard + 1e-7 >= minimum
            or any(f.pitch_fit.frame_width_px.minimum < minimum or f.adjacency_relations for f in variants)):
        return None
    cells = dict(part.original_trace_bounds)
    traces = edge.trace_coordinates_px
    if len(cells) != len(part.original_trace_bounds) or traces != tuple(sorted(set(traces))):
        return None
    peaks, bounds = [], []
    for key, trace in zip(edge.transition_ids, traces, strict=True):
        peak = roles.positions_by_transition[key][1]
        at = edge.physical_line_region.project(trace)
        cell = cells[trace]
        if entry is not None:
            if not cell.minimum < entry.minimum < entry.maximum < cell.maximum:
                return None
            cell = FiniteInterval(entry.minimum, cell.maximum)
        if (not cell.minimum <= peak.minimum <= peak.maximum <= cell.maximum
                or at.minimum < peak.minimum - 1e-7 or at.maximum > peak.maximum + 1e-7):
            return None
        peaks.append(peak)
        bounds.append(cell)
    crossing = OriginalTraceWidthCrossing(traces, tuple(peaks), tuple(bounds), minimum)
    if crossing.beyond(high, guard):
        return PairedInteriorWidthConflict(index, edge.observation_id, roles.direction,
                                            reference, extent, minimum, guard, crossing)
    return None


def _same_trace_interiors(roles, part, edge, high, guard):
    """Require a different positive interior patch on every original peak ray."""
    cells = dict(part.original_trace_bounds)
    peaks = {trace: roles.positions_by_transition[key][1] for key, trace in
             zip(edge.transition_ids, edge.trace_coordinates_px, strict=True)}
    used = set()
    confirmed = set()
    for ray in roles.original_scene_rays:
        trace = ray.trace
        if (trace not in peaks or trace in confirmed or ray.ordinal != part.ordinal
                or ray.scene_parent_id in used or not ray.separate_from_stock
                or not ray.cell.left <= trace < ray.cell.right):
            continue
        cell, peak = cells[trace], peaks[trace]
        low, upper = (cell.minimum, peak.minimum) if high else (peak.maximum, cell.maximum)
        if low + guard < ray.cell.top - .5 and ray.cell.bottom - .5 < upper - guard:
            confirmed.add(trace)
            used.add(ray.scene_parent_id)
    return len(confirmed) == len(edge.transition_ids)


def _interleaved_width(roles, variants, edge, index, part, high, guard, height, minimum, native):
    """Both the native translation and every model must cross the opposite wall over the full raster."""
    from .native_guarded_lattice_scene import bound_role_envelope, project_cell_box
    from .native_raster_strip_texture import _parents

    if not _parents(roles.original_scene_rays, len(roles.compartments)):
        return None
    locations = [roles.positions_by_transition[k] for k in edge.transition_ids]
    locations.append((edge.reference_trace_px, edge.effective_full_position_interval_px))
    terms = bound_role_envelope(height, index, variants, edge, locations)
    if not terms or terms[2:] != (0., 0.):
        return None
    envelope, slope, _, _ = terms
    near = project_cell_box(envelope, slope, Box(0, 0, height, 1))
    extent = part.source_normal_extent_px
    far = tuple(f.model_full_role_intervals_px[index ^ 1] for f in variants)
    reach = height * .5 * slope
    if high:
        upper = max(near.maximum-minimum, max(t.maximum for t in far)+reach)
        if upper + 2*guard + 1e-7 >= extent.minimum:
            return None
    else:
        lower = min(near.minimum+minimum, min(t.minimum for t in far)-reach)
        if lower - 2*guard - 1e-7 <= extent.maximum:
            return None
    return _trace_width_conflict(roles, part, variants, edge, index, high, guard, (native,), minimum)


def interior_width_conflict(roles, variants, edge, index, *, guard, work_limit, raster_height=None, stock_flanks=(),
                            separate_raster_cells=False, strip_order=None, entry=None, projected=None):
    """A one-sided direct anchor has to leave room for the other face inside both measured walls."""
    count = len(roles.compartments)
    leading = (index == 1 and entry is not None and entry.barrier is not None
               and bool(getattr(strip_order, 'strip_chain_sites', ())) and roles.direction == 1)
    if (not variants or not (leading or 2 <= index < 2*count-2) or guard <= 0 or roles.direction not in (-1, 1)
            or strip_order is None and len(roles.paired_scene_parents) != count * SPATIAL_SUPPORT_REGION_COUNT
            or edge.measurement_basis != BoundaryEdgeMeasurementBasis.DIRECT_TRACE
            or edge.evidence_state != BoundaryEvidenceState.SUPPORT or edge.sequence_connection_constraint is not None
            or edge.full_direction_interval_degrees is None or edge.physical_line_region is None):
        return None, 0
    part = roles.compartments[index//2 if roles.direction > 0 else -1-index//2]
    region = edge.physical_line_region
    visits = 32*(1 + len(part.original_trace_bounds) + len(edge.transition_ids)
                 + (1+len(variants))*(4+len(region.vertices)+2*count))
    if visits > work_limit:
        return None, 0
    direction = roles.direction
    reference = edge.reference_trace_px
    identity = edge.observation_id
    traces = tuple(t for t, _ in part.original_trace_bounds)
    trace_set = frozenset(traces)
    regions = independent_spatial_support_count(traces, edge.trace_coordinates_px)
    needs_opposite_wall = regions != SPATIAL_SUPPORT_REGION_COUNT
    if (reference != region.reference_trace_px or not traces or not min(traces) <= reference <= max(traces)
            or len(set(roles.paired_scene_parents)) != len(roles.paired_scene_parents)
            or len(set(edge.transition_ids)) != len(edge.transition_ids)
            or len(edge.trace_coordinates_px) != len(edge.transition_ids)
            or needs_opposite_wall and (regions < MINIMUM_INDEPENDENT_SUPPORT_REGIONS
                or raster_height is None or not roles.original_scene_rays)):
        return None, visits
    positions = [edge.full_position_interval_px, edge.effective_full_position_interval_px]
    if edge.position_protection_interval_px is not None:
        positions.append(edge.position_protection_interval_px)
    directions = [edge.full_direction_interval_degrees]
    width = variants[0].template.frame_width_px
    for fit in variants:
        if (fit.template.count != count or fit.template.direction != direction
                or any(isinstance(relation, (ContactRelation, OverlapRelation))
                       and relation.relation_ordinal in (index//2, index//2+1) for relation in fit.adjacency_relations)
                or fit.template.frame_width_px != width or fit.role_bindings[index ^ 1] is not None
                or sum(b is not None and b.observation_id == identity for b in fit.role_bindings) != 1):
            return None, visits
        binding = fit.role_bindings[index]
        if binding is None or binding.observation_id != identity or binding.use != SequenceBindingUse.PHASE_ANCHOR:
            return None, visits
        line = binding.line_evidence
        if (line is None or line.observation_id != identity or line.reference_trace_px != reference
                or line.physical_line_region != region or line.physical_position_offset_px != FiniteInterval.exact(0.)
                or line.sequence_connection_constraint is not None):
            return None, visits
        positions.append(binding.full_position_interval_px)
        directions.append(line.fit_direction_interval_degrees)
    # Placement translates a one-sided native line by the physical W at its
    # reference. A fitted Grid estimate never replaces the observed face.
    angle = max(SPEC.maximum_measurable_line_angle_degrees,
                *(max(abs(d.minimum), abs(d.maximum)) for d in directions))
    if angle >= 90.:
        return None, visits
    slope = max(math.tan(math.radians(angle)), *(abs(s) for _, s in region.vertices))
    positions.append(region.project(reference))
    original_count = len(positions)
    for key, trace in zip(edge.transition_ids, edge.trace_coordinates_px, strict=True):
        raw = roles.positions_by_transition.get(key)
        if raw is None or raw[0] != trace or trace not in trace_set:
            return None, visits
        margin = (abs(trace-reference) + .5)*slope
        positions.append(FiniteInterval(raw[1].minimum-margin, raw[1].maximum+margin))
    native = FiniteInterval(min(t.minimum for t in positions), max(t.maximum for t in positions))
    extent = part.source_normal_extent_px
    if leading:
        from .native_raster_strip_texture import _parents

        # Both chains and all three measured scene regions must be on the
        # image side. Retain the entire raw reference family, not just a fit.
        if (raster_height is None or reference != (raster_height-1)*.5
                or not 0 <= min(traces) <= max(traces) < raster_height
                or roles.original_scene_rays is not strip_order.confirmed
                or native.maximum - entry.barrier.minimum + guard + 1e-7 >= width.minimum):
            return None, visits
        cost = 128*(1+len(roles.original_scene_rays)+len(traces)+len(variants)*(1+count)
                     +len(edge.transition_ids)*(4+len(region.vertices)))
        if visits+cost > work_limit:
            return None, visits
        if (not _parents(roles.original_scene_rays, count)
                or any(r.cell.top-.5 <= entry.barrier.maximum+guard for r in roles.original_scene_rays if r.ordinal == 1)):
            return None, visits+cost
        return _trace_width_conflict(roles, part, variants, edge, index, True, guard,
                                     (native,), width.minimum, entry=entry.barrier), visits+cost
    high = bool(index % 2) == (direction > 0)
    span = native.maximum-extent.minimum if high else extent.maximum-native.minimum
    if projected is not None and needs_opposite_wall:
        # A partial line alone cannot rule out an exposure. Both the entire
        # translated family and each actual opposite endpoint must fall on
        # the far side of the complete stock wall, at every visible height.
        n = len(edge.transition_ids)
        cost = 64*(1+len(traces)+len(variants)*(count+1)+n*(4+len(region.vertices)+n))
        if (visits+cost > work_limit or direction != 1 or strip_order is not None or entry is not None
                or projected.source_shape[1] != raster_height or reference != (raster_height-1)*.5
                or len(projected.intervals) != count or guard != projected.guard
                or len(edge.transition_ids) < SPATIAL_SUPPORT_REGION_COUNT):
            return None, visits
        visits += cost
        enclosure, band = projected.intervals[part.ordinal-1]
        if not band.minimum <= min(traces) <= max(traces) <= band.maximum:
            return None, visits
        # Propagate each entire raw peak to the reference on its registered
        # line. From there allow the full device tilt again, on both faces.
        peaks = tuple(roles.positions_by_transition[key] for key in edge.transition_ids)
        measured = registered_peak_slope(region, peaks, directions, raster_height)
        if measured is None:
            return None, visits
        reach = max(reference-band.minimum, band.maximum-reference)*slope
        near = [*positions[:original_count], *(f.model_full_role_intervals_px[index] for f in variants)]
        for t, box in peaks:
            margin = (abs(t-reference)+.5)*measured
            near.append(FiniteInterval(box.minimum-margin, box.maximum+margin))
        near = FiniteInterval(min(x.minimum for x in near)-reach, max(x.maximum for x in near)+reach)
        for fit in variants:
            far = fit.model_full_role_intervals_px[index ^ 1]
            if (far.maximum+reach+guard+1e-7 >= enclosure.minimum if high else
                    far.minimum-reach-guard-1e-7 <= enclosure.maximum):
                return None, visits
        return _trace_width_conflict(roles, part, variants, edge, index, high, guard,
                                     (near,), width.minimum, enclosure=enclosure), visits
    if strip_order is not None:
        interleaved = bool(getattr(strip_order, 'strip_chain_sites', ()))
        # The two chains only establish order. A signed strip needs
        # individual same-ray support. Interleaved walls instead require
        # an impossible opposite face across the entire raster as well.
        if (roles.paired_scene_parents or direction != 1 or needs_opposite_wall and not interleaved
                or raster_height is None or reference != (raster_height - 1) * .5
                or not 0 <= min(traces) <= max(traces) < raster_height
                or span + guard + 1e-7 >= width.minimum or not strip_order.strip_chains
                or roles.original_scene_rays is not strip_order.confirmed):
            return None, visits
        cost = 64*(1 + len(roles.original_scene_rays) + len(traces)
                   + len(variants)*(1+count) + len(edge.transition_ids)*(4+len(region.vertices)))
        if visits + cost > work_limit:
            return None, visits
        visits += cost
        if interleaved:
            return _interleaved_width(roles, variants, edge, index, part, high, guard,
                                      raster_height, width.minimum, native), visits
        if not _same_trace_interiors(roles, part, edge, high, guard):
            return None, visits
        return _trace_width_conflict(roles, part, variants, edge, index, high, guard,
                                     (native,), width.minimum), visits
    if (needs_opposite_wall and stock_flanks and reference == (raster_height - 1) * .5
            and 0 <= min(traces) <= max(traces) < raster_height
            and all(sum(b is not None for b in f.role_bindings) == 1 for f in variants)):
        # A second, independently measured band beyond the original core
        # can check the actual correlated translation of a sole direct line.
        extra = 64 * (1 + len(roles.original_scene_rays) + len(stock_flanks) + len(traces)
                      + len(variants)*(1 + 2*count) + len(edge.transition_ids)*(len(region.vertices)+len(traces)))
        if visits + extra <= work_limit:
            visits += extra
            bands = [read for read in stock_flanks if read.ordinal == part.ordinal and read.high != high]
            band = bands[0] if len(bands) == 1 else None
            if band is not None and any(row.stock_px is None for row in band.rays):
                cost = 64 * (1 + len(roles.original_scene_rays) + len(traces) + 4*len(edge.transition_ids))
                if visits + cost > work_limit:
                    band = None
                else:
                    visits += cost
            conflict = None if band is None else signed_flank_conflict(
                roles, part, variants, index, edge, guard, positions[:original_count], directions, band, raster_height)
            if conflict is not None:
                return conflict, visits
    if span + guard + 1e-7 >= width.minimum:
        # The full unshifted aperture interval is already in positions.
        # If even one endpoint leaves room, no raw scan can prove a conflict.
        direct = edge.full_position_interval_px
        available = direct.maximum - extent.minimum if high else extent.maximum - direct.minimum
        if (separate_raster_cells and not needs_opposite_wall and roles.original_scene_rays
                and available + guard + 1e-7 < width.minimum
                and raster_height is not None and reference == (raster_height-1)*.5
                and 0 <= min(traces) <= max(traces) < raster_height):
            cost = 64 * (len(traces) + len(variants)*(1+count) + len(edge.transition_ids)*(4+len(region.vertices)))
            if visits + cost <= work_limit:
                return _trace_width_conflict(roles, part, variants, edge, index, high, guard,
                    positions[:original_count], width.minimum), visits + cost
        return None, visits
    if not needs_opposite_wall:
        return PairedInteriorWidthConflict(index, identity, direction, native, extent, width.minimum, guard), visits

    # A partial anchor cannot independently disprove a width. Test the
    # opposite face of the complete hypothesis instead. Include all model
    # endpoints and all native translations over the full transverse raster.
    extra = 64 * (1 + len(variants) + len(roles.original_scene_rays) + len(traces))
    if (visits + extra > work_limit or not 0 <= min(traces) <= max(traces) < raster_height
            or reference != (raster_height - 1) * .5):
        return None, visits
    visits += extra
    reach = .5 * raster_height * slope
    near = [native, *(f.model_full_role_intervals_px[index] for f in variants)]
    native = FiniteInterval(min(x.minimum for x in near) - reach, max(x.maximum for x in near) + reach)
    widths = (width, *(f.pitch_fit.frame_width_px for f in variants))
    low, upper = min(w.minimum for w in widths), max(w.maximum for w in widths)
    shift = (-upper, -low) if high else (low, upper)
    far = tuple(f.model_full_role_intervals_px[index ^ 1] for f in variants)
    opposite = FiniteInterval(min(native.minimum + shift[0], min(x.minimum for x in far) - reach),
                              max(native.maximum + shift[1], max(x.maximum for x in far) + reach))
    crossing = _opposite_wall(roles, part, high, opposite, guard)
    if crossing is None:
        return None, visits
    return PairedInteriorWidthConflict(index, identity, direction, native, extent, low, guard, crossing), visits

@dataclass(frozen=True, slots=True)
class InteriorSceneSideRead:
    ordinal: int
    increasing_side: bool
    witnesses: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class DividerScenePair:
    """Separate original content cells on the two sides of one confirmed stock wall."""
    divider: int
    edge_ids: tuple[ObservationId, ObservationId]
    before: tuple[tuple[Box, ObservationId], ...]
    after: tuple[tuple[Box, ObservationId], ...]

    def __post_init__(self):
        cells = (*self.before, *self.after)
        if (self.divider < 1 or len(set(self.edge_ids)) != 2 or len(self.edge_ids) != 2
                or not all(isinstance(key, ObservationId) for key in self.edge_ids)
                or len(self.before) != SPATIAL_SUPPORT_REGION_COUNT or len(self.after) != len(self.before)
                or len({parent for _, parent in cells}) != len(cells)
                or any(not isinstance(box, Box) or not isinstance(key, ObservationId) for box, key in cells)
                or max(b.bottom for b, _ in self.before) >= min(b.top for b, _ in self.after)):
            raise ValueError("divider needs two distinct three-region original photo scenes")


@dataclass(frozen=True, slots=True)
class DividerSpanConflict:
    role_index: int
    observation_id: ObservationId
    increasing: bool
    opposite_extent_px: FiniteInterval
    guard_px: int
    witnesses: tuple[tuple[Box, ObservationId], ...]
    wall_neighbors: tuple[tuple[Box, ObservationId], ...] = ()

    def __post_init__(self):
        if (self.role_index < 0 or not isinstance(self.observation_id, ObservationId) or self.guard_px <= 0
                or len(self.witnesses) != SPATIAL_SUPPORT_REGION_COUNT
                or len({parent for _, parent in self.witnesses}) != len(self.witnesses)
                or not all(self.opposite_extent_px.maximum + self.guard_px + 1e-7 < box.top - .5
                           if self.increasing else self.opposite_extent_px.minimum - self.guard_px - 1e-7 > box.bottom - .5
                           for box, _ in self.witnesses)):
            raise ValueError("all three scenes must be beyond the entire opposing photo edge")
        if self.wall_neighbors:
            left, right = ((self.witnesses, self.wall_neighbors) if self.increasing else
                           (self.wall_neighbors, self.witnesses))
            if (len(right) != len(left)
                    or len({key for _, key in (*left, *right)}) != 2*len(left)
                    or max(b.bottom for b, _ in left) >= min(b.top for b, _ in right)):
                raise ValueError("a projected end needs separate original patches on both sides of its wall")


def divider_span_conflict(roles, variants, edges, edge, index, witnesses, guard, work_limit):
    """A registered anchor and the widest permissible frame must still reach its own scene."""
    direct = BoundaryEdgeMeasurementBasis.DIRECT_TRACE
    if (not witnesses or guard <= 0 or not variants or edge.measurement_basis != direct
            or edge.evidence_state != BoundaryEvidenceState.SUPPORT
            or edge.sequence_connection_constraint is not None or edge.full_direction_interval_degrees is None
            or edge.physical_line_region is None or not edge.transition_ids):
        return None, 0
    part = roles.compartments[index//2 if roles.direction > 0 else -1-index//2]
    traces = tuple(t for t, _ in part.original_trace_bounds)
    region = edge.physical_line_region
    cost = 24*(len(traces) + len(edge.transition_ids) + len(region.vertices)
               + len(variants)*(12+len(variants[0].role_bindings)))
    if cost > work_limit:
        return None, 0
    identity = edge.observation_id
    if (not traces or edge.trace_coordinates_px != traces or len(edge.transition_ids) != len(traces)
            or len(set(edge.transition_ids)) != len(traces) or region.reference_trace_px != edge.reference_trace_px
            or not min(traces) <= region.reference_trace_px <= max(traces)):
        return None, cost
    opposite = index ^ 1
    origins = [edge.full_position_interval_px, edge.effective_full_position_interval_px,
               region.project(region.reference_trace_px)]
    if edge.position_protection_interval_px is not None:
        origins.append(edge.position_protection_interval_px)
    for key, trace in zip(edge.transition_ids, traces, strict=True):
        raw = roles.positions_by_transition.get(key)
        if raw is None or raw[0] != trace:
            return None, cost
        origins.append(raw[1])
    angles = [edge.full_direction_interval_degrees]
    widths, outside = [], []
    for fit in variants:
        binding = fit.role_bindings[index]
        if (binding is None or binding.observation_id != identity or binding.use != SequenceBindingUse.PHASE_ANCHOR
                or sum(b is not None and b.observation_id == identity for b in fit.role_bindings) != 1
                or any(isinstance(r, (ContactRelation, OverlapRelation))
                       and r.relation_ordinal in (index//2, index//2+1) for r in fit.adjacency_relations)):
            return None, cost
        line = binding.line_evidence
        if (line is None or line.observation_id != identity or line.reference_trace_px != edge.reference_trace_px
                or line.physical_line_region != region or line.sequence_connection_constraint is not None
                or line.physical_position_offset_px != FiniteInterval.exact(0.)):
            return None, cost
        angles.append(line.fit_direction_interval_degrees)
        origins.extend((fit.model_full_role_intervals_px[index], binding.full_position_interval_px))
        widths.extend((fit.template.frame_width_px.maximum, fit.pitch_fit.frame_width_px.maximum))
        outside.append(fit.model_full_role_intervals_px[opposite])
        other = fit.role_bindings[opposite]
        if other is not None:
            second = edges.get(other.observation_id)
            measured = other.line_evidence
            if (second is None or measured is None or measured.sequence_connection_constraint is not None
                    or measured.physical_position_offset_px != FiniteInterval.exact(0.)
                    or second.measurement_basis != direct or second.full_direction_interval_degrees is None
                    or second.physical_line_region is None or measured.physical_line_region != second.physical_line_region
                    or not min(traces) <= second.reference_trace_px <= max(traces)
                    or second.reference_trace_px != measured.reference_trace_px or not second.transition_ids):
                return None, cost
            charge = 24*(len(second.transition_ids)+len(second.physical_line_region.vertices)+len(traces))
            if cost + charge > work_limit:
                return None, cost
            cost += charge
            angles.extend((measured.fit_direction_interval_degrees, second.full_direction_interval_degrees))
            outside.extend((other.full_position_interval_px, second.full_position_interval_px,
                            second.effective_full_position_interval_px,
                            second.physical_line_region.project(second.reference_trace_px)))
            if second.position_protection_interval_px is not None:
                outside.append(second.position_protection_interval_px)
            for key in second.transition_ids:
                raw = roles.positions_by_transition.get(key)
                if raw is None or raw[0] not in traces:
                    return None, cost
                outside.append(raw[1])
    angle = max(SPEC.maximum_measurable_line_angle_degrees,
                *(max(abs(a.minimum), abs(a.maximum)) for a in angles))
    if angle >= 90.:
        return None, cost
    # The entire measured transverse span pays for each face separately.
    skew = (max(traces)-min(traces)+1) * max(math.tan(math.radians(angle)), *(abs(s) for _, s in region.vertices))
    width = max(widths)
    outside.extend(FiniteInterval(b.minimum-width, b.maximum+width) for b in origins)
    extent = FiniteInterval(min(b.minimum for b in outside)-2*skew, max(b.maximum for b in outside)+2*skew)
    increasing = bool(opposite % 2) == (roles.direction > 0)
    if not all(extent.maximum + guard + 1e-7 < box.top - .5 if increasing else
               extent.minimum - guard - 1e-7 > box.bottom - .5 for box, _ in witnesses):
        return None, cost
    return DividerSpanConflict(index, identity, increasing, extent, guard, witnesses), cost


def _wall_scene_rows(parts, rays, high, transverse, minimum_width, guard):
    """Keep whole patches inside the near-photo band, on both sides of every measured ray."""
    left, right = parts[-2:] if high else parts[:2]
    traces = tuple(t for t, _ in left.original_trace_bounds)
    if (not traces or traces != tuple(t for t, _ in right.original_trace_bounds)
            or any(t >= u for t, u in zip(traces, traces[1:]))):
        return ()
    ends = [left.source_normal_extent_px.maximum, *(b.maximum for _, b in left.original_trace_bounds)]
    starts = [right.source_normal_extent_px.minimum, *(b.minimum for _, b in right.original_trace_bounds)]
    if max(ends) >= min(starts):
        return ()
    reach = minimum_width - transverse * math.tan(math.radians(SPEC.maximum_measurable_line_angle_degrees)) - guard
    windows = ((max(ends)-reach, min(ends)-guard), (max(starts)+guard, min(starts)+reach))
    rows = ({}, {})
    registered = set(traces)
    for ray in rays:
        side = ray.ordinal-left.ordinal
        if side not in (0, 1) or not ray.separate_from_stock or ray.trace not in registered:
            continue
        box = ray.cell
        a, b = windows[side]
        if not (a < box.top-.5 < box.bottom-.5 < b
                and traces[0] <= box.left <= ray.trace < box.right <= traces[-1]+1
                and ray.region == spatial_support_region_index((traces[0], traces[-1]), ray.trace)):
            continue
        # Nearest complete cell to the wall. Never search by candidate position.
        previous = rows[side].get(ray.region)
        if previous is None or (box.bottom < previous[0].bottom if side else box.top > previous[0].top):
            rows[side][ray.region] = (box, ray.scene_parent_id)
    n = SPATIAL_SUPPORT_REGION_COUNT
    if any(len(row) != n for row in rows) or len({k for row in rows for _, k in row.values()}) != 2*n:
        return ()
    return tuple(tuple(row[i] for i in range(n)) for row in rows)


def projected_end_span_conflict(divider, variants, edges, guard, work_limit):
    """Even the widest photo from this persistent anchor must reach the wall-side image."""
    optical = divider.connected_optical
    texture = None if optical is None else optical.paired_texture
    if texture is None or not texture.projected_chain or not variants or guard <= 0:
        return None, 0
    roles = divider.roles
    parts = roles.compartments
    count = len(parts)
    spent = 64 + 16*len(variants)
    if spent > work_limit:
        return None, 0
    if (count < 3 or len(texture.projected_chain) != count or not optical.paired_origins
            or not roles.paired_scene_parents or roles.divider_scene_pairs or divider.partition.unassigned
            or any(f.template.direction != roles.direction or f.template.count != count
                   or f.adjacency_relations for f in variants)):
        return None, spent
    minimum = min(f.template.frame_width_px.minimum for f in variants)
    for index in (0, 2*count-1):
        b = variants[0].role_bindings[index]
        if b is None or b.use != SequenceBindingUse.PHASE_ANCHOR:
            continue
        edge = edges.get(b.observation_id)
        if edge is None or edge.measurement_basis != BoundaryEdgeMeasurementBasis.DIRECT_TRACE:
            continue
        high = bool(index) == (roles.direction > 0)
        part = parts[-1 if high else 0]
        # Cheap necessary condition. Only the complete envelope below can reject a member.
        width = variants[0].template.frame_width_px.maximum
        if (edge.full_position_interval_px.minimum-width-guard <= part.source_normal_extent_px.minimum if high
                else edge.full_position_interval_px.maximum+width+guard >= part.source_normal_extent_px.maximum):
            continue
        pair = parts[-2:] if high else parts[:2]
        charge = 512 + 48*(len(texture.confirmed)+sum(len(p.original_trace_bounds) for p in pair))
        if charge > work_limit-spent:
            return None, spent
        spent += charge
        rows = _wall_scene_rows(parts, texture.confirmed, high, divider.source_shape[1], minimum, guard)
        if rows:
            fact, cost = divider_span_conflict(roles, variants, edges, edge, index, rows[int(high)], guard,
                                               work_limit-spent)
            spent += cost
            if fact is not None:
                return replace(fact, wall_neighbors=rows[int(not high)]), spent
    return None, spent
