"""Separate an internal material dispute from the positioning of a whole, independently numbered strip."""

from dataclasses import dataclass, replace

from ...domain import EvidenceState, FiniteInterval, ObservationId
from .model import BoundaryEvidenceState, SPATIAL_SUPPORT_REGION_COUNT
from .observation_types import BoundaryEdgeMeasurementBasis, SeparatorBandMeasurementBasis, SeparatorMaterialPolarity
from .template_direct_role_authority import DirectRoleBindingAuthority
from .template_model import SequenceBindingUse
from .template_photo_support import full_native_sequence_projection


def pair_check_bounds(registered, observations, bands, cells):
    # Scan the authority, original observations and bands. At most four bound
    # lines plus the two faces of each of the two material bands.
    roles = 2 * registered.template.count
    traces = len(registered.source_domain.native_ordinal_roles.compartments[0].original_trace_bounds)
    rows = observations + bands + roles
    return 1024 + 2*roles*rows + 8*64*(1+traces) + 16*cells, 16384 + 512*rows + 4096*roles + 512*traces


def _domain(edge, roles, extent, axis):
    """Protect every original line state and every measured peak at its own trace."""
    if (edge is None or edge.measurement_basis != BoundaryEdgeMeasurementBasis.DIRECT_TRACE
            or edge.evidence_state != BoundaryEvidenceState.SUPPORT
            or edge.sequence_connection_constraint is not None or edge.physical_line_region is None
            or edge.full_direction_interval_degrees is None or not edge.transition_ids
            or len(edge.transition_ids) != len(edge.trace_coordinates_px)):
        return None
    peaks = tuple(roles.positions_by_transition.get(key) for key in edge.transition_ids)
    if (any(p is None for p in peaks) or tuple(t for t, _ in peaks) != edge.trace_coordinates_px
            or len(peaks) > len(roles.compartments[0].original_trace_bounds)
            or len(edge.physical_line_region.vertices) > 4 * len(peaks) + 4):
        return None
    span = full_native_sequence_projection(edge.full_position_interval_px, edge.full_direction_interval_degrees,
        edge.reference_trace_px, edge.physical_line_region, extent, axis)
    return FiniteInterval(min(span.minimum, *(r.minimum for _, r in peaks)) - .5,
                          max(span.maximum, *(r.maximum for _, r in peaks)) + .5)


