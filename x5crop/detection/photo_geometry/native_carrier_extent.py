"""Measure exposed carrier margins around a registered photo domain."""

from dataclasses import dataclass
import math

import numpy as np
from scipy.ndimage import find_objects, label

from ...domain import EvidenceState, FiniteInterval, ObservationId
from ..robust_statistics import twice_native_rgb_medians
from .model import BoundaryRole, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC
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

    def contour_work_limit(self, cells):
        return 64 * (cells + 1) * (cells + 1 + self.row_count)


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
    measured_sides: tuple[BoundaryRole, ...] = (BoundaryRole.TOP, BoundaryRole.BOTTOM)
    body_trace_coordinates_px: tuple[int, ...] = ()
    composition_work: int = 0
    composition_scratch_bytes: int = 0

    def __post_init__(self):
        if (any(type(x) is not int or x < 0 for x in (self.composition_work, self.composition_scratch_bytes))
                or bool(self.composition_work) != bool(self.composition_scratch_bytes)
                or self.composition_work and len(self.measured_sides) != 2):
            raise ValueError('composition requires a registered two-sided carrier read')
        if self.measured_sides not in ((BoundaryRole.TOP,), (BoundaryRole.BOTTOM,),
                                       (BoundaryRole.TOP, BoundaryRole.BOTTOM)):
            raise ValueError('carrier plan requires an ordered measured side')
        first, past = self.source_trace_interval
        if (self.body_trace_coordinates_px != tuple(sorted(set(self.body_trace_coordinates_px)))
                or any(not first <= trace < past for trace in self.body_trace_coordinates_px)):
            raise ValueError('carrier plan body traces left the original source span')

    @property
    def side_plans(self):
        return tuple(self.top if role == BoundaryRole.TOP else self.bottom for role in self.measured_sides)

    @property
    def body_witness_width(self):
        return self.cell_size * (len(self.external_trace_cells) + 2) + len(self.body_trace_coordinates_px)

    @property
    def value_visit_bound(self):
        width = self.source_trace_interval[1] - self.source_trace_interval[0]
        cells = width // self.cell_size
        return self.composition_work + sum(
            (160 * width + 4 * self.body_witness_width) * side.row_count + side.contour_work_limit(cells)
            for side in self.side_plans)

    @property
    def temporary_byte_bound(self):
        width = self.source_trace_interval[1] - self.source_trace_interval[0]
        rows = tuple(side.row_count for side in self.side_plans)
        return (88 * width * max(rows) + (2 * width + 2 * self.body_witness_width) * sum(rows)
                + 65536 + self.composition_scratch_bytes)


@dataclass(frozen=True, slots=True)
class CarrierSideObservation:
    transition_mask_hex: str
    non_exterior_mask_hex: str
    reference_minimum: tuple[tuple[int, int, int], ...]
    reference_maximum: tuple[tuple[int, int, int], ...]
    exterior_anchor_cells: tuple[int, ...]
    first_material_row_px: int
    last_signed_transition_row_px: int
    body_tile_masks_hex: tuple[tuple[int, str], ...]
    trace_body_masks_hex: tuple[tuple[int, str], ...]

    @property
    def retained_byte_bound(self):
        return (4096 + len(self.transition_mask_hex) + len(self.non_exterior_mask_hex) + 512 * len(self.reference_minimum)
                + sum(128 + len(mask) for _, mask in (*self.body_tile_masks_hex, *self.trace_body_masks_hex)))


@dataclass(frozen=True, slots=True)
class CarrierExteriorObservation:
    plan: CarrierExteriorPlan
    top: CarrierSideObservation | None
    bottom: CarrierSideObservation | None

    def __post_init__(self):
        roles = tuple(role for role, read in ((BoundaryRole.TOP, self.top), (BoundaryRole.BOTTOM, self.bottom))
                      if read is not None)
        if roles != self.plan.measured_sides:
            raise ValueError('carrier proof changed the original measured sides')

    @property
    def protected_normal_interval_px(self):
        top = -.5 if self.top is None else self.top.first_material_row_px - self.plan.top.kernel_width - .5
        bottom = -.5 if self.bottom is None else self.bottom.first_material_row_px - self.plan.bottom.kernel_width - .5
        return FiniteInterval(top, self.plan.source_normal_length - 1 - bottom)

    @property
    def retained_byte_bound(self):
        return 4096 + sum(read.retained_byte_bound for read in (self.top, self.bottom) if read is not None)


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


