"""Measure source-common W, then consume it without granting placement authority."""

from __future__ import annotations

from dataclasses import dataclass, replace
from enum import Enum

import numpy as np

from ...domain import (
    EvidenceState,
    FiniteInterval,
    ObservationId,
    PositiveInterval,
)
from .observation_types import BoundaryEdgeObservation
from .physical_identity import physical_fact_id
from .source_geometry import SourceScanGeometry
from .template_direct_role_authority import (
    DirectRoleAuthorityBasis,
    DirectRoleBindingAuthority,
)
from .template_model import (
    ContactRelation,
    FrameWidthInferenceAssessment,
    FrameWidthInferenceFailureKind,
    OverlapRelation,
    SeparatorRelation,
    SequenceBindingUse,
    SequenceFit,
    SourceFrameWidthAuthorityBasis,
    adjacency_prefix_intervals,
    adjacency_prefix_positions,
    realize_adjacency_relations,
    template_role_interval,
    template_role_position,
)
from .template_phase_model import (
    GlobalLatticeAuthorityBasis,
    GlobalLatticeConstraintKind,
    PhaseFailureKind,
    PhaseFitResult,
    PhaseFitStatus,
    SourceFrameWidthTopologyAssessment,
    SourceFrameWidthTopologyFact,
    SourceFrameWidthTopologyFailureKind,
)


def _topology_frame_ordinals(fit: SequenceFit) -> frozenset[int]:
    return frozenset(
        ordinal
        for relation in fit.adjacency_relations
        if isinstance(relation, (ContactRelation, OverlapRelation))
        for ordinal in (
            relation.relation_ordinal,
            relation.relation_ordinal + 1,
        )
    )


class SourceFrameWidthAuthorityFailureKind(str, Enum):
    """Why placement-bound source W cannot be established."""

    PLACEMENT_HYPOTHESIS_UNAVAILABLE = "placement_hypothesis_unavailable"
    DIRECT_ROLE_AUTHORITY_UNAVAILABLE = "direct_role_authority_unavailable"
    SOURCE_WIDTH_CLOSURE_UNAVAILABLE = "source_width_closure_unavailable"
    PHYSICAL_WIDTH_CONFLICT = "physical_width_conflict"


class SourceFrameWidthAuthorityPlacementScope(str, Enum):
    """Which retained placement hypothesis owns the correlated W state."""

    RESOLVED_PLACEMENT = "resolved_placement"
    RETAINED_AMBIGUOUS_PROPOSAL = "retained_ambiguous_proposal"
    RETAINED_UNRESOLVED_PROPOSAL = "retained_unresolved_proposal"


@dataclass(frozen=True)
class DirectFrameWidthObservation:
    """A complete native pair; no ordinal, fitted W or Contact role grant."""

    start_observation_id: ObservationId
    end_observation_id: ObservationId
    start_evidence_group_id: ObservationId
    end_evidence_group_id: ObservationId
    width_px: FiniteInterval

    def __post_init__(self) -> None:
        if (any(not isinstance(item, ObservationId) for item in (
                self.start_observation_id, self.end_observation_id,
                self.start_evidence_group_id, self.end_evidence_group_id))
                or self.start_observation_id == self.end_observation_id
                or self.start_evidence_group_id == self.end_evidence_group_id
                or self.width_px.minimum <= 0):
            raise ValueError("complete native width requires independent positive pair facts")

    @property
    def evidence_group_ids(self) -> frozenset[ObservationId]:
        return frozenset((self.start_evidence_group_id, self.end_evidence_group_id))


def independent_frame_width_pairs(pairs: tuple[DirectFrameWidthObservation, ...]) -> bool:
    return any(left.evidence_group_ids.isdisjoint(right.evidence_group_ids)
               and {left.start_observation_id, left.end_observation_id}.isdisjoint(
                   (right.start_observation_id, right.end_observation_id))
               for index, left in enumerate(pairs) for right in pairs[index + 1:])


def complete_frame_width_observations(
    phase: PhaseFitResult,
    sequence_edges: tuple[BoundaryEdgeObservation, ...],
    physical: FiniteInterval,
) -> tuple[tuple[tuple[int, DirectFrameWidthObservation], ...], bool]:
    return _complete_frame_width_observations(phase.best, phase.direct_role_binding_authority,
                                               sequence_edges, physical)


def _complete_frame_width_observations(fit, direct, sequence_edges, physical):
    """Keep all independently qualified complete pairs, including native Contact sides.

    Overlap Frames remain incomplete. A Contact-derived reverse role is a
    coordinate inside that interpretation, never an independent W measurement.
    """
    if fit is None or direct is None:
        return (), False
    by_id = {item.observation_id: item for item in sequence_edges}
    if len(by_id) != len(sequence_edges):
        raise ValueError("source W requires unique observation ledger identities")
    facts = {item.role_index: item for item in direct.facts}
    overlap_frames = frozenset(ordinal for relation in fit.adjacency_relations
        if isinstance(relation, OverlapRelation)
        for ordinal in (relation.relation_ordinal, relation.relation_ordinal + 1))
    spans = []
    incomplete = False
    for frame_index, (start, end) in enumerate(zip(fit.role_bindings[0::2], fit.role_bindings[1::2], strict=True)):
        start_fact, end_fact = facts.get(2 * frame_index), facts.get(2 * frame_index + 1)
        if (frame_index + 1 in overlap_frames or start is None or end is None
                or start_fact is None or end_fact is None
                or not start_fact.has_topology_independent_coordinate_authority
                or not end_fact.has_topology_independent_coordinate_authority
                or start.evidence_group_id == end.evidence_group_id):
            continue
        for binding, fact in ((start, start_fact), (end, end_fact)):
            if (binding.observation_id != fact.observation_id or binding.evidence_group_id != fact.evidence_group_id):
                raise ValueError("source W direct fact disagrees with its role binding")
            if binding.observation_id not in by_id:
                raise ValueError("source W binding leaves the observation ledger")
        start_edge, end_edge = by_id[start.observation_id], by_id[end.observation_id]
        left, right = (start_edge, end_edge) if fit.template.direction > 0 else (end_edge, start_edge)
        measured = FiniteInterval(right.effective_full_position_interval_px.minimum - left.effective_full_position_interval_px.maximum,
                                  right.effective_full_position_interval_px.maximum - left.effective_full_position_interval_px.minimum)
        minimum, maximum = ((measured.minimum, measured.maximum) if physical is None else
            (max(measured.minimum, physical.minimum), min(measured.maximum, physical.maximum)))
        if maximum < minimum or minimum <= 0:
            incomplete = True
            continue
        spans.append((frame_index + 1, DirectFrameWidthObservation(start.observation_id, end.observation_id,
            start.evidence_group_id, end.evidence_group_id, FiniteInterval(minimum, maximum))))
    return tuple(spans), incomplete


