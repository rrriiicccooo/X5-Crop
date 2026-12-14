"""Refute an original short edge only where one measured photo crosses it."""

from __future__ import annotations

from dataclasses import dataclass, replace
from hashlib import sha256
import math

import numpy as np
from scipy.ndimage import label

from ...domain import Box, FiniteInterval, ObservationId, WorkspaceExtent
from ..evidence.content_occupancy_model import ContentOccupancyObservationSet
from .measurement_model import PhotoBoundaryMeasurementSet
from .model import BoundaryAxis, BoundaryRole, PHOTO_BOUNDARY_MEASUREMENT_SPEC
from .native_film_material import NativeFilmMaterialReference, _distance
from .native_photo_material_membership import (
    NativePhotoMaterialTextureCrossing,
    NativePhotoMaterialTextureWindow,
    _orientation,
    _pack,
    _texture_crossings,
    _texture_windows,
    _unpack,
)
from .template_photo_frame_support import PhotoFrameDomain


@dataclass(frozen=True, slots=True)
class MeasuredPhotoFront:
    """Search limit from a separate measured carrier/terminal proof."""

    source_id: str
    source_extent: WorkspaceExtent
    scope_id: str
    query_id: str
    role: BoundaryRole
    trace_span_px: FiniteInterval
    inward_position_px: float
    anchor_ids: tuple[ObservationId, ...]

    def __post_init__(self):
        if (not self.source_id or not self.scope_id or not self.query_id
                or not isinstance(self.source_extent, WorkspaceExtent)
                or self.role not in (BoundaryRole.TOP, BoundaryRole.BOTTOM)
                or not isinstance(self.trace_span_px, FiniteInterval) or self.trace_span_px.width <= 0
                or not math.isfinite(self.inward_position_px) or not self.anchor_ids
                or len(set(self.anchor_ids)) != len(self.anchor_ids)
                or any(not isinstance(identity, ObservationId) for identity in self.anchor_ids)):
            raise ValueError("short-edge read needs its independent measured search limit")


@dataclass(frozen=True, slots=True)
class ScopedPhotoFilmReference:
    source_id: str
    source_extent: WorkspaceExtent
    band_id: ObservationId
    query_id: str
    reference: NativeFilmMaterialReference

    def __post_init__(self):
        if (not self.source_id or not self.query_id or not isinstance(self.source_extent, WorkspaceExtent)
                or not isinstance(self.band_id, ObservationId)
                or not isinstance(self.reference, NativeFilmMaterialReference)
                or not self.reference.cores or not self.reference.planes
                or any(len(plane) != 4 or any(not math.isfinite(v) for v in plane)
                       for plane in self.reference.planes)):
            raise ValueError("short-edge read needs its independently sampled film reference")


@dataclass(frozen=True, slots=True)
class ScopedPhotoTextureSeed:
    occupancy_id: ObservationId
    source_cell: Box
    oriented_cell: Box


@dataclass(frozen=True, slots=True)
class ScopedPhotoTexturePlan:
    source_id: str
    source_extent: WorkspaceExtent
    scope_id: str
    query_id: str
    role: BoundaryRole
    boundary_axis: BoundaryAxis
    oriented_source_box: Box
    film_band_id: ObservationId
    front: MeasuredPhotoFront | None
    windows: tuple[NativePhotoMaterialTextureWindow, ...]
    seeds: tuple[ScopedPhotoTextureSeed, ...]
    maximum_value_visits: int
    maximum_temporary_bytes: int
    trace_bands: tuple[tuple[int, int], ...] = ()


@dataclass(frozen=True, slots=True)
class ScopedPhotoTextureWitness:
    crossing: NativePhotoMaterialTextureCrossing
    original_trace_px: int
    original_position_px: FiniteInterval
    interior_seed: ScopedPhotoTextureSeed
    native_rgb_le_hex: str
    native_rgb_sha256: str
    exterior_seed: ScopedPhotoTextureSeed | None = None


