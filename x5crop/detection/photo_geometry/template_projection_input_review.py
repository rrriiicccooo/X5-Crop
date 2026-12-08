"""Bounded Review retention of original inputs to authority projection.

The immutable producer scopes already own these fits and all authority facts.
This module only selects existing input records.  Its result grants no phase,
role, placement, sampling, or automatic-output authority.
"""

from __future__ import annotations

from dataclasses import dataclass

from ...domain import EvidenceState
from .template_direct_role_authority import DirectRoleAuthorityBasis
from .template_model import MAX_TEMPLATE_FIT_PASSES, SequenceBindingUse, SequenceFit, TemplateSpec
from .template_phase_candidate_model import _BoundFit, _rank
from .template_phase_membership import PhaseCompetitionMember, PhaseCompetitionScope
from .template_phase_model import PhaseCandidateAuthorityProjection


MAX_PROJECTION_INPUT_PHASE_REVIEWS = 2
_INTRINSIC_BASES = frozenset({
    DirectRoleAuthorityBasis.SOURCE_WIDE_EDGE,
    DirectRoleAuthorityBasis.AGGREGATE_UNION,
})


def _intrinsic_anchor_fact_count(member: PhaseCompetitionMember) -> tuple[int, int]:
    """Read every original fact once, without promoting an unqualified role."""
    projection = member.projection
    if projection is None:
        return 0, 0
    supported = 0
    facts = projection.input_direct_role_authority.facts
    for fact in facts:
        binding = member.input_fit.role_bindings[fact.role_index]
        if (
            binding is not None
            and binding.use == SequenceBindingUse.PHASE_ANCHOR
            and binding.observation_id == fact.observation_id
            and fact.state == EvidenceState.SUPPORTED
            and _INTRINSIC_BASES.intersection(fact.bases)
        ):
            supported += 1
    return supported, len(facts)


def _input_is_available(member: PhaseCompetitionMember) -> bool:
    return (
        member.projection is not None
        and member.input_residual_compatible
        and member.holder_admitted
        and member.source_domain_admitted is True
    )


def projection_input_selection_temporary_bound(
    role_count: int, represented_fit_count: int, maximum_diagnostics: int,
) -> int:
    """Bound two retained references, one current record, and raw-rank scratch.

    No member-sized list or index is built.  ``_rank`` traverses the R roles
    and creates a temporary support-location set and sorted sequence.  The
    represented-fit tuple contains only references to already completed
    attempts; the Review portfolio owns their existing payloads separately.
    """
    if (type(role_count) is not int or role_count <= 0 or role_count % 2
            or type(represented_fit_count) is not int or represented_fit_count < 0
            or type(maximum_diagnostics) is not int
            or not 1 <= maximum_diagnostics <= MAX_PROJECTION_INPUT_PHASE_REVIEWS):
        raise ValueError("projection-input selection dimensions are invalid")
    return (
        2048
        + (maximum_diagnostics + 1) * (512 + 128 * role_count)
        + 256 + 64 * role_count
        + 64 * represented_fit_count
    )


def projection_input_retained_byte_bound(role_count: int, diagnostic_count: int) -> int:
    if (type(role_count) is not int or role_count <= 0 or role_count % 2
            or type(diagnostic_count) is not int
            or not 0 <= diagnostic_count <= MAX_PROJECTION_INPUT_PHASE_REVIEWS):
        raise ValueError("projection-input retained dimensions are invalid")
    return 1024 + diagnostic_count * (512 + 128 * role_count)


@dataclass(frozen=True)
class ProjectionInputPhaseReviewDiagnostic:
    """One original producer member, with its successful or failed projection."""

    scope_id: str
    member: PhaseCompetitionMember

    def __post_init__(self) -> None:
        if type(self.scope_id) is not str or not self.scope_id:
            raise ValueError("projection-input diagnostic requires a scope identity")
        if not isinstance(self.member, PhaseCompetitionMember):
            raise TypeError("projection-input diagnostic requires a complete member")
        if not _input_is_available(self.member):
            raise ValueError("projection-input diagnostic lost original admission")
        if not _intrinsic_anchor_fact_count(self.member)[0]:
            raise ValueError("projection-input diagnostic has no intrinsic phase anchor")
        if self.member.projected_fit == self.member.input_fit:
            raise ValueError("unchanged projection input needs no separate Review")

    @property
    def fit(self) -> SequenceFit:
        return self.member.input_fit

    @property
    def projection(self) -> PhaseCandidateAuthorityProjection:
        assert self.member.projection is not None
        return self.member.projection

    @property
    def residual_compatible(self) -> bool:
        return self.member.input_residual_compatible


