"""Joint continuous states for one already-selected template placement."""

from __future__ import annotations

from dataclasses import dataclass, replace
import math

import numpy as np
from scipy.optimize import linprog

from ...domain import EvidenceState, FiniteInterval, PositiveInterval
from ...run_local_identity import run_local_id
from .model import BoundaryRole, PositionSource
from .output_model import (
    OutputBoundaryUse,
    SequenceProjectionConstraintBasis,
)
from .template_model import (
    ContactRelation,
    OverlapRelation,
    SeparatorRelation,
    SeparatorRelationKind,
    SequenceFit,
)
from .template_cross_model import CrossHeightProjectionBasis
from .robust_line_fit import _clip_line_region
from .template_phase_model import GlobalLatticeAuthority, GlobalLatticeConstraintKind
from .template_lattice_authority import global_lattice_authority_matches_fit
from .template_placement import FormatPlacement


_INITIAL_SUPPORT_DIRECTIONS = (
    (1.0, 0.0),
    (-1.0, 0.0),
    (0.0, 1.0),
    (0.0, -1.0),
    (1.0, 1.0),
    (1.0, -1.0),
    (-1.0, 1.0),
    (-1.0, -1.0),
)
_MAX_SUPPORT_EVALUATIONS = 64
_MAX_PROJECTED_VERTICES = 32
_GEOMETRY_EPSILON = 1.0e-7


@dataclass(frozen=True)
class JointFrameState:
    """One feasible low-dimensional state for all four frame boundaries."""

    sequence_start_px: float
    sequence_end_px: float
    top_at_lane_reference_px: float
    bottom_at_lane_reference_px: float
    enclosing_support_slope: float | None

    def __post_init__(self) -> None:
        values = (
            self.sequence_start_px,
            self.sequence_end_px,
            self.top_at_lane_reference_px,
            self.bottom_at_lane_reference_px,
        )
        if (
            any(not math.isfinite(value) for value in values)
            or (
                self.enclosing_support_slope is not None
                and not math.isfinite(self.enclosing_support_slope)
            )
        ):
            raise ValueError("joint frame state must be finite")


@dataclass(frozen=True)
class FeasiblePlacementProjection:
    """Bounded joint states from one shared feasible parameter set."""

    projection_id: str
    placement_id: str
    frame_states: tuple[tuple[JointFrameState, ...], ...]
    extreme_evaluation_count: int
    sequence_constraint_basis: SequenceProjectionConstraintBasis
    global_lattice_constraint_ids: tuple[str, ...]
    projected_frame_ordinals: tuple[int, ...] = ()

    def __post_init__(self) -> None:
        if (
            not self.projection_id
            or not self.placement_id
            or not self.frame_states
            or any(not states for states in self.frame_states)
            or self.extreme_evaluation_count <= 0
            or not isinstance(
                self.sequence_constraint_basis,
                SequenceProjectionConstraintBasis,
            )
            or len(set(self.global_lattice_constraint_ids))
            != len(self.global_lattice_constraint_ids)
            or any(
                not identity
                for identity in self.global_lattice_constraint_ids
            )
            or (
                self.sequence_constraint_basis
                == SequenceProjectionConstraintBasis.GLOBAL_LATTICE_AUTHORITY
            )
            != bool(self.global_lattice_constraint_ids)
            or self.extreme_evaluation_count
            > (
                (2 * _MAX_SUPPORT_EVALUATIONS + 2)
                * len(self.frame_states)
                + _MAX_SUPPORT_EVALUATIONS
            )
            or not isinstance(self.projected_frame_ordinals, tuple)
            or self.projected_frame_ordinals
            and (
                any(type(item) is not int for item in self.projected_frame_ordinals)
                or tuple(sorted(set(self.projected_frame_ordinals)))
                != self.projected_frame_ordinals
                or any(item <= 0 for item in self.projected_frame_ordinals)
                or len(self.projected_frame_ordinals) != len(self.frame_states)
            )
        ):
            raise ValueError("feasible placement projection is invalid")

    def states_for_frame(self, ordinal: int) -> tuple[JointFrameState, ...]:
        """Return states by actual Frame ordinal, never by local list index."""
        if type(ordinal) is not int or ordinal <= 0:
            raise ValueError("projection Frame ordinal is invalid")
        ordinals = self.projected_frame_ordinals or tuple(
            range(1, len(self.frame_states) + 1)
        )
        try:
            index = ordinals.index(ordinal)
        except ValueError as error:
            raise ValueError("projection does not contain requested Frame ordinal") from error
        return self.frame_states[index]


@dataclass(frozen=True)
class _LinearExpression:
    coefficients: np.ndarray
    constant: float

    def value(self, solution: np.ndarray) -> float:
        return self.constant + float(self.coefficients @ solution)


@dataclass(frozen=True)
class _FeasibleSystem:
    bounds: tuple[tuple[float, float], ...]
    inequalities: tuple[np.ndarray, np.ndarray]


