"""Measure a transverse visible band without claiming the leader or either photo end."""

from dataclasses import dataclass, replace
import math

import numpy as np
from scipy.ndimage import label

from ...domain import FiniteInterval
from ...formats import OUTPUT_PROTECTION_SPEC
from .model import NATIVE_CODE, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC
from .native_compartment_work import NativeCompartmentStage as Stage
from .native_profile_scan import ProfileBorder, _border
from .native_projected_head import ProjectedHeadRead
from .native_strip_scan import strip_background
from .native_tapered_scan import _spanning_contact


@dataclass(frozen=True, slots=True)
class StockCrossing:
    field: FiniteInterval
    core: FiniteInterval
    transverse: FiniteInterval
    gap: int

    def __post_init__(self):
        if (self.gap < 2 or not self.field.minimum < self.core.minimum < self.core.maximum < self.field.maximum
                or min(self.core.width, self.transverse.width) < self.gap):
            raise ValueError("a separating path needs the original positive thickness and side guards")

    def exterior(self, band):
        # Any physical edge extending beyond the unfilled core can move
        # outward at the maximum tilt, right up to the last visible corner.
        if not band.minimum <= self.transverse.minimum < self.transverse.maximum <= band.maximum:
            return None
        reach = max(self.transverse.minimum-band.minimum, band.maximum-self.transverse.maximum)
        reach = self.gap + (reach+1.)*math.tan(math.radians(SPEC.maximum_measurable_line_angle_degrees))
        return FiniteInterval(min(self.field.minimum, self.core.minimum-reach),
                              max(self.field.maximum, self.core.maximum+reach))


def stock_crossing(wall, traces, guard, gap, contacts, local):
    """Follow one untouched divider from both rail contacts through the original measurement lattice."""
    first, past = wall.original_stock_columns
    n = len(wall.material)
    if (not traces or not 0 <= first <= min(traces) < max(traces) < past <= wall.material.shape[1]
            or not 2 <= gap <= guard or not gap <= local <= past-first
            or n < 2*guard+gap):
        return None
    raw = wall.material[:, first:past]
    roots, _ = label(raw)
    through = (set(roots[:, 0]) & set(roots[:, -1]))-{0}
    if len(through) != 1:
        return None
    connected = roots == through.pop()
    left = math.ceil(wall.support.minimum+.5)-wall.first
    right = math.floor(wall.support.maximum+.5)-wall.first
    if (not 0 <= left < right <= n or right-left < gap or len(contacts) != 2
            or any(c is None or len(c) != right-left for c in contacts)):
        return None
    # At the same registered rail contacts, every stock pixel in each
    # original kernel must belong to this component. An isolated island
    # touching a rail cannot qualify a different path across the film.
    detached = raw[left:right] & ~connected[left:right]
    joined = contacts[0] & contacts[1] & ~detached[:, :local].any(axis=1) & ~detached[:, -local:].any(axis=1)
    if not np.lib.stride_tricks.sliding_window_view(joined, gap).all(axis=-1).any():
        return None
    # The same unfilled component must carry a thicker inner crossing.
    # Keep all reachable starts. Neither the chosen fit nor a desired width
    # participates in the selection.
    solid = np.lib.stride_tricks.sliding_window_view(connected[guard:n-guard], gap, axis=0).all(axis=-1)
    labels, _ = label(solid)
    paths = (set(labels[:, min(traces)-first]) & set(labels[:, max(traces)-first]))-{0}
    if len(paths) != 1:
        return None
    path = labels == paths.pop()
    x, y = np.flatnonzero(path.any(axis=1)), np.flatnonzero(path.any(axis=0))
    origin = wall.first-.5
    return StockCrossing(FiniteInterval(origin, origin+n),
        FiniteInterval(origin+guard+int(x[0]), origin+guard+int(x[-1])+gap),
        FiniteInterval(first+int(y[0])-.5, first+int(y[-1])+.5), gap)


def _crossings(query, walls, work, contacts, local):
    scale = query.boundary_axis_scale_px_per_mm.maximum
    guard, gap = SPEC.local_window_px(scale)//2, SPEC.transition_gap_px(scale)
    area = sum(w.material.size for w in walls)
    keep = 4096+1024*len(walls)
    if not work.reserve(Stage.STOCK_OPTICAL_BRIDGE, 16384+(128+gap)*area,
                        keep+65536+96*max(w.material.size for w in walls), retain=keep):
        return ()
    paths = tuple(stock_crossing(w, query.trace_positions_px, guard, gap, pair, local)
                  for w, pair in zip(walls, contacts, strict=True))
    return paths if None not in paths else ()


@dataclass(frozen=True, slots=True)
class ProjectedBandRead:
    borders: tuple[ProfileBorder, ...]
    columns: tuple[int, int] | None = None
    transverse: FiniteInterval | None = None
    head: ProjectedHeadRead | None = None
    crossings: tuple[StockCrossing, ...] = ()

    def __post_init__(self):
        if self.crossings and (self.head is None or not self.head.cut_indices
                or self.transverse is None or any(p.exterior(self.transverse) is None for p in self.crossings)):
            raise ValueError("an interior crossing needs a verified leader and full transverse scan")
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
        factor = OUTPUT_PROTECTION_SPEC.maximum_protected_span_ratio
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
    factor = OUTPUT_PROTECTION_SPEC.maximum_protected_span_ratio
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
        head = replace(head, contact=barrier.support)
        contacts = zip(*(h+w for h, w in zip(head_rows, wall_rows, strict=True)), strict=True)
        paths = _crossings(query, (barrier, *walls), work, contacts, local) if head.cut_indices else ()
        if any(p.exterior(result.transverse) is None for p in paths):
            paths = ()
        return replace(result, head=head, crossings=paths)
    return result
