"""Counterevidence for phase anchors in a fully photographed partition."""

from dataclasses import dataclass
from itertools import combinations, product
import math

from ...domain import Box, FiniteInterval, ObservationId
from .model import (
    BoundaryEvidenceState, BoundaryRole, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC, SPATIAL_SUPPORT_REGION_COUNT,
)
from .native_guarded_lattice_scene import _registered_direct_parent, bound_role_envelope, project_cell_box
from .native_terminal_content import NativeSceneRoleRefutation
from .observation_types import BoundaryEdgeMeasurementBasis as Basis
from .template_model import SequenceBindingUse


@dataclass(frozen=True, slots=True)
class PartitionAnchorConflict:
    role_index: int
    observation_id: ObservationId
    transition_ids: tuple[ObservationId, ...]
    direction: int
    guard_px: int
    witnesses: tuple[NativeSceneRoleRefutation, ...]

    def __post_init__(self):
        increasing = bool(self.role_index % 2) == (self.direction > 0)
        if (self.role_index < 0 or self.direction not in (-1, 1) or self.guard_px <= 0
                or not self.transition_ids or len(set(self.transition_ids)) != len(self.transition_ids)
                or len(self.witnesses) != SPATIAL_SUPPORT_REGION_COUNT
                or len({r.scene_parent_id for r in self.witnesses}) != SPATIAL_SUPPORT_REGION_COUNT
                or any((r.role_index, r.observation_id) != (self.role_index, self.observation_id)
                       or not _misses(r, increasing, self.guard_px) for r in self.witnesses)):
            raise ValueError("a partition anchor must exclude all three original scene regions")


def _misses(row, increasing, guard):
    margin = guard + 1e-8
    if increasing:
        return row.native_position_px.maximum + margin < row.observed_cell.top - .5
    return row.native_position_px.minimum - margin > row.observed_cell.bottom - .5


def _interpolate(x, u, y, v, reference):
    return ((y - reference) * u + (reference - x) * v) / (y - x)


@dataclass(frozen=True, slots=True)
class BracketedSceneSide:
    role_index: int
    parent_ids: tuple[ObservationId, ...]
    cells: tuple[Box, ...]

    def limit(self, reference, increasing):
        """Use the least restrictive intercept over ALL bracketing region pairs.

        Each scene may lie anywhere inside its cell. The extrema of the
        interpolation weights occur at the two ends of each trace interval.
        No angle, common tilt or extrapolation is needed.
        """
        if (len(self.cells) != SPATIAL_SUPPORT_REGION_COUNT or len(self.parent_ids) != len(self.cells)
                or len(set(self.parent_ids)) != len(self.cells)
                or any(a.right > b.left for a, b in zip(self.cells, self.cells[1:]))):
            return None
        values = []
        used = set()
        for i, j in combinations(range(len(self.cells)), 2):
            a, b = self.cells[i], self.cells[j]
            if not a.right - .5 < reference < b.left - .5:
                continue
            used.update((i, j))
            u, v = (a.top, b.top) if increasing else (a.bottom, b.bottom)
            for x, y in product((a.left, a.right), (b.left, b.right)):
                values.append(_interpolate(x - .5, u - .5, y - .5, v - .5, reference))
        if len(used) != len(self.cells):
            return None
        return min(values) if increasing else max(values)


def _separated(index, direction, reference, guard, native, sides):
    increasing = bool(index % 2) == (direction > 0)
    limits = tuple(side.limit(reference, increasing) for side in sides)
    if not limits or None in limits:
        return False
    # For the two flanking roles only, this tests the claimed single pitch:
    # 2 x role[i] = role[i-2] + role[i+2]. Never impose it on a local advance.
    required = math.fsum(limits) / len(limits)
    return (native.maximum + guard + 1e-8 < required if increasing
            else native.minimum - guard - 1e-8 > required)


