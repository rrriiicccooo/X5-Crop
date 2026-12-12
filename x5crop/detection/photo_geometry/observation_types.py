"""Typed, candidate-independent photo-boundary observations."""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from enum import Enum
import math

from ...domain import EvidenceState, FiniteInterval, ObservationId
from .line_observations import PhysicalLineRegion
from .native_stock_front_model import StockFrontRay
from .sequence_connection_model import SequenceConnectionConstraint
from .model import (
    BoundaryEvidenceState,
    BoundaryRole,
    MINIMUM_INDEPENDENT_SUPPORT_REGIONS,
    SPATIAL_SUPPORT_REGION_COUNT,
)


@dataclass(frozen=True)
class ProfileRun:
    run_id: str
    coordinate_interval_px: FiniteInterval
    transition_ids: tuple[ObservationId, ...]
    trace_coordinates_px: tuple[int, ...]
    role_hint: BoundaryRole | None
    qualified_anchor_roles: tuple[BoundaryRole, ...]
    support_fraction: float
    continuous_support_fraction: float
    fit_residual_px: float
    evidence_strength: float
    pair_qualified: bool = False

    def __post_init__(self) -> None:
        if (
            not self.run_id
            or not self.transition_ids
            or len(set(self.transition_ids)) != len(self.transition_ids)
            or not self.trace_coordinates_px
            or tuple(sorted(set(self.trace_coordinates_px)))
            != self.trace_coordinates_px
            or self.role_hint not in {None, BoundaryRole.TOP, BoundaryRole.BOTTOM}
            or len(set(self.qualified_anchor_roles))
            != len(self.qualified_anchor_roles)
            or any(
                role
                not in {
                    BoundaryRole.START,
                    BoundaryRole.END,
                    BoundaryRole.TOP,
                    BoundaryRole.BOTTOM,
                }
                for role in self.qualified_anchor_roles
            )
            or (
                self.role_hint is not None
                and any(
                    role != self.role_hint
                    for role in self.qualified_anchor_roles
                )
            )
            or not 0.0 <= self.support_fraction <= 1.0
            or not 0.0 <= self.continuous_support_fraction <= 1.0
            or not math.isfinite(self.fit_residual_px)
            or self.fit_residual_px < 0.0
            or not math.isfinite(self.evidence_strength)
            or self.evidence_strength < 0.0
        ):
            raise ValueError("profile run is invalid")

    def anchor_qualified_for(self, role: BoundaryRole) -> bool:
        return role in self.qualified_anchor_roles


class BoundaryEdgeMeasurementBasis(str, Enum):
    DIRECT_TRACE = "direct_trace"
    CROSS_HEIGHT_AGGREGATE = "cross_height_aggregate"
    BROAD_MATERIAL_TRACE = "broad_material_trace"
    DIRECT_WITH_AGGREGATE = "direct_with_aggregate"
    NATIVE_FILM_MATERIAL = "native_film_material"


@dataclass(frozen=True)
class NativeBroadEdgeSupport:
    support_observation_id: ObservationId
    paired_transition_ids: tuple[tuple[ObservationId, ObservationId], ...]
    shared_line_region: PhysicalLineRegion
    full_position_interval_px: FiniteInterval
    full_direction_interval_degrees: FiniteInterval

    def __post_init__(self) -> None:
        if (not isinstance(self.support_observation_id, ObservationId)
                or not self.paired_transition_ids
                or any(len(pair) != 2 or any(not isinstance(value, ObservationId) for value in pair)
                       for pair in self.paired_transition_ids)
                or len({identity for pair in self.paired_transition_ids for identity in pair})
                    != 2 * len(self.paired_transition_ids)
                or not isinstance(self.shared_line_region, PhysicalLineRegion)
                or not isinstance(self.full_position_interval_px, FiniteInterval)
                or not isinstance(self.full_direction_interval_degrees, FiniteInterval)):
            raise ValueError("native broad support changed its complete original correspondence")


