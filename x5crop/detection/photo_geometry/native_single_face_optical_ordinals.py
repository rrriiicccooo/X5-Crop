"""Verify original divider order when the initial stock has one registered face."""

from dataclasses import dataclass
import math

import numpy as np

from ...domain import ObservationId
from .model import PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC
from .native_aperture_raster import (
    _scene_candidate_cells, _scene_cells, reserve_scene_color_reads, reserve_scene_inventory,
)
from .native_clipped_optical_ordinals import _read_rgb, _rgb_bytes
from .native_compartment_work import NativeCompartmentStage
from .native_contact_separator import (
    _observe_stock_color, reserve_spectral_contact_core, spectral_contact_core_preflight,
)
from .native_film_material import paired_stock_color_planes
from .native_material_compartments import observe_material_partition
from .native_optical_compartments import (
    OpticalStockCorePlan, optical_compartment_kernels, optical_compartment_rail_connections,
    optical_compartment_rail_plan, optical_stock_wall, reserve_optical_compartment_rails,
)
from .native_optical_exterior import _signed_cuts, replay_optical_signed_cuts
from .native_ordinal_role_evidence import NativeOrdinalRoleEvidence
from .native_raster_guarded_partition import guarded_direct_positions, reserve_guarded_ordinal_membership
from .native_scoped_optical_coverage import ConnectedOpticalRails
from .native_separator_face_extension import _original_face
from .native_stock_partition import (
    _stock_interval_registration, _stock_trace_sampling, reserve_stock_interval_registration,
    stock_candidate_runs, stock_divider_core_interval,
)
from .observation_types import BoundaryEdgeMeasurementBasis


@dataclass(frozen=True, slots=True)
class SingleFaceStockRead:
    face_id: ObservationId
    normal_windows: tuple[tuple[int, int, int], ...]
    original_rgb_hex: str
    planes: tuple[tuple[float, ...], ...]


@dataclass(frozen=True, slots=True)
class SingleFaceOpticalOrdinalRead:
    stock: SingleFaceStockRead
    stripe_medians_hex: str
    divider_rgb_hex: tuple[str, ...]
    optical_median_blocks: tuple[tuple[str, ...], tuple[str, ...]]
    connected_rails: ConnectedOpticalRails


def _stock_face(shape, query, edges, raw, width, local):
    # Start from the signed original transitions. No candidate's ordinal or
    # proposed photo edge tells this measurement where the film material is.
    face = None
    for edge in edges:
        position = edge.effective_full_position_interval_px
        if (edge.measurement_basis not in (BoundaryEdgeMeasurementBasis.DIRECT_TRACE,
                                          BoundaryEdgeMeasurementBasis.DIRECT_WITH_AGGREGATE)
                or edge.physical_line_region is None or edge.polarity not in (-1, 1)
                or edge.trace_coordinates_px != query.trace_positions_px
                or position.minimum < width or position.maximum > shape[0] - width):
            continue
        candidate = _original_face(edge, raw)
        if candidate is None:
            continue
        if face is not None:
            return None
        face = candidate
    if face is None:
        return None
    windows = []
    for ray in face.rays:
        if face.polarity == 1:
            past = math.floor(ray.position_px.minimum) - 2 * local
            first = past - local
        else:
            first = math.ceil(ray.position_px.maximum) + 2 * local
            past = first + local
        if not 0 <= first < past <= shape[0] or not 0 <= ray.trace_px < shape[1]:
            return None
        windows.append((ray.trace_px, first, past))
    return face, tuple(windows)


def _seed_attached(face, windows, span, wall, classified, local):
    # The color reference must be inside this exact connected stock wall,
    # with the original signed face next to its measured darker side.
    adjoining = span[1] if face.polarity == 1 else span[0]
    return all(
        ray.position_px.minimum - local <= adjoining <= ray.position_px.maximum + local
        and 0 <= first - wall.first < past - wall.first <= len(wall.material)
        and np.all(classified[first - wall.first:past - wall.first, trace])
        and np.all(wall.material[first - wall.first:past - wall.first, trace])
        for ray, (trace, first, past) in zip(face.rays, windows, strict=True)
    )


def _interior_stripe_intervals(query, shape, width):
    sampling = _stock_trace_sampling(query, shape)
    if sampling is None:
        return ()
    _, step, row_count = sampling
    # Measure one full bin before and after the eligible span to distinguish
    # a closed run from the visible tail of an overlong run.
    first = max(0, math.floor(width / step) - 1)
    past = min(row_count, math.ceil((shape[0] - width) / step) + 1)
    return ((first, past),) if first < past else ()


def _optical_core_intervals(query, spans, short, windows):
    seed_first = min(first for _, first, _ in windows)
    seed_past = max(past for _, _, past in windows)
    has_origin = False
    cores = []
    for first, past in spans:
        low, high = first + short, past - short
        core_first, core_past = stock_divider_core_interval(query, (low, high))
        if low <= seed_first < seed_past <= high:
            has_origin = True
            size = max(core_past - core_first, seed_past - seed_first)
            core_first = max(low, seed_past - size, min(core_first, seed_first, high - size))
            core_past = core_first + size
        cores.append((core_first, core_past))
    return tuple(cores) if has_origin else ()


