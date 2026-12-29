"""Bind the current primary's recorded proof to its actual report parents.

Compact reports replay the small frozen proof and its own output binding.
Development additionally verifies original registry coverage and the compiled
resource reserve. The compact verifier replays native/Grid bounds once; the
development reader reuses those verified facts and never selects a candidate.
"""

from dataclasses import replace

from x5crop.domain import Box, EvidenceState
from x5crop.detection.photo_geometry.source_geometry import SourceScanGeometry
from x5crop.detection.photo_geometry.template_current_output import (
    CurrentOutputQualification, CurrentOutputQualificationWork, InitialCrossSourceInput,
    _membership_plan, guarded_current_window_bounds, independent_cross_recovery_source, resolved_guarded_optical_intervals,
)
from x5crop.detection.photo_geometry.template_measurement_plan_model import MAX_WORK_UNITS
from x5crop.detection.photo_geometry.template_native_grid_association import (
    assess_native_grid_association, native_grid_bytes_bound, native_grid_relation_ordinals,
)
from x5crop.detection.photo_geometry.template_output_qualification import (
    PhaseOutputGeometryFacts, PhaseMemberCrossInput, PhaseMemberCrossCompetition,
    output_qualification_bytes_bound, output_qualification_work_bound,
)
from x5crop.detection.photo_geometry.template_phase_admission import (
    assess_phase_member_admission, admission_proof_bytes_bound,
)
from x5crop.detection.photo_geometry.template_scan_sequence import scan_end_cost, scan_end_selection
from x5crop.detection.photo_geometry.template_registration import (
    membership_projection_coverage, local_cross_refinements_closed,
)
from x5crop.detection.photo_geometry.template_raster_axis_coverage import (
    raster_axis_coverage_bounds, scanner_stock_axis_input,
)
from x5crop.detection.photo_geometry.template_runtime_model import (
    current_output_parent_live_temporary_bytes, photo_frame_post_gate_retained_byte_bound,
    template_placement_peak_temporary_bytes,
)
from x5crop.report.read_models import typed_read_model


def read_current_output_records(lane, *, read_proof):
    required = ('initial_cross_source_input', 'initial_cross_source_input_work_bound',
                'primary_output_qualification', 'primary_output_qualification_work')
    if any(name not in lane for name in required):
        raise ValueError('lane lost its current primary geometry or paid input facts')
    capture_raw = lane['initial_cross_source_input']
    capture = None if capture_raw is None else read_proof(capture_raw, InitialCrossSourceInput)
    qualification_raw = lane['primary_output_qualification']
    qualification = (None if qualification_raw is None else
                     read_proof(qualification_raw, CurrentOutputQualification))
    work_raw = lane['primary_output_qualification_work']
    work = None if work_raw is None else read_proof(work_raw, CurrentOutputQualificationWork)
    capture_work = lane['initial_cross_source_input_work_bound']
    if (type(capture_work) is not int or capture_work < 0
            or capture is None and capture_work not in (0, 32)
            or capture is not None and capture_work != capture.work_bound
            or (None if qualification is None else qualification.work) != work
            or work is not None and (work.input_capture_work_bound != capture_work
                or work.maximum_work_units > MAX_WORK_UNITS)):
        raise ValueError('current primary geometry changed its actual input or own paid work')
    return capture, qualification


def read_current_cross_recovery_source(lane, *, source_output_count, read_proof):
    capture, qualification = read_current_output_records(lane, read_proof=read_proof)
    return independent_cross_recovery_source(qualification, capture,
        source_output_count=source_output_count)


