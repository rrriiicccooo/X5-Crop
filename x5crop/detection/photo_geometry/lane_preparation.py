"""Register candidate-independent measurements for one template lane."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from types import SimpleNamespace
import math

from ...configuration.model import DetectionConfiguration, ResolvedSlotCount
from ...domain import Box, EvidenceState, FiniteInterval, WorkspaceExtent
from ...formats import OUTPUT_PROTECTION_SPEC
from ..source_core import SourceLaneEvidence
from .axis_layout import axis_interval, coordinate_count, source_axes
from .corridors import (
    build_sequence_anchor_discovery_domain,
    build_top_bottom_search_corridors,
    registered_lane_measurement_queries,
    source_lane_box,
)
from .coarse_strip_support import observe_coarse_strip_support
from .coarse_native_association import associate_coarse_native_lines
from .native_trace_continuity import prepare_native_continuity, apply_native_continuity
from .template_coarse_sides import (
    coarse_enclosing_binding as _coarse_enclosing_binding,
    register_coarse_side_facts,
)
from .exterior_region_measurement import ExteriorRegionMeasurement
from .coarse_enclosing_model import CoarseSharedDirection
from .measurement_model import (
    PhotoBoundaryMeasurementField,
    PhotoBoundaryMeasurementSet,
    SequenceTransitionObservation,
)
from .model import BoundaryAxis, BoundaryRole, QueryPurpose
from .observations import build_sequence_edge_observations
from .aggregate_edge_support import (
    placement_sequence_edges_with_material_support,
    resolve_aggregate_edge_support,
    resolve_aggregate_separator_support,
)
from .outer_material import observe_outer_material_boundaries
from .native_aperture_compartments import close_native_aperture_compartments
from .native_aperture_leader_connection import registered_leading_band
from .native_aperture_raster import observe_native_raster_apertures
from .native_aperture_scene import observe_native_aperture_scenes
from .native_compartment_work import NativeCompartmentBudget, NativeCompartmentStage
from .native_film_material import observe_native_film_material, native_film_material_bands
from .native_leading_material import observe_native_leading_material
from .native_source_material_reference import measure_source_material_references
from .output_model import ResolvedOutputSlots, SharedStripDirection
from .profile_adapters import cross_profile_from_regions, sequence_profile_from_regions
from .registered_measurement import measure_registered_queries
from .transition_peak_validation import validate_peak_source_measurements
from .projection_snapshot_context import projection_snapshot_plan
from .template_projection_snapshots import ProjectionSnapshotCapture
from .sequence_edge_families import merge_sequence_edge_families
from .separator_observations import build_format_separator_bands, native_separator_core_reservation
from .observation_types import (
    BoundaryEdgeMeasurementBasis,
    SeparatorBandMeasurementBasis,
)
from .template_evidence import template_evidence_use_ledger
from .template_direct_role_authority import intrinsic_direct_role_authority_bases
from .template_photo_support import native_photo_support_role_facts
from .template_frame_width import (
    SourceFrameWidthAuthority,
    apply_placement_source_frame_width,
    calibrate_source_frame_width,
)
from .template_aspect_ratio import (
    apply_inferred_aperture_height,
    derive_aperture_aspect_ratio_authority,
)
from .template_runtime_model import (
    PreparedTemplateLane,
    RegisteredTemplateLane,
    TemplateMeasurementWorkReceipt,
    combined_measurement_peak,
    photo_frame_early_live_temporary_bytes,
    current_output_parent_live_temporary_bytes,
)
from .template_current_output import capture_initial_cross_source
from .native_separator_rails import attach_native_separator_bounds, prepare_registered_separator_rails
from .sequence_connections import (prepare_sequence_connections, apply_sequence_connections,
                                   sequence_connection_persistent_input_bound)
from .sequence_polarity_views import prepare_sequence_polarity_views
from .aggregate_edge_work import aggregate_edge_retained_byte_bound, aggregate_edge_value_visit_bound
from .template_measurement_plan import compile_template_measurement_plan
from .template_registration import (
    RegisteredCrossEvidence,
    project_cross_solver_bindings,
    register_cross_evidence,
    register_cross_membership,
    apply_coherent_cross_roles,
    cross_registration_retained_byte_bound,
    cross_membership_storage_bound,
    local_cross_refinement_seeds,
    register_template_local_cross_refinements,
    apply_native_photo_domain_support,
    native_position_projection_work_bound,
)
from .template_cross import calibrate_source_frame_height, fit_template_cross
from .template_common_output import CompleteCrossHeightCalibration, complete_cross_height_calibration
from .template_cross_model import TemplateCrossInput, CrossFitCompetition, CrossRoleBinding, CrossBoundaryFamilyUse
from .template_photo_frame_collection import (
    photo_frame_registration_budget, register_photo_frame_cross_stage,
    photo_frame_following_support_memory_bound, photo_frame_interpretation_scope,
)
from .template_family_membership import MAXIMUM_MEMBERSHIP_VISITS
from .template_contact import observe_contact_edges
from .template_overlap import observe_overlap_edge_pairs
from .template_model import (
    SequenceFit,
    TemplateSpec,
    SourceFrameWidthAuthorityBasis,
    template_role_refinement_radius_px,
)
from .template_phase import (
    account_prior_phase_fit,
    finalize_template_phase_candidate,
    fit_template_phase_candidate_with_adjacency_relations,
)
from .template_phase_competition import fit_template_phase
from .template_phase_refinement import refine_template_phase_with_source_frame_width
from .template_phase_model import (
    GlobalLatticeAuthorityEvidence,
    PhaseFailureKind,
    PhaseFitStatus,
    PhaseFitResult,
    TemplatePhaseCandidateCompetition,
    TemplatePhaseInput,
)
from .template_source_domain import PhaseSourceDomain
from .template_pitch import (
    TemplatePitchCalibration,
    calibrate_template_source_pitch,
    close_separator_phase_hypothesis,
    resolve_separator_pitch_hypothesis,
)
from .template_placement import (
    resolved_cross_support_domains_px,
    retained_cross_support_domain_groups_px,
    review_cross_support_domain_groups_px,
)
from .source_geometry import SourceScanGeometry
from .transition_tracking import (
    track_broad_material_transition_regions,
    track_cross_height_transition_regions,
    track_side_transition_regions,
)



def _shared_direction_from_coarse(
    direction: CoarseSharedDirection | None,
) -> SharedStripDirection | None:
    if direction is None:
        return None
    return SharedStripDirection(
        direction_id=direction.direction_id,
        selected_observation_ids=direction.observation_ids,
        full_angle_interval_degrees=(
            direction.full_direction_interval_degrees
        ),
        observed_angle_interval_degrees=(
            direction.observed_direction_interval_degrees
        ),
        canonical_angle_degrees=direction.canonical_direction_degrees,
    )


def _enclosing_support_for_canonical_height(
    enclosing,
    canonical_height_px: float,
):
    """Keep coarse output support only when final fixed H authorizes it."""

    if not math.isfinite(canonical_height_px) or canonical_height_px <= 0.0:
        raise ValueError("canonical fixed height must be positive")
    if enclosing is None:
        return None
    span = enclosing.observed_span_px
    if (
        span.minimum <= canonical_height_px
        or span.maximum
        > (
            OUTPUT_PROTECTION_SPEC.maximum_enclosing_support_height_ratio
            * canonical_height_px
        )
    ):
        return None
    return enclosing


@dataclass(frozen=True)
class TemplateCrossContext:
    """One sequence interpretation's own H, registration and Cross result."""

    source_scan_geometry: SourceScanGeometry
    cross_input: TemplateCrossInput
    registration: RegisteredCrossEvidence
    competition: CrossFitCompetition
    top_bindings: tuple[CrossRoleBinding, ...]
    bottom_bindings: tuple[CrossRoleBinding, ...]
    initial_source_scan_geometry: SourceScanGeometry
    source_frame_width_authority: SourceFrameWidthAuthority
    source_width_fit: SequenceFit | None
    independent_member_context: bool
    phase_competition: PhaseFitResult
    complete_height_calibration: CompleteCrossHeightCalibration | None = None

    def __post_init__(self) -> None:
        photo_fit = (self.source_width_fit if self.independent_member_context
            else self.phase_competition.best if self.phase_competition.status == PhaseFitStatus.RESOLVED else None)
        if any(binding.photo_domain_support is not None and (photo_fit is None
                or not binding.photo_domain_support.matches_sequence(photo_fit))
               for binding in (*self.top_bindings,*self.bottom_bindings)):
            raise ValueError('Cross context borrowed another member\'s native photo domains')
        if (self.independent_member_context and self.source_frame_width_authority.state.value == "supported"
                and (self.source_width_fit is None
                     or not self.source_frame_width_authority.matches_placement(self.source_width_fit))):
            raise ValueError("Cross context borrowed another member's W")
        initial = self.initial_source_scan_geometry
        if (self.cross_input.fixed_height_px != initial.height_state.extent_projection_px()
                or self.cross_input.canonical_fixed_height_px != initial.height_state.extent_projection_px().center):
            raise ValueError("Cross context lost its independent initial H")
        if self.independent_member_context and self.cross_input.scan_rail_witness is not None:
            raise ValueError('independent phase member borrowed global scanner contacts')
        expected = calibrate_source_frame_height(apply_inferred_aperture_height(
            initial, self.competition.aperture_aspect_ratio_authority), self.competition,
            self.cross_input.scan_rail_witness)
        if self.complete_height_calibration is not None:
            if self.independent_member_context:
                raise ValueError("an independent phase member cannot calibrate another competition's H")
            proof = complete_cross_height_calibration(expected, phase=self.phase_competition,
                cross=self.competition, registration=self.registration.work_receipt,
                observations=self.registration.observations, cross_input=self.cross_input)
            if proof != self.complete_height_calibration:
                raise ValueError("Cross context lost its complete alternative height proof")
            expected = proof.source_geometry
        if replace(expected, geometry_id=self.source_scan_geometry.geometry_id) != self.source_scan_geometry:
            raise ValueError("Cross context H does not follow its own Cross authority")


class CrossProjectionWorkBoundError(ValueError):
    """The complete native projection plan exceeds the caller's work pool."""


@dataclass
class CrossContextWork:
    """One context's completed local work, retained even if later checks fail."""

    call_count: int = field(default=0, init=False)
    vertex_count: int = field(default=0, init=False)
    fit_attempt_count: int = field(default=0, init=False)
    event_count: int = field(default=0, init=False)
    scope_count: int = field(default=0, init=False)
    trace_count: int = field(default=0, init=False)
    projection_preflight_binding_count: int = field(default=0, init=False)
    photo_support_role_check_bound: int = field(default=0, init=False)
    recorded: bool = field(default=False, init=False)

    @property
    def work_units(self) -> int:
        return native_position_projection_work_bound(self.call_count, self.vertex_count)

    def record_delta(self, before: RegisteredCrossEvidence, after: RegisteredCrossEvidence) -> None:
        calls = after.native_position_projection_count - before.native_position_projection_count
        vertices = after.native_position_projection_vertex_count - before.native_position_projection_vertex_count
        first, last = before.work_receipt, after.work_receipt
        fits = last.fit_attempt_count-first.fit_attempt_count
        events = last.constrained_fit_event_count-first.constrained_fit_event_count
        scopes = last.local_refinement_scope_count-first.local_refinement_scope_count
        traces = (sum(len(scope.trace_selections) for scope in last.local_refinement_scopes)
                  -sum(len(scope.trace_selections) for scope in first.local_refinement_scopes))
        if self.recorded or min(calls,vertices,fits,events,scopes,traces) < 0:
            raise ValueError('native Cross projection recorder changed its single original prefix')
        self.call_count, self.vertex_count, self.recorded = calls, vertices, True
        self.fit_attempt_count, self.event_count = fits, events
        self.scope_count, self.trace_count = scopes, traces


def _checked_phase_cross_support(
    phase: PhaseFitResult,
) -> tuple[PhaseFitResult, tuple[tuple[FiniteInterval, ...], ...]]:
    """Validate the original phase's realized support before Cross registration."""
    try:
        return phase, retained_cross_support_domain_groups_px(phase)
    except ValueError as error:
        if phase.status == PhaseFitStatus.RESOLVED:
            phase = replace(phase, status=PhaseFitStatus.UNRESOLVED,
                ambiguity_reason=str(error), failure_kind=PhaseFailureKind.CROSS_SUPPORT_DOMAIN_UNAVAILABLE,
                winner_basis=None)
        return phase, ()


