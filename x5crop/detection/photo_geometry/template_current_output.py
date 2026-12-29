"""Qualify the actual current primary without rebuilding an interpretation.

This evidence is necessary for an ordinary selected placement. It does not
choose a phase, close another producer's competition, or authorize a common
output. Existing complete-common authorities keep those responsibilities.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace

from ...domain import Box, EvidenceState, FiniteInterval
from ...formats import OUTPUT_PROTECTION_SPEC
from .model import BoundaryAxis
from .native_compartment_output import (
    OpticalOrdinalOutputProtection, cover_optical_compartments, cover_optical_ordinal_output,
    cover_registered_optical_compartments,
)
from .native_compartment_work import NativeCompartmentBudget
from .native_inferred_rim import InferredRimReview
from .native_leader_review import LeaderReviewInput
from .review_long_window import LongWindowReview
from .template_scan_sequence import ScanEndSelection, scan_end_cost, scan_end_selection
from .native_guarded_scene_aperture import GuardedSceneApertureFace, guarded_scene_aperture_supports
from .native_optical_compartments import OpticalCompartmentAttempt, measure_optical_compartments
from .native_scoped_optical_coverage import (
    ScopedOpticalAttempt, measure_scoped_optical_coverage, reserve_scoped_optical_domains,
)
from .source_geometry import SourceScanGeometry, SourceGeometryReconciliation
from .output_model import OutputBoundaryUse, OutputFootprint, DirectUseBudgetAssessment
from .template_adjacency_topology import PhaseCandidateAdjacencyAssessment
from .template_cross_model import CrossFailureKind, CrossFitStatus
from .template_feasible_geometry import FeasiblePlacementProjection
from .template_frame_width import SourceFrameWidthAuthority
from .template_native_grid_association import (
    NativeGridAssociationProof, assess_native_grid_association,
    native_grid_relation_ordinals, native_grid_work_bound, native_grid_bytes_bound,
)
from .template_output_qualification import (
    signed_stock_cross_supported,
    PhaseOutputGeometryFacts, PhaseMemberOutputGap, PhaseMemberCrossContext,
    PhaseMemberCrossInput, PhaseMemberCrossCompetition, IndependentGeometryCheck,
    inspect_independent_output_geometry, output_qualification_work_bound,
    output_qualification_bytes_bound,
)
from .template_phase_admission import (
    PhaseMemberAdmissionProof, assess_phase_member_admission,
    admission_proof_work_bound, admission_proof_bytes_bound,
)
from .template_placement import FormatPlacement, resolved_cross_support_domains_px
from .template_phase_model import PhaseFitStatus, SourceFrameWidthTopologyAssessment
from .template_raster_axis_coverage import (
    RasterAxisCoverage, plan_raster_axis_coverage, plan_scanner_stock_axis_coverage,
    raster_axis_coverage_bounds, raster_axis_output_footprint, scanner_stock_axis_input,
)
from .native_scanner_stock_partition import (
    ScannerStockPartitionAttempt, measure_raster_stock_ends, measure_scanner_stock_partition,
    raster_scanner_palette, scanner_stock_terminal_if_needed,
)
from .template_output import template_direct_use_budget_assessment
from .template_registration import membership_projection_coverage, local_cross_refinements_closed


@dataclass(frozen=True)
class InitialCrossSourceInput:
    """The actual pre-Cross source; H is still the independent window prior."""

    source_geometry: SourceScanGeometry

    def __post_init__(self):
        source = self.source_geometry
        prior = SourceScanGeometry.create(source.frame_spec, scale_authority=source.scale_authority)
        if source.height_state != prior.height_state:
            raise ValueError('initial Cross H must preserve the original scan-window prior')

    @property
    def work_bound(self):
        source = self.source_geometry
        a, b = len(source.width_state.vertices), len(source.height_state.vertices)
        return 512 + 32 * (a + b) + 8 * (a*a + b*b)

    @property
    def retained_byte_bound(self):
        source = self.source_geometry
        return (2048 + 256 * (len(source.width_state.vertices) + len(source.height_state.vertices))
            + 32 * len(source.width_state.observation_ids))


def capture_initial_cross_source(source, *, maximum_work_units, maximum_temporary_bytes):
    """Admit the additional lifetime before returning the prepared lane."""
    if maximum_work_units < 32:
        return None, 0
    a, b = len(source.width_state.vertices), len(source.height_state.vertices)
    work = 512 + 32 * (a + b) + 8 * (a*a + b*b)
    retained = 2048 + 256 * (a+b) + 32 * len(source.width_state.observation_ids)
    if work > maximum_work_units or retained + 4096 > maximum_temporary_bytes:
        return None, 32
    return InitialCrossSourceInput(source), work


@dataclass(frozen=True)
class CurrentOutputQualificationWork:
    maximum_work_units: int
    input_capture_work_bound: int
    planning_work_bound: int = 0
    membership_check_work_bound: int = 0
    admission_check_work_bound: int = 0
    native_grid_projection_work_bound: int = 0
    native_grid_lp_solve_count: int = 0
    geometry_check_work_bound: int = 0
    retained_byte_bound: int = 0
    peak_temporary_byte_bound: int = 0
    maximum_temporary_bytes: int = 0
    evaluated: bool = False
    inferred_rim_work_bound: int = 0
    leader_work_bound: int = 0
    long_window_work_bound: int = 0
    work_units: int = field(init=False)

    def __post_init__(self):
        values = tuple(value for name, value in self.__dict__.items() if name != 'evaluated')
        if (any(type(value) is not int or value < 0 for value in values)
                or type(self.evaluated) is not bool):
            raise ValueError('current output qualification work requires nonnegative integer bounds')
        units = (self.input_capture_work_bound + self.planning_work_bound
            + self.membership_check_work_bound + self.admission_check_work_bound
            + self.native_grid_projection_work_bound + self.native_grid_lp_solve_count
            + self.geometry_check_work_bound + self.inferred_rim_work_bound + self.leader_work_bound
            + self.long_window_work_bound)
        if (units > self.maximum_work_units
                or self.peak_temporary_byte_bound > self.maximum_temporary_bytes
                or self.retained_byte_bound > self.peak_temporary_byte_bound
                or self.native_grid_lp_solve_count and not self.native_grid_projection_work_bound
                or not self.evaluated and any((self.membership_check_work_bound,
                    self.admission_check_work_bound, self.native_grid_projection_work_bound,
                    self.native_grid_lp_solve_count, self.geometry_check_work_bound))):
            raise ValueError('current output qualification exceeded its original reserved work or memory')
        object.__setattr__(self, 'work_units', units)


@dataclass(frozen=True)
class MeasuredOpticalWindowInput:
    source_id: str
    lane_id: str
    query_id: str
    width_axis: BoundaryAxis
    intervals: tuple[tuple[FiniteInterval, FiniteInterval], ...]
    native_aperture_intervals: tuple[tuple[FiniteInterval, ...], ...]
    projection: FeasiblePlacementProjection

    def __post_init__(self):
        if (not self.source_id or not self.lane_id or not self.query_id or not isinstance(self.width_axis, BoundaryAxis)
                or not isinstance(self.projection, FeasiblePlacementProjection)
                or len(self.intervals) < 2 or len(self.intervals) != len(self.projection.frame_states)
                or len(self.intervals) != len(self.native_aperture_intervals)
                or any(len(items) > 2 or any(not isinstance(item, FiniteInterval) for item in items)
                       for items in self.native_aperture_intervals)):
            raise ValueError('measured optical windows lost their original compartment or fit')

    @property
    def work_bounds(self):
        frames = len(self.intervals)
        states = sum(map(len, self.projection.frame_states))
        return 2048 * frames + 512 * states, 32768 * frames + 128 * states


@dataclass(frozen=True)
class CurrentOutputEvidence:
    phase: PhaseOutputGeometryFacts
    width: SourceFrameWidthAuthority | None
    adjacency: PhaseCandidateAdjacencyAssessment
    cross_context: PhaseMemberCrossContext
    admission: PhaseMemberAdmissionProof
    native_grid: NativeGridAssociationProof | None
    source_reconciliation: SourceGeometryReconciliation
    placement: FormatPlacement
    outputs: tuple[OutputFootprint, ...]
    budgets: tuple[DirectUseBudgetAssessment, ...]
    raster_axis_coverage: RasterAxisCoverage | None = None
    optical_attempt: OpticalCompartmentAttempt | None = None
    optical_original_outputs: tuple[OutputFootprint, ...] = ()
    optical_ordinal_protection: OpticalOrdinalOutputProtection | None = None
    measured_optical_windows: MeasuredOpticalWindowInput | None = None
    scoped_optical_attempt: ScopedOpticalAttempt | None = None
    guarded_optical_intervals: tuple[tuple[FiniteInterval, FiniteInterval], ...] = ()
    guarded_scene_aperture_faces: tuple[GuardedSceneApertureFace, ...] = ()
    optical_adjacency: SourceFrameWidthTopologyAssessment | None = None
    scan_end_selection: ScanEndSelection | None = None
    signed_seam_checked: bool = False
    check: IndependentGeometryCheck = field(init=False)

    @property
    def covers_unresolved_cross(self):
        return (self.raster_axis_coverage is not None or bool(self.optical_original_outputs)
                and self.cross_context.competition.status == CrossFitStatus.UNRESOLVED)

    def __post_init__(self):
        optical = None if self.optical_attempt is None else self.optical_attempt.protection
        if (type(self.signed_seam_checked) is not bool
                or self.signed_seam_checked and self.optical_adjacency is None):
            raise ValueError('signed seam check requires the original optical adjacency')
        measured = self.measured_optical_windows
        scoped = self.scoped_optical_attempt
        scoped_coverage = None if scoped is None else scoped.coverage
        if self.optical_original_outputs and (optical is None and self.optical_ordinal_protection is None
                                              and measured is None and scoped_coverage is None
                                              and not self.guarded_optical_intervals
                                              or self.raster_axis_coverage is not None):
            raise ValueError('optical output has no independent source protection')
        if scoped is not None and (self.optical_attempt is not None
                or self.optical_ordinal_protection is not None or measured is not None or self.raster_axis_coverage is not None
                or scoped.work.lane_id != self.placement.lane_id or len(scoped.scope_ids) != self.placement.output_slot_count):
            raise ValueError('scoped optical output changed its source, scope, or original protection owner')
        if ((self.guarded_scene_aperture_faces or self.optical_adjacency is not None) and not self.guarded_optical_intervals
                or self.guarded_optical_intervals and (
                    len(self.guarded_optical_intervals) != self.placement.output_slot_count
                    or any(item is not None for item in (optical, measured, scoped, self.optical_ordinal_protection,
                                                        self.raster_axis_coverage)))):
            raise ValueError('guarded optical output must retain one original source protection owner')
        if self.optical_ordinal_protection is not None and (
                not self.optical_original_outputs or self.optical_attempt is not None):
            raise ValueError('optical ordinal output must retain one original crop and measurement owner')
        if measured is not None and (not isinstance(measured, MeasuredOpticalWindowInput)
                or self.optical_ordinal_protection is not None or self.optical_attempt is not None
                or self.raster_axis_coverage is not None or measured.projection.placement_id != self.placement.placement_id
                or measured.lane_id != self.placement.lane_id):
            raise ValueError('measured optical windows must use their original placement and one measurement owner')
        checked = inspect_independent_output_geometry(phase=self.phase, width=self.width,
            adjacency=self.adjacency, cross_context=self.cross_context, admission=self.admission,
            native_grid=self.native_grid, source_reconciliation=self.source_reconciliation,
            placement=self.placement, outputs=self.outputs, budgets=self.budgets, gaps=(),
            raster_axis_coverage=self.raster_axis_coverage, optical_compartment_protection=optical,
            optical_original_outputs=self.optical_original_outputs,
            optical_ordinal_protection=self.optical_ordinal_protection, measured_optical_windows=measured,
            scoped_optical_coverage=scoped_coverage, resolved_guarded_optical_intervals=self.guarded_optical_intervals,
            guarded_scene_aperture_faces=self.guarded_scene_aperture_faces, optical_adjacency=self.optical_adjacency,
            signed_seam_checked=self.signed_seam_checked,
            scan_end_selection=self.scan_end_selection)
        object.__setattr__(self, 'check', checked)


@dataclass(frozen=True)
class CurrentOutputQualification:
    lane_id: str
    proposal_placement_id: str | None
    proposal_geometry_ids: tuple[str, ...]
    evidence: CurrentOutputEvidence | None
    precondition_gap: PhaseMemberOutputGap | None
    precondition_detail: str | None
    work: CurrentOutputQualificationWork
    _prepared_parent: object | None = field(default=None, repr=False, compare=False)
    scanner_stock_attempt: ScannerStockPartitionAttempt | None = None
    inferred_rim_review: InferredRimReview | None = None
    leader_review: LeaderReviewInput | None = None
    long_window_review: LongWindowReview | None = None
    state: EvidenceState = field(init=False)
    geometry_state: EvidenceState = field(init=False)
    gap: PhaseMemberOutputGap | None = field(init=False)
    detail: str | None = field(init=False)

    @property
    def pre_frame_retained_byte_bound(self):
        if (self.scanner_stock_attempt is not None or self.inferred_rim_review is not None
                or self.leader_review is not None or self.long_window_review is not None):
            return 0
        return self.work.retained_byte_bound

    @property
    def pre_complete_phase_retained_byte_bound(self):
        # The three Review paths allocate their retained bodies after the
        # common-output attempt. None can replace a pre-existing retained body.
        if (self.inferred_rim_review is not None or self.leader_review is not None
                or self.long_window_review is not None):
            return 0
        return self.work.retained_byte_bound

    def __post_init__(self):
        if (not self.lane_id or len(set(self.proposal_geometry_ids)) != len(self.proposal_geometry_ids)
                or (self.evidence is None) != (self.precondition_gap is not None)
                or (self.precondition_gap is None) != (self.precondition_detail is None)
                or (self.evidence is not None) != self.work.evaluated):
            raise ValueError('current output qualification lost its actual proposal or evaluated scope')
        evidence = self.evidence
        attempt = self.scanner_stock_attempt
        window = self.long_window_review
        if (self.work.long_window_work_bound and (evidence is not None or attempt is not None
                or self.work.inferred_rim_work_bound or self.work.leader_work_bound
                or bool(self.work.retained_byte_bound) != (window is not None))
                or window is not None and (not self.work.long_window_work_bound
                    or window.runner.lane_id != self.lane_id
                    or window.runner.placement_id == self.proposal_placement_id
                    or tuple(o.geometry_id for o in window.originals) != self.proposal_geometry_ids
                    or len(window.runner_budgets) not in (0, len(window.originals)))):
            raise ValueError('long-axis Review changed its parents, work or selection authority')
        if (self.work.leader_work_bound and (evidence is not None or attempt is not None
                or self.work.inferred_rim_work_bound or bool(self.work.retained_byte_bound) != (self.leader_review is not None))
                or self.leader_review is not None and (not self.work.leader_work_bound
                    or tuple(item.geometry_id for item in self.leader_review.originals) != self.proposal_geometry_ids)):
            raise ValueError('leader Review lost its charged inputs or acquired output authority')
        if (self.work.inferred_rim_work_bound and (evidence is not None or attempt is not None)
                or self.inferred_rim_review is not None and (
                    not self.work.inferred_rim_work_bound or not self.work.retained_byte_bound
                    or len(self.inferred_rim_review.frame_pairs) != len(self.proposal_geometry_ids)
                    or not any(self.inferred_rim_review.frame_pairs))):
            raise ValueError('inferred short-edge Review cannot carry output authority or lose its charged parents')
        raster = None if evidence is None else evidence.raster_axis_coverage
        measured = None if raster is None else raster.scanner_stock
        if (attempt is not None and (not isinstance(attempt, ScannerStockPartitionAttempt)
                or attempt.work.lane_id != self.lane_id)
                or measured is not None and (attempt is None or attempt.proof.photo_limits != measured.measured_photo_limits
                    or attempt.proof.separations != measured.separations
                    or attempt.proof.shared_contacts != measured.shared_contacts)):
            raise ValueError('complete scanner-stock coverage lost its own measured source compartment proof')
        if evidence is None:
            state, gap, detail = EvidenceState.UNAVAILABLE, self.precondition_gap, self.precondition_detail
        else:
            if (evidence.placement.lane_id != self.lane_id
                    or evidence.placement.placement_id != self.proposal_placement_id
                    or tuple(output.geometry_id for output in evidence.outputs) != self.proposal_geometry_ids):
                raise ValueError('current qualification borrowed another proposal or output set')
            roles = len(evidence.phase.best.role_bindings)
            partial = len(evidence.phase.direct_role_binding_authority.aperture_domain_required_role_indices
                ) if evidence.phase.direct_role_binding_authority is not None else 0
            if (self.work.admission_check_work_bound != admission_proof_work_bound(roles)
                    or self.work.membership_check_work_bound < 256 + 8*(
                        len(evidence.cross_context.registration_observation_ids)
                        + len(evidence.cross_context.solver_top_observation_ids)
                        + len(evidence.cross_context.solver_bottom_observation_ids)
                        + len(evidence.cross_context.membership_scope_states))
                    or self.work.geometry_check_work_bound != output_qualification_work_bound(
                        roles, partial_role_count=partial)
                    or self.work.native_grid_projection_work_bound != (
                        0 if evidence.native_grid is None else native_grid_work_bound(roles))
                    or self.work.native_grid_lp_solve_count != (
                        0 if evidence.native_grid is None else evidence.native_grid.lp_solve_count)):
                raise ValueError('current qualification lost its own admission, geometry or native/Grid work')
            state, gap, detail = evidence.check.state, evidence.check.gap, evidence.check.detail
        object.__setattr__(self, 'state', state)
        object.__setattr__(self, 'geometry_state', EvidenceState.SUPPORTED
            if evidence is not None and evidence.check.geometry_supported else EvidenceState.UNAVAILABLE)
        object.__setattr__(self, 'gap', gap)
        object.__setattr__(self, 'detail', detail)


@dataclass(frozen=True)
class _MembershipPlan:
    admitted: bool
    planning_work: int
    work: int
    peak_bytes: int
    context_bytes: int
    detail: str | None = None
    planning_peak_bytes: int = 0


def signed_stock_windows_complete(qualification, phase, cross, *, source_output_count):
    """Only a fully protected current source can finish before optional Frame recovery."""
    if (qualification is None or qualification.state != EvidenceState.SUPPORTED
            or phase.status != PhaseFitStatus.RESOLVED or cross.status != CrossFitStatus.UNRESOLVED
            or cross.failure_kind != CrossFailureKind.NON_EQUIVALENT_FITS):
        return False
    evidence = qualification.evidence
    return (evidence is not None and evidence.optical_adjacency is not None
        and evidence.optical_adjacency == phase.source_frame_width_topology_assessment
        and evidence.phase == PhaseOutputGeometryFacts.from_phase(phase)
        and evidence.placement.cross_fit == cross.best and evidence.cross_context.competition.runner_up == cross.runner_up
        and evidence.covers_unresolved_cross and len(evidence.guarded_optical_intervals) == source_output_count
        and len(evidence.outputs) == source_output_count and len(evidence.optical_original_outputs) == source_output_count
        and evidence.source_reconciliation.lane_ids == (qualification.lane_id,))


def independent_cross_recovery_source(qualification, capture, *, source_output_count):
    """Use the actual independent H input when the global Cross set is unfinished.

    This starts no new measurement or solve and does not close a local scope.
    The existing complete native-Frame owner must establish the new output.
    A single lane must cover the entire source before its native H metrology
    may replace the unqualified global H. Other recovery triggers keep their
    original source input.
    """
    if type(source_output_count) is not int or source_output_count <= 0:
        raise ValueError('native Cross recovery requires the original whole-source count')
    if qualification is None or capture is None:
        return None
    if (not isinstance(qualification, CurrentOutputQualification)
            or not isinstance(capture, InitialCrossSourceInput)):
        raise TypeError('native Cross recovery requires its actual qualification and original source input')
    evidence = qualification.evidence
    if (evidence is not None and evidence.optical_original_outputs and evidence.measured_optical_windows is None
            and not evidence.guarded_optical_intervals):
        # The pixel proof was measured after the Frame attempt. Replay that
        # attempt's original inputs, including the unfinished Cross.
        original = evidence.optical_original_outputs
        evidence = replace(evidence, outputs=original, optical_attempt=None, optical_original_outputs=(),
            scoped_optical_attempt=None,
            optical_ordinal_protection=None,
            budgets=tuple(template_direct_use_budget_assessment(evidence.placement, output) for output in original))
    if evidence is None or evidence.check.gap != PhaseMemberOutputGap.CROSS_MEMBERSHIP_INCOMPLETE:
        return None
    if evidence.cross_context.initial_source_scan_geometry != capture.source_geometry:
        raise ValueError('native Cross recovery borrowed a different initial source input')
    if (evidence.source_reconciliation.lane_ids != (qualification.lane_id,)
            or source_output_count != evidence.placement.output_slot_count):
        return None
    return capture.source_geometry


def current_source_compartment_budget(lane, frame_cross, source_id, *, retained_primary_bytes):
    from .template_runtime_model import current_output_parent_live_temporary_bytes, photo_frame_post_gate_retained_byte_bound

    bounds = lane.measurement_plan.pixel_bounds
    live = (current_output_parent_live_temporary_bytes(lane) + retained_primary_bytes
            + photo_frame_post_gate_retained_byte_bound(frame_cross, None))
    visits = lane.measurement_work.pixel_query_count + lane.measurement_work.peak_source_value_visit_bound
    if frame_cross is not None:
        visits += frame_cross.work.source_value_visit_bound
    return NativeCompartmentBudget(source_id, lane.lane.domain.lane_id,
        available_value_visits=max(0, bounds.max_pixel_queries - visits),
        persistent_input_bytes=live, maximum_temporary_bytes=bounds.max_peak_temporary_bytes)


def scanner_stock_partition_inputs(phase, cross, terminal_stock, polarity, placement, source_width, reconciliation,
                                   *, divider=None):
    if (placement is None or reconciliation is None or reconciliation.lane_ids != (placement.lane_id,)
            or phase.status != PhaseFitStatus.RESOLVED
            or cross.status != CrossFitStatus.UNRESOLVED
            or cross.failure_kind != CrossFailureKind.LONGITUDINAL_PROJECTION_AUTHORITY_UNAVAILABLE
            or cross.aperture_aspect_ratio_authority.blocks_cross_resolution
            or source_width is None or source_width.state != EvidenceState.SUPPORTED
            or polarity is None or polarity.source is None
            or polarity.source.normalization_baseline is None
            or placement.cross_fit.boundary_use != OutputBoundaryUse.APERTURE_PAIR
            or placement.enclosing_support_aperture_authority.state == EvidenceState.CONTRADICTED):
        return None
    if placement.output_slot_count < 2:
        return None
    query = polarity.source.normalization_baseline.query
    if query.boundary_axis != placement.width_axis:
        return None
    terminal = scanner_stock_terminal_if_needed(terminal_stock, divider, query, placement.output_slot_count)
    if terminal is None:
        if raster_scanner_palette(divider, query, placement.output_slot_count) is None:
            return None
        short_length = divider.source_shape[1]
        reference = None
    elif terminal.plan.query_id != query.query_id or terminal.plan.width_axis != placement.width_axis:
        return None
    else:
        short_length = terminal.plan.source_shape[1]
        reference = next((item.reference for item in terminal.stock_reads if item.evidence is not None), None)
        if reference is None:
            return None
    source = placement.source_scan_geometry
    size = source.fixed_output_size
    if min(size.maximum_height_px, source.height_state.extent_projection_px().minimum *
            OUTPUT_PROTECTION_SPEC.maximum_protected_span_ratio) < short_length:
        return None
    return query, terminal, reference, source_width.width_px.minimum


def qualify_scanner_stock_partition(lane, qualification, frame_cross, field, content, proposal, placement,
                                    reconciliation):
    from .model import BoundaryAxis
    from .template_runtime_model import current_output_parent_live_temporary_bytes, photo_frame_post_gate_retained_byte_bound

    capture = lane.initial_cross_source_input
    if (qualification.evidence is not None or qualification.gap != PhaseMemberOutputGap.CROSS_UNRESOLVED
            or capture is None or placement is None or placement.source_scan_geometry != capture.source_geometry):
        return qualification
    inputs = scanner_stock_partition_inputs(lane.phase_competition, lane.cross_competition,
        lane.native_terminal_stock_faces, lane.sequence_polarity_views, placement,
        lane.source_frame_width_authority, reconciliation, divider=lane.native_divider_ordinals)
    if inputs is None:
        return qualification
    query, terminal, reference, width_lower = inputs
    pixels = field.source_rgb if placement.width_axis == BoundaryAxis.Y else field.source_rgb.transpose(1, 0, 2)
    work = current_source_compartment_budget(lane, frame_cross, field.source_id,
        retained_primary_bytes=qualification.work.retained_byte_bound)
    if terminal is None:
        measured = measure_raster_stock_ends(pixels, query, lane.native_divider_ordinals,
            placement.output_slot_count, width_lower, work, terminal_stock=lane.native_terminal_stock_faces)
    else:
        measured = measure_scanner_stock_partition(pixels, query, terminal, reference, content,
            placement.output_slot_count, width_lower, work)
    if measured is None:
        return qualification
    attempt = ScannerStockPartitionAttempt(measured, work.work(work.retained_bytes))
    if measured.photo_limits:
        remaining = (lane.measurement_plan.pixel_bounds.max_peak_temporary_bytes
            - current_output_parent_live_temporary_bytes(lane)
            - photo_frame_post_gate_retained_byte_bound(frame_cross, None) - attempt.work.retained_bytes)
        return qualify_current_primary(lane, proposal, placement, reconciliation,
            available_temporary_bytes=max(0, remaining), scanner_stock_attempt=attempt)
    return replace(qualification, scanner_stock_attempt=attempt)


def qualify_optical_compartments(lane, qualification, frame_cross, field, content):
    """Recover a current output whose uncertain Cross can be contained physically."""
    from .template_photo_frame_collection import PhotoFrameCrossFailureKind
    from .template_family_membership import MembershipState

    evidence = qualification.evidence
    if evidence is not None and (evidence.measured_optical_windows is not None or evidence.scoped_optical_attempt is not None
                                 or evidence.guarded_optical_intervals):
        return qualification
    measured = lane.native_optical_ordinals
    if (evidence is not None and measured is not None
            and qualification.gap == PhaseMemberOutputGap.CROSS_MEMBERSHIP_INCOMPLETE
            and lane.phase_competition.status == PhaseFitStatus.RESOLVED):
        protection = measured.output_protection
        outputs = cover_optical_ordinal_output(evidence.placement, evidence.outputs, protection)
        budgets = tuple(template_direct_use_budget_assessment(evidence.placement, item) for item in outputs)
        if outputs and all(budget.state == EvidenceState.SUPPORTED for budget in budgets):
            return replace(qualification, evidence=replace(evidence, optical_ordinal_protection=protection,
                optical_original_outputs=evidence.outputs, outputs=outputs, budgets=budgets))
    donor = lane.native_leading_role_stage
    read = None if donor is None else donor.interior_separator_read
    if (evidence is None or qualification.gap not in (PhaseMemberOutputGap.CROSS_MEMBERSHIP_INCOMPLETE,
                                                     PhaseMemberOutputGap.CROSS_UNRESOLVED)
            or lane.phase_competition.status != PhaseFitStatus.RESOLVED
            or frame_cross is not None and frame_cross.failure_kind != PhotoFrameCrossFailureKind.NATIVE_DOMAINS_UNAVAILABLE
            or evidence.placement.source_scan_geometry != evidence.cross_context.initial_source_scan_geometry
            or evidence.phase.direct_role_binding_authority.aperture_domain_required_role_indices
            or any(budget.state != EvidenceState.SUPPORTED for budget in evidence.budgets)):
        return qualification
    context = evidence.cross_context
    unresolved = qualification.gap == PhaseMemberOutputGap.CROSS_UNRESOLVED
    if unresolved:
        cross = context.competition
        if (cross.failure_kind != CrossFailureKind.NON_EQUIVALENT_FITS or cross.runner_up is None
                or cross.runner_up.boundary_use != OutputBoundaryUse.APERTURE_PAIR
                or evidence.placement.cross_fit.boundary_use != OutputBoundaryUse.APERTURE_PAIR
                or evidence.placement.enclosing_support_aperture_authority.state == EvidenceState.CONTRADICTED):
            return qualification
    elif (read is None or read.witness is None or read.reference is None
            or not context.membership_projection_complete or context.membership_state != MembershipState.COMPLETE
            or any(state != MembershipState.COMPLETE for state in context.membership_scope_states)):
        return qualification
    polarity = lane.sequence_polarity_views
    if polarity is None or polarity.source is None or polarity.source.normalization_baseline is None:
        return qualification
    query = polarity.source.normalization_baseline.query
    work = current_source_compartment_budget(lane, frame_cross, field.source_id,
        retained_primary_bytes=qualification.work.retained_byte_bound)
    reference = None if unresolved else read.reference
    donor_id = None if unresolved else donor.donor_band_id
    result = measure_optical_compartments(field, query, content, reference, donor_id,
        evidence.placement.output_slot_count, work, polarity=polarity, bands=lane.separator_bands)
    if result is None:
        return qualification
    outputs = cover_optical_compartments(evidence.placement, evidence.outputs, result.protection)
    budgets = tuple(template_direct_use_budget_assessment(evidence.placement, output) for output in outputs)
    if outputs and all(budget.state == EvidenceState.SUPPORTED for budget in budgets):
        return replace(qualification, evidence=replace(evidence, optical_attempt=result,
            optical_original_outputs=evidence.outputs, outputs=outputs, budgets=budgets))
    return replace(qualification, evidence=replace(evidence, optical_attempt=result))


def qualify_scoped_optical_compartments(lane, qualification, frame_cross, field, content):
    from .model import BoundaryAxis
    from .native_compartment_output import _cover_measured_intervals
    from .native_neighboring_output import (
        measure_neighboring_coverage, neighboring_context_supported, neighboring_scopes_complete, reserve_neighboring_scope,
    )
    from .template_lattice_photo_domain import LatticePhotoFrameDomain, PhotoFrameSpatialDomainBasis

    evidence = qualification.evidence
    divider = lane.native_divider_ordinals
    if (evidence is None or qualification.gap != PhaseMemberOutputGap.CROSS_UNRESOLVED
            or frame_cross is None or frame_cross.complete or divider is None or divider.connected_optical is None):
        return qualification
    context = evidence.cross_context
    cross = context.competition
    placement = evidence.placement
    neighboring = divider.connected_optical.neighboring_stock is not None
    rails = divider.connected_optical.connected_rails
    if (lane.phase_competition.status != PhaseFitStatus.RESOLVED
            or not neighboring and (rails is None or cross.failure_kind != CrossFailureKind.NON_EQUIVALENT_FITS
                or cross.runner_up is None or cross.runner_up.boundary_use != OutputBoundaryUse.APERTURE_PAIR)
            or placement.cross_fit.boundary_use != OutputBoundaryUse.APERTURE_PAIR
            or placement.source_scan_geometry != context.initial_source_scan_geometry
            or evidence.phase.direct_role_binding_authority.aperture_domain_required_role_indices
            or any(budget.state != EvidenceState.SUPPORTED for budget in evidence.budgets)):
        return qualification
    scopes = frame_cross.frame_scopes
    domains = tuple(scope.domain for scope in scopes)
    if (len(domains) != placement.output_slot_count
            or any(not isinstance(domain, LatticePhotoFrameDomain)
                   or domain.lattice_input.basis != PhotoFrameSpatialDomainBasis.DIRECT_LATTICE
                   or not domain.matches_sequence(lane.phase_competition.best) for domain in domains)):
        return qualification
    work = current_source_compartment_budget(lane, frame_cross, field.source_id,
                                             retained_primary_bytes=qualification.work.retained_byte_bound)
    pixels = field.source_rgb if placement.width_axis == BoundaryAxis.X else field.source_rgb.transpose(1, 0, 2)
    if neighboring:
        if (rails is not None or divider.width_axis != placement.width_axis
                or not neighboring_scopes_complete(frame_cross, domains)
                or not neighboring_context_supported(evidence.phase, evidence.width, context, placement, evidence.outputs)
                or content.lane_id != divider.lane_id
                or not reserve_neighboring_scope(domains, content.occupied_cell_count, work)):
            return qualification
        measured = measure_neighboring_coverage(pixels, divider, domains, evidence.phase.best, evidence.width,
                                               evidence.outputs, work)
    else:
        if not reserve_scoped_optical_domains(domains, rails, work):
            return qualification
        measured = measure_scoped_optical_coverage(pixels, rails, divider.partition, domains, evidence.outputs, work,
                                                    placement=placement)
    attempt = ScopedOpticalAttempt(tuple(scope.scope_id for scope in scopes), measured,
        work.work(0 if measured is None else work.retained_bytes))
    attempted = replace(qualification, evidence=replace(evidence, scoped_optical_attempt=attempt))
    if measured is None:
        return attempted
    try:
        outputs = _cover_measured_intervals(placement, evidence.outputs, measured.intervals)
    except ValueError:
        return attempted
    budgets = tuple(template_direct_use_budget_assessment(placement, output) for output in outputs)
    if not outputs or any(item.state != EvidenceState.SUPPORTED for item in budgets):
        return attempted
    qualified = replace(qualification, evidence=replace(evidence, scoped_optical_attempt=attempt,
        optical_original_outputs=evidence.outputs, outputs=outputs, budgets=budgets))
    return qualified if qualified.state == EvidenceState.SUPPORTED else attempted


def _membership_plan(lane, *, maximum_work_units, maximum_temporary_bytes):
    """Plan from complete frozen lengths before sorting or building unions."""
    observations = lane.raw_cross_observations
    inputs = lane.cross_input
    receipt = lane.cross_registration_work.membership
    scopes = () if receipt is None else receipt.scopes
    c = len(observations)
    b = len(inputs.top_bindings) + len(inputs.bottom_bindings)
    s = len(scopes)
    first = 32 + 16*s
    if first > maximum_work_units:
        return _MembershipPlan(False, 0, 0, 0, 0, 'membership length planning exceeds current work reserve')
    groups = sum(len(scope.maximal_member_groups) for scope in scopes)
    second = 64 + 16*(c+b+s+groups)
    if second > maximum_work_units:
        return _MembershipPlan(False, first, 0, 0, 0, 'membership group planning exceeds current work reserve')
    members = sum(len(group) for scope in scopes for group in scope.maximal_member_groups)
    planning = 128 + 16*(c+b+s+groups+members)
    planning_peak = 2048 + 128*c + 32*s
    if planning > maximum_work_units or planning_peak > maximum_temporary_bytes:
        return _MembershipPlan(False, second, 0, 0, 0, 'membership input planning exceeds current reserve')
    by_id = {observation.observation_id: observation for observation in observations}
    raw = sum(len(observation.transition_ids) for observation in observations)
    raw_max = max((len(observation.transition_ids) for observation in observations), default=0)
    anchors = sum(len(scope.anchor_observation_ids) for scope in scopes)
    represented_raw = sum(len(by_id[binding.observation_id].transition_ids)
        for binding in (*inputs.top_bindings, *inputs.bottom_bindings) if binding.observation_id in by_id)
    union_total = 0
    for scope in scopes:
        for group in scope.maximal_member_groups:
            size = sum(0 if identity not in by_id else len(by_id[identity].transition_ids) for identity in group)
            union_total += size
    # Solver lists are sorted per exact role/union key. Each retained group
    # still checks all returned identities and its literal raw union.
    work = 256 + 8*(c+b+s+members+anchors+4*represented_raw
        + raw*(1+raw_max.bit_length())
        + 3*union_total
        + members*(1+members.bit_length())
        + b*(1+b.bit_length()) + groups*(b+1))
    peak = planning_peak + 256*(raw+union_total+members+anchors+groups*b+c+b+s)
    context = 2048 + 32*(c+b+s)
    return _MembershipPlan(True, planning, work, peak, context,
        planning_peak_bytes=planning_peak)


def resolved_guarded_optical_intervals(guarded, phase, cross, placement, source_reconciliation, *,
                                       phase_resolved, optical_adjacency=None):
    """Bind the selected long-axis roles to their own complete measured photos."""
    from .native_literal_stock import literal_role_position, literal_stock_partition
    from .native_optical_compartments import NativeOpticalCompartmentProtection

    if (guarded is None
            or not phase_resolved or phase.best != placement.sequence_fit
            or cross.status != CrossFitStatus.UNRESOLVED
            or cross.best != placement.cross_fit
            or cross.aperture_aspect_ratio_authority.blocks_cross_resolution
            or source_reconciliation is None or source_reconciliation.lane_ids != (placement.lane_id,)
            or guarded.lane_id != placement.lane_id
            or placement.cross_fit.boundary_use != OutputBoundaryUse.APERTURE_PAIR
            or placement.photo_frame_measurement_scope is not None
            or placement.enclosing_support_aperture_authority.state == EvidenceState.CONTRADICTED
            or phase.direct_role_binding_authority is None):
        return (), ()
    direction = phase.best.template.direction
    ordinary = isinstance(guarded, NativeOpticalCompartmentProtection)
    literal = None if ordinary else literal_stock_partition(guarded)
    if ordinary or literal is not None:
        topology = guarded.topology if ordinary else literal.coverage
        axis = guarded.exterior.plan.width_axis if ordinary else guarded.width_axis
        if (topology is None or axis != placement.width_axis
                or cross.failure_kind != CrossFailureKind.NON_EQUIVALENT_FITS
                or cross.runner_up is None or cross.runner_up.boundary_use != OutputBoundaryUse.APERTURE_PAIR
                or optical_adjacency is None or optical_adjacency.state != EvidenceState.SUPPORTED):
            return (), ()
        supports = [(fact.relation_ordinal, fact.stock_adjacency_support)
                    for fact in optical_adjacency.facts if fact.stock_adjacency_support is not None]
        walls = topology.divider_intervals[::direction]
        if not supports or any(not 1 <= ordinal <= len(walls)
                or (item.source_id, item.query_id, item.divider_interval)
                != (guarded.source_id, guarded.query_id, walls[ordinal - 1]) for ordinal, item in supports):
            return (), ()
        front = topology.front if ordinary else None
        if front is not None:
            terminal = phase.best.role_bindings[-1 if front.increasing_side == (direction > 0) else 0]
            if terminal is None or terminal.observation_id != front.source_edge_id:
                return (), ()
        if ordinary:
            intervals, reads = guarded.photo_intervals, topology.aperture_reads
        else:
            opening = phase.best.role_bindings[0]
            if (direction != literal.direction or opening is None or opening.observation_id != topology.first_photo_id
                    or phase.direct_role_binding_authority.aperture_domain_required_role_indices):
                return (), ()
            intervals, reads = topology.intervals, ()
    else:
        if (not guarded.guarded_aperture_ready or optical_adjacency is not None
                or guarded.width_axis != placement.width_axis or guarded.roles.direction != direction
                or cross.failure_kind != CrossFailureKind.LONGITUDINAL_PROJECTION_AUTHORITY_UNAVAILABLE):
            return (), ()
        optical = guarded.connected_optical
        intervals, reads = optical.whole_photo_coverage.intervals, optical.scene_apertures
    if len(intervals) != placement.output_slot_count:
        return (), ()
    ordered = intervals[::direction]
    for index, (long, _) in enumerate(ordered):
        for role, binding in enumerate(phase.best.role_bindings[2 * index:2 * index + 2], 2 * index):
            if binding is None:
                continue
            own = binding.full_position_interval_px
            if literal is not None:
                own = literal_role_position(phase.best, role, long, literal)
                if own is None:
                    return (), ()
            if (max(own.minimum, long.minimum) > min(own.maximum, long.maximum)
                    or any(max(own.minimum, other.minimum) <= min(own.maximum, other.maximum)
                           for j, (other, _) in enumerate(ordered) if j != index)):
                return (), ()
    direct = phase.direct_role_binding_authority
    faces = tuple(row.face for role in direct.aperture_domain_required_role_indices
                  for row in reads if row.face is not None
                  and row.face.edge_id == phase.best.role_bindings[role].observation_id)
    if direct.aperture_domain_required_role_indices and not guarded_scene_aperture_supports(phase.best, direct, faces):
        return (), ()
    return intervals, faces


def guarded_current_window_bounds(outputs, adjacency, placement, available_work, available_bytes):
    """Reserve the ordinary optical union first. Rechecking a seam is optional."""
    vertices = tuple(len(output.mandatory_source_footprint) + 4 for output in outputs)
    work = 4096 * len(outputs) + 128 * sum(count * (count + 1) for count in vertices)
    size = 4096 * len(outputs) + 512 * sum(vertices)
    candidates = () if adjacency is None else tuple(f.inferred_role_indices[0] // 2 for f in adjacency.facts
        if f.stock_adjacency_support is not None and f.stock_adjacency_support.observed_seam_role_index is not None)
    if candidates and all(0 <= i < len(vertices) for i in candidates):
        lines = sum(len(b.line_evidence.physical_line_region.vertices)
                    for frame in placement.frames for b in (frame.start, frame.end)
                    if b.line_evidence is not None and b.line_evidence.physical_line_region is not None)
        corners = sum(len(o.envelope.feasible_source_footprint) for o in outputs)
        extra = 4096 * len(outputs) + 256 * (lines + corners + sum((2*vertices[i]+2)**2 for i in candidates))
        storage = 8192 * len(outputs) + 512 * (lines + corners + 2 * sum(vertices[i] for i in candidates))
        if work + extra <= available_work and size + storage <= available_bytes:
            return work + extra, size + storage, True
    return work, size, False


def qualify_current_primary(lane, proposal, placement, source_reconciliation, *, available_temporary_bytes,
                            scanner_stock_attempt=None, optical_projection=None):
    """Inspect the actual primary; never compose, refit or choose a candidate."""
    maximum = lane.measurement_plan.work_bounds.primary_output_qualification_work_units
    captured = lane.initial_cross_source_input
    capture_work = lane.initial_cross_source_input_work_bound
    proposed_id = None if proposal is None else proposal.placement_id
    ids = () if proposal is None else tuple(output.geometry_id for output in proposal.output_footprints)
    planning = 0
    planning_peak = 0

    def unavailable(gap, detail):
        work = CurrentOutputQualificationWork(maximum, capture_work, planning_work_bound=planning,
            peak_temporary_byte_bound=planning_peak, maximum_temporary_bytes=available_temporary_bytes)
        return CurrentOutputQualification(lane.lane.domain.lane_id, proposed_id,
            ids, None, gap, detail, work, _prepared_parent=lane, scanner_stock_attempt=scanner_stock_attempt)

    if captured is None:
        return unavailable(PhaseMemberOutputGap.WORK_BOUND_EXCEEDED, 'original Cross source input was not retained within the source reserve')
    phase = lane.phase_competition
    fit = phase.best
    if fit is None or placement is None or proposal is None or not proposal.output_footprints:
        return unavailable(PhaseMemberOutputGap.OUTPUT_UNAVAILABLE, 'current primary has no complete materialized output')
    base_planning = 128 + 32*len(fit.role_bindings) + 8*len(fit.role_bindings)**2
    if capture_work + base_planning > maximum:
        return unavailable(PhaseMemberOutputGap.WORK_BOUND_EXCEEDED, 'current geometry planning exceeds the original work reserve')
    planning = base_planning
    if source_reconciliation is None or source_reconciliation.source_geometry is None:
        return unavailable(PhaseMemberOutputGap.SOURCE_WIDTH_CONFLICT, 'the actual source lane states do not share a common geometry')
    outputs = proposal.output_footprints
    budgets = proposal.direct_use_budget_assessments
    scanner_stock = (None if scanner_stock_attempt is None else scanner_stock_axis_input(
        outputs, scanner_stock_attempt.proof.photo_limits, placement.width_axis,
        shared_contacts=scanner_stock_attempt.proof.shared_contacts, separations=scanner_stock_attempt.proof.separations))
    raster_proof = None
    raster_bytes = 0
    cross = lane.cross_competition
    guarded_intervals = guarded_faces = ()
    optical_adjacency = None
    if cross.status != CrossFitStatus.RESOLVED:
        source_domain = lane.phase_input.source_domain
        failure_kinds = ((CrossFailureKind.DIRECT_ROLE_AUTHORITY_UNAVAILABLE, CrossFailureKind.DIRECT_EVIDENCE_UNAVAILABLE)
            if scanner_stock is None else (CrossFailureKind.LONGITUDINAL_PROJECTION_AUTHORITY_UNAVAILABLE,))
        eligible = (cross.status == CrossFitStatus.UNRESOLVED and cross.best is not None
            and cross.failure_kind in failure_kinds
            and phase.status == PhaseFitStatus.RESOLVED and source_domain is not None
            and not cross.aperture_aspect_ratio_authority.blocks_cross_resolution
            and source_reconciliation.lane_ids == (placement.lane_id,)
            and placement.source_scan_geometry == captured.source_geometry)
        if eligible:
            extent = source_domain.source_extent
            box = Box(0, 0, extent.width, extent.height)
            if all(output.source_extent == extent and output.sampling_authority_box == box for output in outputs):
                visits, size = raster_axis_coverage_bounds(placement, scanner_stock=scanner_stock)
                if planning + visits + capture_work <= maximum and size <= available_temporary_bytes:
                    planning += visits
                    planning_peak = size
                    raster_proof = (plan_raster_axis_coverage(placement, phase, extent) if scanner_stock is None
                                    else plan_scanner_stock_axis_coverage(placement, phase, extent, scanner_stock))
                    if raster_proof is not None:
                        outputs = tuple(raster_axis_output_footprint(placement, output, raster_proof)
                                        for output in outputs)
                        budgets = tuple(template_direct_use_budget_assessment(placement, output)
                                        for output in outputs)
                        raster_bytes = size
        physical_cross_candidate = (
            cross.status == CrossFitStatus.UNRESOLVED and cross.failure_kind == CrossFailureKind.NON_EQUIVALENT_FITS
            and phase.status == PhaseFitStatus.RESOLVED and source_domain is not None
            and not cross.aperture_aspect_ratio_authority.blocks_cross_resolution
            and source_reconciliation.lane_ids == (placement.lane_id,)
            and placement.source_scan_geometry == captured.source_geometry
            and lane.cross_input.photo_frame_measurement_scope is None)
        divider = getattr(lane, 'native_divider_ordinals', None)
        if (raster_proof is None and scanner_stock_attempt is None and divider is not None
                and divider.guarded_aperture_ready and lane.phase_input.source_domain is not None
                and scanner_stock_partition_inputs(phase, cross, lane.native_terminal_stock_faces, lane.sequence_polarity_views,
                    placement, lane.source_frame_width_authority, source_reconciliation) is None):
            extent = lane.phase_input.source_domain.source_extent
            box = Box(0, 0, extent.width, extent.height)
            if (placement.source_scan_geometry == captured.source_geometry
                    and all(output.source_extent == extent and output.sampling_authority_box == box for output in outputs)):
                guarded_intervals, guarded_faces = resolved_guarded_optical_intervals(divider,
                    phase, cross, placement, source_reconciliation, phase_resolved=phase.status == PhaseFitStatus.RESOLVED)
        stock = getattr(lane, 'optical_stock_topology', None)
        from .native_literal_stock import literal_stock_partition
        if (physical_cross_candidate and (stock is not None and divider is None
                or stock is None and literal_stock_partition(divider) is not None)
                and raster_proof is None and scanner_stock_attempt is None):
            extent = source_domain.source_extent
            box = Box(0, 0, extent.width, extent.height)
            if all(output.source_extent == extent and output.sampling_authority_box == box for output in outputs):
                optical_adjacency = phase.source_frame_width_topology_assessment
                guarded_intervals, guarded_faces = resolved_guarded_optical_intervals(stock or divider, phase, cross, placement,
                    source_reconciliation, phase_resolved=True, optical_adjacency=optical_adjacency)
        neighboring_candidate = (cross.status == CrossFitStatus.UNRESOLVED
            and cross.failure_kind == CrossFailureKind.PAIR_SUPPORT_UNAVAILABLE
            and phase.status == PhaseFitStatus.RESOLVED and divider is not None and divider.connected_optical is not None
            and divider.connected_optical.neighboring_stock is not None
            and source_domain is not None and divider.roles == source_domain.native_ordinal_roles
            and phase.source_frame_width_topology_assessment is not None
            and phase.source_frame_width_topology_assessment.state == EvidenceState.SUPPORTED
            and source_reconciliation.lane_ids == (placement.lane_id,) and placement.source_scan_geometry == captured.source_geometry)
        if raster_proof is None and not physical_cross_candidate and not guarded_intervals and not neighboring_candidate:
            return unavailable(PhaseMemberOutputGap.CROSS_UNRESOLVED, 'the actual current Cross competition is unresolved')
    groups = lane.cross_input.longitudinal_support_domain_groups_px
    try:
        own = resolved_cross_support_domains_px(fit)
    except ValueError:
        return unavailable(PhaseMemberOutputGap.CROSS_CONTEXT_UNAVAILABLE, 'current geometry has no independently usable longitudinal domain')
    if (not groups or any(group != own for group in groups)
            or lane.cross_input.photo_frame_measurement_scope is not None):
        return unavailable(PhaseMemberOutputGap.CROSS_CONTEXT_UNAVAILABLE, 'current Cross input is not the same complete spatial requirement as this primary')
    adjacency = next((item for item in phase.retained_adjacency_assessments if item.fit == fit), None)
    if adjacency is None:
        return unavailable(PhaseMemberOutputGap.PHASE_GEOMETRY_UNAVAILABLE, 'the primary lacks its own final adjacency proof')
    roles = len(fit.role_bindings)
    relations = native_grid_relation_ordinals(fit)
    partial = 0 if phase.direct_role_binding_authority is None else len(
        phase.direct_role_binding_authority.aperture_domain_required_role_indices)
    admission_bound = admission_proof_work_bound(roles)
    grid_work = 0 if not relations else native_grid_work_bound(roles)
    check_work = output_qualification_work_bound(roles, partial_role_count=partial)
    scan_visits, scan_bytes = scan_end_cost(phase.competition_scopes, lane.phase_input)
    if capture_work + planning + scan_visits > maximum or raster_bytes + scan_bytes > available_temporary_bytes:
        return unavailable(PhaseMemberOutputGap.WORK_BOUND_EXCEEDED, 'scan sequence exceeds its original reserve')
    planning += scan_visits
    raster_bytes += scan_bytes
    plan = _membership_plan(lane, maximum_work_units=max(0, maximum-capture_work-planning),
        maximum_temporary_bytes=max(0, available_temporary_bytes-raster_bytes))
    planning += plan.planning_work
    planning_peak = max(planning_peak, plan.planning_peak_bytes+raster_bytes)
    if not plan.admitted:
        return unavailable(PhaseMemberOutputGap.WORK_BOUND_EXCEEDED, plan.detail)
    grid_bytes = 0 if not relations else native_grid_bytes_bound(roles)
    check_bytes = output_qualification_bytes_bound(roles)
    retained = admission_proof_bytes_bound(roles) + plan.context_bytes + grid_bytes + check_bytes + raster_bytes
    peak = max(plan.peak_bytes+raster_bytes, retained + max(grid_bytes, check_bytes))
    required = capture_work + planning + plan.work + admission_bound + grid_work + 2*len(relations) + check_work
    if required > maximum or peak > available_temporary_bytes:
        return unavailable(PhaseMemberOutputGap.WORK_BOUND_EXCEEDED, 'complete current qualification exceeds its original work or memory reserve')
    coverage = membership_projection_coverage(lane.cross_registration_work.membership,
        lane.raw_cross_observations, (*lane.cross_input.top_bindings, *lane.cross_input.bottom_bindings))
    membership = lane.cross_registration_work.membership
    context = PhaseMemberCrossContext(lane.source_scan_geometry, captured.source_geometry,
        PhaseMemberCrossInput(lane.cross_input.template, lane.cross_input.fixed_height_px,
            lane.cross_input.canonical_fixed_height_px, groups, lane.cross_input.photo_support_role_observation_ids,
            lane.cross_input.stock_cross_traces, lane.cross_input.scan_rail_witness),
        PhaseMemberCrossCompetition(cross.status, cross.best, cross.runner_up, cross.receipt,
            cross.failure_kind, cross.aperture_aspect_ratio_authority),
        None if membership is None else membership.state,
        () if membership is None else tuple(scope.state for scope in membership.scopes),
        coverage is not None, local_cross_refinements_closed(lane.cross_registration_work),
        tuple(binding.observation_id for binding in lane.cross_input.top_bindings),
        tuple(binding.observation_id for binding in lane.cross_input.bottom_bindings),
        tuple(observation.observation_id for observation in lane.raw_cross_observations),
        lane.cross_registration_work.photo_domain_support_work)
    admission = assess_phase_member_admission(fit, fit,
        holder_span_px=lane.phase_input.holder_span_px, source_domain=lane.phase_input.source_domain)
    geometry = PhaseOutputGeometryFacts.from_phase(phase)
    native = assess_native_grid_association(geometry, lane.source_frame_width_authority) if relations else None
    selection = None
    if (scan_visits and phase.status == PhaseFitStatus.RESOLVED and cross.status == CrossFitStatus.RESOLVED
            and source_reconciliation.lane_ids == (placement.lane_id,) and lane.native_divider_ordinals is not None
            and lane.native_divider_ordinals.roles == lane.phase_input.source_domain.native_ordinal_roles):
        selection = scan_end_selection(phase.competition_scopes, phase.current_competition_scope_id, fit,
                                       lane.phase_input.source_domain, lane.phase_input.observations)
    evidence = CurrentOutputEvidence(geometry, lane.source_frame_width_authority, adjacency,
        context, admission, native, source_reconciliation, placement,
        outputs, budgets, raster_proof, scan_end_selection=selection)
    if (guarded_intervals and evidence.check.gap == PhaseMemberOutputGap.CROSS_UNRESOLVED
            and (optical_adjacency is None or signed_stock_cross_supported(optical_adjacency, evidence.width, context))):
        from .native_signed_seam import cover_resolved_intervals

        visits, size, recheck = guarded_current_window_bounds(
            outputs, optical_adjacency, placement, maximum - required, available_temporary_bytes - peak)
        if required + visits <= maximum and peak + size <= available_temporary_bytes:
            planning += visits
            retained += size
            peak += size
            covered = cover_resolved_intervals(placement, outputs, guarded_intervals,
                                               optical_adjacency if recheck else None)
            evidence = replace(evidence, guarded_optical_intervals=guarded_intervals,
                               signed_seam_checked=recheck,
                               guarded_scene_aperture_faces=guarded_faces, optical_adjacency=optical_adjacency)
            if covered:
                assessed = tuple(template_direct_use_budget_assessment(placement, output) for output in covered)
                if all(budget.state == EvidenceState.SUPPORTED for budget in assessed):
                    evidence = replace(evidence, outputs=covered, budgets=assessed, optical_original_outputs=outputs)
    ordinals = None if optical_projection is None else lane.native_divider_ordinals
    clipped = None if ordinals is None else ordinals.clipped_optical
    direct_apertures = None if clipped is None else clipped.required_native_aperture_positions(fit)
    if (optical_projection is not None and clipped is not None and scanner_stock_attempt is None
            and direct_apertures is not None
            and phase.status == PhaseFitStatus.RESOLVED and evidence.check.gap == PhaseMemberOutputGap.CROSS_MEMBERSHIP_INCOMPLETE
            and source_reconciliation.lane_ids == (placement.lane_id,)
            and placement.source_scan_geometry == captured.source_geometry
            and placement.cross_fit.boundary_use == OutputBoundaryUse.ENCLOSING_SUPPORT_PAIR
            and placement.enclosing_support_aperture_authority.state == EvidenceState.SUPPORTED
            and not cross.aperture_aspect_ratio_authority.blocks_cross_resolution
            and not geometry.direct_role_binding_authority.aperture_domain_required_role_indices):
        optical = MeasuredOpticalWindowInput(ordinals.source_id, ordinals.lane_id, ordinals.query_id,
            ordinals.width_axis, clipped.photo_intervals, direct_apertures, optical_projection)
        visits, size = optical.work_bounds
        if required + visits <= maximum and peak + size <= available_temporary_bytes:
            planning += visits
            retained += size
            peak += size
            rebuilt = cover_registered_optical_compartments(placement, outputs, optical.intervals,
                                                           optical.projection, optical.native_aperture_intervals)
            assessed = tuple(template_direct_use_budget_assessment(placement, output) for output in rebuilt)
            if rebuilt and all(budget.state == EvidenceState.SUPPORTED for budget in assessed):
                evidence = replace(evidence, outputs=rebuilt, budgets=assessed, optical_original_outputs=outputs,
                                   measured_optical_windows=optical)
            else:
                evidence = replace(evidence, measured_optical_windows=optical)
    work = CurrentOutputQualificationWork(maximum, capture_work, planning,
        plan.work, admission_bound, grid_work, 0 if native is None else native.lp_solve_count,
        check_work, retained, peak, available_temporary_bytes, True)
    return CurrentOutputQualification(lane.lane.domain.lane_id, proposal.placement_id,
        ids, evidence, None, None, work, _prepared_parent=lane, scanner_stock_attempt=scanner_stock_attempt)
