"""Replay the complete source-stock partition and both original terminal faces."""

import numpy as np

from x5crop.detection.photo_geometry.model import PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC
from x5crop.detection.photo_geometry.native_aperture_raster import RasterDividerPlan
from x5crop.detection.photo_geometry.native_compartment_work import NativeCompartmentStage
from x5crop.detection.photo_geometry.native_material_compartments import observe_material_partition
from x5crop.detection.photo_geometry.native_material_direct_rails import observe_guarded_raster_divider_crop
from x5crop.detection.photo_geometry.native_photo_material_membership import _unpack
from x5crop.detection.photo_geometry.native_raster_guarded_partition import (
    _bind_terminal_front, _terminal_plans, guarded_direct_positions, reserve_guarded_ordinal_membership,
    reserve_guarded_terminal_front,
)
from x5crop.detection.photo_geometry.native_raster_raw_guards import RawDividerGuard
from x5crop.detection.photo_geometry.native_stock_partition import (
    reserve_stock_interval_registration, reserve_unclosed_stock_read, stock_candidate_runs,
    stock_divider_core_interval,
)

from .guarded_raster_ordinal_validation import (
    _replay_guard_divider, _replay_guarded_scene_cells, _replay_guarded_terminal_scene,
)


def _replay_unclosed_stock_crop(encoded, interval, transverse, terminals, planes, traces, short, long, work):
    first, past = interval
    if len(encoded) != 12 * (past - first) * transverse or encoded.strip('0123456789abcdef'):
        raise ValueError('unclosed stock divider lost its exact original 16-bit RGB')
    original = np.frombuffer(bytes.fromhex(encoded), dtype='<u2').reshape(past - first, transverse, 3)
    plan = RasterDividerPlan(first, past, (first,) * transverse, (past,) * transverse, (), None)
    measured = observe_guarded_raster_divider_crop(original, plan, planes, traces, (),
        short_kernel=short, long_kernel=long, work_budget=work)
    if measured is not None and all(join.matches_exterior(terminal.exterior)
            for join, terminal in zip(measured.joins, terminals, strict=True)):
        raise ValueError('stock partition omitted a connected original divider')
    reserve_unclosed_stock_read(work, past - first, transverse)


def validate_native_stock_partition(evidence, inputs, content, actual_work, *,
                                    source_id, ordered_shape, direction, count, work):
    query, measurements = inputs.query, inputs.measurements
    edges = inputs.sequence_edges
    expected_identity = (source_id, query.lane_id, query.query_id, query.boundary_axis, ordered_shape, direction)
    if ((evidence.source_id, evidence.lane_id, evidence.query_id, evidence.width_axis,
            evidence.source_shape, evidence.direction) != expected_identity
            or work.next is None or work.next.stage != NativeCompartmentStage.STOCK_STRIPE_PLAN
            or len(evidence.partition.compartments) != count or content.lane_id != evidence.lane_id):
        raise ValueError('stock partition borrowed another TIFF or original scope')
    normal, transverse = ordered_shape
    reference = evidence.stock_reference
    traces = query.trace_positions_px
    reserve_stock_interval_registration(ordered_shape, query, reference, work)
    complete_runs = stock_candidate_runs(query, ordered_shape, reference, evidence.original_median_rgb_hex)
    if not count - 1 <= len(complete_runs) <= 2 * count:
        raise ValueError('stock partition lost its complete source stripe inventory')

    terminals = evidence.terminal_reads
    fronts = tuple(terminal.front for terminal in terminals)
    plans = _terminal_plans(query, normal)
    if len(plans) != 2 or tuple(front.plan for front in fronts) != plans:
        raise ValueError('stock partition changed the original terminal plan')
    for front, plan in zip(fronts, plans, strict=True):
        reserve_guarded_terminal_front(work, plan, transverse, len(traces), 0)
        first, past = plan.normal_interval
        mask = _unpack(front.exterior_mask_hex, (past - first, transverse))
        original = front.exterior.rgb_minimum, front.exterior.rgb_maximum, mask
        if _bind_terminal_front(source_id, query, plan, original, edges, measurements) != front:
            raise ValueError('stock partition lost a complete original terminal face')

    lower = max(position for _, position in fronts[0].contacts)
    upper = min(position for _, position in fronts[1].contacts)
    runs = tuple((first, past) for first, past in complete_runs if lower < first < past < upper)
    if runs != evidence.candidate_runs:
        raise ValueError('stock partition changed the complete interior stock run inventory')
    scale = query.trace_axis_scale_px_per_mm.maximum
    short, long = SPEC.transition_gap_px(scale), SPEC.local_window_px(scale) // 2
    planes = np.asarray(reference.planes)
    unclosed = dict(evidence.unclosed_divider_rgb_reads)
    dividers, barriers = [], []
    for index, (span, saved) in enumerate(zip(runs, evidence.divider_attempts, strict=True)):
        interval = stock_divider_core_interval(query, span)
        if saved is None:
            _replay_unclosed_stock_crop(unclosed[index], interval, transverse, terminals, planes, traces,
                                        short, long, work)
            continue
        if saved.plan != RawDividerGuard((), (), interval, ()):
            raise ValueError('stock partition changed the independently planned original divider core')
        dividers.append(saved)
        barriers.append(_replay_guard_divider(saved, terminals, traces, transverse, short, long, planes, work))
    for terminal, divider in zip(terminals, (dividers[0], dividers[-1]), strict=True):
        _replay_guarded_terminal_scene(terminal, divider, query, content, ordered_shape, work)
    cells = _replay_guarded_scene_cells(evidence.original_scene_colors, content, terminals, query, planes, work)
    if cells != evidence.original_scene_cells:
        raise ValueError('stock partition changed its original source scene cells')
    partition = observe_material_partition(ordered_shape, tuple(barriers), traces,
        tuple((box, region) for box, region, _ in cells), trace_guard_px=1, expected_photo_count=count, work_budget=work)
    if (partition != evidence.partition or any(len(item.intersected_ordinals) > 1 for item in partition.unassigned)
            or any(part.source_normal_extent_px.width >= 2 * inputs.physical_width.minimum
                   for part in partition.compartments)):
        raise ValueError('stock partition changed its complete scene membership or physical compartments')
    positions = guarded_direct_positions(edges, measurements)
    if positions != evidence.raw_positions:
        raise ValueError('stock partition changed the original raw transition positions')
    reserve_guarded_ordinal_membership(work, cells, positions)
    if work.next is not None or work.budget.retained_bytes != actual_work.retained_bytes:
        raise ValueError('stock partition lost or repeated an original source stage')
