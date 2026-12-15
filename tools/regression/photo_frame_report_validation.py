"""Bind serialized native-Frame attempts to original registered lane facts."""

from dataclasses import fields, replace
from types import SimpleNamespace

from x5crop.domain import EvidenceState, WorkspaceExtent
from x5crop.detection.evidence.content_occupancy_model import ContentOccupancyObservationSet
from x5crop.detection.gate_checks import DetectionFailureFact
from x5crop.detection.photo_geometry.axis_layout import axis_interval
from x5crop.detection.photo_geometry.corridors import source_lane_box
from x5crop.detection.photo_geometry.measurement_model import PhotoBoundaryMeasurementSet
from x5crop.detection.photo_geometry.line_observations import PhotoBoundaryObservation
from x5crop.detection.photo_geometry.model import BoundaryAxis, BoundaryRole, QueryPurpose
from x5crop.detection.photo_geometry.observation_types import BoundaryEdgeObservation
from x5crop.detection.photo_geometry.sequence_polarity_model import SequencePolarityProof
from x5crop.detection.photo_geometry.source_geometry import SourceScanGeometry
from x5crop.detection.photo_geometry.template_common_output import CommonHOutput, CommonHOutputAuthority, common_h_fit_members
from x5crop.detection.photo_geometry.template_cross_model import (
    CrossBoundaryFamilyUse, CrossBoundaryFamilyResolution, CrossFitCompetition,
    CrossFitStatus, CrossRoleBinding, TemplateCrossInput,
)
from x5crop.detection.photo_geometry.template_family_membership import MAXIMUM_MEMBERSHIP_VISITS
from x5crop.detection.photo_geometry.template_frame_width import SourceFrameWidthAuthority
from x5crop.detection.photo_geometry.template_measurement_plan import _bounds_for_lane, _query_intents
from x5crop.detection.photo_geometry.template_phase_model import PhaseFailureKind, PhaseFitResult, PhaseFitStatus, TemplatePhaseInput
from x5crop.detection.photo_geometry.template_phase_model import best_placement_lattice_authority
from x5crop.detection.photo_geometry.template_photo_frame_collection import (
    PhotoFrameCrossCollection, PhotoFrameCrossRegistrationStage, validate_photo_frame_following_membership,
    photo_frame_interpretation_scope,
    photo_frame_collection_required,
)
from x5crop.detection.photo_geometry.template_photo_frame_output import PhotoFrameOutputAttempt, PhotoFrameOutputPlan
from x5crop.detection.photo_geometry.native_support_connections import NativeSupportConnectionEvidence
from x5crop.detection.photo_geometry.template_placement import FormatPlacement, compose_format_placement
from x5crop.detection.photo_geometry.template_registration import (
    CrossRegistrationWorkReceipt, RegisteredCrossEvidence, project_cross_solver_bindings,
)
from x5crop.detection.photo_geometry.template_runtime_model import TemplateMeasurementWorkReceipt
from x5crop.detection.source_core import SourceLaneEvidence
from x5crop.report.read_models import typed_read_model
from x5crop.run_local_identity import source_identity_scope

from .photo_frame_output_validation import (
    validate_photo_frame_output_replay, validate_photo_frame_registration_replay,
)


def _read_photo_frame_collection(lane, read_proof):
    if any(key not in lane for key in ("common_h_output", "photo_frame_cross_attempt")):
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
    return common, batch


def read_photo_frame_registration_stage(lane, *, read_proof):
    """Read one chronological root; full raw replay needs the original lane."""
    if "photo_frame_registration_stage" not in lane:
        raise ValueError("lane lost its native Frame registration-stage ledger")
    _, batch = _read_photo_frame_collection(lane, read_proof)
    checkpoint_stage = None if batch is None else batch.early_registration_stage
    raw = lane["photo_frame_registration_stage"]
    if raw is not None and checkpoint_stage is not None:
        raise ValueError("native Frame registration stage has competing report owners")
    return checkpoint_stage if raw is None else read_proof(raw, PhotoFrameCrossRegistrationStage)


