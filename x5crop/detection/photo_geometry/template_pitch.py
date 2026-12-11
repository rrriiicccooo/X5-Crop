"""Independent material pitch and placement-scoped role-advance refinement."""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Sequence

from ...domain import EvidenceState, FiniteInterval, ObservationId
from .interval_math import (
    intersect as _intersect,
    subtract as _subtract_interval,
)
from .model import BoundaryRole, SPATIAL_SUPPORT_REGION_COUNT
from .observation_types import BoundaryEdgeObservation, SeparatorBandObservation
from .template_model import (
    SequenceBindingUse,
    TemplateSpec,
    template_role_refinement_radius_px,
)
from .template_phase_model import PhaseFitResult, PhaseFitStatus


@dataclass(frozen=True)
class TemplatePitchCalibration:
    """One bounded source-pitch result and typed separator phase evidence."""

    template: TemplateSpec
    phase_authority_px: FiniteInterval | None
    phase_hypothesis_px: FiniteInterval | None
    direct_separator_ids: tuple[ObservationId, ...]
    pitch_observation_ids: tuple[ObservationId, ...]
    lattice_hypothesis_count: int
    bound_exceeded: bool
    pitch_hypothesis_withheld: bool = False
    separator_center_source_ids: tuple[ObservationId, ...] = ()

    def __post_init__(self) -> None:
        if not isinstance(self.template, TemplateSpec):
            raise TypeError("pitch calibration requires a template")
        if self.lattice_hypothesis_count < 0:
            raise ValueError("lattice hypothesis count cannot be negative")
        if (len(set(self.direct_separator_ids)) != len(self.direct_separator_ids)
                or len(self.direct_separator_ids) >= self.template.count):
            raise ValueError("separator calibration identities must fit distinct inter-frame ordinals")
        if (
            len(set(self.pitch_observation_ids))
            != len(self.pitch_observation_ids)
            or len(self.pitch_observation_ids) >= self.template.count
            or any(
                not isinstance(identity, ObservationId)
                for identity in self.pitch_observation_ids
            )
        ):
            raise ValueError("pitch calibration identities must be unique and typed")
        for value, name in (
            (self.phase_authority_px, "phase authority"),
            (self.phase_hypothesis_px, "phase hypothesis"),
        ):
            if value is not None and not isinstance(value, FiniteInterval):
                raise TypeError(f"separator {name} must be a finite interval")
        if (
            self.phase_authority_px is not None
            and self.phase_hypothesis_px is not None
        ):
            raise ValueError("separator phase evidence must have one authority level")
        if self.phase_authority_px is not None and len(
            self.direct_separator_ids
        ) < 3:
            raise ValueError("separator phase authority needs three direct bands")
        if self.phase_hypothesis_px is not None and len(
            self.direct_separator_ids
        ) != 2:
            raise ValueError("separator phase hypothesis needs two direct bands")
        if (self.phase_authority_px is None and self.phase_hypothesis_px is None) != (
            not self.direct_separator_ids
        ):
            raise ValueError("separator phase identities require typed phase evidence")
        if self.bound_exceeded and (
            self.phase_authority_px is not None
            or self.phase_hypothesis_px is not None
            or self.direct_separator_ids
        ):
            raise ValueError("bounded-out pitch calibration cannot carry authority")
        if not isinstance(self.pitch_hypothesis_withheld, bool) or (
            self.pitch_hypothesis_withheld
            and (
                self.phase_hypothesis_px is None
                or self.phase_authority_px is not None
                or self.pitch_observation_ids
                or self.bound_exceeded
            )
        ):
            raise ValueError("withheld pitch hypothesis cannot carry authority")
        if self.separator_center_source_ids and (
            not isinstance(self.separator_center_source_ids, tuple)
            or not 3 <= len(self.separator_center_source_ids) < self.template.count
            or len(set(self.separator_center_source_ids)) != len(self.separator_center_source_ids)
            or any(not isinstance(identity, ObservationId) for identity in self.separator_center_source_ids)
            or self.phase_authority_px is not None or self.phase_hypothesis_px is not None
            or self.pitch_observation_ids or self.bound_exceeded
        ):
            raise ValueError("registered separator centers cannot also prescribe independent phase or pitch")


