"""Compare a complete sequence of measured photo edges with a missed terminal scene."""

from dataclasses import dataclass, replace

from ...domain import Box, ObservationId
from .model import BoundaryAxis, SPATIAL_SUPPORT_REGION_COUNT
from .template_measurement_plan_model import MAXIMUM_PEAK_TEMPORARY_FIXED_ALLOWANCE_BYTES, MAX_WORK_UNITS
from .template_model import SeparatorRelation
from .template_source_domain import source_clipped_terminal_roles


@dataclass(frozen=True, slots=True)
class TerminalSequenceReview:
    scope_id: str
    original_records: tuple[int, int]
    proposed_record: int
    trace_span: tuple[int, int]
    scene_parents: tuple[ObservationId, ...]

    def __post_init__(self):
        indices = (*self.original_records, self.proposed_record)
        if (not self.scope_id or len(indices) != 3 or len(set(indices)) != 3
                or any(type(i) is not int or i < 0 for i in indices)
                or not 0 <= self.trace_span[0] < self.trace_span[1]
                or not self.scene_parents or len(set(self.scene_parents)) != len(self.scene_parents)):
            raise ValueError("terminal sequence needs distinct original records and measured scenes")


def sequence_review_cost(scope, observation_count):
    if scope is None or scope.bound_exceeded or not scope.projection_evaluated or scope.template.count < 2:
        return 0, 0
    domain = scope.source_domain
    if (domain is None or domain.terminal_stock_protections or domain.interior_start_boundaries
            or domain.native_ordinal_roles is not None or domain.terminal_padding or domain.complete_aperture_roles
            or domain.sampling_authority_box != Box(0, 0, domain.source_extent.width, domain.source_extent.height)):
        return 0, 0
    n = scope.template.count
    visits = 4096 + (256 + 512 * n) * len(scope.members) + (64 + 32 * n) * observation_count
    peak = 16384 + 4096 * n
    if visits > MAX_WORK_UNITS or peak > MAXIMUM_PEAK_TEMPORARY_FIXED_ALLOWANCE_BYTES:
        return 0, 0
    return visits, peak


def _orient(interval, sign):
    return (interval.minimum, interval.maximum) if sign > 0 else (-interval.maximum, -interval.minimum)


def _anchor_sequence(member, domain, *, constrained_scan=False):
    from .template_phase_model import PhaseCandidateProjectionOutcome
    from .template_source_clipped import _intrinsic_phase_roles

    fit = member.projected_fit
    if (fit is None or member.holder_admitted or member.padded_terminal_admission is not None
            or not member.input_residual_compatible or not member.projected_residual_compatible
            or not member.source_domain_admitted or not member.phase_anchor_ceiling_satisfied
            or member.projection is None or not member.projection.eligible
            or not (member.projection.outcome == PhaseCandidateProjectionOutcome.DIRECT_SEPARATOR_REFIT
                    or constrained_scan and member.projection.outcome == PhaseCandidateProjectionOutcome.UNCHANGED
                    and member.input_fit == fit)
            or member.projection.projected_out_bindings or len(member.source_terminal_role_indices) != 1
            or source_clipped_terminal_roles(fit, domain) != member.source_terminal_role_indices
            or not any(r.is_measured for r in fit.adjacency_relations if isinstance(r, SeparatorRelation))
            or any(not isinstance(r, SeparatorRelation)
                   for f in (member.input_fit, fit) for r in f.adjacency_relations)):
        return None
    terminal, = member.source_terminal_role_indices
    last = len(fit.role_bindings) - 1
    if terminal not in (0, last) or any(f.role_bindings[terminal] for f in (member.input_fit, fit)):
        return None
    sign = fit.template.direction if terminal == last else -fit.template.direction
    indices = range(0, last, 2) if terminal == last else range(last, 0, -2)
    intrinsic = frozenset(_intrinsic_phase_roles(fit, member.projection))
    if not intrinsic.issuperset(indices):
        return None
    seen = set()
    for i in indices:
        binding = fit.role_bindings[i]
        groups = {binding.evidence_group_id, binding.binding_support_id, *binding.correlated_binding_group_ids}
        if not seen.isdisjoint(groups):
            return None
        seen.update(groups)
    anchors = tuple(_orient(fit.role_bindings[i].full_position_interval_px, sign) for i in indices)
    width, pitch = fit.template.frame_width_px, fit.template.pitch_px
    for (a, b), (c, d) in zip(anchors, anchors[1:]):
        if c - b <= width.maximum or c - b > pitch.maximum or d - a < pitch.minimum:
            return None
    extent = domain.source_extent
    length = extent.width if domain.width_axis == BoundaryAxis.X else extent.height
    source_end = length - .5 if sign > 0 else .5
    if anchors[-1][0] + width.minimum <= source_end:
        return None
    return terminal, sign, anchors


