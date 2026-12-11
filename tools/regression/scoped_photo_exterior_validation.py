"""Replay source-bound exterior reads and the exact enclosing Frame they close."""

from dataclasses import replace

from x5crop.detection.photo_geometry.native_photo_exterior_stage import (
    ScopedPhotoExteriorReplay, build_scoped_photo_exterior,
)
from x5crop.detection.photo_geometry.template_photo_frame_collection import PhotoFrameCrossFailureKind
from x5crop.detection.photo_geometry.template_photo_frame_cross import photo_frame_fit_members
from x5crop.detection.photo_geometry.transition_peak_validation import validate_peak_source_measurements


def replay_scoped_photo_exterior(collection, stage, measurements, source_id, source_extent, occupancy):
    if stage is not None:
        originals = {item.query.query_id: item for item in measurements}
        if (stage.source_id != source_id or occupancy is None or any(
                originals.get(item.query.query_id) != item or item.query.lane_id != occupancy.lane_id
                for item in stage.original_short_measurements)):
            raise ValueError('scoped photo exterior changed its original TIFF or short-axis measurements')
        validate_peak_source_measurements(stage.original_short_measurements,
                                          source_id=source_id, source_extent=source_extent)
    replay = ScopedPhotoExteriorReplay(stage)
    actual = build_scoped_photo_exterior(collection, measurements, source_id, occupancy, replay)
    replay.finish()
    if (None if actual is None else actual.scoped_exterior) != stage:
        raise ValueError('scoped photo exterior changed the original read work or refutation ledger')
    return actual


def separate_scoped_photo_exterior(collection):
    stage = collection.scoped_exterior
    if stage is None:
        return collection
    by_scope = {}
    for proof in stage.edge_refutations:
        by_scope.setdefault(proof.scope_id, []).append(proof)
    assessments = []
    for item in collection.assessments:
        suffix = tuple(by_scope.get(item.registration.scope.scope_id, ()))
        if suffix:
            if item.edge_refutations[-len(suffix):] != suffix:
                raise ValueError('scoped photo exterior changed the previous Frame refutations')
            earlier = item.edge_refutations[:-len(suffix)]
            if photo_frame_fit_members(item.competition, item.registration, item.cross_input,
                    material_refutations=item.material_refutations, edge_refutations=earlier) is not None:
                raise ValueError('scoped photo exterior borrowed an already complete original Frame')
            item = replace(item, member_fits=None, group_member_indices=((), ()), membership_coverage=None,
                enclosing_member_indices=(), edge_refutations=earlier, independently_measured_enclosing_edges=())
        assessments.append(item)
    work = collection.work
    previous_work = replace(work,
        material_value_visit_bound=work.material_value_visit_bound - stage.value_visits,
        material_retained_byte_bound=work.material_retained_byte_bound - stage.retained_bytes,
        retained_byte_bound=work.retained_byte_bound - stage.retained_bytes,
        peak_temporary_byte_bound=stage.prior_peak_temporary_bytes,
        started_peak_temporary_byte_bound=stage.prior_started_peak_temporary_bytes)
    return replace(collection, assessments=tuple(assessments), work=previous_work,
                   failure_kind=PhotoFrameCrossFailureKind.MEMBER_AUTHORITY_UNAVAILABLE, scoped_exterior=None)
