"""Typed logical-work bounds for conditional native photo-frame output."""
from __future__ import annotations

from typing import Sequence

from .model import BoundaryRole, PositionSource
from .output_model import OutputBoundaryUse, OutputFootprint
from .template_cross_model import CrossFit, CrossLineProjectionBasis, CrossRoleBinding
from .template_cross_output_membership import scoped_enclosing_veto_indices
from .template_feasible_geometry import FeasiblePlacementProjection
from .template_model import ContactRelation, OverlapRelation, SeparatorRelation, SeparatorRelationKind
from .template_phase_model import GlobalLatticeConstraintKind, PhaseFitResult
from .template_placement import FormatPlacement
from .template_photo_frame_collection import PhotoFrameCrossCollection

_DTO = 1
_QSEQ_BOTH_DIRECT, _QSEQ_ONE_DIRECT, _QSEQ_NONE_DIRECT = 12, 4, 32
_QCROSS_APERTURE, _QCROSS_ENCLOSING = 12, 32


def _require(value, label):
    if value is None:
        raise TypeError(f"{label} is required as a frozen typed field")
    return value


def _hull(v: int) -> int:
    return _DTO + v + v * max(1, v.bit_length()) + 2 * v + 2 * v + 2 * v + 4 * v + v + v


def _clip(v: int) -> int:
    return _DTO + v + 4 * v + 6 + _hull(v + 4)


def _validate(v: int) -> int:
    return _DTO + 2 * v + v + _hull(v) + v


def _rect(v: int) -> int:
    return _DTO + _clip(v) + 4 * (v + 4) + 2 + _hull(4)


def _coverage(v: int) -> int:
    return _DTO + 16 + _clip(v) + 4 * (v + 4) + 4 + 4


def _saturation(v: int) -> int:
    return _DTO + 16 + 4 * _DTO + 32 + 8 * v + _DTO


def _source_validate(v: int) -> int:
    return _DTO + _validate(v) + _validate(4) + _validate(8) + _rect(v) + 16 + 16 + 4 * _DTO + 4 * v + _clip(4) + _DTO


def _sequence_binding_scan(binding) -> int:
    return _DTO if binding is None else _DTO + 3 + len(binding.correlated_binding_group_ids)


def _cross_binding_scan(binding: CrossRoleBinding) -> int:
    return _DTO + 4 + len(binding.trace_coordinates_px) + len(binding.trace_position_intervals_px) + len(binding.source_observation_ids) + len(binding.conditional_family_ids)


def _fit_scope_id(fit: CrossFit) -> str | None:
    ids = {binding.measurement_scope_id for binding in fit.direct_bindings if binding.measurement_scope_id is not None}
    if len(ids) > 1:
        raise ValueError("CrossFit contains multiple measurement scopes")
    return next(iter(ids), None)


def _lattice_scan(phase: PhaseFitResult, role_count: int, adjacency_count: int) -> int:
    authority = phase.global_lattice_authority
    if authority is None:
        return 0
    constraints = tuple(item for item in authority.constraints if item.kind in (GlobalLatticeConstraintKind.DIRECT_ROLE_COORDINATE, GlobalLatticeConstraintKind.ABSOLUTE_PHASE))
    return _DTO + role_count + role_count * adjacency_count + sum(_DTO + 4 + len(item.observation_ids) for item in constraints) + len(authority.role_observation_ids)


def photo_frame_compose_work_bound(phase: PhaseFitResult, fit: CrossFit) -> int:
    """Bound full F/R composition, identity, lattice, and enclosing replace validation."""
    sequence = _require(phase.best, "phase.best")
    F, roles = sequence.template.count, sequence.role_bindings
    if len(roles) != 2 * F:
        raise ValueError("SequenceFit role bindings do not cover all F frames")
    missing = sum(binding is None for binding in roles)
    bound_ids = tuple(binding.observation_id for binding in roles if binding is not None)
    facts = () if phase.direct_role_binding_authority is None else phase.direct_role_binding_authority.facts
    total = _DTO + F + len(roles) + missing * len(roles) + sum(_sequence_binding_scan(item) for item in roles)
    total += len(facts) + len(bound_ids) + sum(_cross_binding_scan(item) for item in (*fit.direct_bindings, *fit.inferred_bindings))
    if _fit_scope_id(fit) is not None:
        total += 4 * len(roles) + 2 * _DTO
    total += F * (4 + 4 + 8 + 1 + len(fit.direct_bindings))
    total += _DTO + 4 * F + 12 * F + F * (4 * len(bound_ids) + 4) + _DTO + 5 * F
    if fit.boundary_use == OutputBoundaryUse.ENCLOSING_SUPPORT_PAIR:
        total += _DTO + 5 * F
    return total + _lattice_scan(phase, len(roles), len(sequence.adjacency_relations))


