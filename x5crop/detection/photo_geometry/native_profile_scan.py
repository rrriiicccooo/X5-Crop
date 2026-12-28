"""Protect every departure from the scanner background on all four sides."""

from dataclasses import dataclass
import math

import cv2
import numpy as np

from ...domain import FiniteInterval, ObservationId
from .model import BoundaryAxis, NATIVE_CODE, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC
from .native_compartment_work import NativeCompartmentStage as Stage
from .native_photo_material_membership import _pack, _unpack
from .native_profile_tail import TailWallRead
from .native_scan_sections import ScanSection, scan_sections
from .native_separated_coverage import FullScanProtection
from .native_strip_scan import strip_background


@dataclass(frozen=True, slots=True)
class ProfileScanProtection(FullScanProtection):
    source_id: str
    lane_id: str
    width_axis: BoundaryAxis
    source_shape: tuple[int, int]
    intervals: tuple[tuple[FiniteInterval, FiniteInterval], ...]
    walls: tuple[FiniteInterval, ...]
    height_ids: tuple[ObservationId, ...]
    height: FiniteInterval
    guard: int

    def __post_init__(self):
        length, normal = self.source_shape
        if (not self.source_id or not self.lane_id or self.guard <= 0 or len(self.walls) < 3
                or len(self.walls)+1 != len(self.intervals) or len(self.height_ids) != 2
                or len(set(self.height_ids)) != 2 or self.height.minimum <= 0
                or self.height.maximum > self.intervals[0][1].width
                or any(not -.5 < x.minimum < x.maximum < length-.5
                       or not -.5 < y.minimum < y.maximum < normal-.5 or y != self.intervals[0][1]
                       for x, y in self.intervals)
                or any(not a.minimum < w.minimum == b.minimum < a.maximum == w.maximum < b.maximum
                       for (a, _), (b, _), w in zip(self.intervals[:-1], self.intervals[1:], self.walls, strict=True))):
            raise ValueError("profile scan must retain the entire width of every shared divider")


@dataclass(frozen=True, slots=True)
class ProfileBorder:
    exterior: tuple[str, ...]
    interior: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class ProfileScanRead:
    borders: tuple[ProfileBorder, ...]
    protection: ProfileScanProtection | None
    tail: TailWallRead | None = None
    sections: tuple[ScanSection, ...] = ()


