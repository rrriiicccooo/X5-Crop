"""Test whether a registered separator's proposed START lies inside the next photo."""

from dataclasses import dataclass, replace

import numpy as np

from ...domain import Box, ObservationId
from .line_observations import PhysicalLineRegion
from .model import (
    BoundaryAxis, BoundaryEvidenceState, BoundaryRole, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC,
    SPATIAL_SUPPORT_REGION_COUNT, independent_spatial_support_count,
)
from .native_aperture_leader_connection import _occupied_cells
from .native_aperture_raster import _read_stock, stock_reference_fits
from .native_aperture_terminals import NativeTerminalSceneWitness
from .native_compartment_work import NativeCompartmentStage
from .native_contact_separator import (
    _both_rails_reach_exterior, _complete_stock_core, _observe_spectral_color, _observe_stock_color,
    _same_stock_full_core, reserve_spectral_contact_core, reserve_spectral_contact_local,
    spectral_contact_core_preflight, spectral_contact_local_preflight,
)
from .native_contact_source_faces import source_contact_scenes
from .native_film_material import NativeFilmMaterialReference
from .native_material_direct_rails import GuardedRasterColorRead
from .native_separator_face_extension import _material_corridors, _original_face
from .native_stock_partition import stock_divider_core_interval
from .observation_types import (
    BoundaryEdgeMeasurementBasis, SeparatorBandMeasurementBasis, SeparatorMaterialPolarity,
)


@dataclass(frozen=True, slots=True)
class InteriorSeparatorPlan:
    band_id: ObservationId
    rejected_start_id: ObservationId
    start_region: PhysicalLineRegion
    source_box: Box
    source_shape: tuple[int, int]
    core_interval: tuple[int, int]
    original_trace_positions: tuple[int, ...]
    short_kernel: int
    stride: int
    exterior_kernels: tuple[int, int, int]
    scene_cells: tuple[NativeTerminalSceneWitness, ...]

    def __post_init__(self):
        normal, transverse = self.source_shape
        first, past = self.core_interval
        box = self.source_box
        short, long, gap = self.exterior_kernels
        if (not isinstance(self.band_id, ObservationId) or not isinstance(self.rejected_start_id, ObservationId)
                or not isinstance(self.start_region, PhysicalLineRegion)
                or not isinstance(box, Box) or len(self.original_trace_positions) < 2
                or not 0 <= box.top < first < past < box.bottom <= normal
                or not 0 <= box.left <= self.original_trace_positions[0]
                    < self.original_trace_positions[-1] < box.right <= transverse
                or not 0 < gap < short < long or self.short_kernel <= 0 or self.stride <= 0
                or any(not isinstance(witness, NativeTerminalSceneWitness) for witness in self.scene_cells)):
            raise ValueError("interior separator lost its original source or stock corridor")


@dataclass(frozen=True, slots=True)
class InteriorSeparatorRead:
    plan: InteriorSeparatorPlan
    reference: NativeFilmMaterialReference | None
    original_rail_rgb_hex: str
    core_stock_color: GuardedRasterColorRead | None
    local_stock_color: GuardedRasterColorRead | None
    witness: NativeTerminalSceneWitness | None

    def __post_init__(self):
        if (not isinstance(self.plan, InteriorSeparatorPlan)
                or self.reference is not None and not isinstance(self.reference, NativeFilmMaterialReference)
                or self.original_rail_rgb_hex and self.reference is None
                or self.witness is not None and (self.local_stock_color is None or self.witness not in self.plan.scene_cells)):
            raise ValueError("interior separator lost its independent stock or registered image witness")


