"""Current-only runtime records for bounded template detection.

This module is the narrow hand-off between registered measurements, template
fits, source selection, and the existing gate/output path.  It deliberately
contains no search algorithm and no historical candidate representation.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import Enum
from functools import cached_property
from types import MappingProxyType
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .template_phase_output import CommonPhaseOutput, CompletePhaseOutputProof
    from .source_native_size_review import SourceNativeSizeReview
    from .native_member_review import NativeMemberReviewPortfolio
    from .fixed_window_center_review import FixedWindowCenterReview
    from .template_global_common_size import GlobalCommonSizeRecovery

from ...domain import EvidenceState, FiniteInterval
from ..gate_checks import DetectionFailureFact, TypedAssessment
from ..source_core import SourceLaneEvidence
from .content_veto_model import ContentVetoFact, PrecedingContentSeparation
from .coarse_strip_support import CoarseStripSupport
from .coarse_native_association_model import CoarseNativeAssociationWork, CoarseNativeLineAssociation
from .native_trace_continuity import NativeTraceContinuityEvidence, NativeTraceContinuityWork
from .exterior_region_measurement import ExteriorRegionAvailability, ExteriorRegionMeasurement, ExteriorRegionWork
from .line_observations import PhotoBoundaryObservation, SideTransitionRegion
from .measurement_model import (
    PhotoBoundaryCoverageReceipt,
    PhotoBoundaryMeasurementSet,
    SequenceTransitionObservation,
)
from .model import BoundaryAxis, BoundaryEvidenceState, BoundaryRole, QueryPurpose, MINIMUM_INDEPENDENT_SUPPORT_REGIONS
from .native_separator_face_extension import SeparatorFaceExtensionStage, certified_separator_face_extensions
from .native_stock_partition import NativeStockPartition
from .native_terminal_stock_faces import NativeTerminalStockFaces, terminal_stock_output_protections
from .native_contact_separator import NativeContactSeparatorRead
from .registered_measurement import registered_baseline_query_groups
from .broad_material_association import BroadAssociationState, broad_family_sources_supported
from .observation_types import (
    BasicAxisProfile,
    BoundaryEdgeMeasurementBasis,
    BoundaryEdgeObservation,
    AggregateEdgeResolution,
    AggregateEdgeResolutionKind,
    OuterMaterialBoundaryObservation,
    SeparatorBandMeasurementBasis,
    SeparatorBandObservation,
)
from .output_model import (
    CommonOutputFootprint,
    DirectUseBudgetAssessment,
    OutputFootprint,
    OutputSlotIdentity,
    ResolvedOutputSlots,
)
from .search_model import SequenceAnchorDiscoveryDomain
from .source_geometry import SourceScanGeometry
from .direct_composition import DirectPhotoWindow, SourceComposition, compose_selected
from .native_raster_exterior import RasterExteriorRead
from .template_cross_model import (
    CrossBoundaryFamilyResolution,
    CrossEvidence,
    CrossFitCompetition,
    CrossRoleBinding,
    TemplateCrossInput,
)
from .template_common_output import (
    CommonHOutput, CommonHOutputAuthority, CompleteCrossHeightCalibration,
    common_h_fit_members, photo_frame_output_storage_bounds,
)
from .template_photo_frame_collection import (
    PhotoFrameInterpretationScope,
    PhotoFrameCrossCollection, PhotoFrameCrossRegistrationStage,
    validate_photo_frame_collection_parent, validate_photo_frame_registration_parent,
    photo_frame_following_support_memory_bound,
)
from .template_photo_frame_output import PhotoFrameOutputAttempt
from .template_phase_model import PhaseFitStatus
from .template_direct_role_aperture_domain import (
    DirectRoleApertureDomainAuthority,
)
from .template_output_qualification import assert_output_budget_binding
from .template_current_output import (
    InitialCrossSourceInput, CurrentOutputQualification, CurrentOutputQualificationWork,
    independent_cross_recovery_source,
)
from .template_evidence import EvidenceUseFact
from .template_enclosing_support_aperture import (
    EnclosingSupportApertureAuthority,
)
from .template_frame_width import SourceFrameWidthAuthority
from .template_acceptability_features import (
    PLACEMENT_FEATURE_DEFINITIONS,
    PlacementAcceptabilityFeatures,
)
from .template_holder_fill import HolderFillAssessment
from .template_model import SourceFrameWidthAuthorityBasis, TemplateSpec
from .template_measurement_plan_model import MAX_CROSS_PAIRS, TemplateMeasurementPlan
from .template_nominal_grid_model import CalibratedNominalGridAuthority
from .template_phase_model import PhaseFitResult, TemplatePhaseInput
from .template_placement import FormatPlacement
from .template_registration import (
    RegisteredCrossEvidence,
    CrossRegistrationWorkReceipt,
    cross_registration_retained_byte_bound,
    cross_registration_components_retained_byte_bound,
    membership_projection_coverage,
    project_cross_solver_bindings,
    validate_cross_family_provenance,
    validate_cross_line_provenance,
    validate_membership_registration,
)
from .template_family_membership import MembershipAtom
from .observations import validate_broad_material_edge_provenance
from .sequence_connection_model import SequenceConnectionWork
from .sequence_connections import SequenceConnectionEvidence
from .sequence_polarity_model import SequencePolarityProof, SequencePolarityWork
from .separator_observations import NativeSeparatorCoreWork
from .native_contact_material import NativeContactMaterialStage
from .native_aperture_compartments import NativeApertureCompartmentEvidence
from .native_single_aperture import SingleApertureEvidence
from .native_leading_role_front import NativeLeadingRoleStage
from .native_separator_rails import NativeSeparatorRailStage
from .native_terminal_padding_model import NativeSourceTerminalWork
from .coherent_cross_roles import CoherentCrossRoleWork
from .template_projection_snapshots import PhaseProjectionSnapshotPortfolio, ProjectionSnapshotWork
from .aggregate_edge_work import (
    AggregateEdgeWork, aggregate_edge_retained_byte_bound, aggregate_edge_value_visit_bound,
    validate_aggregate_edge_work_stages,
)
from .native_compartment_work import NativeCompartmentWork
from .native_optical_compartments import NativeOpticalCompartmentProtection
from .native_divider_ordinal import DividerOrdinalMeasurement
from .native_optical_aperture_ordinals import OpticalApertureOrdinalRead, paired_terminal_stock_protections
from .native_raster_guarded_partition import GuardedRasterOrdinalEvidence


def late_measurement_peak(coverage, exterior, sequence=None, association=None, continuity=None,
                          source_width_chain_retained_bytes=0, sequence_polarity=None,
                          coherent_cross_role=None, projection_snapshot_work=None,
                          aggregate_edge_work=(), native_separator_core_work=None, contact_material_stage=None,
                          native_separator_rail_stage=None, native_source_terminal_work=None, native_compartment_work=None,
                          native_divider_work=None, optical_topology_work=None):
    original = max([0 if exterior is None else exterior.peak_temporary_bytes,
                    *(item.peak_temporary_bytes for item in coverage)])
    polarity_persistent = (0 if sequence_polarity is None or not sequence_polarity.peak_temporary_bytes
                          else sequence_polarity.persistent_input_bytes + sequence_polarity.retained_bytes)
    aggregate_persistent = max((work.persistent_input_bytes + work.retained_byte_bound
                               for work in aggregate_edge_work if work.peak_temporary_bytes), default=0)
    core_retained = 0 if native_separator_core_work is None else native_separator_core_work.retained_byte_bound
    compartment_retained = 0 if native_compartment_work is None else native_compartment_work.retained_bytes
    return (max(max(original, polarity_persistent, aggregate_persistent) + core_retained + compartment_retained,
                0 if sequence is None else sequence.persistent_input_bytes)
            +(0 if sequence is None else sequence.retained_bytes)
            +(0 if association is None else association.peak_temporary_bytes)
            +(0 if continuity is None else continuity.peak_temporary_bytes)
            + source_width_chain_retained_bytes
            + (0 if coherent_cross_role is None else coherent_cross_role.retained_byte_bound)
            + (0 if projection_snapshot_work is None else projection_snapshot_work.retained_byte_bound)
            + (0 if native_separator_rail_stage is None else native_separator_rail_stage.retained_byte_bound)
            + (0 if native_source_terminal_work is None else native_source_terminal_work.retained_byte_bound)
            + (0 if contact_material_stage is None else contact_material_stage.retained_bytes)
            + (0 if native_divider_work is None else native_divider_work.retained_bytes)
            + (0 if optical_topology_work is None else optical_topology_work.retained_bytes))


def combined_measurement_peak(coverage, exterior, sequence=None, association=None, continuity=None,
                              source_width_chain_retained_bytes=0, sequence_polarity=None,
                              coherent_cross_role=None, projection_snapshot_work=None,
                              aggregate_edge_work=(), native_separator_core_work=None, contact_material_stage=None,
                              native_separator_rail_stage=None, native_source_terminal_work=None, native_compartment_work=None,
                              native_divider_work=None, optical_topology_work=None):
    late = late_measurement_peak(coverage,exterior,sequence,association,continuity,
                               source_width_chain_retained_bytes,sequence_polarity,coherent_cross_role,
                               projection_snapshot_work,aggregate_edge_work,native_separator_core_work,contact_material_stage,
                               native_separator_rail_stage, native_source_terminal_work, native_compartment_work,
                               native_divider_work, optical_topology_work)
    polarity_peak = (0 if sequence_polarity is None or not sequence_polarity.peak_temporary_bytes else
                     sequence_polarity.persistent_input_bytes + sequence_polarity.peak_temporary_bytes)
    coherent_peak = (0 if coherent_cross_role is None or not coherent_cross_role.peak_temporary_byte_bound
                     else coherent_cross_role.persistent_input_bytes
                          + coherent_cross_role.peak_temporary_byte_bound)
    snapshot_peak = (0 if projection_snapshot_work is None else
                     projection_snapshot_work.plan.prior_source_peak_bytes
                     + (0 if not projection_snapshot_work.peak_retained_byte_bound else
                        projection_snapshot_work.plan.original_phase_memory_bound)
                     + projection_snapshot_work.peak_retained_byte_bound)
    aggregate_peak = max((work.source_peak_temporary_bytes for work in aggregate_edge_work), default=0)
    core_peak = 0 if native_separator_core_work is None else late_measurement_peak(
        coverage, exterior, sequence_polarity=sequence_polarity, aggregate_edge_work=aggregate_edge_work,
        native_separator_core_work=native_separator_core_work) + native_separator_core_work.scratch_byte_bound
    return max(late,0 if sequence is None else sequence.persistent_input_bytes+sequence.peak_temporary_bytes,
               polarity_peak,coherent_peak,snapshot_peak,aggregate_peak,core_peak,
               0 if native_separator_rail_stage is None else native_separator_rail_stage.source_peak_bytes,
               0 if native_source_terminal_work is None else native_source_terminal_work.source_peak_bytes,
               0 if native_compartment_work is None else native_compartment_work.source_peak_bytes,
               0 if contact_material_stage is None else contact_material_stage.source_peak_bytes,
               0 if native_divider_work is None else native_divider_work.source_peak_bytes,
               0 if optical_topology_work is None else optical_topology_work.source_peak_bytes)


@dataclass(frozen=True)
class TemplateMeasurementWorkReceipt:
    """Aggregate query, pixel, and peak-memory evidence for one lane."""

    measurement_query_count: int
    pixel_query_count: int
    completed_query_count: int
    peak_temporary_bytes: int
    coverage_receipts: tuple[PhotoBoundaryCoverageReceipt, ...]
    exterior_work: ExteriorRegionWork | None = None
    coarse_native_association_work: CoarseNativeAssociationWork | None = None
    native_continuity_work: NativeTraceContinuityWork | None = None
    sequence_connection_work: SequenceConnectionWork | None = None
    source_width_chain_retained_bytes: int = 0
    source_width_chain_value_visit_bound: int = 0
    sequence_polarity_work: SequencePolarityWork | None = None
    coherent_cross_role_work: CoherentCrossRoleWork | None = None
    photo_frame_cross_role_value_visit_bound: int = 0
    projection_snapshot_work: ProjectionSnapshotWork | None = None
    aggregate_edge_work: tuple[AggregateEdgeWork, ...] = ()
    native_separator_core_work: NativeSeparatorCoreWork | None = None
    contact_material_stage: NativeContactMaterialStage | None = None
    native_separator_rail_stage: NativeSeparatorRailStage | None = None
    native_source_terminal_work: NativeSourceTerminalWork | None = None
    native_compartment_work: NativeCompartmentWork | None = None
    native_divider_work: NativeCompartmentWork | None = None
    optical_topology_work: NativeCompartmentWork | None = None

    @property
    def late_stage_peak_temporary_bytes(self):
        return late_measurement_peak(self.coverage_receipts,self.exterior_work,self.sequence_connection_work,
            self.coarse_native_association_work,self.native_continuity_work,self.source_width_chain_retained_bytes,
            self.sequence_polarity_work,self.coherent_cross_role_work,self.projection_snapshot_work,
            self.aggregate_edge_work,self.native_separator_core_work,self.contact_material_stage,
            self.native_separator_rail_stage, self.native_source_terminal_work, self.native_compartment_work,
            self.native_divider_work, self.optical_topology_work)

    @property
    def peak_source_value_visit_bound(self) -> int:
        return (aggregate_edge_value_visit_bound(self.aggregate_edge_work)
                + (0 if self.native_separator_core_work is None else self.native_separator_core_work.value_visit_bound)
                + (0 if self.native_separator_rail_stage is None else self.native_separator_rail_stage.value_visit_bound)
                + (0 if self.native_source_terminal_work is None else self.native_source_terminal_work.value_visit_bound)
                + (0 if self.native_compartment_work is None else self.native_compartment_work.value_visit_bound)
                + (0 if self.native_divider_work is None else self.native_divider_work.value_visit_bound)
                + (0 if self.optical_topology_work is None else self.optical_topology_work.value_visit_bound)
                + (0 if self.contact_material_stage is None else self.contact_material_stage.value_visit_bound)
                + sum(item.peak_source_value_visit_bound + item.native_texture_value_visit_bound
                    for item in self.coverage_receipts)
                + (0 if self.coarse_native_association_work is None else
                   self.coarse_native_association_work.value_visit_bound)
                + (0 if self.native_continuity_work is None else self.native_continuity_work.value_visit_bound)
                + (0 if self.sequence_connection_work is None else self.sequence_connection_work.value_visit_bound)
                + self.source_width_chain_value_visit_bound
                + (0 if self.sequence_polarity_work is None else self.sequence_polarity_work.value_visit_bound)
                + (0 if self.coherent_cross_role_work is None else self.coherent_cross_role_work.value_visit_bound)
                + self.photo_frame_cross_role_value_visit_bound
                + (0 if self.projection_snapshot_work is None else
                   self.projection_snapshot_work.charged_value_visit_bound))

    @property
    def peak_source_retained_bytes(self) -> int:
        return (aggregate_edge_retained_byte_bound(self.aggregate_edge_work)
                + (0 if self.native_separator_core_work is None else self.native_separator_core_work.retained_byte_bound)
                + (0 if self.native_separator_rail_stage is None else self.native_separator_rail_stage.retained_byte_bound)
                + (0 if self.native_source_terminal_work is None else self.native_source_terminal_work.retained_byte_bound)
                + (0 if self.native_compartment_work is None else self.native_compartment_work.retained_bytes)
                + (0 if self.native_divider_work is None else self.native_divider_work.retained_bytes)
                + (0 if self.optical_topology_work is None else self.optical_topology_work.retained_bytes)
                + (0 if self.contact_material_stage is None else self.contact_material_stage.retained_bytes)
                + sum(item.retained_bytes for item in self.coverage_receipts)
                + (0 if self.coarse_native_association_work is None else
                   self.coarse_native_association_work.retained_bytes)
                + (0 if self.native_continuity_work is None else self.native_continuity_work.retained_bytes)
                + (0 if self.sequence_connection_work is None else self.sequence_connection_work.retained_bytes)
                + (0 if self.sequence_polarity_work is None else self.sequence_polarity_work.retained_bytes)
                + (0 if self.coherent_cross_role_work is None else self.coherent_cross_role_work.retained_byte_bound)
                + (0 if self.projection_snapshot_work is None else self.projection_snapshot_work.retained_byte_bound))

    def __post_init__(self) -> None:
        if type(self.aggregate_edge_work) is not tuple:
            raise TypeError('aggregate work requires its original ordered source tuple')
        if self.aggregate_edge_work:
            validate_aggregate_edge_work_stages(self.aggregate_edge_work)
        if self.native_separator_core_work is not None and not isinstance(
                self.native_separator_core_work, NativeSeparatorCoreWork):
            raise TypeError("native separator measurement requires its original work reservation")
        if self.contact_material_stage is not None and not isinstance(self.contact_material_stage, NativeContactMaterialStage):
            raise TypeError("native contact material requires its original source work reservation")
        if self.native_separator_rail_stage is not None and not isinstance(self.native_separator_rail_stage,NativeSeparatorRailStage):
            raise TypeError("native separator rails require their original source work reservation")
        if self.native_source_terminal_work is not None and not isinstance(self.native_source_terminal_work, NativeSourceTerminalWork):
            raise TypeError("terminal padding requires its original source work reservation")
        if self.native_compartment_work is not None and not isinstance(self.native_compartment_work, NativeCompartmentWork):
            raise TypeError("native compartments require their original source work reservation")
        if self.optical_topology_work is not None and not isinstance(self.optical_topology_work, NativeCompartmentWork):
            raise TypeError("optical topology requires typed actual source work")
        if self.native_divider_work is not None and not isinstance(self.native_divider_work, NativeCompartmentWork):
            raise TypeError("divider ordinal measurement requires its original source work reserve")
        if self.projection_snapshot_work is not None and not isinstance(self.projection_snapshot_work, ProjectionSnapshotWork):
            raise TypeError('projection snapshots require their original source work receipt')
        if self.coherent_cross_role_work is not None and not isinstance(self.coherent_cross_role_work,CoherentCrossRoleWork):
            raise TypeError('Cross role work requires its complete typed source receipt')
        if type(self.photo_frame_cross_role_value_visit_bound) is not int or self.photo_frame_cross_role_value_visit_bound < 0:
            raise ValueError('Frame Cross role work requires its original source charge')
        if self.sequence_polarity_work is not None and not isinstance(self.sequence_polarity_work,SequencePolarityWork):
            raise TypeError("native polarity work requires its complete typed source receipt")
        if any(type(value) is not int or value < 0 for value in (
                self.source_width_chain_retained_bytes, self.source_width_chain_value_visit_bound)):
            raise ValueError("native chain work must retain nonnegative integer bounds")
        if self.sequence_connection_work is not None and not isinstance(self.sequence_connection_work,SequenceConnectionWork):
            raise TypeError("Sequence connection requires its typed source work")
        if self.native_continuity_work is not None and not isinstance(self.native_continuity_work, NativeTraceContinuityWork):
            raise TypeError("native continuity work must retain its typed source receipt")
        values = (
            self.measurement_query_count,
            self.pixel_query_count,
            self.completed_query_count,
            self.peak_temporary_bytes,
            self.source_width_chain_retained_bytes,
            self.source_width_chain_value_visit_bound,
        )
        if any(not isinstance(value, int) or value < 0 for value in values):
            raise ValueError("measurement work values must be non-negative")
        if self.completed_query_count > self.measurement_query_count:
            raise ValueError("completed measurements exceed registered queries")
        query_ids = tuple(item.query_id for item in self.coverage_receipts)
        if len(set(query_ids)) != len(query_ids):
            raise ValueError("measurement coverage receipts must be unique")
        extra = int(self.exterior_work is not None)
        if self.exterior_work is not None and not isinstance(self.exterior_work, ExteriorRegionWork):
            raise TypeError("exterior measurement work must retain its separate receipt")
        if self.measurement_query_count != len(self.coverage_receipts) + extra:
            raise ValueError("measurement receipt count must cover every query")
        if self.pixel_query_count != (sum(item.pixel_query_count for item in self.coverage_receipts)
                + (self.exterior_work.pixel_query_count if extra else 0)
                + (0 if self.native_continuity_work is None else self.native_continuity_work.pixel_query_count)
                + (0 if self.sequence_connection_work is None else self.sequence_connection_work.pixel_query_count)):
            raise ValueError("measurement pixel receipt does not match coverage")
        if self.completed_query_count != sum(item.complete for item in self.coverage_receipts) + extra:
            raise ValueError("measurement completion receipt does not match coverage")
        association = self.coarse_native_association_work
        if association is not None and not isinstance(association, CoarseNativeAssociationWork):
            raise TypeError("measurement work requires typed native association work")
        if self.peak_temporary_bytes != combined_measurement_peak(self.coverage_receipts,self.exterior_work,
                self.sequence_connection_work,association,self.native_continuity_work,
                self.source_width_chain_retained_bytes,self.sequence_polarity_work,self.coherent_cross_role_work,
                self.projection_snapshot_work,self.aggregate_edge_work,self.native_separator_core_work,self.contact_material_stage,
                self.native_separator_rail_stage,self.native_source_terminal_work,self.native_compartment_work,
                self.native_divider_work, self.optical_topology_work):
            raise ValueError("measurement peak receipt does not match coverage")


@dataclass(frozen=True)
class RegisteredTemplateLane:
    """One lane's registered, candidate-independent measurement ledger."""

    lane: SourceLaneEvidence
    layout: str
    output_slot_count: int
    measurement_slot_count: int
    width_axis: BoundaryAxis
    height_axis: BoundaryAxis
    width_authority_px: FiniteInterval
    height_authority_px: FiniteInterval
    coarse_support: CoarseStripSupport
    anchor_domain: SequenceAnchorDiscoveryDomain
    measurement_sets: tuple[PhotoBoundaryMeasurementSet, ...]
    side_regions: tuple[SideTransitionRegion, ...]
    cross_height_regions: tuple[SideTransitionRegion, ...]
    cross_height_edges: tuple[BoundaryEdgeObservation, ...]
    cross_height_edge_resolutions: tuple[
        AggregateEdgeResolution,
        ...,
    ]
    broad_material_regions: tuple[SideTransitionRegion, ...]
    broad_material_edges: tuple[BoundaryEdgeObservation, ...]
    broad_material_edge_resolutions: tuple[
        AggregateEdgeResolution,
        ...,
    ]
    top_regions: tuple[SideTransitionRegion, ...]
    bottom_regions: tuple[SideTransitionRegion, ...]
    transition_by_id: Mapping[str, SequenceTransitionObservation]
    sequence_profile: BasicAxisProfile
    cross_height_profile: BasicAxisProfile
    broad_material_profile: BasicAxisProfile
    cross_profile: BasicAxisProfile
    sequence_edges: tuple[BoundaryEdgeObservation, ...]
    separator_bands: tuple[SeparatorBandObservation, ...]
    raw_material_bands: tuple[SeparatorBandObservation, ...]
    outer_material_boundaries: tuple[
        OuterMaterialBoundaryObservation,
        ...,
    ]
    top_cross_bindings: tuple[CrossRoleBinding, ...]
    bottom_cross_bindings: tuple[CrossRoleBinding, ...]
    raw_cross_observations: tuple[PhotoBoundaryObservation, ...]
    cross_boundary_family_resolutions: tuple[
        CrossBoundaryFamilyResolution,
        ...,
    ]
    measurement_work: TemplateMeasurementWorkReceipt
    measurement_plan: TemplateMeasurementPlan
    exterior_region_measurement: ExteriorRegionMeasurement
    coarse_native_associations: tuple[CoarseNativeLineAssociation, ...] = field(default=(), kw_only=True)
    native_continuity: NativeTraceContinuityEvidence | None = field(default=None, kw_only=True)
    sequence_connections: SequenceConnectionEvidence | None = field(default=None, kw_only=True)
    sequence_polarity_views: SequencePolarityProof | None = field(default=None, kw_only=True)
    native_aperture_compartments: NativeApertureCompartmentEvidence | None = field(default=None, kw_only=True)
    native_optical_ordinals: OpticalApertureOrdinalRead | None = field(default=None, kw_only=True)
    native_single_aperture: SingleApertureEvidence | None = field(default=None, kw_only=True)
    guarded_raster_ordinals: GuardedRasterOrdinalEvidence | None = field(default=None, kw_only=True)
    native_leading_role_stage: NativeLeadingRoleStage | None = field(default=None, kw_only=True)
    native_separator_face_stage: SeparatorFaceExtensionStage | None = field(default=None, kw_only=True)
    native_stock_partition: NativeStockPartition | None = field(default=None, kw_only=True)
    native_divider_ordinals: DividerOrdinalMeasurement | None = field(default=None, kw_only=True)
    optical_stock_topology: NativeOpticalCompartmentProtection | None = field(default=None, kw_only=True)
    native_terminal_stock_faces: NativeTerminalStockFaces | None = field(default=None, kw_only=True)
    native_contact_separator_reads: tuple[NativeContactSeparatorRead, ...] = field(default=(), kw_only=True)

    def __post_init__(self) -> None:
        if not isinstance(self.measurement_plan, TemplateMeasurementPlan):
            raise TypeError("registered template lane requires a compiled plan")
        validate_aggregate_edge_work_stages(self.measurement_work.aggregate_edge_work)
        aggregate_work = self.measurement_work.aggregate_edge_work
        if (aggregate_work[0].aggregate_edge_count != len(self.cross_height_edges)
                or aggregate_work[1].aggregate_edge_count != len(self.broad_material_edges)
                or aggregate_work[1].existing_edge_count != aggregate_work[0].existing_edge_count
                    + sum(r.kind == AggregateEdgeResolutionKind.STANDALONE_EDGE
                          for r in self.cross_height_edge_resolutions)):
            raise ValueError('registered aggregate work changed its complete original source counts')
        if ((self.sequence_polarity_views is None) != (self.measurement_work.sequence_polarity_work is None)
                or self.sequence_polarity_views is not None and (
                    not isinstance(self.sequence_polarity_views,SequencePolarityProof)
                    or self.sequence_polarity_views.work != self.measurement_work.sequence_polarity_work)):
            raise ValueError("registered native polarity evidence lost its complete source work")
        if self.sequence_polarity_views is None and any(edge.raw_evidence_group_id is not None for edge in self.sequence_edges):
            raise ValueError("native raw correlation cannot outlive its registered source proof")
        if self.sequence_polarity_views is not None:
            self.sequence_polarity_views.validate_native_observations(
                self.sequence_edges, self.cross_height_edge_resolutions,
            )
            native = (self.sequence_polarity_views.coherent_role_projection
                if self.sequence_polarity_views.coherent_role_projection is not None
                else self.sequence_polarity_views.baseline_observations)
            if aggregate_work[0].existing_edge_count != len(native):
                raise ValueError('aggregate resolution borrowed another original native edge ledger')
            source = self.sequence_polarity_views.source
            baseline = None if source is None else source.normalization_baseline
            if baseline is not None and any(work.registered_trace_count != len(baseline.query.trace_positions_px)
                                            for work in aggregate_work):
                raise ValueError('aggregate work changed its complete original registered lattice')
            polarity = self.measurement_work.sequence_polarity_work
            original_pixels = (sum(c.pixel_query_count for c in self.measurement_work.coverage_receipts)
                + (0 if self.measurement_work.exterior_work is None
                   else self.measurement_work.exterior_work.pixel_query_count))
            remaining = max(0, self.measurement_plan.pixel_bounds.max_pixel_queries - original_pixels
                - sum(c.value_visit_bound for c in self.measurement_work.coverage_receipts)
                - polarity.value_visit_bound)
            persistent = polarity.persistent_input_bytes + polarity.retained_bytes
            for stage_work in aggregate_work:
                if stage_work.aggregate_edge_count and (
                        stage_work.maximum_value_visits != remaining
                        or stage_work.maximum_temporary_bytes != self.measurement_plan.pixel_bounds.max_peak_temporary_bytes
                        or stage_work.persistent_input_bytes != persistent):
                    raise ValueError('aggregate work borrowed another source prefix or resource allowance')
                remaining = max(0, remaining - stage_work.value_visit_bound)
                persistent += stage_work.retained_byte_bound
            native_work = self.measurement_work.native_compartment_work
            if native_work is not None:
                core = self.measurement_work.native_separator_core_work
                if (native_work.available_value_visits != max(0, remaining - (0 if core is None else core.value_visit_bound))
                        or native_work.persistent_input_bytes != max(persistent,
                            max(item.peak_temporary_bytes for item in self.measurement_work.coverage_receipts))
                            + (0 if core is None else core.retained_byte_bound)
                        or native_work.maximum_temporary_bytes != self.measurement_plan.pixel_bounds.max_peak_temporary_bytes
                        or native_work.lane_id != self.lane.domain.lane_id):
                    raise ValueError("native aperture work changed its original source reserve")
        native_work = self.measurement_work.native_compartment_work
        divider_work = self.measurement_work.native_divider_work
        optical_work = self.measurement_work.optical_topology_work
        measured = self.optical_stock_topology
        bounds = self.measurement_plan.pixel_bounds
        if ((measured is not None) != (optical_work is not None and optical_work.retained_bytes > 0)
                or optical_work is not None and (optical_work.lane_id != self.lane.domain.lane_id
                    or optical_work.maximum_temporary_bytes != bounds.max_peak_temporary_bytes
                    or optical_work.available_value_visits > bounds.max_pixel_queries)
                or measured is not None and (not isinstance(measured, NativeOpticalCompartmentProtection)
                    or measured.topology is None or measured.source_id != optical_work.source_id
                    or measured.lane_id != optical_work.lane_id or self.native_stock_partition is not None
                    or measured.exterior.plan.width_axis != self.width_axis
                    or len(measured.photo_intervals) != self.output_slot_count)):
            raise ValueError("optical stock topology changed its original source, compartment count or work")
        divider = self.native_divider_ordinals
        if (bool(divider is not None) != (divider_work is not None and divider_work.retained_bytes > 0)
                or divider_work is not None and (
                    divider_work.lane_id != self.lane.domain.lane_id
                    or divider_work.maximum_temporary_bytes != self.measurement_plan.pixel_bounds.max_peak_temporary_bytes
                    or divider_work.available_value_visits > self.measurement_plan.pixel_bounds.max_pixel_queries)
                or divider is not None and (
                    not isinstance(divider, DividerOrdinalMeasurement)
                    or (divider.source_id, divider.lane_id) != (divider_work.source_id, divider_work.lane_id)
                    or self.sequence_polarity_views is None or self.sequence_polarity_views.source is None
                    or self.sequence_polarity_views.source.normalization_baseline is None
                    or divider.query_id != self.sequence_polarity_views.source.normalization_baseline.query.query_id
                    or divider.width_axis != self.width_axis
                    or len(divider.partition.compartments) != self.output_slot_count)):
            raise ValueError("native divider evidence lost its original source, ordinals or work")
        compartments = self.native_aperture_compartments
        guarded = self.guarded_raster_ordinals
        front = self.native_leading_role_stage
        extension = self.native_separator_face_stage
        terminal_stock_faces = self.native_terminal_stock_faces
        optical = self.native_optical_ordinals
        single_aperture = self.native_single_aperture
        sources = sum(item is not None for item in (
            compartments, guarded, front, extension, terminal_stock_faces, optical, single_aperture))
        if ((bool(sources) != (native_work is not None and native_work.retained_bytes > 0))
                or sources > 1
                or front is not None and (not isinstance(front, NativeLeadingRoleStage)
                    or front.source_id != native_work.source_id or front.lane_id != self.lane.domain.lane_id)
                or extension is not None and (not isinstance(extension, SeparatorFaceExtensionStage)
                    or extension.source_id != native_work.source_id)
                or terminal_stock_faces is not None and not isinstance(terminal_stock_faces, NativeTerminalStockFaces)
                or single_aperture is not None and (not isinstance(single_aperture, SingleApertureEvidence)
                    or single_aperture.plan.terminal.source_id != native_work.source_id
                    or single_aperture.plan.terminal.lane_id != native_work.lane_id
                    or single_aperture.plan.terminal.width_axis != self.width_axis or self.output_slot_count != 1)
                or any(not isinstance(read, NativeContactSeparatorRead)
                       or terminal_stock_faces is None or read.plan.source_id != native_work.source_id
                       or read.plan.lane_id != self.lane.domain.lane_id or read.plan.width_axis != self.width_axis
                       for read in self.native_contact_separator_reads)
                or guarded is not None and (not isinstance(guarded, GuardedRasterOrdinalEvidence)
                    or guarded.source_id != native_work.source_id or guarded.lane_id != self.lane.domain.lane_id
                    or guarded.width_axis != self.width_axis or len(guarded.partition.compartments) != self.output_slot_count)
                or native_work is not None and self.sequence_polarity_views is None
                or optical is not None and (not isinstance(optical, OpticalApertureOrdinalRead)
                    or optical.work.source_id != native_work.source_id or optical.work.lane_id != native_work.lane_id
                    or optical.work.steps != native_work.steps[:len(optical.work.steps)]
                    or optical.width_axis != self.width_axis or len(optical.partition.compartments) != self.output_slot_count
                    or optical.output_protection is None or optical.film_registration is None)
                or compartments is not None and (compartments.source_id != native_work.source_id
                    or compartments.lane_id != self.lane.domain.lane_id or compartments.width_axis != self.width_axis
                    or len(compartments.compartments) != self.output_slot_count)):
            raise ValueError("native aperture evidence lost its original source, ordinals or work")
        terminal_edges = tuple(edge for edge in self.sequence_edges if edge.native_terminal_interface_id is not None)
        if terminal_edges != (*(() if optical is None else tuple(edge for _,edge in optical.interface_photo_edges)),
                               *(() if single_aperture is None else single_aperture.role_edges)):
            raise ValueError("native terminal edge lost its original photo-facing proof")
        supported = certified_separator_face_extensions(extension, self.native_stock_partition)
        saved = tuple(face for band in self.separator_bands for face in band.native_face_extensions)
        if supported != saved:
            raise ValueError("separator faces changed their original measurement attachments")
        stock = self.native_stock_partition
        if (stock is None) != (extension is None) or stock is not None and (
                not supported or stock.lane_id != self.lane.domain.lane_id
                or stock.width_axis != self.width_axis or len(stock.partition.compartments) != self.output_slot_count):
            raise ValueError("native stock partition differs from its measured source")
        if ((self.sequence_connections is None) != (self.measurement_work.sequence_connection_work is None)
                or self.sequence_connections is not None and self.sequence_connections.work != self.measurement_work.sequence_connection_work):
            raise ValueError("registered Sequence connection lost its complete work")
        constraints = {} if self.sequence_connections is None else {a.observation_id:a.constraint
            for a in self.sequence_connections.assessments if a.constraint is not None}
        if any(p.sequence_connection_constraint != constraints.get(p.observation_id) for p in self.sequence_edges):
            raise ValueError("registered Sequence edge changed its independent connection")
        if ((self.native_continuity is None) != (self.measurement_work.native_continuity_work is None)
                or self.native_continuity is not None and (
                not isinstance(self.native_continuity, NativeTraceContinuityEvidence)
                or self.measurement_work.native_continuity_work != self.native_continuity.work)):
            raise ValueError("registered lane lost its independent continuity work")
        if not isinstance(self.lane, SourceLaneEvidence):
            raise TypeError("registered template lane requires source authority")
        if (
            not isinstance(self.coarse_support, CoarseStripSupport)
            or self.coarse_support.lane_id != self.lane.domain.lane_id
        ):
            raise TypeError("registered template lane requires lane-local coarse support")
        if self.layout not in {"horizontal", "vertical"}:
            raise ValueError("registered template lane layout is invalid")
        if (
            not isinstance(self.exterior_region_measurement, ExteriorRegionMeasurement)
            or self.exterior_region_measurement.query != self.measurement_plan.exterior_region_query
            or self.exterior_region_measurement.availability != ExteriorRegionAvailability.NOT_REQUESTED
            or self.measurement_work.exterior_work is not None
        ):
            raise ValueError("registered lane must retain its unrequested exterior query without work")
        if self.output_slot_count <= 0 or self.measurement_slot_count < self.output_slot_count:
            raise ValueError("template lane slot counts are inconsistent")
        if self.width_axis == self.height_axis:
            raise ValueError("template lane axes must be distinct")
        if not isinstance(self.width_authority_px, FiniteInterval) or not isinstance(
            self.height_authority_px, FiniteInterval
        ):
            raise TypeError("template lane authority must use finite intervals")
        lane_id = self.lane.domain.lane_id
        if (
            self.measurement_plan.lane_id != lane_id
            or self.measurement_plan.layout != self.layout
            or self.measurement_plan.count != self.output_slot_count
            or self.measurement_plan.full_count != self.measurement_slot_count
        ):
            raise ValueError("compiled plan disagrees with lane authority")
        if self.anchor_domain.lane_id != lane_id:
            raise ValueError("anchor domain belongs to another lane")
        queries = tuple(item.query for item in self.measurement_sets)
        if (
            len(queries) < 2
            or queries[0].purpose != QueryPurpose.COARSE_STRIP_LONG
            or queries[1].purpose != QueryPurpose.COARSE_STRIP_SHORT
        ):
            raise ValueError("measurement ledger must begin with both coarse axes")
        query_ids = tuple(item.query_id for item in queries)
        if len(set(query_ids)) != len(query_ids) or any(
            item.lane_id != lane_id for item in queries
        ):
            raise ValueError("measurement queries must be unique and lane-local")
        if tuple(item.registration_index for item in queries) != tuple(
            range(len(queries))
        ):
            raise ValueError("measurement queries must retain global registration order")
        baseline_groups = registered_baseline_query_groups(queries)
        if {baseline.purpose for baseline, _windows in baseline_groups} != {
            QueryPurpose.CROSS_BASELINE, QueryPurpose.SEQUENCE_BASELINE,
        }:
            raise ValueError("registered lane requires both normalization baselines")
        for baseline, windows in baseline_groups:
            if baseline.purpose == QueryPurpose.CROSS_BASELINE and (
                tuple(window.purpose for window in windows) != (
                    QueryPurpose.TOP_CORRIDOR, QueryPurpose.BOTTOM_CORRIDOR,
                )
                or baseline.boundary_axis != self.height_axis
                or baseline.search_intervals_px != (
                    self.measurement_plan.projected_queries.cross_baseline_interval_px,
                ) * len(baseline.trace_positions_px)
            ):
                raise ValueError("cross baseline differs from compiled lane authority")
        if any(
            item.transitions or item.cross_height_transitions or item.broad_material_transitions
            for item in self.measurement_sets
            if item.query.purpose in {QueryPurpose.CROSS_BASELINE, QueryPurpose.SEQUENCE_BASELINE}
        ):
            raise ValueError("normalization baseline cannot register boundary evidence")
        coarse_coverage = tuple(
            item.coverage for item in self.measurement_sets[:2]
        )
        if (
            self.coarse_support.receipt.registered_query_count != 2
            or self.coarse_support.receipt.trace_position_count
            != sum(item.registered_trace_count for item in coarse_coverage)
            or self.coarse_support.receipt.coordinate_sample_count
            != sum(item.registered_coordinate_count for item in coarse_coverage)
            or self.coarse_support.receipt.pixel_query_count
            != sum(item.pixel_query_count for item in coarse_coverage)
            or self.coarse_support.receipt.peak_temporary_bytes
            != max(item.peak_temporary_bytes for item in coarse_coverage)
        ):
            raise ValueError("coarse support receipt disagrees with measurement ledger")
        receipt_ids = tuple(item.query_id for item in self.measurement_work.coverage_receipts)
        if receipt_ids != query_ids:
            raise ValueError("measurement receipts must cover registered queries once")
        transition_ids = tuple(self.transition_by_id)
        registered_transition_ids = {
            str(transition.transition_id)
            for measurement_set in self.measurement_sets
            for transition in (
                *measurement_set.transitions,
                *measurement_set.cross_height_transitions,
                *measurement_set.broad_material_transitions,
            )
        }
        if len(set(transition_ids)) != len(transition_ids) or any(
            str(item.transition_id) != key
            for key, item in self.transition_by_id.items()
        ) or set(transition_ids) != registered_transition_ids:
            raise ValueError("transition ledger keys must match transition identities")
        direct_transition_ids = {
            item.transition_id
            for measurement_set in self.measurement_sets
            for item in measurement_set.transitions
        }
        cross_height_transition_ids = {
            item.transition_id
            for measurement_set in self.measurement_sets
            for item in measurement_set.cross_height_transitions
        }
        broad_material_transition_ids = {
            item.transition_id
            for measurement_set in self.measurement_sets
            for item in measurement_set.broad_material_transitions
        }
        query_by_id = {query.query_id: query for query in queries}
        broad_paths = tuple(path for measurement in self.measurement_sets
                            if measurement.broad_material_association is not None
                            for path in measurement.broad_material_association.paths)
        broad_sources = tuple(frozenset(region.transition_ids) for region in self.broad_material_regions)
        if any(not any(source == path for path in map(frozenset, broad_paths)) for source in broad_sources):
            raise ValueError("broad material region leaves its complete association")
        for edge in self.broad_material_edges:
            validate_broad_material_edge_provenance(edge, self.transition_by_id, query_by_id)
            if not broad_family_sources_supported(edge.transition_ids, broad_paths, broad_sources):
                raise ValueError("broad material family lost its complete source regions")
        if any(
            not set(item.transition_ids).issubset(direct_transition_ids)
            for item in self.side_regions
        ) or any(
            not set(item.transition_ids).issubset(cross_height_transition_ids)
            for item in self.cross_height_regions
        ) or any(
            not set(item.transition_ids).issubset(
                broad_material_transition_ids
            )
            for item in self.broad_material_regions
        ):
            raise ValueError("tracked transition regions cross evidence sources")
        aggregate_regions = (
            *self.cross_height_regions,
            *self.broad_material_regions,
        )
        if len({item.region_id for item in aggregate_regions}) != len(
            aggregate_regions
        ):
            raise ValueError("aggregate regions must be registered once")
        edge_ids = {item.observation_id for item in self.sequence_edges}
        aggregate_families = (
            (
                BoundaryEdgeMeasurementBasis.CROSS_HEIGHT_AGGREGATE,
                SeparatorBandMeasurementBasis.CROSS_HEIGHT_AGGREGATE,
                self.cross_height_edges,
                self.cross_height_edge_resolutions,
            ),
            (
                BoundaryEdgeMeasurementBasis.BROAD_MATERIAL_TRACE,
                SeparatorBandMeasurementBasis.BROAD_MATERIAL_TRACE,
                self.broad_material_edges,
                self.broad_material_edge_resolutions,
            ),
        )
        all_resolutions = tuple(
            resolution
            for _edge_basis, _band_basis, _edges, resolutions
            in aggregate_families
            for resolution in resolutions
        )
        resolution_by_id = {
            item.support_observation_id: item for item in all_resolutions
        }
        if len(resolution_by_id) != len(all_resolutions):
            raise ValueError("aggregate supports must be resolved once")
        for stage, (edge_basis, _band_basis, raw_edges, resolutions) in enumerate(aggregate_families):
            resolution_ids = {
                item.support_observation_id for item in resolutions
            }
            raw_ids = {item.observation_id for item in raw_edges}
            if (aggregate_work[stage].qualification_complete and resolution_ids != raw_ids
                    or not aggregate_work[stage].qualification_complete and resolutions):
                raise ValueError(
                    "aggregate edges and resolutions must share identity"
                )
            if any(item.measurement_basis != edge_basis for item in raw_edges):
                raise ValueError(
                    "aggregate edge ledger changed measurement basis"
                )
            for resolution in resolutions:
                final_id = resolution.final_edge_observation_id
                if final_id is None:
                    continue
                if (
                    resolution.kind
                    == AggregateEdgeResolutionKind.STANDALONE_EDGE
                ):
                    if (
                        final_id != resolution.support_observation_id
                        or final_id not in raw_ids
                    ):
                        raise ValueError(
                            "standalone aggregate resolution changed identity"
                        )
                elif (
                    resolution.kind
                    == AggregateEdgeResolutionKind.BOUND_DIRECT_EDGE
                    and final_id not in edge_ids
                ):
                    raise ValueError(
                        "bound aggregate resolution leaves the edge ledger: "
                        f"support={resolution.support_observation_id}; "
                        f"final={final_id}; basis={edge_basis.value}"
                    )
        aggregate_separator_edge_ids = {
            identity
            for band in self.separator_bands
            if (
                band.measurement_basis
                in {
                    SeparatorBandMeasurementBasis.CROSS_HEIGHT_AGGREGATE,
                    SeparatorBandMeasurementBasis.BROAD_MATERIAL_TRACE,
                }
                and band.evidence_state == BoundaryEvidenceState.SUPPORT
            )
            for identity in (
                band.left_edge_observation_id,
                band.right_edge_observation_id,
            )
        }
        outer_material_edge_ids = {
            identity
            for observation in self.outer_material_boundaries
            for identity in (
                observation.boundary_edge_observation_id,
                observation.exterior_edge_observation_id,
            )
        }
        for edge_basis, _band_basis, _raw_edges, _resolutions in aggregate_families:
            for edge in self.sequence_edges:
                if edge.measurement_basis != edge_basis:
                    continue
                resolution = resolution_by_id.get(edge.observation_id)
                if (
                    resolution is None
                    or resolution.kind
                    != AggregateEdgeResolutionKind.STANDALONE_EDGE
                    or resolution.final_edge_observation_id
                    != edge.observation_id
                    or edge.observation_id
                    not in aggregate_separator_edge_ids.union(
                        outer_material_edge_ids
                    )
                ):
                    raise ValueError(
                        "standalone aggregate edge lacks material authority"
                    )
        material_aggregates = {edge.observation_id: edge for edge in self.broad_material_edges}
        if aggregate_work[1].native_broad_bound_edge_count != sum(
                bool(edge.native_broad_supports) for edge in self.sequence_edges):
            raise ValueError("native broad qualification changed its complete count")
        for edge in self.sequence_edges:
            if (
                edge.measurement_basis
                == BoundaryEdgeMeasurementBasis.DIRECT_WITH_AGGREGATE
            ):
                resolution = resolution_by_id.get(edge.aggregate_support_id)
                if (
                    resolution is None
                    or resolution.kind
                    != AggregateEdgeResolutionKind.BOUND_DIRECT_EDGE
                    or resolution.final_edge_observation_id
                    != edge.observation_id
                ):
                    raise ValueError(
                        "bound aggregate support leaves its direct edge"
                    )
                supports = edge.native_broad_supports
                if (edge.aggregate_support_id in material_aggregates) != bool(supports):
                    raise ValueError("bound material support lost its original parent type")
                for support in supports:
                    parent_id = support.support_observation_id
                    material = material_aggregates.get(parent_id)
                    parent_resolution = resolution_by_id.get(parent_id)
                    if (material is None or parent_resolution is None
                            or parent_resolution.final_edge_observation_id != edge.observation_id
                            or parent_resolution.kind != (AggregateEdgeResolutionKind.BOUND_DIRECT_EDGE
                                if parent_id == edge.aggregate_support_id
                                else AggregateEdgeResolutionKind.MATCHED_EXISTING_EDGE)
                            or support.full_position_interval_px != material.full_position_interval_px
                            or support.full_direction_interval_degrees != material.full_direction_interval_degrees
                            or not {identity for _sharp, identity in support.paired_transition_ids}
                                   .issubset(material.transition_ids)):
                        raise ValueError("bound material support changed its own positions or parents")
        if (any(profile.axis_name != "sequence" for profile in (
                self.sequence_profile, self.cross_height_profile, self.broad_material_profile))
                or self.cross_profile.axis_name != "cross"):
            raise ValueError("template profiles must retain sequence and cross axes")
        if len({item.observation_id for item in self.sequence_edges}) != len(self.sequence_edges):
            raise ValueError("sequence edges must be registered once")
        if len({item.observation_id for item in self.separator_bands}) != len(self.separator_bands):
            raise ValueError("separator bands must be registered once")
        if len(
            {
                item.observation_id
                for item in self.outer_material_boundaries
            }
        ) != len(self.outer_material_boundaries):
            raise ValueError(
                "outer material boundaries must be registered once"
            )
        if any(
            band.left_edge_observation_id not in edge_ids
            or band.right_edge_observation_id not in edge_ids
            for band in self.separator_bands
        ):
            raise ValueError("separator bands must stay inside the placement edge ledger")
        if not outer_material_edge_ids.issubset(edge_ids):
            raise ValueError(
                "outer material boundaries must stay inside the placement edge ledger"
            )
        from .outer_material import validate_material_band_sources
        core_work = self.measurement_work.native_separator_core_work
        validate_material_band_sources(self.raw_material_bands, self.sequence_edges,
            self.cross_height_edges, self.broad_material_edges,
            (*self.cross_height_edge_resolutions, *self.broad_material_edge_resolutions),
            self.outer_material_boundaries, transition_by_id=self.transition_by_id,
            profiles={SeparatorBandMeasurementBasis.DIRECT_TRACE: self.sequence_profile,
                      SeparatorBandMeasurementBasis.CROSS_HEIGHT_AGGREGATE: self.cross_height_profile,
                      SeparatorBandMeasurementBasis.BROAD_MATERIAL_TRACE: self.broad_material_profile},
            registered_region_transition_ids={basis: tuple(region.transition_ids for region in regions)
                for basis, regions in (
                    (SeparatorBandMeasurementBasis.DIRECT_TRACE, self.side_regions),
                    (SeparatorBandMeasurementBasis.CROSS_HEIGHT_AGGREGATE, self.cross_height_regions),
                    (SeparatorBandMeasurementBasis.BROAD_MATERIAL_TRACE, self.broad_material_regions))},
            source_axis_length=None if core_work is None or core_work.broad is None else core_work.axis_length)
        if any(
            binding.role.value != expected
            for bindings, expected in (
                (self.top_cross_bindings, "top"),
                (self.bottom_cross_bindings, "bottom"),
            )
            for binding in bindings
        ):
            raise ValueError("cross bindings must retain their registered role")
        binding_ids = tuple(
            item.observation_id
            for item in (*self.top_cross_bindings, *self.bottom_cross_bindings)
        )
        if len(set(binding_ids)) != len(binding_ids):
            raise ValueError("cross bindings must be registered once")
        if len({item.observation_id for item in self.raw_cross_observations}) != len(
            self.raw_cross_observations
        ):
            raise ValueError("cross observations must be registered once")
        validate_cross_line_provenance(
            self.raw_cross_observations, (*self.top_cross_bindings, *self.bottom_cross_bindings),
        )
        family_ids = tuple(
            item.family_id for item in self.cross_boundary_family_resolutions
        )
        if len(set(family_ids)) != len(family_ids):
            raise ValueError("cross boundary families must be registered once")
        validate_cross_family_provenance(
            self.cross_boundary_family_resolutions,
            {item.observation_id: (item.role, item.transition_ids)
             for item in self.raw_cross_observations},
            {item.observation_id: item.conditional_family_ids
             for item in (*self.top_cross_bindings, *self.bottom_cross_bindings)},
        )
        enclosing = self.coarse_support.enclosing_support
        coarse_ids = (
            set()
            if enclosing is None
            else {
                enclosing.minimum_track.observation_id,
                enclosing.maximum_track.observation_id,
            }
        )
        bound_ids = set(binding_ids)
        uses_enclosing = bool(bound_ids.intersection(coarse_ids))
        if uses_enclosing and not coarse_ids.issubset(bound_ids):
            raise ValueError("coarse enclosing pair must be registered together")
        if uses_enclosing:
            assert enclosing is not None
            coarse_tracks = {
                track.observation_id: track
                for track in (enclosing.minimum_track, enclosing.maximum_track)
            }
            if any(
                any(getattr(binding, field) != getattr(coarse_tracks[binding.observation_id], source_field)
                    for field, source_field in (
                        ("coordinate_interval_px", "full_position_interval_px"),
                        ("full_interval_px", "full_position_interval_px"),
                        ("fit_interval_px", "fit_position_interval_px"),
                        *((field, field) for field in (
                            "canonical_direction_degrees", "fit_direction_interval_degrees",
                            "full_direction_interval_degrees", "observed_direction_interval_degrees",
                            "trace_coordinates_px", "trace_position_intervals_px", "fit_residual_px",
                            "independent_support_region_count", "source_spanning_continuous")),
                    ))
                for binding in (*self.top_cross_bindings, *self.bottom_cross_bindings)
                if binding.observation_id in coarse_tracks
            ):
                raise ValueError("coarse binding changed its measured support")
        associations = {item.coarse_track.observation_id: item for item in self.coarse_native_associations}
        if (len(associations) != len(self.coarse_native_associations)
                or any(item.coarse_track not in (() if enclosing is None else
                           (enclosing.minimum_track, enclosing.maximum_track))
                       for item in self.coarse_native_associations)
                or any(binding.coarse_native_constraint != (
                    associations[binding.observation_id].constraint if binding.observation_id in associations else None)
                       for binding in (*self.top_cross_bindings, *self.bottom_cross_bindings))):
            raise ValueError("Cross binding lost its independent coarse/native association")
        native_bindings = tuple(item for item in (*self.top_cross_bindings, *self.bottom_cross_bindings)
                                if item.coarse_side_fact is not None)
        from .template_coarse_sides import coarse_enclosing_binding
        for binding in native_bindings:
            if (binding.coarse_side_fact not in self.coarse_support.enclosing_side_facts
                    or binding.enclosing_pair_id is not None
                    or binding != coarse_enclosing_binding(binding.coarse_side_track, binding.role,
                                                           side_fact=binding.coarse_side_fact)):
                raise ValueError("registered coarse side changed its original path or track")
        if bound_ids != {
            item.observation_id for item in self.raw_cross_observations
        }.union(coarse_ids if uses_enclosing else set(), {item.observation_id for item in native_bindings}):
            raise ValueError("cross bindings and observations must share identity")
        observation_ids = {
            item.observation_id for item in self.raw_cross_observations
        }
        if any(
            not set(item.final_observation_ids).issubset(observation_ids)
            for item in self.cross_boundary_family_resolutions
        ):
            raise ValueError("cross family result leaves registered observations")
        object.__setattr__(self, "transition_by_id", MappingProxyType(dict(self.transition_by_id)))


