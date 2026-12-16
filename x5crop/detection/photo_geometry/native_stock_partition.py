"""Measure a source partition from contiguous stock in the original raster."""

from dataclasses import dataclass
import numpy as np

from ...domain import Box, FiniteInterval, ObservationId
from .model import BoundaryAxis, NATIVE_CODE, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC
from .native_aperture_raster import RasterDividerPlan, _scene_cells
from .native_compartment_work import NativeCompartmentStage
from .native_film_material import NativeFilmMaterialReference, _distance
from .native_material_compartments import NativeMaterialPartition, observe_material_partition
from .native_material_direct_rails import observe_guarded_raster_divider
from .native_photo_material_membership import _pack
from .native_raster_guarded_partition import (
    GuardedRasterDivider, GuardedRasterTerminal, GuardedRasterTerminalFront,
    _bind_terminal_front, _observe_terminal_scene, _terminal_plans, guarded_direct_positions,
    guarded_scene_limits, reserve_guarded_ordinal_membership, reserve_guarded_terminal_front,
)
from .native_raster_raw_guards import RawDividerGuard
from .native_source_material_reference import capture_source_exterior_rgb, source_exterior_palette


@dataclass(frozen=True, slots=True)
class NativeStockPartition:
    source_id: str
    lane_id: str
    query_id: str
    width_axis: BoundaryAxis
    source_shape: tuple[int, int]
    direction: int
    stock_reference: NativeFilmMaterialReference
    original_median_rgb_hex: str
    candidate_runs: tuple[tuple[int, int], ...]
    divider_attempts: tuple[GuardedRasterDivider | None, ...]
    unclosed_divider_rgb_reads: tuple[tuple[int, str], ...]
    terminal_reads: tuple[GuardedRasterTerminal, ...]
    original_scene_colors: tuple[tuple[Box, ObservationId, tuple[float, float, float]], ...]
    original_scene_cells: tuple[tuple[Box, int, ObservationId], ...]
    raw_positions: tuple[tuple[ObservationId, int, FiniteInterval], ...]
    partition: NativeMaterialPartition

    def __post_init__(self):
        normal, transverse = self.source_shape
        attempts = self.divider_attempts
        unclosed = tuple(index for index, item in enumerate(attempts) if item is None)
        if (not self.source_id or not self.lane_id or not self.query_id
                or not isinstance(self.width_axis, BoundaryAxis) or self.direction not in (-1, 1)
                or normal < 2 or transverse < 2 or len(attempts) != len(self.candidate_runs)
                or sum(item is not None for item in attempts) != len(self.partition.compartments) - 1
                or tuple(index for index, _ in self.unclosed_divider_rgb_reads) != unclosed
                or tuple(item.front.plan.increasing_side for item in self.terminal_reads) != (False, True)
                or not all(0 < first < past < normal for first, past in self.candidate_runs)
                or any(left[1] >= right[0] for left, right in zip(self.candidate_runs, self.candidate_runs[1:]))
                or any(item.front.exterior.source_id != self.source_id or item.front.exterior.query_id != self.query_id
                       for item in self.terminal_reads)):
            raise ValueError("stock partition lost its ordered source measurements")


def _stock_trace_sampling(query, source_shape):
    radius = SPEC.local_window_px(query.trace_axis_scale_px_per_mm.maximum) // 2
    step = SPEC.transition_gap_px(query.boundary_axis_scale_px_per_mm.maximum)
    normal, transverse = source_shape
    traces = query.trace_positions_px
    if not step or normal < step or not traces or traces[0] < radius or traces[-1] + radius >= transverse:
        return None
    return radius, step, normal // step


def reserve_stock_exterior_palettes(source_shape, query, budget):
    normal, transverse = source_shape
    plans = _terminal_plans(query, normal)
    if len(plans) != 2:
        return ()
    perimeter_sites = sum(transverse + 2 * plan.exterior_rail_width * (plan.normal_interval[1] - plan.normal_interval[0])
                          for plan in plans)
    if not budget.reserve(NativeCompartmentStage.STOCK_EXTERIOR_PALETTE,
                          4096 + 24 * perimeter_sites, 8192, retain=4096):
        return ()
    return plans


def stock_exterior_palettes_supported(palettes):
    return len(palettes) == 2 and all(
        high - low <= NATIVE_CODE for lower, upper in palettes for low, high in zip(lower, upper, strict=True))


