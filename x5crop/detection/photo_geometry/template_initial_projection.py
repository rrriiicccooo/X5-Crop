"""Recheck a historical mapping once when independent registered strip measurements become available."""

from dataclasses import dataclass, replace

from ...domain import EvidenceState, FiniteInterval, ObservationId
from .native_paired_advance import ClosingAdvance
from .template_adjacency_coverage import unpaired_ordinals
from .template_model import (
    SequenceBindingUse, SeparatorRelation, SequenceFit, adjacency_relation_evidence_identity,
)
from .template_material_pair import InteriorMaterialHoldout, MaterialPairProtection
from .template_phase_membership import _validate_projection_for_fit, fixed_member_projection_preserves_bindings
from .template_phase_model import PhaseCandidateAuthorityProjection, PhaseCandidateProjectionBasis, PhaseCandidateProjectionOutcome
from .template_phase_projection import candidate_projection_work_bound, no_registered_anchor


def original_measurement_scope(scopes, current_id):
    """Identify the unique measured source before an empty adjacency refinement.

    A later, more constrained attempt remains in the ledger. Neither its
    anchor ceiling nor its relations can be attributed to an earlier solve.
    """
    current = next((s for s in scopes if s.scope_id == current_id), None)
    if (current is None or current.members or current.projection_evaluated or current.bound_exceeded
            or not current.adjacency_relations or not current.phase_anchor_authority_ceiling
            or current.input_context is None or current.phase_authority_px is not None
            or current.source_domain is None or current.source_domain.native_ordinal_roles is None):
        return None, 0
    data = current.input_context
    n = (len(data.sequence_measurement_query_ids) + len(data.contact_observation_ids)
         + len(data.overlap_observation_ids) + len(data.separator_phase_support_ids)
         + len(data.separator_center_source_ids))
    cost = 1024 + len(scopes)*(256 + 16*n + 64*current.template.count)
    if not data.sequence_measurement_query_ids or data.separator_phase_support_ids or data.separator_center_source_ids:
        return None, cost
    found = None
    for s in scopes:
        if (s.members and s.projection_evaluated and not s.bound_exceeded
                and s.phase_anchor_authority_ceiling is None and not s.adjacency_relations
                and s.template == current.template and s.holder_span_px == current.holder_span_px
                and s.phase_authority_px is None and s.input_context == data and s.source_domain == current.source_domain):
            if found is not None:
                return None, cost
            found = s
    return found, cost


def initial_mapping_allowed(scope, member, registered):
    """Only the later observation set is shared. No later placement or projection is an input."""
    return (member.projection is None and member.projected_fit is None
            and member.holder_admitted
            and member.source_domain_admitted is True and member.phase_anchor_ceiling_satisfied
            and same_registered_strip(scope, registered)
            and (member.input_residual_compatible or first_grid_available(member.input_fit, registered)))


def first_grid_available(fit, registered):
    """An unobserved frame requires a Grid solve absent from the early measurement context."""
    prior = registered.input_context.calibrated_nominal_grid_prior
    return (prior is not None and prior.state == EvidenceState.SUPPORTED
            and prior.template_id == fit.template.template_id and registered.phase_authority_px is None
            and not registered.adjacency_relations and not fit.adjacency_relations
            and fit.calibrated_nominal_grid_fit_state is None and fit.frame_width_inference is None
            and any(b is not None for b in fit.role_bindings)
            and all(b is None or b.use == SequenceBindingUse.PHASE_ANCHOR for b in fit.role_bindings)
            and any(fit.role_bindings[j:j+2] == (None, None) for j in range(0, len(fit.role_bindings), 2)))


def signed_strip_grid_work(scopes, band_count):
    # Index the registration once per check. Inspect the two sides of the
    # current wall and its immediate neighbour without rescanning all bands.
    return sum(32*(1 + len(scopes) + band_count + 3*scope.template.count)*len(scope.members)
               for scope in scopes if not scope.projection_evaluated)


