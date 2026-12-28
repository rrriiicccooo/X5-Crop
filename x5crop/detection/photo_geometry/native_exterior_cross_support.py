"""Observe a continuous exterior transition in the original short-axis pixels."""

from dataclasses import dataclass, replace
import math

import numpy as np
from scipy.ndimage import label

from ...domain import FiniteInterval, ObservationId, WorkspaceExtent
from ..robust_statistics import twice_native_rgb_medians
from .native_dark_carrier import (
    DarkCarrierPlan, DarkCarrierRead, dark_carrier_plan, observe_dark_carrier, validate_dark_carrier,
)
from .native_carrier_extent import (
    CarrierExteriorObservation, CarrierExteriorPlan, CarrierExteriorRead, carrier_exterior_plan, observe_carrier_extent,
    validate_carrier_extent,
)
from .native_carrier_color_extent import (
    CarrierColorExtentPlan, CarrierColorExtentRead, carrier_color_bound, carrier_color_extent_plan,
    observe_carrier_color_extent, validate_carrier_color_extent,
)
from .model import (
    NATIVE_CODE,
    PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC,
    BoundaryAxis,
    BoundaryRole,
    spatial_support_region_index,
)
from .native_joined_carrier_extent import (
    JoinedCarrierExtentPlan, JoinedCarrierExtentRead, _joined_side_depth, joined_carrier_extent_plan,
    observe_joined_carrier_extent, validate_joined_carrier_extent,
)
from .native_photo_material_membership import _pack, _unpack
from .native_strip_height import StripHeightPlan, StripHeightRead, observe_strip_height
from .native_partition_exterior import (
    PartitionExteriorObservation, PartitionExteriorPlan, PartitionExteriorRead, contact_anchored_exterior_plan,
    divider_anchored_exterior_plan, observe_partition_exterior, partition_exterior_plan,
    validate_partition_exterior_observation,
)
from .native_optical_exterior import (
    OpticalExteriorPlan, OpticalExteriorRead, observe_optical_exterior, optical_exterior_plan,
    optical_frame_protection, validate_optical_exterior,
)
from .native_scoped_carrier_extent import (
    ScopedCarrierExtent, ScopedCarrierExtentPlan, ScopedCarrierExtentRead, observe_scoped_carrier_extent,
    scoped_carrier_extent_plan, validate_scoped_carrier_extent,
)
from .output_model import OutputBoundaryUse
from .robust_line_fit import physical_line_region


@dataclass(frozen=True, slots=True)
class ExteriorCrossAnchor:
    observation_id: ObservationId
    trace_px: int
    aperture_interval_px: FiniteInterval
    region: int


@dataclass(frozen=True, slots=True)
class ExteriorCrossPlan:
    protected_trace_interval_px: FiniteInterval
    source_trace_interval: tuple[int, int]
    source_normal_interval: tuple[int, int]
    cell_size: int
    flank_size: int
    exterior_reference_start_px: int
    anchors: tuple[ExteriorCrossAnchor, ...]
    complete_rail: bool = False

    @property
    def sites(self):
        start, stop = self.source_trace_interval
        first, last = self.source_normal_interval
        return (stop - start) * (last - first)

    @property
    def value_visit_bound(self):
        cells = (self.source_trace_interval[1] - self.source_trace_interval[0]) // self.cell_size
        return 128 * self.sites + 32 * (cells + 1)**2

    @property
    def temporary_byte_bound(self):
        trace_count = self.source_trace_interval[1] - self.source_trace_interval[0]
        normal_count = self.source_normal_interval[1] - self.source_normal_interval[0]
        tile_count = trace_count // self.cell_size
        # Bound the raw material mask, tile contrasts and labels, one dense
        # contrast stripe, and the serialized native witnesses while they coexist.
        return (20 * self.sites + 144 * tile_count * normal_count
                + 128 * self.cell_size * normal_count + 768 * (trace_count + tile_count) + 32768)


@dataclass(frozen=True, slots=True)
class ExteriorCrossObservation:
    plan: ExteriorCrossPlan
    first_cell: int
    observed_interval_by_cell: tuple[tuple[int, int], ...]
    participating_anchors: tuple[ExteriorCrossAnchor, ...]
    transition_mask_hex: str
    reference_minimum: tuple[tuple[float, float, float], ...]
    reference_maximum: tuple[tuple[float, float, float], ...]
    outward_minimum: tuple[tuple[float, float, float], ...]
    outward_maximum: tuple[tuple[float, float, float], ...]
    native_reference_minimum: tuple[tuple[float, float, float], ...]
    native_reference_maximum: tuple[tuple[float, float, float], ...]
    outward_incompatible_mask_hex: str
    dense_signed_witnesses: tuple[tuple[int, tuple[float, float, float]], ...]
    outward_prefix_rows: int = 0

    @property
    def outer_limit_px(self):
        # Include the complete original response and the original outward
        # flank. The component's representative coordinate is never a limit.
        last = max(stop for _, stop in self.observed_interval_by_cell)
        return last + max(2 * self.plan.flank_size, self.plan.flank_size + self.outward_prefix_rows) + .5

    @property
    def retained_byte_bound(self):
        return (8192 + len(self.transition_mask_hex) + len(self.outward_incompatible_mask_hex)
                + 128 * len(self.observed_interval_by_cell) + 1024 * len(self.reference_minimum)
                + 512 * len(self.dense_signed_witnesses))


@dataclass(frozen=True, slots=True)
class ExteriorCrossRead:
    frame_ordinal: int
    anchor_ordinal: int
    plan: ExteriorCrossPlan
    observation: ExteriorCrossObservation | None

    @property
    def retained_byte_bound(self):
        return 8192 + 512*len(self.plan.anchors) + (
            0 if self.observation is None else self.observation.retained_byte_bound)


