"""Physical protection, fixed output windows, and content coverage."""

from __future__ import annotations

from dataclasses import dataclass, replace
import math
from struct import Struct

from ...domain import Box, EvidenceState, FiniteInterval, WorkspaceExtent
from ...geometry.convex import (
    ConvexPolygon,
    clip_convex_polygon_to_bounds,
    convex_hull,
    signed_area,
)
from ...run_local_identity import run_local_id
from ..source_core import SourceLaneEvidence
from .boundary_geometry import boundary_line_at_state
from .line_observations import PhysicalLineRegion, SourceCoordinateLine
from .native_terminal_stock_protection import terminal_stock_protections
from .template_feasible_geometry import (
    FeasiblePlacementProjection,
    JointFrameState,
    placement_projection_id,
)
from .model import (
    BoundaryAxis,
    BoundaryRole,
    PositionSource,
)
from .output_model import (
    BoundaryProtectionFact,
    CommonOutputFootprint,
    CommonOutputMemberBudget,
    DirectUseBudgetAssessment,
    EnclosingSupportApertureRisk,
    FootprintSaturationFact,
    FootprintSaturationKind,
    FrameBoundaryGeometry,
    JointPlacementEnvelope,
    OutputBoundaryUse,
    OutputFootprint,
    common_window_basis,
    visible_spans,
    fixed_output_rectangle,
    fixed_output_coverage,
    native_window_preference,
    footprint_outside_authority_sides,
    footprint_overflow_px,
    sampling_authority_bounds,
    source_boundary_sides,
)
from .template_placement import FormatPlacement, TemplateFrame
from .template_measurement_plan_model import MAX_CROSS_PAIRS
from .template_common_source_size import CommonSourceSizeProof
from .template_photo_frame_output_size import NativePhotoFrameOutputSizeProof, NativeSourceOutputSizeProof, NativeCommonOutputSizeProof
from .template_cross_model import (
    CrossLineProjectionBasis,
    CrossRoleBinding,
)
from .template_cross_output_membership import scoped_enclosing_veto_indices
from .trace_support import PIXEL_CENTER_EXTENT_PX, PIXEL_CENTER_HALF_EXTENT_PX
from .robust_line_fit import (
    LINE_REGION_ARITHMETIC_EPSILON_PX, _clip_line_region, physical_line_region_at_positions,
)


_ROLES = (
    BoundaryRole.START,
    BoundaryRole.END,
    BoundaryRole.TOP,
    BoundaryRole.BOTTOM,
)
_NO_BOUNDARY_EXPANSION = dict.fromkeys(_ROLES, 0.0)

# Allow 1 KiB per entry for the exact key, value, and dictionary storage.
_SUPPORT_DEPARTURE_CACHE_ENTRIES = 512
SUPPORT_DEPARTURE_CACHE_BYTES = 1024 * _SUPPORT_DEPARTURE_CACHE_ENTRIES
# The two footprint passes and the residual closure never overlap. Reuse
# halves of that reservation for exact lines (1 KiB) and polygons (2 KiB).
_FRAME_LINE_LIMIT = SUPPORT_DEPARTURE_CACHE_BYTES // (2 * 1024)
_PROTECTED_HULL_LIMIT = SUPPORT_DEPARTURE_CACHE_BYTES // (2 * 2048)
_PROTECTED_HULL_KEY = Struct("=7d")


def _frame(placement: FormatPlacement, lane_ordinal: int) -> TemplateFrame:
    if not isinstance(placement, FormatPlacement):
        raise TypeError("template output requires a format placement")
    if lane_ordinal <= 0 or lane_ordinal > placement.output_slot_count:
        raise ValueError("template output ordinal is outside the placement")
    scope = placement.photo_frame_measurement_scope
    if scope is not None and lane_ordinal != scope.domain.frame_ordinal:
        raise ValueError("scoped placement cannot output an unobserved Frame ordinal")
    frame = placement.frames[lane_ordinal - 1]
    if frame.lane_ordinal != lane_ordinal:
        raise ValueError("template frame ordinal disagrees with placement")
    return frame


def _state_corner_hull(corners: ConvexPolygon) -> ConvexPolygon:
    """Order an axis-aligned rectangle without sorting its four corners."""

    first, second, third, fourth = corners
    if (first[0] == second[0] and third[0] == fourth[0]
            and first[1] == fourth[1] and second[1] == third[1]):
        second, fourth = fourth, second
    elif not (first[0] == fourth[0] and second[0] == third[0]
            and first[1] == second[1] and third[1] == fourth[1]):
        return convex_hull(corners)

    if first[0] > second[0]:
        first, second, third, fourth = second, first, fourth, third
    if first[1] > fourth[1]:
        first, second, third, fourth = fourth, third, second, first
    # Same lexicographic origin and CCW order as the general hull. Retain
    # its validation for underflow, degenerate or nonfinite coordinates.
    product = (second[0] - first[0]) * (fourth[1] - first[1])
    ordered = (first, second, third, fourth)
    if 0.0 < product < math.inf and signed_area(ordered) > 0.0:
        return ordered
    return convex_hull(corners)


@dataclass(frozen=True, slots=True)
class _EnclosingProtection:
    """One state. Keep span-wide diagnostic maxima separate from local corner offsets."""

    start: float
    end: float
    top: float
    bottom: float
    top_start: float
    top_end: float
    bottom_start: float
    bottom_end: float

    def __getitem__(self, role: BoundaryRole) -> float:
        return getattr(self, role.value)


_StateProtection = dict[BoundaryRole, float] | _EnclosingProtection


def _state_footprint(
    placement: FormatPlacement,
    frame: TemplateFrame,
    state: JointFrameState,
    *,
    apply_residual: bool = False,
    residuals: _StateProtection | None = None,
    line_at_state=None,
    protected_hulls=None,
) -> ConvexPolygon:
    """Materialize one feasible state's four boundary intersections."""

    if line_at_state is None:
        boundaries = _canonical_boundaries(frame)

        def line_at_state(role, position, slope):
            return boundary_line_at_state(boundaries[role], position_px=position, enclosing_support_slope=slope)

    if apply_residual:
        if residuals is None:
            raise ValueError("boundary protection requires the complete frame reference set")
        expansions = residuals
    else:
        expansions = _NO_BOUNDARY_EXPANSION
    direction = placement.sequence_fit.template.direction
    if isinstance(expansions, _EnclosingProtection):
        start_pad, end_pad = expansions.start, expansions.end
    else:
        start_pad, end_pad = expansions[BoundaryRole.START], expansions[BoundaryRole.END]
    start_px = state.sequence_start_px - direction * start_pad
    end_px = state.sequence_end_px + direction * end_pad
    if isinstance(expansions, _EnclosingProtection):
        # Each corner carries its own outward extrapolation. The chord
        # between them encloses the convex outward error at every trace.
        slope = state.enclosing_support_slope
        top_start = state.top_at_lane_reference_px - expansions.top_start
        top_end = state.top_at_lane_reference_px - expansions.top_end
        bottom_end = state.bottom_at_lane_reference_px + expansions.bottom_end
        bottom_start = state.bottom_at_lane_reference_px + expansions.bottom_start
        # Distinct feasible states can expand to exactly the same protected
        # lines. Keep both offsets on each side, and the sign of every zero.
        if protected_hulls is not None and slope is not None:
            key = _PROTECTED_HULL_KEY.pack(start_px, end_px, slope, top_start, top_end, bottom_end, bottom_start)
            prior = protected_hulls.get(key)
            if prior is not None:
                return prior
        start = line_at_state(BoundaryRole.START, start_px, None)
        end = line_at_state(BoundaryRole.END, end_px, None)
        polygon = _state_corner_hull((
            line_at_state(BoundaryRole.TOP, top_start, slope).intersection(start),
            line_at_state(BoundaryRole.TOP, top_end, slope).intersection(end),
            line_at_state(BoundaryRole.BOTTOM, bottom_end, slope).intersection(end),
            line_at_state(BoundaryRole.BOTTOM, bottom_start, slope).intersection(start),
        ))
        if protected_hulls is not None and slope is not None and len(protected_hulls) < _PROTECTED_HULL_LIMIT:
            protected_hulls[key] = polygon
        return polygon
    start = line_at_state(BoundaryRole.START, start_px, None)
    end = line_at_state(BoundaryRole.END, end_px, None)
    top = line_at_state(
        BoundaryRole.TOP, state.top_at_lane_reference_px - expansions[BoundaryRole.TOP], state.enclosing_support_slope,
    )
    bottom = line_at_state(
        BoundaryRole.BOTTOM, state.bottom_at_lane_reference_px + expansions[BoundaryRole.BOTTOM],
        state.enclosing_support_slope,
    )
    return _state_corner_hull((
        top.intersection(start), top.intersection(end), bottom.intersection(end), bottom.intersection(start),
    ))


def _footprint(
    placement: FormatPlacement,
    frame: TemplateFrame,
    projection: FeasiblePlacementProjection,
    *,
    apply_residual: bool = False,
    protected_states: tuple[_StateProtection, ...] | None = None,
    source_extent: WorkspaceExtent | None = None,
    reuse_frame_geometry: bool = False,
) -> ConvexPolygon:
    """Materialize only same-state boundary intersections."""

    if projection.placement_id != placement.placement_id:
        raise ValueError("joint projection belongs to another placement")
    states = projection.states_for_frame(frame.lane_ordinal)
    if protected_states is not None and not apply_residual:
        raise ValueError("prepared protection requires a protected footprint")
    residuals = protected_states if protected_states is not None else (
        _frame_boundary_residuals(placement, frame, states, source_extent=source_extent)
        if apply_residual else (None,) * len(states)
    )
    boundaries = _canonical_boundaries(frame)
    lines = {}
    protected_hulls = {} if reuse_frame_geometry and apply_residual else None

    def line_at_state(role, position, slope):
        key = (role, float(position).hex() if position == 0.0 else position,
               float(slope).hex() if slope == 0.0 else slope)
        if reuse_frame_geometry:
            previous = lines.get(key)
            if previous is not None:
                return previous
        else:
            previous = lines.get(role)
            if previous is not None and previous[0] == key:
                return previous[1]
        line = boundary_line_at_state(boundaries[role], position_px=position, enclosing_support_slope=slope)
        if not reuse_frame_geometry:
            lines[role] = key, line
        elif len(lines) < _FRAME_LINE_LIMIT:
            lines[key] = line
        return line

    return convex_hull(
        tuple(
            point
            for state, state_residuals in zip(states, residuals, strict=True)
            for point in _state_footprint(
                placement,
                frame,
                state,
                apply_residual=apply_residual,
                residuals=state_residuals,
                line_at_state=line_at_state,
                protected_hulls=protected_hulls,
            )
        )
    )


