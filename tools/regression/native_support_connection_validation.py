"""Replay source-bound support coordinates and every shared enclosing use."""
from x5crop.domain import FiniteInterval, WorkspaceExtent
from x5crop.detection.photo_geometry.native_support_connections import replay_native_support_connection_evidence
from x5crop.detection.photo_geometry.transition_peak_validation import validate_peak_source_measurements
from .photo_frame_report_validation import read_photo_frame_output_records


def validate_native_support_connections(record, *, read_proof):
    extent = WorkspaceExtent(**record['measurement']['source_extent'])
    source_id = record['measurement']['source_id']
    for lane in record['photo_geometry']['lanes']:
        batch, attempt = read_photo_frame_output_records(lane,
            source_output_count=record['photo_geometry']['output_slot_count'], read_proof=read_proof)
        if attempt is None:
            continue
        evidence = attempt.support_connection_evidence
        common = attempt.common_output
        if evidence is None:
            if common is not None and any(p.native_support_connections for p in common.placements):
                raise ValueError('enclosing output borrowed unrecorded source connection evidence')
            continue
        if evidence.source_id != source_id or evidence.source_extent != extent:
            raise ValueError('support connection report changed its original source identity')
        validate_peak_source_measurements(evidence.measurements, source_id=source_id, source_extent=extent)
        replay_native_support_connection_evidence(evidence, batch)
        if (lane['peak_temporary_bytes'] < evidence.source_peak_temporary_byte_bound
                or attempt.plan.support_connection_retained_byte_bound != evidence.work.retained_bytes):
            raise ValueError('support connection report dropped its started work or retained lifetime')
        if common is None:
            continue
        # One physical parent's proof applies to all of its consumers, or to
        # none when any consumer lacks a whole-span reservation. Other parents
        # retain their own independent evidence and member sets.
        proposed, partial = [], set()
        for assessment, indices in zip(batch.assessments, common.frame_member_indices, strict=True):
            ordinal = assessment.registration.scope.domain.frame_ordinal
            for fit, index in zip(assessment.member_fits, indices, strict=True):
                placement = common.placements[index]
                frame = placement.frames[ordinal-1]
                span = FiniteInterval(min(frame.start.full_position_interval_px.minimum,
                    frame.end.full_position_interval_px.minimum),
                    max(frame.start.full_position_interval_px.maximum, frame.end.full_position_interval_px.maximum))
                constraints = evidence.constraints_for_fit(fit)
                partial.update(c.observation_id for c in constraints if not c.whole_span_is_covered(span))
                proposed.append((placement, constraints))
        for placement, constraints in proposed:
            if placement.native_support_connections != tuple(c for c in constraints if c.observation_id not in partial):
                raise ValueError('support connection output omitted a shared consumer or borrowed another parent')
