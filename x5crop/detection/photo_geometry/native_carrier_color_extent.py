"""Verify an exterior prefix on a paid carrier without revisiting its contour."""

from dataclasses import dataclass
import math

import numpy as np

from ...domain import FiniteInterval
from .model import BoundaryRole
from .native_carrier_extent import CarrierExteriorPlan
from .native_joined_carrier_extent import (
    CarrierColorCalibration, _calibrations, _calibration_hits_body, _exterior_rgb, _measure_color_profiles,
    _rows_with_exterior_rgb, _signals,
)
from .native_photo_exterior_front import PhotoExteriorRgbProfile


@dataclass(frozen=True, slots=True)
class CarrierColorExtentPlan:
    carrier: CarrierExteriorPlan
    sides: tuple[tuple[CarrierColorCalibration, ...], tuple[CarrierColorCalibration, ...]]

    def __post_init__(self):
        if (self.carrier.measured_sides != (BoundaryRole.TOP, BoundaryRole.BOTTOM) or not any(self.sides)
                or any(len({candidate.maximum_target_prefix_rows for candidate in side}) > 1 for side in self.sides)):
            raise ValueError('carrier color extent requires one measured depth per original side')

    @property
    def width(self):
        span = self.carrier.protected_trace_interval_px
        return math.floor(span.maximum + .5) + 1 - max(0, math.ceil(span.minimum - .5))

    @property
    def value_visit_bound(self):
        first, past = self.carrier.source_trace_interval
        tiles = (past - first) // self.carrier.cell_size
        return 16384 + sum(8 * self.width * side[0].maximum_target_prefix_rows
                          + 8 * measured.row_count * (tiles + sum(len(candidate.rays) for candidate in side))
                          + sum(candidate.value_visit_bound for candidate in side)
                          for side, measured in zip(self.sides, self.carrier.side_plans, strict=True) if side)

    @property
    def temporary_byte_bound(self):
        first, past = self.carrier.source_trace_interval
        mask = (past - first) // self.carrier.cell_size * max(side.row_count for side in self.carrier.side_plans)
        return 65536 + 2 * mask + sum(256 * side[0].maximum_target_prefix_rows + sum(
            192 * candidate.profile_row_count + 32 * (2 * candidate.radius + 1) * max(
                math.floor(ray.position.minimum) for ray in candidate.rays)
            for candidate in side) for side in self.sides if side)


@dataclass(frozen=True, slots=True)
class CarrierColorExtentSide:
    profiles: tuple[tuple[PhotoExteriorRgbProfile, ...] | None, ...]
    minimum_rgb_by_row: tuple[tuple[int, int, int], ...]


@dataclass(frozen=True, slots=True)
class CarrierColorExtentRead:
    frame_ordinal: int
    anchor_ordinal: int
    plan: CarrierColorExtentPlan
    observation: tuple[CarrierColorExtentSide | None, CarrierColorExtentSide | None]

    def __post_init__(self):
        if self.frame_ordinal < 1 or self.anchor_ordinal != self.frame_ordinal:
            raise ValueError('carrier color extent requires its own original frame')

    @property
    def retained_byte_bound(self):
        return 16384 + sum(192 * (len(side.minimum_rgb_by_row) + sum(
            len(profile.outer_rows) + len(profile.inner_rows) for group in side.profiles if group is not None
            for profile in group)) for side in self.observation if side is not None)


@dataclass(frozen=True, slots=True)
class ColorBoundCarrierExtent:
    plan: CarrierExteriorPlan
    protected_normal_interval_px: FiniteInterval


def carrier_color_extent_plan(registration, paid, output_height):
    if paid.top is None or paid.bottom is None:
        return None
    excess = paid.protected_normal_interval_px.width - output_height
    if not 0 < excess <= paid.plan.top.kernel_width + paid.plan.bottom.kernel_width:
        return None
    sides = []
    recovery = 0
    for role, side, saved in zip((BoundaryRole.TOP, BoundaryRole.BOTTOM), paid.plan.side_plans,
                                 (paid.top, paid.bottom), strict=True):
        candidates = _calibrations(side, role, registration, paid, side)
        sides.append(candidates)
        recovery += side.kernel_width if candidates else 0
    return CarrierColorExtentPlan(paid.plan, tuple(sides)) if recovery >= excess else None


