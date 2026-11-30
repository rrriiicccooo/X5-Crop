"""Conservative photo interiors from an independently closed direct lattice.

This module only projects one frozen interpretation. It neither selects that
interpretation nor turns an inferred long boundary into a native observation.
The later caller still owns complete phase, Cross and output qualification.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from functools import cached_property
import math
from types import MappingProxyType

from ...domain import EvidenceState, FiniteInterval, WorkspaceExtent
from .model import BoundaryAxis, PHOTO_BOUNDARY_MEASUREMENT_SPEC
from .template_direct_role_authority import DirectRoleBindingAuthority
from .template_lattice_authority import global_lattice_authority_matches_fit
from .template_model import OverlapRelation, SequenceBindingUse, SequenceFit
from .template_phase_model import GlobalLatticeAuthority, GlobalLatticeAuthorityBasis
from .template_photo_frame_support import PhotoFrameNativeInput
from .robust_line_fit import LINE_REGION_ARITHMETIC_EPSILON_PX


class PhotoFrameSpatialDomainBasis(str, Enum):
    DIRECT_LATTICE = 'direct_lattice'
    ORDERED_NATIVE_BOUNDARIES = 'ordered_native_boundaries'


def ordered_native_role_intervals(fit, native_inputs):
    """Bound ordered photos using actual anchors and the full format W prior.

    A measurement range grants no W or role authority. In this basis neither
    fitted phase/pitch nor partial-role coordinates constrain the range.
    Non-overlap and the original ordinal mapping remain explicit hypotheses.
    """
    count = len(fit.role_bindings)
    direction = fit.template.direction
    width = fit.template.frame_width_px
    anchors = []
    for native in native_inputs:
        if not native.coordinate_authorized:
            continue
        edge = native.observation
        projected = edge.physical_line_region.project(edge.reference_trace_px)
        values = (edge.effective_full_position_interval_px, projected)
        connection = edge.sequence_connection_constraint
        if connection is not None:
            values += (connection.physical_line_region.project(edge.reference_trace_px),)
        low, high = min(value.minimum for value in values), max(value.maximum for value in values)
        anchors.append((native.role_index, low if direction > 0 else -high,
                        high if direction > 0 else -low))
    result = []
    for index in range(count):
        lower, upper = -math.inf, math.inf
        for anchor, low, high in anchors:
            left, right = sorted((index, anchor))
            steps = range(left, right)
            minimum = sum(width.minimum if step % 2 == 0 else 0.0 for step in steps)
            # Adjacent photos have no independently measured maximum gap.
            # Do not retain a fitted local delta or a partial separator here.
            maximum = (sum(width.maximum for _ in steps)
                       if all(step % 2 == 0 for step in steps) else math.inf)
            if index >= anchor:
                lower, upper = max(lower, low + minimum), min(upper, high + maximum)
            else:
                lower, upper = max(lower, low - maximum), min(upper, high - minimum)
        if not math.isfinite(lower) or not math.isfinite(upper) or lower > upper:
            return None
        result.append(FiniteInterval(lower, upper) if direction > 0 else FiniteInterval(-upper, -lower))
    return tuple(result)


def _direct_lattice_input_available(fit, lattice_authority):
    if (not isinstance(fit, SequenceFit)
            or not isinstance(lattice_authority, GlobalLatticeAuthority)
            or lattice_authority.state != EvidenceState.SUPPORTED
            or lattice_authority.basis != GlobalLatticeAuthorityBasis.DIRECT_ROLE_SYSTEM
            or lattice_authority.direct_role_constraint_rank != 3
            or not global_lattice_authority_matches_fit(lattice_authority, fit)
            or any(isinstance(relation, OverlapRelation) for relation in fit.adjacency_relations)):
        return False
    return True


def lattice_photo_frame_input_bounds(fit, lattice_authority, sequence_edges):
    """Forecast structure and full native vertex visits before projection."""
    if not _direct_lattice_input_available(fit, lattice_authority):
        return None
    roles = len(fit.role_bindings)
    native = sum(binding is not None for binding in fit.role_bindings)
    edges = {edge.observation_id: edge for edge in sequence_edges}
    vertices = 0
    for binding in fit.role_bindings:
        edge = None if binding is None else edges.get(binding.observation_id)
        if edge is None:
            continue
        original = edge.physical_line_region
        connected = edge.sequence_connection_constraint
        vertices += (0 if original is None else len(original.vertices))
        vertices += (0 if connected is None else len(connected.physical_line_region.vertices))
    work = 512 + 64 * (roles + native + len(lattice_authority.constraints))
    work += 32 * vertices
    work += 8 * roles * roles * max(1, native)
    retained = 16384 + 2048 * roles + 1024 * native
    return work, retained


@dataclass(frozen=True)
class QualifiedLatticePhotoFrameInput:
    """Original qualified coordinates, without consuming any Cross result."""

    fit: SequenceFit
    lattice_authority: GlobalLatticeAuthority
    direct_role_authority: DirectRoleBindingAuthority
    native_inputs: tuple[PhotoFrameNativeInput, ...]
    basis: PhotoFrameSpatialDomainBasis = PhotoFrameSpatialDomainBasis.DIRECT_LATTICE

    def __post_init__(self):
        fit, lattice, direct = self.fit, self.lattice_authority, self.direct_role_authority
        if (not _direct_lattice_input_available(fit, lattice)
                or not isinstance(direct, DirectRoleBindingAuthority)
                or not isinstance(self.basis, PhotoFrameSpatialDomainBasis)):
            raise ValueError('photo lattice scope requires its original rank-three direct system')
        bound_indices = tuple(index for index, binding in enumerate(fit.role_bindings) if binding is not None)
        if tuple(item.role_index for item in self.native_inputs) != bound_indices:
            raise ValueError('photo lattice scope lost its complete original native bindings')
        facts = {fact.role_index: fact for fact in direct.facts}
        if tuple(facts) != bound_indices:
            raise ValueError('photo lattice scope lost its complete direct-role facts')
        limit = PHOTO_BOUNDARY_MEASUREMENT_SPEC.maximum_measurable_line_angle_degrees
        for native in self.native_inputs:
            binding = fit.role_bindings[native.role_index]
            edge = native.observation
            direction = edge.full_direction_interval_degrees
            if (native.fact != facts[native.role_index]
                    or native.observation.observation_id != binding.observation_id
                    or native.evidence_group_id != binding.evidence_group_id
                    or direction is None or direction.minimum < -limit or direction.maximum > limit
                    or not math.isfinite(edge.reference_trace_px)
                    or self.basis == PhotoFrameSpatialDomainBasis.DIRECT_LATTICE
                    and binding.use == SequenceBindingUse.PHASE_ANCHOR
                    and not native.coordinate_authorized):
                raise ValueError('photo lattice scope changed a native coordinate or its original authority')
        if not self.native_inputs or len({item.observation.reference_trace_px for item in self.native_inputs}) != 1:
            raise ValueError('photo lattice scope requires one original coordinate reference')
        if (self.basis == PhotoFrameSpatialDomainBasis.ORDERED_NATIVE_BOUNDARIES
                and self.ordered_role_intervals_px is None):
            raise ValueError('ordered photo scope lacks independent bounds for every role')

    @cached_property
    def ordered_role_intervals_px(self):
        return ordered_native_role_intervals(self.fit, self.native_inputs)

    @property
    def role_intervals_px(self):
        return (self.ordered_role_intervals_px
                if self.basis == PhotoFrameSpatialDomainBasis.ORDERED_NATIVE_BOUNDARIES
                else self.fit.model_full_role_intervals_px)

    @cached_property
    def native_by_role(self):
        return MappingProxyType({item.role_index: item for item in self.native_inputs})

    @property
    def reference_trace_px(self):
        return self.native_inputs[0].observation.reference_trace_px

    @cached_property
    def _resource_bounds(self):
        edges = tuple({item.observation.observation_id: item.observation
                       for item in self.native_inputs}.values())
        return lattice_photo_frame_input_bounds(self.fit, self.lattice_authority, edges)

    @property
    def retained_byte_bound(self):
        # The original fit, native payloads, facts and lattice stay source-owned.
        # Only new references, indices and projected interval/hash caches live here.
        return self._resource_bounds[1]

    @property
    def planning_visit_bound(self):
        return self._resource_bounds[0]

    @cached_property
    def _hash_value(self):
        # Equality still compares the full frozen input. Hash only its compact
        # coordinate/provenance key, without walking shared dense payloads.
        return hash((self.basis, self.fit.template.template_id, self.role_intervals_px,
            self.fit.phase_lattice_fit.integer_slot_offset, self.lattice_authority,
            self.direct_role_authority, tuple((item.role_index,item.evidence_group_id,
                item.observation.observation_id) for item in self.native_inputs)))

    def __hash__(self):
        return self._hash_value


@dataclass(frozen=True)
class LatticePhotoFrameDomain:
    """An all-states interior inside one directly closed lattice hypothesis."""

    source_extent: WorkspaceExtent
    width_axis: BoundaryAxis
    lattice_input: QualifiedLatticePhotoFrameInput
    frame_ordinal: int

    def __post_init__(self):
        if (not isinstance(self.source_extent, WorkspaceExtent)
                or not isinstance(self.width_axis, BoundaryAxis)
                or not isinstance(self.lattice_input, QualifiedLatticePhotoFrameInput)
                or type(self.frame_ordinal) is not int
                or not 1 <= self.frame_ordinal <= self.lattice_input.fit.template.count):
            raise ValueError('photo lattice domain lost its original source or Frame identity')
        length = self.source_extent.height if self.width_axis == BoundaryAxis.X else self.source_extent.width
        if not -0.5 <= self.lattice_input.reference_trace_px <= length - 0.5:
            raise ValueError('photo lattice domain changed its original source reference')

    @property
    def direction(self):
        return self.lattice_input.fit.template.direction

    @cached_property
    def role_observation_ids(self):
        return tuple(None if binding is None else binding.observation_id
                     for binding in self.lattice_input.fit.role_bindings)

    @cached_property
    def phase_anchor_observation_ids(self):
        return tuple(binding.observation_id if binding is not None
                     and binding.use == SequenceBindingUse.PHASE_ANCHOR else None
                     for binding in self.lattice_input.fit.role_bindings)

    @property
    def integer_slot_offset(self):
        return self.lattice_input.fit.phase_lattice_fit.integer_slot_offset

    @property
    def source_width_authority(self):
        return None

    @property
    def start(self):
        return self.lattice_input.native_by_role.get(2 * (self.frame_ordinal - 1))

    @property
    def end(self):
        return self.lattice_input.native_by_role.get(2 * self.frame_ordinal - 1)

    @cached_property
    def _native_projections(self):
        indices = (2 * (self.frame_ordinal - 1), 2 * self.frame_ordinal - 1)
        return MappingProxyType({index: native.project_whole_source(self.source_extent, self.width_axis)
            for index in indices
            if (native := self.lattice_input.native_by_role.get(index)) is not None})

    def _project_role(self, role_index):
        native = self.lattice_input.native_by_role.get(role_index)
        if native is not None and native.coordinate_authorized:
            return self._native_projections[role_index]
        interval = self.lattice_input.role_intervals_px[role_index]
        length = self.source_extent.height if self.width_axis == BoundaryAxis.X else self.source_extent.width
        reference = self.lattice_input.reference_trace_px
        distance = max(abs(reference + 0.5), abs(length - 0.5 - reference))
        allowance = distance * math.tan(math.radians(
            PHOTO_BOUNDARY_MEASUREMENT_SPEC.maximum_measurable_line_angle_degrees))
        model = FiniteInterval(interval.minimum - allowance, interval.maximum + allowance)
        inference = self.lattice_input.fit.frame_width_inference
        opposite_index = role_index - 1 if role_index % 2 else role_index + 1
        opposite = self.lattice_input.native_by_role.get(opposite_index)
        if (inference is not None and inference.state == EvidenceState.SUPPORTED
                and role_index in inference.inferred_role_indices
                and opposite is not None and opposite.coordinate_authorized):
            # Placement owns this side through the actual native parent and
            # the same correlated W. Preserve that whole-source family too;
            # a model marginal alone cannot erase local native departures.
            parent = self._native_projections[opposite_index]
            width = inference.width_px
            sign = self.direction if role_index % 2 else -self.direction
            inferred = (FiniteInterval(parent.minimum + width.minimum, parent.maximum + width.maximum)
                if sign > 0 else
                FiniteInterval(parent.minimum - width.maximum, parent.maximum - width.minimum))
            model = FiniteInterval(min(model.minimum, inferred.minimum), max(model.maximum, inferred.maximum))
        if native is None:
            return model
        # An unqualified retained boundary only removes usable interior.
        original = self._native_projections[role_index]
        return FiniteInterval(min(model.minimum, original.minimum), max(model.maximum, original.maximum))

    @cached_property
    def projected_boundaries_px(self):
        start, end = (self._project_role(index)
                      for index in (2 * (self.frame_ordinal - 1), 2 * self.frame_ordinal - 1))
        return (start, end) if self.direction > 0 else (end, start)

    @cached_property
    def common_interior_px(self):
        left, right = self.projected_boundaries_px
        low = left.maximum + LINE_REGION_ARITHMETIC_EPSILON_PX
        high = right.minimum - LINE_REGION_ARITHMETIC_EPSILON_PX
        return None if high < low else FiniteInterval(low, high)

    def matches_sequence(self, fit):
        return fit == self.lattice_input.fit


def prepare_lattice_photo_frame_domains(fit, direct, lattice, sequence_edges, *, source_extent, width_axis):
    """Preserve an executed proof body even when its full interior is empty."""
    if direct is None or not _direct_lattice_input_available(fit, lattice):
        return None, ()
    by_id = {edge.observation_id: edge for edge in sequence_edges}
    if len(by_id) != len(sequence_edges):
        raise ValueError('photo lattice scope needs unique original native observations')
    facts = {fact.role_index: fact for fact in direct.facts}
    native = []
    ordered = False
    for index, binding in enumerate(fit.role_bindings):
        if binding is None:
            continue
        edge = by_id.get(binding.observation_id)
        if edge is None or edge.full_direction_interval_degrees is None:
            return None, ()
        fact = facts.get(index)
        if binding.use == SequenceBindingUse.PHASE_ANCHOR and (
                fact is None or not fact.has_topology_independent_coordinate_authority
                or edge.physical_line_region is None):
            ordered = True
        native.append(PhotoFrameNativeInput(index, binding.evidence_group_id, edge, fact))
    limit = PHOTO_BOUNDARY_MEASUREMENT_SPEC.maximum_measurable_line_angle_degrees
    length = source_extent.height if width_axis == BoundaryAxis.X else source_extent.width
    if (not native or len({item.observation.reference_trace_px for item in native}) != 1
            or any(item.observation.full_direction_interval_degrees.minimum < -limit
                   or item.observation.full_direction_interval_degrees.maximum > limit
                   or not -0.5 <= item.observation.reference_trace_px <= length - 0.5
                   for item in native)):
        return None, ()
    if ordered and ordered_native_role_intervals(fit, tuple(native)) is None:
        return None, ()
    evidence = QualifiedLatticePhotoFrameInput(fit, lattice, direct, tuple(native),
        PhotoFrameSpatialDomainBasis.ORDERED_NATIVE_BOUNDARIES if ordered
        else PhotoFrameSpatialDomainBasis.DIRECT_LATTICE)
    domains = tuple(LatticePhotoFrameDomain(source_extent, width_axis, evidence, ordinal)
                    for ordinal in range(1, fit.template.count + 1))
    ordered = domains if fit.template.direction > 0 else tuple(reversed(domains))
    interiors = tuple(domain.common_interior_px for domain in ordered)
    if (any(interior is None for interior in interiors)
            or any(left.maximum >= right.minimum for left, right in zip(interiors, interiors[1:]))):
        return evidence, ()
    return evidence, domains


def lattice_photo_frame_domains(fit, direct, lattice, sequence_edges, *, source_extent, width_axis):
    """Project every requested Frame, or expose no successful prefix."""
    return prepare_lattice_photo_frame_domains(fit, direct, lattice, sequence_edges,
        source_extent=source_extent, width_axis=width_axis)[1]
