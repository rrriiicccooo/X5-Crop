"""Correlate native views by exact raw identity, without merging geometry."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace

from ...domain import ObservationId
from .observation_types import BoundaryEdgeObservation
from .physical_identity import physical_fact_id
from .sequence_polarity_model import SequenceRawIdentityGroup


def sequence_raw_identity_work_bound(observations: tuple[BoundaryEdgeObservation, ...]) -> int:
    count = len(observations) + sum(len(edge.transition_ids) for edge in observations)
    return 128 + 32 * count * max(1, count.bit_length())


def sequence_raw_identity_temporary_bytes(observations: tuple[BoundaryEdgeObservation, ...]) -> int:
    return (4096 + 4096 * len(observations)
            + 128 * sum(len(edge.transition_ids) for edge in observations))


def raw_identity_roots(observations: tuple[BoundaryEdgeObservation, ...], *,
                       include_registered_groups: bool) -> tuple[int, ...]:
    """Compute source-local connectivity without allocating new observation IDs."""
    parents = list(range(len(observations)))
    sizes = [1] * len(observations)

    def find(index):
        while parents[index] != index:
            parents[index] = parents[parents[index]]
            index = parents[index]
        return index

    def union(left, right):
        left, right = find(left), find(right)
        if left == right:
            return
        if sizes[left] < sizes[right]:
            left, right = right, left
        parents[right] = left
        sizes[left] += sizes[right]

    owner: dict[ObservationId, int] = {}
    assigned: dict[ObservationId, int] = {}
    for index, edge in enumerate(observations):
        if include_registered_groups and edge.raw_evidence_group_id is not None:
            union(assigned.setdefault(edge.raw_evidence_group_id, index), index)
        if len(set(edge.transition_ids)) != len(edge.transition_ids):
            raise ValueError("native observation repeated an original peak")
        for identity in edge.transition_ids:
            previous = owner.setdefault(identity, index)
            union(previous, index)
    return tuple(find(index) for index in range(len(observations)))


def sequence_raw_identity_groups(
    observations: tuple[BoundaryEdgeObservation, ...],
) -> tuple[SequenceRawIdentityGroup, ...]:
    """Return every connected alias component of original peak identities.

    This establishes covariance only.  It does not prove that two lines are
    one physical boundary, intersect their geometry, or discard either view.
    Callers reserve the complete work and storage bounds before entry.
    """
    if (not isinstance(observations, tuple)
            or any(not isinstance(edge, BoundaryEdgeObservation) for edge in observations)
            or len({edge.observation_id for edge in observations}) != len(observations)):
        raise ValueError("native raw groups require unique typed observations")
    roots = raw_identity_roots(observations, include_registered_groups=False)
    components = {}
    for index, edge in enumerate(observations):
        components.setdefault(roots[index], []).append(edge)
    result = []
    for members in components.values():
        if len(members) == 1:
            continue
        identities = tuple(sorted({identity for edge in members for identity in edge.transition_ids}, key=str))
        group_id = ObservationId(physical_fact_id("sequence-raw-source-group", *map(str, identities)))
        result.append(SequenceRawIdentityGroup(group_id,
            tuple(sorted((edge.observation_id for edge in members), key=str)), identities))
    return tuple(sorted(result, key=lambda group: tuple(map(str, group.observation_ids))))


def apply_sequence_raw_identity_groups(
    observations: tuple[BoundaryEdgeObservation, ...],
    groups: tuple[SequenceRawIdentityGroup, ...],
) -> tuple[BoundaryEdgeObservation, ...]:
    by_observation = {}
    for group in groups:
        for identity in group.observation_ids:
            if identity in by_observation:
                raise ValueError("native raw source groups overlap")
            by_observation[identity] = group.group_id
    if not set(by_observation).issubset(edge.observation_id for edge in observations):
        raise ValueError("native raw source group borrowed an absent observation")
    return tuple(replace(edge, raw_evidence_group_id=by_observation.get(edge.observation_id))
                 for edge in observations)


def phase_raw_group_resolution_work_bound(observation_count: int) -> int:
    if type(observation_count) is not int or observation_count < 0:
        raise ValueError("native group resolution requires a bounded observation count")
    return 128 + 24 * observation_count * max(1, observation_count.bit_length())


def phase_raw_group_resolution_temporary_bytes(observation_count: int) -> int:
    phase_raw_group_resolution_work_bound(observation_count)
    return 512 + 768 * observation_count


def resolve_phase_raw_evidence_groups(
    observations: tuple[BoundaryEdgeObservation, ...],
    separator_support_ids: Mapping[ObservationId, ObservationId],
    *,
    separator_group_aliases: Mapping[ObservationId, ObservationId] | None = None,
    group_members: dict[ObservationId, tuple[ObservationId, ...]] | None = None,
) -> tuple[Mapping[ObservationId, ObservationId], int]:
    """Combine source covariance with this context's existing material groups.

    Only evidence-group identity changes.  Original separator role, material,
    geometry and conflict permissions remain owned by their assessments.
    No raw-ID scan or physical-line computation happens in a phase context.
    """
    if (not any(edge.raw_evidence_group_id is not None for edge in observations)
            and not any(alias != component for alias,component in (separator_group_aliases or {}).items())):
        return separator_support_ids, 0
    parents = {}
    sizes = {}
    canonical = {}
    material = set(separator_support_ids.values())

    def find(identity):
        if identity not in parents:
            parents[identity] = canonical[identity] = identity
            sizes[identity] = 1
        while parents[identity] != identity:
            parents[identity] = parents[parents[identity]]
            identity = parents[identity]
        return identity

    def identity_order(identity):
        # This picks a name for a complete correlation class, never an edge.
        return identity not in material, str(identity)

    def union(left, right):
        left, right = find(left), find(right)
        if left == right:
            return
        if sizes[left] < sizes[right]:
            left, right = right, left
        parents[right] = left
        sizes[left] += sizes[right]
        canonical[left] = min((canonical[left], canonical[right]), key=identity_order)

    for edge in observations:
        base = edge.raw_evidence_group_id or edge.observation_id
        find(base)
        support = separator_support_ids.get(edge.observation_id)
        if support is not None:
            union(base, support)
    groups = {edge.observation_id:canonical[find(edge.raw_evidence_group_id or edge.observation_id)]
              for edge in observations}
    if group_members is not None:
        members_by_group: dict[ObservationId, set[ObservationId]] = {}
        for edge in observations:
            group_id = groups[edge.observation_id]
            members_by_group.setdefault(group_id,set()).add(
                separator_support_ids.get(edge.observation_id,edge.observation_id))
        for alias_id,component_id in (separator_group_aliases or {}).items():
            if component_id not in parents:
                continue
            group_id = canonical[find(component_id)]
            members_by_group.setdefault(group_id,set()).add(alias_id)
        for group_id in sorted(members_by_group,key=str):
            group_members[group_id] = tuple(sorted(members_by_group[group_id],key=str))
    return groups, phase_raw_group_resolution_work_bound(len(observations)+len(separator_group_aliases or {}))
