"""Check a proposal's own frozen geometry evidence without rebuilding it.

These checks do not select an interpretation, supply missing evidence, run a
fit/LP, or evaluate content. Historical keys and producer reconstruction stay
with their callers. A positive geometry qualification requires actual proofs,
not merely an empty list of reported gaps.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from enum import Enum
from typing import TYPE_CHECKING

from ...domain import EvidenceState, FiniteInterval, ObservationId
from .line_observations import PhotoBoundaryObservation
from .source_geometry import SourceScanGeometry
from .template_aspect_ratio_model import ApertureAspectRatioAuthority
from .template_cross_model import CrossFailureKind, CrossFit, CrossFitStatus, CrossSearchReceipt
from .template_family_membership import MembershipState
from .template_model import SeparatorRelation, TemplateSpec
from .template_photo_support import PhotoDomainSupportWork
from .template_registration import local_cross_refinements_closed, membership_projection_coverage

if TYPE_CHECKING:
    from .lane_preparation import TemplateCrossContext


class PhaseMemberOutputGap(str, Enum):
    PROJECTION_NOT_EVALUATED = "projection_not_evaluated"
    PROJECTION_FAILED = "projection_failed"
    RESIDUAL_INCOMPATIBLE = "residual_incompatible"
    HOLDER_ADMISSION_UNAVAILABLE = "holder_admission_unavailable"
    SOURCE_DOMAIN_UNAVAILABLE = "source_domain_unavailable"
    PHASE_ANCHOR_CEILING_UNAVAILABLE = "phase_anchor_ceiling_unavailable"
    PHASE_GEOMETRY_UNAVAILABLE = "phase_geometry_unavailable"
    LATTICE_IDENTITY_UNQUALIFIED = "lattice_identity_unqualified"
    NATIVE_ADJACENCY_CONTRADICTED = "native_adjacency_contradicted"
    ADJACENCY_PROPAGATION_FAILED = "adjacency_propagation_failed"
    NATIVE_GRID_ASSOCIATION_UNAVAILABLE = "native_grid_association_unavailable"
    NATIVE_GRID_ASSOCIATION_CONTRADICTED = "native_grid_association_contradicted"
    SOURCE_WIDTH_CONFLICT = "source_width_conflict"
    CROSS_CONTEXT_UNAVAILABLE = "cross_context_unavailable"
    CROSS_UNRESOLVED = "cross_unresolved"
    CROSS_MEMBERSHIP_INCOMPLETE = "cross_membership_incomplete"
    APERTURE_DOMAIN_UNAVAILABLE = "aperture_domain_unavailable"
    ENCLOSING_APERTURE_CONFLICT = "enclosing_aperture_conflict"
    OUTPUT_UNAVAILABLE = "output_unavailable"
    OUTPUT_PREREQUISITE_UNAVAILABLE = "output_prerequisite_unavailable"
    OUTPUT_BUDGET_UNAVAILABLE = "output_budget_unavailable"
    WORK_BOUND_EXCEEDED = "work_bound_exceeded"


def _member_registration_ids(observations: tuple[PhotoBoundaryObservation, ...]) -> tuple[ObservationId, ...]:
    return tuple(item.observation_id for item in sorted(observations, key=lambda item: (
        item.role.value, str(item.observation_id).rpartition(":")[0],
        tuple(sorted(map(str, item.transition_ids))),
    )))


@dataclass(frozen=True)
class PhaseMemberCrossInput:
    template: TemplateSpec
    fixed_height_px: FiniteInterval
    canonical_fixed_height_px: float
    longitudinal_support_domain_groups_px: tuple[tuple[FiniteInterval, ...], ...]
    photo_support_role_observation_ids: tuple[ObservationId, ...] = ()


@dataclass(frozen=True)
class PhaseMemberCrossCompetition:
    status: CrossFitStatus
    best: CrossFit | None
    runner_up: CrossFit | None
    receipt: CrossSearchReceipt
    failure_kind: CrossFailureKind | None
    aperture_aspect_ratio_authority: ApertureAspectRatioAuthority


@dataclass(frozen=True)
class PhaseMemberCrossContext:
    """One interpretation's existing H, domains and complete Cross facts."""

    source_scan_geometry: SourceScanGeometry
    initial_source_scan_geometry: SourceScanGeometry
    cross_input: PhaseMemberCrossInput
    competition: PhaseMemberCrossCompetition
    membership_state: MembershipState | None
    membership_scope_states: tuple[MembershipState, ...]
    membership_projection_complete: bool
    local_refinements_closed: bool
    solver_top_observation_ids: tuple[ObservationId, ...]
    solver_bottom_observation_ids: tuple[ObservationId, ...]
    registration_observation_ids: tuple[ObservationId, ...]
    photo_domain_support_work: PhotoDomainSupportWork | None = None

    def __post_init__(self) -> None:
        if (self.photo_domain_support_work is not None
                and not isinstance(self.photo_domain_support_work, PhotoDomainSupportWork)):
            raise ValueError('member Cross lost its photo-local geometry work')
        roles = self.cross_input.photo_support_role_observation_ids
        if roles and (len(roles) != 2*self.cross_input.template.count
                or any(not isinstance(identity, ObservationId) for identity in roles)
                or self.photo_domain_support_work is None
                or not self.photo_domain_support_work.qualified_observation_count):
            raise ValueError('member Cross lost its own native photo mapping')
        from .template_aspect_ratio import apply_inferred_aperture_height
        from .template_cross import calibrate_source_frame_height
        initial = self.initial_source_scan_geometry
        if (self.cross_input.fixed_height_px != initial.height_state.extent_projection_px()
                or self.cross_input.canonical_fixed_height_px != initial.height_state.extent_projection_px().center):
            raise ValueError('member Cross lost its independent initial H')
        expected = calibrate_source_frame_height(apply_inferred_aperture_height(
            initial, self.competition.aperture_aspect_ratio_authority), self.competition)
        if replace(expected, geometry_id=self.source_scan_geometry.geometry_id) != self.source_scan_geometry:
            raise ValueError('member H borrowed another Cross result')

    @classmethod
    def from_context(cls, context: TemplateCrossContext):
        cross = context.competition
        registration = context.registration
        coverage = membership_projection_coverage(registration.membership_receipt,
            registration.observations, (*context.cross_input.top_bindings, *context.cross_input.bottom_bindings))
        membership = registration.membership_receipt
        return cls(context.source_scan_geometry, context.initial_source_scan_geometry,
            PhaseMemberCrossInput(context.cross_input.template, context.cross_input.fixed_height_px,
                context.cross_input.canonical_fixed_height_px, context.cross_input.longitudinal_support_domain_groups_px,
                context.cross_input.photo_support_role_observation_ids),
            PhaseMemberCrossCompetition(cross.status, cross.best, cross.runner_up, cross.receipt,
                cross.failure_kind, cross.aperture_aspect_ratio_authority),
            None if membership is None else membership.state,
            () if membership is None else tuple(scope.state for scope in membership.scopes),
            coverage is not None, local_cross_refinements_closed(registration.work_receipt),
            tuple(binding.observation_id for binding in context.cross_input.top_bindings),
            tuple(binding.observation_id for binding in context.cross_input.bottom_bindings),
            _member_registration_ids(registration.observations), registration.photo_domain_support_work)


