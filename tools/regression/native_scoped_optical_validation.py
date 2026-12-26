"""Replay scoped exterior reports and the corresponding original TIFF rays."""

from x5crop.detection.photo_geometry.model import BoundaryAxis
from x5crop.detection.photo_geometry.native_compartment_work import NativeCompartmentBudget
from x5crop.detection.photo_geometry.native_neighboring_output import (
    measure_neighboring_coverage, neighboring_context_supported, neighboring_scopes_complete, reserve_neighboring_scope,
)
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
    if (divider is None or divider.connected_optical is None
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
    neighboring = divider.connected_optical.neighboring_stock
    if neighboring is not None:
        from x5crop.domain import EvidenceState
        from x5crop.detection.photo_geometry.template_phase_model import SourceFrameWidthTopologyAssessment

        topology = lane["source_frame_width_topology_assessment"]
        cells, = (row['occupied_cell_count'] for row in lane['native_raster_content'] if row['lane_id'] == lane['lane_id'])
        if (rails is not None or divider.width_axis != evidence.placement.width_axis
                or evidence.admission.source_domain is None
                or evidence.admission.source_domain.native_ordinal_roles != divider.roles
                or topology is None or read_proof(topology, SourceFrameWidthTopologyAssessment).state != EvidenceState.SUPPORTED
                or not neighboring_scopes_complete(frame, domains)
                or not neighboring_context_supported(evidence.phase, evidence.width, evidence.cross_context,
                                                     evidence.placement, originals)
                or not reserve_neighboring_scope(domains, cells, work)
                or attempt.coverage is not None and attempt.coverage.neighboring is None):
            raise ValueError("neighboring exterior lost its original ordering, frame scope or independent dimensions")
    elif rails is None or not reserve_scoped_optical_domains(domains, rails, work):
        raise ValueError('scoped optical proof has no original domain reservation')
    if original_rgb is None and attempt.coverage is None:
        if not receipt.steps or receipt.steps[0] != work.steps[0] or receipt.retained_bytes:
            raise ValueError('failed scoped optical measurement changed its reserved original input')
        return
    pixels = original_rgb
    if original_rgb is not None and divider.width_axis == BoundaryAxis.Y:
        pixels = original_rgb.transpose(1, 0, 2)
    saved = attempt.coverage if original_rgb is None else None
    if neighboring is not None:
        measured = measure_neighboring_coverage(pixels, divider, domains, evidence.phase.best,
                                                evidence.width, originals, work, replay=saved)
    else:
        measured = measure_scoped_optical_coverage(pixels, rails, divider.partition, domains, originals, work,
                                                   placement=evidence.placement, replay=saved)
    actual = work.work(0 if measured is None else work.retained_bytes)
    if measured != attempt.coverage or actual != receipt:
        raise ValueError('scoped optical original-column proof or work receipt does not reproduce')


def replay_neighboring_content(qualification, lane, resolved, read_proof):
    from x5crop.detection.photo_geometry.direct_composition import compose_source
    from x5crop.configuration.model import ResolvedSlotCount
    from x5crop.detection.evidence.content_occupancy_model import ContentOccupancyObservationSet
    from x5crop.detection.photo_geometry.content_topology import build_content_topology_index
    from x5crop.detection.photo_geometry.content_veto import content_veto_assessment
    from x5crop.run_local_identity import source_identity_scope

    evidence = qualification.evidence
    coverage = evidence.scoped_optical_attempt.coverage
    if coverage is None or coverage.neighboring is None or not evidence.optical_original_outputs:
        return None
    content, = (read_proof(row, ContentOccupancyObservationSet) for row in lane['native_raster_content']
                if row['lane_id'] == lane['lane_id'])
    layout = 'horizontal' if evidence.placement.width_axis == BoundaryAxis.X else 'vertical'
    count = None if resolved is None else read_proof(resolved, ResolvedSlotCount)
    with source_identity_scope():
        result = content_veto_assessment(evidence.placement,
            tuple(item.required_source_footprint for item in compose_source(evidence.outputs).windows),
            build_content_topology_index(content, layout=layout),
            primary_qualification=qualification, resolved_slot_count=count)
    if result.vetoed and lane['selected_placement_id'] == evidence.placement.placement_id:
        raise ValueError("selected stock windows failed the original two-dimensional content check")
    return result