def _maximum_same_state_cross_alignment_padding_px(
    placement: FormatPlacement,
    protected_states: tuple[_StateProtection, ...],
) -> float | None:
    """Bound added top+bottom line padding in one feasible support state."""

    if (
        placement.cross_fit.boundary_use
        != OutputBoundaryUse.ENCLOSING_SUPPORT_PAIR
    ):
        return None
    return max(residuals.top + residuals.bottom for residuals in protected_states)


def _line_outward_expansion_px(
    line: SourceCoordinateLine,
    role: BoundaryRole,
    footprint: ConvexPolygon,
) -> float:
    """Measure cross expansion in the same source-axis units as H."""
    projections = tuple(
        line.normal_x * x + line.normal_y * y for x, y in footprint
    )
    cross_normal = abs(
        line.normal_y
        if line.source_axis_long == BoundaryAxis.X
        else line.normal_x
    )
    if role == BoundaryRole.TOP:
        return max(0.0, line.offset_px - min(projections)) / cross_normal
    if role == BoundaryRole.BOTTOM:
        return max(0.0, max(projections) - line.offset_px) / cross_normal
    raise ValueError("aperture risk requires one cross role")


def _enclosing_support_aperture_risk(
    placement: FormatPlacement,
    frame: TemplateFrame,
    projection: FeasiblePlacementProjection,
    *, requested: ConvexPolygon,
) -> EnclosingSupportApertureRisk | None:
    """Bound output against every authorized same-state aperture center."""

    if (
        placement.cross_fit.boundary_use
        != OutputBoundaryUse.ENCLOSING_SUPPORT_PAIR
    ):
        return None
    states = projection.states_for_frame(frame.lane_ordinal)
    return _support_window_risk(placement, frame, _support_positions(states), requested, len(states))


def _same_sequence_factor(first, state):
    return (state.sequence_start_px is first.sequence_start_px
            and state.sequence_end_px is first.sequence_end_px)


def _same_cross_factor(first, state):
    return (state.top_at_lane_reference_px is first.top_at_lane_reference_px
            and state.bottom_at_lane_reference_px is first.bottom_at_lane_reference_px
            and state.enclosing_support_slope is first.enclosing_support_slope)


def _cross_factor_stride(states):
    return next((i for i, state in enumerate(states)
                 if not _same_sequence_factor(states[0], state)), len(states))


def _support_positions(states):
    """Skip only the identical Cross factors of a Cartesian projection."""
    stride = _cross_factor_stride(states)
    for i, state in enumerate(states):
        if i >= stride and _same_cross_factor(states[i % stride], state):
            continue
        yield state.top_at_lane_reference_px, state.bottom_at_lane_reference_px, state.enclosing_support_slope


def _support_window_risk(placement, frame, positions, requested, state_count):
    canonical_height = (
        placement.cross_fit.bottom_canonical_px
        - placement.cross_fit.top_canonical_px
    )
    authority = placement.enclosing_support_aperture_authority
    calibrated_offset = (
        authority.effective_center_offset_px
        if authority.state == EvidenceState.SUPPORTED
        else None
    )
    boundaries = _canonical_boundaries(frame)
    top_expansion = 0.0
    bottom_expansion = 0.0
    offset_minimum = math.inf
    offset_maximum = -math.inf
    for top, bottom, slope in positions:
        span = bottom - top
        if span < canonical_height - 1.0e-8:
            raise ValueError("enclosing support state does not contain H")
        slack = 0.5 * max(0.0, span - canonical_height)
        offset = calibrated_offset or FiniteInterval(-slack, slack)
        if offset.minimum < -slack - 1.0e-8 or offset.maximum > slack + 1.0e-8:
            raise ValueError(
                "calibrated aperture center leaves enclosing support state"
            )
        offset_minimum = min(offset_minimum, offset.minimum)
        offset_maximum = max(offset_maximum, offset.maximum)
        support_midpoint = 0.5 * (top + bottom)
        if slope is None:
            raise ValueError("enclosing support state lost its shared slope")
        top_line = boundary_line_at_state(
            boundaries[BoundaryRole.TOP],
            position_px=(
                support_midpoint
                + offset.maximum
                - 0.5 * canonical_height
            ),
            enclosing_support_slope=slope,
        )
        bottom_line = boundary_line_at_state(
            boundaries[BoundaryRole.BOTTOM],
            position_px=(
                support_midpoint
                + offset.minimum
                + 0.5 * canonical_height
            ),
            enclosing_support_slope=slope,
        )
        top_expansion = max(
            top_expansion,
            _line_outward_expansion_px(
                top_line,
                BoundaryRole.TOP,
                requested,
            ),
        )
        bottom_expansion = max(
            bottom_expansion,
            _line_outward_expansion_px(
                bottom_line,
                BoundaryRole.BOTTOM,
                requested,
            ),
        )
    center_offset = FiniteInterval(offset_minimum, offset_maximum)
    return EnclosingSupportApertureRisk(
        aperture_authority_id=authority.authority_id,
        aperture_authority_state=authority.state,
        canonical_height_px=canonical_height,
        center_offset_interval_px=center_offset,
        maximum_center_shift_px=max(
            abs(center_offset.minimum),
            abs(center_offset.maximum),
        ),
        top_expansion_px=top_expansion,
        bottom_expansion_px=bottom_expansion,
        feasible_state_count=state_count,
    )


def _canonical_boundaries(
    frame: TemplateFrame,
) -> dict[BoundaryRole, FrameBoundaryGeometry]:
    return {
        BoundaryRole.START: frame.start,
        BoundaryRole.END: frame.end,
        BoundaryRole.TOP: frame.top,
        BoundaryRole.BOTTOM: frame.bottom,
    }


def _maximum_abs_slope(direction: FiniteInterval | None) -> float:
    return 0.0 if direction is None else max(
        abs(math.tan(math.radians(angle)))
        for angle in (direction.minimum, direction.maximum)
    )


def _sequence_outward_departure(
    role: BoundaryRole,
    positions: FiniteInterval,
    state_position: float,
    direction: int,
) -> float:
    outward_positive = (role == BoundaryRole.END) == (direction > 0)
    return (
        positions.maximum - state_position if outward_positive
        else state_position - positions.minimum
    )


def _sequence_raw_outward_departure(frame, boundary, state, direction):
    evidence = boundary.line_evidence
    connection = None if evidence is None else evidence.sequence_connection_constraint
    if connection is None:
        return None
    native_position = state.sequence_start_px if boundary.role == BoundaryRole.START else state.sequence_end_px
    if evidence.physical_position_offset_px != FiniteInterval.exact(0.0):
        parents = tuple(b for b in (frame.start,frame.end) if b.line_evidence is not None
            and b.line_evidence.observation_id == evidence.observation_id
            and b.line_evidence.physical_position_offset_px == FiniteInterval.exact(0.0))
        if len(parents) != 1:
            raise ValueError("inferred Sequence raw protection lost its same-state direct parent")
        native_position = state.sequence_start_px if parents[0].role == BoundaryRole.START else state.sequence_end_px
    return _sequence_outward_departure(boundary.role,connection.raw_position_interval_px,native_position,direction)


def _sequence_line_extent(
    boundary: FrameBoundaryGeometry,
    cross_span: FiniteInterval,
    reachable_positions: FiniteInterval | None,
) -> tuple[FiniteInterval | None, float]:
    """Prepare one frame's correlated line-family bounds once for all states."""
    evidence = boundary.line_evidence
    if evidence is None:
        return None, 0.0
    fit = evidence.fit_position_interval_px
    fit_minimum = max(fit.minimum, reachable_positions.minimum) if reachable_positions else fit.minimum
    fit_maximum = min(fit.maximum, reachable_positions.maximum) if reachable_positions else fit.maximum
    positions = [
        position - math.tan(math.radians(angle)) * (trace - evidence.reference_trace_px)
        for position in ((fit_minimum, fit_maximum) if fit_minimum <= fit_maximum else ())
        for angle in (evidence.fit_direction_interval_degrees.minimum, evidence.fit_direction_interval_degrees.maximum)
        for trace in (cross_span.minimum, cross_span.maximum)
    ]
    slope = _maximum_abs_slope(evidence.fit_direction_interval_degrees) if positions else 0.0
    region = evidence.effective_physical_line_region
    offset = evidence.physical_position_offset_px
    if region is not None and reachable_positions is not None:
        region = physical_line_region_at_positions(region, offset, reachable_positions)
        if region is None:
            raise ValueError("sequence physical line contradicts native reachable positions")
        offset = FiniteInterval.exact(0.0)
    if region is not None:
        for trace in (cross_span.minimum, cross_span.maximum):
            interval = region.project(trace)
            positions.extend((
                interval.minimum + offset.minimum,
                interval.maximum + offset.maximum,
            ))
        slope = max(slope, *(abs(value) for _, value in region.vertices))
    if not positions:
        return None, 0.0
    return FiniteInterval(min(positions), max(positions)), slope


