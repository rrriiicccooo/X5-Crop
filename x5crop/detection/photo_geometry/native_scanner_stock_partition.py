"""Measure all photos through stock joined to the original scanner exterior."""

from bisect import bisect_right
from dataclasses import dataclass, replace
import math

import numpy as np

from ...domain import Box, FiniteInterval, ObservationId
from .model import PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC, spatial_support_region_index
from .native_aperture_raster import _measure_scene_cells, _scene_candidate_cells, reserve_scene_inventory
from .native_compartment_work import NativeCompartmentStage, NativeCompartmentWork
from .native_contact_separator import _complete_stock_core
from .native_material_compartments import NativeMaterialPartition, observe_material_partition
from .native_optical_compartments import OpticalStockCorePlan, optical_compartment_kernels
from .native_raster_guarded_partition import _terminal_plans
from .native_raster_divider_contact import coherent_raster_contacts, paired_raster_exteriors
from .native_raster_stock_extension import RasterStockExtension, StockSeparation, measure_raster_stock_extensions
from .native_stock_partition import _stock_interval_registration
from .native_stock_raster_boundary import close_scanner_stock_barrier


@dataclass(frozen=True, slots=True)
class ScannerStockPartitionRead:
    opposite_end_rgb_hex: str
    original_stripes_rgb_hex: str = ''
    original_wall_rgb_hex: tuple[str, ...] = ()
    scene_colors: tuple[tuple[Box, ObservationId, tuple[float, float, float]], ...] = ()
    scene_cells: tuple[tuple[Box, int, ObservationId], ...] = ()
    partition: NativeMaterialPartition | None = None
    photo_limits: tuple[FiniteInterval, ...] = ()
    first_end_rgb_hex: str = ''
    shared_contacts: tuple[tuple[int, FiniteInterval], ...] = ()
    extensions: tuple[RasterStockExtension, ...] = ()
    separations: tuple[StockSeparation, ...] = ()


@dataclass(frozen=True, slots=True)
class ScannerStockPartitionAttempt:
    proof: ScannerStockPartitionRead
    work: NativeCompartmentWork


def _confirmed_terminals(stock):
    if stock is None:
        return ()
    return tuple(item for item in stock.attempts
                 if item.full_exterior is not None and item.full_exterior.measured_front is not None)


def scanner_stock_terminal_if_needed(stock, divider, query, count):
    """Rebuild walls from one terminal only when no complete raster roster exists."""
    if raster_scanner_palette(divider, query, count) is not None:
        return None
    confirmed = _confirmed_terminals(stock)
    return confirmed[0] if len(confirmed) == 1 else None


def scanner_stock_opposite_end(query, plan):
    terminal_plans = _terminal_plans(query, plan.source_shape[0])
    return None if len(terminal_plans) != 2 else terminal_plans[int(not plan.increasing)].normal_interval


def reserve_scanner_stock_opposite_end(work, interval, short_length):
    sites = (interval[1] - interval[0]) * short_length
    retained = 4096 + 12 * sites
    visits, temporary = 16 * sites, retained + 20 * sites
    if work.remaining_visits < visits or work.remaining_bytes < temporary:
        return False
    return work.reserve(NativeCompartmentStage.SCANNER_STOCK_OPPOSITE_END, visits, temporary, retain=retained)


def scanner_stock_source_limits(query, terminal, opposite):
    plan = terminal.plan
    palette, exterior = terminal.full_exterior.measured_front
    inward = opposite if plan.increasing else opposite[::-1]
    original_rows = np.all(inward == palette, axis=(1, 2))
    if not original_rows[0] or original_rows.all():
        return None
    gap = SPEC.transition_gap_px(query.boundary_axis_scale_px_per_mm.maximum)
    leading = int(np.argmin(original_rows))
    if leading <= 2 * gap:
        return None
    other = leading - gap - .5
    length = plan.source_shape[0]
    return ((other, exterior) if plan.increasing else (exterior, length - 1 - other))


