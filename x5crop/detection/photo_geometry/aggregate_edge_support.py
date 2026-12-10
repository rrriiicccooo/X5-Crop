"""Resolve typed three-region aggregate edges into one edge ledger."""

from __future__ import annotations

from dataclasses import dataclass, replace
from hashlib import sha256

from ...domain import EvidenceState, FiniteInterval, ObservationId
from ...run_local_identity import run_local_id
from ..robust_statistics import REGISTERED_UINT8_QUANTIZATION_STEP
from .cross_height_transition_measurement import spatial_region_trace_ordinals
from .interval_math import intersect
from .aggregate_edge_work import AggregateEdgeWork, AggregateEdgeWorkFailure
from .broad_material_transition_measurement import broad_material_trace_support_qualified
from .robust_line_fit import (
    intersect_physical_line_regions, physical_line_region_intersection_work_bound,
)
from .measurement_model import (
    BroadMaterialTraceObservation,
    CrossHeightTransitionRegionObservation,
    MaterialBackgroundSide,
    PhotoBoundaryMeasurementSet,
    PhotoBoundaryTransition,
    SequenceTransitionObservation,
    transition_background_preference_side,
)
from .model import (
    BoundaryEvidenceState,
    BoundaryRole,
    MINIMUM_INDEPENDENT_SUPPORT_REGIONS,
    PHOTO_BOUNDARY_MEASUREMENT_SPEC,
    SPATIAL_SUPPORT_REGION_COUNT,
    independent_spatial_support_count,
)
from .observation_types import (
    BoundaryEdgeMeasurementBasis,
    BoundaryEdgeObservation,
    AggregateEdgeResolution,
    AggregateEdgeResolutionFailureKind,
    AggregateEdgeResolutionKind,
    NativeBroadEdgeSupport,
    OuterMaterialBoundaryObservation,
    SeparatorBandMeasurementBasis,
    SeparatorBandObservation,
)


def _query_ids(
    edge: BoundaryEdgeObservation,
    transitions: dict[str, SequenceTransitionObservation],
) -> frozenset[str]:
    return frozenset(
        transitions[str(identity)].query_id
        for identity in edge.transition_ids
    )


def _regional_tone_evidence(edge, transitions, queries, trace_regions):
    if (not trace_regions or len(edge.transition_ids) != SPATIAL_SUPPORT_REGION_COUNT
            or len(queries) != 1):
        return ()
    points = tuple(transitions[str(identity)] for identity in edge.transition_ids)
    if (not all(isinstance(point, CrossHeightTransitionRegionObservation) for point in points)
            or {point.spatial_region_index for point in points} != set(range(SPATIAL_SUPPORT_REGION_COUNT))
            or any(point.contributing_trace_coordinates_px != trace_regions[point.spatial_region_index]
                   for point in points)):
        return ()
    return tuple(
        (point.spatial_region_index, point.polarity, point.gradient_z, point.tone_z,
         point.left_tone_mean, point.right_tone_mean)
        for point in points
    )


def _regional_tone_role(evidence, polarity):
    """Find one shared tone across the complete registered height regions."""
    spec = PHOTO_BOUNDARY_MEASUREMENT_SPEC
    if not evidence or not polarity or any(
        direction != polarity or gradient < spec.gradient_z_minimum
        or tone < spec.tone_or_texture_z_minimum
        for _, direction, gradient, tone, _, _ in evidence
    ):
        return None
    left = tuple(row[4] for row in evidence)
    right = tuple(row[5] for row in evidence)
    left_min, left_max = min(left), max(left)
    right_min, right_max = min(right), max(right)
    quantum = REGISTERED_UINT8_QUANTIZATION_STEP
    separated = (left_max + quantum < right_min if polarity > 0
                 else right_max + quantum < left_min)
    if not separated:
        return None
    left_consistent = left_max - left_min <= quantum
    right_consistent = right_max - right_min <= quantum
    if left_consistent == right_consistent:
        return None
    return BoundaryRole.START if left_consistent else BoundaryRole.END


def _marginally_compatible(
    existing: BoundaryEdgeObservation,
    aggregate: BoundaryEdgeObservation,
    query_ids: dict[ObservationId, frozenset[str]],
    roles: dict[ObservationId, frozenset[BoundaryRole]],
) -> bool:
    if (
        existing.measurement_basis == aggregate.measurement_basis
        or existing.polarity != aggregate.polarity
        or existing.polarity == 0
        or roles[existing.observation_id].isdisjoint(roles[aggregate.observation_id])
        or query_ids[existing.observation_id].isdisjoint(query_ids[aggregate.observation_id])
        or intersect(
            existing.full_position_interval_px,
            aggregate.full_position_interval_px,
        )
        is None
    ):
        return False
    if (
        existing.full_direction_interval_degrees is None
        or aggregate.full_direction_interval_degrees is None
    ):
        return True
    return (
        intersect(
            existing.full_direction_interval_degrees,
            aggregate.full_direction_interval_degrees,
        )
        is not None
    )