@dataclass(frozen=True)
class SourceFrameWidthAuthority:
    """One source W projected inside one retained placement hypothesis.

    The authority closes W only for the identified placement.  It never says
    that placement won the discrete competition and therefore cannot resolve
    an ambiguous phase or remove its runner.
    """

    authority_id: str
    state: EvidenceState
    placement_scope: SourceFrameWidthAuthorityPlacementScope | None
    placement_integer_slot_offset: int | None
    placement_phase_anchor_observation_ids: tuple[ObservationId | None, ...]
    supporting_role_observation_ids: tuple[ObservationId | None, ...]
    basis: SourceFrameWidthAuthorityBasis | None
    supporting_frame_ordinals: tuple[int, ...]
    supporting_constraint_ids: tuple[str, ...]
    width_px: FiniteInterval | None
    canonical_width_px: float | None
    observation_ids: tuple[ObservationId, ...]
    failure_kind: SourceFrameWidthAuthorityFailureKind | None
    reason: str | None

    def __post_init__(self) -> None:
        supported = self.state == EvidenceState.SUPPORTED
        failed = self.state in {
            EvidenceState.UNAVAILABLE,
            EvidenceState.CONTRADICTED,
        }
        if (
            not self.authority_id
            or not (supported or failed)
            or tuple(sorted(set(self.supporting_frame_ordinals)))
            != self.supporting_frame_ordinals
            or any(ordinal <= 0 for ordinal in self.supporting_frame_ordinals)
            or tuple(sorted(set(self.supporting_constraint_ids)))
            != self.supporting_constraint_ids
            or any(not identity for identity in self.supporting_constraint_ids)
            or len(set(self.observation_ids)) != len(self.observation_ids)
            or tuple(sorted(self.observation_ids, key=str))
            != self.observation_ids
            or any(
                identity is not None and not isinstance(identity, ObservationId)
                for identity in (
                    *self.placement_phase_anchor_observation_ids,
                    *self.supporting_role_observation_ids,
                )
            )
            or any(
                not isinstance(identity, ObservationId)
                for identity in self.observation_ids
            )
            or supported
            != (
                isinstance(
                    self.placement_scope,
                    SourceFrameWidthAuthorityPlacementScope,
                )
                and self.placement_integer_slot_offset is not None
                and bool(self.placement_phase_anchor_observation_ids)
                and any(self.placement_phase_anchor_observation_ids)
                and len(self.supporting_role_observation_ids)
                == len(self.placement_phase_anchor_observation_ids)
                and any(self.supporting_role_observation_ids)
                and {
                    identity
                    for identity in self.supporting_role_observation_ids
                    if identity is not None
                }
                == set(self.observation_ids)
                and isinstance(self.basis, SourceFrameWidthAuthorityBasis)
                and isinstance(self.width_px, FiniteInterval)
                and self.canonical_width_px is not None
                and self.width_px.contains(
                    float(self.canonical_width_px), epsilon=1.0e-9
                )
                and (
                    (
                        self.basis
                        == SourceFrameWidthAuthorityBasis
                        .INDEPENDENT_COMPLETE_FRAMES
                        and len(self.supporting_frame_ordinals) >= 2
                        and not self.supporting_constraint_ids
                        and len(self.observation_ids) >= 4
                    )
                    or (
                        self.basis == SourceFrameWidthAuthorityBasis.COMPLETE_SINGLE_FRAME
                        and self.supporting_frame_ordinals == (1,)
                        and not self.supporting_constraint_ids
                        and len(self.placement_phase_anchor_observation_ids) == 2
                        and all(self.supporting_role_observation_ids)
                        and len(self.observation_ids) == 2
                    )
                    or (
                        self.basis
                        == SourceFrameWidthAuthorityBasis
                        .DIRECT_LATTICE_CLOSURE
                        and not self.supporting_frame_ordinals
                        and len(self.supporting_constraint_ids) >= 3
                        and len(self.observation_ids) >= 3
                    )
                    or (
                        self.basis
                        == SourceFrameWidthAuthorityBasis
                        .RECONCILED_DIRECT_CONSTRAINTS
                        and len(self.supporting_frame_ordinals) >= 2
                        and len(self.supporting_constraint_ids) >= 3
                        and len(self.observation_ids) >= 4
                    )
                )
                and self.failure_kind is None
                and self.reason is None
            )
            or failed
            != (
                self.width_px is None
                and self.canonical_width_px is None
                and self.placement_scope is None
                and self.placement_integer_slot_offset is None
                and self.basis is None
                and not self.placement_phase_anchor_observation_ids
                and not self.supporting_role_observation_ids
                and not self.supporting_constraint_ids
                and not self.observation_ids
                and isinstance(
                    self.failure_kind,
                    SourceFrameWidthAuthorityFailureKind,
                )
                and bool(self.reason)
            )
        ):
            raise ValueError("source Frame-width authority is invalid")

    def matches_placement(self, fit: SequenceFit) -> bool:
        """Check immutable discrete identity and every W-owning role."""

        if self.state != EvidenceState.SUPPORTED:
            return False
        phase_anchor_ids = tuple(
            binding.observation_id
            if binding is not None
            and binding.use == SequenceBindingUse.PHASE_ANCHOR
            else None
            for binding in fit.role_bindings
        )
        if (
            self.placement_integer_slot_offset
            != fit.phase_lattice_fit.integer_slot_offset
            or phase_anchor_ids != self.placement_phase_anchor_observation_ids
        ):
            return False
        return all(
            expected is None
            or binding is not None
            and binding.observation_id == expected
            for expected, binding in zip(
                self.supporting_role_observation_ids,
                fit.role_bindings,
                strict=True,
            )
        )


