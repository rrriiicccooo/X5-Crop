"""Counterexamples for the first and last slot of a measured sequence with one extra count."""

from dataclasses import dataclass

from ...domain import Box, FiniteInterval, ObservationId
from .model import SPATIAL_SUPPORT_REGION_COUNT
from .native_guarded_lattice_scene import bound_role_envelope, project_cell_box
from .native_partition_anchor import BracketedSceneSide
from .observation_types import BoundaryEdgeMeasurementBasis as Basis
from .template_model import ContactRelation, OverlapRelation, SeparatorRelation, SequenceBindingUse


@dataclass(frozen=True, slots=True)
class ReservedRoleConflict:
    role_index: int
    observation_id: ObservationId
    transition_ids: tuple[ObservationId, ...]
    last_start_id: ObservationId
    guard_px: int
    projected_px: FiniteInterval
    earliest_start_px: float | None
    latest_start_px: float
    additional_start_px: float | None
    scenes: BracketedSceneSide | None
    scanner_exit_id: ObservationId | None = None

    def __post_init__(self):
        early, late = self.projected_px.minimum-self.guard_px, self.projected_px.maximum+self.guard_px
        if (self.role_index < 0 or self.role_index % 2 or not self.observation_id or not self.last_start_id
                or self.observation_id == self.last_start_id or self.guard_px <= 0
                or not self.transition_ids or len(set(self.transition_ids)) != len(self.transition_ids)
                or self.role_index == 0 and (self.earliest_start_px is not None or self.scenes is not None
                    or self.additional_start_px is not None)
                or self.role_index > 0 and (self.earliest_start_px is None or self.scenes is None or self.scanner_exit_id
                    or self.scenes.role_index != self.role_index or self.earliest_start_px > self.latest_start_px)
                or self.additional_start_px is not None and late + 1e-7 >= self.additional_start_px
                or not (early > self.latest_start_px + 1e-7
                        or self.earliest_start_px is not None and late + 1e-7 < self.earliest_start_px)):
            raise ValueError('reserved slot conflict must exclude every possible terminal assignment')


def _native_at_reference(roles, variants, edge, index, transverse):
    if (edge.measurement_basis not in (Basis.DIRECT_TRACE, Basis.DIRECT_WITH_AGGREGATE)
            or edge.sequence_connection_constraint is not None or not edge.transition_ids
            or edge.physical_line_region is None or edge.full_direction_interval_degrees is None
            or len(set(edge.transition_ids)) != len(edge.transition_ids)
            or edge.reference_trace_px != (transverse-1)*.5):
        return None
    peaks = [roles.positions_by_transition.get(t) for t in edge.transition_ids]
    if (None in peaks or tuple(row[0] for row in peaks) != edge.trace_coordinates_px
            or any(f.role_bindings[index] is None or f.role_bindings[index].use != SequenceBindingUse.PHASE_ANCHOR
                   for f in variants)):
        return None
    peaks.append((edge.reference_trace_px, edge.effective_full_position_interval_px))
    bounds = bound_role_envelope(transverse, index, variants, edge, peaks)
    if not bounds:
        return None
    envelope, slope, lo, hi = bounds
    x = int(edge.reference_trace_px)
    extent = project_cell_box(envelope, slope, Box(x, 0, x+1, 1))
    return FiniteInterval(extent.minimum+lo, extent.maximum+hi)


def _leading_scene(prefix, count):
    chosen = {}
    for ray in prefix.scene_rays:
        if ray.ordinal != count or not ray.separate_from_stock:
            continue
        current = chosen.get(ray.region)
        if current is None or ray.cell.bottom < current.cell.bottom:
            chosen[ray.region] = ray
    if len(chosen) != SPATIAL_SUPPORT_REGION_COUNT:
        return None
    rows = tuple(chosen[i] for i in range(SPATIAL_SUPPORT_REGION_COUNT))
    return BracketedSceneSide(2*count-2, tuple(r.scene_parent_id for r in rows), tuple(r.cell for r in rows))


