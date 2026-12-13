"""Prove independent closure of the fixed sequence lattice unknowns."""

from __future__ import annotations

from typing import Sequence

from ...domain import EvidenceState, FiniteInterval, ObservationId
from .model import BoundaryRole
from .template_model import (
    AdjacencyRelation,
    OverlapRelation,
    SeparatorRelation,
    SeparatorRelationKind,
    SequenceBindingUse,
    SequenceFit,
    SequenceRoleBinding,
    TemplateRole,
    adjacency_prefix_coefficients,
)
from .template_direct_role_authority import DirectRoleBindingAuthority
from .template_phase_model import (
    GlobalLatticeAuthority,
    GlobalLatticeAuthorityBasis,
    GlobalLatticeConstraint,
    GlobalLatticeConstraintKind,
    TemplatePhaseInput,
)


def _constraint_rank(rows: Sequence[tuple[float, float, float]]) -> int:
    """Return the exact rank of the fixed three-unknown system."""

    matrix = [list(map(float, row)) for row in rows]
    rank = 0
    for column in range(3):
        pivot = next(
            (
                index
                for index in range(rank, len(matrix))
                if abs(matrix[index][column]) > 1.0e-12
            ),
            None,
        )
        if pivot is None:
            continue
        matrix[rank], matrix[pivot] = matrix[pivot], matrix[rank]
        divisor = matrix[rank][column]
        matrix[rank] = [value / divisor for value in matrix[rank]]
        for index, row in enumerate(matrix):
            if index == rank or abs(row[column]) <= 1.0e-12:
                continue
            factor = row[column]
            matrix[index] = [
                value - factor * pivot_value
                for value, pivot_value in zip(
                    row,
                    matrix[rank],
                    strict=True,
                )
            ]
        rank += 1
        if rank == 3:
            break
    return rank


def _direct_role_rows(
    fit: SequenceFit,
    authorized_role_indices: set[int] | None,
    adjacency_relations: tuple[AdjacencyRelation, ...] | None = None,
) -> tuple[
    tuple[TemplateRole, SequenceRoleBinding, tuple[float, float, float]],
    ...,
]:
    by_evidence_group: dict[
        ObservationId,
        tuple[TemplateRole, SequenceRoleBinding, tuple[float, float, float]],
    ] = {}
    for role, binding in zip(
        fit.template.roles,
        fit.role_bindings,
        strict=True,
    ):
        if (
            binding is None
            or binding.use != SequenceBindingUse.PHASE_ANCHOR
            or authorized_role_indices is not None
            and role.role_index not in authorized_role_indices
        ):
            continue
        width_count, pitch_count, _fixed_delta = (
            adjacency_prefix_coefficients(
                fit.adjacency_relations
                if adjacency_relations is None else adjacency_relations,
                role.slot_index,
            )
        )
        value = (
            role,
            binding,
            (
                1.0,
                float(
                    fit.template.direction
                    * (width_count + int(role.role == BoundaryRole.END))
                ),
                float(fit.template.direction * pitch_count),
            ),
        )
        current = by_evidence_group.get(binding.evidence_group_id)
        if current is None or role.role_index < current[0].role_index:
            by_evidence_group[binding.evidence_group_id] = value
    return tuple(
        by_evidence_group[identity]
        for identity in sorted(by_evidence_group, key=str)
    )


def _direct_role_value_interval(
    fit: SequenceFit,
    role: TemplateRole,
    binding: SequenceRoleBinding,
) -> FiniteInterval:
    """Remove measured fixed-gap prefixes from one native role interval."""

    offset = _direct_role_fixed_gap_interval(fit, role.slot_index)
    position = binding.full_position_interval_px
    return FiniteInterval(
        position.minimum - offset.maximum,
        position.maximum - offset.minimum,
    )


def _direct_role_fixed_gap_interval(fit, slot_index):
    fixed_minimum = 0.0
    fixed_maximum = 0.0
    for relation in fit.adjacency_relations[:slot_index]:
        signed_gap = None
        if isinstance(relation, OverlapRelation):
            signed_gap = relation.signed_gap_interval_px
        elif (
            isinstance(relation, SeparatorRelation)
            and relation.kind != SeparatorRelationKind.NOMINAL
        ):
            signed_gap = relation.signed_gap_interval_px
        if signed_gap is None:
            continue
        fixed_minimum += signed_gap.minimum
        fixed_maximum += signed_gap.maximum
    return (FiniteInterval(fixed_minimum, fixed_maximum) if fit.template.direction > 0
            else FiniteInterval(-fixed_maximum, -fixed_minimum))


def direct_role_constraint_rank(
    fit: SequenceFit,
    authorized_role_indices: Sequence[int] | None = None,
    *,
    adjacency_relations: tuple[AdjacencyRelation, ...] | None = None,
) -> int:
    """Return retained-anchor rank in the algebra that will be fitted."""

    if not isinstance(fit, SequenceFit):
        raise TypeError("direct-role rank requires a sequence fit")
    authorized = (
        None
        if authorized_role_indices is None
        else set(authorized_role_indices)
    )
    return _constraint_rank(
        tuple(
            coefficients
            for _role, _binding, coefficients in _direct_role_rows(
                fit,
                authorized,
                adjacency_relations,
            )
        )
    )


