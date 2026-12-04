"""Preserve native W measurements separately from correlated lattice inputs."""

from __future__ import annotations

from dataclasses import dataclass
from functools import cached_property

from ...domain import FiniteInterval, ObservationId
from .joint_axis_geometry import JointAxisGeometry
from .template_direct_role_authority import DirectRoleAuthorityFact
from .template_model import SeparatorRelation, SequenceFit


@dataclass(frozen=True)
class NativeFrameWidthPair:
    """Original native coordinates and role admissions for one complete Frame."""

    frame_ordinal: int
    start_fact: DirectRoleAuthorityFact
    end_fact: DirectRoleAuthorityFact
    start_full_px: FiniteInterval
    end_full_px: FiniteInterval

    def __post_init__(self) -> None:
        if (type(self.frame_ordinal) is not int or self.frame_ordinal <= 0
                or not isinstance(self.start_fact, DirectRoleAuthorityFact)
                or not isinstance(self.end_fact, DirectRoleAuthorityFact)
                or self.start_fact.role_index != 2 * (self.frame_ordinal - 1)
                or self.end_fact.role_index != 2 * self.frame_ordinal - 1
                or not self.start_fact.has_topology_independent_coordinate_authority
                or not self.end_fact.has_topology_independent_coordinate_authority
                or self.start_fact.observation_id == self.end_fact.observation_id
                or self.start_fact.evidence_group_id == self.end_fact.evidence_group_id
                or not isinstance(self.start_full_px, FiniteInterval)
                or not isinstance(self.end_full_px, FiniteInterval)):
            raise ValueError("native width component requires original complete pair facts")

    @property
    def observation_ids(self) -> tuple[ObservationId, ObservationId]:
        return self.start_fact.observation_id, self.end_fact.observation_id

    @property
    def evidence_group_ids(self) -> frozenset[ObservationId]:
        return frozenset((self.start_fact.evidence_group_id, self.end_fact.evidence_group_id))

    def measured_width(self, direction: int) -> FiniteInterval:
        left, right = ((self.start_full_px, self.end_full_px) if direction > 0
                       else (self.end_full_px, self.start_full_px))
        return FiniteInterval(right.minimum - left.maximum, right.maximum - left.minimum)


@dataclass(frozen=True)
class NativeFrameWidthComponent:
    """All admitted complete pairs before any direct-lattice reconciliation.

    This is a component of one placement's W measurement, not another W
    authority, a favorable alternative to a conflict, or a phase/rank grant.
    """

    count: int
    direction: int
    input_width_state: JointAxisGeometry
    pairs: tuple[NativeFrameWidthPair, ...]

    def __post_init__(self) -> None:
        ordinals = tuple(pair.frame_ordinal for pair in self.pairs)
        if (type(self.count) is not int or self.count <= 0
                or type(self.direction) is not int or self.direction not in (-1, 1)
                or not isinstance(self.input_width_state, JointAxisGeometry)
                or self.input_width_state.axis_name != "width"
                or not self.pairs
                or tuple(sorted(set(ordinals))) != ordinals
                or ordinals[-1] > self.count
                or not (self.count == 1 and ordinals == (1,) or any(
                    left.evidence_group_ids.isdisjoint(right.evidence_group_ids)
                    and set(left.observation_ids).isdisjoint(right.observation_ids)
                    for index, left in enumerate(self.pairs)
                    for right in self.pairs[index + 1:]))):
            raise ValueError("native width component lost its complete independent pair ledger")
        self.projection_px

    @cached_property
    def projection_px(self) -> FiniteInterval:
        physical = self.input_width_state.extent_projection_px()
        intervals = []
        for pair in self.pairs:
            measured = pair.measured_width(self.direction)
            minimum, maximum = max(measured.minimum, physical.minimum), min(measured.maximum, physical.maximum)
            if maximum < minimum or minimum <= 0:
                raise ValueError("native width component has a physically incomplete pair")
            intervals.append(FiniteInterval(minimum, maximum))
        return FiniteInterval(min(item.minimum for item in intervals), max(item.maximum for item in intervals))

    @property
    def observation_ids(self) -> tuple[ObservationId, ...]:
        return tuple(sorted({identity for pair in self.pairs for identity in pair.observation_ids}, key=str))

    @cached_property
    def is_width_independent(self) -> bool:
        # A previous observation-conditioned source state is not an
        # independent physical prior, even when its final interval is wide.
        return (not self.input_width_state.observation_ids
                and self.input_width_state.observed_normalized_extent is None
                and all(fact.has_width_independent_coordinate_authority
                        for pair in self.pairs for fact in (pair.start_fact, pair.end_fact)))

    def matches_placement(self, fit: SequenceFit) -> bool:
        if fit.template.count != self.count or fit.template.direction != self.direction:
            return False
        return all((binding := fit.role_bindings[fact.role_index]) is not None
                   and binding.observation_id == fact.observation_id
                   and binding.evidence_group_id == fact.evidence_group_id
                   for pair in self.pairs for fact in (pair.start_fact, pair.end_fact))

    @property
    def retained_byte_bound(self) -> int:
        return native_component_evidence_bounds(self.input_width_state,
            tuple((pair.start_fact, pair.end_fact) for pair in self.pairs))[1]

    @property
    def value_visit_bound(self) -> int:
        return native_component_evidence_bounds(self.input_width_state,
            tuple((pair.start_fact, pair.end_fact) for pair in self.pairs))[0]


