"""Verify both original faces of terminal film with same-source stock."""

from dataclasses import dataclass
import math

import numpy as np
from scipy.ndimage import label

from ...domain import Box, FiniteInterval, ObservationId
from .model import (
    BoundaryAxis, BoundaryEvidenceState, BoundaryRole, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC,
    SPATIAL_SUPPORT_REGION_COUNT, independent_spatial_support_count,
)
from .native_aperture_leader_connection import _occupied_cells
from .native_aperture_raster import _read_stock
from .native_aperture_terminals import NativeTerminalSceneWitness
from .native_compartment_work import NativeCompartmentStage
from .native_contact_photo_span import PhotoSpanFace, _face_component_pairs
from .native_exterior_contrast import outward_stock_contacts
from .native_film_material import NativeFilmMaterialReference, _distance
from .native_photo_material_membership import _pack
from .native_raster_guarded_partition import _terminal_plans, guarded_stock_donors
from .native_separator_face_extension import _original_face
from .native_terminal_stock_protection import TerminalStockProtection
from .observation_types import (
    BoundaryEdgeMeasurementBasis, SeparatorBandMeasurementBasis, SeparatorMaterialPolarity,
)
from .template_photo_support import native_sequence_projection


@dataclass(frozen=True, slots=True)
class TerminalStockFacePlan:
    source_id: str
    query_id: str
    lane_id: str
    source_shape: tuple[int, int]
    width_axis: BoundaryAxis
    direction: int
    role: BoundaryRole
    outer_material_id: ObservationId
    inner_face: PhotoSpanFace
    outer_face: PhotoSpanFace
    increasing: bool
    outer_read_interval: tuple[int, int]
    source_box: Box
    stride: int
    short_kernel: int
    long_kernel: int
    scene_cells: tuple[NativeTerminalSceneWitness, ...]


@dataclass(frozen=True, slots=True)
class TerminalStockFaceEvidence:
    stock_component: int
    scene_component: int
    exterior_component: int
    original_scene_ids: tuple[ObservationId, ...]


@dataclass(frozen=True, slots=True)
class TerminalStockFaceRead:
    reference: NativeFilmMaterialReference
    material_mask_hex: str
    evidence: TerminalStockFaceEvidence | None


@dataclass(frozen=True, slots=True)
class TerminalStockFaceAttempt:
    plan: TerminalStockFacePlan
    original_outer_rgb_hex: str
    original_face_medians_hex: str
    stock_reads: tuple[TerminalStockFaceRead, ...]

    @property
    def supported(self):
        return any(read.evidence is not None for read in self.stock_reads)


@dataclass(frozen=True, slots=True)
class NativeTerminalStockFaces:
    donor_band_id: ObservationId
    attempts: tuple[TerminalStockFaceAttempt, ...]


def terminal_stock_output_protections(stage, sequence_edges):
    if stage is None:
        return ()
    originals = {edge.observation_id: edge for edge in sequence_edges}
    guards = []
    for attempt in stage.attempts:
        if not attempt.supported:
            continue
        plan = attempt.plan
        outer = originals.get(plan.outer_face.observation_id)
        if outer is None or outer.full_direction_interval_degrees is None:
            continue
        projected = native_sequence_projection(outer.effective_full_position_interval_px,
            outer.full_direction_interval_degrees, outer.reference_trace_px, outer.physical_line_region,
            FiniteInterval(-.5, plan.source_shape[1] - .5))
        hull = FiniteInterval(
            min(projected.minimum, *(ray.position_px.minimum for ray in plan.outer_face.rays)),
            max(projected.maximum, *(ray.position_px.maximum for ray in plan.outer_face.rays)))
        guards.append(TerminalStockProtection(plan.source_id, plan.lane_id, plan.query_id, plan.width_axis,
            plan.direction, plan.role, plan.outer_material_id, plan.inner_face.observation_id,
            plan.outer_face.observation_id, hull))
    return tuple(guards)


def _scene_guided_terminal_box(occupancy, query, bounds, terminal_limit, increasing, left, right, normal):
    cells = _occupied_cells(occupancy, query, bounds)
    by_region = [{} for _ in range(SPATIAL_SUPPORT_REGION_COUNT)]
    for witness in cells:
        cell = witness.box
        distance = terminal_limit - cell.bottom if increasing else cell.top - terminal_limit
        order = (distance, cell.top, cell.left, cell.bottom, cell.right)
        candidates = by_region[witness.spatial_region]
        previous = candidates.get(witness.content_observation_id)
        if previous is None or order < previous[0]:
            candidates[witness.content_observation_id] = (order, witness)
    if not all(by_region):
        return None
    witnesses = tuple(witness for region in by_region
        for _, witness in sorted(region.values(), key=lambda row: row[0])[:SPATIAL_SUPPORT_REGION_COUNT])
    top = min(item.box.top for item in witnesses) if increasing else 0
    bottom = normal if increasing else max(item.box.bottom for item in witnesses)
    return Box(left, top, right, bottom), tuple(cell for cell in cells if top <= cell.box.top and cell.box.bottom <= bottom)


