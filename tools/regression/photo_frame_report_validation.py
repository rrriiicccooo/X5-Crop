"""Bind serialized native-Frame attempts to original registered lane facts."""

from dataclasses import fields, replace
from types import SimpleNamespace

from x5crop.domain import EvidenceState, WorkspaceExtent
from x5crop.detection.gate_checks import DetectionFailureFact
from x5crop.detection.photo_geometry.axis_layout import axis_interval
from x5crop.detection.photo_geometry.corridors import source_lane_box
from x5crop.detection.photo_geometry.measurement_model import PhotoBoundaryMeasurementSet
from x5crop.detection.photo_geometry.model import BoundaryAxis, BoundaryRole
from x5crop.detection.photo_geometry.observation_types import BoundaryEdgeObservation
from x5crop.detection.photo_geometry.source_geometry import SourceScanGeometry
from x5crop.detection.photo_geometry.template_common_output import CommonHOutput, CommonHOutputAuthority, common_h_fit_members
from x5crop.detection.photo_geometry.template_cross_model import CrossFitCompetition, CrossFitStatus, CrossRoleBinding, TemplateCrossInput
from x5crop.detection.photo_geometry.template_frame_width import SourceFrameWidthAuthority
from x5crop.detection.photo_geometry.template_measurement_plan import _bounds_for_lane
from x5crop.detection.photo_geometry.template_phase_model import PhaseFitResult, PhaseFitStatus, TemplatePhaseInput
from x5crop.detection.photo_geometry.template_photo_frame_collection import PhotoFrameCrossCollection
from x5crop.detection.photo_geometry.template_photo_frame_output import PhotoFrameOutputAttempt, PhotoFrameOutputPlan
from x5crop.detection.photo_geometry.template_placement import FormatPlacement, compose_format_placement
from x5crop.detection.photo_geometry.template_registration import CrossRegistrationWorkReceipt
from x5crop.detection.source_core import SourceLaneEvidence
from x5crop.report.read_models import typed_read_model
from x5crop.run_local_identity import source_identity_scope

from .photo_frame_output_validation import validate_photo_frame_output_replay


def read_photo_frame_output_records(lane, *, source_output_count, read_proof):
    """One common proof owns completed data; failed attempts retain their work."""
    if any(key not in lane for key in ("photo_frame_cross_attempt", "photo_frame_output_work")):
        raise ValueError("lane lost its native Frame attempt ledger")
    common = None if lane["common_h_output"] is None else read_proof(lane["common_h_output"], CommonHOutput)
    batch = None if common is None else common.photo_frame_cross
    raw_batch = lane["photo_frame_cross_attempt"]
    if batch is not None and raw_batch is not None:
        raise ValueError("native Frame collection has competing report owners")
    if raw_batch is not None:
        if common is not None:
            raise ValueError("global common output acquired a native Frame attempt")
        batch = read_proof(raw_batch, PhotoFrameCrossCollection)
    work = lane["photo_frame_output_work"]
    if work is None:
        if batch is not None and batch.complete:
            raise ValueError("complete native Frame collection lost its output attempt")
        return batch, None
    keys = {field.name for field in fields(PhotoFrameOutputAttempt)} - {"common_output", "authority"}
    if (not isinstance(work, dict) or set(work) != keys or batch is None or not batch.complete):
        raise ValueError("native Frame output work lost its complete original collection")
    authority = (None if lane["common_h_authority"] is None
                 else read_proof(lane["common_h_authority"], CommonHOutputAuthority))
    attempt = PhotoFrameOutputAttempt(**{
        **work,
        "plan": read_proof(work["plan"], PhotoFrameOutputPlan),
        "failure": None if work["failure"] is None else read_proof(work["failure"], DetectionFailureFact),
        "common_output": common,
        "authority": authority,
    })
    if attempt.plan.source_frame_count != source_output_count:
        raise ValueError("native Frame output changed the independently resolved whole-source count")
    return batch, attempt


def photo_frame_output_source(common, initial_source, *, source_output_count):
    """A complete whole-source native H proof may size only its own output."""
    if common is None or common.photo_frame_cross is None:
        return initial_source
    calibration = common.native_photo_height_calibration
    if calibration is not None:
        if (len(calibration.frame_scopes) != source_output_count
                or calibration.initial_source_geometry != initial_source):
            raise ValueError("native Frame output borrowed another source or incomplete height donor universe")
        return calibration.source_geometry
    if common.source_scan_geometry != initial_source:
        raise ValueError("native Frame output resized the source without independent height metrology")
    return initial_source


