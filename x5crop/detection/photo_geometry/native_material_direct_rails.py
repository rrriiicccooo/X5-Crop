"""Probe registered divider corridors against the original exterior raster."""

from dataclasses import dataclass
import math

import numpy as np
from scipy.ndimage import label

from ...domain import FiniteInterval, ObservationId
from .model import BoundaryRole
from .native_aperture_terminals import NativeApertureTerminal
from .native_aperture_leader_connection import NativeLeadingRasterTerminal
from .native_compartment_work import NativeCompartmentStage
from .native_exterior_cross_support import NATIVE_CODE
from .native_film_material import NativeFilmMaterialReference, _distance
from .native_material_compartments import observe_material_side_bridge
from .native_material_face_connection import ExtendedMaterialCore, NativeMaterialFaceConnection
from .native_photo_material_membership import _pack
from .observation_types import NativeSourceExteriorSupport, SeparatorBandObservation
from .template_photo_support import native_sequence_projection


@dataclass(frozen=True, slots=True)
class NativeMaterialRasterJoin:
    side_increasing: bool
    original_coordinate: int
    transverse_bridge_px: FiniteInterval
    exterior_rgb_minimum: tuple[int, int, int]
    exterior_rgb_maximum: tuple[int, int, int]
    oriented_source_rgb: tuple[tuple[int, int, int], ...]

    def __post_init__(self):
        if (type(self.side_increasing) is not bool or type(self.original_coordinate) is not int
                or self.original_coordinate < 0 or not isinstance(self.transverse_bridge_px, FiniteInterval)
                or self.transverse_bridge_px.width <= 0
                or len(self.exterior_rgb_minimum) != 3 or len(self.exterior_rgb_maximum) != 3
                or not self.oriented_source_rgb
                or any(len(rgb) != 3 or any(type(code) is not int or not 0 <= code <= 65535 for code in rgb)
                       for rgb in self.oriented_source_rgb)
                or any(type(low) is not int or type(high) is not int or
                       not 0 <= low <= high <= 65535 or high - low > NATIVE_CODE
                       for low, high in zip(self.exterior_rgb_minimum, self.exterior_rgb_maximum, strict=True))):
            raise ValueError("a raster rail requires bounded original coordinates and colors")

    def matches_exterior(self, terminal: NativeSourceExteriorSupport) -> bool:
        return self.side_increasing == terminal.side_increasing and all(
            high >= terminal_low - NATIVE_CODE and low <= terminal_high + NATIVE_CODE
            for low, high, terminal_low, terminal_high in zip(
                self.exterior_rgb_minimum, self.exterior_rgb_maximum,
                terminal.rgb_minimum, terminal.rgb_maximum, strict=True,
            )
        )


@dataclass(frozen=True, slots=True)
class NativeLeaderDividerBound:
    material_id: ObservationId
    read_interval: tuple[int, int]
    joins: tuple[NativeMaterialRasterJoin, NativeMaterialRasterJoin]


@dataclass(frozen=True, slots=True)
class NativeRasterDividerCertificate:
    material_id: ObservationId
    observation_ids: tuple[ObservationId, ...]
    read_interval: tuple[int, int]
    joins: tuple[NativeMaterialRasterJoin, NativeMaterialRasterJoin]
    material_mask_hex: str
    material_mask_sha256: str
    registered_band_id: ObservationId | None = None
    face_connections: tuple[NativeMaterialFaceConnection, ...] = ()

    def __post_init__(self):
        low, high = self.read_interval
        if (not isinstance(self.material_id, ObservationId) or len(self.observation_ids) not in {1, 2}
                or len(set(self.observation_ids)) != len(self.observation_ids)
                or any(not isinstance(identity, ObservationId) for identity in self.observation_ids)
                or not 0 < low < high
                or not isinstance(self.material_mask_hex, str) or not self.material_mask_hex
                or not isinstance(self.material_mask_sha256, str)
                or len(self.material_mask_sha256) != 64
                or self.material_mask_sha256.strip("0123456789abcdef")
                or tuple(join.side_increasing for join in self.joins) != (False, True)
                or any(not low <= join.original_coordinate < high for join in self.joins)):
            raise ValueError("raster divider lost its original registered domain")
        if bool(self.registered_band_id) != bool(self.face_connections) or self.face_connections and (
            tuple(item.original_edge_id for item in self.face_connections) != self.observation_ids
            or tuple(item.increasing_side_dark for item in self.face_connections) != (True, False)
            or any(item.material_group_id != self.material_id for item in self.face_connections)
        ):
            raise ValueError("registered separator membership requires both physical faces")