def _scene_parents(scope, originals, sequence, traces, occupancy):
    terminal, sign, anchors = sequence
    # Work from the complete old terminal domains, including their uncertainty.
    # The positive texture proof must be outside both, even with another gap.
    missed = max(_orient(fit.model_full_role_intervals_px[terminal], sign)[1] for fit in originals)
    gap = scope.template.gap_prior_px.maximum
    width = scope.template.frame_width_px.minimum
    if missed >= anchors[-1][0] + width:
        return ()
    regions = SPATIAL_SUPPORT_REGION_COUNT
    low, high = traces
    if low >= high or occupancy.lane_id != scope.source_domain.lane_id:
        return ()
    parents = [None] * (regions * len(anchors))
    for observation in occupancy.observations:
        box = observation.source_box
        if scope.source_domain.width_axis == BoundaryAxis.X:
            a, b, first, past = box.top, box.bottom, box.left, box.right
        else:
            a, b, first, past = box.left, box.right, box.top, box.bottom
        if not low <= a < b <= high:
            continue
        if sign < 0:
            first, past = 1 - past, 1 - first
        if past - .5 <= anchors[0][0] - gap:
            return ()
        region = regions * (a - low) // (high - low)
        if regions * (b - low) > (region + 1) * (high - low):
            continue
        for ordinal, (start, end) in enumerate(anchors):
            # A whole two-dimensional component inside the guaranteed
            # interior. Never treat a lack of texture as a blank exposure.
            bound = max(end, missed + gap) if ordinal == len(anchors) - 1 else end
            if bound <= first - .5 and past - .5 <= start + width:
                index = regions * ordinal + region
                if parents[index] is None:
                    parents[index] = observation.observation_id
                break
    if None in parents or len(set(parents)) != len(parents):
        return ()
    return tuple(parents)


def terminal_sequence_review(scope, original_records, traces, occupancy):
    if not sequence_review_cost(scope, len(occupancy.observations))[0]:
        return None
    if (len(original_records) != 2 or len(set(original_records)) != 2
            or any(not 0 <= i < len(scope.members) for i in original_records)
            or any(not scope.members[i].holder_admitted for i in original_records)):
        return None
    originals = tuple(scope.members[i].projected_fit for i in original_records)
    if None in originals:
        return None
    chosen = sequence = None
    for member in scope.members:
        candidate = _anchor_sequence(member, scope.source_domain)
        if candidate is None:
            continue
        if chosen is None:
            chosen, sequence = member, candidate
        elif member.projected_fit != chosen.projected_fit:
            return None
    if chosen is None:
        return None
    # Both original layouts must carry the same physical separator, on
    # the same sides, exactly one slot away. Neither loses its ledger entry.
    shift = 2 if sequence[0] else -2

    def shifted_pair(relation):
        index = 2 * relation.relation_ordinal - 1 + shift
        if not 0 <= index < len(chosen.projected_fit.role_bindings) - 1:
            return False
        ids = (relation.end_edge_observation_id, relation.next_start_edge_observation_id)
        return all(tuple(b.observation_id if b else None for b in old.role_bindings[index:index+2]) == ids
                   for old in originals)

    if not any(r.is_measured and shifted_pair(r) for r in chosen.projected_fit.adjacency_relations):
        return None
    parents = _scene_parents(scope, originals, sequence, traces, occupancy)
    if not parents:
        return None
    return TerminalSequenceReview(scope.scope_id, original_records, chosen.record_ordinal, traces, parents)


def prefer_terminal_sequence(result, measurements, occupancy, observations):
    from .template_contact_gap_review import competing_contacts, prefer_contact_gap
    from .template_phase_model import PhaseFailureKind, PhaseFitStatus, PhaseRetainedProposalBasis

    if (occupancy is None or result.status != PhaseFitStatus.AMBIGUOUS
            or result.failure_kind != PhaseFailureKind.ADJACENCY_TOPOLOGY_AMBIGUOUS
            or result.retained_proposal_basis is not None or result.best is None or result.runner_up is None
            or not measurements or result.current_competition_scope_id is None):
        return result
    scope = next(s for s in result.competition_scopes if s.scope_id == result.current_competition_scope_id)
    # An unavailable refit cannot participate in the two projected terminal
    # sequences below. Spend this pass on its original registered faces only.
    if competing_contacts(result.best, result.runner_up, result.runner_phase_candidate_authority_projection):
        return prefer_contact_gap(result, scope, observations, measurements)
    work, peak = sequence_review_cost(scope, len(occupancy.observations))
    if not work:
        return result
    receipt = replace(result.receipt, terminal_review_work_bound=work,
                      peak_temporary_bytes=result.receipt.peak_temporary_bytes + peak)
    old = tuple(next((m.record_ordinal for m in scope.members
                      if m.projected_fit == fit and m.projection == projection), -1)
                for fit, projection in ((result.best, result.best_phase_candidate_authority_projection),
                    (result.runner_up, result.runner_phase_candidate_authority_projection)))
    lattice = measurements[0].query.trace_positions_px
    if len(lattice) < 2 or any(not m.coverage.complete or m.query.trace_positions_px != lattice for m in measurements):
        return replace(result, receipt=receipt)
    proof = terminal_sequence_review(scope, old, (lattice[0], lattice[-1]), occupancy)
    if proof is None:
        return replace(result, receipt=receipt)
    member = scope.members[proof.proposed_record]
    return replace(result, best=member.projected_fit, runner_up=result.best,
        best_phase_candidate_authority_projection=member.projection,
        runner_phase_candidate_authority_projection=result.best_phase_candidate_authority_projection,
        receipt=replace(receipt, inferred_role_count=len(member.projected_fit.unbound_role_indices)),
        retained_proposal_basis=PhaseRetainedProposalBasis.DIRECT_SEPARATOR_AT_CLIPPED_TERMINAL,
        terminal_sequence_review=proof)