@dataclass(frozen=True, slots=True)
class ExteriorCrossStage:
    source_id: str
    source_extent: WorkspaceExtent
    maximum_value_visits: int
    maximum_temporary_bytes: int
    prior_live_bytes: int
    reads: tuple[ExteriorCrossRead | CarrierExteriorRead | ScopedCarrierExtentRead | JoinedCarrierExtentRead
                 | CarrierColorExtentRead | PartitionExteriorRead | OpticalExteriorRead | DarkCarrierRead
                 | StripHeightRead, ...]
    applied_frame_ordinals: tuple[int, ...]
    reused_carrier_frame_ordinals: tuple[int, ...] = ()

    @property
    def value_visit_bound(self):
        return sum(item.plan.value_visit_bound for item in self.reads)

    @property
    def retained_byte_bound(self):
        return 4096 + sum(item.retained_byte_bound for item in self.reads)

    @property
    def source_peak_byte_bound(self):
        retained = peak = 4096
        for item in self.reads:
            peak = max(peak, retained + item.plan.temporary_byte_bound)
            retained += item.retained_byte_bound
        return self.prior_live_bytes + max(peak, retained)

    def __post_init__(self):
        optical = tuple(item for item in self.reads if isinstance(item, OpticalExteriorRead))
        strips = tuple(item for item in self.reads if isinstance(item, StripHeightRead))
        if (not self.source_id or not isinstance(self.source_extent, WorkspaceExtent)
                or not (self.reads or self.reused_carrier_frame_ordinals)
                or not 0 <= self.value_visit_bound <= self.maximum_value_visits
                or not 0 <= self.prior_live_bytes < self.source_peak_byte_bound <= self.maximum_temporary_bytes
                or len({(item.frame_ordinal, item.anchor_ordinal, item.plan)
                        for item in self.reads}) != len(self.reads)
                or self.applied_frame_ordinals != tuple(sorted(set(self.applied_frame_ordinals)))
                or len(strips) > 1 or strips and (
                    strips[0] is not self.reads[-1] or strips[0].anchor_ordinal not in self.applied_frame_ordinals
                    or not set(strips[0].applied_frame_ordinals).issubset(self.applied_frame_ordinals))
                or len(optical) > 1 or optical and (
                    optical[0] is not self.reads[-1] or optical[0].plan.source_id != self.source_id
                    or not set(optical[0].applied_frame_ordinals).issubset(self.applied_frame_ordinals))
                or self.reused_carrier_frame_ordinals != tuple(sorted(set(self.reused_carrier_frame_ordinals)))
                or not set(self.reused_carrier_frame_ordinals).issubset(self.applied_frame_ordinals)
                or any(item.frame_ordinal in self.reused_carrier_frame_ordinals for item in self.reads)
                or any(ordinal not in self.reused_carrier_frame_ordinals
                       and not any((ordinal in item.applied_frame_ordinals if isinstance(item, (OpticalExteriorRead, StripHeightRead))
                                    else item.frame_ordinal == ordinal) and item.observation is not None
                                   and (not isinstance(item, ScopedCarrierExtentRead)
                                        or item.observation.protected_normal_interval_px is not None)
                                   for item in self.reads)
                       for ordinal in self.applied_frame_ordinals)):
            raise ValueError("exterior measurements lost their original source and work")


def _expanded_aperture_interval(binding, trace, interval, stride):
    region = binding.effective_physical_line_region
    projected = tuple(region.project(x) for x in (trace-stride+.5, trace+stride-.5))
    return FiniteInterval(min(interval.minimum, *(part.minimum for part in projected)),
                          max(interval.maximum, *(part.maximum for part in projected)))


