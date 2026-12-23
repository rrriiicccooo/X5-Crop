"""Distinguish adjacent dark strips using whole cells that cannot belong to one photo."""

from dataclasses import dataclass
import math

from ...domain import FiniteInterval
from .model import PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC, spatial_support_region_index
from .native_contact_separator_model import NativeOpticalRailSide
from .native_aperture_raster import _scene_candidate_cells
from .native_compartment_work import NativeCompartmentStage as Stage
from .native_guarded_scene_rays import GuardedSceneRay
from .native_paired_exterior import _rail_limits, rail_read_visits
from .native_paired_partition_texture import _stock_envelopes
from .native_profile_front import ProfileFront, profile_fronts
from .native_strip_registration import paired_stock_cores, paired_stock_probes
from .native_terminal_strip_texture import _screen_batch, projected_scene_chain
from .native_wall_scene import measure_wall_scenes


@dataclass(frozen=True, slots=True)
class NeighboringStockPlan:
    runs: tuple[tuple[int, int], ...]
    cores: tuple[tuple[int, int], ...]
    selected: tuple[int, ...]

    def __post_init__(self):
        n = len(self.runs)
        if (len(self.cores) != n or not 2 <= len(self.selected) < n or self.selected[:2] != (0, 1)
                or any(b-a not in (1, 2) for a, b in zip(self.selected, (*self.selected[1:], n)))
                or any(a >= b for a, b in (*self.runs, *self.cores))
                or any(a[1] >= b[0] for rows in (self.runs, self.cores) for a, b in zip(rows, rows[1:]))):
            raise ValueError("neighboring stock needs an isolated origin and all ordered probes")

    def assemble(self, selected_rgb, other_rgb):
        if len(selected_rgb) != len(self.selected) or len(selected_rgb)+len(other_rgb) != len(self.cores):
            raise ValueError("neighboring stock lost a measured wall")
        chosen = dict(zip(self.selected, selected_rgb, strict=True))
        other = iter(other_rgb)
        return tuple(chosen[i] if i in chosen else next(other) for i in range(len(self.cores)))


@dataclass(frozen=True, slots=True)
class StockRailAnchor:
    support: FiniteInterval
    sides: tuple[NativeOpticalRailSide, NativeOpticalRailSide]


@dataclass(frozen=True, slots=True)
class NeighboringStockRead:
    plan: NeighboringStockPlan
    other_rgb_hex: tuple[str, ...]
    original_cells: tuple[str, ...]
    chains: tuple[tuple[GuardedSceneRay, ...], ...]
    anchors: tuple[StockRailAnchor, ...]
    kernels: tuple[int, int, int]

    def __post_init__(self):
        n = len(self.plan.selected)+1
        local, broad, gap = self.kernels
        if (not 0 < gap < local < broad or len(self.anchors) != len(self.plan.cores)
                or any(len(a.sides) != 2 or not low-.5 <= a.support.minimum < a.support.maximum <= past-.5
                       for a, (low, past) in zip(self.anchors, self.plan.cores, strict=True))
                or len(self.other_rgb_hex) != len(self.plan.cores)-n+1 or not all(self.other_rgb_hex)
                or len(self.chains) != 2 or len(self.original_cells) < 2*n
                or any(tuple(r.ordinal for r in row) != tuple(range(1, n+1)) for row in self.chains)
                or any(not r.separate_from_stock for row in self.chains for r in row)
                or len({r.scene_parent_id for row in self.chains for r in row}) != 2*n
                or len({r.cell for row in self.chains for r in row}) != 2*n):
            raise ValueError("neighboring stock lost its independent scene chains")


def neighboring_stock_plan(runs, windows, template, shape, local, short, gap, work):
    """Only schedule an early-wall hypothesis. Every later wall must still be disproved."""
    n, count = len(runs), template.count
    if not (template.direction == 1 and 3 <= count <= n <= 2*(count-1)-1):
        return None
    keep = 8192 + 1024*n
    if not work.reserve(Stage.STOCK_STRIP_PROFILE, 8192+256*n*(len(windows)+n), 2*keep, retain=keep):
        return None
    cores = paired_stock_probes(runs, windows, local, short)
    if not cores or any(not 0 <= a < b <= shape[0] for a, b in cores):
        return None
    # A doublet cannot enclose another complete frame even at the worst tilt.
    slope = math.tan(math.radians(SPEC.maximum_measurable_line_angle_degrees))
    minimum = template.frame_width_px.minimum
    selected = [0]
    for i in range(1, n):
        j = selected[-1]
        if cores[i][1]-cores[j][0]+2*shape[1]*slope+local < minimum:
            if (not j or i != j+1 or sum(cores[i])-sum(cores[j]) > 2*gap
                    or any(cores[i][0] <= a < b <= cores[i][1] for _, a, b in windows)):
                return None
        else:
            selected.append(i)
    if len(selected) != count-1:
        return None
    chosen = tuple(runs[i] for i in selected)
    if paired_stock_cores(chosen, windows, template, local, short, gap) != tuple(cores[i] for i in selected):
        return None
    return NeighboringStockPlan(runs, cores, tuple(selected))


