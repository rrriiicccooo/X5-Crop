"""Candidate-independent evidence and work for native polarity associations.

The two views reuse one registered raw universe.  They are correlated
measurements, never independent votes, ordinal anchors, or output authority.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from enum import Enum
import math

from ...domain import ObservationId, PositiveInterval
from .line_observations import PhysicalLineRegion, SideTransitionRegion, TransitionRegionMeasurementBasis
from .observation_types import AggregateEdgeResolution, BasicAxisProfile, BoundaryEdgeObservation, BoundaryEdgeMeasurementBasis
from .measurement_model import PhotoBoundaryMeasurementSet
from .model import BoundaryRole, QueryPurpose
from .coherent_exterior_flanks import OutsideTexturePair, verify_opposite_proposals


class SequencePolarityState(str, Enum):
    COMPLETE = "complete"
    SOURCE_UNAVAILABLE = "source_unavailable"
    BOUND_EXCEEDED = "bound_exceeded"


class SequencePolarityRegionFailure(str, Enum):
    ALREADY_REPRESENTED = "already_represented"
    INDEPENDENT_REGIONS_UNAVAILABLE = "independent_regions_unavailable"
    RAW_STRENGTH_UNAVAILABLE = "raw_strength_unavailable"
    BACKGROUND_DIRECTION_UNAVAILABLE = "background_direction_unavailable"
    SOURCE_CONTINUITY_UNAVAILABLE = "source_continuity_unavailable"
    PHYSICAL_LINE_UNAVAILABLE = "physical_line_unavailable"


class SequencePolarityEdgeFailure(str, Enum):
    FIT_UNAVAILABLE = "fit_unavailable"
    RAW_MEMBERSHIP_CHANGED = "raw_membership_changed"
    PHYSICAL_LINE_UNAVAILABLE = "physical_line_unavailable"


def _identities(values: tuple[ObservationId, ...], *, allow_empty: bool = True) -> None:
    if (not isinstance(values, tuple) or not allow_empty and not values
            or any(not isinstance(value, ObservationId) for value in values)
            or tuple(sorted(set(values), key=str)) != values):
        raise ValueError("native association requires complete ordered raw identities")


@dataclass(frozen=True)
class SequencePolarityRegionAssessment:
    region: SideTransitionRegion
    failure_kind: SequencePolarityRegionFailure | None
    physical_line_region: PhysicalLineRegion | None
    represented_by_region_ids: tuple[str, ...] = ()
    represented_by_observation_ids: tuple[ObservationId, ...] = ()

    def __post_init__(self) -> None:
        if (not isinstance(self.region, SideTransitionRegion)
                or self.region.measurement_basis != TransitionRegionMeasurementBasis.DIRECT_TRACE
                or self.failure_kind is not None and not isinstance(self.failure_kind, SequencePolarityRegionFailure)
                or self.physical_line_region is not None and not isinstance(self.physical_line_region, PhysicalLineRegion)):
            raise TypeError("native polarity assessment changed its typed source")
        if (self.failure_kind is None) != (self.physical_line_region is not None):
            raise ValueError("native polarity admission requires its complete physical line")
        regions = self.represented_by_region_ids
        if (not isinstance(regions, tuple) or any(not isinstance(identity,str) or not identity for identity in regions)
                or tuple(sorted(set(regions))) != regions):
            raise ValueError("native polarity representation lost its original region identities")
        _identities(self.represented_by_observation_ids)
        represented = bool(regions or self.represented_by_observation_ids)
        if represented != (self.failure_kind == SequencePolarityRegionFailure.ALREADY_REPRESENTED):
            raise ValueError("represented native raw requires its explicit original witness")

    @property
    def admitted(self) -> bool:
        return self.failure_kind is None


@dataclass(frozen=True)
class SequencePolarityView:
    polarity: int
    input_transition_ids: tuple[ObservationId, ...]
    assessments: tuple[SequencePolarityRegionAssessment, ...]
    completed: bool

    def __post_init__(self) -> None:
        if type(self.polarity) is not int or self.polarity not in (-1, 1) or type(self.completed) is not bool:
            raise ValueError("native polarity view requires one fixed signed partition")
        _identities(self.input_transition_ids)
        if (not isinstance(self.assessments, tuple)
                or any(not isinstance(item, SequencePolarityRegionAssessment) for item in self.assessments)):
            raise TypeError("native polarity view lost its assessment ledger")
        inputs = set(self.input_transition_ids)
        regions = tuple(item.region.region_id for item in self.assessments)
        if (len(set(regions)) != len(regions)
                or any(not set(item.region.transition_ids).issubset(inputs) for item in self.assessments)):
            raise ValueError("native polarity view changed its original raw membership")


@dataclass(frozen=True)
class SequencePolarityQueryProof:
    query_id: str
    registered_trace_positions_px: tuple[int, ...]
    input_transition_ids: tuple[ObservationId, ...]
    zero_polarity_transition_ids: tuple[ObservationId, ...]
    views: tuple[SequencePolarityView, ...]

    def __post_init__(self) -> None:
        traces = self.registered_trace_positions_px
        if (not isinstance(self.query_id, str) or not self.query_id
                or not isinstance(traces, tuple) or not traces
                or any(type(trace) is not int for trace in traces)
                or tuple(sorted(set(traces))) != traces):
            raise ValueError("native polarity query changed its registered trace lattice")
        _identities(self.input_transition_ids)
        _identities(self.zero_polarity_transition_ids)
        if (not isinstance(self.views, tuple) or len(self.views) != 2
                or any(not isinstance(view, SequencePolarityView) for view in self.views)
                or tuple(view.polarity for view in self.views) != (-1, 1)):
            raise ValueError("native polarity query requires both complete partition obligations")
        negative, positive, zero = (set(self.views[0].input_transition_ids),
                                  set(self.views[1].input_transition_ids),
                                  set(self.zero_polarity_transition_ids))
        if (negative & positive or negative & zero or positive & zero
                or negative | positive | zero != set(self.input_transition_ids)):
            raise ValueError("native polarity partitions changed the complete original raw universe")


@dataclass(frozen=True)
class SequenceRawIdentityGroup:
    """Correlation from shared original peak IDs; no same-edge permission."""

    group_id: ObservationId
    observation_ids: tuple[ObservationId, ...]
    transition_ids: tuple[ObservationId, ...]

    def __post_init__(self) -> None:
        if not isinstance(self.group_id, ObservationId):
            raise TypeError("native raw correlation requires a typed identity")
        _identities(self.observation_ids, allow_empty=False)
        _identities(self.transition_ids, allow_empty=False)
        if len(self.observation_ids) < 2:
            raise ValueError("one native observation does not require an alias group")


@dataclass(frozen=True)
class SequencePolarityEdgeAssessment:
    region_id: str
    observation: BoundaryEdgeObservation | None
    failure_kind: SequencePolarityEdgeFailure | None
    fit_attempt_count: int = 0

    def __post_init__(self) -> None:
        if (not isinstance(self.region_id, str) or not self.region_id
                or type(self.fit_attempt_count) is not int or not 0 <= self.fit_attempt_count <= 2
                or self.failure_kind is not None and not isinstance(self.failure_kind, SequencePolarityEdgeFailure)
                or self.observation is not None and not isinstance(self.observation, BoundaryEdgeObservation)):
            raise TypeError("native polarity edge assessment changed its typed source")
        if (self.failure_kind is None) != (self.observation is not None):
            raise ValueError("native polarity edge assessment requires an actual result or failure")
        edge = self.observation
        if edge is not None and (edge.run_id != self.region_id
                or not self.fit_attempt_count
                or edge.measurement_basis != BoundaryEdgeMeasurementBasis.DIRECT_TRACE
                or edge.physical_line_region is None or edge.canonical_direction_degrees is None
                or edge.sequence_connection_constraint is not None):
            raise ValueError("native polarity edge cannot borrow another observation or connection")


@dataclass(frozen=True)
class SequencePolarityWork:
    state: SequencePolarityState
    registered_query_count: int = 0
    registered_view_count: int = 0
    completed_view_count: int = 0
    input_transition_count: int = 0
    planning_value_visit_bound: int = 0
    metadata_value_visit_bound: int = 0
    numerical_value_visit_bound: int = 0
    raw_group_value_visit_bound: int = 0
    metadata_work_preflight_bound: int = 0
    numerical_work_preflight_bound: int = 0
    family_fit_attempt_count: int = 0
    metadata_preflight_completed: bool = False
    numerical_stage_requested: bool = False
    numerical_preflight_completed: bool = False
    numerical_stage_completed: bool = False
    persistent_input_bytes: int = 0
    retained_bytes: int = 0
    peak_temporary_bytes: int = 0
    failure_reason: str | None = None
    coherent_role_value_visit_bound: int = 0

    def __post_init__(self) -> None:
        flags = ("metadata_preflight_completed", "numerical_stage_requested",
                 "numerical_preflight_completed", "numerical_stage_completed")
        if not isinstance(self.state, SequencePolarityState):
            raise TypeError("native polarity work requires a typed completion state")
        if (any(type(getattr(self, name)) is not bool for name in flags)
                or any(type(value) is not int or value < 0 for name, value in self.__dict__.items()
                       if name not in (*flags, "state", "failure_reason"))):
            raise ValueError("native polarity work requires strict nonnegative counters")
        if (self.registered_view_count != 2 * self.registered_query_count
                or self.completed_view_count > self.registered_view_count
                or self.metadata_value_visit_bound > self.metadata_work_preflight_bound
                or self.numerical_value_visit_bound > self.numerical_work_preflight_bound
                or not self.metadata_preflight_completed and (self.metadata_value_visit_bound or self.completed_view_count)
                or not self.numerical_stage_requested and (self.numerical_value_visit_bound
                    or self.family_fit_attempt_count or self.numerical_preflight_completed or self.numerical_stage_completed)
                or self.numerical_stage_completed and not self.numerical_preflight_completed
                or self.retained_bytes > self.peak_temporary_bytes):
            raise ValueError("native polarity work contains unexecuted or unreserved stages")
        if self.state == SequencePolarityState.COMPLETE:
            if (self.completed_view_count != self.registered_view_count
                    or self.registered_view_count and not self.metadata_preflight_completed
                    or self.registered_view_count and (not self.planning_value_visit_bound
                        or not self.metadata_value_visit_bound or not self.retained_bytes)
                    or not self.registered_query_count and self.input_transition_count
                    or self.numerical_stage_requested and not self.numerical_stage_completed
                    or self.failure_reason is not None):
                raise ValueError("native polarity completion cannot use a successful prefix")
        elif not isinstance(self.failure_reason, str) or not self.failure_reason:
            raise ValueError("incomplete native polarity work requires its actual reason")
        if self.coherent_role_value_visit_bound and (
                not self.registered_query_count or not self.metadata_preflight_completed
                or self.state == SequencePolarityState.SOURCE_UNAVAILABLE):
            raise ValueError("coherent role work cannot precede its complete registered source")

    @property
    def value_visit_bound(self) -> int:
        return (self.planning_value_visit_bound + self.metadata_value_visit_bound
                + self.numerical_value_visit_bound + self.raw_group_value_visit_bound
                + self.coherent_role_value_visit_bound)

    @property
    def bound_exceeded(self) -> bool:
        return self.state == SequencePolarityState.BOUND_EXCEEDED


@dataclass(frozen=True)
class SequencePolaritySource:
    measurements: tuple[PhotoBoundaryMeasurementSet, ...]
    original_regions: tuple[SideTransitionRegion, ...]
    baseline_profile: BasicAxisProfile
    reference_trace_px: float
    boundary_axis_scale_px_per_mm: PositiveInterval
    maximum_value_visits: int
    maximum_temporary_bytes: int
    normalization_baseline: PhotoBoundaryMeasurementSet | None = None

    def __post_init__(self) -> None:
        if (not isinstance(self.measurements, tuple)
                or any(not isinstance(item, PhotoBoundaryMeasurementSet)
                    or item.query.purpose != QueryPurpose.SEQUENCE_ANCHOR_WINDOW for item in self.measurements)
                or not isinstance(self.original_regions, tuple)
                or any(not isinstance(item, SideTransitionRegion)
                    or item.measurement_basis != TransitionRegionMeasurementBasis.DIRECT_TRACE for item in self.original_regions)
                or not isinstance(self.baseline_profile, BasicAxisProfile)
                or type(self.reference_trace_px) not in (float, int) or not math.isfinite(self.reference_trace_px)
                or not isinstance(self.boundary_axis_scale_px_per_mm, PositiveInterval)
                or any(type(value) is not int or value < 0 for value in
                    (self.maximum_value_visits, self.maximum_temporary_bytes))):
            raise ValueError("native polarity source requires its complete registered inputs and shared limits")
        ids = tuple(item.query.query_id for item in self.measurements)
        if len(set(ids)) != len(ids):
            raise ValueError("native polarity source repeated a query")
        if (self.normalization_baseline is not None and (
                not isinstance(self.normalization_baseline, PhotoBoundaryMeasurementSet)
                or self.normalization_baseline.query.purpose != QueryPurpose.SEQUENCE_BASELINE)
                or any(item.peak_source_groups for item in self.measurements) and self.normalization_baseline is None
                or any(item.query.boundary_axis_scale_px_per_mm != self.boundary_axis_scale_px_per_mm
                    for item in self.measurements)):
            raise ValueError("native polarity source lost its original normalization or scale")


@dataclass(frozen=True)
class SequencePolarityProof:
    registered_query_ids: tuple[str, ...]
    query_proofs: tuple[SequencePolarityQueryProof, ...]
    additional_region_ids: tuple[str, ...]
    raw_identity_groups: tuple[SequenceRawIdentityGroup, ...]
    work: SequencePolarityWork
    edge_assessments: tuple[SequencePolarityEdgeAssessment, ...] = ()
    baseline_observations: tuple[BoundaryEdgeObservation, ...] = ()
    source: SequencePolaritySource | None = None
    coherent_role_projection: tuple[BoundaryEdgeObservation, ...] | None = None
    exterior_pairs: tuple[OutsideTexturePair, ...] = ()

    def __post_init__(self) -> None:
        if (not isinstance(self.work, SequencePolarityWork)
                or not isinstance(self.registered_query_ids, tuple)
                or any(not isinstance(identity, str) or not identity for identity in self.registered_query_ids)
                or len(set(self.registered_query_ids)) != len(self.registered_query_ids)
                or not isinstance(self.query_proofs, tuple)
                or any(not isinstance(query, SequencePolarityQueryProof) for query in self.query_proofs)
                or not isinstance(self.raw_identity_groups, tuple)
                or any(not isinstance(group, SequenceRawIdentityGroup) for group in self.raw_identity_groups)
                or not isinstance(self.edge_assessments, tuple)
                or any(not isinstance(item, SequencePolarityEdgeAssessment) for item in self.edge_assessments)
                or not isinstance(self.baseline_observations, tuple)
                or any(not isinstance(edge, BoundaryEdgeObservation) for edge in self.baseline_observations)
                or not isinstance(self.additional_region_ids, tuple)
                or any(not isinstance(identity, str) or not identity for identity in self.additional_region_ids)
                or len(set(self.additional_region_ids)) != len(self.additional_region_ids)):
            raise TypeError("native polarity proof lost its complete typed ledger")
        if (self.coherent_role_projection is not None and (
                not isinstance(self.coherent_role_projection, tuple)
                or any(not isinstance(edge, BoundaryEdgeObservation)
                       for edge in self.coherent_role_projection))):
            raise TypeError("coherent native roles require their complete typed observations")
        if (not isinstance(self.exterior_pairs, tuple)
                or any(not isinstance(pair, OutsideTexturePair) for pair in self.exterior_pairs)):
            raise TypeError("opposite-role texture requires its complete typed measurements")
        if not self.registered_query_ids and (self.coherent_role_projection is not None or self.exterior_pairs):
            raise ValueError("coherent native roles cannot exist without registered source queries")
        if (self.source is None and self.registered_query_ids
                or self.source is not None and (not isinstance(self.source, SequencePolaritySource)
                    or tuple(item.query.query_id for item in self.source.measurements) != self.registered_query_ids
                    or sum(len(item.transitions) for item in self.source.measurements) != self.work.input_transition_count
                    or self.work.value_visit_bound > self.source.maximum_value_visits
                    or self.work.peak_temporary_bytes and self.work.persistent_input_bytes
                        + self.work.peak_temporary_bytes > self.source.maximum_temporary_bytes)):
            raise ValueError("native polarity proof lost its complete independent source")
        if (len({edge.observation_id for edge in self.baseline_observations}) != len(self.baseline_observations)
                or any(edge.measurement_basis != BoundaryEdgeMeasurementBasis.DIRECT_TRACE
                    or edge.raw_evidence_group_id is not None or edge.sequence_connection_constraint is not None
                    for edge in self.baseline_observations)):
            raise ValueError("native polarity baseline borrowed a later authority or repeated an edge")
        queries = tuple(query.query_id for query in self.query_proofs)
        if (self.work.registered_query_count != len(self.registered_query_ids)
                or queries != self.registered_query_ids[:len(queries)]
                or sum(len(query.input_transition_ids) for query in self.query_proofs) > self.work.input_transition_count
                or len(queries) == len(self.registered_query_ids) and self.work.input_transition_count
                    != sum(len(query.input_transition_ids) for query in self.query_proofs)
                or self.work.completed_view_count != sum(view.completed for query in self.query_proofs for view in query.views)):
            raise ValueError("native polarity proof changed its registered obligations")
        members = tuple(identity for group in self.raw_identity_groups for identity in group.observation_ids)
        if (len(set(group.group_id for group in self.raw_identity_groups)) != len(self.raw_identity_groups)
                or len(set(members)) != len(members)):
            raise ValueError("native raw correlation groups must be a disjoint identity partition")
        if self.work.state == SequencePolarityState.COMPLETE:
            inputs = {identity for query in self.query_proofs for identity in query.input_transition_ids}
            if any(not set(edge.transition_ids).issubset(inputs) for edge in self.baseline_observations):
                raise ValueError("native polarity baseline left its complete registered raw universe")
            admitted = {item.region.region_id for query in self.query_proofs
                        for view in query.views for item in view.assessments if item.admitted}
            if set(self.additional_region_ids) != admitted or queries != self.registered_query_ids:
                raise ValueError("native polarity proof discarded a completed admitted alternative")
            numerical_regions = tuple(item.region_id for item in self.edge_assessments)
            if (len(set(numerical_regions)) != len(numerical_regions)
                    or set(numerical_regions) != admitted
                    or self.work.family_fit_attempt_count != sum(item.fit_attempt_count for item in self.edge_assessments)):
                raise ValueError("native polarity proof lost a complete numerical obligation")
            by_region = {item.region.region_id:item.region for query in self.query_proofs
                         for view in query.views for item in view.assessments if item.admitted}
            for result in self.edge_assessments:
                if result.observation is not None and set(result.observation.transition_ids) != set(by_region[result.region_id].transition_ids):
                    raise ValueError("native polarity edge discarded an original measured point")
            known = {edge.observation_id for edge in self.baseline_observations}
            known.update(item.observation.observation_id for item in self.edge_assessments if item.observation is not None)
            if not set(members).issubset(known):
                raise ValueError("native raw correlation borrowed an absent original observation")
            if self.registered_query_ids:
                from .coherent_sequence_roles import (
                    coherent_role_projection_bounds, project_coherent_sequence_roles,
                )
                groups = {identity: group.group_id for group in self.raw_identity_groups
                          for identity in group.observation_ids}
                originals = tuple(replace(edge, raw_evidence_group_id=groups.get(edge.observation_id))
                    for edge in (*self.baseline_observations,
                        *(item.observation for item in self.edge_assessments if item.observation is not None)))
                measurements = self.source.measurements
                lattice = measurements[0].query.trace_positions_px
                if any(item.query.trace_positions_px != lattice for item in measurements):
                    raise ValueError("coherent native roles changed the registered trace lattice")
                raw = {point.transition_id: point for item in measurements for point in item.transitions}
                expected = project_coherent_sequence_roles(originals, raw, lattice, measurements=measurements)
                expected = verify_opposite_proposals(originals, expected, raw, lattice, self.exterior_pairs)
                if self.coherent_role_projection != expected:
                    raise ValueError("coherent native role projection changed its original pixel facts")
                units, _retained, _scratch = coherent_role_projection_bounds(originals,
                    self.work.input_transition_count, len(lattice),
                    sum(len(item.peak_source_groups) for item in measurements))
                required = 2*(64+16*(len(originals)+len(measurements))) + 2*units
                if self.work.coherent_role_value_visit_bound < required:
                    raise ValueError("coherent native role projection lost its construction or verification work")
        elif (self.additional_region_ids or self.raw_identity_groups or self.edge_assessments
              or self.coherent_role_projection is not None or self.exterior_pairs):
            raise ValueError("incomplete native polarity proof cannot publish a successful prefix")

    @property
    def qualification_complete(self) -> bool:
        """Full work completion does not turn a failed native fit into proof."""
        return (self.work.state == SequencePolarityState.COMPLETE
                and (not self.registered_query_ids or self.coherent_role_projection is not None)
                and all(item.observation is not None for item in self.edge_assessments))

    def validate_native_observations(
        self, observations: tuple[BoundaryEdgeObservation, ...],
        aggregate_resolutions: tuple[AggregateEdgeResolution, ...] = (),
    ) -> None:
        """Keep every measured native and all its original geometry downstream."""
        groups = {identity:group.group_id for group in self.raw_identity_groups for identity in group.observation_ids}
        expected = {edge.observation_id:replace(edge,raw_evidence_group_id=groups.get(edge.observation_id))
                    for edge in (*self.baseline_observations,
                        *(item.observation for item in self.edge_assessments if item.observation is not None))}
        if self.coherent_role_projection is not None:
            expected = {edge.observation_id: edge for edge in self.coherent_role_projection}
        native = tuple(edge for edge in observations if edge.measurement_basis in {
            BoundaryEdgeMeasurementBasis.DIRECT_TRACE, BoundaryEdgeMeasurementBasis.DIRECT_WITH_AGGREGATE})
        if len(native) != len(expected) or {edge.observation_id for edge in native} != set(expected):
            raise ValueError("native polarity consumer omitted or added an original native observation")
        tone_bindings = tuple(item for item in aggregate_resolutions if item.added_regional_tone_role is not None)
        added_roles = {(item.final_edge_observation_id, item.support_observation_id):
                       item.added_regional_tone_role for item in tone_bindings}
        if len(added_roles) != len(tone_bindings):
            raise ValueError("aggregate tone evidence duplicated a native binding")
        for edge in native:
            parent = expected[edge.observation_id]
            if edge.native_broad_supports:
                if edge != parent.with_native_broad_supports(edge.native_broad_supports):
                    raise ValueError("native broad support changed its original sharp geometry or protection")
                continue
            added_role = added_roles.pop((edge.observation_id, edge.aggregate_support_id), None)
            if edge.added_regional_tone_role != added_role:
                raise ValueError("native role authority does not match its aggregate tone evidence")
            if added_role is not None:
                if len(parent.qualified_anchor_roles) != 1 or added_role in parent.qualified_anchor_roles:
                    raise ValueError("aggregate tone evidence changed an original role")
                parent = replace(parent, qualified_anchor_roles=(BoundaryRole.START, BoundaryRole.END))
            original = replace(edge,measurement_basis=BoundaryEdgeMeasurementBasis.DIRECT_TRACE,
                               aggregate_support_id=None,sequence_connection_constraint=None,
                               added_regional_tone_role=None)
            if original != parent:
                raise ValueError("native polarity consumer changed original native geometry or raw membership")
        if added_roles:
            raise ValueError("aggregate tone evidence left its registered native binding")
