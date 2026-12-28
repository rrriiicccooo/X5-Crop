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


def _target_trace_interval(interval):
    return max(0, math.ceil(interval.minimum - .5)), math.ceil(interval.maximum + .5)


@dataclass(frozen=True, slots=True)
class ScopedCarrierSide:
    original: PhotoExteriorPlan
    direction: int
    exterior_rgb: tuple[int, int, int]
    original_classified_front_sha256: str


@dataclass(frozen=True, slots=True)
class HeightContinuation:
    """Cost of rebuilding all interpretations after the original budget passed."""
    original_normal: FiniteInterval
    composition_work: int
    composition_scratch_bytes: int


def continued_height_trace(span, size, prior):
    # The whole window can move to either end of the mandatory width.
    # Retain the original front kernel even at the outermost legal column.
    extra = math.ceil(size.maximum_width_px - span.width) + max(side.original.gap for side in prior.plan.sides)
    return FiniteInterval(span.minimum - extra, span.maximum + extra)


@dataclass(frozen=True, slots=True)
class ScopedCarrierExtentPlan:
    protected_trace_interval_px: FiniteInterval
    source_normal_length: int
    source_trace_interval: tuple[int, int]
    sides: tuple[ScopedCarrierSide, ScopedCarrierSide]
    previous_body_column: int | None = None
    preserve_all_non_exterior: bool = False
    height_continuation: HeightContinuation | None = None

    def __post_init__(self):
        first, past = self.source_trace_interval
        originals = tuple(side.original for side in self.sides)
        target_first, target_past = _target_trace_interval(self.protected_trace_interval_px)
        joint = self.previous_body_column
        if joint is not None and (type(joint) is not int or joint < 0):
            raise ValueError('carrier continuation requires a source column')
        height = self.height_continuation
        if height is not None and (joint is None or not self.preserve_all_non_exterior
                or not -.5 <= height.original_normal.minimum < height.original_normal.maximum <= self.source_normal_length-.5
                or min(height.composition_work, height.composition_scratch_bytes) <= 0):
            raise ValueError("height continuation requires both original fronts and a full reconstruction reserve")
        expected = (target_first, target_past) if joint is None else (
            min(target_first, joint), max(target_past, joint + 1))
        if (tuple(item.role for item in originals) != (BoundaryRole.TOP, BoundaryRole.BOTTOM)
                or len({(item.source_id, item.scope_id) for item in originals}) != 1
                or any(item.source_normal_length != self.source_normal_length
                    or not 0 < item.front_read_rows <= item.read_box.height for item in originals)
                or not 0 <= target_first < target_past or (first, past) != expected
                or (joint is None and any(not first <= item.read_box.left < item.read_box.right <= past
                                         for item in originals))):
            raise ValueError('scoped carrier depth or width changed its original fronts')

    @property
    def value_visit_bound(self):
        width = self.source_trace_interval[1] - self.source_trace_interval[0]
        per_site = 128 if self.preserve_all_non_exterior else 256
        work = self.height_continuation.composition_work if self.height_continuation else 0
        return work + per_site * width * sum(item.original.front_read_rows for item in self.sides)

    @property
    def temporary_byte_bound(self):
        width = self.source_trace_interval[1] - self.source_trace_interval[0]
        rows = tuple(item.original.front_read_rows for item in self.sides)
        scratch = self.height_continuation.composition_scratch_bytes if self.height_continuation else 0
        return scratch + 128 * width * max(rows) + width * sum(rows) + 65536


@dataclass(frozen=True, slots=True)
class ScopedCarrierExtent:
    plan: ScopedCarrierExtentPlan
    classified_masks_hex: tuple[str, str]
    protected_normal_interval_px: FiniteInterval | None
    body_column_masks_hex: tuple[tuple[str, str], tuple[str, str]] | None = None


@dataclass(frozen=True, slots=True)
class ScopedCarrierExtentRead:
    frame_ordinal: int
    anchor_ordinal: int
    plan: ScopedCarrierExtentPlan
    observation: ScopedCarrierExtent

    def __post_init__(self):
        offset = int(self.plan.previous_body_column is not None)
        if (self.anchor_ordinal < 1 or self.frame_ordinal < 1
                or abs(self.frame_ordinal - self.anchor_ordinal) != offset or self.observation.plan != self.plan):
            raise ValueError('scoped carrier read changed its original Frame or adjacent body')

    @property
    def retained_byte_bound(self):
        columns = self.observation.body_column_masks_hex
        return (16384 + sum(len(mask) for mask in self.observation.classified_masks_hex)
                + (0 if columns is None else sum(len(mask) for side in columns for mask in side)))