def assert_output_budget_binding(outputs, budgets):
    """Pair existing receipts with exactly their own outputs, in order.

    This replaces the ordinary proposal's two temporary ID tuples with a
    streaming comparison. It neither recomputes nor promotes any budget.
    """
    if len(outputs) != len(budgets):
        raise ValueError('proposal budget must cover exactly its output footprints')
    for output, budget in zip(outputs, budgets, strict=True):
        if output.geometry_id != budget.geometry_id:
            raise ValueError('proposal budget must cover exactly its output footprints')


def output_qualification_work_bound(role_count, *, partial_role_count=0):
    if type(role_count) is not int or role_count < 2 or role_count % 2:
        raise ValueError('output qualification requires a positive even role count')
    if (type(partial_role_count) is not int
            or not 0 <= partial_role_count <= role_count):
        raise ValueError('output qualification partial-role count exceeds its roles')
    # Presence/applicability, ordered output IDs and direct-role lookups are
    # always checked. Only a positive ordinary placement replays P actual
    # partial-role aperture facts (two eight-corner projections per fact).
    # Other pre-existing full fingerprints keep their original charges.
    return 128 + 32 * role_count + 8 * role_count * role_count + 512 * partial_role_count


def output_qualification_partial_role_count(phase, gaps, native_output=None):
    """Count precisely the aperture replays this frozen check will execute."""
    if phase is None or gaps or native_output is not None:
        return 0
    direct = phase.direct_role_binding_authority
    return 0 if direct is None else len(direct.aperture_domain_required_role_indices)