def signed_strip_grid_candidate(fit, registered, divider, bands):
    """Schedule the first Grid solve on the original roles before local refinement."""
    if (registered is None or registered.source_domain is None or registered.input_context is None
            or divider.signed_strip_order is None or registered.source_domain.native_ordinal_roles != divider.roles
            or fit.template.direction != 1 or not first_grid_available(fit, registered)):
        return False
    strip = divider.connected_optical.paired_strip
    roles = fit.role_bindings
    if len(strip.band_ids)+1 != fit.template.count:
        return False
    by_id = {band.observation_id: band for band in bands}
    if len(by_id) != len(bands):
        return False
    for i, key in enumerate(strip.band_ids):
        band = by_id.get(key)
        if (band is None or band.native_gap_bound is None
                or band.native_gap_bound.source_id != divider.source_id):
            continue
        end, start = roles[2*i+1:2*i+3]
        if (end is not None and start is not None and band.left_edge_observation_id == end.observation_id
                and band.right_edge_observation_id == start.observation_id):
            return True
        # An entire interior exposure can also identify the original mapping.
        # Both faces must be the inward sides of consecutive registered walls.
        # This only schedules the original Grid solve, with no new anchors.
        if i+1 < len(strip.band_ids) and start is not None and start.observation_id == band.right_edge_observation_id:
            following = by_id.get(strip.band_ids[i+1])
            last = roles[2*i+3]
            if following is not None and last is not None and last.observation_id == following.left_edge_observation_id:
                return True
        if i and end is not None and end.observation_id == band.left_edge_observation_id:
            preceding = by_id.get(strip.band_ids[i-1])
            first = roles[2*i]
            if preceding is not None and first is not None and first.observation_id == preceding.right_edge_observation_id:
                return True
    return False


def same_registered_strip(scope, registered):
    if (registered is None or registered.scope_id == scope.scope_id or not registered.projection_evaluated
            or scope.projection_evaluated or scope.bound_exceeded or registered.bound_exceeded
            or scope.input_context is None or registered.input_context is None
            or scope.phase_anchor_authority_ceiling is not None or registered.phase_anchor_authority_ceiling is not None
            or scope.template != registered.template or scope.phase_authority_px != registered.phase_authority_px
            or scope.holder_span_px != registered.holder_span_px or scope.adjacency_relations != registered.adjacency_relations
            or registered.source_domain is None or registered.source_domain.native_ordinal_roles is None
            or scope.source_domain != replace(registered.source_domain, native_ordinal_roles=None)):
        return False
    data = registered.input_context
    return bool(data.sequence_measurement_query_ids and not data.separator_center_source_ids
                and not data.separator_phase_support_ids and scope.input_context == replace(data,
                    sequence_measurement_query_ids=(), calibrated_nominal_grid_prior=None,
                    contact_observation_ids=(), overlap_observation_ids=()))


def material_pair_candidate(scope, member, registered, *, interior=False):
    if (registered is None or not registered.projection_evaluated or registered.bound_exceeded
            or registered.phase_authority_px is not None or registered.adjacency_relations
            or registered.source_domain is None or registered.source_domain.native_ordinal_roles is None
            or registered.phase_anchor_authority_ceiling is not None or registered.input_context is None
            or not registered.input_context.sequence_measurement_query_ids
            or registered.input_context.separator_phase_support_ids or registered.input_context.separator_center_source_ids
            or member.input_residual_compatible != interior or not member.holder_admitted
            or member.source_domain_admitted is not True or not member.phase_anchor_ceiling_satisfied
            or member.input_fit.adjacency_relations or member.projected_fit is not None
            or member.input_fit.calibrated_nominal_grid_fit_state is not None):
        return False
    if scope.scope_id == registered.scope_id:
        return (member.projection is not None
            and member.projection.outcome == PhaseCandidateProjectionOutcome.DIRECT_ROLE_CONTRADICTION)
    return member.projection is None and same_registered_strip(scope, registered)


def registered_inputs_match(registered, phase_input):
    data = registered.input_context
    traces = registered.source_domain.native_ordinal_roles.compartments
    return (registered.source_domain == phase_input.source_domain and data.max_observations == phase_input.max_observations
            and registered.template == phase_input.template and data.scale_px_per_mm == phase_input.scale_px_per_mm
            and registered.phase_authority_px == phase_input.phase_authority_px and not phase_input.separator_center_source_ids
            and data.calibrated_nominal_grid_prior == phase_input.calibrated_nominal_grid_prior
            and data.sequence_measurement_query_ids == tuple(m.query.query_id for m in phase_input.sequence_measurement_sets)
            and data.contact_observation_ids == tuple(o.observation_id for o in phase_input.contact_edge_observations)
            and data.overlap_observation_ids == tuple(o.observation_id for o in phase_input.overlap_edge_pair_observations)
            and bool(traces) and all(len(m.query.trace_positions_px) == len(traces[0].original_trace_bounds)
                               for m in phase_input.sequence_measurement_sets))