@dataclass(frozen=True)
class BoundaryEdgeObservation:
    observation_id: ObservationId
    run_id: str
    discovery_interval_px: FiniteInterval
    reference_trace_px: float
    canonical_position_px: float
    fit_position_interval_px: FiniteInterval
    full_position_interval_px: FiniteInterval
    transition_ids: tuple[ObservationId, ...]
    trace_coordinates_px: tuple[int, ...]
    polarity: int
    support_fraction: float
    continuous_support_fraction: float
    fit_residual_px: float
    canonical_direction_degrees: float | None
    fit_direction_interval_degrees: FiniteInterval | None
    full_direction_interval_degrees: FiniteInterval | None
    measurement_basis: BoundaryEdgeMeasurementBasis
    aggregate_support_id: ObservationId | None = None
    qualified_anchor_roles: tuple[BoundaryRole, ...] = ()
    evidence_state: BoundaryEvidenceState = BoundaryEvidenceState.SUPPORT
    physical_line_region: PhysicalLineRegion | None = None
    position_protection_interval_px: FiniteInterval | None = None
    sequence_connection_constraint: SequenceConnectionConstraint | None = None
    raw_evidence_group_id: ObservationId | None = None
    added_regional_tone_role: BoundaryRole | None = None
    native_broad_supports: tuple[NativeBroadEdgeSupport, ...] = ()
    native_terminal_interface_id: ObservationId | None = None

    def with_native_broad_supports(self, supports: tuple[NativeBroadEdgeSupport, ...]) -> BoundaryEdgeObservation:
        def protect(original, *measured):
            intervals = (original, *measured)
            return FiniteInterval(
                min(interval.minimum for interval in intervals),
                max(interval.maximum for interval in intervals),
            )

        return replace(self, measurement_basis=BoundaryEdgeMeasurementBasis.DIRECT_WITH_AGGREGATE,
            aggregate_support_id=supports[0].support_observation_id, native_broad_supports=supports,
            full_position_interval_px=protect(self.full_position_interval_px,
                *(support.full_position_interval_px for support in supports)),
            full_direction_interval_degrees=protect(self.full_direction_interval_degrees,
                *(support.full_direction_interval_degrees for support in supports)))

    @property
    def effective_full_position_interval_px(self):
        constraint = self.sequence_connection_constraint
        if constraint is None:
            return self.full_position_interval_px
        physical = constraint.physical_line_region.project(self.reference_trace_px)
        protection = self.position_protection_interval_px
        dense = constraint.position_protection_interval_px
        return FiniteInterval(min(protection.minimum,dense.minimum,physical.minimum),
                              max(protection.maximum,dense.maximum,physical.maximum))

    def __post_init__(self) -> None:
        if self.native_terminal_interface_id is not None and (
                not isinstance(self.native_terminal_interface_id, ObservationId)
                or self.measurement_basis != BoundaryEdgeMeasurementBasis.NATIVE_FILM_MATERIAL
                or self.physical_line_region is None or len(self.qualified_anchor_roles) != 1):
            raise ValueError("native terminal interface must own a measured film edge")
        if self.raw_evidence_group_id is not None and not isinstance(self.raw_evidence_group_id, ObservationId):
            raise TypeError("native raw correlation requires its typed source group")
        protection, constraint = self.position_protection_interval_px, self.sequence_connection_constraint
        supports = self.native_broad_supports
        if type(supports) is not tuple or any(not isinstance(support, NativeBroadEdgeSupport) for support in supports):
            raise TypeError("native broad support requires its ordered typed paths")
        support_ids = tuple(support.support_observation_id for support in supports)
        if supports and (
                self.measurement_basis != BoundaryEdgeMeasurementBasis.DIRECT_WITH_AGGREGATE
                or self.physical_line_region is None or constraint is not None
                or self.added_regional_tone_role is not None
                or support_ids != tuple(sorted(set(support_ids), key=str))
                or self.aggregate_support_id != support_ids[0]
                or protection is None or self.full_direction_interval_degrees is None
                or tuple(sharp for sharp, _material in supports[0].paired_transition_ids) != self.transition_ids
                or any(support.shared_line_region.reference_trace_px != self.reference_trace_px
                       or support.paired_transition_ids != supports[0].paired_transition_ids
                       or not self.full_position_interval_px.contains(support.full_position_interval_px.minimum)
                       or not self.full_position_interval_px.contains(support.full_position_interval_px.maximum)
                       or not self.full_direction_interval_degrees.contains(support.full_direction_interval_degrees.minimum)
                       or not self.full_direction_interval_degrees.contains(support.full_direction_interval_degrees.maximum)
                       for support in supports)):
            raise ValueError("native broad support changed the original sharp edge")
        if protection is not None and (not isinstance(protection,FiniteInterval)
                or protection.minimum < self.full_position_interval_px.minimum-1.e-9
                or protection.maximum > self.full_position_interval_px.maximum+1.e-9
                or not protection.contains(self.fit_position_interval_px.minimum,epsilon=1.e-9)
                or not protection.contains(self.fit_position_interval_px.maximum,epsilon=1.e-9)):
            raise ValueError("native Sequence position protection changed its original full envelope")
        if constraint is not None and (not isinstance(constraint,SequenceConnectionConstraint) or protection is None
                or constraint.observation_id != self.observation_id
                or constraint.original_transition_ids != self.transition_ids
                or constraint.original_physical_line_region != self.physical_line_region):
            raise ValueError("Sequence connection changed its original parent")
        if (
            not self.run_id
            or not isinstance(self.discovery_interval_px, FiniteInterval)
            or not self.transition_ids
            or self.polarity not in {-1, 0, 1}
            or not self.trace_coordinates_px
            or not math.isfinite(self.reference_trace_px)
            or not math.isfinite(self.canonical_position_px)
            or not self.fit_position_interval_px.contains(
                self.canonical_position_px,
                epsilon=1.0e-9,
            )
            or not self.full_position_interval_px.contains(
                self.fit_position_interval_px.minimum,
                epsilon=1.0e-9,
            )
            or not self.full_position_interval_px.contains(
                self.fit_position_interval_px.maximum,
                epsilon=1.0e-9,
            )
            or not 0.0 <= self.support_fraction <= 1.0
            or not 0.0 <= self.continuous_support_fraction <= 1.0
            or not math.isfinite(self.fit_residual_px)
            or self.fit_residual_px < 0.0
            or not isinstance(
                self.measurement_basis,
                BoundaryEdgeMeasurementBasis,
            )
            or (
                self.measurement_basis
                == BoundaryEdgeMeasurementBasis.DIRECT_WITH_AGGREGATE
            )
            != (self.aggregate_support_id is not None)
            or (
                self.aggregate_support_id is not None
                and self.aggregate_support_id == self.observation_id
            )
            or (
                self.added_regional_tone_role is not None
                and (
                    not isinstance(self.added_regional_tone_role, BoundaryRole)
                    or self.measurement_basis != BoundaryEdgeMeasurementBasis.DIRECT_WITH_AGGREGATE
                    or self.added_regional_tone_role not in self.qualified_anchor_roles
                    or len(self.qualified_anchor_roles) != 2
                    or self.physical_line_region is None
                )
            )
            or (
                (self.canonical_direction_degrees is None)
                != (self.fit_direction_interval_degrees is None)
            )
            or (
                (self.canonical_direction_degrees is None)
                != (self.full_direction_interval_degrees is None)
            )
            or (
                self.canonical_direction_degrees is not None
                and (
                    not math.isfinite(self.canonical_direction_degrees)
                    or not self.fit_direction_interval_degrees.contains(
                        self.canonical_direction_degrees,
                        epsilon=1.0e-9,
                    )
                    or not self.full_direction_interval_degrees.contains(
                        self.fit_direction_interval_degrees.minimum,
                        epsilon=1.0e-9,
                    )
                    or not self.full_direction_interval_degrees.contains(
                        self.fit_direction_interval_degrees.maximum,
                        epsilon=1.0e-9,
                    )
                )
            )
            or self.evidence_state != BoundaryEvidenceState.SUPPORT
            or (
                self.physical_line_region is not None
                and (
                    self.canonical_direction_degrees is None
                    or self.physical_line_region.reference_trace_px != self.reference_trace_px
                    or not self.full_position_interval_px.contains(
                        self.physical_line_region.project(self.reference_trace_px).minimum,
                        epsilon=1.0e-9,
                    )
                    or not self.full_position_interval_px.contains(
                        self.physical_line_region.project(self.reference_trace_px).maximum,
                        epsilon=1.0e-9,
                    )
                )
            )
            or len(set(self.qualified_anchor_roles))
            != len(self.qualified_anchor_roles)
            or any(
                role not in {BoundaryRole.START, BoundaryRole.END}
                for role in self.qualified_anchor_roles
            )
        ):
            raise ValueError("boundary edge observation is invalid")


