"""Validate an external current report at its trust boundary."""

from __future__ import annotations

import math
from contextvars import ContextVar
from dataclasses import fields, is_dataclass, replace
from enum import Enum
from functools import lru_cache
from statistics import median
from types import UnionType
from typing import Any, Union, get_args, get_origin, get_type_hints

from .common_output_validation import validate_common_h_output
from .photo_frame_report_validation import (
    photo_frame_output_source, read_photo_frame_output_records, read_photo_frame_registration_stage,
    validate_photo_frame_membership_initial_state, validate_photo_frame_report,
)
from x5crop.detection.gate_checks import DetectionFailureFact, GateGap
from x5crop.run_local_identity import source_identity_scope
from x5crop.detection.photo_geometry.template_photo_frame_collection import (
    PhotoFrameCrossCollection, PhotoFrameCrossRegistrationStage, PhotoFrameRegistrationCheckpoint,
)
from x5crop.detection.photo_geometry.template_photo_frame_output import PhotoFrameOutputPlan
from x5crop.detection.photo_geometry.template_runtime_model import TemplateMeasurementWorkReceipt
from x5crop.detection.photo_geometry.native_aperture_compartments import NativeApertureCompartmentEvidence
from x5crop.detection.photo_geometry.native_raster_guarded_partition import GuardedRasterOrdinalEvidence
from x5crop.detection.photo_geometry.native_compartment_work import NativeCompartmentWork
from x5crop.detection.photo_geometry.native_divider_ordinal import DividerOrdinalMeasurement
from x5crop.detection.photo_geometry.native_optical_aperture_ordinals import (
    OpticalApertureOrdinalRead, paired_terminal_stock_protections,
)
from x5crop.detection.photo_geometry.native_separator_face_extension import SeparatorFaceExtensionStage
from x5crop.detection.photo_geometry.native_stock_partition import NativeStockPartition
from x5crop.detection.photo_geometry.native_terminal_stock_faces import NativeTerminalStockFaces
from x5crop.detection.photo_geometry.native_single_aperture import SingleApertureEvidence
from x5crop.detection.photo_geometry.native_terminal_stock_protection import terminal_stock_protections
from x5crop.detection.photo_geometry.native_contact_separator import NativeContactSeparatorRead
from x5crop.detection.photo_geometry.template_phase_model import SourceFrameWidthTopologyAssessment
from x5crop.detection.photo_geometry.template_phase_membership import PhaseCompetitionScope
from x5crop.detection.photo_geometry.template_phase_output import CompletePhaseOutputProof
from x5crop.detection.photo_geometry.template_registration import (
    RegisteredCrossEvidence,
    cross_membership_storage_bound,
    cross_registration_retained_byte_bound,
    validate_global_cross_family_uses,
)
from x5crop.detection.source_core import SourceLaneEvidence
from x5crop.detection.photo_geometry.observation_types import BasicAxisProfile
from . import report_sequence_validation as sequence_validation
from . import report_value_validation as value_validation
from x5crop.detection.photo_geometry.template_measurement_plan_model import MAX_CROSS_PAIRS
from x5crop.detection.photo_geometry.template_measurement_plan import _bounds_for_lane
from x5crop.detection.photo_geometry.exterior_region_measurement import (
    ExteriorRegionAvailability, ExteriorRegionMeasurement,
)
from x5crop.detection.photo_geometry.template_common_output import (
    CommonHOutput, CommonHOutputAuthority, assess_common_h_output_authority,
    CompleteCrossHeightCalibration, complete_cross_height_calibration,
)
from x5crop.detection.photo_geometry.template_output import common_direct_use_budget_assessment
from x5crop.detection.photo_geometry.output_model import CommonOutputFootprint, OutputFootprint, fixed_output_coverage
from x5crop.detection.photo_geometry.template_holder_fill import HolderFillAssessment
from x5crop.detection.photo_geometry.template_model import TemplateSearchReceipt, TemplateSpec
from x5crop.detection.photo_geometry.source_geometry import SourceScanGeometry, SourceGeometryReconciliation
from x5crop.detection.photo_geometry.template_phase_review import (
    IndependentPhaseReview, IndependentPhaseReviewPortfolio,
    projection_input_review_capacity,
)
from x5crop.detection.photo_geometry.template_intrinsic_review_refit import (
    build_intrinsic_phase_refit,
)
from x5crop.detection.photo_geometry.template_projection_input_review import (
    ProjectionInputPhaseReviewDiagnostic,
    ProjectionInputPhaseRetention,
    select_projection_input_phase_retention,
)
from x5crop.detection.photo_geometry.template_source_clipped import SourceClippedPhaseDiagnostic
from x5crop.detection.photo_geometry.template_source_domain import PhaseSourceDomain
from x5crop.detection.photo_geometry.axis_layout import axis_interval
from x5crop.detection.evidence.scan_canvas import MatchedHolder

from x5crop.detection.candidate.assessment.model import CANDIDATE_GATE_CHECK_CODES
from x5crop.detection.decision.vocabulary import FINAL_REVIEW_REASONS
from x5crop.detection.output_deskew import DeskewSkipReason
from x5crop.detection.photo_geometry.coarse_strip_support import (
    CoarseSupportAuthority,
)
from x5crop.detection.photo_geometry.model import (
    BoundaryAxis,
    BoundaryRole,
    MINIMUM_INDEPENDENT_SUPPORT_REGIONS,
    PHOTO_BOUNDARY_MEASUREMENT_SPEC,
    QueryPurpose,
    REGISTERED_NORMALIZATION_REVISION,
    SPATIAL_SUPPORT_REGION_COUNT,
    independent_spatial_support_count,
)
from x5crop.detection.photo_geometry.template_acceptability_features import (
    PLACEMENT_FEATURE_DEFINITIONS,
    PLACEMENT_FEATURE_SCHEMA,
    PlacementAcceptabilityFeatures,
    PlacementFeature,
    PlacementFeatureMissingReason,
    PlacementFeatureUnit,
)
from x5crop.detection.photo_geometry.template_cross import calibrate_source_frame_height, fit_template_cross
from x5crop.detection.photo_geometry.template_aspect_ratio import apply_inferred_aperture_height
from x5crop.detection.photo_geometry.template_cross_model import (
    CrossBoundaryFamilyResolution,
    CrossBoundaryFamilyUse,
    CrossFailureKind,
    CrossFitStatus,
    CrossHeightInferenceBasis,
    CrossHeightProjectionBasis,
    CrossLineProjectionBasis,
    CrossLongitudinalProjectionBasis,
    CrossLongitudinalProjectionFailureKind,
    CrossRetainedProposalBasis,
    CrossFitCompetition, CrossRoleBinding, TemplateCrossInput,
    cross_role_authorized_by_measurement,
)
from x5crop.detection.photo_geometry.coherent_cross_roles import (
    CoherentCrossRoleSupport,
    CoherentCrossRoleWork,
)
from x5crop.detection.photo_geometry.template_terminal_review import TerminalFrameReview, terminal_review_order
from x5crop.detection.photo_geometry.template_terminal_sequence import (
    TerminalSequenceReview, sequence_review_cost, terminal_sequence_review,
)
from x5crop.detection.photo_geometry.template_source_clipped import clipped_grid_review
from x5crop.detection.photo_geometry.template_contact_gap_review import (
    ContactGapReview, competing_contacts, contact_gap_review, matches_gap_review,
)
from x5crop.detection.photo_geometry.template_phase_model import (
    PhaseFailureKind,
    PhaseFitStatus,
    PhaseRetainedProposalBasis,
    PhaseFitResult,
    TemplatePhaseInput,
)
from x5crop.detection.photo_geometry.template_nominal_grid_model import (
    nominal_grid_shared_anchor_roles,
)
from x5crop.detection.photo_geometry.template_placement import (
    compile_cross_support_domains_px,
    FormatPlacement,
)
from x5crop.detection.photo_geometry.template_registration import (
    CrossRegistrationWorkReceipt,
    complete_family_evaluations,
    validate_cross_family_provenance,
    validate_membership_registration,
    cross_membership_parents,
    membership_projection_coverage, project_cross_solver_bindings, source_cross_fit_pool_sizes,
)
from x5crop.detection.photo_geometry.template_family_membership import (
    MAXIMUM_MEMBERSHIP_VISITS, MembershipAtom, MembershipTransition, enumerate_membership_scope,
)
from x5crop.detection.photo_geometry.line_observations import (
    CompleteTransitionLineEvaluation,
    ConstrainedLineFitReceipt,
    RobustLineFitReceipt,
    PhotoBoundaryObservation,
)
from x5crop.domain import Box, EvidenceState, FiniteInterval, ObservationId, PositiveInterval, WorkspaceExtent
from x5crop.detection.photo_geometry.broad_material_association import (
    BroadAssociationResult, BroadAssociationState,
    associate_registered_broad_material,
    broad_family_sources_supported,
)
from x5crop.detection.photo_geometry.measurement_model import (
    PhotoBoundaryCoverageReceipt, PhotoBoundaryMeasurementQuery,
    PhotoBoundaryMeasurementSet, BroadMaterialTraceObservation,
)
from x5crop.detection.photo_geometry.observation_types import (
    AggregateEdgeResolution, BoundaryEdgeObservation, SeparatorBandObservation,
)
from x5crop.detection.photo_geometry.separator_observations import NativeSeparatorCoreWork
from x5crop.detection.photo_geometry.aggregate_edge_work import (
    AggregateEdgeWork, AggregateEdgeWorkFailure,
    aggregate_edge_retained_byte_bound, aggregate_edge_value_visit_bound,
    validate_aggregate_edge_work_stages,
)
from x5crop.detection.photo_geometry.template_adjacency_topology import (
    AdjacencyContinuityObservation, observe_adjacency_continuity,
    assess_phase_candidate_adjacency, PhaseCandidateAdjacencyAssessment,
)
from x5crop.detection.photo_geometry.template_frame_width import (
    SourceFrameWidthAuthority, apply_correlated_frame_width_inference, apply_placement_source_frame_width,
)
from x5crop.detection.photo_geometry.outer_material import OuterMaterialBoundaryObservation
from x5crop.detection.photo_geometry.template_adjacency_coverage import AdjacencyObservationCoverage
from x5crop.detection.photo_geometry.template_overlap import OverlapEdgePairObservation
from x5crop.detection.photo_geometry.separator_material import classify_separator_material_region
from x5crop.detection.photo_geometry.coarse_strip_support import CoarseStripSupport
from x5crop.detection.photo_geometry.coarse_enclosing_support import observe_coarse_broad_side_facts
from x5crop.detection.photo_geometry.template_coarse_sides import coarse_enclosing_binding, register_coarse_side_facts, close_coarse_side_bindings
from x5crop.detection.photo_geometry.template_measurement_plan_model import MAX_CROSS_FITTED_OBSERVATIONS, MAX_CROSS_REGISTERED_RUNS_PER_ROLE
from x5crop.detection.photo_geometry.broad_material_transition_measurement import broad_material_trace_support_qualified
from x5crop.detection.photo_geometry.registered_measurement import registered_baseline_query_groups
from x5crop.detection.photo_geometry.robust_line_fit import (
    LINE_REGION_ARITHMETIC_EPSILON_PX,
    physical_line_region,
)
from x5crop.report.read_models import typed_read_model
from x5crop.geometry.affine import AffineCoordinateTransform
from x5crop.geometry.convex import mapped_half_open_box
from x5crop.io.orientation import orientation_mapping
from x5crop.report.identity import REPORT_SCHEMA_ID, REPORT_SCHEMA_REVISION
from .coherent_cross_validation import validate_coherent_cross_registration


CURRENT_REPORT_SECTIONS = (
    "schema_id",
    "schema_revision",
    "detail_level",
    "script_version",
    "source",
    "input",
    "configuration",
    "measurement",
    "photo_geometry",
    "candidate_gate",
    "decision",
    "output",
    "runtime_identity",
    "development",
)

_MEASUREMENT_WORK_FIELDS = frozenset(
    field.name for field in fields(TemplateMeasurementWorkReceipt)
)

_AUTHORITY_SIDES = ("left", "top", "right", "bottom")
_FAILURE_FIELDS = {
    "gap",
    "recovery",
    "minimum_missing_fact",
    "recommended_action",
    "detail",
}
_PLACEMENT_PROPOSAL_FIELDS = {
    "lane_id",
    "state",
    "placement_id",
    "output_footprints",
    "direct_use_budget_assessments",
    "acceptability_features",
    "failure",
}
_SOURCE_PROPOSAL_FIELDS = {
    "lane_ids",
    "placement_ids",
    "state",
    "failure",
}
_DESKEW_SKIP_REASONS = tuple(item.value for item in DeskewSkipReason)
_PHASE_FAILURE_KINDS = {None, *(item.value for item in PhaseFailureKind)}
_PHASE_STATUSES = {item.value for item in PhaseFitStatus}
_PHASE_RETAINED_PROPOSAL_BASES = {
    item.value for item in PhaseRetainedProposalBasis
}
_CROSS_HEIGHT_INFERENCE_BASES = {
    None,
    *(item.value for item in CrossHeightInferenceBasis),
}
_CROSS_HEIGHT_PROJECTION_BASES = {
    None,
    *(item.value for item in CrossHeightProjectionBasis),
}
_CROSS_LINE_PROJECTION_BASES = {
    None,
    *(item.value for item in CrossLineProjectionBasis),
}
_CROSS_FAILURE_KINDS = {None, *(item.value for item in CrossFailureKind)}
_CROSS_STATUSES = {item.value for item in CrossFitStatus}
_CROSS_RETAINED_PROPOSAL_BASES = {
    item.value for item in CrossRetainedProposalBasis
}
_CROSS_LONGITUDINAL_PROJECTION_FIELDS = {
    "authority_id",
    "state",
    "template_domain_count",
    "required_independent_domain_count",
    "candidate_support_domains_px",
    "supported_domain_ordinals_by_candidate",
    "template_extent_bracketed",
    "supporting_observation_ids",
    "basis",
    "failure_kind",
}
_OBSERVED_DESKEW_SKIP_REASONS = {
    DeskewSkipReason.ROTATION_NOT_NEEDED.value,
    DeskewSkipReason.ROTATION_EXCEEDS_CLEANUP_LIMIT.value,
}
_COARSE_SUPPORT_AUTHORITIES = {
    item.value for item in CoarseSupportAuthority
}
_SHORT_AXIS_COARSE_SUPPORT_AUTHORITIES = (
    _COARSE_SUPPORT_AUTHORITIES
    - {CoarseSupportAuthority.HOLDER_SLOT_SUBSET_CONSERVATIVE.value}
)
_TEMPLATE_ALIGNMENT_FIELDS = {
    "path",
    "pattern",
    "absolute_phase_px",
    "canonical_pitch_px",
    "pitch_delta_from_compiled_center_px",
    "maximum_absolute_role_residual_px",
    "adjacency_relations",
    "global_lattice_authority",
    "calibrated_nominal_grid_evidence",
    "adjacency_observation_coverage",
    "adjacency_continuity_observations",
    "direct_role_binding_authority",
    "outer_frame_observation_authority",
    "frame_width_inference",
    "unbound_direct_observation_count",
    "unresolved_reason",
}
_APERTURE_ASPECT_RATIO_FIELDS = {
    "authority_id",
    "state",
    "calibration_id",
    "axis_guard_calibration_id",
    "raw_width_over_height",
    "guarded_width_over_height",
    "width_guard_mm",
    "height_guard_mm",
    "width_guard_ratio",
    "height_guard_ratio",
    "scale_height_over_width",
    "source_width_px",
    "inferred_height_px",
    "effective_height_px",
    "canonical_height_px",
    "width_observation_ids",
    "width_authority_basis",
    "failure_kind",
    "failure_detail",
    "consumed_for_cross_inference",
    "blocks_cross_resolution",
    "direct_height_px",
    "correlated_inference",
    "independent_constraint_rank",
}
_ENCLOSING_SUPPORT_APERTURE_AUTHORITY_FIELDS = {
    "authority_id",
    "state",
    "calibration_id",
    "calibration_cohort_sha256",
    "calibration_observation_set_sha256",
    "eligibility_revision",
    "support_observation_ids",
    "support_span_px",
    "canonical_height_px",
    "calibrated_center_offset_ratio",
    "calibrated_center_offset_px",
    "physical_center_offset_px",
    "effective_center_offset_px",
    "failure_kind",
    "failure_detail",
    "correlated_inference",
    "independent_constraint_rank",
}

_NOMINAL_GRID_EVIDENCE_FIELDS = {
    "evidence_id",
    "state",
    "prior_id",
    "phase_anchor_role_indices",
    "phase_anchor_observation_ids",
    "inferred_adjacency_ordinals",
    "unobserved_frame_ordinals",
    "covering_query_ids",
    "failure_kind",
    "reason",
}
_NOMINAL_GRID_AUTHORITY_FIELDS = {
    "authority_id",
    "state",
    "evidence_id",
    "placement_id",
    "output_geometry_ids",
    "failure_kind",
    "reason",
}
_NOMINAL_GRID_FAILURE_KINDS = {
    "calibrated_nominal_grid_authority_unavailable",
    "nominal_grid_phase_anchor_unavailable",
    "adjacency_observation_coverage_incomplete",
    "nominal_grid_counterevidence",
    "output_footprint_unavailable",
}


def _constraint_rank(rows: list[list[float]]) -> int:
    matrix = [list(map(float, row)) for row in rows]
    rank = 0
    for column in range(3):
        pivot = next(
            (
                index
                for index in range(rank, len(matrix))
                if abs(matrix[index][column]) > 1.0e-12
            ),
            None,
        )
        if pivot is None:
            continue
        matrix[rank], matrix[pivot] = matrix[pivot], matrix[rank]
        divisor = matrix[rank][column]
        matrix[rank] = [value / divisor for value in matrix[rank]]
        for index, row in enumerate(matrix):
            if index == rank or abs(row[column]) <= 1.0e-12:
                continue
            factor = row[column]
            matrix[index] = [
                value - factor * pivot_value
                for value, pivot_value in zip(
                    row,
                    matrix[rank],
                    strict=True,
                )
            ]
        rank += 1
        if rank == 3:
            break
    return rank


def _validate_global_lattice_authority(value: object) -> None:
    if value is None:
        return
    if not isinstance(value, dict) or set(value) != {
        "state",
        "direct_role_constraint_rank",
        "joint_constraint_rank",
        "constraints",
        "role_observation_ids",
        "registered_evidence",
        "basis",
        "reason",
    }:
        raise ValueError("global lattice authority summary is invalid")
    constraints = value["constraints"]
    evidence = value["registered_evidence"]
    if (
        not isinstance(constraints, list)
        or not isinstance(evidence, dict)
        or set(evidence)
        != {
            "phase_observation_ids",
            "frame_width_observation_ids",
            "pitch_observation_ids",
        }
        or any(not value_validation._valid_ids(evidence[key]) for key in evidence)
        or not value_validation._valid_ids(value["role_observation_ids"])
    ):
        raise ValueError("global lattice provenance summary is invalid")
    allowed_kinds = {
        "direct_role_coordinate",
        "absolute_phase",
        "frame_width",
        "source_pitch",
    }
    rows: list[list[float]] = []
    direct_rows: list[list[float]] = []
    direct_ids: list[str] = []
    constraint_ids: list[str] = []
    for constraint in constraints:
        if (
            not isinstance(constraint, dict)
            or set(constraint)
            != {
                "constraint_id",
                "kind",
                "coefficients",
                "observation_ids",
                "role_index",
                "value_interval_px",
            }
            or not isinstance(constraint["constraint_id"], str)
            or not constraint["constraint_id"]
            or constraint["kind"] not in allowed_kinds
            or not isinstance(constraint["coefficients"], list)
            or len(constraint["coefficients"]) != 3
            or any(
                not value_validation._finite_number(item)
                for item in constraint["coefficients"]
            )
            or not any(
                abs(float(item)) > 1.0e-12
                for item in constraint["coefficients"]
            )
            or not value_validation._valid_ids(
                constraint["observation_ids"],
                allow_empty=False,
            )
            or (
                constraint["kind"] == "direct_role_coordinate"
                and (
                    not isinstance(constraint["role_index"], int)
                    or constraint["role_index"] < 0
                    or not value_validation._valid_interval(constraint["value_interval_px"])
                )
            )
            or (
                constraint["kind"] == "absolute_phase"
                and (
                    constraint["role_index"] is not None
                    or not value_validation._valid_interval(constraint["value_interval_px"])
                )
            )
            or (
                constraint["kind"] in {"frame_width", "source_pitch"}
                and (
                    constraint["role_index"] is not None
                    or constraint["value_interval_px"] is not None
                )
            )
        ):
            raise ValueError("global lattice constraint summary is invalid")
        constraint_ids.append(constraint["constraint_id"])
        rows.append(constraint["coefficients"])
        if constraint["kind"] == "direct_role_coordinate":
            direct_rows.append(constraint["coefficients"])
            direct_ids.extend(constraint["observation_ids"])
    direct_rank = value["direct_role_constraint_rank"]
    joint_rank = value["joint_constraint_rank"]
    supported = value["state"] == "supported"
    if (
        len(set(constraint_ids)) != len(constraint_ids)
        or direct_ids != value["role_observation_ids"]
        or not isinstance(direct_rank, int)
        or not isinstance(joint_rank, int)
        or direct_rank != _constraint_rank(direct_rows)
        or joint_rank != _constraint_rank(rows)
        or not 0 <= direct_rank <= joint_rank <= 3
        or value["state"] not in {"supported", "unavailable"}
        or supported != (joint_rank == 3)
        or supported
        != (
            value["basis"]
            in {
                "direct_role_system",
                "complementary_direct_evidence",
            }
        )
        or supported != (value["reason"] is None)
    ):
        raise ValueError("global lattice closure summary is invalid")


def _validate_nominal_grid_evidence(value: object, *, relations: list[dict]) -> None:
    if value is None:
        return
    if (
        not isinstance(value, dict)
        or set(value) != _NOMINAL_GRID_EVIDENCE_FIELDS
        or value["state"] not in {"supported", "unavailable", "contradicted"}
        or not isinstance(value["evidence_id"], str)
        or not value["evidence_id"]
        or not isinstance(value["prior_id"], str)
        or not value["prior_id"]
        or not isinstance(value["phase_anchor_observation_ids"], list)
        or not value["phase_anchor_observation_ids"]
        or any(not isinstance(identity, str) or not identity
               for identity in value["phase_anchor_observation_ids"])
        or not value_validation._valid_ids(value["covering_query_ids"])
        or not isinstance(value["phase_anchor_role_indices"], list)
        or not isinstance(value["inferred_adjacency_ordinals"], list)
        or not isinstance(value["unobserved_frame_ordinals"], list)
        or value["phase_anchor_role_indices"]
        != sorted(set(value["phase_anchor_role_indices"]))
        or value["inferred_adjacency_ordinals"]
        != sorted(set(value["inferred_adjacency_ordinals"]))
        or value["unobserved_frame_ordinals"]
        != sorted(set(value["unobserved_frame_ordinals"]))
        or len(value["phase_anchor_role_indices"])
        != len(value["phase_anchor_observation_ids"])
    ):
        raise ValueError("calibrated nominal Grid evidence summary is invalid")
    shared_anchors = nominal_grid_shared_anchor_roles(
        tuple(value["phase_anchor_role_indices"]),
        tuple(ObservationId(identity) for identity in value["phase_anchor_observation_ids"]),
    )
    for identity, indices in shared_anchors:
        if not any(
            relation["kind"] == "contact"
            and relation["relation_ordinal"] == indices[1] // 2
            and relation["shared_edge_observation_id"] == identity
            for relation in relations
        ):
            raise ValueError("nominal Grid evidence shared anchor lost its contact")
    supported = value["state"] == "supported"
    failed = value["state"] in {"unavailable", "contradicted"}
    if (
        any(
            not isinstance(index, int) or index < 0
            for index in value["phase_anchor_role_indices"]
        )
        or any(
            not isinstance(ordinal, int) or ordinal <= 0
            for ordinal in value["inferred_adjacency_ordinals"]
        )
        or any(
            not isinstance(ordinal, int) or ordinal <= 0
            for ordinal in value["unobserved_frame_ordinals"]
        )
        or supported
        != (value["failure_kind"] is None and value["reason"] is None)
        or failed
        != (
            value["failure_kind"] in _NOMINAL_GRID_FAILURE_KINDS
            and isinstance(value["reason"], str)
            and bool(value["reason"])
        )
    ):
        raise ValueError("calibrated nominal Grid evidence state is invalid")


def _validate_nominal_grid_authority(
    value: object,
    *,
    selected_placement_id: object,
    output_geometry_ids: set[str],
) -> None:
    if (
        not isinstance(value, dict)
        or set(value) != _NOMINAL_GRID_AUTHORITY_FIELDS
        or value["state"]
        not in {"supported", "unavailable", "contradicted", "not_applicable"}
        or not isinstance(value["authority_id"], str)
        or not value["authority_id"]
        or not value_validation._valid_ids(value["output_geometry_ids"])
    ):
        raise ValueError("calibrated nominal Grid authority summary is invalid")
    state = value["state"]
    supported = state == "supported"
    not_applicable = state == "not_applicable"
    failed = state in {"unavailable", "contradicted"}
    if (
        supported
        != (
            isinstance(value["evidence_id"], str)
            and bool(value["evidence_id"])
            and value["placement_id"] == selected_placement_id
            and set(value["output_geometry_ids"]) == output_geometry_ids
            and bool(output_geometry_ids)
            and value["failure_kind"] is None
            and value["reason"] is None
        )
        or not_applicable
        != (
            value["evidence_id"] is None
            and value["placement_id"] is None
            and not value["output_geometry_ids"]
            and value["failure_kind"] is None
            and value["reason"] is None
        )
        or failed
        != (
            isinstance(value["evidence_id"], str)
            and bool(value["evidence_id"])
            and (
                value["placement_id"] is None
                or isinstance(value["placement_id"], str)
                and bool(value["placement_id"])
            )
            and value["failure_kind"] in _NOMINAL_GRID_FAILURE_KINDS
            and isinstance(value["reason"], str)
            and bool(value["reason"])
        )
    ):
        raise ValueError("calibrated nominal Grid authority state is invalid")


def _validate_enclosing_support_aperture_authority(
    value: object,
) -> None:
    if (
        not isinstance(value, dict)
        or set(value) != _ENCLOSING_SUPPORT_APERTURE_AUTHORITY_FIELDS
        or not isinstance(value["authority_id"], str)
        or not value["authority_id"]
        or value["state"]
        not in {"supported", "not_applicable", "unavailable", "contradicted"}
        or not isinstance(value["support_observation_ids"], list)
        or len(set(value["support_observation_ids"]))
        != len(value["support_observation_ids"])
        or value["correlated_inference"] is not True
        or value["independent_constraint_rank"] != 0
    ):
        raise ValueError("enclosing-support aperture authority is invalid")
    optional = (
        "calibration_id",
        "calibration_cohort_sha256",
        "calibration_observation_set_sha256",
        "eligibility_revision",
        "support_span_px",
        "canonical_height_px",
        "calibrated_center_offset_ratio",
        "calibrated_center_offset_px",
        "physical_center_offset_px",
        "effective_center_offset_px",
    )
    if value["state"] == "not_applicable":
        if (
            any(value[key] is not None for key in optional)
            or value["support_observation_ids"]
            or value["failure_kind"] is not None
            or value["failure_detail"] is not None
        ):
            raise ValueError(
                "non-enclosing output carries aperture authority"
            )
        return
    support_span = value["support_span_px"]
    height = value["canonical_height_px"]
    if (
        len(value["support_observation_ids"]) < 2
        or not value_validation._valid_interval(support_span)
        or not value_validation._finite_number(height)
        or float(height) <= 0.0
        or float(support_span["minimum"]) <= float(height)
        or not value_validation._valid_interval(value["physical_center_offset_px"])
    ):
        raise ValueError("enclosing-support physical authority is invalid")
    if value["state"] == "unavailable":
        if (
            any(
                value[key] is not None
                for key in (
                    "calibration_id",
                    "calibration_cohort_sha256",
                    "calibration_observation_set_sha256",
                    "eligibility_revision",
                    "calibrated_center_offset_ratio",
                    "calibrated_center_offset_px",
                    "effective_center_offset_px",
                )
            )
            or value["failure_kind"]
            != "enclosing_support_aperture_calibration_unavailable"
            or not isinstance(value["failure_detail"], str)
            or not value["failure_detail"]
        ):
            raise ValueError(
                "unavailable enclosing-support calibration is invalid"
            )
        return
    if (
        not isinstance(value["calibration_id"], str)
        or not value["calibration_id"]
        or not isinstance(value["calibration_cohort_sha256"], str)
        or len(value["calibration_cohort_sha256"]) != 64
        or any(
            character not in "0123456789abcdef"
            for character in value["calibration_cohort_sha256"]
        )
        or not isinstance(
            value["calibration_observation_set_sha256"], str
        )
        or len(value["calibration_observation_set_sha256"]) != 64
        or any(
            character not in "0123456789abcdef"
            for character in value["calibration_observation_set_sha256"]
        )
        or not isinstance(value["eligibility_revision"], str)
        or not value["eligibility_revision"]
        or not value_validation._valid_interval(value["calibrated_center_offset_ratio"])
        or not value_validation._valid_interval(value["calibrated_center_offset_px"])
    ):
        raise ValueError(
            "enclosing-support aperture calibration provenance is invalid"
        )
    if value["state"] == "supported":
        if (
            not value_validation._valid_interval(value["effective_center_offset_px"])
            or value["failure_kind"] is not None
            or value["failure_detail"] is not None
        ):
            raise ValueError(
                "supported enclosing-support aperture authority is invalid"
            )
    elif (
        value["effective_center_offset_px"] is not None
        or value["failure_kind"]
        != "enclosing_support_aperture_center_conflict"
        or not isinstance(value["failure_detail"], str)
        or not value["failure_detail"]
    ):
        raise ValueError(
            "contradicted enclosing-support aperture authority is invalid"
        )


def _validate_sequence_physical_line_regions(
    lane: dict[str, Any], queries: list[dict[str, Any]],
    *, native_compartment=None, optical_ordinals=None, single_aperture=None,
) -> None:
    """Rebuild joint line states from the same registered raw family."""

    transitions: dict[str, dict[str, Any]] = {}
    scales = {q['query']['query_id']:q['query']['boundary_axis_scale_px_per_mm']['maximum'] for q in queries}
    broad_trace_lattices: dict[str, tuple[int, ...]] = {}
    broad_paths: dict[str, tuple[frozenset[str], ...]] = {}
    for query in queries:
        if query["query"]["lane_id"] != lane["lane_id"]:
            continue
        for field in ("transitions", "cross_height_transitions", "broad_material_transitions"):
            for transition in query[field]:
                identity = transition["transition_id"]
                if identity in transitions and transitions[identity] != transition:
                    raise ValueError("sequence raw transition identity is inconsistent")
                transitions[identity] = transition
                if field == "broad_material_transitions":
                    broad_trace_lattices[identity] = tuple(query["query"]["trace_positions_px"])
                    association = query["broad_material_association"]
                    broad_paths[identity] = tuple(frozenset(path) for path in association["paths"])
    maximum_slope = math.tan(math.radians(
        PHOTO_BOUNDARY_MEASUREMENT_SPEC.maximum_measurable_line_angle_degrees
    ))
    broad_region_sources = []
    for region in lane["observations"]["broad_material_transition_regions"]:
        ids = region["transition_ids"]
        if (not ids or not any(frozenset(ids) == path for path in broad_paths.get(ids[0], ()))
                or not broad_material_trace_support_qualified(
                    broad_trace_lattices[ids[0]],
                    tuple(transitions[identity]["trace_coordinate_px"] for identity in ids))):
            raise ValueError("broad material region leaves its complete association")
        broad_region_sources.append(frozenset(ids))
    optical_positions = {} if optical_ordinals is None else optical_ordinals.positions_by_transition
    if single_aperture is not None:
        optical_positions.update(single_aperture.positions_by_transition)
    for field in ("sequence_edges", "cross_height_edges", "broad_material_edges"):
        for edge in lane["observations"][field]:
            if "physical_line_region" not in edge:
                raise ValueError("sequence edge lacks its physical line state")
            if field == "broad_material_edges":
                ids = edge["transition_ids"]
                lattices = {broad_trace_lattices.get(identity) for identity in ids}
                if (
                    not ids or len(set(ids)) != len(ids)
                    or len(set(edge["trace_coordinates_px"])) != len(ids)
                    or None in lattices or len(lattices) != 1
                    or len({transitions[identity]["query_id"] for identity in ids}) != 1
                    or [transitions[identity]["trace_coordinate_px"] for identity in ids]
                    != edge["trace_coordinates_px"]
                    or not broad_material_trace_support_qualified(
                        next(iter(lattices)), tuple(edge["trace_coordinates_px"]),
                    )
                    or len({transitions[identity]["polarity"] for identity in ids}) != 1
                    or len({transitions[identity]["background_side"] for identity in ids}) != 1
                ):
                    raise ValueError("broad material edge lost its actual regional majority")
                if not broad_family_sources_supported(ids, broad_paths.get(ids[0], ()), broad_region_sources):
                    raise ValueError("broad material family lost its complete source regions")
            region = edge["physical_line_region"]
            if edge["canonical_direction_degrees"] is None:
                if region is not None:
                    raise ValueError("undirected sequence edge cannot regain a physical line")
                continue
            identities = edge["transition_ids"]
            if not identities or len(set(identities)) != len(identities):
                raise ValueError("physical line has invalid transition identities")
            trace_intervals: list[tuple[float, FiniteInterval]] = []
            for identity in identities:
                transition = transitions.get(identity)
                if (transition is None and native_compartment is not None
                        and edge["measurement_basis"] == "native_film_material"
                        and identity.startswith("native-film-material-trace:")):
                    native = native_compartment.positions_by_transition.get(identity)
                    if native is not None:
                        trace_intervals.append((float(native[0]), native[1]))
                        continue
                if transition is None and edge["measurement_basis"]=="native_film_material":
                    native = optical_positions.get(identity)
                    if native is not None:
                        trace_intervals.append((float(native[0]),native[1]))
                        continue
                if transition is None or not value_validation._valid_interval(transition["physical_position_interval_px"]):
                    raise ValueError("physical line leaves its registered transition family")
                interval = transition["physical_position_interval_px"]
                trace_intervals.append((
                    float(transition["trace_coordinate_px"]),
                    FiniteInterval(interval["minimum"], interval["maximum"]),
                ))
            if [trace for trace, _ in trace_intervals] != edge["trace_coordinates_px"]:
                raise ValueError("physical line trace provenance changed")
            expected = physical_line_region(
                tuple(trace_intervals), maximum_slope, edge["reference_trace_px"],
            )
            if expected is None or typed_read_model(expected) != region:
                raise ValueError("physical line region changed the raw joint feasible set")
            if edge['measurement_basis'] in {'direct_trace','direct_with_aggregate'}:
                protection = edge['position_protection_interval_px']
                if protection is None:
                    raise ValueError('native Sequence line lost its original position protection')
                center = edge['canonical_position_px']
                slope = -math.tan(math.radians(edge['canonical_direction_degrees']))
                fit = edge['fit_position_interval_px']
                uncertainty = max(center-fit['minimum'],fit['maximum']-center)
                local = max(abs(transitions[i]['canonical_coordinate_px']-(center+slope*(
                    transitions[i]['trace_coordinate_px']-edge['reference_trace_px'])))
                    +(transitions[i]['localization_interval_px']['maximum']-transitions[i]['localization_interval_px']['minimum'])/2
                    for i in identities)
                uncertainty = max(uncertainty,local+PHOTO_BOUNDARY_MEASUREMENT_SPEC.line_connection_allowance_px(
                    scales[transitions[identities[0]]['query_id']]))
                if not (math.isclose(protection['minimum'],center-uncertainty,rel_tol=0.,abs_tol=1.e-9)
                        and math.isclose(protection['maximum'],center+uncertainty,rel_tol=0.,abs_tol=1.e-9)):
                    raise ValueError('native Sequence line changed its residual/localization protection')
            projection = expected.project(edge["reference_trace_px"])
            if not all(value_validation._interval_contains(edge["full_position_interval_px"], value)
                       for value in (projection.minimum, projection.maximum)):
                raise ValueError("sequence full position discards a physical line state")


def _validate_separator_material_states(values: list[dict[str, Any]]) -> None:
    """Recheck material authority from recorded intervals, not a state label."""

    bands = tuple(_read_common_proof(value, SeparatorBandObservation) for value in values)
    if len({band.observation_id for band in bands}) != len(bands):
        raise ValueError("separator material observations must be unique")
    for band in bands:
        for region in band.material_regions:
            if region.state != classify_separator_material_region(
                region.material_contrast_interval, region.core_texture_interval,
            ):
                raise ValueError("separator material state contradicts its measured intervals")
        for field in ("material_contrast_interval", "core_texture_interval"):
            intervals = tuple(getattr(region, field) for region in band.material_regions)
            if getattr(band, field) != FiniteInterval(
                min(interval.minimum for interval in intervals),
                max(interval.maximum for interval in intervals),
            ):
                raise ValueError("separator material summary changed its regional envelope")