def interior_separator_plans(shape, query, edges, bands, raw):
    traces = query.trace_positions_px
    if not traces:
        return ()
    normal, transverse = shape
    scale = query.boundary_axis_scale_px_per_mm.maximum
    trace_scale = query.trace_axis_scale_px_per_mm.maximum
    short, long = SPEC.transition_gap_px(scale), SPEC.local_window_px(scale)
    stride = SPEC.local_window_px(trace_scale)
    rail = SPEC.local_window_px(trace_scale)
    rail_broad = SPEC.broad_material_window_px(trace_scale)
    if not (0 < short < long and 0 < rail < rail_broad):
        return ()
    first_trace, last_trace = traces[0], traces[-1]
    first, past = first_trace - long, last_trace + long + 1
    if not 0 <= first < past <= transverse:
        return ()
    plans = []
    for band in bands:
        if band.material_support_region_count != SPATIAL_SUPPORT_REGION_COUNT - 1:
            continue
        left = edges.get(band.left_edge_observation_id)
        right = edges.get(band.right_edge_observation_id)
        if (left is None or right is None or right.physical_line_region is None
                or (left.polarity, right.polarity) != (-1, 1)
                or left.qualified_anchor_roles != (BoundaryRole.END,)
                or right.qualified_anchor_roles != (BoundaryRole.START,)
                or any(edge.measurement_basis != BoundaryEdgeMeasurementBasis.DIRECT_TRACE for edge in (left, right))
                or independent_spatial_support_count(traces, left.trace_coordinates_px)
                    != SPATIAL_SUPPORT_REGION_COUNT
                or independent_spatial_support_count(traces, right.trace_coordinates_px)
                    != SPATIAL_SUPPORT_REGION_COUNT - 1):
            continue
        left_face, right_face = (_original_face(edge, raw) for edge in (left, right))
        if left_face is None or right_face is None:
            continue
        common = _material_corridors(left_face, right_face, frozenset(band.transition_ids), short)
        if (independent_spatial_support_count(traces, tuple(trace for trace, _, _ in common))
                != SPATIAL_SUPPORT_REGION_COUNT - 1):
            continue
        earliest = max(lo for _, lo, _ in common)
        latest = min(hi for _, _, hi in common)
        if latest - earliest < 2 * long:
            continue
        low, high = stock_divider_core_interval(query, (earliest, latest))
        # The scene read uses the same inward reach as the leading role front.
        # The original paired corridor supplies only the stock search domain.
        bounds = Box(first, max(0, low - 12 * long), past, min(normal, high + 12 * long))
        plans.append(InteriorSeparatorPlan(band.observation_id, right.observation_id, right.physical_line_region,
            bounds, shape, (low, high), traces, short, stride, (rail, rail_broad, SPEC.transition_gap_px(trace_scale)), ()))
    return tuple(plans)


def interior_separator_bands(bands, edges):
    return tuple(band for band in bands if band.evidence_state == BoundaryEvidenceState.SUPPORT
        and band.measurement_basis == SeparatorBandMeasurementBasis.DIRECT_TRACE
        and band.material_polarity == SeparatorMaterialPolarity.DARK
        and band.gap_interval_px.minimum > 0
        and band.left_edge_observation_id in edges and band.right_edge_observation_id in edges)


def reserve_interior_separator_plan(work, edges, bands, trace_count):
    # The immutable transition index already exists. Only the enrolled band
    # faces and the donor windows use it, through their original references.
    references = sum(len(band.transition_ids)
                     + len(edges[band.left_edge_observation_id].transition_ids)
                     + len(edges[band.right_edge_observation_id].transition_ids) for band in bands)
    count = len(bands)
    metadata = 4096 + 256 * (len(edges) + count + references)
    visits = metadata + 64 * (references + count * (trace_count + 1)) * (count + 1)
    return work.reserve(NativeCompartmentStage.INTERIOR_SEPARATOR_PLAN, visits, 2 * metadata)


def interior_separator_donor(plan, query, edges, bands, raw, work):
    low, high = plan.core_interval
    donors = sorted(
        (band for band in bands if band.material_support_region_count == SPATIAL_SUPPORT_REGION_COUNT),
        key=lambda band: (abs(edges[band.left_edge_observation_id].canonical_position_px - (low + high) / 2),
                          str(band.observation_id)))
    return next((band for band in donors if stock_reference_fits(
        plan.source_shape, band, edges, raw, query.trace_positions_px, 0, work)), None)


def select_interior_separator_plan(shape, query, edges, original, raw, work):
    for plan in interior_separator_plans(shape, query, edges, original, raw):
        donor = interior_separator_donor(plan, query, edges, original, raw, work)
        if donor is not None:
            return plan, donor
    return None


