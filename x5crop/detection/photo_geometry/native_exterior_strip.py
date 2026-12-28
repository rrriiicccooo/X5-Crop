"""A full scanner-background opening immediately before a separately measured film entry."""

from dataclasses import dataclass, replace
import math

import cv2
import numpy as np
from scipy.ndimage import label, minimum_filter1d

from ...domain import FiniteInterval, ObservationId
from .model import BoundaryAxis, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC
from .native_clipped_optical_ordinals import _read_rgb, _rgb_bytes
from .native_compartment_work import NativeCompartmentStage as Stage
from .native_optical_compartments import optical_compartment_rail_plan
from .native_photo_material_membership import _pack, _unpack
from .native_registered_contacts import contact_extent
from .native_scan_sections import ScanSection, scan_sections
from .native_separated_coverage import FullScanProtection
from .native_strip_scan import _anchored_rails, strip_background, strip_prefixes


@dataclass(frozen=True, slots=True)
class ExteriorStripProtection(FullScanProtection):
    source_id: str
    lane_id: str
    width_axis: BoundaryAxis
    source_shape: tuple[int, int]
    intervals: tuple[tuple[FiniteInterval, FiniteInterval], ...]
    height_ids: tuple[ObservationId, ObservationId]
    height: FiniteInterval
    guard: int
    entry: FiniteInterval
    exit: FiniteInterval
    walls: tuple[FiniteInterval, ...]
    exterior_indices: tuple[int, ...]
    divided_walls: tuple[int, ...]

    def __post_init__(self):
        length, width = self.source_shape
        if (not self.source_id or not self.lane_id or self.guard <= 0 or len(self.intervals) < 3
                or len(self.height_ids) != 2 or len(set(self.height_ids)) != 2 or self.height.minimum <= 0
                or len(self.walls)+1 != len(self.intervals)
                or tuple(sorted(set(self.exterior_indices))) != self.exterior_indices
                or not self.exterior_indices or self.exterior_indices[0] < 0
                or tuple(sorted(set(self.divided_walls))) != self.divided_walls
                or any(not 1 <= j <= len(self.walls) for j in self.divided_walls)
                or any(not -.5 < x.minimum < x.maximum < length-.5
                       or not -.5 < y.minimum < y.maximum < width-.5 or y != self.intervals[0][1]
                       for x, y in self.intervals)
                or any(not a.minimum < b.minimum or not a.maximum < b.maximum
                       for (a, _), (b, _) in zip(self.intervals, self.intervals[1:]))
                or not self.intervals[0][0].minimum <= self.entry.minimum < self.entry.maximum < self.walls[0].minimum
                or not self.walls[-1].maximum < self.exit.minimum < self.exit.maximum <= self.intervals[-1][0].maximum):
            raise ValueError("exterior opening lost the measured order, source, height or terminal")


@dataclass(frozen=True, slots=True)
class ExteriorStripRead:
    opening_hex: str
    rail_blocks: tuple[tuple[str, ...], ...] = ()
    tail_ranges_hex: str = ""
    prefixes: tuple[tuple[str, ...], ...] = ()
    protection: ExteriorStripProtection | None = None
    sections: tuple[ScanSection | None, ...] = ()


def _through(mask):
    components, _ = label(mask)
    shared = (set(components[:, 0]) & set(components[:, -1])) - {0}
    return components == next(iter(shared)) if len(shared) == 1 else None


def _opening(mask, first, cells, local, gap):
    """All pixels, including the two scan edges. Never fill a hole in the observed background."""
    component = _through(mask)
    if component is None:
        return False
    # At every transverse position require a continuous local kernel,
    # connected all the way across on the eroded mask itself.
    thick = minimum_filter1d(component, local, axis=0, mode='constant', cval=0)
    core = _through(thick)
    # A thin spur can retain a full longitudinal kernel along its stem.
    # Require a second through path with a complete transition footprint
    # in both directions, and support across the entire width of each cell.
    square = minimum_filter1d(component, gap, axis=0, mode='constant', cval=0)
    connected = _through(minimum_filter1d(square, gap, axis=1, mode='nearest'))
    if core is None or connected is None:
        return False
    joint = core & connected
    return all(first <= b.top < b.bottom <= first+len(mask) and 0 <= b.left < b.right <= mask.shape[1]
               and component[b.top-first:b.bottom-first, b.left:b.right].all()
               and joint[b.top-first:b.bottom-first, b.left:b.right].any(axis=0).all() for b in cells)