def scoped_carrier_extent_plan(dimensions, target, assessment, stage, *, neighbor=None, prior=None):
    if (neighbor is None) != (prior is None):
        raise ValueError('a carrier continuation requires its paid neighboring body')
    anchor = assessment if neighbor is None else neighbor
    scope = anchor.registration.scope
    target_domain, anchor_domain = assessment.registration.scope.domain, scope.domain
    if neighbor is not None and (
            abs(anchor_domain.frame_ordinal - target_domain.frame_ordinal) != 1
            or (anchor_domain.source_extent, anchor_domain.width_axis, anchor_domain.direction,
                anchor_domain.role_observation_ids, anchor_domain.phase_anchor_observation_ids, anchor_domain.integer_slot_offset)
               != (target_domain.source_extent, target_domain.width_axis, target_domain.direction,
                   target_domain.role_observation_ids, target_domain.phase_anchor_observation_ids, target_domain.integer_slot_offset)):
        return None
    normal, transverse = dimensions
    first, past = _target_trace_interval(target)
    if not 0 <= first < past <= transverse:
        return None
    if prior is not None and prior.plan.previous_body_column is not None:
        # Its original calibrated fronts have already been replayed through
        # the previous source column. The new column must match that body.
        sides = prior.plan.sides
    else:
        measured = anchor.independently_measured_enclosing_edges
        if not measured or stage is None:
            return None
        originals = tuple(read for read in stage.reads if read.front is not None
                          and read.plan.scope_id == scope.scope_id and read.plan.observation_id in measured)
        if tuple(read.plan.observation_id for read in originals) != measured:
            return None
        if neighbor is None and any(not first <= read.plan.read_box.left < read.plan.read_box.right <= past for read in originals):
            return None
        sides = tuple(ScopedCarrierSide(read.plan, read.front.channel_direction, read.front.exterior_rgb_bound,
                                        read.front.classified_front_mask_sha256) for read in originals)
    joint = None
    if prior is not None:
        previous_first, previous_past = prior.plan.source_trace_interval
        if prior.plan.sides != sides or prior.body_column_masks_hex is None:
            return None
        joint = previous_first if first + past < previous_first + previous_past else previous_past - 1
        first, past = min(first, joint), max(past, joint + 1)
        if previous_past - previous_first > past - first:
            return None
    return ScopedCarrierExtentPlan(target, normal, (first, past), sides, joint)


def _wide_front_limit(outside, side, start, target, joint=None, *, preserve_all=False):
    original = side.original
    if joint is None:
        left, right = original.read_box.left - start, original.read_box.right - start
        if exterior_mask_digest(outside[:, left:right]) != side.original_classified_front_sha256:
            raise ValueError('scoped carrier read changed the same-source original front pixels')
    if not outside[0].all():
        return None
    connectivity = np.ones((3, 3), dtype=bool)
    material, _ = label(~outside, structure=connectivity)
    if joint is None:
        ray_components = []
        for ray in original.rays:
            first = math.ceil(ray.position.maximum) + original.gap
            ray_components.append(set(material[first:first + original.window, ray.trace - start]) - {0})
        body = set.intersection(*ray_components)
    else:
        column, mask = joint
        hits = material[:, column][mask]
        if not hits.size or np.any(hits == 0):
            return None
        body = set(hits)
    if len(body) != 1 or not np.all(np.any(material == next(iter(body)), axis=0)):
        return None
    (identity,) = body
    body_columns = tuple(_pack(material[:, col] == identity) for col in (0, -1))
    del material
    if preserve_all:
        # Each all-exterior row before the first differing pixel connects to
        # the TIFF edge in its own column. Keep even isolated differences.
        material_rows = np.flatnonzero(~outside[:, target].all(axis=1))
    else:
        exterior, _ = label(outside, structure=connectivity)
        root = exterior == exterior[0, 0]
        del exterior
        significant = ~exterior_without_subresolution_marks(root, original)
        material_rows = np.flatnonzero(significant[:, target].any(axis=1))
    if not material_rows.size:
        return None
    return float(material_rows[0]) - original.gap - .5, body_columns