def _validate_sequence_output_line_provenance(lane: dict[str, Any]) -> None:
    """Output protection consumes the registered line, with one named W shift."""
    observations = {
        edge["observation_id"]: edge
        for field in ("sequence_edges", "cross_height_edges", "broad_material_edges")
        for edge in lane["observations"][field]
    }

    def validate_fit(fit: dict[str, Any]) -> None:
        for binding in fit["role_bindings"]:
            if binding is None:
                continue
            edge = observations.get(binding["observation_id"])
            if edge is None:
                raise ValueError("sequence output line lost its registered observation")
            expected = None if edge["fit_direction_interval_degrees"] is None else {
                "observation_id": edge["observation_id"],
                "reference_trace_px": edge["reference_trace_px"],
                "fit_position_interval_px": edge["fit_position_interval_px"],
                "fit_direction_interval_degrees": edge["fit_direction_interval_degrees"],
                "physical_line_region": edge["physical_line_region"],
                "physical_position_offset_px": {"minimum": 0.0, "maximum": 0.0},
                "sequence_connection_constraint": edge["sequence_connection_constraint"],
            }
            if binding.get("line_evidence") != expected:
                raise ValueError("sequence output line changed its registered physical family")

    phase = lane["phase_competition"]
    for fit in (phase["best"], phase["runner_up"]):
        if fit is not None:
            validate_fit(fit)
    placements = dict()
    common = lane["common_h_output"]
    for placement in (*lane["placement_competition"]["placements"],
                      *(() if common is None else common["placements"])):
        identity = placement["placement_id"]
        if identity in placements and placements[identity] != placement:
            raise ValueError("common H member changed a retained native placement")
        placements[identity] = placement
    for placement in placements.values():
        fit = placement["sequence_fit"]
        validate_fit(fit)
        bindings = fit["role_bindings"]
        width = fit["pitch_fit"]["frame_width_px"]
        direction = fit["template"]["direction"]
        for ordinal, frame in enumerate(placement["frames"]):
            for index, role in enumerate(("start", "end")):
                binding = bindings[2 * ordinal + index]
                inferred = binding is None
                if inferred:
                    binding = bindings[2 * ordinal + 1 - index]
                expected = None if binding is None else binding["line_evidence"]
                if expected is not None and inferred:
                    sign = direction if role == "end" else -direction
                    shifts = (sign * width["minimum"], sign * width["maximum"])
                    expected = dict(expected)
                    for field in ("fit_position_interval_px", "physical_position_offset_px"):
                        interval = expected[field]
                        expected[field] = {
                            "minimum": interval["minimum"] + min(shifts),
                            "maximum": interval["maximum"] + max(shifts),
                        }
                boundary = frame[role]
                if (
                    "line_evidence" not in boundary
                    or "local_outward_departure_px" in boundary
                    or boundary["line_evidence"] != expected
                ):
                    raise ValueError("frame protection lost its native line or counted W twice")
            if any(frame[role].get("line_evidence") is not None for role in ("top", "bottom")):
                raise ValueError("cross output boundary acquired sequence line evidence")


def _validate_cross_direct_support_regions(lane: dict[str, Any]) -> None:
    """Check original per-line support independently of selected-domain counts."""

    support = lane.get("cross_direct_support_regions")
    authority = lane.get("cross_longitudinal_projection_authority")
    expected_count = (
        0 if authority is None
        else 2 if lane.get("cross_height_inference_basis") is None
        else 1
    )
    if (
        not isinstance(support, list)
        or len(support) != expected_count
        or any(
            not isinstance(item, dict)
            or set(item) != {"observation_id", "role", "independent_support_region_count", "photo_domain_support"}
            or not isinstance(item["observation_id"], str)
            or not item["observation_id"]
            or item["role"] not in {"top", "bottom"}
            or type(item["independent_support_region_count"]) is not int
            or not 1 <= item["independent_support_region_count"] <= SPATIAL_SUPPORT_REGION_COUNT
            for item in support
        )
        or len({item["role"] for item in support}) != len(support)
        or (
            authority is not None
            and sorted(item["observation_id"] for item in support)
            != authority["supporting_observation_ids"]
        )
    ):
        raise ValueError("Cross direct spatial support is incomplete or inconsistent")
    from x5crop.detection.photo_geometry.template_photo_support import PhotoDomainSupport
    for item in support:
        photo = (None if item['photo_domain_support'] is None else
            _read_common_proof(item['photo_domain_support'],PhotoDomainSupport))
        if photo is not None and (not photo.supported or str(photo.observation_id) != item['observation_id']
                or photo.role.value != item['role']
                or photo.original_observation.independent_support_region_count != item['independent_support_region_count']):
            raise ValueError('Cross fit changed its original photo-local support basis')
        if item["independent_support_region_count"] < MINIMUM_INDEPENDENT_SUPPORT_REGIONS and photo is None:
            raise ValueError("Cross fit lacks independent measured boundary support")


def _read_line_fit_receipt(value: object) -> RobustLineFitReceipt | ConstrainedLineFitReceipt:
    if not isinstance(value, dict):
        raise ValueError("Cross line-fit receipt is missing")
    if value.get("method") == "scipy_least_squares_huber":
        return _read_common_proof(value, RobustLineFitReceipt)
    if value.get("method") == "physical_constraint_huber":
        return _read_common_proof(value, ConstrainedLineFitReceipt)
    raise ValueError("Cross line-fit method is unknown")


def _validate_complete_family_numerics(
    evaluation: CompleteTransitionLineEvaluation,
    points: tuple[dict[str, Any], ...],
    scale: float,
) -> None:
    """Recompute full raw loss, constraints and first-order gap without fitting."""
    work = evaluation.work
    n = len(points)
    v = work.polygon_vertex_count
    if (
        work.input_point_count != n
        or work.raw_constraint_count not in (0, 2 * n)
        or work.polygon_clip_count > work.raw_constraint_count
        or v > 2 * n + 4
        or work.polygon_vertex_evaluation_count > work.polygon_clip_count * (2 * n + 5)
        or work.initial_fit_point_check_count not in (0, n)
        or work.edge_count > v
        or work.event_count > 2 * n * work.edge_count
        or work.event_visit_count > work.event_count
        or work.candidate_count > v + 1
        or work.loss_point_evaluation_count > n * (v + 2)
        or work.gradient_point_evaluation_count > n * (v + 2)
        or work.gap_vertex_evaluation_count > 2 * v
        or work.raw_recheck_point_count > 2 * n
    ):
        raise ValueError("Cross constrained numerical work exceeds its finite bound")
    solution = evaluation.solution
    if solution is None:
        return
    spec = PHOTO_BOUNDARY_MEASUREMENT_SPEC
    delta = spec.robust_loss_minimum_scale_mm * scale
    allowance = spec.inlier_minimum_threshold_mm * scale
    cap = math.tan(math.radians(spec.maximum_measurable_line_angle_degrees))
    traces = tuple(point["trace_coordinate_px"] for point in points)
    reference = float(median(traces))
    trace_scale = max(traces) - min(traces)
    if len(set(traces)) != n or trace_scale <= 0.0 or abs(solution.slope) > cap:
        raise ValueError("Cross constrained line has invalid raw trace or angle authority")
    intervals = tuple(sorted((point["trace_coordinate_px"], FiniteInterval(
        point["physical_position_interval_px"]["minimum"] - allowance,
        point["physical_position_interval_px"]["maximum"] + allowance,
    )) for point in points))
    region = physical_line_region(intervals, cap, reference)
    if region is None or len(region.vertices) != v or any(
        not interval.contains(math.fsum((solution.slope * trace, solution.intercept)),
                              epsilon=LINE_REGION_ARITHMETIC_EPSILON_PX)
        for trace, interval in intervals
    ):
        raise ValueError("Cross constrained line violates the complete physical region")
    residuals = tuple(point["canonical_coordinate_px"] - math.fsum((
        solution.slope * point["trace_coordinate_px"], solution.intercept,
    )) for point in points)
    cost = math.fsum(0.5 * r * r if abs(r) <= delta else delta * (abs(r) - 0.5 * delta)
                     for r in residuals)
    clipped = tuple(min(delta, max(-delta, -r)) for r in residuals)
    gradient = (math.fsum(clipped), math.fsum(
        value * ((trace - reference) / trace_scale)
        for value, trace in zip(clipped, traces, strict=True)
    ))
    position = math.fsum((solution.intercept, solution.slope * reference))
    gap = max(0.0, max(math.fsum((
        gradient[0] * (position - p), gradient[1] * (solution.slope * trace_scale - m * trace_scale),
    )) for p, m in region.vertices))
    if (
        residuals != solution.residuals or cost != solution.cost or gap != solution.optimality_gap
        or gap > spec.robust_fit_tolerance * cost
        or (cost == 0.0 and any(r != 0.0 for r in residuals))
        or work.raw_constraint_count != 2 * n or work.raw_recheck_point_count < n
        or work.gradient_point_evaluation_count < n or work.gap_vertex_evaluation_count < v
    ):
        raise ValueError("Cross constrained line numerical receipt is not reproducible")


def _validate_coarse_broad_support_track(
    track: dict[str, Any], lane_id: str, query_records: list[dict[str, Any]],
) -> None:
    """Match a broad coarse side to a complete registered association path."""

    if track["measurement_basis"] != "broad_material":
        return
    background = "left" if track["side"] == "minimum" else "right"
    for record in query_records:
        query = record["query"]
        if query["lane_id"] != lane_id or query["purpose"] != QueryPurpose.COARSE_STRIP_SHORT.value:
            continue
        raw = {item["transition_id"]: item for item in record["broad_material_transitions"]}
        association = record["broad_material_association"]
        for path in (() if association is None else association["paths"]):
            members = sorted((raw[identity] for identity in path), key=lambda item: item["trace_coordinate_px"])
            traces = [item["trace_coordinate_px"] for item in members]
            if (
                track["trace_coordinates_px"] == traces
                and track["trace_position_intervals_px"] == [item["physical_position_interval_px"] for item in members]
                and all(item["background_side"] == background for item in members)
                and len({item["polarity"] for item in members}) == 1
                and broad_material_trace_support_qualified(tuple(query["trace_positions_px"]), tuple(traces))
            ):
                return
    raise ValueError("coarse broad support leaves its complete association")


def _validate_native_coarse_side_support(lane, query_records, registered, source_lanes):
    coarse = _read_common_proof(lane["search"]["coarse_strip_support"], CoarseStripSupport)
    inputs = _read_common_proof(lane["cross_input"], TemplateCrossInput)
    records = [item for item in query_records
               if item["query"]["lane_id"] == lane["lane_id"]
               and item["query"]["purpose"] == QueryPurpose.COARSE_STRIP_SHORT.value]
    if len(records) != 1:
        raise ValueError("coarse sides lost their sole registered query")
    record = records[0]
    measurement = _read_common_proof(
        {field.name: record[field.name] for field in fields(PhotoBoundaryMeasurementSet)},
        PhotoBoundaryMeasurementSet)
    domains = [item["domain"] for item in source_lanes
               if item["domain"]["lane_id"] == lane["lane_id"]]
    if len(domains) != 1:
        raise ValueError("coarse sides lost their source lane authority")
    box = domains[0]["work_box"]
    reference = (box["left"] + box["right"] - 1) / 2.0
    height = PositiveInterval(**lane["template_spec"]["frame_height_px"])
    from x5crop.detection.photo_geometry.coarse_strip_support import (
        aggregate_short_hull_from_evidence, _coarse_short_trace_lattices,
    )
    aggregate = measurement.coarse_aggregate
    if (aggregate is None or aggregate.trace_ordinals
            != _coarse_short_trace_lattices(measurement.query.trace_positions_px)[1]):
        raise ValueError("coarse short support lost its fixed aggregate measurement")
    direct, _ = aggregate_short_hull_from_evidence(
        measurement.query, aggregate, expected_height_px=height)
    if direct != coarse.short_axis.direct_interval_px:
        raise ValueError("coarse short support changed its complete aggregate endpoint reduction")
    facts = observe_coarse_broad_side_facts(measurement,
        aggregate_interval_px=coarse.short_axis.direct_interval_px,
        expected_height_px=height, reference_trace_px=reference)
    if facts != coarse.enclosing_side_facts:
        raise ValueError("coarse side ledger changed a complete registered raw path")
    original = tuple(_read_common_proof(item, CrossRoleBinding) for item in registered.values())
    expected_solver = project_cross_solver_bindings(original)
    if (inputs.top_bindings != tuple(item for item in expected_solver if item.role == BoundaryRole.TOP)
            or inputs.bottom_bindings != tuple(item for item in expected_solver if item.role == BoundaryRole.BOTTOM)
            or inputs.maximum_fitted_observations != MAX_CROSS_FITTED_OBSERVATIONS
            or inputs.maximum_registered_runs_per_role != MAX_CROSS_REGISTERED_RUNS_PER_ROLE
            or inputs.maximum_compatible_pairs != MAX_CROSS_PAIRS
            or inputs.maximum_evaluated_fits != MAX_CROSS_PAIRS
            or inputs.minimum_shared_trace_support != MINIMUM_INDEPENDENT_SUPPORT_REGIONS
            or typed_read_model(inputs.template) != lane["template_spec"]
            or not all(math.isclose(value, expected, rel_tol=0.0, abs_tol=1.0e-9) for value, expected in (
                (inputs.fixed_height_px.minimum, height.minimum),
                (inputs.fixed_height_px.maximum, height.maximum),
                (float(inputs.canonical_fixed_height_px), inputs.fixed_height_px.center)))
            or inputs.lane_reference_trace_px != reference):
        raise ValueError("Cross input changed the original registered solver evidence")
    from x5crop.detection.photo_geometry.lane_preparation import _shared_direction_from_coarse
    top_queries = [item["query"] for item in query_records
                   if item["query"]["lane_id"] == lane["lane_id"]
                   and item["query"]["purpose"] == QueryPurpose.TOP_CORRIDOR.value]
    if (len(top_queries) != 1
            or inputs.registered_trace_coordinates_px != tuple(top_queries[0]["trace_positions_px"])
            or inputs.boundary_axis != measurement.query.boundary_axis
            or inputs.source_direction != _shared_direction_from_coarse(coarse.shared_direction)):
        raise ValueError("Cross input changed its registered trace or source direction authority")
    if "phase_competition" in lane and typed_read_model(inputs.longitudinal_support_domain_groups_px) != _cross_support_domains_from_phase_report(lane["phase_competition"]):
        raise ValueError("Cross input changed its retained longitudinal domain")
    if "phase_competition" in lane and typed_read_model(inputs.review_support_domain_groups_px) != _cross_review_support_domains_from_phase_report(lane["phase_competition"]):
        raise ValueError("Cross input changed its retained Review context")
    regular = tuple(item for item in expected_solver if item.coarse_side_fact is None)
    top, bottom, work = register_coarse_side_facts(facts,
        remaining_bound=max(0, MAX_CROSS_FITTED_OBSERVATIONS - len(regular)))
    native = tuple(item for item in original if item.coarse_side_fact is not None)
    expected = (*top, *bottom)
    # Run-local ordinals depend on earlier fits. Bind replay geometry to the
    # recorded identity only after matching its complete raw path one-to-one.
    if len(native) != len(expected):
        raise ValueError("coarse side registration omitted a fitted raw path")
    for actual, replay in zip(native, expected, strict=True):
        track = replace(replay.coarse_side_track, observation_id=actual.observation_id)
        if actual != coarse_enclosing_binding(track, replay.role, side_fact=replay.coarse_side_fact):
            raise ValueError("coarse side registration changed its complete raw fit")
    if (inputs.coarse_side_registration != work
            or lane["cross_competition"]["receipt"].get("coarse_side_registration") != typed_read_model(work)):
        raise ValueError("coarse side registration changed its raw fits or shared budget")
    if work.bound_exceeded and lane["cross_competition"]["status"] != CrossFitStatus.BOUND_EXCEEDED.value:
        raise ValueError("coarse side registration overflow was not propagated")
    replay = fit_template_cross(inputs)
    competition = lane["cross_competition"]
    def support_fits_record(fits):
        record = typed_read_model(fits)
        for fit in record:
            if fit is None:
                continue
            if fit["selected_direction"] is not None:
                fit["selected_direction"]["direction_id"] = "recomputed-direction"
            fit["longitudinal_projection_authority"]["authority_id"] = "recomputed-projection"
        return record
    recorded = _read_common_proof(competition, CrossFitCompetition)
    if (typed_read_model(replay.support_pair_bindings) != competition.get("support_pair_bindings")
            or replay.support_output_eligible != recorded.support_output_eligible
            or support_fits_record(replay.enclosing_support_fits) != support_fits_record(recorded.enclosing_support_fits)
            or typed_read_model(replay.receipt) != competition["receipt"]
            or replay.status.value != competition["status"]
            or typed_read_model(replay.winner_basis) != competition["winner_basis"]
            or replay.failure_kind != recorded.failure_kind
            or replay.retained_proposal_basis != recorded.retained_proposal_basis
            or support_fits_record((replay.best, replay.runner_up))
            != support_fits_record((recorded.best, recorded.runner_up))):
        raise ValueError("Cross support competition changed its complete candidates or bounded work")
    return {str(item.observation_id) for item in native}


def _validate_local_cross_refinement_scopes(lane, query_records, receipt, registered, raw):
    """Reproduce every original scope, including rejected or unavailable fits."""
    from x5crop.detection.photo_geometry.template_registration import (
        local_cross_refinement_anchors, evaluate_local_cross_refinement, _canonical_cross_run,
    )
    from x5crop.detection.photo_geometry.template_cross_model import CrossEvidence
    if "cross_input" not in lane:
        if receipt.local_refinement_scope_count or receipt.local_refinement_scopes:
            raise ValueError("local Cross scope lost its original fixed-H input")
        return
    inputs = _read_common_proof(lane["cross_input"], TemplateCrossInput)
    local_ids = {identity for identity, value in registered.items()
                 if value["evidence"] == CrossEvidence.TEMPLATE_LOCAL_REFINEMENT.value}
    original_observations = tuple(_read_common_proof(item, PhotoBoundaryObservation)
        for item in raw if item["observation_id"] not in local_ids)
    original_ids = {str(item.observation_id) for item in original_observations}
    bindings = tuple(sorted((replace(_read_common_proof(value, CrossRoleBinding),photo_domain_support=None)
        for identity, value in registered.items() if identity in original_ids),
        key=lambda binding: (binding.coordinate_interval_px.center, str(binding.observation_id))))
    anchors = local_cross_refinement_anchors(
        tuple(b for b in bindings if b.role == BoundaryRole.TOP),
        tuple(b for b in bindings if b.role == BoundaryRole.BOTTOM),
        inputs.fixed_height_px, inputs.longitudinal_support_domain_groups_px,
        stock_cross_traces=inputs.stock_cross_traces, source_direction=inputs.source_direction)
    if (len(anchors) != receipt.local_refinement_scope_count
            or tuple(scope.anchor for scope in receipt.local_refinement_scopes) != anchors):
        raise ValueError("local Cross scope omitted or changed a registered anchor")
    measurements = {item["query"]["purpose"]: item for item in query_records
        if item["query"]["lane_id"] == lane["lane_id"]
        and item["query"]["purpose"] in ("top_corridor", "bottom_corridor")}
    for anchor, actual in zip(anchors, receipt.local_refinement_scopes, strict=True):
        purpose = "bottom_corridor" if anchor.role == BoundaryRole.TOP else "top_corridor"
        measurement_record = measurements[purpose]
        measurement = _read_common_proof({
            field.name: measurement_record[field.name]
            for field in fields(PhotoBoundaryMeasurementSet)
        }, PhotoBoundaryMeasurementSet)
        height_axis = measurement.query.boundary_axis
        width_axis = BoundaryAxis.X if height_axis == BoundaryAxis.Y else BoundaryAxis.Y
        expected = evaluate_local_cross_refinement(anchor, measurement,
            width_axis=width_axis, height_axis=height_axis,
            height_scale_px_per_mm=measurement.query.boundary_axis_scale_px_per_mm,
            lane_reference_trace_px=inputs.lane_reference_trace_px,
            fixed_height_px=inputs.fixed_height_px, canonical_height_px=inputs.canonical_fixed_height_px,
            registered_observations=original_observations)
        if expected.fitted_observation is not None and actual.fitted_observation is not None:
            observation = replace(expected.fitted_observation, observation_id=actual.fitted_observation.observation_id)
            binding = CrossRoleBinding.from_measurement(_canonical_cross_run(observation, measurement),
                observation, lane_reference_trace_px=inputs.lane_reference_trace_px, boundary_axis=height_axis)
            binding = replace(binding, run_id=actual.fitted_binding.run_id)
            expected = replace(expected, fitted_observation=observation, fitted_binding=binding)
        if actual != expected:
            raise ValueError("local Cross trace selection or structural rejection is not reproducible")
        if actual.can_register:
            expected_binding = replace(actual.fitted_binding, evidence=CrossEvidence.TEMPLATE_LOCAL_REFINEMENT)
            if (registered.get(str(expected_binding.observation_id)) != typed_read_model(expected_binding)
                    or typed_read_model(actual.fitted_observation) not in raw):
                raise ValueError("valid local Cross refinement was omitted from the original ledger")


def _validate_cross_measurement_support(
    lane: dict[str, Any], query_records: list[dict[str, Any]],
    *, native_ids: frozenset[str] | set[str] = frozenset(),
) -> dict[str, dict[str, Any]]:
    """Recompute raw Cross spatial provenance from the original query traces."""

    observations = lane.get("observations", {})
    raw = observations.get("raw_top_bottom_lines")
    bindings = observations.get("registered_top_bottom_bindings")
    if not isinstance(raw, list) or not isinstance(bindings, list):
        raise ValueError("Cross measured support records are missing")
    if observations.get("cross_anchor_competitions"):
        raise ValueError("global Cross report carried a native-only alternative-anchor ledger")
    if lane.get("base_cross_registration") is not None:
        base_registration = _read_common_proof(
            lane["base_cross_registration"], RegisteredCrossEvidence
        )
        validate_global_cross_family_uses(base_registration.family_resolutions)
        if (base_registration.anchor_competitions
                or any(item.membership_parent_competition_ids
                       for item in base_registration.family_resolutions)):
            raise ValueError("global Cross report carried a native-only alternative-anchor parent")
    work = lane.get("cross_registration_work")
    if not isinstance(work, dict) or set(work) != {field.name for field in fields(CrossRegistrationWorkReceipt)}:
        raise ValueError("Cross registration work is incomplete")
    receipt = _read_common_proof(work, CrossRegistrationWorkReceipt)
    registration_stage = read_photo_frame_registration_stage(lane, read_proof=_read_common_proof)
    validate_photo_frame_membership_initial_state(registration_stage, receipt.membership)
    if (
        receipt.raw_observation_count != len(raw)
        or receipt.local_fragment_count != sum(
            item["independent_support_region_count"] < MINIMUM_INDEPENDENT_SUPPORT_REGIONS
            for item in raw
        )
    ):
        raise ValueError("Cross registration work changed original measurements")
    registered = {item["observation_id"]: item for item in bindings}
    if len(registered) != len(bindings):
        raise ValueError("Cross measured support bindings are duplicated")
    raw_ids = {item["observation_id"] for item in raw}
    if len(raw_ids) != len(raw):
        raise ValueError("Cross measured support observations are duplicated")
    coarse = lane.get("search", {}).get("coarse_strip_support", {})
    enclosing = coarse.get("enclosing_support")
    coarse_ids = set()
    if enclosing is not None:
        minimum = enclosing["minimum_track"]
        maximum = enclosing["maximum_track"]
        direction = coarse.get("shared_direction")
        if (
            direction is None
            or direction.get("observation_ids") != [
                minimum["observation_id"], maximum["observation_id"]
            ]
            or direction.get("trace_coordinates_px") != sorted(
                set(minimum["trace_coordinates_px"]).intersection(maximum["trace_coordinates_px"])
            )
            or any(direction.get(field) != minimum[field] or minimum[field] != maximum[field]
                   for field in ("canonical_direction_degrees", "fit_direction_interval_degrees",
                                 "full_direction_interval_degrees"))
            or direction.get("observed_direction_interval_degrees") != {
                "minimum": min(track["observed_direction_interval_degrees"]["minimum"]
                               for track in (minimum, maximum)),
                "maximum": max(track["observed_direction_interval_degrees"]["maximum"]
                               for track in (minimum, maximum)),
            }
        ):
            raise ValueError("Cross coarse shared observed direction lost its side provenance")
        pair_id = f"coarse-enclosing-pair:{minimum['observation_id']}:{maximum['observation_id']}"
        for role, track in (("top", minimum), ("bottom", maximum)):
            _validate_coarse_broad_support_track(track, lane["lane_id"], query_records)
            identity = track["observation_id"]
            binding = registered.get(identity)
            # Final-H classification may reject the coarse pair entirely.
            if binding is None:
                continue
            if (
                identity in raw_ids
                or binding.get("role") != role
                or binding.get("role_authorized") is not False
                or binding.get("enclosing_pair_id") != pair_id
                or binding.get("run_id") != f"coarse-enclosing:{identity}"
                or any(binding.get(field) != track[source_field] for field, source_field in (
                    ("coordinate_interval_px", "full_position_interval_px"),
                    ("full_interval_px", "full_position_interval_px"),
                    ("fit_interval_px", "fit_position_interval_px"),
                    *((field, field) for field in (
                        "canonical_direction_degrees", "fit_direction_interval_degrees",
                        "full_direction_interval_degrees", "observed_direction_interval_degrees",
                        "trace_coordinates_px", "trace_position_intervals_px", "fit_residual_px",
                        "independent_support_region_count", "source_spanning_continuous")),
                ))
            ):
                raise ValueError("Cross coarse support binding is not reproducible")
            coarse_ids.add(identity)
    if coarse_ids and len(coarse_ids) != 2:
        raise ValueError("Cross coarse support pair is incomplete")
    if set(registered) != raw_ids | coarse_ids | native_ids:
        raise ValueError("Cross measured support lost its observation provenance")
    queries = {}
    transitions = {}
    for record in query_records:
        query = record["query"]
        if query["lane_id"] != lane["lane_id"]:
            continue
        query_id = query.get("query_id")
        if (not isinstance(query_id, str) or not query_id
                or query_id in queries and queries[query_id] != query):
            raise ValueError("Cross measured support repeats or changes its query identity")
        queries[query_id] = query
        for transition in record["transitions"]:
            transition_id = transition.get("transition_id")
            if (not isinstance(transition_id, str) or not transition_id
                    or transition_id in transitions):
                raise ValueError("Cross measured support repeats its transition identity")
            transitions[transition_id] = transition

    coherent_work = receipt.coherent_role_work
    if coherent_work is not None:
        if "measurement_work" not in lane or "base_cross_registration" not in lane:
            raise ValueError("coherent Cross work lost its candidate-independent parents")
        measurement_work = _read_common_proof(
            lane["measurement_work"], TemplateMeasurementWorkReceipt
        )
        if measurement_work.coherent_cross_role_work != coherent_work:
            raise ValueError("measurement work changed its coherent Cross receipt")
        base = _read_common_proof(lane["base_cross_registration"], RegisteredCrossEvidence)
        if base.coherent_role_work != coherent_work:
            raise ValueError("base Cross changed its coherent role receipt")
        cross_measurements = []
        for purpose in (QueryPurpose.TOP_CORRIDOR, QueryPurpose.BOTTOM_CORRIDOR):
            candidates = [
                record for record in query_records
                if record["query"].get("lane_id") == lane["lane_id"]
                and record["query"].get("purpose") == purpose.value
            ]
            if len(candidates) != 1:
                raise ValueError("coherent Cross lost one complete original corridor query")
            record = candidates[0]
            cross_measurements.append(_read_common_proof(
                {field.name: record[field.name] for field in fields(PhotoBoundaryMeasurementSet)},
                PhotoBoundaryMeasurementSet,
            ))
        validate_coherent_cross_registration(
            # The prepared lane may append local/native context bindings.
            # Coherent work belongs to the frozen candidate-independent base,
            # so replay exactly that base ledger rather than a later subset or
            # superset assembled for Cross fitting.
            observations=base.observations,
            bindings=(*base.top_bindings, *base.bottom_bindings),
            measurements=tuple(cross_measurements),
            work=coherent_work,
            membership=receipt.membership,
            base_work=base.coherent_role_work,
        )
    elif any(item.get("coherent_role_support") is not None for item in bindings):
        raise ValueError("Cross binding carries coherent proof without coherent work")
    elif "base_cross_registration" in lane:
        base = _read_common_proof(lane["base_cross_registration"], RegisteredCrossEvidence)
        if base.coherent_role_work is not None:
            raise ValueError("Cross base retained coherent work after the lane receipt removed it")
    for observation in raw:
        identities = observation.get("transition_ids")
        if (
            not value_validation._valid_ids(identities, allow_empty=False)
            or any(identity not in transitions for identity in identities)
            or observation.get("observation_id") not in registered
        ):
            raise ValueError("Cross measured support lost its transition provenance")
        points = tuple(transitions[identity] for identity in identities)
        query_ids = {point["query_id"] for point in points}
        if len(query_ids) != 1 or not query_ids.issubset(queries):
            raise ValueError("Cross measured support changed its original query")
        queried = tuple(queries[next(iter(query_ids))]["trace_positions_px"])
        traces = sorted(point["trace_coordinate_px"] for point in points)
        trace_intervals = [point['physical_position_interval_px']
                           for point in sorted(points, key=lambda point: point['trace_coordinate_px'])]
        region = physical_line_region(
            tuple((float(trace), FiniteInterval(**interval))
                  for trace, interval in zip(traces, trace_intervals, strict=True)),
            math.tan(math.radians(PHOTO_BOUNDARY_MEASUREMENT_SPEC.maximum_measurable_line_angle_degrees)),
            0.5 * (traces[0] + traces[-1]),
        )
        expected_region = None if region is None else {
            'reference_trace_px': region.reference_trace_px,
            'vertices': [list(vertex) for vertex in region.vertices],
        }
        count = independent_spatial_support_count(queried, tuple(traces))
        binding = registered[observation["observation_id"]]
        background_field = (
            "left_background_preference_fraction"
            if observation.get("role") == "top"
            else "right_background_preference_fraction"
        )
        role_authorized = cross_role_authorized_by_measurement(
            count, observation[background_field]
        )
        if (
            any(trace not in queried for trace in traces)
            or observation.get("queried_trace_count") != len(queried)
            or observation.get("trace_coordinates_px") != traces
            or observation.get("independent_support_region_count") != count
            or binding.get("independent_support_region_count") != count
            or binding.get("trace_coordinates_px") != traces
            or binding.get("role") != observation.get("role")
            or binding.get("role_authorized") is not role_authorized
            or observation.get('trace_position_intervals_px') != trace_intervals
            or binding.get('trace_position_intervals_px') != trace_intervals
            or 'physical_line_region' not in observation
            or 'physical_line_region' not in binding
            or observation['physical_line_region'] != expected_region
            or binding['physical_line_region'] != expected_region
        ):
            raise ValueError("Cross measured spatial support is not reproducible")
    family_records = observations.get("cross_boundary_family_resolutions")
    if not isinstance(family_records, list):
        raise ValueError("Cross family provenance is missing")
    families = []
    for item in family_records:
        family = _read_common_proof(item, CrossBoundaryFamilyResolution)
        validate_global_cross_family_uses((family,))
        if any(str(identity) not in transitions for identity in family.member_transition_ids):
            raise ValueError("Cross family lost its original transition provenance")
        families.append(family)
    validate_cross_family_provenance(
        tuple(families),
        {ObservationId(item["observation_id"]): (
            BoundaryRole(item["role"]), tuple(map(ObservationId, item["transition_ids"])),
        ) for item in raw},
        {ObservationId(identity): tuple(item["conditional_family_ids"])
         for identity, item in registered.items()},
    )
    membership_atoms = {ObservationId(item['observation_id']): MembershipAtom(
        ObservationId(item['observation_id']), tuple(map(ObservationId, item['transition_ids'])),
        item['independent_support_region_count']) for item in raw}
    competition_receipt = lane.get('cross_competition', {}).get('receipt', {})
    membership_counts = {
        role: competition_receipt.get(f'registered_{role.value}_run_count', 0)
        for role in (BoundaryRole.TOP, BoundaryRole.BOTTOM)}
    validate_membership_registration(
        receipt.membership, tuple(families), membership_atoms,
        {ObservationId(item['observation_id']): BoundaryRole(item['role']) for item in raw}, membership_counts,
        frozenset(ObservationId(identity) for identity, binding in registered.items()
                  if identity in raw_ids and binding['evidence'] == 'template_local_refinement'),
        receipt.fit_attempt_count)
    if receipt.photo_domain_support_peak_temporary_bytes > lane.get("work", {}).get("peak_temporary_bytes", 0):
        raise ValueError("photo-local support working memory is absent from the source work receipt")
    if receipt.membership is not None:
        raw_pools = receipt.membership.source_raw_pool_sizes
        if raw_pools is not None:
            cross_measurements = []
            for purpose in (QueryPurpose.TOP_CORRIDOR, QueryPurpose.BOTTOM_CORRIDOR):
                pair = tuple(record for record in query_records if record['query']['lane_id'] == lane['lane_id']
                             and record['query']['purpose'] == purpose.value)
                if len(pair) != 1:
                    raise ValueError('shared source Cross fit budget lost an original corridor')
                cross_measurements.append(_read_common_proof({field.name: pair[0][field.name]
                    for field in fields(PhotoBoundaryMeasurementSet)}, PhotoBoundaryMeasurementSet))
            if source_cross_fit_pool_sizes(*cross_measurements) != raw_pools:
                raise ValueError('shared source Cross fit budget changed an original lattice or raw pool')
        if receipt.membership_cache_peak_temporary_bytes > lane.get("work", {}).get("peak_temporary_bytes", 0):
            raise ValueError("membership working memory is absent from the source work receipt")
        parent_by_id = {
            identity: parent
            for identity, parent, _policy in cross_membership_parents(tuple(families))
        }
        remaining = receipt.membership.initial_visit_budget
        retained_scope_prefix_bytes = receipt.membership.initial_retained_scope_prefix_bytes
        for scope in receipt.membership.scopes:
            try:
                parent = parent_by_id[scope.parent_family_id]
            except KeyError as error:
                raise ValueError("membership scope lost its typed parent") from error
            query_ids = {transitions[str(identity)]['query_id'] for identity in parent.member_transition_ids}
            if len(query_ids) != 1:
                raise ValueError("membership family changed its original query")
            query_id = next(iter(query_ids))
            query = queries[query_id]
            points = tuple(MembershipTransition(
                ObservationId(point['transition_id']), float(point['trace_coordinate_px']),
                FiniteInterval(**point['physical_position_interval_px']))
                for point in transitions.values() if point['query_id'] == query_id)
            replayed = enumerate_membership_scope(
                parent_family_id=parent.family_id, role=parent.role,
                atoms=tuple(membership_atoms[key] for key in parent.member_observation_ids),
                transitions=points, query_trace_positions_px=tuple(query['trace_positions_px']),
                scale_px_per_mm=query['boundary_axis_scale_px_per_mm']['maximum'], remaining_visits=remaining,
                retained_scope_prefix_bytes=retained_scope_prefix_bytes)
            if replayed != scope:
                raise ValueError("membership enumeration or actual work is not reproducible from original measurements")
            remaining -= replayed.work.visited_count
            retained_scope_prefix_bytes += replayed.retained_bytes
    _validate_local_cross_refinement_scopes(lane, query_records, receipt, registered, raw)
    from .peak_source_validation import validate_native_position_projection_work
    validate_native_position_projection_work(receipt,
        observations=tuple(_read_common_proof(item, PhotoBoundaryObservation) for item in raw),
        bindings=tuple(_read_common_proof(item, CrossRoleBinding) for item in bindings),
        local_scopes=receipt.local_refinement_scopes)
    evaluations = complete_family_evaluations(tuple(families))
    if (
        receipt.constrained_fit_attempt_count != len(evaluations)
        or receipt.constrained_fit_edge_count != sum(item.work.edge_count for item in evaluations)
        or receipt.constrained_fit_event_count != sum(item.work.event_count for item in evaluations)
    ):
        raise ValueError("Cross registration lost constrained numerical work")
    checked = set()
    constrained_outputs = {}
    for family in families:
        evaluation = family.refit_receipt.constrained_evaluation
        if evaluation is None:
            continue
        key = (family.role, family.member_transition_ids)
        if key not in checked:
            points = tuple(point for identity, point in transitions.items()
                           if ObservationId(identity) in family.member_transition_ids)
            query_ids = {point["query_id"] for point in points}
            if len(query_ids) != 1:
                raise ValueError("Cross complete family changed original query authority")
            scale = queries[next(iter(query_ids))]["boundary_axis_scale_px_per_mm"]["maximum"]
            _validate_complete_family_numerics(evaluation, points, scale)
            checked.add(key)
        if family.use == CrossBoundaryFamilyUse.CONDITIONAL_PROPOSAL and evaluation.solution is not None:
            for identity in family.final_observation_ids:
                constrained_outputs[str(identity)] = evaluation
    for observation in raw:
        fitted = _read_line_fit_receipt(observation["fit_receipt"])
        evaluation = constrained_outputs.get(observation["observation_id"])
        if isinstance(fitted, ConstrainedLineFitReceipt) != (evaluation is not None):
            raise ValueError("Cross constrained line lost its conditional family authority")
        if evaluation is not None:
            solution = evaluation.solution
            assert solution is not None
            line = observation["line"]
            query = queries[transitions[observation["transition_ids"][0]]["query_id"]]
            normal = line["normal_x" if query["boundary_axis"] == "x" else "normal_y"]
            other = line["normal_y" if query["boundary_axis"] == "x" else "normal_x"]
            if (
                fitted.cost != solution.cost or fitted.optimality_gap != solution.optimality_gap
                or fitted.work != evaluation.work
                or not math.isclose(-other / normal, solution.slope, rel_tol=0.0, abs_tol=1e-12)
                or not math.isclose(line["offset_px"] / normal, solution.intercept, rel_tol=0.0, abs_tol=1e-9)
            ):
                raise ValueError("Cross constrained observation changed its evaluated line")
    return registered