def measure_single_face_optical_ordinals(source, shape, query, occupancy, edges, raw, measurements,
                                         template, work, *, replay=None, replay_scene_colors=None,
                                         original_scene_colors=()):
    scale = query.boundary_axis_scale_px_per_mm.maximum
    local = SPEC.local_window_px(scale)
    short = SPEC.transition_gap_px(scale)
    width = template.frame_width_px.minimum
    stripe_intervals = _interior_stripe_intervals(query, shape, width)
    if not stripe_intervals:
        return None
    origin = _stock_face(shape, query, edges, raw, width, local)
    if origin is None:
        return None
    face, windows = origin
    samples = local * len(windows)
    retain = 8192 + 32 * samples
    if not work.reserve(NativeCompartmentStage.BARRIER_REFERENCE, 8192 + 128 * samples + 64 * samples**2,
                        retain + 65536 * samples, retain=retain):
        return None
    if replay is None:
        colors = np.concatenate([source[first:past, trace] for trace, first, past in windows])
    else:
        if (face.observation_id, windows) != (replay.stock.face_id, replay.stock.normal_windows):
            return None
        colors = _read_rgb(replay.stock.original_rgb_hex, (samples,))
    planes = paired_stock_color_planes(colors.astype(np.float64))
    if not planes:
        return None

    stock = SingleFaceStockRead(face.observation_id, windows, _rgb_bytes(colors), planes)
    minimum_length = 2 * SPEC.broad_material_window_px(scale)
    if replay is None:
        registered = _stock_interval_registration(source, query, stock, work, minimum_length=minimum_length,
                                                  row_intervals=stripe_intervals)
        if registered is None:
            return None
        runs, stripe_medians = registered
    else:
        stripe_medians = replay.stripe_medians_hex
        if not reserve_stock_interval_registration(shape, query, stock, work, row_intervals=stripe_intervals):
            return None
        runs = stock_candidate_runs(query, shape, stock, stripe_medians, minimum_length=minimum_length,
                                    row_intervals=stripe_intervals)
    spans = tuple((first, past) for first, past in runs
                  if width <= first < past <= shape[0] - width and past - first <= template.gap_prior_px.maximum)
    if len(spans) != template.count - 1 or replay is not None and len(replay.divider_rgb_hex) != len(spans):
        return None
    cores = _optical_core_intervals(query, spans, short, windows)
    if not cores:
        return None

    hull = np.asarray(planes)
    kernels = optical_compartment_kernels(query)
    walls, divider_rgbs = [], []
    attached_origins = 0
    for index, ((first, past), (low, high)) in enumerate(zip(spans, cores, strict=True)):
        core = OpticalStockCorePlan(shape, (low, high), query.trace_positions_px, short, kernels)
        if not spectral_contact_core_preflight(core, hull, work):
            return None
        held = reserve_spectral_contact_core(core, work)
        rgb = source[low:high] if replay is None else _read_rgb(replay.divider_rgb_hex[index], (high - low, shape[1]))
        classified, _ = _observe_stock_color(rgb, hull, work, held)
        wall = None if classified is None else optical_stock_wall(core, rgb, classified, work,
            include_exact_rails=True, retain_connected_contacts=True)
        if wall is None:
            return None
        walls.append(wall)
        attached_origins += int(_seed_attached(face, windows, (first, past), wall, classified, local))
        divider_rgbs.append(_rgb_bytes(rgb) if replay is None else replay.divider_rgb_hex[index])
    if attached_origins != 1:
        return None

    rail_plan = optical_compartment_rail_plan(shape, query.boundary_axis, work.source_id, query.lane_id,
                                             face.observation_id, walls, kernels)
    if not reserve_optical_compartment_rails(rail_plan, work):
        return None
    if replay is None:
        pixels = source.transpose(1, 0, 2)
        medians = ([], [])
        masks = tuple(_signed_cuts(side, rail_plan, rows, observed_medians=record)
                      for side, rows, record in zip((pixels, pixels[::-1]), rail_plan.row_counts, medians, strict=True))
    else:
        medians = replay.optical_median_blocks
        masks = tuple(replay_optical_signed_cuts(record, rail_plan, rows)
                      for rows, record in zip(rail_plan.row_counts, medians, strict=True))
    connections = optical_compartment_rail_connections(rail_plan, walls, masks)
    if connections is None:
        return None
    _, connected_depths = connections
    rails = ConnectedOpticalRails(rail_plan, tuple(depth.tobytes().hex() for depth in connected_depths))

    # Both original source ends are retained. This observation answers the
    # order question and supplies no short-axis window or terminal authority.
    colors = []
    limits = (0, shape[0])
    if replay is None:
        cells = _scene_cells(source, occupancy, (), query, hull, work_budget=work, source_limits=limits,
                             record_colors=colors)
    else:
        colors = original_scene_colors
        if not reserve_scene_inventory(work, occupancy.occupied_cell_count):
            return None
        expected = _scene_candidate_cells(occupancy, (), query, source_limits=limits)
        if not reserve_scene_color_reads(work, expected, len(hull), record_colors=True):
            return None
        cells = replay_scene_colors(expected, colors, query, hull)
    witnesses = tuple((box, region) for box, region, _ in cells)
    partition = observe_material_partition(shape, tuple((wall.first, wall.material) for wall in walls),
        query.trace_positions_px, witnesses, trace_guard_px=1, expected_photo_count=template.count, work_budget=work)
    if partition is None or partition.unassigned:
        return None
    positions = guarded_direct_positions(edges, measurements)
    if not reserve_guarded_ordinal_membership(work, cells, positions):
        return None
    roles = NativeOrdinalRoleEvidence(template.direction, partition.compartments, witnesses,
        tuple(identity for _, _, identity in cells), positions, allow_scene_role_refutation=False)
    read = SingleFaceOpticalOrdinalRead(stock, stripe_medians, tuple(divider_rgbs),
                                        tuple(tuple(rows) for rows in medians), rails)
    return read, tuple(colors), partition, roles
