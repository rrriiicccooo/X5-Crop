"""Bounded native associations over the complete registered signed raw sets."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, replace
import math

from ...domain import EvidenceState, ObservationId, PositiveInterval
from .line_observations import TransitionRegionMeasurementBasis
from .measurement_model import transition_background_preference_side
from .model import PHOTO_BOUNDARY_MEASUREMENT_SPEC, QueryPurpose, SPATIAL_SUPPORT_REGION_COUNT
from .measurement_points import TransitionPoint
from .observation_types import BasicAxisProfile, BoundaryEdgeMeasurementBasis
from .observations import build_sequence_edge_observations
from .profile_adapters import sequence_profile_from_regions
from .robust_line_fit import physical_line_region
from .sequence_polarity_model import (
    SequencePolarityEdgeAssessment, SequencePolarityEdgeFailure,
    SequencePolarityProof, SequencePolarityQueryProof, SequencePolarityRegionAssessment,
    SequencePolarityRegionFailure, SequencePolarityState, SequencePolarityView, SequencePolarityWork, SequencePolaritySource,
)
from .sequence_raw_groups import (
    apply_sequence_raw_identity_groups, sequence_raw_identity_groups,
    sequence_raw_identity_temporary_bytes, sequence_raw_identity_work_bound,
)
from .trace_support import source_spanning_continuous_trace_support
from .coherent_sequence_roles import coherent_role_projection_bounds, project_coherent_sequence_roles
from .coherent_exterior_flanks import (
    measure_pairs, planned_pairs, planning_work, verify_opposite_proposals, work_bounds,
)
from .transition_tracking import _coordinate_window, _track_transition_regions


class SequencePolarityBudgetExceeded(RuntimeError):
    pass


@dataclass(frozen=True)
class SequencePolarityAugmentation:
    proof: SequencePolarityProof
    side_regions: tuple
    sequence_profile: BasicAxisProfile
    sequence_edges: tuple


class _Budget:
    def __init__(self, maximum_value_visits, maximum_temporary_bytes, persistent_input_bytes):
        if any(type(value) is not int or value < 0 for value in (
                maximum_value_visits, maximum_temporary_bytes, persistent_input_bytes)):
            raise ValueError("native polarity association requires strict shared source limits")
        self.maximum_value_visits = maximum_value_visits
        self.maximum_temporary_bytes = maximum_temporary_bytes
        self.persistent_input_bytes = persistent_input_bytes
        self.counts = Counter()
        self.bucket = 'planning'
        self.peak = 0

    @property
    def visits(self):
        return sum(self.counts.values())

    def preflight_work(self, bound):
        if type(bound) is not int or bound < 0:
            raise ValueError("native polarity work bound must be nonnegative")
        if self.visits + bound > self.maximum_value_visits:
            raise SequencePolarityBudgetExceeded(f'{self.bucket} work exceeds the remaining source allowance')

    def charge(self, bound):
        self.preflight_work(bound)
        self.counts[self.bucket] += bound

    def reserve(self, own_bytes):
        if type(own_bytes) is not int or own_bytes < 0:
            raise ValueError("native polarity bytes must be nonnegative")
        if self.persistent_input_bytes + own_bytes > self.maximum_temporary_bytes:
            raise SequencePolarityBudgetExceeded(f'{self.bucket} storage exceeds the remaining source allowance')
        self.peak = max(self.peak, own_bytes)


def _planning_pair_windows(measurement, scale):
    """Count every original indexed link opportunity without tracking a line."""
    spec = PHOTO_BOUNDARY_MEASUREMENT_SPEC
    lattice = measurement.query.trace_positions_px
    ordinals = {trace:index for index,trace in enumerate(lattice)}
    rows = {-1:[[] for _ in lattice], 1:[[] for _ in lattice]}
    for raw in measurement.transitions:
        if raw.trace_coordinate_px not in ordinals:
            raise ValueError("native polarity input left its original trace lattice")
        if raw.polarity in rows:
            rows[raw.polarity][ordinals[raw.trace_coordinate_px]].append(
                TransitionPoint(raw,float(raw.trace_coordinate_px),raw.coordinate_px))
    pairs = 0
    slope = math.tan(math.radians(spec.maximum_measurable_line_angle_degrees))
    connection = spec.line_connection_allowance_px(scale.maximum)
    counts = {}
    for polarity, block in rows.items():
        for row in block:
            row.sort(key=lambda point:point.coordinate)
        counts[polarity] = [len(row) for row in block]
        for index,current in enumerate(block):
            for previous in range(max(0,index-spec.maximum_missing_lattice_steps-1),index):
                distance = abs(float(lattice[index])-float(lattice[previous]))*slope+connection+1.0e-12
                pairs += sum(len(_coordinate_window(current,point.coordinate,distance)) for point in block[previous])
    return counts, pairs


def _metadata_bounds(plans, original_regions, baseline_edges):
    """Use complete per-trace counts, never a selected edge or raw prefix."""
    work = 4096
    storage = 4096 + 4096*len(baseline_edges)
    for measurement, _partitions, pairs in plans:
        p, t = len(measurement.transitions), len(measurement.query.trace_positions_px)
        # Whole raw sorting, all candidate-window pair opportunities, maximum
        # coverage, all discarded regions, and complete physical clipping.
        work += (256 * pairs * max(1,p.bit_length()) + 512 * p * (t+1)**2
                 + 512 * (p+t+1) * max(1,p.bit_length()))
        # At most two endpoint cells per original point can describe a
        # distinct maximum-coverage membership; their raw references are
        # bounded by 2 P T. Both signed partitions together contain <= P.
        storage += 1024 + 384*p + 2*p*(2048 + 256*t + 64*(2*t+4)) + 256*t
    work += 128 * sum(len(region.transition_ids) + 1 for region in original_regions)
    return work, storage


def _numerical_bounds(regions):
    evaluations = PHOTO_BOUNDARY_MEASUREMENT_SPEC.robust_fit_maximum_evaluations
    work, scratch = 0, 0
    for region in regions:
        n = len(region.transition_ids)
        # The existing two-parameter Huber owner can make at most two kernel
        # requests for one run, including its original recovery. No new
        # optimizer, evaluation cap or cache capacity is introduced.
        work += 4096 + 2*(evaluations+1)*(1024+256*n) + 1024*n*n
        scratch = max(scratch, 8192 + 4096*n + 64*n*n)
    retained = sum(4096 + 256*len(region.transition_ids) for region in regions)
    return work, retained + scratch


def prepare_sequence_polarity_views(
    measurement_sets, original_regions, baseline_profile, baseline_edges, *,
    reference_trace_px: float, boundary_axis_scale_px_per_mm: PositiveInterval,
    maximum_value_visits: int, maximum_temporary_bytes: int, persistent_input_bytes: int,
    normalization_baseline=None, field=None, exterior_texture_replay=None,
) -> SequencePolarityAugmentation:
    """Add complete strong raw families while preserving every baseline edge.

    Original mixed observations and their full geometry remain registered.
    Additional views never enter the old family-merging pass and cannot
    replace an old protection by a more favorable fit.
    """
    if (not isinstance(measurement_sets, tuple) or not isinstance(original_regions, tuple)
            or not isinstance(baseline_profile, BasicAxisProfile) or not isinstance(baseline_edges, tuple)
            or any(item.query.purpose != QueryPurpose.SEQUENCE_ANCHOR_WINDOW for item in measurement_sets)):
        raise ValueError("native polarity views require complete registered Sequence inputs")
    query_ids = tuple(item.query.query_id for item in measurement_sets)
    if len(set(query_ids)) != len(query_ids):
        raise ValueError("native polarity association repeated a registered query")
    budget = _Budget(maximum_value_visits, maximum_temporary_bytes, persistent_input_bytes)
    p = sum(len(item.transitions) for item in measurement_sets)
    q, t = len(measurement_sets), sum(len(item.query.trace_positions_px) for item in measurement_sets)
    query_proofs = []
    new_regions = []
    new_runs = []
    new_edges = []
    edge_assessments = []
    raw_groups = ()
    coherent_roles = None
    exterior_pairs = ()
    metadata_bound = numerical_bound = retained = fit_attempts = 0
    metadata_reserved = numerical_requested = numerical_reserved = numerical_completed = False
    state, failure = SequencePolarityState.COMPLETE, None
    raw_by_id = {}

    try:
        if any(item.state != EvidenceState.SUPPORTED or not item.coverage.complete for item in measurement_sets):
            state, failure = SequencePolarityState.SOURCE_UNAVAILABLE, 'original registered Sequence measurement is incomplete'
        elif measurement_sets:
            planning_bound = 128 + 512*(p+q+t)*max(1,p.bit_length())
            budget.preflight_work(planning_bound)
            budget.reserve(4096 + 512*(p+q+t))
            budget.charge(planning_bound)
            plans = []
            for measurement in measurement_sets:
                counts,pairs = _planning_pair_windows(measurement,boundary_axis_scale_px_per_mm)
                plans.append((measurement,counts,pairs))
            metadata_bound, metadata_bytes = _metadata_bounds(plans, original_regions, baseline_edges)
            budget.bucket = 'metadata'
            budget.preflight_work(metadata_bound)
            budget.reserve(metadata_bytes)
            metadata_reserved = True
            budget.charge(128 * sum(len(region.transition_ids)+1 for region in original_regions)
                          + 256*(p+q+t)*max(1,p.bit_length()))
            represented = {}
            for region in original_regions:
                represented.setdefault(frozenset(region.transition_ids), []).append(region.region_id)
            native_by_raw = {}
            for edge in baseline_edges:
                if edge.physical_line_region is not None:
                    for identity in edge.transition_ids:
                        native_by_raw.setdefault(identity,set()).add(edge.observation_id)
            region_queries = {}
            spec = PHOTO_BOUNDARY_MEASUREMENT_SPEC
            maximum_slope = math.tan(math.radians(spec.maximum_measurable_line_angle_degrees))
            for measurement, _counts, _pairs in plans:
                raw = {point.transition_id:point for point in measurement.transitions}
                for identity, point in raw.items():
                    if identity in raw_by_id and raw_by_id[identity] != point:
                        raise ValueError("native polarity query changed an existing raw identity")
                    raw_by_id[identity] = point
                views = []
                for polarity in (-1,1):
                    input_ids = tuple(sorted((point.transition_id for point in measurement.transitions
                                              if point.polarity == polarity), key=str))
                    assessments = []
                    candidates = _track_transition_regions((measurement,), reference_trace_px=reference_trace_px,
                        boundary_axis_scale_px_per_mm=boundary_axis_scale_px_per_mm,
                        measurement_basis=TransitionRegionMeasurementBasis.DIRECT_TRACE,
                        _direct_polarity=polarity, _charge=budget.charge)
                    for region in candidates:
                        n = len(region.transition_ids)
                        budget.charge(512 + 128*n*max(1,n.bit_length()) + 128*n*n)
                        points = tuple(sorted((raw[identity] for identity in region.transition_ids),
                                              key=lambda point:(point.trace_coordinate_px,str(point.transition_id))))
                        reason, physical = None, None
                        membership = frozenset(region.transition_ids)
                        budget.charge(64*(n + sum(len(native_by_raw.get(identity,())) for identity in membership)))
                        parent_sets = tuple(native_by_raw.get(identity,set()) for identity in membership)
                        parent_edges = tuple(sorted(set.intersection(*parent_sets),key=str)) if parent_sets else ()
                        parent_regions = tuple(sorted(represented.get(membership,())))
                        if parent_regions or parent_edges:
                            reason = SequencePolarityRegionFailure.ALREADY_REPRESENTED
                        elif region.independent_support_region_count != SPATIAL_SUPPORT_REGION_COUNT:
                            reason = SequencePolarityRegionFailure.INDEPENDENT_REGIONS_UNAVAILABLE
                        elif any(point.gradient_z < spec.gradient_z_minimum or max(point.tone_z,point.texture_z)
                                 < spec.tone_or_texture_z_minimum for point in points):
                            reason = SequencePolarityRegionFailure.RAW_STRENGTH_UNAVAILABLE
                        elif {transition_background_preference_side(point) for point in points} not in ({-1},{1}):
                            reason = SequencePolarityRegionFailure.BACKGROUND_DIRECTION_UNAVAILABLE
                        elif not source_spanning_continuous_trace_support(measurement.query.trace_positions_px,
                                tuple(point.trace_coordinate_px for point in points),spec=spec):
                            reason = SequencePolarityRegionFailure.SOURCE_CONTINUITY_UNAVAILABLE
                        else:
                            physical = physical_line_region(tuple((float(point.trace_coordinate_px),
                                point.physical_position_interval_px) for point in points),maximum_slope,reference_trace_px)
                            if physical is None:
                                reason = SequencePolarityRegionFailure.PHYSICAL_LINE_UNAVAILABLE
                        assessments.append(SequencePolarityRegionAssessment(region,reason,physical,
                            parent_regions,parent_edges))
                        if reason is None:
                            represented.setdefault(membership,[]).append(region.region_id)
                            new_regions.append(region)
                            region_queries[region.region_id] = measurement.query
                    views.append(SequencePolarityView(polarity,input_ids,tuple(assessments),True))
                query_proofs.append(SequencePolarityQueryProof(measurement.query.query_id,
                    measurement.query.trace_positions_px,tuple(sorted(raw,key=str)),
                    tuple(sorted((point.transition_id for point in raw.values() if point.polarity==0),key=str)),tuple(views)))
            if budget.counts['metadata'] > metadata_bound:
                raise ValueError("native polarity metadata exceeded its declared structural bound")
            retained = (4096 + 4096*len(baseline_edges) + 512*q + 64*p + sum(2048 + 256*len(item.region.transition_ids)
                        + (0 if item.physical_line_region is None else 64*len(item.physical_line_region.vertices))
                        for query in query_proofs for view in query.views for item in view.assessments))
            numerical_requested = bool(new_regions)
            if numerical_requested:
                budget.bucket = 'numerical'
                numerical_bound, numerical_bytes = _numerical_bounds(new_regions)
                budget.preflight_work(numerical_bound)
                budget.reserve(retained + numerical_bytes)
                numerical_reserved = True
                budget.charge(numerical_bound)
                for region in new_regions:
                    profile = sequence_profile_from_regions((region,),coordinate_count=baseline_profile.coordinate_count,
                                                            transition_by_id=raw_by_id)
                    new_runs.extend(profile.runs)
                    attempts = []
                    edges = build_sequence_edge_observations(profile,raw_by_id,reference_trace_px=reference_trace_px,
                        boundary_axis_scale_px_per_mm=boundary_axis_scale_px_per_mm,
                        measurement_basis=BoundaryEdgeMeasurementBasis.DIRECT_TRACE,
                        queried_trace_coordinates_px=region_queries[region.region_id].trace_positions_px,
                        _fit_attempt_callback=lambda:attempts.append(None))
                    fit_attempts += len(attempts)
                    edge = edges[0] if len(edges)==1 else None
                    edge_failure = None
                    if edge is None:
                        edge_failure = SequencePolarityEdgeFailure.FIT_UNAVAILABLE
                    elif set(edge.transition_ids) != set(region.transition_ids):
                        edge_failure, edge = SequencePolarityEdgeFailure.RAW_MEMBERSHIP_CHANGED, None
                    elif edge.physical_line_region is None or edge.canonical_direction_degrees is None:
                        edge_failure, edge = SequencePolarityEdgeFailure.PHYSICAL_LINE_UNAVAILABLE, None
                    if edge is not None:
                        new_edges.append(edge)
                    edge_assessments.append(SequencePolarityEdgeAssessment(region.region_id,edge,edge_failure,len(attempts)))
                numerical_completed = True
            budget.bucket = 'raw_group'
            all_edges = (*baseline_edges,*new_edges)
            group_work = sequence_raw_identity_work_bound(all_edges)
            budget.preflight_work(group_work)
            budget.reserve(retained + 4096*len(new_edges) + sequence_raw_identity_temporary_bytes(all_edges))
            budget.charge(group_work)
            raw_groups = sequence_raw_identity_groups(all_edges)
            all_edges = apply_sequence_raw_identity_groups(all_edges,raw_groups)
            by_id = {edge.observation_id:edge for edge in all_edges}
            edge_assessments = [replace(item,observation=by_id[item.observation.observation_id])
                                if item.observation is not None else item for item in edge_assessments]
            retained += (64*len(all_edges) + sum(1024 + 128*(len(group.observation_ids)+len(group.transition_ids))
                                               for group in raw_groups))
            # Reserve construction and the proof constructor's independent
            # replay before reading the complete native role parents.
            budget.bucket = 'coherent_roles'
            budget.charge(2*(64+16*(len(all_edges)+len(measurement_sets))))
            lattice = measurement_sets[0].query.trace_positions_px
            if any(item.query.trace_positions_px != lattice for item in measurement_sets):
                raise ValueError("coherent native roles require one registered trace lattice")
            role_units, role_retained, role_scratch = coherent_role_projection_bounds(
                all_edges, p, len(lattice), sum(len(item.peak_source_groups) for item in measurement_sets))
            budget.preflight_work(2*role_units)
            budget.reserve(retained+role_retained+role_scratch)
            budget.charge(2*role_units)
            coherent_roles = project_coherent_sequence_roles(
                all_edges, raw_by_id, lattice, measurements=measurement_sets,
            )
            pair_retained = 0
            if all_edges:
                # Count the complete edge passes, including the typed proof's replay.
                budget.charge(8 * (64 + 16 * len(all_edges)))
            pair_planning, pair_plan_bytes = planning_work(all_edges, coherent_roles)
            if pair_planning:
                budget.charge(pair_planning)
                budget.reserve(retained + role_retained + pair_plan_bytes)
                requested_pairs = planned_pairs(raw_by_id, all_edges, coherent_roles)
                pair_work, pair_retained, pair_scratch = work_bounds(requested_pairs)
                budget.charge(2 * pair_work)
                budget.reserve(retained + role_retained + pair_plan_bytes + pair_retained + pair_scratch)
                exterior_pairs = (measure_pairs(requested_pairs, field) if field is not None
                                  else exterior_texture_replay)
                if exterior_pairs is None:
                    raise ValueError("opposite-role texture has no original source or replay evidence")
                coherent_roles = verify_opposite_proposals(all_edges, coherent_roles, raw_by_id, lattice, exterior_pairs)
            all_edges = coherent_roles
            retained += role_retained + pair_retained
    except SequencePolarityBudgetExceeded as error:
        state, failure = SequencePolarityState.BOUND_EXCEEDED, str(error)
        new_regions, new_runs, new_edges, edge_assessments, raw_groups = [], [], [], [], ()
        coherent_roles = None
        exterior_pairs = ()

    if state != SequencePolarityState.COMPLETE:
        all_edges = baseline_edges
        retained = (4096 + 4096*len(baseline_edges) + 512*q + 64*p + sum(2048 + 256*len(item.region.transition_ids)
                    + (0 if item.physical_line_region is None else 64*len(item.physical_line_region.vertices))
                    for query in query_proofs for view in query.views for item in view.assessments)
                    if metadata_reserved else 0)
    elif not measurement_sets:
        all_edges = baseline_edges
    completed_views = sum(view.completed for query in query_proofs for view in query.views)
    if retained > budget.peak:
        raise ValueError("native polarity retained metadata exceeded its reserved storage")
    work = SequencePolarityWork(state,q,2*q,completed_views,p,
        budget.counts['planning'],budget.counts['metadata'],budget.counts['numerical'],budget.counts['raw_group'],
        metadata_bound,numerical_bound,fit_attempts,metadata_reserved,numerical_requested,
        numerical_reserved,numerical_completed,persistent_input_bytes,retained,budget.peak,failure,
        coherent_role_value_visit_bound=budget.counts['coherent_roles'])
    proof = SequencePolarityProof(query_ids,tuple(query_proofs),tuple(region.region_id for region in new_regions),
        raw_groups,work,tuple(edge_assessments),baseline_edges if measurement_sets else (),
        SequencePolaritySource(measurement_sets,original_regions,baseline_profile,reference_trace_px,
            boundary_axis_scale_px_per_mm,maximum_value_visits,maximum_temporary_bytes,normalization_baseline),
        coherent_roles, exterior_pairs)
    profile = (baseline_profile if not new_runs else BasicAxisProfile(baseline_profile.axis_name,
        baseline_profile.coordinate_count,tuple(sorted(set(baseline_profile.trace_coordinates_px)
            | {trace for run in new_runs for trace in run.trace_coordinates_px})),
        tuple(sorted((*baseline_profile.runs,*new_runs),key=lambda run:(run.coordinate_interval_px.center,run.run_id)))))
    return SequencePolarityAugmentation(proof,(*original_regions,*new_regions),profile,tuple(all_edges))