@dataclass(frozen=True)
class PreparedTemplateLane(RegisteredTemplateLane):
    """A registered lane paired with one fixed template and its fit ledgers."""

    template_spec: TemplateSpec
    source_scan_geometry: SourceScanGeometry
    source_frame_width_authority: SourceFrameWidthAuthority
    phase_input: TemplatePhaseInput
    cross_input: TemplateCrossInput
    phase_competition: PhaseFitResult
    cross_competition: CrossFitCompetition
    cross_registration_work: CrossRegistrationWorkReceipt
    evidence_use_ledger: tuple[EvidenceUseFact, ...] = ()
    base_cross_registration: RegisteredCrossEvidence | None = None
    complete_height_calibration: CompleteCrossHeightCalibration | None = None
    photo_frame_registration_stage: PhotoFrameCrossRegistrationStage | None = None
    initial_cross_source_input: InitialCrossSourceInput | None = None
    initial_cross_source_input_work_bound: int = 0
    phase_projection_snapshots: PhaseProjectionSnapshotPortfolio | None = None

    def __post_init__(self) -> None:
        super().__post_init__()
        front = self.native_leading_role_stage
        expected_front_roles = () if front is None else front.interior_start_boundaries
        domain = self.phase_input.source_domain
        divider = self.native_divider_ordinals
        from .native_cross_stock import stock_cross_traces
        from .native_scan_rail_height import global_scan_rail_witness
        if self.cross_input.scan_rail_witness != global_scan_rail_witness(
                divider, self.phase_competition.status == PhaseFitStatus.RESOLVED):
            raise ValueError('prepared Cross changed its original scanner contacts')
        if self.cross_input.stock_cross_traces != stock_cross_traces(divider):
            raise ValueError('prepared Cross changed its original connected stock traces')
        if (None if domain is None else domain.native_ordinal_roles) != (None if divider is None else divider.roles):
            raise ValueError("prepared phase changed its measured divider ordinals")
        if (() if domain is None else domain.interior_start_boundaries) != expected_front_roles:
            raise ValueError('prepared phase changed its original leading role counterevidence')
        if front is not None and (not front.rejected_separator_band_ids.issubset(
                band.observation_id for band in self.raw_material_bands)
                or front.rejected_separator_band_ids.intersection(band.observation_id for band in self.separator_bands)):
            raise ValueError("prepared phase reused a physically refuted separator band")
        expected_stock = (*terminal_stock_output_protections(self.native_terminal_stock_faces, self.phase_input.observations),
            *paired_terminal_stock_protections(self.native_optical_ordinals, self.phase_input.template.direction),
            *(() if self.native_single_aperture is None else (self.native_single_aperture.protection,)))
        if (() if domain is None else domain.terminal_stock_protections) != expected_stock:
            raise ValueError("prepared phase changed its original terminal stock protection")
        aperture_roles = (() if self.native_single_aperture is None
                          else tuple(edge.observation_id for edge in self.native_single_aperture.role_edges))
        if (() if domain is None else domain.complete_aperture_roles) != aperture_roles:
            raise ValueError("prepared phase changed its original complete aperture roles")
        refutations = {read.refutation.contact_id: read.refutation for read in self.native_contact_separator_reads
                       if read.refutation is not None}
        if any(item.separator_refutation != refutations.get(item.observation_id)
               for item in self.phase_input.contact_edge_observations):
            raise ValueError("prepared phase changed its measured positive separator refutations")
        snapshots = self.phase_projection_snapshots
        if ((None if snapshots is None else snapshots.work) != self.measurement_work.projection_snapshot_work
                or snapshots is not None and not isinstance(snapshots, PhaseProjectionSnapshotPortfolio)):
            raise ValueError('prepared phase lost its paid numeric snapshot portfolio')
        if snapshots is not None:
            scopes = {scope.scope_id: scope for scope in self.phase_competition.competition_scopes}
            for snapshot in snapshots.snapshots:
                scope = scopes.get(snapshot.scope_id)
                if scope is None or snapshot.record_ordinal >= len(scope.members):
                    raise ValueError('projection snapshot leaves the complete producer ledger')
                snapshot.validate_member(scope.members[snapshot.record_ordinal])
        capture = self.initial_cross_source_input
        if (type(self.initial_cross_source_input_work_bound) is not int
                or not 0 <= self.initial_cross_source_input_work_bound
                    <= self.measurement_plan.work_bounds.primary_output_qualification_work_units):
            raise ValueError('initial Cross source input lost its original work reserve')
        if capture is not None and (
                not isinstance(capture, InitialCrossSourceInput)
                or capture.work_bound != self.initial_cross_source_input_work_bound
                or capture.source_geometry.frame_spec != self.source_scan_geometry.frame_spec
                or capture.source_geometry.scale_authority != self.source_scan_geometry.scale_authority
                or capture.source_geometry.width_state != self.source_scan_geometry.width_state
                or self.cross_input.fixed_height_px != capture.source_geometry.height_state.extent_projection_px()
                or self.cross_input.canonical_fixed_height_px != capture.source_geometry.height_state.extent_projection_px().center):
            raise ValueError('prepared Cross input borrowed a selected H or another source W')
        frame_role_visits = (0 if self.photo_frame_registration_stage is None else
                            self.photo_frame_registration_stage.work.source_value_visit_bound)
        if self.measurement_work.photo_frame_cross_role_value_visit_bound != frame_role_visits:
            raise ValueError('prepared Frame Cross lost its original source role charge')
        if self.photo_frame_registration_stage is not None:
            validate_photo_frame_registration_parent(self, self.photo_frame_registration_stage)
        if self.base_cross_registration is not None and not isinstance(
            self.base_cross_registration, RegisteredCrossEvidence,
        ):
            raise TypeError("prepared lane requires candidate-independent base Cross registration")
        if self.base_cross_registration is not None and self.base_cross_registration.anchor_competitions:
            raise ValueError('source-wide Cross cannot borrow photo-scoped alternative anchors')
        if (self.base_cross_registration is not None
                and self.base_cross_registration.membership_receipt is not None
                and self.base_cross_registration.membership_receipt.native_fit_prefix is not None):
            raise ValueError('source-wide Cross cannot borrow native Frame fit credit')
        if (self.base_cross_registration is not None
                and self.base_cross_registration.coherent_role_work != self.measurement_work.coherent_cross_role_work):
            raise ValueError('prepared Cross lost its paid original coherent role work')
        if (self.cross_input.coherent_role_work_bound_exceeded
                != (self.measurement_work.coherent_cross_role_work is not None
                    and self.measurement_work.coherent_cross_role_work.bound_exceeded)):
            raise ValueError('prepared Cross dropped its coherent role producer bound')
        if self.native_continuity is not None and self.base_cross_registration is None:
            raise ValueError("native continuity lost its candidate-independent parent registration")
        from .native_rim_membership import validate_rim_membership
        validate_rim_membership(self.base_cross_registration, divider, self.measurement_plan)
        constraints = {} if self.native_continuity is None else {
            item.observation_id: item.constraint for item in self.native_continuity.assessments if item.constraint is not None}
        if any(binding.native_continuity_constraint != (
                constraints.get(binding.observation_id) if binding.evidence == CrossEvidence.DIRECT else None)
               for binding in (*self.top_cross_bindings, *self.bottom_cross_bindings)):
            raise ValueError("prepared Cross changed its independent continuity constraint")
        if not isinstance(self.template_spec, TemplateSpec):
            raise TypeError("prepared template lane requires a template spec")
        if self.template_spec.count != self.output_slot_count:
            raise ValueError("template count must equal lane output count")
        if self.template_spec.template_id != self.measurement_plan.template_spec.template_id:
            raise ValueError("prepared template must retain compiled identity")
        if not isinstance(self.source_scan_geometry, SourceScanGeometry):
            raise TypeError("prepared template lane requires source geometry")
        if self.complete_height_calibration is not None and (
                not isinstance(self.complete_height_calibration, CompleteCrossHeightCalibration)
                or self.complete_height_calibration.source_geometry != self.source_scan_geometry):
            raise ValueError("prepared source H lost its complete Cross calibration")
        if not isinstance(
            self.source_frame_width_authority,
            SourceFrameWidthAuthority,
        ):
            raise TypeError("prepared template lane requires source W authority")
        width_retained = self.source_frame_width_authority.evidence_retained_byte_bound
        width_visits = self.source_frame_width_authority.evidence_value_visit_bound
        if (self.measurement_work.source_width_chain_retained_bytes != (
                width_retained)
                or self.measurement_work.source_width_chain_value_visit_bound != (
                    width_visits)):
            raise ValueError("prepared source W lost its complete native chain work")
        width_ids = self.source_scan_geometry.width_state.observation_ids
        if (
            self.source_frame_width_authority.state == EvidenceState.SUPPORTED
        ) != bool(width_ids) or (
            self.source_frame_width_authority.state == EvidenceState.SUPPORTED
            and self.source_frame_width_authority.observation_ids != width_ids
        ):
            raise ValueError("source geometry and source W authority disagree")
        if not isinstance(self.phase_input, TemplatePhaseInput):
            raise TypeError("prepared template lane requires its exact phase input")
        registered_width_rank_ids = (
            self.phase_input.global_lattice_evidence
            .frame_width_observation_ids
        )
        expected_width_rank_ids = (
            self.source_frame_width_authority.observation_ids
            if self.source_frame_width_authority.basis
            == SourceFrameWidthAuthorityBasis.INDEPENDENT_COMPLETE_FRAMES
            else ()
        )
        if registered_width_rank_ids != expected_width_rank_ids:
            raise ValueError(
                "global lattice re-counted the canonical source W authority"
            )
        if not isinstance(self.cross_input, TemplateCrossInput):
            raise TypeError("prepared template lane requires its exact cross input")
        if not isinstance(self.cross_registration_work, CrossRegistrationWorkReceipt):
            raise TypeError("prepared lane requires cross registration work")
        if (self.cross_registration_work.membership is not None
                and self.cross_registration_work.membership.native_fit_prefix is not None):
            raise ValueError('source-wide Cross work cannot borrow native Frame fit credit')
        chain_bytes = self.measurement_work.source_width_chain_retained_bytes
        if (self.cross_registration_work.membership_cache_peak_temporary_bytes + chain_bytes
                > self.measurement_plan.pixel_bounds.max_peak_temporary_bytes):
            raise ValueError("membership cache exceeds the compiled source memory bound")
        photo_work = self.cross_registration_work.photo_domain_support_work
        photo_bindings = tuple(binding for binding in (*self.top_cross_bindings,*self.bottom_cross_bindings)
            if binding.photo_domain_support is not None)
        if photo_work is not None and (
                photo_work.maximum_assessments != self.measurement_plan.cross_bounds.max_compatible_pairs
                or photo_work.maximum_temporary_bytes != photo_frame_following_support_memory_bound(
                    self.measurement_plan.pixel_bounds.max_peak_temporary_bytes, self.photo_frame_registration_stage,
                    self.measurement_work.late_stage_peak_temporary_bytes,
                    self.phase_competition.receipt.peak_temporary_bytes + chain_bytes,
                    self.cross_registration_work.membership_cache_peak_temporary_bytes + chain_bytes,
                    projection_snapshot_bytes=(0 if self.measurement_work.projection_snapshot_work is None else
                        self.measurement_work.projection_snapshot_work.retained_byte_bound))
                or photo_work.maximum_work_units is not None):
            raise ValueError('canonical photo-local support changed its compiled work bounds')
        if photo_bindings:
            source_domain = self.phase_input.source_domain
            direct = self.phase_competition.direct_role_binding_authority
            if (source_domain is None or direct is None
                    or self.phase_competition.status != PhaseFitStatus.RESOLVED):
                raise ValueError('photo-local support lacks its resolved independent native mapping')
            facts = {fact.role_index:fact for fact in direct.facts}
            native = {edge.observation_id:edge for edge in self.sequence_edges}
            observations = {item.observation_id:item for item in self.raw_cross_observations}
            measurements = {item.query.query_id:item for item in self.measurement_sets}
            transitions = {item.query.query_id:{point.transition_id:point for point in item.transitions}
                for item in self.measurement_sets}
            for binding in photo_bindings:
                proof = binding.photo_domain_support
                measurement = measurements.get(proof.query_id)
                if (not proof.matches_sequence(self.phase_competition.best)
                        or proof.domains[0].source_extent != source_domain.source_extent
                        or proof.domains[0].width_axis != self.width_axis
                        or proof.original_observation != observations.get(binding.observation_id)
                        or measurement is None
                        or proof.original_query != measurement.query
                        or proof.original_coverage != measurement.coverage
                        or any(point.original_transition != transitions[proof.query_id].get(point.transition_id)
                               for point in proof.points)
                        or any(boundary.fact != facts.get(boundary.fact.role_index)
                               or boundary.original_native_edge != native.get(boundary.fact.observation_id)
                               for domain in proof.domains for boundary in (domain.start,domain.end))):
                    raise ValueError('photo-local support changed an original registered input or role fact')
        validate_membership_registration(
            self.cross_registration_work.membership, self.cross_boundary_family_resolutions,
            {item.observation_id: MembershipAtom(item.observation_id, item.transition_ids,
                                               item.independent_support_region_count) for item in self.raw_cross_observations},
            {item.observation_id: item.role for item in self.raw_cross_observations},
            {BoundaryRole.TOP: self.cross_input.registered_top_run_count,
             BoundaryRole.BOTTOM: self.cross_input.registered_bottom_run_count},
            frozenset(binding.observation_id for binding in (*self.top_cross_bindings, *self.bottom_cross_bindings)
                      if binding.evidence == CrossEvidence.TEMPLATE_LOCAL_REFINEMENT),
            self.cross_registration_work.fit_attempt_count,
        )
        local_count = sum(
            item.independent_support_region_count < MINIMUM_INDEPENDENT_SUPPORT_REGIONS
            for item in (*self.top_cross_bindings, *self.bottom_cross_bindings)
        )
        if (
            self.cross_registration_work.raw_observation_count != len(self.raw_cross_observations)
            or self.cross_registration_work.local_fragment_count != local_count
        ):
            raise ValueError("cross registration work disagrees with complete measurements")
        if (
            self.phase_input.template != self.template_spec
            or self.phase_input.observations != self.sequence_edges
            or self.phase_input.separator_bands != self.separator_bands
            or self.phase_input.outer_material_boundaries
            != self.outer_material_boundaries
            or self.cross_input.template != self.template_spec
            or self.cross_input.top_bindings != project_cross_solver_bindings(self.top_cross_bindings)
            or self.cross_input.bottom_bindings != project_cross_solver_bindings(self.bottom_cross_bindings)
            or self.cross_input.fitted_observation_count != (
                len(self.cross_input.top_bindings) + len(self.cross_input.bottom_bindings)
            )
        ):
            raise ValueError("prepared solver inputs disagree with registered evidence")
        side_work = self.cross_input.coarse_side_registration
        solver_bindings = (*self.cross_input.top_bindings, *self.cross_input.bottom_bindings)
        native_count = sum(item.coarse_side_fact is not None for item in solver_bindings)
        if side_work is None:
            if self.coarse_support.enclosing_side_facts or native_count:
                raise ValueError("coarse side registration work is missing")
        elif (side_work.input_count != len(self.coarse_support.enclosing_side_facts)
              or side_work.fitted_count != native_count
              or side_work.remaining_bound != max(0, self.cross_input.maximum_fitted_observations
                                                  - len(solver_bindings) + native_count)):
            raise ValueError("coarse side registration changed its shared observation budget")
        if not isinstance(self.phase_competition, PhaseFitResult):
            raise TypeError("phase competition must be the canonical phase fit")
        if self.phase_competition.template != self.template_spec:
            raise ValueError("phase fit and template spec disagree")
        width_topology = (
            self.phase_competition.source_frame_width_topology_assessment
        )
        if (
            (width_topology is not None)
            != (
                self.source_frame_width_authority.state
                == EvidenceState.SUPPORTED
            )
            or width_topology is not None
            and width_topology.source_frame_width_authority_id
            != self.source_frame_width_authority.authority_id
        ):
            raise ValueError(
                "phase source-W topology assessment lost its authority"
            )
        if not isinstance(self.cross_competition, CrossFitCompetition):
            raise TypeError("cross competition must be the canonical cross fit")
        if self.cross_competition.template_id != self.template_spec.template_id:
            raise ValueError("cross fit and template spec disagree")
        aspect_input = self.cross_input.aperture_aspect_ratio_authority
        aspect_result = (
            self.cross_competition.aperture_aspect_ratio_authority
        )
        if (
            (
                aspect_input.calibration_id is not None
                and (aspect_input.width_observation_ids != self.source_frame_width_authority.observation_ids
                     or aspect_input.width_authority_basis != self.source_frame_width_authority.basis)
            )
            or aspect_input.authority_id != aspect_result.authority_id
            or aspect_input.width_authority_basis != aspect_result.width_authority_basis
            or aspect_input.calibration_id != aspect_result.calibration_id
            or aspect_input.axis_guard_calibration_id
            != aspect_result.axis_guard_calibration_id
            or aspect_input.raw_width_over_height
            != aspect_result.raw_width_over_height
            or aspect_input.guarded_width_over_height
            != aspect_result.guarded_width_over_height
            or aspect_input.width_guard_mm != aspect_result.width_guard_mm
            or aspect_input.height_guard_mm != aspect_result.height_guard_mm
            or aspect_input.width_guard_ratio
            != aspect_result.width_guard_ratio
            or aspect_input.height_guard_ratio
            != aspect_result.height_guard_ratio
            or aspect_input.source_width_px != aspect_result.source_width_px
        ):
            raise ValueError("cross fit changed aperture aspect-ratio authority")
        if aspect_result.consumed_for_cross_inference:
            effective_height = aspect_result.effective_height_px
            retained_height = (
                self.source_scan_geometry.height_state.extent_projection_px()
            )
            if (
                effective_height is None
                or retained_height.minimum
                < effective_height.minimum - 1.0e-9
                or retained_height.maximum
                > effective_height.maximum + 1.0e-9
            ):
                raise ValueError("source H lost consumed aspect-ratio inference")
        if len({item.observation_id for item in self.evidence_use_ledger}) != len(
            self.evidence_use_ledger
        ):
            raise ValueError("one observation must have one fit/validation use")