def observe_stock_exterior_palettes(pixels, query, budget):
    plans = reserve_stock_exterior_palettes(pixels.shape[:2], query, budget)
    return tuple(source_exterior_palette(pixels, plan) for plan in plans)


def _stock_row_intervals(row_count, intervals):
    if intervals is None:
        return ((0, row_count),)
    if (not intervals or any(not 0 <= first < past <= row_count for first, past in intervals)
            or any(left[1] >= right[0] for left, right in zip(intervals, intervals[1:]))):
        raise ValueError("stock stripes require ordered nonoverlapping original row intervals")
    return intervals


def stock_registration_bounds(source_shape, query, facets, row_intervals):
    parameters = _stock_trace_sampling(query, source_shape)
    if parameters is None:
        return None
    radius, step, row_count = parameters
    rows = sum(past - first for first, past in _stock_row_intervals(row_count, row_intervals))
    traces = len(query.trace_positions_px)
    stripe_pixels = rows * step * (2 * radius + 1)
    retained = 4096 + 24 * rows * traces
    temporary = retained + 64 * stripe_pixels + 64 * rows * (facets + traces)
    return (64 * stripe_pixels + (48 + 16 * facets) * rows) * traces, temporary, retained


def reserve_stock_interval_registration(source_shape, query, reference, budget, *, row_intervals=None):
    bounds = stock_registration_bounds(source_shape, query, len(reference.planes), row_intervals)
    if bounds is None:
        return False
    visits, temporary, retained = bounds
    return budget.reserve(NativeCompartmentStage.STOCK_STRIPE_PLAN, visits, temporary, retain=retained)


def stock_candidate_runs(query, source_shape, reference, original_median_rgb_hex, *, minimum_length=None,
                         row_intervals=None, trace_search_radius=0):
    sampling = _stock_trace_sampling(query, source_shape)
    if sampling is None:
        raise ValueError("stock stripe read has no original trace domain")
    _, step, row_count = sampling
    intervals = _stock_row_intervals(row_count, row_intervals)
    rows = sum(past - first for first, past in intervals)
    trace_count = len(query.trace_positions_px)
    if (len(original_median_rgb_hex) != 24 * trace_count * rows
            or original_median_rgb_hex.strip('0123456789abcdef')):
        raise ValueError("stock stripe read lost its exact original RGB medians")
    original = np.frombuffer(bytes.fromhex(original_median_rgb_hex), dtype='<u4')
    if np.any(original > 2 * 65535):
        raise ValueError("stock stripe read lost its original RGB medians")
    planes = np.asarray(reference.planes)
    support = np.ones(rows, dtype=bool)
    if trace_search_radius:
        # These neighborhoods only schedule original component reads. Never
        # join across an unmeasured interval or label a synthetic stock pixel.
        from scipy.ndimage import maximum_filter1d

        if len(intervals) != 1 or trace_search_radius < 0:
            raise ValueError('a local stripe search needs a single continuous read')
        observed = np.zeros(rows, dtype=bool)
    for median in original.reshape(trace_count, rows, 3):
        direct = _distance(median * .5, planes) == 0
        if trace_search_radius:
            observed |= direct
            direct = maximum_filter1d(direct, 2 * trace_search_radius + 1, mode='constant')
        support &= direct
    if trace_search_radius:
        support &= observed
    return _stock_runs(query, support, step, row_count, intervals, minimum_length)


def _stock_runs(query, support, step, row_count, intervals, minimum_length):
    if minimum_length is None:
        minimum_length = 2 * SPEC.local_window_px(query.boundary_axis_scale_px_per_mm.maximum)
    result = []
    cursor = 0
    for first, past in intervals:
        length = past - first
        changes = np.flatnonzero(np.diff(support[cursor:cursor + length], prepend=False, append=False))
        for start, end in zip(changes[::2], changes[1::2], strict=True):
            # An unobserved row beyond a local stripe cannot close a stock run.
            if (end - start) * step >= minimum_length and (start or first == 0) and (end < length or past == row_count):
                result.append((int((first + start) * step), int((first + end) * step)))
        cursor += length
    return tuple(result)


