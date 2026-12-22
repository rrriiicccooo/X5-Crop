"""Complete a clipped scanner read and test two disjoint orders of original photo detail."""

from dataclasses import dataclass, replace
import math

import numpy as np

from ...domain import ObservationId
from .model import PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC, spatial_support_region_index
from .native_clipped_optical_ordinals import _read_rgb, _rgb_bytes
from .native_compartment_work import NativeCompartmentStage as Stage
from .native_guarded_scene_rays import GuardedSceneRay
from .native_paired_exterior import _outside_rails


def _separate(a, b):
    return (a.right <= b.left or b.right <= a.left or a.bottom <= b.top or b.bottom <= a.top)


@dataclass(frozen=True, slots=True)
class ProjectedEndRead:
    high: bool
    extra_profiles: str
    exterior_id: ObservationId | None
    signed_depths: tuple[tuple[int, int], ...]
    end_samples: tuple[str, ...] = ()
    chains: tuple[tuple[GuardedSceneRay, ...], ...] = ()

    def __post_init__(self):
        if (type(self.high) is not bool or not self.extra_profiles
                or self.exterior_id is not None and not isinstance(self.exterior_id, ObservationId)
                or (self.exterior_id is None) != (not self.signed_depths)
                or any(not 0 < a <= b for a, b in self.signed_depths)
                or self.end_samples and (len(self.end_samples) != 2 or not self.signed_depths)):
            raise ValueError("extended scan requires the original departure and full suffix")
        if self.chains:
            n = len(self.chains[0])
            if (len(self.chains) != 2 or n < 3 or not self.end_samples
                    or any(tuple(r.ordinal for r in row) != tuple(range(1, n+1)) for row in self.chains)
                    or len({r.scene_parent_id for row in self.chains for r in row}) != 2*n
                    or any(not r.separate_from_stock or not r.cell.left <= r.trace < r.cell.right
                           for row in self.chains for r in row)
                    or any(a.trace == b.trace for a, b in zip(*self.chains, strict=True))
                    or any(not _separate(a.cell, b.cell) for a in self.chains[0] for b in self.chains[1])):
                raise ValueError("the two original photo orders must have separate cells and parents")


def _needed_depth(profiles, outside, kernels):
    """A departure must already be visible on every ray. Supply only its missing inner flank."""
    _, broad, gap = kernels
    low, high = outside
    exterior = np.all((profiles >= low) & (profiles <= high), axis=2)
    first = np.argmax(~exterior, axis=1)
    if int(first.min()) < broad+gap:
        return None
    depth = int(first.max())+broad+2*gap
    return depth if depth > profiles.shape[1] else None


def _extend(source, shape, lattice, texture, outside, kernels, width, edges, raw, work, scratch, saved):
    from .native_paired_partition_texture import _scan_end

    missing = [i for i, end in enumerate(texture.ends) if end.exterior_edge is None]
    if len(missing) != 1:
        return None
    high = bool(missing[0])
    original = texture.ends[int(high)]
    n = len(lattice)
    depth = len(original.original_profiles)//(12*n)
    if not work.reserve(Stage.STOCK_OPTICAL_TERMINALS, 4096+64*n*depth, scratch+8192+64*n*depth):
        return None
    first = _read_rgb(original.original_profiles, (n, depth))
    past = _needed_depth(first, outside, kernels)
    if past is None or past >= width.minimum or 2*past >= shape[0]:
        return None
    units = n*len(edges)+sum(len(e.transition_ids) for e in edges)
    keep = 8192+12*n*(past-depth)+512*n
    if not work.reserve(Stage.STOCK_OPTICAL_TERMINALS, 8192+256*n*past+512*units,
                        scratch+keep+256*(n*past+units), retain=keep):
        return None
    if source is None:
        if saved is None or saved.high != high:
            raise ValueError("lost the additional original scanner profiles")
        suffix = _read_rgb(saved.extra_profiles, (n, past-depth))
    else:
        suffix = (source[::-1] if high else source)[depth:past, lattice].transpose(1, 0, 2)
    profiles = np.concatenate((first, suffix), axis=1)
    identity, bounds = _scan_end(profiles, high, lattice, edges, raw, shape[0], *outside, kernels)
    return ProjectedEndRead(high, _rgb_bytes(suffix), identity, bounds)


