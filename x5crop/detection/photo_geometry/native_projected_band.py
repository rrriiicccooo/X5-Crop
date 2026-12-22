"""Measure a transverse visible band without claiming the leader or either photo end."""

from dataclasses import dataclass, replace
import math

import numpy as np

from ...domain import FiniteInterval
from ...formats import OUTPUT_PROTECTION_SPEC
from .model import NATIVE_CODE, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC
from .native_compartment_work import NativeCompartmentStage as Stage
from .native_profile_scan import ProfileBorder, _border
from .native_projected_head import ProjectedHeadRead
from .native_strip_scan import strip_background
from .native_tapered_scan import _spanning_contact


@dataclass(frozen=True, slots=True)
class ProjectedBandRead:
    borders: tuple[ProfileBorder, ...]
    columns: tuple[int, int] | None = None
    transverse: FiniteInterval | None = None
    head: ProjectedHeadRead | None = None

    def __post_init__(self):
        if (len(self.borders) not in (1, 2) or (self.columns is None) != (self.transverse is None)
                or self.columns is not None and (len(self.borders) != 2 or not 0 <= self.columns[0] < self.columns[1]
                    or not 0 < self.transverse.minimum < self.transverse.maximum)):
            raise ValueError("a transverse field needs both continuous original rail reads")
        if self.head is not None and self.head.contact is not None and (
                self.columns is None or not self.columns[0] <= self.head.core[0] < self.head.core[1] <= self.columns[1]):
            raise ValueError("a leading contact must lie entirely inside the original connected field")

    def covers(self, chains, height):
        if self.columns is None:
            return False
        first, past = self.columns
        factor = 1+2*OUTPUT_PROTECTION_SPEC.margin_ratio_per_side
        return (height.maximum <= self.transverse.width <= height.minimum*factor
                and len(chains) == 2 and all(chains)
                and all(first <= r.cell.top < r.cell.bottom <= past
                        and self.transverse.minimum <= r.cell.left-.5 < r.cell.right-.5 <= self.transverse.maximum
                        for row in chains for r in row))


def _wall_overlap(wall, body, offset, high, local):
    # Use only the original, unextended material within the registered
    # support. Pixels filled to the exterior by the divider are not film.
    first = math.ceil(wall.support.minimum+.5)
    past = math.floor(wall.support.maximum+.5)
    low, stop = wall.original_stock_columns
    inside = wall.material.shape[1]-stop if high else low
    if (not wall.first <= first < past <= wall.first+len(wall.material)
            or not 0 <= low <= stop-local <= wall.material.shape[1]-local
            or not offset <= inside <= offset+body.shape[1]-local):
        return None
    mask = wall.material[:, ::-1] if high else wall.material
    stock = mask[first-wall.first:past-wall.first, inside:inside+local]
    joined = stock & body[first:past, inside-offset:inside-offset+local]
    if 2*np.count_nonzero(joined) <= joined.size:
        return None
    return 2*np.count_nonzero(joined, axis=1) > local


def _linked(wall_rows, gap):
    if len(wall_rows) != 2 or not wall_rows[0] or len(wall_rows[0]) != len(wall_rows[1]):
        return False
    for a, b in zip(*wall_rows, strict=True):
        if a is None or b is None or len(a) != len(b) or len(a) < gap:
            return False
        # Both contacts must share the same consecutive original columns.
        positions = np.flatnonzero(np.diff(np.r_[False, a & b, False])).reshape(-1, 2)
        if not np.any(positions[:, 1]-positions[:, 0] >= gap):
            return False
    return True


def _band(profiles, normal, gap, height):
    begin = max(a for a, _, _ in profiles)
    past = min(b for _, b, _ in profiles)
    # Keep the first exit of each whole component, including parts
    # extending beyond the shared field. Never discard a fringe defect.
    top, bottom = (limit for _, _, limit in profiles)
    span = normal-top-bottom+2*gap
    factor = 1+2*OUTPUT_PROTECTION_SPEC.margin_ratio_per_side
    if (begin >= past or min(top, bottom) <= gap or not height.maximum <= span <= height.minimum*factor):
        return None
    return (begin, past), FiniteInterval(top-gap-.5, normal-bottom+gap-.5)


