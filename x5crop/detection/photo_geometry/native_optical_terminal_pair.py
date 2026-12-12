"""Measure original terminal material without assigning an aperture role to the scanner edge."""

from dataclasses import dataclass
import math
from types import SimpleNamespace

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view

from ...domain import FiniteInterval, ObservationId
from .model import BoundaryRole, NATIVE_CODE, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC, independent_spatial_support_count
from .native_compartment_work import NativeCompartmentStage
from .native_contact_separator import (
    _complete_stock_core, _observe_stock_color, reserve_spectral_contact_core, spectral_contact_core_preflight,
)
from .native_contact_separator_model import NativeOpticalRailSide
from .native_film_material import NativeFilmMaterialReference, _distance
from .native_material_direct_rails import GuardedRasterColorRead
from .native_optical_compartments import OpticalStockCorePlan, optical_compartment_kernels, optical_stock_wall
from .native_separator_face_extension import _original_face
from .native_signed_terminal_contour import observe_terminal_contour
from .native_source_material_reference import _source_material_reference_plans
from .observation_types import BoundaryEdgeMeasurementBasis, SeparatorMaterialPolarity


@dataclass(frozen=True, slots=True)
class OpticalPairedTerminalPlan:
    band_id: ObservationId
    exterior_edge_id: ObservationId
    interior_edge_id: ObservationId
    increasing_side: bool
    source_shape: tuple[int, int]
    source_read_interval: tuple[int, int]
    stock_interval: tuple[int, int]
    axis_kernels: tuple[int, int, int]
    rail_kernels: tuple[int, int, int]


@dataclass(frozen=True, slots=True)
class OpticalPairedTerminalRead:
    plan: OpticalPairedTerminalPlan
    reference: NativeFilmMaterialReference
    original_rgb_hex: str
    original_stock_color: GuardedRasterColorRead
    stock_support: FiniteInterval
    optic_rails: tuple[NativeOpticalRailSide, NativeOpticalRailSide]
    exterior_front_px: FiniteInterval
    exterior_trace_cuts: tuple[tuple[int, tuple[int, ...]], ...]
    interior_front_px: tuple[tuple[int, FiniteInterval], ...]

    @property
    def side_increasing(self):
        return self.plan.increasing_side


def paired_optical_terminal_plans(source_id, shape, query, edges, bands, raw, maximum_gap):
    normal, transverse = shape
    long_scale = query.boundary_axis_scale_px_per_mm.maximum
    local = SPEC.local_window_px(long_scale)
    broad = SPEC.broad_material_window_px(long_scale)
    gap = SPEC.transition_gap_px(long_scale)
    axis_kernels = local, broad, gap
    rail_kernels = optical_compartment_kernels(query)
    paired = tuple(band for band in bands if band.material_polarity == SeparatorMaterialPolarity.DARK)
    original = _source_material_reference_plans(SimpleNamespace(source_id=source_id), query,
        paired, tuple(edges.values()), maximum_gap, shape)
    by_band = {band.observation_id: band for band in paired}
    result = []
    for source_plan, _ in original:
        band = by_band[source_plan.separator_band_id]
        increasing = source_plan.increasing_side
        exterior = edges[source_plan.outer_edge_id]
        interior = edges[band.left_edge_observation_id if increasing else band.right_edge_observation_id]
        base = BoundaryEdgeMeasurementBasis.DIRECT_TRACE
        if (interior.polarity, exterior.polarity) != ((-1, 1) if increasing else (1, -1)):
            continue
        if (interior.measurement_basis != base or interior.physical_line_region is None
                or exterior.physical_line_region is None
                or interior.qualified_anchor_roles != (BoundaryRole.END if increasing else BoundaryRole.START,)
                or exterior.trace_coordinates_px != query.trace_positions_px
                or independent_spatial_support_count(query.trace_positions_px, interior.trace_coordinates_px) != 3
                or any(_original_face(edge, raw) is None for edge in (interior, exterior))):
            continue
        positions = tuple(edge.physical_line_region.project(trace) for edge in (interior, exterior)
                          for trace in (-.5, transverse - .5))
        stock_first = math.floor(min(value.minimum for value in positions))
        stock_past = math.ceil(max(value.maximum for value in positions)) + 1
        first, past = source_plan.normal_interval
        padding = 2 * (broad + gap)
        if increasing:
            first = min(first, stock_first - padding)
        else:
            past = max(past, stock_past + padding)
        if (not 0 <= first < stock_first < stock_past < past <= normal
                or (past - first) > (source_plan.normal_interval[1] - source_plan.normal_interval[0]) + 2 * padding):
            continue
        result.append(OpticalPairedTerminalPlan(band.observation_id, exterior.observation_id,
            interior.observation_id, increasing, shape, (first, past), (stock_first, stock_past),
            axis_kernels, rail_kernels))
    return tuple(result)


def _outward_limits_and_stock_attachment(plan, query, exterior_face, rgb, stock):
    first, _ = plan.source_read_interval
    started, _ = plan.stock_interval
    contour = observe_terminal_contour(rgb, first, increasing=plan.increasing_side,
        original_rays=exterior_face.rays, kernels=plan.axis_kernels)
    if contour is None:
        return None
    _, native = contour
    trace_cuts = []
    for trace in query.trace_positions_px:
        pixels = np.flatnonzero(stock[:, trace])
        contact = started + (pixels[-1] + 1 if plan.increasing_side else pixels[0])
        cuts = first + np.flatnonzero(native[:, trace])
        if not np.any(np.abs(cuts - contact) <= plan.axis_kernels[2]):
            return None
        trace_cuts.append((trace, tuple(map(int, cuts))))
    observed = np.flatnonzero(native.any(axis=1))
    interval = FiniteInterval(first + int(observed[0]) - .5, first + int(observed[-1]) - .5)
    return interval, tuple(trace_cuts)