def validate_current_output_geometry(lane, *, reconciliation, output_authority_supported, source_id, read_proof,
                                     common_phase_selected=False, optical_window=None, terminal_stock=None,
                                     source_extent=None, pixel_bounds=None, divider_ordinals=None, measurement=None,
                                     resolved_count=None):
    capture, qualification = read_current_output_records(lane, read_proof=read_proof)
    source = read_proof(lane['source_scan_geometry'], SourceScanGeometry)
    if capture is not None and (
            capture.source_geometry.frame_spec != source.frame_spec
            or capture.source_geometry.scale_authority != source.scale_authority
            or capture.source_geometry.width_state != source.width_state):
        raise ValueError('current primary input borrowed another source W or scan-window authority')
    common = lane['common_h_output']
    ordinary_selected = (not common_phase_selected and lane['selected_placement_id'] is not None
        and (common is None or lane['selected_placement_id'] != common['placement_id']))
    if output_authority_supported and ordinary_selected and (
            qualification is None or qualification.geometry_state != EvidenceState.SUPPORTED):
        raise ValueError('ordinary output authority lacks its independently qualified geometry')
    if qualification is None:
        return
    proposal = lane['placement_proposal']
    if (qualification.lane_id != lane['lane_id']
            or qualification.proposal_placement_id != proposal['placement_id']
            or list(qualification.proposal_geometry_ids)
                != [output['geometry_id'] for output in proposal['output_footprints']]
            or qualification.work.peak_temporary_byte_bound > lane['peak_temporary_bytes']):
        raise ValueError('current primary geometry borrowed a different proposal or output set')
    evidence = qualification.evidence
    stock = qualification.scanner_stock_attempt
    rim = qualification.inferred_rim_review
    leader = qualification.leader_review
    if leader is not None:
        measured = (lane.get('guarded_raster_ordinals') or {}).get('measured_leader')
        if typed_read_model(leader.guarded) != measured:
            raise ValueError('leader Review changed the registered film partition')
    window = qualification.long_window_review
    balanced = leader is not None or window is not None and window.balanced
    if any(o.get('balanced_review_width', False) != balanced for o in proposal['output_footprints']):
        raise ValueError('long-axis Review changed its complete primary positioning')
    if qualification.work.long_window_work_bound and (
            lane['selected_placement_id'] is not None or lane['phase_status'] != 'ambiguous'
            or lane['common_phase_selection'] is not None or lane['fixed_window_center_review'] is None
            or lane['global_common_size_recovery'] is not None or lane['runner_up_placement_id'] is None
            or window is not None and window.runner.placement_id != lane['runner_up_placement_id']):
        raise ValueError('long-axis Review lost its own runner or acquired selection authority')
    if qualification.work.leader_work_bound and (
            lane['selected_placement_id'] is not None or lane['phase_status'] != 'ambiguous'
            or common is not None or lane['common_phase_selection'] is not None
            or lane['fixed_window_center_review'] is None or lane['global_common_size_recovery'] is not None
            or leader is not None and leader.source_id != source_id):
        raise ValueError('leader Review changed source or acquired selection authority')
    if qualification.work.inferred_rim_work_bound and (
            lane['selected_placement_id'] is not None or lane['phase_status'] != 'ambiguous'
            or common is None or common['photo_frame_cross'] is None
            or lane['fixed_window_center_review'] is None or lane['global_common_size_recovery'] is not None
            or rim is not None and any(group.source.source_id != source_id or group.source.source_extent != source_extent
                                       for group in rim.measurement.peak_source_groups)):
        raise ValueError('inferred short-edge Review lost its source or acquired selection authority')
    if stock is not None:
        from .native_scanner_stock_validation import validate_scanner_stock_attempt

        if (capture is None or reconciliation is None or reconciliation.lane_ids != (lane['lane_id'],)
                or lane['photo_frame_output_work'] is not None or common is not None):
            raise ValueError('scanner stock did not use the original single-source recovery path')
        validate_scanner_stock_attempt(stock, lane, terminal_stock, source_extent, pixel_bounds,
            source_id=source_id, read_proof=read_proof, divider_ordinals=divider_ordinals)
    if evidence is None:
        return
    if evidence.scan_end_selection is not None:
        from x5crop.detection.photo_geometry.template_phase_membership import PhaseCompetitionScope
        from .native_divider_ordinal_validation import _read_source_inputs

        domain = evidence.admission.source_domain
        if (measurement is None or divider_ordinals is None or domain is None
                or domain.native_ordinal_roles != divider_ordinals.roles
                or lane['phase_status'] != 'resolved' or lane['cross_status'] != 'resolved'
                or evidence.admission != assess_phase_member_admission(evidence.phase.best, evidence.phase.best,
                    holder_span_px=evidence.admission.holder_span_px, source_domain=domain)):
            raise ValueError('scan-end qualification lost its original domain or actual fitted sequence')
        scopes = tuple(read_proof(row, PhaseCompetitionScope) for row in lane['phase_competition_scopes'])
        _, _, edges, _, _, _ = _read_source_inputs(lane, measurement, read_proof=read_proof)
        if (not any(s.scope_id == lane['current_competition_scope_id']
                    and s.holder_span_px == evidence.admission.holder_span_px for s in scopes)
                or evidence.scan_end_selection != scan_end_selection(
                    scopes, lane['current_competition_scope_id'], evidence.phase.best, domain, edges)):
            raise ValueError('scan-end qualification changed the complete physical competition')
    if evidence.raster_axis_coverage is not None and lane['phase_status'] != 'resolved':
        raise ValueError('whole-axis geometry requires the independently selected photo sequence')
    if evidence.raster_axis_coverage is not None and evidence.raster_axis_coverage.scanner_stock is not None:
        _validate_scanner_stock_original_crop(evidence)
    if evidence.optical_ordinal_protection is not None and (
            evidence.optical_ordinal_protection!=optical_window or lane['phase_status']!='resolved'):
        raise ValueError('whole short-axis output lost its original terminal and divider measurements')
    optical = evidence.measured_optical_windows
    if optical is not None:
        clipped = None if divider_ordinals is None else divider_ordinals.clipped_optical
        if (clipped is None or lane['phase_status'] != 'resolved'
                or (optical.source_id, optical.lane_id, optical.query_id, optical.width_axis, optical.intervals) != (
                    source_id, divider_ordinals.lane_id, divider_ordinals.query_id,
                    divider_ordinals.width_axis, clipped.photo_intervals)
                or optical.native_aperture_intervals != clipped.required_native_aperture_positions(evidence.phase.best)):
            raise ValueError('optical windows borrowed another original source compartment measurement')
        _validate_measured_optical_crop(evidence)
    if evidence.guarded_optical_intervals:
        from .native_optical_compartment_validation import read_optical_topology
        from x5crop.detection.photo_geometry.template_phase_model import SourceFrameWidthTopologyAssessment

        guarded = divider_ordinals
        if evidence.optical_adjacency is not None:
            from x5crop.detection.photo_geometry.native_literal_stock import literal_stock_partition
            optical = read_optical_topology(lane, read_proof)
            if ((optical is None) == (divider_ordinals is None)
                    or optical is None and literal_stock_partition(divider_ordinals) is None
                    or evidence.optical_adjacency != read_proof(
                    lane["source_frame_width_topology_assessment"], SourceFrameWidthTopologyAssessment)):
                raise ValueError("signed optical output changed its source adjacency")
            guarded = optical or divider_ordinals
        expected = resolved_guarded_optical_intervals(guarded, evidence.phase,
            evidence.cross_context.competition, evidence.placement, reconciliation,
            phase_resolved=lane['phase_status'] == 'resolved', optical_adjacency=evidence.optical_adjacency)
        if (guarded is None or guarded.source_id != source_id or source_extent is None
                or (evidence.guarded_optical_intervals, evidence.guarded_scene_aperture_faces) != expected
                or any(output.source_extent != source_extent or output.sampling_authority_box
                       != Box(0, 0, source_extent.width, source_extent.height) for output in evidence.outputs)):
            raise ValueError('guarded current output changed its complete original source protection')
        _validate_measured_optical_crop(evidence)
    if evidence.optical_attempt is not None:
        from .native_optical_compartment_validation import validate_optical_compartment_attempt

        if lane['phase_status'] != 'resolved' or not evidence.outputs:
            raise ValueError('optical protection requires its independently selected photo sequence')
        validate_optical_compartment_attempt(evidence.optical_attempt, lane, evidence.outputs[0].source_extent,
                                             source_id=source_id, read_proof=read_proof)
    if evidence.scoped_optical_attempt is not None:
        from .native_scoped_optical_validation import validate_scoped_optical_attempt

        work = evidence.scoped_optical_attempt.work
        if (work.source_id != source_id or pixel_bounds is None
                or work.maximum_temporary_bytes != pixel_bounds.max_peak_temporary_bytes
                or work.available_value_visits > pixel_bounds.max_pixel_queries):
            raise ValueError('scoped optical proof changed the original lane budget')
        validate_scoped_optical_attempt(evidence, divider_ordinals, lane, read_proof=read_proof)
        from .native_scoped_optical_validation import replay_neighboring_content

        if replay_neighboring_content(qualification, lane, resolved_count, read_proof) is not None:
            _validate_measured_optical_crop(evidence)
    alignment = lane['template_alignment']
    context = evidence.cross_context
    competition = context.competition
    best = competition.best
    if (capture is None or context.initial_source_scan_geometry != capture.source_geometry
            or context.source_scan_geometry != source
            or evidence.source_reconciliation != reconciliation
            or typed_read_model(evidence.outputs) != proposal['output_footprints']
            or typed_read_model(evidence.budgets) != proposal['direct_use_budget_assessments']
            or typed_read_model(evidence.width) != lane['source_frame_width_authority']
            or not lane['retained_adjacency_assessments']
            or typed_read_model(evidence.adjacency) != lane['retained_adjacency_assessments'][0]
            or competition.status.value != lane['cross_status']
            or (None if competition.failure_kind is None else competition.failure_kind.value)
                != lane['cross_failure_kind']
            or typed_read_model(competition.aperture_aspect_ratio_authority)
                != lane['aperture_aspect_ratio_authority']
            or best is None
            or typed_read_model(best.longitudinal_projection_authority)
                != lane['cross_longitudinal_projection_authority']
            or best.line_projection_basis.value != lane['cross_line_projection_basis']
            or best.height_projection_basis.value != lane['cross_height_projection_basis']
            or (None if best.height_inference_basis is None else best.height_inference_basis.value)
                != lane['cross_height_inference_basis']):
        raise ValueError('current primary geometry changed its produced source, Cross or output parents')
    for name in ('global_lattice_authority', 'calibrated_nominal_grid_evidence',
                 'adjacency_observation_coverage', 'adjacency_continuity_observations',
                 'direct_role_binding_authority', 'outer_frame_observation_authority'):
        if typed_read_model(getattr(evidence.phase, name)) != alignment[name]:
            raise ValueError('current primary geometry borrowed different final phase facts')
    direct_regions = [
        {'observation_id': str(binding.observation_id), 'role': binding.role.value,
         'independent_support_region_count': binding.independent_support_region_count,
         'photo_domain_support': typed_read_model(binding.photo_domain_support)}
        for binding in best.direct_bindings
    ]
    if direct_regions != lane['cross_direct_support_regions']:
        raise ValueError('current primary geometry changed its actual direct Cross bindings')
    if evidence.native_grid is not None and evidence.native_grid != assess_native_grid_association(
            evidence.phase, evidence.width):
        raise ValueError('current primary native/Grid bounds do not reproduce their actual physical inputs')