def _wall_intervals(walls, scene, partition, witnesses, kernels):
    """Keep both assignments unless an entire original wall between the cells separates them."""
    _, broad, gap = kernels
    bounds = [[p.source_normal_extent_px.minimum, p.source_normal_extent_px.maximum]
              for p in scene.geometry.compartments]
    sides = [([], []) for _ in walls]
    for row in partition.unassigned:
        box = witnesses[row.witness_index][0]
        touched = [i for i, w in enumerate(walls) if box.top < w.first+len(w.material) and box.bottom > w.first]
        if len(touched) != 1 or len(row.intersected_ordinals) != 1:
            return (), ()
        j = touched[0]
        side = row.intersected_ordinals[0]-1-j
        if side not in (0, 1):
            return (), ()
        sides[j][side].append(box)
    divided = []
    for j, ((left, right), wall) in enumerate(zip(sides, walls, strict=True)):
        start = max((b.bottom for b in left), default=wall.first)+gap
        stop = min((b.top for b in right), default=wall.first+len(wall.material))-gap
        # Require both flanks, including a complete physical kernel between
        # them, and a path reaching both original scanner attachments.
        separate = (left and right and stop-start >= broad and
                    _through(wall.material[start-wall.first:stop-wall.first]) is not None)
        if separate:
            divided.append(j+1)
        for side, boxes in enumerate((left, right)):
            for box in boxes:
                for i in ((j+side,) if separate else (j, j+1)):
                    bounds[i][0] = min(bounds[i][0], box.top-.5)
                    bounds[i][1] = max(bounds[i][1], box.bottom-.5)
    return bounds, tuple(divided)


def _last_column(limits, stop, floor, ceiling, local, broad):
    if np.any(limits[:, 0] > limits[:, 1]):
        return None
    outside = np.all((limits[:, 0] >= floor) & (limits[:, 1] <= ceiling), axis=1)
    inside = np.flatnonzero(~outside)
    if not inside.size or inside[-1] >= 2*broad or len(outside)-1-inside[-1] < local:
        return None
    return stop+int(inside[-1])+1


