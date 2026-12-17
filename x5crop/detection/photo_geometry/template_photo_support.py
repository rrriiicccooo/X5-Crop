"""Photo-local Cross support from independently owned native Frame boundaries.

The original query, raw family, role and source-wide region count survive.
This proof uses every requested Frame and the complete native uncertainty;
it never obtains a photo domain from a fitted W or a canonical template box.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import cached_property
import math

import numpy as np

from ...domain import EvidenceState, FiniteInterval, ObservationId, WorkspaceExtent
from .measurement_model import (
    NativeBackgroundTexture, PhotoBoundaryTransition,
    PhotoBoundaryMeasurementQuery, PhotoBoundaryCoverageReceipt,
)
from .line_observations import PhysicalLineRegion, PhotoBoundaryObservation
from .observation_types import BoundaryEdgeObservation
from .model import (
    BoundaryAxis, BoundaryRole, QueryPurpose, SPATIAL_SUPPORT_REGION_COUNT,
    PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC,
    independent_spatial_support_count,
)
from .robust_line_fit import LINE_REGION_ARITHMETIC_EPSILON_PX
from .template_direct_role_authority import DirectRoleAuthorityFact
from .trace_support import (
    source_spanning_continuous_trace_support,
    trace_support_is_one_connected_run,
)


@dataclass(frozen=True, slots=True)
class NegativePhotoSupportReuse:
    parent_scope_id: str
    parent_record_ordinal: int
    frame_ordinal: int
    missing_observation_count: int

    def __post_init__(self):
        if (not isinstance(self.parent_scope_id, str) or not self.parent_scope_id
                or type(self.parent_record_ordinal) is not int or self.parent_record_ordinal < 0
                or type(self.frame_ordinal) is not int or self.frame_ordinal < 1
                or type(self.missing_observation_count) is not int or self.missing_observation_count < 0):
            raise ValueError('negative photo support requires an earlier complete original evaluation')


@dataclass(frozen=True)
class PhotoDomainSupportWork:
    """Whole-ledger geometry bounds; no pixel/response queries or new fits."""

    observation_count: int
    frame_count: int
    native_edge_count: int
    native_vertex_bound: int
    transition_count: int
    transition_reference_count: int
    registered_trace_count: int
    maximum_assessments: int
    maximum_temporary_bytes: int
    cross_vertex_visit_bound: int = 0
    maximum_work_units: int | None = None
    native_domains_available: bool = False
    qualified_observation_count: int = 0
    reuse_check_work_units: int = 0
    negative_reuse: NegativePhotoSupportReuse | None = None

    @property
    def planned_assessment_count(self):
        return self.observation_count*self.frame_count

    @property
    def value_visit_bound(self):
        return (4096+256*(self.native_edge_count+self.native_vertex_bound+self.transition_count
                         +self.registered_trace_count+self.observation_count)
            +128*(self.transition_reference_count*(self.frame_count+1)
                  +self.registered_trace_count*self.planned_assessment_count)
            +64*self.cross_vertex_visit_bound)

    @property
    def native_domain_work_unit_bound(self):
        return (4*(self.native_edge_count+self.native_vertex_bound)
                +self.registered_trace_count+2*self.observation_count)

    @property
    def work_unit_bound(self):
        native = self.native_domain_work_unit_bound + self.reuse_check_work_units
        if self.negative_reuse is not None:
            return native
        return (native+2*self.transition_count
            +self.transition_reference_count*(self.frame_count+1)
            +self.registered_trace_count*self.planned_assessment_count+8*self.cross_vertex_visit_bound)

    @property
    def completed_work_unit_bound(self):
        if self.bound_exceeded:
            if self.reuse_check_work_units:
                return self.native_domain_work_unit_bound + self.reuse_check_work_units
            return 4*self.native_edge_count+2*self.observation_count+self.registered_trace_count
        if not self.native_domains_available:
            return self.native_domain_work_unit_bound + self.reuse_check_work_units
        return self.work_unit_bound

    @property
    def retained_byte_bound(self):
        return (8192+1024*(self.native_edge_count+self.transition_count+self.registered_trace_count
                          +self.observation_count)
            +2048*(self.transition_reference_count+self.planned_assessment_count)
            +256*self.native_vertex_bound)

    @property
    def peak_temporary_byte_bound(self):
        return (self.retained_byte_bound+512*(self.transition_count+self.registered_trace_count
                                            +self.observation_count))

    @property
    def bound_exceeded(self):
        return (self.planned_assessment_count > self.maximum_assessments
                or self.peak_temporary_byte_bound > self.maximum_temporary_bytes
                or self.maximum_work_units is not None and self.work_unit_bound > self.maximum_work_units)

    def __post_init__(self):
        counts = (self.observation_count,self.frame_count,self.native_edge_count,self.native_vertex_bound,
            self.transition_count,self.transition_reference_count,self.registered_trace_count,
            self.maximum_assessments,self.maximum_temporary_bytes,self.qualified_observation_count,
            self.cross_vertex_visit_bound,self.reuse_check_work_units)
        if (any(type(value) is not int or value < 0 for value in counts)
                or not self.observation_count or not self.frame_count
                or type(self.native_domains_available) is not bool
                or self.maximum_work_units is not None
                   and (type(self.maximum_work_units) is not int or self.maximum_work_units < 0)
                or self.qualified_observation_count > self.observation_count
                or self.qualified_observation_count and not self.native_domains_available
                or self.negative_reuse is not None and (
                    not isinstance(self.negative_reuse, NegativePhotoSupportReuse)
                    or not self.reuse_check_work_units or not self.native_domains_available
                    or self.qualified_observation_count
                    or self.negative_reuse.frame_ordinal > self.frame_count
                    or self.negative_reuse.missing_observation_count >= self.observation_count)
                or self.bound_exceeded and (self.native_domains_available or self.qualified_observation_count)):
            raise ValueError('photo-local support changed its complete geometry work bound')


def _sequence_tangents(direction_degrees, reference_trace_px):
    if (not math.isfinite(reference_trace_px)
            or direction_degrees.minimum <= -90.0
            or direction_degrees.maximum >= 90.0):
        raise ValueError('photo support requires finite native line directions')
    return (math.tan(math.radians(direction_degrees.minimum)),
            math.tan(math.radians(direction_degrees.maximum)))


def full_line_projection(
    position_px: FiniteInterval,
    direction_degrees: FiniteInterval,
    reference_trace_px: float,
    trace_domain_px: FiniteInterval,
) -> FiniteInterval:
    """Enclose all p/angle box states over a whole trace domain.

    The independent box preserves every combination of the complete marginal
    bounds. The domain owner additionally protects the original joint region.
    It cannot select a favorable native line state.
    Sequence line direction uses x(y)=p-tan(angle)*(y-reference).
    """
    tangents = _sequence_tangents(direction_degrees, reference_trace_px)
    values = tuple(
        position - tangent * (trace-reference_trace_px)
        for position in (position_px.minimum, position_px.maximum)
        for tangent in tangents
        for trace in (trace_domain_px.minimum, trace_domain_px.maximum)
    )
    return FiniteInterval(min(values), max(values))


def native_sequence_projection(
    position_px: FiniteInterval,
    direction_degrees: FiniteInterval,
    reference_trace_px: float,
    physical_line_region: PhysicalLineRegion | None,
    trace_domain: FiniteInterval,
) -> FiniteInterval:
    """Protect native marginal and joint states on an independently fixed span."""
    box = full_line_projection(position_px, direction_degrees, reference_trace_px, trace_domain)
    native = (() if physical_line_region is None else tuple(physical_line_region.project(trace)
        for trace in (trace_domain.minimum, trace_domain.maximum)))
    return FiniteInterval(min((box.minimum, *(point.minimum for point in native))),
        max((box.maximum, *(point.maximum for point in native))))


def native_sequence_raster_bounds(
    position_px: FiniteInterval,
    direction_degrees: FiniteInterval,
    reference_trace_px: float,
    physical_line_region: PhysicalLineRegion | None,
    width: int,
) -> tuple[np.ndarray, np.ndarray]:
    """Pointwise native_sequence_projection on the reserved divider lattice."""
    tangents = _sequence_tangents(direction_degrees, reference_trace_px)
    traces = np.arange(width, dtype=np.float64)
    distances = traces - reference_trace_px
    low = np.full(width, np.inf)
    high = np.full(width, -np.inf)
    point = np.empty_like(traces)
    # Separate multiply and subtract, as in full_line_projection. The native
    # polygon is an *additional* obligation with its own reference and sign.
    for tangent in tangents:
        scaled = np.multiply(tangent, distances)
        for position in (position_px.minimum, position_px.maximum):
            np.subtract(position, scaled, out=point)
            np.minimum(low, point, out=low)
            np.maximum(high, point, out=high)
    if physical_line_region is not None:
        np.subtract(traces, physical_line_region.reference_trace_px, out=distances)
        for position, slope in physical_line_region.vertices:
            np.multiply(slope, distances, out=point)
            np.add(position, point, out=point)
            np.minimum(low, point, out=low)
            np.maximum(high, point, out=high)
    if not (np.isfinite(low).all() and np.isfinite(high).all()):
        raise ValueError('nonfinite native raster projection')
    return low, high


def full_native_sequence_projection(
    position_px: FiniteInterval,
    direction_degrees: FiniteInterval,
    reference_trace_px: float,
    physical_line_region: PhysicalLineRegion | None,
    source_extent: WorkspaceExtent,
    width_axis: BoundaryAxis,
) -> FiniteInterval:
    """Protect both native marginal and joint states over the whole source."""
    if not isinstance(source_extent, WorkspaceExtent) or not isinstance(width_axis, BoundaryAxis):
        raise ValueError('native photo projection requires the complete source domain')
    cross_length = source_extent.height if width_axis == BoundaryAxis.X else source_extent.width
    trace_domain = FiniteInterval(0.0, float(cross_length-1))
    return native_sequence_projection(position_px,direction_degrees,reference_trace_px,physical_line_region,trace_domain)


@dataclass(frozen=True)
class PhotoSupportNativeBoundary:
    """A snapshot of one original native edge and its independent role fact."""

    fact: DirectRoleAuthorityFact
    reference_trace_px: float
    full_position_interval_px: FiniteInterval
    full_direction_interval_degrees: FiniteInterval
    physical_line_region: PhysicalLineRegion
    original_native_edge: BoundaryEdgeObservation | None = None

    def __post_init__(self):
        if (not isinstance(self.fact, DirectRoleAuthorityFact)
                or not self.fact.has_topology_independent_coordinate_authority
                or not math.isfinite(self.reference_trace_px)
                or not isinstance(self.full_position_interval_px, FiniteInterval)
                or not isinstance(self.full_direction_interval_degrees, FiniteInterval)
                or not isinstance(self.physical_line_region, PhysicalLineRegion)
                or self.physical_line_region.reference_trace_px != self.reference_trace_px
                or self.full_direction_interval_degrees.minimum <= -90.0
                or self.full_direction_interval_degrees.maximum >= 90.0):
            raise ValueError('photo support lost an independently owned native boundary')
        projected = self.physical_line_region.project(self.reference_trace_px)
        if (projected.minimum < self.full_position_interval_px.minimum-LINE_REGION_ARITHMETIC_EPSILON_PX
                or projected.maximum > self.full_position_interval_px.maximum+LINE_REGION_ARITHMETIC_EPSILON_PX):
            raise ValueError('photo support omitted its native joint position states')
        edge = self.original_native_edge
        if edge is not None:
            if not isinstance(edge,BoundaryEdgeObservation):
                raise ValueError('photo support requires its typed original native edge')
            region = (edge.physical_line_region if edge.sequence_connection_constraint is None
                else edge.sequence_connection_constraint.physical_line_region)
            if (not isinstance(edge,BoundaryEdgeObservation)
                    or edge.observation_id != self.fact.observation_id
                    or edge.reference_trace_px != self.reference_trace_px
                    or edge.effective_full_position_interval_px != self.full_position_interval_px
                    or edge.full_direction_interval_degrees != self.full_direction_interval_degrees
                    or region != self.physical_line_region):
                raise ValueError('photo support changed its complete original native edge')


@dataclass(frozen=True)
class NativePhotoSupportDomain:
    """An all-states interior, conditional on one complete native role mapping."""

    source_extent: WorkspaceExtent
    width_axis: BoundaryAxis
    direction: int
    role_observation_ids: tuple[ObservationId, ...]
    frame_ordinal: int
    start: PhotoSupportNativeBoundary
    end: PhotoSupportNativeBoundary

    @cached_property
    def _hash_value(self):
        return hash((self.source_extent,self.width_axis,self.direction,self.role_observation_ids,
            self.frame_ordinal,self.start,self.end))

    def __hash__(self):
        return self._hash_value

    def __post_init__(self):
        if (not isinstance(self.source_extent, WorkspaceExtent)
                or not isinstance(self.width_axis, BoundaryAxis)
                or type(self.direction) is not int or self.direction not in (-1, 1)
                or not self.role_observation_ids or len(self.role_observation_ids) % 2
                or any(not isinstance(item, ObservationId) for item in self.role_observation_ids)
                or type(self.frame_ordinal) is not int
                or not 1 <= self.frame_ordinal <= len(self.role_observation_ids)//2
                or not isinstance(self.start, PhotoSupportNativeBoundary)
                or not isinstance(self.end, PhotoSupportNativeBoundary)):
            raise ValueError('photo support domain lost its native interpretation')
        start_index = 2*(self.frame_ordinal-1)
        if (self.start.fact.role_index != start_index
                or self.end.fact.role_index != start_index+1
                or self.start.fact.observation_id != self.role_observation_ids[start_index]
                or self.end.fact.observation_id != self.role_observation_ids[start_index+1]
                or self.start.fact.observation_id == self.end.fact.observation_id
                or self.start.fact.evidence_group_id == self.end.fact.evidence_group_id):
            raise ValueError('photo support domain changed its independent native pair')

    @cached_property
    def projected_boundaries_px(self) -> tuple[FiniteInterval, FiniteInterval]:
        left, right = (self.start, self.end) if self.direction > 0 else (self.end, self.start)
        return tuple(full_native_sequence_projection(edge.full_position_interval_px,
            edge.full_direction_interval_degrees, edge.reference_trace_px, edge.physical_line_region,
            self.source_extent, self.width_axis) for edge in (left, right))

    @cached_property
    def common_interior_px(self) -> FiniteInterval | None:
        left, right = self.projected_boundaries_px
        # Shrink only by the existing closed-set arithmetic tolerance. This
        # prevents a rounded endpoint from admitting a kernel outside a line.
        low = left.maximum + LINE_REGION_ARITHMETIC_EPSILON_PX
        high = right.minimum - LINE_REGION_ARITHMETIC_EPSILON_PX
        return None if high < low else FiniteInterval(low, high)


@dataclass(frozen=True)
class PhotoSupportTexturePoint:
    """The original native texture at one unchanged selected raw peak."""

    transition_id: ObservationId
    texture: NativeBackgroundTexture
    original_transition: PhotoBoundaryTransition | None = None

    def __post_init__(self):
        if (not isinstance(self.transition_id, ObservationId)
                or not isinstance(self.texture, NativeBackgroundTexture)):
            raise ValueError('photo support changed its original native texture point')
        original = self.original_transition
        if original is not None and (not isinstance(original,PhotoBoundaryTransition)
                or original.transition_id != self.transition_id
                or original.native_background_texture != self.texture):
            raise ValueError('photo support changed the selected original raw texture sample')


@dataclass(frozen=True)
class PhotoDomainSupport:
    """A complete photo-local support proof for one unchanged Cross family.

    Every requested Frame needs a complete independent native pair, three
    local regions, a spanning original-lattice run, and a strict majority of
    correct native outside-texture votes. Missing/tied votes stay in the
    denominator. Different interpretations never contribute support votes
    to each other.
    """

    observation_id: ObservationId
    role: BoundaryRole
    query_id: str
    registered_trace_coordinates_px: tuple[int, ...]
    trace_radius_px: int
    original_transition_ids: tuple[ObservationId, ...]
    points: tuple[PhotoSupportTexturePoint, ...]
    domains: tuple[NativePhotoSupportDomain, ...]
    original_observation: PhotoBoundaryObservation | None = None
    original_query: PhotoBoundaryMeasurementQuery | None = None
    original_coverage: PhotoBoundaryCoverageReceipt | None = None

    @cached_property
    def _hash_value(self):
        return hash((self.observation_id,self.role,self.query_id,self.registered_trace_coordinates_px,
            self.trace_radius_px,self.original_transition_ids,self.points,self.domains,
            self.original_observation,self.original_query,self.original_coverage))

    def __hash__(self):
        # Candidate grouping repeatedly hashes the same immutable binding;
        # its complete proof content is hashed once in this local object.
        return self._hash_value

    def __post_init__(self):
        if (not isinstance(self.observation_id, ObservationId)
                or self.role not in (BoundaryRole.TOP, BoundaryRole.BOTTOM)
                or not isinstance(self.query_id, str) or not self.query_id
                or not self.registered_trace_coordinates_px
                or tuple(sorted(set(self.registered_trace_coordinates_px)))
                   != self.registered_trace_coordinates_px
                or any(type(value) is not int for value in self.registered_trace_coordinates_px)
                or type(self.trace_radius_px) is not int or self.trace_radius_px <= 0
                or not self.points or not self.domains
                or any(not isinstance(point, PhotoSupportTexturePoint) for point in self.points)
                or any(not isinstance(domain, NativePhotoSupportDomain) for domain in self.domains)
                or tuple(point.transition_id for point in self.points) != self.original_transition_ids
                or len(set(self.original_transition_ids)) != len(self.original_transition_ids)):
            raise ValueError('photo-local support omitted its original family or query')
        first = self.domains[0]
        if (tuple(domain.frame_ordinal for domain in self.domains)
                != tuple(range(1, len(first.role_observation_ids)//2+1))
                or any((domain.source_extent, domain.width_axis, domain.direction,
                        domain.role_observation_ids) !=
                       (first.source_extent, first.width_axis, first.direction,
                        first.role_observation_ids) for domain in self.domains)):
            raise ValueError('photo-local support borrowed or omitted a requested native Frame')
        if any(boundary.original_native_edge is None for domain in self.domains
               for boundary in (domain.start,domain.end)):
            raise ValueError('photo-local authority omitted the original native edge ledger')
        original = self.original_observation
        if (not isinstance(original,PhotoBoundaryObservation)
                or original.observation_id != self.observation_id or original.role != self.role
                or original.transition_ids != self.original_transition_ids
                or any(point.original_transition is None for point in self.points)):
            raise ValueError('photo-local authority omitted its complete original Cross family')
        query = self.original_query
        coverage = self.original_coverage
        expected_purpose = QueryPurpose.TOP_CORRIDOR if self.role == BoundaryRole.TOP else QueryPurpose.BOTTOM_CORRIDOR
        if (not isinstance(query,PhotoBoundaryMeasurementQuery)
                or not isinstance(coverage,PhotoBoundaryCoverageReceipt)
                or query.query_id != self.query_id or coverage.query_id != self.query_id
                or query.purpose != expected_purpose or not coverage.complete
                or query.trace_positions_px != self.registered_trace_coordinates_px
                or coverage.registered_trace_count != len(query.trace_positions_px)
                or original.queried_trace_count != len(query.trace_positions_px)
                or self.trace_radius_px != SPEC.local_window_px(query.trace_axis_scale_px_per_mm.maximum)):
            raise ValueError('photo-local authority changed its complete original query or coverage')
        from .native_background_texture import native_background_texture_query
        if any(native_background_texture_query(first.source_extent,query,point.original_transition,SPEC)
               != point.texture.query for point in self.points):
            raise ValueError('photo-local authority changed the original registered texture kernel')
        raw = {point.original_transition.trace_coordinate_px:point.original_transition for point in self.points}
        if (tuple(sorted(raw)) != original.trace_coordinates_px
                or tuple(raw[trace].physical_position_interval_px for trace in original.trace_coordinates_px)
                   != original.trace_position_intervals_px):
            raise ValueError('photo-local support replaced an original raw interval or family member')
        region = original.physical_line_region
        if (region is None or original.line.support_projection_px
                != FiniteInterval(float(original.trace_coordinates_px[0]),float(original.trace_coordinates_px[-1]))):
            raise ValueError('photo-local support lost its complete original physical line domain')
        for trace,point in raw.items():
            projected = region.project(float(trace))
            interval = point.physical_position_interval_px
            if (projected.minimum < interval.minimum-LINE_REGION_ARITHMETIC_EPSILON_PX
                    or projected.maximum > interval.maximum+LINE_REGION_ARITHMETIC_EPSILON_PX):
                raise ValueError('photo-local support dropped an original raw physical constraint')
        height_axis = BoundaryAxis.Y if first.width_axis == BoundaryAxis.X else BoundaryAxis.X
        registered = frozenset(self.registered_trace_coordinates_px)
        traces = []
        for point in self.points:
            query = point.texture.query
            if (query.query_id != self.query_id or query.source_extent != first.source_extent
                    or query.boundary_axis != height_axis
                    or query.trace_radius_px != self.trace_radius_px
                    or query.trace_coordinate_px not in registered):
                raise ValueError('photo-local support changed the original texture kernel')
            traces.append(query.trace_coordinate_px)
        if len(set(traces)) != len(traces):
            raise ValueError('photo-local support counted different raw peaks on the same trace')

    @cached_property
    def frame_support(self) -> tuple[tuple[int, int, int, int, bool], ...]:
        """Return ordinal, regions, local points, correct votes, complete run."""
        expected_side = -1 if self.role == BoundaryRole.TOP else 1
        results = []
        for domain in self.domains:
            interior = domain.common_interior_px
            if interior is None:
                results.append((domain.frame_ordinal, 0, 0, 0, False))
                continue
            lattice = tuple(trace for trace in self.registered_trace_coordinates_px
                if trace-self.trace_radius_px >= interior.minimum
                and trace+self.trace_radius_px <= interior.maximum)
            lattice_set = set(lattice)
            # Retain all local original points in the vote denominator,
            # including unavailable or tied texture. Only measured points
            # can provide the three independent coverage regions.
            local = tuple(point for point in self.points
                if point.texture.query.trace_coordinate_px in lattice_set)
            observed = tuple(sorted(point.texture.query.trace_coordinate_px for point in local
                if point.texture.state == EvidenceState.SUPPORTED))
            regions = independent_spatial_support_count(lattice, observed)
            complete = (trace_support_is_one_connected_run(lattice, observed, spec=SPEC)
                and source_spanning_continuous_trace_support(lattice, observed, spec=SPEC))
            correct = sum(point.texture.background_preference_side == expected_side for point in local)
            results.append((domain.frame_ordinal, regions, len(local), correct, complete))
        return tuple(results)

    @cached_property
    def supported(self) -> bool:
        domains = self.domains if self.domains[0].direction > 0 else tuple(reversed(self.domains))
        interiors = tuple(domain.common_interior_px for domain in domains)
        if any(interior is None for interior in interiors) or any(
                left.maximum >= right.minimum for left,right in zip(interiors,interiors[1:])):
            return False
        return bool(self.frame_support) and all(
            regions == SPATIAL_SUPPORT_REGION_COUNT and count > 0
            and 2*correct > count and complete
            for _, regions, count, correct, complete in self.frame_support
        )

    def matches_sequence(self, fit) -> bool:
        return (fit.template.direction == self.domains[0].direction
            and tuple(None if binding is None else binding.observation_id
                      for binding in fit.role_bindings) == self.domains[0].role_observation_ids)


def native_photo_support_role_facts(fit, direct):
    """Require every role's independent coordinate facts before reading line geometry."""
    if fit is None or direct is None or any(binding is None for binding in fit.role_bindings):
        return ()
    from .template_model import OverlapRelation
    if any(isinstance(relation, OverlapRelation) for relation in fit.adjacency_relations):
        return ()
    by_role = {fact.role_index: fact for fact in direct.facts}
    facts = tuple(by_role.get(index) for index in range(len(fit.role_bindings)))
    for binding, fact in zip(fit.role_bindings, facts, strict=True):
        if (
            fact is None
            or not fact.has_topology_independent_coordinate_authority
            or fact.observation_id != binding.observation_id
            or fact.evidence_group_id != binding.evidence_group_id
        ):
            return ()
    if any(start.evidence_group_id == end.evidence_group_id
           for start, end in zip(facts[::2], facts[1::2], strict=True)):
        return ()
    return facts


