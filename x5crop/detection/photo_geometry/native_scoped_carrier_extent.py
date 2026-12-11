"""Extend two measured photo fronts over their full protected source width."""

from dataclasses import dataclass
import math

import numpy as np
from scipy.ndimage import label

from ...domain import FiniteInterval
from .model import BoundaryRole
from .native_photo_exterior_front import (
    PhotoExteriorPlan, exterior_color_mask, exterior_mask_digest, exterior_without_subresolution_marks,
)
from .native_photo_material_membership import _pack, _unpack


@dataclass(frozen=True, slots=True)
class ScopedCarrierSide:
    original: PhotoExteriorPlan
    direction: int
    exterior_rgb: tuple[int, int, int]
    original_classified_front_sha256: str


@dataclass(frozen=True, slots=True)
class ScopedCarrierExtentPlan:
    protected_trace_interval_px: FiniteInterval
    source_normal_length: int
    source_trace_interval: tuple[int, int]
    sides: tuple[ScopedCarrierSide, ScopedCarrierSide]

    def __post_init__(self):
        first, past = self.source_trace_interval
        originals = tuple(side.original for side in self.sides)
        if (tuple(item.role for item in originals) != (BoundaryRole.TOP, BoundaryRole.BOTTOM)
                or len({(item.source_id, item.scope_id) for item in originals}) != 1
                or any(item.source_normal_length != self.source_normal_length
                    or not first <= item.read_box.left < item.read_box.right <= past
                    or not 0 < item.front_read_rows <= item.read_box.height for item in originals)
                or first != max(0, math.ceil(self.protected_trace_interval_px.minimum - .5))
                or past != math.ceil(self.protected_trace_interval_px.maximum + .5)):
            raise ValueError('scoped carrier depth or width changed its original fronts')

    @property
    def value_visit_bound(self):
        width = self.source_trace_interval[1] - self.source_trace_interval[0]
        return 256 * width * sum(item.original.front_read_rows for item in self.sides)

    @property
    def temporary_byte_bound(self):
        width = self.source_trace_interval[1] - self.source_trace_interval[0]
        rows = tuple(item.original.front_read_rows for item in self.sides)
        return 128 * width * max(rows) + width * sum(rows) + 65536


@dataclass(frozen=True, slots=True)
class ScopedCarrierExtent:
    plan: ScopedCarrierExtentPlan
    classified_masks_hex: tuple[str, str]
    protected_normal_interval_px: FiniteInterval | None


@dataclass(frozen=True, slots=True)
class ScopedCarrierExtentRead:
    frame_ordinal: int
    anchor_ordinal: int
    plan: ScopedCarrierExtentPlan
    observation: ScopedCarrierExtent

    @property
    def retained_byte_bound(self):
        return 16384 + sum(len(mask) for mask in self.observation.classified_masks_hex)


def scoped_carrier_extent_plan(dimensions, target, assessment, stage):
    measured = assessment.independently_measured_enclosing_edges
    if not measured or stage is None:
        return None
    scope = assessment.registration.scope
    normal, transverse = dimensions
    first, past = max(0, math.ceil(target.minimum - .5)), math.ceil(target.maximum + .5)
    if not 0 <= first < past <= transverse:
        return None
    originals = tuple(read for read in stage.reads if read.front is not None
                      and read.plan.scope_id == scope.scope_id and read.plan.observation_id in measured)
    if (tuple(read.plan.observation_id for read in originals) != measured
            or any(not first <= read.plan.read_box.left < read.plan.read_box.right <= past for read in originals)):
        return None
    sides = tuple(ScopedCarrierSide(read.plan, read.front.channel_direction, read.front.exterior_rgb_bound,
                                    read.front.classified_front_mask_sha256) for read in originals)
    return ScopedCarrierExtentPlan(target, normal, (first, past), sides)


def _wide_front_limit(outside, side, start):
    original = side.original
    left, right = original.read_box.left - start, original.read_box.right - start
    if exterior_mask_digest(outside[:, left:right]) != side.original_classified_front_sha256:
        raise ValueError('scoped carrier read changed the same-source original front pixels')
    if not outside[0].all():
        return None
    connectivity = np.ones((3, 3), dtype=bool)
    material, _ = label(~outside, structure=connectivity)
    ray_components = []
    for ray in original.rays:
        first = math.ceil(ray.position.maximum) + original.gap
        ray_components.append(set(material[first:first + original.window, ray.trace - start]) - {0})
    body = set.intersection(*ray_components)
    if len(body) != 1 or not np.all(np.any(material == next(iter(body)), axis=0)):
        return None
    del material
    exterior, _ = label(outside, structure=connectivity)
    root = exterior == exterior[0, 0]
    del exterior
    significant = ~exterior_without_subresolution_marks(root, original)
    material_rows = np.flatnonzero(significant.any(axis=1))
    return None if not material_rows.size else float(material_rows[0]) - original.gap - .5


def _wide_protection(plan, encoded):
    start, stop = plan.source_trace_interval
    top, bottom = tuple(_wide_front_limit(_unpack(mask, (side.original.front_read_rows, stop - start)), side, start)
                        for mask, side in zip(encoded, plan.sides, strict=True))
    if top is None or bottom is None:
        return None
    upper = plan.source_normal_length - 1 - bottom
    return FiniteInterval(max(-.5, top), min(plan.source_normal_length - .5, upper)) if top < upper else None


def observe_scoped_carrier_extent(pixels, plan):
    start, stop = plan.source_trace_interval
    masks = tuple(_pack(exterior_color_mask(source[:side.original.front_read_rows, start:stop],
                                          side.direction, side.exterior_rgb))
                  for source, side in zip((pixels, pixels[::-1]), plan.sides, strict=True))
    return ScopedCarrierExtent(plan, masks, _wide_protection(plan, masks))


def validate_scoped_carrier_extent(observation, plan):
    if (observation.plan != plan
            or _wide_protection(plan, observation.classified_masks_hex) != observation.protected_normal_interval_px):
        raise ValueError('scoped carrier extent lost its complete original exterior or material span')
