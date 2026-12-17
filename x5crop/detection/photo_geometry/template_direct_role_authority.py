"""Prove that every selected direct long-axis role may own its coordinate."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, fields, replace
from enum import Enum
from types import MappingProxyType

from ...domain import EvidenceState, FiniteInterval, ObservationId
from .measurement_model import PhotoBoundaryMeasurementSet
from .model import (
    BoundaryEvidenceState,
    BoundaryRole,
    SPATIAL_SUPPORT_REGION_COUNT,
    independent_spatial_support_count,
)
from .observation_types import (
    BoundaryEdgeMeasurementBasis,
    BoundaryEdgeObservation,
    OuterMaterialBoundaryObservation,
    SeparatorBandObservation,
)
from .separator_material import (
    normal_separator_material_bands,
    normal_separator_material_conflicts,
)
from .template_separator_support import SeparatorSupportResolution, resolve_separator_support
from .template_model import ContactRelation, SequenceFit, MAX_TEMPLATE_FIT_PASSES


class DirectRoleAuthorityBasis(str, Enum):
    SOURCE_WIDE_EDGE = "source_wide_edge"
    AGGREGATE_UNION = "aggregate_union"
    SEPARATOR_PAIR = "separator_pair"
    PARTIAL_HEIGHT_SEPARATOR_PAIR = "partial_height_separator_pair"
    OUTER_MATERIAL_BOUNDARY = "outer_material_boundary"
    NATIVE_APERTURE_SCENE_EDGE = "native_aperture_scene_edge"
    NATIVE_COMPARTMENT_SEPARATOR_EDGE = "native_compartment_separator_edge"
    NATIVE_COMPARTMENT_FACE = "native_compartment_face"
    SHARED_CONTACT_EDGE = "shared_contact_edge"


_UNCONDITIONAL_DIRECT_ROLE_BASES = frozenset(
    {
        DirectRoleAuthorityBasis.SOURCE_WIDE_EDGE,
        DirectRoleAuthorityBasis.AGGREGATE_UNION,
        DirectRoleAuthorityBasis.SEPARATOR_PAIR,
        DirectRoleAuthorityBasis.NATIVE_APERTURE_SCENE_EDGE,
        DirectRoleAuthorityBasis.NATIVE_COMPARTMENT_SEPARATOR_EDGE,
        DirectRoleAuthorityBasis.NATIVE_COMPARTMENT_FACE,
        DirectRoleAuthorityBasis.SHARED_CONTACT_EDGE,
    }
)


@dataclass(frozen=True)
class DirectRoleAuthorityFact:
    """The independent physical basis for one selected direct role."""

    role_index: int
    lane_ordinal: int
    role: BoundaryRole
    observation_id: ObservationId
    evidence_group_id: ObservationId
    independent_support_region_count: int
    bases: tuple[DirectRoleAuthorityBasis, ...]
    blocking_material_conflict_ids: tuple[ObservationId, ...]
    state: EvidenceState
    trace_coordinates_px: tuple[int, ...] = ()
    supporting_outer_material_observation_ids: tuple[
        ObservationId,
        ...,
    ] = ()
    width_excluded_material_conflict_ids: tuple[ObservationId, ...] = ()
    conflict_exclusion_width_px: FiniteInterval | None = None
    supporting_native_compartment_band_ids: tuple[ObservationId, ...] = ()
    supporting_native_compartment_face_ids: tuple[ObservationId, ...] = ()

    def __post_init__(self) -> None:
        if (
            self.role_index < 0
            or self.lane_ordinal != self.role_index // 2 + 1
            or self.role
            != (
                BoundaryRole.START
                if self.role_index % 2 == 0
                else BoundaryRole.END
            )
            or not isinstance(self.observation_id, ObservationId)
            or not isinstance(self.evidence_group_id, ObservationId)
            or not 1
            <= self.independent_support_region_count
            <= SPATIAL_SUPPORT_REGION_COUNT
            or tuple(dict.fromkeys(self.bases)) != self.bases
            or any(not isinstance(item, DirectRoleAuthorityBasis) for item in self.bases)
            or (
                DirectRoleAuthorityBasis.PARTIAL_HEIGHT_SEPARATOR_PAIR
                in self.bases
                and (
                    self.bases
                    != (
                        DirectRoleAuthorityBasis.PARTIAL_HEIGHT_SEPARATOR_PAIR,
                    )
                    or self.independent_support_region_count
                    < SPATIAL_SUPPORT_REGION_COUNT - 1
                )
            )
            or tuple(sorted(set(self.blocking_material_conflict_ids)))
            != self.blocking_material_conflict_ids
            or any(
                not isinstance(item, ObservationId)
                for item in self.blocking_material_conflict_ids
            )
            or self.state
            not in {
                EvidenceState.SUPPORTED,
                EvidenceState.CONTRADICTED,
                EvidenceState.UNAVAILABLE,
            }
            or (self.state == EvidenceState.CONTRADICTED)
            != bool(self.blocking_material_conflict_ids)
            or (self.state == EvidenceState.SUPPORTED)
            != (
                bool(self.bases)
                and not self.blocking_material_conflict_ids
            )
            or (self.state == EvidenceState.UNAVAILABLE)
            != (not self.bases and not self.blocking_material_conflict_ids)
            or (
                self.trace_coordinates_px
                and tuple(sorted(set(self.trace_coordinates_px)))
                != self.trace_coordinates_px
            )
            or any(
                not isinstance(item, int)
                for item in self.trace_coordinates_px
            )
            or tuple(
                sorted(set(self.supporting_outer_material_observation_ids))
            )
            != self.supporting_outer_material_observation_ids
            or any(
                not isinstance(item, ObservationId)
                for item in self.supporting_outer_material_observation_ids
            )
            or (
                DirectRoleAuthorityBasis.OUTER_MATERIAL_BOUNDARY
                in self.bases
            )
            != bool(self.supporting_outer_material_observation_ids)
            or (DirectRoleAuthorityBasis.NATIVE_APERTURE_SCENE_EDGE in self.bases
                and DirectRoleAuthorityBasis.OUTER_MATERIAL_BOUNDARY not in self.bases)
            or (DirectRoleAuthorityBasis.NATIVE_COMPARTMENT_SEPARATOR_EDGE in self.bases)
               != bool(self.supporting_native_compartment_band_ids)
            or tuple(sorted(set(self.supporting_native_compartment_band_ids))) != self.supporting_native_compartment_band_ids
            or (DirectRoleAuthorityBasis.NATIVE_COMPARTMENT_FACE in self.bases)
               != bool(self.supporting_native_compartment_face_ids)
            or any(not isinstance(item, ObservationId) for item in self.supporting_native_compartment_face_ids)
            or tuple(sorted(set(self.supporting_native_compartment_face_ids))) != self.supporting_native_compartment_face_ids
            or (
                DirectRoleAuthorityBasis.PARTIAL_HEIGHT_SEPARATOR_PAIR
                in self.bases
                and not self.trace_coordinates_px
            )
            or tuple(sorted(set(self.width_excluded_material_conflict_ids)))
            != self.width_excluded_material_conflict_ids
            or any(not isinstance(identity, ObservationId)
                   for identity in self.width_excluded_material_conflict_ids)
            or bool(self.width_excluded_material_conflict_ids)
            != (self.conflict_exclusion_width_px is not None)
            or self.conflict_exclusion_width_px is not None
            and (not isinstance(self.conflict_exclusion_width_px, FiniteInterval)
                 or self.conflict_exclusion_width_px.minimum <= 0)
        ):
            raise ValueError(
                "direct-role authority fact is invalid: "
                f"role={self.role_index}; "
                f"regions={self.independent_support_region_count}; "
                f"bases={tuple(item.value for item in self.bases)}; "
                f"state={self.state.value}"
            )

    @property
    def has_unconditional_coordinate_authority(self) -> bool:
        return self.state == EvidenceState.SUPPORTED and bool(
            _UNCONDITIONAL_DIRECT_ROLE_BASES.intersection(self.bases)
        )

    @property
    def has_topology_independent_coordinate_authority(self) -> bool:
        return self.state == EvidenceState.SUPPORTED and bool(
            (_UNCONDITIONAL_DIRECT_ROLE_BASES - {DirectRoleAuthorityBasis.SHARED_CONTACT_EDGE})
            .intersection(self.bases)
        )

    @property
    def has_width_independent_coordinate_authority(self) -> bool:
        """Distinguish an intrinsic coordinate from W-filtered alternatives."""

        return (self.has_topology_independent_coordinate_authority
                and not self.width_excluded_material_conflict_ids)


@dataclass(frozen=True)
class DirectRoleBindingAuthority:
    """Coordinate authority for every selected direct long-axis binding."""

    state: EvidenceState
    facts: tuple[DirectRoleAuthorityFact, ...]
    unsupported_role_indices: tuple[int, ...]
    reason: str | None

    def __post_init__(self) -> None:
        indices = tuple(item.role_index for item in self.facts)
        unsupported = tuple(
            item.role_index
            for item in self.facts
            if item.state != EvidenceState.SUPPORTED
        )
        expected_state = (
            EvidenceState.CONTRADICTED
            if any(
                item.state == EvidenceState.CONTRADICTED
                for item in self.facts
            )
            else EvidenceState.UNAVAILABLE
            if unsupported
            else EvidenceState.SUPPORTED
        )
        if (
            self.state != expected_state
            or indices != tuple(sorted(set(indices)))
            or self.unsupported_role_indices != unsupported
            or (self.state == EvidenceState.SUPPORTED) != (self.reason is None)
        ):
            raise ValueError("direct-role binding authority is invalid")

    @property
    def supported_role_indices(self) -> tuple[int, ...]:
        return tuple(
            item.role_index
            for item in self.facts
            if item.state == EvidenceState.SUPPORTED
        )

    @property
    def aperture_domain_required_role_indices(self) -> tuple[int, ...]:
        """Roles whose partial-height support needs a two-sided aperture domain."""

        return tuple(
            item.role_index
            for item in self.facts
            if item.state == EvidenceState.SUPPORTED
            and DirectRoleAuthorityBasis.PARTIAL_HEIGHT_SEPARATOR_PAIR
            in item.bases
        )


@dataclass(frozen=True)
class _DirectRoleAuthorityLedger:
    trace_lattice: tuple[float, ...]
    separator_resolution: SeparatorSupportResolution
    observations_by_id: dict[ObservationId, BoundaryEdgeObservation]
    support_region_counts: dict[ObservationId, int]
    source_wide_pairs: frozenset[tuple[ObservationId, ObservationId]]
    partial_height_pairs: frozenset[tuple[ObservationId, ObservationId]]
    reversed_normal_pair_conflicts: dict[
        tuple[ObservationId, ObservationId],
        tuple[ObservationId, ...],
    ]
    supported_material_roles: frozenset[tuple[ObservationId, BoundaryRole]]
    compartment_roles: dict[tuple[int, ObservationId], tuple[ObservationId, ...]]
    compartment_face_roles: dict[tuple[int, ObservationId], tuple[ObservationId, ...]]
    contradicted_component_role_conflicts: dict[
        tuple[ObservationId, BoundaryRole],
        tuple[ObservationId, ...],
    ]
    outer_material_by_id: dict[
        ObservationId,
        OuterMaterialBoundaryObservation,
    ]
    outer_material_roles: dict[
        tuple[ObservationId, BoundaryRole],
        tuple[ObservationId, ...],
    ]
    conflicts_by_edge_role: dict[
        tuple[ObservationId, BoundaryRole],
        tuple[tuple[ObservationId, ObservationId], ...],
    ]


class DirectRoleInputPreparation:
    """Source-local immutable input indexes, never a member authority result."""

    def __init__(self, observations, separator_bands, measurement_sets, outer_material_boundaries, *, guarded_ordinals=None):
        self.inputs = observations, separator_bands, measurement_sets, outer_material_boundaries
        self.guarded_ordinals = guarded_ordinals
        self._ledgers = {}
        self._projection_facts = {}
        self._intrinsic = None
        self._registered_edges = None
        self.lookup_count = self.preparation_count = self.retained_bytes = 0
        self.group_resolution_work_bound = 0
        self.group_resolution_peak_temporary_bytes = 0
        self.ledger_bytes = 4096 + 8192 * sum(len(items) for items in (
            observations, separator_bands, outer_material_boundaries))
        self.ledger_bytes += 2048 * len(separator_bands)
        if guarded_ordinals is not None:
            self.ledger_bytes += 1024 * len(guarded_ordinals.material_face_role_ids)
        self.intrinsic_bytes = 1024 * len(observations)
        self.registered_edge_bytes = 4096 + 128 * len(observations)
        self.projection_facts_bytes = 4096 + 4096 * len(observations) + 1024 * len(separator_bands)
        if separator_bands or any(item.raw_evidence_group_id is not None for item in observations):
            # Include complete material aliases, correlation members, and
            # construction scratch for at most two aggregate facts per band.
            self.projection_facts_bytes += 3072 * len(separator_bands)
        self.reserved_bytes = (MAX_TEMPLATE_FIT_PASSES * self.ledger_bytes + self.intrinsic_bytes + self.registered_edge_bytes
            + (MAX_TEMPLATE_FIT_PASSES + 1) * self.projection_facts_bytes)

    def pending_group_work_bound(self, template):
        if template in self._projection_facts or (not self.inputs[1]
                and not any(item.raw_evidence_group_id is not None for item in self.inputs[0])):
            return 0
        from .sequence_raw_groups import phase_raw_group_resolution_work_bound
        return phase_raw_group_resolution_work_bound(len(self.inputs[0]) + 3*len(self.inputs[1]))

    def intrinsic_bases(self):
        self.lookup_count += 1
        if self._intrinsic is None:
            self.preparation_count += 1
            self._intrinsic = MappingProxyType(intrinsic_direct_role_authority_bases(self.inputs[0], self.inputs[2]))
            self.retained_bytes += self.intrinsic_bytes
        return self._intrinsic

    def _check_inputs(self, observations, separator_bands, measurement_sets, outer_material_boundaries):
        given = observations, separator_bands, measurement_sets, outer_material_boundaries
        if any(left is not right and left != right for left, right in zip(self.inputs, given, strict=True)):
            raise ValueError("direct-role preparation belongs to different registered facts")

    def projection_facts_for(self, phase_input):
        self._check_inputs(phase_input.observations, phase_input.separator_bands,
            phase_input.sequence_measurement_sets, phase_input.outer_material_boundaries)
        return self._projection_facts_for_template(phase_input.template)

    def local_facts_for(self, fit, observations, separator_bands):
        self._check_inputs(observations, separator_bands, self.inputs[2], self.inputs[3])
        return self._projection_facts_for_template(fit.template)

    def local_registered_edges(self):
        """Share only the unmodified input observations across the checked local fits."""
        self.lookup_count += 1
        cost = 0
        if self._registered_edges is None:
            self._registered_edges = MappingProxyType({edge.observation_id: edge for edge in self.inputs[0]})
            self.preparation_count += 1
            self.retained_bytes += self.registered_edge_bytes
            cost = 2 * len(self.inputs[0])
        return self._registered_edges, cost

    def _projection_facts_for_template(self, template):
        self.lookup_count += 1
        facts = self._projection_facts.get(template)
        if facts is not None:
            return facts
        from .template_phase_observations import prepare_projection_facts
        self.preparation_count += 1
        group_work, group_peak = [], []
        try:
            facts = prepare_projection_facts(self.inputs[0], self.inputs[1],
                maximum_material_gap_px=template.gap_prior_px.maximum,
                registered_trace_positions_px=(self.inputs[2][0].query.trace_positions_px if self.inputs[2] else ()),
                evidence_group_work=group_work,evidence_group_peak=group_peak)
        finally:
            self.group_resolution_work_bound += sum(group_work)
            self.group_resolution_peak_temporary_bytes = max(self.group_resolution_peak_temporary_bytes,
                                                            max(group_peak,default=0))
        if len(self._projection_facts) < MAX_TEMPLATE_FIT_PASSES:
            self._projection_facts[template] = facts
            self.retained_bytes += self.projection_facts_bytes
        return facts

    def ledger_for(self, fit, observations, separator_bands, measurement_sets, outer_material_boundaries):
        self._check_inputs(observations, separator_bands, measurement_sets, outer_material_boundaries)
        given = observations, separator_bands, measurement_sets, outer_material_boundaries
        self.lookup_count += 1
        ledger = self._ledgers.get(fit.template)
        if ledger is not None:
            return ledger
        self.preparation_count += 1
        ledger = _direct_role_authority_ledger(fit, *given, guarded_ordinals=self.guarded_ordinals)
        ledger = replace(ledger, **{field.name: MappingProxyType(value)
            for field in fields(ledger) if isinstance(value := getattr(ledger, field.name), dict)})
        if len(self._ledgers) < MAX_TEMPLATE_FIT_PASSES:
            self._ledgers[fit.template] = ledger
            self.retained_bytes += self.ledger_bytes
        return ledger


def _ordered_separator_edge_pair(
    band: SeparatorBandObservation,
    direction: int,
) -> tuple[ObservationId, ObservationId]:
    """Return the physical END -> material -> START edge order."""

    if direction > 0:
        return (
            band.left_edge_observation_id,
            band.right_edge_observation_id,
        )
    return (
        band.right_edge_observation_id,
        band.left_edge_observation_id,
    )


def potential_aggregate_coordinate_role_masks(
    template, observation_ids, separator_bands, outer_material_boundaries,
    contact_edge_observations=(), overlap_edge_pair_observations=(),
):
    """Conservative optional-matching eligibility, never coordinate authority.

    Four fixed bits describe first START, internal START, internal END and
    last END. Keep every registered material pair, even one that may later
    fail qualification; Contact/Overlap are also retained conservatively.
    The complete role assessor still owns all positive and negative proofs.
    """
    masks = {}

    def add(identity, mask):
        if identity in observation_ids:
            masks[identity] = masks.get(identity, 0) | mask

    if template.count > 1:
        for band in separator_bands:
            end, start = _ordered_separator_edge_pair(band, template.direction)
            add(end, 4)
            add(start, 2)
        for item in contact_edge_observations:
            add(item.shared_edge_observation_id, 6)
        for item in overlap_edge_pair_observations:
            add(item.end_edge_observation_id, 6)
            add(item.next_start_edge_observation_id, 6)
    for item in outer_material_boundaries:
        add(item.boundary_edge_observation_id, 1 if item.role == BoundaryRole.START else 8)
    return masks


def potential_coordinate_role_matches(mask, role_index, role_count):
    """Unknown eligibility retains the original matching behavior."""
    if mask is None:
        return True
    bit = (1 if role_index == 0 else 8 if role_index == role_count - 1
           else 2 if role_index % 2 == 0 else 4)
    return bool(mask & bit)


def _trace_lattice_and_support_region_counts(
    observations: tuple[BoundaryEdgeObservation, ...],
    measurement_sets: tuple[PhotoBoundaryMeasurementSet, ...],
) -> tuple[tuple[float, ...], dict[ObservationId, int]]:
    """Return the one registered trace lattice and its per-edge coverage."""

    if not measurement_sets:
        raise ValueError("direct-role authority requires registered sequence queries")
    trace_lattice = measurement_sets[0].query.trace_positions_px
    if any(
        item.query.trace_positions_px != trace_lattice
        for item in measurement_sets[1:]
    ):
        raise ValueError("direct-role authority requires one trace lattice")
    by_id = {item.observation_id: item for item in observations}
    if len(by_id) != len(observations):
        raise ValueError("direct-role observations must be unique")
    return trace_lattice, {
        observation.observation_id: independent_spatial_support_count(
            trace_lattice,
            observation.trace_coordinates_px,
        )
        for observation in observations
    }


def intrinsic_direct_role_authority_bases(
    observations: tuple[BoundaryEdgeObservation, ...],
    measurement_sets: tuple[PhotoBoundaryMeasurementSet, ...],
) -> dict[ObservationId, tuple[DirectRoleAuthorityBasis, ...]]:
    """Identify edges that own coordinates without another selected edge.

    Separator-pair and partial-height transfer authority remain relational and
    are assessed only after a fixed role mapping exists.  This index contains
    the two observation-intrinsic bases so local refinement can ignore weak
    validation-only alternatives when an independently authoritative edge is
    already present in the same fixed role corridor.
    """

    _trace_lattice, region_counts = _trace_lattice_and_support_region_counts(
        observations,
        measurement_sets,
    )
    return _intrinsic_direct_role_bases(observations, region_counts)


def intrinsic_coordinate_bases_for_observation(observation, region_count):
    """Return only the observation-intrinsic basis, without assigning a role."""
    return tuple(
        basis
        for basis, eligible in (
            (
                DirectRoleAuthorityBasis.SOURCE_WIDE_EDGE,
                region_count == SPATIAL_SUPPORT_REGION_COUNT
                and (observation.measurement_basis == BoundaryEdgeMeasurementBasis.DIRECT_TRACE
                     or observation.native_terminal_interface_id is not None),
            ),
            (
                DirectRoleAuthorityBasis.AGGREGATE_UNION,
                observation.measurement_basis == BoundaryEdgeMeasurementBasis.DIRECT_WITH_AGGREGATE,
            ),
        )
        if eligible
    )


def _intrinsic_direct_role_bases(observations, region_counts):
    result: dict[ObservationId, tuple[DirectRoleAuthorityBasis, ...]] = {}
    for observation in observations:
        bases = intrinsic_coordinate_bases_for_observation(
            observation, region_counts[observation.observation_id])
        if bases:
            result[observation.observation_id] = bases
    return result


def contradicted_component_roles(band, component, direction):
    """Return only assignments opposed by this complete material pair."""
    if (band.material_support_region_count != SPATIAL_SUPPORT_REGION_COUNT
            or component.role_authority_state != EvidenceState.CONTRADICTED):
        return ()
    end, start = _ordered_separator_edge_pair(band, direction)
    return ((end, BoundaryRole.START), (start, BoundaryRole.END))


def _direct_role_authority_ledger(
    fit: SequenceFit,
    observations: tuple[BoundaryEdgeObservation, ...],
    separator_bands: tuple[SeparatorBandObservation, ...],
    measurement_sets: tuple[PhotoBoundaryMeasurementSet, ...],
    outer_material_boundaries: tuple[
        OuterMaterialBoundaryObservation,
        ...,
    ],
    *, guarded_ordinals=None,
) -> _DirectRoleAuthorityLedger:
    trace_lattice, region_counts = _trace_lattice_and_support_region_counts(
        observations,
        measurement_sets,
    )
    by_id = {item.observation_id: item for item in observations}
    role_authority_bands = normal_separator_material_bands(
        separator_bands,
        maximum_material_gap_px=fit.template.gap_prior_px.maximum,
    )
    edge_band_count = Counter(identity for band in separator_bands
        for identity in (band.left_edge_observation_id, band.right_edge_observation_id))
    measured_partial_pairs = set()
    for band in separator_bands:
        for extension in band.native_face_extensions:
            edge = by_id[extension.observation_id]
            complete=tuple(sorted(set(edge.trace_coordinates_px).union(
                ray.trace_px for ray in extension.supporting_rays)))
            if independent_spatial_support_count(trace_lattice,complete)!=SPATIAL_SUPPORT_REGION_COUNT:
                raise ValueError("separator face extension does not complete the original support regions")
            region_counts[extension.observation_id] = SPATIAL_SUPPORT_REGION_COUNT
        if not band.native_face_extensions or band.gap_interval_px.minimum <= 0:
            continue
        end, start = _ordered_separator_edge_pair(band, fit.template.direction)
        # Both signed faces, the original stock corridor and distinct bodies
        # were measured together. A wide interval stays an observed gap and
        # can transfer only to its original, uniquely associated partial role.
        if (edge_band_count[end] == edge_band_count[start] == 1
                and by_id[end].qualified_anchor_roles == (BoundaryRole.END,)
                and by_id[start].qualified_anchor_roles == (BoundaryRole.START,)):
            measured_partial_pairs.add((end, start))
    support_resolution = resolve_separator_support(
        observations,
        role_authority_bands,
    )
    component_by_band_id = {
        identity: component
        for component in support_resolution.components
        for identity in component.band_observation_ids
    }
    unambiguous_band_ids = {
        band.observation_id
        for band in role_authority_bands
        for component in (component_by_band_id[band.observation_id],)
        if (
            band.material_support_region_count
            < SPATIAL_SUPPORT_REGION_COUNT
            or (
                component.role_authority_state == EvidenceState.SUPPORTED
                and (
                    band.left_edge_observation_id,
                    band.right_edge_observation_id,
                )
                == component.role_authority_pair_edge_observation_ids
            )
        )
    }
    source_wide_role_band_ids = {
        band.observation_id
        for band in role_authority_bands
        for component in (component_by_band_id[band.observation_id],)
        if component.role_authority_state == EvidenceState.SUPPORTED
        and (
            band.left_edge_observation_id,
            band.right_edge_observation_id,
        )
        == component.role_authority_pair_edge_observation_ids
        and band.material_support_region_count == SPATIAL_SUPPORT_REGION_COUNT
    }
    ordered_role_authority_bands = tuple(
        (band, _ordered_separator_edge_pair(band, fit.template.direction))
        for band in role_authority_bands
        if band.observation_id in unambiguous_band_ids
    )
    source_wide_pairs = frozenset(
        ordered_pair
        for band, ordered_pair in ordered_role_authority_bands
        if band.observation_id in source_wide_role_band_ids
    )
    band_by_id = {band.observation_id:band for band in role_authority_bands}
    for component in support_resolution.components:
        members = tuple(band_by_id[identity] for identity in component.band_observation_ids)
        native_groups={band.native_film_material_group_id for band in members}
        if (len(native_groups)==1 and None not in native_groups
                and all(band.material_support_region_count==SPATIAL_SUPPORT_REGION_COUNT for band in members)):
            # Shared material gives each exact pair its own conditional
            # coordinates. The component's other endpoint choices stay live.
            source_wide_pairs |= frozenset(_ordered_separator_edge_pair(band,fit.template.direction) for band in members)
    partial_height_pairs = measured_partial_pairs | frozenset(
        ordered_pair
        for band, ordered_pair in ordered_role_authority_bands
        if band.material_support_region_count
        == SPATIAL_SUPPORT_REGION_COUNT - 1
    )
    reversed_normal_pair_conflict_sets: dict[
        tuple[ObservationId, ObservationId],
        set[ObservationId],
    ] = {}
    for band, ordered_pair in ordered_role_authority_bands:
        reversed_normal_pair_conflict_sets.setdefault(
            (ordered_pair[1], ordered_pair[0]),
            set(),
        ).add(band.observation_id)
    supported_material_roles = frozenset(
        {
            (ordered_pair[0], BoundaryRole.END)
            for band, ordered_pair in ordered_role_authority_bands
            if band.observation_id in source_wide_role_band_ids
        }
        | {
            (ordered_pair[1], BoundaryRole.START)
            for band, ordered_pair in ordered_role_authority_bands
            if band.observation_id in source_wide_role_band_ids
        }
    )
    compartment_roles_by_edge = {}
    for band in separator_bands:
        position = band.native_material_separator_position
        if position is None or band.evidence_state!=BoundaryEvidenceState.SUPPORT:
            continue
        ordinal, count, direction = position
        if (count, direction) != (fit.template.count, fit.template.direction):
            continue
        end_id, start_id = _ordered_separator_edge_pair(band, direction)
        for role_index, identity in ((2*ordinal-1, end_id), (2*ordinal, start_id)):
            compartment_roles_by_edge.setdefault(identity, {}).setdefault(role_index, set()).add(band.observation_id)
    compartment_roles = {(index, identity): tuple(sorted(ids))
        for identity, roles in compartment_roles_by_edge.items() if len(roles) == 1
        for index, ids in roles.items()}
    face_roles = {}
    if guarded_ordinals is not None and (fit.template.count, fit.template.direction) == (
            len(guarded_ordinals.partition.compartments), guarded_ordinals.direction):
        face_roles = guarded_ordinals.material_face_role_ids
    # A fork cancels positive pair authority, but not the complete material
    # observation that opposes one endpoint's selected role.  The partner is
    # not assigned an ordinal or treated as a same-role coordinate alternative.
    contradicted_component_conflict_sets: dict[
        tuple[ObservationId, BoundaryRole],
        set[ObservationId],
    ] = {}
    for band in role_authority_bands:
        component = component_by_band_id[band.observation_id]
        for key in contradicted_component_roles(band, component, fit.template.direction):
            contradicted_component_conflict_sets.setdefault(key, set()).add(
                band.observation_id
            )

    intrinsic_bases = _intrinsic_direct_role_bases(observations, region_counts)
    outer_material_role_sets: dict[
        tuple[ObservationId, BoundaryRole],
        set[ObservationId],
    ] = {}
    outer_material_by_id = {
        item.observation_id: item for item in outer_material_boundaries
    }
    if len(outer_material_by_id) != len(outer_material_boundaries):
        raise ValueError("outer material authority identities must be unique")
    for observation in outer_material_boundaries:
        for identity in (
            observation.boundary_edge_observation_id,
            observation.exterior_edge_observation_id,
        ):
            if identity not in by_id:
                raise ValueError(
                    "outer material authority references an unregistered edge"
                )
        outer_material_role_sets.setdefault(
            (
                observation.boundary_edge_observation_id,
                observation.role,
            ),
            set(),
        ).add(observation.observation_id)
    potential_authority_roles = set(supported_material_roles)
    potential_authority_roles.update(outer_material_role_sets)
    potential_authority_roles.update(
        (observation_id, role)
        for observation_id in intrinsic_bases
        for role in by_id[observation_id].qualified_anchor_roles
    )
    # A two-region band can transfer coordinate authority once, but only from
    # an intrinsically authoritative opposite edge.  Include that exact
    # potential role when deciding whether a material conflict is a legal
    # counter-explanation.
    for band, ordered_pair in ordered_role_authority_bands:
        if band.material_support_region_count != SPATIAL_SUPPORT_REGION_COUNT - 1:
            continue
        end_id, start_id = ordered_pair
        if (
            end_id in intrinsic_bases
            and (
                not by_id[end_id].qualified_anchor_roles
                or BoundaryRole.END in by_id[end_id].qualified_anchor_roles
                or (end_id, BoundaryRole.END) in supported_material_roles
            )
        ):
            potential_authority_roles.add((start_id, BoundaryRole.START))
        if (
            start_id in intrinsic_bases
            and (
                not by_id[start_id].qualified_anchor_roles
                or BoundaryRole.START in by_id[start_id].qualified_anchor_roles
                or (start_id, BoundaryRole.START) in supported_material_roles
            )
        ):
            potential_authority_roles.add((end_id, BoundaryRole.END))

    conflict_sets: dict[
        tuple[ObservationId, BoundaryRole],
        set[tuple[ObservationId, ObservationId]],
    ] = {}
    for conflict in normal_separator_material_conflicts(
        separator_bands,
        maximum_material_gap_px=fit.template.gap_prior_px.maximum,
    ):
        for edge_id, alternative_id in (
            (
                conflict.left_edge_observation_id,
                conflict.right_edge_observation_id,
            ),
            (
                conflict.right_edge_observation_id,
                conflict.left_edge_observation_id,
            ),
        ):
            alternative = by_id.get(alternative_id)
            if alternative is None:
                raise ValueError(
                    "separator material conflict references an unregistered edge"
                )
            for role in alternative.qualified_anchor_roles:
                if (alternative_id, role) in potential_authority_roles:
                    conflict_sets.setdefault((edge_id, role), set()).add(
                        (conflict.observation_id, alternative_id)
                    )
    return _DirectRoleAuthorityLedger(
        trace_lattice=trace_lattice,
        separator_resolution=support_resolution,
        observations_by_id=by_id,
        support_region_counts=region_counts,
        source_wide_pairs=source_wide_pairs,
        partial_height_pairs=frozenset(partial_height_pairs),
        reversed_normal_pair_conflicts={
            key: tuple(sorted(values))
            for key, values in reversed_normal_pair_conflict_sets.items()
        },
        supported_material_roles=supported_material_roles,
        compartment_roles=compartment_roles,
        compartment_face_roles=face_roles,
        contradicted_component_role_conflicts={
            key: tuple(sorted(values))
            for key, values in contradicted_component_conflict_sets.items()
        },
        outer_material_by_id=outer_material_by_id,
        outer_material_roles={
            key: tuple(sorted(values))
            for key, values in outer_material_role_sets.items()
        },
        conflicts_by_edge_role={
            key: tuple(
                sorted(values, key=lambda item: tuple(map(str, item)))
            )
            for key, values in conflict_sets.items()
        },
    )


def _assess_direct_role_binding_authority(
    fit: SequenceFit,
    ledger: _DirectRoleAuthorityLedger,
    *,
    authorized_source_frame_width_px: FiniteInterval | None = None,
) -> DirectRoleBindingAuthority:
    selected: dict[int, BoundaryEdgeObservation] = {}
    selected_evidence_groups: dict[int, ObservationId] = {}
    for role, binding in zip(fit.template.roles, fit.role_bindings, strict=True):
        if binding is None:
            continue
        observation = ledger.observations_by_id.get(binding.observation_id)
        if observation is None:
            raise ValueError("selected direct role is absent from the observation ledger")
        selected[role.role_index] = observation
        selected_evidence_groups[role.role_index] = binding.evidence_group_id

    def alternative_preserves_independent_width(
        role_index: int,
        alternative_id: ObservationId,
    ) -> bool:
        if authorized_source_frame_width_px is None:
            return True
        opposite_index = (
            role_index + 1 if role_index % 2 == 0 else role_index - 1
        )
        opposite = selected.get(opposite_index)
        if opposite is None:
            return True
        alternative = ledger.observations_by_id[alternative_id]
        if role_index % 2 == 0:
            start_interval = alternative.effective_full_position_interval_px
            end_interval = opposite.effective_full_position_interval_px
        else:
            start_interval = opposite.effective_full_position_interval_px
            end_interval = alternative.effective_full_position_interval_px
        if fit.template.direction > 0:
            possible_width = FiniteInterval(
                end_interval.minimum - start_interval.maximum,
                end_interval.maximum - start_interval.minimum,
            )
        else:
            possible_width = FiniteInterval(
                start_interval.minimum - end_interval.maximum,
                start_interval.maximum - end_interval.minimum,
            )
        return not (
            possible_width.maximum
            < authorized_source_frame_width_px.minimum
            or authorized_source_frame_width_px.maximum
            < possible_width.minimum
        )

    bases: dict[int, set[DirectRoleAuthorityBasis]] = {
        role_index: set() for role_index in selected
    }
    region_counts = {
        role_index: ledger.support_region_counts[observation.observation_id]
        for role_index, observation in selected.items()
    }
    shared_contact_roles: set[int] = set()
    for relation in fit.adjacency_relations:
        if not isinstance(relation, ContactRelation):
            continue
        indices = (2 * relation.relation_ordinal - 1, 2 * relation.relation_ordinal)
        bindings = tuple(fit.role_bindings[index] for index in indices)
        left, right = bindings
        if (
            left is not None
            and right is not None
            and left.observation_id == right.observation_id
            == relation.shared_edge_observation_id
            and left.evidence_group_id == right.evidence_group_id
            and left.binding_support_id == right.binding_support_id == relation.physical_edge_id
            and abs(left.canonical_position_px - right.canonical_position_px)
            <= 1.0e-9
        ):
            shared_contact_roles.update(indices)
    for role_index, count in region_counts.items():
        observation = selected[role_index]
        role = fit.template.roles[role_index].role
        native_role_qualified = (
            role in observation.qualified_anchor_roles
            or (observation.observation_id, role)
            in ledger.supported_material_roles
        )
        # A shared Contact line may own both coordinates, but only the
        # independently measured role may feed source W back into topology.
        # An unspecified raw role is not positive independent evidence at a
        # Contact boundary. Ordinary, non-Contact observations retain their
        # existing unrestricted-role convention.
        intrinsic_role_qualified = native_role_qualified or (
            not observation.qualified_anchor_roles and role_index not in shared_contact_roles)
        role_qualified = intrinsic_role_qualified or role_index in shared_contact_roles
        if (
            role_qualified
            and count == SPATIAL_SUPPORT_REGION_COUNT
            and (observation.measurement_basis == BoundaryEdgeMeasurementBasis.DIRECT_TRACE
                 or observation.native_terminal_interface_id is not None
                 and role_index in (0, len(fit.role_bindings) - 1))
        ):
            bases[role_index].add(DirectRoleAuthorityBasis.SOURCE_WIDE_EDGE
                if intrinsic_role_qualified else DirectRoleAuthorityBasis.SHARED_CONTACT_EDGE)
        if (
            role_qualified
            and observation.measurement_basis
            == BoundaryEdgeMeasurementBasis.DIRECT_WITH_AGGREGATE
        ):
            bases[role_index].add(DirectRoleAuthorityBasis.AGGREGATE_UNION
                if intrinsic_role_qualified else DirectRoleAuthorityBasis.SHARED_CONTACT_EDGE)
        if (role_index, observation.observation_id) in ledger.compartment_roles:
            bases[role_index].add(DirectRoleAuthorityBasis.NATIVE_COMPARTMENT_SEPARATOR_EDGE)
        if (role_index, observation.observation_id) in ledger.compartment_face_roles:
            bases[role_index].add(DirectRoleAuthorityBasis.NATIVE_COMPARTMENT_FACE)
        outer_role_index = (
            0 if role == BoundaryRole.START else len(fit.template.roles) - 1
        )
        if (
            role_index == outer_role_index
            and (observation.observation_id, role)
            in ledger.outer_material_roles
        ):
            bases[role_index].add(
                DirectRoleAuthorityBasis.OUTER_MATERIAL_BOUNDARY
            )
            if any(ledger.outer_material_by_id[identity].native_aperture_scene_id is not None
                   for identity in ledger.outer_material_roles[(observation.observation_id, role)]):
                bases[role_index].add(DirectRoleAuthorityBasis.NATIVE_APERTURE_SCENE_EDGE)

    for adjacency_index in range(max(0, fit.template.count - 1)):
        end_index = 2 * adjacency_index + 1
        start_index = end_index + 1
        end = selected.get(end_index)
        start = selected.get(start_index)
        if end is None or start is None:
            continue
        selected_pair = (end.observation_id, start.observation_id)
        if selected_pair in ledger.source_wide_pairs:
            bases[end_index].add(DirectRoleAuthorityBasis.SEPARATOR_PAIR)
            bases[start_index].add(DirectRoleAuthorityBasis.SEPARATOR_PAIR)

    # A two-region material band may transfer authority from one independently
    # authoritative side to the other side of a normal or independently
    # measured adjacency. The pass is deliberately non-recursive.
    for adjacency_index in range(max(0, fit.template.count - 1)):
        end_index = 2 * adjacency_index + 1
        start_index = end_index + 1
        end = selected.get(end_index)
        start = selected.get(start_index)
        if end is None or start is None:
            continue
        selected_pair = (end.observation_id, start.observation_id)
        if (
            selected_pair not in ledger.partial_height_pairs
            or selected_pair in ledger.source_wide_pairs
            or region_counts[end_index] < SPATIAL_SUPPORT_REGION_COUNT - 1
            or region_counts[start_index] < SPATIAL_SUPPORT_REGION_COUNT - 1
        ):
            continue
        end_unconditional = bool(
            bases[end_index] & _UNCONDITIONAL_DIRECT_ROLE_BASES
        )
        start_unconditional = bool(
            bases[start_index] & _UNCONDITIONAL_DIRECT_ROLE_BASES
        )
        if end_unconditional and not start_unconditional:
            bases[start_index].add(
                DirectRoleAuthorityBasis.PARTIAL_HEIGHT_SEPARATOR_PAIR
            )
        elif start_unconditional and not end_unconditional:
            bases[end_index].add(
                DirectRoleAuthorityBasis.PARTIAL_HEIGHT_SEPARATOR_PAIR
            )

    reversed_pair_conflicts_by_role: dict[int, tuple[ObservationId, ...]] = {}
    for adjacency_index in range(max(0, fit.template.count - 1)):
        end_index = 2 * adjacency_index + 1
        start_index = end_index + 1
        end = selected.get(end_index)
        start = selected.get(start_index)
        if end is None or start is None:
            continue
        conflicts = ledger.reversed_normal_pair_conflicts.get(
            (end.observation_id, start.observation_id),
            (),
        )
        if conflicts:
            reversed_pair_conflicts_by_role[end_index] = conflicts
            reversed_pair_conflicts_by_role[start_index] = conflicts

    blocking_conflicts: dict[int, tuple[ObservationId, ...]] = {}
    width_excluded_conflicts: dict[int, tuple[ObservationId, ...]] = {}
    for role_index, observation in selected.items():
        selected_role = fit.template.roles[role_index].role
        alternative_conflicts = (
            tuple(
                conflict_id
                for conflict_id, alternative_id
                in ledger.conflicts_by_edge_role.get(
                    (observation.observation_id, selected_role),
                    (),
                )
                if alternative_preserves_independent_width(
                    role_index,
                    alternative_id,
                )
            )
            if (observation.observation_id, selected_role)
            not in ledger.supported_material_roles
            else ()
        )
        blocking_conflicts[role_index] = tuple(
            sorted(
                set(alternative_conflicts)
                | set(reversed_pair_conflicts_by_role.get(role_index, ()))
                | set(ledger.contradicted_component_role_conflicts.get(
                    (observation.observation_id, selected_role), (),
                ))
            )
        )
        width_excluded_conflicts[role_index] = tuple(sorted({
            conflict_id
            for conflict_id, _alternative_id in ledger.conflicts_by_edge_role.get(
                (observation.observation_id, selected_role), (),
            )
            if conflict_id not in alternative_conflicts
        })) if (observation.observation_id, selected_role) not in ledger.supported_material_roles else ()

    def authority_evidence_group_id(role_index: int) -> ObservationId:
        outer_ids = ledger.outer_material_roles.get(
            (
                selected[role_index].observation_id,
                fit.template.roles[role_index].role,
            ),
            (),
        )
        if bases[role_index] == {
            DirectRoleAuthorityBasis.OUTER_MATERIAL_BOUNDARY
        }:
            if len(outer_ids) != 1:
                raise ValueError(
                    "outer material role must have one evidence group"
                )
            return ledger.outer_material_by_id[
                outer_ids[0]
            ].evidence_group_id
        return selected_evidence_groups[role_index]

    facts = tuple(
        DirectRoleAuthorityFact(
            role_index=role_index,
            lane_ordinal=role_index // 2 + 1,
            role=(BoundaryRole.START if role_index % 2 == 0 else BoundaryRole.END),
            observation_id=selected[role_index].observation_id,
            evidence_group_id=authority_evidence_group_id(role_index),
            independent_support_region_count=region_counts[role_index],
            bases=tuple(
                item
                for item in DirectRoleAuthorityBasis
                if item in bases[role_index]
            ),
            blocking_material_conflict_ids=blocking_conflicts[role_index],
            state=(
                EvidenceState.CONTRADICTED
                if blocking_conflicts[role_index]
                else EvidenceState.SUPPORTED
                if bases[role_index]
                else EvidenceState.UNAVAILABLE
            ),
            trace_coordinates_px=selected[role_index].trace_coordinates_px,
            supporting_outer_material_observation_ids=(
                ledger.outer_material_roles.get(
                    (
                        selected[role_index].observation_id,
                        (
                            BoundaryRole.START
                            if role_index % 2 == 0
                            else BoundaryRole.END
                        ),
                    ),
                    (),
                )
                if DirectRoleAuthorityBasis.OUTER_MATERIAL_BOUNDARY
                in bases[role_index]
                else ()
            ),
            width_excluded_material_conflict_ids=width_excluded_conflicts[role_index],
            conflict_exclusion_width_px=(authorized_source_frame_width_px
                if width_excluded_conflicts[role_index] else None),
            supporting_native_compartment_band_ids=ledger.compartment_roles.get(
                (role_index, selected[role_index].observation_id), ()),
            supporting_native_compartment_face_ids=ledger.compartment_face_roles.get(
                (role_index, selected[role_index].observation_id), ()),
        )
        for role_index in sorted(selected)
    )
    unsupported = tuple(
        item.role_index
        for item in facts
        if item.state != EvidenceState.SUPPORTED
    )
    contradicted = tuple(
        item.role_index
        for item in facts
        if item.state == EvidenceState.CONTRADICTED
    )
    unavailable = tuple(
        item.role_index
        for item in facts
        if item.state == EvidenceState.UNAVAILABLE
    )
    state = (
        EvidenceState.CONTRADICTED
        if contradicted
        else EvidenceState.UNAVAILABLE
        if unavailable
        else EvidenceState.SUPPORTED
    )
    reason = (
        "selected direct edge has an unresolved same-role separator-material "
        "alternative at role indices: " + ", ".join(map(str, contradicted))
        if contradicted
        else "selected short edge has no source-wide, cross-height-union, "
        "or separator-pair authority at role indices: "
        + ", ".join(map(str, unavailable))
        if unavailable
        else None
    )
    return DirectRoleBindingAuthority(
        state=state,
        facts=facts,
        unsupported_role_indices=unsupported,
        reason=reason,
    )


def assess_direct_role_binding_authorities(
    fits: tuple[SequenceFit, ...],
    observations: tuple[BoundaryEdgeObservation, ...],
    separator_bands: tuple[SeparatorBandObservation, ...],
    measurement_sets: tuple[PhotoBoundaryMeasurementSet, ...],
    *,
    outer_material_boundaries: tuple[
        OuterMaterialBoundaryObservation,
        ...,
    ] = (),
    authorized_source_frame_width_px: FiniteInterval | None = None,
    input_preparation: DirectRoleInputPreparation | None = None,
) -> tuple[DirectRoleBindingAuthority, ...]:
    """Assess bounded phase candidates against one pre-indexed evidence ledger."""

    if any(not isinstance(fit, SequenceFit) for fit in fits):
        raise TypeError("direct-role authority requires sequence fits")
    if not fits:
        return ()
    template = fits[0].template
    if any(fit.template != template for fit in fits[1:]):
        raise ValueError("direct-role candidate batch requires one fixed template")
    arguments = fits[0], observations, separator_bands, measurement_sets, outer_material_boundaries
    ledger = (_direct_role_authority_ledger(*arguments) if input_preparation is None
              else input_preparation.ledger_for(*arguments))
    return tuple(
        _assess_direct_role_binding_authority(
            fit,
            ledger,
            authorized_source_frame_width_px=(
                authorized_source_frame_width_px
            ),
        )
        for fit in fits
    )


def confirmed_stock_face_authority(authority, fit, ordinals):
    """Only the measured side can gain a role. Never transfer it to its peer."""

    if (ordinals is None or not (ordinals.paired_stock_faces or ordinals.wide_stock_faces)
            or (fit.template.count, fit.template.direction) != (len(ordinals.compartments), ordinals.direction)):
        return authority
    facts = []
    for fact in authority.facts:
        if (0 < fact.role_index < len(fit.role_bindings) - 1 and fact.state == EvidenceState.SUPPORTED
                and fact.bases == (DirectRoleAuthorityBasis.PARTIAL_HEIGHT_SEPARATOR_PAIR,)):
            index = fact.role_index
            partner = fit.role_bindings[index - 1 if index % 2 == 0 else index + 1]
            faces = (ordinals.paired_stock_faces if fact.independent_support_region_count == SPATIAL_SUPPORT_REGION_COUNT
                     else ordinals.wide_stock_faces)
            ids = tuple(identity for role, edge, peer, identity in faces
                        if role == index and edge == fact.observation_id
                        and partner is not None and partner.observation_id == peer)
            if len(ids) == 1:
                fact = replace(fact, bases=(DirectRoleAuthorityBasis.NATIVE_COMPARTMENT_FACE,),
                               supporting_native_compartment_face_ids=ids)
        facts.append(fact)
    return replace(authority, facts=tuple(facts))


def assess_direct_roles_and_separators(
    fit: SequenceFit,
    observations: tuple[BoundaryEdgeObservation, ...],
    separator_bands: tuple[SeparatorBandObservation, ...],
    measurement_sets: tuple[PhotoBoundaryMeasurementSet, ...],
    *,
    outer_material_boundaries: tuple[
        OuterMaterialBoundaryObservation,
        ...,
    ] = (),
    authorized_source_frame_width_px: FiniteInterval | None = None,
    input_preparation: DirectRoleInputPreparation | None = None,
) -> tuple[DirectRoleBindingAuthority, SeparatorSupportResolution]:
    """Return the original material graph beside this fit's own role assessment."""

    if not isinstance(fit, SequenceFit):
        raise TypeError("direct-role authority requires a sequence fit")
    arguments = fit, observations, separator_bands, measurement_sets, outer_material_boundaries
    ledger = (_direct_role_authority_ledger(*arguments) if input_preparation is None
              else input_preparation.ledger_for(*arguments))
    authority = _assess_direct_role_binding_authority(
        fit, ledger, authorized_source_frame_width_px=authorized_source_frame_width_px)
    return authority, ledger.separator_resolution


def assess_direct_role_binding_authority(
    fit: SequenceFit,
    observations: tuple[BoundaryEdgeObservation, ...],
    separator_bands: tuple[SeparatorBandObservation, ...],
    measurement_sets: tuple[PhotoBoundaryMeasurementSet, ...],
    *,
    outer_material_boundaries: tuple[OuterMaterialBoundaryObservation, ...] = (),
    authorized_source_frame_width_px: FiniteInterval | None = None,
    input_preparation: DirectRoleInputPreparation | None = None,
) -> DirectRoleBindingAuthority:
    """Authorize a short line only through a source W that excludes it."""
    return assess_direct_roles_and_separators(fit, observations, separator_bands, measurement_sets,
        outer_material_boundaries=outer_material_boundaries, authorized_source_frame_width_px=authorized_source_frame_width_px,
        input_preparation=input_preparation)[0]


__all__ = [
    "DirectRoleAuthorityBasis",
    "DirectRoleAuthorityFact",
    "DirectRoleBindingAuthority",
    "assess_direct_role_binding_authorities",
    "assess_direct_role_binding_authority",
    "intrinsic_direct_role_authority_bases",
]