@dataclass(frozen=True, slots=True)
class NativeRasterPlanAttempt:
    observation_ids: tuple[ObservationId, ...]
    read_interval: tuple[int, int] | None

    def __post_init__(self):
        if (len(self.observation_ids) not in {1, 2}
                or len(set(self.observation_ids)) != len(self.observation_ids)
                or any(not isinstance(identity, ObservationId) for identity in self.observation_ids)):
            raise ValueError("raster planning lost its original boundaries")
        if self.read_interval is not None:
            first, past = self.read_interval
            if type(first) is not int or type(past) is not int or not 0 < first < past:
                raise ValueError("raster planning requires a bounded read interval")


@dataclass(frozen=True, slots=True)
class NativeRasterDonorAttempt:
    band: SeparatorBandObservation
    reference: NativeFilmMaterialReference | None
    attempted_reads: tuple[tuple[int, int], ...]
    completed_reads: int

    def __post_init__(self):
        if (type(self.completed_reads) is not int or not 0 <= self.completed_reads <= len(self.attempted_reads)
                or len(self.attempted_reads) - self.completed_reads > 1
                or self.reference is None and self.attempted_reads
                or self.reference is not None and self.reference.radius_px != 0):
            raise ValueError("native stock attempt lost its original measured read prefix")


@dataclass(frozen=True, slots=True)
class NativeRasterDividerGroup:
    representative_band_id: ObservationId
    original_band_ids: tuple[ObservationId, ...]
    original_plans: tuple[NativeRasterPlanAttempt, ...]


@dataclass(frozen=True, slots=True)
class NativeApertureRasterMeasurement:
    source_id: str
    query_id: str
    donor_band_id: ObservationId
    terminals: tuple[NativeApertureTerminal | NativeLeadingRasterTerminal, NativeApertureTerminal]
    dividers: tuple[NativeRasterDividerCertificate, ...]
    plan_attempts: tuple[NativeRasterPlanAttempt, ...]
    donor_attempts: tuple[NativeRasterDonorAttempt, ...]
    face_references: tuple[NativeFilmMaterialReference | None, ...]
    short_kernel: int
    long_kernel: int
    leader_divider_groups: tuple[NativeRasterDividerGroup, ...] = ()
    width_face_connections: tuple[NativeMaterialFaceConnection | None, ...] = ()

    def __post_init__(self):
        if (not self.source_id or not self.query_id or not isinstance(self.donor_band_id, ObservationId)
                or type(self.short_kernel) is not int or type(self.long_kernel) is not int
                or not 0 < self.short_kernel <= self.long_kernel
                or len(self.terminals) != 2 or {item.role for item in self.terminals} != {BoundaryRole.START, BoundaryRole.END}
                or tuple(item.exterior.side_increasing for item in self.terminals) != (False, True)
                or any(item.exterior.source_id != self.source_id or item.exterior.query_id != self.query_id
                       for item in self.terminals)
                or not self.dividers
                or not self.plan_attempts or not self.donor_attempts
                or bool(self.leader_divider_groups) != isinstance(self.terminals[0], NativeLeadingRasterTerminal)
                or self.leader_divider_groups and len(self.leader_divider_groups) != len(self.dividers)
                or self.width_face_connections and (
                    not self.leader_divider_groups or len(self.dividers) < 2
                    or len(self.width_face_connections) != 2
                    or len(self.face_references) != 2 or any(item is None for item in self.face_references)
                    or any(link is not None and (link.material_group_id != divider.material_id
                                                 or link.increasing_side_dark != increasing)
                           for link, divider, increasing in zip(
                               self.width_face_connections, (self.dividers[0], self.dividers[-1]),
                               (True, False), strict=True)))
                or sum(attempt.read_interval is not None for attempt in self.plan_attempts) != len(self.dividers)
                or self.donor_attempts[-1].band.observation_id != self.donor_band_id
                or self.donor_attempts[-1].reference is None
                or self.donor_attempts[-1].completed_reads != len(self.dividers)
                or self.donor_attempts[-1].attempted_reads != tuple(item.read_interval for item in reversed(self.dividers))
                or any(item.completed_reads == len(self.dividers) for item in self.donor_attempts[:-1])
                or len({item.material_id for item in self.dividers}) != len(self.dividers)
                or any(first.read_interval[1] >= second.read_interval[0]
                       for first, second in zip(self.dividers, self.dividers[1:]))):
            raise ValueError("native raster measurement requires its complete source order")