class AggregateEdgeResolutionKind(str, Enum):
    BOUND_DIRECT_EDGE = "bound_direct_edge"
    MATCHED_EXISTING_EDGE = "matched_existing_edge"
    STANDALONE_EDGE = "standalone_edge"
    REDUNDANT_EXISTING_EDGE = "redundant_existing_edge"
    AMBIGUOUS_EXISTING_MATCH = "ambiguous_existing_match"
    INSUFFICIENT_SPATIAL_SUPPORT = "insufficient_spatial_support"


class AggregateEdgeResolutionFailureKind(str, Enum):
    INSUFFICIENT_INDEPENDENT_SPATIAL_SUPPORT = (
        "insufficient_independent_spatial_support"
    )
    MULTIPLE_COMPATIBLE_EXISTING_EDGES = (
        "multiple_compatible_existing_edges"
    )
    MULTIPLE_AGGREGATES_FOR_ONE_EXISTING_EDGE = (
        "multiple_aggregates_for_one_existing_edge"
    )


@dataclass(frozen=True)
class AggregateEdgeResolution:
    """How one three-region aggregate may enter the edge ledger."""

    support_observation_id: ObservationId
    state: EvidenceState
    kind: AggregateEdgeResolutionKind
    compatible_existing_edge_ids: tuple[ObservationId, ...]
    final_edge_observation_id: ObservationId | None
    failure_kind: AggregateEdgeResolutionFailureKind | None
    added_regional_tone_role: BoundaryRole | None = None

    def __post_init__(self) -> None:
        ambiguous = self.kind == (
            AggregateEdgeResolutionKind.AMBIGUOUS_EXISTING_MATCH
        )
        insufficient = self.kind == (
            AggregateEdgeResolutionKind.INSUFFICIENT_SPATIAL_SUPPORT
        )
        failed = ambiguous or insufficient
        expected_state = (
            EvidenceState.CONTRADICTED
            if ambiguous
            else EvidenceState.UNAVAILABLE
            if insufficient
            else EvidenceState.SUPPORTED
        )
        if (
            not isinstance(self.support_observation_id, ObservationId)
            or not isinstance(self.state, EvidenceState)
            or not isinstance(self.kind, AggregateEdgeResolutionKind)
            or (self.added_regional_tone_role is not None
                and (not isinstance(self.added_regional_tone_role, BoundaryRole)
                     or self.kind != AggregateEdgeResolutionKind.BOUND_DIRECT_EDGE))
            or tuple(sorted(set(self.compatible_existing_edge_ids)))
            != self.compatible_existing_edge_ids
            or any(
                not isinstance(item, ObservationId)
                for item in self.compatible_existing_edge_ids
            )
            or self.state != expected_state
            or failed != (self.failure_kind is not None)
            or (
                self.failure_kind is not None
                and not isinstance(
                    self.failure_kind,
                    AggregateEdgeResolutionFailureKind,
                )
            )
            or (
                self.failure_kind
                == AggregateEdgeResolutionFailureKind
                .INSUFFICIENT_INDEPENDENT_SPATIAL_SUPPORT
                and not insufficient
            )
            or (
                self.failure_kind
                == AggregateEdgeResolutionFailureKind
                .MULTIPLE_COMPATIBLE_EXISTING_EDGES
                and len(self.compatible_existing_edge_ids) <= 1
            )
            or (
                self.failure_kind
                == AggregateEdgeResolutionFailureKind
                .MULTIPLE_AGGREGATES_FOR_ONE_EXISTING_EDGE
                and len(self.compatible_existing_edge_ids) != 1
            )
            or (
                self.kind
                in {
                    AggregateEdgeResolutionKind.BOUND_DIRECT_EDGE,
                    AggregateEdgeResolutionKind.MATCHED_EXISTING_EDGE,
                    AggregateEdgeResolutionKind.REDUNDANT_EXISTING_EDGE,
                }
                and len(self.compatible_existing_edge_ids) != 1
            )
            or (
                self.kind
                == AggregateEdgeResolutionKind.STANDALONE_EDGE
                and (
                    self.compatible_existing_edge_ids
                    or self.final_edge_observation_id
                    != self.support_observation_id
                )
            )
            or (
                self.kind
                in {
                    AggregateEdgeResolutionKind.BOUND_DIRECT_EDGE,
                    AggregateEdgeResolutionKind.MATCHED_EXISTING_EDGE,
                    AggregateEdgeResolutionKind.REDUNDANT_EXISTING_EDGE,
                }
                and self.final_edge_observation_id
                not in self.compatible_existing_edge_ids
            )
            or (
                failed
                and (
                    self.final_edge_observation_id is not None
                    or (
                        insufficient
                        and self.compatible_existing_edge_ids
                    )
                )
            )
        ):
            raise ValueError("aggregate edge resolution is invalid")


