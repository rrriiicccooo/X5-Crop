"""Continue a measured carrier into the adjacent original photo's protection."""

from dataclasses import dataclass, replace
import math

import numpy as np

from ...domain import FiniteInterval, ObservationId
from .model import BoundaryRole, NATIVE_CODE, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC
from .native_carrier_extent import (
    CarrierExteriorObservation, CarrierExteriorPlan, _side_plan, observe_carrier_extent, validate_carrier_extent,
)
from .native_photo_exterior_front import PhotoExteriorRay, PhotoExteriorRgbProfile, _palette_limits
from .native_photo_material_membership import _unpack


@dataclass(frozen=True, slots=True)
class CarrierColorCalibration:
    observation_id: ObservationId
    rays: tuple[PhotoExteriorRay, ...]
    radius: int
    gap: int
    window: int
    maximum_target_prefix_rows: int

    @property
    def profile_row_count(self):
        return sum(math.floor(ray.position.minimum) - self.gap + self.window for ray in self.rays)

    @property
    def value_visit_bound(self):
        return 32 * (2 * self.radius + 1) * self.profile_row_count


@dataclass(frozen=True, slots=True)
class JoinedCarrierExtentPlan:
    previous: CarrierExteriorPlan
    target: CarrierExteriorPlan
    seam_column: int
    color_calibrations: tuple[CarrierColorCalibration | None, CarrierColorCalibration | None]
    via_frontier: bool = False
    inherited_color_sides: tuple[bool, bool] = (False, False)

    def __post_init__(self):
        start, stop = self.target.source_trace_interval
        prior_start, prior_stop = self.previous.source_trace_interval
        stride = self.target.cell_size
        if (self.previous.measured_sides != (BoundaryRole.TOP, BoundaryRole.BOTTOM)
                or self.previous.source_normal_length != self.target.source_normal_length
                or self.previous.cell_size != stride
                or self.seam_column % stride or not max(start, prior_start) <= self.seam_column
                or self.seam_column + stride > min(stop, prior_stop)
                or any(self.inherited_color_sides) and not self.via_frontier
                or any(inherit and calibration is not None for inherit, calibration in zip(
                    self.inherited_color_sides, self.color_calibrations, strict=True))
                or any(calibration is not None and not 0 < calibration.maximum_target_prefix_rows <= side.row_count
                       for _, side, calibration in self.read_sides)):
            raise ValueError('joined carrier plan left its measured source seam or read bounds')

    @property
    def read_sides(self):
        return tuple((index, side, self.color_calibrations[index]) for index, (role, side) in enumerate((
            (BoundaryRole.TOP, self.target.top), (BoundaryRole.BOTTOM, self.target.bottom),
        )) if role in self.target.measured_sides)

    @property
    def protected_trace_interval_px(self):
        return self.target.protected_trace_interval_px

    @property
    def source_normal_length(self):
        return self.target.source_normal_length

    @property
    def value_visit_bound(self):
        # The connected material labels are already paid. Join the original
        # signed contour bits and compact body columns, and reduce at most
        # one exterior prefix per measured side.
        previous_width = self.previous.source_trace_interval[1] - self.previous.source_trace_interval[0]
        width = self.target.source_trace_interval[1] - self.target.source_trace_interval[0]
        previous_sides = self.previous.side_plans
        body_work = sum(8 * ((previous_width // self.previous.cell_size + self.previous.cell_size
                            + len(self.previous.body_trace_coordinates_px)) * previous_sides[index].row_count
                            + (width // self.target.cell_size + self.target.cell_size) * side.row_count)
                        for index, side, _ in self.read_sides)
        spectral_work = sum(8 * width * calibration.maximum_target_prefix_rows + calibration.value_visit_bound
                            for _, _, calibration in self.read_sides if calibration is not None)
        inherited_work = sum(8 * width * side.row_count for index, side, _ in self.read_sides
                             if self.inherited_color_sides[index])
        return self.target.value_visit_bound + body_work + spectral_work + inherited_work + 8192

    @property
    def temporary_byte_bound(self):
        previous_width = self.previous.source_trace_interval[1] - self.previous.source_trace_interval[0]
        target_width = self.target.source_trace_interval[1] - self.target.source_trace_interval[0]
        masks = 2 * (previous_width // self.previous.cell_size + self.previous.cell_size) * max(
            side.row_count for side in self.previous.side_plans)
        masks += 2 * (target_width // self.target.cell_size + self.target.cell_size) * max(
            side.row_count for side in self.target.side_plans)
        profiles = sum(192 * (calibration.profile_row_count + calibration.maximum_target_prefix_rows)
                       + 32 * (2 * calibration.radius + 1) * max(
                           math.floor(ray.position.minimum) for ray in calibration.rays)
                       for _, _, calibration in self.read_sides if calibration is not None)
        inherited = sum(256 * side.row_count for index, side, _ in self.read_sides if self.inherited_color_sides[index])
        return self.target.temporary_byte_bound + masks + profiles + inherited + 65536


@dataclass(frozen=True, slots=True)
class CarrierExteriorPrefix:
    profiles: tuple[PhotoExteriorRgbProfile, ...]
    minimum_rgb_by_row: tuple[tuple[int, int, int], ...]
    proved_exterior_row_count: int
    exterior_minimum_rgb: tuple[int, int, int] | None


@dataclass(frozen=True, slots=True)
class JoinedCarrierExtent:
    plan: JoinedCarrierExtentPlan
    extent: CarrierExteriorObservation
    prefixes: tuple[CarrierExteriorPrefix | None, CarrierExteriorPrefix | None]

    @property
    def protected_normal_interval_px(self):
        lower, upper = self.extent.protected_normal_interval_px.minimum, self.extent.protected_normal_interval_px.maximum
        top, bottom = self.prefixes
        if top is not None:
            lower = max(lower, top.proved_exterior_row_count - .5)
        if bottom is not None:
            upper = min(upper, self.plan.source_normal_length - bottom.proved_exterior_row_count - .5)
        return FiniteInterval(lower, upper)


@dataclass(frozen=True, slots=True)
class JoinedCarrierExtentRead:
    frame_ordinal: int
    anchor_ordinal: int
    plan: JoinedCarrierExtentPlan
    observation: JoinedCarrierExtent | None

    def __post_init__(self):
        if (self.anchor_ordinal < 1 or self.frame_ordinal != self.anchor_ordinal + 1
                or self.observation is not None and self.observation.plan != self.plan):
            raise ValueError('joined carrier read changed its original preceding photo')

    @property
    def retained_byte_bound(self):
        if self.observation is None:
            return 16384
        prefixes = self.observation.prefixes
        return (16384 + self.observation.extent.retained_byte_bound
                + sum(192 * (len(item.minimum_rgb_by_row)
                    + sum(len(p.outer_rows) + len(p.inner_rows) for p in item.profiles))
                      for item in prefixes if item is not None))


def _calibrations(side, role, registration, earlier, target_side):
    scope = registration.scope
    candidates = tuple(observation for observation in registration.registered.observations
                       if observation.role == role and observation.source_spanning_continuous
                       and observation.independent_support_region_count == 3
                       and observation.physical_line_region is not None
                       and set(observation.transition_ids).issubset(registration.original_transition_ids)
                       and observation.trace_coordinates_px == scope.registered_trace_coordinates_px)
    reverse = role == BoundaryRole.BOTTOM
    query = scope.original_bottom_query if reverse else scope.original_top_query
    normal = earlier.plan.source_normal_length
    radius = (SPEC.local_window_px(query.trace_axis_scale_px_per_mm.maximum) - 1) // 2
    scale = query.boundary_axis_scale_px_per_mm.maximum
    gap, window = SPEC.transition_gap_px(scale), SPEC.broad_material_window_px(scale)
    start, stop = earlier.plan.source_trace_interval
    saved = earlier.bottom if reverse else earlier.top
    if query.query_id != side.query_id or saved is None:
        return ()
    plans = []
    for original in candidates:
        rays = tuple(PhotoExteriorRay(identity, trace,
            FiniteInterval(normal - 1 - position.maximum, normal - 1 - position.minimum) if reverse else position)
            for identity, trace, position in zip(original.transition_ids, original.trace_coordinates_px,
                                                  original.trace_position_intervals_px, strict=True))
        if (rays and start <= rays[0].trace - radius and rays[-1].trace + radius < stop and all(
                math.floor(ray.position.minimum) > gap and math.ceil(ray.position.maximum) + gap < side.row_count
                and math.ceil(ray.position.maximum) + gap + window <= normal for ray in rays)):
            plans.append(CarrierColorCalibration(original.observation_id, rays, radius, gap, window,
                                                 min(saved.first_material_row_px, target_side.row_count)))
    return tuple(plans)


def _calibration(side, role, registration, earlier, target_side):
    plans = _calibrations(side, role, registration, earlier, target_side)
    return plans[0] if len(plans) == 1 else None


def _joined_side_depth(side, query, earlier):
    # Inspect the original exterior through a complete inward window past the
    # preceding measured transition. This only limits what we try to prove.
    # The new contour, not its earlier height, must span the target tiles.
    inward = SPEC.broad_material_window_px(query.boundary_axis_scale_px_per_mm.maximum)
    limit = max(side.reference_row_count + 4 * side.kernel_width + 1,
                earlier.last_signed_transition_row_px + inward + side.kernel_width)
    return replace(side, row_count=min(side.row_count, limit))


def joined_carrier_extent_plan(dimensions, target, normal_span, output_height, scope, neighbor_registration, earlier):
    frontier = earlier if isinstance(earlier, JoinedCarrierExtent) else None
    earlier = frontier.extent if frontier is not None else earlier
    if earlier.top is None or earlier.bottom is None:
        return None
    previous, preceding = earlier.plan, neighbor_registration.scope.domain
    domain = scope.domain
    if (preceding.frame_ordinal + 1 != domain.frame_ordinal
            or any(getattr(preceding, field) != getattr(domain, field) for field in (
                'source_extent', 'width_axis', 'direction', 'role_observation_ids', 'phase_anchor_observation_ids',
                'integer_slot_offset'))
            or domain.direction * (target.center - previous.protected_trace_interval_px.center) <= 0):
        return None
    normal, transverse = dimensions
    stride = previous.cell_size
    first = math.ceil(target.minimum - .5) // stride
    past = math.floor(target.maximum + .5) // stride + 1
    if not 0 <= first <= past - 3 or past * stride > transverse:
        return None
    shift = previous.source_trace_interval[0] // stride
    if frontier is None:
        common = set(earlier.top.exterior_anchor_cells).intersection(earlier.bottom.exterior_anchor_cells)
        inside = tuple((identity, shift + cell) for identity, cell in previous.external_trace_cells
                       if cell in common and first <= shift + cell < past)
    else:
        local_frontier = len(previous.core_trace_cells) - 1 if domain.direction > 0 else 0
        if not (first <= shift + local_frontier < past and all(local_frontier in dict(side.body_tile_masks_hex)
                                                              for side in (earlier.top, earlier.bottom))):
            return None
        inside = ((previous.external_trace_cells[0][0], shift + local_frontier),)
    if len(inside) != 1:
        return None
    identity, seam = inside[0]
    top = _side_plan(scope.original_top_query, normal_span.minimum, normal, reverse=False)
    bottom = _side_plan(scope.original_bottom_query, normal - 1 - normal_span.maximum, normal, reverse=True)
    if (top is None or bottom is None or top.row_count + bottom.row_count > normal
            or (top.kernel_width, bottom.kernel_width) != (previous.top.kernel_width, previous.bottom.kernel_width)):
        return None
    top = _joined_side_depth(top, scope.original_top_query, earlier.top)
    bottom = _joined_side_depth(bottom, scope.original_bottom_query, earlier.bottom)
    target_plan = CarrierExteriorPlan(normal, (first * stride, past * stride), target, stride, tuple(range(past - first)),
                                      ((identity, seam - first),), top, bottom)
    prior = earlier.protected_normal_interval_px
    single_side_heights = (
        (normal_span.maximum - max(normal_span.minimum, prior.minimum), BoundaryRole.TOP),
        (min(normal_span.maximum, prior.maximum) - normal_span.minimum, BoundaryRole.BOTTOM),
    )
    height, role = min(single_side_heights, key=lambda option: option[0])
    if 0 < height <= output_height:
        # The adjacent limit only prioritizes a read. It is never applied to
        # the target. An independently measured opposite side stays required
        # when the target's original protection cannot fit after one read.
        return JoinedCarrierExtentPlan(previous, replace(target_plan, measured_sides=(role,)),
                                       seam * stride, (None, None), via_frontier=frontier is not None)
    if frontier is not None:
        colors = tuple(side is not None and side.exterior_minimum_rgb is not None and side.proved_exterior_row_count > 0
                       for side in frontier.prefixes)
        return JoinedCarrierExtentPlan(previous, target_plan, seam * stride, (None, None), True, colors)
    calibrations = tuple(_calibration(side, role, neighbor_registration, earlier, target_side)
                        for side, target_side, role in zip(previous.side_plans, target_plan.side_plans,
                                                          (BoundaryRole.TOP, BoundaryRole.BOTTOM), strict=True))
    return JoinedCarrierExtentPlan(previous, target_plan, seam * stride, calibrations)


def _signals(whole_plan, side_plan, saved):
    width = whole_plan.source_trace_interval[1] - whole_plan.source_trace_interval[0]
    stride = whole_plan.cell_size
    return _unpack(saved.transition_mask_hex, (side_plan.row_count - 2 * side_plan.kernel_width + 1, width // stride))


def _calibration_hits_body(plan, side, saved, signals, calibration):
    start = plan.source_trace_interval[0]
    stride = plan.cell_size
    donor_columns = dict(saved.trace_body_masks_hex)
    for ray in calibration.rays:
        column = ray.trace - start
        first = max(0, math.floor(ray.position.minimum) - calibration.gap)
        past = min(len(signals), math.ceil(ray.position.maximum) - calibration.gap + 1)
        inner = math.ceil(ray.position.maximum) + calibration.gap
        saved_column = donor_columns.get(ray.trace)
        if (saved_column is None or not signals[first:past, column // stride].any()
                or not _unpack(saved_column, (side.row_count,))[inner:inner + calibration.window].any()):
            return False
    return True


def _matched_support(plan, previous, target):
    if plan.via_frontier != isinstance(previous, JoinedCarrierExtent):
        raise ValueError('joined carrier lost the measured source frontier')
    if plan.via_frontier:
        previous = previous.extent
    if previous is None or previous.plan != plan.previous or target.plan != plan.target:
        raise ValueError('joined carrier changed the original exterior anchor or target')
    start = previous.plan.source_trace_interval[0]
    stride = plan.target.cell_size
    seam = (plan.seam_column - start) // stride
    next_seam = (plan.seam_column - target.plan.source_trace_interval[0]) // stride
    ready = [None, None]
    for index, target_side, calibration in plan.read_sides:
        side = previous.plan.side_plans[index]
        earlier = (previous.top, previous.bottom)[index]
        new = (target.top, target.bottom)[index]
        if new.first_material_row_px + target_side.kernel_width >= target_side.row_count:
            return None
        anchor = _signals(previous.plan, side, earlier)
        signal = _signals(target.plan, target_side, new)
        first_body = dict(earlier.body_tile_masks_hex).get(seam)
        next_body = dict(new.body_tile_masks_hex).get(next_seam)
        if first_body is None or next_body is None:
            return None
        body = _unpack(first_body, (side.row_count, stride))
        continuation = _unpack(next_body, (target_side.row_count, stride))
        response_depth = min(len(anchor), len(signal))
        depth = min(len(body), len(continuation))
        if (not (anchor[:response_depth, seam] & signal[:response_depth, next_seam]).any()
                or not (body[:depth] & continuation[:depth]).any()):
            return None
        if calibration is not None and _calibration_hits_body(previous.plan, side, earlier, anchor, calibration):
            ready[index] = calibration
    return tuple(ready)


def _measure_prefix(pixels, plan, profiles, rgb, stop):
    span = plan.protected_trace_interval_px
    first, past = max(0, math.ceil(span.minimum - .5)), math.floor(span.maximum + .5) + 1
    minima = np.min(pixels[:stop, first:past], axis=1)
    return CarrierExteriorPrefix(profiles, tuple(map(tuple, minima.tolist())), _rows_with_exterior_rgb(rgb, minima), rgb)


def _measure_color_profiles(pixels, calibration):
    profiles = []
    for ray in calibration.rays:
        outer = math.floor(ray.position.minimum) - calibration.gap
        inner = math.ceil(ray.position.maximum) + calibration.gap
        trace = slice(ray.trace - calibration.radius, ray.trace + calibration.radius + 1)
        outer_samples = np.median(pixels[:outer, trace], axis=1).astype(int)
        inner_samples = np.median(pixels[inner:inner + calibration.window, trace], axis=1).astype(int)
        profiles.append(PhotoExteriorRgbProfile(tuple(map(tuple, outer_samples.tolist())),
                                               tuple(map(tuple, inner_samples.tolist()))))
    return tuple(profiles)


def _exterior_row_count(profiles, minima):
    return _rows_with_exterior_rgb(_exterior_rgb(profiles), minima)


def _exterior_rgb(profiles):
    palette = _palette_limits(profiles)
    return None if palette is None or palette[0] != 1 else tuple(map(int, palette[1]))


def _rows_with_exterior_rgb(rgb, minima):
    if rgb is None:
        return 0
    threshold = np.asarray(rgb, dtype=np.int32) - NATIVE_CODE
    exterior = np.all(np.asarray(minima).reshape(-1, 3) >= threshold, axis=1)
    failures = np.flatnonzero(~exterior)
    return int(failures[0]) if failures.size else len(exterior)


def observe_joined_carrier_extent(pixels, plan, *, prior):
    target = observe_carrier_extent(pixels, plan.target)
    if target is None:
        return None
    calibrations = _matched_support(plan, prior, target)
    if calibrations is None:
        return None
    prefixes = []
    for index, (source, calibration, side) in enumerate(zip((pixels, pixels[::-1]), calibrations,
                                                            (target.top, target.bottom), strict=True)):
        if plan.inherited_color_sides[index]:
            rgb = prior.prefixes[index].exterior_minimum_rgb
            prefixes.append(_measure_prefix(source, plan, (), rgb, side.first_material_row_px))
        elif calibration is not None:
            profiles = _measure_color_profiles(source, calibration)
            stop = min(side.first_material_row_px, calibration.maximum_target_prefix_rows)
            prefixes.append(_measure_prefix(source, plan, profiles, _exterior_rgb(profiles), stop))
        else:
            prefixes.append(None)
    return JoinedCarrierExtent(plan, target, tuple(prefixes))


def validate_joined_carrier_extent(observation, plan, *, prior):
    if observation.plan != plan:
        raise ValueError('joined carrier extent changed its original plan')
    target = observation.extent
    validate_carrier_extent(target, plan.target)
    calibrations = _matched_support(plan, prior, target)
    if calibrations is None:
        raise ValueError('joined carrier exterior lost its measured seam')
    for index, (prefix, calibration, side) in enumerate(zip(observation.prefixes, calibrations,
                                                            (target.top, target.bottom), strict=True)):
        inherited = plan.inherited_color_sides[index]
        if (prefix is None) != (calibration is None and not inherited):
            raise ValueError('joined carrier altered its original color calibration')
        if prefix is None:
            continue
        lengths = () if inherited else tuple((math.floor(ray.position.minimum) - calibration.gap, calibration.window)
                                             for ray in calibration.rays)
        rgb = prior.prefixes[index].exterior_minimum_rgb if inherited else _exterior_rgb(prefix.profiles)
        stop = side.first_material_row_px if inherited else min(side.first_material_row_px, calibration.maximum_target_prefix_rows)
        if (tuple((len(profile.outer_rows), len(profile.inner_rows)) for profile in prefix.profiles) != lengths
                or len(prefix.minimum_rgb_by_row) != stop or prefix.exterior_minimum_rgb != rgb
                or any(len(row) != 3 or any(type(code) is not int or not 0 <= code <= 65535 for code in row)
                       for rows in (prefix.minimum_rgb_by_row, *(rows for profile in prefix.profiles
                           for rows in (profile.outer_rows, profile.inner_rows))) for row in rows)
                or prefix.proved_exterior_row_count != _rows_with_exterior_rgb(rgb, prefix.minimum_rgb_by_row)):
            raise ValueError('joined carrier omitted original RGB source samples')
