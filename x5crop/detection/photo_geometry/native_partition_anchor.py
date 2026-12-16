"""Counterevidence for a lone phase anchor in a fully photographed partition."""

from dataclasses import dataclass

from ...domain import FiniteInterval, ObservationId
from .model import BoundaryEvidenceState, SPATIAL_SUPPORT_REGION_COUNT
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
    if len(bound) != 1:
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
