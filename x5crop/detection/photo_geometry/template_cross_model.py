"""Canonical records for fixed-height short-axis template fitting."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
import math

from ...domain import EvidenceState, FiniteInterval, ObservationId, PositiveInterval
from ...formats import OUTPUT_PROTECTION_SPEC
from .line_observations import BoundaryFamilyFitReceipt, PhotoBoundaryObservation, PhysicalLineRegion
from .interval_math import intersect, subtract
from .model import (
    BoundaryAxis,
    BoundaryRole,
    MINIMUM_INDEPENDENT_SUPPORT_REGIONS,
    SPATIAL_SUPPORT_REGION_COUNT,
)
from .observation_types import ProfileRun
from .native_scan_rail_height import ScanRailWitness
from .output_model import OutputBoundaryUse, SharedStripDirection
from .template_aspect_ratio_model import (
    ApertureAspectRatioAuthority,
    unavailable_aperture_aspect_ratio_authority,
)
from .template_model import TemplateSpec
from .coarse_enclosing_model import CoarseEnclosingSideFact, CoarseEnclosingTrack, CoarseSideRegistrationReceipt
from .coarse_native_association_model import CoarseNativeLineConstraint
from .native_trace_continuity import NativeTraceContinuityConstraint
from .template_photo_support import PhotoDomainSupport
from .template_photo_frame_measurement import PhotoFrameMeasurementScope
from .template_native_cross_direction_model import IndependentNativeCrossDirectionProof
from .coherent_cross_roles import CoherentCrossRoleSupport


def cross_role_authorized_by_measurement(
    independent_support_region_count: int,
    background_preference_fraction: float,
) -> bool:
    """Separate a local role hypothesis from an independently measured edge."""

    return (
        independent_support_region_count >= MINIMUM_INDEPENDENT_SUPPORT_REGIONS
        and background_preference_fraction > 0.5
    )


def _interval(value: FiniteInterval | PositiveInterval | float | int) -> FiniteInterval:
    if isinstance(value, FiniteInterval):
        return value
    if isinstance(value, PositiveInterval):
        return FiniteInterval(value.minimum, value.maximum)
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return FiniteInterval.exact(float(value))
    raise TypeError("cross interval must be finite interval or number")


def _observation_coordinate(
    observation: object,
    *,
    lane_reference_trace_px: float,
    boundary_axis: BoundaryAxis,
) -> FiniteInterval:
    """Project one fitted observation exactly once at the lane reference."""

    direct = getattr(observation, "coordinate_interval_px", None)
    if isinstance(direct, FiniteInterval):
        return direct
    line = getattr(observation, "line", None)
    offset = getattr(observation, "offset_interval_px", None)
    if line is None or not isinstance(offset, FiniteInterval):
        raise TypeError("cross observation needs coordinate or fitted line interval")
    if boundary_axis == BoundaryAxis.Y:
        normal = float(line.normal_y)
        other = float(line.normal_x)
    else:
        normal = float(line.normal_x)
        other = float(line.normal_y)
    if abs(normal) <= 1.0e-12:
        raise ValueError("cross observation line cannot project at lane reference")
    values = tuple(
        (value - other * lane_reference_trace_px) / normal
        for value in (offset.minimum, offset.maximum)
    )
    return FiniteInterval(min(values), max(values))


def _observation_direction(
    observation: object,
) -> tuple[float | None, FiniteInterval | None]:
    canonical = getattr(observation, "canonical_direction_degrees", None)
    if canonical is None:
        fitted = getattr(observation, "fit_angle_interval_degrees", None)
        if isinstance(fitted, FiniteInterval):
            canonical = fitted.center
    full = getattr(observation, "full_direction_interval_degrees", None)
    if full is None:
        full = getattr(observation, "angle_interval_degrees", None)
    if full is not None and not isinstance(full, FiniteInterval):
        raise TypeError("cross direction interval must be FiniteInterval")
    if canonical is not None and not math.isfinite(float(canonical)):
        raise ValueError("cross direction canonical angle is not finite")
    if canonical is not None and full is None:
        raise ValueError("cross direction canonical angle needs full interval")
    return (None if canonical is None else float(canonical), full)


class CrossEvidence(str, Enum):
    """Role-ledger provenance for one short-axis edge."""

    DIRECT = "direct"
    TEMPLATE_LOCAL_REFINEMENT = "template_local_refinement"
    ASPECT_RATIO_HEIGHT_INFERRED = "aspect_ratio_height_inferred"
    CALIBRATED_FORMAT_HEIGHT_INFERRED = (
        "calibrated_format_height_inferred"
    )


class CrossHeightInferenceBasis(str, Enum):
    """Authority used to infer the unobserved short-axis role."""

    APERTURE_ASPECT_RATIO = "aperture_aspect_ratio"
    CALIBRATED_FORMAT_HEIGHT = "calibrated_format_height"


class CrossRetainedProposalBasis(str, Enum):
    """Why an unresolved cross fit still carries one complete proposal."""

    OUTERMOST_ADMISSIBLE_REGISTERED_ROLE_PAIR = (
        "outermost_admissible_registered_role_pair"
    )
    STATISTICAL_HEIGHT_PRIORITY_REGISTERED_ROLE_PAIR = (
        "statistical_height_priority_registered_role_pair"
    )
    ENCLOSED_STATISTICAL_ROLE_PAIR = "enclosed_statistical_role_pair"
    CALIBRATED_HEIGHT_FROM_OUTERMOST_REGISTERED_ROLE = (
        "calibrated_height_from_outermost_registered_role"
    )
    CALIBRATED_HEIGHT_FROM_REGISTERED_ROLE_HYPOTHESIS = (
        "calibrated_height_from_registered_role_hypothesis"
    )
    CALIBRATED_HEIGHT_FROM_COMPLETE_REVIEW_SUPPORT = (
        "calibrated_height_from_complete_review_support"
    )


class CrossLineProjectionBasis(str, Enum):
    """Direction interval used to materialize one Cross line over a Frame."""

    COMPLETE_PHYSICAL_DIRECTION = "complete_physical_direction"
    RETAINED_REVIEW_STATISTICAL_FIT = "retained_review_statistical_fit"


class CrossHeightProjectionBasis(str, Enum):
    """Height state used to materialize one concrete Cross proposal."""

    COMPLETE_PHYSICAL_INTERVAL = "complete_physical_interval"
    RETAINED_REVIEW_CANONICAL_HEIGHT = (
        "retained_review_canonical_height"
    )


class CrossPairSupportMode(str, Enum):
    """Independent support contract that closes one direct aperture pair."""

    SHARED_TRACES = "shared_traces"
    COMPLEMENTARY_DOMAINS = "complementary_domains"


class CrossLongitudinalProjectionBasis(str, Enum):
    """Direct support that permits one Cross line to span the placement."""

    SOURCE_SPANNING_CONTINUOUS = "source_spanning_continuous"
    COMPLETE_TEMPLATE_DOMAINS = "complete_template_domains"
    BRACKETED_TEMPLATE_EXTENT = "bracketed_template_extent"


class CrossLongitudinalProjectionFailureKind(str, Enum):
    """Why registered Cross support cannot own full-placement projection."""

    TEMPLATE_DOMAINS_UNAVAILABLE = "template_domains_unavailable"
    INDEPENDENT_DOMAIN_SUPPORT_UNAVAILABLE = (
        "independent_domain_support_unavailable"
    )
    TEMPLATE_EXTENT_UNBRACKETED = "template_extent_unbracketed"
    COMPLETE_TEMPLATE_DOMAIN_SUPPORT_UNAVAILABLE = (
        "complete_template_domain_support_unavailable"
    )


@dataclass(frozen=True)
class CrossLongitudinalProjectionAuthority:
    """Bounded authority for projecting Cross geometry along the strip.

    Cross-axis line support and longitudinal projection are independent
    facts.  Three observations in adjacent Frame domains can close a local
    line, but they cannot authorize extrapolation across unobserved Frames.
    """

    authority_id: str
    state: EvidenceState
    template_domain_count: int
    required_independent_domain_count: int
    candidate_support_domains_px: tuple[tuple[FiniteInterval, ...], ...]
    supported_domain_ordinals_by_candidate: tuple[tuple[int, ...], ...]
    template_extent_bracketed: bool
    supporting_observation_ids: tuple[ObservationId, ...]
    basis: CrossLongitudinalProjectionBasis | None
    failure_kind: CrossLongitudinalProjectionFailureKind | None

    def __post_init__(self) -> None:
        supported = self.state == EvidenceState.SUPPORTED
        unavailable = self.state == EvidenceState.UNAVAILABLE
        if (
            not self.authority_id
            or not (supported or unavailable)
            or not isinstance(self.template_domain_count, int)
            or self.template_domain_count < 0
            or not isinstance(self.required_independent_domain_count, int)
            or self.required_independent_domain_count
            != min(3, self.template_domain_count)
            or len(self.candidate_support_domains_px) > 2
            or bool(self.candidate_support_domains_px)
            != bool(self.template_domain_count)
            or len(self.supported_domain_ordinals_by_candidate)
            != len(self.candidate_support_domains_px)
            or any(
                len(domains) != self.template_domain_count
                or any(not isinstance(item, FiniteInterval) for item in domains)
                or any(
                    left.maximum > right.minimum
                    for left, right in zip(domains, domains[1:])
                )
                for domains in self.candidate_support_domains_px
            )
            or any(
                tuple(sorted(set(ordinals))) != ordinals
                or any(
                    not isinstance(ordinal, int)
                    or not 1 <= ordinal <= self.template_domain_count
                    for ordinal in ordinals
                )
                for ordinals in self.supported_domain_ordinals_by_candidate
            )
            or not isinstance(self.template_extent_bracketed, bool)
            or not self.supporting_observation_ids
            or tuple(
                sorted(set(self.supporting_observation_ids), key=str)
            )
            != self.supporting_observation_ids
            or any(
                not isinstance(identity, ObservationId)
                for identity in self.supporting_observation_ids
            )
        ):
            raise ValueError("cross longitudinal projection authority is invalid")
        if supported:
            if (
                not isinstance(self.basis, CrossLongitudinalProjectionBasis)
                or self.failure_kind is not None
                or not self.template_extent_bracketed
            ):
                raise ValueError(
                    "supported Cross longitudinal projection is incomplete"
                )
            if (
                self.basis
                == CrossLongitudinalProjectionBasis.COMPLETE_TEMPLATE_DOMAINS
                and (
                    not self.candidate_support_domains_px
                    or any(
                        ordinals != tuple(range(1, self.template_domain_count + 1))
                        for ordinals in self.supported_domain_ordinals_by_candidate
                    )
                )
            ):
                raise ValueError(
                    "complete Cross projection must cover every template domain"
                )
            if (
                self.basis
                == CrossLongitudinalProjectionBasis.BRACKETED_TEMPLATE_EXTENT
                and (
                    not self.candidate_support_domains_px
                    or any(
                        len(ordinals) < self.required_independent_domain_count
                        or not ordinals
                        or ordinals[0] != 1
                        or ordinals[-1] != self.template_domain_count
                        for ordinals in self.supported_domain_ordinals_by_candidate
                    )
                )
            ):
                raise ValueError(
                    "bracketed Cross projection does not close the template extent"
                )
        elif (
            self.basis is not None
            or not isinstance(
                self.failure_kind,
                CrossLongitudinalProjectionFailureKind,
            )
        ):
            raise ValueError(
                "unavailable Cross longitudinal projection needs typed failure"
            )


def unavailable_cross_longitudinal_projection_authority(
    *supporting_observation_ids: ObservationId,
) -> CrossLongitudinalProjectionAuthority:
    """Return the canonical unmeasured projection authority."""

    identities = tuple(
        sorted(
            {
                identity
                if isinstance(identity, ObservationId)
                else ObservationId(str(identity))
                for identity in supporting_observation_ids
            }
            or {ObservationId("cross-longitudinal-projection:unregistered")},
            key=str,
        )
    )
    return CrossLongitudinalProjectionAuthority(
        authority_id="cross-longitudinal-projection:unavailable",
        state=EvidenceState.UNAVAILABLE,
        template_domain_count=0,
        required_independent_domain_count=0,
        candidate_support_domains_px=(),
        supported_domain_ordinals_by_candidate=(),
        template_extent_bracketed=False,
        supporting_observation_ids=identities,
        basis=None,
        failure_kind=(
            CrossLongitudinalProjectionFailureKind
            .TEMPLATE_DOMAINS_UNAVAILABLE
        ),
    )


class CrossBoundaryFamilyFailureKind(str, Enum):
    """Why locally compatible same-role lines retained distinct identity."""

    COMPLETE_TRANSITION_UNION_REFIT_REJECTED = (
        "complete_transition_union_refit_rejected"
    )


class CrossBoundaryFamilyUse(str, Enum):
    CANONICAL_REGISTRATION = "canonical_registration"
    CANONICAL_COVERAGE_RETENTION = "canonical_coverage_retention"
    CONDITIONAL_PROPOSAL = "conditional_proposal"


@dataclass(frozen=True)
class CrossAnchorCompetition:
    """A measured component whose independent anchors are alternatives.

    This record owns an indivisible atom universe, not a failed refit or a
    claim that every atom belongs to one physical boundary. Its complete
    alternative memberships must be accounted for before output authority.
    """

    competition_id: str
    role: BoundaryRole
    member_observation_ids: tuple[ObservationId, ...]
    member_transition_ids: tuple[ObservationId, ...]
    member_transition_groups: tuple[tuple[ObservationId, ...], ...]
    anchor_observation_ids: tuple[ObservationId, ...]

    def __post_init__(self) -> None:
        if (not isinstance(self.competition_id, str) or not self.competition_id
                or self.role not in (BoundaryRole.TOP, BoundaryRole.BOTTOM)
                or len(self.member_observation_ids) < 2
                or tuple(sorted(set(self.member_observation_ids), key=str)) != self.member_observation_ids
                or len(self.member_transition_groups) != len(self.member_observation_ids)
                or any(not group or tuple(sorted(set(group), key=str)) != group
                       for group in self.member_transition_groups)
                or not self.member_transition_ids
                or tuple(sorted({identity for group in self.member_transition_groups for identity in group}, key=str))
                   != self.member_transition_ids
                or len(self.anchor_observation_ids) < 2
                or tuple(sorted(set(self.anchor_observation_ids), key=str)) != self.anchor_observation_ids
                or not set(self.anchor_observation_ids).issubset(self.member_observation_ids)
                or any(not isinstance(identity, ObservationId) for identity in (
                    *self.member_observation_ids, *self.member_transition_ids, *self.anchor_observation_ids,
                    *(identity for group in self.member_transition_groups for identity in group)))):
            raise ValueError('Cross anchor competition lost its complete measured atom universe')


@dataclass(frozen=True)
class CrossBoundaryFamilyResolution:
    """Canonical registration result for one same-role line component.

    A supported family retains the complete transition union. Canonical
    registration may replace its members; a conditional proposal keeps them
    as indivisible inputs and does not grant resolved family identity.
    Coverage retention keeps all original canonical members when an equal
    existing union would otherwise consume independent complete-path cores.
    """

    family_id: str
    role: BoundaryRole
    state: EvidenceState
    member_observation_ids: tuple[ObservationId, ...]
    member_transition_ids: tuple[ObservationId, ...]
    member_transition_groups: tuple[tuple[ObservationId, ...], ...]
    final_observation_ids: tuple[ObservationId, ...]
    failure_kind: CrossBoundaryFamilyFailureKind | None
    refit_receipt: BoundaryFamilyFitReceipt
    use: CrossBoundaryFamilyUse = CrossBoundaryFamilyUse.CANONICAL_REGISTRATION
    membership_parent_family_ids: tuple[str, ...] = ()
    membership_parent_competition_ids: tuple[str, ...] = ()
    native_peak_coverage_path_indices: tuple[int, ...] = ()

    @property
    def membership_parent_ids(self) -> tuple[str, ...]:
        if not self.membership_parent_competition_ids:
            return self.membership_parent_family_ids
        return tuple(sorted((*self.membership_parent_family_ids, *self.membership_parent_competition_ids)))

    def __post_init__(self) -> None:
        supported = self.state == EvidenceState.SUPPORTED
        unavailable = self.state == EvidenceState.UNAVAILABLE
        conditional = self.use == CrossBoundaryFamilyUse.CONDITIONAL_PROPOSAL
        coverage_retained = self.use == CrossBoundaryFamilyUse.CANONICAL_COVERAGE_RETENTION
        if (
            not self.family_id
            or tuple(sorted(set(self.membership_parent_family_ids))) != self.membership_parent_family_ids
            or tuple(sorted(set(self.membership_parent_competition_ids))) != self.membership_parent_competition_ids
            or any(not identity or identity == self.family_id for identity in self.membership_parent_ids)
            or len(set(self.membership_parent_ids)) != len(self.membership_parent_ids)
            or (self.membership_parent_ids and not conditional)
            or not isinstance(self.use, CrossBoundaryFamilyUse)
            or not isinstance(self.native_peak_coverage_path_indices, tuple)
            or any(type(index) is not int or index < 0
                   for index in self.native_peak_coverage_path_indices)
            or tuple(sorted(set(self.native_peak_coverage_path_indices)))
                != self.native_peak_coverage_path_indices
            or bool(self.native_peak_coverage_path_indices) != coverage_retained
            or self.role not in {BoundaryRole.TOP, BoundaryRole.BOTTOM}
            or not (supported or unavailable)
            or len(self.member_observation_ids) < 2
            or tuple(sorted(set(self.member_observation_ids), key=str))
            != self.member_observation_ids
            or not self.member_transition_ids
            or tuple(sorted(set(self.member_transition_ids), key=str))
            != self.member_transition_ids
            or len(self.member_transition_groups) != len(self.member_observation_ids)
            or any(
                not group or tuple(sorted(set(group), key=str)) != group
                for group in self.member_transition_groups
            )
            or tuple(sorted({
                identity for group in self.member_transition_groups for identity in group
            }, key=str)) != self.member_transition_ids
            or (not self.final_observation_ids and not (conditional and unavailable))
            or tuple(sorted(set(self.final_observation_ids), key=str))
            != self.final_observation_ids
            or any(
                not isinstance(identity, ObservationId)
                for identity in (
                    *self.member_observation_ids,
                    *self.member_transition_ids,
                    *(identity for group in self.member_transition_groups for identity in group),
                    *self.final_observation_ids,
                )
            )
        ):
            raise ValueError("cross boundary family resolution is invalid")
        if not isinstance(self.refit_receipt, BoundaryFamilyFitReceipt):
            raise TypeError("cross family requires its complete refit receipt")
        retained = self.refit_receipt.robust_retained_transition_ids
        constrained = self.refit_receipt.constrained_evaluation
        robust_complete = retained == self.member_transition_ids
        constrained_complete = constrained is not None and constrained.solution is not None
        if coverage_retained and (
            not supported or not robust_complete or constrained is not None
            or self.membership_parent_ids
            or len(self.final_observation_ids) != 1
            or self.final_observation_ids[0] not in self.member_observation_ids
            or self.member_transition_groups[
                self.member_observation_ids.index(self.final_observation_ids[0])]
                != self.member_transition_ids
        ):
            raise ValueError('native coverage retention requires the existing complete robust union identity')
        if (
            not set(retained).issubset(self.member_transition_ids)
            or (robust_complete and constrained is not None)
            or (supported and not (robust_complete or (conditional and constrained_complete)))
            or (unavailable and robust_complete)
            or (unavailable and conditional and constrained_complete)
            or (constrained is not None and constrained.work.input_point_count != len(self.member_transition_ids))
        ):
            raise ValueError("cross family changed its numerical acceptance authority")
        if supported:
            if len(self.final_observation_ids) != 1 or self.failure_kind is not None:
                raise ValueError("supported cross family must resolve to one line")
        elif (
            self.final_observation_ids != (() if conditional else self.member_observation_ids)
            or not isinstance(
                self.failure_kind,
                CrossBoundaryFamilyFailureKind,
            )
        ):
            raise ValueError("unavailable cross family has invalid retained members")


@dataclass(frozen=True)
class EnclosingSupportPair:
    """Direct, larger support envelope kept outside the fixed-H aperture."""

    top_canonical_px: float
    bottom_canonical_px: float
    top_full_interval_px: FiniteInterval
    bottom_full_interval_px: FiniteInterval
    top_provenance_ids: tuple[ObservationId, ...]
    bottom_provenance_ids: tuple[ObservationId, ...]
    observed_span_px: FiniteInterval
    reference_trace_px: float
    top_trace_coordinates_px: tuple[int, ...]
    bottom_trace_coordinates_px: tuple[int, ...]
    top_trace_intervals_px: tuple[FiniteInterval, ...]
    bottom_trace_intervals_px: tuple[FiniteInterval, ...]
    top_straight_model_residual_px: float = 0.0
    bottom_straight_model_residual_px: float = 0.0

    def __post_init__(self) -> None:
        if not all(
            math.isfinite(float(value))
            for value in (
                self.top_canonical_px,
                self.bottom_canonical_px,
                self.reference_trace_px,
            )
        ):
            raise ValueError("support boundary canonical positions must be finite")
        if self.bottom_canonical_px <= self.top_canonical_px:
            raise ValueError("support boundary order is invalid")
        if not isinstance(self.top_full_interval_px, FiniteInterval) or not isinstance(
            self.bottom_full_interval_px, FiniteInterval
        ):
            raise TypeError("support boundary intervals must be FiniteInterval")
        if not isinstance(self.observed_span_px, FiniteInterval):
            raise TypeError("support observed span must be FiniteInterval")
        if not self.top_full_interval_px.contains(self.top_canonical_px, epsilon=1.0e-9):
            raise ValueError("support top leaves its direct interval")
        if not self.bottom_full_interval_px.contains(self.bottom_canonical_px, epsilon=1.0e-9):
            raise ValueError("support bottom leaves its direct interval")
        expected_span = subtract(
            self.bottom_full_interval_px,
            self.top_full_interval_px,
        )
        if self.observed_span_px != expected_span or self.observed_span_px.minimum <= 0.0:
            raise ValueError("support span must come from direct boundaries")
        if (
            any(
                tuple(sorted(set(traces))) != traces or len(traces) < 2
                or len(intervals) != len(traces)
                for traces, intervals in (
                    (self.top_trace_coordinates_px, self.top_trace_intervals_px),
                    (self.bottom_trace_coordinates_px, self.bottom_trace_intervals_px),
                )
            )
            or any(
                not isinstance(item, FiniteInterval)
                for item in (
                    *self.top_trace_intervals_px,
                    *self.bottom_trace_intervals_px,
                )
            )
            or not math.isfinite(self.top_straight_model_residual_px)
            or not math.isfinite(self.bottom_straight_model_residual_px)
            or self.top_straight_model_residual_px < 0.0
            or self.bottom_straight_model_residual_px < 0.0
        ):
            raise ValueError("support pair requires complete per-side trace intervals")
        top_ids = tuple(
            item if isinstance(item, ObservationId) else ObservationId(str(item))
            for item in self.top_provenance_ids
        )
        bottom_ids = tuple(
            item if isinstance(item, ObservationId) else ObservationId(str(item))
            for item in self.bottom_provenance_ids
        )
        if not top_ids or not bottom_ids:
            raise ValueError("support boundary provenance is required")
        if len(set(top_ids)) != len(top_ids) or len(set(bottom_ids)) != len(bottom_ids):
            raise ValueError("support boundary provenance must be unique")
        object.__setattr__(self, "top_provenance_ids", top_ids)
        object.__setattr__(self, "bottom_provenance_ids", bottom_ids)


@dataclass(frozen=True)
class CrossRoleBinding:
    """One registered top/bottom role measured at the lane reference.

    Role and polarity are registration responsibilities.  Fitting consumes
    this typed role and never attempts to reclassify it.  The two support
    provenance fields are copied from ``PhotoBoundaryObservation`` so that a
    one-sided fit cannot turn an isolated strong line into placement authority.
    """

    role: BoundaryRole
    run_id: str
    observation_id: ObservationId
    coordinate_interval_px: FiniteInterval
    trace_coordinates_px: tuple[int, ...] = ()
    support_fraction: float = 1.0
    continuous_support_fraction: float = 1.0
    fit_residual_px: float = 0.0
    fit_interval_px: FiniteInterval | None = None
    full_interval_px: FiniteInterval | None = None
    canonical_direction_degrees: float | None = None
    fit_direction_interval_degrees: FiniteInterval | None = None
    full_direction_interval_degrees: FiniteInterval | None = None
    evidence: CrossEvidence = CrossEvidence.DIRECT
    source_observation_ids: tuple[ObservationId, ...] = ()
    independent_support_region_count: int = 0
    source_spanning_continuous: bool = False
    role_authorized: bool = True
    enclosing_pair_id: str | None = None
    trace_position_intervals_px: tuple[FiniteInterval, ...] = ()
    observed_direction_interval_degrees: FiniteInterval | None = None
    conditional_family_ids: tuple[str, ...] = ()
    physical_line_region: PhysicalLineRegion | None = None

    coarse_native_constraint: CoarseNativeLineConstraint | None = None
    native_continuity_constraint: NativeTraceContinuityConstraint | None = None

    coarse_side_fact: CoarseEnclosingSideFact | None = None
    coarse_side_track: CoarseEnclosingTrack | None = None
    photo_domain_support: PhotoDomainSupport | None = None
    measurement_scope_id: str | None = None
    coherent_role_support: CoherentCrossRoleSupport | None = None

    def __post_init__(self) -> None:
        coherent = self.coherent_role_support
        if coherent is not None and (
                not isinstance(coherent, CoherentCrossRoleSupport)
                or not coherent.matches_binding(self)
                or self.evidence != CrossEvidence.DIRECT or self.role_authorized
                or self.conditional_family_ids or self.enclosing_pair_id is not None
                or self.coarse_side_fact is not None or self.coarse_native_constraint is not None
                or not self.source_spanning_continuous
                or self.independent_support_region_count < MINIMUM_INDEPENDENT_SUPPORT_REGIONS):
            raise ValueError('Cross binding changed its independent coherent role proof')
        if self.measurement_scope_id is not None and (
                not isinstance(self.measurement_scope_id,str) or not self.measurement_scope_id
                or self.photo_domain_support is not None):
            raise ValueError('Cross binding mixed Frame measurement and global photo support')
        photo = self.photo_domain_support
        if photo is not None and (not isinstance(photo, PhotoDomainSupport)
                or not photo.supported or photo.observation_id != self.observation_id
                or photo.role != self.role or self.evidence != CrossEvidence.DIRECT
                or self.coarse_side_fact is not None or self.enclosing_pair_id is not None
                or self.coarse_native_constraint is not None
                or photo.original_observation.independent_support_region_count != self.independent_support_region_count
                or photo.original_observation.physical_line_region != self.physical_line_region
                or photo.original_observation.trace_position_intervals_px != self.trace_position_intervals_px
                or photo.original_observation.source_spanning_continuous != self.source_spanning_continuous
                or tuple(sorted(point.texture.query.trace_coordinate_px for point in photo.points))
                   != self.trace_coordinates_px):
            raise ValueError('Cross binding changed its complete photo-local support proof')
        constraint = self.native_continuity_constraint
        if constraint is not None:
            original = dict(zip(self.trace_coordinates_px, self.trace_position_intervals_px, strict=True))
            extended = dict(zip(constraint.trace_coordinates_px, constraint.trace_position_intervals_px, strict=True))
            if (not isinstance(constraint, NativeTraceContinuityConstraint)
                    or constraint.observation_id != self.observation_id or constraint.role != self.role
                    or self.evidence != CrossEvidence.DIRECT or not self.role_authorized
                    or self.conditional_family_ids or self.independent_support_region_count < 3
                    or self.physical_line_region != constraint.original_physical_line_region
                    or any(extended.get(trace) != interval for trace, interval in original.items())):
                raise ValueError("native continuity cannot replace its original identity or role")
            constraint.physical_line_region
        if self.coarse_native_constraint is not None:
            constraint = self.coarse_native_constraint
            if (not isinstance(constraint, CoarseNativeLineConstraint)
                    or constraint.coarse_observation_id != self.observation_id
                    or constraint.role != self.role or self.role_authorized
                    or self.enclosing_pair_id is None or self.coarse_side_fact is not None):
                raise ValueError("native association cannot replace a coarse support identity or role")
        if (self.coarse_side_fact is None) != (self.coarse_side_track is None):
            raise ValueError("coarse binding requires both its raw path and fitted track")
        if self.coarse_side_fact is not None:
            if (not isinstance(self.coarse_side_fact, CoarseEnclosingSideFact)
                    or not isinstance(self.coarse_side_track, CoarseEnclosingTrack)
                    or self.role_authorized
                    or self.observation_id != self.coarse_side_track.observation_id):
                raise ValueError("coarse side cannot grant aperture authority")
            fact, track = self.coarse_side_fact, self.coarse_side_track
            if (self.role.value != ("top" if fact.side.value == "minimum" else "bottom")
                    or track.side != fact.side or track.reference_trace_px != fact.reference_trace_px
                    or track.measurement_basis.value != "broad_material"
                    or track.trace_coordinates_px != tuple(item.trace_coordinate_px for item in fact.observations)
                    or track.trace_position_intervals_px != tuple(item.physical_position_interval_px for item in fact.observations)):
                raise ValueError("coarse binding changed its complete raw support")
        if self.role not in {BoundaryRole.TOP, BoundaryRole.BOTTOM}:
            raise ValueError("cross role binding requires top or bottom")
        if self.physical_line_region is not None and not isinstance(self.physical_line_region, PhysicalLineRegion):
            raise TypeError("Cross physical line region must retain joint states")
        if not self.run_id:
            raise ValueError("cross role binding requires a run identity")
        identity = (
            self.observation_id
            if isinstance(self.observation_id, ObservationId)
            else ObservationId(str(self.observation_id))
        )
        object.__setattr__(self, "observation_id", identity)
        if not isinstance(self.coordinate_interval_px, FiniteInterval):
            object.__setattr__(self, "coordinate_interval_px", _interval(self.coordinate_interval_px))
        if self.fit_interval_px is None:
            object.__setattr__(self, "fit_interval_px", self.coordinate_interval_px)
        elif not isinstance(self.fit_interval_px, FiniteInterval):
            object.__setattr__(self, "fit_interval_px", _interval(self.fit_interval_px))
        if self.full_interval_px is None:
            object.__setattr__(self, "full_interval_px", self.coordinate_interval_px)
        elif not isinstance(self.full_interval_px, FiniteInterval):
            object.__setattr__(self, "full_interval_px", _interval(self.full_interval_px))
        if self.fit_interval_px is None or self.full_interval_px is None:
            raise AssertionError("cross intervals were not initialized")
        if (
            self.fit_interval_px.minimum < self.full_interval_px.minimum
            or self.fit_interval_px.maximum > self.full_interval_px.maximum
        ):
            raise ValueError("cross fit interval must remain inside full interval")
        if tuple(sorted(set(self.trace_coordinates_px))) != self.trace_coordinates_px:
            raise ValueError("cross trace coordinates must be sorted and unique")
        if self.trace_position_intervals_px and len(
            self.trace_position_intervals_px
        ) != len(self.trace_coordinates_px):
            raise ValueError("cross trace intervals disagree with trace coordinates")
        if any(
            not isinstance(item, FiniteInterval)
            for item in self.trace_position_intervals_px
        ):
            raise TypeError("cross trace positions must use finite intervals")
        if not 0.0 <= self.support_fraction <= 1.0:
            raise ValueError("cross support fraction is invalid")
        if not 0.0 <= self.continuous_support_fraction <= 1.0:
            raise ValueError("cross continuous support fraction is invalid")
        if not math.isfinite(self.fit_residual_px) or self.fit_residual_px < 0.0:
            raise ValueError("cross fit residual is invalid")
        if not isinstance(self.evidence, CrossEvidence):
            raise TypeError("cross evidence must be typed")
        if (
            tuple(sorted(set(self.conditional_family_ids))) != self.conditional_family_ids
            or any(not isinstance(identity, str) or not identity for identity in self.conditional_family_ids)
            or (self.conditional_family_ids and self.evidence != CrossEvidence.DIRECT)
        ):
            raise ValueError("conditional Cross family references are invalid")
        if (
            not isinstance(self.independent_support_region_count, int)
            or self.independent_support_region_count < 0
            or not isinstance(self.source_spanning_continuous, bool)
            or not isinstance(self.role_authorized, bool)
            or (
                self.enclosing_pair_id is not None
                and not self.enclosing_pair_id
            )
        ):
            raise ValueError("cross support provenance is invalid")
        if self.full_direction_interval_degrees is not None and not isinstance(
            self.full_direction_interval_degrees, FiniteInterval
        ):
            raise TypeError("cross full direction interval must be FiniteInterval")
        if self.fit_direction_interval_degrees is not None and not isinstance(
            self.fit_direction_interval_degrees, FiniteInterval
        ):
            raise TypeError("cross fit direction interval must be FiniteInterval")
        if self.observed_direction_interval_degrees is None:
            object.__setattr__(
                self,
                "observed_direction_interval_degrees",
                self.full_direction_interval_degrees,
            )
        elif not isinstance(
            self.observed_direction_interval_degrees,
            FiniteInterval,
        ):
            raise TypeError("cross observed direction must be FiniteInterval")
        observed_direction = self.observed_direction_interval_degrees
        if (
            self.full_direction_interval_degrees is not None
            and observed_direction is not None
            and (
                not observed_direction.contains(
                    self.full_direction_interval_degrees.minimum,
                    epsilon=1.0e-9,
                )
                or not observed_direction.contains(
                    self.full_direction_interval_degrees.maximum,
                    epsilon=1.0e-9,
                )
            )
        ):
            raise ValueError("cross observed direction lost feasible direction")
        if self.canonical_direction_degrees is not None:
            if (
                self.fit_direction_interval_degrees is None
                or self.full_direction_interval_degrees is None
            ):
                raise ValueError("cross canonical direction needs fit and full intervals")
            if (
                self.fit_direction_interval_degrees.minimum
                < self.full_direction_interval_degrees.minimum
                or self.fit_direction_interval_degrees.maximum
                > self.full_direction_interval_degrees.maximum
            ):
                raise ValueError("cross fit direction must remain inside full interval")
            if not self.fit_direction_interval_degrees.contains(
                float(self.canonical_direction_degrees), epsilon=1.0e-9
            ):
                raise ValueError("cross canonical direction is outside fit interval")
            if not self.full_direction_interval_degrees.contains(
                float(self.canonical_direction_degrees), epsilon=1.0e-9
            ):
                raise ValueError("cross canonical direction is outside full interval")
        source = tuple(
            item if isinstance(item, ObservationId) else ObservationId(str(item))
            for item in self.source_observation_ids
        )
        if self.evidence in {
            CrossEvidence.DIRECT,
            CrossEvidence.TEMPLATE_LOCAL_REFINEMENT,
        }:
            source = (identity,)
        elif not source:
            raise ValueError("inferred cross binding needs source observations")
        if len(set(source)) != len(source):
            raise ValueError("cross source observations must be unique")
        object.__setattr__(self, "source_observation_ids", source)

    @property
    def effective_source_spanning_continuous(self) -> bool:
        return self.source_spanning_continuous or self.native_continuity_constraint is not None

    @property
    def effective_trace_coordinates_px(self) -> tuple[int, ...]:
        constraint = self.native_continuity_constraint
        return self.trace_coordinates_px if constraint is None else constraint.trace_coordinates_px

    @property
    def effective_trace_position_intervals_px(self) -> tuple[FiniteInterval, ...]:
        constraint = self.native_continuity_constraint
        return self.trace_position_intervals_px if constraint is None else constraint.trace_position_intervals_px

    @property
    def effective_physical_line_region(self) -> PhysicalLineRegion | None:
        constraint = self.native_continuity_constraint
        return self.physical_line_region if constraint is None else constraint.physical_line_region

    @property
    def has_aperture_role_authority(self) -> bool:
        return (self.role_authorized or self.photo_domain_support is not None
                or self.coherent_role_support is not None)

    @property
    def output_support_region_count(self) -> int:
        return (SPATIAL_SUPPORT_REGION_COUNT if self.photo_domain_support is not None
                else self.independent_support_region_count)

    @property
    def has_independent_spatial_support(self) -> bool:
        """Keep raw support separate from a complete native-photo proof.

        Selected template domains alone never change this permission. The
        additional basis owns full original kernels in every independently
        measured native Frame; it does not change the raw region count.
        """
        return self.output_support_region_count >= MINIMUM_INDEPENDENT_SUPPORT_REGIONS

    def projected_shift_px(
        self,
        *,
        source_trace_px: float,
        target_trace_px: float,
    ) -> float | None:
        """Project only inside this binding's directly observed trace domain."""

        if not math.isfinite(source_trace_px) or not math.isfinite(
            target_trace_px
        ):
            raise ValueError("cross projection traces must be finite")
        if (
            not self.has_aperture_role_authority
            or self.canonical_direction_degrees is None
            or len(self.effective_trace_coordinates_px) < 2
            or target_trace_px < self.effective_trace_coordinates_px[0] - 0.5
            or target_trace_px > self.effective_trace_coordinates_px[-1] + 0.5
        ):
            return None
        return math.tan(
            math.radians(self.canonical_direction_degrees)
        ) * (target_trace_px - source_trace_px)

    @classmethod
    def from_measurement(
        cls,
        run: ProfileRun,
        observation: PhotoBoundaryObservation,
        *,
        lane_reference_trace_px: float,
        boundary_axis: BoundaryAxis = BoundaryAxis.Y,
    ) -> "CrossRoleBinding":
        """Bind one run to one already fitted observation exactly once."""

        if run.role_hint not in {BoundaryRole.TOP, BoundaryRole.BOTTOM}:
            raise ValueError("cross measurement run must carry top/bottom role")
        if getattr(observation, "role", run.role_hint) != run.role_hint:
            raise ValueError("cross run and fitted observation roles disagree")
        coordinate = _observation_coordinate(
            observation,
            lane_reference_trace_px=lane_reference_trace_px,
            boundary_axis=boundary_axis,
        )
        fit = getattr(observation, "fit_position_interval_px", None)
        if not isinstance(fit, FiniteInterval):
            fit = coordinate
        # Preserve the statistical representative separately from all native
        # intercepts.  A narrow location fit cannot discard an original
        # position/slope state before the fixed-H pairing sweep sees it.
        full = coordinate
        if observation.physical_line_region is not None:
            physical = observation.physical_line_region.project(lane_reference_trace_px)
            full = FiniteInterval(min(full.minimum, physical.minimum),
                                  max(full.maximum, physical.maximum))
        canonical, direction = _observation_direction(observation)
        observed_traces = tuple(
            getattr(observation, "trace_coordinates_px", ())
        )
        trace_intervals = tuple(
            getattr(observation, "trace_position_intervals_px", ())
        )
        return cls(
            role=run.role_hint,
            run_id=run.run_id,
            observation_id=observation.observation_id,
            coordinate_interval_px=coordinate,
            trace_coordinates_px=(
                observed_traces
                if observed_traces
                else tuple(run.trace_coordinates_px)
            ),
            support_fraction=float(run.support_fraction),
            continuous_support_fraction=float(run.continuous_support_fraction),
            fit_residual_px=float(observation.fit_residual_px),
            fit_interval_px=fit,
            full_interval_px=full,
            canonical_direction_degrees=canonical,
            fit_direction_interval_degrees=(
                observation.fit_angle_interval_degrees
            ),
            full_direction_interval_degrees=direction,
            observed_direction_interval_degrees=(
                getattr(
                    observation,
                    "angle_interval_degrees",
                    direction,
                )
            ),
            trace_position_intervals_px=trace_intervals,
            physical_line_region=observation.physical_line_region,
            independent_support_region_count=int(
                getattr(observation, "independent_support_region_count", 0)
            ),
            source_spanning_continuous=bool(
                getattr(observation, "source_spanning_continuous", False)
            ),
            role_authorized=cross_role_authorized_by_measurement(
                observation.independent_support_region_count,
                observation.left_background_preference_fraction
                if run.role_hint == BoundaryRole.TOP
                else observation.right_background_preference_fraction,
            ),
        )