def _validate_cross_fit_binding_support(
    cross_fit: dict[str, Any], registered_cross: dict[str, dict[str, Any]],
    cross_input: dict[str, Any] | None = None,
) -> None:
    direct = cross_fit["direct_bindings"]
    if any(item.get("coarse_side_fact") is not None for item in direct):
        if len(direct) != 2 or any(item.get("coarse_side_fact") is None for item in direct):
            raise ValueError("coarse pair lost one original side")
        inputs = _read_common_proof(cross_input, TemplateCrossInput)
        try:
            original = tuple(_read_common_proof(registered_cross[item["observation_id"]], CrossRoleBinding)
                             for item in direct)
        except KeyError as error:
            raise ValueError("coarse pair leaves registered observations") from error
        expected = close_coarse_side_bindings(*original,
            fixed_height=FiniteInterval.exact(float(inputs.canonical_fixed_height_px)),
            reference_trace_px=inputs.lane_reference_trace_px)
        if expected is None or typed_read_model(expected) != direct:
            raise ValueError("coarse pair changed its complete raw physical closure")
        from x5crop.detection.photo_geometry.template_cross_support import _candidate
        support = _candidate(*original, template=inputs.template, fixed_height=inputs.fixed_height_px,
            canonical_height_px=float(inputs.canonical_fixed_height_px),
            reference_trace_px=inputs.lane_reference_trace_px,
            registered_traces=inputs.registered_trace_coordinates_px,
            minimum_shared_trace_support=inputs.minimum_shared_trace_support,
            longitudinal_support_domain_groups_px=inputs.longitudinal_support_domain_groups_px)
        if (support is None or typed_read_model(support.pair) != cross_fit.get("enclosing_support_pair")
                or typed_read_model(support.selected_direction) != cross_fit.get("selected_direction")):
            raise ValueError("coarse output changed its pair geometry or shared direction")
        return
    for binding in direct:
        if not _read_common_proof(binding,CrossRoleBinding).has_independent_spatial_support:
            raise ValueError("Cross fit contains a local-only measured fragment")
        registered = registered_cross.get(binding["observation_id"])
        if registered is None or any(
            binding[field] != registered[field] for field in (
                "role", "role_authorized", "independent_support_region_count",
                "trace_coordinates_px",
                "conditional_family_ids",
                "physical_line_region",
                "trace_position_intervals_px", "fit_interval_px", "full_interval_px",
                "fit_direction_interval_degrees", "full_direction_interval_degrees",
                "observed_direction_interval_degrees",
                "photo_domain_support",
                "coherent_role_support",
            )
        ):
            raise ValueError("Cross fit changed original measured spatial support")


def _validate_cross_longitudinal_projection_authority(
    value: object,
) -> None:
    if (
        not isinstance(value, dict)
        or set(value) != _CROSS_LONGITUDINAL_PROJECTION_FIELDS
    ):
        raise ValueError(
            "Cross longitudinal projection authority is incomplete"
        )
    state = value["state"]
    domain_count = value["template_domain_count"]
    required = value["required_independent_domain_count"]
    groups = value["candidate_support_domains_px"]
    covered = value["supported_domain_ordinals_by_candidate"]
    basis = value["basis"]
    failure_kind = value["failure_kind"]
    if (
        state not in {"supported", "unavailable"}
        or not isinstance(value["authority_id"], str)
        or not value["authority_id"]
        or not isinstance(domain_count, int)
        or domain_count < 0
        or not isinstance(required, int)
        or required != min(3, domain_count)
        or not isinstance(groups, list)
        or len(groups) > 2
        or bool(groups) != bool(domain_count)
        or not isinstance(covered, list)
        or len(covered) != len(groups)
        or any(
            not isinstance(domains, list)
            or len(domains) != domain_count
            or any(not value_validation._valid_interval(item) for item in domains)
            or any(
                left["maximum"] > right["minimum"]
                for left, right in zip(domains, domains[1:])
            )
            for domains in groups
        )
        or any(
            not isinstance(ordinals, list)
            or any(not isinstance(item, int) for item in ordinals)
            or ordinals != sorted(set(ordinals))
            or any(not 1 <= item <= domain_count for item in ordinals)
            for ordinals in covered
        )
        or not isinstance(value["template_extent_bracketed"], bool)
        or not value_validation._valid_ids(value["supporting_observation_ids"])
    ):
        raise ValueError(
            "Cross longitudinal projection authority is invalid"
        )
    supported_bases = {
        item.value for item in CrossLongitudinalProjectionBasis
    }
    failure_kinds = {
        item.value for item in CrossLongitudinalProjectionFailureKind
    }
    if state == "supported":
        if (
            basis not in supported_bases
            or failure_kind is not None
            or value["template_extent_bracketed"] is not True
        ):
            raise ValueError(
                "supported Cross longitudinal projection is invalid"
            )
        if (
            basis == CrossLongitudinalProjectionBasis
            .COMPLETE_TEMPLATE_DOMAINS.value
            and (
                not groups
                or any(
                    ordinals != list(range(1, domain_count + 1))
                    for ordinals in covered
                )
            )
        ):
            raise ValueError(
                "complete Cross projection domain coverage is invalid"
            )
        if (
            basis == CrossLongitudinalProjectionBasis
            .BRACKETED_TEMPLATE_EXTENT.value
            and (
                not groups
                or any(
                    len(ordinals) < required
                    or not ordinals
                    or ordinals[0] != 1
                    or ordinals[-1] != domain_count
                    for ordinals in covered
                )
            )
        ):
            raise ValueError(
                "bracketed Cross projection domain coverage is invalid"
            )
    elif basis is not None or failure_kind not in failure_kinds:
        raise ValueError(
            "unavailable Cross longitudinal projection is invalid"
        )


def _validate_cross_longitudinal_projection_scope(
    authority: dict[str, Any],
    phase_status: str,
    phase_failure_kind: str | None,
) -> None:
    """A populated domain ledger must cover the complete retained phase set."""

    count = len(authority["candidate_support_domains_px"])
    expected = (
        1 if phase_status == PhaseFitStatus.RESOLVED.value
        else 2 if (
            phase_status == PhaseFitStatus.AMBIGUOUS.value
            and phase_failure_kind in {
                PhaseFailureKind.DISCRETE_PHASE_AMBIGUOUS.value,
                PhaseFailureKind.ADJACENCY_TOPOLOGY_AMBIGUOUS.value,
            }
        )
        else 0
    )
    # Compilation is all-or-nothing. An invalid retained geometry can leave
    # no domains, but it cannot reduce a two-candidate obligation to one.
    if count and count != expected:
        raise ValueError("Cross projection domain groups changed retained phase scope")


def _cross_support_domains_from_phase_report(
    phase: dict[str, Any],
) -> list[list[dict[str, float]]]:
    """Adapt serialized candidate facts to the canonical pure domain owner."""

    if phase["best"] is None:
        return []
    if phase["status"] == PhaseFitStatus.RESOLVED.value:
        fits = (phase["best"],)
    elif (
        phase["status"] == PhaseFitStatus.AMBIGUOUS.value
        and phase["failure_kind"] in {
            PhaseFailureKind.DISCRETE_PHASE_AMBIGUOUS.value,
            PhaseFailureKind.ADJACENCY_TOPOLOGY_AMBIGUOUS.value,
        }
        and phase["runner_up"] is not None
    ):
        fits = (phase["best"], phase["runner_up"])
    else:
        return []
    return _cross_support_domains_from_candidate_reports(fits)


def _cross_review_support_domains_from_phase_report(
    phase: dict[str, Any],
) -> list[list[dict[str, float]]]:
    """Replay geometric context without authorizing Cross projection."""

    if phase["best"] is None or phase["status"] == PhaseFitStatus.BOUND_EXCEEDED.value:
        return []
    fits = (phase["best"],) if phase["runner_up"] is None else (phase["best"], phase["runner_up"])
    return _cross_support_domains_from_candidate_reports(fits)


def _cross_support_domains_from_candidate_reports(fits) -> list[list[dict[str, float]]]:
    compiled = []
    for fit in fits:
        try:
            template = fit["template"]
            width = template["frame_width_px"]
            positions = fit["model_role_positions_px"]
            direct = tuple(
                None if binding is None else binding["canonical_position_px"]
                for binding in fit["role_bindings"]
            )
            overlaps = tuple(
                (item["relation_ordinal"], FiniteInterval(**item["signed_gap_interval_px"]),
                 FiniteInterval(**item["delta_interval_px"]))
                for item in fit["adjacency_relations"]
                if item["kind"] == "overlap"
            )
            canonical_width = fit["pitch_fit"]["canonical_frame_width_px"]
            canonical_pitch = fit["pitch_fit"]["canonical_pitch_px"]
            if (
                not value_validation._valid_interval(width)
                or not value_validation._finite_number(canonical_width)
                or not value_validation._finite_number(canonical_pitch)
                or not all(value_validation._finite_number(value) for value in positions)
                or not all(value is None or value_validation._finite_number(value) for value in direct)
            ):
                raise ValueError("Cross support candidate report is invalid")
            arguments = dict(
                count=template["count"],
                direction=template["direction"],
                frame_width_px=FiniteInterval(width["minimum"], width["maximum"]),
                canonical_frame_width_px=canonical_width,
                canonical_pitch_px=canonical_pitch,
                model_role_positions_px=tuple(positions),
                direct_role_positions_px=direct,
                overlap_constraints_px=overlaps,
            )
        except (KeyError, TypeError) as error:
            raise ValueError("Cross support candidate report is incomplete") from error
        try:
            compiled.append(compile_cross_support_domains_px(**arguments))
        except ValueError:
            # Match the runtime's all-or-nothing compilation, including a
            # retained candidate with unmodeled or contradictory overlap.
            return []
    return typed_read_model(compiled)


def _validate_aperture_aspect_ratio_authority(value: object) -> None:
    if not isinstance(value, dict) or set(value) != _APERTURE_ASPECT_RATIO_FIELDS:
        raise ValueError("aperture aspect-ratio authority is incomplete")
    state = value["state"]
    supported = state == "supported"
    failed = state in {"unavailable", "contradicted"}
    width_basis = value['width_authority_basis']
    if (
        not (supported or failed)
        or not isinstance(value["authority_id"], str)
        or not value["authority_id"]
        or value["correlated_inference"] is not True
        or value["independent_constraint_rank"] != 0
        or not isinstance(value["consumed_for_cross_inference"], bool)
        or not isinstance(value["blocks_cross_resolution"], bool)
        or (
            value["consumed_for_cross_inference"]
            and value["blocks_cross_resolution"]
        )
        or not value_validation._valid_ids(value["width_observation_ids"])
        or not (width_basis is None or isinstance(width_basis,str) and width_basis in {
            'independent_complete_frames','connected_complete_frames','direct_lattice_closure','reconciled_direct_constraints',
            'complete_single_frame'})
    ):
        raise ValueError("aperture aspect-ratio authority state is invalid")
    interval_fields = (
        "raw_width_over_height",
        "guarded_width_over_height",
        "scale_height_over_width",
        "source_width_px",
        "inferred_height_px",
        "effective_height_px",
    )
    for key in interval_fields:
        if value[key] is not None and not value_validation._valid_interval(value[key]):
            raise ValueError("aperture aspect-ratio interval is invalid")
    for key in (
        "width_guard_mm",
        "height_guard_mm",
        "width_guard_ratio",
        "height_guard_ratio",
    ):
        if value[key] is not None and (
            not value_validation._finite_number(value[key]) or float(value[key]) < 0.0
        ):
            raise ValueError("aperture aspect-ratio scalar is invalid")
    for key in ("width_guard_ratio", "height_guard_ratio"):
        if value[key] is not None and not 0.0 < float(value[key]) < 1.0:
            raise ValueError("aperture aspect-ratio guard is invalid")
    if supported:
        if (
            not isinstance(value["calibration_id"], str)
            or not value["calibration_id"]
            or not isinstance(value["axis_guard_calibration_id"], str)
            or not value["axis_guard_calibration_id"]
            or any(value[key] is None for key in interval_fields)
            or any(
                value[key] is None
                for key in (
                    "width_guard_mm",
                    "height_guard_mm",
                    "width_guard_ratio",
                    "height_guard_ratio",
                )
            )
            or not value_validation._finite_number(value["canonical_height_px"])
            or value["failure_kind"] is not None
            or value["failure_detail"] is not None
            or width_basis is None
            or (len(value['width_observation_ids']) != 2 if width_basis == 'complete_single_frame'
                else len(value['width_observation_ids']) < 3)
            or width_basis == 'connected_complete_frames' and len(value['width_observation_ids']) < 4
        ):
            raise ValueError("supported aspect-ratio authority is invalid")
    elif (
        value["failure_kind"]
        not in {
            "aperture_aspect_ratio_authority_unavailable",
            "aperture_aspect_ratio_physical_prior_conflict",
            "aperture_aspect_ratio_direct_conflict",
        }
        or not isinstance(value["failure_detail"], str)
        or not value["failure_detail"]
    ):
        raise ValueError("failed aspect-ratio authority is invalid")
    if value["calibration_id"] is not None and (
        not isinstance(value["calibration_id"], str)
        or not value["calibration_id"]
        or not isinstance(value["axis_guard_calibration_id"], str)
        or not value["axis_guard_calibration_id"]
        or any(
            value[key] is None
            for key in (
                "raw_width_over_height",
                "guarded_width_over_height",
                "scale_height_over_width",
                "source_width_px",
                "inferred_height_px",
                "width_guard_mm",
                "height_guard_mm",
                "width_guard_ratio",
                "height_guard_ratio",
            )
        )
    ):
        raise ValueError("calibrated aspect-ratio failure lost provenance")
    if value["calibration_id"] is None and any(
        value[key] is not None
        for key in (
            "axis_guard_calibration_id",
            "raw_width_over_height",
            "guarded_width_over_height",
            "scale_height_over_width",
            "source_width_px",
            "inferred_height_px",
            "effective_height_px",
            "canonical_height_px",
            "width_guard_mm",
            "height_guard_mm",
            "width_guard_ratio",
            "height_guard_ratio",
        )
    ):
        raise ValueError("uncalibrated aspect-ratio failure has derived state")
    if value["direct_height_px"] is not None and not value_validation._valid_interval(
        value["direct_height_px"]
    ):
        raise ValueError("direct aspect-ratio comparison is invalid")


def _validate_polygon(value: object, label: str) -> list[list[float]]:
    if (
        not isinstance(value, list)
        or len(value) < 3
        or any(
            not isinstance(point, list)
            or len(point) != 2
            or any(not value_validation._finite_number(coordinate) for coordinate in point)
            for point in value
        )
    ):
        raise ValueError(f"{label} is invalid")
    return value


def _validate_box(value: object, label: str) -> dict[str, float]:
    if (
        not isinstance(value, dict)
        or tuple(value) != _AUTHORITY_SIDES
        or any(not value_validation._finite_number(value.get(side)) for side in _AUTHORITY_SIDES)
        or float(value["right"]) <= float(value["left"])
        or float(value["bottom"]) <= float(value["top"])
    ):
        raise ValueError(f"{label} is invalid")
    return value


def validate_output_footprint_authority(
    output: dict[str, Any], *, expected_source_extent: WorkspaceExtent,
) -> None:
    """Replay the current typed fixed-window and source-clipping owner."""
    typed = _read_common_proof(output, OutputFootprint)
    if typed.source_extent != expected_source_extent:
        raise ValueError("footprint source extent is inconsistent")


def _valid_failure(value: object) -> bool:
    return (
        isinstance(value, dict)
        and set(value) == _FAILURE_FIELDS
        and all(isinstance(value.get(key), str) and value.get(key) for key in value)
    )


def _validate_direct_use_budgets(
    budgets: object, outputs: list[dict[str, Any]], source_geometry: object,
) -> None:
    if (not isinstance(budgets, list) or any(not isinstance(item, dict) for item in budgets)
            or [item.get("geometry_id") for item in budgets] != [item["geometry_id"] for item in outputs]):
        raise ValueError("budget does not cover proposal output")
    if not outputs:
        return
    source = _read_common_proof(source_geometry, SourceScanGeometry)
    for output, budget in zip(outputs, budgets, strict=True):
        typed = _read_common_proof(output, OutputFootprint)
        if typed.fixed_size != source.fixed_output_size:
            raise ValueError("fixed output size does not reproduce shared source W/H")
        if budget != typed_read_model(fixed_output_coverage(typed)):
            raise ValueError("fixed-output coverage does not reproduce visible content containment")


def validate_placement_feature_record(
    value: object,
    *,
    placement_id: str,
    lane_id: str,
    output_geometry_ids: list[str],
) -> PlacementAcceptabilityFeatures:
    """Validate the frozen feature contract without re-running geometry."""

    if (
        not isinstance(value, dict)
        or set(value) != {
            "schema_id", "placement_id", "lane_id", "source_geometry_id", "template_id",
            "output_geometry_ids", "observation_ids", "evidence_group_ids", "values",
        }
        or value["schema_id"] != PLACEMENT_FEATURE_SCHEMA
        or value["placement_id"] != placement_id
        or value["lane_id"] != lane_id
        or value["output_geometry_ids"] != output_geometry_ids
        or any(not isinstance(value[key], str) or not value[key] for key in ("source_geometry_id", "template_id"))
        or any(
            not isinstance(value[key], list)
            or any(not isinstance(item, str) or not item for item in value[key])
            for key in ("output_geometry_ids", "observation_ids", "evidence_group_ids")
        )
        or not isinstance(value["values"], list)
        or any(
            not isinstance(item, dict)
            or set(item) != {"name", "unit", "value", "missing_reason", "source_fields"}
            or not isinstance(item["source_fields"], list)
            for item in value["values"]
        )
    ):
        raise ValueError("placement acceptability feature record is invalid")
    try:
        features = tuple(
            PlacementFeature(
                item["name"], PlacementFeatureUnit(item["unit"]), item["value"],
                None if item["missing_reason"] is None else PlacementFeatureMissingReason(item["missing_reason"]),
                tuple(item["source_fields"]),
            )
            for item in value["values"]
        )
        return PlacementAcceptabilityFeatures(
            placement_id=placement_id,
            lane_id=lane_id,
            source_geometry_id=value["source_geometry_id"],
            template_id=value["template_id"],
            output_geometry_ids=tuple(output_geometry_ids),
            observation_ids=tuple(ObservationId(item) for item in value["observation_ids"]),
            evidence_group_ids=tuple(ObservationId(item) for item in value["evidence_group_ids"]),
            values=features,
        )
    except (TypeError, ValueError) as error:
        raise ValueError("placement acceptability feature record is invalid") from error


def _validate_placement_proposal(
    value: object,
    *,
    lane_id: str,
    source_geometry: object,
    expected_source_extent: WorkspaceExtent,
) -> list[dict[str, Any]]:
    if (
        not isinstance(value, dict)
        or set(value) != _PLACEMENT_PROPOSAL_FIELDS
        or value["lane_id"] != lane_id
        or value["state"] not in {"generated", "unavailable"}
        or not isinstance(value["output_footprints"], list)
        or value["placement_id"] is not None
        and (
            not isinstance(value["placement_id"], str)
            or not value["placement_id"]
        )
    ):
        raise ValueError("placement proposal summary is invalid")
    outputs = value["output_footprints"]
    generated = value["state"] == "generated"
    if generated != bool(value["placement_id"] and outputs) or (
        generated and value["failure"] is not None
    ) or (not generated and (outputs or not _valid_failure(value["failure"]))):
        raise ValueError("placement proposal state is inconsistent")
    for output in outputs:
        validate_output_footprint_authority(output, expected_source_extent=expected_source_extent)
        envelope = output.get("envelope", {})
        if (
            envelope.get("lane_id") != lane_id
            or envelope.get("placement_id") != value["placement_id"]
        ):
            raise ValueError("proposal output identity is inconsistent")
    if generated and tuple(
        output["envelope"]["lane_ordinal"] for output in outputs
    ) != tuple(range(1, len(outputs) + 1)):
        raise ValueError("proposal outputs do not cover contiguous lane slots")
    _validate_direct_use_budgets(value["direct_use_budget_assessments"], outputs, source_geometry)
    if value["placement_id"] is None:
        if value["acceptability_features"] is not None:
            raise ValueError("absent placement cannot have acceptability features")
    else:
        validate_placement_feature_record(
            value["acceptability_features"], placement_id=value["placement_id"],
            lane_id=lane_id, output_geometry_ids=[item["geometry_id"] for item in outputs],
        )
    return outputs


def _validate_source_proposal(value: object) -> dict[str, Any]:
    if (
        not isinstance(value, dict)
        or set(value) != _SOURCE_PROPOSAL_FIELDS
        or value["state"] not in {"generated", "unavailable"}
        or not isinstance(value["lane_ids"], list)
        or len(set(value["lane_ids"])) != len(value["lane_ids"])
        or any(not isinstance(item, str) or not item for item in value["lane_ids"])
        or not isinstance(value["placement_ids"], list)
        or len(value["placement_ids"]) != len(value["lane_ids"])
        or any(
            item is not None and (not isinstance(item, str) or not item)
            for item in value["placement_ids"]
        )
    ):
        raise ValueError("source proposal summary is invalid")
    generated = value["state"] == "generated"
    if (
        generated
        and (
            not value["lane_ids"]
            or not all(value["placement_ids"])
            or value["failure"] is not None
        )
    ) or (
        not generated and not _valid_failure(value["failure"])
    ):
        raise ValueError("source proposal state is inconsistent")
    return value


def _validate_transform(value: object) -> bool:
    if not isinstance(value, dict) or set(value) != {
        "matrix",
        "source_extent",
        "output_extent",
    }:
        raise ValueError("deskew transform is invalid")
    matrix = value["matrix"]
    if (
        not isinstance(matrix, list)
        or len(matrix) != 3
        or any(
            not isinstance(row, list)
            or len(row) != 3
            or any(not value_validation._finite_number(item) for item in row)
            for row in matrix
        )
        or tuple(float(item) for item in matrix[2]) != (0.0, 0.0, 1.0)
    ):
        raise ValueError("deskew affine matrix is invalid")
    determinant = (
        float(matrix[0][0]) * float(matrix[1][1])
        - float(matrix[0][1]) * float(matrix[1][0])
    )
    if abs(determinant) < 1.0e-12:
        raise ValueError("deskew affine matrix is singular")
    extents = []
    for name in ("source_extent", "output_extent"):
        extent = value[name]
        if (
            not isinstance(extent, dict)
            or set(extent) != {"width", "height"}
            or type(extent["width"]) is not int
            or type(extent["height"]) is not int
            or min(extent["width"], extent["height"]) <= 0
        ):
            raise ValueError(f"deskew {name} is invalid")
        extents.append(extent)
    identity_matrix = matrix == [
        [1.0, 0.0, 0.0],
        [0.0, 1.0, 0.0],
        [0.0, 0.0, 1.0],
    ]
    return identity_matrix and extents[0] == extents[1]


def _validate_deskew_assessment(value: object) -> dict[str, Any]:
    if not isinstance(value, dict) or set(value) != {
        "deskew_applied",
        "observed_angle_degrees",
        "applied_source_rotation_degrees",
        "skip_reason",
        "transform",
    }:
        raise ValueError("deskew assessment is invalid")
    applied = value["deskew_applied"]
    observed = value["observed_angle_degrees"]
    rotation = value["applied_source_rotation_degrees"]
    reason = value["skip_reason"]
    identity = _validate_transform(value["transform"])
    if type(applied) is not bool:
        raise ValueError("deskew applied fact is invalid")
    if applied:
        if (
            not value_validation._finite_number(observed)
            or not value_validation._finite_number(rotation)
            or float(rotation) == 0.0
            or reason is not None
            or identity
        ):
            raise ValueError("applied deskew assessment is inconsistent")
    elif observed is None:
        if (
            rotation is not None
            or reason not in _DESKEW_SKIP_REASONS
            or reason in _OBSERVED_DESKEW_SKIP_REASONS
            or not identity
        ):
            raise ValueError("unavailable deskew assessment is inconsistent")
    elif (
        not value_validation._finite_number(observed)
        or rotation != 0.0
        or reason not in _OBSERVED_DESKEW_SKIP_REASONS
        or not identity
    ):
        raise ValueError("observed deskew skip is inconsistent")
    return value


def _validate_gate(record: dict[str, Any], stage: str) -> None:
    checks = record.get("checks")
    check_keys = {
        "code",
        "stage",
        "state",
        "gap",
        "failure",
        "final_review_reason",
        "evaluated",
        "blocks",
    }
    if (
        not isinstance(checks, list)
        or tuple(item.get("code") for item in checks)
        != CANDIDATE_GATE_CHECK_CODES
        or any(item.get("stage") != stage for item in checks)
        or any(set(item) != check_keys for item in checks)
    ):
        raise ValueError(f"{stage} Gate is incomplete or out of order")
    for item in checks:
        supported = item.get("state") == "supported"
        evaluated = bool(item.get("evaluated"))
        if not evaluated:
            if (
                item.get("state") != "unavailable"
                or item.get("gap") is not None
                or item.get("failure") is not None
                or item.get("final_review_reason") is not None
                or bool(item.get("blocks"))
            ):
                raise ValueError(f"{stage} Gate unevaluated check is invalid")
            continue
        failure = item.get("failure")
        failure_valid = (
            failure is None
            if supported
            else isinstance(failure, dict)
            and set(failure)
            == {
                "gap",
                "recovery",
                "minimum_missing_fact",
                "recommended_action",
                "detail",
            }
            and failure.get("gap") == item.get("gap")
            and all(
                isinstance(failure.get(key), str) and failure.get(key)
                for key in (
                    "recovery",
                    "minimum_missing_fact",
                    "recommended_action",
                    "detail",
                )
            )
        )
        if (
            supported != (item.get("gap") is None)
            or not failure_valid
            or bool(item.get("blocks")) != (not supported)
            or (stage == "candidate" and item.get("final_review_reason") is not None)
            or (
                stage == "decision"
                and supported != (item.get("final_review_reason") is None)
            )
        ):
            raise ValueError(f"{stage} Gate typed gap is inconsistent")


@lru_cache(maxsize=None)
def _common_proof_field_types(model: type) -> dict[str, Any]:
    from x5crop.detection.photo_geometry.native_optical_topology import OpticalStockTopology
    from x5crop.detection.photo_geometry.template_common_source_size import CommonSourceSizeProof
    from x5crop.detection.photo_geometry.template_photo_frame_output_size import NativePhotoFrameOutputSizeProof, NativeSourceOutputSizeProof, NativeCommonOutputSizeProof
    return get_type_hints(model, localns={"BroadAssociationResult": BroadAssociationResult,
                                        "OpticalStockTopology": OpticalStockTopology,
                                        "PhaseCompetitionScope": PhaseCompetitionScope,
                                        "CommonSourceSizeProof": CommonSourceSizeProof,
                                        "NativePhotoFrameOutputSizeProof": NativePhotoFrameOutputSizeProof,
                                        "NativeSourceOutputSizeProof": NativeSourceOutputSizeProof,
                                        "NativeCommonOutputSizeProof": NativeCommonOutputSizeProof})


_PROOF_READ_CACHE: ContextVar[dict | None] = ContextVar("report_proof_read_cache", default=None)


@lru_cache(maxsize=None)
def _common_proof_reader(kind):
    """Resolve the decoder once per declared type, including repeated raw traces."""
    origin = get_origin(kind)
    arguments = get_args(kind)
    if origin in (Union, UnionType):
        readers = tuple(_common_proof_reader(option) for option in arguments)

        def read_union(raw):
            failures = []
            for read in readers:
                try:
                    return read(raw)
                except (ValueError, TypeError) as error:
                    failures.append(str(error))
            raise ValueError("common-output proof union has no matching current type: " + "; ".join(failures))

        return read_union
    if origin is tuple:
        if len(arguments) == 2 and arguments[1] is Ellipsis:
            item_reader = _common_proof_reader(arguments[0])

            def read_repeated_tuple(raw):
                if not isinstance(raw, list):
                    raise ValueError("common-output proof tuple must be a JSON array")
                return tuple(map(item_reader, raw))

            return read_repeated_tuple
        item_readers = tuple(_common_proof_reader(option) for option in arguments)

        def read_fixed_tuple(raw):
            if not isinstance(raw, list):
                raise ValueError("common-output proof tuple must be a JSON array")
            if len(raw) != len(item_readers):
                raise ValueError("common-output proof tuple length changed")
            return tuple(read(item) for item, read in zip(raw, item_readers, strict=True))

        return read_fixed_tuple
    if kind is type(None):
        def read_none(raw):
            if raw is not None:
                raise ValueError("common-output proof requires null")
            return None

        return read_none
    if isinstance(kind, type) and issubclass(kind, Enum):
        def read_enum(raw):
            if not isinstance(raw, str):
                raise ValueError("common-output proof enum must be a string")
            return kind(raw)

        return read_enum
    if is_dataclass(kind):
        types = _common_proof_field_types(kind)
        declared = tuple((field.name, types[field.name], field.init)
                         for field in fields(kind) if not field.name.startswith("_"))
        names = frozenset(name for name, _, _ in declared)

        def read_model(raw):
            if not isinstance(raw, dict) or raw.keys() != names:
                raise ValueError(f"common-output {kind.__name__} fields changed")
            values = {}
            for name, field_type, initialize in declared:
                try:
                    decoded = _common_proof_reader(field_type)(raw[name])
                except ValueError as error:
                    raise ValueError(f"{kind.__name__}.{name}: {error}") from error
                if initialize:
                    values[name] = decoded
            return kind(**values)

        return read_model
    if kind is float:
        def read_number(raw):
            if type(raw) not in (int, float) or not math.isfinite(raw):
                raise ValueError("common-output proof requires a finite number")
            return float(raw)

        return read_number
    if kind in (int, bool):
        def read_scalar(raw):
            if type(raw) is not kind:
                raise ValueError("common-output proof scalar type changed")
            return raw

        return read_scalar
    if isinstance(kind, type) and issubclass(kind, str):
        def read_identity(raw):
            if not isinstance(raw, str):
                raise ValueError("common-output proof identity must be a string")
            return kind(raw)

        return read_identity

    def unsupported(_raw):
        raise ValueError("unsupported common-output proof field type")

    return unsupported


def _read_common_proof(value: Any, model: type) -> Any:
    """Rehydrate only explicitly allowed current evidence roots for pure owners."""
    from x5crop.detection.photo_geometry.native_raster_exterior import RasterExteriorRead
    from x5crop.detection.photo_geometry.direct_composition import DirectPhotoWindow
    from x5crop.configuration.model import ResolvedSlotCount
    from x5crop.detection.photo_geometry.native_optical_compartments import NativeOpticalCompartmentProtection
    from x5crop.detection.photo_geometry.coarse_native_association_model import (
        CoarseNativeAssociationWork, CoarseNativeLineAssociation,
    )
    from x5crop.detection.photo_geometry.native_trace_continuity import (
        NativeTraceContinuityEvidence, NativeTraceContinuityWork,
    )
    from x5crop.detection.photo_geometry.native_support_connections import NativeSupportConnectionEvidence
    from x5crop.detection.photo_geometry.sequence_connections import SequenceConnectionEvidence
    from x5crop.detection.photo_geometry.sequence_connection_model import SequenceConnectionWork
    from x5crop.detection.photo_geometry.sequence_polarity_model import SequencePolarityProof, SequencePolarityWork
    from x5crop.detection.photo_geometry.template_photo_support import PhotoDomainSupport
    from x5crop.detection.evidence.content_occupancy_model import ContentOccupancyObservationSet
    from x5crop.detection.photo_geometry.template_photo_frame_output_size import (
        NativeSourceOutputSizeProof, NativeSourceOutputSizeAssessment, NativeCommonOutputSizeProof,
    )
    from x5crop.detection.photo_geometry.source_native_size_review import SourceNativeSizeReview
    from x5crop.detection.photo_geometry.native_member_review import NativeMemberReviewPortfolio
    from x5crop.detection.photo_geometry.fixed_window_center_review import FixedWindowCenterReview
    from x5crop.detection.photo_geometry.template_global_common_size import GlobalCommonSizeRecovery
    from x5crop.detection.photo_geometry.source_geometry import SourceGeometryReconciliation
    from x5crop.detection.photo_geometry.template_current_output import (
        CurrentOutputQualification, CurrentOutputQualificationWork, InitialCrossSourceInput,
    )
    from x5crop.detection.photo_geometry.template_projection_snapshots import (
        PhaseProjectionSnapshotPortfolio, ProjectionSnapshotWork,
    )
    from x5crop.detection.photo_geometry.template_pitch import SeparatorPitchInput
    from x5crop.detection.photo_geometry.native_contact_material import NativeContactMaterialStage
    from x5crop.detection.photo_geometry.native_leading_role_front import NativeLeadingRoleStage
    from x5crop.detection.photo_geometry.native_separator_rails import NativeSeparatorRailStage
    from x5crop.detection.photo_geometry.native_frame_contact_stage import NativeFrameContactStage
    from x5crop.detection.photo_geometry.native_terminal_padding_model import NativeSourceTerminalWork
    from x5crop.detection.photo_geometry.template_contact import ContactEdgeObservation
    if model not in (OutputFootprint, DirectPhotoWindow, RasterExteriorRead, CommonOutputFootprint, CommonHOutput, CommonHOutputAuthority, CompleteCrossHeightCalibration, PhaseFitResult,
                     TerminalFrameReview, TerminalSequenceReview, ContactGapReview,
                     CrossFitCompetition, CrossRoleBinding, PhotoBoundaryObservation, CrossBoundaryFamilyResolution,
                     RobustLineFitReceipt, ConstrainedLineFitReceipt,
                     SourceScanGeometry, HolderFillAssessment, FormatPlacement, ExteriorRegionMeasurement,
                     TemplateCrossInput, CoarseStripSupport, PhotoBoundaryMeasurementSet, CrossRegistrationWorkReceipt,
                     IndependentPhaseReview, IndependentPhaseReviewPortfolio, MatchedHolder, ResolvedSlotCount, TemplatePhaseInput,
                     TemplateSpec, PhaseSourceDomain, PhotoBoundaryCoverageReceipt,
                     SeparatorBandObservation, NativeSeparatorCoreWork, BoundaryEdgeObservation, AggregateEdgeResolution,
                     AggregateEdgeWork, AggregateEdgeWorkFailure,
                     BroadMaterialTraceObservation, BroadAssociationResult,
                     AdjacencyContinuityObservation, AdjacencyObservationCoverage, OverlapEdgePairObservation,
                     SourceFrameWidthAuthority, OuterMaterialBoundaryObservation,
                     PhaseCandidateAdjacencyAssessment, PhaseCompetitionScope, CompletePhaseOutputProof,
                     NativeApertureCompartmentEvidence, NativeCompartmentWork, ContentOccupancyObservationSet,
                     ProjectionInputPhaseReviewDiagnostic, ProjectionInputPhaseRetention,
                     RegisteredCrossEvidence, SourceLaneEvidence, BasicAxisProfile,
                     CoarseNativeAssociationWork, CoarseNativeLineAssociation,
                     NativeTraceContinuityEvidence, NativeTraceContinuityWork,
                     NativeSupportConnectionEvidence,
                     SequenceConnectionEvidence, SequenceConnectionWork, SequencePolarityProof, SequencePolarityWork, PhotoDomainSupport,
                     PhotoFrameCrossCollection, PhotoFrameCrossRegistrationStage, PhotoFrameRegistrationCheckpoint,
                     TemplateMeasurementWorkReceipt, PhotoFrameOutputPlan, DetectionFailureFact,
                     NativeSourceOutputSizeProof, NativeSourceOutputSizeAssessment, SourceNativeSizeReview, NativeCommonOutputSizeProof,
                     GlobalCommonSizeRecovery, NativeMemberReviewPortfolio, FixedWindowCenterReview,
                     SourceGeometryReconciliation, CurrentOutputQualification,
                     CurrentOutputQualificationWork, InitialCrossSourceInput,
                     CoherentCrossRoleSupport, CoherentCrossRoleWork,
                     PhaseProjectionSnapshotPortfolio, ProjectionSnapshotWork, SeparatorPitchInput, GuardedRasterOrdinalEvidence,
                     NativeContactMaterialStage, ContactEdgeObservation, NativeSeparatorRailStage, NativeSourceTerminalWork,
                     NativeFrameContactStage, NativeLeadingRoleStage, SeparatorFaceExtensionStage, NativeStockPartition,
                     NativeTerminalStockFaces, NativeContactSeparatorRead, OpticalApertureOrdinalRead, SingleApertureEvidence,
                     SourceFrameWidthTopologyAssessment, DividerOrdinalMeasurement, NativeOpticalCompartmentProtection):
        raise ValueError("unsupported common-output proof root")
    cache = _PROOF_READ_CACHE.get()
    key = (id(value), model)
    if cache is not None and key in cache:
        raw, decoded = cache[key]
        if raw is value:
            return decoded

    try:
        result = _common_proof_reader(model)(value)
        # One comparison of the complete root checks every normalization and
        # derived field, without repeatedly serializing each nested subtree.
        if typed_read_model(result) != value:
            raise ValueError("common-output proof changed a derived field")
        if cache is not None:
            cache[key] = (value, result)
        return result
    except (KeyError, TypeError, AttributeError, IndexError, OverflowError) as error:
        raise ValueError("common-output proof is malformed") from error


def _read_aggregate_edge_work(value: Any) -> tuple[AggregateEdgeWork, ...]:
    """Read the registered aggregate stages without allowing an omitted prefix."""
    if not isinstance(value, list):
        raise ValueError("aggregate edge work stages must be a JSON array")
    try:
        works = tuple(_read_common_proof(item, AggregateEdgeWork) for item in value)
        validate_aggregate_edge_work_stages(works)
    except (TypeError, ValueError) as error:
        raise ValueError("aggregate edge work stages are incomplete or out of order") from error
    if typed_read_model(works) != value:
        raise ValueError("aggregate edge work stages changed their typed budget records")
    return works


def _validate_aggregate_gate_binding(record: dict[str, Any]) -> None:
    works = tuple(work for lane in record["photo_geometry"]["lanes"]
                  for work in _read_aggregate_edge_work(lane["aggregate_edge_work"]))
    if not any(work.bound_exceeded for work in works):
        return
    if (record["candidate_gate"]["passed"] or record["decision"]["gate"]["passed"]
            or record["decision"]["status"] == "approved_auto"
            or any(lane["selected_placement_id"] is not None for lane in record["photo_geometry"]["lanes"])):
        raise ValueError("unfinished aggregate resolution cannot approve or select output")
    for gate in (record["candidate_gate"], record["decision"]["gate"]):
        for check in gate["checks"]:
            if (check["evaluated"] and check["code"] in {"observation_completeness", "producer_coverage"}
                    and (check["state"] != EvidenceState.CONTRADICTED.value
                         or check["gap"] != GateGap.PRODUCER_BOUND_EXCEEDED.value)):
                raise ValueError("Gate lost the unfinished aggregate producer bound")


