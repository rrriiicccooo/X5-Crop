"""Validate source-owned counterevidence used by the canonical phase selector."""

from x5crop.detection.evidence.content_occupancy_model import ContentOccupancyObservationSet
from x5crop.detection.photo_geometry.aggregate_edge_support import placement_sequence_edges_with_material_support
from x5crop.detection.photo_geometry.native_contact_material import (
    NativeContactMaterialStage,
    replay_native_contact_material,
)
from x5crop.detection.photo_geometry.observation_types import SeparatorBandMeasurementBasis
from x5crop.detection.photo_geometry.template_contact import ContactEdgeObservation
from x5crop.detection.photo_geometry.template_phase import TemplatePhaseInput
from x5crop.detection.photo_geometry.transition_peak_validation import validate_peak_source_measurements


def validate_contact_material(record, source_extent, plans, *, read_proof):
    source_id = record['measurement']['source_id']
    for lane in record['photo_geometry']['lanes']:
        raw_stage = lane['contact_material_stage']
        raw_contacts = lane['contact_edge_observations']
        if raw_stage is None and all(item['interior_refutation'] is None for item in raw_contacts):
            continue
        stage = None if raw_stage is None else read_proof(raw_stage, NativeContactMaterialStage)
        contacts = tuple(read_proof(item, ContactEdgeObservation) for item in raw_contacts)
        if stage is not None:
            plan = plans[lane['lane_id']]
            measurements = (stage.normal_baseline, *stage.measurements)
            if (any(item.query.lane_id != lane['lane_id'] for item in measurements)
                    or stage.width_range != plan.template_spec.frame_width_px
                    or stage.direction != plan.template_spec.direction
                    or stage.prior_peak_bytes + stage.maximum_bytes != plan.pixel_bounds.max_peak_temporary_bytes
                    or stage.maximum_visits > plan.pixel_bounds.max_pixel_queries
                    or stage.source_peak_bytes > lane['peak_temporary_bytes']):
                raise ValueError('contact material changed the original lane budget or physical width')
            occupancy = stage.photo_span_occupancy
            if occupancy is not None and (occupancy.lane_id != lane['lane_id'] or any(
                    not 0 <= item.source_box.left < item.source_box.right <= source_extent.width
                    or not 0 <= item.source_box.top < item.source_box.bottom <= source_extent.height
                    for item in occupancy.observations)):
                raise ValueError('contact photo span changed its original source content domain')
            validate_peak_source_measurements(measurements, source_id=source_id, source_extent=source_extent)
        replay_native_contact_material(stage, source_id, source_extent, contacts)


def validate_original_contact_material_inputs(stage, lane, production, *, read_proof, content_occupancy):
    if stage is None:
        return
    phase = read_proof(lane["phase_input"], TemplatePhaseInput)
    aggregate_bands = tuple(
        item for item in phase.separator_bands
        if item.measurement_basis in (SeparatorBandMeasurementBasis.CROSS_HEIGHT_AGGREGATE,
                                      SeparatorBandMeasurementBasis.BROAD_MATERIAL_TRACE)
    )
    edges = placement_sequence_edges_with_material_support(phase.observations, aggregate_bands, ())
    if (stage.edges != edges or stage.bands != phase.separator_bands
            or lane["observations"]["contact_edge_observations"] != production["contact_edge_observations"]
            or tuple(read_proof(item, ContactEdgeObservation) for item in production["contact_edge_observations"])
            != phase.contact_edge_observations):
        raise ValueError("contact material changed the original phase geometry or contact universe")
    if stage.photo_span_occupancy is not None:
        original = tuple(read_proof(row, ContentOccupancyObservationSet)
                         for row in content_occupancy if row['lane_id'] == production['lane_id'])
        if original != (stage.photo_span_occupancy,):
            raise ValueError('contact photo span changed its original source content')