@dataclass(frozen=True)
class TemplateCrossInput:
    """Inputs for one fixed-height short-axis fit."""

    template: TemplateSpec
    fixed_height_px: FiniteInterval | PositiveInterval | float | None = None
    canonical_fixed_height_px: float | None = None
    lane_reference_trace_px: float = 0.0
    source_direction: SharedStripDirection | None = None
    top_bindings: tuple[CrossRoleBinding, ...] = ()
    bottom_bindings: tuple[CrossRoleBinding, ...] = ()
    registered_trace_coordinates_px: tuple[int, ...] = ()
    longitudinal_support_domain_groups_px: tuple[
        tuple[FiniteInterval, ...], ...
    ] = ()
    review_support_domain_groups_px: tuple[
        tuple[FiniteInterval, ...], ...
    ] = ()
    boundary_axis: BoundaryAxis = BoundaryAxis.Y
    maximum_registered_runs_per_role: int = 256
    maximum_fitted_observations: int = 256
    maximum_compatible_pairs: int = 4096
    maximum_evaluated_fits: int = 4096
    registered_top_run_count: int | None = None
    registered_bottom_run_count: int | None = None
    fitted_observation_count: int | None = None
    minimum_shared_trace_support: int = 2
    coarse_side_registration: CoarseSideRegistrationReceipt | None = None
    aperture_aspect_ratio_authority: ApertureAspectRatioAuthority = field(
        default_factory=unavailable_aperture_aspect_ratio_authority
    )
    photo_support_role_observation_ids: tuple[ObservationId, ...] = ()
    photo_frame_measurement_scope: PhotoFrameMeasurementScope | None = None
    coherent_role_work_bound_exceeded: bool = False
    stock_cross_traces: tuple[int, ...] = ()
    scan_rail_witness: ScanRailWitness | None = None

    def __post_init__(self) -> None:
        witness = self.scan_rail_witness
        if witness is not None and (not isinstance(witness, ScanRailWitness)
                or self.photo_frame_measurement_scope is not None
                or not {t for t, _, _ in witness.contacts}.issubset(self.registered_trace_coordinates_px)):
            raise ValueError('Cross borrowed scanner contacts from another scope')
        if self.stock_cross_traces and (
                self.stock_cross_traces != tuple(sorted(set(self.stock_cross_traces)))
                or any(type(x) is not int for x in self.stock_cross_traces)
                or not set(self.stock_cross_traces).issubset(self.registered_trace_coordinates_px)):
            raise ValueError('stock traces must be ordered and belong to this Cross query')
        if type(self.coherent_role_work_bound_exceeded) is not bool:
            raise ValueError('Cross input requires a typed coherent role work state')
        if not isinstance(self.template, TemplateSpec):
            raise TypeError("template cross input requires TemplateSpec")
        scoped=tuple(binding for binding in (*self.top_bindings,*self.bottom_bindings)
            if binding.measurement_scope_id is not None)
        scope=self.photo_frame_measurement_scope
        registered_scope_traces = frozenset() if scope is None else frozenset(scope.registered_trace_coordinates_px)
        if scope is None:
            if scoped:
                raise ValueError('Frame-scoped Cross bindings cannot enter a global fit')
        elif (not isinstance(scope,PhotoFrameMeasurementScope)
                or len(scope.domain.role_observation_ids) != 2*self.template.count
                or scope.domain.direction != self.template.direction
                or scope.domain.width_axis == self.boundary_axis
                or self.registered_trace_coordinates_px != scope.registered_trace_coordinates_px
                or not scope.domain.common_interior_px.contains(self.lane_reference_trace_px)
                or any(binding.measurement_scope_id != scope.scope_id for binding in scoped)
                or any(trace not in registered_scope_traces
                       for binding in scoped for trace in binding.effective_trace_coordinates_px)
                or any(binding.measurement_scope_id is None and binding.coarse_side_fact is None
                       for binding in (*self.top_bindings,*self.bottom_bindings))):
            raise ValueError('Cross input borrowed another Frame measurement scope')
        photo_bindings = tuple(binding for binding in (*self.top_bindings, *self.bottom_bindings)
            if binding.photo_domain_support is not None)
        if (any(not isinstance(identity, ObservationId) for identity in self.photo_support_role_observation_ids)
                or bool(photo_bindings) != bool(self.photo_support_role_observation_ids)
                or self.photo_support_role_observation_ids
                   and len(self.photo_support_role_observation_ids) != 2*self.template.count
                or any(binding.photo_domain_support.domains[0].role_observation_ids
                       != self.photo_support_role_observation_ids
                       or binding.photo_domain_support.domains[0].direction != self.template.direction
                       or binding.photo_domain_support.domains[0].width_axis == self.boundary_axis
                       for binding in photo_bindings)):
            raise ValueError('Cross input borrowed another interpretation\'s photo-local support')
        if not isinstance(
            self.aperture_aspect_ratio_authority,
            ApertureAspectRatioAuthority,
        ):
            raise TypeError("cross input requires typed aspect-ratio authority")
        if self.source_direction is not None and not isinstance(
            self.source_direction,
            SharedStripDirection,
        ):
            raise TypeError("cross source direction must be shared and typed")
        if self.fixed_height_px is None:
            if self.template.frame_height_px is None:
                raise ValueError("fixed template height is required")
            height = _interval(self.template.frame_height_px)
        else:
            height = _interval(self.fixed_height_px)
        if height.minimum <= 0.0:
            raise ValueError("fixed template height must be positive")
        object.__setattr__(self, "fixed_height_px", height)
        canonical_height = (
            height.center
            if self.canonical_fixed_height_px is None
            else float(self.canonical_fixed_height_px)
        )
        if (
            not math.isfinite(canonical_height)
            or not height.contains(canonical_height, epsilon=1.0e-9)
        ):
            raise ValueError("canonical fixed height leaves physical authority")
        object.__setattr__(self, "canonical_fixed_height_px", canonical_height)
        if self.template.frame_height_px is not None:
            template_height = _interval(self.template.frame_height_px)
            if intersect(height, template_height) is None:
                raise ValueError("fixed height contradicts template frame height")
        if not math.isfinite(float(self.lane_reference_trace_px)):
            raise ValueError("lane reference trace must be finite")
        if self.boundary_axis not in {BoundaryAxis.X, BoundaryAxis.Y}:
            raise ValueError("cross boundary axis is invalid")
        registered = tuple(self.registered_trace_coordinates_px)
        if registered and (
            tuple(sorted(set(registered))) != registered
            or any(not isinstance(value, int) for value in registered)
        ):
            raise ValueError("cross registered trace domain is invalid")
        for name, groups in (
            ("longitudinal", self.longitudinal_support_domain_groups_px),
            ("review", self.review_support_domain_groups_px),
        ):
            if len(groups) > 2 or any(
                not isinstance(domains, tuple)
                or len(domains) != (self.template.count if scope is None else 1)
                or any(not isinstance(item, FiniteInterval) for item in domains)
                or any(
                    left.maximum > right.minimum
                    for left, right in zip(domains, domains[1:])
                )
                for domains in groups
            ):
                raise ValueError(f"cross {name} support domains are invalid")
        bounds = (
            self.maximum_registered_runs_per_role,
            self.maximum_fitted_observations,
            self.maximum_compatible_pairs,
            self.maximum_evaluated_fits,
        )
        if any(not isinstance(value, int) or value <= 0 for value in bounds):
            raise ValueError("cross work bounds must be positive integers")
        binding_top_run_count = len(
            {item.run_id for item in self.top_bindings if not item.conditional_family_ids
             and item.coarse_side_fact is None and item.enclosing_pair_id is None}
        )
        binding_bottom_run_count = len(
            {item.run_id for item in self.bottom_bindings if not item.conditional_family_ids
             and item.coarse_side_fact is None and item.enclosing_pair_id is None}
        )
        observation_count = len(
            {
                item.observation_id
                for item in (*self.top_bindings, *self.bottom_bindings)
            }
        )
        registered_top_run_count = self.registered_top_run_count
        registered_bottom_run_count = self.registered_bottom_run_count
        fitted_observation_count = self.fitted_observation_count
        if (
            registered_top_run_count is not None
            and (
                not isinstance(registered_top_run_count, int)
                or registered_top_run_count < 0
            )
        ) or (
            registered_bottom_run_count is not None
            and (
                not isinstance(registered_bottom_run_count, int)
                or registered_bottom_run_count < 0
            )
        ) or (
            fitted_observation_count is not None
            and (
                not isinstance(fitted_observation_count, int)
                or fitted_observation_count < 0
            )
        ):
            raise ValueError("cross input registration receipt is invalid")
        object.__setattr__(
            self,
            "registered_top_run_count",
            max(binding_top_run_count, registered_top_run_count or 0),
        )
        object.__setattr__(
            self,
            "registered_bottom_run_count",
            max(binding_bottom_run_count, registered_bottom_run_count or 0),
        )
        object.__setattr__(
            self,
            "fitted_observation_count",
            max(observation_count, fitted_observation_count or 0),
        )
        if (
            not isinstance(self.minimum_shared_trace_support, int)
            or self.minimum_shared_trace_support < 0
        ):
            raise ValueError("cross shared-support minimum cannot be negative")


