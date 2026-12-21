"""Measure a local photograph from its original stock-facing edges."""

from dataclasses import dataclass
import math

import numpy as np
from scipy.ndimage import label
from scipy.spatial import ConvexHull, QhullError

from ...domain import Box, FiniteInterval, ObservationId, WorkspaceExtent
from ..robust_statistics import twice_native_rgb_medians
from .model import (
    BoundaryAxis, BoundaryEvidenceState, BoundaryRole, MINIMUM_INDEPENDENT_SUPPORT_REGIONS,
    NATIVE_CODE, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC,
    SPATIAL_SUPPORT_REGION_COUNT, spatial_support_region_index,
)
from .native_exterior_cross_support import _signed_flank_contrast
from .native_material_direct_rails import guarded_color_filter_facets
from .native_photo_material_membership import _pack, _unpack
from .native_stock_front_model import StockFrontRay
from .observation_types import SeparatorBandMeasurementBasis, SeparatorMaterialPolarity


@dataclass(frozen=True, slots=True)
class PhotoSpanFace:
    observation_id: ObservationId
    polarity: int
    rays: tuple[StockFrontRay, ...]


@dataclass(frozen=True, slots=True)
class ContactPhotoSpanPlan:
    source_id: str
    source_extent: WorkspaceExtent
    lane_id: str
    query_id: str
    boundary_axis: BoundaryAxis
    opening: PhotoSpanFace
    closing: PhotoSpanFace
    stock_band_id: ObservationId
    stock_partner: PhotoSpanFace
    donor_cells: tuple[Box, ...]
    source_box: Box
    registered_traces: tuple[int, ...]
    stride: int
    short_kernel: int
    long_kernel: int

    @property
    def color_sites(self):
        return sum(cell.width * cell.height for cell in self.donor_cells)

    @property
    def initial_visits(self):
        box = self.source_box
        return 8192 + 64 * self.color_sites**2 + 128 * box.width * box.height

    @property
    def retained_bytes(self):
        box = self.source_box
        return (8192 + 32 * self.color_sites
                + 4 * ((box.width * box.height + 7) // 8) + 2 * ((box.width * box.height + 7) // 8)
                + 24 * box.height * (box.width // self.stride)
                + 512 * sum(len(face.rays) for face in (self.opening, self.closing, self.stock_partner)))

    @property
    def temporary_bytes(self):
        box = self.source_box
        # Color filtering and medians use bounded tiles, while replay owns
        # two int32 label arrays and one active component merge at a time.
        return self.retained_bytes + 26 * box.width * box.height + 65536 * self.color_sites


@dataclass(frozen=True, slots=True)
class MeasuredPhotoSpan:
    plan: ContactPhotoSpanPlan
    donor_rgb_hex: str
    possible_stock_hex: str | None
    possibly_stock_count: int
    plane_count: int
    stock_mask_hex: str | None
    twice_tiled_median_rgb_hex: str | None

    @property
    def classification_visits(self):
        box = self.plan.source_box
        return 80 * box.width * box.height + 16 * self.plane_count * self.possibly_stock_count

    @property
    def value_visits(self):
        return self.plan.initial_visits + (self.classification_visits if self.stock_mask_hex is not None else 0)


@dataclass(frozen=True, slots=True)
class PhotoSpanComponents:
    photo: np.ndarray
    shared_scene: int
    open_faces: tuple[tuple[int, FiniteInterval], ...]
    close_faces: tuple[tuple[int, FiniteInterval], ...]


@dataclass(frozen=True, slots=True)
class ContactPhotoSpanCell:
    parent_id: ObservationId
    source_box: Box
    support_region: int


@dataclass(frozen=True, slots=True)
class ContactPhotoSpanRefutation:
    source_id: str
    shared_edge_id: ObservationId
    opening_id: ObservationId
    closing_id: ObservationId
    raw_ids: tuple[ObservationId, ...]
    earlier_cells: tuple[ContactPhotoSpanCell, ...]
    later_cells: tuple[ContactPhotoSpanCell, ...]
    dense_crossing_regions: tuple[int, ...] = ()

    @property
    def measured_photo_edges(self):
        return self.opening_id, self.closing_id


def photo_span_has_one_aperture_width(components, lattice, width):
    closing = dict(components.close_faces)
    matched_regions = set()
    for trace, opening in components.open_faces:
        end = closing.get(trace)
        if end is None:
            continue
        least = end.minimum - opening.maximum
        most = end.maximum - opening.minimum
        if not (0 < least <= width.maximum and width.minimum <= most < 2 * width.minimum):
            return False
        matched_regions.add(spatial_support_region_index(lattice, trace))
    return len(matched_regions) == SPATIAL_SUPPORT_REGION_COUNT


def _span_cell_witnesses(components, plan, edge, occupancy, raw_interval):
    from .native_contact_material import _limits

    earlier = {}
    later = {}
    box = plan.source_box
    for observation in occupancy.observations:
        for original in observation.source_cells:
            cell = original if plan.boundary_axis == BoundaryAxis.Y else Box(
                original.top, original.left, original.bottom, original.right)
            center = (cell.left + cell.right - 1) * .5
            if (not box.left <= cell.left < cell.right <= box.right
                    or not box.top <= cell.top < cell.bottom <= box.bottom
                    or not plan.registered_traces[0] <= center <= plan.registered_traces[-1]):
                continue
            # Output qualification still retains the old complete line
            # domain, including independent localization and raw extrema.
            below, above = _limits(edge, (cell.left - .5, cell.right - .5))
            if cell.bottom - .5 < min(raw_interval.minimum, float(below.min())):
                side = earlier
            elif cell.top - .5 > max(raw_interval.maximum, float(above.max())):
                side = later
            else:
                continue
            index = spatial_support_region_index(plan.registered_traces, center)
            if index in side:
                continue
            pixels = components.photo[cell.top-box.top:cell.bottom-box.top, cell.left-box.left:cell.right-box.left]
            if np.all(pixels == components.shared_scene):
                side[index] = ContactPhotoSpanCell(observation.observation_id, original, index)
            if len(earlier) == len(later) == SPATIAL_SUPPORT_REGION_COUNT:
                return tuple(earlier[k] for k in sorted(earlier)), tuple(later[k] for k in sorted(later))
    return (), ()


def measured_span_refutes_original_edge(components, plan, edge, occupancy, raw):
    if edge.physical_line_region is None or occupancy.lane_id != plan.lane_id:
        return None
    box = plan.source_box
    face = _original_face(edge, raw, plan.registered_traces, minimum_regions=MINIMUM_INDEPENDENT_SUPPORT_REGIONS)
    if face is None:
        return None
    intervals = tuple(ray.position_px for ray in face.rays)
    raw_interval = FiniteInterval(min(item.minimum for item in intervals), max(item.maximum for item in intervals))
    first = max(interval.maximum for _, interval in components.open_faces)
    past = min(interval.minimum for _, interval in components.close_faces)
    if not first + plan.long_kernel < raw_interval.minimum <= raw_interval.maximum < past - plan.long_kernel:
        return None
    for ray in face.rays:
        a = math.ceil(ray.position_px.minimum - .5) - box.top
        b = math.floor(ray.position_px.maximum + .5) + 1 - box.top
        x = ray.trace_px - box.left
        pixels = components.photo[a:b, x]
        if not (0 <= a < b <= box.height and bool(pixels.size) and np.all(pixels == components.shared_scene)):
            return None
    earlier, later = _span_cell_witnesses(components, plan, edge, occupancy, raw_interval)
    if not earlier or not later:
        return None
    return ContactPhotoSpanRefutation(plan.source_id, edge.observation_id,
        plan.opening.observation_id, plan.closing.observation_id,
        tuple(sorted((ray.transition_id for ray in face.rays), key=str)), earlier, later)


def measured_span_texture_regions(components, plan, edge, observations):
    from .native_contact_material import _limits

    verified = set()
    box = plan.source_box
    for measured in observations:
        window = measured.window
        stride = window.trace_stop - window.trace_start
        x0 = window.trace_start - stride + 2
        width, height = 3 * stride - 4, window.normal_stop - window.normal_start
        if not (box.left <= x0 < x0 + width <= box.right
                and box.top <= window.normal_start < window.normal_stop <= box.bottom):
            continue
        first = window.normal_start - box.top
        column = x0 - box.left
        original = components.photo[first:first + height, column:column + width]
        feature = _unpack(measured.connected_feature_hex, (height, width))
        plan_rows = np.arange(window.normal_start, window.normal_stop)
        lower, upper = _limits(edge, np.arange(x0, x0 + width))
        photo_feature = label(feature & (original == components.shared_scene))[0]
        crossing = ((set(photo_feature[plan_rows[:, None] + .5 < lower])
                     & set(photo_feature[plan_rows[:, None] - .5 > upper])
                     & set(photo_feature[:, stride-2:2*stride-2].ravel())) - {0})
        if crossing:
            verified.add(measured.region)
    return tuple(sorted(verified))


def _original_face(edge, raw, traces, *, minimum_regions=SPATIAL_SUPPORT_REGION_COUNT):
    points = tuple(raw.get(identity) for identity in edge.transition_ids)
    if (edge.polarity not in (-1, 1) or not points or any(
            point is None or point.trace_coordinate_px not in traces for point in points)):
        return None
    rays = tuple(StockFrontRay(point.transition_id, point.trace_coordinate_px, point.physical_position_interval_px)
                 for point in points)
    if (len({point.trace_px for point in rays}) != len(rays)
            or len({spatial_support_region_index(traces, point.trace_px) for point in rays})
                < minimum_regions):
        return None
    return PhotoSpanFace(edge.observation_id, edge.polarity, rays)


def _stock_donor_cells(left, right, traces, registered_ids, radius, normal_length, transverse):
    right_by_trace = {ray.trace_px: ray for ray in right.rays}
    regional = [[] for _ in range(SPATIAL_SUPPORT_REGION_COUNT)]
    for lray in left.rays:
        rray = right_by_trace.get(lray.trace_px)
        if rray is None or lray.transition_id not in registered_ids or rray.transition_id not in registered_ids:
            continue
        lo, hi = lray.position_px.maximum, rray.position_px.minimum
        middle = math.floor((lo + hi) * .5)
        trace = lray.trace_px
        if not (lo < middle - radius <= middle + radius < hi
                and 0 <= middle - radius <= middle + radius < normal_length
                and 0 <= trace - radius <= trace + radius < transverse):
            continue
        cell = Box(trace - radius, middle - radius, trace + radius + 1, middle + radius + 1)
        regional[spatial_support_region_index(traces, trace)].append(cell)
    return (() if not all(regional) else tuple(
        sorted(cells, key=lambda item: item.left)[len(cells) // 2] for cells in regional))


def plan_contact_photo_span(source_id, source_extent, query, opening, closing, stock_partner, band, raw, width):
    """A physical read plan from independent raw edges and one recorded dark band."""
    traces = query.trace_positions_px
    if (not traces or (opening.polarity, closing.polarity, stock_partner.polarity) != (1, -1, 1)
            or closing.observation_id != band.left_edge_observation_id
            or stock_partner.observation_id != band.right_edge_observation_id):
        return None
    faces = tuple(_original_face(edge, raw, traces) for edge in (opening, closing, stock_partner))
    if any(face is None for face in faces):
        return None
    start, end, partner = faces
    physical_start, physical_end = opening.full_position_interval_px, closing.full_position_interval_px
    least_width = physical_end.minimum - physical_start.maximum
    most_width = physical_end.maximum - physical_start.minimum
    if (not 0 < least_width <= width.maximum
            or not width.minimum <= most_width < 2 * width.minimum):
        return None
    normal, transverse = ((source_extent.height, source_extent.width) if query.boundary_axis == BoundaryAxis.Y
                          else (source_extent.width, source_extent.height))
    stride = SPEC.local_window_px(query.trace_axis_scale_px_per_mm.maximum)
    scale = query.boundary_axis_scale_px_per_mm.maximum
    short, long = SPEC.transition_gap_px(scale), SPEC.local_window_px(scale)
    donors = _stock_donor_cells(end, partner, traces, frozenset(band.transition_ids),
                               (stride - 1) // 2, normal, transverse)
    if not donors:
        return None
    lo = min(ray.position_px.minimum for face in faces for ray in face.rays)
    hi = max(ray.position_px.maximum for face in faces for ray in face.rays)
    # The whole original trace lattice stays in the read. Two contrast flanks
    # lie on either side of a literal raw point, including at the guard ends.
    first = min(traces) // stride * stride
    past = min(transverse // stride, 1 + max(traces) // stride) * stride
    box = Box(first, max(0, math.floor(lo) - 3 * long), past, min(normal, math.ceil(hi) + 3 * long))
    if not box.valid() or not first <= traces[0] <= traces[-1] < past or box.height <= 4 * long:
        return None
    if any(not box.left <= cell.left < cell.right <= box.right
           or not box.top <= cell.top < cell.bottom <= box.bottom for cell in donors):
        return None
    return ContactPhotoSpanPlan(source_id, source_extent, query.lane_id, query.query_id, query.boundary_axis,
        start, end, band.observation_id, partner, donors, box, traces, stride, short, long)


def collect_contact_photo_spans(source_id, source_extent, query, native_edges, original_bands,
                                raw, width, unresolved_contacts, *, direction):
    """Schedule existing raw edge pairs around a remaining original contact."""
    entry_role, exit_role = ((BoundaryRole.START, BoundaryRole.END) if direction > 0 else
                             (BoundaryRole.END, BoundaryRole.START))
    openings = tuple(edge for edge in native_edges.values()
                     if edge.qualified_anchor_roles == (entry_role,) and edge.polarity == 1)
    for band in original_bands:
        if (band.measurement_basis != SeparatorBandMeasurementBasis.DIRECT_TRACE
                or band.evidence_state != BoundaryEvidenceState.SUPPORT
                or band.material_polarity != SeparatorMaterialPolarity.DARK
                or band.material_support_region_count != SPATIAL_SUPPORT_REGION_COUNT):
            continue
        closing = native_edges.get(band.left_edge_observation_id)
        partner = native_edges.get(band.right_edge_observation_id)
        if (closing is None or partner is None or closing.qualified_anchor_roles != (exit_role,)
                or partner.qualified_anchor_roles != (entry_role,)):
            continue
        for opening in openings:
            relevant = tuple(edge for edge in unresolved_contacts
                             if opening.full_position_interval_px.maximum < edge.full_position_interval_px.minimum
                             and edge.full_position_interval_px.maximum < closing.full_position_interval_px.minimum)
            if not relevant:
                continue
            plan = plan_contact_photo_span(source_id, source_extent, query, opening, closing, partner, band, raw, width)
            if plan is not None:
                yield plan, relevant


def _signed_front_labels(plan, median, polarity, face):
    short, long = plan.short_kernel, plan.long_kernel
    normal = np.arange(plan.source_box.top + long, plan.source_box.bottom - long + 1) - .5
    low = min(ray.position_px.minimum for ray in face.rays) - long
    high = max(ray.position_px.maximum for ray in face.rays) + long
    signed = (low <= normal[:, None]) & (normal[:, None] <= high)
    signed = np.broadcast_to(signed, (len(normal), median.shape[1])).copy()
    for kernel in (short, long):
        gradients = _signed_flank_contrast(median, kernel)[long-kernel:len(median)-long-kernel+1]
        signed &= np.all(-polarity * gradients >= NATIVE_CODE, axis=2)
    return normal, label(signed)[0]


def _face_ray_contacts(plan, face, median, stock, photo, *, require_one_front=False):
    normal, signed = _signed_front_labels(plan, median, face.polarity, face)
    first, top = plan.source_box.left, plan.source_box.top
    gap = plan.short_kernel
    front = None
    for ray in face.rays:
        x = ray.trace_px - first
        cell = x // plan.stride
        possible = (ray.position_px.minimum <= normal) & (normal <= ray.position_px.maximum)
        contours = set(signed[possible, cell]) - {0}
        if require_one_front:
            if len(contours) != 1 or front is not None and front not in contours:
                yield ray.trace_px, {}
                return
            front, = contours
        available = {}
        for contour in contours:
            real = normal[possible & (signed[:, cell] == contour)]
            a, b = math.floor(real[0]) - top, math.ceil(real[-1]) - top
            if face.polarity > 0:
                stock_rows, image_rows = slice(a-gap, a), slice(b+gap, b+2*gap)
            else:
                stock_rows, image_rows = slice(b, b+gap), slice(a-2*gap, a-gap)
            for column in range(cell * plan.stride, (cell + 1) * plan.stride):
                for film in set(stock[stock_rows, column]) - {0}:
                    for body in set(photo[image_rows, column]) - {0}:
                        available.setdefault((int(film), int(body)), []).extend((float(real[0]), float(real[-1])))
        yield ray.trace_px, available


def _face_component_pairs(plan, face, median, stock, photo):
    common = None
    for trace, available in _face_ray_contacts(plan, face, median, stock, photo):
        if common is None:
            common = {pair: () for pair in available}
        common = {pair: (*others, (trace, FiniteInterval(min(available[pair]), max(available[pair]))))
                  for pair, others in common.items() if pair in available}
        if not common:
            return {}
    return common


def _donor_planes(values):
    try:
        return ConvexHull(values).equations
    except (ValueError, QhullError):
        return None


def replay_measured_photo_span(observation, remaining_visits):
    plan = observation.plan
    box = plan.source_box
    tiles = box.width // plan.stride
    if len(observation.donor_rgb_hex) != 12 * plan.color_sites or observation.value_visits > remaining_visits:
        raise ValueError('photo span left its original RGB coverage or work')
    donors = np.frombuffer(bytes.fromhex(observation.donor_rgb_hex), dtype='<u2').reshape(-1, 3)
    planes = _donor_planes(donors)
    if planes is None:
        if any((observation.plane_count, observation.possibly_stock_count, observation.possible_stock_hex,
                observation.stock_mask_hex, observation.twice_tiled_median_rgb_hex)):
            raise ValueError('photo span changed its original paid material reference')
        return None
    shape = box.height, box.width
    possible = _unpack(observation.possible_stock_hex, shape)
    admitted = plan.initial_visits + observation.classification_visits <= remaining_visits
    if (len(planes) != observation.plane_count or np.count_nonzero(possible) != observation.possibly_stock_count
            or admitted != (observation.stock_mask_hex is not None)
            or admitted != (observation.twice_tiled_median_rgb_hex is not None)):
        raise ValueError('photo span changed its original material-color admission')
    if not admitted:
        return None
    if len(observation.twice_tiled_median_rgb_hex) != 24 * box.height * tiles:
        raise ValueError('photo span changed its original RGB coverage')
    codes = np.frombuffer(bytes.fromhex(observation.twice_tiled_median_rgb_hex), dtype='<u4')
    if np.any(codes > 131070):
        raise ValueError('photo span left original RGB precision')
    median = codes.reshape(box.height, tiles, 3) * .5
    original = _unpack(observation.stock_mask_hex, shape)
    if np.any(original & ~possible):
        raise ValueError('photo span classified a pixel outside the original color filter')
    stock, photo = label(original)[0], label(~original)[0]
    donors = tuple(stock[cell.top-box.top:cell.bottom-box.top, cell.left-box.left:cell.right-box.left]
                   for cell in plan.donor_cells)
    material = int(donors[0][0, 0])
    if not material or any(not np.all(cell == material) for cell in donors):
        return None
    opening = _face_component_pairs(plan, plan.opening, median, stock, photo)
    closing = _face_component_pairs(plan, plan.closing, median, stock, photo)
    following = _face_component_pairs(plan, plan.stock_partner, median, stock, photo)
    relation = tuple((body, open_faces, close_faces) for (first_stock, body), open_faces in opening.items()
                     for (last_stock, preceding), close_faces in closing.items() if last_stock == material
                     and first_stock != last_stock
                     and body == preceding and any(film == last_stock and successor != body
                                                  for film, successor in following))
    if len(relation) != 1:
        return None
    body, open_faces, close_faces = relation[0]
    return PhotoSpanComponents(photo, body, open_faces, close_faces)


def measure_contact_photo_span(source, plan, remaining_visits):
    if source.dtype != np.uint16 or source.shape != (plan.source_extent.height, plan.source_extent.width, 3):
        raise ValueError('photo span left its original native TIFF')
    pixels = source if plan.boundary_axis == BoundaryAxis.Y else source.transpose(1, 0, 2)
    box = plan.source_box
    cropped = pixels[box.top:box.bottom, box.left:box.right]
    donor = np.concatenate(tuple(pixels[cell.top:cell.bottom, cell.left:cell.right].reshape(-1, 3)
                                 for cell in plan.donor_cells))
    saved = donor.astype('<u2', copy=False).tobytes().hex()
    planes = _donor_planes(donor)
    if planes is None:
        return MeasuredPhotoSpan(plan, saved, None, 0, 0, None, None)
    vectors = planes[:, :3]
    bias = planes[:, 3] - NATIVE_CODE * np.abs(vectors).sum(axis=1)
    roundoff = 16 * np.finfo(np.float64).eps * (np.abs(bias) + 65535 * np.abs(vectors).sum(axis=1))
    indices = guarded_color_filter_facets(planes)
    selected, offsets = vectors[indices], bias[indices]
    possible = np.zeros((box.height, box.width), dtype=bool)
    block_rows = 32
    for first in range(0, box.height, block_rows):
        block = slice(first, first + block_rows)
        possible[block] = np.all(cropped[block] @ selected.T + offsets <= roundoff[indices], axis=2)
    count = int(np.count_nonzero(possible))
    read = MeasuredPhotoSpan(plan, saved, _pack(possible), count, len(planes), None, None)
    if read.value_visits + read.classification_visits > remaining_visits:
        return read
    material = np.zeros_like(possible)
    # Evaluate the full hull only where the necessary original facets pass.
    for first in range(0, box.height, block_rows):
        block = slice(first, first + block_rows)
        allowed = possible[block]
        points = cropped[block][allowed]
        codes = np.empty(len(points), dtype=bool)
        for start in range(0, len(points), 2048):
            window = slice(start, start + 2048)
            codes[window] = np.max(points[window] @ vectors.T + bias, axis=1) <= 0
        material[block][allowed] = codes
    medians = twice_native_rgb_medians(cropped.reshape(box.height, box.width // plan.stride, plan.stride, 3))
    return MeasuredPhotoSpan(plan, saved, read.possible_stock_hex, count, len(planes),
        _pack(material), medians.tobytes().hex())