@dataclass(frozen=True)
class MaterialPairProtection:
    original_authority: DirectRoleBindingAuthority
    first_ordinal: int
    light_band_id: ObservationId
    dark_band_id: ObservationId
    # Original role index, including both sides of the displaced light line.
    edges: tuple[tuple[int, ObservationId, FiniteInterval], ...]
    limits: tuple[FiniteInterval, ...]

    def __post_init__(self):
        facts = [f for f in self.original_authority.facts if f.state == EvidenceState.CONTRADICTED]
        first = 2*(self.first_ordinal-1)
        if (self.original_authority.state != EvidenceState.CONTRADICTED or len(facts) != 1
                or facts[0].blocking_material_conflict_ids != (self.light_band_id,)
                or facts[0].role_index not in (first+1, first+2) or self.dark_band_id == self.light_band_id
                or len(self.limits) != 2 or len({key for _, key, _ in self.edges}) != len(self.edges)
                or sum(i == facts[0].role_index for i, _, _ in self.edges) != 2
                or (facts[0].role_index, facts[0].observation_id) not in {(i, key) for i, key, _ in self.edges}
                or any(not first <= i < first+4 or not self.limits[(i-first)//2].minimum
                       <= span.minimum < span.maximum <= self.limits[(i-first)//2].maximum for i, _, span in self.edges)):
            raise ValueError("material disagreement requires both original lines inside the same protected photo")

    def seed(self, fit):
        first = 2*(self.first_ordinal-1)
        return replace(fit, role_bindings=tuple(None if first <= i < first+4 else binding
            for i, binding in enumerate(fit.role_bindings)))

    def independently_positioned(self, fit):
        grid = fit.calibrated_nominal_grid_fit_state
        first = 2*(self.first_ordinal-1)
        return (grid is not None and grid.retained_direct_constraint_rank == 3
                and all(not first <= i < first+4 for i in grid.phase_anchor_role_indices)
                and any(i < first for i in grid.phase_anchor_role_indices)
                and any(i >= first+4 for i in grid.phase_anchor_role_indices))

    def accepts_output(self, phase, width, coverage):
        # The held-out pair provides no anchor votes. A later local pair
        # can add to the W hull, never narrow the unaffected native evidence.
        fit = phase.best
        lower = self.first_ordinal-1
        component = width.native_complete_width_component
        if (not self.independently_positioned(fit) or component is None or not component.is_width_independent
                or any(b is not None and b.use != SequenceBindingUse.LOCAL_REFINEMENT
                       for b in fit.role_bindings[2*lower:2*lower+4])
                or coverage.scanner_stock is None
                or coverage.scanner_stock.measured_photo_limits[::fit.template.direction][lower:lower+2] != self.limits):
            return False
        pairs = tuple(p for p in component.pairs if p.frame_ordinal not in (lower+1, lower+2))
        try:
            outside = replace(component, pairs=pairs).projection_px
        except ValueError:
            return False
        return (component.projection_px.minimum <= outside.minimum <= outside.maximum <= component.projection_px.maximum
                and all(required.minimum <= own.minimum < own.maximum <= required.maximum
                    for required, own in zip(coverage.required_long_intervals_px[lower:lower+2], self.limits, strict=True)))


def measure_material_pair(fit, authority, divider, observations, bands, extent, *, baseline=None):
    """Require one light conflict inside one photo and a different, complete dark wall between photos."""
    conflicts = [f for f in authority.facts if f.state == EvidenceState.CONTRADICTED]
    if (authority.state != EvidenceState.CONTRADICTED or len(conflicts) != 1
            or len(conflicts[0].blocking_material_conflict_ids) != 1
            or divider is None or divider.connected_optical is None or divider.partition.unassigned):
        return None
    conflict = conflicts[0]
    raster = divider.connected_optical.raster_texture
    n, direction = fit.template.count, fit.template.direction
    if (raster is None or not raster.scene_parents or divider.roles.direction != direction
            or len(raster.ends.photo_limits) != n or len(divider.partition.compartments) != n):
        return None
    role = conflict.role_index
    physical = role if direction > 0 else 2*n-1-role
    wall = (physical+1)//2
    if not 1 < wall < n-1 or any(abs(i-wall) <= 1 for i, _ in raster.ends.shared_contacts):
        return None
    source_limits = raster.ends.photo_limits[wall-1:wall+1]
    if (source_limits != tuple(p.source_normal_extent_px for p in divider.partition.compartments[wall-1:wall+1])
            or source_limits[0].maximum >= source_limits[1].minimum):
        return None
    # An original peak or a full line passing through a confirmed scene
    # cannot safely be confined to the fringe of that photo.
    scene = {}
    for ray in raster.confirmed:
        if ray.ordinal in (wall, wall+1):
            lo, hi = scene.get(ray.ordinal, (ray.cell.top, ray.cell.bottom))
            scene[ray.ordinal] = min(lo, ray.cell.top), max(hi, ray.cell.bottom)
    if len(scene) != 2:
        return None
    first = wall if direction > 0 else n-wall
    limits = source_limits[::direction]
    disputed = fit.role_bindings[role]
    if disputed is None or disputed.observation_id != conflict.observation_id:
        return None
    light = [b for b in bands if b.observation_id in conflict.blocking_material_conflict_ids]
    if (len(light) != 1 or light[0].measurement_basis != SeparatorBandMeasurementBasis.DIRECT_TRACE
            or light[0].evidence_state != BoundaryEvidenceState.CONTRADICTION
            or light[0].material_polarity != SeparatorMaterialPolarity.LIGHT
            or light[0].gap_interval_px.minimum <= 0):
        return None
    light = light[0]
    inner = (light.left_edge_observation_id, light.right_edge_observation_id)
    if conflict.observation_id not in inner:
        return None
    dark = [b for b in bands if b.measurement_basis == SeparatorBandMeasurementBasis.DIRECT_TRACE
            and b.evidence_state == BoundaryEvidenceState.SUPPORT
            and b.material_polarity == SeparatorMaterialPolarity.DARK
            and b.gap_interval_px.minimum > 0
            and b.material_support_region_count >= SPATIAL_SUPPORT_REGION_COUNT-1
            and (b.left_edge_observation_id == inner[1] if physical%2 else b.right_edge_observation_id == inner[0])]
    if len(dark) != 1:
        return None
    dark = dark[0]
    faces = (dark.left_edge_observation_id, dark.right_edge_observation_id)[::direction]
    start = 2*(first-1)
    required = {(role, key) for key in inner}
    required.update(((start+1, faces[0]), (start+2, faces[1])))
    from .native_guarded_lattice_scene import _registered_direct_parent

    observed = {e.observation_id: e for e in observations}
    if baseline is None:
        baseline = observations
    for index in range(start, start+4):
        binding = fit.role_bindings[index]
        if binding is None:
            continue
        edge = observed.get(binding.observation_id)
        line = binding.line_evidence
        if (edge is None or binding.use != SequenceBindingUse.PHASE_ANCHOR or line is None
                or binding.full_position_interval_px != edge.full_position_interval_px
                or line.physical_line_region != edge.physical_line_region
                or line.reference_trace_px != edge.reference_trace_px
                or line.sequence_connection_constraint is not None
                or line.physical_position_offset_px != FiniteInterval.exact(0.)):
            return None
        required.add((index, binding.observation_id))
    identities = {key for _, key in required}
    if (len(identities) != len(required)
            or sum(i == role for i, _ in required) != 2
            or any(b is not None and b.observation_id in identities
                   for b in fit.role_bindings[:start]+fit.role_bindings[start+4:])):
        return None
    domains = []
    for index, key in sorted(required, key=lambda x: (x[0], str(x[1]))):
        edge = observed.get(key)
        if edge is None or edge.measurement_basis not in (
                BoundaryEdgeMeasurementBasis.DIRECT_TRACE, BoundaryEdgeMeasurementBasis.DIRECT_WITH_AGGREGATE):
            return None
        span = _domain(_registered_direct_parent(edge, baseline), divider.roles, extent, divider.width_axis)
        if span is None:
            return None
        bound = fit.role_bindings[index]
        if bound is not None and bound.observation_id == key:
            model = fit.model_full_role_intervals_px[index]
            span = FiniteInterval(min(span.minimum, model.minimum-.5), max(span.maximum, model.maximum+.5))
        own = limits[(index-start)//2]
        lo, hi = scene[index//2+1 if direction > 0 else n-index//2]
        if (not own.minimum <= span.minimum < span.maximum <= own.maximum
                or (span.maximum >= lo-.5 if (index%2 == 0) == (direction > 0) else span.minimum <= hi-.5)):
            return None
        domains.append((index, key, span))
    return MaterialPairProtection(authority, first, light.observation_id, dark.observation_id, tuple(domains), limits)