def _common_authority_record(lane: dict[str, Any]) -> CommonHOutputAuthority | None:
    if "common_h_output" not in lane or "common_h_authority" not in lane:
        raise ValueError("lane lost its current common H output or authority")
    common = lane["common_h_output"]
    authority = lane["common_h_authority"]
    if (common is None) != (authority is None):
        raise ValueError("common H output and authority must be retained together")
    if common is None:
        return None
    result = _read_common_proof(authority, CommonHOutputAuthority)
    if common["photo_frame_cross"] is None:
        expected = tuple(p["cross_fit"]["boundary_use"] for p in common["placements"]) if (
            common["enclosing_member_indices"]) else ()
        if result.member_boundary_uses != expected:
            raise ValueError("global common H authority changed a member boundary use")
    if (result.placement_id != common["placement_id"]
            or list(result.member_placement_ids) != [p["placement_id"] for p in common["placements"]]):
        raise ValueError("common H authority changed member identities")
    return result


def _validate_selected_output_reuse(lane: dict[str, Any], *, phase_selection=None) -> bool:
    """Bind selected output to its exact native proposal or common proof."""
    selected = lane["selected_placement_id"]
    outputs = lane["output_footprints"]
    budgets = lane["direct_use_budget_assessments"]
    if (selected is None) != (not outputs):
        raise ValueError("selected template output is incomplete")
    common = lane["common_h_output"]
    if phase_selection is not None and selected == phase_selection.placement_id:
        if (outputs != typed_read_model(phase_selection.output_footprints)
                or budgets != typed_read_model(phase_selection.direct_use_budget_assessments)):
            raise ValueError("selected common phase output or worst-member budgets changed")
        return True
    selected_common = common is not None and selected == common["placement_id"]
    if selected_common:
        authority = _common_authority_record(lane)
        if common["failure"] is not None or authority.state != EvidenceState.SUPPORTED:
            raise ValueError("selected common output lacks complete member authority")
        typed = _read_common_proof(common, CommonHOutput)
        expected_budgets = typed_read_model(tuple(common_direct_use_budget_assessment(o) for o in typed.output_footprints))
        if outputs != common["output_footprints"] or budgets != expected_budgets:
            raise ValueError("selected common output or worst-member budgets changed")
    elif selected is not None:
        proposal = lane["placement_proposal"]
        if (proposal["state"] != "generated" or proposal["placement_id"] != selected
                or proposal["output_footprints"] != outputs
                or proposal["direct_use_budget_assessments"] != budgets):
            raise ValueError("selected output does not reuse the proposal")
    elif budgets:
        raise ValueError("unselected output cannot expose selected budgets")
    return selected_common


def _validate_holder_fill_identity(lane: dict[str, Any]) -> None:
    value = lane["holder_fill_assessment"]
    outer = lane["photo_group_outer"]
    if value is None:
        if outer is not None:
            raise ValueError("photo-group outer lost its holder-fill assessment")
        return
    assessment = _read_common_proof(value, HolderFillAssessment)
    if (outer != value["outer"] or assessment.outer.placement_id != lane["selected_placement_id"]
            or assessment.outer.lane_id != lane["lane_id"]):
        raise ValueError("holder fill changed selected output identity")
    from x5crop.detection.photo_geometry.template_holder_fill import assess_holder_fill_state
    if typed_read_model(assess_holder_fill_state(assessment.outer, assessment.lane_authority)) != value:
        raise ValueError("holder-fill free space is not reproducible")


def _common_authority_comparison_record(authority: CommonHOutputAuthority) -> dict[str, Any]:
    """Compare replayed facts independently of generated local proof names."""
    record = typed_read_model(authority)
    for competition in record["enclosing_support_competitions"]:
        for fit in (competition["best"], competition["runner_up"], *competition["candidates"]):
            if fit is not None:
                fit["selected_direction"]["direction_id"] = "recomputed-direction"
                fit["longitudinal_projection_authority"]["authority_id"] = "recomputed-projection"
    return record


def _validate_common_authority_provenance(lane, production_lane, query_records) -> None:
    """Replay bounded membership and member authority, never crop selection."""
    authority = _common_authority_record(lane)
    if authority is None:
        return
    common = _read_common_proof(lane["common_h_output"], CommonHOutput)
    if common.photo_frame_cross is not None:
        # The native Frame owner replays its entire collection and authority
        # against the original lane context in validate_photo_frame_report.
        return
    phase = _read_common_proof(lane["phase_competition"], PhaseFitResult)
    cross = _read_common_proof(lane["cross_competition"], CrossFitCompetition)
    raw_work = lane["cross_registration_work"]
    registration = _read_common_proof(raw_work, CrossRegistrationWorkReceipt)
    observations = tuple(_read_common_proof(item, PhotoBoundaryObservation)
                         for item in lane["observations"]["raw_top_bottom_lines"])
    bindings = project_cross_solver_bindings(tuple(_read_common_proof(item, CrossRoleBinding)
                         for item in lane["observations"]["registered_top_bottom_bindings"]))
    coverage = membership_projection_coverage(registration.membership, observations, bindings)
    if cross.aperture_aspect_ratio_authority.consumed_for_cross_inference:
        raise ValueError("common H authority lost its original fixed-height input")
    top_queries = [item["query"] for item in query_records if item["query"]["lane_id"] == lane["lane_id"]
                   and item["query"]["purpose"] == QueryPurpose.TOP_CORRIDOR.value]
    if len(top_queries) != 1:
        raise ValueError("common H authority lost its registered top trace domain")
    template = phase.template
    if typed_read_model(template) != lane["template_spec"]:
        raise ValueError("common H authority changed its template")
    cross_input = _read_common_proof(lane["cross_input"], TemplateCrossInput)
    expected = _common_authority_comparison_record(assess_common_h_output_authority(
        common, phase=phase, cross=cross, registration=registration,
        membership_coverage=coverage, cross_input=cross_input,
    ))
    actual = _common_authority_comparison_record(authority)
    # All source and binding identities, intervals, work and authority remain exact.
    if actual != expected:
        raise ValueError("common H member authority or membership coverage is not reproducible")


def _validate_complete_height_source(
    lane, *, holder: MatchedHolder | None
) -> None:
    if "complete_height_calibration" not in lane:
        raise ValueError("source lost its complete Cross height calibration record")
    raw = lane["complete_height_calibration"]
    source = _read_common_proof(lane["source_scan_geometry"], SourceScanGeometry)
    if raw is None:
        if source.height_state.observation_ids and lane["cross_status"] != CrossFitStatus.RESOLVED.value:
            raise ValueError("unresolved Cross source H lost its complete calibration proof")
        return
    proof = _read_common_proof(raw, CompleteCrossHeightCalibration)
    if proof.source_geometry != source or holder is None:
        raise ValueError("complete Cross height changed its source identity")
    if source.scale_authority != holder.axis_scales:
        raise ValueError("source geometry changed its original holder scale authority")
    initial = SourceScanGeometry.create(
        source.frame_spec, scale_authority=holder.axis_scales
    )
    if (proof.initial_source_geometry.height_state != initial.height_state
            or proof.initial_source_geometry.width_state != source.width_state
            or proof.initial_source_geometry.scale_authority != initial.scale_authority):
        raise ValueError("complete Cross height changed its initial physical source state")
    common = lane["common_h_output"]
    if common is not None:
        placements = tuple(_read_common_proof(p, FormatPlacement) for p in common["placements"])
        if (proof.member_observation_pairs != tuple(p.cross_fit.bound_observation_ids for p in placements)
                or proof.member_height_intervals_px != tuple(p.cross_fit.height_compatibility_px for p in placements)
                or raw["group_member_indices"] != common["group_member_indices"]):
            raise ValueError("complete Cross height lost a common output member")


def _validate_complete_height_provenance(lane, production_lane) -> None:
    raw = lane.get("complete_height_calibration")
    if raw != production_lane.get("complete_height_calibration"):
        raise ValueError("development complete Cross height changed production facts")
    source = _read_common_proof(production_lane["source_scan_geometry"], SourceScanGeometry)
    prior = SourceScanGeometry.create(
        source.frame_spec, scale_authority=source.scale_authority
    )
    initial = SourceScanGeometry.from_axis_states(
        source.frame_spec, source.width_state, prior.height_state,
        scale_authority=source.scale_authority,
    )
    cross = _read_common_proof(lane["cross_competition"], CrossFitCompetition)
    inputs = _read_common_proof(lane["cross_input"], TemplateCrossInput)
    if (inputs.fixed_height_px != initial.height_state.extent_projection_px()
            or inputs.canonical_fixed_height_px != inputs.fixed_height_px.center):
        raise ValueError("Cross calibration fed its output back into the initial H input")
    initial = calibrate_source_frame_height(apply_inferred_aperture_height(
        initial, cross.aperture_aspect_ratio_authority), cross, inputs.scan_rail_witness)
    actual = None if raw is None else _read_common_proof(raw, CompleteCrossHeightCalibration)
    if actual is not None:
        initial = replace(initial, geometry_id=actual.initial_source_geometry.geometry_id)
    expected = complete_cross_height_calibration(initial,
        phase=_read_common_proof(lane["phase_competition"], PhaseFitResult),
        cross=cross,
        registration=_read_common_proof(lane["cross_registration_work"], CrossRegistrationWorkReceipt),
        observations=tuple(_read_common_proof(o, PhotoBoundaryObservation)
            for o in lane["observations"]["raw_top_bottom_lines"]),
        cross_input=inputs)
    if expected is None and actual is None:
        if (initial.width_state != source.width_state
                or initial.height_state != source.height_state
                or initial.scale_authority != source.scale_authority):
            raise ValueError("source H does not reproduce its original Cross authority")
        return
    if actual is None:
        raise ValueError("source lost its complete Cross height calibration proof")
    if expected is None or replace(expected, source_geometry=replace(expected.source_geometry,
            geometry_id=actual.source_geometry.geometry_id)) != actual:
        raise ValueError("complete Cross height does not reproduce its full physical competition")


def _validate_holder_fill_provenance(lane, production_lane, measurement, *, layout: str,
                                     phase_selection=None) -> None:
    from x5crop.detection.photo_geometry.template_holder_fill import (
        LaneLongAxisAuthority, assess_holder_fill_state, photo_group_outer_from_selected_placement,
    )

    selected_id = production_lane["selected_placement_id"]
    if lane["holder_fill_assessment"] != production_lane["holder_fill_assessment"]:
        raise ValueError("development holder fill changed production facts")
    if selected_id is None:
        if lane["holder_fill_assessment"] is not None:
            raise ValueError("unselected lane exposed holder fill")
        return
    common = lane["common_h_output"]
    phase_selected = phase_selection is not None and selected_id == phase_selection.placement_id
    if phase_selected:
        selected = phase_selection
    elif common is not None and selected_id == common["placement_id"]:
        selected = _read_common_proof(common, CommonHOutput)
    else:
        matches = [p for p in lane["placement_competition"]["placements"] if p["placement_id"] == selected_id]
        if len(matches) != 1:
            raise ValueError("holder fill selected placement is not unique")
        selected = _read_common_proof(matches[0], FormatPlacement)
    domains = [item["domain"] for item in measurement["source_lanes"]
               if item["domain"]["lane_id"] == lane["lane_id"]]
    if len(domains) != 1:
        raise ValueError("holder fill lost its source lane authority")
    work = Box(**domains[0]["work_box"])
    if layout == "vertical":
        work = Box(work.top, work.left, work.bottom, work.right)
    elif layout != "horizontal":
        raise ValueError("holder fill source layout is invalid")
    expected = assess_holder_fill_state(
        selected.photo_group_outer if phase_selected else photo_group_outer_from_selected_placement(selected),
        LaneLongAxisAuthority.from_box(lane["lane_id"], selected.width_axis, work),
    )
    if typed_read_model(expected) != lane["holder_fill_assessment"]:
        raise ValueError("holder fill does not reproduce selected W and source authority")


def _replay_terminal_pairs(expected, rows, geometry, development):
    from x5crop.detection.photo_geometry.direct_composition import DirectPhotoWindow
    from x5crop.detection.photo_geometry.native_terminal_balance import balance_terminal_windows
    from x5crop.detection.photo_geometry.template_model import SeparatorRelation

    if len(geometry["lanes"]) != 1 or geometry["lanes"][0]["phase_status"] != PhaseFitStatus.RESOLVED.value:
        raise ValueError("a terminal pair requires a single resolved sequence")
    lane = geometry["lanes"][0]
    windows = geometry["source_composition"]["windows"]
    bands = tuple(_read_common_proof(b, SeparatorBandObservation) for b in lane["separator_bands"])
    relations = tuple(_common_proof_reader(SeparatorRelation)(r)
                      for r in lane["template_alignment"]["adjacency_relations"]
                      if r.get("separator_band_observation_id") is not None)
    scale = lane["source_scan_geometry"]["scale_authority"]["width_axis_px_per_mm"]["maximum"]

    def get_pair(index, band):
        pair = _read_common_proof(windows[index], DirectPhotoWindow).terminal_pair
        if pair is not None and development is not None:
            original = development["lanes"][0]["phase_input"]
            edges = {e["observation_id"]: e for e in original["observations"]}
            samples = {t["transition_id"]: t for m in original["sequence_measurement_sets"] for t in m["transitions"]}
            if (any(typed_read_model(e) != edges.get(e.observation_id) for e in (pair.left, pair.right))
                    or any(typed_read_model(s) != samples.get(s.transition_id) for s in pair.samples)):
                raise ValueError("terminal pair does not reproduce its registered source traces")
        return pair

    return balance_terminal_windows(expected, rows, relations, bands, scale, get_pair)


def _replay_contacts(geometry, development):
    from x5crop.detection.photo_geometry.inferred_contact import contacts_from_measurements
    from x5crop.detection.photo_geometry.sequence_polarity_model import SequencePolarityProof

    # Recreate even omitted contacts from the original registered queries.
    # The output window's own sample list has no power to select the inputs.
    lane, = geometry["lanes"]
    raw = lane.get("sequence_polarity_views")
    if raw is None or raw["source"] is None:
        return None
    if development is not None:
        phase = development["lanes"][0]["phase_input"]
        if raw["source"]["measurements"] != phase["sequence_measurement_sets"]:
            raise ValueError("transport contacts changed the complete sequence measurement ledger")
    return contacts_from_measurements(_read_common_proof(raw, SequencePolarityProof).source.measurements)


def _replay_source_composition(geometry, phase_selections, development, layout):
    from x5crop.detection.photo_geometry.direct_composition import compose_source, inferred_cycle

    rows = []
    cycle = 0.
    phase_plan = None
    common_plan = None
    for lane in geometry["lanes"]:
        selected = lane.get("selected_placement_id")
        common = lane.get("common_h_output")
        phase = None if phase_selections is None else phase_selections.get(lane["lane_id"])
        if phase is not None and selected == phase.placement_id:
            if len(geometry["lanes"]) != 1:
                raise ValueError("phase composition requires one complete physical lane")
            phase_plan = phase.composition if lane.get("raster_exterior") is not None else phase.delivery_composition
            rows.extend(phase.output_footprints)
        elif common is not None and selected == common["placement_id"]:
            proof = _read_common_proof(common, CommonHOutput)
            cycle = max(cycle, inferred_cycle(proof.sequence_fit))
            rows.extend(proof.output_footprints)
            if len(geometry["lanes"]) == 1:
                common_plan = proof
        else:
            rows.extend(_read_common_proof(o, OutputFootprint) for o in lane["output_footprints"])
    expected = (common_plan.composition if common_plan is not None
                else phase_plan or compose_source(tuple(rows), cycle))
    if any(lane.get("raster_exterior") is not None for lane in geometry["lanes"]):
        from x5crop.detection.photo_geometry.native_raster_exterior import RasterExteriorRead, compose_raster_material

        if len(geometry["lanes"]) != 1:
            raise ValueError("scanner exterior cannot cross lane authority")
        lane = geometry["lanes"][0]
        read = _read_common_proof(lane["raster_exterior"], RasterExteriorRead)
        if (read.peak_bytes > lane["peak_temporary_bytes"] or read.plan.lane_id != lane["lane_id"]
                or lane.get("photo_frame_output_work") is not None
                or any(w.get("terminal_pair") is not None
                       for w in (geometry.get("source_composition") or {}).get("windows", ()))):
            raise ValueError("raster exterior lost its peak or lane")
        if lane.get("common_h_output") is not None:
            if common_plan is None and lane.get("selected_placement_id") is not None:
                raise ValueError("scanner margin cannot change the selected common output")
            parent = common_plan or _read_common_proof(lane["common_h_output"], CommonHOutput)
            original = parent.delivery_composition(_replay_contacts(geometry, development))
            scale = lane["source_scan_geometry"]["scale_authority"]["height_axis_px_per_mm"]["maximum"]
            delivery = compose_raster_material(original, parent.output_footprints, read, scale, common=parent)
            if development is not None:
                from .phase_output_validation import validate_common_content
                validate_common_content(parent, delivery, development["lanes"][0], lane, development["measurement"],
                    layout=layout, read_proof=_read_common_proof)
            expected = delivery if common_plan is not None else None
        elif expected is not None:
            scale = lane["source_scan_geometry"]["scale_authority"]["height_axis_px_per_mm"]["maximum"]
            native = None
            if phase_plan is None:
                from x5crop.detection.photo_geometry.native_optical_aperture_ordinals import OpticalApertureOrdinalRead
                from x5crop.detection.photo_geometry.native_optical_compartments import NativeOpticalCompartmentProtection
                from x5crop.detection.photo_geometry.native_registered_margin import primary_exterior_parent
                from .current_output_validation import read_current_output_records

                _, qualification = read_current_output_records(lane, read_proof=_read_common_proof)
                if (qualification is None or qualification.state != EvidenceState.SUPPORTED
                        or qualification.evidence.placement.placement_id != lane["selected_placement_id"]
                        or lane["phase_status"] != PhaseFitStatus.RESOLVED.value):
                    raise ValueError("optical exterior lost the resolved primary placement")
                ordinal = lane.get("native_optical_ordinals")
                stock = lane.get("optical_stock_topology")
                native = primary_exterior_parent(qualification.evidence,
                    _read_common_proof(ordinal, OpticalApertureOrdinalRead) if ordinal else None,
                    _read_common_proof(stock, NativeOpticalCompartmentProtection) if stock else None,
                    _read_divider_ordinals(lane))
            expected = compose_raster_material(expected, rows, read, scale, phase=phase if phase_plan else None,
                                               native=native)
    ordinary = None
    if (expected is not None and phase_plan is None and common_plan is None and len(geometry["lanes"]) == 1
            and geometry["lanes"][0].get("raster_exterior") is None):
        lane = geometry["lanes"][0]
        qualification = lane["primary_output_qualification"]
        if qualification is not None and qualification["state"] == EvidenceState.SUPPORTED.value:
            parent = qualification["evidence"]["placement"]
            if (parent["placement_id"] != lane["selected_placement_id"]
                    or lane["phase_status"] != PhaseFitStatus.RESOLVED.value):
                raise ValueError("measured placement must reproduce the resolved source phase")
            ordinary = _read_common_proof(parent, FormatPlacement)
    if expected is not None and phase_plan is None and any(
            w.get("terminal_pair") is not None for w in (geometry.get("source_composition") or {}).get("windows", ())):
        expected = _replay_terminal_pairs(expected, rows, geometry, development)
    elif common_plan is not None and geometry["lanes"][0].get("raster_exterior") is None:
        expected = common_plan.delivery_composition(_replay_contacts(geometry, development))
    elif ordinary is not None:
        from x5crop.detection.photo_geometry.measured_transport import measured_transport_windows

        expected = measured_transport_windows(ordinary, expected, primary_rows=tuple(rows))
    if (common_plan is not None or ordinary is not None) and geometry["lanes"][0].get("raster_exterior") is None:
        from x5crop.detection.photo_geometry.aperture_height_margin import measured_height_windows

        expected = measured_height_windows(common_plan or ordinary, rows, expected)
    if "source_composition" not in geometry or geometry["source_composition"] != typed_read_model(expected):
        raise ValueError("source composition does not reproduce the selected physical obligations")
    return expected


def _validate_finalization(
    record: dict[str, Any], expected_source_extent: WorkspaceExtent, *, phase_selections=None,
) -> None:
    status = record["decision"]["status"]
    finalization = record["output"]["finalization"]
    geometry = record["photo_geometry"]
    resolved = geometry["resolved_output_slots"]
    count = geometry["output_slot_count"]
    identities = geometry["slot_identities"]
    footprints = finalization["output_footprints"]
    boxes = finalization["final_boxes"]
    deskew = _validate_deskew_assessment(finalization["deskew_assessment"])
    output_files = record["output"]["output_files"]
    review_copy = record["output"]["review_copy"]
    requested = finalization["frame_export_requested"]
    expected_tiff_validation = "header_validated" if output_files else "not_created"
    development = record.get("development")
    layout = None if development is None else record["measurement"]["layout"]
    composition = _replay_source_composition(geometry, phase_selections, development, layout)
    if record["output"]["tiff_fidelity"].get("validation") != expected_tiff_validation:
        raise ValueError("TIFF validation fact is inconsistent")
    if resolved is None:
        if count is not None or identities:
            raise ValueError("unresolved slots cannot claim identities")
    elif count != sum(resolved["lane_output_slot_counts"]) or len(identities) != count:
        raise ValueError("resolved output-slot identity is inconsistent")
    if status == "approved_auto":
        if (
            not finalization["frame_export_eligible"]
            or not isinstance(count, int)
            or count <= 0
            or len(footprints) != count
            or len(boxes) != count
        ):
            raise ValueError("approved output lacks complete geometry")
        if (composition is None or not composition.supported
                or footprints != typed_read_model(composition.windows)):
            raise ValueError("final footprints changed selected output geometry")
        for lane in geometry["lanes"]:
            common = lane.get("common_h_output")
            phase = None if phase_selections is None else phase_selections.get(lane["lane_id"])
            if phase is not None and lane["selected_placement_id"] == phase.placement_id:
                _validate_selected_output_reuse(lane, phase_selection=phase)
                if any(output.source_extent != expected_source_extent for output in phase.output_footprints):
                    raise ValueError("common phase selected output changed its TIFF source extent")
            elif common is not None and lane.get("selected_placement_id") == common["placement_id"]:
                stock = lane.get("native_stock_partition")
                validate_common_h_output(common, expected_source_extent=expected_source_extent,
                    native_stock_partition=None if stock is None else _read_common_proof(stock, NativeStockPartition),
                    native_contact_separator_reads=_read_contact_separator_reads(lane),
                    divider_ordinals=_read_divider_ordinals(lane))
                _validate_selected_output_reuse(lane)
            else:
                for footprint in lane["output_footprints"]:
                    validate_output_footprint_authority(footprint, expected_source_extent=expected_source_extent)
        output_extent = deskew["transform"]["output_extent"]
        transform = AffineCoordinateTransform(
            matrix=tuple(tuple(row) for row in deskew["transform"]["matrix"]),
            source_extent=expected_source_extent,
            output_extent=WorkspaceExtent(**output_extent),
        )
        expected_boxes = [
            typed_read_model(mapped_half_open_box(
                tuple(tuple(point) for point in footprint["required_source_footprint"]),
                transform.map_point,
            ))
            for footprint in footprints
        ]
        if boxes != expected_boxes:
            raise ValueError("final output boxes disagree with physical footprints")
        for box_value in boxes:
            box = _validate_box(box_value, "final output box")
            if (
                box["left"] < 0
                or box["top"] < 0
                or box["right"] > output_extent["width"]
                or box["bottom"] > output_extent["height"]
            ):
                raise ValueError("final output box exceeds deskew extent")
        if requested and (
            not finalization["frame_export_performed"]
            or finalization["official_tiff_count"] != count
            or len(output_files) != count
            or review_copy is not None
            or record["output"]["tiff_fidelity"]["validation"]
            != "header_validated"
        ):
            raise ValueError("approved output lacks validated TIFFs")
    elif status != "needs_review" or (
        finalization["frame_export_eligible"]
        or deskew["skip_reason"]
        != DeskewSkipReason.OUTPUT_NOT_ELIGIBLE.value
        or footprints
        or boxes
    ):
        raise ValueError("review output exposed official geometry")
    if not requested and (
        finalization["frame_export_performed"]
        or finalization["official_tiff_count"] != 0
        or output_files
        or review_copy is not None
    ):
        raise ValueError("analysis-only output created production artifacts")
    if status == "needs_review" and requested and (
        finalization["frame_export_performed"]
        or finalization["official_tiff_count"] != 0
        or output_files
        or review_copy is None
    ):
        raise ValueError("review output contract is incomplete")


def _validate_independent_phase_attempt(
    lane: dict[str, Any],
    value: dict[str, Any],
    *,
    expected_source_extent: WorkspaceExtent,
    matched_holder: MatchedHolder | None,
    source_domain: PhaseSourceDomain | None = None,
) -> IndependentPhaseReview:
    """Replay the independent Review geometry without selecting it."""

    review = _read_common_proof(value, IndependentPhaseReview)
    source = _read_common_proof(lane["source_scan_geometry"], SourceScanGeometry)
    if matched_holder is None:
        raise ValueError("independent phase Review lost its scan-canvas scale authority")
    scales = matched_holder.axis_scales
    initial = SourceScanGeometry.create(
        source.frame_spec,
        scale_authority=scales,
    )
    if source.scale_authority != scales:
        raise ValueError("independent phase Review changed its holder scale authority")
    native_source = review.source_scan_geometry
    if (native_source.frame_spec != initial.frame_spec
            or native_source.width_state != initial.width_state
            or native_source.height_state != initial.height_state
            or native_source.scale_authority != initial.scale_authority):
        raise ValueError("independent phase Review inherited calibrated source geometry")
    # Source identities are allocated inside the original processing run.
    # Replay the complete physical state under that already validated identity.
    initial = replace(initial, geometry_id=native_source.geometry_id)
    diagnostic = review.phase_diagnostic
    if diagnostic.fit.template.template_id != lane["template_id"]:
        raise ValueError("independent phase Review changed its fixed template")
    if isinstance(diagnostic, SourceClippedPhaseDiagnostic) and (
        diagnostic.source_domain.source_extent != expected_source_extent
        or diagnostic.source_domain.lane_id != lane["lane_id"]
    ):
        raise ValueError("source-clipped Review changed its canonical TIFF domain")
    canonical_ids = {
        item["placement_id"]
        for item in (lane["placement_proposal"], *lane["alternative_placement_proposals"])
    } | {lane["selected_placement_id"], lane["runner_up_placement_id"],
         lane.get("cross_runner_proposal_placement_id"),
         lane["conditional_proposal_placement_id"]}
    common = lane["common_h_output"]
    if common is not None:
        canonical_ids.update((common["placement_id"], *(item["placement_id"] for item in common["placements"])))
    if review.proposal.lane_id != lane["lane_id"] or (
        review.proposal.placement_id is not None
        and review.proposal.placement_id in canonical_ids
    ):
        raise ValueError("independent phase Review entered canonical placement identities")
    outputs = _validate_placement_proposal(
        value["proposal"], lane_id=lane["lane_id"],
        source_geometry=value["source_scan_geometry"],
        expected_source_extent=expected_source_extent,
    )
    placement = review.placement
    if placement is None:
        if review.cross_choice.value == "runner_up":
            _validate_independent_phase_compose_failure(review, lane["lane_id"], source_domain)
        return review
    from x5crop.detection.photo_geometry.template_placement import compose_format_placement
    replay = compose_format_placement(
        lane_id=placement.lane_id, frame_spec=initial.frame_spec,
        source_scan_geometry=initial, sequence_fit=diagnostic.fit,
        global_lattice_authority=None, cross_fit=review.selected_cross_fit,
        width_axis=placement.width_axis, height_axis=placement.height_axis,
        width_authority_px=placement.width_authority_px,
        height_authority_px=placement.height_authority_px,
        template=diagnostic.fit.template, placement_id=placement.placement_id,
        terminal_stock_protections=terminal_stock_protections(source_domain),
    )
    replay = replace(replay, enclosing_support_aperture_authority=replace(
        replay.enclosing_support_aperture_authority,
        authority_id=placement.enclosing_support_aperture_authority.authority_id,
    ))
    if replay != placement:
        raise ValueError("independent phase Review composition is not reproducible")
    from x5crop.detection.photo_geometry.template_feasible_geometry import project_format_placement
    from x5crop.detection.photo_geometry.template_output import _footprint, joint_placement_envelope
    try:
        projection = project_format_placement(placement)
    except ValueError as error:
        from x5crop.detection.photo_geometry.template_phase_review import IndependentPhaseReviewFailureKind
        if (outputs or review.failure is None
                or review.failure.kind != IndependentPhaseReviewFailureKind.PLACEMENT_PROJECTION_UNAVAILABLE
                or review.failure.detail != str(error)):
            raise ValueError("independent phase Review generated an infeasible projection")
        return review
    if review.failure is not None and review.failure.kind.value == "placement_projection_unavailable":
        raise ValueError("independent phase Review invented its projection failure")
    if projection.extreme_evaluation_count != review.work.extreme_evaluation_count:
        raise ValueError("independent phase Review changed its projection work")
    if review.failure is not None and review.failure.kind.value == "output_unavailable":
        _validate_independent_phase_output_failure(review, projection, source_domain=source_domain,
            expected_source_extent=expected_source_extent,
            authority_profile_id=matched_holder.profile.profile_id)
        return review
    for ordinal, output in enumerate(outputs, 1):
        envelope = joint_placement_envelope(placement, projection, ordinal)
        envelope = replace(envelope, projection_id=output["envelope"]["projection_id"])
        mandatory = _footprint(placement, placement.frames[ordinal - 1], projection,
                               apply_residual=True, source_extent=expected_source_extent)
        if (typed_read_model(envelope) != output["envelope"]
                or typed_read_model(mandatory) != output["mandatory_source_footprint"]):
            raise ValueError("independent phase Review lost complete physical protection")
    from x5crop.detection.photo_geometry.template_acceptability_features import build_placement_acceptability_features
    features = None
    if review.proposal.state.value == "generated":
        features = build_placement_acceptability_features(
            placement, review.proposal.output_footprints,
            review.proposal.direct_use_budget_assessments,
        )
    elif review.work.feature_evaluation_count != 0:
        raise ValueError("unavailable independent phase Review invented feature work")
    if features != review.proposal.acceptability_features:
        raise ValueError("independent phase Review feature facts are not reproducible")
    return review


def _validate_independent_phase_output_failure(
    review, projection, *, source_domain, expected_source_extent, authority_profile_id,
):
    """Replay every started slot through the same production geometry kernel."""
    if (source_domain is None or source_domain.source_extent != expected_source_extent
            or source_domain.lane_id != review.proposal.lane_id
            or source_domain.width_axis != review.placement.width_axis):
        raise ValueError("independent phase Review output failure lacks its original source domain")
    from x5crop.detection.photo_geometry.template_output import (
        _frame, _output_footprint_from_geometry, joint_placement_envelope,
    )
    for ordinal in range(1, review.work.output_slot_count + 1):
        try:
            frame = _frame(review.placement, ordinal)
            envelope = joint_placement_envelope(review.placement, projection, ordinal)
            _output_footprint_from_geometry(review.placement, projection, frame=frame, envelope=envelope,
                source_extent=expected_source_extent, authority=source_domain.sampling_authority_box,
                authority_profile_id=authority_profile_id)
        except ValueError as error:
            if ordinal != review.work.output_evaluation_count or str(error) != review.failure.detail:
                raise ValueError("independent phase Review changed its first output failure or paid slot count") from error
            return
    raise ValueError("independent phase Review invented its output failure")


def _validate_independent_phase_compose_failure(review, lane_id, source_domain):
    """Reproduce a failed output recipe under its exact registered lane box."""
    if review.failure is None or review.failure.kind.value != "compose_unavailable":
        return
    if source_domain is None:
        raise ValueError("independent phase Review compose failure lacks its source domain")
    from x5crop.detection.photo_geometry.template_placement import compose_format_placement
    box = source_domain.sampling_authority_box
    width_axis = source_domain.width_axis
    height_axis = BoundaryAxis.Y if width_axis == BoundaryAxis.X else BoundaryAxis.X
    try:
        compose_format_placement(
            lane_id=lane_id, frame_spec=review.source_scan_geometry.frame_spec,
            source_scan_geometry=review.source_scan_geometry, sequence_fit=review.phase_diagnostic.fit,
            global_lattice_authority=None, cross_fit=review.selected_cross_fit,
            width_axis=width_axis, height_axis=height_axis,
            width_authority_px=axis_interval(box, width_axis),
            height_authority_px=axis_interval(box, height_axis),
            template=review.phase_diagnostic.fit.template, placement_id="review-compose-failure-replay",
            terminal_stock_protections=terminal_stock_protections(source_domain),
        )
    except ValueError as error:
        if str(error) != review.failure.detail:
            raise ValueError("independent phase Review changed its compose failure") from error
    else:
        raise ValueError("independent phase Review invented its compose failure")


def _validate_independent_phase_attempt_context(
    lane: dict[str, Any], value: dict[str, Any],
    *, source_domain: PhaseSourceDomain | None = None,
    parent_cross_replay: CrossFitCompetition | None = None,
) -> CrossFitCompetition | None:
    """Replay the single DIRECT-only Cross context against registered input."""

    from x5crop.detection.photo_geometry.template_phase_review import (
        IndependentPhaseReviewFailureKind, independent_phase_cross_input,
        _IndependentPhaseCrossInputError,
    )
    review = _read_common_proof(value, IndependentPhaseReview)
    diagnostic = review.phase_diagnostic
    phase = _read_common_proof(lane["phase_competition"], PhaseFitResult)
    registered = set(phase.registered_direct_observation_ids)
    if diagnostic.fit.template != phase.template or not {
        identity for identity in diagnostic.fit.binding_observation_ids
        if identity is not None
    }.issubset(registered):
        raise ValueError("independent phase Review escaped its registered phase template")
    origin = getattr(diagnostic, "original_diagnostic", diagnostic)
    if not {
        fact.observation_id
        for fact in origin.projection.input_direct_role_authority.facts
    }.issubset(registered):
        raise ValueError("independent phase Review lost its original registered ledger")
    original = _read_common_proof(lane["cross_input"], TemplateCrossInput)
    try:
        expected = independent_phase_cross_input(original, review.source_scan_geometry, diagnostic.fit)
    except ValueError as error:
        kind = (
            error.kind if isinstance(error, _IndependentPhaseCrossInputError)
            else IndependentPhaseReviewFailureKind.CROSS_INPUT_UNAVAILABLE
        )
        if review.cross_input is not None or review.failure is None or review.failure.kind != kind:
            raise ValueError("independent phase Review concealed its Cross input failure") from error
        return
    if review.cross_input != expected:
        raise ValueError("independent phase Review changed registered Cross context")
    if review.cross_choice.value == "runner_up":
        if not isinstance(parent_cross_replay, CrossFitCompetition):
            raise ValueError("independent phase Review runner lost its original parent Cross replay")
        replay = parent_cross_replay
    else:
        replay = fit_template_cross(expected)

    def comparison(fit):
        result = typed_read_model(fit)
        if result is not None:
            if result["selected_direction"] is not None:
                result["selected_direction"]["direction_id"] = "recomputed-direction"
            result["longitudinal_projection_authority"]["authority_id"] = "recomputed-projection"
        return result

    if (replay.status != review.cross_status
            or replay.failure_kind != review.cross_failure_kind
            or replay.receipt != review.cross_receipt
            or comparison(replay.best) != comparison(review.cross_best)
            or review.cross_runner_available is not None and review.cross_runner_available != (
                replay.status != CrossFitStatus.BOUND_EXCEEDED and replay.runner_up is not None)
            or review.cross_choice.value == "runner_up"
                and comparison(replay.runner_up) != comparison(review.cross_runner)):
        raise ValueError("independent phase Review Cross best or bounded work is not reproducible")
    _validate_independent_phase_compose_failure(review, lane["lane_id"], source_domain)
    return replay


def _validate_projection_input_retention(
    portfolio: IndependentPhaseReviewPortfolio | None,
    *,
    scopes: tuple[PhaseCompetitionScope, ...],
    template: TemplateSpec,
    phase_status: PhaseFitStatus,
    projection_evaluation_count: int,
    source_lane_id: str | None = None,
    source_extent: WorkspaceExtent | None = None,
    source_width_axis: BoundaryAxis | None = None,
) -> None:
    """Replay the raw projection-input selector against complete phase scopes.

    Projection-input Review records are only borrowed producer members.  The
    selector is therefore rerun from the current complete scope ledger; the
    serialized retention object (including every work counter) must be the
    exact result, rather than merely a semantically equivalent prefix.
    """

    if not isinstance(template, TemplateSpec):
        raise ValueError("projection-input selector lost its current template")
    if (
        not isinstance(scopes, tuple)
        or any(not isinstance(scope, PhaseCompetitionScope) for scope in scopes)
    ):
        raise ValueError("projection-input phase scopes are not complete typed records")
    if not isinstance(phase_status, PhaseFitStatus):
        raise ValueError("projection-input phase status is invalid")
    if source_lane_id is not None and (
        not isinstance(source_lane_id, str) or not source_lane_id
    ):
        raise ValueError("projection-input source lane identity is invalid")
    if source_extent is not None and not isinstance(source_extent, WorkspaceExtent):
        raise ValueError("projection-input source extent is invalid")
    if source_width_axis is not None and not isinstance(source_width_axis, BoundaryAxis):
        raise ValueError("projection-input source width axis is invalid")
    if type(projection_evaluation_count) is not int or projection_evaluation_count < 0:
        raise ValueError("projection-input phase receipt is invalid")
    if projection_evaluation_count and not scopes:
        raise ValueError("projection-input phase receipt lost its complete scopes")

    completed_diagnostics = ()
    if portfolio is not None:
        base_diagnostics = (
            (() if portfolio.native_phase_retention is None
             else portfolio.native_phase_retention.diagnostics)
            + (() if portfolio.source_clipped_phase_retention is None
               else portfolio.source_clipped_phase_retention.diagnostics)
        )
        expected_refit_origins = tuple(
            item.phase_diagnostic
            for item in portfolio.reviews
            if item.kind.value == "native_endpoint" and item.cross_choice.value == "best"
            and item.failure is not None
            and item.failure.kind.value == "compose_unavailable"
        )
        # The portfolio owner requires this identity already.  Reconstruct
        # the same completed prefix used by the producer, including only
        # successful intrinsic refit diagnostics.
        if tuple(item.original_diagnostic for item in portfolio.intrinsic_refits) != expected_refit_origins:
            raise ValueError("projection-input selector lost intrinsic refit origins")
        completed_diagnostics = base_diagnostics + tuple(
            item.diagnostic
            for item in portfolio.intrinsic_refits
            if item.diagnostic is not None
        )

    maximum_diagnostics = projection_input_review_capacity(
        len(completed_diagnostics)
    )
    represented_fits = tuple(item.fit for item in completed_diagnostics)

    expected: ProjectionInputPhaseRetention | None
    if (
        phase_status == PhaseFitStatus.BOUND_EXCEEDED
        or projection_evaluation_count == 0
    ):
        expected = None
    elif maximum_diagnostics == 0 or not scopes:
        expected = None
    else:
        expected = select_projection_input_phase_retention(
            scopes,
            template=template,
            maximum_diagnostics=maximum_diagnostics,
            represented_fits=represented_fits,
        )

    if expected is not None:
        scope_by_id = {scope.scope_id: scope for scope in scopes}
        for diagnostic in expected.diagnostics:
            scope = scope_by_id.get(diagnostic.scope_id)
            source = None if scope is None else scope.source_domain
            if (
                source is None
                or source_lane_id is not None and source.lane_id != source_lane_id
                or source_extent is not None and source.source_extent != source_extent
                or source_width_axis is not None and source.width_axis != source_width_axis
            ):
                raise ValueError(
                    "projection-input source scope changed its lane, extent, or width axis"
                )

    actual = None if portfolio is None else portfolio.projection_input_retention
    if expected is None:
        if actual is not None:
            raise ValueError("projection-input Review exists outside its eligible phase scope")
        return
    if portfolio is None:
        raise ValueError("projection-input metadata-only Review portfolio is missing")
    if actual != expected:
        raise ValueError("projection-input Review selection or work receipt is not reproducible")