def _constraints(
    expressions: tuple[tuple[_LinearExpression, FiniteInterval], ...],
) -> tuple[np.ndarray, np.ndarray]:
    rows: list[np.ndarray] = []
    limits: list[float] = []
    for expression, interval in expressions:
        coefficients = expression.coefficients
        constant = expression.constant
        rows.extend((coefficients, -coefficients))
        limits.extend((interval.maximum - constant, constant - interval.minimum))
    return np.asarray(rows, dtype=np.float64), np.asarray(limits, dtype=np.float64)


def _point_key(point: tuple[float, float]) -> tuple[int, int]:
    return round(point[0] / _GEOMETRY_EPSILON), round(
        point[1] / _GEOMETRY_EPSILON
    )


def _ordered_hull(
    points: tuple[tuple[float, float], ...],
) -> tuple[tuple[float, float], ...]:
    unique = sorted({_point_key(point): point for point in points}.values())
    if len(unique) <= 2:
        return tuple(unique)

    def cross(
        origin: tuple[float, float],
        left: tuple[float, float],
        right: tuple[float, float],
    ) -> float:
        return (
            (left[0] - origin[0]) * (right[1] - origin[1])
            - (left[1] - origin[1]) * (right[0] - origin[0])
        )

    lower: list[tuple[float, float]] = []
    for point in unique:
        while len(lower) >= 2 and cross(lower[-2], lower[-1], point) <= 0.0:
            lower.pop()
        lower.append(point)
    upper: list[tuple[float, float]] = []
    for point in reversed(unique):
        while len(upper) >= 2 and cross(upper[-2], upper[-1], point) <= 0.0:
            upper.pop()
        upper.append(point)
    return tuple(lower[:-1] + upper[:-1])


def _support_point(
    system: _FeasibleSystem,
    first: _LinearExpression,
    second: _LinearExpression,
    direction: tuple[float, float],
    width_solutions: dict[bytes, np.ndarray] | None,
) -> tuple[tuple[float, float], int]:
    objective = -(
        direction[0] * first.coefficients
        + direction[1] * second.coefficients
    )
    # At opposite unit weights the shared phase, pitch and local advances
    # cancel. Reuse only the identical LP in this placement. Its solution
    # still has to be projected through *this* frame's two expressions.
    key = None
    if (width_solutions is not None and objective.size <= 16
            and direction in ((1.0, -1.0), (-1.0, 1.0))):
        key = objective.tobytes()
        solution = width_solutions.get(key)
        if solution is not None:
            return (first.value(solution), second.value(solution)), 0
    result = linprog(
        objective,
        A_ub=system.inequalities[0],
        b_ub=system.inequalities[1],
        bounds=system.bounds,
        method="highs",
    )
    if not result.success or result.x is None:
        raise ValueError("selected placement has no joint feasible state")
    solution = np.asarray(result.x, dtype=np.float64)
    if key is not None and len(width_solutions) < 2:
        width_solutions[key] = solution
    return (first.value(solution), second.value(solution)), 1


def _known_support(supports, direction):
    """Reuse a measured extremum only when it maximizes every term of the new objective."""
    x, y = direction
    if not x or not y:
        return None
    a, b = math.copysign(1., x), math.copysign(1., y)
    horizontal = supports.get((a, 0.))
    vertical = supports.get((0., b))
    if horizontal is None or vertical is None:
        return None
    # Keep one actual projected state. Combining coordinates from different
    # vertices of the bounding box would invent an infeasible corner.
    if horizontal == vertical:
        return horizontal
    diagonal = supports.get((a, b))
    if diagonal is None:
        return None
    if abs(x) == abs(y):
        return diagonal
    # A positive multiple of the diagonal plus a positive multiple
    # of the larger axis. The very same vertex must attain both.
    axis = 0 if abs(x) > abs(y) else 1
    extreme = horizontal if axis == 0 else vertical
    return diagonal if diagonal == extreme else None


def _project_pair_vertices(
    system: _FeasibleSystem,
    first: _LinearExpression,
    second: _LinearExpression,
    *,
    width_solutions: dict[bytes, np.ndarray] | None = None,
) -> tuple[tuple[tuple[float, float], ...], int]:
    points: dict[tuple[int, int], tuple[float, float]] = {}
    supports: dict[tuple[float, float], tuple[float, float]] = {}
    evaluations = 0

    def query(direction: tuple[float, float]) -> tuple[float, float]:
        nonlocal evaluations
        if direction in supports:
            return supports[direction]
        if len(supports) >= _MAX_SUPPORT_EVALUATIONS:
            raise ValueError("joint feasible projection exceeded its work bound")
        point = _known_support(supports, direction)
        if point is None:
            point, solved = _support_point(system, first, second, direction, width_solutions)
            evaluations += solved
        supports[direction] = point
        return point

    for direction in _INITIAL_SUPPORT_DIRECTIONS:
        point = query(direction)
        points[_point_key(point)] = point
    while True:
        hull = _ordered_hull(tuple(points.values()))
        if len(hull) <= 2:
            return hull, evaluations
        added = False
        for left, right in zip(hull, (*hull[1:], hull[0]), strict=True):
            edge_x = right[0] - left[0]
            edge_y = right[1] - left[1]
            norm = math.hypot(edge_x, edge_y)
            if norm <= _GEOMETRY_EPSILON:
                continue
            outward = (edge_y / norm, -edge_x / norm)
            candidate = query(outward)
            edge_support = outward[0] * left[0] + outward[1] * left[1]
            candidate_support = (
                outward[0] * candidate[0] + outward[1] * candidate[1]
            )
            if candidate_support > edge_support + _GEOMETRY_EPSILON:
                points[_point_key(candidate)] = candidate
                added = True
                if len(points) > _MAX_PROJECTED_VERTICES:
                    raise ValueError(
                        "joint feasible projection exceeded its vertex bound"
                    )
        if not added:
            return _ordered_hull(tuple(points.values())), evaluations


