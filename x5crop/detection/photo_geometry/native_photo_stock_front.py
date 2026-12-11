"""Refute an apparent aperture by an independently measured stock-side front."""

from dataclasses import dataclass
import math

import numpy as np
from scipy.ndimage import label

from ...domain import Box, FiniteInterval, ObservationId, WorkspaceExtent
from .model import (
    BoundaryAxis, BoundaryRole, NATIVE_CODE, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC,
    SPATIAL_SUPPORT_REGION_COUNT, spatial_support_region_index,
)
from .native_exterior_cross_support import _signed_flank_contrast
from .native_photo_material_membership import NativePhotoMaterialEdgeRefutation, _pack, _unpack
from .native_scoped_photo_texture import ScopedPhotoTextureSeed, _oriented_cell, _relative_cell
from .template_cross_model import CrossFailureKind, CrossLineProjectionBasis


@dataclass(frozen=True, slots=True)
class StockFrontRay:
    transition_id: ObservationId
    trace_px: int
    position_px: FiniteInterval


@dataclass(frozen=True, slots=True)
class StockFrontOriginal:
    observation_id: ObservationId
    rays: tuple[StockFrontRay, ...]
    spans_registered_frame: bool
    exterior_position_by_seed_px: tuple[float, ...]


@dataclass(frozen=True, slots=True)
class StockFrontPlan:
    source_id: str
    source_extent: WorkspaceExtent
    scope_id: str
    query_id: str
    role: BoundaryRole
    width_axis: BoundaryAxis
    source_box: Box
    registered_traces: tuple[int, ...]
    cell_size: int
    short_kernel: int
    long_kernel: int
    seeds: tuple[ScopedPhotoTextureSeed, ...]
    candidate_edges: tuple[StockFrontOriginal, ...]

    @property
    def value_visit_bound(self):
        box = self.source_box
        mesh = box.height * (box.width // self.cell_size)
        seed_sites = sum(seed.oriented_cell.width * seed.oriented_cell.height for seed in self.seeds)
        return (8192 + 112 * box.width * box.height + 80 * mesh + 16 * seed_sites
                + 64 * len(self.candidate_edges) * (mesh + len(self.seeds)))

    @property
    def temporary_byte_bound(self):
        box = self.source_box
        return 65536 + 88 * box.width * box.height + self.retained_byte_bound

    @property
    def retained_byte_bound(self):
        box = self.source_box
        return (8192 + 2 * ((box.width * box.height + 7) // 8) * 2
                + 24 * box.height * (box.width // self.cell_size)
                + 1024 * len(self.seeds)
                + support_storage(self.candidate_edges, len(self.seeds)))


@dataclass(frozen=True, slots=True)
class StockFrontObservation:
    plan: StockFrontPlan
    stock_color_mask_hex: str
    scene_color_mask_hex: str
    twice_tiled_median_rgb_hex: str
    refutations: tuple[NativePhotoMaterialEdgeRefutation, ...]


def support_storage(edges, seed_count):
    return sum(4096 + 512 * len(edge.rays) + 48 * seed_count for edge in edges)


def stock_rgb_limits(reference):
    samples = np.asarray([color for core in reference.cores for color in core.transverse_median_rgb], dtype=np.int32)
    return samples.min(axis=0) - NATIVE_CODE, samples.max(axis=0) + NATIVE_CODE


def _candidate_rays(observation, raw, scope, role, length):
    points = tuple(raw.get(key) for key in observation.transition_ids)
    if (observation.role != role or not points
            or any(point is None or point.polarity == 0
                   or point.trace_coordinate_px not in scope.registered_trace_coordinates_px for point in points)):
        return ()
    rays = []
    for point in points:
        interval = point.physical_position_interval_px
        if role == BoundaryRole.TOP:
            interval = FiniteInterval(length - 1 - interval.maximum, length - 1 - interval.minimum)
        rays.append(StockFrontRay(point.transition_id, point.trace_coordinate_px, interval))
    return tuple(rays)


def _stock_front_original(observation, rays, seeds, scope, role, length, bindings, reference_trace):
    from .template_output import _aperture_binding_positions

    # Each original occupied cell which challenges the edge must lie beyond
    # its full fitted line domain at both sides of the cell.
    limits = []
    for seed in seeds:
        cell = seed.oriented_cell
        span = FiniteInterval(cell.left - .5, cell.right - .5)
        values = tuple(value for binding in bindings for value in _aperture_binding_positions(binding,
            lane_reference_trace_px=reference_trace, support=span,
            line_projection_basis=CrossLineProjectionBasis.COMPLETE_PHYSICAL_DIRECTION))
        if not values:
            return None
        bounds = max(values) if role == BoundaryRole.BOTTOM else length - 1 - min(values)
        limits.append(max(bounds, max(ray.position_px.maximum for ray in rays)))
    spans = (tuple(ray.trace_px for ray in rays) == scope.registered_trace_coordinates_px
             and observation.source_spanning_continuous
             and observation.independent_support_region_count == SPATIAL_SUPPORT_REGION_COUNT)
    return StockFrontOriginal(observation.observation_id, rays, spans, tuple(limits))


def plan_stock_front(source_id, assessment, measurement, role, occupancy):
    if (assessment.member_fits is None or assessment.competition.failure_kind != CrossFailureKind.NON_EQUIVALENT_FITS
            or not assessment.registration.peak_associations_complete):
        return None
    scope = assessment.registration.scope
    query = scope.original_bottom_query if role == BoundaryRole.BOTTOM else scope.original_top_query
    if measurement.query != query or not measurement.coverage.complete or occupancy.lane_id != query.lane_id:
        return None
    domain = scope.domain
    interior = domain.common_interior_px
    if interior is None:
        return None
    length = domain.source_extent.height if query.boundary_axis == BoundaryAxis.Y else domain.source_extent.width
    stride = SPEC.local_window_px(query.trace_axis_scale_px_per_mm.maximum)
    scale = query.boundary_axis_scale_px_per_mm.maximum
    short, long = SPEC.transition_gap_px(scale), SPEC.local_window_px(scale)
    first = math.ceil(interior.minimum + .5)
    past = first + (math.floor(interior.maximum + .5) - first) // stride * stride
    lo = max(0, math.floor(min(item.minimum for item in query.search_intervals_px)))
    hi = min(length, math.ceil(max(item.maximum for item in query.search_intervals_px)))
    if role == BoundaryRole.TOP:
        lo, hi = length - hi, length - lo
    raw = {point.transition_id: point for point in measurement.transitions}
    available = {}
    for fit in assessment.member_fits:
        for binding in fit.direct_bindings:
            if binding.role == role and binding.measurement_scope_id == scope.scope_id:
                available.setdefault(binding.observation_id, set()).add(binding)
    observed = tuple((observation, rays) for observation in assessment.registration.registered.observations
                     if observation.observation_id in available
                     and (rays := _candidate_rays(observation, raw, scope, role, length)))
    if len(observed) < 2:
        return None
    # A literal original peak and its two contrast flanks define the read.
    # The unused remainder of the search corridor provides no front evidence.
    normal_minimum = min(ray.position_px.minimum for _, rays in observed for ray in rays)
    normal_maximum = max(ray.position_px.maximum for _, rays in observed for ray in rays)
    hi = min(hi, math.ceil(normal_maximum) + 2 * long + 1)
    lo = max(lo, math.floor(normal_minimum) - 2 * long)
    box = Box(first, lo, past, hi)
    traces = scope.registered_trace_coordinates_px
    if (not box.valid() or not first <= traces[0] <= traces[-1] < past or hi - lo <= 4 * long):
        return None
    direction = 1 if role == BoundaryRole.BOTTOM else -1
    seeds = []
    for item in occupancy.observations:
        for cell in item.source_cells:
            oriented = _oriented_cell(cell, query.boundary_axis, direction, length)
            center = (oriented.left + oriented.right - 1) / 2
            if (first <= oriented.left < oriented.right <= past and lo <= oriented.top < oriented.bottom <= hi
                    and traces[0] <= center <= traces[-1]):
                seeds.append(ScopedPhotoTextureSeed(item.observation_id, cell, oriented))
    if len(seeds) < SPATIAL_SUPPORT_REGION_COUNT:
        return None
    candidates = tuple(candidate for observation, rays in observed
                       if (candidate := _stock_front_original(observation, rays, seeds, scope, role, length,
                           available[observation.observation_id], assessment.cross_input.lane_reference_trace_px)) is not None)
    outward = [min(ray.position_px.minimum for ray in item.rays) for item in candidates if item.spans_registered_frame]
    if len(candidates) < 2 or not outward or not any(
            max(ray.position_px.maximum for ray in item.rays) + long < max(outward) for item in candidates):
        return None
    return StockFrontPlan(source_id, domain.source_extent, scope.scope_id, query.query_id, role, domain.width_axis, box, traces,
                          stride, short, long, tuple(seeds), candidates)


def _photo_seed_roots(plan, regions):
    by_component = {}
    for index, seed in enumerate(plan.seeds):
        cell = seed.oriented_cell
        pixels = regions[_relative_cell(cell, plan.source_box)]
        key = int(pixels[0, 0])
        if key and np.all(pixels == key):
            region = spatial_support_region_index(plan.registered_traces, (cell.left + cell.right - 1) / 2)
            by_component.setdefault(key, []).append((index, region))
    return {key: tuple(index for index, _ in values) for key, values in by_component.items()
            if len({region for _, region in values}) == SPATIAL_SUPPORT_REGION_COUNT}


def _stock_front_labels(plan, medians):
    short, long = plan.short_kernel, plan.long_kernel
    positive = np.ones((len(medians) - 2 * long + 1, medians.shape[1]), dtype=bool)
    for kernel in (short, long):
        gradient = _signed_flank_contrast(medians, kernel)[long-kernel:len(medians)-long-kernel+1]
        positive &= np.all(gradient >= NATIVE_CODE, axis=2)
    return label(positive)[0]


def _verified_stock_front(plan, labels, photo, stock, seeded_roots):
    start, top = plan.source_box.left, plan.source_box.top
    row = np.arange(top + plan.long_kernel, plan.source_box.bottom - plan.long_kernel + 1) - .5
    accepted = {}
    for original in plan.candidate_edges:
        if not original.spans_registered_frame:
            continue
        components = set.intersection(*(set(labels[(ray.position_px.minimum <= row) & (row <= ray.position_px.maximum),
            (ray.trace_px - start) // plan.cell_size]) for ray in original.rays)) - {0}
        for component in components:
            inside, outside = set(seeded_roots), None
            full_positions = []
            for trace in plan.registered_traces:
                x = trace - start
                match = row[labels[:, x // plan.cell_size] == component]
                full_positions.append(match[0])
                positions = match - top
                y0, y1 = int(math.floor(positions[0])), int(math.ceil(positions[-1]))
                inner = slice(max(0, y0 - plan.long_kernel), max(0, y0 - plan.short_kernel))
                outer = slice(y1 + plan.short_kernel, y1 + plan.long_kernel)
                body = set(photo[inner, x]) - {0}
                film = set(stock[outer, x]) - {0}
                inside.intersection_update(body)
                outside = film if outside is None else outside.intersection(film)
            if len(inside) == 1 and len(outside) == 1:
                accepted[component] = next(iter(inside)), dict(zip(plan.registered_traces, full_positions, strict=True))
    if len(accepted) != 1:
        return None
    return next(iter(accepted.values()))


def stock_front_refutations(plan, photo_mask, stock_mask, medians):
    if np.any(photo_mask & stock_mask):
        raise ValueError('stock-side front lost distinct original stock and image material')
    photo, stock = label(photo_mask)[0], label(stock_mask)[0]
    seeds = _photo_seed_roots(plan, photo)
    if not seeds:
        return ()
    verified_front = _verified_stock_front(plan, _stock_front_labels(plan, medians), photo, stock, seeds)
    if verified_front is None:
        return ()
    front, signed_front_minimum = verified_front
    box = plan.source_box
    refutations = []
    for edge in plan.candidate_edges:
        if not any(plan.seeds[index].oriented_cell.top - .5 > edge.exterior_position_by_seed_px[index]
                   for index in seeds[front]):
            continue
        for ray in edge.rays:
            y0 = math.ceil(ray.position_px.minimum - .5) - box.top
            y1 = math.floor(ray.position_px.maximum + .5) + 1 - box.top
            if (ray.position_px.maximum + plan.short_kernel >= signed_front_minimum[ray.trace_px]
                    or not 0 <= y0 < y1 <= box.height
                    or not np.all(photo[y0:y1, ray.trace_px - box.left] == front)):
                break
        else:
            refutations.append(NativePhotoMaterialEdgeRefutation(plan.scope_id, plan.role, edge.observation_id,
                tuple(sorted((ray.transition_id for ray in edge.rays), key=str)), edge.rays[0].transition_id))
    return tuple(refutations)


def measure_stock_front(source, plan, rgb_limits):
    if source.dtype != np.uint16 or source.shape != (plan.source_extent.height, plan.source_extent.width, 3):
        raise ValueError('stock-side front left its original native TIFF extent')
    source = source if plan.width_axis == BoundaryAxis.X else source.transpose(1, 0, 2)
    if plan.role == BoundaryRole.TOP:
        source = source[::-1]
    box = plan.source_box
    rgb = source[box.top:box.bottom, box.left:box.right].astype(np.int32)
    lower, upper = rgb_limits
    film = np.all((rgb >= lower) & (rgb <= upper), axis=2)
    body = np.all(rgb > upper, axis=2)
    medians = np.median(rgb.reshape(box.height, box.width // plan.cell_size, plan.cell_size, 3), axis=2)
    return StockFrontObservation(plan, _pack(film), _pack(body), np.asarray(2 * medians, dtype='<u4').tobytes().hex(),
                                 stock_front_refutations(plan, body, film, medians))


def validate_stock_front(observation, plan):
    box = plan.source_box
    cells = box.width // plan.cell_size
    if observation.plan != plan or len(observation.twice_tiled_median_rgb_hex) != 24 * box.height * cells:
        raise ValueError('stock-side front changed its original read scope')
    packed = np.frombuffer(bytes.fromhex(observation.twice_tiled_median_rgb_hex), dtype='<u4')
    if np.any(packed > 131070):
        raise ValueError('stock-side front left original RGB precision')
    medians = packed.reshape(box.height, cells, 3) * .5
    scene = _unpack(observation.scene_color_mask_hex, (box.height, box.width))
    film = _unpack(observation.stock_color_mask_hex, (box.height, box.width))
    if observation.refutations != stock_front_refutations(plan, scene, film, medians):
        raise ValueError('stock-side front changed its original connected material or raw refutations')
