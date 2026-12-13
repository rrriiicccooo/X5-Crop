"""Frozen original-pixel direction evidence for a registered Cross side.

This evidence only supplements a side's background direction.  It never
changes native geometry, spatial rank, photo ownership, or selection scope.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
import math

from ...domain import ObservationId
from .coherent_boundary_roles import (
    PreparedCoherentTraceLattice,
    coherent_background_supported_sides,
)
from .line_observations import PhysicalLineRegion
from .measurement_model import NativeBackgroundTexture, PhotoBoundaryMeasurementQuery
from .model import BoundaryRole, QueryPurpose
from .coherent_sequence_roles import coherent_role_projection_bounds


@dataclass(frozen=True)
class CoherentCrossRoleWork:
    """Whole-registration work, including every unsuccessful original line.

    The input IDs identify the entire frozen projection ledger. Conditional
    unions neither replace that ledger nor become free new role proofs.
    A failed preflight retains its requested bounds and spent planning work,
    and exposes no successful projection prefix.
    """

    query_ids: tuple[str, ...]
    input_observation_ids: tuple[ObservationId, ...]
    raw_transition_counts: tuple[int, ...]
    trace_counts: tuple[int, ...]
    observation_counts: tuple[int, ...]
    parent_reference_counts: tuple[int, ...]
    requested_planning_value_visit_bound: int
    planning_value_visit_bound: int
    requested_projection_value_visit_bound: int
    projection_value_visit_bound: int
    requested_retained_byte_bound: int
    requested_scratch_byte_bound: int
    retained_byte_bound: int
    peak_temporary_byte_bound: int
    qualified_observation_count: int
    bound_exceeded: bool
    planning_complete: bool
    maximum_value_visits: int = 0
    maximum_temporary_bytes: int = 0
    persistent_input_bytes: int = 0

    def __post_init__(self):
        counts = (self.raw_transition_counts, self.trace_counts,
                  self.observation_counts, self.parent_reference_counts)
        scalars = (self.requested_planning_value_visit_bound,
                   self.planning_value_visit_bound,
                   self.requested_projection_value_visit_bound,
                   self.projection_value_visit_bound,
                   self.requested_retained_byte_bound,
                   self.requested_scratch_byte_bound,
                   self.retained_byte_bound, self.peak_temporary_byte_bound,
                   self.qualified_observation_count, self.maximum_value_visits,
                   self.maximum_temporary_bytes, self.persistent_input_bytes)
        if (
            len(self.query_ids) != 2
            or len(set(self.query_ids)) != 2
            or any(not isinstance(value, str) or not value for value in self.query_ids)
            or any(not isinstance(value, ObservationId) for value in self.input_observation_ids)
            or len(set(self.input_observation_ids)) != len(self.input_observation_ids)
            or any(not isinstance(group, tuple) or len(group) != 2 for group in counts)
            or any(type(value) is not int or value < 0
                   for value in (*scalars, *(value for group in counts for value in group)))
            or type(self.bound_exceeded) is not bool
            or type(self.planning_complete) is not bool
            or self.planning_value_visit_bound not in (0, self.requested_planning_value_visit_bound)
            or self.projection_value_visit_bound not in (0, self.requested_projection_value_visit_bound)
            or self.retained_byte_bound > self.requested_retained_byte_bound
            or self.peak_temporary_byte_bound < self.retained_byte_bound
            or self.qualified_observation_count > len(self.input_observation_ids)
            or self.value_visit_bound > self.maximum_value_visits
        ):
            raise ValueError('coherent Cross role work lost its complete original batch')
        if self.planning_complete:
            if (self.planning_value_visit_bound != self.requested_planning_value_visit_bound
                    or sum(self.observation_counts) != len(self.input_observation_ids)):
                raise ValueError('coherent Cross planning omitted an original observation')
        elif (self.input_observation_ids or any(self.observation_counts)
              or any(self.parent_reference_counts) or self.requested_projection_value_visit_bound
              or self.projection_value_visit_bound or self.requested_retained_byte_bound
              or self.requested_scratch_byte_bound):
            raise ValueError('unstarted coherent Cross planning claimed inspected inputs')
        if self.bound_exceeded:
            expected_retained = 2048 + 128 * len(self.input_observation_ids) if self.planning_complete else 0
            expected_peak = (expected_retained + 4096 + 256 * len(self.input_observation_ids)
                             if self.planning_complete else 0)
            if (self.projection_value_visit_bound or self.qualified_observation_count
                    or self.retained_byte_bound != expected_retained
                    or self.peak_temporary_byte_bound != expected_peak
                    or self.peak_temporary_byte_bound and (
                        self.persistent_input_bytes + self.peak_temporary_byte_bound > self.maximum_temporary_bytes)):
                raise ValueError('bounded coherent Cross work exposed a favorable prefix')
        elif (not self.planning_complete
              or self.projection_value_visit_bound != self.requested_projection_value_visit_bound
              or self.persistent_input_bytes + self.peak_temporary_byte_bound > self.maximum_temporary_bytes):
            raise ValueError('complete coherent Cross work lost its paid projection')

    @property
    def value_visit_bound(self):
        return self.planning_value_visit_bound + self.projection_value_visit_bound


@dataclass(frozen=True)
class CoherentCrossRolePoint:
    """Only the original scalar/native values needed to replay a side vote.

    Peak-search arrays and fit buffers are not retained through this witness.
    The registration/report owner must bind every value to its original raw
    transition; an identity alone is not a measurement.
    """

    transition_id: ObservationId
    query_id: str
    trace_coordinate_px: int
    gradient_z: float
    tone_z: float
    texture_z: float
    native_background_texture: NativeBackgroundTexture

    def __post_init__(self):
        native = self.native_background_texture
        if (
            not isinstance(self.transition_id, ObservationId)
            or not isinstance(self.query_id, str)
            or not self.query_id
            or type(self.trace_coordinate_px) is not int
            or any(not math.isfinite(value) for value in (
                self.gradient_z, self.tone_z, self.texture_z
            ))
            or not isinstance(native, NativeBackgroundTexture)
            or native.query.query_id != self.query_id
            or native.query.trace_coordinate_px != self.trace_coordinate_px
        ):
            raise ValueError('coherent Cross point changed its original measurement')

    @classmethod
    def from_transition(cls, point):
        native = getattr(point, 'native_background_texture', None)
        if not isinstance(native, NativeBackgroundTexture):
            return None
        return cls(point.transition_id, point.query_id, point.trace_coordinate_px,
                   point.gradient_z, point.tone_z, point.texture_z, native)


@dataclass(frozen=True)
class CoherentCrossRoleSupport:
    """Replay one side from its entire original line and registered lattice."""

    observation_id: ObservationId
    role: BoundaryRole
    query: PhotoBoundaryMeasurementQuery
    lattice: PreparedCoherentTraceLattice
    transition_ids: tuple[ObservationId, ...]
    trace_coordinates_px: tuple[int, ...]
    physical_line_region: PhysicalLineRegion
    points: tuple[CoherentCrossRolePoint, ...]

    def __post_init__(self):
        purpose = {
            BoundaryRole.TOP: QueryPurpose.TOP_CORRIDOR,
            BoundaryRole.BOTTOM: QueryPurpose.BOTTOM_CORRIDOR,
        }.get(self.role)
        if (
            not isinstance(self.observation_id, ObservationId)
            or purpose is None
            or not isinstance(self.query, PhotoBoundaryMeasurementQuery)
            or self.query.purpose != purpose
            or not isinstance(self.lattice, PreparedCoherentTraceLattice)
            or self.lattice.traces != self.query.trace_positions_px
            or not isinstance(self.physical_line_region, PhysicalLineRegion)
            or not isinstance(self.points, tuple)
            or not self.points
            or any(not isinstance(point, CoherentCrossRolePoint) for point in self.points)
            or tuple(point.transition_id for point in self.points) != self.transition_ids
            or len(set(self.transition_ids)) != len(self.transition_ids)
            or any(point.query_id != self.query.query_id
                   or point.native_background_texture.query.boundary_axis != self.query.boundary_axis
                   for point in self.points)
        ):
            raise ValueError('coherent Cross role lost its complete original input')
        direction = -1 if self.role == BoundaryRole.TOP else 1
        if direction not in coherent_background_supported_sides(
            trace_lattice=self.lattice,
            edge_trace_coordinates=self.trace_coordinates_px,
            points=self.points,
            physical_line_region=self.physical_line_region,
        ):
            raise ValueError('coherent Cross role lacks complete independent direction support')

    def matches_binding(self, binding) -> bool:
        return (
            binding.observation_id == self.observation_id
            and binding.role == self.role
            and binding.trace_coordinates_px == self.trace_coordinates_px
            and binding.physical_line_region == self.physical_line_region
        )

    @property
    def retained_byte_bound(self) -> int:
        # This prices the small witnesses, complete source-query metadata and
        # shared native query/results conservatively even when already owned
        # elsewhere. Original fit/peak-search arrays are not borrowed here.
        return 4096 + 1024 * len(self.points) + 512 * len(self.lattice.traces)


def build_coherent_cross_role_support(observation, query, points, lattice):
    """Construct a certificate only after the whole registered input is paid.

    The caller supplies every parent, including a missing/unobservable one;
    failure leaves the original registration unchanged. TOP and BOTTOM are
    never exchanged, and an observed-only denominator is never substituted.
    """
    if observation.role not in (BoundaryRole.TOP, BoundaryRole.BOTTOM):
        return None
    direction = -1 if observation.role == BoundaryRole.TOP else 1
    if direction not in coherent_background_supported_sides(
        trace_lattice=lattice,
        edge_trace_coordinates=observation.trace_coordinates_px,
        points=points,
        physical_line_region=observation.physical_line_region,
    ):
        return None
    witnesses = tuple(point if isinstance(point, CoherentCrossRolePoint)
                      else CoherentCrossRolePoint.from_transition(point) for point in points)
    return CoherentCrossRoleSupport(
        observation.observation_id, observation.role, query, lattice,
        observation.transition_ids, observation.trace_coordinates_px,
        observation.physical_line_region, witnesses,
    )


def coherent_cross_role_planning_bound(observation_count, binding_count):
    if any(type(value) is not int or value < 0 for value in (observation_count, binding_count)):
        raise ValueError('coherent Cross planning requires strict original counts')
    return 256 + 128 * (observation_count + binding_count + 2)


def _can_add_coherent_role(observation, binding, trace_count):
    # Every original lattice row is in the denominator. Even unanimous
    # votes on these traces cannot form a strict majority below this bound.
    return (not binding.role_authorized and not binding.conditional_family_ids
            and observation.physical_line_region is not None
            and trace_count >= 3 and 2*len(observation.trace_coordinates_px) > trace_count)


def coherent_cross_role_resource_bounds(observations, bindings, measurements):
    """Length-only forecast; the caller must first pay the planning pass."""
    raw_counts = tuple(len(item.transitions) for item in measurements)
    trace_counts = tuple(len(item.query.trace_positions_px) for item in measurements)
    groups = tuple(tuple(item for item in observations if item.role == role)
                   for role in (BoundaryRole.TOP, BoundaryRole.BOTTOM))
    if sum(map(len, groups)) != len(observations):
        raise ValueError('coherent Cross registration contains an unregistered side')
    references = tuple(sum(len(item.transition_ids) for item in group) for group in groups)
    observation_counts = tuple(map(len, groups))
    by_id = {item.observation_id: item for item in bindings}
    eligible = tuple(tuple(item for item in group if item.observation_id in by_id
                       and _can_add_coherent_role(item, by_id[item.observation_id], trace_count))
                     for group, trace_count in zip(groups, trace_counts, strict=True))
    projection = (2 * sum(coherent_role_projection_bounds(group, raw_count, trace_count)[0]
                         for group, raw_count, trace_count in zip(
                             eligible, raw_counts, trace_counts, strict=True) if group)
                  + 1024 * sum(raw_counts) + 256 * len(bindings))
    retained = (2048 + 4224 * len(observations) + 1024 * sum(references)
                + 512 * sum(count * traces for count, traces in zip(
                    observation_counts, trace_counts, strict=True)))
    scratch = (8192 + 1024 * sum(raw_counts) + 512 * sum(references)
               + 1024 * len(observations) + 512 * sum(trace_counts))
    return projection, retained, scratch, observation_counts, references


def project_coherent_cross_roles(observations, bindings, measurements, *,
                                maximum_value_visits, maximum_temporary_bytes,
                                persistent_input_bytes=0):
    """Project the whole original registration after one shared preflight.

    Limits are the caller's remaining source allowance. Source arrays,
    existing fit geometry and the original registration are borrowed, so the
    byte limit supplied here must already exclude those live owners.
    """
    if any(type(value) is not int or value < 0 for value in (
            maximum_value_visits, maximum_temporary_bytes, persistent_input_bytes)):
        raise ValueError('coherent Cross projection requires explicit remaining source limits')
    measurements = tuple(measurements)
    if (len(measurements) != 2
            or tuple(item.query.purpose for item in measurements)
            != (QueryPurpose.TOP_CORRIDOR, QueryPurpose.BOTTOM_CORRIDOR)):
        raise ValueError('coherent Cross projection lost its two original queries')
    query_ids = tuple(item.query.query_id for item in measurements)
    raw_counts = tuple(len(item.transitions) for item in measurements)
    trace_counts = tuple(len(item.query.trace_positions_px) for item in measurements)
    planning = coherent_cross_role_planning_bound(len(observations), len(bindings))
    limits = dict(maximum_value_visits=maximum_value_visits,
                  maximum_temporary_bytes=maximum_temporary_bytes,
                  persistent_input_bytes=persistent_input_bytes)
    metadata_retained = 2048 + 128 * len(observations)
    metadata_scratch = 4096 + 256 * len(observations)
    if (planning > maximum_value_visits
            or persistent_input_bytes + metadata_retained + metadata_scratch > maximum_temporary_bytes):
        work = CoherentCrossRoleWork(query_ids, (), raw_counts, trace_counts, (0, 0), (0, 0),
            planning, 0, 0, 0, 0, 0, 0, 0, 0, True, False, **limits)
        return tuple(bindings), work

    roles = (BoundaryRole.TOP, BoundaryRole.BOTTOM)
    projection, retained, scratch, observation_counts, references = coherent_cross_role_resource_bounds(
        observations, bindings, measurements)
    input_ids = tuple(item.observation_id for item in observations)
    # Construction and the certificate's independent replay are both paid.
    # Frame identities are already frozen before this stage starts.
    if (planning + projection > maximum_value_visits
            or persistent_input_bytes + retained + scratch > maximum_temporary_bytes):
        work = CoherentCrossRoleWork(query_ids, input_ids, raw_counts, trace_counts,
            observation_counts, references, planning, planning, projection, 0,
            retained, scratch, metadata_retained, metadata_retained + metadata_scratch,
            0, True, True, **limits)
        return tuple(bindings), work

    by_id = {item.observation_id: item for item in observations}
    if len(by_id) != len(observations) or any(binding.observation_id not in by_id for binding in bindings):
        raise ValueError('coherent Cross projection changed its original line identities')
    eligible = {binding.observation_id for binding in bindings if _can_add_coherent_role(
        by_id[binding.observation_id], binding, trace_counts[roles.index(binding.role)])}
    active_roles = {binding.role for binding in bindings if binding.observation_id in eligible}
    prepared = tuple(PreparedCoherentTraceLattice.from_traces(item.query.trace_positions_px)
                     if role in active_roles else None for role, item in zip(roles, measurements, strict=True))
    raw = tuple({point.transition_id: point
                 for point in measurement.transitions} for measurement in measurements)
    if any(len(index) != count for index, count in zip(raw, raw_counts, strict=True)):
        raise ValueError('coherent Cross input reused a raw identity')
    projected = []
    positives = 0
    actual_retained = 2048 + 128 * len(observations)
    for binding in bindings:
        side = roles.index(binding.role)
        observation = by_id[binding.observation_id]
        proof = None
        if binding.observation_id in eligible and binding.coherent_role_support is None:
            proof = build_coherent_cross_role_support(observation, measurements[side].query,
                tuple(raw[side].get(identity) for identity in observation.transition_ids), prepared[side])
        if proof is None:
            projected.append(binding)
        else:
            projected.append(replace(binding, coherent_role_support=proof))
            positives += 1
            actual_retained += proof.retained_byte_bound
    if actual_retained > retained:
        raise ValueError('coherent Cross witnesses exceeded the complete retained preflight')
    work = CoherentCrossRoleWork(query_ids, input_ids, raw_counts, trace_counts,
        observation_counts, references, planning, planning, projection, projection,
        retained, scratch, actual_retained, retained + scratch, positives, False, True, **limits)
    return tuple(projected), work
