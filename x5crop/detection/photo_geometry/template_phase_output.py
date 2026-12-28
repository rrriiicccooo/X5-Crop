"""Validate every registered phase member with its own output context.

This portfolio is conditional evidence over the complete recorded producers.
It does not select a phase, grant an ordinal mapping, or publish an output.
"""

from __future__ import annotations

from dataclasses import dataclass, field, fields, replace
from functools import cached_property
from enum import Enum

from ...domain import EvidenceState, FiniteInterval, ObservationId
from ...run_local_identity import run_local_id
from .lane_preparation import (
    CrossContextWork, CrossProjectionWorkBoundError,
    prepare_template_cross_context,
)
from .model import BoundaryAxis, PHOTO_BOUNDARY_MEASUREMENT_SPEC, QueryPurpose
from .native_aperture_compartments import NativeApertureCompartmentEvidence
from .native_connected_optical_terminals import apply_connected_exterior_terminals
from .native_divider_ordinal import DividerOrdinalMeasurement
from .native_paired_advance import paired_grid_advance
from .native_separated_coverage import FullScanProtection, SeparatedProtection
from .native_exterior_strip import ExteriorStripProtection
from .native_profile_scan import ProfileScanProtection
from .native_profile_surround import SurroundProtection
from .native_profile_tail import TailScanProtection, tail_cuts
from .native_tapered_scan import TaperedScanProtection
from .native_interior_field import InteriorFieldProtection
from .native_closing_field import ClosingFieldProtection
from .native_projected_scan import ProjectedScanProtection
from .template_projected_output import projected_transverse
from .template_strip_output import (
    StripMemberProtection, TailWidth, alternative_obligations, distant_cross_extrapolations, has_projected_scan,
    independent_strip_height, covered_strip_rows, strip_prior_supported,
    strip_history_protection, strip_scan, strip_supports, strip_work,
    enclosing_obligations, is_enclosing_strip, measured_strip_windows, strip_history, strip_witnesses_covered,
)
from .template_bracketed_output import (
    BracketedProtection, InteriorScanProtection, RegisteredEndWidth, TransverseScanProtection, partition_protection,
)
from .template_short_end_output import ShortEndProtection, history_cost
from .native_raster_guarded_partition import GuardedRasterOrdinalEvidence
from .native_guarded_opposite_face import refute_guarded_opposite_face
from .native_first_strip_scene import RetiredSceneEnd
from .native_guarded_divider_band import install_guarded_stock_band, missing_guarded_band_role
from .native_guarded_divider_width import guarded_width_role_faces
from .native_guarded_lattice_scene import (
    GuardedBoundRoleRefutation, GuardedUnboundRoleRefutation,
    refute_authorized_guarded_model_roles, refute_guarded_bound_roles,
)
from .native_guarded_scene_aperture import GuardedSceneApertureFace, guarded_scene_aperture_supports
from .native_compartment_output import _cover_measured_intervals
from .native_material_compartments import NativeCompartmentRoleRefutation
from .native_registered_contacts import RegisteredEntryConflict, registered_entry_conflict
from .native_ordinal_role_evidence import local_binding_partition, ordinal_role_check_work
from .native_partition_anchor import (
    AggregateStockConflict, PartitionAnchorConflict, PartitionReferenceConflict, partition_anchor_bytes,
    refute_aggregate_wall, refute_partition_anchor,
)
from .native_terminal_content import NativeSceneRoleRefutation, NativeTerminalRoleRefutation
from .native_paired_roles import (
    DividerSpanConflict, OriginalTraceWidthCrossing, PairedExteriorConflict, PairedInteriorWidthConflict,
    projected_end_span_conflict,
)
from .native_signed_stock_crossing import RegisteredWallCrossing, SignedStockCrossing
from .native_terminal_stock_protection import TerminalStockRoleRefutation, terminal_stock_role_conflicts
from .output_model import CommonOutputFootprint, DirectUseBudgetAssessment, OutputBoundaryUse, OutputFootprint
from .source_geometry import SourceGeometryReconciliation, SourceScanGeometry
from .template_adjacency_topology import PhaseCandidateAdjacencyAssessment, assess_phase_candidate_adjacency
from .template_cross_model import CrossFailureKind, CrossFitStatus
from .template_direct_role_aperture_domain import assess_direct_role_aperture_domain_authority
from .template_direct_role_authority import (
    DirectRoleInputPreparation, assess_direct_role_binding_authority, intrinsic_direct_role_authority_bases,
)
from .template_material_pair import InteriorMaterialHoldout, measure_material_pair, pair_check_bounds
from .template_feasible_geometry import project_format_placement
from .template_frame_width import (
    SourceFrameWidthAuthority, SourceFrameWidthAuthorityFailureKind,
    calibrate_source_frame_width,
)
from .template_family_membership import MembershipState
from .template_common_source_size import (
    CommonSourceSizeProof, DirectFrameHeightObservation, common_source_size_work_bound,
    prove_common_source_size, unavailable_common_source_size,
)
from .template_guarded_phase_output import GuardedEnclosingPhaseOutput
from .template_terminal_exterior import terminal_cross_cost, terminal_cross_protection
from .template_lattice_authority import global_lattice_authority_matches_fit
from .template_measurement_plan_model import MAX_CROSS_PAIRS, MAX_WORK_UNITS
from .template_model import (SequenceFit, SeparatorRelation, SourceFrameWidthAuthorityBasis,
    TemplateSearchReceipt, adjacency_relation_evidence_identity)
from .template_model import MAX_TEMPLATE_FIT_PASSES
from .template_member_numeric_work import MemberNumericWork, MemberNumericWorkBoundExceeded, exact_frozen_value_equal
from .template_output import (
    _output_footprint_from_template_placement, common_direct_use_budget_assessment, common_phase_output_footprint,
    rebind_output_footprints, template_direct_use_budget_assessment,
)
from .template_phase_candidate_model import _phase_residual_compatible
from .template_phase_membership import (
    PhaseCompetitionMember, PhaseCompetitionScope, fixed_member_projection_preserves_bindings,
)
from .template_phase_model import (
    GlobalLatticeAuthorityEvidence, PhaseCandidateAuthorityProjection,
    PhaseFailureKind, PhaseFitResult, PhaseFitStatus, best_placement_lattice_authority,
)
from .template_phase_observations import _refine_local_role_bindings
from .template_strip_end import NestedStripEnd, nested_end_site
from .template_strip_completion import (
    fixed_strip_conflict, measured_strip_faces, recover_strip_faces, strip_plan_cost, strip_recovery_cost, strip_recovery_plan,
)
from .template_initial_projection import (
    PhaseMemberInitialProjection, closing_grid_candidate, initial_mapping_allowed, initial_projection_bounds,
    initial_projection_retained_bytes,
    material_pair_candidate, measured_stripe_anchor, original_measurement_scope, registered_inputs_match,
    signed_strip_grid_candidate, signed_strip_grid_work,
)
from .template_phase_projection import (
    CandidateProjectionWork, CandidateProjectionWorkBoundError, candidate_projection_work_bound,
    restore_compartment_local_roles,
)
from .template_phase_refinement import (
    _apply_final_lattice_contract, _attach_selected_candidate_authorities,
    _project_late_local_candidate, conditional_phase_geometry_failure,
)
from .template_placement import FormatPlacement, compose_format_placement, resolved_cross_support_domains_px
from .template_coarse_sides import CoarsePairGeometryPreparation
from .template_residual import AdjacencyRelationAnalysis, derive_adjacency_relations
from .template_adjacency_coverage import AdjacencyCoveragePreparation
from .template_native_grid_association import (
    NativeGridAssociationProof, assess_native_grid_association,
    native_grid_relation_ordinals, native_grid_work_bound, native_grid_bytes_bound, native_grid_member_work_bound,
)
from .template_phase_admission import (
    PhaseMemberAdmissionProof, assess_phase_member_admission,
    admission_proof_work_bound, admission_proof_bytes_bound,
)
from .native_guarded_scene_rays import NativeSameTraceSceneRoleRefutation
from .template_member_refutation import PhaseMemberPhysicalRefutation, phase_member_physical_refutation
from .native_stripe_width import StripeSceneConflict, refute_stripe_start, stripe_window_contains_proof
from .native_interior_pair_conflict import (
    InteriorGapConflict, InteriorPairConflict, covers_interior_pair, pair_scratch, refute_interior_pair,
    InteriorProfileConflict, TransverseCellConflict, TransverseContactConflict, refute_strip_departure, refute_transverse_cell,
)
from .native_reserved_role import ReservedRoleConflict, refute_reserved_role
from .native_tapered_faces import ReversedFaceConflict, refute_reversed_face
from .template_projection_snapshots import PhaseProjectionSnapshot
from .template_registration import LOCAL_CROSS_REFINEMENT_CACHE_BYTES, LocalCrossRefinementCache
from .template_photo_support_reuse import MAX_RETAINED_BYTES as PHOTO_SUPPORT_REUSE_BYTES, PhotoDomainSupportPreparation
from .template_phase_native_output import (
    ConditionalNativeFramePreparation, NativePhaseOutputFailure, PhaseMemberNativeOutputProof,
)
from .template_raster_axis_coverage import (
    RasterAxisCoverage, common_raster_starts, plan_scanner_stock_axis_coverage, raster_axis_coverage_bounds,
    RasterAxisProjection, raster_projection_lines, scanner_stock_axis_input,
)
from .template_output_qualification import (
    PhaseMemberCrossInput, PhaseMemberCrossCompetition, PhaseMemberCrossContext,
    PhaseMemberOutputGap, _member_registration_ids,
    assert_independent_output_geometry, output_qualification_work_bound,
    output_qualification_bytes_bound, output_qualification_partial_role_count,
)


class PhaseMemberDisposition(str, Enum):
    QUALIFIED_OUTPUT = "qualified_output"
    PHYSICALLY_REFUTED = "physically_refuted"
    UNRESOLVED = "unresolved"


# Separate validation work from the measurement compiler's single-pass budget.
# At most the existing six producer passes are retained. Each owner's local
# numerical bounds still apply; reaching this aggregate cap invalidates the
# complete proof, including any already evaluated prefix.
MAX_COMPLETE_PHASE_OUTPUT_WORK_UNITS = MAX_TEMPLATE_FIT_PASSES * MAX_WORK_UNITS


class _MemberGeometryMemo:
    """References to original, unadjusted footprints within one lane and one complete replay."""

    reserved_bytes = 64 * 1024

    def __init__(self):
        self.entries = []
        self.remaining = 65536

    def lookup(self, placement, measured, available):
        if not self.entries or not self.remaining or available <= self.remaining:
            return (), 0
        work = MemberNumericWork(self.remaining)
        try:
            for prior, cells, outputs in self.entries:
                # Prefer inexpensive mismatches, but never authorize from a
                # subset of fields. Include every original protection.
                if not exact_frozen_value_equal(measured, cells, work, signed_zero=True):
                    continue
                if all(exact_frozen_value_equal(getattr(placement, f.name), getattr(prior, f.name),
                        work, signed_zero=True) for f in fields(placement) if f.name != 'placement_id'):
                    self.remaining -= work.charged_work_units
                    return rebind_output_footprints(outputs, placement, measured_cells=measured), work.charged_work_units
        except MemberNumericWorkBoundExceeded:
            self.remaining = 0
            return (), work.maximum_work_units
        self.remaining -= work.charged_work_units
        return (), work.charged_work_units

    def retain(self, placement, measured, outputs):
        if (self.remaining and len(self.entries) < MAX_TEMPLATE_FIT_PASSES and len(measured) <= 16
                and len(outputs) == placement.output_slot_count):
            self.entries.append((placement, measured, outputs))


def _physical_relation_identities(relations):
    return frozenset(adjacency_relation_evidence_identity(item) for item in relations
                     if not isinstance(item, SeparatorRelation) or item.is_measured)


@dataclass(frozen=True)
class PhaseMemberAdjacencyPropagation:
    """One registered-fact refit; the original producer member stays intact."""

    input_fit: SequenceFit
    analysis: AdjacencyRelationAnalysis
    projection: PhaseCandidateAuthorityProjection
    output_fit: SequenceFit | None

    def __post_init__(self) -> None:
        before = _physical_relation_identities(self.input_fit.adjacency_relations)
        measured = _physical_relation_identities(self.analysis.relations)
        if not measured - before or self.analysis.unresolved_reason is not None:
            raise ValueError("member adjacency propagation requires a new registered physical fact")
        facts = self.projection.input_direct_role_authority.facts
        if (tuple(fact.role_index for fact in facts) != tuple(index for index, binding
                in enumerate(self.input_fit.role_bindings) if binding is not None)
                or any(self.input_fit.role_bindings[fact.role_index].observation_id != fact.observation_id
                       for fact in facts)):
            raise ValueError("member adjacency propagation borrowed another native authority ledger")
        if (self.output_fit is not None) != self.projection.eligible:
            raise ValueError("member adjacency propagation changed its projection outcome")
        if self.output_fit is not None and (
                not before.issubset(measured)
                or self.output_fit.template != self.input_fit.template
                or self.output_fit.phase_lattice_fit.integer_slot_offset
                    != self.input_fit.phase_lattice_fit.integer_slot_offset
                or not fixed_member_projection_preserves_bindings(
                    self.input_fit, self.output_fit, self.projection)
                or tuple(map(adjacency_relation_evidence_identity, self.output_fit.adjacency_relations))
                    != tuple(map(adjacency_relation_evidence_identity, self.analysis.relations))):
            raise ValueError("member adjacency propagation changed native bindings or registered relation evidence")


@dataclass(frozen=True)
class PhaseMemberStockBandCompletion:
    band_id: ObservationId
    previous_fit: SequenceFit
    recovered_roles: tuple[tuple[int, ObservationId], ...]
    propagation: PhaseMemberAdjacencyPropagation
    next_band_id: ObservationId | None = None
    nested_end: NestedStripEnd | None = None
    first_band_id: ObservationId | None = None

    def __post_init__(self) -> None:
        expected, actual = restore_compartment_local_roles(self.previous_fit, self.propagation.input_fit,
                                                            self.recovered_roles)
        if (not self.recovered_roles or actual != self.recovered_roles or expected != self.propagation.input_fit
                or not any(isinstance(item, SeparatorRelation) and item.separator_band_observation_id == self.band_id
                           for item in self.propagation.analysis.relations)):
            raise ValueError('member stock-band completion changed earlier roles or its original material band')
        if self.next_band_id is None and len(actual) != 1:
            raise ValueError('a single measured wall recovers one missing face')
        if self.next_band_id is not None and (
                self.propagation.output_fit is None or self.propagation.projection.projected_out_bindings
                or self.propagation.projection.input_direct_role_authority.state != EvidenceState.SUPPORTED
                or not measured_strip_faces((self.band_id, self.next_band_id), actual, self.propagation.analysis.relations,
                                            first_band_id=self.first_band_id)):
            raise ValueError('recovered frame requires both measured walls with the original identities')
        if self.first_band_id is not None and self.next_band_id is None:
            raise ValueError('retired end needs its independently measured neighbouring walls')
        link = self.nested_end
        if link is not None and (self.next_band_id is None or link.band_id != self.band_id
                or tuple(i for i, _ in actual if i != 1) != (2*link.ordinal, 2*link.ordinal+1)
                or not any(isinstance(r, SeparatorRelation) and link.matches(r)
                           for r in self.propagation.analysis.relations)):
            raise ValueError('nested strip ending lost the original band, bound ending or measured interval')


def _refit_stock_faces(lane, scope, inputs, propagation, completed, recovered, keys, preparation, coverage, bound,
                       *, nested_end=None, first_band_id=None):
    """Consume one extra set of registered facts without changing the earlier projection."""
    previous = propagation.output_fit

    def attach(fit, receipt):
        return _attach_selected_candidate_authorities(_conditional_phase(lane, scope, fit, receipt),
            inputs, directly_observed_ordinals=(), direct_role_input_preparation=preparation,
            adjacency_coverage_preparation=coverage, nested_end=nested_end)

    attached = attach(completed, propagation.projection)
    measured = derive_adjacency_relations(completed, attached.adjacency_continuity_observations)
    if (measured.unresolved_reason is not None or not _physical_relation_identities(previous.adjacency_relations)
            < _physical_relation_identities(measured.relations)):
        return None, None
    if len(keys) == 2:
        if not measured_strip_faces(keys, recovered, measured.relations, first_band_id=first_band_id):
            return None, None
    elif not any(isinstance(item, SeparatorRelation) and item.separator_band_observation_id == keys[0]
                 for item in measured.relations):
        return None, None
    output, receipt = _project_late_local_candidate(completed, inputs, allow_direct_rank=True,
        direct_role_input_preparation=preparation, adjacency_relations=measured.relations,
        projection_work=CandidateProjectionWork(), available_projection_work_units=bound)
    if receipt is None:
        raise ValueError("registered stock band lost its additional refit")
    if len(keys) == 2 and (output is None or receipt.projected_out_bindings
                           or receipt.input_direct_role_authority.state != EvidenceState.SUPPORTED):
        return None, None
    step = PhaseMemberStockBandCompletion(keys[0], previous, recovered,
        PhaseMemberAdjacencyPropagation(completed, measured, receipt, output), keys[1] if len(keys) == 2 else None,
        nested_end, first_band_id)
    if output is None:
        return step, None
    phase = attach(output, receipt)
    return step, (output, phase, derive_adjacency_relations(output, phase.adjacency_continuity_observations))


def _prior_neighbor(fit, role):
    """Only a pre-existing edge across this gap can identify a missing face."""
    bindings = fit.role_bindings
    opposite = role + (1 if role % 2 else -1)
    if (not 0 <= opposite < len(bindings) or bindings[role] is not None or bindings[role ^ 1] is not None):
        return None
    return bindings[opposite]


def _width_bridges_empty_frame(fit, recovered_roles, relations):
    """Every recovered face must have its own registered two-sided separator."""
    supported = set()
    for relation in relations:
        if not isinstance(relation, SeparatorRelation) or not relation.is_measured:
            continue
        end = 2 * relation.relation_ordinal - 1
        start = end + 1
        previous = _prior_neighbor(fit, start)
        if previous is not None and previous.observation_id == relation.end_edge_observation_id:
            supported.add((start, relation.next_start_edge_observation_id))
        following = _prior_neighbor(fit, end)
        if following is not None and following.observation_id == relation.next_start_edge_observation_id:
            supported.add((end, relation.end_edge_observation_id))
    return bool(recovered_roles) and supported.issuperset(recovered_roles)


def _own_width_preserved(original, final, fit):
    return (original.basis == final.basis == SourceFrameWidthAuthorityBasis.INDEPENDENT_COMPLETE_FRAMES
            and original.width_px == final.width_px
            and original.matches_placement(fit) and final.matches_placement(fit)
            and set(original.observation_ids).issubset(final.observation_ids)
            and set(original.supporting_frame_ordinals).issubset(final.supporting_frame_ordinals))


def _width_refit_charge(fit, observations, bands, partition, registered):
    from .local_width_intervals import local_width_interval_stage_work_bound

    roles = len(fit.role_bindings)
    facts = observations + 2 * bands
    traces = max((len(p.original_trace_bounds) for p in partition.compartments), default=0)
    return (roles * (facts + 1) + 4 + local_width_interval_stage_work_bound(facts, roles)
            + len(partition.compartments) + observations + 2 * ordinal_role_check_work(roles, traces)
            + candidate_projection_work_bound(fit, observations, bands) + 2 * registered + 64 * roles)


@dataclass(frozen=True)
class PhaseMemberWidthCompletion:
    """A frozen member's complete native pairs can constrain one additional local pass."""

    previous_width: SourceFrameWidthAuthority
    recovered_roles: tuple[tuple[int, ObservationId], ...]
    propagation: PhaseMemberAdjacencyPropagation

    def verify_charge(self, member, producer, partition, observations, bands):
        original = producer.projection if member.initial_projection is None else member.initial_projection.projection
        stages = (original, member.late_projection, member.adjacency_propagation.projection)
        provenance = sum(len(s.projected_out_bindings) for s in stages if s is not None)
        visit_count = self.previous_width.evidence_value_visit_bound
        registered, remainder = divmod(member.work.registered_fact_check_bound - visit_count - provenance, 5)
        expected = _width_refit_charge(self.propagation.input_fit, observations, bands, partition, registered)
        if (registered < observations + bands or remainder
                or member.work.width_completion_work_units != expected
                    + member.source_frame_width_authority.evidence_value_visit_bound):
            raise ValueError("member lost the independent width pass or its registered input charges")

    def validate(self, previous_fit, final_width, final_fit, forbidden):
        step = self.propagation
        expected, actual = restore_compartment_local_roles(previous_fit, step.input_fit, self.recovered_roles)
        if (actual != self.recovered_roles or expected != step.input_fit
                or not _width_bridges_empty_frame(previous_fit, actual, step.analysis.relations)
                or forbidden.intersection(actual) or step.projection.projected_out_bindings
                or step.projection.input_direct_role_authority.state != EvidenceState.SUPPORTED
                or step.output_fit is None or final_fit is None
                or final_fit.template != step.output_fit.template
                or final_fit.role_bindings != step.output_fit.role_bindings
                or final_fit.phase_lattice_fit != step.output_fit.phase_lattice_fit
                or _physical_relation_identities(final_fit.adjacency_relations)
                    != _physical_relation_identities(step.output_fit.adjacency_relations)
                or not self.previous_width.matches_placement(previous_fit)
                or not self.previous_width.matches_placement(step.input_fit)
                or not _own_width_preserved(self.previous_width, final_width, final_fit)):
            raise ValueError("member width completion lost its original independent pairs or native separator")


def _complete_member_roles(lane, scope, fit, phase_input, projection, width, removed, *,
                           intrinsic, local_partition, local_guard, direct_preparation,
                           coverage_preparation, calls, projection_bound):
    candidate = _refine_local_role_bindings(fit, phase_input.observations, phase_input.separator_bands,
        frame_width_authority_px=width.width_px, excluded_role_bindings=frozenset(removed),
        intrinsic_coordinate_authority_ids=frozenset(intrinsic), ordinal_roles=local_partition,
        transition_guard_px=local_guard, direct_role_input_preparation=direct_preparation)
    added = tuple((i, binding.observation_id) for i, binding in enumerate(candidate.fit.role_bindings)
                  if binding is not None and _prior_neighbor(fit, i) is not None)
    if not added or any(identity not in intrinsic or (role, identity) in removed for role, identity in added):
        return candidate, None
    completed, kept = restore_compartment_local_roles(fit, candidate.fit, added)
    if kept != added or not width.matches_placement(completed):
        return candidate, None
    attached = _attach_selected_candidate_authorities(_conditional_phase(lane, scope, completed, projection),
        phase_input, directly_observed_ordinals=(), direct_role_input_preparation=direct_preparation,
        adjacency_coverage_preparation=coverage_preparation, source_frame_width_authority=width)
    measured = derive_adjacency_relations(completed, attached.adjacency_continuity_observations)
    if (measured.unresolved_reason is not None or not _width_bridges_empty_frame(fit, kept, measured.relations)
            or not _physical_relation_identities(fit.adjacency_relations) < _physical_relation_identities(measured.relations)):
        return candidate, None
    output, receipt = _project_late_local_candidate(completed, phase_input, allow_direct_rank=True,
        source_frame_width_authority=width, direct_role_input_preparation=direct_preparation,
        adjacency_relations=measured.relations, projection_work=calls,
        available_projection_work_units=projection_bound)
    if (output is None or receipt is None or receipt.projected_out_bindings
            or receipt.input_direct_role_authority.state != EvidenceState.SUPPORTED
            or not width.matches_placement(output) or not _phase_residual_compatible(output)):
        return candidate, None
    return candidate, PhaseMemberWidthCompletion(width, kept,
        PhaseMemberAdjacencyPropagation(completed, measured, receipt, output))


@dataclass(frozen=True)
class PhaseMemberOutputWork:
    role_lookup_count: int = 0
    local_binding_count: int = 0
    late_projection_count: int = 0
    late_projection_work_bound: int = 0
    late_direct_fit_count: int = 0
    late_nominal_grid_solve_count: int = 0
    late_nominal_grid_solve_success_count: int = 0
    adjacency_refit_count: int = 0
    adjacency_direct_fit_count: int = 0
    adjacency_nominal_grid_solve_count: int = 0
    adjacency_nominal_grid_solve_success_count: int = 0
    adjacency_refit_work_bound: int = 0
    admission_check_bound: int = 0
    native_grid_relation_check_count: int = 0
    native_grid_input_scan_bound: int = 0
    native_grid_projection_work_bound: int = 0
    native_grid_lp_solve_count: int = 0
    qualification_check_work_bound: int = 0
    coverage_input_preparation_count: int = 0
    coverage_corridor_lookup_count: int = 0
    coverage_corridor_preparation_count: int = 0
    phase_authority_check_bound: int = 0
    direct_role_input_lookup_count: int = 0
    direct_role_input_preparation_count: int = 0
    width_evaluation_count: int = 0
    cross_context_count: int = 0
    cross_evaluated_fit_count: int = 0
    coarse_geometry_lookup_count: int = 0
    coarse_geometry_preparation_count: int = 0
    cross_local_fit_count: int = 0
    cross_local_event_count: int = 0
    cross_local_scope_count: int = 0
    cross_local_trace_count: int = 0
    cross_local_anchor_preflight_binding_count: int = 0
    cross_native_position_work_bound: int = 0
    cross_photo_support_role_check_bound: int = 0
    cross_photo_support_work_units: int = 0
    cross_photo_support_retained_bytes: int = 0
    cross_photo_support_peak_temporary_bytes: int = 0
    adjacency_relation_check_count: int = 0
    adjacency_trace_check_count: int = 0
    registered_fact_check_bound: int = 0
    projection_extreme_count: int = 0
    projection_comparison_units: int = 0
    reused_projection_count: int = 0
    composition_count: int = 0
    projection_count: int = 0
    output_evaluation_count: int = 0
    budget_evaluation_count: int = 0
    physical_refutation_check_count: int = 0
    peak_temporary_bytes: int = 0
    local_width_interval_index_work_bound: int = 0
    raw_group_resolution_work_bound: int = 0
    native_frame_output_work_units: int = 0
    native_compartment_check_work_units: int = 0
    local_partition_work_bound: int = 0
    native_removed_face_work_units: int = 0
    stock_band_completion_work_units: int = 0
    width_completion_work_units: int = 0
    initial_projection_work_units: int = 0
    material_pair_work_units: int = 0
    guarded_coverage_work_units: int = 0
    bracketed_size_work_units: int = 0
    fixed_anchor_check_work_units: int = 0

    def __post_init__(self) -> None:
        if any(type(value) is not int or value < 0 for value in self.__dict__.values()):
            raise ValueError("phase member output work must be nonnegative integers")
        if (self.late_projection_count > 1 or self.width_evaluation_count > 1 + bool(self.width_completion_work_units)
                or self.width_completion_work_units and (self.stock_band_completion_work_units or not self.adjacency_refit_count)
                or self.coverage_input_preparation_count > 1
                or self.coverage_corridor_preparation_count > self.coverage_corridor_lookup_count
                or (self.coverage_corridor_lookup_count > 0 and self.coverage_input_preparation_count != 1)
                or self.adjacency_refit_count > 1
                or self.late_direct_fit_count + self.late_nominal_grid_solve_count > self.late_projection_count
                or self.late_nominal_grid_solve_success_count > self.late_nominal_grid_solve_count
                or self.late_projection_work_bound > 0 and not self.late_projection_count
                or self.late_direct_fit_count + self.late_nominal_grid_solve_count > 0 and not self.late_projection_work_bound
                or self.native_grid_lp_solve_count > 2 * self.native_grid_relation_check_count
                or self.native_grid_lp_solve_count > 0 and not self.native_grid_projection_work_bound
                or self.adjacency_direct_fit_count + self.adjacency_nominal_grid_solve_count > self.adjacency_refit_count
                or self.adjacency_nominal_grid_solve_success_count > self.adjacency_nominal_grid_solve_count
                or self.cross_context_count > 1 or self.composition_count > 1
                or self.cross_local_anchor_preflight_binding_count > 0 and not self.cross_context_count
                or self.cross_photo_support_role_check_bound > 0 and not self.cross_context_count
                or self.projection_count + self.reused_projection_count > self.composition_count
                or self.reused_projection_count and (not self.projection_comparison_units or self.projection_extreme_count)
                or self.coarse_geometry_preparation_count > self.coarse_geometry_lookup_count
                or self.direct_role_input_preparation_count > self.direct_role_input_lookup_count
                or self.budget_evaluation_count > self.output_evaluation_count):
            raise ValueError("phase member output exceeded its single reconstruction")