def closing_grid_candidate(scope, member, advance):
    """Reconsider only the registered, full-rank mapping that actually met this conflict."""
    from .template_direct_role_authority import DirectRoleAuthorityBasis
    p = member.projection
    fit, data = member.input_fit, scope.input_context
    if (advance is None or p is None or p.outcome != PhaseCandidateProjectionOutcome.CALIBRATED_NOMINAL_GRID_CONFLICT
            or member.projected_fit is not None or not scope.projection_evaluated or scope.bound_exceeded
            or scope.source_domain is None or scope.source_domain.native_ordinal_roles is None
            or scope.phase_authority_px is not None or scope.phase_anchor_authority_ceiling is not None
            or scope.adjacency_relations or fit.adjacency_relations or fit.frame_width_inference is not None
            or fit.calibrated_nominal_grid_fit_state is not None or not member.input_residual_compatible
            or not member.holder_admitted or member.source_domain_admitted is not True
            or not member.phase_anchor_ceiling_satisfied or data is None or not data.sequence_measurement_query_ids
            or data.separator_phase_support_ids or data.separator_center_source_ids or data.overlap_observation_ids
            or not advance.matches(fit, (), before_projection=True)):
        return False
    authority = p.input_direct_role_authority
    anchors = tuple(f.role_index for f in authority.facts if f.state == EvidenceState.SUPPORTED
                    and DirectRoleAuthorityBasis.SOURCE_WIDE_EDGE in f.bases)
    return advance.admits_projection(p.retained_direct_constraint_rank, anchors)


def initial_projection_bounds(fit, registered, observations, bands, *, attempt=None, closing=None):
    """One authority and fit pass, every registered overlap and separator, and every coverage corridor."""
    data = registered.input_context
    queries = len(data.sequence_measurement_query_ids)
    traces = len(registered.source_domain.native_ordinal_roles.compartments[0].original_trace_bounds)
    roles = len(fit.role_bindings)
    rows = observations + bands + len(data.overlap_observation_ids) + len(data.contact_observation_ids)
    # One complete preparation of the registered traces, followed by one
    # coverage query per unpaired adjacency. Before solving reserve all gaps.
    passes = fit.template.count
    if attempt is not None and attempt.projected_fit is not None:
        passes = 1 + len(unpaired_ordinals(attempt.projected_fit))
    corridors = passes * (1+traces) * (1+queries)
    visits = 4096 + 8*roles*(rows+roles) + 32*corridors
    temporary = 16384 + 2048*roles + 1024*rows + 256*roles*(1+traces)*(1+queries)
    if closing is not None or attempt is not None and attempt.closing_advance is not None:
        visits += 1024+128*roles+8*roles*(roles+8)
        temporary += 4096+256*roles
    # Reserve the entire pass up front. Settle just the authority pass if no
    # registered coordinate survived and no relation or solve was attempted.
    if attempt is not None and attempt.protected_pair is None:
        authority = attempt.projection.input_direct_role_authority
        if no_registered_anchor(fit, authority) == attempt.projection:
            if attempt.direct_fit_count or attempt.grid_solve_count or attempt.projected_fit is not None:
                raise ValueError("unanchored projection has a fit or a solve")
            return 4096 + 8*(roles*roles + len(authority.facts)*rows), temporary
    return visits + candidate_projection_work_bound(fit, observations, bands), temporary


def initial_projection_retained_bytes(roles):
    return 8192 + 3072*roles