@dataclass(frozen=True)
class SeparatorPitchInput:
    """Original material bands with the complete ledger of referenced edges."""

    separator_bands: tuple[SeparatorBandObservation, ...]
    endpoint_observations: tuple[BoundaryEdgeObservation, ...]

    def __post_init__(self) -> None:
        band_ids = {band.observation_id for band in self.separator_bands}
        observations = {edge.observation_id for edge in self.endpoint_observations}
        referenced = {
            identity for band in self.separator_bands
            for identity in (band.left_edge_observation_id, band.right_edge_observation_id)
        }
        if (
            len(band_ids) != len(self.separator_bands)
            or len(observations) != len(self.endpoint_observations)
            or observations != referenced
        ):
            raise ValueError("separator pitch input lost its original band endpoints")


def separator_pitch_input(
    observations: Sequence[BoundaryEdgeObservation],
    separator_bands: tuple[SeparatorBandObservation, ...],
) -> SeparatorPitchInput:
    endpoint_ids = {
        identity for band in separator_bands
        for identity in (band.left_edge_observation_id, band.right_edge_observation_id)
    }
    return SeparatorPitchInput(
        separator_bands,
        tuple(edge for edge in observations if edge.observation_id in endpoint_ids),
    )


def reported_separator_pitch_input(
    template: TemplateSpec,
    observations: Sequence[BoundaryEdgeObservation],
    separator_bands: tuple[SeparatorBandObservation, ...],
) -> SeparatorPitchInput | None:
    if template.count == 3 or (
        template.count > 3 and any(band.native_gap_bound is not None for band in separator_bands)
    ):
        return separator_pitch_input(observations, separator_bands)
    return None


@dataclass(frozen=True)
class _SeparatorLatticeFit:
    pitch_px: FiniteInterval
    phase_px: FiniteInterval
    direct_separator_ids: tuple[ObservationId, ...]


def close_separator_phase_hypothesis(
    calibration: TemplatePitchCalibration,
    phase: PhaseFitResult,
) -> FiniteInterval | None:
    """Promote a two-band phase hypothesis only after independent closure.

    The two separator locations may own pitch, but their projected absolute
    phase is not self-authorizing.  It becomes authority only when a complete
    authority-projected fit inside that interval retains another independent,
    supported direct phase anchor. Raw matching success alone is not authority.
    Three or more lattice locations already form their own closed authority.
    """

    if not isinstance(calibration, TemplatePitchCalibration):
        raise TypeError("separator phase closure requires pitch calibration")
    if not isinstance(phase, PhaseFitResult):
        raise TypeError("separator phase closure requires a phase fit")
    if calibration.pitch_hypothesis_withheld:
        return None
    if calibration.phase_authority_px is not None:
        return calibration.phase_authority_px
    hypothesis = calibration.phase_hypothesis_px
    fit = phase.best
    projection = phase.best_phase_candidate_authority_projection
    if (
        hypothesis is None
        or phase.status != PhaseFitStatus.RESOLVED
        or fit is None
        or _intersect(
            hypothesis,
            fit.phase_lattice_fit.absolute_phase_interval_px,
        )
        is None
        or projection is None
        or not projection.eligible
        or not any(
            fact.state == EvidenceState.SUPPORTED
            and fit.role_bindings[fact.role_index] is not None
            and fit.role_bindings[fact.role_index].observation_id
            == fact.observation_id
            and fit.role_bindings[fact.role_index].use
            == SequenceBindingUse.PHASE_ANCHOR
            and not set(calibration.direct_separator_ids).intersection(
                fit.role_bindings[fact.role_index].correlated_binding_group_ids
                or (fit.role_bindings[fact.role_index].binding_support_id,))
            for fact in projection.input_direct_role_authority.facts
        )
    ):
        return None
    return hypothesis


