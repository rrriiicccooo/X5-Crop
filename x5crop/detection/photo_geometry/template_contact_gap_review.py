"""Order existing Review fits when two different shared edges have visible gaps."""

from dataclasses import dataclass, replace

from ...domain import FiniteInterval, ObservationId
from .model import (
    BoundaryRole, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC, SPATIAL_SUPPORT_REGION_COUNT,
    spatial_support_region_index,
)
from .template_measurement_plan_model import MAXIMUM_PEAK_TEMPORARY_FIXED_ALLOWANCE_BYTES, MAX_WORK_UNITS
from .template_model import ContactRelation, SeparatorRelation, SequenceBindingUse
from .template_terminal_review import _along, _shared_width


@dataclass(frozen=True, slots=True)
class GapTracePair:
    trace_px: int
    end_id: ObservationId
    start_id: ObservationId

    def __post_init__(self):
        if (type(self.trace_px) is not int or self.trace_px < 0 or self.end_id == self.start_id
                or not isinstance(self.end_id, ObservationId) or not isinstance(self.start_id, ObservationId)):
            raise ValueError("gap Review requires two distinct original transitions")


@dataclass(frozen=True, slots=True)
class ContactGapReview:
    scope_id: str
    original_records: tuple[int, int]
    proposed_record: int
    feasible_width_px: FiniteInterval
    first_pairs: tuple[GapTracePair, ...]
    second_pairs: tuple[GapTracePair, ...]

    def __post_init__(self):
        indices = (*self.original_records, self.proposed_record)
        if (not self.scope_id or len(indices) != 3 or len(set(indices)) != 3
                or any(type(i) is not int or i < 0 for i in indices)
                or not isinstance(self.feasible_width_px, FiniteInterval) or self.feasible_width_px.minimum <= 0):
            raise ValueError("gap Review needs distinct producer records and a feasible width")
        seen = set()
        for pairs in (self.first_pairs, self.second_pairs):
            if (not isinstance(pairs, tuple) or len(pairs) < SPATIAL_SUPPORT_REGION_COUNT
                    or not all(isinstance(p, GapTracePair) for p in pairs)
                    or tuple(sorted({p.trace_px for p in pairs})) != tuple(p.trace_px for p in pairs)):
                raise ValueError("gap Review lost ordered same-trace pairs")
            for pair in pairs:
                if pair.start_id in seen or pair.end_id in seen:
                    raise ValueError("gap Review reused a transition")
                seen.update((pair.start_id, pair.end_id))


def _contact(fit):
    if fit is None:
        return None
    contacts = [r for r in fit.adjacency_relations if isinstance(r, ContactRelation)]
    if len(contacts) != 1 or any(not isinstance(r, (ContactRelation, SeparatorRelation))
                                 for r in fit.adjacency_relations):
        return None
    return contacts[0]


def competing_contacts(best, runner, runner_projection):
    from .template_phase_model import PhaseCandidateProjectionOutcome

    if runner_projection is None or runner_projection.outcome != PhaseCandidateProjectionOutcome.REFIT_UNAVAILABLE:
        return False
    first, second = _contact(best), _contact(runner)
    return (first is not None and second is not None and first.relation_ordinal != second.relation_ordinal
            and first.shared_edge_observation_id != second.shared_edge_observation_id)


def _anchors(fit):
    return tuple(b.observation_id if b and b.use == SequenceBindingUse.PHASE_ANCHOR else None
                 for b in fit.role_bindings)


def _claim(fit):
    # Projecting W can narrow delta without changing the shared physical edge.
    r = _contact(fit)
    return None if r is None else (r.relation_ordinal, r.contact_observation_id, r.physical_edge_id,
                                    r.shared_edge_observation_id, r.supporting_observation_ids)


