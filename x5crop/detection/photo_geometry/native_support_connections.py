"""Source-owned neighbour measurements for complete enclosing output sets.

Pixels, original peak identities and physical alternatives are checked before
any constraint is returned. Missing evidence keeps the unchanged parent; it
does not refute an interpretation or grant an aperture role.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from enum import Enum
import math

import numpy as np

from ...domain import EvidenceState, FiniteInterval, ObservationId, WorkspaceExtent
from ...run_local_identity import run_local_id
from .line_observations import PhotoBoundaryObservation
from .measurement_model import PhotoBoundaryMeasurementSet
from .model import BoundaryRole, QueryPurpose, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC
from .native_support_connection_model import (
    NativeSupportConnectionConstraint, registered_interior_intervals, registered_neighbour_intervals,
)
from .native_trace_bridge_measurement import (
    NativeTraceBridgeBatch, NativeTraceBridgePlan, decode_credible_mask, measure_native_trace_bridges, peaks_at_row,
    native_trace_bridge_normalization_domain, native_trace_bridge_preflight_value_visit_bound,
)
from .native_trace_continuity import _bridge_context, _dense_group_complete, _merge
from .output_model import OutputBoundaryUse
from .robust_line_fit import (
    LINE_REGION_ARITHMETIC_EPSILON_PX, physical_line_alternative_work_bound,
    propagate_physical_line_alternatives,
)


class NativeSupportConnectionFailure(str, Enum):
    PLANNING_BOUND_EXCEEDED = 'planning_bound_exceeded'
    SOURCE_CONTEXT_UNAVAILABLE = 'source_context_unavailable'
    ORIGINAL_PEAK_UNAVAILABLE = 'original_peak_unavailable'
    ORIGINAL_SIGNAL_UNAVAILABLE = 'original_signal_unavailable'
    ORIGINAL_GROUP_UNAVAILABLE = 'original_peak_group_unavailable'
    ORIGINAL_PEAK_COMPETITION = 'original_peak_competition'
    REGISTERED_NEIGHBOUR_UNAVAILABLE = 'registered_neighbour_unavailable'
    MEASUREMENT_BOUND_EXCEEDED = 'measurement_bound_exceeded'
    PROOF_BOUND_EXCEEDED = 'proof_bound_exceeded'
    DENSE_SIGNAL_UNAVAILABLE = 'dense_signal_unavailable'
    DENSE_PEAK_UNAVAILABLE = 'dense_peak_unavailable'
    DENSE_GROUP_UNAVAILABLE = 'dense_peak_group_unavailable'
    DENSE_PEAK_COMPETITION = 'dense_peak_competition'
    PHYSICAL_DOMAIN_UNAVAILABLE = 'physical_domain_unavailable'
    PHYSICAL_ALTERNATIVES_UNRESOLVED = 'physical_alternatives_unresolved'


@dataclass(frozen=True)
class NativeSupportConnectionBudget:
    maximum_value_visits: int
    maximum_temporary_bytes: int
    prior_retained_byte_bound: int

    def __post_init__(self):
        if any(type(value) is not int or value < 0 for value in vars(self).values()):
            raise ValueError('support connections require the original remaining source budget')

    @property
    def remaining_temporary_bytes(self):
        return max(0, self.maximum_temporary_bytes - self.prior_retained_byte_bound)


@dataclass(frozen=True)
class NativeSupportConnectionRequest:
    original_observation: PhotoBoundaryObservation
    measurement_scope_id: str
    parent_registered_trace_coordinates_px: tuple[int, ...]
    query_id: str
    trace_intervals_px: tuple[tuple[int, int], ...]
    polarity: int
    preliminary_failure: NativeSupportConnectionFailure | None = None
    scope_interior_px: FiniteInterval | None = None

    def __post_init__(self):
        if (not isinstance(self.original_observation, PhotoBoundaryObservation)
                or not self.measurement_scope_id or not self.query_id
                or type(self.parent_registered_trace_coordinates_px) is not tuple
                or tuple(sorted(set(self.parent_registered_trace_coordinates_px)))
                    != self.parent_registered_trace_coordinates_px
                or type(self.trace_intervals_px) is not tuple
                or self.scope_interior_px is not None and not isinstance(self.scope_interior_px, FiniteInterval)
                or type(self.polarity) is not int or self.polarity not in (-1, 0, 1)
                or self.preliminary_failure is not None
                    and not isinstance(self.preliminary_failure, NativeSupportConnectionFailure)):
            raise ValueError('support request lost its original scoped parent')

    @property
    def observation_id(self):
        return self.original_observation.observation_id


@dataclass(frozen=True)
class NativeSupportConnectionAssessment:
    observation_id: ObservationId
    failure_kind: NativeSupportConnectionFailure | None
    conflicting_traces_px: tuple[int, ...]
    constraint: NativeSupportConnectionConstraint | None

    def __post_init__(self):
        if ((self.failure_kind is None) != (self.constraint is not None)
                or self.constraint is not None and self.constraint.observation_id != self.observation_id
                or tuple(sorted(set(self.conflicting_traces_px))) != self.conflicting_traces_px):
            raise ValueError('support assessment lost its complete original parent outcome')


@dataclass(frozen=True)
class NativeSupportConnectionWork:
    planning_value_visit_bound: int = 0
    measurement_value_visit_bound: int = 0
    candidate_value_visit_bound: int = 0
    physical_value_visit_bound: int = 0
    consumer_reservation_value_visit_bound: int = 0
    pixel_query_count: int = 0
    retained_bytes: int = 0
    peak_temporary_bytes: int = 0
    bound_exceeded: bool = False

    def __post_init__(self):
        if (any(type(value) is not int or value < 0 for key, value in vars(self).items()
                if key != 'bound_exceeded') or type(self.bound_exceeded) is not bool
                or self.retained_bytes > self.peak_temporary_bytes):
            raise ValueError('support connection work lost its stage allocation')

    @property
    def value_visit_bound(self):
        return (self.planning_value_visit_bound + self.measurement_value_visit_bound
                + self.candidate_value_visit_bound + self.physical_value_visit_bound)

    @property
    def allocated_value_visit_bound(self):
        return self.value_visit_bound + self.consumer_reservation_value_visit_bound

    @property
    def source_visit_bound(self):
        return self.allocated_value_visit_bound + self.pixel_query_count


@dataclass(frozen=True)
class NativeSupportConnectionEvidence:
    source_id: str
    source_extent: WorkspaceExtent
    budget: NativeSupportConnectionBudget
    measurements: tuple[PhotoBoundaryMeasurementSet, ...]
    requests: tuple[NativeSupportConnectionRequest, ...]
    batch: NativeTraceBridgeBatch | None
    assessments: tuple[NativeSupportConnectionAssessment, ...]
    work: NativeSupportConnectionWork
    planning_completed: bool
    candidate_preparation_completed: bool
    physical_proof_completed: bool
    flank_batch: NativeTraceBridgeBatch | None = None
    interior_batch: NativeTraceBridgeBatch | None = None
    interior_assessments: tuple[NativeSupportConnectionAssessment, ...] = ()

    def __post_init__(self):
        if (not self.source_id or not isinstance(self.source_extent, WorkspaceExtent)
                or not isinstance(self.budget, NativeSupportConnectionBudget)
                or not isinstance(self.work, NativeSupportConnectionWork)
                or len(self.measurements) != 3
                or {m.query.purpose for m in self.measurements} != {
                    QueryPurpose.CROSS_BASELINE, QueryPurpose.TOP_CORRIDOR, QueryPurpose.BOTTOM_CORRIDOR}
                or any(type(value) is not bool for value in (self.planning_completed,
                    self.candidate_preparation_completed, self.physical_proof_completed))
                or self.physical_proof_completed and not self.candidate_preparation_completed
                or self.candidate_preparation_completed and not self.planning_completed
                or tuple(a.observation_id for a in self.assessments)
                    != tuple(r.observation_id for r in self.requests)
                or len({r.observation_id for r in self.requests}) != len(self.requests)
                or self.work.bound_exceeded and any(a.constraint is not None for a in self.assessments)
                or any(batch is not None and (not self.physical_proof_completed or self.batch is None
                    or self.batch.bound_exceeded or not isinstance(batch, NativeTraceBridgeBatch))
                    for batch in (self.flank_batch, self.interior_batch))
                or self.work.pixel_query_count != sum(batch.pixel_query_count
                    for batch in (self.batch, self.flank_batch, self.interior_batch) if batch is not None)
                or self.work.source_visit_bound > self.budget.maximum_value_visits
                or self.work.peak_temporary_bytes > self.budget.remaining_temporary_bytes):
            raise ValueError('support connections lost their complete source/work ledger')
        for request, assessment in zip(self.requests, self.assessments, strict=True):
            constraint = assessment.constraint
            if constraint is not None and (constraint.original_observation != request.original_observation
                    or constraint.measurement_scope_id != request.measurement_scope_id
                    or constraint.parent_registered_trace_coordinates_px != request.parent_registered_trace_coordinates_px
                    or constraint.source_id != self.source_id or constraint.source_extent != self.source_extent
                    or constraint.query_id != request.query_id
                    or constraint.scope_interior_px != request.scope_interior_px
                    or constraint.trace_intervals_px != request.trace_intervals_px):
                raise ValueError('support constraint borrowed another measured parent')
        by_id = {r.observation_id: (r, a) for r, a in zip(self.requests, self.assessments, strict=True)}
        if (type(self.interior_assessments) is not tuple
                or len({a.observation_id for a in self.interior_assessments}) != len(self.interior_assessments)
                or any(a.observation_id not in by_id or a.constraint is None for a in self.interior_assessments)):
            raise ValueError('independent interior constraints must preserve each original parent')
        for assessment in self.interior_assessments:
            request, original = by_id[assessment.observation_id]
            constraint = assessment.constraint
            if (not constraint.interior_intervals_px or constraint.original_observation != request.original_observation
                    or constraint.scope_interior_px != request.scope_interior_px
                    or constraint.query_id != request.query_id or constraint.measurement_scope_id != request.measurement_scope_id
                    or constraint.parent_registered_trace_coordinates_px != request.parent_registered_trace_coordinates_px
                    or constraint.source_id != self.source_id or constraint.source_extent != self.source_extent
                    or constraint.exterior_included != (original.constraint is not None)):
                raise ValueError('independent interior constraints replaced original evidence')

    @property
    def source_peak_temporary_byte_bound(self):
        return (0 if not self.work.peak_temporary_bytes else
                self.budget.prior_retained_byte_bound + self.work.peak_temporary_bytes)

    def constraints_for_fit(self, fit):
        return self._connections_for_fit(fit, self.assessments)

    def protections_for_fit(self, fit):
        return self._connections_for_fit(fit, self.interior_assessments)

    @staticmethod
    def _connections_for_fit(fit, assessments):
        if fit.boundary_use != OutputBoundaryUse.ENCLOSING_SUPPORT_PAIR:
            return ()
        by_id = {a.observation_id: a.constraint for a in assessments if a.constraint is not None}
        return tuple(by_id[binding.observation_id] for binding in fit.direct_bindings
                     if binding.observation_id in by_id)


def native_support_connection_budget(prepared, batch, *, additional_retained_temporary_bytes=0):
    """Continue the same source pool after the completed native Frame batch."""
    from .template_runtime_model import template_pre_frame_live_temporary_bytes
    from .template_photo_frame_height import native_photo_frame_partial_projection_bounds
    from .template_photo_frame_output_size import native_photo_frame_output_size_bounds
    work = prepared.measurement_work
    extra_frame = max(0, batch.work.source_value_visit_bound - work.photo_frame_cross_role_value_visit_bound)
    # The original output stages have not run yet. Keep their complete
    # capacity before admitting new measurements to the same source pool.
    original_output_reserve = (native_photo_frame_partial_projection_bounds(
        batch.frame_scopes, batch.frozen_member_fits)[0] + native_photo_frame_output_size_bounds(batch)[0])
    return NativeSupportConnectionBudget(
        max(0, prepared.measurement_plan.pixel_bounds.max_pixel_queries
            - work.pixel_query_count - work.peak_source_value_visit_bound - extra_frame - original_output_reserve),
        prepared.measurement_plan.pixel_bounds.max_peak_temporary_bytes,
        template_pre_frame_live_temporary_bytes(prepared) + batch.live_retained_byte_bound
            + additional_retained_temporary_bytes)


def _eligible(binding):
    return (binding.evidence == 'direct' and not binding.conditional_family_ids
        and binding.measurement_scope_id is not None and binding.physical_line_region is not None
        and binding.independent_support_region_count >= 3 and binding.source_spanning_continuous
        and binding.native_continuity_constraint is None and binding.coarse_native_constraint is None)


def _original_requests(collection, measurements):
    queries = {m.query.purpose: m for m in measurements}
    registrations = {r.scope.scope_id: r for r in collection.registrations}
    requested = {}
    for assessment in collection.assessments:
        for index in assessment.enclosing_member_indices:
            fit = assessment.member_fits[index]
            for binding in fit.direct_bindings:
                if not _eligible(binding):
                    continue
                registration = registrations[binding.measurement_scope_id]
                parent = next(o for o in registration.registered.observations
                              if o.observation_id == binding.observation_id)
                original = queries[QueryPurpose.TOP_CORRIDOR if parent.role == BoundaryRole.TOP
                                   else QueryPurpose.BOTTOM_CORRIDOR]
                query = (registration.scope.original_top_query if parent.role == BoundaryRole.TOP
                         else registration.scope.original_bottom_query)
                if query != original.query or parent.physical_line_region != binding.physical_line_region:
                    raise ValueError('support planning borrowed another original query or parent')
                interior = registration.scope.domain.common_interior_px
                intervals = registered_neighbour_intervals(
                    query.trace_positions_px, parent.trace_coordinates_px, interior,
                )
                requested[parent.observation_id] = NativeSupportConnectionRequest(parent,
                    registration.scope.scope_id, registration.scope.registered_trace_coordinates_px,
                    query.query_id, intervals, 0,
                    None if intervals else NativeSupportConnectionFailure.REGISTERED_NEIGHBOUR_UNAVAILABLE,
                    interior)
    return tuple(requested[key] for key in sorted(requested, key=str))


def _planning_bounds(collection, measurements, request_count):
    members = sum(len(a.member_fits) for a in collection.assessments)
    observations = sum(len(r.registered.observations) for r in collection.registrations)
    windows = tuple(m for m in measurements if m.query.purpose != QueryPurpose.CROSS_BASELINE)
    points = sum(len(m.transitions) for m in windows)
    groups = sum(len(m.peak_source_groups) for m in windows)
    traces = sum(len(m.query.trace_positions_px) for m in measurements)
    metadata = 4096 + 128 * (members + observations + points + groups + traces) + 32 * members * observations
    # Each original parent has at most one selected atom per trace. Its
    # complete alias checks visit disjoint trace inventories, at most P in
    # total; they do not require P squared visits for every parent.
    complete = metadata + 128 * request_count * (points + groups + traces + 8)
    scratch = 8192 + 256 * (points + members + observations + groups) + 2048 * request_count
    return metadata, complete, scratch


def _prepare_origins(requests, measurements, source_extent):
    by_query = {m.query.query_id: m for m in measurements}
    baseline = next(m for m in measurements if m.query.purpose == QueryPurpose.CROSS_BASELINE)
    inventory = {}
    for measured in measurements:
        if measured.query.purpose == QueryPurpose.CROSS_BASELINE:
            continue
        for point in measured.transitions:
            inventory.setdefault(point.trace_coordinate_px, []).append(point)
    output = []
    for request in requests:
        failure = request.preliminary_failure
        measured = by_query[request.query_id]
        query = measured.query
        if (measured.state != EvidenceState.SUPPORTED or not measured.coverage.complete
                or len(set(query.search_intervals_px)) != 1
                or len(set(query.transition_ownership_intervals_px)) != 1
                or len(set(baseline.query.search_intervals_px)) != 1
                or baseline.query.boundary_axis != query.boundary_axis
                or baseline.query.boundary_axis_scale_px_per_mm != query.boundary_axis_scale_px_per_mm):
            failure = failure or NativeSupportConnectionFailure.SOURCE_CONTEXT_UNAVAILABLE
        if len(set(baseline.query.search_intervals_px)) == 1:
            low, high = native_trace_bridge_normalization_domain(source_extent, query.boundary_axis,
                baseline.query.search_intervals_px[0], query.boundary_axis_scale_px_per_mm.maximum)
            if any(math.ceil(i.minimum) < low or math.floor(i.maximum) >= high
                   for i in query.search_intervals_px):
                failure = failure or NativeSupportConnectionFailure.SOURCE_CONTEXT_UNAVAILABLE
        raw = {point.transition_id: point for point in measured.transitions}
        original = tuple(raw.get(identity) for identity in request.original_observation.transition_ids)
        if any(point is None for point in original):
            failure = failure or NativeSupportConnectionFailure.ORIGINAL_PEAK_UNAVAILABLE
            output.append(replace(request, preliminary_failure=failure))
            continue
        if tuple(sorted(p.trace_coordinate_px for p in original)) != request.original_observation.trace_coordinates_px:
            failure = failure or NativeSupportConnectionFailure.ORIGINAL_PEAK_UNAVAILABLE
            output.append(replace(request, preliminary_failure=failure))
            continue
        polarities = {point.polarity for point in original}
        polarity = next(iter(polarities)) if len(polarities) == 1 else 0
        if not polarity or any(point.peak_source is None or point.peak_source.polarity != polarity
                               for point in original):
            failure = failure or NativeSupportConnectionFailure.ORIGINAL_PEAK_UNAVAILABLE
        if any(point.gradient_z < SPEC.gradient_z_minimum
                or max(point.tone_z, point.texture_z) < SPEC.tone_or_texture_z_minimum for point in original):
            failure = failure or NativeSupportConnectionFailure.ORIGINAL_SIGNAL_UNAVAILABLE
        groups = {group.primitive_id: group for group in measured.peak_source_groups}
        for point in original:
            if point.peak_source is None:
                continue
            group = groups.get(point.peak_source.group_id)
            if group is None or not group.complete:
                failure = failure or NativeSupportConnectionFailure.ORIGINAL_GROUP_UNAVAILABLE
            aliases = tuple(p.transition_id for p in inventory[point.trace_coordinate_px]
                            if p.physical_position_interval_px.contains(float(point.peak_source.source_coordinate_px)))
            if aliases != (point.transition_id,):
                failure = failure or NativeSupportConnectionFailure.ORIGINAL_PEAK_COMPETITION
        output.append(replace(request, polarity=polarity, preliminary_failure=failure))
    return tuple(output)


def _plans(source_id, source_extent, requests, measurements):
    by_query = {m.query.query_id: m.query for m in measurements}
    baseline = next(m.query for m in measurements if m.query.purpose == QueryPurpose.CROSS_BASELINE)
    plans = []
    intervals = _merge(interval for r in requests if r.preliminary_failure is None
                       for interval in r.trace_intervals_px)
    if not intervals:
        return ()
    # Both original windows observe the same requested rows. The complete
    # second-query peak inventory remains available for alias checks.
    for query_id in sorted(m.query.query_id for m in measurements
                           if m.query.purpose != QueryPurpose.CROSS_BASELINE):
        query = by_query[query_id]
        plans.append(NativeTraceBridgePlan(source_id, source_extent, query.boundary_axis,
            query_id, baseline.query_id, baseline.search_intervals_px[0], query.search_intervals_px[0],
            intervals, query.boundary_axis_scale_px_per_mm.maximum,
            query.trace_positions_px))
    return tuple(plans)


@dataclass
class _PreparedCandidates:
    request: NativeSupportConnectionRequest
    rows: tuple
    contexts: tuple
    failure: NativeSupportConnectionFailure | None
    conflicts: tuple[int, ...]
    interior_intervals_px: tuple[tuple[int, int], ...] = ()
    exterior_included: bool = True


def _metadata_retained_bound(requests):
    return 8192 + 1024 * len(requests) + 128 * sum(len(r.trace_intervals_px) for r in requests)


def _candidate_metadata_bound(requests, batch):
    rows = sum(len(s.peak_row_offsets) for s in batch.strips)
    return (4096 + 128 * (len(requests) + len(batch.strips)) + 64 * max(1, len(requests)) * rows,
            8192 + 128 * (len(requests) + len(batch.strips)))


def _candidate_preparation_bounds(requests, batch, measurements):
    indices = {p.original_query_id: i for i, p in enumerate(batch.plans)}
    total_peaks = sum(s.peak_row_offsets[-1] for s in batch.strips)
    request_rows = request_peaks = sites = maximum_sites = 0
    for request in requests:
        if request.preliminary_failure is not None:
            continue
        index = indices[request.query_id]
        plan = batch.plans[index]
        width = math.floor(plan.coordinate_interval_px.maximum) - math.ceil(plan.coordinate_interval_px.minimum) + 1
        count = sum(high-low for low, high in request.trace_intervals_px)
        request_rows += count
        sites += count * width
        maximum_sites = max(maximum_sites, count * width)
        for strip in batch.strips:
            if strip.plan_index != index:
                continue
            for low, high in request.trace_intervals_px:
                first, last = max(low, strip.trace_start_px), min(high, strip.trace_stop_px)
                if first < last:
                    request_peaks += (strip.peak_row_offsets[last-strip.trace_start_px]
                                      - strip.peak_row_offsets[first-strip.trace_start_px])
    metadata = sum(len(m.transitions) + len(m.peak_trace_sources) + len(m.peak_source_groups)
                   for m in measurements)
    visits = (4096 + 128 * (total_peaks + metadata + len(requests)) + 64 * sites
              + 128 * request_rows * max(1, len(batch.strips)))
    # Full decoded peaks are shared by all parents and released after proof.
    # Row candidate tuples hold references, not another copy of peak bodies.
    decoded_rows = sum(s.trace_stop_px - s.trace_start_px for s in batch.strips)
    retained = 8192 + 1024*total_peaks + 256*request_rows + 128*decoded_rows + 64*request_peaks + sites
    return visits, retained, retained + 20 * maximum_sites


def _decode_candidates(requests, measurements, batch, *, double_anchor=False):
    own_rows, peers = {}, {}
    selected_traces = (frozenset(trace for low, high in _merge(interval for r in requests
                        for interval in r.trace_intervals_px) for trace in range(low, high))
                       if double_anchor else None)
    for strip in batch.strips:
        for row in range(strip.trace_stop_px - strip.trace_start_px):
            trace = strip.trace_start_px + row
            if selected_traces is not None and trace not in selected_traces:
                continue
            peaks = peaks_at_row(strip, row)
            own_rows[strip.plan_index, trace] = peaks
            peers.setdefault(trace, []).extend(peaks)
    by_query = {m.query.query_id: m for m in measurements}
    baseline = next(m for m in measurements if m.query.purpose == QueryPurpose.CROSS_BASELINE)
    sources_by_trace = {s.trace_coordinate_px: s for s in baseline.peak_trace_sources}
    plan_indices = {p.original_query_id: i for i, p in enumerate(batch.plans)}
    output = []
    for request in requests:
        failure, conflicts = request.preliminary_failure, set()
        if failure is not None:
            output.append(_PreparedCandidates(request, (), (), failure, ()))
            continue
        index = plan_indices[request.query_id]
        measured = by_query[request.query_id]
        parent = request.original_observation
        own_raw_ids = set(parent.transition_ids)
        raw = {p.trace_coordinate_px: p for p in measured.transitions if p.transition_id in own_raw_ids}
        rows, contexts = [], []
        for low, high in request.trace_intervals_px:
            labels, credible, strips, _starts, sources = _bridge_context(
                batch, index, low, high, request.polarity)
            coordinate_start = strips[0].coordinate_start_px
            anchor_traces = ((low, high-1) if double_anchor else
                (parent.trace_coordinates_px[0] if low < parent.trace_coordinates_px[0]
                 else parent.trace_coordinates_px[-1],))
            anchor_columns = tuple(raw[t].peak_source.source_coordinate_px-coordinate_start for t in anchor_traces)
            context_index = len(contexts)
            contexts.append((low, coordinate_start, credible))
            if any(not 0 <= column < labels.shape[1] for column in anchor_columns):
                failure = failure or NativeSupportConnectionFailure.SOURCE_CONTEXT_UNAVAILABLE
                conflicts.update(anchor_traces)
                continue
            components = tuple(int(labels[t-low, column]) for t, column in zip(anchor_traces, anchor_columns, strict=True))
            component = components[0]
            if not component or any(other != component for other in components):
                failure = failure or NativeSupportConnectionFailure.DENSE_SIGNAL_UNAVAILABLE
                conflicts.update(anchor_traces)
                continue
            selected = labels == component
            if selected[:, 0].any() or selected[:, -1].any() or not selected.any(axis=1).all():
                failure = failure or NativeSupportConnectionFailure.DENSE_SIGNAL_UNAVAILABLE
                conflicts.update(anchor_traces)
            for trace in measured.query.trace_positions_px:
                if low <= trace < high and (sources.get(trace) is None
                        or sources.get(trace) != sources_by_trace.get(trace)):
                    failure = failure or NativeSupportConnectionFailure.SOURCE_CONTEXT_UNAVAILABLE
                    conflicts.add(trace)
            for trace in range(low, high):
                projection = parent.physical_line_region.project(float(trace))
                matches = tuple(peak for peak in own_rows[index, trace]
                    if 0 <= peak.source_coordinate_px-coordinate_start < labels.shape[1]
                    and int(labels[trace-low, peak.source_coordinate_px-coordinate_start]) == component
                    and peak.physical_position_interval_px.maximum >= projection.minimum-LINE_REGION_ARITHMETIC_EPSILON_PX
                    and peak.physical_position_interval_px.minimum <= projection.maximum+LINE_REGION_ARITHMETIC_EPSILON_PX)
                rows.append((trace, matches, context_index))
        output.append(_PreparedCandidates(request, tuple(rows), tuple(contexts), failure,
                                         tuple(sorted(conflicts))))
    return tuple(output), peers, own_rows


def _candidate_guard_bounds(prepared, peers):
    visits = 4096
    for item in prepared:
        if item.failure is not None:
            continue
        vertices = len(item.request.original_observation.physical_line_region.vertices)
        for trace, peaks, context_index in item.rows:
            credible = item.contexts[context_index][2]
            visits += 64 * (1 + len(peaks) * (credible.shape[1] + len(peers[trace]) + vertices + 32))
    return visits


def _guard_candidates(prepared, peers):
    result = []
    for item in prepared:
        failure, conflicts, rows = item.failure, set(item.conflicts), []
        if failure is not None:
            result.append(item)
            continue
        parent = item.request.original_observation
        for trace, peaks, context_index in item.rows:
            low, coordinate_start, credible = item.contexts[context_index]
            for peak in peaks:
                if not _unique_original_peak(peak, peers[trace], item.request.polarity):
                    failure = failure or NativeSupportConnectionFailure.DENSE_PEAK_COMPETITION
                    conflicts.add(trace)
                if not _dense_group_complete(credible[trace-low], peak.source_coordinate_px-coordinate_start,
                                             peak, coordinate_start):
                    failure = failure or NativeSupportConnectionFailure.DENSE_GROUP_UNAVAILABLE
                    conflicts.add(trace)
            projection = parent.physical_line_region.project(float(trace))
            compatible = _position_compatible_peaks(peaks, projection)
            if not compatible:
                failure = failure or NativeSupportConnectionFailure.DENSE_PEAK_UNAVAILABLE
                conflicts.add(trace)
            rows.append((trace, compatible, context_index))
        result.append(_PreparedCandidates(item.request, tuple(rows), item.contexts, failure,
                                         tuple(sorted(conflicts))))
    return tuple(result)


def _unique_original_peak(peak, inventory, polarity):
    aliases = tuple(p for p in inventory if p.physical_position_interval_px.contains(float(peak.source_coordinate_px)))
    return peak.polarity == polarity and len(aliases) == 1 and aliases[0] is peak


def _position_compatible_peaks(peaks, position):
    epsilon = LINE_REGION_ARITHMETIC_EPSILON_PX
    return tuple(peak for peak in peaks
                 if peak.physical_position_interval_px.maximum >= position.minimum-epsilon
                 and peak.physical_position_interval_px.minimum <= position.maximum+epsilon)


def _cut_group_rows(partial):
    """Request only incomplete groups that meet an original corridor edge."""
    targets = []
    for item in partial:
        conflicts = set(item.conflicts)
        rows = {}
        for trace, peaks, index in item.rows:
            if trace not in conflicts:
                continue
            low, start, mask = item.contexts[index]
            row = mask[trace-low]
            columns = tuple(peak.source_coordinate_px-start for peak in peaks)
            if any(0 <= column < row.size and row[column]
                   and (row[:column].all() or row[column+1:].all()) for column in columns):
                rows[trace] = (peaks, index)
        if rows and len(rows) == len(conflicts):
            targets.append((item, rows))
    return tuple(targets)


def _complete_group_candidates(targets, original, flank, own_rows, peers, baseline):
    """Expand only group visibility, keeping candidate identity and competition."""
    source_rows = {source.trace_coordinate_px: source for source in baseline.peak_trace_sources}
    if any(source_rows.get(source.trace_coordinate_px) != source
           for strip in flank.strips for source in strip.original_trace_sources):
        return ()
    rows = {}
    for strip in flank.strips:
        credible = decode_credible_mask(strip)
        for index, trace in enumerate(range(strip.trace_start_px, strip.trace_stop_px)):
            rows[trace] = (strip.coordinate_start_px, credible[index:index+1], peaks_at_row(strip, index))
    query_indices = {p.original_query_id: i for i, p in enumerate(original.plans)}
    result = []
    for item, traces in targets:
        query_index = query_indices[item.request.query_id]
        parent = item.request.original_observation
        for trace, (selected, index) in traces.items():
            full_start, full_credible, full_peaks = rows[trace]
            low, start, credible = item.contexts[index]
            column = start-full_start
            if not np.array_equal(credible[trace-low], full_credible[0, column:column+credible.shape[1]]):
                break
            position = parent.physical_line_region.project(float(trace))
            if _position_compatible_peaks(own_rows[query_index, trace], position) != _position_compatible_peaks(
                full_peaks, position
            ):
                break
            full_by_coordinate = {peak.source_coordinate_px: peak for peak in full_peaks}
            if not selected or any(
                not _unique_original_peak(peak, peers[trace], item.request.polarity)
                or (full := full_by_coordinate.get(peak.source_coordinate_px)) != peak
                or not _unique_original_peak(full, full_peaks, item.request.polarity)
                or not _dense_group_complete(full_credible[0], peak.source_coordinate_px-full_start, peak, full_start)
                for peak in selected
            ):
                break
        else:
            # Other rows already passed the original guard. No coordinates or
            # candidates change, and projection does not consume mask context.
            result.append(replace(item, failure=None, conflicts=()))
    return tuple(result)


def _physical_bounds(prepared, measurements):
    queries = {m.query.query_id: m.query for m in measurements}
    visits = retained = scratch = 0
    for item in prepared:
        if item.failure is not None:
            continue
        parent = item.request.original_observation
        count = len(parent.trace_coordinates_px) + len(item.rows)
        vertices = len(parent.physical_line_region.vertices)
        visits += physical_line_alternative_work_bound(vertices, tuple(len(p) for _, p, _ in item.rows))
        # Compile the final original-plus-dense polygon once. Exact integer
        # envelope sorting uses native half-pixel endpoints (bounded limbs).
        visits += 64 * (count + 1) * (vertices + 2 * count + 8)
        visits += 4096 + 1024 * count * max(1, (2 * count).bit_length())
        retained += (32768 + 1024 * count + 256 * len(item.request.parent_registered_trace_coordinates_px)
                     + 256 * len(queries[item.request.query_id].trace_positions_px))
        scratch = max(scratch, 16384 + 512 * (count + vertices))
    return visits, retained, scratch


def _finish_constraints(prepared, measurements, source_id, source_extent):
    queries = {m.query.query_id: m.query for m in measurements}
    raw = {m.query.query_id: {p.transition_id: p for p in m.transitions} for m in measurements}
    assessments = []
    for item in prepared:
        request, failure = item.request, item.failure
        conflicts = set(item.conflicts)
        constraint = None
        if failure is None:
            parent = request.original_observation
            rows = tuple((trace, tuple(p.physical_position_interval_px for p in peaks))
                         for trace, peaks, _ in item.rows)
            region, indices, _passes = propagate_physical_line_alternatives(parent.physical_line_region, rows)
            if region is None:
                failure = NativeSupportConnectionFailure.PHYSICAL_DOMAIN_UNAVAILABLE
            elif any(len(allowed) != 1 for allowed in indices):
                failure = NativeSupportConnectionFailure.PHYSICAL_ALTERNATIVES_UNRESOLVED
                conflicts.update(trace for (trace, _, _), allowed in zip(item.rows, indices, strict=True)
                                 if len(allowed) != 1)
            else:
                selected = tuple((trace, peaks[allowed[0]]) for (trace, peaks, _), allowed
                                 in zip(item.rows, indices, strict=True))
                original = {raw[request.query_id][identity].trace_coordinate_px: raw[request.query_id][identity]
                            for identity in parent.transition_ids}
                for trace, peak in selected:
                    old = original.get(trace)
                    if old is not None and (old.peak_source.source_coordinate_px != peak.source_coordinate_px
                            or old.polarity != peak.polarity
                            or old.physical_position_interval_px != peak.physical_position_interval_px):
                        failure = NativeSupportConnectionFailure.ORIGINAL_PEAK_UNAVAILABLE
                        conflicts.add(trace)
                if failure is None:
                    positions = dict(zip(parent.trace_coordinates_px, parent.trace_position_intervals_px, strict=True))
                    positions.update((trace, p.physical_position_interval_px) for trace, p in selected)
                    query = queries[request.query_id]
                    constraint = NativeSupportConnectionConstraint(
                        run_local_id('native-support-connection', source_id, request.observation_id,
                                     request.trace_intervals_px), parent, request.measurement_scope_id,
                        source_id, source_extent, query.boundary_axis, query.query_id,
                        query.trace_positions_px, request.parent_registered_trace_coordinates_px,
                        request.trace_intervals_px, tuple(sorted(positions)),
                        tuple(positions[t] for t in sorted(positions)),
                        tuple(p.source_coordinate_px for _, p in selected),
                        request.scope_interior_px, item.interior_intervals_px, item.exterior_included)
                    # These two caches have one source owner, before any
                    # member can borrow the proof. Never cold-compile per fit.
                    try:
                        constraint.physical_line_region
                    except ValueError:
                        failure = NativeSupportConnectionFailure.PHYSICAL_DOMAIN_UNAVAILABLE
                        constraint = None
                    if constraint is not None:
                        constraint.protection_trace_intervals_px
        assessments.append(NativeSupportConnectionAssessment(request.observation_id, failure,
                                                              tuple(sorted(conflicts)), constraint))
    return tuple(assessments)


def _consumer_reservation(collection, assessments, state_counts=None):
    """Capacity for compact whole-span consumption by every shared member.

    No placement may use this reservation for a partial span. The output
    owner checks the whole member set before attaching any connections.
    32 sequence by 32 Cross vertices bound each member's 1024 states.
    Existing output costs remain owned by their original output plan.
    """
    by_id = {a.observation_id: a.constraint for a in assessments if a.constraint is not None}
    visits = 0
    for frame, assessment in enumerate(collection.assessments):
        for index in assessment.enclosing_member_indices:
            fit = assessment.member_fits[index]
            connections = tuple(by_id[b.observation_id] for b in fit.direct_bindings
                                if b.observation_id in by_id)
            if connections:
                critical = sum(len(c.protection_trace_intervals_px) for c in connections)
                vertices = sum(len(c.physical_line_region.vertices) for c in connections)
                rows = sum(len(c.trace_coordinates_px) + len(c.query_trace_coordinates_px)
                           for c in connections)
                states = 1024 if state_counts is None else state_counts[frame][index]
                visits += states * (256 * (critical + 16) + 128 * vertices) + 8192 * (rows + 1)
                pair = fit.enclosing_support_pair
                measured = (len(pair.top_trace_coordinates_px), len(pair.bottom_trace_coordinates_px))
                carried_vertices = sum(len(domain.physical_line_region.vertices)
                    for binding in fit.direct_bindings for domain in (
                        binding.coarse_native_constraint or binding.native_continuity_constraint,
                    ) if domain is not None)
                # Check both proposed restrictions together and each one on its
                # own, including the unmodified opposite side on each attempt.
                visits += 3 * (4096 + 512 * (vertices + carried_vertices)
                    + 128 * sum((2 * traces + 5) ** 2 for traces in measured))
    return visits


def remaining_exterior_value_visits(remaining, support, collection, projections, frame_indices):
    """Release only the unused whole-output state allowance after materialization."""
    if support is None or not support.work.consumer_reservation_value_visit_bound:
        return remaining
    accounting = 4096 + 128 * (len(projections) + len(support.assessments) + len(support.interior_assessments))
    if remaining < accounting:
        return remaining
    state_counts = tuple(tuple(len(projections[index].frame_states[0])
                               if projections[index].projected_frame_ordinals == (ordinal,) else 1024
                               for index in indices)
                         for ordinal, indices in enumerate(frame_indices, 1))
    if (tuple(map(len, state_counts)) != tuple(len(assessment.member_fits) for assessment in collection.assessments)
            or any(not 0 < count <= 1024 for counts in state_counts for count in counts)):
        raise ValueError('support reservation lost its complete original member or state bounds')
    used = (_consumer_reservation(collection, support.assessments, state_counts)
            + 2 * _consumer_reservation(collection, support.interior_assessments, state_counts))
    if used > support.work.consumer_reservation_value_visit_bound:
        raise ValueError('materialized support consumption exceeded its original reservation')
    return remaining - accounting + support.work.consumer_reservation_value_visit_bound - used


def _run_support_connections(collection, measurements, source_id, source_extent, budget, measure):
    maximum_requests = 2 * sum(len(a.member_fits) for a in collection.assessments)
    metadata, planning, planning_peak = _planning_bounds(collection, measurements, maximum_requests)
    if metadata > budget.maximum_value_visits or planning_peak > budget.remaining_temporary_bytes:
        return NativeSupportConnectionEvidence(source_id, source_extent, budget, measurements, (), None, (),
            NativeSupportConnectionWork(bound_exceeded=True), False, False, False)
    requests = _original_requests(collection, measurements)
    _, planning, planning_peak = _planning_bounds(collection, measurements, len(requests))
    base_retained = _metadata_retained_bound(requests)
    batch = flank_batch = None
    planning_done = candidates_done = physical_done = False
    spent_planning, spent_measurement, spent_candidate, spent_physical = metadata, 0, 0, 0
    pixels = reserve = 0
    peak, retained = max(planning_peak, base_retained), base_retained

    def result(failure=None, assessments=None):
        outcomes = assessments if assessments is not None else tuple(
            NativeSupportConnectionAssessment(r.observation_id, r.preliminary_failure or failure, (), None)
            for r in requests)
        return NativeSupportConnectionEvidence(source_id, source_extent, budget, measurements, requests,
            batch, outcomes, NativeSupportConnectionWork(spent_planning, spent_measurement, spent_candidate,
                spent_physical, reserve, pixels, retained, peak,
                failure in (NativeSupportConnectionFailure.PLANNING_BOUND_EXCEEDED,
                    NativeSupportConnectionFailure.MEASUREMENT_BOUND_EXCEEDED,
                    NativeSupportConnectionFailure.PROOF_BOUND_EXCEEDED)),
            planning_done, candidates_done, physical_done, flank_batch)

    if planning > budget.maximum_value_visits or planning_peak > budget.remaining_temporary_bytes:
        return result(NativeSupportConnectionFailure.PLANNING_BOUND_EXCEEDED)
    requests = _prepare_origins(requests, measurements, source_extent)
    spent_planning, planning_done = planning, True
    try:
        plans = _plans(source_id, source_extent, requests, measurements)
    except ValueError:
        requests = tuple(replace(r, preliminary_failure=r.preliminary_failure
            or NativeSupportConnectionFailure.SOURCE_CONTEXT_UNAVAILABLE) for r in requests)
        return result(NativeSupportConnectionFailure.SOURCE_CONTEXT_UNAVAILABLE)
    if not plans:
        return result(NativeSupportConnectionFailure.REGISTERED_NEIGHBOUR_UNAVAILABLE)
    preflight = native_trace_bridge_preflight_value_visit_bound(plans)
    if (spent_planning + preflight > budget.maximum_value_visits
            or retained > budget.remaining_temporary_bytes):
        return result(NativeSupportConnectionFailure.MEASUREMENT_BOUND_EXCEEDED)
    batch = measure(plans, budget.maximum_value_visits-spent_planning,
                    budget.remaining_temporary_bytes-retained)
    spent_measurement = batch.preflight_value_visit_bound + batch.completed_value_visit_bound
    pixels = batch.pixel_query_count
    peak = max(peak, retained + batch.peak_temporary_bytes)
    retained += batch.retained_bytes
    if batch.bound_exceeded:
        return result(NativeSupportConnectionFailure.MEASUREMENT_BOUND_EXCEEDED)

    def admits(visits, extra_peak):
        return (spent_planning + spent_measurement + spent_candidate + spent_physical + pixels + visits
                    <= budget.maximum_value_visits
                and extra_peak <= budget.remaining_temporary_bytes)

    meta_visits, meta_bytes = _candidate_metadata_bound(requests, batch)
    if not admits(meta_visits, retained + meta_bytes):
        return result(NativeSupportConnectionFailure.PROOF_BOUND_EXCEEDED)
    spent_candidate += meta_visits
    peak = max(peak, retained + meta_bytes)
    visits, candidate_retained, candidate_peak = _candidate_preparation_bounds(requests, batch, measurements)
    if not admits(visits, retained + candidate_peak):
        return result(NativeSupportConnectionFailure.PROOF_BOUND_EXCEEDED)
    spent_candidate += visits
    peak = max(peak, retained + candidate_peak)
    candidates, peers, own_rows = _decode_candidates(requests, measurements, batch)
    candidates_done = True
    guards = _candidate_guard_bounds(candidates, peers)
    if not admits(guards, retained + candidate_retained):
        return result(NativeSupportConnectionFailure.PROOF_BOUND_EXCEEDED)
    spent_candidate += guards
    candidates = _guard_candidates(candidates, peers)
    visits, proof_retained, proof_scratch = _physical_bounds(candidates, measurements)
    if not admits(visits, retained + candidate_retained + proof_retained + proof_scratch):
        return result(NativeSupportConnectionFailure.PROOF_BOUND_EXCEEDED)
    spent_physical = visits
    peak = max(peak, retained + candidate_retained + proof_retained + proof_scratch)
    assessments = _finish_constraints(candidates, measurements, source_id, source_extent)
    physical_done = True
    reservation = _consumer_reservation(collection, assessments)
    if not admits(reservation, retained + proof_retained):
        return result(NativeSupportConnectionFailure.PROOF_BOUND_EXCEEDED)
    reserve = reservation
    retained += sum(a.constraint.retained_byte_bound for a in assessments if a.constraint is not None)
    peak = max(peak, retained)

    # The original full proof and its consumer allocation are already paid.
    # An optional flank recovery cannot steal that allocation from any parent.
    partial = tuple(item for item in candidates if item.failure == NativeSupportConnectionFailure.DENSE_GROUP_UNAVAILABLE)
    if not partial:
        return result(assessments=assessments)
    conflict_count = sum(len(item.conflicts) for item in partial)
    member_rows = sum(len(item.rows) for item in partial)
    max_width = max(s.coordinate_stop_px-s.coordinate_start_px for s in batch.strips)
    selection_bytes = 8192 + 1024*conflict_count
    live = retained + candidate_retained + selection_bytes
    selection_metadata = 4096 + 64*member_rows
    if not admits(reserve + selection_metadata, live):
        return result(assessments=assessments)
    spent_candidate += selection_metadata
    peak = max(peak, live)
    possible_peak_count = 0
    for item in partial:
        conflicting = set(item.conflicts)
        possible_peak_count += sum(len(peaks) for trace, peaks, _ in item.rows if trace in conflicting)
    selection_visits = 8192 + 128*member_rows + 64*max_width*possible_peak_count
    if not admits(reserve + selection_visits, live):
        return result(assessments=assessments)
    spent_candidate += selection_visits
    targets = _cut_group_rows(partial)
    if not targets:
        return result(assessments=assessments)
    traces = _merge((trace, trace+1) for _, rows in targets for trace in rows)
    baseline = next(m for m in measurements if m.query.purpose == QueryPurpose.CROSS_BASELINE)
    first = batch.plans[0]
    low, high = native_trace_bridge_normalization_domain(source_extent, first.boundary_axis,
        first.normalization_interval_px, first.coordinate_scale_px_per_mm)
    flank_plans = (replace(first, original_query_id=baseline.query.query_id,
        coordinate_interval_px=FiniteInterval(float(low), float(high-1)), trace_intervals_px=traces,
        original_trace_coordinates_px=baseline.query.trace_positions_px),)
    preflight = native_trace_bridge_preflight_value_visit_bound(flank_plans)
    if not admits(reserve + preflight, live):
        return result(assessments=assessments)
    remaining = budget.maximum_value_visits-spent_planning-spent_measurement-spent_candidate-spent_physical-pixels-reserve
    flank_batch = measure(flank_plans, remaining, budget.remaining_temporary_bytes-live)
    spent_measurement += flank_batch.preflight_value_visit_bound + flank_batch.completed_value_visit_bound
    pixels += flank_batch.pixel_query_count
    peak = max(peak, live + flank_batch.peak_temporary_bytes)
    retained += flank_batch.retained_bytes
    if flank_batch.bound_exceeded:
        return result(assessments=assessments)
    live += flank_batch.retained_bytes

    row_count = sum(stop-start for start, stop in traces)
    peak_count = sum(strip.peak_row_offsets[-1] for strip in flank_batch.strips)
    selected_peaks = sum(1+len(peaks) for _, rows in targets for peaks, _ in rows.values())
    extra_bytes = (8192 + 1024*peak_count + 128*len(baseline.peak_trace_sources)
                   + (4096 + 8*(high-low))*(row_count+1))
    extra_visits = 4096 + 256*selected_peaks*(high-low) + 1024*peak_count
    if not admits(reserve + extra_visits, live + extra_bytes):
        return result(assessments=assessments)
    spent_candidate += extra_visits
    peak = max(peak, live + extra_bytes)
    repaired = _complete_group_candidates(targets, batch, flank_batch, own_rows, peers, baseline)
    visits, extra_proof, scratch = _physical_bounds(repaired, measurements)
    proof_peak = live + extra_bytes + extra_proof + scratch
    if not admits(reserve + visits, proof_peak):
        return result(assessments=assessments)
    spent_physical += visits
    peak = max(peak, proof_peak)
    updates = {item.observation_id: item for item in _finish_constraints(repaired, measurements, source_id, source_extent)
               if item.constraint is not None}
    if not updates:
        return result(assessments=assessments)
    recovered = tuple(updates.get(item.observation_id, item) for item in assessments)
    new_reserve = _consumer_reservation(collection, recovered)
    if admits(new_reserve, proof_peak):
        reserve = new_reserve
        retained += sum(item.constraint.retained_byte_bound for item in updates.values())
        peak = max(peak, retained)
        assessments = recovered
    return result(assessments=assessments)


def native_support_connections_applicable(prepared, collection):
    from .template_photo_frame_collection import PhotoFrameInterpretationScope
    return (collection.complete and collection.interpretation_scope == PhotoFrameInterpretationScope.RESOLVED_PHASE
        and any(a.enclosing_member_indices for a in collection.assessments)
        and sum(m.query.purpose in (QueryPurpose.CROSS_BASELINE, QueryPurpose.TOP_CORRIDOR,
                                  QueryPurpose.BOTTOM_CORRIDOR) for m in prepared.measurement_sets) == 3)


@dataclass(frozen=True, slots=True)
class _RecordedBridgeInput:
    plans: tuple[NativeTraceBridgePlan, ...]
    strips: tuple


@dataclass(frozen=True, slots=True)
class _ProvenSupportRow:
    source_coordinate_px: int
    physical_position_interval_px: FiniteInterval
    polarity: int


def _unmeasured_traces(requested, measured):
    """Subtract existing half-open rows without constructing a second raster."""
    missing = []
    for low, high in requested:
        for start, stop in measured:
            if stop <= low:
                continue
            if start >= high:
                break
            if start > low:
                missing.append((low, start))
            low = max(low, stop)
            if low >= high:
                break
        if low < high:
            missing.append((low, high))
    return tuple(missing)


def _combine_interior_candidates(prepared, original):
    supported = {}
    for item in prepared:
        if item.failure is None:
            supported.setdefault(item.request.observation_id, []).append(item)
    combined = []
    for identity, pieces in supported.items():
        request = pieces[0].request
        base = original.get(identity)
        rows = {}
        if base is not None:
            positions = dict(zip(base.trace_coordinates_px, base.trace_position_intervals_px, strict=True))
            covered = (trace for low, high in base.trace_intervals_px for trace in range(low, high))
            rows.update((trace, (_ProvenSupportRow(coordinate, positions[trace], request.polarity),))
                        for trace, coordinate in zip(covered, base.dense_peak_source_coordinates_px, strict=True))
        for piece in pieces:
            for trace, peaks, _ in piece.rows:
                previous = rows.get(trace)
                if previous is not None:
                    measured = {(p.source_coordinate_px, p.physical_position_interval_px) for p in peaks}
                    peaks = tuple(p for p in previous if (p.source_coordinate_px, p.physical_position_interval_px) in measured)
                rows[trace] = peaks
        interior = tuple(piece.request.trace_intervals_px[0] for piece in pieces)
        complete = _merge((*(base.trace_intervals_px if base is not None else ()), *interior))
        combined.append(_PreparedCandidates(replace(request, trace_intervals_px=complete),
            tuple((trace, rows[trace], 0) for trace in sorted(rows)), (), None, (), interior, base is not None))
    return tuple(combined)


def _interior_support_requests(requests, measured):
    selected = []
    for request in requests:
        parent_traces = request.original_observation.trace_coordinates_px
        if request.preliminary_failure is not None or len(parent_traces) < 3:
            continue
        first = (parent_traces[0], parent_traces[1]+1)
        last = (parent_traces[-2], parent_traces[-1]+1)
        for low, high in registered_interior_intervals(parent_traces, request.scope_interior_px):
            # Extra interior legs use only already paid rows in the original
            # paired corridors. New pixel reads retain the two end obligations.
            if ((low, high) in (first, last)
                    or any(start <= low and high <= stop for start, stop in measured)):
                selected.append(replace(request, trace_intervals_px=((low, high),)))
    return tuple(selected)


def _run_interior_support(evidence, collection, measure):
    if not evidence.physical_proof_completed or evidence.work.bound_exceeded or evidence.batch is None:
        return evidence
    original = evidence.batch
    work = evidence.work
    budget = evidence.budget
    retained, peak = work.retained_bytes, work.peak_temporary_bytes
    planned = measured = visits = physical = pixels = reserve = 0
    supplement = None

    from .native_dark_carrier import minimum_dark_carrier_visits
    available = budget.maximum_value_visits
    required = minimum_dark_carrier_visits(collection)
    if required <= available - work.source_visit_bound:
        available -= required

    def fits(value_visits, peak_bytes):
        return (work.source_visit_bound
                + planned + measured + visits + physical + pixels + value_visits <= available
                and peak_bytes <= budget.remaining_temporary_bytes)

    def settled(assessments=()):
        return replace(evidence, interior_batch=supplement, interior_assessments=assessments,
            work=replace(work, planning_value_visit_bound=work.planning_value_visit_bound+planned,
                measurement_value_visit_bound=work.measurement_value_visit_bound+measured,
                candidate_value_visit_bound=work.candidate_value_visit_bound+visits,
                physical_value_visit_bound=work.physical_value_visit_bound+physical,
                consumer_reservation_value_visit_bound=work.consumer_reservation_value_visit_bound+reserve,
                pixel_query_count=work.pixel_query_count+pixels, retained_bytes=retained, peak_temporary_bytes=peak))

    old_ranges = original.plans[0].trace_intervals_px
    if any(plan.trace_intervals_px != old_ranges for plan in original.plans):
        raise ValueError('interior evidence requires the same row coverage in both original corridors')
    parent_sample_count = sum(len(r.original_observation.trace_coordinates_px) for r in evidence.requests)
    planner_visits = 8192 + 256 * parent_sample_count * (len(old_ranges) + 4)
    planner_bytes = 8192 + 1024 * parent_sample_count + 128 * len(old_ranges)
    if not fits(planner_visits, retained+planner_bytes):
        return evidence
    planned = planner_visits
    peak = max(peak, retained+planner_bytes)
    requests = _interior_support_requests(evidence.requests, old_ranges)
    if not requests:
        return settled()
    needed = _merge(i for r in requests for i in r.trace_intervals_px)
    missing = _unmeasured_traces(needed, old_ranges)
    if missing:
        plans = tuple(replace(plan, trace_intervals_px=missing) for plan in original.plans)
        preflight = native_trace_bridge_preflight_value_visit_bound(plans)
        live = retained+planner_bytes
        if not fits(preflight, live):
            return settled()
        remaining = available - work.source_visit_bound - planned
        supplement = measure(plans, remaining, budget.remaining_temporary_bytes-live)
        measured = supplement.preflight_value_visit_bound+supplement.completed_value_visit_bound
        pixels = supplement.pixel_query_count
        peak = max(peak, live+supplement.peak_temporary_bytes)
        retained += supplement.retained_bytes
        if supplement.bound_exceeded:
            return settled()
    inventory = _RecordedBridgeInput(original.plans,
        original.strips if supplement is None else (*original.strips, *supplement.strips))
    metadata, scratch = _candidate_metadata_bound(requests, inventory)
    if not fits(metadata, retained+planner_bytes+scratch):
        return settled()
    visits = metadata
    peak = max(peak, retained+planner_bytes+scratch)
    candidate_visits, live_bound, candidate_peak = _candidate_preparation_bounds(requests, inventory, evidence.measurements)
    if not fits(candidate_visits, retained+planner_bytes+candidate_peak):
        return settled()
    visits += candidate_visits
    peak = max(peak, retained+planner_bytes+candidate_peak)
    candidates, peers, _ = _decode_candidates(requests, evidence.measurements, inventory, double_anchor=True)
    ready_bound = _candidate_guard_bounds(candidates, peers)
    # Combining proved legs revisits their rows, including original exterior
    # rows. Preserve every original interval when two legs meet at an anchor.
    original_constraints = {a.observation_id: a.constraint for a in evidence.assessments if a.constraint is not None}
    old_rows = sum(len(c.dense_peak_source_coordinates_px) for c in original_constraints.values())
    new_rows = sum(len(c.rows) for c in candidates)
    merge_bound = 8192 + 128 * (old_rows + new_rows + 1) * (old_rows+new_rows+1).bit_length()
    merge_bytes = 8192 + 512 * (old_rows+new_rows+1)
    live = retained+planner_bytes+live_bound+merge_bytes
    if not fits(ready_bound+merge_bound, live):
        return settled()
    visits += ready_bound+merge_bound
    peak = max(peak, live)
    guarded = _guard_candidates(candidates, peers)
    combined = _combine_interior_candidates(guarded, original_constraints)
    proof_visits, proof_bytes, proof_scratch = _physical_bounds(combined, evidence.measurements)
    if not fits(proof_visits, live+proof_bytes+proof_scratch):
        return settled()
    physical = proof_visits
    peak = max(peak, live+proof_bytes+proof_scratch)
    outcomes = tuple(a for a in _finish_constraints(combined, evidence.measurements, evidence.source_id, evidence.source_extent)
                     if a.constraint is not None)
    # A confirmed segment cannot disappear from a refined output. If the
    # original and additional raw ledgers do not all fit a physical parent,
    # this optional source pass confers no new coordinate or output authority.
    if len(outcomes) != len(combined):
        return settled()
    reservation = 2*_consumer_reservation(collection, outcomes)
    if not fits(reservation, live+proof_bytes):
        return settled()
    reserve = reservation
    retained += sum(a.constraint.retained_byte_bound for a in outcomes)
    peak = max(peak, retained)
    return settled(outcomes)


def _run_complete_support_connections(collection, measurements, source_id, source_extent, budget, measure):
    evidence = _run_support_connections(collection, measurements, source_id, source_extent, budget, measure)
    return _run_interior_support(evidence, collection, measure)


def prepare_native_support_connections(field, prepared, collection, *, additional_retained_temporary_bytes=0):
    if not native_support_connections_applicable(prepared, collection):
        return None
    measurements = tuple(m for m in prepared.measurement_sets if m.query.purpose in (
        QueryPurpose.CROSS_BASELINE, QueryPurpose.TOP_CORRIDOR, QueryPurpose.BOTTOM_CORRIDOR))
    budget = native_support_connection_budget(prepared, collection,
        additional_retained_temporary_bytes=additional_retained_temporary_bytes)
    return _run_complete_support_connections(collection, measurements, field.source_id, field.source_extent, budget,
        lambda plans, visits, memory: measure_native_trace_bridges(field, plans,
            maximum_pixel_queries=visits, maximum_temporary_bytes=memory))


def validate_native_support_connection_replay(evidence, prepared, collection, *,
                                            additional_retained_temporary_bytes=0):
    if not isinstance(evidence, NativeSupportConnectionEvidence):
        raise ValueError('support replay requires its typed source evidence')
    measurements = tuple(m for m in prepared.measurement_sets if m.query.purpose in (
        QueryPurpose.CROSS_BASELINE, QueryPurpose.TOP_CORRIDOR, QueryPurpose.BOTTOM_CORRIDOR))
    if (not native_support_connections_applicable(prepared, collection)
            or evidence.measurements != measurements
            or evidence.source_extent != prepared.phase_input.source_domain.source_extent
            or any(source.source_id != evidence.source_id or source.source_extent != evidence.source_extent
                   for m in measurements for source in m.peak_trace_sources)):
        raise ValueError('support replay borrowed another source, query or interpretation')
    budget = native_support_connection_budget(prepared, collection,
        additional_retained_temporary_bytes=additional_retained_temporary_bytes)
    if budget != evidence.budget:
        raise ValueError('support replay changed the remaining original source budget')
    replay_native_support_connection_evidence(evidence, collection)


def replay_native_support_connection_evidence(evidence, collection):
    """Ordinary reports replay complete captured facts; no pixel reads."""
    from .native_trace_bridge_measurement import _prepare, validate_native_trace_bridge_batch
    from .template_photo_frame_collection import PhotoFrameInterpretationScope
    from ...run_local_identity import source_identity_scope
    if (not isinstance(evidence, NativeSupportConnectionEvidence) or not collection.complete
            or collection.interpretation_scope != PhotoFrameInterpretationScope.RESOLVED_PHASE
            or not any(a.enclosing_member_indices for a in collection.assessments)
            or evidence.budget.maximum_temporary_bytes != collection.budget.maximum_temporary_bytes
            or evidence.budget.maximum_value_visits > 128 * evidence.source_extent.width * evidence.source_extent.height
            or evidence.source_extent != collection.frame_scopes[0].domain.source_extent
            or evidence.budget.prior_retained_byte_bound < collection.live_retained_byte_bound):
        raise ValueError('support replay changed its source pool or physical member universe')
    def measured(plans, visits, memory):
        batch = next((candidate for candidate in (evidence.batch, evidence.flank_batch, evidence.interior_batch)
                      if candidate is not None and candidate.plans == plans), None)
        if (batch is None or batch.plans != plans or batch.response_source_plans is not None
                or any((p.source_id, p.source_extent) != (evidence.source_id, evidence.source_extent) for p in plans)):
            raise ValueError('support replay changed its complete measured source plans')
        validate_native_trace_bridge_batch(batch)
        _groups, pixels, values, _mask, peak, _metadata, fits = _prepare(plans, memory)
        admitted = fits and peak <= memory and pixels + values + batch.preflight_value_visit_bound <= visits
        if (batch.bound_exceeded != (not admitted) or batch.required_peak_temporary_bytes != peak
                or batch.required_pixel_query_count != pixels or batch.required_value_visit_bound != values
                or batch.preflight_value_visit_bound > visits or batch.peak_temporary_bytes > memory):
            raise ValueError('support replay borrowed another bridge allocation')
        return batch
    keys = tuple(('native-support-connection', (a.constraint.source_id, a.observation_id,
        a.constraint.trace_intervals_px), a.constraint.connection_id)
        for a in (*evidence.assessments, *evidence.interior_assessments) if a.constraint is not None)
    with source_identity_scope(registered_keys=keys):
        expected = _run_complete_support_connections(collection, evidence.measurements, evidence.source_id,
            evidence.source_extent, evidence.budget, measured)
    if expected != evidence:
        raise ValueError('support connection replay changed its complete measurement/proof ledger')