def _failed_source_width_authority(
    phase: PhaseFitResult,
    state: EvidenceState,
    failure_kind: SourceFrameWidthAuthorityFailureKind,
    reason: str,
) -> SourceFrameWidthAuthority:
    fit = phase.best
    return SourceFrameWidthAuthority(
        authority_id=physical_fact_id(
            "source-frame-width-authority",
            phase.template.template_id,
            phase.status.value,
            failure_kind.value,
            () if fit is None else fit.binding_observation_ids,
        ),
        state=state,
        placement_scope=None,
        placement_integer_slot_offset=None,
        placement_phase_anchor_observation_ids=(),
        supporting_role_observation_ids=(),
        basis=None,
        supporting_frame_ordinals=(),
        supporting_constraint_ids=(),
        width_px=None,
        canonical_width_px=None,
        observation_ids=(),
        failure_kind=failure_kind,
        reason=reason,
    )


def _direct_lattice_width_projection(
    phase: PhaseFitResult,
) -> tuple[FiniteInterval, tuple[ObservationId, ...], tuple[str, ...]] | None:
    """Project every retained direct constraint onto one correlated W.

    A source can have small real Frame-width variation, so an overdetermined
    direct system is not required to have zero residual.  The direct-only
    least-squares solution closes the three global unknowns without consulting
    the calibrated prior; every retained coordinate interval and its observed
    residual then propagate through the same linear estimator.  With exactly
    three constraints this reduces to the former exact rank-three projection.
    """

    fit = phase.best
    lattice = phase.global_lattice_authority
    if (
        fit is None
        or lattice is None
        or lattice.state != EvidenceState.SUPPORTED
        or lattice.basis != GlobalLatticeAuthorityBasis.DIRECT_ROLE_SYSTEM
        or lattice.direct_role_constraint_rank != 3
        or any(
            isinstance(relation, (ContactRelation, OverlapRelation))
            for relation in fit.adjacency_relations
        )
    ):
        return None
    constraints = tuple(
        constraint
        for constraint in lattice.constraints
        if constraint.kind
        == GlobalLatticeConstraintKind.DIRECT_ROLE_COORDINATE
    )
    if len(constraints) < 3:
        raise ValueError("rank-three direct lattice lacks retained constraints")
    direct = phase.direct_role_binding_authority
    facts = {} if direct is None else {item.role_index: item for item in direct.facts}
    if any(
        (fact := facts.get(constraint.role_index)) is None
        or fact.state != EvidenceState.SUPPORTED
        or fact.observation_id not in constraint.observation_ids
        for constraint in constraints
    ):
        return None
    matrix = np.asarray(
        [constraint.coefficients for constraint in constraints],
        dtype=np.float64,
    )
    if int(np.linalg.matrix_rank(matrix)) != 3:
        raise ValueError("retained direct lattice no longer has rank three")
    centers: list[float] = []
    intervals: list[FiniteInterval] = []
    for constraint in constraints:
        interval = constraint.value_interval_px
        if interval is None:
            raise ValueError("direct lattice constraint lacks a coordinate interval")
        centers.append(interval.center)
        intervals.append(interval)
    center_values = np.asarray(centers, dtype=np.float64)
    direct_solution = np.linalg.lstsq(matrix, center_values, rcond=None)[0]
    estimator = np.linalg.pinv(matrix)[1]
    residuals = np.abs(matrix @ direct_solution - center_values)
    minimum = 0.0
    maximum = 0.0
    for coefficient, interval, residual in zip(
        estimator,
        intervals,
        residuals,
        strict=True,
    ):
        radius = 0.0 if residual <= 1.0e-7 else float(residual)
        values = (
            coefficient * (interval.minimum - radius),
            coefficient * (interval.maximum + radius),
        )
        minimum += min(values)
        maximum += max(values)
    observation_ids = tuple(
        sorted(
            {
                identity
                for constraint in constraints
                for identity in constraint.observation_ids
            },
            key=str,
        )
    )
    return (
        FiniteInterval(float(minimum), float(maximum)),
        observation_ids,
        tuple(sorted(constraint.constraint_id for constraint in constraints)),
    )


