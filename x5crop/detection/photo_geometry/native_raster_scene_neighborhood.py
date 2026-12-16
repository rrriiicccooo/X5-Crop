"""Find independently textured cells near original occupancy samples, never near proposed frame edges."""

from dataclasses import dataclass

import numpy as np

from ...domain import Box, ObservationId
from .model import PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC, SPATIAL_SUPPORT_REGION_COUNT, spatial_support_region_index
from .native_clipped_optical_ordinals import _read_rgb, _rgb_bytes
from .native_compartment_work import NativeCompartmentStage as Stage
from .native_guarded_divider_scenes import _scene_structure
from .native_guarded_scene_rays import GuardedSceneRay
from .native_paired_partition_texture import _texture_supported


@dataclass(frozen=True, slots=True)
class SceneNeighborhood:
    origin: ObservationId
    cell: Box
    rgb_hex: str
    selected: Box | None

    @property
    def selected_id(self):
        box = self.selected
        if box is None:
            return None
        return ObservationId(f"{self.origin}/scene@{box.top},{box.left},{box.bottom},{box.right}")


def _windows(rgb, h, w, stride, stock_limit, scanner):
    """Only a rejection filter. All pixels must pass both original color tests."""
    bad = np.all(rgb <= stock_limit, axis=2) | np.any(rgb >= scanner, axis=2)
    area = np.pad(bad, ((1, 0), (1, 0))).cumsum(axis=0).cumsum(axis=1)
    sums = area[h:, w:] - area[h:, :-w] - area[:-h, w:] + area[:-h, :-w]
    return np.argwhere(sums[::stride, ::stride] == 0) * stride


def _probe(rgb, corner, box, region, limits, covered, traces, planes, stock_limit, scanner, kernels, work, scratch):
    short, local = kernels
    stride = max(1, short//2)
    h, w = box.height, box.width
    top, left = corner
    facets = sum(map(len, planes))
    visits = 8192 + (512 + 32*facets)*h*w + (256 + 96*facets + 32*local)*h
    memory = scratch + 4096*facets + (512 + 32*facets + 16*local)*h*w
    for i, j in _windows(rgb, h, w, stride, stock_limit, scanner):
        a, b = top+int(i), left+int(j)
        if not (limits[0] < a-.5 and a+h-.5 < limits[1] and traces[0] <= b and b+w-1 <= traces[-1]
                and spatial_support_region_index(traces, b) == region == spatial_support_region_index(traces, b+w-1)):
            continue
        if any(a < c.bottom and c.top < a+h and b < c.right and c.left < b+w for c in covered):
            continue
        if not work.reserve(Stage.INTERIOR_SCENE_READ, 4096 + 256*h*w + 64*len(planes[0]), memory):
            return None
        patch = rgb[i:i+h, j:j+w]
        median = np.median(patch.reshape(-1, 3), axis=0)
        if not _scene_structure(patch, median, planes[0]):
            continue
        if not work.reserve(Stage.INTERIOR_SCENE_READ, visits, memory):
            return None
        column = patch[:, w//2]
        if _texture_supported(patch, column, median, planes, stock_limit, scanner, short, local//2):
            return Box(b, a, b+w, a+h)
    return None


def supplement_raster_scenes(source, shape, query, inventory, cells, extents, reach, separation, rays,
                             planes, stock_limit, scanner, work, scratch, replay=None):
    """Locate a missing region or extend a measured frontier. Absence never refutes an interpretation."""
    traces = query.trace_positions_px
    scale = query.boundary_axis_scale_px_per_mm.maximum
    short, local = SPEC.transition_gap_px(scale), SPEC.local_window_px(scale)
    parts = inventory.geometry.compartments
    n = len(cells) + len(rays) + len(parts)
    scratch += 16384 + 1024*n
    if not work.reserve(Stage.GUARDED_SCENE_RAYS, 8192 + 256*n*(1+len(traces)+n.bit_length()), scratch):
        return (), ()
    medians = {(box, parent): value for box, parent, value in inventory.original_medians}
    by_slot = [[] for _ in parts]
    for r in rays:
        by_slot[r.ordinal-1].append(r)
    records, added = [], []
    used = set()

    def find(index, high, region=None, target=None):
        part, span = parts[index], extents[index]
        low, upper = span.maximum-reach, span.minimum+reach
        if target is not None:
            if high:
                low = max(low, target-.5)
            else:
                upper = min(upper, target-.5)
        covered = tuple(r.cell for r in by_slot[index])
        for k in sorted(part.witness_indices, key=lambda k: cells[k][1].top, reverse=high):
            parent, box = cells[k]
            mid = box.left+box.width//2
            if k in used or not low < box.top+box.height//2 < upper or not traces[0] <= mid <= traces[-1]:
                continue
            zone = spatial_support_region_index(traces, mid)
            if region is not None and zone != region:
                continue
            a, b = box.top-local, box.left-local
            h, w = box.height+2*local, box.width+2*local
            if a < 0 or b < 0 or a+h > shape[0] or b+w > shape[1]:
                continue
            sites = h*w
            probes = (1+2*local//max(1, short//2))**2
            keep = 4096+12*(sites+box.height)
            cost = 8192 + 128*sites + 64*probes*(1+len(traces)+len(covered))
            live = scratch+keep+128*sites
            if not work.reserve(Stage.INTERIOR_SCENE_READ, cost, live, retain=keep):
                return False
            used.add(k)
            if source is None:
                if replay is None or len(records) >= len(replay):
                    raise ValueError("scene neighborhood lost an original read")
                rgb = _read_rgb(replay[len(records)].rgb_hex, (h, w))
            else:
                rgb = source[a:a+h, b:b+w]
            expected = medians.get((box, parent))
            if expected is not None:
                original = rgb[local:local+box.height, local:local+box.width]
                if not np.array_equal(np.median(original.reshape(-1, 3), axis=0), expected):
                    raise ValueError("scene neighborhood disagrees with the registered cell")
            cell = _probe(rgb, (a, b), box, zone, (low, upper), covered, traces, planes,
                          stock_limit, scanner, (short, local), work, live)
            records.append(SceneNeighborhood(parent, box, _rgb_bytes(rgb), cell))
            if cell is not None:
                t = cell.left+box.width//2
                column = rgb[cell.top-a:cell.bottom-a, t-b]
                ray = GuardedSceneRay(part.ordinal, t, records[-1].selected_id, cell, zone, _rgb_bytes(column), True)
                by_slot[index].append(ray)
                added.append(ray)
                return True
        return False

    def first(i):
        return min((r.cell.bottom for r in by_slot[i]), default=shape[0])

    def last(i):
        return max((r.cell.top for r in by_slot[i]), default=0)

    separation += 1e-7
    for i, group in enumerate(by_slot):
        high = i > 0 and last(i)-first(i-1) <= separation
        for region in range(SPATIAL_SUPPORT_REGION_COUNT):
            if not any(r.region == region for r in group) and not find(i, high, region):
                return tuple(records), tuple(added)
    for i in range(len(parts)-1):
        if last(i+1)-first(i) <= separation:
            if not find(i, False, target=last(i+1)-separation) and not find(i+1, True, target=first(i)+separation):
                break
    return tuple(records), tuple(added)