def _border(field, length, offset, depth, floor, ceiling, local, saved, *, starts=None, signed_sum=None):
    """Every original pixel counts for coverage, even a single bright fringe defect."""
    stride = max(1, SPEC.maximum_streaming_block_pixels//depth)
    if field is None and (saved is None or len(saved.exterior) != math.ceil(length/stride)
                          or len(saved.interior) != len(saved.exterior)):
        raise ValueError("missing original scan border")
    dark = tuple(v-NATIVE_CODE-1 for v in floor)
    background, material = [], []
    first = np.empty(length, dtype=np.int32)
    runs = np.empty(length, dtype=np.int32)
    kernel = np.ones((1, local), dtype=np.uint8)
    for i, start in enumerate(range(0, length, stride)):
        stop = min(start+stride, length)
        if field is None:
            outside = _unpack(saved.exterior[i], (stop-start, depth))
            ink = _unpack(saved.interior[i], (stop-start, depth-offset)).astype(np.uint8)
        else:
            pixels = np.ascontiguousarray(field[start:stop, :depth])
            outside = cv2.inRange(pixels, floor, ceiling)
            if signed_sum is None:
                ink = cv2.inRange(pixels[:, offset:], (0, 0, 0), dark)
            else:
                # A joint luminance test also requires separation from
                # the full scanner palette on this very source pixel.
                rgb = pixels[:, offset:]
                total = rgb[..., 0].astype(np.int32)+rgb[..., 1]+rgb[..., 2]
                ink = ((total < signed_sum) & (outside[:, offset:] == 0)).astype(np.uint8)
        if signed_sum is not None and np.any(ink & outside[:, offset:]):
            raise ValueError("a signed interior cannot overlap scanner background")
        background.append(_pack(outside))
        material.append(_pack(ink))
        first[start:stop] = np.where(outside.all(axis=1), depth, outside.argmin(axis=1))
        hit = cv2.erode(ink, kernel, anchor=(0, 0), borderType=cv2.BORDER_CONSTANT, borderValue=0)
        if starts is not None:
            starts[start:stop] = hit
        runs[start:stop] = np.where(hit.any(axis=1), hit.argmax(axis=1)+offset, -1)
    return ProfileBorder(tuple(background), tuple(material)), first, runs


def _joined(first, runs, start, stop, local, broad):
    segment = runs[start:stop]
    fringe = segment-first[start:stop]
    # Adjacent runs overlap in an actual original column. No interpolation
    # across missing measurements or jumps to another strip.
    return (len(segment) > 1 and fringe.min() >= 0 and fringe.max() <= broad
            and np.max(np.abs(np.diff(segment))) < local)


def _attached(walls, runs, high, local):
    for wall in walls:
        mask = wall.material[:, ::-1] if high else wall.material
        positions = runs[wall.first:wall.first+len(mask)]
        low, past = wall.sides[high].outer_depths
        if (len(positions) != len(mask) or positions.min() < low or positions.max() > past
                or positions.max()+local > mask.shape[1]):
            return False
        original = mask[np.arange(len(mask))[:, None], positions[:, None]+np.arange(local)]
        if np.any(2*np.count_nonzero(original, axis=1) <= local):
            return False
    return True


def measure_profile_scan(source, shape, query, template, walls, height, kernels, work, replay, *, read_tail=None):
    if height is None or height.measured_height_px is None:
        return None
    length, normal = shape
    local, broad, gap = kernels
    floor, ceiling, base = strip_background(walls)
    reach = math.ceil(template.pitch_px.maximum-template.frame_width_px.minimum)+2*broad
    depths = (reach, reach, *(max(w.sides[i].prefix_depth for w in walls)+2*broad for i in (0, 1)))
    offsets = (0, 0, base[0]-broad, base[1]-broad)
    if (2*reach >= length or sum(depths[2:]) >= normal or min(base) <= broad or min(floor) <= NATIVE_CODE
            or max(depths) > SPEC.maximum_streaming_block_pixels):
        return None
    prefix = length*sum(offsets)
    area = 2*reach*normal+length*sum(depths[2:])-prefix
    keep = 32768+prefix+area+4096*len(walls)
    visits = 16384+12*prefix+40*area+256*(length+normal)+64*local*sum(len(w.material) for w in walls)
    live = keep+65536+64*SPEC.maximum_streaming_block_pixels+128*(length+normal)
    if not work.reserve(Stage.STOCK_OPTICAL_PREFIX, visits, live, retain=keep):
        return None
    borders = []

    def read(i):
        field = None
        if source is not None:
            field = source.transpose(1, 0, 2) if i < 2 else source
            if i % 2:
                field = field[:, ::-1]
        saved = None if replay is None or i >= len(replay.borders) else replay.borders[i]
        border, first, runs = _border(field, normal if i < 2 else length, offsets[i], depths[i], floor, ceiling,
                                      local, saved)
        borders.append(border)
        return int(first.min()), first, runs

    limits = []
    lo, hi = query.trace_positions_px[0], query.trace_positions_px[-1]+1
    for i in (0, 1):
        margin, first, runs = read(i)
        if margin <= broad or not _joined(first, runs, lo, hi, local, broad):
            return ProfileScanRead(tuple(borders), None)
        limits.append(margin)
    start, stop = limits[0]+2*broad, length-limits[1]-2*broad
    if not start < walls[0].first < walls[-1].first+len(walls[-1].material) < stop:
        return ProfileScanRead(tuple(borders), None)
    sides = []
    complete = True
    for i in (2, 3):
        margin, first, runs = read(i)
        if (margin < offsets[i] or not _joined(first, runs, start, stop, local, broad)
                or not _attached(walls, runs, i-2, local)):
            if read_tail is None:
                return ProfileScanRead(tuple(borders), None)
            complete = False
        sides.append((first, runs))
        limits.append(margin)
    if not complete:
        tail = read_tail(floor, limits[0], sides)
        if tail is None or tail.protection is None:
            return ProfileScanRead(tuple(borders), None, tail)
        # Both measured rails reach the terminal wall, but need not continue
        # through the unused scanner area. Keep *all* columns for protection.
        return _with_sections(borders, None, tail, work, template, shape, sides, gap, depths, start, tail.core[1])
    band = FiniteInterval(limits[2]-gap-.5, normal-limits[3]+gap-.5)
    spans = tuple(w.support for w in walls)
    left = (limits[0]-gap-.5, *(w.minimum for w in spans))
    right = (*(w.maximum for w in spans), length-limits[1]+gap-.5)
    if (band.width < height.measured_height_px.maximum
            or any(b-a < template.frame_width_px.minimum for a, b in zip(left, right, strict=True))):
        return ProfileScanRead(tuple(borders), None)
    intervals = tuple((FiniteInterval(a, b), band) for a, b in zip(left, right, strict=True))
    scan = ProfileScanProtection(work.source_id, query.lane_id, query.boundary_axis, shape, intervals,
                                 spans, height.observation_ids, height.measured_height_px, local//2)
    return _with_sections(borders, scan, None, work, template, shape, sides, gap, depths, start, stop)


def _with_sections(borders, scan, tail, work, template, shape, sides, gap, depths, start, stop):
    protection = scan if tail is None else tail.protection
    sections = scan_sections(work, template, shape, tuple(x for x, _ in protection.intervals),
                             tuple(first for first, _ in sides), gap, depths=depths[2:],
                             profile_runs=(start, stop, sides[0][1], sides[1][1]))
    return ProfileScanRead(tuple(borders), scan, tail, sections)