def global_lattice_authority_matches_fit(
    authority: GlobalLatticeAuthority,
    fit: SequenceFit,
) -> bool:
    """Return whether one supported authority belongs to this exact fit.

    The authority is assessed after the discrete placement and every measured
    local advance are fixed. Output projection may therefore reuse its direct
    coordinate constraints only when the retained phase-anchor mapping and the
    canonical adjacency algebra are unchanged.
    """

    if (
        not isinstance(authority, GlobalLatticeAuthority)
        or not isinstance(fit, SequenceFit)
        or authority.state != EvidenceState.SUPPORTED
    ):
        return False
    expected = tuple(
        (
            role.role_index,
            binding.observation_id,
            coefficients,
            _direct_role_value_interval(fit, role, binding),
        )
        for role, binding, coefficients in _direct_role_rows(fit, None)
    )
    actual = tuple(
        (
            constraint.role_index,
            constraint.observation_ids[0],
            constraint.coefficients,
            constraint.value_interval_px,
        )
        for constraint in authority.constraints
        if constraint.kind
        == GlobalLatticeConstraintKind.DIRECT_ROLE_COORDINATE
    )
    return actual == expected


def _direct_constraint(index, identity, coefficients, position):
    return GlobalLatticeConstraint(
        constraint_id=f"direct-role:{index}:{identity}",
        kind=GlobalLatticeConstraintKind.DIRECT_ROLE_COORDINATE,
        coefficients=coefficients, observation_ids=(identity,),
        role_index=index, value_interval_px=position,
    )


def measured_anchor_gap(template, bindings, direct_by_id, pitch_authority):
    """Test the nominal gap using only the immutable, pre-adjacency role map."""
    import numpy as np

    prior = template.gap_prior_px
    if prior.minimum != prior.maximum or len(bindings) < template.count + 2:
        return None
    roles = template.roles
    constraints = []
    slots, indices, groups, supports, references = set(), set(), set(), set(), set()
    for index, identity in bindings:
        anchor = direct_by_id.get(identity)
        if (anchor is None or not anchor.direct or not anchor.intrinsic_coordinate_basis
                or anchor.line_evidence is None or not 0 <= index < len(roles)
                or roles[index].role not in anchor.qualified_anchor_roles
                or index in indices or anchor.evidence_group_id in groups
                or anchor.binding_support_id in supports):
            return None
        role = roles[index]
        indices.add(index)
        groups.add(anchor.evidence_group_id)
        supports.add(anchor.binding_support_id)
        slots.add(role.slot_index)
        references.add(anchor.line_evidence.reference_trace_px)
        coefficients = (1., float(template.direction * (role.role == BoundaryRole.END)),
                        float(template.direction * role.slot_index))
        constraints.append(_direct_constraint(index, identity, coefficients, anchor.full_interval_px))
    # Every photo must contribute, with at least two complete independent
    # widths. This also guarantees rank three for the original coordinates.
    if len(slots) != template.count or len(references) != 1:
        return None
    estimator, intervals = direct_lattice_estimator(constraints)
    # Project P-W jointly. An endpoint's residual and complete native interval
    # enter once, with the sign of its combined coefficient.
    low = high = 0.
    for weight, (interval, radius) in zip(np.array((0., -1., 1.)) @ estimator, intervals, strict=True):
        values = weight * (interval.minimum - radius), weight * (interval.maximum + radius)
        low += min(values)
        high += max(values)
    if low <= prior.maximum + 1.e-7:
        return None
    low = max(float(low), pitch_authority.minimum - template.frame_width_px.maximum)
    high = min(float(high), pitch_authority.maximum - template.frame_width_px.minimum)
    return None if low > high else FiniteInterval(low, high)


def direct_lattice_estimator(constraints):
    """Close one rank-three estimator and preserve every raw interval and residual."""
    import numpy as np

    rows = np.asarray([constraint.coefficients for constraint in constraints], dtype=np.float64)
    if len(rows) < 3 or int(np.linalg.matrix_rank(rows)) != 3:
        raise ValueError("retained direct lattice no longer has rank three")
    intervals = tuple(constraint.value_interval_px for constraint in constraints)
    if any(interval is None for interval in intervals):
        raise ValueError("direct lattice constraint lacks a coordinate interval")
    centers = np.asarray([interval.center for interval in intervals], dtype=np.float64)
    solution = np.linalg.lstsq(rows, centers, rcond=None)[0]
    residuals = np.abs(rows @ solution - centers)
    return np.linalg.pinv(rows), tuple(
        (interval, 0.0 if residual <= 1.0e-7 else float(residual))
        for interval, residual in zip(intervals, residuals, strict=True))