def _portfolio_contains_projection_input(
    portfolio: IndependentPhaseReviewPortfolio,
) -> bool:
    return (
        portfolio.projection_input_retention is not None
        or any(item.kind.value == "projection_input" for item in portfolio.reviews)
    )


def _validate_independent_phase_producer_stage(lane, portfolio):
    if portfolio is None:
        return
    if "global_common_size_recovery" in lane:
        from x5crop.detection.photo_geometry.template_phase_review import IndependentPhaseReviewProducerStage
        early = lane["global_common_size_recovery"] is not None
        expected_stage = (IndependentPhaseReviewProducerStage.BEFORE_GLOBAL_SIZE_RECOVERY
            if early else IndependentPhaseReviewProducerStage.AFTER_GATE)
        if portfolio.producer_stage != expected_stage or portfolio.cross_runner_requested != (not early):
            raise ValueError("independent phase Review changed its actual producer stage or runner request")
    if "peak_temporary_bytes" in lane and portfolio.peak_temporary_bytes > lane["peak_temporary_bytes"]:
        raise ValueError("independent phase Review dropped its retained peak")


def _validate_independent_phase_review(
    lane: dict[str, Any],
    *,
    expected_source_extent: WorkspaceExtent,
    matched_holder: MatchedHolder | None,
    source_width_axis: BoundaryAxis | None = None,
    source_output_count: int | None = None,
    measurement_plan=None,
) -> IndependentPhaseReviewPortfolio | None:
    """Validate every complete physical endpoint class without selecting it."""

    if "independent_phase_review" not in lane:
        raise ValueError("lane lost its independent phase Review record")
    value = lane["independent_phase_review"]
    raw_scopes = lane.get("phase_competition_scopes")
    if raw_scopes is not None and not isinstance(raw_scopes, list):
        raise ValueError("projection-input source scopes are malformed")
    portfolio = None if value is None else _read_common_proof(
        value, IndependentPhaseReviewPortfolio
    )
    _validate_independent_phase_producer_stage(lane, portfolio)
    has_projection_input = (
        portfolio is not None and _portfolio_contains_projection_input(portfolio)
    )
    if (
        raw_scopes is None
        or "phase_status" not in lane
        or "template_spec" not in lane
    ):
        if has_projection_input:
            raise ValueError(
                "projection-input Review lacks complete source scopes, template, or phase status"
            )
        if portfolio is not None and portfolio.cross_runner_parent_context is not None:
            raise ValueError("independent runner lost its complete ordinary source parents")
        if portfolio is None:
            return None
        for review in value["reviews"]:
            _validate_independent_phase_attempt(
                lane, review, expected_source_extent=expected_source_extent,
                matched_holder=matched_holder,
            )
        return portfolio
    if has_projection_input and (
        not isinstance(lane.get("lane_id"), str) or not lane["lane_id"]
    ):
        raise ValueError("projection-input source lane identity is missing")
    scopes = tuple(_read_common_proof(item, PhaseCompetitionScope) for item in raw_scopes)
    try:
        phase_status = PhaseFitStatus(lane["phase_status"])
    except (TypeError, ValueError) as error:
        raise ValueError("projection-input phase status is invalid") from error
    current_template = _read_common_proof(lane["template_spec"], TemplateSpec)
    if current_template.template_id != lane.get("template_id"):
        raise ValueError("projection-input current template disagrees with its scalar identity")
    projection_evaluation_count = sum(
        scope.receipt.candidate_direct_role_projection_evaluation_count
        for scope in scopes
    )
    _validate_projection_input_retention(
        portfolio,
        scopes=scopes,
        template=current_template,
        phase_status=phase_status,
        projection_evaluation_count=projection_evaluation_count,
        source_lane_id=lane.get("lane_id"),
        source_extent=expected_source_extent,
        source_width_axis=source_width_axis,
    )
    if portfolio is None:
        return None
    current_domain = next((scope.source_domain for scope in scopes
        if scope.scope_id == lane.get("current_competition_scope_id")), None)
    if current_domain is None:
        domains = tuple(scope.source_domain for scope in scopes if scope.source_domain is not None)
        if domains and all(domain == domains[0] for domain in domains):
            current_domain = domains[0]
    if portfolio.cross_runner_parent_context is not None:
        from .independent_phase_runner_validation import validate_independent_phase_runner_source
        if source_output_count is None:
            raise ValueError("independent runner source budget lost its complete requested source count")
        validate_independent_phase_runner_source(lane, portfolio, source_domain=current_domain,
            source_output_count=source_output_count, expected_source_extent=expected_source_extent,
            read_proof=_read_common_proof, measurement_plan=measurement_plan)
    for review in value["reviews"]:
        _validate_independent_phase_attempt(
            lane, review, expected_source_extent=expected_source_extent,
            matched_holder=matched_holder,
            source_domain=current_domain,
        )
    return portfolio


def _validate_independent_phase_context(
    lane: dict[str, Any], production_lane: dict[str, Any],
    *, measurement: dict[str, Any], layout: str, source_extent: WorkspaceExtent,
) -> None:
    value = production_lane["independent_phase_review"]
    phase = _read_common_proof(lane["phase_competition"], PhaseFitResult)
    raw_scopes = production_lane.get("phase_competition_scopes")
    if not isinstance(raw_scopes, list):
        raise ValueError("projection-input source scopes are missing from production report")
    if raw_scopes != typed_read_model(phase.competition_scopes):
        raise ValueError("projection-input source scopes changed between reports")
    if production_lane.get("current_competition_scope_id") != phase.current_competition_scope_id:
        raise ValueError("current phase producer identity changed between reports")
    portfolio = None if value is None else _read_common_proof(value, IndependentPhaseReviewPortfolio)
    _validate_independent_phase_producer_stage(production_lane, portfolio)
    expected_template = typed_read_model(phase.template)
    if (
        lane.get("template_spec") != expected_template
        or production_lane.get("template_spec") != expected_template
    ):
        raise ValueError("projection-input current template changed between reports")
    _validate_projection_input_retention(
        portfolio,
        scopes=phase.competition_scopes,
        template=phase.template,
        phase_status=phase.status,
        projection_evaluation_count=(
            phase.receipt.candidate_direct_role_projection_evaluation_count
        ),
        source_lane_id=lane["lane_id"],
        source_extent=source_extent,
        source_width_axis=(
            BoundaryAxis.X if layout == "horizontal" else BoundaryAxis.Y
        ),
    )
    if value is None:
        return
    from .independent_phase_runner_validation import validate_independent_phase_runner_context
    validate_independent_phase_runner_context(lane, portfolio, measurement=measurement)
    for retention in (portfolio.native_phase_retention, portfolio.source_clipped_phase_retention):
        if retention is not None and retention.record_scan_count > (
            phase.receipt.candidate_direct_role_projection_evaluation_count
        ):
            raise ValueError("independent phase Review invented phase projection records")
    domains = [item for item in measurement["source_lanes"]
               if item["domain"]["lane_id"] == lane["lane_id"]]
    if len(domains) != 1:
        raise ValueError("independent phase Review lost its registered source lane")
    work = Box(**domains[0]["domain"]["work_box"])
    if layout == "vertical":
        work = Box(work.top, work.left, work.bottom, work.right)
    elif layout != "horizontal":
        raise ValueError("independent phase Review source layout is invalid")
    source_domain = PhaseSourceDomain(
        lane["lane_id"], work, source_extent,
        BoundaryAxis.X if layout == "horizontal" else BoundaryAxis.Y,
    )
    current_scope = next((scope for scope in phase.competition_scopes
                          if scope.scope_id == phase.current_competition_scope_id), None)
    if current_scope is not None and current_scope.source_domain is not None:
        captured = current_scope.source_domain
        if replace(captured, terminal_padding=(), interior_start_boundaries=(), terminal_stock_protections=(),
                   complete_aperture_roles=(), native_ordinal_roles=None) != source_domain:
            raise ValueError("terminal source scope changed canonical lane geometry")
        source_domain = captured
    if portfolio.source_clipped_phase_retention is not None and (
        portfolio.source_clipped_phase_retention.source_domain != replace(source_domain, native_ordinal_roles=None)
    ):
        raise ValueError("source-clipped Review changed its registered lane domain")
    runner_index = next((item.parent_review_index for item in portfolio.reviews
                         if item.cross_choice.value == "runner_up"), None)
    for index, (review, raw_review) in enumerate(zip(portfolio.reviews, value["reviews"], strict=True)):
        if review.cross_choice.value == "runner_up":
            continue
        replay = _validate_independent_phase_attempt_context(lane, raw_review, source_domain=source_domain)
        if index == runner_index:
            # Reuse only this exact original parent's full replay, while it
            # lives. The extra output recipe never runs another Cross.
            _validate_independent_phase_attempt_context(lane, value["reviews"][-1],
                source_domain=source_domain, parent_cross_replay=replay)
    refit_input = lane.get("intrinsic_refit_input")
    if not portfolio.intrinsic_refits:
        if refit_input is not None:
            raise ValueError("independent phase Review retained an unused refit input")
        return
    phase_input = _read_common_proof(refit_input, TemplatePhaseInput)
    observations = lane["observations"]
    if (
        phase_input.template != phase.template
        or phase_input.source_domain != source_domain
        or phase_input.holder_span_px != axis_interval(work, source_domain.width_axis)
        or typed_read_model(phase_input.observations) != observations["sequence_edges"]
        or typed_read_model(phase_input.separator_bands) != observations["separator_bands"]
        or typed_read_model(phase_input.outer_material_boundaries) != observations["outer_material_boundaries"]
        or typed_read_model(phase_input.contact_edge_observations) != observations["contact_edge_observations"]
        or typed_read_model(phase_input.overlap_edge_pair_observations) != observations["overlap_edge_pair_observations"]
        or typed_read_model(phase_input.scale_px_per_mm)
        != domains[0]["axis_scale_intervals"]["width_axis_px_per_mm"]
    ):
        raise ValueError("intrinsic phase Review changed its registered Prepared context")
    from x5crop.report.development import _measurement_set_read_model
    registered_sequence = [item for item in measurement["queries"]
                           if item["query"]["lane_id"] == lane["lane_id"]
                           and item["query"]["purpose"] == QueryPurpose.SEQUENCE_ANCHOR_WINDOW.value]
    if [_measurement_set_read_model(item) for item in phase_input.sequence_measurement_sets] != registered_sequence:
        raise ValueError("intrinsic phase Review changed its registered sequence measurements")
    for refit in portfolio.intrinsic_refits:
        if build_intrinsic_phase_refit(phase_input, refit.original_diagnostic) != refit:
            raise ValueError("intrinsic phase Review refit or work is not reproducible")


def _read_contact_separator_reads(lane):
    return tuple(_read_common_proof(row, NativeContactSeparatorRead)
                 for row in lane.get("native_contact_separator_reads", ()))


def _read_divider_ordinals(lane):
    value = lane.get("native_divider_ordinals")
    return None if value is None else _read_common_proof(value, DividerOrdinalMeasurement)


def _validate_geometry(
    record: dict[str, Any], expected_source_extent: WorkspaceExtent, *, measurement_plans=None,
):
    geometry = record["photo_geometry"]
    complete_requested = geometry.get("complete_phase_validation_requested")
    if (type(complete_requested) is not bool
            or complete_requested != (record["detail_level"] == "development")):
        raise ValueError("complete phase validation request disagrees with report detail")
    source_proposal = _validate_source_proposal(
        geometry.get("source_placement_proposal")
    )
    source_selection = geometry.get("source_placement_selection")
    if (
        not isinstance(source_selection, dict)
        or set(source_selection)
        != {
            "state",
            "failure",
            "selected_placement_ids",
            "runner_up_placement_ids",
        }
        or source_selection["state"] not in {"supported", "unavailable"}
        or not isinstance(source_selection["selected_placement_ids"], list)
        or not isinstance(source_selection["runner_up_placement_ids"], list)
        or len(source_selection["selected_placement_ids"])
        != len(source_selection["runner_up_placement_ids"])
    ):
        raise ValueError("source placement selection is invalid")
    source_selected = source_selection["state"] == "supported"
    if (
        source_selected
        and (
            not source_selection["selected_placement_ids"]
            or not all(source_selection["selected_placement_ids"])
            or source_selection["failure"] is not None
        )
    ) or (
        not source_selected
        and (
            any(source_selection["selected_placement_ids"])
            or not _valid_failure(source_selection["failure"])
        )
    ):
        raise ValueError("source placement selection state is inconsistent")
    resolved = geometry.get("resolved_slot_count")
    holder = geometry.get("matched_holder")
    matched_holder = (
        None if holder is None else _read_common_proof(holder, MatchedHolder)
    )
    if resolved is not None and (
        matched_holder is None
        or resolved["matched_holder_profile_id"] != matched_holder.profile.profile_id
        or resolved["holder_full_count"] != matched_holder.full_count
        or resolved["output_count"] != geometry["output_slot_count"]
        or (
            resolved["authority"] == "matched_holder_default_count"
            and resolved["output_count"] != resolved["holder_full_count"]
        )
        or resolved["authority"]
        not in {"matched_holder_default_count", "user_explicit_count"}
    ):
        raise ValueError("matched holder and resolved count disagree")
    lane_ids: list[str] = []
    lane_proposal_ids: list[str | None] = []
    lane_selected_ids: list[str | None] = []
    lane_runner_ids: list[str | None] = []
    if "shared_scan_geometry" not in geometry:
        raise ValueError("source selection lost its shared scan geometry")
    shared = geometry["shared_scan_geometry"]
    sources = tuple(_read_common_proof(lane["source_scan_geometry"], SourceScanGeometry)
                    for lane in geometry["lanes"])
    if matched_holder is not None and any(
        source.scale_authority != matched_holder.axis_scales for source in sources
    ):
        raise ValueError("source geometry changed its original holder scale authority")
    reconciliation = (None if not sources else SourceGeometryReconciliation(
        tuple(lane['lane_id'] for lane in geometry['lanes']), sources))
    expected_shared = None if reconciliation is None else reconciliation.source_geometry
    expected_selected_shared = expected_shared
    frame_output_sources = {}
    phase_selections = {}
    from .phase_output_validation import read_common_phase_selection
    for lane in geometry["lanes"]:
        read_photo_frame_output_records(lane, source_output_count=geometry["output_slot_count"],
                                        read_proof=_read_common_proof)
        common = None if lane["common_h_output"] is None else _read_common_proof(lane["common_h_output"], CommonHOutput)
        original = expected_shared or _read_common_proof(lane["source_scan_geometry"], SourceScanGeometry)
        from .current_output_validation import read_current_cross_recovery_source
        recovery_source = read_current_cross_recovery_source(lane,
            source_output_count=geometry["output_slot_count"], read_proof=_read_common_proof)
        output_source = photo_frame_output_source(common, recovery_source or original,
            source_output_count=geometry["output_slot_count"])
        frame_output_sources[lane["lane_id"]] = output_source
        phase = read_common_phase_selection(lane, read_proof=_read_common_proof)
        if phase is not None:
            phase_selections[lane["lane_id"]] = phase
            if lane["selected_placement_id"] == phase.placement_id:
                expected_selected_shared = phase.source_scan_geometry
                if shared != typed_read_model(expected_selected_shared):
                    raise ValueError("selected common phase changed its measured source dimensions")
        if lane.get("complete_phase_live_bytes") is not None and len(sources) != 1:
            raise ValueError("common phase production replay requires the entire source in one lane")
        if (len(sources) == 1 and common is not None and common.photo_frame_cross is not None
                and lane["selected_placement_id"] == common.placement_id):
            expected_selected_shared = output_source
    if (shared is not None) != source_selected:
        raise ValueError("shared scan geometry is selected-only source authority")
    if shared is not None:
        actual_shared = _read_common_proof(shared, SourceScanGeometry)
        if (expected_selected_shared is None or actual_shared.frame_spec != expected_selected_shared.frame_spec
                or actual_shared.width_state != expected_selected_shared.width_state
                or actual_shared.height_state != expected_selected_shared.height_state
                or actual_shared.scale_authority != expected_selected_shared.scale_authority):
            raise ValueError("shared scan geometry does not reproduce all lane states")
    if source_selected and shared is None:
        raise ValueError("selected source requires shared scan geometry")
    for lane in geometry["lanes"]:
        lane_id = lane.get("lane_id")
        if not isinstance(lane_id, str) or not lane_id:
            raise ValueError("source lane identity is invalid")
        if "aggregate_edge_work" not in lane:
            raise ValueError("source lane lost its complete aggregate edge work")
        _read_aggregate_edge_work(lane["aggregate_edge_work"])
        if not isinstance(lane.get("template_spec"), dict):
            raise ValueError("source lane lost its current complete template")
        current_template = _read_common_proof(lane["template_spec"], TemplateSpec)
        if current_template.template_id != lane.get("template_id"):
            raise ValueError("source lane current template disagrees with its scalar identity")
        if "cross_runner_proposal_placement_id" not in lane:
            raise ValueError("source lane lost its cross runner identity")
        raw_scopes = lane.get("phase_competition_scopes")
        if not isinstance(raw_scopes, list):
            raise ValueError("source lane lost its complete phase member ledger")
        scopes = tuple(_read_common_proof(item, PhaseCompetitionScope) for item in raw_scopes)
        from .phase_output_validation import validate_separator_phase_source
        independent_order = validate_separator_phase_source(
            lane, scopes, measurement_plans[lane_id], read_proof=_read_common_proof)
        from .native_terminal_padding_validation import validate_native_terminal_source
        validate_native_terminal_source(
            lane, scopes, record["measurement"], measurement_plans[lane_id], read_proof=_read_common_proof,
        )
        if "current_competition_scope_id" not in lane:
            raise ValueError("source lane lost its current phase producer identity")
        current_scope_id=lane["current_competition_scope_id"]
        if current_scope_id is not None and (
                not isinstance(current_scope_id,str) or not current_scope_id
                or sum(scope.scope_id==current_scope_id for scope in scopes)!=1):
            raise ValueError("current phase producer identity is not uniquely registered")
        if not {"complete_phase_output", "complete_phase_live_bytes", "common_phase_selection",
                "native_aperture_compartments", "guarded_raster_ordinals", "native_optical_ordinals",
                "native_compartment_work", "native_divider_work", "optical_topology_work"}.issubset(lane):
            raise ValueError("source lane lost complete phase output validation")
        if (not complete_requested and lane["complete_phase_live_bytes"] is None
                and lane["complete_phase_output"] is not None):
            raise ValueError("unrequested complete phase validation contains a result")
        phase = phase_selections.get(lane_id)
        phase_selected = phase is not None and lane["selected_placement_id"] == phase.placement_id
        complete = None
        if lane["complete_phase_output"] is not None:
            complete = _read_common_proof(lane["complete_phase_output"], CompletePhaseOutputProof)
            if complete.scopes != scopes:
                raise ValueError("complete phase output changed its producer membership")
        from .native_compartment_validation import validate_native_compartment_summary, validate_native_compartment_work
        compartments = (None if lane["native_aperture_compartments"] is None else
                        _read_common_proof(lane["native_aperture_compartments"], NativeApertureCompartmentEvidence))
        native_work = (None if lane["native_compartment_work"] is None else
                       _read_common_proof(lane["native_compartment_work"], NativeCompartmentWork))
        guarded_ordinals = (None if lane["guarded_raster_ordinals"] is None else
                            _read_common_proof(lane["guarded_raster_ordinals"], GuardedRasterOrdinalEvidence))
        optical_ordinals = (None if lane["native_optical_ordinals"] is None else
                            _read_common_proof(lane["native_optical_ordinals"], OpticalApertureOrdinalRead))
        from x5crop.detection.photo_geometry.native_leading_role_front import NativeLeadingRoleStage

        leading_raw = lane.get('native_leading_role_stage')
        leading = None if leading_raw is None else _read_common_proof(leading_raw, NativeLeadingRoleStage)
        stock_raw, face_raw = lane.get("native_stock_partition"), lane.get("native_separator_face_stage")
        stock = None if stock_raw is None else _read_common_proof(stock_raw, NativeStockPartition)
        face = None if face_raw is None else _read_common_proof(face_raw, SeparatorFaceExtensionStage)
        terminal_raw = lane.get("native_terminal_stock_faces")
        terminal = None if terminal_raw is None else _read_common_proof(terminal_raw, NativeTerminalStockFaces)
        single_raw = lane.get("native_single_aperture")
        single = None if single_raw is None else _read_common_proof(single_raw, SingleApertureEvidence)
        if (stock is None) != (face is None):
            raise ValueError("native stock partition and original faces must keep the same measurement owner")
        validate_native_compartment_work(native_work, compartments, lane, record["measurement"],
                                         measurement_plans[lane_id].pixel_bounds, read_proof=_read_common_proof,
                                         guarded=guarded_ordinals, leading=leading, separator_face=face,
                                         terminal_stock=terminal, optical_ordinals=optical_ordinals,
                                         single_aperture=single)
        from .native_terminal_stock_report import validate_terminal_stock_report

        protected_terminals, separator_reads = validate_terminal_stock_report(terminal, lane,
            record["measurement"], measurement_plans[lane_id], native_work, read_proof=_read_common_proof)
        from .native_divider_ordinal_validation import validate_divider_ordinals_report

        divider_ordinals = validate_divider_ordinals_report(
            lane, record["measurement"], measurement_plans[lane_id], read_proof=_read_common_proof,
            independent_order=independent_order)
        if complete is not None:
            from .phase_output_validation import validate_guarded_model_scene_sources
            from x5crop.detection.photo_geometry.native_cross_stock import stock_cross_traces

            stock_traces = stock_cross_traces(divider_ordinals)
            if any(m.cross_context is not None and (m.cross_context.cross_input.stock_cross_traces != stock_traces
                   or m.cross_context.cross_input.scan_rail_witness is not None)
                   for m in complete.members):
                raise ValueError('phase member changed its original Cross stock connections')

            views = lane.get("sequence_polarity_views") if guarded_ordinals or divider_ordinals else None
            validate_guarded_model_scene_sources(complete, guarded_ordinals, divider=divider_ordinals, read_proof=_read_common_proof,
                original_edges=(() if views is None else views["baseline_observations"]),
                width_scale=(None if views is None else views["source"]["normalization_baseline"]
                             ["query"]["boundary_axis_scale_px_per_mm"]["maximum"]))
        base_cross = lane.get("base_cross_registration")
        if base_cross and (base_cross.get("membership_receipt") or {}).get("rim_reduction") is not None:
            from x5crop.detection.photo_geometry.native_rim_membership import validate_rim_membership

            validate_rim_membership(_read_common_proof(base_cross, RegisteredCrossEvidence),
                                    divider_ordinals, measurement_plans[lane_id])
        aperture_roles = ()
        if single is not None:
            from .native_single_aperture_validation import validate_single_aperture

            protection, aperture_roles = validate_single_aperture(single, lane, record["measurement"],
                measurement_plans[lane_id], native_work, read_proof=_read_common_proof)
            protected_terminals += (protection,)
        if any((() if scope.source_domain is None else scope.source_domain.complete_aperture_roles)
               != aperture_roles for scope in scopes):
            raise ValueError("phase competition changed its independently measured complete aperture roles")
        optical_window = None
        if optical_ordinals is not None:
            from .native_optical_ordinal_validation import validate_optical_ordinals

            optical_window = validate_optical_ordinals(optical_ordinals,lane,record["measurement"],
                measurement_plans[lane_id],native_work,extent=expected_source_extent,read_proof=_read_common_proof)
            protected_terminals += paired_terminal_stock_protections(optical_ordinals,optical_ordinals.direction)
        if any((() if scope.source_domain is None else scope.source_domain.terminal_stock_protections)
               != protected_terminals for scope in scopes):
            raise ValueError("phase competition lost its independently measured terminal protection")
        stock_inputs = None
        if stock is not None:
            from x5crop.detection.evidence.content_occupancy_model import ContentOccupancyObservationSet
            from .native_compartment_validation import _registered_raster_inputs
            from .native_separator_face_validation import replay_separator_face_stage
            from .native_stock_partition_validation import validate_native_stock_partition

            stock_inputs = _registered_raster_inputs(stock, lane, _read_common_proof)
            registered_content = tuple(item for item in lane["native_raster_content"] if item["lane_id"] == lane_id)
            if len(registered_content) != 1:
                raise ValueError("stock partition has no unique original scene input")
            content = _read_common_proof(registered_content[0], ContentOccupancyObservationSet)
            ordered_shape = ((expected_source_extent.width, expected_source_extent.height)
                             if record["measurement"]["layout"] == "horizontal" else
                             (expected_source_extent.height, expected_source_extent.width))
            source_id = record["measurement"]["source_id"]
            stock_work = replay_separator_face_stage(face, stock, native_work, stock_inputs,
                source_id=source_id, lane_id=lane_id, source_shape=ordered_shape)
            validate_native_stock_partition(stock, stock_inputs, content, native_work,
                source_id=source_id, ordered_shape=ordered_shape, direction=lane["template_spec"]["direction"],
                count=lane["template_spec"]["count"], work=stock_work)
        if leading is not None:
            from .leading_role_validation import validate_leading_role_summary

            validate_leading_role_summary(leading, native_work, lane, record['measurement'], expected_source_extent,
                                          read_proof=_read_common_proof)
        rejected_start_boundaries = () if leading is None else leading.interior_start_boundaries
        if any((() if scope.source_domain is None else scope.source_domain.interior_start_boundaries)
               != rejected_start_boundaries for scope in scopes):
            raise ValueError('phase competition lost its original leading role counterevidence')
        if guarded_ordinals is not None:
            from .guarded_raster_ordinal_validation import validate_guarded_raster_summary

            validate_guarded_raster_summary(guarded_ordinals, native_work, lane, record["measurement"],
                                            expected_source_extent, measurement_plans[lane_id], read_proof=_read_common_proof)
        if compartments is not None:
            validate_native_compartment_summary(compartments, lane, record["measurement"], expected_source_extent)
        assessments = lane.get("retained_adjacency_assessments")
        if not isinstance(assessments, list) or len(assessments) > 2:
            raise ValueError("source lane lost its final retained adjacency assessments")
        assessed = tuple(_read_common_proof(item, PhaseCandidateAdjacencyAssessment) for item in assessments)
        terminal_work = lane.get("terminal_review_work_bound")
        from x5crop.detection.photo_geometry.template_measurement_plan_model import MAX_WORK_UNITS
        from x5crop.detection.photo_geometry.template_model import MAX_TEMPLATE_FIT_PASSES
        if ("terminal_frame_review" not in lane or "terminal_sequence_review" not in lane or type(terminal_work) is not int
                or not 0 <= terminal_work <= MAX_TEMPLATE_FIT_PASSES * MAX_WORK_UNITS):
            raise ValueError("source lane lost its terminal Review work")
        if lane["terminal_frame_review"] is not None:
            proof = _read_common_proof(lane["terminal_frame_review"], TerminalFrameReview)
            if (not terminal_work or lane.get("phase_status") != PhaseFitStatus.AMBIGUOUS.value
                    or lane.get("phase_failure_kind") != PhaseFailureKind.DISCRETE_PHASE_AMBIGUOUS.value
                    or len(assessed) != 2 or proof.frame_ordinal not in (1, current_template.count)
                    or not proof.matches_open_end(assessed[0].fit) or proof.matches_open_end(assessed[1].fit)):
                raise ValueError("terminal Review preference changed phase authority or proposal identity")
        sequence = lane["terminal_sequence_review"]
        gaps = lane.get("contact_gap_review")
        if ("contact_gap_review" not in lane or (gaps is not None) != (
                lane.get("phase_retained_proposal_basis") ==
                PhaseRetainedProposalBasis.CALIBRATED_GRID_WITH_PAIRED_GAPS.value)):
            raise ValueError("paired gap Review lost its placement basis")
        if gaps is not None:
            gaps = _read_common_proof(gaps, ContactGapReview)
            scope = next((s for s in scopes if s.scope_id == current_scope_id), None)
            if (sequence is not None or not terminal_work or len(assessed) != 2
                    or lane.get("phase_status") != PhaseFitStatus.AMBIGUOUS.value
                    or lane.get("phase_failure_kind") != PhaseFailureKind.ADJACENCY_TOPOLOGY_AMBIGUOUS.value
                    or not matches_gap_review(scope, gaps, assessed[0].fit, assessed[1].fit)):
                raise ValueError("paired gap Review lost its original records")
        if (sequence is not None) != (lane.get("phase_retained_proposal_basis") ==
                                      PhaseRetainedProposalBasis.DIRECT_SEPARATOR_AT_CLIPPED_TERMINAL.value):
            raise ValueError("terminal sequence Review lost its placement basis")
        if sequence is not None:
            from x5crop.detection.evidence.content_occupancy_model import ContentOccupancyObservationSet

            sequence = _read_common_proof(sequence, TerminalSequenceReview)
            scope = next((s for s in scopes if s.scope_id == current_scope_id), None)
            records = lane.get("native_raster_content", ())
            if (scope is None or len(records) != 1 or len(assessed) != 2
                    or lane.get("phase_status") != PhaseFitStatus.AMBIGUOUS.value
                    or lane.get("phase_failure_kind") != PhaseFailureKind.ADJACENCY_TOPOLOGY_AMBIGUOUS.value):
                raise ValueError("terminal sequence Review changed the source domain or phase authority")
            occupancy = _read_common_proof(records[0], ContentOccupancyObservationSet)
            if (terminal_sequence_review(scope, sequence.original_records, sequence.trace_span, occupancy) != sequence
                    or terminal_work < sequence_review_cost(scope, len(occupancy.observations))[0]
                    or assessed[1].fit != scope.members[sequence.original_records[0]].projected_fit
                    or assessed[0].fit.binding_observation_ids !=
                       scope.members[sequence.proposed_record].projected_fit.binding_observation_ids):
                raise ValueError("terminal sequence Review differs from the measured photos")
        if lane.get("phase_retained_proposal_basis") == (
                PhaseRetainedProposalBasis.CALIBRATED_NOMINAL_GRID_AT_CLIPPED_TERMINAL.value):
            scope = next((s for s in scopes if s.scope_id == current_scope_id), None)
            member, work, _ = (None, 0, 0) if scope is None else clipped_grid_review(scope)
            if (member is None or work > terminal_work or len(assessed) != 2
                    or lane.get("phase_status") != PhaseFitStatus.UNRESOLVED.value
                    or lane.get("phase_failure_kind") != PhaseFailureKind.NOMINAL_GRID_PHASE_ANCHOR_UNAVAILABLE.value
                    or assessed[0].fit.binding_observation_ids != member.projected_fit.binding_observation_ids):
                raise ValueError("clipped terminal Review changed the measured source or phase authority")
        from .native_optical_compartment_validation import read_optical_topology, validate_optical_compartment_attempt
        from x5crop.detection.photo_geometry.native_optical_compartments import OpticalCompartmentAttempt

        optical = read_optical_topology(lane, _read_common_proof)
        optical_work = (None if lane["optical_topology_work"] is None else
                        _read_common_proof(lane["optical_topology_work"], NativeCompartmentWork))
        bounds = measurement_plans[lane_id].pixel_bounds
        if (optical is not None and (not assessed or optical.topology is None or optical_work is None)
                or optical_work is not None and (optical_work.source_id != record["measurement"]["source_id"]
                    or optical_work.lane_id != lane_id or optical_work.source_peak_bytes > lane["peak_temporary_bytes"]
                    or optical_work.available_value_visits > bounds.max_pixel_queries
                    or optical_work.maximum_temporary_bytes != bounds.max_peak_temporary_bytes
                    or any(item is not None for item in (stock, guarded_ordinals, compartments, optical_ordinals, single,
                                                         lane.get("native_divider_ordinals"))))):
            raise ValueError("optical stock topology lost its own measurement allowance or source owner")
        if optical_work is not None:
            validate_optical_compartment_attempt(OpticalCompartmentAttempt(optical_work, optical), lane,
                expected_source_extent, source_id=record["measurement"]["source_id"], read_proof=_read_common_proof,
                topology_roles=None if optical is None else assessed[0])
        if any(item.fit.template.template_id != lane.get("template_id") for item in assessed) or (
            assessed and lane.get("phase_status") == PhaseFitStatus.RESOLVED.value
            and (assessed[0].state == EvidenceState.CONTRADICTED
                 or any(item.rejects_selected_outer(assessed[0].fit) for item in protected_terminals))
        ):
            raise ValueError("source lane contradicts its final native adjacency evidence")
        if "common_h_output" not in lane:
            raise ValueError("source lane lost its common H output assessment")
        common = lane["common_h_output"]
        if common is not None and common.get("exterior_cross_stage") is not None and (
                common["exterior_cross_stage"]["source_id"] != record["measurement"]["source_id"]):
            raise ValueError("common output borrowed exterior evidence from another TIFF")
        if (common is not None and common.get("photo_frame_cross") is None
                and common.get("exterior_cross_stage") is not None):
            stage = _read_common_proof(common, CommonHOutput).exterior_cross_stage
            bounds = measurement_plans[lane_id].pixel_bounds
            if (stage.maximum_temporary_bytes != bounds.max_peak_temporary_bytes
                    or stage.maximum_value_visits > bounds.max_pixel_queries
                    or stage.source_peak_byte_bound > lane["peak_temporary_bytes"]):
                raise ValueError("global common exterior left its original source allowance")
        validate_common_h_output(common, expected_source_extent=expected_source_extent, native_stock_partition=stock,
                                 native_contact_separator_reads=separator_reads, divider_ordinals=divider_ordinals)
        _common_authority_record(lane)
        _validate_complete_height_source(lane, holder=matched_holder)
        if common is not None:
            expected_source = frame_output_sources[lane_id]
            # A review-only height attempt remains bound to its own geometry.
            # Only the selected phase proof supplies the new shared dimensions.
            phase = phase_selections.get(lane_id)
            selected_phase = phase is not None and lane["selected_placement_id"] == phase.placement_id
            for placement in common["placements"]:
                member_source = _read_common_proof(placement["source_scan_geometry"], SourceScanGeometry)
                if (placement["lane_id"] != lane_id
                        or shared is not None and not selected_phase and placement["source_scan_geometry"] != shared
                        or member_source.frame_spec != expected_source.frame_spec
                        or member_source.width_state != expected_source.width_state
                        or member_source.height_state != expected_source.height_state
                        or member_source.scale_authority != expected_source.scale_authority):
                    raise ValueError("common H output changed lane or source authority")
        proposal_outputs = _validate_placement_proposal(
            lane.get("placement_proposal"),
            lane_id=lane_id,
            source_geometry=typed_read_model(expected_shared) if expected_shared is not None else lane.get("source_scan_geometry"),
            expected_source_extent=expected_source_extent,
        )
        proposal = lane["placement_proposal"]
        from .current_output_validation import validate_current_output_geometry
        validate_current_output_geometry(lane, reconciliation=reconciliation,
            source_id=record['measurement']['source_id'],
            output_authority_supported=(record['decision']['status'] == 'approved_auto' or any(
                check['code'] == 'selected_output_footprint' and check['evaluated']
                and check['state'] == EvidenceState.SUPPORTED.value
                for check in record['candidate_gate']['checks'])), read_proof=_read_common_proof,
            common_phase_selected=phase_selected, optical_window=optical_window, terminal_stock=terminal,
            source_extent=expected_source_extent, pixel_bounds=measurement_plans[lane_id].pixel_bounds,
            divider_ordinals=divider_ordinals, measurement=record['measurement'], resolved_count=resolved)
        alternatives = lane.get("alternative_placement_proposals")
        runner_id = lane.get("runner_up_placement_id")
        cross_runner_id = lane.get("cross_runner_proposal_placement_id")
        conditional_id = lane.get("conditional_proposal_placement_id")
        alternative_ids = [identity for identity in (runner_id, cross_runner_id, conditional_id) if identity is not None]
        if (
            not isinstance(alternatives, list)
            or [item.get("placement_id") for item in alternatives] != alternative_ids
            or len(set(alternative_ids)) != len(alternative_ids)
            or cross_runner_id is not None and (runner_id is None
                or cross_runner_id in {proposal["placement_id"], lane.get("selected_placement_id"), runner_id})
            or cross_runner_id is not None and cross_runner_id == conditional_id
            or conditional_id is not None and (
                conditional_id in {proposal["placement_id"], lane.get("selected_placement_id")}
                or lane.get("conditional_proposal_failure_kind") != CrossFailureKind.FAMILY_ASSIGNMENT_UNRESOLVED.value
            )
        ):
            raise ValueError("alternative proposals do not retain canonical and conditional identities")
        slot_count = sum(
            identity["lane_id"] == lane_id for identity in geometry["slot_identities"]
        )
        for alternative, identity in zip(alternatives, alternative_ids):
            alternative_outputs = _validate_placement_proposal(
                alternative, lane_id=lane_id, source_geometry=typed_read_model(expected_shared) if expected_shared is not None else lane.get("source_scan_geometry"),
                expected_source_extent=expected_source_extent,
            )
            if (
                alternative["placement_id"] != identity
                or alternative["placement_id"] == proposal["placement_id"]
                or alternative_outputs and len(alternative_outputs) != slot_count
            ):
                raise ValueError("alternative proposal identity or slot count is invalid")
        _validate_independent_phase_review(
            lane, expected_source_extent=expected_source_extent,
            matched_holder=matched_holder,
            measurement_plan=None if measurement_plans is None else measurement_plans[lane['lane_id']],
            source_output_count=geometry['output_slot_count'],
            source_width_axis=(
                BoundaryAxis.X
                if record["measurement"].get("layout") == "horizontal"
                else BoundaryAxis.Y
                if record["measurement"].get("layout") == "vertical"
                else None
            ),
        )
        from .source_native_size_validation import validate_source_native_size_review
        validate_source_native_size_review(lane,
            source_output_count=geometry['output_slot_count'],
            source_geometry=expected_shared or _read_common_proof(lane['source_scan_geometry'],SourceScanGeometry),
            expected_source_extent=expected_source_extent,read_proof=_read_common_proof)
        from .global_common_size_validation import validate_global_common_size_recovery
        validate_global_common_size_recovery(lane,source_output_count=geometry['output_slot_count'],
            source_geometry=expected_shared or _read_common_proof(lane['source_scan_geometry'],SourceScanGeometry),
            expected_source_extent=expected_source_extent,read_proof=_read_common_proof,
            divider_ordinals=divider_ordinals)
        from .native_member_review_validation import validate_native_member_review
        validate_native_member_review(lane, source_output_count=geometry['output_slot_count'],
            expected_source_extent=expected_source_extent, read_proof=_read_common_proof)
        from .fixed_window_center_validation import validate_fixed_window_center_review
        validate_fixed_window_center_review(lane, source_output_count=geometry['output_slot_count'],
            source_geometry=expected_shared or _read_common_proof(lane['source_scan_geometry'], SourceScanGeometry),
            expected_source_extent=expected_source_extent, read_proof=_read_common_proof)
        lane_ids.append(lane_id)
        source_lane_proposal = next(
            (item for item in (proposal, *alternatives)
             if item["state"] == "generated"
             and item["placement_id"] in {proposal["placement_id"], runner_id}),
            proposal,
        )
        if (divider_ordinals is not None and divider_ordinals.connected_optical is not None
                and divider_ordinals.connected_optical.scene_bounds and lane.get("selected_placement_id") is None
                and lane.get("phase_status") == PhaseFitStatus.AMBIGUOUS.value
                and proposal["state"] == "generated" and runner_id is not None):
            from x5crop.detection.photo_geometry.native_divider_review import divider_prefers_runner

            runner = next(item for item in alternatives if item["placement_id"] == runner_id)
            if (runner["state"] == "generated" and all(
                    b["state"] == EvidenceState.SUPPORTED.value
                    for item in (proposal, runner) for b in item["direct_use_budget_assessments"])
                    and divider_prefers_runner(divider_ordinals, *(
                        tuple(_read_common_proof(o, OutputFootprint) for o in item["output_footprints"])
                        for item in (proposal, runner)))):
                source_lane_proposal = runner
        lane_proposal_ids.append(
            source_lane_proposal["placement_id"]
            if source_lane_proposal["state"] == "generated"
            else None
        )
        outputs = lane["output_footprints"]
        budgets = lane["direct_use_budget_assessments"]
        selected_common = _validate_selected_output_reuse(lane, phase_selection=phase)
        _validate_holder_fill_identity(lane)
        if phase_selected:
            if typed_read_model(phase.photo_group_outer) != lane["photo_group_outer"]:
                raise ValueError("common phase holder fill changed the complete native member envelope")
        outputs_by_id = {item["geometry_id"]: item for item in outputs}
        alignment = lane.get("template_alignment")
        contact_edge_observations = sequence_validation._validate_contact_edge_observations(
            lane.get("contact_edge_observations")
        )
        overlap_edge_pair_observations = (
            sequence_validation._validate_overlap_edge_pair_observations(
                lane.get("overlap_edge_pair_observations")
            )
        )
        coarse = lane.get("coarse_strip_support")
        aspect_ratio = lane.get("aperture_aspect_ratio_authority")
        _validate_aperture_aspect_ratio_authority(aspect_ratio)
        enclosing_aperture = lane.get(
            "enclosing_support_aperture_authority"
        )
        _validate_enclosing_support_aperture_authority(enclosing_aperture)
        source_width = lane.get("source_frame_width_authority")
        sequence_validation._validate_source_frame_width_authority(source_width, read_proof=_read_common_proof)
        _validate_source_width_chain_work(source_width, lane)
        source_width_topology = lane.get(
            "source_frame_width_topology_assessment"
        )
        sequence_validation._validate_source_frame_width_topology_assessment(
            source_width_topology
        )
        if source_width_topology is not None and any(item["stock_adjacency_support"] is not None
                                                     for item in source_width_topology["facts"]):
            from x5crop.detection.photo_geometry.template_frame_width import (
                SourceFrameWidthAuthority, _assess_source_frame_width_topology,
            )

            from x5crop.detection.photo_geometry.native_literal_stock import literal_stock_partition
            literal = literal_stock_partition(divider_ordinals)
            if sum(owner is not None for owner in (stock, optical, literal)) != 1 or not assessed:
                raise ValueError("source W stock topology lacks its original photo and divider measurements")
            native_roles = assessed[0]
            proved = _read_common_proof(source_width_topology, SourceFrameWidthTopologyAssessment)
            width = _read_common_proof(source_width, SourceFrameWidthAuthority)
            if optical is not None:
                from x5crop.detection.photo_geometry.native_optical_topology import optical_role_inputs, optical_stock_partition
                from x5crop.detection.photo_geometry.sequence_polarity_model import SequencePolarityProof

                original, _ = optical_role_inputs(_read_common_proof(lane["sequence_polarity_views"], SequencePolarityProof))
                partition = optical_stock_partition(optical, native_roles.fit.template.direction)
            elif literal is not None:
                from .native_divider_ordinal_validation import _read_source_inputs
                original = _read_source_inputs(lane, record["measurement"], read_proof=_read_common_proof)[2]
                partition = literal
            else:
                original, partition = stock_inputs.sequence_edges, stock
            expected = _assess_source_frame_width_topology(native_roles.fit, width, native_stock_partition=partition,
                original_edges=original, direct_roles=native_roles.direct_role_authority)
            if proved != expected:
                raise ValueError("source W stock topology changed its independently associated original roles")
        if (
            (source_width["state"] == "supported")
            != isinstance(source_width_topology, dict)
            or isinstance(source_width_topology, dict)
            and source_width_topology["source_frame_width_authority_id"]
            != source_width["authority_id"]
        ):
            raise ValueError(
                "source W and its topology assessment disagree"
            )
        if (
            aspect_ratio["calibration_id"] is not None
            and (aspect_ratio["width_observation_ids"] != source_width["observation_ids"]
                 or aspect_ratio['width_authority_basis'] != source_width['basis'])
        ):
            raise ValueError(
                "aspect ratio and canonical source W authority disagree"
            )
        support_output = (
            lane.get("selected_cross_boundary_use")
            == "enclosing_support_pair"
        )
        if support_output == (
            enclosing_aperture["state"] == "not_applicable"
        ):
            raise ValueError(
                "selected cross and enclosing aperture authority disagree"
            )
        common_record = lane.get("common_h_output")
        common_selected = common_record is not None and lane["selected_placement_id"] == common_record["placement_id"]
        if phase_selected:
            if typed_read_model(phase.enclosing_support_aperture_authority) != enclosing_aperture:
                raise ValueError("common phase output changed its aperture authority summary")
            member_authorities = [p.enclosing_support_aperture_authority for p in phase.placements]
        elif common_selected:
            typed_common = _read_common_proof(common_record, CommonHOutput)
            if typed_read_model(typed_common.enclosing_support_aperture_authority) != enclosing_aperture:
                raise ValueError("common output changed its member authority summary")
            member_authorities = [p.enclosing_support_aperture_authority for p in typed_common.placements]
        for output in outputs:
            members = output["members"] if selected_common else [output]
            if common_selected and typed_common.photo_frame_cross is not None:
                ordinal = members[0]["envelope"]["lane_ordinal"]
                authorities = [member_authorities[index] for index in typed_common.frame_member_indices[ordinal - 1]]
            else:
                authorities = member_authorities if selected_common else [None]
            for member, authority in zip(members, authorities, strict=True):
                expected = typed_read_model(authority) if authority is not None else enclosing_aperture
                risk = member.get("enclosing_support_aperture_risk")
                if risk is not None and (risk["aperture_authority_id"] != expected["authority_id"]
                        or risk["aperture_authority_state"] != expected["state"]):
                    raise ValueError("output changed enclosing-support aperture authority")
        sequence_validation._validate_direct_role_aperture_domain_authority(
            lane.get("direct_role_aperture_domain_authority")
        )
        source_geometry = lane.get("source_scan_geometry")
        width_state = (
            None
            if not isinstance(source_geometry, dict)
            else source_geometry.get("width_state")
        )
        width_ids = (
            None
            if not isinstance(width_state, dict)
            else width_state.get("observation_ids")
        )
        phase_status = lane.get("phase_status")
        phase_failure_kind = lane.get("phase_failure_kind")
        phase_failure_reason = lane.get("phase_failure_reason")
        phase_retained_proposal_basis = lane.get(
            "phase_retained_proposal_basis"
        )
        cross_height_inference_basis = lane.get(
            "cross_height_inference_basis"
        )
        cross_height_projection_basis = lane.get(
            "cross_height_projection_basis"
        )
        cross_line_projection_basis = lane.get(
            "cross_line_projection_basis"
        )
        cross_status = lane.get("cross_status")
        cross_failure_kind = lane.get("cross_failure_kind")
        cross_failure_reason = lane.get("cross_failure_reason")
        cross_retained_proposal_basis = lane.get(
            "cross_retained_proposal_basis"
        )
        cross_longitudinal_projection_authority = lane.get(
            "cross_longitudinal_projection_authority"
        )
        if cross_longitudinal_projection_authority is not None:
            _validate_cross_longitudinal_projection_authority(
                cross_longitudinal_projection_authority
            )
            _validate_cross_longitudinal_projection_scope(
                cross_longitudinal_projection_authority,
                phase_status,
                phase_failure_kind,
            )
        _validate_cross_direct_support_regions(lane)
        if (
            phase_status not in _PHASE_STATUSES
            or phase_failure_kind not in _PHASE_FAILURE_KINDS
            or (phase_status == PhaseFitStatus.RESOLVED.value)
            != (
                phase_failure_kind is None
                and phase_failure_reason is None
            )
            or phase_failure_reason is not None
            and (
                not isinstance(phase_failure_reason, str)
                or not phase_failure_reason
            )
            or phase_retained_proposal_basis is not None
            and (
                # A complete long-axis proposal may remain visible while an
                # independent cross-axis gap keeps the source proposal absent.
                phase_retained_proposal_basis
                not in _PHASE_RETAINED_PROPOSAL_BASES
                or phase_status == PhaseFitStatus.RESOLVED.value
            )
            or "cross_height_inference_basis" not in lane
            or cross_height_inference_basis
            not in _CROSS_HEIGHT_INFERENCE_BASES
            or "cross_height_projection_basis" not in lane
            or cross_height_projection_basis
            not in _CROSS_HEIGHT_PROJECTION_BASES
            or "cross_line_projection_basis" not in lane
            or cross_line_projection_basis not in _CROSS_LINE_PROJECTION_BASES
            or cross_status not in _CROSS_STATUSES
            or cross_failure_kind not in _CROSS_FAILURE_KINDS
            or (cross_status == CrossFitStatus.RESOLVED.value)
            != (
                cross_failure_kind is None
                and cross_failure_reason is None
            )
            or cross_failure_reason is not None
            and (
                not isinstance(cross_failure_reason, str)
                or not cross_failure_reason
            )
            or "cross_retained_proposal_basis" not in lane
            or "cross_longitudinal_projection_authority" not in lane
            or (
                cross_longitudinal_projection_authority is None
            )
            != (
                lane.get("cross_line_projection_basis") is None
            )
            or cross_retained_proposal_basis is not None
            and (
                cross_retained_proposal_basis
                not in _CROSS_RETAINED_PROPOSAL_BASES
                or cross_status != CrossFitStatus.UNRESOLVED.value
                or (
                    cross_height_inference_basis is None
                )
                != (
                    cross_retained_proposal_basis in {
                        CrossRetainedProposalBasis.OUTERMOST_ADMISSIBLE_REGISTERED_ROLE_PAIR.value,
                        CrossRetainedProposalBasis.STATISTICAL_HEIGHT_PRIORITY_REGISTERED_ROLE_PAIR.value,
                        CrossRetainedProposalBasis.ENCLOSED_STATISTICAL_ROLE_PAIR.value,
                    }
                )
            )
        ):
            raise ValueError("phase or cross inference status is invalid")
        if (
            not isinstance(width_ids, list)
            or (source_width["state"] == "supported") != bool(width_ids)
            or source_width["state"] == "supported"
            and source_width["observation_ids"] != width_ids
        ):
            raise ValueError("source geometry and source W authority disagree")
        if (
            not isinstance(coarse, dict)
            or set(coarse)
            != {
                "long_authority",
                "short_authority",
                "long_interval_px",
                "short_interval_px",
            }
            or coarse["long_authority"]
            not in _COARSE_SUPPORT_AUTHORITIES
            or coarse["short_authority"]
            not in _SHORT_AXIS_COARSE_SUPPORT_AUTHORITIES
            or not isinstance(alignment, dict)
            or set(alignment) != _TEMPLATE_ALIGNMENT_FIELDS
            or alignment["pattern"]
            not in {"normal", "measured_relations", "unresolved"}
            or alignment["path"]
            != (
                "retained_phase_proposal"
                if phase_retained_proposal_basis is not None
                else {
                    "normal": "normal",
                    "measured_relations": "adjacency_relations",
                    "unresolved": None,
                }[alignment["pattern"]]
            )
            or phase_retained_proposal_basis is not None
            and alignment["pattern"] != "unresolved"
            or (alignment["pattern"] == "unresolved")
            != (alignment["unresolved_reason"] is not None)
            or "direct_role_aperture_domain_authority" not in lane
            or lane.get("selected_cross_boundary_use")
            not in {None, "aperture_pair", "enclosing_support_pair"}
        ):
            raise ValueError("template alignment summary is invalid")
        _validate_global_lattice_authority(
            alignment["global_lattice_authority"]
        )
        _validate_nominal_grid_evidence(
            alignment["calibrated_nominal_grid_evidence"],
            relations=alignment["adjacency_relations"],
        )
        sequence_validation._validate_adjacency_coverage(
            alignment["adjacency_observation_coverage"], read_proof=_read_common_proof,
        )
        sequence_validation._validate_adjacency_continuity(
            alignment["adjacency_continuity_observations"], read_proof=_read_common_proof,
        )
        topology_relations = sequence_validation._validate_adjacency_relations(
            alignment["adjacency_relations"]
        )
        contact_relations = {
            identity: ordinal
            for identity, (kind, ordinal) in topology_relations.items()
            if kind == "contact"
        }
        overlap_relations = {
            identity: ordinal
            for identity, (kind, ordinal) in topology_relations.items()
            if kind == "overlap"
        }
        if not set(contact_relations).issubset(contact_edge_observations):
            raise ValueError(
                "contact relation leaves the registered contact observations"
            )
        if phase_status == PhaseFitStatus.RESOLVED.value and any(
            (item["interior_refutation"] is not None or item["separator_refutation"] is not None)
            and item["observation_id"] in contact_relations
            for item in lane["contact_edge_observations"]
        ):
            raise ValueError("resolved placement used a physically refuted shared edge")
        for relation in alignment["adjacency_relations"]:
            if relation["kind"] != "contact":
                continue
            if contact_edge_observations[
                relation["contact_observation_id"]
            ] != relation["shared_edge_observation_id"]:
                raise ValueError(
                    "contact relation changed its registered physical edge"
                )
        if not set(overlap_relations).issubset(
            overlap_edge_pair_observations
        ):
            raise ValueError(
                "overlap relation leaves the registered overlap observations"
            )
        for relation in alignment["adjacency_relations"]:
            if relation["kind"] != "overlap":
                continue
            if overlap_edge_pair_observations[
                relation["overlap_observation_id"]
            ] != (
                relation["end_edge_observation_id"],
                relation["next_start_edge_observation_id"],
            ):
                raise ValueError(
                    "overlap relation changed its registered reversed edges"
                )
        registered_overlap_facts = {
            item["observation_id"]: item
            for item in lane["overlap_edge_pair_observations"]
        }
        coverage_by_ordinal = {
            item["relation_ordinal"]: item
            for item in alignment["adjacency_observation_coverage"]
        }
        for item in alignment["adjacency_continuity_observations"]:
            if item["failure_kind"] != "unbound_registered_overlap":
                continue
            pair = registered_overlap_facts.get(item["overlap_observation_id"])
            if (
                pair is None
                or item["end_observation_id"] is not None
                and item["end_observation_id"] != pair["end_edge_observation_id"]
                or item["next_start_observation_id"] is not None
                and item["next_start_observation_id"]
                != pair["next_start_edge_observation_id"]
                or item["signed_gap_interval_px"] != pair["signed_gap_interval_px"]
                or coverage_by_ordinal[item["relation_ordinal"]]["state"]
                != "complete"
            ):
                raise ValueError("unbound overlap left its registered counterevidence")
        if [
            item["relation_ordinal"]
            for item in alignment["adjacency_observation_coverage"]
        ] != [
            item["relation_ordinal"]
            for item in alignment["adjacency_continuity_observations"]
        ]:
            raise ValueError("adjacency coverage and continuity disagree")
        continuity_contacts = {
            item["contact_observation_id"]: (
                "contact",
                item["relation_ordinal"],
            )
            for item in alignment["adjacency_continuity_observations"]
            if item["kind"] == "contact"
        }
        continuity_overlaps = {
            item["overlap_observation_id"]: (
                "overlap",
                item["relation_ordinal"],
            )
            for item in alignment["adjacency_continuity_observations"]
            if item["kind"] == "overlap"
        }
        if any(
            topology_relations.get(identity) != topology
            for identity, topology in {
                **continuity_contacts,
                **continuity_overlaps,
            }.items()
        ):
            raise ValueError(
                "topology continuity leaves the selected adjacency relation"
            )
        sequence_validation._validate_direct_role_binding_authority(
            alignment["direct_role_binding_authority"]
        )
        sequence_validation._validate_outer_frame_observation_authority(
            alignment["outer_frame_observation_authority"]
        )
        sequence_validation._validate_frame_width_inference(
            alignment["frame_width_inference"]
        )
        if {item["geometry_id"] for item in outputs} != {
            item["geometry_id"] for item in budgets
        }:
            raise ValueError("budget does not cover selected output")
        _validate_nominal_grid_authority(
            lane.get("calibrated_nominal_grid_authority"),
            selected_placement_id=lane.get("selected_placement_id"),
            output_geometry_ids=set(outputs_by_id),
        )
        if not selected_common:
            _validate_direct_use_budgets(budgets, outputs, typed_read_model(expected_shared) if expected_shared is not None else lane.get("source_scan_geometry"))
        if not selected_common:
            for output in outputs:
                validate_output_footprint_authority(output, expected_source_extent=expected_source_extent)
        selected = lane["selected_placement_id"]
        boundary_uses=[member['envelope']['boundary_use'] for output in outputs
            for member in (output['members'] if selected_common else [output])]
        expected_boundary_use=(None if not boundary_uses else 'enclosing_support_pair'
            if 'enclosing_support_pair' in boundary_uses else 'aperture_pair')
        if lane["selected_cross_boundary_use"] != expected_boundary_use:
            raise ValueError("selected Cross boundary use changed output ownership")
        lane_selected_ids.append(selected)
        lane_runner_ids.append(runner_id)
        if not isinstance(lane.get("peak_temporary_bytes"), int) or lane[
            "peak_temporary_bytes"
        ] < 0:
            raise ValueError("template peak-memory fact is invalid")
    if (
        source_proposal["lane_ids"] != lane_ids
        or source_proposal["placement_ids"] != lane_proposal_ids
        or source_selection["selected_placement_ids"] != lane_selected_ids
        or source_selection["runner_up_placement_ids"] != lane_runner_ids
    ):
        raise ValueError("proposal, eligibility, and source selection disagree")
    return phase_selections


