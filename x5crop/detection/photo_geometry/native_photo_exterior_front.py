"""Measure an exposed scan boundary within one original photograph scope."""

from dataclasses import dataclass
from hashlib import sha256
import math

import numpy as np
from scipy.ndimage import find_objects, label

from ...domain import Box, FiniteInterval, ObservationId
from .model import (
    BoundaryAxis, BoundaryRole, NATIVE_CODE, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC,
    SPATIAL_SUPPORT_REGION_COUNT, spatial_support_region_index,
)
from .native_photo_material_membership import _pack, _unpack


@dataclass(frozen=True, slots=True)
class PhotoExteriorRay:
    transition_id: ObservationId
    trace: int
    position: FiniteInterval


@dataclass(frozen=True, slots=True)
class PhotoExteriorCell:
    content_observation_id: ObservationId
    oriented_box: Box
    spatial_region: int


@dataclass(frozen=True, slots=True)
class PhotoExteriorPlan:
    source_id: str
    scope_id: str
    observation_id: ObservationId
    role: BoundaryRole
    query_id: str
    source_normal_length: int
    read_box: Box
    radius: int
    gap: int
    window: int
    rays: tuple[PhotoExteriorRay, ...]
    occupied_cells: tuple[PhotoExteriorCell, ...]

    @property
    def profile_row_count(self):
        return sum(math.floor(ray.position.minimum) - self.gap + self.window for ray in self.rays)

    @property
    def front_read_rows(self):
        return math.ceil(max(ray.position.maximum for ray in self.rays)) + self.gap + self.window

    @property
    def value_visit_bound(self):
        return (256 * self.read_box.width * self.read_box.height + 96 * len(self.occupied_cells)
                + 32 * (2 * self.radius + 1) * self.profile_row_count)

    @property
    def temporary_byte_bound(self):
        return 128 * self.read_box.width * self.read_box.height + self.retained_byte_bound

    @property
    def retained_byte_bound(self):
        mask_bytes = 2 * ((self.read_box.width * self.read_box.height + 7) // 8)
        return mask_bytes + 192 * self.profile_row_count + 512 * len(self.occupied_cells) + 8192


@dataclass(frozen=True, slots=True)
class PhotoExteriorRgbProfile:
    outer_rows: tuple[tuple[int, int, int], ...]
    inner_rows: tuple[tuple[int, int, int], ...]


@dataclass(frozen=True, slots=True)
class PhotoExteriorFront:
    channel_direction: int
    exterior_rgb_bound: tuple[int, int, int]
    interior_rgb_bound: tuple[int, int, int]
    fronts: tuple[FiniteInterval, ...]
    original_scene_cells: tuple[PhotoExteriorCell, ...]
    exterior_mask_sha256: str
    classified_front_mask_sha256: str


@dataclass(frozen=True, slots=True)
class PhotoExteriorRead:
    plan: PhotoExteriorPlan
    rgb_profiles: tuple[PhotoExteriorRgbProfile, ...]
    classified_exterior_mask_hex: str | None
    front: PhotoExteriorFront | None


def plan_photo_exterior(scope, observation, points, occupancy, *, source_id):
    role = observation.role
    if role not in (BoundaryRole.TOP, BoundaryRole.BOTTOM):
        return None
    reverse = role == BoundaryRole.BOTTOM
    query, opposite = ((scope.original_bottom_query, scope.original_top_query) if reverse
                       else (scope.original_top_query, scope.original_bottom_query))
    extent = scope.domain.source_extent
    normal, transverse = ((extent.height, extent.width) if query.boundary_axis == BoundaryAxis.Y
                          else (extent.width, extent.height))
    if (not points or occupancy.lane_id != query.lane_id
            or any(point is None or point.query_id != query.query_id or point.peak_source is None for point in points)
            or tuple(point.transition_id for point in points) != observation.transition_ids
            or observation.physical_line_region is None or not observation.source_spanning_continuous
            or observation.independent_support_region_count != SPATIAL_SUPPORT_REGION_COUNT
            or tuple(sorted(point.trace_coordinate_px for point in points)) != scope.registered_trace_coordinates_px):
        return None

    rays = []
    for point in sorted(points, key=lambda item: item.trace_coordinate_px):
        position = point.physical_position_interval_px
        if reverse:
            position = FiniteInterval(normal - 1 - position.maximum, normal - 1 - position.minimum)
        rays.append(PhotoExteriorRay(point.transition_id, point.trace_coordinate_px, position))
    scale = query.boundary_axis_scale_px_per_mm.maximum
    radius = (SPEC.local_window_px(query.trace_axis_scale_px_per_mm.maximum) - 1) // 2
    gap = SPEC.transition_gap_px(scale)
    window = SPEC.broad_material_window_px(scale)
    left, right = rays[0].trace - radius, rays[-1].trace + radius + 1
    guard = scope.domain.common_interior_px
    if (guard is None or not 0 <= left < right <= transverse
            or not guard.minimum <= left < right - 1 <= guard.maximum
            or min(ray.position.minimum for ray in rays) <= gap + 1):
        return None
    first_content = math.ceil(max(ray.position.maximum for ray in rays)) + gap
    last = min(normal, math.floor(min(interval.minimum for interval in opposite.search_intervals_px)
        if not reverse else normal - 1 - max(interval.maximum for interval in opposite.search_intervals_px)))

    cells = []
    nearest = [last + 1] * SPATIAL_SUPPORT_REGION_COUNT
    traces = scope.registered_trace_coordinates_px
    for item in occupancy.observations:
        for box in item.source_cells:
            if query.boundary_axis == BoundaryAxis.X:
                box = Box(box.top, box.left, box.bottom, box.right)
            if reverse:
                box = Box(box.left, normal - box.bottom, box.right, normal - box.top)
            if left <= box.left < box.right <= right and first_content <= box.top < box.bottom <= last:
                region = spatial_support_region_index(traces, (box.left + box.right - 1) / 2)
                nearest[region] = min(nearest[region], box.bottom)
                cells.append(PhotoExteriorCell(item.observation_id, box, region))
    past = max(first_content + window, *nearest)
    if past > last:
        return None
    return PhotoExteriorPlan(source_id, scope.scope_id, observation.observation_id, role, query.query_id,
        normal, Box(left, 0, right, past), radius, gap, window, tuple(rays),
        tuple(cell for cell in cells if cell.oriented_box.bottom <= past))


def _rgb_profiles(rgb, plan):
    profiles = []
    for ray in plan.rays:
        column = ray.trace - plan.read_box.left
        view = rgb[:, column - plan.radius:column + plan.radius + 1]
        stop = math.floor(ray.position.minimum) - plan.gap
        first = math.ceil(ray.position.maximum) + plan.gap
        outer = np.median(view[:stop], axis=1).astype(int)
        inner = np.median(view[first:first + plan.window], axis=1).astype(int)
        profiles.append(PhotoExteriorRgbProfile(tuple(map(tuple, outer.tolist())), tuple(map(tuple, inner.tolist()))))
    return tuple(profiles)


def _palette_limits(profiles):
    outer = tuple(np.asarray(profile.outer_rows, dtype=np.int32) for profile in profiles)
    inner = tuple(np.asarray(profile.inner_rows, dtype=np.int32) for profile in profiles)
    outer_min = np.min([piece.min(axis=0) for piece in outer], axis=0).astype(np.int32)
    outer_max = np.max([piece.max(axis=0) for piece in outer], axis=0).astype(np.int32)
    inner_min = np.min([piece.min(axis=0) for piece in inner], axis=0).astype(np.int32)
    inner_max = np.max([piece.max(axis=0) for piece in inner], axis=0).astype(np.int32)
    if np.all(outer_min - inner_max > NATIVE_CODE):
        return 1, outer_min, inner_max
    if np.all(inner_min - outer_max > NATIVE_CODE):
        return -1, outer_max, inner_min
    return None


def _exterior_geometry(outside, plan):
    box = plan.read_box
    connectivity = np.ones((3, 3), dtype=bool)
    exterior, _ = label(outside, structure=connectivity)
    body, _ = label(~outside, structure=connectivity)
    original_exterior = np.isin(exterior, tuple(set(exterior[0]) - {0}))
    body_options = []
    for ray in plan.rays:
        first = math.ceil(ray.position.maximum) + plan.gap
        body_options.append(set(body[first:first + plan.window, ray.trace - box.left]) - {0})
    shared = set.intersection(*body_options)
    if len(shared) != 1:
        return None
    identity, = shared
    fronts = []
    for ray in plan.rays:
        column = ray.trace - box.left
        outer_rows = np.flatnonzero(original_exterior[:, column])
        inner_rows = np.flatnonzero(body[:, column] == identity)
        if not outer_rows.size or not inner_rows.size:
            return None
        low, high = float(outer_rows[-1]) + .5, float(inner_rows[0]) - .5
        if not ray.position.minimum <= low <= high <= ray.position.maximum:
            return None
        fronts.append(FiniteInterval(low, high))
    cells = tuple(cell for cell in plan.occupied_cells if np.all(body[
        cell.oriented_box.top:cell.oriented_box.bottom,
        cell.oriented_box.left - box.left:cell.oriented_box.right - box.left] == identity))
    if len({cell.spatial_region for cell in cells}) != SPATIAL_SUPPORT_REGION_COUNT:
        return None
    return tuple(fronts), cells, original_exterior


def exterior_color_mask(pixels, direction, outer):
    rgb = np.asarray(pixels, dtype=np.int32)
    bound = np.asarray(outer, dtype=np.int32)
    return ((rgb >= bound - NATIVE_CODE).all(axis=2) if direction > 0
            else (rgb <= bound + NATIVE_CODE).all(axis=2))


def exterior_mask_digest(mask):
    return sha256(np.packbits(mask, bitorder='little').tobytes()).hexdigest()


def _complete_exterior(plan, limits, outside):
    direction, outer, inner = limits
    geometry = _exterior_geometry(outside, plan)
    if geometry is None:
        return None, None
    fronts, cells, original_exterior = geometry
    front = PhotoExteriorFront(direction, tuple(map(int, outer)), tuple(map(int, inner)), fronts, cells,
        exterior_mask_digest(original_exterior), exterior_mask_digest(outside[:plan.front_read_rows]))
    return front, exterior_without_subresolution_marks(original_exterior, plan)


def observe_photo_exterior(pixels, plan):
    box = plan.read_box
    rgb = np.asarray(pixels[:box.bottom, box.left:box.right], dtype=np.int32)
    profiles = _rgb_profiles(rgb, plan)
    limits = _palette_limits(profiles)
    if limits is None:
        return PhotoExteriorRead(plan, profiles, None, None), None
    direction, outer, _ = limits
    outside = exterior_color_mask(rgb, direction, outer)
    front, exterior = _complete_exterior(plan, limits, outside)
    return PhotoExteriorRead(plan, profiles, _pack(outside), front), exterior


def replay_photo_exterior_read(saved, plan):
    if saved.plan != plan or len(saved.rgb_profiles) != len(plan.rays):
        raise ValueError('scoped photo exterior changed its complete original read')
    for ray, profile in zip(plan.rays, saved.rgb_profiles, strict=True):
        if (len(profile.outer_rows) != math.floor(ray.position.minimum) - plan.gap
                or len(profile.inner_rows) != plan.window
                or any(len(row) != 3 or any(type(code) is not int or not 0 <= code <= 65535 for code in row)
                       for row in (*profile.outer_rows, *profile.inner_rows))):
            raise ValueError('scoped photo exterior changed an original RGB profile')
    limits = _palette_limits(saved.rgb_profiles)
    if (limits is None) != (saved.classified_exterior_mask_hex is None):
        raise ValueError('scoped photo exterior changed its original RGB separation')
    box = plan.read_box
    front, exterior = (None, None) if limits is None else _complete_exterior(
        plan, limits, _unpack(saved.classified_exterior_mask_hex, (box.height, box.width)))
    if front != saved.front:
        raise ValueError('scoped photo exterior changed its original front or connected scene')
    return saved, exterior


def measured_exterior_witness(plan, observation, points, original_exterior):
    box = plan.read_box
    if (observation.role != plan.role or observation.observation_id == plan.observation_id
            or not points or any(point is None or point.query_id != plan.query_id
                                 or point.peak_source is None for point in points)
            or tuple(point.transition_id for point in points) != observation.transition_ids):
        return None
    for point in sorted(points, key=lambda item: str(item.transition_id)):
        position = point.physical_position_interval_px
        if plan.role == BoundaryRole.BOTTOM:
            position = FiniteInterval(plan.source_normal_length - 1 - position.maximum,
                                      plan.source_normal_length - 1 - position.minimum)
        start, stop = math.floor(position.minimum) - plan.gap, math.ceil(position.maximum) + plan.gap + 1
        left = point.trace_coordinate_px - box.left - plan.radius
        right = point.trace_coordinate_px - box.left + plan.radius + 1
        if 0 <= start < stop <= box.height and 0 <= left < right <= box.width:
            patch = original_exterior[start:stop, left:right]
            if patch.all():
                return point.transition_id
    return None


def exterior_without_subresolution_marks(original_exterior, plan):
    material, _ = label(~original_exterior, structure=np.ones((3, 3), dtype=bool))
    components = find_objects(material)
    exterior = np.ones(len(components) + 1, dtype=bool)
    for index, extent in enumerate(components, 1):
        # A component touching the read limit can continue beyond the measured patch.
        exterior[index] = (all(axis.start > 0 and axis.stop < length
                              for axis, length in zip(extent, material.shape, strict=True))
                           and max(axis.stop - axis.start for axis in extent) < plan.gap)
    return exterior[material]
