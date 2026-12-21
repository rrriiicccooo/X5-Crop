"""Register the finite template inputs for one already measured lane."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, replace
import math

from ...domain import EvidenceState, FiniteInterval, ObservationId, PositiveInterval
from ...run_local_identity import source_identity_scope
from .boundary_fitting import (
    BoundaryFamilyFit,
    BoundaryTransitionIndex,
    complete_boundary_family_proposal,
    fit_boundary_family,
    fit_format_bound_boundary_observation,
    fit_registered_native_path,
)
from .measurement_model import PhotoBoundaryMeasurementSet
from .template_measurement_plan_model import MAX_CROSS_REGISTERED_RUNS_PER_ROLE
from .model import (
    BoundaryAxis,
    BoundaryRole,
    MINIMUM_INDEPENDENT_SUPPORT_REGIONS,
    PHOTO_BOUNDARY_MEASUREMENT_SPEC,
    QueryPurpose,
    independent_spatial_support_count,
)
from .output_model import SharedStripDirection
from .observation_types import BasicAxisProfile, ProfileRun
from .line_observations import (
    BoundaryFamilyFitReceipt,
    CompleteTransitionLineEvaluation,
    ConstrainedLineFitReceipt,
    PhotoBoundaryObservation,
    RobustLineFitReceipt,
)
from .robust_line_fit import physical_line_region
from .physical_identity import physical_fact_id, physical_observation_id
from .template_family_membership import (
    MAXIMUM_MEMBERSHIP_VISITS, MembershipAnchorPolicy, MembershipAtom, MembershipFitBudget, MembershipProjectionCoverage,
    MembershipReceipt, MembershipState, MembershipTransition, NativeMembershipFitPrefix, enumerate_membership_scope,
    membership_fit_batch_admitted, new_membership_groups,
    _identity_memory_plan, _ALTERNATIVE_ANCHOR_CACHE_BYTES, membership_scratch_forecast,
)
from .source_geometry import SourceScanGeometry
from .coherent_cross_roles import CoherentCrossRoleWork, project_coherent_cross_roles
from .template_cross_model import (
    CrossAnchorCompetition,
    CrossBoundaryFamilyFailureKind,
    CrossBoundaryFamilyResolution,
    CrossBoundaryFamilyUse,
    CrossEvidence,
    CrossRoleBinding,
)
from .template_cross_longitudinal import covers_all_template_domains
from .template_model import TemplateSpec
from .template_photo_support import (
    NegativePhotoSupportReuse, PhotoDomainSupportWork, native_photo_support_domains,
    photo_domain_support_candidate,
)
from .template_photo_frame_measurement import PhotoFrameMeasurementScope, PhotoFrameMeasurementView
from .native_photo_peak_association import (
    NativePhotoPeakAssociation, native_photo_peak_coverage_retention_indices,
    native_photo_peak_unrepresented_paths,
    validate_native_photo_peak_association,
)


def _add(left: FiniteInterval, right: FiniteInterval) -> FiniteInterval:
    return FiniteInterval(
        left.minimum + right.minimum,
        left.maximum + right.maximum,
    )


def _native_position_projection_work(
    observation: PhotoBoundaryObservation | None,
) -> tuple[int, int]:
    """Return the charge for one actual native-position projection call."""
    if observation is None or observation.physical_line_region is None:
        return 0, 0
    return 1, len(observation.physical_line_region.vertices)


def native_position_projection_work_bound(call_count: int, vertex_count: int) -> int:
    """Return the conservative work bound for native position projections."""
    if (
        type(call_count) is not int
        or call_count < 0
        or type(vertex_count) is not int
        or vertex_count < 0
    ):
        raise ValueError("native position projection work counts must be non-negative integers")
    return 64 * call_count + 16 * vertex_count


def membership_projection_coverage(
    receipt: MembershipReceipt | None,
    observations: tuple[PhotoBoundaryObservation, ...],
    solver_bindings: tuple[CrossRoleBinding, ...],
    *,
    physically_refuted=(),
) -> tuple[MembershipProjectionCoverage, ...] | None:
    """Account for every searched interpretation without fitting or choosing it.

    COMPLETE is a search/batch receipt. A numerically unavailable union or an
    unsearched scope cannot disappear when output selection consumes it.
    """
    if receipt is None or receipt.state != MembershipState.COMPLETE or any(
        scope.state != MembershipState.COMPLETE
        for scope in receipt.scopes
    ):
        return None
    if not physically_refuted and any(scope.anchor_policy == MembershipAnchorPolicy.ALTERNATIVES
            and not scope.has_only_anchored_maximal_groups for scope in receipt.scopes):
        return None
    from .native_photo_material_membership import NativePhotoMaterialGroupRefutation
    if any(not isinstance(proof,NativePhotoMaterialGroupRefutation) for proof in physically_refuted):
        raise TypeError('unanchored alternatives require explicit original material counterevidence')
    refs = {proof.coverage_key for proof in physically_refuted}
    if len(refs)!=len(physically_refuted):
        raise ValueError('membership projection repeated material counterevidence')
    by_id = {item.observation_id: item for item in observations}
    represented = {}
    raw_keys = {}
    for binding in solver_bindings:
        observation = by_id.get(binding.observation_id)
        if observation is not None and binding.has_independent_spatial_support:
            raw = raw_keys.get(observation.observation_id)
            if raw is None:
                raw = frozenset(observation.transition_ids)
                if len(raw) != len(observation.transition_ids):
                    return None
                raw_keys[observation.observation_id] = raw
            represented.setdefault((binding.role, raw), []).append(binding.observation_id)
    # Only the complete literal set and role identify the union. Keep all
    # solver alternatives and reuse its sorted proof for every matching group.
    represented = {key: (tuple(sorted(key[1], key=str)), tuple(sorted(identities, key=str)))
                   for key, identities in represented.items()}
    coverage = []
    reduction = receipt.rim_reduction
    for index, scope in enumerate(receipt.scopes):
        anchors = set(scope.anchor_observation_ids)
        interpretations = scope.maximal_member_groups if reduction is None else reduction.projected_groups[index]
        for members in interpretations:
            if any(identity not in by_id for identity in members):
                return None
            raw = frozenset(transition for identity in members for transition in by_id[identity].transition_ids)
            match = represented.get((scope.role, raw))
            if not match:
                return None
            union, identities = match
            if scope.anchor_policy==MembershipAnchorPolicy.ALTERNATIVES and not anchors.intersection(members):
                key=scope.parent_family_id,scope.role,members,union
                if key not in refs:
                    return None
                refs.remove(key)
            coverage.append(MembershipProjectionCoverage(scope.parent_family_id, scope.role, members, union, identities))
    return tuple(coverage) if not refs else None


def project_cross_solver_bindings(
    bindings: tuple[CrossRoleBinding, ...],
) -> tuple[CrossRoleBinding, ...]:
    """Project the full ledger to independently supported solver lines.

    One-region fragments remain registered for family proof and diagnostics.
    Background-unknown two-region lines remain inputs: spatial support does
    not grant photo-role authority.
    """

    return tuple(item for item in bindings if item.has_independent_spatial_support)


def photo_domain_support_work_plan(
    base, *, fit, sequence_edges, top_measurement, bottom_measurement,
    maximum_assessments, maximum_temporary_bytes,maximum_work_units=None,
):
    """Plan from full immutable cardinalities before native value access."""
    if fit is None:
        return None
    bindings = (*base.top_bindings,*base.bottom_bindings)
    if any(binding.photo_domain_support is not None for binding in bindings):
        raise ValueError('photo-local support requires the original complete registration')
    weak = tuple(binding for binding in bindings
        if binding.evidence == CrossEvidence.DIRECT
        and (not binding.role_authorized or binding.independent_support_region_count < 3))
    if not weak:
        return None
    weak_ids = {binding.observation_id for binding in weak}
    originals = tuple(observation for observation in base.observations if observation.observation_id in weak_ids)
    vertex_bound = sum((0 if edge.physical_line_region is None else len(edge.physical_line_region.vertices))
        + (0 if edge.sequence_connection_constraint is None else
           2*len(edge.sequence_connection_constraint.trace_coordinates_px)) for edge in sequence_edges)
    measurements = top_measurement,bottom_measurement
    return PhotoDomainSupportWork(len(weak),fit.template.count,len(sequence_edges),vertex_bound,
        sum(len(measurement.transitions) for measurement in measurements),
        sum(len(observation.transition_ids) for observation in originals),
        sum(len(measurement.query.trace_positions_px) for measurement in measurements),
        maximum_assessments,maximum_temporary_bytes,
        cross_vertex_visit_bound=sum(len(observation.transition_ids)
            *(1+(0 if observation.physical_line_region is None else len(observation.physical_line_region.vertices)))
            for observation in originals),maximum_work_units=maximum_work_units)


def apply_native_photo_domain_support(
    base, *, fit, direct, sequence_edges, top_measurement, bottom_measurement,
    source_extent, width_axis, maximum_assessments, maximum_temporary_bytes,maximum_work_units=None,
    preparation=None, member_key=None,
):
    """Qualify original families inside every independently measured Frame.

    All candidate-independent observations and families remain registered.
    The complete metadata batch is admitted before texture values or native
    projections are consumed; no favorable observation prefix is exposed.
    """
    if fit is None or direct is None:
        return base
    planning = (4*len(sequence_edges)+2*len(base.observations)
        +len(top_measurement.query.trace_positions_px)+len(bottom_measurement.query.trace_positions_px))
    if maximum_work_units is not None and maximum_work_units < planning:
        # This optional stage has not started. Preserve the full original
        # path when even its complete metadata planning cannot be admitted.
        return base
    work = photo_domain_support_work_plan(base,fit=fit,sequence_edges=sequence_edges,
        top_measurement=top_measurement,bottom_measurement=bottom_measurement,
        maximum_assessments=maximum_assessments,maximum_temporary_bytes=maximum_temporary_bytes,
        maximum_work_units=maximum_work_units)
    if work is None:
        return base
    reuse_check_work = (4 + work.frame_count * (4 + 4 * work.observation_count
        + work.transition_reference_count + work.cross_vertex_visit_bound))
    may_check_parent = (preparation is not None and member_key is not None
        and preparation.owns(sequence_edges, top_measurement, bottom_measurement)
        and work.planned_assessment_count <= work.maximum_assessments
        and work.peak_temporary_byte_bound <= work.maximum_temporary_bytes
        and (maximum_work_units is None
             or work.native_domain_work_unit_bound + reuse_check_work <= maximum_work_units))
    if work.bound_exceeded and not may_check_parent:
        return replace(base, photo_domain_support_work=work)
    if may_check_parent:
        work = replace(work, reuse_check_work_units=reuse_check_work)
    domains = native_photo_support_domains(fit, direct, sequence_edges,
        source_extent=source_extent, width_axis=width_axis)
    if not domains:
        return replace(base,photo_domain_support_work=work)
    weak_ids = {binding.observation_id for binding in (*base.top_bindings,*base.bottom_bindings)
        if binding.evidence == CrossEvidence.DIRECT
        and (not binding.role_authorized or binding.independent_support_region_count < 3)}
    originals = tuple(observation for observation in base.observations if observation.observation_id in weak_ids)
    if may_check_parent and len(originals) == work.observation_count:
        parent = preparation.rejection(domains, originals)
        if parent is not None:
            reuse = NegativePhotoSupportReuse(parent.scope_id, parent.record_ordinal,
                parent.frame.ordinal, parent.missing_count)
            return replace(base, photo_domain_support_work=replace(
                work, native_domains_available=True, negative_reuse=reuse))
    if work.bound_exceeded:
        return replace(base, photo_domain_support_work=work)
    measurements = {BoundaryRole.TOP: top_measurement, BoundaryRole.BOTTOM: bottom_measurement}
    transitions = {role: {point.transition_id: point for point in measurement.transitions}
                   for role, measurement in measurements.items()}
    proofs = {}
    checks = []
    for observation in originals:
        proof = photo_domain_support_candidate(observation, measurements[observation.role], domains,
            transitions_by_id=transitions[observation.role])
        if proof is not None and proof.supported:
            proofs[observation.observation_id] = proof
        if may_check_parent:
            checks.append(None if proof is None else proof.frame_support)
    if may_check_parent and not proofs and len(originals) == work.observation_count:
        preparation.record(member_key, domains, originals, checks)
    work = replace(work,native_domains_available=True,qualified_observation_count=len(proofs))
    def attach(items):
        return tuple(replace(binding,photo_domain_support=proofs[binding.observation_id])
            if binding.observation_id in proofs else binding for binding in items)
    return replace(base,top_bindings=attach(base.top_bindings),bottom_bindings=attach(base.bottom_bindings),
        photo_domain_support_work=work)


def validate_cross_line_provenance(
    observations: tuple[PhotoBoundaryObservation, ...],
    bindings: tuple[CrossRoleBinding, ...],
) -> None:
    """A binding must preserve its measured joint region and raw departures."""
    by_id = {binding.observation_id: binding for binding in bindings}
    for observation in observations:
        binding = by_id.get(observation.observation_id)
        if binding is None or any(
            getattr(binding, field) != getattr(observation, field)
            for field in ('physical_line_region', 'trace_coordinates_px', 'trace_position_intervals_px')
        ):
            raise ValueError("Cross binding changed its measured line region or raw support")


def validate_cross_anchor_competitions(competitions, observations):
    """Keep every candidate anchor tied to its original measured support."""
    if (not isinstance(competitions, tuple)
            or any(not isinstance(item, CrossAnchorCompetition) for item in competitions)):
        raise TypeError('Cross anchor competitions require their typed original ledger')
    if not competitions:
        return
    by_id = {item.observation_id: item for item in observations}
    for competition in competitions:
        if any(identity not in by_id for identity in competition.member_observation_ids):
            raise ValueError('Cross anchor competition lost an original observation')
        expected = tuple(identity for identity in competition.member_observation_ids
                         if by_id[identity].independent_support_region_count >= MINIMUM_INDEPENDENT_SUPPORT_REGIONS)
        if expected != competition.anchor_observation_ids:
            raise ValueError('Cross anchor competition changed its independent anchor candidates')


def validate_global_cross_family_uses(families) -> None:
    """Native path-retaining families require their complete photo parent."""
    if any(family.use == CrossBoundaryFamilyUse.CANONICAL_COVERAGE_RETENTION for family in families):
        raise ValueError('native coverage retention requires its complete scoped path parents')


def validate_cross_family_provenance(
    families: tuple[CrossBoundaryFamilyResolution, ...],
    observations: dict[ObservationId, tuple[BoundaryRole, tuple[ObservationId, ...]]],
    binding_families: dict[ObservationId, tuple[str, ...]],
    *, anchor_competitions: tuple[CrossAnchorCompetition, ...] = (),
) -> None:
    """Bind complete family unions and conditional permission to measured atoms."""

    if len({item.family_id for item in families}) != len(families):
        raise ValueError("cross boundary families must be registered once")
    if len({(item.role, item.use, item.member_observation_ids) for item in families}) != len(families):
        raise ValueError("cross boundary family members were registered twice")
    complete_family_evaluations(families)
    conditional_outputs = {
        identity for family in families
        if family.use == CrossBoundaryFamilyUse.CONDITIONAL_PROPOSAL
        for identity in family.final_observation_ids
    }
    known = dict(observations)
    expected: dict[ObservationId, set[str]] = {}
    by_id = {family.family_id: family for family in families}
    competitions = {item.competition_id: item for item in anchor_competitions}
    if len(competitions) != len(anchor_competitions) or set(competitions).intersection(by_id):
        raise ValueError('Cross anchor competitions changed their independent parent identities')
    for competition in anchor_competitions:
        for identity, transitions in zip(competition.member_observation_ids,
                                          competition.member_transition_groups, strict=True):
            if identity in conditional_outputs or observations.get(identity) != (competition.role, transitions):
                raise ValueError('Cross anchor competition lost its canonical measured atoms')
    for family in families:
        conditional = family.use == CrossBoundaryFamilyUse.CONDITIONAL_PROPOSAL
        for parent_id in family.membership_parent_family_ids:
            parent = by_id.get(parent_id)
            if (
                parent is None or parent.membership_parent_ids
                or parent.use != CrossBoundaryFamilyUse.CONDITIONAL_PROPOSAL
                or parent.state != EvidenceState.UNAVAILABLE or parent.role != family.role
                or not set(family.member_observation_ids).issubset(parent.member_observation_ids)
            ):
                raise ValueError("membership proposal lost its unresolved whole-atom parent")
        for parent_id in family.membership_parent_competition_ids:
            parent = competitions.get(parent_id)
            if (parent is None or parent.role != family.role
                    or not set(family.member_observation_ids).issubset(parent.member_observation_ids)):
                raise ValueError('membership proposal lost its complete alternative-anchor parent')
        coverage_retained = family.use == CrossBoundaryFamilyUse.CANONICAL_COVERAGE_RETENTION
        if (family.use == CrossBoundaryFamilyUse.CANONICAL_REGISTRATION
                and family.state == EvidenceState.SUPPORTED and any(
            identity in observations and identity not in family.final_observation_ids
            for identity in family.member_observation_ids
        )):
            raise ValueError("canonical cross family did not consume its members")
        for identity, transitions in zip(
            family.member_observation_ids, family.member_transition_groups,
        ):
            fact = (family.role, transitions)
            if conditional and (
                identity not in observations or identity in conditional_outputs
            ):
                raise ValueError("conditional cross family lost its canonical atom")
            if coverage_retained and (
                identity not in observations or identity in conditional_outputs
            ):
                raise ValueError('native coverage retention lost an original canonical member')
            if identity in known and known[identity] != fact:
                raise ValueError("cross family changed a member transition group")
            known[identity] = fact
        for identity in family.final_observation_ids:
            if identity not in observations:
                raise ValueError("cross family lost its final observation")
            if family.state == EvidenceState.SUPPORTED and observations[identity] != (
                family.role, family.member_transition_ids,
            ):
                raise ValueError("cross family discarded a measured transition")
            if conditional:
                expected.setdefault(identity, set()).add(family.family_id)
    if any(
        tuple(sorted(expected.get(identity, ()))) != refs
        for identity, refs in binding_families.items()
    ) or not set(expected).issubset(binding_families):
        raise ValueError("cross binding changed conditional family permission")


def complete_family_evaluations(
    families: tuple[CrossBoundaryFamilyResolution, ...],
) -> tuple[CompleteTransitionLineEvaluation, ...]:
    """Count each evaluated full raw union once across permission records."""
    receipts: dict[tuple[BoundaryRole, tuple[ObservationId, ...]], BoundaryFamilyFitReceipt] = {}
    for family in families:
        key = (family.role, family.member_transition_ids)
        if key in receipts and receipts[key] != family.refit_receipt:
            raise ValueError("cross family changed a cached complete-union evaluation")
        receipts[key] = family.refit_receipt
    return tuple(
        receipt.constrained_evaluation for receipt in receipts.values()
        if receipt.constrained_evaluation is not None
    )


def cross_membership_parents(families, anchor_competitions=()):
    """One original measured universe for search, memory and strict replay."""
    return tuple((family.family_id, family, MembershipAnchorPolicy.FIXED_ALL)
                 for family in families if not family.membership_parent_ids
                 and family.use == CrossBoundaryFamilyUse.CONDITIONAL_PROPOSAL
                 and family.state == EvidenceState.UNAVAILABLE) + tuple(
        (item.competition_id, item, MembershipAnchorPolicy.ALTERNATIVES)
        for item in anchor_competitions)


def validate_membership_registration(
    receipt: MembershipReceipt | None, families: tuple[CrossBoundaryFamilyResolution, ...],
    atoms: dict[ObservationId, MembershipAtom], roles: dict[ObservationId, BoundaryRole],
    run_counts: dict[BoundaryRole, int],
    refinement_observation_ids: frozenset[ObservationId],
    fit_attempt_count: int,
    *, anchor_competitions: tuple[CrossAnchorCompetition, ...] = (),
    native_path_fits: tuple[NativePhotoPathFit, ...] = (),
) -> None:
    """Bind the frozen search universe, all interpretations and preflight counts."""
    added = tuple(family for family in families if family.membership_parent_ids)
    if receipt is None:
        if added:
            raise ValueError("membership families require their complete search receipt")
        return
    original = tuple(family for family in families if not family.membership_parent_ids)
    frozen = set(receipt.original_observation_ids)
    outputs = {identity for family in added for identity in family.final_observation_ids}
    if frozen != set(atoms) - outputs - refinement_observation_ids:
        raise ValueError("membership search changed its frozen observations")
    original_fit_count = sum(run_counts.values()) + len(native_path_fits) + len({
        (family.role, family.member_transition_ids) for family in original})
    membership_fit_count = len({(family.role, family.member_transition_ids) for family in added})
    refinement_fit_count = fit_attempt_count - original_fit_count - membership_fit_count
    if not len(refinement_observation_ids) <= refinement_fit_count <= sum(run_counts.values()):
        raise ValueError("membership phase provenance disagrees with actual refinement work")
    parents = {identity: (parent, policy)
               for identity, parent, policy in cross_membership_parents(original, anchor_competitions)}
    if set(parents) != {scope.parent_family_id for scope in receipt.scopes}:
        raise ValueError("membership search omitted an unresolved family")
    for scope in receipt.scopes:
        parent, policy = parents[scope.parent_family_id]
        anchors = tuple(key for key in parent.member_observation_ids
                        if atoms[key].independent_support_region_count >= MINIMUM_INDEPENDENT_SUPPORT_REGIONS)
        if (
            scope.role != parent.role or scope.atom_count != len(parent.member_observation_ids)
            or scope.anchor_policy != policy
            or not set(parent.member_observation_ids).issubset(frozen)
            or scope.anchor_observation_ids != anchors
            or scope.raw_transition_count != len(parent.member_transition_ids)
            or any(not set(group).issubset(parent.member_observation_ids) for group in scope.maximal_member_groups)
        ):
            raise ValueError("membership scope changed its indivisible measured atoms")
    if receipt.state == MembershipState.SEARCH_BOUND_EXCEEDED:
        if added:
            raise ValueError("incomplete membership enumeration emitted a proposal prefix")
        return
    existing = {(roles[key], atoms[key].transition_ids) for key in frozen}
    existing.update((family.role, family.member_transition_ids) for family in original)
    if receipt.rim_reduction is not None:
        original_groups = new_membership_groups(receipt.scopes, atoms, existing)
        original_budgets = _membership_union_counts(receipt.fit_budgets, original_groups,
                                                   receipt.scopes, receipt.source_raw_pool_sizes)
        if (membership_fit_batch_admitted(original_budgets, receipt.source_raw_pool_sizes)
                or any(atoms[key].independent_support_region_count != 1
                       for key, _ in receipt.rim_reduction.collisions)):
            raise ValueError("rim reduction requires a withheld batch and weak original atoms")
        del original_groups
    groups = new_membership_groups(receipt.scopes, atoms, existing, receipt.rim_reduction)
    expected_budgets = []
    for role in (BoundaryRole.TOP, BoundaryRole.BOTTOM):
        old = {family.member_transition_ids: family for family in original if family.role == role}
        path_count = sum(fit.role == role for fit in native_path_fits)
        expected_budgets.append(MembershipFitBudget(
            role, run_counts[role], len(old),
            path_count + sum(family.refit_receipt.constrained_evaluation is not None for family in old.values()),
            0, receipt.native_fit_prefix,
            original_native_path_fit_count=path_count))
    if _membership_union_counts(expected_budgets, groups, receipt.scopes,
                                receipt.source_raw_pool_sizes) != receipt.fit_budgets:
        raise ValueError("membership fit preflight changed original or proposed work")
    expected = groups if receipt.state == MembershipState.COMPLETE else {}
    actual = {(family.role, family.member_observation_ids, family.member_transition_ids): family.membership_parent_ids
              for family in added}
    if len(actual) != len(added) or actual != expected:
        raise ValueError("membership result lost a complete interpretation or emitted a withheld batch")


@dataclass(frozen=True)
class LocalCrossRefinementTraceSelection:
    trace_coordinate_px: int
    selected_transition_id: ObservationId | None
    ambiguous: bool

    def __post_init__(self) -> None:
        if (type(self.trace_coordinate_px) is not int or type(self.ambiguous) is not bool
                or self.selected_transition_id is not None and (
                    not isinstance(self.selected_transition_id, ObservationId) or self.ambiguous)):
            raise ValueError("local Cross trace decision is invalid")


@dataclass(frozen=True)
class LocalCrossRefinementScope:
    anchor: CrossRoleBinding
    query_id: str
    query_complete: bool
    trace_selections: tuple[LocalCrossRefinementTraceSelection, ...]
    covered_observation_ids: tuple[ObservationId, ...]
    fitted_observation: PhotoBoundaryObservation | None
    fitted_binding: CrossRoleBinding | None

    def __post_init__(self) -> None:
        selected = self.selected_transition_ids
        if (not self.query_id or type(self.query_complete) is not bool
                or len({x.trace_coordinate_px for x in self.trace_selections}) != len(self.trace_selections)
                or len(set(selected)) != len(selected)
                or len(set(self.covered_observation_ids)) != len(self.covered_observation_ids)
                or (self.fitted_observation is None) != (self.fitted_binding is None)
                or self.fitted_observation is not None and (
                    self.fitted_observation.observation_id != self.fitted_binding.observation_id
                    or not set(self.fitted_observation.transition_ids).issubset(selected))):
            raise ValueError("local Cross scope lost its complete input or fit")

    @property
    def selected_transition_ids(self) -> tuple[ObservationId, ...]:
        return tuple(x.selected_transition_id for x in self.trace_selections if x.selected_transition_id is not None)

    @property
    def can_register(self) -> bool:
        binding = self.fitted_binding
        return (binding is not None and binding.role_authorized
            and binding.full_direction_interval_degrees is not None
            and self.anchor.full_direction_interval_degrees is not None
            and max(binding.full_direction_interval_degrees.minimum, self.anchor.full_direction_interval_degrees.minimum)
                <= min(binding.full_direction_interval_degrees.maximum, self.anchor.full_direction_interval_degrees.maximum) + 1.0e-9)

    @property
    def closed_structural_rejection(self) -> bool:
        return (self.query_complete and bool(self.covered_observation_ids)
                and not any(item.ambiguous for item in self.trace_selections)
                and self.fitted_binding is not None and not self.can_register)


@dataclass(frozen=True)
class CrossRegistrationWorkReceipt:
    fit_attempt_count: int
    raw_observation_count: int
    local_fragment_count: int
    family_compatibility_evaluation_count: int = 0
    constrained_fit_attempt_count: int = 0
    constrained_fit_edge_count: int = 0
    constrained_fit_event_count: int = 0
    membership: MembershipReceipt | None = None
    local_refinement_scope_count: int = 0
    local_refinement_scopes: tuple[LocalCrossRefinementScope, ...] = ()
    photo_domain_support_work: PhotoDomainSupportWork | None = None
    native_position_projection_count: int = 0
    native_position_projection_vertex_count: int = 0
    coherent_role_work: CoherentCrossRoleWork | None = None

    @property
    def membership_cache_peak_temporary_bytes(self) -> int:
        return max((scope.cache_temporary_bytes for scope in self.membership.scopes), default=0) if self.membership else 0

    @property
    def photo_domain_support_peak_temporary_bytes(self) -> int:
        work = self.photo_domain_support_work
        return (0 if work is None or work.bound_exceeded or not work.native_domains_available
            else work.peak_temporary_byte_bound)

    @property
    def photo_domain_support_retained_bytes(self) -> int:
        work = self.photo_domain_support_work
        return 0 if work is None or not work.qualified_observation_count else work.retained_byte_bound

    @property
    def native_position_projection_work_bound(self) -> int:
        return native_position_projection_work_bound(
            self.native_position_projection_count,
            self.native_position_projection_vertex_count,
        )

    def __post_init__(self) -> None:
        if (
            any(type(value) is not int for value in (
                self.fit_attempt_count, self.raw_observation_count, self.local_fragment_count,
                self.family_compatibility_evaluation_count,
                self.constrained_fit_attempt_count, self.constrained_fit_edge_count,
                self.constrained_fit_event_count,
                self.local_refinement_scope_count,
                self.native_position_projection_count,
                self.native_position_projection_vertex_count,
            ))
            or not 0 <= self.local_fragment_count <= self.raw_observation_count <= self.fit_attempt_count
            or self.family_compatibility_evaluation_count < 0
            or not 0 <= self.constrained_fit_attempt_count <= self.fit_attempt_count
            or self.constrained_fit_edge_count < 0
            or self.constrained_fit_event_count < 0
            or self.local_refinement_scope_count < 0
            or self.native_position_projection_count < 0
            or self.native_position_projection_vertex_count < 0
            or len(self.local_refinement_scopes) > self.local_refinement_scope_count
            or any(not isinstance(scope, LocalCrossRefinementScope) for scope in self.local_refinement_scopes)
            or (self.constrained_fit_attempt_count == 0 and (
                self.constrained_fit_edge_count or self.constrained_fit_event_count
            ))
        ):
            raise ValueError("cross registration work receipt is invalid")
        if self.membership is not None and not isinstance(self.membership, MembershipReceipt):
            raise TypeError("cross registration requires typed membership work")
        if self.photo_domain_support_work is not None and not isinstance(self.photo_domain_support_work, PhotoDomainSupportWork):
            raise TypeError('Cross registration requires typed photo-local geometry work')
        if self.coherent_role_work is not None and not isinstance(self.coherent_role_work, CoherentCrossRoleWork):
            raise TypeError('Cross registration requires typed coherent role work')


@dataclass(frozen=True)
class NativePhotoPathFit:
    """One complete original path and its existing robust subset."""

    role: BoundaryRole
    path_index: int
    original_run_id: str
    transition_ids: tuple[ObservationId, ...]
    original_observation_id: ObservationId
    fitted_observation_id: ObservationId | None
    refit_receipt: BoundaryFamilyFitReceipt

    def __post_init__(self) -> None:
        if not isinstance(self.refit_receipt, BoundaryFamilyFitReceipt):
            raise TypeError("native photo path requires its original numerical receipt")
        evaluation = self.refit_receipt.constrained_evaluation
        if (
            self.role not in (BoundaryRole.TOP, BoundaryRole.BOTTOM)
            or type(self.path_index) is not int or self.path_index < 0
            or type(self.original_run_id) is not str or not self.original_run_id
            or not isinstance(self.original_observation_id, ObservationId)
            or self.fitted_observation_id is not None and (
                not isinstance(self.fitted_observation_id, ObservationId)
                or self.fitted_observation_id == self.original_observation_id)
            or any(not isinstance(identity, ObservationId) for identity in self.transition_ids)
            or tuple(sorted(set(self.transition_ids), key=str)) != self.transition_ids
            or not self.refit_receipt.robust_retained_transition_ids
            or not set(self.refit_receipt.robust_retained_transition_ids) < set(self.transition_ids)
            or evaluation is None or evaluation.work.input_point_count != len(self.transition_ids)
            or (evaluation.solution is None) != (self.fitted_observation_id is None)
        ):
            raise ValueError("native photo path fit lost its full raw set or its original run")


def _validate_native_photo_path_fits(fits, observations, bindings, families):
    if not isinstance(fits, tuple) or any(not isinstance(fit, NativePhotoPathFit) for fit in fits):
        raise TypeError("native photo path fits require their typed receipt tuple")
    if len({(fit.role, fit.path_index) for fit in fits}) != len(fits):
        raise ValueError("native photo path was fitted twice")
    constrained = {item.observation_id for item in observations
                   if isinstance(item.fit_receipt, ConstrainedLineFitReceipt)}
    if not constrained and not fits:
        return
    family_outputs = {identity for family in families if family.refit_receipt.constrained_evaluation is not None
                      for identity in family.final_observation_ids if identity in constrained}
    path_outputs = {fit.fitted_observation_id for fit in fits if fit.fitted_observation_id is not None}
    if (family_outputs & path_outputs or constrained != family_outputs | path_outputs
            or len(path_outputs) != sum(fit.fitted_observation_id is not None for fit in fits)):
        raise ValueError("constrained Cross observation lost its unique fitting evidence")
    if not fits:
        return
    by_id = {item.observation_id: item for item in observations}
    binding_by_id = {item.observation_id: item for item in bindings}
    for fit in fits:
        original = by_id.get(fit.original_observation_id)
        receipt = fit.refit_receipt
        if (original is None or original.role != fit.role
                or original.transition_ids != receipt.robust_retained_transition_ids
                or original.fit_receipt != receipt.robust_fit_receipt):
            raise ValueError("native photo path changed its original retained observation")
        if fit.fitted_observation_id is None:
            continue
        fitted = by_id[fit.fitted_observation_id]
        binding = binding_by_id[fit.fitted_observation_id]
        evaluation = receipt.constrained_evaluation
        expected = ConstrainedLineFitReceipt("physical_constraint_huber", evaluation.solution.cost,
                                             evaluation.solution.optimality_gap, evaluation.work)
        if (fitted.role != fit.role or fitted.transition_ids != fit.transition_ids
                or fitted.fit_receipt != expected or fitted.physical_line_region is None
                or fitted.independent_support_region_count != 3 or not fitted.source_spanning_continuous
                or not binding.role_authorized or binding.conditional_family_ids):
            raise ValueError("native photo path output lost its complete physical evidence")


@dataclass(frozen=True)
class RegisteredCrossEvidence:
    top_bindings: tuple[CrossRoleBinding, ...]
    bottom_bindings: tuple[CrossRoleBinding, ...]
    observations: tuple[PhotoBoundaryObservation, ...]
    fit_attempt_count: int
    registered_top_run_count: int | None = None
    registered_bottom_run_count: int | None = None
    family_resolutions: tuple[CrossBoundaryFamilyResolution, ...] = ()
    family_compatibility_evaluation_count: int = 0
    membership_receipt: MembershipReceipt | None = None
    local_refinement_scope_count: int = 0
    local_refinement_scopes: tuple[LocalCrossRefinementScope, ...] = ()
    photo_domain_support_work: PhotoDomainSupportWork | None = None
    native_position_projection_count: int = 0
    native_position_projection_vertex_count: int = 0
    coherent_role_work: CoherentCrossRoleWork | None = None
    anchor_competitions: tuple[CrossAnchorCompetition, ...] = ()
    native_path_fits: tuple[NativePhotoPathFit, ...] = ()

    @property
    def work_receipt(self) -> CrossRegistrationWorkReceipt:
        evaluations = (*complete_family_evaluations(self.family_resolutions),
                       *(fit.refit_receipt.constrained_evaluation for fit in self.native_path_fits))
        return CrossRegistrationWorkReceipt(
            fit_attempt_count=self.fit_attempt_count,
            raw_observation_count=len(self.observations),
            local_fragment_count=sum(
                item.independent_support_region_count < MINIMUM_INDEPENDENT_SUPPORT_REGIONS
                for item in self.observations
            ),
            family_compatibility_evaluation_count=(
                self.family_compatibility_evaluation_count
            ),
            constrained_fit_attempt_count=len(evaluations),
            constrained_fit_edge_count=sum(item.work.edge_count for item in evaluations),
            constrained_fit_event_count=sum(item.work.event_count for item in evaluations),
            membership=self.membership_receipt,
            local_refinement_scope_count=self.local_refinement_scope_count,
            local_refinement_scopes=self.local_refinement_scopes,
            photo_domain_support_work=self.photo_domain_support_work,
            native_position_projection_count=self.native_position_projection_count,
            native_position_projection_vertex_count=self.native_position_projection_vertex_count,
            coherent_role_work=self.coherent_role_work,
        )

    def __post_init__(self) -> None:
        coherent = self.coherent_role_work
        coherent_positive = sum(binding.coherent_role_support is not None
            for binding in (*self.top_bindings, *self.bottom_bindings))
        if (coherent is not None and not isinstance(coherent, CoherentCrossRoleWork)
                or coherent is None and coherent_positive
                or coherent is not None and (
                    coherent_positive != coherent.qualified_observation_count
                    or not set(coherent.input_observation_ids).issubset(
                        item.observation_id for item in self.observations))):
            raise ValueError('Cross registration lost its complete coherent role projection')
        photo = self.photo_domain_support_work
        positive = sum(binding.photo_domain_support is not None
            for binding in (*self.top_bindings,*self.bottom_bindings))
        if (photo is not None and not isinstance(photo,PhotoDomainSupportWork)
                or photo is None and positive
                or photo is not None and positive != photo.qualified_observation_count):
            raise ValueError('Cross registration lost its complete photo-local proof count')
        identities = tuple(item.observation_id for item in self.observations)
        if len(set(identities)) != len(identities):
            raise ValueError("cross observations must be registered once")
        validate_cross_line_provenance(self.observations, (*self.top_bindings, *self.bottom_bindings))
        family_ids = tuple(item.family_id for item in self.family_resolutions)
        if len(set(family_ids)) != len(family_ids):
            raise ValueError("cross boundary families must be registered once")
        validate_cross_anchor_competitions(self.anchor_competitions, self.observations)
        validate_cross_family_provenance(
            self.family_resolutions,
            {item.observation_id: (item.role, item.transition_ids) for item in self.observations},
            {item.observation_id: item.conditional_family_ids
             for item in (*self.top_bindings, *self.bottom_bindings)},
            anchor_competitions=self.anchor_competitions,
        )
        _validate_native_photo_path_fits(self.native_path_fits, self.observations,
            (*self.top_bindings, *self.bottom_bindings), self.family_resolutions)
        if self.fit_attempt_count < len(self.observations):
            raise ValueError("cross fit-attempt receipt is incomplete")
        binding_top_run_count = len(
            {item.run_id for item in self.top_bindings if not item.conditional_family_ids}
        )
        binding_bottom_run_count = len(
            {item.run_id for item in self.bottom_bindings if not item.conditional_family_ids}
        )
        registered_top_run_count = (
            binding_top_run_count
            if self.registered_top_run_count is None
            else self.registered_top_run_count
        )
        registered_bottom_run_count = (
            binding_bottom_run_count
            if self.registered_bottom_run_count is None
            else self.registered_bottom_run_count
        )
        native_fit_prefix = (self.membership_receipt.native_fit_prefix
                             if isinstance(self.membership_receipt, MembershipReceipt) else None)
        shared_allowance = (isinstance(self.membership_receipt, MembershipReceipt)
                            and self.membership_receipt.source_raw_pool_sizes is not None)
        if shared_allowance and self.coherent_role_work is not None and (
                self.membership_receipt.source_raw_pool_sizes != self.coherent_role_work.raw_transition_counts
                or self.coherent_role_work.trace_counts[0] != self.coherent_role_work.trace_counts[1]):
            raise ValueError("shared Cross fit allowance changed the original source measurement work")
        roles = (BoundaryRole.TOP, BoundaryRole.BOTTOM)
        constrained_fits = tuple(len(complete_family_evaluations(tuple(
            family for family in self.family_resolutions if family.role == role)))
            + sum(fit.role == role for fit in self.native_path_fits) for role in roles)
        if (
            not isinstance(registered_top_run_count, int)
            or registered_top_run_count < 0
            or not isinstance(registered_bottom_run_count, int)
            or registered_bottom_run_count < 0
            or type(self.family_compatibility_evaluation_count) is not int
            or type(self.local_refinement_scope_count) is not int
            or self.local_refinement_scope_count < 0
            or type(self.native_position_projection_count) is not int
            or self.native_position_projection_count < 0
            or type(self.native_position_projection_vertex_count) is not int
            or self.native_position_projection_vertex_count < 0
            or len(self.local_refinement_scopes) > self.local_refinement_scope_count
            or any(not isinstance(scope, LocalCrossRefinementScope) for scope in self.local_refinement_scopes)
            or not 0 <= self.family_compatibility_evaluation_count <= sum(
                2 * count * (count + 1)
                for count in (registered_top_run_count, registered_bottom_run_count)
            )
            or (sum(constrained_fits) > 2 * (registered_top_run_count + registered_bottom_run_count)
                if shared_allowance else any(
                    fits > 2 * count + (0 if native_fit_prefix is None else native_fit_prefix.constrained_fit_credit(role))
                    for role, fits, count in zip(roles, constrained_fits,
                        (registered_top_run_count, registered_bottom_run_count), strict=True)))
        ):
            raise ValueError("cross registration receipt is invalid")
        object.__setattr__(
            self,
            "registered_top_run_count",
            registered_top_run_count,
        )
        object.__setattr__(
            self,
            "registered_bottom_run_count",
            registered_bottom_run_count,
        )
        validate_membership_registration(
            self.membership_receipt, self.family_resolutions,
            {item.observation_id: MembershipAtom(item.observation_id, item.transition_ids,
                                               item.independent_support_region_count) for item in self.observations},
            {item.observation_id: item.role for item in self.observations},
            {BoundaryRole.TOP: registered_top_run_count, BoundaryRole.BOTTOM: registered_bottom_run_count},
            frozenset(binding.observation_id for binding in (*self.top_bindings, *self.bottom_bindings)
                      if binding.evidence == CrossEvidence.TEMPLATE_LOCAL_REFINEMENT),
            self.fit_attempt_count,
            anchor_competitions=self.anchor_competitions, native_path_fits=self.native_path_fits,
        )


def _cross_region_retained_bytes(region) -> int:
    return 0 if region is None else 512 + 256 * len(region.vertices)


def _cross_trace_geometry_retained_bytes(traces, positions, region) -> int:
    return 512 + 64 * len(traces) + 256 * len(positions) + _cross_region_retained_bytes(region)


def _cross_binding_retained_bytes(binding: CrossRoleBinding) -> int:
    size = (8192 + 4 * (len(binding.run_id) + len(str(binding.observation_id)))
            + _cross_trace_geometry_retained_bytes(binding.trace_coordinates_px,
                binding.trace_position_intervals_px, binding.physical_line_region)
            + 64 * (len(binding.source_observation_ids) + len(binding.conditional_family_ids)))
    if binding.coherent_role_support is not None:
        size += binding.coherent_role_support.retained_byte_bound
    coarse = binding.coarse_native_constraint
    if coarse is not None:
        size += (2048 + 4 * len(coarse.association_id)
                 + _cross_trace_geometry_retained_bytes(coarse.trace_coordinates_px,
                     coarse.trace_position_intervals_px, coarse.physical_line_region))
    continuity = binding.native_continuity_constraint
    if continuity is not None:
        size += (2048 + 4 * len(continuity.association_id)
                 + 64 * (len(continuity.query_trace_coordinates_px)
                         + len(continuity.supporting_transition_ids))
                 + _cross_trace_geometry_retained_bytes(continuity.trace_coordinates_px,
                     continuity.trace_position_intervals_px, continuity.original_physical_line_region))
        # Its cached clipped region may coexist with the original. Two
        # half-planes per trace add at most two vertices; do not evaluate it.
        size += 512 + 256 * (len(continuity.original_physical_line_region.vertices)
                             + 2 * len(continuity.trace_coordinates_px))
    return size


def apply_coherent_cross_roles(registered, *, top_measurement, bottom_measurement,
                               maximum_value_visits, maximum_temporary_bytes,
                               persistent_input_bytes=0):
    """Attach complete original-line side proofs to one frozen registration."""
    if (not isinstance(registered, RegisteredCrossEvidence)
            or registered.coherent_role_work is not None):
        raise ValueError('coherent Cross roles require one frozen original registration')
    bindings, work = project_coherent_cross_roles(registered.observations,
        (*registered.top_bindings, *registered.bottom_bindings),
        (top_measurement, bottom_measurement), maximum_value_visits=maximum_value_visits,
        maximum_temporary_bytes=maximum_temporary_bytes, persistent_input_bytes=persistent_input_bytes)
    return replace(registered,
        top_bindings=tuple(item for item in bindings if item.role == BoundaryRole.TOP),
        bottom_bindings=tuple(item for item in bindings if item.role == BoundaryRole.BOTTOM),
        coherent_role_work=work)


def _cross_observation_retained_bytes(observation: PhotoBoundaryObservation) -> int:
    # The fixed allowance includes SourceCoordinateLine, all scalar intervals,
    # and either robust or constrained fit/work receipts.
    return (8192 + 4 * len(str(observation.observation_id))
            + 64 * len(observation.transition_ids)
            + _cross_trace_geometry_retained_bytes(observation.trace_coordinates_px,
                observation.trace_position_intervals_px, observation.physical_line_region))


def _cross_family_numeric_retained_bytes(receipt: BoundaryFamilyFitReceipt) -> int:
    size = 64*len(receipt.robust_retained_transition_ids)
    if receipt.robust_fit_receipt is not None:
        size += 1024
    evaluation = receipt.constrained_evaluation
    if evaluation is not None:
        size += 2048
        if evaluation.solution is not None:
            size += 1024 + 64 * len(evaluation.solution.residuals)
    return size


def _cross_family_retained_bytes(family: CrossBoundaryFamilyResolution, *, borrowed_atom_groups=False,
                                borrowed_numeric=False) -> int:
    size = (4096 + 4 * len(family.family_id)
            + 64 * (len(family.member_observation_ids) + len(family.member_transition_ids)
                    + len(family.final_observation_ids) + len(family.membership_parent_ids)
                    + len(family.native_peak_coverage_path_indices))
            + 128 * len(family.member_transition_groups))
    if not borrowed_atom_groups:
        size += 64 * sum(len(group) for group in family.member_transition_groups)
    if not borrowed_numeric:
        size += _cross_family_numeric_retained_bytes(family.refit_receipt)
    return size


def cross_anchor_competition_parent_storage_bound(run_count, raw_count):
    """Reserve only measured parent snapshots before the canonical fits."""
    if any(type(value) is not int or value<0 for value in (run_count,raw_count)):
        raise ValueError('anchor parent storage requires its complete original run and raw counts')
    return run_count*(8192+256*raw_count+256*run_count)


def _cross_anchor_competition_retained_bytes(competition):
    return (4096 + 4 * len(competition.competition_id)
            + 64 * (len(competition.member_observation_ids) + len(competition.member_transition_ids)
                    + len(competition.anchor_observation_ids))
            + 128 * len(competition.member_transition_groups)
            + 64 * sum(len(group) for group in competition.member_transition_groups))


def cross_registration_components_retained_byte_bound(
    *,
    top_bindings: Iterable[CrossRoleBinding] = (),
    bottom_bindings: Iterable[CrossRoleBinding] = (),
    observations: Iterable[PhotoBoundaryObservation] = (),
    family_resolutions: Iterable[CrossBoundaryFamilyResolution] = (),
    local_refinement_scopes: Iterable[LocalCrossRefinementScope] = (),
    anchor_competitions: Iterable[CrossAnchorCompetition] = (),
    native_path_fits: Iterable[NativePhotoPathFit] = (),
) -> int:
    """Bound one retained Cross body without rebuilding or validating its DTO.

    Charge actual tuple lengths, not source raw count times observation count:
    64 bytes per borrowed ID/numeric slot, 256 per interval/physical vertex,
    128 per nested raw-group tuple, and generous fixed DTO/scalar allowances.
    Observation/binding headers include their fixed projection intervals and
    fit receipts. Families include every failed evaluation and successful
    residual tuple; each local scope keeps its original anchor, trace decisions
    and fitted result even when that result did not enter the final ledger.

    Shared objects may be charged repeatedly, including source-owned native
    constraint geometry. The source coarse-side track/query/measurement bodies,
    pixels, membership receipt/scopes/cache, and photo-domain proof bodies are
    borrowed and excluded; their reference slots are in the fixed headers.
    Alternative membership families retain every provenance header but borrow
    their still-live canonical atom raw tuples. Their immutable numeric body
    is charged once per complete role/raw union, matching the producer cache.
    No cached geometry property, fit, projection or source measurement is run.
    """
    size = 4096  # Body/work counters and all outer tuple/reference headers.
    for bindings in (top_bindings, bottom_bindings):
        size += sum(_cross_binding_retained_bytes(binding) for binding in bindings)
    size += sum(_cross_observation_retained_bytes(item) for item in observations)
    alternative_numeric = set()
    for item in family_resolutions:
        alternative = bool(item.membership_parent_competition_ids)
        size += _cross_family_retained_bytes(item, borrowed_atom_groups=alternative,
                                            borrowed_numeric=alternative)
        if alternative:
            # The producer borrows each exact immutable canonical atom tuple
            # and shares one numerical result per full role/raw union. Keep
            # all provenance headers while charging that shared body once.
            key=(item.role,item.member_transition_ids)
            if key not in alternative_numeric:
                size += _cross_family_numeric_retained_bytes(item.refit_receipt)
                alternative_numeric.add(key)
    size += sum(_cross_anchor_competition_retained_bytes(item) for item in anchor_competitions)
    size += sum(4096 + 4 * len(fit.original_run_id) + 64 * len(fit.transition_ids)
                + _cross_family_numeric_retained_bytes(fit.refit_receipt)
                for fit in native_path_fits)
    for scope in local_refinement_scopes:
        size += (4096 + 4 * len(scope.query_id) + 256 * len(scope.trace_selections)
                 + 64 * len(scope.covered_observation_ids)
                 + _cross_binding_retained_bytes(scope.anchor))
        if scope.fitted_observation is not None:
            size += _cross_observation_retained_bytes(scope.fitted_observation)
        if scope.fitted_binding is not None:
            size += _cross_binding_retained_bytes(scope.fitted_binding)
    return size


def cross_registration_retained_byte_bound(
    registered: RegisteredCrossEvidence, *, before_membership: bool = False,
) -> int:
    """Bound one body, optionally recovering its exact pre-membership view.

    Membership only appends new observations/bindings/families. Its original
    ID ledger therefore recovers the early snapshot without constructing a
    second RegisteredCrossEvidence or re-running its provenance checks.
    """
    if not isinstance(registered, RegisteredCrossEvidence):
        raise TypeError("Cross retained storage requires RegisteredCrossEvidence")
    if type(before_membership) is not bool:
        raise TypeError("pre-membership storage selection requires bool")
    receipt = registered.membership_receipt
    if before_membership and receipt is not None:
        original = frozenset(receipt.original_observation_ids)
        return cross_registration_components_retained_byte_bound(
            top_bindings=(item for item in registered.top_bindings if item.observation_id in original),
            bottom_bindings=(item for item in registered.bottom_bindings if item.observation_id in original),
            observations=(item for item in registered.observations if item.observation_id in original),
            family_resolutions=(item for item in registered.family_resolutions
                                if not item.membership_parent_ids),
            anchor_competitions=registered.anchor_competitions, native_path_fits=registered.native_path_fits)
    return cross_registration_components_retained_byte_bound(
        top_bindings=registered.top_bindings, bottom_bindings=registered.bottom_bindings,
        observations=registered.observations, family_resolutions=registered.family_resolutions,
        local_refinement_scopes=registered.local_refinement_scopes,
        anchor_competitions=registered.anchor_competitions, native_path_fits=registered.native_path_fits)


def _interval_distance(
    left: FiniteInterval,
    right: FiniteInterval,
) -> tuple[float, float]:
    """Return minimum and maximum separation of two physical intervals."""

    minimum = max(
        left.minimum - right.maximum,
        right.minimum - left.maximum,
        0.0,
    )
    maximum = max(
        abs(left.minimum - right.maximum),
        abs(left.maximum - right.minimum),
    )
    return minimum, maximum


def _project_cross_anchor(
    binding: CrossRoleBinding,
    *,
    trace_coordinate_px: int,
    lane_reference_trace_px: float,
    canonical_height_px: float,
) -> FiniteInterval:
    """Project one direct side to the expected opposite-side corridor."""

    direction = binding.full_direction_interval_degrees
    if direction is None:
        raise ValueError("cross refinement anchor needs direct direction")
    delta_trace = float(trace_coordinate_px) - lane_reference_trace_px
    slopes = tuple(
        math.tan(math.radians(value))
        for value in (direction.minimum, direction.maximum)
    )
    projected = tuple(
        coordinate + slope * delta_trace
        for coordinate in (
            binding.full_interval_px.minimum,
            binding.full_interval_px.maximum,
        )
        for slope in slopes
    )
    advance = (
        canonical_height_px
        if binding.role == BoundaryRole.TOP
        else -canonical_height_px
    )
    return FiniteInterval(min(projected) + advance, max(projected) + advance)


def _canonical_cross_run(
    observation: PhotoBoundaryObservation,
    measurement: PhotoBoundaryMeasurementSet,
    transition_index: BoundaryTransitionIndex | None = None,
) -> ProfileRun:
    if transition_index is None:
        transition_by_id = {peak.transition_id: peak for peak in measurement.transitions}
        transitions = tuple(transition_by_id[key] for key in observation.transition_ids)
    else:
        transitions = transition_index.select(measurement, observation.transition_ids, source_order=False)
        if len(transitions) != len(observation.transition_ids):
            raise ValueError("indexed Cross run lost a fitted transition")
    traces = tuple(sorted({item.trace_coordinate_px for item in transitions}))
    queried = measurement.query.trace_positions_px
    return ProfileRun(
        run_id=physical_fact_id(
            ("constrained-cross-run" if isinstance(observation.fit_receipt, ConstrainedLineFitReceipt)
             else "registered-cross-run"),
            observation.role.value,
            observation.observation_id,
        ),
        coordinate_interval_px=observation.offset_interval_px,
        transition_ids=observation.transition_ids,
        trace_coordinates_px=traces,
        role_hint=observation.role,
        qualified_anchor_roles=(observation.role,),
        support_fraction=len(traces) / len(queried),
        continuous_support_fraction=observation.continuous_support_fraction,
        fit_residual_px=observation.fit_residual_px,
        evidence_strength=sum(
            item.gradient_z + max(item.tone_z, item.texture_z)
            for item in transitions
        )
        / len(transitions),
        pair_qualified=True,
    )


def _cross_family_projection_interval(
    observation: PhotoBoundaryObservation,
    *,
    reference_trace_px: float,
    boundary_axis: BoundaryAxis,
    connection_allowance_px: float,
) -> FiniteInterval:
    """Project one local line's full measured direction at one shared trace."""

    line = observation.line
    anchor_trace_px = line.support_projection_px.center
    if boundary_axis == BoundaryAxis.Y:
        normal = line.normal_y
        other = line.normal_x
    else:
        normal = line.normal_x
        other = line.normal_y
    if abs(normal) <= 1.0e-12:
        raise ValueError("cross family line cannot project at shared trace")
    anchor_coordinates = tuple(
        (offset - other * anchor_trace_px) / normal
        for offset in (
            observation.offset_interval_px.minimum,
            observation.offset_interval_px.maximum,
        )
    )
    delta_trace_px = reference_trace_px - anchor_trace_px
    slopes = tuple(
        math.tan(math.radians(angle))
        for angle in (
            observation.angle_interval_degrees.minimum,
            observation.angle_interval_degrees.maximum,
        )
    )
    projected = tuple(
        coordinate + slope * delta_trace_px
        for coordinate in anchor_coordinates
        for slope in slopes
    )
    return FiniteInterval(
        min(projected) - connection_allowance_px,
        max(projected) + connection_allowance_px,
    )