@dataclass(frozen=True, slots=True)
class ScopedPhotoTextureObservation:
    plan: ScopedPhotoTexturePlan
    non_film_mask_hex: str
    non_film_mask_sha256: str
    witnesses: tuple[ScopedPhotoTextureWitness, ...]

    @property
    def retained_bytes(self):
        return (8192 + 384 * len(self.plan.windows) + 512 * len(self.plan.seeds)
                + 256 * len(self.plan.trace_bands)
                + len(self.non_film_mask_hex) + 1024 * len(self.witnesses)
                + sum(len(witness.native_rgb_le_hex) + 128 * len(witness.crossing.cell_signals)
                      for witness in self.witnesses))


@dataclass(frozen=True, slots=True)
class _OrientedInwardLimit:
    position: float

    def bounds(self, coordinates):
        return ([self.position] * len(coordinates), [self.position] * len(coordinates))


_CLASSIFICATION_ROWS = 16
_RGB16_LE = np.dtype("<u2")
_RGB_BYTES_PER_SITE = 3 * _RGB16_LE.itemsize


def _oriented_cell(cell, axis, side, length):
    rect = cell if axis == BoundaryAxis.Y else Box(cell.top, cell.left, cell.bottom, cell.right)
    if side == 1:
        return rect
    return Box(rect.left, length - rect.bottom, rect.right, length - rect.top)


def _relative_cell(cell, parent):
    if not (parent.left <= cell.left < cell.right <= parent.right
            and parent.top <= cell.top < cell.bottom <= parent.bottom):
        raise ValueError("read left its exact original source box")
    return np.s_[cell.top - parent.top:cell.bottom - parent.top,
                 cell.left - parent.left:cell.right - parent.left]


def _window_box(window):
    return Box(window.trace_start, window.normal_start, window.trace_stop, window.normal_stop)


def _normal_depth(occupancy, width_axis):
    if width_axis == BoundaryAxis.X:
        return occupancy.cross_support_depth_px, occupancy.long_support_depth_px
    return occupancy.long_support_depth_px, occupancy.cross_support_depth_px


def _source_matches(scope, query, measurement, occupancy, front, donor):
    from .template_lattice_photo_domain import LatticePhotoFrameDomain

    domain = scope.domain
    return (
        (isinstance(domain, PhotoFrameDomain) or front is None and isinstance(domain, LatticePhotoFrameDomain))
        and isinstance(measurement, PhotoBoundaryMeasurementSet) and measurement.query == query
        and measurement.coverage.complete
        and isinstance(occupancy, ContentOccupancyObservationSet) and occupancy.lane_id == query.lane_id
        and isinstance(donor, ScopedPhotoFilmReference)
        and donor.source_extent == domain.source_extent
        and (front is None and all(edge is not None and edge.coordinate_authorized for edge in (domain.start, domain.end))
             or isinstance(front, MeasuredPhotoFront) and front.scope_id == scope.scope_id
             and front.query_id == query.query_id and front.source_id == donor.source_id
             and front.source_extent == donor.source_extent)
        and all(source.source_id == donor.source_id and source.source_extent == donor.source_extent
                for source in measurement.peak_trace_sources)
    )


def _local_bands(windows, box, depth):
    spans = []
    for window in sorted(windows, key=lambda item: item.trace_start):
        first = max(box.left, window.trace_start - 2 * depth)
        past = min(box.right, window.trace_stop + 2 * depth)
        if spans and first <= spans[-1][1]:
            spans[-1] = (spans[-1][0], max(spans[-1][1], past))
        else:
            spans.append((first, past))
    return tuple(spans)