@dataclass(frozen=True, slots=True)
class PartitionReferenceConflict:
    role_index: int
    observation_id: ObservationId
    transition_ids: tuple[ObservationId, ...]
    direction: int
    guard_px: int
    reference_trace_px: float
    native_position_px: FiniteInterval
    scene_sides: tuple[BracketedSceneSide, ...]

    def __post_init__(self):
        i = self.role_index
        parents = tuple(k for side in self.scene_sides for k in side.parent_ids)
        if (i < 0 or self.direction not in (-1, 1) or self.guard_px <= 0
                or not math.isfinite(self.reference_trace_px)
                or len(self.transition_ids) < 4 or len(set(self.transition_ids)) != len(self.transition_ids)
                or tuple(s.role_index for s in self.scene_sides) not in ((i,), (i-2, i+2))
                or self.scene_sides[0].role_index < 0 or len(set(parents)) != len(parents)
                or not _separated(i, self.direction, self.reference_trace_px, self.guard_px,
                                  self.native_position_px, self.scene_sides)):
            raise ValueError("partition reference conflict requires disjoint native and complete scene limits")


def _scene_side(roles, index):
    ordinal = index // 2 if roles.direction > 0 else len(roles.compartments) - 1 - index // 2
    increasing = bool(index % 2) == (roles.direction > 0)
    side = roles.connected_scene_sides[2 * ordinal + int(increasing)]
    cells = tuple(roles.original_witnesses[j] for j in side.witnesses)
    if tuple(region for _, region in cells) != tuple(range(SPATIAL_SUPPORT_REGION_COUNT)):
        return None
    return BracketedSceneSide(index, tuple(roles.original_scene_parents[j] for j in side.witnesses),
                              tuple(box for box, _ in cells))


def _reference_range(roles, edge, variants, index):
    raw = tuple(roles.positions_by_transition.get(t) for t in edge.transition_ids)
    return reference_range_from_peaks(edge, raw, variants, index)


def reference_range_from_peaks(edge, raw, variants=(), index=None):
    """The original peak envelope at the line reference, optionally including bound models."""
    reference = edge.reference_trace_px
    traces = edge.trace_coordinates_px
    if (any(row is None for row in raw) or tuple(row[0] for row in raw) != traces
            or tuple(sorted(set(traces))) != traces or len(traces) < 4 or not traces[1]+.5 < reference < traces[-2]-.5):
        return None
    vertices = tuple(p for p, _ in edge.physical_line_region.vertices)
    intervals = [edge.full_position_interval_px, edge.effective_full_position_interval_px,
                 FiniteInterval(min(vertices), max(vertices))]
    if edge.position_protection_interval_px is not None:
        intervals.append(edge.position_protection_interval_px)
    for fit in variants:
        binding = fit.role_bindings[index]
        line = binding.line_evidence
        if (line is None or line.observation_id != edge.observation_id or line.reference_trace_px != reference
                or line.sequence_connection_constraint is not None or line.physical_line_region != edge.physical_line_region
                or line.physical_position_offset_px != FiniteInterval.exact(0.)):
            return None
        intervals.extend((binding.full_position_interval_px, fit.model_full_role_intervals_px[index]))
    # Keep the union, not the intersection, of every original peak pair
    # spanning the same trace. A central ray contributes its entire interval.
    low = min(p.minimum for p in intervals)
    high = max(p.maximum for p in intervals)
    for x, a in raw:
        if abs(x - reference) <= .5:
            low, high = min(low, a.minimum), max(high, a.maximum)
        if x+.5 >= reference:
            continue
        for y, b in raw:
            if y-.5 > reference:
                for left, right in product((x-.5, x+.5), (y-.5, y+.5)):
                    low = min(low, _interpolate(left, a.minimum, right, b.minimum, reference))
                    high = max(high, _interpolate(left, a.maximum, right, b.maximum, reference))
    return FiniteInterval(low, high)