def resolve_separator_pitch_hypothesis(
    calibration: TemplatePitchCalibration,
    proposed_phase: PhaseFitResult,
    *,
    original_template: TemplateSpec,
) -> TemplatePitchCalibration:
    """Commit a short-strip material pitch only after independent closure."""

    if (
        proposed_phase.template != calibration.template
        or original_template.template_id != calibration.template.template_id
        or original_template.count != calibration.template.count
        or original_template.direction != calibration.template.direction
        or original_template.frame_width_px != calibration.template.frame_width_px
    ):
        raise ValueError("separator pitch closure crosses template identity")
    if (
        calibration.phase_hypothesis_px is None
        or proposed_phase.status == PhaseFitStatus.BOUND_EXCEEDED
        or close_separator_phase_hypothesis(calibration, proposed_phase) is not None
    ):
        return calibration
    return replace(
        calibration,
        template=original_template,
        pitch_observation_ids=(),
        pitch_hypothesis_withheld=True,
    )


def _advance_interval(
    left: FiniteInterval,
    right: FiniteInterval,
    direction: int,
) -> FiniteInterval:
    if direction > 0:
        return FiniteInterval(
            right.minimum - left.maximum,
            right.maximum - left.minimum,
        )
    return FiniteInterval(
        left.minimum - right.maximum,
        left.maximum - right.minimum,
    )


def _separator_center_interval(
    band: SeparatorBandObservation,
    by_id: dict[ObservationId, BoundaryEdgeObservation],
) -> FiniteInterval:
    left = by_id.get(band.left_edge_observation_id)
    right = by_id.get(band.right_edge_observation_id)
    if left is None or right is None:
        raise ValueError("separator band references an unregistered edge")
    left_full = left.effective_full_position_interval_px
    right_full = right.effective_full_position_interval_px
    return FiniteInterval(
        (left_full.minimum + right_full.minimum) / 2.0,
        (left_full.maximum + right_full.maximum) / 2.0,
    )


def registered_separator_center_sources(
    observations: Sequence[BoundaryEdgeObservation],
    bands: Sequence[SeparatorBandObservation],
    source_ids: tuple[ObservationId, ...],
    direction: int,
) -> dict[tuple[ObservationId, ObservationId], tuple[ObservationId, FiniteInterval]]:
    if not source_ids:
        return {}
    by_id = {edge.observation_id: edge for edge in observations}
    selected = tuple(band for band in bands if band.observation_id in source_ids)
    if (len(selected) != len(source_ids)
            or any(band.material_support_region_count != SPATIAL_SUPPORT_REGION_COUNT for band in selected)
            or not any(band.native_gap_bound is not None for band in selected)):
        raise ValueError("separator center sources lost their complete material observations")
    centers = {}
    for band in selected:
        pair = (band.left_edge_observation_id, band.right_edge_observation_id)
        forward_pair = pair if direction > 0 else pair[::-1]
        centers[forward_pair] = (band.observation_id, _separator_center_interval(band, by_id))
    if len(centers) != len(selected):
        raise ValueError("separator center sources share one registered pair")
    return centers


def _axis_interval(interval: FiniteInterval, direction: int) -> FiniteInterval:
    if direction > 0:
        return interval
    return FiniteInterval(-interval.maximum, -interval.minimum)


def _scaled_interval(interval: FiniteInterval, factor: float) -> FiniteInterval:
    if factor < 0.0:
        raise ValueError("interval scale must be non-negative")
    return FiniteInterval(interval.minimum * factor, interval.maximum * factor)