def _sequence_system(
    placement: FormatPlacement,
) -> tuple[_FeasibleSystem, tuple[_LinearExpression, ...]]:
    return sequence_feasible_system(placement.sequence_fit, placement.global_lattice_authority)


def sequence_feasible_system(
    sequence: SequenceFit,
    global_lattice_authority: GlobalLatticeAuthority | None = None,
) -> tuple[_FeasibleSystem, tuple[_LinearExpression, ...]]:
    """Reuse measured correlations without turning fit statistics into facts.

    A compiled nominal state carries physical parameter envelopes. Without
    that state, only a matching supported global authority can replace the
    proposal's residual-based phase/model boxes with a physical joint system.
    No-authority calls retain their existing conditional proposal domain;
    they do not acquire Grid or physical-refutation permission here.
    """
    lattice = sequence.phase_lattice_fit
    relations = sequence.adjacency_relations
    nominal_state = sequence.calibrated_nominal_grid_fit_state
    if global_lattice_authority is not None and (
        global_lattice_authority.state != EvidenceState.SUPPORTED
        or not global_lattice_authority_matches_fit(global_lattice_authority, sequence)
    ):
        raise ValueError("joint physical system requires matching supported global authority")
    independent_global = nominal_state is None and global_lattice_authority is not None
    scale_index = 3 + len(relations) if nominal_state is not None else None
    variable_count = 3 + len(relations) + int(nominal_state is not None)
    bounds: tuple[tuple[float, float], ...] = (
        (
            0.0 if independent_global else lattice.cycle_phase_interval_px.minimum,
            sequence.pitch_fit.pitch_interval_px.maximum if independent_global
            else lattice.cycle_phase_interval_px.maximum,
        ),
        (
            sequence.pitch_fit.frame_width_px.minimum,
            sequence.pitch_fit.frame_width_px.maximum,
        ),
        (
            sequence.pitch_fit.pitch_interval_px.minimum,
            sequence.pitch_fit.pitch_interval_px.maximum,
        ),
        *tuple(
            (item.delta_interval_px.minimum, item.delta_interval_px.maximum)
            for item in relations
        ),
        *(
            ()
            if nominal_state is None
            else (
                (
                    nominal_state.scale_px_per_mm.minimum,
                    nominal_state.scale_px_per_mm.maximum,
                ),
            )
        ),
    )
    origin = lattice.authority.cycle_origin_px
    direction = lattice.direction
    offset = lattice.integer_slot_offset

    def role_expression(role_index: int) -> _LinearExpression:
        role = sequence.template.roles[role_index]
        values = np.zeros(variable_count, dtype=np.float64)
        values[0] = direction
        values[1] = direction if role.role == BoundaryRole.END else 0.0
        values[2] = direction * (offset + role.slot_index)
        for relation_index in range(min(role.slot_index, len(relations))):
            values[3 + relation_index] = direction
        return _LinearExpression(values, origin)

    roles = tuple(
        role_expression(index) for index in range(2 * sequence.template.count)
    )
    absolute_phase = np.zeros(variable_count, dtype=np.float64)
    absolute_phase[0] = direction
    absolute_phase[2] = direction * offset
    gap = np.zeros(variable_count, dtype=np.float64)
    gap[1] = -1.0
    gap[2] = 1.0
    topology_constraints: list[tuple[_LinearExpression, FiniteInterval]] = []
    for relation_index, relation in enumerate(relations):
        measured_separator = (
            isinstance(relation, SeparatorRelation)
            and relation.kind != SeparatorRelationKind.NOMINAL
        )
        if (
            not isinstance(relation, (ContactRelation, OverlapRelation))
            and not measured_separator
        ):
            continue
        signed_gap = (
            FiniteInterval.exact(0.0)
            if isinstance(relation, ContactRelation)
            else relation.signed_gap_interval_px
        )
        assert signed_gap is not None
        expression = np.zeros(variable_count, dtype=np.float64)
        expression[1] = -1.0
        expression[2] = 1.0
        expression[3 + relation_index] = 1.0
        topology_constraints.append(
            (_LinearExpression(expression, 0.0), signed_gap)
        )
    authority_constraints: list[
        tuple[_LinearExpression, FiniteInterval]
    ] = []
    authority = global_lattice_authority
    if authority is not None:
        for constraint in authority.constraints:
            if (
                constraint.kind
                == GlobalLatticeConstraintKind.DIRECT_ROLE_COORDINATE
            ):
                assert constraint.role_index is not None
                binding = sequence.role_bindings[constraint.role_index]
                if binding is None:
                    raise ValueError(
                        "global lattice authority lost a direct role binding"
                    )
                authority_constraints.append(
                    (
                        roles[constraint.role_index],
                        binding.full_position_interval_px,
                    )
                )
            elif constraint.kind == GlobalLatticeConstraintKind.ABSOLUTE_PHASE:
                assert constraint.value_interval_px is not None
                authority_constraints.append(
                    (
                        _LinearExpression(absolute_phase, origin),
                        constraint.value_interval_px,
                    )
                )
    if nominal_state is not None:
        # Nominal Grid was solved against these native absolute anchors.
        # Their model/native marginal hulls do not retain that joint
        # constraint, especially across a measured local advance. Reuse the
        # same full intervals without adding direct rank or moving any edge.
        for role_index in nominal_state.phase_anchor_role_indices:
            binding = sequence.role_bindings[role_index]
            assert binding is not None
            authority_constraints.append(
                (roles[role_index], binding.full_position_interval_px)
            )
    model_constraints = () if independent_global else tuple(
        (expression, interval)
        for expression, interval in zip(
            roles,
            # These expressions are physical boundary coordinates. Statistical
            # fit/model boxes may rank or represent a fit, but cannot remove a
            # state admitted by the full native uncertainty and shared system.
            sequence.model_full_role_intervals_px,
            strict=True,
        )
    ) + (
        (
            _LinearExpression(absolute_phase, origin),
            lattice.absolute_phase_interval_px,
        ),
    )
    constraints = model_constraints + (
        (_LinearExpression(gap, 0.0), sequence.pitch_fit.gap_interval_px),
    ) + tuple(topology_constraints) + tuple(authority_constraints)
    if independent_global:
        # The discrete offset is fixed by this interpretation, but the cycle
        # must vary with the same unknown pitch. Residual-based cycle and
        # absolute-phase boxes use one fitted period and are not necessary
        # physical constraints. Keep the closed cycle boundary conservatively.
        cycle = np.zeros(variable_count, dtype=np.float64)
        cycle[0], cycle[2] = 1.0, -1.0
        constraints += ((_LinearExpression(cycle, 0.0),
                         FiniteInterval(-sequence.pitch_fit.pitch_interval_px.maximum, 0.0)),)
    if nominal_state is not None:
        paired = nominal_state.paired_advance
        if paired is not None:
            bounds = paired.delta_bounds(bounds)
            constraints += tuple(paired.constraints(roles))
        constraints += tuple((role, limit) for index, limit in enumerate(nominal_state.optical_compartment_limits)
                             for role in roles[2 * index:2 * index + 2])
    inequality_rows, inequality_limits = _constraints(constraints)
    if nominal_state is not None:
        assert scale_index is not None
        correlated_rows: list[np.ndarray] = []
        correlated_limits: list[float] = []
        if nominal_state.terminal_limit is not None:
            terminal = roles[nominal_state.terminal_limit.role_index]
            correlated_rows.append(direction * terminal.coefficients)
            correlated_limits.append(direction * (nominal_state.terminal_limit.limit_px - terminal.constant))
        for variable_index, physical_interval in (
            (1, nominal_state.frame_width_mm),
            (2, nominal_state.pitch_mm),
        ):
            upper = np.zeros(variable_count, dtype=np.float64)
            upper[variable_index] = 1.0
            upper[scale_index] = -physical_interval.maximum
            correlated_rows.append(upper)
            correlated_limits.append(0.0)
            lower = np.zeros(variable_count, dtype=np.float64)
            lower[variable_index] = -1.0
            lower[scale_index] = physical_interval.minimum
            correlated_rows.append(lower)
            correlated_limits.append(0.0)
        inequality_rows = np.concatenate(
            (
                inequality_rows,
                np.asarray(correlated_rows, dtype=np.float64),
            ),
            axis=0,
        )
        inequality_limits = np.concatenate(
            (
                inequality_limits,
                np.asarray(correlated_limits, dtype=np.float64),
            )
        )
    return _FeasibleSystem(
        bounds,
        (inequality_rows, inequality_limits),
    ), roles