def _end_plan(shape, cells, parts, used, base, width, depths, guard):
    """Pick the outermost whole cell on each end before looking at either new patch."""
    tangent = math.tan(math.radians(SPEC.maximum_measurable_line_angle_degrees))
    ends = []
    for high, part in enumerate((parts[0], parts[-1])):
        origin = base[-1 if high else 0]
        limit = max(b for _, b in depths[high])+guard
        best = None
        for i in part.witness_indices:
            key, box = cells[i]
            trace = (box.left+box.right-1)//2
            if (key in used or trace == origin.trace
                    or any(not _separate(box, ray.cell) for ray in base)):
                continue
            pad = max(abs(box.left-shape[1]*.5), abs(box.right-shape[1]*.5))*tangent+guard
            extent = part.source_normal_extent_px
            # This is only a search range. Never assume the long leader was blank.
            if high:
                if box.bottom > shape[0]-limit or box.bottom-.5+pad > extent.minimum+width.maximum:
                    continue
                score = -box.top+pad
            else:
                if box.top < limit or box.top-.5-pad < extent.maximum-width.maximum:
                    continue
                score = box.bottom+pad
            if best is None or score < best[0]:
                best = (score, i, trace)
        if best is None:
            return ()
        ends.append(best[1:])
    return tuple(ends)


def measure_projected_ends(source, shape, query, lattice, texture, original_plan, cells, inventory,
                           outside, kernels, width, edges, raw, planes, stock, limits, work, scratch, saved):
    from .native_paired_partition_texture import _texture_supported
    from .native_terminal_strip_texture import projected_scene_chain

    parts = inventory.geometry.compartments
    count = len(parts)
    if (not texture.projected_chain or count != len(texture.projected_chain)
            or inventory.shared_wall_cells or inventory.geometry.unassigned):
        return None
    read = _extend(source, shape, lattice, texture, outside, kernels, width, edges, raw, work, scratch, saved)
    if read is None or read.exterior_id is None:
        return read
    other = texture.ends[int(not read.high)]
    size = len(cells)+len(original_plan)+len(texture.confirmed)+len(inventory.original_medians)+count
    plan_bytes = scratch+32768+1024*size
    if not work.reserve(Stage.INTERIOR_SCENE_PLAN, 8192+256*size*(count+1), plan_bytes):
        return read
    if (other.exterior_edge == read.exterior_id or any(
            not any(e.observation_id == key and e.trace_coordinates_px == query.trace_positions_px for e in edges)
            for key in (other.exterior_edge, read.exterior_id))):
        return read
    by_parent = {r.scene_parent_id: r for r in texture.confirmed}
    base = tuple(by_parent[p] for p in texture.projected_chain)
    depths = tuple(e.signed_depths or read.signed_depths for e in texture.ends)
    guard = kernels[0]//2
    used = set(by_parent).union(row[2] for row in original_plan)
    plan = _end_plan(shape, cells, parts, used, base, width, depths, guard)
    if not plan:
        return read
    sites = sum(cells[i][1].width*cells[i][1].height for i, _ in plan)
    facets = sum(map(len, planes))
    keep = 8192+12*sites+2048*count
    cost = 16384+(1536+128*facets+64*guard)*sites+256*size*(count+1)
    if not work.reserve(Stage.INTERIOR_SCENE_READ, cost,
                        plan_bytes+keep+(768+32*facets+32*guard)*sites, retain=keep):
        return read
    if source is None and (saved is None or len(saved.end_samples) != 2):
        raise ValueError("lost projected original end samples")
    medians = {(parent, box): color for box, parent, color in inventory.original_medians}
    samples, ends = [], []
    for high, (i, trace) in enumerate(plan):
        parent, box = cells[i]
        patch = (_read_rgb(saved.end_samples[high], (box.height, box.width)) if source is None
                 else source[box.top:box.bottom, box.left:box.right])
        samples.append(_rgb_bytes(patch))
        color = np.median(patch.reshape(-1, 3), axis=0)
        if (parent, box) in medians and not np.array_equal(color, medians[parent, box]):
            raise ValueError("projected end changed the original cell median")
        column = patch[:, trace-box.left]
        if (_outside_rails(patch, color, limits)
                and _texture_supported(patch, column, color, planes, stock, limits[3], kernels[2], guard)):
            region = spatial_support_region_index(query.trace_positions_px, trace)
            ends.append(GuardedSceneRay(count if high else 1, trace, parent, box, region, _rgb_bytes(column), True))
    result = replace(read, end_samples=tuple(samples))
    if len(ends) != 2 or ends[0].scene_parent_id == ends[1].scene_parent_id:
        return result
    inner = tuple(r for r in texture.confirmed if 1 < r.ordinal < count
                  and r.trace != base[r.ordinal-1].trace and r.scene_parent_id not in texture.projected_chain
                  and all(_separate(r.cell, q.cell) for q in base))
    chain = projected_scene_chain((*inner, *ends), count, width, shape[1], guard)
    if not chain or projected_scene_chain(base, count, width, shape[1], guard) != base:
        return result
    return replace(result, chains=(base, chain))
