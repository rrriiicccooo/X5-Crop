"""Bounded sequence phase observations."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, replace
from typing import Sequence

from ...domain import EvidenceState, FiniteInterval, ObservationId
from .interval_math import intersect, scale, subtract
from .model import (
    BoundaryRole,
    MINIMUM_INDEPENDENT_SUPPORT_REGIONS,
    PHOTO_BOUNDARY_MEASUREMENT_SPEC,
    SPATIAL_SUPPORT_REGION_COUNT,
    independent_spatial_support_count,
)
from .observation_types import (
    BoundaryEdgeMeasurementBasis,
    BoundaryEdgeObservation,
    OuterMaterialBoundaryObservation,
    SeparatorBandMeasurementBasis,
    SeparatorBandObservation,
)
from .trace_support import source_spanning_continuous_trace_support
from .local_width_intervals import (
    JOINT_TRACE_SCRATCH_BYTES,
    JOINT_TRACE_WORK_PER_FRAME,
    LocalWidthIntervalIndex,
    local_width_interval_index_peak_bytes,
    local_width_interval_stage_base_bytes,
)
from .sequence_raw_groups import (resolve_phase_raw_evidence_groups, phase_raw_group_resolution_temporary_bytes,
                                  phase_raw_group_resolution_work_bound)
from .separator_material import normal_separator_material_bands
from .template_contact import ContactEdgeObservation
from .template_direct_role_authority import contradicted_component_roles
from .template_overlap import OverlapEdgePairObservation
from .template_model import (
    AdjacencyRelation,
    ContactRelation,
    OverlapRelation,
    SeparatorRelation,
    SeparatorRelationKind,
    SequenceFit,
    SequenceBindingUse,
    SequenceRoleBinding,
    SequenceRoleLineEvidence,
    TemplateRole,
    TemplateSpec,
    adjacency_prefix_positions,
    template_role_refinement_radius_px,
)
from .template_separator_support import (
    SeparatorSupportResolution,
    resolve_separator_support,
)
from . import template_phase_candidate_model as _candidate_model


def _facts(
    observations: Sequence[BoundaryEdgeObservation],
    *,
    separator_support_ids: dict[ObservationId, ObservationId] | None = None,
    registered_trace_positions_px: tuple[float, ...] = (),
    relational_coordinate_candidate_masks: Mapping[ObservationId, int] | None = None,
    evidence_group_work: list[int] | None = None,
    evidence_group_peak: list[int] | None = None,
    separator_support_resolution: SeparatorSupportResolution | None = None,
) -> tuple[_candidate_model._AnchorFact, ...]:
    from .template_direct_role_authority import intrinsic_coordinate_bases_for_observation

    separator_support_ids = separator_support_ids or {}
    for observation in observations:
        if not isinstance(observation, BoundaryEdgeObservation):
            raise TypeError("phase input requires typed boundary observations")
    grouped_support_ids = separator_support_ids
    group_members = {}
    if (any(observation.raw_evidence_group_id is not None for observation in observations)
            or separator_support_resolution is not None and any(
                len(component.band_observation_ids)>1 for component in separator_support_resolution.components)):
        from .template_measurement_plan_model import MAXIMUM_PEAK_TEMPORARY_FIXED_ALLOWANCE_BYTES
        alias_count = (0 if separator_support_resolution is None else sum(
            len(component.band_observation_ids) for component in separator_support_resolution.components))
        group_size = len(observations)+alias_count
        group_peak = (_candidate_model.phase_fact_metadata_byte_bound(len(observations))
                      + phase_raw_group_resolution_temporary_bytes(group_size))
        if group_peak > MAXIMUM_PEAK_TEMPORARY_FIXED_ALLOWANCE_BYTES:
            raise MemoryError("native source groups exceed the original phase metadata allowance")
        if evidence_group_work is not None:
            evidence_group_work.append(phase_raw_group_resolution_work_bound(group_size))
        if evidence_group_peak is not None:
            evidence_group_peak.append(group_peak)
        aliases = ({} if separator_support_resolution is None else {
            identity:component.component_id for component in separator_support_resolution.components
            for identity in component.band_observation_ids})
        grouped_support_ids, group_work = resolve_phase_raw_evidence_groups(tuple(observations),separator_support_ids,
            separator_group_aliases=aliases,group_members=group_members)
        if group_work != phase_raw_group_resolution_work_bound(group_size):
            raise ValueError("phase group aliases changed their reserved complete work")
    result: list[_candidate_model._AnchorFact] = []
    for observation in observations:
        direct_traces = (observation.trace_coordinates_px
                         if observation.measurement_basis == BoundaryEdgeMeasurementBasis.DIRECT_TRACE else ())
        region_count = (independent_spatial_support_count(
            registered_trace_positions_px, observation.trace_coordinates_px)
            if observation.measurement_basis in (
                BoundaryEdgeMeasurementBasis.DIRECT_TRACE, BoundaryEdgeMeasurementBasis.NATIVE_FILM_MATERIAL,
            ) else 0)
        result.append(
            _candidate_model._AnchorFact(
                observation_id=observation.observation_id,
                direct_trace_coordinates_px=direct_traces,
                evidence_group_id=grouped_support_ids.get(
                    observation.observation_id,
                    observation.observation_id,
                ),
                binding_group_id=(separator_support_ids.get(observation.observation_id,observation.observation_id)
                    if separator_support_ids.get(observation.observation_id,observation.observation_id)
                    != grouped_support_ids.get(observation.observation_id,observation.observation_id) else None),
                correlated_binding_group_ids=(group_members[grouped_support_ids[observation.observation_id]]
                    if group_members and len(group_members[grouped_support_ids[observation.observation_id]])>1 else ()),
                interval_px=observation.fit_position_interval_px,
                full_interval_px=observation.effective_full_position_interval_px,
                direct=(
                    observation.support_fraction >= 0.35
                    or observation.observation_id in separator_support_ids
                )
                and bool(observation.qualified_anchor_roles),
                support_fraction=observation.support_fraction,
                fit_residual_px=observation.fit_residual_px,
                line_evidence=(
                    SequenceRoleLineEvidence(
                        observation_id=observation.observation_id,
                        reference_trace_px=observation.reference_trace_px,
                        fit_position_interval_px=(
                            observation.fit_position_interval_px
                        ),
                        fit_direction_interval_degrees=(
                            observation.fit_direction_interval_degrees
                        ),
                        physical_line_region=observation.physical_line_region,
                        sequence_connection_constraint=observation.sequence_connection_constraint,
                    )
                    if observation.fit_direction_interval_degrees is not None
                    else None
                ),
                polarity=observation.polarity,
                qualified_anchor_roles=observation.qualified_anchor_roles,
                source_spanning_direct_line=(
                    observation.measurement_basis in (
                        BoundaryEdgeMeasurementBasis.DIRECT_TRACE, BoundaryEdgeMeasurementBasis.NATIVE_FILM_MATERIAL,
                    )
                    and region_count == SPATIAL_SUPPORT_REGION_COUNT
                    and source_spanning_continuous_trace_support(
                        registered_trace_positions_px,
                        observation.trace_coordinates_px,
                        spec=PHOTO_BOUNDARY_MEASUREMENT_SPEC,
                    )
                ),
                intrinsic_coordinate_basis=bool(intrinsic_coordinate_bases_for_observation(
                    observation, region_count)),
                potential_coordinate_role_mask=(relational_coordinate_candidate_masks.get(observation.observation_id, 0)
                    if relational_coordinate_candidate_masks is not None
                    and observation.measurement_basis == BoundaryEdgeMeasurementBasis.CROSS_HEIGHT_AGGREGATE
                    else None),
            )
        )
    if len({item.observation_id for item in result}) != len(result):
        raise ValueError("phase observations must have unique identities")
    return tuple(sorted(result, key=lambda item: (item.coordinate_px, str(item.observation_id))))


def _relations(
    values: Sequence[AdjacencyRelation],
    count: int,
) -> tuple[AdjacencyRelation, ...]:
    result = tuple(values)
    if tuple(item.relation_ordinal for item in result) != tuple(
        range(1, len(result) + 1)
    ) or len(result) > max(0, count - 1):
        raise ValueError(
            "adjacency relations must be ordered fixed adjacencies"
        )
    return result


def _contact_phase_seeds(
    contact_edges: Sequence[ContactEdgeObservation],
    direct: tuple[_candidate_model._AnchorFact, ...],
    roles: tuple[TemplateRole, ...],
    template: TemplateSpec,
    *,
    width: FiniteInterval,
    pitch: FiniteInterval,
    base_relations: tuple[AdjacencyRelation, ...],
) -> tuple[_candidate_model._PhaseSeed, ...]:
    """Project every registered shared edge onto every legal adjacency."""

    by_id = {item.observation_id: item for item in direct}
    existing_contacts = tuple(
        item for item in base_relations if isinstance(item, ContactRelation)
    )
    if len(existing_contacts) > 1:
        raise ValueError("contact stage supports one bounded contact relation")
    observations_by_id = {
        item.observation_id: item for item in contact_edges
    }
    hypotheses: list[tuple[ContactEdgeObservation, int]] = []
    if existing_contacts:
        relation = existing_contacts[0]
        observation = observations_by_id.get(relation.contact_observation_id)
        if observation is None:
            raise ValueError("contact relation left its registered observation")
        hypotheses.append((observation, relation.relation_ordinal))
    else:
        hypotheses.extend(
            (observation, ordinal)
            for observation in contact_edges
            for ordinal in range(1, template.count)
        )

    delta_interval = FiniteInterval(
        width.minimum - pitch.maximum,
        width.maximum - pitch.minimum,
    )
    seeds: set[_candidate_model._PhaseSeed] = set()
    for observation, ordinal in hypotheses:
        anchor = by_id.get(observation.shared_edge_observation_id)
        if anchor is None:
            continue
        relations = list(base_relations)
        while len(relations) < ordinal:
            relation_ordinal = len(relations) + 1
            relations.append(
                SeparatorRelation(
                    relation_ordinal=relation_ordinal,
                    kind=SeparatorRelationKind.NOMINAL,
                    delta_interval_px=FiniteInterval.exact(0.0),
                    canonical_delta_px=0.0,
                )
            )
        current = relations[ordinal - 1]
        if (
            isinstance(current, SeparatorRelation)
            and current.kind != SeparatorRelationKind.NOMINAL
        ):
            continue
        contact = ContactRelation(
            relation_ordinal=ordinal,
            contact_observation_id=observation.observation_id,
            physical_edge_id=observation.physical_edge_id,
            shared_edge_observation_id=(
                observation.shared_edge_observation_id
            ),
            delta_interval_px=delta_interval,
            canonical_delta_px=width.center - pitch.center,
            supporting_observation_ids=(
                observation.shared_edge_observation_id,
            ),
        )
        relations[ordinal - 1] = contact
        realized = tuple(relations)
        prefixes = adjacency_prefix_positions(realized, template.count)
        end_role_index = 2 * ordinal - 1
        start_role_index = 2 * ordinal
        end_role = roles[end_role_index]
        relative = (
            end_role.slot_index * pitch.center
            + prefixes[end_role.slot_index]
            + width.center
        )
        phase = anchor.coordinate_px - template.direction * relative
        seeds.add(
            _candidate_model._PhaseSeed(
                phase_px=phase,
                pitch_px=pitch.center,
                required_bindings=(
                    (end_role_index, anchor.observation_id),
                    (start_role_index, anchor.observation_id),
                ),
                adjacency_relations=realized,
            )
        )
    return tuple(
        sorted(
            seeds,
            key=lambda item: (
                item.phase_px,
                item.pitch_px,
                tuple(map(repr, item.adjacency_relations)),
            ),
        )
    )


def _overlap_phase_seeds(
    overlap_pairs: Sequence[OverlapEdgePairObservation],
    direct: tuple[_candidate_model._AnchorFact, ...],
    roles: tuple[TemplateRole, ...],
    template: TemplateSpec,
    *,
    width: FiniteInterval,
    pitch: FiniteInterval,
    base_relations: tuple[AdjacencyRelation, ...],
) -> tuple[_candidate_model._PhaseSeed, ...]:
    """Project every registered reversed pair onto each legal adjacency."""

    by_id = {item.observation_id: item for item in direct}
    existing = tuple(
        item for item in base_relations if isinstance(item, OverlapRelation)
    )
    observations_by_id = {
        item.observation_id: item for item in overlap_pairs
    }
    if existing:
        required_bindings: list[tuple[int, ObservationId]] = []
        phase_anchor: tuple[OverlapRelation, _candidate_model._AnchorFact] | None = None
        for relation in existing:
            observation = observations_by_id.get(
                relation.overlap_observation_id
            )
            if (
                observation is None
                or observation.end_edge_observation_id
                != relation.end_edge_observation_id
                or observation.next_start_edge_observation_id
                != relation.next_start_edge_observation_id
                or observation.signed_gap_interval_px
                != relation.signed_gap_interval_px
            ):
                raise ValueError(
                    "overlap relation left its registered observation"
                )
            end = by_id.get(observation.end_edge_observation_id)
            next_start = by_id.get(
                observation.next_start_edge_observation_id
            )
            if end is None or next_start is None:
                return ()
            end_role_index = 2 * relation.relation_ordinal - 1
            start_role_index = 2 * relation.relation_ordinal
            required_bindings.extend(
                (
                    (end_role_index, end.observation_id),
                    (start_role_index, next_start.observation_id),
                )
            )
            if phase_anchor is None:
                phase_anchor = (relation, end)
        assert phase_anchor is not None
        relation, end = phase_anchor
        prefixes = adjacency_prefix_positions(base_relations, template.count)
        end_role = roles[2 * relation.relation_ordinal - 1]
        relative = (
            end_role.slot_index * pitch.center
            + prefixes[end_role.slot_index]
            + width.center
        )
        phase = end.coordinate_px - template.direction * relative
        return (
            _candidate_model._PhaseSeed(
                phase_px=phase,
                pitch_px=pitch.center,
                required_bindings=tuple(required_bindings),
                adjacency_relations=base_relations,
            ),
        )

    hypotheses = tuple(
        (observation, ordinal)
        for observation in overlap_pairs
        for ordinal in range(1, template.count)
    )

    seeds: set[_candidate_model._PhaseSeed] = set()
    for observation, ordinal in hypotheses:
        end = by_id.get(observation.end_edge_observation_id)
        next_start = by_id.get(observation.next_start_edge_observation_id)
        if end is None or next_start is None:
            continue
        relations = list(base_relations)
        while len(relations) < ordinal:
            relation_ordinal = len(relations) + 1
            relations.append(
                SeparatorRelation(
                    relation_ordinal=relation_ordinal,
                    kind=SeparatorRelationKind.NOMINAL,
                    delta_interval_px=FiniteInterval.exact(0.0),
                    canonical_delta_px=0.0,
                )
            )
        current = relations[ordinal - 1]
        if (
            isinstance(current, SeparatorRelation)
            and current.kind != SeparatorRelationKind.NOMINAL
        ) or isinstance(current, ContactRelation):
            continue
        signed_gap = observation.signed_gap_interval_px
        delta_interval = FiniteInterval(
            signed_gap.minimum + width.minimum - pitch.maximum,
            signed_gap.maximum + width.maximum - pitch.minimum,
        )
        overlap = OverlapRelation(
            relation_ordinal=ordinal,
            overlap_observation_id=observation.observation_id,
            end_edge_observation_id=observation.end_edge_observation_id,
            next_start_edge_observation_id=(
                observation.next_start_edge_observation_id
            ),
            signed_gap_interval_px=signed_gap,
            canonical_signed_gap_px=(
                observation.canonical_signed_gap_px
            ),
            delta_interval_px=delta_interval,
            canonical_delta_px=(
                width.center
                - pitch.center
                + observation.canonical_signed_gap_px
            ),
            supporting_observation_ids=(
                observation.end_edge_observation_id,
                observation.next_start_edge_observation_id,
            ),
        )
        relations[ordinal - 1] = overlap
        realized = tuple(relations)
        prefixes = adjacency_prefix_positions(realized, template.count)
        end_role_index = 2 * ordinal - 1
        start_role_index = 2 * ordinal
        end_role = roles[end_role_index]
        relative = (
            end_role.slot_index * pitch.center
            + prefixes[end_role.slot_index]
            + width.center
        )
        phase = end.coordinate_px - template.direction * relative
        seeds.add(
            _candidate_model._PhaseSeed(
                phase_px=phase,
                pitch_px=pitch.center,
                required_bindings=(
                    (end_role_index, end.observation_id),
                    (start_role_index, next_start.observation_id),
                ),
                adjacency_relations=realized,
            )
        )
    return tuple(
        sorted(
            seeds,
            key=lambda item: (
                item.phase_px,
                item.pitch_px,
                tuple(map(repr, item.adjacency_relations)),
            ),
        )
    )


def _holder_limits(span: FiniteInterval | None) -> tuple[float, float] | None:
    if span is None:
        return None
    if span.width == 0.0 and span.minimum > 0.0:
        return (0.0, span.minimum)
    if span.width <= 0.0:
        raise ValueError("holder span must have a positive extent")
    return (span.minimum, span.maximum)


def _expected_polarity(role: TemplateRole) -> int:
    return 1 if role.role == BoundaryRole.START else -1


@dataclass(frozen=True)
class PreparedPhaseSeparatorSupport:
    """One pass-local material filter, component resolution and role ledger."""

    observations: tuple[BoundaryEdgeObservation, ...]
    bands: tuple[SeparatorBandObservation, ...]
    resolution: SeparatorSupportResolution


def prepare_phase_separator_support(
    observations: Sequence[BoundaryEdgeObservation],
    separator_bands: Sequence[SeparatorBandObservation],
    *,
    maximum_material_gap_px: float,
) -> PreparedPhaseSeparatorSupport:
    registered = tuple(observations)
    bands = normal_separator_material_bands(
        tuple(separator_bands),
        maximum_material_gap_px=maximum_material_gap_px,
    )
    resolution = resolve_separator_support(registered, bands)
    return PreparedPhaseSeparatorSupport(
        _with_separator_role_authority(
            registered,
            bands,
            maximum_material_gap_px=maximum_material_gap_px,
            support_resolution=resolution,
        ),
        bands,
        resolution,
    )


def _separator_role_authority(
    observations: Sequence[BoundaryEdgeObservation],
    separator_bands: Sequence[SeparatorBandObservation],
    *,
    support_resolution: SeparatorSupportResolution | None = None,
) -> dict[ObservationId, frozenset[BoundaryRole]]:
    """Return role facts proved by directly observed separator material.

    A separator's left edge is the END of one slot and its right edge is the
    START of the next slot.  This relation is stronger than a single edge's
    background hint, but it still carries no ordinal until the template is
    placed. An identity may occur in several bands; the canonical component
    resolver keeps them in one rank group and grants roles only to its unique
    compatible source-wide pair.
    """

    resolution = (
        support_resolution
        if support_resolution is not None
        else resolve_separator_support(tuple(observations), tuple(separator_bands))
    )
    if not isinstance(resolution, SeparatorSupportResolution):
        raise TypeError("separator support resolution must be typed")
    roles: dict[ObservationId, set[BoundaryRole]] = {}
    for component in resolution.components:
        pair = component.role_authority_pair_edge_observation_ids
        if pair is None:
            # Local material cannot create roles by itself. Multiple
            # source-wide pairs or an intrinsic endpoint-role conflict are
            # discrete contradictions rather than votes for either endpoint.
            continue
        left_id, right_id = pair
        roles.setdefault(left_id, set()).add(BoundaryRole.END)
        roles.setdefault(right_id, set()).add(BoundaryRole.START)
    return {identity: frozenset(value) for identity, value in roles.items()}


def _with_separator_role_authority(
    observations: Sequence[BoundaryEdgeObservation],
    separator_bands: Sequence[SeparatorBandObservation],
    *,
    maximum_material_gap_px: float,
    support_resolution: SeparatorSupportResolution | None = None,
) -> tuple[BoundaryEdgeObservation, ...]:
    eligible_bands = (
        normal_separator_material_bands(
            tuple(separator_bands),
            maximum_material_gap_px=maximum_material_gap_px,
        )
        if support_resolution is None
        else tuple(separator_bands)
    )
    resolution = (
        support_resolution
        if support_resolution is not None
        else resolve_separator_support(tuple(observations), eligible_bands)
    )
    authority = _separator_role_authority(
        observations, eligible_bands, support_resolution=resolution
    )
    if not authority and not eligible_bands:
        return tuple(observations)
    by_id = {
        observation.observation_id: observation
        for observation in observations
        if isinstance(observation, BoundaryEdgeObservation)
    }
    bands_by_id = {band.observation_id: band for band in eligible_bands}
    material_intervals: dict[ObservationId, FiniteInterval] = {}
    for component_fact in resolution.components:
        component = tuple(
            bands_by_id[identity]
            for identity in component_fact.band_observation_ids
        )
        # Only one locally observed END -> material -> START relation needs
        # the material center retained as output protection. Source-wide bands
        # already localize their edges directly; alternative pairings remain
        # discrete evidence and must not be hulled into a huge interval.
        if (
            component_fact.role_authority_state != EvidenceState.UNAVAILABLE
            or len(component_fact.pair_edge_observation_ids) != 1
            or any(
                band.gap_interval_px.maximum > maximum_material_gap_px
                for band in component
            )
        ):
            continue
        left_id, right_id = component_fact.pair_edge_observation_ids[0]
        left = by_id.get(left_id)
        right = by_id.get(right_id)
        if left is None or right is None:
            raise ValueError("separator band references an unregistered edge")
        center = FiniteInterval(
            (
                left.fit_position_interval_px.minimum
                + right.fit_position_interval_px.minimum
            )
            / 2.0,
            (
                left.fit_position_interval_px.maximum
                + right.fit_position_interval_px.maximum
            )
            / 2.0,
        )
        for identity in (left_id, right_id):
            observation = by_id[identity]
            # A strict trace majority already localizes that edge directly.
            # The material center is retained only for the weak side of an
            # otherwise unique local band, where it is output protection and
            # never additional phase authority.
            if observation.support_fraction <= 0.5:
                material_intervals[identity] = center
    values: list[BoundaryEdgeObservation] = []
    for observation in observations:
        if isinstance(observation, BoundaryEdgeObservation):
            roles = authority.get(observation.observation_id)
            material = material_intervals.get(observation.observation_id)
            if roles or material is not None:
                full = observation.full_position_interval_px
                protection = observation.position_protection_interval_px
                if material is not None:
                    full = FiniteInterval(
                        min(full.minimum, material.minimum),
                        max(full.maximum, material.maximum),
                    )
                    if protection is not None:
                        protection = FiniteInterval(min(protection.minimum,material.minimum),
                                                    max(protection.maximum,material.maximum))
                observation = replace(
                    observation,
                    # A narrow material strip can also lie inside an aperture
                    # edge. Keep its already qualified pixel-role alternative;
                    # both interpretations retain the same observation/group
                    # and must survive the existing placement authority checks.
                    qualified_anchor_roles=(
                        tuple(
                            role
                            for role in (BoundaryRole.START, BoundaryRole.END)
                            if role in roles
                            or role in observation.qualified_anchor_roles
                        )
                        if roles is not None
                        else observation.qualified_anchor_roles
                    ),
                    full_position_interval_px=full,
                    position_protection_interval_px=protection,
                )
        values.append(observation)
    return tuple(values)


def _separator_phase_seeds(
    separator_bands: Sequence[SeparatorBandObservation],
    direct: tuple[_candidate_model._AnchorFact, ...],
    roles: tuple[TemplateRole, ...],
    template: TemplateSpec,
    *,
    width: float,
    pitch: float,
    prefixes: tuple[float, ...],
) -> tuple[_candidate_model._PhaseSeed, ...]:
    """Project each direct material band onto every legal adjacency once.

    A separator proves END -> material -> START, but it does not know its
    ordinal. Each legal ordinal is therefore one bounded phase hypothesis.
    The template only projects that direct evidence; it never creates a phase
    from its own grid.
    """

    by_id = {item.observation_id: item for item in direct}
    seeds: set[_candidate_model._PhaseSeed] = set()
    for band in normal_separator_material_bands(
        tuple(separator_bands),
        maximum_material_gap_px=template.gap_prior_px.maximum,
    ):
        left = by_id.get(band.left_edge_observation_id)
        right = by_id.get(band.right_edge_observation_id)
        if (
            left is None
            or right is None
            or (
                (
                    BoundaryRole.END not in left.qualified_anchor_roles
                    or BoundaryRole.START not in right.qualified_anchor_roles
                )
                and band.material_support_region_count
                < MINIMUM_INDEPENDENT_SUPPORT_REGIONS
            )
        ):
            continue
        for adjacency_index in range(template.count - 1):
            end_role = roles[2 * adjacency_index + 1]
            start_role = roles[2 * (adjacency_index + 1)]
            required = (
                (end_role.role_index, left.observation_id),
                (start_role.role_index, right.observation_id),
            )
            for role, anchor in ((end_role, left), (start_role, right)):
                relative = role.slot_index * pitch + prefixes[role.slot_index]
                if role.role == BoundaryRole.END:
                    relative += width
                phase = anchor.coordinate_px - template.direction * relative
                seeds.add(
                    _candidate_model._PhaseSeed(
                        phase,
                        pitch,
                        required,
                    )
                )
    return tuple(seeds)


def _native_span_width(
    start: _candidate_model._AnchorFact, end: _candidate_model._AnchorFact, direction: int,
) -> FiniteInterval:
    return scale(subtract(end.full_interval_px, start.full_interval_px), direction)


def _two_separator_span(
    separator_bands: Sequence[SeparatorBandObservation],
    separator_phase_support_ids: tuple[ObservationId, ObservationId],
    by_id: Mapping[ObservationId, _candidate_model._AnchorFact],
    direction: int,
    width_authority: FiniteInterval,
) -> tuple[tuple[_candidate_model._AnchorFact, ...], FiniteInterval] | None:
    supports = set(separator_phase_support_ids)
    bands = tuple(band for band in separator_bands if band.observation_id in supports)
    if len(bands) != 2 or any(band.gap_interval_px.minimum <= 0 for band in bands):
        return None
    band_pairs = []
    for band in bands:
        left = by_id.get(band.left_edge_observation_id)
        right = by_id.get(band.right_edge_observation_id)
        if (
            left is None or right is None
            or not left.source_spanning_direct_line or not right.source_spanning_direct_line
        ):
            return None
        band_pairs.append((left, right) if direction > 0 else (right, left))
    band_pairs.sort(key=lambda pair: direction * pair[0].coordinate_px)
    first_end, second_start, second_end, last_start = (*band_pairs[0], *band_pairs[1])
    middle = (first_end, second_start, second_end, last_start)
    if any(
        direction * (right.coordinate_px - left.coordinate_px) <= 0
        for left, right in zip(middle, middle[1:])
    ):
        return None
    width = intersect(_native_span_width(second_start, second_end, direction), width_authority)
    return None if width is None else (middle, width)


def _separator_terminal_phase_seeds(
    separator_bands: Sequence[SeparatorBandObservation],
    separator_phase_support_ids: tuple[ObservationId, ObservationId],
    direct: tuple[_candidate_model._AnchorFact, ...],
    template: TemplateSpec,
    phase_authority: FiniteInterval,
    pitch_authority: FiniteInterval,
) -> tuple[_candidate_model._PhaseSeed, ...]:
    """Keep both registered gaps with one independent long-axis terminal."""
    width_authority = FiniteInterval(
        template.frame_width_px.minimum, template.frame_width_px.maximum,
    )
    direction = template.direction
    span = _two_separator_span(separator_bands, separator_phase_support_ids,
        {item.observation_id: item for item in direct}, direction, width_authority)
    if span is None:
        return ()
    middle, width = span
    end_first, start_second, end_second, start_last = middle
    if (any(edge.line_evidence is None or edge.line_evidence.physical_line_region is None for edge in middle)
            or _native_span_width(end_first, start_second, direction).minimum <= 0
            or _native_span_width(end_second, start_last, direction).minimum <= 0):
        return ()
    first_groups = {item.evidence_group_id for item in middle[:2]}
    last_groups = {item.evidence_group_id for item in middle[2:]}
    if first_groups & last_groups:
        return ()
    material_groups = first_groups | last_groups
    bindings = tuple((i, edge.observation_id) for i, edge in enumerate(middle, 1))
    seeds = []
    starts = []
    ends = []
    for terminal in direct:
        if (not terminal.source_spanning_direct_line or not terminal.intrinsic_coordinate_basis
                or terminal.line_evidence is None or terminal.line_evidence.physical_line_region is None
                or terminal.evidence_group_id in material_groups):
            continue
        if (BoundaryRole.START in terminal.qualified_anchor_roles
                and intersect(terminal.full_interval_px, phase_authority) is not None):
            common = intersect(_native_span_width(terminal, end_first, direction), width)
            if common is not None:
                starts.append((terminal, common))
                seeds.append(_candidate_model._PhaseSeed(
                    terminal.coordinate_px, pitch_authority.center,
                    ((0, terminal.observation_id), *bindings),
                ))
        if BoundaryRole.END in terminal.qualified_anchor_roles:
            joint_width = intersect(_native_span_width(start_last, terminal, direction), width)
            if (joint_width is not None and intersect(
                subtract(end_first.full_interval_px, scale(joint_width, direction)), phase_authority,
            ) is not None):
                ends.append((terminal, joint_width))
                seeds.append(_candidate_model._PhaseSeed(
                    end_first.coordinate_px - direction * width_authority.center, pitch_authority.center,
                    (*bindings, (5, terminal.observation_id)),
                ))
    if len(starts) == len(ends) == 1:
        (start, first_width), = starts
        (end, last_width), = ends
        common = intersect(first_width, last_width)
        if (
            common is not None and start.evidence_group_id != end.evidence_group_id
            and intersect(subtract(end_first.full_interval_px, scale(common, direction)), phase_authority) is not None
        ):
            seeds.append(_candidate_model._PhaseSeed(
                start.coordinate_px, pitch_authority.center,
                ((0, start.observation_id), *bindings, (5, end.observation_id)),
            ))
    return tuple(seeds)


def _separator_span_phase_seeds(
    separator_bands: Sequence[SeparatorBandObservation],
    separator_phase_support_ids: tuple[ObservationId, ObservationId],
    outer_material_boundaries: Sequence[OuterMaterialBoundaryObservation],
    direct: tuple[_candidate_model._AnchorFact, ...],
    template: TemplateSpec,
    phase_authority: FiniteInterval,
    pitch_authority: FiniteInterval,
) -> dict[_candidate_model._PhaseSeed, tuple[ObservationId, ...]]:
    """Propose an independent terminal and its same-side advance on a measured span."""
    supports = frozenset(separator_phase_support_ids)
    bands = tuple(band for band in separator_bands if band.observation_id in supports)
    if (len(bands) == 2 and all(band.measurement_basis == SeparatorBandMeasurementBasis.NATIVE_FILM_MATERIAL
                               and band.native_film_material_group_id is not None for band in bands)
            and len({band.native_film_material_group_id for band in bands}) == 2):
        source_ends = tuple(item for item in outer_material_boundaries if item.native_aperture_scene_id is not None)
        return _native_material_span_phase_seeds(bands, source_ends,
            {item.observation_id: item for item in direct}, template, phase_authority, pitch_authority)
    if len({item.role for item in outer_material_boundaries}) != len(outer_material_boundaries):
        return {}
    by_id = {item.observation_id: item for item in direct}
    width_authority = FiniteInterval(
        template.frame_width_px.minimum, template.frame_width_px.maximum,
    )
    direction = template.direction
    span = _two_separator_span(
        separator_bands, separator_phase_support_ids, by_id, direction, width_authority)
    if span is None:
        return {}
    middle, width = span
    first_end, _, _, last_start = middle
    middle_groups = {item.binding_support_id for item in middle}
    seeds = {}
    for material in outer_material_boundaries:
        if (
            material.state != EvidenceState.SUPPORTED
            or material.independent_support_region_count != SPATIAL_SUPPORT_REGION_COUNT
            or material.material_interval_px.minimum <= 0
        ):
            continue
        terminal = by_id.get(material.boundary_edge_observation_id)
        exterior = by_id.get(material.exterior_edge_observation_id)
        if terminal is None or exterior is None or not terminal.source_spanning_direct_line:
            continue
        terminal_groups = {terminal.binding_support_id, exterior.binding_support_id}
        if terminal_groups & middle_groups:
            continue
        at_start = material.role == BoundaryRole.START
        opposite_role = BoundaryRole.END if at_start else BoundaryRole.START
        occupied_groups = terminal_groups | middle_groups
        for opposite in direct:
            if (
                opposite_role not in opposite.qualified_anchor_roles
                or not opposite.source_spanning_direct_line
                or not opposite.intrinsic_coordinate_basis
                or opposite.binding_support_id in occupied_groups
            ):
                continue
            start, end = (terminal, opposite) if at_start else (opposite, terminal)
            if intersect(start.full_interval_px, phase_authority) is None:
                continue
            first_width = intersect(_native_span_width(start, first_end, direction), width)
            if first_width is None or intersect(_native_span_width(last_start, end, direction), first_width) is None:
                continue
            same_side = first_end if at_start else last_start
            advance = (
                end.coordinate_px - first_end.coordinate_px if at_start
                else last_start.coordinate_px - start.coordinate_px
            )
            pitch = direction * advance / 2
            if not pitch_authority.contains(pitch):
                continue
            phase = (
                first_end.coordinate_px - direction * width_authority.center if at_start
                else start.coordinate_px
            )
            seed = _candidate_model._PhaseSeed(
                phase, pitch, (
                    (0, start.observation_id),
                    (1 if at_start else 4, same_side.observation_id),
                    (5, end.observation_id),
                ),
            )
            seeds[seed] = tuple(item.observation_id for item in (start, *middle, end))
    return seeds


def _native_material_span_phase_seeds(
    bands, outer_material_boundaries, by_id, template, phase_authority, pitch_authority,
):
    """Try the measured local advances and both independent material ends in one fit."""
    from .template_residual import AdjacencyGapFact, _measured_separator_relation

    direction = template.direction
    resolved_pairs = []
    for band in bands:
        ordered = (band.left_edge_observation_id, band.right_edge_observation_id)
        if direction < 0:
            ordered = ordered[::-1]
        end, start = (by_id.get(identity) for identity in ordered)
        if end is None or start is None or not (
            end.source_spanning_direct_line and start.source_spanning_direct_line
        ):
            return {}
        resolved_pairs.append((band, end, start))
    resolved_pairs.sort(key=lambda item: direction * item[1].coordinate_px)
    (_, first_end, second_start), (_, second_end, last_start) = resolved_pairs

    leading = tuple(item for item in outer_material_boundaries if item.native_leading_material is not None)
    terminal = tuple(item for item in outer_material_boundaries if (
        item.role == BoundaryRole.END and item.native_source_exterior is not None
        and item.independent_support_region_count == SPATIAL_SUPPORT_REGION_COUNT
    ))
    if not leading or len(terminal) != 1:
        return {}
    end = by_id.get(terminal[0].boundary_edge_observation_id)
    if end is None or not end.source_spanning_direct_line:
        return {}

    def advance(left, right):
        return scale(subtract(right.full_interval_px, left.full_interval_px), direction)

    gaps = tuple(advance(left, right) for _, left, right in resolved_pairs)
    if any(gap.minimum <= 0 for gap in gaps):
        return {}
    width = FiniteInterval(template.frame_width_px.minimum, template.frame_width_px.maximum)
    width = intersect(width, advance(second_start, second_end))
    if width is None or (width := intersect(width, advance(last_start, end))) is None:
        return {}
    fixed = (first_end, second_start, second_end, last_start, end)
    consumed = {item.binding_support_id for item in fixed}
    seeds = {}
    for material in leading:
        start = by_id.get(material.boundary_edge_observation_id)
        if start is None or start.binding_support_id in consumed:
            continue
        if intersect(start.full_interval_px, phase_authority) is None:
            continue
        common_width = intersect(width, advance(start, first_end))
        if common_width is None:
            continue
        nominal = common_width.center + sum(
            direction * (right.coordinate_px - left.coordinate_px)
            for _, left, right in resolved_pairs
        ) / len(resolved_pairs)
        if not pitch_authority.contains(nominal):
            continue
        gap_facts = (
            AdjacencyGapFact(
                ordinal, native_gap, direction * (right.coordinate_px - left.coordinate_px),
                (left.observation_id, right.observation_id), band.observation_id,
            )
            for ordinal, ((band, left, right), native_gap) in enumerate(zip(resolved_pairs, gaps, strict=True), 1)
        )
        relations = tuple(
            _measured_separator_relation(
                fact, width_interval_px=common_width, canonical_width_px=common_width.center,
                pitch_interval_px=pitch_authority, canonical_pitch_px=nominal,
            )
            for fact in gap_facts
        )
        identities = tuple(item.observation_id for item in (start, *fixed))
        seed = _candidate_model._PhaseSeed(
            start.coordinate_px, nominal, tuple(enumerate(identities)), relations,
        )
        seeds[seed] = identities
    return seeds


def _separator_pair_facts(
    separator_bands: Sequence[SeparatorBandObservation],
    direct: tuple[_candidate_model._AnchorFact, ...],
    *,
    maximum_material_gap_px: float,
) -> tuple[tuple[_candidate_model._AnchorFact, _candidate_model._AnchorFact], ...]:
    """Retain ordered material-pair hypotheses without granting roles."""

    by_id = {item.observation_id: item for item in direct}
    pairs: dict[
        tuple[ObservationId, ObservationId],
        tuple[_candidate_model._AnchorFact, _candidate_model._AnchorFact],
    ] = {}
    for band in normal_separator_material_bands(
        tuple(separator_bands),
        maximum_material_gap_px=maximum_material_gap_px,
    ):
        left = by_id.get(band.left_edge_observation_id)
        right = by_id.get(band.right_edge_observation_id)
        if (
            left is None
            or right is None
            or (
                (
                    BoundaryRole.END not in left.qualified_anchor_roles
                    or BoundaryRole.START not in right.qualified_anchor_roles
                )
                and band.material_support_region_count
                < MINIMUM_INDEPENDENT_SUPPORT_REGIONS
            )
        ):
            continue
        pairs[(left.observation_id, right.observation_id)] = (left, right)
    return tuple(
        pairs[key]
        for key in sorted(pairs, key=lambda value: tuple(map(str, value)))
    )


def prepare_projection_facts(
    observations: Sequence[BoundaryEdgeObservation],
    separator_bands: Sequence[SeparatorBandObservation],
    *,
    maximum_material_gap_px: float,
    registered_trace_positions_px: tuple[float, ...],
    evidence_group_work: list[int] | None = None,
    evidence_group_peak: list[int] | None = None,
):
    """Compile immutable native inputs, without a selected mapping or W."""
    support = prepare_phase_separator_support(observations, separator_bands,
        maximum_material_gap_px=maximum_material_gap_px)
    facts = _facts(support.observations,
        separator_support_ids=support.resolution.edge_component_ids,
        separator_support_resolution=support.resolution,
        registered_trace_positions_px=registered_trace_positions_px,
        evidence_group_work=evidence_group_work,evidence_group_peak=evidence_group_peak)
    pairs = _separator_pair_facts(support.bands,
        tuple(item for item in facts if item.direct),
        maximum_material_gap_px=maximum_material_gap_px)
    return facts, pairs, support


def _has_joint_trace_span(a: tuple[int, ...], b: tuple[int, ...]) -> bool:
    # The caller reserves space for one set of at most 63 trace coordinates.
    # Sampling order and repeated observations cannot create a second ray.
    if len(a) > len(b):
        a, b = b, a
    positions = set(a)
    first = None
    for trace in b:
        if trace in positions:
            if first is not None and first != trace:
                return True
            first = trace
    return False


def _refine_local_role_bindings(
    fit: SequenceFit,
    observations: Sequence[BoundaryEdgeObservation],
    separator_bands: Sequence[SeparatorBandObservation],
    *,
    intrinsic_coordinate_authority_ids: frozenset[ObservationId] = frozenset(),
    direct_role_input_preparation=None,
    ordinal_roles=None,
    transition_guard_px=None,
    frame_width_authority_px: FiniteInterval | None = None,
    excluded_role_bindings: frozenset[
        tuple[int, ObservationId]
    ] = frozenset(),
) -> _candidate_model._LocalRoleRefinement:
    """Bind uniquely closed local edges after global phase is immutable.

    The global fit remains the sole owner of phase and pitch.  This pass only
    replaces an unbound role near that fixed grid when source pixels provide
    one role-qualified fitted line and physical W or separator material makes
    its local interpretation unique.  It performs no pixel query, ranking, or
    candidate Cartesian product.

    ``excluded_role_bindings`` contains a bounded set of exact role/edge
    assignments already contradicted by ordered separator material in the
    rejected winner.  Those lines remain registered counterevidence, but the
    retained runner cannot attach the same illegal assignment again.
    """

    registered_observations = tuple(observations)
    raw_group_work, raw_group_peak = [], []
    if direct_role_input_preparation is None:
        separator_support = prepare_phase_separator_support(
            registered_observations, separator_bands,
            maximum_material_gap_px=fit.template.gap_prior_px.maximum)
        facts = _facts(separator_support.observations,
            separator_support_ids=separator_support.resolution.edge_component_ids,
            separator_support_resolution=separator_support.resolution,
            evidence_group_work=raw_group_work,evidence_group_peak=raw_group_peak)
    else:
        # Local completion does not consume source_spanning_direct_line;
        # projection retains its trace-aware fact for its own seed checks.
        group_before = direct_role_input_preparation.group_resolution_work_bound
        facts, _pairs, separator_support = direct_role_input_preparation.local_facts_for(
            fit, registered_observations, separator_bands)
        raw_group_work.append(direct_role_input_preparation.group_resolution_work_bound-group_before)
    eligible_bands = separator_support.bands
    observations = separator_support.observations
    support_resolution = separator_support.resolution
    by_id = {item.observation_id: item for item in facts}
    roles = fit.template.roles
    from .template_measurement_plan_model import MAXIMUM_PEAK_TEMPORARY_FIXED_ALLOWANCE_BYTES
    width_interval_base_bytes = local_width_interval_stage_base_bytes(len(facts), len(roles))
    width_interval_available_bytes = (
        MAXIMUM_PEAK_TEMPORARY_FIXED_ALLOWANCE_BYTES - width_interval_base_bytes
    )
    if (fit.unbound_role_indices and local_width_interval_index_peak_bytes(len(facts))
            > width_interval_available_bytes):
        raise MemoryError("local width intervals exceed the original source metadata allowance")
    width_interval_work = width_interval_peak = 0
    # Local observations must be allowed to contradict the current Grid fit.
    # The calibrated physical template bounds legal Frame widths unless an
    # independently observed source-level W has already been established.
    # The current fitted W is the answer being checked and therefore cannot
    # filter its own counterevidence.
    frame_width = (
        fit.template.frame_width_px
        if frame_width_authority_px is None
        else frame_width_authority_px
    )
    corridor = template_role_refinement_radius_px(
        fit.pitch_fit.canonical_pitch_px
    )
    bindings = list(fit.role_bindings)
    bound_ids = {
        binding.observation_id
        for binding in bindings
        if binding is not None
    }

    # One observation may refine at most one already placed role.  A line that
    # falls in more than one role corridor retains validation-only authority.
    # Retain the complete role domain as a bounded R-bit value. This replaces
    # the old per-observation list inside the same 64*H*R metadata allowance;
    # all fact/role lookups still run in the original H*R pass.
    candidate_roles: dict[ObservationId, int] = {}
    registered_candidate_ids_by_role: dict[int, set[ObservationId]] = {
        role.role_index: set() for role in roles
    }
    # The fixed-phase local pass may consider a measured face at its own
    # ordinal. Original alternatives retain their ordinary uniqueness veto.
    raster_roles = (frozenset(ordinal_roles.raster_local_roles)
        if ordinal_roles is not None and ordinal_roles.direction == fit.template.direction
        and len(ordinal_roles.compartments) == fit.template.count else frozenset())
    for role, expected in zip(
        roles,
        fit.model_role_positions_px,
        strict=True,
    ):
        for fact in facts:
            if (
                fit.role_bindings[role.role_index] is None
                and fact.line_evidence is not None
                and (role.role in fact.qualified_anchor_roles
                     or not fact.qualified_anchor_roles and (role.role_index, fact.observation_id) in raster_roles)
                and abs(fact.coordinate_px - expected) <= corridor
            ):
                registered_candidate_ids_by_role[role.role_index].add(
                    fact.observation_id
                )
                if (
                    fact.observation_id not in bound_ids
                    and (role.role_index, fact.observation_id)
                    not in excluded_role_bindings
                ):
                    candidate_roles[fact.observation_id] = (
                        candidate_roles.get(fact.observation_id, 0)
                        | (1 << role.role_index)
                    )
    candidate_lists: dict[int, list[_candidate_model._AnchorFact]] = {
        role.role_index: [] for role in roles
    }
    for identity, role_mask in candidate_roles.items():
        if role_mask and not role_mask & (role_mask - 1):
            candidate_lists[role_mask.bit_length() - 1].append(by_id[identity])
    candidates_by_role = {}
    intrinsic_candidates_by_role = {}
    for role_index, values in candidate_lists.items():
        candidates_by_role[role_index] = tuple(
            sorted(
                values,
                key=lambda item: (
                    fit.template.direction * item.coordinate_px,
                    str(item.observation_id),
                ),
            )
        )
        intrinsic_candidates_by_role[role_index] = tuple(
            item
            for item in candidates_by_role[role_index]
            if item.observation_id in intrinsic_coordinate_authority_ids
        )

    def binding_for(fact: _candidate_model._AnchorFact) -> SequenceRoleBinding:
        return SequenceRoleBinding(
            use=SequenceBindingUse.LOCAL_REFINEMENT,
            observation_id=fact.observation_id,
            evidence_group_id=fact.evidence_group_id,
            binding_group_id=fact.binding_group_id,
            correlated_binding_group_ids=fact.correlated_binding_group_ids,
            canonical_position_px=fact.coordinate_px,
            fit_position_interval_px=fact.interval_px,
            full_position_interval_px=fact.full_interval_px,
            line_evidence=fact.line_evidence,
        )

    def normalized_interval(interval: FiniteInterval) -> FiniteInterval:
        return (interval if fit.template.direction > 0 else
                FiniteInterval(-interval.maximum, -interval.minimum))

    def width_compatible(start: FiniteInterval, end: FiniteInterval) -> bool:
        start, end = normalized_interval(start), normalized_interval(end)
        return (end.maximum - start.minimum >= frame_width.minimum - 1.0e-9
                and end.minimum - start.maximum <= frame_width.maximum + 1.0e-9)

    def width_index(candidates):
        nonlocal width_interval_work, width_interval_peak
        peak = local_width_interval_index_peak_bytes(len(candidates))
        if peak > width_interval_available_bytes:
            raise MemoryError("local width index exceeds its reserved source allowance")
        index = LocalWidthIntervalIndex(
            tuple(normalized_interval(item.full_interval_px) for item in candidates),
            maximum_temporary_bytes=width_interval_available_bytes,
        )
        width_interval_work += index.build_work_bound
        width_interval_peak = max(width_interval_peak, width_interval_base_bytes + peak)
        return index

    def possible_in(index, minimum, maximum):
        nonlocal width_interval_work
        width_interval_work += index.lookup_work_bound
        # The old physical comparison epsilon affects lookup equality only;
        # neither the native intervals nor the physical W are rewritten.
        return index.overlapping(FiniteInterval(minimum - 1.0e-9, maximum + 1.0e-9))

    def fact_fits_bound_frame(role_index: int, fact: _candidate_model._AnchorFact) -> bool:
        other_index = role_index + 1 if role_index % 2 == 0 else role_index - 1
        other = bindings[other_index]
        if other is None:
            return True
        if other.binding_support_id == fact.binding_support_id:
            return False
        if role_index % 2 == 0:
            return width_compatible(
                fact.full_interval_px,
                other.full_position_interval_px,
            )
        return width_compatible(
            other.full_position_interval_px,
            fact.full_interval_px,
        )

    def bind(role_index: int, fact: _candidate_model._AnchorFact) -> None:
        if bindings[role_index] is not None or fact.observation_id in bound_ids:
            raise ValueError("local refinement attempted a duplicate binding")
        bindings[role_index] = binding_for(fact)
        bound_ids.add(fact.observation_id)

    # Keep every original candidate in the uniqueness tests. Check the
    # selected assignment as a unit, without promoting a different line.
    original_edges = None
    partition_attempts = 0

    def original(observation_id: ObservationId) -> BoundaryEdgeObservation | None:
        nonlocal original_edges, width_interval_work, width_interval_peak
        if original_edges is None:
            if direct_role_input_preparation is None:
                original_edges = {e.observation_id: e for e in registered_observations}
                width_interval_work += 2 * len(registered_observations)
            else:
                # local_facts_for verified this exact registration before refinement.
                original_edges, build_work = direct_role_input_preparation.local_registered_edges()
                width_interval_work += build_work
            width_interval_peak = max(width_interval_peak, width_interval_base_bytes)
        return original_edges.get(observation_id)

    def measured_interval(item: SequenceRoleBinding | _candidate_model._AnchorFact) -> FiniteInterval:
        edge = original(item.observation_id)
        if edge is not None:
            return edge.effective_full_position_interval_px
        # A fixed anchor may be outside this local registration. Keep its
        # existing full interval and still check the newly proposed side.
        return item.full_position_interval_px if isinstance(item, SequenceRoleBinding) else item.full_interval_px

    def native_pair_possible(left, right) -> bool:
        # A local separator centre protects output. After uniqueness, require
        # that the registered edges themselves can still bound one photo.
        nonlocal width_interval_work
        width_interval_work += 32
        return width_compatible(measured_interval(left), measured_interval(right))

    def blocked(index, fact):
        nonlocal partition_attempts
        if ordinal_roles is None or bindings[index] is not None:
            return False
        partition_attempts += 1
        return ordinal_roles.contradicts_local_binding(fit.template, index, original(fact.observation_id),
                                                       binding_for(fact), transition_guard_px)

    def reversed_partial_pair(index: int, start: _candidate_model._AnchorFact) -> bool:
        # Two independent single-side completions may try to use the same
        # partial band backwards. Neither assignment belongs to the input
        # fit. Never undo a pre-existing role, atomic pair or explicit gap.
        nonlocal width_interval_work
        width_interval_work += 32
        # SequenceFit already requires both bindings for every measured
        # adjacency, including contact and overlap.
        if (not index or fit.role_bindings[index - 1] is not None
                or fit.role_bindings[index - 2] is None or fit.role_bindings[index + 1] is None):
            return False
        end = bindings[index - 1]
        if (end is None or end.binding_support_id != start.binding_support_id
                or end.observation_id in intrinsic_coordinate_authority_ids
                or start.observation_id in intrinsic_coordinate_authority_ids):
            return False
        component = component_by_band_id.get(start.binding_support_id)
        pair = (start.observation_id, end.observation_id)[::fit.template.direction]
        return (component is not None and component.role_authority_state == EvidenceState.UNAVAILABLE
                and component.pair_edge_observation_ids == (pair,))

    # A source-spanning separator is an atomic END -> material -> START fact.
    # Apply it before individual frame closure so its two sides cannot be
    # mixed with another band interpretation.
    bound_role_by_id = {
        binding.observation_id: role_index
        for role_index, binding in enumerate(bindings)
        if binding is not None
    }
    component_by_band_id = {
        identity: component
        for component in support_resolution.components
        for identity in component.band_observation_ids
    }
    role_authority_band_ids = {
        band.observation_id
        for band in eligible_bands
        for component in (component_by_band_id[band.observation_id],)
        if component.role_authority_state == EvidenceState.SUPPORTED
        and (
            band.left_edge_observation_id,
            band.right_edge_observation_id,
        )
        == component.role_authority_pair_edge_observation_ids
    }
    # A lone coordinate cannot reopen an assignment independently refuted
    # by a complete pair. Keep both candidates and all opposing observations
    # in the original uniqueness tests. Never use this to select a runner.
    opposed = {
        key
        for band in eligible_bands
        for key in contradicted_component_roles(
            band, component_by_band_id[band.observation_id], fit.template.direction)
    } if frame_width_authority_px is not None else ()
    relation_pairs: dict[int, set[tuple[ObservationId, ObservationId]]] = {}
    end_role_mask = sum(1 << index for index in range(1, len(roles), 2))
    # Components have disjoint endpoint sets and authorize only one exact
    # pair each. Together with per-pair joint uniqueness, that existing owner
    # prevents an endpoint from acquiring two atomic ordinal assignments.
    for band in separator_bands:
        # Normal material eligibility already owns the upper gap bound.
        # A directly measured narrow separator need not equal nominal pitch-W.
        if band.observation_id not in role_authority_band_ids:
            continue
        left = by_id.get(band.left_edge_observation_id)
        right = by_id.get(band.right_edge_observation_id)
        if (
            left is None
            or right is None
            or left.line_evidence is None
            or right.line_evidence is None
            or left.binding_support_id != right.binding_support_id
        ):
            continue
        left_roles = (
            1 << bound_role_by_id[left.observation_id]
            if left.observation_id in bound_role_by_id
            else candidate_roles.get(left.observation_id, 0)
        )
        right_roles = (
            1 << bound_role_by_id[right.observation_id]
            if right.observation_id in bound_role_by_id
            else candidate_roles.get(right.observation_id, 0)
        )
        # The material supplies the ordered END -> next START relation. A
        # reverse pixel-role possibility must remain in the original domain,
        # but cannot be a second assignment of this complete material pair.
        # No role or candidate product is enumerated.
        paired_roles = left_roles & (right_roles >> 1) & end_role_mask
        if not paired_roles:
            continue
        if paired_roles & (paired_roles - 1):
            # Never choose this pair separately in multiple adjacency buckets.
            continue
        left_role = paired_roles.bit_length() - 1
        right_role = left_role + 1
        if (
            left_role % 2 != 1
            or right_role != left_role + 1
            or not fact_fits_bound_frame(left_role, left)
            or not fact_fits_bound_frame(right_role, right)
        ):
            continue
        relation_pairs.setdefault(left_role // 2, set()).add(
            (left.observation_id, right.observation_id)
        )
    for adjacency_index in range(max(0, fit.template.count - 1)):
        pairs = relation_pairs.get(adjacency_index, set())
        if len(pairs) != 1:
            continue
        left_id, right_id = next(iter(pairs))
        left_role = 2 * adjacency_index + 1
        right_role = left_role + 1
        left_start, right_end = bindings[left_role - 1], bindings[right_role + 1]
        if ((bindings[left_role] is None and left_start is not None
             and not native_pair_possible(left_start, by_id[left_id]))
                or (bindings[right_role] is None and right_end is not None
                    and not native_pair_possible(by_id[right_id], right_end))):
            continue
        if blocked(left_role, by_id[left_id]) or blocked(right_role, by_id[right_id]):
            continue
        if bindings[left_role] is None:
            bind(left_role, by_id[left_id])
        if bindings[right_role] is None:
            bind(right_role, by_id[right_id])

    def remaining(
        role_index: int,
        *,
        intrinsic: bool = False,
    ) -> tuple[_candidate_model._AnchorFact, ...]:
        return tuple(
            item
            for item in (
                intrinsic_candidates_by_role[role_index]
                if intrinsic
                else candidates_by_role[role_index]
            )
            if item.observation_id not in bound_ids
        )

    def unique_missing(
        candidates: tuple[_candidate_model._AnchorFact, ...],
        *,
        other: SequenceRoleBinding,
        missing_start: bool,
    ) -> _candidate_model._AnchorFact | None:
        if not candidates:
            return None
        other_interval = normalized_interval(other.full_position_interval_px)
        if missing_start:
            minimum = other_interval.minimum - frame_width.maximum
            maximum = other_interval.maximum - frame_width.minimum
        else:
            minimum = other_interval.minimum + frame_width.minimum
            maximum = other_interval.maximum + frame_width.maximum
        count, position = possible_in(width_index(candidates), minimum, maximum)
        if count != 1:
            return None
        assert position is not None
        selected = candidates[position]
        if selected.binding_support_id == other.binding_support_id:
            return None
        return selected

    def unique_pair(
        starts: tuple[_candidate_model._AnchorFact, ...],
        ends: tuple[_candidate_model._AnchorFact, ...],
    ) -> tuple[_candidate_model._AnchorFact, _candidate_model._AnchorFact] | None:
        if not starts or not ends:
            return None
        index = width_index(ends)
        selected: tuple[_candidate_model._AnchorFact, _candidate_model._AnchorFact] | None = None
        for start in starts:
            interval = normalized_interval(start.full_interval_px)
            count, position = possible_in(index,
                interval.minimum + frame_width.minimum,
                interval.maximum + frame_width.maximum)
            if count > 1:
                return None
            if count == 0:
                continue
            assert position is not None
            candidate = ends[position]
            if candidate.binding_support_id == start.binding_support_id:
                continue
            if selected is not None:
                return None
            selected = (start, candidate)
        return selected

    for slot_index in range(fit.template.count):
        start_index = 2 * slot_index
        end_index = start_index + 1
        start = bindings[start_index]
        end = bindings[end_index]
        if start is None and end is None:
            remaining_starts = remaining(start_index)
            remaining_ends = remaining(end_index)
            intrinsic_starts = remaining(start_index, intrinsic=True)
            intrinsic_ends = remaining(end_index, intrinsic=True)
            pair = unique_pair(
                intrinsic_starts,
                intrinsic_ends,
            )
            if pair is None:
                pair = unique_pair(
                    remaining_starts,
                    remaining_ends,
                )
            if pair is not None:
                # The complete uniqueness test precedes this check. A nominal
                # width cannot associate two otherwise unqualified edges seen
                # together on at most one ray. Neither is replaced.
                left, right = pair
                if (left.direct_trace_coordinates_px and right.direct_trace_coordinates_px
                        and left.observation_id not in intrinsic_coordinate_authority_ids
                        and right.observation_id not in intrinsic_coordinate_authority_ids):
                    a, b = left.direct_trace_coordinates_px, right.direct_trace_coordinates_px
                    trace_work = 4 + 2 * (len(a) + len(b))
                    width_interval_work += min(trace_work, JOINT_TRACE_WORK_PER_FRAME)
                    if (trace_work > JOINT_TRACE_WORK_PER_FRAME
                            or JOINT_TRACE_SCRATCH_BYTES > width_interval_available_bytes):
                        continue
                    width_interval_peak = max(width_interval_peak, width_interval_base_bytes + JOINT_TRACE_SCRATCH_BYTES)
                    if not _has_joint_trace_span(a, b):
                        continue
                if not native_pair_possible(left, right) or blocked(start_index, left) or blocked(end_index, right):
                    continue
                bind(start_index, pair[0])
                bind(end_index, pair[1])
            elif frame_width_authority_px is not None:
                # An independently closed source W may complete one Frame
                # from one native coordinate.  It cannot choose between two
                # observed sides: the opposite registered corridor must be
                # empty, and the retained side must own its coordinate
                # without relational transfer from that missing opposite.
                if (
                    len(intrinsic_starts) == 1
                    and not registered_candidate_ids_by_role[end_index]
                    and (intrinsic_starts[0].observation_id, BoundaryRole.START) not in opposed
                    and not blocked(start_index, intrinsic_starts[0])
                ):
                    bind(start_index, intrinsic_starts[0])
                elif (
                    len(intrinsic_ends) == 1
                    and not registered_candidate_ids_by_role[start_index]
                    and (intrinsic_ends[0].observation_id, BoundaryRole.END) not in opposed
                    and not blocked(end_index, intrinsic_ends[0])
                ):
                    bind(end_index, intrinsic_ends[0])
        elif start is None:
            candidate = unique_missing(
                remaining(start_index, intrinsic=True),
                other=end,
                missing_start=True,
            )
            if candidate is None:
                candidate = unique_missing(
                    remaining(start_index),
                    other=end,
                    missing_start=True,
                )
            if candidate is not None and native_pair_possible(candidate, end) and not blocked(start_index, candidate):
                if reversed_partial_pair(start_index, candidate):
                    # Each line has only one candidate role. Keep the raw
                    # evidence and do not retry either completed search.
                    bound_ids.remove(bindings[start_index - 1].observation_id)
                    bindings[start_index - 1] = None
                    continue
                bind(start_index, candidate)
        elif end is None:
            candidate = unique_missing(
                remaining(end_index, intrinsic=True),
                other=start,
                missing_start=False,
            )
            if candidate is None:
                candidate = unique_missing(
                    remaining(end_index),
                    other=start,
                    missing_start=False,
                )
            if candidate is not None and native_pair_possible(start, candidate) and not blocked(end_index, candidate):
                bind(end_index, candidate)

    added = tuple(
        binding
        for old, binding in zip(fit.role_bindings, bindings, strict=True)
        if old is None and binding is not None
    )
    if not added:
        return _candidate_model._LocalRoleRefinement(
            fit,
            len(roles) * len(facts),
            0,
            width_interval_work,
            width_interval_peak,
            sum(raw_group_work),max(raw_group_peak,default=0),
            partition_attempts,
        )
    added_ids = {item.observation_id for item in added}
    role_intervals = list(fit.model_role_intervals_px)
    full_role_intervals = list(fit.model_full_role_intervals_px)
    for role_index, binding in enumerate(bindings):
        if binding is None or binding.observation_id not in added_ids:
            continue
        canonical = fit.model_role_positions_px[role_index]
        current = role_intervals[role_index]
        role_intervals[role_index] = FiniteInterval(
            min(current.minimum, binding.fit_position_interval_px.minimum, canonical),
            max(current.maximum, binding.fit_position_interval_px.maximum, canonical),
        )
        current_full = full_role_intervals[role_index]
        full_role_intervals[role_index] = FiniteInterval(
            min(
                current_full.minimum,
                binding.full_position_interval_px.minimum,
                canonical,
            ),
            max(
                current_full.maximum,
                binding.full_position_interval_px.maximum,
                canonical,
            ),
        )
    direct_added = sum(by_id[item.observation_id].direct for item in added)
    refined = replace(
        fit,
        model_role_intervals_px=tuple(role_intervals),
        model_full_role_intervals_px=tuple(full_role_intervals),
        role_bindings=tuple(bindings),
        contradicted_observation_count=max(
            0,
            fit.contradicted_observation_count - direct_added,
        ),
    )
    return _candidate_model._LocalRoleRefinement(
        refined,
        len(roles) * len(facts),
        len(added),
        width_interval_work,
        width_interval_peak,
        sum(raw_group_work),max(raw_group_peak,default=0),
        partition_attempts,
    )