def _cross_binding_for_role(
    placement: FormatPlacement, role: BoundaryRole,
) -> CrossRoleBinding:
    cross = placement.cross_fit
    direct = {item.role: item for item in cross.direct_bindings}
    if role in direct:
        return direct[role]
    inferred = next((item for item in cross.inferred_bindings if item.role == role), None)
    sources = () if inferred is None else tuple(
        item for item in cross.direct_bindings
        if item.observation_id in inferred.source_observation_ids
    )
    if len(sources) != 1:
        raise ValueError("inferred aperture role lacks one direct source")
    return sources[0]


def _aperture_protection_closure(
    signed_departures: dict[BoundaryRole, float],
    slopes: dict[BoundaryRole, float],
) -> tuple[float, float]:
    """Bound the four actual side requirements without mixing their extrema.

    With a_s=k+d_s and b_t=k+d_t, the least outer bounds satisfy
    X=max(k, a_s+m_s*Y), Y=max(k, b_t+n_t*X). Substitution gives four
    affine cycles, each bounded by (a_s+m_s*b_t)/(1-m_s*n_t).
    Keep every side's signed departure and complete slope together; the pixel
    floor, raw trace admission and individual expansions remain unchanged.
    """
    pixel = PIXEL_CENTER_EXTENT_PX
    sequence_roles = (BoundaryRole.START, BoundaryRole.END)
    cross_roles = (BoundaryRole.TOP, BoundaryRole.BOTTOM)
    dx = pixel
    for sequence_role in sequence_roles:
        a = pixel + signed_departures[sequence_role]
        m = slopes[sequence_role]
        dx = max(dx, a + m * pixel)
        for cross_role in cross_roles:
            b = pixel + signed_departures[cross_role]
            n = slopes[cross_role]
            denominator = 1.0 - m * n
            if denominator <= 0.0:
                raise ValueError("aperture protection has no bounded two-axis closure")
            dx = max(dx, (a + m * b) / denominator)
    dy = max(pixel, *(pixel + signed_departures[role] + slopes[role] * dx
                      for role in cross_roles))
    return dx, dy


def _visible_projection_span(span: FiniteInterval, source_length: int) -> FiniteInterval:
    """Bound observable line support before taking its orthogonal hull.

    For overlapping intervals, (A + padding) intersect S is contained in
    (A intersect S) + padding. The ordinary outward closure still supplies
    the entire padding. If A misses S, padding may bridge that gap, so retain
    the original span. Only true TIFF pixel-cell limits enter this bound.
    """
    lower = max(span.minimum, -PIXEL_CENTER_HALF_EXTENT_PX)
    upper = min(span.maximum, source_length-PIXEL_CENTER_HALF_EXTENT_PX)
    return FiniteInterval(lower, upper) if lower <= upper else span


def _measured_opposite_extent(boundary, extent, slope, positions, support, measured):
    """Combine two outer bounds on a translated line. Never modify a direct or raw departure."""
    if (measured is None or extent is None or boundary.position_source == PositionSource.OBSERVED_TRANSITION
            or boundary.line_evidence is None or boundary.line_evidence.physical_position_offset_px.contains(0.)):
        return extent
    cell, traces = measured
    # The two original stock traces enclose a straight boundary. Continue
    # the entire slope interval outside those traces to protect tilted corners.
    if (not traces.minimum < boundary.reference_trace_px < traces.maximum
            or not cell.contains(positions.minimum) or not cell.contains(positions.maximum)
            or not cell.contains(boundary.canonical_position_px)):
        return extent
    reach = slope * max(0., traces.minimum-support.minimum, support.maximum-traces.maximum)
    lower, upper = max(extent.minimum, cell.minimum-reach), min(extent.maximum, cell.maximum+reach)
    if lower > upper:
        raise ValueError("inferred line misses the original stock compartment")
    return FiniteInterval(lower, upper)