def _interval_pair_vertices(
    first: FiniteInterval,
    second: FiniteInterval,
    span: FiniteInterval | PositiveInterval,
    direction: int,
) -> tuple[tuple[tuple[float, float], ...], int]:
    """Intersect two native intervals with their signed separation strip."""
    candidates = []
    for left in (first.minimum, first.maximum):
        candidates.extend((left, right) for right in (second.minimum, second.maximum))
        candidates.extend((left, left + direction * width) for width in (span.minimum, span.maximum))
    for right in (second.minimum, second.maximum):
        candidates.extend((right - direction * width, right) for width in (span.minimum, span.maximum))
    return _ordered_hull(tuple(
        (left, right) for left, right in candidates
        if first.contains(left, epsilon=_GEOMETRY_EPSILON)
        and second.contains(right, epsilon=_GEOMETRY_EPSILON)
        and span.minimum - _GEOMETRY_EPSILON
        <= direction * (right - left) <= span.maximum + _GEOMETRY_EPSILON
    )), len(candidates)


def _direct_sequence_solutions(
    placement: FormatPlacement,
    frame_index: int,
    *,
    measured_cell: FiniteInterval | None = None,
) -> tuple[tuple[tuple[float, float], ...], int] | None:
    """Project native direct roles without returning them to the global grid.

    Direct coordinates are measured facts, not additional detector degrees of
    freedom.  One direct side therefore varies only with source-shared W; two
    direct sides retain their observed intervals plus the fixed-W feasibility
    check.  Frames without a direct side remain owned by phase and pitch.
    """

    frame = placement.frames[frame_index]
    direction = placement.sequence_fit.template.direction
    start_direct = (
        frame.start.position_source == PositionSource.OBSERVED_TRANSITION
    )
    end_direct = frame.end.position_source == PositionSource.OBSERVED_TRANSITION
    if not start_direct and not end_direct:
        return None
    width = (
        placement.sequence_fit.template.frame_width_px
        if start_direct and end_direct
        else placement.sequence_fit.pitch_fit.frame_width_px
    )

    candidates: list[tuple[float, float]] = []
    if start_direct and end_direct:
        positions, evaluations = _interval_pair_vertices(
            frame.start.full_position_interval_px,
            frame.end.full_position_interval_px,
            width, direction,
        )
    else:
        direct, inferred = (frame.start, frame.end) if start_direct else (frame.end, frame.start)
        anchor = direct.full_position_interval_px
        # Keep the complete original product unless the measured cell
        # preserves both extreme direct positions and the canonical missing face.
        evaluations = 0
        if (measured_cell is not None and direct.reference_trace_px == inferred.reference_trace_px
                and measured_cell.contains(inferred.canonical_position_px)):
            first, second = (anchor, measured_cell) if start_direct else (measured_cell, anchor)
            positions, evaluations = _interval_pair_vertices(first, second, width, direction)
            axis = 0 if start_direct else 1
            if all(any(p[axis] == endpoint for p in positions) for endpoint in (anchor.minimum, anchor.maximum)):
                return positions, evaluations
        for anchor in (
            direct.full_position_interval_px.minimum,
            direct.full_position_interval_px.maximum,
        ):
            for measured in (width.minimum, width.maximum):
                candidates.append(
                    (
                        (anchor if start_direct else anchor - direction * measured),
                        (anchor + direction * measured if start_direct else anchor),
                    )
                )
        positions = _ordered_hull(tuple(candidates))
        evaluations += len(candidates)
    if not positions:
        raise ValueError("direct frame boundaries have no fixed-W state")
    return positions, evaluations


