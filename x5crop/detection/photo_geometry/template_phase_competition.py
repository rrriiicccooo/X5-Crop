"""Bounded sequence phase competition."""

from __future__ import annotations

from bisect import bisect_left, bisect_right
from dataclasses import replace
import math
from typing import Callable, Sequence

from ...domain import EvidenceState, FiniteInterval, ObservationId, PositiveInterval
from .interval_math import add, scale
from .measurement_model import PhotoBoundaryMeasurementSet
from .model import (
    BoundaryAxis,
    BoundaryEvidenceState,
    BoundaryRole,
    PHOTO_BOUNDARY_MEASUREMENT_SPEC,
    SPATIAL_SUPPORT_REGION_COUNT,
)
from .native_ordinal_role_evidence import ordinal_role_check_work
from .output_model import sampling_authority_bounds
from .observation_types import (
    BoundaryEdgeObservation,
    OuterMaterialBoundaryObservation,
    SeparatorBandObservation,
)
from .template_contact import ContactEdgeObservation
from .template_overlap import OverlapEdgePairObservation
from .template_model import (
    AdjacencyRelation,
    ContactRelation,
    OverlapRelation,
    SeparatorRelation,
    SequenceBindingUse,
    SequenceFit,
    TemplateSearchReceipt,
    TemplateSpec,
    adjacency_relation_required_bindings,
    adjacency_prefix_positions,
    ordered_template_roles,
)
from .template_adjacency_coverage import unbound_partner_coverage
from .template_adjacency_topology import (
    overlap_partner_excluded, unbound_registered_adjacency_counterevidence,
)
from .template_direct_role_authority import assess_direct_role_binding_authorities
from .template_phase_model import (
    PhaseCandidateAuthorityProjection,
    PhaseCandidateProjectionBasis,
    PhaseCandidateProjectionOutcome,
    PhaseFailureKind,
    PhaseFitResult,
    PhaseFitStatus,
    PhaseRetainedProposalBasis,
    PhaseWinnerBasis,
    _TerminalPhaseDiagnostic,
)
from .template_native_retention import select_native_phase_retention
from .template_source_domain import (
    PhaseSourceDomain, PaddedTerminalAdmission, prove_projected_padded_terminal, source_clipped_terminal_roles,
)
from .template_source_clipped import select_source_clipped_phase_retention
from .template_nominal_grid_model import CalibratedNominalGridPrior
from .template_pitch import registered_separator_center_sources
from . import (
    template_phase_candidate_model as _candidate_model,
    template_phase_fitting as _fitting,
    template_phase_observations as _observations,
    template_phase_projection as _projection,
    template_phase_state as _state,
)


def _unseparated_completion_competitor(
    best: _candidate_model._BoundFit,
    candidates: Sequence[_candidate_model._BoundFit],
) -> int | None:
    """Check every discrete interpretation without materializing completions.

    Continuous merging can add anchors from several partial fits. Ranking a
    merged winner against an uncompleted runner compares a support total to a
    lower bound. Static identity groups provide an intentionally loose upper
    bound over connected phase and role-interval components. Coordinate conflicts can
    only reduce support. Sorting plus indexed passes avoids pairwise scans and
    Cartesian products; an interval gap cannot be crossed by continuous merges.
    """

    def identity(fit: SequenceFit) -> tuple[object, ...]:
        return (
            fit.template,
            fit.lattice_parameter_fit_basis,
            fit.calibrated_nominal_grid_fit_state,
            fit.phase_lattice_fit.integer_slot_offset,
            fit.adjacency_relations,
        )

    groups: dict[tuple[object, ...], list[int]] = {}
    for index, candidate in enumerate(candidates):
        groups.setdefault(identity(candidate.fit), []).append(index)
    # A role bound in every member can never lose its identity in a merge.
    # Partition on these shared roles before taking loose support unions, so
    # evidence from an irreconcilable observed endpoint cannot inflate a rival.
    partitions: dict[tuple[int, tuple[ObservationId, ...]], list[int]] = {}
    for group_index, indices in enumerate(groups.values()):
        common_roles = [
            role for role, binding in enumerate(candidates[indices[0]].fit.role_bindings)
            if binding is not None
        ]
        for index in indices[1:]:
            common_roles = [
                role for role in common_roles
                if candidates[index].fit.role_bindings[role] is not None
            ]
        for index in indices:
            signature = []
            for role in common_roles:
                binding = candidates[index].fit.role_bindings[role]
                assert binding is not None
                signature.append(binding.observation_id)
            partitions.setdefault((group_index, tuple(signature)), []).append(index)
    groups.clear()
    bounds: dict[int, tuple[int, float, int]] = {}
    for indices in partitions.values():
        components = [indices]
        for role in range(-1, len(candidates[indices[0]].fit.role_bindings)):
            refined: list[list[int]] = []
            for members in components:
                if len(members) == 1:
                    refined.append(members)
                    continue
                intervals = {
                    index: (
                        candidates[index].fit.phase_lattice_fit.absolute_phase_interval_px
                        if role == -1
                        else candidates[index].fit.model_full_role_intervals_px[role]
                    )
                    for index in members
                }
                if role >= 0:
                    identity_hulls: dict[ObservationId, FiniteInterval] = {}
                    for index in members:
                        binding = candidates[index].fit.role_bindings[role]
                        if binding is not None:
                            previous = identity_hulls.get(binding.observation_id)
                            identity_hulls[binding.observation_id] = (
                                intervals[index] if previous is None
                                else _state._interval_hull(previous, intervals[index])
                            )
                    for index in members:
                        binding = candidates[index].fit.role_bindings[role]
                        if binding is not None:
                            # Same coordinate identity may merge even when its
                            # model intervals differ. Its hull can then bridge
                            # an unbound candidate, so retain that possibility.
                            intervals[index] = identity_hulls[binding.observation_id]
                component: list[int] = []
                maximum = -float("inf")
                for index in sorted(members, key=lambda item: intervals[item].minimum):
                    interval = intervals[index]
                    if component and interval.minimum > maximum:
                        refined.append(component)
                        component = []
                        maximum = -float("inf")
                    component.append(index)
                    maximum = max(maximum, interval.maximum)
                refined.append(component)
            components = refined
        for component in components:
            locations = {
                location for index in component
                for location in candidates[index].fit.phase_support_locations
            }
            coverage = max(candidates[index].fit.phase_support_coverage for index in component)
            bound = (len(locations), coverage, len(component))
            for member in component:
                bounds[member] = bound
    for index, candidate in enumerate(candidates):
        fit = candidate.fit
        # A late interval bridge can make previously discrete records mergeable
        # with the final best. They may add mutually conflicting identities or
        # extend its required hull; continuity alone does not absorb either fact.
        if _state._continuous_state_is_absorbed(best.fit, fit):
            continue
        if _state._topology_signature(best.fit) != _state._topology_signature(fit):
            # More support for one mapping does not contradict another
            # independently authorized contact/overlap topology.
            return index
        support_count, coverage, count = bounds[index]
        if count == 1:
            if _clear_winner_basis(best, candidate) is None:
                return index
            continue
        if best.fit.phase_support_count > support_count:
            continue
        if (
            best.fit.phase_support_count == support_count
            and best.fit.phase_support_coverage >= coverage + 0.35
        ):
            continue
        # A completion's residual cannot be assumed positive. Its lower bound
        # is zero, so residual separation cannot reject it without a full fit.
        return index
    return None


def _candidate_respects_holder(
    fit: SequenceFit,
    *,
    holder_span_px: FiniteInterval | None,
    holder_slack_px: float,
) -> bool:
    """Keep the canonical competition's original holder admission."""

    limits = _observations._holder_limits(holder_span_px)
    positions = fit.model_role_positions_px
    return limits is None or (
        min(positions) >= limits[0] - holder_slack_px
        and max(positions) <= limits[1] + holder_slack_px
    )


def _candidate_respects_holder_or_terminal_source(
    fit: SequenceFit,
    *,
    holder_span_px: FiniteInterval | None,
    holder_slack_px: float,
    source_domain: PhaseSourceDomain | None,
) -> bool:
    """Retain true source-terminal fits for independent evidence checks."""

    if _candidate_respects_holder(
        fit, holder_span_px=holder_span_px, holder_slack_px=holder_slack_px,
    ):
        return True
    if source_domain is None:
        return False
    return source_clipped_terminal_roles(fit, source_domain) is not None