def _reference_conflict(divider, variants, edges, baseline, bound, guard, spent, work_limit):
    roles = divider.roles
    direction = roles.direction
    count = len(roles.compartments)
    first = variants[0].role_bindings
    optical = divider.connected_optical
    if (roles.scan_end_faces is not None or divider.partition.unassigned or optical is None
            or optical.connected_rails is None or optical.partition_scenes is None
            or any(f.template.count != count or f.template.direction != direction
                   or f.phase_lattice_fit.direction != direction or f.role_bindings != first for f in variants)):
        return None, spent
    traces = tuple(t for t, _ in roles.compartments[0].original_trace_bounds)
    reference = (divider.source_shape[1] - 1) * .5
    for index in bound:
        binding = first[index]
        edge = edges.get(binding.observation_id)
        if (binding.use != SequenceBindingUse.PHASE_ANCHOR or edge is None
                or edge.measurement_basis != Basis.DIRECT_TRACE or edge.evidence_state != BoundaryEvidenceState.SUPPORT
                or edge.sequence_connection_constraint is not None or edge.native_broad_supports
                or edge.aggregate_support_id is not None or edge.added_regional_tone_role is not None
                or edge.polarity != (-direction if index % 2 else direction)
                or edge.physical_line_region is None or edge.full_direction_interval_degrees is None
                or edge.reference_trace_px != reference or edge.physical_line_region.reference_trace_px != reference
                or edge.qualified_anchor_roles != ((BoundaryRole.END if index % 2 else BoundaryRole.START),)
                or len(edge.transition_ids) > len(traces)):
            continue
        cost = (2048 + 8 * len(baseline) + 64 * (len(variants) + len(edge.physical_line_region.vertices))
                + 64 * len(traces)**2)
        if cost > work_limit - spent:
            break
        spent += cost
        if (len(set(edge.transition_ids)) != len(edge.transition_ids)
                or tuple(e for e in baseline if e.observation_id == edge.observation_id) != (edge,)
                or not set(edge.trace_coordinates_px).issubset(traces)):
            continue
        native = _reference_range(roles, edge, variants, index)
        if native is None:
            continue
        sides = (_scene_side(roles, index),)
        if None in sides or not _separated(index, direction, reference, guard, native, sides):
            if (index < 2 or index+2 >= len(first) or edge.trace_coordinates_px != traces
                    or first[index-2] is None or first[index-2].use != SequenceBindingUse.PHASE_ANCHOR
                    or first[index+2] is not None or first[(index+2) ^ 1] is not None
                    or any(f.adjacency_relations or f.calibrated_nominal_grid_fit_state is not None
                           and index not in f.calibrated_nominal_grid_fit_state.phase_anchor_role_indices
                           for f in variants)):
                continue
            sides = (_scene_side(roles, index-2), _scene_side(roles, index+2))
            if None in sides or not _separated(index, direction, reference, guard, native, sides):
                continue
        parents = tuple(k for side in sides for k in side.parent_ids)
        if len(set(parents)) == len(parents):
            return PartitionReferenceConflict(index, edge.observation_id, edge.transition_ids, direction,
                                               guard, reference, native, sides), spent
    return None, spent


def _aggregate_positions(edge, measurements):
    """One envelope, never one independent edge per contributing trace."""
    if len(edge.transition_ids) != SPATIAL_SUPPORT_REGION_COUNT or edge.polarity not in (-1, 1):
        return []
    raw = {}
    query = None
    for measurement in measurements:
        for peak in measurement.cross_height_transitions:
            if peak.transition_id not in edge.transition_ids:
                continue
            if (peak.transition_id in raw or query is not None and query is not measurement.query
                    or peak.query_id != measurement.query.query_id or peak.polarity != edge.polarity
                    or peak.polarity_support_count != len(peak.contributing_trace_coordinates_px)):
                return []
            query = measurement.query
            raw[peak.transition_id] = peak
    if query is None or len(raw) != SPATIAL_SUPPORT_REGION_COUNT:
        return []
    peaks = tuple(raw[k] for k in edge.transition_ids)
    if (tuple(p.spatial_region_index for p in peaks) != tuple(range(SPATIAL_SUPPORT_REGION_COUNT))
            or tuple(p.trace_coordinate_px for p in peaks) != edge.trace_coordinates_px
            or tuple(t for p in peaks for t in p.contributing_trace_coordinates_px) != query.trace_positions_px
            or tuple(t for p in peaks for t in p.contributing_trace_ordinals) != tuple(range(len(query.trace_positions_px)))):
        return []
    # An aggregate has no exact ray location. Allow every contributing
    # coordinate, including either end of the original region.
    return [(t, p.physical_position_interval_px) for p in peaks for t in p.contributing_trace_coordinates_px]