def _scene_windows(plan, width, gap, length, guard):
    # For each doublet the next confirmed cell must precede the *other*
    # core. Choosing that core would put two separated cells in one photo.
    cores, selected = plan.cores, plan.selected
    starts = (cores[0][0]-width.maximum, *(cores[i][1] for i in selected))
    for ordinal, start in enumerate(starts, 1):
        i = selected[ordinal-1] if ordinal <= len(selected) else len(cores)
        stop = length if i == len(cores) else cores[i][0]
        if ordinal > 1 and selected[ordinal-2]+1 < i:
            stop = cores[selected[ordinal-2]+1][0]
        yield start+guard, min(stop-guard, start+gap)


def _two_chains(rays, count, width, transverse, guard, *, reverse=False, interior=None):
    first = projected_scene_chain(rays, count, width, transverse, guard, reverse=reverse, interior=interior)
    if not first:
        return ()
    used = {r.scene_parent_id for r in first}
    traces = {(r.ordinal, r.trace) for r in first} if interior is not None else set()
    second = projected_scene_chain((r for r in rays if r.scene_parent_id not in used and (r.ordinal, r.trace) not in traces),
                                   count, width, transverse, guard, reverse=reverse, interior=interior)
    if not second:
        return ()
    for a, b in zip(first, second, strict=True):
        if a.trace == b.trace or not (a.cell.right <= b.cell.left or b.cell.right <= a.cell.left
                or a.cell.bottom <= b.cell.top or b.cell.bottom <= a.cell.top):
            return ()
    return first, second