def output_qualification_bytes_bound(role_count):
    output_qualification_work_bound(role_count)
    # Original and replayed aperture facts may coexist. There are no pixels,
    # fits or LP arrays here. This is <= the already reserved native/Grid
    # scratch: 8192 + 512R(R+10), for every admitted even R >= 2.
    return 8192 + 4096 * role_count


def _check_native_grid_relations(fit, native_grid, *, qualified):
    """Check completeness without making a second relation map/ordinal tuple."""
    count = 0
    for ordinal in range(1, fit.template.count):
        before = 2 * ordinal - 2
        after = 2 * ordinal
        left_grid = fit.role_bindings[before] is None and fit.role_bindings[before + 1] is None
        right_grid = fit.role_bindings[after] is None and fit.role_bindings[after + 1] is None
        if left_grid == right_grid:
            continue
        relation = next((item for item in fit.adjacency_relations
                         if item.relation_ordinal == ordinal), None)
        if relation is not None and (not isinstance(relation, SeparatorRelation) or relation.is_measured):
            continue
        if native_grid is None:
            if qualified:
                raise ValueError('qualified output lacks its native/Grid association proof')
        elif count >= len(native_grid.facts) or native_grid.facts[count].relation_ordinal != ordinal:
            raise ValueError('phase member native/Grid proof changed its own state')
        count += 1
    if native_grid is not None and count != len(native_grid.facts):
        raise ValueError('phase member native/Grid proof changed its own state')
    return count