@dataclass(frozen=True)
class CrossSearchReceipt:
    """Auditable work counts and their explicit structural bounds."""

    registered_top_run_count: int
    registered_bottom_run_count: int
    fitted_observation_count: int
    compatible_pair_count: int
    single_side_inference_count: int
    evaluated_fit_count: int
    registered_run_bound_per_role: int
    fitted_observation_bound: int
    compatible_pair_bound: int
    evaluated_fit_bound: int
    coarse_side_registration: CoarseSideRegistrationReceipt | None = None

    def __post_init__(self) -> None:
        values = (
            self.registered_top_run_count,
            self.registered_bottom_run_count,
            self.fitted_observation_count,
            self.compatible_pair_count,
            self.single_side_inference_count,
            self.evaluated_fit_count,
            self.registered_run_bound_per_role,
            self.fitted_observation_bound,
            self.compatible_pair_bound,
            self.evaluated_fit_bound,
        )
        if any(not isinstance(value, int) or value < 0 for value in values):
            raise ValueError("cross search receipt counts must be non-negative")
        if any(
            value <= 0
            for value in (
                self.registered_run_bound_per_role,
                self.fitted_observation_bound,
                self.compatible_pair_bound,
                self.evaluated_fit_bound,
            )
        ):
            raise ValueError("cross search receipt bounds must be positive")

    def validate_bounds(self) -> None:
        if self.coarse_side_registration is not None and self.coarse_side_registration.bound_exceeded:
            raise ValueError("coarse side registration exhausted the shared observation bound")
        if (
            self.registered_top_run_count > self.registered_run_bound_per_role
            or self.registered_bottom_run_count
            > self.registered_run_bound_per_role
        ):
            raise ValueError("cross registered-run bound exceeded")
        if self.fitted_observation_count > self.fitted_observation_bound:
            raise ValueError("cross fitted-observation bound exceeded")
        if self.compatible_pair_count > self.compatible_pair_bound:
            raise ValueError("cross compatible-pair bound exceeded")
        if self.evaluated_fit_count > self.evaluated_fit_bound:
            raise ValueError("cross evaluated-fit bound exceeded")

    @property
    def total_registered_run_count(self) -> int:
        return self.registered_top_run_count + self.registered_bottom_run_count


