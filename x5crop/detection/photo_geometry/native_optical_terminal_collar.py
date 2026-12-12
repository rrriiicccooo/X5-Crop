"""Bind an original opaque strip end to the same optical rails as a material wall."""

from dataclasses import dataclass
import math

import numpy as np
from scipy.ndimage import label, maximum_filter1d

from ...domain import FiniteInterval, ObservationId
from .model import BoundaryRole, NATIVE_CODE, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC
from .native_compartment_work import NativeCompartmentStage
from .native_contact_separator import _both_rails_reach_exterior, _complete_stock_core
from .native_exterior_contrast import outward_stock_contacts
from .native_optical_exterior import connected_rail_ranges
from .native_separator_face_extension import _original_face
from .observation_types import BoundaryEdgeMeasurementBasis


@dataclass(frozen=True, slots=True)
class OpticalTerminalCollarRead:
    increasing_side: bool
    source_edge_id: ObservationId
    protected_extent_px: FiniteInterval
    original_rgb_hex: str


@dataclass(frozen=True, slots=True)
class _TerminalCollarPlan:
    increasing_side: bool
    source_edge_id: ObservationId
    first: int
    past: int
    exterior_end: int
    rim: int
    trace_positions: tuple[int, ...]
    trace_intervals: tuple[FiniteInterval, ...]
    kernels: tuple[int, int, int]


@dataclass(frozen=True, slots=True)
class _OpaqueCorePlan:
    source_shape: tuple[int, int]
    core_interval: tuple[int, int]
    original_trace_positions: tuple[int, ...]
    short_kernel: int
    exterior_kernels: tuple[int, int, int]


def _oriented_interval(value, width, reverse):
    return (FiniteInterval(width - 1 - value.maximum, width - 1 - value.minimum)
            if reverse else value)


def _terminal_collar_plan(plan, walls, limits, query, polarity, work):
    width = plan.source_trace_length
    scale = query.boundary_axis_scale_px_per_mm.maximum
    local, broad = SPEC.local_window_px(scale), SPEC.broad_material_window_px(scale)
    gap = SPEC.transition_gap_px(scale)
    possible = []
    for reverse, wall, start in ((False, walls[0], limits[0]), (True, walls[-1], width - limits[1])):
        extent = _oriented_interval(wall.support, width, reverse)
        rim = math.ceil(extent.minimum + .5)
        if 0 < rim - start <= 2 * broad:
            possible.append((reverse, start, rim))
    if not possible or polarity is None or polarity.source is None:
        return None
    native = polarity.coherent_role_projection
    if native is None:
        native = polarity.baseline_observations
    original = tuple(batch for batch in polarity.source.measurements if batch.coverage.complete)
    visits = 4096 + 128 * len(native) + 32 * sum(len(batch.transitions) for batch in original)
    if not work.reserve(NativeCompartmentStage.STOCK_OPTICAL_COLLAR_PLAN, visits, visits):
        return None
    raw = {point.transition_id: point for batch in original for point in batch.transitions}
    traces = query.trace_positions_px
    candidates = []
    for reverse, start, rim in possible:
        expected_role = BoundaryRole.START if reverse else BoundaryRole.END
        expected_polarity = 1 if reverse else -1
        first, past = max(0, start - 2 * broad), min(width, rim + 2 * broad)
        for edge in native:
            if (edge.measurement_basis != BoundaryEdgeMeasurementBasis.DIRECT_TRACE
                    or edge.qualified_anchor_roles != (expected_role,) or edge.polarity != expected_polarity
                    or edge.trace_coordinates_px != traces or edge.physical_line_region is None):
                continue
            position = _oriented_interval(edge.effective_full_position_interval_px, width, reverse)
            if not start - broad <= position.minimum < position.maximum < rim:
                continue
            face = _original_face(edge, raw)
            if face is not None:
                intervals = tuple(_oriented_interval(ray.position_px, width, reverse) for ray in face.rays)
                candidates.append(_TerminalCollarPlan(reverse, edge.observation_id, first, past, start, rim,
                                                      traces, intervals, (local, broad, gap)))
    return candidates[0] if len(candidates) == 1 else None


def _reserve_collar_read(collar, rail, work):
    sites = (collar.past - collar.first) * rail.source_normal_length
    rail_sites = rail.cell_count * sum(rail.row_counts)
    retained = 4096 + 12 * sites
    return work.reserve(NativeCompartmentStage.STOCK_OPTICAL_COLLAR_READ,
        512 * sites + 64 * rail_sites, 48 * sites + 32 * rail_sites + retained, retain=retained)


