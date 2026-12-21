"""Follow a verified photo cell towards its own measured divider without fitting an edge."""

from dataclasses import dataclass

import numpy as np

from ...domain import Box
from ..evidence.content_occupancy_model import CONTENT_OCCUPANCY_MEASUREMENT_SPEC as CONTENT
from .native_clipped_optical_ordinals import _read_rgb, _rgb_bytes
from .native_compartment_work import NativeCompartmentStage as Stage
from .native_guarded_divider_scenes import _scene_structure
from .native_guarded_scene_rays import GuardedSceneRay, _read_scene_ray
from .native_paired_exterior import _outside_rails
from .native_paired_partition_texture import _separated_texture


@dataclass(frozen=True, slots=True)
class ProfileFront:
    origin: GuardedSceneRay
    high: bool
    extension_rgb_hex: str
    tip: Box | None

    def __post_init__(self):
        b = self.origin.cell
        if not self.origin.separate_from_stock or not b.valid() or len(self.extension_rgb_hex) % (12*b.width):
            raise ValueError("profile front needs a complete original cell and rows")
        if self.tip is not None:
            t = self.tip
            depth = len(self.extension_rgb_hex)//(12*b.width)
            if (not t.valid() or (b.left, b.right) != (t.left, t.right)
                    or not (b.bottom <= t.top and t.bottom <= b.bottom+depth if self.high else
                            b.top-depth <= t.top and t.bottom <= b.top)):
                raise ValueError("profile texture must lie entirely in the measured extension")


def _outer_texture(ray, high, original, outside, planes, stock, rails, step, guard):
    """Follow all adjacent rows until the first possible material pixel. Never jump a break."""
    if min(step, ray.cell.width) < CONTENT.internal_subcells_per_axis or ray.cell.width < guard:
        return None
    outward = outside if high else outside[::-1]
    clear = np.all(np.any(outward > stock, axis=2), axis=1)
    n = int(np.argmin(clear)) if not clear.all() else len(clear)
    if n < step:
        return None
    extension = outside[:n] if high else outside[-n:]
    tip = extension[-step:] if high else extension[:step]
    median = np.median(tip.reshape(-1, 3), axis=0)
    if not _outside_rails(extension, median, rails) or not _scene_structure(tip, median, planes[0]):
        return None
    combined = np.concatenate((original, extension) if high else (extension, original))
    b = ray.cell
    # The complete parent patch passed the same hull in _screen_batch.
    # Recheck every new pixel and every window crossing the old boundary.
    if (not _separated_texture(extension, combined[:, ray.trace-b.left], planes, rails[-1], step, guard)
            or not all(_read_scene_ray(row, planes, rails[-1], step, guard) for row in tip)):
        return None
    start = b.bottom+n-step if high else b.top-n
    return Box(b.left, start, b.right, start+step)


def profile_fronts(source, flanks, batch, samples, planes, stock, rails, kernels, work, live, replay):
    """Keep one observation per unused parent, even when the additional read is inconclusive."""
    guard, step = kernels[0]//2, kernels[2]
    count = len(flanks)
    plan = tuple((r, i == 1 or j == 1) for i, group in enumerate(flanks, 1) for j, r in enumerate(group))
    if not plan:
        return ((),)*count
    facets = sum(map(len, planes))
    areas = tuple((r.cell.height+guard)*r.cell.width for r, _ in plan)
    size = len(batch)+count
    keep = 8192 + 2048*len(plan) + 12*sum(areas)
    new_pixels = sum(guard*r.cell.width for r, _ in plan)
    ray_pixels = sum(r.cell.height+guard+step*r.cell.width for r, _ in plan)
    cost = (8192 + 256*size*(1+len(plan)) + 1024*sum(areas)
            + (512+32*facets+96*len(planes))*new_pixels + (512+96*facets+128*guard)*ray_pixels)
    memory = live+keep+2048*size+4096*facets+(1024+64*facets+64*guard)*max(areas)
    if not work.reserve(Stage.INTERIOR_SCENE_READ, cost, memory, retain=keep):
        return None
    saved = () if replay is None else tuple(item for group in replay.fronts for item in group)
    if source is None and len(saved) != len(plan):
        raise ValueError("profile front lost its original reads")
    groups = [[] for _ in flanks]
    occupied = {b: code for (_, _, _, b, _), code in zip(batch, samples, strict=True)}
    for i, (ray, high) in enumerate(plan):
        b = ray.cell
        if (not ray.separate_from_stock or not b.left <= ray.trace < b.right
                or (ray.ordinal, ray.trace, ray.scene_parent_id, b, ray.region) not in batch):
            raise ValueError("profile extension requires its own screened parent cell")
        start = b.bottom if high else b.top-guard
        end = start+guard
        tip, encoded = None, ""
        if not any(a.left < b.right and b.left < a.right and a.top < end and start < a.bottom for a in occupied):
            outside = (source[start:end, b.left:b.right] if source is not None
                       else _read_rgb(saved[i].extension_rgb_hex, (guard, b.width)))
            encoded = _rgb_bytes(outside)
            original = _read_rgb(occupied[b], (b.height, b.width))
            if _rgb_bytes(original[:, ray.trace-b.left]) != ray.original_rgb_hex:
                raise ValueError("profile extension lost its original measured ray")
            tip = _outer_texture(ray, high, original, outside, planes, stock, rails, step, guard)
            occupied[Box(b.left, start, b.right, end)] = encoded
        groups[ray.ordinal-1].append(ProfileFront(ray, high, encoded, tip))
    return tuple(tuple(group) for group in groups)