def plan_scoped_photo_texture(registration, measurement, role, occupancy, front, donor, raw_ids, *,
                              maximum_value_visits, maximum_temporary_bytes):
    """Compile exact re-reads using the conservative same-photo domain already owned by Frame."""
    if role not in (BoundaryRole.TOP, BoundaryRole.BOTTOM) or not registration.peak_associations_complete:
        return None
    scope = registration.scope
    query, normal_length, side, origin = _orientation(registration, role)
    if not _source_matches(scope, query, measurement, occupancy, front, donor):
        return None
    interior = scope.domain.common_interior_px
    if interior is None:
        return None
    if front is None:
        lower, upper = interior.minimum, interior.maximum
        limit = min(origin + side * (span.maximum if side == 1 else span.minimum)
                    for span in query.search_intervals_px)
    else:
        if front.role != role or not 0 <= front.inward_position_px < normal_length:
            return None
        lower = max(interior.minimum, front.trace_span_px.minimum)
        upper = min(interior.maximum, front.trace_span_px.maximum)
        limit = side * front.inward_position_px + origin
    if lower >= upper:
        return None
    supported = FiniteInterval(lower, upper)
    original_points = {point.transition_id: point for point in measurement.transitions}
    if (not raw_ids or len(set(raw_ids)) != len(raw_ids)
            or any(identity not in original_points for identity in raw_ids)):
        return None
    traces = frozenset(scope.registered_trace_coordinates_px)
    selected_points = tuple(original_points[identity] for identity in sorted(raw_ids, key=str)
                            if original_points[identity].trace_coordinate_px in traces)
    first_trace = math.floor(supported.minimum + .5)
    last_trace = math.ceil(supported.maximum + .5)
    windows = []
    minimum_work = 0
    for window in _texture_windows(query, supported, side, origin, (_OrientedInwardLimit(limit),),
                                   selected_points, first_trace, last_trace, normal_length,
                                   all_normal_offsets=front is None):
        minimum_work += 128 * window.sites
        if minimum_work > maximum_value_visits or 768 * (len(windows) + 1) > maximum_temporary_bytes:
            return None
        windows.append(window)
    windows = tuple(windows)
    normal_depth, trace_depth = _normal_depth(occupancy, scope.domain.width_axis)
    if not windows or normal_depth is None or trace_depth is None:
        return None
    box = Box(
        max(first_trace + 1, min(window.trace_start for window in windows) - 2 * trace_depth),
        max(0, min(window.normal_start for window in windows) - 2 * normal_depth),
        min(last_trace - 1, max(window.trace_stop for window in windows) + 2 * trace_depth),
        min(math.ceil(limit - .5) - 1, max(window.normal_stop for window in windows)
            + (2 * normal_depth if front is None else 0)),
    )
    if not box.valid() or box.bottom + .5 >= limit:
        return None
    bands = () if front is not None else _local_bands(windows, box, trace_depth)
    seeds = []
    for observation in occupancy.observations:
        for cell in observation.source_cells:
            oriented = _oriented_cell(cell, query.boundary_axis, side, normal_length)
            if (box.left <= oriented.left < oriented.right <= box.right
                    and box.top <= oriented.top < oriented.bottom <= box.bottom
                    and supported.minimum < oriented.left - .5 and oriented.right + .5 < supported.maximum):
                seeds.append(ScopedPhotoTextureSeed(observation.observation_id, cell, oriented))
    if not seeds:
        return None
    seeds = tuple(sorted(seeds, key=lambda seed: (
        seed.oriented_cell.top, seed.oriented_cell.left, str(seed.occupancy_id))))
    sites = box.width * box.height
    count = len(donor.reference.planes)
    seed_sites = sum(seed.oriented_cell.width * seed.oriented_cell.height for seed in seeds)
    window_sites = sum(window.sites for window in windows)
    largest_window = max(window.sites for window in windows)
    capture_sizes = {}
    for window in windows:
        capture_sizes[window.raw_id] = max(window.sites, capture_sizes.get(window.raw_id, 0))
    capture_sites = sum(capture_sizes.values())
    classification_rows = min(_CLASSIFICATION_ROWS, box.height)
    color_sites = sites if not bands else sum(past - first for first, past in bands) * box.height
    value_bound = (8192 + 96 * sites + 16 * count * color_sites + 128 * window_sites
                   + 16 * seed_sites + (32 if bands else 16) * len(seeds) * len(windows)
                   + 64 * occupancy.occupied_cell_count
                   + (32 + 16 * count) * capture_sites + 4 * ((sites + 7) // 8))
    memory_bound = (65536 + 48 * sites + 32 * classification_rows * box.width * (count + 3)
                    + 128 * largest_window + 768 * len(seeds) + 768 * len(windows)
                    + 2 * _RGB_BYTES_PER_SITE * capture_sites)
    return ScopedPhotoTexturePlan(donor.source_id, donor.source_extent, scope.scope_id, query.query_id, role,
                                  query.boundary_axis, box, donor.band_id, front, windows, seeds, value_bound,
                                  memory_bound + 512 * len(bands), bands)


def _non_film_mask(body, planes):
    mask = np.empty(body.shape[:2], dtype=np.bool_)
    for start in range(0, body.shape[0], _CLASSIFICATION_ROWS):
        window = slice(start, start + _CLASSIFICATION_ROWS)
        mask[window] = _distance(body[window], planes) > 0
    return mask


def _occupied_components(labels, plan):
    occupied = {}
    for seed in plan.seeds:
        region = labels[_relative_cell(seed.oriented_cell, plan.oriented_source_box)]
        identity = int(region[0, 0])
        if identity and np.all(region == identity):
            occupied.setdefault(identity, []).append(seed)
    return occupied


def _solid_seed(seeds, track, window, inward_start):
    slope = math.tan(math.radians(PHOTO_BOUNDARY_MEASUREMENT_SPEC.maximum_measurable_line_angle_degrees))
    for seed in seeds:
        box = seed.oriented_cell
        guard = slope * max(abs(track - (box.left - .5)), abs(track - (box.right + .5)))
        if box.bottom <= window.normal_start and box.bottom - .5 + guard < inward_start:
            return seed
    return None


def _connected_window_seeds(window, point, side, origin, box, mask, labels, occupied, *, bilateral):
    full = point.physical_position_interval_px
    low, high = sorted((origin + side * full.minimum, origin + side * full.maximum))
    first, past = math.ceil(low), math.floor(high) + 1
    trace = point.trace_coordinate_px
    if not (window.normal_start < first < past < window.normal_stop
            and window.trace_start <= trace < window.trace_stop):
        return None
    original_centers = labels[first - box.top:past - box.top, trace - box.left]
    component = int(original_centers[0])
    if component not in occupied or not np.all(original_centers == component):
        return None
    seed = _solid_seed(occupied[component], trace, window, low)
    if seed is None:
        return None
    far = None
    if bilateral:
        slope = math.tan(math.radians(PHOTO_BOUNDARY_MEASUREMENT_SPEC.maximum_measurable_line_angle_degrees))
        for other in occupied[component]:
            cell = other.oriented_cell
            guard = slope * max(abs(trace - (cell.left - .5)), abs(trace - (cell.right + .5)))
            if (cell.top >= window.normal_stop and cell.top - .5 - guard > high
                    and other.occupancy_id != seed.occupancy_id):
                far = other
                break
        if far is None:
            return None
    local, _ = label(mask[_relative_cell(_window_box(window), box)])
    centers = local[first - window.normal_start:past - window.normal_start, trace - window.trace_start]
    local_component = int(centers[0])
    if (local_component == 0 or not np.all(centers == local_component)
            or not np.any(local[0] == local_component) or not np.any(local[-1] == local_component)):
        return None
    return seed, far


def _fits_source_work(plan, maximum_value_visits, maximum_temporary_bytes):
    return (plan is not None and plan.maximum_value_visits <= maximum_value_visits
            and plan.maximum_temporary_bytes <= maximum_temporary_bytes)


def measure_scoped_photo_texture(pixels, registration, measurement, role, occupancy, front, donor, raw_ids, *,
                                 source_id, maximum_value_visits, maximum_temporary_bytes):
    """Return measured texture contradictions for the original short-edge peaks."""
    plan = plan_scoped_photo_texture(registration, measurement, role, occupancy, front, donor, raw_ids,
                                     maximum_value_visits=maximum_value_visits,
                                     maximum_temporary_bytes=maximum_temporary_bytes)
    if not _fits_source_work(plan, maximum_value_visits, maximum_temporary_bytes):
        return None
    if (source_id != plan.source_id or pixels.dtype != np.uint16
            or pixels.shape != (plan.source_extent.height, plan.source_extent.width, 3)):
        raise ValueError("short-edge read left the original canonical TIFF extent")
    oriented = pixels if plan.boundary_axis == BoundaryAxis.Y else pixels.transpose(1, 0, 2)
    _, _, side, origin = _orientation(registration, role)
    if side == -1:
        oriented = oriented[::-1]
    box = plan.oriented_source_box
    body = oriented[box.top:box.bottom, box.left:box.right]
    planes = np.asarray(donor.reference.planes, dtype=np.float64)
    if plan.trace_bands:
        mask = np.zeros(body.shape[:2], dtype=bool)
        for first, past in plan.trace_bands:
            columns = slice(first - box.left, past - box.left)
            mask[:, columns] = _non_film_mask(body[:, columns], planes)
    else:
        mask = _non_film_mask(body, planes)
    labels, _ = label(mask)
    occupied = _occupied_components(labels, plan)
    by_id = {point.transition_id: point for point in measurement.transitions}
    witnesses = {}
    for window in plan.windows:
        if window.raw_id in witnesses:
            continue
        point = by_id[window.raw_id]
        seeds = _connected_window_seeds(window, point, side, origin, box, mask, labels, occupied,
                                        bilateral=front is None)
        if seeds is None:
            continue
        measured = _texture_crossings(oriented, (window,))
        if measured:
            window_box = _window_box(window)
            rgb = body[_relative_cell(window_box, box)].astype(_RGB16_LE, copy=False).tobytes(order="C")
            witnesses[window.raw_id] = ScopedPhotoTextureWitness(
                measured[0], point.trace_coordinate_px, point.physical_position_interval_px,
                seeds[0], rgb.hex(), sha256(rgb).hexdigest(), seeds[1],
            )
    mask_hex = _pack(mask)
    return ScopedPhotoTextureObservation(plan, mask_hex, sha256(bytes.fromhex(mask_hex)).hexdigest(),
                                         tuple(witnesses.values()))


def _recorded_rgb(witness, window_box):
    encoded = witness.native_rgb_le_hex
    if (type(encoded) is not str
            or len(encoded) != 2 * _RGB_BYTES_PER_SITE * window_box.width * window_box.height
            or encoded.strip("0123456789abcdef")):
        raise ValueError("short-edge witness changed its complete original RGB window")
    raw = bytes.fromhex(encoded)
    if sha256(raw).hexdigest() != witness.native_rgb_sha256:
        raise ValueError("short-edge witness changed its original RGB window digest")
    shape = (window_box.height, window_box.width, 3)
    return np.frombuffer(raw, dtype=_RGB16_LE).reshape(shape).astype(np.uint16, copy=False)


def validate_recorded_scoped_photo_texture(saved, registration, measurement, role, occupancy, front, donor, raw_ids, *,
                                           source_id, maximum_value_visits, maximum_temporary_bytes):
    """Replay the original short-edge proof from its complete mask and native RGB windows."""
    plan = plan_scoped_photo_texture(registration, measurement, role, occupancy, front, donor, raw_ids,
                                     maximum_value_visits=maximum_value_visits,
                                     maximum_temporary_bytes=maximum_temporary_bytes)
    if (not isinstance(saved, ScopedPhotoTextureObservation) or plan is None or saved.plan != plan
            or source_id != plan.source_id or not _fits_source_work(plan, maximum_value_visits, maximum_temporary_bytes)
            or type(saved.witnesses) is not tuple or len(saved.witnesses) > len(raw_ids)):
        raise ValueError("short-edge receipt changed its original source plan, role or work limit")
    box = plan.oriented_source_box
    mask = _unpack(saved.non_film_mask_hex, (box.height, box.width))
    if plan.trace_bands:
        measured = np.zeros(box.width, dtype=bool)
        for first, past in plan.trace_bands:
            measured[first - box.left:past - box.left] = True
        if mask[:, ~measured].any():
            raise ValueError("short-edge connectivity crossed an unmeasured trace band")
    if sha256(bytes.fromhex(saved.non_film_mask_hex)).hexdigest() != saved.non_film_mask_sha256:
        raise ValueError("short-edge receipt changed its non-film mask digest")
    labels, _ = label(mask)
    occupied = _occupied_components(labels, plan)
    _, _, side, origin = _orientation(registration, role)
    planes = np.asarray(donor.reference.planes, dtype=np.float64)
    points = {point.transition_id: point for point in measurement.transitions}
    window_order = {window: index for index, window in enumerate(plan.windows)}
    previous = -1
    witnessed = set()
    for witness in saved.witnesses:
        if not isinstance(witness, ScopedPhotoTextureWitness) or not isinstance(
                witness.crossing, NativePhotoMaterialTextureCrossing):
            raise ValueError("short-edge receipt lost a typed original texture witness")
        window = witness.crossing.window
        index = window_order.get(window)
        if index is None or index <= previous or window.raw_id in witnessed:
            raise ValueError("short-edge receipt changed its original window order or peak identity")
        previous = index
        witnessed.add(window.raw_id)
        point = points[window.raw_id]
        if (point.trace_coordinate_px != witness.original_trace_px
                or point.physical_position_interval_px != witness.original_position_px):
            raise ValueError("short-edge witness changed its complete original peak interval")
        seeds = _connected_window_seeds(window, point, side, origin, box, mask, labels, occupied,
                                        bilateral=front is None)
        if seeds is None or seeds != (witness.interior_seed, witness.exterior_seed):
            raise ValueError("short-edge witness lost its connected original occupancy seed or peak crossing")
        window_box = _window_box(window)
        patch = _recorded_rgb(witness, window_box)
        if not np.array_equal(_non_film_mask(patch, planes), mask[_relative_cell(window_box, box)]):
            raise ValueError("short-edge witness RGB changed the connected original non-film pixels")
        local_window = replace(window, trace_start=0, trace_stop=window_box.width,
                               normal_start=0, normal_stop=window_box.height)
        measured = _texture_crossings(patch, (local_window,))
        if not measured or measured[0].cell_signals != witness.crossing.cell_signals:
            raise ValueError("short-edge witness changed its original two-dimensional texture")


def validate_scoped_photo_texture_observation(saved, pixels, registration, measurement, role, occupancy,
                                              front, donor, raw_ids, *, source_id, maximum_value_visits,
                                              maximum_temporary_bytes):
    """Check the complete receipt against a bounded re-read of the same original TIFF."""
    expected = measure_scoped_photo_texture(
        pixels, registration, measurement, role, occupancy, front, donor, raw_ids,
        source_id=source_id, maximum_value_visits=maximum_value_visits,
        maximum_temporary_bytes=maximum_temporary_bytes,
    )
    if not isinstance(saved, ScopedPhotoTextureObservation) or expected != saved:
        raise ValueError("short-edge receipt changed its original source read, connectivity or occupancy")
