"""Locate extra stock reads on a dark strip and test photo order independently."""

from dataclasses import dataclass, replace
import math

import numpy as np

from ...domain import FiniteInterval
from .model import NATIVE_CODE, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC, spatial_support_region_index
from .native_aperture_raster import _scene_candidate_cells
from .native_compartment_work import NativeCompartmentStage as Stage
from .native_guarded_scene_rays import GuardedSceneRay, separated_scene_rays
from .native_paired_partition_texture import _stock_envelopes
from .native_terminal_strip_texture import _screen_batch


@dataclass(frozen=True, slots=True)
class SustainedStockRead:
    runs: tuple[tuple[int, int], ...]
    cores: tuple[tuple[int, int], ...]
    original_cells: tuple[str, ...]
    chains: tuple[tuple[GuardedSceneRay, ...], ...]

    def __post_init__(self):
        n = len(self.cores)+1
        if (n < 3 or len(self.runs) <= len(self.cores) or not self.original_cells or len(self.chains) != 2
                or any(not 0 <= a < b for a, b in self.runs)
                or any(b >= c for (_, b), (c, _) in zip(self.runs, self.runs[1:]))
                or any(not any(x <= a < b <= y for x, y in self.runs) for a, b in self.cores)
                or any(b >= c for (_, b), (c, _) in zip(self.cores, self.cores[1:]))
                or any(tuple(r.ordinal for r in chain) != tuple(range(1, n+1)) for chain in self.chains)
                or any(not r.separate_from_stock or not r.cell.left <= r.trace < r.cell.right
                       for chain in self.chains for r in chain)
                or any(a.cell.bottom >= b.cell.top for chain in self.chains for a, b in zip(chain, chain[1:]))
                or len({r.cell for chain in self.chains for r in chain}) != 2*n
                or len({r.scene_parent_id for chain in self.chains for r in chain}) != 2*n):
            raise ValueError("stock read requires two separate full sequences of original image cells")


def stripe_workspace(query, intervals, work):
    """Retain each completed median once. A rejected row has no readable profile."""
    if len(intervals) != 1:
        return None
    first, past = intervals[0]
    count = len(query.trace_positions_px)
    size = count*(past-first)
    keep = 4096 + 12*size
    if size <= 0 or not work.reserve(Stage.STOCK_STRIPE_PLAN, 4096 + 16*size, keep, retain=keep):
        return None
    return np.full((count, past-first, 3), 2*65535+1, dtype=np.uint32)


def _single_schedule(probes, count, width, gap):
    """Fixed length probes. The two extremal greedy subsequences bound every feasible read index."""
    if len(probes) < count-1 or count < 3:
        return ()
    first = []
    for probe in probes:
        if not first or probe[1]-first[-1][0] >= width.minimum:
            first.append(probe)
    if len(first) != count-1:
        return ()
    last = []
    for probe in reversed(probes):
        if not last or last[-1][1]-probe[0] >= width.minimum:
            last.append(probe)
    if first != last[::-1] or any(c-b > width.maximum+2*gap for (_, b), (c, _) in zip(first, first[1:])):
        return ()
    return tuple(first)


def sustained_stock_plan(query, shape, template, spans, windows, step, base, medians, gap, work):
    """Light levels schedule full optical reads. No candidate or ranking supplies an ordinal."""
    if medians is None or len(spans) <= template.count-1:
        return ()
    n, rows, _ = medians.shape
    size = math.ceil(2*SPEC.broad_material_window_px(query.boundary_axis_scale_px_per_mm.maximum)/step)
    if not n or size < 4 or size*step > gap:
        return ()
    keep = 4096 + 256*len(spans)
    visits = 8192 + 256*(rows*(1+n*n.bit_length())+len(spans)+len(windows))
    if not work.reserve(Stage.STOCK_STRIPE_PLAN, visits, keep+16384+128*rows*(n+1), retain=keep):
        return ()
    width = template.frame_width_px
    sites = []
    owners = {}
    for start, stop in spans:
        if (start < width.minimum or stop > shape[0]-width.minimum or stop-start > gap
                or start % step or stop % step or stop-start < step*size):
            continue
        a, b = start//step-base, stop//step-base
        if not 0 <= a < b <= rows:
            return ()
        # Missing readings cannot supply a sustained minimum.
        if np.any(medians[:, a:b] > 2*65535):
            return ()
        tone = np.median(medians[:, a:b], axis=0).sum(axis=1)
        prefix = np.cumsum(np.r_[0., tone])
        low = start + step*int(np.argmin(prefix[size:]-prefix[:-size]))
        site = (low, low+step*size)
        sites.append(site)
        owners[site] = (start, stop)
    cores = _single_schedule(sites, template.count, width, gap)
    if not cores or not windows:
        return ()
    low = min(a for _, a, _ in windows)
    high = max(b for _, _, b in windows)
    if sum(a <= low < high <= b for a, b in cores) != 1:
        return ()
    return tuple(owners[c] for c in cores), cores


def _possible_cells(parts, cells, traces, reach):
    """Keep all whole cells that can participate in a full separated chain, before reading any color."""
    groups = []
    for part in parts:
        group = []
        for i in part.witness_indices:
            parent, box = cells[i]
            trace = (box.left+box.right-1)//2
            group.append((part.ordinal, trace, parent, box, spatial_support_region_index(traces, trace)))
        groups.append(group)
    end = -math.inf
    for i, group in enumerate(groups):
        keep = [item for item in group if item[3].top-end > reach]
        if not keep:
            return ()
        groups[i] = keep
        end = min(item[3].bottom for item in keep)
    start = math.inf
    for i in reversed(range(len(groups))):
        keep = [item for item in groups[i] if start-item[3].bottom > reach]
        if not keep:
            return ()
        groups[i] = keep
        start = max(item[3].top for item in keep)
    return tuple(groups)