def _member_work_units(work, role_count):
    return (work.role_lookup_count + work.local_binding_count + work.local_width_interval_index_work_bound
        + work.raw_group_resolution_work_bound
        + work.phase_authority_check_bound * role_count
        + work.cross_evaluated_fit_count + work.output_evaluation_count
        + work.budget_evaluation_count + work.cross_local_fit_count
        + work.cross_local_event_count + work.adjacency_relation_check_count
        + work.cross_local_scope_count + work.cross_local_trace_count + work.cross_local_anchor_preflight_binding_count
        + work.cross_native_position_work_bound
        + work.cross_photo_support_role_check_bound
        + work.cross_photo_support_work_units
        + work.adjacency_trace_check_count + work.registered_fact_check_bound
        + work.projection_extreme_count + work.composition_count + work.projection_comparison_units
        + work.projection_count + work.width_evaluation_count + work.cross_context_count
        + work.coarse_geometry_lookup_count + work.coarse_geometry_preparation_count
        + work.direct_role_input_lookup_count + work.direct_role_input_preparation_count
        + work.adjacency_refit_work_bound + work.adjacency_refit_count
        + work.adjacency_direct_fit_count + work.adjacency_nominal_grid_solve_count
        + work.adjacency_nominal_grid_solve_success_count
        + work.coverage_input_preparation_count + work.coverage_corridor_lookup_count
        + work.coverage_corridor_preparation_count + work.admission_check_bound
        + work.native_grid_relation_check_count + work.native_grid_projection_work_bound
        + work.native_grid_lp_solve_count + work.native_grid_input_scan_bound
        + work.qualification_check_work_bound
        + work.late_projection_work_bound + work.late_direct_fit_count
        + work.late_nominal_grid_solve_count + work.late_nominal_grid_solve_success_count
        + work.physical_refutation_check_count + work.native_frame_output_work_units
        + work.native_compartment_check_work_units + work.native_removed_face_work_units
        + work.local_partition_work_bound
        + work.initial_projection_work_units + work.material_pair_work_units
        + work.stock_band_completion_work_units + work.width_completion_work_units + work.guarded_coverage_work_units
        + work.bracketed_size_work_units + work.fixed_anchor_check_work_units)


def _reserve_member_qualification_replay(work, phase, gaps, native_output, available_work_units):
    """Reserve the optional aperture replay before its constructor can run it."""
    partial = output_qualification_partial_role_count(phase, gaps, native_output)
    if not partial:
        return work
    roles = len(phase.best.role_bindings)
    reserved = replace(work, qualification_check_work_bound=output_qualification_work_bound(
        roles, partial_role_count=partial))
    if _member_work_units(reserved, roles) > available_work_units:
        gaps.append(PhaseMemberOutputGap.WORK_BOUND_EXCEEDED)
        return work
    return reserved


def _member_retained_bytes(proof, role_count):
    width = proof.source_frame_width_authority
    width_bytes = (0 if width is None else width.evidence_retained_byte_bound)
    return (4096 + len(proof.output_footprints) * 8192
        + (0 if proof.initial_projection is None else initial_projection_retained_bytes(role_count))
        + (0 if proof.initial_projection is None or proof.initial_projection.protected_pair is None
           else 8192 + 2048*role_count)
        + (0 if proof.phase_assessment is None else len(proof.phase_assessment.best.role_bindings) * 1024)
        + (0 if proof.adjacency_propagation is None else 8192
           + len(proof.adjacency_propagation.input_fit.role_bindings) * 2048)
        + (0 if proof.stock_band_completion is None else 8192
           + len(proof.stock_band_completion.previous_fit.role_bindings) * 3072)
        + (1024 if proof.stock_band_completion is not None and proof.stock_band_completion.nested_end is not None else 0)
        + (0 if proof.width_completion is None else 8192 + role_count * 3072
           + proof.width_completion.previous_width.evidence_retained_byte_bound)
        + (0 if proof.width_before_partition is None else 8192 + 512 * role_count
           + proof.width_before_partition.evidence_retained_byte_bound)
        + 4096 * len(proof.optical_original_outputs)
        + (0 if proof.strip_protection is None else 4096 + 1024*len(proof.guarded_optical_intervals)
           + (256*len(proof.strip_protection.scan.cuts)
              if isinstance(proof.strip_protection.scan, (InteriorFieldProtection, ClosingFieldProtection)) else 0)
           + 768*len(proof.strip_protection.local_coordinates)
           + 128*len(proof.strip_protection.distant_cross_ordinals)
           + 128*sum(len(p) for p in (*proof.strip_protection.alternate_mandatory,
                                      *proof.strip_protection.enclosing_mandatory)))
        + (0 if proof.raster_protection is None else 4096 + 8192 * len(proof.output_footprints)
           + (0 if proof.raster_protection.unavailable_native is None else
              proof.raster_protection.unavailable_native.work.retained_byte_bound))
        + sum(1024 + 192 * len(face.rays) for face in proof.guarded_scene_aperture_faces)
        + (0 if proof.separated_protection is None else 4096 + 512*len(proof.guarded_optical_intervals)
           + 64*len(proof.separated_protection.cut_indices))
        + (0 if proof.admission is None else admission_proof_bytes_bound(role_count))
        + (0 if proof.native_grid_association is None else 4096 + role_count * 2048)
        + (0 if proof.cross_context is None else proof.cross_context.competition.receipt.evaluated_fit_count * 1024)
        + (0 if proof.cross_context is None or proof.cross_context.terminal_protection is None
           else proof.cross_context.terminal_protection.cost_bytes)
        + proof.work.cross_photo_support_retained_bytes
        + width_bytes
        + (0 if proof.physical_refutation is None else 256 + role_count * 32)
        + sum(1024 + 64 * len(item.anchor_ids) for item in proof.compartment_role_conflicts
              if isinstance(item, (GuardedUnboundRoleRefutation, InteriorPairConflict)))
        + sum(2048 for item in proof.compartment_role_conflicts
              if isinstance(item, (InteriorGapConflict, InteriorProfileConflict, TransverseCellConflict, TransverseContactConflict,
                                   RegisteredEntryConflict, ReversedFaceConflict)))
        + sum(1024 + 64 * len(item.transition_ids) for item in proof.compartment_role_conflicts
              if isinstance(item, (GuardedBoundRoleRefutation, PartitionAnchorConflict, AggregateStockConflict)))
        + sum(1024 for item in proof.compartment_role_conflicts
              if isinstance(item, GuardedBoundRoleRefutation) and item.joint_witnesses)
        + sum(3072 + 64 * len(item.transition_ids) for item in proof.compartment_role_conflicts
              if isinstance(item, (PartitionReferenceConflict, StripeSceneConflict, ReservedRoleConflict)))
        + sum(4096 + 512*len(item.crossing.traces) if isinstance(item, PairedInteriorWidthConflict)
              and isinstance(item.crossing, OriginalTraceWidthCrossing)
              else 4096 if isinstance(item, PairedInteriorWidthConflict)
              and isinstance(item.crossing, (SignedStockCrossing, RegisteredWallCrossing))
              else 4096 if isinstance(item, DividerSpanConflict) and item.wall_neighbors
              else 1024 for item in proof.compartment_role_conflicts
              if isinstance(item, (PairedExteriorConflict, PairedInteriorWidthConflict, DividerSpanConflict)))
        + (0 if proof.native_photo_output is None else proof.native_photo_output.work.retained_byte_bound))


def _source_width_evidence_costs(width):
    """Return the aggregate source-W retained bytes and value visits.

    The receipt field keeps its historical ``source_width_chain_*`` name, but
    the authority accounts for all native-W components and measured-gap
    dependencies.
    """

    if width is None:
        return 0, 0
    return (
        width.evidence_retained_byte_bound,
        width.evidence_value_visit_bound,
    )


def _source_width_work_bound_exceeded(width):
    if width is None:
        return False
    return width.failure_kind in {
        SourceFrameWidthAuthorityFailureKind.CONNECTED_NATIVE_CHAIN_WORK_BOUND_EXCEEDED,
        SourceFrameWidthAuthorityFailureKind.NATIVE_COMPONENT_WORK_BOUND_EXCEEDED,
    }


def _registered_fact_work_bound(fit, phase_input):
    queries = phase_input.sequence_measurement_sets
    query_rows = sum(len(item.query.trace_positions_px) for item in queries)
    # The original transitions belong to the measurement owner. These
    # checks consume registered observations and the query lattice and
    # ownership rows.
    return (
        len(phase_input.observations) + len(phase_input.separator_bands)
        + len(phase_input.outer_material_boundaries)
        + len(phase_input.contact_edge_observations)
        + len(phase_input.overlap_edge_pair_observations)
        + len(fit.role_bindings) + len(queries) + 2 * query_rows
    )


def _pre_cross_work_reserve(fit, phase_input):
    roles = len(fit.role_bindings)
    adjacent = fit.template.count - 1
    registered = _registered_fact_work_bound(fit, phase_input)
    queries = phase_input.sequence_measurement_sets
    # TemplatePhaseInput requires one shared trace lattice.
    traces = len(queries[0].query.trace_positions_px) if queries else 0
    # Four authority/fact passes, native input scan, two adjacency scans,
    # four coverage passes (lookup + preparation), each final trace, and
    # eight raw-input lookups/preparations, three projection provenance
    # ledgers, and W/coverage/solver counters.
    return 4 * registered + 10 * roles + 10 * adjacent + adjacent * traces + 21


def _raster_stock(divider):
    optical = None if divider is None else divider.connected_optical
    raster = None if optical is None else optical.raster_texture
    if (raster is None or not raster.scene_parents or divider.partition.unassigned
            or len(raster.ends.photo_limits) != len(divider.partition.compartments)):
        return None
    return raster


def _coverage_stock(divider):
    return getattr(divider, 'registered_scan', None) or _raster_stock(divider)


def partition_fit_cost(divider, fit):
    """Account for the full set of raw traces and one anchor-residual LP in the existing refit."""
    raster = _raster_stock(divider)
    tapered = None if divider is None else getattr(divider.connected_optical, "tapered_stock", None)
    if tapered is not None and tapered.paired_advance is not None:
        roles = len(fit.role_bindings)
        return 1024 + 128*roles + 8*roles*(roles+8)
    if raster is None or raster.ends.shared_contacts or divider.roles.optical_grid_limits:
        return 0
    roles = len(fit.role_bindings)
    samples = sum(len(p.original_trace_bounds) for p in divider.roles.compartments)
    return 512 + 64*roles + 8*samples + 4*roles*(roles+4)


def partition_fit_limits(divider, fit, relations):
    """Use the disjoint measured interiors. Neither end of the raster supplies an aperture bound."""
    raster = _raster_stock(divider)
    if (raster is None or raster.ends.shared_contacts or divider.roles.optical_grid_limits
            or fit.template.count != len(divider.roles.compartments) or fit.template.direction != divider.roles.direction
            or any(not isinstance(row, SeparatorRelation) for row in relations)
            or not any(row.is_measured for row in relations)):
        return ()
    return _interior_partition_limits(divider, fit, relations, raster.ends.photo_limits)


def connected_partition_work(divider, fit):
    if divider is None:
        return 0
    samples = sum(len(p.original_trace_bounds) for p in divider.roles.compartments)
    return 512 + 64 * len(fit.role_bindings) + 8 * samples