def calibrate_source_frame_width(
    source_geometry: SourceScanGeometry,
    phase: PhaseFitResult,
    sequence_edges: tuple[BoundaryEdgeObservation, ...],
) -> tuple[SourceScanGeometry, SourceFrameWidthAuthority]:
    """Measure W from reliable local pairs or the independent direct system.

    The retained role mapping identifies pairs, not an approved placement.
    Only each contributing pair's native-role facts and physical completeness
    qualify its width. Remote coverage, phase rank and placement failures do
    not erase that local measurement. Their original assessments remain and
    are checked when consuming W, inferring adjacency and deciding output.
    """

    fit = phase.best
    if fit is None:
        return source_geometry, _failed_source_width_authority(
            phase,
            EvidenceState.UNAVAILABLE,
            SourceFrameWidthAuthorityFailureKind
            .PLACEMENT_HYPOTHESIS_UNAVAILABLE,
            "source W requires a retained role mapping for complete Frame pairs",
        )
    placement_scope = (
        SourceFrameWidthAuthorityPlacementScope.RESOLVED_PLACEMENT
        if phase.status == PhaseFitStatus.RESOLVED
        else SourceFrameWidthAuthorityPlacementScope.RETAINED_AMBIGUOUS_PROPOSAL
        if phase.status == PhaseFitStatus.AMBIGUOUS
        else SourceFrameWidthAuthorityPlacementScope.RETAINED_UNRESOLVED_PROPOSAL
    )
    direct = phase.direct_role_binding_authority
    if direct is None:
        return source_geometry, _failed_source_width_authority(
            phase,
            EvidenceState.UNAVAILABLE,
            SourceFrameWidthAuthorityFailureKind.DIRECT_ROLE_AUTHORITY_UNAVAILABLE,
            "source W requires typed direct-role authority facts",
        )
    physical = source_geometry.width_state.extent_projection_px()
    measured_pairs, incomplete_pair_present = complete_frame_width_observations(phase, sequence_edges, physical)
    # With exactly one requested Frame, this complete native pair covers the
    # entire output universe. It measures only that placement's W; there is
    # no unobserved second Frame whose width must be inferred from a donor.
    # Keep the original per-edge authority and distinct native-group checks.
    complete_single_frame = (fit.template.count == 1 and len(measured_pairs) == 1
                             and measured_pairs[0][0] == 1)
    spans = tuple((ordinal, pair.width_px, (pair.start_observation_id, pair.end_observation_id))
                  for ordinal, pair in measured_pairs)
    complete_frame_projection = (
        FiniteInterval(
            min(item[1].minimum for item in spans),
            max(item[1].maximum for item in spans),
        )
        if (complete_single_frame
            or independent_frame_width_pairs(tuple(pair for _, pair in measured_pairs)))
        else None
    )
    complete_frame_identities = tuple(
        sorted(
            {
                identity
                for _ordinal, _interval, pair in spans
                for identity in pair
            },
            key=str,
        )
    )
    try:
        lattice_projection = (
            None if incomplete_pair_present else _direct_lattice_width_projection(phase)
        )
    except ValueError:
        return source_geometry, _failed_source_width_authority(
            phase,
            EvidenceState.CONTRADICTED,
            SourceFrameWidthAuthorityFailureKind.PHYSICAL_WIDTH_CONFLICT,
            "retained direct lattice W contradicts its fitted physical state",
        )
    if lattice_projection is not None and not physical.contains(
        lattice_projection[0].center, epsilon=1.0e-9
    ):
        return source_geometry, _failed_source_width_authority(
            phase,
            EvidenceState.CONTRADICTED,
            SourceFrameWidthAuthorityFailureKind.PHYSICAL_WIDTH_CONFLICT,
            "direct lattice W estimate leaves the physical source distribution",
        )
    if complete_frame_projection is not None and lattice_projection is not None:
        lattice_width, lattice_identities, constraint_ids = lattice_projection
        minimum = max(
            complete_frame_projection.minimum,
            lattice_width.minimum,
        )
        maximum = min(
            complete_frame_projection.maximum,
            lattice_width.maximum,
        )
        if maximum < minimum:
            return source_geometry, _failed_source_width_authority(
                phase,
                EvidenceState.CONTRADICTED,
                SourceFrameWidthAuthorityFailureKind.PHYSICAL_WIDTH_CONFLICT,
                "complete-Frame and direct-lattice W constraints do not intersect",
            )
        basis = (
            SourceFrameWidthAuthorityBasis.RECONCILED_DIRECT_CONSTRAINTS
        )
        supporting_frame_ordinals = tuple(item[0] for item in spans)
        observed = FiniteInterval(minimum, maximum)
        identities = tuple(
            sorted(
                {
                    *complete_frame_identities,
                    *lattice_identities,
                },
                key=str,
            )
        )
    elif complete_frame_projection is not None:
        basis = (SourceFrameWidthAuthorityBasis.COMPLETE_SINGLE_FRAME if complete_single_frame
                 else SourceFrameWidthAuthorityBasis.INDEPENDENT_COMPLETE_FRAMES)
        supporting_frame_ordinals = tuple(item[0] for item in spans)
        observed = complete_frame_projection
        identities = complete_frame_identities
        constraint_ids = ()
    elif lattice_projection is not None:
        basis = SourceFrameWidthAuthorityBasis.DIRECT_LATTICE_CLOSURE
        supporting_frame_ordinals = ()
        observed, identities, constraint_ids = lattice_projection
    else:
        return source_geometry, _failed_source_width_authority(
            phase,
            EvidenceState.UNAVAILABLE,
            SourceFrameWidthAuthorityFailureKind
            .SOURCE_WIDTH_CLOSURE_UNAVAILABLE,
            "source W requires the complete sole requested Frame, two independent complete Frames, "
            "or one retained rank-three direct lattice",
        )
    try:
        width_state = source_geometry.width_state.intersect_observed_extent(
            observed,
            observation_ids=identities,
        )
    except ValueError:
        return source_geometry, _failed_source_width_authority(
            phase,
            EvidenceState.CONTRADICTED,
            SourceFrameWidthAuthorityFailureKind.PHYSICAL_WIDTH_CONFLICT,
            "authorized Frame widths have no common physical source state",
        )
    calibrated = SourceScanGeometry.from_axis_states(
        source_geometry.frame_spec,
        width_state,
        source_geometry.height_state,
    )
    width_px = width_state.extent_projection_px()
    _scale, normalized, _factor = width_state.canonical_state()
    canonical_width_px = width_state.design_extent_mm * normalized
    phase_anchor_ids = tuple(
        binding.observation_id
        if binding is not None
        and binding.use == SequenceBindingUse.PHASE_ANCHOR
        else None
        for binding in fit.role_bindings
    )
    identity_set = set(identities)
    supporting_role_ids = tuple(
        binding.observation_id
        if binding is not None
        and binding.observation_id in identity_set
        else None
        for binding in fit.role_bindings
    )
    authority = SourceFrameWidthAuthority(
        authority_id=physical_fact_id(
            "source-frame-width-authority",
            phase.template.template_id,
            placement_scope.value,
            fit.phase_lattice_fit.integer_slot_offset,
            phase_anchor_ids,
            supporting_role_ids,
            basis.value,
            supporting_frame_ordinals,
            constraint_ids,
            width_px,
            identities,
        ),
        state=EvidenceState.SUPPORTED,
        placement_scope=placement_scope,
        placement_integer_slot_offset=(
            fit.phase_lattice_fit.integer_slot_offset
        ),
        placement_phase_anchor_observation_ids=phase_anchor_ids,
        supporting_role_observation_ids=supporting_role_ids,
        basis=basis,
        supporting_frame_ordinals=supporting_frame_ordinals,
        supporting_constraint_ids=constraint_ids,
        width_px=width_px,
        canonical_width_px=canonical_width_px,
        observation_ids=identities,
        failure_kind=None,
        reason=None,
    )
    return calibrated, authority


def _source_width_boundary(
    fit: SequenceFit,
    role_index: int,
    width_px: FiniteInterval,
    canonical_width_px: float,
) -> tuple[FiniteInterval, float, bool]:
    """Resolve one output role and identify correlated-W opposite inference."""

    binding = fit.role_bindings[role_index]
    if binding is not None:
        return (
            binding.full_position_interval_px,
            binding.canonical_position_px,
            False,
        )
    opposite_index = (
        role_index + 1 if role_index % 2 == 0 else role_index - 1
    )
    opposite = fit.role_bindings[opposite_index]
    if opposite is None:
        raise ValueError("full Grid roles are not independent source-W topology bounds")
    direction = fit.template.direction
    if role_index % 2 == 0:
        canonical = (
            opposite.canonical_position_px - direction * canonical_width_px
        )
        interval = (
            FiniteInterval(
                opposite.full_position_interval_px.minimum - width_px.maximum,
                opposite.full_position_interval_px.maximum - width_px.minimum,
            )
            if direction > 0
            else FiniteInterval(
                opposite.full_position_interval_px.minimum + width_px.minimum,
                opposite.full_position_interval_px.maximum + width_px.maximum,
            )
        )
    else:
        canonical = (
            opposite.canonical_position_px + direction * canonical_width_px
        )
        interval = (
            FiniteInterval(
                opposite.full_position_interval_px.minimum + width_px.minimum,
                opposite.full_position_interval_px.maximum + width_px.maximum,
            )
            if direction > 0
            else FiniteInterval(
                opposite.full_position_interval_px.minimum - width_px.maximum,
                opposite.full_position_interval_px.maximum - width_px.minimum,
            )
        )
    return interval, canonical, True


