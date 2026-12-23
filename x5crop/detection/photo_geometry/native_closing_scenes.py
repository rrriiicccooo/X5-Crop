"""Find two complete, nonoverlapping original scene sequences between measured stock walls."""

import math

import cv2
import numpy as np

from ...domain import Box, ObservationId
from ..evidence.content_occupancy import SCHARR_DERIVATIVE_NORMALIZATION
from ..evidence.content_occupancy_model import CONTENT_OCCUPANCY_MEASUREMENT_SPEC as CONTENT
from ..robust_statistics import REGISTERED_UINT8_QUANTIZATION_STEP
from .model import PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC, spatial_support_region_index
from .native_aperture_raster import _scene_candidate_cells
from .native_clipped_optical_ordinals import _read_rgb, _rgb_bytes
from .native_compartment_work import NativeCompartmentStage as Stage
from .native_guarded_divider_scenes import _native_luma, _scene_structure
from .native_guarded_scene_rays import GuardedSceneRay, _read_scene_ray
from .native_paired_exterior import _outside_rails, _rail_limits, rail_read_visits
from .native_paired_partition_texture import _outside_stock, _stock_envelopes, _uncertain_colors
from .native_raster_scene_neighborhood import _windows
from .native_terminal_strip_texture import _screen_batch, projected_scene_chain


def _structure_sites(rgb, sites, h, w):
    """Integral-image scheduling only. Recompute the complete native tensor on each used cell."""
    if not len(sites):
        return sites
    grid = cv2.integral(_native_luma(rgb), sdepth=cv2.CV_64F)
    x, y = sites.T
    sub = CONTENT.internal_subcells_per_axis
    means = []
    for i in range(sub):
        a, b = i*h//sub, (i+1)*h//sub
        row = []
        for j in range(sub):
            c, d = j*w//sub, (j+1)*w//sub
            row.append(((grid[x+b, y+d]-grid[x+a, y+d]-grid[x+b, y+c]+grid[x+a, y+c])
                        / ((b-a)*(d-c))).astype(np.float32))
        means.append(row)
    xx = yy = xy = 0.
    for i in range(1, sub-1):
        for j in range(1, sub-1):
            u, v, z = means[i-1:i+2]
            dx = (3*(u[j+1]-u[j-1]+z[j+1]-z[j-1])+10*(v[j+1]-v[j-1]))*SCHARR_DERIVATIVE_NORMALIZATION
            dy = (3*(z[j+1]-u[j+1]+z[j-1]-u[j-1])+10*(z[j]-u[j]))*SCHARR_DERIVATIVE_NORMALIZATION
            xx, yy, xy = xx+dx*dx, yy+dy*dy, xy+dx*dy
    delta = np.sqrt((xx-yy)**2+4*xy**2)
    signal = CONTENT.minimum_internal_gradient_signal_codes*REGISTERED_UINT8_QUANTIZATION_STEP
    return sites[((xx+yy-delta) >= 2*(sub-2)**2*signal**2)
                 & ((xx+yy-delta) >= CONTENT.minimum_second_eigenvalue_fraction*(xx+yy+delta))]


def _overlap(a, b):
    return a.top < b.bottom and b.top < a.bottom and a.left < b.right and b.left < a.right