def exterior_cross_plan(dimensions, protected_span, prior_protected_outer_px, binding, scope, *, complete_rail=False):
    direct_lattice = scope.registered_trace_coordinates_px
    normal_scale = scope.original_bottom_query.boundary_axis_scale_px_per_mm.maximum
    trace_scale = scope.original_bottom_query.trace_axis_scale_px_per_mm.maximum
    stride = SPEC.local_window_px(trace_scale)
    window = (SPEC.local_window_px(normal_scale) + 1) // 2
    interior = scope.domain.common_interior_px
    anchors = tuple(
        ExteriorCrossAnchor(binding.observation_id, trace, _expanded_aperture_interval(binding,trace,interval,stride),
                            spatial_support_region_index(direct_lattice, trace))
        for trace, interval in zip(binding.effective_trace_coordinates_px,
                                   binding.effective_trace_position_intervals_px, strict=True)
        if trace in direct_lattice and interior.minimum <= trace-stride and trace+stride <= interior.maximum
    )
    if len({item.region for item in anchors}) < 2:
        return None
    length, width = dimensions
    low = min(protected_span.minimum, min(item.trace_px for item in anchors)) - stride
    high = max(protected_span.maximum, max(item.trace_px for item in anchors)) + stride
    start = max(0, math.floor(low / stride) * stride)
    stop = min(width // stride * stride, math.ceil(high / stride) * stride)
    first = max(0, math.floor(min(item.aperture_interval_px.maximum for item in anchors)) - window)
    if complete_rail:
        first = min(first, max(0, math.floor(min(
            part.minimum for part in scope.original_bottom_query.search_intervals_px)) - window))
    last = length
    reference = math.ceil(prior_protected_outer_px + .5)
    if not (start <= protected_span.minimum < protected_span.maximum < stop
            and all(start <= item.trace_px < stop for item in anchors)
            and first + 3*window <= reference <= last - window):
        return None
    return ExteriorCrossPlan(protected_span, (start, stop), (first, last), stride, window, reference, anchors, complete_rail)


def _signed_flank_contrast(rows, window):
    prefix = np.concatenate((np.zeros((1, *rows.shape[1:])), np.cumsum(rows, axis=0, dtype=np.float64)))
    return (2 * prefix[window:-window] - prefix[:-2*window] - prefix[2*window:]) / window


def _protected_cells(plan):
    start = plan.source_trace_interval[0]
    stride = plan.cell_size
    return (math.floor((plan.protected_trace_interval_px.minimum - start) / stride),
            math.floor((plan.protected_trace_interval_px.maximum - start) / stride))


def _witness_cells(plan, anchors):
    first, last = _protected_cells(plan)
    if plan.complete_rail:
        start = plan.source_trace_interval[0]
        anchored = tuple((anchor.trace_px - start) // plan.cell_size for anchor in anchors)
        first, last = min(first, *anchored), max(last, *anchored)
    return first, last


def _touches_read_boundary(plan, hits, anchors):
    if not plan.complete_rail:
        return bool(np.any(hits[[0, -1]]))
    first, last = _protected_cells(plan)
    start = plan.source_trace_interval[0]
    anchored = tuple((item.trace_px - start) // plan.cell_size for item in anchors)
    first = max((column for column in anchored if column < first), default=first)
    last = min((column for column in anchored if column > last), default=last)
    # A branch on the donor's inward side cannot limit the target. The
    # complete continuation from the nearest donor to the target must be
    # measured, and every outward column remains bounded up to the TIFF edge.
    return bool(np.any(hits[0, first:last+1]) or np.any(hits[-1]))


def _last_incompatible_prefix(mask):
    rows = np.flatnonzero(np.any(mask, axis=1))
    return int(rows[-1]) + 1 if rows.size else 0


def _anchor_column(grid, plan, anchor):
    # The complete inner flank must lie beyond the aperture.
    first = math.floor(anchor.aperture_interval_px.maximum + .5) + 1 - plan.source_normal_interval[0]
    column = (anchor.trace_px - plan.source_trace_interval[0]) // plan.cell_size
    return grid[max(0, first):, column]


def _confirmed_anchors(plan, hits):
    return tuple(anchor for anchor in plan.anchors if np.any(_anchor_column(hits, plan, anchor)))


def _component_intervals(hits, first_row, first_cell, last_cell):
    intervals = []
    for column in range(first_cell, last_cell + 1):
        found = np.flatnonzero(hits[:, column])
        if not found.size:
            return ()
        intervals.append((int(first_row + found[0]), int(first_row + found[-1])))
    return tuple(intervals)


def _keeps_physical_line(plan, first_cell, intervals):
    start = plan.source_trace_interval[0]
    stride = plan.cell_size
    points = tuple((start + cell*stride + (stride-1)/2, FiniteInterval(a-.5, b+.5))
                   for cell, (a, b) in enumerate(intervals, first_cell))
    return physical_line_region(points, math.tan(math.radians(SPEC.maximum_measurable_line_angle_degrees)),
                                plan.protected_trace_interval_px.center) is not None


def _neighboring_exterior_bounds(lower_reference, upper_reference):
    low = np.pad(lower_reference, ((1, 1), (0, 0)), mode="edge")
    high = np.pad(upper_reference, ((1, 1), (0, 0)), mode="edge")
    low = np.minimum.reduce((low[:-2], low[1:-1], low[2:])) - NATIVE_CODE
    high = np.maximum.reduce((high[:-2], high[1:-1], high[2:])) + NATIVE_CODE
    return low, high


def _outside_exterior_tiles(tiles, low, high):
    """Check all RGB channels against their signed per-cell limits."""
    outside = np.zeros(tiles.shape[:3], dtype=bool)
    for channel in range(3):
        plane = tiles[..., channel]
        outside |= plane < low[None, :, None, channel]
        outside |= plane > high[None, :, None, channel]
    return outside


def _outward_levels_match(lower_reference, upper_reference, outward_lower, outward_upper):
    low, high = _neighboring_exterior_bounds(lower_reference, upper_reference)
    return bool(np.all((outward_lower >= low) & (outward_upper <= high)))


def _isolated_incompatible_pixels(mask):
    # Retain individual native departures, but a connected feature in the
    # measured exterior is contrary evidence, even if the tile median agrees.
    _, count = label(mask, structure=np.ones((3, 3), dtype=bool))
    return count == np.count_nonzero(mask)


def observe_exterior_cross(pixels, plan, *, prior=None):
    if isinstance(plan, StripHeightPlan):
        return observe_strip_height(pixels, plan)
    if isinstance(plan, DarkCarrierPlan):
        return observe_dark_carrier(pixels, plan)
    if isinstance(plan, OpticalExteriorPlan):
        return observe_optical_exterior(pixels, plan)
    if isinstance(plan, PartitionExteriorPlan):
        return observe_partition_exterior(pixels, plan)
    if isinstance(plan, CarrierExteriorPlan):
        return observe_carrier_extent(pixels, plan)
    if isinstance(plan, ScopedCarrierExtentPlan):
        return observe_scoped_carrier_extent(pixels, plan, prior=prior)
    if isinstance(plan, JoinedCarrierExtentPlan):
        return observe_joined_carrier_extent(pixels, plan, prior=prior)
    if isinstance(plan, CarrierColorExtentPlan):
        return observe_carrier_color_extent(pixels, plan, prior=prior)
    start, stop = plan.source_trace_interval
    first, last = plan.source_normal_interval
    stride, window = plan.cell_size, plan.flank_size
    source = pixels[first:last, start:stop]
    tiles = source.reshape(len(source), -1, stride, 3)
    tile_rows = twice_native_rgb_medians(tiles) * .5
    contrast = _signed_flank_contrast(tile_rows, window)
    components, _ = label(np.all(contrast >= NATIVE_CODE, axis=2))
    first_protected, last_protected = _protected_cells(plan)
    covers_target = set(components[:, first_protected]).intersection(components[:, last_protected]) - {0}
    supported_regions = {}
    for anchor in plan.anchors:
        for identity in covers_target.intersection(_anchor_column(components, plan, anchor)):
            supported_regions.setdefault(identity, set()).add(anchor.region)
    candidates = tuple(identity for identity, regions in supported_regions.items() if len(regions) >= 2)
    if len(candidates) != 1:
        return None
    identity, = candidates
    hits = components == identity
    anchors = _confirmed_anchors(plan, hits)
    if _touches_read_boundary(plan, hits, anchors):
        return None
    cells = np.flatnonzero(hits.any(axis=0))
    first_cell, last_cell = int(cells[0]), int(cells[-1])
    intervals = _component_intervals(hits, first + window, first_cell, last_cell)
    if not intervals or not _keeps_physical_line(plan, first_cell, intervals):
        return None
    last_transition = max(stop for _, stop in intervals)
    reference = plan.exterior_reference_start_px - first
    if last_transition + 2 * window >= plan.exterior_reference_start_px:
        return None
    near = last_transition + window + 1 - first
    target = slice(first_protected, last_protected + 1)
    raw_reference = tiles[reference:, target]
    native_minimum = raw_reference.min(axis=(0, 2)).astype(np.int32)
    native_maximum = raw_reference.max(axis=(0, 2)).astype(np.int32)
    low, high = _neighboring_exterior_bounds(native_minimum, native_maximum)
    outward = tiles[near:, target]
    incompatible = _outside_exterior_tiles(outward, low, high)
    incompatible = incompatible.reshape(len(outward), -1)
    prefix = _last_incompatible_prefix(incompatible) if plan.complete_rail else 0
    exterior = tile_rows[reference:, target]
    outside = tile_rows[near + prefix:, target]
    extrema = (exterior.min(axis=0), exterior.max(axis=0), outside.min(axis=0), outside.max(axis=0))
    if (near + prefix > reference or not _outward_levels_match(*extrema)
            or not plan.complete_rail and not _isolated_incompatible_pixels(incompatible)):
        return None
    # Keep the complete connected interval plus one actual signed reading
    # from every original source column between the donors and the target.
    first_witness, last_witness = _witness_cells(plan, anchors)
    target_intervals = intervals[first_witness - first_cell:last_witness - first_cell + 1]
    witnesses = []
    columns = np.arange(stride)
    for cell, (a, b) in enumerate(target_intervals, first_witness):
        raw = tiles[a - window - first:b + window - first, cell]
        response = _signed_flank_contrast(raw, window)
        matched = np.all(response >= NATIVE_CODE / 2, axis=2) & np.any(response >= NATIVE_CODE, axis=2)
        if not np.all(np.any(matched, axis=0)):
            return None
        rows = matched.argmax(axis=0)
        witnesses.extend((a + int(row), tuple(float(value) for value in rgb))
                         for row, rgb in zip(rows, response[rows, columns], strict=True))
    return ExteriorCrossObservation(plan, first_cell, intervals, anchors, _pack(hits),
        *(tuple(tuple(float(value) for value in rgb) for rgb in levels)
          for levels in (*extrema, native_minimum, native_maximum)),
        _pack(incompatible), tuple(witnesses), prefix)


def validate_exterior_cross_observation(observation, plan):
    if observation.plan != plan:
        raise ValueError("exterior transition lost its registered measurement")
    first, last = plan.source_normal_interval
    start, stop = plan.source_trace_interval
    stride, radius = plan.cell_size, plan.flank_size
    shape = (last-first-2*radius+1,(stop-start)//stride)
    hits = _unpack(observation.transition_mask_hex, shape)
    _, count = label(hits)
    if count != 1:
        raise ValueError("exterior transition lost its measured connected path")
    cells = np.flatnonzero(hits.any(axis=0))
    first_cell, last_cell = int(cells[0]), int(cells[-1])
    intervals = _component_intervals(hits, first + radius, first_cell, last_cell)
    anchors = _confirmed_anchors(plan, hits)
    target_start, target_stop = _protected_cells(plan)
    if (first_cell != observation.first_cell or intervals != observation.observed_interval_by_cell
            or not first_cell <= target_start <= target_stop <= last_cell
            or _touches_read_boundary(plan, hits, anchors) or observation.outer_limit_px >= plan.exterior_reference_start_px
            or anchors != observation.participating_anchors or len({anchor.region for anchor in anchors}) < 2
            or not _keeps_physical_line(plan, first_cell, intervals)):
        raise ValueError("exterior transition changed its full region or independent exterior anchors")
    extrema = tuple(np.asarray(part) for part in (observation.reference_minimum, observation.reference_maximum,
                                                observation.outward_minimum, observation.outward_maximum))
    native = tuple(np.asarray(part) for part in (observation.native_reference_minimum,
                                                observation.native_reference_maximum))
    target_size = target_stop - target_start + 1
    if (any(part.shape != (target_size, 3) or not np.all((part >= 0) & (part <= 65535))
            for part in (*extrema, *native))
            or np.any(extrema[0] > extrema[1]) or np.any(extrema[2] > extrema[3])
            or np.any(native[0] > extrema[0]) or np.any(native[1] < extrema[1])
            or not _outward_levels_match(*extrema)):
        raise ValueError("exterior transition lost the measured material up to the TIFF edge")
    near = max(stop for _, stop in intervals) + radius + 1
    mask = _unpack(observation.outward_incompatible_mask_hex, (last - near, target_size * stride))
    if (np.any(mask[plan.exterior_reference_start_px - near:])
            or observation.outward_prefix_rows != (_last_incompatible_prefix(mask) if plan.complete_rail else 0)
            or not plan.complete_rail and not _isolated_incompatible_pixels(mask)):
        raise ValueError("exterior transition left a connected native feature outside its protection")
    first_witness, last_witness = _witness_cells(plan, anchors)
    target_intervals = intervals[first_witness - first_cell:last_witness - first_cell + 1]
    witnesses = observation.dense_signed_witnesses
    if len(witnesses) != len(target_intervals) * stride:
        raise ValueError("exterior transition omitted an original source column")
    for index, (normal, contrast) in enumerate(witnesses):
        low, high = target_intervals[index // stride]
        if (not low <= normal <= high or len(contrast) != 3
                or not all(NATIVE_CODE / 2 <= value <= 65535 for value in contrast)
                or max(contrast) < NATIVE_CODE):
            raise ValueError("exterior transition dropped signed evidence on an original source column")


class ExteriorCrossReplay:
    def __init__(self, stage):
        self._reads = iter(stage.reads)

    def observe(self, ordinal, anchor, request, *, prior=None):
        current = next(self._reads, None)
        if current is None or (current.frame_ordinal, current.anchor_ordinal, current.plan) != (ordinal,anchor,request):
            raise ValueError("exterior support changed its original output and raw measurement scope")
        if isinstance(request, StripHeightPlan):
            if not isinstance(current, StripHeightRead):
                raise ValueError("shared height lost the donor measurement")
        elif isinstance(request, DarkCarrierPlan):
            validate_dark_carrier(current.observation, request)
        elif current.observation is not None:
            if isinstance(request, OpticalExteriorPlan):
                validate_optical_exterior(current.observation, request)
            elif isinstance(request, PartitionExteriorPlan):
                if not isinstance(current.observation, PartitionExteriorObservation):
                    raise ValueError("partition exterior replay lost its typed source observation")
                validate_partition_exterior_observation(current.observation, request)
            elif isinstance(request, CarrierExteriorPlan):
                validate_carrier_extent(current.observation, request)
            elif isinstance(request, ScopedCarrierExtentPlan):
                validate_scoped_carrier_extent(current.observation, request, prior=prior)
            elif isinstance(request, JoinedCarrierExtentPlan):
                validate_joined_carrier_extent(current.observation, request, prior=prior)
            elif isinstance(request, CarrierColorExtentPlan):
                validate_carrier_color_extent(current.observation, request, prior=prior)
            else:
                validate_exterior_cross_observation(current.observation, request)
        return current.observation

    def finish(self):
        if next(self._reads, None) is not None:
            raise ValueError("exterior support reported an unstarted measurement")


def _independent_bottom(assessment, *, require_spanning=True):
    from .template_cross_model import CrossFitStatus

    if assessment.competition.status != CrossFitStatus.RESOLVED:
        return None
    anchor = None
    for fit in assessment.member_fits:
        if not fit.direct_pair:
            return None
        bottom, = (binding for binding in fit.direct_bindings if binding.role == BoundaryRole.BOTTOM)
        if (not bottom.role_authorized or require_spanning and not bottom.source_spanning_continuous
                or bottom.independent_support_region_count < 3 or bottom.effective_physical_line_region is None
                or bottom.conditional_family_ids or anchor is not None and bottom != anchor):
            return None
        anchor = bottom
    return anchor


def _target_side_inferred(assessment):
    return bool(assessment.member_fits) and all(fit.boundary_use == OutputBoundaryUse.APERTURE_PAIR
        and tuple(binding.role for binding in fit.direct_bindings) == (BoundaryRole.TOP,)
        for fit in assessment.member_fits)


def _reused_carrier(batch, scope, target):
    stage = batch.scoped_texture
    if stage is None:
        return None
    for attempt in stage.attempts:
        carrier = attempt.carrier
        if attempt.scope_id != scope.scope_id or carrier is None:
            continue
        measured = carrier.plan.protected_trace_interval_px
        if measured.contains(target.minimum) and measured.contains(target.maximum):
            return carrier
    return None


def _admitted_carrier_plan(plan, placements, ordinal, normal_span, height, maximum_visits, maximum_bytes):
    if plan is None:
        return None
    if plan.value_visit_bound <= maximum_visits and plan.temporary_byte_bound <= maximum_bytes:
        return plan
    if not isinstance(plan, CarrierExteriorPlan):
        return None
    from .template_output import carrier_required_normal_interval

    vacant = tuple(replace(plan, measured_sides=(role,)) for role in plan.measured_sides)
    options = tuple(single for single in vacant if single.value_visit_bound <= maximum_visits
                    and single.temporary_byte_bound <= maximum_bytes)
    if not options:
        return None
    try:
        required = tuple(carrier_required_normal_interval(p, p.frames[ordinal - 1], plan.protected_trace_interval_px)
                         for p in placements)
    except ValueError:
        return None
    possible = {BoundaryRole.TOP: min(span.minimum for span in required) - normal_span.minimum,
                BoundaryRole.BOTTOM: normal_span.maximum - max(span.maximum for span in required)}
    # Use the largest possible recovery consistent with the complete aperture
    # ledger. This is a reading priority only. The original pixels must still
    # prove the selected limit independently before rebuilding any window.
    best = max(options, key=lambda single: possible[single.measured_sides[0]])
    return best if possible[best.measured_sides[0]] >= normal_span.width - height else None


def _carrier_probe_from_paid_depth(fresh, scope, earlier_reads):
    if not isinstance(fresh, CarrierExteriorPlan):
        return None
    ordinal = scope.domain.frame_ordinal
    previous = next((read.observation for read in reversed(earlier_reads) if read.frame_ordinal == ordinal - 1
                     and (isinstance(read.observation, CarrierExteriorObservation)
                          and read.observation.top is not None and read.observation.bottom is not None
                          or isinstance(read.observation, ScopedCarrierExtent)
                          and read.observation.protected_normal_interval_px is not None)), None)
    if previous is None:
        return None
    if isinstance(previous, ScopedCarrierExtent):
        sides = tuple(replace(side, row_count=min(side.row_count, max(before.original.front_read_rows,
                     side.reference_row_count + 4 * side.kernel_width + 1)))
                      for side, before in zip((fresh.top, fresh.bottom), previous.plan.sides, strict=True))
    else:
        sides = (_joined_side_depth(fresh.top, scope.original_top_query, previous.top),
                 _joined_side_depth(fresh.bottom, scope.original_bottom_query, previous.bottom))
    short = replace(fresh, top=sides[0], bottom=sides[1])
    return short if short.value_visit_bound < fresh.value_visit_bound else None


def _has_complete_carrier_inward_flanks(carrier):
    return carrier is not None and all(saved is None or saved.first_material_row_px + side.kernel_width < side.row_count
        for side, saved in ((carrier.plan.top, carrier.top), (carrier.plan.bottom, carrier.bottom)))


def _reprotect_carrier(placements, projections, output, carrier, size_proof):
    from .template_output import common_h_output_footprint, reprotect_with_carrier

    if carrier is None or carrier.protected_normal_interval_px is None:
        return None

    def rebuild(limits):
        try:
            drafts = tuple(reprotect_with_carrier(item, projection, original, carrier, limits=limits)
                           for item, projection, original in zip(placements, projections, output.members, strict=True))
            return common_h_output_footprint(placements, drafts, projections=projections,
                                             native_photo_output_size_proof=size_proof)
        except ValueError:
            return None

    rebuilt = rebuild(None)
    if rebuilt is None:
        if isinstance(carrier.plan, CarrierExteriorPlan) and len(carrier.plan.measured_sides) == 1:
            return None
        bounds = carrier.protected_normal_interval_px
        single = tuple(result for limits in (
            FiniteInterval(bounds.minimum, carrier.plan.source_normal_length - .5),
            FiniteInterval(-.5, bounds.maximum),
        ) if (result := rebuild(limits)) is not None)
        if len(single) != 1:
            return None
        rebuilt, = single
    return rebuilt if rebuilt.budget_supported else None


def collect_global_partition_exterior(common, divider, projections, *, source_id, maximum_visits,
                                      maximum_bytes, prior_live_bytes, observe):
    """Check the original rails against every over-budget global enclosing window."""
    from .native_partition_exterior import divider_exterior_anchors, exact_exterior_columns

    outputs = common.output_footprints
    if (not outputs or common.budget_supported or common.photo_frame_cross is not None or divider is None
            or divider.connected_optical is None or divider.connected_optical.bounded_scene_read is None):
        return outputs, None
    first = common.placements[0]
    extent = outputs[0].source_extent
    axis = first.width_axis
    shape = ((extent.width, extent.height) if axis == BoundaryAxis.X else (extent.height, extent.width))
    if (first.cross_fit.boundary_use != OutputBoundaryUse.ENCLOSING_SUPPORT_PAIR
            or (divider.source_id, divider.lane_id, divider.width_axis, divider.source_shape)
                != (source_id, first.lane_id, axis, shape)
            or divider.roles.direction != first.sequence_fit.template.direction
            or len(divider.partition.compartments) != first.output_slot_count):
        return outputs, None
    anchors = divider_exterior_anchors(divider)
    guard = SPEC.transition_gap_px(first.source_scan_geometry.scale_authority.height_axis_px_per_mm.maximum)
    width_index = int(axis == BoundaryAxis.Y)
    reads, updated, applied = [], list(outputs), []
    spent, retained = 0, 4096
    for ordinal, output in enumerate(outputs, 1):
        if output.budget_supported:
            continue
        positions = tuple(point[width_index] for point in output.mandatory_source_footprint)
        plan = exact_exterior_columns(anchors, FiniteInterval(min(positions), max(positions)), shape, guard)
        if (plan is None or spent + plan.value_visit_bound > maximum_visits
                or prior_live_bytes + retained + plan.temporary_byte_bound > maximum_bytes):
            continue
        observation = observe(ordinal, plan)
        read = PartitionExteriorRead(ordinal, ordinal, plan, observation)
        reads.append(read)
        spent += plan.value_visit_bound
        retained += read.retained_byte_bound
        rebuilt = _reprotect_carrier(common.placements, projections, output, observation,
                                      common.native_photo_output_size_proof)
        if rebuilt is not None:
            updated[ordinal - 1] = rebuilt
            applied.append(ordinal)
    stage = (ExteriorCrossStage(source_id, extent, maximum_visits, maximum_bytes, prior_live_bytes,
                               tuple(reads), tuple(applied)) if reads else None)
    return tuple(updated), stage


def _joined_measurement_options(plan: JoinedCarrierExtentPlan | None):
    """Schedule at most one independent read per side, preserving the original seam."""
    if plan is None:
        return
    yield plan
    if len(plan.target.measured_sides) == 1:
        side, = plan.target.measured_sides
        opposite = BoundaryRole.BOTTOM if side == BoundaryRole.TOP else BoundaryRole.TOP
        yield replace(plan, target=replace(plan.target, measured_sides=(opposite,)))


def apply_registered_exterior_support(
    source_extent, batch, placements, projections, output, ordinal, *, size_proof, maximum_visits, maximum_bytes, observe,
    earlier_reads=(), from_following=False, native_stock_partition=None, contact_separator_reads=(), source_id=None,
    divider_ordinals=None,
):
    from .template_feasible_geometry import refine_inferred_bottom_projection
    from .template_output import (
        _output_footprint_from_geometry, common_h_output_footprint, joint_placement_envelope,
    )
    from .template_photo_frame_collection import PhotoFrameInterpretationScope

    if batch.interpretation_scope != PhotoFrameInterpretationScope.RESOLVED_PHASE or output.budget_supported:
        return output, (), False

    by_axis = tuple(zip(*output.mandatory_source_footprint, strict=True))
    width_index = 0 if placements[0].width_axis == BoundaryAxis.X else 1
    trace_coordinates, normal_coordinates = by_axis[width_index], by_axis[1-width_index]
    target_span = FiniteInterval(min(trace_coordinates), max(trace_coordinates))
    dimensions = ((source_extent.height,source_extent.width) if width_index==0
                  else (source_extent.width,source_extent.height))
    if any(placement.cross_fit.boundary_use == OutputBoundaryUse.ENCLOSING_SUPPORT_PAIR for placement in placements):
        assessment = batch.assessments[ordinal - 1]
        scope = assessment.registration.scope
        if (target_span.width > output.fixed_size.maximum_width_px or any(
                placement.photo_frame_measurement_scope != scope for placement in placements)):
            return output, (), False

        def reprotected(carrier):
            return _reprotect_carrier(placements, projections, output, carrier, size_proof)

        partition_reads = ()
        if not from_following and (native_stock_partition is not None or contact_separator_reads or divider_ordinals is not None):
            if native_stock_partition is not None:
                rebuilt = reprotected(_reused_carrier(batch, scope, target_span))
                if rebuilt is not None:
                    return rebuilt, (), True
                planned = partition_exterior_plan(native_stock_partition, scope, target_span, source_id=source_id)
            elif contact_separator_reads:
                planned = contact_anchored_exterior_plan(contact_separator_reads, scope, target_span, source_id=source_id)
            else:
                planned = divider_anchored_exterior_plan(divider_ordinals,scope,target_span,source_id=source_id)
            if planned is not None and (planned.value_visit_bound <= maximum_visits
                    and planned.temporary_byte_bound <= maximum_bytes):
                measured = observe(ordinal, ordinal, planned)
                partition_reads = (PartitionExteriorRead(ordinal, ordinal, planned, measured),)
                rebuilt = reprotected(measured)
                if rebuilt is not None:
                    return rebuilt, partition_reads, True

        def try_scoped(plan, anchor, prior, reads, reserve=None):
            strict = replace(plan, preserve_all_non_exterior=True)
            reserve_visits = 0 if reserve is None else reserve.value_visit_bound
            reserve_bytes = 0 if reserve is None else reserve.temporary_byte_bound
            if (strict.value_visit_bound + plan.value_visit_bound + reserve_visits
                    + sum(item.plan.value_visit_bound for item in reads) <= maximum_visits
                    and strict.temporary_byte_bound + plan.temporary_byte_bound + reserve_bytes
                    + sum(item.retained_byte_bound for item in reads) <= maximum_bytes):
                candidate = observe(ordinal, anchor, strict, prior=prior)
                reads = (*reads, ScopedCarrierExtentRead(ordinal, anchor, strict, candidate))
                rebuilt = reprotected(candidate)
                if rebuilt is not None:
                    return reads, candidate, rebuilt
            if (plan.value_visit_bound + sum(item.plan.value_visit_bound for item in reads) > maximum_visits
                    or plan.temporary_byte_bound + sum(item.retained_byte_bound for item in reads) > maximum_bytes):
                return reads, None, None
            candidate = observe(ordinal, anchor, plan, prior=prior)
            return (*reads, ScopedCarrierExtentRead(ordinal, anchor, plan, candidate)), candidate, reprotected(candidate)

        if from_following:
            anchor = ordinal + 1
            prior = next((read.observation for read in reversed(earlier_reads) if isinstance(read, ScopedCarrierExtentRead)
                          and read.frame_ordinal == anchor and read.anchor_ordinal in (anchor, anchor + 1)
                          and read.observation.protected_normal_interval_px is not None), None)
            if prior is None:
                return output, (), False
            neighbor = batch.assessments[ordinal]
            plan = scoped_carrier_extent_plan(dimensions, target_span, assessment, batch.scoped_exterior,
                                               neighbor=neighbor, prior=prior)
            if plan is None:
                return output, (), False
            plan = replace(plan, preserve_all_non_exterior=True)
            if plan.value_visit_bound > maximum_visits or plan.temporary_byte_bound > maximum_bytes:
                return output, (), False
            carrier = observe(ordinal, anchor, plan, prior=prior)
            read = ScopedCarrierExtentRead(ordinal, anchor, plan, carrier)
            rebuilt = reprotected(carrier)
            return (output, (read,), False) if rebuilt is None else (rebuilt, (read,), True)

        carrier = _reused_carrier(batch, scope, target_span)
        reads = partition_reads
        if carrier is None:
            normal_span = FiniteInterval(min(normal_coordinates), max(normal_coordinates))
            adjoining = (() if not 1 < ordinal < len(batch.assessments) else
                         (batch.assessments[ordinal - 2].registration.scope,
                          batch.assessments[ordinal].registration.scope))
            fresh = carrier_exterior_plan(dimensions, target_span, normal_span, scope, adjoining=adjoining)
            if fresh is None:
                fresh = scoped_carrier_extent_plan(dimensions, target_span, assessment, batch.scoped_exterior)
            fresh = _admitted_carrier_plan(fresh, placements, ordinal, normal_span,
                output.fixed_size.maximum_height_px, maximum_visits, maximum_bytes)
            prior = next((item for item in reversed(earlier_reads)
                          if isinstance(item, ScopedCarrierExtentRead)
                          and item.frame_ordinal == item.anchor_ordinal == ordinal - 1
                          and item.observation.protected_normal_interval_px is not None), None)
            continued = None
            if prior is not None:
                neighbor = batch.assessments[ordinal - 2]
                continued = scoped_carrier_extent_plan(dimensions, target_span, assessment, batch.scoped_exterior,
                                                       neighbor=neighbor, prior=prior.observation)
            # The prior body can avoid a separate raw read. Keep enough work
            # for the original independent route in case continuation fails.
            if (continued is not None
                    and continued.value_visit_bound+(0 if fresh is None else fresh.value_visit_bound)<=maximum_visits
                    and continued.temporary_byte_bound+(0 if fresh is None else fresh.temporary_byte_bound)<=maximum_bytes):
                reads, carrier, rebuilt = try_scoped(continued, ordinal - 1, prior.observation, reads, reserve=fresh)
                if rebuilt is not None:
                    return rebuilt, reads, True
                continued = None
            probe = _carrier_probe_from_paid_depth(fresh, scope, earlier_reads)
            if (probe is not None
                    and probe.value_visit_bound + fresh.value_visit_bound
                        + sum(item.plan.value_visit_bound for item in reads) <= maximum_visits
                    and probe.temporary_byte_bound + fresh.temporary_byte_bound
                        + sum(item.retained_byte_bound for item in reads) <= maximum_bytes):
                measured = observe(ordinal, ordinal, probe)
                reads = (*reads, CarrierExteriorRead(ordinal, ordinal, probe, measured))
                if _has_complete_carrier_inward_flanks(measured):
                    carrier, fresh = measured, None
            if isinstance(fresh, ScopedCarrierExtentPlan):
                reads, carrier, rebuilt = try_scoped(fresh, ordinal, None, reads)
                if rebuilt is not None:
                    return rebuilt, reads, True
            elif (fresh is not None
                    and fresh.value_visit_bound + sum(item.plan.value_visit_bound for item in reads) <= maximum_visits
                    and fresh.temporary_byte_bound + sum(item.retained_byte_bound for item in reads) <= maximum_bytes):
                carrier = observe(ordinal, ordinal, fresh)
                reads = (*reads, CarrierExteriorRead(ordinal, ordinal, fresh, carrier))
            if (carrier is None or carrier.protected_normal_interval_px is None) and continued is not None and (
                    continued.value_visit_bound + sum(item.plan.value_visit_bound for item in reads) <= maximum_visits
                    and continued.temporary_byte_bound + sum(item.retained_byte_bound for item in reads) <= maximum_bytes):
                reads, carrier, rebuilt = try_scoped(continued, ordinal - 1, prior.observation, reads)
                if rebuilt is not None:
                    return rebuilt, reads, True
        rebuilt = reprotected(carrier)
        if rebuilt is None and reads and isinstance(carrier, CarrierExteriorObservation):
            precise = carrier_color_extent_plan(assessment.registration, carrier, output.fixed_size.maximum_height_px)
            if (precise is not None
                    and precise.value_visit_bound + sum(item.plan.value_visit_bound for item in reads) <= maximum_visits
                    and precise.temporary_byte_bound + sum(item.retained_byte_bound for item in reads) <= maximum_bytes):
                colors = observe(ordinal, ordinal, precise, prior=carrier)
                reads = (*reads, CarrierColorExtentRead(ordinal, ordinal, precise, colors))
                rebuilt = reprotected(carrier_color_bound(colors, precise, carrier))
        if (rebuilt is None and carrier is None and ordinal > 1
                and (not reads or all(isinstance(item, PartitionExteriorRead) for item in reads))):
            prior = next((item.observation for item in reversed(earlier_reads)
                          if isinstance(item, (CarrierExteriorRead, JoinedCarrierExtentRead))
                          and item.frame_ordinal == ordinal - 1
                          and item.observation is not None), None)
            if prior is not None:
                neighbor = batch.assessments[ordinal - 2].registration
                joined = joined_carrier_extent_plan(dimensions, target_span, normal_span,
                    output.fixed_size.maximum_height_px, scope, neighbor, prior)
                # A neighboring depth schedules a read, never commits the
                # photograph to that side. Keep every paid attempt. If one
                # side fails, test the other against the unchanged originals.
                for request in _joined_measurement_options(joined):
                    if (request.value_visit_bound + sum(item.plan.value_visit_bound for item in reads) > maximum_visits
                            or request.temporary_byte_bound + sum(item.retained_byte_bound for item in reads) > maximum_bytes):
                        continue
                    carrier = observe(ordinal, ordinal - 1, request, prior=prior)
                    reads = (*reads, JoinedCarrierExtentRead(ordinal, ordinal - 1, request, carrier))
                    if carrier is not None:
                        rebuilt = reprotected(carrier.extent)
                        if rebuilt is None:
                            rebuilt = reprotected(carrier)
                        if rebuilt is not None:
                            break
        return (rebuilt, reads, True) if rebuilt is not None else (output, reads, False)

    if from_following or any(placement.photo_frame_measurement_scope != batch.frame_scopes[ordinal - 1]
            or placement.cross_fit.boundary_use != OutputBoundaryUse.APERTURE_PAIR for placement in placements):
        return output, (), False
    # A measured continuation from a neighboring photo keeps its original priority.
    offsets = (-1, 1, -2, 2) if _target_side_inferred(batch.assessments[ordinal - 1]) else ()
    reads, spent, retained = [], 0, 0
    for offset in offsets:
        index = ordinal - 1 + offset
        if not 0 <= index < len(batch.assessments):
            continue
        complete_rail = abs(offset) == 2
        if complete_rail:
            if reads and not reads[0].plan.complete_rail:
                break
            neighbor = batch.assessments[(ordinal - 1 + index) // 2]
            if not _target_side_inferred(neighbor):
                continue
        assessment = batch.assessments[index]
        anchor = _independent_bottom(assessment, require_spanning=not complete_rail)
        if anchor is None:
            continue
        plan = exterior_cross_plan(dimensions, target_span, max(normal_coordinates), anchor,
                                   assessment.registration.scope, complete_rail=complete_rail)
        if (plan is None or retained+plan.temporary_byte_bound > maximum_bytes
                or spent + plan.value_visit_bound > maximum_visits):
            continue
        result = observe(ordinal, index+1, plan)
        read = ExteriorCrossRead(ordinal, index+1, plan, result)
        reads.append(read)
        spent += plan.value_visit_bound
        retained += read.retained_byte_bound
    if not reads:
        normals = FiniteInterval(min(normal_coordinates), max(normal_coordinates))
        dark = dark_carrier_plan(dimensions, target_span, normals, batch.assessments[ordinal - 1])
        if dark is not None and dark.value_visit_bound <= maximum_visits and dark.temporary_byte_bound <= maximum_bytes:
            carrier = observe(ordinal, ordinal, dark)
            read = DarkCarrierRead(ordinal, ordinal, dark, carrier)
            recovered = _reprotect_carrier(placements, projections, output, carrier, size_proof)
            return (recovered, (read,), True) if recovered is not None else (output, (read,), False)
    protection = max((item.observation for item in reads if item.observation is not None),
                     key=lambda result: result.outer_limit_px, default=None)
    if protection is None:
        return output, tuple(reads), False
    try:
        projections = tuple(refine_inferred_bottom_projection(item, original, protection)
                            for item,original in zip(placements,projections,strict=True))
        drafts = tuple(_output_footprint_from_geometry(
            item, projection, frame=item.frames[ordinal-1],
            envelope=joint_placement_envelope(item,projection,ordinal), source_extent=source_extent,
            authority=original.sampling_authority_box, authority_profile_id=original.authority_profile_id,
            exterior_bottom_support=protection,
        ) for item, projection, original in zip(placements, projections, output.members, strict=True))
        rebuilt = common_h_output_footprint(placements, drafts, projections=projections,
                                            native_photo_output_size_proof=size_proof)
    except ValueError:
        return output, tuple(reads), False
    traces = tuple(point[width_index] for point in rebuilt.mandatory_source_footprint)
    if not rebuilt.budget_supported or min(traces) < target_span.minimum or max(traces) > target_span.maximum:
        return output, tuple(reads), False
    return rebuilt, tuple(reads), True


def collect_registered_exterior_support(
    batch, placements, projections, frame_indices, outputs, *, size_proof, source_id,
    maximum_visits, maximum_bytes, prior_live_bytes, observe, native_stock_partition=None,
    contact_separator_reads=(), divider_ordinals=None,
):
    """Share the source budget with the original reads and their exact replay."""
    source_extent = batch.frame_scopes[0].domain.source_extent
    outputs = list(outputs)
    reads, applied, reused = [], set(), []
    spent, retained = 0, 4096
    # One pair of independently connected rails can protect multiple frames.
    # A newly affordable local probe must not displace that complete read.
    local_limit = maximum_visits
    local_memory = maximum_bytes
    if contact_separator_reads and sum(not output.budget_supported for output in outputs) > 1:
        pending = _pending_optical_frames(batch, placements, frame_indices, outputs)
        if len(pending) > 1:
            shared = optical_exterior_plan(batch, contact_separator_reads, source_id,
                                           tuple(item[3] for item in pending), maximum_visits)
            if shared is not None and shared.temporary_byte_bound <= maximum_bytes - prior_live_bytes - retained:
                local_limit -= shared.value_visit_bound
                local_memory -= shared.temporary_byte_bound
        del pending

    def update(ordinal, *, from_following=False):
        nonlocal spent, retained
        indices = frame_indices[ordinal - 1]
        group = tuple(placements[index] for index in indices)
        projected = tuple(projections[index] for index in indices)
        result, new, used = apply_registered_exterior_support(
            source_extent, batch, group, projected, outputs[ordinal - 1], ordinal,
            size_proof=size_proof, maximum_visits=max(0, local_limit - spent),
            maximum_bytes=max(0, local_memory - prior_live_bytes - retained),
            observe=lambda frame, anchor, request, **evidence: observe(group[0].width_axis, frame, anchor,
                                                                         request, **evidence),
            earlier_reads=reads, from_following=from_following,
            native_stock_partition=native_stock_partition, contact_separator_reads=contact_separator_reads,
            source_id=source_id,divider_ordinals=divider_ordinals,
        )
        outputs[ordinal - 1] = result
        reads.extend(new)
        spent += sum(item.plan.value_visit_bound for item in new)
        retained += sum(item.retained_byte_bound for item in new)
        if used:
            applied.add(ordinal)
            if not new:
                reused.append(ordinal)

    for ordinal in range(1, len(outputs) + 1):
        update(ordinal)
    if any(isinstance(item, ScopedCarrierExtentRead) and item.frame_ordinal == item.anchor_ordinal for item in reads):
        for ordinal in range(len(outputs) - 1, 0, -1):
            if not outputs[ordinal - 1].budget_supported:
                update(ordinal, from_following=True)
    if contact_separator_reads and any(not output.budget_supported for output in outputs):
        read = _collect_optical_exterior(batch, placements, projections, frame_indices, outputs, size_proof,
                                        source_id, maximum_visits - spent, maximum_bytes - prior_live_bytes - retained,
                                        contact_separator_reads, observe)
        if read is not None:
            reads.append(read)
            applied.update(read.applied_frame_ordinals)
    # Only unspent work after all qualification reads belongs to composition.
    continuation = (bool(reads) and not isinstance(reads[-1], OpticalExteriorRead) and any(
        isinstance(r, ScopedCarrierExtentRead) and r.frame_ordinal in applied for r in reads))
    if (continuation or not reads and not applied) and outputs and all(o.budget_supported for o in outputs):
        from .native_composition_extent import refine_common_height

        refine_common_height(batch, placements, projections, frame_indices, outputs, size_proof,
                             maximum_visits - spent, maximum_bytes - prior_live_bytes - retained,
                             observe, reads, applied)
    stage = (ExteriorCrossStage(source_id, source_extent, maximum_visits, maximum_bytes, prior_live_bytes,
                                tuple(reads), tuple(sorted(applied)), tuple(reused)) if reads or reused else None)
    return outputs, stage


def _pending_optical_frames(batch, placements, frame_indices, outputs):
    from .template_photo_frame_collection import PhotoFrameInterpretationScope

    if batch.interpretation_scope != PhotoFrameInterpretationScope.RESOLVED_PHASE:
        return ()
    pending = []
    for ordinal, (indices, output, assessment) in enumerate(zip(frame_indices, outputs, batch.assessments, strict=True), 1):
        if output.budget_supported:
            continue
        group = tuple(placements[index] for index in indices)
        scope = assessment.registration.scope
        axis = 0 if scope.domain.width_axis == BoundaryAxis.X else 1
        coordinates = tuple(point[axis] for point in output.mandatory_source_footprint)
        span = FiniteInterval(min(coordinates), max(coordinates))
        if (span.width <= output.fixed_size.maximum_width_px
                and any(item.cross_fit.boundary_use == OutputBoundaryUse.ENCLOSING_SUPPORT_PAIR for item in group)
                and all(item.photo_frame_measurement_scope == scope for item in group)):
            pending.append((ordinal, scope, group, span))
    return tuple(pending)


def _collect_optical_exterior(batch, placements, projections, frame_indices, outputs, size_proof,
                              source_id, visits, memory, contact_reads, observe):
    pending = _pending_optical_frames(batch, placements, frame_indices, outputs)
    if not pending:
        return None
    plan = optical_exterior_plan(batch, contact_reads, source_id, tuple(item[3] for item in pending), visits)
    if plan is None or plan.temporary_byte_bound > memory:
        return None
    first = pending[0][0]
    observation = observe(plan.width_axis, first, first, plan)
    applied = []
    if observation is not None:
        for ordinal, scope, group, span in pending:
            guard = max(SPEC.transition_gap_px(query.boundary_axis_scale_px_per_mm.maximum)
                        for query in (scope.original_top_query, scope.original_bottom_query))
            protection = optical_frame_protection(observation, span, guard)
            projected = tuple(projections[index] for index in frame_indices[ordinal - 1])
            recovered = _reprotect_carrier(group, projected, outputs[ordinal - 1], protection, size_proof)
            if recovered is not None:
                outputs[ordinal - 1] = recovered
                applied.append(ordinal)
    return OpticalExteriorRead(first, first, plan, observation, tuple(applied))