def _frame_boundary_residuals(
    placement: FormatPlacement,
    frame: TemplateFrame,
    states: tuple[JointFrameState, ...],
    *, source_extent: WorkspaceExtent | None = None, reuse_support_departures: bool = False,
    measured_opposite: tuple[FiniteInterval, FiniteInterval] | None = None,
) -> tuple[_StateProtection, ...]:
    """Close protective spans without another geometry solver.

    The line-family support is Lipschitz in the other axis's expansion.
    Solve that two-variable outer bound analytically. Raw trace admission is
    shared by all reference states, including their convex interior. Every
    further pass must admit a new registered endpoint; no numerical fixed-point
    iteration or pixel query is involved.
    """
    cross = placement.cross_fit
    enclosing = cross.boundary_use == OutputBoundaryUse.ENCLOSING_SUPPORT_PAIR
    direction = placement.sequence_fit.template.direction
    sequence_span = FiniteInterval(
        min(frame.start.full_position_interval_px.minimum, frame.end.full_position_interval_px.minimum),
        max(frame.start.full_position_interval_px.maximum, frame.end.full_position_interval_px.maximum),
    )
    cross_span = FiniteInterval(frame.top.full_position_interval_px.minimum,
                              frame.bottom.full_position_interval_px.maximum)
    if enclosing:
        cross_positions = tuple(
            position + float(state.enclosing_support_slope) * (trace - frame.top.reference_trace_px)
            for state in states
            for position in (state.top_at_lane_reference_px, state.bottom_at_lane_reference_px)
            for trace in (sequence_span.minimum, sequence_span.maximum)
        )
        cross_span = FiniteInterval(min(cross_positions), max(cross_positions))
    if not enclosing and source_extent is not None:
        sequence_span = _visible_projection_span(sequence_span,
            source_extent.width if placement.width_axis == BoundaryAxis.X else source_extent.height)
        cross_span = _visible_projection_span(cross_span,
            source_extent.height if placement.height_axis == BoundaryAxis.Y else source_extent.width)
    reachable_positions = {
        BoundaryRole.START: FiniteInterval(min(state.sequence_start_px for state in states),
                                          max(state.sequence_start_px for state in states)),
        BoundaryRole.END: FiniteInterval(min(state.sequence_end_px for state in states),
                                        max(state.sequence_end_px for state in states)),
    }
    bindings = {role: _cross_binding_for_role(placement, role)
                for role in (BoundaryRole.TOP, BoundaryRole.BOTTOM)}
    connections = {role: placement.support_connection_for(binding.observation_id)
                   for role, binding in bindings.items()}
    support_limits = ({role: _support_direction_limits(binding, connections[role])
                       for role, binding in bindings.items()} if enclosing else {})
    cross_departures = {} if reuse_support_departures else None
    direction_departures = {} if reuse_support_departures else None

    def cross_departure(role, state, slope):
        if cross_departures is None:
            return _support_cross_outward_departure_px(placement, frame, state, role, sequence_span)
        position = state.top_at_lane_reference_px if role == BoundaryRole.TOP else state.bottom_at_lane_reference_px
        key = (role, float(position).hex() if position == 0.0 else position,
               slope.hex() if slope == 0.0 else slope)
        cached = cross_departures.get(key)
        if cached is not None:
            return cached
        value = _support_cross_outward_departure_px(placement, frame, state, role, sequence_span)
        if len(cross_departures) + len(direction_departures) < _SUPPORT_DEPARTURE_CACHE_ENTRIES:
            cross_departures[key] = value
        return value

    def direction_departure(role, slope, support):
        if direction_departures is None:
            return _span_departure(support_limits[role], slope, support)
        lower, upper = support.minimum, support.maximum
        key = (role, slope.hex() if slope == 0.0 else slope,
               float(lower).hex() if lower == 0.0 else lower,
               float(upper).hex() if upper == 0.0 else upper)
        cached = direction_departures.get(key)
        if cached is not None:
            return cached
        value = _span_departure(support_limits[role], slope, support)
        if len(cross_departures) + len(direction_departures) < _SUPPORT_DEPARTURE_CACHE_ENTRIES:
            direction_departures[key] = value
        return value
    aperture_extents: dict[tuple[BoundaryRole, FiniteInterval], tuple[float, ...]] = {}

    def aperture_extent(role: BoundaryRole, support: FiniteInterval) -> tuple[float, ...]:
        if source_extent is not None:
            support = _visible_projection_span(support,
                source_extent.width if placement.width_axis == BoundaryAxis.X else source_extent.height)
        key = role, support
        if key not in aperture_extents:
            positions = _aperture_binding_positions(
                bindings[role], lane_reference_trace_px=cross.lane_reference_trace_px,
                support=support, line_projection_basis=cross.line_projection_basis,
            )
            aperture_extents[key] = () if not positions else (min(positions), max(positions))
        return aperture_extents[key]

    statistical = cross.line_projection_basis == CrossLineProjectionBasis.RETAINED_REVIEW_STATISTICAL_FIT
    cross_slopes = {role: _maximum_abs_slope(
        binding.fit_direction_interval_degrees if statistical else binding.full_direction_interval_degrees
    ) for role, binding in bindings.items()}
    orientation_slope = (
        max((_maximum_abs_slope(binding.fit_direction_interval_degrees)
             for binding in cross.direct_bindings), default=0.0)
        if not enclosing and cross.direct_pair and len(cross.direct_bindings) == 2 else 0.0
    )
    sequence_extents = {
        boundary.role: _sequence_line_extent(
            boundary, cross_span, reachable_positions[boundary.role],
        )
        for boundary in (frame.start, frame.end)
    }
    if measured_opposite is not None:
        for boundary in (frame.start, frame.end):
            extent, slope = sequence_extents[boundary.role]
            bounded = _measured_opposite_extent(boundary, extent, slope, reachable_positions[boundary.role],
                                                 cross_span, measured_opposite)
            sequence_extents[boundary.role] = bounded, slope
    terminal_extents = {
        item.role: item.output_normal_px if item.applies_to_placement(placement) else item.required_source_normal_px
        for item in terminal_stock_protections(placement)
        if item.at_frame(frame.lane_ordinal, placement.output_slot_count)
    }
    scope = getattr(placement, 'photo_frame_measurement_scope', None)
    scoped_native_spans = {} if scope is None or not orientation_slope else {
        native.observation.observation_id: FiniteInterval(traces[0] - .5, traces[-1] + .5)
        for native in (scope.domain.start, scope.domain.end) if native is not None and native.coordinate_authorized
        if (traces := native.fact.trace_coordinates_px)
    }
    scoped_extrapolations = {}
    for boundary in (frame.start, frame.end):
        if boundary.position_source != PositionSource.OBSERVED_TRANSITION:
            continue
        evidence = boundary.line_evidence
        measured = None if evidence is None else scoped_native_spans.get(evidence.observation_id)
        if measured is None or evidence.effective_physical_line_region is None:
            continue
        # Protect every native direction within the original measurement span.
        # Beyond either end, start the extra angular allowance at its actual
        # native position. The inferred opposite keeps its complete allowance.
        outward_extents = []
        for edge, uncovered in ((measured.minimum, measured.minimum - cross_span.minimum),
                                (measured.maximum, cross_span.maximum - measured.maximum)):
            if uncovered > 0.0:
                extent, _ = _sequence_line_extent(boundary, FiniteInterval.exact(edge), reachable_positions[boundary.role])
                pad = orientation_slope * uncovered
                outward_extents.append(FiniteInterval(extent.minimum - pad, extent.maximum + pad))
        scoped_extrapolations[boundary.role] = tuple(outward_extents)
    cross_positions = {} if enclosing else {
        role: aperture_extent(role, sequence_span)
        for role in bindings
    }
    bases: list[dict[BoundaryRole, float]] = []
    departures: list[dict[BoundaryRole, float]] = []
    slopes: list[dict[BoundaryRole, float]] = []
    source_positions: list[dict[BoundaryRole, float]] = []
    # Joint projection repeats immutable factors, sometimes in an incomplete
    # product. Reuse only the initial one-axis values, before trace admission
    # couples the axes. The closure below mutates separate ledgers per state.
    stride = _cross_factor_stride(states)
    for index, state in enumerate(states):
        if index and _same_sequence_factor(states[index - 1], state):
            base = bases[-1].copy()
            signed_departures = departures[-1].copy()
            state_slopes = slopes[-1].copy()
        else:
            base = {role: PIXEL_CENTER_EXTENT_PX for role in _ROLES}
            signed_departures = {role: 0.0 for role in _ROLES}
            state_slopes = dict(cross_slopes)
            for boundary, position in ((frame.start, state.sequence_start_px), (frame.end, state.sequence_end_px)):
                extent, slope = sequence_extents[boundary.role]
                departure = (
                    0.0 if extent is None else _sequence_outward_departure(
                        boundary.role, extent, position, direction,
                    )
                )
                raw_departure = _sequence_raw_outward_departure(frame, boundary, state, direction)
                if raw_departure is not None:
                    # Every dense raw interval remains protected. An inferred
                    # opposite shares this same parent's exact W state: subtract
                    # the direct parent's state once, instead of combining an
                    # independent full-W shift with an already shifted state.
                    departure = max(departure, raw_departure)
                if boundary.role in terminal_extents:
                    departure = max(departure, _sequence_outward_departure(
                        boundary.role, terminal_extents[boundary.role], position, direction))
                if boundary.role in scoped_extrapolations:
                    for observed in scoped_extrapolations[boundary.role]:
                        departure = max(departure, _sequence_outward_departure(boundary.role, observed, position, direction))
                elif orientation_slope > 0.0:
                    departure = max(departure, orientation_slope * cross_span.width / 2.0)
                signed_departures[boundary.role] = departure
                base[boundary.role] += max(0.0, departure)
                state_slopes[boundary.role] = max(slope, orientation_slope)

        previous = index % stride
        if index >= stride and _same_cross_factor(states[previous], state):
            sources = source_positions[previous]
            for role in bindings:
                base[role] = bases[previous][role]
                signed_departures[role] = departures[previous][role]
                state_slopes[role] = slopes[previous][role]
        else:
            sources = {}
            for role, binding in bindings.items():
                source_position = (state.top_at_lane_reference_px if binding.role == BoundaryRole.TOP
                                   else state.bottom_at_lane_reference_px)
                sources[role] = source_position
                base[role] = PIXEL_CENTER_EXTENT_PX
                signed_departures[role] = 0.0
                if enclosing:
                    state_slope = float(state.enclosing_support_slope)
                    departure = cross_departure(role, state, state_slope)
                    extrapolation = direction_departure(role, state_slope, sequence_span)
                    signed_departures[role] = departure
                    base[role] += departure + extrapolation
                    limits = support_limits[role]
                    state_slopes[role] = 0.0 if limits is None else max(
                        abs(limits[2] - state_slope), abs(limits[3] - state_slope))
                elif cross_positions[role]:
                    positions = cross_positions[role]
                    departure = (source_position - min(positions) if role == BoundaryRole.TOP
                                 else max(positions) - source_position)
                    signed_departures[role] = departure
                    base[role] += max(0.0, departure)
        bases.append(base)
        departures.append(signed_departures)
        slopes.append(state_slopes)
        source_positions.append(sources)

    # One shared trace ledger is essential: an interior reference frame can
    # cover a trace that neither of the two extreme reference frames covers.
    support_intervals = {role: tuple(_support_trace_intervals(binding, connection=connections[role],
                protection=placement.support_protection_for(binding.observation_id) if enclosing else None,
                protection_span=sequence_span))
                         for role, binding in bindings.items()}
    admitted = {role: {i for i, (trace, _) in enumerate(support_intervals[role])
                       if sequence_span.contains(float(trace))}
                for role, binding in bindings.items()}
    endpoint_count = sum(len(items) for items in support_intervals.values())
    # Every further pass admits at least one previously external raw entry.
    # Entries already covered by the initial full span cannot add a pass.
    outside_count = endpoint_count - sum(len(indices) for indices in admitted.values())
    for _ in range(outside_count + 1):
        support_closure = None
        if enclosing:
            # One outer span covers the convex interior as well as retained
            # vertices. Holding this span fixed keeps same-state raw and
            # extrapolation protection piecewise linear in (top, bottom, m).
            rx = max(base[role] for base in bases for role in (BoundaryRole.START, BoundaryRole.END))
            ry = max(base[role] for base in bases for role in (BoundaryRole.TOP, BoundaryRole.BOTTOM))
            m = max(slope[role] for slope in slopes for role in (BoundaryRole.START, BoundaryRole.END))
            n = max(abs(float(state.enclosing_support_slope)) + slope[role]
                    for state, slope in zip(states, slopes, strict=True)
                    for role in (BoundaryRole.TOP, BoundaryRole.BOTTOM))
            denominator = 1.0 - m * n
            if denominator <= 0.0:
                raise ValueError("support protection has no bounded two-axis closure")
            support_closure = ((rx + m * ry) / denominator, (ry + n * rx) / denominator)
            # Validate the common outer span once. Only START/END determine
            # admission below. Cross is projected at each state's actual ends
            # after the ledger closes, including newly admitted raw traces.
            FiniteInterval(sequence_span.minimum - support_closure[0],
                           sequence_span.maximum + support_closure[0])
        expansions = []
        for slope, signed in zip(slopes, departures, strict=True):
            if support_closure is None:
                _, dy = _aperture_protection_closure(signed, slope)
            else:
                dy = support_closure[1]
            expansions.append({
                role: PIXEL_CENTER_EXTENT_PX + max(0.0, signed[role] + slope[role] * dy)
                for role in (BoundaryRole.START, BoundaryRole.END)
            })
        endpoints = tuple(
            value for state, expansion in zip(states, expansions, strict=True)
            for value in (state.sequence_start_px - direction * expansion[BoundaryRole.START],
                          state.sequence_end_px + direction * expansion[BoundaryRole.END])
        )
        expanded_span = FiniteInterval(min(sequence_span.minimum, min(endpoints)),
                                       max(sequence_span.maximum, max(endpoints)))
        added = False
        for role, binding in bindings.items():
            for index, (trace, interval) in enumerate(support_intervals[role]):
                if index in admitted[role] or not expanded_span.contains(float(trace)):
                    continue
                admitted[role].add(index)
                added = True
                for state, base, signed, sources in zip(states, bases, departures, source_positions, strict=True):
                    source_position = sources[role]
                    if enclosing:
                        source_position += float(state.enclosing_support_slope) * (float(trace) - frame.top.reference_trace_px)
                    departure = (source_position - interval.minimum if role == BoundaryRole.TOP
                                 else interval.maximum - source_position)
                    signed[role] = max(signed[role], departure)
                    base[role] = PIXEL_CENTER_EXTENT_PX + max(0.0, signed[role])
                    if enclosing:
                        base[role] += direction_departure(
                            role, float(state.enclosing_support_slope), sequence_span,
                        )
        if not added:
            raw_positions = {} if enclosing else {
                role: tuple(value for index in admitted[role]
                            for value in (binding.effective_trace_position_intervals_px[index].minimum,
                                          binding.effective_trace_position_intervals_px[index].maximum))
                if binding.effective_trace_position_intervals_px else ()
                for role, binding in bindings.items()
            }
            for index, (state, expansion, signed, sources) in enumerate(zip(
                states, expansions, departures, source_positions, strict=True,
            )):
                # Freeze closed longitudinal protection and the complete raw
                # ledger. Project Cross at the actual ends, including the
                # original frame span; do not shorten START/END or reselect raw.
                ends = (state.sequence_start_px - direction * expansion[BoundaryRole.START],
                        state.sequence_end_px + direction * expansion[BoundaryRole.END])
                support = FiniteInterval(min(sequence_span.minimum, *ends),
                                         max(sequence_span.maximum, *ends))
                if enclosing:
                    # Preserve the closed sequence and all admitted raw
                    # departures, including traces outside this vertex's span.
                    top, bottom = BoundaryRole.TOP, BoundaryRole.BOTTOM
                    slope = float(state.enclosing_support_slope)
                    t, b = PIXEL_CENTER_EXTENT_PX + signed[top], PIXEL_CENTER_EXTENT_PX + signed[bottom]
                    expansions[index] = _EnclosingProtection(
                        expansion[BoundaryRole.START], expansion[BoundaryRole.END],
                        t + direction_departure(top, slope, support),
                        b + direction_departure(bottom, slope, support),
                        t + _trace_departure(support_limits[top], slope, ends[0]),
                        t + _trace_departure(support_limits[top], slope, ends[1]),
                        b + _trace_departure(support_limits[bottom], slope, ends[0]),
                        b + _trace_departure(support_limits[bottom], slope, ends[1]),
                    )
                    continue
                for role in bindings:
                    positions = aperture_extent(role, support) + raw_positions[role]
                    departure = (0.0 if not positions else
                                 sources[role] - min(positions) if role == BoundaryRole.TOP else
                                 max(positions) - sources[role])
                    expansion[role] = PIXEL_CENTER_EXTENT_PX + max(0.0, departure)
            return tuple(expansions)
    raise ValueError("aperture protection exceeded its registered endpoint bound")