def _native_broad_support(existing, aggregate, transitions, broad_by_trace, complete_peak_groups, shared,
                          spatial_supports, lattice):
    if (shared is None or existing.measurement_basis != BoundaryEdgeMeasurementBasis.DIRECT_TRACE
            or spatial_supports[existing.observation_id] < MINIMUM_INDEPENDENT_SUPPORT_REGIONS
            or existing.position_protection_interval_px is None
            or len(existing.qualified_anchor_roles) != 1
            or existing.qualified_anchor_roles != aggregate.qualified_anchor_roles
            or not broad_material_trace_support_qualified(lattice, aggregate.trace_coordinates_px)):
        return None
    support_ids = frozenset(aggregate.transition_ids)
    pairs = []
    spec = PHOTO_BOUNDARY_MEASUREMENT_SPEC
    for identity in existing.transition_ids:
        sharp = transitions[str(identity)]
        if (not isinstance(sharp, PhotoBoundaryTransition) or sharp.peak_source is None
                or (sharp.query_id, sharp.peak_source.group_id) not in complete_peak_groups
                or sharp.polarity != existing.polarity or sharp.gradient_z < spec.gradient_z_minimum
                or max(sharp.tone_z, sharp.texture_z) < spec.tone_or_texture_z_minimum):
            return None
        coordinate = float(sharp.peak_source.source_coordinate_px)
        matches = tuple(point for point in broad_by_trace.get((sharp.query_id, sharp.trace_coordinate_px), ())
                        if point.physical_position_interval_px.contains(coordinate))
        if len(matches) != 1:
            return None
        material = matches[0]
        outside = -1 if material.background_side == MaterialBackgroundSide.LEFT else 1
        if (material.transition_id not in support_ids or material.polarity != sharp.polarity
                or transition_background_preference_side(sharp) != outside):
            return None
        pairs.append((identity, material.transition_id))
    return NativeBroadEdgeSupport(
        aggregate.observation_id, tuple(pairs), shared,
        aggregate.full_position_interval_px, aggregate.full_direction_interval_degrees,
    )


def _native_broad_support_group(existing, candidates, transitions, broad_by_trace, complete_peak_groups,
                                joints, spatial_supports, lattice):
    # Allow ambiguity at one original trace. Every complete alternative must
    # establish the same sharp-peak correspondence on its own joint domain.
    first = candidates[0]
    common_raw = set(first.transition_ids)
    supports = []
    for aggregate in candidates:
        if aggregate.trace_coordinates_px != first.trace_coordinates_px:
            return ()
        common_raw.intersection_update(aggregate.transition_ids)
        if len(common_raw) < len(first.transition_ids) - 1:
            return ()
        support = _native_broad_support(
            existing, aggregate, transitions, broad_by_trace, complete_peak_groups,
            joints[aggregate.observation_id], spatial_supports, lattice,
        )
        if support is None or supports and support.paired_transition_ids != supports[0].paired_transition_ids:
            return ()
        supports.append(support)
    return tuple(sorted(supports, key=lambda support: str(support.support_observation_id)))


@dataclass(frozen=True)
class AggregateEdgeSupportResult:
    edges: tuple[BoundaryEdgeObservation, ...]
    resolutions: tuple[AggregateEdgeResolution, ...]
    work: AggregateEdgeWork

    def __post_init__(self):
        if (not isinstance(self.work, AggregateEdgeWork)
                or type(self.edges) is not tuple or type(self.resolutions) is not tuple
                or any(not isinstance(e, BoundaryEdgeObservation) for e in self.edges)
                or any(not isinstance(r, AggregateEdgeResolution) for r in self.resolutions)):
            raise TypeError('aggregate resolution requires its original typed result and work')
        if self.work.qualification_complete:
            if (len(self.resolutions) != self.work.aggregate_edge_count
                    or len({r.support_observation_id for r in self.resolutions}) != len(self.resolutions)):
                raise ValueError('complete aggregate stage lost an original resolution')
        elif self.resolutions:
            raise ValueError('unfinished aggregate resolution cannot retain a successful prefix')


class _AggregateBoundExceeded(RuntimeError):
    def __init__(self, kind):
        self.kind = kind


class _AggregateBudget:
    def __init__(self, basis, bind, existing, aggregate, traces, maximum_value_visits,
                 maximum_temporary_bytes, persistent_input_bytes):
        if any(type(v) is not int or v < 0 for v in (
                maximum_value_visits, maximum_temporary_bytes, persistent_input_bytes)):
            raise ValueError('aggregate resolution requires the remaining shared source limits')
        self.base = dict(aggregate_basis=basis, bind_direct_edge=bind,
            existing_edge_count=len(existing), aggregate_edge_count=len(aggregate),
            registered_trace_count=len(traces), maximum_value_visits=maximum_value_visits,
            maximum_temporary_bytes=maximum_temporary_bytes, persistent_input_bytes=persistent_input_bytes)
        self.counts = dict(planning_value_visit_bound=0, metadata_value_visit_bound=0,
            numerical_value_visit_bound=0, metadata_work_preflight_bound=0,
            numerical_work_preflight_bound=0, metadata_complete=False, numerical_complete=False,
            physical_pair_count=0, polygon_clip_count=0, polygon_vertex_evaluation_count=0,
            retained_byte_bound=0, peak_temporary_bytes=0, input_fingerprint=None, failure_kind=None)

    @property
    def visits(self):
        return sum(self.counts[k] for k in ('planning_value_visit_bound',
            'metadata_value_visit_bound', 'numerical_value_visit_bound'))

    def preflight(self, amount, failure):
        if self.visits + amount > self.base['maximum_value_visits']:
            raise _AggregateBoundExceeded(failure)

    def charge(self, field, amount, failure):
        self.preflight(amount, failure)
        self.counts[field] += amount

    def reserve(self, amount, failure):
        if self.base['persistent_input_bytes'] + amount > self.base['maximum_temporary_bytes']:
            raise _AggregateBoundExceeded(failure)
        self.counts['peak_temporary_bytes'] = max(self.counts['peak_temporary_bytes'], amount)

    def freeze(self):
        return AggregateEdgeWork(**self.base, **self.counts)