def _ordinary_seed_domain_bounds(
    template: TemplateSpec,
    pitch: FiniteInterval,
    holder_limits: tuple[float, float],
    holder_slack: float,
    source_domain: PhaseSourceDomain | None,
    maximum_coordinate_magnitude: float,
) -> tuple[tuple[tuple[float, float], ...], ...]:
    """Necessary required-anchor centers for the original fit's domain admission."""
    roles = template.roles
    width = FiniteInterval(template.frame_width_px.minimum, template.frame_width_px.maximum)
    limits = [(holder_limits[0] - holder_slack, holder_limits[1] + holder_slack)]
    target_roles = [(roles[0], roles[-1])]
    if source_domain is not None:
        bounds = sampling_authority_bounds(source_domain.sampling_authority_box, source_domain.source_extent)
        limits.append((bounds[0], bounds[2]) if source_domain.width_axis == BoundaryAxis.X
                      else (bounds[1], bounds[3]))
        # For multiple photos the interior roles must lie in the sampled domain.
        # For one photo the pair must overlap it. Both allow true clipped terminals.
        target_roles.append((roles[1], roles[-2]))
    rounding_guard = 32 * math.ulp(max(1.0, maximum_coordinate_magnitude,
        *(abs(end) for bound in limits for end in bound),
        template.count * pitch.maximum + width.maximum))
    residual = _fitting._required_role_residual_limit_px(width.maximum) + rounding_guard

    def relative(target, anchor):
        return add(
            scale(pitch, target.slot_index - anchor.slot_index),
            scale(width, int(target.role == BoundaryRole.END) - int(anchor.role == BoundaryRole.END)),
        )

    domains = []
    for (low, high), (low_role, high_role) in zip(limits, target_roles, strict=True):
        if template.direction < 0:
            low, high = -high, -low
        domains.append(tuple(
            (low - relative(low_role, anchor).maximum - residual,
             high - relative(high_role, anchor).minimum + residual)
            for anchor in roles
        ))
    return tuple(domains)


def _candidate_respects_phase_anchor_ceiling(fit, ceiling) -> bool:
    return ceiling is None or all(
        (role_index, binding.observation_id) in ceiling
        for role_index, binding in enumerate(fit.role_bindings)
        if binding is not None and binding.use == SequenceBindingUse.PHASE_ANCHOR
    )