def _support_trace_intervals(binding: CrossRoleBinding, *, connection=None, protection=None, protection_span=None):
    measured = protection if protection is not None else connection
    if measured is None:
        yield from zip(binding.effective_trace_coordinates_px if binding.effective_trace_position_intervals_px else (),
                       binding.effective_trace_position_intervals_px, strict=True)
    else:
        if measured.whole_span_is_covered(protection_span):
            yield from measured.protection_trace_intervals_px
        else:
            yield from zip(measured.trace_coordinates_px, measured.trace_position_intervals_px, strict=True)
    associated = binding.coarse_native_constraint
    if associated is not None:
        yield from zip(associated.trace_coordinates_px, associated.trace_position_intervals_px, strict=True)


def _support_observed_direction(binding: CrossRoleBinding):
    original = binding.observed_direction_interval_degrees
    associated = binding.coarse_native_constraint
    if original is None or associated is None:
        return original
    native = associated.observed_direction_interval_degrees
    return FiniteInterval(min(original.minimum, native.minimum), max(original.maximum, native.maximum))


def _support_cross_outward_departure_px(
    placement: FormatPlacement,
    frame: TemplateFrame,
    state: JointFrameState,
    role: BoundaryRole,
    support: FiniteInterval,
) -> float:
    """Retain measured support residuals relative to its same-state slope."""

    binding = next(item for item in placement.cross_fit.direct_bindings if item.role == role)

    state_source_position = (
        state.top_at_lane_reference_px
        if role == BoundaryRole.TOP
        else state.bottom_at_lane_reference_px
    )
    target_trace_px = (
        frame.top.reference_trace_px
        if role == BoundaryRole.TOP
        else frame.bottom.reference_trace_px
    )
    state_slope = state.enclosing_support_slope
    if state_slope is None:
        raise ValueError("enclosing support state lost its shared slope")
    raw_departure = 0.0
    for trace, interval in _support_trace_intervals(binding,
            connection=placement.support_connection_for(binding.observation_id),
            protection=placement.support_protection_for(binding.observation_id), protection_span=support):
        trace_px = float(trace)
        if not support.contains(trace_px):
            continue
        state_position_at_trace = state_source_position + state_slope * (
            trace_px - target_trace_px
        )
        departure = (
            state_position_at_trace - interval.minimum
            if role == BoundaryRole.TOP
            else interval.maximum - state_position_at_trace
        )
        raw_departure = max(raw_departure, departure)
    return max(0.0, raw_departure)


def _support_direction_departure_px(
    binding: CrossRoleBinding,
    state_slope: float,
    support: FiniteInterval,
    *,
    connection=None,
) -> float:
    """Protect extrapolation beyond independently proven continuous support."""
    return _span_departure(_support_direction_limits(binding, connection), state_slope, support)


def _support_direction_limits(binding, connection):
    direction_uncertainty = _support_observed_direction(binding)
    if direction_uncertainty is None:
        return None
    lower = float(binding.effective_trace_coordinates_px[0])
    upper = float(binding.effective_trace_coordinates_px[-1])
    if connection is not None:
        lower = min(lower, float(connection.trace_coordinates_px[0]))
        upper = max(upper, float(connection.trace_coordinates_px[-1]))
    associated = binding.coarse_native_constraint
    if associated is not None:
        lower = min(lower, float(associated.trace_coordinates_px[0]))
        upper = max(upper, float(associated.trace_coordinates_px[-1]))
    return (lower, upper, math.tan(math.radians(direction_uncertainty.minimum)),
            math.tan(math.radians(direction_uncertainty.maximum)), binding.role == BoundaryRole.TOP)


def _trace_departure(limits, state_slope, trace):
    if limits is None:
        return 0.0
    lower, upper, low_slope, high_slope, top = limits
    if trace < lower:
        return (lower - trace) * max(0.0, high_slope - state_slope if top else state_slope - low_slope)
    if trace > upper:
        return (trace - upper) * max(0.0, state_slope - low_slope if top else high_slope - state_slope)
    return 0.0


def _span_departure(limits, state_slope, support):
    return max(_trace_departure(limits, state_slope, support.minimum),
               _trace_departure(limits, state_slope, support.maximum))


def _aperture_binding_positions(
    binding: CrossRoleBinding,
    *,
    lane_reference_trace_px: float,
    support: FiniteInterval,
    line_projection_basis: CrossLineProjectionBasis,
) -> tuple[float, ...]:
    """Project one direct aperture edge with its explicit typed basis."""

    positions: list[float] = []
    if not isinstance(line_projection_basis, CrossLineProjectionBasis):
        raise TypeError("aperture line projection basis must be typed")
    use_statistical_fit = (
        line_projection_basis
        == CrossLineProjectionBasis.RETAINED_REVIEW_STATISTICAL_FIT
    )
    region = None if use_statistical_fit else binding.effective_physical_line_region
    direction = (
        binding.fit_direction_interval_degrees
        if use_statistical_fit or region is not None
        else binding.full_direction_interval_degrees
    )
    statistical_position = (binding.fit_interval_px
        if use_statistical_fit or region is not None else binding.full_interval_px)
    if direction is not None:
        positions.extend(
            value
            + math.tan(math.radians(angle))
            * (trace - lane_reference_trace_px)
            for value in (
                statistical_position.minimum,
                statistical_position.maximum,
            )
            for angle in (direction.minimum, direction.maximum)
            for trace in (support.minimum, support.maximum)
        )
    if region is not None:
        for trace in (support.minimum, support.maximum):
            interval = region.project(trace)
            positions.extend((interval.minimum, interval.maximum))
    if binding.effective_trace_position_intervals_px:
        positions.extend(
            value
            for trace, interval in zip(
                binding.effective_trace_coordinates_px,
                binding.effective_trace_position_intervals_px,
                strict=True,
            )
            if support.contains(float(trace))
            for value in (interval.minimum, interval.maximum)
        )
    return tuple(positions)


def joint_placement_envelope(
    placement: FormatPlacement,
    projection: FeasiblePlacementProjection,
    lane_ordinal: int,
    *,
    reuse_frame_geometry: bool = False,
) -> JointPlacementEnvelope:
    """Retain continuous uncertainty from one selected placement only."""

    expected_ordinals = (
        ()
        if placement.photo_frame_measurement_scope is None
        else (placement.photo_frame_measurement_scope.domain.frame_ordinal,)
    )
    if projection.projected_frame_ordinals != expected_ordinals:
        raise ValueError("joint projection scope disagrees with placement")
    frame = _frame(placement, lane_ordinal)
    return JointPlacementEnvelope(
        placement_id=placement.placement_id,
        projection_id=projection.projection_id,
        lane_id=placement.lane_id,
        lane_ordinal=lane_ordinal,
        boundary_use=placement.cross_fit.boundary_use,
        canonical_source_footprint=convex_hull(frame.canonical_source_polygon),
        feasible_source_footprint=_footprint(
            placement,
            frame,
            projection,
            reuse_frame_geometry=reuse_frame_geometry,
        ),
        extreme_evaluation_count=projection.extreme_evaluation_count,
        sequence_constraint_basis=projection.sequence_constraint_basis,
        global_lattice_constraint_ids=(
            projection.global_lattice_constraint_ids
        ),
    )


def _saturation_facts(
    requested: ConvexPolygon,
    mandatory: ConvexPolygon,
    authority: Box,
    source: WorkspaceExtent,
) -> tuple[FootprintSaturationFact, ...]:
    source_sides = source_boundary_sides(authority, source)
    return tuple(
        FootprintSaturationFact(
            authority_side=side,
            kind=(
                FootprintSaturationKind.SOURCE_BOUNDARY_JOINT_PROTECTION
                if side in source_sides
                and footprint_overflow_px(mandatory, authority, side, source) > 0.0
                else FootprintSaturationKind.SOURCE_BOUNDARY_OPTIONAL_BLEED
                if side in source_sides
                else FootprintSaturationKind.LANE_BOUNDARY_JOINT_PROTECTION
                if footprint_overflow_px(mandatory, authority, side, source) > 0.0
                else FootprintSaturationKind.LANE_BOUNDARY_OPTIONAL_BLEED
            ),
            requested_overflow_px=footprint_overflow_px(
                requested,
                authority,
                side,
                source,
            ),
            mandatory_overflow_px=footprint_overflow_px(
                mandatory,
                authority,
                side,
                source,
            ),
        )
        for side in footprint_outside_authority_sides(requested, authority, source)
    )