def _assess_source_frame_width_topology(
    fit: SequenceFit,
    authority: SourceFrameWidthAuthority,
) -> SourceFrameWidthTopologyAssessment:
    """Require every correlated-W opposite to preserve normal adjacency.

    This placement-bound check does not choose a favorable width. It evaluates
    the complete authorized W interval against the native adjacent boundaries;
    an interval spanning both normal and unproved-overlap states remains typed
    unresolved. For an ambiguous proposal it records the fact without changing
    the pre-existing ambiguity or selecting its runner.
    """

    if (
        authority.state != EvidenceState.SUPPORTED
        or authority.width_px is None
        or authority.canonical_width_px is None
    ):
        raise ValueError("source-W topology requires one supported authority")
    inference = fit.frame_width_inference
    inferred_role_indices = (
        frozenset(inference.inferred_role_indices)
        if inference is not None
        and inference.state == EvidenceState.SUPPORTED
        else frozenset()
    )
    if inference is not None and inference.state == EvidenceState.SUPPORTED:
        if inference.authority_id != authority.authority_id:
            raise ValueError("source-W topology uses another inference authority")
    # The measurement remains wider than the state consumed by this fit.
    # Topology must assess that same complete consumed state, not reintroduce
    # W states already excluded by the placement's independent constraints.
    width_px = fit.pitch_fit.frame_width_px
    canonical_width_px = fit.pitch_fit.canonical_frame_width_px
    facts: list[SourceFrameWidthTopologyFact] = []
    relations = {
        relation.relation_ordinal: relation
        for relation in fit.adjacency_relations
    }
    direction = fit.template.direction
    for relation_ordinal in range(1, fit.template.count):
        relation = relations.get(relation_ordinal)
        if relation is not None and (
            not isinstance(relation, SeparatorRelation)
            or relation.is_measured
        ):
            continue
        end_index = 2 * relation_ordinal - 1
        start_index = 2 * relation_ordinal
        authorized_indices = inferred_role_indices.intersection(
            {end_index, start_index}
        )
        if not authorized_indices:
            continue
        if any(
            fit.role_bindings[index] is None
            and fit.role_bindings[index ^ 1] is None
            for index in (end_index, start_index)
        ):
            # A complete unobserved Frame belongs to the correlated Grid.
            # Its model marginal and a W-inferred neighbour are not independent
            # bounds. Nominal adjacency coverage, counterevidence and the joint
            # placement envelope retain responsibility for that relation.
            continue
        end_interval, end_canonical, end_inferred = _source_width_boundary(
            fit,
            end_index,
            width_px,
            canonical_width_px,
        )
        start_interval, start_canonical, start_inferred = (
            _source_width_boundary(
                fit,
                start_index,
                width_px,
                canonical_width_px,
            )
        )
        inferred_indices = tuple(
            index
            for index, inferred in (
                (end_index, end_inferred),
                (start_index, start_inferred),
            )
            if inferred and index in authorized_indices
        )
        if inferred_indices != tuple(sorted(authorized_indices)):
            raise ValueError(
                "source-W inference ledger disagrees with its missing roles"
            )
        signed_gap = (
            FiniteInterval(
                start_interval.minimum - end_interval.maximum,
                start_interval.maximum - end_interval.minimum,
            )
            if direction > 0
            else FiniteInterval(
                end_interval.minimum - start_interval.maximum,
                end_interval.maximum - start_interval.minimum,
            )
        )
        canonical_signed_gap = direction * (
            start_canonical - end_canonical
        )
        state = (
            EvidenceState.SUPPORTED
            if signed_gap.minimum >= -1.0e-9
            else EvidenceState.CONTRADICTED
            if signed_gap.maximum < -1.0e-9
            else EvidenceState.UNAVAILABLE
        )
        facts.append(
            SourceFrameWidthTopologyFact(
                relation_ordinal=relation_ordinal,
                inferred_role_indices=inferred_indices,
                signed_gap_interval_px=signed_gap,
                canonical_signed_gap_px=canonical_signed_gap,
                state=state,
            )
        )
    state = (
        EvidenceState.CONTRADICTED
        if any(item.state == EvidenceState.CONTRADICTED for item in facts)
        else EvidenceState.UNAVAILABLE
        if any(item.state == EvidenceState.UNAVAILABLE for item in facts)
        else EvidenceState.SUPPORTED
    )
    blocked = tuple(
        item.relation_ordinal
        for item in facts
        if item.state != EvidenceState.SUPPORTED
    )
    return SourceFrameWidthTopologyAssessment(
        source_frame_width_authority_id=authority.authority_id,
        state=state,
        facts=tuple(facts),
        failure_kind=(
            SourceFrameWidthTopologyFailureKind
            .NORMAL_ADJACENCY_CONTRADICTED
            if state == EvidenceState.CONTRADICTED
            else SourceFrameWidthTopologyFailureKind
            .NORMAL_ADJACENCY_UNRESOLVED
            if state == EvidenceState.UNAVAILABLE
            else None
        ),
        reason=(
            None
            if state == EvidenceState.SUPPORTED
            else "source W and native boundaries do not preserve normal "
            "adjacency for every feasible state at relation ordinals: "
            + ", ".join(map(str, blocked))
        ),
    )