class CrossFitStatus(str, Enum):
    RESOLVED = "resolved"
    UNRESOLVED = "unresolved"
    BOUND_EXCEEDED = "bound_exceeded"


class CrossFailureKind(str, Enum):
    REGISTRATION_BOUND_EXCEEDED = "registration_bound_exceeded"
    DIRECT_EVIDENCE_UNAVAILABLE = "direct_evidence_unavailable"
    FIXED_HEIGHT_INCOMPATIBLE = "fixed_height_incompatible"
    DIRECT_ROLE_AUTHORITY_UNAVAILABLE = "direct_role_authority_unavailable"
    PAIR_SUPPORT_UNAVAILABLE = "pair_support_unavailable"
    OUTWARD_ROLE_COUNTEREVIDENCE = "outward_role_counterevidence"
    DIRECTION_INCOMPATIBLE = "direction_incompatible"
    COMPATIBLE_PAIR_BOUND_EXCEEDED = "compatible_pair_bound_exceeded"
    EVALUATED_FIT_BOUND_EXCEEDED = "evaluated_fit_bound_exceeded"
    PHYSICAL_GROUP_UNAVAILABLE = "physical_group_unavailable"
    NON_EQUIVALENT_FITS = "non_equivalent_fits"
    INDEPENDENT_SUPPORT_UNAVAILABLE = "independent_support_unavailable"
    DIRECTION_UNAVAILABLE = "direction_unavailable"
    APERTURE_ASPECT_RATIO_CONFLICT = "aperture_aspect_ratio_conflict"
    LONGITUDINAL_PROJECTION_AUTHORITY_UNAVAILABLE = (
        "longitudinal_projection_authority_unavailable"
    )
    FAMILY_ASSIGNMENT_UNRESOLVED = "family_assignment_unresolved"