def _independent_separator_centers(
    bands: Sequence[SeparatorBandObservation],
    by_id: dict[ObservationId, BoundaryEdgeObservation],
    *,
    maximum_normal_gap_px: float,
) -> tuple[tuple[ObservationId, FiniteInterval], ...]:
    """Collapse measurements of one material structure to one support fact.

    Bands sharing an edge or its raw source class cannot supply independent
    lattice locations. Retain one location only when all complete centers
    intersect; this does not merge the physical material observations.
    """

    eligible = tuple(
        band
        for band in bands
        if (
            band.gap_interval_px.minimum <= maximum_normal_gap_px
        )
    )
    supports = tuple(frozenset(identity for edge_id in (
        band.left_edge_observation_id,band.right_edge_observation_id)
        for identity in (edge_id,by_id[edge_id].raw_evidence_group_id)
        if identity is not None) for band in eligible)
    remaining = set(range(len(eligible)))
    result: list[tuple[ObservationId, FiniteInterval]] = []
    while remaining:
        component = {remaining.pop()}
        edge_ids = set().union(*(supports[index] for index in component))
        changed = True
        while changed:
            changed = False
            for index in tuple(remaining):
                band = eligible[index]
                if not edge_ids.intersection(supports[index]):
                    continue
                remaining.remove(index)
                component.add(index)
                edge_ids.update(supports[index])
                changed = True
        ordered = tuple(index for index in sorted(component)
                        if eligible[index].material_support_region_count >= SPATIAL_SUPPORT_REGION_COUNT)
        if not ordered:
            continue
        center = _separator_center_interval(eligible[ordered[0]], by_id)
        for index in ordered[1:]:
            common = _intersect(
                center,
                _separator_center_interval(eligible[index], by_id),
            )
            if common is None:
                center = None
                break
            center = common
        if center is not None:
            result.append(
                (
                    min(
                        (eligible[index].observation_id for index in ordered),
                        key=str,
                    ),
                    center,
                )
            )
    return tuple(
        sorted(
            result,
            key=lambda item: (item[1].center, str(item[0])),
        )
    )