def terminal_stock_face_plans(source_id, query, shape, edges, raw, outer_material, donor, occupancy, direction):
    normal, transverse = shape
    traces = query.trace_positions_px
    stride = SPEC.local_window_px(query.trace_axis_scale_px_per_mm.maximum)
    scale = query.boundary_axis_scale_px_per_mm.maximum
    short, long = SPEC.transition_gap_px(scale), SPEC.local_window_px(scale)
    aperture_plans = _terminal_plans(query, normal)
    if len(aperture_plans) != 2 or not 0 < short < long or not stride:
        return ()
    left, right = traces[0] // stride * stride, (traces[-1] // stride + 1) * stride
    if right > transverse:
        return ()
    lower_donor = math.floor(edges[donor.left_edge_observation_id].full_position_interval_px.minimum)
    upper_donor = math.ceil(edges[donor.right_edge_observation_id].full_position_interval_px.maximum)
    direct = (BoundaryEdgeMeasurementBasis.DIRECT_TRACE, BoundaryEdgeMeasurementBasis.DIRECT_WITH_AGGREGATE)
    plans = []
    for boundary in outer_material:
        if (boundary.independent_support_region_count != SPATIAL_SUPPORT_REGION_COUNT
                or boundary.material_polarities != (SeparatorMaterialPolarity.DARK,)
                or boundary.native_source_exterior is not None):
            continue
        inner = edges.get(boundary.boundary_edge_observation_id)
        outer = edges.get(boundary.exterior_edge_observation_id)
        if any(edge is None or edge.measurement_basis not in direct for edge in (inner, outer)):
            continue
        increasing = (boundary.role == BoundaryRole.END) == (direction > 0)
        sign = 1 if increasing else -1
        if ((inner.polarity, outer.polarity) != (-sign, sign)
                or outer.trace_coordinates_px != traces
                or independent_spatial_support_count(traces, inner.trace_coordinates_px) != SPATIAL_SUPPORT_REGION_COUNT):
            continue
        inner_face, outer_face = (_original_face(edge, raw) for edge in (inner, outer))
        if inner_face is None or outer_face is None:
            continue
        outer_interval = aperture_plans[int(increasing)].normal_interval
        if any(not outer_interval[0] < ray.position_px.minimum <= ray.position_px.maximum < outer_interval[1] - 1
               for ray in outer_face.rays):
            continue
        inner_low = math.floor(min(ray.position_px.minimum for ray in inner_face.rays))
        inner_high = math.ceil(max(ray.position_px.maximum for ray in inner_face.rays))
        terminal_limit = inner_low if increasing else inner_high
        bounds = (Box(traces[0], max(0, upper_donor + long), traces[-1], inner_low - 2 * long) if increasing
                  else Box(traces[0], inner_high + 2 * long, traces[-1], min(normal, lower_donor - long)))
        measured = None if not bounds.valid() else _scene_guided_terminal_box(
            occupancy, query, bounds, terminal_limit, increasing, left, right, normal)
        if measured is None:
            continue
        box, cells = measured
        plans.append(TerminalStockFacePlan(source_id, query.query_id, query.lane_id, shape, query.boundary_axis,
            direction, boundary.role, boundary.observation_id, inner_face, outer_face, increasing,
            outer_interval, box, stride, short, long, cells))
    return tuple(plan for plan in plans if sum(other.increasing == plan.increasing for other in plans) == 1)


def terminal_stock_suffix_reaches_outer_face(plan, profiles, scale):
    first, past = plan.outer_read_interval
    local, broad, gap = SPEC.local_window_px(scale), SPEC.broad_material_window_px(scale), SPEC.transition_gap_px(scale)
    for profile, ray in zip(profiles, plan.outer_face.rays, strict=True):
        oriented = profile if plan.increasing else profile[::-1]
        cuts = outward_stock_contacts(oriented, local, broad, gap)
        actual = first + cuts - .5 if plan.increasing else past - cuts - .5
        if not np.any((ray.position_px.minimum <= actual) & (actual <= ray.position_px.maximum)):
            return False
    return True


def terminal_stock_scene_contacts(plan, median, material):
    stock = label(material)[0]
    scenes = label(~material)[0]
    actual_exterior = scenes[-1 if plan.increasing else 0]
    exterior = int(actual_exterior[0])
    if not exterior or not np.all(actual_exterior == exterior):
        return None
    inner = _face_component_pairs(plan, plan.inner_face, median, stock, scenes)
    outer = _face_component_pairs(plan, plan.outer_face, median, stock, scenes)
    box = plan.source_box
    witnessed = {}
    for witness in plan.scene_cells:
        cell = witness.box
        view = scenes[cell.top - box.top:cell.bottom - box.top, cell.left - box.left:cell.right - box.left]
        component = int(view[0, 0])
        if component and component != exterior and np.all(view == component):
            witnessed.setdefault(component, {}).setdefault(witness.spatial_region, witness.content_observation_id)
    attached = [(film, scene) for film, scene in inner if (film, exterior) in outer
                and len(witnessed.get(scene, {})) == SPATIAL_SUPPORT_REGION_COUNT]
    if len(attached) != 1:
        return None
    film, scene = attached[0]
    return TerminalStockFaceEvidence(film, scene, exterior,
        tuple(witnessed[scene][region] for region in range(SPATIAL_SUPPORT_REGION_COUNT)))