def _exit_instead_of_photo(roles, variants, edge):
    """Any shorter last step must be tied to the same verified, unshifted scanner exit."""
    if edge is None or edge.physical_line_region is None or edge.sequence_connection_constraint is not None:
        return False
    for fit in variants:
        if roles.permits_prefix_order((fit,)):
            continue
        if not fit.adjacency_relations:
            return False
        relation = fit.adjacency_relations[-1]
        binding = fit.role_bindings[-2]
        if (not isinstance(relation, SeparatorRelation) or not relation.is_measured
                or relation.relation_ordinal != fit.template.count-1 or binding is None
                or binding.observation_id != edge.observation_id
                or relation.next_start_edge_observation_id != edge.observation_id
                or relation.signed_gap_interval_px.minimum <= 0):
            return False
        line = binding.line_evidence
        if (line is None or line.observation_id != edge.observation_id
                or line.reference_trace_px != edge.reference_trace_px
                or line.physical_line_region != edge.physical_line_region
                or line.sequence_connection_constraint is not None
                or line.physical_position_offset_px != FiniteInterval.exact(0.)):
            return False
    return True


def refute_reserved_role(divider, variants, edges, guard, limit):
    """Compare all bound variants to either a leading slot or a trailing partial exposure."""
    if not divider.roles.reserved_prefix or not variants:
        return None, 0
    coverage = divider.connected_optical.literal_coverage
    prefix = coverage.reserved
    count = len(divider.partition.compartments)
    spent = 256 + 32*len(variants)*count
    if spent > limit:
        return None, 0
    if (any(f.template.count != count or f.template.direction != 1 for f in variants)
            or any(isinstance(r, OverlapRelation) for f in variants for r in f.adjacency_relations)):
        return None, spent
    minimum_width = min(min(f.template.frame_width_px.minimum, f.pitch_fit.frame_width_px.minimum)
                        for f in variants)
    for index in (0, 2*count-2):
        anchor = variants[0].role_bindings[index]
        if anchor is None or anchor.observation_id == prefix.last_start_id:
            continue
        edge = edges.get(anchor.observation_id)
        if edge is None or edge.physical_line_region is None:
            continue
        cost = 512 + 64*(len(edge.physical_line_region.vertices)+len(edge.transition_ids)+len(variants)*count)
        if index:
            cost += 16*len(prefix.scene_rays)
        if spent+cost > limit:
            break
        spent += cost
        actual = _native_at_reference(divider.roles, variants, edge, index, divider.source_shape[1])
        if actual is None:
            continue
        early, late = actual.minimum-guard, actual.maximum+guard
        alternative = None
        lower = None
        scenes = None
        scanner = None
        if not index:
            if not divider.roles.permits_prefix_order(variants):
                scanner = prefix.scanner_exit_id
                exit_edge = edges.get(scanner)
                if exit_edge is None or exit_edge.physical_line_region is None:
                    continue
                extra = 64*len(variants)*(count+len(exit_edge.physical_line_region.vertices))
                if spent+extra > limit:
                    break
                spent += extra
                if not _exit_instead_of_photo(divider.roles, variants, exit_edge):
                    continue
            upper = coverage.intervals[0][0].maximum - minimum_width
        else:
            # If the additional slot is at the trailing end, the previous
            # photo must be complete before a true zero-gap contact. Do
            # not assume a normal pitch or use this for overlaps.
            if not divider.roles.permits_prefix_order(variants):
                if any(not f.adjacency_relations or not isinstance(f.adjacency_relations[-1], ContactRelation)
                       or f.adjacency_relations[-1].relation_ordinal != count-1
                       or f.adjacency_relations[-1].shared_edge_observation_id != edge.observation_id
                       for f in variants):
                    continue
                alternative = prefix.last_start_px.minimum + minimum_width - prefix.guard_px
                if late+1e-7 >= alternative:
                    continue
            scenes = _leading_scene(prefix, count)
            upper = None if scenes is None else scenes.limit(edge.reference_trace_px, False)
            lower = coverage.divider_intervals[-1][0]-.5
            if upper is None or lower > upper:
                continue
        if early > upper+1e-7 or lower is not None and late+1e-7 < lower:
            return ReservedRoleConflict(index, edge.observation_id, edge.transition_ids, prefix.last_start_id,
                                        guard, actual, lower, upper, alternative, scenes, scanner), spent
    return None, spent