def prepare_template_cross_context(
    registered: RegisteredTemplateLane,
    base: RegisteredCrossEvidence,
    *,
    template: TemplateSpec,
    phase: PhaseFitResult,
    source_geometry: SourceScanGeometry,
    source_frame_width_authority: SourceFrameWidthAuthority,
    sequence_fits: tuple[SequenceFit, ...] | None = None,
    coarse_geometry_preparation=None,
    source_extent: WorkspaceExtent | None = None,
    photo_support_maximum_temporary_bytes: int | None = None,
    photo_support_maximum_work_units: int | None = None,
    context_work: CrossContextWork | None = None,
    photo_support_preparation=None,
    local_cross_refinement_cache=None,
    phase_member_key=None,
) -> TemplateCrossContext:
    """Compile the same canonical Cross path for each supplied role mapping.

    Only the candidate-independent base registration is reusable. Local H
    windows, longitudinal domains, coarse classification and aspect authority
    are rebuilt from this interpretation's own W and initial source H.
    """

    if context_work is not None and not isinstance(context_work, CrossContextWork):
        raise TypeError('Cross context requires its typed local projection recorder')
    if context_work is not None and (
        context_work.recorded or context_work.projection_preflight_binding_count
        or context_work.photo_support_role_check_bound
    ):
        raise ValueError('Cross context cannot reuse a local projection recorder with recorded work')
    if (isinstance(base,RegisteredCrossEvidence) and base.membership_receipt is not None
            and base.membership_receipt.native_fit_prefix is not None):
        raise ValueError('global Cross context cannot borrow native Frame fit credit')
    base = apply_native_continuity(base, registered.native_continuity)
    if sequence_fits is not None:
        domains = tuple(resolved_cross_support_domains_px(fit) for fit in sequence_fits)
    else:
        phase, domains = _checked_phase_cross_support(phase)
    top_measurement = next(item for item in registered.measurement_sets
                           if item.query.purpose == QueryPurpose.TOP_CORRIDOR)
    bottom_measurement = next(item for item in registered.measurement_sets
                              if item.query.purpose == QueryPurpose.BOTTOM_CORRIDOR)
    seeds = None
    photo_units = photo_support_maximum_work_units
    if photo_units is not None:
        if type(photo_units) is not int or photo_units < 0:
            raise ValueError('Cross context requires a nonnegative complete work bound')
        if domains:
            binding_count = len(base.top_bindings) + len(base.bottom_bindings)
            if binding_count > photo_units:
                raise CrossProjectionWorkBoundError('native Cross local anchor preflight work bound exceeded')
            seeds = local_cross_refinement_seeds(base.top_bindings, base.bottom_bindings)
            if context_work is not None:
                context_work.projection_preflight_binding_count = binding_count
            photo_units -= binding_count
            # Each eligible side can start at most one fit. The opposite query
            # contributes at most one selected peak per original trace.
            top_count = sum(seed.role == BoundaryRole.TOP for seed in seeds)
            bottom_count = len(seeds) - top_count
            vertices = top_count * (4 + 2 * len(bottom_measurement.query.trace_positions_px))
            vertices += bottom_count * (4 + 2 * len(top_measurement.query.trace_positions_px))
            if native_position_projection_work_bound(len(seeds), vertices) > photo_units:
                raise CrossProjectionWorkBoundError('complete native Cross projection work bound exceeded')
    scales = registered.lane.scan_canvas.axis_scales
    if scales is None:
        raise ValueError("Cross context requires scan-canvas axis scales")
    fixed_height = source_geometry.height_state.extent_projection_px()
    canonical_height = fixed_height.center
    from .native_cross_stock import stock_cross_traces
    from .native_scan_rail_height import global_scan_rail_witness
    stock = stock_cross_traces(getattr(registered, 'native_divider_ordinals', None))
    direction = _shared_direction_from_coarse(registered.coarse_support.shared_direction)
    cross = register_template_local_cross_refinements(
        base, top_measurement=top_measurement, bottom_measurement=bottom_measurement,
        width_axis=registered.width_axis, height_axis=registered.height_axis,
        height_scale_px_per_mm=scales.height_axis_px_per_mm,
        lane_reference_trace_px=registered.width_authority_px.center,
        fixed_height_px=fixed_height, canonical_height_px=canonical_height,
        longitudinal_support_domain_groups_px=domains,
        seed_bindings=seeds, refinement_cache=local_cross_refinement_cache,
        stock_cross_traces=stock, source_direction=direction,
    )
    if context_work is not None:
        context_work.record_delta(base, cross)
    photo_fit = (phase.best if sequence_fits is None and phase.status == PhaseFitStatus.RESOLVED
        else sequence_fits[0] if sequence_fits is not None and len(sequence_fits) == 1
             and phase.best == sequence_fits[0] else None)
    if source_extent is not None and photo_fit is not None:
        from .template_measurement_plan_model import (
            MAXIMUM_PEAK_TEMPORARY_BYTES_PER_SOURCE_PIXEL,
            MAXIMUM_PEAK_TEMPORARY_FIXED_ALLOWANCE_BYTES,
        )
        work_box = registered.lane.domain.work_box
        photo_memory = (MAXIMUM_PEAK_TEMPORARY_BYTES_PER_SOURCE_PIXEL
            *work_box.width*work_box.height+MAXIMUM_PEAK_TEMPORARY_FIXED_ALLOWANCE_BYTES)
        if photo_support_maximum_temporary_bytes is not None:
            if type(photo_support_maximum_temporary_bytes) is not int or photo_support_maximum_temporary_bytes < 0:
                raise ValueError('photo-local support requires a nonnegative whole-batch memory bound')
            photo_memory = min(photo_memory,photo_support_maximum_temporary_bytes)
        if photo_units is not None:
            before,after = base.work_receipt,cross.work_receipt
            projection_work = (after.native_position_projection_work_bound
                               - before.native_position_projection_work_bound)
            if projection_work < 0:
                raise ValueError('local Cross projection work lost its original prefix')
            local_units = (max(0,after.fit_attempt_count-before.fit_attempt_count)
                +max(0,after.constrained_fit_event_count-before.constrained_fit_event_count)
                +projection_work
                +after.local_refinement_scope_count-before.local_refinement_scope_count
                +sum(len(scope.trace_selections) for scope in after.local_refinement_scopes)
                -sum(len(scope.trace_selections) for scope in before.local_refinement_scopes))
            photo_units = max(0,photo_units-local_units)
        direct = phase.direct_role_binding_authority
        plan_photo_support = True
        if context_work is not None and photo_units is not None and direct is not None:
            # The historical audit may reject this optional stage by its role
            # facts alone. Reserve that entire scan before planning any raw data.
            role_check_bound = (
                1 + 6 * len(photo_fit.role_bindings) + len(direct.facts)
                + len(photo_fit.adjacency_relations)
            )
            if photo_units < role_check_bound:
                plan_photo_support = False
            else:
                context_work.photo_support_role_check_bound = role_check_bound
                photo_units -= role_check_bound
                plan_photo_support = bool(native_photo_support_role_facts(photo_fit, direct))
        if plan_photo_support:
            cross = apply_native_photo_domain_support(cross, fit=photo_fit,
                direct=direct, sequence_edges=registered.sequence_edges,
                top_measurement=top_measurement, bottom_measurement=bottom_measurement,
                source_extent=source_extent, width_axis=registered.width_axis,
                maximum_assessments=registered.measurement_plan.cross_bounds.max_compatible_pairs,
                maximum_temporary_bytes=photo_memory, maximum_work_units=photo_units,
                preparation=photo_support_preparation, member_key=phase_member_key)
    enclosing = _enclosing_support_for_canonical_height(
        registered.coarse_support.enclosing_support, canonical_height,
    )
    pair_id = "" if enclosing is None else (
        f"coarse-enclosing-pair:{enclosing.minimum_track.observation_id}:"
        f"{enclosing.maximum_track.observation_id}"
    )
    coarse_top = () if enclosing is None else (
        _coarse_enclosing_binding(enclosing.minimum_track, BoundaryRole.TOP, pair_id=pair_id),
    )
    coarse_bottom = () if enclosing is None else (
        _coarse_enclosing_binding(enclosing.maximum_track, BoundaryRole.BOTTOM, pair_id=pair_id),
    )
    constraints = {proof.coarse_track.observation_id: proof.constraint
                   for proof in registered.coarse_native_associations}
    coarse_top = tuple(replace(binding, coarse_native_constraint=constraints.get(binding.observation_id))
                       for binding in coarse_top)
    coarse_bottom = tuple(replace(binding, coarse_native_constraint=constraints.get(binding.observation_id))
                          for binding in coarse_bottom)
    fitted_count = len(project_cross_solver_bindings((
        *cross.top_bindings, *cross.bottom_bindings, *coarse_top, *coarse_bottom,
    )))
    plan = registered.measurement_plan
    native_top, native_bottom, coarse_registration = register_coarse_side_facts(
        registered.coarse_support.enclosing_side_facts,
        remaining_bound=max(0, plan.cross_bounds.max_fitted_observations - fitted_count),
        geometry_preparation=coarse_geometry_preparation,
    )
    top_bindings = (*cross.top_bindings, *coarse_top, *native_top)
    bottom_bindings = (*cross.bottom_bindings, *coarse_bottom, *native_bottom)
    solver_top = project_cross_solver_bindings(top_bindings)
    solver_bottom = project_cross_solver_bindings(bottom_bindings)
    inputs = TemplateCrossInput(
        template=template, fixed_height_px=fixed_height,
        canonical_fixed_height_px=canonical_height,
        lane_reference_trace_px=registered.width_authority_px.center,
        source_direction=direction,
        registered_trace_coordinates_px=top_measurement.query.trace_positions_px,
        stock_cross_traces=stock,
        scan_rail_witness=global_scan_rail_witness(getattr(registered, 'native_divider_ordinals', None),
            sequence_fits is None and phase.status == PhaseFitStatus.RESOLVED),
        longitudinal_support_domain_groups_px=domains,
        review_support_domain_groups_px=review_cross_support_domain_groups_px(phase),
        top_bindings=solver_top, bottom_bindings=solver_bottom,
        boundary_axis=registered.height_axis,
        maximum_registered_runs_per_role=plan.cross_bounds.max_registered_runs_per_role,
        maximum_fitted_observations=plan.cross_bounds.max_fitted_observations,
        maximum_compatible_pairs=plan.cross_bounds.max_compatible_pairs,
        maximum_evaluated_fits=plan.cross_bounds.max_evaluated_fits,
        registered_top_run_count=cross.registered_top_run_count,
        registered_bottom_run_count=cross.registered_bottom_run_count,
        fitted_observation_count=len(solver_top) + len(solver_bottom),
        coarse_side_registration=coarse_registration,
        aperture_aspect_ratio_authority=derive_aperture_aspect_ratio_authority(
            source_geometry, source_frame_width_authority,
        ),
        photo_support_role_observation_ids=(tuple(binding.observation_id for binding in photo_fit.role_bindings)
            if photo_fit is not None and any(binding.photo_domain_support is not None
                for binding in (*solver_top,*solver_bottom)) else ()),
        coherent_role_work_bound_exceeded=(cross.coherent_role_work is not None
            and cross.coherent_role_work.bound_exceeded),
    )
    initial_source = source_geometry
    competition = fit_template_cross(inputs, coarse_geometry_preparation=coarse_geometry_preparation)
    source_geometry = apply_inferred_aperture_height(
        source_geometry, competition.aperture_aspect_ratio_authority,
    )
    source_geometry = calibrate_source_frame_height(source_geometry, competition, inputs.scan_rail_witness)
    height_calibration = None if sequence_fits is not None else complete_cross_height_calibration(
        source_geometry, phase=phase, cross=competition, registration=cross.work_receipt,
        observations=cross.observations, cross_input=inputs)
    if height_calibration is not None:
        source_geometry = height_calibration.source_geometry
    return TemplateCrossContext(source_geometry, inputs, cross, competition,
                                top_bindings, bottom_bindings, initial_source,
                                source_frame_width_authority, phase.best, sequence_fits is not None, phase,
                                height_calibration)


