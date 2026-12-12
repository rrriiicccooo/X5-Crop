"""Extend an original separator face with an independently attached raw trace."""

from dataclasses import dataclass, replace
from itertools import groupby
import math

import numpy as np
from scipy.ndimage import label

from ...domain import Box, FiniteInterval, ObservationId
from .line_observations import PhysicalLineRegion
from .measurement_model import BroadMaterialTraceObservation
from .model import (
    BoundaryAxis, BoundaryEvidenceState, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC,
    SPATIAL_SUPPORT_REGION_COUNT, independent_spatial_support_count, spatial_support_region_index,
)
from .native_aperture_raster import _read_stock, stock_reference_fits
from .native_compartment_work import NativeCompartmentStage
from .native_contact_photo_span import PhotoSpanFace, _face_component_pairs, _signed_front_labels
from .native_film_material import NativeFilmMaterialReference, _distance
from .native_photo_material_membership import _pack, _unpack
from .native_stock_front_model import StockFrontRay
from .observation_types import (
    BoundaryEdgeMeasurementBasis, SeparatorBandMeasurementBasis, SeparatorFaceExtension, SeparatorMaterialPolarity,
)
from .robust_line_fit import _clip_line_region


@dataclass(frozen=True, slots=True)
class SeparatorFaceExtensionPlan:
    source_id: str
    query_id: str
    band_id: ObservationId
    width_axis: BoundaryAxis
    face: PhotoSpanFace
    partner: PhotoSpanFace
    face_region: PhysicalLineRegion
    supplemental_rays: tuple[StockFrontRay, ...]
    material_corridors: tuple[tuple[int, int, int], ...]
    source_box: Box
    stride: int
    short_kernel: int
    long_kernel: int

    @property
    def tile_count(self):
        return self.source_box.width // self.stride

    @property
    def sites(self):
        return self.source_box.width * self.source_box.height


@dataclass(frozen=True, slots=True)
class SeparatorFaceExtensionRead:
    plan: SeparatorFaceExtensionPlan
    twice_median_rgb_hex: str
    material_mask_hex: str
    extension: SeparatorFaceExtension | None


@dataclass(frozen=True, slots=True)
class SeparatorFaceExtensionStage:
    source_id: str
    lane_id: str
    baseline_query_id: str
    source_shape: tuple[int, int]
    donor_band_id: ObservationId
    reference: NativeFilmMaterialReference
    exterior_palettes: tuple[tuple[tuple[int, int, int], tuple[int, int, int]], ...]
    reads: tuple[SeparatorFaceExtensionRead, ...]

    def __post_init__(self):
        if (not self.source_id or not self.lane_id or not self.baseline_query_id
                or not isinstance(self.donor_band_id, ObservationId) or not self.reads
                or not isinstance(self.reference, NativeFilmMaterialReference)
                or any(read.plan.source_id != self.source_id for read in self.reads)
                or len({read.plan for read in self.reads}) != len(self.reads)):
            raise ValueError("separator face read lost its original source and plan")


def _original_face(edge, raw):
    rows = tuple(raw.get(identity) for identity in edge.transition_ids)
    if (not rows or any(point is None or point.polarity != edge.polarity for point in rows)
            or len({point.query_id for point in rows}) != 1
            or tuple(point.trace_coordinate_px for point in rows) != edge.trace_coordinates_px):
        return None
    return PhotoSpanFace(edge.observation_id, edge.polarity, tuple(
        StockFrontRay(point.transition_id, point.trace_coordinate_px, point.physical_position_interval_px)
        for point in rows))


def _material_corridors(left, right, support_ids, gap):
    rights = {ray.trace_px: ray for ray in right.rays}
    result = []
    for ray in left.rays:
        other = rights.get(ray.trace_px)
        if other is None or ray.transition_id not in support_ids or other.transition_id not in support_ids:
            continue
        first = math.ceil(ray.position_px.maximum) + gap
        past = math.floor(other.position_px.minimum) - gap
        if first < past:
            result.append((ray.trace_px, first, past))
    return tuple(result)