def _validate_cross_runner_proposal_ledger(
    placement: dict[str, Any],
    lane: dict[str, Any],
    production_lane: dict[str, Any],
) -> None:
    """Validate the bounded orthogonal Cross runner without re-solving it."""

    placements = placement.get("placements")
    if not isinstance(placements, list):
        raise ValueError("cross runner ledger is unavailable")
    cross_runner_id = placement.get("cross_runner_proposal_placement_id")
    conditional_id = placement.get("conditional_proposal_placement_id")
    if cross_runner_id != production_lane.get("cross_runner_proposal_placement_id"):
        raise ValueError("cross runner identity changed between production and development")
    maximum = 2 + int(cross_runner_id is not None) + int(conditional_id is not None)
    if len(placements) > maximum:
        raise ValueError("retained placement set exceeds its cross runner bound")
    if cross_runner_id is None:
        return
    if placement.get("runner_up_placement_id") is None or cross_runner_id in {
        placement.get("selected_placement_id"),
        placement.get("runner_up_placement_id"),
        conditional_id,
    }:
        raise ValueError("cross runner acquired canonical or conditional identity")
    member = next(
        (item for item in placements if item.get("placement_id") == cross_runner_id),
        None,
    )
    if member is None:
        raise ValueError("cross runner identity is missing from retained placements")
    if (
        member.get("sequence_fit") != lane["phase_competition"].get("best")
        or member.get("cross_fit") != lane["cross_competition"].get("runner_up")
    ):
        raise ValueError("cross runner placement changed its phase or Cross owner")


def _validate_phase_candidate_projection(
    value: object,
    fit: object,
) -> None:
    if value is None:
        return
    if not isinstance(value, dict) or set(value) != {
        "input_direct_role_authority",
        "outcome",
        "basis",
        "projected_out_bindings",
        "retained_direct_constraint_rank",
        "reason",
    }:
        raise ValueError("phase-candidate projection schema is invalid")
    authority = value["input_direct_role_authority"]
    sequence_validation._validate_direct_role_binding_authority(authority)
    assert isinstance(authority, dict)
    facts = authority["facts"]
    projected = value["projected_out_bindings"]
    if not isinstance(projected, list):
        raise ValueError("phase-candidate authority facts are invalid")
    assert isinstance(facts, list)
    projected_fields = {"role_index", "observation_id"}
    if any(
        not isinstance(item, dict) or set(item) != projected_fields
        for item in projected
    ):
        raise ValueError("phase-candidate projected binding schema is invalid")
    projected_pairs = tuple(
        (item["role_index"], item["observation_id"])
        for item in projected
    )
    if projected_pairs != tuple(sorted(set(projected_pairs))):
        raise ValueError("phase-candidate projected bindings are not canonical")
    unavailable_pairs = tuple(
        (item["role_index"], item["observation_id"])
        for item in facts
        if item["state"] == "unavailable"
    )
    outcome = value["outcome"]
    rank = value["retained_direct_constraint_rank"]
    reason = value["reason"]
    outcomes = {
        "unchanged",
        "direct_separator_refit",
        "direct_lattice_refit",
        "projected",
        "calibrated_nominal_grid",
        "direct_role_contradiction",
        "adjacency_material_conflict",
        "topology_binding_unavailable",
        "calibrated_nominal_grid_unavailable",
        "calibrated_nominal_grid_conflict",
        "direct_lattice_conflict",
        "nominal_grid_phase_anchor_unavailable",
        "refit_unavailable",
        "discrete_identity_changed",
    }
    basis = value["basis"]
    expected_basis = {
        "unchanged": "direct_bindings",
        "direct_separator_refit": "direct_separator_gap",
        "direct_lattice_refit": "native_width_pitch",
        "projected": "direct_rank_three",
        "calibrated_nominal_grid": "calibrated_nominal_grid",
    }.get(outcome)
    state = authority["state"]
    state_matches_outcome = {
        "supported": outcome
        in {
            "unchanged",
            "adjacency_material_conflict",
            "direct_separator_refit",
            "direct_lattice_refit",
            "calibrated_nominal_grid",
            "calibrated_nominal_grid_unavailable",
            "calibrated_nominal_grid_conflict",
            "nominal_grid_phase_anchor_unavailable",
            "topology_binding_unavailable",
            "refit_unavailable",
            "discrete_identity_changed",
        },
        "contradicted": outcome == "direct_role_contradiction",
        "unavailable": outcome
        not in {"unchanged", "direct_role_contradiction"},
    }[state]
    if (
        outcome not in outcomes
        or outcome == "direct_lattice_refit" and (state != "supported" or rank != 3)
        or basis != expected_basis
        or not isinstance(rank, int)
        or isinstance(rank, bool)
        or not 0 <= rank <= 3
        or (
            outcome
            in {
                "unchanged",
                "direct_separator_refit",
                "direct_lattice_refit",
                "projected",
                "calibrated_nominal_grid",
            }
        )
        != (reason is None)
        or reason is not None
        and (not isinstance(reason, str) or not reason)
        or not state_matches_outcome
        or (outcome == "projected" and rank != 3)
        or (
            authority["state"] == "unavailable"
            and projected_pairs != unavailable_pairs
        )
        or (authority["state"] != "unavailable" and projected_pairs)
    ):
        raise ValueError("phase-candidate projection contract is invalid")
    if fit is None or not isinstance(fit, dict):
        if outcome == "direct_role_contradiction":
            return
        raise ValueError("phase-candidate projection has no candidate")
    bindings = fit.get("role_bindings")
    if not isinstance(bindings, list):
        raise ValueError("phase-candidate binding ledger is invalid")
    if outcome in {
        "direct_separator_refit",
        "direct_lattice_refit",
        "projected",
        "calibrated_nominal_grid",
    }:
        for role_index, observation_id in projected_pairs:
            if (
                not isinstance(role_index, int)
                or not 0 <= role_index < len(bindings)
                or bindings[role_index] is not None
                and bindings[role_index].get("use") == "phase_anchor"
            ):
                raise ValueError("projected binding still owns phase geometry")
        for fact in facts:
            if fact["state"] != "supported":
                continue
            role_index = fact["role_index"]
            if (
                not isinstance(role_index, int)
                or not 0 <= role_index < len(bindings)
                or not isinstance(bindings[role_index], dict)
                or bindings[role_index].get("use")
                not in {"phase_anchor", "local_refinement"}
                or bindings[role_index].get("observation_id")
                != fact["observation_id"]
            ):
                raise ValueError("retained direct role lost its native binding")


def _validate_source_width_chain_work(source_width, work) -> None:
    """Match canonical retained/visited work to the one saved attempt body."""
    body = source_width["connected_native_evidence"]
    if body is None and source_width["failure_kind"] == "connected_native_chain_unavailable":
        raise ValueError("failed source W native-chain attempt lost its original inputs and cost")
    authority = _read_common_proof(source_width, SourceFrameWidthAuthority)
    expected = {
        "source_width_chain_retained_bytes": authority.evidence_retained_byte_bound,
        "source_width_chain_value_visit_bound": authority.evidence_value_visit_bound,
    }
    if (not isinstance(work, dict)
            or any(type(work.get(key)) is not int or work[key] != value for key, value in expected.items())):
        raise ValueError("source W native-chain work changed its complete original attempt")


def _validate_connected_source_width_provenance(lane, production_lane, query_records) -> None:
    """Bind the original W scope to native ledgers, without rebuilding a fit."""
    from types import SimpleNamespace
    from x5crop.detection.photo_geometry.template_direct_role_authority import (
        DirectRoleAuthorityBasis, DirectRoleInputPreparation, intrinsic_direct_role_authority_bases,
    )
    from x5crop.detection.photo_geometry.template_model import ContactRelation, SeparatorRelation
    from x5crop.detection.photo_geometry.template_phase_observations import prepare_projection_facts

    raw = lane["source_frame_width_authority"]
    if raw != production_lane["source_frame_width_authority"]:
        raise ValueError("development changed its original source W authority")
    _validate_source_width_chain_work(raw, lane["measurement_work"])
    if (raw["connected_native_evidence"] is None
            and raw["native_complete_width_component"] is None
            and not raw["lattice_gap_dependencies"]):
        return
    authority = _read_common_proof(raw, SourceFrameWidthAuthority)
    proof = authority.connected_native_evidence
    observations = lane["observations"]
    edges = tuple(_read_common_proof(item, BoundaryEdgeObservation) for item in observations["sequence_edges"])
    bands = tuple(_read_common_proof(item, SeparatorBandObservation) for item in observations["separator_bands"])
    outer = tuple(_read_common_proof(item, OuterMaterialBoundaryObservation)
                  for item in observations["outer_material_boundaries"])
    edge_by_id = {item.observation_id: item for item in edges}
    band_by_id = {item.observation_id: item for item in bands}
    component = authority.native_complete_width_component
    if component is not None:
        for pair in component.pairs:
            for fact, full in ((pair.start_fact, pair.start_full_px), (pair.end_fact, pair.end_full_px)):
                edge = edge_by_id.get(fact.observation_id)
                if (edge is None or edge.effective_full_position_interval_px != full
                        or edge.trace_coordinates_px != fact.trace_coordinates_px):
                    raise ValueError("native source W component changed its original boundary inputs")
    for dependency in authority.lattice_gap_dependencies:
        band = band_by_id.get(dependency.separator_band_observation_id)
        if (band is None or {band.left_edge_observation_id, band.right_edge_observation_id}
                != {dependency.end_edge_observation_id, dependency.next_start_edge_observation_id}):
            raise ValueError("source W lattice prefix changed its original measured gap parents")
    if proof is None:
        return
    if (len(edge_by_id) != len(edges) or len(band_by_id) != len(bands)
            or any(edge_by_id.get(item.observation_id) != item for item in proof.native_edges)
            or any(band_by_id.get(item.observation_id) != item for item in proof.separator_bands)):
        raise ValueError("connected source W changed or borrowed original native parents")
    phase_input = _read_common_proof(lane["phase_input"], TemplatePhaseInput)
    if proof.count != phase_input.template.count or proof.direction != phase_input.template.direction:
        raise ValueError("connected source W changed its original template scope")
    measurements = tuple(_read_common_proof(
        {field.name: item[field.name] for field in fields(PhotoBoundaryMeasurementSet)}, PhotoBoundaryMeasurementSet)
        for item in query_records if item["query"]["lane_id"] == lane["lane_id"]
        and item["query"]["purpose"] == QueryPurpose.SEQUENCE_ANCHOR_WINDOW.value)
    if not measurements:
        raise ValueError("connected source W lost its original intrinsic measurement ledger")
    preparation = DirectRoleInputPreparation(edges, bands, measurements, outer)
    # Only template direction/gap are read by the native input ledger. No p,
    # W, ordinal assignment, final member facts or inferred role enters it.
    ledger = preparation.ledger_for(SimpleNamespace(template=phase_input.template), edges, bands, measurements, outer)
    intrinsic = intrinsic_direct_role_authority_bases(edges, measurements)
    native_facts, _, native = prepare_projection_facts(edges, bands,
        maximum_material_gap_px=phase_input.template.gap_prior_px.maximum,
        registered_trace_positions_px=measurements[0].query.trace_positions_px)
    native_groups = {item.observation_id:item.evidence_group_id for item in native_facts}
    facts = {item.role_index: item for item in proof.role_facts}
    contact_roles = {index for relation in proof.adjacency_relations if isinstance(relation, ContactRelation)
                     for index in (2*relation.relation_ordinal-1, 2*relation.relation_ordinal)}
    for fact in proof.role_facts:
        edge = edge_by_id.get(fact.observation_id)
        anchor = (authority.placement_phase_anchor_observation_ids[fact.role_index]
                  if authority.state == EvidenceState.SUPPORTED else None)
        supporting = (authority.supporting_role_observation_ids[fact.role_index]
                      if authority.state == EvidenceState.SUPPORTED else None)
        if (edge is None or anchor is not None and anchor != fact.observation_id
                or supporting is not None and supporting != fact.observation_id
                or fact.has_topology_independent_coordinate_authority
                and fact.evidence_group_id != native_groups[edge.observation_id]
                or fact.independent_support_region_count != ledger.support_region_counts[edge.observation_id]
                or fact.trace_coordinates_px != edge.trace_coordinates_px):
            raise ValueError("connected source W changed its original role mapping or native support")
        if not fact.has_topology_independent_coordinate_authority:
            continue
        role_key = (edge.observation_id, fact.role)
        role_qualified = (not edge.qualified_anchor_roles and fact.role_index not in contact_roles
                          or fact.role in edge.qualified_anchor_roles
                          or role_key in ledger.supported_material_roles)
        raw_bases = set(intrinsic.get(edge.observation_id, ())) if role_qualified else set()
        end_index = fact.role_index if fact.role == BoundaryRole.END else fact.role_index-1
        end, start = facts.get(end_index), facts.get(end_index+1)
        if (end is not None and start is not None
                and (end.observation_id, start.observation_id) in ledger.source_wide_pairs):
            raw_bases.add(DirectRoleAuthorityBasis.SEPARATOR_PAIR)
        if DirectRoleAuthorityBasis.NATIVE_COMPARTMENT_FACE in fact.bases:
            from x5crop.detection.photo_geometry.model import SPATIAL_SUPPORT_REGION_COUNT, independent_spatial_support_count
            from x5crop.detection.photo_geometry.observation_types import BoundaryEdgeMeasurementBasis
            divider = _read_divider_ordinals(production_lane)
            regions = independent_spatial_support_count(measurements[0].query.trace_positions_px, edge.trace_coordinates_px)
            wide = regions == SPATIAL_SUPPORT_REGION_COUNT - 1
            if (divider is None or divider.paired_scenes is None or phase_input.source_domain is None
                    or divider.roles != phase_input.source_domain.native_ordinal_roles
                    or divider.lane_id != lane["lane_id"]
                    or (len(divider.roles.compartments), divider.roles.direction) != (proof.count, proof.direction)
                    or end is None or start is None or fact.role_index in contact_roles
                    or (end.observation_id, start.observation_id) not in ledger.partial_height_pairs
                    or (end.observation_id, start.observation_id) in ledger.source_wide_pairs
                    or edge.measurement_basis != BoundaryEdgeMeasurementBasis.DIRECT_TRACE
                    or not wide and regions != SPATIAL_SUPPORT_REGION_COUNT
                    or fact.independent_support_region_count != regions
                    or fact.bases != (DirectRoleAuthorityBasis.NATIVE_COMPARTMENT_FACE,)):
                raise ValueError("connected source W face lost its original ordinal or direct pair")
            peer = end if fact.role == BoundaryRole.START else start
            sign = proof.direction if fact.role == BoundaryRole.START else -proof.direction
            ids = tuple(face.face_id for face in divider.stock_faces if face.common_cuts
                        and bool(face.transverse_radius) == wide and (face.regional_edge_id is not None) == wide
                        and (not wide or len(face.common_cuts) == 1)
                        and (face.role_index, face.edge_id, face.partner_id, face.raw_ids)
                        == (fact.role_index, fact.observation_id, peer.observation_id, edge.transition_ids))
            if edge.polarity != sign or len(ids) != 1 or ids != fact.supporting_native_compartment_face_ids:
                raise ValueError("connected source W borrowed a stock face from another edge")
            raw_bases.add(DirectRoleAuthorityBasis.NATIVE_COMPARTMENT_FACE)
        declared = set(fact.bases) - {DirectRoleAuthorityBasis.SHARED_CONTACT_EDGE,
                                    DirectRoleAuthorityBasis.OUTER_MATERIAL_BOUNDARY}
        if (not declared or not declared <= raw_bases
                or DirectRoleAuthorityBasis.PARTIAL_HEIGHT_SEPARATOR_PAIR in fact.bases
                or end is not None and start is not None
                and ledger.reversed_normal_pair_conflicts.get((end.observation_id, start.observation_id))
                or ledger.contradicted_component_role_conflicts.get(role_key)
                or role_key not in ledger.supported_material_roles and ledger.conflicts_by_edge_role.get(role_key)):
            raise ValueError("connected source W borrowed coordinate authority from another role or member")
    if authority.state != EvidenceState.SUPPORTED:
        return
    for relation in proof.adjacency_relations:
        if not isinstance(relation, SeparatorRelation) or not relation.is_measured:
            continue
        end = facts.get(2*relation.relation_ordinal-1)
        start = facts.get(2*relation.relation_ordinal)
        if (end is None or start is None or relation.end_edge_observation_id != end.observation_id
                or relation.next_start_edge_observation_id != start.observation_id):
            raise ValueError("connected source W changed its original measured adjacency scope")


def _validate_terminal_projection(phase, member, source_w, edges):
    # The selected projection precedes placement-bound W and the final
    # adjacency ledger. Replay both width operations from the original fit.
    fit = member.projected_fit
    if source_w.state == EvidenceState.SUPPORTED:
        before = replace(phase, best=fit, retained_adjacency_assessments=())
        fit = apply_placement_source_frame_width(before, source_w).best
    if source_w.state == EvidenceState.SUPPORTED or fit.calibrated_nominal_grid_fit_state is None:
        fit = apply_correlated_frame_width_inference(
            fit, source_frame_width_authority=source_w,
            direct_role_authority=phase.direct_role_binding_authority, sequence_edges=edges,
            projected_counterevidence_role_indices=tuple(sorted({
                binding.role_index for binding in member.projection.projected_out_bindings})))
    if fit != phase.best:
        raise ValueError("clipped terminal Review changed the projected placement")