def _profile_capacity(
    configuration: DetectionConfiguration,
    lane: SourceLaneEvidence,
) -> int:
    profile = lane.scan_canvas.selected_profile
    if profile is None:
        return 0
    return configuration.physical_spec.holder_full_count(profile.profile_id) or 0


def lane_measurement_capacity(
    configuration: DetectionConfiguration,
    lanes: tuple[SourceLaneEvidence, ...],
    lane: SourceLaneEvidence,
) -> int:
    capacity = _profile_capacity(configuration, lane)
    if configuration.physical_spec.layout.kind == "dual_lane":
        if not lanes or capacity % len(lanes):
            return 0
        return capacity // len(lanes)
    return capacity


def resolve_output_slots(
    configuration: DetectionConfiguration,
    lanes: tuple[SourceLaneEvidence, ...],
    resolved_slot_count: ResolvedSlotCount | None,
) -> ResolvedOutputSlots | None:
    if not lanes or resolved_slot_count is None:
        return None
    requested = resolved_slot_count.output_count
    if configuration.physical_spec.layout.kind == "dual_lane":
        capacity = _profile_capacity(configuration, lanes[0])
        if requested != capacity or requested % len(lanes):
            return None
        return ResolvedOutputSlots(tuple(requested // len(lanes) for _lane in lanes))
    capacity = _profile_capacity(configuration, lanes[0])
    if requested <= 0 or requested > capacity:
        return None
    return ResolvedOutputSlots((requested,))


def _physical_transition_regions(
    measurement_sets: tuple[PhotoBoundaryMeasurementSet, ...],
    *,
    reference_trace_px: float,
    boundary_axis_scale_px_per_mm,
    minimum_independent_support_regions: int = 2,
):
    retained = {}
    for measurement_set in measurement_sets:
        values = track_side_transition_regions(
            (measurement_set,),
            reference_trace_px=reference_trace_px,
            boundary_axis_scale_px_per_mm=boundary_axis_scale_px_per_mm,
            minimum_independent_support_regions=(
                minimum_independent_support_regions
            ),
        )
        retained.update({item.region_id: item for item in values})
    return tuple(
        sorted(
            retained.values(),
            key=lambda item: (
                item.position_interval_px.center,
                item.region_id,
            ),
        )
    )


def _physical_cross_height_regions(
    measurement_sets: tuple[PhotoBoundaryMeasurementSet, ...],
    *,
    reference_trace_px: float,
    boundary_axis_scale_px_per_mm,
):
    retained = {}
    for measurement_set in measurement_sets:
        values = track_cross_height_transition_regions(
            (measurement_set,),
            reference_trace_px=reference_trace_px,
            boundary_axis_scale_px_per_mm=boundary_axis_scale_px_per_mm,
        )
        retained.update({item.region_id: item for item in values})
    return tuple(
        sorted(
            retained.values(),
            key=lambda item: (
                item.position_interval_px.center,
                item.region_id,
            ),
        )
    )


def _physical_broad_material_regions(
    measurement_sets: tuple[PhotoBoundaryMeasurementSet, ...],
    *,
    reference_trace_px: float,
    boundary_axis_scale_px_per_mm,
):
    retained = {}
    for measurement_set in measurement_sets:
        values = track_broad_material_transition_regions(
            (measurement_set,),
            reference_trace_px=reference_trace_px,
            boundary_axis_scale_px_per_mm=boundary_axis_scale_px_per_mm,
        )
        retained.update({item.region_id: item for item in values})
    return tuple(
        sorted(
            retained.values(),
            key=lambda item: (
                item.position_interval_px.center,
                item.region_id,
            ),
        )
    )


def _phase_source_domain(
    field: PhotoBoundaryMeasurementField,
    lane: SourceLaneEvidence,
    *,
    layout: str,
) -> PhaseSourceDomain:
    if not isinstance(field, PhotoBoundaryMeasurementField):
        raise TypeError("phase source domain requires the canonical measurement field")
    width_axis = source_axes(layout)[0]
    scales = lane.scan_canvas.axis_scales
    if (
        field.layout != layout
        or lane.domain.source_axis_long != width_axis.value
        or scales is None
        or scales.source_width_axis != width_axis.value
    ):
        raise ValueError("phase source domain axis differs from its registered lane")
    long_axis = lane.scan_canvas.observed_long_axis_px
    short_axis = lane.scan_canvas.observed_short_axis_px
    canvas_extent = (
        WorkspaceExtent(long_axis, short_axis)
        if layout == "horizontal"
        else WorkspaceExtent(short_axis, long_axis)
    )
    if canvas_extent != field.source_extent:
        raise ValueError("phase scan canvas differs from the canonical TIFF extent")
    return PhaseSourceDomain(
        lane_id=lane.domain.lane_id,
        sampling_authority_box=source_lane_box(lane, layout),
        source_extent=field.source_extent,
        width_axis=width_axis,
    )


def prepare_template_lane(
    field: PhotoBoundaryMeasurementField,
    lane: SourceLaneEvidence,
    *,
    layout: str,
    output_slot_count: int,
    measurement_slot_count: int,
    configuration: DetectionConfiguration,
    content_observations=None,
) -> PreparedTemplateLane:
    """Measure every finite corridor once before fitting any template."""

    width_axis, height_axis = source_axes(layout)
    authority = source_lane_box(lane, layout)
    width_authority = axis_interval(authority, width_axis)
    height_authority = axis_interval(authority, height_axis)
    phase_source_domain = _phase_source_domain(field, lane, layout=layout)
    scales = lane.scan_canvas.axis_scales
    if scales is None:
        raise ValueError("template registration requires scan-canvas scales")
    source_geometry = SourceScanGeometry.create(
        configuration.physical_spec.frame,
        scale_authority=scales,
    )
    holder_full_count = _profile_capacity(configuration, lane)
    measurement_plan = compile_template_measurement_plan(
        format_spec=configuration.physical_spec,
        frame_spec=configuration.physical_spec.frame,
        count=output_slot_count,
        full_count=measurement_slot_count,
        holder_full_count=holder_full_count,
        lane_authority=lane.domain,
        layout=layout,
        scale_authority=scales,
    )
    exterior_region_measurement = ExteriorRegionMeasurement.not_requested(measurement_plan.exterior_region_query)
    coarse_support, coarse_measurement_sets = observe_coarse_strip_support(
        field,
        lane,
        layout=layout,
        measurement_plan=measurement_plan,
    )
    top_corridor, bottom_corridor = build_top_bottom_search_corridors(
        lane,
        layout=layout,
        measurement_plan=measurement_plan,
        coarse_support=coarse_support,
    )
    anchor_domain = build_sequence_anchor_discovery_domain(
        lane,
        layout=layout,
        measurement_plan=measurement_plan,
        coarse_support=coarse_support,
    )
    queries = registered_lane_measurement_queries(
        lane,
        layout=layout,
        top_corridor=top_corridor,
        bottom_corridor=bottom_corridor,
        anchor_domain=anchor_domain,
        measurement_plan=measurement_plan,
        registration_start=len(coarse_measurement_sets),
    )
    all_queries = tuple(
        item.query for item in coarse_measurement_sets
    ) + queries
    measurement_plan.validate_execution(
        registered_query_count=len(all_queries),
        trace_position_count=sum(
            len(query.trace_positions_px) for query in all_queries
        ),
        coordinate_sample_count=sum(
            max(1, int(math.ceil(interval.width)) + 1)
            for query in all_queries
            for interval in query.search_intervals_px
        ),
    )
    precision_measurement_sets = measure_registered_queries(
        field,
        queries,
        registration_start=len(coarse_measurement_sets),
        existing_pixel_query_count=sum(m.coverage.pixel_query_count for m in coarse_measurement_sets),
        max_pixel_query_count=measurement_plan.pixel_bounds.max_pixel_queries,
        max_peak_temporary_bytes=measurement_plan.pixel_bounds.max_peak_temporary_bytes,
        existing_peak_source_retained_bytes=sum(m.coverage.retained_bytes for m in coarse_measurement_sets),
        existing_peak_source_value_visit_bound=sum(m.coverage.peak_source_value_visit_bound
            + m.coverage.native_texture_value_visit_bound for m in coarse_measurement_sets),
    )
    measurement_sets = (*coarse_measurement_sets, *precision_measurement_sets)
    (top_measurement,) = tuple(
        item for item in precision_measurement_sets
        if item.query.purpose == QueryPurpose.TOP_CORRIDOR
    )
    (bottom_measurement,) = tuple(
        item for item in precision_measurement_sets
        if item.query.purpose == QueryPurpose.BOTTOM_CORRIDOR
    )
    (sequence_baseline,) = tuple(
        item for item in precision_measurement_sets
        if item.query.purpose == QueryPurpose.SEQUENCE_BASELINE
    )
    sequence_measurement_sets = tuple(
        item for item in precision_measurement_sets
        if item.query.purpose == QueryPurpose.SEQUENCE_ANCHOR_WINDOW
    )
    transition_by_id: dict[str, SequenceTransitionObservation] = {
        str(item.transition_id): item
        for measurement_set in measurement_sets
        for item in (
            *measurement_set.transitions,
            *measurement_set.cross_height_transitions,
            *measurement_set.broad_material_transitions,
        )
    }
    side_regions = _physical_transition_regions(
        sequence_measurement_sets,
        reference_trace_px=height_authority.center,
        boundary_axis_scale_px_per_mm=scales.width_axis_px_per_mm,
    )
    cross_height_regions = _physical_cross_height_regions(
        sequence_measurement_sets,
        reference_trace_px=height_authority.center,
        boundary_axis_scale_px_per_mm=scales.width_axis_px_per_mm,
    )
    broad_material_regions = _physical_broad_material_regions(
        sequence_measurement_sets,
        reference_trace_px=height_authority.center,
        boundary_axis_scale_px_per_mm=scales.width_axis_px_per_mm,
    )
    top_regions = _physical_transition_regions(
        (top_measurement,),
        reference_trace_px=width_authority.center,
        boundary_axis_scale_px_per_mm=scales.height_axis_px_per_mm,
        minimum_independent_support_regions=1,
    )
    bottom_regions = _physical_transition_regions(
        (bottom_measurement,),
        reference_trace_px=width_authority.center,
        boundary_axis_scale_px_per_mm=scales.height_axis_px_per_mm,
        minimum_independent_support_regions=1,
    )
    direct_sequence_profile = sequence_profile_from_regions(
        side_regions,
        coordinate_count=coordinate_count(width_authority),
        transition_by_id=transition_by_id,
    )
    direct_sequence_profile = merge_sequence_edge_families(
        direct_sequence_profile,
        transition_by_id,
        reference_trace_px=height_authority.center,
        boundary_axis_scale_px_per_mm=scales.width_axis_px_per_mm,
    )
    cross_height_profile = sequence_profile_from_regions(
        cross_height_regions,
        coordinate_count=coordinate_count(width_authority),
        transition_by_id=transition_by_id,
    )
    cross_height_profile = merge_sequence_edge_families(
        cross_height_profile,
        transition_by_id,
        reference_trace_px=height_authority.center,
        boundary_axis_scale_px_per_mm=scales.width_axis_px_per_mm,
    )
    broad_material_profile = sequence_profile_from_regions(
        broad_material_regions,
        coordinate_count=coordinate_count(width_authority),
        transition_by_id=transition_by_id,
    )
    broad_material_profile = merge_sequence_edge_families(
        broad_material_profile,
        transition_by_id,
        reference_trace_px=height_authority.center,
        boundary_axis_scale_px_per_mm=scales.width_axis_px_per_mm,
    )
    cross_profile = cross_profile_from_regions(
        top_regions,
        bottom_regions,
        coordinate_count=coordinate_count(height_authority),
        transition_by_id=transition_by_id,
    )
    direct_sequence_edges = build_sequence_edge_observations(
        direct_sequence_profile,
        transition_by_id,
        queried_trace_coordinates_px=direct_sequence_profile.trace_coordinates_px,
        reference_trace_px=height_authority.center,
        boundary_axis_scale_px_per_mm=scales.width_axis_px_per_mm,
        measurement_basis=BoundaryEdgeMeasurementBasis.DIRECT_TRACE,
    )
    cross_height_edges = build_sequence_edge_observations(
        cross_height_profile,
        transition_by_id,
        queried_trace_coordinates_px=cross_height_profile.trace_coordinates_px,
        reference_trace_px=height_authority.center,
        boundary_axis_scale_px_per_mm=scales.width_axis_px_per_mm,
        measurement_basis=(
            BoundaryEdgeMeasurementBasis.CROSS_HEIGHT_AGGREGATE
        ),
    )
    broad_material_edges = build_sequence_edge_observations(
        broad_material_profile,
        transition_by_id,
        queried_trace_coordinates_px=sequence_baseline.query.trace_positions_px,
        reference_trace_px=height_authority.center,
        boundary_axis_scale_px_per_mm=scales.width_axis_px_per_mm,
        measurement_basis=(
            BoundaryEdgeMeasurementBasis.BROAD_MATERIAL_TRACE
        ),
    )
    coverage = tuple(item.coverage for item in measurement_sets)
    original_pixels = sum(item.pixel_query_count for item in coverage)
    polarity_views = prepare_sequence_polarity_views(
        sequence_measurement_sets, side_regions, direct_sequence_profile, direct_sequence_edges,
        reference_trace_px=height_authority.center,
        boundary_axis_scale_px_per_mm=scales.width_axis_px_per_mm,
        maximum_value_visits=max(0, measurement_plan.pixel_bounds.max_pixel_queries
            - original_pixels - sum(item.value_visit_bound for item in coverage)),
        maximum_temporary_bytes=measurement_plan.pixel_bounds.max_peak_temporary_bytes,
        persistent_input_bytes=sequence_connection_persistent_input_bound(measurement_sets,
            len(direct_sequence_edges) + len(cross_height_edges) + len(broad_material_edges),
            measurement_plan.exterior_region_query.work_box.height),
        normalization_baseline=sequence_baseline, field=field)
    side_regions = polarity_views.side_regions
    direct_sequence_profile = polarity_views.sequence_profile
    direct_sequence_edges = polarity_views.sequence_edges
    polarity_work = polarity_views.proof.work
    aggregate_source_values = max(0, measurement_plan.pixel_bounds.max_pixel_queries
        - original_pixels - sum(item.value_visit_bound for item in coverage) - polarity_work.value_visit_bound)
    aggregate_source_memory = polarity_work.persistent_input_bytes + polarity_work.retained_bytes
    cross_resolution = resolve_aggregate_edge_support(
        direct_sequence_edges,
        cross_height_edges,
        transition_by_id,
        registered_trace_lattice=(
            sequence_baseline.query.trace_positions_px
        ),
        aggregate_basis=(
            BoundaryEdgeMeasurementBasis.CROSS_HEIGHT_AGGREGATE
        ),
        bind_direct_edge=True,
        maximum_value_visits=aggregate_source_values,
        maximum_temporary_bytes=measurement_plan.pixel_bounds.max_peak_temporary_bytes,
        persistent_input_bytes=aggregate_source_memory,
    )
    broad_resolution = resolve_aggregate_edge_support(
        cross_resolution.edges,
        broad_material_edges,
        transition_by_id,
        registered_trace_lattice=(
            sequence_baseline.query.trace_positions_px
        ),
        aggregate_basis=(
            BoundaryEdgeMeasurementBasis.BROAD_MATERIAL_TRACE
        ),
        bind_direct_edge=False,
        maximum_value_visits=max(0, aggregate_source_values - cross_resolution.work.value_visit_bound),
        maximum_temporary_bytes=measurement_plan.pixel_bounds.max_peak_temporary_bytes,
        persistent_input_bytes=aggregate_source_memory + cross_resolution.work.retained_byte_bound,
        registered_measurements=sequence_measurement_sets,
    )
    aggregate_work = (cross_resolution.work, broad_resolution.work)
    aggregate_values = aggregate_edge_value_visit_bound(aggregate_work)
    aggregate_retained = aggregate_edge_retained_byte_bound(aggregate_work)
    separator_core_work = native_separator_core_reservation(direct_sequence_profile,
        axis_length=(field.source_extent.width if width_axis == BoundaryAxis.X else field.source_extent.height),
        maximum_value_visits=max(0, aggregate_source_values - aggregate_values),
        available_temporary_bytes=max(0, measurement_plan.pixel_bounds.max_peak_temporary_bytes
            - max(max(item.peak_temporary_bytes for item in coverage), aggregate_source_memory + aggregate_retained)),
        native_broad_profile=(broad_material_profile if sequence_baseline.coverage.native_broad_pixel_query_count
                              else None))
    direct_separator_bands = build_format_separator_bands(direct_sequence_profile, direct_sequence_edges,
        transition_by_id, field, width_axis, measurement_plan.template_spec.frame_width_px,
        measurement_basis=SeparatorBandMeasurementBasis.DIRECT_TRACE,
        measure_uniform_core=separator_core_work is not None and separator_core_work.direct is not None)
    cross_height_separator_bands = build_format_separator_bands(cross_height_profile, cross_height_edges,
        transition_by_id, field, width_axis, measurement_plan.template_spec.frame_width_px,
        measurement_basis=SeparatorBandMeasurementBasis.CROSS_HEIGHT_AGGREGATE)
    broad_material_separator_bands = build_format_separator_bands(broad_material_profile, broad_material_edges,
        transition_by_id, field, width_axis, measurement_plan.template_spec.frame_width_px,
        measurement_basis=SeparatorBandMeasurementBasis.BROAD_MATERIAL_TRACE,
        measure_native_broad_core=separator_core_work is not None and separator_core_work.broad is not None)
    resolved_sequence_edges = broad_resolution.edges
    cross_height_edge_resolutions = cross_resolution.resolutions
    broad_material_edge_resolutions = broad_resolution.resolutions
    sequence_profile = direct_sequence_profile
    projected_cross_height_separator_bands = (
        resolve_aggregate_separator_support(
            cross_height_separator_bands,
            cross_height_edge_resolutions,
            resolved_sequence_edges,
            direct_separator_bands,
            aggregate_basis=(
                SeparatorBandMeasurementBasis.CROSS_HEIGHT_AGGREGATE
            ),
        )
    )
    projected_broad_material_separator_bands = (
        resolve_aggregate_separator_support(
            broad_material_separator_bands,
            broad_material_edge_resolutions,
            resolved_sequence_edges,
            (
                *direct_separator_bands,
                *projected_cross_height_separator_bands,
            ),
            aggregate_basis=(
                SeparatorBandMeasurementBasis.BROAD_MATERIAL_TRACE
            ),
        )
    )
    separator_bands = tuple(
        sorted(
            (
                *direct_separator_bands,
                *projected_cross_height_separator_bands,
                *projected_broad_material_separator_bands,
            ),
            key=lambda item: str(item.observation_id),
        )
    )
    intrinsic_authority_edge_ids = frozenset(
        intrinsic_direct_role_authority_bases(
            resolved_sequence_edges,
            sequence_measurement_sets,
        )
    )
    raw_material_bands = (*direct_separator_bands, *cross_height_separator_bands,
                          *broad_material_separator_bands)
    observed_outer_material_boundaries = observe_outer_material_boundaries(
        raw_material_bands,
        (
            *cross_height_edge_resolutions,
            *broad_material_edge_resolutions,
        ),
        resolved_sequence_edges,
        direction=measurement_plan.template_spec.direction,
        intrinsic_authority_edge_ids=intrinsic_authority_edge_ids,
        maximum_material_width_px=(
            measurement_plan.template_spec.gap_prior_px.maximum
        ),
    )
    core_visits = 0 if separator_core_work is None else separator_core_work.value_visit_bound
    core_bytes = 0 if separator_core_work is None else separator_core_work.retained_byte_bound
    material_budget = NativeCompartmentBudget(field.source_id, lane.domain.lane_id,
        available_value_visits=max(0, aggregate_source_values - aggregate_values - core_visits),
        persistent_input_bytes=max(max(item.peak_temporary_bytes for item in coverage),
            aggregate_source_memory + aggregate_retained) + core_bytes,
        maximum_temporary_bytes=measurement_plan.pixel_bounds.max_peak_temporary_bytes)
    template = measurement_plan.template_spec
    full_source_lane = authority == Box(0, 0, field.source_extent.width, field.source_extent.height)
    source_material, source_material_ends = ((None, ()) if output_slot_count < 2 or not full_source_lane else
        measure_source_material_references(field, sequence_baseline.query,
        direct_separator_bands, resolved_sequence_edges, transition_by_id,
        maximum_gap_px=template.gap_prior_px.maximum, work_budget=material_budget))
    source_exterior_step_count = len(material_budget.steps)
    source_outer = None if source_material is None else source_material.outer_boundary(
        direct_separator_bands, resolved_sequence_edges, observed_outer_material_boundaries,
        direction=template.direction)
    material_seed = observed_outer_material_boundaries + (() if source_outer is None else (source_outer,))
    material = observe_native_film_material(field, sequence_baseline, sequence_measurement_sets,
        direct_separator_bands, resolved_sequence_edges, transition_by_id, material_seed,
        reference_trace_px=height_authority.center, work_budget=material_budget)
    material_compartments = None
    extra_edges = ()
    cross = None
    if material is not None and material.shared_cores:
        extra_outer = observe_native_leading_material(field, sequence_baseline.query, direct_separator_bands,
            resolved_sequence_edges, transition_by_id, direction=template.direction,
            maximum_material_width_px=template.gap_prior_px.maximum,
            work_budget=material_budget)
        extra_edges, extra_bands = native_film_material_bands(material)
        raw_outer = material_seed + extra_outer
        raw_edges = (*resolved_sequence_edges, *extra_edges)
        raw_bands = (*separator_bands, *extra_bands)
        candidate_independent_scenes = observe_native_aperture_scenes(field, content_observations, material,
            raw_edges, raw_bands, raw_outer, direction=template.direction, width_axis=width_axis,
            output_slot_count=output_slot_count, work_budget=material_budget)
        cross_storage = 32768 + 4096 * (len(top_measurement.transitions) + len(bottom_measurement.transitions))
        if candidate_independent_scenes is not None and material_budget.reserve(NativeCompartmentStage.BASE_CROSS,
                0, 2 * cross_storage, retain=cross_storage):
            cross = register_cross_evidence(profile=cross_profile, top_measurement=top_measurement,
                bottom_measurement=bottom_measurement, width_axis=width_axis, height_axis=height_axis,
                height_scale_px_per_mm=scales.height_axis_px_per_mm, lane_reference_trace_px=width_authority.center,
                maximum_runs_per_role=measurement_plan.cross_bounds.max_registered_runs_per_role,
                defer_membership=True)
            material_compartments = close_native_aperture_compartments(field, candidate_independent_scenes,
                material, raw_bands, raw_edges, cross, top=top_measurement, bottom=bottom_measurement,
                transitions=transition_by_id, outer_boundaries=raw_outer, physical_width=template.frame_width_px,
                work_budget=material_budget)
        if material_compartments is not None:
            first_ids = candidate_independent_scenes.scenes[0].native_start_ids
            last_ids = candidate_independent_scenes.scenes[-1].native_end_ids
            observed_outer_material_boundaries = tuple(
                replace(fact, native_aperture_scene_id=candidate_independent_scenes.observation_id)
                if (fact.role == BoundaryRole.START and fact.boundary_edge_observation_id in first_ids
                    or fact.role == BoundaryRole.END and fact.boundary_edge_observation_id in last_ids)
                and (fact.native_leading_material is not None or fact.native_source_exterior is not None)
                else fact for fact in raw_outer)
            separator_bands = tuple(sorted(raw_bands, key=lambda band: str(band.observation_id)))
    if (material_compartments is None and source_material is None and full_source_lane
            and not material_budget.exhausted and len(separator_bands) >= output_slot_count-2
            and (any(band.material_support_region_count == 3
                     and band.measurement_basis == SeparatorBandMeasurementBasis.CROSS_HEIGHT_AGGREGATE
                     for band in separator_bands)
                 or template.direction > 0 and registered_leading_band(
                     sequence_baseline.query, direct_separator_bands,
                     {edge.observation_id: edge for edge in resolved_sequence_edges}, transition_by_id,
                     polarity_views.proof.source, maximum_material_gap=template.gap_prior_px.maximum) is not None)):
        material_compartments = observe_native_raster_apertures(field,sequence_baseline.query,content_observations,
            resolved_sequence_edges,separator_bands,raw_material_bands,cross_height_edges,broad_material_edges,
            cross_height_edge_resolutions,broad_material_edge_resolutions,transition_by_id,direction=template.direction,
            maximum_material_gap=template.gap_prior_px.maximum,physical_width=template.frame_width_px,
            output_slot_count=output_slot_count,
            work_budget=material_budget,polarity_source=polarity_views.proof.source)
    guarded_ordinals = None
    if (material_compartments is None and source_material is None and full_source_lane
            and not material_budget.exhausted and len(material_budget.steps) == source_exterior_step_count
            and any(band.material_support_region_count == 3 for band in raw_material_bands)):
        from .native_raster_guarded_partition import observe_guarded_raster_ordinal

        original_sequence = tuple(item for item in measurement_sets if item.query.purpose in (
            QueryPurpose.SEQUENCE_BASELINE, QueryPurpose.SEQUENCE_ANCHOR_WINDOW))
        guarded_ordinals = observe_guarded_raster_ordinal(
            field, sequence_baseline.query, content_observations, resolved_sequence_edges, raw_material_bands,
            cross_height_edges, broad_material_edges, (*cross_height_edge_resolutions, *broad_material_edge_resolutions),
            original_sequence, template=template,
            cross_traces=measurement_plan.projected_queries.cross_trace_positions_px, budget=material_budget,
            prior_exterior=source_material_ends)
    leading_role_stage = None
    front_transitions = None
    if (material_compartments is None and guarded_ordinals is None and full_source_lane
            and polarity_views.proof.source is not None):
        from .native_leading_role_front import measure_leading_role_front

        front_transitions = {point.transition_id: point for parent in polarity_views.proof.source.measurements
                             if parent.coverage.complete for point in parent.transitions}
        leading_role_stage = measure_leading_role_front(field, sequence_baseline.query,
            direct_sequence_edges, direct_separator_bands, front_transitions, content_observations,
            work=material_budget, direction=template.direction)
        if leading_role_stage is not None:
            phase_source_domain = replace(phase_source_domain,
                interior_start_boundaries=leading_role_stage.interior_start_boundaries)
    separator_face_stage = None
    native_stock_partition = None
    if (full_source_lane and material_compartments is None and guarded_ordinals is None
            and leading_role_stage is None and output_slot_count > 1):
        from .native_separator_face_extension import attach_separator_face_extensions, extend_original_separator_faces

        separator_face_stage = extend_original_separator_faces(field, sequence_baseline.query,
            resolved_sequence_edges, separator_bands, sequence_measurement_sets, material_budget)
        if separator_face_stage is not None and any(read.extension is not None for read in separator_face_stage.reads):
            from .native_stock_partition import observe_native_stock_partition

            native_stock_partition = observe_native_stock_partition(field, sequence_baseline.query, content_observations,
                sequence_measurement_sets, resolved_sequence_edges, separator_face_stage.reference,
                template.direction, template.frame_width_px, output_slot_count, material_budget,
                exterior_palettes=separator_face_stage.exterior_palettes)
        extended_bands = attach_separator_face_extensions(separator_bands, separator_face_stage, native_stock_partition)
        if extended_bands == separator_bands:
            separator_face_stage = None
            native_stock_partition = None
        else:
            separator_bands = extended_bands
    terminal_stock_faces = None
    if (full_source_lane and material_compartments is None and guarded_ordinals is None
            and leading_role_stage is None and native_stock_partition is None and output_slot_count > 1
            and (observed_outer_material_boundaries or source_material_ends) and not material_budget.exhausted):
        from .native_terminal_stock_faces import measure_native_terminal_stock_faces, terminal_stock_output_protections

        terminal_stock_faces = measure_native_terminal_stock_faces(field, sequence_baseline.query, resolved_sequence_edges,
            raw_material_bands, {point.transition_id: point for point in transition_by_id.values()},
            observed_outer_material_boundaries, content_observations, direction=template.direction, work=material_budget,
            paired_source_references=source_material_ends, aggregate_edges=(*cross_height_edges, *broad_material_edges),
            aggregate_resolutions=(*cross_height_edge_resolutions, *broad_material_edge_resolutions),
            maximum_gap=template.gap_prior_px.maximum,recovery_measurements=sequence_measurement_sets)
        protections = terminal_stock_output_protections(terminal_stock_faces, resolved_sequence_edges)
        if protections:
            phase_source_domain = replace(phase_source_domain, terminal_stock_protections=protections)
        else:
            terminal_stock_faces = None
    if (front_transitions is not None and template.direction == 1 and output_slot_count > 1
            and leading_role_stage is None and native_stock_partition is None and terminal_stock_faces is None
            and not material_budget.exhausted):
        from .native_interior_separator import observe_interior_separator

        leading_role_stage = observe_interior_separator(field, sequence_baseline.query,
            direct_sequence_edges, direct_separator_bands, front_transitions, content_observations, material_budget)
        if leading_role_stage is not None:
            phase_source_domain = replace(phase_source_domain,
                interior_start_boundaries=leading_role_stage.interior_start_boundaries)
            rejected = leading_role_stage.rejected_separator_band_ids
            if rejected:
                separator_bands = tuple(band for band in separator_bands if band.observation_id not in rejected)
    optical_ordinals = None
    if (full_source_lane and output_slot_count > 1 and not material_budget.exhausted
            and all(value is None for value in (material_compartments, guarded_ordinals, leading_role_stage,
                native_stock_partition, terminal_stock_faces, separator_face_stage, source_material))
            and front_transitions is not None):
        from .native_optical_aperture_ordinals import (
            associate_paired_optical_bands, observe_optical_aperture_ordinals, paired_terminal_stock_protections,
            prepare_optical_ordinal_output_protection,
        )
        from .native_terminal_material_interface import terminal_material_photo_edge
        from .native_film_material import NativeMaterialExteriorTrace

        source_edges = {item.observation_id: item for item in resolved_sequence_edges}
        optical_ordinals = observe_optical_aperture_ordinals(field, sequence_baseline.query, content_observations,
            source_edges, separator_bands, front_transitions, template.gap_prior_px.maximum,
            output_slot_count, material_budget)
        if optical_ordinals is not None:
            (marker,) = optical_ordinals.terminal_interfaces
            donor = optical_ordinals.strip_terminals[0 if marker.increasing_side else 1]
            exterior = NativeMaterialExteriorTrace(donor.plan.band_id, donor.side_increasing, donor.exterior_trace_cuts)
            optical_material = observe_native_film_material(field, sequence_baseline, sequence_measurement_sets,
                direct_separator_bands, resolved_sequence_edges, front_transitions, (),
                reference_trace_px=height_authority.center, work_budget=material_budget,
                directed_terminal=exterior)
            derived, optical_bands = native_film_material_bands(optical_material)
            derived_edges = {item.observation_id:item for item in derived}
            checked = associate_paired_optical_bands(optical_ordinals,derived_edges,optical_bands,template.direction)
            selected_ends = tuple((item, edge) for item in optical_ordinals.terminal_interfaces
                if (edge := terminal_material_photo_edge(item, field.source_id, sequence_baseline.query,
                    height_authority.center)) is not None)
            window = None
            if selected_ends and len({band.native_material_separator_position[0] for band in checked})==output_slot_count-1:
                optical_ordinals = replace(optical_ordinals, direction=template.direction,
                    interface_photo_edges=selected_ends,film_registration=optical_material,
                    film_reference_trace_px=height_authority.center)
                window = prepare_optical_ordinal_output_protection(optical_ordinals,derived_edges,checked,material_budget)
            if window is not None:
                optical_ordinals = replace(optical_ordinals,output_protection=window,
                                          work=material_budget.work(material_budget.retained_bytes))
                own = {identity for band in checked for identity in (band.left_edge_observation_id,
                                                                     band.right_edge_observation_id)}
                extra_edges = (*tuple(item for item in derived if item.observation_id in own),
                    *(edge for _,edge in selected_ends))
                separator_bands = tuple(sorted((*separator_bands,*checked),key=lambda band:str(band.observation_id)))
                phase_source_domain = replace(phase_source_domain, terminal_stock_protections=
                    paired_terminal_stock_protections(optical_ordinals, template.direction))
            else:
                optical_ordinals = None
    single_aperture = None
    if (full_source_lane and output_slot_count == 1 and not material_budget.exhausted and not material_budget.steps
            and all(value is None for value in (material_compartments, guarded_ordinals, leading_role_stage,
                native_stock_partition, terminal_stock_faces, separator_face_stage, optical_ordinals))):
        from .native_single_aperture import measure_single_aperture, plan_single_aperture

        raw = {point.transition_id: point for point in transition_by_id.values()}
        shape = (field.source_extent.width, field.source_extent.height) if width_axis == BoundaryAxis.X else (
            field.source_extent.height, field.source_extent.width)
        plans = plan_single_aperture(field.source_id, shape, sequence_baseline.query,
            resolved_sequence_edges, broad_material_edges,
            broad_material_edge_resolutions, raw_material_bands, raw, content_observations, template, material_budget)
        if plans:
            candidates = {edge.observation_id: edge for edge in (*resolved_sequence_edges, *broad_material_edges)}
            single_aperture = measure_single_aperture(field, sequence_baseline.query, plans, candidates,
                {band.observation_id: band for band in raw_material_bands}, raw, template, material_budget)
            if single_aperture is not None:
                extra_edges = single_aperture.role_edges
                phase_source_domain = replace(phase_source_domain,
                    complete_aperture_roles=tuple(edge.observation_id for edge in extra_edges),
                    terminal_stock_protections=(single_aperture.protection,))
    topology_sequence_edges = (
        placement_sequence_edges_with_material_support(
            resolved_sequence_edges,
            (
                *projected_cross_height_separator_bands,
                *projected_broad_material_separator_bands,
            ),
            (),
        )
    )
    placement_sequence_edges = (
        placement_sequence_edges_with_material_support(
            resolved_sequence_edges,
            (
                *projected_cross_height_separator_bands,
                *projected_broad_material_separator_bands,
            ),
            observed_outer_material_boundaries,
        )
    )
    if any(value is not None for value in (material_compartments, optical_ordinals, single_aperture)):
        placement_sequence_edges = (*placement_sequence_edges, *extra_edges)
        topology_sequence_edges = (*topology_sequence_edges, *extra_edges)
    contact_separator_reads = ()
    if terminal_stock_faces is not None and not material_budget.exhausted:
        from .native_contact_separator import observe_native_contact_separators

        reference = next((read.reference for attempt in terminal_stock_faces.attempts for read in attempt.stock_reads
                          if read.evidence is not None), None)
        original_contacts = observe_contact_edges(topology_sequence_edges, separator_bands, sequence_measurement_sets)
        contact_separator_reads = observe_native_contact_separators(field, sequence_baseline.query, original_contacts,
            topology_sequence_edges, broad_material_edges, sequence_measurement_sets, content_observations,
            reference, template.gap_prior_px.maximum, material_budget,
            minimum_photo_width=template.frame_width_px.minimum, measured_bands=direct_separator_bands)
    compartment_work = material_budget.work(material_budget.retained_bytes if any(
        item is not None for item in (material_compartments, guarded_ordinals, leading_role_stage,
                                      separator_face_stage, terminal_stock_faces, optical_ordinals, single_aperture)) else 0)
    compartment_values = 0 if compartment_work is None else compartment_work.value_visit_bound
    compartment_bytes = 0 if compartment_work is None else compartment_work.retained_bytes
    placement_sequence_edge_ids = frozenset(
        item.observation_id for item in placement_sequence_edges
    )
    outer_material_boundaries = tuple(
        observation
        for observation in observed_outer_material_boundaries
        if {
            observation.boundary_edge_observation_id,
            observation.exterior_edge_observation_id,
        }.issubset(placement_sequence_edge_ids)
    )
    validate_peak_source_measurements(measurement_sets, source_id=field.source_id,
                                      source_extent=field.source_extent, coarse_support=coarse_support)
    sequence_connections = prepare_sequence_connections(field,placement_sequence_edges,measurement_sets,
        maximum_value_visits=max(0,measurement_plan.pixel_bounds.max_pixel_queries-original_pixels
                                 -sum(c.value_visit_bound for c in coverage)
                                 -polarity_work.value_visit_bound
                                 -aggregate_values
                                 -core_visits-compartment_values),
        maximum_temporary_bytes=measurement_plan.pixel_bounds.max_peak_temporary_bytes,
        persistent_input_bytes=max(sequence_connection_persistent_input_bound(measurement_sets,
            len(placement_sequence_edges),measurement_plan.exterior_region_query.work_box.height)
            +polarity_work.retained_bytes, aggregate_source_memory)
            +aggregate_retained+core_bytes+compartment_bytes)
    sequence_work = None if sequence_connections is None else sequence_connections.work
    placement_sequence_edges = apply_sequence_connections(placement_sequence_edges,sequence_connections)
    topology_sequence_edges = apply_sequence_connections(topology_sequence_edges,sequence_connections)
    work = TemplateMeasurementWorkReceipt(
        measurement_query_count=len(coverage),
        pixel_query_count=original_pixels+(0 if sequence_work is None else sequence_work.pixel_query_count),
        completed_query_count=sum(item.complete for item in coverage),
        peak_temporary_bytes=combined_measurement_peak(coverage,None,sequence_work,
            sequence_polarity=polarity_work,aggregate_edge_work=aggregate_work,
            native_separator_core_work=separator_core_work,native_compartment_work=compartment_work),
        coverage_receipts=coverage,
        exterior_work=None,
        sequence_connection_work=sequence_work,
        sequence_polarity_work=polarity_work,
        aggregate_edge_work=aggregate_work,
        native_separator_core_work=separator_core_work,
        native_compartment_work=compartment_work,
    )
    box = lane.domain.work_box
    # The lane's working X axis always follows the strip. Its transverse
    # coordinates become source Y for horizontal input and source X for vertical.
    trace_interval = (box.top, box.bottom)
    native_rails = prepare_registered_separator_rails(
        field,separator_bands,placement_sequence_edges,transition_by_id,sequence_baseline.query,
        trace_interval=trace_interval,maximum_value_visits=max(0,measurement_plan.pixel_bounds.max_pixel_queries
            - work.pixel_query_count - work.peak_source_value_visit_bound),
        maximum_temporary_bytes=measurement_plan.pixel_bounds.max_peak_temporary_bytes,
        persistent_input_bytes=work.late_stage_peak_temporary_bytes,
    )
    if native_rails is not None:
        separator_bands = attach_native_separator_bounds(separator_bands,native_rails)
        work = replace(work,native_separator_rail_stage=native_rails,
            peak_temporary_bytes=combined_measurement_peak(coverage,None,sequence_work,
                sequence_polarity=polarity_work,aggregate_edge_work=aggregate_work,
                native_separator_core_work=separator_core_work,native_separator_rail_stage=native_rails,
                native_compartment_work=compartment_work))
    cross_interval = coarse_support.short_axis.direct_interval_px
    if full_source_lane and cross_interval is not None and coarse_support.enclosing_support is not None:
        from .native_source_terminal_padding import measure_native_source_terminal_padding

        terminal_work = measure_native_source_terminal_padding(
            field, query=sequence_baseline.query,
            cross_support=cross_interval, enclosing_support=coarse_support.enclosing_support,
            maximum_value_visits=max(0, measurement_plan.pixel_bounds.max_pixel_queries
                - work.pixel_query_count - work.peak_source_value_visit_bound),
            maximum_temporary_bytes=measurement_plan.pixel_bounds.max_peak_temporary_bytes,
            persistent_input_bytes=work.late_stage_peak_temporary_bytes,
        )
        if terminal_work is not None:
            phase_source_domain = replace(phase_source_domain, terminal_padding=terminal_work.padding)
            work = replace(work, native_source_terminal_work=terminal_work,
                peak_temporary_bytes=combined_measurement_peak(coverage, None, sequence_work,
                    sequence_polarity=polarity_work, aggregate_edge_work=aggregate_work,
                    native_separator_core_work=separator_core_work, native_separator_rail_stage=native_rails,
                    native_source_terminal_work=terminal_work, native_compartment_work=compartment_work))
    measurement_plan.validate_measurement_receipt(
        pixel_query_count=work.pixel_query_count + work.peak_source_value_visit_bound,
        peak_temporary_bytes=work.peak_temporary_bytes,
    )
    # Keep the measured inputs until the two late native reads have also
    # been charged. Validate the immutable registration once with both reads.
    registered_inputs = dict(
        exterior_region_measurement=exterior_region_measurement,
        lane=lane,
        layout=layout,
        output_slot_count=output_slot_count,
        measurement_slot_count=measurement_slot_count,
        width_axis=width_axis,
        height_axis=height_axis,
        width_authority_px=width_authority,
        height_authority_px=height_authority,
        coarse_support=coarse_support,
        anchor_domain=anchor_domain,
        measurement_sets=measurement_sets,
        side_regions=side_regions,
        cross_height_regions=cross_height_regions,
        cross_height_edges=cross_height_edges,
        cross_height_edge_resolutions=(
            cross_height_edge_resolutions
        ),
        broad_material_regions=broad_material_regions,
        broad_material_edges=broad_material_edges,
        broad_material_edge_resolutions=(
            broad_material_edge_resolutions
        ),
        top_regions=top_regions,
        bottom_regions=bottom_regions,
        transition_by_id=transition_by_id,
        sequence_profile=sequence_profile,
        cross_height_profile=cross_height_profile,
        broad_material_profile=broad_material_profile,
        cross_profile=cross_profile,
        sequence_edges=placement_sequence_edges,
        separator_bands=separator_bands,
        raw_material_bands=raw_material_bands,
        outer_material_boundaries=outer_material_boundaries,
        top_cross_bindings=(),
        bottom_cross_bindings=(),
        raw_cross_observations=(),
        cross_boundary_family_resolutions=(),
        measurement_plan=measurement_plan,
        sequence_connections=sequence_connections,
        sequence_polarity_views=polarity_views.proof,
        native_aperture_compartments=material_compartments,
        native_optical_ordinals=optical_ordinals,
        guarded_raster_ordinals=guarded_ordinals,
        native_leading_role_stage=leading_role_stage,
        native_separator_face_stage=separator_face_stage,
        native_stock_partition=native_stock_partition,
        native_terminal_stock_faces=terminal_stock_faces,
        native_single_aperture=single_aperture,
        native_contact_separator_reads=contact_separator_reads,
    )
    template = measurement_plan.template_spec
    provisional_phase = fit_template_phase(
        placement_sequence_edges,
        template,
        separator_bands=separator_bands,
        outer_material_boundaries=outer_material_boundaries,
        scale_px_per_mm=scales.width_axis_px_per_mm,
        holder_span_px=width_authority,
        source_domain=phase_source_domain,
    )
    # The broad template locates material bands. Test the proposed short-strip
    # pitch in its own compiled neighbourhood before committing it; an
    # independent closure must survive typed coordinate-authority projection.
    # A raw resolved fit can still depend entirely on unavailable weak edges.
    pitch_bands = (separator_bands if material_compartments is None else tuple(band for band in separator_bands
        if band.native_film_material_group_id in material_compartments.ordered_material_ids))
    pitch_calibration = (
        TemplatePitchCalibration(template, None, None, (), (), 0, False)
        if provisional_phase.status == PhaseFitStatus.BOUND_EXCEEDED
        else calibrate_template_source_pitch(
            template,
            provisional_phase,
            placement_sequence_edges,
            pitch_bands,
            holder_span_px=width_authority,
            max_lattice_hypotheses=measurement_plan.phase_bounds.max_hypotheses,
            allow_joint_grid=measurement_plan.calibrated_nominal_grid_prior.state == EvidenceState.SUPPORTED,
        )
    )
    registered_pitch_authority_ids = pitch_calibration.pitch_observation_ids
    pitch_lattice_hypothesis_count = (
        pitch_calibration.lattice_hypothesis_count
    )
    pitch_lattice_bound_exceeded = pitch_calibration.bound_exceeded
    template = pitch_calibration.template
    base_phase_hypothesis = pitch_calibration.phase_hypothesis_px
    proposed_base_phase = (
        None
        if base_phase_hypothesis is None
        else fit_template_phase(
            placement_sequence_edges,
            template,
            separator_bands=separator_bands,
            outer_material_boundaries=outer_material_boundaries,
            scale_px_per_mm=scales.width_axis_px_per_mm,
            holder_span_px=width_authority,
            source_domain=phase_source_domain,
            phase_authority_px=base_phase_hypothesis,
            separator_phase_support_ids=pitch_calibration.direct_separator_ids,
            sequence_measurement_sets=sequence_measurement_sets,
            calibrated_nominal_grid_prior=(
                measurement_plan.calibrated_nominal_grid_prior
            ),
        )
    )
    base_phase_authority = pitch_calibration.phase_authority_px
    if proposed_base_phase is not None:
        base_phase_authority = close_separator_phase_hypothesis(
            pitch_calibration,
            proposed_base_phase,
        )
        pitch_calibration = resolve_separator_pitch_hypothesis(
            pitch_calibration,
            proposed_base_phase,
            original_template=measurement_plan.template_spec,
        )
        template = pitch_calibration.template
        registered_pitch_authority_ids = pitch_calibration.pitch_observation_ids
    unclosed_separator_pitch_hypothesis = pitch_calibration.pitch_hypothesis_withheld
    if provisional_phase.status == PhaseFitStatus.BOUND_EXCEEDED:
        base_phase = provisional_phase
    elif proposed_base_phase is not None and (
        base_phase_authority is not None
        or proposed_base_phase.status == PhaseFitStatus.BOUND_EXCEEDED
    ):
        base_phase = proposed_base_phase
    elif (proposed_base_phase is None and base_phase_authority is None
          and template is provisional_phase.template):
        # Pitch calibration left the template and every original fitting input
        # as they were. Carry the exact fit and account for its work once.
        base_phase = provisional_phase
    else:
        base_phase = fit_template_phase(
            placement_sequence_edges,
            template,
            separator_bands=separator_bands,
            outer_material_boundaries=outer_material_boundaries,
            scale_px_per_mm=scales.width_axis_px_per_mm,
            holder_span_px=width_authority,
            source_domain=phase_source_domain,
            phase_authority_px=base_phase_authority,
        )
        if proposed_base_phase is not None:
            base_phase = account_prior_phase_fit(
                base_phase,
                proposed_base_phase,
            )
    # Source pitch comes only from candidate-independent separator positions.
    # The common-W prior already belongs to this primary template. Native
    # pair measurements tighten its retained model below without recompiling
    # the search space or letting an inferred role delete its own runner.
    # Measuring local W does not require global rank or remote coverage;
    # those remain placement-consumption and eligibility assessments.
    phase_search_authority = (
        None
        if unclosed_separator_pitch_hypothesis
        else close_separator_phase_hypothesis(pitch_calibration, base_phase)
    )
    phase_authority_observation_ids = (
        ()
        if phase_search_authority is None
        else tuple(
            dict.fromkeys(
                (
                    *pitch_calibration.direct_separator_ids,
                    *(
                        ()
                        if base_phase.best is None
                        else base_phase.best.phase_anchor_observation_ids
                    ),
                )
            )
        )
    )
    contact_edge_observations = observe_contact_edges(
        topology_sequence_edges,
        separator_bands,
        sequence_measurement_sets,
    )
    if contact_separator_reads:
        refutations = {read.refutation.contact_id: read.refutation for read in contact_separator_reads
                       if read.refutation is not None}
        contact_edge_observations = tuple(replace(item, separator_refutation=refutations.get(item.observation_id))
                                          for item in contact_edge_observations)
    overlap_edge_pair_observations = observe_overlap_edge_pairs(
        topology_sequence_edges,
        separator_bands,
        sequence_measurement_sets,
        direction=template.direction,
        maximum_overlap_px=template_role_refinement_radius_px(
            template.pitch_px.maximum
        ),
    )
    phase_input = TemplatePhaseInput(
        observations=placement_sequence_edges,
        separator_bands=separator_bands,
        template=template,
        scale_px_per_mm=scales.width_axis_px_per_mm,
        holder_span_px=width_authority,
        source_domain=phase_source_domain,
        phase_authority_px=phase_search_authority,
        separator_center_source_ids=pitch_calibration.separator_center_source_ids,
        calibrated_nominal_grid_prior=(
            measurement_plan.calibrated_nominal_grid_prior
        ),
        outer_material_boundaries=outer_material_boundaries,
        contact_edge_observations=contact_edge_observations,
        overlap_edge_pair_observations=overlap_edge_pair_observations,
        sequence_measurement_sets=sequence_measurement_sets,
        global_lattice_evidence=GlobalLatticeAuthorityEvidence(
            phase_observation_ids=phase_authority_observation_ids,
            frame_width_observation_ids=(),
            pitch_observation_ids=registered_pitch_authority_ids,
        ),
    )
    # A producer bound is terminal even when a fresh fit could stay inside
    # the aggregate receipt limit. Do not restart competition after it.
    snapshot_plan = projection_snapshot_plan(phase_input, work, measurement_plan.pixel_bounds)
    snapshot_capture = None if snapshot_plan is None else ProjectionSnapshotCapture(snapshot_plan)
    contact_scope_observed = False

    def observe_competing_contacts(identities, overlap_edges):
        nonlocal phase_input, work, contact_scope_observed
        if contact_scope_observed or not identities or snapshot_capture is None:
            return phase_input.contact_edge_observations
        contact_scope_observed = True
        from .native_contact_material import observe_native_contact_interiors
        from .projection_snapshot_context import competing_contact_prior_peak

        captured = snapshot_capture.work
        prior_peak = competing_contact_prior_peak(snapshot_plan.prior_source_peak_bytes, snapshot_plan,
                                                  captured.peak_retained_byte_bound)
        proofs, stage = observe_native_contact_interiors(
            field, contact_edge_observations, topology_sequence_edges, separator_bands,
            sequence_measurement_sets, template, sequence_baseline, competing_contact_ids=identities,
            maximum_visits=max(0, snapshot_plan.maximum_value_visits - captured.charged_value_visit_bound),
            maximum_bytes=max(0, measurement_plan.pixel_bounds.max_peak_temporary_bytes - prior_peak),
            prior_peak_bytes=prior_peak, prior_snapshot_value_visits=captured.charged_value_visit_bound,
            prior_snapshot_peak_bytes=captured.peak_retained_byte_bound,
            occupancy=content_observations,
            competing_overlap_edge_ids=overlap_edges,
        )
        if stage is not None:
            work = replace(work, contact_material_stage=stage,
                           peak_temporary_bytes=max(work.peak_temporary_bytes, stage.source_peak_bytes))
            snapshot_capture.reserve_source_measurement(projection_snapshot_plan(phase_input, work, measurement_plan.pixel_bounds))
        if proofs:
            refutations = {item.shared_edge_id: item for item in proofs}
            phase_input = replace(phase_input, contact_edge_observations=tuple(
                replace(item, interior_refutation=refutations.get(item.physical_edge_id))
                for item in contact_edge_observations
            ))
        return phase_input.contact_edge_observations

    divider_ordinals = None

    def observe_native_ordinals(record_count):
        nonlocal work, divider_ordinals, phase_input
        if (not full_source_lane or snapshot_capture is None or pitch_lattice_bound_exceeded
                or any(item is not None for item in (material_compartments,guarded_ordinals,native_stock_partition,
                                                     optical_ordinals,single_aperture))):
            return None
        from .native_divider_ordinal import measure_divider_ordinals
        from .native_ordinal_role_evidence import divider_scope_work
        from .projection_snapshot_context import competing_contact_prior_peak

        captured = snapshot_capture.work
        bounds = measurement_plan.pixel_bounds
        prior_peak = competing_contact_prior_peak(captured.plan.prior_source_peak_bytes,captured.plan,
                                                  captured.peak_retained_byte_bound)
        budget = NativeCompartmentBudget(field.source_id,lane.domain.lane_id,
            available_value_visits=max(0,captured.plan.maximum_value_visits-captured.charged_value_visit_bound),
            persistent_input_bytes=prior_peak,maximum_temporary_bytes=bounds.max_peak_temporary_bytes)
        visits, temporary = divider_scope_work(
            record_count, len(phase_input.observations), phase_input.max_observations,
            len(template.roles), len(sequence_baseline.query.trace_positions_px),
            prior_members=(0 if proposed_base_phase is None else sum(len(scope.members)
                for scope in proposed_base_phase.competition_scopes)))
        # Reserve the scope scan before allowing an independent partition to
        # retire any of the already projected interpretations.
        divider_ordinals = measure_divider_ordinals(field,sequence_baseline.query,content_observations,
            topology_sequence_edges,{edge.observation_id:edge for edge in (
                *topology_sequence_edges,*cross_height_edges,*broad_material_edges)},
            {point.transition_id:point for parent in (sequence_baseline,*sequence_measurement_sets)
             for point in (*parent.transitions,*parent.cross_height_transitions,*parent.broad_material_transitions)},
            raw_material_bands,
            sequence_measurement_sets,measurement_plan.template_spec,budget,
            resolutions=(*cross_height_edge_resolutions, *broad_material_edge_resolutions),
            scope_work=(visits, temporary), terminal_stock=terminal_stock_faces,
            overlap_pairs=phase_input.overlap_edge_pair_observations,
            cross_traces=measurement_plan.projected_queries.cross_trace_positions_px)
        if divider_ordinals is not None and not budget.reserve(NativeCompartmentStage.SOURCE_MEMBERSHIP, visits, temporary):
            divider_ordinals = None
        paid = budget.work(budget.retained_bytes if divider_ordinals is not None else 0)
        if paid is not None:
            work = replace(work,native_divider_work=paid,
                peak_temporary_bytes=max(work.peak_temporary_bytes,paid.source_peak_bytes,
                                         work.late_stage_peak_temporary_bytes+paid.retained_bytes))
            snapshot_capture.reserve_source_measurement(projection_snapshot_plan(phase_input,work,bounds))
        if divider_ordinals is None:
            return None
        evidence = divider_ordinals.roles
        phase_input = replace(phase_input,source_domain=replace(phase_input.source_domain,native_ordinal_roles=evidence))
        return evidence

    phase_candidate = (
        TemplatePhaseCandidateCompetition(base_phase, ())
        if base_phase.status == PhaseFitStatus.BOUND_EXCEEDED
        else fit_template_phase_candidate_with_adjacency_relations(
            phase_input, projection_snapshot_capture=snapshot_capture,
            observe_competing_contacts=observe_competing_contacts,
            observe_native_ordinals=observe_native_ordinals,
            review_occupancy=content_observations if full_source_lane else None,
        )
    )
    phase_projection_snapshots = None if snapshot_capture is None else snapshot_capture.finish()
    snapshot_work = None if phase_projection_snapshots is None else phase_projection_snapshots.work
    work = replace(work, projection_snapshot_work=snapshot_work,
        peak_temporary_bytes=combined_measurement_peak(work.coverage_receipts, work.exterior_work,
            work.sequence_connection_work, work.coarse_native_association_work, work.native_continuity_work,
            work.source_width_chain_retained_bytes, work.sequence_polarity_work, work.coherent_cross_role_work,
            snapshot_work,work.aggregate_edge_work,work.native_separator_core_work,work.contact_material_stage,
            work.native_separator_rail_stage, work.native_source_terminal_work, work.native_compartment_work,
            work.native_divider_work))
    if pitch_lattice_bound_exceeded:
        phase_candidate = replace(
            phase_candidate,
            result=replace(
                phase_candidate.result,
                best=None,
                runner_up=None,
                status=PhaseFitStatus.BOUND_EXCEEDED,
                _native_phase_retention=None,
                _source_clipped_phase_retention=None,
                ambiguity_reason=(
                    "separator lattice hypothesis bound exceeded"
                ),
                failure_kind=PhaseFailureKind.HYPOTHESIS_BOUND_EXCEEDED,
                winner_basis=None,
                best_phase_candidate_authority_projection=None,
                runner_phase_candidate_authority_projection=None,
                global_lattice_authority=None,
                calibrated_nominal_grid_evidence=None,
                adjacency_observation_coverage=(),
                direct_role_binding_authority=None,
                outer_frame_observation_authority=None,
            ),
        )
    # Registration uses only the frozen pixel/profile inputs. Produce it
    # once before width qualification so its exact following storage can be
    # reserved; phase-dependent membership remains below.
    cross = cross if cross is not None else register_cross_evidence(
        profile=cross_profile,
        top_measurement=top_measurement,
        bottom_measurement=bottom_measurement,
        width_axis=width_axis,
        height_axis=height_axis,
        height_scale_px_per_mm=scales.height_axis_px_per_mm,
        lane_reference_trace_px=width_authority.center,
        maximum_runs_per_role=measurement_plan.cross_bounds.max_registered_runs_per_role,
        defer_membership=True,
    )
    source_geometry, source_frame_width_authority = (
        calibrate_source_frame_width(
            source_geometry,
            phase_candidate.result,
            placement_sequence_edges,
            separator_bands,
            maximum_temporary_bytes=max(0, measurement_plan.pixel_bounds.max_peak_temporary_bytes
                - work.late_stage_peak_temporary_bytes
                - phase_candidate.result.receipt.peak_temporary_bytes
                - cross_membership_storage_bound(cross, top_measurement, bottom_measurement)),
            maximum_work_units=max(0, measurement_plan.pixel_bounds.max_pixel_queries
                - work.pixel_query_count - work.peak_source_value_visit_bound),
        )
    )
    width_chain_bytes = source_frame_width_authority.evidence_retained_byte_bound
    width_chain_visits = source_frame_width_authority.evidence_value_visit_bound
    work = replace(work, source_width_chain_retained_bytes=width_chain_bytes,
        source_width_chain_value_visit_bound=width_chain_visits,
        peak_temporary_bytes=combined_measurement_peak(work.coverage_receipts, work.exterior_work,
            work.sequence_connection_work, work.coarse_native_association_work, work.native_continuity_work,
            width_chain_bytes,work.sequence_polarity_work,work.coherent_cross_role_work,work.projection_snapshot_work,
            work.aggregate_edge_work,work.native_separator_core_work,work.contact_material_stage,
            work.native_separator_rail_stage, work.native_source_terminal_work, work.native_compartment_work,
            work.native_divider_work))
    selected_width_phase = apply_placement_source_frame_width(
        phase_candidate.result,
        source_frame_width_authority,
    )
    selected_width_phase = refine_template_phase_with_source_frame_width(
        selected_width_phase,
        source_frame_width_authority,
        placement_sequence_edges,
        separator_bands,
        phase_input.sequence_measurement_sets,
        ordinal_input=phase_input,
    )
    phase_candidate = replace(
        phase_candidate,
        result=selected_width_phase,
    )
    phase_input = replace(
        phase_input,
        global_lattice_evidence=replace(
            phase_input.global_lattice_evidence,
            frame_width_observation_ids=(
                source_frame_width_authority.observation_ids
                if source_frame_width_authority.basis
                == SourceFrameWidthAuthorityBasis
                .INDEPENDENT_COMPLETE_FRAMES
                else ()
            ),
        ),
    )
    optical_stock = None

    def account_phase_history(result):
        if base_phase.status != PhaseFitStatus.BOUND_EXCEEDED:
            result = account_prior_phase_fit(result, base_phase)
        if base_phase is not provisional_phase:
            result = account_prior_phase_fit(result, provisional_phase)
        return result

    def observe_stock(selected):
        nonlocal optical_stock, work
        if (not full_source_lane or unclosed_separator_pitch_hypothesis or output_slot_count < 2
                or polarity_views.proof.source is None or content_observations is None
                or any(item is not None for item in (material_compartments, guarded_ordinals, native_stock_partition,
                    optical_ordinals, single_aperture, divider_ordinals, work.optical_topology_work))):
            return None
        from .native_optical_compartments import measure_optical_compartments
        from .native_optical_topology import optical_stock_partition

        bounds = measurement_plan.pixel_bounds
        reserve = NativeCompartmentBudget(field.source_id, sequence_baseline.query.lane_id,
            available_value_visits=max(0, bounds.max_pixel_queries
                - work.pixel_query_count - work.peak_source_value_visit_bound),
            persistent_input_bytes=(work.late_stage_peak_temporary_bytes
                + account_phase_history(selected).receipt.peak_temporary_bytes + cross_registration_retained_byte_bound(cross)
                + cross_membership_storage_bound(cross, top_measurement, bottom_measurement)),
            maximum_temporary_bytes=bounds.max_peak_temporary_bytes)
        attempt = measure_optical_compartments(field, sequence_baseline.query, content_observations,
            None, None, output_slot_count, reserve, polarity=polarity_views.proof, bands=separator_bands,
            topology_phase=selected)
        if attempt is None:
            return None
        work = replace(work, optical_topology_work=attempt.work,
                       peak_temporary_bytes=max(work.peak_temporary_bytes, attempt.work.source_peak_bytes))
        optical_stock = attempt.protection
        return optical_stock_partition(optical_stock, selected.best.template.direction)

    from .native_literal_stock import literal_stock_partition

    phase = finalize_template_phase_candidate(
        phase_candidate,
        phase_input,
        source_frame_width_authority=source_frame_width_authority,
        native_stock_partition=native_stock_partition or literal_stock_partition(divider_ordinals),
        observe_stock=observe_stock,
    )
    from .template_partition_order import independent_partition_confirms_order
    if (
        unclosed_separator_pitch_hypothesis
        and phase.status != PhaseFitStatus.BOUND_EXCEEDED
        and not independent_partition_confirms_order(pitch_calibration, proposed_base_phase,
            phase, divider_ordinals, placement_sequence_edges)
    ):
        phase = replace(
            phase,
            status=(
                PhaseFitStatus.UNRESOLVED
                if phase.status == PhaseFitStatus.RESOLVED else phase.status
            ),
            failure_kind=(
                PhaseFailureKind.ADJACENCY_TOPOLOGY_UNRESOLVED
                if phase.status == PhaseFitStatus.RESOLVED else phase.failure_kind
            ),
            ambiguity_reason=(
                ("" if phase.ambiguity_reason is None else phase.ambiguity_reason + "; ")
                + "two-separator pitch hypothesis lacks independent ordinal "
                "and phase closure: "
                + ", ".join(map(str, pitch_calibration.direct_separator_ids))
            ),
            winner_basis=None,
        )
    phase = account_phase_history(phase)
    phase = replace(
        phase,
        receipt=replace(
            phase.receipt,
            separator_lattice_hypothesis_count=(
                pitch_lattice_hypothesis_count
            ),
        ),
    )
    # Phase work is now frozen. Role votes still consume only the original
    # pixel/query/line inputs; the frozen receipt supplies their live budget.
    cross = apply_coherent_cross_roles(cross, top_measurement=top_measurement,
        bottom_measurement=bottom_measurement,
        maximum_value_visits=max(0, measurement_plan.pixel_bounds.max_pixel_queries
            - work.pixel_query_count - work.peak_source_value_visit_bound),
        maximum_temporary_bytes=measurement_plan.pixel_bounds.max_peak_temporary_bytes,
        persistent_input_bytes=(work.late_stage_peak_temporary_bytes
            + phase.receipt.peak_temporary_bytes
            + cross_registration_retained_byte_bound(cross)
            + cross_membership_storage_bound(cross, top_measurement, bottom_measurement)))
    work = replace(work, coherent_cross_role_work=cross.coherent_role_work,
        peak_temporary_bytes=combined_measurement_peak(work.coverage_receipts, work.exterior_work,
            work.sequence_connection_work, work.coarse_native_association_work, work.native_continuity_work,
            work.source_width_chain_retained_bytes, work.sequence_polarity_work, cross.coherent_role_work,
            work.projection_snapshot_work,work.aggregate_edge_work,work.native_separator_core_work,work.contact_material_stage,
            work.native_separator_rail_stage, work.native_source_terminal_work, work.native_compartment_work,
            work.native_divider_work, work.optical_topology_work))
    frame_registration = None
    limits = measurement_plan.cross_bounds
    if (photo_frame_interpretation_scope(phase) is not None
            and cross.registered_top_run_count <= limits.max_registered_runs_per_role
            and cross.registered_bottom_run_count <= limits.max_registered_runs_per_role):
        if (len(project_cross_solver_bindings((*cross.top_bindings, *cross.bottom_bindings)))
                <= limits.max_fitted_observations
                and any(item.use == CrossBoundaryFamilyUse.CONDITIONAL_PROPOSAL
                        and item.state == EvidenceState.UNAVAILABLE for item in cross.family_resolutions)):
            frame_phase = phase
            if (phase.status == PhaseFitStatus.RESOLVED
                    and phase.best.calibrated_nominal_grid_fit_state is not None):
                # Check that the Grid survives canonical support geometry. Only
                # its phase state is needed here; the intervals belong to Cross.
                frame_phase = _checked_phase_cross_support(phase)[0]
            budget = photo_frame_registration_budget(frame_count=template.count, registration=cross,
                maximum_registered_runs_per_role=limits.max_registered_runs_per_role,
                maximum_fitted_observations=limits.max_fitted_observations,
                maximum_compatible_pairs=limits.max_compatible_pairs,
                maximum_evaluated_fits=limits.max_evaluated_fits,
                maximum_temporary_bytes=measurement_plan.pixel_bounds.max_peak_temporary_bytes,
                maximum_coherent_role_value_visits=max(0, measurement_plan.pixel_bounds.max_pixel_queries
                    - work.pixel_query_count - work.peak_source_value_visit_bound),
                prior_peak_temporary_bytes=photo_frame_early_live_temporary_bytes(
                    work, phase.receipt.peak_temporary_bytes, cross),
                following_reserved_temporary_bytes=cross_membership_storage_bound(cross,
                    top_measurement, bottom_measurement))
            frame_registration = register_photo_frame_cross_stage(phase=frame_phase,
                source_width_authority=source_frame_width_authority, sequence_edges=placement_sequence_edges,
                measurement_sets=measurement_sets, source_extent=field.source_extent,
                width_axis=width_axis, budget=budget, separator_rails=native_rails)
            work = replace(work, photo_frame_cross_role_value_visit_bound=(
                0 if frame_registration is None else frame_registration.work.source_value_visit_bound))
    if (cross.membership_receipt is None
            and cross.registered_top_run_count <= limits.max_registered_runs_per_role
            and cross.registered_bottom_run_count <= limits.max_registered_runs_per_role):
        cross = register_cross_membership(cross, top_measurement=top_measurement,
            divider_ordinals=divider_ordinals,
            bottom_measurement=bottom_measurement, width_axis=width_axis, height_axis=height_axis,
            height_scale_px_per_mm=scales.height_axis_px_per_mm,
            lane_reference_trace_px=width_authority.center, maximum_runs_per_role=limits.max_registered_runs_per_role,
            maximum_membership_visits=MAXIMUM_MEMBERSHIP_VISITS-(
                0 if frame_registration is None else frame_registration.own_membership_visit_count),
            initial_retained_scope_prefix_bytes=(
                0 if frame_registration is None else frame_registration.started_retained_byte_bound))
    frame_retained = 0 if frame_registration is None else frame_registration.started_retained_byte_bound
    base_cross = cross
    associations, association_work = associate_coarse_native_lines(
        coarse_support, measurement_sets, base_cross,
        maximum_value_visits=max(0, measurement_plan.pixel_bounds.max_pixel_queries
                                 - work.pixel_query_count - work.peak_source_value_visit_bound),
        maximum_temporary_bytes=max(0, measurement_plan.pixel_bounds.max_peak_temporary_bytes
                                    - work.late_stage_peak_temporary_bytes - frame_retained))
    work = replace(work, coarse_native_association_work=association_work,
                   peak_temporary_bytes=combined_measurement_peak(work.coverage_receipts,work.exterior_work,
                       work.sequence_connection_work,association_work,work.native_continuity_work,
                       width_chain_bytes,work.sequence_polarity_work,work.coherent_cross_role_work,
                       work.projection_snapshot_work,work.aggregate_edge_work,work.native_separator_core_work,work.contact_material_stage,
                       work.native_separator_rail_stage, work.native_source_terminal_work, work.native_compartment_work,
                       work.native_divider_work, work.optical_topology_work))
    continuity = prepare_native_continuity(
        field, base_cross, measurement_sets,
        maximum_value_visits=max(0, measurement_plan.pixel_bounds.max_pixel_queries
                                 - work.pixel_query_count - work.peak_source_value_visit_bound),
        maximum_temporary_bytes=max(0, measurement_plan.pixel_bounds.max_peak_temporary_bytes
                                    - work.late_stage_peak_temporary_bytes - frame_retained))
    if continuity is not None:
        work = replace(work, native_continuity_work=continuity.work,
            pixel_query_count=work.pixel_query_count + continuity.work.pixel_query_count,
            peak_temporary_bytes=combined_measurement_peak(work.coverage_receipts,work.exterior_work,
                work.sequence_connection_work,work.coarse_native_association_work,continuity.work,
                width_chain_bytes,work.sequence_polarity_work,work.coherent_cross_role_work,
                work.projection_snapshot_work,work.aggregate_edge_work,work.native_separator_core_work,work.contact_material_stage,
                work.native_separator_rail_stage, work.native_source_terminal_work, work.native_compartment_work,
                work.native_divider_work, work.optical_topology_work))
    measurement_plan.validate_measurement_receipt(
        pixel_query_count=work.pixel_query_count + work.peak_source_value_visit_bound,
        peak_temporary_bytes=work.peak_temporary_bytes)
    registered = RegisteredTemplateLane(**registered_inputs, coarse_native_associations=associations,
                                        native_continuity=continuity, measurement_work=work,
                                        native_divider_ordinals=divider_ordinals, optical_stock_topology=optical_stock)
    context = prepare_template_cross_context(
        registered, base_cross, template=template, phase=phase,
        source_geometry=source_geometry,
        source_frame_width_authority=source_frame_width_authority,
        source_extent=field.source_extent,
        photo_support_maximum_temporary_bytes=photo_frame_following_support_memory_bound(
            measurement_plan.pixel_bounds.max_peak_temporary_bytes, frame_registration,
            work.late_stage_peak_temporary_bytes, phase.receipt.peak_temporary_bytes + width_chain_bytes,
            cross.work_receipt.membership_cache_peak_temporary_bytes + width_chain_bytes,
            projection_snapshot_bytes=0 if snapshot_work is None else snapshot_work.retained_byte_bound),
    )
    source_geometry = context.source_scan_geometry
    phase = context.phase_competition
    cross_input = context.cross_input
    cross_competition = context.competition
    cross = context.registration
    top_bindings = context.top_bindings
    bottom_bindings = context.bottom_bindings
    registered_values = dict(registered.__dict__)
    registered_values["top_cross_bindings"] = top_bindings
    registered_values["bottom_cross_bindings"] = bottom_bindings
    registered_values["raw_cross_observations"] = cross.observations
    registered_values["cross_boundary_family_resolutions"] = (
        cross.family_resolutions
    )
    prepared_values = dict(
        **registered_values,
        cross_registration_work=cross.work_receipt,
        base_cross_registration=base_cross,
        photo_frame_registration_stage=frame_registration,
        complete_height_calibration=context.complete_height_calibration,
        template_spec=template,
        source_scan_geometry=source_geometry,
        source_frame_width_authority=source_frame_width_authority,
        phase_input=phase_input,
        phase_projection_snapshots=phase_projection_snapshots,
        cross_input=cross_input,
        phase_competition=phase,
        cross_competition=cross_competition,
        evidence_use_ledger=template_evidence_use_ledger(
            placement_sequence_edges,
            separator_bands,
            outer_material_boundaries,
            cross.observations,
            phase,
            cross_competition,
            (
                *cross_height_edge_resolutions,
                *broad_material_edge_resolutions,
            ),
        ),
    )
    # The original H exists here; retaining this exact object avoids later
    # reconstructing an input from a chosen/calibrated output. No refit or
    # pixel work is performed. The extra lifetime is admitted before return.
    parent = SimpleNamespace(**prepared_values)
    capture, capture_work = capture_initial_cross_source(context.initial_source_scan_geometry,
        maximum_work_units=measurement_plan.work_bounds.primary_output_qualification_work_units,
        maximum_temporary_bytes=max(0, measurement_plan.pixel_bounds.max_peak_temporary_bytes
            - current_output_parent_live_temporary_bytes(parent)))
    return PreparedTemplateLane(**prepared_values, initial_cross_source_input=capture,
        initial_cross_source_input_work_bound=capture_work)
