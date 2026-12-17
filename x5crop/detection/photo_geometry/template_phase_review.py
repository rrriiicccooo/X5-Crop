"""Bounded independent reconstruction of retained phase explanations.

Each complete retained diagnostic owns one bounded Review attempt. Canonical
lane competition and Gate records remain outside this module.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from enum import Enum
from types import SimpleNamespace

from ...domain import EvidenceState
from ...run_local_identity import run_local_id
from ..gate_checks import GateGap, failure_fact
from .template_acceptability_features import (
    PLACEMENT_FEATURE_DEFINITIONS,
    PlacementAcceptabilityFeatures,
    build_placement_acceptability_features,
)
from .template_aspect_ratio_model import unavailable_aperture_aspect_ratio_authority
from .template_cross import fit_template_cross
from .template_cross_review import IndependentReviewCrossPreparation
from .template_cross_model import (
    CrossEvidence,
    CrossFailureKind,
    CrossFit,
    CrossFitCompetition,
    CrossFitStatus,
    CrossSearchReceipt,
    CrossRoleBinding,
    CrossBoundaryFamilyResolution,
    TemplateCrossInput,
)
from .template_feasible_geometry import project_format_placement
from .template_model import SequenceFit, TemplateSearchReceipt
from .line_observations import PhotoBoundaryObservation
from .observation_types import BoundaryEdgeObservation, SeparatorBandObservation
from .template_registration import CrossRegistrationWorkReceipt
from .coarse_strip_support import CoarseStripSupport
from .measurement_model import PhotoBoundaryMeasurementQuery
from .model import MINIMUM_INDEPENDENT_SUPPORT_REGIONS
from .template_measurement_plan_model import (
    MAX_CROSS_PAIRS, MAX_REGISTERED_QUERIES, MAXIMUM_PEAK_TEMPORARY_FIXED_ALLOWANCE_BYTES,
)
from .template_output import (
    output_footprint_from_template_placement,
    template_direct_use_budget_assessment,
)
from .template_phase_model import (
    NativeEndpointPhaseDiagnostic,
    NativePhaseRetention,
    NATIVE_PHASE_RETENTION_CLASS_COUNT,
    PhaseFitStatus,
)
from .template_projection_input_review import (
    MAX_PROJECTION_INPUT_PHASE_REVIEWS,
    ProjectionInputPhaseReviewDiagnostic,
    ProjectionInputPhaseRetention,
    projection_input_retained_byte_bound,
    projection_input_selection_temporary_bound,
    select_projection_input_phase_retention,
)
from .template_intrinsic_review_refit import (
    IntrinsicPhaseRefitResult,
    IntrinsicPhaseReviewDiagnostic,
    build_intrinsic_phase_refit,
    _temporary_byte_bound as _intrinsic_refit_temporary_byte_bound,
)
from .template_source_clipped import (
    SourceClippedPhaseDiagnostic,
    SourceClippedPhaseRetention,
    SOURCE_CLIPPED_CLASS_COUNT,
)
from .template_placement import (
    FormatPlacement,
    compose_format_placement,
    resolved_cross_support_domains_px,
)
from .template_runtime_model import (
    PreparedTemplateLane,
    TemplatePlacementProposal,
    TemplateProposalState,
    TemplateMeasurementWorkReceipt,
)
from .source_geometry import SourceScanGeometry


# Conservative receipt proxy for one temporary output geometry record.  The
# value is a fixed per-slot accounting constant, not a Cross search bound.
_REVIEW_OUTPUT_TEMPORARY_BYTES = 4096
_REVIEW_CROSS_FIT_TEMPORARY_BYTES = 1024
MAX_INDEPENDENT_PHASE_REVIEWS = (
    2 * NATIVE_PHASE_RETENTION_CLASS_COUNT + SOURCE_CLIPPED_CLASS_COUNT
)


def projection_input_review_capacity(completed_review_count: int) -> int:
    """Return the shared quota after all original Review sources complete."""
    if (type(completed_review_count) is not int
            or not 0 <= completed_review_count <= MAX_INDEPENDENT_PHASE_REVIEWS):
        raise ValueError("completed independent Reviews exceed the existing total bound")
    return min(
        MAX_PROJECTION_INPUT_PHASE_REVIEWS,
        MAX_INDEPENDENT_PHASE_REVIEWS - completed_review_count,
    )


def _review_peak_temporary_bound(
    *,
    cross_call_count: int,
    cross_evaluated_fit_count: int,
    placement_projection_count: int,
    output_evaluation_count: int,
) -> int:
    """Return the conservative live-structure bound for one review run."""

    cross_bound = (
        MAX_CROSS_PAIRS + cross_evaluated_fit_count * _REVIEW_CROSS_FIT_TEMPORARY_BYTES
        if cross_call_count
        else 0
    )
    placement_bound = (
        2048 + output_evaluation_count * _REVIEW_OUTPUT_TEMPORARY_BYTES
        if placement_projection_count
        else 0
    )
    return max(cross_bound, placement_bound)


class IndependentPhaseReviewKind(str, Enum):
    NATIVE_ENDPOINT = "native_endpoint"
    SOURCE_CLIPPED_TERMINAL = "source_clipped_terminal"
    INTRINSIC_REFIT = "intrinsic_refit"
    PROJECTION_INPUT = "projection_input"


class IndependentPhaseCrossChoice(str, Enum):
    BEST = "best"
    RUNNER_UP = "runner_up"


class IndependentPhaseReviewProducerStage(str, Enum):
    BEFORE_GLOBAL_SIZE_RECOVERY = "before_global_size_recovery"
    AFTER_GATE = "after_gate"


class IndependentPhaseCrossRunnerStatus(str, Enum):
    NOT_REQUESTED = "not_requested"
    CAPACITY_UNAVAILABLE = "capacity_unavailable"
    RUNNER_UNAVAILABLE = "runner_unavailable"
    RETAINED = "retained"
    SOURCE_CAPACITY_UNAVAILABLE = "source_capacity_unavailable"


def _original_review_count_bound(native_count: int, clipped_count: int) -> int:
    return min(MAX_INDEPENDENT_PHASE_REVIEWS,
        2 * native_count + clipped_count + MAX_PROJECTION_INPUT_PHASE_REVIEWS)


def _review_retained_byte_bound(role_count: int, output_count: int) -> int:
    return 2048 + role_count * 256 + output_count * _REVIEW_OUTPUT_TEMPORARY_BYTES


@dataclass(frozen=True)
class IndependentPhaseCrossRunnerBudget:
    prior_peak_temporary_bytes: int
    maximum_temporary_bytes: int

    def __post_init__(self) -> None:
        if any(type(value) is not int or value < 0 for value in (
                self.prior_peak_temporary_bytes, self.maximum_temporary_bytes)):
            raise ValueError("independent Cross runner source budget is invalid")


@dataclass(frozen=True)
class IndependentPhaseReviewLateParentContext:
    """Borrow only original parents absent from the ordinary report."""

    measurement_work: TemplateMeasurementWorkReceipt
    phase_receipt: TemplateSearchReceipt
    cross_registration_work: CrossRegistrationWorkReceipt
    cross_competition: CrossFitCompetition
    top_cross_bindings: tuple[CrossRoleBinding, ...]
    bottom_cross_bindings: tuple[CrossRoleBinding, ...]
    raw_cross_observations: tuple[PhotoBoundaryObservation, ...]
    cross_boundary_family_resolutions: tuple[CrossBoundaryFamilyResolution, ...]
    phase_observations: tuple[BoundaryEdgeObservation, ...]
    phase_separator_bands: tuple[SeparatorBandObservation, ...]
    phase_scope_evaluations: tuple[str, ...]
    registered_queries: tuple[PhotoBoundaryMeasurementQuery, ...]
    coarse_support: CoarseStripSupport

    def __post_init__(self) -> None:
        if (not isinstance(self.measurement_work, TemplateMeasurementWorkReceipt)
                or not isinstance(self.phase_receipt, TemplateSearchReceipt)
                or not isinstance(self.cross_registration_work, CrossRegistrationWorkReceipt)
                or not isinstance(self.cross_competition, CrossFitCompetition)
                or not isinstance(self.coarse_support, CoarseStripSupport)
                or not isinstance(self.registered_queries, tuple)
                or not 1 <= len(self.registered_queries) <= MAX_REGISTERED_QUERIES
                or any(not isinstance(query, PhotoBoundaryMeasurementQuery) for query in self.registered_queries)
                or any(not isinstance(value, tuple) for value in (
                    self.top_cross_bindings, self.bottom_cross_bindings,
                    self.raw_cross_observations, self.cross_boundary_family_resolutions,
                    self.phase_observations, self.phase_separator_bands, self.phase_scope_evaluations))):
            raise ValueError("independent Review lost its original typed late parents")

    @classmethod
    def from_prepared(cls, lane: PreparedTemplateLane) -> IndependentPhaseReviewLateParentContext:
        return cls(lane.measurement_work, lane.phase_competition.receipt, lane.cross_registration_work,
            lane.cross_competition, lane.top_cross_bindings, lane.bottom_cross_bindings,
            lane.raw_cross_observations, lane.cross_boundary_family_resolutions,
            lane.phase_input.observations, lane.phase_input.separator_bands,
            lane.phase_competition.competition_scope_evaluations,
            tuple(measured.query for measured in lane.measurement_sets), lane.coarse_support)

    def prepared(self, *, source_scan_geometry, template, base_cross_registration,
                 initial_cross_source_input, photo_frame_registration_stage):
        # Existing ordinary owners keep source, base registration, current
        # qualification, Frame stages and common output. No duplicate copy of
        # those payloads or the complete phase scopes is introduced here.
        return SimpleNamespace(measurement_work=self.measurement_work,
            phase_competition=SimpleNamespace(receipt=self.phase_receipt),
            cross_registration_work=self.cross_registration_work, cross_competition=self.cross_competition,
            top_cross_bindings=self.top_cross_bindings, bottom_cross_bindings=self.bottom_cross_bindings,
            raw_cross_observations=self.raw_cross_observations,
            cross_boundary_family_resolutions=self.cross_boundary_family_resolutions,
            source_scan_geometry=source_scan_geometry, output_slot_count=template.count,
            base_cross_registration=base_cross_registration, initial_cross_source_input=initial_cross_source_input,
            photo_frame_registration_stage=photo_frame_registration_stage)


@dataclass(frozen=True)
class IndependentPhaseCrossRunnerPlan:
    """Reserve the original worst-case Review pool before an extra compose."""

    budget: IndependentPhaseCrossRunnerBudget
    original_review_count_bound: int
    output_slot_count: int
    native_refit_possible: bool
    retention_peak_temporary_byte_bound: int
    parent_review_index: int
    parent_cross_receipt: CrossSearchReceipt
    refit_input_observation_count: int
    refit_input_band_count: int
    registered_query_count: int
    parent_cross_live_byte_bound: int = field(init=False)
    original_retained_byte_bound: int = field(init=False)
    original_scratch_byte_bound: int = field(init=False)
    runner_retained_byte_bound: int = field(init=False)
    metadata_peak_temporary_byte_bound: int = field(init=False)
    own_peak_temporary_byte_bound: int = field(init=False)
    required_source_peak_temporary_bytes: int = field(init=False)
    admitted: bool = field(init=False)

    def __post_init__(self) -> None:
        if (not isinstance(self.budget, IndependentPhaseCrossRunnerBudget)
                or not isinstance(self.parent_cross_receipt, CrossSearchReceipt)
                or type(self.native_refit_possible) is not bool
                or any(type(value) is not int or value < 0 for value in (
                    self.original_review_count_bound, self.output_slot_count,
                    self.retention_peak_temporary_byte_bound, self.parent_review_index,
                    self.refit_input_observation_count, self.refit_input_band_count, self.registered_query_count))
                or not 1 <= self.registered_query_count <= MAX_REGISTERED_QUERIES
                or not 1 <= self.original_review_count_bound < MAX_INDEPENDENT_PHASE_REVIEWS
                or self.output_slot_count < 1
                or self.parent_review_index >= self.original_review_count_bound
                or self.parent_cross_receipt.evaluated_fit_count > MAX_CROSS_PAIRS):
            raise ValueError("independent Cross runner plan changed its bounded original inputs")
        # SequenceFit.__post_init__ binds all four role vectors, including
        # None binding slots, to 2F. Native retention also binds its role_count
        # to each complete diagnostic ledger.
        role_count = 2 * self.output_slot_count
        original_retained = (self.original_review_count_bound
            * _review_retained_byte_bound(role_count, self.output_slot_count)
            + projection_input_retained_byte_bound(role_count, MAX_PROJECTION_INPUT_PHASE_REVIEWS))
        original_scratch = max(
            _review_peak_temporary_bound(cross_call_count=1,
                cross_evaluated_fit_count=MAX_CROSS_PAIRS + 1, placement_projection_count=1,
                output_evaluation_count=self.output_slot_count),
            projection_input_selection_temporary_bound(role_count,
                self.original_review_count_bound, MAX_PROJECTION_INPUT_PHASE_REVIEWS),
            max(MAXIMUM_PEAK_TEMPORARY_FIXED_ALLOWANCE_BYTES,
                _intrinsic_refit_temporary_byte_bound(
                    self.refit_input_observation_count, self.refit_input_observation_count,
                    self.refit_input_band_count, role_count, role_count)) if self.native_refit_possible else 0)
        parent_live = _review_peak_temporary_bound(cross_call_count=1,
            cross_evaluated_fit_count=self.parent_cross_receipt.evaluated_fit_count,
            placement_projection_count=0, output_evaluation_count=0)
        runner_retained = _review_retained_byte_bound(role_count, self.output_slot_count)
        # One capacity check, every possible original index, one budget check,
        # and the seven exact Review parent-context field comparisons. Only scalar
        # values and references are added; the complete parent payload stays
        # in its original reservation.
        metadata_peak = (256 + 64 * self.original_review_count_bound + 256
            + 20 * 64 + 256 + 13 * 64 + 2 * (256 + 64 * self.registered_query_count))
        own_peak = metadata_peak + max(self.retention_peak_temporary_byte_bound,
            original_retained + parent_live + runner_retained + original_scratch)
        required_peak = self.budget.prior_peak_temporary_bytes + own_peak
        for name, value in (
                ("parent_cross_live_byte_bound", parent_live),
                ("original_retained_byte_bound", original_retained),
                ("original_scratch_byte_bound", original_scratch),
                ("runner_retained_byte_bound", runner_retained),
                ("metadata_peak_temporary_byte_bound", metadata_peak),
                ("own_peak_temporary_byte_bound", own_peak),
                ("required_source_peak_temporary_bytes", required_peak),
                ("admitted", required_peak <= self.budget.maximum_temporary_bytes)):
            object.__setattr__(self, name, value)


@dataclass(frozen=True)
class IndependentPhaseCrossRunnerWork:
    capacity_evaluation_count: int
    review_scan_count: int
    source_budget_evaluation_count: int
    parent_context_field_check_count: int
    late_parent_reference_count: int
    registered_query_reference_count: int
    peak_temporary_bytes: int = field(init=False)

    def __post_init__(self) -> None:
        if (any(type(value) is not int or value < 0 for value in (
                self.capacity_evaluation_count, self.review_scan_count,
                self.source_budget_evaluation_count, self.parent_context_field_check_count,
                self.late_parent_reference_count, self.registered_query_reference_count))
                or self.capacity_evaluation_count not in (0, 1)
                or self.review_scan_count > MAX_INDEPENDENT_PHASE_REVIEWS
                or self.source_budget_evaluation_count not in (0, 1)
                or self.parent_context_field_check_count not in (0, 13, 20)
                or self.late_parent_reference_count not in (0, 13)
                or self.registered_query_reference_count > MAX_REGISTERED_QUERIES
                or bool(self.registered_query_reference_count) != bool(self.late_parent_reference_count)
                or not self.capacity_evaluation_count and (
                    self.review_scan_count or self.source_budget_evaluation_count
                    or self.parent_context_field_check_count or self.late_parent_reference_count
                    or self.registered_query_reference_count)):
            raise ValueError("independent Cross runner metadata work is invalid")
        object.__setattr__(self, "peak_temporary_bytes",
            256 * self.capacity_evaluation_count + 64 * self.review_scan_count
            + 256 * self.source_budget_evaluation_count + 64 * self.parent_context_field_check_count
            + (256 + 64 * self.late_parent_reference_count if self.late_parent_reference_count else 0)
            # One retained query-reference tuple plus the exact Prepared
            # comparison's temporary tuple. The queries remain borrowed.
            + (2 * (256 + 64 * self.registered_query_reference_count)
               if self.registered_query_reference_count else 0))


PhaseReviewDiagnostic = (
    NativeEndpointPhaseDiagnostic
    | SourceClippedPhaseDiagnostic
    | IntrinsicPhaseReviewDiagnostic
    | ProjectionInputPhaseReviewDiagnostic
)


def _phase_review_kind(diagnostic: PhaseReviewDiagnostic) -> IndependentPhaseReviewKind:
    if isinstance(diagnostic, NativeEndpointPhaseDiagnostic):
        return IndependentPhaseReviewKind.NATIVE_ENDPOINT
    if isinstance(diagnostic, SourceClippedPhaseDiagnostic):
        return IndependentPhaseReviewKind.SOURCE_CLIPPED_TERMINAL
    if isinstance(diagnostic, IntrinsicPhaseReviewDiagnostic):
        return IndependentPhaseReviewKind.INTRINSIC_REFIT
    if isinstance(diagnostic, ProjectionInputPhaseReviewDiagnostic):
        return IndependentPhaseReviewKind.PROJECTION_INPUT
    raise TypeError("independent phase review diagnostic is invalid")


def _review_placement_prefix(kind: IndependentPhaseReviewKind) -> str:
    return {
        IndependentPhaseReviewKind.NATIVE_ENDPOINT: "native-endpoint-review-placement",
        IndependentPhaseReviewKind.SOURCE_CLIPPED_TERMINAL: "source-clipped-review-placement",
        IndependentPhaseReviewKind.INTRINSIC_REFIT: "intrinsic-phase-review-placement",
        IndependentPhaseReviewKind.PROJECTION_INPUT: "projection-input-review-placement",
    }[kind]


class IndependentPhaseReviewFailureKind(str, Enum):
    """Independent failure reasons owned by one phase Review attempt."""

    INITIAL_HEIGHT_DEPENDENCY_UNAVAILABLE = "initial_height_dependency_unavailable"
    CROSS_INPUT_UNAVAILABLE = "cross_input_unavailable"
    CROSS_BOUND_EXCEEDED = "cross_bound_exceeded"
    CROSS_BEST_UNAVAILABLE = "cross_best_unavailable"
    COMPOSE_UNAVAILABLE = "compose_unavailable"
    PLACEMENT_PROJECTION_UNAVAILABLE = "placement_projection_unavailable"
    PLACEMENT_PROJECTION_BOUND_EXCEEDED = (
        "placement_projection_bound_exceeded"
    )
    OUTPUT_UNAVAILABLE = "output_unavailable"


@dataclass(frozen=True)
class IndependentPhaseReviewFailure:
    """One typed failure from the independent review path."""

    kind: IndependentPhaseReviewFailureKind
    detail: str

    def __post_init__(self) -> None:
        if not isinstance(self.kind, IndependentPhaseReviewFailureKind) or not self.detail:
            raise ValueError("independent phase review failure is incomplete")


@dataclass(frozen=True)
class IndependentPhaseReviewWorkReceipt:
    """Logical work and bounded temporary storage for one review attempt."""

    cross_call_count: int
    cross_evaluated_fit_count: int
    compose_call_count: int
    placement_projection_count: int
    extreme_evaluation_count: int
    output_evaluation_count: int
    output_count: int
    budget_evaluation_count: int
    feature_evaluation_count: int
    output_slot_count: int
    peak_temporary_bytes: int
    parent_cross_live_byte_bound: int = 0

    def __post_init__(self) -> None:
        values = (
            self.cross_call_count,
            self.cross_evaluated_fit_count,
            self.compose_call_count,
            self.placement_projection_count,
            self.extreme_evaluation_count,
            self.output_evaluation_count,
            self.output_count,
            self.budget_evaluation_count,
            self.feature_evaluation_count,
            self.output_slot_count,
            self.peak_temporary_bytes,
            self.parent_cross_live_byte_bound,
        )
        if any(type(value) is not int or value < 0 for value in values):
            raise ValueError("independent phase review work is invalid")
        if self.output_slot_count <= 0:
            raise ValueError("independent phase review requires output slots")
        if self.cross_call_count > 1 or self.compose_call_count > 1:
            raise ValueError("independent phase review repeats a bounded call")
        if self.placement_projection_count > 1:
            raise ValueError("independent phase review repeats placement projection")
        if self.cross_call_count == 0 and self.cross_evaluated_fit_count:
            raise ValueError("independent phase review counted an absent Cross call")
        if self.cross_evaluated_fit_count and self.cross_call_count != 1:
            raise ValueError("independent phase review Cross work lacks its call")
        if self.output_count > self.output_evaluation_count:
            raise ValueError("independent phase review retained too many outputs")
        if self.output_evaluation_count > self.output_slot_count:
            raise ValueError("independent phase review output work exceeds its slots")
        if self.output_count > self.output_slot_count:
            raise ValueError("independent phase review output count exceeds its slots")
        if self.budget_evaluation_count > self.output_evaluation_count:
            raise ValueError("independent phase review budget work exceeds outputs")
        if self.feature_evaluation_count not in {
            0,
            len(PLACEMENT_FEATURE_DEFINITIONS),
        }:
            raise ValueError("independent phase review feature work is not one vector")
        if self.extreme_evaluation_count > 130 * self.output_slot_count + 64:
            raise ValueError("independent phase review projection exceeds its bound")


class _IndependentPhaseCrossInputError(ValueError):
    """A constructor error that the builder maps to its typed own failure."""

    def __init__(self, kind: IndependentPhaseReviewFailureKind, detail: str) -> None:
        super().__init__(detail)
        self.kind = kind


def independent_phase_cross_input(
    original: TemplateCrossInput,
    source: SourceScanGeometry,
    fit: SequenceFit,
) -> TemplateCrossInput:
    """Build the independent DIRECT-only Cross input from one retained fit."""

    if not isinstance(original, TemplateCrossInput):
        raise TypeError("native endpoint Cross input requires TemplateCrossInput")
    if not isinstance(source, SourceScanGeometry):
        raise TypeError("native endpoint Cross input requires fresh source geometry")
    if not isinstance(fit, SequenceFit):
        raise TypeError("native endpoint Cross input requires SequenceFit")
    if original.template != fit.template:
        raise ValueError("native endpoint Cross input changed template identity")
    if (
        original.maximum_compatible_pairs > MAX_CROSS_PAIRS
        or original.maximum_evaluated_fits > MAX_CROSS_PAIRS
    ):
        raise _IndependentPhaseCrossInputError(
            IndependentPhaseReviewFailureKind.CROSS_INPUT_UNAVAILABLE,
            "original Cross bound exceeds the compiled owner bound",
        )
    initial_height = source.height_state.extent_projection_px()
    if (
        original.fixed_height_px != initial_height
        or original.canonical_fixed_height_px != initial_height.center
    ):
        raise _IndependentPhaseCrossInputError(
            IndependentPhaseReviewFailureKind.INITIAL_HEIGHT_DEPENDENCY_UNAVAILABLE,
            "original Cross fixed H or center differs from fresh source H",
        )
    try:
        review_domains = resolved_cross_support_domains_px(fit)
    except ValueError as error:
        raise _IndependentPhaseCrossInputError(
            IndependentPhaseReviewFailureKind.CROSS_INPUT_UNAVAILABLE,
            str(error),
        ) from error
    # Conditional DIRECT bindings remain in the provenance ledger.  The Cross
    # owner decides whether their family dependency leaves the result
    # unresolved; this constructor must not erase that explanation.
    def direct_bindings(bindings):
        # Unscoped records are already immutable DIRECT inputs. Rebuild only
        # the records whose photo-local support must actually be removed.
        for item in bindings:
            if item.evidence == CrossEvidence.DIRECT:
                if item.photo_domain_support is None:
                    yield item
                elif item.independent_support_region_count >= MINIMUM_INDEPENDENT_SUPPORT_REGIONS:
                    yield replace(item, photo_domain_support=None)

    top_bindings = tuple(direct_bindings(original.top_bindings))
    bottom_bindings = tuple(direct_bindings(original.bottom_bindings))
    return replace(
        original,
        fixed_height_px=initial_height,
        canonical_fixed_height_px=initial_height.center,
        top_bindings=top_bindings,
        bottom_bindings=bottom_bindings,
        longitudinal_support_domain_groups_px=(),
        review_support_domain_groups_px=(review_domains,),
        fitted_observation_count=len(top_bindings) + len(bottom_bindings),
        aperture_aspect_ratio_authority=unavailable_aperture_aspect_ratio_authority(),
        photo_support_role_observation_ids=(),
    )


def _review_placement_id(
    lane: PreparedTemplateLane,
    source: SourceScanGeometry,
    fit: SequenceFit,
    diagnostic: PhaseReviewDiagnostic,
    cross_input: TemplateCrossInput,
    cross_fit: CrossFit,
) -> str:
    if isinstance(diagnostic, ProjectionInputPhaseReviewDiagnostic):
        # The original scope digest already binds the complete member body.
        # Do not serialize both input/output fits again just to build this ID.
        return run_local_id(
            _review_placement_prefix(IndependentPhaseReviewKind.PROJECTION_INPUT),
            lane.lane.domain.lane_id,
            repr(source),
            (diagnostic.scope_id, diagnostic.member.record_ordinal),
            repr(cross_input),
            repr(cross_fit),
        )
    if not isinstance(diagnostic, NativeEndpointPhaseDiagnostic):
        return run_local_id(
            _review_placement_prefix(_phase_review_kind(diagnostic)),
            lane.lane.domain.lane_id,
            repr(source),
            repr(diagnostic),
            repr(cross_input),
            repr(cross_fit),
        )
    return run_local_id(
        "native-endpoint-review-placement",
        lane.lane.domain.lane_id,
        repr(source),
        repr(fit),
        repr(diagnostic.projection),
        (
            diagnostic.residual_compatible,
            diagnostic.terminal_role_indices,
            diagnostic.selection_basis.value,
        ),
        repr(cross_input),
        repr(cross_fit),
    )


def _proposal_gap(kind: IndependentPhaseReviewFailureKind) -> GateGap:
    return {
        IndependentPhaseReviewFailureKind.INITIAL_HEIGHT_DEPENDENCY_UNAVAILABLE: (
            GateGap.CROSS_AUTHORITY_UNAVAILABLE
        ),
        IndependentPhaseReviewFailureKind.CROSS_INPUT_UNAVAILABLE: (
            GateGap.CROSS_AUTHORITY_UNAVAILABLE
        ),
        IndependentPhaseReviewFailureKind.CROSS_BOUND_EXCEEDED: (
            GateGap.PRODUCER_BOUND_EXCEEDED
        ),
        IndependentPhaseReviewFailureKind.CROSS_BEST_UNAVAILABLE: (
            GateGap.CROSS_AUTHORITY_UNAVAILABLE
        ),
        IndependentPhaseReviewFailureKind.COMPOSE_UNAVAILABLE: (
            GateGap.COMPLETE_PLACEMENT_UNAVAILABLE
        ),
        IndependentPhaseReviewFailureKind.PLACEMENT_PROJECTION_UNAVAILABLE: (
            GateGap.OUTPUT_FOOTPRINT_UNAVAILABLE
        ),
        IndependentPhaseReviewFailureKind.PLACEMENT_PROJECTION_BOUND_EXCEEDED: (
            GateGap.PRODUCER_BOUND_EXCEEDED
        ),
        IndependentPhaseReviewFailureKind.OUTPUT_UNAVAILABLE: (
            GateGap.OUTPUT_FOOTPRINT_UNAVAILABLE
        ),
    }[kind]


def _unavailable_proposal(
    lane_id: str,
    placement: FormatPlacement | None,
    failure: IndependentPhaseReviewFailure,
    features: PlacementAcceptabilityFeatures | None,
) -> TemplatePlacementProposal:
    placement_id = None if placement is None or features is None else placement.placement_id
    return TemplatePlacementProposal(
        lane_id=lane_id,
        state=TemplateProposalState.UNAVAILABLE,
        placement_id=placement_id,
        output_footprints=(),
        direct_use_budget_assessments=(),
        acceptability_features=features if placement_id is not None else None,
        failure=failure_fact(_proposal_gap(failure.kind), detail=failure.detail),
    )


@dataclass(frozen=True)
class IndependentPhaseReview:
    """Typed output of one independent phase reconstruction."""

    phase_diagnostic: PhaseReviewDiagnostic
    source_scan_geometry: SourceScanGeometry
    cross_input: TemplateCrossInput | None
    cross_best: CrossFit | None
    cross_status: CrossFitStatus | None
    cross_failure_kind: CrossFailureKind | None
    cross_receipt: CrossSearchReceipt | None
    placement: FormatPlacement | None
    proposal: TemplatePlacementProposal
    failure: IndependentPhaseReviewFailure | None
    work: IndependentPhaseReviewWorkReceipt
    cross_choice: IndependentPhaseCrossChoice = IndependentPhaseCrossChoice.BEST
    parent_review_index: int | None = None
    cross_runner: CrossFit | None = None
    cross_runner_available: bool | None = None
    kind: IndependentPhaseReviewKind = field(init=False)
    scope: str = field(default="review_only", init=False)

    def __post_init__(self) -> None:
        if self.scope != "review_only":
            raise ValueError("independent phase review scope is invalid")
        if not isinstance(self.cross_choice, IndependentPhaseCrossChoice):
            raise TypeError("independent phase review Cross choice is invalid")
        is_runner = self.cross_choice == IndependentPhaseCrossChoice.RUNNER_UP
        if (self.cross_runner_available is not None and type(self.cross_runner_available) is not bool
                or not is_runner and (self.parent_review_index is not None or self.cross_runner is not None)
                or is_runner and (type(self.parent_review_index) is not int or self.parent_review_index < 0
                    or not isinstance(self.cross_runner, CrossFit)
                    or self.cross_runner_available is not True
                    or self.cross_status in {None, CrossFitStatus.BOUND_EXCEEDED}
                    or self.cross_best is None or self.cross_receipt is None)):
            raise ValueError("independent phase review changed its typed Cross parent or selection")
        diagnostic = self.phase_diagnostic
        object.__setattr__(self, "kind", _phase_review_kind(diagnostic))
        if not isinstance(self.source_scan_geometry, SourceScanGeometry):
            raise TypeError("independent phase review source geometry is invalid")
        if not isinstance(self.proposal, TemplatePlacementProposal):
            raise TypeError("independent phase review proposal is invalid")
        if not isinstance(self.work, IndependentPhaseReviewWorkReceipt):
            raise TypeError("independent phase review work is invalid")
        if self.work.output_slot_count != diagnostic.fit.template.count:
            raise ValueError("independent phase review changed template count")
        parent_cross_live = (0 if not is_runner else _review_peak_temporary_bound(
            cross_call_count=1,
            cross_evaluated_fit_count=self.cross_receipt.evaluated_fit_count,
            placement_projection_count=0,
            output_evaluation_count=0,
        ))
        required_peak = parent_cross_live + _review_peak_temporary_bound(
            cross_call_count=self.work.cross_call_count,
            cross_evaluated_fit_count=self.work.cross_evaluated_fit_count,
            placement_projection_count=self.work.placement_projection_count,
            output_evaluation_count=self.work.output_evaluation_count,
        )
        if (self.work.parent_cross_live_byte_bound != parent_cross_live
                or self.work.peak_temporary_bytes < required_peak
                or is_runner and self.work.peak_temporary_bytes != required_peak):
            raise ValueError("independent phase review peak receipt is below its bound")
        if self.cross_input is not None and not isinstance(
            self.cross_input,
            TemplateCrossInput,
        ):
            raise TypeError("independent phase review Cross input is invalid")
        if self.cross_input is not None and (
            self.cross_input.maximum_compatible_pairs > MAX_CROSS_PAIRS
            or self.cross_input.maximum_evaluated_fits > MAX_CROSS_PAIRS
        ):
            raise ValueError("independent phase review Cross input exceeds its owner bound")
        if self.cross_best is not None and not isinstance(self.cross_best, CrossFit):
            raise TypeError("independent phase review Cross best is invalid")
        if self.cross_status is not None and not isinstance(
            self.cross_status,
            CrossFitStatus,
        ):
            raise TypeError("independent phase review Cross status is invalid")
        if self.cross_failure_kind is not None and not isinstance(
            self.cross_failure_kind,
            CrossFailureKind,
        ):
            raise TypeError("independent phase review Cross failure is invalid")
        if self.cross_receipt is not None and not isinstance(
            self.cross_receipt,
            CrossSearchReceipt,
        ):
            raise TypeError("independent phase review Cross receipt is invalid")
        if self.failure is not None and not isinstance(
            self.failure,
            IndependentPhaseReviewFailure,
        ):
            raise TypeError("independent phase review failure is invalid")
        overflow_is_bound_failure = (
            self.cross_status == CrossFitStatus.BOUND_EXCEEDED
            and self.failure is not None
            and self.failure.kind == IndependentPhaseReviewFailureKind.CROSS_BOUND_EXCEEDED
        )
        if self.cross_input is not None and self.cross_receipt is not None:
            if (
                self.cross_receipt.evaluated_fit_bound
                > self.cross_input.maximum_evaluated_fits
                or self.cross_receipt.evaluated_fit_bound > MAX_CROSS_PAIRS
                or (
                    self.cross_receipt.evaluated_fit_count
                    > self.cross_input.maximum_evaluated_fits
                    and not overflow_is_bound_failure
                )
                or (
                    self.cross_receipt.evaluated_fit_count > MAX_CROSS_PAIRS
                    and not overflow_is_bound_failure
                )
            ):
                raise ValueError("independent phase review Cross receipt exceeds its bound")
        if (
            self.work.cross_evaluated_fit_count > MAX_CROSS_PAIRS
            and not overflow_is_bound_failure
        ):
            raise ValueError("independent phase review Cross work exceeds its bound")

        fit = diagnostic.fit
        initial_height = self.source_scan_geometry.height_state.extent_projection_px()
        if self.cross_input is not None:
            if self.cross_input.template != fit.template:
                raise ValueError("independent phase review Cross changed template")
            if self.cross_input.fixed_height_px != initial_height or (
                self.cross_input.canonical_fixed_height_px != initial_height.center
            ):
                raise ValueError("independent phase review Cross changed initial H")
            if self.cross_input.longitudinal_support_domain_groups_px:
                raise ValueError("independent phase review retained longitudinal authority")
            if self.cross_input.review_support_domain_groups_px != (
                resolved_cross_support_domains_px(fit),
            ):
                raise ValueError("independent phase review changed support domains")
            if self.cross_input.fitted_observation_count != (
                len(self.cross_input.top_bindings)
                + len(self.cross_input.bottom_bindings)
            ):
                raise ValueError("independent phase review changed fitted binding count")
            if self.cross_input.aperture_aspect_ratio_authority.state != EvidenceState.UNAVAILABLE:
                raise ValueError("independent phase review retained aspect authority")
            if any(
                binding.evidence != CrossEvidence.DIRECT
                for binding in (
                    *self.cross_input.top_bindings,
                    *self.cross_input.bottom_bindings,
                )
            ):
                raise ValueError("independent phase review Cross retained a non-direct binding")
            if self.cross_status is None:
                if any(
                    value is not None
                    for value in (
                        self.cross_best,
                        self.cross_failure_kind,
                        self.cross_receipt,
                    )
                ):
                    raise ValueError("independent phase review counted an absent Cross result")
            elif self.cross_receipt is None:
                raise ValueError("independent phase review Cross result lacks receipt")
        elif any(
            value is not None
            for value in (
                self.cross_best,
                self.cross_status,
                self.cross_failure_kind,
                self.cross_receipt,
            )
        ):
            raise ValueError("independent phase review Cross fields lack input")

        if self.cross_status == CrossFitStatus.RESOLVED:
            if self.cross_best is None or self.cross_failure_kind is not None:
                raise ValueError("resolved native endpoint Cross lacks a best fit")
            if self.cross_best.conditional_family_ids:
                raise ValueError("conditional native endpoint Cross cannot be resolved")
        elif self.cross_status is not None and self.cross_best is not None:
            if self.cross_best.template_id != fit.template.template_id:
                raise ValueError("native endpoint Cross best changed template")
        for cross_fit in (self.cross_best, self.cross_runner):
            if cross_fit is None:
                continue
            if cross_fit.template_id != fit.template.template_id or any(
                binding.evidence != CrossEvidence.DIRECT
                for binding in cross_fit.direct_bindings
            ):
                raise ValueError("native endpoint Cross best changed direct identity")
            if self.cross_input is None or any(
                (binding.role, binding.observation_id)
                not in {
                    (item.role, item.observation_id)
                    for item in (
                        *self.cross_input.top_bindings,
                        *self.cross_input.bottom_bindings,
                    )
                }
                for binding in cross_fit.direct_bindings
            ):
                raise ValueError("native endpoint Cross best escaped its input IDs")

        if self.placement is not None:
            if not isinstance(self.placement, FormatPlacement):
                raise TypeError("independent phase review placement is invalid")
            if (
                self.placement.sequence_fit != fit
                or self.placement.source_scan_geometry != self.source_scan_geometry
                or self.placement.global_lattice_authority is not None
                or self.selected_cross_fit is None
                or self.placement.cross_fit != self.selected_cross_fit
                or not self.placement.placement_id.startswith(
                    "independent-cross-runner-review-placement" if is_runner
                    else _review_placement_prefix(self.kind)
                )
            ):
                raise ValueError("independent phase review placement changed authority")
            if self.proposal.lane_id != self.placement.lane_id:
                raise ValueError("independent phase review proposal changed lane")
            if self.proposal.placement_id not in {
                None,
                self.placement.placement_id,
            }:
                raise ValueError("independent phase review proposal changed placement")
        elif self.proposal.placement_id is not None:
            raise ValueError("independent phase review retained an absent placement")

        if self.failure is None:
            if self.placement is None or self.proposal.state != TemplateProposalState.GENERATED:
                raise ValueError("independent phase review failure state is incomplete")
            if (
                self.work.cross_call_count != int(not is_runner)
                or self.work.compose_call_count != 1
                or self.work.placement_projection_count != 1
                or self.cross_receipt is None
            ):
                raise ValueError("generated independent phase review lacks one bounded call")
            if (
                len(self.proposal.output_footprints) != fit.template.count
                or len(self.proposal.direct_use_budget_assessments)
                != fit.template.count
                or self.proposal.acceptability_features is None
            ):
                raise ValueError("generated independent phase review lacks complete output")
        elif self.proposal.state != TemplateProposalState.UNAVAILABLE:
            raise ValueError("failed independent phase review generated a proposal")
        if self.failure is not None:
            kind = self.failure.kind
            if kind in {
                IndependentPhaseReviewFailureKind.INITIAL_HEIGHT_DEPENDENCY_UNAVAILABLE,
                IndependentPhaseReviewFailureKind.CROSS_INPUT_UNAVAILABLE,
            }:
                expected_calls = (0, 0, 0)
            elif kind in {
                IndependentPhaseReviewFailureKind.CROSS_BOUND_EXCEEDED,
                IndependentPhaseReviewFailureKind.CROSS_BEST_UNAVAILABLE,
            }:
                expected_calls = (1, 0, 0)
            elif kind == IndependentPhaseReviewFailureKind.COMPOSE_UNAVAILABLE:
                expected_calls = (1, 1, 0)
            else:
                expected_calls = (1, 1, 1)
            if is_runner:
                expected_calls = (0, *expected_calls[1:])
                if kind in {
                    IndependentPhaseReviewFailureKind.INITIAL_HEIGHT_DEPENDENCY_UNAVAILABLE,
                    IndependentPhaseReviewFailureKind.CROSS_INPUT_UNAVAILABLE,
                    IndependentPhaseReviewFailureKind.CROSS_BOUND_EXCEEDED,
                    IndependentPhaseReviewFailureKind.CROSS_BEST_UNAVAILABLE,
                }:
                    raise ValueError("independent Cross runner invented an earlier parent failure")
            if (
                (self.work.cross_call_count, self.work.compose_call_count,
                 self.work.placement_projection_count) != expected_calls
                or (self.placement is not None) != bool(expected_calls[2])
                or expected_calls[1] and self.selected_cross_fit is None
                or kind == IndependentPhaseReviewFailureKind.CROSS_BEST_UNAVAILABLE
                and self.cross_best is not None
                or kind == IndependentPhaseReviewFailureKind.CROSS_BOUND_EXCEEDED
                and self.cross_status != CrossFitStatus.BOUND_EXCEEDED
                or kind != IndependentPhaseReviewFailureKind.OUTPUT_UNAVAILABLE
                and self.work.output_evaluation_count != 0
                or kind == IndependentPhaseReviewFailureKind.OUTPUT_UNAVAILABLE
                and self.work.output_evaluation_count == 0
                or self.work.budget_evaluation_count != 0
                or self.proposal.acceptability_features is not None
            ):
                raise ValueError("independent phase review failure changed its bounded stage")
            if self.proposal.failure != failure_fact(_proposal_gap(kind), detail=self.failure.detail):
                raise ValueError("independent phase review changed its typed proposal failure")

        if self.cross_receipt is None:
            if self.work.cross_evaluated_fit_count:
                raise ValueError("independent phase review lost Cross receipt")
        elif self.work.cross_evaluated_fit_count != (0 if is_runner else self.cross_receipt.evaluated_fit_count):
            raise ValueError("independent phase review Cross work disagrees with receipt")
        if self.cross_status is None and self.work.cross_call_count:
            raise ValueError("independent phase review counted an absent Cross call")
        if self.cross_status is not None and self.work.cross_call_count != int(not is_runner):
            raise ValueError("independent phase review lost its Cross call")
        if not self.work.placement_projection_count and self.work.extreme_evaluation_count:
            raise ValueError("independent phase review counted absent projection work")
        if (
            (self.proposal.acceptability_features is None)
            != (self.work.feature_evaluation_count == 0)
        ):
            raise ValueError("independent phase review feature receipt disagrees")
        if self.proposal.acceptability_features is not None and len(
            self.proposal.acceptability_features.values
        ) != len(PLACEMENT_FEATURE_DEFINITIONS):
            raise ValueError("independent phase review feature vector is incomplete")
        if self.proposal.state == TemplateProposalState.GENERATED:
            if self.work.output_count != fit.template.count or (
                self.work.output_evaluation_count != fit.template.count
                or self.work.budget_evaluation_count != fit.template.count
                or self.work.feature_evaluation_count
                != len(PLACEMENT_FEATURE_DEFINITIONS)
            ):
                raise ValueError("generated independent phase review work is incomplete")
        elif self.work.output_count:
            raise ValueError("failed independent phase review retained outputs")

    @property
    def selected_cross_fit(self) -> CrossFit | None:
        return self.cross_runner if self.cross_choice == IndependentPhaseCrossChoice.RUNNER_UP else self.cross_best


@dataclass
class _IndependentPhaseCrossRunnerCapture:
    """One optional extra attempt, materialized while its original Cross lives."""

    budget: IndependentPhaseCrossRunnerBudget
    original_review_count_bound: int
    output_slot_count: int
    native_refit_possible: bool
    retention_peak_temporary_byte_bound: int
    next_review_index: int = 0
    review: IndependentPhaseReview | None = None
    plan: IndependentPhaseCrossRunnerPlan | None = None
    parent_context: IndependentPhaseReviewLateParentContext | None = None


def _build_independent_phase_review(
    lane: PreparedTemplateLane,
    diagnostic: PhaseReviewDiagnostic,
    *,
    capture: _IndependentPhaseCrossRunnerCapture | None = None,
    preparation: IndependentReviewCrossPreparation | None = None,
    parent: IndependentPhaseReview | None = None,
    cross_runner: CrossFit | None = None,
    parent_review_index: int | None = None,
) -> IndependentPhaseReview:
    """Run one bounded independent review reconstruction for a prepared lane."""

    if not isinstance(lane, PreparedTemplateLane):
        raise TypeError("independent phase review requires PreparedTemplateLane")
    fit = diagnostic.fit
    if fit.template != lane.template_spec:
        raise ValueError("independent phase review phase fit changed lane template")

    if parent is None:
        scales = lane.lane.scan_canvas.axis_scales
        if scales is None:
            raise ValueError("independent phase review requires scan-canvas scales")
        source = SourceScanGeometry.create(
            lane.source_scan_geometry.frame_spec,
            scale_authority=scales,
        )
    else:
        # Borrow the exact original objects. This is a second output recipe
        # under one same-call Cross, not a numerically matched cache lookup.
        source = parent.source_scan_geometry
    cross_input = None if parent is None else parent.cross_input
    cross_best = None if parent is None else parent.cross_best
    cross_status = None if parent is None else parent.cross_status
    cross_failure_kind = None if parent is None else parent.cross_failure_kind
    cross_receipt = None if parent is None else parent.cross_receipt
    cross_competition: CrossFitCompetition | None = None
    cross_runner_available = None if capture is None else False
    if parent is not None:
        cross_runner_available = True
    review_index = None
    if capture is not None:
        review_index = capture.next_review_index
        capture.next_review_index += 1
    placement: FormatPlacement | None = None
    failure: IndependentPhaseReviewFailure | None = None
    output_evaluation_count = 0
    output_count = 0
    budget_evaluation_count = 0
    feature_evaluation_count = 0
    cross_call_count = 0
    cross_evaluated_fit_count = 0
    compose_call_count = 0
    placement_projection_count = 0
    extreme_evaluation_count = 0
    features: PlacementAcceptabilityFeatures | None = None
    proposal: TemplatePlacementProposal | None = None

    if parent is None:
        try:
            cross_input = independent_phase_cross_input(
                lane.cross_input,
                source,
                fit,
            )
        except _IndependentPhaseCrossInputError as error:
            if preparation is not None:
                preparation.clear()
            failure = IndependentPhaseReviewFailure(error.kind, str(error))

    if failure is None and parent is None:
        assert cross_input is not None
        cross_call_count = 1
        cross_competition = fit_template_cross(cross_input, independent_review_preparation=preparation)
        if not isinstance(cross_competition, CrossFitCompetition):
            raise TypeError(
                "independent Cross owner returned an invalid competition"
            )
        cross_status = cross_competition.status
        cross_failure_kind = cross_competition.failure_kind
        cross_receipt = cross_competition.receipt
        cross_best = cross_competition.best
        cross_evaluated_fit_count = cross_receipt.evaluated_fit_count
        if capture is not None:
            cross_runner_available = (
                cross_status != CrossFitStatus.BOUND_EXCEEDED
                and cross_competition.runner_up is not None
            )
        if cross_status == CrossFitStatus.BOUND_EXCEEDED:
            failure = IndependentPhaseReviewFailure(
                IndependentPhaseReviewFailureKind.CROSS_BOUND_EXCEEDED,
                cross_competition.reason or "independent Cross bound exceeded",
            )
        overflow_is_bound_failure = (
            cross_status == CrossFitStatus.BOUND_EXCEEDED
            and failure is not None
            and failure.kind == IndependentPhaseReviewFailureKind.CROSS_BOUND_EXCEEDED
        )
        if (
            cross_receipt.evaluated_fit_bound > cross_input.maximum_evaluated_fits
            or cross_receipt.evaluated_fit_bound > MAX_CROSS_PAIRS
            or (
                cross_receipt.evaluated_fit_count
                > cross_input.maximum_evaluated_fits
                and not overflow_is_bound_failure
            )
            or (
                cross_receipt.evaluated_fit_count > MAX_CROSS_PAIRS
                and not overflow_is_bound_failure
            )
        ):
            raise ValueError("independent Cross receipt exceeds its input or owner bound")
    selected_cross_fit = cross_best if parent is None else cross_runner
    if failure is None:
        if selected_cross_fit is None:
            failure = IndependentPhaseReviewFailure(
                IndependentPhaseReviewFailureKind.CROSS_BEST_UNAVAILABLE,
                (cross_competition.reason if cross_competition is not None else None)
                or "independent Cross has no best fit",
            )
        elif failure is None:
            compose_call_count = 1
            try:
                placement = compose_format_placement(
                    lane_id=lane.lane.domain.lane_id,
                    frame_spec=source.frame_spec,
                    source_scan_geometry=source,
                    sequence_fit=fit,
                    global_lattice_authority=None,
                    cross_fit=selected_cross_fit,
                    width_axis=lane.width_axis,
                    height_axis=lane.height_axis,
                    width_authority_px=lane.width_authority_px,
                    height_authority_px=lane.height_authority_px,
                    template=fit.template,
                    terminal_stock_protections=(() if lane.phase_input.source_domain is None else
                        lane.phase_input.source_domain.terminal_stock_protections),
                    placement_id=(run_local_id(
                        "independent-cross-runner-review-placement",
                        lane.lane.domain.lane_id,
                        parent_review_index,
                    ) if parent is not None else _review_placement_id(
                        lane,
                        source,
                        fit,
                        diagnostic,
                        cross_input,
                        cross_best,
                    )),
                )
            except ValueError as error:
                failure = IndependentPhaseReviewFailure(
                    IndependentPhaseReviewFailureKind.COMPOSE_UNAVAILABLE,
                    str(error),
                )
            if failure is None:
                placement_projection_count = 1
                try:
                    projection = project_format_placement(placement)
                    extreme_evaluation_count = projection.extreme_evaluation_count
                except ValueError as error:
                    failure = IndependentPhaseReviewFailure(
                        IndependentPhaseReviewFailureKind.PLACEMENT_PROJECTION_UNAVAILABLE,
                        str(error),
                    )
                if failure is None and extreme_evaluation_count > 130 * fit.template.count + 64:
                    failure = IndependentPhaseReviewFailure(
                        IndependentPhaseReviewFailureKind.PLACEMENT_PROJECTION_BOUND_EXCEEDED,
                        "independent placement projection exceeded 130F+64",
                    )
                elif failure is None:
                    outputs = []
                    try:
                        for ordinal in range(1, fit.template.count + 1):
                            output_evaluation_count += 1
                            outputs.append(
                                output_footprint_from_template_placement(
                                    placement,
                                    projection,
                                    lane=lane.lane,
                                    lane_ordinal=ordinal,
                                    layout=lane.layout,
                                )
                            )
                    except ValueError as error:
                        failure = IndependentPhaseReviewFailure(
                            IndependentPhaseReviewFailureKind.OUTPUT_UNAVAILABLE,
                            str(error),
                        )
                    if failure is None:
                        budgets = []
                        for output in outputs:
                            budget_evaluation_count += 1
                            budgets.append(
                                template_direct_use_budget_assessment(
                                    placement,
                                    output,
                                )
                            )
                        output_count = len(outputs)
                        features = build_placement_acceptability_features(
                            placement,
                            tuple(outputs),
                            tuple(budgets),
                        )
                        feature_evaluation_count = len(features.values)
                        proposal = TemplatePlacementProposal(
                            lane_id=lane.lane.domain.lane_id,
                            state=TemplateProposalState.GENERATED,
                            placement_id=placement.placement_id,
                            output_footprints=tuple(outputs),
                            direct_use_budget_assessments=tuple(budgets),
                            acceptability_features=features,
                            failure=None,
                        )
    if proposal is None:
        assert failure is not None
        proposal = _unavailable_proposal(
            lane.lane.domain.lane_id,
            placement,
            failure,
            features,
        )

    parent_cross_live_byte_bound = (0 if parent is None else _review_peak_temporary_bound(
        cross_call_count=1,
        cross_evaluated_fit_count=parent.cross_receipt.evaluated_fit_count,
        placement_projection_count=0,
        output_evaluation_count=0,
    ))
    peak_temporary_bytes = parent_cross_live_byte_bound + _review_peak_temporary_bound(
        cross_call_count=cross_call_count,
        cross_evaluated_fit_count=cross_evaluated_fit_count,
        placement_projection_count=placement_projection_count,
        output_evaluation_count=output_evaluation_count,
    )
    work = IndependentPhaseReviewWorkReceipt(
        cross_call_count=cross_call_count,
        cross_evaluated_fit_count=cross_evaluated_fit_count,
        compose_call_count=compose_call_count,
        placement_projection_count=placement_projection_count,
        extreme_evaluation_count=extreme_evaluation_count,
        output_evaluation_count=output_evaluation_count,
        output_count=output_count,
        budget_evaluation_count=budget_evaluation_count,
        feature_evaluation_count=feature_evaluation_count,
        output_slot_count=fit.template.count,
        peak_temporary_bytes=peak_temporary_bytes,
        parent_cross_live_byte_bound=parent_cross_live_byte_bound,
    )
    review = IndependentPhaseReview(
        phase_diagnostic=diagnostic,
        source_scan_geometry=source,
        cross_input=cross_input,
        cross_best=cross_best,
        cross_status=cross_status,
        cross_failure_kind=cross_failure_kind,
        cross_receipt=cross_receipt,
        placement=placement,
        proposal=proposal,
        failure=failure,
        work=work,
        cross_choice=(IndependentPhaseCrossChoice.BEST if parent is None else IndependentPhaseCrossChoice.RUNNER_UP),
        parent_review_index=parent_review_index,
        cross_runner=cross_runner,
        cross_runner_available=cross_runner_available,
    )
    if capture is not None and capture.plan is None and cross_runner_available:
        # The first eligible original attempt owns the one extra slot even
        # when its best or its runner output recipe fails. Never try a later
        # parent to replace that failure.
        assert cross_competition is not None
        capture.parent_context = IndependentPhaseReviewLateParentContext.from_prepared(lane)
        capture.plan = IndependentPhaseCrossRunnerPlan(capture.budget,
            capture.original_review_count_bound, capture.output_slot_count,
            capture.native_refit_possible, capture.retention_peak_temporary_byte_bound,
            review_index, cross_competition.receipt,
            len(capture.parent_context.phase_observations), len(capture.parent_context.phase_separator_bands),
            len(capture.parent_context.registered_queries))
        if capture.plan.admitted:
            capture.review = _build_independent_phase_review(
                lane, diagnostic, parent=review, cross_runner=cross_competition.runner_up,
                parent_review_index=review_index,
            )
    return review


@dataclass(frozen=True)
class IndependentPhaseReviewPortfolio:
    """Complete class attempts and conditional intrinsic refits, all Review-only."""

    native_phase_retention: NativePhaseRetention | None
    reviews: tuple[IndependentPhaseReview, ...]
    source_clipped_phase_retention: SourceClippedPhaseRetention | None = None
    intrinsic_refits: tuple[IntrinsicPhaseRefitResult, ...] = ()
    projection_input_retention: ProjectionInputPhaseRetention | None = None
    producer_stage: IndependentPhaseReviewProducerStage = IndependentPhaseReviewProducerStage.AFTER_GATE
    cross_runner_requested: bool = False
    cross_runner_budget: IndependentPhaseCrossRunnerBudget | None = None
    cross_runner_plan: IndependentPhaseCrossRunnerPlan | None = None
    cross_runner_parent_context: IndependentPhaseReviewLateParentContext | None = None
    original_review_count_bound: int = field(init=False)
    cross_runner_status: IndependentPhaseCrossRunnerStatus = field(init=False)
    cross_runner_work: IndependentPhaseCrossRunnerWork = field(init=False)
    scope: str = field(default="review_only", init=False)
    peak_temporary_bytes: int = field(init=False)

    def __post_init__(self) -> None:
        native = self.native_phase_retention
        clipped = self.source_clipped_phase_retention
        raw = self.projection_input_retention
        if native is not None and not isinstance(native, NativePhaseRetention):
            raise TypeError("independent phase portfolio native retention is invalid")
        if clipped is not None and not isinstance(clipped, SourceClippedPhaseRetention):
            raise TypeError("independent phase portfolio source retention is invalid")
        if raw is not None and not isinstance(raw, ProjectionInputPhaseRetention):
            raise TypeError("independent phase portfolio input retention is invalid")
        if (not isinstance(self.producer_stage, IndependentPhaseReviewProducerStage)
                or type(self.cross_runner_requested) is not bool
                or self.producer_stage == IndependentPhaseReviewProducerStage.BEFORE_GLOBAL_SIZE_RECOVERY
                and self.cross_runner_requested):
            raise ValueError("independent phase portfolio changed its runner producer request")
        if (self.cross_runner_requested != isinstance(self.cross_runner_budget, IndependentPhaseCrossRunnerBudget)
                or not self.cross_runner_requested and self.cross_runner_budget is not None
                or self.cross_runner_plan is not None
                    and not isinstance(self.cross_runner_plan, IndependentPhaseCrossRunnerPlan)
                or (self.cross_runner_plan is not None) != isinstance(
                    self.cross_runner_parent_context, IndependentPhaseReviewLateParentContext)
                or self.cross_runner_plan is None and self.cross_runner_parent_context is not None):
            raise ValueError("independent phase portfolio lost its source runner budget")
        if (
            not isinstance(self.reviews, tuple)
            or not 0 <= len(self.reviews) <= MAX_INDEPENDENT_PHASE_REVIEWS
            or (not self.reviews and raw is None)
            or any(not isinstance(item, IndependentPhaseReview) for item in self.reviews)
            or not isinstance(self.intrinsic_refits, tuple)
            or len(self.intrinsic_refits) > NATIVE_PHASE_RETENTION_CLASS_COUNT
            or any(not isinstance(item, IntrinsicPhaseRefitResult) for item in self.intrinsic_refits)
        ):
            raise ValueError("independent phase portfolio exceeds its typed attempts")
        base_diagnostics = (
            (() if native is None else native.diagnostics)
            + (() if clipped is None else clipped.diagnostics)
        )
        original_bound = _original_review_count_bound(
            0 if native is None else len(native.diagnostics), 0 if clipped is None else len(clipped.diagnostics))
        object.__setattr__(self, "original_review_count_bound", original_bound)
        capture_permitted = self.cross_runner_requested and original_bound + 1 <= MAX_INDEPENDENT_PHASE_REVIEWS
        base_reviews = tuple(item for item in self.reviews
                             if item.cross_choice == IndependentPhaseCrossChoice.BEST)
        extra_reviews = self.reviews[len(base_reviews):]
        if (self.reviews[:len(base_reviews)] != base_reviews or len(extra_reviews) > 1
                or any(item.cross_choice != IndependentPhaseCrossChoice.RUNNER_UP for item in extra_reviews)
                or any((type(item.cross_runner_available) is not bool if capture_permitted
                        else item.cross_runner_available is not None) for item in base_reviews)
                or any(item.cross_runner_available and (
                    item.cross_status in {None, CrossFitStatus.BOUND_EXCEEDED}
                    or item.cross_best is None) for item in base_reviews)):
            raise ValueError("independent phase portfolio changed its original prefix or runner capture")
        expected_refit_origins = tuple(
            item.phase_diagnostic
            for item in base_reviews
            if item.kind == IndependentPhaseReviewKind.NATIVE_ENDPOINT
            and item.failure is not None
            and item.failure.kind == IndependentPhaseReviewFailureKind.COMPOSE_UNAVAILABLE
        )
        if tuple(item.original_diagnostic for item in self.intrinsic_refits) != expected_refit_origins:
            raise ValueError("intrinsic refit lost its original failed composition")
        completed_diagnostics = base_diagnostics + tuple(
            item.diagnostic for item in self.intrinsic_refits if item.diagnostic is not None
        )
        if raw is not None and (
            raw.maximum_diagnostics != projection_input_review_capacity(len(completed_diagnostics))
            or raw.represented_fit_count != len(completed_diagnostics)
        ):
            raise ValueError("projection-input retention changed spare Review capacity")
        expected_diagnostics = completed_diagnostics + (() if raw is None else raw.diagnostics)
        if tuple(item.phase_diagnostic for item in base_reviews) != expected_diagnostics:
            raise ValueError("independent phase portfolio lost complete class representatives")
        eligible_parent_indices = tuple(index for index, item in enumerate(base_reviews)
                                        if item.cross_runner_available)
        plan = self.cross_runner_plan
        if (bool(plan) != bool(eligible_parent_indices)
                or plan is not None and (
                    not capture_permitted or plan.parent_review_index != eligible_parent_indices[0]
                    or plan.budget != self.cross_runner_budget
                    or plan.original_review_count_bound != original_bound
                    or plan.output_slot_count != base_reviews[plan.parent_review_index].work.output_slot_count
                    or plan.native_refit_possible != (native is not None)
                    or plan.refit_input_observation_count != len(self.cross_runner_parent_context.phase_observations)
                    or plan.refit_input_band_count != len(self.cross_runner_parent_context.phase_separator_bands)
                    or plan.registered_query_count != len(self.cross_runner_parent_context.registered_queries)
                    or plan.retention_peak_temporary_byte_bound != max(
                        0 if native is None else native.peak_temporary_bytes,
                        0 if clipped is None else clipped.peak_temporary_bytes)
                    or plan.parent_cross_receipt != base_reviews[plan.parent_review_index].cross_receipt)
                or bool(extra_reviews) != bool(plan is not None and plan.admitted)):
            raise ValueError("independent phase portfolio omitted or invented its first Cross runner attempt")
        if extra_reviews:
            runner = extra_reviews[0]
            index = runner.parent_review_index
            if not capture_permitted or index != eligible_parent_indices[0]:
                raise ValueError("independent phase portfolio changed its first Cross runner parent index")
            parent = base_reviews[index]
            if any(getattr(runner, name) != getattr(parent, name) for name in (
                    "phase_diagnostic", "source_scan_geometry", "cross_input", "cross_best",
                    "cross_status", "cross_failure_kind", "cross_receipt")):
                raise ValueError("independent phase portfolio runner changed its exact original parent context")
        object.__setattr__(self, "cross_runner_status",
            IndependentPhaseCrossRunnerStatus.NOT_REQUESTED if not self.cross_runner_requested else
            IndependentPhaseCrossRunnerStatus.CAPACITY_UNAVAILABLE if not capture_permitted else
            IndependentPhaseCrossRunnerStatus.SOURCE_CAPACITY_UNAVAILABLE if plan is not None and not plan.admitted else
            IndependentPhaseCrossRunnerStatus.RETAINED if extra_reviews else
            IndependentPhaseCrossRunnerStatus.RUNNER_UNAVAILABLE)
        metadata_work = IndependentPhaseCrossRunnerWork(
            int(self.cross_runner_requested), len(base_reviews) if capture_permitted else 0,
            int(plan is not None), (13 + (7 if extra_reviews else 0)) if plan is not None else 0,
            13 if plan is not None else 0,
            len(self.cross_runner_parent_context.registered_queries) if plan is not None else 0)
        object.__setattr__(self, "cross_runner_work", metadata_work)
        placement_ids = tuple(
            item.placement.placement_id
            for item in self.reviews if item.placement is not None
        )
        if len(set(placement_ids)) != len(placement_ids):
            raise ValueError("independent phase portfolio repeats a placement identity")
        # Completed attempts remain referenced while the next one runs. Count
        # their output records and phase facts conservatively in addition to
        # the largest temporary Cross/projection structure, without repeating
        # the phase classification receipt for every attempt.
        retained_bytes = sum(
            _review_retained_byte_bound(len(item.phase_diagnostic.fit.role_bindings), item.work.output_count)
            for item in base_reviews
        ) + (0 if raw is None else raw.retained_bytes)
        original_scratch = max(
            (0, 0 if raw is None else raw.peak_temporary_bytes)
            + tuple(item.work.peak_temporary_bytes for item in base_reviews)
            + tuple(item.work.peak_temporary_bytes for item in self.intrinsic_refits))
        runner_peak = 0
        if extra_reviews:
            runner = extra_reviews[0]
            # Keep the full original Cross reservation while its retained
            # runner lives; do not assume a constant-size CrossFit. At the
            # capture stage that same reservation covers the still-live full
            # Competition once. Later original calls use separate scratch.
            retained_runner = _review_retained_byte_bound(
                len(runner.phase_diagnostic.fit.role_bindings), runner.work.output_count)
            later_scratch = max(
                (0, 0 if raw is None else raw.peak_temporary_bytes,
                 runner.work.peak_temporary_bytes - runner.work.parent_cross_live_byte_bound)
                + tuple(item.work.peak_temporary_bytes
                        for item in base_reviews[runner.parent_review_index + 1:])
                + tuple(item.work.peak_temporary_bytes for item in self.intrinsic_refits))
            runner_peak = (retained_bytes + retained_runner
                + runner.work.parent_cross_live_byte_bound + later_scratch)
        peak = metadata_work.peak_temporary_bytes + max(
            0 if native is None else native.peak_temporary_bytes,
            0 if clipped is None else clipped.peak_temporary_bytes,
            retained_bytes + original_scratch,
            runner_peak,
        )
        if extra_reviews and (peak > plan.own_peak_temporary_byte_bound
                or self.cross_runner_budget.prior_peak_temporary_bytes + peak
                > self.cross_runner_budget.maximum_temporary_bytes):
            raise ValueError("independent Cross runner exceeded its preflight reservation")
        object.__setattr__(self, "peak_temporary_bytes", peak)


def build_independent_phase_review(
    lane: PreparedTemplateLane,
    *,
    producer_stage: IndependentPhaseReviewProducerStage = IndependentPhaseReviewProducerStage.AFTER_GATE,
    cross_runner_requested: bool = False,
    cross_runner_budget: IndependentPhaseCrossRunnerBudget | None = None,
) -> IndependentPhaseReviewPortfolio | None:
    """Materialize fixed classes, then refit only failed native compositions."""

    if not isinstance(lane, PreparedTemplateLane):
        raise TypeError("independent phase review requires PreparedTemplateLane")
    if (not isinstance(producer_stage, IndependentPhaseReviewProducerStage)
            or type(cross_runner_requested) is not bool
            or producer_stage == IndependentPhaseReviewProducerStage.BEFORE_GLOBAL_SIZE_RECOVERY
            and cross_runner_requested):
        raise ValueError("independent phase review changed its runner producer request")
    if (cross_runner_requested != isinstance(cross_runner_budget, IndependentPhaseCrossRunnerBudget)
            or not cross_runner_requested and cross_runner_budget is not None):
        raise ValueError("independent phase review requires its original source runner budget")
    native = lane.phase_competition._native_phase_retention
    clipped = lane.phase_competition._source_clipped_phase_retention
    native = native if native is not None and native.diagnostics else None
    clipped = clipped if clipped is not None and clipped.diagnostics else None
    # Reserve every possible original refit and both original projection-input
    # positions before any Cross runs. The optional tail never displaces an
    # original representative. Reuse only the last complete numeric ledger
    # during adjacent Cross runs. Refit and selection need their own scratch.
    original_bound = _original_review_count_bound(
        0 if native is None else len(native.diagnostics), 0 if clipped is None else len(clipped.diagnostics))
    capture = (_IndependentPhaseCrossRunnerCapture(cross_runner_budget, original_bound,
        lane.template_spec.count, native is not None, max(
            0 if native is None else native.peak_temporary_bytes,
            0 if clipped is None else clipped.peak_temporary_bytes))
        if cross_runner_requested and original_bound + 1 <= MAX_INDEPENDENT_PHASE_REVIEWS else None)
    preparation = IndependentReviewCrossPreparation()
    native_reviews = tuple(
        _build_independent_phase_review(lane, diagnostic, capture=capture, preparation=preparation)
        for diagnostic in (() if native is None else native.diagnostics)
    )
    clipped_reviews = tuple(
        _build_independent_phase_review(lane, diagnostic, capture=capture, preparation=preparation)
        for diagnostic in (() if clipped is None else clipped.diagnostics)
    )
    preparation.clear()
    refits = tuple(
        build_intrinsic_phase_refit(lane.phase_input, item.phase_diagnostic)
        for item in native_reviews
        if item.failure is not None
        and item.failure.kind == IndependentPhaseReviewFailureKind.COMPOSE_UNAVAILABLE
    )
    refit_reviews = tuple(
        _build_independent_phase_review(lane, item.diagnostic, capture=capture, preparation=preparation)
        for item in refits if item.diagnostic is not None
    )
    preparation.clear()
    completed_reviews = native_reviews + clipped_reviews + refit_reviews
    raw_capacity = projection_input_review_capacity(len(completed_reviews))
    raw = (
        None
        if (lane.phase_competition.status == PhaseFitStatus.BOUND_EXCEEDED
            or not lane.phase_competition.receipt.candidate_direct_role_projection_evaluation_count)
        else select_projection_input_phase_retention(
            lane.phase_competition.competition_scopes,
            template=lane.template_spec,
            maximum_diagnostics=raw_capacity,
            represented_fits=tuple(item.phase_diagnostic.fit for item in completed_reviews),
        )
    )
    raw_reviews = tuple(
        _build_independent_phase_review(lane, diagnostic, capture=capture, preparation=preparation)
        for diagnostic in (() if raw is None else raw.diagnostics)
    )
    preparation.clear()
    if not completed_reviews and raw is None:
        return None
    return IndependentPhaseReviewPortfolio(
        native_phase_retention=native,
        source_clipped_phase_retention=clipped,
        intrinsic_refits=refits,
        projection_input_retention=raw,
        reviews=completed_reviews + raw_reviews + (
            () if capture is None or capture.review is None else (capture.review,)),
        producer_stage=producer_stage,
        cross_runner_requested=cross_runner_requested,
        cross_runner_budget=cross_runner_budget,
        cross_runner_plan=None if capture is None else capture.plan,
        cross_runner_parent_context=None if capture is None else capture.parent_context,
    )


__all__ = [
    "IndependentPhaseReview",
    "IndependentPhaseReviewPortfolio",
    "IndependentPhaseReviewKind",
    "IndependentPhaseReviewFailure",
    "IndependentPhaseReviewFailureKind",
    "IndependentPhaseReviewWorkReceipt",
    "IndependentPhaseCrossChoice",
    "IndependentPhaseReviewProducerStage",
    "IndependentPhaseCrossRunnerStatus",
    "IndependentPhaseCrossRunnerBudget",
    "IndependentPhaseCrossRunnerPlan",
    "IndependentPhaseCrossRunnerWork",
    "IndependentPhaseReviewLateParentContext",
    "projection_input_review_capacity",
    "build_independent_phase_review",
    "independent_phase_cross_input",
]