@dataclass(frozen=True)
class TemplatePlacementCompetition:
    """Canonical winner/runner plus bounded Cross-only review alternatives."""

    placements: tuple[FormatPlacement, ...]
    selected_placement_id: str | None
    runner_up_placement_id: str | None
    state: EvidenceState
    failure: DetectionFailureFact | None
    direct_role_aperture_domain_authority: (
        DirectRoleApertureDomainAuthority | None
    ) = None
    conditional_proposal_placement_id: str | None = None
    cross_runner_proposal_placement_id: str | None = None
    common_h_output: CommonHOutput | None = None
    common_h_authority: CommonHOutputAuthority | None = None
    common_phase_output: CommonPhaseOutput | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.state, EvidenceState):
            raise TypeError("placement competition requires a typed state")
        if (
            self.direct_role_aperture_domain_authority is not None
            and not isinstance(
                self.direct_role_aperture_domain_authority,
                DirectRoleApertureDomainAuthority,
            )
        ):
            raise TypeError(
                "placement competition aperture-domain authority is invalid"
            )
        ids = tuple(item.placement_id for item in self.placements)
        if len(ids) > 4 or len(set(ids)) != len(ids) or any(not isinstance(item, FormatPlacement) for item in self.placements):
            raise ValueError("placement competition identities are invalid")
        conditional_id = self.conditional_proposal_placement_id
        conditional_ids = {item.placement_id for item in self.placements
                           if item.cross_fit.conditional_family_ids}
        if conditional_ids != (set() if conditional_id is None else {conditional_id}) or (
            len(ids) > 2 + int(self.cross_runner_proposal_placement_id is not None) and conditional_id is None
        ) or conditional_id is not None and conditional_id in {
            self.selected_placement_id, self.runner_up_placement_id,
        }:
            raise ValueError("conditional placement cannot acquire canonical eligibility")
        cross_runner_id = self.cross_runner_proposal_placement_id
        if cross_runner_id is not None and (
            self.runner_up_placement_id is None or cross_runner_id not in ids or cross_runner_id in {
                self.selected_placement_id, self.runner_up_placement_id, conditional_id,
            }
        ) or len(ids) > 2 + int(cross_runner_id is not None) + int(conditional_id is not None):
            raise ValueError("Cross runner proposal cannot acquire canonical eligibility")
        common = self.common_h_output
        authority = self.common_h_authority
        if (common is None) != (authority is None) or common is not None and (
            not isinstance(common, CommonHOutput) or not isinstance(authority, CommonHOutputAuthority)
            or authority.placement_id != common.placement_id
            or authority.member_placement_ids != tuple(p.placement_id for p in common.placements)
            or authority.photo_frame_scope_ids != (() if common.photo_frame_cross is None
                else tuple(scope.scope_id for scope in common.photo_frame_cross.frame_scopes))
            or common.photo_frame_cross is None and authority.member_boundary_uses != (
                tuple(p.cross_fit.boundary_use for p in common.placements) if common.enclosing_member_indices else ())
            or common.placement_id in ids
        ):
            raise ValueError("common output and its member authority disagree")
        common_id = None if common is None else common.placement_id
        phase_output = self.common_phase_output
        if phase_output is not None:
            from .template_phase_output import CommonPhaseOutput
            from .template_strip_output import strip_review_only
            if (not isinstance(phase_output, CommonPhaseOutput) or common is not None and (
                    common_id == phase_output.placement_id or not strip_review_only(phase_output.compartments, common, authority))
                    or phase_output.placement_id in ids or self.direct_role_aperture_domain_authority is not None
                    or self.selected_placement_id not in {None, phase_output.placement_id}):
                raise ValueError("common phase output cannot borrow another placement authority")
        phase_output_id = None if phase_output is None else phase_output.placement_id
        if self.selected_placement_id not in ({None, common_id, phase_output_id} | set(ids)):
            raise ValueError("selected placement is outside its competition")
        if common_id is not None and self.selected_placement_id == common_id and (
            common.failure is not None or authority.state != EvidenceState.SUPPORTED
            or common.photo_frame_cross is not None
            and common.photo_frame_cross.interpretation_scope == PhotoFrameInterpretationScope.RETAINED_BEST_REVIEW
        ):
            raise ValueError("selected common output lacks complete member authority")
        if self.runner_up_placement_id not in ({None} | set(ids)):
            raise ValueError("runner-up placement is outside its competition")
        if self.selected_placement_id is not None and self.selected_placement_id == self.runner_up_placement_id:
            raise ValueError("winner and runner-up must differ")
        if (self.state == EvidenceState.SUPPORTED) != (self.selected_placement_id is not None):
            raise ValueError("placement state and selected identity disagree")
        if self.state == EvidenceState.SUPPORTED:
            if self.failure is not None:
                raise ValueError("supported placement has no failure")
        elif not isinstance(self.failure, DetectionFailureFact):
            raise ValueError("unsupported placement requires a typed failure")

    @property
    def selected_output(self) -> FormatPlacement | CommonHOutput | CommonPhaseOutput | None:
        if self.selected_placement_id is None:
            return None
        if self.common_h_output is not None and self.selected_placement_id == self.common_h_output.placement_id:
            return self.common_h_output
        if self.common_phase_output is not None and self.selected_placement_id == self.common_phase_output.placement_id:
            return self.common_phase_output
        return next(item for item in self.placements if item.placement_id == self.selected_placement_id)


