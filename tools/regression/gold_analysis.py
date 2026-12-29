"""Run source-bound diagnostics against the current development gold."""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
import hashlib
import json
import math
from pathlib import Path
from shutil import copyfileobj
import statistics
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
from typing import Any, Iterable, Sequence

import numpy as np

from x5crop.configuration.scan_canvas import (
    ScanCanvasDetectionConfiguration,
)
from x5crop.detection.evidence.scan_canvas import observe_scan_canvas
from x5crop.run_local_identity import source_identity_scope
from x5crop.detection.photo_geometry.template_measurement_plan import (
    compile_template_measurement_plan,
)
from x5crop.detection.photo_geometry.source_geometry import SourceScanGeometry
from x5crop.detection.photo_geometry.template_phase_model import NATIVE_PHASE_RETENTION_CLASS_COUNT
from x5crop.detection.photo_geometry.template_phase_review import MAX_INDEPENDENT_PHASE_REVIEWS
from x5crop.detection.photo_geometry.template_projection_input_review import MAX_PROJECTION_INPUT_PHASE_REVIEWS
from x5crop.detection.photo_geometry.template_source_clipped import SOURCE_CLIPPED_CLASS_COUNT
from x5crop.detection.photo_geometry.template_retained_proposal_capacity import MAX_RETAINED_SOURCE_PROPOSALS
from x5crop.detection.source_core import SourceStripValidationDomain
from x5crop.domain import Box
from x5crop.io.tiff import read_tiff
from x5crop.formats import (
    APERTURE_COMPATIBILITY_SPEC,
    ENCLOSING_SUPPORT_APERTURE_CALIBRATION_SPEC,
    format_spec,
)
from x5crop.formats.scan_canvas import scan_canvas_specs_for_format
from x5crop.report.read_models import typed_read_model

from .accuracy import (
    DEVELOPMENT_GOLD_COHORT_PATH,
    PROJECT_ROOT,
    validate_gold_source_identities,
    validate_release_gold_task_result,
)
from .file_identity import sha256_file
from .gold_geometry import (
    canonical_gold_point,
    gold_frame_diagnostics,
    gold_proposal_frame_diagnostics,
    placement_proposal_gold_diagnostics,
    validate_proposal_coverage,
    validate_selected_candidate_coverage,
)
from .report_validation import _read_common_proof, validate_current_report_record, validate_placement_feature_record
from .gold_native_association import native_association_diagnostic
from .gold_native_connections import native_local_connection_diagnostic
from .gold_composition import composition_by_format, photo_composition, summarize_composition


ANALYSIS_RECORD_SCHEMA = "x5crop_development_gold_analysis_record_v80"
ANALYSIS_SUMMARY_SCHEMA = "x5crop_development_gold_analysis_summary_v82"
RETAINED_PLACEMENT_SCOPE = "retained_canonical_conditional_independent_phase_source_size_review_native_member_review_complete_common_output_and_window_center_review"
STAGE_INDEX_CONTRACT = "x5crop_gold_optimization_stage_index_v1"
STAGE_ONE_MAX_LATTICE_RESIDUAL_FRACTION = 0.02
SOURCE_TIMEOUT_SECONDS = 600
COMPARATOR_SOURCE_PATHS = (
    "tools/manual_annotation/model.py",
    "tools/regression/accuracy.py",
    "tools/regression/common_output_validation.py",
    "tools/regression/coherent_cross_validation.py",
    "tools/regression/current_output_validation.py",
    "tools/regression/development_run.py",
    "tools/regression/gold_analysis.py",
    "tools/regression/gold_boundary_features.py",
    "tools/regression/gold_composition.py",
    "tools/regression/gold_geometry.py",
    "tools/regression/gold_native_association.py",
    "tools/regression/gold_native_connections.py",
    "tools/regression/gold_spatial_incidence.py",
    "tools/regression/guarded_raster_ordinal_validation.py",
    "tools/regression/independent_phase_runner_validation.py",
    "tools/regression/leading_role_validation.py",
    "tools/regression/material_registration_validation.py",
    "tools/regression/native_continuity_validation.py",
    "tools/regression/native_coverage_retention_validation.py",
    "tools/regression/native_compartment_validation.py",
    "tools/regression/native_divider_ordinal_validation.py",
    "tools/regression/native_separator_face_validation.py",
    "tools/regression/native_stock_partition_validation.py",
    "tools/regression/native_contact_separator_validation.py",
    "tools/regression/native_optical_compartment_validation.py",
    "tools/regression/native_scanner_stock_validation.py",
    "tools/regression/native_single_aperture_validation.py",
    "tools/regression/native_terminal_stock_faces_validation.py",
    "tools/regression/native_terminal_stock_report.py",
    "tools/regression/native_support_connection_validation.py",
    "tools/regression/native_member_review_validation.py",
    "tools/regression/fixed_window_center_validation.py",
    "tools/regression/photo_domain_support_validation.py",
    "tools/regression/photo_frame_output_validation.py",
    "tools/regression/photo_frame_report_validation.py",
    "tools/regression/phase_output_validation.py",
    "tools/regression/peak_source_validation.py",
    "tools/regression/report_sequence_validation.py",
    "tools/regression/report_validation.py",
    "tools/regression/report_value_validation.py",
    "tools/regression/scoped_photo_exterior_validation.py",
    "tools/regression/scoped_photo_texture_validation.py",
    "tools/regression/sequence_connection_validation.py",
    "tools/regression/sequence_polarity_validation.py",
    "tools/regression/source_native_size_validation.py",
    "tools/regression/global_common_size_validation.py",
)


def _complete_phase_output_diagnostic(lane):
    scopes = lane["phase_competition"]["competition_scopes"]
    proof = lane["complete_phase_output"]
    return {
        "scope_count": len(scopes),
        "producer_evaluation_count": len(lane["phase_competition"]["competition_scope_evaluations"]),
        "record_count": sum(len(scope["members"]) for scope in scopes),
        "scopes": [{"scope_id": scope["scope_id"], "record_count": len(scope["members"]),
                    "projection_evaluated": scope["projection_evaluated"],
                    "bound_exceeded": scope["bound_exceeded"]} for scope in scopes],
        "validation": None if proof is None else {
            "state": proof["state"], "scope": proof["scope"],
            "member_count": len(proof["members"]),
            "qualified_member_count": sum(not member["gaps"] for member in proof["members"]),
            "physically_refuted_member_count": len(proof["refuted_member_keys"]),
            "common_obligation_member_count": len(proof["common_member_keys"]),
            "member_disposition_counts": dict(sorted(Counter(member["disposition"] for member in proof["members"]).items())),
            "cross_context_count": sum(member["cross_context"] is not None for member in proof["members"]),
            "native_grid_association_states": dict(sorted(Counter(
                member["native_grid_association"]["state"] for member in proof["members"]
                if member["native_grid_association"] is not None).items())),
            "native_grid_lp_solve_count": sum(member["work"]["native_grid_lp_solve_count"]
                                               for member in proof["members"]),
            "native_grid_independent_constraint_count": sum(len(member["native_grid_association"]["independent_constraints"])
                for member in proof["members"] if member["native_grid_association"] is not None),
            "native_grid_uncompiled_anchor_member_count": sum(bool(member["native_grid_association"]["uncompiled_grid_anchor_role_indices"])
                for member in proof["members"] if member["native_grid_association"] is not None),
            "native_grid_uncompiled_unqualified_anchor_count": sum(len(set(
                member["native_grid_association"]["uncompiled_grid_anchor_role_indices"]).intersection(
                member["native_grid_association"]["unqualified_grid_anchor_role_indices"]))
                for member in proof["members"] if member["native_grid_association"] is not None),
            "late_nominal_grid_solve_count": sum(member["work"]["late_nominal_grid_solve_count"]
                                                for member in proof["members"]),
            "late_nominal_grid_solve_success_count": sum(member["work"]["late_nominal_grid_solve_success_count"]
                                                        for member in proof["members"]),
            "current_holder_unavailable_count": sum(member["admission"] is not None
                and not member["admission"]["current_holder_admitted"] for member in proof["members"]),
            "current_holder_unbound_model_count": sum(member["admission"] is not None
                and any(v["observation_id"] is None for v in member["admission"]["current_holder_violations"])
                for member in proof["members"]),
            "adjacency_propagation_count": sum(member["adjacency_propagation"] is not None for member in proof["members"]),
            "adjacency_propagation_success_count": sum(member["adjacency_propagation"] is not None
                and member["adjacency_propagation"]["output_fit"] is not None for member in proof["members"]),
            "adjacency_nominal_grid_solve_count": sum(member["work"]["adjacency_nominal_grid_solve_count"]
                for member in proof["members"]),
            "output_member_count": sum(bool(member["output_footprints"])
                or member['native_photo_output'] is not None
                and bool(member['native_photo_output']['output_footprints']) for member in proof['members']),
            'native_output_attempt_count': sum(member['native_photo_output'] is not None for member in proof['members']),
            'native_output_qualified_member_count': sum(member['native_photo_output'] is not None
                and member['native_photo_output']['state'] == 'supported' for member in proof['members']),
            'native_output_leaf_count': sum(len(member['native_photo_output']['placements'])
                for member in proof['members'] if member['native_photo_output'] is not None),
            'native_output_failure_counts': dict(sorted(Counter(member['native_photo_output']['failure_kind']
                for member in proof['members'] if member['native_photo_output'] is not None
                and member['native_photo_output']['failure_kind'] is not None).items())),
            'native_output_work_units': sum(member['work']['native_frame_output_work_units'] for member in proof['members']),
            "gap_counts": dict(sorted(Counter(gap for member in proof["members"] for gap in member["gaps"]).items())),
            "common_output_count": len(proof["common_outputs"]), "common_failure": proof["common_failure"],
            "bound_exceeded": proof["bound_exceeded"], "work_units": proof["work_units"],
            "peak_temporary_bytes": proof["peak_temporary_bytes"],
            "source_size_state": None if proof["source_size_proof"] is None else proof["source_size_proof"]["state"],
            "scope_outputs": [{"scope_id": item["scope_id"], "state": item["state"],
                "member_count": len(item["source_size_proof"]["member_keys"]),
                "physically_refuted_member_count": len(item["refuted_member_keys"]),
                "source_size_state": item["source_size_proof"]["state"],
                "source_size_gaps": item["source_size_proof"]["gaps"],
                "width_pair_count": len(item["source_size_proof"]["width_pairs"]),
                "common_output_count": len(item["common_outputs"]), "common_failure": item["common_failure"]}
                for item in proof["scope_outputs"]],
        },
    }


def _current_phase_scope_gold_diagnostic(record, lane):
    """Label the current producer's windows without granting output authority.

    The caller has validated the exact production report.  These windows are
    post-Gate diagnostics, outside retained proposals and release coverage.
    Never substitute another (possibly more favorable) historical scope.
    """
    phase = lane["phase_competition"]
    scope_id = phase["current_competition_scope_id"]
    proof = lane["complete_phase_output"]
    if scope_id is None or proof is None:
        return None
    scopes = [item for item in phase["competition_scopes"] if item["scope_id"] == scope_id]
    outputs = [item for item in proof["scope_outputs"] if item["scope_id"] == scope_id]
    if len(scopes) != 1 or len(outputs) > 1 or not outputs and scopes[0]["members"]:
        raise ValueError("current phase diagnostic requires its exact unique producer scope")
    scoped = outputs[0] if outputs else {
        "common_outputs": [], "state": "unavailable",
        "common_failure": "current producer scope retained no members",
    }
    windows = scoped["common_outputs"]
    generated = bool(windows)
    from .gold_geometry import _compose_proposal
    plan = _compose_proposal(windows)
    diagnostic = placement_proposal_gold_diagnostics(record, {
        "state": "generated" if generated else "unavailable",
        "output_footprints": windows if plan is None else typed_read_model(plan.windows),
    })
    window_budgets = [{
        "geometry_id": output["geometry_id"],
        "member_placement_ids": [item["placement_id"] for item in output["member_budgets"]],
        "state": _runtime_budget_state(
            [item["assessment"] for item in output["member_budgets"]],
            expected_count=len(output["members"]),
        ),
    } for output in windows]
    budget_state = (
        "not_evaluated" if not windows else
        "incomplete" if len(windows) != record["count"]
            or any(item["state"] in {"not_evaluated", "incomplete"} for item in window_budgets) else
        "failed" if any(item["state"] == "failed" for item in window_budgets)
            or plan is not None and not plan.supported else "passed"
    )
    return {
        "diagnostic_only": True,
        "scope_id": scope_id,
        "member_count": len(scopes[0]["members"]),
        "scope_state": scoped["state"],
        "common_failure": scoped["common_failure"],
        "generation_state": "generated" if generated else "unavailable",
        "window_budgets": window_budgets,
        "budget_state": budget_state,
        "geometry_conformance": diagnostic["geometry_conformance"],
        "geometry_failure": diagnostic["geometry_failure"],
        "frame_diagnostics": _frame_diagnostics_with_physical_identity(
            record, diagnostic["frame_diagnostics"],
        ),
    }


def line_axis_position(
    geometry: dict[str, Any],
    line: dict[str, Any],
    *,
    axis: str,
    reference_trace_px: float,
) -> float:
    """Evaluate one raw gold line on a canonical long/cross reference trace."""

    if axis not in {"sequence", "cross"}:
        raise ValueError("gold analysis axis is invalid")
    points = tuple(
        canonical_gold_point(geometry, point)
        for point in line["points_raw"]
    )
    horizontal = geometry["strip_orientation"] == "horizontal"
    sequence_axis = 0 if horizontal else 1
    cross_axis = 1 - sequence_axis
    dependent = sequence_axis if axis == "sequence" else cross_axis
    independent = cross_axis if axis == "sequence" else sequence_axis
    denominator = points[1][independent] - points[0][independent]
    if abs(denominator) < 1.0e-9:
        raise ValueError("gold line does not span its independent axis")
    fraction = (reference_trace_px - points[0][independent]) / denominator
    return points[0][dependent] + fraction * (
        points[1][dependent] - points[0][dependent]
    )


def _canonical_axis_extents(
    geometry: dict[str, Any],
) -> tuple[float, float]:
    extent = geometry["coordinate_system"]["canonical_extent"]
    horizontal = geometry["strip_orientation"] == "horizontal"
    long_extent = float(extent["width"] if horizontal else extent["height"])
    cross_extent = float(extent["height"] if horizontal else extent["width"])
    return long_extent, cross_extent


