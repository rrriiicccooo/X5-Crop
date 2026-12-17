"""Read separate full photo chains in the original spare-film partition."""

from dataclasses import dataclass, replace
import math

from .model import PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC, SPATIAL_SUPPORT_REGION_COUNT
from .native_compartment_work import NativeCompartmentStage as Stage
from .native_guarded_scene_rays import GuardedSceneRay
from .native_paired_partition_texture import _texture_cells
from .native_separated_contact import measure_terminal_links
from .native_separated_run import terminal_texture_run
from .native_separated_rim import measure_separated_rim
from .native_sustained_stock import _possible_cells
from .native_uniform_scan_end import measure_uniform_end


@dataclass(frozen=True, slots=True)
class SeparatedRegionRead:
    original_cells: tuple[str, ...]
    chains: tuple[tuple[GuardedSceneRay, ...], ...] = ()
    leading: tuple[GuardedSceneRay, ...] = ()

    def __post_init__(self):
        if not self.chains:
            if self.leading:
                raise ValueError("projected leading scenes require every independent region")
            return
        n = len(self.chains[0])
        total = n * SPATIAL_SUPPORT_REGION_COUNT
        if (n < 3 or len(self.chains) != SPATIAL_SUPPORT_REGION_COUNT or len(self.original_cells) < total
                or any(tuple(r.ordinal for r in chain) != tuple(range(1, n+1)) for chain in self.chains)
                or len({r.scene_parent_id for chain in self.chains for r in chain}) != total
                or len({r.cell for chain in self.chains for r in chain}) != total
                or any(not r.separate_from_stock or r.region != region
                       or (r.cell.left+r.cell.right-1)//2 != r.trace
                       for region, chain in enumerate(self.chains) for r in chain)
                or any(a.cell.bottom >= b.cell.top for chain in self.chains for a, b in zip(chain, chain[1:]))):
            raise ValueError("each independent region needs a complete separated photo sequence")
        k = SPATIAL_SUPPORT_REGION_COUNT
        all_rays = (*self.leading, *(r for chain in self.chains for r in chain))
        if self.leading and (len(self.original_cells) < len(all_rays)
                or tuple(r.ordinal for r in self.leading) != (1,)*k + tuple(range(2, n+1))
                or tuple(r.region for r in self.leading[:k]) != tuple(range(k))
                or len({r.scene_parent_id for r in all_rays}) != len(all_rays)
                or len({r.cell for r in all_rays}) != len(all_rays)
                or any(not r.separate_from_stock or (r.cell.left+r.cell.right-1)//2 != r.trace for r in self.leading)):
            raise ValueError("projected head witnesses must each extend to a complete distinct sequence")


def _reverse_regions(groups, reach, size, read):
    """Search toward the head. Each chosen patch leaves maximal room for all preceding photos."""
    chains = []
    parents = set()
    for region in range(SPATIAL_SUPPORT_REGION_COUNT):
        start = math.inf
        chain = []
        for group in reversed(groups):
            ordered = sorted((r for r in group if r[4] == region and start-r[3].bottom > reach),
                             key=lambda r: -r[3].top)
            for offset in range(0, len(ordered), size):
                rays = read(ordered[offset:offset+size])
                if rays is None:
                    return ()
                if rays:
                    chosen = rays[0]
                    if chosen.scene_parent_id in parents:
                        return ()
                    parents.add(chosen.scene_parent_id)
                    chain.append(chosen)
                    start = chosen.cell.top
                    break
            else:
                return ()
        chains.append(tuple(reversed(chain)))
    return tuple(chains)


def _leading_scenes(groups, chains, size, read, maximum, transverse, slope, guard):
    """A common measured suffix can establish several first-photo witnesses, never several votes."""
    used = {r.scene_parent_id for chain in chains for r in chain}
    start = math.inf
    suffix = []
    for ordinal in range(len(groups), 0, -1):
        eligible = []
        for item in groups[ordinal-1]:
            _, _, parent, box, _ = item
            radius = guard + slope*max(abs(box.left-transverse*.5), abs(box.right-transverse*.5))
            if parent not in used and start-box.bottom-radius > maximum+1e-7:
                eligible.append((box.top-radius, item))
        eligible.sort(key=lambda row: -row[0])
        first = {}
        for at in range(0, len(eligible), size):
            batch = eligible[at:at+size]
            rays = read([item for _, item in batch])
            if rays is None:
                return ()
            if ordinal > 1 and rays:
                scene = rays[0]
                used.add(scene.scene_parent_id)
                suffix.append(scene)
                start = next(pos for pos, item in batch if item[3] == scene.cell)
                break
            for scene in rays:
                first.setdefault(scene.region, scene)
            if len(first) == SPATIAL_SUPPORT_REGION_COUNT:
                if len({r.scene_parent_id for r in first.values()}) != len(first):
                    return ()
                return tuple(first[i] for i in range(len(first))) + tuple(reversed(suffix))
        else:
            return ()
    return ()


def read_separated_regions(source, shape, query, inventory, parts, cells, plan, texture, parents, template,
                           colors, work, scratch, replay, *, edges, raw, stock, stripe_medians, masks, walls,
                           measurements, cross_traces):
    width = template.frame_width_px
    traces = query.trace_positions_px
    n, k = len(cells), len(traces)
    keep = 8192 + 4096*len(parts)*SPATIAL_SUPPORT_REGION_COUNT
    memory = scratch + 2048*n + 1024*(len(plan)+len(texture.confirmed))
    cost = 8192 + 256*(len(plan)+n*(k+n.bit_length()+len(parts)+1))
    if not work.reserve(Stage.INTERIOR_SCENE_PLAN, cost, memory+keep, retain=keep):
        return texture
    # Never count a second column of a previously read tile as an independent scene.
    original = {r[3] for r in plan}
    exclude = frozenset((*texture.chain, *parents))
    angle = math.radians(SPEC.maximum_measurable_line_angle_degrees)
    guard = SPEC.local_window_px(query.boundary_axis_scale_px_per_mm.maximum)//2
    reach = width.maximum/math.cos(angle) + 2*(shape[1]*math.tan(angle)+guard) + 1e-7
    groups = _possible_cells(parts, cells, traces, width.maximum/math.cos(angle))
    if not groups:
        return texture
    groups = tuple(tuple(r for r in group if r[2] not in exclude and r[3] not in original) for group in groups)
    if len({r[3] for group in groups for r in group}) != sum(map(len, groups)):
        return texture
    samples = []
    planes, stock_limit, scanner = colors
    cache = {}
    originals = {}

    measured = {(box, parent): color for box, parent, color in inventory.original_medians}

    def measure(batch, live):
        saved = None if replay is None or replay.regional is None else SeparatedRegionRead(
            replay.regional.original_cells[len(samples):len(samples)+len(batch)])
        result = _texture_cells(source, query, inventory, tuple(batch), (), planes, stock_limit, scanner,
                                work, live, saved, measured=measured)
        if result is None:
            return None
        raw, rays, _ = result
        samples.extend(raw)
        originals.update((row[3], rgb) for row, rgb in zip(batch, raw, strict=True))
        return rays

    def read(batch, live=memory):
        pending = tuple(r for r in batch if r[3] not in cache)
        if pending:
            rays = measure(pending, live)
            if rays is None:
                return None
            cache.update((row[3], None) for row in pending)
            cache.update((r.cell, r) for r in rays)
        return tuple(cache[r[3]] for r in batch if cache[r[3]] is not None)

    chains = _reverse_regions(groups, reach, k, read)
    leading = ()
    if chains:
        leading = _leading_scenes(groups, chains, k, read, width.maximum/math.cos(angle),
                                  shape[1], math.tan(angle), guard)
        for i in range(len(parts)):
            rays = [c[i] for c in chains]
            rays.extend(r for r in leading if r.ordinal == i+1)
            rays.extend(r for r in texture.confirmed if r.ordinal == i+1 and r.scene_parent_id == texture.chain[i])
            if max(r.cell.top for r in rays) - min(r.cell.bottom for r in rays) > reach:
                chains = ()
                leading = ()
                break
    regional = SeparatedRegionRead(tuple(samples), chains, leading)
    texture = replace(texture, regional=regional)
    if not chains:
        return texture
    ends = measure_uniform_end(source, shape, query, texture, width, scanner,
        work, memory, () if replay is None else replay.uniform_ends)
    if not ends:
        return texture
    used = {r.scene_parent_id for chain in (*chains, leading) for r in chain}
    links = measure_terminal_links(source, shape, query, ends, groups, used, colors, read, work, memory,
        () if replay is None else replay.links, template=template, edges=edges, raw=raw, stock=stock,
        stripe_medians=stripe_medians, masks=masks, walls=walls, measurements=measurements)
    checked = []
    for link in links:
        run = terminal_texture_run(query, link, groups[-1 if link.high else 0],
                                   chains, used, originals, colors, work, memory)
        if run is not None:
            used.add(run.ray.scene_parent_id)
        checked.append(replace(link, continuation=run))
    rim = None
    if len(checked) == 1 and checked[0].width is not None:
        rim = measure_separated_rim(source, shape, checked[0].width, query, template, cross_traces,
            walls[0].exterior_anchor.exterior_rgb, planes, work, memory, None if replay is None else replay.rim)
    return replace(texture, regional=replace(regional, original_cells=tuple(samples)), uniform_ends=ends,
                   links=tuple(checked), rim=rim)
