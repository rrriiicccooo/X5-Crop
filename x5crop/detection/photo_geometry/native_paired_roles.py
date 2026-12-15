"""Test registered photo roles against stock walls independently located in the original raster."""

from dataclasses import dataclass
import math

from ...domain import Box, FiniteInterval, ObservationId
from .model import (
    BoundaryEvidenceState, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC, SPATIAL_SUPPORT_REGION_COUNT,
    independent_spatial_support_count,
)
from .observation_types import BoundaryEdgeMeasurementBasis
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
class PairedInteriorWidthConflict:
    role_index: int
    observation_id: ObservationId
    direction: int
    native_reference_px: FiniteInterval
    source_extent_px: FiniteInterval
    minimum_width_px: float
    guard_px: int

    def __post_init__(self):
        high = bool(self.role_index % 2) == (self.direction > 0)
        span = (self.native_reference_px.maximum - self.source_extent_px.minimum if high
                else self.source_extent_px.maximum - self.native_reference_px.minimum)
        if (self.direction not in (-1, 1) or self.role_index < 2 or self.guard_px <= 0
                or not isinstance(self.observation_id, ObservationId)
                or not math.isfinite(self.minimum_width_px) or self.minimum_width_px <= 0.
                or span + self.guard_px + 1e-7 >= self.minimum_width_px):
            raise ValueError("interior photo must be too short at every native position")


def interior_width_conflict(roles, variants, edge, index, *, guard, work_limit):
    """A one-sided direct anchor has to leave room for the other face inside both measured walls."""
    count = len(roles.compartments)
    if (not variants or not 2 <= index < 2*count-2 or guard <= 0 or roles.direction not in (-1, 1)
            or len(roles.paired_scene_parents) != count * SPATIAL_SUPPORT_REGION_COUNT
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
    if (reference != region.reference_trace_px or not traces or not min(traces) <= reference <= max(traces)
            or len(set(roles.paired_scene_parents)) != len(roles.paired_scene_parents)
            or len(set(edge.transition_ids)) != len(edge.transition_ids)
            or len(edge.trace_coordinates_px) != len(edge.transition_ids)
            or independent_spatial_support_count(traces, edge.trace_coordinates_px) != SPATIAL_SUPPORT_REGION_COUNT):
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
    for key, trace in zip(edge.transition_ids, edge.trace_coordinates_px, strict=True):
        raw = roles.positions_by_transition.get(key)
        if raw is None or raw[0] != trace or trace not in trace_set:
            return None, visits
        margin = (abs(trace-reference) + .5)*slope
        positions.append(FiniteInterval(raw[1].minimum-margin, raw[1].maximum+margin))
    native = FiniteInterval(min(t.minimum for t in positions), max(t.maximum for t in positions))
    extent = part.source_normal_extent_px
    high = bool(index % 2) == (direction > 0)
    span = native.maximum-extent.minimum if high else extent.maximum-native.minimum
    if span + guard + 1e-7 >= width.minimum:
        return None, visits
    return PairedInteriorWidthConflict(index, identity, direction, native, extent, width.minimum, guard), visits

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

    def __post_init__(self):
        if (self.role_index < 0 or not isinstance(self.observation_id, ObservationId) or self.guard_px <= 0
                or len(self.witnesses) != SPATIAL_SUPPORT_REGION_COUNT
                or len({parent for _, parent in self.witnesses}) != len(self.witnesses)
                or not all(self.opposite_extent_px.maximum + self.guard_px + 1e-7 < box.top - .5
                           if self.increasing else self.opposite_extent_px.minimum - self.guard_px - 1e-7 > box.bottom - .5
                           for box, _ in self.witnesses)):
            raise ValueError("all three scenes must be beyond the entire opposing photo edge")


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