def _qseq(placement: FormatPlacement, ordinal: int) -> int:
    frame = placement.frames[ordinal - 1]
    start = _require(frame.start, "TemplateFrame.start").position_source == PositionSource.OBSERVED_TRANSITION
    end = _require(frame.end, "TemplateFrame.end").position_source == PositionSource.OBSERVED_TRANSITION
    return _QSEQ_BOTH_DIRECT if start and end else _QSEQ_ONE_DIRECT if start or end else _QSEQ_NONE_DIRECT


def _topology_count(sequence) -> int:
    return sum(isinstance(r, (ContactRelation, OverlapRelation)) or isinstance(r, SeparatorRelation) and r.kind != SeparatorRelationKind.NOMINAL for r in sequence.adjacency_relations)


def _sequence_system_work(sequence, lattice) -> int:
    relations, roles = sequence.adjacency_relations, sequence.role_bindings
    A, R, nominal = len(relations), len(roles), sequence.calibrated_nominal_grid_fit_state
    d, topology = 3 + A + int(nominal is not None), _topology_count(sequence)
    authority_count = 0 if lattice is None else sum(c.kind in (GlobalLatticeConstraintKind.DIRECT_ROLE_COORDINATE, GlobalLatticeConstraintKind.ABSOLUTE_PHASE) for c in lattice.constraints)
    C = authority_count + (0 if nominal is None else len(nominal.phase_anchor_role_indices))
    N = R + 2 + topology + C
    total = _DTO + d + R * d + R * A + (2 + topology + C) * d + N + N * d + 2 * N * d + 2 * N
    return total if nominal is None else total + 4 * d + (2 * N + 4) * d


def photo_frame_projection_work_bound(placement: FormatPlacement) -> int:
    """Bound sequence-system preparation, state materialization, and 130*K+64."""
    sequence, F = placement.sequence_fit, placement.output_slot_count
    if F != sequence.template.count or len(placement.frames) != F:
        raise ValueError("FormatPlacement does not retain its complete F frames")
    scope = placement.photo_frame_measurement_scope
    ordinals = (scope.domain.frame_ordinal,) if scope is not None else tuple(range(1, F + 1))
    qcross = _QCROSS_ENCLOSING if placement.cross_fit.boundary_use == OutputBoundaryUse.ENCLOSING_SUPPORT_PAIR else _QCROSS_APERTURE
    S_bound = sum(_qseq(placement, ordinal) * qcross for ordinal in ordinals)
    total = _sequence_system_work(sequence, placement.global_lattice_authority) + 130 * len(ordinals) + 64 + _DTO + 2 * len(ordinals) + 6 * S_bound
    return (total + (0 if placement.global_lattice_authority is None else len(placement.global_lattice_authority.constraints))
            + sum(128 * (len(c.physical_line_region.vertices) + 8) ** 2
                  for c in placement.native_support_connections))


def _cross_profile(binding: CrossRoleBinding, connection=None, *, protection_span=None) -> tuple[int, int, int, int]:
    if connection is not None:
        # The source connection owner has already compiled this immutable
        # polygon before attaching it to a placement. Its complete native
        # rows remain part of protection; no new cold clipping is done here.
        count = (len(connection.protection_trace_intervals_px)
                 if connection.whole_span_is_covered(protection_span) else len(connection.trace_position_intervals_px))
        return (count, 0,
            max(1, len(connection.physical_line_region.vertices)),
            8 + _cross_binding_scan(binding) + len(binding.source_observation_ids))
    continuation, coarse = binding.native_continuity_constraint, binding.coarse_native_constraint
    coordinates = binding.trace_coordinates_px if continuation is None else continuation.trace_coordinates_px
    intervals = binding.trace_position_intervals_px if continuation is None else continuation.trace_position_intervals_px
    if not intervals:
        coordinates = ()
    if len(coordinates) != len(intervals):
        raise ValueError("cross trace coordinates and intervals disagree")
    t, a = len(intervals), 0 if coarse is None else len(coarse.trace_position_intervals_px)
    q = 0 if binding.physical_line_region is None else len(binding.physical_line_region.vertices)
    cold = 0
    if continuation is not None:
        q0 = len(continuation.original_physical_line_region.vertices)
        q = max(q, q0 + 2 * t)
        cold = _DTO + t + 2 * t + sum(q0 + i + 1 for i in range(2 * t)) + 2 * t + q + _DTO
    if coarse is not None:
        q = max(q, len(coarse.physical_line_region.vertices))
    return t, a, max(1, q), cold + _cross_binding_scan(binding) + len(binding.source_observation_ids)


def _project_work(q: int) -> int:
    return _DTO + q + 3 * q