def _source_lane_authority(
    lane: SourceLaneEvidence,
    layout: str,
) -> Box:
    work = lane.domain.work_box
    if layout == "horizontal":
        return work
    if layout == "vertical":
        return Box(work.top, work.left, work.bottom, work.right)
    raise ValueError(f"unsupported source layout: {layout}")


def _source_canvas_extent(
    lane: SourceLaneEvidence,
    layout: str,
) -> WorkspaceExtent:
    long_axis = lane.scan_canvas.observed_long_axis_px
    short_axis = lane.scan_canvas.observed_short_axis_px
    if layout == "horizontal":
        return WorkspaceExtent(long_axis, short_axis)
    if layout == "vertical":
        return WorkspaceExtent(short_axis, long_axis)
    raise ValueError(f"unsupported source layout: {layout}")


def _expansion_px(
    boundary: FrameBoundaryGeometry,
    footprint: ConvexPolygon,
) -> float:
    return _line_expansion_px(boundary.role, boundary.line, footprint)


def _line_expansion_px(role, line, footprint):
    projections = tuple(
        line.normal_x * x + line.normal_y * y
        for x, y in footprint
    )
    if role in {BoundaryRole.START, BoundaryRole.TOP}:
        return max(0.0, line.offset_px - min(projections))
    return max(0.0, max(projections) - line.offset_px)


def output_footprint_from_template_placement(
    placement: FormatPlacement,
    projection: FeasiblePlacementProjection,
    *,
    lane: SourceLaneEvidence,
    lane_ordinal: int,
    layout: str,
) -> OutputFootprint:
    """Position one shared-size window around complete physical protection."""

    return _output_footprint_from_template_placement(
        placement, projection, lane=lane, lane_ordinal=lane_ordinal, layout=layout)


def rebind_output_footprints(outputs, placement, *, measured_cells=()):
    """Only after exact equality of the inputs. Budgets remain the new owner's responsibility."""
    identity = placement.placement_id
    parent = outputs[0].envelope
    projection = placement_projection_id(placement, parent.sequence_constraint_basis,
        parent.global_lattice_constraint_ids, measured_cells=measured_cells)
    return tuple(replace(output, geometry_id=run_local_id('template-output-footprint', identity, output.lane_ordinal),
                         envelope=replace(output.envelope, placement_id=identity, projection_id=projection))
                 for output in outputs)


def _output_footprint_from_template_placement(
    placement: FormatPlacement,
    projection: FeasiblePlacementProjection,
    *,
    lane: SourceLaneEvidence,
    lane_ordinal: int,
    layout: str,
    native_compartment_limits: tuple[FiniteInterval, tuple[FiniteInterval, ...]] | None = None,
    measured_opposite: tuple[FiniteInterval, FiniteInterval] | None = None,
    reuse_support_departures: bool = False,
) -> OutputFootprint:
    frame = _frame(placement, lane_ordinal)
    if not isinstance(lane, SourceLaneEvidence):
        raise TypeError("template output requires source-lane authority")
    if lane.domain.lane_id != placement.lane_id:
        raise ValueError("source-lane authority disagrees with placement")
    envelope = joint_placement_envelope(placement, projection, lane_ordinal,
                                        reuse_frame_geometry=reuse_support_departures)
    source_extent = _source_canvas_extent(lane, layout)
    return _output_footprint_from_geometry(placement, projection, frame=frame, envelope=envelope,
        source_extent=source_extent, authority=_source_lane_authority(lane, layout),
        authority_profile_id=lane.domain.authority_profile_id, native_compartment_limits=native_compartment_limits,
        measured_opposite=measured_opposite,
        reuse_support_departures=reuse_support_departures)


def _output_footprint_from_geometry(
    placement: FormatPlacement,
    projection: FeasiblePlacementProjection,
    *,
    frame: TemplateFrame,
    envelope: JointPlacementEnvelope,
    source_extent: WorkspaceExtent,
    authority: Box,
    authority_profile_id: str,
    exterior_bottom_support=None,
    native_compartment_limits=None,
    measured_opposite=None,
    reuse_support_departures: bool = False,
) -> OutputFootprint:
    """Same output kernel for real source input and exact report replay."""
    lane_ordinal = frame.lane_ordinal
    parameter_footprint = envelope.feasible_source_footprint
    protected = _frame_boundary_residuals(placement, frame, projection.states_for_frame(lane_ordinal),
                                          measured_opposite=measured_opposite,
                                          source_extent=source_extent, reuse_support_departures=reuse_support_departures)
    if exterior_bottom_support is not None:
        trace_span = exterior_bottom_support.plan.protected_trace_interval_px
        line = frame.bottom.line
        slope = abs(line.normal_x / line.normal_y if placement.width_axis == BoundaryAxis.X
                    else line.normal_y / line.normal_x)
        trace_radius = max(abs(trace-frame.bottom.reference_trace_px)
                           for trace in (trace_span.minimum, trace_span.maximum))
        limit = exterior_bottom_support.outer_limit_px + PIXEL_CENTER_EXTENT_PX + slope*trace_radius
        for state, expansions in zip(projection.states_for_frame(lane_ordinal), protected, strict=True):
            expansions[BoundaryRole.BOTTOM] = min(expansions[BoundaryRole.BOTTOM],
                                                   limit - state.bottom_at_lane_reference_px)
    if isinstance(protected[0], _EnclosingProtection):
        local_residuals = {
            BoundaryRole.START: max(state.start for state in protected),
            BoundaryRole.END: max(state.end for state in protected),
            BoundaryRole.TOP: max(state.top for state in protected),
            BoundaryRole.BOTTOM: max(state.bottom for state in protected),
        }
    else:
        local_residuals = {role: max(state[role] for state in protected) for role in _ROLES}
    mandatory = _footprint(placement, frame, projection, apply_residual=True, protected_states=protected,
                           reuse_frame_geometry=reuse_support_departures)
    native_protection = None
    if native_compartment_limits is not None:
        from .native_compartment_output import bound_native_compartment_output
        native_interval, independent_positions = native_compartment_limits
        native_protection = bound_native_compartment_output(mandatory, envelope.canonical_source_footprint,
            lane_id=placement.lane_id, lane_ordinal=lane_ordinal, width_axis=placement.width_axis,
            source_extent=source_extent, independent_aperture_positions=independent_positions,
            native_interval=native_interval)
        if native_protection is not None:
            mandatory = native_protection.bounded_mandatory
    scope = placement.photo_frame_measurement_scope
    if scope is not None and source_extent != scope.domain.source_extent:
        raise ValueError("scoped output source extent disagrees with Frame measurement scope")
    fixed_size = placement.source_scan_geometry.fixed_output_size
    requested, required, saturation = _fixed_source_window(
        placement, frame, mandatory, source_extent, authority)
    boundaries = _canonical_boundaries(frame)
    protections = tuple(
        BoundaryProtectionFact(
            role=role,
            measurement_expansion_px=_expansion_px(
                boundaries[role],
                parameter_footprint,
            ),
            local_boundary_residual_px=local_residuals[role],
            required_expansion_px=_expansion_px(boundaries[role], mandatory),
        )
        for role in _ROLES
    )
    maximum_same_state_cross_alignment_padding_px = (
        _maximum_same_state_cross_alignment_padding_px(
            placement,
            protected,
        )
    )
    enclosing_support_aperture_risk = _enclosing_support_aperture_risk(
        placement,
        frame,
        projection,
        requested=requested,
    )
    return OutputFootprint(
        geometry_id=run_local_id(
            "template-output-footprint",
            placement.placement_id,
            lane_ordinal,
        ),
        fixed_size=fixed_size,
        width_axis=placement.width_axis,
        sequence_direction=placement.sequence_fit.template.direction,
        envelope=envelope,
        mandatory_source_footprint=mandatory,
        requested_source_footprint=requested,
        required_source_footprint=required,
        boundary_protections=protections,
        maximum_same_state_cross_alignment_padding_px=(
            maximum_same_state_cross_alignment_padding_px
        ),
        enclosing_support_aperture_risk=(
            enclosing_support_aperture_risk
        ),
        saturation_facts=saturation,
        sampling_authority_box=authority,
        source_extent=source_extent,
        authority_profile_id=authority_profile_id,
        native_compartment_protection=native_protection,
    )


def _fixed_source_window(placement, frame, mandatory, source_extent, authority, *, balance_width=False):
    preferred_center = native_window_preference(frame.canonical_source_polygon, mandatory, placement.width_axis,
                                                 balance_width=balance_width)
    requested = fixed_output_rectangle(placement.source_scan_geometry.fixed_output_size,
        placement.width_axis, mandatory, source_extent, preferred_center=preferred_center)
    saturation = _saturation_facts(requested, mandatory, authority, source_extent)
    required = (clip_convex_polygon_to_bounds(requested, sampling_authority_bounds(authority, source_extent))
                if saturation and all(fact.source_boundary for fact in saturation) else requested)
    return requested, required, saturation


def reprotect_with_carrier(placement, projection, original, carrier, *, limits=None, retained=None):
    """Reuse original state protection when only the measured exterior bound changes."""
    _assert_selected_output(placement, original)
    if original.native_compartment_protection is not None:
        raise ValueError('carrier reprotection requires the original unbounded Frame footprint')
    frame = _frame(placement, original.envelope.lane_ordinal)
    mandatory = _carrier_protected_footprint(placement, frame, original.mandatory_source_footprint,
                                              carrier, limits=limits, retained=retained)
    return _rebuild_protected_window(placement, projection, frame, original, mandatory)


