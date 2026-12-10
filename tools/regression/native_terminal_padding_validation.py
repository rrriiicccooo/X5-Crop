"""Replay the original terminal material and its exact phase projection."""

import math

from x5crop.domain import Box, FiniteInterval, WorkspaceExtent
from x5crop.detection.evidence.content_occupancy_model import CONTENT_OCCUPANCY_MEASUREMENT_SPEC as CONTENT
from x5crop.detection.photo_geometry.model import BoundaryAxis, QueryPurpose
from x5crop.detection.photo_geometry.native_terminal_padding_model import (
    NativeSourceTerminalWork, validate_terminal_padding_measurement,
)
from x5crop.detection.photo_geometry.observation_types import BoundaryEdgeObservation, SeparatorBandObservation
from x5crop.detection.photo_geometry.template_phase_competition import _candidate_respects_holder
from x5crop.detection.photo_geometry.template_phase_membership import PhaseCompetitionScope, padded_terminal_projection_ordinals
from x5crop.detection.photo_geometry.template_source_domain import prove_projected_padded_terminal
from x5crop.detection.photo_geometry.template_current_output import CurrentOutputQualification


def validate_native_terminal_source(lane, scopes, measurement, plan, *, read_proof):
    raw = lane.get("native_source_terminal_work")
    work = None if raw is None else read_proof(raw, NativeSourceTerminalWork)
    extent = WorkspaceExtent(**measurement["source_extent"])
    axis = BoundaryAxis.X if measurement["layout"] == "horizontal" else BoundaryAxis.Y
    if work is not None:
        if (work.source_id != measurement["source_id"] or work.source_extent != extent
                or work.width_axis != axis or work.maximum_temporary_bytes != plan.pixel_bounds.max_peak_temporary_bytes):
            raise ValueError("terminal padding lost its canonical registered source")
        validate_terminal_padding_measurement(work)
    padding = () if work is None else work.padding
    for scope in scopes:
        domain = scope.source_domain
        if domain is not None and domain.terminal_padding:
            if (domain.terminal_padding != padding or domain.lane_id != lane["lane_id"]
                    or domain.source_extent != extent or domain.width_axis != axis
                    or domain.sampling_authority_box != Box(0, 0, extent.width, extent.height)):
                raise ValueError("phase terminal padding was not measured in its own TIFF domain")
        for member in scope.members:
            proof = member.padded_terminal_admission
            if proof is None:
                continue
            template_width = scope.template.frame_width_px
            slack = 0.04 * FiniteInterval(template_width.minimum, template_width.maximum).center
            conditions = (
                domain is not None and bool(domain.terminal_padding)
                and not _candidate_respects_holder(
                    member.input_fit, holder_span_px=scope.holder_span_px, holder_slack_px=slack,
                )
                and member.projected_fit is not None
                and _candidate_respects_holder(
                    member.projected_fit, holder_span_px=scope.holder_span_px, holder_slack_px=slack,
                )
            )
            if (not conditions or proof != prove_projected_padded_terminal(
                    member.input_fit, member.projected_fit, member.projection.input_direct_role_authority,
                    domain, proof.native_edges, proof.separator_bands)):
                raise ValueError("padded terminal admission does not reproduce its own original projection")
    written_ordinals = lane.get("padded_terminal_projection_ordinals", [])
    expected_ordinals = ()
    if padding and (raw_qualification := lane.get("primary_output_qualification")) is not None:
        qualification = read_proof(raw_qualification, CurrentOutputQualification)
        selected = None if qualification.evidence is None else qualification.evidence.phase.best
        expected_ordinals = padded_terminal_projection_ordinals(
            scopes, lane.get("current_competition_scope_id"), selected,
        )
    if written_ordinals != list(expected_ordinals):
        raise ValueError("selected terminal output lost its exact original phase projection")


def validate_development_terminal_source(work, lane, measurements, *, read_proof):
    baselines = tuple(item.query for item in measurements if item.query.purpose == QueryPurpose.SEQUENCE_BASELINE)
    if len(baselines) != 1:
        raise ValueError("terminal padding has no unique original baseline")
    query, = baselines
    steps = tuple(max(CONTENT.internal_subcells_per_axis, math.floor(scale.minimum * CONTENT.cell_extent_mm))
                  for scale in (query.boundary_axis_scale_px_per_mm, query.trace_axis_scale_px_per_mm))
    if work.query_id != query.query_id or work.width_axis != query.boundary_axis or steps != (work.normal_step, work.trace_step):
        raise ValueError("terminal padding changed its original axis, query, or physical cells")
    if work.padding:
        from x5crop.detection.photo_geometry.coarse_strip_support import CoarseStripSupport
        from x5crop.detection.photo_geometry.native_source_terminal_padding import terminal_cross_trace_interval
        coarse = read_proof(lane["search"]["coarse_strip_support"], CoarseStripSupport)
        if coarse.enclosing_support is None or coarse.short_axis.direct_interval_px is None:
            raise ValueError("terminal padding lost its original enclosing tracks")
        for item in work.padding:
            trace_start, trace_stop = terminal_cross_trace_interval(
                coarse.short_axis.direct_interval_px, coarse.enclosing_support,
                increasing_side=item.increasing_side, normal_length=work.normal_length,
                depth=work.depth, trace_step=work.trace_step,
            )
            if (item.interior_trace_interval_px.minimum != trace_start
                    or item.interior_trace_interval_px.maximum != trace_stop - 1):
                raise ValueError("terminal padding changed its independent transverse extent")
    report_scopes = lane["phase_competition"]["competition_scopes"]
    for raw_scope in report_scopes:
        members = raw_scope["members"]
        if not any(item["padded_terminal_admission"] is not None for item in members):
            continue
        scope = read_proof(raw_scope, PhaseCompetitionScope)
        records = lane["observations"]
        edges = {item["observation_id"]: item for item in records["sequence_edges"]}
        bands = {item["observation_id"]: item for item in records["separator_bands"]}
        for member in scope.members:
            proof = member.padded_terminal_admission
            if proof is None:
                continue
            for value, owner, model in (
                *((item, edges, BoundaryEdgeObservation) for item in proof.native_edges),
                *((item, bands, SeparatorBandObservation) for item in proof.separator_bands),
            ):
                raw = owner.get(str(value.observation_id))
                if raw is None or value != read_proof(raw, model):
                    raise ValueError("terminal admission changed an original native boundary or separator")
