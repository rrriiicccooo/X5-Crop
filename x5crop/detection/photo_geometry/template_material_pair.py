"""Separate an internal material dispute from the positioning of a whole, independently numbered strip."""

from dataclasses import dataclass, replace

from ...domain import EvidenceState, FiniteInterval, ObservationId
from .model import BoundaryAxis, BoundaryEvidenceState, SPATIAL_SUPPORT_REGION_COUNT
from .observation_types import BoundaryEdgeMeasurementBasis, SeparatorBandMeasurementBasis, SeparatorMaterialPolarity
from .template_direct_role_authority import DirectRoleBindingAuthority
from .template_model import SequenceBindingUse
from .template_photo_support import full_native_sequence_projection


def pair_check_bounds(registered, observations, bands, cells, *, interior=False):
    # Scan the authority, original observations and bands. At most four bound
    # lines plus the two faces of each of the two material bands.
    roles = 2 * registered.template.count
    traces = len(registered.source_domain.native_ordinal_roles.compartments[0].original_trace_bounds)
    rows = observations + bands + roles
    # Both outer registrations also retain their coupled projections and peaks.
    extra = roles*(64*(traces+1)+rows) + 128*(traces+1) if interior else 0
    return 1024 + 2*roles*rows + 8*64*(1+traces) + 16*cells + extra, 16384 + 512*rows + 4096*roles + 512*traces


def _domains(edge, roles, extent, axis, *, terminal=False):
    """Protect every original line state and every measured peak at its own trace."""
    if (edge is None or edge.measurement_basis != BoundaryEdgeMeasurementBasis.DIRECT_TRACE
            or edge.evidence_state != BoundaryEvidenceState.SUPPORT
            or edge.sequence_connection_constraint is not None or edge.physical_line_region is None
            or edge.full_direction_interval_degrees is None or not edge.transition_ids
            or len(edge.transition_ids) != len(edge.trace_coordinates_px)):
        return None, None
    peaks = tuple(roles.positions_by_transition.get(key) for key in edge.transition_ids)
    if (any(p is None for p in peaks) or tuple(t for t, _ in peaks) != edge.trace_coordinates_px
            or len(peaks) > len(roles.compartments[0].original_trace_bounds)
            or len(edge.physical_line_region.vertices) > 4 * len(peaks) + 4):
        return None, None
    span = full_native_sequence_projection(edge.full_position_interval_px, edge.full_direction_interval_degrees,
        edge.reference_trace_px, edge.physical_line_region, extent, axis)
    low = min(r.minimum for _, r in peaks)
    high = max(r.maximum for _, r in peaks)
    joint = None
    if terminal:
        # Keep all the actual peaks, even those off the physical line. The
        # independent angle/position product still governs initial admission.
        last = (extent.height if axis == BoundaryAxis.X else extent.width)-1
        a, b = (edge.physical_line_region.project(t) for t in (0., float(last)))
        joint = FiniteInterval(min(low, a.minimum, b.minimum)-.5, max(high, a.maximum, b.maximum)+.5)
    return FiniteInterval(min(span.minimum, low) - .5, max(span.maximum, high) + .5), joint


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