def _validate_retained_adjacency_assessments(lane, production_lane, query_records, content=()) -> None:
    """Replay every final retained mapping with its own native role ledger."""

    phase = _read_common_proof(lane["phase_competition"], PhaseFitResult)
    source_w = _read_common_proof(lane["source_frame_width_authority"], SourceFrameWidthAuthority)
    measurements = tuple(_read_common_proof(
        {field.name: record[field.name] for field in fields(PhotoBoundaryMeasurementSet)},
        PhotoBoundaryMeasurementSet,
    ) for record in query_records if record["query"]["lane_id"] == lane["lane_id"]
      and record["query"]["purpose"] == QueryPurpose.SEQUENCE_ANCHOR_WINDOW.value)
    observations = lane["observations"]
    edges = tuple(_read_common_proof(item, BoundaryEdgeObservation) for item in observations["sequence_edges"])
    bands = tuple(_read_common_proof(item, SeparatorBandObservation) for item in observations["separator_bands"])
    overlaps = tuple(_read_common_proof(item, OverlapEdgePairObservation) for item in observations["overlap_edge_pair_observations"])
    outer = tuple(_read_common_proof(item, OuterMaterialBoundaryObservation)
                  for item in observations["outer_material_boundaries"])
    domain = lane["phase_input"]["source_domain"]
    source_domain = None if domain is None else _read_common_proof(domain, PhaseSourceDomain)
    proof, work, peak = (terminal_review_order(phase.best, phase.runner_up, source_domain, edges, bands, measurements)
                         if phase.accepts_terminal_review else (None, 0, 0))
    charged = phase.receipt.terminal_review_work_bound
    sequence = phase.terminal_sequence_review
    gaps = phase.contact_gap_review
    if production_lane.get("contact_gap_review") != typed_read_model(gaps):
        raise ValueError("paired gap Review changed between production and development")
    if production_lane.get("terminal_sequence_review") != typed_read_model(sequence):
        raise ValueError("terminal sequence Review changed between production and development")
    if (phase.failure_kind == PhaseFailureKind.ADJACENCY_TOPOLOGY_AMBIGUOUS
            and charged and phase.current_competition_scope_id is not None):
        scope = next(s for s in phase.competition_scopes if s.scope_id == phase.current_competition_scope_id)
        occupancy = next((c for c in content if c["lane_id"] == lane["lane_id"]), None)
        if occupancy is None:
            raise ValueError("terminal sequence Review lost its original content measurements")
        work, peak = sequence_review_cost(scope, len(occupancy["observations"]))
        if gaps is not None or competing_contacts(phase.best, phase.runner_up,
                                                  phase.runner_phase_candidate_authority_projection):
            previous = ((phase.runner_up, scope.members[gaps.original_records[1]].input_fit)
                        if gaps is not None else (phase.best, phase.runner_up))
            expected_gaps, work, peak = contact_gap_review(scope, *previous, edges, measurements)
            if expected_gaps != gaps:
                raise ValueError("paired gap Review differs from the original signed transitions")
            if gaps is not None:
                _validate_terminal_projection(phase, scope.members[gaps.proposed_record], source_w, edges)
        if sequence is not None:
            if (not measurements or any(not m.coverage.complete or len(m.query.trace_positions_px) < 2
                    or m.query.trace_positions_px != measurements[0].query.trace_positions_px
                    or (m.query.trace_positions_px[0], m.query.trace_positions_px[-1]) != sequence.trace_span
                    for m in measurements) or production_lane.get("native_raster_content") != content):
                raise ValueError("terminal sequence Review lost its measured occupancy or traces")
            _validate_terminal_projection(phase, scope.members[sequence.proposed_record], source_w, edges)
    clipped = phase.retained_proposal_basis == PhaseRetainedProposalBasis.CALIBRATED_NOMINAL_GRID_AT_CLIPPED_TERMINAL
    if clipped != (production_lane.get("phase_retained_proposal_basis") ==
                   PhaseRetainedProposalBasis.CALIBRATED_NOMINAL_GRID_AT_CLIPPED_TERMINAL.value):
        raise ValueError("clipped terminal Review differs from production")
    if (phase.status == PhaseFitStatus.UNRESOLVED
            and phase.failure_kind == PhaseFailureKind.NOMINAL_GRID_PHASE_ANCHOR_UNAVAILABLE
            and phase.current_competition_scope_id is not None
            and (clipped or phase.runner_up is None and phase.retained_proposal_basis is None
                 and phase.best_phase_candidate_authority_projection is not None
                 and not phase.best_phase_candidate_authority_projection.eligible)):
        scope = next(s for s in phase.competition_scopes if s.scope_id == phase.current_competition_scope_id)
        member, work, peak = clipped_grid_review(scope)
        if (clipped != (member is not None) or clipped and (
                member.projection != phase.best_phase_candidate_authority_projection
                or phase.runner_up is None or phase.runner_phase_candidate_authority_projection is None
                or phase.runner_phase_candidate_authority_projection.eligible)):
            raise ValueError("clipped terminal Review lost its original partition or projection")
        if clipped:
            _validate_terminal_projection(phase, member, source_w, edges)
    elif clipped:
        raise ValueError("clipped terminal Review requires an unresolved original scope")
    if (phase.terminal_frame_review != proof or production_lane["terminal_frame_review"] != typed_read_model(proof)
            or charged != production_lane["terminal_review_work_bound"] or charged < work
            or (phase.receipt.fit_pass_count == 1 and charged != work) or phase.receipt.peak_temporary_bytes < peak):
        raise ValueError("terminal Review evidence or work differs from the original sequence measurements")
    expected = tuple(assess_phase_candidate_adjacency(
        fit, edges, bands, measurements, overlaps,
        source_domain=source_domain,
        outer_material_boundaries=outer,
        authorized_source_frame_width_px=(source_w.width_px
            if source_w.state == EvidenceState.SUPPORTED and source_w.matches_placement(fit) else None),
    ) for fit in (phase.best, phase.runner_up) if fit is not None) if measurements else ()
    replayed = typed_read_model(expected)
    recorded = typed_read_model(phase.retained_adjacency_assessments)
    if len(replayed) == len(recorded):
        for expected_item, actual_item in zip(replayed, recorded, strict=True):
            if len(expected_item["continuity"]) == len(actual_item["continuity"]):
                for a, b in zip(expected_item["continuity"], actual_item["continuity"], strict=True):
                    a["observation_id"] = b["observation_id"]
    if replayed != recorded or production_lane.get("retained_adjacency_assessments") != recorded:
        raise ValueError("retained adjacency assessments changed their candidate-owned physical evidence")


def _validate_phase_competition(value: object) -> None:
    if not isinstance(value, dict) or set(value) != {
        "template",
        "best",
        "runner_up",
        "status",
        "ambiguity_reason",
        "receipt",
        "registered_direct_observation_ids",
        "failure_kind",
        "winner_basis",
        "retained_proposal_basis",
        "best_phase_candidate_authority_projection",
        "runner_phase_candidate_authority_projection",
        "eliminated_candidate_authority_projections",
        "global_lattice_authority",
        "calibrated_nominal_grid_evidence",
        "adjacency_observation_coverage",
        "adjacency_continuity_observations",
        "direct_role_binding_authority",
        "outer_frame_observation_authority",
        "source_frame_width_topology_assessment",
        "retained_adjacency_assessments",
        "terminal_frame_review",
        "terminal_sequence_review",
        "contact_gap_review",
        "competition_scopes",
        "competition_scope_evaluations",
        "current_competition_scope_id",
    }:
        raise ValueError("development phase competition schema is invalid")
    best = value["best"]
    runner = value["runner_up"]
    best_projection = value["best_phase_candidate_authority_projection"]
    runner_projection = value["runner_phase_candidate_authority_projection"]
    retained_proposal_basis = value["retained_proposal_basis"]
    if retained_proposal_basis is not None:
        calibrated = (
            isinstance(best, dict)
            and best.get("calibrated_nominal_grid_fit_state") is not None
        )
        calibrated_bases = {
            PhaseRetainedProposalBasis.CALIBRATED_GRID_WITH_PAIRED_GAPS.value,
            PhaseRetainedProposalBasis.CALIBRATED_NOMINAL_GRID_AT_CLIPPED_TERMINAL.value,
            PhaseRetainedProposalBasis
            .CALIBRATED_NOMINAL_GRID_BEFORE_LOCAL_COUNTEREVIDENCE.value,
            PhaseRetainedProposalBasis
            .CALIBRATED_NOMINAL_GRID_WITH_RESIDUAL_COUNTEREVIDENCE.value,
        }
        if (
            retained_proposal_basis not in _PHASE_RETAINED_PROPOSAL_BASES
            or best is None
            or value["status"] == PhaseFitStatus.RESOLVED.value
            or calibrated
            != (retained_proposal_basis in calibrated_bases)
        ):
            raise ValueError("development retained phase proposal is invalid")
    if (
        best is None
        and best_projection is not None
        or runner is None
        and runner_projection is not None
    ):
        raise ValueError("phase-candidate projection lost its candidate")
    _validate_phase_candidate_projection(best_projection, best)
    _validate_phase_candidate_projection(runner_projection, runner)
    eliminated = value["eliminated_candidate_authority_projections"]
    if (
        not isinstance(eliminated, list)
        or len(eliminated) > 2
        or any(
            not isinstance(item, dict)
            or item.get("outcome") != "direct_role_contradiction"
            for item in eliminated
        )
    ):
        raise ValueError("eliminated phase-candidate ledger is invalid")
    for projection in eliminated:
        _validate_phase_candidate_projection(projection, None)
    _validate_nominal_grid_evidence(
        value["calibrated_nominal_grid_evidence"],
        relations=[] if best is None else best["adjacency_relations"],
    )
    sequence_validation._validate_adjacency_coverage(value["adjacency_observation_coverage"], read_proof=_read_common_proof)
    sequence_validation._validate_adjacency_continuity(
        value["adjacency_continuity_observations"], read_proof=_read_common_proof,
    )
    sequence_validation._validate_source_frame_width_topology_assessment(
        value["source_frame_width_topology_assessment"]
    )
    if [
        item["relation_ordinal"]
        for item in value["adjacency_observation_coverage"]
    ] != [
        item["relation_ordinal"]
        for item in value["adjacency_continuity_observations"]
    ]:
        raise ValueError("adjacency coverage and continuity disagree")
    receipt = value["receipt"]
    receipt_fields = {
        "observation_count",
        "role_count",
        "phase_lookup_count",
        "role_binding_count",
        "adjacency_relation_evaluation_count",
        "local_refinement_lookup_count",
        "local_refinement_binding_count",
        "local_width_interval_index_work_bound",
        "raw_group_resolution_work_bound",
        "phase_hypothesis_count",
        "phase_offset_lookup_count",
        "phase_seed_domain_role_visit_bound",
        "phase_seed_domain_rejected_count",
        "terminal_review_work_bound",
        "direct_observation_count",
        "inferred_role_count",
        "peak_temporary_bytes",
        "fit_pass_count",
        "separator_lattice_hypothesis_count",
        "candidate_direct_role_authority_evaluation_count",
        "candidate_direct_role_authority_terminal_count",
        "candidate_direct_role_authority_role_check_count",
        "candidate_direct_role_projection_evaluation_count",
        "candidate_direct_role_projection_success_count",
        "candidate_direct_role_projection_binding_count",
        "candidate_nominal_grid_solve_count",
        "candidate_nominal_grid_solve_success_count",
        "selected_direct_role_projection_evaluation_count",
        "selected_direct_role_projection_binding_count",
        "selected_nominal_grid_solve_count",
        "selected_nominal_grid_solve_success_count",
        "phase_producer_scope_count",
        "phase_producer_record_count",
        "lattice_fit_lookup_count",
        "lattice_fit_evaluation_count",
        "lattice_fit_reuse_count",
        "lattice_fit_cache_peak_entry_count",
    }
    if not isinstance(receipt, dict) or set(receipt) != receipt_fields:
        raise ValueError("phase-candidate work receipt schema is invalid")
    if any(
        not isinstance(receipt[field], int)
        or isinstance(receipt[field], bool)
        or receipt[field] < 0
        for field in receipt_fields
    ):
        raise ValueError("phase-candidate work receipt value is invalid")
    authority_count = receipt[
        "candidate_direct_role_authority_evaluation_count"
    ]
    TemplateSearchReceipt(**receipt)
    projection_count = receipt[
        "candidate_direct_role_projection_evaluation_count"
    ]
    selected_projection_count = receipt[
        "selected_direct_role_projection_evaluation_count"
    ]
    if (
        projection_count != authority_count
        or receipt["candidate_direct_role_authority_terminal_count"]
        + receipt["candidate_direct_role_projection_success_count"]
        > projection_count
        or receipt["candidate_direct_role_projection_binding_count"]
        > receipt["candidate_direct_role_authority_role_check_count"]
        or receipt["candidate_nominal_grid_solve_success_count"]
        > receipt["candidate_nominal_grid_solve_count"]
        or receipt["candidate_nominal_grid_solve_count"] > projection_count
        or selected_projection_count > 2 * receipt["fit_pass_count"]
        or receipt["selected_direct_role_projection_binding_count"]
        > receipt["role_count"] * selected_projection_count
        or receipt["selected_nominal_grid_solve_success_count"]
        > receipt["selected_nominal_grid_solve_count"]
        or receipt["selected_nominal_grid_solve_count"]
        > selected_projection_count
    ):
        raise ValueError("phase-candidate work receipt is inconsistent")
    if value["status"] == "bound_exceeded" and any(
        item is not None for item in (best, runner, best_projection, runner_projection)
    ):
        raise ValueError("bound-exceeded phase carries a candidate")


def _read_measurement_query(value: dict[str, Any]) -> PhotoBoundaryMeasurementQuery:
    try:
        return PhotoBoundaryMeasurementQuery(**{
            **value,
            "purpose": QueryPurpose(value["purpose"]),
            "boundary_axis": BoundaryAxis(value["boundary_axis"]),
            "trace_positions_px": tuple(value["trace_positions_px"]),
            "search_intervals_px": tuple(FiniteInterval(**item) for item in value["search_intervals_px"]),
            "transition_ownership_intervals_px": tuple(FiniteInterval(**item) for item in value["transition_ownership_intervals_px"]),
            "boundary_axis_scale_px_per_mm": PositiveInterval(**value["boundary_axis_scale_px_per_mm"]),
            "trace_axis_scale_px_per_mm": PositiveInterval(**value["trace_axis_scale_px_per_mm"]),
            "registration_provenance_ids": tuple(value["registration_provenance_ids"]),
        })
    except (KeyError, TypeError, ValueError) as error:
        raise ValueError("registered normalization query is invalid") from error


def _validate_production_exterior_measurements(record: dict[str, Any], source_extent: WorkspaceExtent) -> dict:
    """Recompile the unexecuted plan from the ordinary source authority."""
    from x5crop.formats import format_spec
    from x5crop.detection.source_core import SourceStripValidationDomain
    from x5crop.detection.photo_geometry.template_measurement_plan import compile_template_measurement_plan

    geometry = record["photo_geometry"]
    lanes = geometry["lanes"]
    if not lanes:
        return {}
    spec = format_spec(record["configuration"]["format_id"])
    holder = _read_common_proof(geometry["matched_holder"], MatchedHolder)
    layout = record["measurement"]["layout"]
    if layout not in {"horizontal", "vertical"}:
        raise ValueError("exterior plan lost its source layout")
    long_extent, cross_extent = ((source_extent.width, source_extent.height)
        if layout == "horizontal" else (source_extent.height, source_extent.width))
    counts = geometry["resolved_output_slots"]["lane_output_slot_counts"]
    if (len(lanes) != spec.layout.lane_count or len(counts) != len(lanes)
            or cross_extent % spec.layout.lane_count or holder.full_count % spec.layout.lane_count):
        raise ValueError("exterior plan lost its complete source partition")
    height = cross_extent // spec.layout.lane_count
    plans = {}
    for index, (lane, count) in enumerate(zip(lanes, counts, strict=True)):
        if "exterior_region_measurement" not in lane:
            raise ValueError("ordinary lane lost its unrequested exterior plan")
        region = _read_common_proof(lane["exterior_region_measurement"], ExteriorRegionMeasurement)
        domain = SourceStripValidationDomain(
            f"lane:{index}", Box(0, index*height, long_extent, (index+1)*height),
            "x" if layout == "horizontal" else "y", holder.profile.profile_id,
        )
        plan = compile_template_measurement_plan(
            format_spec=spec, frame_spec=spec.frame, count=count,
            full_count=holder.full_count // spec.layout.lane_count,
            holder_full_count=holder.full_count, lane_authority=domain,
            layout=layout, scale_authority=holder.axis_scales,
        )
        if (region.availability != ExteriorRegionAvailability.NOT_REQUESTED
                or lane["lane_id"] != domain.lane_id
                or region.query != plan.exterior_region_query
                or lane["template_id"] != plan.template_spec.template_id):
            raise ValueError("ordinary exterior plan changed its source, scale or physical identity")
        plans[domain.lane_id] = plan
    return plans


def _validate_exterior_measurements(record: dict[str, Any]) -> dict[str, ExteriorRegionMeasurement]:
    development = record["development"]
    measurement = development["measurement"]
    values = measurement.get("exterior_regions")
    if not isinstance(values, list):
        raise ValueError("registered exterior region ledger is missing")
    source_lanes = {item["domain"]["lane_id"]: item for item in measurement["source_lanes"]}
    lanes = {item["lane_id"]: item for item in development["lanes"]}
    production_lanes = {item["lane_id"]: item for item in record["photo_geometry"]["lanes"]}
    result = {}
    for value in values:
        region = _read_common_proof(value, ExteriorRegionMeasurement)
        query = region.query
        if (region.availability != ExteriorRegionAvailability.NOT_REQUESTED
                or query.lane_id in result or query.lane_id not in lanes
                or query.lane_id not in source_lanes or query.lane_id not in production_lanes):
            raise ValueError("exterior region must retain one unrequested plan per registered lane")
        source = source_lanes[query.lane_id]
        lane = lanes[query.lane_id]
        extent = record["measurement"]["source_extent"]
        long_extent = extent["width" if query.layout == "horizontal" else "height"]
        cross_extent = extent["height" if query.layout == "horizontal" else "width"]
        if (
            typed_read_model(query.work_box) != source["domain"]["work_box"]
            or query.layout != record["measurement"]["layout"]
            or source["domain"]["source_axis_long"] != ("x" if query.layout == "horizontal" else "y")
            or query.work_box.right > long_extent or query.work_box.bottom > cross_extent
            or query.scale_px_per_mm != source["axis_scale_intervals"]["height_axis_px_per_mm"]["maximum"]
            or query.registration_provenance_id + ":spec" != lane["template_spec"]["template_id"]
            or typed_read_model(region) != production_lanes[query.lane_id].get("exterior_region_measurement")
        ):
            raise ValueError("exterior region changed registered source, scale or plan provenance")
        result[query.lane_id] = region
    if set(result) != set(lanes):
        raise ValueError("exterior region ledger lost a planned lane")
    return result


def _validate_broad_material_traces(raw: dict[str, Any], query: PhotoBoundaryMeasurementQuery) -> BroadAssociationResult | None:
    values = raw.get("broad_material_transitions")
    if not isinstance(values, list) or raw.get("broad_material_transition_count") != len(values):
        raise ValueError("broad material trace count is invalid")
    try:
        observations = tuple(_read_common_proof(value, BroadMaterialTraceObservation) for value in values)
        for observation in observations:
            observation.validate_query(query)
    except (KeyError, TypeError, ValueError) as error:
        raise ValueError("broad material trace provenance is invalid") from error
    if "broad_material_association" not in raw:
        raise ValueError("broad material association receipt is missing")
    value = raw["broad_material_association"]
    if not observations:
        if value is not None:
            raise ValueError("empty broad measurement has an association receipt")
        return None
    try:
        receipt = _read_common_proof(value, BroadAssociationResult)
        receipt.validate_query(query, observations)
        # Offline verification replays only the bounded raw association. It
        # does not read pixels, refit lines or choose a detector alternative.
        expected = associate_registered_broad_material(query, observations)
        if receipt != expected:
            raise ValueError("broad association changed its complete search or work ledger")
        if raw["coverage"]["peak_temporary_bytes"] < receipt.temporary_numeric_bytes:
            raise ValueError("broad association numeric scratch is missing from coverage")
        return receipt
    except (KeyError, TypeError, ValueError) as error:
        raise ValueError("broad material association provenance is invalid") from error


def _validate_registered_normalization(record: dict[str, Any]) -> None:
    from x5crop.detection.photo_geometry.native_background_texture import validate_native_background_textures
    from x5crop.detection.photo_geometry.registered_measurement import native_broad_baseline_pixel_queries
    from x5crop.domain import WorkspaceExtent
    development = record["development"]
    measurement = development["measurement"]
    domains = {item["domain"]["lane_id"]: item["domain"] for item in measurement["source_lanes"]}
    exterior = _validate_exterior_measurements(record)
    for lane in development["lanes"]:
        lane_id = lane["lane_id"]
        members = tuple(item for item in measurement["queries"] if item["query"]["lane_id"] == lane_id)
        queries = tuple(_read_measurement_query(item["query"]) for item in members)
        decoded_measurements = []
        for raw, query in zip(members, queries, strict=True):
            decoded = _read_common_proof(
                {field.name: raw[field.name] for field in fields(PhotoBoundaryMeasurementSet)},
                PhotoBoundaryMeasurementSet)
            decoded_measurements.append(decoded)
            extent = record["measurement"]["source_extent"]
            validate_native_background_textures(decoded, WorkspaceExtent(extent["width"], extent["height"]),
                                                PHOTO_BOUNDARY_MEASUREMENT_SPEC)
            association = _validate_broad_material_traces(raw, query)
            if (association is not None and association.state == BroadAssociationState.BOUND_EXCEEDED
                    and lane["placement_competition"]["selected_placement_id"] is not None):
                raise ValueError("incomplete broad association was not propagated to selection")
        by_id = {item["query"]["query_id"]: item for item in members}
        if len(by_id) != len(members) or tuple(query.registration_index for query in queries) != tuple(range(len(queries))):
            raise ValueError("registered normalization query order is invalid")
        groups = registered_baseline_query_groups(queries)
        if {baseline.purpose for baseline, _windows in groups} != {
            QueryPurpose.CROSS_BASELINE, QueryPurpose.SEQUENCE_BASELINE,
        }:
            raise ValueError("registered lane lost a normalization baseline")
        for baseline, windows in groups:
            raw = by_id[baseline.query_id]
            if any(raw.get(name) != [] or raw.get(count) != 0 for name, count in (
                ("transitions", "transition_count"),
                ("cross_height_transitions", "cross_height_transition_count"),
                ("broad_material_transitions", "broad_material_transition_count"),
            )):
                raise ValueError("normalization baseline contains boundary evidence")
            if baseline.purpose == QueryPurpose.CROSS_BASELINE:
                domain = domains[lane_id]
                box = domain["work_box"]
                interval = FiniteInterval(float(box["top"]), float(box["bottom"] - 1))
                expected_axis = BoundaryAxis.Y if domain["source_axis_long"] == "x" else BoundaryAxis.X
                if (
                    baseline.boundary_axis != expected_axis
                    or baseline.search_intervals_px != (interval,) * len(baseline.trace_positions_px)
                    or tuple(window.purpose for window in windows) != (QueryPurpose.TOP_CORRIDOR, QueryPurpose.BOTTOM_CORRIDOR)
                ):
                    raise ValueError("cross normalization baseline changed lane authority")
            spec = PHOTO_BOUNDARY_MEASUREMENT_SPEC
            scale = baseline.boundary_axis_scale_px_per_mm.maximum
            kernel = spec.local_window_px(scale) + spec.transition_gap_px(scale)
            axis_extent = record["measurement"]["source_extent"]["width" if baseline.boundary_axis == BoundaryAxis.X else "height"]
            native_broad_pixels = raw["coverage"]["native_broad_pixel_query_count"]
            if native_broad_pixels not in (0, native_broad_baseline_pixel_queries(baseline, axis_extent)):
                raise ValueError("normalization baseline changed its complete native broad trace work")
            # Mandatory retained storage: eight float64 arrays and int32
            # coordinates for every baseline trace. Broad/scratch buffers
            # may add to this lower bound; views cannot remove it.
            retained_minimum = sum(
                max(0, min(axis_extent - kernel, math.floor(interval.maximum) + 1)
                    - max(kernel, math.ceil(interval.minimum))) * (8 * 8 + 4)
                for interval in baseline.search_intervals_px
            )
            for query in (baseline, *windows):
                original = by_id[query.query_id]
                coverage = original["coverage"]
                count = sum(max(0, math.floor(interval.maximum) - math.ceil(interval.minimum) + 1)
                            for interval in query.search_intervals_px)
                factor = 2 * spec.local_measurement_work_radius_px(scale) + 2 if query is baseline else 1
                if (
                    coverage["query_id"] != query.query_id
                    or coverage["registered_trace_count"] != len(query.trace_positions_px)
                    or coverage["registered_coordinate_count"] != count
                    or not 0 <= coverage["completed_coordinate_count"] <= count
                    or coverage["native_broad_pixel_query_count"] != (native_broad_pixels if query is baseline else 0)
                    or coverage["pixel_query_count"] != (coverage["completed_coordinate_count"] * factor
                                                         + coverage["native_texture_pixel_query_count"]
                                                         + coverage["native_broad_pixel_query_count"])
                    or any(point["native_broad_luma"] != bool(native_broad_pixels)
                           for point in original["broad_material_transitions"])
                    or coverage["peak_temporary_bytes"] < retained_minimum
                    or coverage["complete"] and (
                        coverage["completed_coordinate_count"] != count
                        or coverage["completed_trace_count"] != len(query.trace_positions_px)
                    )
                ):
                    raise ValueError("normalization baseline work receipt is incomplete")
        work = lane["measurement_work"]
        if not isinstance(work, dict) or set(work) != _MEASUREMENT_WORK_FIELDS:
            raise ValueError("measurement work fields are incomplete or out of order")
        aggregate_edge_work = _read_aggregate_edge_work(work["aggregate_edge_work"])
        from x5crop.detection.photo_geometry.coarse_native_association_model import CoarseNativeAssociationWork
        raw_association_work = work["coarse_native_association_work"]
        association_work = (None if raw_association_work is None else
                            _read_common_proof(raw_association_work, CoarseNativeAssociationWork))
        association_peak = 0 if association_work is None else association_work.peak_temporary_bytes
        association_visits = 0 if association_work is None else association_work.value_visit_bound
        raw_continuity_work = work["native_continuity_work"]
        from x5crop.detection.photo_geometry.native_trace_continuity import NativeTraceContinuityWork
        continuity_work = (None if raw_continuity_work is None else
                           _read_common_proof(raw_continuity_work, NativeTraceContinuityWork))
        continuity_pixels = 0 if continuity_work is None else continuity_work.pixel_query_count
        continuity_visits = 0 if continuity_work is None else continuity_work.value_visit_bound
        continuity_peak = 0 if continuity_work is None else continuity_work.peak_temporary_bytes
        from x5crop.detection.photo_geometry.sequence_connection_model import SequenceConnectionWork
        from x5crop.detection.photo_geometry.template_runtime_model import (
            combined_measurement_peak, late_measurement_peak,
        )
        sequence_work = (None if work['sequence_connection_work'] is None else
                         _read_common_proof(work['sequence_connection_work'],SequenceConnectionWork))
        sequence_pixels = 0 if sequence_work is None else sequence_work.pixel_query_count
        sequence_visits = 0 if sequence_work is None else sequence_work.value_visit_bound
        from x5crop.detection.photo_geometry.sequence_polarity_model import SequencePolarityWork
        polarity_work = (None if work['sequence_polarity_work'] is None else
                         _read_common_proof(work['sequence_polarity_work'],SequencePolarityWork))
        polarity_visits = 0 if polarity_work is None else polarity_work.value_visit_bound
        from x5crop.detection.photo_geometry.separator_observations import native_separator_core_reservation
        raw_core_work = work["native_separator_core_work"]
        core_work = None if raw_core_work is None else _read_common_proof(raw_core_work, NativeSeparatorCoreWork)
        core_visits = 0 if core_work is None else core_work.value_visit_bound
        from x5crop.detection.photo_geometry.native_separator_rails import NativeSeparatorRailStage
        raw_rail_stage = work["native_separator_rail_stage"]
        rail_stage = None if raw_rail_stage is None else _read_common_proof(raw_rail_stage,NativeSeparatorRailStage)
        rail_visits = 0 if rail_stage is None else rail_stage.value_visit_bound
        from x5crop.detection.photo_geometry.native_terminal_padding_model import NativeSourceTerminalWork
        raw_terminal_work = work.get("native_source_terminal_work")
        terminal_work = None if raw_terminal_work is None else _read_common_proof(raw_terminal_work, NativeSourceTerminalWork)
        terminal_visits = 0 if terminal_work is None else terminal_work.value_visit_bound
        from x5crop.detection.photo_geometry.native_contact_material import NativeContactMaterialStage
        raw_contact_work = work['contact_material_stage']
        contact_work = None if raw_contact_work is None else _read_common_proof(raw_contact_work,NativeContactMaterialStage)
        contact_visits = 0 if contact_work is None else contact_work.value_visit_bound
        raw_compartment_work = work["native_compartment_work"]
        compartment_work = (None if raw_compartment_work is None else
                            _read_common_proof(raw_compartment_work, NativeCompartmentWork))
        compartment_visits = 0 if compartment_work is None else compartment_work.value_visit_bound
        raw_divider_work = work["native_divider_work"]
        divider_work = (None if raw_divider_work is None else
                        _read_common_proof(raw_divider_work, NativeCompartmentWork))
        divider_visits = 0 if divider_work is None else divider_work.value_visit_bound
        raw_optical_work = work["optical_topology_work"]
        optical_work = (None if raw_optical_work is None else
                        _read_common_proof(raw_optical_work, NativeCompartmentWork))
        optical_visits = 0 if optical_work is None else optical_work.value_visit_bound
        coherent_work = (None if work.get('coherent_cross_role_work') is None else
                         _read_common_proof(work['coherent_cross_role_work'],CoherentCrossRoleWork))
        coherent_visits = 0 if coherent_work is None else coherent_work.value_visit_bound
        from x5crop.detection.photo_geometry.template_projection_snapshots import ProjectionSnapshotWork
        snapshot_work = (None if work.get('projection_snapshot_work') is None else
                         _read_common_proof(work['projection_snapshot_work'], ProjectionSnapshotWork))
        snapshot_visits = 0 if snapshot_work is None else snapshot_work.charged_value_visit_bound
        frame_coherent_visits = work.get('photo_frame_cross_role_value_visit_bound', 0)
        if type(frame_coherent_visits) is not int or frame_coherent_visits < 0:
            raise ValueError("Frame Cross role work source charge is invalid")
        chain_retained = work["source_width_chain_retained_bytes"]
        chain_visits = work["source_width_chain_value_visit_bound"]
        receipts = [item["coverage"] for item in members]
        if (
            work["coverage_receipts"] != receipts
            or work["exterior_work"] is not None
            or work["measurement_query_count"] != len(receipts)
            or work["completed_query_count"] != sum(item["complete"] for item in receipts)
            or work["pixel_query_count"] != sum(item["pixel_query_count"] for item in receipts) + continuity_pixels + sequence_pixels
            or work["peak_temporary_bytes"] != combined_measurement_peak(tuple(m.coverage for m in decoded_measurements),
                None,sequence_work,association_work,continuity_work,chain_retained,polarity_work,coherent_work,
                snapshot_work,aggregate_edge_work=aggregate_edge_work,native_separator_core_work=core_work,
                contact_material_stage=contact_work,native_separator_rail_stage=rail_stage,
                native_source_terminal_work=terminal_work, native_compartment_work=compartment_work,
                native_divider_work=divider_work, optical_topology_work=optical_work)
        ):
            raise ValueError("normalization baseline work lost its lane ledger")
        bounds, _ = _bounds_for_lane(exterior[lane_id].query.work_box, len(queries)+1, lane["template_spec"]["count"])
        if rail_stage is not None:
            from .native_separator_rail_validation import validate_development_separator_rails
            rail_before = late_measurement_peak(tuple(m.coverage for m in decoded_measurements),
                None,sequence_work,sequence_polarity=polarity_work,aggregate_edge_work=aggregate_edge_work,
                native_separator_core_work=core_work, native_compartment_work=compartment_work)
            rail_spent = (sum(m.coverage.pixel_query_count+m.coverage.value_visit_bound for m in decoded_measurements)
                + sequence_pixels + sequence_visits + polarity_visits + core_visits + compartment_visits
                + aggregate_edge_value_visit_bound(aggregate_edge_work))
            if (rail_stage.persistent_input_bytes != rail_before
                    or rail_stage.maximum_value_visits != max(0,bounds.max_pixel_queries-rail_spent)
                    or rail_stage.maximum_temporary_bytes != bounds.max_peak_temporary_bytes):
                raise ValueError("native separator rail stage changed its complete starting source allowance")
            validate_development_separator_rails(
                rail_stage,lane["phase_input"],tuple(decoded_measurements),record["measurement"]["source_id"],
                WorkspaceExtent(**record["measurement"]["source_extent"]),exterior[lane_id].query.work_box,
                read_proof=_read_common_proof,
            )
        if terminal_work is not None:
            from .native_terminal_padding_validation import validate_development_terminal_source
            terminal_before = late_measurement_peak(tuple(m.coverage for m in decoded_measurements),
                None, sequence_work, sequence_polarity=polarity_work, aggregate_edge_work=aggregate_edge_work,
                native_separator_core_work=core_work, native_separator_rail_stage=rail_stage,
                native_compartment_work=compartment_work)
            terminal_spent = (sum(m.coverage.pixel_query_count+m.coverage.value_visit_bound for m in decoded_measurements)
                + sequence_pixels + sequence_visits + polarity_visits + core_visits + rail_visits + compartment_visits
                + aggregate_edge_value_visit_bound(aggregate_edge_work))
            if (terminal_work.persistent_input_bytes != terminal_before
                    or terminal_work.maximum_value_visits != max(0, bounds.max_pixel_queries - terminal_spent)
                    or terminal_work.maximum_temporary_bytes != bounds.max_peak_temporary_bytes):
                raise ValueError("native terminal padding changed its starting source allowance")
            validate_development_terminal_source(
                terminal_work, lane, tuple(decoded_measurements), read_proof=_read_common_proof,
            )
        if contact_work is not None:
            from x5crop.detection.photo_geometry.projection_snapshot_context import competing_contact_prior_peak
            baseline, = (m for m in decoded_measurements if m.query.purpose==QueryPurpose.SEQUENCE_BASELINE)
            sides = tuple(m for m in decoded_measurements if m.query.purpose==QueryPurpose.SEQUENCE_ANCHOR_WINDOW)
            live_before_contact = late_measurement_peak(tuple(m.coverage for m in decoded_measurements),
                None,sequence_work,sequence_polarity=polarity_work,aggregate_edge_work=aggregate_edge_work,
                native_separator_core_work=core_work,native_separator_rail_stage=rail_stage,
                native_source_terminal_work=terminal_work, native_compartment_work=compartment_work)
            spent_before_contact = (sum(m.coverage.pixel_query_count+m.coverage.value_visit_bound for m in decoded_measurements)
                +sequence_pixels+sequence_visits+polarity_visits+core_visits+rail_visits+terminal_visits+compartment_visits
                +aggregate_edge_value_visit_bound(aggregate_edge_work))
            if (contact_work.normal_baseline!=baseline or contact_work.measurements!=sides
                    or snapshot_work is None
                    or contact_work.prior_peak_bytes!=competing_contact_prior_peak(
                        live_before_contact, snapshot_work.plan, contact_work.prior_snapshot_peak_bytes)
                    or contact_work.maximum_visits!=max(0,bounds.max_pixel_queries-spent_before_contact
                                                       -contact_work.prior_snapshot_value_visits)):
                raise ValueError('contact material changed its original source queries or complete starting allowance')
        profile = _read_common_proof(lane["search"]["sequence_profile"], BasicAxisProfile)
        axis = next(query.boundary_axis for query in queries if query.purpose == QueryPurpose.SEQUENCE_BASELINE)
        extent = record["measurement"]["source_extent"]
        core_axis_length = extent["width"] if axis == BoundaryAxis.X else extent["height"]
        core_source_visits = (sum(item.coverage.pixel_query_count + item.coverage.value_visit_bound
                                  for item in decoded_measurements)
            + polarity_visits + aggregate_edge_value_visit_bound(aggregate_edge_work))
        core_source_bytes = max(max(item.coverage.peak_temporary_bytes for item in decoded_measurements),
            (0 if polarity_work is None else polarity_work.persistent_input_bytes + polarity_work.retained_bytes)
            + aggregate_edge_retained_byte_bound(aggregate_edge_work))
        if compartment_work is not None and (compartment_work.available_value_visits
                != max(0, bounds.max_pixel_queries - core_source_visits - core_visits)
                or compartment_work.persistent_input_bytes != core_source_bytes + (
                    0 if core_work is None else core_work.retained_byte_bound)):
            raise ValueError("native aperture work changed its exact pre-sequence native allowance")
        native_broad_profile = (_read_common_proof(lane["search"]["broad_material_profile"], BasicAxisProfile)
            if any(item.coverage.native_broad_pixel_query_count for item in decoded_measurements) else None)
        if core_work != native_separator_core_reservation(profile, axis_length=core_axis_length,
                maximum_value_visits=max(0, bounds.max_pixel_queries-core_source_visits),
                available_temporary_bytes=max(0, bounds.max_peak_temporary_bytes-core_source_bytes),
                native_broad_profile=native_broad_profile):
            raise ValueError("native separator core work changed its complete original reservation")
        if (core_work is None or core_work.direct is None) and any(item.get("native_uniform_core") is not None
                                     for item in lane["observations"]["raw_material_bands"]):
            raise ValueError("native separator core evidence has no original work reservation")
        if (core_work is None or core_work.broad is None) and any(item.get("native_broad_core_samples")
                                     for item in lane["observations"]["raw_material_bands"]):
            raise ValueError("native broad core evidence has no original work reservation")
        base = _read_common_proof(lane["base_cross_registration"], RegisteredCrossEvidence)
        if coherent_work is None or base.coherent_role_work is None:
            raise ValueError("current development lane lost its global coherent Cross work")
        if base.coherent_role_work != coherent_work:
            raise ValueError("Cross base and measurement work disagree about coherent role work")
        cross_input = _read_common_proof(lane["cross_input"], TemplateCrossInput)
        if cross_input.coherent_role_work_bound_exceeded != coherent_work.bound_exceeded:
            raise ValueError("Cross input lost its coherent work bound result")
        if coherent_work is not None:
            phase = _read_common_proof(lane["phase_competition"], PhaseFitResult)
            top_measurements = tuple(
                item for item in decoded_measurements
                if item.query.purpose == QueryPurpose.TOP_CORRIDOR
            )
            bottom_measurements = tuple(
                item for item in decoded_measurements
                if item.query.purpose == QueryPurpose.BOTTOM_CORRIDOR
            )
            if len(top_measurements) != 1 or len(bottom_measurements) != 1:
                raise ValueError("coherent Cross budget lost its original corridor measurements")
            stripped_base = replace(
                base,
                top_bindings=tuple(
                    replace(item, coherent_role_support=None)
                    for item in base.top_bindings
                ),
                bottom_bindings=tuple(
                    replace(item, coherent_role_support=None)
                    for item in base.bottom_bindings
                ),
                coherent_role_work=None,
            )
            pre_pixel_queries = (
                sum(item["pixel_query_count"] for item in receipts)
                + sequence_pixels
            )
            pre_source_visits = (
                sum(
                    item["peak_source_value_visit_bound"]
                    + item["native_texture_value_visit_bound"]
                    for item in receipts
                )
                + sequence_visits
                + polarity_visits
                + core_visits
                + chain_visits
                + aggregate_edge_value_visit_bound(aggregate_edge_work)
                + snapshot_visits
                + contact_visits
                + rail_visits
                + terminal_visits
                + compartment_visits
                + divider_visits
                + optical_visits
            )
            pre_late_peak = late_measurement_peak(
                tuple(
                    _read_common_proof(item, PhotoBoundaryCoverageReceipt)
                    for item in work["coverage_receipts"]
                ),
                None,
                sequence_work,
                source_width_chain_retained_bytes=chain_retained,
                sequence_polarity=polarity_work,
                coherent_cross_role=None,
                projection_snapshot_work=snapshot_work,
                aggregate_edge_work=aggregate_edge_work,
                native_separator_core_work=core_work,
                contact_material_stage=contact_work,
                native_separator_rail_stage=rail_stage,
                native_source_terminal_work=terminal_work,
                native_compartment_work=compartment_work,
                native_divider_work=divider_work,
                optical_topology_work=optical_work,
            )
            expected_persistent_bytes = (
                pre_late_peak
                + phase.receipt.peak_temporary_bytes
                + cross_registration_retained_byte_bound(
                    stripped_base, before_membership=True
                )
                + cross_membership_storage_bound(
                    stripped_base, top_measurements[0], bottom_measurements[0]
                )
            )
            expected_value_visits = max(
                0, bounds.max_pixel_queries - pre_pixel_queries - pre_source_visits
            )
            if optical_work is not None and (
                    optical_work.available_value_visits != expected_value_visits + optical_visits
                    or optical_work.persistent_input_bytes + optical_work.retained_bytes != expected_persistent_bytes):
                raise ValueError("optical topology changed the source reserve before coherent Cross measurement")
            if (
                coherent_work.maximum_value_visits != expected_value_visits
                or coherent_work.maximum_temporary_bytes
                != bounds.max_peak_temporary_bytes
                or coherent_work.persistent_input_bytes != expected_persistent_bytes
            ):
                raise ValueError("coherent Cross work was not charged from the exact pre-membership pool")
        from x5crop.detection.photo_geometry.native_background_texture import validate_native_background_texture_batches
        validate_native_background_texture_batches(tuple(decoded_measurements),
            WorkspaceExtent(**record["measurement"]["source_extent"]), PHOTO_BOUNDARY_MEASUREMENT_SPEC,
            existing_pixel_query_count=0,
            max_pixel_query_count=bounds.max_pixel_queries,
            max_peak_temporary_bytes=bounds.max_peak_temporary_bytes)
        if (
            len(queries) > bounds.max_registered_queries
            or sum(len(q.trace_positions_px) for q in queries) > bounds.max_trace_positions
            or sum(max(1, int(math.ceil(i.width))+1) for q in queries for i in q.search_intervals_px)
                > bounds.max_coordinate_samples
            or work["pixel_query_count"] + sum(item["peak_source_value_visit_bound"]
                + item["native_texture_value_visit_bound"] for item in receipts)
                + association_visits + continuity_visits + sequence_visits + chain_visits
                + polarity_visits + core_visits + coherent_visits + frame_coherent_visits
                + aggregate_edge_value_visit_bound(aggregate_edge_work) + snapshot_visits + contact_visits
                + rail_visits + terminal_visits + compartment_visits + divider_visits + optical_visits > bounds.max_pixel_queries
            or work["peak_temporary_bytes"] > bounds.max_peak_temporary_bytes
        ):
            raise ValueError("combined sparse/exterior measurement exceeds the compiled lane budget")
        from x5crop.detection.photo_geometry.transition_peak_validation import validate_peak_source_measurements
        extent = WorkspaceExtent(**record["measurement"]["source_extent"])
        source_id = record["measurement"]["source_id"]
        if measurement["field"]["source_id"] != source_id:
            raise ValueError("development measurement changed the canonical source identity")
        validate_peak_source_measurements(decoded_measurements, source_id=source_id, source_extent=extent)
        if "work" in lane and lane["work"]["peak_source_value_visit_bound"] != (
                sum(item["peak_source_value_visit_bound"] + item["native_texture_value_visit_bound"] for item in receipts)
                + association_visits + continuity_visits + sequence_visits + chain_visits
                + polarity_visits + core_visits + coherent_visits + frame_coherent_visits
                + aggregate_edge_value_visit_bound(aggregate_edge_work) + snapshot_visits + contact_visits
                + rail_visits + terminal_visits + compartment_visits + divider_visits + optical_visits):
            raise ValueError("lane source work changed its complete coverage/association ledger")
        if "base_cross_registration" in lane:
            from .peak_source_validation import validate_development_peak_associations
            production = next(item for item in record["photo_geometry"]["lanes"] if item["lane_id"] == lane_id)
            if production.get("native_separator_core_work") != raw_core_work:
                raise ValueError("development native separator core work changed production facts")
            if production.get('contact_material_stage') != raw_contact_work:
                raise ValueError('development contact material changed production facts')
            if production.get("native_separator_rail_stage") != raw_rail_stage:
                raise ValueError("development native separator rails changed production facts")
            if production.get("native_source_terminal_work") != raw_terminal_work:
                raise ValueError("development terminal padding changed production facts")
            if production["native_compartment_work"] != raw_compartment_work:
                raise ValueError("development native aperture work changed production facts")
            if production["native_divider_work"] != raw_divider_work:
                raise ValueError("development divider work changed production facts")
            if production["optical_topology_work"] != raw_optical_work:
                raise ValueError("development optical stock work changed production facts")
            raw_leading = production.get('native_leading_role_stage')
            domain = lane['phase_input'].get('source_domain')
            from x5crop.detection.photo_geometry.native_leading_role_front import NativeLeadingRoleStage

            leading = None if raw_leading is None else _read_common_proof(raw_leading, NativeLeadingRoleStage)
            read_rejected = [] if leading is None else list(leading.interior_start_boundaries)
            if (domain is not None and domain['interior_start_boundaries'] != read_rejected
                    or raw_leading is not None and production['native_leading_role_content']
                    != record['development']['measurement']['content_occupancy']
                    or 'native_optical_content' in production and production['native_optical_content']
                    != record['development']['measurement']['content_occupancy']
                    or leading is not None and leading.interior_separator_read is not None
                    and production.get('native_leading_role_raw_bands') != lane['observations']['raw_material_bands']
                    or (production.get('native_stock_partition') is not None
                        or production.get('optical_stock_topology') is not None
                        or production.get('native_terminal_stock_faces') is not None)
                    and production.get('native_raster_content') != record['development']['measurement']['content_occupancy']):
                raise ValueError('leading photo role changed its original phase or source content')
            from .contact_material_validation import validate_original_contact_material_inputs
            validate_original_contact_material_inputs(contact_work, lane, production, read_proof=_read_common_proof,
                content_occupancy=record['development']['measurement']['content_occupancy'])
            from .sequence_polarity_validation import validate_development_sequence_polarity
            validate_development_sequence_polarity(lane,production,tuple(decoded_measurements),bounds=bounds,
                exterior=exterior[lane_id],read_proof=_read_common_proof)
            from .sequence_connection_validation import validate_development_sequence_connections
            validate_development_sequence_connections(lane,production,tuple(decoded_measurements),bounds=bounds,
                exterior=exterior[lane_id],read_proof=_read_common_proof)
            validate_development_peak_associations(lane, production, tuple(decoded_measurements),
                source_id=source_id, source_extent=extent, bounds=bounds, read_proof=_read_common_proof)
            from .native_continuity_validation import validate_development_native_continuity
            validate_development_native_continuity(lane, production, tuple(decoded_measurements),
                bounds=bounds, exterior=exterior[lane_id], source_id=source_id,
                source_extent=extent, read_proof=_read_common_proof)