def intersect_stock_stripes(source, shape, query, reference, budget, *, minimum_length, row_intervals,
                            replay=None, trace_medians=None):
    """Record each original row through its first failed trace, or through the entire lattice."""
    sampling = _stock_trace_sampling(query, shape)
    if sampling is None:
        return None
    radius, step, row_count = sampling
    intervals = _stock_row_intervals(row_count, row_intervals)
    total = sum(past-first for first, past in intervals)
    traces = query.trace_positions_px
    width = 2 * radius + 1
    facets = len(reference.planes)
    stage = NativeCompartmentStage.STOCK_STRIPE_PLAN
    # Keep the original dense output allowance, including the final join.
    keep = 4096 + 24 * total * len(traces)
    index_bytes = 8192 + 128 * total + 64 * (facets + len(intervals) + len(traces))
    scratch = index_bytes + keep + 64 * total * (step * width + facets + step)
    planning = 4096 + 64 * (total + len(intervals) + len(traces)) + 16 * total * len(traces)
    if not budget.reserve(stage, planning, keep + scratch, retain=keep):
        return None
    rows = np.concatenate([np.arange(first, past, dtype=np.intp) for first, past in intervals])
    support = np.ones(total, dtype=bool)
    planes = np.asarray(reference.planes)
    records = []
    cursor = 0
    for index, trace in enumerate(traces):
        count = int(support.sum())
        if not count:
            break
        visits = count * (64 * step * width + 48 + 16 * facets + 8 * step)
        if not budget.reserve(stage, visits, scratch):
            return None
        active = np.flatnonzero(support)
        if source is not None:
            indices = rows[active, None] * step + np.arange(step)
            stripe = source[indices, trace-radius:trace+radius+1]
            median = _twice_stripe_medians(stripe, count, step, width)
            records.append(median.tobytes().hex())
        else:
            encoded = replay[cursor:cursor + 24*count]
            if len(encoded) != 24*count or encoded.strip('0123456789abcdef'):
                raise ValueError("stock intersection lost an original stripe")
            median = np.frombuffer(bytes.fromhex(encoded), dtype='<u4').reshape(count, 3)
            if np.any(median > 2 * 65535):
                raise ValueError("stock intersection has invalid RGB medians")
        cursor += 24 * count
        if trace_medians is not None:
            trace_medians[index, active] = median
        support[active] = _distance(median * .5, planes) == 0
    if source is None and cursor != len(replay):
        raise ValueError("stock intersection retained unplanned medians")
    saved = replay if source is None else ''.join(records)
    return _stock_runs(query, support, step, row_count, intervals, minimum_length), saved


def stock_divider_core_interval(query, span):
    long = SPEC.local_window_px(query.trace_axis_scale_px_per_mm.maximum) // 2
    core_width = max(4 * long + 1, 2 * SPEC.local_window_px(query.boundary_axis_scale_px_per_mm.maximum))
    low, high = span
    width = min(core_width, high - low)
    first = low + (high - low - width) // 2
    return first, first + width


def reserve_unclosed_stock_read(budget, length, transverse):
    sites = length * transverse
    retained = 4096 + 12 * sites
    return budget.reserve(NativeCompartmentStage.STOCK_UNCLOSED_RGB, 24 * sites,
                          retained + 12 * sites, retain=retained)


def _twice_stripe_medians(stripe, rows, step, width):
    count = step * width
    channels = stripe.reshape(rows, step, width, 3).transpose(0, 3, 1, 2)
    values = np.array(channels, copy=True, order="C").reshape(rows, 3, count)
    middle = count // 2
    if count % 2:
        values.partition(middle, axis=-1)
        medians = np.multiply(values[..., middle], 2, dtype=np.uint32)
    else:
        values.partition((middle - 1, middle), axis=-1)
        medians = np.add(values[..., middle - 1], values[..., middle], dtype=np.uint32)
    return medians.astype("<u4", copy=False)


def _stock_interval_registration(pixels, query, reference, budget, *, minimum_length=None, row_intervals=None,
                                 trace_search_radius=0):
    source_shape = pixels.shape[:2]
    if not reserve_stock_interval_registration(source_shape, query, reference, budget, row_intervals=row_intervals):
        return None
    radius, step, row_count = _stock_trace_sampling(query, source_shape)
    intervals = _stock_row_intervals(row_count, row_intervals)
    medians = []
    for trace in query.trace_positions_px:
        blocks = []
        for first, past in intervals:
            stripe = pixels[first * step:past * step, trace - radius:trace + radius + 1]
            blocks.append(_twice_stripe_medians(stripe, past - first, step, 2 * radius + 1))
        medians.append(blocks[0] if len(blocks) == 1 else np.concatenate(blocks))
    original = np.stack(medians).tobytes().hex()
    return stock_candidate_runs(query, source_shape, reference, original, minimum_length=minimum_length,
                                row_intervals=row_intervals, trace_search_radius=trace_search_radius), original