def _separator_lattice_pitch_interval(
    search_template: TemplateSpec,
    target_template: TemplateSpec,
    bands: Sequence[SeparatorBandObservation],
    by_id: dict[ObservationId, BoundaryEdgeObservation],
    holder_span_px: FiniteInterval | None,
    maximum_hypotheses: int,
) -> tuple[_SeparatorLatticeFit | None, int, bool]:
    """Measure one unlabelled separator lattice before final role binding.

    This is the release behavior expressed with V5 authority: direct material
    bands establish a bounded periodic lattice, the template supplies only the
    finite ordinal distances, and holder containment rejects impossible slot
    mappings.  Competing physical lattices remain unresolved; contrast,
    identity and the provisional placement cannot break the tie.
    """

    if target_template.count < 3 or len(bands) < 2:
        return None, 0, False
    search_pitch = (
        search_template.pitch_px.minimum + search_template.pitch_px.maximum
    ) / 2.0
    centers = _independent_separator_centers(
        bands,
        by_id,
        maximum_normal_gap_px=(
            search_template.gap_prior_px.maximum
            + template_role_refinement_radius_px(search_pitch)
        ),
    )
    if len(centers) < 2:
        return None, 0, False
    maximum_work = (
        len(centers)
        * max(0, len(centers) - 1)
        // 2
        * max(0, target_template.count - 1)
        * max(0, target_template.count - 2)
        // 2
    )
    if maximum_work > maximum_hypotheses:
        return None, maximum_work, True
    direction = target_template.direction
    holder_axis = (
        None if holder_span_px is None else _axis_interval(holder_span_px, direction)
    )
    width = FiniteInterval(
        target_template.frame_width_px.minimum,
        target_template.frame_width_px.maximum,
    )
    tolerance = width.maximum * 0.04
    pitch_search_radius = template_role_refinement_radius_px(
        search_pitch
    )
    hypotheses: list[
        tuple[FiniteInterval, FiniteInterval, tuple[tuple[int, ObservationId], ...]]
    ] = []
    for left_index, (left_id, left_center_px) in enumerate(centers[:-1]):
        source_left_center = _axis_interval(left_center_px, direction)
        for right_id, right_center_px in centers[left_index + 1 :]:
            source_right_center = _axis_interval(right_center_px, direction)
            left_center, right_center = source_left_center, source_right_center
            first_id, last_id = left_id, right_id
            if direction < 0:
                left_center, right_center = right_center, left_center
                first_id, last_id = last_id, first_id
            advance = _advance_interval(left_center, right_center, 1)
            for ordinal_advance in range(1, target_template.count - 1):
                measured = FiniteInterval(
                    advance.minimum / ordinal_advance,
                    advance.maximum / ordinal_advance,
                )
                if (
                    measured.minimum <= 0.0
                    or measured.maximum
                    < search_template.pitch_px.minimum - pitch_search_radius
                    or measured.minimum
                    > search_template.pitch_px.maximum + pitch_search_radius
                ):
                    continue
                pitch = measured
                for left_ordinal in range(
                    target_template.count - 1 - ordinal_advance
                ):
                    role_offset = _scaled_interval(
                        pitch,
                        left_ordinal + 0.5,
                    )
                    role_offset = FiniteInterval(
                        role_offset.minimum + width.minimum * 0.5,
                        role_offset.maximum + width.maximum * 0.5,
                    )
                    phase = _subtract_interval(left_center, role_offset)
                    if holder_axis is not None:
                        minimum_span = (
                            (target_template.count - 1) * pitch.minimum
                            + width.minimum
                        )
                        allowed_minimum = holder_axis.minimum - tolerance
                        allowed_maximum = (
                            holder_axis.maximum + tolerance - minimum_span
                        )
                        if allowed_maximum < allowed_minimum:
                            continue
                        allowed = FiniteInterval(
                            allowed_minimum,
                            allowed_maximum,
                        )
                        phase = _intersect(phase, allowed)
                        if phase is None:
                            continue
                    hypotheses.append(
                        (
                            pitch,
                            phase,
                            ((left_ordinal, first_id), (left_ordinal + ordinal_advance, last_id)),
                        )
                    )
    if not hypotheses:
        return None, 0, False
    groups: list[
        tuple[FiniteInterval, FiniteInterval, set[tuple[int, ObservationId]]]
    ] = []
    for pitch, phase, assignments in hypotheses:
        compatible = tuple(
            index
            for index, (group_pitch, group_phase, _ids) in enumerate(groups)
            if _intersect(pitch, group_pitch) is not None
            and _intersect(phase, group_phase) is not None
        )
        if len(compatible) > 1:
            return None, len(hypotheses), False
        if not compatible:
            groups.append((pitch, phase, set(assignments)))
            continue
        index = compatible[0]
        group_pitch, group_phase, group_assignments = groups[index]
        common_pitch = _intersect(group_pitch, pitch)
        common_phase = _intersect(group_phase, phase)
        if common_pitch is None or common_phase is None:
            raise AssertionError("compatible lattice group lost its intersection")
        group_assignments.update(assignments)
        groups[index] = (common_pitch, common_phase, group_assignments)
    if len(groups) != 1:
        return None, len(hypotheses), False
    pitch, phase, assignments = groups[0]
    ordinals = {ordinal for ordinal, _ in assignments}
    support_ids = {identity for _, identity in assignments}
    if len(ordinals) != len(assignments) or len(support_ids) != len(assignments):
        # Numerical compatibility cannot make one material opening into
        # two locations, or give an observation two different assignments.
        return None, len(hypotheses), False
    return (
        _SeparatorLatticeFit(pitch, phase, tuple(sorted(support_ids, key=str))),
        len(hypotheses),
        False,
    )


