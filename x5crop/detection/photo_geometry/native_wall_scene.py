"""Follow a verified scene cell towards a real stock wall, on its own original trace."""

from dataclasses import dataclass

import numpy as np

from ...domain import Box
from .native_clipped_optical_ordinals import _read_rgb, _rgb_bytes
from .native_compartment_work import NativeCompartmentStage as Stage
from .native_guarded_divider_scenes import _scene_structure
from .native_guarded_scene_rays import GuardedSceneRay, _read_scene_ray
from .native_paired_exterior import _outside_rails
from .native_paired_partition_texture import _separated_texture


@dataclass(frozen=True, slots=True)
class WallSceneRead:
    origin: GuardedSceneRay
    outside: Box
    trace: int
    rgb_hex: str
    verified: bool
    tip: Box | None = None

    def __post_init__(self):
        a, b = self.origin.cell, self.outside
        if (not self.origin.separate_from_stock or not a.valid() or not b.valid()
                or (a.left, a.right, a.height) != (b.left, b.right, b.height)
                or not a.left <= self.trace < a.right or not a.left <= self.origin.trace < a.right
                or not (a.bottom <= b.top or b.bottom <= a.top)
                or len(self.rgb_hex) != 12*a.width*abs(a.top-b.top)):
            raise ValueError("wall texture needs an intact, distinct extension of a measured cell")
        if self.tip is not None:
            t = self.tip
            if (not self.verified or not t.valid() or (t.left, t.right) != (b.left, b.right)
                    or not b.top <= t.top < t.bottom <= b.bottom
                    or (t.bottom != b.bottom if b.top >= a.bottom else t.top != b.top)):
                raise ValueError("the wall tip must end on the measured outermost row")

    @property
    def scene_parent_id(self):
        return self.origin.scene_parent_id

    @property
    def cell(self):
        return self.outside


def _wall_sites(gap, rays, used, traces, local):
    """Only interior photos between two full optical walls. At most one site per side."""
    plan = {}
    count = len(gap.cores)+2
    for r in rays:
        i, box = r.ordinal, r.cell
        if (not 1 < i < count or i in (gap.ordinal, gap.ordinal+1)
                or not r.separate_from_stock or r.scene_parent_id in used):
            continue
        matching = [t for t in traces if box.left <= t < box.right]
        if len(matching) != 1:
            continue
        index = i-1-int(i > gap.ordinal)
        first = gap.cores[index-1][1]+local
        past = gap.cores[index][0]-local
        if not first <= box.top < box.bottom <= past:
            continue
        for high, top in enumerate((first, past-box.height)):
            distance = abs(top-box.top)-box.height
            if not 0 <= distance <= local:
                continue
            key = i, high
            if key not in plan or distance < plan[key][0]:
                plan[key] = distance, r, Box(box.left, top, box.right, top+box.height), matching[0]
    return tuple(plan[key][1:] for key in sorted(plan))


def _verified_extension(original, extension, high, ray, trace, planes, stock, rails, short, guard):
    # The whole extension (including all intervening pixels) must be scene-colored.
    # Only the outer patch can provide the additional 2-D structure.
    h = ray.cell.height
    tip = extension[-h:] if high else extension[:h]
    median = np.median(tip.reshape(-1, 3), axis=0)
    if (not np.all(np.any(extension > stock, axis=2))
            or not _outside_rails(extension, median, rails)
            or not _scene_structure(tip, median, planes[0])):
        return False
    combined = np.concatenate((original, extension) if high else (extension, original))
    column = combined[:, trace-ray.cell.left]
    return (_separated_texture(combined, column, planes, rails[-1], short, guard)
            and _read_scene_ray(combined[:, ray.trace-ray.cell.left], planes, rails[-1], short, guard))


def _verified_tip(extension, box, high, planes, rails, step, guard):
    """Narrow the witness only when the outer strip itself has two-dimensional structure."""
    from ..evidence.content_occupancy_model import CONTENT_OCCUPANCY_MEASUREMENT_SPEC as content

    if step > box.height or min(step, box.width) < content.internal_subcells_per_axis:
        return None
    rows = extension[-step:] if high else extension[:step]
    median = np.median(rows.reshape(-1, 3), axis=0)
    if (not _outside_rails(rows, median, rails) or not _scene_structure(rows, median, planes[0])
            or not all(_read_scene_ray(row, planes, rails[-1], step, guard) for row in rows)):
        return None
    first = box.bottom-step if high else box.top
    return Box(box.left, first, box.right, first+step)


def _distinct_reads(sites, batch):
    occupied = [box for _, _, _, box, _ in batch]
    for ray, box, trace in sites:
        a = ray.cell
        first, past = (a.bottom, box.bottom) if box.top >= a.bottom else (box.top, a.top)
        if any(b.left < box.right and box.left < b.right and b.top < past and first < b.bottom for b in occupied):
            continue
        occupied.append(Box(a.left, first, a.right, past))
        yield ray, box, trace


def measure_wall_scenes(source, query, gap, kernels, batch, samples, rays, chains, planes, stock, rails,
                        work, scratch, replay):
    local, _, short = kernels
    traces = query.trace_positions_px
    count = len(gap.cores)+2
    units = len(batch)+count
    plan_bytes = 16384+1024*units
    if not work.reserve(Stage.INTERIOR_SCENE_PLAN, 8192+128*units*(1+len(traces)+count), scratch+plan_bytes):
        return ()
    used = {r.scene_parent_id for row in chains for r in row}
    sites = tuple(_distinct_reads(_wall_sites(gap, rays, used, traces, local), batch))
    if not sites:
        return ()
    areas = tuple((a.cell.height+abs(a.cell.top-b.top))*b.width for a, b, _ in sites)
    facets = sum(map(len, planes))
    keep = 8192+4096*len(sites)+12*sum(areas)+512*count
    cost = 8192+8192*len(sites)+(1024+64*facets)*sum(areas)
    cost += sum((512+192*facets+64*local)*(a.cell.height+abs(a.cell.top-b.top)) for a, b, _ in sites)
    cost += (1024+96*facets+64*local)*sum(short*b.width for _, b, _ in sites)
    memory = scratch+plan_bytes+keep+4096*facets+(1024+32*facets+64*local)*max(areas)
    if not work.reserve(Stage.INTERIOR_SCENE_READ, cost, memory, retain=keep):
        return ()
    saved = () if replay is None else tuple(item for group in replay.wall_scenes for item in group)
    if source is None and len(saved) != len(sites):
        raise ValueError("wall scene replay lost its original RGB reads")
    originals = {(p, box): code for (_, _, p, box, _), code in zip(batch, samples, strict=True)}
    groups = [[] for _ in range(count)]
    for i, (ray, box, trace) in enumerate(sites):
        a = ray.cell
        original = _read_rgb(originals[ray.scene_parent_id, a], (a.height, a.width))
        high = box.top >= a.bottom
        first, past = (a.bottom, box.bottom) if high else (box.top, a.top)
        extension = (_read_rgb(saved[i].rgb_hex, (past-first, a.width)) if source is None else
                     source[first:past, a.left:a.right])
        verified = _verified_extension(original, extension, high, ray, trace, planes, stock, rails, short, local//2)
        tip = _verified_tip(extension, box, high, planes, rails, short, local//2) if verified else None
        groups[ray.ordinal-1].append(WallSceneRead(ray, box, trace, _rgb_bytes(extension), bool(verified), tip))
    return tuple(tuple(group) for group in groups)
