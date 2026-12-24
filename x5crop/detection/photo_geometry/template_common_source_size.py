"""Independent native size evidence shared by every named interpretation."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from enum import Enum

from ...domain import EvidenceState, FiniteInterval, ObservationId
from .output_model import OutputBoundaryUse
from .native_interior_field import InteriorFieldProtection
from .native_closing_field import ClosingFieldProtection
from .source_geometry import SourceScanGeometry
from .template_cross import calibrate_source_frame_height
from .template_cross_model import CrossFitStatus
from .template_family_membership import MembershipState
from .template_frame_width import (
    DirectFrameWidthObservation, NativeCompartmentWidthEvidence, complete_frame_width_observations,
    independent_frame_width_pairs,
)


class CommonSourceSizeGap(str, Enum):
    MEMBER_EVIDENCE_UNAVAILABLE = "member_evidence_unavailable"
    INDEPENDENT_WIDTH_PAIRS_UNAVAILABLE = "independent_width_pairs_unavailable"
    INDEPENDENT_HEIGHT_PAIR_UNAVAILABLE = "independent_height_pair_unavailable"
    CONDITIONAL_SIZE_CONFLICT = "conditional_size_conflict"
    WORK_BOUND_EXCEEDED = "work_bound_exceeded"
    EMPTY_MEMBER_SET = "empty_member_set"


@dataclass(frozen=True)
class DirectFrameHeightObservation:
    observation_ids: tuple[ObservationId, ...]
    height_px: FiniteInterval

    def __post_init__(self) -> None:
        if (len(self.observation_ids) != 2 or len(set(self.observation_ids)) != 2
                or any(not isinstance(item, ObservationId) for item in self.observation_ids)
                or self.height_px.minimum <= 0):
            raise ValueError("common direct H requires two independent aperture boundaries")


@dataclass(frozen=True)
class CommonSourceSizeProof:
    member_keys: tuple[tuple[str, int], ...]
    placement_ids: tuple[str | None, ...]
    initial_source_geometry: SourceScanGeometry
    width_pairs: tuple[DirectFrameWidthObservation, ...]
    height_pair: DirectFrameHeightObservation | None
    conditional_extents: tuple[tuple[FiniteInterval, FiniteInterval] | None, ...]
    source_geometry: SourceScanGeometry | None
    gaps: tuple[CommonSourceSizeGap, ...]
    work_units: int
    measured_compartment_width: NativeCompartmentWidthEvidence | None = None
    measured_compartment_height: DirectFrameHeightObservation | None = None
    placement_member_indices: tuple[int, ...] = ()
    field_controls: tuple[DirectFrameWidthObservation, ...] = ()
    original_field_widths: tuple[FiniteInterval, ...] = ()
    state: EvidenceState = field(init=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "state", EvidenceState.SUPPORTED
            if self.source_geometry is not None and not self.gaps else EvidenceState.UNAVAILABLE)
        indices = self.placement_member_indices
        if (indices and (len(indices) != len(self.placement_ids)
                or any(type(index) is not int for index in indices)
                or tuple(sorted(indices)) != indices or set(indices) != set(range(len(self.member_keys)))
                or any(not isinstance(identity, str) or not identity for identity in self.placement_ids)
                or len(set(self.placement_ids)) != len(self.placement_ids))):
            raise ValueError("common source size changed its complete output placement groups")
        if ((not self.member_keys and self.gaps != (CommonSourceSizeGap.EMPTY_MEMBER_SET,))
                or self.member_keys and CommonSourceSizeGap.EMPTY_MEMBER_SET in self.gaps
                or len(set(self.member_keys)) != len(self.member_keys)
                or any(not scope or type(ordinal) is not int or ordinal < 0 for scope, ordinal in self.member_keys)
                or len(self.conditional_extents) != len(self.member_keys)
                or self.original_field_widths and (not self.field_controls
                    or len(self.original_field_widths) != len(self.member_keys))
                or not indices and len(self.placement_ids) != len(self.member_keys)
                or self.initial_source_geometry.width_state.observation_ids
                or self.initial_source_geometry.height_state.observation_ids
                or len(set(self.width_pairs)) != len(self.width_pairs)
                or self.field_controls and (self.measured_compartment_width is None
                    or self.measured_compartment_height is None or self.placement_member_indices
                    or not independent_frame_width_pairs(self.field_controls))
                or self.measured_compartment_width is not None and (
                    not isinstance(self.measured_compartment_width, NativeCompartmentWidthEvidence)
                    or self.field_controls+self.measured_compartment_width.pairs != self.width_pairs)
                or self.measured_compartment_height is not None and (
                    not isinstance(self.measured_compartment_height, DirectFrameHeightObservation)
                    or self.measured_compartment_height != self.height_pair)
                or tuple(dict.fromkeys(self.gaps)) != self.gaps
                or any(not isinstance(item, CommonSourceSizeGap) for item in self.gaps)
                or type(self.work_units) is not int or self.work_units < 0
                or (self.source_geometry is None) != bool(self.gaps)):
            raise ValueError("common source size lost its complete named evidence set")
        if self.source_geometry is not None:
            if not independent_frame_width_pairs(self.width_pairs) or self.height_pair is None:
                raise ValueError("common source size requires independent native W/H measurements")
            expected = _source_from_measurements(self.initial_source_geometry, self.width_pairs, self.height_pair)
            expected = replace(expected, geometry_id=self.source_geometry.geometry_id)
            if expected != self.source_geometry:
                raise ValueError("common source size changed its native measurements")
            size = expected.fixed_output_size
            if any(not p.contains(size.frame_width_px) for p in self.original_field_widths):
                raise ValueError("the combined field width contradicts an original member width")
            if self.field_controls and not _compatible_field_widths(
                    self.field_controls, self.measured_compartment_width.pairs, size.frame_width_px):
                raise ValueError("measured strip lost a width family or its independent controls")
            if any(extents is None or not extents[0].contains(size.frame_width_px, epsilon=1e-8)
                    or not extents[1].contains(size.frame_height_px, epsilon=1e-8)
                    for extents in self.conditional_extents):
                raise ValueError("common measured size contradicts a member's independent constraints")

    @property
    def placement_source_extents(self):
        if self.placement_member_indices:
            return tuple(self.conditional_extents[index] for index in self.placement_member_indices)
        return self.conditional_extents


def _compatible_field_widths(controls, measured, width):
    """The two families can share pixels. Each must stand alone, and neither gets a second vote."""
    if not controls or not measured:
        return False
    raw = FiniteInterval(min(p.width_px.minimum for p in controls), max(p.width_px.maximum for p in controls))
    rim = FiniteInterval(min(p.width_px.minimum for p in measured), max(p.width_px.maximum for p in measured))
    return (raw.contains(width) and raw.contains(rim.center) and rim.contains(raw.center)
            and all(p.width_px.contains(width) and p.width_px.contains(raw.center) for p in measured)
            and all(max(a.width_px.minimum, b.width_px.minimum) <= min(a.width_px.maximum, b.width_px.maximum)
                    for a in controls for b in measured))


def _source_from_measurements(initial, pairs, height):
    width = FiniteInterval(min(pair.width_px.minimum for pair in pairs),
                           max(pair.width_px.maximum for pair in pairs))
    ids = tuple(sorted({identity for pair in pairs
        for identity in (pair.start_observation_id, pair.end_observation_id)}, key=str))
    return SourceScanGeometry.from_axis_states(initial.frame_spec,
        initial.width_state.intersect_observed_extent(width, observation_ids=ids),
        initial.height_state.intersect_observed_extent(height.height_px, observation_ids=height.observation_ids),
        scale_authority=initial.scale_authority)


def common_source_size_work_bound(phases, contexts, observation_count, *, compartment_width=None,
                                  original_widths=(), strip_heights=()):
    """Compile work before raw-pair/H reconstruction; no new search or pixels.

    Each pair checks two bindings and native intervals. H and final source
    constructions have constant-size two-dimensional clipping domains. Both
    independent-pair checks are quadratic in the at-most count native pairs.
    """
    pair_bound = max((0 if phase is None else len(phase.best.role_bindings) // 2 for phase in phases), default=0)
    compartment_bound = 0 if compartment_width is None else 2 * len(compartment_width.pairs) ** 2
    original_work = sum(32 * len(component.pairs) + 16 * pair_bound
                        for component in original_widths if component is not None)
    field_work = sum(4096 + 128*(len(read.cuts)+len(c.registration_observation_ids)
                     +len(c.solver_top_observation_ids)+len(c.solver_bottom_observation_ids)
                     +sum(len(b.trace_coordinates_px) for b in c.competition.best.direct_bindings))
                     for c, read in zip(contexts, strip_heights) if isinstance(read, (InteriorFieldProtection, ClosingFieldProtection))
                     and c is not None and c.competition.best is not None)
    return (128 + 2 * len(phases) + 4 * pair_bound ** 2 * bool(field_work)
        + 2 * pair_bound ** 2 + compartment_bound + original_work + field_work
        + sum(0 if phase is None else observation_count + 16 * len(phase.best.role_bindings) for phase in phases)
        + sum(0 if context is None else 128 + len(context.membership_scope_states) for context in contexts))


def unavailable_common_source_size(initial, member_keys, placement_ids):
    return CommonSourceSizeProof(tuple(member_keys), tuple(placement_ids), initial, (), None,
        (None,) * len(member_keys), None,
        (CommonSourceSizeGap.WORK_BOUND_EXCEEDED if member_keys else CommonSourceSizeGap.EMPTY_MEMBER_SET,), 0)


def _original_complete_pairs(component, fit, measured, physical):
    """A W-dependent material decision in the final lattice cannot become a new vote for W."""
    if (not component.is_width_independent or not component.matches_placement(fit)
            or component.input_width_state.extent_projection_px() != physical):
        return ()
    final = dict(measured)
    result = []
    for original in component.pairs:
        span = original.measured_width(component.direction)
        a, b = original.start_fact, original.end_fact
        pair = DirectFrameWidthObservation(a.observation_id, b.observation_id, a.evidence_group_id,
            b.evidence_group_id, FiniteInterval(max(physical.minimum, span.minimum), min(physical.maximum, span.maximum)))
        if final.get(original.frame_ordinal) == pair:
            result.append((original.frame_ordinal, pair))
    return tuple(result)


def prove_common_source_size(initial, member_keys, placement_ids, phases, contexts, observations, *,
                             compartment_width=None, compartment_height=None, original_widths=(),
                             strip_heights=()) -> CommonSourceSizeProof:
    """Use identical native pairs, never an intersection of fitted W/H estimates.

    Every conditional state stays intact. Its narrower lattice or other Frame
    facts must admit the independently measured representative; incompatibility
    with any member withholds this proof instead of selecting another number.
    """
    if (not (len(member_keys) == len(placement_ids) == len(phases) == len(contexts))
            or original_widths and len(original_widths) != len(member_keys)
            or strip_heights and len(strip_heights) != len(member_keys)):
        raise ValueError("common source size omitted a named interpretation")
    if not member_keys:
        return CommonSourceSizeProof((), (), initial, (), None, (), None,
                                     (CommonSourceSizeGap.EMPTY_MEMBER_SET,), 0)
    shared = None
    height = None
    height_complete = True
    missing = False
    extents = []
    prior_widths = []
    work = common_source_size_work_bound(phases, contexts, len(observations), compartment_width=compartment_width,
                                       original_widths=original_widths, strip_heights=strip_heights)
    field = next((s for s in strip_heights if isinstance(s, (InteriorFieldProtection, ClosingFieldProtection))), None)
    complete_field = field is not None and all(s == field for s in strip_heights)
    physical = initial.width_state.extent_projection_px()
    for index, (phase, context) in enumerate(zip(phases, contexts, strict=True)):
        if phase is None:
            pairs = set()
            missing = True
        else:
            measured, _ = complete_frame_width_observations(phase, observations, physical)
            component = original_widths[index] if original_widths else None
            if component is not None:
                measured = _original_complete_pairs(component, phase.best, measured, physical)
            pairs = {pair for _, pair in measured}
        shared = pairs if shared is None else shared & pairs
        if context is None:
            extents.append(None)
            missing = True
            height_complete = False
            continue
        terminal = getattr(context, 'terminal_protection', None)
        source = context.source_scan_geometry if terminal is None else terminal.output_source
        height_state = source.height_state
        if strip_heights and (read := strip_heights[index]) is not None:
            if isinstance(read, ClosingFieldProtection):
                from .template_closing_field import closing_source

                if (read.measured != compartment_width or source.height_state.observation_ids
                        or source != context.initial_source_scan_geometry):
                    raise ValueError("closing field changed the original width or height source")
                prior_widths.append(source.width_state.extent_projection_px())
                source = closing_source(read, source)
                read = DirectFrameHeightObservation(read.height_ids, read.height)
            if isinstance(read, InteriorFieldProtection):
                from .template_interior_field import separated_side

                if separated_side(read, context) is None or field != read:
                    raise ValueError("a member did not disprove the original scanner height")
                height_state = context.initial_source_scan_geometry.height_state
                read = DirectFrameHeightObservation(read.height_ids, read.height)
            if terminal is not None or read != compartment_height:
                raise ValueError("common size changed a member's independent measured strip height")
            # Replay the same intersection as the original member placement,
            # retaining its own W and its pre-measurement H restrictions.
            height_state = height_state.intersect_observed_extent(read.height_px, observation_ids=read.observation_ids)
        extents.append((source.width_state.extent_projection_px(), height_state.extent_projection_px()))
        cross = context.competition
        fit = cross.best
        if (terminal is not None or context.cross_input.scan_rail_witness is not None
                or cross.status != CrossFitStatus.RESOLVED or fit is None or not fit.direct_pair
                or fit.height_compatibility_px is None
                or len(fit.bound_observation_ids) != 2
                or fit.boundary_use != OutputBoundaryUse.APERTURE_PAIR
                or not context.membership_projection_complete or not context.local_refinements_closed
                or context.membership_state != MembershipState.COMPLETE
                or any(state != MembershipState.COMPLETE for state in context.membership_scope_states)):
            height_complete = False
            continue
        # Recreate H from the initial state alone, without W-derived aspect H.
        try:
            direct = calibrate_source_frame_height(initial, cross)
        except ValueError:
            height_complete = False
            continue
        candidate = DirectFrameHeightObservation(fit.bound_observation_ids,
                                                 direct.height_state.extent_projection_px())
        if height is not None and candidate != height:
            height_complete = False
        height = candidate if height is None else height
    width_pairs = tuple(sorted(shared or (), key=lambda pair: (
        str(pair.start_observation_id), str(pair.end_observation_id))))
    width_source = None
    controls = width_pairs if complete_field and compartment_width is not None and independent_frame_width_pairs(width_pairs) else ()
    if (complete_field or not independent_frame_width_pairs(width_pairs)) and compartment_width is not None:
        width_source = compartment_width
        width_pairs = controls+width_source.pairs
    height_source = None
    if not height_complete:
        height = height_source = compartment_height
    gaps = []
    if missing:
        gaps.append(CommonSourceSizeGap.MEMBER_EVIDENCE_UNAVAILABLE)
    if (not independent_frame_width_pairs(width_pairs)
            or field is not None and (not complete_field or width_source is None
                                       or not independent_frame_width_pairs(controls))):
        gaps.append(CommonSourceSizeGap.INDEPENDENT_WIDTH_PAIRS_UNAVAILABLE)
    if height is None:
        gaps.append(CommonSourceSizeGap.INDEPENDENT_HEIGHT_PAIR_UNAVAILABLE)
    source = None
    if not gaps:
        source = _source_from_measurements(initial, width_pairs, height)
        size = source.fixed_output_size
        if (any(intervals is None or not intervals[0].contains(size.frame_width_px, epsilon=1e-8)
                or not intervals[1].contains(size.frame_height_px, epsilon=1e-8) for intervals in extents)
                or any(not p.contains(size.frame_width_px) for p in prior_widths)
                or complete_field and not _compatible_field_widths(controls, width_source.pairs, size.frame_width_px)):
            gaps.append(CommonSourceSizeGap.CONDITIONAL_SIZE_CONFLICT)
            source = None
    return CommonSourceSizeProof(tuple(member_keys), tuple(placement_ids), initial, width_pairs, height, tuple(extents),
        source, tuple(gaps), work, measured_compartment_width=width_source, measured_compartment_height=height_source,
        field_controls=controls, original_field_widths=tuple(prior_widths) if complete_field and controls else ())
