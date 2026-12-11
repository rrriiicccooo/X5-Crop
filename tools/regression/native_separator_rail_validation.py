"""Replay original-pair separator evidence in the ordinary report."""

from dataclasses import replace

from x5crop.detection.photo_geometry.model import BoundaryAxis, QueryPurpose
from x5crop.detection.photo_geometry.native_frame_rails import frame_rail_plans, validate_frame_rail_read
from x5crop.detection.photo_geometry.native_separator_rails import (
    NativeSeparatorRailStage, attach_native_separator_bounds, replay_registered_separator_rails,
    replay_separator_rails,
)
from x5crop.detection.photo_geometry.observation_types import SeparatorBandObservation
from x5crop.detection.photo_geometry.sequence_polarity_model import SequencePolarityProof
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
        standard_ids = tuple(read.plan.band_id for read in stage.reads)
        if (stage.source_id != record["measurement"]["source_id"]
                or stage.maximum_value_visits > measurement.pixel_bounds.max_pixel_queries
                or stage.maximum_temporary_bytes != measurement.pixel_bounds.max_peak_temporary_bytes
                or tuple(band.observation_id for band in bands if band.observation_id in standard_ids)!=standard_ids
                or {band.observation_id for band in bands}
                   != {read.plan.band_id for read in (*stage.reads,*stage.frame_reads)}
                or len({band.observation_id for band in bands})!=len(bands)):
            raise ValueError("native separator stage changed the measured source or original band set")
        by_id = {band.observation_id:band for band in bands}
        for read in stage.reads:
            band = by_id[read.plan.band_id]
            plan = read.plan
            if (plan.boundary_axis != axis or plan.lane_trace_interval != trace_interval
                    or plan.coordinate_interval[-1] > normal_length or plan.trace_interval[-1] > trace_length
                    or (plan.left.observation_id,plan.right.observation_id)
                       != (band.left_edge_observation_id,band.right_edge_observation_id)):
                raise ValueError("native separator proof borrowed another lane or original pair")
            if read.observation is not None:
                replay_separator_rails(read.observation, plan)
        if stage.frame_reads:
            polarity = read_proof(lane['sequence_polarity_views'],SequencePolarityProof)
            original = polarity.source
            if original is None or original.normalization_baseline is None:
                raise ValueError('native Frame rail lost its original source lattice')
            query = original.normalization_baseline.query
            positions = {point.transition_id:point for parent in original.measurements if parent.coverage.complete
                         for point in parent.transitions}
            families = {edge.observation_id:edge for edge in (polarity.coherent_role_projection or
                        (*polarity.baseline_observations,*(row.observation for row in polarity.edge_assessments
                                                          if row.observation is not None)))}
            for read in stage.frame_reads:
                plan = read.plan
                band = by_id[plan.band_id]
                parents = {parent.edge.observation_id:parent.edge for parent in plan.parents}
                for identity,edge in parents.items():
                    registered = families.get(identity)
                    if (registered is None or (registered.transition_ids,registered.polarity,
                            registered.reference_trace_px,registered.physical_line_region)!=(edge.transition_ids,
                            edge.polarity,edge.reference_trace_px,edge.physical_line_region)):
                        raise ValueError('native Frame rail borrowed another original edge family')
                plans = frame_rail_plans((band,),parents,positions,query,trace_interval,normal_length)
                if plans!=(plan,):
                    raise ValueError('native Frame rail borrowed another original query or separator')
                validate_frame_rail_read(read,plans[0])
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