def observe_native_stock_partition(field, query, content, measurements, original_edges,
                                  reference, direction, frame_width, count, budget, *, exterior_palettes):
    if (content is None or budget.exhausted or field.source_rgb.dtype != np.uint16
            or not stock_exterior_palettes_supported(exterior_palettes)):
        return None
    pixels = field.source_rgb if query.boundary_axis == BoundaryAxis.Y else field.source_rgb.transpose(1, 0, 2)
    normal, transverse = pixels.shape[:2]
    seed = _stock_interval_registration(pixels, query, reference, budget)
    if seed is None:
        return None
    spans, registered = seed
    if len(spans) < count - 1 or len(spans) > 2 * count:
        return None
    terminal_plans = _terminal_plans(query, normal)
    if len(terminal_plans) != 2:
        return None
    fronts = []
    for plan, palette in zip(terminal_plans, exterior_palettes, strict=True):
        if not reserve_guarded_terminal_front(budget, plan, transverse, len(query.trace_positions_px), 0):
            return None
        capture = capture_source_exterior_rgb(pixels, plan, palette=palette)
        front = None if capture is None else _bind_terminal_front(field.source_id, query, plan, capture,
            original_edges, measurements)
        if not isinstance(front, GuardedRasterTerminalFront):
            return None
        fronts.append(front)
    lower = max(position for _, position in fronts[0].contacts)
    upper = min(position for _, position in fronts[1].contacts)
    spans = tuple((first, past) for first, past in spans if lower < first < past < upper)
    if len(spans) < count - 1:
        return None
    scale = query.trace_axis_scale_px_per_mm.maximum
    short, long = SPEC.transition_gap_px(scale), SPEC.local_window_px(scale) // 2
    traces = query.trace_positions_px
    attempts, unclosed = [], []
    dividers, masks = [], []
    planes = np.asarray(reference.planes)
    # The connected wall establishes separation. Its photographic faces are
    # determined elsewhere, so a single predeclared core per observed run
    # suffices here. Both side connections still use the complete transverse raster.
    for index, span in enumerate(spans):
        first, past = stock_divider_core_interval(query, span)
        region = RasterDividerPlan(first, past, (first,) * transverse, (past,) * transverse, (), None)
        read = observe_guarded_raster_divider(pixels, region, planes, traces, (),
            short_kernel=short, long_kernel=long, work_budget=budget)
        if budget.exhausted:
            return None
        if read is None or any(not join.matches_exterior(end.exterior)
                for join, end in zip(read.joins, fronts, strict=True)):
            if not reserve_unclosed_stock_read(budget, past - first, transverse):
                return None
            original_rgb = np.asarray(pixels[first:past], dtype='<u2').tobytes().hex()
            attempts.append(None)
            unclosed.append((index, original_rgb))
            continue
        tied = RawDividerGuard((), (), (first, past), ())
        certificate = GuardedRasterDivider(tied, _pack(read.material), read.joins, read.guarded_color_read)
        attempts.append(certificate)
        dividers.append(certificate)
        masks.append((read.first, read.mask))
    if len(dividers) != count - 1:
        return None
    terminals = tuple(_observe_terminal_scene(pixels, front, divider, query, content, budget)
                      for front, divider in zip(fronts, (dividers[0], dividers[-1]), strict=True))
    if any(terminal is None for terminal in terminals):
        return None
    colors = []
    cells = _scene_cells(pixels, content, terminals, query, planes, work_budget=budget, record_colors=colors,
                         source_limits=guarded_scene_limits(terminals))
    partition = observe_material_partition(pixels.shape[:2], tuple(masks), traces,
        tuple((box, region) for box, region, _ in cells), trace_guard_px=1, expected_photo_count=count,
        work_budget=budget)
    if (partition is None or budget.exhausted or any(len(item.intersected_ordinals) > 1 for item in partition.unassigned)
            or any(part.source_normal_extent_px.width >= 2 * frame_width.minimum for part in partition.compartments)):
        return None
    positions = guarded_direct_positions(original_edges, measurements)
    if not reserve_guarded_ordinal_membership(budget, cells, positions):
        return None
    return NativeStockPartition(field.source_id, query.lane_id, query.query_id, query.boundary_axis, pixels.shape[:2], direction,
        reference, registered, spans, tuple(attempts), tuple(unclosed), terminals, tuple(colors), cells, positions, partition)
