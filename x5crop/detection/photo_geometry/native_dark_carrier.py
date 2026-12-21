"""Bound a missing aperture side by the connected film against a darker scanner surround."""

from dataclasses import dataclass
import math

import numpy as np
from scipy.ndimage import label, maximum_filter1d

from ...domain import FiniteInterval
from ..robust_statistics import twice_native_rgb_medians
from .model import BoundaryRole, NATIVE_CODE, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC
from .native_carrier_extent import CarrierSidePlan, _side_plan
from .native_photo_material_membership import _pack, _unpack
from .output_model import OutputBoundaryUse
from .robust_line_fit import physical_line_region


_VISITS_PER_SITE = 112


@dataclass(frozen=True, slots=True)
class DarkCarrierPlan:
    source_normal_length: int
    source_trace_interval: tuple[int, int]
    protected_trace_interval_px: FiniteInterval
    cell_size: int
    traces: tuple[int, ...]
    direct_role: BoundaryRole
    measured_peaks: tuple[tuple[int, FiniteInterval], ...]
    top: CarrierSidePlan
    bottom: CarrierSidePlan

    @property
    def width(self):
        first, past = self.source_trace_interval
        return past - first

    @property
    def value_visit_bound(self):
        return (_VISITS_PER_SITE * self.width * self.source_normal_length
                + 64 * (len(self.traces) + 1)**2 + 16 * self.source_normal_length * len(self.measured_peaks))

    @property
    def temporary_byte_bound(self):
        return (65536 + 32 * self.width * self.source_normal_length
                + 192 * (self.width // self.cell_size) * (self.top.row_count + self.bottom.row_count)
                + 1024 * (len(self.traces) + len(self.measured_peaks)))


@dataclass(frozen=True, slots=True)
class DarkCarrierSide:
    reference_minimum: tuple[tuple[int, int, int], ...]
    reference_maximum: tuple[tuple[int, int, int], ...]
    median_twice_rgb_hex: str


@dataclass(frozen=True, slots=True)
class DarkCarrierObservation:
    plan: DarkCarrierPlan
    top: DarkCarrierSide
    bottom: DarkCarrierSide
    non_exterior_hex: str
    protected_normal_interval_px: FiniteInterval | None


@dataclass(frozen=True, slots=True)
class DarkCarrierRead:
    frame_ordinal: int
    anchor_ordinal: int
    plan: DarkCarrierPlan
    observation: DarkCarrierObservation

    def __post_init__(self):
        if (type(self.frame_ordinal) is not int or not 0 < self.frame_ordinal == self.anchor_ordinal
                or not isinstance(self.plan, DarkCarrierPlan)
                or not isinstance(self.observation, DarkCarrierObservation) or self.observation.plan != self.plan):
            raise ValueError("dark carrier read lost the original photo or raster")

    @property
    def retained_byte_bound(self):
        return (16384 + 1024 * (self.plan.width // self.plan.cell_size + len(self.plan.measured_peaks)
                                + len(self.plan.traces))
                + len(self.observation.non_exterior_hex)
                + sum(len(side.median_twice_rgb_hex) for side in (self.observation.top, self.observation.bottom)))


def _common_direct_role(assessment):
    role = None
    for fit in assessment.member_fits or ():
        if (fit.boundary_use != OutputBoundaryUse.APERTURE_PAIR or fit.direct_pair
                or len(fit.direct_bindings) != 1 or not fit.single_side_inferred):
            return None
        binding, = fit.direct_bindings
        if (binding.measurement_scope_id != assessment.registration.scope.scope_id
                or not binding.has_aperture_role_authority
                or binding.independent_support_region_count < 3 or not binding.source_spanning_continuous
                or not binding.trace_position_intervals_px or role is not None and binding.role != role):
            return None
        role = binding.role
    return role


def minimum_dark_carrier_visits(collection):
    """Keep the minimum registered read available before optional interior bridge refinement."""
    from .model import BoundaryAxis

    total = 0
    for assessment in collection.assessments:
        if _common_direct_role(assessment) is None:
            continue
        scope = assessment.registration.scope
        traces = scope.registered_trace_coordinates_px
        extent = scope.domain.source_extent
        normal = extent.height if scope.domain.width_axis == BoundaryAxis.X else extent.width
        if traces:
            total += _VISITS_PER_SITE * normal * (traces[-1] - traces[0] + 1)
    return total


def dark_carrier_plan(dimensions, span, normals, assessment):
    role = _common_direct_role(assessment)
    if role is None:
        return None
    scope = assessment.registration.scope
    length, width = dimensions
    stride = SPEC.local_window_px(scope.original_top_query.trace_axis_scale_px_per_mm.maximum)
    traces = scope.registered_trace_coordinates_px
    if len(traces) < 3 or not span.minimum < traces[0] < traces[-1] < span.maximum:
        return None
    first = max(0, math.floor((span.minimum - .5) / stride) - 1) * stride
    past = min(width // stride, math.floor((span.maximum + .5) / stride) + 2) * stride
    if (not first <= span.minimum - .5 < span.maximum + .5 < past or stride < 2
            or traces[0] < first + stride or traces[-1] >= past - stride):
        return None
    top = _side_plan(scope.original_top_query, normals.minimum, length, reverse=False)
    bottom = _side_plan(scope.original_bottom_query, length - 1 - normals.maximum, length, reverse=True)
    if top is None or bottom is None or 2 * max(top.row_count, bottom.row_count) > length:
        return None
    peaks = {}
    for fit in assessment.member_fits:
        binding, = fit.direct_bindings
        for trace, interval in zip(binding.trace_coordinates_px, binding.trace_position_intervals_px, strict=True):
            if trace not in traces:
                return None
            peaks[trace, interval] = None
    if not peaks:
        return None
    return DarkCarrierPlan(length, (first, past), span, stride, traces, role, tuple(peaks), top, bottom)


def _color_side(source, plan, side, mask):
    from .native_exterior_cross_support import _neighboring_exterior_bounds, _outside_exterior_tiles

    tiles = source.reshape(len(source), -1, plan.cell_size, 3)
    reference = tiles[:side.reference_row_count]
    minimum = reference.min(axis=(0, 2)).astype(np.int32)
    maximum = reference.max(axis=(0, 2)).astype(np.int32)
    low, high = _neighboring_exterior_bounds(minimum, maximum)
    for start in range(0, len(source), 32):
        rows = slice(start, start + 32)
        stripe = tiles[rows]
        mask[rows] = _outside_exterior_tiles(stripe, low, high).reshape(len(stripe), plan.width)
    median = twice_native_rgb_medians(tiles[:side.row_count])
    return DarkCarrierSide(tuple(map(tuple, minimum.tolist())), tuple(map(tuple, maximum.tolist())),
                           median.tobytes().hex())


def _signed_steps(row, side, plan):
    from .native_exterior_cross_support import _signed_flank_contrast

    cells = plan.width // plan.cell_size
    low, high = np.asarray(row.reference_minimum), np.asarray(row.reference_maximum)
    encoded = row.median_twice_rgb_hex
    size = side.row_count * cells * 3
    if (low.shape != (cells, 3) or high.shape != low.shape or np.any((low < 0) | (low > high) | (high > 65535))
            or len(encoded) != 8 * size or encoded.strip("0123456789abcdef")):
        raise ValueError("dark carrier changed its observed native colors")
    median = np.frombuffer(bytes.fromhex(encoded), dtype="<u4").reshape(side.row_count, cells, 3) * .5
    reference = median[:side.reference_row_count]
    if np.any(median > 65535) or np.any((reference < low) | (reference > high)):
        raise ValueError("dark carrier median left its measured exterior")
    rows = np.arange(side.row_count)
    accepted = ((rows >= max(side.search_interval_px.minimum, side.reference_row_count + plan.cell_size))
                & (rows <= min(side.search_interval_px.maximum, side.row_count - plan.cell_size)))
    steps = np.broadcast_to(accepted[:, None], median.shape[:2]).copy()
    for width in ((plan.cell_size + 1) // 2, plan.cell_size):
        if 2 * width > len(rows):
            return np.zeros_like(steps)
        contrast = _signed_flank_contrast(median, width)
        steps[width:side.row_count - width + 1] &= np.all(contrast <= -NATIVE_CODE, axis=2)
    return steps


def _source_bounds(plan, top, bottom, mask):
    """Join every original peak, then locate the opposing rail independently."""
    first, _ = plan.source_trace_interval
    if mask[:plan.top.reference_row_count].any() or mask[-plan.bottom.reference_row_count:].any():
        raise ValueError("dark carrier marked its own measured exterior as material")
    components, _ = label(mask, structure=np.ones((3, 3), dtype=bool))
    counts = np.bincount(components.ravel())
    counts[0] = 0
    # Only one connected body can meet all direct rays and span both margins.
    candidates = set(components[len(components) // 2]) - {0}
    for trace, interval in plan.measured_peaks:
        start, stop = math.ceil(interval.minimum), math.floor(interval.maximum) + 1
        if not 0 <= start < stop <= len(mask):
            return None
        candidates.intersection_update(components[start:stop, trace - first])
    if len(candidates) != 1:
        return None
    body, = candidates
    span = plan.protected_trace_interval_px
    target = slice(math.ceil(span.minimum - .5) - first, math.floor(span.maximum + .5) - first + 1)
    limits = []
    for role, record, side, oriented in (
            (BoundaryRole.TOP, top, plan.top, components),
            (BoundaryRole.BOTTOM, bottom, plan.bottom, components[::-1])):
        steps = _signed_steps(record, side, plan)
        tiles = (oriented[:side.row_count] == body).reshape(side.row_count, -1, plan.cell_size)
        support = tiles.any(axis=2)
        depth = support.argmax(axis=0)
        rows = np.arange(side.row_count)[:, None]
        steps &= support.any(axis=0) & (np.abs(rows - depth) <= 2 * plan.cell_size)
        if role == plan.direct_role:
            for trace, interval in plan.measured_peaks:
                low, high = interval.minimum, interval.maximum
                if role == BoundaryRole.BOTTOM:
                    low, high = len(mask) - 1 - high, len(mask) - 1 - low
                segment = slice(max(0, math.ceil(low)), min(side.row_count, math.floor(high) + 1))
                contact = oriented[segment, trace - first] == body
                if not np.any(steps[segment, (trace - first) // plan.cell_size] & contact):
                    return None
        elif not _continuous_opposite(steps, plan, side):
            return None
        # A connected departure large enough to touch a native kernel is
        # protected even if it does not belong to the principal film body.
        significant = counts >= side.kernel_width
        edge = np.flatnonzero(significant[oriented[:side.row_count, target]].any(axis=1))
        if not edge.size:
            return None
        limits.append(int(edge[0]) - side.kernel_width - .5)
    return FiniteInterval(limits[0], len(mask) - 1 - limits[1])


def _continuous_opposite(steps, plan, side):
    first = plan.source_trace_interval[0]
    columns = [(trace - first) // plan.cell_size for trace in plan.traces]
    expanded = maximum_filter1d(steps, 2 * side.kernel_width + 1, axis=0, mode="constant")
    connected, _ = label(expanded, structure=np.ones((3, 3), dtype=bool))
    common = (set(connected[:, columns[0] - 1]) & set(connected[:, columns[-1] + 1])) - {0}
    if len(common) != 1:
        return False
    identity, = common
    points = []
    for trace, column in zip(plan.traces, columns, strict=True):
        rows = np.flatnonzero(steps[:, column] & (connected[:, column] == identity))
        if not rows.size:
            return False
        # Only the first contiguous run can establish a line. Never bridge a gap in the observations.
        gaps = np.flatnonzero(np.diff(rows) > 1)
        stop = rows[gaps[0]] if gaps.size else rows[-1]
        points.append((trace, FiniteInterval(float(rows[0]) - .5, float(stop) + .5)))
    slope = math.tan(math.radians(SPEC.maximum_measurable_line_angle_degrees))
    return physical_line_region(tuple(points), slope, plan.protected_trace_interval_px.center) is not None


def observe_dark_carrier(pixels, plan):
    first, past = plan.source_trace_interval
    if (pixels.dtype != np.uint16 or pixels.shape != (plan.source_normal_length, pixels.shape[1], 3)
            or not 0 <= first < past <= pixels.shape[1]):
        raise ValueError("dark carrier requires original RGB16 source coordinates")
    source = pixels[:, first:past]
    middle = plan.source_normal_length // 2
    mask = np.empty((plan.source_normal_length, plan.width), dtype=bool)
    top = _color_side(source[:middle], plan, plan.top, mask[:middle])
    bottom = _color_side(source[middle:][::-1], plan, plan.bottom, mask[middle:][::-1])
    interval = _source_bounds(plan, top, bottom, mask)
    return DarkCarrierObservation(plan, top, bottom, _pack(mask), interval)


def validate_dark_carrier(record, plan):
    if not isinstance(record, DarkCarrierObservation) or record.plan != plan:
        raise ValueError("dark carrier changed its registered source plan")
    mask = _unpack(record.non_exterior_hex, (plan.source_normal_length, plan.width))
    if _source_bounds(plan, record.top, record.bottom, mask) != record.protected_normal_interval_px:
        raise ValueError("dark carrier lost a direct peak, its opposing rail or material bounds")