def _sort_work_bound(count, identity_characters):
    return 16 * (identity_characters + 1) * count * (max(1, (count - 1).bit_length()) + 1)


def _result_work_bound(existing_count, aggregate_count, matches, identity_characters,
                       *, final_count):
    sizes = tuple(len(items) for items in matches.values())
    return (256 * (1 + existing_count + aggregate_count)
        + 16 * (identity_characters + 1) * sum(sizes)
        + _sort_work_bound(aggregate_count, identity_characters)
        + _sort_work_bound(final_count, identity_characters)
        + sum(_sort_work_bound(count, identity_characters) for count in sizes))


def _aggregate_input_key(edge, queries):
    # Only original source facts enter the identity; no placement or winner
    # participates. These are all inputs to compatibility, support and alias
    # resolution. The unchanged original objects still own the other fields.
    interval = lambda value: None if value is None else (float(value.minimum), float(value.maximum))
    region = edge.physical_line_region
    return (str(edge.observation_id), edge.measurement_basis.value, int(edge.polarity),
        tuple(role.value for role in edge.qualified_anchor_roles), interval(edge.full_position_interval_px),
        interval(edge.full_direction_interval_degrees), None if region is None else
            (float(region.reference_trace_px), tuple((float(p), float(m)) for p, m in region.vertices)),
        float(edge.reference_trace_px), tuple(str(value) for value in edge.transition_ids),
        tuple(float(value) for value in edge.trace_coordinates_px),
        None if edge.aggregate_support_id is None else str(edge.aggregate_support_id),
        None if edge.raw_evidence_group_id is None else str(edge.raw_evidence_group_id),
        None if edge.added_regional_tone_role is None else edge.added_regional_tone_role.value,
        tuple(sorted(str(value) for value in queries)))


