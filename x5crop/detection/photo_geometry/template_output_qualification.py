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
from .native_scan_rail_height import ScanRailWitness
from .output_model import OutputBoundaryUse
from .source_geometry import SourceScanGeometry, SourceGeometryReconciliation
from .template_direct_role_aperture_domain import DirectRoleApertureDomainAuthority
from .template_direct_role_authority import DirectRoleBindingAuthority
from .template_adjacency_coverage import AdjacencyObservationCoverage
from .template_adjacency_topology import AdjacencyContinuityObservation
from .template_outer_frame_authority import OuterFrameObservationAuthority
from .template_nominal_grid_model import CalibratedNominalGridEvidence
from .template_phase_model import GlobalLatticeAuthority, SourceFrameWidthTopologyAssessment
from .template_aspect_ratio_model import ApertureAspectRatioAuthority
from .template_cross_model import CrossFailureKind, CrossFit, CrossFitStatus, CrossSearchReceipt
from .template_family_membership import MembershipState
from .template_terminal_exterior import TerminalCrossProtection
from .template_model import SeparatorRelation, TemplateSpec, SequenceFit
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
    NATIVE_COMPARTMENT_ROLE_CONTRADICTED = "native_compartment_role_contradicted"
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


@dataclass(frozen=True)
class PhaseOutputGeometryFacts:
    """One unchanged fit's geometry facts, without winner or history claims."""

    best: SequenceFit
    global_lattice_authority: GlobalLatticeAuthority | None
    calibrated_nominal_grid_evidence: CalibratedNominalGridEvidence | None
    adjacency_observation_coverage: tuple[AdjacencyObservationCoverage, ...]
    adjacency_continuity_observations: tuple[AdjacencyContinuityObservation, ...]
    direct_role_binding_authority: DirectRoleBindingAuthority | None
    outer_frame_observation_authority: OuterFrameObservationAuthority | None

    @classmethod
    def from_phase(cls, phase):
        if phase.best is None:
            raise ValueError('output geometry facts require an actual fit')
        return cls(phase.best, phase.global_lattice_authority,
            phase.calibrated_nominal_grid_evidence, phase.adjacency_observation_coverage,
            phase.adjacency_continuity_observations, phase.direct_role_binding_authority,
            phase.outer_frame_observation_authority)


@dataclass(frozen=True)
class IndependentGeometryCheck:
    """A geometry assessment, never selection or complete-competition authority."""

    qualification_evaluated: bool
    relation_count: int
    gap: PhaseMemberOutputGap | None = None
    detail: str | None = None
    aperture_domain_authority: DirectRoleApertureDomainAuthority | None = None
    geometry_supported: bool = False
    budget_supported: bool = False

    def __post_init__(self):
        if (type(self.qualification_evaluated) is not bool
                or type(self.relation_count) is not int or self.relation_count < 0
                or self.gap is not None and not isinstance(self.gap, PhaseMemberOutputGap)
                or type(self.geometry_supported) is not bool or type(self.budget_supported) is not bool
                or (self.gap is None) != (self.detail is None)
                or self.geometry_supported and (not self.qualification_evaluated
                    or self.gap not in (None, PhaseMemberOutputGap.OUTPUT_BUDGET_UNAVAILABLE))
                or self.geometry_supported and (self.gap is None) != self.budget_supported
                or not self.qualification_evaluated
                    and (self.gap is not None or self.aperture_domain_authority is not None
                        or self.geometry_supported or self.budget_supported)):
            raise ValueError('independent geometry check lost its evaluated scope')

    @property
    def state(self):
        return EvidenceState.SUPPORTED if self.geometry_supported and self.budget_supported else EvidenceState.UNAVAILABLE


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
    stock_cross_traces: tuple[int, ...] = ()
    scan_rail_witness: ScanRailWitness | None = None