@dataclass(frozen=True, slots=True)
class StripeAnchorCheck:
    """Recheck a single original anchor against two adjacent, fully registered photo widths."""

    edge_ids: tuple[ObservationId, ...]
    positions: tuple[FiniteInterval, ...]
    face_id: ObservationId

    def matches(self, scope, member, registered):
        projection = member.projection
        context = scope.input_context
        original, projected = member.input_fit, member.projected_fit
        if (registered is not scope or not scope.projection_evaluated or scope.bound_exceeded
                or scope.phase_authority_px is not None or scope.phase_anchor_authority_ceiling is not None
                or scope.adjacency_relations or scope.source_domain is None or scope.source_domain.native_ordinal_roles is None
                or context is None or not context.sequence_measurement_query_ids
                or context.separator_phase_support_ids or context.separator_center_source_ids
                or not member.input_residual_compatible or not member.projected_residual_compatible
                or not member.holder_admitted or member.source_domain_admitted is not True
                or not member.phase_anchor_ceiling_satisfied or projected is None or projection is None
                or not projection.eligible or projection.basis != PhaseCandidateProjectionBasis.DIRECT_RANK_THREE
                or any(f.adjacency_relations or f.frame_width_inference is not None
                       or f.calibrated_nominal_grid_fit_state is not None for f in (original, projected))
                or original.template.count < 3 or len(self.edge_ids) != 4 or len(set(self.edge_ids)) != 4
                or len(self.positions) != 4 or not self.face_id
                or any(a.maximum >= b.minimum for a, b in zip(self.positions, self.positions[1:]))):
            return False
        direction = original.template.direction
        role = 3 if direction > 0 else len(original.role_bindings)-4
        before = original.role_bindings
        after = projected.role_bindings
        facts = projection.input_direct_role_authority
        end = self.positions[1]
        return (all(b is None or b.use == SequenceBindingUse.PHASE_ANCHOR for b in before)
            and tuple(None if b is None else b.observation_id for b in before[::direction][:4])
                == (self.edge_ids[0], None, *self.edge_ids[2:])
            and after == before[:role] + (None,) + before[role+1:]
            and facts.state == EvidenceState.UNAVAILABLE and facts.unsupported_role_indices == (role,)
            and tuple((b.role_index, b.observation_id) for b in projection.projected_out_bindings)
                == ((role, self.edge_ids[-1]),)
            and all(f.model_full_role_intervals_px[::direction][1].minimum <= end.minimum
                    and end.maximum <= f.model_full_role_intervals_px[::direction][1].maximum
                    for f in (original, projected)))

    def check_projection(self, member, attempt):
        from .template_direct_role_authority import DirectRoleAuthorityBasis

        authority = attempt.projection.input_direct_role_authority
        old = member.projection.input_direct_role_authority
        role, = old.unsupported_role_indices
        if (attempt.projection.basis != PhaseCandidateProjectionBasis.DIRECT_BINDINGS
                or attempt.projected_fit != member.input_fit or authority.state != EvidenceState.SUPPORTED
                or len(old.facts) != len(authority.facts)):
            return False
        return all(a == b if a.role_index != role else
            b == replace(a, state=EvidenceState.SUPPORTED, bases=(DirectRoleAuthorityBasis.NATIVE_COMPARTMENT_FACE,),
                         supporting_native_compartment_face_ids=(self.face_id,))
            for a, b in zip(old.facts, authority.facts, strict=True))


def measured_stripe_anchor(scope, member, divider):
    if (divider is None or not divider.stripe_width_ready or member.projection is None
            or scope.source_domain is None or scope.source_domain.native_ordinal_roles != divider.roles
            or (member.input_fit.template.direction, member.input_fit.template.count)
                != (divider.direction, len(divider.roles.compartments))):
        return None
    measurement = divider.connected_optical.stripe_width
    role = 3 if divider.direction > 0 else len(member.input_fit.role_bindings)-4
    ids = divider.material_face_role_ids.get((role, measurement.edge_ids[-1]), ())
    if len(ids) != 1:
        return None
    check = StripeAnchorCheck(measurement.edge_ids, measurement.positions, ids[0])
    return check if check.matches(scope, member, scope) else None


