"""Replay complete raster stock and its original source allowance."""

from dataclasses import replace

import numpy as np

from x5crop.detection.evidence.content_occupancy_model import ContentOccupancyObservationSet
from x5crop.detection.photo_geometry.model import BoundaryAxis, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC
from x5crop.detection.photo_geometry.native_aperture_raster import reserve_scene_color_reads, reserve_scene_inventory
from x5crop.detection.photo_geometry.native_compartment_work import NativeCompartmentBudget
from x5crop.detection.photo_geometry.native_material_compartments import observe_material_partition
from x5crop.detection.photo_geometry.native_scanner_stock_partition import (
    ScannerStockPartitionRead, measure_raster_stock_ends, scanner_stock_terminal_if_needed,
    reserve_scanner_stock_opposite_end,
    reserve_scanner_stock_walls, scanner_stock_divider_spans, scanner_stock_opposite_end,
    scanner_stock_photo_limits, scanner_stock_scene_cells, scanner_stock_source_limits, scanner_stock_wall,
)
from x5crop.detection.photo_geometry.native_stock_partition import reserve_stock_interval_registration, stock_candidate_runs
from x5crop.detection.photo_geometry.sequence_polarity_model import SequencePolarityProof
from x5crop.detection.photo_geometry.template_frame_width import SourceFrameWidthAuthority
from x5crop.domain import EvidenceState

from .native_optical_compartment_validation import replay_measured_scene_cells


def _raw_rgb(encoded, shape):
    if len(encoded) != 12 * shape[0] * shape[1] or encoded.strip('0123456789abcdef'):
        raise ValueError('scanner stock changed its measured original RGB extent')
    return np.frombuffer(bytes.fromhex(encoded), dtype='<u2').reshape(*shape, 3)


def _replay_stock_reads(proof, work, query, terminal, reference, occupancy, width, count):
    plan = terminal.plan
    length, short = plan.source_shape
    interval = scanner_stock_opposite_end(query, plan)
    if interval is None or not reserve_scanner_stock_opposite_end(work, interval, short):
        raise ValueError('scanner stock lacks its paid opposite source end')
    opposite = _raw_rgb(proof.opposite_end_rgb_hex, (interval[1] - interval[0], short))
    saved = ScannerStockPartitionRead(proof.opposite_end_rgb_hex)
    limits = scanner_stock_source_limits(query, terminal, opposite)
    if limits is None or not reserve_stock_interval_registration((length, short), query, reference, work):
        return saved
    gap = SPEC.transition_gap_px(query.boundary_axis_scale_px_per_mm.maximum)
    candidates = stock_candidate_runs(query, (length, short), reference, proof.original_stripes_rgb_hex,
                                     minimum_length=2 * gap)
    saved = replace(saved, original_stripes_rgb_hex=proof.original_stripes_rgb_hex)
    spans = scanner_stock_divider_spans(candidates, plan, limits, count, query)
    if not spans or not reserve_scanner_stock_walls(work, spans, short, len(reference.planes)):
        return saved
    palette, _ = terminal.full_exterior.measured_front
    walls = tuple(scanner_stock_wall(query, (length, short), span, _raw_rgb(rgb, (span[1] - span[0], short)),
        reference, palette) for span, rgb in zip(spans, proof.original_wall_rgb_hex, strict=True))
    saved = replace(saved, original_wall_rgb_hex=proof.original_wall_rgb_hex)
    if any(wall is None for wall in walls) or not reserve_scene_inventory(work, occupancy.occupied_cell_count):
        return saved
    cells = scanner_stock_scene_cells(occupancy, query, spans, limits)
    if not reserve_scene_color_reads(work, cells, len(reference.planes), record_colors=True):
        return saved
    scenes = replay_measured_scene_cells(cells, proof.scene_colors, query, np.asarray(reference.planes))
    partition = observe_material_partition((length, short),
        tuple((span[0], wall) for span, wall in zip(spans, walls, strict=True)), query.trace_positions_px,
        tuple((box, region) for box, region, _ in scenes), trace_guard_px=1,
        expected_photo_count=count, work_budget=work)
    return replace(saved, scene_cells=scenes, scene_colors=proof.scene_colors, partition=partition,
                   photo_limits=scanner_stock_photo_limits(partition, limits, width))


def validate_scanner_stock_attempt(attempt, lane, terminal_stock, extent, bounds, *, source_id, read_proof,
                                   divider_ordinals=None):
    receipt = attempt.work
    polarity = read_proof(lane['sequence_polarity_views'], SequencePolarityProof)
    width = read_proof(lane['source_frame_width_authority'], SourceFrameWidthAuthority)
    count = lane['template_spec']['count']
    if (count < 2
            or polarity is None or polarity.source is None or polarity.source.normalization_baseline is None
            or width.state != EvidenceState.SUPPORTED
            or lane['phase_status'] != 'resolved' or lane['cross_status'] != 'unresolved'
            or lane['cross_failure_kind'] != 'longitudinal_projection_authority_unavailable'
            or receipt.source_id != source_id or receipt.lane_id != lane['lane_id']
            or receipt.maximum_temporary_bytes != bounds.max_peak_temporary_bytes
            or receipt.available_value_visits > bounds.max_pixel_queries
            or receipt.source_peak_bytes > lane['peak_temporary_bytes']):
        raise ValueError('scanner stock borrowed an unqualified source, original lane or allowance')
    query = polarity.source.normalization_baseline.query
    terminal = scanner_stock_terminal_if_needed(terminal_stock, divider_ordinals, query, count)
    if (terminal is None) != bool(attempt.proof.first_end_rgb_hex):
        raise ValueError('scanner stock changed its original partition or terminal source')
    shape = (extent.width, extent.height) if query.boundary_axis == BoundaryAxis.X else (extent.height, extent.width)
    work = NativeCompartmentBudget(source_id, receipt.lane_id, available_value_visits=receipt.available_value_visits,
        persistent_input_bytes=receipt.persistent_input_bytes, maximum_temporary_bytes=receipt.maximum_temporary_bytes)
    if terminal is None:
        if (divider_ordinals is None or divider_ordinals.source_shape != shape
                or divider_ordinals.lane_id != receipt.lane_id):
            raise ValueError('scanner ends lack their full original raster partition')
        expected = measure_raster_stock_ends(None, query, divider_ordinals, count, width.width_px.minimum,
            work, terminal_stock=terminal_stock, replay=attempt.proof)
        if expected != attempt.proof or work.work(work.retained_bytes) != receipt:
            raise ValueError('scanner stock changed its original raster ends, photo limits or source work')
        return
    plan = terminal.plan
    contents = tuple(row for row in lane['native_raster_content'] if row['lane_id'] == lane['lane_id'])
    reference = next((item.reference for item in terminal.stock_reads if item.evidence is not None), None)
    if (plan.source_id != source_id or plan.lane_id != lane['lane_id'] or plan.query_id != query.query_id
            or plan.source_shape != shape or len(contents) != 1 or reference is None):
        raise ValueError('scanner stock changed its registered terminal, raw traces or scene input')
    content = read_proof(contents[0], ContentOccupancyObservationSet)
    expected = _replay_stock_reads(attempt.proof, work, query, terminal, reference, content, width.width_px.minimum, count)
    if expected != attempt.proof or work.work(work.retained_bytes) != receipt:
        raise ValueError('scanner stock changed its complete measured compartments or charged source work')