def protect_review_aperture(placement, original, contacts, *, balance_width=False):
    """Only enlarge the original aperture protection, before fitting the fixed rectangle."""
    _assert_selected_output(placement, original)
    if (placement.cross_fit.boundary_use != OutputBoundaryUse.APERTURE_PAIR
            or original.native_compartment_protection is not None or not contacts and not balance_width):
        raise ValueError('Review requires an unbounded aperture and measured contacts')
    frame = _frame(placement, original.envelope.lane_ordinal)
    mandatory = original.mandatory_source_footprint
    if contacts:
        mandatory = convex_hull((*mandatory, *contacts))
    return _rebuild_protected_window(placement, None, frame, original, mandatory, balance_width=balance_width)


def _rebuild_protected_window(placement, projection, frame, original, mandatory, *, balance_width=False,
                              review_support_vertices=()):
    requested, required, saturation = _fixed_source_window(
        placement, frame, mandatory, original.source_extent, original.sampling_authority_box, balance_width=balance_width)
    boundaries = _canonical_boundaries(frame)
    protections = tuple(replace(fact, required_expansion_px=_expansion_px(boundaries[fact.role], mandatory))
                        for fact in original.boundary_protections)
    if review_support_vertices:
        from .template_feasible_geometry import enclosing_frame_vertices

        # The unchanged long-axis states form a Cartesian product with the
        # support vertices. Only Cross and the new window enter this risk.
        positions = enclosing_frame_vertices(placement, frame, review_support_vertices)
        count = original.enclosing_support_aperture_risk.feasible_state_count
        if count % len(positions):
            raise ValueError("Review lost the original support product")
        risk = _support_window_risk(placement, frame, positions, requested, count)
    else:
        risk = _enclosing_support_aperture_risk(placement, frame, projection, requested=requested)
    return replace(original, mandatory_source_footprint=mandatory, requested_source_footprint=requested,
        balanced_review_width=balance_width,
        required_source_footprint=required, boundary_protections=protections, saturation_facts=saturation,
        enclosing_support_aperture_risk=risk)


def carrier_required_normal_interval(placement, frame, trace_span):
    """Find the complete original aperture a carrier measurement must retain."""
    width_index = 0 if placement.width_axis == BoundaryAxis.X else 1
    positions = [point[1 - width_index] for point in frame.canonical_source_polygon]
    cross = placement.cross_fit
    if cross.boundary_use == OutputBoundaryUse.APERTURE_PAIR:
        for binding in cross.direct_bindings:
            observed = _aperture_binding_positions(binding, lane_reference_trace_px=cross.lane_reference_trace_px,
                support=trace_span, line_projection_basis=CrossLineProjectionBasis.COMPLETE_PHYSICAL_DIRECTION)
            if not observed:
                raise ValueError('carrier protection lacks a directly measured aperture')
            positions.extend(observed)
    return FiniteInterval(min(positions), max(positions))


