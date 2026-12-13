"""Bind global output dimensions to unchanged authority and independent metrology."""

from x5crop.domain import EvidenceState
from x5crop.detection.photo_geometry.template_common_output import CommonHOutput, CommonHOutputAuthority
from x5crop.detection.photo_geometry.template_global_common_size import (
    GlobalCommonSizeRecovery, evaluate_global_common_size, global_common_retained_byte_bound,
    global_common_size_recovery_required,
)
from x5crop.detection.photo_geometry.template_phase_review import (
    IndependentPhaseReviewPortfolio, IndependentPhaseReviewProducerStage,
)
from x5crop.detection.photo_geometry.template_runtime_model import (
    template_pre_frame_live_temporary_bytes, template_pre_frame_peak_temporary_bytes,
)
from x5crop.report.read_models import typed_read_model
from x5crop.run_local_identity import source_identity_scope

from .common_output_validation import validate_common_h_output
from .photo_frame_output_validation import validate_photo_frame_output_replay
from .source_native_size_validation import _compare, _identities


def _independent_bytes(lane,read_proof):
    raw=lane['independent_phase_review']
    portfolio=None if raw is None else read_proof(raw,IndependentPhaseReviewPortfolio)
    if portfolio is not None and (portfolio.producer_stage
            != IndependentPhaseReviewProducerStage.BEFORE_GLOBAL_SIZE_RECOVERY
            or portfolio.cross_runner_requested):
        raise ValueError('global common metrology changed its original early Review producer')
    from .current_output_validation import read_current_output_records
    _, qualification = read_current_output_records(lane, read_proof=read_proof)
    return ((0 if portfolio is None else portfolio.peak_temporary_bytes)
        + (0 if qualification is None else qualification.work.retained_byte_bound))


def validate_global_common_metrology(recovery,common,*,preserved_ids=()):
    """Replay measurement, fees and unchanged windows; grant no member authority."""
    if not isinstance(recovery,GlobalCommonSizeRecovery) or not isinstance(common,CommonHOutput):
        raise ValueError('global common metrology requires its typed original records')
    preserved=_identities(typed_read_model(recovery.original_common),typed_read_model(recovery.collection))
    preserved.update(preserved_ids)
    with source_identity_scope(reserved_ids=preserved):
        expected,measured=evaluate_global_common_size(recovery.original_common,recovery.collection,
            prior_source_value_visits=recovery.size_work.plan.prior_source_value_visit_bound,
            retained_review_bytes=recovery.retained_review_bytes)
        _compare(expected,typed_read_model(recovery),preserved)
        _compare(measured,typed_read_model(common),preserved)


def validate_global_common_size_recovery(lane,*,source_output_count,source_geometry,
                                        expected_source_extent,read_proof,divider_ordinals=None):
    """Ordinary reports preserve both the original universe and every failed local fact."""
    if 'global_common_size_recovery' not in lane:
        raise ValueError('lane lost its global common metrology ledger')
    raw=lane['global_common_size_recovery']
    common=None if lane['common_h_output'] is None else read_proof(lane['common_h_output'],CommonHOutput)
    if raw is None:
        if common is not None and common.photo_frame_cross is None and common.native_photo_output_size_proof is not None:
            raise ValueError('global common dimensions lost independent measurement provenance')
        return None
    recovery=read_proof(raw,GlobalCommonSizeRecovery)
    original=recovery.original_common
    authority=read_proof(lane['common_h_authority'],CommonHOutputAuthority)
    if (common is None or common.photo_frame_cross is not None
            or lane['photo_frame_cross_attempt'] is not None or lane['photo_frame_output_work'] is not None
            or original.placement_id!=common.placement_id or original.lane_id!=lane['lane_id']
            or original.output_slot_count!=source_output_count
            or original.source_scan_geometry!=source_geometry or source_geometry.height_state.observation_ids
            or lane['phase_status']!='resolved' or authority.state!=EvidenceState.SUPPORTED
            or authority.placement_id!=original.placement_id
            or all(item.state==EvidenceState.SUPPORTED for item in original.direct_use_budget_assessments)
            or recovery.retained_review_bytes!=_independent_bytes(lane,read_proof)
            or recovery.peak_temporary_bytes>lane['peak_temporary_bytes']
            or any(scope.domain.source_extent!=expected_source_extent for scope in recovery.collection.frame_scopes)):
        raise ValueError('global common metrology changed the independently qualified source universe')
    validate_common_h_output(typed_read_model(original),expected_source_extent=expected_source_extent,
                             divider_ordinals=divider_ordinals)
    preserved=_identities(typed_read_model(original),typed_read_model(recovery.collection),
        lane['independent_phase_review'],lane['placement_proposal'],lane['alternative_placement_proposals'])
    validate_global_common_metrology(recovery,common,preserved_ids=preserved)
    return recovery


def validate_global_common_size_context(lane,production,prepared,*,source_output_count,
                                       source_geometry,layout,read_proof):
    """Replay the new local collector once, then reuse its verified frozen result."""
    if ('global_common_size_recovery' not in lane
            or lane['global_common_size_recovery']!=production['global_common_size_recovery']):
        raise ValueError('development global common metrology changed production facts')
    raw=lane['global_common_size_recovery']
    common=None if lane['common_h_output'] is None else read_proof(lane['common_h_output'],CommonHOutput)
    authority=(None if lane['common_h_authority'] is None
        else read_proof(lane['common_h_authority'],CommonHOutputAuthority))
    recovery=None if raw is None else read_proof(raw,GlobalCommonSizeRecovery)
    if recovery is not None and min(lane['work']['peak_temporary_bytes'],
            production['peak_temporary_bytes']) < template_pre_frame_peak_temporary_bytes(prepared):
        raise ValueError('global common metrology dropped its preceding historical memory peak')
    original=common if recovery is None else recovery.original_common
    required=global_common_size_recovery_required(prepared,original,authority,
        source_output_count=source_output_count)
    if required!=(recovery is not None):
        raise ValueError('global common metrology omitted or invented an applicable full attempt')
    if recovery is None:
        return
    retained=_independent_bytes(production,read_proof)
    extra=global_common_retained_byte_bound(original)+retained
    batch=recovery.collection
    if (batch.budget.prior_peak_temporary_bytes!=template_pre_frame_live_temporary_bytes(prepared)+extra
            or recovery.size_work.plan.prior_source_value_visit_bound
                !=(prepared.measurement_work.peak_source_value_visit_bound
                   + batch.work.source_value_visit_bound
                   - prepared.measurement_work.photo_frame_cross_role_value_visit_bound)):
        raise ValueError('global common metrology changed original stage work or retained allocations')
    validate_photo_frame_output_replay(prepared,batch,None,source_geometry=source_geometry,
        source_output_count=source_output_count,layout=layout,outer_placement=None,
        additional_retained_temporary_bytes=extra,collection_only=True)