@dataclass(frozen=True)
class ProjectionInputPhaseRetention:
    """Actual metadata work for a fixed raw prefix, including discarded work."""

    diagnostics: tuple[ProjectionInputPhaseReviewDiagnostic, ...]
    maximum_diagnostics: int
    role_count: int
    represented_fit_count: int
    scope_scan_count: int
    planned_record_count: int
    record_scan_count: int
    fact_check_count: int
    rank_evaluation_count: int
    rank_role_check_count: int
    diagnostic_construction_count: int
    validation_fact_check_count: int
    fit_comparison_count: int
    selection_comparison_count: int
    represented_input_count: int
    peak_temporary_bytes: int

    def __post_init__(self) -> None:
        counts = (
            self.maximum_diagnostics, self.role_count, self.represented_fit_count,
            self.scope_scan_count, self.planned_record_count, self.record_scan_count,
            self.fact_check_count, self.rank_evaluation_count, self.rank_role_check_count,
            self.diagnostic_construction_count, self.validation_fact_check_count,
            self.fit_comparison_count, self.selection_comparison_count,
            self.represented_input_count, self.peak_temporary_bytes,
        )
        if any(type(value) is not int or value < 0 for value in counts):
            raise ValueError("projection-input selection work must be nonnegative integers")
        expected_peak = projection_input_selection_temporary_bound(
            self.role_count, self.represented_fit_count, self.maximum_diagnostics,
        )
        if (not isinstance(self.diagnostics, tuple)
                or len(self.diagnostics) > self.maximum_diagnostics
                or any(not isinstance(item, ProjectionInputPhaseReviewDiagnostic)
                       or len(item.fit.role_bindings) != self.role_count
                       for item in self.diagnostics)
                or self.record_scan_count != self.planned_record_count
                or self.scope_scan_count > 2 * MAX_TEMPLATE_FIT_PASSES
                or self.scope_scan_count % 2
                or (self.record_scan_count and not self.scope_scan_count)
                or self.fact_check_count > self.record_scan_count * self.role_count
                or self.rank_evaluation_count > self.record_scan_count
                or self.rank_role_check_count != self.rank_evaluation_count * self.role_count
                or self.diagnostic_construction_count > self.rank_evaluation_count
                or self.validation_fact_check_count
                > self.diagnostic_construction_count * self.role_count
                or self.fit_comparison_count > (
                    (self.maximum_diagnostics + 2) * self.record_scan_count
                    + self.maximum_diagnostics * self.represented_fit_count)
                or self.selection_comparison_count
                > self.maximum_diagnostics * self.rank_evaluation_count
                or self.represented_input_count > self.maximum_diagnostics
                or len(self.diagnostics) + self.represented_input_count
                > self.maximum_diagnostics
                or len(self.diagnostics) + self.represented_input_count
                > self.diagnostic_construction_count
                or self.peak_temporary_bytes != expected_peak):
            raise ValueError("projection-input selection exceeds its bounded work")

    @property
    def retained_bytes(self) -> int:
        """Charge the new wrappers and references to existing member payloads."""
        return projection_input_retained_byte_bound(self.role_count, len(self.diagnostics))


def _eligible_scope(scope: PhaseCompetitionScope, template: TemplateSpec) -> bool:
    return (
        scope.template == template
        and scope.projection_evaluated
        and not scope.bound_exceeded
        and scope.source_domain is not None
    )