class CrossWinnerBasis(str, Enum):
    """Exclusive physical proof that selected one short-axis fit."""

    ONLY_AUTHORITATIVE_FIT = "only_authoritative_fit"
    UNIQUE_ENCLOSING_SUPPORT = "unique_enclosing_support"


@dataclass(frozen=True)
class CrossFit:
    """One short-axis fit with direct/inferred role and closure provenance."""

    template_id: str
    lane_reference_trace_px: float
    fixed_height_px: FiniteInterval
    top_canonical_px: float
    bottom_canonical_px: float
    top_fit_interval_px: FiniteInterval
    bottom_fit_interval_px: FiniteInterval
    top_full_interval_px: FiniteInterval
    bottom_full_interval_px: FiniteInterval
    direct_bindings: tuple[CrossRoleBinding, ...]
    inferred_bindings: tuple[CrossRoleBinding, ...]
    selected_direction: SharedStripDirection | None
    direct_pair: bool
    shared_trace_support_count: int
    continuous_support_fraction: float
    residual_sum_px: float
    boundary_use: OutputBoundaryUse
    pair_support_mode: CrossPairSupportMode | None
    height_projection_basis: CrossHeightProjectionBasis
    line_projection_basis: CrossLineProjectionBasis = (
        CrossLineProjectionBasis.COMPLETE_PHYSICAL_DIRECTION
    )
    enclosing_support_pair: EnclosingSupportPair | None = None
    height_compatibility_px: FiniteInterval | None = None
    shift_interval_px: FiniteInterval | None = None
    parallel_direction_interval_degrees: FiniteInterval | None = None
    direction_provenance_ids: tuple[ObservationId, ...] = ()
    single_side_inferred: bool = False
    height_inference_basis: CrossHeightInferenceBasis | None = None
    direct_provenance_ids: tuple[ObservationId, ...] = ()
    independent_support_region_count: int = 0
    longitudinal_projection_authority: (
        CrossLongitudinalProjectionAuthority
    ) = field(
        default_factory=unavailable_cross_longitudinal_projection_authority
    )
    independent_native_direction_proof: IndependentNativeCrossDirectionProof | None = None

    def __post_init__(self) -> None:
        if not self.template_id:
            raise ValueError("cross fit requires a template identity")
        scopes={binding.measurement_scope_id for binding in (*self.direct_bindings,*self.inferred_bindings)
                if binding.measurement_scope_id is not None}
        if len(scopes)>1 or scopes and any(binding.measurement_scope_id is None
                and binding.coarse_side_fact is None for binding in (*self.direct_bindings,*self.inferred_bindings)):
            raise ValueError('Cross fit mixed independent Frame measurement scopes')
        if not isinstance(self.boundary_use, OutputBoundaryUse):
            raise TypeError("cross fit requires a typed boundary use")
        if not isinstance(
            self.line_projection_basis,
            CrossLineProjectionBasis,
        ):
            raise TypeError("cross fit requires a typed line projection basis")
        if not isinstance(
            self.height_projection_basis,
            CrossHeightProjectionBasis,
        ):
            raise TypeError("cross fit requires a typed height projection basis")
        proof = self.independent_native_direction_proof
        if proof is not None:
            if not isinstance(proof, IndependentNativeCrossDirectionProof):
                raise TypeError("independent Cross directions require their typed proof")
            if (
                not self.direct_pair
                or self.boundary_use != OutputBoundaryUse.APERTURE_PAIR
                or len(self.direct_bindings) != 2
                or self.inferred_bindings
                or self.selected_direction is not None
                or self.parallel_direction_interval_degrees is not None
                or self.height_projection_basis != CrossHeightProjectionBasis.COMPLETE_PHYSICAL_INTERVAL
                or scopes != {proof.measurement_scope_id}
            ):
                raise ValueError("independent native directions require a complete scoped aperture pair")
            from .template_native_cross_directions import verify_independent_native_cross_direction_proof
            top = next((item for item in self.direct_bindings if item.role == BoundaryRole.TOP), None)
            bottom = next((item for item in self.direct_bindings if item.role == BoundaryRole.BOTTOM), None)
            if top is None or bottom is None:
                raise ValueError("independent native directions lost one original aperture role")
            verify_independent_native_cross_direction_proof(
                proof, top, bottom, lane_reference_trace_px=self.lane_reference_trace_px,
            )
        if (
            self.line_projection_basis
            == CrossLineProjectionBasis.RETAINED_REVIEW_STATISTICAL_FIT
            and self.boundary_use != OutputBoundaryUse.APERTURE_PAIR
        ):
            raise ValueError(
                "retained Review line projection requires aperture output"
            )
        if (
            self.line_projection_basis
            == CrossLineProjectionBasis.RETAINED_REVIEW_STATISTICAL_FIT
            and any(
                item.fit_direction_interval_degrees is None
                for item in self.direct_bindings
            )
        ):
            raise ValueError(
                "retained Review line projection requires fitted direction"
            )
        if (
            self.height_projection_basis
            == CrossHeightProjectionBasis.RETAINED_REVIEW_CANONICAL_HEIGHT
            and (
                self.boundary_use != OutputBoundaryUse.APERTURE_PAIR
                or self.direct_pair
                or not self.single_side_inferred
            )
        ):
            raise ValueError(
                "retained Review height projection requires single-side aperture inference"
            )
        if not self.fixed_height_px.contains(
            self.bottom_canonical_px - self.top_canonical_px,
            epsilon=max(self.fixed_height_px.width, 1.0e-8),
        ):
            raise ValueError("cross aperture does not preserve fixed height")
        if not self.top_full_interval_px.contains(self.top_canonical_px, epsilon=1.0e-9) or not self.bottom_full_interval_px.contains(self.bottom_canonical_px, epsilon=1.0e-9):
            raise ValueError("cross canonical positions must be inside full intervals")
        if (
            self.top_fit_interval_px.minimum < self.top_full_interval_px.minimum
            or self.top_fit_interval_px.maximum > self.top_full_interval_px.maximum
            or self.bottom_fit_interval_px.minimum < self.bottom_full_interval_px.minimum
            or self.bottom_fit_interval_px.maximum > self.bottom_full_interval_px.maximum
        ):
            raise ValueError("cross fit interval leaves its full interval")
        if self.direct_pair and len(self.direct_bindings) != 2:
            raise ValueError("direct cross fit requires two direct bindings")
        if not self.direct_pair and len(self.direct_bindings) != 1:
            raise ValueError("single-side cross fit requires one direct binding")
        if any(
            item.evidence
            not in {
                CrossEvidence.DIRECT,
                CrossEvidence.TEMPLATE_LOCAL_REFINEMENT,
            }
            for item in self.direct_bindings
        ):
            raise ValueError("direct ledger contains inferred binding")
        inferred_evidence = {
            CrossHeightInferenceBasis.APERTURE_ASPECT_RATIO: (
                CrossEvidence.ASPECT_RATIO_HEIGHT_INFERRED
            ),
            CrossHeightInferenceBasis.CALIBRATED_FORMAT_HEIGHT: (
                CrossEvidence.CALIBRATED_FORMAT_HEIGHT_INFERRED
            ),
        }
        if self.direct_pair:
            if self.inferred_bindings or self.height_inference_basis is not None:
                raise ValueError("direct cross fit cannot carry H inference")
        elif (
            not isinstance(
                self.height_inference_basis,
                CrossHeightInferenceBasis,
            )
            or len(self.inferred_bindings) != 1
            or self.inferred_bindings[0].evidence
            != inferred_evidence[self.height_inference_basis]
        ):
            raise ValueError("single-side cross H inference is invalid")
        if self.boundary_use == OutputBoundaryUse.APERTURE_PAIR:
            if self.enclosing_support_pair is not None:
                raise ValueError("aperture fit cannot carry support output")
            if self.direct_pair:
                if not isinstance(
                    self.pair_support_mode,
                    CrossPairSupportMode,
                ):
                    raise TypeError("direct aperture pair needs typed support mode")
            elif self.pair_support_mode is not None:
                raise ValueError("single-side aperture cannot carry pair support")
        elif self.boundary_use == OutputBoundaryUse.ENCLOSING_SUPPORT_PAIR:
            support = self.enclosing_support_pair
            if self.pair_support_mode is not None:
                raise ValueError("enclosing support is not an aperture pair mode")
            if not self.direct_pair or len(self.direct_bindings) != 2 or self.inferred_bindings:
                raise ValueError("enclosing support requires two-sided direct bindings")
            if not isinstance(support, EnclosingSupportPair):
                raise TypeError("enclosing support output must be typed")
            if self.selected_direction is None:
                raise ValueError("enclosing support requires shared direction")
            top_binding, bottom_binding = self.direct_bindings
            if (
                top_binding.role != BoundaryRole.TOP
                or bottom_binding.role != BoundaryRole.BOTTOM
                or support.top_full_interval_px != top_binding.full_interval_px
                or support.bottom_full_interval_px != bottom_binding.full_interval_px
                or support.top_provenance_ids != (top_binding.observation_id,)
                or support.bottom_provenance_ids != (bottom_binding.observation_id,)
                or support.top_trace_coordinates_px != top_binding.trace_coordinates_px
                or support.bottom_trace_coordinates_px != bottom_binding.trace_coordinates_px
                or support.top_trace_intervals_px != top_binding.trace_position_intervals_px
                or support.bottom_trace_intervals_px != bottom_binding.trace_position_intervals_px
                or self.shared_trace_support_count != len(set(support.top_trace_coordinates_px).intersection(
                    support.bottom_trace_coordinates_px
                ))
            ):
                raise ValueError("support output must preserve direct bindings")
            span = support.observed_span_px
            aperture_height = self.bottom_canonical_px - self.top_canonical_px
            if span.minimum <= aperture_height:
                raise ValueError("support span does not enclose canonical H")
            if (
                span.maximum
                > OUTPUT_PROTECTION_SPEC.maximum_enclosing_support_height_ratio
                * aperture_height
                + 1.0e-9
            ):
                raise ValueError("support span exceeds universal 1.1H bound")
            if (
                support.top_full_interval_px.minimum > self.top_canonical_px + 1.0e-9
                or support.bottom_full_interval_px.maximum < self.bottom_canonical_px - 1.0e-9
            ):
                raise ValueError("support does not contain fixed-H aperture")
        if self.shared_trace_support_count < 0:
            raise ValueError("cross shared support count is invalid")
        if not 0 <= self.independent_support_region_count <= 3:
            raise ValueError("cross independent support count is invalid")
        if not isinstance(
            self.longitudinal_projection_authority,
            CrossLongitudinalProjectionAuthority,
        ):
            raise TypeError(
                "cross fit requires typed longitudinal projection authority"
            )
        if not 0.0 <= self.continuous_support_fraction <= 1.0:
            raise ValueError("cross continuous support is invalid")
        if not math.isfinite(self.residual_sum_px) or self.residual_sum_px < 0.0:
            raise ValueError("cross residual is invalid")
        if not isinstance(self.single_side_inferred, bool):
            raise ValueError("cross closure flags are invalid")
        for interval in (
            self.height_compatibility_px,
            self.shift_interval_px,
            self.parallel_direction_interval_degrees,
        ):
            if interval is not None and not isinstance(interval, FiniteInterval):
                raise TypeError("cross closure interval must be FiniteInterval")
        ids = tuple(
            item if isinstance(item, ObservationId) else ObservationId(str(item))
            for item in self.direction_provenance_ids
        )
        if len(set(ids)) != len(ids):
            raise ValueError("cross direction provenance IDs must be unique")
        object.__setattr__(self, "direction_provenance_ids", ids)
        direct_ids = tuple(
            item if isinstance(item, ObservationId) else ObservationId(str(item))
            for item in self.direct_provenance_ids
        )
        if not direct_ids:
            direct_ids = tuple(item.observation_id for item in self.direct_bindings)
        if len(set(direct_ids)) != len(direct_ids):
            raise ValueError("cross direct provenance IDs must be unique")
        object.__setattr__(self, "direct_provenance_ids", direct_ids)

    @property
    def has_complete_direction_authority(self) -> bool:
        """Complete physical directions, shared or separately proved native edges."""
        return (
            self.line_projection_basis == CrossLineProjectionBasis.COMPLETE_PHYSICAL_DIRECTION
            and (self.selected_direction is not None or self.independent_native_direction_proof is not None)
        )

    @property
    def measurement_scope_id(self) -> str | None:
        return next((binding.measurement_scope_id for binding in self.direct_bindings
                     if binding.measurement_scope_id is not None),None)

    @property
    def bound_observation_ids(self) -> tuple[ObservationId, ...]:
        return self.direct_provenance_ids

    @property
    def conditional_family_ids(self) -> tuple[str, ...]:
        return tuple(sorted({
            identity for binding in self.direct_bindings for identity in binding.conditional_family_ids
        }))

    @property
    def inferred_observation_ids(self) -> tuple[ObservationId, ...]:
        return tuple(identity for item in self.inferred_bindings for identity in item.source_observation_ids)

    @property
    def role_ledger(self) -> tuple[CrossRoleBinding, ...]:
        return self.direct_bindings + self.inferred_bindings