def _carrier_observed_aperture_limits(placement, frame, evidence, limits):
    """Test whether a measured enclosure leaves the original aperture intact."""
    from .native_carrier_extent import CarrierExteriorObservation
    from .native_joined_carrier_extent import JoinedCarrierExtent
    from .native_scoped_carrier_extent import ScopedCarrierExtent

    scope = placement.photo_frame_measurement_scope
    cross = placement.cross_fit
    carrier = evidence.extent if isinstance(evidence, JoinedCarrierExtent) else evidence
    scoped_continuation = isinstance(carrier, ScopedCarrierExtent) and carrier.plan.previous_body_column is not None
    native_carrier = isinstance(carrier, CarrierExteriorObservation) and carrier.top is not None and carrier.bottom is not None
    if (scope is None or not cross.direct_pair or cross.boundary_use != OutputBoundaryUse.APERTURE_PAIR
            or not (scoped_continuation or native_carrier)
            or limits != evidence.protected_normal_interval_px):
        return None
    plan = carrier.plan
    trace_span = plan.protected_trace_interval_px
    if native_carrier:
        first = plan.source_trace_interval[0] // plan.cell_size
        trace_cells = {trace // plan.cell_size - first for trace in scope.registered_trace_coordinates_px}
        if ((plan.top.query_id, plan.bottom.query_id) !=
            (scope.original_top_query.query_id, scope.original_bottom_query.query_id)
                or not trace_cells.issubset(plan.core_trace_cells)):
            return None
    normal_index = 1 if placement.width_axis == BoundaryAxis.X else 0
    measured_positions = [point[normal_index] for point in frame.canonical_source_polygon]
    epsilon = LINE_REGION_ARITHMETIC_EPSILON_PX
    for binding in cross.direct_bindings:
        region = binding.effective_physical_line_region
        measures = (binding.trace_position_intervals_px, binding.effective_trace_position_intervals_px)
        traces = binding.effective_trace_coordinates_px
        if (binding.measurement_scope_id != scope.scope_id or region is None or not traces or not all(measures)
                or not all(trace_span.contains(trace) for trace in (*binding.trace_coordinates_px, *traces))):
            return None
        measured_span = FiniteInterval(traces[0] - .5, traces[-1] + .5)
        observed = _aperture_binding_positions(binding, lane_reference_trace_px=cross.lane_reference_trace_px,
            support=measured_span, line_projection_basis=CrossLineProjectionBasis.COMPLETE_PHYSICAL_DIRECTION)
        if not observed:
            return None
        measured_positions.extend(observed)
        measured_positions.extend(position for measure in measures for interval in measure
                                  for position in (interval.minimum, interval.maximum))
    if scoped_continuation:
        # A connected exterior read can still leave an original aperture
        # alternative outside its color contour. Protect both observations.
        limits = FiniteInterval(min(limits.minimum, *measured_positions), max(limits.maximum, *measured_positions))
    elif not all(limits.contains(position, epsilon=epsilon) for position in measured_positions):
        return None
    for binding in cross.direct_bindings:
        region = binding.effective_physical_line_region
        vertices = region.vertices
        for trace in (trace_span.minimum, trace_span.maximum):
            offset = trace - region.reference_trace_px
            vertices = _clip_line_region(vertices, 1., offset, limits.maximum)
            vertices = _clip_line_region(vertices, -1., -offset, -limits.minimum)
        if not vertices:
            return None
        continuation = PhysicalLineRegion(region.reference_trace_px, vertices)
        for trace in {region.reference_trace_px, *binding.trace_coordinates_px, *binding.effective_trace_coordinates_px}:
            original = region.project(trace)
            bounded = continuation.project(trace)
            if not (bounded.contains(original.minimum, epsilon=epsilon) and bounded.contains(original.maximum, epsilon=epsilon)):
                return None
    return limits


def _carrier_protected_footprint(placement, frame, original, evidence, *, limits=None, retained=None):
    """Bound visible protection while retaining the original fitted geometry."""
    by_axis = tuple(zip(*original, strict=True))
    width_index = 0 if placement.width_axis == BoundaryAxis.X else 1
    traces, normals = by_axis[width_index], by_axis[1-width_index]
    observed = evidence.protected_normal_interval_px
    if limits is None:
        limits = observed
    elif (limits.minimum not in (-.5, observed.minimum)
          or limits.maximum not in (evidence.plan.source_normal_length - .5, observed.maximum)):
        raise ValueError("carrier protection changed its measured source limits")
    from .native_optical_exterior import OpticalFrameProtection

    from .native_strip_height import StripFrameProtection
    trace_span = (evidence.protected_trace_interval_px if isinstance(evidence, (OpticalFrameProtection, StripFrameProtection))
                  else evidence.plan.protected_trace_interval_px)
    if not all(trace_span.contains(position) for position in traces):
        raise ValueError("carrier protection left its complete original photo range")
    required = carrier_required_normal_interval(placement, frame, trace_span)
    from .native_partition_exterior import PartitionExteriorObservation
    from .native_dark_carrier import DarkCarrierObservation

    if isinstance(evidence, DarkCarrierObservation):
        if limits != observed:
            raise ValueError("dark carrier requires both measured margins")
        required = FiniteInterval(min(required.minimum, *(i.minimum for _, i in evidence.plan.measured_peaks)),
                                  max(required.maximum, *(i.maximum for _, i in evidence.plan.measured_peaks)))
    if isinstance(evidence, (PartitionExteriorObservation, OpticalFrameProtection, DarkCarrierObservation, StripFrameProtection)):
        limits = FiniteInterval(min(limits.minimum, required.minimum), max(limits.maximum, required.maximum))
    elif not limits.contains(required.minimum) or not limits.contains(required.maximum):
        limits = _carrier_observed_aperture_limits(placement, frame, evidence, limits)
        if limits is None:
            raise ValueError("carrier protection conflicts with the original photo placement or directly measured aperture")
    native_minimum = max(min(normals), limits.minimum)
    native_maximum = min(max(normals), limits.maximum)
    if retained is not None:
        native_minimum = min(native_minimum, retained.minimum)
        native_maximum = max(native_maximum, retained.maximum)
        if native_minimum < min(normals) or native_maximum > max(normals):
            raise ValueError("carrier refinement cannot change the original measurement domain")
    if native_minimum >= native_maximum:
        raise ValueError("carrier protection must retain a complete visible photo")
    return convex_hull(tuple(
        (trace, normal) if width_index == 0 else (normal, trace)
        for trace in (min(traces), max(traces)) for normal in (native_minimum, native_maximum)
    ))


def _assert_selected_output(
    placement: FormatPlacement,
    output: OutputFootprint,
) -> None:
    frame = _frame(placement, output.envelope.lane_ordinal)
    if (
        output.fixed_size != placement.source_scan_geometry.fixed_output_size
        or output.width_axis != placement.width_axis
        or output.sequence_direction != placement.sequence_fit.template.direction
        or output.envelope.boundary_use != placement.cross_fit.boundary_use
        or output.envelope.placement_id != placement.placement_id
        or output.envelope.lane_id != placement.lane_id
        or output.envelope.canonical_source_footprint
        != convex_hull(frame.canonical_source_polygon)
    ):
        raise ValueError("output footprint does not belong to selected placement")


def template_direct_use_budget_assessment(
    placement: FormatPlacement, output: OutputFootprint,
) -> DirectUseBudgetAssessment:
    """Contain visible physical content in the fixed output window."""
    _assert_selected_output(placement, output)
    return fixed_output_coverage(output)


def common_direct_use_budget_assessment(output: CommonOutputFootprint) -> DirectUseBudgetAssessment:
    """Summarize all retained members without replacing any member proof."""
    assessments = tuple(member.assessment for member in output.member_budgets)
    edges = tuple(max((member.edge_assessments[index] for member in assessments),
        key=lambda edge: edge.required_extent_px / edge.available_extent_px) for index in range(len(_ROLES)))
    return DirectUseBudgetAssessment(output.geometry_id, output.boundary_use, edges,
        EvidenceState.SUPPORTED if output.budget_supported else EvidenceState.CONTRADICTED)


def common_member_budget_assessment(
    placement: FormatPlacement, output: OutputFootprint, requested: ConvexPolygon,
    *, geometry_id: str,
) -> DirectUseBudgetAssessment:
    """Contain this member's complete visible protection in the common window."""
    _assert_selected_output(placement, output)
    return fixed_output_coverage(output, requested=requested, geometry_id=geometry_id)


def common_h_output_footprint(
    placements: tuple[FormatPlacement, ...],
    outputs: tuple[OutputFootprint, ...],
    *, projections: tuple[FeasiblePlacementProjection, ...] = (),
    native_photo_output_size_proof: NativePhotoFrameOutputSizeProof | NativeSourceOutputSizeProof | NativeCommonOutputSizeProof | None = None,
) -> CommonOutputFootprint:
    """Keep the existing same-sequence H-competition contract."""
    if not placements:
        raise ValueError("common output requires a bounded, complete member list")
    first = placements[0]
    if any(placement.sequence_fit != first.sequence_fit
           or placement.global_lattice_authority != first.global_lattice_authority
           for placement in placements):
        raise ValueError("common H output requires identical W ownership and source width authority")
    veto_indices = (scoped_enclosing_veto_indices(tuple(p.cross_fit for p in placements))
                    if first.photo_frame_measurement_scope is not None else ())
    return _common_output_footprint(placements, outputs, projections=projections,
        identity_prefix="common-h-footprint", native_photo_output_size_proof=native_photo_output_size_proof,
        veto_indices=veto_indices)


def common_phase_output_footprint(
    placements: tuple[FormatPlacement, ...],
    outputs: tuple[OutputFootprint, ...],
    *, source_size_proof: CommonSourceSizeProof | None = None,
    clear_long_bounds: FiniteInterval | None = None,
    raster_start: FiniteInterval | None = None,
) -> CommonOutputFootprint:
    """Test all supplied ordinal interpretations under one proven source size.

    Equal measurement intervals do not authorize a new size representative.
    Different sequence identities keep their own envelopes and budgets.
    """
    if not 1 < len(placements) <= MAX_CROSS_PAIRS:
        raise ValueError("common phase output requires a bounded complete plural set")
    if any(placement.cross_fit.boundary_use!=placements[0].cross_fit.boundary_use for placement in placements):
        raise ValueError('common phase output cannot mix aperture and enclosing boundary uses')
    if source_size_proof is None:
        if any(placement.source_scan_geometry != placements[0].source_scan_geometry for placement in placements):
            raise ValueError("phase members do not establish the same fixed source W/H state")
    elif (source_size_proof.state != EvidenceState.SUPPORTED
            or source_size_proof.placement_ids != tuple(p.placement_id for p in placements)
            or source_size_proof.placement_source_extents != tuple((
                p.source_scan_geometry.width_state.extent_projection_px(),
                p.source_scan_geometry.height_state.extent_projection_px()) for p in placements)):
        raise ValueError("phase common output changed its independent source size member set")
    return _common_output_footprint(placements, outputs, identity_prefix="common-phase-footprint",
                                   source_size_proof=source_size_proof, clear_long_bounds=clear_long_bounds,
                                   raster_start=raster_start)


def _common_output_footprint(
    placements: tuple[FormatPlacement, ...],
    outputs: tuple[OutputFootprint, ...],
    *, projections: tuple[FeasiblePlacementProjection, ...] = (),
    identity_prefix: str,
    veto_indices: tuple[int, ...] = (),
    source_size_proof: CommonSourceSizeProof | None = None,
    native_photo_output_size_proof: NativePhotoFrameOutputSizeProof | NativeSourceOutputSizeProof | NativeCommonOutputSizeProof | None = None,
    clear_long_bounds: FiniteInterval | None = None,
    raster_start: FiniteInterval | None = None,
) -> CommonOutputFootprint:
    """Cover one slot under every supplied explanation with proven fixed size.

    Mandatory is the complete union. Requested remains a single fixed-size
    rectangle even when that union does not fit. Search completeness and
    placement authority remain the caller's separate obligations.
    """

    if not placements or len(placements) != len(outputs) or len(placements) > MAX_CROSS_PAIRS:
        raise ValueError("common output requires a bounded, complete member list")
    first = placements[0]
    native = outputs[0]
    if native_photo_output_size_proof is not None and (
            source_size_proof is not None
            or any(placement.source_scan_geometry != native_photo_output_size_proof.physical_source_geometry
                   for placement in placements)):
        raise ValueError('native common dimensions changed a member physical source state')
    if isinstance(native_photo_output_size_proof,NativeSourceOutputSizeProof) and any(
            placement.placement_id != native_photo_output_size_proof.source_placement_id
            or placement.sequence_fit != native_photo_output_size_proof.sequence_fit
            for placement in placements):
        raise ValueError('source Review dimensions borrowed another original placement')
    if isinstance(native_photo_output_size_proof,NativeCommonOutputSizeProof) and (
            tuple(placement.placement_id for placement in placements)!=native_photo_output_size_proof.member_placement_ids
            or any(placement.sequence_fit!=native_photo_output_size_proof.measurement.sequence_fit
                   for placement in placements)):
        raise ValueError('global common dimensions changed the original complete physical member universe')
    same_w_fields = (
        "lane_id", "frame_spec", "output_slot_count", "width_axis", "height_axis",
        "width_authority_px", "height_authority_px",
    )
    for placement, output in zip(placements, outputs, strict=True):
        _assert_selected_output(placement, output)
        if any(getattr(placement, field) != getattr(first, field) for field in same_w_fields) or (
            source_size_proof is None
            and placement.source_scan_geometry.width_state != first.source_scan_geometry.width_state
        ):
            raise ValueError("common H output requires identical W ownership and source width authority")
        if (output.envelope.lane_ordinal != native.envelope.lane_ordinal
                or output.sampling_authority_box != native.sampling_authority_box
                or output.source_extent != native.source_extent
                or output.authority_profile_id != native.authority_profile_id):
            raise ValueError("common output changed slot or source authority")
    if len({p.placement_id for p in placements}) != len(placements):
        raise ValueError("common output repeats a placement")
    mandatory = convex_hull(tuple(point for output in outputs for point in output.mandatory_source_footprint))
    fixed_size = native.fixed_size if source_size_proof is None else source_size_proof.source_geometry.fixed_output_size
    if native_photo_output_size_proof is not None:
        fixed_size = native_photo_output_size_proof.fixed_size
    preferred = compartment_window = None
    if clear_long_bounds is not None or raster_start is not None:
        from .native_compartment_output import NativeCompartmentFixedWindow

        if raster_start is not None and clear_long_bounds is not None:
            raise ValueError("a common window cannot combine two long-axis authorities")
        compartment_window = (NativeCompartmentFixedWindow(raster_start) if raster_start is not None else
            NativeCompartmentFixedWindow.within_clear_bounds(clear_long_bounds, native.width_axis, fixed_size, mandatory))
        if compartment_window is not None:
            preferred = compartment_window.preferred_center(native.width_axis, fixed_size, mandatory)
    basis = common_window_basis(outputs, mandatory, veto_indices)
    span = visible_spans(mandatory, native.source_extent, native.width_axis, basis=basis) if veto_indices else None
    requested = fixed_output_rectangle(fixed_size, native.width_axis, basis, native.source_extent,
                                       preferred_center=preferred, required_span=span)
    saturation = _saturation_facts(requested, mandatory, native.sampling_authority_box, native.source_extent)
    required = (
        clip_convex_polygon_to_bounds(requested, sampling_authority_bounds(native.sampling_authority_box, native.source_extent))
        if saturation and all(fact.source_boundary for fact in saturation)
        else requested
    )
    geometry_id = run_local_id(identity_prefix, *sorted(output.geometry_id for output in outputs),
        *(() if source_size_proof is None else (source_size_proof.source_geometry.geometry_id,)),
        *(() if native_photo_output_size_proof is None else (native_photo_output_size_proof.sizing_source_geometry.geometry_id,)))
    if projections and (len(projections) != len(placements) or any(
            p.placement_id != placement.placement_id for p,placement in zip(projections, placements, strict=True))):
        raise ValueError("common H member projections changed identity or order")
    budgets = tuple(CommonOutputMemberBudget(placement.placement_id, output.geometry_id,
        common_member_budget_assessment(placement, output, requested, geometry_id=geometry_id))
        for placement, output in zip(placements, outputs, strict=True))
    return CommonOutputFootprint(
        geometry_id=geometry_id, fixed_size=fixed_size, members=outputs,
        mandatory_source_footprint=mandatory, requested_source_footprint=requested,
        required_source_footprint=required, member_budgets=tuple(budgets),
        saturation_facts=saturation, sampling_authority_box=native.sampling_authority_box,
        source_extent=native.source_extent, authority_profile_id=native.authority_profile_id,
        source_size_proof=source_size_proof,
        native_photo_output_size_proof=native_photo_output_size_proof,
        compartment_window=compartment_window, enclosing_veto_indices=veto_indices,
    )