def _aperture_cross_vertices(
    placement: FormatPlacement,
    bottom_limit_px: float | None = None,
) -> tuple[tuple[tuple[float, float], ...], int]:
    cross = placement.cross_fit
    if cross.boundary_use != OutputBoundaryUse.APERTURE_PAIR:
        raise ValueError("aperture projection cannot consume support geometry")
    height_interval = (
        FiniteInterval.exact(
            cross.bottom_canonical_px - cross.top_canonical_px
        )
        if cross.height_projection_basis
        == CrossHeightProjectionBasis.RETAINED_REVIEW_CANONICAL_HEIGHT
        else cross.fixed_height_px
    )
    bottom_interval = cross.bottom_full_interval_px
    if bottom_limit_px is not None:
        bottom_interval = FiniteInterval(bottom_interval.minimum, min(bottom_interval.maximum,bottom_limit_px))
    vertices, evaluations = _interval_pair_vertices(
        cross.top_full_interval_px, bottom_interval,
        height_interval, 1,
    )
    if not vertices:
        raise ValueError("selected placement has no joint feasible state")
    return vertices, evaluations


def _support_cross_vertices(
    placement: FormatPlacement,
) -> tuple[tuple[tuple[float, float, float], ...], int]:
    """Retain the complete (top, bottom, shared slope) polytope.

    Each boundary is a clipped (position, slope) polygon. Between consecutive
    polygon vertex slopes, both position limits are affine, so their shared
    slope product has vertices only at those breakpoints. Projecting just two
    positions and retaining an arbitrary LP solution would lose slope fibers.
    """
    polygons = _support_cross_polygons(placement)
    if polygons is None:
        raise ValueError("selected placement has no joint feasible state")
    return _shared_slope_polygon_vertices(*polygons)


def support_connections_share_feasible_direction(placement: FormatPlacement) -> bool:
    """Check the same support domains without enumerating projected vertices."""
    polygons = _support_cross_polygons(placement)
    if polygons is None:
        return False
    minimum, maximum = _shared_support_slopes(polygons)
    return minimum <= maximum


def _shared_support_slopes(polygons):
    return (max(min(m for _, m in polygon) for polygon in polygons),
            min(max(m for _, m in polygon) for polygon in polygons))