def resolve_aggregate_edge_support(
    existing_edges: tuple[BoundaryEdgeObservation, ...],
    aggregate_edges: tuple[BoundaryEdgeObservation, ...],
    transitions: dict[str, SequenceTransitionObservation],
    *,
    registered_trace_lattice: tuple[int, ...],
    aggregate_basis: BoundaryEdgeMeasurementBasis,
    bind_direct_edge: bool,
    maximum_value_visits: int,
    maximum_temporary_bytes: int,
    persistent_input_bytes: int,
    registered_measurements: tuple[PhotoBoundaryMeasurementSet, ...] = (),
) -> AggregateEdgeSupportResult:
    """Resolve each aggregate once without giving correlated pixels two votes."""

    if not registered_trace_lattice:
        raise ValueError("aggregate edge support requires one trace lattice")
    if aggregate_basis not in {
        BoundaryEdgeMeasurementBasis.CROSS_HEIGHT_AGGREGATE,
        BoundaryEdgeMeasurementBasis.BROAD_MATERIAL_TRACE,
    }:
        raise ValueError("aggregate edge support basis is invalid")
    if not isinstance(bind_direct_edge, bool):
        raise TypeError("aggregate direct-edge binding policy must be boolean")
    if bind_direct_edge != (aggregate_basis == BoundaryEdgeMeasurementBasis.CROSS_HEIGHT_AGGREGATE):
        raise ValueError('aggregate resolution changed its original binding policy')
    budget = _AggregateBudget(aggregate_basis, bind_direct_edge, existing_edges, aggregate_edges,
        registered_trace_lattice, maximum_value_visits, maximum_temporary_bytes, persistent_input_bytes)
    if not aggregate_edges:
        budget.counts.update(metadata_complete=True, numerical_complete=True)
        return AggregateEdgeSupportResult(existing_edges, (), budget.freeze())
    n, e, a, t = len(existing_edges) + len(aggregate_edges), len(existing_edges), len(aggregate_edges), len(registered_trace_lattice)
    try:
        planning = 128 * (n + t + 1)
        planning_memory = 8192 + 512 * (n + t + 1)
        budget.preflight(planning, AggregateEdgeWorkFailure.PLANNING_WORK)
        budget.reserve(planning_memory, AggregateEdgeWorkFailure.PLANNING_STORAGE)
        budget.charge('planning_value_visit_bound', planning, AggregateEdgeWorkFailure.PLANNING_WORK)
        points = vertices = trace_count = 0
        seen = set()
        for edges in (existing_edges, aggregate_edges):
            for edge in edges:
                if not isinstance(edge, BoundaryEdgeObservation) or edge.observation_id in seen:
                    raise ValueError('aggregate resolution requires unique original source edges')
                seen.add(edge.observation_id)
                if edge.sequence_connection_constraint is not None:
                    raise ValueError('aggregate resolution cannot borrow later sequence connections')
                points += len(edge.transition_ids)
                trace_count += len(edge.trace_coordinates_px)
                vertices += 0 if edge.physical_line_region is None else len(edge.physical_line_region.vertices)
        # Input lengths, rather than a new peak/vertex cap, own the next
        # reservation. The original producers retain their own size limits.
        # Every original point/query and observed trace is visited once.
        # The support owner additionally scans the registered lattice twice
        # per edge. No Cartesian product of traces is executed.
        planning_extra = 64 * (points + trace_count + vertices + 2 * n * t + n + t + 1)
        planning_memory += 128 * (n + points + trace_count + vertices + t + 1)
        budget.preflight(planning_extra, AggregateEdgeWorkFailure.PLANNING_WORK)
        budget.reserve(planning_memory, AggregateEdgeWorkFailure.PLANNING_STORAGE)
        budget.charge('planning_value_visit_bound', planning_extra, AggregateEdgeWorkFailure.PLANNING_WORK)
        del seen
        query_ids, spatial_supports, roles = {}, {}, {}
        characters = maximum_key_bytes = identity_characters = 0
        for edges in (existing_edges, aggregate_edges):
            for edge in edges:
                queries = _query_ids(edge, transitions)
                query_ids[edge.observation_id] = queries
                roles[edge.observation_id] = frozenset(edge.qualified_anchor_roles)
                spatial_supports[edge.observation_id] = independent_spatial_support_count(
                    registered_trace_lattice, edge.trace_coordinates_px)
                p = len(edge.transition_ids)
                v = 0 if edge.physical_line_region is None else len(edge.physical_line_region.vertices)
                chars = (len(str(edge.observation_id)) + len(edge.run_id)
                    + sum(len(str(identity)) for identity in edge.transition_ids)
                    + sum(len(identity) for identity in queries)
                    + (0 if edge.aggregate_support_id is None else len(str(edge.aggregate_support_id)))
                    + (0 if edge.raw_evidence_group_id is None else len(str(edge.raw_evidence_group_id))))
                characters += chars
                maximum_key_bytes = max(maximum_key_bytes, 2048 + 128 * (p + v) + 16 * chars)
                identity_characters = max(identity_characters, len(str(edge.observation_id)))
        if any(edge.measurement_basis != aggregate_basis for edge in aggregate_edges):
            raise ValueError('aggregate support changed measurement basis')
        query_comparisons = min(
            max((len(query_ids[edge.observation_id]) for edge in existing_edges), default=0),
            max((len(query_ids[edge.observation_id]) for edge in aggregate_edges), default=0))
        metadata = (2048 * (n + 1) + 128 * (points + vertices + t + 1)
                    + 16 * characters + 64 * e * a * (query_comparisons + 1))
        if bind_direct_edge:
            metadata += 1024 * a + 16 * t * (a + 1)
            maximum_key_bytes += 1024
        metadata_memory = planning_memory + 16 * e * a + 128 * (n + a + 1) + 8 * maximum_key_bytes
        if bind_direct_edge:
            metadata_memory += 256 * a + 128 * t
        budget.counts['metadata_work_preflight_bound'] = metadata
        budget.preflight(metadata, AggregateEdgeWorkFailure.METADATA_WORK)
        budget.reserve(metadata_memory, AggregateEdgeWorkFailure.METADATA_STORAGE)
        budget.charge('metadata_value_visit_bound', metadata, AggregateEdgeWorkFailure.METADATA_WORK)
        identity = sha256(repr((aggregate_basis.value, bind_direct_edge,
            tuple(float(value) for value in registered_trace_lattice))).encode('utf-8'))
        tone_trace_regions = ()
        if bind_direct_edge:
            tone_trace_regions = tuple(tuple(registered_trace_lattice[i] for i in ordinals)
                for ordinals in spatial_region_trace_ordinals(registered_trace_lattice))
        regional_tone_roles = {}
        native_aggregate_ids = set()
        for group, edges in enumerate((existing_edges, aggregate_edges)):
            identity.update(str(group).encode('ascii'))
            for edge in edges:
                queries = query_ids[edge.observation_id]
                key = _aggregate_input_key(edge, queries)
                if bind_direct_edge and group == 1:
                    evidence = _regional_tone_evidence(edge, transitions, queries, tone_trace_regions)
                    key += (evidence,)
                    role = _regional_tone_role(evidence, edge.polarity)
                    if role is not None:
                        regional_tone_roles[edge.observation_id] = role
                if group == 1 and aggregate_basis == BoundaryEdgeMeasurementBasis.BROAD_MATERIAL_TRACE:
                    material = tuple(transitions[str(value)] for value in edge.transition_ids)
                    if all(isinstance(point, BroadMaterialTraceObservation) and point.native_broad_luma
                           for point in material):
                        native_aggregate_ids.add(edge.observation_id)
                encoded = repr(key).encode('utf-8')
                if len(encoded) > maximum_key_bytes:
                    raise RuntimeError('aggregate input identity exceeded its preflight representation')
                identity.update(str(len(encoded)).encode('ascii') + b':' + encoded)
        budget.counts['input_fingerprint'] = identity.hexdigest()
        aggregate_support_counts = {edge.observation_id: spatial_supports[edge.observation_id]
                                    for edge in aggregate_edges}
        matches = {aggregate.observation_id: tuple(existing for existing in existing_edges
            if _marginally_compatible(existing, aggregate, query_ids, roles)) for aggregate in aggregate_edges
            if aggregate_support_counts[aggregate.observation_id] == SPATIAL_SUPPORT_REGION_COUNT}
        broad_by_trace = {}
        complete_peak_groups = set()
        broad_storage = 0
        if native_aggregate_ids and registered_measurements:
            broad_raw_count = sum(len(window.broad_material_transitions) + len(window.peak_source_groups)
                                  for window in registered_measurements)
            broad_storage = 4096 + 128 * (broad_raw_count + e)
            broad_planning = 128 * broad_raw_count
            budget.counts['metadata_work_preflight_bound'] += broad_planning
            budget.preflight(broad_planning, AggregateEdgeWorkFailure.METADATA_WORK)
            budget.reserve(metadata_memory + broad_storage, AggregateEdgeWorkFailure.METADATA_STORAGE)
            budget.charge('metadata_value_visit_bound', broad_planning, AggregateEdgeWorkFailure.METADATA_WORK)
            for window in registered_measurements:
                for point in window.broad_material_transitions:
                    broad_by_trace.setdefault((point.query_id, point.trace_coordinate_px), []).append(point)
                complete_peak_groups.update((window.query.query_id, group.primitive_id)
                    for group in window.peak_source_groups if group.complete and group.selection_basis == 'gradient')
        else:
            native_aggregate_ids.clear()
        numerical = numerical_memory = maximum_clips = maximum_vertex_evaluations = 0
        maximum_joint_vertices = 0
        for aggregate in aggregate_edges:
            for existing in matches.get(aggregate.observation_id, ()):
                if existing.physical_line_region is None or aggregate.physical_line_region is None:
                    continue
                bound = physical_line_region_intersection_work_bound(
                    len(existing.physical_line_region.vertices), len(aggregate.physical_line_region.vertices))
                numerical += 64 * (bound['polygon_vertex_evaluation_count']
                    + bound['support_projection_evaluation_count'] + bound['reference_change_vertex_count']
                    + 8 * bound['half_plane_count'] + 32)
                numerical_memory = max(numerical_memory, 128 * bound['scratch_vertex_bound'])
                maximum_clips += bound['polygon_clip_count']
                maximum_vertex_evaluations += bound['polygon_vertex_evaluation_count']
                maximum_joint_vertices = max(maximum_joint_vertices, bound['scratch_vertex_bound'])
        broad_pair_work = 0
        # Matching raw peaks consumes an intersection from two physical lines.
        if native_aggregate_ids and numerical:
            largest_trace = max(map(len, broad_by_trace.values()), default=0)
            broad_pair_work = 128 * (
                e * a + len(native_aggregate_ids) * (t + 1) * (largest_trace + 1)
                + len(native_aggregate_ids) * (t + max(1, a.bit_length()) * (identity_characters + 1)))
            broad_storage += len(native_aggregate_ids) * (2048 + 256 * t + 128 * maximum_joint_vertices)
        result_upper = _result_work_bound(e, a, matches, identity_characters, final_count=e + a)
        budget.counts['metadata_work_preflight_bound'] += result_upper
        budget.counts.update(metadata_complete=True, retained_byte_bound=4096,
            numerical_work_preflight_bound=numerical + result_upper + broad_pair_work)
        # Reserve the unchanged result materialization before any physical
        # check. Only the actually executed part is charged below.
        budget.preflight(numerical + result_upper + broad_pair_work, AggregateEdgeWorkFailure.NUMERICAL_WORK)
        retained_upper = 4096 + 128 * n + 512 * a + 16 * e * a + 1024 * min(e, a)
        budget.reserve(metadata_memory + numerical_memory + retained_upper + broad_storage,
                       AggregateEdgeWorkFailure.NUMERICAL_STORAGE)
        budget.charge('numerical_value_visit_bound', numerical + broad_pair_work, AggregateEdgeWorkFailure.NUMERICAL_WORK)
        clips = dict(polygon_clip_count=0, polygon_vertex_evaluation_count=0)
        native_joints = {}
        for aggregate in aggregate_edges:
            candidates = matches.get(aggregate.observation_id)
            if candidates is None:
                continue
            accepted = []
            first_joint = None
            for existing in candidates:
                left, right = existing.physical_line_region, aggregate.physical_line_region
                if left is not None and right is not None:
                    budget.counts['physical_pair_count'] += 1
                    common = intersect_physical_line_regions(left, right, work=clips)
                    if common is None:
                        continue
                    if not accepted:
                        first_joint = common
                accepted.append(existing)
            matches[aggregate.observation_id] = tuple(accepted)
            if len(accepted) == 1 and aggregate.observation_id in native_aggregate_ids and first_joint is not None:
                native_joints[aggregate.observation_id] = first_joint
        budget.counts.update(clips)
        if (clips['polygon_clip_count'] > maximum_clips
                or clips['polygon_vertex_evaluation_count'] > maximum_vertex_evaluations):
            raise RuntimeError('aggregate physical checks exceeded their original complete work bound')
        final_count = e + sum(not matches.get(edge.observation_id)
            and aggregate_support_counts[edge.observation_id] == SPATIAL_SUPPORT_REGION_COUNT
            for edge in aggregate_edges)
        result_work = _result_work_bound(e, a, matches, identity_characters, final_count=final_count)
        if result_work > result_upper:
            raise RuntimeError('aggregate result exceeded its complete materialization reservation')
        budget.charge('metadata_value_visit_bound', result_work, AggregateEdgeWorkFailure.NUMERICAL_WORK)
        budget.counts['numerical_complete'] = True
    except _AggregateBoundExceeded as error:
        budget.counts['failure_kind'] = error.kind
        return AggregateEdgeSupportResult(existing_edges, (), budget.freeze())
    supports_by_existing: dict[
        ObservationId,
        list[BoundaryEdgeObservation],
    ] = {}
    complete_broad_matches = {}
    if native_joints:
        for values in matches.values():
            for existing in values:
                identity = existing.observation_id
                complete_broad_matches[identity] = complete_broad_matches.get(identity, 0) + 1
    for aggregate in aggregate_edges:
        if (
            aggregate_support_counts[aggregate.observation_id]
            != SPATIAL_SUPPORT_REGION_COUNT
        ):
            continue
        compatible = matches[aggregate.observation_id]
        if len(compatible) == 1:
            supports_by_existing.setdefault(
                compatible[0].observation_id,
                [],
            ).append(aggregate)

    existing_by_id = {item.observation_id: item for item in existing_edges}
    if len(existing_by_id) != len(existing_edges):
        raise ValueError("existing sequence edges must be unique")
    final_edges = dict(existing_by_id)
    native_support_bytes = 0
    native_support_count = 0
    if any(
        aggregate.observation_id in final_edges
        for aggregate in aggregate_edges
    ):
        raise ValueError("aggregate and existing edges must have unique identities")
    if native_joints:
        for identity, candidates in supports_by_existing.items():
            if (len(candidates) != complete_broad_matches.get(identity)
                    or any(aggregate.observation_id not in native_joints for aggregate in candidates)):
                continue
            existing = existing_by_id[identity]
            if spatial_supports[identity] == SPATIAL_SUPPORT_REGION_COUNT:
                continue
            supports = _native_broad_support_group(
                existing, candidates, transitions, broad_by_trace, complete_peak_groups,
                native_joints, spatial_supports, registered_trace_lattice,
            )
            if not supports:
                continue
            final_edges[identity] = existing.with_native_broad_supports(supports)
            native_support_count += 1
            native_support_bytes += sum(
                2048 + 256 * len(support.paired_transition_ids) + 128 * len(support.shared_line_region.vertices)
                for support in supports)
    resolutions: list[AggregateEdgeResolution] = []
    for aggregate in aggregate_edges:
        if (
            aggregate_support_counts[aggregate.observation_id]
            != SPATIAL_SUPPORT_REGION_COUNT
        ):
            resolutions.append(
                AggregateEdgeResolution(
                    support_observation_id=aggregate.observation_id,
                    state=EvidenceState.UNAVAILABLE,
                    kind=(
                        AggregateEdgeResolutionKind
                        .INSUFFICIENT_SPATIAL_SUPPORT
                    ),
                    compatible_existing_edge_ids=(),
                    final_edge_observation_id=None,
                    failure_kind=(
                        AggregateEdgeResolutionFailureKind
                        .INSUFFICIENT_INDEPENDENT_SPATIAL_SUPPORT
                    ),
                )
            )
            continue
        compatible = matches[aggregate.observation_id]
        compatible_ids = tuple(
            sorted(item.observation_id for item in compatible)
        )
        if not compatible:
            final_edges[aggregate.observation_id] = aggregate
            resolutions.append(
                AggregateEdgeResolution(
                    support_observation_id=aggregate.observation_id,
                    state=EvidenceState.SUPPORTED,
                    kind=AggregateEdgeResolutionKind.STANDALONE_EDGE,
                    compatible_existing_edge_ids=(),
                    final_edge_observation_id=aggregate.observation_id,
                    failure_kind=None,
                )
            )
            continue
        if len(compatible) > 1:
            resolutions.append(
                AggregateEdgeResolution(
                    support_observation_id=aggregate.observation_id,
                    state=EvidenceState.CONTRADICTED,
                    kind=(
                        AggregateEdgeResolutionKind.AMBIGUOUS_EXISTING_MATCH
                    ),
                    compatible_existing_edge_ids=compatible_ids,
                    final_edge_observation_id=None,
                    failure_kind=(
                        AggregateEdgeResolutionFailureKind
                        .MULTIPLE_COMPATIBLE_EXISTING_EDGES
                    ),
                )
            )
            continue
        existing = compatible[0]
        existing_source_wide = spatial_supports[existing.observation_id] == SPATIAL_SUPPORT_REGION_COUNT
        if (
            existing_source_wide
            or existing.measurement_basis
            != BoundaryEdgeMeasurementBasis.DIRECT_TRACE
        ):
            resolutions.append(
                AggregateEdgeResolution(
                    support_observation_id=aggregate.observation_id,
                    state=EvidenceState.SUPPORTED,
                    kind=(
                        AggregateEdgeResolutionKind.REDUNDANT_EXISTING_EDGE
                    ),
                    compatible_existing_edge_ids=compatible_ids,
                    final_edge_observation_id=existing.observation_id,
                    failure_kind=None,
                )
            )
            continue
        if not bind_direct_edge:
            kind = AggregateEdgeResolutionKind.MATCHED_EXISTING_EDGE
            if final_edges[existing.observation_id].aggregate_support_id == aggregate.observation_id:
                kind = AggregateEdgeResolutionKind.BOUND_DIRECT_EDGE
            resolutions.append(
                AggregateEdgeResolution(
                    support_observation_id=aggregate.observation_id,
                    state=EvidenceState.SUPPORTED,
                    kind=kind,
                    compatible_existing_edge_ids=compatible_ids,
                    final_edge_observation_id=existing.observation_id,
                    failure_kind=None,
                )
            )
            continue
        if len(supports_by_existing[existing.observation_id]) > 1:
            resolutions.append(
                AggregateEdgeResolution(
                    support_observation_id=aggregate.observation_id,
                    state=EvidenceState.CONTRADICTED,
                    kind=(
                        AggregateEdgeResolutionKind.AMBIGUOUS_EXISTING_MATCH
                    ),
                    compatible_existing_edge_ids=compatible_ids,
                    final_edge_observation_id=None,
                    failure_kind=(
                        AggregateEdgeResolutionFailureKind
                        .MULTIPLE_AGGREGATES_FOR_ONE_EXISTING_EDGE
                    ),
                )
            )
            continue
        qualified_roles = existing.qualified_anchor_roles
        tone_role = regional_tone_roles.get(aggregate.observation_id)
        added_tone_role = None
        if (len(qualified_roles) == 1 and tone_role is not None and tone_role not in qualified_roles
                and existing.physical_line_region is not None
                and aggregate.physical_line_region is not None):
            qualified_roles = (BoundaryRole.START, BoundaryRole.END)
            added_tone_role = tone_role
        final_edges[existing.observation_id] = replace(
            existing,
            measurement_basis=(
                BoundaryEdgeMeasurementBasis.DIRECT_WITH_AGGREGATE
            ),
            aggregate_support_id=aggregate.observation_id,
            qualified_anchor_roles=qualified_roles,
            added_regional_tone_role=added_tone_role,
        )
        resolutions.append(
            AggregateEdgeResolution(
                support_observation_id=aggregate.observation_id,
                state=EvidenceState.SUPPORTED,
                kind=AggregateEdgeResolutionKind.BOUND_DIRECT_EDGE,
                compatible_existing_edge_ids=compatible_ids,
                final_edge_observation_id=existing.observation_id,
                failure_kind=None,
                added_regional_tone_role=added_tone_role,
            )
        )

    final_edges = tuple(
        sorted(
            final_edges.values(),
            key=lambda item: (
                item.fit_position_interval_px.center,
                str(item.observation_id),
            ),
        )
    )
    resolutions = tuple(
            sorted(
                resolutions,
                key=lambda item: str(item.support_observation_id),
            )
    )
    budget.counts['retained_byte_bound'] = (4096 + 128 * n + 512 * a
        + 16 * sum(len(values) for values in matches.values())
        + 1024 * sum(r.kind == AggregateEdgeResolutionKind.BOUND_DIRECT_EDGE for r in resolutions)
        + native_support_bytes)
    budget.counts['native_broad_bound_edge_count'] = native_support_count
    return AggregateEdgeSupportResult(final_edges, resolutions, budget.freeze())