def validate_photo_frame_membership_initial_state(stage, membership):
    """Bind even an empty global search to its independently proved parent."""
    if membership is not None and membership.native_fit_prefix is not None:
        raise ValueError('global membership borrowed native Frame fit credit')
    if stage is not None:
        validate_photo_frame_following_membership(stage, membership)
    elif membership is not None and (
            membership.initial_visit_budget != MAXIMUM_MEMBERSHIP_VISITS
            or membership.initial_retained_scope_prefix_bytes != 0):
        raise ValueError("global membership changed its initial allowance without earlier native work")


def read_photo_frame_output_records(lane, *, source_output_count, read_proof):
    """One common proof owns completed data; failed attempts retain their work."""
    if "photo_frame_output_work" not in lane:
        raise ValueError("lane lost its native Frame attempt ledger")
    common, batch = _read_photo_frame_collection(lane, read_proof)
    read_photo_frame_registration_stage(lane, read_proof=read_proof)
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
    from x5crop.detection.photo_geometry.native_frame_contact_stage import NativeFrameContactStage

    attempt = PhotoFrameOutputAttempt(**{
        **work,
        "plan": read_proof(work["plan"], PhotoFrameOutputPlan),
        "failure": None if work["failure"] is None else read_proof(work["failure"], DetectionFailureFact),
        "support_connection_evidence": (None if work["support_connection_evidence"] is None else
            read_proof(work["support_connection_evidence"], NativeSupportConnectionEvidence)),
        "partial_contact_stage": (None if work["partial_contact_stage"] is None else
            read_proof(work["partial_contact_stage"], NativeFrameContactStage)),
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
    size_proof=common.native_photo_output_size_proof
    if size_proof is not None and (len(size_proof.frame_scope_ids)!=source_output_count
            or size_proof.physical_source_geometry!=initial_source):
        raise ValueError('native output-only size borrowed another source or incomplete Frame universe')
    if calibration is not None:
        if (len(calibration.frame_scopes) != source_output_count
                or calibration.initial_source_geometry != initial_source):
            raise ValueError("native Frame output borrowed another source or incomplete height donor universe")
        return calibration.source_geometry
    if common.source_scan_geometry != initial_source:
        raise ValueError("native Frame output resized the source without independent height metrology")
    return initial_source


def validate_photo_frame_report(lane, production, measurement, *, layout, source_geometry,
                                source_output_count, read_proof, native_contact_separator_reads=(), divider_ordinals=None,
                                common_phase_selection=None):
    """Reconstruct the original context before replaying all physical owners."""
    batch, attempt = read_photo_frame_output_records(
        production, source_output_count=source_output_count, read_proof=read_proof)
    stage = read_photo_frame_registration_stage(production, read_proof=read_proof)
    if any(key not in lane or lane[key] != production[key] for key in (
            "photo_frame_cross_attempt", "photo_frame_output_work", "photo_frame_registration_stage")):
        raise ValueError("development native Frame work changed production facts")
    phase = read_proof(lane["phase_competition"], PhaseFitResult)
    source_rows = [item for item in measurement["source_lanes"] if item["domain"]["lane_id"] == lane["lane_id"]]
    if len(source_rows) != 1:
        raise ValueError("native Frame output lost its registered source lane")
    source_lane = read_proof({key: source_rows[0][key] for key in ("domain", "scan_canvas")}, SourceLaneEvidence)
    query_fields = {field.name for field in fields(PhotoBoundaryMeasurementSet)}
    queries = tuple(read_proof({key: row[key] for key in query_fields}, PhotoBoundaryMeasurementSet)
                    for row in measurement["queries"] if row["query"]["lane_id"] == lane["lane_id"])
    if batch is not None and (material := batch.material_membership) is not None:
        original_sides = tuple(item for item in queries if item.query.purpose in
                               (QueryPurpose.CROSS_BASELINE, QueryPurpose.TOP_CORRIDOR, QueryPurpose.BOTTOM_CORRIDOR))
        if material.source_id != measurement["field"]["source_id"] or material.measurements != original_sides:
            raise ValueError("native Frame material proof changed its original source queries")
    scoped_source_id = scoped_occupancy = None
    if batch is not None:
        content = tuple(read_proof(row, ContentOccupancyObservationSet)
                        for row in measurement["content_occupancy"] if row["lane_id"] == lane["lane_id"])
        if len(content) > 1:
            raise ValueError('native Frame measurement has competing original occupied cells')
        scoped_occupancy = content[0] if content else None
        if (batch.scoped_texture is not None or batch.scoped_exterior is not None
                or batch.scoped_stock_front is not None):
            if scoped_occupancy is None or read_proof(
                    production['native_scoped_occupancy'], ContentOccupancyObservationSet) != scoped_occupancy:
                raise ValueError('scoped Frame measurement changed its original occupied cells')
        scoped_source_id = measurement["field"]["source_id"]
    width_axis, height_axis = ((BoundaryAxis.X, BoundaryAxis.Y) if layout == "horizontal"
                               else (BoundaryAxis.Y, BoundaryAxis.X))
    box = source_lane_box(source_lane, layout)
    width, height = axis_interval(box, width_axis), axis_interval(box, height_axis)
    # Compile the original logical-intent reserve; concrete query rows are a
    # separate pixel ledger and need not have the logical-intent count.
    original_source = read_proof(lane['source_scan_geometry'], SourceScanGeometry)
    logical_count = len(_query_intents(physical_identity=phase.template.template_id,
        frame_spec=original_source.frame_spec, count=phase.template.count)) + 1
    bounds, work_bounds = _bounds_for_lane(source_lane.domain.work_box, logical_count, phase.template.count)
    from .current_output_validation import read_current_output_records, read_current_cross_recovery_source
    capture, qualification = read_current_output_records(production, read_proof=read_proof)
    bindings = tuple(read_proof(item, CrossRoleBinding) for item in lane["observations"]["registered_top_bottom_bindings"])
    base_registration = (None if lane["base_cross_registration"] is None
                        else read_proof(lane["base_cross_registration"], RegisteredCrossEvidence))
    family_records = lane["observations"].get("cross_boundary_family_resolutions", ())
    if (lane["observations"].get("cross_anchor_competitions")
            or not isinstance(family_records, list)
            or any(not isinstance(item, dict)
                   or item.get("membership_parent_competition_ids")
                   for item in family_records)):
        raise ValueError("native Frame report carried a global alternative-anchor ledger")
    if (base_registration is not None
            and (base_registration.anchor_competitions
                 or any(item.membership_parent_competition_ids
                        for item in base_registration.family_resolutions))):
        raise ValueError("native Frame report carried a global alternative-anchor parent")
    prepared = SimpleNamespace(
        phase_competition=phase, phase_input=read_proof(lane["phase_input"], TemplatePhaseInput),
        cross_input=read_proof(lane["cross_input"], TemplateCrossInput),
        cross_competition=read_proof(lane["cross_competition"], CrossFitCompetition),
        cross_registration_work=read_proof(lane["cross_registration_work"], CrossRegistrationWorkReceipt),
        measurement_work=read_proof(lane["measurement_work"], TemplateMeasurementWorkReceipt),
        measurement_plan=SimpleNamespace(pixel_bounds=bounds, work_bounds=work_bounds), measurement_sets=queries,
        initial_cross_source_input=capture,
        initial_cross_source_input_work_bound=production['initial_cross_source_input_work_bound'],
        sequence_edges=tuple(read_proof(item, BoundaryEdgeObservation) for item in lane["observations"]["sequence_edges"]),
        source_frame_width_authority=read_proof(lane["source_frame_width_authority"], SourceFrameWidthAuthority),
        top_cross_bindings=tuple(binding for binding in bindings if binding.role == BoundaryRole.TOP),
        bottom_cross_bindings=tuple(binding for binding in bindings if binding.role == BoundaryRole.BOTTOM),
        raw_cross_observations=tuple(read_proof(item, PhotoBoundaryObservation)
            for item in lane['observations']['raw_top_bottom_lines']),
        cross_boundary_family_resolutions=tuple(read_proof(item, CrossBoundaryFamilyResolution)
            for item in lane['observations']['cross_boundary_family_resolutions']),
        output_slot_count=phase.template.count, width_axis=width_axis,
        width_authority_px=width, height_authority_px=height, lane=source_lane,
        source_scan_geometry=source_geometry,
        base_cross_registration=base_registration,
        photo_frame_registration_stage=stage,
        scoped_texture_source_id=scoped_source_id,
        scoped_texture_occupancy=scoped_occupancy,
        sequence_polarity_views=read_proof(production["sequence_polarity_views"], SequencePolarityProof)
            if batch is not None and production["sequence_polarity_views"] is not None else None,
    )
    validate_photo_frame_membership_initial_state(stage, prepared.cross_registration_work.membership)
    if stage is not None or batch is not None:
        from x5crop.detection.photo_geometry.template_runtime_model import template_pre_frame_peak_temporary_bytes
        if min(lane['work']['peak_temporary_bytes'], production['peak_temporary_bytes']) < template_pre_frame_peak_temporary_bytes(prepared):
            raise ValueError('native Frame report dropped its preceding historical memory peak')
    required_stage = _requires_early_registration(prepared)
    if required_stage != (stage is not None):
        raise ValueError("native Frame report changed its applicable pre-membership registration ledger")
    proposal = lane['placement_proposal']
    _, current = read_current_output_records(production, read_proof=read_proof)
    leader = None if current is None else current.leader_review
    # The original collection precedes the unselected Review recomposition.
    # Initial footprints and budgets are independently rebuilt in the summary.
    budget_states = ([item['state'] for item in proposal['direct_use_budget_assessments']] if leader is None
                     else [item.budget.value for item in leader.originals])
    native_budget_failed = (prepared.cross_competition.status == CrossFitStatus.RESOLVED
        and proposal['state'] == 'generated' and any(state != EvidenceState.SUPPORTED.value for state in budget_states))
    recovery_source = read_current_cross_recovery_source(production,
        source_output_count=source_output_count, read_proof=read_proof)
    from x5crop.detection.photo_geometry.template_current_output import signed_stock_windows_complete
    from .current_output_validation import read_current_output_records

    required_collection = not signed_stock_windows_complete(current, phase, prepared.cross_competition,
        source_output_count=source_output_count) and photo_frame_collection_required(
        phase, prepared.cross_competition, native_budget_failed=native_budget_failed,
        native_cross_incomplete=recovery_source is not None)
    if batch is None:
        if stage is not None:
            validate_photo_frame_registration_replay(prepared, stage)
            if min(lane["work"]["peak_temporary_bytes"], production["peak_temporary_bytes"]) < stage.work.started_peak_temporary_byte_bound:
                raise ValueError("native Frame report dropped started early registration memory")
        cross = prepared.cross_competition
        if required_collection:
            purposes = {item.query.purpose.value for item in queries}
            if (prepared.phase_input.source_domain is not None and {"top_corridor", "bottom_corridor"} <= purposes
                    and (phase.status == PhaseFitStatus.AMBIGUOUS
                         or lane["placement_proposal"]["placement_id"] is None
                         or common_h_fit_members(cross, prepared.cross_registration_work) is None)):
                raise ValueError("native Frame report omitted an applicable complete attempt ledger")
        return prepared
    if not required_collection:
        raise ValueError('native Frame collection has no unfinished original Cross, scope or native window budget')
    expected_compositions = 0 if attempt is None else attempt.composition_attempt_count
    started_peak = batch.work.started_peak_temporary_byte_bound
    if attempt is not None:
        started_peak = max(started_peak, attempt.plan.support_connection_peak_temporary_byte_bound)
    if attempt is not None and (attempt.height_measurement_started or attempt.output_size_measurement_started
                                or attempt.common_output is not None):
        started_peak = max(started_peak, attempt.plan.peak_temporary_byte_bound)
    if (lane["work"]["common_h_composition_count"] != expected_compositions
            or lane["work"]["peak_temporary_bytes"] < started_peak
            or production["peak_temporary_bytes"] < started_peak):
        raise ValueError("native Frame report dropped started output work or memory")
    if batch.interpretation_scope != photo_frame_interpretation_scope(phase):
        raise ValueError("native Frame output changed its original interpretation scope")
    common_phase_id = None if common_phase_selection is None else common_phase_selection.placement_id
    if phase.status != PhaseFitStatus.RESOLVED and production['selected_placement_id'] not in {None, common_phase_id}:
        raise ValueError("retained native Frame interpretation acquired canonical output authority")
    lattice = best_placement_lattice_authority(phase)
    outer = None
    if prepared.cross_competition.best is not None:
        try:
            with source_identity_scope():
                outer = compose_format_placement(lane_id=lane["lane_id"], frame_spec=source_geometry.frame_spec,
                    source_scan_geometry=source_geometry, sequence_fit=phase.best,
                    global_lattice_authority=lattice, cross_fit=prepared.cross_competition.best,
                    width_axis=width_axis, height_axis=height_axis, width_authority_px=width,
                    height_authority_px=height, template=phase.template,
                    terminal_stock_protections=prepared.phase_input.source_domain.terminal_stock_protections)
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
    from x5crop.detection.photo_geometry.native_stock_partition import NativeStockPartition

    stock = production.get("native_stock_partition")
    validate_photo_frame_output_replay(prepared, batch, attempt,
        source_geometry=recovery_source or source_geometry, source_output_count=source_output_count,
        layout=layout, outer_placement=outer,
        additional_retained_temporary_bytes=0 if qualification is None else qualification.pre_frame_retained_byte_bound,
        verify_scoped_exterior=True,
        native_stock_partition=None if stock is None else read_proof(stock, NativeStockPartition),
        native_contact_separator_reads=native_contact_separator_reads, divider_ordinals=divider_ordinals)
    return prepared


def _requires_early_registration(prepared):
    """The original canonical family condition, before membership augmentation."""
    phase, base = prepared.phase_competition, prepared.base_cross_registration
    if base is None:
        return False
    demoted = (phase.failure_kind == PhaseFailureKind.CROSS_SUPPORT_DOMAIN_UNAVAILABLE
               and phase.best is not None and phase.direct_role_binding_authority is not None)
    original_ids = (None if base.membership_receipt is None
                    else frozenset(base.membership_receipt.original_observation_ids))
    canonical = tuple(item for item in (*base.top_bindings, *base.bottom_bindings)
                      if original_ids is None or item.observation_id in original_ids)
    return ((photo_frame_interpretation_scope(phase) is not None or demoted)
        and base.registered_top_run_count <= prepared.cross_input.maximum_registered_runs_per_role
        and base.registered_bottom_run_count <= prepared.cross_input.maximum_registered_runs_per_role
        and len(project_cross_solver_bindings(canonical)) <= prepared.cross_input.maximum_fitted_observations
        and any(not item.membership_parent_ids
                and item.use == CrossBoundaryFamilyUse.CONDITIONAL_PROPOSAL
                and item.state == EvidenceState.UNAVAILABLE
                for item in base.family_resolutions))