def partition_anchor_bytes(measurements, count):
    traces = max((len(m.query.trace_positions_px) for m in measurements), default=0)
    return 16384 + 512 * (count + traces)


@dataclass(frozen=True, slots=True)
class AggregateStockConflict:
    """The full regional measurement is beyond a different, through-going wall."""
    role_index: int
    observation_id: ObservationId
    transition_ids: tuple[ObservationId, ...]
    divider_ordinal: int
    wall: FiniteInterval
    original: FiniteInterval
    projected: FiniteInterval
    trace: int
    guard_px: int

    def __post_init__(self):
        if (self.divider_ordinal <= 0 or self.role_index not in (2*self.divider_ordinal-1, 2*self.divider_ordinal)
                or not self.observation_id or self.guard_px <= 0 or self.trace < 0
                or len(self.transition_ids) != SPATIAL_SUPPORT_REGION_COUNT
                or len(set(self.transition_ids)) != len(self.transition_ids)
                or not all(_beyond_wall(self.role_index, span, self.wall, self.guard_px)
                           for span in (self.original, self.projected))):
            raise ValueError("aggregate conflict requires all original regions beyond the complete wall")


def _beyond_wall(index, span, wall, guard):
    return (span.minimum > wall.maximum+guard+1e-7 if index % 2 else
            span.maximum < wall.minimum-guard-1e-7)


def _aggregate_wall_position(index, edge, fits, rows, before, after, wall, guard):
    from .template_photo_support import native_sequence_projection

    # The regional transition can be anywhere on its contributing rays.
    # It is one observation. Do not treat the midpoint as a direct peak.
    if not rows or tuple(t for t, _ in rows) != tuple(t for t, _ in before.original_trace_bounds):
        return None
    if (tuple(t for t, _ in rows) != tuple(t for t, _ in after.original_trace_bounds)
            or any(pos.maximum > wall.maximum for _, pos in before.original_trace_bounds)
            or any(pos.minimum < wall.minimum for _, pos in after.original_trace_bounds)):
        return None
    original = FiniteInterval(min(b.minimum for _, b in rows), max(b.maximum for _, b in rows))
    if not _beyond_wall(index, original, wall, guard):
        return None
    ref = edge.reference_trace_px
    trace = min((t for t, _ in rows), key=lambda t: (abs(t-ref), t))
    positions = [edge.full_position_interval_px, edge.effective_full_position_interval_px]
    if edge.position_protection_interval_px is not None:
        positions.append(edge.position_protection_interval_px)
    directions = [edge.full_direction_interval_degrees, edge.fit_direction_interval_degrees]
    for fit in fits:
        b = fit.role_bindings[index]
        line = b.line_evidence
        if (not line or line.observation_id != edge.observation_id or line.reference_trace_px != ref
                or line.sequence_connection_constraint is not None or line.physical_position_offset_px != FiniteInterval.exact(0.)
                or line.physical_line_region != edge.physical_line_region):
            return None
        positions.extend((fit.model_full_role_intervals_px[index], b.full_position_interval_px, b.fit_position_interval_px))
        directions.append(line.fit_direction_interval_degrees)
    angle = max(SPEC.maximum_measurable_line_angle_degrees,
                *(max(abs(d.minimum), abs(d.maximum)) for d in directions))
    span = native_sequence_projection(FiniteInterval(min(p.minimum for p in positions), max(p.maximum for p in positions)),
        FiniteInterval(-angle, angle), ref, edge.physical_line_region, FiniteInterval(trace-.5, trace+.5))
    if not _beyond_wall(index, span, wall, guard):
        return None
    return AggregateStockConflict(index, edge.observation_id, edge.transition_ids, (index+1)//2,
                                  wall, original, span, trace, guard)