def _opaque_terminal_contact(rgb, opaque, collar):
    local, broad, gap = collar.kernels
    signed = np.zeros(opaque.shape, dtype=bool)
    occupied = np.flatnonzero(opaque.any(axis=0))
    for trace in range(int(occupied[0]), int(occupied[-1]) + 1):
        profile = rgb[:, trace]
        depths = outward_stock_contacts(profile[::-1], local, broad, gap)
        signed[len(profile) - depths, trace] = True
    touching = maximum_filter1d(signed, size=2 * gap + 1, axis=0, mode="constant")
    roots, _ = label(touching, structure=np.ones((3, 3), dtype=bool))
    absolute = collar.first + np.arange(len(rgb)) - .5
    roots_on_original_rays = []
    for trace, interval in zip(collar.trace_positions, collar.trace_intervals, strict=True):
        match = (absolute >= interval.minimum) & (absolute <= interval.maximum) & signed[:, trace]
        roots_on_original_rays.append(set(roots[match, trace]) - {0})
    common = set.intersection(*roots_on_original_rays)
    if len(common) != 1:
        return None
    contour = signed & (roots == common.pop())
    measured = collar.trace_positions
    if not contour[:, measured[0]:measured[-1] + 1].any(axis=0).all():
        return None
    return contour


def _terminal_scene_contacts(collar, rail, witnesses, opaque, contour):
    for box, _, _ in witnesses:
        first, past = ((rail.source_trace_length - box.bottom, rail.source_trace_length - box.top)
                       if collar.increasing_side else (box.top, box.bottom))
        if first >= collar.rim:
            continue
        if (not collar.first <= first < past <= collar.rim
                or not collar.trace_positions[0] <= box.left < box.right <= collar.trace_positions[-1] + 1):
            return False
        piece = np.s_[first - collar.first:past - collar.first, box.left:box.right]
        if not (opaque[piece].any(axis=0) & contour[piece].any(axis=0)).all():
            return False
    return True


def _confirm_terminal_collar(collar, rail, walls, masks, contacts, witnesses, rgb):
    normal, transverse = rail.source_trace_length, rail.source_normal_length
    seed = _OpaqueCorePlan((normal, transverse), (collar.first, collar.rim),
                           collar.trace_positions, collar.kernels[2], rail.kernels)
    stop = collar.rim - collar.first
    opaque = _complete_stock_core(seed, np.all(rgb[:stop] <= NATIVE_CODE, axis=2))
    if opaque is None:
        return False
    witness = _both_rails_reach_exterior(seed, rgb[:stop], opaque)
    if witness is None or not witness[2]:
        return False
    interval, _, sides = witness
    interval = _oriented_interval(interval, normal, collar.increasing_side)
    anchors = tuple((wall.support, wall.sides) for wall in walls[1:])
    connected = connected_rail_ranges(rail, masks, additional_anchors=(*anchors, (interval, sides)))
    if connected is None or contacts != (connected[0][0] * rail.cell_stride, (connected[0][1] + 1) * rail.cell_stride):
        return False
    full_opaque = np.pad(opaque, ((0, len(rgb) - stop), (0, 0)))
    contour = _opaque_terminal_contact(rgb, full_opaque, collar)
    return contour is not None and _terminal_scene_contacts(collar, rail, witnesses, full_opaque, contour)


def measure_optical_terminal_collar(source, rail, walls, masks, contacts, limits, witnesses, query, polarity, work):
    collar = _terminal_collar_plan(rail, walls, limits, query, polarity, work)
    if collar is None or not _reserve_collar_read(collar, rail, work):
        return None
    oriented = source[::-1] if collar.increasing_side else source
    rgb = oriented[collar.first:collar.past]
    if not _confirm_terminal_collar(collar, rail, walls, masks, contacts, witnesses, rgb):
        return None
    extent = _oriented_interval(FiniteInterval(collar.exterior_end - .5, collar.rim - .5),
                                rail.source_trace_length, collar.increasing_side)
    return OpticalTerminalCollarRead(collar.increasing_side, collar.source_edge_id, extent,
                                     np.asarray(rgb, dtype="<u2").tobytes().hex())


def replay_optical_terminal_collar(read, rail, walls, masks, contacts, limits, witnesses, query, polarity, work):
    collar = _terminal_collar_plan(rail, walls, limits, query, polarity, work)
    if (collar is None or (read.increasing_side, read.source_edge_id) != (collar.increasing_side, collar.source_edge_id)
            or not _reserve_collar_read(collar, rail, work)):
        return False
    extent = _oriented_interval(FiniteInterval(collar.exterior_end - .5, collar.rim - .5),
                                rail.source_trace_length, collar.increasing_side)
    if read.protected_extent_px != extent:
        return False
    encoded = read.original_rgb_hex
    shape = (collar.past - collar.first, rail.source_normal_length, 3)
    if len(encoded) != 4 * math.prod(shape) or encoded.strip("0123456789abcdef"):
        return False
    rgb = np.frombuffer(bytes.fromhex(encoded), dtype="<u2").reshape(shape).astype(np.uint16, copy=False)
    return _confirm_terminal_collar(collar, rail, walls, masks, contacts, witnesses, rgb)
