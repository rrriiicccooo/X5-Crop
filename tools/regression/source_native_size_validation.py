"""Replay independent output sizing while preserving the original physical universe."""

from dataclasses import replace
from types import SimpleNamespace

from x5crop.domain import EvidenceState
from x5crop.detection.photo_geometry.output_model import OutputFootprint
from x5crop.detection.photo_geometry.source_native_size_review import (
    SourceNativeSizeReview, build_source_native_size_review,
    evaluate_source_native_size_review, source_native_size_review_plan,
)
from x5crop.detection.photo_geometry.template_retained_proposal_capacity import retained_source_proposal_count
from x5crop.detection.photo_geometry.template_feasible_geometry import project_format_placement
from x5crop.detection.photo_geometry.template_output import _footprint, joint_placement_envelope
from x5crop.detection.photo_geometry.template_phase_review import IndependentPhaseReviewPortfolio
from x5crop.detection.photo_geometry.template_placement import FormatPlacement
from x5crop.report.read_models import typed_read_model
from x5crop.run_local_identity import source_identity_scope

from .photo_frame_report_validation import read_photo_frame_output_records
from .phase_output_validation import assert_replayed_facts


def _identities(*values):
    result=set()
    def collect(value):
        if isinstance(value,str):
            result.add(value)
        elif isinstance(value,dict):
            for item in value.values():
                collect(item)
        elif isinstance(value,(tuple,list)):
            for item in value:
                collect(item)
    for value in values:
        collect(value)
    return result


def _compare(expected, actual, preserved):
    # Only names allocated by this replay may change. All original source,
    # native boundary, scope, parent and footprint names stay exact.
    assert_replayed_facts(typed_read_model(expected),actual,
        additional_allocated_prefixes={'source-native-size-review','common-h-footprint'},
        preserved_ids=preserved)


def _original_windows(parent, projection, native):
    from x5crop.detection.photo_geometry.template_output import _output_footprint_from_geometry

    projection = replace(projection, projection_id=native[0].envelope.projection_id)
    return tuple(replace(_output_footprint_from_geometry(parent, projection, frame=frame,
        envelope=joint_placement_envelope(parent, projection, frame.lane_ordinal),
        source_extent=output.source_extent, authority=output.sampling_authority_box,
        authority_profile_id=output.authority_profile_id), geometry_id=output.geometry_id)
        for frame, output in zip(parent.frames, native, strict=True))