def paired_inner_contact_positions(plan, edge, rgb, planes, trace, native_guard=None):
    first, past = plan.source_read_interval
    local, broad, gap = plan.axis_kernels
    transverse_gap = plan.rail_kernels[2]
    native = edge.physical_line_region.project(trace)
    if native_guard is not None:
        native = FiniteInterval(min(native.minimum, native_guard.minimum), max(native.maximum, native_guard.maximum))
    low = max(first + broad + gap, math.floor(native.minimum) - local)
    high = min(past - broad - gap, math.ceil(native.maximum) + local)
    cuts = np.arange(low, high + 1) - first
    if not cuts.size or not transverse_gap <= trace < rgb.shape[1] - transverse_gap:
        return np.empty(0)
    profiles = np.median(rgb[:, trace - transverse_gap:trace + transverse_gap + 1], axis=1)
    direction = -1 if plan.increasing_side else 1
    positive = np.ones(len(cuts), dtype=bool)
    for width in (local, broad):
        windows = sliding_window_view(profiles, width, axis=0)
        left, right = cuts[0] - gap - width, cuts[0] + gap
        before = np.median(windows[left:left + cuts.size], axis=-1)
        after = np.median(windows[right:right + cuts.size], axis=-1)
        inward, outside = (after, before) if plan.increasing_side else (before, after)
        positive &= (_distance(inward, planes) == 0) & (_distance(outside, planes) > NATIVE_CODE)
        positive &= np.all(direction * (after - before) > NATIVE_CODE, axis=1)
    return first + cuts[positive] - .5


def _observe_inner_terminal_face(plan, query, edge, face, rgb, planes):
    registered = {ray.trace_px:ray.position_px for ray in face.rays}
    observed = []
    for trace in query.trace_positions_px:
        known = registered.get(trace)
        supported = paired_inner_contact_positions(plan, edge, rgb, planes, trace, native_guard=known)
        if not supported.size:
            return ()
        if known is not None and not np.any((supported >= known.minimum) & (supported <= known.maximum)):
            return ()
        observed.append((trace, FiniteInterval(float(supported[0]), float(supported[-1]))))
    return tuple(observed)


def paired_optical_terminal_geometry(original, plan, query, edges, raw, reference, work):
    first, past = plan.source_read_interval
    sites = (past - first) * plan.source_shape[1]
    retained = 4096 + 12 * sites
    if not work.reserve(NativeCompartmentStage.STOCK_OPTICAL_TERMINALS,
                        416 * sites, 64 * sites + retained, retain=retained):
        return None
    lo, hi = plan.stock_interval
    core = original[lo-first:hi-first]
    seed = OpticalStockCorePlan(plan.source_shape, plan.stock_interval, query.trace_positions_px,
                                plan.axis_kernels[2], plan.rail_kernels)
    planes = np.asarray(reference.planes)
    if not spectral_contact_core_preflight(seed, planes, work):
        return None
    held = reserve_spectral_contact_core(seed, work)
    classified, saved = _observe_stock_color(core, planes, work, held)
    if classified is None:
        return None
    stock = _complete_stock_core(seed, classified)
    if stock is None:
        return None
    wall = optical_stock_wall(seed, core, classified, work)
    if wall is None:
        return None
    face = _original_face(edges[plan.exterior_edge_id], raw)
    if face is None:
        return None
    exterior = _outward_limits_and_stock_attachment(plan, query, face, original, stock)
    if exterior is None:
        return None
    inner = edges[plan.interior_edge_id]
    inner_face = _original_face(inner, raw)
    if inner_face is None:
        return None
    interior = _observe_inner_terminal_face(plan, query, inner, inner_face, original, planes)
    if not interior:
        return None
    return OpticalPairedTerminalRead(plan, reference, np.asarray(original, dtype="<u2").tobytes().hex(),
                                      saved, wall.support, wall.sides, *exterior, interior)


def paired_optical_terminal_limit(rgb, terminal, calibration):
    """Read the same end's source pixels and keep all uncertain terminal pixels."""
    increasing = terminal.plan.increasing_side
    first, past = terminal.plan.source_read_interval
    lower = tuple(min(values) for values in zip(*(rail.outward_rgb_minimum for rail in calibration.optic_rails),
                                                strict=True))
    upper = tuple(min(65535, max(values) + NATIVE_CODE)
                  for values in zip(*(rail.outward_rgb_maximum for rail in calibration.optic_rails), strict=True))
    oriented = rgb[::-1] if increasing else rgb
    exterior = np.all((oriented >= lower) & (oriented <= upper), axis=2)
    if not exterior[0].all():
        return None
    runs = np.where(exterior.all(axis=0), len(exterior), np.argmin(exterior, axis=0))
    positions = past - runs if increasing else first + runs
    if any(positions[trace] not in registered for trace, registered in terminal.exterior_trace_cuts):
        return None
    gap = terminal.plan.axis_kernels[2]
    if increasing:
        return min(past - .5, max(float(positions.max()) - .5, terminal.exterior_front_px.maximum + gap))
    return max(first - .5, min(float(positions.min()) - .5, terminal.exterior_front_px.minimum - gap))