def connected_partition_limits(divider, fit):
    """Recheck inferred positions against the whole original wall and both scene fronts."""
    if (divider is None or divider.partition.unassigned or not divider.roles.connected_scene_sides
            or divider.roles.scan_end_faces is not None or divider.roles.optical_grid_limits
            or fit.template.count != len(divider.roles.compartments) or fit.template.direction != divider.roles.direction
            or fit.calibrated_nominal_grid_fit_state is not None and (
                fit.calibrated_nominal_grid_fit_state.terminal_limit is not None
                or fit.calibrated_nominal_grid_fit_state.optical_compartment_limits)
            or fit.adjacency_relations
            or not any(a is None and b is None for a, b in zip(fit.role_bindings[::2], fit.role_bindings[1::2]))):
        return ()
    optical = divider.connected_optical
    if (optical is None or len(optical.scene_bounds) != fit.template.count or optical.partition_scenes is None
            or optical.connected_rails is None or len(optical.divider_rgb_hex) != fit.template.count - 1):
        return ()
    spans = _interior_partition_limits(divider, fit, (),
        tuple(p.source_normal_extent_px for p in divider.roles.compartments))
    if not spans:
        return ()
    for cell, bounds in zip(spans[::fit.template.direction], optical.scene_bounds, strict=True):
        if bounds.extent.top - .5 < cell.minimum or bounds.extent.bottom - .5 > cell.maximum:
            return ()
    # No refit if the complete existing role domain already stays inside.
    return spans if any(b is None and (p.minimum < spans[i//2].minimum or p.maximum > spans[i//2].maximum)
        for i, (b, p) in enumerate(zip(fit.role_bindings, fit.model_full_role_intervals_px, strict=True))) else ()


def _interior_partition_limits(divider, fit, relations, photo_limits):
    spans = []
    traces = tuple(t for t, _ in divider.roles.compartments[0].original_trace_bounds)
    if len(traces) < 2 or any(a >= b for a, b in zip(traces, traces[1:])):
        return ()
    for part, photo in zip(divider.roles.compartments, photo_limits, strict=True):
        original = part.source_normal_extent_px
        if tuple(t for t, _ in part.original_trace_bounds) != traces:
            return ()
        intervals = [original, photo, *(p for _, p in part.original_trace_bounds)]
        span = FiniteInterval(min(x.minimum for x in intervals), max(x.maximum for x in intervals))
        if spans and spans[-1].maximum >= span.minimum:
            return ()
        spans.append(span)
    # The maximum absolute displacement allowed even before applying
    # actual observations. Exterior roles keep every possible source overrun.
    lattice = fit.phase_lattice_fit
    reach = ((1 + abs(lattice.integer_slot_offset) + fit.template.count) * fit.template.pitch_px.maximum
             + fit.template.frame_width_px.maximum + abs(lattice.authority.cycle_origin_px)
             + sum(max(abs(r.delta_interval_px.minimum), abs(r.delta_interval_px.maximum)) for r in relations))
    spans[0] = FiniteInterval(min(-reach, spans[0].minimum), spans[0].maximum)
    spans[-1] = FiniteInterval(spans[-1].minimum, max(reach, spans[-1].maximum))
    ordered = tuple(spans[::fit.template.direction])
    for i, b in enumerate(fit.role_bindings):
        if b is not None and (b.full_position_interval_px.minimum < ordered[i//2].minimum
                              or b.full_position_interval_px.maximum > ordered[i//2].maximum):
            return ()
    return ordered


def registered_strip_scope(scopes, current_id, divider):
    """Prepay the source/measurement/slot check for every recorded member."""
    if getattr(divider, 'registered_scan', None) is None:
        return None, 0
    strip = divider.registered_strip
    if (strip.fronts is None or strip.fronts.evidence is None or strip.rim is None
            or strip.rim.measured_height_px is None or divider.roles.optical_grid_limits):
        return None, 0
    current = next((s for s in scopes if s.scope_id == current_id), None)
    if (current is None or current.input_context is None or current.source_domain is None
            or current.source_domain.native_ordinal_roles != divider.roles):
        return None, 0
    context = current.input_context
    n = (len(context.sequence_measurement_query_ids) + len(context.contact_observation_ids)
         + len(context.overlap_observation_ids) + len(context.separator_phase_support_ids)
         + len(context.separator_center_source_ids))
    points = sum(len(c.trace_intervals) + len(c.region.vertices) for c in strip.fronts.contacts)
    walls = sum(len(w.original_face_pairs) for w in divider.dividers)
    traces = sum(len(p.original_trace_bounds) for p in divider.roles.compartments)
    visits = 1024+128*current.template.count+16*(n+points+traces+walls)
    members = sum(len(s.members) for s in scopes)
    cost = 1024 + visits*members
    if cost + 3*members + 2*len(scopes) > MAX_COMPLETE_PHASE_OUTPUT_WORK_UNITS:
        return None, 0
    return current, cost


def registered_strip_grid(scope, member, registered, divider):
    from .native_registered_contacts import contact_extent
    from .template_initial_projection import RegisteredStripGrid

    if registered is None or divider is None or member.projected_fit is not None:
        return None
    fit = member.input_fit
    roles = fit.role_bindings
    count = len(divider.roles.compartments)
    if (fit.template.direction != 1 or fit.template.count != count or not member.input_residual_compatible
            or fit.adjacency_relations or roles[1] is None or roles[-2] is None):
        return None
    wall_pairs = []
    for i, wall in enumerate(divider.dividers, 1):
        a, b = roles[2*i-1:2*i+1]
        if a is not None and b is not None:
            if (a.observation_id, b.observation_id) not in wall.original_face_pairs:
                return None
            wall_pairs.append((i, a.observation_id, b.observation_id))
    if not wall_pairs:
        return None
    faces = divider.registered_strip.fronts
    contacts = tuple(contact_extent(c, divider.source_shape[1]) for c in faces.contacts)
    limits = _interior_partition_limits(divider, fit, (),
        tuple(p.source_normal_extent_px for p in divider.roles.compartments))
    if not limits:
        return None
    # Relations have not yet been derived. Even an advance spanning the
    # entire source must not turn either end into a clipping constraint.
    extra = len(wall_pairs)*(divider.source_shape[0]+fit.template.pitch_px.maximum+fit.template.frame_width_px.maximum)
    limits = (FiniteInterval(limits[0].minimum-extra, limits[0].maximum), *limits[1:-1],
              FiniteInterval(limits[-1].minimum, limits[-1].maximum+extra))
    check = RegisteredStripGrid(faces.evidence.separator_material_ids, contacts, tuple(wall_pairs), limits)
    return check if check.matches(scope, member, registered) else None


def registered_opposite_support(divider, limits, ordinal):
    if not limits:
        return None
    index = ordinal - 1 if divider.roles.direction == 1 else -ordinal
    traces = divider.roles.compartments[index].original_trace_bounds
    return limits[ordinal-1], FiniteInterval(traces[0][0], traces[-1][0])


def _independent_raster_width(width, fit):
    """The original complete pairs must establish the whole consumed W interval."""
    if width.basis == SourceFrameWidthAuthorityBasis.MEASURED_REGISTERED_ENDS:
        return (width.partition_width is not None and width.matches_placement(fit)
                and width.supporting_frame_ordinals == (1, fit.template.count))
    if (width.basis not in (SourceFrameWidthAuthorityBasis.INDEPENDENT_COMPLETE_FRAMES,
                            SourceFrameWidthAuthorityBasis.RECONCILED_DIRECT_CONSTRAINTS)
            or not width.matches_placement(fit)):
        return False
    pairs = width.native_complete_width_component
    # Use the native component's original interval identity tolerance. A
    # lattice intersection that actually narrows W cannot supply this proof.
    return (pairs is not None and pairs.is_width_independent
            and abs(pairs.projection_px.minimum - width.width_px.minimum) <= 1e-9
            and abs(pairs.projection_px.maximum - width.width_px.maximum) <= 1e-9)


def _raster_member_eligible(context, phase, width, native):
    cross = context.competition
    direct = phase.direct_role_binding_authority
    if width.basis == SourceFrameWidthAuthorityBasis.MEASURED_REGISTERED_ENDS and (
            not context.local_refinements_closed or not context.membership_projection_complete
            or context.membership_state != MembershipState.COMPLETE or not context.membership_scope_states
            or any(state != MembershipState.COMPLETE for state in context.membership_scope_states)):
        return False
    return (cross.status == CrossFitStatus.UNRESOLVED and cross.best is not None
        and cross.failure_kind in (CrossFailureKind.DIRECT_ROLE_AUTHORITY_UNAVAILABLE,
                                   CrossFailureKind.DIRECT_EVIDENCE_UNAVAILABLE,
                                   CrossFailureKind.LONGITUDINAL_PROJECTION_AUTHORITY_UNAVAILABLE)
        and cross.best.boundary_use == OutputBoundaryUse.APERTURE_PAIR
        and not cross.aperture_aspect_ratio_authority.blocks_cross_resolution
        and context.source_scan_geometry == context.initial_source_scan_geometry
        and context.terminal_protection is None
        and direct is not None and direct.state == EvidenceState.SUPPORTED
        and not direct.aperture_domain_required_role_indices
        and _independent_raster_width(width, phase.best)
        and (native is None or native.failure_kind == NativePhaseOutputFailure.NATIVE_INPUTS_UNAVAILABLE
             and native.context is None and not native.placements and not native.output_footprints))


def _original_stock_spans(divider, placement, inputs, extent):
    """Bind the uncut original protection to the numbered source before any expansion."""
    raster = _coverage_stock(divider)
    direction = placement.sequence_fit.template.direction
    length, height = ((extent.width, extent.height) if placement.width_axis == BoundaryAxis.X
                      else (extent.height, extent.width))
    if (raster is None or divider.width_axis != placement.width_axis or divider.lane_id != placement.lane_id
            or divider.roles.direction != direction or divider.source_shape != (length, height)
            or inputs.measured_photo_limits != raster.ends.photo_limits
            or inputs.shared_contacts != raster.ends.shared_contacts
            or len(inputs.original_long_protection) != placement.output_slot_count
            or len(raster.ends.photo_limits) != placement.output_slot_count):
        return ()
    original = inputs.original_long_protection[::direction]
    if not all(-.5 <= span.minimum < span.maximum <= length - .5 for span in original):
        return ()
    if getattr(divider, 'registered_scan', None) is None:
        return original
    # The original fit projection alone omits asymmetric raw peak tails.
    # Only the edge actually bound to this wall and this photo can add a
    # requirement. Every new obligation must be inside the protected scan.
    guards = list(original)
    bindings = placement.sequence_fit.role_bindings
    for peak in raster.wall_peaks:
        index = peak.role_index
        binding = bindings[index]
        if binding is None or binding.observation_id != peak.edge_id:
            continue
        span = peak.span
        actual = inputs.measured_photo_limits[index//2]
        own = original[index//2]
        if (not actual.minimum <= span.minimum < span.maximum <= actual.maximum
                or own.maximum < span.minimum or own.minimum > span.maximum):
            return ()
        old = guards[index//2]
        guards[index//2] = FiniteInterval(min(old.minimum, span.minimum), max(old.maximum, span.maximum))
    return tuple(guards)


def _contains_original_cells(original, raster):
    return bool(original) and all(1 <= ray.ordinal <= len(original)
        and original[ray.ordinal-1].minimum <= ray.cell.top - .5
        and ray.cell.bottom - .5 <= original[ray.ordinal-1].maximum for ray in raster.confirmed)


def _stock_member_mapping(divider, placement, inputs, extent):
    return _contains_original_cells(_original_stock_spans(divider, placement, inputs, extent), _coverage_stock(divider))


def _common_stock_mapping(divider, members):
    """A cell is in every original window iff it is in their same-slot intersection."""
    raster = _coverage_stock(divider)
    plan = RegisteredEndWidth.from_divider(divider)
    if getattr(divider, 'registered_scan', None) is not None and plan is None:
        return False
    common = ()
    for member in members:
        if member.physical_refutation is not None:
            continue
        proof = member.raster_protection
        if proof is None or raster is None or proof.scene_parents != raster.scene_parents:
            return False
        if plan is not None:
            width = member.source_frame_width_authority
            fit = member.placement.sequence_fit
            if (width is None or width.basis != SourceFrameWidthAuthorityBasis.MEASURED_REGISTERED_ENDS
                    or width.partition_width != plan.measured or not width.matches_placement(fit)
                    or not plan.matches_fit(fit, complete=True)):
                return False
        spans = _original_stock_spans(divider, member.placement, proof.coverage.scanner_stock,
                                      proof.coverage.source_extent)
        if not spans:
            return False
        if not common:
            common = spans
            continue
        merged = []
        for left, right in zip(common, spans, strict=True):
            lower, upper = max(left.minimum, right.minimum), min(left.maximum, right.maximum)
            if lower >= upper:
                return False
            merged.append(FiniteInterval(lower, upper))
        common = tuple(merged)
    return _contains_original_cells(common, raster)


def _scan_mapping_work(raster):
    return 32*len(raster.confirmed) + 64*len(getattr(raster, 'wall_peaks', ()))


def _raster_member_work(placement, measured):
    # One immutable projection, two independent comparisons to the actual
    # four lines, original vertex bounds, plan and frozen output per slot.
    work, _ = raster_axis_coverage_bounds(placement, scanner_stock=measured)
    return work + 256 * len(placement.frames) + 16 * sum(measured.original_vertex_counts)


@dataclass(frozen=True)
class PhaseMemberRasterProtection(RasterAxisProjection):
    scene_parents: tuple[ObservationId, ...]
    unavailable_native: PhaseMemberNativeOutputProof | None

    def matches_source(self, divider, placement):
        raster = _coverage_stock(divider)
        return (raster is not None and self.scene_parents == raster.scene_parents
                and _stock_member_mapping(divider, placement, self.coverage.scanner_stock,
                                          self.coverage.source_extent))

    def verify_charge(self, member, divider):
        measured = self.coverage.scanner_stock
        work = _raster_member_work(member.placement, measured)
        if member.work.guarded_coverage_work_units != work + _scan_mapping_work(_coverage_stock(divider)):
            raise ValueError("member lost its registered texture or whole-axis work")

    def validate(self, member):
        placement = member.placement
        plan = self.coverage
        measured = plan.scanner_stock
        if (measured is None or placement is None or member.native_photo_output is not None
                or member.cross_context is None or member.source_frame_width_authority is None
                or member.phase_assessment is None or member.optical_original_outputs
                or not _raster_member_eligible(member.cross_context, member.phase_assessment,
                                              member.source_frame_width_authority, self.unavailable_native)
                or not self.scene_parents or len(self.original_outputs) != placement.output_slot_count
                or len(member.output_footprints) != placement.output_slot_count
                or measured != scanner_stock_axis_input(self.original_outputs, measured.measured_photo_limits,
                    placement.width_axis, shared_contacts=measured.shared_contacts)
                or member.work.guarded_coverage_work_units < _raster_member_work(placement, measured)
                or not self.matches_projection(placement, member.output_footprints)):
            raise ValueError("member raster protection lost its complete original windows")
        return SourceGeometryReconciliation((placement.lane_id,), (placement.source_scan_geometry,))


def _guarded_window_cost(outputs, scan=None):
    vertices = tuple(len(output.mandatory_source_footprint) + 4 for output in outputs)
    visits = 4096 * len(outputs) + 128 * sum(count * (count + 1) for count in vertices)
    space = 4096 * len(outputs) + 512 * sum(vertices)
    if isinstance(scan, ProjectedScanProtection):
        # Both rebuilt windows use exactly four measured vertices. The
        # original polygons are traversed only to verify containment.
        return 8192 + 16384*len(outputs) + 256*sum(vertices), 16384 + 2*space
    if isinstance(scan, ClosingFieldProtection):
        # One measured rectangle per photo, no convex hull or intermediate window.
        return 8192+6144*len(outputs)+256*sum(vertices), 16384+2*space
    if isinstance(scan, InteriorFieldProtection):
        return 8192+2*visits, 16384+2*space
    if isinstance(scan, TaperedScanProtection):
        # Rebuild both fixed windows with the independent H and recheck
        # each budget. Keep the initial projections live throughout.
        return 8192 + 3*visits, 16384 + 2*space
    return visits, space


@dataclass(frozen=True)
class PhaseMemberOutputProof:
    scope_id: str
    record_ordinal: int
    local_fit: SequenceFit | None
    late_projection: PhaseCandidateAuthorityProjection | None
    phase_assessment: PhaseFitResult | None
    source_frame_width_authority: SourceFrameWidthAuthority | None
    adjacency: PhaseCandidateAdjacencyAssessment | None
    cross_context: PhaseMemberCrossContext | None
    placement: FormatPlacement | None
    output_footprints: tuple[OutputFootprint, ...]
    budgets: tuple[DirectUseBudgetAssessment, ...]
    gaps: tuple[PhaseMemberOutputGap, ...]
    detail: str | None
    work: PhaseMemberOutputWork
    adjacency_propagation: PhaseMemberAdjacencyPropagation | None = None
    native_grid_association: NativeGridAssociationProof | None = None
    admission: PhaseMemberAdmissionProof | None = None
    native_photo_output: PhaseMemberNativeOutputProof | None = None
    projection_snapshot: PhaseProjectionSnapshot | None = None
    initial_projection: PhaseMemberInitialProjection | None = None
    compartment_role_conflicts: tuple[NativeCompartmentRoleRefutation | NativeTerminalRoleRefutation
                                      | NativeSceneRoleRefutation | NativeSameTraceSceneRoleRefutation
                                      | TerminalStockRoleRefutation | GuardedUnboundRoleRefutation
                                      | GuardedBoundRoleRefutation | PairedExteriorConflict | PairedInteriorWidthConflict
                                      | DividerSpanConflict | PartitionAnchorConflict | PartitionReferenceConflict
                                      | StripeSceneConflict | ReservedRoleConflict | InteriorPairConflict | RegisteredEntryConflict
                                      | InteriorGapConflict | InteriorProfileConflict | TransverseCellConflict | TransverseContactConflict
                                      | ReversedFaceConflict | AggregateStockConflict, ...] = ()
    refuted_removed_faces: tuple[NativeCompartmentRoleRefutation | NativeTerminalRoleRefutation
                                | NativeSceneRoleRefutation | NativeSameTraceSceneRoleRefutation | RetiredSceneEnd, ...] = ()
    restored_native_roles: tuple[tuple[int, ObservationId], ...] = ()
    stock_band_completion: PhaseMemberStockBandCompletion | None = None
    width_completion: PhaseMemberWidthCompletion | None = None
    raster_protection: PhaseMemberRasterProtection | None = None
    optical_original_outputs: tuple[OutputFootprint, ...] = ()
    guarded_optical_intervals: tuple[tuple[FiniteInterval, FiniteInterval], ...] = ()
    guarded_scene_aperture_faces: tuple[GuardedSceneApertureFace, ...] = ()
    separated_protection: SeparatedProtection | None = None
    width_before_partition: SourceFrameWidthAuthority | None = None
    bracketed_protection: BracketedProtection | InteriorScanProtection | TransverseScanProtection | None = None
    short_end_protection: ShortEndProtection | None = None
    strip_protection: StripMemberProtection | None = None
    physical_refutation: PhaseMemberPhysicalRefutation | None = field(init=False)
    disposition: PhaseMemberDisposition = field(init=False)

    def __post_init__(self) -> None:
        if (not self.scope_id or type(self.record_ordinal) is not int or self.record_ordinal < 0
                or len(set(self.gaps)) != len(self.gaps)
                or any(not isinstance(gap, PhaseMemberOutputGap) for gap in self.gaps)):
            raise ValueError("phase member proof lost its registered identity or gaps")
        if len(self.output_footprints) != len(self.budgets):
            raise ValueError("phase member proof lost output budgets")
        initial = self.initial_projection
        if ((initial is None) != (self.work.initial_projection_work_units == 0)
                or initial is not None and (self.projection_snapshot is not None or self.restored_native_roles
                    or (initial.scope_id, initial.record_ordinal) != (self.scope_id, self.record_ordinal)
                    or initial.projected_fit is None and (PhaseMemberOutputGap.PROJECTION_FAILED not in self.gaps
                        or self.local_fit is not None or self.phase_assessment is not None or self.placement is not None))):
            raise ValueError("historical projection lost its independent identity, charge or rejection")
        if self.adjacency is not None and self.phase_assessment is None:
            raise ValueError("phase member adjacency lacks its own final phase assessment")
        if bool(self.optical_original_outputs) != bool(self.guarded_optical_intervals):
            raise ValueError('guarded member output requires both original windows and physical protection')
        if self.guarded_scene_aperture_faces and not self.guarded_optical_intervals:
            raise ValueError('guarded scene aperture requires its complete original optical protection')
        width = self.source_frame_width_authority
        if ((self.width_before_partition is not None) != (width is not None and width.partition_width is not None)
                or self.width_before_partition is not None and (
                    self.width_completion is not None or self.stock_band_completion is not None
                    or self.work.bracketed_size_work_units < BracketedProtection.cost(len(width.supporting_role_observation_ids))
                    or width.basis != SourceFrameWidthAuthorityBasis.MEASURED_REGISTERED_ENDS
                    and self.work.bracketed_size_work_units != BracketedProtection.cost(len(width.supporting_role_observation_ids))
                    or self.phase_assessment is None or not self.gaps and (
                        self.raster_protection is None if width.basis == SourceFrameWidthAuthorityBasis.MEASURED_REGISTERED_ENDS
                        else self.strip_protection is None if width.basis == SourceFrameWidthAuthorityBasis.MEASURED_PROFILE_PAIR
                        else self.bracketed_protection is None))):
            raise ValueError("measured W lost its own prior assessment or output protection")
        if self.bracketed_protection is not None and (
                self.width_before_partition is None or self.placement is None or self.native_photo_output is not None
                or self.separated_protection is not None or self.raster_protection is not None
                or self.guarded_scene_aperture_faces or not self.work.guarded_coverage_work_units
                or not self.bracketed_protection.contains_scan(self.guarded_optical_intervals)
                or not self.bracketed_protection.supports(self.cross_context, width, self.phase_assessment.best)):
            raise ValueError("measured partition lost the complete original scan or its own Cross")
        if self.strip_protection is not None and (
                self.cross_context is None or self.placement is None or self.phase_assessment is None
                or self.native_photo_output is not None or self.raster_protection is not None
                or self.guarded_scene_aperture_faces or self.bracketed_protection or self.separated_protection
                or not self.optical_original_outputs or self.guarded_optical_intervals != self.strip_protection.intervals
                or self.strip_protection.distant_cross_ordinals != distant_cross_extrapolations(
                    self.strip_protection.scan, self.cross_context, self.strip_protection.alternate_mandatory)
                or isinstance(self.strip_protection.scan, ProjectedScanProtection)
                and self.strip_protection.transverse != projected_transverse(self.strip_protection.scan, self.cross_context)
                or any(not p.matches_placement(self.placement) for p in self.strip_protection.local_coordinates)
                or not strip_supports(self.strip_protection.scan, self.phase_assessment, self.cross_context, width)):
            raise ValueError("strip scan lost an original aperture, placement or measured interval")
        if self.separated_protection is not None and (
                self.cross_context is None or self.cross_context.terminal_protection is not None
                or self.placement is None or self.native_photo_output is not None or self.raster_protection is not None
                or self.guarded_scene_aperture_faces or not self.separated_protection.supports(self.cross_context)
                or self.stock_band_completion is not None or self.width_completion is not None
                or not self.separated_protection.contains_scan(self.guarded_optical_intervals)
                or self.work.guarded_coverage_work_units < self.separated_protection.check_cost(self.cross_context)):
            raise ValueError("separated protection changed the member's own Cross or scanning domain")
        if self.stock_band_completion is not None and (
                not self.work.stock_band_completion_work_units or self.adjacency_propagation is None
                or self.adjacency_propagation.output_fit != self.stock_band_completion.previous_fit):
            raise ValueError('member stock-band completion lost its successful earlier projection')
        scenes = tuple(c.band_id for c in self.refuted_removed_faces if isinstance(c, RetiredSceneEnd))
        if (scenes and not self.work.native_removed_face_work_units) or (
                self.stock_band_completion is not None and self.stock_band_completion.next_band_id is not None
                and scenes != (() if self.stock_band_completion.first_band_id is None else (self.stock_band_completion.first_band_id,))):
            raise ValueError("retired original ending lost its scene proof")
        link = None if self.stock_band_completion is None else self.stock_band_completion.nested_end
        if link is not None:
            if self.adjacency is None or self.phase_assessment is None:
                raise ValueError("recovered strip ending lost its member assessment")
            for continuity in (self.adjacency.continuity, self.phase_assessment.adjacency_continuity_observations):
                row = continuity[link.ordinal-1]
                if (row.separator_band_observation_ids != (link.band_id,) or row.signed_gap_interval_px != link.full_gap_px
                        or (row.end_observation_id, row.next_start_observation_id) != (link.bound_end, link.next_start)
                        or not link.supports(self.adjacency.fit, self.adjacency.direct_role_authority, row.covering_query_ids)):
                    raise ValueError("recovered strip ending lost its own measured adjacency")
        if self.width_completion is not None:
            previous = self.adjacency_propagation
            if (previous is None or previous.output_fit is None or self.stock_band_completion is not None
                    or self.work.width_evaluation_count != 2 or self.phase_assessment is None
                    or self.source_frame_width_authority is None):
                raise ValueError('member width completion lost the initial propagation or independent recalibration')
            forbidden = {(row.role_index, row.observation_id)
                         for stage in (self.late_projection, previous.projection) if stage is not None
                         for row in stage.projected_out_bindings}
            self.width_completion.validate(previous.output_fit, self.source_frame_width_authority,
                                           self.phase_assessment.best, forbidden)
        elif (self.adjacency_propagation is not None and self.adjacency_propagation.output_fit is not None
                and self.stock_band_completion is None and self.phase_assessment is not None
                and any(new is not None and (old is None or old.observation_id != new.observation_id)
                        for old, new in zip(self.adjacency_propagation.output_fit.role_bindings,
                                            self.phase_assessment.best.role_bindings, strict=True))):
            raise ValueError('member gained a native binding without a completion proof')
        snapshot = self.projection_snapshot
        if snapshot is not None and (
                not isinstance(snapshot, PhaseProjectionSnapshot)
                or (snapshot.scope_id, snapshot.record_ordinal) != (self.scope_id, self.record_ordinal)
                or PhaseMemberOutputGap.PROJECTION_FAILED not in self.gaps
                or self.phase_assessment is None or self.adjacency is None
                or self.phase_assessment.best != snapshot.checked_fit
                or self.phase_assessment.best_phase_candidate_authority_projection != snapshot.projection
                or any((self.local_fit, self.late_projection, self.adjacency_propagation,
                        self.source_frame_width_authority, self.cross_context, self.native_grid_association,
                        self.placement, self.output_footprints, self.budgets, self.native_photo_output))):
            raise ValueError('rejected projection provenance cannot acquire downstream output permission')
        if (self.late_projection is not None) != bool(self.work.late_projection_count):
            raise ValueError("phase member lost its late projection work")
        if (self.admission is not None) != bool(self.work.admission_check_bound):
            raise ValueError("phase member lost its admission work")
        native_output = self.native_photo_output
        raster = self.raster_protection
        pair = None if initial is None else initial.protected_pair
        closing = None if initial is None else initial.closing_advance
        if closing is not None and not self.gaps and (self.local_fit is None or self.phase_assessment is None
                or not closing.confirms_local_start(self.local_fit)
                or not closing.confirms_local_start(self.phase_assessment.best)):
            raise ValueError("interior displacement requires its independently refined start")
        if isinstance(self.bracketed_protection, InteriorScanProtection) and not isinstance(pair, InteriorMaterialHoldout):
            raise ValueError("interior scan requires the complete original material ledger")
        if isinstance(pair, InteriorMaterialHoldout):
            if not self.work.material_pair_work_units or not self.gaps and (
                    not isinstance(self.bracketed_protection, InteriorScanProtection)
                    or initial.grid_success_count != 1
                    or initial.projected_fit is None or not pair.independently_positioned(initial.projected_fit)):
                raise ValueError("interior measurement lost the protected original roles or source partition")
        elif pair is not None and (not self.work.material_pair_work_units or not self.gaps and (
                initial.projected_fit is None or not pair.independently_positioned(initial.projected_fit)
                or raster is None or self.phase_assessment is None or self.source_frame_width_authority is None
                or not pair.accepts_output(self.phase_assessment, self.source_frame_width_authority, raster.coverage))):
            raise ValueError("conditional material dispute lost its two complete protected photos")
        reconciliation = None if raster is None else raster.validate(self)
        if native_output is not None:
            if (native_output.work.work_units != self.work.native_frame_output_work_units
                    or self.placement is not None or self.output_footprints or self.budgets
                    or self.phase_assessment is None or self.cross_context is None):
                raise ValueError('conditional native output changed its independent member or work')
            context = native_output.context
            if context is not None and (
                    (context.member_scope_id, context.record_ordinal) != (self.scope_id, self.record_ordinal)
                    or context.own_width_authority != self.source_frame_width_authority
                    or not context.matches_phase(self.phase_assessment)):
                raise ValueError('conditional native output borrowed another phase/W input')
            if native_output.placements and (
                    any(item.sequence_fit != self.phase_assessment.best for item in native_output.placements)
                    or native_output.source_geometry.width_state
                       != self.cross_context.source_scan_geometry.width_state
                    or native_output.source_geometry.frame_spec
                       != self.cross_context.source_scan_geometry.frame_spec
                    or native_output.source_geometry.scale_authority
                       != self.cross_context.source_scan_geometry.scale_authority):
                raise ValueError('conditional native output borrowed another physical source')
        elif self.work.native_frame_output_work_units != (0 if raster is None or raster.unavailable_native is None
                else raster.unavailable_native.work.work_units):
            raise ValueError('phase member lost its conditional native work body')
        if self.short_end_protection is not None and (self.admission is None or self.phase_assessment is None
                or self.gaps or self.bracketed_protection or self.separated_protection or self.raster_protection
                or self.native_photo_output is not None or self.optical_original_outputs
                or not self.work.guarded_coverage_work_units):
            raise ValueError("short end requires an independent complete native projection")
        if self.admission is not None:
            if (not self.admission.current_holder_admitted
                    and self.short_end_protection is None
                    and PhaseMemberOutputGap.HOLDER_ADMISSION_UNAVAILABLE not in self.gaps
                    or self.admission.current_source_domain_admitted is False
                    and PhaseMemberOutputGap.SOURCE_DOMAIN_UNAVAILABLE not in self.gaps):
                raise ValueError("phase member hid its current admission failure")
        native_grid = self.native_grid_association
        if (native_grid is not None) != bool(self.work.native_grid_projection_work_bound):
            raise ValueError("phase member lost its native/Grid joint work")
        if native_grid is not None:
            if (self.phase_assessment is None
                    or self.work.native_grid_lp_solve_count != native_grid.lp_solve_count
                    or self.work.native_grid_relation_check_count != len(native_grid.facts)
                    or self.work.native_grid_projection_work_bound != native_grid_member_work_bound(
                        self.phase_assessment, self.source_frame_width_authority, native_grid)):
                raise ValueError("phase member native/Grid proof changed its own state")
            expected_gap = (None if native_grid.state == EvidenceState.SUPPORTED else
                PhaseMemberOutputGap.NATIVE_GRID_ASSOCIATION_CONTRADICTED
                if native_grid.state == EvidenceState.CONTRADICTED else
                PhaseMemberOutputGap.NATIVE_GRID_ASSOCIATION_UNAVAILABLE)
            if expected_gap is not None and expected_gap not in self.gaps:
                raise ValueError("phase member hid its native/Grid qualification gap")
        propagation = self.adjacency_propagation
        if (propagation is not None) != bool(self.work.adjacency_refit_count):
            raise ValueError("phase member lost its adjacency propagation work")
        if propagation is not None and (
                (propagation.output_fit is None)
                    != (PhaseMemberOutputGap.ADJACENCY_PROPAGATION_FAILED in self.gaps)
                or propagation.output_fit is None and any((self.phase_assessment, self.cross_context,
                                                           self.placement, self.output_footprints, native_output))):
            raise ValueError("failed adjacency propagation cannot acquire downstream qualification")
        if PhaseMemberOutputGap.OUTPUT_PREREQUISITE_UNAVAILABLE in self.gaps and (
            len(self.gaps) < 2 or self.cross_context is None or self.phase_assessment is None
            or self.cross_context.competition.status != CrossFitStatus.RESOLVED
            or self.placement is not None or self.output_footprints or self.budgets
            or any((self.work.composition_count, self.work.projection_count,
                    self.work.output_evaluation_count, self.work.budget_evaluation_count))
        ):
            raise ValueError("unqualified member must retain its own prerequisites without claiming output evaluation")
        if self.phase_assessment is not None:
            fit = self.phase_assessment.best
            if fit is None or self.phase_assessment.status == PhaseFitStatus.RESOLVED:
                raise ValueError("conditional member evidence cannot declare a phase winner")
            if self.admission is not None and (
                    self.work.admission_check_bound != admission_proof_work_bound(len(fit.role_bindings))):
                raise ValueError("phase member admission changed its final fit")
            partial = output_qualification_partial_role_count(self.phase_assessment, self.gaps, native_output)
            if self.work.qualification_check_work_bound != output_qualification_work_bound(
                    len(fit.role_bindings), partial_role_count=partial):
                raise ValueError('phase member lost its independent qualification check work')
            if self.work.peak_temporary_bytes < output_qualification_bytes_bound(len(fit.role_bindings)):
                raise ValueError('phase member lost its independent qualification memory bound')
        elif self.admission is not None:
            roles = len(self.admission.current_model_role_positions_px)
            if (self.work.admission_check_bound != admission_proof_work_bound(roles)
                    or self.work.qualification_check_work_bound != output_qualification_work_bound(
                        roles, phase_missing=True)):
                raise ValueError('missing phase lost its admission or qualification work')
        assert_independent_output_geometry(phase=self.phase_assessment,
            width=self.source_frame_width_authority, adjacency=self.adjacency,
            source_reconciliation=reconciliation, raster_axis_coverage=None if raster is None else raster.coverage,
            raster_member=raster,
            cross_context=self.cross_context, admission=self.admission,
            native_grid=native_grid, placement=self.placement,
            outputs=self.output_footprints, budgets=self.budgets,
            gaps=self.gaps, native_output=native_output, optical_original_outputs=self.optical_original_outputs,
            guarded_optical_intervals=self.guarded_optical_intervals, guarded_scene_aperture_faces=self.guarded_scene_aperture_faces,
            separated_protection=self.separated_protection, bracketed_protection=self.bracketed_protection,
            short_end_protection=self.short_end_protection, strip_protection=self.strip_protection)
        expected_checks = (0 if self.adjacency is None and native_grid is None else
            1 + (0 if self.adjacency is None else len(self.adjacency.registered_role_associations))
            + (0 if native_grid is None else len(native_grid.facts)))
        if self.work.physical_refutation_check_count != expected_checks:
            raise ValueError("phase member lost its physical refutation work")
        if bool(self.compartment_role_conflicts) != (
                PhaseMemberOutputGap.NATIVE_COMPARTMENT_ROLE_CONTRADICTED in self.gaps):
            raise ValueError('phase member lost its native photo compartment contradiction')
        if self.compartment_role_conflicts and not self.work.native_compartment_check_work_units:
            first = self.compartment_role_conflicts[0]
            if (not self.work.fixed_anchor_check_work_units or len(self.compartment_role_conflicts) != 1
                    or not isinstance(first, NativeCompartmentRoleRefutation)
                    or first.opposite_face_id is not None or first.confirmed_face_observation_id is not None
                    or self.local_fit is not None or self.late_projection is not None or self.phase_assessment is not None
                    or self.projection_snapshot is not None or self.restored_native_roles or self.refuted_removed_faces
                    or closing is not None
                    or initial is not None and (initial.protected_pair is not None or initial.stripe_anchor is not None)):
                raise ValueError("early compartment contradiction lacks its original fixed anchor and charge")
        refutation = phase_member_physical_refutation(self.adjacency, native_grid, self.compartment_role_conflicts)
        if pair is not None or closing is not None or initial is not None and initial.stripe_anchor is not None:
            # A failure of this sufficient, conditional construction cannot
            # dispose of the original producer or any of its obligations.
            refutation = None
        if refutation is not None and self.admission is None:
            raise ValueError("member refutation lacks its original and current producer identity")
        if refutation is not None and not self.gaps:
            raise ValueError("physically refuted member cannot acquire output qualification")
        object.__setattr__(self, "physical_refutation", refutation)
        object.__setattr__(self, "disposition", (
            PhaseMemberDisposition.PHYSICALLY_REFUTED if refutation is not None else
            PhaseMemberDisposition.UNRESOLVED if self.gaps else PhaseMemberDisposition.QUALIFIED_OUTPUT))

    @property
    def state(self) -> EvidenceState:
        return EvidenceState.SUPPORTED if not self.gaps else EvidenceState.UNAVAILABLE


def _conditional_phase(lane, scope, fit, projection) -> PhaseFitResult:
    receipt = TemplateSearchReceipt(
        observation_count=len(lane.phase_input.observations), role_count=len(fit.role_bindings),
        phase_lookup_count=0, role_binding_count=0, adjacency_relation_evaluation_count=0,
        local_refinement_lookup_count=0, local_refinement_binding_count=0,
        phase_hypothesis_count=0, phase_offset_lookup_count=0,
        direct_observation_count=0, inferred_role_count=len(fit.unbound_role_indices),
    )
    return PhaseFitResult(
        fit.template, fit, None, PhaseFitStatus.UNRESOLVED,
        "conditional registered member; discrete selection remains unresolved", receipt,
        lane.phase_competition.registered_direct_observation_ids,
        PhaseFailureKind.DISCRETE_PHASE_AMBIGUOUS,
        best_phase_candidate_authority_projection=projection,
    )


def _registered_faces(lane):
    guarded = getattr(lane, 'guarded_raster_ordinals', None)
    divider = getattr(lane, 'native_divider_ordinals', None)
    if guarded is None and divider is not None and divider.material_face_role_ids:
        return divider
    return guarded


def assess_phase_member_output(lane, scope: PhaseCompetitionScope,
                               member: PhaseCompetitionMember, *,
                               original_registration=None,
                               strip_registration=None,
                               coarse_geometry_preparation=None,
                               direct_role_input_preparation=None,
                               maximum_photo_support_temporary_bytes=None,
                               photo_support_preparation=None,
                               local_cross_refinement_cache=None,
                               geometry_memo=None,
                               material_qualification_bands=None,
                               guarded_stock_band_id=None,
                               native_frame_preparation=None,
                               available_work_units=MAX_COMPLETE_PHASE_OUTPUT_WORK_UNITS) -> PhaseMemberOutputProof:
    """Rebuild a given member without using selected W, H or Cross results."""
    gaps = []
    detail = None
    work = PhaseMemberOutputWork()
    local = late = assessed = width = adjacency = context = placement = propagation = None
    stock_band_completion = None
    width_completion = None
    raster_protection = None
    late_output = None
    member_cross_context = None
    native_grid = admission = native_output = None
    snapshot = None
    initial_projection = initial_calls = None
    initial_fit = member.projected_fit
    prior_fit = None
    original_projection = member.projection
    compartment = getattr(lane, 'native_aperture_compartments', None)
    guarded = getattr(lane, 'guarded_raster_ordinals', None)
    ordinal_roles = compartment.ordinal_roles if compartment is not None else (
        None if guarded is None else guarded.ordinal_roles)
    domain = lane.phase_input.source_domain
    interior_scene_sides = ()
    confirmed_exterior = None
    whole_photo_coverage = None
    end_partition = None
    texture_partition = None
    registered_partition = None
    separated_partition = None
    scene_partition = None
    pair_partition = None
    transverse_partition = None
    projected_partition = None
    departure_partition = None
    confirmed_divider_faces = guarded.confirmed_divider_faces if guarded is not None and compartment is None else None
    scene_apertures = ()
    if ordinal_roles is None and domain is not None:
        ordinal_roles = domain.native_ordinal_roles
        divider = getattr(lane, 'native_divider_ordinals', None)
        if divider is not None:
            interior_scene_sides = divider.interior_scene_sides
            optical = divider.connected_optical
            separated = divider.separated_scenes
            if getattr(divider, 'registered_texture', None) is not None and divider.roles == ordinal_roles:
                registered_partition = divider
            if separated is not None and separated.chain and divider.roles == ordinal_roles:
                separated_partition = divider
            if optical is not None:
                pair = getattr(optical, 'interior_pair', None)
                if pair is not None and pair.evidence is not None and divider.roles == ordinal_roles:
                    pair_partition = divider
                if getattr(optical, 'projected_end_chains', ()) and divider.roles == ordinal_roles:
                    projected_partition = divider
                if (getattr(optical, 'transverse_shoulders', ()) or getattr(divider, 'interleaved_scene_order', False)
                        or getattr(optical, 'interior_order', None) is not None
                        or getattr(optical, 'tapered_stock', None) is not None
                        or getattr(optical, 'profile_stock', None) is not None) and (
                        divider.roles == ordinal_roles):
                    transverse_partition = divider
                if (getattr(optical, 'strip_departures', None) is not None and optical.strip_departures.faces
                        and divider.roles == ordinal_roles):
                    departure_partition = divider
                if ordinal_roles is not None and ordinal_roles.connected_scene_sides and divider.roles == ordinal_roles:
                    scene_partition = divider
                if (optical.bounded_scene_read is not None and optical.terminal_width is not None
                        and optical.terminal_width.evidence is not None and divider.roles.verified_terminal_scenes
                        and len(optical.exact_exterior_anchors) == len(divider.partition.compartments) - 1):
                    end_partition = divider
                if (getattr(divider.roles, 'reserved_prefix', False) and divider.roles == ordinal_roles
                        or optical.paired_texture is not None and optical.paired_texture.confirmed
                        or optical.terminal_texture is not None and optical.terminal_texture.chain
                        or optical.raster_texture is not None and optical.raster_texture.scene_parents):
                    texture_partition = divider
                confirmed_exterior = optical.terminals
                whole_photo_coverage = (optical.terminal_coverage if divider.terminal_aperture_ready
                                        else optical.whole_photo_coverage)
                scene_apertures = tuple(row.face for row in optical.scene_apertures if row.face is not None)
                confirmed_divider_faces = guarded_width_role_faces(optical.width, optical.raw_guards,
                    divider.query_id, divider.roles.direction, len(divider.partition.compartments))
    terminal_protections = () if domain is None else domain.terminal_stock_protections
    compartment_role_conflicts = ()
    refuted_removed_faces = ()
    restored_native_roles = ()
    fit = member.input_fit
    registered_input = (lane.phase_input if material_qualification_bands is None else
                        replace(lane.phase_input, separator_bands=material_qualification_bands))
    independently_restored_roles = set()
    face_source = _registered_faces(lane)
    if (member.projection is not None
            and (material_qualification_bands is not None or face_source is not None and face_source.restorable_roles)):
        wanted = {(row.role_index, row.observation_id) for row in member.projection.projected_out_bindings}
        if (face_source is not None
                and fit.template.direction == face_source.direction
                and fit.template.count == len(face_source.partition.compartments)):
            independently_restored_roles.update(wanted & face_source.restorable_roles)
        for band in material_qualification_bands or ():
            position = band.native_material_separator_position
            if position is None:
                continue
            ordinal, count, direction = position
            if (count, direction) != (fit.template.count, fit.template.direction):
                continue
            end, start = ((band.left_edge_observation_id, band.right_edge_observation_id)
                          if direction > 0 else (band.right_edge_observation_id, band.left_edge_observation_id))
            independently_restored_roles.update(wanted.intersection(((2*ordinal-1,end),(2*ordinal,start))))
    admission_bound = admission_proof_work_bound(len(fit.role_bindings))
    qualification_bound = output_qualification_work_bound(len(fit.role_bindings))
    if available_work_units < admission_bound + qualification_bound:
        return PhaseMemberOutputProof(scope.scope_id, member.record_ordinal,
            None, None, None, None, None, None, None, (), (),
            (PhaseMemberOutputGap.WORK_BOUND_EXCEEDED,), "phase admission/qualification work bound exceeded", work)
    work = replace(work, admission_check_bound=admission_bound,
        qualification_check_work_bound=qualification_bound)
    coverage_preparation = None
    outputs = budgets = ()
    original_optical_outputs = guarded_optical_intervals = ()
    guarded_scene_aperture_faces = ()
    separated_protection = None
    strip_protection = None
    closing_pending = False
    width_before_partition = bracketed = bracketed_protection = None
    short_plan = short_end_protection = None
    native_before = (0, 0) if direct_role_input_preparation is None else (
        direct_role_input_preparation.lookup_count, direct_role_input_preparation.preparation_count)
    group_before = (0 if direct_role_input_preparation is None else
                    direct_role_input_preparation.group_resolution_work_bound)
    local_group_work = 0
    projection_calls = adjacency_calls = None

    def group_work():
        if direct_role_input_preparation is not None:
            return direct_role_input_preparation.group_resolution_work_bound-group_before
        return (local_group_work
            + (0 if initial_calls is None else initial_calls.raw_group_resolution_work_bound)
            + (0 if projection_calls is None else projection_calls.raw_group_resolution_work_bound)
            + (0 if adjacency_calls is None else adjacency_calls.raw_group_resolution_work_bound))

    def current_work_units():
        return _member_work_units(work,len(fit.role_bindings)) + group_work()

    def pending_group_work(template=None):
        if direct_role_input_preparation is not None:
            return direct_role_input_preparation.pending_group_work_bound(phase_input.template if template is None else template)
        from .sequence_raw_groups import phase_raw_group_resolution_work_bound
        return (phase_raw_group_resolution_work_bound(len(phase_input.observations)+3*len(phase_input.separator_bands))
                if phase_input.separator_bands or any(item.raw_evidence_group_id is not None for item in phase_input.observations) else 0)

    def check_compartment_roles(variants, observations, scale, work_limit):
        verified, exterior_work = apply_connected_exterior_terminals(terminal_protections, confirmed_exterior,
                                                                      variants, work_limit=work_limit)
        kept = tuple(item for item in verified if item.terminal_exterior_px is not None
                     or item.incompatible_inner is not None)
        conflicts, spent = terminal_stock_role_conflicts(kept, variants, work_limit=work_limit - exterior_work)
        spent += exterior_work
        if conflicts or ordinal_roles is None:
            return conflicts, spent
        raw_edges = {edge.observation_id: edge for edge in observations}
        transition_guard = PHOTO_BOUNDARY_MEASUREMENT_SPEC.local_window_px(scale) // 2
        conflicts, ordinal_work = ordinal_roles.role_conflicts(variants, raw_edges,
            transition_guard_px=transition_guard, work_limit=work_limit - spent,
            interior_scene_sides=interior_scene_sides, confirmed_divider_faces=confirmed_divider_faces,
            check_measured_trace_domains=(guarded is not None or end_partition is not None
                                          or ordinal_roles.partial_stock_ordinal is not None),
            paired_terminal_partition=end_partition is not None)
        spent += ordinal_work
        if (not conflicts and transverse_partition is not None and (maximum_photo_support_temporary_bytes is None
                or pair_scratch(transverse_partition) <= maximum_photo_support_temporary_bytes)):
            contradiction, charge = refute_transverse_cell(transverse_partition, variants, raw_edges,
                transition_guard, work_limit-spent, measurements=lane.phase_input.sequence_measurement_sets)
            spent += charge
            if contradiction is None and getattr(transverse_partition.connected_optical, 'tapered_stock', None):
                contradiction, charge = refute_reversed_face(transverse_partition, variants, raw_edges, work_limit-spent)
                spent += charge
            if contradiction is None and (getattr(transverse_partition.connected_optical, 'tapered_stock', None)
                    or getattr(transverse_partition.connected_optical, 'interior_order', None)):
                contradiction, charge = refute_aggregate_wall(transverse_partition, variants, raw_edges,
                    lane.phase_input.sequence_measurement_sets, transition_guard, work_limit-spent)
                spent += charge
            if contradiction is not None or pair_partition is None and texture_partition is None:
                return (() if contradiction is None else (contradiction,)), spent
        if (not conflicts and pair_partition is not None and (maximum_photo_support_temporary_bytes is None
                or pair_scratch(pair_partition) <= maximum_photo_support_temporary_bytes)):
            contradiction, charge = refute_interior_pair(pair_partition, variants, raw_edges, transition_guard,
                                                         work_limit-spent)
            return (() if contradiction is None else (contradiction,)), spent + charge
        bound_partition = end_partition or texture_partition or separated_partition or registered_partition
        views = getattr(lane, 'sequence_polarity_views', None)
        baseline = () if views is None else views.baseline_observations
        if not conflicts and scene_partition is not None:
            contradiction, charge = refute_partition_anchor(scene_partition, variants, raw_edges, baseline,
                lane.phase_input.sequence_measurement_sets, guard=transition_guard, work_limit=work_limit-spent)
            return (() if contradiction is None else (contradiction,)), spent + charge
        if not conflicts and bound_partition is not None:
            if getattr(bound_partition.roles, 'reserved_prefix', False):
                conflict, charge = refute_reserved_role(bound_partition, variants, raw_edges,
                                                        transition_guard, work_limit-spent)
                spent += charge
                if conflict is not None:
                    return (conflict,), spent
            if bound_partition.stripe_width_ready:
                conflict, charge = refute_stripe_start(bound_partition, variants, raw_edges,
                                                       transition_guard, work_limit-spent)
                spent += charge
                if conflict is not None:
                    return (conflict,), spent
            connected = bound_partition.connected_optical
            raster_read = None if connected is None else connected.raster_texture
            strip_order = bound_partition.strip_width_order
            projected = getattr(getattr(connected, 'projected_scan', None), 'protection', None)
            if (bound_partition is registered_partition
                    or strip_order is not None or projected is not None
                    or connected is not None and (raster_read is not None or connected.terminal_texture is not None)):
                stock = _raster_stock(bound_partition)
                conflicts, charge = bound_partition.bound_scene_roles.interior_width_conflicts(
                    variants, raw_edges, transition_guard_px=transition_guard, work_limit=work_limit-spent,
                    raster_height=bound_partition.source_shape[1],
                    strip_order=strip_order, entry=getattr(connected, 'strip_entry', None),
                    projected=projected,
                    separate_raster_cells=stock is not None and not stock.ends.shared_contacts,
                    stock_flanks=() if raster_read is None else raster_read.stock_flanks)
                spent += charge
                if conflicts:
                    return conflicts, spent
            contradiction, charge = refute_guarded_bound_roles(bound_partition, variants, raw_edges,
                transition_guard_px=transition_guard, work_limit=work_limit - spent, baseline=baseline)
            if contradiction is None and connected is not None and connected.paired_texture is not None:
                spent += charge
                contradiction, charge = projected_end_span_conflict(bound_partition, variants, raw_edges,
                                                                    transition_guard, work_limit-spent)
            if (contradiction is None and departure_partition is bound_partition
                    and (maximum_photo_support_temporary_bytes is None
                         or pair_scratch(bound_partition) <= maximum_photo_support_temporary_bytes)):
                spent += charge
                contradiction, charge = refute_strip_departure(bound_partition, variants, raw_edges,
                                                               transition_guard, work_limit-spent)
            if (contradiction is None and registered_partition is not None
                    and variants[0].phase_lattice_fit.integer_slot_offset < 0):
                spent += charge
                contradiction, charge = registered_entry_conflict(registered_partition, variants,
                    transition_guard, work_limit-spent)
            # The second order supplements the original partition. Never
            # rebuild all anchor envelopes when earlier facts suffice.
            if (contradiction is None and projected_partition is bound_partition
                    and (maximum_photo_support_temporary_bytes is None
                         or pair_scratch(bound_partition) <= maximum_photo_support_temporary_bytes)):
                spent += charge
                contradiction, charge = refute_transverse_cell(bound_partition, variants, raw_edges,
                                                               transition_guard, work_limit-spent)
            return (() if contradiction is None else (contradiction,)), spent + charge
        if conflicts or guarded is None:
            return conflicts, spent
        conflict, model_work = refute_authorized_guarded_model_roles(guarded, variants, raw_edges,
            transition_guard_px=transition_guard, work_limit=work_limit - spent)
        spent += model_work
        if conflict is None and compartment is None:
            conflict, extra = refute_guarded_bound_roles(guarded, variants, raw_edges,
                transition_guard_px=transition_guard, work_limit=work_limit - spent, baseline=baseline)
            spent += extra
        if conflict is None and compartment is None:
            conflict, extra = refute_guarded_opposite_face(guarded, variants, raw_edges,
                transition_guard_px=transition_guard, work_limit=work_limit - spent)
            spent += extra
        return (() if conflict is None else (conflict,)), spent

    def result():
        nonlocal compartment_role_conflicts, work
        if closing_pending and strip_protection is None:
            gaps.append(PhaseMemberOutputGap.PHASE_GEOMETRY_UNAVAILABLE)
        if ((ordinal_roles is not None or terminal_protections) and not work.native_compartment_check_work_units and gaps
                and not compartment_role_conflicts
                and not outputs and PhaseMemberOutputGap.WORK_BOUND_EXCEEDED not in gaps):
            early_variants = (member.input_fit, *(state for state in (prior_fit, initial_fit, local,
                None if snapshot is None else snapshot.checked_fit, late_output,
                None if propagation is None else propagation.output_fit,
                None if stock_band_completion is None else stock_band_completion.propagation.input_fit,
                None if width_completion is None else width_completion.propagation.input_fit,
                None if width_completion is None else width_completion.propagation.output_fit,
                fit) if state is not None))
            scale = lane.lane.scan_canvas.axis_scales.width_axis_px_per_mm.maximum
            # Check only actual mappings. A failed projection has no fit
            # with a removed role that can supply a competing interpretation.
            remaining = max(0, available_work_units-current_work_units())
            compartment_role_conflicts, spent = check_compartment_roles(
                early_variants, lane.phase_input.observations, scale, remaining)
            work = replace(work, native_compartment_check_work_units=spent)
            if compartment_role_conflicts:
                gaps.append(PhaseMemberOutputGap.NATIVE_COMPARTMENT_ROLE_CONTRADICTED)
        own_admission = admission or assess_phase_member_admission(member.input_fit, fit,
            holder_span_px=scope.holder_span_px, source_domain=scope.source_domain)
        if (own_admission.original_holder_admitted != member.holder_admitted
                or own_admission.original_source_domain_admitted != member.source_domain_admitted
                or own_admission.original_source_terminal_role_indices != member.source_terminal_role_indices):
            raise ValueError("phase member admission lost its frozen producer inputs")
        if not own_admission.current_holder_admitted and short_end_protection is None:
            gaps.append(PhaseMemberOutputGap.HOLDER_ADMISSION_UNAVAILABLE)
        if own_admission.current_source_domain_admitted is False:
            gaps.append(PhaseMemberOutputGap.SOURCE_DOMAIN_UNAVAILABLE)
        refutation_checks = (0 if adjacency is None and native_grid is None else
            1 + (0 if adjacency is None else len(adjacency.registered_role_associations))
            + (0 if native_grid is None else len(native_grid.facts)))
        chain_bytes, _chain_visits = _source_width_evidence_costs(width)
        measured_work = replace(work, physical_refutation_check_count=refutation_checks,
            raw_group_resolution_work_bound=group_work(),
            peak_temporary_bytes=max(work.peak_temporary_bytes,
            0 if pair_partition is None else pair_scratch(pair_partition),
            0 if transverse_partition is None else pair_scratch(transverse_partition),
            0 if projected_partition is None else pair_scratch(projected_partition),
            0 if departure_partition is None else pair_scratch(departure_partition),
            0 if scene_partition is None else partition_anchor_bytes(
                lane.phase_input.sequence_measurement_sets, fit.template.count),
            0 if initial_calls is None else initial_calls.raw_group_peak_temporary_bytes,
            0 if projection_calls is None else projection_calls.raw_group_peak_temporary_bytes,
            0 if adjacency_calls is None else adjacency_calls.raw_group_peak_temporary_bytes,
            0 if assessed is None else output_qualification_bytes_bound(len(fit.role_bindings)),
            4096 + work.role_lookup_count * 32 + work.cross_evaluated_fit_count * 1024
            + work.output_evaluation_count * 4096)
            + admission_proof_bytes_bound(len(fit.role_bindings)) + 256 + len(fit.role_bindings) * 32
            + chain_bytes)
        if coverage_preparation is not None:
            measured_work = replace(measured_work, coverage_input_preparation_count=1,
                coverage_corridor_lookup_count=coverage_preparation.lookup_count,
                coverage_corridor_preparation_count=coverage_preparation.preparation_count,
                peak_temporary_bytes=measured_work.peak_temporary_bytes + coverage_preparation.reserved_bytes)
        if direct_role_input_preparation is not None:
            measured_work = replace(measured_work,
                direct_role_input_lookup_count=direct_role_input_preparation.lookup_count - native_before[0],
                direct_role_input_preparation_count=direct_role_input_preparation.preparation_count - native_before[1])
        if assessed is None:
            measured_work = replace(measured_work, qualification_check_work_bound=output_qualification_work_bound(
                len(fit.role_bindings), phase_missing=True))
        measured_work = _reserve_member_qualification_replay(
            measured_work, assessed, gaps, native_output, available_work_units)
        return PhaseMemberOutputProof(scope.scope_id, member.record_ordinal, local, late,
            assessed, width, adjacency, member_cross_context,
            placement, outputs, budgets,
            tuple(dict.fromkeys(gaps)), detail, measured_work, adjacency_propagation=propagation,
            native_grid_association=native_grid, admission=own_admission, native_photo_output=native_output,
            projection_snapshot=snapshot, initial_projection=initial_projection, compartment_role_conflicts=compartment_role_conflicts,
            refuted_removed_faces=refuted_removed_faces, restored_native_roles=restored_native_roles,
            stock_band_completion=stock_band_completion, width_completion=width_completion,
            raster_protection=raster_protection,
            optical_original_outputs=original_optical_outputs,
            guarded_optical_intervals=guarded_optical_intervals, guarded_scene_aperture_faces=guarded_scene_aperture_faces,
            separated_protection=separated_protection, width_before_partition=width_before_partition,
            strip_protection=strip_protection,
            bracketed_protection=bracketed_protection, short_end_protection=short_end_protection)

    unprojected = member.projection is None
    registered = None
    pair = None
    interior = pair_partition is not None and pair_partition.interior_size is not None
    transverse_scan = pair_partition is not None and pair_partition.transverse_size is not None
    stock_partition = pair_partition if interior or transverse_scan else texture_partition
    if material_qualification_bands is None and (interior or _raster_stock(texture_partition) is not None):
        registered = next((s for s in lane.phase_competition.competition_scopes
                           if s.scope_id == lane.phase_competition.current_competition_scope_id), None)
    if (material_pair_candidate(scope, member, registered, interior=interior)
            and registered_inputs_match(registered, registered_input)
            and not registered_input.global_lattice_evidence.pitch_observation_ids
            and registered.source_domain.native_ordinal_roles == stock_partition.roles):
        visits, peak = pair_check_bounds(registered, len(registered_input.observations),
            len(registered_input.separator_bands), 0 if interior else len(_raster_stock(texture_partition).confirmed),
            interior=interior)
        if (current_work_units() + visits > available_work_units or maximum_photo_support_temporary_bytes is not None
                and peak > maximum_photo_support_temporary_bytes):
            gaps.append(PhaseMemberOutputGap.WORK_BOUND_EXCEEDED)
            return result()
        work = replace(work, material_pair_work_units=visits, peak_temporary_bytes=max(work.peak_temporary_bytes, peak))
        authority = assess_direct_role_binding_authority(fit, registered_input.observations,
            registered_input.separator_bands, registered_input.sequence_measurement_sets,
            outer_material_boundaries=registered_input.outer_material_boundaries,
            input_preparation=direct_role_input_preparation)
        views = getattr(lane, 'sequence_polarity_views', None)
        if views is not None and (unprojected or authority == member.projection.input_direct_role_authority):
            pair = measure_material_pair(fit, authority, stock_partition, registered_input.observations,
                                         registered_input.separator_bands, domain.source_extent,
                                         baseline=views.baseline_observations)
    grid_check = registered_strip_grid(scope, member, strip_registration, registered_partition)
    closing = None
    if (pair is None and grid_check is None and transverse_partition is not None
            and not independently_restored_roles and material_qualification_bands is None
            and scope.source_domain == registered_input.source_domain):
        stock = getattr(transverse_partition.connected_optical, 'tapered_stock', None)
        if closing_grid_candidate(scope, member, getattr(stock, 'closing_advance', None)):
            closing = stock.closing_advance
    if pair is None and grid_check is None and closing is None and not unprojected and (
            not member.projection.eligible or member.projected_fit is None):
        gaps.append(PhaseMemberOutputGap.PROJECTION_FAILED)
        detail = member.projection.reason
        portfolio = getattr(lane, 'phase_projection_snapshots', None)
        lookup_bound = 0 if portfolio is None else 2 * len(portfolio.snapshots)
        if current_work_units() + lookup_bound > available_work_units:
            gaps.append(PhaseMemberOutputGap.WORK_BOUND_EXCEEDED)
            return result()
        work = replace(work, registered_fact_check_bound=lookup_bound)
        captured = None if portfolio is None else portfolio.lookup(scope.scope_id, member.record_ordinal)
        if captured is not None:
            captured.validate_member(member)
            original = scope.input_context
            if original is None:
                raise ValueError('rejected projection lost its registered input context')
            queries = tuple(item for item in lane.phase_input.sequence_measurement_sets
                            if item.query.query_id in original.sequence_measurement_query_ids)
            pairs = tuple(item for item in lane.phase_input.overlap_edge_pair_observations
                          if item.observation_id in original.overlap_observation_ids)
            if (tuple(item.query.query_id for item in queries) != original.sequence_measurement_query_ids
                    or tuple(item.observation_id for item in pairs) != original.overlap_observation_ids):
                raise ValueError('rejected projection borrowed another registered query or topology pair')
            phase_input = replace(registered_input, template=captured.checked_fit.template,
                phase_authority_px=scope.phase_authority_px, sequence_measurement_sets=queries,
                overlap_edge_pair_observations=pairs)
            # The snapshot is only the already-computed numeric state. The
            # original physical owner must reproduce the actual contradiction.
            reserve = _pre_cross_work_reserve(captured.checked_fit, phase_input)
            if current_work_units() + reserve + pending_group_work(captured.checked_fit.template) > available_work_units:
                gaps.append(PhaseMemberOutputGap.WORK_BOUND_EXCEEDED)
                return result()
            fit = captured.checked_fit
            snapshot = captured
            assessed = _conditional_phase(lane, scope, fit, captured.projection)
            coverage_preparation = AdjacencyCoveragePreparation(queries, fit.template)
            adjacency = assess_phase_candidate_adjacency(fit, phase_input.observations,
                phase_input.separator_bands, queries, pairs,
                source_domain=phase_input.source_domain,
                outer_material_boundaries=phase_input.outer_material_boundaries,
                direct_role_input_preparation=direct_role_input_preparation,
                adjacency_coverage_preparation=coverage_preparation)
            work = replace(work, phase_authority_check_bound=1,
                registered_fact_check_bound=lookup_bound + _registered_fact_work_bound(fit, phase_input),
                adjacency_relation_check_count=adjacency.adjacency_check_count,
                adjacency_trace_check_count=adjacency.coverage_trace_check_count)
            if adjacency.state == EvidenceState.CONTRADICTED:
                gaps.append(PhaseMemberOutputGap.NATIVE_ADJACENCY_CONTRADICTED)
        return result()
    if (unprojected and registered is None and material_qualification_bands is None
            and texture_partition is not None and texture_partition.signed_strip_order is not None):
        current = next((s for s in lane.phase_competition.competition_scopes
                        if s.scope_id == lane.phase_competition.current_competition_scope_id), None)
        if signed_strip_grid_candidate(member.input_fit, current, texture_partition, registered_input.separator_bands):
            registered = current
    if (unprojected and registered is None and material_qualification_bands is None
            and (transverse_scan or independent_strip_height(transverse_partition) is not None
                 or transverse_partition is not None and transverse_partition.interleaved_scene_order
                 or separated_partition is not None and separated_partition.separated_size_ready)):
        # The early mapping keeps its original bindings. Recompute its own
        # projection now that the same source has registered native observations.
        registered = next((s for s in lane.phase_competition.competition_scopes
                           if s.scope_id == lane.phase_competition.current_competition_scope_id), None)
    if (pair is None and unprojected and original_registration is not None
            and initial_mapping_allowed(scope, member, original_registration)):
        registered = original_registration
    project_initial = unprojected and registered is not None and initial_mapping_allowed(scope, member, registered)
    if grid_check is not None:
        registered = strip_registration
        project_initial = True
    if closing is not None:
        registered = scope
        project_initial = True
    stripe = (measured_stripe_anchor(scope, member, texture_partition)
              if independently_restored_roles and material_qualification_bands is None else None)
    if stripe is not None:
        registered = scope
        prior_fit = member.projected_fit
        project_initial = True
    if (pair is None and not project_initial
            and not (member.input_residual_compatible if unprojected else member.projected_residual_compatible)):
        gaps.append(PhaseMemberOutputGap.RESIDUAL_INCOMPATIBLE)
        return result()
    if not member.holder_admitted:
        gaps.append(PhaseMemberOutputGap.HOLDER_ADMISSION_UNAVAILABLE)
    if member.source_domain_admitted is False:
        gaps.append(PhaseMemberOutputGap.SOURCE_DOMAIN_UNAVAILABLE)
    if not member.phase_anchor_ceiling_satisfied:
        gaps.append(PhaseMemberOutputGap.PHASE_ANCHOR_CEILING_UNAVAILABLE)
    fit = pair.seed(member.input_fit) if pair is not None else (
        member.input_fit if unprojected or stripe is not None or grid_check is not None or closing is not None
        else member.projected_fit)
    if independently_restored_roles and stripe is None:
        fit, restored_native_roles = restore_compartment_local_roles(
            fit, member.input_fit, independently_restored_roles)
    def inputs_for(own_fit):
        return replace(registered_input, template=own_fit.template, phase_authority_px=scope.phase_authority_px,
            global_lattice_evidence=GlobalLatticeAuthorityEvidence(
                phase_observation_ids=tuple(identity for identity in
                    lane.phase_input.global_lattice_evidence.phase_observation_ids
                    if scope.phase_authority_px is not None and identity in own_fit.phase_anchor_observation_ids),
                pitch_observation_ids=lane.phase_input.global_lattice_evidence.pitch_observation_ids))

    phase_input = inputs_for(fit)
    if pair is not None or (not gaps and project_initial):
        if not registered_inputs_match(registered, phase_input):
            gaps.append(PhaseMemberOutputGap.PROJECTION_NOT_EVALUATED)
            detail = "registered measurement context differs from this historical mapping"
            return result()
        visits, peak = initial_projection_bounds(fit, registered, len(phase_input.observations),
                                                 len(phase_input.separator_bands), closing=closing)
        group_bound = pending_group_work()
        keep = initial_projection_retained_bytes(len(fit.role_bindings))
        if pair is not None:
            keep += 8192 + 2048*len(fit.role_bindings)
        if (current_work_units() + visits + group_bound > available_work_units
                or maximum_photo_support_temporary_bytes is not None and peak+keep > maximum_photo_support_temporary_bytes):
            gaps.append(PhaseMemberOutputGap.WORK_BOUND_EXCEEDED)
            detail = "initial registered projection exceeds complete phase work"
            return result()
        if maximum_photo_support_temporary_bytes is not None:
            maximum_photo_support_temporary_bytes -= keep
        initial_calls = CandidateProjectionWork()
        initial_fit, original_projection = _project_late_local_candidate(fit, phase_input, allow_direct_rank=True,
            registered_strip_grid=grid_check,
            previous_strip_projection=member.projection if grid_check is not None or closing is not None else None,
            paired_advance=closing,
            interior_pair=pair if isinstance(pair, InteriorMaterialHoldout) else None,
            direct_role_input_preparation=direct_role_input_preparation, projection_work=initial_calls,
            available_projection_work_units=visits+group_bound, initial_registered_projection=True)
        initial_projection = PhaseMemberInitialProjection(scope.scope_id, member.record_ordinal, registered.scope_id,
            original_projection, initial_fit, initial_calls.direct_fit_count, initial_calls.nominal_grid_solve_count,
            initial_calls.nominal_grid_solve_success_count, pair, stripe, grid_check, closing)
        visits, _ = initial_projection_bounds(fit, registered, len(phase_input.observations),
                                               len(phase_input.separator_bands), attempt=initial_projection)
        work = replace(work, initial_projection_work_units=visits, peak_temporary_bytes=max(work.peak_temporary_bytes, peak))
        if initial_fit is None:
            gaps.append(PhaseMemberOutputGap.PROJECTION_FAILED)
            detail = original_projection.reason
            return result()
        fit = initial_fit
        if pair is not None and not pair.independently_positioned(fit):
            gaps.append(PhaseMemberOutputGap.PHASE_GEOMETRY_UNAVAILABLE)
            return result()
        phase_input = inputs_for(fit)
    # Local completion can bind an empty role, but cannot replace a
    # source-wide, role-qualified original phase anchor. Compare that
    # immutable line with the original walls before rebuilding the rest.
    if (texture_partition is not None and pair is None and stripe is None and closing is None and not independently_restored_roles
            and material_qualification_bands is None and direct_role_input_preparation is not None
            and (texture_partition.signed_strip_order is not None or texture_partition.interleaved_scene_order)
            and texture_partition.roles == ordinal_roles and phase_input.observations is direct_role_input_preparation.inputs[0]):
        guard = PHOTO_BOUNDARY_MEASUREMENT_SPEC.local_window_px(
            lane.lane.scan_canvas.axis_scales.width_axis_px_per_mm.maximum) // 2
        space = 16384 + 1024*len(fit.role_bindings)
        # Reserve the two input lookups plus at most two cold preparations.
        room = available_work_units-current_work_units()-4
        if (room >= 2*len(phase_input.observations) + 64+16*len(fit.role_bindings)
                and (maximum_photo_support_temporary_bytes is None or space <= maximum_photo_support_temporary_bytes)):
            edges, index_cost = direct_role_input_preparation.local_registered_edges()
            intrinsic = direct_role_input_preparation.intrinsic_bases()
            compartment_role_conflicts, spent = fixed_strip_conflict(member.input_fit, initial_fit,
                ordinal_roles, edges, intrinsic, guard, room-index_cost)
            work = replace(work, fixed_anchor_check_work_units=spent, local_partition_work_bound=index_cost,
                           peak_temporary_bytes=max(work.peak_temporary_bytes, space))
            if compartment_role_conflicts:
                gaps.append(PhaseMemberOutputGap.NATIVE_COMPARTMENT_ROLE_CONTRADICTED)
                return result()
    # Separator support can add at most two aggregate edges per band.
    refine_bound = len(fit.role_bindings) * (len(phase_input.observations)
        + 2 * len(phase_input.separator_bands) + 1) + 4
    if fit.unbound_role_indices:
        from .local_width_intervals import local_width_interval_stage_work_bound
        refine_bound += local_width_interval_stage_work_bound(
            len(phase_input.observations) + 2 * len(phase_input.separator_bands), len(fit.role_bindings))
    local_partition, local_guard = local_binding_partition(phase_input)
    scene_plan = connected_partition_work(scene_partition, fit)
    partition_bytes = 8192 + 64 * scene_plan if scene_plan else 0
    refine_bound += scene_plan
    traces = partition_scan = 0
    if local_partition is not None:
        # A role may be attempted as a separator endpoint and in its frame.
        # Reuse the frozen source partition, never a selected placement.
        partition_scan = len(local_partition.compartments)
        traces = max((len(part.original_trace_bounds) for part in local_partition.compartments), default=0)
        partition_bytes = max(partition_bytes, 8192 + 128 * (len(phase_input.observations) + traces))
        refine_bound += partition_scan + len(phase_input.observations) + 2 * ordinal_role_check_work(
            len(fit.role_bindings), traces)
    if (current_work_units() + refine_bound + pending_group_work(fit.template) > available_work_units
            or maximum_photo_support_temporary_bytes is not None and partition_bytes > maximum_photo_support_temporary_bytes):
        gaps.append(PhaseMemberOutputGap.WORK_BOUND_EXCEEDED)
        detail = "complete phase native refinement work bound exceeded"
        return result()
    intrinsic = (intrinsic_direct_role_authority_bases(phase_input.observations, phase_input.sequence_measurement_sets)
        if direct_role_input_preparation is None else direct_role_input_preparation.intrinsic_bases())
    refined = _refine_local_role_bindings(fit, phase_input.observations, phase_input.separator_bands,
        intrinsic_coordinate_authority_ids=frozenset(intrinsic),
        ordinal_roles=local_partition, transition_guard_px=local_guard,
        direct_role_input_preparation=direct_role_input_preparation)
    local = refined.fit
    local_group_work = refined.raw_group_resolution_work_bound
    attempts = refined.partition_attempt_count
    if attempts > 2 * len(fit.role_bindings):
        raise ValueError("local divider checks exceeded the two original role passes")
    charged = work.local_partition_work_bound + partition_scan + scene_plan
    if attempts:
        charged += len(phase_input.observations) + ordinal_role_check_work(attempts, traces)
    work = replace(work, role_lookup_count=refined.role_lookup_count, local_partition_work_bound=charged,
        local_binding_count=refined.binding_count,
        local_width_interval_index_work_bound=refined.width_interval_index_work_bound,
        peak_temporary_bytes=max(work.peak_temporary_bytes, partition_bytes + refined.width_interval_peak_temporary_bytes,
                                 refined.raw_group_peak_temporary_bytes))
    if closing is not None and not closing.confirms_local_start(local):
        gaps.append(PhaseMemberOutputGap.PHASE_GEOMETRY_UNAVAILABLE)
        detail = "registered stock start lacks independent local confirmation"
        return result()
    registered_fact_bound = _registered_fact_work_bound(fit, phase_input)
    terminal_limit = None if compartment is None else compartment.terminal_grid_limit(local, phase_input.outer_material_boundaries)
    if terminal_limit is not None and (terminal_limit.direction * (local.model_role_positions_px[-1] - terminal_limit.limit_px) <= 0
            or assess_phase_member_admission(member.input_fit, local, holder_span_px=scope.holder_span_px,
                source_domain=scope.source_domain).current_holder_admitted):
        terminal_limit = None
    projection_calls = CandidateProjectionWork()
    try:
        projected, late = _project_late_local_candidate(local, phase_input, allow_direct_rank=True,
            direct_role_input_preparation=direct_role_input_preparation, projection_work=projection_calls,
            terminal_limit=terminal_limit,
            scene_limits=connected_partition_limits(scene_partition, local),
            available_projection_work_units=max(0, available_work_units
                - current_work_units()
                - _pre_cross_work_reserve(local, phase_input)))
        late_output = projected
    except CandidateProjectionWorkBoundError as error:
        gaps.append(PhaseMemberOutputGap.WORK_BOUND_EXCEEDED)
        detail = str(error)
        return result()
    work = replace(work, late_projection_count=int(late is not None),
        late_projection_work_bound=projection_calls.projection_work_bound,
        late_direct_fit_count=projection_calls.direct_fit_count,
        late_nominal_grid_solve_count=projection_calls.nominal_grid_solve_count,
        late_nominal_grid_solve_success_count=projection_calls.nominal_grid_solve_success_count)
    if projected is None:
        gaps.append(PhaseMemberOutputGap.PROJECTION_FAILED)
        detail = None if late is None else late.reason
        return result()
    fit = projected
    if current_work_units() + _pre_cross_work_reserve(fit, phase_input) > available_work_units:
        gaps.append(PhaseMemberOutputGap.WORK_BOUND_EXCEEDED)
        detail = "complete phase prerequisite work bound exceeded"
        return result()
    if not _phase_residual_compatible(fit):
        gaps.append(PhaseMemberOutputGap.RESIDUAL_INCOMPATIBLE)
    phase = _conditional_phase(lane, scope, fit, late or original_projection)
    coverage_preparation = AdjacencyCoveragePreparation(phase_input.sequence_measurement_sets, fit.template)
    work = replace(work, phase_authority_check_bound=4, registered_fact_check_bound=4 * registered_fact_bound)
    phase = _attach_selected_candidate_authorities(phase, phase_input, directly_observed_ordinals=(),
        direct_role_input_preparation=direct_role_input_preparation,
        adjacency_coverage_preparation=coverage_preparation)
    analysis = derive_adjacency_relations(fit, phase.adjacency_continuity_observations)
    relation_checks = analysis.evaluated_adjacency_count
    if _physical_relation_identities(analysis.relations) - _physical_relation_identities(fit.adjacency_relations):
        refit_bound = candidate_projection_work_bound(fit, len(phase_input.observations), len(phase_input.separator_bands))
        partition_cost = partition_fit_cost(texture_partition or transverse_partition, fit)
        refit_bound += partition_cost
        refit_group_bound = pending_group_work()
        # The refit adds one authority/fact pass, one adjacency scan, one
        # coverage lookup/preparation pass and three raw-input preparations.
        remaining_base = _pre_cross_work_reserve(fit, phase_input) - 4 * registered_fact_bound - 4 * len(fit.role_bindings)
        refit_followup = registered_fact_bound + len(fit.role_bindings) + 3 * (fit.template.count - 1) + 9
        if (current_work_units() + remaining_base
                + refit_followup + refit_bound + refit_group_bound > available_work_units):
            gaps.append(PhaseMemberOutputGap.WORK_BOUND_EXCEEDED)
            detail = "complete phase adjacency propagation work bound exceeded"
            work = replace(work, adjacency_relation_check_count=relation_checks)
            return result()
        calls = adjacency_calls = CandidateProjectionWork()
        measured_limits = partition_fit_limits(texture_partition, fit, analysis.relations) if partition_cost else ()
        advance = paired_grid_advance(transverse_partition, fit, analysis.relations) if partition_cost else None
        propagated, projection = _project_late_local_candidate(fit, phase_input, allow_direct_rank=True,
            direct_role_input_preparation=direct_role_input_preparation,
            adjacency_relations=analysis.relations, projection_work=calls,
            registered_limits=measured_limits,
            paired_advance=advance,
            available_projection_work_units=refit_bound+refit_group_bound)
        if projection is None:
            raise ValueError("new registered adjacency fact did not enter fixed-member projection")
        propagation = PhaseMemberAdjacencyPropagation(fit, analysis, projection, propagated)
        work = replace(work, adjacency_refit_count=1, adjacency_direct_fit_count=calls.direct_fit_count,
            adjacency_nominal_grid_solve_count=calls.nominal_grid_solve_count,
            adjacency_nominal_grid_solve_success_count=calls.nominal_grid_solve_success_count,
            adjacency_refit_work_bound=refit_bound,
            adjacency_relation_check_count=relation_checks,
            peak_temporary_bytes=max(work.peak_temporary_bytes, 4096 + 1024 * (
                len(phase_input.observations) + len(phase_input.separator_bands) + len(fit.role_bindings))))
        if propagated is None:
            gaps.append(PhaseMemberOutputGap.ADJACENCY_PROPAGATION_FAILED)
            detail = projection.reason
            return result()
        fit = propagated
        phase = _attach_selected_candidate_authorities(_conditional_phase(lane, scope, fit, projection),
            phase_input, directly_observed_ordinals=(), direct_role_input_preparation=direct_role_input_preparation,
            adjacency_coverage_preparation=coverage_preparation)
        analysis = derive_adjacency_relations(fit, phase.adjacency_continuity_observations)
        relation_checks += analysis.evaluated_adjacency_count
        wanted = missing_guarded_band_role(fit, phase_input.separator_bands, guarded_stock_band_id)
        if wanted:
            refit_bound = candidate_projection_work_bound(fit, len(phase_input.observations), len(phase_input.separator_bands))
            completion_work = refine_bound + refit_bound + 2 * registered_fact_bound + 64 * len(fit.role_bindings)
            group_bound = pending_group_work()
            extra_bytes = partition_bytes + 16384 + 2048 * len(fit.role_bindings) + 1024 * (
                len(phase_input.observations) + len(phase_input.separator_bands))
            if (current_work_units() + completion_work + group_bound + _pre_cross_work_reserve(fit, phase_input)
                    <= available_work_units and (maximum_photo_support_temporary_bytes is None
                        or work.peak_temporary_bytes + extra_bytes <= maximum_photo_support_temporary_bytes)):
                candidate = _refine_local_role_bindings(fit, phase_input.observations, phase_input.separator_bands,
                    intrinsic_coordinate_authority_ids=frozenset(intrinsic),
                    ordinal_roles=local_partition, transition_guard_px=local_guard,
                    direct_role_input_preparation=direct_role_input_preparation)
                completed, recovered = restore_compartment_local_roles(fit, candidate.fit, wanted)
                work = replace(work, stock_band_completion_work_units=completion_work + (
                    candidate.raw_group_resolution_work_bound if direct_role_input_preparation is None else 0),
                    peak_temporary_bytes=max(work.peak_temporary_bytes, extra_bytes +
                        candidate.width_interval_peak_temporary_bytes + candidate.raw_group_peak_temporary_bytes))
                if recovered:
                    stock_band_completion, updated = _refit_stock_faces(lane, scope, phase_input, propagation,
                        completed, recovered, (guarded_stock_band_id,), direct_role_input_preparation,
                        coverage_preparation, refit_bound+group_bound)
                    if updated is not None:
                        fit, phase, analysis = updated
    ordinals = tuple(fact.relation_ordinal for fact in analysis.adjacency_facts)
    scales = lane.lane.scan_canvas.axis_scales
    source = SourceScanGeometry.create(lane.source_scan_geometry.frame_spec,
        scale_authority=scales)
    provenance = tuple(item for item in (original_projection, late,
        None if propagation is None else propagation.projection,
        None if stock_band_completion is None or stock_band_completion.propagation.output_fit is None
            else stock_band_completion.propagation.projection) if item is not None)
    removed = {(binding.role_index, binding.observation_id) for item in provenance
               for binding in item.projected_out_bindings}
    provenance_check_bound = sum(len(item.projected_out_bindings) for item in provenance)
    work = replace(work, registered_fact_check_bound=work.registered_fact_check_bound
        + provenance_check_bound)
    retired = frozenset()
    if ordinal_roles is not None and removed:
        variants = tuple(state for state in (member.input_fit, prior_fit, initial_fit, local, projected,
            None if propagation is None else propagation.output_fit,
            None if stock_band_completion is None or stock_band_completion.propagation.output_fit is None
                else stock_band_completion.propagation.input_fit,
            fit) if state is not None)
        raw_edges = {edge.observation_id: edge for edge in phase_input.observations}
        transition_guard = PHOTO_BOUNDARY_MEASUREMENT_SPEC.local_window_px(scales.width_axis_px_per_mm.maximum) // 2
        refuted_removed_faces, spent = ordinal_roles.refute_removed_faces(variants, removed, raw_edges,
            first_scene=(texture_partition.connected_optical.first_strip_scene
                         if texture_partition is not None and texture_partition.signed_strip_order is not None
                         and ordinal_roles == texture_partition.roles and material_qualification_bands is None else None),
            transition_guard_px=transition_guard, work_limit=max(0, available_work_units-current_work_units()))
        work = replace(work, native_removed_face_work_units=spent)
        retired = frozenset((fact.role_index, fact.observation_id) for fact in refuted_removed_faces)
    restored = frozenset((role, identity) for role, identity in restored_native_roles
                         if fit.role_bindings[role] is not None and fit.role_bindings[role].observation_id == identity)
    cleared = retired | restored
    counterevidence_roles = tuple(sorted({role for role, _ in removed - cleared}))
    # Both neighbouring walls can supply a missing interior. Any
    # displacement must first have its own independent refutation.
    if (not gaps and propagation is not None and stock_band_completion is None and not work.stock_band_completion_work_units
            and texture_partition is not None and texture_partition.signed_strip_order is not None
            and removed == retired and any(b is None for b in fit.role_bindings)
            and direct_role_input_preparation is not None
            and local_partition == texture_partition.roles and material_qualification_bands is None):
        bands = phase_input.separator_bands
        roles = len(fit.role_bindings)
        count = len(phase_input.observations)
        cost = strip_plan_cost(fit, texture_partition, bands)
        spare = _pre_cross_work_reserve(fit, phase_input)
        extra_bytes = partition_bytes + 16384 + 2048*roles + 1024*(count+len(bands))
        if (current_work_units()+cost+spare <= available_work_units and (maximum_photo_support_temporary_bytes is None
                or work.peak_temporary_bytes+extra_bytes <= maximum_photo_support_temporary_bytes)):
            work = replace(work, stock_band_completion_work_units=cost, peak_temporary_bytes=max(
                work.peak_temporary_bytes, extra_bytes))
            first_end = next((c for c in refuted_removed_faces if isinstance(c, RetiredSceneEnd)), None)
            plan = strip_recovery_plan(fit, texture_partition, bands, retired, first_end=first_end)
            nested_end = None if plan or (retired and first_end is None) else nested_end_site(
                fit, texture_partition, bands, retired_first=first_end is not None)
            if nested_end is not None:
                plan = strip_recovery_plan(fit, texture_partition, bands, retired, nested_end=nested_end,
                                           first_end=first_end)
            extra, refit_bound = strip_recovery_cost(fit, count, len(bands), registered_fact_bound, traces)
            if plan and current_work_units()+extra+spare+pending_group_work() <= available_work_units:
                keys, recovered = plan
                work = replace(work, stock_band_completion_work_units=cost+extra)
                completed = recover_strip_faces(fit, recovered, phase_input, direct_role_input_preparation,
                                                local_partition, local_guard)
                if completed is not None:
                    stock_band_completion, updated = _refit_stock_faces(lane, scope, phase_input, propagation,
                        completed, recovered, keys, direct_role_input_preparation, coverage_preparation,
                        refit_bound+pending_group_work(), nested_end=nested_end,
                        first_band_id=None if first_end is None else first_end.band_id)
                    if updated is not None:
                        fit, phase, analysis = updated
                        ordinals = tuple(fact.relation_ordinal for fact in analysis.adjacency_facts)
    source, width = calibrate_source_frame_width(source, phase, phase_input.observations, phase_input.separator_bands,
        maximum_temporary_bytes=maximum_photo_support_temporary_bytes,
        maximum_work_units=max(0, available_work_units - current_work_units()))
    chain_bytes, chain_visits = _source_width_evidence_costs(width)
    if chain_visits:
        work = replace(work, registered_fact_check_bound=work.registered_fact_check_bound + chain_visits)
    if _source_width_work_bound_exceeded(width):
        gaps.append(PhaseMemberOutputGap.WORK_BOUND_EXCEEDED)
        detail = width.reason
        return result()
    # The first calibration cannot use any role that it is about to supply.
    # A raster-wide partition has an independent physical ordinal for each slot.
    raster = None if texture_partition is None else texture_partition.connected_optical.raster_texture
    if (not gaps and pair is None and propagation is not None and stock_band_completion is None and raster is not None
            and raster.scene_parents and local_partition is not None and width.matches_placement(fit)
            and width.basis == SourceFrameWidthAuthorityBasis.INDEPENDENT_COMPLETE_FRAMES
            and not any(fit.role_bindings[role] is not None and fit.role_bindings[role].observation_id == identity
                        for role, identity in removed)
            and fit.template.direction == texture_partition.roles.direction
            and fit.template.count == len(raster.ends.photo_limits)
            and any(a is None and b is None for a, b in zip(fit.role_bindings[::2], fit.role_bindings[1::2]))):
        roles = len(fit.role_bindings)
        bound = candidate_projection_work_bound(fit, len(phase_input.observations), len(phase_input.separator_bands))
        group_bound = pending_group_work()
        charge = _width_refit_charge(fit, len(phase_input.observations), len(phase_input.separator_bands),
                                     local_partition, registered_fact_bound)
        storage = partition_bytes + 16384 + 4096 * roles + 1024 * (
            len(phase_input.observations) + len(phase_input.separator_bands))
        reserve = _pre_cross_work_reserve(fit, phase_input)
        room = (None if maximum_photo_support_temporary_bytes is None else
                maximum_photo_support_temporary_bytes - chain_bytes - storage - work.peak_temporary_bytes)
        if (current_work_units() + charge + group_bound + reserve < available_work_units
                and (room is None or room >= 0)):
            calls = CandidateProjectionWork()
            candidate, step = _complete_member_roles(lane, scope, fit, phase_input, propagation.projection,
                width, removed, intrinsic=intrinsic, local_partition=local_partition, local_guard=local_guard,
                direct_preparation=direct_role_input_preparation, coverage_preparation=coverage_preparation,
                calls=calls, projection_bound=bound + group_bound)
            if direct_role_input_preparation is None:
                local_group_work += candidate.raw_group_resolution_work_bound + calls.raw_group_resolution_work_bound
            work = replace(work, width_completion_work_units=charge, peak_temporary_bytes=max(
                work.peak_temporary_bytes, storage + max(candidate.width_interval_peak_temporary_bytes,
                    candidate.raw_group_peak_temporary_bytes, calls.raw_group_peak_temporary_bytes)))
            if step is not None:
                output = step.propagation.output_fit
                updated = _attach_selected_candidate_authorities(
                    _conditional_phase(lane, scope, output, step.propagation.projection),
                    phase_input, directly_observed_ordinals=(), direct_role_input_preparation=direct_role_input_preparation,
                    adjacency_coverage_preparation=coverage_preparation)
                # Re-measure from the physical prior, not the first narrowed W.
                initial = SourceScanGeometry.create(lane.source_scan_geometry.frame_spec, scale_authority=scales)
                updated_source, updated_width = calibrate_source_frame_width(initial, updated, phase_input.observations,
                    phase_input.separator_bands, maximum_temporary_bytes=room,
                    maximum_work_units=max(0, available_work_units - current_work_units() - reserve))
                extra_bytes, extra_visits = _source_width_evidence_costs(updated_width)
                kept = _own_width_preserved(width, updated_width, output)
                work = replace(work, width_evaluation_count=2,
                    width_completion_work_units=charge + extra_visits,
                    peak_temporary_bytes=work.peak_temporary_bytes + (chain_bytes if kept else extra_bytes))
                if kept:
                    width_completion = step
                    chain_bytes += extra_bytes
                    phase, fit, source, width = updated, output, updated_source, updated_width
                    analysis = derive_adjacency_relations(fit, phase.adjacency_continuity_observations)
                    ordinals = tuple(fact.relation_ordinal for fact in analysis.adjacency_facts)
    tail_scan = isinstance(strip_scan(transverse_partition), TailScanProtection)
    if (not gaps and stock_band_completion is None and width_completion is None
            and (isinstance(pair, InteriorMaterialHoldout)
                 or pair is None and (tail_scan or transverse_scan
                     or getattr(registered_partition, 'registered_scan', None) is not None
                     or texture_partition is not None and texture_partition.bracketed_size is not None))):
        roles = len(fit.role_bindings)
        charge = BracketedProtection.cost(roles)
        history = ()
        if getattr(registered_partition, 'registered_scan', None) is not None:
            history = BracketedProtection.history(member, initial_projection, local, snapshot, propagation, fit)
            charge += RegisteredEndWidth.history_cost(history)
        space = 16384 + 1024*roles + chain_bytes
        if (current_work_units() + charge <= available_work_units and (maximum_photo_support_temporary_bytes is None
                or space <= maximum_photo_support_temporary_bytes)):
            work = replace(work, bracketed_size_work_units=charge, peak_temporary_bytes=max(
                work.peak_temporary_bytes, space))
            plan = (RegisteredEndWidth.from_divider(registered_partition) if registered_partition is not None
                    else TailWidth.from_divider(transverse_partition) if tail_scan
                    else partition_protection(stock_partition))
            if isinstance(plan, RegisteredEndWidth) and not plan.contains_history(history):
                plan = None
            calibrated = None if plan is None else plan.calibrate(source, fit, width)
            if calibrated is not None:
                width_before_partition = width
                if isinstance(plan, RegisteredEndWidth):
                    raster = registered_partition.registered_scan
                elif not isinstance(plan, TailWidth):
                    bracketed = plan
                source, width = calibrated
                chain_bytes += width.evidence_retained_byte_bound
    phase_input = replace(phase_input, global_lattice_evidence=replace(
        phase_input.global_lattice_evidence,
        frame_width_observation_ids=(width.observation_ids
            if width.basis == SourceFrameWidthAuthorityBasis.INDEPENDENT_COMPLETE_FRAMES else ()),
    ))
    nested = None if stock_band_completion is None else stock_band_completion.nested_end
    assessed = _apply_final_lattice_contract(phase, phase_input,
        directly_observed_ordinals=ordinals, source_frame_width_authority=width,
        nested_end=nested,
        direct_role_input_preparation=direct_role_input_preparation,
        adjacency_coverage_preparation=coverage_preparation,
        prior_projected_counterevidence_role_indices=counterevidence_roles,
        resolved_projected_role_evidence=tuple(sorted(cleared)))
    fit = assessed.best
    admission = assess_phase_member_admission(member.input_fit, fit,
        holder_span_px=scope.holder_span_px, source_domain=scope.source_domain)
    if not admission.current_holder_admitted:
        gaps.append(PhaseMemberOutputGap.HOLDER_ADMISSION_UNAVAILABLE)
    if admission.current_source_domain_admitted is False:
        gaps.append(PhaseMemberOutputGap.SOURCE_DOMAIN_UNAVAILABLE)
    lattice = assessed.global_lattice_authority
    if (lattice is not None and lattice.state == EvidenceState.SUPPORTED
            and not global_lattice_authority_matches_fit(lattice, fit)):
        gaps.append(PhaseMemberOutputGap.LATTICE_IDENTITY_UNQUALIFIED)
    adjacency = assess_phase_candidate_adjacency(fit, phase_input.observations,
        phase_input.separator_bands, phase_input.sequence_measurement_sets,
        phase_input.overlap_edge_pair_observations,
        source_domain=phase_input.source_domain,
        outer_material_boundaries=phase_input.outer_material_boundaries,
        direct_role_input_preparation=direct_role_input_preparation,
        adjacency_coverage_preparation=coverage_preparation,
        nested_end=nested,
        authorized_source_frame_width_px=(width.width_px
            if width.state == EvidenceState.SUPPORTED and width.matches_placement(fit) else None))
    work = replace(work, phase_authority_check_bound=4 + int(propagation is not None),
                   width_evaluation_count=max(1, work.width_evaluation_count))
    work = replace(work, registered_fact_check_bound=(4 + int(propagation is not None)) * registered_fact_bound
                   + chain_visits + provenance_check_bound)
    work = replace(work, adjacency_relation_check_count=adjacency.adjacency_check_count + relation_checks,
                   adjacency_trace_check_count=adjacency.coverage_trace_check_count)
    failure = conditional_phase_geometry_failure(assessed)
    if unprojected and (assessed.direct_role_binding_authority is None
            or assessed.direct_role_binding_authority.state != EvidenceState.SUPPORTED):
        gaps.append(PhaseMemberOutputGap.PROJECTION_NOT_EVALUATED)
    if failure is not None:
        gaps.append(PhaseMemberOutputGap.PHASE_GEOMETRY_UNAVAILABLE)
        detail = failure[1]
    if adjacency.state != EvidenceState.SUPPORTED:
        gaps.append(PhaseMemberOutputGap.NATIVE_ADJACENCY_CONTRADICTED
                    if adjacency.state == EvidenceState.CONTRADICTED
                    else PhaseMemberOutputGap.PHASE_GEOMETRY_UNAVAILABLE)
    if width.state == EvidenceState.CONTRADICTED:
        gaps.append(PhaseMemberOutputGap.SOURCE_WIDTH_CONFLICT)
    pending_work = 0 if coverage_preparation is None else (
        1 + coverage_preparation.lookup_count + coverage_preparation.preparation_count)
    if direct_role_input_preparation is not None:
        pending_work += (direct_role_input_preparation.lookup_count - native_before[0]
            + direct_role_input_preparation.preparation_count - native_before[1])
    if ordinal_roles is not None or terminal_protections:
        variants = (member.input_fit, *(state for state in (prior_fit, initial_fit, local, projected,
            None if propagation is None else propagation.output_fit,
            None if stock_band_completion is None or stock_band_completion.propagation.output_fit is None
                else stock_band_completion.propagation.input_fit,
            None if width_completion is None else width_completion.propagation.input_fit,
            None if width_completion is None else width_completion.propagation.output_fit,
            fit) if state is not None))
        compartment_role_conflicts, spent = check_compartment_roles(variants, phase_input.observations,
            scales.width_axis_px_per_mm.maximum, max(0, available_work_units-current_work_units()-pending_work))
        work = replace(work, native_compartment_check_work_units=spent)
        if compartment_role_conflicts:
            gaps.append(PhaseMemberOutputGap.NATIVE_COMPARTMENT_ROLE_CONTRADICTED)
            return result()
    if current_work_units() + pending_work + 2 * len(fit.role_bindings) > available_work_units:
        gaps.append(PhaseMemberOutputGap.WORK_BOUND_EXCEEDED)
        detail = "native/Grid input scan work bound exceeded"
        return result()
    work = replace(work, native_grid_input_scan_bound=2 * len(fit.role_bindings))
    ordinals = native_grid_relation_ordinals(fit)
    if ordinals:
        compartment_grid_bounds = () if compartment is None else compartment.grid_role_bounds(fit)
        terminal_width = None
        field = strip_scan(transverse_partition)
        if isinstance(field, ClosingFieldProtection) and compartment is None and end_partition is None:
            checks = 512+128*len(fit.role_bindings)
            if current_work_units()+pending_work+checks > available_work_units:
                gaps.append(PhaseMemberOutputGap.WORK_BOUND_EXCEEDED)
                detail = "continued wall Grid input work bound exceeded"
                return result()
            work = replace(work, native_grid_input_scan_bound=work.native_grid_input_scan_bound+checks)
            compartment_grid_bounds = field.grid_bounds(fit)
        if end_partition is not None:
            checks = 256 + 64 * len(fit.role_bindings)
            if current_work_units() + pending_work + checks > available_work_units:
                gaps.append(PhaseMemberOutputGap.WORK_BOUND_EXCEEDED)
                detail = "terminal compartment Grid input work bound exceeded"
                return result()
            work = replace(work, native_grid_input_scan_bound=work.native_grid_input_scan_bound + checks)
            compartment_grid_bounds, terminal_width = end_partition.terminal_grid_inputs(fit)
        stock_context = None
        if any(f.photo_contact is not None for f in getattr(ordinal_roles, "stock_end_faces", ())):
            from .native_stock_photo_contact import grid_contact_scan_bound
            checks = grid_contact_scan_bound(fit, phase_input, variants, ordinal_roles.stock_end_faces)
            if current_work_units() + pending_work + checks > available_work_units:
                gaps.append(PhaseMemberOutputGap.WORK_BOUND_EXCEEDED)
                detail = "terminal contact Grid input work bound exceeded"
                return result()
            work = replace(work, native_grid_input_scan_bound=work.native_grid_input_scan_bound + checks)
            stock_context = phase_input, variants
        projection_bound = native_grid_work_bound(len(fit.role_bindings), len(compartment_grid_bounds))
        if (current_work_units() + pending_work
                + projection_bound + len(ordinals) * 3 > available_work_units):
            gaps.append(PhaseMemberOutputGap.WORK_BOUND_EXCEEDED)
            detail = "native/Grid association projection work bound exceeded"
            return result()
        native_grid = assess_native_grid_association(assessed, width, compartment_bounds=compartment_grid_bounds,
                                                     terminal_width=terminal_width, stock_context=stock_context)
        applied_compartment_count = len(native_grid.native_compartment_bounds)
        work = replace(work, native_grid_relation_check_count=len(ordinals),
            native_grid_projection_work_bound=native_grid_member_work_bound(assessed, width, native_grid),
            native_grid_lp_solve_count=native_grid.lp_solve_count,
            peak_temporary_bytes=max(work.peak_temporary_bytes,
                native_grid_bytes_bound(len(fit.role_bindings), applied_compartment_count)))
        if native_grid.state != EvidenceState.SUPPORTED:
            gaps.append(PhaseMemberOutputGap.NATIVE_GRID_ASSOCIATION_CONTRADICTED
                if native_grid.state == EvidenceState.CONTRADICTED else
                PhaseMemberOutputGap.NATIVE_GRID_ASSOCIATION_UNAVAILABLE)
    if lane.base_cross_registration is None:
        gaps.append(PhaseMemberOutputGap.CROSS_CONTEXT_UNAVAILABLE)
        return result()
    work = replace(work, cross_context_count=1)
    before = (0, 0) if coarse_geometry_preparation is None else (
        coarse_geometry_preparation.lookup_count, coarse_geometry_preparation.preparation_count)
    context_work = CrossContextWork()
    try:
        context = prepare_template_cross_context(lane, lane.base_cross_registration,
            template=fit.template, phase=assessed, source_geometry=source,
            source_frame_width_authority=width, sequence_fits=(fit,),
            coarse_geometry_preparation=coarse_geometry_preparation,
            source_extent=None if lane.phase_input.source_domain is None else lane.phase_input.source_domain.source_extent,
            photo_support_maximum_temporary_bytes=(None if maximum_photo_support_temporary_bytes is None
                else max(0, maximum_photo_support_temporary_bytes-chain_bytes)),
            photo_support_maximum_work_units=max(0,available_work_units
                -current_work_units()-3*MAX_CROSS_PAIRS),
            context_work=context_work, photo_support_preparation=photo_support_preparation,
            local_cross_refinement_cache=local_cross_refinement_cache,
            phase_member_key=(scope.scope_id, member.record_ordinal))
    except CrossProjectionWorkBoundError as error:
        gaps.append(PhaseMemberOutputGap.WORK_BOUND_EXCEEDED)
        detail = str(error)
    except ValueError as error:
        gaps.append(PhaseMemberOutputGap.CROSS_CONTEXT_UNAVAILABLE)
        detail = str(error)
    finally:
        work = replace(work,cross_native_position_work_bound=context_work.work_units,
            cross_local_anchor_preflight_binding_count=context_work.projection_preflight_binding_count,
            cross_photo_support_role_check_bound=context_work.photo_support_role_check_bound,
            cross_local_fit_count=context_work.fit_attempt_count,
            cross_local_event_count=context_work.event_count,
            cross_local_scope_count=context_work.scope_count,
            cross_local_trace_count=context_work.trace_count)
        if coarse_geometry_preparation is not None:
            work = replace(work,
                coarse_geometry_lookup_count=coarse_geometry_preparation.lookup_count - before[0],
                coarse_geometry_preparation_count=coarse_geometry_preparation.preparation_count - before[1])
    if context is None:
        return result()
    member_cross_context = PhaseMemberCrossContext.from_context(context,
        retain_guarded_enclosing=guarded is not None and guarded.source_protection is not None)
    cross = context.competition
    local_work = context.registration.work_receipt
    base_work = lane.base_cross_registration.work_receipt
    projection_work = (local_work.native_position_projection_work_bound
                       - base_work.native_position_projection_work_bound)
    if projection_work < 0:
        raise ValueError('member Cross projection work lost its shared base')
    if projection_work != work.cross_native_position_work_bound:
        raise ValueError('member Cross projection work lost its completed local recorder')
    photo = local_work.photo_domain_support_work
    work = replace(work,cross_photo_support_work_units=0 if photo is None else photo.completed_work_unit_bound,
        cross_photo_support_retained_bytes=local_work.photo_domain_support_retained_bytes,
        cross_photo_support_peak_temporary_bytes=local_work.photo_domain_support_peak_temporary_bytes,
        peak_temporary_bytes=max(work.peak_temporary_bytes,local_work.photo_domain_support_peak_temporary_bytes))
    work = replace(work, cross_evaluated_fit_count=cross.receipt.evaluated_fit_count,
    )
    use_raster = False
    bracketed_intervals = ()
    strip = strip_scan(texture_partition or transverse_partition)
    lengths = ()
    local_coordinates = ()
    closing_check = (isinstance(strip, ClosingFieldProtection)
                     and set(gaps) == {PhaseMemberOutputGap.PHASE_GEOMETRY_UNAVAILABLE})
    if (strip is not None and (not gaps or closing_check) and pair is None and bracketed is None and whole_photo_coverage is None
            and width_completion is None and (cross.status == CrossFitStatus.UNRESOLVED
                or (is_enclosing_strip(strip) or isinstance(strip, InteriorFieldProtection))
                and cross.status == CrossFitStatus.RESOLVED)):
        history = strip_history(member, initial_projection, local, snapshot, propagation, stock_band_completion, fit)
        charge = strip_work(history, member_cross_context, strip)
        extra_bytes = 65536+32768*fit.template.count
        if (current_work_units()+charge <= available_work_units and (maximum_photo_support_temporary_bytes is None
                or extra_bytes+chain_bytes <= maximum_photo_support_temporary_bytes)):
            work = replace(work, guarded_coverage_work_units=charge,
                           peak_temporary_bytes=max(work.peak_temporary_bytes, extra_bytes+chain_bytes))
            from .template_closing_field import closing_continuity

            if (strip_supports(strip, assessed, member_cross_context, width)
                    and (not isinstance(strip, ClosingFieldProtection)
                         or closing_check and closing_continuity(strip, assessed, adjacency))):
                lengths, local_coordinates = strip_history_protection(strip, history, refuted_removed_faces,
                    propagation, assessed, width, native_grid, member_cross_context)
                if closing_check and lengths:
                    # Only defer the single shared seam. A failed placement must
                    # still report its unresolved sign, including on early returns.
                    closing_pending = True
                    gaps.clear()
    if bracketed is not None:
        direct = assessed.direct_role_binding_authority
        if (not gaps and direct is not None and direct.state == EvidenceState.SUPPORTED
                and not direct.aperture_domain_required_role_indices and whole_photo_coverage is None
                and bracketed.supports(member_cross_context, width, fit)):
            history = bracketed.history(member, initial_projection, local, snapshot, propagation, fit)
            charge = bracketed.terminal_cost(history)
            if current_work_units() + charge <= available_work_units:
                work = replace(work, guarded_coverage_work_units=charge)
                bracketed_intervals = bracketed.member_intervals(history, pair)
            else:
                gaps.append(PhaseMemberOutputGap.WORK_BOUND_EXCEEDED)
        if not bracketed_intervals:
            gaps.append(PhaseMemberOutputGap.CROSS_UNRESOLVED)
            return result()
    elif not lengths and (cross.status != CrossFitStatus.RESOLVED or cross.best is None):
        if (not gaps and native_frame_preparation is not None
                and native_frame_preparation.parent is not None
                and maximum_photo_support_temporary_bytes is not None):
            tail = (0 if coverage_preparation is None else
                1 + coverage_preparation.lookup_count + coverage_preparation.preparation_count)
            if direct_role_input_preparation is not None:
                tail += (direct_role_input_preparation.lookup_count - native_before[0]
                    + direct_role_input_preparation.preparation_count - native_before[1])
            tail += (0 if adjacency is None and native_grid is None else
                1 + (0 if adjacency is None else len(adjacency.registered_role_associations))
                + (0 if native_grid is None else len(native_grid.facts)))
            native_output = native_frame_preparation.build(scope.scope_id, member.record_ordinal,
                phase=assessed, width=width, global_context=context,
                available_work_units=max(0, available_work_units-current_work_units()-tail),
                maximum_temporary_bytes=maximum_photo_support_temporary_bytes)
            work = replace(work, native_frame_output_work_units=native_output.work.work_units,
                peak_temporary_bytes=max(work.peak_temporary_bytes, native_output.work.peak_temporary_bytes))
            if native_output.state == EvidenceState.SUPPORTED:
                return result()
        use_raster = (not gaps and raster is not None and raster.scene_parents and domain is not None
                      and (registered_partition is not None or _raster_stock(texture_partition) is not None)
                      and _raster_member_eligible(member_cross_context, assessed, width, native_output))
        if not use_raster:
            gaps.append(PhaseMemberOutputGap.CROSS_UNRESOLVED)
            return result()
    if pair is not None and not use_raster and not (isinstance(pair, InteriorMaterialHoldout) and bracketed_intervals):
        gaps.append(PhaseMemberOutputGap.OUTPUT_UNAVAILABLE)
        return result()
    direct = assessed.direct_role_binding_authority
    partial = () if direct is None else direct.aperture_domain_required_role_indices
    own_scene_faces = ()
    scene_domain = False
    if partial and whole_photo_coverage is not None and scene_apertures:
        face_checks = 128 * len(partial) * len(scene_apertures)
        if current_work_units() + face_checks <= available_work_units:
            work = replace(work, guarded_coverage_work_units=face_checks)
            own_scene_faces = tuple(face for role in partial for face in scene_apertures
                                    if fit.role_bindings[role].observation_id == face.edge_id)
            scene_checks = 512 * sum(len(face.rays) for face in own_scene_faces)
            if current_work_units() + scene_checks <= available_work_units:
                work = replace(work, guarded_coverage_work_units=face_checks + scene_checks)
                scene_domain = guarded_scene_aperture_supports(fit, direct, own_scene_faces)
    use_guarded_coverage = (not gaps and not use_raster and whole_photo_coverage is not None
        and not member_cross_context.local_refinements_closed
        and member_cross_context.membership_projection_complete and member_cross_context.membership_state == MembershipState.COMPLETE
        and all(state == MembershipState.COMPLETE for state in member_cross_context.membership_scope_states)
        and context.source_scan_geometry == context.initial_source_scan_geometry
        and cross.best.boundary_use == OutputBoundaryUse.APERTURE_PAIR
        and not cross.aperture_aspect_ratio_authority.blocks_cross_resolution
        and direct is not None and (not partial or scene_domain))
    measured_intervals = bracketed_intervals
    if lengths:
        whole_photo_coverage = strip
        use_guarded_coverage = True
    if bracketed_intervals:
        whole_photo_coverage = bracketed
        use_guarded_coverage = True
    if (not gaps and not use_raster and whole_photo_coverage is None and separated_partition is not None
            and stock_band_completion is None and width_completion is None
            and direct is not None and not partial and not member_cross_context.local_refinements_closed):
        scan = separated_partition.separated_protection
        if scan is not None:
            charge = scan.check_cost(member_cross_context)
            if current_work_units() + charge <= available_work_units:
                work = replace(work, guarded_coverage_work_units=work.guarded_coverage_work_units+charge)
                if scan.supports(member_cross_context):
                    measured_intervals = scan.with_original_models(scope, member, initial_projection, local,
                                                                   snapshot, propagation, fit)
                    if measured_intervals:
                        whole_photo_coverage = scan
                        use_guarded_coverage = True
    terminal = None
    if (not gaps and not use_guarded_coverage and guarded is not None and guarded.terminal_exterior is not None
            and propagation is None and stock_band_completion is None and not removed
            and direct is not None and not partial and not member_cross_context.local_refinements_closed):
        charge, space = terminal_cross_cost(guarded, member_cross_context)
        if (current_work_units() + charge <= available_work_units and (maximum_photo_support_temporary_bytes is None
                or space <= maximum_photo_support_temporary_bytes)):
            work = replace(work, guarded_coverage_work_units=work.guarded_coverage_work_units + charge,
                           peak_temporary_bytes=max(work.peak_temporary_bytes, space))
            terminal = terminal_cross_protection(guarded, member_cross_context, fit)
            if terminal is not None and not terminal.preserves_anchors(member.input_fit, initial_fit, local):
                terminal = None
            if terminal is not None:
                member_cross_context = replace(member_cross_context, terminal_protection=terminal)
    if not use_raster and not lengths and (not member_cross_context.membership_projection_complete
            or not member_cross_context.local_refinements_closed and not use_guarded_coverage and terminal is None):
        gaps.append(PhaseMemberOutputGap.CROSS_MEMBERSHIP_INCOMPLETE)
    if partial and not lengths and not (scene_domain and use_guarded_coverage):
        domain = assess_direct_role_aperture_domain_authority(fit, cross.best, direct)
        if domain.state != EvidenceState.SUPPORTED:
            gaps.append(PhaseMemberOutputGap.APERTURE_DOMAIN_UNAVAILABLE)
    # Keep both holder failures. The independent scan proof can only
    # authorize the complete visible end, never the latent Grid coordinate.
    if (gaps and set(gaps) == {PhaseMemberOutputGap.HOLDER_ADMISSION_UNAVAILABLE}
            and not use_raster and not use_guarded_coverage and terminal is None
            and not partial and width_completion is None and stock_band_completion is None
            and not work.guarded_coverage_work_units):
        scan = getattr(getattr(lane, 'native_divider_ordinals', None), 'short_end_domain', None)
        if scan is not None:
            history = BracketedProtection.history(member, initial_projection, local, snapshot, propagation, fit)
            charge = history_cost(history)
            if current_work_units()+charge <= available_work_units:
                work = replace(work, guarded_coverage_work_units=charge)
                candidate = ShortEndProtection.build(scan, admission, history)
                if candidate is not None and candidate.supports(admission, assessed, width, member_cross_context):
                    short_plan = candidate
    if gaps and short_plan is None:
        # The member keeps its own W/H/Cross facts. A failed prerequisite
        # cannot acquire output qualification through downstream geometry.
        # This is not physical exclusion from the complete common set.
        gaps.append(PhaseMemberOutputGap.OUTPUT_PREREQUISITE_UNAVAILABLE)
        return result()
    lattice = assessed.global_lattice_authority
    if lattice is not None and (lattice.state != EvidenceState.SUPPORTED
            or not global_lattice_authority_matches_fit(lattice, fit)):
        lattice = None
    work = replace(work, composition_count=1)
    try:
        placement = compose_format_placement(lane_id=lane.lane.domain.lane_id,
            frame_spec=source.frame_spec, source_scan_geometry=member_cross_context.output_source_geometry,
            sequence_fit=fit, global_lattice_authority=lattice, cross_fit=cross.best,
            width_axis=lane.width_axis, height_axis=lane.height_axis,
            width_authority_px=lane.width_authority_px, height_authority_px=lane.height_authority_px,
            template=fit.template,
            terminal_stock_protections=(() if scope.source_domain is None else scope.source_domain.terminal_stock_protections),
            placement_id=run_local_id("phase-member-output", scope.scope_id, member.record_ordinal))
        if placement.enclosing_support_aperture_authority.state == EvidenceState.CONTRADICTED:
            gaps.append(PhaseMemberOutputGap.ENCLOSING_APERTURE_CONFLICT)
        measured_cells = measured_limits if use_raster and propagation is not None else ()
        source_extent = None if phase_input.source_domain is None else phase_input.source_domain.source_extent
        # Only share raw placement math. Each member constructs its own
        # placement and rechecks the scanner plan, all budgets and Gate.
        reuse = (geometry_memo is not None and compartment is None and end_partition is None
                 and (short_plan is not None or use_raster or use_guarded_coverage and isinstance(whole_photo_coverage, FullScanProtection)))
        outputs, charge = (geometry_memo.lookup(placement, measured_cells, available_work_units-current_work_units())
                           if reuse else ((), 0))
        work = replace(work, projection_comparison_units=charge)
        if outputs:
            work = replace(work, reused_projection_count=1, output_evaluation_count=len(outputs))
        else:
            work = replace(work, projection_count=1)
            projection = project_format_placement(placement, measured_cells=measured_cells)
            work = replace(work, projection_extreme_count=projection.extreme_evaluation_count)
            raw_edges = ({} if compartment is None else
                         {edge.observation_id: edge for edge in phase_input.observations})
            end_limits = {}
            if use_guarded_coverage and end_partition is not None and end_partition.terminal_aperture_ready:
                checks = (2048 + 128 * len(variants) + 64 * len(end_partition.roles.raw_position_records)
                          + 32 * len(phase_input.observations))
                if current_work_units() + checks <= available_work_units:
                    work = replace(work, guarded_coverage_work_units=work.guarded_coverage_work_units + checks)
                    raw_edges = {edge.observation_id: edge for edge in phase_input.observations}
                    end_limits = {i: end_partition.terminal_output_limits(variants, raw_edges, i)
                                  for i in (1, placement.output_slot_count)}
            native = []
            for ordinal in range(1, placement.output_slot_count + 1):
                work = replace(work, output_evaluation_count=work.output_evaluation_count + 1)
                limits = end_limits.get(ordinal) if compartment is None else compartment.output_limits(
                    lane_id=placement.lane_id, fit=fit, source_extent=source_extent, direct=assessed.direct_role_binding_authority,
                    edges=raw_edges, lane_ordinal=ordinal)
                native.append(_output_footprint_from_template_placement(placement, projection,
                    measured_opposite=registered_opposite_support(texture_partition, measured_cells, ordinal),
                    lane=lane.lane, lane_ordinal=ordinal, layout=lane.layout, native_compartment_limits=limits))
            outputs = tuple(native)
        if use_raster:
            # All visible transverse positions remain possible. Keep the raw
            # footprints separately, including their original saturations.
            ends = raster.ends
            stock_input = scanner_stock_axis_input(outputs, ends.photo_limits, placement.width_axis,
                                                  shared_contacts=ends.shared_contacts)
            _, temporary = raster_axis_coverage_bounds(placement, scanner_stock=stock_input)
            visits = _raster_member_work(placement, stock_input) + _scan_mapping_work(raster)
            temporary += 8192 * len(outputs)
            if (current_work_units() + visits > available_work_units or maximum_photo_support_temporary_bytes is not None
                    and temporary > maximum_photo_support_temporary_bytes - chain_bytes):
                gaps.append(PhaseMemberOutputGap.WORK_BOUND_EXCEEDED)
            else:
                work = replace(work, guarded_coverage_work_units=visits,
                               peak_temporary_bytes=max(work.peak_temporary_bytes, temporary))
                if _stock_member_mapping(registered_partition or texture_partition, placement, stock_input, source_extent):
                    plan = plan_scanner_stock_axis_coverage(placement, assessed, source_extent, stock_input)
                    if plan is not None and (pair is None or pair.accepts_output(assessed, width, plan)):
                        lines = tuple(raster_projection_lines(frame) for frame in placement.frames)
                        raster_protection = PhaseMemberRasterProtection(outputs, plan, lines, raster.scene_parents,
                                                                        native_output)
                        protected = raster_protection.projected
                        native_output = None
                        outputs = protected
            if raster_protection is None:
                gaps.append(PhaseMemberOutputGap.CROSS_UNRESOLVED)
                placement, outputs = None, ()
        budgets = tuple(template_direct_use_budget_assessment(placement, output) for output in outputs)
        work = replace(work, budget_evaluation_count=len(budgets))
        if use_guarded_coverage or terminal is not None:
            visits, temporary = _guarded_window_cost(outputs, strip if lengths else None)
            if (current_work_units() + visits <= available_work_units and (maximum_photo_support_temporary_bytes is None
                    or temporary <= maximum_photo_support_temporary_bytes)):
                if lengths:
                    transverse = (projected_transverse(strip, member_cross_context)
                                  if isinstance(strip, ProjectedScanProtection) else None)
                    physical = tuple((x, transverse) for x in lengths) if transverse else ()
                    alternate = alternative_obligations(strip, placement, outputs, member_cross_context,
                                                        intervals=physical)
                    enclosing = enclosing_obligations(strip, placement, outputs)
                    distant = distant_cross_extrapolations(strip, member_cross_context, alternate)
                    protected = StripMemberProtection(strip, lengths, alternate, enclosing, local_coordinates, transverse,
                                                      distant)
                    measured_intervals = protected.intervals
                    measured_placement, resized = measured_strip_windows(strip, placement, outputs,
                                                                        context=member_cross_context,
                                                                        intervals=measured_intervals)
                    included = (covered_strip_rows(strip, measured_placement, resized, measured_intervals)
                                if all(item.matches_placement(measured_placement)
                                       for item in local_coordinates) else ())
                else:
                    included = (terminal.cover(placement, outputs) if terminal is not None else
                                _cover_measured_intervals(placement, outputs, measured_intervals or whole_photo_coverage.intervals))
                if (isinstance(whole_photo_coverage, FullScanProtection)
                        and not strip_prior_supported(whole_photo_coverage, placement, outputs, budgets, measured_intervals)):
                    included = ()
                work = replace(work, guarded_coverage_work_units=work.guarded_coverage_work_units + visits,
                               peak_temporary_bytes=max(work.peak_temporary_bytes, temporary))
            else:
                included = ()
            if included:
                original_optical_outputs = outputs
                if lengths:
                    placement = measured_placement
                    strip_protection = protected
                    if closing_pending:
                        detail = "gap sign remains unresolved, both photos retain the complete measured envelope"
                if isinstance(whole_photo_coverage, SeparatedProtection):
                    separated_protection = whole_photo_coverage
                if isinstance(whole_photo_coverage, (BracketedProtection, InteriorScanProtection, TransverseScanProtection)):
                    bracketed_protection = whole_photo_coverage
                guarded_optical_intervals = (terminal.intervals if terminal is not None else
                                             measured_intervals or whole_photo_coverage.intervals)
                guarded_scene_aperture_faces = own_scene_faces
                outputs = included
                budgets = tuple(template_direct_use_budget_assessment(placement, output) for output in included)
            else:
                gaps.append(PhaseMemberOutputGap.CROSS_MEMBERSHIP_INCOMPLETE)
        if any(item.state != EvidenceState.SUPPORTED for item in budgets):
            gaps.append(PhaseMemberOutputGap.OUTPUT_BUDGET_UNAVAILABLE)
        if (short_plan is not None and set(gaps) == {PhaseMemberOutputGap.HOLDER_ADMISSION_UNAVAILABLE}
                and short_plan.covers(outputs)):
            # The original admission receipt keeps both failed holder checks.
            gaps = [gap for gap in gaps if gap != PhaseMemberOutputGap.HOLDER_ADMISSION_UNAVAILABLE]
            short_end_protection = short_plan
    except ValueError as error:
        if use_raster:
            if raster_protection is not None:
                native_output = raster_protection.unavailable_native
            placement = raster_protection = None
            gaps.append(PhaseMemberOutputGap.CROSS_UNRESOLVED)
        outputs = budgets = ()
        gaps.append(PhaseMemberOutputGap.OUTPUT_UNAVAILABLE)
        detail = str(error)
    work = replace(work, peak_temporary_bytes=max(work.peak_temporary_bytes,
        4096 + len(fit.role_bindings) * 1024
        + work.cross_evaluated_fit_count * 1024 + work.output_evaluation_count * 4096))
    proof = result()
    if (geometry_memo is not None and proof.placement is not None and proof.work.projection_count
            and compartment is None and end_partition is None and not proof.gaps
            and (proof.raster_protection is not None or proof.separated_protection is not None
                 or proof.bracketed_protection is not None or proof.short_end_protection is not None)):
        original = (proof.output_footprints if proof.short_end_protection is not None else
                    proof.raster_protection.original_outputs if proof.raster_protection is not None
                    else proof.optical_original_outputs)
        if original:
            geometry_memo.retain(proof.placement, measured_cells, original)
    return proof


@dataclass(frozen=True)
class PhaseScopeOutputProof:
    scope_id: str
    output_slot_count: int
    source_size_proof: CommonSourceSizeProof
    common_outputs: tuple[CommonOutputFootprint, ...]
    common_failure: str | None
    work_units: int
    refuted_member_keys: tuple[tuple[str, int], ...] = ()
    state: EvidenceState = field(init=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "state", EvidenceState.SUPPORTED
            if self.common_outputs and self.common_failure is None else EvidenceState.UNAVAILABLE)
        if (not self.scope_id or type(self.output_slot_count) is not int or self.output_slot_count <= 0
                or any(key[0] != self.scope_id for key in self.source_size_proof.member_keys)
                or any(key[0] != self.scope_id for key in self.refuted_member_keys)
                or len(set(self.refuted_member_keys)) != len(self.refuted_member_keys)
                or set(self.refuted_member_keys).intersection(self.source_size_proof.member_keys)
                or type(self.work_units) is not int or self.work_units < self.source_size_proof.work_units
                or self.common_outputs and (len(self.common_outputs) != self.output_slot_count
                    or tuple(output.lane_ordinal for output in self.common_outputs)
                       != tuple(range(1, self.output_slot_count + 1))
                    or any(output.source_size_proof != (self.source_size_proof
                        if self.source_size_proof.state == EvidenceState.SUPPORTED else None)
                        for output in self.common_outputs)
                    or any(tuple(member.envelope.placement_id for member in output.members)
                           != self.source_size_proof.placement_ids for output in self.common_outputs))
                or self.common_outputs and self.common_failure is None
                    and any(not output.budget_supported or not output.source_authority_supported for output in self.common_outputs)):
            raise ValueError("phase scope common proof changed its named evidence or budget")


def raster_original_widths(members):
    if not any(member.raster_protection is not None for member in members):
        return ()
    return tuple(None if member.raster_protection is None
                 else member.source_frame_width_authority.native_complete_width_component for member in members)


def _raster_window_starts(members, size_proof, slots):
    if not any(member.raster_protection is not None for member in members):
        return (None,) * slots
    if (size_proof is None or size_proof.state != EvidenceState.SUPPORTED
            or size_proof.measured_compartment_height is None
            or any(member.raster_protection is None for member in members)):
        raise ValueError("raster windows need independent size and every original photo protection")
    placement = members[0].placement
    return common_raster_starts(tuple(member.raster_protection.coverage for member in members),
        size_proof.source_geometry.fixed_output_size, placement.width_axis,
        placement.sequence_fit.template.direction)


def measured_strip_heights(members):
    return tuple((scan if isinstance(scan, (InteriorFieldProtection, ClosingFieldProtection)) else
                  DirectFrameHeightObservation(scan.height_ids, scan.height))
                 if m.strip_protection is not None and isinstance(scan := m.strip_protection.scan,
                    (TaperedScanProtection, ProjectedScanProtection, InteriorFieldProtection, ClosingFieldProtection))
                 else None for m in members)


def _validate_named_common_windows(outputs, members, size_proof, slots):
    if size_proof is not None and not size_proof.placement_member_indices:
        if size_proof.original_field_widths != tuple(m.cross_context.output_source_geometry.width_state.extent_projection_px()
                for m in members if m.strip_protection is not None
                and isinstance(m.strip_protection.scan, ClosingFieldProtection)) and size_proof.state == EvidenceState.SUPPORTED:
            raise ValueError("closing field changed a member's original width")
        for index, member in enumerate(members):
            context = member.cross_context
            if context is None or context.terminal_protection is None:
                continue
            source = context.output_source_geometry
            if (size_proof.state == EvidenceState.SUPPORTED or size_proof.conditional_extents[index] is not None) and (
                    size_proof.conditional_extents[index] != (source.width_state.extent_projection_px(),
                                                             source.height_state.extent_projection_px())
                    or size_proof.measured_compartment_height != DirectFrameHeightObservation(
                        context.terminal_protection.height_observation_ids, context.terminal_protection.measured_height_px)):
                raise ValueError('phase size changed a member terminal height or its conditional state')
    if not outputs:
        return
    shared_size = size_proof if size_proof is not None and size_proof.state == EvidenceState.SUPPORTED else None
    if (len(outputs) != slots or any(member.state != EvidenceState.SUPPORTED for member in members)
            or any(output.source_size_proof != shared_size for output in outputs)
            or any(output.members != tuple(member.output_footprints[index] for member in members)
                   for index, output in enumerate(outputs))
            or shared_size is None and any(member.placement.source_scan_geometry
                != members[0].placement.source_scan_geometry for member in members)):
        raise ValueError("complete common window changed its full member or slot set")
    starts = _raster_window_starts(members, size_proof, slots)
    if any((None if output.compartment_window is None else output.compartment_window.long_start_px) != start
           for output, start in zip(outputs, starts, strict=True)):
        raise ValueError("common phase output changed the measured border position")


def _common_window_work(proofs):
    # Per-slot linear allowance includes both planning and checking the
    # original measured partition and all protected interval endpoints.
    return sum(1 + 128 * len(proofs) + points * max(1, points.bit_length())
        for points in (sum(len(proof.output_footprints[index].mandatory_source_footprint) for proof in proofs)
                       for index in range(proofs[0].placement.output_slot_count)))


def _common_member_windows(proofs, source_size_proof, available_work):
    if any(proof.state != EvidenceState.SUPPORTED for proof in proofs):
        return (), "one or more complete phase members lack independent output qualification", 0, False
    if not 1 < len(proofs) <= MAX_CROSS_PAIRS:
        return (), "common phase output requires a bounded complete plural member set", 0, len(proofs) > MAX_CROSS_PAIRS
    if any(proof.native_photo_output is not None for proof in proofs):
        return (), "factorized phase members need a complete native-leaf common size and window proof", 0, False
    work = _common_window_work(proofs)
    if work > available_work:
        return (), "complete phase common output work bound exceeded", 0, True
    try:
        starts = _raster_window_starts(proofs, source_size_proof, proofs[0].placement.output_slot_count)
        outputs = tuple(common_phase_output_footprint(tuple(proof.placement for proof in proofs),
            tuple(proof.output_footprints[ordinal] for proof in proofs),
            raster_start=starts[ordinal],
            source_size_proof=(source_size_proof if source_size_proof.state == EvidenceState.SUPPORTED else None))
            for ordinal in range(proofs[0].placement.output_slot_count))
        failure = ("the complete common fixed window does not satisfy every member's protection budget"
            if any(not output.budget_supported or not output.source_authority_supported for output in outputs) else None)
        return outputs, failure, work, False
    except ValueError as error:
        return (), str(error), work, False


def _common_window_storage_bound(proofs):
    if len(proofs) <= 1 or any(proof.state != EvidenceState.SUPPORTED for proof in proofs):
        return 0
    if any(proof.native_photo_output is not None for proof in proofs):
        return 0
    return sum(4096 + 1024 * len(proofs)
        + 128 * sum(len(proof.output_footprints[index].mandatory_source_footprint) for proof in proofs)
        for index in range(proofs[0].placement.output_slot_count))


@dataclass(frozen=True)
class CompletePhaseOutputProof:
    scopes: tuple[PhaseCompetitionScope, ...]
    members: tuple[PhaseMemberOutputProof, ...]
    common_outputs: tuple[CommonOutputFootprint, ...]
    common_failure: str | None
    work_units: int
    peak_temporary_bytes: int
    bound_exceeded: bool
    scope: str = "complete_recorded_phase_validation"
    common_work_units: int = 0
    source_size_proof: CommonSourceSizeProof | None = None
    scope_outputs: tuple[PhaseScopeOutputProof, ...] = ()
    guarded_enclosing: GuardedEnclosingPhaseOutput | None = None
    state: EvidenceState = field(init=False)
    common_member_keys: tuple[tuple[str, int], ...] = field(init=False)
    refuted_member_keys: tuple[tuple[str, int], ...] = field(init=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "state", EvidenceState.SUPPORTED
            if self.common_outputs and self.common_failure is None else EvidenceState.UNAVAILABLE)
        expected = tuple((scope.scope_id, member.record_ordinal)
                         for scope in self.scopes for member in scope.members)
        active = tuple(member for member in self.members if member.physical_refutation is None)
        active_keys = tuple((member.scope_id, member.record_ordinal) for member in active)
        refuted_keys = tuple((member.scope_id, member.record_ordinal) for member in self.members
                             if member.physical_refutation is not None)
        object.__setattr__(self, "common_member_keys", active_keys)
        object.__setattr__(self, "refuted_member_keys", refuted_keys)
        if (tuple((p.scope_id, p.record_ordinal) for p in self.members) != expected
                or type(self.bound_exceeded) is not bool
                or type(self.work_units) is not int or self.work_units < 0
                or type(self.common_work_units) is not int or not 0 <= self.common_work_units <= self.work_units
                or type(self.peak_temporary_bytes) is not int or self.peak_temporary_bytes < 0
                or self.scope != "complete_recorded_phase_validation"):
            raise ValueError("complete phase output omitted or changed a producer member")
        guarded = self.guarded_enclosing
        if guarded is not None:
            if (self.bound_exceeded or self.common_failure is not None or not active
                    or self.common_outputs != guarded.outputs or self.source_size_proof != guarded.source_size
                    or self.source_size_proof.member_keys != active_keys
                    or len(guarded.groups) != len(active)
                    or self.common_work_units < guarded.work_units
                    or any(member.gaps != (PhaseMemberOutputGap.CROSS_UNRESOLVED,)
                           or member.phase_assessment is None or member.cross_context is None
                           or tuple(leaf.placement.cross_fit for leaf in group.leaves)
                              != member.cross_context.competition.enclosing_output_members
                           or tuple(leaf.placement.cross_fit for leaf in group.vetoes)
                              != tuple(fit for _, fit in member.cross_context.competition.guarded_vetoes)
                           or any(leaf.placement.sequence_fit != member.phase_assessment.best
                                  or leaf.placement.source_scan_geometry != member.cross_context.source_scan_geometry
                                  or leaf.placement.global_lattice_authority != best_placement_lattice_authority(
                                      member.phase_assessment)
                                  for leaf in (*group.leaves, *group.vetoes))
                           for member, group in zip(active, guarded.groups, strict=True))):
                raise ValueError('guarded phase output omitted its complete original producer or enclosing supports')
        elif self.common_outputs and (self.bound_exceeded
                or not active or any(member.state != EvidenceState.SUPPORTED for member in active)):
            raise ValueError("common phase window lacks a qualified complete member set")
        if guarded is None and self.source_size_proof is not None and (self.source_size_proof.member_keys != active_keys
                or self.source_size_proof.placement_ids != tuple(None if member.placement is None
                    else member.placement.placement_id for member in active)):
            raise ValueError("common source size omitted a complete producer member")
        previous_photo_work = {}
        charged = self.common_work_units
        for proof, (producer_scope, producer) in zip(self.members,
                ((s, m) for s in self.scopes for m in s.members), strict=True):
            charged += _member_work_units(proof.work, len(producer.input_fit.role_bindings))
            initial = proof.initial_projection
            original = producer.projection
            if (proof.width_before_partition is not None and proof.source_frame_width_authority.basis
                    == SourceFrameWidthAuthorityBasis.MEASURED_REGISTERED_ENDS):
                history = BracketedProtection.history(producer, initial, proof.local_fit, proof.projection_snapshot,
                                                      proof.adjacency_propagation, proof.phase_assessment.best)
                charge = BracketedProtection.cost(len(producer.input_fit.role_bindings)) + RegisteredEndWidth.history_cost(history)
                if proof.work.bracketed_size_work_units != charge:
                    raise ValueError("registered widths lost the measured corner history charge")
            if proof.short_end_protection is not None:
                scan = proof.short_end_protection
                history = BracketedProtection.history(producer, initial, proof.local_fit, proof.projection_snapshot,
                                                      proof.adjacency_propagation, proof.phase_assessment.best)
                if (history_cost(history) != proof.work.guarded_coverage_work_units
                        or scan != ShortEndProtection.build(scan.domain, proof.admission, history)):
                    raise ValueError("short end lost an original binding or an independent terminal obligation")
            if proof.bracketed_protection is not None:
                scan = proof.bracketed_protection
                history = scan.history(producer, initial, proof.local_fit, proof.projection_snapshot,
                                       proof.adjacency_propagation, proof.phase_assessment.best)
                visits, space = _guarded_window_cost(proof.optical_original_outputs)
                if (proof.work.guarded_coverage_work_units != visits + scan.terminal_cost(history)
                        or proof.work.peak_temporary_bytes < space
                        or proof.guarded_optical_intervals != scan.member_intervals(history,
                            None if initial is None else initial.protected_pair)):
                    raise ValueError("bracketed window lost its initial roles, exposures or protection charge")
            if proof.strip_protection is not None:
                protection = proof.strip_protection
                history = strip_history(producer, initial, proof.local_fit, proof.projection_snapshot,
                                        proof.adjacency_propagation, proof.stock_band_completion, proof.phase_assessment.best)
                visits, space = _guarded_window_cost(proof.optical_original_outputs, protection.scan)
                if (proof.work.guarded_coverage_work_units != visits+strip_work(history, proof.cross_context, protection.scan)
                        or proof.work.peak_temporary_bytes < max(space, 65536+32768*len(protection.scan.intervals))
                        or (protection.original_lengths, protection.local_coordinates) != strip_history_protection(
                            protection.scan, history, proof.refuted_removed_faces, proof.adjacency_propagation,
                            proof.phase_assessment, proof.source_frame_width_authority, proof.native_grid_association,
                            proof.cross_context)):
                    raise ValueError("strip protection lost the measured history or projection work")
            if proof.separated_protection is not None and (
                    proof.guarded_optical_intervals != proof.separated_protection.with_original_models(
                        producer_scope, producer, initial, proof.local_fit, proof.projection_snapshot,
                        proof.adjacency_propagation, proof.phase_assessment.best)):
                raise ValueError("separated window lost an original role or its full model domain")
            if initial is None and proof.raster_protection is not None and (
                    not producer.input_residual_compatible if original is None else not original.eligible):
                raise ValueError("raster output lost the independent protection for a rejected placement")
            if initial is not None:
                registered = next((s for s in self.scopes if s.scope_id == initial.registered_scope_id), None)
                initial.validate_member(producer_scope, producer, registered)
                original = initial.projection
            if proof.cross_context is not None:
                terminal = proof.cross_context.terminal_protection
                if terminal is not None and (proof.adjacency_propagation is not None or proof.stock_band_completion is not None
                        or not terminal.preserves_anchors(producer.input_fit,
                            producer.projected_fit if initial is None else initial.projected_fit, proof.local_fit)):
                    raise ValueError('terminal protection changed an original anchor or adjacency')
                photo = proof.cross_context.photo_domain_support_work
                if photo is not None and photo.negative_reuse is not None:
                    reuse = photo.negative_reuse
                    parent = previous_photo_work.get((reuse.parent_scope_id, reuse.parent_record_ordinal))
                    if (parent is None or parent.negative_reuse is not None or parent.bound_exceeded
                            or not parent.native_domains_available or parent.qualified_observation_count
                            or parent.observation_count != photo.observation_count
                            or parent.frame_count < reuse.frame_ordinal):
                        raise ValueError('member Cross reused an unpaid local rejection')
                previous_photo_work[(proof.scope_id, proof.record_ordinal)] = photo
            if proof.projection_snapshot is not None:
                proof.projection_snapshot.validate_member(producer)
            if proof.width_completion is not None and original is not None:
                forbidden = {(row.role_index, row.observation_id) for row in original.projected_out_bindings}
                if forbidden.intersection(proof.width_completion.recovered_roles):
                    raise ValueError("member width completion restored a projected-out producer binding")
            admission = proof.admission
            if admission is not None and (
                    not admission.matches_original_fit(producer.input_fit)
                    or admission.direction != producer.input_fit.template.direction
                    or admission.holder_span_px != producer_scope.holder_span_px
                    or admission.source_domain != producer_scope.source_domain
                    or admission.holder_slack_px != (producer_scope.template.frame_width_px.minimum
                        + producer_scope.template.frame_width_px.maximum) * 0.02
                    or admission.original_model_role_positions_px != producer.input_fit.model_role_positions_px
                    or admission.original_holder_admitted != producer.holder_admitted
                    or admission.original_source_domain_admitted != producer.source_domain_admitted
                    or admission.original_source_terminal_role_indices != producer.source_terminal_role_indices):
                raise ValueError("complete phase admission borrowed another producer or domain")
        if self.work_units != charged:
            raise ValueError("complete phase ledger changed a member or shared work charge")
        active_scopes = tuple(scope for scope in self.scopes if scope.members)
        if self.scope_outputs and (tuple(proof.scope_id for proof in self.scope_outputs)
                != tuple(scope.scope_id for scope in active_scopes)
                or any(proof.source_size_proof.member_keys != tuple((scope.scope_id, member.record_ordinal)
                    for member in self.members if member.scope_id == scope.scope_id
                    and member.physical_refutation is None)
                    or proof.refuted_member_keys != tuple(key for key in refuted_keys if key[0] == scope.scope_id)
                    for proof, scope in zip(self.scope_outputs, active_scopes, strict=True))):
            raise ValueError("scope common window omitted or changed a producer member")
        offset = 0
        for scope, proof in zip(active_scopes, self.scope_outputs):
            named = self.members[offset:offset + len(scope.members)]
            offset += len(scope.members)
            named = tuple(member for member in named if member.physical_refutation is None)
            if (proof.output_slot_count != scope.template.count
                    or proof.source_size_proof.placement_ids != tuple(
                        None if member.placement is None else member.placement.placement_id for member in named)):
                raise ValueError("scope common window changed its producer slots or placements")
            _validate_named_common_windows(proof.common_outputs, named, proof.source_size_proof, scope.template.count)
        if not self.common_outputs and guarded is None and self.source_size_proof is not None:
            _validate_named_common_windows((), active, self.source_size_proof, 0)
        if self.common_outputs and guarded is None:
            slots = active[0].placement.output_slot_count
            _validate_named_common_windows(self.common_outputs, active, self.source_size_proof, slots)
            if self.common_failure is None and any(not output.budget_supported or not output.source_authority_supported
                                                  for output in self.common_outputs):
                raise ValueError("complete common window lacks every member's safe budget")


class _MissingOrdinalWitness(ValueError):
    """The complete output missed an original witness or its work reservation."""


@dataclass(frozen=True)
class CommonPhaseOutput:
    """A fixed output whose ordinal authority comes from the native source."""

    proof: CompletePhaseOutputProof
    compartments: NativeApertureCompartmentEvidence | DividerOrdinalMeasurement | GuardedRasterOrdinalEvidence
    placement_id: str = field(init=False)
    placements: tuple[FormatPlacement, ...] = field(init=False)
    direct_use_budget_assessments: tuple[DirectUseBudgetAssessment, ...] = field(init=False)
    ordinal_witness_counts: tuple[int, ...] = field(init=False)

    def __post_init__(self):
        proof = self.proof
        compartments = self.compartments
        if not isinstance(compartments, (NativeApertureCompartmentEvidence, DividerOrdinalMeasurement,
                                        GuardedRasterOrdinalEvidence)):
            raise ValueError('common phase selection lost its original aperture compartments')
        direction = compartments.roles.direction if isinstance(compartments, DividerOrdinalMeasurement) else compartments.direction
        use = _common_phase_boundary_use(compartments)
        if (not isinstance(proof, CompletePhaseOutputProof) or proof.state != EvidenceState.SUPPORTED
                or proof.source_size_proof is None or proof.source_size_proof.state != EvidenceState.SUPPORTED
                or any(output.boundary_use != use
                       or output.lane_id != compartments.lane_id or output.width_axis != compartments.width_axis
                       or output.sequence_direction != direction
                       or compartments.source_shape != ((output.source_extent.height, output.source_extent.width)
                            if output.width_axis == BoundaryAxis.Y else (output.source_extent.width, output.source_extent.height))
                       or output.source_size_proof != proof.source_size_proof for output in proof.common_outputs)):
            raise ValueError("common phase selection requires complete source size, ordinals, and native aperture outputs")
        from .template_scan_delivery import section_witnesses

        field = (section_witnesses(compartments) if proof.guarded_enclosing is None
                 and isinstance(compartments, DividerOrdinalMeasurement) else None)
        ranges = ([] if isinstance(compartments, NativeApertureCompartmentEvidence)
                  and (compartments.width_evidence is not None or compartments.raster_measurement is not None)
                  and all(m.raster_axis_long_start_px is None for r in proof.common_outputs for m in r.members)
                  else None)
        anchored = [] if field is None and proof.guarded_enclosing is None else None
        partition_budget = []
        counts = _contained_ordinal_witness_counts(
            proof, compartments, self.composition.windows, field=field,
            native_ranges=ranges, anchored_ranges=anchored, partition_budget=partition_budget)
        if counts is None:
            raise _MissingOrdinalWitness("common phase selection must contain every original aperture witness in its own ordinal")
        if proof.guarded_enclosing is not None:
            placements = proof.guarded_enclosing.placements
        else:
            active = (member for member in proof.members if member.physical_refutation is None)
            if field is not None:
                # The same ordered members must veto both the original selection
                # and the delivered windows. Do not rescan rejected histories.
                active = tuple(active)
                object.__setattr__(self, '_section_members', active)
            placements = tuple(member.placement for member in active)
        if is_enclosing_strip(strip_scan(compartments)) and (
                not placements or any(p.cross_fit.boundary_use != use
                    or p.enclosing_support_aperture_authority.state != EvidenceState.SUPPORTED for p in placements)):
            raise ValueError("scanner opening lost an independently supported enclosing aperture")
        object.__setattr__(self, 'placements', placements)
        object.__setattr__(self, 'placement_id', run_local_id('common-phase-placement', compartments.source_id,
            *(output.geometry_id for output in proof.common_outputs)))
        object.__setattr__(self, 'direct_use_budget_assessments', tuple(
            common_direct_use_budget_assessment(output) for output in proof.common_outputs))
        object.__setattr__(self, 'ordinal_witness_counts', counts)
        object.__setattr__(self, '_section_limits', field.freeze() if field is not None else None)
        object.__setattr__(self, '_partition_budget', partition_budget[0] if partition_budget else 0)
        object.__setattr__(self, 'native_witness_ranges', tuple(ranges or ()))
        object.__setattr__(self, 'anchored_witness_ranges', tuple(anchored or ()))

    @property
    def output_footprints(self):
        return self.proof.common_outputs

    @cached_property
    def composition(self):
        from .direct_composition import compose_phase
        return compose_phase(self.proof, self.compartments)

    @cached_property
    def delivery_composition(self):
        from .measured_transport import guarded_delivery

        guarded = self.proof.guarded_enclosing
        plan = self.composition
        if guarded is None:
            if self._section_limits is None and self._partition_budget > 0:
                from .template_partition_delivery import partition_delivery

                adjusted = partition_delivery(self, self._partition_budget)
                if adjusted is not plan and _contained_ordinal_witness_counts(
                        self.proof, self.compartments, adjusted.windows) == self.ordinal_witness_counts:
                    return adjusted
                return plan
            if self._section_limits is None:
                return plan
            from .template_scan_delivery import field_delivery

            return field_delivery(self, self._section_limits)
        adjusted = guarded_delivery(plan, self.output_footprints, guarded.coverage,
                                    self.compartments.partition.compartments)
        if adjusted is not plan and (not guarded.accepts_delivery(adjusted.windows)
                or _contained_ordinal_witness_counts(
                    self.proof, self.compartments, adjusted.windows) != self.ordinal_witness_counts):
            return plan
        return adjusted

    @property
    def lane_id(self):
        return self.compartments.lane_id

    @property
    def width_axis(self):
        return self.compartments.width_axis

    @property
    def output_slot_count(self):
        return len(self.output_footprints)

    @property
    def source_scan_geometry(self):
        return self.proof.source_size_proof.source_geometry

    @property
    def enclosing_support_aperture_authority(self):
        from .template_enclosing_support_aperture import not_applicable_enclosing_support_aperture_authority
        if self.output_footprints[0].boundary_use == OutputBoundaryUse.ENCLOSING_SUPPORT_PAIR:
            return self.placements[0].enclosing_support_aperture_authority
        return not_applicable_enclosing_support_aperture_authority()

    @property
    def photo_group_outer(self):
        from .template_holder_fill import photo_group_outer_from_common_members
        return photo_group_outer_from_common_members(self.placement_id, self.placements, self.source_scan_geometry)


def _contained_ordinal_witness_counts(proof, evidence, windows, *, field=None, native_ranges=None, anchored_ranges=None,
                                      partition_budget=None):
    from .native_wall_contacts import contact_replay_work, output_intervals

    if any(isinstance(c, InteriorProfileConflict)
           for m in proof.members for c in m.compartment_role_conflicts):
        if (not isinstance(evidence, DividerOrdinalMeasurement) or evidence.connected_optical is None
                or evidence.connected_optical.interior_order is None
                or evidence.width_evidence is None
                or proof.source_size_proof.measured_compartment_width != evidence.width_evidence):
            return None
    aggregate_cost = 0
    for claim in (c for m in proof.members for c in m.compartment_role_conflicts
                  if isinstance(c, (ReversedFaceConflict, AggregateStockConflict))):
        if not isinstance(evidence, DividerOrdinalMeasurement) or evidence.connected_optical is None:
            return None
        if evidence.connected_optical.tapered_stock is not None:
            continue
        from .native_partition_anchor import interior_wall_bounds

        order = evidence.connected_optical.interior_order
        aggregate_cost += 128+64*len(evidence.partition.compartments[0].original_trace_bounds)
        if (proof.work_units+aggregate_cost > MAX_COMPLETE_PHASE_OUTPUT_WORK_UNITS
                or not isinstance(claim, AggregateStockConflict) or order is None
                or not isinstance(strip_scan(evidence), InteriorFieldProtection)
                or claim.wall != interior_wall_bounds(order.plan, evidence.partition.compartments,
                                                      claim.divider_ordinal)):
            return None
    if any(isinstance(c, TransverseContactConflict) and c.strip_wall_ordinal is not None
           for m in proof.members for c in m.compartment_role_conflicts):
        # A counterexample has no W/H or protection authority. In particular
        # it cannot consume an unrelated partition's ready output.
        if (not isinstance(evidence, DividerOrdinalMeasurement) or evidence.connected_optical is None
                or evidence.connected_optical.strip_departures is None):
            return None
    check_interior = any(isinstance(c, (InteriorPairConflict, InteriorGapConflict))
                         or isinstance(c, TransverseContactConflict) and c.strip_wall_ordinal is None
                         for m in proof.members for c in m.compartment_role_conflicts)
    if check_interior:
        if (not isinstance(evidence, DividerOrdinalMeasurement) or evidence.connected_optical is None
                or evidence.connected_optical.interior_pair is None
                or evidence.connected_optical.interior_pair.evidence is None):
            return None
    check_partition_end = False
    stripe_cells = ()
    intervals = ()
    checks = 0
    cuts = frozenset()
    separated = evidence.separated_protection if isinstance(evidence, DividerOrdinalMeasurement) else None
    bracketed = partition_protection(evidence) if isinstance(evidence, DividerOrdinalMeasurement) else None
    interior_check_cost = 0
    if check_interior or isinstance(bracketed, (InteriorScanProtection, TransverseScanProtection)):
        pair = evidence.connected_optical.interior_pair
        if pair.transverse is not None:
            interior_check_cost = (1024 + 128*sum(len(c.region.vertices) for c in pair.transverse.contacts)
                                   + 256*len(evidence.partition.unassigned))
        if (proof.work_units + interior_check_cost > MAX_COMPLETE_PHASE_OUTPUT_WORK_UNITS
                or not covers_interior_pair(proof, evidence, windows=windows, field=field)):
            return None
    if any(m.short_end_protection is not None and (not isinstance(evidence, DividerOrdinalMeasurement)
            or evidence.short_end_domain != m.short_end_protection.domain) for m in proof.members):
        return None
    if any(m.bracketed_protection is not None and m.bracketed_protection != bracketed for m in proof.members):
        return None
    if any(m.separated_protection is not None and m.separated_protection != separated for m in proof.members):
        return None
    strip = strip_scan(evidence)
    if any(m.strip_protection is not None and m.strip_protection.scan != strip for m in proof.members):
        return None
    if not isinstance(evidence, GuardedRasterOrdinalEvidence) and any(
            member.cross_context is not None and member.cross_context.terminal_protection is not None
            for member in proof.members if member.physical_refutation is None):
        return None
    if proof.guarded_enclosing is not None:
        if not isinstance(evidence, GuardedRasterOrdinalEvidence):
            return None
        coverage = proof.guarded_enclosing.coverage
        size = proof.source_size_proof
        height = evidence.aperture_rim_height
        width = evidence.width_evidence
        if (coverage != evidence.source_protection
                or size.measured_compartment_width not in (None, width)
                or size.measured_compartment_height
                    != DirectFrameHeightObservation(height.observation_ids, height.measured_height_px)
                or width is not None and size.measured_compartment_width is None and any(
                    not pair.width_px.contains(size.source_geometry.fixed_output_size.frame_width_px)
                    for pair in width.pairs)):
            return None
        intervals = coverage.source_order_intervals
        compartments, witnesses, direction = evidence.partition.compartments, None, evidence.direction
    elif isinstance(evidence, GuardedRasterOrdinalEvidence):
        coverage = evidence.terminal_exterior
        height = evidence.terminal_rim_height
        width = evidence.terminal_width_evidence
        size = proof.source_size_proof
        if (coverage is None or height is None or width is None or size.measured_compartment_width != width
                or coverage.common_width_px is None or coverage.aligned_width_px is None
                or not coverage.aligned_width_px.contains(size.source_geometry.fixed_output_size.frame_width_px)
                or size.measured_compartment_height != DirectFrameHeightObservation(
                    height.observation_ids, height.measured_height_px)
                or any(not pair.width_px.contains(size.source_geometry.fixed_output_size.frame_width_px)
                       for pair in width.pairs)):
            return None
        checks = 256*len(proof.members) + 128*len(evidence.original_content_cells)
        if proof.work_units + checks > MAX_COMPLETE_PHASE_OUTPUT_WORK_UNITS:
            return None
        for member in proof.members:
            if member.physical_refutation is not None:
                continue
            context = member.cross_context
            if (context is None or context.terminal_protection is None
                    or not context.terminal_protection.matches_source(evidence)
                    or coverage.pitch_px != FiniteInterval(context.cross_input.template.pitch_px.minimum,
                                                          context.cross_input.template.pitch_px.maximum)
                    or member.guarded_optical_intervals != coverage.intervals):
                return None
        intervals = coverage.intervals
        compartments, witnesses, direction = evidence.partition.compartments, None, evidence.direction
    elif isinstance(evidence, DividerOrdinalMeasurement) and _coverage_stock(evidence) is not None and any(
            member.raster_protection is not None for member in proof.members if member.physical_refutation is None):
        from .native_raster_strip_texture import shared_photo_extents

        # A complete common size still requires independent W and H. The
        # scan height only bounds what could be visible; it cannot supply H.
        raster = _coverage_stock(evidence)
        compartments, witnesses, direction = evidence.partition.compartments, evidence.roles.original_witnesses, evidence.roles.direction
        size = proof.source_size_proof
        height = raster.rim_height
        if (height is None or height.measured_height_px is None
                or size.measured_compartment_height != DirectFrameHeightObservation(
                    height.observation_ids, height.measured_height_px)
                or evidence.registered_scan is not None and size.measured_compartment_width is None
                or size.measured_compartment_width is not None and size.measured_compartment_width != evidence.width_evidence):
            return None
        checks = (256 * len(proof.members) + 32 * len(raster.confirmed)
                  + (128 * len(compartments) + 64 * len(getattr(raster, 'wall_peaks', ()))) * len(proof.common_member_keys))
        if (proof.work_units + checks > MAX_COMPLETE_PHASE_OUTPUT_WORK_UNITS
                or not _common_stock_mapping(evidence, proof.members)):
            return None
        spans = shared_photo_extents(raster.ends)
        if len(spans) != len(compartments):
            return None
        intervals = tuple((span, FiniteInterval(-.5, evidence.source_shape[1] - .5)) for span in spans)
    elif isinstance(strip, (InteriorFieldProtection, ClosingFieldProtection)):
        size = proof.source_size_proof
        compartments = evidence.partition.compartments
        witnesses, direction = evidence.roles.original_witnesses, evidence.roles.direction
        intervals = output_intervals(strip)
        checks = (aggregate_cost+128*len(proof.members)+512*len(proof.common_member_keys)*(1+len(compartments))
                  +128*len(witnesses)+256*len(evidence.partition.unassigned)+512*len(compartments))
        if isinstance(strip, ClosingFieldProtection):
            checks += 128*len(proof.members)*(1+len(strip.limits)) + contact_replay_work(strip, evidence)
            if proof.work_units+checks > MAX_COMPLETE_PHASE_OUTPUT_WORK_UNITS:
                return None
            for member in proof.members:
                grid = member.native_grid_association
                if grid is None:
                    continue
                fit = member.phase_assessment.best
                if (grid.native_compartment_bounds != (strip.grid_bounds(fit) if grid.variable_count else ())
                        or member.work.native_grid_input_scan_bound < 512+130*len(fit.role_bindings)):
                    return None
        if (proof.work_units+checks > MAX_COMPLETE_PHASE_OUTPUT_WORK_UNITS or direction != 1 or not size.field_controls
                or size.measured_compartment_height != DirectFrameHeightObservation(strip.height_ids, strip.height)
                or size.measured_compartment_width is None or size.measured_compartment_width != evidence.width_evidence
                or any(not p.width_px.contains(size.source_geometry.fixed_output_size.frame_width_px)
                       for p in size.measured_compartment_width.pairs)
                or any(bool(part.witness_indices) == (part.ordinal == getattr(strip, 'reserved', None)) for part in compartments)
                or any(m.strip_protection is None for m in proof.members if m.physical_refutation is None)
                or not strip_witnesses_covered(strip, evidence, field=field)):
            return None
    elif isinstance(strip, (ProfileScanProtection, TailScanProtection, SurroundProtection, ProjectedScanProtection)):
        size = proof.source_size_proof
        compartments = evidence.partition.compartments
        witnesses, direction = evidence.roles.original_witnesses, evidence.roles.direction
        intervals = strip.intervals
        checks = 512*len(proof.members)*(1+len(compartments))+128*len(witnesses)
        if isinstance(strip, ProjectedScanProtection):
            cuts = frozenset(strip.cut_indices)
            checks = (64*len(proof.members)+512*len(proof.common_member_keys)*(1+len(compartments))
                      +128*len(witnesses)+128*len(strip.original_positions))
            if size.measured_compartment_width != strip.measured:
                return None
        if isinstance(strip, TailScanProtection):
            checks += 512*len(witnesses)
            if proof.work_units+checks > MAX_COMPLETE_PHASE_OUTPUT_WORK_UNITS:
                return None
            profile = evidence.connected_optical.profile_stock
            templates = tuple(m.phase_assessment.best.template for m in proof.members if m.physical_refutation is None)
            if (not templates or any(t != templates[0] for t in templates)
                    or TailWidth.from_divider(evidence) is None
                    or tail_cuts(templates[0], evidence.partition, witnesses, profile.chains,
                                 profile.reverse_chains, profile.scan.tail.core, strip.local) != strip.cut_indices):
                return None
            cuts = frozenset(strip.cut_indices)
        if (proof.work_units+checks > MAX_COMPLETE_PHASE_OUTPUT_WORK_UNITS
                or direction != 1 or any(not part.witness_indices for part in compartments)
                or size.measured_compartment_height != DirectFrameHeightObservation(strip.height_ids, strip.height)
                or size.measured_compartment_width is None or size.measured_compartment_width != evidence.width_evidence
                or any(not p.width_px.contains(size.source_geometry.fixed_output_size.frame_width_px)
                       for p in size.measured_compartment_width.pairs)
                or any(m.strip_protection is None for m in proof.members if m.physical_refutation is None)
                or not strip_witnesses_covered(strip, evidence, field=field)):
            return None
    elif strip is not None:
        size = proof.source_size_proof
        compartments = evidence.partition.compartments
        witnesses, direction = evidence.roles.original_witnesses, evidence.roles.direction
        intervals = output_intervals(strip)
        exterior = isinstance(strip, ExteriorStripProtection)
        if exterior:
            cuts = frozenset(strip.exterior_indices)
        if isinstance(strip, TaperedScanProtection):
            stock = evidence.connected_optical.tapered_stock
            if (stock is None or stock.scan is None or stock.scan.protection != strip
                    or not strip.covers_windows(windows)):
                return None
            sites = sum(map(len, (*stock.chains, *stock.flanks, *stock.wall_scenes)))
        else:
            texture = evidence.strip_width_order if exterior else evidence.signed_strip_order
            if texture is None:
                return None
            sites = len(texture.confirmed)
        checks = (256*len(proof.members)+512*len(proof.common_member_keys)*(1+len(compartments))
                  +128*len(witnesses)+32*sites
                  +128*len(evidence.partition.unassigned)*len(compartments))
        if isinstance(strip, TaperedScanProtection):
            checks += contact_replay_work(strip, evidence)
        if (proof.work_units+checks > MAX_COMPLETE_PHASE_OUTPUT_WORK_UNITS
                or size.measured_compartment_height != DirectFrameHeightObservation(strip.height_ids, strip.height)
                or size.measured_compartment_width is not None or not size.width_pairs
                or direction != 1 or any(not part.witness_indices for part in compartments)
                or any(m.strip_protection is None for m in proof.members if m.physical_refutation is None)
                or not strip_witnesses_covered(strip, evidence, field=field)):
            return None
    elif bracketed is not None:
        size = proof.source_size_proof
        compartments = evidence.partition.compartments
        witnesses, direction = evidence.roles.original_witnesses, evidence.roles.direction
        intervals = bracketed.intervals
        checks = 512*len(proof.members)*(1+len(compartments)) + 128*len(witnesses)
        interior = isinstance(bracketed, (InteriorScanProtection, TransverseScanProtection))
        if (proof.work_units + checks > MAX_COMPLETE_PHASE_OUTPUT_WORK_UNITS
                or bool(compartments[0].witness_indices) != interior
                or any(not part.witness_indices for part in compartments[1:])
                or size.measured_compartment_width != bracketed.measured
                or size.measured_compartment_height != DirectFrameHeightObservation(bracketed.height_ids, bracketed.height)
                or any(m.bracketed_protection != bracketed for m in proof.members if m.physical_refutation is None)
                or any(not pair.width_px.contains(size.source_geometry.fixed_output_size.frame_width_px)
                       for pair in bracketed.measured.pairs)):
            return None
    elif separated is not None:
        size = proof.source_size_proof
        compartments = evidence.partition.compartments
        witnesses, direction = evidence.roles.original_witnesses, evidence.roles.direction
        intervals = separated.intervals
        checks = 512*len(proof.members)*(1+len(compartments)) + 128*len(witnesses)
        if (proof.work_units + checks > MAX_COMPLETE_PHASE_OUTPUT_WORK_UNITS
                or (separated.source_id, separated.lane_id, separated.width_axis, separated.source_shape, separated.direction)
                != (evidence.source_id, evidence.lane_id, evidence.width_axis, evidence.source_shape, direction)
                or size.measured_compartment_width != evidence.width_evidence
                or size.measured_compartment_height != DirectFrameHeightObservation(separated.height_ids, separated.height)
                or any(m.separated_protection != separated for m in proof.members if m.physical_refutation is None)
                or any(not pair.width_px.contains(size.source_geometry.fixed_output_size.frame_width_px)
                       for pair in evidence.width_evidence.pairs)):
            return None
        cuts = frozenset(separated.cut_indices)
    elif isinstance(evidence, DividerOrdinalMeasurement) and evidence.short_end_domain is not None:
        end = evidence.short_end_domain
        native_ranges = anchored_ranges
        size = proof.source_size_proof
        compartments = evidence.partition.compartments
        witnesses, direction = evidence.roles.original_witnesses, evidence.roles.direction
        checks = 256*len(proof.members)*(1+len(compartments))
        if (proof.work_units + checks > MAX_COMPLETE_PHASE_OUTPUT_WORK_UNITS
                or size.measured_compartment_width != end.width or size.height_pair is None
                or size.measured_compartment_height is not None
                or not all(p.width_px.contains(size.source_geometry.fixed_output_size.frame_width_px) for p in end.width.pairs)
                or any(m.short_end_protection is None or m.short_end_protection.domain != end
                       or not m.short_end_protection.covers(windows)
                       for m in proof.members if m.physical_refutation is None)):
            return None
    elif isinstance(evidence, DividerOrdinalMeasurement) and evidence.partition_width_ready:
        check_partition_end = not evidence.stripe_width_ready
        size = proof.source_size_proof
        if (size.measured_compartment_width != evidence.width_evidence
                or size.measured_compartment_height is not None or size.height_pair is None
                or any(m.guarded_optical_intervals or m.guarded_scene_aperture_faces or m.raster_protection is not None
                       for m in proof.members if m.physical_refutation is None)):
            return None
        compartments = evidence.partition.compartments
        witnesses, direction = evidence.roles.original_witnesses, evidence.roles.direction
        checks = 64 * len(proof.members)
        optical = evidence.connected_optical
        faces = (optical.stripe_width.positions if evidence.stripe_width_ready
                 else tuple(f.position_px for f in optical.partition_scenes.width_read.faces))
        for i, output in enumerate(windows[::direction][:2]):
            start, end = faces[2*i:2*i+2]
            axis = 0 if evidence.width_axis == BoundaryAxis.X else 1
            positions = tuple(pt[axis] for pt in output.required_source_footprint)
            if min(positions) > start.minimum or max(positions) < end.maximum:
                return None
        if evidence.stripe_width_ready:
            checks += (256*len(proof.members)*(1+len(compartments)) + 32*len(optical.paired_texture.confirmed))
            if (proof.work_units + checks > MAX_COMPLETE_PHASE_OUTPUT_WORK_UNITS
                    or not stripe_window_contains_proof(proof, evidence, windows=windows)):
                return None
            native_ranges = anchored_ranges
            stripe_cells = optical.paired_texture.confirmed
    elif isinstance(evidence, DividerOrdinalMeasurement):
        if not (evidence.guarded_aperture_ready or evidence.terminal_aperture_ready):
            return None
        optical = evidence.connected_optical
        if evidence.terminal_aperture_ready:
            checks = (256 + 128 * len(evidence.partition.compartments)) * len(proof.members)
            if proof.work_units + checks > MAX_COMPLETE_PHASE_OUTPUT_WORK_UNITS or any(
                    not evidence.confirms_terminal_grid(m) for m in proof.members if m.physical_refutation is None):
                return None
        height = optical.terminal_height if evidence.terminal_aperture_ready else optical.aperture_rim_height
        intervals = (optical.terminal_coverage if evidence.terminal_aperture_ready else optical.whole_photo_coverage).intervals
        faces = frozenset(row.face for row in optical.scene_apertures if row.face is not None)
        if (proof.source_size_proof.measured_compartment_width != evidence.width_evidence
                or proof.source_size_proof.measured_compartment_height
                   != DirectFrameHeightObservation(height.observation_ids, height.measured_height_px)
                or any(member.guarded_optical_intervals and member.guarded_optical_intervals != intervals
                       or any(face not in faces for face in member.guarded_scene_aperture_faces) for member in proof.members)):
            return None
        compartments, witnesses, direction = evidence.partition.compartments, evidence.roles.original_witnesses, evidence.roles.direction
    else:
        compartments, witnesses, direction = evidence.compartments, evidence.original_witnesses, evidence.direction
    ordinal_work = interior_check_cost + checks + 16 * (len(compartments) if witnesses is None else len(witnesses))
    budget_work = 8 * sum(len(output.member_budgets) for output in proof.common_outputs)
    if (len(compartments) != len(proof.common_outputs)
            or intervals and len(intervals) != len(compartments)
            or proof.work_units + ordinal_work + budget_work > MAX_COMPLETE_PHASE_OUTPUT_WORK_UNITS):
        return None
    ordered = compartments[::direction]
    counts = []
    cut_count = 0
    for part, output in zip(ordered, windows, strict=True):
        polygon = output.required_source_footprint
        if evidence.width_axis == BoundaryAxis.X:
            polygon = tuple((y, x) for x, y in polygon)
        horizontal, vertical = zip(*polygon, strict=True)
        left, right, top, bottom = min(horizontal), max(horizontal), min(vertical), max(vertical)
        if intervals:
            length, normal = intervals[part.ordinal-1]
            if not (left <= normal.minimum < normal.maximum <= right and top <= length.minimum < length.maximum <= bottom):
                return None
        count = len(part.witness_indices)
        witness_min, witness_max = right, left
        if witnesses is not None:
            for index in part.witness_indices:
                box, _ = witnesses[index]
                if index in cuts:
                    # A verified cut or a complete opening to the scanner
                    # exterior is recorded separately, never as photo support.
                    count -= 1
                    cut_count += 1
                    continue
                if not (left <= box.left - .5 and box.right - .5 <= right
                        and top <= box.top - .5 and box.bottom - .5 <= bottom):
                    return None
                if field is not None:
                    field.include(part.ordinal, box)
                if native_ranges is not None:
                    witness_min = min(witness_min, box.left-.5)
                    witness_max = max(witness_max, box.right-.5)
        if native_ranges is not None:
            native_ranges.append(FiniteInterval(witness_min, witness_max) if witness_min < witness_max else None)
        if cuts and count <= 0:
            return None
        counts.append(count)
    if cut_count != len(cuts):
        return None
    if anchored_ranges and stripe_cells:
        # The first scene stays on the unchanged terminal photo. Keep every
        # other confirmed cell as well as the original ordinal witnesses.
        for ray in stripe_cells:
            i = ray.ordinal-1 if direction > 0 else len(windows)-ray.ordinal
            if (span := anchored_ranges[i]) is not None:
                anchored_ranges[i] = FiniteInterval(min(span.minimum, ray.cell.left-.5),
                                                     max(span.maximum, ray.cell.right-.5))
    if field is not None:
        field.remaining = MAX_COMPLETE_PHASE_OUTPUT_WORK_UNITS - proof.work_units - ordinal_work - budget_work
    if check_partition_end and partition_budget is not None:
        # Reserve the second complete ordinal check before inspecting a
        # terminal cut. A refused deduction never affects the old window.
        partition_budget.append(MAX_COMPLETE_PHASE_OUTPUT_WORK_UNITS - proof.work_units
                                - 2*(ordinal_work+budget_work))
    return tuple(counts)


def phase_output_ordinal_source(compartments, divider, guarded=None):
    if compartments is not None and (compartments.width_evidence is not None or compartments.raster_measurement is not None):
        return compartments
    if divider is not None and (divider.guarded_aperture_ready or divider.terminal_aperture_ready or divider.partition_width_ready
                                                        or divider.short_end_domain is not None
                                or guarded is None and (_coverage_stock(divider) is not None or strip_scan(divider) is not None
                                                        or has_projected_scan(divider) or independent_strip_height(divider) is not None
                                                        or divider.separated_size_ready or divider.bracketed_size is not None
                                                        or InteriorScanProtection.from_divider(divider) is not None
                                                        or divider.transverse_size is not None)):
        return divider
    return guarded if guarded is not None and (
        guarded.source_protection is not None or guarded.terminal_exterior is not None) else None


def _common_phase_boundary_use(compartments):
    return (OutputBoundaryUse.ENCLOSING_SUPPORT_PAIR if is_enclosing_strip(strip_scan(compartments))
            or isinstance(compartments, GuardedRasterOrdinalEvidence)
            and compartments.source_protection is not None
            else OutputBoundaryUse.APERTURE_PAIR)


def select_proven_phase_output(proof, compartments):
    if (compartments is None or proof is None or proof.state != EvidenceState.SUPPORTED or proof.source_size_proof is None
            or proof.source_size_proof.state != EvidenceState.SUPPORTED
            or any(output.boundary_use != _common_phase_boundary_use(compartments) for output in proof.common_outputs)):
        return None
    try:
        return CommonPhaseOutput(proof, compartments)
    except _MissingOrdinalWitness:
        return None


def build_complete_phase_output(lane, *, retained_review_bytes: int = 0,
                                native_measurement_parent=None, source_output_count=None,
                                native_output_parent=None) -> CompletePhaseOutputProof | None:
    if type(retained_review_bytes) is not int or retained_review_bytes < 0:
        raise ValueError("retained Review bytes must be a nonnegative integer")
    # Resolved single-winner and no-runner cases do not ask for a plural
    # common window. The complete producer ledger is retained in every case.
    if lane.phase_competition.runner_up is None or lane.phase_competition.status == PhaseFitStatus.RESOLVED:
        return None
    inputs = lane.phase_input
    compartment = getattr(lane, 'native_aperture_compartments', None)
    qualification_bands = (None if compartment is None else
                           compartment.qualification_bands(inputs.separator_bands, inputs.observations))
    divider = getattr(lane, 'native_divider_ordinals', None)
    optical = None if divider is None else divider.connected_optical
    band = None if optical is None else optical.qualified_stock_band
    guarded_stock_band_id = None
    if band is not None:
        installed = install_guarded_stock_band(inputs.separator_bands, band, len(divider.partition.compartments),
                                                divider.roles.direction)
        if installed != inputs.separator_bands:
            qualification_bands = installed
            guarded_stock_band_id = band.band_id
    return _build_complete_phase_output(lane, retained_review_bytes=retained_review_bytes,
        preparation=CoarsePairGeometryPreparation(), direct_preparation=DirectRoleInputPreparation(
            inputs.observations, inputs.separator_bands if qualification_bands is None else qualification_bands,
            inputs.sequence_measurement_sets, inputs.outer_material_boundaries,
            guarded_ordinals=_registered_faces(lane)), material_qualification_bands=qualification_bands,
        guarded_stock_band_id=guarded_stock_band_id,
        native_preparation=ConditionalNativeFramePreparation(lane,native_measurement_parent,
            source_output_count=source_output_count, native_output_parent=native_output_parent))


def _build_complete_phase_output(lane, *, retained_review_bytes, preparation, direct_preparation,
                                native_preparation, material_qualification_bands=None,
                                guarded_stock_band_id=None) -> CompletePhaseOutputProof:
    scopes = lane.phase_competition.competition_scopes
    snapshots = getattr(lane, 'phase_projection_snapshots', None)
    # These source-owned numeric parents remain live throughout the historical
    # check. Do not fold them into the unchanged scope storage or count them a
    # second time in this proof's own returned body.
    retained_review_bytes += 0 if snapshots is None else snapshots.work.retained_byte_bound
    proofs = []
    # The complete ledger remains payable even when a member exhausts the pool.
    partition_work = 3 * sum(len(scope.members) for scope in scopes) + 2 * len(scopes)
    registration = None
    strip_registration = None
    divider = getattr(lane, 'native_divider_ordinals', None)
    if material_qualification_bands is None and getattr(divider, 'signed_strip_order', None) is not None:
        partition_work += signed_strip_grid_work(scopes, len(lane.phase_input.separator_bands))
    if material_qualification_bands is None and getattr(divider, 'registered_scan', None) is not None:
        strip_registration, cost = registered_strip_scope(scopes, lane.phase_competition.current_competition_scope_id, divider)
        partition_work += cost
    if material_qualification_bands is None and _raster_stock(divider) is not None:
        registration, cost = original_measurement_scope(scopes, lane.phase_competition.current_competition_scope_id)
        partition_work += cost
    units = partition_work
    partition_bytes = 384 * sum(len(scope.members) for scope in scopes)
    retained_bytes = partition_bytes + sum(scope.retained_bytes for scope in scopes)
    anchor_bytes = (partition_anchor_bytes(lane.phase_input.sequence_measurement_sets, len(divider.roles.compartments))
                    if divider is not None and divider.roles.connected_scene_sides else 0)
    preparation_reserve = (preparation.reserve_bytes(lane.coarse_support.enclosing_side_facts)
                           + direct_preparation.reserved_bytes + native_preparation.reserved_bytes)
    if material_qualification_bands is None and getattr(divider, 'signed_strip_order', None) is not None:
        preparation_reserve += 4096 + 128*len(lane.phase_input.separator_bands)
    extent = None if lane.phase_input.source_domain is None else lane.phase_input.source_domain.source_extent
    memory_limit = None if extent is None else 10 * extent.width * extent.height + 32 * 1024 * 1024
    photo_support_preparation = None
    if (scopes and getattr(lane, 'base_cross_registration', None) is not None and memory_limit is not None
            and retained_review_bytes + retained_bytes + preparation_reserve + PHOTO_SUPPORT_REUSE_BYTES <= memory_limit):
        measurements = {item.query.purpose: item for item in lane.measurement_sets}
        photo_support_preparation = PhotoDomainSupportPreparation(edges=lane.sequence_edges,
            top=measurements.get(QueryPurpose.TOP_CORRIDOR), bottom=measurements.get(QueryPurpose.BOTTOM_CORRIDOR))
        preparation_reserve += PHOTO_SUPPORT_REUSE_BYTES
    local_cross_refinement_cache = None
    if (photo_support_preparation is not None and retained_review_bytes + retained_bytes
            + preparation_reserve + LOCAL_CROSS_REFINEMENT_CACHE_BYTES <= memory_limit):
        local_cross_refinement_cache = LocalCrossRefinementCache()
        preparation_reserve += LOCAL_CROSS_REFINEMENT_CACHE_BYTES
    exceeded = lane.phase_competition.status == PhaseFitStatus.BOUND_EXCEEDED or any(
        scope.bound_exceeded for scope in scopes)
    geometry_memo = None
    if (divider is not None and memory_limit is not None and (_coverage_stock(divider) is not None
            or divider.separated_protection is not None or divider.bracketed_size is not None or divider.short_end_domain is not None
            or divider.interior_size is not None or divider.transverse_size is not None)
            and retained_review_bytes + retained_bytes + preparation_reserve + _MemberGeometryMemo.reserved_bytes <= memory_limit):
        geometry_memo = _MemberGeometryMemo()
        preparation_reserve += geometry_memo.reserved_bytes
    for scope in scopes:
        for member in scope.members:
            temporary_bound = (4096 + anchor_bytes + len(member.input_fit.role_bindings) * 1024
                               + MAX_CROSS_PAIRS * 1024 + scope.template.count * 4096)
            temporary_bound += (max(native_grid_bytes_bound(len(member.input_fit.role_bindings)),
                                    output_qualification_bytes_bound(len(member.input_fit.role_bindings)))
                + admission_proof_bytes_bound(len(member.input_fit.role_bindings))
                + 256 + len(member.input_fit.role_bindings) * 32)
            if not exceeded:
                temporary_bound += 4096 + 1024 * (len(lane.phase_input.observations)
                    + len(lane.phase_input.separator_bands) + len(member.input_fit.role_bindings))
                temporary_bound += AdjacencyCoveragePreparation.reserve_bytes(
                    lane.phase_input.sequence_measurement_sets, member.input_fit.template)
            if memory_limit is not None and retained_review_bytes + retained_bytes + temporary_bound + preparation_reserve > memory_limit:
                exceeded = True
            if exceeded:
                proof = PhaseMemberOutputProof(scope.scope_id, member.record_ordinal,
                    None, None, None, None, None, None, None, (), (),
                    (PhaseMemberOutputGap.WORK_BOUND_EXCEEDED,), None, PhaseMemberOutputWork())
            else:
                proof = assess_phase_member_output(lane, scope, member,
                    original_registration=registration,
                    strip_registration=strip_registration,
                    coarse_geometry_preparation=preparation, direct_role_input_preparation=direct_preparation,
                    available_work_units=MAX_COMPLETE_PHASE_OUTPUT_WORK_UNITS - units,
                    native_frame_preparation=native_preparation,
                    photo_support_preparation=photo_support_preparation,
                    local_cross_refinement_cache=local_cross_refinement_cache,
                    geometry_memo=geometry_memo,
                    material_qualification_bands=material_qualification_bands,
                    guarded_stock_band_id=guarded_stock_band_id,
                    maximum_photo_support_temporary_bytes=(None if memory_limit is None else
                        max(0,memory_limit-retained_review_bytes-retained_bytes-temporary_bound-preparation_reserve)))
                work = proof.work
                units += _member_work_units(work, len(member.input_fit.role_bindings))
                exceeded = (units > MAX_COMPLETE_PHASE_OUTPUT_WORK_UNITS
                    or PhaseMemberOutputGap.WORK_BOUND_EXCEEDED in proof.gaps)
            proofs.append(proof)
            retained_bytes += _member_retained_bytes(proof, len(member.input_fit.role_bindings))
    if (sum(proof.work.coarse_geometry_lookup_count for proof in proofs) != preparation.lookup_count
            or sum(proof.work.coarse_geometry_preparation_count for proof in proofs) != preparation.preparation_count
            or sum(proof.work.direct_role_input_lookup_count for proof in proofs) != direct_preparation.lookup_count
            or sum(proof.work.direct_role_input_preparation_count for proof in proofs) != direct_preparation.preparation_count
            or sum(proof.work.raw_group_resolution_work_bound for proof in proofs) != direct_preparation.group_resolution_work_bound
            or preparation.retained_bytes + direct_preparation.retained_bytes > preparation_reserve):
        raise ValueError("complete phase output lost shared raw geometry work")
    scales = lane.lane.scan_canvas.axis_scales
    initial = SourceScanGeometry.create(lane.source_scan_geometry.frame_spec,
        scale_authority=scales)

    size_reserved_bytes = 0
    # Every historical key remains in proofs. Only explicit native physical
    # refutations remove a common-output obligation; all unknowns still block.
    active = tuple(proof for proof in proofs if proof.physical_refutation is None)
    compartment = getattr(lane, 'native_aperture_compartments', None)
    compartment_width = None if compartment is None else compartment.width_evidence
    guarded = getattr(lane, 'guarded_raster_ordinals', None)
    if compartment_width is None and guarded is not None:
        compartment_width = guarded.width_evidence or guarded.terminal_width_evidence
    divider = getattr(lane, 'native_divider_ordinals', None)
    if compartment_width is None and divider is not None:
        compartment_width = divider.width_evidence
    optical = None if divider is None else divider.connected_optical
    rim = None if optical is None else optical.aperture_rim_height or optical.terminal_height or optical.strip_rim
    if getattr(optical, "profile_stock", None) is not None:
        rim = optical.profile_stock.height
    if isinstance(strip_scan(divider), TaperedScanProtection):
        rim = optical.tapered_stock.rim
    if isinstance(strip_scan(divider), ProjectedScanProtection):
        rim = strip_scan(divider)
    if rim is None:
        rim = independent_strip_height(divider)
    if divider is not None and divider.separated_scenes is not None:
        rim = divider.separated_scenes.rim
    if divider is not None and divider.bracketed_size is not None:
        rim = divider.bracketed_size.rim
    if divider is not None and divider.interior_size is not None:
        rim = divider.interior_size.rim
    if divider is not None and divider.transverse_size is not None:
        rim = divider.transverse_size.measured_transverse_rim
    raster = _coverage_stock(divider)
    if rim is None and raster is not None and any(m.raster_protection is not None for m in active):
        rim = raster.rim_height
    if (rim is None or rim.measured_height_px is None) and guarded is not None:
        rim = guarded.terminal_rim_height or guarded.aperture_rim_height
    compartment_height = None if rim is None or rim.measured_height_px is None else DirectFrameHeightObservation(
        rim.observation_ids, rim.measured_height_px)

    def source_size(members):
        nonlocal exceeded, size_reserved_bytes
        keys = tuple((proof.scope_id, proof.record_ordinal) for proof in members)
        ids = tuple(None if proof.placement is None else proof.placement.placement_id for proof in members)
        phases = tuple(proof.phase_assessment for proof in members)
        contexts = tuple(proof.cross_context for proof in members)
        if not members:
            size_reserved_bytes += 4096
            return prove_common_source_size(initial, (), (), (), (), ())
        originals = raster_original_widths(members)
        strip_heights = measured_strip_heights(members)
        work_bound = common_source_size_work_bound(phases, contexts, len(lane.phase_input.observations),
            compartment_width=compartment_width, original_widths=originals, strip_heights=strip_heights)
        size_bytes = 4096 + len(members) * 256 + 512 * max(
            (0 if phase is None else len(phase.best.role_bindings) // 2 for phase in phases), default=0)
        if compartment_width is not None:
            size_bytes += 512 * len(compartment_width.pairs)
        if (exceeded or units + work_bound > MAX_COMPLETE_PHASE_OUTPUT_WORK_UNITS
                or memory_limit is not None and retained_review_bytes + retained_bytes + preparation_reserve
                    + size_reserved_bytes + size_bytes > memory_limit):
            exceeded = True
            size_reserved_bytes += 4096 + len(members) * 256
            return unavailable_common_source_size(initial, keys, ids)
        size_reserved_bytes += size_bytes
        return prove_common_source_size(initial, keys, ids, phases, contexts, lane.phase_input.observations,
            compartment_width=compartment_width, compartment_height=compartment_height, original_widths=originals,
            strip_heights=strip_heights)

    size_proof = None if not proofs else source_size(active)
    scope_outputs = []
    common_work = partition_work + (0 if size_proof is None else size_proof.work_units)
    units += common_work - partition_work
    offset = 0
    for scope in scopes:
        members = tuple(proofs[offset:offset + len(scope.members)])
        offset += len(scope.members)
        if not members:
            continue
        refuted_keys = tuple((member.scope_id, member.record_ordinal) for member in members
                             if member.physical_refutation is not None)
        members = tuple(member for member in members if member.physical_refutation is None)
        size = source_size(members)
        units += size.work_units
        common_work += size.work_units
        window_storage = _common_window_storage_bound(members)
        if (exceeded or units > MAX_COMPLETE_PHASE_OUTPUT_WORK_UNITS or memory_limit is not None
                and retained_review_bytes + retained_bytes + preparation_reserve + size_reserved_bytes + window_storage > memory_limit):
            scope_windows, scope_failure, spent, overflow = (), "complete phase reconstruction work bound exceeded", 0, True
        else:
            scope_windows, scope_failure, spent, overflow = _common_member_windows(members, size,
                MAX_COMPLETE_PHASE_OUTPUT_WORK_UNITS - units)
        units += spent
        common_work += spent
        exceeded = exceeded or overflow
        if scope_windows:
            size_reserved_bytes += window_storage
        scope_outputs.append(PhaseScopeOutputProof(scope.scope_id, scope.template.count, size, scope_windows, scope_failure,
                                                  size.work_units + spent, refuted_keys))
    outputs = ()
    failure = None
    if not scopes or not proofs:
        failure = "registered phase member set is unavailable"
    elif (exceeded or memory_limit is not None and retained_review_bytes + retained_bytes
            + preparation_reserve + size_reserved_bytes + _common_window_storage_bound(active) > memory_limit):
        exceeded = True
        failure = "complete phase reconstruction work bound exceeded"
    elif any(proof.state != EvidenceState.SUPPORTED for proof in active):
        failure = "one or more complete phase members lack independent output qualification"
    else:
        outputs, failure, spent, overflow = _common_member_windows(active, size_proof,
            MAX_COMPLETE_PHASE_OUTPUT_WORK_UNITS - units)
        units += spent
        common_work += spent
        exceeded = exceeded or overflow
    retained = partition_bytes + sum(scope.retained_bytes for scope in scopes) + sum(
        _member_retained_bytes(proof, len(producer.input_fit.role_bindings))
        for proof, producer in zip(proofs, (m for scope in scopes for m in scope.members), strict=True))
    retained += _common_window_storage_bound(active) if outputs else 0
    retained += sum(4096 + len(scope.source_size_proof.member_keys) * 256
        + len(scope.source_size_proof.width_pairs) * 512
        + (0 if not scope.common_outputs else sum(4096 + 1024 * len(output.members)
            + 128 * sum(len(member.mandatory_source_footprint) for member in output.members)
            for output in scope.common_outputs))
        for scope in scope_outputs)
    retained += 0 if size_proof is None else 4096 + len(active) * 256 + len(size_proof.width_pairs) * 512
    peak = (retained + max((proof.work.peak_temporary_bytes for proof in proofs), default=0)
            + preparation.retained_bytes + direct_preparation.retained_bytes
            + (0 if photo_support_preparation is None else photo_support_preparation.retained_bytes)
            + (0 if geometry_memo is None else geometry_memo.reserved_bytes))
    return CompletePhaseOutputProof(scopes, tuple(proofs), outputs, failure, units, peak, exceeded,
                                   common_work_units=common_work, source_size_proof=size_proof,
                                   scope_outputs=tuple(scope_outputs))