@dataclass(frozen=True, slots=True)
class GuardedRasterColorRead:
    possible_mask_hex: str
    classified_mask_hex: str
    numerical_boundary_columns: tuple[int, ...]


@dataclass(slots=True)
class NativeMaterialRasterDivider:
    first: int
    mask: np.ndarray
    material: np.ndarray
    joins: tuple[NativeMaterialRasterJoin, NativeMaterialRasterJoin]
    guarded_color_read: GuardedRasterColorRead | None = None
    certified_interior_hex: str | None = None


def _measure_raster_join(pixels, material, plan, *, increasing, short_kernel, long_kernel):
    if increasing:
        pixels = pixels[:, ::-1]
        material = material[:, ::-1]
    rail_extent = 2 * (long_kernel + 1)
    rail = pixels[:, :rail_extent]
    length, transverse = material.shape
    for index in range(long_kernel, length - long_kernel):
        row = pixels[index]
        dark = material[index]
        material_indices = np.flatnonzero(dark)
        if not len(material_indices):
            continue
        material_first = int(material_indices[0])
        if not rail_extent + long_kernel < material_first <= transverse // 2:
            continue
        held_out_rail = np.concatenate((rail[index - long_kernel:index], rail[index + 1:index + 1 + long_kernel]))
        lower = held_out_rail.min(axis=(0, 1)).astype(np.int32)
        upper = held_out_rail.max(axis=(0, 1)).astype(np.int32)
        if np.any(upper - lower > NATIVE_CODE):
            continue
        stop = min(transverse, material_first + 2 * long_kernel + 1)
        source = row[:stop]
        exterior = np.all((source >= lower - NATIVE_CODE) & (source <= upper + NATIVE_CODE), axis=1)
        not_exterior = np.flatnonzero(~exterior)
        if not len(not_exterior):
            continue
        first_foreground = int(not_exterior[0])
        if not 0 < material_first - first_foreground <= short_kernel:
            continue
        raw_envelope = FiniteInterval(first_foreground - 1.5, material_first + .5)
        bridge = observe_material_side_bridge(source, exterior, dark[:stop], raw_envelope,
                                              short_kernel=short_kernel, long_kernel=long_kernel)
        if bridge is None:
            continue
        if increasing:
            bridge = FiniteInterval(transverse - 1 - bridge.maximum, transverse - 1 - bridge.minimum)
        return NativeMaterialRasterJoin(
            increasing, plan.first + index, bridge, tuple(map(int, lower)), tuple(map(int, upper)),
            tuple(tuple(map(int, pixel)) for pixel in source),
        )
    return None