def _validate_development(record: dict[str, Any], *, phase_selections=None) -> None:
    detail = record["detail_level"]
    development = record["development"]
    if detail == "production":
        if development is not None:
            raise ValueError("production report contains development facts")
        return
    if detail != "development" or not isinstance(development, dict):
        raise ValueError("development report detail is unavailable")
    _validate_registered_normalization(record)
    lanes = development.get("lanes")
    production_geometry = record["photo_geometry"]
    production_lanes = production_geometry["lanes"]
    if (
        not isinstance(lanes, list)
        or len(lanes) != len(production_lanes)
        or development.get("source_placement_proposal")
        != production_geometry.get("source_placement_proposal")
    ):
        raise ValueError("development lane facts are unavailable")
    selected = development.get("source_placement_selection")
    if (not isinstance(selected, dict)
            or selected.get("lane_ids") != [lane["lane_id"] for lane in production_lanes]
            or selected.get("shared_scan_geometry") != production_geometry["shared_scan_geometry"]
            or any(selected.get(key) != value for key, value in
                   production_geometry["source_placement_selection"].items())):
        raise ValueError("development source selection changed actual chosen identities")
    original_shared = None
    try:
        for production_lane in production_lanes:
            source = _read_common_proof(production_lane["source_scan_geometry"], SourceScanGeometry)
            original_shared = source if original_shared is None else original_shared.intersect_source_state(source)
    except ValueError:
        original_shared = None
    for lane, production_lane in zip(lanes, production_lanes, strict=True):
        from x5crop.detection.photo_geometry.native_cross_stock import stock_cross_traces
        from x5crop.detection.photo_geometry.native_scan_rail_height import global_scan_rail_witness
        divider = _read_divider_ordinals(production_lane)
        witness = global_scan_rail_witness(divider, lane["phase_competition"]["status"] == "resolved")
        if lane["cross_input"]["scan_rail_witness"] != typed_read_model(witness):
            raise ValueError('Cross changed its original scanner contacts')
        if tuple(lane["cross_input"]["stock_cross_traces"]) != stock_cross_traces(divider):
            raise ValueError('Cross changed its original stock connections')
        placement = lane.get("placement_competition")
        work = lane.get("work")
        winner = lane.get("winner_basis")
        if (
            not isinstance(placement, dict)
            or set(placement) != {"placements", "selected_placement_id", "runner_up_placement_id",
                "cross_runner_proposal_placement_id", "state", "failure",
                "direct_role_aperture_domain_authority", "conditional_proposal_placement_id"}
            or not isinstance(work, dict)
            or work.get("placement_evaluation_count")
            != len(placement.get("placements", ()))
            or type(work.get("proposal_projection_count")) is not int
            or work.get("proposal_projection_count")
            != len(placement.get("placements", ()))
            or not isinstance(lane.get("phase_competition"), dict)
            or not isinstance(lane.get("source_frame_width_authority"), dict)
            or lane.get("source_frame_width_topology_assessment")
            != lane["phase_competition"].get(
                "source_frame_width_topology_assessment"
            )
            or not isinstance(lane.get("cross_competition"), dict)
            or lane.get("cross_competition", {}).get(
                "retained_proposal_basis"
            )
            != production_lane.get("cross_retained_proposal_basis")
            or (
                None
                if lane.get("cross_competition", {}).get("best") is None
                else lane["cross_competition"]["best"].get(
                    "height_projection_basis"
                )
            )
            != production_lane.get("cross_height_projection_basis")
            or (
                None
                if lane.get("cross_competition", {}).get("best") is None
                else lane["cross_competition"]["best"].get(
                    "line_projection_basis"
                )
            )
            != production_lane.get("cross_line_projection_basis")
            or (
                None
                if lane.get("cross_competition", {}).get("best") is None
                else lane["cross_competition"]["best"].get(
                    "longitudinal_projection_authority"
                )
            )
            != production_lane.get(
                "cross_longitudinal_projection_authority"
            )
            or lane.get("aperture_aspect_ratio_authority")
            != lane.get("cross_competition", {}).get(
                "aperture_aspect_ratio_authority"
            )
            or not isinstance(lane.get("template_alignment"), dict)
            or lane.get("placement_proposal")
            != production_lane.get("placement_proposal")
            or any(name not in lane or lane[name] != production_lane[name] for name in (
                "initial_cross_source_input", "initial_cross_source_input_work_bound",
                "primary_output_qualification"))
            or "primary_output_qualification_work" not in work
            or work["primary_output_qualification_work"] != production_lane["primary_output_qualification_work"]
            or lane.get("alternative_placement_proposals")
            != production_lane.get("alternative_placement_proposals")
            or "independent_phase_review" not in lane
            or lane["independent_phase_review"] != production_lane["independent_phase_review"]
            or "source_native_size_review" not in lane
            or lane["source_native_size_review"] != production_lane["source_native_size_review"]
            or "native_member_review" not in lane
            or lane["native_member_review"] != production_lane["native_member_review"]
            or "fixed_window_center_review" not in lane
            or lane["fixed_window_center_review"] != production_lane["fixed_window_center_review"]
            or "global_common_size_recovery" not in lane
            or lane["global_common_size_recovery"] != production_lane["global_common_size_recovery"]
            or "common_h_output" not in lane
            or lane["common_h_output"] != production_lane["common_h_output"]
            or "common_h_authority" not in lane
            or lane["common_h_authority"] != production_lane["common_h_authority"]
            or "photo_frame_cross_attempt" not in lane
            or lane["photo_frame_cross_attempt"] != production_lane["photo_frame_cross_attempt"]
            or "photo_frame_output_work" not in lane
            or lane["photo_frame_output_work"] != production_lane["photo_frame_output_work"]
            or "photo_frame_registration_stage" not in lane
            or lane["photo_frame_registration_stage"] != production_lane["photo_frame_registration_stage"]
            or not isinstance(winner, dict)
            or set(winner)
            != {
                "state",
                "phase",
                "cross",
                "failure",
                "selected_placement_id",
                "runner_up_placement_id",
            }
            or winner["phase"]
            != lane["phase_competition"].get("winner_basis")
            or winner["cross"]
            != lane["cross_competition"].get("winner_basis")
            or winner["state"] != placement.get("state")
            or winner["failure"] != placement.get("failure")
            or winner["selected_placement_id"]
            != placement.get("selected_placement_id")
            or winner["selected_placement_id"] != production_lane["selected_placement_id"]
            or winner["runner_up_placement_id"]
            != placement.get("runner_up_placement_id")
            or winner["runner_up_placement_id"] != production_lane["runner_up_placement_id"]
        ):
            raise ValueError("development template ledger is invalid")
        raw_measurement_work = lane.get("measurement_work")
        if (not isinstance(raw_measurement_work, dict)
                or set(raw_measurement_work) != _MEASUREMENT_WORK_FIELDS):
            raise ValueError("development measurement work fields are incomplete or out of order")
        development_measurement_work = _read_common_proof(
            raw_measurement_work, TemplateMeasurementWorkReceipt
        )
        if typed_read_model(development_measurement_work.aggregate_edge_work) != production_lane["aggregate_edge_work"]:
            raise ValueError("development and ordinary reports changed aggregate edge work")
        if "coherent_cross_role_work" not in production_lane:
            raise ValueError("ordinary report lane lost its coherent Cross work field")
        ordinary_coherent_raw = production_lane["coherent_cross_role_work"]
        if (
            development_measurement_work.coherent_cross_role_work is None
            or ordinary_coherent_raw is None
        ):
            raise ValueError("development or ordinary report lane lost global coherent Cross work")
        ordinary_coherent = _read_common_proof(
            ordinary_coherent_raw, CoherentCrossRoleWork
        )
        if development_measurement_work.coherent_cross_role_work != ordinary_coherent:
            raise ValueError("development and ordinary reports changed coherent Cross work")
        retained = [
            proposal
            for proposal in (lane["placement_proposal"], *lane["alternative_placement_proposals"])
            if proposal["placement_id"] is not None
        ]
        _validate_connected_source_width_provenance(lane, production_lane, development["measurement"]["queries"])
        _validate_independent_phase_context(
            lane, production_lane, measurement=development["measurement"],
            layout=record["measurement"]["layout"],
            source_extent=WorkspaceExtent(**record["measurement"]["source_extent"]),
        )
        from .phase_output_validation import validate_complete_phase_output
        validate_complete_phase_output(lane, production_lane, development["measurement"],
            layout=record["measurement"]["layout"], read_proof=_read_common_proof,
            source_output_count=production_geometry["output_slot_count"],
            complete_phase_validation_requested=production_geometry["complete_phase_validation_requested"])
        phase_selection = None if phase_selections is None else phase_selections.get(lane["lane_id"])
        if phase_selection is not None:
            from .phase_output_validation import validate_common_phase_content
            validate_common_phase_content(phase_selection, lane, production_lane, development["measurement"],
                layout=record["measurement"]["layout"], read_proof=_read_common_proof)
        placements = placement.get("placements")
        if not isinstance(placements, list) or len(placements) > 4:
            raise ValueError("retained placement set exceeds its compiled bound")
        _validate_cross_runner_proposal_ledger(placement, lane, production_lane)
        cross_runner_id = placement.get("cross_runner_proposal_placement_id")
        conditional_id = placement.get("conditional_proposal_placement_id")
        conditional_ids = {
            item["placement_id"] for item in placements
            if any(binding["conditional_family_ids"] for binding in item["cross_fit"]["direct_bindings"])
        }
        ids = [item["placement_id"] for item in placements]
        if (
            conditional_id != production_lane.get("conditional_proposal_placement_id")
            or conditional_ids != (set() if conditional_id is None else {conditional_id})
            or conditional_id is not None and conditional_id in {
                placement.get("selected_placement_id"), placement.get("runner_up_placement_id"),
            }
        ):
            raise ValueError("conditional placement changed canonical eligibility")
        proposed_ids = [item["placement_id"] for item in retained]
        evaluated = work.get("proposal_output_evaluation_count")
        if (
            len(set(ids)) != len(ids)
            or len(set(proposed_ids)) != len(proposed_ids)
            or set(ids) != set(proposed_ids)
            or not isinstance(evaluated, int)
            or isinstance(evaluated, bool)
            or evaluated < sum(len(item["output_footprints"]) for item in retained)
            or evaluated > sum(len(item["frames"]) for item in placements)
            or type(work.get("proposal_budget_evaluation_count")) is not int
            or work["proposal_budget_evaluation_count"]
            != sum(len(item["direct_use_budget_assessments"]) for item in retained)
            or type(work.get("placement_feature_evaluation_count")) is not int
            or work["placement_feature_evaluation_count"]
            != len(placements) * len(PLACEMENT_FEATURE_DEFINITIONS)
        ):
            raise ValueError("retained proposal work or membership is invalid")
        for proposal in retained:
            fit = next(item for item in placements if item["placement_id"] == proposal["placement_id"])
            if proposal["state"] == "generated" and len(proposal["output_footprints"]) != len(fit["frames"]):
                raise ValueError("retained proposal does not cover its placement")
            if (
                proposal["acceptability_features"]["source_geometry_id"]
                != fit["source_scan_geometry"]["geometry_id"]
                or proposal["acceptability_features"]["template_id"]
                != fit["sequence_fit"]["template"]["template_id"]
            ):
                raise ValueError("retained proposal feature provenance changed")
        cross_competition = lane["cross_competition"]
        common = lane["common_h_output"]
        stock_raw = production_lane.get("native_stock_partition")
        stock = None if stock_raw is None else _read_common_proof(stock_raw, NativeStockPartition)
        separator_reads = _read_contact_separator_reads(production_lane)
        validate_common_h_output(
            common,
            expected_source_extent=WorkspaceExtent(**record["measurement"]["source_extent"]),
            cross_competition=cross_competition,
            cross_registration_work=lane["cross_registration_work"],
            phase_best=lane["phase_competition"]["best"],
            native_stock_partition=stock,
            native_contact_separator_reads=separator_reads,
            divider_ordinals=_read_divider_ordinals(production_lane),
        )
        prepared_native=validate_photo_frame_report(lane, production_lane, development["measurement"],
            layout=record["measurement"]["layout"],
            source_geometry=original_shared or _read_common_proof(lane["source_scan_geometry"], SourceScanGeometry),
            source_output_count=production_geometry["output_slot_count"], read_proof=_read_common_proof,
            native_contact_separator_reads=separator_reads, divider_ordinals=_read_divider_ordinals(production_lane),
            common_phase_selection=phase_selection)
        from .current_output_validation import validate_current_output_context
        validate_current_output_context(lane, production_lane, prepared_native,
            layout=record["measurement"]["layout"], read_proof=_read_common_proof,
            resolved_count=production_geometry.get("resolved_slot_count"),
            source_id=record["measurement"]["source_id"])
        from .source_native_size_validation import validate_source_native_size_context
        validate_source_native_size_context(lane,production_lane,prepared_native,
            source_output_count=production_geometry['output_slot_count'],read_proof=_read_common_proof)
        from .global_common_size_validation import validate_global_common_size_context
        validate_global_common_size_context(lane,production_lane,prepared_native,
            source_output_count=production_geometry['output_slot_count'],
            source_geometry=original_shared or _read_common_proof(lane['source_scan_geometry'],SourceScanGeometry),
            layout=record['measurement']['layout'],read_proof=_read_common_proof)
        from .native_member_review_validation import validate_native_member_review_context
        validate_native_member_review_context(lane, production_lane, prepared_native,
            source_output_count=production_geometry['output_slot_count'], read_proof=_read_common_proof)
        from .fixed_window_center_validation import validate_fixed_window_center_context
        validate_fixed_window_center_context(lane, production_lane, prepared_native,
            source_output_count=production_geometry['output_slot_count'], read_proof=_read_common_proof)
        _validate_common_authority_provenance(lane, production_lane, development["measurement"]["queries"])
        _validate_holder_fill_provenance(lane, production_lane, development["measurement"],
                                        layout=record["measurement"]["layout"], phase_selection=phase_selection)
        common_compositions = work.get("common_h_composition_count")
        if (type(common_compositions) is not int or not 0 <= common_compositions <= MAX_CROSS_PAIRS
                or common is not None and common_compositions != common["work"]["member_count"]):
            raise ValueError("common H composition work is incomplete or unbounded")
        retained_cross = cross_competition.get(
            "retained_proposal_basis"
        )
        retained_cross_fit = cross_competition.get("best")
        retained_cross_is_pair = (
            retained_cross in {
                CrossRetainedProposalBasis.OUTERMOST_ADMISSIBLE_REGISTERED_ROLE_PAIR.value,
                CrossRetainedProposalBasis.STATISTICAL_HEIGHT_PRIORITY_REGISTERED_ROLE_PAIR.value,
                CrossRetainedProposalBasis.ENCLOSED_STATISTICAL_ROLE_PAIR.value,
            }
        )
        if retained_cross is not None and (
            retained_cross not in _CROSS_RETAINED_PROPOSAL_BASES
            or cross_competition.get("status")
            != CrossFitStatus.UNRESOLVED.value
            or not isinstance(retained_cross_fit, dict)
            or (
                retained_cross_fit.get("direct_pair") is True
            )
            != retained_cross_is_pair
            or (
                retained_cross_fit.get("single_side_inferred") is False
            )
            != retained_cross_is_pair
            or (
                retained_cross_fit.get("height_inference_basis") is None
            )
            != retained_cross_is_pair
            or retained_cross_fit.get("line_projection_basis")
            != (
                CrossLineProjectionBasis
                .RETAINED_REVIEW_STATISTICAL_FIT.value
            )
            or retained_cross_fit.get("height_projection_basis")
            != (
                CrossHeightProjectionBasis.COMPLETE_PHYSICAL_INTERVAL.value
                if retained_cross_is_pair
                else (
                    CrossHeightProjectionBasis
                    .RETAINED_REVIEW_CANONICAL_HEIGHT.value
                )
            )
        ):
            raise ValueError("development retained cross proposal is invalid")
        sequence_validation._validate_direct_role_aperture_domain_authority(
            placement.get("direct_role_aperture_domain_authority")
        )
        _validate_phase_competition(lane["phase_competition"])
        expected_domains = _cross_support_domains_from_phase_report(
            lane["phase_competition"]
        )
        native_ids = _validate_native_coarse_side_support(lane,
            development["measurement"]["queries"],
            {item["observation_id"]: item for item in lane["observations"]["registered_top_bottom_bindings"]},
            development["measurement"]["source_lanes"])
        registered_cross = _validate_cross_measurement_support(
            lane, development["measurement"]["queries"], native_ids=native_ids
        )
        optical_ordinals = (None if production_lane["native_optical_ordinals"] is None else
                            _read_common_proof(production_lane["native_optical_ordinals"],OpticalApertureOrdinalRead))
        aperture_raw = production_lane.get("native_single_aperture")
        aperture = None if aperture_raw is None else _read_common_proof(aperture_raw, SingleApertureEvidence)
        _validate_sequence_physical_line_regions(
            lane, development["measurement"]["queries"],
            native_compartment=(None if production_lane["native_aperture_compartments"] is None else
                _read_common_proof(production_lane["native_aperture_compartments"], NativeApertureCompartmentEvidence)),
            optical_ordinals=optical_ordinals, single_aperture=aperture,
        )
        _validate_separator_material_states(lane["observations"]["separator_bands"])
        from .material_registration_validation import validate_registered_material_evidence
        from x5crop.detection.photo_geometry.native_leading_role_front import NativeLeadingRoleStage

        leading = production_lane.get("native_leading_role_stage")
        refuted_bands = (frozenset() if leading is None else
                         _read_common_proof(leading, NativeLeadingRoleStage).rejected_separator_band_ids)
        production_extensions = tuple(
            extension for row in production_lane["separator_bands"]
            for extension in _read_common_proof(row, SeparatorBandObservation).native_face_extensions)
        validate_registered_material_evidence(lane, native_compartment=(
            None if production_lane["native_aperture_compartments"] is None else
            _read_common_proof(production_lane["native_aperture_compartments"], NativeApertureCompartmentEvidence)),
            native_face_extensions=production_extensions, refuted_band_ids=refuted_bands,
            optical_ordinals=optical_ordinals, single_aperture=aperture)
        _validate_sequence_output_line_provenance(lane)
        phase = _read_common_proof(lane["phase_competition"], PhaseFitResult)
        domain = lane["phase_input"]["source_domain"]
        continuity = () if phase.best is None else observe_adjacency_continuity(
            phase.best,
            tuple(_read_common_proof(edge, BoundaryEdgeObservation)
                  for edge in lane["observations"]["sequence_edges"]),
            tuple(_read_common_proof(band, SeparatorBandObservation)
                  for band in lane["observations"]["separator_bands"]),
            phase.adjacency_observation_coverage,
            tuple(_read_common_proof(pair, OverlapEdgePairObservation)
                  for pair in lane["observations"]["overlap_edge_pair_observations"]),
            direct_role_authority=phase.direct_role_binding_authority,
            source_domain=None if domain is None else _read_common_proof(domain, PhaseSourceDomain),
        )
        replayed = typed_read_model(continuity)
        recorded = production_lane["template_alignment"]["adjacency_continuity_observations"]
        if len(replayed) == len(recorded):
            # Fact IDs are allocated within a source run; physical fields and
            # the ordinal mapping must replay exactly.
            for expected, actual in zip(replayed, recorded, strict=True):
                expected["observation_id"] = actual["observation_id"]
        if replayed != recorded:
            raise ValueError("adjacency continuity changed its registered physical evidence")
        _validate_retained_adjacency_assessments(lane, production_lane, development["measurement"]["queries"],
                                                 development["measurement"]["content_occupancy"])
        _validate_complete_height_provenance(lane, production_lane)
        if cross_competition["receipt"]["fitted_observation_count"] != sum(
            _read_common_proof(item,CrossRoleBinding).has_independent_spatial_support
            for item in registered_cross.values()):
            raise ValueError("Cross solver count changed the independent measurement projection")
        best_cross = cross_competition.get("best")
        conditional_cross = cross_competition.get("conditional_proposal")
        conditional_failure = cross_competition.get("conditional_proposal_failure_kind")
        if conditional_failure != production_lane.get("conditional_proposal_failure_kind") or (
            conditional_cross is not None and (
                not any(binding["conditional_family_ids"] for binding in conditional_cross["direct_bindings"])
                or conditional_failure != CrossFailureKind.FAMILY_ASSIGNMENT_UNRESOLVED.value
            )
        ):
            raise ValueError("conditional Cross proposal lost its unresolved dependency")
        conditional_best = best_cross is not None and any(
            binding["conditional_family_ids"] for binding in best_cross["direct_bindings"]
        )
        if (
            conditional_best and cross_competition["status"] == CrossFitStatus.RESOLVED.value
            or cross_competition.get("failure_kind") == CrossFailureKind.FAMILY_ASSIGNMENT_UNRESOLVED.value
            and not conditional_best
        ):
            raise ValueError("Cross conditional family acquired resolved identity")
        expected_direct_support = [
            {key: binding[key] for key in (
                "observation_id", "role", "independent_support_region_count", "photo_domain_support"
            )}
            for binding in (() if best_cross is None else best_cross["direct_bindings"])
        ]
        if production_lane["cross_direct_support_regions"] != expected_direct_support:
            raise ValueError("Cross direct spatial support changed the selected measurement")
        for cross_fit in (
            cross_competition.get("best"),
            cross_competition.get("runner_up"),
            conditional_cross,
            *_validate_cross_fit_groups(cross_competition),
            *cross_competition["enclosing_support_fits"],
            *(item["cross_fit"] for item in placements),
        ):
            if cross_fit is None:
                continue
            _validate_cross_fit_binding_support(cross_fit, registered_cross, lane["cross_input"])
            authority = cross_fit.get("longitudinal_projection_authority")
            _validate_cross_longitudinal_projection_authority(authority)
            if authority["candidate_support_domains_px"] != expected_domains:
                raise ValueError("Cross support domains changed retained candidate geometry")


def _validate_cross_fit_groups(competition: dict[str, Any]) -> tuple[dict[str, Any], ...]:
    """Validate preserved groups without granting output or completeness authority."""

    all_fits = []
    for name in ("fit_groups", "conditional_fit_groups"):
        groups = competition.get(name)
        if not isinstance(groups, list):
            raise ValueError("Cross report lost its complete recorded group list")
        identities = set()
        for group in groups:
            if not isinstance(group, dict) or set(group) != {"fit", "independently_supported"}:
                raise ValueError("Cross group must retain its fit and support result")
            fit = group["fit"]
            supported = group["independently_supported"]
            if not isinstance(fit, dict) or type(supported) is not bool or fit.get("template_id") != competition.get("template_id"):
                raise ValueError("Cross group changed its template or support result")
            direct = fit.get("direct_bindings")
            inferred = fit.get("inferred_bindings")
            if not isinstance(direct, list) or not direct or not isinstance(inferred, list):
                raise ValueError("Cross group lost its binding identities")
            identity = (fit.get("direct_pair"), tuple(b["observation_id"] for b in direct))
            if identity in identities:
                raise ValueError("Cross report repeats a binding group")
            identities.add(identity)
            if name == "fit_groups" and any(b.get("conditional_family_ids") for b in direct):
                raise ValueError("canonical Cross group acquired conditional family authority")
            if supported and (
                any(not _read_common_proof(b,CrossRoleBinding).has_independent_spatial_support for b in direct)
                or fit.get("longitudinal_projection_authority", {}).get("state") != EvidenceState.SUPPORTED.value
            ):
                raise ValueError("supported Cross group lost independent spatial coverage")
            all_fits.append(fit)
    if len(all_fits) > competition["receipt"]["evaluated_fit_count"]:
        raise ValueError("Cross groups exceed recorded fit work")
    if all_fits and competition["status"] == CrossFitStatus.BOUND_EXCEEDED.value:
        raise ValueError("bound-exceeded Cross published a partial group set")
    return tuple(all_fits)


def validate_report_source_extent(record: dict[str, Any]) -> WorkspaceExtent:
    """Bind every source-domain representation to the canonical input raster."""

    profile = record.get("input", {}).get("profile", {})
    shape = profile.get("shape")
    orientation = profile.get("orientation")
    if (
        not isinstance(shape, list)
        or len(shape) != 3
        or any(type(value) is not int or value <= 0 for value in shape)
        or shape[2] != 3
        or profile.get("axes") != "YXS"
        or not isinstance(orientation, dict)
        or any(type(orientation.get(key)) is not int for key in (
            "original_tag", "raw_width", "raw_height"
        ))
    ):
        raise ValueError("canonical input source extent is invalid")
    mapping = orientation_mapping(
        orientation["original_tag"], orientation["raw_width"], orientation["raw_height"]
    )
    extent = WorkspaceExtent(shape[1], shape[0])
    extent_record = typed_read_model(extent)
    if (
        orientation != typed_read_model(mapping)
        or (mapping.canonical_width, mapping.canonical_height) != (extent.width, extent.height)
        or record.get("measurement", {}).get("source_extent") != extent_record
        or record.get("runtime_identity", {}).get("source", {}).get("orientation") != mapping.as_record()
        or record.get("output", {}).get("finalization", {}).get("deskew_assessment", {}).get("transform", {}).get("source_extent") != extent_record
    ):
        raise ValueError("report source extents disagree with canonical input")
    return extent


def validate_current_report_record(record: dict[str, Any]) -> None:
    token = _PROOF_READ_CACHE.set({})
    try:
        # Replaying original measurements allocates physical fact names just
        # like production. Never inherit the previous report's counters.
        with source_identity_scope():
            _validate_current_report_record(record)
    finally:
        _PROOF_READ_CACHE.reset(token)


def _validate_current_report_record(record: dict[str, Any]) -> None:
    if tuple(record) != CURRENT_REPORT_SECTIONS:
        raise ValueError("current report sections are incomplete or out of order")
    if (
        record["schema_id"] != REPORT_SCHEMA_ID
        or record["schema_revision"] != REPORT_SCHEMA_REVISION
    ):
        raise ValueError("report does not use the current-only schema")
    if record["configuration"]["measurement"].get("registered_normalization_revision") != REGISTERED_NORMALIZATION_REVISION:
        raise ValueError("report registered normalization revision is unavailable")
    from x5crop.report.configuration import native_coarse_intensity_read_model
    if record["configuration"]["measurement"].get("coarse_broad_intensity") != native_coarse_intensity_read_model():
        raise ValueError("report changed native coarse intensity units or scope")
    source_extent = validate_report_source_extent(record)
    measurement_plans = _validate_production_exterior_measurements(record, source_extent)
    from .contact_material_validation import validate_contact_material
    validate_contact_material(record, source_extent, measurement_plans, read_proof=_read_common_proof)
    from .native_separator_rail_validation import validate_native_separator_rail_report
    validate_native_separator_rail_report(record,source_extent,measurement_plans,read_proof=_read_common_proof)
    from .peak_source_validation import validate_ordinary_peak_associations
    validate_ordinary_peak_associations(record, read_proof=_read_common_proof, source_extent=source_extent)
    from .native_continuity_validation import validate_native_continuity
    validate_native_continuity(record, read_proof=_read_common_proof)
    from .native_support_connection_validation import validate_native_support_connections
    validate_native_support_connections(record, read_proof=_read_common_proof)
    from .native_coverage_retention_validation import validate_ordinary_native_coverage_retention
    validate_ordinary_native_coverage_retention(record, read_proof=_read_common_proof, source_extent=source_extent)
    from .sequence_connection_validation import validate_sequence_connections
    validate_sequence_connections(record,read_proof=_read_common_proof)
    from .sequence_polarity_validation import validate_sequence_polarity
    validate_sequence_polarity(record,read_proof=_read_common_proof)
    from .photo_domain_support_validation import validate_photo_domain_support
    validate_photo_domain_support(record,read_proof=_read_common_proof,source_extent=source_extent)
    phase_selections = _validate_geometry(record, source_extent, measurement_plans=measurement_plans)
    _validate_gate(record["candidate_gate"], "candidate")
    _validate_gate(record["decision"]["gate"], "decision")
    _validate_aggregate_gate_binding(record)
    status = record["decision"].get("status")
    reasons = tuple(record["decision"].get("final_review_reasons", ()))
    if (
        status not in {"approved_auto", "needs_review"}
        or any(reason not in FINAL_REVIEW_REASONS for reason in reasons)
        or (status == "approved_auto") != (not reasons)
    ):
        raise ValueError("DecisionGate status/reasons are inconsistent")
    if status == "approved_auto" and phase_selections:
        for gate in (record["candidate_gate"], record["decision"]["gate"]):
            if gate["passed"] is not True or any(check["state"] != EvidenceState.SUPPORTED.value for check in gate["checks"]):
                raise ValueError("approved common phase output lacks both complete Gate approvals")
    _validate_finalization(record, source_extent, phase_selections=phase_selections)
    runtime = record["runtime_identity"]
    source = runtime.get("source", {})
    if (
        "runtime_environment" in runtime
        or not isinstance(source.get("input_ordinal"), int)
        or source.get("input_ordinal", 0) <= 0
        or not isinstance(source.get("orientation"), dict)
    ):
        raise ValueError("runtime identity is not lightweight")
    _validate_development(record, phase_selections=phase_selections)