class TemplateProposalState(str, Enum):
    """Whether one complete pre-Gate crop proposal was materialized."""

    GENERATED = "generated"
    UNAVAILABLE = "unavailable"


@dataclass(frozen=True)
class TemplatePlacementProposal:
    """One retained placement and its complete pre-Gate output geometry."""

    lane_id: str
    state: TemplateProposalState
    placement_id: str | None
    output_footprints: tuple[OutputFootprint, ...]
    direct_use_budget_assessments: tuple[DirectUseBudgetAssessment, ...]
    acceptability_features: PlacementAcceptabilityFeatures | None
    failure: DetectionFailureFact | None

    @cached_property
    def composition(self):
        from .direct_composition import compose_source
        return compose_source(self.output_footprints)

    def __post_init__(self) -> None:
        if not self.lane_id or not isinstance(self.state, TemplateProposalState):
            raise ValueError("template proposal identity or state is invalid")
        generated = self.state == TemplateProposalState.GENERATED
        complete = (
            isinstance(self.placement_id, str)
            and bool(self.placement_id)
            and bool(self.output_footprints)
        )
        if generated != complete:
            raise ValueError("template proposal state and geometry disagree")
        if generated:
            if self.failure is not None:
                raise ValueError("generated template proposal has no failure")
            ordinals = tuple(
                item.envelope.lane_ordinal for item in self.output_footprints
            )
            if (
                ordinals != tuple(range(1, len(ordinals) + 1))
                or len({item.geometry_id for item in self.output_footprints})
                != len(self.output_footprints)
                or any(
                    item.envelope.lane_id != self.lane_id
                    or item.envelope.placement_id != self.placement_id
                    for item in self.output_footprints
                )
            ):
                raise ValueError("generated template proposal geometry is invalid")
        elif self.output_footprints or not isinstance(
            self.failure, DetectionFailureFact
        ):
            raise ValueError("unavailable template proposal requires one failure")
        assert_output_budget_binding(self.output_footprints, self.direct_use_budget_assessments)
        features = self.acceptability_features
        if (self.placement_id is None) != (features is None) or features is not None and (
            not isinstance(features, PlacementAcceptabilityFeatures)
            or features.placement_id != self.placement_id
            or features.lane_id != self.lane_id
            or features.output_geometry_ids != tuple(item.geometry_id for item in self.output_footprints)
        ):
            raise ValueError("proposal features must describe its retained placement")


