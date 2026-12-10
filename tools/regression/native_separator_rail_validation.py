"""Replay original-pair separator evidence in the ordinary report."""

from dataclasses import replace

from x5crop.detection.photo_geometry.model import BoundaryAxis, QueryPurpose
from x5crop.detection.photo_geometry.native_separator_rails import (
    NativeSeparatorRailStage, attach_native_separator_bounds, replay_registered_separator_rails,
    replay_separator_rails,
)
from x5crop.detection.photo_geometry.observation_types import SeparatorBandObservation
from x5crop.detection.photo_geometry.template_phase_model import TemplatePhaseInput


def validate_native_separator_rail_report(record, source_extent, measurement_plans, *, read_proof):
    layout = record["measurement"]["layout"]
    axis = BoundaryAxis.X if layout == "horizontal" else BoundaryAxis.Y
    normal_length = source_extent.width if axis == BoundaryAxis.X else source_extent.height
    trace_length = source_extent.height if axis == BoundaryAxis.X else source_extent.width
    for lane in record["photo_geometry"]["lanes"]:
        raw_bands = lane["native_separator_rail_bands"]
        if not isinstance(raw_bands, list):
            raise ValueError("native separator report lost the ordered band ledger")
        bands = tuple(read_proof(item, SeparatorBandObservation) for item in raw_bands)
        raw_stage = lane["native_separator_rail_stage"]
        if raw_stage is None:
            if bands:
                raise ValueError("native separator bands lost the measured source stage")
            continue
        stage = read_proof(raw_stage, NativeSeparatorRailStage)
        measurement = measurement_plans[lane["lane_id"]]
        box = measurement.exterior_region_query.work_box
        trace_interval = (box.top, box.bottom)
        if (stage.source_id != record["measurement"]["source_id"]
                or stage.maximum_value_visits > measurement.pixel_bounds.max_pixel_queries
                or stage.maximum_temporary_bytes != measurement.pixel_bounds.max_peak_temporary_bytes
                or tuple(band.observation_id for band in bands) != tuple(read.plan.band_id for read in stage.reads)):
            raise ValueError("native separator stage changed the measured source or original band set")
        for read, band in zip(stage.reads, bands, strict=True):
            plan = read.plan
            if (plan.boundary_axis != axis or plan.lane_trace_interval != trace_interval
                    or plan.coordinate_interval[-1] > normal_length or plan.trace_interval[-1] > trace_length
                    or (plan.left.observation_id,plan.right.observation_id)
                       != (band.left_edge_observation_id,band.right_edge_observation_id)):
                raise ValueError("native separator proof borrowed another lane or original pair")
            if read.observation is not None:
                replay_separator_rails(read.observation, plan)
        originals = tuple(replace(band, native_gap_bound=None) for band in bands)
        if attach_native_separator_bounds(originals, stage) != bands:
            raise ValueError("native separator report lost its replayed same-trace gap")


def validate_development_separator_rails(
    stage, raw_phase_input, measurements, source_id, source_extent, box, *, read_proof,
):
    inputs = read_proof(raw_phase_input, TemplatePhaseInput)
    original = tuple(replace(band, native_gap_bound=None) for band in inputs.separator_bands)
    baseline, = (item.query for item in measurements if item.query.purpose == QueryPurpose.SEQUENCE_BASELINE)
    trace_interval = (box.top, box.bottom)
    transitions = {
        point.transition_id: point
        for item in measurements
        for profile in (item.transitions, item.cross_height_transitions, item.broad_material_transitions)
        for point in profile
    }
    replay_registered_separator_rails(stage, source_id, source_extent, original, inputs.observations, transitions,
        baseline, trace_interval=trace_interval)
    if attach_native_separator_bounds(original, stage) != inputs.separator_bands:
        raise ValueError("development separator band lost its complete original opening")