def assert_independent_output_geometry(*, phase, width, adjacency, cross_context,
        admission, native_grid, placement, outputs, budgets, gaps, native_output=None):
    """Validate frozen evidence for one unchanged interpretation.

    The caller retains producer/history and work receipts. A resolved ordinary
    phase is allowed here; historical callers separately keep their unresolved
    selection contract. Content, the complete competition and Gate remain
    separate obligations.
    """
    from .template_lattice_authority import global_lattice_authority_matches_fit
    from .template_direct_role_aperture_domain import assess_direct_role_aperture_domain_authority
    from .template_phase_refinement import conditional_phase_geometry_failure
    from .template_placement import resolved_cross_support_domains_px

    qualified = not gaps
    if phase is None:
        if qualified or adjacency is not None or cross_context is not None or placement is not None or outputs:
            raise ValueError('qualified phase member lacks complete safe output')
        assert_output_budget_binding(outputs, budgets)
        return 0
    fit = phase.best
    if fit is None or adjacency is None or adjacency.fit != fit:
        raise ValueError('phase member adjacency belongs to another final fit')
    if len(outputs) > fit.template.count:
        raise ValueError('phase member output exceeds its own slot count')
    assert_output_budget_binding(outputs, budgets)
    if admission is not None and not admission.matches_current_fit(fit):
        raise ValueError('phase member admission changed its final fit')
    if (width is not None and width.state == EvidenceState.SUPPORTED
            and not width.matches_placement(fit)):
        raise ValueError("phase member borrowed another placement's W")
    lattice = phase.global_lattice_authority
    if (lattice is not None and lattice.state == EvidenceState.SUPPORTED
            and not global_lattice_authority_matches_fit(lattice, fit)
            and PhaseMemberOutputGap.LATTICE_IDENTITY_UNQUALIFIED not in gaps):
        raise ValueError("phase member borrowed another placement's lattice")
    if cross_context is not None:
        if (not isinstance(cross_context, PhaseMemberCrossContext)
                or cross_context.cross_input.template != fit.template
                or cross_context.cross_input.longitudinal_support_domain_groups_px
                    != (resolved_cross_support_domains_px(fit),)):
            raise ValueError('phase member borrowed another longitudinal Cross domain')
        photo_roles = cross_context.cross_input.photo_support_role_observation_ids
        if photo_roles and photo_roles != tuple(None if binding is None else binding.observation_id
                                               for binding in fit.role_bindings):
            raise ValueError('phase member borrowed another native photo mapping')
        if width is not None:
            own_width = cross_context.initial_source_scan_geometry.width_state
            if width.state == EvidenceState.SUPPORTED:
                if (own_width.extent_projection_px() != width.width_px
                        or own_width.observation_ids != width.observation_ids):
                    raise ValueError('member Cross W changed its own width authority')
            elif own_width.observation_ids:
                raise ValueError('member Cross borrowed a calibrated W without its own authority')
    if native_grid is not None and not native_grid.matches_inputs(phase, width):
        raise ValueError('phase member native/Grid proof changed its own state')
    relation_count = _check_native_grid_relations(fit, native_grid, qualified=qualified)
    if placement is not None:
        if (cross_context is None or placement.sequence_fit != fit
                or placement.cross_fit != cross_context.competition.best
                or placement.source_scan_geometry != cross_context.source_scan_geometry):
            raise ValueError('phase member output changed its own W/H/Cross context')
    elif outputs:
        raise ValueError('phase member output has no placement')
    if qualified:
        if admission is None:
            raise ValueError('qualified output lacks its independent admission proof')
        if (not admission.current_holder_admitted or admission.current_source_domain_admitted is False
                or not admission.original_holder_admitted or admission.original_source_domain_admitted is False
                or adjacency.state != EvidenceState.SUPPORTED
                or conditional_phase_geometry_failure(phase) is not None
                or width is not None and width.state == EvidenceState.CONTRADICTED
                or native_grid is not None and native_grid.state != EvidenceState.SUPPORTED):
            raise ValueError('qualified phase member lacks complete safe output')
        direct = phase.direct_role_binding_authority
        if direct is None or direct.state != EvidenceState.SUPPORTED:
            raise ValueError('qualified output lacks its own direct-role authority')
        for index, binding in enumerate(fit.role_bindings):
            if binding is None:
                continue
            fact = next((item for item in direct.facts if item.role_index == index), None)
            if (fact is None or fact.observation_id != binding.observation_id
                    or fact.state != EvidenceState.SUPPORTED):
                raise ValueError('qualified output lacks its own direct-role authority')
        if native_output is not None:
            if native_output.state != EvidenceState.SUPPORTED:
                raise ValueError('qualified phase member lacks complete safe output')
        elif (placement is None or len(outputs) != placement.output_slot_count
                or any(budget.state != EvidenceState.SUPPORTED for budget in budgets)
                or any(not output.source_authority_supported for output in outputs)
                or cross_context is None or cross_context.competition.status != CrossFitStatus.RESOLVED
                or not cross_context.membership_projection_complete or not cross_context.local_refinements_closed
                or cross_context.membership_state != MembershipState.COMPLETE
                or any(state != MembershipState.COMPLETE for state in cross_context.membership_scope_states)):
            raise ValueError('qualified phase member lacks complete safe output')
        elif (placement.enclosing_support_aperture_authority.state == EvidenceState.CONTRADICTED
                or direct.aperture_domain_required_role_indices
                and assess_direct_role_aperture_domain_authority(
                    fit, cross_context.competition.best, direct).state != EvidenceState.SUPPORTED):
            raise ValueError('qualified output lacks its own aperture-domain authority')
    return relation_count