def source_lane_proposal(
    primary: TemplatePlacementProposal,
    alternatives: tuple[TemplatePlacementProposal, ...],
    *,
    runner_id: str | None,
    review_divider: DividerOrdinalMeasurement | None = None,
) -> TemplatePlacementProposal:
    """Reference existing complete geometry without changing its eligibility."""

    if primary.state == TemplateProposalState.GENERATED and review_divider is None:
        return primary
    runner = next(
        (item for item in alternatives
         if item.placement_id == runner_id
         and item.state == TemplateProposalState.GENERATED),
        None,
    )
    if runner is None:
        return primary
    if primary.state != TemplateProposalState.GENERATED:
        return runner
    from .native_divider_review import divider_prefers_runner

    if (all(b.state == EvidenceState.SUPPORTED for p in (primary, runner) for b in p.direct_use_budget_assessments)
            and divider_prefers_runner(review_divider, primary.output_footprints, runner.output_footprints)):
        return runner
    return primary


@dataclass(frozen=True)
class TemplateSourceProposal:
    """Source-level completeness of all lane-local pre-Gate proposals."""

    lane_ids: tuple[str, ...]
    placement_ids: tuple[str | None, ...]
    state: TemplateProposalState
    failure: DetectionFailureFact | None

    def __post_init__(self) -> None:
        if not self.lane_ids:
            if (
                self.placement_ids
                or self.state != TemplateProposalState.UNAVAILABLE
                or not isinstance(self.failure, DetectionFailureFact)
            ):
                raise ValueError("empty source proposal can only be unavailable")
            return
        if (
            len(set(self.lane_ids)) != len(self.lane_ids)
            or len(self.placement_ids) != len(self.lane_ids)
            or not isinstance(self.state, TemplateProposalState)
        ):
            raise ValueError("source proposal identity or state is invalid")
        generated = self.state == TemplateProposalState.GENERATED
        complete = all(
            isinstance(value, str) and bool(value)
            for value in self.placement_ids
        )
        if generated and not complete:
            raise ValueError("generated source proposal lacks lane placements")
        if generated:
            if self.failure is not None:
                raise ValueError("generated source proposal has no failure")
        elif not isinstance(self.failure, DetectionFailureFact):
            raise ValueError("unavailable source proposal requires one failure")