def _support_cross_polygons(placement):
    support = placement.cross_fit.enclosing_support_pair
    if support is None:
        raise ValueError("enclosing output requires its direct support pair")
    top_binding, bottom_binding = placement.cross_fit.direct_bindings
    if (
        top_binding.full_direction_interval_degrees is None
        or bottom_binding.full_direction_interval_degrees is None
    ):
        raise ValueError("enclosing support lacks measured local directions")
    shared_direction = FiniteInterval(
        max(
            top_binding.full_direction_interval_degrees.minimum,
            bottom_binding.full_direction_interval_degrees.minimum,
        ),
        min(
            top_binding.full_direction_interval_degrees.maximum,
            bottom_binding.full_direction_interval_degrees.maximum,
        ),
    )
    bounds = (
        (
            support.top_full_interval_px.minimum,
            support.top_full_interval_px.maximum,
        ),
        (
            support.bottom_full_interval_px.minimum,
            support.bottom_full_interval_px.maximum,
        ),
        (
            math.tan(math.radians(shared_direction.minimum)),
            math.tan(math.radians(shared_direction.maximum)),
        ),
    )
    # This observed span is the difference of the two native intervals. It
    # adds no coupling beyond them; reject a changed contract rather than
    # silently dropping an independent span constraint.
    if (
        abs(support.observed_span_px.minimum - (bounds[1][0] - bounds[0][1])) > 1.0e-9
        or abs(support.observed_span_px.maximum - (bounds[1][1] - bounds[0][0])) > 1.0e-9
    ):
        raise ValueError("enclosing support span differs from its native intervals")
    polygons = []
    for binding, position, traces, intervals, residual in (
        (top_binding, bounds[0], support.top_trace_coordinates_px, support.top_trace_intervals_px, support.top_straight_model_residual_px),
        (bottom_binding, bounds[1], support.bottom_trace_coordinates_px, support.bottom_trace_intervals_px, support.bottom_straight_model_residual_px),
    ):
        associated = binding.coarse_native_constraint
        if associated is not None:
            region = associated.physical_line_region
            vertices = tuple((p + m * (support.reference_trace_px - region.reference_trace_px), m)
                             for p, m in region.vertices)
            # The candidate-independent region was compiled from these exact
            # coarse intervals/directions and every necessary native interval.
            polygons.append(vertices)
            continue
        native = (placement.support_connection_for(binding.observation_id)
                  or binding.native_continuity_constraint)
        if native is not None:
            region = native.physical_line_region
            vertices = tuple((p + m * (support.reference_trace_px - region.reference_trace_px), m)
                             for p, m in region.vertices)
            # Consume the complete already-compiled native domain, while
            # retaining the enclosing pair's original position/direction bounds.
            for a, b, limit in ((1.0, 0.0, position[1]), (-1.0, 0.0, -position[0]),
                                (0.0, 1.0, bounds[2][1]), (0.0, -1.0, -bounds[2][0])):
                vertices = _clip_line_region(vertices, a, b, limit)
            if not vertices:
                return None
            polygons.append(vertices)
            continue
        vertices = tuple(dict.fromkeys((
            (position[0], bounds[2][0]), (position[1], bounds[2][0]),
            (position[1], bounds[2][1]), (position[0], bounds[2][1]),
        )))
        for trace, interval in zip(traces, intervals, strict=True):
            distance = float(trace) - support.reference_trace_px
            vertices = _clip_line_region(vertices, 1.0, distance, interval.maximum + residual)
            vertices = _clip_line_region(vertices, -1.0, -distance, residual - interval.minimum)
        if not vertices:
            return None
        polygons.append(vertices)
    return tuple(polygons)


def _shared_slope_polygon_vertices(
    top_polygon: tuple[tuple[float, float], ...],
    bottom_polygon: tuple[tuple[float, float], ...],
) -> tuple[tuple[tuple[float, float, float], ...], int]:
    """Join two line polygons without retaining interior slice corners.

    At an interior slope, a corner with neither side at a polygon vertex
    lies on two affine polygon edges. It is a convex combination of the
    corners where that pair of edges starts and ends. Boundary slopes and
    every side vertex remain; no near-collinear or near-equal points merge.
    """
    polygons = (top_polygon, bottom_polygon)
    minimum_slope, maximum_slope = _shared_support_slopes(polygons)
    if minimum_slope > maximum_slope:
        raise ValueError("selected placement has no joint feasible state")
    slopes = sorted({
        minimum_slope, maximum_slope,
        *(m for polygon in polygons for _, m in polygon
          if minimum_slope <= m <= maximum_slope),
    })
    if len(slopes) * 4 > _MAX_SUPPORT_EVALUATIONS:
        raise ValueError("joint feasible projection exceeded its work bound")

    def positions_at_slope(polygon, slope):
        positions = []
        for (p0, m0), (p1, m1) in zip(polygon, (*polygon[1:], polygon[0]), strict=True):
            if m0 == slope:
                positions.append(p0)
            if min(m0, m1) < slope < max(m0, m1):
                positions.append(p0 + (p1 - p0) * (slope - m0) / (m1 - m0))
        if not positions:
            raise ValueError("support slope slice has no feasible position")
        return min(positions), max(positions)

    states = tuple(dict.fromkeys(
        (top, bottom, slope)
        for slope in slopes
        for top in positions_at_slope(polygons[0], slope)
        for bottom in positions_at_slope(polygons[1], slope)
        if (
            slope in (minimum_slope, maximum_slope)
            or (top, slope) in top_polygon
            or (bottom, slope) in bottom_polygon
        )
    ))
    if len(states) > _MAX_PROJECTED_VERTICES:
        raise ValueError("joint feasible projection exceeded its vertex bound")
    return states, 4 * len(slopes)