def refine_placement_pitch_interval(
    bound_roles: Sequence[tuple[BoundaryRole, int, FiniteInterval]],
    *,
    canonical_pitch: float,
    pitch_authority: FiniteInterval,
    direction: int,
    prefixes: tuple[FiniteInterval, ...],
) -> FiniteInterval | None:
    """Narrow one placement's pitch uncertainty without changing its identity.

    Farthest START-to-START and END-to-END advances cancel fixed frame width.
    At most two relations are evaluated in one O(R) pass.  A relation that
    disagrees with the selected base pitch is left to bounded adjacency
    analysis instead of rejecting or recalibrating the placement here.
    """

    result = pitch_authority
    for boundary_role in (BoundaryRole.START, BoundaryRole.END):
        values = tuple(
            (slot_index, interval)
            for role, slot_index, interval in bound_roles
            if role == boundary_role
        )
        if len(values) < 2:
            continue
        left_slot, left = min(values, key=lambda item: item[0])
        right_slot, right = max(values, key=lambda item: item[0])
        slot_advance = right_slot - left_slot
        if slot_advance <= 0:
            continue
        observed = _advance_interval(left, right, direction)
        prefix_advance = _advance_interval(
            prefixes[left_slot],
            prefixes[right_slot],
            1,
        )
        candidate = FiniteInterval(
            (observed.minimum - prefix_advance.maximum) / slot_advance,
            (observed.maximum - prefix_advance.minimum) / slot_advance,
        )
        common = _intersect(pitch_authority, candidate)
        if common is None or not common.contains(
            canonical_pitch,
            epsilon=1.0e-7,
        ):
            continue
        common = _intersect(result, common)
        if common is None:
            return None
        result = common
    return result


def calibrate_template_source_pitch(
    template: TemplateSpec,
    phase: PhaseFitResult,
    observations: Sequence[BoundaryEdgeObservation],
    separator_bands: Sequence[SeparatorBandObservation] = (),
    *,
    holder_span_px: FiniteInterval | None = None,
    max_lattice_hypotheses: int = 16384,
    allow_joint_grid: bool = False,
) -> TemplatePitchCalibration:
    """Calibrate the search template from an independent separator lattice.

    A provisional fit's role ordinals are hypotheses, even when its raw
    matching is resolved. Same-role advances belong to that placement and
    cannot become a hard source-pitch interval for every other interpretation.
    Their full intervals remain consumed by refine_placement_pitch_interval.
    """

    return compile_separator_pitch(
        template, phase.template, observations, separator_bands,
        holder_span_px=holder_span_px,
        max_lattice_hypotheses=max_lattice_hypotheses,
        allow_joint_grid=allow_joint_grid,
    )