@dataclass(frozen=True)
class CrossFitGroup:
    """One complete binding group before discrete winner selection.

    Independent support is the solver's pair/anchor support result, not final
    output authority. Conditional family dependencies remain on the fit.
    """

    fit: CrossFit
    independently_supported: bool

    def __post_init__(self) -> None:
        if not isinstance(self.fit, CrossFit) or type(self.independently_supported) is not bool:
            raise TypeError("cross fit group requires a fit and support result")
        if self.independently_supported and (
            any(not binding.has_independent_spatial_support for binding in self.fit.direct_bindings)
            or self.fit.longitudinal_projection_authority.state != EvidenceState.SUPPORTED
        ):
            raise ValueError("supported cross group lost its independent spatial coverage")


@dataclass(frozen=True)
class CrossFitCompetition:
    """Discrete decision and every group evaluated by its two permission views.

    Best/runner/conditional are presentation roles. The group records are not
    truncated to those roles, and do not assert upstream search completeness.
    """

    template_id: str
    best: CrossFit | None
    runner_up: CrossFit | None
    status: CrossFitStatus
    winner_basis: CrossWinnerBasis | None
    reason: str | None
    failure_kind: CrossFailureKind | None
    receipt: CrossSearchReceipt
    retained_proposal_basis: CrossRetainedProposalBasis | None = None
    aperture_aspect_ratio_authority: ApertureAspectRatioAuthority = field(
        default_factory=unavailable_aperture_aspect_ratio_authority
    )
    conditional_proposal: CrossFit | None = None
    conditional_proposal_failure_kind: CrossFailureKind | None = None
    fit_groups: tuple[CrossFitGroup, ...] = ()
    conditional_fit_groups: tuple[CrossFitGroup, ...] = ()
    support_pair_bindings: tuple[tuple[CrossRoleBinding, CrossRoleBinding], ...] = ()
    enclosing_support_fits: tuple[CrossFit, ...] = ()
    support_output_eligible: bool = False

    def __post_init__(self) -> None:
        if (any(len(pair) != 2 or pair[0].role != BoundaryRole.TOP
                or pair[1].role != BoundaryRole.BOTTOM for pair in self.support_pair_bindings)
                or len(self.support_pair_bindings) > self.receipt.evaluated_fit_count
                or (self.status == CrossFitStatus.BOUND_EXCEEDED and self.support_pair_bindings)):
            raise ValueError("Cross support ledger exceeds its complete evaluated work")
        if (type(self.support_output_eligible) is not bool
                or self.support_output_eligible and self.status != CrossFitStatus.UNRESOLVED
                or self.enclosing_support_fits and (
                    tuple(fit.direct_bindings for fit in self.enclosing_support_fits) != self.support_pair_bindings
                    or any(fit.template_id != self.template_id
                        or fit.boundary_use != OutputBoundaryUse.ENCLOSING_SUPPORT_PAIR
                        for fit in self.enclosing_support_fits))):
            raise ValueError("Cross enclosing outputs changed their complete support ledger")
        groups = (*self.fit_groups, *self.conditional_fit_groups)
        if any(not isinstance(group, CrossFitGroup) for group in groups):
            raise TypeError("cross competition groups must retain typed support results")
        if any(group.fit.template_id != self.template_id for group in groups):
            raise ValueError("cross fit group changed template identity")
        if any(group.fit.conditional_family_ids for group in self.fit_groups):
            raise ValueError("canonical cross groups cannot depend on conditional families")
        if any(len({(group.fit.direct_pair, group.fit.bound_observation_ids) for group in view}) != len(view)
               for view in (self.fit_groups, self.conditional_fit_groups)):
            raise ValueError("cross competition repeats a binding group")
        if len(groups) > self.receipt.evaluated_fit_count:
            raise ValueError("cross groups exceed recorded fit work")
        if self.status == CrossFitStatus.BOUND_EXCEEDED and groups:
            raise ValueError("bound-exceeded cross cannot publish a partial group set")
        if self.conditional_proposal is not None and (
            not self.conditional_proposal.conditional_family_ids
            or self.conditional_proposal_failure_kind is None
        ):
            raise ValueError("conditional Cross proposal requires its unresolved family dependency")
        if not isinstance(
            self.aperture_aspect_ratio_authority,
            ApertureAspectRatioAuthority,
        ):
            raise TypeError("cross competition requires aspect-ratio authority")
        if (
            self.status == CrossFitStatus.RESOLVED
            and self.aperture_aspect_ratio_authority.blocks_cross_resolution
        ):
            raise ValueError("resolved cross cannot retain a blocking H authority")
        if self.status == CrossFitStatus.RESOLVED and (
            self.best is None
            or not isinstance(self.winner_basis, CrossWinnerBasis)
        ):
            raise ValueError(
                "resolved cross competition requires a best fit and winner basis"
            )
        if (
            self.best is not None
            and self.best.conditional_family_ids
            and self.status == CrossFitStatus.RESOLVED
        ):
            raise ValueError("conditional Cross family cannot acquire resolved identity")
        if self.failure_kind == CrossFailureKind.FAMILY_ASSIGNMENT_UNRESOLVED and (
            self.best is None or not self.best.conditional_family_ids
        ):
            raise ValueError("Cross family assignment failure requires conditional geometry")
        if (
            self.status == CrossFitStatus.RESOLVED
            and self.best is not None
            and any(
                not binding.has_independent_spatial_support
                for binding in self.best.direct_bindings
            )
        ):
            raise ValueError("resolved cross requires independent measured boundary support")
        if (
            self.status == CrossFitStatus.RESOLVED
            and self.best is not None
            and self.best.line_projection_basis
            != CrossLineProjectionBasis.COMPLETE_PHYSICAL_DIRECTION
        ):
            raise ValueError(
                "resolved cross requires complete physical line projection"
            )
        if (
            self.status == CrossFitStatus.RESOLVED
            and self.best is not None
            and self.best.height_projection_basis
            != CrossHeightProjectionBasis.COMPLETE_PHYSICAL_INTERVAL
        ):
            raise ValueError(
                "resolved cross requires complete physical height projection"
            )
        if (
            self.status == CrossFitStatus.RESOLVED
            and self.best is not None
            and self.best.longitudinal_projection_authority.state
            != EvidenceState.SUPPORTED
        ):
            raise ValueError(
                "resolved cross requires longitudinal projection authority"
            )
        if self.status != CrossFitStatus.RESOLVED and self.winner_basis is not None:
            raise ValueError("unresolved cross competition cannot have a winner basis")
        if (self.status == CrossFitStatus.RESOLVED) != (
            self.failure_kind is None
        ):
            raise ValueError("cross competition failure kind disagrees with status")
        if self.failure_kind is not None and not isinstance(
            self.failure_kind,
            CrossFailureKind,
        ):
            raise TypeError("cross competition failure kind must be typed")
        if self.status == CrossFitStatus.BOUND_EXCEEDED and self.best is not None:
            raise ValueError("bound-exceeded cross competition cannot select a fit")
        if self.retained_proposal_basis is not None:
            pair_basis = (
                self.retained_proposal_basis in {
                    CrossRetainedProposalBasis.OUTERMOST_ADMISSIBLE_REGISTERED_ROLE_PAIR,
                    CrossRetainedProposalBasis.STATISTICAL_HEIGHT_PRIORITY_REGISTERED_ROLE_PAIR,
                    CrossRetainedProposalBasis.ENCLOSED_STATISTICAL_ROLE_PAIR,
                }
            )
            if not isinstance(
                self.retained_proposal_basis,
                CrossRetainedProposalBasis,
            ) or self.status != CrossFitStatus.UNRESOLVED or self.best is None:
                raise ValueError("retained cross proposal basis is invalid")
            if pair_basis != self.best.direct_pair:
                raise ValueError("retained cross proposal basis is invalid")
            if self.retained_proposal_basis == CrossRetainedProposalBasis.ENCLOSED_STATISTICAL_ROLE_PAIR and (
                    self.failure_kind != CrossFailureKind.NON_EQUIVALENT_FITS
                    or self.runner_up is None or not self.runner_up.direct_pair
                    or not self.support_output_eligible or not self.enclosing_support_fits):
                raise ValueError("enclosed Cross Review requires both unresolved pairs and the support ledger")
            if pair_basis and (
                self.best.single_side_inferred
                or self.best.height_inference_basis is not None
            ):
                raise ValueError("retained cross proposal basis is invalid")
            if not pair_basis and (
                not self.best.single_side_inferred
                or self.best.height_inference_basis is None
            ):
                raise ValueError("retained cross proposal basis is invalid")
            if (
                self.best.line_projection_basis
                != CrossLineProjectionBasis.RETAINED_REVIEW_STATISTICAL_FIT
            ):
                raise ValueError(
                    "retained cross proposal requires statistical-fit projection"
                )
            expected_height_projection = (
                CrossHeightProjectionBasis.COMPLETE_PHYSICAL_INTERVAL
                if pair_basis
                else CrossHeightProjectionBasis
                .RETAINED_REVIEW_CANONICAL_HEIGHT
            )
            if self.best.height_projection_basis != expected_height_projection:
                raise ValueError(
                    "retained cross proposal has invalid height projection"
                )
        elif self.best is not None and (
            self.best.line_projection_basis
            != CrossLineProjectionBasis.COMPLETE_PHYSICAL_DIRECTION
        ):
            raise ValueError(
                "statistical-fit projection cannot leave retained Review scope"
            )
        elif self.best is not None and (
            self.best.height_projection_basis
            != CrossHeightProjectionBasis.COMPLETE_PHYSICAL_INTERVAL
        ):
            raise ValueError(
                "canonical-height projection cannot leave retained Review scope"
            )
        if self.reason is not None and not self.reason:
            raise ValueError("cross competition reason cannot be empty")