def measure_exterior_strip(source, shape, query, template, stock, walls, scene, partition, roles, texture,
                           rim, entry, end, kernels, work, saved):
    if (entry is None or entry.barrier is None or end is None or end.face is None or rim is None
            or rim.measured_height_px is None or template.direction != 1 or len(texture.strip_chain_sites) != 2
            or len(walls) < 2 or len(walls)+1 != template.count or len(partition.compartments) != template.count):
        return None
    length, width = shape
    local, broad, gap = kernels
    witnesses = roles.original_witnesses
    n = len(witnesses)+len(texture.confirmed)+len(walls)
    if not work.reserve(Stage.STOCK_OPTICAL_RIM_PLAN, 16384+512*n*(1+len(walls)), 32768+2048*n):
        return None
    outer = tuple(sorted(i for i in partition.compartments[0].witness_indices
                         if witnesses[i][0].bottom-.5 < entry.barrier.minimum))
    if not outer:
        return None
    cells = [witnesses[i][0] for i in outer]
    first, past = min(b.top for b in cells)-broad, max(b.bottom for b in cells)+broad
    tilt = math.ceil(width*math.tan(math.radians(SPEC.maximum_measurable_line_angle_degrees)))
    begin = entry.first-tilt-broad
    if (not 0 <= first < past < begin or entry.first-first+tilt+gap >= template.frame_width_px.minimum
            or any(a.cell.top-.5 <= entry.barrier.maximum for a in texture.confirmed)
            or not all(any(r.ordinal == i for r in texture.confirmed) for i in range(1, template.count+1))):
        return None
    floor, ceiling, depth = strip_background(walls)
    sites = (past-first)*width
    keep = 16384+sites+2048*n
    if (sum(depth) >= width or min(depth) <= broad or not work.reserve(
            Stage.STOCK_OPTICAL_BRIDGE, 16384+160*sites, keep+65536+96*sites, retain=keep)):
        return None
    if source is None and saved is None:
        raise ValueError("missing scanner opening")
    mask = (_unpack(saved.opening_hex, (past-first, width)) if source is None
            else cv2.inRange(source[first:past], floor, ceiling) != 0)
    read = ExteriorStripRead(_pack(mask))
    if not _opening(mask, first, cells, local, gap):
        return read
    del mask
    plan = optical_compartment_rail_plan(shape, query.boundary_axis, work.source_id, query.lane_id,
                                        stock.observation_id, walls, kernels)
    base = begin//plan.cell_stride-1
    if not 0 <= base < plan.cell_count-1 or max(plan.row_counts) >= width:
        return read
    sites = sum(plan.row_counts)*plan.cell_count
    keep = 16384+12*sites
    if not work.reserve(Stage.STOCK_OPTICAL_RAILS, 16384+(256+4*local)*sites,
                        keep+plan.temporary_byte_bound+80*sites, retain=keep):
        return read
    pixels = None if source is None else source.transpose(1, 0, 2)
    rails, anchored = _anchored_rails(pixels, plan, base, walls, saved)
    read = replace(read, rail_blocks=rails)
    if anchored is None:
        return read
    stop, cuts = anchored.past, anchored.minima(anchored.first, anchored.past)
    tail = length-stop
    exit_span = contact_extent(end.face.contact, width)
    if (not local <= tail <= plan.maximum_terminal_columns
            or not stop-plan.cell_stride-.5 <= exit_span.minimum <= exit_span.maximum < stop-.5
            or walls[-1].first+len(walls[-1].material) >= stop-plan.cell_stride):
        return read
    keep = 16384+24*tail
    if not work.reserve(Stage.STOCK_OPTICAL_TERMINALS, 16384+32*tail*width, keep+65536+128*tail, retain=keep):
        return read
    limits = (_read_rgb(saved.tail_ranges_hex, (tail, 2)) if source is None
              else np.stack((source[stop:].min(axis=1), source[stop:].max(axis=1)), axis=1))
    read = replace(read, tail_ranges_hex=_rgb_bytes(limits))
    last = _last_column(limits, stop, floor, ceiling, local, broad)
    if last is None:
        return read
    past = last+gap
    sites = (past-begin)*sum(depth)
    area = sum(w.material.size for w in walls)
    keep = 16384+sites+64*length
    if not work.reserve(Stage.STOCK_OPTICAL_PREFIX, 16384+16*sites+128*area+64*length,
                        keep+plan.temporary_byte_bound+64*length+64*area, retain=keep):
        return read
    profiles = []
    groups, inset = strip_prefixes(pixels, length, floor, ceiling, depth, begin, past, cuts, gap,
                                  None if saved is None else saved.prefixes, profiles=profiles)
    read = replace(read, prefixes=groups)
    if min(inset) <= 0 or sum(inset) >= width:
        return read
    normal = FiniteInterval(inset[0]-.5, width-.5-inset[1])
    bounds, divided = _wall_intervals(walls, scene, partition, witnesses, kernels)
    if not bounds or normal.width < rim.measured_height_px.maximum:
        return read
    bounds[0][0] = entry.barrier.minimum
    bounds[-1][1] = last-.5
    intervals = []
    for a, b in bounds:
        if (not -.5 < a-gap < b+gap < length-.5 or b-a+2*gap < template.frame_width_px.minimum
                or intervals and (a-gap <= intervals[-1][0].minimum or b+gap <= intervals[-1][0].maximum)):
            return read
        intervals.append((FiniteInterval(a-gap, b+gap), normal))
    protection = ExteriorStripProtection(work.source_id, query.lane_id, query.boundary_axis, shape, tuple(intervals),
        rim.observation_ids, rim.measured_height_px, gap, entry.barrier, exit_span, tuple(w.support for w in walls),
        outer, divided)
    sections = scan_sections(work, template, shape, tuple(x for x, _ in intervals), profiles, gap, rails=anchored)
    return replace(read, protection=protection, sections=sections)
