"""Check a withheld short-strip hypothesis against an independent broad-template decision."""

from ...domain import EvidenceState
from .model import BoundaryRole, SPATIAL_SUPPORT_REGION_COUNT
from .template_adjacency_topology import AdjacencyContinuityKind
from .template_model import SequenceBindingUse
from .template_phase_model import PhaseCandidateProjectionOutcome, PhaseFitStatus, PhaseWinnerBasis


def _inside(interval, value):
    return interval.minimum <= value <= interval.maximum


def _same_ordinal_anchor(fit, projection, index, anchor, bands):
    binding = fit.role_bindings[index]
    return (binding is not None and binding.observation_id == anchor.observation_id
        and binding.evidence_group_id == anchor.evidence_group_id
        and binding.use == SequenceBindingUse.PHASE_ANCHOR
        and not set(bands).intersection(binding.correlated_binding_group_ids or (binding.binding_support_id,))
        and any(fact.role_index == index and fact.observation_id == binding.observation_id
                and fact.state == EvidenceState.SUPPORTED and fact.has_width_independent_coordinate_authority
                for fact in projection.input_direct_role_authority.facts))


def _agrees_at_terminal(scope, fit, direct, bands, divider, read, edges):
    reverse = read.plan.role == BoundaryRole.END
    direction = fit.template.direction
    index = len(fit.role_bindings)-1 if reverse == (direction > 0) else 0
    anchor = fit.role_bindings[index]
    part = divider.partition.compartments[-1 if reverse else 0]
    cells = tuple((box, identity) for ordinal, box, identity in divider.roles.verified_terminal_scenes
                  if ordinal == part.ordinal)
    if (len(cells) != SPATIAL_SUPPORT_REGION_COUNT or anchor is None
            or anchor.observation_id != read.plan.observation_id
            or not _same_ordinal_anchor(fit, direct, index, anchor, bands)):
        return False
    complete = False
    for member in scope.members:
        proposal = member.projected_fit
        projection = member.projection
        if projection is None:
            return False
        if not projection.eligible:
            if projection.outcome != PhaseCandidateProjectionOutcome.CALIBRATED_NOMINAL_GRID_CONFLICT:
                return False
            continue
        if (proposal is None or not member.holder_admitted or not member.phase_anchor_ceiling_satisfied
                or not member.input_residual_compatible or not member.projected_residual_compatible
                or not member.source_domain_admitted):
            return False
        raw = member.input_fit.role_bindings[index]
        projected = proposal.role_bindings[index]
        if (raw is None or projected is None or raw.observation_id != projected.observation_id
                or raw.evidence_group_id != projected.evidence_group_id):
            return False
        if projected.observation_id != anchor.observation_id:
            edge = edges.get(projected.observation_id)
            if (edge is None or divider.roles.scene_role_conflict(index, edge, (raw, projected),
                    cells, reverse, require_all=True) is None):
                return False
            continue
        lattice = fit.phase_lattice_fit
        if (not _same_ordinal_anchor(proposal, projection, index, anchor, bands)
                or lattice.integer_slot_offset != proposal.phase_lattice_fit.integer_slot_offset
                or not _inside(proposal.phase_lattice_fit.absolute_phase_interval_px, lattice.canonical_absolute_phase_px)
                or not _inside(proposal.pitch_fit.pitch_interval_px, lattice.canonical_period_px)
                or not _inside(proposal.pitch_fit.frame_width_px, fit.pitch_fit.canonical_frame_width_px)
                or any(binding is not None and (selected is None or binding.observation_id != selected.observation_id)
                       for selected, binding in zip(fit.role_bindings, proposal.role_bindings, strict=True))):
            return False
        complete |= proposal.binding_observation_ids == fit.binding_observation_ids
    return complete