def raster_scanner_palette(divider, query, count):
    """Only an entire measured sequence can provide an independent exterior code."""
    if (divider is None or divider.query_id != query.query_id or divider.lane_id != query.lane_id
            or divider.width_axis != query.boundary_axis or divider.partition.unassigned
            or len(divider.partition.compartments) != count):
        return None
    optical = divider.connected_optical
    if optical is None or optical.bounded_scene_read is None:
        return None
    walls = optical.raster_contacts
    if (len(walls) != count - 1 or not coherent_raster_contacts(walls)
            or any(wall.clipped for wall in walls) and not paired_raster_exteriors(walls)):
        return None
    return walls[0].opposite_exterior_rgb


def _terminal_matches_end(terminal, divider, palette, depth, encoded):
    plan = terminal.plan
    if (plan.source_id != divider.source_id or plan.lane_id != divider.lane_id
            or plan.query_id != divider.query_id or plan.width_axis != divider.width_axis
            or plan.source_shape != divider.source_shape):
        return False
    length, transverse = plan.source_shape
    exterior = terminal.full_exterior
    front = (length - depth if plan.increasing else depth) - .5
    original = exterior.original_rgb_hex
    rows, remainder = divmod(len(original), 12 * transverse)
    if remainder or not depth < rows <= length or exterior.measured_front != (palette, front):
        return False
    # Both reads start at the same TIFF edge. Compare even the non-uniform
    # part of their overlap without slicing either retained RGB buffer.
    shorter, longer = sorted((original, encoded), key=len)
    return longer.endswith(shorter) if plan.increasing else longer.startswith(shorter)


def measure_raster_stock_ends(pixels, query, divider, count, width_lower, work, *, terminal_stock=None, replay=None):
    """Read both complete TIFF ends against a palette independently seen at every wall."""
    palette = raster_scanner_palette(divider, query, count)
    if palette is None or divider.source_id != work.source_id:
        return None
    measured = read_stock_ends(pixels, query, divider.source_shape, divider.partition,
        divider.connected_optical.raster_contacts, palette, width_lower, work, replay=replay,
        confirmed=_confirmed_terminals(terminal_stock), divider=divider)
    optical = divider.connected_optical
    if measured is None or not measured.photo_limits or not optical.raster_stock_pairs:
        return measured
    reads = measure_raster_stock_extensions(pixels, divider.source_shape, query.trace_positions_px,
        optical.raster_stock_pairs, optical.raster_contacts, optical_compartment_kernels(query),
        np.asarray(optical.stock.planes), divider.roles, work, replay=None if replay is None else replay.extensions)
    pairs = {p.index: p for p in optical.raster_stock_pairs}
    return replace(measured, extensions=reads,
        separations=tuple(StockSeparation(e.index, pairs[e.index].edge_ids, e.separation)
                          for e in reads if e.separation is not None))


