"""Measure source-common W, then consume it without granting placement authority."""

from __future__ import annotations

from dataclasses import dataclass, replace
from enum import Enum
from functools import cached_property

import numpy as np

from ...domain import (
    EvidenceState,
    FiniteInterval,
    ObservationId,
    PositiveInterval,
)
from .observation_types import BoundaryEdgeObservation, SeparatorBandObservation
from .joint_axis_geometry import JointAxisGeometry
from .interval_math import intersect
from .model import BoundaryEvidenceState
from .physical_identity import physical_fact_id
from .source_geometry import SourceScanGeometry
from .template_direct_role_authority import (
    DirectRoleAuthorityBasis,
    DirectRoleAuthorityFact,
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
    SourceStockAdjacencySupport,
)
from .template_width_components import (
    NativeFrameWidthComponent,
    NativeFrameWidthPair,
    SourceWidthGapDependency,
    role_fact_retained_byte_bound,
    native_component_evidence_bounds,
    gap_dependency_evidence_bounds,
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
    CONNECTED_NATIVE_CHAIN_UNAVAILABLE = "connected_native_chain_unavailable"
    CONNECTED_NATIVE_CHAIN_WORK_BOUND_EXCEEDED = "connected_native_chain_work_bound_exceeded"
    NATIVE_COMPONENT_WORK_BOUND_EXCEEDED = "native_component_work_bound_exceeded"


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


@dataclass(frozen=True, slots=True)
class NativeCompartmentWidthEvidence:
    source_id: str
    lane_id: str
    separator_material_ids: tuple[ObservationId, ...]
    pairs: tuple[DirectFrameWidthObservation, ...]

    def __post_init__(self) -> None:
        if (not self.source_id or not self.lane_id or not self.separator_material_ids
                or len(set(self.separator_material_ids)) != len(self.separator_material_ids)
                or len(set(self.pairs)) != len(self.pairs)
                or not independent_frame_width_pairs(self.pairs)):
            raise ValueError('native source width requires independently measured physical photos')


def _partition_layout(ordinals, anchors, interior, transverse=False, registered=False, profile=False):
    a, b = ordinals
    if profile:
        roles = tuple(i for i, identity in enumerate(anchors) if identity is not None)
        return (a == 2 and b > a and len(anchors) == 2*(b+1)
                and roles in ((0, 2*a-1), (0, 2*b-1)) and anchors[0] != anchors[roles[1]])
    if registered:
        return a == 1 and b >= 3 and b*2 == len(anchors) and any(anchors)
    if not interior and not transverse:
        return 2 < a < b-1 and b*2 == len(anchors)
    roles = tuple(i for i, identity in enumerate(anchors) if identity is not None)
    allowed = ((0, len(anchors)-1),) if transverse else ((2*a-2, 2*b-2), (2*a-1, 2*b-1))
    return (1 < a and b == a+1 and 2*b < len(anchors) and len(anchors)%2 == 0
            and roles in allowed and anchors[roles[0]] != anchors[roles[1]])


def _connected_frame_width_chain_ordinals(direction, relations, measured_pairs, sequence_edges, separator_bands,
                                        *, check_raw=True):
    """Find measured two-aperture chains without treating shared groups as votes."""
    pairs = dict(measured_pairs)
    edges = {edge.observation_id: edge for edge in sequence_edges}
    bands = {band.observation_id: band for band in separator_bands}
    if len(pairs) != len(measured_pairs) or len(edges) != len(sequence_edges) or len(bands) != len(separator_bands):
        raise ValueError("connected native widths require unique parent ledgers")
    result = []
    for relation in relations:
        if not isinstance(relation, SeparatorRelation) or not relation.is_measured:
            continue
        ordinal = relation.relation_ordinal
        left, right = pairs.get(ordinal), pairs.get(ordinal + 1)
        band = bands.get(relation.separator_band_observation_id)
        if left is None or right is None or band is None:
            continue
        identities = (left.start_observation_id, left.end_observation_id,
                      right.start_observation_id, right.end_observation_id)
        if (len(set(identities)) != 4
                or left.end_evidence_group_id != right.start_evidence_group_id
                or len(left.evidence_group_ids | right.evidence_group_ids) != 3
                or relation.end_edge_observation_id != identities[1]
                or relation.next_start_edge_observation_id != identities[2]
                or band.evidence_state != BoundaryEvidenceState.SUPPORT):
            continue
        expected = ((band.left_edge_observation_id, band.right_edge_observation_id)
                    if direction > 0 else (band.right_edge_observation_id, band.left_edge_observation_id))
        if expected != identities[1:3]:
            continue
        gap = relation.signed_gap_interval_px
        if (gap is None or gap.minimum <= 0.0
                or max(gap.minimum, band.gap_interval_px.minimum)
                > min(gap.maximum, band.gap_interval_px.maximum)):
            continue
        if any(identity not in edges for identity in identities):
            raise ValueError("connected native width leaves its original edge ledger")
        if not check_raw:
            result.append(ordinal)
            continue
        raw_sets = tuple(set(edges[identity].transition_ids) for identity in identities)
        if (any(not raw for raw in raw_sets)
                or any(len(raw) != len(edges[identity].transition_ids)
                       for identity, raw in zip(identities, raw_sets, strict=True))
                or any(not a.isdisjoint(b) for index, a in enumerate(raw_sets)
                       for b in raw_sets[index + 1:])):
            continue
        result.append(ordinal)
    return tuple(result)


def connected_frame_width_chains(fit, measured_pairs, sequence_edges, separator_bands) -> tuple[int, ...]:
    """Return positive registered links between already-qualified native pairs."""
    return _connected_frame_width_chain_ordinals(fit.template.direction, fit.adjacency_relations,
                                                measured_pairs, sequence_edges, separator_bands)


@dataclass(frozen=True)
class _ConnectedFrameWidthMeasurement:
    pairs: tuple[tuple[int, DirectFrameWidthObservation], ...]
    adjacency_ordinals: tuple[int, ...]
    observed_width_px: FiniteInterval | None
    width_state: JointAxisGeometry | None


def connected_frame_width_evidence_bounds(input_width_state, role_facts, native_edges, separator_bands,
                                          adjacency_relations, count):
    """Preflight only frozen lengths before visiting raw IDs or projecting lines."""
    native_vertices = sum(0 if edge.sequence_connection_constraint is None else
                          len(edge.sequence_connection_constraint.physical_line_region.vertices)
                          for edge in native_edges)
    work = (4096 + 128 * (len(role_facts) + len(native_edges) + len(separator_bands))
            + 64 * len(adjacency_relations) + 32 * native_vertices
            + 32 * sum(len(edge.transition_ids) for edge in native_edges)
            + 256 * len(input_width_state.vertices))
    # Original edges/bands and their dense constraints remain owned by the
    # same prepared source. Charge the new references, retained fact/axis
    # snapshots and cached width result; no native payload is copied.
    retained = (16384 + 2048 * len(role_facts) + 1024 * len(native_edges)
                + 1024 * len(adjacency_relations) + 512 * len(separator_bands)
                + 1024 * len(input_width_state.vertices) + 2048 * count
                + 128 * len(input_width_state.observation_ids)
                + 128 * sum(len(fact.trace_coordinates_px)
                            + len(fact.blocking_material_conflict_ids)
                            + len(fact.supporting_outer_material_observation_ids)
                            + len(fact.width_excluded_material_conflict_ids) for fact in role_facts))
    return work, retained


@dataclass(frozen=True)
class ConnectedFrameWidthEvidence:
    """Frozen local inputs for one correlated, directly measured aperture chain.

    The shared separator remains one physical group. Complete native roles
    precede this proof; neither W, pitch nor a successful output grants them.
    The full hull protects observed aperture variation without independence or
    averaging assumptions. No phase, ordinal or additional native role follows.
    """

    count: int
    direction: int
    input_width_state: JointAxisGeometry
    role_facts: tuple[DirectRoleAuthorityFact, ...]
    native_edges: tuple[BoundaryEdgeObservation, ...]
    separator_bands: tuple[SeparatorBandObservation, ...]
    adjacency_relations: tuple[SeparatorRelation | ContactRelation | OverlapRelation, ...]

    def __post_init__(self) -> None:
        indices = tuple(fact.role_index for fact in self.role_facts)
        if (type(self.count) is not int or self.count < 2
                or type(self.direction) is not int or self.direction not in (-1, 1)
                or not isinstance(self.input_width_state, JointAxisGeometry)
                or indices != tuple(sorted(set(indices)))
                or any(index >= 2 * self.count for index in indices)
                or any(type(relation.relation_ordinal) is not int for relation in self.adjacency_relations)
                or tuple(relation.relation_ordinal for relation in self.adjacency_relations)
                != tuple(range(1, len(self.adjacency_relations) + 1))
                or len(self.adjacency_relations) >= self.count):
            raise ValueError("connected native width input scope is invalid")
        expected_edges = {fact.observation_id for fact in self.role_facts
                          if fact.has_topology_independent_coordinate_authority}
        expected_bands = {relation.separator_band_observation_id for relation in self.adjacency_relations
                          if isinstance(relation, SeparatorRelation) and relation.is_measured}
        if (len({edge.observation_id for edge in self.native_edges}) != len(self.native_edges)
                or {edge.observation_id for edge in self.native_edges} != expected_edges
                or len({band.observation_id for band in self.separator_bands}) != len(self.separator_bands)
                or {band.observation_id for band in self.separator_bands} != expected_bands):
            raise ValueError("connected native width lost its complete original parents")
        self.measurement

    @cached_property
    def measurement(self) -> _ConnectedFrameWidthMeasurement:
        facts = {fact.role_index: fact for fact in self.role_facts}
        edges = {edge.observation_id: edge for edge in self.native_edges}
        overlaps = {ordinal for relation in self.adjacency_relations if isinstance(relation, OverlapRelation)
                    for ordinal in (relation.relation_ordinal, relation.relation_ordinal + 1)}
        physical = self.input_width_state.extent_projection_px()
        pairs = []
        for index in range(self.count):
            start, end = facts.get(2 * index), facts.get(2 * index + 1)
            if (index + 1 in overlaps or start is None or end is None
                    or not start.has_topology_independent_coordinate_authority
                    or not end.has_topology_independent_coordinate_authority
                    or start.evidence_group_id == end.evidence_group_id):
                continue
            left, right = ((edges[start.observation_id], edges[end.observation_id]) if self.direction > 0
                           else (edges[end.observation_id], edges[start.observation_id]))
            low = max(physical.minimum, right.effective_full_position_interval_px.minimum
                      - left.effective_full_position_interval_px.maximum)
            high = min(physical.maximum, right.effective_full_position_interval_px.maximum
                       - left.effective_full_position_interval_px.minimum)
            if low <= 0.0 or high < low:
                raise ValueError("connected native width contradicts the original physical extent")
            pairs.append((index + 1, DirectFrameWidthObservation(start.observation_id, end.observation_id,
                start.evidence_group_id, end.evidence_group_id, FiniteInterval(low, high))))
        pairs = tuple(pairs)
        links = _connected_frame_width_chain_ordinals(self.direction, self.adjacency_relations, pairs,
                                                     self.native_edges, self.separator_bands)
        if not links:
            return _ConnectedFrameWidthMeasurement(pairs, (), None, None)
        observed = FiniteInterval(min(pair.width_px.minimum for _, pair in pairs),
                                  max(pair.width_px.maximum for _, pair in pairs))
        identities = tuple(sorted({identity for _, pair in pairs
                                   for identity in (pair.start_observation_id, pair.end_observation_id)}, key=str))
        width_state = self.input_width_state.intersect_observed_extent(observed, observation_ids=identities)
        return _ConnectedFrameWidthMeasurement(pairs, links, observed, width_state)

    @property
    def retained_byte_bound(self) -> int:
        return connected_frame_width_evidence_bounds(self.input_width_state, self.role_facts,
            self.native_edges, self.separator_bands, self.adjacency_relations, self.count)[1]

    @property
    def value_visit_bound(self) -> int:
        return connected_frame_width_evidence_bounds(self.input_width_state, self.role_facts,
            self.native_edges, self.separator_bands, self.adjacency_relations, self.count)[0]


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
    native_chain_adjacency_ordinals: tuple[int, ...] = ()
    connected_native_evidence: ConnectedFrameWidthEvidence | None = None
    native_complete_width_component: NativeFrameWidthComponent | None = None
    lattice_role_facts: tuple[DirectRoleAuthorityFact, ...] = ()
    lattice_gap_dependencies: tuple[SourceWidthGapDependency, ...] = ()
    partition_width: NativeCompartmentWidthEvidence | None = None

    def __post_init__(self) -> None:
        supported = self.state == EvidenceState.SUPPORTED
        failed = self.state in {
            EvidenceState.UNAVAILABLE,
            EvidenceState.CONTRADICTED,
        }
        connected = self.basis == SourceFrameWidthAuthorityBasis.CONNECTED_COMPLETE_FRAMES
        interior = self.basis == SourceFrameWidthAuthorityBasis.MEASURED_INTERIOR_PAIR
        transverse = self.basis == SourceFrameWidthAuthorityBasis.MEASURED_TRANSVERSE_PAIR
        registered = self.basis == SourceFrameWidthAuthorityBasis.MEASURED_REGISTERED_ENDS
        profile = self.basis == SourceFrameWidthAuthorityBasis.MEASURED_PROFILE_PAIR
        partitioned = (registered or interior or transverse or profile
                       or self.basis == SourceFrameWidthAuthorityBasis.MEASURED_PARTITION)
        if partitioned != (self.partition_width is not None):
            raise ValueError("measured source W lost the independent partition")
        if partitioned:
            if not isinstance(self.partition_width, NativeCompartmentWidthEvidence):
                raise ValueError("measured W requires typed independent observations")
            pairs = self.partition_width.pairs
            identities = tuple(sorted((x for p in pairs for x in
                (p.start_observation_id, p.end_observation_id)), key=str))
            if (not supported or len(pairs) != 2 or self.observation_ids != identities
                    or self.placement_scope != SourceFrameWidthAuthorityPlacementScope.RETAINED_UNRESOLVED_PROPOSAL
                    or set(self.partition_width.separator_material_ids) != set(identities)
                    or any(self.supporting_role_observation_ids) or self.supporting_constraint_ids
                    or len(self.supporting_frame_ordinals) != 2 or self.native_chain_adjacency_ordinals
                    or not _partition_layout(self.supporting_frame_ordinals, self.placement_phase_anchor_observation_ids,
                                             interior, transverse, registered, profile)
                    or self.width_px is None or self.canonical_width_px is None
                    or abs(self.width_px.minimum - min(p.width_px.minimum for p in pairs)) > 1e-9
                    or abs(self.width_px.maximum - max(p.width_px.maximum for p in pairs)) > 1e-9
                    or any(not p.width_px.contains(self.canonical_width_px) for p in pairs)):
                raise ValueError("partition W must retain both measured photo extents and their common representative")
        proof = self.connected_native_evidence
        component = self.native_complete_width_component
        if component is not None:
            if (not isinstance(component, NativeFrameWidthComponent)
                    or not supported
                    or self.basis not in {SourceFrameWidthAuthorityBasis.INDEPENDENT_COMPLETE_FRAMES,
                        SourceFrameWidthAuthorityBasis.COMPLETE_SINGLE_FRAME,
                        SourceFrameWidthAuthorityBasis.RECONCILED_DIRECT_CONSTRAINTS}
                    or self.supporting_frame_ordinals != tuple(pair.frame_ordinal for pair in component.pairs)
                    or not set(component.observation_ids).issubset(self.observation_ids)
                    or self.width_px is None
                    or self.width_px.minimum < component.projection_px.minimum - 1.0e-9
                    or self.width_px.maximum > component.projection_px.maximum + 1.0e-9):
                raise ValueError("source W lost its original complete native component")
        roles = tuple(fact.role_index for fact in self.lattice_role_facts)
        if (tuple(sorted(set(roles))) != roles
                or any(not isinstance(fact, DirectRoleAuthorityFact)
                       or fact.state != EvidenceState.SUPPORTED
                       or fact.observation_id not in self.observation_ids for fact in self.lattice_role_facts)
                or self.lattice_role_facts and (not supported or self.basis not in {
                    SourceFrameWidthAuthorityBasis.DIRECT_LATTICE_CLOSURE,
                    SourceFrameWidthAuthorityBasis.RECONCILED_DIRECT_CONSTRAINTS})
                or tuple(dependency.relation_ordinal for dependency in self.lattice_gap_dependencies)
                != tuple(sorted({dependency.relation_ordinal for dependency in self.lattice_gap_dependencies}))
                or any(not isinstance(dependency, SourceWidthGapDependency)
                       or dependency.dependent_role_indices != tuple(index for index in roles
                           if index // 2 >= dependency.relation_ordinal)
                       for dependency in self.lattice_gap_dependencies)):
            raise ValueError("source W lost its retained lattice dependency frontier")
        if (tuple(sorted(set(self.native_chain_adjacency_ordinals))) != self.native_chain_adjacency_ordinals
                or any(type(ordinal) is not int or ordinal <= 0 for ordinal in self.native_chain_adjacency_ordinals)):
            raise ValueError("native chain adjacency ledger is invalid")
        if proof is not None and not isinstance(proof, ConnectedFrameWidthEvidence):
            raise ValueError("source W native inputs must use their typed evidence")
        if (self.failure_kind == SourceFrameWidthAuthorityFailureKind.CONNECTED_NATIVE_CHAIN_UNAVAILABLE
                and proof is None):
            raise ValueError("failed native-chain attempt must retain its original inputs and cost")
        if connected:
            if not isinstance(proof, ConnectedFrameWidthEvidence) or not proof.measurement.adjacency_ordinals:
                raise ValueError("connected source W requires its original native inputs")
            measured = proof.measurement
            identities = tuple(sorted({identity for _, pair in measured.pairs
                for identity in (pair.start_observation_id, pair.end_observation_id)}, key=str))
            expected_roles = tuple(next((fact.observation_id for fact in proof.role_facts
                if fact.role_index == index and fact.observation_id in identities), None)
                for index in range(2 * proof.count))
            if (self.native_chain_adjacency_ordinals != measured.adjacency_ordinals
                    or self.supporting_frame_ordinals != tuple(ordinal for ordinal, _ in measured.pairs)
                    or self.observation_ids != identities or self.supporting_role_observation_ids != expected_roles
                    or len(self.placement_phase_anchor_observation_ids) != 2 * proof.count
                    or self.width_px != measured.width_state.extent_projection_px()
                    or self.canonical_width_px != measured.width_state.design_extent_mm
                    * measured.width_state.canonical_state()[1]):
                raise ValueError("connected source W does not replay its complete native chain")
        elif self.native_chain_adjacency_ordinals or proof is not None and (
                self.state != EvidenceState.UNAVAILABLE or self.basis is not None
                or self.failure_kind != SourceFrameWidthAuthorityFailureKind.CONNECTED_NATIVE_CHAIN_UNAVAILABLE
                or proof.measurement.adjacency_ordinals):
            raise ValueError("ordinary source W contains unrelated native chain evidence")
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
                and (partitioned or any(self.supporting_role_observation_ids) and {
                    identity
                    for identity in self.supporting_role_observation_ids
                    if identity is not None
                }
                == set(self.observation_ids))
                and isinstance(self.basis, SourceFrameWidthAuthorityBasis)
                and isinstance(self.width_px, FiniteInterval)
                and self.canonical_width_px is not None
                and self.width_px.contains(
                    float(self.canonical_width_px), epsilon=1.0e-9
                )
                and (
                    partitioned or (
                        self.basis
                        == SourceFrameWidthAuthorityBasis
                        .INDEPENDENT_COMPLETE_FRAMES
                        and len(self.supporting_frame_ordinals) >= 2
                        and not self.supporting_constraint_ids
                        and len(self.observation_ids) >= 4
                    )
                    or (
                        self.basis == SourceFrameWidthAuthorityBasis.CONNECTED_COMPLETE_FRAMES
                        and len(self.supporting_frame_ordinals) >= 2
                        and not self.supporting_constraint_ids
                        and len(self.observation_ids) >= 4
                        and bool(self.native_chain_adjacency_ordinals)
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
        if self.partition_width is not None and (fit.template.direction != 1
                or len(fit.role_bindings) != len(self.placement_phase_anchor_observation_ids)
                or any(isinstance(r, OverlapRelation) for r in fit.adjacency_relations)):
            return False
        if (self.native_complete_width_component is not None
                and not self.native_complete_width_component.matches_placement(fit)):
            return False
        relations = {relation.relation_ordinal: relation for relation in fit.adjacency_relations}
        if self.lattice_role_facts:
            expected = tuple(relation.relation_ordinal for relation in fit.adjacency_relations
                if isinstance(relation, SeparatorRelation) and relation.is_measured
                and any(fact.role_index // 2 >= relation.relation_ordinal for fact in self.lattice_role_facts))
            if expected != tuple(dependency.relation_ordinal for dependency in self.lattice_gap_dependencies):
                return False
        if any(not dependency.matches_relation(relations.get(dependency.relation_ordinal))
               for dependency in self.lattice_gap_dependencies):
            return False
        if self.connected_native_evidence is not None:
            proof = self.connected_native_evidence
            if fit.template.count != proof.count or fit.template.direction != proof.direction:
                return False
            if any(isinstance(relation, OverlapRelation) and (
                    relation.relation_ordinal in self.supporting_frame_ordinals
                    or relation.relation_ordinal + 1 in self.supporting_frame_ordinals)
                   for relation in fit.adjacency_relations):
                return False
            current = {relation.relation_ordinal: relation for relation in fit.adjacency_relations}
            original = {relation.relation_ordinal: relation for relation in proof.adjacency_relations}
            for ordinal in self.native_chain_adjacency_ordinals:
                relation = current.get(ordinal)
                parent = original[ordinal]
                if (not isinstance(relation, SeparatorRelation) or not relation.is_measured
                        or relation.observation_ids != parent.observation_ids
                        or relation.signed_gap_interval_px.minimum < parent.signed_gap_interval_px.minimum
                        or relation.signed_gap_interval_px.maximum > parent.signed_gap_interval_px.maximum):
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

    @property
    def measurement_parent_observation_ids(self) -> tuple[ObservationId, ...]:
        """Include measured-gap parents that are absent from coordinate rows."""

        return tuple(sorted({*self.observation_ids,
            *(identity for dependency in self.lattice_gap_dependencies for identity in dependency.observation_ids)}, key=str))

    @property
    def evidence_retained_byte_bound(self) -> int:
        return ((4096 if self.partition_width is not None else 0)
                + (0 if self.connected_native_evidence is None else self.connected_native_evidence.retained_byte_bound)
                + (0 if self.native_complete_width_component is None else self.native_complete_width_component.retained_byte_bound)
                + sum(role_fact_retained_byte_bound(fact) for fact in self.lattice_role_facts)
                + sum(dependency.retained_byte_bound for dependency in self.lattice_gap_dependencies))

    @property
    def evidence_value_visit_bound(self) -> int:
        return ((1024 if self.partition_width is not None else 0)
                + (0 if self.connected_native_evidence is None else self.connected_native_evidence.value_visit_bound)
                + (0 if self.native_complete_width_component is None else self.native_complete_width_component.value_visit_bound)
                + 64 * len(self.lattice_role_facts)
                + sum(dependency.value_visit_bound for dependency in self.lattice_gap_dependencies))


def _failed_source_width_authority(
    phase: PhaseFitResult,
    state: EvidenceState,
    failure_kind: SourceFrameWidthAuthorityFailureKind,
    reason: str,
    *, connected_native_evidence: ConnectedFrameWidthEvidence | None = None,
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
        connected_native_evidence=connected_native_evidence,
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
    from .template_lattice_authority import direct_lattice_estimator

    estimator, intervals = direct_lattice_estimator(constraints)
    minimum = 0.0
    maximum = 0.0
    for coefficient, (interval, radius) in zip(estimator[1], intervals, strict=True):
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


def _source_width_lattice_inputs(phase):
    """Keep the original gap parents of every consumed coordinate row."""

    fit = phase.best
    constraints = tuple(constraint for constraint in phase.global_lattice_authority.constraints
        if constraint.kind == GlobalLatticeConstraintKind.DIRECT_ROLE_COORDINATE)
    facts = {fact.role_index: fact for fact in phase.direct_role_binding_authority.facts}
    roles = tuple(facts[index] for index in sorted({constraint.role_index for constraint in constraints}))
    dependencies = tuple((relation.relation_ordinal,
        tuple(fact.role_index for fact in roles if fit.template.roles[fact.role_index].slot_index
              >= relation.relation_ordinal), relation.separator_band_observation_id,
        relation.end_edge_observation_id, relation.next_start_edge_observation_id, relation.signed_gap_interval_px)
        for relation in fit.adjacency_relations
        if isinstance(relation, SeparatorRelation) and relation.is_measured
        and any(fit.template.roles[fact.role_index].slot_index >= relation.relation_ordinal for fact in roles))
    return roles, dependencies


def calibrate_source_frame_width(
    source_geometry: SourceScanGeometry,
    phase: PhaseFitResult,
    sequence_edges: tuple[BoundaryEdgeObservation, ...],
    separator_bands: tuple[SeparatorBandObservation, ...] = (),
    *, maximum_temporary_bytes: int | None = None, maximum_work_units: int | None = None,
) -> tuple[SourceScanGeometry, SourceFrameWidthAuthority]:
    """Measure W from reliable local pairs or the independent direct system.

    The retained role mapping identifies pairs, not an approved placement.
    Only each contributing pair's native-role facts and physical completeness
    qualify its width. Remote coverage, phase rank and placement failures do
    not erase that local measurement. Their original assessments remain and
    are checked when consuming W, inferring adjacency and deciding output.
    """

    if any(value is not None and (type(value) is not int or value < 0)
           for value in (maximum_temporary_bytes, maximum_work_units)):
        raise ValueError("connected native width limits must be nonnegative integers")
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
    if lattice_projection is not None and (
        lattice_projection[0].maximum < physical.minimum
        or lattice_projection[0].minimum > physical.maximum
    ):
        return source_geometry, _failed_source_width_authority(
            phase,
            EvidenceState.CONTRADICTED,
            SourceFrameWidthAuthorityFailureKind.PHYSICAL_WIDTH_CONFLICT,
            "direct lattice W interval has no physical source state",
        )
    if lattice_projection is not None:
        assert phase.global_lattice_authority is not None
        direct_constraint_count = sum(
            constraint.kind == GlobalLatticeConstraintKind.DIRECT_ROLE_COORDINATE
            for constraint in phase.global_lattice_authority.constraints
        )
        # Three independent rows invert the original coordinate interval box;
        # its center is not an extra exact measurement. Overdetermined systems
        # also propagate fitted residuals, so retain their estimator guard.
        if direct_constraint_count > 3 and not physical.contains(
            lattice_projection[0].center, epsilon=1.0e-9
        ):
            return source_geometry, _failed_source_width_authority(
                phase,
                EvidenceState.CONTRADICTED,
                SourceFrameWidthAuthorityFailureKind.PHYSICAL_WIDTH_CONFLICT,
                "direct lattice W estimate leaves the physical source distribution",
            )
    native_component = None
    pair_facts = ()
    if complete_frame_projection is not None:
        facts = {fact.role_index: fact for fact in direct.facts}
        pair_facts = tuple((facts[2 * ordinal - 2], facts[2 * ordinal - 1]) for ordinal, _pair in measured_pairs)
    lattice_role_facts, dependency_inputs = ((), ()) if lattice_projection is None else _source_width_lattice_inputs(phase)
    native_work, native_bytes = ((0, 0) if complete_frame_projection is None else
        native_component_evidence_bounds(source_geometry.width_state, pair_facts))
    component_bytes = (native_bytes
        + sum(role_fact_retained_byte_bound(fact) for fact in lattice_role_facts)
        + sum(gap_dependency_evidence_bounds(len(inputs[1]))[1] for inputs in dependency_inputs))
    component_work = (native_work
        + 64 * len(lattice_role_facts)
        + sum(gap_dependency_evidence_bounds(len(inputs[1]))[0] for inputs in dependency_inputs))
    if (maximum_temporary_bytes is not None and component_bytes > maximum_temporary_bytes
            or maximum_work_units is not None and component_work > maximum_work_units):
        return source_geometry, _failed_source_width_authority(phase, EvidenceState.UNAVAILABLE,
            SourceFrameWidthAuthorityFailureKind.NATIVE_COMPONENT_WORK_BOUND_EXCEEDED,
            f"source W components require {component_work} value visits / {component_bytes} retained bytes; "
            f"available {maximum_work_units} / {maximum_temporary_bytes}")
    lattice_gap_dependencies = tuple(SourceWidthGapDependency(*inputs) for inputs in dependency_inputs)
    if complete_frame_projection is not None:
        edges = {edge.observation_id: edge for edge in sequence_edges}
        native_component = NativeFrameWidthComponent(fit.template.count, fit.template.direction,
            source_geometry.width_state, tuple(NativeFrameWidthPair(ordinal, *facts_pair,
                edges[pair.start_observation_id].effective_full_position_interval_px,
                edges[pair.end_observation_id].effective_full_position_interval_px)
                for (ordinal, pair), facts_pair in zip(measured_pairs, pair_facts, strict=True)))
        if native_component.projection_px != complete_frame_projection:
            raise ValueError("complete native width component changed its admitted measurements")
    connected_evidence = None
    native_chain_ordinals = ()
    if (complete_frame_projection is None and lattice_projection is None and not incomplete_pair_present
            and len(measured_pairs) >= 2 and _connected_frame_width_chain_ordinals(
                fit.template.direction, fit.adjacency_relations, measured_pairs, sequence_edges,
                separator_bands, check_raw=False)):
        edge_ids = {fact.observation_id for fact in direct.facts
                    if fact.has_topology_independent_coordinate_authority}
        band_ids = {relation.separator_band_observation_id for relation in fit.adjacency_relations
                    if isinstance(relation, SeparatorRelation) and relation.is_measured}
        if (edge_ids.issubset(edge.observation_id for edge in sequence_edges)
                and band_ids.issubset(band.observation_id for band in separator_bands)):
            native_edges = tuple(edge for edge in sequence_edges if edge.observation_id in edge_ids)
            native_bands = tuple(band for band in separator_bands if band.observation_id in band_ids)
            required_work, required_bytes = connected_frame_width_evidence_bounds(
                source_geometry.width_state, direct.facts, native_edges, native_bands,
                fit.adjacency_relations, fit.template.count)
            if (maximum_temporary_bytes is not None and required_bytes > maximum_temporary_bytes
                    or maximum_work_units is not None and required_work > maximum_work_units):
                return source_geometry, _failed_source_width_authority(phase, EvidenceState.UNAVAILABLE,
                    SourceFrameWidthAuthorityFailureKind.CONNECTED_NATIVE_CHAIN_WORK_BOUND_EXCEEDED,
                    f"native chain requires {required_work} value visits / {required_bytes} retained bytes; "
                    f"available {maximum_work_units} / {maximum_temporary_bytes}")
            connected_evidence = ConnectedFrameWidthEvidence(
                count=fit.template.count, direction=fit.template.direction,
                input_width_state=source_geometry.width_state, role_facts=direct.facts,
                native_edges=native_edges, separator_bands=native_bands,
                adjacency_relations=fit.adjacency_relations,
            )
            if connected_evidence.measurement.pairs != measured_pairs:
                raise ValueError("connected native widths changed their original role mapping")
            native_chain_ordinals = connected_evidence.measurement.adjacency_ordinals
            if not native_chain_ordinals:
                return source_geometry, _failed_source_width_authority(phase, EvidenceState.UNAVAILABLE,
                    SourceFrameWidthAuthorityFailureKind.CONNECTED_NATIVE_CHAIN_UNAVAILABLE,
                    "registered aperture chain lacks distinct complete native raw parents",
                    connected_native_evidence=connected_evidence)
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
    elif connected_evidence is not None:
        basis = SourceFrameWidthAuthorityBasis.CONNECTED_COMPLETE_FRAMES
        supporting_frame_ordinals = tuple(ordinal for ordinal, _ in measured_pairs)
        observed = connected_evidence.measurement.observed_width_px
        identities = complete_frame_identities
        constraint_ids = ()
    else:
        return source_geometry, _failed_source_width_authority(
            phase,
            EvidenceState.UNAVAILABLE,
            SourceFrameWidthAuthorityFailureKind
            .SOURCE_WIDTH_CLOSURE_UNAVAILABLE,
            "source W requires the complete sole requested Frame, two independent complete Frames, "
            "a measured complete native aperture chain, or one retained rank-three direct lattice",
        )
    try:
        width_state = connected_evidence.measurement.width_state if connected_evidence is not None else source_geometry.width_state.intersect_observed_extent(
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
        scale_authority=source_geometry.scale_authority,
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
    identity_inputs = (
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
            native_component,
            lattice_role_facts,
            lattice_gap_dependencies,
    )
    if connected_evidence is not None:
        # Dense constraint payloads remain referenced by the proof, never
        # expanded into a temporary repr just to identify one W measurement.
        identity_inputs += (connected_evidence.direction, native_chain_ordinals,
            connected_evidence.input_width_state,
            tuple((edge.observation_id, edge.effective_full_position_interval_px, edge.transition_ids)
                  for edge in connected_evidence.native_edges),
            tuple((fact.role_index, fact.observation_id, fact.evidence_group_id, fact.bases)
                  for fact in connected_evidence.role_facts),
            tuple((relation.relation_ordinal, relation.observation_ids, relation.signed_gap_interval_px)
                  for relation in connected_evidence.adjacency_relations
                  if isinstance(relation, SeparatorRelation) and relation.is_measured))
    authority = SourceFrameWidthAuthority(
        authority_id=physical_fact_id(*identity_inputs),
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
        native_chain_adjacency_ordinals=native_chain_ordinals,
        connected_native_evidence=connected_evidence,
        native_complete_width_component=native_component,
        lattice_role_facts=lattice_role_facts,
        lattice_gap_dependencies=lattice_gap_dependencies,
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


def _literal_stock_anchors(stock, fit, native_edges, direct_roles):
    """Require the original photographed side of the leader and a native anchor in every slot."""
    if (direct_roles is None or fit.template.count != len(stock.partition.compartments)
            or fit.template.direction != stock.direction):
        return {}
    facts = {f.role_index: f for f in direct_roles.facts}
    positions = {identity: (trace, point) for identity, trace, point in stock.raw_positions}
    edges = {edge.observation_id: edge for edge in native_edges}
    first = fit.role_bindings[0]
    if (stock.direction != 1 or first is None or first.use != SequenceBindingUse.PHASE_ANCHOR
            or first.observation_id != stock.coverage.first_photo_id or _topology_frame_ordinals(fit)):
        return {}
    parents, anchors = set(), {}
    signed = frozenset(stock.coverage.signed_full_edges)
    for i, part in enumerate(stock.partition.compartments):
        anchored = False
        at_trace = dict(part.original_trace_bounds)
        for index in (2*i, 2*i+1):
            binding = fit.role_bindings[index]
            if binding is None:
                continue
            fact = facts.get(index)
            edge = edges.get(binding.observation_id)
            if (fact is None or fact.state != EvidenceState.SUPPORTED or fact.observation_id != binding.observation_id
                    or edge is None or not edge.transition_ids or not parents.isdisjoint(edge.transition_ids)
                    or len(set(edge.transition_ids)) != len(edge.transition_ids)
                    or len(edge.transition_ids) != len(edge.trace_coordinates_px)
                    or binding.observation_id == stock.coverage.scanner_id
                    or not stock.coverage.intervals[i][0].contains(binding.canonical_position_px)):
                return {}
            line = binding.line_evidence
            native = edge.effective_full_position_interval_px
            extent = stock.coverage.intervals[i][0]
            if (line is None or line.observation_id != binding.observation_id
                    or line.physical_line_region is None or line.physical_line_region != edge.physical_line_region
                    or line.reference_trace_px != edge.reference_trace_px
                    or line.sequence_connection_constraint is not None
                    or line.physical_position_offset_px != FiniteInterval.exact(0.)
                    or not extent.contains(native.minimum) or not extent.contains(native.maximum)):
                return {}
            parents.update(edge.transition_ids)
            if binding.use == SequenceBindingUse.PHASE_ANCHOR:
                anchored = True
                full = (edge.observation_id in signed
                        and edge.polarity == (-1 if index % 2 else 1)
                        and edge.trace_coordinates_px == tuple(at_trace))
                anchors[index] = (binding.observation_id, full)
            for key, trace in zip(edge.transition_ids, edge.trace_coordinates_px, strict=True):
                point = positions.get(key)
                if (point is None or point[0] != trace or trace not in at_trace
                        or not at_trace[trace].contains(point[1].minimum)
                        or not at_trace[trace].contains(point[1].maximum)):
                    return {}
        if not anchored:
            return {}
    return anchors


def _literal_stock_support(ordinal, gap, stock, fit, anchors):
    # A missing seam face owns the exterior anchor of that same photo. A
    # present seam face must itself be signed on the entire source lattice.
    identities, observed = [], None
    for index in (2*ordinal-1, 2*ordinal):
        direct = fit.role_bindings[index] is not None
        anchor = anchors.get(index if direct else index ^ 1)
        if anchor is None or direct and (not anchor[1] or observed is not None):
            return None
        if direct:
            observed = index
        identities.append(anchor[0])
    return SourceStockAdjacencySupport(stock.source_id, stock.query_id, stock.divider_intervals[ordinal-1],
                                       tuple(identities), gap, observed)


def source_stock_adjacency_support(fit, ordinal, gap, stock, native_edges, direct_roles):
    if (fit.template.count != len(stock.partition.compartments) or fit.template.direction != stock.direction
            or direct_roles is None):
        return None
    facts = {fact.role_index: fact for fact in direct_roles.facts}
    positions = {identity: (trace, position) for identity, trace, position in stock.raw_positions}
    edges = {edge.observation_id: edge for edge in native_edges}
    compartments = stock.partition.compartments[::stock.direction]
    identities = []
    for outer, part in ((2 * ordinal - 2, compartments[ordinal - 1]), (2 * ordinal + 1, compartments[ordinal])):
        binding = fit.role_bindings[outer]
        fact = facts.get(outer)
        if (binding is None or binding.use != SequenceBindingUse.PHASE_ANCHOR or fact is None
                or fact.state != EvidenceState.SUPPORTED or fact.observation_id != binding.observation_id):
            return None
        original = edges.get(binding.observation_id)
        if original is None:
            return None
        at_trace = dict(part.original_trace_bounds)
        rays = tuple(positions.get(identity) for identity in original.transition_ids)
        if (not rays or any(ray is None for ray in rays)
                or tuple(ray[0] for ray in rays) != original.trace_coordinates_px
                or any(trace not in at_trace or not (at_trace[trace].contains(point.minimum)
                        and at_trace[trace].contains(point.maximum)) for trace, point in rays)):
            return None
        identities.append(binding.observation_id)
    from .native_optical_topology import OpticalStockPartition
    intervals = (stock.divider_intervals if isinstance(stock, OpticalStockPartition) else
                 tuple(item.plan.read_interval for item in stock.divider_attempts if item is not None))
    return SourceStockAdjacencySupport(stock.source_id, stock.query_id, intervals[::stock.direction][ordinal - 1],
                                       tuple(identities), gap)


def _assess_source_frame_width_topology(
    fit: SequenceFit,
    authority: SourceFrameWidthAuthority,
    *, native_stock_partition=None, original_edges=(), direct_roles=None,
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
    literal_anchors = None
    if native_stock_partition is not None:
        from .native_literal_stock import LiteralStockPartition
        if isinstance(native_stock_partition, LiteralStockPartition):
            literal_anchors = _literal_stock_anchors(native_stock_partition, fit, original_edges, direct_roles)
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
        stock_support = None
        if (native_stock_partition is not None
                and signed_gap.minimum < 0.0 <= canonical_signed_gap):
            if literal_anchors is not None:
                stock_support = _literal_stock_support(relation_ordinal, signed_gap,
                                                        native_stock_partition, fit, literal_anchors)
            elif len(inferred_indices) == 2:
                stock_support = source_stock_adjacency_support(fit, relation_ordinal, signed_gap,
                    native_stock_partition, original_edges, direct_roles)
        if stock_support is not None:
            signed_gap = FiniteInterval(0.0, signed_gap.maximum)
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
                stock_adjacency_support=stock_support,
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


def _unbound_grid_projection(grid, index, interval, position):
    # Independent extrema of phase and pitch can escape a wall imposed
    # on this very role in the joint Grid solve. A binding never uses
    # this path, so measured native line envelopes remain unmodified.
    advance = None if grid is None else grid.paired_advance
    center = 2*advance.slot if advance is not None else 0
    if advance is not None and center-1 <= index <= center+1:
        limit = advance.positions[index-center+1]
        if index >= center:
            shift = advance.shift
            interval = FiniteInterval(interval.minimum+shift.minimum, interval.maximum+shift.maximum)
    elif grid is None or not grid.optical_compartment_limits:
        return interval
    else:
        limit = grid.optical_compartment_limits[index//2]
    result = intersect(interval, limit, epsilon=1e-8)
    if result is None or not result.contains(position, epsilon=1e-8):
        raise ValueError("source W cannot move a Grid role across a measured optical wall")
    return result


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
    state = fit.calibrated_nominal_grid_fit_state
    paired = None if state is None else state.paired_advance
    if paired is not None and canonical != fit.pitch_fit.canonical_frame_width_px:
        return replace(phase, status=PhaseFitStatus.UNRESOLVED, winner_basis=None,
                       failure_kind=PhaseFailureKind.SOURCE_FRAME_WIDTH_CONFLICT,
                       ambiguity_reason="source W changed the jointly measured advance representative")
    for role, binding in zip(fit.template.roles, fit.role_bindings, strict=True):
        position = template_role_position(
            role,
            phase=fit.phase_lattice_fit.canonical_absolute_phase_px,
            width=canonical,
            pitch=fit.pitch_fit.canonical_pitch_px,
            direction=fit.template.direction,
            prefixes=prefixes,
        )
        if paired is not None and role.slot_index == paired.slot:
            position = fit.model_role_positions_px[len(positions)]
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
            interval = _unbound_grid_projection(fit.calibrated_nominal_grid_fit_state, len(intervals), interval, position)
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
    *, native_stock_partition=None, original_edges=(), observe_stock=None,
) -> PhaseFitResult:
    """Assess only roles that correlated-W inference actually owns."""

    if authority.state != EvidenceState.SUPPORTED:
        return phase
    fit = phase.best
    if fit is None:
        raise ValueError("supported source W requires its retained placement")
    if not authority.matches_placement(fit):
        raise ValueError("source W authority belongs to a different placement")
    topology = _assess_source_frame_width_topology(fit, authority,
        native_stock_partition=native_stock_partition if phase.status == PhaseFitStatus.RESOLVED else None,
        original_edges=original_edges,direct_roles=phase.direct_role_binding_authority)
    if (observe_stock is not None and native_stock_partition is None
            and phase.status == PhaseFitStatus.RESOLVED and topology.state == EvidenceState.UNAVAILABLE
            and all(fact.state == EvidenceState.SUPPORTED or (
                len(fact.inferred_role_indices) == 2 and fact.canonical_signed_gap_px >= 0
                and fact.signed_gap_interval_px.minimum < 0 <= fact.signed_gap_interval_px.maximum)
                for fact in topology.facts)):
        stock = observe_stock(phase)
        if stock is not None:
            topology = _assess_source_frame_width_topology(fit, authority,
                native_stock_partition=stock, original_edges=original_edges,
                direct_roles=phase.direct_role_binding_authority)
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
    width_parent_ids = set(source_frame_width_authority.measurement_parent_observation_ids)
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
        and all(facts[2 * ordinal - 2].has_width_independent_coordinate_authority
                and facts[2 * ordinal - 1].has_width_independent_coordinate_authority
                for ordinal, _pair in strong)
        and not (source_frame_width_authority.native_complete_width_component is not None
                 and not source_frame_width_authority.native_complete_width_component.is_width_independent)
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
            or binding.observation_id in width_parent_ids
            or any(fact.width_excluded_material_conflict_ids
                   for fact in source_frame_width_authority.lattice_role_facts)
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
