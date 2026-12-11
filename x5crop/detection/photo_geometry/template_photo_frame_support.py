"""Frame-scoped native photo domains, separate from global Cross permission.

A native side can locate its opposite only through this interpretation's
independently measured source W. Retained weak native coordinates can only
shrink the common interior. No fitted template coordinate enters the domain.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import cached_property

from ...domain import EvidenceState, FiniteInterval, ObservationId, WorkspaceExtent
from .model import BoundaryAxis
from .native_frame_rails import FrameRailPartialContact, FrameRailSamplingEnclosure
from .observation_types import BoundaryEdgeObservation
from .robust_line_fit import LINE_REGION_ARITHMETIC_EPSILON_PX
from .template_direct_role_authority import DirectRoleAuthorityBasis, DirectRoleAuthorityFact
from .template_frame_width import SourceFrameWidthAuthority
from .template_model import OverlapRelation, SequenceBindingUse, SourceFrameWidthAuthorityBasis
from .template_photo_support import full_native_sequence_projection


def _native_frame_measurement_width(width, frame_ordinal):
    """A measured hull may bound sampling without granting boundary authority."""
    if (not isinstance(width, SourceFrameWidthAuthority)
            or width.state != EvidenceState.SUPPORTED
            or frame_ordinal in width.supporting_frame_ordinals):
        return None
    if width.basis in {
            SourceFrameWidthAuthorityBasis.INDEPENDENT_COMPLETE_FRAMES,
            SourceFrameWidthAuthorityBasis.CONNECTED_COMPLETE_FRAMES,
        }:
        return width.width_px
    if width.basis == SourceFrameWidthAuthorityBasis.RECONCILED_DIRECT_CONSTRAINTS:
        component = width.native_complete_width_component
        if component is not None and component.is_width_independent:
            return component.projection_px
    return None


def _native_component_matches_inputs(component, edges, facts):
    """Rebind the compact component to this source's unchanged native ledger."""
    for pair in component.pairs:
        for original, full in ((pair.start_fact, pair.start_full_px), (pair.end_fact, pair.end_full_px)):
            edge = edges.get(original.observation_id)
            current = facts.get(original.role_index)
            if (edge is None or current is None
                    or current.observation_id != original.observation_id
                    or current.evidence_group_id != original.evidence_group_id
                    or not current.has_width_independent_coordinate_authority
                    or edge.effective_full_position_interval_px != full):
                return False
    return True


@dataclass(frozen=True)
class PhotoFrameNativeInput:
    """An unchanged role binding's native edge and original authority fact."""

    role_index: int
    evidence_group_id: ObservationId
    observation: BoundaryEdgeObservation
    fact: DirectRoleAuthorityFact | None
    sampling_enclosure: FrameRailSamplingEnclosure | None = None
    partial_contact: FrameRailPartialContact | None = None

    def __post_init__(self):
        if (type(self.role_index) is not int or self.role_index < 0
                or not isinstance(self.evidence_group_id, ObservationId)
                or not isinstance(self.observation, BoundaryEdgeObservation)
                or (self.observation.full_direction_interval_degrees is None) != (self.sampling_enclosure is not None)
                or self.sampling_enclosure is not None and (
                    self.sampling_enclosure.observation_id!=self.observation.observation_id
                    or self.observation.physical_line_region is not None)
                or self.partial_contact is not None and (
                    self.partial_contact.observation_id!=self.observation.observation_id
                    or self.fact is None or DirectRoleAuthorityBasis.PARTIAL_HEIGHT_SEPARATOR_PAIR not in self.fact.bases)
                or self.fact is not None and (
                    not isinstance(self.fact, DirectRoleAuthorityFact)
                    or self.fact.role_index != self.role_index
                    or self.fact.observation_id != self.observation.observation_id
                    or self.fact.has_topology_independent_coordinate_authority
                       and self.fact.evidence_group_id != self.evidence_group_id)):
            raise ValueError('photo Frame input changed its native binding or role fact')

    @property
    def coordinate_authorized(self):
        return (self.fact is not None and self.fact.has_topology_independent_coordinate_authority
            and self.observation.physical_line_region is not None)

    @property
    def sampling_direction_degrees(self):
        return (self.observation.full_direction_interval_degrees if self.sampling_enclosure is None
            else self.sampling_enclosure.direction_degrees)

    def project_whole_source(self, source_extent, width_axis):
        edge = self.observation
        measured = self.sampling_enclosure
        if measured is not None:
            return full_native_sequence_projection(measured.position_px, measured.direction_degrees,
                edge.reference_trace_px, None, source_extent, width_axis)
        region = (edge.physical_line_region if edge.sequence_connection_constraint is None
            else edge.sequence_connection_constraint.physical_line_region)
        return full_native_sequence_projection(edge.effective_full_position_interval_px,
            edge.full_direction_interval_degrees, edge.reference_trace_px, region, source_extent, width_axis)


