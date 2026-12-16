"""Measure stock connected to an interior photo on three registered source rays."""

from dataclasses import dataclass

import numpy as np

from ...domain import FiniteInterval, ObservationId
from .model import SPATIAL_SUPPORT_REGION_COUNT, spatial_support_region_index
from .native_clipped_optical_ordinals import _read_rgb, _rgb_bytes
from .native_compartment_work import NativeCompartmentStage as Stage
from .native_divider_stock_face import _cuts
from .native_film_material import _distance
from .native_guarded_scene_rays import _read_scene_ray


@dataclass(frozen=True, slots=True)
class StockFlankRay:
    trace: int
    scene_id: ObservationId
    neighbor_id: ObservationId
    original_rgb_hex: str
    cuts: tuple[int, ...]
    stock_px: FiniteInterval | None

    def __post_init__(self):
        if (self.trace < 0 or self.scene_id == self.neighbor_id or not self.original_rgb_hex
                or self.cuts != tuple(sorted(set(self.cuts)))
                or self.stock_px is not None and (not self.cuts or self.stock_px.width <= 0)):
            raise ValueError("film flank lost its original ray or signed contact")


@dataclass(frozen=True, slots=True)
class StockFlankRead:
    ordinal: int
    high: bool
    wall: tuple[int, int]
    rays: tuple[StockFlankRay, ...]

    def __post_init__(self):
        traces = tuple(row.trace for row in self.rays)
        if (self.ordinal < 2 or type(self.high) is not bool or self.wall[0] >= self.wall[1]
                or len(traces) != SPATIAL_SUPPORT_REGION_COUNT or traces != tuple(sorted(set(traces)))
                or len({k for row in self.rays for k in (row.scene_id, row.neighbor_id)}) != 2*len(traces)
                or any(row.stock_px is not None and (
                    row.stock_px.maximum > self.wall[0] - .5 if self.high else
                    row.stock_px.minimum < self.wall[1] - .5) for row in self.rays)):
            raise ValueError("stock flank needs separate native material and two distinct scenes in each region")


def _flank_contact(row, center, direction, wall, kernels, planes, stock_limit, scanner_limit):
    """An entire local kernel of original stock between the divider and every possible signed cut."""
    short, broad, gap = kernels
    material = _distance(row, planes[0]) == 0.
    depth = int(np.argmax(~material))
    if depth < broad + gap or depth + broad + 2*gap > len(row):
        return (), None
    cuts = _cuts(row[:depth + broad + 2*gap], kernels, depth-gap, depth+gap)
    if not cuts:
        return (), None
    # Retain all cut alternatives. Check the entire ribbon back to the
    # original photo cell and the entire dark path back to the source wall.
    first = min(cuts) - gap - short
    last = max(cuts) + gap
    ribbon = row[last:]
    if (not material[:max(cuts)-gap].all() or not np.all(np.any(ribbon > stock_limit, axis=1))
            or not np.all(np.any(ribbon < scanner_limit, axis=1))
            or not _read_scene_ray(ribbon[:short], planes, scanner_limit, gap, short//2)):
        return cuts, None
    a = center + direction * (first - .5)
    b = a + direction * short
    interval = FiniteInterval(min(a, b), max(a, b))
    if (interval.maximum > wall[0] - .5 if direction < 0 else interval.minimum < wall[1] - .5):
        return cuts, None
    return cuts, interval


def _plan_flanks(contacts, rays, traces):
    nearest = {}
    for ray in rays:
        if not ray.separate_from_stock or not ray.cell.left <= ray.trace < ray.cell.right:
            continue
        for high in (False, True):
            key = ray.ordinal, high, ray.trace
            distance = -ray.cell.bottom if high else ray.cell.top
            if key not in nearest or distance < nearest[key][0]:
                nearest[key] = distance, ray
    for i, wall in enumerate(contacts, 1):
        if wall.clipped or wall.second_exterior_depths or wall.narrow_exterior:
            continue
        for high in (True, False):
            ordinal = i if high else i + 1
            if not 1 < ordinal <= len(contacts):
                continue
            neighbor = ordinal + (1 if high else -1)
            chosen = {}
            for t in traces:
                own = nearest.get((ordinal, high, t))
                other = nearest.get((neighbor, not high, t))
                if own is None or other is None:
                    continue
                region = spatial_support_region_index(traces, t)
                if region != own[1].region or region != other[1].region:
                    continue
                if region not in chosen or own[0] < chosen[region][0]:
                    chosen[region] = own[0], own[1], other[1]
            if len(chosen) == SPATIAL_SUPPORT_REGION_COUNT:
                yield i-1, ordinal, high, tuple(chosen[k][1:] for k in sorted(chosen))


def measure_stock_flanks(source, shape, contacts, cores, blocks, rays, traces, kernels, planes,
                         stock_limit, scanner_limit, work, *, replay=None):
    """One closest original scene per region on each fully observed wall. No candidate positions."""
    n = len(rays) + len(contacts)*(1 + len(traces))
    scratch = 16384 + 1024*n
    if not work.reserve(Stage.MATERIAL_FACE_PLAN, 8192 + 256*n, scratch):
        return ()
    result = []
    facets = sum(map(len, planes))
    short = kernels[0]
    for index, ordinal, high, pairs in _plan_flanks(contacts, rays, traces):
        wall = contacts[index].normal_interval
        center = (sum(wall)-1)//2
        step = -1 if high else 1
        sizes = tuple(1 + step*((a.cell.bottom-1 if high else a.cell.top)-center) for a, _ in pairs)
        if min(sizes) <= 0:
            continue
        pixels = sum(sizes)
        visits = 8192 + (384 + 16*len(planes[0]))*pixels + len(sizes)*short*(512 + 96*facets + 32*short)
        keep = 8192 + 16*pixels
        peak = scratch + keep + (1024 + 64*facets + 64*short)*max(sizes)
        if not work.reserve(Stage.MATERIAL_FACE_SAMPLE, visits, peak, retain=keep):
            break
        if source is None and (replay is None or len(result) >= len(replay)):
            raise ValueError("missing registered film flank")
        rows = []
        for j, ((scene, neighbor), length) in enumerate(zip(pairs, sizes, strict=True)):
            trace = scene.trace
            if source is None:
                row = _read_rgb(replay[len(result)].rays[j].original_rgb_hex, (length,))
            else:
                row = source[center::step, trace][:length]
            encoded = _rgb_bytes(row)
            original = scene.original_rgb_hex
            endpoint = original[-12:] if high else original[:12]
            if not endpoint or encoded[-12:] != endpoint:
                raise ValueError("film flank changed its original photo cell")
            a, b = cores[index]
            if not a <= center < b:
                raise ValueError("film flank lost the source divider")
            for k in range(min(length, center-a+1 if high else b-center)):
                offset = 12*((center + step*k - a)*shape[1] + trace)
                if blocks[index][offset:offset+12] != encoded[12*k:12*k+12]:
                    raise ValueError("film flank changed the original divider")
            cuts, span = _flank_contact(row, center, step, wall, kernels, planes, stock_limit, scanner_limit)
            rows.append(StockFlankRay(trace, scene.scene_parent_id, neighbor.scene_parent_id, encoded, cuts, span))
        result.append(StockFlankRead(ordinal, high, wall, tuple(rows)))
    if replay is not None and tuple(result) != replay:
        raise ValueError("film flank changed its rays, contacts or work")
    return tuple(result)