def _cross_family_components(
    values: tuple[PhotoBoundaryObservation, ...],
    *,
    measurement: PhotoBoundaryMeasurementSet,
    height_scale_px_per_mm: PositiveInterval,
) -> tuple[tuple[int, ...], ...]:
    """Group only position- and direction-compatible local line fragments."""

    if not values:
        return ()
    reference_trace_px = (
        measurement.query.trace_positions_px[0]
        + measurement.query.trace_positions_px[-1]
    ) / 2.0
    allowance_px = PHOTO_BOUNDARY_MEASUREMENT_SPEC.line_connection_allowance_px(
        height_scale_px_per_mm.maximum
    )
    projections = tuple(
        _cross_family_projection_interval(
            observation,
            reference_trace_px=reference_trace_px,
            boundary_axis=measurement.query.boundary_axis,
            connection_allowance_px=allowance_px,
        )
        for observation in values
    )
    ordered = tuple(
        sorted(
            range(len(values)),
            key=lambda index: (
                projections[index].minimum,
                projections[index].maximum,
                str(values[index].observation_id),
            ),
        )
    )
    links: dict[int, set[int]] = {index: set() for index in ordered}
    active: list[int] = []
    for index in ordered:
        interval = projections[index]
        active = [
            candidate
            for candidate in active
            if projections[candidate].maximum >= interval.minimum
        ]
        for candidate in active:
            other_direction = values[candidate].angle_interval_degrees
            direction = values[index].angle_interval_degrees
            if (
                other_direction.maximum < direction.minimum
                or direction.maximum < other_direction.minimum
            ):
                continue
            links[index].add(candidate)
            links[candidate].add(index)
        active.append(index)

    components: list[tuple[int, ...]] = []
    remaining = set(ordered)
    while remaining:
        frontier = [min(remaining)]
        component: set[int] = set()
        while frontier:
            member = frontier.pop()
            if member in component:
                continue
            component.add(member)
            frontier.extend(links[member].intersection(remaining))
        remaining.difference_update(component)
        components.append(tuple(sorted(component)))
    return tuple(components)


