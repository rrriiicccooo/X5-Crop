"""Recheck the unmeasured shoulders of a registered stock wall in source pixels."""

from dataclasses import dataclass
import math

import numpy as np

from ...domain import FiniteInterval, ObservationId
from .model import SPATIAL_SUPPORT_REGION_COUNT, independent_spatial_support_count
from .native_compartment_work import NativeCompartmentStage as Stage
from .native_contact_separator import _complete_stock_core
from .native_material_compartments import observe_material_partition
from .native_optical_compartments import OpticalStockCorePlan
from .native_raster_divider_contact import RasterDividerWall, measure_raster_divider
from .template_photo_support import native_sequence_projection


@dataclass(frozen=True, slots=True)
class RegisteredStockPair:
    # Zero-based wall index in physical scan order, regardless of output direction.
    index: int
    band_id: ObservationId
    edge_ids: tuple[ObservationId, ObservationId]
    core: tuple[int, int]
    interval: tuple[int, int]
    material_hex: str


@dataclass(frozen=True, slots=True)
class RasterStockExtension:
    index: int
    original_rgb_hex: tuple[str, str]
    separation: FiniteInterval | None


def _clearance(edge, raw, traces, width):
    if (edge.physical_line_region is None or edge.full_direction_interval_degrees is None
            or independent_spatial_support_count(traces, edge.trace_coordinates_px) != SPATIAL_SUPPORT_REGION_COUNT):
        return None
    points = tuple(raw[key] for key in edge.transition_ids)
    if (tuple(p.trace_coordinate_px for p in points) != edge.trace_coordinates_px
            or any(p.polarity != edge.polarity for p in points)):
        return None
    projection = native_sequence_projection(edge.effective_full_position_interval_px,
        edge.full_direction_interval_degrees, edge.reference_trace_px, edge.physical_line_region,
        FiniteInterval(-.5, width - .5))
    return FiniteInterval(min(projection.minimum, *(p.physical_position_interval_px.minimum for p in points)),
                          max(projection.maximum, *(p.physical_position_interval_px.maximum for p in points)))


def _extension_interval(pair, raw, traces, width, core, span, kernels):
    _, band, left, right, _ = pair
    if (band.material_support_region_count != SPATIAL_SUPPORT_REGION_COUNT
            or not set(left.transition_ids).isdisjoint(right.transition_ids)):
        return None
    a, b = (_clearance(edge, raw, traces, width) for edge in (left, right))
    if a is None or b is None:
        return None
    # No rounding inward across an uncertainty endpoint. Leave the outer
    # transition kernel of the measured stripe untouched on both sides.
    local, _, gap = kernels
    first, past = core
    low = max(first - local, span[0] + gap, math.ceil(a.maximum + .5))
    high = min(past + local, span[1] - gap, math.floor(b.minimum + .5))
    return (low, high) if low <= first - gap and high >= past + gap else None


def _wing(plan, rgb, planes, wall, side, work):
    from .native_terminal_stock_faces import _dense_terminal_stock_color

    stock = _complete_stock_core(plan, _dense_terminal_stock_color(rgb, planes))
    if stock is None:
        return None
    # Join real stock to the existing four-connected wall on every original
    # ray. A filled-in scanner contact cannot supply the new stock sample.
    join = -1 if side == 0 else 0
    if not all(stock[join, t] and wall.material[-side, t] for t in plan.original_trace_positions):
        return None
    measured = measure_raster_divider(plan, rgb, stock, work)
    if measured is None:
        return None
    actual, prior = measured.contact, wall.contact
    if (actual.clipped or actual.narrow_exterior
            or actual.opposite_exterior_rgb != prior.opposite_exterior_rgb
            or actual.raster_increasing != prior.raster_increasing
            or bool(actual.second_exterior_depths) != bool(prior.second_exterior_depths)):
        return None
    return measured.material


def _separation(shape, traces, index, first, masks, roles, work):
    # Reuse the normal eight-connected foreground test. All unseen rows are
    # open. Every original scene must still belong to its own photo.
    before, after = roles.compartments[index:index + 2]
    ids = before.witness_indices + after.witness_indices
    witness = tuple(roles.original_witnesses[i] for i in ids)
    partition = observe_material_partition(shape, ((first, np.concatenate(masks)),), traces,
        witness, trace_guard_px=1, expected_photo_count=2, work_budget=work, record_unassigned=False)
    if partition is None:
        return None
    left, right = partition.compartments
    n = len(before.witness_indices)
    if (left.witness_indices != tuple(range(n)) or right.witness_indices != tuple(range(n, len(ids)))):
        return None
    a, b = left.source_normal_extent_px.maximum, right.source_normal_extent_px.minimum
    if not a <= before.source_normal_extent_px.maximum < after.source_normal_extent_px.minimum <= b:
        return None
    return FiniteInterval(a, b)