def validate_photo_frame_report(lane, production, measurement, *, layout, source_geometry,
                                source_output_count, read_proof):
    """Reconstruct the original context before replaying all physical owners."""
    batch, attempt = read_photo_frame_output_records(
        production, source_output_count=source_output_count, read_proof=read_proof)
    if any(lane[key] != production[key] for key in ("photo_frame_cross_attempt", "photo_frame_output_work")):
        raise ValueError("development native Frame work changed production facts")
    if batch is None:
        phase = read_proof(lane["phase_competition"], PhaseFitResult)
        cross = read_proof(lane["cross_competition"], CrossFitCompetition)
        if phase.status == PhaseFitStatus.RESOLVED and cross.status == CrossFitStatus.UNRESOLVED:
            inputs = read_proof(lane["phase_input"], TemplatePhaseInput)
            registration = read_proof(lane["cross_registration_work"], CrossRegistrationWorkReceipt)
            purposes = {row["query"]["purpose"] for row in measurement["queries"]
                        if row["query"]["lane_id"] == lane["lane_id"]}
            if (inputs.source_domain is not None and {"top_corridor", "bottom_corridor"} <= purposes
                    and (lane["placement_proposal"]["placement_id"] is None
                         or common_h_fit_members(cross, registration) is None)):
                raise ValueError("native Frame report omitted an applicable complete attempt ledger")
        return
    expected_compositions = 0 if attempt is None else attempt.composition_attempt_count
    started_peak = batch.work.started_peak_temporary_byte_bound
    if attempt is not None and (attempt.height_measurement_started or attempt.common_output is not None):
        started_peak = max(started_peak, attempt.plan.peak_temporary_byte_bound)
    if (lane["work"]["common_h_composition_count"] != expected_compositions
            or lane["work"]["peak_temporary_bytes"] < started_peak
            or production["peak_temporary_bytes"] < started_peak):
        raise ValueError("native Frame report dropped started output work or memory")
    phase = read_proof(lane["phase_competition"], PhaseFitResult)
    if phase.status != PhaseFitStatus.RESOLVED:
        raise ValueError("native Frame output borrowed an unresolved phase interpretation")
    source_rows = [item for item in measurement["source_lanes"] if item["domain"]["lane_id"] == lane["lane_id"]]
    if len(source_rows) != 1:
        raise ValueError("native Frame output lost its registered source lane")
    source_lane = read_proof({key: source_rows[0][key] for key in ("domain", "scan_canvas")}, SourceLaneEvidence)
    query_fields = {field.name for field in fields(PhotoBoundaryMeasurementSet)}
    queries = tuple(read_proof({key: row[key] for key in query_fields}, PhotoBoundaryMeasurementSet)
                    for row in measurement["queries"] if row["query"]["lane_id"] == lane["lane_id"])
    width_axis, height_axis = ((BoundaryAxis.X, BoundaryAxis.Y) if layout == "horizontal"
                               else (BoundaryAxis.Y, BoundaryAxis.X))
    box = source_lane_box(source_lane, layout)
    width, height = axis_interval(box, width_axis), axis_interval(box, height_axis)
    bounds, _ = _bounds_for_lane(source_lane.domain.work_box, len(queries) + 1, phase.template.count)
    bindings = tuple(read_proof(item, CrossRoleBinding) for item in lane["observations"]["registered_top_bottom_bindings"])
    prepared = SimpleNamespace(
        phase_competition=phase, phase_input=read_proof(lane["phase_input"], TemplatePhaseInput),
        cross_input=read_proof(lane["cross_input"], TemplateCrossInput),
        cross_competition=read_proof(lane["cross_competition"], CrossFitCompetition),
        cross_registration_work=read_proof(lane["cross_registration_work"], CrossRegistrationWorkReceipt),
        measurement_work=SimpleNamespace(peak_temporary_bytes=lane["measurement_work"]["peak_temporary_bytes"]),
        measurement_plan=SimpleNamespace(pixel_bounds=bounds), measurement_sets=queries,
        sequence_edges=tuple(read_proof(item, BoundaryEdgeObservation) for item in lane["observations"]["sequence_edges"]),
        source_frame_width_authority=read_proof(lane["source_frame_width_authority"], SourceFrameWidthAuthority),
        top_cross_bindings=tuple(binding for binding in bindings if binding.role == BoundaryRole.TOP),
        bottom_cross_bindings=tuple(binding for binding in bindings if binding.role == BoundaryRole.BOTTOM),
        output_slot_count=phase.template.count, width_axis=width_axis,
        width_authority_px=width, height_authority_px=height, lane=source_lane,
    )
    lattice = phase.global_lattice_authority
    if lattice is not None and lattice.state != EvidenceState.SUPPORTED:
        lattice = None
    outer = None
    if prepared.cross_competition.best is not None:
        try:
            with source_identity_scope():
                outer = compose_format_placement(lane_id=lane["lane_id"], frame_spec=source_geometry.frame_spec,
                    source_scan_geometry=source_geometry, sequence_fit=phase.best,
                    global_lattice_authority=lattice, cross_fit=prepared.cross_competition.best,
                    width_axis=width_axis, height_axis=height_axis, width_authority_px=width,
                    height_authority_px=height, template=phase.template)
        except ValueError:
            outer = None
    primary_id = lane["placement_proposal"]["placement_id"]
    if outer is not None:
        matches = [value for value in lane["placement_competition"]["placements"] if value["placement_id"] == primary_id]
        if len(matches) != 1:
            raise ValueError("native Frame output lost its original canonical outer placement")
        recorded_outer = read_proof(matches[0], FormatPlacement)
        outer = replace(outer, placement_id=recorded_outer.placement_id)
        if outer != recorded_outer:
            raise ValueError("native Frame output changed its independently reconstructed outer evidence")
    elif primary_id is not None:
        raise ValueError("native Frame output invented a canonical outer placement")
    validate_photo_frame_output_replay(prepared, batch, attempt,
        source_geometry=source_geometry, source_output_count=source_output_count,
        layout=layout, outer_placement=outer)