@dataclass(frozen=True)
class TemplatePlacementWorkReceipt:
    """Bounded work for one lane's placement assessment."""

    placement_evaluation_count: int
    boundary_evaluation_count: int
    content_evaluation_count: int
    peak_temporary_bytes: int
    proposal_projection_count: int
    proposal_output_evaluation_count: int
    proposal_budget_evaluation_count: int
    placement_feature_evaluation_count: int
    bound_exceeded: bool = False
    common_h_composition_count: int = 0
    primary_output_qualification_work: CurrentOutputQualificationWork | None = None

    def __post_init__(self) -> None:
        values = (
            self.placement_evaluation_count,
            self.boundary_evaluation_count,
            self.content_evaluation_count,
            self.peak_temporary_bytes,
            self.proposal_projection_count,
            self.proposal_output_evaluation_count,
            self.proposal_budget_evaluation_count,
            self.placement_feature_evaluation_count,
            self.common_h_composition_count,
        )
        if any(type(value) is not int or value < 0 for value in values):
            raise ValueError("template placement work values must be non-negative")
        if self.common_h_composition_count > MAX_CROSS_PAIRS:
            raise ValueError("common H composition exceeds the Cross pair bound")
        if not isinstance(self.bound_exceeded, bool):
            raise TypeError("placement bound status must be boolean")
        if (self.primary_output_qualification_work is not None
                and not isinstance(self.primary_output_qualification_work, CurrentOutputQualificationWork)):
            raise TypeError('placement work requires its current qualification receipt')


def template_pre_frame_peak_temporary_bytes(lane):
    """Historical pre-Frame peak; never reuse it as a live allocation base."""
    chain=lane.measurement_work.source_width_chain_retained_bytes
    return max(
        lane.measurement_work.peak_temporary_bytes,
        lane.phase_competition.receipt.peak_temporary_bytes+chain,
        lane.cross_registration_work.membership_cache_peak_temporary_bytes+chain,
        lane.cross_registration_work.photo_domain_support_peak_temporary_bytes+chain)


def photo_frame_early_live_temporary_bytes(measurement, phase_peak, registration):
    """Original early parents, before association/continuity and membership."""
    measured = late_measurement_peak(measurement.coverage_receipts, measurement.exterior_work,
        measurement.sequence_connection_work,
        source_width_chain_retained_bytes=measurement.source_width_chain_retained_bytes,
        sequence_polarity=measurement.sequence_polarity_work,
        coherent_cross_role=measurement.coherent_cross_role_work,
        projection_snapshot_work=measurement.projection_snapshot_work,
        native_separator_core_work=measurement.native_separator_core_work,
        contact_material_stage=measurement.contact_material_stage,
        native_separator_rail_stage=measurement.native_separator_rail_stage,
        native_source_terminal_work=measurement.native_source_terminal_work)
    return measured + phase_peak + cross_registration_retained_byte_bound(
        registration, before_membership=True)


def template_pre_frame_live_temporary_bytes(lane):
    """Conservative simultaneous parents; historical peaks stay separate."""
    work = lane.cross_registration_work
    membership = work.membership
    membership_retained = (0 if membership is None else
        sum(scope.retained_bytes for scope in membership.scopes))
    if membership is not None and membership.rim_reduction is not None:
        membership_retained += membership.rim_reduction.retained_bytes
    base = lane.base_cross_registration
    base_retained = 0 if base is None else cross_registration_retained_byte_bound(base)
    current_retained = cross_registration_components_retained_byte_bound(
        top_bindings=lane.top_cross_bindings, bottom_bindings=lane.bottom_cross_bindings,
        observations=lane.raw_cross_observations,
        family_resolutions=lane.cross_boundary_family_resolutions,
        local_refinement_scopes=work.local_refinement_scopes)
    traces = max((len(binding.effective_trace_coordinates_px)
        for binding in (*lane.top_cross_bindings, *lane.bottom_cross_bindings)), default=0)
    cross = lane.cross_competition
    fit_records = (len(cross.fit_groups) + len(cross.conditional_fit_groups)
        + len(cross.enclosing_support_fits) + len(cross.support_pair_bindings)
        + sum(fit is not None for fit in (cross.best, cross.runner_up, cross.conditional_proposal)))
    # Use the existing Frame solver's per-fit metadata allowance for the
    # earlier global candidates too, including presentation aliases.
    cross_fits = fit_records * (8192 + 256 * traces)
    # The existing primary, phase runner, Cross runner and family proposal
    # slots may all be alive. Borrowed source/fit facts are also priced above.
    proposals = photo_frame_output_storage_bounds(4, lane.output_slot_count, traces, 0)[1]
    return (lane.measurement_work.late_stage_peak_temporary_bytes
        + lane.phase_competition.receipt.peak_temporary_bytes
        + work.membership_cache_peak_temporary_bytes + membership_retained
        + work.photo_domain_support_peak_temporary_bytes + work.photo_domain_support_retained_bytes
        + base_retained + current_retained + cross_fits + proposals
        + current_output_retained_byte_bound(lane))


def current_output_retained_byte_bound(lane, qualification=None):
    """Additional current proof bodies; original source/fit parents are shared."""
    capture = getattr(lane, 'initial_cross_source_input', None)
    # Reserve the receipt and two-lane source-parent references before creation,
    # like the four original proposal slots. Variable proof bodies are extra.
    evidence = None if qualification is None else qualification.evidence
    optical = None if evidence is None else evidence.optical_attempt
    scoped_optical = None if evidence is None else evidence.scoped_optical_attempt
    scanner_stock = None if qualification is None else qualification.scanner_stock_attempt
    return (4096 + 256 * lane.output_slot_count + 640
        + (0 if capture is None else capture.retained_byte_bound)
        + (0 if qualification is None else qualification.work.retained_byte_bound)
        + (0 if optical is None else optical.work.retained_bytes)
        + (0 if scoped_optical is None else scoped_optical.work.retained_bytes)
        + (0 if scanner_stock is None else scanner_stock.work.retained_bytes))


def current_output_parent_live_temporary_bytes(lane):
    """Current qualification starts after the early Frame bodies were retained."""
    stage = lane.photo_frame_registration_stage
    return template_pre_frame_live_temporary_bytes(lane) + (
        0 if stage is None else stage.started_retained_byte_bound)


def template_placement_peak_temporary_bytes(lane, photo_frame_cross=None, photo_frame_output_attempt=None,
                                          current_output_qualification=None):
    """Original pre-Review peak, derived once from the immutable stage receipts."""
    stage=lane.photo_frame_registration_stage
    capture = getattr(lane, 'initial_cross_source_input', None)
    qualification_peak = (0 if current_output_qualification is None else
                          current_output_qualification.work.peak_temporary_byte_bound)
    evidence = None if current_output_qualification is None else current_output_qualification.evidence
    optical = None if evidence is None else evidence.optical_attempt
    scoped_optical = None if evidence is None else evidence.scoped_optical_attempt
    scanner_stock = None if current_output_qualification is None else current_output_qualification.scanner_stock_attempt
    current_peak = max(4096 if capture is not None else 0, qualification_peak)
    return max(template_pre_frame_peak_temporary_bytes(lane),
        0 if capture is None and current_output_qualification is None else
            current_output_parent_live_temporary_bytes(lane) + current_peak,
        0 if stage is None else max(stage.work.started_peak_temporary_byte_bound,
            stage.started_retained_byte_bound+template_pre_frame_live_temporary_bytes(lane)
            + (0 if current_output_qualification is None else
               current_output_qualification.pre_frame_retained_byte_bound)),
        0 if photo_frame_cross is None else photo_frame_cross.work.started_peak_temporary_byte_bound,
        0 if optical is None else optical.work.source_peak_bytes,
        0 if scoped_optical is None else scoped_optical.work.source_peak_bytes,
        0 if scanner_stock is None else max(scanner_stock.work.source_peak_bytes,
            scanner_stock.work.persistent_input_bytes + scanner_stock.work.retained_bytes + qualification_peak),
        0 if photo_frame_output_attempt is None else
            photo_frame_output_attempt.plan.support_connection_peak_temporary_byte_bound,
        0 if photo_frame_output_attempt is None or not (
            photo_frame_output_attempt.height_measurement_started
            or photo_frame_output_attempt.output_size_measurement_started
            or photo_frame_output_attempt.common_output is not None)
            else photo_frame_output_attempt.plan.peak_temporary_byte_bound)


def photo_frame_post_gate_retained_byte_bound(batch, attempt):
    """Late Frame parents remain alive during independent historical validation."""
    if batch is None:
        return 0
    return batch.live_retained_byte_bound + (0 if attempt is None else
        attempt.plan.support_connection_retained_byte_bound
            + attempt.plan.exterior_cross_retained_byte_bound
            + (attempt.plan.retained_byte_bound if attempt.plan.admitted else 0))


def independent_phase_review_late_parent_byte_bound(lane):
    """Existing late parents, before independent/sized/member Review exists."""
    if lane.global_common_size_recovery is not None:
        raise ValueError('late independent Review cannot replace its original early recovery cache')
    retained = photo_frame_post_gate_retained_byte_bound(lane.photo_frame_cross, lane.photo_frame_output_attempt)
    retained += current_output_retained_byte_bound(lane.prepared, lane.primary_output_qualification)
    common = lane.common_h_output
    if common is not None and common.photo_frame_cross is None:
        from .template_global_common_size import global_common_retained_byte_bound
        retained += global_common_retained_byte_bound(common)
    return retained + template_placement_peak_temporary_bytes(lane.prepared,
        lane.photo_frame_cross, lane.photo_frame_output_attempt, lane.primary_output_qualification)


