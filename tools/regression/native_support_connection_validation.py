"""Replay source-bound support coordinates and every shared enclosing use."""
from dataclasses import replace

from x5crop.domain import WorkspaceExtent
from x5crop.detection.photo_geometry.native_photo_material_membership import validate_photo_material_stage
from x5crop.detection.photo_geometry.native_support_connections import replay_native_support_connection_evidence
from x5crop.detection.photo_geometry.template_photo_frame_output import retain_compatible_frame_support
from x5crop.detection.photo_geometry.transition_peak_validation import validate_peak_source_measurements
from .photo_frame_report_validation import read_photo_frame_output_records
from .scoped_photo_texture_validation import validate_ordinary_scoped_photo_membership, validate_reused_carrier_support


def validate_native_support_connections(record, *, read_proof):
    extent = WorkspaceExtent(**record['measurement']['source_extent'])
    source_id = record['measurement']['source_id']
    for lane in record['photo_geometry']['lanes']:
        batch, attempt = read_photo_frame_output_records(lane,
            source_output_count=record['photo_geometry']['output_slot_count'], read_proof=read_proof)
        material_batch = validate_ordinary_scoped_photo_membership(lane, batch, attempt, source_id, extent,
                                                                  read_proof=read_proof)
        validate_reused_carrier_support(batch, attempt, source_id, extent)
        if material_batch is not None and material_batch.material_membership is not None:
            material_measurements = material_batch.material_membership.measurements
            if any(item.query.lane_id != lane['lane_id'] for item in material_measurements):
                raise ValueError('material membership borrowed another original lane')
            validate_peak_source_measurements(material_measurements, source_id=source_id, source_extent=extent)
            validate_photo_material_stage(material_batch, source_id)
        if attempt is None:
            continue
        evidence = attempt.support_connection_evidence
        common = attempt.common_output
        if evidence is None:
            if common is not None and any(p.native_support_connections or p.native_support_protections
                                          for p in common.placements):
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
        proposed, actual, ordinals = [], [], []
        for assessment, indices in zip(batch.assessments, common.frame_member_indices, strict=True):
            ordinal = assessment.registration.scope.domain.frame_ordinal
            for fit, index in zip(assessment.member_fits, indices, strict=True):
                placement = common.placements[index]
                constraints = evidence.constraints_for_fit(fit)
                proposed.append(replace(placement, native_support_connections=constraints,
                                        native_support_protections=evidence.protections_for_fit(fit)))
                actual.append(placement)
                ordinals.append(ordinal)
        if tuple(actual) != retain_compatible_frame_support(tuple(proposed), tuple(ordinals)):
            raise ValueError('support connection output omitted a shared consumer or borrowed another parent')