def _carrier_anchor_extents(scope, adjoining, normal_length):
    domain = scope.domain
    start, end = tuple(_line_extent(boundary, normal_length) for boundary in (domain.start, domain.end))
    if start is not None and end is not None:
        return start, end
    if domain.frame_ordinal == 1 and domain.start is None and end is not None:
        return None, end
    if domain.frame_ordinal == len(domain.role_observation_ids) // 2 and domain.end is None and start is not None:
        return start, None
    if len(adjoining) != 2:
        return ()
    before, after = (neighbor.domain for neighbor in adjoining)
    if any((neighbor.source_extent, neighbor.width_axis, neighbor.direction, neighbor.role_observation_ids,
            neighbor.phase_anchor_observation_ids, neighbor.integer_slot_offset) !=
           (domain.source_extent, domain.width_axis, domain.direction, domain.role_observation_ids,
            domain.phase_anchor_observation_ids, domain.integer_slot_offset)
           for neighbor in (before, after)):
        return ()
    if (before.frame_ordinal, after.frame_ordinal) != (domain.frame_ordinal - 1, domain.frame_ordinal + 1):
        return ()
    # Neighboring photo edges are exterior read anchors. They supply no
    # coordinate authority for the target photograph's own long ends.
    extents = tuple(_line_extent(boundary, normal_length) for boundary in (before.end, after.start))
    if any(item is None for item in extents):
        return ()
    left, right = sorted((item[1] for item in extents), key=lambda position: position.center)
    interior = domain.common_interior_px
    if interior is None or not left.maximum < interior.minimum <= interior.maximum < right.minimum:
        return ()
    return extents


def carrier_exterior_plan(dimensions, trace_span, normal_span, scope, *, adjoining=()):
    normal_length, trace_length = dimensions
    edges = _carrier_anchor_extents(scope, adjoining, normal_length)
    if not edges:
        return None
    start, end = edges
    left, right = (start, end) if scope.domain.direction > 0 else (end, start)
    if (left is not None and right is not None and left[1].maximum >= right[1].minimum
            or not -.5 <= trace_span.minimum < trace_span.maximum <= trace_length - .5):
        return None
    stride = SPEC.local_window_px(scope.original_top_query.trace_axis_scale_px_per_mm.maximum)
    candidates = []
    if left is not None:
        candidates.append((left[0], math.floor((min(left[1].minimum, trace_span.minimum) - 2 * stride) / stride)))
    if right is not None:
        candidates.append((right[0], math.ceil((max(right[1].maximum, trace_span.maximum) + stride) / stride)))
    anchors = tuple((identity, cell) for identity, cell in candidates if 0 <= cell < trace_length // stride)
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
        stride, trace_cells, tuple((identity, cell - first_cell) for identity, cell in anchors), top, bottom,
        body_trace_coordinates_px=scope.registered_trace_coordinates_px)


def _response_rows(plan, side, tile_shape):
    radius = side.kernel_width
    rows = np.arange(radius, tile_shape[0] - radius + 1)
    return ((rows - radius >= side.reference_row_count)
            & (rows >= side.search_interval_px.minimum) & (rows <= side.search_interval_px.maximum))