def _assert_review_protection(parent, native, projection, lane, read_proof):
    from x5crop.detection.photo_geometry.native_inferred_rim import measure_inferred_rim, protect_review_outputs, rim_cost
    from x5crop.detection.photo_geometry.native_leader_review import leader_cost, protect_leading_sequence
    from x5crop.detection.photo_geometry.template_current_output import CurrentOutputQualification
    from x5crop.detection.photo_geometry.template_acceptability_features import build_placement_acceptability_features
    from x5crop.detection.photo_geometry.template_output import template_direct_use_budget_assessment
    from x5crop.detection.photo_geometry.template_runtime_model import photo_frame_post_gate_retained_byte_bound

    qualification = read_proof(lane['primary_output_qualification'], CurrentOutputQualification)
    proof = qualification.inferred_rim_review
    batch, attempt = read_photo_frame_output_records(lane, source_output_count=len(native), read_proof=read_proof)
    if proof is not None and (attempt is None or attempt.common_output is None or attempt.common_output.outer_placement != parent
            or not batch.complete or not proof.measurement.peak_source_groups):
        raise ValueError('inferred rim Review lost its original frame domains')
    originals = _original_windows(parent, projection, native)
    work = qualification.work
    if work.long_window_work_bound:
        from x5crop.detection.photo_geometry.review_long_window import reconcile_long_windows, review_window_cost

        matches = [p for p in lane['alternative_placement_proposals']
                   if p['placement_id'] == lane['runner_up_placement_id']]
        if len(matches) != 1 or any(b['state'] != EvidenceState.SUPPORTED.value
                for b in matches[0]['direct_use_budget_assessments']):
            raise ValueError('long-axis Review requires its own runner and original budget')
        other = tuple(read_proof(o, OutputFootprint) for o in matches[0]['output_footprints'])
        units, temporary, retained = review_window_cost(parent, originals, other)
        if lane.get('complete_phase_live_bytes') is not None:
            temporary += lane['complete_phase_output']['peak_temporary_bytes']
        window = qualification.long_window_review
        if window is None:
            retained = 0
            expected = originals
            budgets = tuple(template_direct_use_budget_assessment(parent, o) for o in originals)
        else:
            runner = window.runner
            if other and _original_windows(runner, project_format_placement(runner), other) != other:
                raise ValueError('long-axis Review changed the original runner protection')
            if not other:
                # Reconstruct the failed placement independently. A hidden
                # usable runner must never turn paired protection into centering.
                failure = matches[0]['failure']
                try:
                    _original_windows(runner, project_format_placement(runner), originals)
                except ValueError as error:
                    if failure['gap'] != 'output_footprint_unavailable' or failure['detail'] != str(error):
                        raise ValueError('long-axis Review changed the runner failure') from error
                else:
                    raise ValueError('long-axis Review omitted a usable runner')
            result = reconcile_long_windows(parent, originals, runner, other)
            if result is None or result[2] != window:
                raise ValueError('long-axis Review changed original windows or the paired budgets')
            expected, budgets, _ = result
    elif proof is not None:
        units, temporary, retained = rim_cost(proof.measurement, originals)
        if lane.get('complete_phase_live_bytes') is not None:
            temporary += lane['complete_phase_output']['peak_temporary_bytes']
        measured = measure_inferred_rim(parent, batch.frame_scopes, originals, proof.measurement,
                                       proof.measurement.peak_source_groups[0].source.source_id)
        if measured is None or measured[0] != proof:
            raise ValueError('inferred rim Review changed a registered peak or omitted a trace')
        expected, budgets = protect_review_outputs(parent, originals, measured[1])
    else:
        leader = qualification.leader_review
        from x5crop.detection.photo_geometry.native_leader_review import original_leader_windows
        initial = tuple(template_direct_use_budget_assessment(parent, o) for o in originals)
        if original_leader_windows(originals, initial) != leader.originals:
            raise ValueError('leader Review changed its initial protection or pre-Review budgets')
        units, temporary, retained = leader_cost(leader.query_count, leader.band_count, originals)
        if lane.get('complete_phase_live_bytes') is not None:
            temporary += lane['complete_phase_output']['peak_temporary_bytes']
        result = protect_leading_sequence(parent, originals, leader)
        if result is None:
            raise ValueError('leader Review lost its registered first end')
        expected, budgets = result
    if (work.inferred_rim_work_bound + work.leader_work_bound + work.long_window_work_bound != units
            or work.retained_byte_bound != retained
            or work.peak_temporary_byte_bound < photo_frame_post_gate_retained_byte_bound(batch, attempt) + temporary):
        raise ValueError('Review changed its charged frame or peak work')
    proposal = lane['placement_proposal']
    if (expected != native or typed_read_model(budgets) != proposal['direct_use_budget_assessments']
            or typed_read_model(build_placement_acceptability_features(parent, expected, budgets))
                != proposal['acceptability_features']):
        raise ValueError('Review changed original protection, fixed windows or budgets')


def assert_original_review_output_protection(parent, native, expected_source_extent, *, lane, read_proof):
    """Rebuild the unchanged physical proposal before any derived window."""
    projection = project_format_placement(parent)
    qualification = lane.get('primary_output_qualification') or {}
    if (qualification.get('inferred_rim_review') is not None or qualification.get('leader_review') is not None
            or qualification.get('work', {}).get('long_window_work_bound')):
        _assert_review_protection(parent, native, projection, lane, read_proof)
        return
    for ordinal, output in enumerate(native, 1):
        expected_envelope = joint_placement_envelope(parent, projection, ordinal)
        expected_envelope = replace(expected_envelope, projection_id=output.envelope.projection_id)
        mandatory = _footprint(parent, parent.frames[ordinal-1], projection,
            apply_residual=True, source_extent=expected_source_extent)
        if output.envelope != expected_envelope or output.mandatory_source_footprint != mandatory:
            raise ValueError('Review changed complete original physical protection')