def _bound_separator(fit, ordinal):
    """The only adjusted step must retain the exact measured pair being tested."""
    from .template_model import SeparatorRelation, adjacency_relation_required_bindings

    if not fit.adjacency_relations:
        return True
    if any(not isinstance(r, SeparatorRelation) or r.is_measured and r.relation_ordinal != ordinal
           for r in fit.adjacency_relations):
        return False
    required = adjacency_relation_required_bindings(fit.adjacency_relations)
    return len(required) == 2 and all((b := fit.role_bindings[index]) is not None
        and b.use == SequenceBindingUse.PHASE_ANCHOR and b.observation_id == key for index, key in required)


def interior_wall_bounds(plan, parts, ordinal):
    """Both photographed sides, including the entire uncertainty of every shared contact."""
    if not 1 <= ordinal < len(parts) or plan.ordinal in (ordinal, ordinal+1):
        return None
    before, after = parts[ordinal-1:ordinal+1]
    left, past = plan.spans[ordinal-1]
    return FiniteInterval(min(left-.5, *(p.minimum for _, p in after.original_trace_bounds)),
                          max(past-.5, *(p.maximum for _, p in before.original_trace_bounds)))


def refute_aggregate_wall(divider, fits, edges, measurements, guard, limit):
    """Only a complete wall between two independently occupied photos is eligible."""
    tapered = divider.connected_optical.tapered_stock
    interior = getattr(divider.connected_optical, 'interior_order', None)
    gap = getattr(tapered, 'gap', None)
    if (not fits or interior is None and getattr(gap, 'closing', None) is None
            or interior is not None and tapered is not None
            or guard <= 0 or divider.roles.direction != 1):
        return None, 0
    parts = divider.roles.compartments
    n = len(parts)
    spent = 64*(1+n*len(fits)+len(measurements))
    if spent > limit:
        return None, 0
    reserved = None if interior is None else interior.plan.ordinal
    if (interior is None and len(gap.cores)+2 != n or parts != divider.partition.compartments
            or interior is not None and (reserved != divider.roles.reserved_interior or not interior.plan.applies_to(fits))
            or not all(p.ordinal == i and bool(p.witness_indices) == (i != reserved) for i, p in enumerate(parts, 1))
            or any(f.template.count != n or f.template.direction != 1
                   or interior is None and f.adjacency_relations for f in fits)):
        return None, spent
    for index in range(1, 2*n-1):
        b = fits[0].role_bindings[index]
        ordinal = (index+1)//2
        if not b or (ordinal == gap.ordinal if interior is None else reserved in (ordinal, ordinal+1)):
            continue
        edge = edges.get(b.observation_id)
        if (edge is None or edge.measurement_basis != Basis.CROSS_HEIGHT_AGGREGATE
                or edge.observation_id != b.observation_id or edge.physical_line_region is None
                or edge.physical_line_region.reference_trace_px != edge.reference_trace_px
                or edge.native_broad_supports or edge.added_regional_tone_role is not None
                or edge.evidence_state != BoundaryEvidenceState.SUPPORT or edge.sequence_connection_constraint is not None
                or edge.raw_evidence_group_id is not None or edge.full_direction_interval_degrees is None
                or any(not (item := f.role_bindings[index]) or item.use != SequenceBindingUse.PHASE_ANCHOR
                       or item.observation_id != b.observation_id for f in fits)):
            continue
        before, after = parts[ordinal-1:ordinal+1]
        cost = (32*sum(len(m.cross_height_transitions)+len(m.query.trace_positions_px) for m in measurements)
                + 128*((1+len(edge.physical_line_region.vertices))*(1+len(fits))+len(before.original_trace_bounds)
                       +len(after.original_trace_bounds)+len(divider.partition.unassigned)))
        if spent+cost > limit:
            return None, spent
        spent += cost
        if any(ordinal in u.intersected_ordinals and ordinal+1 in u.intersected_ordinals
               for u in divider.partition.unassigned):
            continue
        if interior is None:
            left, past = gap.cores[ordinal-1-int(ordinal > gap.ordinal)]
            wall = FiniteInterval(left-.5, past-.5)
        else:
            if not all(_bound_separator(f, ordinal) for f in fits):
                continue
            wall = interior_wall_bounds(interior.plan, parts, ordinal)
        conflict = _aggregate_wall_position(index, edge, fits, _aggregate_positions(edge, measurements),
            before, after, wall, guard)
        if conflict is not None:
            return conflict, spent
    return None, spent