@dataclass(frozen=True)
class InteriorMaterialHoldout:
    """A disputed observation is held out of estimation, never out of protection."""

    original_authority: DirectRoleBindingAuthority
    first_ordinal: int
    held_role: int
    light_band_id: ObservationId
    outer_id: ObservationId
    anchor_support: float
    edges: tuple[tuple[ObservationId, FiniteInterval], ...]
    original_position: FiniteInterval
    inside: FiniteInterval
    outside: FiniteInterval
    anchor_roles: tuple[int, int]
    registered: tuple[tuple[int, ObservationId, FiniteInterval], ...]
    grid_limits: tuple[FiniteInterval, ...]
    terminal_support: tuple[FiniteInterval, FiniteInterval]

    def __post_init__(self):
        facts = [f for f in self.original_authority.facts if f.state == EvidenceState.CONTRADICTED]
        if (self.original_authority.state != EvidenceState.CONTRADICTED or len(facts) != 1
                or facts[0].role_index != self.held_role
                or facts[0].blocking_material_conflict_ids != (self.light_band_id,)
                or self.held_role not in (2*self.first_ordinal-1, 2*self.first_ordinal)
                or self.held_role in self.anchor_roles or len(set(self.anchor_roles)) != 2
                or not 0 < self.anchor_support <= 2 or len(self.edges) != 2
                or tuple((i, key) for i, key, _ in self.registered) != tuple(
                    (f.role_index, f.observation_id) for f in self.original_authority.facts)
                or not self.grid_limits or any(not 0 <= i < 2*len(self.grid_limits) for i, _, _ in self.registered)
                or not self.registered or self.registered[0][0] != 0
                or self.registered[-1][0] != 2*len(self.grid_limits)-1
                or len(self.terminal_support) != 2 or any(
                    not row[2].minimum <= span.minimum < span.maximum <= row[2].maximum
                    for row, span in zip((self.registered[0], self.registered[-1]), self.terminal_support))
                or any(a.maximum >= b.minimum for a, b in zip(self.grid_limits, self.grid_limits[1:]))
                or len({self.light_band_id, self.outer_id, *(key for key, _ in self.edges)}) != 4
                or facts[0].observation_id not in {key for key, _ in self.edges}
                or not (self.outside.maximum < self.inside.minimum or self.inside.maximum < self.outside.minimum)):
            raise ValueError("unverified separation cannot isolate an internal material dispute")

    def seed(self, fit):
        # No other observation votes at this adjacency. Preserve the original
        # candidate separately, including its entire validation failure.
        i = self.held_role
        bindings = fit.role_bindings
        adjacent = i+1 if i % 2 else i-1
        if (bindings[i] is None or bindings[adjacent] is not None or fit.adjacency_relations
                or fit.template.direction != 1 or fit.template.count != len(self.grid_limits)
                or tuple((k, b.observation_id) for k, b in enumerate(bindings) if b is not None)
                    != tuple((k, key) for k, key, _ in self.registered)):
            raise ValueError("a shared or measured relation cannot lose its anchor")
        return replace(fit, role_bindings=tuple(b if k in self.anchor_roles else None for k, b in enumerate(bindings)),
                       phase_support_coverage=self.anchor_support)

    def independently_positioned(self, fit):
        from .template_phase_candidate_model import _phase_residual_compatible

        grid = fit.calibrated_nominal_grid_fit_state
        return (grid is not None and grid.retained_direct_constraint_rank == 2
                and self.anchor_roles == grid.phase_anchor_role_indices
                and self.grid_limits == grid.optical_compartment_limits
                and self.held_role not in grid.phase_anchor_role_indices and _phase_residual_compatible(fit)
                and fit.role_bindings[self.held_role] is None)