class SeparatorMaterialPolarity(str, Enum):
    DARK = "dark"
    LIGHT = "light"


class SeparatorBandMeasurementBasis(str, Enum):
    DIRECT_TRACE = "direct_trace"
    CROSS_HEIGHT_AGGREGATE = "cross_height_aggregate"
    BROAD_MATERIAL_TRACE = "broad_material_trace"
    NATIVE_FILM_MATERIAL = "native_film_material"


class SeparatorMaterialRegionState(str, Enum):
    SUPPORTED = "supported"
    TONE_UNRESOLVED = "tone_unresolved"
    MATERIAL_NON_UNIFORM = "material_non_uniform"


@dataclass(frozen=True)
class SeparatorMaterialRegionObservation:
    region_index: int
    sample_count: int
    material_contrast_interval: FiniteInterval
    core_texture_interval: FiniteInterval
    state: SeparatorMaterialRegionState

    def __post_init__(self) -> None:
        if (
            not 0 <= self.region_index < SPATIAL_SUPPORT_REGION_COUNT
            or self.sample_count <= 0
            or self.core_texture_interval.minimum < 0.0
            or not isinstance(self.state, SeparatorMaterialRegionState)
        ):
            raise ValueError("separator material region observation is invalid")


@dataclass(frozen=True)
class NativeUniformSeparatorCore:
    """One full-depth interior value shared by all adjacent direct traces."""

    rgb: tuple[int, int, int]
    registered_gray: int

    def __post_init__(self) -> None:
        if (type(self.rgb) is not tuple or len(self.rgb) != 3
                or any(type(value) is not int or not 0 <= value <= 65535 for value in self.rgb)
                or type(self.registered_gray) is not int or not 0 <= self.registered_gray <= 255):
            raise ValueError("native separator core requires one exact RGB value and its registered gray")


