"""Measure a leading photo boundary when two registered faces share peaks."""

from dataclasses import dataclass
from itertools import combinations
import math

import numpy as np
from scipy.ndimage import label

from ...domain import Box, ObservationId, WorkspaceExtent
from .model import BoundaryAxis, BoundaryEvidenceState, BoundaryRole, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC
from .model import SPATIAL_SUPPORT_REGION_COUNT, independent_spatial_support_count
from .native_aperture_leader_connection import _occupied_cells
from .native_aperture_raster import _read_stock
from .native_compartment_work import NativeCompartmentStage
from .native_contact_photo_span import PhotoSpanFace, _signed_front_labels
from .native_film_material import NativeFilmMaterialReference, _distance
from .native_interior_separator import InteriorSeparatorRead
from .native_photo_material_membership import _pack, _unpack
from .native_raster_guarded_partition import guarded_stock_donors
from .native_stock_front_model import StockFrontRay
from .observation_types import BoundaryEdgeMeasurementBasis, SeparatorBandMeasurementBasis, SeparatorMaterialPolarity


@dataclass(frozen=True, slots=True)
class LeadingFrontPlan:
    source_box: Box
    stride: int
    short_kernel: int
    long_kernel: int
    face: PhotoSpanFace
    conflicting_edge_id: ObservationId
    conflicting: StockFrontRay

    @property
    def sites(self):
        return self.source_box.width * self.source_box.height

    @property
    def tile_count(self):
        return self.source_box.width // self.stride

    @property
    def median_count(self):
        return self.source_box.height * self.tile_count


@dataclass(frozen=True, slots=True)
class LeadingFrontRead:
    plan: LeadingFrontPlan
    twice_tiled_median_rgb_hex: str
    stock_reference: NativeFilmMaterialReference | None
    material_mask_hex: str | None
    conflict_is_inside: bool


@dataclass(frozen=True, slots=True)
class NativeLeadingRoleStage:
    source_id: str
    lane_id: str
    source_extent: WorkspaceExtent
    query_id: str
    donor_band_id: ObservationId
    reads: tuple[LeadingFrontRead | InteriorSeparatorRead, ...]

    def __post_init__(self):
        if (not self.source_id or not self.lane_id or not isinstance(self.source_extent, WorkspaceExtent)
                or not self.query_id or not self.donor_band_id or not self.reads
                or any(not isinstance(read, (LeadingFrontRead, InteriorSeparatorRead)) for read in self.reads)
                or len(self.reads) != 1 and any(isinstance(read, InteriorSeparatorRead) for read in self.reads)
                or len({read.plan for read in self.reads}) != len(self.reads)):
            raise ValueError('leading role proof lost its complete source read order')

    @property
    def interior_start_boundaries(self):
        identities = {read.plan.conflicting_edge_id for read in self.reads
                      if isinstance(read, LeadingFrontRead) and read.conflict_is_inside}
        identities.update(read.plan.rejected_start_id for read in self.reads
                          if isinstance(read, InteriorSeparatorRead) and read.witness is not None)
        return tuple(sorted(identities, key=str))

    @property
    def rejected_separator_band_ids(self):
        return frozenset(read.plan.band_id for read in self.reads
                         if isinstance(read, InteriorSeparatorRead) and read.witness is not None)

    @property
    def interior_separator_read(self):
        read = self.reads[0]
        return read if isinstance(read, InteriorSeparatorRead) else None


def leading_front_groups(edges, traces):
    groups = {}
    direct = (BoundaryEdgeMeasurementBasis.DIRECT_TRACE, BoundaryEdgeMeasurementBasis.DIRECT_WITH_AGGREGATE)
    for edge in edges.values():
        if (edge.raw_evidence_group_id is not None and edge.measurement_basis in direct
                and edge.polarity == 1 and edge.qualified_anchor_roles == (BoundaryRole.START,)
                and independent_spatial_support_count(traces, edge.trace_coordinates_px) == SPATIAL_SUPPORT_REGION_COUNT):
            groups.setdefault(edge.raw_evidence_group_id, []).append(edge)
    return tuple(tuple(members) for members in groups.values() if len(members) > 1)


def _pairs(groups, raw):
    for members in groups:
        for one, other in combinations(members, 2):
            if one.trace_coordinates_px != other.trace_coordinates_px:
                continue
            one_only = set(one.transition_ids) - set(other.transition_ids)
            other_only = set(other.transition_ids) - set(one.transition_ids)
            if len(one_only) != 1 or len(other_only) != 1:
                continue
            a = raw.get(next(iter(one_only)))
            b = raw.get(next(iter(other_only)))
            if a is None or b is None or a.trace_coordinate_px != b.trace_coordinate_px or a.query_id != b.query_id:
                continue
            if (a.polarity, b.polarity) == (-1, 1):
                one, other, a, b = other, one, b, a
            if (a.polarity, b.polarity) != (1, -1) or a.physical_position_interval_px.maximum >= b.physical_position_interval_px.minimum:
                continue
            records = tuple(raw.get(identity) for identity in one.transition_ids)
            if (any(point is None or point.polarity != 1 or point.query_id != a.query_id for point in records)
                    or tuple(point.trace_coordinate_px for point in records) != one.trace_coordinates_px):
                continue
            rays = tuple(StockFrontRay(point.transition_id, point.trace_coordinate_px, point.physical_position_interval_px)
                         for point in records)
            yield PhotoSpanFace(one.observation_id, 1, rays), other.observation_id, StockFrontRay(
                b.transition_id, b.trace_coordinate_px, b.physical_position_interval_px)