def _validate_scanner_stock_original_crop(evidence):
    from x5crop.detection.photo_geometry.template_feasible_geometry import project_format_placement
    from x5crop.detection.photo_geometry.template_output import _output_footprint_from_geometry, joint_placement_envelope
    from x5crop.run_local_identity import source_identity_scope

    placement = evidence.placement
    saved = evidence.raster_axis_coverage.scanner_stock
    with source_identity_scope():
        projection = project_format_placement(placement)
        originals = tuple(_output_footprint_from_geometry(placement, projection, frame=frame,
            envelope=joint_placement_envelope(placement, projection, frame.lane_ordinal),
            source_extent=output.source_extent, authority=output.sampling_authority_box,
            authority_profile_id=output.authority_profile_id)
            for frame, output in zip(placement.frames, evidence.outputs, strict=True))
    if scanner_stock_axis_input(originals, saved.measured_photo_limits, placement.width_axis,
                               shared_contacts=saved.shared_contacts, separations=saved.separations) != saved:
        raise ValueError('scanner stock changed its original long-axis crop requirements')


def _validate_measured_optical_crop(evidence):
    from x5crop.detection.photo_geometry.template_feasible_geometry import project_format_placement
    from x5crop.detection.photo_geometry.template_output import _output_footprint_from_geometry, joint_placement_envelope
    from x5crop.run_local_identity import source_identity_scope

    optical = evidence.measured_optical_windows
    placement = evidence.placement
    original = evidence.optical_original_outputs or evidence.outputs
    projection_id = original[0].envelope.projection_id if optical is None else optical.projection.projection_id
    with source_identity_scope():
        projection = replace(project_format_placement(placement), projection_id=projection_id)
        if optical is not None and projection != optical.projection:
            raise ValueError('optical windows changed the original joint fit states')
        rebuilt = tuple(replace(_output_footprint_from_geometry(placement, projection, frame=frame,
            envelope=joint_placement_envelope(placement, projection, frame.lane_ordinal),
            source_extent=saved.source_extent, authority=saved.sampling_authority_box,
            authority_profile_id=saved.authority_profile_id), geometry_id=saved.geometry_id)
            for frame, saved in zip(placement.frames, original, strict=True))
    if rebuilt != original:
        raise ValueError('optical windows changed their original placement requirements')