@dataclass(frozen=True)
class NativeBroadSeparatorCoreSample:
    """Absolute native luma of the certainly interior pixels on one trace."""

    trace_coordinate_px: int
    left_transition_id: ObservationId
    right_transition_id: ObservationId
    luma_mean: float
    luma_texture: float

    def __post_init__(self) -> None:
        if (type(self.trace_coordinate_px) is not int or self.trace_coordinate_px < 0
                or not isinstance(self.left_transition_id, ObservationId)
                or not isinstance(self.right_transition_id, ObservationId)
                or self.left_transition_id == self.right_transition_id
                or any(not 0.0 <= number <= 65535.0 for number in (self.luma_mean, self.luma_texture))):
            raise ValueError("native broad separator core lost its original pair or intensity range")


@dataclass(frozen=True)
class NativeSeparatorGapBound:
    source_id: str
    band_id: ObservationId
    left_id: ObservationId
    right_id: ObservationId
    reference_trace_px: float
    at_reference_px: FiniteInterval
    across_lane_px: FiniteInterval

    def __post_init__(self) -> None:
        if (not isinstance(self.source_id,str) or not self.source_id
                or not all(isinstance(identity,ObservationId) for identity in (self.band_id,self.left_id,self.right_id))
                or self.left_id == self.right_id or not math.isfinite(self.reference_trace_px)
                or not isinstance(self.at_reference_px,FiniteInterval)
                or not isinstance(self.across_lane_px,FiniteInterval)
                or self.across_lane_px.minimum <= 0.
                or not self.across_lane_px.contains(self.at_reference_px.minimum,epsilon=1.e-9)
                or not self.across_lane_px.contains(self.at_reference_px.maximum,epsilon=1.e-9)):
            raise ValueError("native separator bound lost its exact signed material domain")


@dataclass(frozen=True, slots=True)
class SeparatorFaceExtension:
    source_id: str
    query_id: str
    band_id: ObservationId
    observation_id: ObservationId
    supporting_rays: tuple[StockFrontRay, ...]
    stock_divider_interval: tuple[int, int] | None = None

    def __post_init__(self):
        if (not self.source_id or not self.query_id
                or not isinstance(self.band_id,ObservationId) or not isinstance(self.observation_id,ObservationId)
                or not self.supporting_rays
                or any(not isinstance(ray,StockFrontRay) for ray in self.supporting_rays)
                or tuple(ray.trace_px for ray in self.supporting_rays)
                   != tuple(sorted({ray.trace_px for ray in self.supporting_rays}))
                or self.stock_divider_interval is not None and (
                    len(self.stock_divider_interval) != 2
                    or any(type(item) is not int for item in self.stock_divider_interval)
                    or not 0 < self.stock_divider_interval[0] < self.stock_divider_interval[1])):
            raise ValueError("separator face support lost its independent original rays")