@dataclass(frozen=True)
class PhotoFrameDomain:
    """All-states photo interior owned by one exact Frame interpretation."""

    source_extent: WorkspaceExtent
    width_axis: BoundaryAxis
    direction: int
    role_observation_ids: tuple[ObservationId | None, ...]
    phase_anchor_observation_ids: tuple[ObservationId | None, ...]
    integer_slot_offset: int
    frame_ordinal: int
    start: PhotoFrameNativeInput | None
    end: PhotoFrameNativeInput | None
    source_width_authority: SourceFrameWidthAuthority | None = None

    @cached_property
    def _hash_value(self):
        return hash((self.source_extent, self.width_axis, self.direction, self.role_observation_ids,
            self.phase_anchor_observation_ids, self.integer_slot_offset, self.frame_ordinal,
            self.start, self.end, self.source_width_authority))

    def __hash__(self):
        return self._hash_value

    def __post_init__(self):
        roles = self.role_observation_ids
        if (not isinstance(self.source_extent, WorkspaceExtent)
                or not isinstance(self.width_axis, BoundaryAxis)
                or type(self.direction) is not int or self.direction not in (-1, 1)
                or not roles or len(roles) % 2
                or any(value is not None and not isinstance(value, ObservationId)
                       for value in (*roles, *self.phase_anchor_observation_ids))
                or len(self.phase_anchor_observation_ids) != len(roles)
                or type(self.integer_slot_offset) is not int
                or type(self.frame_ordinal) is not int
                or not 1 <= self.frame_ordinal <= len(roles)//2):
            raise ValueError('photo Frame domain lost its complete interpretation')
        first = 2*(self.frame_ordinal-1)
        for index, boundary in ((first, self.start), (first+1, self.end)):
            if (boundary is None) != (roles[index] is None) or boundary is not None and (
                    not isinstance(boundary, PhotoFrameNativeInput)
                    or boundary.role_index != index
                    or boundary.observation.observation_id != roles[index]):
                raise ValueError('photo Frame domain borrowed another native role')
            if boundary is not None and boundary.partial_contact is not None:
                peer=index+1 if index%2 else index-1
                if not 0<=peer<len(roles) or boundary.partial_contact.other_observation_id!=roles[peer]:
                    raise ValueError('photo Frame domain borrowed an unrelated separator contact')
        known = tuple(boundary for boundary in (self.start, self.end)
            if boundary is not None and boundary.coordinate_authorized)
        if not known:
            raise ValueError('photo Frame domain needs an independent actual native side')
        if len(known) == 2:
            if (self.source_width_authority is not None
                    or known[0].evidence_group_id == known[1].evidence_group_id
                    or known[0].observation.observation_id == known[1].observation.observation_id):
                raise ValueError('complete native photo Frame cannot borrow or duplicate W evidence')
        else:
            width = self.source_width_authority
            if (_native_frame_measurement_width(width, self.frame_ordinal) is None
                    or width.basis == SourceFrameWidthAuthorityBasis.RECONCILED_DIRECT_CONSTRAINTS
                    and any(not boundary.fact.has_width_independent_coordinate_authority for boundary in known)
                    or width.placement_integer_slot_offset != self.integer_slot_offset
                    or width.placement_phase_anchor_observation_ids != self.phase_anchor_observation_ids
                    or len(width.supporting_role_observation_ids) != len(roles)
                    or any(identity is not None and identity != roles[index]
                           for index, identity in enumerate(width.supporting_role_observation_ids))):
                raise ValueError('inferred photo Frame side lacks its own independent measured source W')

    @cached_property
    def projected_boundaries_px(self):
        start_known = self.start is not None and self.start.coordinate_authorized
        end_known = self.end is not None and self.end.coordinate_authorized
        start = None if not start_known else self.start.project_whole_source(self.source_extent, self.width_axis)
        end = None if not end_known else self.end.project_whole_source(self.source_extent, self.width_axis)
        if not (start_known and end_known):
            width = _native_frame_measurement_width(self.source_width_authority, self.frame_ordinal)
            def shifted(interval, sign):
                return (FiniteInterval(interval.minimum+width.minimum, interval.maximum+width.maximum)
                    if sign > 0 else
                    FiniteInterval(interval.minimum-width.maximum, interval.maximum-width.minimum))
            if start_known:
                end = shifted(start, self.direction)
                retained = self.end
            else:
                start = shifted(end, -self.direction)
                retained = self.start
            if retained is not None:
                # A weak recorded boundary is never positive coordinate
                # authority. Its entire retained family still protects the
                # inferred side, so it can only remove interior samples.
                original = retained.project_whole_source(self.source_extent, self.width_axis)
                inferred = end if start_known else start
                protected = FiniteInterval(min(inferred.minimum, original.minimum),
                    max(inferred.maximum, original.maximum))
                if start_known:
                    end = protected
                else:
                    start = protected
        return (start, end) if self.direction > 0 else (end, start)

    @cached_property
    def common_interior_px(self):
        left, right = self.projected_boundaries_px
        low = left.maximum+LINE_REGION_ARITHMETIC_EPSILON_PX
        high = right.minimum-LINE_REGION_ARITHMETIC_EPSILON_PX
        return None if high < low else FiniteInterval(low, high)

    def matches_sequence(self, fit):
        return (fit.template.direction == self.direction
            and fit.phase_lattice_fit.integer_slot_offset == self.integer_slot_offset
            and tuple(None if binding is None else binding.observation_id
                      for binding in fit.role_bindings) == self.role_observation_ids
            and tuple(binding.observation_id if binding is not None
                      and binding.use == SequenceBindingUse.PHASE_ANCHOR else None
                      for binding in fit.role_bindings) == self.phase_anchor_observation_ids)


def registered_frame_side_inputs(fit, direct, sequence_edges, separator_rails=None):
    """Preserve every original binding with any separately measured source facts."""
    edges = {edge.observation_id: edge for edge in sequence_edges}
    if len(edges) != len(sequence_edges):
        raise ValueError('photo Frame domains require unique original native observations')
    measured = () if separator_rails is None else tuple(read.proof for read in separator_rails.frame_reads)
    enclosures = {proof.observation_id:proof for proof in measured if isinstance(proof,FrameRailSamplingEnclosure)}
    contacts = tuple(proof for proof in measured if isinstance(proof,FrameRailPartialContact))
    facts = {fact.role_index: fact for fact in direct.facts}
    roles = tuple(None if binding is None else binding.observation_id for binding in fit.role_bindings)
    values = []
    for index, binding in enumerate(fit.role_bindings):
        if binding is None:
            continue
        edge = edges.get(binding.observation_id)
        enclosure = enclosures.get(binding.observation_id)
        if edge is None or edge.full_direction_interval_degrees is None and enclosure is None:
            return ()
        fact = facts.get(index)
        peer = index+1 if index%2 else index-1
        partial = () if (fact is None or DirectRoleAuthorityBasis.PARTIAL_HEIGHT_SEPARATOR_PAIR not in fact.bases
                or not 0<=peer<len(roles) or roles[peer] is None) else tuple(proof for proof in contacts
                if (proof.observation_id,proof.other_observation_id)==(edge.observation_id,roles[peer]))
        values.append(PhotoFrameNativeInput(index,binding.evidence_group_id,edge,fact,
            enclosure if edge.full_direction_interval_degrees is None else None,partial[0] if len(partial)==1 else None))
    return tuple(values)


def native_photo_frame_domains(fit, direct, sequence_edges, *, source_extent, width_axis,
                               source_width_authority=None, separator_rails=None):
    """Build every requested domain before any Frame-scoped support is used."""
    if fit is None or direct is None or any(isinstance(relation, OverlapRelation)
                                           for relation in fit.adjacency_relations):
        return ()
    native = {item.role_index:item for item in registered_frame_side_inputs(fit,direct,sequence_edges,separator_rails)}
    if not native:
        return ()
    edges = {edge.observation_id: edge for edge in sequence_edges}
    facts = {fact.role_index: fact for fact in direct.facts}
    roles = tuple(None if binding is None else binding.observation_id for binding in fit.role_bindings)
    anchors = tuple(binding.observation_id if binding is not None
        and binding.use == SequenceBindingUse.PHASE_ANCHOR else None for binding in fit.role_bindings)
    domains = []
    component_checked = False
    for ordinal in range(1, fit.template.count+1):
        boundaries = native.get(2*(ordinal-1)),native.get(2*(ordinal-1)+1)
        known_count = sum(boundary is not None and boundary.coordinate_authorized for boundary in boundaries)
        if not known_count or known_count == 1 and (_native_frame_measurement_width(
                source_width_authority, ordinal) is None
                or not source_width_authority.matches_placement(fit)
                or source_width_authority.basis == SourceFrameWidthAuthorityBasis.RECONCILED_DIRECT_CONSTRAINTS
                and any(boundary is not None and boundary.coordinate_authorized
                        and not boundary.fact.has_width_independent_coordinate_authority for boundary in boundaries)):
            return ()
        if (known_count == 1 and not component_checked
                and source_width_authority.basis == SourceFrameWidthAuthorityBasis.RECONCILED_DIRECT_CONSTRAINTS):
            if not _native_component_matches_inputs(source_width_authority.native_complete_width_component, edges, facts):
                return ()
            component_checked = True
        domains.append(PhotoFrameDomain(source_extent, width_axis, fit.template.direction, roles, anchors,
            fit.phase_lattice_fit.integer_slot_offset, ordinal, *boundaries,
            source_width_authority if known_count == 1 else None))
    ordered = domains if fit.template.direction > 0 else tuple(reversed(domains))
    interiors = tuple(domain.common_interior_px for domain in ordered)
    if all(interior is not None for interior in interiors) and any(
            left.maximum >= right.minimum for left, right in zip(interiors, interiors[1:])):
        return ()
    return tuple(domains)