@dataclass(frozen=True)
class TemplateLaneReconstruction:
    """One lane's proposal, eligibility competition, and selected-only outputs."""

    lane_id: str
    prepared: PreparedTemplateLane
    placement_competition: TemplatePlacementCompetition
    placement_proposal: TemplatePlacementProposal
    alternative_placement_proposals: tuple[TemplatePlacementProposal, ...]
    selected_placement: FormatPlacement | CommonHOutput | CommonPhaseOutput | None
    output_footprints: tuple[OutputFootprint | CommonOutputFootprint, ...]
    calibrated_nominal_grid_authority: CalibratedNominalGridAuthority
    enclosing_support_aperture_authority: (
        EnclosingSupportApertureAuthority
    )
    direct_use_budget_assessments: tuple[DirectUseBudgetAssessment, ...]
    holder_fill_assessment: HolderFillAssessment | None
    content_veto_facts: tuple[ContentVetoFact, ...]
    work: TemplatePlacementWorkReceipt
    primary_output_qualification: CurrentOutputQualification | None = None
    independent_phase_review: "IndependentPhaseReviewPortfolio | None" = None
    complete_phase_output: CompletePhaseOutputProof | None = None
    complete_phase_live_bytes: int | None = None
    photo_frame_cross: PhotoFrameCrossCollection | None = None
    photo_frame_output_attempt: PhotoFrameOutputAttempt | None = None
    source_native_size_review: SourceNativeSizeReview | None = None
    global_common_size_recovery: GlobalCommonSizeRecovery | None = None
    native_member_review: NativeMemberReviewPortfolio | None = None
    fixed_window_center_review: FixedWindowCenterReview | None = None
    preceding_content: PrecedingContentSeparation | None = None
    terminal_composition: SourceComposition | None = None
    raster_exterior: RasterExteriorRead | None = None

    @property
    def common_h_output(self) -> CommonHOutput | None:
        return self.placement_competition.common_h_output

    @property
    def source_proposal(self) -> TemplatePlacementProposal:
        return source_lane_proposal(
            self.placement_proposal, self.alternative_placement_proposals,
            runner_id=self.placement_competition.runner_up_placement_id,
            review_divider=(self.prepared.native_divider_ordinals
                if self.placement_competition.selected_placement_id is None
                and self.prepared.phase_competition.status == PhaseFitStatus.AMBIGUOUS else None),
        )

    def __post_init__(self) -> None:
        if not self.lane_id or self.prepared.lane.domain.lane_id != self.lane_id:
            raise ValueError("template reconstruction lane authority is invalid")
        qualification = self.primary_output_qualification
        if (None if qualification is None else qualification.work) != self.work.primary_output_qualification_work:
            raise ValueError('current qualification and its paid work cannot be separated')
        if qualification is not None:
            proposal = self.placement_proposal
            leader = qualification.leader_review
            raster = self.prepared.guarded_raster_ordinals
            if leader is not None and leader.guarded != (None if raster is None else raster.measured_leader):
                raise ValueError('leader Review changed the source partition')
            window = qualification.long_window_review
            balanced = leader is not None or window is not None and window.balanced
            if (any(o.balanced_review_width != balanced for o in proposal.output_footprints)
                    or (leader is not None or qualification.work.long_window_work_bound)
                    and self.selected_placement is not None
                    or window is not None and (
                        window.runner.placement_id != self.placement_competition.runner_up_placement_id
                        or window.runner not in self.placement_competition.placements)):
                raise ValueError('long-axis Review must protect the complete unselected primary')
            if (qualification._prepared_parent is not self.prepared
                    or qualification.lane_id != self.lane_id
                    or qualification.proposal_placement_id != proposal.placement_id
                    or qualification.proposal_geometry_ids != tuple(
                        output.geometry_id for output in proposal.output_footprints)
                    or qualification.work.input_capture_work_bound != self.prepared.initial_cross_source_input_work_bound
                    or qualification.work.maximum_work_units
                        != self.prepared.measurement_plan.work_bounds.primary_output_qualification_work_units):
                raise ValueError('current qualification changed its actual primary, input or work reserve')
            evidence = qualification.evidence
            if evidence is not None:
                from .template_output_qualification import (
                    PhaseOutputGeometryFacts, PhaseMemberCrossInput, PhaseMemberCrossCompetition,
                )
                capture = self.prepared.initial_cross_source_input
                cross_input = self.prepared.cross_input
                cross = self.prepared.cross_competition
                registration = self.prepared.cross_registration_work
                membership = registration.membership
                context = evidence.cross_context
                if (capture is None or evidence.phase != PhaseOutputGeometryFacts.from_phase(self.prepared.phase_competition)
                        or evidence.width != self.prepared.source_frame_width_authority
                        or evidence.adjacency != next((item for item in
                            self.prepared.phase_competition.retained_adjacency_assessments
                            if item.fit == evidence.phase.best), None)
                        or context.initial_source_scan_geometry != capture.source_geometry
                        or context.source_scan_geometry != self.prepared.source_scan_geometry
                        or context.cross_input != PhaseMemberCrossInput(cross_input.template,
                            cross_input.fixed_height_px, cross_input.canonical_fixed_height_px,
                            cross_input.longitudinal_support_domain_groups_px,
                            cross_input.photo_support_role_observation_ids, cross_input.stock_cross_traces,
                            cross_input.scan_rail_witness)
                        or context.competition != PhaseMemberCrossCompetition(cross.status,
                            cross.best, cross.runner_up, cross.receipt, cross.failure_kind,
                            cross.aperture_aspect_ratio_authority)
                        or context.membership_state != (None if membership is None else membership.state)
                        or context.membership_scope_states != (() if membership is None else
                            tuple(scope.state for scope in membership.scopes))
                        or context.solver_top_observation_ids != tuple(
                            binding.observation_id for binding in cross_input.top_bindings)
                        or context.solver_bottom_observation_ids != tuple(
                            binding.observation_id for binding in cross_input.bottom_bindings)
                        or context.registration_observation_ids != tuple(
                            observation.observation_id for observation in self.prepared.raw_cross_observations)
                        or context.photo_domain_support_work != registration.photo_domain_support_work
                        or evidence.outputs != proposal.output_footprints
                        or evidence.budgets != proposal.direct_use_budget_assessments):
                    raise ValueError('current qualification borrowed a different produced context')
            if self.work.peak_temporary_bytes < template_placement_peak_temporary_bytes(
                    self.prepared, self.photo_frame_cross, self.photo_frame_output_attempt, qualification):
                raise ValueError('placement work dropped the current qualification lifetime or scratch')
        recovery=self.global_common_size_recovery
        if recovery is not None:
            from .template_global_common_size import GlobalCommonSizeRecovery
            common=self.common_h_output
            if (not isinstance(recovery,GlobalCommonSizeRecovery) or common is None
                    or common.photo_frame_cross is not None or self.photo_frame_cross is not None
                    or recovery.original_common.placement_id!=common.placement_id
                    or recovery.original_common.placements!=common.placements
                    or recovery.original_common.group_member_indices!=common.group_member_indices
                    or recovery.peak_temporary_bytes>self.work.peak_temporary_bytes
                    or recovery.failure is not None and common!=recovery.original_common
                    or recovery.failure is None and (
                        common.native_photo_output_size_proof is None
                        or common.native_photo_output_size_proof.measurement!=recovery.size_assessment.proof
                        or tuple(output.geometry_id for output in common.output_footprints)!=recovery.output_geometry_ids
                        or any(output.members!=old.members or output.mandatory_source_footprint!=old.mandatory_source_footprint
                            for output,old in zip(common.output_footprints,recovery.original_common.output_footprints,strict=True)))):
                raise ValueError('global common sizing changed physical authority or lost its independent metrology')
        sized = self.source_native_size_review
        if sized is not None:
            from .source_native_size_review import SourceNativeSizeReview, source_native_size_prior_value_visits
            from .template_retained_proposal_capacity import retained_source_proposal_count
            prior_count=retained_source_proposal_count(
                (item.placement_id for item in (self.placement_proposal,*self.alternative_placement_proposals)),
                independent_review_count=(0 if self.independent_phase_review is None
                                          else len(self.independent_phase_review.reviews)),
                has_common_output=self.common_h_output is not None,
                has_common_phase=self.placement_competition.common_phase_output is not None)
            if (not isinstance(sized,SourceNativeSizeReview)
                    or sized.lane_id != self.lane_id or self.photo_frame_cross is None
                    or sized.parent_placement not in self.placement_competition.placements
                    or sized.parent_placement.placement_id != self.placement_proposal.placement_id
                    or sized.work.plan.prior_source_value_visit_bound
                        != source_native_size_prior_value_visits(self)
                    or sized.work.plan.prior_retained_proposal_count != prior_count
                    or sized.work.peak_temporary_bytes > self.work.peak_temporary_bytes
                    or sized.output_footprints and tuple(output.members[0] for output in sized.output_footprints)
                        != self.placement_proposal.output_footprints
                    or sized.size_proof is not None
                        and sized.size_proof.frame_scopes != self.photo_frame_cross.frame_scopes):
                raise ValueError('source native size Review changed its original lane or protected proposal')
        members = self.native_member_review
        if members is not None:
            from .native_member_review import NativeMemberReviewPortfolio, build_native_member_review
            if (not isinstance(members, NativeMemberReviewPortfolio)
                    or self.common_h_output is None
                    or members != build_native_member_review(self,
                        source_output_count=members.work.plan.frame_count)
                    or members.peak_temporary_bytes > self.work.peak_temporary_bytes
                    or self.selected_placement is not None and self.selected_placement.placement_id
                        in {item.placement_id for item in members.reviews}):
                raise ValueError('native member Review changed its original complete parent or output authority')
        if self.complete_phase_output is not None:
            from .template_phase_output import CompletePhaseOutputProof
            if (not isinstance(self.complete_phase_output, CompletePhaseOutputProof)
                    or self.complete_phase_output.scopes != self.prepared.phase_competition.competition_scopes):
                raise ValueError("complete phase output changed the registered member collection")
        common_phase = self.placement_competition.common_phase_output
        from .template_phase_output import phase_output_ordinal_source

        phase_aperture_source = phase_output_ordinal_source(self.prepared.native_aperture_compartments,
                                                            self.prepared.native_divider_ordinals,
                                                            self.prepared.guarded_raster_ordinals)
        if self.complete_phase_live_bytes is not None and (
                type(self.complete_phase_live_bytes) is not int or self.complete_phase_live_bytes < 0
                or self.complete_phase_output is None
                or phase_aperture_source is None and self.prepared.guarded_raster_ordinals is None
                or self.complete_phase_live_bytes + self.complete_phase_output.peak_temporary_bytes
                    > self.work.peak_temporary_bytes):
            raise ValueError("front-of-Gate common phase proof lost its live source and work")
        if common_phase is not None and (self.complete_phase_live_bytes is None
                or common_phase.proof is not self.complete_phase_output
                or common_phase.compartments is not phase_aperture_source):
            raise ValueError("common phase selection lost its complete physical proof")
        portfolio = self.independent_phase_review
        if portfolio is not None:
            from .template_phase_review import (
                IndependentPhaseReviewPortfolio, IndependentPhaseReviewProducerStage, IndependentPhaseCrossRunnerBudget,
                IndependentPhaseReviewLateParentContext,
            )

            if not isinstance(portfolio, IndependentPhaseReviewPortfolio):
                raise TypeError("independent phase review is invalid")
            expected_stage = (IndependentPhaseReviewProducerStage.BEFORE_GLOBAL_SIZE_RECOVERY
                if recovery is not None else IndependentPhaseReviewProducerStage.AFTER_GATE)
            if (portfolio.producer_stage != expected_stage
                    or portfolio.cross_runner_requested != (recovery is None)
                    or portfolio.peak_temporary_bytes > self.work.peak_temporary_bytes):
                raise ValueError("independent phase review changed its actual producer stage or retained peak")
            if recovery is None:
                expected_budget = IndependentPhaseCrossRunnerBudget(
                    independent_phase_review_late_parent_byte_bound(self),
                    self.prepared.measurement_plan.pixel_bounds.max_peak_temporary_bytes)
                if (portfolio.cross_runner_budget != expected_budget
                        or expected_budget.prior_peak_temporary_bytes + portfolio.peak_temporary_bytes
                        > self.work.peak_temporary_bytes):
                    raise ValueError("independent phase review changed its complete late source budget")
                if (portfolio.cross_runner_parent_context is not None
                        and portfolio.cross_runner_parent_context != IndependentPhaseReviewLateParentContext.from_prepared(
                            self.prepared)):
                    raise ValueError("independent phase review changed its original complete late parents")
            canonical_ids = {
                item.placement_id
                for item in self.placement_competition.placements
            }
            canonical_ids.update(
                item.placement_id
                for item in (
                    self.placement_proposal,
                    *self.alternative_placement_proposals,
                )
                if item.placement_id is not None
            )
            if self.selected_placement is not None:
                canonical_ids.add(self.selected_placement.placement_id)
            for native_review in portfolio.reviews:
                if native_review.proposal.lane_id != self.lane_id or (
                    native_review.placement is not None
                    and native_review.placement.lane_id != self.lane_id
                ):
                    raise ValueError("independent phase review changed lane authority")
                if native_review.placement is not None and (
                    native_review.placement.placement_id in canonical_ids
                ):
                    raise ValueError(
                        "independent phase review placement conflicts with canonical identity"
                    )
                if native_review.proposal.placement_id in canonical_ids:
                    raise ValueError(
                        "independent phase review proposal conflicts with canonical identity"
                    )
        common = self.common_h_output
        frame_batch = self.photo_frame_cross
        frame_attempt = self.photo_frame_output_attempt
        if ((frame_batch is not None or self.prepared.photo_frame_registration_stage is not None
                or recovery is not None)
                and self.work.peak_temporary_bytes < template_pre_frame_peak_temporary_bytes(self.prepared)):
            raise ValueError('Frame work dropped its preceding historical memory peak')
        if frame_batch is not None:
            pre_frame_retained = 0 if qualification is None else qualification.pre_frame_retained_byte_bound
            validate_photo_frame_collection_parent(self.prepared,frame_batch,
                additional_retained_temporary_bytes=pre_frame_retained)
            if self.work.peak_temporary_bytes < frame_batch.work.started_peak_temporary_byte_bound:
                raise ValueError('Frame Cross work dropped its started memory peak')
            if frame_attempt is not None:
                from .native_support_connections import (
                    native_support_connection_budget, native_support_connections_applicable,
                )
                support = frame_attempt.support_connection_evidence
                if ((support is not None) != native_support_connections_applicable(self.prepared, frame_batch)
                        or support is not None and (support.budget != native_support_connection_budget(
                            self.prepared, frame_batch, additional_retained_temporary_bytes=pre_frame_retained)
                            or support.measurements != tuple(m for m in self.prepared.measurement_sets
                                if m.query.purpose in (QueryPurpose.CROSS_BASELINE, QueryPurpose.TOP_CORRIDOR,
                                                       QueryPurpose.BOTTOM_CORRIDOR)))):
                    raise ValueError('Frame output changed its source connection applicability, input or budget')
                if (not frame_batch.complete or not isinstance(frame_attempt,PhotoFrameOutputAttempt)
                        or frame_attempt.plan.member_count!=sum(len(members) for members in frame_batch.frozen_member_fits)
                        or frame_attempt.plan.frame_count!=self.prepared.output_slot_count
                        or frame_attempt.plan.prior_peak_temporary_bytes!=frame_batch.work.peak_temporary_byte_bound
                        or frame_attempt.plan.maximum_temporary_bytes!=frame_batch.budget.maximum_temporary_bytes
                        or self.work.common_h_composition_count!=frame_attempt.composition_attempt_count
                        or frame_attempt.common_output!=common
                        or frame_attempt.authority!=self.placement_competition.common_h_authority):
                    raise ValueError('Frame output attempt lost its complete source budget or actual common output')
                if common is not None and (common.photo_frame_cross!=frame_batch
                        or common.lane_id!=self.lane_id
                        or any(placement.sequence_fit!=self.prepared.phase_competition.best for placement in common.placements)):
                    raise ValueError('Frame common output changed its original retained phase or collection')
                recovery_source = independent_cross_recovery_source(qualification,
                    self.prepared.initial_cross_source_input,
                    source_output_count=frame_attempt.plan.source_frame_count)
                if common is not None and recovery_source is not None:
                    calibration = common.native_photo_height_calibration
                    sizing = common.native_photo_output_size_proof
                    if (calibration is not None and calibration.initial_source_geometry != recovery_source
                            or sizing is not None and sizing.physical_source_geometry != recovery_source
                            or common.source_scan_geometry != (
                                recovery_source if calibration is None else calibration.source_geometry)):
                        raise ValueError('Frame recovery borrowed its unqualified global Cross height')
                output_peak=(frame_attempt.plan.peak_temporary_byte_bound if frame_attempt.height_measurement_started
                             or frame_attempt.output_size_measurement_started
                             or frame_attempt.common_output is not None else 0)
                if self.work.peak_temporary_bytes<max(frame_batch.work.started_peak_temporary_byte_bound,output_peak,
                        frame_attempt.plan.support_connection_peak_temporary_byte_bound):
                    raise ValueError('Frame output work dropped a started metadata or output memory peak')
            elif frame_batch.complete or common is not None or self.work.common_h_composition_count:
                raise ValueError('Frame Cross collection has no matching complete output attempt')
        elif frame_attempt is not None:
            raise ValueError('Frame output attempt lost its original Cross collection')
        else:
            if self.work.common_h_composition_count:
                attempted = common_h_fit_members(self.prepared.cross_competition, self.prepared.cross_registration_work)
                if (attempted is None or len(attempted[0]) != self.work.common_h_composition_count
                        or self.prepared.phase_competition.status != PhaseFitStatus.RESOLVED):
                    raise ValueError("common H composition work lost its complete retained fit set")
            if common is not None:
                expected = common_h_fit_members(self.prepared.cross_competition, self.prepared.cross_registration_work)
                if (not isinstance(common, CommonHOutput) or common.lane_id != self.lane_id or expected is None
                        or tuple(p.cross_fit for p in common.placements) != expected[0]
                        or common.group_member_indices != expected[1]
                        or self.work.common_h_composition_count != len(common.placements)
                        or any(p.sequence_fit != self.prepared.phase_competition.best for p in common.placements)):
                    raise ValueError("common H output lost a retained interpretation or changed W ownership")
                coverage = membership_projection_coverage(
                    self.prepared.cross_registration_work.membership,
                    self.prepared.raw_cross_observations,
                    (*self.prepared.cross_input.top_bindings, *self.prepared.cross_input.bottom_bindings),
                )
                if self.placement_competition.common_h_authority.membership_coverage != coverage:
                    raise ValueError("common H authority changed the registered interpretation coverage")
        if self.selected_placement is not None and any(
            not work.qualification_complete for work in self.prepared.measurement_work.aggregate_edge_work
        ):
            raise ValueError("incomplete aggregate resolution cannot select a placement")
        if self.selected_placement is not None and any(
            item.broad_material_association is not None
            and item.broad_material_association.state == BroadAssociationState.BOUND_EXCEEDED
            for item in self.prepared.measurement_sets
        ):
            raise ValueError("incomplete broad association cannot select a placement")
        placements = self.placement_competition.placements
        if self.work.peak_temporary_bytes < self.prepared.cross_registration_work.membership_cache_peak_temporary_bytes:
            raise ValueError("placement work omitted the membership cache memory")
        if any(item.lane_id != self.lane_id for item in placements):
            raise ValueError("placement competition crosses lane authority")
        proposal = self.placement_proposal
        if proposal.lane_id != self.lane_id:
            raise ValueError("placement proposal crosses lane authority")
        placement_ids = {item.placement_id for item in placements}
        if proposal.placement_id not in ({None} | placement_ids):
            raise ValueError("placement proposal is outside its competition")
        alternatives = self.alternative_placement_proposals
        alternative_ids = tuple(identity for identity in (
            self.placement_competition.runner_up_placement_id,
            self.placement_competition.cross_runner_proposal_placement_id,
            self.placement_competition.conditional_proposal_placement_id,
        ) if identity is not None)
        if tuple(item.placement_id for item in alternatives) != alternative_ids or any(
            item.lane_id != self.lane_id for item in alternatives
        ):
            raise ValueError("alternative proposals must retain the runner and Cross proposals")
        cross_runner_id = self.placement_competition.cross_runner_proposal_placement_id
        if cross_runner_id is not None:
            cross_runner = next(item for item in placements if item.placement_id == cross_runner_id)
            if (cross_runner.sequence_fit != self.prepared.phase_competition.best
                    or cross_runner.cross_fit != self.prepared.cross_competition.runner_up):
                raise ValueError("Cross runner proposal changed its original phase or Cross fit")
        retained = tuple(
            item for item in (proposal, *alternatives)
            if item.placement_id is not None
        )
        retained_ids = tuple(item.placement_id for item in retained)
        if len(set(retained_ids)) != len(retained_ids) or set(retained_ids) != placement_ids:
            raise ValueError("each retained placement requires exactly one proposal")
        for item in retained:
            proposed = next(
                placement for placement in placements
                if placement.placement_id == item.placement_id
            )
            if item.state == TemplateProposalState.GENERATED and (
                len(item.output_footprints) != proposed.output_slot_count
                or any(output.envelope.lane_id != self.lane_id for output in item.output_footprints)
            ):
                raise ValueError("placement proposal does not cover its lane slots")
        if (
            self.work.proposal_projection_count != len(placements)
            or self.work.proposal_output_evaluation_count
            < sum(len(item.output_footprints) for item in retained)
            or self.work.proposal_output_evaluation_count
            > sum(item.output_slot_count for item in placements)
            or self.work.proposal_budget_evaluation_count
            != sum(len(item.direct_use_budget_assessments) for item in retained)
            or self.work.placement_feature_evaluation_count
            != len(placements) * len(PLACEMENT_FEATURE_DEFINITIONS)
        ):
            raise ValueError("retained proposal work exceeds its placement bounds")
        selected_id = self.placement_competition.selected_placement_id
        if not isinstance(
            self.calibrated_nominal_grid_authority,
            CalibratedNominalGridAuthority,
        ):
            raise TypeError("template reconstruction nominal Grid authority is invalid")
        if not isinstance(
            self.enclosing_support_aperture_authority,
            EnclosingSupportApertureAuthority,
        ):
            raise TypeError(
                "template reconstruction enclosing-support authority is invalid"
            )
        if (self.selected_placement is None) != (selected_id is None):
            raise ValueError("selected placement and competition state disagree")
        if self.selected_placement is not None and self.selected_placement.placement_id != selected_id:
            raise ValueError("selected placement is not competition winner")
        if self.selected_placement is not None and self.selected_placement is common_phase:
            if (common_phase.output_footprints != self.output_footprints
                    or common_phase.direct_use_budget_assessments != self.direct_use_budget_assessments):
                raise ValueError("selected common phase output changed its complete geometry or member budgets")
        elif isinstance(self.selected_placement, CommonHOutput):
            if (self.selected_placement != common or common.failure is not None
                    or common.output_footprints != self.output_footprints
                    or common.direct_use_budget_assessments != self.direct_use_budget_assessments):
                raise ValueError("selected common output changed its complete geometry or member budgets")
        elif self.selected_placement is not None and (
            proposal.state != TemplateProposalState.GENERATED
            or proposal.placement_id != selected_id
            or proposal.output_footprints != self.output_footprints
            or proposal.direct_use_budget_assessments != self.direct_use_budget_assessments
        ):
            raise ValueError("selected placement must reuse the primary proposal")
        if self.selected_placement is None:
            if (
                self.enclosing_support_aperture_authority.state
                != EvidenceState.NOT_APPLICABLE
            ):
                raise ValueError(
                    "unselected lane cannot expose support aperture authority"
                )
        elif (
            self.enclosing_support_aperture_authority
            != self.selected_placement.enclosing_support_aperture_authority
        ):
            raise ValueError(
                "selected placement changed support aperture authority"
            )
        if (self.holder_fill_assessment is None) != (self.selected_placement is None):
            raise ValueError("holder fill must describe exactly the selected placement")
        if self.holder_fill_assessment is not None and (
            self.holder_fill_assessment.outer.placement_id != selected_id
            or self.holder_fill_assessment.outer.lane_id != self.lane_id
        ):
            raise ValueError("holder fill does not belong to selected placement")
        if self.output_footprints:
            if self.selected_placement is None or len(self.output_footprints) != self.selected_placement.output_slot_count:
                raise ValueError("output footprints must cover the selected template slots")
            ordinals = tuple(
                item.lane_ordinal for item in self.output_footprints
            )
            if ordinals != tuple(range(1, len(ordinals) + 1)):
                raise ValueError("output footprint ordinals must be contiguous")
            if any(
                item.lane_id != self.lane_id
                for item in self.output_footprints
            ):
                raise ValueError("output footprint crosses lane authority")
            if len(self.direct_use_budget_assessments) != len(self.output_footprints):
                raise ValueError("every output footprint requires one direct-use assessment")
        elif self.direct_use_budget_assessments:
            raise ValueError("direct-use assessments require output footprints")
        if self.raster_exterior is not None and (self.terminal_composition is not None
                or self.raster_exterior.plan.lane_id != self.lane_id
                or self.work.peak_temporary_bytes < self.raster_exterior.peak_bytes):
            raise ValueError("raster exterior requires its original lane and work reservation")
        if self.terminal_composition is not None:
            from .native_terminal_balance import balance_registered_ends

            owner = (self.selected_placement if isinstance(self.selected_placement, CommonHOutput)
                     else self.placement_proposal)
            if (not self.output_footprints or self.selected_placement is common_phase
                    or self.prepared.phase_competition.status != PhaseFitStatus.RESOLVED
                    or not any(w.terminal_pair for w in self.terminal_composition.windows)
                    or self.terminal_composition != balance_registered_ends(
                        owner.composition, self.output_footprints, self.prepared)):
                raise ValueError("terminal composition must reproduce the selected registered pair")
        nominal_fit = (
            None
            if self.selected_placement is None or self.selected_placement is common_phase
            else self.selected_placement.sequence_fit.calibrated_nominal_grid_fit_state
        )
        nominal_authority = self.calibrated_nominal_grid_authority
        if nominal_fit is None:
            permitted = {
                EvidenceState.NOT_APPLICABLE,
                EvidenceState.UNAVAILABLE,
            }
            if self.selected_placement is None:
                permitted.add(EvidenceState.CONTRADICTED)
            if nominal_authority.state not in permitted:
                raise ValueError("direct placement cannot consume nominal Grid authority")
        elif (
            nominal_authority.state != EvidenceState.SUPPORTED
            or nominal_authority.placement_id != selected_id
            or nominal_authority.output_geometry_ids
            != tuple(item.geometry_id for item in self.output_footprints)
        ):
            raise ValueError("nominal Grid placement lacks selected-output authority")
        if any(not isinstance(item, ContentVetoFact) for item in self.content_veto_facts):
            raise TypeError("content veto ledger requires typed facts")
        centered = self.fixed_window_center_review
        if centered is not None:
            from .fixed_window_center_review import FixedWindowCenterReview
            from .fixed_window_center_context import build_fixed_window_center_review
            if (not isinstance(centered, FixedWindowCenterReview)
                    or centered.lane_id != self.lane_id
                    or self.selected_placement is not None
                    or centered != build_fixed_window_center_review(
                        self, source_output_count=centered.work.plan.frame_count)
                    or centered.peak_temporary_bytes > self.work.peak_temporary_bytes):
                raise ValueError('window Review changed its original primary or post-Gate resource context')