def _interior_holdout(fit, authority, conflict, divider, observations, bands, extent, baseline):
    """Two measured photos fix order. The outer contact is not another width vote."""
    from .native_guarded_lattice_scene import _registered_direct_parent

    pair = divider.interior_size
    n, direction = fit.template.count, fit.template.direction
    scan = pair.scan
    if (direction != 1 or scan is None or len(scan.grid_limits) != n
            or fit.role_bindings[0] is None or fit.role_bindings[-1] is None):
        return None
    role = conflict.role_index
    binding = fit.role_bindings[role]
    if (binding is None or binding.observation_id != conflict.observation_id
            or binding.use != SequenceBindingUse.PHASE_ANCHOR or fit.adjacency_relations
            or fit.role_bindings[role+1 if role % 2 else role-1] is not None
            or divider.direction != direction or n != len(divider.partition.compartments)):
        return None
    start = 2*(pair.first_ordinal-1)
    if role not in (start, start+3):
        return None
    high = role == start+3
    rim = next((item.face for item in pair.opposite_rims if item.high == high), None)
    if rim is None:
        return None
    inner = pair.fronts[role-start].position
    first = (role+1)//2
    if not 1 < first < n-1:
        return None
    band = next((b for b in bands if b.observation_id == conflict.blocking_material_conflict_ids[0]), None)
    if (band is None or band.measurement_basis != SeparatorBandMeasurementBasis.DIRECT_TRACE
            or band.evidence_state != BoundaryEvidenceState.CONTRADICTION
            or band.material_polarity != SeparatorMaterialPolarity.LIGHT or band.gap_interval_px.minimum <= 0):
        return None
    ids = (band.left_edge_observation_id, band.right_edge_observation_id)
    if binding.observation_id not in ids or any(i != role and b is not None and b.observation_id in ids
                                               for i, b in enumerate(fit.role_bindings)):
        return None
    observed = {o.observation_id: o for o in observations}
    anchors = []
    for idx in ((0, 2) if high else (1, 3)):
        i = start+idx
        b = fit.role_bindings[i]
        if (b is None or b.use != SequenceBindingUse.PHASE_ANCHOR
                or not any(f.role_index == i and f.observation_id == b.observation_id
                           and f.state == EvidenceState.SUPPORTED for f in authority.facts)):
            return None
        edge = observed.get(b.observation_id)
        position = pair.fronts[idx].position
        if (edge is None or edge.polarity != (1 if high else -1)
                or edge.measurement_basis != BoundaryEdgeMeasurementBasis.DIRECT_TRACE
                or edge.full_position_interval_px != b.full_position_interval_px
                or not position.contains(b.canonical_position_px)
                or edge.sequence_connection_constraint is not None
                or edge.physical_line_region is None or b.line_evidence is None
                or b.line_evidence.physical_line_region != edge.physical_line_region):
            return None
        anchors.append(i)
    limits = []
    original = fit.model_full_role_intervals_px[role]
    for key in ids:
        item = observed.get(key)
        if item is None or item.measurement_basis != BoundaryEdgeMeasurementBasis.DIRECT_TRACE:
            return None
        parent = _registered_direct_parent(item, baseline)
        span, _ = _domains(parent, divider.roles, extent, divider.width_axis)
        if span is None or parent.observation_id != key:
            return None
        limits.append((key, span))
    location = limits[int(high)][1]
    if (location.minimum > inner.maximum or location.maximum < inner.minimum
            or any(a.maximum >= rim.position.minimum if high else a.minimum <= rim.position.maximum
                   for a in (original, *(s for _, s in limits)))):
        return None
    registered, terminals = [], []
    chains = divider.connected_optical.sustained_stock.chains
    for i, item in enumerate(fit.role_bindings):
        if item is None:
            continue
        edge = observed.get(item.observation_id)
        line = item.line_evidence
        if (edge is None or item.use != SequenceBindingUse.PHASE_ANCHOR or line is None
                or edge.full_position_interval_px != item.full_position_interval_px
                or line.physical_line_region != edge.physical_line_region
                or line.reference_trace_px != edge.reference_trace_px or line.sequence_connection_constraint is not None
                or line.physical_position_offset_px != FiniteInterval.exact(0.)):
            return None
        parent = _registered_direct_parent(edge, baseline)
        outer = i in (0, 2*n-1)
        bound, joint = _domains(parent, divider.roles, extent, divider.width_axis, terminal=outer)
        if bound is None or not scan.grid_limits[i//2].contains(item.canonical_position_px):
            return None
        # No held line votes for the grid. Protect the full original model,
        # both direct and aggregate states, even outside the optical partition.
        model = fit.model_full_role_intervals_px[i]
        position = item.full_position_interval_px
        span = FiniteInterval(min(bound.minimum, model.minimum-.5, position.minimum-.5),
                              max(bound.maximum, model.maximum+.5, position.maximum+.5))
        if joint is not None:
            terminals.append(FiniteInterval(min(joint.minimum, model.minimum-.5, position.minimum-.5),
                                            max(joint.maximum, model.maximum+.5, position.maximum+.5)))
        cell = scan.grid_limits[i//2]
        if (span.maximum < cell.minimum or span.minimum > cell.maximum
                or any(item.canonical_position_px <= chain[i//2].cell.bottom-.5 if i%2
                       else item.canonical_position_px >= chain[i//2].cell.top-.5 for chain in chains)):
            return None
        registered.append((i, item.observation_id, span))
    # Even a held pair must admit the independently measured joint size.
    # A line that really conflicts cannot be reduced to a placement hint.
    lo = min(p.width_px.minimum for p in pair.evidence.pairs)
    hi = max(p.width_px.maximum for p in pair.evidence.pairs)
    spans = {i: span for i, _, span in registered}
    for i in range(0, 2*n, 2):
        if i in spans and i+1 in spans and (
                spans[i+1].maximum-spans[i].minimum < lo or spans[i+1].minimum-spans[i].maximum > hi):
            return None
    support = sum(observed[fit.role_bindings[i].observation_id].support_fraction for i in anchors)
    return InteriorMaterialHoldout(authority, first, role, band.observation_id, rim.observation_id,
        support, tuple(limits), original, inner, rim.position, tuple(anchors), tuple(registered), scan.grid_limits,
        tuple(terminals))


def measure_material_pair(fit, authority, divider, observations, bands, extent, *, baseline=None):
    """Require one light conflict inside one photo and a different, complete dark wall between photos."""
    conflicts = [f for f in authority.facts if f.state == EvidenceState.CONTRADICTED]
    if (authority.state != EvidenceState.CONTRADICTED or len(conflicts) != 1
            or len(conflicts[0].blocking_material_conflict_ids) != 1
            or divider is None or divider.connected_optical is None or divider.partition.unassigned):
        return None
    conflict = conflicts[0]
    if getattr(divider, 'interior_size', None) is not None and baseline is not None:
        return _interior_holdout(fit, authority, conflict, divider, observations, bands, extent, baseline)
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
        span, _ = _domains(_registered_direct_parent(edge, baseline), divider.roles, extent, divider.width_axis)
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
