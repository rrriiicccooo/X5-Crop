"""Trace both scanner margins from a registered carrier across neighbouring photos."""

from dataclasses import dataclass

import numpy as np

from ...domain import FiniteInterval
from .model import NATIVE_CODE
from .native_carrier_extent import CarrierExteriorObservation
from .native_photo_material_membership import _unpack


@dataclass(frozen=True, slots=True)
class StripSlot:
    ordinal: int
    trace: FiniteInterval
    original_normal: FiniteInterval
    columns: tuple[int, int]


@dataclass(frozen=True, slots=True)
class StripHeightPlan:
    source_normal_length: int
    source_trace_interval: tuple[int, int]
    scanner_rgb: tuple[int, int, int]
    rail_depths: tuple[int, int]
    gap: int
    slots: tuple[StripSlot, ...]
    composition_work: int
    composition_scratch_bytes: int

    def __post_init__(self):
        start, stop = self.source_trace_interval
        if (not 0 <= start < stop or self.gap <= 0 or min(self.rail_depths) < self.gap
                or sum(self.rail_depths) + 2 * self.gap >= self.source_normal_length
                or any(not 65535 - NATIVE_CODE <= c <= 65535 for c in self.scanner_rgb)
                or min(self.composition_work, self.composition_scratch_bytes) <= 0 or not self.slots
                or any(not (s.ordinal > 0 and start <= s.columns[0] < s.columns[1] <= stop
                        and s.columns[0] <= s.trace.minimum < s.trace.maximum < s.columns[1]
                        and -.5 <= s.original_normal.minimum < s.original_normal.maximum <= self.source_normal_length-.5)
                       for s in self.slots)):
            raise ValueError("invalid shared scanner margin, source or reconstruction reserve")

    @property
    def width(self):
        return self.source_trace_interval[1] - self.source_trace_interval[0]

    @property
    def value_visit_bound(self):
        # Three comparisons, two unions, first change and signed rail checks.
        return self.composition_work + self.width * (10 * sum(self.rail_depths) + 32 * self.gap + 256)

    @property
    def temporary_byte_bound(self):
        return (65536 + self.composition_scratch_bytes + self.width * (
            8 * max(self.rail_depths) + 32 * self.gap + 256) + 2048 * len(self.slots))


@dataclass(frozen=True, slots=True)
class StripHeightObservation:
    first_changes_hex: str
    rail_maxima: tuple[tuple[int, int, int], tuple[int, int, int]]

    def profiles(self, plan):
        encoded = self.first_changes_hex
        if (len(encoded) != 16 * plan.width or bytes.fromhex(encoded).hex() != encoded
                or len(self.rail_maxima) != 2 or any(len(side) != 3 or any(
                    type(c) is not int or not 0 <= c <= reference - 2 * NATIVE_CODE
                    for c, reference in zip(side, plan.scanner_rgb, strict=True)) for side in self.rail_maxima)):
            raise ValueError("strip height lost its continuous signed material rails")
        depths = np.frombuffer(bytes.fromhex(encoded), dtype="<u4").reshape(2, plan.width)
        if any(row.min() < plan.gap or row.max() > rail
               for row, rail in zip(depths, plan.rail_depths, strict=True)):
            raise ValueError("scanner margin left the observed strip")
        return depths


@dataclass(frozen=True, slots=True)
class StripHeightRead:
    frame_ordinal: int
    anchor_ordinal: int
    plan: StripHeightPlan
    observation: StripHeightObservation | None
    applied_frame_ordinals: tuple[int, ...]

    def __post_init__(self):
        slots = tuple(s.ordinal for s in self.plan.slots)
        if (not 0 < self.frame_ordinal == self.anchor_ordinal or self.frame_ordinal in slots
                or not slots or slots != tuple(sorted(set(slots)))
                or self.applied_frame_ordinals != tuple(i for i in slots if i in self.applied_frame_ordinals)
                or self.observation is None and self.applied_frame_ordinals):
            raise ValueError("shared height lost its original carrier or photo identities")
        if self.observation is not None:
            self.observation.profiles(self.plan)

    @property
    def retained_byte_bound(self):
        return 8192 + 2048 * len(self.plan.slots) + 16 * self.plan.width


@dataclass(frozen=True, slots=True)
class StripFrameProtection:
    protected_trace_interval_px: FiniteInterval
    protected_normal_interval_px: FiniteInterval


def strip_reference(observation):
    """Both independently registered ends must belong to the same signed body on both sides."""
    if (not isinstance(observation, CarrierExteriorObservation) or observation.top is None
            or observation.bottom is None):
        return None
    plan = observation.plan
    cells = tuple(sorted({cell for _, cell in plan.external_trace_cells}))
    if len(cells) != 2 or plan.top.kernel_width != plan.bottom.kernel_width:
        return None
    gap = plan.top.kernel_width
    rgb = observation.top.reference_minimum[0]
    depths = []
    for side, record in ((plan.top, observation.top), (plan.bottom, observation.bottom)):
        depth = record.last_signed_transition_row_px + 2 * gap
        if (record.exterior_anchor_cells != cells or depth + gap > side.row_count
                or min(rgb) < 65535 - NATIVE_CODE
                or any(v != rgb for v in (*record.reference_minimum, *record.reference_maximum))):
            return None
        masks = dict(record.body_tile_masks_hex)
        if any(c not in masks or not _unpack(masks[c], (side.row_count, plan.cell_size))[depth:depth+gap].all()
               for c in cells):
            return None
        depths.append(depth)
    if sum(depths) + 2 * gap >= plan.source_normal_length:
        return None
    return rgb, tuple(depths), gap


def observe_strip_height(pixels, plan):
    start, stop = plan.source_trace_interval
    if (pixels.dtype != np.uint16 or pixels.ndim != 3 or pixels.shape[::2] != (plan.source_normal_length, 3)
            or not 0 <= start < stop <= pixels.shape[1]):
        raise ValueError("strip height requires the original oriented RGB16 source")
    changes, maxima = [], []
    for view, depth in zip((pixels, pixels[::-1]), plan.rail_depths, strict=True):
        rail = view[depth:depth+plan.gap, start:stop]
        maximum = tuple(map(int, rail.max(axis=(0, 1))))
        if any(c > reference - 2 * NATIVE_CODE for c, reference in zip(maximum, plan.scanner_rgb, strict=True)):
            return None
        maxima.append(maximum)
        patch = view[:depth+1, start:stop]
        changed = patch[:, :, 0] != plan.scanner_rgb[0]
        for j in (1, 2):
            changed |= patch[:, :, j] != plan.scanner_rgb[j]
        first = changed.argmax(axis=0)
        if first.min() < plan.gap:
            return None
        changes.append(first)
    return StripHeightObservation(np.asarray(changes, dtype="<u4").tobytes().hex(), tuple(maxima))


def strip_protections(plan, observation):
    if observation is None:
        return
    depths = observation.profiles(plan)
    origin = plan.source_trace_interval[0]
    for slot in plan.slots:
        a, b = slot.columns
        top, bottom = map(int, depths[:, a-origin:b-origin].min(axis=1))
        yield slot, StripFrameProtection(slot.trace, FiniteInterval(
            top - plan.gap - .5, plan.source_normal_length - .5 - bottom + plan.gap))