def apply_placement_source_frame_width(
    phase: PhaseFitResult,
    authority: SourceFrameWidthAuthority,
) -> PhaseFitResult:
    """Consume W and re-realize its derived Grid state, not native evidence."""

    if authority.state == EvidenceState.CONTRADICTED:
        if phase.status != PhaseFitStatus.RESOLVED:
            return phase
        return replace(
            phase,
            status=PhaseFitStatus.UNRESOLVED,
            ambiguity_reason=(
                authority.reason
                or "direct source W contradicts the retained placement"
            ),
            failure_kind=PhaseFailureKind.SOURCE_FRAME_WIDTH_CONFLICT,
            winner_basis=None,
        )
    if authority.state != EvidenceState.SUPPORTED:
        return phase
    fit = phase.best
    if fit is None:
        raise ValueError("supported source W requires its retained placement")
    if not authority.matches_placement(fit):
        raise ValueError("source W authority belongs to a different placement")
    assert authority.width_px is not None
    assert authority.canonical_width_px is not None
    old_width = fit.pitch_fit.frame_width_px
    minimum = max(old_width.minimum, authority.width_px.minimum)
    maximum = min(old_width.maximum, authority.width_px.maximum)
    pitch = fit.pitch_fit.pitch_interval_px
    if maximum < minimum or pitch.maximum < minimum:
        # A valid local measurement remains valid even when this placement
        # cannot consume it. Preserve its complete proposal and original
        # failure/runner; only a still-eligible placement needs a new failure.
        if phase.status != PhaseFitStatus.RESOLVED:
            return phase
        return replace(
            phase,
            status=PhaseFitStatus.UNRESOLVED,
            ambiguity_reason="retained placement cannot consume the measured source W state",
            failure_kind=PhaseFailureKind.SOURCE_FRAME_WIDTH_CONFLICT,
            winner_basis=None,
        )
    selected_width = FiniteInterval(minimum, maximum)
    # A measurement's center is not another exact constraint. Preserve the
    # existing jointly fitted representative while it belongs to the measured
    # interval; replacing W alone by a new center would break its correlation
    # with phase/pitch. Debug retains the separate measured representative.
    canonical = min(
        maximum, max(minimum, fit.pitch_fit.canonical_frame_width_px)
    )
    selected_pitch_fit = replace(
        fit.pitch_fit,
        frame_width_px=selected_width,
        canonical_frame_width_px=canonical,
        # The catalog separator interval compiles search; after independent
        # source W and pitch are consumed, their difference owns the ordinary
        # gap. Keeping the old gap would constrain the new W a second time by
        # a stale derived value. Measured signed gaps remain native below.
        gap_interval_px=FiniteInterval(
            max(0.0, pitch.minimum - selected_width.maximum),
            pitch.maximum - selected_width.minimum,
        ),
    )
    selected_relations = realize_adjacency_relations(
        fit.adjacency_relations,
        frame_width_interval_px=selected_width,
        pitch_interval_px=fit.pitch_fit.pitch_interval_px,
        frame_width_px=canonical,
        pitch_px=fit.pitch_fit.canonical_pitch_px,
    )
    if (
        selected_pitch_fit == fit.pitch_fit
        and selected_relations == fit.adjacency_relations
    ):
        return replace(
            phase,
            source_frame_width_topology_assessment=None,
        )
    prefixes = adjacency_prefix_positions(selected_relations, fit.template.count)
    prefix_intervals = adjacency_prefix_intervals(
        selected_relations, fit.template.count
    )
    positions: list[float] = []
    intervals: list[FiniteInterval] = []
    full_intervals: list[FiniteInterval] = []
    for role, binding in zip(fit.template.roles, fit.role_bindings, strict=True):
        position = template_role_position(
            role,
            phase=fit.phase_lattice_fit.canonical_absolute_phase_px,
            width=canonical,
            pitch=fit.pitch_fit.canonical_pitch_px,
            direction=fit.template.direction,
            prefixes=prefixes,
        )
        positions.append(position)
        if binding is None:
            interval = template_role_interval(
                role,
                phase=fit.phase_lattice_fit.absolute_phase_interval_px,
                width=selected_width,
                pitch=pitch,
                direction=fit.template.direction,
                prefixes=prefix_intervals,
            )
            intervals.append(interval)
            full_intervals.append(interval)
        else:
            # Residual belongs to this role, not every source boundary.
            # Reconstruct the same model/native hull as the primary producer;
            # an old representative is not an independent constraint on W.
            for target, native in (
                (intervals, binding.fit_position_interval_px),
                (full_intervals, binding.full_position_interval_px),
            ):
                target.append(
                    FiniteInterval(
                        min(position, native.minimum),
                        max(position, native.maximum),
                    )
                )
    selected = replace(
        fit,
        pitch_fit=selected_pitch_fit,
        adjacency_relations=selected_relations,
        model_role_positions_px=tuple(positions),
        model_role_intervals_px=tuple(intervals),
        model_full_role_intervals_px=tuple(full_intervals),
        residual_sum_px=sum(
            abs(binding.canonical_position_px - position)
            for binding, position in zip(fit.role_bindings, positions, strict=True)
            if binding is not None
            and binding.use == SequenceBindingUse.PHASE_ANCHOR
        ),
    )
    return replace(
        phase,
        best=selected,
        source_frame_width_topology_assessment=None,
    )


def assess_placement_source_frame_width_topology(
    phase: PhaseFitResult,
    authority: SourceFrameWidthAuthority,
) -> PhaseFitResult:
    """Assess only roles that correlated-W inference actually owns."""

    if authority.state != EvidenceState.SUPPORTED:
        return phase
    fit = phase.best
    if fit is None:
        raise ValueError("supported source W requires its retained placement")
    if not authority.matches_placement(fit):
        raise ValueError("source W authority belongs to a different placement")
    topology = _assess_source_frame_width_topology(fit, authority)
    if (
        topology.state != EvidenceState.SUPPORTED
        and phase.status == PhaseFitStatus.RESOLVED
    ):
        return replace(
            phase,
            status=PhaseFitStatus.UNRESOLVED,
            ambiguity_reason=topology.reason,
            failure_kind=PhaseFailureKind.ADJACENCY_TOPOLOGY_UNRESOLVED,
            winner_basis=None,
            source_frame_width_topology_assessment=topology,
        )
    return replace(
        phase,
        source_frame_width_topology_assessment=topology,
    )


def _supporting_frame_ordinals(
    fit: SequenceFit,
    authority_ids: tuple[ObservationId, ...],
) -> tuple[int, ...]:
    registered = set(authority_ids)
    topology_frames = _topology_frame_ordinals(fit)
    ordinals: list[int] = []
    pairs = zip(
        fit.role_bindings[0::2],
        fit.role_bindings[1::2],
        strict=True,
    )
    for frame_ordinal, (start, end) in enumerate(pairs, start=1):
        if (
            frame_ordinal in topology_frames
            or start is None
            or end is None
            or start.evidence_group_id == end.evidence_group_id
            or start.observation_id not in registered
            or end.observation_id not in registered
        ):
            continue
        ordinals.append(frame_ordinal)
    return tuple(ordinals)