@dataclass(frozen=True)
class TemplateSourceSelection:
    """Source-level winner, shared W/H geometry, and runner metadata."""

    lane_ids: tuple[str, ...]
    selected_placement_ids: tuple[str | None, ...]
    shared_scan_geometry: SourceScanGeometry | None
    state: EvidenceState
    failure: DetectionFailureFact | None
    runner_up_placement_ids: tuple[str | None, ...] = ()

    def __post_init__(self) -> None:
        if not isinstance(self.state, EvidenceState):
            raise TypeError("source selection requires a typed state")
        if len(set(self.lane_ids)) != len(self.lane_ids):
            raise ValueError("source selection lane identities must be unique")
        if not self.lane_ids:
            if (
                self.state == EvidenceState.SUPPORTED
                or self.selected_placement_ids
                or self.runner_up_placement_ids
                or self.shared_scan_geometry is not None
                or not isinstance(self.failure, DetectionFailureFact)
            ):
                raise ValueError("empty source selection can only be unresolved")
            return
        if len(self.selected_placement_ids) != len(self.lane_ids):
            raise ValueError("source selection winners must cover every lane")
        runners = self.runner_up_placement_ids
        if runners and len(runners) != len(self.lane_ids):
            raise ValueError("source selection runners must cover every lane")
        if any(value is not None and not value for value in (*self.selected_placement_ids, *runners)):
            raise ValueError("source placement identities must not be empty")
        if runners and any(
            selected is not None and runner == selected
            for selected, runner in zip(self.selected_placement_ids, runners, strict=True)
        ):
            raise ValueError("source winner and runner must differ")
        supported = self.state == EvidenceState.SUPPORTED
        complete = all(value is not None for value in self.selected_placement_ids)
        if supported != (complete and self.shared_scan_geometry is not None):
            raise ValueError("source selection authority is incomplete")
        if supported:
            if self.failure is not None:
                raise ValueError("supported source selection has no failure")
        elif not isinstance(self.failure, DetectionFailureFact):
            raise ValueError("unsupported source selection requires a typed failure")


@dataclass(frozen=True)
class PhotoGeometryDetectionResult:
    """Pipeline result separating proposal, eligibility, and selected output."""

    resolved_output_slots: ResolvedOutputSlots | None
    lane_reconstructions: tuple[TemplateLaneReconstruction, ...]
    source_placement_proposal: TemplateSourceProposal
    source_placement_selection: TemplateSourceSelection
    output_slot_identities: tuple[OutputSlotIdentity, ...]
    assessment_facts: Mapping[str, TypedAssessment]
    complete_phase_validation_requested: bool = False
    source_composition: SourceComposition | None = field(init=False)

    def __post_init__(self) -> None:
        if type(self.complete_phase_validation_requested) is not bool:
            raise TypeError("complete phase validation request must be a bool")
        for lane in self.lane_reconstructions:
            phase = lane.prepared.phase_competition
            required = (self.complete_phase_validation_requested or lane.complete_phase_live_bytes is not None
                ) and phase.runner_up is not None and phase.status != PhaseFitStatus.RESOLVED
            if required != (lane.complete_phase_output is not None):
                raise ValueError("complete phase validation does not match its request and producer scope")
        lane_ids = tuple(item.lane_id for item in self.lane_reconstructions)
        if len(set(lane_ids)) != len(lane_ids):
            raise ValueError("detection result lane identities must be unique")
        source_parents = tuple(lane.prepared.source_scan_geometry for lane in self.lane_reconstructions)
        for lane in self.lane_reconstructions:
            qualification = lane.primary_output_qualification
            if qualification is not None and qualification.evidence is not None:
                reconciled = qualification.evidence.source_reconciliation
                if reconciled.lane_ids != lane_ids or reconciled.source_geometries != source_parents:
                    raise ValueError('current output source restriction omitted or changed a lane parent')
        if self.resolved_output_slots is not None:
            if len(self.output_slot_identities) != self.resolved_output_slots.output_slot_count:
                raise ValueError("resolved output slots require exact identities")
            expected_counts = self.resolved_output_slots.lane_output_slot_counts
            actual_counts = tuple(
                sum(1 for item in self.output_slot_identities if item.lane_id == lane_id)
                for lane_id in lane_ids
            )
            if actual_counts != expected_counts:
                raise ValueError("output identities disagree with lane slot counts")
            if any(lane.photo_frame_output_attempt is not None
                   and lane.photo_frame_output_attempt.plan.source_frame_count!=self.resolved_output_slots.output_slot_count
                   for lane in self.lane_reconstructions):
                raise ValueError('Frame output metrology changed the original complete source count')
        elif self.output_slot_identities:
            raise ValueError("unresolved output slots cannot have identities")
        if self.source_placement_selection.lane_ids != lane_ids:
            raise ValueError("source selection lane order disagrees with result")
        proposal = self.source_placement_proposal
        if proposal.lane_ids != lane_ids:
            raise ValueError("source proposal lane order disagrees with result")
        proposal_ids = tuple(
            item.source_proposal.placement_id
            if item.source_proposal.state == TemplateProposalState.GENERATED
            else None
            for item in self.lane_reconstructions
        )
        if proposal.placement_ids != proposal_ids:
            raise ValueError("source proposal disagrees with lane proposals")
        selected_ids = tuple(
            None
            if item.selected_placement is None
            else item.selected_placement.placement_id
            for item in self.lane_reconstructions
        )
        if selected_ids != self.source_placement_selection.selected_placement_ids:
            raise ValueError("source selection winners disagree with lane results")
        lane_supported = bool(lane_ids) and all(
            item.placement_competition.state == EvidenceState.SUPPORTED
            for item in self.lane_reconstructions
        )
        if lane_supported != (self.source_placement_selection.state == EvidenceState.SUPPORTED):
            raise ValueError("source and lane placement states disagree")
        if self.source_placement_selection.state == EvidenceState.SUPPORTED:
            shared = self.source_placement_selection.shared_scan_geometry
            assert shared is not None
            if any(
                item.selected_placement is None
                or item.selected_placement.source_scan_geometry != shared
                for item in self.lane_reconstructions
            ):
                raise ValueError("selected lanes disagree with shared source authority")
        if self.source_placement_selection.state != EvidenceState.SUPPORTED and any(
            item.output_footprints or item.direct_use_budget_assessments or item.selected_placement is not None
            for item in self.lane_reconstructions
        ):
            raise ValueError("unsupported source result cannot expose selected outputs")
        if not isinstance(self.assessment_facts, Mapping) or any(
            not isinstance(key, str) or not isinstance(value, TypedAssessment)
            for key, value in self.assessment_facts.items()
        ):
            raise TypeError("detection assessment facts must be typed")
        object.__setattr__(self, "assessment_facts", MappingProxyType(dict(self.assessment_facts)))
        object.__setattr__(self, "source_composition", compose_selected(self.lane_reconstructions))

    @property
    def output_footprints(self) -> tuple[DirectPhotoWindow, ...]:
        return () if self.source_composition is None else self.source_composition.windows

    @property
    def direct_use_budget_assessments(self) -> tuple[DirectUseBudgetAssessment, ...]:
        return tuple(
            assessment
            for lane in self.lane_reconstructions
            for assessment in lane.direct_use_budget_assessments
        )