def plan_stock_pairs(width, traces, pairs, walls, spans, raw, kernels, work):
    """Retain the already measured wall, without sampling any extra pixels."""
    plans = []
    for pair in pairs:
        index, band, left, right, _ = pair
        wall = walls[index]
        first, past = wall.first, wall.first + len(wall.material)
        size = len(traces) + sum(len(edge.transition_ids) + (0 if edge.physical_line_region is None
            else len(edge.physical_line_region.vertices)) for edge in (left, right))
        if not work.reserve(Stage.MATERIAL_FACE_PLAN, 4096 + 128 * size, 8192 + 256 * size):
            continue
        interval = _extension_interval(pair, raw, traces, width, (first, past), spans[index], kernels)
        if interval is None:
            continue
        sites = wall.material.size
        retained = 4096 + 2 * ((sites + 7) // 8)
        if not work.reserve(Stage.SCANNER_STOCK_WALLS, 4096 + 8 * sites,
                            retained + 2 * sites, retain=retained):
            continue
        packed = np.packbits(wall.material, bitorder='little').tobytes().hex()
        plans.append(RegisteredStockPair(index, band.observation_id, (left.observation_id, right.observation_id),
                                        (first, past), interval, packed))
    return tuple(plans)


def measure_raster_stock_extensions(source, shape, traces, pairs, contacts, kernels, planes,
                                     roles, work, *, replay=None):
    """Read only after both scanner ends have qualified the complete photo roster."""
    from .native_clipped_optical_ordinals import _read_rgb, _rgb_bytes

    measured = []
    width = shape[1]
    for pair in pairs:
        index = pair.index
        first, past = pair.core
        low, high = pair.interval
        sites = (high - low - (past - first)) * width
        total = (high - low) * width
        retained = 8192 + 12 * sites
        temporary = retained + 64 * total + 32 * len(planes) * (high - low) * min(32, width)
        visits = 8192 + (192 + 16 * len(planes)) * sites + 8 * (total - sites)
        if visits > work.remaining_visits or temporary > work.remaining_bytes:
            continue
        if not work.reserve(Stage.SCANNER_STOCK_WALLS, visits, temporary, retain=retained):
            continue
        bits = np.frombuffer(bytes.fromhex(pair.material_hex), dtype=np.uint8)
        mask = np.unpackbits(bits, count=total - sites, bitorder='little').reshape(past - first, width)
        wall = RasterDividerWall(first, mask.view(bool), contacts[index])
        encoded, masks = [], []
        for side, span in enumerate(((low, first), (past, high))):
            if replay is None:
                rgb = source[slice(*span)]
                saved = _rgb_bytes(rgb)
            else:
                if len(measured) >= len(replay):
                    raise ValueError("missing registered stock extension")
                saved = replay[len(measured)].original_rgb_hex[side]
                rgb = _read_rgb(saved, (span[1] - span[0], width))
            plan = OpticalStockCorePlan(shape, span, traces, kernels[2], kernels)
            masks.append(_wing(plan, rgb, planes, wall, side, work))
            encoded.append(saved)
            del rgb
        separation = None
        if all(mask is not None for mask in masks):
            separation = _separation(shape, traces, index, low, (masks[0], wall.material, masks[1]), roles, work)
        measured.append(RasterStockExtension(index, tuple(encoded), separation))
        del masks, bits, mask, wall
    if replay is not None and tuple(measured) != replay:
        raise ValueError("stock extension changed its measured pair, original pixels or photo limits")
    return tuple(measured)


@dataclass(frozen=True, slots=True)
class StockSeparation:
    index: int
    edge_ids: tuple[ObservationId, ObservationId]
    interval: FiniteInterval


def balanced_stock_limits(protected, original, fit, separations, minimum_width):
    """Keep old guards, and take only measured excess on the wider side."""
    n = len(protected)
    room = [[0, 0] for _ in protected]
    bindings = fit.role_bindings[::fit.template.direction]
    for item in separations:
        i = item.index
        if not 0 <= i < n - 1:
            raise ValueError("stock separation escaped its original sequence")
        pair = bindings[2*i+1:2*i+3]
        if any(edge is None for edge in pair) or tuple(edge.observation_id for edge in pair) != item.edge_ids:
            continue
        left, right = protected[i], protected[i+1]
        a, b = item.interval.minimum, item.interval.maximum
        room[i][1] = max(0, left.maximum - max(a, original[i].maximum))
        room[i+1][0] = max(0, min(b, original[i+1].minimum) - right.minimum)

    result = []
    for visible, prior, (low, high) in zip(protected, original, room, strict=True):
        # Retain the original registration if the target already sets the width.
        surplus = max(0, math.floor(visible.width - minimum_width))
        low, high = math.floor(low), math.floor(high)
        both = min(low, high, surplus // 2)
        balance = 2 * (prior.center - visible.center)
        left = min(low - both, max(0, math.floor(balance)), surplus - 2 * both)
        right = min(high - both, max(0, math.floor(-balance)), surplus - 2 * both)
        result.append(FiniteInterval(visible.minimum + both + left, visible.maximum - both - right))
    return tuple(result)