@dataclass(frozen=True)
class SeparatorBandObservation:
    """Directly visible positive-width separator material.

    Contact and overlap have no positive material band and therefore
    travel through role-bound edge/adjacency evidence instead.  Keeping
    this interval non-negative is a type boundary, not a clamp on ``g[i]``.
    """

    observation_id: ObservationId
    left_edge_observation_id: ObservationId
    right_edge_observation_id: ObservationId
    left_run_id: str
    right_run_id: str
    measurement_basis: SeparatorBandMeasurementBasis
    material_polarity: SeparatorMaterialPolarity
    gap_interval_px: FiniteInterval
    transition_ids: tuple[ObservationId, ...]
    material_support_region_count: int
    continuous_support_fraction: float
    material_contrast: float
    material_contrast_interval: FiniteInterval
    core_texture: float
    core_texture_interval: FiniteInterval
    material_regions: tuple[SeparatorMaterialRegionObservation, ...]
    evidence_state: BoundaryEvidenceState = BoundaryEvidenceState.SUPPORT
    native_uniform_core: NativeUniformSeparatorCore | None = None
    native_broad_core_samples: tuple[NativeBroadSeparatorCoreSample, ...] = ()
    native_gap_bound: NativeSeparatorGapBound | None = None
    native_film_material_group_id: ObservationId | None = None
    native_film_material_shared_core_used: bool = False
    native_material_separator_position: tuple[int, int, int] | None = None
    native_registered_compartment_group_id: ObservationId | None = None
    native_face_extensions: tuple[SeparatorFaceExtension, ...] = ()

    def __post_init__(self) -> None:
        if (not isinstance(self.native_face_extensions,tuple)
                or any(not isinstance(extension,SeparatorFaceExtension)
                    or extension.band_id!=self.observation_id
                    or extension.observation_id not in (self.left_edge_observation_id,self.right_edge_observation_id)
                    or extension.stock_divider_interval is None
                    for extension in self.native_face_extensions)
                or len({extension.observation_id for extension in self.native_face_extensions})
                    != len(self.native_face_extensions)
                or self.native_face_extensions and (
                    self.measurement_basis!=SeparatorBandMeasurementBasis.DIRECT_TRACE
                    or self.material_polarity!=SeparatorMaterialPolarity.DARK
                    or self.material_support_region_count!=SPATIAL_SUPPORT_REGION_COUNT-1)):
            raise ValueError("separator face extension borrowed another original dark band")
        if self.native_film_material_group_id is not None and (
            not isinstance(self.native_film_material_group_id, ObservationId)
            or self.measurement_basis != SeparatorBandMeasurementBasis.NATIVE_FILM_MATERIAL
        ):
            raise ValueError("native film material group changed its band owner")
        if self.native_film_material_shared_core_used and self.native_film_material_group_id is None:
            raise ValueError("material statistics lost the independently measured shared core")
        if self.native_registered_compartment_group_id is not None and (
            not isinstance(self.native_registered_compartment_group_id, ObservationId)
            or self.native_film_material_group_id is not None
            or self.native_material_separator_position is None
        ):
            raise ValueError("registered material band lost its original native compartment")
        if self.native_material_separator_position is not None:
            ordinal, count, direction = self.native_material_separator_position
            if (self.native_film_material_group_id is None and self.native_registered_compartment_group_id is None
                    or self.material_support_region_count != SPATIAL_SUPPORT_REGION_COUNT
                    or not 1 <= ordinal < count or direction not in (-1, 1)):
                raise ValueError('separator position requires an independently closed physical compartment')
        if (
            not self.left_run_id
            or not self.right_run_id
            or not isinstance(
                self.measurement_basis,
                SeparatorBandMeasurementBasis,
            )
            or not isinstance(
                self.material_polarity,
                SeparatorMaterialPolarity,
            )
            or self.gap_interval_px.minimum < 0.0
            or not self.transition_ids
            or len(set(self.transition_ids)) != len(self.transition_ids)
            or not 0
            <= self.material_support_region_count
            <= SPATIAL_SUPPORT_REGION_COUNT
            or not 0.0 <= self.continuous_support_fraction <= 1.0
            or not math.isfinite(self.material_contrast)
            or not math.isfinite(self.core_texture)
            or self.core_texture < 0.0
            or not self.material_contrast_interval.contains(
                self.material_contrast,
                epsilon=1.0e-9,
            )
            or not self.core_texture_interval.contains(
                self.core_texture,
                epsilon=1.0e-9,
            )
            or self.core_texture_interval.minimum < 0.0
            or not MINIMUM_INDEPENDENT_SUPPORT_REGIONS
            <= len(self.material_regions)
            <= SPATIAL_SUPPORT_REGION_COUNT
            or tuple(sorted(item.region_index for item in self.material_regions))
            != tuple(item.region_index for item in self.material_regions)
            or len({item.region_index for item in self.material_regions})
            != len(self.material_regions)
            or self.material_support_region_count
            != sum(
                item.state == SeparatorMaterialRegionState.SUPPORTED
                for item in self.material_regions
            )
            or self.evidence_state
            not in {
                BoundaryEvidenceState.SUPPORT,
                BoundaryEvidenceState.CONTRADICTION,
            }
            or (
                self.evidence_state == BoundaryEvidenceState.SUPPORT
                and self.material_support_region_count
                < MINIMUM_INDEPENDENT_SUPPORT_REGIONS
            )
            or (
                self.evidence_state == BoundaryEvidenceState.CONTRADICTION
                and (
                    len(self.material_regions)
                    != SPATIAL_SUPPORT_REGION_COUNT
                    or self.material_support_region_count
                    >= MINIMUM_INDEPENDENT_SUPPORT_REGIONS
                )
            )
        ):
            raise ValueError("separator band observation is invalid")
        if self.native_uniform_core is not None and (
                not isinstance(self.native_uniform_core, NativeUniformSeparatorCore)
                or self.measurement_basis != SeparatorBandMeasurementBasis.DIRECT_TRACE
                or self.material_support_region_count != SPATIAL_SUPPORT_REGION_COUNT
                or self.core_texture_interval != FiniteInterval.exact(0.0)
                or self.core_texture != 0.0
                or 2 * sum(region.sample_count for region in self.material_regions) != len(self.transition_ids)):
            raise ValueError("native separator core lost its complete direct material support")
        if type(self.native_broad_core_samples) is not tuple or (self.native_broad_core_samples and (
                self.measurement_basis != SeparatorBandMeasurementBasis.BROAD_MATERIAL_TRACE
                or any(not isinstance(item, NativeBroadSeparatorCoreSample) for item in self.native_broad_core_samples)
                or tuple(sorted({item.trace_coordinate_px for item in self.native_broad_core_samples}))
                   != tuple(item.trace_coordinate_px for item in self.native_broad_core_samples)
                or len(self.native_broad_core_samples) != sum(region.sample_count for region in self.material_regions)
                or not {identity for item in self.native_broad_core_samples
                        for identity in (item.left_transition_id, item.right_transition_id)}.issubset(self.transition_ids))):
            raise ValueError("native broad separator samples changed their measurement basis or paired traces")
        bound = self.native_gap_bound
        if bound is not None and (
                not isinstance(bound,NativeSeparatorGapBound)
                or bound.band_id != self.observation_id
                or (bound.left_id,bound.right_id) != (self.left_edge_observation_id,self.right_edge_observation_id)
                or self.evidence_state != BoundaryEvidenceState.SUPPORT
                or self.material_support_region_count != SPATIAL_SUPPORT_REGION_COUNT
                or not bound.at_reference_px.contains(self.gap_interval_px.minimum,epsilon=1.e-9)
                or not bound.at_reference_px.contains(self.gap_interval_px.maximum,epsilon=1.e-9)):
            raise ValueError("native separator bound changed its original registered band")