def enclosing_frame_vertices(placement, frame, vertices):
    """Apply the frame's own reference offset to every shared support vertex."""
    support = placement.cross_fit.enclosing_support_pair
    assert support is not None
    distance = frame.top.reference_trace_px - support.reference_trace_px
    return tuple((top + slope * distance, bottom + slope * distance, slope)
                 for top, bottom, slope in vertices)


class FrameSequenceProjection:
    """Share one original long-axis system among a Frame batch's members."""

    def __init__(self, placement: FormatPlacement):
        self.sequence = placement.sequence_fit
        self.authority = placement.global_lattice_authority
        self.system, self.roles = _sequence_system(placement)
        self.last_index = None
        self.last_solutions = None

    def project_pair(self, index: int) -> tuple[tuple[tuple[float, float], ...], int]:
        if index != self.last_index:
            self.last_solutions = None
            self.last_solutions = _project_pair_vertices(self.system, self.roles[2 * index],
                                                        self.roles[2 * index + 1])
            self.last_index = index
        assert self.last_solutions is not None
        return self.last_solutions


def _divider_scene_limits(placement, divider):
    """Necessary conditions on a wholly inferred Frame at its own reference trace."""
    from .model import BoundaryAxis

    scope = placement.photo_frame_measurement_scope
    fit = placement.sequence_fit
    if (divider is None or scope is None or not divider.roles.divider_scene_pairs
            or fit.calibrated_nominal_grid_fit_state is None or fit.adjacency_relations
            or placement.global_lattice_authority is not None):
        return ()
    extent = scope.domain.source_extent
    shape = (extent.width, extent.height) if placement.width_axis == BoundaryAxis.X else (extent.height, extent.width)
    direction = fit.template.direction
    n = placement.output_slot_count
    if (divider.lane_id != placement.lane_id or divider.width_axis != placement.width_axis
            or divider.source_shape != shape or direction != divider.roles.direction
            or len(divider.partition.compartments) != n or divider.partition.unassigned):
        raise ValueError("Frame Grid scene limits lost their original ordered source")
    ordinal = scope.domain.frame_ordinal
    frame = placement.frames[ordinal-1]
    if (any(fit.role_bindings[2*ordinal-2:2*ordinal])
            or any(b.position_source != PositionSource.INFERRED_SEQUENCE or b.line_evidence is not None
                   for b in (frame.start, frame.end))):
        return ()
    physical = ordinal if direction > 0 else n+1-ordinal
    limits = []
    for pair in divider.roles.divider_scene_pairs:
        if physical not in (pair.divider, pair.divider+1):
            continue
        before = physical == pair.divider
        cells = pair.before if before else pair.after
        end = before == (direction > 0)
        boundary = frame.end if end else frame.start
        reference = boundary.reference_trace_px
        # Bracket the reference with entire, non-overlapping measured cells.
        # A straight edge excluding all three cannot contain the photo there.
        if not (cells[0][0].right-.5 < reference < cells[-1][0].left-.5
                and all(boundary.line.support_projection_px.minimum <= box.left-.5
                        and box.right-.5 <= boundary.line.support_projection_px.maximum for box, _ in cells)):
            continue
        guard = divider.dividers[pair.divider-1].plan.exterior_kernels[0] // 2
        limit = (min(box.top for box, _ in cells)-.5-guard if before else
                 max(box.bottom for box, _ in cells)-.5+guard)
        sign = -1. if before else 1.
        if sign*boundary.canonical_position_px > sign*limit:
            raise ValueError("canonical Grid edge excludes the measured divider scene")
        limits.append((0. if end else sign, sign if end else 0., sign*limit))
    return tuple(limits)


def placement_projection_id(placement, constraint_basis, constraint_ids, *, scene_limits=(), measured_cells=()):
    scope = placement.photo_frame_measurement_scope
    return run_local_id(
        "joint-placement-projection",
        placement.placement_id,
        constraint_basis.value,
        constraint_ids,
        *(() if scope is None else (scope.scope_id, scope.domain.frame_ordinal)),
        *(() if not scene_limits else (scene_limits,)),
        *(() if not measured_cells else (measured_cells,)),
        *(() if not placement.native_support_connections else
          (tuple(item.connection_id for item in placement.native_support_connections),)),
    )


