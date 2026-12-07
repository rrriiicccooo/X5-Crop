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


def assert_original_review_output_protection(parent, native, expected_source_extent):
    """Rebuild the unchanged physical proposal before any derived window."""
    projection = project_format_placement(parent)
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
        assert_original_review_output_protection(parent, native, expected_source_extent)
        plan=source_native_size_review_plan(parent,batch,native,
            prior_source_value_visit_bound=review.work.plan.prior_source_value_visit_bound,
            prior_peak_temporary_bytes=review.work.plan.prior_peak_temporary_bytes,
            prior_retained_proposal_count=retained_source_proposal_count(
                (item['placement_id'] for item in (proposal,*lane['alternative_placement_proposals'])),
                independent_review_count=(0 if lane['independent_phase_review'] is None
                                          else len(lane['independent_phase_review']['reviews'])),
                has_common_output=lane['common_h_output'] is not None))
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
        placement_competition=SimpleNamespace(placements=placements),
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