def terminal_stock_reference_radii(plan):
    radius = (plan.stride - 1) // 2
    return (radius, 0) if radius else (0,)


def measure_native_terminal_stock_faces(field, query, sequence_edges, raw_bands, raw, outer_material, occupancy,
                                        *, direction, work):
    if not outer_material or occupancy is None or work.exhausted or field.source_rgb.dtype != np.uint16:
        return None
    edges = {edge.observation_id: edge for edge in sequence_edges}
    exterior_edges = {edge for item in outer_material for edge in (
        item.boundary_edge_observation_id, item.exterior_edge_observation_id)}
    donors = guarded_stock_donors(tuple(band for band in raw_bands
        if band.measurement_basis == SeparatorBandMeasurementBasis.DIRECT_TRACE
        and band.evidence_state == BoundaryEvidenceState.SUPPORT
        and band.material_polarity == SeparatorMaterialPolarity.DARK
        and all(identity in edges and identity not in exterior_edges for identity in (
            band.left_edge_observation_id, band.right_edge_observation_id))))
    if not donors:
        return None
    size = occupancy.occupied_cell_count
    if not work.reserve(NativeCompartmentStage.TERMINAL_STOCK_PLAN,
        4096 + 256 * size + 256 * (len(sequence_edges) + len(raw_bands) + len(outer_material)),
        8192 + 512 * size + 256 * len(sequence_edges)):
        return None
    donor = donors[0]
    ordered = field.source_rgb if query.boundary_axis == BoundaryAxis.Y else field.source_rgb.transpose(1, 0, 2)
    plans = terminal_stock_face_plans(field.source_id, query, ordered.shape[:2], edges, raw, outer_material,
                                     donor, occupancy, direction)
    scale = query.boundary_axis_scale_px_per_mm.maximum
    attempts = []
    references = {}
    for plan in plans:
        first, past = plan.outer_read_interval
        traces = tuple(ray.trace_px for ray in plan.outer_face.rays)
        sites = (past - first) * len(traces)
        retained = 4096 + 12 * sites
        if not work.reserve(NativeCompartmentStage.TERMINAL_STOCK_SUFFIX,
                             128 * sites, retained + 128 * sites, retain=retained):
            return None
        rays = ordered[first:past, traces].transpose(1, 0, 2)
        rgb = np.asarray(rays, dtype='<u2').tobytes().hex()
        if not terminal_stock_suffix_reaches_outer_face(plan, rays, scale):
            attempts.append(TerminalStockFaceAttempt(plan, rgb, '', ()))
            continue
        box = plan.source_box
        sites = box.width * box.height
        retained = 4096 + 24 * box.height * (box.width // plan.stride)
        if not work.reserve(NativeCompartmentStage.TERMINAL_STOCK_MEDIANS,
                            128 * sites, retained + 32 * sites, retain=retained):
            return None
        window = ordered[box.top:box.bottom, box.left:box.right]
        median = np.median(window.reshape(box.height, box.width // plan.stride, plan.stride, 3), axis=2)
        saved = np.asarray(2 * median, dtype='<u4').tobytes().hex()
        reads = []
        for radius in terminal_stock_reference_radii(plan):
            if radius not in references:
                references[radius] = _read_stock(ordered, donor, edges, raw, query.trace_positions_px, radius,
                                                NativeCompartmentStage.BARRIER_REFERENCE, work)
            reference = references[radius]
            if reference is None:
                continue
            facets = len(reference.planes)
            retained = 4096 + (sites + 3) // 4
            temporary = retained + 64 * sites + 32 * facets * box.height * min(32, box.width)
            if not work.reserve(NativeCompartmentStage.TERMINAL_STOCK_CONTACT,
                               (256 + 16 * facets) * sites, temporary, retain=retained):
                return None
            classified = np.empty(window.shape[:2], dtype=bool)
            planes = np.asarray(reference.planes)
            for start in range(0, box.width, 32):
                classified[:, start:start + 32] = _distance(window[:, start:start + 32], planes) == 0
            evidence = terminal_stock_scene_contacts(plan, median, classified)
            reads.append(TerminalStockFaceRead(reference, _pack(classified), evidence))
            if evidence is not None:
                break
        attempts.append(TerminalStockFaceAttempt(plan, rgb, saved, tuple(reads)))
    return (NativeTerminalStockFaces(donor.observation_id, tuple(attempts))
            if any(attempt.supported for attempt in attempts) else None)