def validate_source_native_size_review(lane, *, source_output_count, source_geometry,
                                      expected_source_extent, read_proof):
    """Ordinary reports replay donors, complete physical protection and all work."""
    if 'source_native_size_review' not in lane:
        raise ValueError('lane lost its independent source-size Review record')
    raw=lane['source_native_size_review']
    if raw is None:
        return None
    review=read_proof(raw,SourceNativeSizeReview)
    batch,_=read_photo_frame_output_records(lane,source_output_count=source_output_count,read_proof=read_proof)
    parent=review.parent_placement
    proposal=lane['placement_proposal']
    native=tuple(read_proof(item,OutputFootprint) for item in proposal['output_footprints'])
    if (batch is None
            or parent.lane_id!=lane['lane_id'] or parent.placement_id!=proposal['placement_id']
            or parent.source_scan_geometry!=source_geometry
            or parent.output_slot_count!=source_output_count or len(native)!=source_output_count
            or parent.source_scan_geometry.height_state.observation_ids
            or len(batch.frame_scopes)!=source_output_count
            or len(batch.assessments)!=source_output_count or len(batch.registrations)!=source_output_count
            or all(item['state']==EvidenceState.SUPPORTED.value for item in proposal['direct_use_budget_assessments'])
            or lane['selected_placement_id']==review.placement_id
            or review.work.peak_temporary_bytes>lane['peak_temporary_bytes']
            or any(output.source_extent!=expected_source_extent for output in native)
            or review.output_footprints and tuple(item.members[0] for item in review.output_footprints)!=native):
        raise ValueError('source-size Review changed its original whole-source parent or output authority')
    preserved=_identities(typed_read_model(batch),typed_read_model(parent),proposal)
    with source_identity_scope(reserved_ids=preserved):
        assert_original_review_output_protection(parent, native, expected_source_extent, lane=lane, read_proof=read_proof)
        plan=source_native_size_review_plan(parent,batch,native,
            prior_source_value_visit_bound=review.work.plan.prior_source_value_visit_bound,
            prior_peak_temporary_bytes=review.work.plan.prior_peak_temporary_bytes,
            prior_retained_proposal_count=retained_source_proposal_count(
                (item['placement_id'] for item in (proposal,*lane['alternative_placement_proposals'])),
                independent_review_count=(0 if lane['independent_phase_review'] is None
                                          else len(lane['independent_phase_review']['reviews'])),
                has_common_output=lane['common_h_output'] is not None,
                has_common_phase=lane.get('common_phase_selection') is not None))
        if plan!=review.work.plan:
            raise ValueError('source-size Review changed its measured work or original source limits')
        expected=evaluate_source_native_size_review(parent,batch,native,plan)
        _compare(expected,raw,preserved)
    return review


def validate_source_native_size_context(lane, production, prepared, *, source_output_count, read_proof):
    """Bind ordinary recorded priors and applicability to original development receipts.

    The caller has already replayed the native collection. Reuse that frozen
    collection rather than run its Cross fits or placement LPs a second time.
    """
    if ('source_native_size_review' not in lane
            or lane['source_native_size_review']!=production['source_native_size_review']):
        raise ValueError('development source-size Review changed production facts')
    batch,attempt=read_photo_frame_output_records(production,
        source_output_count=source_output_count,read_proof=read_proof)
    proposal=lane['placement_proposal']
    placements=tuple(read_proof(item,FormatPlacement) for item in lane['placement_competition']['placements'])
    original=SimpleNamespace(
        photo_frame_cross=batch,photo_frame_output_attempt=attempt,
        common_h_output=lane['common_h_output'],prepared=prepared,
        placement_competition=SimpleNamespace(placements=placements,
            common_phase_output=production.get('common_phase_selection')),
        alternative_placement_proposals=tuple(SimpleNamespace(placement_id=item['placement_id'])
            for item in lane['alternative_placement_proposals']),
        placement_proposal=SimpleNamespace(placement_id=proposal['placement_id'],
            output_footprints=tuple(read_proof(item,OutputFootprint) for item in proposal['output_footprints']),
            direct_use_budget_assessments=tuple(SimpleNamespace(state=EvidenceState(item['state']))
                for item in proposal['direct_use_budget_assessments'])))
    from .current_output_validation import read_current_output_records
    _, original.primary_output_qualification = read_current_output_records(production, read_proof=read_proof)
    raw_independent=lane['independent_phase_review']
    independent=(None if raw_independent is None else read_proof(raw_independent,IndependentPhaseReviewPortfolio))
    preserved=_identities(typed_read_model(batch),typed_read_model(placements),proposal)
    with source_identity_scope(reserved_ids=preserved):
        expected=build_source_native_size_review(original,source_output_count=source_output_count,
            retained_review_bytes=0 if independent is None else independent.peak_temporary_bytes,
            independent_review_count=0 if independent is None else len(independent.reviews))
        _compare(expected,lane['source_native_size_review'],preserved)