def measure_neighboring_stock(source, shape, query, occupancy, template, stock, plan, walls, blocks,
                              inventory, kernels, gap, work, replay):
    """Two independent whole-cell orders must contradict every later partition, in sequence."""
    windows = _scene_windows(plan, template.frame_width_px, gap, shape[0], kernels[0]//2)
    measured = measure_stock_chains(source, shape, query, occupancy, template, stock, plan.cores, walls,
                                    blocks, inventory, kernels, work, replay, windows)
    if measured is None:
        return None
    other = tuple(block for i, block in enumerate(blocks) if i not in plan.selected)
    return NeighboringStockRead(plan, other, measured.samples, measured.chains, measured.anchors, kernels)


@dataclass(slots=True)
class _StockChains:
    samples: tuple[str, ...]
    chains: tuple[tuple[GuardedSceneRay, ...], ...]
    anchors: tuple[StockRailAnchor, ...]
    flank_reads: tuple[GuardedSceneRay, ...]
    wall_scenes: tuple
    rail_limits: tuple
    reverse: tuple[tuple[GuardedSceneRay, ...], ...] = ()
    fronts: tuple[tuple[ProfileFront, ...], ...] = ()


def _cell_extremes(batch, *, by_trace):
    """Schedule only the two actual extremes of each measured group, preserving parent IDs."""
    chosen = {}
    for i, (ordinal, trace, parent, box, _) in enumerate(batch):
        for high, position in ((False, box.bottom), (True, -box.top)):
            key = ordinal, trace if by_trace else parent, high
            if key not in chosen or position < chosen[key][0]:
                chosen[key] = position, i
    indices = {i for _, i in chosen.values()}
    return [row for i, row in enumerate(batch) if i in indices]


def independent_inner_flanks(chains, eligible, *, include_end_photos=False, reference=None):
    """Select distinct unused parents on the inside of complete measured walls."""
    count = len(chains[0])
    used = {r.scene_parent_id for chain in chains for r in chain}
    flanks = []
    for i in range(1, count+1):
        group = []
        if 1 < i < count or include_end_photos:
            for side in (False, True):
                if i == 1 and not side or i == count and side:
                    continue
                possible = (r for r in eligible if r.ordinal == i and r.scene_parent_id not in used)
                # At equal reach prefer the smallest displacement from the
                # physical line reference; never prefer a particular fit.
                ray = min(possible, key=lambda r: (-r.cell.top if side else r.cell.bottom,
                          0 if reference is None else abs(r.trace-reference)), default=None)
                if ray is not None:
                    used.add(ray.scene_parent_id)
                    group.append(ray)
        flanks.append(tuple(group))
    return tuple(flanks)


def measure_stock_chains(source, shape, query, occupancy, template, stock, cores, walls, blocks,
                         inventory, kernels, work, replay, windows, *, center_radius=None,
                         partial_gap=None, reference_groups=(), dark_surround=False, interior=None):
    """Verify two ordered series with distinct parents using only the actual optical walls."""
    local, broad, _ = kernels
    guard = local//2
    width, count = template.frame_width_px, template.count
    n = occupancy.occupied_cell_count
    traces = query.trace_positions_px
    parts = inventory.geometry.compartments
    if len(parts) != count or len(walls) != len(cores) or any(len(w.sides) != 2 for w in walls):
        return None
    sites = tuple((b-a)*shape[1] for a, b in cores)
    retain = 8192+4096*count+2048*len(walls)
    live = 32768+1024*n+4096*count
    if not work.reserve(Stage.INTERIOR_SCENE_PLAN, 16384+rail_read_visits(walls, shape[1])+256*n*(len(traces)+count),
                        live+retain+512*max(sites), retain=retain):
        return None
    limits = _rail_limits(walls, blocks, shape[1], local, broad, dark=dark_surround)
    if limits is None:
        return None
    palettes = _stock_envelopes(query, shape, stock, cores, blocks, work, previous_live_bytes=live,
                                reference_groups=reference_groups)
    if palettes is None:
        return None
    planes, floor, _ = palettes
    cells = _scene_candidate_cells(occupancy, (), query, source_limits=(0, shape[0]))
    batch = []
    extra = []
    for part, (low, high) in zip(parts, windows, strict=True):
        if interior is not None and part.ordinal == interior.ordinal:
            continue
        flanks = {}
        for i in part.witness_indices:
            parent, box = cells[i]
            trace = (box.left+box.right-1)//2
            if center_radius is not None and abs(trace-shape[1]*.5) > center_radius:
                continue
            if low < box.top and box.bottom < high:
                batch.append((part.ordinal, trace, parent, box, spatial_support_region_index(traces, trace)))
            if partial_gap is not None and 1 < part.ordinal < count:
                span = part.source_normal_extent_px
                if span.minimum+guard < box.top-.5 and box.bottom-.5 < span.maximum-guard:
                    for side, position in ((False, box.top), (True, -box.bottom)):
                        key = trace, side
                        if key not in flanks or position < flanks[key][0]:
                            flanks[key] = position, i
        if flanks:
            for i in sorted({i for _, i in flanks.values()}):
                parent, box = cells[i]
                if low < box.top and box.bottom < high:
                    continue
                trace = (box.left+box.right-1)//2
                extra.append((part.ordinal, trace, parent, box, spatial_support_region_index(traces, trace)))
    if len({row[0] for row in batch}) != count-int(interior is not None):
        return None
    if reference_groups or interior is not None:
        per_site = 512+32*count+(16*len(traces) if dark_surround else 0)
        if not work.reserve(Stage.INTERIOR_SCENE_PLAN, 8192+per_site*len(batch),
                            live+2048*len(batch)):
            return None
        batch = _cell_extremes(batch, by_trace=dark_surround or interior is not None)
        if dark_surround:
            # Keep the actual cells within one local kernel of a registered
            # ray. A nearby cell retains its own position and parent.
            batch = [row for row in batch if any(abs(row[1]-t) <= local for t in traces)]
            if len({row[0] for row in batch}) != count:
                return None
    batch.extend(extra)
    areas = [b.width*b.height for _, _, _, b, _ in batch]
    if not work.reserve(Stage.INTERIOR_SCENE_READ, 8192+256*sum(areas), live+512*max(areas)):
        return None
    previous = {(box, parent): color for box, parent, color in inventory.original_medians}
    readings = _screen_batch(source, batch, previous, planes, floor, limits[-1], query, work,
                             live+512*max(areas), None if replay is None else replay.original_cells,
                             rail_limits=limits)
    if readings is None:
        return None
    samples, rays = readings
    flank_reads = tuple(rays) if partial_gap is not None or reference_groups else ()
    if extra:
        frontier = {b for _, _, _, b, _ in extra}
        rays = tuple(r for r in rays if r.cell not in frontier)
    chains = _two_chains(rays, count, width, shape[1], guard, interior=interior)
    if not chains:
        return None
    anchors = tuple(StockRailAnchor(w.support, w.sides) for w in walls)
    if interior is not None:
        if not work.reserve(Stage.INTERIOR_SCENE_PLAN, 8192+512*len(rays)+256*count,
                            live+16384+1024*len(rays)+4096*count, retain=4096*count):
            return None
        used = {r.scene_parent_id for row in chains for r in row}
        reverse = _two_chains(tuple(r for r in rays if r.scene_parent_id not in used),
                              count, width, shape[1], guard, reverse=True, interior=interior)
        if not reverse:
            return None
        return _StockChains(samples, chains, anchors, (), (), limits, reverse)
    if reference_groups:
        remaining = len(flank_reads)
        if not work.reserve(Stage.INTERIOR_SCENE_PLAN, 8192+512*remaining+256*count,
                            live+16384+1024*remaining+4096*count, retain=4096*count):
            return None
        used = {r.scene_parent_id for row in chains for r in row}
        reverse = _two_chains(tuple(r for r in flank_reads if r.scene_parent_id not in used),
                              count, width, shape[1], guard, reverse=True)
        if not reverse:
            return None
        flanks = independent_inner_flanks(chains+reverse, flank_reads, include_end_photos=True,
                                         reference=(shape[1]-1)*.5 if dark_surround else None)
        fronts = profile_fronts(source, flanks, batch, samples, planes, floor, limits, kernels, work, live, replay)
        if fronts is None:
            return None
        return _StockChains(samples, chains, anchors, flank_reads, (), limits, reverse, fronts)
    wall_scenes = () if partial_gap is None else measure_wall_scenes(
        source, query, partial_gap, kernels, batch, samples, flank_reads, chains, planes, floor, limits, work, live, replay)
    return _StockChains(samples, chains, anchors, flank_reads, wall_scenes, limits)