def resolve_aggregate_separator_support(
    aggregate_bands: tuple[SeparatorBandObservation, ...],
    edge_resolutions: tuple[AggregateEdgeResolution, ...],
    sequence_edges: tuple[BoundaryEdgeObservation, ...],
    canonical_bands: tuple[SeparatorBandObservation, ...],
    *,
    aggregate_basis: SeparatorBandMeasurementBasis,
) -> tuple[SeparatorBandObservation, ...]:
    """Project verified aggregate material onto one resolved edge identity.

    An aggregate edge enters placement only through a material band whose two
    sides both survived edge resolution.  A direct band for the same physical
    edge pair remains canonical, so correlated aggregate pixels never become a
    second vote.
    """

    if aggregate_basis not in {
        SeparatorBandMeasurementBasis.CROSS_HEIGHT_AGGREGATE,
        SeparatorBandMeasurementBasis.BROAD_MATERIAL_TRACE,
    }:
        raise ValueError("aggregate separator basis is invalid")
    if any(band.measurement_basis != aggregate_basis for band in aggregate_bands):
        raise ValueError("aggregate separator support changed measurement basis")
    if any(
        band.measurement_basis == aggregate_basis
        for band in canonical_bands
    ):
        raise ValueError("canonical separator ledger repeats aggregate basis")
    resolutions_by_id = {
        item.support_observation_id: item for item in edge_resolutions
    }
    if len(resolutions_by_id) != len(edge_resolutions):
        raise ValueError("aggregate edge resolutions must be unique")
    edges_by_id = {item.observation_id: item for item in sequence_edges}
    if len(edges_by_id) != len(sequence_edges):
        raise ValueError("resolved sequence edges must be unique")
    canonical_separator_edge_ids = {
        identity
        for band in canonical_bands
        if band.evidence_state == BoundaryEvidenceState.SUPPORT
        for identity in (
            band.left_edge_observation_id,
            band.right_edge_observation_id,
        )
    }
    values: list[SeparatorBandObservation] = []
    for band in aggregate_bands:
        if (
            band.evidence_state != BoundaryEvidenceState.SUPPORT
            or band.material_support_region_count
            != SPATIAL_SUPPORT_REGION_COUNT
        ):
            continue
        left_resolution = resolutions_by_id.get(
            band.left_edge_observation_id
        )
        right_resolution = resolutions_by_id.get(
            band.right_edge_observation_id
        )
        if left_resolution is None or right_resolution is None:
            raise ValueError(
                "aggregate separator band references an unresolved edge"
            )
        if (
            left_resolution.state != EvidenceState.SUPPORTED
            or right_resolution.state != EvidenceState.SUPPORTED
            or left_resolution.final_edge_observation_id is None
            or right_resolution.final_edge_observation_id is None
        ):
            continue
        left = edges_by_id.get(
            left_resolution.final_edge_observation_id
        )
        right = edges_by_id.get(
            right_resolution.final_edge_observation_id
        )
        if left is None or right is None:
            raise ValueError(
                "aggregate separator band resolved outside the edge ledger"
            )
        if (
            BoundaryRole.END not in left.qualified_anchor_roles
            or BoundaryRole.START not in right.qualified_anchor_roles
        ):
            continue
        pair = frozenset((left.observation_id, right.observation_id))
        if (
            len(pair) != 2
            or bool(pair.intersection(canonical_separator_edge_ids))
            or left.fit_position_interval_px.center
            >= right.fit_position_interval_px.center
        ):
            continue
        gap = FiniteInterval(
            max(
                0.0,
                right.fit_position_interval_px.minimum
                - left.fit_position_interval_px.maximum,
            ),
            max(
                0.0,
                right.fit_position_interval_px.maximum
                - left.fit_position_interval_px.minimum,
            ),
        )
        values.append(
            replace(
                band,
                observation_id=ObservationId(
                    run_local_id(
                        "aggregate-separator-band",
                        band.observation_id,
                        aggregate_basis.value,
                        band.material_polarity.value,
                        left.observation_id,
                        right.observation_id,
                        gap.minimum.hex(),
                        gap.maximum.hex(),
                    )
                ),
                left_edge_observation_id=left.observation_id,
                right_edge_observation_id=right.observation_id,
                left_run_id=left.run_id,
                right_run_id=right.run_id,
                gap_interval_px=gap,
            )
        )
    return tuple(
        sorted(values, key=lambda item: str(item.observation_id))
    )