@dataclass(frozen=True)
class SourceWidthGapDependency:
    """One original measured gap subtracted from retained direct coordinates."""

    relation_ordinal: int
    dependent_role_indices: tuple[int, ...]
    separator_band_observation_id: ObservationId
    end_edge_observation_id: ObservationId
    next_start_edge_observation_id: ObservationId
    signed_gap_interval_px: FiniteInterval

    def __post_init__(self) -> None:
        if (type(self.relation_ordinal) is not int or self.relation_ordinal <= 0
                or not self.dependent_role_indices
                or tuple(sorted(set(self.dependent_role_indices))) != self.dependent_role_indices
                or any(type(index) is not int or index // 2 < self.relation_ordinal
                       for index in self.dependent_role_indices)
                or any(not isinstance(identity, ObservationId) for identity in self.observation_ids)
                or self.end_edge_observation_id == self.next_start_edge_observation_id
                or not isinstance(self.signed_gap_interval_px, FiniteInterval)
                or self.signed_gap_interval_px.minimum <= 0):
            raise ValueError("source W gap dependency is invalid")

    @property
    def observation_ids(self) -> tuple[ObservationId, ...]:
        return (self.separator_band_observation_id, self.end_edge_observation_id,
                self.next_start_edge_observation_id)

    def matches_relation(self, relation) -> bool:
        return (isinstance(relation, SeparatorRelation) and relation.is_measured
                and relation.relation_ordinal == self.relation_ordinal
                and relation.separator_band_observation_id == self.separator_band_observation_id
                and relation.end_edge_observation_id == self.end_edge_observation_id
                and relation.next_start_edge_observation_id == self.next_start_edge_observation_id
                and relation.signed_gap_interval_px == self.signed_gap_interval_px)

    @property
    def retained_byte_bound(self) -> int:
        return gap_dependency_evidence_bounds(len(self.dependent_role_indices))[1]

    @property
    def value_visit_bound(self) -> int:
        return gap_dependency_evidence_bounds(len(self.dependent_role_indices))[0]


def role_fact_retained_byte_bound(fact: DirectRoleAuthorityFact) -> int:
    return 1024 + 128 * (len(fact.trace_coordinates_px)
        + len(fact.blocking_material_conflict_ids)
        + len(fact.supporting_outer_material_observation_ids)
        + len(fact.width_excluded_material_conflict_ids))


def native_component_evidence_bounds(input_width_state, pair_facts):
    work = 256 + 128 * len(pair_facts) + 64 * len(input_width_state.vertices)
    retained = (2048 + 2048 * len(pair_facts) + 1024 * len(input_width_state.vertices)
        + 128 * len(input_width_state.observation_ids)
        + sum(role_fact_retained_byte_bound(fact) for pair in pair_facts for fact in pair))
    return work, retained


def gap_dependency_evidence_bounds(role_count):
    return 64 + 16 * role_count, 1024 + 128 * role_count