def _cell_precedes_start(plan, cell):
    if cell.top < plan.core_interval[1]:
        return False
    bounds = (plan.start_region.project(at) for at in (cell.left - .5, cell.right - .5))
    return cell.bottom - .5 < min(interval.minimum for interval in bounds)


def interior_separator_occupied_cells(plan, query, occupancy, work):
    box = plan.source_box
    count = occupancy.occupied_cell_count
    visits = 4096 + (128 + 64 * len(plan.start_region.vertices)) * count
    if not work.reserve(NativeCompartmentStage.LEADING_ROLE_FRONT_CELLS, visits, 8192 + 512 * count):
        return None
    coverage = Box(plan.original_trace_positions[0], box.top, plan.original_trace_positions[-1] + 1, box.bottom)
    cells = _occupied_cells(occupancy, query, coverage)
    if (len({cell.spatial_region for cell in cells}) != SPATIAL_SUPPORT_REGION_COUNT
            or not any(_cell_precedes_start(plan, witness.box) for witness in cells)):
        return None
    retained = 4096 + 256 * len(cells)
    return cells if work.reserve(NativeCompartmentStage.LEADING_ROLE_FRONT_CELLS, 0, retained, retain=retained) else None


def interior_start_witness(plan, core, exterior, local):
    if exterior is None or local is None:
        return None
    bodies = source_contact_scenes(plan, local)
    if bodies is None:
        return None
    stock, scenes, (_, later), _ = bodies
    native = _same_stock_full_core(plan, stock, core)
    if native is None or not np.array_equal(native, core):
        return None
    bounds = plan.source_box
    for witness in plan.scene_cells:
        cell = witness.box
        if not _cell_precedes_start(plan, cell):
            continue
        component = scenes[cell.top-bounds.top:cell.bottom-bounds.top, cell.left-bounds.left:cell.right-bounds.left]
        if np.all(component == later):
            return witness
    return None


def observe_interior_separator(field, query, sequence_edges, bands, raw, occupancy, work):
    from .native_leading_role_front import NativeLeadingRoleStage

    if occupancy is None or work.exhausted or field.source_rgb.dtype != np.uint16:
        return None
    pixels = field.source_rgb if query.boundary_axis == BoundaryAxis.Y else field.source_rgb.transpose(1, 0, 2)
    edges = {edge.observation_id: edge for edge in sequence_edges}
    original = interior_separator_bands(bands, edges)
    if not any(band.material_support_region_count == SPATIAL_SUPPORT_REGION_COUNT - 1 for band in original):
        return None
    if not reserve_interior_separator_plan(work, edges, original, len(query.trace_positions_px)):
        return None
    selected = select_interior_separator_plan(pixels.shape[:2], query, edges, original, raw, work)
    if selected is None:
        return None
    plan, donor = selected
    cells = interior_separator_occupied_cells(plan, query, occupancy, work)
    if cells is None:
        return None
    plan = replace(plan, scene_cells=cells)
    reference = _read_stock(pixels, donor, edges, raw, query.trace_positions_px, 0,
                            NativeCompartmentStage.BARRIER_REFERENCE, work)
    core_codes = ""
    core_work = local_work = witness = None
    if reference is not None:
        planes = np.asarray(reference.planes)
        if spectral_contact_core_preflight(plan, planes, work):
            held = reserve_spectral_contact_core(plan, work)
            lo, hi = plan.core_interval
            original_core = pixels[lo:hi]
            core_codes = np.asarray(original_core, dtype="<u2").tobytes().hex()
            matched, core_work = _observe_stock_color(original_core, planes, work, held)
            core = None if matched is None else _complete_stock_core(plan, matched)
            exterior = None if core is None else _both_rails_reach_exterior(plan, original_core, core)
            if exterior is not None and spectral_contact_local_preflight(plan, planes, work):
                held = reserve_spectral_contact_local(plan, work)
                box = plan.source_box
                image = pixels[box.top:box.bottom, box.left:box.right]
                local, local_work = _observe_spectral_color(plan, image, planes, core, work, held)
                witness = interior_start_witness(plan, core, exterior, local)
    read = InteriorSeparatorRead(plan, reference, core_codes, core_work, local_work, witness)
    return NativeLeadingRoleStage(field.source_id, query.lane_id, field.source_extent, query.query_id,
                                  donor.observation_id, (read,))