def _sequence_line_work(boundary) -> int:
    evidence = boundary.line_evidence
    if evidence is None:
        return 0
    connection = evidence.sequence_connection_constraint
    region = evidence.physical_line_region if connection is None else connection.original_physical_line_region
    q0, t = (0 if region is None else len(region.vertices)), 0 if connection is None else len(connection.trace_coordinates_px)
    q = q0 + 2*t
    total = _DTO + 8 + 2 + 2 + q
    if region is not None:
        total += 2 * _project_work(max(1, q))
        if evidence.physical_position_offset_px.width > 0.0:
            shifted = 2 * max(1, q) if len({slope for _position, slope in region.vertices}) > 1 else 2
            total += shifted + _hull(shifted) + _clip(shifted) + _clip(shifted + 2)
        else:
            total += max(1, q) + _clip(max(1, q)) + _clip(max(1, q) + 2)
    if connection is not None:
        total += _DTO + t + 2 * t + sum(q0 + i + 1 for i in range(2 * t)) + 2 * t + _DTO
    return total


def _cross_binding(cross: CrossFit, role: BoundaryRole) -> CrossRoleBinding:
    direct = next((item for item in cross.direct_bindings if item.role == role), None)
    if direct is not None:
        return direct
    inferred = _require(next((item for item in cross.inferred_bindings if item.role == role), None), f"CrossFit.{role.value} binding")
    sources = tuple(item for item in cross.direct_bindings if item.observation_id in inferred.source_observation_ids)
    if len(sources) != 1:
        raise ValueError("inferred cross role does not retain one direct source")
    return sources[0]


def _aperture_entry_work(binding: CrossRoleBinding, cross: CrossFit) -> int:
    t, _a, q, _other = _cross_profile(binding)
    q = q if cross.line_projection_basis != CrossLineProjectionBasis.RETAINED_REVIEW_STATISTICAL_FIT else 0
    return _DTO + 8 + t + 2 * t + 12 + 2 * t + 2 + (2 * _project_work(q) if q else 0)


def _native_protection_work(placement: FormatPlacement, frame, states: Sequence) -> int:
    S, cross = len(states), placement.cross_fit
    if not S:
        raise ValueError("native output requires a nonempty frozen state tuple")
    top, bottom = _cross_binding(cross, BoundaryRole.TOP), _cross_binding(cross, BoundaryRole.BOTTOM)
    enclosing = cross.boundary_use == OutputBoundaryUse.ENCLOSING_SUPPORT_PAIR
    span = None
    if enclosing:
        from ...domain import FiniteInterval
        span = FiniteInterval(
            min(frame.start.full_position_interval_px.minimum, frame.end.full_position_interval_px.minimum),
            max(frame.start.full_position_interval_px.maximum, frame.end.full_position_interval_px.maximum))
    connections = tuple(placement.support_connection_for(binding.observation_id) if enclosing else None
                        for binding in (top, bottom))
    protections = tuple(placement.support_protection_for(binding.observation_id) if enclosing else None
                        for binding in (top, bottom))
    profiles = tuple(_cross_profile(binding, connection, protection_span=span)
                     for binding, connection in zip((top, bottom), connections, strict=True))
    profiles = tuple((max(p[0], _cross_profile(binding, protection, protection_span=span)[0]), *p[1:])
                     if protection is not None else p
                     for p, binding, protection in zip(profiles, (top, bottom), protections, strict=True))
    t, a = sum(p[0] for p in profiles), sum(p[1] for p in profiles)
    n, h = t + a, t + a + 1
    span_scan = 0
    if enclosing:
        from .template_output import _support_trace_intervals
        h = 1 + sum(not span.contains(float(trace))
            for binding, connection, protection in zip((top, bottom), connections, protections, strict=True)
            for trace, _ in _support_trace_intervals(binding, connection=connection,
                                                      protection=protection, protection_span=span))
        span_scan = 4 * n
    total = _DTO + 4 * S + S + 2 * S + 2 * S + 2 * n + n * h + h * (4 * S + (8 * S if cross.boundary_use == OutputBoundaryUse.ENCLOSING_SUPPORT_PAIR else 0) + 6 * S) + n * S + 2 * S
    total += span_scan
    total += sum(p[3] for p in profiles) + _sequence_line_work(frame.start) + _sequence_line_work(frame.end)
    if cross.boundary_use == OutputBoundaryUse.ENCLOSING_SUPPORT_PAIR:
        # Two direction limits, four endpoint offsets and two extra lines
        # per state. The original joint product still has four corners.
        total += 64 + 48 * S + 4 * S + n * S + S * (3 * n + 6) * 5
    else:
        total += (S + 1) * (_aperture_entry_work(top, cross) + _aperture_entry_work(bottom, cross)) + 2 * S * (2 + 2 * t) + 2
    return total