def _predicted_role_interval_from_opposite(
    fit: SequenceFit,
    role_index: int,
) -> FiniteInterval | None:
    opposite_index = role_index + 1 if role_index % 2 == 0 else role_index - 1
    opposite = fit.role_bindings[opposite_index]
    if opposite is None:
        return None
    width = fit.pitch_fit.frame_width_px
    interval = opposite.full_position_interval_px
    if role_index % 2 == 0:
        if fit.template.direction > 0:
            return FiniteInterval(
                interval.minimum - width.maximum,
                interval.maximum - width.minimum,
            )
        return FiniteInterval(
            interval.minimum + width.minimum,
            interval.maximum + width.maximum,
        )
    if fit.template.direction > 0:
        return FiniteInterval(
            interval.minimum + width.minimum,
            interval.maximum + width.maximum,
        )
    return FiniteInterval(
        interval.minimum - width.maximum,
        interval.maximum - width.minimum,
    )


def _overlaps(left: FiniteInterval, right: FiniteInterval) -> bool:
    return not (
        left.maximum < right.minimum or right.maximum < left.minimum
    )


def _yield_local_roles_to_correlated_width(
    fit: SequenceFit,
    direct_role_authority: DirectRoleBindingAuthority | None,
    sequence_edges: tuple[BoundaryEdgeObservation, ...],
    source_frame_width_authority: SourceFrameWidthAuthority | None,
) -> tuple[
    SequenceFit,
    tuple[int, ...],
    tuple[ObservationId, ...],
    tuple[int, ...],
]:
    """Remove only local weak coordinates that an independent W supersedes."""

    if (
        direct_role_authority is None
        or direct_role_authority.state == EvidenceState.CONTRADICTED
        or not direct_role_authority.unsupported_role_indices
        or not sequence_edges
        or source_frame_width_authority is None
        or source_frame_width_authority.state != EvidenceState.SUPPORTED
    ):
        return fit, (), (), ()
    facts = {
        item.role_index: item for item in direct_role_authority.facts
    }
    width_ids = set(source_frame_width_authority.observation_ids)
    # The authority already records the physical complete-width admission.
    # Recheck native roles here, without clipping each Frame to a narrower
    # reconciled lattice W (real Frames may have slightly different widths).
    native_pairs, _ = _complete_frame_width_observations(fit, direct_role_authority, sequence_edges, None)
    strong = tuple((ordinal, pair) for ordinal, pair in native_pairs
        if pair.start_observation_id in width_ids and pair.end_observation_id in width_ids)
    strong_frames = tuple(ordinal for ordinal, _ in strong)
    independent_complete_frames = (
        source_frame_width_authority.basis
        in {
            SourceFrameWidthAuthorityBasis.INDEPENDENT_COMPLETE_FRAMES,
            SourceFrameWidthAuthorityBasis.RECONCILED_DIRECT_CONSTRAINTS,
        }
        and independent_frame_width_pairs(tuple(pair for _, pair in strong))
        and len(width_ids) >= 4
        and set(source_frame_width_authority.supporting_frame_ordinals)
        .issubset(strong_frames)
    )
    direct_lattice = (
        source_frame_width_authority.basis
        == SourceFrameWidthAuthorityBasis.DIRECT_LATTICE_CLOSURE
        and len(source_frame_width_authority.supporting_constraint_ids) >= 3
        and len(width_ids) >= 3
    )
    if not (independent_complete_frames or direct_lattice):
        return fit, (), (), ()

    validation_only_indices: list[int] = []
    validation_ids: list[ObservationId] = []
    relation_owned_roles = {
        index
        for relation in fit.adjacency_relations
        if not isinstance(relation, SeparatorRelation) or relation.is_measured
        for index in (2 * relation.relation_ordinal - 1, 2 * relation.relation_ordinal)
    }
    for role_index in direct_role_authority.unsupported_role_indices:
        fact = facts[role_index]
        binding = fit.role_bindings[role_index]
        opposite_index = (
            role_index + 1 if role_index % 2 == 0 else role_index - 1
        )
        opposite_fact = facts.get(opposite_index)
        if (
            role_index in relation_owned_roles
            or binding is None
            or binding.use != SequenceBindingUse.LOCAL_REFINEMENT
            or binding.observation_id in width_ids
            or fact.state != EvidenceState.UNAVAILABLE
            or fact.independent_support_region_count != 2
            or opposite_fact is None
            or not opposite_fact.has_unconditional_coordinate_authority
        ):
            continue
        predicted = _predicted_role_interval_from_opposite(fit, role_index)
        if predicted is None:
            continue
        role = fit.template.roles[role_index].role
        compatible = tuple(
            item.observation_id
            for item in sequence_edges
            if role in item.qualified_anchor_roles
            and _overlaps(item.effective_full_position_interval_px, predicted)
        )
        if compatible != (binding.observation_id,):
            continue
        validation_only_indices.append(role_index)
        validation_ids.append(binding.observation_id)
    if not validation_only_indices:
        return fit, (), (), ()
    bindings = list(fit.role_bindings)
    intervals = list(fit.model_role_intervals_px)
    full_intervals = list(fit.model_full_role_intervals_px)
    prefixes = adjacency_prefix_intervals(fit.adjacency_relations, fit.template.count)
    for role_index in validation_only_indices:
        bindings[role_index] = None
        # The released weak coordinate must also leave the joint constraints.
        # Restore only its Grid marginal; other roles may already carry valid
        # joint projections and must not be independently reconstructed here.
        interval = template_role_interval(
            fit.template.roles[role_index],
            phase=fit.phase_lattice_fit.absolute_phase_interval_px,
            width=fit.pitch_fit.frame_width_px,
            pitch=fit.pitch_fit.pitch_interval_px,
            direction=fit.template.direction,
            prefixes=prefixes,
        )
        intervals[role_index] = interval
        full_intervals[role_index] = interval
    return (
        replace(
            fit,
            role_bindings=tuple(bindings),
            model_role_intervals_px=tuple(intervals),
            model_full_role_intervals_px=tuple(full_intervals),
            contradicted_observation_count=(
                fit.contradicted_observation_count
                + len(validation_only_indices)
            ),
        ),
        tuple(validation_only_indices),
        tuple(validation_ids),
        source_frame_width_authority.supporting_frame_ordinals,
    )