def native_photo_support_domains(fit, direct, sequence_edges, *, source_extent, width_axis):
    """Freeze all complete native Frame domains; never substitute model W."""
    facts = native_photo_support_role_facts(fit, direct)
    if not facts:
        return ()
    by_id = {edge.observation_id: edge for edge in sequence_edges}
    if len(by_id) != len(sequence_edges):
        raise ValueError('photo support requires unique native observation identities')
    role_ids = tuple(binding.observation_id for binding in fit.role_bindings)
    domains = []
    for ordinal in range(1, fit.template.count+1):
        boundaries = []
        for index in (2*(ordinal-1), 2*(ordinal-1)+1):
            binding = fit.role_bindings[index]
            fact = facts[index]
            edge = by_id.get(binding.observation_id)
            if (edge is None
                    or edge.full_direction_interval_degrees is None
                    or edge.physical_line_region is None):
                return ()
            region = (edge.physical_line_region if edge.sequence_connection_constraint is None
                else edge.sequence_connection_constraint.physical_line_region)
            boundaries.append(PhotoSupportNativeBoundary(fact, edge.reference_trace_px,
                edge.effective_full_position_interval_px, edge.full_direction_interval_degrees, region,edge))
        domains.append(NativePhotoSupportDomain(source_extent, width_axis, fit.template.direction,
            role_ids, ordinal, *boundaries))
    return tuple(domains)


def photo_domain_support_candidate(observation, measurement, domains, *, transitions_by_id=None):
    """Bind the original raw family before checking all of its local photo votes."""
    if (not domains or not measurement.coverage.complete or not observation.transition_ids
            or observation.physical_line_region is None):
        return None
    if transitions_by_id is None:
        transitions_by_id = {point.transition_id: point for point in measurement.transitions}
    points = tuple(transitions_by_id.get(identity) for identity in observation.transition_ids)
    if any(point is None or point.native_background_texture is None for point in points):
        return None
    radius = SPEC.local_window_px(measurement.query.trace_axis_scale_px_per_mm.maximum)
    return PhotoDomainSupport(observation.observation_id, observation.role, measurement.query.query_id,
        measurement.query.trace_positions_px, radius, observation.transition_ids,
        tuple(PhotoSupportTexturePoint(point.transition_id, point.native_background_texture,point) for point in points),
        domains,observation,measurement.query,measurement.coverage)


def photo_domain_support_for_observation(observation, measurement, domains):
    """Derive a positive proof from the whole original raw family, or none."""
    proof = photo_domain_support_candidate(observation, measurement, domains)
    return proof if proof is not None and proof.supported else None