def _plan(face, conflicting_edge, conflict, query, next_band, dimensions):
    normal, transverse = dimensions
    scale = query.boundary_axis_scale_px_per_mm.maximum
    stride = SPEC.local_window_px(query.trace_axis_scale_px_per_mm.maximum)
    short, long = SPEC.local_window_px(scale), SPEC.broad_material_window_px(scale)
    all_intervals = tuple(ray.position_px for ray in (*face.rays, conflict))
    first, past = math.floor(min(i.minimum for i in all_intervals)), math.ceil(max(i.maximum for i in all_intervals))
    left = query.trace_positions_px[0] // stride * stride
    right = (query.trace_positions_px[-1] // stride + 1) * stride
    box = Box(left, max(0, first - 4 * long), right, min(normal, next_band, past + 12 * long))
    if box.valid() and 0 <= left < right <= transverse and box.top + 2 * long < first <= past < box.bottom - 2 * long:
        return LeadingFrontPlan(box, stride, short, long, face, conflicting_edge, conflict)
    return None


def _signed_face(plan, medians):
    box = plan.source_box
    coordinates, components = _signed_front_labels(plan, medians, plan.face.polarity, plan.face)
    hits = tuple(set(components[(ray.position_px.minimum <= coordinates) & (coordinates <= ray.position_px.maximum),
        (ray.trace_px-box.left)//plan.stride]) - {0} for ray in plan.face.rays)
    signed = set.intersection(*hits)
    if len(signed) != 1:
        return None
    component, = signed
    return coordinates, components == component


def _refutes_original_start(plan, signed_face, material, original_cells):
    box = plan.source_box
    coordinates, signed = signed_face
    stock = label(material)[0]
    photo = label(~material)[0]
    stock_roots = set(stock[0]) - {0}
    photo_witnesses = {}
    for witness in original_cells:
        cell = witness.box
        actual = photo[cell.top-box.top:cell.bottom-box.top, cell.left-box.left:cell.right-box.left]
        component_id = int(actual[0, 0])
        if component_id and np.all(actual == component_id):
            photo_witnesses.setdefault(component_id, set()).add(witness.spatial_region)
    scene_roots = {component for component, regions in photo_witnesses.items()
                   if len(regions) == SPATIAL_SUPPORT_REGION_COUNT}
    for ray in plan.face.rays:
        x = ray.trace_px - box.left
        points = coordinates[signed[:,x//plan.stride]]
        interval = points[(ray.position_px.minimum <= points) & (points <= ray.position_px.maximum)]
        first, past = math.floor(interval[0])-box.top, math.ceil(interval[-1])-box.top
        if not 2 * plan.short_kernel <= first <= past < box.height - 2 * plan.short_kernel:
            return False
        stock_roots.intersection_update(set(stock[first-2*plan.short_kernel:first, x]) - {0})
        scene_roots.intersection_update(set(photo[past+plan.short_kernel:past+2*plan.short_kernel, x]) - {0})
        if not stock_roots or not scene_roots:
            return False
    x = plan.conflicting.trace_px - box.left
    positions = coordinates[signed[:,x//plan.stride]]
    start = math.floor(plan.conflicting.position_px.minimum + .5) - box.top
    stop = math.ceil(plan.conflicting.position_px.maximum + .5) - box.top
    return (len(stock_roots) == len(scene_roots) == 1
            and 0 <= start < stop <= box.height and positions[-1] < plan.conflicting.position_px.minimum
            and bool(np.all(photo[start:stop, x] == next(iter(scene_roots)))))


def leading_front_plans(dimensions, query, edges, bands, transitions, groups):
    donors = guarded_stock_donors(tuple(band for band in bands
        if band.evidence_state == BoundaryEvidenceState.SUPPORT and band.material_polarity == SeparatorMaterialPolarity.DARK
        and band.measurement_basis == SeparatorBandMeasurementBasis.DIRECT_TRACE
        and band.left_edge_observation_id in edges and band.right_edge_observation_id in edges))
    if not donors:
        return None, ()
    next_band = min(math.floor(edges[band.left_edge_observation_id].full_position_interval_px.minimum)
                    for band in donors)
    plans = []
    for face, conflicting_edge, conflict in _pairs(groups, transitions):
        plan = _plan(face, conflicting_edge, conflict, query, next_band, dimensions)
        if plan is not None:
            plans.append(plan)
    return donors[0], tuple(plans)


def reserve_leading_front_plans(work, edges, bands, transitions, trace_count, groups):
    # Count every possible pair and the full original parent index, including
    # sources whose partitions could not close before the local read.
    size = len(edges) + len(bands) + len(transitions)
    pairs = sum(len(members) * (len(members) - 1) // 2 for members in groups)
    # The fit has at most one original peak per registration trace.
    edge_work = len(edges) * (256 + 128 * trace_count)
    pair_work = pairs * (256 + 128 * trace_count)
    return work.reserve(NativeCompartmentStage.LEADING_ROLE_FRONT_PLAN,
        4096 + 64 * size + edge_work + pair_work, 8192 + 256 * size + pair_work)


def leading_front_occupied_cells(work, plan, query, occupancy):
    count = occupancy.occupied_cell_count
    if not work.reserve(NativeCompartmentStage.LEADING_ROLE_FRONT_CELLS,
                        128 * count + 4096, 512 * count + 8192):
        return ()
    cells = _occupied_cells(occupancy, query, plan.source_box)
    return cells if len({cell.spatial_region for cell in cells}) == SPATIAL_SUPPORT_REGION_COUNT else ()


def reserve_leading_signed_front(work, plan):
    retained = 8192 + 24 * plan.median_count + 512 * len(plan.face.rays)
    return work.reserve(NativeCompartmentStage.APERTURE_FRONT_NEIGHBORHOOD,
        128 * plan.sites, 16 * plan.sites + 128 * plan.median_count + retained, retain=retained)


def reserve_leading_front_scene(work, plan, plane_count, occupied_count):
    length = plan.source_box.height
    band = min(plan.source_box.width, 16)
    retained = 4096 + (plan.sites + 3) // 4
    temporary = 48 * plan.sites + 32 * length * band * plane_count + 256 * occupied_count
    return work.reserve(NativeCompartmentStage.APERTURE_FRONT_SCENE,
        (128 + 16 * plane_count) * plan.sites + 256 * occupied_count,
        temporary + retained, retain=retained)


def measure_leading_role_front(field, query, sequence_edges, bands, transitions, occupancy, *, work, direction):
    if occupancy is None or direction != 1 or field.source_rgb.dtype != np.uint16 or work.exhausted:
        return None
    source = field.source_rgb if query.boundary_axis == BoundaryAxis.Y else field.source_rgb.transpose(1, 0, 2)
    edges = {edge.observation_id: edge for edge in sequence_edges}
    groups = leading_front_groups(edges, query.trace_positions_px)
    if not groups:
        return None
    if not reserve_leading_front_plans(work, edges, bands, transitions, len(query.trace_positions_px), groups):
        return None
    donor, plans = leading_front_plans(source.shape[:2], query, edges, bands, transitions, groups)
    if donor is None or not plans:
        return None
    reads = []
    for plan in plans:
        cells = leading_front_occupied_cells(work, plan, query, occupancy)
        if work.exhausted:
            break
        if not cells:
            continue
        if not reserve_leading_signed_front(work, plan):
            break
        box = plan.source_box
        rgb = source[box.top:box.bottom, box.left:box.right]
        median = np.median(rgb.reshape(box.height, plan.tile_count, plan.stride, 3), axis=2)
        saved = np.asarray(2 * median, dtype='<u4').tobytes().hex()
        signed = _signed_face(plan, median)
        reference = None
        native_mask = None
        refuted = False
        if signed is not None:
            reference = _read_stock(source, donor, edges, transitions, query.trace_positions_px, 0,
                                    NativeCompartmentStage.BARRIER_REFERENCE, work)
            if reference is not None and reserve_leading_front_scene(work, plan, len(reference.planes), len(cells)):
                planes = np.asarray(reference.planes)
                material = np.zeros(rgb.shape[:2], dtype=bool)
                for left in range(0, box.width, 16):
                    material[:, left:left+16] = _distance(rgb[:,left:left+16], planes) <= 0
                native_mask = _pack(material)
                refuted = _refutes_original_start(plan, signed, material, cells)
        reads.append(LeadingFrontRead(plan, saved, reference, native_mask, bool(refuted)))
        if work.exhausted:
            break
    return NativeLeadingRoleStage(field.source_id, query.lane_id, field.source_extent, query.query_id,
                                  donor.observation_id, tuple(reads)) if reads else None


def replay_leading_signed_front(read):
    plan = read.plan
    codes = np.frombuffer(bytes.fromhex(read.twice_tiled_median_rgb_hex), dtype='<u4')
    if codes.size != 3*plan.median_count or np.any(codes > 131070):
        raise ValueError('leading photo boundary lost its original 16-bit samples')
    return _signed_face(plan, codes.reshape(plan.source_box.height, plan.tile_count, 3) * .5)


def replay_leading_front_scene(read, signed, cells):
    box = read.plan.source_box
    mask = _unpack(read.material_mask_hex, (box.height, box.width))
    if _refutes_original_start(read.plan, signed, mask, cells) != read.conflict_is_inside:
        raise ValueError('leading photo boundary changed its original scene and film evidence')