def apply_correlated_frame_width_inference(
    fit: SequenceFit,
    *,
    source_frame_width_authority: SourceFrameWidthAuthority | None,
    direct_role_authority: DirectRoleBindingAuthority | None = None,
    sequence_edges: tuple[BoundaryEdgeObservation, ...] = (),
    projected_counterevidence_role_indices: tuple[int, ...] = (),
) -> SequenceFit:
    """Infer opposite roles from one shared W without promoting weak lines.

    A non-authoritative ``LOCAL_REFINEMENT`` may become validation-only when a
    canonical source W excludes that weak line and its opposite edge predicts
    one unique compatible coordinate.  The weak observation remains typed
    validation provenance, while the opposite edge plus the full correlated W
    interval owns output geometry.  Phase anchors never yield this way.
    """

    if fit.frame_width_inference is not None:
        raise ValueError("Frame width inference was already assessed")
    if (
        tuple(sorted(set(projected_counterevidence_role_indices)))
        != projected_counterevidence_role_indices
        or any(index < 0 for index in projected_counterevidence_role_indices)
    ):
        raise ValueError("projected W counterevidence roles are invalid")
    if (
        source_frame_width_authority is not None
        and source_frame_width_authority.state == EvidenceState.SUPPORTED
        and not source_frame_width_authority.matches_placement(fit)
    ):
        raise ValueError("source W inference belongs to another placement")
    (
        fit,
        validation_only_indices,
        validation_ids,
        independently_supported_ordinals,
    ) = _yield_local_roles_to_correlated_width(
        fit,
        direct_role_authority,
        sequence_edges,
        source_frame_width_authority,
    )
    missing = fit.opposite_inference_role_indices
    if not missing:
        return fit
    if (
        source_frame_width_authority is not None
        and source_frame_width_authority.state == EvidenceState.SUPPORTED
        and source_frame_width_authority.width_px is not None
        and (
            fit.pitch_fit.frame_width_px.maximum
            < source_frame_width_authority.width_px.minimum
            or fit.pitch_fit.frame_width_px.minimum
            > source_frame_width_authority.width_px.maximum
        )
    ):
        return replace(
            fit,
            frame_width_inference=FrameWidthInferenceAssessment(
                state=EvidenceState.UNAVAILABLE,
                inferred_role_indices=missing,
                supporting_frame_ordinals=(),
                width_px=None,
                canonical_width_px=None,
                observation_ids=(),
                authority_id=None,
                authority_basis=None,
                failure_kind=(
                    FrameWidthInferenceFailureKind.SOURCE_WIDTH_PLACEMENT_CONFLICT
                ),
            ),
        )
    if (
        projected_counterevidence_role_indices
        and source_frame_width_authority is not None
        and source_frame_width_authority.state == EvidenceState.SUPPORTED
        and source_frame_width_authority.basis
        == SourceFrameWidthAuthorityBasis.DIRECT_LATTICE_CLOSURE
    ):
        return replace(
            fit,
            frame_width_inference=FrameWidthInferenceAssessment(
                state=EvidenceState.UNAVAILABLE,
                inferred_role_indices=missing,
                supporting_frame_ordinals=(),
                width_px=None,
                canonical_width_px=None,
                observation_ids=(),
                authority_id=None,
                authority_basis=None,
                failure_kind=(
                    FrameWidthInferenceFailureKind
                    .DIRECT_LATTICE_COUNTEREVIDENCE
                ),
            ),
        )
    supported_authority = (
        source_frame_width_authority is not None
        and source_frame_width_authority.state == EvidenceState.SUPPORTED
    )
    if supported_authority:
        assert source_frame_width_authority is not None
        frame_width_observation_ids = (
            source_frame_width_authority.observation_ids
        )
        supporting_ordinals = (
            independently_supported_ordinals
            or source_frame_width_authority.supporting_frame_ordinals
            or _supporting_frame_ordinals(
                fit,
                frame_width_observation_ids,
            )
        )
    else:
        frame_width_observation_ids = ()
        supporting_ordinals = ()
    if (
        not supported_authority
        or source_frame_width_authority is None
        or (
            source_frame_width_authority.basis
            in {
                SourceFrameWidthAuthorityBasis.INDEPENDENT_COMPLETE_FRAMES,
                SourceFrameWidthAuthorityBasis.RECONCILED_DIRECT_CONSTRAINTS,
            }
            and len(supporting_ordinals) < 2
        )
    ):
        return replace(
            fit,
            frame_width_inference=FrameWidthInferenceAssessment(
                state=EvidenceState.UNAVAILABLE,
                inferred_role_indices=missing,
                supporting_frame_ordinals=(),
                width_px=None,
                canonical_width_px=None,
                observation_ids=(),
                authority_id=None,
                authority_basis=None,
                failure_kind=(
                    FrameWidthInferenceFailureKind.COMMON_WIDTH_AUTHORITY_UNAVAILABLE
                ),
            ),
        )
    assert source_frame_width_authority.width_px is not None
    assert source_frame_width_authority.canonical_width_px is not None
    selected_width = fit.pitch_fit.frame_width_px
    selected_canonical_width = fit.pitch_fit.canonical_frame_width_px
    if (
        selected_width.minimum
        < source_frame_width_authority.width_px.minimum - 1.0e-9
        or selected_width.maximum
        > source_frame_width_authority.width_px.maximum + 1.0e-9
        or not source_frame_width_authority.width_px.contains(
            selected_canonical_width, epsilon=1.0e-9
        )
    ):
        raise ValueError("retained fit escaped its source W authority")
    assessment = FrameWidthInferenceAssessment(
        state=EvidenceState.SUPPORTED,
        inferred_role_indices=missing,
        supporting_frame_ordinals=supporting_ordinals,
        width_px=PositiveInterval(
            selected_width.minimum,
            selected_width.maximum,
        ),
        canonical_width_px=selected_canonical_width,
        observation_ids=frame_width_observation_ids,
        authority_id=source_frame_width_authority.authority_id,
        authority_basis=source_frame_width_authority.basis,
        failure_kind=None,
        validation_only_role_indices=validation_only_indices,
        validation_observation_ids=validation_ids,
    )
    return replace(
        fit,
        frame_width_inference=assessment,
    )


__all__ = [
    "apply_correlated_frame_width_inference",
    "apply_placement_source_frame_width",
    "assess_placement_source_frame_width_topology",
    "calibrate_source_frame_width",
    "SourceFrameWidthAuthority",
    "SourceFrameWidthAuthorityFailureKind",
    "SourceFrameWidthAuthorityPlacementScope",
]