def validate_current_output_context(lane, production, prepared, *, layout, read_proof, source_id, resolved_count=None):
    """Replay actual registry/fees, retaining the recorded native/Grid result."""
    for name in ('initial_cross_source_input', 'initial_cross_source_input_work_bound',
                 'primary_output_qualification'):
        if name not in lane or lane[name] != production[name]:
            raise ValueError('development current primary geometry changed production facts')
    work_raw = lane['work'].get('primary_output_qualification_work')
    if work_raw != production['primary_output_qualification_work']:
        raise ValueError('development current primary geometry changed its complete work receipt')
    capture, qualification = read_current_output_records(production, read_proof=read_proof)
    if production.get("raster_exterior") is not None:
        from x5crop.detection.photo_geometry.native_raster_exterior import RasterExteriorRead, raster_exterior_reserve
        from x5crop.detection.photo_geometry.template_photo_frame_collection import PhotoFrameCrossCollection

        exterior = read_proof(production["raster_exterior"], RasterExteriorRead)
        raw_frame = production["photo_frame_cross_attempt"]
        frame = None if raw_frame is None else read_proof(raw_frame, PhotoFrameCrossCollection)
        live = production["complete_phase_live_bytes"]
        peak = 0 if live is None else live + production["complete_phase_output"]["peak_temporary_bytes"]
        if qualification is None or production["photo_frame_output_work"] is not None:
            raise ValueError("raster exterior cannot bypass earlier native source work")
        common = None
        if production["common_h_output"] is not None:
            from x5crop.detection.photo_geometry.template_common_output import CommonHOutput

            common = read_proof(production["common_h_output"], CommonHOutput)
            if (production["global_common_size_recovery"] is not None or production["phase_status"] != "resolved"
                    or (production["common_h_authority"] or {}).get("state") != "supported"):
                raise ValueError("scanner margin requires the original resolved aperture authority")
        expected = raster_exterior_reserve(exterior.plan, prepared, qualification, frame, peak, common=common)
        if expected is None or (exterior.available_visits, exterior.live_bytes, exterior.maximum_bytes) != (
                expected.available_visits, expected.live_bytes, expected.maximum_bytes):
            raise ValueError("raster exterior changed its original source pool")
    result = None
    if (qualification is not None and qualification.evidence is not None
            and qualification.evidence.scoped_optical_attempt is not None):
        from .native_scoped_optical_validation import replay_neighboring_content

        result = replay_neighboring_content(qualification, production, resolved_count, read_proof)
    if (lane.get('preceding_content') != (None if result is None else typed_read_model(result.preceding_content))
            or result is not None and typed_read_model(result.facts) != lane['content_veto_facts']):
        raise ValueError('original first-photo clearance or final content veto changed')
    if qualification is None:
        return
    work = qualification.work
    if work.long_window_work_bound:
        from x5crop.detection.photo_geometry.output_model import OutputFootprint
        from x5crop.detection.photo_geometry.review_long_window import reconcile_long_windows
        from x5crop.detection.photo_geometry.template_placement import FormatPlacement

        placements = {p['placement_id']: p for p in lane['placement_competition']['placements']}
        primary = production['fixed_window_center_review']['parent_placement']
        runner_id = production['runner_up_placement_id']
        window = qualification.long_window_review
        if (placements.get(primary['placement_id']) != primary or runner_id not in placements
                or window is not None and typed_read_model(window.runner) != placements[runner_id]):
            raise ValueError('long-axis Review changed a competing placement')
        if window is None:
            runner = read_proof(placements[runner_id], FormatPlacement)
            parent = read_proof(primary, FormatPlacement)
            original = tuple(read_proof(o, OutputFootprint) for o in production['placement_proposal']['output_footprints'])
            alternate = next(p for p in production['alternative_placement_proposals'] if p['placement_id'] == runner_id)
            other = tuple(read_proof(o, OutputFootprint) for o in alternate['output_footprints'])
            if reconcile_long_windows(parent, original, runner, other) is not None:
                raise ValueError('long-axis Review omitted the actual protected window')
    if work.leader_work_bound:
        from x5crop.detection.photo_geometry.native_leader_review import leader_cost, leader_input, protect_leading_sequence
        from x5crop.detection.photo_geometry.observation_types import SeparatorBandObservation
        from x5crop.detection.photo_geometry.output_model import OutputFootprint
        from x5crop.detection.photo_geometry.template_placement import FormatPlacement

        parent = read_proof(production['fixed_window_center_review']['parent_placement'], FormatPlacement)
        bands = tuple(read_proof(r, SeparatorBandObservation) for r in lane['observations']['raw_material_bands'])
        transitions = {str(t.transition_id): t for m in prepared.phase_input.sequence_measurement_sets
                       for t in m.cross_height_transitions}
        leader = qualification.leader_review
        # A retained summary has already been matched against the original
        # partition. Rebuild that parent here only to test an omitted proposal.
        guarded = None if leader is None else leader.guarded
        if leader is None and (production.get('guarded_raster_ordinals') or {}).get('measured_leader') is not None:
            from x5crop.detection.photo_geometry.native_raster_guarded_partition import GuardedRasterOrdinalEvidence
            guarded = read_proof(production['guarded_raster_ordinals'], GuardedRasterOrdinalEvidence).measured_leader
        original = leader_input(prepared, source_id, bands, transitions, guarded=guarded)
        if (parent.sequence_fit != prepared.phase_competition.best or parent.cross_fit != prepared.cross_competition.best
                or leader is not None and original != replace(leader, originals=())):
            raise ValueError('leader Review changed its primary or original registered bands')
        if leader is None:
            outputs = tuple(read_proof(r, OutputFootprint) for r in production['placement_proposal']['output_footprints'])
            units = leader_cost(len(prepared.phase_input.sequence_measurement_sets),
                                len(bands), outputs)[0]
            if (units != work.leader_work_bound
                    or original is not None and protect_leading_sequence(parent, outputs, original) is not None):
                raise ValueError('leader Review changed work or omitted a measured end')
    if work.inferred_rim_work_bound:
        from x5crop.detection.photo_geometry.native_inferred_rim import (
            inferred_rim_purpose, measure_inferred_rim, rim_cost,
        )
        from x5crop.detection.photo_geometry.output_model import OutputFootprint
        from x5crop.detection.photo_geometry.template_common_output import CommonHOutput

        common = read_proof(production['common_h_output'], CommonHOutput)
        parent = common.outer_placement
        if (parent is None or parent.sequence_fit != prepared.phase_competition.best
                or parent.cross_fit != prepared.cross_competition.best):
            raise ValueError('inferred rim Review borrowed a different phase or Cross')
        original = tuple(item for item in prepared.measurement_sets
                         if item.query.purpose == inferred_rim_purpose(parent))
        rim = qualification.inferred_rim_review
        if len(original) != 1 or rim is not None and original[0] != rim.measurement:
            raise ValueError('inferred rim Review changed its original short-axis query')
        if rim is None:
            outputs = tuple(read_proof(row, OutputFootprint) for row in production['placement_proposal']['output_footprints'])
            groups = original[0].peak_source_groups
            if (rim_cost(original[0], outputs)[0] != work.inferred_rim_work_bound
                    or groups and measure_inferred_rim(parent, common.photo_frame_cross.frame_scopes, outputs,
                                                      original[0], groups[0].source.source_id) is not None):
                raise ValueError('inferred rim Review omitted registered protection or changed its work')
    reserve = prepared.measurement_plan.work_bounds.primary_output_qualification_work_units
    available = max(0, prepared.measurement_plan.pixel_bounds.max_peak_temporary_bytes
                    - current_output_parent_live_temporary_bytes(prepared))
    scanner = qualification.scanner_stock_attempt
    if scanner is not None:
        from x5crop.detection.photo_geometry.template_current_output import current_source_compartment_budget
        from x5crop.detection.photo_geometry.template_photo_frame_collection import PhotoFrameCrossCollection

        receipt = scanner.work
        raw_frame = production['photo_frame_cross_attempt']
        frame = None if raw_frame is None else read_proof(raw_frame, PhotoFrameCrossCollection)
        early_live = qualification.pre_frame_retained_byte_bound
        expected = current_source_compartment_budget(prepared, frame, receipt.source_id,
            retained_primary_bytes=early_live)
        if (receipt.available_value_visits != expected.available_value_visits
                or receipt.persistent_input_bytes != expected.persistent_input_bytes
                or receipt.maximum_temporary_bytes != expected.maximum_temporary_bytes):
            raise ValueError('scanner stock changed the remaining source allowance after Frame')
        if scanner.proof.photo_limits:
            available = max(0, available - photo_frame_post_gate_retained_byte_bound(frame, None) - receipt.retained_bytes)
    if (work.maximum_work_units != reserve or work.maximum_temporary_bytes != available
            or min(lane['work']['peak_temporary_bytes'], production['peak_temporary_bytes'])
                < template_placement_peak_temporary_bytes(prepared, current_output_qualification=qualification)):
        raise ValueError('current primary geometry changed its original compiled work or live allocation reserve')
    if capture is not None and (
            prepared.cross_input.fixed_height_px != capture.source_geometry.height_state.extent_projection_px()
            or prepared.cross_input.canonical_fixed_height_px
                != capture.source_geometry.height_state.extent_projection_px().center):
        raise ValueError('current primary Cross input fed back its selected H')
    evidence = qualification.evidence
    if evidence is None:
        return
    measured_optical = evidence.optical_attempt or evidence.scoped_optical_attempt
    if measured_optical is not None:
        from x5crop.detection.photo_geometry.template_current_output import current_source_compartment_budget
        from x5crop.detection.photo_geometry.template_photo_frame_collection import (
            PhotoFrameCrossCollection, PhotoFrameCrossFailureKind,
        )

        receipt = measured_optical.work
        raw_frame = production['photo_frame_cross_attempt']
        frame = None if raw_frame is None else read_proof(raw_frame, PhotoFrameCrossCollection)
        expected = current_source_compartment_budget(prepared, frame, receipt.source_id,
            retained_primary_bytes=qualification.work.retained_byte_bound)
        if (evidence.optical_attempt is not None and frame is not None
                and frame.failure_kind != PhotoFrameCrossFailureKind.NATIVE_DOMAINS_UNAVAILABLE
                or receipt.available_value_visits != expected.available_value_visits
                or receipt.persistent_input_bytes != expected.persistent_input_bytes
                or receipt.maximum_temporary_bytes != expected.maximum_temporary_bytes):
            raise ValueError('optical protection changed its remaining source allowance')
    if (evidence.optical_original_outputs and evidence.measured_optical_windows is None
            and not evidence.guarded_optical_intervals):
        from x5crop.detection.photo_geometry.template_feasible_geometry import project_format_placement
        from x5crop.detection.photo_geometry.template_output import output_footprint_from_template_placement
        from x5crop.run_local_identity import source_identity_scope

        with source_identity_scope():
            original = project_format_placement(evidence.placement)
            rebuilt = tuple(output_footprint_from_template_placement(evidence.placement, original,
                lane=prepared.lane, lane_ordinal=ordinal, layout=layout)
                for ordinal in range(1, evidence.placement.output_slot_count + 1))
        rebound = tuple(replace(output, geometry_id=saved.geometry_id)
                        for output, saved in zip(rebuilt, evidence.optical_original_outputs, strict=True))
        if rebound != evidence.optical_original_outputs:
            raise ValueError('optical protection changed the original placement requirements')
    phase = prepared.phase_competition
    cross = prepared.cross_competition
    inputs = prepared.cross_input
    registration = prepared.cross_registration_work
    membership = registration.membership
    context = evidence.cross_context
    expected_input = PhaseMemberCrossInput(inputs.template, inputs.fixed_height_px,
        inputs.canonical_fixed_height_px, inputs.longitudinal_support_domain_groups_px,
        inputs.photo_support_role_observation_ids, inputs.stock_cross_traces, inputs.scan_rail_witness)
    expected_competition = PhaseMemberCrossCompetition(cross.status, cross.best, cross.runner_up,
        cross.receipt, cross.failure_kind, cross.aperture_aspect_ratio_authority)
    coverage = membership_projection_coverage(membership, prepared.raw_cross_observations,
        (*inputs.top_bindings, *inputs.bottom_bindings))
    if (evidence.phase != PhaseOutputGeometryFacts.from_phase(phase)
            or context.cross_input != expected_input or context.competition != expected_competition
            or context.membership_state != (None if membership is None else membership.state)
            or context.membership_scope_states != (() if membership is None else
                tuple(scope.state for scope in membership.scopes))
            or context.membership_projection_complete != (coverage is not None)
            or context.local_refinements_closed != local_cross_refinements_closed(registration)
            or context.solver_top_observation_ids != tuple(binding.observation_id for binding in inputs.top_bindings)
            or context.solver_bottom_observation_ids != tuple(binding.observation_id for binding in inputs.bottom_bindings)
            or context.registration_observation_ids != tuple(item.observation_id for item in prepared.raw_cross_observations)
            or context.photo_domain_support_work != registration.photo_domain_support_work
            or evidence.admission != assess_phase_member_admission(phase.best, phase.best,
                holder_span_px=prepared.phase_input.holder_span_px, source_domain=prepared.phase_input.source_domain)):
        raise ValueError('current primary geometry changed its full registry, admission or actual phase/Cross inputs')
    roles = len(phase.best.role_bindings)
    base_planning = output_qualification_work_bound(roles)
    raster_bytes = 0
    scan_visits, scan_bytes = scan_end_cost(phase.competition_scopes, prepared.phase_input)
    if scan_visits:
        selected = None
        if phase.status.value == 'resolved' and cross.status.value == 'resolved' and evidence.source_reconciliation.lane_ids == (
                evidence.placement.lane_id,):
            selected = scan_end_selection(phase.competition_scopes, phase.current_competition_scope_id,
                                          phase.best, prepared.phase_input.source_domain, prepared.phase_input.observations)
        if selected != evidence.scan_end_selection:
            raise ValueError('scan-end qualification did not retain every original phase record')
        base_planning += scan_visits
    if evidence.raster_axis_coverage is not None:
        if (phase.status.value != 'resolved'
                or evidence.raster_axis_coverage.source_extent != prepared.phase_input.source_domain.source_extent):
            raise ValueError('whole-axis geometry borrowed another phase or raster')
        raster_visits, raster_bytes = raster_axis_coverage_bounds(
            evidence.placement, scanner_stock=evidence.raster_axis_coverage.scanner_stock)
        base_planning += raster_visits
    raster_bytes += scan_bytes
    plan = _membership_plan(prepared,
        maximum_work_units=max(0, reserve-work.input_capture_work_bound-base_planning),
        maximum_temporary_bytes=max(0, available-raster_bytes))
    grid_bytes = 0 if evidence.native_grid is None else native_grid_bytes_bound(roles)
    check_bytes = output_qualification_bytes_bound(roles)
    retained = admission_proof_bytes_bound(roles) + plan.context_bytes + grid_bytes + check_bytes + raster_bytes
    peak = max(plan.peak_bytes+raster_bytes, retained + max(grid_bytes, check_bytes))
    optical = evidence.measured_optical_windows
    optical_visits, optical_bytes = (0, 0) if optical is None else optical.work_bounds
    if evidence.guarded_optical_intervals:
        required = (work.input_capture_work_bound + base_planning + plan.planning_work + plan.work
                    + work.admission_check_work_bound + work.native_grid_projection_work_bound
                    + 2 * len(native_grid_relation_ordinals(phase.best)) + work.geometry_check_work_bound)
        optical_visits, optical_bytes, recheck = guarded_current_window_bounds(
            evidence.optical_original_outputs or evidence.outputs, evidence.optical_adjacency,
            evidence.placement, reserve - required, available - peak)
        if evidence.signed_seam_checked != recheck:
            raise ValueError('signed stock seam check changed its admission within the original reserve')
    if (not plan.admitted or work.planning_work_bound != base_planning+plan.planning_work + optical_visits
            or work.membership_check_work_bound != plan.work
            or work.retained_byte_bound != retained + optical_bytes or work.peak_temporary_byte_bound != peak + optical_bytes):
        raise ValueError('current primary geometry changed its complete metadata work or live proof bodies')