def _grid_member(scope, original_records):
    from .template_phase_model import PhaseCandidateProjectionOutcome

    if len(set(original_records)) != 2 or any(not 0 <= i < len(scope.members) for i in original_records):
        return None
    first, second = (scope.members[i] for i in original_records)
    if (not first.holder_admitted or not second.holder_admitted or second.projected_fit is not None
            or not first.source_domain_admitted or not second.source_domain_admitted
            or not competing_contacts(first.projected_fit, second.input_fit, second.projection)):
        return None
    # The second layout already contains both faces of the first gap.
    # Remove only the duplicated END claim to find its exact saved sibling.
    a = 2 * _contact(first.projected_fit).relation_ordinal
    b = 2 * _contact(second.input_fit).relation_ordinal
    ids = list(second.input_fit.binding_observation_ids)
    if (ids[b - 1] != ids[b] or ids[b] != _contact(second.input_fit).shared_edge_observation_id
            or ids[a - 1] is None
            or ids[a] is None or ids[a - 1] == ids[a]):
        return None
    ids[b - 1] = None
    matches = []
    for m in scope.members:
        fit = m.projected_fit
        if (fit is None or not m.holder_admitted or not m.source_domain_admitted
                or not m.input_residual_compatible or not m.projected_residual_compatible
                or not m.phase_anchor_ceiling_satisfied or m.source_terminal_role_indices
                or m.projection is None or not m.projection.eligible
                or m.projection.outcome != PhaseCandidateProjectionOutcome.CALIBRATED_NOMINAL_GRID
                or fit.calibrated_nominal_grid_fit_state is None
                or m.input_fit.binding_observation_ids != tuple(ids)):
            continue
        if (any(not isinstance(r, SeparatorRelation) for r in fit.adjacency_relations)
                or {r.relation_ordinal for r in fit.adjacency_relations if r.is_measured}
                   != set(range(1, scope.template.count)) - {a // 2, b // 2}
                or not any(r.is_measured for r in fit.adjacency_relations)):
            continue
        matches.append(m)
    return matches[0] if len(matches) == 1 else None


def matches_gap_review(scope, proof, best, runner):
    if (scope is None or proof.scope_id != scope.scope_id or best is None or runner is None
            or proof.proposed_record >= len(scope.members)):
        return False
    chosen = _grid_member(scope, proof.original_records)
    original = scope.members[proof.original_records[0]].projected_fit if chosen is not None else None
    return (chosen is not None and chosen.record_ordinal == proof.proposed_record
            and best.binding_observation_ids == chosen.projected_fit.binding_observation_ids
            and _anchors(runner) == _anchors(original) and _claim(runner) == _claim(original))


def _strong(t, sign):
    return (t.polarity == sign and t.gradient_z >= SPEC.gradient_z_minimum
            and t.tone_z >= SPEC.tone_or_texture_z_minimum
            and (t.right_tone_mean - t.left_tone_mean) * sign > 0)


def _pair_allowed(end, start, sign, max_gap):
    # Both complete physical intervals must leave real space on this ray.
    if sign > 0:
        left, right = end, start
    else:
        left, right = start, end
    return (left.physical_position_interval_px.maximum < right.physical_position_interval_px.minimum
            and 0 < right.canonical_coordinate_px - left.canonical_coordinate_px <= max_gap
            and max(left.right_tone_mean, right.left_tone_mean) < min(left.left_tone_mean, right.right_tone_mean))


def _pairs(measurements, start, end, corridor, sign, max_gap):
    traces = measurements[0].query.trace_positions_px
    wanted = set(start.transition_ids)
    closing = set(end.transition_ids) if end is not None else None
    starts = {}
    for m in measurements:
        for t in m.transitions:
            if t.transition_id in wanted and _strong(t, sign):
                if t.trace_coordinate_px in starts:
                    return ()
                starts[t.trace_coordinate_px] = t
    pairs = {}
    for m in measurements:
        for t in m.transitions:
            if closing is not None:
                if t.transition_id not in closing:
                    continue
            elif not corridor[0] <= sign * t.canonical_coordinate_px <= corridor[1]:
                continue
            other = starts.get(t.trace_coordinate_px)
            if (other is None or t.query_id != other.query_id or not _strong(t, -sign)
                    or not _pair_allowed(t, other, sign, max_gap)):
                continue
            ray = t.trace_coordinate_px
            # Multiple plausible exits on a ray give it no vote.
            pairs[ray] = None if ray in pairs else GapTracePair(ray, t.transition_id, other.transition_id)
    result = tuple(pairs[x] for x in traces if pairs.get(x) is not None)
    if len(result) * 2 <= len(traces):
        return ()
    regions = [spatial_support_region_index(traces, p.trace_px) for p in result]
    if min(regions.count(i) for i in (0, SPATIAL_SUPPORT_REGION_COUNT - 1)) < 2:
        return ()
    return result


def contact_gap_review(scope, best, runner, observations, measurements):
    """Use original signed peaks as corroboration, never as new coordinates."""
    n = scope.template.count
    rays = len(measurements[0].query.trace_positions_px) if measurements else 0
    peaks = sum(len(m.transitions) for m in measurements)
    work = (8192 + (128 + 128 * n) * len(scope.members) + 64 * len(observations)
            + 64 * peaks + 256 * rays * (n + rays + len(measurements)))
    peak = 65536 + 512 * (len(observations) + len(scope.members) + n) + 4096 * rays
    if (not rays or scope.bound_exceeded or not scope.projection_evaluated or scope.source_domain is None
            or work > MAX_WORK_UNITS or peak > MAXIMUM_PEAK_TEMPORARY_FIXED_ALLOWANCE_BYTES):
        return None, 0, 0
    missing = None, work, peak
    traces = measurements[0].query.trace_positions_px
    if any(not m.coverage.complete or m.query.trace_positions_px != traces
           or m.query.lane_id != scope.source_domain.lane_id for m in measurements):
        return missing
    prior = []
    for fit, projected in ((best, True), (runner, False)):
        ids = _anchors(fit)
        records = [m.record_ordinal for m in scope.members
                   if (original := m.projected_fit if projected else m.input_fit) is not None
                   and _anchors(original) == ids and _claim(original) == _claim(fit)]
        if len(records) != 1:
            return missing
        prior.append(records[0])
    member = _grid_member(scope, tuple(prior))
    if member is None:
        return missing
    a, b = 2 * _contact(best).relation_ordinal, 2 * _contact(runner).relation_ordinal
    ordered = list(member.input_fit.binding_observation_ids)
    shared = _contact(best).shared_edge_observation_id
    if (best.binding_observation_ids[a - 1:a + 1] != (shared, shared)
            or shared not in member.input_fit.role_bindings[a].correlated_binding_group_ids and ordered[a] != shared):
        return missing
    ordered[a] = shared
    edges = {e.observation_id: e for e in observations}
    if (any(x not in edges for x in ordered if x is not None)
            or any(x is not None and x != y for i, (x, y) in enumerate(zip(_anchors(best), ordered))
                   if i != a - 1) or ordered[b - 2] is None):
        return missing
    roles = [edges.get(x) for x in ordered]
    sign = scope.template.direction
    if (any(BoundaryRole.START not in roles[i].qualified_anchor_roles or roles[i].polarity != sign for i in (a, b))
            or BoundaryRole.END not in roles[a - 1].qualified_anchor_roles or roles[a - 1].polarity != -sign):
        return missing
    width = _shared_width(tuple(zip(roles[::2], roles[1::2])), scope.template.frame_width_px,
                          scope.template.pitch_px, sign)
    if width is None:
        return missing
    low, high = _along(roles[b - 2], sign)
    gap = scope.template.gap_prior_px.maximum
    first = _pairs(measurements, roles[a], roles[a - 1], None, sign, gap)
    second = _pairs(measurements, roles[b], None, (low + width.minimum, high + width.maximum), sign, gap)
    if (not first or not second or len({x for pair in (*first, *second) for x in (pair.end_id, pair.start_id)})
            != 2 * (len(first) + len(second))):
        return missing
    return ContactGapReview(scope.scope_id, tuple(prior), member.record_ordinal, width, first, second), work, peak


def prefer_contact_gap(result, scope, observations, measurements):
    from .template_phase_model import PhaseRetainedProposalBasis

    proof, work, peak = contact_gap_review(scope, result.best, result.runner_up, observations, measurements)
    receipt = replace(result.receipt, terminal_review_work_bound=work,
                      peak_temporary_bytes=result.receipt.peak_temporary_bytes + peak)
    if proof is None:
        return replace(result, receipt=receipt)
    member = scope.members[proof.proposed_record]
    return replace(result, best=member.projected_fit, runner_up=result.best,
        best_phase_candidate_authority_projection=member.projection,
        runner_phase_candidate_authority_projection=result.best_phase_candidate_authority_projection,
        receipt=replace(receipt, inferred_role_count=len(member.projected_fit.unbound_role_indices)),
        retained_proposal_basis=PhaseRetainedProposalBasis.CALIBRATED_GRID_WITH_PAIRED_GAPS,
        contact_gap_review=proof)