def _wide_protection(plan, masks, prior=None):
    start, _ = plan.source_trace_interval
    first, past = _target_trace_interval(plan.protected_trace_interval_px)
    target = slice(first - start, past - start)
    joints = (None, None)
    if prior is not None:
        column = plan.previous_body_column
        end_index = int(column != prior.plan.source_trace_interval[0])
        joints = tuple((column - start, _unpack(saved[end_index], (side.original.front_read_rows,)))
                       for saved, side in zip(prior.body_column_masks_hex, plan.sides, strict=True))
    top, bottom = tuple(_wide_front_limit(mask, side, start, target, joint, preserve_all=plan.preserve_all_non_exterior)
                        for mask, side, joint in zip(masks, plan.sides, joints, strict=True))
    if top is None or bottom is None:
        return None, None
    upper = plan.source_normal_length - 1 - bottom[0]
    if top[0] >= upper:
        return None, None
    return FiniteInterval(max(-.5, top[0]), min(plan.source_normal_length - .5, upper)), (top[1], bottom[1])


def _carrier_overlap(plan, prior):
    start, stop = plan.source_trace_interval
    earlier, earlier_stop = prior.plan.source_trace_interval
    first, past = max(start, earlier), min(stop, earlier_stop)
    if (prior.plan.sides != plan.sides or prior.protected_normal_interval_px is None or prior.body_column_masks_hex is None
            or earlier_stop - earlier > stop - start or first >= past
            or plan.previous_body_column not in (earlier, earlier_stop - 1)
            or not first <= plan.previous_body_column < past):
        raise ValueError('carrier continuation borrowed incompatible original source measurements')
    return first, past


def _scoped_carrier_mask(source, side, start, stop, reuse):
    depth = side.original.front_read_rows
    samples = source[:depth]
    if reuse is None:
        return exterior_color_mask(samples[:, start:stop], side.direction, side.exterior_rgb)
    first, past, earlier, earlier_stop, mask = reuse
    inside = _unpack(mask, (depth, earlier_stop - earlier))[:, first - earlier:past - earlier]
    return np.concatenate((exterior_color_mask(samples[:, start:first], side.direction, side.exterior_rgb), inside,
                           exterior_color_mask(samples[:, past:stop], side.direction, side.exterior_rgb)), axis=1)


def observe_scoped_carrier_extent(pixels, plan, *, prior=None):
    start, stop = plan.source_trace_interval
    if (prior is None) != (plan.previous_body_column is None):
        raise ValueError('carrier continuation lost its previous body')
    shared = (None, None)
    if prior is not None:
        first, past = _carrier_overlap(plan, prior)
        shared = tuple((first, past, *prior.plan.source_trace_interval, encoded)
                       for encoded in prior.classified_masks_hex)
    masks = tuple(_scoped_carrier_mask(source, side, start, stop, reuse)
        for source, side, reuse in zip((pixels, pixels[::-1]), plan.sides, shared, strict=True))
    protection, columns = _wide_protection(plan, masks, prior)
    return ScopedCarrierExtent(plan, tuple(_pack(mask) for mask in masks), protection, columns)


def validate_scoped_carrier_extent(observation, plan, *, prior=None):
    if (prior is None) != (plan.previous_body_column is None):
        raise ValueError('carrier continuation lost its previous body')
    start, stop = plan.source_trace_interval
    masks = tuple(_unpack(mask, (side.original.front_read_rows, stop - start))
                  for mask, side in zip(observation.classified_masks_hex, plan.sides, strict=True))
    if prior is not None:
        first, past = _carrier_overlap(plan, prior)
        earlier, earlier_stop = prior.plan.source_trace_interval
        for current, previous, side in zip(masks, prior.classified_masks_hex, plan.sides, strict=True):
            original = _unpack(previous, (side.original.front_read_rows, earlier_stop - earlier))
            if not np.array_equal(current[:, first-start:past-start], original[:, first-earlier:past-earlier]):
                raise ValueError('carrier continuation changed a previously measured source pixel')
    if (observation.plan != plan or _wide_protection(plan, masks, prior) != (
            observation.protected_normal_interval_px, observation.body_column_masks_hex)):
        raise ValueError('scoped carrier extent lost its complete original exterior or material span')