def _line_pool(geometry: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {
        str(line["line_id"]): line for line in geometry["boundary_pool"]
    }


def _boundary_pair_by_ordinal(
    geometry: dict[str, Any],
) -> dict[int, tuple[dict[str, Any], dict[str, Any], str]]:
    lines = _line_pool(geometry)
    pairs: dict[int, tuple[dict[str, Any], dict[str, Any], str]] = {}
    for slot in geometry["slots"]:
        reference = slot["reference_geometry"]
        if reference["kind"] != "boundary_pair":
            continue
        pairs[int(slot["ordinal"])] = (
            lines[str(reference["start_boundary_id"])],
            lines[str(reference["end_boundary_id"])],
            str(slot["slot_kind"]),
        )
    return pairs


def _outside_distance(interval: object, value: float) -> float:
    minimum = float(getattr(interval, "minimum"))
    maximum = float(getattr(interval, "maximum"))
    return max(minimum - value, value - maximum, 0.0)


def _physical_prior_diagnostic(record: dict[str, Any]) -> dict[str, Any]:
    """Compare one confirmed source against the current physical catalogue."""

    geometry = record["confirmed_geometry"]
    physical = format_spec(str(record["format_id"]))
    frame = physical.frame
    long_extent, cross_extent = _canonical_axis_extents(geometry)
    profiles = scan_canvas_specs_for_format(physical.format_id)
    observed_aspect = long_extent / cross_extent
    nearest_profile = min(
        profiles,
        key=lambda item: (
            abs(observed_aspect - item.aspect) / item.aspect,
            item.profile_id,
        ),
    )
    aspect_error = (
        abs(observed_aspect - nearest_profile.aspect) / nearest_profile.aspect
    )
    canvas_configuration = ScanCanvasDetectionConfiguration(profiles)
    canvas_evidence = observe_scan_canvas(
        int(long_extent),
        int(cross_extent),
        "horizontal",
        canvas_configuration,
    )
    selected_profile = canvas_evidence.selected_profile
    scale_authority = canvas_evidence.axis_scales
    source_geometry = (
        None
        if scale_authority is None
        else SourceScanGeometry.create(
            frame,
            scale_authority=scale_authority,
        )
    )
    plan = None
    if selected_profile is not None and scale_authority is not None:
        holder_count = physical.holder_full_count(selected_profile.profile_id)
        if holder_count is None:
            raise ValueError("selected scan canvas has no format capacity")
        plan = compile_template_measurement_plan(
            format_spec=physical,
            frame_spec=frame,
            count=int(record["count"]),
            full_count=holder_count,
            holder_full_count=holder_count,
            lane_authority=SourceStripValidationDomain(
                lane_id="gold-physics",
                work_box=Box(0, 0, int(long_extent), int(cross_extent)),
                source_axis_long="x",
                authority_profile_id=selected_profile.profile_id,
            ),
            layout="horizontal",
            scale_authority=scale_authority,
        )

    pairs = _boundary_pair_by_ordinal(geometry)
    shared = geometry["shared_edges"]
    cross_reference = (cross_extent - 1.0) / 2.0
    sequence_scale_px_per_nominal_mm = (
        None
        if selected_profile is None
        else long_extent / selected_profile.long_axis_mm
    )
    cross_scale_px_per_nominal_mm = (
        None
        if selected_profile is None
        else cross_extent / selected_profile.short_axis_mm
    )
    frame_ratio_measurements: list[float] = []
    frame_width_estimates_mm: list[float] = []
    frame_height_estimates_mm: list[float] = []
    frame_width_prior_containment: list[bool] = []
    frame_height_prior_containment: list[bool] = []
    excluded_frame_count = 0
    shared_directly_visible = all(
        edge["review_basis"] == "directly_visible" for edge in shared
    )
    for start, end, slot_kind in pairs.values():
        if (
            not shared_directly_visible
            or slot_kind != "image"
            or start["review_basis"] != "directly_visible"
            or end["review_basis"] != "directly_visible"
        ):
            excluded_frame_count += 1
            continue
        start_position = line_axis_position(
            geometry,
            start,
            axis="sequence",
            reference_trace_px=cross_reference,
        )
        end_position = line_axis_position(
            geometry,
            end,
            axis="sequence",
            reference_trace_px=cross_reference,
        )
        long_reference = (start_position + end_position) / 2.0
        top = line_axis_position(
            geometry,
            shared[0],
            axis="cross",
            reference_trace_px=long_reference,
        )
        bottom = line_axis_position(
            geometry,
            shared[1],
            axis="cross",
            reference_trace_px=long_reference,
        )
        width = abs(end_position - start_position)
        height = abs(bottom - top)
        if min(width, height) <= 0.0:
            raise ValueError("gold frame has non-positive physical extent")
        if (
            sequence_scale_px_per_nominal_mm is not None
            and cross_scale_px_per_nominal_mm is not None
        ):
            width_mm = width / sequence_scale_px_per_nominal_mm
            height_mm = height / cross_scale_px_per_nominal_mm
            frame_width_estimates_mm.append(width_mm)
            frame_height_estimates_mm.append(height_mm)
            frame_ratio_measurements.append(width_mm / height_mm)
        if source_geometry is not None:
            frame_width_prior_containment.append(
                source_geometry.width_state.extent_projection_px().contains(
                    width
                )
            )
            frame_height_prior_containment.append(
                source_geometry.height_state.extent_projection_px().contains(
                    height
                )
            )

    gap_estimates_mm: list[float] = []
    gap_prior_containment: list[bool] = []
    pitch_estimates_mm: list[float] = []
    pitch_prior_containment: list[bool] = []
    excluded_separator_count = 0
    for adjacency in geometry["adjacencies"]:
        if adjacency["kind"] != "separator":
            continue
        left = pairs.get(int(adjacency["left_ordinal"]))
        right = pairs.get(int(adjacency["right_ordinal"]))
        if (
            left is None
            or right is None
            or left[1]["review_basis"] != "directly_visible"
            or right[0]["review_basis"] != "directly_visible"
        ):
            excluded_separator_count += 1
            continue
        left_end = line_axis_position(
            geometry,
            left[1],
            axis="sequence",
            reference_trace_px=cross_reference,
        )
        right_start = line_axis_position(
            geometry,
            right[0],
            axis="sequence",
            reference_trace_px=cross_reference,
        )
        gap = right_start - left_end
        if gap < 0.0:
            raise ValueError("gold separator contradicts physical order")
        if sequence_scale_px_per_nominal_mm is not None:
            gap_estimates_mm.append(
                gap / sequence_scale_px_per_nominal_mm
            )
        if (
            left[0]["review_basis"] == "directly_visible"
            and right[1]["review_basis"] == "directly_visible"
        ):
            left_start = line_axis_position(
                geometry,
                left[0],
                axis="sequence",
                reference_trace_px=cross_reference,
            )
            right_end = line_axis_position(
                geometry,
                right[1],
                axis="sequence",
                reference_trace_px=cross_reference,
            )
            pitch = (
                (right_start - left_start) + (right_end - left_end)
            ) / 2.0
            if pitch <= 0.0:
                raise ValueError("gold pitch contradicts physical order")
            if sequence_scale_px_per_nominal_mm is not None:
                pitch_estimates_mm.append(
                    pitch / sequence_scale_px_per_nominal_mm
                )
            if plan is not None:
                pitch_prior_containment.append(
                    plan.template_spec.pitch_px.minimum
                    <= pitch
                    <= plan.template_spec.pitch_px.maximum
                )
        if frame.format_gap_prior_mm is not None and plan is not None:
            gap_prior_containment.append(
                plan.template_spec.nominal_gap_px.minimum
                <= gap
                <= plan.template_spec.nominal_gap_px.maximum
            )

    corridor = {
        "available": False,
        "trace_count": 0,
        "top_outside_trace_count": 0,
        "bottom_outside_trace_count": 0,
        "maximum_top_outside_px": None,
        "maximum_bottom_outside_px": None,
    }
    if plan is not None:
        projected = plan.projected_queries
        top_outside: list[float] = []
        bottom_outside: list[float] = []
        for trace, top_interval, bottom_interval in zip(
            projected.cross_trace_positions_px,
            projected.top_measurement_intervals_px,
            projected.bottom_measurement_intervals_px,
            strict=True,
        ):
            top_position = line_axis_position(
                geometry,
                shared[0],
                axis="cross",
                reference_trace_px=float(trace),
            )
            bottom_position = line_axis_position(
                geometry,
                shared[1],
                axis="cross",
                reference_trace_px=float(trace),
            )
            top_outside.append(_outside_distance(top_interval, top_position))
            bottom_outside.append(
                _outside_distance(bottom_interval, bottom_position)
            )
        corridor = {
            "available": True,
            "trace_count": len(top_outside),
            "top_outside_trace_count": sum(value > 0.0 for value in top_outside),
            "bottom_outside_trace_count": sum(
                value > 0.0 for value in bottom_outside
            ),
            "maximum_top_outside_px": max(top_outside, default=0.0),
            "maximum_bottom_outside_px": max(bottom_outside, default=0.0),
        }

    return {
        "source_sha256": record["source_sha256"],
        "format_id": physical.format_id,
        "count": int(record["count"]),
        "scan_canvas_outcome": canvas_evidence.outcome.value,
        "scan_canvas_matching_profile_ids": [
            match.profile.profile_id for match in canvas_evidence.matches
        ],
        "scan_canvas_profile_id": (
            None if selected_profile is None else selected_profile.profile_id
        ),
        "nearest_scan_canvas_profile_id": nearest_profile.profile_id,
        "scan_canvas_aspect_error_ratio": aspect_error,
        "scan_canvas_scale_authority_supported": scale_authority is not None,
        "dimension_estimate_basis": (
            "gold_native_geometry_divided_by_selected_nominal_holder_axis_scale"
        ),
        "sequence_scale_px_per_nominal_mm": (
            sequence_scale_px_per_nominal_mm
        ),
        "cross_scale_px_per_nominal_mm": cross_scale_px_per_nominal_mm,
        "frame_ratio_measurements": frame_ratio_measurements,
        "holder_normalized_frame_width_estimates_mm": (
            frame_width_estimates_mm
        ),
        "holder_normalized_frame_height_estimates_mm": (
            frame_height_estimates_mm
        ),
        "frame_width_prior_containment": frame_width_prior_containment,
        "frame_height_prior_containment": frame_height_prior_containment,
        "excluded_frame_count": excluded_frame_count,
        "holder_normalized_separator_gap_estimates_mm": gap_estimates_mm,
        "separator_gap_prior_containment": gap_prior_containment,
        "holder_normalized_pitch_estimates_mm": pitch_estimates_mm,
        "pitch_prior_containment": pitch_prior_containment,
        "excluded_separator_count": excluded_separator_count,
        "cross_corridor": corridor,
    }


def _referenced_sequence_roles(
    geometry: dict[str, Any],
) -> tuple[dict[str, Any], ...]:
    lines = {line["line_id"]: line for line in geometry["boundary_pool"]}
    roles: list[dict[str, Any]] = []
    for slot in geometry["slots"]:
        reference = slot["reference_geometry"]
        if reference["kind"] != "boundary_pair":
            continue
        for role, key in (
            ("start", "start_boundary_id"),
            ("end", "end_boundary_id"),
        ):
            line_id = reference[key]
            roles.append(
                {
                    "ordinal": int(slot["ordinal"]),
                    "slot_kind": slot["slot_kind"],
                    "role": role,
                    "line_id": line_id,
                    "line": lines[line_id],
                }
            )
    return tuple(roles)


def native_boundary_association_diagnostic(geometry, lane, *, native_compartments=None, native_optical_ordinals=None,
                                           native_single_aperture=None):
    references = []
    for item in _referenced_sequence_roles(geometry):
        zero, one = (line_axis_position(geometry, item["line"], axis="sequence", reference_trace_px=trace)
                     for trace in (0.0, 1.0))
        references.append({"ordinal": item["ordinal"], "role": item["role"], "line_id": item["line_id"],
            "review_basis": item["line"]["review_basis"], "position_at_trace_zero_px": zero, "slope": one - zero})
    return native_association_diagnostic(lane, references, count=int(geometry["count"]), read_proof=_read_common_proof,
        native_compartments=native_compartments, native_optical_ordinals=native_optical_ordinals,
        native_single_aperture=native_single_aperture)


def native_endpoint_connection_diagnostic(source, *, source_lane, sequence_edges, side_lines,
                                        existing_pixel_work, original_measurements):
    """Keep the native pixel measurement API separate from reference geometry."""
    before = source.stat()
    rgb, _profile, _warnings = read_tiff(source)
    scales = source_lane["scan_canvas"]["axis_scales"]
    result = native_local_connection_diagnostic(rgb,
        layout="horizontal" if scales["source_width_axis"] == "x" else "vertical",
        sequence_edges=sequence_edges, side_lines=side_lines, scales=scales,
        existing_pixel_work=existing_pixel_work, original_measurements=original_measurements)
    after = source.stat()
    if before.st_size != after.st_size or before.st_mtime_ns != after.st_mtime_ns:
        raise ValueError("source stat identity changed across native endpoint measurement")
    return result


def gold_lattice_fit(geometry: dict[str, Any]) -> dict[str, Any] | None:
    """Fit the fixed phase/pitch/W model to gold geometry only."""

    _, cross_extent = _canonical_axis_extents(geometry)
    reference_trace = (cross_extent - 1.0) / 2.0
    rows: list[list[float]] = []
    values: list[float] = []
    widths: list[float] = []
    by_ordinal: dict[int, dict[str, float]] = defaultdict(dict)
    for role in _referenced_sequence_roles(geometry):
        ordinal = int(role["ordinal"])
        boundary_role = str(role["role"])
        position = line_axis_position(
            geometry,
            role["line"],
            axis="sequence",
            reference_trace_px=reference_trace,
        )
        rows.append(
            [
                1.0,
                float(ordinal - 1),
                1.0 if boundary_role == "end" else 0.0,
            ]
        )
        values.append(position)
        by_ordinal[ordinal][boundary_role] = position
    for pair in by_ordinal.values():
        if set(pair) == {"start", "end"}:
            widths.append(pair["end"] - pair["start"])
    if len(set(by_ordinal)) < 2 or not widths:
        return None
    matrix = np.asarray(rows, dtype=np.float64)
    target = np.asarray(values, dtype=np.float64)
    solution, _, rank, _ = np.linalg.lstsq(matrix, target, rcond=None)
    if int(rank) != 3:
        return None
    fitted = matrix @ solution
    residuals = target - fitted
    median_width = float(statistics.median(widths))
    if not math.isfinite(median_width) or median_width <= 0.0:
        return None
    return {
        "reference_trace_px": reference_trace,
        "phase_px": float(solution[0]),
        "pitch_px": float(solution[1]),
        "frame_width_px": float(solution[2]),
        "median_observed_frame_width_px": median_width,
        "maximum_absolute_role_residual_px": float(np.max(np.abs(residuals))),
        "rms_role_residual_px": float(np.sqrt(np.mean(residuals**2))),
        "maximum_absolute_role_residual_fraction_of_frame_width": (
            float(np.max(np.abs(residuals))) / median_width
        ),
    }


def optimization_stage_index(record: dict[str, Any]) -> dict[str, Any]:
    """Derive a validation-only stage; never feed it to production runtime."""

    geometry = record["confirmed_geometry"]
    lattice = gold_lattice_fit(geometry)
    if record["cohort_role"] == "challenge":
        return {
            "contract": STAGE_INDEX_CONTRACT,
            "stage": "stage3_challenge",
            "reasons": list(geometry["evaluation_role"]["reasons"]),
            "gold_lattice_fit": lattice,
        }

    roles = _referenced_sequence_roles(geometry)
    reasons: list[str] = []
    if int(record["count"]) < 3:
        reasons.append("fewer_than_three_slots")
    if any(item["slot_kind"] != "image" for item in geometry["slots"]):
        reasons.append("non_image_slot")
    if any(item["line"]["review_basis"] != "directly_visible" for item in roles):
        reasons.append("non_direct_sequence_reference")
    if any(
        edge["review_basis"] != "directly_visible"
        for edge in geometry["shared_edges"]
    ):
        reasons.append("non_direct_shared_edge")
    if any(item["kind"] != "separator" for item in geometry["adjacencies"]):
        reasons.append("non_separator_adjacency")
    if lattice is None:
        reasons.append("gold_lattice_not_identifiable")
    elif (
        lattice["maximum_absolute_role_residual_fraction_of_frame_width"]
        > STAGE_ONE_MAX_LATTICE_RESIDUAL_FRACTION
    ):
        reasons.append("gold_lattice_residual_over_2_percent")
    return {
        "contract": STAGE_INDEX_CONTRACT,
        "stage": "stage1_core_nominal" if not reasons else "stage2_harder_nominal",
        "reasons": reasons,
        "gold_lattice_fit": lattice,
    }


def _interval_contains(interval: object, value: float) -> bool:
    return (
        isinstance(interval, dict)
        and float(interval["minimum"]) <= value <= float(interval["maximum"])
    )


def _interval_distance(interval: dict[str, Any], value: float) -> float:
    minimum = float(interval["minimum"])
    maximum = float(interval["maximum"])
    if value < minimum:
        return minimum - value
    if value > maximum:
        return value - maximum
    return 0.0


def _selected_native_placement(
    lane: dict[str, Any], *, common_phase_placement_id: str | None = None,
) -> dict[str, Any] | None:
    competition = lane["placement_competition"]
    selected_id = competition.get("selected_placement_id")
    if selected_id is None or selected_id == common_phase_placement_id:
        return None
    common = lane.get("common_h_output")
    if isinstance(common, dict) and common.get("placement_id") == selected_id:
        if (
            "failure" not in common
            or "output_footprints" not in common
            or common["failure"] is not None
            or not common["output_footprints"]
        ):
            raise ValueError("selected common H output is incomplete")
        # A common crop intentionally has no single native line to diagnose.
        return None
    matches = tuple(
        placement
        for placement in competition["placements"]
        if placement["placement_id"] == selected_id
    )
    if len(matches) != 1:
        raise ValueError("selected placement identity is not unique")
    return matches[0]


def sequence_boundary_diagnostics(
    geometry: dict[str, Any],
    lane: dict[str, Any],
    *,
    placement_state: str,
    common_phase_placement_id: str | None = None,
) -> tuple[dict[str, Any], ...]:
    observations = tuple(lane["observations"]["sequence_edges"])
    observation_by_id = {
        item["observation_id"]: item for item in observations
    }
    competition = lane["phase_competition"]
    best = competition.get("best")
    bound_ids = (
        []
        if best is None
        else [
            None if binding is None else str(binding["observation_id"])
            for binding in best["role_bindings"]
        ]
    )
    selected_placement = _selected_native_placement(lane, common_phase_placement_id=common_phase_placement_id)
    selected_frames = (
        () if selected_placement is None else selected_placement["frames"]
    )
    _, cross_extent = _canonical_axis_extents(geometry)
    common_trace = (cross_extent - 1.0) / 2.0
    results: list[dict[str, Any]] = []
    for item in _referenced_sequence_roles(geometry):
        role_index = 2 * (int(item["ordinal"]) - 1) + (
            1 if item["role"] == "end" else 0
        )
        qualified_matches: list[str] = []
        position_matches: list[str] = []
        nearest_distance = math.inf
        for observation in observations:
            gold_position = line_axis_position(
                geometry,
                item["line"],
                axis="sequence",
                reference_trace_px=float(observation["reference_trace_px"]),
            )
            interval = observation["full_position_interval_px"]
            nearest_distance = min(
                nearest_distance,
                _interval_distance(interval, gold_position),
            )
            if not _interval_contains(interval, gold_position):
                continue
            observation_id = str(observation["observation_id"])
            position_matches.append(observation_id)
            if item["role"] in observation["qualified_anchor_roles"]:
                qualified_matches.append(observation_id)
        bound_id = bound_ids[role_index] if role_index < len(bound_ids) else None
        if bound_id in qualified_matches:
            diagnostic_class = "observed_and_bound"
        elif qualified_matches:
            diagnostic_class = "observed_but_unbound"
        elif position_matches:
            diagnostic_class = "observed_but_role_unqualified"
        elif bound_id is None:
            diagnostic_class = "template_inferred_without_gold_observation"
        else:
            diagnostic_class = "bound_elsewhere_without_gold_observation"
        if competition["status"] != "resolved" or placement_state != "supported":
            resolution = "competing_or_unresolved"
        else:
            resolution = "resolved"
        gold_common = line_axis_position(
            geometry,
            item["line"],
            axis="sequence",
            reference_trace_px=common_trace,
        )
        frame_index = int(item["ordinal"]) - 1
        selected = (
            None
            if frame_index >= len(selected_frames)
            else float(selected_frames[frame_index][item["role"]]["canonical_position_px"])
        )
        bound_observation = observation_by_id.get(bound_id)
        results.append(
            {
                "axis": "sequence",
                "ordinal": item["ordinal"],
                "slot_kind": item["slot_kind"],
                "role": item["role"],
                "gold_line_id": item["line_id"],
                "gold_review_basis": item["line"]["review_basis"],
                "gold_position_px": gold_common,
                "selected_position_px": selected,
                "selected_minus_gold_px": (
                    None if selected is None else selected - gold_common
                ),
                "bound_observation_id": bound_id,
                "bound_observation_position_px": (
                    None
                    if bound_observation is None
                    else float(bound_observation["canonical_position_px"])
                ),
                "qualified_gold_observation_ids": qualified_matches,
                "position_only_gold_observation_ids": [
                    identity
                    for identity in position_matches
                    if identity not in qualified_matches
                ],
                "nearest_observation_interval_distance_px": (
                    None if math.isinf(nearest_distance) else nearest_distance
                ),
                "diagnostic_class": diagnostic_class,
                "resolution": resolution,
            }
        )
    return tuple(results)


def cross_boundary_diagnostics(
    geometry: dict[str, Any],
    lane: dict[str, Any],
    *,
    placement_state: str,
    common_phase_placement_id: str | None = None,
) -> tuple[dict[str, Any], ...]:
    competition = lane["cross_competition"]
    best = competition.get("best")
    selected_placement = _selected_native_placement(lane, common_phase_placement_id=common_phase_placement_id)
    selected_cross = (
        None if selected_placement is None else selected_placement["cross_fit"]
    )
    long_extent, _ = _canonical_axis_extents(geometry)
    reference_trace = (
        (long_extent - 1.0) / 2.0
        if best is None
        else float(best["lane_reference_trace_px"])
    )
    bindings = tuple(lane["observations"]["registered_top_bottom_bindings"])
    results: list[dict[str, Any]] = []
    for line, role in zip(geometry["shared_edges"], ("top", "bottom"), strict=True):
        gold_position = line_axis_position(
            geometry,
            line,
            axis="cross",
            reference_trace_px=reference_trace,
        )
        role_bindings = [item for item in bindings if item["role"] == role]
        matching = [
            str(item["observation_id"])
            for item in role_bindings
            if _interval_contains(item["full_interval_px"], gold_position)
        ]
        direct = (
            None
            if best is None
            else next(
                (
                    item
                    for item in best["direct_bindings"]
                    if item["role"] == role
                ),
                None,
            )
        )
        bound_id = None if direct is None else str(direct["observation_id"])
        if bound_id in matching:
            diagnostic_class = "observed_and_bound"
        elif matching:
            diagnostic_class = "observed_but_unbound"
        elif bound_id is None:
            diagnostic_class = "template_or_support_inferred_without_gold_observation"
        else:
            diagnostic_class = "bound_elsewhere_without_gold_observation"
        selected = (
            None
            if selected_cross is None
            else float(selected_cross[f"{role}_canonical_px"])
        )
        results.append(
            {
                "axis": "cross",
                "ordinal": None,
                "slot_kind": None,
                "role": role,
                "gold_line_id": line["line_id"],
                "gold_review_basis": line["review_basis"],
                "gold_position_px": gold_position,
                "selected_position_px": selected,
                "selected_minus_gold_px": (
                    None if selected is None else selected - gold_position
                ),
                "bound_observation_id": bound_id,
                "qualified_gold_observation_ids": matching,
                "position_only_gold_observation_ids": [],
                "nearest_observation_interval_distance_px": (
                    None
                    if not role_bindings
                    else min(
                        _interval_distance(item["full_interval_px"], gold_position)
                        for item in role_bindings
                    )
                ),
                "diagnostic_class": diagnostic_class,
                "resolution": (
                    "resolved"
                    if competition["status"] == "resolved"
                    and placement_state == "supported"
                    else "competing_or_unresolved"
                ),
                "selected_boundary_use": (
                    None if selected_cross is None else selected_cross["boundary_use"]
                ),
            }
        )
    return tuple(results)


def enclosing_support_aperture_center_observation(
    geometry: dict[str, Any],
    lane: dict[str, Any],
) -> dict[str, Any] | None:
    """Measure the unique support pair of a resolved native phase.

    A later common output has no single native line, but does not invalidate
    the independently resolved native support measurement.  Calibration must
    never borrow a common member, its output-only size, or its center prior.
    """

    phase = lane["phase_competition"]
    competition = lane["cross_competition"]
    cross = competition.get("best")
    sequence = phase.get("best")
    if (
        phase["status"] != "resolved"
        or competition["status"] != "resolved"
        or competition.get("winner_basis") != "unique_enclosing_support"
        or competition.get("runner_up") is not None
        or cross is None
        or cross["boundary_use"] != "enclosing_support_pair"
        or sequence is None
    ):
        return None
    matches = tuple(
        placement
        for placement in lane["placement_competition"]["placements"]
        if placement.get("photo_frame_measurement_scope") is None
        and placement["cross_fit"] == cross
        and placement["sequence_fit"] == sequence
    )
    if not matches:
        return None
    if len(matches) != 1:
        raise ValueError("canonical enclosing calibration placement is not unique")
    support = cross["enclosing_support_pair"]
    if not isinstance(support, dict):
        raise ValueError("canonical enclosing calibration lost its support pair")
    shared = geometry["shared_edges"]
    if (
        len(shared) != 2
        or any(line["review_basis"] != "directly_visible" for line in shared)
    ):
        return None
    reference_trace = float(support["reference_trace_px"])
    gold_top = line_axis_position(
        geometry,
        shared[0],
        axis="cross",
        reference_trace_px=reference_trace,
    )
    gold_bottom = line_axis_position(
        geometry,
        shared[1],
        axis="cross",
        reference_trace_px=reference_trace,
    )
    canonical_height = (
        float(cross["bottom_canonical_px"])
        - float(cross["top_canonical_px"])
    )
    if gold_bottom <= gold_top or canonical_height <= 0.0:
        raise ValueError("gold aperture-center calibration geometry is invalid")
    support_midpoint = 0.5 * (
        float(support["top_canonical_px"])
        + float(support["bottom_canonical_px"])
    )
    gold_center = 0.5 * (gold_top + gold_bottom)
    return {
        "eligibility_revision": (
            ENCLOSING_SUPPORT_APERTURE_CALIBRATION_SPEC
            .eligibility_revision
        ),
        "reference_trace_px": reference_trace,
        "support_midpoint_px": support_midpoint,
        "gold_aperture_center_px": gold_center,
        "canonical_height_px": canonical_height,
        "center_offset_ratio": (
            (gold_center - support_midpoint) / canonical_height
        ),
    }


def _command(record: dict[str, Any], output: Path) -> list[str]:
    return [
        sys.executable,
        "-m",
        "tools.regression.development_run",
        str((PROJECT_ROOT / record["source_relative_path"]).resolve()),
        "--output",
        str(output),
        "--format",
        str(record["format_id"]),
        "--count",
        str(record["count"]),
    ]


def _frame_diagnostics_with_physical_identity(
    record: dict[str, Any],
    diagnostics: Sequence[dict[str, object]],
) -> list[dict[str, object]]:
    slots = {
        int(slot["ordinal"]): slot
        for slot in record["confirmed_geometry"]["slots"]
    }
    results: list[dict[str, object]] = []
    for diagnostic in diagnostics:
        ordinal = int(diagnostic["frame_index"])
        reference = slots[ordinal]["reference_geometry"]
        results.append(
            {
                **diagnostic,
                "physical_frame_id": (
                    f"{reference['start_boundary_id']}|"
                    f"{reference['end_boundary_id']}"
                ),
            }
        )
    return results


def _reference_frame_ordinals(record: dict[str, Any]) -> dict[str, int]:
    """Keep the reference slot even when there is no candidate to compare."""
    frames = _frame_diagnostics_with_physical_identity(record, record["confirmed_geometry"]["frames"])
    result = {frame["physical_frame_id"]: frame["frame_index"] for frame in frames}
    if len(result) != len(frames):
        raise ValueError("duplicate physical frame in count variant")
    return result


def _retained_placement_gold_labels(
    record: dict[str, Any], lane: dict[str, Any],
) -> list[dict[str, Any]]:
    cross_runner_id = lane.get("cross_runner_proposal_placement_id")
    conditional_id = lane.get("conditional_proposal_placement_id")

    def alternative_role(item: dict[str, Any]) -> str:
        placement_id = item["placement_id"]
        if placement_id == conditional_id:
            return "conditional"
        if placement_id == cross_runner_id:
            return "cross_runner"
        return "runner"

    proposals = (
        ("primary", lane["placement_proposal"]),
        *((alternative_role(item), item)
          for item in lane["alternative_placement_proposals"]),
    )
    portfolio = lane["independent_phase_review"]
    if portfolio is not None:
        if portfolio["scope"] != "review_only":
            raise ValueError("independent phase proposal must remain review-only")
        if any(review.get("cross_choice") not in {"best", "runner_up"} for review in portfolio["reviews"]):
            raise ValueError("independent phase proposal lost its selected Cross role")
        proposals += tuple(
            ("independent_cross_runner" if review["cross_choice"] == "runner_up" else review["kind"],
             review["proposal"])
            for review in portfolio["reviews"]
        )
    common = lane["common_h_output"]
    sized_review = lane["source_native_size_review"]
    from .gold_geometry import _compose_proposal
    from x5crop.detection.photo_geometry.direct_composition import inferred_cycle
    cycles = {}
    plans = {}
    from x5crop.detection.photo_geometry.template_common_output import CommonHOutput
    from x5crop.detection.photo_geometry.source_native_size_review import SourceNativeSizeReview
    from x5crop.detection.photo_geometry.fixed_window_center_review import FixedWindowCenterReview
    from x5crop.detection.photo_geometry.native_member_review import (
        NativeMemberReviewPortfolio, native_member_review_outputs,
    )
    from x5crop.detection.photo_geometry.template_output import common_direct_use_budget_assessment
    from .phase_output_validation import read_common_phase_selection
    phase_common = (None if lane.get("common_phase_selection") is None else
                    read_common_phase_selection(lane, read_proof=_read_common_proof))
    for role, common_record, proof_type in (
            ("source_size_review", sized_review, SourceNativeSizeReview),
            ("common_output", common, CommonHOutput),
            ("window_center_review", lane['fixed_window_center_review'], FixedWindowCenterReview)):
        if role == "common_output" and phase_common is not None:
            proposals += ((role, {
                "placement_id": phase_common.placement_id,
                "lane_id": phase_common.lane_id,
                "state": "generated",
                "failure": None,
                "output_footprints": typed_read_model(phase_common.output_footprints),
                "direct_use_budget_assessments": typed_read_model(phase_common.direct_use_budget_assessments),
                "acceptability_features": None,
            }),)
        if role == "common_output" and lane.get("native_member_review") is not None:
            if common is None:
                raise ValueError("native-member Review lost its complete Common parent")
            parent = _read_common_proof(common, CommonHOutput)
            native_members = _read_common_proof(lane["native_member_review"], NativeMemberReviewPortfolio)
            if native_members.parent_common_id != parent.placement_id:
                raise ValueError("native-member Review changed its complete Common parent")
            proposals += tuple(("native_member_review", {
                "placement_id": reference.placement_id,
                "lane_id": parent.lane_id,
                "state": "generated", "failure": None,
                "output_footprints": typed_read_model(native_member_review_outputs(parent, reference)),
                "direct_use_budget_assessments": typed_read_model(reference.direct_use_budget_assessments),
                "acceptability_features": None,
            }) for reference in native_members.reviews)
        if common_record is None:
            continue
        physical = _read_common_proof(common_record, proof_type)
        if isinstance(physical, CommonHOutput):
            cycles[physical.placement_id] = inferred_cycle(physical.sequence_fit)
        if isinstance(physical, FixedWindowCenterReview):
            plans[physical.placement_id] = physical.composition
        if role == "common_output" and phase_common is not None:
            role = "common_height_review"
        if role in {"source_size_review", "window_center_review"} and not physical.work.plan.retention_available:
            # A refused position retains its typed diagnostic and scan fees,
            # but has not allocated another retained output position.
            continue
        proposals += ((role, {
            "placement_id": physical.placement_id,
            "lane_id": physical.lane_id,
            "state": "generated" if physical.failure is None else "unavailable",
            "failure": typed_read_model(physical.failure),
            "output_footprints": common_record["output_footprints"],
            "direct_use_budget_assessments": typed_read_model(tuple(
                common_direct_use_budget_assessment(output) for output in physical.output_footprints)),
            # These output recipes have their own size/window proofs. The
            # unchanged parent's placement features cannot describe them.
            "acceptability_features": None,
        }),)
    labels = []
    for role, proposal in proposals:
        if proposal["placement_id"] is None:
            continue
        identity = proposal["placement_id"]
        if phase_common is not None and identity == phase_common.placement_id:
            plan = phase_common.composition
        elif identity in plans:
            plan = plans[identity]
        else:
            plan = _compose_proposal(proposal["output_footprints"], cycles.get(identity, 0.))
        outputs = proposal["output_footprints"] if plan is None else typed_read_model(plan.windows)
        diagnostic = placement_proposal_gold_diagnostics(record, {**proposal, "output_footprints": outputs})
        labels.append({
            "placement_id": proposal["placement_id"],
            "lane_id": proposal["lane_id"],
            "role": role,
            "generation_state": proposal["state"],
            "generation_failure": proposal["failure"],
            "output_footprints": outputs,
            "composition_supported": None if plan is None else plan.supported,
            "composition_inferred_cycle_px": None if plan is None else plan.inferred_cycle_px,
            "composition_member_ids": [] if plan is None else [
                [b.geometry_id for b in w.member_budgets] for w in plan.windows
            ],
            "direct_use_budget_assessments": proposal["direct_use_budget_assessments"],
            "budget_state": "failed" if plan is not None and not plan.supported else _runtime_budget_state(
                proposal["direct_use_budget_assessments"], expected_count=record["count"],
            ),
            "acceptability_features": proposal["acceptability_features"],
            "geometry_conformance": diagnostic["geometry_conformance"],
            "geometry_failure": diagnostic["geometry_failure"],
            "frame_diagnostics": _frame_diagnostics_with_physical_identity(
                record, diagnostic["frame_diagnostics"],
            ),
        })
    return labels


def _retained_budget_state(item, count):
    """Require both the original recipe and the complete delivered-window proof."""
    from x5crop.detection.photo_geometry.direct_composition import DirectPhotoWindow, SourceComposition, raster_target

    raw = _runtime_budget_state(item["direct_use_budget_assessments"], expected_count=count)
    cycle = item.get("composition_inferred_cycle_px")
    members = item.get("composition_member_ids")
    if item["generation_state"] == "unavailable":
        if (item.get("composition_supported") is not None or cycle is not None or members != []
                or raw != "not_evaluated" or item["output_footprints"]):
            raise ValueError("unavailable proposal cannot hold a composition proof")
        return raw
    if (type(item.get("composition_supported")) is not bool or type(cycle) not in (int, float)
            or not math.isfinite(cycle) or cycle < 0 or not item["output_footprints"]):
        raise ValueError("generated proposal lacks a composition proof")
    windows = tuple(_read_common_proof(row, DirectPhotoWindow) for row in item["output_footprints"])
    first = windows[0]
    plan = SourceComposition.from_windows(cycle, windows)
    target = raster_target(first)
    if (members != [[b.geometry_id for b in w.member_budgets] for w in windows]
            or any(w.terminal_pair is not None or w.raster_source_footprint is not None or w.measured_transport is not None
                   or w.field_source_footprint is not None or w.aperture_height is not None
                   or not w.member_budgets or w.geometry_id != w.coverage.geometry_id
                   or w.fixed_size != first.fixed_size or w.joint_spans_px != w.expected_dimensions(cycle, target)
                   or w.width_axis != first.width_axis or w.source_extent != first.source_extent
                   for w in windows)
            or plan.supported != item["composition_supported"]):
        raise ValueError("inconsistent retained composition proof")
    return raw if plan.supported else "failed"


def _retained_placement_summary(records: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """Count each task's retained set; unknown geometry is never a negative label."""

    states: Counter[str] = Counter()
    label_counts: Counter[str] = Counter()
    budget_matrix: dict[str, Counter[str]] = defaultdict(Counter)
    safe_ambiguity_tasks = []
    safe_budget_tasks = []
    safe_budget_by_role: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for record in records:
        if record["retained_placement_scope"] != RETAINED_PLACEMENT_SCOPE:
            raise ValueError("invalid retained placement scope")
        labels = record["retained_placement_gold_labels"]
        ids = [item["placement_id"] for item in labels]
        roles = [item["role"] for item in labels]
        common_count = roles.count("common_output")
        height_count = roles.count("common_height_review")
        sized_count = roles.count("source_size_review")
        member_count = roles.count("native_member_review")
        centered_count = roles.count("window_center_review")
        derived_count = common_count + height_count + sized_count + member_count + centered_count
        native_roles = roles[:len(roles)-derived_count]
        derived_roles = roles[len(roles)-derived_count:]
        independent_kinds = (
            "native_endpoint", "source_clipped_terminal", "intrinsic_refit", "projection_input",
            "independent_cross_runner",
        )
        independent_start = next(
            (index for index, role in enumerate(native_roles) if role in independent_kinds),
            len(native_roles),
        )
        canonical_roles = native_roles[:independent_start]
        independent_roles = native_roles[independent_start:]
        if (
            common_count > 1 or height_count > common_count or sized_count > 1 or centered_count > 1
            or derived_roles != (["source_size_review"] * sized_count
                + ["common_output"] * height_count + ["native_member_review"] * member_count
                + ["common_height_review" if height_count else "common_output"] * common_count
                + ["window_center_review"] * centered_count)
            or len(native_roles) > 4 + MAX_INDEPENDENT_PHASE_REVIEWS
            or len(labels) > MAX_RETAINED_SOURCE_PROPOSALS or len(set(ids)) != len(ids)
            or len(independent_roles) > MAX_INDEPENDENT_PHASE_REVIEWS
            or independent_roles != [
                kind for kind in independent_kinds
                for role in independent_roles if role == kind
            ]
            or any(independent_roles.count(kind) > limit for kind, limit in
                   zip(independent_kinds, (NATIVE_PHASE_RETENTION_CLASS_COUNT,
                       SOURCE_CLIPPED_CLASS_COUNT, NATIVE_PHASE_RETENTION_CLASS_COUNT,
                       MAX_PROJECTION_INPUT_PHASE_REVIEWS, 1), strict=True))
            or any(not isinstance(identity, str) or not identity for identity in ids)
            or canonical_roles
            not in ([], ["primary"], ["runner"], ["primary", "runner"],
                    ["conditional"], ["primary", "conditional"], ["runner", "conditional"],
                    ["primary", "runner", "conditional"],
                    ["runner", "cross_runner"], ["primary", "runner", "cross_runner"],
                    ["runner", "cross_runner", "conditional"],
                    ["primary", "runner", "cross_runner", "conditional"])
        ):
            raise ValueError("invalid retained placement identities")
        counts: Counter[str] = Counter()
        for item in labels:
            conformance = item["geometry_conformance"]
            if (
                conformance not in {"safe", "unsafe", "not_available"}
                or item["generation_state"] != (
                    "unavailable" if conformance == "not_available" else "generated"
                )
                or (item["generation_failure"] is not None) != (conformance == "not_available")
                or (item["geometry_failure"] is not None) != (conformance == "unsafe")
                or len(item["output_footprints"]) != (
                    0 if conformance == "not_available" else record["count"]
                )
                or item["budget_state"] != _retained_budget_state(item, record["count"])
            ):
                raise ValueError("invalid retained placement gold label")
            counts[conformance] += 1
            budget_matrix[conformance][item["budget_state"]] += 1
            if item["role"] in {"common_output", "common_height_review", "source_size_review", "native_member_review", "window_center_review"}:
                if item["acceptability_features"] is not None:
                    raise ValueError("derived output cannot borrow one native member's ranking features")
            else:
                validate_placement_feature_record(
                    item["acceptability_features"], placement_id=item["placement_id"], lane_id=item["lane_id"],
                    output_geometry_ids=[output["geometry_id"] for output in item["output_footprints"]],
                )
        state = (
            "no_retained_placement" if not labels
            else "multiple_safe" if counts["safe"] > 1
            else "one_safe" if counts["safe"] == 1
            else "unknown_with_unavailable" if counts["not_available"]
            else "all_retained_unsafe"
        )
        states[state] += 1
        label_counts.update(counts)
        if any(item["geometry_conformance"] == "safe" and item["budget_state"] == "passed"
               for item in labels):
            safe_budget_tasks.append(record)
            safe_budget_by_role[record["cohort_role"]].append(record)
        if (
            counts["safe"] and record["decision_status"] == "needs_review"
            and (
                record["placement_failure_gap"] == "phase_placement_ambiguous"
                and record["phase_failure_kind"] == "discrete_phase_ambiguous"
                or record["placement_failure_gap"] == "placement_unresolved"
                and record["cross_failure_kind"] == "non_equivalent_fits"
            )
        ):
            safe_ambiguity_tasks.append(record["sample_id"])
    return {
        "scope": RETAINED_PLACEMENT_SCOPE,
        "completed_task_count": len(records),
        "task_set_state_counts": dict(sorted(states.items())),
        "placement_label_counts": dict(sorted(label_counts.items())),
        "placement_budget_conformance_matrix": {
            state: dict(sorted(counts.items())) for state, counts in sorted(budget_matrix.items())
        },
        "at_least_one_safe_task_count": states["one_safe"] + states["multiple_safe"],
        "safe_and_budget_passed": {
            "task_count": len(safe_budget_tasks),
            "task_ids": sorted(record["sample_id"] for record in safe_budget_tasks),
            "source_count": len({record["source_sha256"] for record in safe_budget_tasks}),
            "by_cohort_role": {
                role: {
                    "task_count": len(members),
                    "source_count": len({record["source_sha256"] for record in members}),
                    "decision_status_counts": dict(sorted(Counter(
                        record["decision_status"] for record in members).items())),
                    "needs_review_task_ids": sorted(record["sample_id"] for record in members
                                                    if record["decision_status"] == "needs_review"),
                }
                for role, members in sorted(safe_budget_by_role.items())
            },
        },
        "safe_with_placement_ambiguity_task_ids": sorted(safe_ambiguity_tasks),
    }


def _challenge_capability_outcome(
    *,
    cohort_role: str,
    decision_status: str,
    release_detection_gate_passed: bool,
    candidate_geometry_conformance: str,
) -> str | None:
    if cohort_role != "challenge":
        return None
    if decision_status == "approved_auto":
        return (
            "safe_approved_auto"
            if release_detection_gate_passed
            else "unsafe_approved_auto"
        )
    return {
        "safe": "needs_review_with_safe_candidate",
        "unsafe": "needs_review_with_unsafe_candidate",
        "not_available": "needs_review_without_candidate",
    }[candidate_geometry_conformance]


def _runtime_pipeline_outcome(
    *,
    proposal_generation_state: str,
    source_placement_state: str,
    decision_status: str,
) -> str:
    """Locate the first runtime stage that withheld formal output."""

    if proposal_generation_state != "generated":
        return "proposal_unavailable"
    if source_placement_state != "supported":
        return "proposal_generated_eligibility_withheld"
    if decision_status == "needs_review":
        return "eligible_candidate_needs_review"
    if decision_status == "approved_auto":
        return "approved_auto"
    raise ValueError("runtime pipeline outcome has an invalid decision status")


def _runtime_budget_state(
    assessments: Sequence[dict[str, Any]], *, expected_count: int,
) -> str:
    """Read the Runtime risk receipt; do not infer it from gold or auto/review."""

    if not assessments:
        return "not_evaluated"
    if any(item["state"] not in {"supported", "contradicted"} for item in assessments):
        raise ValueError("Runtime budget receipt has an invalid assessment state")
    if len(assessments) != expected_count:
        return "incomplete"
    return (
        "failed"
        if any(item["state"] == "contradicted" for item in assessments)
        else "passed"
    )


def _runtime_budget_gate_state(check: dict[str, Any]) -> str:
    """Keep Gate evaluation separate from the numerical risk assessment."""

    if not check["evaluated"]:
        return "not_evaluated"
    if check["blocks"]:
        return "blocked"
    if check["state"] == "supported":
        return "passed"
    raise ValueError("Runtime budget Gate receipt has an invalid state")


@source_identity_scope()
def run_gold_analysis_task(record: dict[str, Any], *, report_directory: Path | None = None) -> dict[str, Any]:
    """Replay the source TIFF with fresh physical identity counters on each worker task."""
    physical_prior = _physical_prior_diagnostic(record)
    source = (PROJECT_ROOT / record["source_relative_path"]).resolve()
    before = source.stat()
    started = time.perf_counter()
    with TemporaryDirectory(
        prefix=f"x5crop-gold-analysis-{record['sample_id']}-"
    ) as temporary:
        output = Path(temporary) / "x5_crop_output"
        completed = subprocess.run(
            _command(record, output),
            cwd=PROJECT_ROOT,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            check=False,
            timeout=SOURCE_TIMEOUT_SECONDS,
        )
        duration = time.perf_counter() - started
        if completed.returncode != 0:
            raise ValueError(
                f"production development run failed: {completed.stdout[-4000:]}"
            )
        report_path = output / "x5_crop_report.jsonl"
        with report_path.open(encoding="utf-8") as stream:
            reports = tuple(json.loads(line) for line in stream if not line.isspace())
        if len(reports) != 1:
            raise ValueError("gold analysis requires one terminal report")
        report = reports[0]
        try:
            validate_current_report_record(report)
            divider_lanes = tuple(lane for lane in report["photo_geometry"]["lanes"]
                                  if lane.get("native_divider_ordinals") is not None)
            guarded_lanes = tuple(lane for lane in report["photo_geometry"]["lanes"]
                                  if (guarded := lane.get("guarded_raster_ordinals")) is not None
                                  and (guarded["original_scene_rays"] or guarded["aperture_rim_height"] is not None
                                       or guarded["terminal_rim_height"] is not None
                                       or any(d["certified_interior_hex"] is not None for d in guarded["divider_reads"])))
            if divider_lanes or guarded_lanes:
                from .guarded_raster_ordinal_validation import validate_guarded_source_pixels
                from .native_divider_ordinal_validation import validate_divider_ordinals_source_pixels
                from .report_validation import _validate_production_exterior_measurements, validate_report_source_extent

                extent = validate_report_source_extent(report)
                plans = _validate_production_exterior_measurements(report, extent)
                for lane in divider_lanes:
                    validate_divider_ordinals_source_pixels(
                        source, lane, report["measurement"], plans[lane["lane_id"]], read_proof=_read_common_proof)
                for lane in guarded_lanes:
                    validate_guarded_source_pixels(
                        source, lane, report["measurement"], extent, plans[lane["lane_id"]], read_proof=_read_common_proof)
            for lane in report["photo_geometry"]["lanes"]:
                from .scoped_photo_texture_validation import validate_scoped_source_pixels

                validate_scoped_source_pixels(source, lane, read_proof=_read_common_proof)
                if lane.get("raster_exterior") is not None:
                    from x5crop.detection.photo_geometry.native_raster_exterior import RasterExteriorRead, read_raster_exterior

                    proof = _read_common_proof(lane["raster_exterior"], RasterExteriorRead)
                    reserve = RasterExteriorRead(proof.plan, proof.available_visits, proof.live_bytes, proof.maximum_bytes)
                    if read_raster_exterior(read_tiff(source)[0], reserve) != proof:
                        raise ValueError("raster exterior changed its original RGB16 perimeter or signed profiles")
                if lane.get("optical_stock_topology") is not None:
                    from .native_optical_compartment_validation import validate_optical_topology_source_pixels

                    validate_optical_topology_source_pixels(source, lane, read_proof=_read_common_proof)
                if "native_terminal_stock_faces" in lane:
                    from .native_terminal_stock_faces_validation import validate_terminal_stock_source_pixels

                    validate_terminal_stock_source_pixels(source, lane, read_proof=_read_common_proof)
                if "native_single_aperture" in lane:
                    from .native_single_aperture_validation import validate_single_aperture_source_pixels

                    validate_single_aperture_source_pixels(source, lane, read_proof=_read_common_proof)
        except Exception:
            if report_directory is not None:
                with (
                    report_path.open("rb") as stream,
                    (report_directory / f"{record['sample_id']}.invalid.jsonl").open("xb") as retained,
                ):
                    copyfileobj(stream, retained)
            raise
        after = source.stat()
        identity = report["runtime_identity"]["source"]
        if (
            before.st_size != after.st_size
            or before.st_mtime_ns != after.st_mtime_ns
            or identity["input_ordinal"] != 1
            or identity["name"] != source.name
            or identity["size"] != before.st_size
            or identity["mtime_ns"] != before.st_mtime_ns
        ):
            raise ValueError("source stat identity changed across gold analysis")
        if report_directory is not None:
            # Preserve the exact validated production report, never a second
            # detector result or an alternate analysis-only measurement path.
            with (
                report_path.open("rb") as stream,
                (report_directory / f"{record['sample_id']}.jsonl").open("xb") as retained,
            ):
                copyfileobj(stream, retained)

        release_detection_gate_failure = None
        try:
            status = validate_release_gold_task_result(record, report)
        except ValueError as error:
            status = str(report["decision"]["status"])
            release_detection_gate_failure = str(error)
        proposal_geometry_failure = None
        try:
            proposal_available = validate_proposal_coverage(record, report)
        except ValueError as error:
            proposal_available = True
            proposal_geometry_failure = str(error)
        proposal_geometry_conformance = (
            "unsafe"
            if proposal_geometry_failure is not None
            else "safe"
            if proposal_available
            else "not_available"
        )
        candidate_geometry_failure = None
        try:
            candidate_available = validate_selected_candidate_coverage(
                record,
                report,
            )
        except ValueError as error:
            candidate_available = True
            candidate_geometry_failure = str(error)
        candidate_geometry_conformance = (
            "unsafe"
            if candidate_geometry_failure is not None
            else "safe"
            if candidate_available
            else "not_available"
        )
        development_lanes = report["development"]["lanes"]
        production_lanes = report["photo_geometry"]["lanes"]
        if len(development_lanes) != 1 or len(production_lanes) != 1:
            raise ValueError("current gold analysis requires one physical lane")
        native_connections = native_endpoint_connection_diagnostic(source,
            source_lane=report["development"]["measurement"]["source_lanes"][0],
            sequence_edges=development_lanes[0]["observations"]["sequence_edges"],
            side_lines=development_lanes[0]["base_cross_registration"]["observations"],
            original_measurements=report["development"]["measurement"]["queries"],
            existing_pixel_work=(development_lanes[0]["measurement_work"]["pixel_query_count"]
                                 + development_lanes[0]["work"]["peak_source_value_visit_bound"]))
        if source.stat().st_size != before.st_size or source.stat().st_mtime_ns != before.st_mtime_ns:
            raise ValueError("source stat identity changed across gold and endpoint analysis")
        placement_state = report["photo_geometry"]["source_placement_selection"][
            "state"
        ]
        phase_selection = production_lanes[0]["common_phase_selection"]
        common_phase_placement_id = None if phase_selection is None else phase_selection["placement_id"]
        boundaries = (
            *sequence_boundary_diagnostics(
                record["confirmed_geometry"],
                development_lanes[0],
                placement_state=placement_state,
                common_phase_placement_id=common_phase_placement_id,
            ),
            *cross_boundary_diagnostics(
                record["confirmed_geometry"],
                development_lanes[0],
                placement_state=placement_state,
                common_phase_placement_id=common_phase_placement_id,
            ),
        )
        frame_diagnostics = _frame_diagnostics_with_physical_identity(
            record,
            gold_frame_diagnostics(record, report),
        )
        proposal_frame_diagnostics = _frame_diagnostics_with_physical_identity(
            record,
            gold_proposal_frame_diagnostics(record, report),
        )
        phase_competition = development_lanes[0]["phase_competition"]
        phase_best = phase_competition["best"]
        global_lattice = phase_competition["global_lattice_authority"]
        source_width = development_lanes[0]["source_frame_width_authority"]
        frame_width_inference = (
            None if phase_best is None else phase_best["frame_width_inference"]
        )
        nominal_evidence = phase_competition[
            "calibrated_nominal_grid_evidence"
        ]
        nominal_authority = production_lanes[0][
            "calibrated_nominal_grid_authority"
        ]
        cross_longitudinal_authority = production_lanes[0][
            "cross_longitudinal_projection_authority"
        ]
        enclosing_support_aperture_authority = production_lanes[0][
            "enclosing_support_aperture_authority"
        ]
        enclosing_support_aperture_center = (
            enclosing_support_aperture_center_observation(
                record["confirmed_geometry"],
                development_lanes[0],
            )
        )
        phase_receipt = phase_competition["receipt"]
        enclosing_resolution = development_lanes[0]["search"][
            "coarse_strip_support"
        ]["enclosing_resolution"]
    release_detection_gate_passed = release_detection_gate_failure is None
    unsafe_approved_auto = (
        status == "approved_auto" and not release_detection_gate_passed
    )
    proposal_generation_state = report["photo_geometry"][
        "source_placement_proposal"
    ]["state"]
    return {
        "record_schema": ANALYSIS_RECORD_SCHEMA,
        "reference_frame_ordinals": _reference_frame_ordinals(record),
        "sample_id": record["sample_id"],
        "source_sha256": record["source_sha256"],
        "format_id": record["format_id"],
        "count": record["count"],
        "cohort_role": record["cohort_role"],
        "optimization_stage": optimization_stage_index(record),
        "decision_status": status,
        "final_review_reasons": list(report["decision"]["final_review_reasons"]),
        "release_detection_gate_passed": release_detection_gate_passed,
        "release_detection_gate_failure": release_detection_gate_failure,
        "proposal_generation_state": proposal_generation_state,
        "proposal_generation_failure_gap": (
            None
            if report["photo_geometry"]["source_placement_proposal"][
                "failure"
            ]
            is None
            else report["photo_geometry"]["source_placement_proposal"][
                "failure"
            ]["gap"]
        ),
        "proposal_geometry_conformance": proposal_geometry_conformance,
        "proposal_geometry_failure": proposal_geometry_failure,
        "candidate_geometry_conformance": candidate_geometry_conformance,
        "candidate_geometry_failure": candidate_geometry_failure,
        "retained_placement_scope": RETAINED_PLACEMENT_SCOPE,
        "retained_placement_gold_labels": _retained_placement_gold_labels(
            record, production_lanes[0],
        ),
        "runtime_budget_state": _runtime_budget_state(
            [item for lane in production_lanes for item in lane["direct_use_budget_assessments"]],
            expected_count=record["count"],
        ),
        "runtime_budget_assessments": [
            item for lane in production_lanes for item in lane["direct_use_budget_assessments"]
        ],
        "runtime_budget_gate": next(
            check for check in report["candidate_gate"]["checks"]
            if check["code"] == "direct_use_budget"
        ),
        "runtime_ratio_height_authorities": [
            {
                "lane_id": lane["lane_id"],
                **{
                    key: lane["aperture_aspect_ratio_authority"][key]
                    for key in (
                        "state", "failure_kind", "blocks_cross_resolution",
                        "consumed_for_cross_inference",
                    )
                },
            }
            for lane in production_lanes
        ],
        "unsafe_approved_auto": unsafe_approved_auto,
        "nominal_auto_goal_passed": (
            record["cohort_role"] == "nominal"
            and status == "approved_auto"
            and release_detection_gate_passed
        ),
        "challenge_capability_outcome": _challenge_capability_outcome(
            cohort_role=str(record["cohort_role"]),
            decision_status=status,
            release_detection_gate_passed=release_detection_gate_passed,
            candidate_geometry_conformance=candidate_geometry_conformance,
        ),
        "runtime_pipeline_outcome": _runtime_pipeline_outcome(
            proposal_generation_state=proposal_generation_state,
            source_placement_state=placement_state,
            decision_status=status,
        ),
        "source_placement_state": placement_state,
        "phase_status": production_lanes[0]["phase_status"],
        "phase_failure_kind": development_lanes[0]["phase_competition"].get(
            "failure_kind"
        ),
        "complete_phase_output_diagnostic": _complete_phase_output_diagnostic(development_lanes[0]),
        "current_phase_scope_gold_diagnostic": _current_phase_scope_gold_diagnostic(
            record, development_lanes[0]),
        "native_boundary_association_diagnostic": native_boundary_association_diagnostic(
            record["confirmed_geometry"], development_lanes[0],
            native_compartments=production_lanes[0]["native_aperture_compartments"],
            native_optical_ordinals=production_lanes[0]["native_optical_ordinals"],
            native_single_aperture=production_lanes[0].get("native_single_aperture")),
        "native_endpoint_connection_diagnostic": native_connections,
        "global_lattice_authority_state": (
            None if global_lattice is None else global_lattice["state"]
        ),
        "global_lattice_authority_basis": (
            None if global_lattice is None else global_lattice["basis"]
        ),
        "source_frame_width_authority_state": source_width["state"],
        "source_frame_width_authority_placement_scope": source_width[
            "placement_scope"
        ],
        "source_frame_width_authority_basis": source_width["basis"],
        "source_frame_width_authority_failure_kind": source_width[
            "failure_kind"
        ],
        "frame_width_inference_state": (
            None
            if frame_width_inference is None
            else frame_width_inference["state"]
        ),
        "frame_width_inference_authority_basis": (
            None
            if frame_width_inference is None
            else frame_width_inference["authority_basis"]
        ),
        "frame_width_inference_failure_kind": (
            None
            if frame_width_inference is None
            else frame_width_inference["failure_kind"]
        ),
        "coarse_enclosing_resolution_state": enclosing_resolution["state"],
        "coarse_enclosing_resolution_failure_kind": enclosing_resolution[
            "failure_kind"
        ],
        "coarse_enclosing_candidate_measurement_bases": [
            candidate["measurement_basis"]
            for candidate in enclosing_resolution["candidates"]
        ],
        "coarse_enclosing_selected_measurement_basis": (
            None
            if enclosing_resolution["selected_candidate"] is None
            else enclosing_resolution["selected_candidate"][
                "measurement_basis"
            ]
        ),
        "lattice_parameter_fit_basis": (
            None
            if phase_best is None
            else phase_best["lattice_parameter_fit_basis"]
        ),
        "calibrated_nominal_grid_evidence_state": (
            None if nominal_evidence is None else nominal_evidence["state"]
        ),
        "calibrated_nominal_grid_evidence_failure_kind": (
            None
            if nominal_evidence is None
            else nominal_evidence["failure_kind"]
        ),
        "calibrated_nominal_grid_authority_state": nominal_authority["state"],
        "calibrated_nominal_grid_authority_failure_kind": nominal_authority[
            "failure_kind"
        ],
        "enclosing_support_aperture_authority_state": (
            enclosing_support_aperture_authority["state"]
        ),
        "enclosing_support_aperture_authority_failure_kind": (
            enclosing_support_aperture_authority["failure_kind"]
        ),
        "enclosing_support_aperture_center_observation": (
            enclosing_support_aperture_center
        ),
        "candidate_nominal_grid_solve_count": phase_receipt[
            "candidate_nominal_grid_solve_count"
        ],
        "candidate_nominal_grid_solve_success_count": phase_receipt[
            "candidate_nominal_grid_solve_success_count"
        ],
        "selected_direct_role_projection_evaluation_count": phase_receipt[
            "selected_direct_role_projection_evaluation_count"
        ],
        "selected_direct_role_projection_binding_count": phase_receipt[
            "selected_direct_role_projection_binding_count"
        ],
        "selected_nominal_grid_solve_count": phase_receipt[
            "selected_nominal_grid_solve_count"
        ],
        "selected_nominal_grid_solve_success_count": phase_receipt[
            "selected_nominal_grid_solve_success_count"
        ],
        "cross_status": production_lanes[0]["cross_status"],
        "cross_failure_kind": development_lanes[0][
            "cross_competition"
        ].get("failure_kind"),
        "cross_failure_reason": development_lanes[0][
            "cross_competition"
        ].get("reason"),
        "cross_longitudinal_projection_authority_state": (
            None
            if cross_longitudinal_authority is None
            else cross_longitudinal_authority["state"]
        ),
        "cross_longitudinal_projection_authority_basis": (
            None
            if cross_longitudinal_authority is None
            else cross_longitudinal_authority["basis"]
        ),
        "cross_longitudinal_projection_failure_kind": (
            None
            if cross_longitudinal_authority is None
            else cross_longitudinal_authority["failure_kind"]
        ),
        "placement_failure_gap": (
            None
            if development_lanes[0]["placement_competition"]["failure"]
            is None
            else development_lanes[0]["placement_competition"]["failure"][
                "gap"
            ]
        ),
        "selected_cross_boundary_use": production_lanes[0][
            "selected_cross_boundary_use"
        ],
        "duration_seconds": duration,
        "boundary_diagnostics": list(boundaries),
        "frame_proposal_geometry_diagnostics": list(
            proposal_frame_diagnostics
        ),
        "frame_candidate_geometry_diagnostics": list(frame_diagnostics),
        "photo_composition": photo_composition(record, report),
        "physical_prior_diagnostic": physical_prior,
    }


def _counter(records: Iterable[dict[str, Any]], key: str) -> dict[str, int]:
    return dict(sorted(Counter(str(record[key]) for record in records).items()))


def _distribution(values: Iterable[float]) -> dict[str, float | int | None]:
    samples = tuple(float(value) for value in values)
    if not samples:
        return {
            "count": 0,
            "minimum": None,
            "p50": None,
            "p90": None,
            "p95": None,
            "maximum": None,
        }
    return {
        "count": len(samples),
        "minimum": min(samples),
        "p50": float(np.percentile(samples, 50)),
        "p90": float(np.percentile(samples, 90)),
        "p95": float(np.percentile(samples, 95)),
        "maximum": max(samples),
    }


def _source_variation_summary(
    diagnostics: Sequence[dict[str, Any]],
    measurement_key: str,
) -> dict[str, Any]:
    """Separate per-source aperture variation from between-source variation."""

    source_values = tuple(
        tuple(float(value) for value in diagnostic[measurement_key])
        for diagnostic in diagnostics
        if diagnostic[measurement_key]
    )
    centers = tuple(statistics.median(values) for values in source_values)
    within_source = tuple(values for values in source_values if len(values) >= 2)
    relative_ranges = tuple(
        (max(values) - min(values)) / statistics.median(values)
        for values in within_source
    )
    relative_residuals = tuple(
        (value - center) / center
        for values in within_source
        for center in (statistics.median(values),)
        for value in values
    )
    pooled_within_rms = (
        None
        if not relative_residuals
        else math.sqrt(
            sum(value * value for value in relative_residuals)
            / len(relative_residuals)
        )
    )
    between_relative_std = (
        None
        if len(centers) < 2
        else statistics.pstdev(centers) / statistics.median(centers)
    )
    return {
        "measurement_count": sum(len(values) for values in source_values),
        "source_count": len(source_values),
        "multi_measurement_source_count": len(within_source),
        "measurement_distribution": _distribution(
            value for values in source_values for value in values
        ),
        "source_center_distribution": _distribution(centers),
        "within_source_relative_range": _distribution(relative_ranges),
        "pooled_within_source_relative_rms": pooled_within_rms,
        "between_source_relative_std": between_relative_std,
        "between_to_within_ratio": (
            None
            if between_relative_std is None
            or pooled_within_rms is None
            or pooled_within_rms <= 0.0
            else between_relative_std / pooled_within_rms
        ),
    }


def _unique_source_physical_diagnostics(
    records: Sequence[dict[str, Any]],
) -> tuple[dict[str, Any], ...]:
    selected: dict[str, dict[str, Any]] = {}
    for record in records:
        diagnostic = record["physical_prior_diagnostic"]
        if diagnostic.get("analysis_error") is not None:
            continue
        source_sha = str(record["source_sha256"])
        current = selected.get(source_sha)
        if current is None or (
            int(diagnostic["count"]),
            str(record["sample_id"]),
        ) > (
            int(current["count"]),
            str(current["sample_id"]),
        ):
            selected[source_sha] = {
                **diagnostic,
                "sample_id": str(record["sample_id"]),
                "cohort_role": str(record["cohort_role"]),
            }
    return tuple(
        selected[source_sha] for source_sha in sorted(selected)
    )


def _unique_nominal_pitch_diagnostics(
    records: Sequence[dict[str, Any]],
) -> tuple[dict[str, Any], ...]:
    """Select one nominal task per source for pitch calibration only."""

    selected: dict[str, dict[str, Any]] = {}
    for record in records:
        if record["cohort_role"] != "nominal":
            continue
        diagnostic = record["physical_prior_diagnostic"]
        if diagnostic.get("analysis_error") is not None:
            continue
        source_sha = str(record["source_sha256"])
        current = selected.get(source_sha)
        if current is None or (
            int(diagnostic["count"]),
            str(record["sample_id"]),
        ) > (
            int(current["count"]),
            str(current["sample_id"]),
        ):
            selected[source_sha] = {
                **diagnostic,
                "sample_id": str(record["sample_id"]),
                "cohort_role": "nominal",
            }
    return tuple(selected[source_sha] for source_sha in sorted(selected))


def _round_outward(value: float, quantum: float) -> float:
    if not math.isfinite(value) or not math.isfinite(quantum) or quantum <= 0.0:
        raise ValueError("calibration rounding requires a finite value and quantum")
    return math.ceil((value - 1.0e-12) / quantum) * quantum


def _round_outward_lower(value: float, quantum: float) -> float:
    if not math.isfinite(value) or not math.isfinite(quantum) or quantum <= 0.0:
        raise ValueError("calibration rounding requires a finite value and quantum")
    return math.floor((value + 1.0e-12) / quantum) * quantum


def _nominal_pitch_calibration(
    format_id: str,
    diagnostics: Sequence[dict[str, Any]],
    *,
    cohort_sha256: str | None,
) -> dict[str, Any]:
    """Reproduce one format's source-level calibrated nominal pitch."""

    physical = format_spec(format_id)
    configured = physical.nominal_pitch_calibration
    minimum_measurements = (
        2 if configured is None else configured.minimum_measurements_per_source
    )
    sources = []
    for diagnostic in diagnostics:
        measurements = tuple(
            float(value)
            for value in diagnostic["holder_normalized_pitch_estimates_mm"]
        )
        if (
            diagnostic["cohort_role"] != "nominal"
            or len(measurements) < minimum_measurements
        ):
            continue
        sources.append(
            {
                "sample_id": str(diagnostic["sample_id"]),
                "measurement_count": len(measurements),
                "source_center_mm": statistics.median(measurements),
            }
        )
    raw_minimum = (
        None
        if not sources
        else min(float(item["source_center_mm"]) for item in sources)
    )
    raw_maximum = (
        None
        if not sources
        else max(float(item["source_center_mm"]) for item in sources)
    )
    rounding = 0.05 if configured is None else configured.outward_rounding_mm
    expected_minimum = (
        None
        if raw_minimum is None
        else _round_outward_lower(raw_minimum, rounding)
    )
    expected_maximum = (
        None if raw_maximum is None else _round_outward(raw_maximum, rounding)
    )
    measurement_count = sum(int(item["measurement_count"]) for item in sources)
    matches = (
        configured is not None
        and cohort_sha256 == configured.development_gold_cohort_sha256
        and len(sources) == configured.development_source_count
        and measurement_count == configured.development_measurement_count
        and math.isclose(
            float(expected_minimum),
            configured.minimum_pitch_mm,
        )
        and math.isclose(
            float(expected_maximum),
            configured.maximum_pitch_mm,
        )
    )
    return {
        "method": (
            "nominal development source; directly visible START/END around a "
            "separator adjacency; per-source median; source-center hull; "
            "outward quantization"
        ),
        "minimum_measurements_per_source": minimum_measurements,
        "outward_rounding_mm": rounding,
        "eligible_source_count": len(sources),
        "eligible_measurement_count": measurement_count,
        "source_center_distribution_mm": _distribution(
            float(item["source_center_mm"]) for item in sources
        ),
        "derived_raw_interval_mm": {
            "minimum": raw_minimum,
            "maximum": raw_maximum,
        },
        "derived_outward_interval_mm": {
            "minimum": expected_minimum,
            "maximum": expected_maximum,
        },
        "registered_calibration_id": (
            None if configured is None else configured.calibration_id
        ),
        "registered_cohort_sha256": (
            None
            if configured is None
            else configured.development_gold_cohort_sha256
        ),
        "actual_cohort_sha256": cohort_sha256,
        "registered_interval_mm": (
            None
            if configured is None
            else {
                "minimum": configured.minimum_pitch_mm,
                "maximum": configured.maximum_pitch_mm,
            }
        ),
        "registered_source_count": (
            None if configured is None else configured.development_source_count
        ),
        "registered_measurement_count": (
            None
            if configured is None
            else configured.development_measurement_count
        ),
        "configured_matches_calibration": matches,
    }


def _fit_mixed_axis_guard(
    points: Sequence[tuple[float, float]],
) -> tuple[float, float, float]:
    """Fit max(absolute floor, relative * nominal) to grouped q95 facts."""

    ordered = tuple(sorted(points))
    if len(ordered) < 2 or len({item[0] for item in ordered}) != len(ordered):
        raise ValueError("mixed axis guard needs two unique nominal extents")
    candidates: list[tuple[float, int, float, float]] = []
    for split in range(1, len(ordered)):
        absolute_floor = max(value for _nominal, value in ordered[:split])
        relative_ratio = max(
            value / nominal for nominal, value in ordered[split:]
        )
        total_guard = sum(
            max(absolute_floor, relative_ratio * nominal)
            for nominal, _value in ordered
        )
        candidates.append(
            (total_guard, split, absolute_floor, relative_ratio)
        )
    _score, _split, absolute_floor, relative_ratio = min(candidates)
    return absolute_floor, relative_ratio, _score


def _axis_guard_calibration(
    diagnostics: Sequence[dict[str, Any]],
    *,
    axis: str,
) -> dict[str, Any]:
    if axis not in {"width", "height"}:
        raise ValueError("aperture guard axis is invalid")
    measurement_key = (
        "holder_normalized_frame_width_estimates_mm"
        if axis == "width"
        else "holder_normalized_frame_height_estimates_mm"
    )
    nominal_attr = "frame_width_mm" if axis == "width" else "frame_height_mm"
    by_nominal: dict[float, list[dict[str, Any]]] = defaultdict(list)
    for diagnostic in diagnostics:
        values = tuple(float(value) for value in diagnostic[measurement_key])
        if not values:
            continue
        center = statistics.median(values)
        nominal = float(
            getattr(format_spec(str(diagnostic["format_id"])).frame, nominal_attr)
        )
        by_nominal[nominal].append(
            {
                "sample_id": str(diagnostic["sample_id"]),
                "frame_count": len(values),
                "source_center_mm": center,
                "absolute_deviation_from_nominal_mm": abs(center - nominal),
            }
        )
    quantile = APERTURE_COMPATIBILITY_SPEC.source_center_deviation_quantile
    groups = []
    for nominal, sources in sorted(by_nominal.items()):
        deviations = tuple(
            float(source["absolute_deviation_from_nominal_mm"])
            for source in sources
        )
        groups.append(
            {
                "nominal_axis_mm": nominal,
                "source_count": len(sources),
                "frame_count": sum(int(source["frame_count"]) for source in sources),
                "source_center_deviation_from_nominal_mm": _distribution(
                    deviations
                ),
                "q95_source_center_deviation_mm": float(
                    np.percentile(deviations, quantile * 100.0)
                ),
            }
        )
    configured = (
        APERTURE_COMPATIBILITY_SPEC.width
        if axis == "width"
        else APERTURE_COMPATIBILITY_SPEC.height
    )
    fit_points = tuple(
        (
            float(group["nominal_axis_mm"]),
            float(group["q95_source_center_deviation_mm"]),
        )
        for group in groups
    )
    fit = None if len(fit_points) < 2 else _fit_mixed_axis_guard(fit_points)
    raw_floor = None if fit is None else fit[0]
    raw_ratio = None if fit is None else fit[1]
    fit_score = None if fit is None else fit[2]
    expected_floor = (
        None
        if raw_floor is None
        else _round_outward(
            raw_floor,
            APERTURE_COMPATIBILITY_SPEC.absolute_rounding_mm,
        )
    )
    expected_ratio = (
        None
        if raw_ratio is None
        else _round_outward(
            raw_ratio,
            APERTURE_COMPATIBILITY_SPEC.relative_rounding_ratio,
        )
    )
    outliers = []
    for nominal, sources in sorted(by_nominal.items()):
        guard = configured.guard_mm(nominal)
        outliers.extend(
            {
                "sample_id": str(source["sample_id"]),
                "nominal_axis_mm": nominal,
                "source_center_mm": float(source["source_center_mm"]),
                "absolute_deviation_from_nominal_mm": float(
                    source["absolute_deviation_from_nominal_mm"]
                ),
                "configured_guard_mm": guard,
            }
            for source in sources
            if float(source["absolute_deviation_from_nominal_mm"]) > guard
        )
    return {
        "source_count": sum(len(values) for values in by_nominal.values()),
        "frame_count": sum(
            int(source["frame_count"])
            for values in by_nominal.values()
            for source in values
        ),
        "nominal_groups": groups,
        "raw_mixed_fit": {
            "absolute_floor_mm": raw_floor,
            "relative_ratio": raw_ratio,
            "total_guard_mm_across_nominal_groups": fit_score,
        },
        "outward_quantized_fit": {
            "absolute_floor_mm": expected_floor,
            "relative_ratio": expected_ratio,
        },
        "configured_guard": {
            "absolute_floor_mm": configured.absolute_floor_mm,
            "relative_ratio": configured.relative_ratio,
        },
        "configured_matches_calibration": (
            expected_floor is not None
            and expected_ratio is not None
            and math.isclose(configured.absolute_floor_mm, expected_floor)
            and math.isclose(configured.relative_ratio, expected_ratio)
        ),
        "source_center_deviation_outlier_count": len(outliers),
        "source_center_deviation_outliers": sorted(
            outliers,
            key=lambda item: (str(item["sample_id"]), float(item["nominal_axis_mm"])),
        ),
    }


def _aperture_compatibility_calibration(
    diagnostics: Sequence[dict[str, Any]],
) -> dict[str, Any]:
    width = _axis_guard_calibration(diagnostics, axis="width")
    height = _axis_guard_calibration(diagnostics, axis="height")
    return {
        "calibration_id": APERTURE_COMPATIBILITY_SPEC.calibration_id,
        "method": (
            "per-source eligible direct Frame median; absolute deviation from "
            "format nominal; q95 by nominal extent; minimum-total mixed guard; "
            "outward quantization"
        ),
        "eligibility": (
            "slot_kind=image; START/END/shared edges directly_visible; at least "
            "one complete eligible Frame per source"
        ),
        "source_center_deviation_quantile": (
            APERTURE_COMPATIBILITY_SPEC.source_center_deviation_quantile
        ),
        "absolute_rounding_mm": APERTURE_COMPATIBILITY_SPEC.absolute_rounding_mm,
        "relative_rounding_ratio": (
            APERTURE_COMPATIBILITY_SPEC.relative_rounding_ratio
        ),
        "width": width,
        "height": height,
        "configured_source_count": (
            APERTURE_COMPATIBILITY_SPEC.development_source_count
        ),
        "configured_frame_count": (
            APERTURE_COMPATIBILITY_SPEC.development_frame_count
        ),
        "configured_counts_match": (
            width["source_count"]
            == height["source_count"]
            == APERTURE_COMPATIBILITY_SPEC.development_source_count
            and width["frame_count"]
            == height["frame_count"]
            == APERTURE_COMPATIBILITY_SPEC.development_frame_count
        ),
        "configured_matches_calibration": (
            bool(width["configured_matches_calibration"])
            and bool(height["configured_matches_calibration"])
        ),
    }


def _physical_format_summary(
    format_id: str,
    diagnostics: Sequence[dict[str, Any]],
    *,
    cohort_sha256: str | None,
    nominal_pitch_diagnostics: Sequence[dict[str, Any]],
) -> dict[str, Any]:
    physical = format_spec(format_id)
    frame = physical.frame
    nominal_ratio = frame.frame_width_mm / frame.frame_height_mm
    width_factor_minimum, width_factor_maximum = frame.width_factor_bounds
    height_factor_minimum, height_factor_maximum = frame.height_factor_bounds
    minimum_ratio = (
        nominal_ratio * width_factor_minimum / height_factor_maximum
    )
    maximum_ratio = (
        nominal_ratio * width_factor_maximum / height_factor_minimum
    )
    frame_ratios = tuple(
        ratio
        for diagnostic in diagnostics
        for ratio in diagnostic["frame_ratio_measurements"]
    )
    source_ratio_centers = tuple(
        statistics.median(diagnostic["frame_ratio_measurements"])
        for diagnostic in diagnostics
        if diagnostic["frame_ratio_measurements"]
    )
    raw_ratio_minimum = min((nominal_ratio, *source_ratio_centers))
    raw_ratio_maximum = max((nominal_ratio, *source_ratio_centers))
    ratio_spec = frame.aperture_aspect_ratio
    registered_raw = (
        None
        if ratio_spec is None
        else (
            ratio_spec.raw_width_over_height_minimum,
            ratio_spec.raw_width_over_height_maximum,
        )
    )
    registered_guarded = (
        None
        if ratio_spec is None
        else ratio_spec.guarded_bounds(
            nominal_width_mm=frame.frame_width_mm,
            nominal_height_mm=frame.frame_height_mm,
        )
    )
    frame_width_containment = tuple(
        contained
        for diagnostic in diagnostics
        for contained in diagnostic["frame_width_prior_containment"]
    )
    frame_height_containment = tuple(
        contained
        for diagnostic in diagnostics
        for contained in diagnostic["frame_height_prior_containment"]
    )
    gap_containment = tuple(
        contained
        for diagnostic in diagnostics
        for contained in diagnostic["separator_gap_prior_containment"]
    )
    pitch_containment = tuple(
        contained
        for diagnostic in diagnostics
        for contained in diagnostic["pitch_prior_containment"]
    )
    corridor_diagnostics = tuple(
        diagnostic["cross_corridor"]
        for diagnostic in diagnostics
        if diagnostic["cross_corridor"]["available"]
    )
    return {
        "source_count": len(diagnostics),
        "scan_canvas_outcome_counts": dict(
            sorted(
                Counter(
                    str(diagnostic["scan_canvas_outcome"])
                    for diagnostic in diagnostics
                ).items()
            )
        ),
        "selected_scan_canvas_profile_counts": dict(
            sorted(
                Counter(
                    str(diagnostic["scan_canvas_profile_id"])
                    for diagnostic in diagnostics
                    if diagnostic["scan_canvas_profile_id"] is not None
                ).items()
            )
        ),
        "scan_canvas_aspect_error_ratio": _distribution(
            diagnostic["scan_canvas_aspect_error_ratio"]
            for diagnostic in diagnostics
        ),
        "scan_canvas_scale_authority_supported_source_count": sum(
            diagnostic["scan_canvas_scale_authority_supported"]
            for diagnostic in diagnostics
        ),
        "axis_guard_implied_design_ratio_interval": {
            "nominal": nominal_ratio,
            "minimum": minimum_ratio,
            "maximum": maximum_ratio,
        },
        "directly_visible_frame_ratio": _distribution(frame_ratios),
        "source_center_frame_ratio": _distribution(source_ratio_centers),
        "aperture_aspect_ratio_calibration": {
            "measurement_basis": "aperture_width_mm_over_height_mm_from_declared_axis_scales",
            "eligibility": (
                "source median of slot_kind=image Frames whose START/END and "
                "shared edges are directly_visible, with a matched declared scan window"
            ),
            "eligible_source_count": len(source_ratio_centers),
            "eligible_frame_count": len(frame_ratios),
            "design_ratio": nominal_ratio,
            "derived_raw_interval": {
                "minimum": raw_ratio_minimum,
                "maximum": raw_ratio_maximum,
            },
            "registered_calibration_id": (
                None if ratio_spec is None else ratio_spec.calibration_id
            ),
            "registered_raw_interval": (
                None
                if registered_raw is None
                else {
                    "minimum": registered_raw[0],
                    "maximum": registered_raw[1],
                }
            ),
            "axis_guard_calibration_id": (
                APERTURE_COMPATIBILITY_SPEC.calibration_id
            ),
            "width_guard_mm": (
                APERTURE_COMPATIBILITY_SPEC.width.guard_mm(
                    frame.frame_width_mm
                )
            ),
            "height_guard_mm": (
                APERTURE_COMPATIBILITY_SPEC.height.guard_mm(
                    frame.frame_height_mm
                )
            ),
            "width_guard_ratio": (
                APERTURE_COMPATIBILITY_SPEC.width.relative_guard(
                    frame.frame_width_mm
                )
            ),
            "height_guard_ratio": (
                APERTURE_COMPATIBILITY_SPEC.height.relative_guard(
                    frame.frame_height_mm
                )
            ),
            "registered_guarded_interval": (
                None
                if registered_guarded is None
                else {
                    "minimum": registered_guarded[0],
                    "maximum": registered_guarded[1],
                }
            ),
            "registered_matches_derived": (
                registered_raw is not None
                and math.isclose(registered_raw[0], raw_ratio_minimum)
                and math.isclose(registered_raw[1], raw_ratio_maximum)
                and ratio_spec.development_source_count
                == len(source_ratio_centers)
                and ratio_spec.development_frame_count == len(frame_ratios)
            ),
        },
        "holder_normalized_dimension_estimate_basis": (
            "gold_native_geometry_divided_by_selected_nominal_holder_axis_scale"
        ),
        "holder_normalized_frame_width_mm": _source_variation_summary(
            diagnostics,
            "holder_normalized_frame_width_estimates_mm",
        ),
        "holder_normalized_frame_height_mm": _source_variation_summary(
            diagnostics,
            "holder_normalized_frame_height_estimates_mm",
        ),
        "frame_width_within_runtime_prior_count": sum(
            frame_width_containment
        ),
        "frame_width_runtime_prior_comparison_count": len(
            frame_width_containment
        ),
        "source_with_frame_width_outside_runtime_prior_count": sum(
            bool(diagnostic["frame_width_prior_containment"])
            and not all(diagnostic["frame_width_prior_containment"])
            for diagnostic in diagnostics
        ),
        "frame_height_within_runtime_prior_count": sum(
            frame_height_containment
        ),
        "frame_height_runtime_prior_comparison_count": len(
            frame_height_containment
        ),
        "source_with_frame_height_outside_runtime_prior_count": sum(
            bool(diagnostic["frame_height_prior_containment"])
            and not all(diagnostic["frame_height_prior_containment"])
            for diagnostic in diagnostics
        ),
        "excluded_frame_count": sum(
            int(diagnostic["excluded_frame_count"])
            for diagnostic in diagnostics
        ),
        "separator_gap_prior_mm": frame.format_gap_prior_mm,
        "holder_normalized_separator_gap_mm": _source_variation_summary(
            diagnostics,
            "holder_normalized_separator_gap_estimates_mm",
        ),
        "separator_gap_within_runtime_prior_count": sum(gap_containment),
        "separator_gap_runtime_prior_comparison_count": len(gap_containment),
        "holder_normalized_pitch_mm": _source_variation_summary(
            diagnostics,
            "holder_normalized_pitch_estimates_mm",
        ),
        "nominal_pitch_calibration": _nominal_pitch_calibration(
            format_id,
            nominal_pitch_diagnostics,
            cohort_sha256=cohort_sha256,
        ),
        "pitch_within_runtime_interval_count": sum(pitch_containment),
        "pitch_runtime_interval_comparison_count": len(pitch_containment),
        "excluded_separator_count": sum(
            int(diagnostic["excluded_separator_count"])
            for diagnostic in diagnostics
        ),
        "compiled_cross_measurement_corridor": {
            "source_count": len(corridor_diagnostics),
            "trace_count": sum(
                int(diagnostic["trace_count"])
                for diagnostic in corridor_diagnostics
            ),
            "source_with_outside_trace_count": sum(
                bool(
                    diagnostic["top_outside_trace_count"]
                    or diagnostic["bottom_outside_trace_count"]
                )
                for diagnostic in corridor_diagnostics
            ),
            "top_outside_trace_count": sum(
                int(diagnostic["top_outside_trace_count"])
                for diagnostic in corridor_diagnostics
            ),
            "bottom_outside_trace_count": sum(
                int(diagnostic["bottom_outside_trace_count"])
                for diagnostic in corridor_diagnostics
            ),
            "maximum_top_outside_px": max(
                (
                    float(diagnostic["maximum_top_outside_px"])
                    for diagnostic in corridor_diagnostics
                ),
                default=None,
            ),
            "maximum_bottom_outside_px": max(
                (
                    float(diagnostic["maximum_bottom_outside_px"])
                    for diagnostic in corridor_diagnostics
                ),
                default=None,
            ),
        },
    }


def _enclosing_support_aperture_center_calibration(
    records: Sequence[dict[str, Any]],
    *,
    cohort_sha256: str | None,
) -> dict[str, Any]:
    configured = ENCLOSING_SUPPORT_APERTURE_CALIBRATION_SPEC
    eligible = tuple(
        record
        for record in records
        if record["enclosing_support_aperture_center_observation"] is not None
    )
    by_source: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for record in eligible:
        by_source[str(record["source_sha256"])].append(record)
    sources = []
    for source_sha256, members in sorted(by_source.items()):
        task_observations = tuple(
            sorted(
                (
                    {
                        "sample_id": str(member["sample_id"]),
                        "format_id": str(member["format_id"]),
                        "count": int(member["count"]),
                        "center_offset_ratio": float(
                            member[
                                "enclosing_support_aperture_center_observation"
                            ]["center_offset_ratio"]
                        ),
                    }
                    for member in members
                ),
                key=lambda item: (
                    item["sample_id"],
                    item["format_id"],
                    item["count"],
                ),
            )
        )
        sources.append(
            {
                "source_sha256": source_sha256,
                "sample_ids": [
                    str(item["sample_id"]) for item in task_observations
                ],
                "format_ids": sorted(
                    {str(item["format_id"]) for item in task_observations}
                ),
                "task_observations": task_observations,
                "center_offset_ratio": statistics.median(
                    float(item["center_offset_ratio"])
                    for item in task_observations
                ),
            }
        )
    observation_set_sha256 = hashlib.sha256(
        json.dumps(
            sources,
            ensure_ascii=True,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    ).hexdigest()
    raw_minimum = (
        None
        if not sources
        else min(float(item["center_offset_ratio"]) for item in sources)
    )
    raw_maximum = (
        None
        if not sources
        else max(float(item["center_offset_ratio"]) for item in sources)
    )
    expected_minimum = (
        None
        if raw_minimum is None
        else _round_outward_lower(
            raw_minimum,
            configured.outward_rounding_ratio,
        )
    )
    expected_maximum = (
        None
        if raw_maximum is None
        else _round_outward(
            raw_maximum,
            configured.outward_rounding_ratio,
        )
    )
    matches = (
        cohort_sha256 == configured.development_gold_cohort_sha256
        and observation_set_sha256
        == configured.development_observation_set_sha256
        and len(sources) == configured.development_source_count
        and len(eligible) == configured.development_task_count
        and all(
            member["enclosing_support_aperture_center_observation"][
                "eligibility_revision"
            ]
            == configured.eligibility_revision
            for member in eligible
        )
        and math.isclose(
            float(expected_minimum),
            configured.minimum_center_offset_ratio,
        )
        and math.isclose(
            float(expected_maximum),
            configured.maximum_center_offset_ratio,
        )
    )
    return {
        "method": (
            "resolved native phase; canonical unique enclosing-support pair "
            "before output selection; "
            "directly visible gold "
            "top/bottom; source median center offset divided by canonical H; "
            "source hull; outward quantization"
        ),
        "eligibility_revision": configured.eligibility_revision,
        "outward_rounding_ratio": configured.outward_rounding_ratio,
        "eligible_source_count": len(sources),
        "eligible_task_count": len(eligible),
        "format_source_counts": dict(
            sorted(
                Counter(
                    format_id
                    for source in sources
                    for format_id in source["format_ids"]
                ).items()
            )
        ),
        "source_center_offset_ratio": _distribution(
            float(item["center_offset_ratio"]) for item in sources
        ),
        "derived_raw_interval": {
            "minimum": raw_minimum,
            "maximum": raw_maximum,
        },
        "derived_outward_interval": {
            "minimum": expected_minimum,
            "maximum": expected_maximum,
        },
        "registered_calibration_id": configured.calibration_id,
        "registered_cohort_sha256": (
            configured.development_gold_cohort_sha256
        ),
        "actual_cohort_sha256": cohort_sha256,
        "registered_observation_set_sha256": (
            configured.development_observation_set_sha256
        ),
        "actual_observation_set_sha256": observation_set_sha256,
        "registered_interval": {
            "minimum": configured.minimum_center_offset_ratio,
            "maximum": configured.maximum_center_offset_ratio,
        },
        "registered_source_count": configured.development_source_count,
        "registered_task_count": configured.development_task_count,
        "configured_matches_calibration": matches,
    }


def _physical_prior_validation(
    records: Sequence[dict[str, Any]],
    *,
    cohort_sha256: str | None,
) -> dict[str, Any]:
    diagnostics = _unique_source_physical_diagnostics(records)
    nominal_pitch_diagnostics = _unique_nominal_pitch_diagnostics(records)
    by_format: dict[str, list[dict[str, Any]]] = defaultdict(list)
    nominal_pitch_by_format: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for diagnostic in diagnostics:
        by_format[str(diagnostic["format_id"])].append(diagnostic)
    for diagnostic in nominal_pitch_diagnostics:
        nominal_pitch_by_format[str(diagnostic["format_id"])].append(
            diagnostic
        )
    return {
        "scope": (
            "unique_source_gold_geometry_against_current_runtime_physical_priors"
        ),
        "source_count": len(diagnostics),
        "analysis_error_source_count": len(
            {
                str(record["source_sha256"])
                for record in records
                if record["physical_prior_diagnostic"].get("analysis_error")
                is not None
            }
        ),
        "format_source_counts": dict(
            sorted(
                (format_id, len(items))
                for format_id, items in by_format.items()
            )
        ),
        "aperture_compatibility_calibration": (
            _aperture_compatibility_calibration(diagnostics)
        ),
        "enclosing_support_aperture_center_calibration": (
            _enclosing_support_aperture_center_calibration(
                records,
                cohort_sha256=cohort_sha256,
            )
        ),
        "formats": {
            format_id: _physical_format_summary(
                format_id,
                items,
                cohort_sha256=cohort_sha256,
                nominal_pitch_diagnostics=nominal_pitch_by_format[format_id],
            )
            for format_id, items in sorted(by_format.items())
        },
    }


def _physical_prior_calibration_failures(
    validation: dict[str, Any],
) -> tuple[str, ...]:
    """Return exact calibration facts that block a release receipt."""

    failures: list[str] = []
    if int(validation["analysis_error_source_count"]) != 0:
        failures.append("analysis_error_source_count")
    blocking_flags = {
        "configured_counts_match",
        "configured_matches_calibration",
        "registered_matches_derived",
    }

    def visit(value: object, path: tuple[str, ...]) -> None:
        if isinstance(value, dict):
            for key, item in sorted(value.items()):
                child = (*path, str(key))
                if key in blocking_flags and item is not True:
                    failures.append(".".join(child))
                else:
                    visit(item, child)
        elif isinstance(value, list):
            for index, item in enumerate(value):
                visit(item, (*path, str(index)))

    visit(validation, ())
    return tuple(sorted(set(failures)))


def _release_detection_gate_failure_category(
    record: dict[str, Any],
) -> str | None:
    failure = record["release_detection_gate_failure"]
    if failure is None:
        return None
    if "nominal task is needs_review" in failure:
        return "nominal_needs_review"
    if "candidate crosses user-confirmed inward baseline" in failure:
        return "candidate_crosses_inward_baseline"
    if "approved output crosses user-confirmed inward baseline" in failure:
        return "approved_output_crosses_inward_baseline"
    return "analysis_or_contract_failure"


def _source_manifest_identity(paths: Sequence[str]) -> dict[str, Any]:
    diff = subprocess.run(
        ["git", "diff", "--quiet", "HEAD", "--", *paths],
        cwd=PROJECT_ROOT,
        check=False,
    )
    if diff.returncode not in {0, 1}:
        raise ValueError("cannot establish analysis source identity")
    source_paths = subprocess.run(
        [
            "git",
            "ls-files",
            "--cached",
            "--others",
            "--exclude-standard",
            "--",
            *paths,
        ],
        cwd=PROJECT_ROOT,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=True,
    ).stdout.splitlines()
    untracked_paths = subprocess.run(
        [
            "git",
            "ls-files",
            "--others",
            "--exclude-standard",
            "--",
            *paths,
        ],
        cwd=PROJECT_ROOT,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=True,
    ).stdout.splitlines()
    manifest = hashlib.sha256()
    for relative in sorted(source_paths):
        manifest.update(relative.encode("utf-8"))
        manifest.update(b"\0")
        path = PROJECT_ROOT / relative
        manifest.update(
            sha256_file(path).encode("ascii") if path.is_file() else b"deleted"
        )
        manifest.update(b"\n")
    return {
        "paths_match_head": diff.returncode == 0 and not untracked_paths,
        "source_manifest_sha256": manifest.hexdigest(),
    }


def _analysis_identity() -> dict[str, Any]:
    head = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=PROJECT_ROOT,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=True,
    ).stdout.strip()
    detector = _source_manifest_identity(("X5_Crop.py", "x5crop"))
    comparator = _source_manifest_identity(COMPARATOR_SOURCE_PATHS)
    return {
        "repository_head_commit": head,
        "detector_paths_match_head": detector["paths_match_head"],
        "detector_source_manifest_sha256": detector[
            "source_manifest_sha256"
        ],
        "comparator_paths_match_head": comparator["paths_match_head"],
        "comparator_source_manifest_sha256": comparator[
            "source_manifest_sha256"
        ],
        "development_gold_cohort_sha256": sha256_file(
            DEVELOPMENT_GOLD_COHORT_PATH
        ),
    }


def _unsafe_frame(frame: dict[str, Any]) -> bool:
    return not frame["has_frame_overlap"] or bool(frame["inward_failure_sides"])


def _shared_frame_audit(members: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    """Compare outcomes by reference pair, never by matching slot numbers."""
    groups = defaultdict(dict)
    for member in sorted(members, key=lambda item: (item["count"], item["sample_id"])):
        task = member["sample_id"]
        for identity, ordinal in member["reference_frame_ordinals"].items():
            groups[identity][task] = {"frame_index": ordinal, "proposal": None, "candidate": None}
        for kind in ("proposal", "candidate"):
            for frame in member[f"frame_{kind}_geometry_diagnostics"]:
                row = groups[frame["physical_frame_id"]].get(task)
                if row is None or row["frame_index"] != frame["frame_index"] or row[kind] is not None:
                    raise ValueError("count variant lost the unique reference ordinal")
                row[kind] = {
                    "state": "unsafe" if _unsafe_frame(frame) else "safe",
                    "has_frame_overlap": frame["has_frame_overlap"],
                    "inward_failure_sides": frame["inward_failure_sides"],
                    "expansion_px_by_side": frame.get("expansion_px_by_side", {}),
                }

    comparisons = []
    for identity, rows in sorted(groups.items()):
        if len(rows) < 2:
            continue
        # The smallest count is a reporting origin only. Neither its ordinal
        # nor its chosen crop constrains any other task.
        first = next(iter(rows.values()))["frame_index"]
        for row in rows.values():
            row["ordinal_offset"] = row["frame_index"] - first
        comparison = {"physical_frame_id": identity, "tasks": rows}
        for kind in ("proposal", "candidate"):
            observed = [row[kind] for row in rows.values() if row[kind] is not None]
            comparison[f"{kind}_unsafe_task_ids"] = [
                task for task, row in rows.items()
                if row[kind] is not None and row[kind]["state"] == "unsafe"
            ]
            sides = defaultdict(list)
            for observation in observed:
                for side, value in observation["expansion_px_by_side"].items():
                    if value is not None:
                        sides[side].append(value)
            comparison[f"{kind}_expansion_spread_px"] = {
                side: max(values) - min(values) for side, values in sides.items()
                if len(values) >= 2
            }
        comparisons.append(comparison)
    return comparisons


def _count_variant_diagnostics(
    records: Sequence[dict[str, Any]],
) -> list[dict[str, Any]]:
    by_source: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for record in records:
        by_source[str(record["source_sha256"])].append(record)
    diagnostics: list[dict[str, Any]] = []
    for source_sha, members in sorted(by_source.items()):
        if len(members) < 2:
            continue
        shared = _shared_frame_audit(members)

        def mismatches(kind):
            result = []
            for comparison in shared:
                states = {task: row[kind]["state"]
                          for task, row in sorted(comparison["tasks"].items()) if row[kind] is not None}
                if set(states.values()) == {"safe", "unsafe"}:
                    result.append({"physical_frame_id": comparison["physical_frame_id"], "task_states": states})
            return result

        candidate_mismatches = mismatches("candidate")
        proposal_mismatches = mismatches("proposal")
        diagnostics.append(
            {
                "source_sha256": source_sha,
                "shared_frames": shared,
                "tasks": [
                    {
                        "sample_id": member["sample_id"],
                        "count": member["count"],
                        "cohort_role": member["cohort_role"],
                        "decision_status": member["decision_status"],
                        "proposal_geometry_conformance": member[
                            "proposal_geometry_conformance"
                        ],
                        "candidate_geometry_conformance": member[
                            "candidate_geometry_conformance"
                        ],
                        "unsafe_approved_auto": member[
                            "unsafe_approved_auto"
                        ],
                    }
                    for member in sorted(
                        members,
                        key=lambda item: str(item["sample_id"]),
                    )
                ],
                "shared_frame_safety_mismatches": candidate_mismatches,
                "shared_frame_proposal_safety_mismatches": proposal_mismatches,
                "proposal_safety_mismatch": bool(proposal_mismatches),
                "proposal_availability_mismatch": len(
                    {
                        member["proposal_geometry_conformance"]
                        for member in members
                    }
                )
                > 1,
                "candidate_safety_mismatch": bool(candidate_mismatches),
                "candidate_availability_mismatch": len(
                    {
                        member["candidate_geometry_conformance"]
                        for member in members
                    }
                )
                > 1,
                "unsafe_approved_auto_task_ids": sorted(
                    str(member["sample_id"])
                    for member in members
                    if member["unsafe_approved_auto"]
                ),
            }
        )
    return diagnostics


def _summary(
    records: Sequence[dict[str, Any]],
    identity: dict[str, Any],
) -> dict[str, Any]:
    by_stage: dict[str, list[dict[str, Any]]] = defaultdict(list)
    boundaries: list[dict[str, Any]] = []
    for record in records:
        by_stage[record["optimization_stage"]["stage"]].append(record)
        boundaries.extend(record["boundary_diagnostics"])
    directly_visible = [
        item
        for item in boundaries
        if item["gold_review_basis"] == "directly_visible"
    ]
    durations = [float(record["duration_seconds"]) for record in records]
    analysis_error_count = sum(record["decision_status"] is None for record in records)
    failure_categories = Counter(
        category
        for record in records
        if (
            category := _release_detection_gate_failure_category(record)
        )
        is not None
    )
    variants = _count_variant_diagnostics(records)
    completed = [record for record in records if record["decision_status"] is not None]
    challenge_outcomes = Counter(
        str(record["challenge_capability_outcome"])
        for record in completed
        if record["challenge_capability_outcome"] is not None
    )
    proposal_states = Counter(
        str(record["proposal_geometry_conformance"])
        for record in completed
    )
    proposal_generation_states = Counter(
        str(record["proposal_generation_state"])
        for record in completed
    )
    candidate_states = Counter(
        str(record["candidate_geometry_conformance"])
        for record in completed
    )
    review_candidate_states = Counter(
        str(record["candidate_geometry_conformance"])
        for record in completed
        if record["decision_status"] == "needs_review"
    )
    proposal_candidate_matrix: dict[str, Counter[str]] = defaultdict(Counter)
    proposal_budget_matrix: dict[str, Counter[str]] = defaultdict(Counter)
    proposal_budget_gate_matrix: dict[str, Counter[str]] = defaultdict(Counter)
    for record in completed:
        if record["runtime_budget_state"] != _runtime_budget_state(
            record["runtime_budget_assessments"], expected_count=record["count"],
        ):
            raise ValueError("Runtime budget state disagrees with its assessment receipt")
        proposal_candidate_matrix[
            str(record["proposal_geometry_conformance"])
        ][str(record["candidate_geometry_conformance"])] += 1
        proposal_budget_matrix[str(record["proposal_geometry_conformance"])][
            str(record["runtime_budget_state"])
        ] += 1
        proposal_budget_gate_matrix[str(record["proposal_geometry_conformance"])][
            _runtime_budget_gate_state(record["runtime_budget_gate"])
        ] += 1
    unsafe_auto_diagnostics = [
        {
            "sample_id": record["sample_id"],
            "source_sha256": record["source_sha256"],
            "format_id": record["format_id"],
            "count": record["count"],
            "cohort_role": record["cohort_role"],
            "release_detection_gate_failure": record[
                "release_detection_gate_failure"
            ],
            "candidate_geometry_failure": record[
                "candidate_geometry_failure"
            ],
            "runtime_root_failure_gap": record["placement_failure_gap"],
            "unsafe_frame_diagnostics": [
                frame
                for frame in record["frame_candidate_geometry_diagnostics"]
                if _unsafe_frame(frame)
            ],
        }
        for record in completed
        if record["unsafe_approved_auto"]
    ]
    physical_prior_validation = _physical_prior_validation(
        records,
        cohort_sha256=identity.get("development_gold_cohort_sha256"),
    )
    physical_prior_calibration_failures = (
        _physical_prior_calibration_failures(physical_prior_validation)
    )
    retained_placement_summary = _retained_placement_summary(completed)
    qualifying_proposal_task_ids = set(
        retained_placement_summary["safe_and_budget_passed"]["task_ids"]
    )
    qualifying_proposal_missing_task_ids = sorted(
        {
            record["sample_id"]
            for record in records
            if record["sample_id"] not in qualifying_proposal_task_ids
        }
    )
    qualifying_proposal_coverage_complete = (
        analysis_error_count == 0
        and not qualifying_proposal_missing_task_ids
    )
    release_analysis_identity_ready = (
        identity.get("detector_paths_match_head") is True
        and identity.get("comparator_paths_match_head") is True
    )
    release_detection_gate_ready = (
        analysis_error_count == 0
        and release_analysis_identity_ready
        and not physical_prior_calibration_failures
        and not any(record["unsafe_approved_auto"] for record in records)
        and not any(
            record["cohort_role"] == "nominal"
            and not record["nominal_auto_goal_passed"]
            for record in records
        )
        and qualifying_proposal_coverage_complete
    )
    return {
        "summary_schema": ANALYSIS_SUMMARY_SCHEMA,
        "photo_composition": summarize_composition(records),
        "photo_composition_by_format": composition_by_format(records),
        "validation_role": "development_gold_diagnostic",
        "result_disposition": (
            "development_detection_gate_ready_not_formal_delivery"
            if release_detection_gate_ready
            else "development_only_not_release_ready"
        ),
        "analysis_identity": identity,
        "task_count": len(records),
        "analysis_completed_count": len(records) - analysis_error_count,
        "analysis_error_count": analysis_error_count,
        "development_diagnostic_complete": analysis_error_count == 0,
        "release_detection_gate_passed_count": sum(
            record["release_detection_gate_passed"] for record in records
        ),
        "release_detection_gate_failure_count": sum(
            not record["release_detection_gate_passed"] for record in records
        ),
        "release_detection_gate_failure_category_counts": dict(
            sorted(failure_categories.items())
        ),
        "safe_approved_auto_count": sum(
            record["decision_status"] == "approved_auto"
            and not record["unsafe_approved_auto"]
            for record in records
        ),
        "unsafe_approved_auto_count": sum(
            record["unsafe_approved_auto"] for record in records
        ),
        "unsafe_approved_auto_diagnostics": unsafe_auto_diagnostics,
        "release_analysis_identity_ready": release_analysis_identity_ready,
        "release_detection_gate_ready": release_detection_gate_ready,
        "qualifying_proposal_coverage_complete": qualifying_proposal_coverage_complete,
        "qualifying_proposal_missing_task_ids": qualifying_proposal_missing_task_ids,
        "qualifying_proposal_covered_task_count": retained_placement_summary[
            "safe_and_budget_passed"
        ]["task_count"],
        "proposal_generation_state_counts": dict(
            sorted(proposal_generation_states.items())
        ),
        "proposal_generation_failure_gap_counts": _counter(
            records,
            "proposal_generation_failure_gap",
        ),
        "proposal_geometry_conformance_counts": dict(
            sorted(proposal_states.items())
        ),
        "retained_placement_gold": retained_placement_summary,
        "native_boundary_association": {
            "task_count": len(completed),
            "signal_class_counts": dict(sorted(Counter(boundary["signal_class"]
                for row in completed for boundary in row["native_boundary_association_diagnostic"]["reference_boundaries"]).items())),
            "tasks": [{"sample_id": row["sample_id"], "source_sha256": row["source_sha256"],
                **{key: row["native_boundary_association_diagnostic"][key] for key in (
                    "member_count", "qualified_member_count", "member_output_evaluation_state",
                    "physically_refuted_member_count", "common_obligation_member_count",
                    "complete_output_state", "complete_common_output_count")},
                **{key + "_count": len(row["native_boundary_association_diagnostic"][key]) for key in (
                    "coordinate_or_coverage_members", "mixed_sign_members", "unbound_holder_terminal_members",
                    "conditioned_ordinal_conflicts")}}
                for row in completed],
        },
        "native_endpoint_connections": {
            "task_count": len(completed),
            "state_counts": dict(sorted(Counter("not_measured" if row["native_endpoint_connection_diagnostic"] is None
                else row["native_endpoint_connection_diagnostic"]["state"] for row in completed).items())),
            "tasks": [{"sample_id": row["sample_id"], "source_sha256": row["source_sha256"],
                "measurement": None if row["native_endpoint_connection_diagnostic"] is None else {
                    key: row["native_endpoint_connection_diagnostic"].get(key) for key in (
                        "state", "query_scope", "bound_failures", "registered_query_count", "completed_query_count",
                        "source_clipped_query_count", "anchor_signal_query_count", "continuing_signal_query_count",
                        "registered_pixel_work", "existing_pixel_work", "pixel_work_limit", "mask_site_work_bound",
                        "original_peak_anchor_input_state", "original_peak_anchor_processing_state",
                        "original_peak_anchor_value_work", "original_peak_anchor_retained_bytes", "boundary_identity_authority",
                        "peak_temporary_bytes", "same_photo_pair_authority", "terminal_authority", "ordinal_authority")}}
                for row in completed],
        },
        "proposal_candidate_conformance_matrix": {
            proposal_state: dict(sorted(candidate_states.items()))
            for proposal_state, candidate_states in sorted(
                proposal_candidate_matrix.items()
            )
        },
        "proposal_runtime_budget_matrix": {
            state: dict(sorted(counts.items()))
            for state, counts in sorted(proposal_budget_matrix.items())
        },
        "proposal_runtime_budget_gate_matrix": {
            state: dict(sorted(counts.items()))
            for state, counts in sorted(proposal_budget_gate_matrix.items())
        },
        "ratio_height_authority_diagnostics": [
            {
                "sample_id": record["sample_id"],
                "proposal_geometry_conformance": record["proposal_geometry_conformance"],
                **budget,
            }
            for record in completed
            for budget in record["runtime_ratio_height_authorities"]
            if budget["failure_kind"] is not None
        ],
        "runtime_pipeline_outcome_counts": _counter(
            records,
            "runtime_pipeline_outcome",
        ),
        "candidate_geometry_conformance_counts": dict(
            sorted(candidate_states.items())
        ),
        "review_candidate_conformance_counts": dict(
            sorted(review_candidate_states.items())
        ),
        "nominal_auto_goal_passed_count": sum(
            record["nominal_auto_goal_passed"] for record in records
        ),
        "nominal_needs_review_count": sum(
            record["cohort_role"] == "nominal"
            and record["decision_status"] == "needs_review"
            for record in records
        ),
        "challenge_capability_outcome_counts": dict(
            sorted(challenge_outcomes.items())
        ),
        "count_variant_source_count": len(variants),
        "count_variant_proposal_safety_mismatch_count": sum(
            item["proposal_safety_mismatch"] for item in variants
        ),
        "count_variant_candidate_safety_mismatch_count": sum(
            item["candidate_safety_mismatch"] for item in variants
        ),
        "count_variant_shared_frame_count": sum(len(v["shared_frames"]) for v in variants),
        "count_variant_shared_frame_unsafe_counts": {
            kind: sum(bool(frame[f"{kind}_unsafe_task_ids"]) for v in variants for frame in v["shared_frames"])
            for kind in ("proposal", "candidate")
        },
        "count_variant_diagnostics": variants,
        "physical_prior_calibration_ready": (
            not physical_prior_calibration_failures
        ),
        "physical_prior_calibration_failures": list(
            physical_prior_calibration_failures
        ),
        "physical_prior_validation": physical_prior_validation,
        "decision_status_counts": _counter(records, "decision_status"),
        "phase_failure_kind_counts": _counter(
            records,
            "phase_failure_kind",
        ),
        "global_lattice_authority_state_counts": _counter(
            records,
            "global_lattice_authority_state",
        ),
        "global_lattice_authority_basis_counts": _counter(
            records,
            "global_lattice_authority_basis",
        ),
        "source_frame_width_authority_state_counts": _counter(
            records,
            "source_frame_width_authority_state",
        ),
        "source_frame_width_authority_placement_scope_counts": _counter(
            records,
            "source_frame_width_authority_placement_scope",
        ),
        "source_frame_width_authority_basis_counts": _counter(
            records,
            "source_frame_width_authority_basis",
        ),
        "source_frame_width_authority_failure_kind_counts": _counter(
            records,
            "source_frame_width_authority_failure_kind",
        ),
        "frame_width_inference_state_counts": _counter(
            records,
            "frame_width_inference_state",
        ),
        "frame_width_inference_authority_basis_counts": _counter(
            records,
            "frame_width_inference_authority_basis",
        ),
        "frame_width_inference_failure_kind_counts": _counter(
            records,
            "frame_width_inference_failure_kind",
        ),
        "coarse_enclosing_resolution_state_counts": _counter(
            records,
            "coarse_enclosing_resolution_state",
        ),
        "coarse_enclosing_resolution_failure_kind_counts": _counter(
            records,
            "coarse_enclosing_resolution_failure_kind",
        ),
        "coarse_enclosing_selected_measurement_basis_counts": _counter(
            records,
            "coarse_enclosing_selected_measurement_basis",
        ),
        "coarse_enclosing_candidate_measurement_basis_counts": dict(
            sorted(
                Counter(
                    "+".join(
                        record[
                            "coarse_enclosing_candidate_measurement_bases"
                        ]
                    )
                    or "none"
                    for record in records
                ).items()
            )
        ),
        "lattice_parameter_fit_basis_counts": _counter(
            records,
            "lattice_parameter_fit_basis",
        ),
        "calibrated_nominal_grid_evidence_state_counts": _counter(
            records,
            "calibrated_nominal_grid_evidence_state",
        ),
        "calibrated_nominal_grid_evidence_failure_kind_counts": _counter(
            records,
            "calibrated_nominal_grid_evidence_failure_kind",
        ),
        "calibrated_nominal_grid_authority_state_counts": _counter(
            records,
            "calibrated_nominal_grid_authority_state",
        ),
        "calibrated_nominal_grid_authority_failure_kind_counts": _counter(
            records,
            "calibrated_nominal_grid_authority_failure_kind",
        ),
        "enclosing_support_aperture_authority_state_counts": _counter(
            records,
            "enclosing_support_aperture_authority_state",
        ),
        "enclosing_support_aperture_authority_failure_kind_counts": (
            _counter(
                records,
                "enclosing_support_aperture_authority_failure_kind",
            )
        ),
        "candidate_nominal_grid_solve_count": sum(
            int(record["candidate_nominal_grid_solve_count"])
            for record in records
        ),
        "candidate_nominal_grid_solve_success_count": sum(
            int(record["candidate_nominal_grid_solve_success_count"])
            for record in records
        ),
        "selected_direct_role_projection_evaluation_count": sum(
            int(record["selected_direct_role_projection_evaluation_count"])
            for record in records
        ),
        "selected_direct_role_projection_binding_count": sum(
            int(record["selected_direct_role_projection_binding_count"])
            for record in records
        ),
        "selected_nominal_grid_solve_count": sum(
            int(record["selected_nominal_grid_solve_count"])
            for record in records
        ),
        "selected_nominal_grid_solve_success_count": sum(
            int(record["selected_nominal_grid_solve_success_count"])
            for record in records
        ),
        "cross_failure_reason_counts": _counter(
            records,
            "cross_failure_reason",
        ),
        "cross_failure_kind_counts": _counter(
            records,
            "cross_failure_kind",
        ),
        "cross_longitudinal_projection_authority_state_counts": _counter(
            records,
            "cross_longitudinal_projection_authority_state",
        ),
        "cross_longitudinal_projection_authority_basis_counts": _counter(
            records,
            "cross_longitudinal_projection_authority_basis",
        ),
        "cross_longitudinal_projection_failure_kind_counts": _counter(
            records,
            "cross_longitudinal_projection_failure_kind",
        ),
        "placement_failure_gap_counts": _counter(
            records,
            "placement_failure_gap",
        ),
        "stage_counts": dict(
            sorted(
                (stage, len(items)) for stage, items in by_stage.items()
            )
        ),
        "stages": {
            stage: {
                "task_count": len(items),
                "release_detection_gate_passed_count": sum(
                    item["release_detection_gate_passed"] for item in items
                ),
                "safe_approved_auto_count": sum(
                    item["decision_status"] == "approved_auto"
                    and not item["unsafe_approved_auto"]
                    for item in items
                ),
                "approved_auto_count": sum(
                    item["decision_status"] == "approved_auto" for item in items
                ),
                "needs_review_count": sum(
                    item["decision_status"] == "needs_review" for item in items
                ),
                "unsafe_approved_auto_count": sum(
                    item["unsafe_approved_auto"] for item in items
                ),
                "proposal_geometry_conformance_counts": dict(
                    sorted(
                        Counter(
                            str(item["proposal_geometry_conformance"])
                            for item in items
                        ).items()
                    )
                ),
                "candidate_geometry_conformance_counts": dict(
                    sorted(
                        Counter(
                            str(item["candidate_geometry_conformance"])
                            for item in items
                        ).items()
                    )
                ),
            }
            for stage, items in sorted(by_stage.items())
        },
        "boundary_diagnostic_counts": _counter(boundaries, "diagnostic_class"),
        "directly_visible_boundary_diagnostic_counts": _counter(
            directly_visible,
            "diagnostic_class",
        ),
        "resolution_counts": _counter(boundaries, "resolution"),
        "duration_seconds": {
            "total": sum(durations),
            "mean": statistics.mean(durations),
            "median": statistics.median(durations),
            "maximum": max(durations),
            "scope": "development_detail_end_to_end_diagnostic_not_performance_gate",
        },
    }


def validate_gold_analysis_artifacts(output_root: Path) -> dict[str, Any]:
    """Re-read one analysis artifact and prove its schema and aggregation."""

    records = tuple(
        json.loads(line)
        for line in (output_root / "gold_analysis_records.jsonl")
        .read_text(encoding="utf-8")
        .splitlines()
        if line.strip()
    )
    summary = json.loads(
        (output_root / "gold_analysis_summary.json").read_text(
            encoding="utf-8"
        )
    )
    if (
        not records
        or any(
            record.get("record_schema") != ANALYSIS_RECORD_SCHEMA
            for record in records
        )
        or len({record.get("sample_id") for record in records}) != len(records)
        or summary.get("summary_schema") != ANALYSIS_SUMMARY_SCHEMA
        or not isinstance(summary.get("analysis_identity"), dict)
        or _summary(records, summary["analysis_identity"]) != summary
    ):
        raise ValueError("development gold analysis artifact is invalid")
    return summary


def _collect_gold_records(gold, report_directory, executor=None):
    options = {} if report_directory is None else {"report_directory": report_directory}
    futures = () if executor is None else tuple(
        executor.submit(run_gold_analysis_task, record, **options) for record in gold)
    records: list[dict[str, Any]] = []
    for index, record in enumerate(gold, start=1):
        print(
            f"[{index:03d}/{len(gold):03d}] {record['sample_id']}",
            flush=True,
        )
        try:
            result = (futures[index - 1].result() if futures else run_gold_analysis_task(record, **options))
        except Exception as error:
            print(f"  {type(error).__name__}: {error}", file=sys.stderr, flush=True)
            try:
                physical_prior = _physical_prior_diagnostic(record)
            except Exception as physical_error:
                physical_prior = {
                    "source_sha256": record["source_sha256"],
                    "format_id": record["format_id"],
                    "count": record["count"],
                    "analysis_error": (
                        f"{type(physical_error).__name__}: {physical_error}"
                    ),
                }
            result = {
                "record_schema": ANALYSIS_RECORD_SCHEMA,
                "reference_frame_ordinals": _reference_frame_ordinals(record),
                "sample_id": record["sample_id"],
                "source_sha256": record["source_sha256"],
                "format_id": record["format_id"],
                "count": record["count"],
                "cohort_role": record["cohort_role"],
                "optimization_stage": optimization_stage_index(record),
                "decision_status": None,
                "final_review_reasons": [],
                "release_detection_gate_passed": False,
                "release_detection_gate_failure": (
                    f"{type(error).__name__}: {error}"
                ),
                "proposal_generation_state": None,
                "proposal_generation_failure_gap": None,
                "proposal_geometry_conformance": "not_available",
                "proposal_geometry_failure": None,
                "candidate_geometry_conformance": "not_available",
                "candidate_geometry_failure": None,
                "retained_placement_scope": RETAINED_PLACEMENT_SCOPE,
                "retained_placement_gold_labels": [],
                "runtime_budget_state": None,
                "runtime_budget_assessments": [],
                "runtime_budget_gate": None,
                "runtime_ratio_height_authorities": [],
                "unsafe_approved_auto": False,
                "nominal_auto_goal_passed": False,
                "challenge_capability_outcome": None,
                "runtime_pipeline_outcome": "analysis_error",
                "source_placement_state": None,
                "phase_status": None,
                "phase_failure_kind": None,
                "native_boundary_association_diagnostic": None,
                "native_endpoint_connection_diagnostic": None,
                "global_lattice_authority_state": None,
                "global_lattice_authority_basis": None,
                "source_frame_width_authority_state": None,
                "source_frame_width_authority_placement_scope": None,
                "source_frame_width_authority_basis": None,
                "source_frame_width_authority_failure_kind": None,
                "frame_width_inference_state": None,
                "frame_width_inference_authority_basis": None,
                "frame_width_inference_failure_kind": None,
                "coarse_enclosing_resolution_state": None,
                "coarse_enclosing_resolution_failure_kind": None,
                "coarse_enclosing_candidate_measurement_bases": [],
                "coarse_enclosing_selected_measurement_basis": None,
                "lattice_parameter_fit_basis": None,
                "calibrated_nominal_grid_evidence_state": None,
                "calibrated_nominal_grid_evidence_failure_kind": None,
                "calibrated_nominal_grid_authority_state": None,
                "calibrated_nominal_grid_authority_failure_kind": None,
                "enclosing_support_aperture_authority_state": None,
                "enclosing_support_aperture_authority_failure_kind": None,
                "enclosing_support_aperture_center_observation": None,
                "candidate_nominal_grid_solve_count": 0,
                "candidate_nominal_grid_solve_success_count": 0,
                "selected_direct_role_projection_evaluation_count": 0,
                "selected_direct_role_projection_binding_count": 0,
                "selected_nominal_grid_solve_count": 0,
                "selected_nominal_grid_solve_success_count": 0,
                "cross_status": None,
                "cross_failure_kind": None,
                "cross_failure_reason": None,
                "cross_longitudinal_projection_authority_state": None,
                "cross_longitudinal_projection_authority_basis": None,
                "cross_longitudinal_projection_failure_kind": None,
                "placement_failure_gap": None,
                "selected_cross_boundary_use": None,
                "duration_seconds": 0.0,
                "boundary_diagnostics": [],
                "frame_proposal_geometry_diagnostics": [],
                "frame_candidate_geometry_diagnostics": [],
                "photo_composition": [],
                "physical_prior_diagnostic": physical_prior,
            }
        records.append(result)
        print(
            f"  {result['decision_status'] or 'analysis_error'} · "
            "proposal="
            f"{result['proposal_geometry_conformance']} · "
            "candidate="
            f"{result['candidate_geometry_conformance']} · "
            "release_gate="
            f"{'pass' if result['release_detection_gate_passed'] else 'fail'} · "
            f"{result['optimization_stage']['stage']}",
            flush=True,
        )
    return records


def run_gold_analysis(
    output_root: Path,
    *,
    sample_ids: Sequence[str] | None = None,
    keep_reports: bool = False,
    workers: int = 1,
) -> dict[str, Any]:
    if type(workers) is not int or not 1 <= workers <= 4:
        raise ValueError("gold analysis supports one to four worker processes")
    if output_root.exists() and any(output_root.iterdir()):
        raise ValueError(f"gold analysis output root must be empty: {output_root}")
    output_root.mkdir(parents=True, exist_ok=True)
    identity = _analysis_identity()
    complete_gold = validate_gold_source_identities()
    requested = None if sample_ids is None else set(sample_ids)
    if requested is not None:
        known = {str(record["sample_id"]) for record in complete_gold}
        unknown = requested - known
        if unknown:
            raise ValueError("unknown gold task: " + ", ".join(sorted(unknown)))
    gold = tuple(record for record in complete_gold if requested is None or record["sample_id"] in requested)
    report_directory = output_root / "development_reports" if keep_reports else None
    if report_directory is not None:
        report_directory.mkdir()
    if workers == 1 or len(gold) <= 1:
        records = _collect_gold_records(gold, report_directory)
    else:
        with ProcessPoolExecutor(max_workers=min(workers, len(gold))) as executor:
            records = _collect_gold_records(gold, report_directory, executor)
    records_path = output_root / "gold_analysis_records.jsonl"
    records_path.write_text(
        "".join(
            json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n"
            for record in records
        ),
        encoding="utf-8",
    )
    summary = _summary(records, identity)
    (output_root / "gold_analysis_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return validate_gold_analysis_artifacts(output_root)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument(
        "--output-root",
        type=Path,
        help="retain analysis artifacts; otherwise use a temporary directory",
    )
    parser.add_argument(
        "--sample-id",
        action="append",
        dest="sample_ids",
        help="limit analysis to one gold task; repeat as needed",
    )
    parser.add_argument("--keep-reports", action="store_true",
        help="retain exact validated production reports under output-root/development_reports")
    parser.add_argument("--workers", type=int, choices=(1, 2, 3, 4), default=1,
        help="run independent source analyses in separate processes; keep cohort report order")
    parser.add_argument(
        "--gate",
        choices=("report", "release"),
        default="report",
        help=(
            "report development observations, or enforce the complete "
            "release detection gate"
        ),
    )
    args = parser.parse_args(argv)
    if args.keep_reports and args.output_root is None:
        parser.error("--keep-reports requires --output-root")
    if args.gate == "release" and args.sample_ids is not None:
        print(
            "development gold analysis: FAIL: the release gate requires the "
            "complete cohort",
            file=sys.stderr,
        )
        return 2

    def execute(output_root: Path) -> dict[str, Any]:
        return run_gold_analysis(
            output_root,
            sample_ids=args.sample_ids,
            **({"keep_reports": True} if args.keep_reports else {}),
            **({"workers": args.workers} if args.workers != 1 else {}),
        )

    try:
        if args.output_root is None:
            with TemporaryDirectory(
                prefix="x5crop-development-gold-analysis-"
            ) as temporary:
                summary = execute(Path(temporary).resolve())
        else:
            summary = execute(args.output_root.expanduser().resolve())
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        print(f"development gold analysis: FAIL: {error}", file=sys.stderr)
        return 1
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    if summary["analysis_error_count"] != 0:
        return 1
    if not summary["release_detection_gate_ready"]:
        unsafe_count = int(summary.get("unsafe_approved_auto_count", 0))
        suffix = (
            f"; known unsafe approved_auto={unsafe_count}"
            if unsafe_count
            else ""
        )
        print(
            "development gold analysis: DEVELOPMENT ONLY — NOT RELEASE "
            f"READY; not valid for formal delivery{suffix}",
            file=sys.stderr,
        )
    if args.gate == "release" and not summary["release_detection_gate_ready"]:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