def select_projection_input_phase_retention(
    scopes: tuple[PhaseCompetitionScope, ...],
    *,
    template: TemplateSpec,
    maximum_diagnostics: int,
    represented_fits: tuple[SequenceFit, ...] = (),
) -> ProjectionInputPhaseRetention | None:
    """Keep bounded raw rank prefixes for successful and failed projection.

    A completed projection never claims to refute its input geometry.
    With two spare places, both projection outcomes retain their strongest
    input when present. A single outcome or place keeps the original raw rank.
    At most two distinct complete inputs are selected first; an
    identical fit already materialized by another Review source is omitted
    without backfilling with a weaker candidate.  Every producer member and
    every original authority result remain in their immutable source scope.
    """
    if (type(maximum_diagnostics) is not int
            or not 0 <= maximum_diagnostics <= MAX_PROJECTION_INPUT_PHASE_REVIEWS):
        raise ValueError("projection-input Review capacity is invalid")
    if maximum_diagnostics == 0:
        return None
    if not isinstance(template, TemplateSpec) or not isinstance(scopes, tuple):
        raise TypeError("projection-input selection requires typed frozen scopes")
    if len(scopes) > MAX_TEMPLATE_FIT_PASSES:
        raise ValueError("projection-input selection exceeds the original scope bound")
    if not scopes:
        return None
    if (not isinstance(represented_fits, tuple)
            or any(not isinstance(fit, SequenceFit) or fit.template != template
                   for fit in represented_fits)):
        raise ValueError("projection-input represented fits changed template")
    role_count = len(template.roles)
    # This bound is established before allocating the fixed selection list or
    # any rank scratch. Producer member arrays are borrowed, never copied.
    peak_temporary_bytes = projection_input_selection_temporary_bound(
        role_count, len(represented_fits), maximum_diagnostics,
    )
    planned_record_count = 0
    scope_scan_count = 0
    for scope in scopes:
        scope_scan_count += 1
        if not isinstance(scope, PhaseCompetitionScope):
            raise TypeError("projection-input source scope is untyped")
        if _eligible_scope(scope, template):
            planned_record_count += len(scope.members)

    selected: list[tuple[ProjectionInputPhaseReviewDiagnostic, tuple[object, ...]]] = []
    record_scan_count = fact_check_count = rank_evaluation_count = 0
    diagnostic_construction_count = validation_fact_check_count = 0
    fit_comparison_count = selection_comparison_count = 0
    for scope in scopes:
        scope_scan_count += 1
        if not _eligible_scope(scope, template):
            continue
        for member in scope.members:
            record_scan_count += 1
            if not _input_is_available(member):
                continue
            supported, checks = _intrinsic_anchor_fact_count(member)
            fact_check_count += checks
            if not supported:
                continue
            # One complete comparison, including the original full domains.
            fit_comparison_count += 1
            if member.projected_fit == member.input_fit:
                continue
            key = _rank(_BoundFit(member.input_fit, member.input_residual_compatible))
            rank_evaluation_count += 1
            duplicate = False
            for previous, _previous_key in selected:
                fit_comparison_count += 1
                if (previous.fit == member.input_fit
                        and previous.projection == member.projection):
                    duplicate = True
                    break
            if duplicate:
                continue
            position = len(selected)
            same_outcome_index = None
            projected = member.projected_fit is not None
            for index, (previous, previous_key) in enumerate(selected):
                selection_comparison_count += 1
                if (previous.member.projected_fit is not None) == projected:
                    same_outcome_index = index
                if position == len(selected) and key > previous_key:
                    position = index
            replacement = None
            if len(selected) == maximum_diagnostics:
                if maximum_diagnostics == 2:
                    # The last matching entry is the weaker member of this
                    # outcome. Never let rank erase the other typed outcome.
                    replacement = same_outcome_index if same_outcome_index is not None else len(selected)-1
                else:
                    replacement = len(selected)-1
                if same_outcome_index is not None or maximum_diagnostics == 1:
                    if key <= selected[replacement][1]:
                        continue
            diagnostic = ProjectionInputPhaseReviewDiagnostic(scope.scope_id, member)
            diagnostic_construction_count += 1
            validation_fact_check_count += len(diagnostic.projection.input_direct_role_authority.facts)
            fit_comparison_count += 1  # typed diagnostic's unchanged-input check
            if replacement is not None:
                selected.pop(replacement)
                if position > replacement:
                    position -= 1
            selected.insert(position, (diagnostic, key))

    diagnostics = []
    represented_input_count = 0
    for diagnostic, _key in selected:
        represented = False
        for fit in represented_fits:
            fit_comparison_count += 1
            if diagnostic.fit == fit:
                represented = True
                break
        if represented:
            represented_input_count += 1
        else:
            diagnostics.append(diagnostic)
    return ProjectionInputPhaseRetention(
        diagnostics=tuple(diagnostics),
        maximum_diagnostics=maximum_diagnostics,
        role_count=role_count,
        represented_fit_count=len(represented_fits),
        scope_scan_count=scope_scan_count,
        planned_record_count=planned_record_count,
        record_scan_count=record_scan_count,
        fact_check_count=fact_check_count,
        rank_evaluation_count=rank_evaluation_count,
        rank_role_check_count=rank_evaluation_count * role_count,
        diagnostic_construction_count=diagnostic_construction_count,
        validation_fact_check_count=validation_fact_check_count,
        fit_comparison_count=fit_comparison_count,
        selection_comparison_count=selection_comparison_count,
        represented_input_count=represented_input_count,
        peak_temporary_bytes=peak_temporary_bytes,
    )


__all__ = [
    "MAX_PROJECTION_INPUT_PHASE_REVIEWS",
    "ProjectionInputPhaseReviewDiagnostic",
    "ProjectionInputPhaseRetention",
    "projection_input_selection_temporary_bound",
    "select_projection_input_phase_retention",
]