def project_format_placement(
    placement: FormatPlacement, *, frame_sequence: FrameSequenceProjection | None = None, divider_ordinals=None,
    measured_cells: tuple[FiniteInterval, ...] = (),
) -> FeasiblePlacementProjection:
    """Project one placement into bounded same-state frame geometry."""

    if not isinstance(placement, FormatPlacement):
        raise TypeError("joint projection requires a format placement")
    authority = placement.global_lattice_authority
    constraint_basis = (
        SequenceProjectionConstraintBasis.GLOBAL_LATTICE_AUTHORITY
        if authority is not None
        else SequenceProjectionConstraintBasis.MODEL_INTERVALS
    )
    constraint_ids = (
        ()
        if authority is None
        else tuple(item.constraint_id for item in authority.constraints)
    )
    if frame_sequence is not None and (frame_sequence.sequence is not placement.sequence_fit
                                       or frame_sequence.authority is not authority):
        frame_sequence = None
    if frame_sequence is None:
        sequence_system, roles = _sequence_system(placement)
    enclosing = placement.cross_fit.boundary_use == OutputBoundaryUse.ENCLOSING_SUPPORT_PAIR
    if not enclosing:
        cross_vertices, evaluation_count = _aperture_cross_vertices(placement)
        aperture_states = tuple(
            (top, bottom, None)
            for top, bottom in cross_vertices
        )
    else:
        support_vertices, evaluation_count = _support_cross_vertices(placement)
        aperture_states = ()
    scope = placement.photo_frame_measurement_scope
    scene_limits = _divider_scene_limits(placement, divider_ordinals) if divider_ordinals is not None else ()
    if measured_cells:
        nominal = placement.sequence_fit.calibrated_nominal_grid_fit_state
        if (scope is not None or nominal is None or measured_cells != nominal.optical_compartment_limits
                or len(measured_cells) != placement.output_slot_count or divider_ordinals is not None):
            raise ValueError("native projection lost its registered stock partition")
    projected_ordinals = (
        (scope.domain.frame_ordinal,)
        if scope is not None
        else tuple(range(1, placement.output_slot_count + 1))
    )
    frames: list[tuple[JointFrameState, ...]] = []
    # Never carry an LP solution into a different system or placement.
    width_solutions = {} if frame_sequence is None and len(projected_ordinals) > 1 else None
    for ordinal in projected_ordinals:
        sequence_index = ordinal - 1
        direct_solutions = _direct_sequence_solutions(placement, sequence_index,
            measured_cell=measured_cells[sequence_index] if measured_cells else None)
        if direct_solutions is None and frame_sequence is not None:
            sequence_solutions, evaluations = frame_sequence.project_pair(sequence_index)
        elif direct_solutions is None:
            sequence_solutions, evaluations = _project_pair_vertices(
                sequence_system,
                roles[2 * sequence_index],
                roles[2 * sequence_index + 1],
                width_solutions=width_solutions,
            )
        else:
            direct_positions, evaluations = direct_solutions
            sequence_solutions = direct_positions
        # Intersect this member's projected (start, end) polygon. The
        # shared LP, other photos and the native role intervals stay intact.
        for limit in scene_limits:
            sequence_solutions = _clip_line_region(sequence_solutions, *limit)
            if not sequence_solutions or len(sequence_solutions) > _MAX_PROJECTED_VERTICES:
                raise ValueError("photo scene has no bounded joint Grid projection")
        evaluation_count += evaluations
        if not enclosing:
            cross_shift = (
                placement.frames[sequence_index].top.canonical_position_px
                - placement.cross_fit.top_canonical_px
            )
            cross_states = tuple(
                (top + cross_shift, bottom + cross_shift, support_slope)
                for top, bottom, support_slope in aperture_states
            )
        else:
            cross_states = enclosing_frame_vertices(placement, placement.frames[sequence_index], support_vertices)
        states = []
        for start, end in sequence_solutions:
            states.extend(
                JointFrameState(
                    start,
                    end,
                    top,
                    bottom,
                    support_slope,
                )
                for top, bottom, support_slope in cross_states
            )
        if not states:
            raise ValueError("selected placement projected no feasible frame state")
        frames.append(tuple(states))
    return FeasiblePlacementProjection(
        projection_id=placement_projection_id(placement, constraint_basis, constraint_ids,
                                              scene_limits=scene_limits, measured_cells=measured_cells),
        placement_id=placement.placement_id,
        frame_states=tuple(frames),
        extreme_evaluation_count=evaluation_count,
        sequence_constraint_basis=constraint_basis,
        global_lattice_constraint_ids=constraint_ids,
        projected_frame_ordinals=(() if scope is None else projected_ordinals),
    )


def refine_inferred_bottom_projection(placement, projection, exterior_support):
    """Intersect only the inferred Cross side and reuse all original W states."""
    scope = placement.photo_frame_measurement_scope
    cross = placement.cross_fit
    if (scope is None or cross.direct_pair or tuple(item.role for item in cross.direct_bindings)!=(BoundaryRole.TOP,)
            or projection.placement_id!=placement.placement_id
            or projection.projected_frame_ordinals!=(scope.domain.frame_ordinal,)):
        raise ValueError("exterior support requires the original scoped inferred bottom")
    ordinal = scope.domain.frame_ordinal
    shift = placement.frames[ordinal-1].top.canonical_position_px-cross.top_canonical_px
    vertices, _ = _aperture_cross_vertices(placement, exterior_support.outer_limit_px-shift)
    originals = projection.states_for_frame(ordinal)
    width_states = dict.fromkeys((item.sequence_start_px,item.sequence_end_px) for item in originals)
    states = tuple(JointFrameState(start,end,top+shift,bottom+shift,None)
                   for start,end in width_states for top,bottom in vertices)
    return replace(projection,frame_states=(states,))