@dataclass(frozen=True)
class NativeSourceExteriorSupport:
    source_id: str
    query_id: str
    side_increasing: bool
    rgb_minimum: tuple[int, int, int]
    rgb_maximum: tuple[int, int, int]
    normal_read_interval: tuple[int, int]
    trace_rail_depth: int
    exact_front_samples: tuple[tuple[int, int, ObservationId], ...]

    def __post_init__(self) -> None:
        low, high = self.normal_read_interval
        traces = tuple(trace for trace, _, _ in self.exact_front_samples)
        if (not self.source_id or not self.query_id or type(self.side_increasing) is not bool
                or type(low) is not int or type(high) is not int or not 0 <= low < high
                or type(self.trace_rail_depth) is not int or self.trace_rail_depth < 1
                or len(self.rgb_minimum) != 3 or len(self.rgb_maximum) != 3
                or any(type(a) is not int or type(b) is not int or not 0 <= a <= b <= 65535
                       for a, b in zip(self.rgb_minimum, self.rgb_maximum, strict=True))
                or not traces or traces != tuple(sorted(set(traces)))
                or any(type(trace) is not int or trace < 0 or type(position) is not int
                       or not low < position < high - 1 or not isinstance(identity, ObservationId)
                       for trace, position, identity in self.exact_front_samples)):
            raise ValueError("native terminal exterior lost its original raster fronts")


@dataclass(frozen=True, slots=True)
class NativeLeadingMaterialTrace:
    trace: int
    exterior_transition_id: ObservationId | None
    inner_transition_id: ObservationId
    exterior_full_position: FiniteInterval | None
    exterior_native_front: FiniteInterval
    inner_full_position: FiniteInterval
    material_core_windows: tuple[tuple[int, int], ...]
    material_core_rgb: tuple[tuple[float, float, float], ...]
    held_out_planes: tuple[tuple[float, ...], ...]
    face_rgb: tuple[tuple[tuple[float, float, float], ...], ...]
    face_distances: tuple[tuple[float, ...], ...]


@dataclass(frozen=True, slots=True)
class NativeLeadingMaterialSupport:
    source_id: str
    query_id: str
    source_plate_band_id: ObservationId | None
    source_plate_edge_ids: tuple[ObservationId, ObservationId]
    direction: int
    source_normal_length: int
    transverse_radius: int
    normal_window_sizes: tuple[int, ...]
    native_plate_traces: tuple[
        tuple[int, ObservationId, ObservationId, tuple[int, int], int, int], ...
    ]
    native_front_read_span: tuple[int, int]
    native_front_source_intervals: tuple[tuple[int, FiniteInterval], ...]
    associated_broad_observation_ids: tuple[ObservationId, ...]
    material_traces: tuple[NativeLeadingMaterialTrace, ...]
    paired_supported_traces: tuple[int, ...]