def direct_lattice_reference_role_intervals(fit, authority):
    """Project the complete rank-three native coordinate system at its reference trace."""
    import numpy as np

    if not global_lattice_authority_matches_fit(authority, fit):
        raise ValueError('direct lattice role projection requires its own retained fit')
    constraints = tuple(item for item in authority.constraints
                        if item.kind == GlobalLatticeConstraintKind.DIRECT_ROLE_COORDINATE)
    estimator, intervals = direct_lattice_estimator(constraints)
    direction = fit.template.direction
    result = []
    for role in fit.template.roles:
        width, pitch, _ = adjacency_prefix_coefficients(fit.adjacency_relations, role.slot_index)
        coefficients = np.asarray((1.0, direction * (width + int(role.role == BoundaryRole.END)), direction * pitch))
        offset = _direct_role_fixed_gap_interval(fit, role.slot_index)
        minimum, maximum = offset.minimum, offset.maximum
        for weight, (interval, radius) in zip(coefficients @ estimator, intervals, strict=True):
            values = weight * (interval.minimum - radius), weight * (interval.maximum + radius)
            minimum += min(values)
            maximum += max(values)
        result.append(FiniteInterval(float(minimum), float(maximum)))
    return tuple(result)


def assess_global_lattice_authority(
    fit: SequenceFit,
    phase_input: TemplatePhaseInput,
    *,
    direct_role_authority: DirectRoleBindingAuthority | None = None,
) -> GlobalLatticeAuthority:
    """Close ``phase``, ``W``, and ``pitch`` only from direct constraints."""

    if not isinstance(fit, SequenceFit):
        raise TypeError("global lattice authority requires a sequence fit")
    if not isinstance(phase_input, TemplatePhaseInput):
        raise TypeError("global lattice authority requires the exact phase input")
    if direct_role_authority is not None and not isinstance(
        direct_role_authority,
        DirectRoleBindingAuthority,
    ):
        raise TypeError("global lattice authority requires typed direct-role authority")
    authorized_role_indices = (
        None
        if direct_role_authority is None
        else set(direct_role_authority.supported_role_indices)
    )
    constraints: list[GlobalLatticeConstraint] = []
    role_rows: list[tuple[float, float, float]] = []
    role_ids: list[ObservationId] = []
    for role, binding, coefficients in _direct_role_rows(
        fit,
        authorized_role_indices,
    ):
        role_rows.append(coefficients)
        role_ids.append(binding.observation_id)
        constraints.append(_direct_constraint(role.role_index, binding.observation_id, coefficients,
                                              _direct_role_value_interval(fit, role, binding)))
    direct_rank = _constraint_rank(role_rows)
    evidence = phase_input.global_lattice_evidence
    joint_rows = list(role_rows)
    if (
        phase_input.phase_authority_px is not None
        and evidence.phase_observation_ids
    ):
        coefficients = (1.0, 0.0, 0.0)
        joint_rows.append(coefficients)
        constraints.append(
            GlobalLatticeConstraint(
                constraint_id="registered:absolute-phase",
                kind=GlobalLatticeConstraintKind.ABSOLUTE_PHASE,
                coefficients=coefficients,
                observation_ids=evidence.phase_observation_ids,
                role_index=None,
                value_interval_px=phase_input.phase_authority_px,
            )
        )
    if evidence.frame_width_observation_ids:
        coefficients = (0.0, 1.0, 0.0)
        joint_rows.append(coefficients)
        constraints.append(
            GlobalLatticeConstraint(
                constraint_id="registered:frame-width",
                kind=GlobalLatticeConstraintKind.FRAME_WIDTH,
                coefficients=coefficients,
                observation_ids=evidence.frame_width_observation_ids,
                role_index=None,
                value_interval_px=None,
            )
        )
    if evidence.pitch_observation_ids:
        coefficients = (0.0, 0.0, 1.0)
        joint_rows.append(coefficients)
        constraints.append(
            GlobalLatticeConstraint(
                constraint_id="registered:source-pitch",
                kind=GlobalLatticeConstraintKind.SOURCE_PITCH,
                coefficients=coefficients,
                observation_ids=evidence.pitch_observation_ids,
                role_index=None,
                value_interval_px=None,
            )
        )
    joint_rank = _constraint_rank(joint_rows)
    closed = joint_rank == 3
    basis = (
        GlobalLatticeAuthorityBasis.DIRECT_ROLE_SYSTEM
        if direct_rank == 3
        else GlobalLatticeAuthorityBasis.COMPLEMENTARY_DIRECT_EVIDENCE
        if closed
        else None
    )
    return GlobalLatticeAuthority(
        state=(EvidenceState.SUPPORTED if closed else EvidenceState.UNAVAILABLE),
        direct_role_constraint_rank=direct_rank,
        joint_constraint_rank=joint_rank,
        constraints=tuple(constraints),
        role_observation_ids=tuple(role_ids),
        registered_evidence=evidence,
        basis=basis,
        reason=(
            None
            if closed
            else "direct evidence does not jointly close phase, W, and pitch"
        ),
    )


__all__ = [
    "assess_global_lattice_authority",
    "direct_role_constraint_rank",
    "global_lattice_authority_matches_fit",
]