def refute_partition_anchor(divider, variants, edges, baseline, measurements, *, guard, work_limit):
    """Use scene evidence only to disprove the recorded anchor, never to qualify a replacement."""
    roles = divider.roles
    if not variants or not roles.connected_scene_sides or guard <= 0:
        return None, 0
    count = len(roles.compartments)
    spent = 32 * (1 + count + len(measurements) + len(variants))
    if spent > work_limit:
        return None, 0
    first = variants[0].role_bindings
    bound = [i for i, binding in enumerate(first) if binding is not None]
    if len(bound) > 1:
        check = 64 * count * len(variants) + 8 * len(roles.compartments[0].original_trace_bounds)
        if spent + check > work_limit:
            return None, spent
        return _reference_conflict(divider, variants, edges, baseline, bound, guard, spent + check, work_limit)
    if not bound:
        return None, spent
    index, = bound
    binding = first[index]
    edge = edges.get(binding.observation_id)
    if (edge is None or edge.measurement_basis not in (Basis.DIRECT_WITH_AGGREGATE, Basis.CROSS_HEIGHT_AGGREGATE)
            or edge.evidence_state != BoundaryEvidenceState.SUPPORT or edge.sequence_connection_constraint is not None
            or edge.physical_line_region is None or edge.full_direction_interval_degrees is None
            or edge.physical_line_region.reference_trace_px != edge.reference_trace_px
            or edge.native_broad_supports or edge.added_regional_tone_role is not None
            or binding.use != SequenceBindingUse.PHASE_ANCHOR or not edge.transition_ids
            or any(f.template.direction != roles.direction or f.template.count != count for f in variants)):
        return None, spent
    tagged = edge.measurement_basis == Basis.DIRECT_WITH_AGGREGATE
    lookup = 4 * len(baseline) if tagged else 16 * sum(len(m.cross_height_transitions) for m in measurements)
    traces = max((len(m.query.trace_positions_px) for m in measurements), default=0)
    if len(edge.transition_ids) > traces:
        return None, spent
    cost = lookup + 128 * (1 + traces + len(edge.physical_line_region.vertices)) * max(10, len(variants))
    if cost > work_limit - spent:
        return None, spent
    spent += cost
    if (len(set(edge.transition_ids)) != len(edge.transition_ids)
            or any(f.role_bindings != first for f in variants)):
        return None, spent
    if tagged:
        if edge.aggregate_support_id is None or _registered_direct_parent(edge, baseline) is None:
            return None, spent
        positions = [roles.positions_by_transition.get(k) for k in edge.transition_ids]
        if any(p is None for p in positions) or tuple(p[0] for p in positions) != edge.trace_coordinates_px:
            return None, spent
    else:
        positions = _aggregate_positions(edge, measurements)
        if not positions:
            return None, spent
    positions.append((edge.reference_trace_px, edge.effective_full_position_interval_px))
    bounds = bound_role_envelope(divider.source_shape[1], index, variants, edge, positions)
    if not bounds:
        return None, spent
    envelope, slope, lower, upper = bounds
    ordinal = index // 2 if roles.direction > 0 else count - 1 - index // 2
    increasing = bool(index % 2) == (roles.direction > 0)
    side = roles.connected_scene_sides[2 * ordinal + int(increasing)]
    witnesses = []
    for i in side.witnesses:
        box, _ = roles.original_witnesses[i]
        projected = project_cell_box(envelope, slope, box)
        witness = NativeSceneRoleRefutation(index, edge.observation_id, roles.original_scene_parents[i], box,
            FiniteInterval(projected.minimum + lower, projected.maximum + upper))
        if not _misses(witness, increasing, guard):
            return None, spent
        witnesses.append(witness)
    return PartitionAnchorConflict(index, edge.observation_id, edge.transition_ids,
                                   roles.direction, guard, tuple(witnesses)), spent