@dataclass(frozen=True)
class OuterMaterialBoundaryObservation:
    """One outer material band supporting an inner aperture-edge hypothesis.

    The two physical edges carry the same START or END role.  The inner edge
    may own only the corresponding first/last template role. The band cannot
    prove that its material lies outside the aperture, so it does not revoke
    an independently authorized exterior edge. Correlated direct, cross-height
    and broad-material measurements are collapsed into one evidence group.
    """

    observation_id: ObservationId
    evidence_group_id: ObservationId
    role: BoundaryRole
    boundary_edge_observation_id: ObservationId
    exterior_edge_observation_id: ObservationId
    supporting_band_observation_ids: tuple[ObservationId, ...]
    measurement_bases: tuple[SeparatorBandMeasurementBasis, ...]
    material_polarities: tuple[SeparatorMaterialPolarity, ...]
    material_interval_px: FiniteInterval
    independent_support_region_count: int
    exterior_edge_has_intrinsic_authority: bool
    state: EvidenceState = EvidenceState.SUPPORTED
    native_source_exterior: NativeSourceExteriorSupport | None = None
    native_leading_material: NativeLeadingMaterialSupport | None = None
    native_aperture_scene_id: ObservationId | None = None

    def __post_init__(self) -> None:
        native_leading = self.native_leading_material is not None
        if (
            not isinstance(self.observation_id, ObservationId)
            or not isinstance(self.evidence_group_id, ObservationId)
            or self.role not in {BoundaryRole.START, BoundaryRole.END}
            or not isinstance(
                self.boundary_edge_observation_id,
                ObservationId,
            )
            or not isinstance(
                self.exterior_edge_observation_id,
                ObservationId,
            )
            or self.boundary_edge_observation_id
            == self.exterior_edge_observation_id
            or tuple(sorted(set(self.supporting_band_observation_ids)))
            != self.supporting_band_observation_ids
            or bool(self.supporting_band_observation_ids) == native_leading
            or any(
                not isinstance(item, ObservationId)
                for item in self.supporting_band_observation_ids
            )
            or tuple(
                item
                for item in SeparatorBandMeasurementBasis
                if item in self.measurement_bases
            )
            != self.measurement_bases
            or bool(self.measurement_bases) == native_leading
            or tuple(
                item
                for item in SeparatorMaterialPolarity
                if item in self.material_polarities
            )
            != self.material_polarities
            or bool(self.material_polarities) == native_leading
            or self.material_interval_px.minimum < 0.0
            or self.independent_support_region_count
            not in {
                MINIMUM_INDEPENDENT_SUPPORT_REGIONS,
                SPATIAL_SUPPORT_REGION_COUNT,
            }
            or not isinstance(
                self.exterior_edge_has_intrinsic_authority,
                bool,
            )
            or (
                self.independent_support_region_count
                < SPATIAL_SUPPORT_REGION_COUNT
                and not self.exterior_edge_has_intrinsic_authority
            )
            or self.state != EvidenceState.SUPPORTED
            or (native_leading and (
                self.role != BoundaryRole.START
                or self.native_source_exterior is not None
                or not self.exterior_edge_has_intrinsic_authority
                or self.independent_support_region_count != SPATIAL_SUPPORT_REGION_COUNT
            ))
            or (self.native_aperture_scene_id is not None and (
                not isinstance(self.native_aperture_scene_id, ObservationId)
                or not (native_leading or self.native_source_exterior is not None)
                or self.independent_support_region_count != SPATIAL_SUPPORT_REGION_COUNT
            ))
        ):
            raise ValueError("outer material boundary observation is invalid")


@dataclass(frozen=True)
class BasicAxisProfile:
    """One lane/axis profile retaining fixed per-trace run identity."""

    axis_name: str
    coordinate_count: int
    trace_coordinates_px: tuple[int, ...]
    runs: tuple[ProfileRun, ...]
    _runs_by_trace: dict[int, tuple[ProfileRun, ...]] = field(
        init=False,
        repr=False,
        compare=False,
    )

    def __post_init__(self) -> None:
        if (
            self.axis_name not in {"sequence", "cross"}
            or self.coordinate_count <= 0
            or tuple(sorted(set(self.trace_coordinates_px)))
            != self.trace_coordinates_px
            or tuple(
                sorted(
                    self.runs,
                    key=lambda item: (
                        item.coordinate_interval_px.center,
                        item.run_id,
                    ),
                )
            )
            != self.runs
        ):
            raise ValueError("basic axis profile is invalid")
        by_trace: dict[int, list[ProfileRun]] = {
            trace: [] for trace in self.trace_coordinates_px
        }
        for run in self.runs:
            for trace in run.trace_coordinates_px:
                by_trace.setdefault(trace, []).append(run)
        object.__setattr__(
            self,
            "_runs_by_trace",
            {
                trace: tuple(
                    sorted(
                        values,
                        key=lambda item: (
                            item.coordinate_interval_px.center,
                            item.run_id,
                        ),
                    )
                )
                for trace, values in by_trace.items()
            },
        )

    def runs_at_trace(self, trace_coordinate_px: int) -> tuple[ProfileRun, ...]:
        return self._runs_by_trace.get(trace_coordinate_px, ())
