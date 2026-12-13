"""Replay scoped exterior reports and the corresponding original TIFF rays."""

from x5crop.detection.photo_geometry.model import BoundaryAxis
from x5crop.detection.photo_geometry.native_compartment_work import NativeCompartmentBudget
from x5crop.detection.photo_geometry.native_scoped_optical_coverage import (
    measure_scoped_optical_coverage, reserve_scoped_optical_domains,
)
from x5crop.detection.photo_geometry.template_lattice_photo_domain import (
    LatticePhotoFrameDomain, PhotoFrameSpatialDomainBasis,
)
from x5crop.detection.photo_geometry.template_photo_frame_collection import PhotoFrameCrossCollection


def validate_scoped_optical_attempt(evidence, divider, lane, *, read_proof, original_rgb=None):
    attempt = evidence.scoped_optical_attempt
    if attempt is None:
        return
    raw_frame = lane['photo_frame_cross_attempt']
    frame = None if raw_frame is None else read_proof(raw_frame, PhotoFrameCrossCollection)
    scope_ids = () if frame is None else tuple(scope.scope_id for scope in frame.frame_scopes)
    if (divider is None or divider.connected_optical is None or divider.connected_optical.connected_rails is None
            or frame is None or frame.complete
            or lane['phase_status'] != 'resolved' or scope_ids != attempt.scope_ids
            or (attempt.work.source_id, attempt.work.lane_id) != (divider.source_id, divider.lane_id)):
        raise ValueError('scoped optical proof borrowed another original measurement or interpretation')
    domains = tuple(scope.domain for scope in frame.frame_scopes)
    if any(not isinstance(domain, LatticePhotoFrameDomain)
           or domain.lattice_input.basis != PhotoFrameSpatialDomainBasis.DIRECT_LATTICE
           or not domain.matches_sequence(evidence.phase.best) for domain in domains):
        raise ValueError('scoped optical proof changed the complete native long domains')
    receipt = attempt.work
    work = NativeCompartmentBudget(receipt.source_id, receipt.lane_id,
        available_value_visits=receipt.available_value_visits, persistent_input_bytes=receipt.persistent_input_bytes,
        maximum_temporary_bytes=receipt.maximum_temporary_bytes)
    rails = divider.connected_optical.connected_rails
    originals = evidence.optical_original_outputs or evidence.outputs
    if not reserve_scoped_optical_domains(domains, rails, work):
        raise ValueError('scoped optical proof has no original domain reservation')
    if original_rgb is None and attempt.coverage is None:
        if not receipt.steps or receipt.steps[0] != work.steps[0] or receipt.retained_bytes:
            raise ValueError('failed scoped optical measurement changed its reserved original input')
        return
    pixels = original_rgb
    if original_rgb is not None and divider.width_axis == BoundaryAxis.Y:
        pixels = original_rgb.transpose(1, 0, 2)
    measured = measure_scoped_optical_coverage(pixels, rails, divider.partition, domains, originals, work,
                                               replay=attempt.coverage if original_rgb is None else None)
    actual = work.work(0 if measured is None else work.retained_bytes)
    if measured != attempt.coverage or actual != receipt:
        raise ValueError('scoped optical original-column proof or work receipt does not reproduce')