class _CrossPairCompatibility:
    """Share only the original two-observation tests within one role and measurement."""

    def __init__(self, values, measurement, scale):
        self.measurement = measurement
        self.scale = scale
        self.originals = values
        self.indices = {id(item): i for i, item in enumerate(values)}
        self.by_id = {item.transition_id: item for item in measurement.transitions}
        # One byte per unordered pair. 0 unknown, 1 conditional rejection,
        # 2 compatible with distinct raw traces.
        self.results = bytearray(len(values)*(len(values)-1)//2)

    def offset(self, a, b):
        i, j = self.indices.get(id(a)), self.indices.get(id(b))
        if i is None or j is None or i == j:
            return None
        if i > j:
            i, j = j, i
        return j*(j-1)//2+i


def _partition_cross_families(
    values: tuple[PhotoBoundaryObservation, ...],
    components: tuple[tuple[int, ...], ...],
    *,
    measurement: PhotoBoundaryMeasurementSet,
    height_scale_px_per_mm: PositiveInterval,
    use: CrossBoundaryFamilyUse = CrossBoundaryFamilyUse.CANONICAL_REGISTRATION,
    allow_anchor_alternatives: bool = False,
    pairs: _CrossPairCompatibility | None = None,
) -> tuple[tuple[tuple[int, ...], ...], int, tuple[tuple[int, ...], ...]]:
    """Separate incompatible physical tracks before complete-union refitting.

    A successful old union fit is a witness for the first feasibility check,
    so an already coherent family is never split. In an inconsistent broad
    component, a local fragment can join only one independently measured line
    group. Ambiguous fragments remain in their own complete ledger. No fit
    residual, role preference or favorable subset selects family members.
    """
    conditional = use == CrossBoundaryFamilyUse.CONDITIONAL_PROPOSAL
    if pairs is not None and (pairs.measurement is not measurement or pairs.scale is not height_scale_px_per_mm):
        raise ValueError("cross compatibility cannot move between measurements or scales")
    by_id = pairs.by_id if pairs is not None else {item.transition_id: item for item in measurement.transitions}
    reference = (
        measurement.query.trace_positions_px[0]
        + measurement.query.trace_positions_px[-1]
    ) / 2.0
    # Match the original fitter's admitted bend and angular arithmetic error.
    allowance = (
        PHOTO_BOUNDARY_MEASUREMENT_SPEC.inlier_minimum_threshold_mm
        * height_scale_px_per_mm.maximum
    )
    maximum_slope = math.tan(math.radians(
        PHOTO_BOUNDARY_MEASUREMENT_SPEC.maximum_measurable_line_angle_degrees
        + 1.0e-9
    ))
    cache: dict[tuple[int, ...], bool] = {}
    prepared: dict[ObservationId, tuple[float, FiniteInterval]] = {}

    def raw_interval(identity):
        # Only the measurement and allowance determine this constraint.
        # Keep at most the distinct raw identities of one current component.
        point = prepared.get(identity)
        if point is None:
            raw = by_id[identity]
            interval = raw.physical_position_interval_px
            point = (float(raw.trace_coordinate_px),
                     FiniteInterval(interval.minimum - allowance, interval.maximum + allowance))
            prepared[identity] = point
        return point

    def compatible(members: tuple[int, ...]) -> bool:
        key = tuple(sorted(members))
        if key not in cache:
            slot = None if pairs is None or len(key) != 2 else pairs.offset(values[key[0]], values[key[1]])
            if conditional and slot is not None and (saved := pairs.results[slot]):
                # The conditional pass disallows different peaks on a single
                # trace even when their joint region is nonempty.
                cache[key] = saved == 2
                return cache[key]
            identities = tuple(sorted({
                identity for index in members for identity in values[index].transition_ids
            }, key=str))
            if conditional and len({by_id[identity].trace_coordinate_px for identity in identities}) != len(identities):
                cache[key] = False
                return False
            intervals = tuple(raw_interval(identity) for identity in identities)
            cache[key] = physical_line_region(intervals, maximum_slope, reference) is not None
            if not conditional and slot is not None:
                admissible = cache[key] and len({by_id[k].trace_coordinate_px for k in identities}) == len(identities)
                pairs.results[slot] = 2 if admissible else 1
        return cache[key]

    result: list[tuple[int, ...]] = []
    alternative_components = []
    for component in components:
        prepared.clear()
        if len(component) == 1 or compatible(component):
            result.append(component)
            continue
        anchors = tuple(index for index in component if (
            values[index].independent_support_region_count >= MINIMUM_INDEPENDENT_SUPPORT_REGIONS
        ))
        if not anchors:
            result.append(component)
            continue
        links = {index: set() for index in anchors}
        for offset, left in enumerate(anchors):
            for right in anchors[offset + 1:]:
                if compatible((left, right)):
                    links[left].add(right)
                    links[right].add(left)
        groups: list[tuple[int, ...]] = []
        alternatives_needed = False
        remaining = set(anchors)
        while remaining:
            pending = [min(remaining)]
            members: set[int] = set()
            while pending:
                index = pending.pop()
                if index not in members:
                    members.add(index)
                    pending.extend(links[index] - members)
            remaining.difference_update(members)
            group = tuple(sorted(members))
            # Pairwise compatibility is not transitive. A connected anchor
            # group must also have a common line; otherwise keep each anchor.
            joint = compatible(group)
            if conditional and allow_anchor_alternatives and not joint:
                alternatives_needed = True
            groups.extend((group,) if joint else ((index,) for index in group))
        if alternatives_needed:
            # Keep this as an independent alternative-atom problem. The
            # original partition and complete-union fits keep their existing
            # permissions; no failed refit is invented for this new parent.
            alternative_components.append(component)
        assigned = [list(group) for group in groups]
        residual = []
        for fragment in component:
            if fragment in anchors:
                continue
            matches = [index for index, group in enumerate(groups)
                       if compatible((*group, fragment))]
            if conditional:
                for match in matches:
                    assigned[match].append(fragment)
            elif len(matches) == 1:
                assigned[matches[0]].append(fragment)
            else:
                residual.append(fragment)
        result.extend(tuple(sorted(group)) for group in assigned)
        if residual and not conditional:
            result.append(tuple(residual))
    if len(cache) > len(values) * (len(values) + 1):
        raise AssertionError("cross family compatibility exceeded its quadratic bound")
    if not conditional and sorted(index for group in result for index in group) != list(range(len(values))):
        raise AssertionError("cross family partition lost or duplicated an observation")
    return tuple(result), len(cache), tuple(alternative_components)


def _merge_registered_cross_families(
    values: tuple[PhotoBoundaryObservation, ...],
    *,
    measurement: PhotoBoundaryMeasurementSet,
    role: BoundaryRole,
    width_axis: BoundaryAxis,
    height_scale_px_per_mm: PositiveInterval,
    allow_anchor_alternatives: bool = False,
    native_peak_association: NativePhotoPeakAssociation | None = None,
) -> tuple[
    tuple[PhotoBoundaryObservation, ...],
    int,
    tuple[CrossBoundaryFamilyResolution, ...],
    int,
    tuple[CrossAnchorCompetition, ...],
]:
    """Merge only a complete transition union that refits as one line.

    Transition tracking deliberately emits local segments.  Their raster
    support need not be connected: the family owner proves physical identity
    by requiring one robust refit to retain the exact transition union.  A
    refit that discards even one member transition is not identity evidence.
    """

    if len(values) < 2:
        return values, 0, (), 0, ()
    fit_cache: dict[tuple[ObservationId, ...], BoundaryFamilyFit] = {}
    attempts = 0

    def fit(members: tuple[PhotoBoundaryObservation, ...]) -> BoundaryFamilyFit:
        nonlocal attempts
        identities = tuple(
            sorted(
                {
                    identity
                    for member in members
                    for identity in member.transition_ids
                },
                key=str,
            )
        )
        key = identities
        if key not in fit_cache:
            attempts += 1
            fit_cache[key] = fit_boundary_family(
                measurement,
                transition_ids=identities,
                role=role,
                source_axis_long=width_axis,
                boundary_axis_scale_px_per_mm=height_scale_px_per_mm,
            )
        return fit_cache[key]

    merged: list[PhotoBoundaryObservation] = []
    resolutions: list[CrossBoundaryFamilyResolution] = []
    anchor_competitions = []
    compatibility_count = 0
    pairs = (_CrossPairCompatibility(values, measurement, height_scale_px_per_mm)
             if len(values) <= MAX_CROSS_REGISTERED_RUNS_PER_ROLE else None)
    for use in (
        CrossBoundaryFamilyUse.CANONICAL_REGISTRATION,
        CrossBoundaryFamilyUse.CONDITIONAL_PROPOSAL,
    ):
        conditional = use == CrossBoundaryFamilyUse.CONDITIONAL_PROPOSAL
        # Existing complete families are indivisible measured inputs. New
        # interpretations add proposals; they never repartition those facts.
        inputs = tuple(merged) if conditional else values
        existing_unions = {item.transition_ids for item in inputs}
        components = _cross_family_components(
            inputs, measurement=measurement,
            height_scale_px_per_mm=height_scale_px_per_mm,
        )
        groups, count, alternative_components = _partition_cross_families(
            inputs, components, measurement=measurement,
            height_scale_px_per_mm=height_scale_px_per_mm, use=use,
            allow_anchor_alternatives=allow_anchor_alternatives,
            pairs=pairs,
        )
        compatibility_count += count
        for component in alternative_components:
            members = tuple(sorted((inputs[index] for index in component),
                                   key=lambda item: str(item.observation_id)))
            member_ids = tuple(item.observation_id for item in members)
            member_groups = tuple(item.transition_ids for item in members)
            anchor_competitions.append(CrossAnchorCompetition(
                competition_id=physical_fact_id('cross-anchor-competition', role.value,
                    *(str(identity) for identity in member_ids)),
                role=role, member_observation_ids=member_ids,
                member_transition_ids=tuple(sorted({identity for group in member_groups for identity in group}, key=str)),
                member_transition_groups=member_groups,
                anchor_observation_ids=tuple(item.observation_id for item in members
                    if item.independent_support_region_count >= MINIMUM_INDEPENDENT_SUPPORT_REGIONS)))
        for group in groups:
            if len(group) == 1:
                if not conditional:
                    merged.append(inputs[group[0]])
                continue
            members = tuple(sorted(
                (inputs[index] for index in group),
                key=lambda item: str(item.observation_id),
            ))
            member_observation_ids = tuple(item.observation_id for item in members)
            member_transition_ids = tuple(sorted({
                identity for item in members for identity in item.transition_ids
            }, key=str))
            if conditional and (
                member_transition_ids in existing_unions
                or member_transition_ids in fit_cache
            ):
                continue
            evaluation = fit(members)
            observation = evaluation.canonical_observation
            retained_paths = (() if conditional else native_photo_peak_coverage_retention_indices(
                native_peak_association, members, observation))
            family_use = (CrossBoundaryFamilyUse.CANONICAL_COVERAGE_RETENTION
                          if retained_paths else use)
            family_id = physical_fact_id(
                "cross-boundary-family", role.value, family_use.value,
                *(str(identity) for identity in member_observation_ids),
            )
            if retained_paths:
                # The entire union observation already equals one original
                # member. Keep every original object and complete domain.
                merged.extend(members)
            elif observation is not None:
                merged.append(observation)
            elif not conditional:
                merged.extend(members)
            resolutions.append(
                CrossBoundaryFamilyResolution(
                    family_id=family_id,
                    role=role,
                    use=family_use,
                    state=(EvidenceState.SUPPORTED if observation is not None else EvidenceState.UNAVAILABLE),
                    member_observation_ids=member_observation_ids,
                    member_transition_ids=member_transition_ids,
                    member_transition_groups=tuple(item.transition_ids for item in members),
                    refit_receipt=evaluation.receipt,
                    final_observation_ids=(
                        (observation.observation_id,) if observation is not None
                        else () if conditional else member_observation_ids
                    ),
                    failure_kind=(None if observation is not None else
                        CrossBoundaryFamilyFailureKind.COMPLETE_TRANSITION_UNION_REFIT_REJECTED),
                    native_peak_coverage_path_indices=retained_paths,
                )
            )
    # Freeze both original registration passes before producing a constrained
    # estimate. New observation identities cannot enter canonical grouping or
    # change the order in which any original observation is materialized.
    del pairs
    conditional_results: dict[
        tuple[ObservationId, ...], tuple[PhotoBoundaryObservation | None, BoundaryFamilyFitReceipt]
    ] = {}
    additional_observations: dict[ObservationId, PhotoBoundaryObservation] = {}
    original_ids = {item.observation_id for item in merged}
    final_resolutions: list[CrossBoundaryFamilyResolution] = []
    for family in resolutions:
        if family.state == EvidenceState.SUPPORTED:
            final_resolutions.append(family)
            continue
        key = family.member_transition_ids
        if key not in conditional_results:
            conditional_results[key] = complete_boundary_family_proposal(fit_cache[key])
        proposal, refit_receipt = conditional_results[key]
        if proposal is None:
            final_resolutions.append(replace(family, refit_receipt=refit_receipt))
            continue
        if proposal.observation_id in original_ids:
            raise ValueError("conditional refit changed an existing observation's permission")
        additional_observations[proposal.observation_id] = proposal
        conditional = family.use == CrossBoundaryFamilyUse.CONDITIONAL_PROPOSAL
        if not conditional:
            final_resolutions.append(replace(family, refit_receipt=refit_receipt))
        final_resolutions.append(replace(
            family,
            refit_receipt=refit_receipt,
            family_id=(family.family_id if conditional else physical_fact_id(
                "constrained-cross-family", role.value,
                CrossBoundaryFamilyUse.CONDITIONAL_PROPOSAL.value,
                *(str(identity) for identity in family.member_observation_ids),
            )),
            use=CrossBoundaryFamilyUse.CONDITIONAL_PROPOSAL,
            state=EvidenceState.SUPPORTED,
            final_observation_ids=(proposal.observation_id,),
            failure_kind=None,
        ))
    merged.extend(additional_observations.values())
    return tuple(merged), attempts, tuple(final_resolutions), compatibility_count, tuple(anchor_competitions)


def cross_membership_storage_bound(registered, top_measurement, bottom_measurement):
    """Reserve later whole-query search while early native facts stay alive.

    Each family may use the entire shared visit allowance for scratch, while
    returned groups jointly have at most V+S leaves. Optional identity arrays
    are included even when the actual prefix disables that optimization.
    """
    original = (None if registered.membership_receipt is None else
                frozenset(registered.membership_receipt.original_observation_ids))
    observations = {item.observation_id: item for item in registered.observations
                    if original is None or item.observation_id in original}
    measurements = {BoundaryRole.TOP: top_measurement, BoundaryRole.BOTTOM: bottom_measurement}
    scratch = atom_total = scope_count = largest = header_bytes = 0
    for _identity, parent, policy in cross_membership_parents(
            registered.family_resolutions, registered.anchor_competitions):
        atoms = tuple(observations[key] for key in parent.member_observation_ids)
        raw = {identity for item in atoms for identity in item.transition_ids}
        measurement = measurements[parent.role]
        traces = {point.trace_coordinate_px for point in measurement.transitions if point.transition_id in raw}
        count = len(atoms)
        plan = _identity_memory_plan(count, sum(item.independent_support_region_count >= 2 for item in atoms),
            len(measurement.transitions), sum(len(item.transition_ids) for item in atoms),
            len(raw), len(traces), MAXIMUM_MEMBERSHIP_VISITS, 0, anchor_policy=policy)
        # Sum rather than choose mutually exclusive index phases. This is a
        # preflight upper bound, not an assertion that these bytes were used.
        scratch = max(scratch, membership_scratch_forecast(plan, count, len(traces), MAXIMUM_MEMBERSHIP_VISITS))
        atom_total += count
        largest = max(largest, count)
        scope_count += 1
        header_bytes += 8192 + (_ALTERNATIVE_ANCHOR_CACHE_BYTES
                               if policy == MembershipAnchorPolicy.ALTERNATIVES else 0)
    return scratch + header_bytes + 16*atom_total + (
        (MAXIMUM_MEMBERSHIP_VISITS+scope_count)*(96+8*largest) if scope_count else 0)


def source_cross_fit_pool_sizes(top_measurement, bottom_measurement):
    if not all(type(measurement) is PhotoBoundaryMeasurementSet and measurement.coverage.complete
               for measurement in (top_measurement, bottom_measurement)):
        return None
    top, bottom = top_measurement.query, bottom_measurement.query
    if (top.purpose != QueryPurpose.TOP_CORRIDOR or bottom.purpose != QueryPurpose.BOTTOM_CORRIDOR
            or top.query_id == bottom.query_id):
        return None
    same_lattice = (top.lane_id == bottom.lane_id and top.boundary_axis == bottom.boundary_axis
        and top.trace_positions_px == bottom.trace_positions_px
        and top.boundary_axis_scale_px_per_mm == bottom.boundary_axis_scale_px_per_mm
        and top.trace_axis_scale_px_per_mm == bottom.trace_axis_scale_px_per_mm)
    return (len(top_measurement.transitions), len(bottom_measurement.transitions)) if same_lattice else None


def _membership_union_counts(budgets, groups, scopes, pool_sizes):
    unions = {(role, union) for role, _members, union in groups}
    # Reuse only the released search scratch. Both original pools, retained
    # scope records and the largest ordered selection can coexist.
    can_index = (pool_sizes is not None and scopes and
                 16384 + 224 * sum(pool_sizes) + scopes[-1].identity_plan.retained_scope_prefix_bytes
                 + scopes[-1].retained_bytes <= max(s.cache_temporary_bytes for s in scopes))
    result = []
    for i, budget in enumerate(budgets):
        lengths = [len(union) for role, union in unions if role == budget.role]
        bound = None
        if can_index and lengths:
            # Charge the complete index, both gathers and restoring original
            # numerical order. Count each distinct raw union once, like cache.
            cost = 2 * pool_sizes[i] + sum(n * (8 + 2 * n.bit_length()) for n in lengths)
            if cost < pool_sizes[i] * len(lengths):
                bound = cost
        result.append(replace(budget, additional_union_count=len(lengths), indexed_raw_visit_bound=bound))
    return tuple(result)


def register_cross_membership(
    registered: RegisteredCrossEvidence, *,
    top_measurement: PhotoBoundaryMeasurementSet, bottom_measurement: PhotoBoundaryMeasurementSet,
    width_axis: BoundaryAxis, height_axis: BoundaryAxis,
    height_scale_px_per_mm: PositiveInterval, lane_reference_trace_px: float,
    maximum_runs_per_role: int = 256,
    maximum_membership_visits: int = MAXIMUM_MEMBERSHIP_VISITS,
    initial_retained_scope_prefix_bytes: int = 0,
    photo_frame_scope: PhotoFrameMeasurementScope | None = None,
    native_fit_prefix: NativeMembershipFitPrefix | None = None,
    divider_ordinals=None,
) -> RegisteredCrossEvidence:
    """Add the complete finite interpretation batch after canonical identity freezes."""
    if not isinstance(registered, RegisteredCrossEvidence):
        raise TypeError("cross membership requires canonical registered evidence")
    if registered.membership_receipt is not None:
        raise ValueError("cross membership cannot be materialized twice")
    if native_fit_prefix is not None:
        scope = photo_frame_scope
        if (not isinstance(native_fit_prefix, NativeMembershipFitPrefix)
                or not isinstance(scope, PhotoFrameMeasurementScope)
                or not isinstance(top_measurement, PhotoFrameMeasurementView)
                or not isinstance(bottom_measurement, PhotoFrameMeasurementView)
                or scope.domain != top_measurement.domain or scope.domain != bottom_measurement.domain
                or scope.original_top_query != top_measurement.parent.query
                or scope.original_bottom_query != bottom_measurement.parent.query
                or scope.registered_trace_coordinates_px != top_measurement.query.trace_positions_px
                or scope.registered_trace_coordinates_px != bottom_measurement.query.trace_positions_px
                or native_fit_prefix.scope_id != scope.scope_id
                or native_fit_prefix.frame_ordinal != scope.domain.frame_ordinal
                or width_axis != scope.domain.width_axis
                or height_axis != top_measurement.query.boundary_axis
                or lane_reference_trace_px != scope.domain.common_interior_px.center
                or height_scale_px_per_mm != top_measurement.query.boundary_axis_scale_px_per_mm
                or height_scale_px_per_mm != bottom_measurement.query.boundary_axis_scale_px_per_mm):
            raise ValueError('native membership fit prefix requires its exact admitted Frame measurement scope')
    if type(maximum_runs_per_role) is not int or maximum_runs_per_role <= 0:
        raise ValueError("cross membership run bound must be positive")
    if (registered.registered_top_run_count > maximum_runs_per_role
            or registered.registered_bottom_run_count > maximum_runs_per_role):
        raise ValueError("cross membership cannot materialize an over-bound registration")
    if (type(maximum_membership_visits) is not int
            or not 0 <= maximum_membership_visits <= MAXIMUM_MEMBERSHIP_VISITS
            or type(initial_retained_scope_prefix_bytes) is not int
            or initial_retained_scope_prefix_bytes < 0):
        raise ValueError('Cross registration shared membership allowance is invalid')
    observations = {item.observation_id: item for item in registered.observations}
    atoms = {key: MembershipAtom(key, item.transition_ids, item.independent_support_region_count)
             for key, item in observations.items()}
    measurements = {BoundaryRole.TOP: top_measurement, BoundaryRole.BOTTOM: bottom_measurement}
    source_pool_sizes = (source_cross_fit_pool_sizes(top_measurement, bottom_measurement)
                         if photo_frame_scope is None and native_fit_prefix is None else None)
    raw = {role: tuple(MembershipTransition(point.transition_id, float(point.trace_coordinate_px),
                                          point.physical_position_interval_px)
                       for point in measurement.transitions)
           for role, measurement in measurements.items()}
    scopes = []
    remaining = maximum_membership_visits
    retained_scope_prefix_bytes = initial_retained_scope_prefix_bytes
    frozen_ids = tuple(sorted(observations, key=str))
    for parent_id, parent, policy in cross_membership_parents(
            registered.family_resolutions, registered.anchor_competitions):
        scope = enumerate_membership_scope(
            parent_family_id=parent_id, role=parent.role,
            atoms=tuple(atoms[key] for key in parent.member_observation_ids),
            transitions=raw[parent.role],
            query_trace_positions_px=measurements[parent.role].query.trace_positions_px,
            scale_px_per_mm=height_scale_px_per_mm.maximum, remaining_visits=remaining,
            retained_scope_prefix_bytes=retained_scope_prefix_bytes,
            anchor_policy=policy,
        )
        scopes.append(scope)
        remaining -= scope.work.visited_count
        retained_scope_prefix_bytes += scope.retained_bytes
    scope_records = tuple(scopes)
    if any(scope.state == MembershipState.SEARCH_BOUND_EXCEEDED for scope in scopes):
        return replace(registered, membership_receipt=MembershipReceipt(
            MembershipState.SEARCH_BOUND_EXCEEDED, scope_records, (), frozen_ids,
            maximum_membership_visits, initial_retained_scope_prefix_bytes, native_fit_prefix, source_pool_sizes))
    existing = {(item.role, item.transition_ids) for item in registered.observations}
    existing.update((family.role, family.member_transition_ids) for family in registered.family_resolutions)
    groups = new_membership_groups(scope_records, atoms, existing)
    budgets = []
    for role, count in ((BoundaryRole.TOP, registered.registered_top_run_count),
                        (BoundaryRole.BOTTOM, registered.registered_bottom_run_count)):
        original = {family.member_transition_ids: family for family in registered.family_resolutions if family.role == role}
        path_count = sum(fit.role == role for fit in registered.native_path_fits)
        budgets.append(MembershipFitBudget(
            role, count, len(original),
            path_count + sum(family.refit_receipt.constrained_evaluation is not None for family in original.values()),
            0,
            native_fit_prefix, original_native_path_fit_count=path_count,
        ))
    budgets = _membership_union_counts(budgets, groups, scope_records, source_pool_sizes)
    if registered.fit_attempt_count != sum(item.original_fit_count for item in budgets):
        raise ValueError("membership preflight lost original fit attempts")
    admitted = membership_fit_batch_admitted(budgets, source_pool_sizes)
    reduction = None
    if (not admitted and source_pool_sizes is not None and divider_ordinals is not None
            and divider_ordinals.lane_id == top_measurement.query.lane_id
            and divider_ordinals.width_axis == width_axis and top_measurement.query.boundary_axis == height_axis
            and top_measurement.query.boundary_axis_scale_px_per_mm == height_scale_px_per_mm):
        from .native_rim_membership import measured_rim_reduction

        del groups
        proposed = measured_rim_reduction(divider_ordinals, scope_records, frozen_ids, registered,
            height_scale_px_per_mm.maximum, top_measurement.query.trace_positions_px)
        if proposed is not None:
            groups = new_membership_groups(scope_records, atoms, existing, proposed)
            reduced_budgets = _membership_union_counts(budgets, groups, scope_records, source_pool_sizes)
            if membership_fit_batch_admitted(reduced_budgets, source_pool_sizes):
                reduction, budgets, admitted = proposed, reduced_budgets, True
    receipt = MembershipReceipt(MembershipState.COMPLETE if admitted else MembershipState.FIT_BOUND_EXCEEDED,
                                scope_records, tuple(budgets), frozen_ids,
                                maximum_membership_visits, initial_retained_scope_prefix_bytes, native_fit_prefix,
                                source_pool_sizes, reduction)
    if not admitted:
        return replace(registered, membership_receipt=receipt)
    indexes = {budget.role: BoundaryTransitionIndex(measurements[budget.role])
               for budget in budgets if budget.indexed_raw_visit_bound is not None}
    cache = {}
    families = list(registered.family_resolutions)
    bindings = list((*registered.top_bindings, *registered.bottom_bindings))
    binding_parents: dict[ObservationId, set[str]] = {}
    native_position_projection_count = registered.native_position_projection_count
    native_position_projection_vertex_count = registered.native_position_projection_vertex_count
    original_family_ids = {family.family_id for family in registered.family_resolutions}
    competition_ids = {item.competition_id for item in registered.anchor_competitions}
    for (role, members, union), parents in groups.items():
        key = (role, union)
        if key not in cache:
            # Numerical materialization must not consume original line/run
            # ordinals used by later canonical refinement and sorting.
            with source_identity_scope():
                index = indexes.get(role)
                fitted = fit_boundary_family(measurements[role], transition_ids=union, role=role,
                                             transition_index=index,
                                             source_axis_long=width_axis,
                                             boundary_axis_scale_px_per_mm=height_scale_px_per_mm)
                proposal, numerical = fitted.canonical_observation, fitted.receipt
                if proposal is None:
                    proposal, numerical = complete_boundary_family_proposal(fitted)
                run = None if proposal is None else _canonical_cross_run(proposal, measurements[role], index)
            if proposal is not None:
                identity = physical_observation_id("membership-proposal-line", role.value, *union)
                proposal = replace(proposal, observation_id=identity)
                run = replace(run, run_id=physical_fact_id("membership-proposal-run", role.value, identity))
                observations[identity] = proposal
                bindings.append(CrossRoleBinding.from_measurement(
                    run, proposal, lane_reference_trace_px=lane_reference_trace_px, boundary_axis=height_axis))
                projection_count, vertex_count = _native_position_projection_work(proposal)
                native_position_projection_count += projection_count
                native_position_projection_vertex_count += vertex_count
            cache[key] = proposal, numerical
        proposal, numerical = cache[key]
        family_id = physical_fact_id("membership-proposal-family", role.value, *members)
        families.append(CrossBoundaryFamilyResolution(
            family_id=family_id, role=role, use=CrossBoundaryFamilyUse.CONDITIONAL_PROPOSAL,
            state=EvidenceState.SUPPORTED if proposal is not None else EvidenceState.UNAVAILABLE,
            member_observation_ids=members, member_transition_ids=union,
            member_transition_groups=tuple(atoms[member].transition_ids for member in members),
            final_observation_ids=() if proposal is None else (proposal.observation_id,),
            failure_kind=None if proposal is not None else CrossBoundaryFamilyFailureKind.COMPLETE_TRANSITION_UNION_REFIT_REJECTED,
            refit_receipt=numerical,
            membership_parent_family_ids=tuple(identity for identity in parents if identity in original_family_ids),
            membership_parent_competition_ids=tuple(identity for identity in parents if identity in competition_ids),
        ))
        if proposal is not None:
            binding_parents.setdefault(proposal.observation_id, set()).add(family_id)
    bindings = [replace(binding, conditional_family_ids=tuple(sorted(binding_parents[binding.observation_id])))
                if binding.observation_id in binding_parents else binding for binding in bindings]
    return replace(registered,
                   top_bindings=tuple(binding for binding in bindings if binding.role == BoundaryRole.TOP),
                   bottom_bindings=tuple(binding for binding in bindings if binding.role == BoundaryRole.BOTTOM),
                   observations=tuple(observations.values()), family_resolutions=tuple(families),
                   fit_attempt_count=registered.fit_attempt_count + len(cache), membership_receipt=receipt,
                   native_position_projection_count=native_position_projection_count,
                   native_position_projection_vertex_count=native_position_projection_vertex_count)


def cross_registration_runs(profile: BasicAxisProfile) -> tuple[ProfileRun,...]:
    """The complete registered run set, shared by admission and fitting."""
    return tuple(run for run in profile.runs
        if run.role_hint in {BoundaryRole.TOP,BoundaryRole.BOTTOM}
        and (run.pair_qualified or run.anchor_qualified_for(run.role_hint)))


def _complete_missing_native_photo_paths(
    registered, native_peak_associations, original_path_runs, *, measurements,
    width_axis, height_axis, height_scale_px_per_mm, lane_reference_trace_px,
):
    if not original_path_runs:
        return registered
    observations = {item.observation_id: item for item in registered.observations}
    raw_sets = {identity: frozenset(item.transition_ids) for identity, item in observations.items()}
    candidates = []
    for role, association, bindings, run_count, measurement in zip(
            (BoundaryRole.TOP, BoundaryRole.BOTTOM), native_peak_associations,
            (registered.top_bindings, registered.bottom_bindings),
            (registered.registered_top_run_count, registered.registered_bottom_run_count),
            measurements, strict=True):
        missing = native_photo_peak_unrepresented_paths(association, raw_sets, bindings)
        original_families = {family.member_transition_ids for family in registered.family_resolutions
                             if family.role == role}
        # Pay every optional fit within this Frame's existing space before
        # starting either side. Membership can use only the remaining credit.
        if len(original_families) + len(missing) > 2 * run_count:
            return registered
        original_bindings = {binding.observation_id: binding for binding in bindings}
        for index in missing:
            run = original_path_runs.get((role, index))
            binding = None if run is None else original_bindings.get(run[1])
            if (binding is None or binding.conditional_family_ids or not binding.role_authorized
                    or binding.physical_line_region is None):
                return registered
            candidates.append((role, index, run, measurement, association.result.paths[index]))
    fits = []
    top, bottom = list(registered.top_bindings), list(registered.bottom_bindings)
    calls = registered.native_position_projection_count
    vertices = registered.native_position_projection_vertex_count
    for role, index, (run_id, original_id), measurement, path in candidates:
        raw = tuple(sorted(path, key=str))
        observation, receipt = fit_registered_native_path(
            measurement, transition_ids=raw, original=observations[original_id],
            source_axis_long=width_axis, boundary_axis_scale_px_per_mm=height_scale_px_per_mm)
        if receipt.constrained_evaluation is None:
            continue
        identity = None if observation is None else observation.observation_id
        fits.append(NativePhotoPathFit(role, index, run_id, raw, original_id, identity, receipt))
        if observation is None:
            continue
        if identity in observations:
            raise ValueError("native photo path completion repeated an existing observation")
        binding = CrossRoleBinding.from_measurement(_canonical_cross_run(observation, measurement),
            observation, lane_reference_trace_px=lane_reference_trace_px, boundary_axis=height_axis)
        observations[identity] = observation
        (top if role == BoundaryRole.TOP else bottom).append(binding)
        fit_calls, fit_vertices = _native_position_projection_work(observation)
        calls += fit_calls
        vertices += fit_vertices
    if not fits:
        return registered
    return replace(registered, top_bindings=tuple(top), bottom_bindings=tuple(bottom),
        observations=tuple(observations.values()), fit_attempt_count=registered.fit_attempt_count + len(fits),
        native_position_projection_count=calls, native_position_projection_vertex_count=vertices,
        native_path_fits=tuple(fits))


def register_cross_evidence(
    *,
    profile: BasicAxisProfile,
    top_measurement: PhotoBoundaryMeasurementSet,
    bottom_measurement: PhotoBoundaryMeasurementSet,
    width_axis: BoundaryAxis,
    height_axis: BoundaryAxis,
    height_scale_px_per_mm: PositiveInterval,
    lane_reference_trace_px: float,
    maximum_runs_per_role: int = 256,
    maximum_membership_visits: int = MAXIMUM_MEMBERSHIP_VISITS,
    initial_retained_scope_prefix_bytes: int = 0,
    defer_membership: bool = False,
    photo_frame_scope: PhotoFrameMeasurementScope | None = None,
    native_peak_associations: tuple[NativePhotoPeakAssociation, ...] = (),
) -> RegisteredCrossEvidence:
    """Fit every registered top/bottom run once, without placement queries."""

    if maximum_runs_per_role <= 0:
        raise ValueError("cross registration bound must be positive")
    if type(defer_membership) is not bool:
        raise ValueError("cross registration defer_membership must be bool")
    if (type(maximum_membership_visits) is not int or not 0 <= maximum_membership_visits <= MAXIMUM_MEMBERSHIP_VISITS
            or type(initial_retained_scope_prefix_bytes) is not int or initial_retained_scope_prefix_bytes < 0):
        raise ValueError('Cross registration shared membership allowance is invalid')
    if photo_frame_scope is not None:
        scope = photo_frame_scope
        if (not isinstance(scope, PhotoFrameMeasurementScope)
                or not isinstance(top_measurement, PhotoFrameMeasurementView)
                or not isinstance(bottom_measurement, PhotoFrameMeasurementView)
                or scope.domain != top_measurement.domain or scope.domain != bottom_measurement.domain
                or scope.original_top_query != top_measurement.parent.query
                or scope.original_bottom_query != bottom_measurement.parent.query
                or scope.registered_trace_coordinates_px != top_measurement.query.trace_positions_px
                or scope.registered_trace_coordinates_px != bottom_measurement.query.trace_positions_px
                or width_axis != scope.domain.width_axis
                or height_axis != top_measurement.query.boundary_axis
                or lane_reference_trace_px != scope.domain.common_interior_px.center
                or height_scale_px_per_mm != top_measurement.query.boundary_axis_scale_px_per_mm
                or height_scale_px_per_mm != bottom_measurement.query.boundary_axis_scale_px_per_mm):
            raise ValueError('alternative Cross anchors require their exact independently admitted photo scope')
    if not isinstance(native_peak_associations, tuple):
        raise ValueError('native coverage retention requires an immutable complete parent tuple')
    if native_peak_associations:
        if (photo_frame_scope is None or not isinstance(native_peak_associations, tuple)
                or len(native_peak_associations) != 2
                or any(not isinstance(item, NativePhotoPeakAssociation) or not item.complete
                       for item in native_peak_associations)):
            raise ValueError('native coverage retention requires its exact complete photo scope')
        for association, measurement in zip(native_peak_associations,
                (top_measurement, bottom_measurement), strict=True):
            validate_native_photo_peak_association(association, measurement,
                registered_traces=photo_frame_scope.registered_trace_coordinates_px,
                reference_trace_px=lane_reference_trace_px)
    qualified = cross_registration_runs(profile)
    qualified_top = tuple(
        run for run in qualified if run.role_hint == BoundaryRole.TOP
    )
    qualified_bottom = tuple(
        run for run in qualified if run.role_hint == BoundaryRole.BOTTOM
    )
    if (
        len(qualified_top) > maximum_runs_per_role
        or len(qualified_bottom) > maximum_runs_per_role
    ):
        return RegisteredCrossEvidence(
            top_bindings=(),
            bottom_bindings=(),
            observations=(),
            fit_attempt_count=0,
            registered_top_run_count=len(qualified_top),
            registered_bottom_run_count=len(qualified_bottom),
        )
    observations_by_role: dict[BoundaryRole, dict[str, PhotoBoundaryObservation]] = {
        BoundaryRole.TOP: {},
        BoundaryRole.BOTTOM: {},
    }
    path_indices = {
        role: {frozenset(parent.result.paths[index]): index for index in parent.eligible_path_indices}
        for role, parent in zip((BoundaryRole.TOP, BoundaryRole.BOTTOM), native_peak_associations)
    }
    original_path_runs = {}
    fit_attempt_count = 0
    for run in qualified:
        measurement = (
            top_measurement
            if run.role_hint == BoundaryRole.TOP
            else bottom_measurement
        )
        observation = fit_format_bound_boundary_observation(
            measurement,
            transition_ids=run.transition_ids,
            role=run.role_hint,
            source_axis_long=width_axis,
            boundary_axis_scale_px_per_mm=height_scale_px_per_mm,
            # A local line is measurement, not template-wide authority.
            # Family refitting must receive these fragments so it can prove
            # the complete transition union across independent regions.
            minimum_independent_support_regions=1,
        )
        fit_attempt_count += 1
        if observation is None:
            continue
        key = str(observation.observation_id)
        observations_by_role[run.role_hint].setdefault(key, observation)
        if path_indices.get(run.role_hint) and isinstance(observation.fit_receipt, RobustLineFitReceipt):
            raw = frozenset(run.transition_ids)
            index = path_indices[run.role_hint].get(raw)
            if index is not None and set(observation.transition_ids) < raw:
                original_path_runs.setdefault((run.role_hint, index), (run.run_id, observation.observation_id))
    merged_observations: list[PhotoBoundaryObservation] = []
    family_resolutions: list[CrossBoundaryFamilyResolution] = []
    anchor_competitions = []
    family_compatibility_count = 0
    for index, (role, measurement) in enumerate((
        (BoundaryRole.TOP, top_measurement),
        (BoundaryRole.BOTTOM, bottom_measurement),
    )):
        values, attempts, resolutions, compatibility_count, alternatives = _merge_registered_cross_families(
            tuple(observations_by_role[role].values()),
            measurement=measurement,
            role=role,
            width_axis=width_axis,
            height_scale_px_per_mm=height_scale_px_per_mm,
            allow_anchor_alternatives=photo_frame_scope is not None,
            native_peak_association=(native_peak_associations[index] if native_peak_associations else None),
        )
        fit_attempt_count += attempts
        family_compatibility_count += compatibility_count
        merged_observations.extend(values)
        family_resolutions.extend(resolutions)
        anchor_competitions.extend(alternatives)
    conditional_ids: dict[ObservationId, set[str]] = {}
    for family in family_resolutions:
        if family.use == CrossBoundaryFamilyUse.CONDITIONAL_PROPOSAL:
            for identity in family.final_observation_ids:
                conditional_ids.setdefault(identity, set()).add(family.family_id)
    native_position_projection_count = 0
    native_position_projection_vertex_count = 0
    registered = {}
    # Identical native identities share one immutable registration. Keep the
    # former last-value semantics without repeating its projection work.
    for observation in {str(item.observation_id): item for item in merged_observations}.values():
        binding = CrossRoleBinding.from_measurement(
            _canonical_cross_run(
                observation,
                top_measurement
                if observation.role == BoundaryRole.TOP
                else bottom_measurement,
            ),
            observation,
            lane_reference_trace_px=lane_reference_trace_px,
            boundary_axis=height_axis,
        )
        projection_count, vertex_count = _native_position_projection_work(observation)
        native_position_projection_count += projection_count
        native_position_projection_vertex_count += vertex_count
        registered[str(observation.observation_id)] = (
            replace(binding, conditional_family_ids=tuple(sorted(
                conditional_ids.get(observation.observation_id, ())))),
            observation,
        )
    ordered = tuple(
        registered[key]
        for key in sorted(
            registered,
            key=lambda identity: (
                registered[identity][0].coordinate_interval_px.center,
                identity,
            ),
        )
    )
    registered = RegisteredCrossEvidence(
        top_bindings=tuple(
            binding
            for binding, _observation in ordered
            if binding.role == BoundaryRole.TOP
        ),
        bottom_bindings=tuple(
            binding
            for binding, _observation in ordered
            if binding.role == BoundaryRole.BOTTOM
        ),
        observations=tuple(observation for _binding, observation in ordered),
        fit_attempt_count=fit_attempt_count,
        registered_top_run_count=len(qualified_top),
        registered_bottom_run_count=len(qualified_bottom),
        family_resolutions=tuple(
            sorted(family_resolutions, key=lambda item: item.family_id)
        ),
        family_compatibility_evaluation_count=family_compatibility_count,
        native_position_projection_count=native_position_projection_count,
        native_position_projection_vertex_count=native_position_projection_vertex_count,
        anchor_competitions=tuple(sorted(anchor_competitions, key=lambda item: item.competition_id)),
    )
    if native_peak_associations:
        registered = _complete_missing_native_photo_paths(
            registered, native_peak_associations, original_path_runs, measurements=(top_measurement, bottom_measurement),
            width_axis=width_axis, height_axis=height_axis, height_scale_px_per_mm=height_scale_px_per_mm,
            lane_reference_trace_px=lane_reference_trace_px)
    if defer_membership:
        return registered
    return register_cross_membership(
        registered, top_measurement=top_measurement, bottom_measurement=bottom_measurement,
        width_axis=width_axis, height_axis=height_axis, height_scale_px_per_mm=height_scale_px_per_mm,
        lane_reference_trace_px=lane_reference_trace_px,
        maximum_runs_per_role=maximum_runs_per_role,
        maximum_membership_visits=maximum_membership_visits,
        initial_retained_scope_prefix_bytes=initial_retained_scope_prefix_bytes,
    )


def local_cross_refinement_seeds(top_bindings, bottom_bindings) -> tuple[CrossRoleBinding, ...]:
    """Find bindings with the original role and support required to start a local fit."""
    return tuple(
        binding
        for binding in (*top_bindings, *bottom_bindings)
        if binding.role_authorized
        and not binding.conditional_family_ids
        and binding.canonical_direction_degrees is not None
        and binding.full_direction_interval_degrees is not None
        and binding.has_independent_spatial_support
    )


def local_cross_refinement_anchors(
    top_bindings, bottom_bindings, fixed_height_px, domains, *, seeds=None, stock_cross_traces=(),
    source_direction: SharedStripDirection | None = None,
):
    """Return every scope of the existing generator before its single fit."""
    if not domains:
        return ()
    if seeds is None:
        seeds = local_cross_refinement_seeds(top_bindings, bottom_bindings)
    stock = frozenset(stock_cross_traces)
    anchors = tuple(
        binding for binding in seeds
        if binding.effective_source_spanning_continuous
        or covers_all_template_domains(binding.trace_coordinates_px, domains)
    )

    def has_direct_opposite_closure(anchor: CrossRoleBinding) -> bool:
        from .template_cross_candidates import _direct_candidate
        opposites = (
            bottom_bindings
            if anchor.role == BoundaryRole.TOP
            else top_bindings
        )
        expected = (
            _add(anchor.full_interval_px, fixed_height_px)
            if anchor.role == BoundaryRole.TOP
            else FiniteInterval(
                anchor.full_interval_px.minimum - fixed_height_px.maximum,
                anchor.full_interval_px.maximum - fixed_height_px.minimum,
            )
        )
        for opposite in opposites:
            if (
                opposite.evidence != CrossEvidence.DIRECT
                or opposite.conditional_family_ids
                or not opposite.role_authorized
                or not opposite.has_independent_spatial_support
                or expected.maximum < opposite.full_interval_px.minimum
                or opposite.full_interval_px.maximum < expected.minimum
            ):
                continue
            shared = set(anchor.trace_coordinates_px).intersection(opposite.trace_coordinates_px)
            if len(shared) < MINIMUM_INDEPENDENT_SUPPORT_REGIONS:
                continue
            anchor_direction = anchor.full_direction_interval_degrees
            opposite_direction = opposite.full_direction_interval_degrees
            # A measured whole-strip direction can independently admit two
            # full native sides even if the local slope ranges do not touch.
            # A fragment or a conditional line still needs its own closure.
            whole_pair = source_direction is not None and all(
                item.evidence == CrossEvidence.DIRECT and item.measurement_scope_id is None
                and item.role_authorized and not item.conditional_family_ids
                and item.full_direction_interval_degrees is not None
                and item.effective_source_spanning_continuous for item in (anchor, opposite))
            if whole_pair and independent_spatial_support_count(
                    anchor.trace_coordinates_px + opposite.trace_coordinates_px,
                    tuple(shared - stock)) < MINIMUM_INDEPENDENT_SUPPORT_REGIONS:
                continue
            if (not whole_pair and anchor_direction is not None and opposite_direction is not None
                    and (anchor_direction.maximum < opposite_direction.minimum
                         or opposite_direction.maximum < anchor_direction.minimum)):
                continue
            top, bottom = ((anchor, opposite) if anchor.role == BoundaryRole.TOP else (opposite, anchor))
            candidate, _failure = _direct_candidate(top, bottom,
                fixed_height=fixed_height_px, canonical_height_px=fixed_height_px.center,
                minimum_shared_trace_support=MINIMUM_INDEPENDENT_SUPPORT_REGIONS,
                longitudinal_support_domain_groups_px=domains, stock_cross_traces=stock,
                source_direction=source_direction if whole_pair else None)
            if (candidate is None or not candidate.direction_ready
                    or candidate.longitudinal_projection_authority.state != EvidenceState.SUPPORTED):
                continue
            return True
        return False

    return tuple(anchor for anchor in anchors if not has_direct_opposite_closure(anchor))


def evaluate_local_cross_refinement(
    anchor: CrossRoleBinding, measurement: PhotoBoundaryMeasurementSet,
    *, width_axis: BoundaryAxis, height_axis: BoundaryAxis,
    height_scale_px_per_mm: PositiveInterval, lane_reference_trace_px: float,
    fixed_height_px: FiniteInterval, canonical_height_px: float,
    registered_observations: tuple[PhotoBoundaryObservation, ...],
) -> LocalCrossRefinementScope:
    """Replay the original nearest-transition generator once, preserving rejection."""
    refinement_radius_px = max(canonical_height_px - fixed_height_px.minimum,
        fixed_height_px.maximum - canonical_height_px) + (
        PHOTO_BOUNDARY_MEASUREMENT_SPEC.local_window_mm * height_scale_px_per_mm.maximum)
    opposite_role = BoundaryRole.BOTTOM if anchor.role == BoundaryRole.TOP else BoundaryRole.TOP
    by_trace = {}
    for transition in measurement.transitions:
        by_trace.setdefault(transition.trace_coordinate_px, []).append(transition)
    decisions = []
    for trace in measurement.query.trace_positions_px:
        expected = _project_cross_anchor(anchor, trace_coordinate_px=trace,
            lane_reference_trace_px=lane_reference_trace_px, canonical_height_px=canonical_height_px)
        local = []
        for transition in by_trace.get(trace, ()):
            distance = _interval_distance(transition.physical_position_interval_px, expected)
            if distance[0] <= refinement_radius_px:
                local.append((distance, transition))
        distances = sorted(local, key=lambda item: (item[0][0], item[0][1], str(item[1].transition_id)))
        ambiguous = bool(len(distances) > 1 and distances[0][0][1] >= distances[1][0][0] - 1.0e-9)
        selected = distances[0][1].transition_id if distances and not ambiguous else None
        decisions.append(LocalCrossRefinementTraceSelection(trace, selected, ambiguous))
    selected = tuple(x.selected_transition_id for x in decisions if x.selected_transition_id is not None)
    covered = tuple(item for item in registered_observations if set(item.transition_ids).intersection(selected))
    covered_ids = tuple(sorted((item.observation_id for item in covered), key=str)) if (
        selected and set(selected).issubset({raw for item in covered for raw in item.transition_ids})) else ()
    observation = fit_format_bound_boundary_observation(measurement, transition_ids=selected,
        role=opposite_role, source_axis_long=width_axis,
        boundary_axis_scale_px_per_mm=height_scale_px_per_mm,
        minimum_independent_support_regions=MINIMUM_INDEPENDENT_SUPPORT_REGIONS) if selected else None
    binding = None if observation is None else CrossRoleBinding.from_measurement(
        _canonical_cross_run(observation, measurement), observation,
        lane_reference_trace_px=lane_reference_trace_px, boundary_axis=height_axis)
    return LocalCrossRefinementScope(anchor, measurement.query.query_id, measurement.coverage.complete,
        tuple(decisions), covered_ids, observation, binding)


def local_cross_refinements_closed(receipt: CrossRegistrationWorkReceipt) -> bool:
    """Only complete, independently reproducible structural rejections close a scope."""
    return (len(receipt.local_refinement_scopes) == receipt.local_refinement_scope_count
            and all(scope.closed_structural_rejection for scope in receipt.local_refinement_scopes))


LOCAL_CROSS_REFINEMENT_CACHE_BYTES = 128 * 1024


class LocalCrossRefinementCache:
    """Reuse the same original opposite-side measurement within one source."""

    def __init__(self):
        self._scopes = {}
        self.retained_bytes = 0

    def evaluate(self, anchor, measurement, **geometry):
        observations = geometry['registered_observations']
        reference = geometry['lane_reference_trace_px']
        key = (anchor.observation_id, measurement.query.query_id, geometry['width_axis'], geometry['height_axis'],
               geometry['height_scale_px_per_mm'], float(reference).hex(), geometry['fixed_height_px'],
               geometry['canonical_height_px'])
        prior = self._scopes.get(key)
        if prior is not None:
            parent, source, scope = prior
            if parent is measurement and source is observations and scope.anchor == anchor:
                return scope
        scope = evaluate_local_cross_refinement(anchor, measurement, **geometry)
        # Retain only one entry for a key. A different input always uses its
        # own calculation, including when it has the same registered names.
        size = 8192 + 1024 * len(scope.trace_selections) + 128 * len(scope.covered_observation_ids)
        if prior is None and self.retained_bytes + size <= LOCAL_CROSS_REFINEMENT_CACHE_BYTES:
            self._scopes[key] = measurement, observations, scope
            self.retained_bytes += size
        return scope


def register_template_local_cross_refinements(
    registered: RegisteredCrossEvidence,
    *,
    top_measurement: PhotoBoundaryMeasurementSet,
    bottom_measurement: PhotoBoundaryMeasurementSet,
    width_axis: BoundaryAxis,
    height_axis: BoundaryAxis,
    height_scale_px_per_mm: PositiveInterval,
    lane_reference_trace_px: float,
    fixed_height_px: FiniteInterval,
    canonical_height_px: float,
    longitudinal_support_domain_groups_px: tuple[tuple[FiniteInterval, ...], ...],
    seed_bindings: tuple[CrossRoleBinding, ...] | None = None,
    stock_cross_traces: tuple[int, ...] = (),
    refinement_cache: LocalCrossRefinementCache | None = None,
    source_direction: SharedStripDirection | None = None,
) -> RegisteredCrossEvidence:
    """Refine the missing cross side inside a template-projected local window.

    The measurements were registered and completed before placement fitting.
    A source-wide, role-authorized direct side plus fixed H predicts one finite
    corridor on the opposite measurement.  At each trace only a uniquely
    nearest physical transition may enter the single robust refit.  Therefore
    this pass neither rereads pixels nor turns the template into evidence.
    """

    if not isinstance(registered, RegisteredCrossEvidence):
        raise TypeError("cross refinement requires registered evidence")
    if fixed_height_px.minimum <= 0.0:
        raise ValueError("cross refinement height must be positive")
    if not fixed_height_px.contains(canonical_height_px, epsilon=1.0e-9):
        raise ValueError("canonical cross height leaves physical authority")
    domains = tuple(longitudinal_support_domain_groups_px)
    if not domains:
        return registered

    anchors = local_cross_refinement_anchors(registered.top_bindings, registered.bottom_bindings,
        fixed_height_px, domains, seeds=seed_bindings, stock_cross_traces=stock_cross_traces,
        source_direction=source_direction)
    if not anchors:
        return registered
    observations = {
        str(item.observation_id): item for item in registered.observations
    }
    bindings = {
        str(item.observation_id): item
        for item in (*registered.top_bindings, *registered.bottom_bindings)
    }
    fit_attempt_count = registered.fit_attempt_count
    local_refinement_scope_count = registered.local_refinement_scope_count
    native_position_projection_count = registered.native_position_projection_count
    native_position_projection_vertex_count = registered.native_position_projection_vertex_count

    scopes = list(registered.local_refinement_scopes)
    evaluate = evaluate_local_cross_refinement if refinement_cache is None else refinement_cache.evaluate
    for anchor in anchors:
        local_refinement_scope_count += 1
        scope = evaluate(anchor,
            bottom_measurement if anchor.role == BoundaryRole.TOP else top_measurement,
            width_axis=width_axis, height_axis=height_axis, height_scale_px_per_mm=height_scale_px_per_mm,
            lane_reference_trace_px=lane_reference_trace_px, fixed_height_px=fixed_height_px,
            canonical_height_px=canonical_height_px, registered_observations=registered.observations)
        scopes.append(scope)
        fit_attempt_count += bool(scope.selected_transition_ids)
        projection_count, vertex_count = _native_position_projection_work(scope.fitted_observation)
        native_position_projection_count += projection_count
        native_position_projection_vertex_count += vertex_count
        if not scope.can_register:
            continue
        observation, binding = scope.fitted_observation, scope.fitted_binding
        binding = replace(
            binding,
            evidence=CrossEvidence.TEMPLATE_LOCAL_REFINEMENT,
        )
        key = str(observation.observation_id)
        observations.setdefault(key, observation)
        bindings.setdefault(key, binding)

    ordered = tuple(
        bindings[key]
        for key in sorted(
            bindings,
            key=lambda identity: (
                bindings[identity].coordinate_interval_px.center,
                identity,
            ),
        )
    )
    ordered_observations = tuple(
        observations[key] for key in sorted(observations)
    )
    return replace(registered,
        top_bindings=tuple(
            item for item in ordered if item.role == BoundaryRole.TOP
        ),
        bottom_bindings=tuple(
            item for item in ordered if item.role == BoundaryRole.BOTTOM
        ),
        observations=ordered_observations,
        fit_attempt_count=fit_attempt_count,
        local_refinement_scope_count=local_refinement_scope_count,
        local_refinement_scopes=tuple(scopes),
        native_position_projection_count=native_position_projection_count,
        native_position_projection_vertex_count=native_position_projection_vertex_count,
    )