def read_stock_ends(pixels, query, shape, partition, contacts, palette, width_lower, work, *,
                    replay=None, confirmed=(), divider=None, continuous_edge=None):
    """Measure the common exterior. Each caller must establish its own palette and permissions."""
    from .native_clipped_optical_ordinals import _read_rgb, _rgb_bytes

    length, transverse = shape
    count = len(partition.compartments)
    plans = _terminal_plans(query, length)
    if (len(plans) != 2 or replay is None and pixels is not None and (pixels.dtype != np.uint16
            or pixels.shape != (length, transverse, 3))):
        return None
    intervals = tuple(plan.normal_interval for plan in plans)
    sites = sum((past - first) * transverse for first, past in intervals)
    overlap = sum(min(len(item.full_exterior.original_rgb_hex), 12 * transverse * (past - first))
                  for item in confirmed for first, past in (intervals[int(item.plan.increasing)],))
    retained = 8192 + 12 * sites + 256 * count
    visits, temporary = 8192 + 16 * sites + 512 * count + 2 * overlap, retained + 20 * sites
    if visits > work.remaining_visits or temporary > work.remaining_bytes or not work.reserve(
            NativeCompartmentStage.SCANNER_STOCK_OPPOSITE_END, visits, temporary, retain=retained):
        return None
    if replay is None:
        if pixels is None:
            raise ValueError("scanner partition lost the paid original TIFF ends")
        first, last = (pixels[start:past] for start, past in intervals)
        saved = ScannerStockPartitionRead(_rgb_bytes(last), first_end_rgb_hex=_rgb_bytes(first))
    else:
        saved = ScannerStockPartitionRead(replay.opposite_end_rgb_hex, first_end_rgb_hex=replay.first_end_rgb_hex)
        first, last = (_read_rgb(raw, (past - start, transverse)) for raw, (start, past) in zip(
            (saved.first_end_rgb_hex, saved.opposite_end_rgb_hex), intervals, strict=True))
    gap = SPEC.transition_gap_px(query.boundary_axis_scale_px_per_mm.maximum)
    depths = []
    for end in (first, last[::-1]):
        if continuous_edge is not None and not np.all(end[:, continuous_edge] == palette):
            raise ValueError("scanner end disagrees with its measured continuous edge")
        outside = np.all(end == palette, axis=(1, 2))
        depth = int(np.argmin(outside))
        if depth <= 2 * gap:
            return saved
        depths.append(depth)
    for item in confirmed:
        side = int(item.plan.increasing)
        encoded = saved.opposite_end_rgb_hex if side else saved.first_end_rgb_hex
        if not _terminal_matches_end(item, divider, palette, depths[side], encoded):
            return saved
    limits = depths[0] - gap - .5, length - depths[1] + gap - .5
    shared = tuple((i, FiniteInterval(wall.normal_interval[0] - .5, wall.normal_interval[1] - .5))
                   for i, wall in enumerate(contacts, 1) if wall.clipped)
    return replace(saved, photo_limits=scanner_stock_photo_limits(partition, limits, width_lower),
                   shared_contacts=shared)


def scanner_stock_divider_spans(spans, plan, limits, count, query):
    first, past = plan.outer_read_interval
    terminal = tuple(span for span in spans if first <= span[0] < span[1] <= past)
    if len(terminal) != 1:
        return ()
    internal = tuple(span for span in spans if span != terminal[0])
    if (len(internal) != count - 1
            or any(not limits[0] < start - .5 < end - .5 < limits[1] for start, end in internal)):
        return ()
    # Two broad-response windows suffice for the dense read. Treat any
    # unmeasured area outside this core as possible photo material.
    core_width = 2 * optical_compartment_kernels(query)[1]
    cores = []
    for first, past in internal:
        width = min(past - first, core_width)
        start = (first + past - width) // 2
        cores.append((start, start + width))
    return tuple(cores)


def reserve_scanner_stock_walls(work, spans, short_length, facets):
    areas = tuple((past - first) * short_length for first, past in spans)
    retained = 8192 + 14 * sum(areas)
    visits = sum(192 * size + 16 * size * facets for size in areas)
    temporary = retained + max(64 * area + 32 * facets * (past - first) * min(32, short_length)
                               for area, (first, past) in zip(areas, spans, strict=True))
    if work.remaining_visits < visits or work.remaining_bytes < temporary:
        return False
    return work.reserve(NativeCompartmentStage.SCANNER_STOCK_WALLS, visits, temporary, retain=retained)


def scanner_stock_wall(query, source_shape, span, original, reference, palette):
    from .native_terminal_stock_faces import _dense_terminal_stock_color

    gap = SPEC.transition_gap_px(query.boundary_axis_scale_px_per_mm.maximum)
    kernels = optical_compartment_kernels(query)
    core_plan = OpticalStockCorePlan(source_shape, span, query.trace_positions_px, gap, kernels)
    material = _dense_terminal_stock_color(original, np.asarray(reference.planes))
    stock = _complete_stock_core(core_plan, material)
    return None if stock is None else close_scanner_stock_barrier(original, stock, palette, kernels)