@dataclass(frozen=True)
class PhaseMemberCrossCompetition:
    status: CrossFitStatus
    best: CrossFit | None
    runner_up: CrossFit | None
    receipt: CrossSearchReceipt
    failure_kind: CrossFailureKind | None
    aperture_aspect_ratio_authority: ApertureAspectRatioAuthority
    enclosing_output_members: tuple[CrossFit, ...] = ()
    guarded_vetoes: tuple[tuple[int, CrossFit], ...] = ()

    def __post_init__(self):
        if self.enclosing_output_members and (self.status != CrossFitStatus.UNRESOLVED
                or len(self.enclosing_output_members) < 2
                or any(fit.boundary_use != OutputBoundaryUse.ENCLOSING_SUPPORT_PAIR
                       or fit.conditional_family_ids
                       or fit.longitudinal_projection_authority.state != EvidenceState.SUPPORTED
                       for fit in self.enclosing_output_members)):
            raise ValueError("phase member changed its independently eligible enclosing support list")
        if self.guarded_vetoes:
            indices = tuple(i for i, _ in self.guarded_vetoes)
            if (not self.enclosing_output_members or tuple(sorted(set(indices))) != indices
                    or indices[0] < 0 or indices[-1] >= len(indices) + len(self.enclosing_output_members)
                    or any(not fit.conditional_family_ids
                           or fit.boundary_use != OutputBoundaryUse.ENCLOSING_SUPPORT_PAIR
                           or fit.longitudinal_projection_authority.state != EvidenceState.SUPPORTED
                           for _, fit in self.guarded_vetoes)):
                raise ValueError("guarded Cross lost its conditional veto membership")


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
    terminal_protection: TerminalCrossProtection | None = None

    @property
    def output_source_geometry(self):
        return (self.source_scan_geometry if self.terminal_protection is None
                else self.terminal_protection.output_source)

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
            initial, self.competition.aperture_aspect_ratio_authority), self.competition,
            self.cross_input.scan_rail_witness)
        if replace(expected, geometry_id=self.source_scan_geometry.geometry_id) != self.source_scan_geometry:
            raise ValueError('member H borrowed another Cross result')
        if self.terminal_protection is not None and (
                not isinstance(self.terminal_protection, TerminalCrossProtection)
                or not self.terminal_protection.matches_context(self)):
            raise ValueError('member H lost the measured separation of both scanner rails')

    @classmethod
    def from_context(cls, context: TemplateCrossContext, *, retain_guarded_enclosing=False):
        cross = context.competition
        registration = context.registration
        coverage = membership_projection_coverage(registration.membership_receipt,
            registration.observations, (*context.cross_input.top_bindings, *context.cross_input.bottom_bindings))
        membership = registration.membership_receipt
        supports = vetoes = ()
        if retain_guarded_enclosing and cross.status == CrossFitStatus.UNRESOLVED:
            from .template_cross_output_membership import guarded_enclosing_partition

            supports, vetoes = guarded_enclosing_partition(cross)
        return cls(context.source_scan_geometry, context.initial_source_scan_geometry,
            PhaseMemberCrossInput(context.cross_input.template, context.cross_input.fixed_height_px,
                context.cross_input.canonical_fixed_height_px, context.cross_input.longitudinal_support_domain_groups_px,
                context.cross_input.photo_support_role_observation_ids, context.cross_input.stock_cross_traces,
                context.cross_input.scan_rail_witness),
            PhaseMemberCrossCompetition(cross.status, cross.best, cross.runner_up, cross.receipt,
                cross.failure_kind, cross.aperture_aspect_ratio_authority, supports, vetoes),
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


def output_qualification_work_bound(role_count, *, partial_role_count=0, phase_missing=False):
    if type(role_count) is not int or role_count < 2 or role_count % 2:
        raise ValueError('output qualification requires a positive even role count')
    if (type(partial_role_count) is not int
            or not 0 <= partial_role_count <= role_count):
        raise ValueError('output qualification partial-role count exceeds its roles')
    if type(phase_missing) is not bool or phase_missing and partial_role_count:
        raise ValueError('missing phase cannot replay partial-role checks')
    # The explicit no-phase branch returns before all fit identity checks.
    # Only a positive ordinary placement replays P actual
    # partial-role aperture facts (two eight-corner projections per fact).
    # Other pre-existing full fingerprints keep their original charges.
    identity = 0 if phase_missing else 8 * role_count * role_count
    return 128 + 32 * role_count + identity + 512 * partial_role_count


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


def signed_stock_cross_supported(topology, width, context):
    """Require the unchanged independent W and a complete direct aperture competition."""
    competition = context.competition
    return (isinstance(topology, SourceFrameWidthTopologyAssessment)
        and width is not None and width.state == EvidenceState.SUPPORTED
        and topology.source_frame_width_authority_id == width.authority_id
        and topology.state == EvidenceState.SUPPORTED
        and any(fact.stock_adjacency_support is not None for fact in topology.facts)
        and competition.status == CrossFitStatus.UNRESOLVED
        and competition.failure_kind == CrossFailureKind.NON_EQUIVALENT_FITS
        and not competition.aperture_aspect_ratio_authority.blocks_cross_resolution
        and competition.best is not None and competition.best.boundary_use == OutputBoundaryUse.APERTURE_PAIR
        and competition.runner_up is not None and competition.runner_up.boundary_use == OutputBoundaryUse.APERTURE_PAIR
        and context.membership_projection_complete and context.local_refinements_closed
        and context.membership_state == MembershipState.COMPLETE
        and all(state == MembershipState.COMPLETE for state in context.membership_scope_states))


def inspect_independent_output_geometry(*, phase, width, adjacency, cross_context,
        admission, native_grid, placement, outputs, budgets, gaps, native_output=None,
        source_reconciliation=None, raster_axis_coverage=None, raster_member=None,
        optical_compartment_protection=None, optical_original_outputs=(), optical_ordinal_protection=None,
        measured_optical_windows=None, scoped_optical_coverage=None, guarded_optical_intervals=(),
        resolved_guarded_optical_intervals=(),
        optical_adjacency=None, signed_seam_checked=False,
        guarded_scene_aperture_faces=(), scan_end_selection=None, separated_protection=None, bracketed_protection=None,
        short_end_protection=None, strip_protection=None):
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
        if adjacency is not None or cross_context is not None or placement is not None or outputs:
            raise ValueError('qualified phase member lacks complete safe output')
        assert_output_budget_binding(outputs, budgets)
        return IndependentGeometryCheck(qualified, 0,
            PhaseMemberOutputGap.PHASE_GEOMETRY_UNAVAILABLE if qualified else None,
            'qualified phase member lacks complete safe output' if qualified else None)
    fit = phase.best
    if fit is None or adjacency is None or adjacency.fit != fit:
        raise ValueError('phase member adjacency belongs to another final fit')
    if len(outputs) > fit.template.count:
        raise ValueError('phase member output exceeds its own slot count')
    assert_output_budget_binding(outputs, budgets)
    if raster_axis_coverage is None and any(output.raster_axis_long_start_px is not None for output in outputs):
        raise ValueError('whole-axis output requires its independent complete coverage proof')
    if any(output.compartment_window is not None for output in outputs) and (
            measured_optical_windows is None or not optical_original_outputs):
        raise ValueError('optical windows require their complete original source protection')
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
        if not isinstance(cross_context, PhaseMemberCrossContext):
            raise ValueError('phase member borrowed another longitudinal Cross domain')
        own_domains = resolved_cross_support_domains_px(fit)
        groups = cross_context.cross_input.longitudinal_support_domain_groups_px
        if (cross_context.cross_input.template != fit.template
                or not groups or any(group != own_domains for group in groups)):
            raise ValueError('phase member borrowed another longitudinal Cross domain')
        # Keep the original groups, authority IDs and competition untouched.
        # Repeated exact requirements are equivalent; a different subgroup
        # cannot be removed or used as this interpretation's own evidence.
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
    relation_count = _check_native_grid_relations(fit, native_grid, qualified=False)
    if placement is not None:
        expected_source = None if cross_context is None else cross_context.output_source_geometry
        if strip_protection is not None and expected_source is not None:
            from .template_strip_output import strip_output_source

            measured = strip_output_source(strip_protection.scan, expected_source, context=cross_context)
            if measured is not expected_source:
                if placement.source_scan_geometry.geometry_id == expected_source.geometry_id:
                    raise ValueError("independent strip H cannot reuse its unmeasured source identity")
                expected_source = replace(measured, geometry_id=placement.source_scan_geometry.geometry_id)
        if source_reconciliation is not None:
            if (not isinstance(source_reconciliation, SourceGeometryReconciliation)
                    or source_reconciliation.source_for_lane(placement.lane_id) != expected_source):
                raise ValueError('output source restriction lost its own lane parent')
            expected_source = source_reconciliation.source_geometry
        if (cross_context is None or placement.sequence_fit != fit
                or placement.cross_fit != cross_context.competition.best
                or placement.source_scan_geometry != expected_source):
            raise ValueError('phase member output changed its own W/H/Cross context')
        if any(output.envelope.placement_id != placement.placement_id
                or output.envelope.lane_id != placement.lane_id
                or output.envelope.lane_ordinal != ordinal
                or output.fixed_size != placement.source_scan_geometry.fixed_output_size
                for ordinal, output in enumerate(outputs, start=1)):
            raise ValueError('output footprint belongs to another placement, slot or source size')
    elif outputs:
        raise ValueError('phase member output has no placement')
    if qualified:
        aperture = None
        def unavailable(gap, detail, aperture=None):
            return IndependentGeometryCheck(True, relation_count, gap, detail, aperture)

        if relation_count and native_grid is None:
            return unavailable(PhaseMemberOutputGap.NATIVE_GRID_ASSOCIATION_UNAVAILABLE,
                'qualified output lacks its native/Grid association proof')
        if admission is None:
            return unavailable(PhaseMemberOutputGap.HOLDER_ADMISSION_UNAVAILABLE,
                'qualified output lacks its independent admission proof')
        if scan_end_selection is not None:
            from .template_scan_sequence import covers_scan_end

            if (not covers_scan_end(scan_end_selection, admission, fit, outputs)
                    or width is None or width.state != EvidenceState.SUPPORTED
                    or cross_context is None or cross_context.competition.status != CrossFitStatus.RESOLVED
                    or source_reconciliation is None or placement is None
                    or source_reconciliation.lane_ids != (placement.lane_id,)):
                return unavailable(PhaseMemberOutputGap.HOLDER_ADMISSION_UNAVAILABLE,
                    'the complete measured scan sequence does not protect every original photograph')
        elif short_end_protection is not None:
            from .template_short_end_output import ShortEndProtection

            if (not isinstance(short_end_protection, ShortEndProtection) or source_reconciliation is not None
                    or not short_end_protection.supports(admission, phase, width, cross_context)
                    or not short_end_protection.covers(outputs)):
                return unavailable(PhaseMemberOutputGap.HOLDER_ADMISSION_UNAVAILABLE,
                    'fixed windows do not contain the measured terminal or original native edges')
        elif not admission.current_holder_admitted or not admission.original_holder_admitted:
            return unavailable(PhaseMemberOutputGap.HOLDER_ADMISSION_UNAVAILABLE,
                'qualified phase member lacks complete safe output')
        if admission.current_source_domain_admitted is False or admission.original_source_domain_admitted is False:
            return unavailable(PhaseMemberOutputGap.SOURCE_DOMAIN_UNAVAILABLE,
                'qualified phase member lacks complete safe output')
        from .template_closing_field import ClosingFieldProtection, closing_continuity

        shared = strip_protection is not None and isinstance(strip_protection.scan, ClosingFieldProtection)
        if shared and not closing_continuity(strip_protection.scan, phase, adjacency):
            return unavailable(PhaseMemberOutputGap.PHASE_GEOMETRY_UNAVAILABLE,
                'the closing seam lost its exact pair or another relation is unresolved')
        if not shared and adjacency.state != EvidenceState.SUPPORTED:
            return unavailable(PhaseMemberOutputGap.NATIVE_ADJACENCY_CONTRADICTED
                if adjacency.state == EvidenceState.CONTRADICTED else PhaseMemberOutputGap.PHASE_GEOMETRY_UNAVAILABLE,
                'qualified phase member lacks complete safe output')
        if not shared and conditional_phase_geometry_failure(phase) is not None:
            return unavailable(PhaseMemberOutputGap.PHASE_GEOMETRY_UNAVAILABLE,
                'qualified phase member lacks complete safe output')
        if width is not None and width.state == EvidenceState.CONTRADICTED:
            return unavailable(PhaseMemberOutputGap.SOURCE_WIDTH_CONFLICT,
                'qualified phase member lacks complete safe output')
        if native_grid is not None and native_grid.state != EvidenceState.SUPPORTED:
            return unavailable(PhaseMemberOutputGap.NATIVE_GRID_ASSOCIATION_CONTRADICTED
                if native_grid.state == EvidenceState.CONTRADICTED else PhaseMemberOutputGap.NATIVE_GRID_ASSOCIATION_UNAVAILABLE,
                'qualified phase member lacks complete safe output')
        direct = phase.direct_role_binding_authority
        if direct is None or direct.state != EvidenceState.SUPPORTED:
            return unavailable(PhaseMemberOutputGap.PHASE_GEOMETRY_UNAVAILABLE,
                'qualified output lacks its own direct-role authority')
        for index, binding in enumerate(fit.role_bindings):
            if binding is None:
                continue
            fact = next((item for item in direct.facts if item.role_index == index), None)
            if (fact is None or fact.observation_id != binding.observation_id
                    or fact.state != EvidenceState.SUPPORTED):
                return unavailable(PhaseMemberOutputGap.PHASE_GEOMETRY_UNAVAILABLE,
                    'qualified output lacks its own direct-role authority')
        if strip_protection is not None:
            from .template_strip_output import (
                InteriorFieldProtection, enclosing_obligations, measured_strip_windows, strip_original_placement, strip_supports,
                alternative_obligations, covered_strip_rows, distant_cross_extrapolations, strip_prior_supported,
            )
            from .template_output import template_direct_use_budget_assessment

            scan = strip_protection.scan
            original = None if placement is None else strip_original_placement(scan, placement, cross_context)
            if (placement is None or source_reconciliation is not None or not optical_original_outputs
                    or strip_protection.distant_cross_ordinals != distant_cross_extrapolations(
                        scan, cross_context, strip_protection.alternate_mandatory)
                    or shared and strip_protection.alternate_mandatory != alternative_obligations(
                        scan, original, optical_original_outputs, cross_context)
                    or isinstance(scan, InteriorFieldProtection) and strip_protection.alternate_mandatory != tuple(
                        row.mandatory_source_footprint for row in optical_original_outputs)
                    or len(outputs) != fit.template.count or any(not row.source_authority_supported for row in outputs)
                    or native_output is not None or not strip_supports(scan, phase, cross_context, width)
                    or strip_protection.enclosing_mandatory != enclosing_obligations(scan, placement, optical_original_outputs)
                    or placement.enclosing_support_aperture_authority.state == EvidenceState.CONTRADICTED
                    or not strip_prior_supported(scan, original, optical_original_outputs, tuple(
                        template_direct_use_budget_assessment(original, row) for row in optical_original_outputs),
                        guarded_optical_intervals)
                    or not guarded_optical_intervals or guarded_optical_intervals != strip_protection.intervals
                    or not (resized := measured_strip_windows(scan, original, optical_original_outputs,
                                                               intervals=guarded_optical_intervals,
                                                               context=cross_context,
                                                               replay_source=placement.source_scan_geometry)[1])
                    or covered_strip_rows(scan, placement, resized, guarded_optical_intervals) != outputs
                    or tuple(template_direct_use_budget_assessment(placement, row) for row in outputs) != budgets):
                return unavailable(PhaseMemberOutputGap.OUTPUT_PREREQUISITE_UNAVAILABLE,
                    "strip output lost an independent measured cell or original projection")
        elif cross_context is not None and cross_context.terminal_protection is not None:
            from .template_output import template_direct_use_budget_assessment

            terminal = cross_context.terminal_protection
            if (source_reconciliation is not None or native_output is not None or placement is None
                    or not optical_original_outputs or len(outputs) != fit.template.count
                    or any(not output.source_authority_supported for output in outputs)
                    or raster_axis_coverage is not None or measured_optical_windows is not None
                    or optical_compartment_protection is not None or optical_ordinal_protection is not None
                    or resolved_guarded_optical_intervals or scoped_optical_coverage is not None
                    or guarded_scene_aperture_faces or direct.aperture_domain_required_role_indices
                    or terminal.intervals != guarded_optical_intervals
                    or terminal.cover(placement, optical_original_outputs) != outputs
                    or tuple(template_direct_use_budget_assessment(placement, output) for output in outputs) != budgets):
                return unavailable(PhaseMemberOutputGap.OUTPUT_PREREQUISITE_UNAVAILABLE,
                    'terminal protection lost an original scanner edge, measured aperture or visible photo')
        elif native_output is not None:
            if native_output.state != EvidenceState.SUPPORTED:
                return unavailable(PhaseMemberOutputGap.OUTPUT_UNAVAILABLE,
                    'qualified phase member lacks complete safe output')
        elif (placement is None or len(outputs) != placement.output_slot_count
                or any(not output.source_authority_supported for output in outputs)
                or cross_context is None):
            return unavailable(PhaseMemberOutputGap.OUTPUT_PREREQUISITE_UNAVAILABLE,
                'qualified phase member lacks complete safe output')
        elif bracketed_protection is not None:
            from .native_compartment_output import _cover_measured_intervals
            from .template_bracketed_output import BracketedProtection, InteriorScanProtection, TransverseScanProtection
            from .template_output import template_direct_use_budget_assessment

            if (not isinstance(bracketed_protection, (BracketedProtection, InteriorScanProtection, TransverseScanProtection))
                    or not bracketed_protection.supports(cross_context, width, fit)
                    or direct.aperture_domain_required_role_indices or source_reconciliation is not None
                    or separated_protection is not None or guarded_scene_aperture_faces
                    or raster_axis_coverage is not None or measured_optical_windows is not None
                    or optical_compartment_protection is not None or optical_ordinal_protection is not None
                    or resolved_guarded_optical_intervals or scoped_optical_coverage is not None
                    or placement.enclosing_support_aperture_authority.state == EvidenceState.CONTRADICTED
                    or not bracketed_protection.contains_scan(guarded_optical_intervals)
                    or not bracketed_protection.preserves_originals(placement, optical_original_outputs,
                        tuple(template_direct_use_budget_assessment(placement, x) for x in optical_original_outputs))
                    or _cover_measured_intervals(placement, optical_original_outputs, guarded_optical_intervals) != outputs
                    or tuple(template_direct_use_budget_assessment(placement, output) for output in outputs) != budgets):
                return unavailable(PhaseMemberOutputGap.OUTPUT_PREREQUISITE_UNAVAILABLE,
                    'bracketed output lost its measured dimensions, original obligations or visible scan')
        elif raster_axis_coverage is not None:
            from .template_raster_axis_coverage import (
                plan_raster_axis_coverage, plan_scanner_stock_axis_coverage, raster_axis_output_footprint,
            )
            from .template_output import template_direct_use_budget_assessment
            extent = raster_axis_coverage.source_extent
            scanner_stock = raster_axis_coverage.scanner_stock
            expected = (plan_raster_axis_coverage(placement, phase, extent) if scanner_stock is None else
                        plan_scanner_stock_axis_coverage(placement, phase, extent, scanner_stock))
            if raster_member is not None:
                from .template_raster_axis_coverage import RasterAxisProjection
                bound = (isinstance(raster_member, RasterAxisProjection)
                         and raster_member.coverage == raster_axis_coverage
                         and raster_member.matches_projection(placement, outputs))
            else:
                bound = all(raster_axis_output_footprint(placement, output, raster_axis_coverage) == output
                            for output in outputs)
            if (direct.aperture_domain_required_role_indices
                    or source_reconciliation is None
                    or source_reconciliation.lane_ids != (placement.lane_id,)
                    or placement.source_scan_geometry != cross_context.initial_source_scan_geometry
                    or cross_context.competition.status != CrossFitStatus.UNRESOLVED
                    or cross_context.competition.aperture_aspect_ratio_authority.blocks_cross_resolution
                    or expected != raster_axis_coverage
                    or not bound
                    or any(template_direct_use_budget_assessment(placement, output) != budget
                           for output, budget in zip(outputs, budgets, strict=True))):
                return unavailable(PhaseMemberOutputGap.OUTPUT_PREREQUISITE_UNAVAILABLE,
                    'whole-axis output does not cover its independently established Frame intervals')
        elif measured_optical_windows is not None and optical_original_outputs:
            from .native_compartment_output import cover_registered_optical_compartments
            from .output_model import OutputBoundaryUse
            from .template_output import template_direct_use_budget_assessment

            competition = cross_context.competition
            if (direct.aperture_domain_required_role_indices
                    or source_reconciliation is None or source_reconciliation.lane_ids != (placement.lane_id,)
                    or placement.lane_id != measured_optical_windows.lane_id
                    or placement.width_axis != measured_optical_windows.width_axis
                    or placement.cross_fit.boundary_use != OutputBoundaryUse.ENCLOSING_SUPPORT_PAIR
                    or placement.enclosing_support_aperture_authority.state != EvidenceState.SUPPORTED
                    or placement.source_scan_geometry != cross_context.initial_source_scan_geometry
                    or competition.status != CrossFitStatus.RESOLVED
                    or competition.aperture_aspect_ratio_authority.blocks_cross_resolution
                    or cover_registered_optical_compartments(placement, optical_original_outputs,
                        measured_optical_windows.intervals, measured_optical_windows.projection,
                        measured_optical_windows.native_aperture_intervals) != outputs
                    or tuple(template_direct_use_budget_assessment(placement, output) for output in outputs) != budgets):
                return unavailable(PhaseMemberOutputGap.OUTPUT_PREREQUISITE_UNAVAILABLE,
                    'optical windows lost an independently measured photo, original fit or fixed crop')
        elif scoped_optical_coverage is not None and optical_original_outputs:
            from .native_compartment_output import _cover_measured_intervals
            from .native_neighboring_output import neighboring_context_supported
            from .output_model import OutputBoundaryUse
            from .template_output import template_direct_use_budget_assessment

            competition = cross_context.competition
            neighboring = scoped_optical_coverage.neighboring is not None
            if (direct.aperture_domain_required_role_indices
                    or source_reconciliation is None or source_reconciliation.lane_ids != (placement.lane_id,)
                    or placement.cross_fit.boundary_use != OutputBoundaryUse.APERTURE_PAIR
                    or placement.source_scan_geometry != cross_context.initial_source_scan_geometry
                    or competition.status != CrossFitStatus.UNRESOLVED
                    or neighboring and not neighboring_context_supported(phase, width, cross_context, placement,
                                                                        optical_original_outputs)
                    or not neighboring and (competition.failure_kind != CrossFailureKind.NON_EQUIVALENT_FITS
                        or competition.runner_up is None or competition.runner_up.boundary_use != OutputBoundaryUse.APERTURE_PAIR)
                    or competition.aperture_aspect_ratio_authority.blocks_cross_resolution
                    or _cover_measured_intervals(placement, optical_original_outputs, scoped_optical_coverage.intervals) != outputs
                    or tuple(template_direct_use_budget_assessment(placement, output) for output in outputs) != budgets):
                return unavailable(PhaseMemberOutputGap.OUTPUT_PREREQUISITE_UNAVAILABLE,
                    'scoped original scan rails do not protect every independent native photo window')
        elif resolved_guarded_optical_intervals and optical_original_outputs:
            from .native_signed_seam import cover_resolved_intervals
            from .native_guarded_scene_aperture import guarded_scene_aperture_supports
            from .output_model import OutputBoundaryUse
            from .template_output import template_direct_use_budget_assessment

            competition = cross_context.competition
            signed = signed_stock_cross_supported(optical_adjacency, width, cross_context)
            if (bool(direct.aperture_domain_required_role_indices) != guarded_scene_aperture_supports(
                        fit, direct, guarded_scene_aperture_faces)
                    or source_reconciliation is None or source_reconciliation.lane_ids != (placement.lane_id,)
                    or placement.cross_fit.boundary_use != OutputBoundaryUse.APERTURE_PAIR
                    or placement.source_scan_geometry != cross_context.initial_source_scan_geometry
                    or competition.status != CrossFitStatus.UNRESOLVED
                    or not signed and (optical_adjacency is not None
                        or competition.failure_kind != CrossFailureKind.LONGITUDINAL_PROJECTION_AUTHORITY_UNAVAILABLE)
                    or competition.aperture_aspect_ratio_authority.blocks_cross_resolution
                    or cover_resolved_intervals(placement, optical_original_outputs, resolved_guarded_optical_intervals,
                                                optical_adjacency if signed_seam_checked else None) != outputs
                    or tuple(template_direct_use_budget_assessment(placement, output) for output in outputs) != budgets):
                return unavailable(PhaseMemberOutputGap.OUTPUT_PREREQUISITE_UNAVAILABLE,
                    'resolved phase windows require every original guarded photo interval')
        elif optical_original_outputs:
            from .native_compartment_output import _cover_measured_intervals, cover_optical_compartments, cover_optical_ordinal_output
            from .native_guarded_scene_aperture import guarded_scene_aperture_supports
            from .output_model import OutputBoundaryUse
            from .template_output import template_direct_use_budget_assessment

            competition = cross_context.competition
            registered_cross = (competition.status == CrossFitStatus.RESOLVED
                and cross_context.membership_projection_complete and not cross_context.local_refinements_closed
                and cross_context.membership_state == MembershipState.COMPLETE
                and all(state == MembershipState.COMPLETE for state in cross_context.membership_scope_states))
            variable_cross = (competition.status == CrossFitStatus.UNRESOLVED
                and competition.failure_kind == CrossFailureKind.NON_EQUIVALENT_FITS
                and competition.runner_up is not None
                and competition.runner_up.boundary_use == OutputBoundaryUse.APERTURE_PAIR
                and placement.enclosing_support_aperture_authority.state != EvidenceState.CONTRADICTED
                and optical_compartment_protection is not None and optical_compartment_protection.stock_origin is not None)
            reconciled = (source_reconciliation is not None and source_reconciliation.lane_ids == (placement.lane_id,))
            exact_guard = (bool(guarded_optical_intervals) and registered_cross and source_reconciliation is None
                and len(guarded_optical_intervals) == placement.output_slot_count
                and len(optical_original_outputs) == placement.output_slot_count)
            if exact_guard:
                covered = _cover_measured_intervals(placement, optical_original_outputs, guarded_optical_intervals)
            else:
                covered = (cover_optical_compartments(placement, optical_original_outputs, optical_compartment_protection)
                    if optical_ordinal_protection is None else
                    cover_optical_ordinal_output(placement, optical_original_outputs, optical_ordinal_protection))
            qualified_scene_faces = exact_guard and guarded_scene_aperture_supports(fit, direct, guarded_scene_aperture_faces)
            if separated_protection is None:
                own_source = placement.source_scan_geometry == cross_context.initial_source_scan_geometry
            else:
                own_source = (exact_guard and not direct.aperture_domain_required_role_indices
                    and separated_protection.supports(cross_context)
                    and placement.source_scan_geometry == cross_context.source_scan_geometry
                    and separated_protection.contains_scan(guarded_optical_intervals)
                    and separated_protection.preserves_originals(placement, optical_original_outputs,
                        tuple(template_direct_use_budget_assessment(placement, x) for x in optical_original_outputs)))
            if (bool(direct.aperture_domain_required_role_indices) != qualified_scene_faces
                    or not (reconciled or exact_guard)
                    or placement.cross_fit.boundary_use != OutputBoundaryUse.APERTURE_PAIR
                    or not own_source
                    or competition.aperture_aspect_ratio_authority.blocks_cross_resolution
                    or not (registered_cross or variable_cross)
                    or not covered or covered != outputs
                    or tuple(template_direct_use_budget_assessment(placement, output) for output in outputs) != budgets):
                return unavailable(PhaseMemberOutputGap.OUTPUT_PREREQUISITE_UNAVAILABLE,
                    'optical protection does not cover every original photo compartment and output requirement')
        elif cross_context.competition.status != CrossFitStatus.RESOLVED:
            return unavailable(PhaseMemberOutputGap.CROSS_UNRESOLVED,
                'qualified phase member lacks complete safe output')
        elif (not cross_context.membership_projection_complete or not cross_context.local_refinements_closed
                or cross_context.membership_state != MembershipState.COMPLETE
                or any(state != MembershipState.COMPLETE for state in cross_context.membership_scope_states)):
            return unavailable(PhaseMemberOutputGap.CROSS_MEMBERSHIP_INCOMPLETE,
                'registered Cross results do not close every original membership and local refinement scope')
        elif placement.enclosing_support_aperture_authority.state == EvidenceState.CONTRADICTED:
            return unavailable(PhaseMemberOutputGap.ENCLOSING_APERTURE_CONFLICT,
                'qualified output lacks its own aperture-domain authority')
        elif direct.aperture_domain_required_role_indices:
            aperture = assess_direct_role_aperture_domain_authority(fit, cross_context.competition.best, direct)
            if aperture.state != EvidenceState.SUPPORTED:
                return unavailable(PhaseMemberOutputGap.APERTURE_DOMAIN_UNAVAILABLE,
                    'qualified output lacks its own aperture-domain authority', aperture)
        else:
            aperture = None
        budget_supported = native_output is not None or all(
            budget.state == EvidenceState.SUPPORTED for budget in budgets)
        return IndependentGeometryCheck(True, relation_count,
            None if budget_supported else PhaseMemberOutputGap.OUTPUT_BUDGET_UNAVAILABLE,
            None if budget_supported else 'qualified phase member lacks complete safe output',
            None if native_output is not None else aperture,
            geometry_supported=True, budget_supported=budget_supported)
    return IndependentGeometryCheck(qualified, relation_count)


def assert_independent_output_geometry(**inputs):
    """Historical callers keep explicit gaps and require every positive check."""
    checked = inspect_independent_output_geometry(**inputs)
    if checked.gap is not None:
        raise ValueError(checked.detail)
    return checked.relation_count