def compile_separator_pitch(
    template: TemplateSpec,
    search_template: TemplateSpec,
    observations: Sequence[BoundaryEdgeObservation],
    separator_bands: Sequence[SeparatorBandObservation],
    *,
    holder_span_px: FiniteInterval | None,
    max_lattice_hypotheses: int,
    allow_joint_grid: bool = False,
) -> TemplatePitchCalibration:
    """Replay independent separator calibration without a candidate fit."""
    if (
        search_template.count != template.count
        or search_template.direction != template.direction
    ):
        raise ValueError("pitch calibration template identity disagrees")
    if max_lattice_hypotheses <= 0:
        raise ValueError("pitch lattice hypothesis bound must be positive")
    by_id = {item.observation_id: item for item in observations}
    separator_lattice, lattice_hypothesis_count, bound_exceeded = (
        _separator_lattice_pitch_interval(
            search_template,
            template,
            separator_bands,
            by_id,
            holder_span_px,
            max_lattice_hypotheses,
        )
    )
    if bound_exceeded:
        return TemplatePitchCalibration(
            template=template,
            phase_authority_px=None,
            phase_hypothesis_px=None,
            direct_separator_ids=(),
            pitch_observation_ids=(),
            lattice_hypothesis_count=lattice_hypothesis_count,
            bound_exceeded=True,
        )
    if (allow_joint_grid and separator_lattice is not None
            and 3 <= len(separator_lattice.direct_separator_ids) < template.count):
        source_ids = separator_lattice.direct_separator_ids
        if any(band.observation_id in source_ids and band.native_gap_bound is not None for band in separator_bands):
            # A measured local opening does not constrain all advances to P.
            # Retain the original centers for same-mapping Grid projection.
            return TemplatePitchCalibration(
                template, None, None, (), (), lattice_hypothesis_count, False,
                separator_center_source_ids=source_ids,
            )
    band_pitch = (
        None if separator_lattice is None else separator_lattice.pitch_px
    )
    if band_pitch is not None:
        if (
            template.count <= 3
            or separator_lattice is not None
            and len(separator_lattice.direct_separator_ids) >= 3
        ):
            measured_pitch = band_pitch
        else:
            # Two locations in a longer strip establish phase but may straddle
            # one real local gap departure.  Keep the compiled pitch search
            # authority and let the now-correct global role binding refine it.
            measured_pitch = FiniteInterval(
                min(template.pitch_px.minimum, band_pitch.minimum),
                max(template.pitch_px.maximum, band_pitch.maximum),
            )
    else:
        measured_pitch = None
    if measured_pitch is None:
        return TemplatePitchCalibration(
            template=template,
            phase_authority_px=None,
            phase_hypothesis_px=None,
            direct_separator_ids=(),
            pitch_observation_ids=(),
            lattice_hypothesis_count=lattice_hypothesis_count,
            bound_exceeded=False,
        )
    width = FiniteInterval(
        template.frame_width_px.minimum,
        template.frame_width_px.maximum,
    )
    gap = FiniteInterval(
        max(0.0, measured_pitch.minimum - width.maximum),
        max(0.0, measured_pitch.maximum - width.minimum),
    )
    if gap.maximum <= 0.0:
        return TemplatePitchCalibration(
            template=template,
            phase_authority_px=None,
            phase_hypothesis_px=None,
            direct_separator_ids=(),
            pitch_observation_ids=(),
            lattice_hypothesis_count=lattice_hypothesis_count,
            bound_exceeded=False,
        )
    calibrated = replace(
        template,
        pitch_px=measured_pitch,
        nominal_gap_px=gap,
        phase_lattice_authority=(
            template.phase_lattice_authority.with_period(measured_pitch)
        ),
    )
    # Two separator locations can own one bounded pitch lattice.  In a short
    # strip they also produce one finite phase hypothesis, but it remains
    # non-authoritative until another independent direct support closes a full
    # legal fit.  Three independent material locations form the first lattice
    # that may restrict absolute phase on its own.
    separator_owns_absolute_phase = (
        separator_lattice is not None
        and len(separator_lattice.direct_separator_ids) >= 3
    )
    separator_proposes_absolute_phase = (
        separator_lattice is not None
        and template.count <= 3
        and len(separator_lattice.direct_separator_ids) == 2
    )
    separator_phase = (
        None
        if separator_lattice is None
        else _axis_interval(separator_lattice.phase_px, template.direction)
    )
    separator_owns_pitch = (
        separator_lattice is not None
        and measured_pitch == band_pitch
    )
    return TemplatePitchCalibration(
        template=calibrated,
        phase_authority_px=(
            separator_phase if separator_owns_absolute_phase else None
        ),
        phase_hypothesis_px=(
            separator_phase if separator_proposes_absolute_phase else None
        ),
        direct_separator_ids=(
            ()
            if not (
                separator_owns_absolute_phase
                or separator_proposes_absolute_phase
            )
            else separator_lattice.direct_separator_ids
        ),
        pitch_observation_ids=(
            separator_lattice.direct_separator_ids
            if separator_owns_pitch
            else ()
        ),
        lattice_hypothesis_count=lattice_hypothesis_count,
        bound_exceeded=False,
    )