def scanner_stock_photo_limits(partition, limits, width_lower):
    if partition is None or any(len(item.intersected_ordinals) > 1 for item in partition.unassigned):
        return ()
    bounded = []
    for photo in partition.compartments:
        normal = photo.source_normal_extent_px
        lo, hi = max(normal.minimum, limits[0]), min(normal.maximum, limits[1])
        if not 0 < hi - lo < 2 * width_lower:
            return ()
        bounded.append(FiniteInterval(lo, hi))
    return tuple(bounded)


def scanner_stock_scene_cells(content, query, spans, limits):
    """Keep independent scene samples in each measured compartment and trace region."""
    first, past = map(math.ceil, limits)
    starts = (first, *(right for _, right in spans))
    ends = (*(left for left, _ in spans), past)
    selected = {}
    for parent, box in _scene_candidate_cells(content, (), query, source_limits=(first, past)):
        ordinal = bisect_right(starts, box.top) - 1
        if box.bottom > ends[ordinal]:
            continue
        origin, length = starts[ordinal], ends[ordinal] - starts[ordinal]
        center_twice = box.top + box.bottom - 2 * origin
        group = 5 * center_twice // (2 * length)
        region = spatial_support_region_index(query.trace_positions_px, (box.left + box.right - 1) / 2)
        key = ordinal, region, group
        distance = abs(5 * center_twice - (2 * group + 1) * length)
        quality = (-box.width * box.height, distance, box.top, box.left, str(parent))
        if key not in selected or quality < selected[key][0]:
            selected[key] = (quality, parent, box)
    return tuple(selected[key][1:] for key in sorted(selected))


def measure_scanner_stock_partition(pixels, query, terminal, reference, occupancy, count, width_lower, work):
    """Close a complete measured roster after the independent terminal proves scanner RGB."""
    plan = terminal.plan
    if occupancy is None or pixels.dtype != np.uint16 or pixels.shape != (*plan.source_shape, 3):
        return None
    opposite_window = scanner_stock_opposite_end(query, plan)
    if opposite_window is None or not reserve_scanner_stock_opposite_end(work, opposite_window, pixels.shape[1]):
        return None
    opposite = pixels[slice(*opposite_window)]
    saved = ScannerStockPartitionRead(np.asarray(opposite, dtype='<u2').tobytes().hex())
    limits = scanner_stock_source_limits(query, terminal, opposite)
    if limits is None:
        return saved
    gap = SPEC.transition_gap_px(query.boundary_axis_scale_px_per_mm.maximum)
    measured = _stock_interval_registration(pixels, query, reference, work, minimum_length=2 * gap)
    if measured is None:
        return saved
    gaps, stripes = measured
    saved = replace(saved, original_stripes_rgb_hex=stripes)
    spans = scanner_stock_divider_spans(gaps, plan, limits, count, query)
    if not spans or not reserve_scanner_stock_walls(work, spans, pixels.shape[1], len(reference.planes)):
        return saved
    palette, _ = terminal.full_exterior.measured_front
    originals = tuple(pixels[slice(*interval)] for interval in spans)
    raw = tuple(np.asarray(original, dtype='<u2').tobytes().hex() for original in originals)
    saved = replace(saved, original_wall_rgb_hex=raw)
    masks = tuple(scanner_stock_wall(query, pixels.shape[:2], span, original, reference, palette)
                  for span, original in zip(spans, originals, strict=True))
    if any(mask is None for mask in masks):
        return saved
    if not reserve_scene_inventory(work, occupancy.occupied_cell_count):
        return saved
    cells = scanner_stock_scene_cells(occupancy, query, spans, limits)
    colors = []
    scenes = _measure_scene_cells(pixels, cells, query.trace_positions_px, np.asarray(reference.planes),
        work_budget=work, record_colors=colors)
    proof = observe_material_partition(pixels.shape[:2], tuple((span[0], mask) for span, mask in zip(spans, masks, strict=True)),
        query.trace_positions_px, tuple((box, region) for box, region, _ in scenes), trace_guard_px=1,
        expected_photo_count=count, work_budget=work)
    return replace(saved, scene_colors=tuple(colors), scene_cells=scenes, partition=proof,
                   photo_limits=scanner_stock_photo_limits(proof, limits, width_lower))
