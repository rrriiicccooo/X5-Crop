"""Verify that a measured film face leads to the actual TIFF exterior."""

from dataclasses import dataclass
import math

import numpy as np

from ...domain import FiniteInterval
from .model import PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC
from .native_compartment_work import NativeCompartmentStage
from .template_photo_support import native_sequence_projection


@dataclass(frozen=True, slots=True)
class TerminalExteriorRead:
    original_rgb_hex: str
    measured_front: tuple[tuple[int, int, int], float] | None


def terminal_exterior_read_interval(plan, scale):
    """Read the original outer face and all pixels on its exterior side."""
    low, high = plan.outer_read_interval
    normal, _ = plan.source_shape
    padding = SPEC.broad_material_window_px(scale) + SPEC.transition_gap_px(scale)
    positions = tuple(ray.position_px for ray in plan.outer_face.rays)
    if not positions:
        return None
    # The registered outer rays must cover their padded transition. The
    # independently registered stock-to-photo component can extend farther
    # inward. Read both in full so the component mask can be verified.
    box = plan.source_box
    if not 0 <= box.top < box.bottom <= normal:
        return None
    if plan.increasing and high == normal:
        first = math.floor(min(interval.minimum for interval in positions)) - padding
        return (min(box.top, first), high) if low <= first < high else None
    if not plan.increasing and low == 0:
        past = math.ceil(max(interval.maximum for interval in positions)) + padding
        return (low, max(box.bottom, past)) if low < past <= high else None
    return None


def terminal_exterior_extent(plan, outer_edge, original, interval, scale):
    """Bind the full-width scanner field to the observed outer stock face."""
    first, past = interval
    _, width = plan.source_shape
    if (original.shape != (past - first, width, 3) or original.dtype != np.uint16
            or outer_edge.observation_id != plan.outer_face.observation_id
            or outer_edge.physical_line_region is None or outer_edge.full_direction_interval_degrees is None):
        return None
    oriented = original if plan.increasing else original[::-1]
    palette = oriented[-1, 0]
    if not np.all(oriented[-1] == palette):
        return None
    lengths = np.empty(width, dtype=np.intp)
    for lo in range(0, width, 64):
        hi = min(lo + 64, width)
        background = np.all(oriented[:, lo:hi] == palette, axis=2)
        lengths[lo:hi] = np.where(background.all(axis=0), len(background), np.argmax(~background[::-1], axis=0))
    least = int(lengths.min())
    if least < SPEC.broad_material_window_px(scale):
        return None
    def front(length):
        return (past - length if plan.increasing else first + length) - .5

    for ray in plan.outer_face.rays:
        length = int(lengths[ray.trace_px])
        if length == past - first or not ray.position_px.contains(front(length)):
            return None
    projected = native_sequence_projection(outer_edge.effective_full_position_interval_px,
        outer_edge.full_direction_interval_degrees, outer_edge.reference_trace_px,
        outer_edge.physical_line_region, FiniteInterval(-.5, width - .5))
    boundary = float(front(least))
    if not projected.contains(boundary):
        return None
    return tuple(map(int, palette)), boundary


def terminal_exterior_preflight(plan, profiles, scale, budget):
    """Schedule a full-width read only after the saved original rays agree."""
    interval = terminal_exterior_read_interval(plan, scale)
    if interval is None:
        return None
    first, past = interval
    sites = (past - first) * plan.source_shape[1]
    retained = 4096 + 12 * sites
    visits = 32 * sites
    temporary = retained + 24 * sites
    if visits > budget.remaining_visits or temporary > budget.remaining_bytes:
        return None
    original_first, original_past = plan.outer_read_interval
    rgb = profiles if plan.increasing else profiles[:, ::-1]
    exact = np.all(rgb == rgb[0, -1], axis=2)
    if not exact[:, -1].all():
        return None
    lengths = np.argmax(~exact[:, ::-1], axis=1)
    if not np.all(lengths >= SPEC.broad_material_window_px(scale)):
        return None
    front = (original_past - lengths if plan.increasing else original_first + lengths) - .5
    if any(not ray.position_px.contains(position) for ray, position in zip(plan.outer_face.rays, front, strict=True)):
        return None
    return interval, visits, temporary, retained


def complete_terminal_exterior_read(plan, outer_edge, source, profiles, scale, budget):
    probe = terminal_exterior_preflight(plan, profiles, scale, budget)
    if probe is None:
        return None
    interval, visits, temporary, retained = probe
    if not budget.reserve(NativeCompartmentStage.TERMINAL_FULL_EXTERIOR, visits, temporary, retain=retained):
        return None
    original = source[slice(*interval)]
    measured = terminal_exterior_extent(plan, outer_edge, original, interval, scale)
    return TerminalExteriorRead(np.asarray(original, dtype="<u2").tobytes().hex(), measured)
