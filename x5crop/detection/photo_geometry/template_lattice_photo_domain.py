"""Conservative photo interiors from a frozen direct or calibrated Grid scope.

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
from .template_lattice_authority import (
    direct_lattice_reference_role_intervals, global_lattice_authority_matches_fit,
)
from .template_model import (
    LatticeParameterFitBasis,
    OverlapRelation,
    SequenceBindingUse,
    SequenceFit,
)
from .template_nominal_grid_model import CalibratedNominalGridEvidence
from .template_phase_model import (
    GlobalLatticeAuthority,
    GlobalLatticeAuthorityBasis,
    PhaseFitStatus,
    GlobalLatticeConstraintKind,
)
from .template_photo_frame_support import PhotoFrameNativeInput, registered_frame_side_inputs
from .robust_line_fit import LINE_REGION_ARITHMETIC_EPSILON_PX


class PhotoFrameSpatialDomainBasis(str, Enum):
    """The pre-Cross parent used only to define a measurement scope."""

    DIRECT_LATTICE = 'direct_lattice'
    ORDERED_NATIVE_BOUNDARIES = 'ordered_native_boundaries'
    CALIBRATED_NOMINAL_GRID = 'calibrated_nominal_grid'
    DIRECT_LATTICE_ENVELOPE = 'direct_lattice_envelope'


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


def _calibrated_nominal_grid_input_available(
    fit,
    lattice_authority,
    nominal_grid_evidence,
    phase_status,
):
    """Validate only a pre-Cross calibrated Grid parent identity.

    This owner deliberately does not inspect or derive final output authority.
    An unavailable global direct lattice is valid here: the nominal Grid is a
    separate, already-supported phase-side parent for measurement scope only.
    The fit/Grid state is expected to have been independently validated by its
    upstream owner; this helper only replays typed identity and completeness
    predicates and never re-solves Grid. Matching a prior ID and anchor list
    alone is not a substitute for the report's exact phase/fit/Grid binding.
    """
    if (
        not isinstance(fit, SequenceFit)
        or lattice_authority is not None
        and not isinstance(lattice_authority, GlobalLatticeAuthority)
        or not isinstance(nominal_grid_evidence, CalibratedNominalGridEvidence)
        or nominal_grid_evidence.state != EvidenceState.SUPPORTED
        or phase_status != PhaseFitStatus.RESOLVED
        or fit.lattice_parameter_fit_basis
        != LatticeParameterFitBasis.CALIBRATED_NOMINAL_GRID
    ):
        return False
    state = fit.calibrated_nominal_grid_fit_state
    if state is None or not state.phase_anchor_role_indices:
        return False
    if (
        nominal_grid_evidence.prior_id != state.prior_id
        or nominal_grid_evidence.phase_anchor_role_indices
        != state.phase_anchor_role_indices
        or nominal_grid_evidence.phase_anchor_observation_ids
        != state.phase_anchor_observation_ids
        or nominal_grid_evidence.unobserved_frame_ordinals
        != fit.completely_unobserved_frame_ordinals
    ):
        return False
    if (
        len(fit.model_full_role_intervals_px) != 2 * fit.template.count
        or any(
            not isinstance(interval, FiniteInterval)
            for interval in fit.model_full_role_intervals_px
        )
    ):
        return False
    phase_anchor_indices = tuple(
        index
        for index, binding in enumerate(fit.role_bindings)
        if binding is not None and binding.use == SequenceBindingUse.PHASE_ANCHOR
    )
    if phase_anchor_indices != state.phase_anchor_role_indices:
        return False
    for index, observation_id in zip(
        state.phase_anchor_role_indices,
        state.phase_anchor_observation_ids,
        strict=True,
    ):
        binding = fit.role_bindings[index]
        if (
            binding is None
            or binding.use != SequenceBindingUse.PHASE_ANCHOR
            or binding.observation_id != observation_id
        ):
            return False
    if any(
        isinstance(relation, OverlapRelation)
        for relation in fit.adjacency_relations
    ):
        return False
    return True


def lattice_photo_frame_input_bounds(
    fit,
    lattice_authority,
    sequence_edges,
    *,
    nominal_grid_evidence=None,
    phase_status=None,
):
    """Forecast structure and full native vertex visits before projection."""
    nominal_requested = (
        nominal_grid_evidence is not None or phase_status is not None
    )
    if nominal_requested:
        if not _calibrated_nominal_grid_input_available(
            fit,
            lattice_authority,
            nominal_grid_evidence,
            phase_status,
        ):
            return None
    elif not _direct_lattice_input_available(fit, lattice_authority):
        return None
    roles = len(fit.role_bindings)
    native = sum(binding is not None for binding in fit.role_bindings)
    edges = {edge.observation_id: edge for edge in sequence_edges}
    if len(edges) != len(sequence_edges):
        return None
    vertices = 0
    for binding in fit.role_bindings:
        edge = None if binding is None else edges.get(binding.observation_id)
        if edge is None:
            if nominal_requested and binding is not None:
                return None
            continue
        if nominal_requested:
            direction = edge.full_direction_interval_degrees
            if (
                direction is None
                or direction.minimum
                < -PHOTO_BOUNDARY_MEASUREMENT_SPEC.maximum_measurable_line_angle_degrees
                or direction.maximum
                > PHOTO_BOUNDARY_MEASUREMENT_SPEC.maximum_measurable_line_angle_degrees
                or not math.isfinite(edge.reference_trace_px)
                or binding.use == SequenceBindingUse.PHASE_ANCHOR
                and edge.physical_line_region is None
            ):
                return None
        original = edge.physical_line_region
        connected = edge.sequence_connection_constraint
        vertices += (0 if original is None else len(original.vertices))
        vertices += (0 if connected is None else len(connected.physical_line_region.vertices))
    if nominal_requested:
        references = tuple(
            edge.reference_trace_px
            for binding in fit.role_bindings
            if binding is not None
            for edge in (edges[binding.observation_id],)
        )
        if not references or len(set(references)) != 1:
            return None
    constraint_count = (
        0 if lattice_authority is None else len(lattice_authority.constraints)
    )
    work = 512 + 64 * (roles + native + constraint_count)
    work += 32 * vertices
    work += 8 * roles * roles * max(1, native)
    retained = 16384 + 2048 * roles + 1024 * native
    if not nominal_requested:
        # Reserve the fixed rank-three estimator, each role's projection of
        # the entire constraint set, and both passes over measured gap prefixes.
        work += 1024 + 256 * constraint_count * (roles + 1) + 64 * roles * roles
        retained += 2048 + 64 * (roles + constraint_count)
    if nominal_requested:
        # The new scope retains only immutable parent references. Charge the
        # actual Grid/evidence/anchor/role/fact metadata touched by validation
        # and the existing full-role/native vertex accounting; no pixel payload
        # or solver state is added here.
        constraints = constraint_count
        evidence = nominal_grid_evidence
        metadata = (
            1
            + constraints
            + len(evidence.phase_anchor_role_indices)
            + len(evidence.phase_anchor_observation_ids)
            + len(evidence.inferred_adjacency_ordinals)
            + len(evidence.unobserved_frame_ordinals)
            + len(evidence.covering_query_ids)
            + roles
            + native
        )
        work += 64 * metadata
        retained += 512 + 128 * metadata
    return work, retained


@dataclass(frozen=True)
class QualifiedLatticePhotoFrameInput:
    """Original qualified coordinates, without consuming any Cross result.

    ``CALIBRATED_NOMINAL_GRID`` retains the supported phase-side Grid proof
    and resolved phase status as immutable parent metadata.  It never becomes
    output authority and uses the existing full-role interval projection. The
    parent fit/Grid state is supplied by an upstream validated owner; this
    class does not re-solve Grid or turn matching scalar IDs into authority.
    """

    fit: SequenceFit
    lattice_authority: GlobalLatticeAuthority | None
    direct_role_authority: DirectRoleBindingAuthority
    native_inputs: tuple[PhotoFrameNativeInput, ...]
    basis: PhotoFrameSpatialDomainBasis = PhotoFrameSpatialDomainBasis.DIRECT_LATTICE
    nominal_grid_evidence: CalibratedNominalGridEvidence | None = None
    phase_status: PhaseFitStatus | None = None

    def __post_init__(self):
        fit, lattice, direct = self.fit, self.lattice_authority, self.direct_role_authority
        nominal_basis = self.basis == PhotoFrameSpatialDomainBasis.CALIBRATED_NOMINAL_GRID
        direct_envelope = self.basis == PhotoFrameSpatialDomainBasis.DIRECT_LATTICE_ENVELOPE
        nominal_requested = (
            self.nominal_grid_evidence is not None or self.phase_status is not None and not direct_envelope
        )
        if (
            not isinstance(direct, DirectRoleBindingAuthority)
            or not isinstance(self.basis, PhotoFrameSpatialDomainBasis)
            or direct_envelope and (self.phase_status != PhaseFitStatus.RESOLVED
                                    or direct.state == EvidenceState.CONTRADICTED)
            or nominal_basis and not nominal_requested
            or not nominal_basis and nominal_requested
        ):
            raise ValueError('photo lattice scope requires its original rank-three direct system')
        if nominal_basis:
            if (
                not _calibrated_nominal_grid_input_available(
                    fit,
                    lattice,
                    self.nominal_grid_evidence,
                    self.phase_status,
                )
                or direct.state == EvidenceState.CONTRADICTED
            ):
                raise ValueError('photo lattice scope lacks its resolved calibrated Grid parent')
        elif not _direct_lattice_input_available(fit, lattice):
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
            direction = native.sampling_direction_degrees
            if (native.fact != facts[native.role_index]
                    or native.observation.observation_id != binding.observation_id
                    or native.evidence_group_id != binding.evidence_group_id
                    or direction is None or direction.minimum < -limit or direction.maximum > limit
                    or not math.isfinite(edge.reference_trace_px)
                    or self.basis in {
                        PhotoFrameSpatialDomainBasis.DIRECT_LATTICE,
                        PhotoFrameSpatialDomainBasis.CALIBRATED_NOMINAL_GRID,
                    }
                    and binding.use == SequenceBindingUse.PHASE_ANCHOR
                    and (
                        not native.coordinate_authorized
                        or self.basis == PhotoFrameSpatialDomainBasis.CALIBRATED_NOMINAL_GRID
                        and not native.fact.has_width_independent_coordinate_authority
                    )):
                raise ValueError('photo lattice scope changed a native coordinate or its original authority')
            if native.partial_contact is not None:
                index=native.role_index
                peer=index+1 if index%2 else index-1
                if (not 0<=peer<len(fit.role_bindings) or fit.role_bindings[peer] is None
                        or native.partial_contact.other_observation_id!=fit.role_bindings[peer].observation_id):
                    raise ValueError('photo lattice scope borrowed an unrelated separator contact')
        if not self.native_inputs or len({item.observation.reference_trace_px for item in self.native_inputs}) != 1:
            raise ValueError('photo lattice scope requires one original coordinate reference')
        if direct_envelope:
            authorized = {item.role_index for item in self.native_inputs if item.coordinate_authorized}
            if any(constraint.role_index not in authorized for constraint in lattice.constraints
                   if constraint.kind == GlobalLatticeConstraintKind.DIRECT_ROLE_COORDINATE):
                raise ValueError('direct lattice envelope requires every independent original anchor')
        if (self.basis == PhotoFrameSpatialDomainBasis.ORDERED_NATIVE_BOUNDARIES
                and self.ordered_role_intervals_px is None):
            raise ValueError('ordered photo scope lacks independent bounds for every role')

    @cached_property
    def ordered_role_intervals_px(self):
        return ordered_native_role_intervals(self.fit, self.native_inputs)

    @property
    def role_intervals_px(self):
        if self.basis == PhotoFrameSpatialDomainBasis.ORDERED_NATIVE_BOUNDARIES:
            return self.ordered_role_intervals_px
        if self.basis == PhotoFrameSpatialDomainBasis.DIRECT_LATTICE_ENVELOPE:
            return self.direct_role_intervals_px
        return self.fit.model_full_role_intervals_px

    @cached_property
    def direct_role_intervals_px(self):
        measured = direct_lattice_reference_role_intervals(self.fit, self.lattice_authority)
        # The measured direct scope retains the full original Grid family.
        # An unqualified native side is also retained as protection below.
        return tuple(FiniteInterval(min(current.minimum, observed.minimum), max(current.maximum, observed.maximum))
                     for current, observed in zip(self.fit.model_full_role_intervals_px, measured, strict=True))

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
        return lattice_photo_frame_input_bounds(
            self.fit,
            self.lattice_authority,
            edges,
            nominal_grid_evidence=self.nominal_grid_evidence,
            phase_status=self.phase_status if self.basis == PhotoFrameSpatialDomainBasis.CALIBRATED_NOMINAL_GRID else None,
        )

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
                item.observation.observation_id) for item in self.native_inputs),
            self.nominal_grid_evidence, self.phase_status))

    def __hash__(self):
        return self._hash_value


@dataclass(frozen=True)
class LatticePhotoFrameDomain:
    """An all-states interior inside one frozen phase-side hypothesis."""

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


def prepare_lattice_photo_frame_domains(
    fit,
    direct,
    lattice,
    sequence_edges,
    *,
    source_extent,
    width_axis,
    nominal_grid_evidence=None,
    phase_status=None,
    separator_rails=None,
    allow_direct_boundary_envelope=False,
):
    """Preserve an executed proof body even when its full interior is empty."""
    nominal_requested = (
        nominal_grid_evidence is not None or phase_status is not None
    )
    if not isinstance(direct, DirectRoleBindingAuthority):
        return None, ()
    if nominal_requested:
        if (
            not _calibrated_nominal_grid_input_available(
                fit,
                lattice,
                nominal_grid_evidence,
                phase_status,
            )
            or direct.state == EvidenceState.CONTRADICTED
        ):
            return None, ()
        basis = PhotoFrameSpatialDomainBasis.CALIBRATED_NOMINAL_GRID
    elif not _direct_lattice_input_available(fit, lattice):
        return None, ()
    else:
        basis = PhotoFrameSpatialDomainBasis.DIRECT_LATTICE
    facts = {fact.role_index: fact for fact in direct.facts}
    bound_indices = tuple(
        index for index, binding in enumerate(fit.role_bindings) if binding is not None
    )
    if nominal_requested and tuple(facts) != bound_indices:
        return None, ()
    native = registered_frame_side_inputs(fit,direct,sequence_edges,None if nominal_requested else separator_rails)
    ordered = False
    for item in native:
        binding = fit.role_bindings[item.role_index]
        edge,fact = item.observation,item.fact
        if nominal_requested:
            if (
                fact is None
                or fact.observation_id != binding.observation_id
                or fact.evidence_group_id != binding.evidence_group_id
            ):
                return None, ()
            if binding.use == SequenceBindingUse.PHASE_ANCHOR:
                if (not fact.has_width_independent_coordinate_authority
                        or edge.physical_line_region is None):
                    return None, ()
        if binding.use == SequenceBindingUse.PHASE_ANCHOR and (
                fact is None or not fact.has_topology_independent_coordinate_authority
                or edge.physical_line_region is None):
            ordered = True
    limit = PHOTO_BOUNDARY_MEASUREMENT_SPEC.maximum_measurable_line_angle_degrees
    if not isinstance(source_extent, WorkspaceExtent) or not isinstance(width_axis, BoundaryAxis):
        return None, ()
    length = source_extent.height if width_axis == BoundaryAxis.X else source_extent.width
    if (not native or len({item.observation.reference_trace_px for item in native}) != 1
            or any(item.sampling_direction_degrees.minimum < -limit
                   or item.sampling_direction_degrees.maximum > limit
                   or not -0.5 <= item.observation.reference_trace_px <= length - 0.5
                   for item in native)):
        return None, ()
    direct_envelope = False
    if ordered and ordered_native_role_intervals(fit, tuple(native)) is None:
        if not allow_direct_boundary_envelope or nominal_requested or direct.state == EvidenceState.CONTRADICTED:
            return None, ()
        authorized = {item.role_index for item in native if item.coordinate_authorized}
        if any(item.role_index not in authorized for item in lattice.constraints
               if item.kind == GlobalLatticeConstraintKind.DIRECT_ROLE_COORDINATE):
            return None, ()
        direct_envelope = True
        basis = PhotoFrameSpatialDomainBasis.DIRECT_LATTICE_ENVELOPE
    elif ordered and not nominal_requested:
        basis = PhotoFrameSpatialDomainBasis.ORDERED_NATIVE_BOUNDARIES
    evidence = QualifiedLatticePhotoFrameInput(
        fit,
        lattice,
        direct,
        tuple(native),
        basis,
        nominal_grid_evidence=nominal_grid_evidence,
        phase_status=PhaseFitStatus.RESOLVED if direct_envelope else phase_status,
    )
    domains = tuple(LatticePhotoFrameDomain(source_extent, width_axis, evidence, ordinal)
                    for ordinal in range(1, fit.template.count + 1))
    ordered = domains if fit.template.direction > 0 else tuple(reversed(domains))
    interiors = tuple(domain.common_interior_px for domain in ordered)
    if (any(interior is None for interior in interiors)
            or any(left.maximum >= right.minimum for left, right in zip(interiors, interiors[1:]))):
        return evidence, ()
    return evidence, domains


def lattice_photo_frame_domains(
    fit,
    direct,
    lattice,
    sequence_edges,
    *,
    source_extent,
    width_axis,
    nominal_grid_evidence=None,
    phase_status=None,
):
    """Project every requested Frame, or expose no successful prefix."""
    return prepare_lattice_photo_frame_domains(
        fit,
        direct,
        lattice,
        sequence_edges,
        source_extent=source_extent,
        width_axis=width_axis,
        nominal_grid_evidence=nominal_grid_evidence,
        phase_status=phase_status,
    )[1]