def measure_projected_band(source, shape, query, walls, chains, height, work, replay, *, head_reader=None, texture=None):
    if height is None or height.measured_height_px is None or len(chains) != 2 or not walls:
        return None
    length, normal = shape
    scale = query.trace_axis_scale_px_per_mm.maximum
    local, broad, gap = SPEC.local_window_px(scale), SPEC.broad_material_window_px(scale), SPEC.transition_gap_px(scale)
    floor, ceiling, prefixes = strip_background(walls)
    offsets = tuple(n-broad for n in prefixes)
    depths = tuple(max(w.sides[i].prefix_depth for w in walls)+3*broad for i in (0, 1))
    begin = min(r.cell.top for row in chains for r in row)
    past = max(r.cell.bottom for row in chains for r in row)
    if (min(offsets) <= gap or sum(depths) >= normal or max(depths) > SPEC.maximum_streaming_block_pixels
            or min(floor) <= NATIVE_CODE or not 0 <= begin < past <= length):
        return None
    areas = tuple(length*(d-o) for d, o in zip(depths, offsets, strict=True))
    prefix = length*sum(offsets)
    count = sum(len(w.material) for w in walls)
    if head_reader is not None:
        count += broad+2*gap
    keep = 32768+prefix+sum(areas)+1024*len(walls)
    visits = 16384+12*prefix+96*sum(areas)+512*length+128*(local+1)*count
    memory = keep+65536+64*SPEC.maximum_streaming_block_pixels+32*max(areas)+256*(length+count)
    if not work.reserve(Stage.STOCK_CONNECTED_PREFIX, visits, memory, retain=keep):
        return None
    head, barrier = (None, None) if head_reader is None else head_reader(
        texture, replay=None if replay is None else replay.head)
    borders, profiles, wall_rows, head_rows = [], [], [], []
    for i, (offset, depth) in enumerate(zip(offsets, depths, strict=True)):
        limit = min(sum(w.sides[i].outward_rgb_minimum) for w in walls)-3*NATIVE_CODE
        field = source[:, ::-1] if source is not None and i else source
        saved = None if replay is None or i >= len(replay.borders) else replay.borders[i]
        starts = np.empty((length, depth-offset), dtype=bool)
        border, first, _ = _border(field, length, offset, depth, floor, ceiling, gap, saved,
                                   starts=starts, signed_sum=limit)
        borders.append(border)
        # A column without a complete test cannot bridge a cut.
        starts[(first < offset) | (first+broad+gap > depth)] = False
        body = _spanning_contact(first, starts, offset, broad, gap, begin, past)
        if body is None:
            return ProjectedBandRead(tuple(borders), head=head)
        xs = np.flatnonzero(body.any(axis=1))
        profiles.append((int(xs[0]), int(xs[-1])+1, int(first[xs].min())))
        wall_rows.append(tuple(_wall_overlap(w, body, offset, i, local) for w in walls))
        if barrier is not None:
            head_rows.append((_wall_overlap(barrier, body, offset, i, local),))
        del body, starts
    interval = _band(profiles, normal, gap, height.measured_height_px)
    if interval is None or not _linked(wall_rows, gap):
        return ProjectedBandRead(tuple(borders), head=head)
    result = ProjectedBandRead(tuple(borders), *interval, head=head)
    if not result.covers(chains, height.measured_height_px):
        return ProjectedBandRead(tuple(borders), head=head)
    if (barrier is not None and result.columns[0] <= head.core[0] < head.core[1] <= result.columns[1]
            and _linked(head_rows, gap)):
        return replace(result, head=replace(head, contact=barrier.support))
    return result