def fit_template_phase(
    observations: Sequence[BoundaryEdgeObservation],
    template: TemplateSpec,
    *,
    separator_bands: Sequence[SeparatorBandObservation] = (),
    outer_material_boundaries: Sequence[
        OuterMaterialBoundaryObservation
    ] = (),
    scale_px_per_mm: PositiveInterval | float | None = None,
    holder_span_px: FiniteInterval | None = None,
    source_domain: PhaseSourceDomain | None = None,
    phase_authority_px: FiniteInterval | None = None,
    separator_phase_support_ids: tuple[ObservationId, ...] = (),
    separator_center_source_ids: tuple[ObservationId, ...] = (),
    adjacency_relations: Sequence[AdjacencyRelation] = (),
    contact_edge_observations: Sequence[ContactEdgeObservation] = (),
    overlap_edge_pair_observations: Sequence[
        OverlapEdgePairObservation
    ] = (),
    sequence_measurement_sets: Sequence[PhotoBoundaryMeasurementSet] = (),
    calibrated_nominal_grid_prior: CalibratedNominalGridPrior | None = None,
    phase_anchor_authority_ceiling: (
        tuple[tuple[int, ObservationId], ...] | None
    ) = None,
    max_observations: int = 512,
    projection_snapshot_capture=None,
    observe_competing_contacts=None,
    observe_native_ordinals=None,
) -> PhaseFitResult:
    """Fit `{phase, W, pitch}` without building a chain product."""

    if max_observations <= 0:
        raise ValueError("phase observation bound must be positive")
    if separator_phase_support_ids and (
        not isinstance(separator_phase_support_ids, tuple)
        or len(separator_phase_support_ids) != 2
        or not all(isinstance(identity, ObservationId) for identity in separator_phase_support_ids)
        or len(set(separator_phase_support_ids)) != 2
        or template.count != 3
        or phase_authority_px is None
        or adjacency_relations
        or phase_anchor_authority_ceiling is not None
        or not sequence_measurement_sets
        or not set(separator_phase_support_ids).issubset(
            band.observation_id for band in separator_bands
            if band.evidence_state == BoundaryEvidenceState.SUPPORT
            and band.material_support_region_count == SPATIAL_SUPPORT_REGION_COUNT
        )
    ):
        raise ValueError("separator phase support requires two registered whole-height material bands")
    if source_domain is not None:
        if not isinstance(source_domain, PhaseSourceDomain):
            raise TypeError("phase source domain must be typed")
        source_domain.validate_registration(
            holder_span_px,
            tuple(sequence_measurement_sets),
        )
    registered_observations = tuple(observations)
    if separator_center_source_ids and (
        not 3 <= len(separator_center_source_ids) < template.count
        or separator_phase_support_ids or not sequence_measurement_sets
        or calibrated_nominal_grid_prior is None
        or calibrated_nominal_grid_prior.state != EvidenceState.SUPPORTED
    ):
        raise ValueError("registered separator centers require a measured Grid scope")
    separator_center_sources = registered_separator_center_sources(
        registered_observations, separator_bands, separator_center_source_ids, template.direction,
    )
    contact_edges = tuple(contact_edge_observations)
    if any(not isinstance(item, ContactEdgeObservation) for item in contact_edges):
        raise TypeError("phase contact observations must be typed")
    overlap_pairs = tuple(overlap_edge_pair_observations)
    if any(not isinstance(item, OverlapEdgePairObservation) for item in overlap_pairs):
        raise TypeError("phase overlap observations must be typed")
    separator_support = _observations.prepare_phase_separator_support(
        registered_observations,
        separator_bands,
        maximum_material_gap_px=template.gap_prior_px.maximum,
    )
    phase_separator_bands = separator_support.bands
    separator_support_ids = separator_support.resolution.edge_component_ids
    observations = separator_support.observations
    fact_metadata_bytes = _candidate_model.phase_fact_metadata_byte_bound(len(observations))
    from .template_direct_role_authority import potential_aggregate_coordinate_role_masks
    relational_coordinate_masks = (potential_aggregate_coordinate_role_masks(
        template, frozenset(item.observation_id for item in observations),
        separator_bands, outer_material_boundaries, contact_edges,
        overlap_pairs,
    ) if phase_anchor_authority_ceiling is None and sequence_measurement_sets
         and len(observations) <= max_observations else None)
    raw_group_work = []
    raw_group_peak = []
    facts = _observations._facts(
        observations,
        separator_support_ids=separator_support_ids,
        separator_support_resolution=separator_support.resolution,
        registered_trace_positions_px=(
            sequence_measurement_sets[0].query.trace_positions_px
            if sequence_measurement_sets else ()
        ),
        relational_coordinate_candidate_masks=relational_coordinate_masks,
        evidence_group_work=raw_group_work,
        evidence_group_peak=raw_group_peak,
    )
    del relational_coordinate_masks
    direct = tuple(item for item in facts if item.direct)
    separator_pairs = _observations._separator_pair_facts(
        phase_separator_bands,
        direct,
        maximum_material_gap_px=template.gap_prior_px.maximum,
    )
    roles = ordered_template_roles(template.count)
    if phase_anchor_authority_ceiling is not None:
        if (
            phase_anchor_authority_ceiling
            != tuple(sorted(set(phase_anchor_authority_ceiling)))
            or any(
                not 0 <= role_index < len(roles)
                or not isinstance(observation_id, ObservationId)
                for role_index, observation_id
                in phase_anchor_authority_ceiling
            )
            or len({item[0] for item in phase_anchor_authority_ceiling})
            != len(phase_anchor_authority_ceiling)
        ):
            raise ValueError("phase-anchor authority ceiling is invalid")
    relations = _observations._relations(adjacency_relations, template.count)
    base = TemplateSearchReceipt(
        observation_count=len(facts),
        role_count=len(roles),
        phase_lookup_count=0,
        role_binding_count=0,
        adjacency_relation_evaluation_count=len(relations),
        local_refinement_lookup_count=0,
        local_refinement_binding_count=0,
        phase_hypothesis_count=0,
        phase_offset_lookup_count=0,
        direct_observation_count=len(direct),
        inferred_role_count=0,
        peak_temporary_bytes=fact_metadata_bytes,
    )
    direct_ids = tuple(item.observation_id for item in direct)
    candidates = ()
    projection_records = ()
    seed_domain_role_visit_bound = 0
    seed_domain_rejected_count = 0
    padded_terminal_admissions: dict[int, PaddedTerminalAdmission] = {}
    effective_phase_anchor_authority_ceiling = phase_anchor_authority_ceiling

    recorded_members = None

    def phase_members():
        nonlocal recorded_members
        if recorded_members is not None:
            return recorded_members
        from .template_phase_membership import PhaseCompetitionMember

        records = projection_records or tuple((candidate, None, None) for candidate in candidates)
        recorded_members = tuple(PhaseCompetitionMember(
            record_ordinal=index, input_fit=original.fit,
            projected_fit=None if projected is None else projected.fit,
            projection=projection, input_residual_compatible=original.residual_compatible,
            projected_residual_compatible=(None if projected is None else projected.residual_compatible),
            holder_admitted=_candidate_respects_holder(original.fit, holder_span_px=holder_span_px,
                holder_slack_px=(template.frame_width_px.minimum + template.frame_width_px.maximum) * 0.02),
            source_terminal_role_indices=terminals or (),
            source_domain_admitted=None if source_domain is None else terminals is not None,
            phase_anchor_ceiling_satisfied=_candidate_respects_phase_anchor_ceiling(
                original.fit if projected is None else projected.fit,
                effective_phase_anchor_authority_ceiling),
            padded_terminal_admission=padded_terminal_admissions.get(index),
        ) for index, (original, projected, projection) in enumerate(records)
          for terminals in (None if source_domain is None else source_clipped_terminal_roles(original.fit, source_domain),))
        return recorded_members

    def finish(result: PhaseFitResult) -> PhaseFitResult:
        result = replace(result,receipt=replace(result.receipt,
            raw_group_resolution_work_bound=result.receipt.raw_group_resolution_work_bound+sum(raw_group_work),
            peak_temporary_bytes=max(result.receipt.peak_temporary_bytes,max(raw_group_peak,default=0)),
            phase_seed_domain_role_visit_bound=seed_domain_role_visit_bound,
            phase_seed_domain_rejected_count=seed_domain_rejected_count))
        from .template_phase_membership import (
            PhaseCompetitionInputContext, build_phase_competition_scope,
        )
        members = phase_members()
        limits = _observations._holder_limits(holder_span_px)
        scope = build_phase_competition_scope(
            template=template, phase_authority_px=phase_authority_px,
            holder_span_px=None if limits is None else FiniteInterval(*limits),
            source_domain=source_domain, adjacency_relations=relations,
            phase_anchor_authority_ceiling=phase_anchor_authority_ceiling,
            projection_evaluated=bool(projection_records),
            bound_exceeded=result.status == PhaseFitStatus.BOUND_EXCEEDED,
            receipt=result.receipt, members=members,
            input_context=PhaseCompetitionInputContext(
                None if scale_px_per_mm is None else _candidate_model._positive(scale_px_per_mm),
                tuple(item.query.query_id for item in sequence_measurement_sets),
                calibrated_nominal_grid_prior, max_observations,
                tuple(item.observation_id for item in contact_edges),
                tuple(item.observation_id for item in overlap_pairs),
                separator_phase_support_ids, separator_center_source_ids),
        )
        if projection_snapshot_capture is not None:
            projection_snapshot_capture.commit_scope(scope)
        return replace(result, competition_scopes=(scope,),
            competition_scope_evaluations=(scope.scope_id,),
            current_competition_scope_id=scope.scope_id,
            receipt=replace(result.receipt, phase_producer_scope_count=1,
                phase_producer_record_count=len(members),
                peak_temporary_bytes=result.receipt.peak_temporary_bytes + scope.retained_bytes))

    if len(facts) > max_observations:
        return finish(PhaseFitResult(
            template,
            None,
            None,
            PhaseFitStatus.BOUND_EXCEEDED,
            "phase observation bound exceeded",
            base,
            direct_ids,
            PhaseFailureKind.OBSERVATION_BOUND_EXCEEDED,
        ))
    if not direct:
        return finish(PhaseFitResult(
            template,
            None,
            None,
            PhaseFitStatus.UNRESOLVED,
            "phase requires direct edge evidence",
            base,
            direct_ids,
            PhaseFailureKind.DIRECT_PHASE_ANCHOR_UNAVAILABLE,
        ))
    measurement_scale = (
        None if scale_px_per_mm is None else _candidate_model._positive(scale_px_per_mm)
    )
    fit_residual_limit_px = (
        None
        if measurement_scale is None
        else PHOTO_BOUNDARY_MEASUREMENT_SPEC.line_connection_allowance_px(
            measurement_scale.maximum
        )
    )
    width = FiniteInterval(
        template.frame_width_px.minimum,
        template.frame_width_px.maximum,
    )
    gap_pitch = FiniteInterval(
        width.minimum + template.gap_prior_px.minimum,
        width.maximum + template.gap_prior_px.maximum,
    )
    declared_pitch = FiniteInterval(
        template.pitch_px.minimum,
        template.pitch_px.maximum,
    )
    minimum = max(gap_pitch.minimum, declared_pitch.minimum)
    maximum = min(gap_pitch.maximum, declared_pitch.maximum)
    if maximum < minimum:
        raise ValueError("template pitch and gap prior have no common interval")
    pitch_authority = FiniteInterval(minimum, maximum)
    prefixes = adjacency_prefix_positions(relations, template.count)
    width0 = width.center
    pitch0 = pitch_authority.center
    coordinates = tuple(item.coordinate_px for item in direct)
    nominal_span = (
        width0
        + max(0, template.count - 1) * pitch0
        + prefixes[-1]
    )
    span_window = max(3.0, pitch0 * 0.35)
    maximum_hypotheses = max(1, len(facts)) * max(6, len(roles))
    holder_slack = width0 * 0.04
    seed_registration_overflow = False
    seed_values: dict[
        tuple[float, float, tuple[AdjacencyRelation, ...]],
        _candidate_model._PhaseSeed | None,
    ] = {}
    nonseparator_required_bindings = adjacency_relation_required_bindings(
        tuple(
            relation
            for relation in relations
            if not isinstance(relation, SeparatorRelation)
        )
    )
    effective_phase_anchor_authority_ceiling = (
        None
        if phase_anchor_authority_ceiling is None
        else frozenset(
            {
                *phase_anchor_authority_ceiling,
                *nonseparator_required_bindings,
            }
        )
    )
    terminal_role_evidence = (
        {
            item.observation_id: item.added_regional_tone_role
            for item in observations
            if item.added_regional_tone_role is not None
        }
        if template.count > 1
        and effective_phase_anchor_authority_ceiling is None
        and calibrated_nominal_grid_prior is not None
        and calibrated_nominal_grid_prior.state == EvidenceState.SUPPORTED
        and all(isinstance(item, SeparatorRelation) for item in relations)
        else {}
    )

    def prepare_seed(seed: _candidate_model._PhaseSeed) -> _candidate_model._PhaseSeed | None:
        if nonseparator_required_bindings:
            try:
                seed = replace(
                    seed,
                    required_bindings=tuple(
                        sorted(
                            {
                                *seed.required_bindings,
                                *nonseparator_required_bindings,
                            },
                            key=lambda item: (item[0], str(item[1])),
                        )
                    ),
                )
            except ValueError:
                return None
        return seed

    def register_seed(seed: _candidate_model._PhaseSeed) -> None:
        nonlocal seed_registration_overflow
        seed = prepare_seed(seed)
        if seed is None:
            return
        key = seed.geometry_key
        if key not in seed_values:
            if len(seed_values) >= maximum_hypotheses:
                seed_registration_overflow = True
                return
            seed_values[key] = seed
            return
        current = seed_values[key]
        if current is None:
            return
        merged = set(current.required_bindings) | set(seed.required_bindings)
        role_to_observation: dict[int, ObservationId] = {}
        for role_index, observation_id in merged:
            if (
                role_index in role_to_observation
                and role_to_observation[role_index] != observation_id
            ):
                seed_values[key] = None
                return
            role_to_observation[role_index] = observation_id
        try:
            representative = min((current, seed), key=lambda item: (item.phase_px, item.pitch_px))
            seed_values[key] = _candidate_model._PhaseSeed(
                representative.phase_px,
                representative.pitch_px,
                tuple(
                    sorted(merged, key=lambda item: (item[0], str(item[1])))
                ),
                seed.adjacency_relations,
            )
        except ValueError:
            seed_values[key] = None

    def generate_seeds(register_seed: Callable[[_candidate_model._PhaseSeed], None]) -> None:
        nonlocal seed_registration_overflow
        existing_contact = any(
            isinstance(item, ContactRelation) for item in relations
        )
        existing_overlap = any(
            isinstance(item, OverlapRelation) for item in relations
        )
        ordinary_topology = not (existing_contact or existing_overlap)
        if ordinary_topology:
            for seed in _observations._separator_phase_seeds(
                    phase_separator_bands,
                    direct,
                    roles,
                    template,
                    width=width0,
                    pitch=pitch0,
                    prefixes=prefixes,
                ):
                register_seed(replace(seed, adjacency_relations=relations))
        if not relations or existing_contact:
            for seed in _observations._contact_phase_seeds(
                contact_edges,
                direct,
                roles,
                template,
                width=width,
                pitch=pitch_authority,
                base_relations=relations,
            ):
                register_seed(seed)
        if not relations or existing_overlap:
            for seed in _observations._overlap_phase_seeds(
                overlap_pairs,
                direct,
                roles,
                template,
                width=width,
                pitch=pitch_authority,
                base_relations=relations,
            ):
                register_seed(seed)
        # A single Frame has no pitch observation. Only an independently
        # measured complete pair can add a two-role seed in this case.
        if not ordinary_topology:
            pass
        elif template.count == 1:
            pair = () if source_domain is None else source_domain.complete_aperture_roles
            if pair:
                roles_by_id = {item.observation_id: item for item in direct}
                start, end = (roles_by_id.get(identity) for identity in pair)
                if (start is not None and end is not None
                        and start.qualified_anchor_roles == (BoundaryRole.START,)
                        and end.qualified_anchor_roles == (BoundaryRole.END,)
                        and start.evidence_group_id != end.evidence_group_id
                        and start.intrinsic_coordinate_basis and end.intrinsic_coordinate_basis):
                    aperture_width = template.direction * (end.coordinate_px - start.coordinate_px)
                    pitch = aperture_width + template.gap_prior_px.center
                    if width.contains(aperture_width) and pitch_authority.contains(pitch):
                        register_seed(_candidate_model._PhaseSeed(
                            start.coordinate_px, pitch, ((0, start.observation_id), (1, end.observation_id))))
        elif template.direction > 0:
            for first in direct:
                if BoundaryRole.START not in first.qualified_anchor_roles:
                    continue
                target = first.coordinate_px + nominal_span
                insertion = bisect_left(coordinates, target)
                for index in (insertion - 2, insertion - 1, insertion, insertion + 1):
                    if not 0 <= index < len(direct):
                        continue
                    last = direct[index]
                    if BoundaryRole.END not in last.qualified_anchor_roles:
                        continue
                    if abs(last.coordinate_px - target) > span_window:
                        continue
                    if template.count > 1:
                        derived_pitch = (
                            last.coordinate_px
                            - first.coordinate_px
                            - width0
                            - prefixes[-1]
                        ) / (template.count - 1)
                        if not pitch_authority.contains(derived_pitch):
                            continue
                    else:
                        derived_pitch = pitch0
                    register_seed(
                        _candidate_model._PhaseSeed(
                            first.coordinate_px,
                            derived_pitch,
                            (
                                (roles[0].role_index, first.observation_id),
                                (roles[-1].role_index, last.observation_id),
                            ),
                            relations,
                        )
                    )
        else:
            for first in reversed(direct):
                if BoundaryRole.START not in first.qualified_anchor_roles:
                    continue
                target = first.coordinate_px - nominal_span
                insertion = bisect_left(coordinates, target)
                for index in (insertion - 2, insertion - 1, insertion, insertion + 1):
                    if not 0 <= index < len(direct):
                        continue
                    last = direct[index]
                    if BoundaryRole.END not in last.qualified_anchor_roles:
                        continue
                    if abs(last.coordinate_px - target) > span_window:
                        continue
                    if template.count > 1:
                        derived_pitch = (
                            first.coordinate_px
                            - last.coordinate_px
                            - width0
                            - prefixes[-1]
                        ) / (template.count - 1)
                        if not pitch_authority.contains(derived_pitch):
                            continue
                    else:
                        derived_pitch = pitch0
                    register_seed(
                        _candidate_model._PhaseSeed(
                            first.coordinate_px,
                            derived_pitch,
                            (
                                (roles[0].role_index, first.observation_id),
                                (roles[-1].role_index, last.observation_id),
                            ),
                            relations,
                        )
                    )
        if terminal_role_evidence and not seed_registration_overflow:
            # Feed the newly supported direction into the calibrated terminal
            # fit with an independent same-side edge.
            distance = template.count - 1
            minimum_span = distance * pitch_authority.minimum + prefixes[-1]
            maximum_span = distance * pitch_authority.maximum + prefixes[-1]
            oriented = direct if template.direction > 0 else tuple(reversed(direct))
            pair_visits = 0
            for first_index, role in enumerate((BoundaryRole.START, BoundaryRole.END)):
                eligible = tuple(item for item in oriented if item.intrinsic_coordinate_basis
                    and role in item.qualified_anchor_roles and item.line_evidence is not None
                    and item.line_evidence.physical_line_region is not None)
                added_role_indices = tuple(i for i, item in enumerate(eligible)
                    if terminal_role_evidence.get(item.observation_id) == role)
                if not added_role_indices:
                    continue
                axis_positions = tuple(template.direction * item.coordinate_px for item in eligible)
                role_offset = 0.0 if role == BoundaryRole.START else width0
                for i, first in enumerate(eligible):
                    left = axis_positions[i]
                    minimum = bisect_left(axis_positions, left + minimum_span, i + 1)
                    maximum = bisect_right(axis_positions, left + maximum_span, minimum)
                    if terminal_role_evidence.get(first.observation_id) == role:
                        partner_indices = range(minimum, maximum)
                    else:
                        start = bisect_left(added_role_indices, minimum)
                        stop = bisect_left(added_role_indices, maximum, start)
                        partner_indices = added_role_indices[start:stop]
                    for j in partner_indices:
                        pair_visits += 1
                        if pair_visits > maximum_hypotheses:
                            seed_registration_overflow = True
                            return
                        last = eligible[j]
                        if (first.evidence_group_id == last.evidence_group_id
                                or not (first.source_spanning_direct_line or last.source_spanning_direct_line)):
                            continue
                        pitch = (axis_positions[j] - left - prefixes[-1]) / distance
                        register_seed(_candidate_model._PhaseSeed(
                            first.coordinate_px - template.direction * role_offset,
                            pitch,
                            ((first_index, first.observation_id), (2 * distance + first_index, last.observation_id)),
                            relations,
                        ))
                        if seed_registration_overflow:
                            return
        # Missing or dark outer frames are common.  A direct role-qualified edge
        # therefore seeds every compatible indexed role.  The pixel observation
        # remains the phase authority; the template contributes only the finite
        # ordinal alternatives.  Different ordinal mappings survive as discrete
        # placements and can never be averaged or selected by coarse support.
        for anchor in direct if ordinary_topology else ():
            for role in roles:
                if (
                    anchor.qualified_anchor_roles
                    and role.role not in anchor.qualified_anchor_roles
                ):
                    continue
                relative = role.slot_index * pitch0 + prefixes[role.slot_index]
                if role.role == BoundaryRole.END:
                    relative += width0
                register_seed(
                    _candidate_model._PhaseSeed(
                        anchor.coordinate_px - template.direction * relative,
                        pitch0,
                        ((role.role_index, anchor.observation_id),),
                        relations,
                    )
                )
        if phase_authority_px is not None and ordinary_topology:
            register_seed(
                _candidate_model._PhaseSeed(
                    phase_authority_px.center,
                    pitch0,
                    adjacency_relations=relations,
                )
            )
    generate_seeds(register_seed)
    holder_limits = _observations._holder_limits(holder_span_px)
    seed_domain_bounds = ()
    oriented_coordinates = {}
    seed_domain_peak_bytes = 0
    if not seed_registration_overflow and not relations and holder_limits is not None:
        oriented_coordinates = {fact.observation_id: template.direction * fact.coordinate_px
                                for fact in direct}
        seed_domain_bounds = _ordinary_seed_domain_bounds(template, pitch_authority, holder_limits,
            holder_slack, source_domain, max(map(abs, coordinates), default=0.0))
        seed_domain_peak_bytes = 1024 + 128 * len(direct) + 256 * len(roles)

    def admits_seed_domain(seed: _candidate_model._PhaseSeed) -> bool:
        nonlocal seed_registration_overflow, seed_domain_role_visit_bound, seed_domain_rejected_count
        if (not seed_domain_bounds or not seed.required_bindings or seed.adjacency_relations
                or not pitch_authority.contains(seed.pitch_px)):
            return True
        # At most one binding visit per role. Each visit handles the holder
        # and true sampled source together, using the same immutable coordinate.
        visits = len(seed.required_bindings)
        if seed_domain_role_visit_bound + visits > maximum_hypotheses * len(roles):
            seed_registration_overflow = True
            return False
        seed_domain_role_visit_bound += visits
        holder_admitted = True
        source_admitted = len(seed_domain_bounds) == 2
        for role_index, observation_id in seed.required_bindings:
            coordinate = oriented_coordinates.get(observation_id)
            if coordinate is None or role_index >= len(roles):
                continue
            if holder_admitted:
                low, high = seed_domain_bounds[0][role_index]
                holder_admitted = low <= coordinate <= high
            if source_admitted:
                low, high = seed_domain_bounds[1][role_index]
                source_admitted = low <= coordinate <= high
            if not (holder_admitted or source_admitted):
                seed_domain_rejected_count += 1
                return False
        return True

    # Complete the original geometry buckets before using required bindings.
    # Earlier filtering could change a bucket's joint bindings or hide a conflict.
    retained_seeds = {seed: None for seed in seed_values.values()
                      if seed is not None and admits_seed_domain(seed)}

    def retain_conflicting_seed(seed: _candidate_model._PhaseSeed) -> None:
        nonlocal seed_registration_overflow
        seed = prepare_seed(seed)
        if seed is None:
            return
        key = seed.geometry_key
        if key not in seed_values or seed_values[key] is not None:
            return
        if seed in retained_seeds or not admits_seed_domain(seed):
            return
        if len(retained_seeds) >= maximum_hypotheses:
            seed_registration_overflow = True
            return
        retained_seeds[seed] = None

    # Replay the same deterministic generators only when a geometric bucket
    # contains incompatible coordinate identities. Compatible buckets retain
    # their original union. No Cartesian product or new pixel query is needed.
    if not seed_registration_overflow and any(
        seed is None for seed in seed_values.values()
    ):
        generate_seeds(retain_conflicting_seed)

    prior_seed = prior_gap = None
    if (
        not seed_registration_overflow
        and phase_anchor_authority_ceiling
        and len(phase_anchor_authority_ceiling) > 1
        and relations
        and all(isinstance(item, SeparatorRelation) for item in relations)
    ):
        from .template_lattice_authority import measured_anchor_gap

        if any(item.is_measured for item in relations) and not all(item.is_measured for item in relations):
            prior_gap = measured_anchor_gap(template, phase_anchor_authority_ceiling,
                {item.observation_id: item for item in direct}, pitch_authority)
        role_index, observation_id = phase_anchor_authority_ceiling[0]
        first = next((item for item in direct if item.observation_id == observation_id), None)
        if first is not None and (prior_gap is not None or all(item.is_measured for item in relations)):
            role = roles[role_index]
            advance = role.slot_index * pitch0 + prefixes[role.slot_index]
            if role.role == BoundaryRole.END:
                advance += width0
            # Retain the prior binding map as one independent refit recipe.
            # Merging it into a numerical seed can erase that seed's own map.
            prior_seed = _candidate_model._PhaseSeed(
                first.coordinate_px - template.direction * advance,
                pitch0, phase_anchor_authority_ceiling, relations,
            )
            retained_seeds[prior_seed] = None

    span_seeds: dict[_candidate_model._PhaseSeed, tuple[ObservationId | None, ...]] = {}
    span_peak_bytes = 0
    if (
        not seed_registration_overflow
        and separator_phase_support_ids
        and calibrated_nominal_grid_prior is not None
        and calibrated_nominal_grid_prior.state == EvidenceState.SUPPORTED
    ):
        assert phase_authority_px is not None
        for seed in _observations._separator_terminal_phase_seeds(
            phase_separator_bands, separator_phase_support_ids, direct, template,
            phase_authority_px, pitch_authority,
        ):
            bound_roles = dict(seed.required_bindings)
            span_seeds[seed] = tuple(bound_roles.get(role.role_index) for role in roles)
        if outer_material_boundaries:
            span_seeds.update(_observations._separator_span_phase_seeds(
                phase_separator_bands, separator_phase_support_ids,
                outer_material_boundaries, direct, template, phase_authority_px, pitch_authority,
            ))
        span_peak_bytes = 1024 + 128 * len(direct) + 640 * len(span_seeds)
        if span_seeds:
            span_peak_bytes += len(retained_seeds) * (128 + 16 * len(roles))
            for seed in tuple(span_seeds):
                if seed not in retained_seeds and not admits_seed_domain(seed):
                    del span_seeds[seed]
    if len(retained_seeds) > maximum_hypotheses or (
        span_seeds and len(retained_seeds) + len(span_seeds.keys() - retained_seeds.keys()) > maximum_hypotheses
    ):
        seed_registration_overflow = True
    seeds = tuple(retained_seeds)
    seed_peak_bytes = ((len(seed_values) + len(seeds) + len(span_seeds)) * len(roles) * 32
                       + 16 * len(seed_values) + 64
                       + (512 + 128 * (len(direct) + len(terminal_role_evidence))
                          if terminal_role_evidence else 0)
                       + span_peak_bytes + seed_domain_peak_bytes)
    seed_values.clear()
    retained_seeds.clear()
    terminal_role_evidence.clear()
    oriented_coordinates.clear()
    seed_domain_bounds = ()
    if seed_registration_overflow:
        rejected_seed_count = maximum_hypotheses + 1
        receipt = TemplateSearchReceipt(
            observation_count=len(facts),
            role_count=len(roles),
            phase_lookup_count=rejected_seed_count,
            role_binding_count=0,
            adjacency_relation_evaluation_count=len(relations),
            local_refinement_lookup_count=0,
            local_refinement_binding_count=0,
            phase_hypothesis_count=rejected_seed_count,
            phase_offset_lookup_count=rejected_seed_count,
            direct_observation_count=len(direct),
            inferred_role_count=0,
            peak_temporary_bytes=seed_peak_bytes + fact_metadata_bytes,
        )
        return finish(PhaseFitResult(
            template,
            None,
            None,
            PhaseFitStatus.BOUND_EXCEEDED,
            "phase hypothesis bound exceeded",
            receipt,
            direct_ids,
            PhaseFailureKind.HYPOTHESIS_BOUND_EXCEEDED,
        ))
    # The admission scan is at most R coordinates per fitted seed.
    matching_index = _fitting._PhaseMatchingIndex(direct, roles, separator_pairs)
    linear_preparation = _fitting._PhaseLinearFitPreparation(
        matching_index, additional_temporary_bytes=fact_metadata_bytes)

    def fit_seeds(
        seed_batch: tuple[_candidate_model._PhaseSeed, ...],
        spans: dict[_candidate_model._PhaseSeed, tuple[ObservationId | None, ...]] | None = None,
    ) -> tuple[_candidate_model._BoundFit, ...]:
        return tuple(
            value
            for seed, value in (
                (seed, _fitting._fit_seed(
                    seed,
                    direct,
                    separator_pairs,
                    roles,
                    template,
                    seed.adjacency_relations,
                    pitch_authority,
                    phase_authority_px,
                    fit_residual_limit_px,
                    effective_phase_anchor_authority_ceiling,
                    measured_gap=prior_gap if seed == prior_seed else None,
                    matching_index=matching_index,
                    linear_fit_preparation=linear_preparation,
                ))
                for seed in sorted(
                    seed_batch,
                    key=lambda item: (
                        item.phase_px,
                        item.pitch_px,
                        tuple(map(repr, item.adjacency_relations)),
                        tuple(
                            (role_index, str(observation_id))
                            for role_index, observation_id in item.required_bindings
                        ),
                    ),
                )
            )
            if value is not None
            and (spans is None or all(
                identity is None or binding is None or binding.observation_id == identity
                for binding, identity in zip(value.fit.role_bindings, spans[seed], strict=True)
            ))
            and _candidate_respects_holder_or_terminal_source(
                value.fit,
                holder_span_px=holder_span_px,
                holder_slack_px=holder_slack,
                source_domain=source_domain,
            )
            and (
                phase_authority_px is None
                or not (
                    value.fit.phase_lattice_fit.absolute_phase_interval_px.maximum
                    < phase_authority_px.minimum
                    or phase_authority_px.maximum
                    < value.fit.phase_lattice_fit.absolute_phase_interval_px.minimum
                )
            )
        )
    try:
        local_candidates = fit_seeds(seeds)
        if span_seeds:
            # Only fill missing mappings. Each added seed must keep the observed
            # identities of its own span, including any optional bindings.
            complete_spans = {
                tuple(binding.observation_id if binding is not None else None
                      for binding in candidate.fit.role_bindings)
                for candidate in local_candidates if candidate.residual_compatible
            }
            fitted_seeds = set(seeds)
            additional_seeds = tuple(
                seed for seed, span in span_seeds.items()
                if seed not in fitted_seeds and (None in span or span not in complete_spans)
            )
            local_candidates += fit_seeds(additional_seeds, span_seeds)
            seeds += additional_seeds
            span_seeds.clear()
    finally:
        linear_preparation.clear()
    lattice_fit_work = (linear_preparation.lookup_count, linear_preparation.evaluation_count,
        linear_preparation.reuse_count, linear_preparation.peak_entry_count,
        linear_preparation.peak_temporary_bytes)
    del matching_index, linear_preparation
    # A binding tuple does not identify its joint state, protection intervals
    # or later local-role lookup. Only identical complete fits are duplicates.
    candidates = tuple(dict.fromkeys(local_candidates))
    measurement_sets = tuple(sequence_measurement_sets)
    candidate_authorities = (
        assess_direct_role_binding_authorities(
            tuple(item.fit for item in candidates),
            registered_observations,
            tuple(separator_bands),
            measurement_sets,
            outer_material_boundaries=tuple(
                outer_material_boundaries
            ),
        )
        if candidates and measurement_sets
        else ()
    )
    from .template_residual import derive_candidate_separator_relations

    relation_bands = tuple(separator_bands) if separator_center_source_ids else phase_separator_bands
    overlap_validation_peak_bytes = 0
    pending_overlaps = {}

    def reject_conflicts(index, record, conflicts):
        candidate, projected, projection = record
        if projection_snapshot_capture is not None:
            projection_snapshot_capture.capture(index, candidate.fit, projected.fit, projection)
        return candidate, None, replace(
            projection,
            outcome=(PhaseCandidateProjectionOutcome.ADJACENCY_MATERIAL_CONFLICT
                     if any(isinstance(pair, SeparatorBandObservation) for _, pair in conflicts)
                     else PhaseCandidateProjectionOutcome.CALIBRATED_NOMINAL_GRID_CONFLICT),
            basis=None,
            reason=("phase mapping conflicts with unique registered adjacency partners: "
                    + ", ".join(f"adjacency {ordinal}={pair.observation_id}" for ordinal, pair in conflicts)),
        )

    def project_record(
        index: int,
        candidate: _candidate_model._BoundFit,
    ) -> tuple[
        _candidate_model._BoundFit,
        _candidate_model._BoundFit | None,
        PhaseCandidateAuthorityProjection,
    ]:
        nonlocal overlap_validation_peak_bytes
        ordinals = None if source_domain is None else source_domain.native_ordinal_roles
        candidate_relations = derive_candidate_separator_relations(
            candidate.fit,
            candidate_authorities[index],
            relation_bands,
            pitch_authority,
            separator_center_source_ids=separator_center_source_ids,
        )
        projected, projection = _projection.project_candidate_to_authorized_direct_roles(
            candidate,
            candidate_authorities[index],
            facts,
            separator_pairs,
            roles,
            template,
            candidate_relations,
            pitch_authority,
            phase_authority_px,
            fit_residual_limit_px,
            calibrated_nominal_grid_prior,
            effective_phase_anchor_authority_ceiling,
            separator_center_sources=separator_center_sources,
            optical_compartment_limits=() if ordinals is None else ordinals.optical_grid_limits,
        )
        if (
            projected is not None
            and (phase_separator_bands or overlap_pairs and projection.basis
                 == PhaseCandidateProjectionBasis.CALIBRATED_NOMINAL_GRID)
        ):
            # This query only challenges a single missing partner. The
            # selected placement still builds its complete continuity ledger.
            coverage = unbound_partner_coverage(projected.fit, measurement_sets)
            overlap_validation_peak_bytes = max(
                overlap_validation_peak_bytes,
                128 * (len(facts) + len(overlap_pairs) + len(phase_separator_bands) + len(coverage))
                + sum(
                    64 + 32 * (
                        len(trace.covering_query_ids)
                        + len(trace.covered_intervals_px)
                    )
                    for item in coverage
                    for trace in item.trace_coverage
                ),
            )
            conflicts = unbound_registered_adjacency_counterevidence(
                projected.fit,
                registered_observations,
                coverage,
                overlap_pairs if projection.basis == PhaseCandidateProjectionBasis.CALIBRATED_NOMINAL_GRID else (),
                separator_bands=tuple(phase_separator_bands),
                separator_support=separator_support.resolution,
                direct_role_authority=projection.input_direct_role_authority,
                source_domain=source_domain,
            )
            if conflicts:
                if (source_domain is not None and ordinals is None
                        and sequence_measurement_sets and scale_px_per_mm is not None
                        and all(isinstance(pair, OverlapEdgePairObservation) for _, pair in conflicts)):
                    pending_overlaps[index] = conflicts
                else:
                    return reject_conflicts(index, (candidate, projected, projection), conflicts)
        return candidate, projected, projection

    projection_records: tuple[
        tuple[_candidate_model._BoundFit, _candidate_model._BoundFit | None, PhaseCandidateAuthorityProjection],
        ...,
    ] = (
        tuple(
            project_record(index, candidate)
            for index, candidate in enumerate(candidates)
        )
        if candidate_authorities
        else ()
    )
    # Keep the original holder check. A single independently measured padded
    # terminal can enter competition after projection brings it inside range.
    def fits_canonical_domain(index, record):
        original, projected, projection = record
        if _candidate_respects_holder(
            original.fit, holder_span_px=holder_span_px,
            holder_slack_px=width0 * 0.04,
        ):
            return True
        if not (
            source_domain is not None and bool(source_domain.terminal_padding)
            and original.residual_compatible and projected is not None
            and projected.residual_compatible
            and _candidate_respects_holder(projected.fit, holder_span_px=holder_span_px,
                                           holder_slack_px=width0 * 0.04)
        ):
            return False
        proof = prove_projected_padded_terminal(
            original.fit, projected.fit, projection.input_direct_role_authority,
            source_domain, registered_observations, tuple(separator_bands),
        )
        if proof is None:
            return False
        padded_terminal_admissions[index] = proof
        return True

    canonical_indices = tuple(index for index, record in enumerate(projection_records)
                              if fits_canonical_domain(index, record))
    if observe_competing_contacts is not None:
        contact_for_edge = {contact.physical_edge_id: contact.observation_id for contact in contact_edges}
        contact_probe_relations = (
            relation
            for index in canonical_indices
            for candidate in projection_records[index][:2]
            if candidate is not None
            for relation in candidate.fit.adjacency_relations
        )
        competing_contacts, competing_overlap_edges = set(), set()
        for relation in contact_probe_relations:
            if isinstance(relation, ContactRelation):
                competing_contacts.add(relation.contact_observation_id)
            elif isinstance(relation, OverlapRelation):
                competing_overlap_edges.update(edge_id for edge_id in relation.supporting_observation_ids
                                               if edge_id in contact_for_edge)
        competing_contacts.update(contact_for_edge[edge_id] for edge_id in competing_overlap_edges)
        contact_edges = observe_competing_contacts(tuple(sorted(competing_contacts)),
                                                   tuple(sorted(competing_overlap_edges)))
    if pending_overlaps:
        # Provisional projections participate in contact measurement. Settle
        # unique unbound partners once, before any candidate is eliminated
        # or ranked. A newly measured partition must reach this scope too.
        measured = None if observe_native_ordinals is None else observe_native_ordinals(len(projection_records))
        observe_native_ordinals = None
        if measured is not None:
            source_domain = replace(source_domain, native_ordinal_roles=measured)
        revised = list(projection_records)
        rejected_padding = set()
        for index, conflicts in pending_overlaps.items():
            fit = revised[index][1].fit
            remaining = tuple((ordinal, pair) for ordinal, pair in conflicts
                              if not overlap_partner_excluded(source_domain, fit, ordinal, pair))
            if remaining:
                revised[index] = reject_conflicts(index, revised[index], remaining)
                if padded_terminal_admissions.pop(index, None) is not None:
                    rejected_padding.add(index)
        projection_records = tuple(revised)
        if rejected_padding:
            canonical_indices = tuple(i for i in canonical_indices if i not in rejected_padding)
        overlap_validation_peak_bytes += 8192 + 96 * len(projection_records) + sum(
            256 + 96 * len(conflicts) for conflicts in pending_overlaps.values())
    canonical_projection_records = tuple(projection_records[index] for index in canonical_indices)
    native_retention = select_native_phase_retention(
        canonical_projection_records, template=template,
    )
    clipped_source_domain = source_domain
    if source_domain is not None and source_domain.native_ordinal_roles is not None:
        clipped_source_domain = replace(source_domain, native_ordinal_roles=None)
    source_clipped_retention = select_source_clipped_phase_retention(
        projection_records, template=template, source_domain=clipped_source_domain,
    )
    if not source_clipped_retention.record_scan_count:
        source_clipped_retention = None

    physically_refuted_contacts = {item.observation_id for item in contact_edges
        if item.interior_refutation is not None}
    stock_refuted_contacts = {item.observation_id for item in contact_edges
        if item.separator_refutation is not None}
    if physically_refuted_contacts or stock_refuted_contacts:
        from .native_contact_photo_span import ContactPhotoSpanRefutation

        single_photo_overlaps = {item.physical_edge_id: item.interior_refutation.measured_photo_edges
            for item in contact_edges if isinstance(item.interior_refutation, ContactPhotoSpanRefutation)
            and len(item.interior_refutation.dense_crossing_regions) >= 2}

        def disproved_relation(relation):
            if isinstance(relation, ContactRelation):
                return relation.contact_observation_id in physically_refuted_contacts
            if not isinstance(relation, OverlapRelation):
                return False
            photo = single_photo_overlaps.get(relation.end_edge_observation_id)
            return photo is not None and photo == single_photo_overlaps.get(relation.next_start_edge_observation_id)

        def uses_refuted_contact(bound_candidate):
            return bound_candidate is not None and any(
                disproved_relation(relation) for relation in bound_candidate.fit.adjacency_relations)

        def shares_measured_separator(candidate):
            return any(isinstance(item, ContactRelation) and item.contact_observation_id in stock_refuted_contacts
                       for item in candidate.fit.adjacency_relations)

        canonical_projection_records = tuple(record for record in canonical_projection_records
            if not uses_refuted_contact(record[0]) and not uses_refuted_contact(record[1])
            and not shares_measured_separator(record[1] or record[0]))

    def respects_phase_anchor_authority_ceiling(
        candidate: _candidate_model._BoundFit,
    ) -> bool:
        return _candidate_respects_phase_anchor_ceiling(
            candidate.fit, effective_phase_anchor_authority_ceiling)

    interior_starts = frozenset() if source_domain is None else frozenset(source_domain.interior_start_boundaries)
    terminal_stock = () if source_domain is None else source_domain.terminal_stock_protections

    def crossed_front(candidate):
        return candidate is not None and (
            any(item.rejects_selected_outer(candidate.fit) or item.rejects_incompatible_inner(candidate.fit)
                for item in terminal_stock)
            or bool(interior_starts) and any(binding is not None and binding.observation_id in interior_starts
                and role.role == BoundaryRole.START for role, binding in zip(
                    candidate.fit.template.roles, candidate.fit.role_bindings, strict=True)))

    if interior_starts or terminal_stock:
        canonical_projection_records = tuple((original, projected, projection)
            for original, projected, projection in canonical_projection_records
            if not crossed_front(original if projected is None else projected))

    def select_canonical_phase(canonical_projection_records):
        eligible_records: tuple[
            tuple[_candidate_model._BoundFit, PhaseCandidateAuthorityProjection | None], ...
        ] = (
            tuple(
                (projected, projection)
                for _input, projected, projection in canonical_projection_records
                if projected is not None
                and respects_phase_anchor_authority_ceiling(projected)
            )
            if measurement_sets
            else tuple(
                (candidate, None)
                for candidate in candidates
                if _candidate_respects_holder(
                    candidate.fit, holder_span_px=holder_span_px,
                    holder_slack_px=width0 * 0.04,
                )
                and respects_phase_anchor_authority_ceiling(candidate)
                and not crossed_front(candidate)
            )
        )
        terminal_records = tuple(
            (input_candidate, projection)
            for input_candidate, projected, projection in canonical_projection_records
            if projected is None
        )
        phase_anchor_authority_exceeded = any(
            projected is not None
            and not respects_phase_anchor_authority_ceiling(projected)
            for _input, projected, _projection in canonical_projection_records
        )

        def record_rank(
            record: tuple[_candidate_model._BoundFit, PhaseCandidateAuthorityProjection | None],
        ) -> tuple[object, ...]:
            candidate, projection = record
            return (
                *_candidate_model._rank(candidate),
                (
                    3
                    if projection is None
                    or projection.basis
                    == PhaseCandidateProjectionBasis.DIRECT_BINDINGS
                    or projection.basis
                    in (PhaseCandidateProjectionBasis.DIRECT_SEPARATOR_GAP, PhaseCandidateProjectionBasis.NATIVE_WIDTH_PITCH)
                    else 2
                    if projection.basis
                    == PhaseCandidateProjectionBasis.DIRECT_RANK_THREE
                    else 1
                    if projection.basis
                    == PhaseCandidateProjectionBasis.CALIBRATED_NOMINAL_GRID
                    else 0
                ),
                0 if projection is None else -len(projection.projected_out_bindings),
                ()
                if projection is None
                else tuple(
                    (item.role_index, str(item.observation_id))
                    for item in projection.projected_out_bindings
                ),
            )

        # Equal projected geometry can still have different authority provenance.
        # Continuous merging and selection below own any further reduction.
        canonical_records = tuple(dict.fromkeys(eligible_records))
        compatible = tuple(
            record for record in canonical_records if record[0].residual_compatible
        )
        incompatible = tuple(
            record for record in canonical_records if not record[0].residual_compatible
        )

        ordered = tuple(sorted(compatible, key=record_rank, reverse=True))
        best_record = ordered[0] if ordered else None
        best = None if best_record is None else best_record[0]
        best_projection = None if best_record is None else best_record[1]
        runner_record: (
            tuple[_candidate_model._BoundFit, PhaseCandidateAuthorityProjection | None] | None
        ) = None
        if len(ordered) > 1:
            discrete: list[
                tuple[_candidate_model._BoundFit, PhaseCandidateAuthorityProjection | None]
            ] = []
            for candidate_record in ordered[1:]:
                assert best is not None
                candidate = candidate_record[0]
                if _state._same_continuous_placement(best.fit, candidate.fit):
                    best = _state._merge_continuous_placement(best, candidate)
                else:
                    discrete.append(candidate_record)
            runner_record = discrete[0] if discrete else None
        runner = None if runner_record is None else runner_record[0]
        runner_projection = None if runner_record is None else runner_record[1]
        receipt = TemplateSearchReceipt(
            observation_count=len(facts),
            role_count=len(roles),
            phase_lookup_count=len(seeds),
            role_binding_count=len(seeds) * len(roles),
            adjacency_relation_evaluation_count=len(relations),
            local_refinement_lookup_count=0,
            local_refinement_binding_count=(
                0
                if best is None
                else len(best.fit.local_refinement_observation_ids)
            ),
            phase_hypothesis_count=len(seeds),
            phase_offset_lookup_count=len(seeds),
            lattice_fit_lookup_count=lattice_fit_work[0],
            lattice_fit_evaluation_count=lattice_fit_work[1],
            lattice_fit_reuse_count=lattice_fit_work[2],
            lattice_fit_cache_peak_entry_count=lattice_fit_work[3],
            direct_observation_count=len(direct),
            inferred_role_count=(0 if best is None else len(best.fit.unbound_role_indices)),
            peak_temporary_bytes=max(
                seed_peak_bytes,
                seed_peak_bytes + len(local_candidates) * len(roles) * 96
                + lattice_fit_work[4],
                len(seeds) * len(roles) * 32 + len(ordered) * len(roles) * 96,
                overlap_validation_peak_bytes,
            ) + (len(roles) * 128 if terminal_records else 0)
            + 8 * len(canonical_projection_records) + fact_metadata_bytes,
            candidate_direct_role_authority_evaluation_count=len(
                candidate_authorities
            ),
            candidate_direct_role_authority_terminal_count=sum(
                projected is None
                for _input, projected, _projection in projection_records
            ),
            candidate_direct_role_authority_role_check_count=sum(
                len(item.facts) for item in candidate_authorities
            ),
            candidate_direct_role_projection_evaluation_count=len(
                projection_records
            ),
            candidate_direct_role_projection_success_count=sum(
                projection.outcome
                in {
                    PhaseCandidateProjectionOutcome.PROJECTED,
                    PhaseCandidateProjectionOutcome.DIRECT_SEPARATOR_REFIT,
                    PhaseCandidateProjectionOutcome.DIRECT_LATTICE_REFIT,
                }
                for _input, _projected, projection in projection_records
            ),
            candidate_direct_role_projection_binding_count=sum(
                len(projection.projected_out_bindings)
                for _input, _projected, projection in projection_records
                if projection.outcome == PhaseCandidateProjectionOutcome.PROJECTED
            ),
            candidate_nominal_grid_solve_count=sum(
                projection.outcome
                in {
                    PhaseCandidateProjectionOutcome.CALIBRATED_NOMINAL_GRID,
                    PhaseCandidateProjectionOutcome
                    .CALIBRATED_NOMINAL_GRID_CONFLICT,
                }
                for _input, _projected, projection in projection_records
            ),
            candidate_nominal_grid_solve_success_count=sum(
                projection.outcome
                == PhaseCandidateProjectionOutcome.CALIBRATED_NOMINAL_GRID
                for _input, _projected, projection in projection_records
            ),
        )
        receipt.validate_bounds()
        if best is None:
            if phase_anchor_authority_exceeded:
                return PhaseFitResult(
                    template,
                    None,
                    None,
                    PhaseFitStatus.UNRESOLVED,
                    "direct separator refit exceeded pre-refit phase-anchor authority",
                    receipt,
                    direct_ids,
                    PhaseFailureKind.FIXED_TEMPLATE_MISMATCH,
                    _native_phase_retention=native_retention,
                    _source_clipped_phase_retention=source_clipped_retention,
                )
            raw_compatible = tuple(
                sorted(
                    (
                        (input_candidate, projection)
                        for input_candidate, projected, projection in canonical_projection_records
                        if projected is None and input_candidate.residual_compatible
                    ),
                    key=record_rank,
                    reverse=True,
                )
            )
            if raw_compatible and measurement_sets:
                diagnostic_best, best_projection = raw_compatible[0]
                diagnostic_runner_record = next(
                    (
                        (item, projection)
                        for pool in (
                            raw_compatible[1:],
                            sorted(terminal_records, key=record_rank, reverse=True),
                        )
                        for item, projection in pool
                        if not _state._same_continuous_placement(
                            diagnostic_best.fit,
                            item.fit,
                        )
                    ),
                    None,
                )
                diagnostic_runner = (
                    None if diagnostic_runner_record is None
                    else diagnostic_runner_record[0]
                )
                runner_projection = (
                    None if diagnostic_runner_record is None
                    else diagnostic_runner_record[1]
                )
                return PhaseFitResult(
                    template=template,
                    best=diagnostic_best.fit,
                    runner_up=(
                        None if diagnostic_runner is None else diagnostic_runner.fit
                    ),
                    status=PhaseFitStatus.UNRESOLVED,
                    ambiguity_reason=best_projection.reason,
                    receipt=replace(
                        receipt,
                        inferred_role_count=len(
                            diagnostic_best.fit.unbound_role_indices
                        ),
                    ),
                    registered_direct_observation_ids=direct_ids,
                    failure_kind=_state._projection_failure_kind(
                        best_projection.outcome
                    ),
                    winner_basis=None,
                    best_phase_candidate_authority_projection=best_projection,
                    runner_phase_candidate_authority_projection=runner_projection,
                    _native_phase_retention=native_retention,
                    _source_clipped_phase_retention=source_clipped_retention,
                )
            # A bounded, anchored fit remains useful as a pre-Gate proposal even
            # when every complete interpretation carries direct residual
            # counterevidence.  Keep the strongest deterministic fit and one
            # discrete runner for diagnosis; the unresolved status and typed
            # mismatch continue to withhold candidate and auto authority.
            residual_counterevidence_records = tuple(
                sorted(
                    (*canonical_records, *terminal_records),
                    key=record_rank,
                    reverse=True,
                )
            )
            if residual_counterevidence_records:
                diagnostic_best, best_projection = (
                    residual_counterevidence_records[0]
                )
                diagnostic_runner_record = next(
                    (
                        record
                        for record in residual_counterevidence_records[1:]
                        if not _state._same_continuous_placement(
                            diagnostic_best.fit,
                            record[0].fit,
                        )
                    ),
                    None,
                )
                diagnostic_runner = (
                    None
                    if diagnostic_runner_record is None
                    else diagnostic_runner_record[0]
                )
                runner_projection = (
                    None
                    if diagnostic_runner_record is None
                    else diagnostic_runner_record[1]
                )
                calibrated = (
                    diagnostic_best.fit.calibrated_nominal_grid_fit_state
                    is not None
                )
                return PhaseFitResult(
                    template=template,
                    best=diagnostic_best.fit,
                    runner_up=(
                        None
                        if diagnostic_runner is None
                        else diagnostic_runner.fit
                    ),
                    status=PhaseFitStatus.UNRESOLVED,
                    ambiguity_reason=(
                        "all complete anchored phase fits exceed the direct "
                        "residual compatibility contract"
                    ),
                    receipt=replace(
                        receipt,
                        inferred_role_count=len(
                            diagnostic_best.fit.unbound_role_indices
                        ),
                    ),
                    registered_direct_observation_ids=direct_ids,
                    failure_kind=PhaseFailureKind.FIXED_TEMPLATE_MISMATCH,
                    winner_basis=None,
                    retained_proposal_basis=(
                        PhaseRetainedProposalBasis
                        .CALIBRATED_NOMINAL_GRID_WITH_RESIDUAL_COUNTEREVIDENCE
                        if calibrated
                        else PhaseRetainedProposalBasis
                        .DIRECT_LATTICE_WITH_RESIDUAL_COUNTEREVIDENCE
                    ),
                    best_phase_candidate_authority_projection=best_projection,
                    runner_phase_candidate_authority_projection=(
                        runner_projection
                    ),
                    _native_phase_retention=native_retention,
                    _source_clipped_phase_retention=source_clipped_retention,
                )
            return PhaseFitResult(
                template,
                None,
                None,
                PhaseFitStatus.UNRESOLVED,
                "no residual-compatible direct observation matched the fixed template",
                receipt,
                direct_ids,
                PhaseFailureKind.FIXED_TEMPLATE_MISMATCH,
                _native_phase_retention=native_retention,
                _source_clipped_phase_retention=source_clipped_retention,
            )
        contradictory_runner_record = max(
            (
                record
                for record in (*incompatible, *terminal_records)
                for item in (record[0],)
                if (
                    not item.residual_compatible
                    or (
                        record[1] is not None
                        and record[1].outcome
                        == PhaseCandidateProjectionOutcome.CALIBRATED_NOMINAL_GRID_CONFLICT
                        and record[1].input_direct_role_authority.state
                        == EvidenceState.SUPPORTED
                        and not record[1].projected_out_bindings
                    )
                )
                and item.fit.phase_support_count > best.fit.phase_support_count
                and (
                    not _state._same_continuous_placement(item.fit, best.fit)
                    or not _state._intervals_overlap(
                        FiniteInterval(
                            item.fit.pitch_fit.pitch_interval_px.minimum,
                            item.fit.pitch_fit.pitch_interval_px.maximum,
                        ),
                        FiniteInterval(
                            best.fit.pitch_fit.pitch_interval_px.minimum,
                            best.fit.pitch_fit.pitch_interval_px.maximum,
                        ),
                    )
                )
            ),
            key=record_rank,
            default=None,
        )
        contradictory_runner = (
            None
            if contradictory_runner_record is None
            else contradictory_runner_record[0]
        )
        if contradictory_runner is not None:
            runner = contradictory_runner
            runner_projection = contradictory_runner_record[1]
            winner_basis = None
        elif runner is None:
            rejected_runner = (
                max(
                    (
                        record
                        for record in terminal_records
                        for candidate in (record[0],)
                        if not _state._same_continuous_placement(best.fit, candidate.fit)
                    ),
                    key=record_rank,
                    default=None,
                )
                if measurement_sets
                else None
            )
            if rejected_runner is None:
                winner_basis = PhaseWinnerBasis.ONLY_PHYSICAL_FIT
            else:
                runner, runner_projection = rejected_runner
                winner_basis = PhaseWinnerBasis.UNIQUE_DIRECT_ROLE_AUTHORITY
        else:
            winner_basis = _clear_winner_basis(best, runner)
        if winner_basis is not None:
            competitor_index = _unseparated_completion_competitor(
                best, tuple(record[0] for record in ordered),
            )
            if competitor_index is not None:
                runner, runner_projection = ordered[competitor_index]
                winner_basis = None
        if winner_basis is not None:
            status = PhaseFitStatus.RESOLVED
            reason = None
            failure_kind = None
        else:
            status = PhaseFitStatus.AMBIGUOUS
            topology_ambiguous = (
                runner is not None
                and _state._topology_signature(best.fit)
                != _state._topology_signature(runner.fit)
                and bool(
                    _state._topology_signature(best.fit)
                    or _state._topology_signature(runner.fit)
                )
            )
            reason = (
                "multiple physically legal adjacency topologies remain"
                if topology_ambiguous
                else "higher-support direct evidence contradicts the selected fixed template"
                if contradictory_runner is not None
                else "runner-up is not clearly separated from the best template"
            )
            failure_kind = (
                PhaseFailureKind.ADJACENCY_TOPOLOGY_AMBIGUOUS
                if topology_ambiguous
                else PhaseFailureKind.DISCRETE_PHASE_AMBIGUOUS
            )
        terminal_diagnostic_record = max(
            terminal_records, key=record_rank, default=None,
        )
        return PhaseFitResult(
            template,
            best.fit,
            None if runner is None else runner.fit,
            status,
            reason,
            receipt,
            direct_ids,
            failure_kind,
            winner_basis,
            best_phase_candidate_authority_projection=best_projection,
            runner_phase_candidate_authority_projection=runner_projection,
            _native_phase_retention=native_retention,
            _source_clipped_phase_retention=source_clipped_retention,
            _terminal_diagnostic=(
                None
                if terminal_diagnostic_record is None
                else _TerminalPhaseDiagnostic(
                    terminal_diagnostic_record[0].fit,
                    terminal_diagnostic_record[1],
                )
            ),
        )


    def consistent_with_native_ordinals(records, evidence):
        # A partial stock read must never break a tie as a through wall.
        # Compare the measured domains against the complete member ledger.
        if (scale_px_per_mm is None or not records or not sequence_measurement_sets
                or evidence.partial_stock_ordinal is not None):
            return records
        scale = _candidate_model._positive(scale_px_per_mm)
        transition_guard = PHOTO_BOUNDARY_MEASUREMENT_SPEC.local_window_px(scale.maximum) // 2
        traces = sequence_measurement_sets[0].query.trace_positions_px
        work_per_record = ordinal_role_check_work(len(roles), len(traces))
        by_id = {edge.observation_id: edge for edge in observations}
        survivors = []
        for original, projected, projection in records:
            variants = (original.fit,) if projected is None else (original.fit, projected.fit)
            conflicts, _ = evidence.role_conflicts(
                variants, by_id, transition_guard_px=transition_guard, work_limit=work_per_record)
            if not conflicts:
                survivors.append((original, projected, projection))
        return tuple(survivors)

    def scan_records():
        from .template_scan_sequence import scan_end_members

        keys = scan_end_members(phase_members(), source_domain, {e.observation_id: e for e in observations},
                                projected=True, constrained=bool(relations))
        return tuple(projection_records[index] for index in keys)

    known_ordinals = None if source_domain is None else source_domain.native_ordinal_roles
    if known_ordinals is not None and known_ordinals.scan_end_faces is not None:
        canonical_projection_records = scan_records()
    elif known_ordinals is not None:
        canonical_projection_records = consistent_with_native_ordinals(canonical_projection_records, known_ordinals)
    result = select_canonical_phase(canonical_projection_records)
    if (result.status == PhaseFitStatus.AMBIGUOUS and source_domain is not None
            and known_ordinals is None and observe_native_ordinals is not None and sequence_measurement_sets):
        measured = observe_native_ordinals(len(projection_records))
        if measured is not None:
            source_domain = replace(source_domain, native_ordinal_roles=measured)
            if measured.scan_end_faces is not None:
                # Reopen only a uniquely proven sequence. Applying the walls
                # to the holder subset alone can leave a false scanner edge.
                survivors = scan_records()
                if not survivors:
                    return finish(result)
            else:
                survivors = consistent_with_native_ordinals(canonical_projection_records, measured)
            if measured.scan_end_faces is not None or len(survivors) != len(canonical_projection_records):
                measured_result = select_canonical_phase(survivors)
                result = replace(measured_result, receipt=replace(measured_result.receipt,
                    peak_temporary_bytes=max(result.receipt.peak_temporary_bytes,
                                             measured_result.receipt.peak_temporary_bytes)))
    return finish(result)


def _clear_winner_basis(
    best: _candidate_model._BoundFit,
    runner: _candidate_model._BoundFit,
) -> PhaseWinnerBasis | None:
    left = best.fit
    right = runner.fit
    if best.residual_compatible and not runner.residual_compatible:
        return PhaseWinnerBasis.RESIDUAL_COMPATIBILITY
    if _state._topology_signature(left) != _state._topology_signature(right):
        return None
    if left.phase_support_count >= right.phase_support_count + 1:
        return PhaseWinnerBasis.INDEPENDENT_SUPPORT
    if (
        left.phase_support_count == right.phase_support_count
        and left.phase_support_coverage >= right.phase_support_coverage + 0.35
    ):
        return PhaseWinnerBasis.INDEPENDENT_COVERAGE
    if (
        left.phase_support_count == right.phase_support_count
        and left.phase_support_coverage >= right.phase_support_coverage - 0.1
        and right.residual_sum_px
        >= left.residual_sum_px
        + max(2.0, left.pitch_fit.canonical_frame_width_px * 0.05)
    ):
        return PhaseWinnerBasis.RESIDUAL_SEPARATION
    return None