@dataclass(frozen=True, slots=True)
class RegisteredStripGrid:
    """Only source measurements are shared. A later solution is not a position prior."""

    front_ids: tuple[ObservationId, ...]
    fronts: tuple[FiniteInterval, ...]
    wall_pairs: tuple[tuple[int, ObservationId, ObservationId], ...]
    limits: tuple[FiniteInterval, ...]

    def matches(self, scope, member, registered):
        fit = member.input_fit
        if (registered is None or registered.scope_id == scope.scope_id
                or not registered.projection_evaluated or registered.bound_exceeded or scope.bound_exceeded
                or scope.input_context is None or registered.input_context is None
                or registered.phase_authority_px is not None or scope.phase_authority_px is not None
                or scope.phase_anchor_authority_ceiling is not None or scope.adjacency_relations
                or registered.template != scope.template or scope.template != fit.template
                or scope.holder_span_px != registered.holder_span_px or registered.source_domain is None
                or registered.source_domain.native_ordinal_roles is None
                or scope.source_domain != replace(registered.source_domain, native_ordinal_roles=None)
                or not member.holder_admitted or member.source_domain_admitted is not True
                or not member.phase_anchor_ceiling_satisfied or not member.input_residual_compatible
                or member.projected_fit is not None or fit.adjacency_relations
                or fit.frame_width_inference is not None or fit.calibrated_nominal_grid_fit_state is not None
                or fit.template.count != len(self.limits) or fit.template.count < 3 or fit.template.direction != 1):
            return False
        data = registered.input_context
        if (not data.sequence_measurement_query_ids or data.separator_phase_support_ids
                or data.separator_center_source_ids or data.calibrated_nominal_grid_prior is None
                or data.calibrated_nominal_grid_prior.state != EvidenceState.SUPPORTED):
            return False
        old = member.projection
        if old is None:
            if (scope.projection_evaluated or scope.input_context != replace(data,
                    sequence_measurement_query_ids=(), calibrated_nominal_grid_prior=None,
                    contact_observation_ids=(), overlap_observation_ids=())):
                return False
        elif (not scope.projection_evaluated or scope.input_context != data
                or old.outcome != PhaseCandidateProjectionOutcome.DIRECT_LATTICE_CONFLICT
                or old.input_direct_role_authority.state != EvidenceState.UNAVAILABLE
                or old.retained_direct_constraint_rank != 3 or not old.projected_out_bindings):
            return False
        roles = fit.role_bindings
        if (len(self.fronts) != 4 or len(self.front_ids) != 4 or len(set(self.front_ids)) != 4
                or not self.wall_pairs or roles[1] is None or roles[-2] is None
                or any(a.maximum >= b.minimum for series in (self.limits, self.fronts)
                       for a, b in zip(series, series[1:]))
                or any(b is not None and (b.use != SequenceBindingUse.PHASE_ANCHOR
                       or not self.limits[i//2].minimum <= b.full_position_interval_px.minimum
                       <= b.full_position_interval_px.maximum <= self.limits[i//2].maximum)
                       for i, b in enumerate(roles))):
            return False
        for b, face in zip((*roles[:2], *roles[-2:]), self.fronts, strict=True):
            if b is not None and (b.full_position_interval_px.minimum > face.maximum
                    or b.full_position_interval_px.maximum < face.minimum):
                return False
        return self.wall_pairs == tuple((i, a.observation_id, b.observation_id)
            for i, (a, b) in enumerate(zip(roles[1:-1:2], roles[2::2], strict=True), 1)
            if a is not None and b is not None)

    def check_projection(self, member, attempt):
        after = attempt.projected_fit
        grid = after.calibrated_nominal_grid_fit_state
        authority = attempt.projection.input_direct_role_authority
        if (grid is None or grid.optical_compartment_limits != self.limits
                or attempt.projection.basis != PhaseCandidateProjectionBasis.CALIBRATED_NOMINAL_GRID
                or member.projection is not None and authority != member.projection.input_direct_role_authority):
            return False
        return self.matches_relations(after.adjacency_relations)

    def matches_relations(self, relations):
        return self.wall_pairs == tuple((r.relation_ordinal, r.end_edge_observation_id, r.next_start_edge_observation_id)
            for r in relations if isinstance(r, SeparatorRelation) and r.is_measured
            and r.signed_gap_interval_px.minimum > 0)


@dataclass(frozen=True)
class PhaseMemberInitialProjection:
    scope_id: str
    record_ordinal: int
    registered_scope_id: str
    projection: PhaseCandidateAuthorityProjection
    projected_fit: SequenceFit | None
    direct_fit_count: int
    grid_solve_count: int
    grid_success_count: int
    protected_pair: MaterialPairProtection | InteriorMaterialHoldout | None = None
    stripe_anchor: StripeAnchorCheck | None = None
    registered_strip_grid: RegisteredStripGrid | None = None
    closing_advance: ClosingAdvance | None = None

    def __post_init__(self):
        counts = self.direct_fit_count, self.grid_solve_count, self.grid_success_count
        expected = {PhaseCandidateProjectionBasis.DIRECT_BINDINGS: (0, 0, 0),
                    PhaseCandidateProjectionBasis.CALIBRATED_NOMINAL_GRID: (0, 1, 1)}
        if (not self.scope_id or not self.registered_scope_id
                or self.registered_scope_id == self.scope_id and self.protected_pair is None
                    and self.stripe_anchor is None and self.closing_advance is None
                or sum(x is not None for x in (self.stripe_anchor, self.protected_pair,
                    self.registered_strip_grid, self.closing_advance)) > 1
                or type(self.record_ordinal) is not int or self.record_ordinal < 0
                or any(type(n) is not int or n not in (0, 1) for n in counts)
                or self.direct_fit_count + self.grid_solve_count > 1 or self.grid_success_count > self.grid_solve_count
                or self.projection.eligible != (self.projected_fit is not None)
                or self.projection.eligible and counts != expected.get(self.projection.basis, (1, 0, 0))):
            raise ValueError("initial projection lost its historical member, outcome or solve counts")

    def validate_member(self, scope, member, registered):
        pair = self.protected_pair
        valid = initial_mapping_allowed if pair is None else material_pair_candidate
        if isinstance(pair, InteriorMaterialHoldout):
            from functools import partial
            valid = partial(material_pair_candidate, interior=True)
        if self.stripe_anchor is not None:
            valid = self.stripe_anchor.matches
        if self.registered_strip_grid is not None:
            valid = self.registered_strip_grid.matches
        if self.closing_advance is not None:
            def valid(scope, member, registered):
                return (scope is registered and closing_grid_candidate(scope, member, self.closing_advance)
                        and self.projection.input_direct_role_authority == member.projection.input_direct_role_authority)
        if (not valid(scope, member, registered)
                or (self.scope_id, self.record_ordinal, self.registered_scope_id)
                   != (scope.scope_id, member.record_ordinal, registered.scope_id)):
            raise ValueError("initial projection changed its member or observation source")
        before, after = member.input_fit, self.projected_fit
        if pair is not None:
            if (not 1 < pair.first_ordinal < before.template.count-1
                    or member.projection is not None
                    and member.projection.input_direct_role_authority != pair.original_authority
                    or tuple((f.role_index, f.observation_id) for f in pair.original_authority.facts)
                    != tuple((i, b.observation_id) for i, b in enumerate(before.role_bindings) if b is not None)):
                raise ValueError("material dispute changed the original authority, slot or binding")
            before = pair.seed(before)
        _validate_projection_for_fit(before, after, self.projection)
        if after is None:
            return
        if self.stripe_anchor is not None and not self.stripe_anchor.check_projection(member, self):
            raise ValueError("stripe projection changed more than its one original face")
        if self.registered_strip_grid is not None and not self.registered_strip_grid.check_projection(member, self):
            raise ValueError("registered Grid lost an original role, measured divider or strip limit")
        if self.closing_advance is not None and (self.grid_success_count != 1
                or after.calibrated_nominal_grid_fit_state is None
                or after.calibrated_nominal_grid_fit_state.paired_advance != self.closing_advance):
            raise ValueError("closing Grid changed its original paired advances")
        if not member.input_residual_compatible and pair is None:
            from .template_phase_candidate_model import _phase_residual_compatible
            if (self.projection.basis != PhaseCandidateProjectionBasis.CALIBRATED_NOMINAL_GRID
                    or self.grid_success_count != 1 or not _phase_residual_compatible(after)):
                raise ValueError("unmeasured historical roles require a new residual-compatible Grid solve")
        required = {adjacency_relation_evidence_identity(item) for item in before.adjacency_relations
                    if not isinstance(item, SeparatorRelation) or item.is_measured}
        if (not fixed_member_projection_preserves_bindings(before, after, self.projection)
                or not required.issubset(adjacency_relation_evidence_identity(item) for item in after.adjacency_relations)):
            raise ValueError("initial projection changed original anchors or an existing measured relation")
