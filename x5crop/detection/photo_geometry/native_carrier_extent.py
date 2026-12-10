"""Measure both exposed carrier margins around a registered photo domain."""

from dataclasses import dataclass
import math

import numpy as np
from scipy.ndimage import find_objects, label

from ...domain import EvidenceState, FiniteInterval, ObservationId
from .model import PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC
from .native_photo_material_membership import _pack, _unpack
from .robust_line_fit import physical_line_region
from .template_direct_role_authority import DirectRoleAuthorityBasis


@dataclass(frozen=True, slots=True)
class CarrierSidePlan:
    query_id: str
    search_interval_px: FiniteInterval
    row_count: int
    reference_row_count: int
    kernel_width: int


@dataclass(frozen=True, slots=True)
class CarrierExteriorPlan:
    source_normal_length: int
    source_trace_interval: tuple[int, int]
    protected_trace_interval_px: FiniteInterval
    cell_size: int
    core_trace_cells: tuple[int, ...]
    external_trace_cells: tuple[tuple[ObservationId, int], ...]
    top: CarrierSidePlan
    bottom: CarrierSidePlan

    @property
    def value_visit_bound(self):
        width = self.source_trace_interval[1] - self.source_trace_interval[0]
        return 160 * width * (self.top.row_count + self.bottom.row_count) + 64 * (width // self.cell_size + 1)**2

    @property
    def temporary_byte_bound(self):
        width = self.source_trace_interval[1] - self.source_trace_interval[0]
        return (88 * width * max(self.top.row_count, self.bottom.row_count)
                + 2 * width * (self.top.row_count + self.bottom.row_count) + 65536)


@dataclass(frozen=True, slots=True)
class CarrierSideObservation:
    transition_mask_hex: str
    non_exterior_mask_hex: str
    reference_minimum: tuple[tuple[int, int, int], ...]
    reference_maximum: tuple[tuple[int, int, int], ...]
    exterior_anchor_cells: tuple[int, ...]
    first_material_row_px: int

    @property
    def retained_byte_bound(self):
        return 4096 + len(self.transition_mask_hex) + len(self.non_exterior_mask_hex) + 512 * len(self.reference_minimum)


@dataclass(frozen=True, slots=True)
class CarrierExteriorObservation:
    plan: CarrierExteriorPlan
    top: CarrierSideObservation
    bottom: CarrierSideObservation

    @property
    def protected_normal_interval_px(self):
        top = self.top.first_material_row_px - self.plan.top.kernel_width - .5
        bottom = self.bottom.first_material_row_px - self.plan.bottom.kernel_width - .5
        return FiniteInterval(top, self.plan.source_normal_length - 1 - bottom)

    @property
    def retained_byte_bound(self):
        return 4096 + self.top.retained_byte_bound + self.bottom.retained_byte_bound


@dataclass(frozen=True, slots=True)
class CarrierExteriorRead:
    frame_ordinal: int
    anchor_ordinal: int
    plan: CarrierExteriorPlan
    observation: CarrierExteriorObservation | None

    @property
    def retained_byte_bound(self):
        return 4096 + (0 if self.observation is None else self.observation.retained_byte_bound)


def _line_extent(boundary, normal_length):
    if boundary is None or not boundary.coordinate_authorized:
        return None
    fact = boundary.fact
    edge = boundary.observation
    if (fact.state != EvidenceState.SUPPORTED or fact.independent_support_region_count < 3
            or not {DirectRoleAuthorityBasis.SOURCE_WIDE_EDGE, DirectRoleAuthorityBasis.AGGREGATE_UNION}.intersection(fact.bases)
            or edge.physical_line_region is None):
        return None
    ends = tuple(edge.physical_line_region.project(normal) for normal in (-.5, normal_length - .5))
    return edge.observation_id, FiniteInterval(
        min(edge.full_position_interval_px.minimum, *(part.minimum for part in ends)),
        max(edge.full_position_interval_px.maximum, *(part.maximum for part in ends)))


def _side_plan(query, previous_limit, normal_length, *, reverse):
    bounds = FiniteInterval(min(interval.minimum for interval in query.search_intervals_px),
                            max(interval.maximum for interval in query.search_intervals_px))
    if reverse:
        bounds = FiniteInterval(normal_length - 1 - bounds.maximum, normal_length - 1 - bounds.minimum)
    kernel = SPEC.transition_gap_px(query.boundary_axis_scale_px_per_mm.maximum)
    reference_rows = math.floor(previous_limit - .5)
    row_count = min(normal_length, math.ceil(bounds.maximum) + 2 * kernel + 2)
    if not kernel <= reference_rows < row_count - 4 * kernel:
        return None
    return CarrierSidePlan(query.query_id, bounds, row_count, reference_rows, kernel)


def carrier_exterior_plan(dimensions, trace_span, normal_span, scope):
    normal_length, trace_length = dimensions
    edges = tuple(_line_extent(boundary, normal_length) for boundary in (scope.domain.start, scope.domain.end))
    if any(item is None for item in edges):
        return None
    (left_id, left), (right_id, right) = sorted(edges, key=lambda item: item[1].center)
    if left.maximum >= right.minimum or not -.5 <= trace_span.minimum < trace_span.maximum <= trace_length - .5:
        return None
    stride = SPEC.local_window_px(scope.original_top_query.trace_axis_scale_px_per_mm.maximum)
    left_anchor = math.floor((min(left.minimum, trace_span.minimum) - 2 * stride) / stride)
    right_anchor = math.ceil((max(right.maximum, trace_span.maximum) + stride) / stride)
    anchors = tuple((identity, cell) for identity, cell in ((left_id, left_anchor), (right_id, right_anchor))
                    if 0 <= cell < trace_length // stride)
    target_first = math.ceil(trace_span.minimum - .5) // stride
    target_last = min(trace_length - 1, math.floor(trace_span.maximum + .5)) // stride
    first_cell = min(target_first, *(cell for _, cell in anchors)) if anchors else -1
    last_cell = max(target_last, *(cell for _, cell in anchors)) if anchors else -1
    if not anchors or not 0 <= first_cell < last_cell < trace_length // stride:
        return None
    trace_cells = tuple(sorted({trace // stride - first_cell for trace in scope.registered_trace_coordinates_px}))
    if (len(trace_cells) < 3 or not 0 <= trace_cells[0] < trace_cells[-1] <= last_cell - first_cell):
        return None
    top = _side_plan(scope.original_top_query, normal_span.minimum, normal_length, reverse=False)
    bottom = _side_plan(scope.original_bottom_query, normal_length - 1 - normal_span.maximum,
                        normal_length, reverse=True)
    if top is None or bottom is None or top.row_count + bottom.row_count > normal_length:
        return None
    return CarrierExteriorPlan(normal_length, (first_cell * stride, (last_cell + 1) * stride), trace_span,
        stride, trace_cells, tuple((identity, cell - first_cell) for identity, cell in anchors), top, bottom)


def _response_rows(plan, side, tile_shape):
    radius = side.kernel_width
    rows = np.arange(radius, tile_shape[0] - radius + 1)
    return ((rows - radius >= side.reference_row_count)
            & (rows >= side.search_interval_px.minimum) & (rows <= side.search_interval_px.maximum))


def _transition_components(response, plan, side):
    from .native_exterior_cross_support import NATIVE_CODE, _signed_flank_contrast

    center_rows = _response_rows(plan, side, response.shape)
    contrast = _signed_flank_contrast(response, side.kernel_width)
    components, _ = label(center_rows[:, None] & np.all(contrast >= NATIVE_CODE, axis=2))
    common = set.intersection(*(set(components[:, cell]) for cell in plan.core_trace_cells)) - {0}
    external = set().union(*(set(components[:, cell]) for _, cell in plan.external_trace_cells))
    identities = common & external
    if len(identities) != 1:
        return None
    identity, = identities
    return components == identity


def _match_carrier(transition, non_exterior, plan, side):
    if label(transition)[1] != 1 or not np.all(transition.any(axis=0)[list(plan.core_trace_cells)]):
        return None
    external = tuple(cell for _, cell in plan.external_trace_cells if np.any(transition[:, cell]))
    if not external or np.any(transition & ~_response_rows(plan, side, (side.row_count,))[:, None]):
        return None
    radius, stride = side.kernel_width, plan.cell_size
    trace_first = plan.source_trace_interval[0]
    labels, _ = label(non_exterior, structure=np.ones((3, 3), dtype=bool))
    possible = None
    points = []
    for cell in np.flatnonzero(transition.any(axis=0)):
        rows = np.flatnonzero(transition[:, cell])
        first, last = int(rows[0] + radius), int(rows[-1] + radius)
        points.append((trace_first + cell * stride + (stride - 1) / 2, FiniteInterval(first - .5, last + .5)))
        inward = set(labels[first:last+radius+1, cell*stride:(cell+1)*stride].ravel()) - {0}
        possible = inward if possible is None else possible.intersection(inward)
    if not possible or len(possible) != 1 or physical_line_region(
            tuple(points), math.tan(math.radians(SPEC.maximum_measurable_line_angle_degrees)),
            plan.protected_trace_interval_px.center) is None:
        return None
    identity, = possible
    objects = find_objects(labels)
    # A detached response that can span the original transition kernel still
    # contributes to protection. Smaller detached marks cannot extend the carrier.
    relevant = np.zeros(len(objects) + 1, dtype=bool)
    for index, extent in enumerate(objects, 1):
        relevant[index] = index == identity or max(axis.stop - axis.start for axis in extent) >= radius
    target_first = max(0, math.ceil(plan.protected_trace_interval_px.minimum - .5) - trace_first)
    target_stop = math.floor(plan.protected_trace_interval_px.maximum + .5) + 1 - trace_first
    material_rows = np.flatnonzero(np.any(relevant[labels[:, target_first:target_stop]], axis=1))
    return None if not material_rows.size else (external, int(material_rows[0]))


def _measure_side(source, plan, side):
    from .native_exterior_cross_support import _neighboring_exterior_bounds

    stride = plan.cell_size
    tiles = source.reshape(side.row_count, -1, stride, 3)
    transition = _transition_components(np.median(tiles, axis=2), plan, side)
    if transition is None:
        return None
    reference = tiles[:side.reference_row_count]
    minimum = reference.min(axis=(0, 2)).astype(np.int32)
    maximum = reference.max(axis=(0, 2)).astype(np.int32)
    low, high = _neighboring_exterior_bounds(minimum, maximum)
    raw = np.any((tiles < low[None, :, None, :]) | (tiles > high[None, :, None, :]), axis=3).reshape(source.shape[:2])
    connected = _match_carrier(transition, raw, plan, side)
    if connected is None:
        return None
    anchors, first_row = connected
    return CarrierSideObservation(_pack(transition), _pack(raw), tuple(map(tuple, minimum.tolist())),
                                  tuple(map(tuple, maximum.tolist())), anchors, first_row)


def observe_carrier_extent(pixels, plan):
    start, stop = plan.source_trace_interval
    top = _measure_side(pixels[:plan.top.row_count, start:stop], plan, plan.top)
    if top is None:
        return None
    bottom = _measure_side(pixels[-plan.bottom.row_count:, start:stop][::-1], plan, plan.bottom)
    if bottom is None or not set(top.exterior_anchor_cells).intersection(bottom.exterior_anchor_cells):
        return None
    return CarrierExteriorObservation(plan, top, bottom)


def validate_carrier_extent(observation, plan):
    if observation.plan != plan:
        raise ValueError('carrier extent changed the original photo and measurements')
    width = plan.source_trace_interval[1] - plan.source_trace_interval[0]
    cells = width // plan.cell_size
    for side, saved in ((plan.top, observation.top), (plan.bottom, observation.bottom)):
        transition = _unpack(saved.transition_mask_hex, (side.row_count - 2 * side.kernel_width + 1, cells))
        raw = _unpack(saved.non_exterior_mask_hex, (side.row_count, width))
        lo, hi = np.asarray(saved.reference_minimum), np.asarray(saved.reference_maximum)
        if (lo.shape != (cells, 3) or hi.shape != lo.shape or np.any((lo < 0) | (hi > 65535) | (lo > hi))
                or np.any(raw[:side.reference_row_count])
                or _match_carrier(transition, raw, plan, side) != (saved.exterior_anchor_cells, saved.first_material_row_px)):
            raise ValueError('carrier extent lost its connected native material or exterior')
    if (not set(observation.top.exterior_anchor_cells).intersection(observation.bottom.exterior_anchor_cells)
            or observation.protected_normal_interval_px.width <= 0):
        raise ValueError('the two carrier margins lack a common exterior beyond the photo')
