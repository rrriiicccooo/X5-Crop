"""A wide stock run can separate a leading witness without being an inter-photo gap."""

from dataclasses import dataclass
import math

import numpy as np
from scipy.ndimage import label

from ...domain import FiniteInterval, ObservationId
from .model import PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC
from .native_clipped_optical_ordinals import _read_rgb, _rgb_bytes
from .native_compartment_work import NativeCompartmentStage as Stage
from .native_contact_separator import (
    _observe_stock_color, reserve_spectral_contact_core, spectral_contact_core_preflight,
)
from .native_optical_compartments import OpticalStockCorePlan, optical_stock_wall
from .native_projected_ends import _separate


@dataclass(frozen=True, slots=True)
class ProjectedHeadRead:
    run: tuple[int, int]
    core: tuple[int, int]
    original_rgb_hex: str
    outside: tuple[int, ...]
    orders: tuple[tuple[ObservationId, ...], ...]
    contact: FiniteInterval | None = None

    def __post_init__(self):
        if (not 0 <= self.run[0] < self.core[0] < self.core[1] == self.run[1]
                or not self.original_rgb_hex or not self.outside or min(self.outside) < 0
                or self.outside != tuple(sorted(set(self.outside)))
                or len(self.orders) != 2 or len(self.orders[0]) < 3
                or len(self.orders[0]) != len(self.orders[1])
                or len(set(self.orders[0]+self.orders[1])) != 2*len(self.orders[0])
                or self.contact is not None and not (
                    self.core[0]-.5 <= self.contact.minimum < self.contact.maximum <= self.core[1]-.5)):
            raise ValueError("a leading stock read needs an intact run and two separate full orders")

    @property
    def cut_indices(self):
        return () if self.contact is None else self.outside


def _head_orders(texture, width, normal, guard, outside):
    from .native_terminal_strip_texture import projected_scene_chain

    primary, supplementary = texture.projected_ends.chains
    count = len(primary)
    angle = math.radians(SPEC.maximum_measurable_line_angle_degrees)
    reach = width.maximum/math.cos(angle)+2*guard

    def separate(ray):
        a = ray.cell
        return all(a.top-b.bottom > reach+math.tan(angle)*max(
            abs(a.left-b.right), abs(a.right-b.left))+1e-7 for b in outside)

    if not separate(primary[0]) or projected_scene_chain(primary, count, width, normal, guard) != primary:
        return ()
    # Do not replace the earlier end measurements. Build a second order
    # from complete original patches satisfying this additional distance.
    options = tuple(r for r in (*texture.confirmed, supplementary[0], supplementary[-1])
                    if r.trace != primary[r.ordinal-1].trace and (r.ordinal != 1 or (
                        r.region != primary[0].region and separate(r)))
                    and all(r.scene_parent_id != p.scene_parent_id and _separate(r.cell, p.cell) for p in primary))
    second = projected_scene_chain(options, count, width, normal, guard)
    if not second:
        return ()
    return tuple(tuple(r.scene_parent_id for r in row) for row in (primary, second))


def _through_stock(wall, gap, traces):
    # Only untouched stock may carry the crossing, never a filled rail.
    lo, hi = wall.original_stock_columns
    material = wall.material[:, lo:hi]
    if hi-lo < gap or len(material) < gap or not traces or min(traces) < lo or max(traces) >= hi:
        return False
    solid = np.lib.stride_tricks.sliding_window_view(material, gap, axis=0).all(axis=-1)
    labels, _ = label(solid)
    return len((set(labels[:, 0]) & set(labels[:, -1]))-{0}) == 1


def measure_projected_head(source, shape, query, template, walls, runs, maximum_gap, roles, texture,
                           kernels, hull, stock_limits, verify_stock_mask, work, replay):
    parts = roles.compartments
    count = template.count
    local, broad, gap = kernels
    if (template.direction != 1 or len(parts) != count or count < 3 or len(walls)+1 != count
            or not texture.projected_ends.chains or gap != SPEC.transition_gap_px(query.boundary_axis_scale_px_per_mm.maximum)
            or any(not p.witness_indices for p in parts)):
        return None, None
    witnesses = roles.original_witnesses
    total = len(witnesses)+len(texture.confirmed)+len(runs)+count
    if not work.reserve(Stage.STOCK_OPTICAL_RIM_PLAN, 16384+512*total*(1+count+len(witnesses)),
                        65536+4096*total, retain=8192+1024*total):
        return None, None
    if sorted(i for part in parts for i in part.witness_indices) != list(range(len(witnesses))):
        return None, None
    # Use a single pre-existing wide run on the leading side. No search
    # around a fitted edge, and no change to the divider count.
    wide = tuple((a, b) for a, b in runs if b-a > maximum_gap and a < walls[0].first)
    if len(wide) != 1:
        return None, None
    a, b = wide[0]
    first = b-broad-2*gap
    if (not 0 <= a < first or b-a >= template.frame_width_px.minimum
            or walls[0].first-b < template.frame_width_px.minimum
            or any(r.cell.top < b for r in texture.confirmed)
            or any(row[0].cell.top < b for row in texture.projected_ends.chains)):
        return None, None
    outer = tuple(sorted(i for i in parts[0].witness_indices if witnesses[i][0].bottom <= a))
    if (not outer or len(outer) == len(parts[0].witness_indices)
            or any(box.top < b for i, (box, _) in enumerate(witnesses) if i not in outer)):
        return None, None
    orders = _head_orders(texture, template.frame_width_px, shape[1], local//2,
                          tuple(witnesses[i][0] for i in outer))
    if not orders:
        return None, None
    plan = OpticalStockCorePlan(shape, (first, b), query.trace_positions_px, gap, kernels)
    if not spectral_contact_core_preflight(plan, hull, work):
        return None, None
    held = reserve_spectral_contact_core(plan, work)
    if held is None:
        return None, None
    if source is None and replay is None:
        raise ValueError("missing raw leading stock")
    rgb = _read_rgb(replay.original_rgb_hex, (b-first, shape[1])) if source is None else source[first:b]
    encoded = _rgb_bytes(rgb)
    read = ProjectedHeadRead((a, b), (first, b), encoded, outer, orders)
    mask, _ = _observe_stock_color(rgb, hull, work, held, stock_limits=stock_limits)
    if mask is None:
        return read, None
    if stock_limits is not None and verify_stock_mask is not None:
        verify_stock_mask(rgb, hull, mask)
    wall = optical_stock_wall(plan, rgb, mask, work, include_exact_rails=True, retain_connected_contacts=True,
                              require_complete_ray_windows=True)
    sites = mask.size
    if (wall is None or not work.reserve(Stage.STOCK_OPTICAL_BRIDGE, (128+gap)*sites, 65536+96*sites)
            or not _through_stock(wall, gap, query.trace_positions_px)):
        return read, None
    return read, wall