def observe_material_raster_divider(pixels, plan, planes, traces, *, short_kernel, long_kernel, work_budget):
    """Keep a single measured stock component only once both rails close."""
    if pixels.dtype != np.uint16 or pixels.ndim != 3 or pixels.shape[2] != 3:
        return None
    normal, transverse = pixels.shape[:2]
    length = plan.past - plan.first
    if (not 0 < plan.first < plan.past < normal or length <= 2 * long_kernel
            or len(plan.starts) != transverse or len(plan.stops) != transverse
            or not traces or not 0 <= traces[0] <= traces[-1] < transverse
            or not 0 < short_kernel <= long_kernel
            or planes.ndim != 2 or planes.shape[1] != 4 or not len(planes)):
        return None
    sites = length * transverse
    rail = 2 * (long_kernel + 1)
    visits = sites * (16 * len(planes) + 256) + 128 * rail * long_kernel * length
    temporary = 24 * sites + 24 * length * min(transverse, 32) * len(planes) + 128 * transverse + 8192
    join_bytes = 2 * 128 * (transverse // 2 + 2 * long_kernel + 1)
    if not work_budget.reserve(NativeCompartmentStage.BARRIERS, visits, temporary + join_bytes,
                               retain=2 * sites + join_bytes):
        return None
    readings = pixels[plan.first:plan.past]
    rows = np.arange(plan.first, plan.past)[:, None]
    vectors = planes[:, :3]
    bias = planes[:, 3] - NATIVE_CODE * np.abs(vectors).sum(axis=1)
    dark = np.zeros((length, transverse), dtype=bool)
    for low in range(0, transverse, 32):
        high = min(transverse, low + 32)
        starts, stops = plan.starts[low:high], plan.stops[low:high]
        # Keep each original matrix product intact, including the last short
        # stripe. Only omit batch rows that cannot enter any column's mask.
        first = max(0, min(starts) - plan.first)
        past = min(length, max(stops) - plan.first)
        if first >= past:
            continue
        active = rows[first:past]
        inside = (np.asarray(starts) <= active) & (active < np.asarray(stops))
        block = readings[first:past, low:high]
        scores = block @ vectors.T
        scores += bias
        dark[first:past, low:high] = inside & (scores.max(axis=-1) <= 0)
        del scores
    return _connected_raster_stock(readings, plan, dark, traces, short_kernel, long_kernel)


def _connected_raster_stock(readings, plan, dark, traces, short_kernel, long_kernel):
    labels, _ = label(dark)
    choices = set.intersection(*(set(map(int, labels[:, trace])) for trace in traces)) - {0}
    if len(choices) != 1:
        return None
    material = labels == choices.pop()
    joins = tuple(_measure_raster_join(readings, material, plan, increasing=side,
                                     short_kernel=short_kernel, long_kernel=long_kernel) for side in (False, True))
    if any(join is None for join in joins):
        return None
    barrier = material.copy()
    lower, upper = joins
    barrier[lower.original_coordinate - plan.first, :int(lower.transverse_bridge_px.maximum) + 1] = True
    barrier[upper.original_coordinate - plan.first, int(upper.transverse_bridge_px.minimum + .5):] = True
    return NativeMaterialRasterDivider(plan.first, barrier, material, joins)


_GUARDED_COLOR_TILE_WIDTH = 32


def guarded_color_filter_facets(planes):
    vectors = planes[:, :3]
    return np.unique(np.concatenate((vectors.argmin(axis=0), vectors.argmax(axis=0))))


def guarded_color_filter_cost(length, width, plane_count, filter_count):
    sites = length * width
    tile = min(width, _GUARDED_COLOR_TILE_WIDTH)
    fixed = 8192 + 256 * width + 64 * plane_count
    return 4096 + (16 + 16 * filter_count) * sites, fixed + sites + 24 * length * tile * filter_count


def reserve_guarded_color_filter(budget, length, width, plane_count, filter_count, *, held_bytes=0):
    visits, temporary = guarded_color_filter_cost(length, width, plane_count, filter_count)
    return budget.reserve(NativeCompartmentStage.BARRIER_COLOR_FILTER, visits, held_bytes + temporary)


def guarded_color_stripes(possible, *, interior=None, per_pixel=False):
    width = possible.shape[1]
    if per_pixel or interior is not None:
        remaining = possible if interior is None else possible & ~interior
        return tuple((low, high, remaining[:, low:high])
                     for low in range(0, width, _GUARDED_COLOR_TILE_WIDTH)
                     for high in (min(width, low + _GUARDED_COLOR_TILE_WIDTH),))
    return tuple((low, high, np.any(possible[:, low:high], axis=1))
                 for low in range(0, width, _GUARDED_COLOR_TILE_WIDTH)
                 for high in (min(width, low + _GUARDED_COLOR_TILE_WIDTH),))


def active_stock_sites(stripes):
    return sum(int(np.count_nonzero(rows)) * ((high - low) if rows.ndim == 1 else 1)
               for low, high, rows in stripes)


def reserve_guarded_color_raster(budget, length, width, plane_count, long_kernel, stripes):
    sites = length * width
    tile = min(width, _GUARDED_COLOR_TILE_WIDTH)
    fixed = 8192 + 256 * width + 64 * plane_count
    rail = 2 * (long_kernel + 1)
    join = 2 * 128 * (width // 2 + 2 * long_kernel + 1)
    temporary = 26 * sites + 24 * length * tile * plane_count + fixed + join
    active = active_stock_sites(stripes)
    admitted = budget.reserve(NativeCompartmentStage.BARRIERS,
        256 * sites + 16 * plane_count * active + 128 * rail * long_kernel * length,
        temporary, retain=2 * sites + join)
    return temporary if admitted else None


def reserve_guarded_color_boundary(budget, length, width, plane_count, reserved_bytes):
    return budget.reserve(NativeCompartmentStage.BARRIER_COLOR_BOUNDARY,
                          16 * plane_count * length * width, reserved_bytes)


def observe_guarded_raster_divider(pixels, plan, planes, traces, guards, *, short_kernel, long_kernel, work_budget,
                                   stock_limits=None):
    """Use a necessary stock-color filter before evaluating every surviving native pixel."""
    normal, transverse = pixels.shape[:2]
    if not 0 < plan.first < plan.past < normal:
        return None
    return observe_guarded_raster_divider_crop(pixels[plan.first:plan.past], plan, planes, traces, guards,
        short_kernel=short_kernel, long_kernel=long_kernel, work_budget=work_budget, stock_limits=stock_limits)


def observe_guarded_raster_divider_crop(readings, plan, planes, traces, guards, *,
                                        short_kernel, long_kernel, work_budget, stock_limits=None):
    length, transverse = readings.shape[:2]
    if (readings.dtype != np.uint16 or readings.ndim != 3 or readings.shape[2] != 3
            or length != plan.past - plan.first or length <= 2 * long_kernel
            or not 0 < short_kernel <= long_kernel or not traces or not 0 <= traces[0] < traces[-1] < transverse
            or planes.ndim != 2 or planes.shape[1] != 4 or not len(planes) or not np.all(np.isfinite(planes))
            or any(not plan.first <= first < past <= plan.past or trace not in traces for trace,first,past in guards)):
        return None
    masks = guarded_stock_color_masks(readings, planes, work_budget=work_budget, stock_limits=stock_limits,
        reserve_raster=lambda rows, columns, facets, stripes:
            reserve_guarded_color_raster(work_budget, rows, columns, facets, long_kernel, stripes))
    if masks is None:
        return None
    possible, dark, numerical_boundary_columns, interior = masks
    result = _connected_raster_stock(readings, plan, dark, traces, short_kernel, long_kernel)
    if result is not None and all(result.material[first-plan.first:past-plan.first, trace].any()
                                  for trace, first, past in guards):
        result.guarded_color_read = GuardedRasterColorRead(_pack(possible), _pack(dark), numerical_boundary_columns)
        if interior is not None:
            result.certified_interior_hex = _pack(interior)
        return result
    return None


def prepare_guarded_stock_color(readings, planes, *, work_budget, held_bytes=0):
    """Screen native RGB with necessary facets of the complete stock-color test."""
    length, transverse = readings.shape[:2]
    vectors = planes[:, :3]
    bias = planes[:, 3] - NATIVE_CODE * np.abs(vectors).sum(axis=1)
    indices = guarded_color_filter_facets(planes)
    selected = vectors[indices]
    selected_bias = bias[indices]
    # RGB uint16 conversion is exact. Charge a wide guard around the result of
    # the three products, their additions and the final addition of the bias.
    roundoff = 16 * np.finfo(np.float64).eps * (np.abs(bias) + 65535 * np.abs(vectors).sum(axis=1))
    if not reserve_guarded_color_filter(work_budget, length, transverse, len(planes), len(indices),
                                        held_bytes=held_bytes):
        return None
    possible = np.empty((length, transverse), dtype=bool)
    for low in range(0, transverse, _GUARDED_COLOR_TILE_WIDTH):
        high = min(transverse, low + _GUARDED_COLOR_TILE_WIDTH)
        possible[:, low:high] = np.all(
            readings[:, low:high] @ selected.T + selected_bias <= roundoff[indices], axis=-1)
    return possible, vectors, bias, roundoff


def evaluate_guarded_stock_color(readings, prepared, stripes, *, work_budget, temporary,
                                 attempted_numerical_columns=None):
    """Apply the original full stock test to the surviving bounded RGB blocks."""
    possible, vectors, bias, roundoff = prepared
    if temporary is None:
        return None
    dark = np.zeros_like(possible)
    numerical_boundary_columns = []
    guard = roundoff.max()
    for low, high, active in stripes:
        block = readings[:, low:high]
        if not active.any():
            continue
        scores = block[active] @ vectors.T
        if scores.dtype == bias.dtype:
            scores += bias
        else:
            scores = scores + bias
        peak = scores.max(axis=-1)
        accepted = peak <= 0
        # Either strict inequality rules out the original two-sided test.
        # Equality and unordered results still need every individual bound.
        near = None
        if not np.all((peak < -guard) | (peak > guard)):
            near = ~np.any(scores > roundoff, axis=-1) & np.any(scores >= -roundoff, axis=-1)
        del scores, peak
        if near is not None and near.any():
            if attempted_numerical_columns is not None:
                attempted_numerical_columns.append(low)
            if not reserve_guarded_color_boundary(work_budget, block.shape[0], block.shape[1], len(vectors), temporary):
                return None
            exact = (block @ vectors.T + bias).max(axis=-1) <= 0
            accepted[near] = exact[active][near]
            numerical_boundary_columns.append(low)
        dark[:, low:high][active] = accepted & possible[:, low:high][active]
    return possible, dark, tuple(numerical_boundary_columns)


def guarded_stock_color_masks(readings, planes, *, work_budget, reserve_raster, held_bytes=0, stock_limits=None):
    prepared = prepare_guarded_stock_color(readings, planes, work_budget=work_budget, held_bytes=held_bytes)
    if prepared is None:
        return None
    possible = prepared[0]
    interior = None
    if stock_limits is not None:
        from .native_stock_color_index import reserve_stock_interior, stock_interior
        if not reserve_stock_interior(work_budget, possible.size, held_bytes=held_bytes):
            return None
        interior = stock_interior(readings, stock_limits) & possible
    stripes = guarded_color_stripes(possible, interior=interior)
    masks = evaluate_guarded_stock_color(readings, prepared, stripes, work_budget=work_budget,
        temporary=reserve_raster(*possible.shape, len(planes), stripes))
    if masks is None:
        return None
    possible, dark, columns = masks
    if interior is not None:
        dark |= interior
    return possible, dark, columns, interior


def extend_measured_material_at_traces(pixels, divider, edges, planes, traces, *, radius, work_budget):
    """Share a local raw connection check between both faces of their divider."""
    width = pixels.shape[1]
    if (not traces or not radius <= traces[0] or traces[-1] + radius >= width or
            any(edge.full_direction_interval_degrees is None for edge in edges)):
        return None
    spans = []
    for trace in traces:
        low, high = trace - radius, trace + radius + 1
        if spans and low <= spans[-1][1]:
            spans[-1] = spans[-1][0], high
        else:
            spans.append((low, high))
    trace_domain = FiniteInterval(spans[0][0]-.5, spans[-1][1]-.5)
    positions = tuple(native_sequence_projection(edge.effective_full_position_interval_px,
        edge.full_direction_interval_degrees,edge.reference_trace_px,edge.physical_line_region,trace_domain)
        for edge in edges)
    first = min(divider.first,math.floor(min(position.minimum for position in positions)))
    past = max(divider.first+len(divider.material),math.ceil(max(position.maximum for position in positions))+1)
    if not 0 < first < past < pixels.shape[0]:
        return None
    rows = past-first
    read_sites = rows * sum(high-low for low,high in spans)
    largest_strip = rows * max(high-low for low,high in spans)
    retained = rows * width
    visits = retained + (24 + 16*len(planes))*read_sites
    temporary = 24*largest_strip + 24*rows*32*len(planes)+retained
    if not work_budget.reserve(NativeCompartmentStage.MATERIAL_FACE_CORE,visits,temporary,retain=retained):
        return None
    result = np.zeros((rows,width),dtype=bool)
    inside_start = divider.first-first
    inside_end = inside_start+len(divider.material)
    for low, high in spans:
        same = np.empty((rows,high-low),dtype=bool)
        for left in range(low,high,32):
            end=min(high,left+32)
            same[:,left-low:end-low] = _distance(pixels[first:past,left:end],planes) <= 0.0
        measured_labels, _ = label(same)
        old_component = measured_labels[inside_start:inside_end][divider.material[:,low:high]]
        joined = np.unique(old_component)
        if not len(joined) or joined[0]==0:
            return None
        result[:,low:high] = np.isin(measured_labels,joined)
    return ExtendedMaterialCore(first,result)