def partition_order_agrees(scope, current, divider, observations):
    """Verify the original projected ledger, both physical walls and the independent anchor."""
    if (divider is None or not divider.terminal_scenes or len(divider.dividers) != 2
            or divider.partition.unassigned or scope.input_context is None
            or scope.bound_exceeded or not scope.projection_evaluated or not scope.members
            or scope.phase_authority_px is None or scope.template.count != 3
            or current.template.count != 3 or scope.template.direction != current.template.direction
            or current.phase_authority_px is not None or current.bound_exceeded or not current.projection_evaluated
            or current.source_domain is None or current.source_domain.native_ordinal_roles != divider.roles
            or len(current.members) != 1 or len(current.adjacency_relations) != 2):
        return False
    member, = current.members
    fit = member.projected_fit
    projection = member.projection
    if (fit is None or projection is None or not projection.eligible
            or not member.holder_admitted or not member.source_domain_admitted
            or not member.phase_anchor_ceiling_satisfied or not member.input_residual_compatible
            or not member.projected_residual_compatible or member.input_fit.role_bindings != fit.role_bindings
            or projection.input_direct_role_authority.state != EvidenceState.SUPPORTED
            or any(not fact.has_width_independent_coordinate_authority
                   for fact in projection.input_direct_role_authority.facts)
            or not _inside(scope.phase_authority_px, fit.phase_lattice_fit.canonical_absolute_phase_px)
            or not _inside(scope.template.pitch_px, fit.phase_lattice_fit.canonical_period_px)):
        return False
    direction = fit.template.direction
    bands = set(scope.input_context.separator_phase_support_ids)
    if (len(bands) != 2 or bands != {relation.separator_band_observation_id
                                    for relation in current.adjacency_relations}):
        return False
    for index, (relation, wall) in enumerate(zip(current.adjacency_relations, divider.dividers[::direction], strict=True)):
        pair = (relation.end_edge_observation_id, relation.next_start_edge_observation_id)
        if (pair != fit.binding_observation_ids[2 * index + 1:2 * index + 3]
                or pair[::direction] not in wall.original_face_pairs):
            return False
    edges = {item.observation_id: item for item in observations}
    return any(_agrees_at_terminal(scope, fit, projection, bands, divider, read, edges)
               for read in divider.terminal_scenes if read.confirmed)


def independent_partition_confirms_order(calibration, proposed, phase, divider, observations):
    """Keep the original broad model. Never restore withheld pitch or a dropped coordinate."""
    if (divider is None or not divider.terminal_scenes
            or not calibration.pitch_hypothesis_withheld or calibration.pitch_observation_ids
            or len(calibration.direct_separator_ids) != 2 or calibration.phase_hypothesis_px is None
            or proposed is None or proposed.status != PhaseFitStatus.AMBIGUOUS
            or len(proposed.competition_scopes) != 1
            or phase.status != PhaseFitStatus.RESOLVED or phase.winner_basis != PhaseWinnerBasis.ONLY_PHYSICAL_FIT
            or phase.best is None or phase.runner_up is not None or phase.template != calibration.template
            or phase.best_phase_candidate_authority_projection is None
            or not phase.best_phase_candidate_authority_projection.eligible
            or phase.direct_role_binding_authority is None
            or phase.direct_role_binding_authority.state != EvidenceState.SUPPORTED
            or any(not fact.has_width_independent_coordinate_authority
                   for fact in phase.direct_role_binding_authority.facts)
            or len(phase.adjacency_continuity_observations) != 2):
        return False
    scope, = proposed.competition_scopes
    current = next((item for item in phase.competition_scopes if item.scope_id == phase.current_competition_scope_id), None)
    if (current is None or scope.phase_authority_px != calibration.phase_hypothesis_px
            or scope.input_context is None
            or scope.input_context.separator_phase_support_ids != calibration.direct_separator_ids
            or not partition_order_agrees(scope, current, divider, observations)
            or current.members[0].projected_fit.role_bindings != phase.best.role_bindings):
        return False
    return all(link.state == EvidenceState.SUPPORTED and link.kind == AdjacencyContinuityKind.SEPARATOR_MATERIAL
               and link.separator_band_observation_ids == (relation.separator_band_observation_id,)
               and (link.end_observation_id, link.next_start_observation_id)
                   == (relation.end_edge_observation_id, relation.next_start_edge_observation_id)
               for link, relation in zip(phase.adjacency_continuity_observations, current.adjacency_relations, strict=True))