def separator_face_extension_plans(source_id, query, shape, band, edges, raw, broad):
    """Use the two original faces, their dark corridor, and all plausible original rays."""
    if (band.measurement_basis != SeparatorBandMeasurementBasis.DIRECT_TRACE
            or band.evidence_state != BoundaryEvidenceState.SUPPORT
            or band.material_polarity != SeparatorMaterialPolarity.DARK
            or band.material_support_region_count != SPATIAL_SUPPORT_REGION_COUNT - 1):
        return ()
    left = edges.get(band.left_edge_observation_id)
    right = edges.get(band.right_edge_observation_id)
    traces = query.trace_positions_px
    bases = (BoundaryEdgeMeasurementBasis.DIRECT_TRACE, BoundaryEdgeMeasurementBasis.DIRECT_WITH_AGGREGATE)
    if (left is None or right is None or (left.polarity, right.polarity) != (-1, 1)
            or any(edge.measurement_basis not in bases or edge.physical_line_region is None
                   or independent_spatial_support_count(traces, edge.trace_coordinates_px) != 2
                   for edge in (left, right))):
        return ()
    faces = tuple(_original_face(edge, raw) for edge in (left, right))
    if any(face is None for face in faces):
        return ()
    scale = query.boundary_axis_scale_px_per_mm.maximum
    stride = SPEC.local_window_px(query.trace_axis_scale_px_per_mm.maximum)
    short, long = SPEC.transition_gap_px(scale), SPEC.local_window_px(scale)
    original_stock = _material_corridors(*faces, frozenset(band.transition_ids), short)
    if (not original_stock
            or independent_spatial_support_count(traces, tuple(trace for trace, _, _ in original_stock)) != 2
            or not 0 < short < long or not stride):
        return ()
    plans = []
    for edge, face, partner in zip((left, right), faces, reversed(faces), strict=True):
        owned = {spatial_support_region_index(traces, ray.trace_px) for ray in face.rays}
        source_query = raw[face.rays[0].transition_id].query_id
        if raw[partner.rays[0].transition_id].query_id != source_query:
            continue
        supplemental = []
        for point in broad.get(source_query, ()):
            trace = point.trace_coordinate_px
            if (not isinstance(point,BroadMaterialTraceObservation) or trace not in traces
                    or point.polarity != face.polarity or spatial_support_region_index(traces, trace) in owned):
                continue
            region = edge.physical_line_region.project(trace)
            interval = point.physical_position_interval_px
            if max(region.minimum, interval.minimum) <= min(region.maximum, interval.maximum):
                supplemental.append(StockFrontRay(point.transition_id, trace, interval))
        if not supplemental:
            continue
        extra = tuple(sorted(supplemental, key=lambda ray: (ray.trace_px, str(ray.transition_id))))
        scope = (*face.rays, *partner.rays, *extra)
        support_rows = tuple(ray.trace_px for ray in scope) + tuple(trace for trace, _, _ in original_stock)
        first = min(support_rows) // stride * stride
        past = (max(support_rows) // stride + 1) * stride
        lo = min(math.floor(ray.position_px.minimum) for ray in scope) - 2 * long
        hi = max(math.ceil(ray.position_px.maximum) for ray in scope) + 2 * long + 1
        normal, transverse = shape
        if not 0 <= first < past <= transverse or not 0 <= lo < hi <= normal:
            continue
        plans.append(SeparatorFaceExtensionPlan(source_id, source_query, band.observation_id, query.boundary_axis,
            face, partner, edge.physical_line_region, extra, original_stock, Box(first, lo, past, hi),
            stride, short, long))
    return tuple(plans)


def _face_contacts(plan, median, material):
    box=plan.source_box
    coordinates,labels=_signed_front_labels(plan,median,plan.face.polarity,plan.face)

    def coordinates_on_component(ray, component):
        trace=(ray.trace_px-box.left)//plan.stride
        included=(ray.position_px.minimum<=coordinates)&(coordinates<=ray.position_px.maximum)
        return coordinates[included & (labels[:,trace]==component)]

    anchors=[]
    for ray in plan.face.rays:
        trace=(ray.trace_px-box.left)//plan.stride
        included=(ray.position_px.minimum<=coordinates)&(coordinates<=ray.position_px.maximum)
        anchors.append(set(map(int,labels[included,trace]))-{0})
    connected=set.intersection(*anchors)
    if len(connected)!=1:
        return ()
    component,=connected
    material_labels,_=label(material)
    corridors=tuple(set(map(int,material_labels[a-box.top:b-box.top,t-box.left]))-{0}
                    for t,a,b in plan.material_corridors)
    stock=set.intersection(*corridors)

    def attached_stock(ray):
        hits=coordinates_on_component(ray,component)
        if not hits.size:
            return set()
        short,long=plan.short_kernel,plan.long_kernel
        if plan.face.polarity<0:
            inner=math.ceil(hits[-1])-box.top
            first,past=inner+short,inner+long+1
        else:
            inner=math.floor(hits[0])-box.top
            first,past=inner-long,inner-short+1
        x=ray.trace_px-box.left
        if not 0<=first<past<=box.height:
            return set()
        return set(map(int,material_labels[first:past,x]))-{0}

    for ray in plan.face.rays:
        stock.intersection_update(attached_stock(ray))
    if len(stock)!=1:
        return ()
    matches=tuple(ray for ray in plan.supplemental_rays if stock&attached_stock(ray))
    if not matches or len({ray.trace_px for ray in matches}) != len(matches):
        return ()
    region = plan.face_region
    vertices = region.vertices
    for ray in matches:
        measured = coordinates_on_component(ray, component)
        offset = ray.trace_px - region.reference_trace_px
        vertices = _clip_line_region(vertices, 1.0, offset, float(measured[-1]))
        vertices = _clip_line_region(vertices, -1.0, -offset, -float(measured[0]))
    if not vertices:
        return ()
    # The original opposite rays must all meet that same piece of film.
    # Distinct attached image components on each face separate genuine
    # adjacency from a single exposure's local dark texture.
    photo_labels = label(~material)[0]
    extended = replace(plan.face, rays=(*plan.face.rays, *matches))
    extended_pairs = _face_component_pairs(plan, extended, median, material_labels, photo_labels)
    partner_pairs = _face_component_pairs(plan, plan.partner, median, material_labels, photo_labels)
    root, = stock
    own_bodies = {photo for film, photo in extended_pairs if film == root}
    partner_bodies = {photo for film, photo in partner_pairs if film == root}
    if len(own_bodies) != 1 or len(partner_bodies) != 1 or own_bodies == partner_bodies:
        return ()
    return matches


def _read_pair_pixels(pixels, plan, reference):
    box=plan.source_box
    rgb=pixels[box.top:box.bottom,box.left:box.right]
    median=np.median(rgb.reshape(box.height,plan.tile_count,plan.stride,3),axis=2)
    planes=np.asarray(reference.planes)
    material=np.empty(rgb.shape[:2],dtype=bool)
    for first in range(0,box.width,32):
        material[:,first:first+32]=_distance(rgb[:,first:first+32],planes)<=0
    return median, material


def _observe_separator_face_extension(plan, median, material, codes, mask):
    matches=_face_contacts(plan,median,material)
    proof=None if not matches else SeparatorFaceExtension(plan.source_id,plan.query_id,plan.band_id,
        plan.face.observation_id,matches)
    return SeparatorFaceExtensionRead(plan,codes,mask,proof)


def replay_separator_face_extension(read):
    plan=read.plan
    box=plan.source_box
    codes=np.frombuffer(bytes.fromhex(read.twice_median_rgb_hex),dtype="<u4")
    if codes.size!=3*box.height*plan.tile_count or np.any(codes>131070):
        raise ValueError("separator face lost its original native response")
    median=codes.reshape(box.height,plan.tile_count,3)*.5
    material=_unpack(read.material_mask_hex,(box.height,box.width))
    matches=_face_contacts(plan,median,material)
    expected=None if not matches else SeparatorFaceExtension(plan.source_id,plan.query_id,plan.band_id,
        plan.face.observation_id,matches)
    if read.extension!=expected:
        raise ValueError("separator face changed its original stock or signed response")


def _separator_face_candidates(bands):
    direct = tuple(band for band in bands if band.measurement_basis == SeparatorBandMeasurementBasis.DIRECT_TRACE
                   and band.evidence_state == BoundaryEvidenceState.SUPPORT
                   and band.material_polarity == SeparatorMaterialPolarity.DARK)
    partial = tuple(band for band in direct if band.material_support_region_count == SPATIAL_SUPPORT_REGION_COUNT - 1)
    donors = tuple(band for band in direct if band.material_support_region_count == SPATIAL_SUPPORT_REGION_COUNT)
    return partial, donors


def plan_original_separator_faces(source_id, query, source_shape, sequence_edges, bands, measurements, work,
                                  *, candidates=None, donor_budget=None):
    partial, donors = _separator_face_candidates(bands) if candidates is None else candidates
    if not partial or not donors:
        return None
    raw_total = sum(len(item.transitions) + len(item.broad_material_transitions) for item in measurements)
    retained = 4096 + 128 * (len(sequence_edges) + len(bands) + raw_total)
    traces = len(query.trace_positions_px)
    if not work.reserve(NativeCompartmentStage.SEPARATOR_FACE_EXTENSION_PLAN,
                         retained + 256 * (len(partial) + len(donors)) * (raw_total + traces + 1),
                         2 * retained, retain=retained):
        return None
    originals = tuple(item for item in measurements if item.coverage.complete)
    edges = {edge.observation_id: edge for edge in sequence_edges}
    raw = {point.transition_id: point for item in originals
           for point in (*item.transitions, *item.broad_material_transitions)}
    broad = {item.query.query_id: item.broad_material_transitions for item in originals}
    plans = tuple(plan for band in partial for plan in separator_face_extension_plans(
        source_id, query, source_shape, band, edges, raw, broad))
    if not plans:
        return None
    groups = []
    for _, grouped in groupby(plans, key=lambda plan: plan.band_id):
        planned = tuple(grouped)
        joint = Box(min(plan.source_box.left for plan in planned), min(plan.source_box.top for plan in planned),
                    max(plan.source_box.right for plan in planned), max(plan.source_box.bottom for plan in planned))
        groups.append(tuple(replace(plan, source_box=joint) for plan in planned))
    balance = work if donor_budget is None else donor_budget
    ordered = sorted(donors, key=lambda band: (-band.material_contrast_interval.minimum, str(band.observation_id)))
    donor = next((band for band in ordered if stock_reference_fits(source_shape, band, edges, raw,
                  query.trace_positions_px, 0, balance)), None)
    return None if donor is None else (donor, edges, raw, tuple(groups))


def separator_face_group_cost(group, reference):
    plan = group[0]
    columns = min(plan.source_box.width, 32)
    facets = len(reference.planes)
    storage = 4096 + (plan.sites + 3) // 4 + 24 * plan.source_box.height * plan.tile_count
    temporary = 80 * plan.sites + 64 * plan.source_box.height * columns * facets + storage
    return (192 + 64 * len(group) + 16 * facets) * plan.sites, temporary, storage


def reserve_separator_face_group(group, reference, work):
    visits, temporary, retained = separator_face_group_cost(group, reference)
    return work.reserve(NativeCompartmentStage.SEPARATOR_FACE_EXTENSION_READ, visits, temporary, retain=retained)


def extend_original_separator_faces(field, query, sequence_edges, bands, measurements, work):
    """Attempt source measurements only when an original partial band can gain a region."""
    if work.exhausted or field.source_rgb.dtype != np.uint16:
        return None
    candidates = _separator_face_candidates(bands)
    if not all(candidates):
        return None
    source = field.source_rgb if query.boundary_axis == BoundaryAxis.Y else field.source_rgb.transpose(1, 0, 2)
    from .native_stock_partition import observe_stock_exterior_palettes, stock_exterior_palettes_supported

    palettes = observe_stock_exterior_palettes(source, query, work)
    if not stock_exterior_palettes_supported(palettes):
        return None
    source_shape = source.shape[:2]
    original = plan_original_separator_faces(field.source_id, query, source_shape, sequence_edges, bands, measurements,
                                             work, candidates=candidates)
    if original is None:
        return None
    donor, edges, raw, groups = original
    reference = _read_stock(source, donor, edges, raw, query.trace_positions_px, 0,
                            NativeCompartmentStage.BARRIER_REFERENCE, work)
    if reference is None:
        return None
    visits = retained = 0
    for group in groups:
        step_visits, temporary, storage = separator_face_group_cost(group, reference)
        visits += step_visits
        if visits > work.remaining_visits or retained + temporary > work.remaining_bytes:
            return None
        retained += storage
    result = []
    for group in groups:
        if not reserve_separator_face_group(group, reference, work):
            return None
        median, material = _read_pair_pixels(source, group[0], reference)
        codes = np.asarray(2*median,dtype="<u4").tobytes().hex()
        mask = _pack(material)
        result.extend(_observe_separator_face_extension(plan, median, material, codes, mask) for plan in group)
    return SeparatorFaceExtensionStage(field.source_id, query.lane_id, query.query_id, source_shape,
                                       donor.observation_id, reference, palettes, tuple(result))


def certified_separator_face_extensions(stage, stock):
    if (stage is None or stock is None or stage.source_id != stock.source_id or stage.lane_id != stock.lane_id
            or stage.baseline_query_id != stock.query_id or stage.source_shape != stock.source_shape
            or stage.reference != stock.stock_reference):
        return ()
    cores = tuple(item.plan.read_interval for item in stock.divider_attempts if item is not None)
    result = []
    for read in stage.reads:
        if read.extension is None:
            continue
        candidates = tuple((first, past) for first, past in cores if all(
            low <= first < past <= high for _, low, high in read.plan.material_corridors))
        if len(candidates) == 1:
            result.append(replace(read.extension, stock_divider_interval=candidates[0]))
    return tuple(result)


def attach_separator_face_extensions(bands, stage, stock):
    supported = {}
    for extension in certified_separator_face_extensions(stage, stock):
        supported.setdefault(extension.band_id, []).append(extension)
    if not supported:
        return bands
    return tuple(replace(band,native_face_extensions=tuple(supported[band.observation_id]))
                 if band.observation_id in supported else band for band in bands)