def placement_sequence_edges_with_material_support(
    sequence_edges: tuple[BoundaryEdgeObservation, ...],
    aggregate_bands: tuple[SeparatorBandObservation, ...],
    outer_material_boundaries: tuple[
        OuterMaterialBoundaryObservation,
        ...,
    ],
) -> tuple[BoundaryEdgeObservation, ...]:
    """Admit aggregate coordinates only through verified material facts."""

    aggregate_bases = {
        SeparatorBandMeasurementBasis.CROSS_HEIGHT_AGGREGATE,
        SeparatorBandMeasurementBasis.BROAD_MATERIAL_TRACE,
    }
    if any(
        band.measurement_basis not in aggregate_bases
        for band in aggregate_bands
    ):
        raise ValueError("placement aggregate support requires aggregate bands")
    supported_ids = {
        identity
        for band in aggregate_bands
        if band.evidence_state == BoundaryEvidenceState.SUPPORT
        for identity in (
            band.left_edge_observation_id,
            band.right_edge_observation_id,
        )
    }
    base_supported_ids = frozenset(supported_ids)
    aggregate_edge_ids = {
        edge.observation_id
        for edge in sequence_edges
        if edge.measurement_basis
        in {
            BoundaryEdgeMeasurementBasis.CROSS_HEIGHT_AGGREGATE,
            BoundaryEdgeMeasurementBasis.BROAD_MATERIAL_TRACE,
        }
    }
    base_placement_ids = {
        edge.observation_id
        for edge in sequence_edges
        if edge.observation_id not in aggregate_edge_ids
        or edge.observation_id in base_supported_ids
    }
    supported_ids.update(
        observation.boundary_edge_observation_id
        for observation in outer_material_boundaries
        if (
            observation.state == EvidenceState.SUPPORTED
            and observation.exterior_edge_observation_id
            in base_placement_ids
        )
    )
    return tuple(
        edge
        for edge in sequence_edges
        if (
            edge.measurement_basis
            not in {
                BoundaryEdgeMeasurementBasis.CROSS_HEIGHT_AGGREGATE,
                BoundaryEdgeMeasurementBasis.BROAD_MATERIAL_TRACE,
            }
            or edge.observation_id in supported_ids
        )
    )