def _transition_components(tiles, plan, side):
    from .native_exterior_cross_support import NATIVE_CODE, _signed_flank_contrast

    center_rows = _response_rows(plan, side, tiles.shape)
    if not center_rows.any():
        return None
    radius = side.kernel_width
    if tiles.dtype == np.uint16 and 4 * 65535 * tiles.shape[0] <= 2**53:
        # Native medians are integers or half-integers. Both prefix sums
        # have exact differences for the same complete signed flank windows.
        eligible = np.flatnonzero(center_rows)
        first, past = int(eligible[0]), int(eligible[-1]) + 1
        response = twice_native_rgb_medians(tiles[first:past + 2 * radius - 1]) * .5
        contrast = _signed_flank_contrast(response, radius)
        supported = np.zeros((len(center_rows), tiles.shape[1]), dtype=bool)
        supported[first:past] = np.all(contrast >= NATIVE_CODE, axis=2)
    else:
        contrast = _signed_flank_contrast(np.median(tiles, axis=2), radius)
        supported = center_rows[:, None] & np.all(contrast >= NATIVE_CODE, axis=2)
    components, _ = label(supported)
    common = set.intersection(*(set(components[:, cell]) for cell in plan.core_trace_cells)) - {0}
    external = set().union(*(set(components[:, cell]) for _, cell in plan.external_trace_cells))
    identities = common & external
    return None if not identities else np.isin(components, tuple(identities))


def _contour_material(component, domain, identity, labels, plan, side):
    radius, stride = side.kernel_width, plan.cell_size
    trace_first = plan.source_trace_interval[0]
    possible = None
    points = []
    rows, cells = domain
    contour = component[domain] == identity
    supported = {cells.start + int(cell) for cell in np.flatnonzero(contour.any(axis=0))}
    external = {cell for _, cell in plan.external_trace_cells if cell in supported}
    if not external or not supported.issuperset(plan.core_trace_cells):
        return None
    for cell in sorted(supported):
        positions = np.flatnonzero(contour[:, cell - cells.start])
        first = int(positions[0] + rows.start + radius)
        last = int(positions[-1] + rows.start + radius)
        if cell in plan.core_trace_cells:
            points.append((trace_first + cell * stride + (stride - 1) / 2, FiniteInterval(first - .5, last + .5)))
        inward = set(labels[first:last+radius+1, cell*stride:(cell+1)*stride].ravel()) - {0}
        possible = inward if possible is None else possible.intersection(inward)
    maximum_slope = math.tan(math.radians(SPEC.maximum_measurable_line_angle_degrees))
    # The original sample cells establish the physical core. The full measured
    # continuation must still attach to that same material, including where the
    # carrier bends outside the original sampled span.
    if not possible or len(possible) != 1 or physical_line_region(
            tuple(points), maximum_slope, plan.protected_trace_interval_px.center) is None:
        return None
    material_id, = possible
    return material_id, external


def _match_carrier(transition, non_exterior, plan, side):
    if np.any(transition & ~_response_rows(plan, side, (side.row_count,))[:, None]):
        return None
    components, count = label(transition)
    if count == 0:
        return None
    boxes = find_objects(components)
    limit = side.contour_work_limit(transition.shape[1])
    work = 0
    for rows, cells in boxes:
        width = cells.stop - cells.start
        work += 64 * (width + 1) ** 2 + 4 * width * (rows.stop - rows.start)
        if work > limit:
            return None
    labels, _ = label(non_exterior, structure=np.ones((3, 3), dtype=bool))
    material_id = None
    common_anchors = {cell for _, cell in plan.external_trace_cells}
    for identity, domain in enumerate(boxes, 1):
        result = _contour_material(components, domain, identity, labels, plan, side)
        if result is None or material_id is not None and material_id != result[0]:
            return None
        material_id, anchors = result
        common_anchors.intersection_update(anchors)
        if not common_anchors:
            return None
    objects = find_objects(labels)
    # A detached response that can span the original transition kernel still
    # contributes to protection. Smaller detached marks cannot extend the carrier.
    relevant = np.zeros(len(objects) + 1, dtype=bool)
    for index, extent in enumerate(objects, 1):
        relevant[index] = index == material_id or max(axis.stop - axis.start for axis in extent) >= side.kernel_width
    trace_first = plan.source_trace_interval[0]
    target_first = max(0, math.ceil(plan.protected_trace_interval_px.minimum - .5) - trace_first)
    target_stop = math.floor(plan.protected_trace_interval_px.maximum + .5) + 1 - trace_first
    material_rows = np.flatnonzero(np.any(relevant[labels[:, target_first:target_stop]], axis=1))
    if not material_rows.size:
        return None
    anchors = tuple(sorted(common_anchors))
    stride = plan.cell_size
    frontier = set(plan.core_trace_cells).intersection((0, transition.shape[1] - 1))
    body_tiles = tuple((cell, _pack(labels[:, cell * stride:(cell + 1) * stride] == material_id))
                       for cell in sorted(frontier.union(anchors)))
    body_at_traces = tuple((trace, _pack(labels[:, trace - trace_first] == material_id))
                           for trace in plan.body_trace_coordinates_px)
    last_transition = int(np.flatnonzero(transition.any(axis=1))[-1] + side.kernel_width)
    return anchors, int(material_rows[0]), last_transition, body_tiles, body_at_traces