def _native_polygon_work(placement: FormatPlacement, S: int) -> int:
    v, enclosing = 4 * S, placement.cross_fit.boundary_use == OutputBoundaryUse.ENCLOSING_SUPPORT_PAIR
    total = _DTO + _hull(4) + S * (8 + _hull(4)) + _hull(v) + _validate(4) + _validate(v)
    total += S * (8 + _hull(4)) + _hull(v) + _rect(v) + _saturation(v) + _clip(4) + 32 * S + 32 * S + 4 * S
    return total + (S + 16 * S if enclosing else 0) + _source_validate(v)


def native_photo_output_work_bound(placement: FormatPlacement, projection: FeasiblePlacementProjection, ordinal: int) -> int:
    """Bound one native output using ``states_for_frame(ordinal)``'s actual S."""
    if type(ordinal) is not int or not 1 <= ordinal <= placement.output_slot_count:
        raise ValueError("native output ordinal is outside the placement")
    states = projection.states_for_frame(ordinal)
    if not states:
        raise ValueError("projection contains no frozen states for the ordinal")
    return _native_protection_work(placement, placement.frames[ordinal - 1], states) + _native_polygon_work(placement, len(states))


def _common_slot_work(items: tuple[tuple[FormatPlacement, OutputFootprint], ...]) -> int:
    if not items:
        raise ValueError("common slot has no native members")
    vertices, total = tuple(len(output.mandatory_source_footprint) for _p, output in items), _DTO
    if any(count <= 0 for count in vertices):
        raise ValueError("native mandatory polygon has no frozen vertices")
    P = sum(vertices)
    for placement, output in items:
        total += _DTO + 8 + 7 + 6 + len(output.envelope.global_lattice_constraint_ids) + _hull(4) + _DTO
    total += _hull(P) + _rect(P) + _saturation(P) + _clip(4) + 2 * len(items) + _DTO
    total += sum(_hull(4) + _coverage(v) for v in vertices)
    if len(items) >= 3 and scoped_enclosing_veto_indices(tuple(placement.cross_fit for placement, _ in items)):
        total += 2 * _hull(P) + 64 * len(items)
    return total + _hull(P) + _source_validate(P) + _DTO + 4 * len(items)


def common_photo_output_work_bound(placements: Sequence[FormatPlacement], native_outputs: Sequence[OutputFootprint]) -> int:
    """Bound one slot's full common window and all of its native leaf budgets."""
    placement_tuple, output_tuple = tuple(placements), tuple(native_outputs)
    if not placement_tuple or len(placement_tuple) != len(output_tuple):
        raise ValueError("common output requires placements")
    ordinal = output_tuple[0].envelope.lane_ordinal
    for placement, output in zip(placement_tuple, output_tuple, strict=True):
        if (output.envelope.placement_id != placement.placement_id or output.envelope.lane_ordinal != ordinal
                or placement.photo_frame_measurement_scope is not None
                and placement.photo_frame_measurement_scope.domain.frame_ordinal != ordinal):
            raise ValueError('common work lost its complete native placement/slot map')
    return _common_slot_work(tuple(zip(placement_tuple, output_tuple, strict=True)))


def _phase_ledger(phase: PhaseFitResult) -> int:
    sequence = _require(phase.best, "phase.best")
    total = _DTO + len(sequence.role_bindings) + len(sequence.adjacency_relations) + len(phase.registered_direct_observation_ids) + len(phase.competition_scopes) + len(phase.competition_scope_evaluations)
    if phase.direct_role_binding_authority is not None:
        total += len(phase.direct_role_binding_authority.facts)
    return total


def completed_photo_output_work_bound(batch: PhotoFrameCrossCollection, phase: PhaseFitResult) -> int:
    """Prepay final complete ledgers from the already frozen Cross leaf sets.

    Polygon/coverage DTOs are charged at their per-slot constructors. This
    ledger counts the subsequent identity/group/source/authority traversals;
    the original H/partial/native-size forecasts cover their own replays.
    """
    if not batch.complete:
        raise ValueError('completed output work requires all frozen Cross leaves')
    F, R = len(batch.frame_scopes), len(phase.best.role_bindings)
    M = sum(len(item.member_fits) for item in batch.assessments)
    groups = sum(len(group) for item in batch.assessments for group in item.group_member_indices)
    enclosing = sum(len(item.enclosing_member_indices) for item in batch.assessments)
    membership = sum(len(item.membership_coverage) for item in batch.assessments)
    # Common: complete identity/group/slot maps and all frame/source checks.
    common = _DTO + M + 2*groups + M + enclosing + 7*M + M*(4*F+R) + 4*F + 6*M
    # Authority: member IDs, aspect/domain/center/use arrays and membership.
    authority = _DTO + 7*M + F + membership
    attempt = _DTO + 6 + 4 + 7 + F
    native_history = _DTO + 9*M + M*(4*F+R) + F*R
    return common + authority + attempt + native_history + _phase_ledger(phase)