def _eligible_calibration_rows(plan, paid):
    if paid is None or paid.plan != plan.carrier:
        raise ValueError('carrier color extent changed the original paid enclosure')
    ready = []
    for side, measured, saved in zip(plan.sides, paid.plan.side_plans, (paid.top, paid.bottom), strict=True):
        if side:
            signals = _signals(paid.plan, measured, saved)
            ready.append(tuple(_calibration_hits_body(paid.plan, measured, saved, signals, candidate)
                               for candidate in side))
        else:
            ready.append(())
    return tuple(ready)


def observe_carrier_color_extent(pixels, plan, *, prior):
    span = plan.carrier.protected_trace_interval_px
    first = max(0, math.ceil(span.minimum - .5))
    past = first + plan.width
    rows = []
    for source, side, eligible in zip((pixels, pixels[::-1]), plan.sides, _eligible_calibration_rows(plan, prior), strict=True):
        if not side:
            rows.append(None)
            continue
        profiles = tuple(_measure_color_profiles(source, candidate) if allowed else None
                         for candidate, allowed in zip(side, eligible, strict=True))
        minimum = (() if not any(eligible) else tuple(map(tuple,
            np.min(source[:side[0].maximum_target_prefix_rows, first:past], axis=1).tolist())))
        rows.append(CarrierColorExtentSide(profiles, minimum))
    return tuple(rows)


def carrier_color_bound(observation, plan, paid):
    if paid.plan != plan.carrier:
        raise ValueError('carrier color extent changed the original paid enclosure')
    lower, upper = paid.protected_normal_interval_px.minimum, paid.protected_normal_interval_px.maximum
    limits = []
    for record in observation:
        if record is None:
            limits.append(0)
            continue
        exterior_colors = tuple(rgb for profiles in record.profiles if profiles is not None
                                and (rgb := _exterior_rgb(profiles)) is not None)
        limits.append(min((_rows_with_exterior_rgb(rgb, record.minimum_rgb_by_row) for rgb in exterior_colors),
                          default=0))
    normal = FiniteInterval(max(lower, limits[0] - .5), min(upper, paid.plan.source_normal_length - limits[1] - .5))
    return ColorBoundCarrierExtent(paid.plan, normal) if normal.width < upper - lower else None


def validate_carrier_color_extent(observation, plan, *, prior):
    for record, side, eligible in zip(observation, plan.sides, _eligible_calibration_rows(plan, prior), strict=True):
        if (record is None) != (not side):
            raise ValueError('carrier color extent changed its original calibration set')
        if record is None:
            continue
        rows = side[0].maximum_target_prefix_rows if any(eligible) else 0
        if len(record.minimum_rgb_by_row) != rows:
            raise ValueError('carrier color extent changed the measured prefix depth')
        for profiles, candidate, allowed in zip(record.profiles, side, eligible, strict=True):
            if (profiles is not None) != allowed:
                raise ValueError('carrier color extent lost its measured material connection')
            if profiles is None:
                continue
            expected = tuple((math.floor(ray.position.minimum) - candidate.gap, candidate.window) for ray in candidate.rays)
            if tuple((len(profile.outer_rows), len(profile.inner_rows)) for profile in profiles) != expected:
                raise ValueError('carrier color extent changed the original profile coverage')
        if any(len(row) != 3 or any(type(code) is not int or not 0 <= code <= 65535 for code in row)
               for seq in (record.minimum_rgb_by_row, *(rows for group in record.profiles if group is not None for profile in group
                       for rows in (profile.outer_rows, profile.inner_rows))) for row in seq):
            raise ValueError('carrier color extent changed its original RGB samples')