def _buckets(box, h, w):
    for i in range(box.top//h, (box.bottom-1)//h+1):
        for j in range(box.left//w, (box.right-1)//w+1):
            yield i, j


def _probe_pair(source, replay, saved, work, live, query, i, bounds, transverse, size, prior, parents, used,
                planes, floor, rails, kernels):
    h, w = size
    start, stop = bounds
    left, right, middle = transverse
    local, broad, short = kernels
    guard = local//2
    slope = math.tan(math.radians(SPEC.maximum_measurable_line_angle_degrees))
    facets = sum(map(len, planes))
    seen = []
    previous = None
    for top in range(max(start, math.floor(prior[0])+guard), stop-h+1, broad):
        bottom = min(top+broad+h-1, stop)
        area = (bottom-top)*(right-left)
        keep = 2048+12*area
        scratch = live+keep+512*area+2048*len(seen)
        # The mask touches every pixel. Structure tensors and sorting only
        # visit actual candidate sites. Prepay each pass before entering it.
        if not work.reserve(Stage.INTERIOR_SCENE_READ, 8192+192*area, scratch, retain=keep):
            return None
        if source is None:
            if replay is None or len(saved) >= len(replay.original_cells):
                raise ValueError("missing original sliding scene read")
            rgb = _read_rgb(replay.original_cells[len(saved)], (bottom-top, right-left))
        else:
            rgb = source[top:bottom, left:right]
        if previous is not None and not np.array_equal(previous, rgb[:h-1]):
            raise ValueError("overlapping original scene rows disagree")
        previous = rgb[-(h-1):].copy()
        saved.append(_rgb_bytes(rgb))
        possible = _windows(rgb, h, w, 1, floor, rails[-1])
        if not len(possible):
            continue
        if not work.reserve(Stage.INTERIOR_SCENE_READ, 8192+64*area+1536*len(possible), scratch):
            return None
        sites = _structure_sites(rgb, possible, h, w)
        x, y = sites.T
        shift = np.maximum(np.abs(y+left-middle), np.abs(y+left+w-middle))*slope+guard
        # Sort only actual measurements. A missed or late pair can only withhold the proof.
        order = np.lexsort((y, x-shift, x+shift))
        memory = scratch+4096*facets+(512+32*facets+32*guard)*h*w
        for index in order:
            a, b = int(x[index]), int(y[index])
            low, high = top+a-shift[index], top+a+h+shift[index]
            if low <= prior[0]:
                continue
            cost = 8192+512*h*w+(256+96*facets+64*guard)*h+512*len(seen)
            if not work.reserve(Stage.INTERIOR_SCENE_READ, cost, memory+2048*len(seen)):
                return None
            cell = Box(left+b, top+a, left+b+w, top+a+h)
            related = frozenset(key for k in _buckets(cell, h, w)
                                for key, other in parents.get(k, ()) if _overlap(cell, other))
            if related & used:
                continue
            patch = rgb[a:a+h, b:b+w]
            median = np.median(patch.reshape(-1, 3), axis=0)
            column = patch[:, w//2]
            if (not _outside_rails(patch, median, rails) or not _scene_structure(patch, median, planes[0])
                    or not _read_scene_ray(column, planes, rails[-1], short, guard)):
                continue
            residuals = tuple(_uncertain_colors(patch, planes))
            cost = sum(32*len(p)*len(hull) for p, hull in residuals)
            if cost and not work.reserve(Stage.INTERIOR_SCENE_READ, cost, memory+2048*len(seen)):
                return None
            if not _outside_stock(residuals):
                continue
            trace = left+b+w//2
            key = ObservationId(f"{query.query_id}/scene@{cell.top},{cell.left},{cell.bottom},{cell.right}")
            ray = GuardedSceneRay(i, trace, key, cell, spatial_support_region_index(query.trace_positions_px, trace),
                                  _rgb_bytes(column), True)
            for other, old_low, old_high, origins in seen:
                if (max(low, old_low) <= prior[1] or other.trace == trace or _overlap(cell, other.cell)
                        or related & origins):
                    continue
                used.update(related | origins)
                reverse = low <= prior[1]
                if high < old_high:
                    return (ray, other), (high, old_high), not reverse
                return (other, ray), (old_high, high), reverse
            seen.append((ray, low, high, related))
    return None


def _later_witnesses(source, shape, query, cells, intervals, complete, width, separation, work, live,
                     transverse, used, planes, floor, rails, guard, saved, replay, original_medians):
    """Extend one proof from the far end, keeping its full prefix and all prior measurements."""
    left, right, middle = transverse
    path = list(complete[0])
    slope = math.tan(math.radians(SPEC.maximum_measurable_line_angle_degrees))

    def drift(b):
        return max(abs(b.left-middle), abs(b.right-middle))*slope+guard

    n = len(cells)
    if not work.reserve(Stage.INTERIOR_SCENE_PLAN, 8192+n*len(path)*(512+32*n.bit_length()),
                        live+8192+1024*n):
        return None
    previous = {(box, key): color for box, key, color in original_medians}
    for i in reversed(range(len(path))):
        low, high = intervals[i]
        first = path[i].cell.top-drift(path[i].cell)
        end = high
        if i+1 < len(path):
            following = path[i+1].cell
            end = min(end, following.top-drift(following)-separation)
        options = []
        for parent, box in cells:
            if (parent in used or not low+guard <= box.top < box.bottom <= high-guard
                    or not left <= box.left < box.right <= right
                    or any(_overlap(box, row[i].cell) for row in complete)):
                continue
            delta = drift(box)
            if box.top-delta > first and box.bottom+delta < end:
                options.append((box.top-delta, parent, box))
        for _, parent, box in sorted(options, key=lambda item: -item[0]):
            trace = box.left+box.width//2
            plan = [(i+1, trace, parent, box, spatial_support_region_index(query.trace_positions_px, trace))]
            sample = None
            if source is None:
                sample = replay.original_cells[len(saved):len(saved)+1]
            reading = _screen_batch(source, plan, previous, planes, floor, rails[-1], query, work,
                                    live+8192+1024*n, sample, rail_limits=rails)
            if reading is None:
                return None
            colors, rays = reading
            saved.extend(colors)
            if rays:
                used.add(parent)
                path[i] = rays[0]
                break
    if projected_scene_chain(path, len(path), width, shape[1], guard) != tuple(path):
        return None
    return tuple(() if old is new else (new,) for old, new in zip(complete[0], path, strict=True))


def measure_closing_scenes(source, shape, query, occupancy, template, gap, walls, blocks, stock, colors,
                           kernels, maximum_gap, work, replay, original_medians):
    """The search never sees a proposed frame. Recheck the two full chains with the original width bound."""
    local, broad, _ = kernels
    h, w = occupancy.long_step_px, occupancy.cross_step_px
    count = template.count
    mid = shape[1]*.5
    if not h or not w or min(h, w) < max(CONTENT.internal_subcells_per_axis, local//2):
        return None
    # Even the merged edge cells intersecting this strip must be in the registered parent inventory.
    left = max(query.trace_positions_px[0]+2*w, math.ceil(mid-maximum_gap))
    right = min(query.trace_positions_px[-1]+1-2*w, math.floor(mid+maximum_gap))
    if (not 0 < maximum_gap
            or right-left < w or len(walls) != count-2 or any(len(wall.sides) != 2 for wall in walls)):
        return None
    n = occupancy.occupied_cell_count
    live = 32768+2048*n+8192*count
    keep = 16384+8192*count
    area = max(b-a for a, b in gap.cores)*shape[1]
    if not work.reserve(Stage.INTERIOR_SCENE_PLAN, 16384+rail_read_visits(walls, shape[1])+1024*n+512*count,
                        live+keep+512*area, retain=keep):
        return None
    rails = _rail_limits(walls, blocks, shape[1], local, broad)
    reference = gap.closing.reference
    palette = _stock_envelopes(query, shape, stock, gap.cores, blocks, work, previous_live_bytes=live,
                                strip=reference, original=colors, measured_hull=np.asarray(reference.planes))
    if rails is None or palette is None:
        return None
    planes, floor, _ = palette
    parents = {}
    cells = _scene_candidate_cells(occupancy, (), query, source_limits=(0, shape[0]))
    for key, box in cells:
        if box.height > 2*h or box.width > 2*w:
            return None
        for k in _buckets(box, h, w):
            parents.setdefault(k, []).append((key, box))
    # Keep both full physical domains at the interrupted interface and exclude all wall read regions.
    dividers = list(gap.cores)
    dividers.insert(gap.ordinal-1, (math.floor(gap.shared.minimum), math.ceil(gap.shared.maximum)+1))
    intervals = tuple(zip((0, *(b for _, b in dividers)), (*(a for a, _ in dividers), shape[0]), strict=True))
    width = template.frame_width_px
    separation = width.maximum/math.cos(math.radians(SPEC.maximum_measurable_line_angle_degrees))+1e-7
    chains, saved, used = ([], []), [], set()
    prior = (0., 0.)
    for i, (a, b) in enumerate(intervals, 1):
        result = _probe_pair(source, replay, saved, work, live, query, i, (a+local//2, b-local//2),
                             (left, right, mid), (h, w), prior, parents, used, planes, floor, rails, kernels)
        if result is None:
            return None
        pair, upper, reverse = result
        if reverse:
            chains = chains[::-1]
        for chain, ray in zip(chains, pair, strict=True):
            chain.append(ray)
        prior = tuple(value+separation for value in upper)
    complete = tuple(tuple(chain) for chain in chains)
    if any(projected_scene_chain(row, count, width, shape[1], local//2) != row for row in complete):
        return None
    later = _later_witnesses(source, shape, query, cells, intervals, complete, width, separation, work,
                             live, (left, right, mid), used, planes, floor, rails, local//2, saved, replay,
                             original_medians)
    if later is None:
        return None
    if source is None and len(saved) != len(replay.original_cells):
        raise ValueError("unexpected sliding scene samples")
    return tuple(saved), complete, later, planes, rails