def _measure_side(source, plan, side):
    from .native_exterior_cross_support import _neighboring_exterior_bounds, _outside_exterior_tiles

    stride = plan.cell_size
    tiles = source.reshape(side.row_count, -1, stride, 3)
    transition = _transition_components(tiles, plan, side)
    if transition is None:
        return None
    reference = tiles[:side.reference_row_count]
    minimum = reference.min(axis=(0, 2)).astype(np.int32)
    maximum = reference.max(axis=(0, 2)).astype(np.int32)
    low, high = _neighboring_exterior_bounds(minimum, maximum)
    raw = _outside_exterior_tiles(tiles, low, high).reshape(source.shape[:2])
    connected = _match_carrier(transition, raw, plan, side)
    if connected is None:
        return None
    return CarrierSideObservation(_pack(transition), _pack(raw), tuple(map(tuple, minimum.tolist())),
                                  tuple(map(tuple, maximum.tolist())), *connected)


def observe_carrier_extent(pixels, plan):
    start, stop = plan.source_trace_interval
    top = bottom = None
    if BoundaryRole.TOP in plan.measured_sides:
        top = _measure_side(pixels[:plan.top.row_count, start:stop], plan, plan.top)
        if top is None:
            return None
    if BoundaryRole.BOTTOM in plan.measured_sides:
        bottom = _measure_side(pixels[-plan.bottom.row_count:, start:stop][::-1], plan, plan.bottom)
        if bottom is None:
            return None
    if top is not None and bottom is not None and not set(top.exterior_anchor_cells).intersection(bottom.exterior_anchor_cells):
        return None
    return CarrierExteriorObservation(plan, top, bottom)


def validate_carrier_extent(observation, plan):
    if observation.plan != plan:
        raise ValueError('carrier extent changed the original photo and measurements')
    width = plan.source_trace_interval[1] - plan.source_trace_interval[0]
    cells = width // plan.cell_size
    for side, saved in ((plan.top, observation.top), (plan.bottom, observation.bottom)):
        if saved is None:
            continue
        transition = _unpack(saved.transition_mask_hex, (side.row_count - 2 * side.kernel_width + 1, cells))
        raw = _unpack(saved.non_exterior_mask_hex, (side.row_count, width))
        lo, hi = np.asarray(saved.reference_minimum), np.asarray(saved.reference_maximum)
        if (lo.shape != (cells, 3) or hi.shape != lo.shape or np.any((lo < 0) | (hi > 65535) | (lo > hi))
                or np.any(raw[:side.reference_row_count])
                or _match_carrier(transition, raw, plan, side) != (saved.exterior_anchor_cells,
                    saved.first_material_row_px, saved.last_signed_transition_row_px,
                    saved.body_tile_masks_hex, saved.trace_body_masks_hex)):
            raise ValueError('carrier extent lost its connected native material or exterior')
    if (observation.top is not None and observation.bottom is not None
            and not set(observation.top.exterior_anchor_cells).intersection(observation.bottom.exterior_anchor_cells)
            or observation.protected_normal_interval_px.width <= 0):
        raise ValueError('the two carrier margins lack a common exterior beyond the photo')