def _read_extremes(groups, reach, query, read, replay):
    """Search in stable greedy order. A failed or accepted original patch is never read twice."""
    batch = len(query.trace_positions_px)
    seen = {}
    samples = []
    for reverse in (False, True):
        limit = math.inf if reverse else -math.inf
        for group in reversed(groups) if reverse else groups:
            if reverse:
                ordered = sorted((r for r in group if limit-r[3].bottom > reach), key=lambda r: -r[3].top)
            else:
                ordered = sorted((r for r in group if r[3].top-limit > reach), key=lambda r: r[3].bottom)
            for offset in range(0, len(ordered), batch):
                chunk = ordered[offset:offset+batch]
                pending = [r for r in chunk if r[3] not in seen]
                if pending:
                    saved = None if replay is None else replay.original_cells[len(samples):len(samples)+len(pending)]
                    result = read(pending, saved)
                    if result is None:
                        return None
                    original, rays = result
                    samples.extend(original)
                    seen.update((r[3], None) for r in pending)
                    seen.update((r.cell, r) for r in rays)
                chosen = next((seen[r[3]] for r in chunk if seen[r[3]] is not None), None)
                if chosen is not None:
                    limit = chosen.cell.top if reverse else chosen.cell.bottom
                    break
            else:
                return None
    if replay is not None and len(samples) != len(replay.original_cells):
        raise ValueError("sustained stock has extra original scene reads")
    return tuple(samples), tuple(seen[r[3]] for g in groups for r in g if seen.get(r[3]) is not None)


def _expand_partition(partition, chains, reach):
    """Keep every original limit and the full reach from both independent scene cells."""
    expanded = []
    for part, early, late in zip(partition.compartments, *chains, strict=True):
        first = max(early.cell.top, late.cell.top)
        last = min(early.cell.bottom, late.cell.bottom)
        if first-last > reach:
            # Splicing the forward prefix and reverse suffix would prove an extra picture.
            return None

        def enclose(span, lo=first-.5-reach, hi=last-.5+reach):
            return FiniteInterval(min(span.minimum, lo), max(span.maximum, hi))

        expanded.append(replace(part, source_normal_extent_px=enclose(part.source_normal_extent_px),
            original_trace_bounds=tuple((t, enclose(span)) for t, span in part.original_trace_bounds)))
    return replace(partition, compartments=tuple(expanded))


def measure_sustained_stock(source, shape, query, template, occupancy, inventory, partition, walls,
                            stock, runs, cores, blocks, work, *, replay=None, transverse=False):
    """Only actual two-sided stock walls and independent full-raster photo separations establish order."""
    parts = inventory.geometry.compartments
    count = len(parts)
    width = template.frame_width_px
    if (count != template.count or len(walls) != count-1
            or not transverse and (inventory.shared_wall_cells or partition.unassigned)
            or len(inventory.shared_wall_cells) != len(partition.unassigned)
            or any(p.source_normal_extent_px.width < width.minimum for p in parts)
            or any(len(w.sides) != 2 for w in walls)):
        return None
    n = occupancy.occupied_cell_count
    traces = query.trace_positions_px
    cost = 8192 + 256*(n*(len(traces)+count+1+n.bit_length()) + count*(len(stock.normal_windows)+len(runs)))
    keep = 4096 + 256*len(runs) + 2048*count
    scratch = 16384 + 2048*n + 4096*len(stock.planes)
    if not work.reserve(Stage.INTERIOR_SCENE_PLAN, cost, scratch+keep, retain=keep):
        return None
    angles = math.radians(SPEC.maximum_measurable_line_angle_degrees)
    maximum = width.maximum/math.cos(angles)
    guard = SPEC.local_window_px(query.boundary_axis_scale_px_per_mm.maximum)//2
    reach = maximum + 2*(shape[1]*math.tan(angles)+guard) + 1e-7
    cells = _scene_candidate_cells(occupancy, (), query, source_limits=(0, shape[0]))
    plan = _possible_cells(parts, cells, traces, reach)
    if not plan or len({r[3] for g in plan for r in g}) != sum(map(len, plan)):
        return None
    samples = _stock_envelopes(query, shape, stock, cores, blocks, work, previous_live_bytes=scratch)
    if samples is None:
        return None
    planes, ceiling, _ = samples
    limit = np.min([side.outward_rgb_minimum for w in walls for side in w.sides], axis=0) - NATIVE_CODE
    previous = {(box, parent): color for box, parent, color in inventory.original_medians}

    def read(batch, saved):
        return _screen_batch(source, batch, previous, planes, ceiling, limit, query, work, scratch, saved)

    reads = _read_extremes(plan, reach, query, read, replay)
    if reads is None:
        return None
    original, rays = reads
    chains = tuple(separated_scene_rays(rays, count, maximum, shape[1], guard, reverse=reverse)
                   for reverse in (False, True))
    if not all(chains) or len({r.scene_parent_id for chain in chains for r in chain}) != 2*count:
        return None
    if transverse and inventory.matched_cell is not None and any(
            r.scene_parent_id == inventory.matched_cell.parent or r.cell == inventory.matched_cell.box
            for chain in chains for r in chain):
        return None
    expanded = _expand_partition(partition, chains, reach)
    if expanded is None:
        return None
    return SustainedStockRead(runs, cores, original, chains), expanded
