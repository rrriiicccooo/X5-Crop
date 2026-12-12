"""Compose fixed-size source frames from selected template fits."""

from __future__ import annotations

from dataclasses import dataclass
import math

from ...domain import EvidenceState, FiniteInterval, ObservationId
from ...formats import FramePhysicalSpec
from ...geometry.convex import ConvexPolygon, signed_area
from ...run_local_identity import run_local_id
from .boundary_geometry import canonical_boundary_line
from .interval_math import (
    add as _interval_sum,
    intersect as _intersect,
    subtract as _interval_difference,
)
from .model import BoundaryAxis, BoundaryRole, PositionSource
from .native_support_connection_model import NativeSupportConnectionConstraint
from .native_terminal_stock_protection import TerminalStockProtection
from .output_model import FrameBoundaryGeometry, OutputBoundaryUse
from .source_geometry import SourceScanGeometry
from .template_cross_model import CrossFit
from .template_enclosing_support_aperture import (
    EnclosingSupportApertureAuthority,
    derive_enclosing_support_aperture_authority,
)
from .template_lattice_authority import (
    global_lattice_authority_matches_fit,
)
from .template_model import (
    OverlapRelation,
    SequenceFit,
    SequenceRoleLineEvidence,
    TemplateSpec,
)
from .template_photo_frame_measurement import PhotoFrameMeasurementScope
from .template_phase_model import (
    GlobalLatticeAuthority,
    PhaseFailureKind,
    PhaseFitResult,
    PhaseFitStatus,
)


_ROLES = (
    BoundaryRole.TOP,
    BoundaryRole.BOTTOM,
    BoundaryRole.START,
    BoundaryRole.END,
)
_EPSILON = 1.0e-8


def _advance(
    position: FiniteInterval,
    extent: FiniteInterval,
    direction: int,
) -> FiniteInterval:
    return (
        _interval_sum(position, extent)
        if direction > 0
        else _interval_difference(position, extent)
    )


def _retreat(
    position: FiniteInterval,
    extent: FiniteInterval,
    direction: int,
) -> FiniteInterval:
    return (
        _interval_difference(position, extent)
        if direction > 0
        else _interval_sum(position, extent)
    )


def _oriented_width(
    start: FiniteInterval,
    end: FiniteInterval,
    direction: int,
) -> FiniteInterval:
    return (
        _interval_difference(end, start)
        if direction > 0
        else _interval_difference(start, end)
    )


def _canonical_width(sequence: SequenceFit, template: TemplateSpec) -> float:
    width = float(sequence.pitch_fit.canonical_frame_width_px)
    if not (
        template.frame_width_px.minimum - _EPSILON
        <= width
        <= template.frame_width_px.maximum + _EPSILON
    ):
        raise ValueError("sequence canonical width contradicts template width")
    return width


def _validate_interval_contains(
    interval: FiniteInterval,
    value: float,
    *,
    name: str,
) -> None:
    if not interval.contains(value, epsilon=_EPSILON):
        raise ValueError(f"{name} canonical position leaves its interval")


@dataclass(frozen=True)
class TemplateFrame:
    """One fixed W/H frame and its four source-coordinate boundaries."""

    lane_ordinal: int
    top: FrameBoundaryGeometry
    bottom: FrameBoundaryGeometry
    start: FrameBoundaryGeometry
    end: FrameBoundaryGeometry
    canonical_source_polygon: ConvexPolygon

    def __post_init__(self) -> None:
        if (
            self.lane_ordinal <= 0
            or tuple(
                item.role
                for item in (self.top, self.bottom, self.start, self.end)
            )
            != _ROLES
            or len(self.canonical_source_polygon) != 4
            or any(
                not math.isfinite(value)
                for point in self.canonical_source_polygon
                for value in point
            )
            or abs(signed_area(self.canonical_source_polygon)) <= _EPSILON
        ):
            raise ValueError("template frame is degenerate or has invalid roles")


@dataclass(frozen=True)
class FormatPlacement:
    """One lane's fixed-count placement from selected template fits."""

    placement_id: str
    lane_id: str
    frame_spec: FramePhysicalSpec
    output_slot_count: int
    source_scan_geometry: SourceScanGeometry
    sequence_fit: SequenceFit
    global_lattice_authority: GlobalLatticeAuthority | None
    cross_fit: CrossFit
    width_axis: BoundaryAxis
    height_axis: BoundaryAxis
    width_authority_px: FiniteInterval
    height_authority_px: FiniteInterval
    enclosing_support_aperture_authority: (
        EnclosingSupportApertureAuthority
    )
    frames: tuple[TemplateFrame, ...]
    photo_frame_measurement_scope: PhotoFrameMeasurementScope | None = None
    native_support_connections: tuple[NativeSupportConnectionConstraint, ...] = ()
    native_support_protections: tuple[NativeSupportConnectionConstraint, ...] = ()
    terminal_stock_protections: tuple[TerminalStockProtection, ...] = ()

    def __post_init__(self) -> None:
        template = self.sequence_fit.template
        scope = self.photo_frame_measurement_scope
        fit_scope_id = self.cross_fit.measurement_scope_id
        if scope is None:
            if fit_scope_id is not None:
                raise ValueError("scoped CrossFit requires a matching placement measurement scope")
        elif (
            not isinstance(scope, PhotoFrameMeasurementScope)
            or fit_scope_id != scope.scope_id
            or not scope.domain.matches_sequence(self.sequence_fit)
            or scope.domain.direction != self.sequence_fit.template.direction
            or scope.domain.width_axis != self.width_axis
            or len(scope.domain.role_observation_ids) != 2 * self.output_slot_count
            or scope.domain.frame_ordinal < 1
            or scope.domain.frame_ordinal > self.output_slot_count
        ):
            raise ValueError("placement CrossFit and Frame measurement scope disagree")
        if (
            not self.placement_id
            or not self.lane_id
            or self.output_slot_count != template.count
            or self.source_scan_geometry.frame_spec != self.frame_spec
            or (
                self.global_lattice_authority is not None
                and not global_lattice_authority_matches_fit(
                    self.global_lattice_authority,
                    self.sequence_fit,
                )
            )
            or self.cross_fit.template_id != template.template_id
            or self.width_axis == self.height_axis
            or not self.frames
            or tuple(frame.lane_ordinal for frame in self.frames)
            != tuple(range(1, self.output_slot_count + 1))
        ):
            raise ValueError("format placement identity or authority is inconsistent")
        if not isinstance(self.width_authority_px, FiniteInterval) or not isinstance(
            self.height_authority_px, FiniteInterval
        ):
            raise TypeError("format placement lane authority must be intervals")
        if not isinstance(
            self.enclosing_support_aperture_authority,
            EnclosingSupportApertureAuthority,
        ):
            raise TypeError(
                "format placement enclosing-support authority is invalid"
            )
        support_output = (
            self.cross_fit.boundary_use
            == OutputBoundaryUse.ENCLOSING_SUPPORT_PAIR
        )
        if support_output == (
            self.enclosing_support_aperture_authority.state
            == EvidenceState.NOT_APPLICABLE
        ):
            raise ValueError(
                "format placement support and aperture authority disagree"
            )
        for connections in (self.native_support_connections, self.native_support_protections):
            if (type(connections) is not tuple or len(connections) > 2
                    or any(not isinstance(item, NativeSupportConnectionConstraint) for item in connections)
                    or len({item.observation_id for item in connections}) != len(connections)):
                raise ValueError('enclosing coordinates require distinct frozen native parent constraints')
            if not connections:
                continue
            bindings = {binding.observation_id: binding for binding in self.cross_fit.direct_bindings}
            expected_ids = tuple(binding.observation_id for binding in self.cross_fit.direct_bindings
                                 if any(item.observation_id == binding.observation_id for item in connections))
            if (not support_output or scope is None
                    or tuple(item.observation_id for item in connections) != expected_ids
                    or any(item.observation_id not in bindings
                        or not item.matches_binding(bindings[item.observation_id])
                        or not item.matches_scope(scope) for item in connections)):
                raise ValueError('enclosing coordinates borrowed another scope or physical parent')
            for item in connections:
                item.physical_line_region
        if any(not item.interior_intervals_px for item in self.native_support_protections):
            raise ValueError('retained interior protection requires a completed original native segment')
        if (any(not isinstance(item, TerminalStockProtection) or item.lane_id != self.lane_id
                or item.width_axis != self.width_axis or not item.matches_selected_inner(self.sequence_fit)
                for item in self.terminal_stock_protections)
                or len({item.role for item in self.terminal_stock_protections}) != len(self.terminal_stock_protections)):
            raise ValueError("placement terminal protection borrowed another source role")
        for frame in self.frames:
            for boundary in (frame.top, frame.bottom, frame.start, frame.end):
                if boundary.line.source_axis_long != self.width_axis:
                    raise ValueError("frame boundary authority disagrees with placement")

    def support_connection_for(self, observation_id):
        return next((item for item in self.native_support_connections
                     if item.observation_id == observation_id), None)

    def support_protection_for(self, observation_id):
        return next((item for item in self.native_support_protections
                     if item.observation_id == observation_id), None)


@dataclass(frozen=True)
class _ResolvedBoundary:
    role: BoundaryRole
    canonical: float
    full_interval: FiniteInterval
    observation_ids: tuple[ObservationId, ...]
    source: PositionSource
    inference: str | None
    line_evidence: SequenceRoleLineEvidence | None


def _sequence_boundary(
    sequence: SequenceFit,
    template: TemplateSpec,
    role_index: int,
) -> _ResolvedBoundary:
    role = template.roles[role_index]
    interval = sequence.model_full_role_intervals_px[role_index]
    canonical = float(sequence.model_role_positions_px[role_index])
    binding = sequence.role_bindings[role_index]
    if binding is not None:
        ids = (binding.observation_id,)
        source = PositionSource.OBSERVED_TRANSITION
        inference = None
        canonical = binding.canonical_position_px
        interval = binding.full_position_interval_px
        line_evidence = binding.line_evidence
    else:
        ids = tuple(sequence.bound_observation_ids)
        if not ids:
            raise ValueError("template-inferred sequence edge lacks direct authority")
        source = PositionSource.INFERRED_SEQUENCE
        inference = f"{role.role.value}_from_template_fixed_width"
        line_evidence = None
    return _ResolvedBoundary(
        role=role.role,
        canonical=canonical,
        full_interval=interval,
        observation_ids=ids,
        source=source,
        inference=inference,
        line_evidence=line_evidence,
    )


def _shift_sequence_line_evidence(
    evidence: SequenceRoleLineEvidence | None,
    width_px: FiniteInterval,
    direction: int,
) -> SequenceRoleLineEvidence | None:
    if evidence is None:
        return None
    # The inferred full position and fitted line must share the same W
    # interval. A canonical-only shift would let W uncertainty cancel line
    # departure when their outward extrema are compared later.
    return SequenceRoleLineEvidence(
        observation_id=evidence.observation_id,
        reference_trace_px=evidence.reference_trace_px,
        fit_position_interval_px=_advance(
            evidence.fit_position_interval_px,
            width_px,
            direction,
        ),
        fit_direction_interval_degrees=(
            evidence.fit_direction_interval_degrees
        ),
        physical_line_region=evidence.physical_line_region,
        sequence_connection_constraint=evidence.sequence_connection_constraint,
        physical_position_offset_px=_advance(
            evidence.physical_position_offset_px, width_px, direction,
        ),
    )


def _canonical_sequence_pair_positions(
    start: float,
    end: float,
    *,
    start_direct: bool,
    end_direct: bool,
    width: float,
    direction: int,
) -> tuple[float, float]:
    """Keep native edges; correlate only a missing opposite with the same W."""

    if start_direct and not end_direct:
        end = start + width * direction
    elif end_direct and not start_direct:
        start = end - width * direction
    return start, end


def _sequence_pair(
    sequence: SequenceFit,
    template: TemplateSpec,
    ordinal: int,
    width: float,
) -> tuple[_ResolvedBoundary, _ResolvedBoundary]:
    start_index = 2 * ordinal
    end_index = start_index + 1
    start = _sequence_boundary(sequence, template, start_index)
    end = _sequence_boundary(sequence, template, end_index)
    start_direct = start.source == PositionSource.OBSERVED_TRANSITION
    end_direct = end.source == PositionSource.OBSERVED_TRANSITION
    start_canonical, end_canonical = _canonical_sequence_pair_positions(
        start.canonical,
        end.canonical,
        start_direct=start_direct,
        end_direct=end_direct,
        width=width,
        direction=template.direction,
    )
    measured_width = sequence.pitch_fit.frame_width_px
    if start_direct and not end_direct:
        inferred_interval = _advance(
            start.full_interval,
            measured_width,
            template.direction,
        )
        end = _ResolvedBoundary(
            role=end.role,
            canonical=end_canonical,
            full_interval=inferred_interval,
            observation_ids=end.observation_ids,
            source=end.source,
            inference="end_from_observed_start_and_correlated_source_frame_width",
            line_evidence=_shift_sequence_line_evidence(
                start.line_evidence,
                measured_width,
                template.direction,
            ),
        )
    elif end_direct and not start_direct:
        inferred_interval = _retreat(
            end.full_interval,
            measured_width,
            template.direction,
        )
        start = _ResolvedBoundary(
            role=start.role,
            canonical=start_canonical,
            full_interval=inferred_interval,
            observation_ids=start.observation_ids,
            source=start.source,
            inference="start_from_observed_end_and_correlated_source_frame_width",
            line_evidence=_shift_sequence_line_evidence(
                end.line_evidence,
                measured_width,
                -template.direction,
            ),
        )
    return start, end


def _resolve_sequence_pair(
    sequence: SequenceFit,
    template: TemplateSpec,
    ordinal: int,
    width: float,
) -> tuple[_ResolvedBoundary, _ResolvedBoundary]:
    start, end = _sequence_pair(sequence, template, ordinal, width)
    # When both sides are direct, each keeps its own measured physical
    # interval.  Fixed W is already enforced by the selected placement's
    # joint feasible set; hulling a direct END with START + the independent
    # source-scale extrema would manufacture a state that no observation and
    # no joint solution supports.
    _validate_interval_contains(
        start.full_interval,
        start.canonical,
        name="start",
    )
    _validate_interval_contains(end.full_interval, end.canonical, name="end")
    oriented = _oriented_width(
        start.full_interval,
        end.full_interval,
        template.direction,
    )
    width_value = template.direction * (end.canonical - start.canonical)
    frame_width = FiniteInterval(
        template.frame_width_px.minimum,
        template.frame_width_px.maximum,
    )
    native_pair = (start.source == PositionSource.OBSERVED_TRANSITION
                   and end.source == PositionSource.OBSERVED_TRANSITION)
    if (
        width_value <= 0.0
        or not native_pair and not frame_width.contains(width_value, epsilon=_EPSILON)
        or _intersect(oriented, frame_width) is None
    ):
        raise ValueError("sequence frame edges contradict fixed template width")
    return start, end


def _resolved_sequence_pairs(
    sequence: SequenceFit,
    template: TemplateSpec,
) -> tuple[tuple[_ResolvedBoundary, _ResolvedBoundary], ...]:
    width = _canonical_width(sequence, template)
    return tuple(
        _resolve_sequence_pair(sequence, template, ordinal, width)
        for ordinal in range(template.count)
    )


def retained_cross_support_domain_groups_px(
    phase: PhaseFitResult,
) -> tuple[tuple[FiniteInterval, ...], ...]:
    """Compile each positioned candidate without choosing or merging fits.

    Phase or topology ambiguity retains two independent domain requirements.
    Other unresolved states do not establish a complete placement extent.
    Failure in either group must not silently reduce the requirements to one.
    """

    if phase.best is None:
        return ()
    if phase.status == PhaseFitStatus.RESOLVED:
        fits = (phase.best,)
    elif (
        phase.status == PhaseFitStatus.AMBIGUOUS
        and phase.failure_kind in {
            PhaseFailureKind.DISCRETE_PHASE_AMBIGUOUS,
            PhaseFailureKind.ADJACENCY_TOPOLOGY_AMBIGUOUS,
        }
        and phase.runner_up is not None
    ):
        fits = (phase.best, phase.runner_up)
    else:
        return ()
    return tuple(resolved_cross_support_domains_px(fit) for fit in fits)


def resolved_cross_support_domains_px(
    sequence: SequenceFit,
) -> tuple[FiniteInterval, ...]:
    """Compile support domains from the same candidate's canonical facts."""

    return compile_cross_support_domains_px(
        count=sequence.template.count,
        direction=sequence.template.direction,
        frame_width_px=FiniteInterval(
            sequence.template.frame_width_px.minimum,
            sequence.template.frame_width_px.maximum,
        ),
        canonical_frame_width_px=sequence.pitch_fit.canonical_frame_width_px,
        canonical_pitch_px=sequence.pitch_fit.canonical_pitch_px,
        model_role_positions_px=sequence.model_role_positions_px,
        direct_role_positions_px=tuple(
            None if binding is None else binding.canonical_position_px
            for binding in sequence.role_bindings
        ),
        overlap_constraints_px=tuple(
            (relation.relation_ordinal, relation.signed_gap_interval_px, relation.delta_interval_px)
            for relation in sequence.adjacency_relations
            if isinstance(relation, OverlapRelation)
        ),
    )


def review_cross_support_domain_groups_px(
    phase: PhaseFitResult,
) -> tuple[tuple[FiniteInterval, ...], ...]:
    """Describe retained geometry for Review selection, without authority.

    An unresolved phase can still position complete diagnostic Frames. Their
    native coordinates describe which registered Cross traces are relevant;
    they cannot authorize longitudinal projection or a new measurement.
    Compilation remains all-or-nothing across both retained interpretations.
    """

    if phase.best is None or phase.status == PhaseFitStatus.BOUND_EXCEEDED:
        return ()
    fits = (phase.best,) if phase.runner_up is None else (phase.best, phase.runner_up)
    try:
        return tuple(resolved_cross_support_domains_px(fit) for fit in fits)
    except ValueError:
        return ()


def compile_cross_support_domains_px(
    *,
    count: int,
    direction: int,
    frame_width_px: FiniteInterval,
    canonical_frame_width_px: float,
    canonical_pitch_px: float,
    model_role_positions_px: tuple[float, ...],
    direct_role_positions_px: tuple[float | None, ...],
    overlap_constraints_px: tuple[tuple[int, FiniteInterval, FiniteInterval], ...],
) -> tuple[FiniteInterval, ...]:
    """Compile native/inferred domains and partition proven overlap once.

    Output geometry keeps both physical Frame domains.  Cross-axis evidence,
    however, must not count one trace in their shared area as two independent
    Frame regions.  A proven overlap is therefore split at its midpoint only
    for support accounting.  Any unmodeled or geometrically inconsistent
    overlap remains a fixed-template mismatch. This pure projection also lets
    the external report validator bind its ledger to serialized candidate facts
    without fitting, measuring, or implementing another geometric rule.
    """

    if (
        count <= 0
        or direction not in (-1, 1)
        or len(model_role_positions_px) != 2 * count
        or len(direct_role_positions_px) != 2 * count
        or not any(value is not None for value in direct_role_positions_px)
        or any(not math.isfinite(value) for value in model_role_positions_px)
        or any(
            value is not None and not math.isfinite(value)
            for value in direct_role_positions_px
        )
        or not math.isfinite(canonical_frame_width_px)
        or not math.isfinite(canonical_pitch_px) or canonical_pitch_px <= 0
        or not frame_width_px.contains(canonical_frame_width_px, epsilon=_EPSILON)
    ):
        raise ValueError("cross support candidate coordinates are invalid")
    overlaps = {ordinal: (gap, delta) for ordinal, gap, delta in overlap_constraints_px}
    if len(overlaps) != len(overlap_constraints_px) or any(
        not 1 <= ordinal < count or gap.maximum >= 0.0
        for ordinal, (gap, delta) in overlaps.items()
    ):
        raise ValueError("cross support overlap identities are invalid")
    domains = []
    for ordinal in range(count):
        start_index = 2 * ordinal
        end_index = start_index + 1
        direct_start = direct_role_positions_px[start_index]
        direct_end = direct_role_positions_px[end_index]
        start, end = _canonical_sequence_pair_positions(
            model_role_positions_px[start_index] if direct_start is None else direct_start,
            model_role_positions_px[end_index] if direct_end is None else direct_end,
            start_direct=direct_start is not None,
            end_direct=direct_end is not None,
            width=canonical_frame_width_px,
            direction=direction,
        )
        domains.append(FiniteInterval(min(start, end), max(start, end)))
    for ordinal, (left, right) in enumerate(
        zip(domains, domains[1:]),
        start=1,
    ):
        overlap_minimum = max(left.minimum, right.minimum)
        overlap_maximum = min(left.maximum, right.maximum)
        overlap_px = max(0.0, overlap_maximum - overlap_minimum)
        constraint = overlaps.get(ordinal)
        if (overlap_px > _EPSILON) != (constraint is not None):
            raise ValueError(
                "realized Frame overlap lacks one explicit OverlapRelation"
            )
        if constraint is None:
            continue
        # The relation's representative belongs to the fitted model state.
        # Domains use native direct coordinates (and the same W for missing
        # sides), exactly as output composition does. Validate that actual
        # state's gap and delta against the original measured intervals.
        gap_interval, delta_interval = constraint
        native_gap = (right.minimum - left.maximum if direction > 0 else left.minimum - right.maximum)
        native_delta = canonical_frame_width_px - canonical_pitch_px + native_gap
        if (abs(overlap_px + native_gap) > _EPSILON
                or not gap_interval.contains(native_gap, epsilon=_EPSILON)
                or not delta_interval.contains(native_delta, epsilon=_EPSILON)):
            raise ValueError(
                "realized Frame overlap contradicts its signed gap"
            )
        split = (overlap_minimum + overlap_maximum) / 2.0
        if direction > 0:
            domains[ordinal - 1] = FiniteInterval(left.minimum, split)
            domains[ordinal] = FiniteInterval(split, right.maximum)
        else:
            domains[ordinal - 1] = FiniteInterval(split, left.maximum)
            domains[ordinal] = FiniteInterval(right.minimum, split)
    ordered = tuple(sorted(domains, key=lambda item: item.minimum))
    if any(
        left.maximum > right.minimum + _EPSILON
        for left, right in zip(ordered, ordered[1:])
    ):
        raise ValueError("cross support domains retain an unmodeled overlap")
    return ordered


def _cross_boundaries(
    cross: CrossFit,
) -> tuple[_ResolvedBoundary, _ResolvedBoundary]:
    direct = {item.role: item for item in cross.direct_bindings}
    inferred = {item.role: item for item in cross.inferred_bindings}
    result: list[_ResolvedBoundary] = []
    for role, canonical, full_interval in (
        (BoundaryRole.TOP, cross.top_canonical_px, cross.top_full_interval_px),
        (
            BoundaryRole.BOTTOM,
            cross.bottom_canonical_px,
            cross.bottom_full_interval_px,
        ),
    ):
        binding = direct.get(role)
        if binding is not None:
            ids = (binding.observation_id,)
            source = PositionSource.OBSERVED_TRANSITION
            inference = None
        else:
            binding = inferred.get(role)
            if binding is None:
                raise ValueError("cross fit does not provide both short-axis roles")
            ids = tuple(binding.source_observation_ids)
            if not ids:
                raise ValueError("inferred cross edge lacks direct source IDs")
            source = PositionSource.INFERRED_OPPOSITE_EDGE
            opposite = "top" if role == BoundaryRole.BOTTOM else "bottom"
            inference = f"{role.value}_from_observed_{opposite}_and_fixed_template_height"
        _validate_interval_contains(full_interval, canonical, name=role.value)
        result.append(
            _ResolvedBoundary(
                role=role,
                canonical=canonical,
                full_interval=full_interval,
                observation_ids=ids,
                source=source,
                inference=inference,
                line_evidence=None,
            )
        )
    if cross.bottom_canonical_px <= cross.top_canonical_px:
        raise ValueError("cross top/bottom order contradicts source coordinates")
    if not cross.fixed_height_px.contains(
        cross.bottom_canonical_px - cross.top_canonical_px,
        epsilon=_EPSILON,
    ):
        raise ValueError("cross span contradicts fixed template height")
    return result[0], result[1]


def _boundary_geometry(
    resolved: _ResolvedBoundary,
    *,
    reference_trace_px: float,
    support_projection_px: FiniteInterval,
    width_axis: BoundaryAxis,
    height_axis: BoundaryAxis,
) -> FrameBoundaryGeometry:
    boundary_axis = (
        width_axis
        if resolved.role in {BoundaryRole.START, BoundaryRole.END}
        else height_axis
    )
    return FrameBoundaryGeometry(
        role=resolved.role,
        line=canonical_boundary_line(
            boundary_axis=boundary_axis,
            source_axis_long=width_axis,
            position_px=resolved.canonical,
            support_projection_px=support_projection_px,
        ),
        reference_trace_px=reference_trace_px,
        canonical_position_px=resolved.canonical,
        full_position_interval_px=resolved.full_interval,
        position_source=resolved.source,
        position_observation_ids=resolved.observation_ids,
        named_position_inference=resolved.inference,
        line_evidence=resolved.line_evidence,
    )


def _aperture_center_shift_px(
    cross: CrossFit,
    target_trace_px: float,
) -> float | None:
    if cross.boundary_use != OutputBoundaryUse.APERTURE_PAIR:
        return None
    shifts: list[float] = []
    for binding in cross.direct_bindings:
        shift = binding.projected_shift_px(
            source_trace_px=cross.lane_reference_trace_px,
            target_trace_px=target_trace_px,
        )
        if shift is not None:
            shifts.append(shift)
    return sum(shifts) / len(shifts) if shifts else None


def _shift_boundary(
    boundary: _ResolvedBoundary,
    shift_px: float,
) -> _ResolvedBoundary:
    return _ResolvedBoundary(
        role=boundary.role,
        canonical=boundary.canonical + shift_px,
        full_interval=FiniteInterval(
            boundary.full_interval.minimum + shift_px,
            boundary.full_interval.maximum + shift_px,
        ),
        observation_ids=boundary.observation_ids,
        source=boundary.source,
        inference=boundary.inference,
        line_evidence=boundary.line_evidence,
    )


def compose_format_placement(
    *,
    lane_id: str,
    frame_spec: FramePhysicalSpec,
    source_scan_geometry: SourceScanGeometry,
    sequence_fit: SequenceFit,
    global_lattice_authority: GlobalLatticeAuthority | None,
    cross_fit: CrossFit,
    width_axis: BoundaryAxis,
    height_axis: BoundaryAxis,
    width_authority_px: FiniteInterval,
    height_authority_px: FiniteInterval,
    template: TemplateSpec | None = None,
    placement_id: str | None = None,
    photo_frame_measurement_scope: PhotoFrameMeasurementScope | None = None,
    native_support_connections: tuple[NativeSupportConnectionConstraint, ...] = (),
    terminal_stock_protections: tuple[TerminalStockProtection, ...] = (),
) -> FormatPlacement:
    """Compose fixed-size frames once from one sequence/cross fit pair."""
    if not lane_id or not isinstance(frame_spec, FramePhysicalSpec):
        raise TypeError("format placement requires lane and frame spec")
    if not isinstance(source_scan_geometry, SourceScanGeometry):
        raise TypeError("format placement requires source scan geometry")
    if not isinstance(sequence_fit, SequenceFit) or not isinstance(
        cross_fit,
        CrossFit,
    ):
        raise TypeError("format placement requires canonical template fits")
    if template is None:
        template = sequence_fit.template
    if not isinstance(template, TemplateSpec) or sequence_fit.template != template:
        raise ValueError("sequence fit and template disagree")
    if source_scan_geometry.frame_spec != frame_spec:
        raise ValueError("source scan and requested frame specifications disagree")
    if cross_fit.template_id != template.template_id:
        raise ValueError("cross fit and template identities disagree")
    if photo_frame_measurement_scope is None:
        if cross_fit.measurement_scope_id is not None:
            raise ValueError("scoped CrossFit requires a placement measurement scope")
    elif (
        not isinstance(photo_frame_measurement_scope, PhotoFrameMeasurementScope)
        or cross_fit.measurement_scope_id != photo_frame_measurement_scope.scope_id
        or not photo_frame_measurement_scope.domain.matches_sequence(sequence_fit)
        or photo_frame_measurement_scope.domain.direction != sequence_fit.template.direction
        or photo_frame_measurement_scope.domain.width_axis != width_axis
        or len(photo_frame_measurement_scope.domain.role_observation_ids) != 2 * template.count
        or not 1 <= photo_frame_measurement_scope.domain.frame_ordinal <= template.count
    ):
        raise ValueError("placement CrossFit and Frame measurement scope disagree")
    if (
        width_axis == height_axis
        or not isinstance(width_axis, BoundaryAxis)
        or not isinstance(height_axis, BoundaryAxis)
    ):
        raise ValueError("placement source axes must be distinct typed axes")
    if not isinstance(width_authority_px, FiniteInterval) or not isinstance(
        height_authority_px,
        FiniteInterval,
    ):
        raise TypeError("lane authority must use FiniteInterval")
    if not math.isfinite(cross_fit.lane_reference_trace_px):
        raise ValueError("cross lane reference trace is not finite")
    if len(sequence_fit.model_role_intervals_px) != 2 * template.count:
        raise ValueError("sequence fit count contradicts template count")
    if template.frame_height_px is not None and not _intersects(
        template.frame_height_px, cross_fit.fixed_height_px
    ):
        raise ValueError("cross fixed height contradicts template frame height")
    cross_top, cross_bottom = _cross_boundaries(cross_fit)
    frames: list[TemplateFrame] = []
    for ordinal, (start, end) in enumerate(
        _resolved_sequence_pairs(sequence_fit, template)
    ):
        frame_reference = (start.canonical + end.canonical) / 2.0
        projected_cross_shift = _aperture_center_shift_px(
            cross_fit,
            frame_reference,
        )
        cross_shift = 0.0 if projected_cross_shift is None else projected_cross_shift
        frame_top = _shift_boundary(cross_top, cross_shift)
        frame_bottom = _shift_boundary(cross_bottom, cross_shift)
        frame_width_support = FiniteInterval(
            min(start.full_interval.minimum, end.full_interval.minimum),
            max(start.full_interval.maximum, end.full_interval.maximum),
        )
        frame_cross_support = FiniteInterval(
            min(
                frame_top.full_interval.minimum,
                frame_bottom.full_interval.minimum,
            ),
            max(
                frame_top.full_interval.maximum,
                frame_bottom.full_interval.maximum,
            ),
        )
        start_geometry = _boundary_geometry(
            start,
            reference_trace_px=frame_cross_support.center,
            support_projection_px=frame_cross_support,
            width_axis=width_axis,
            height_axis=height_axis,
        )
        end_geometry = _boundary_geometry(
            end,
            reference_trace_px=frame_cross_support.center,
            support_projection_px=frame_cross_support,
            width_axis=width_axis,
            height_axis=height_axis,
        )
        cross_reference = (
            frame_reference
            if (
                projected_cross_shift is not None
                or cross_fit.boundary_use
                == OutputBoundaryUse.ENCLOSING_SUPPORT_PAIR
            )
            else cross_fit.lane_reference_trace_px
        )
        top_geometry = _boundary_geometry(
            frame_top,
            reference_trace_px=cross_reference,
            support_projection_px=frame_width_support,
            width_axis=width_axis,
            height_axis=height_axis,
        )
        bottom_geometry = _boundary_geometry(
            frame_bottom,
            reference_trace_px=cross_reference,
            support_projection_px=frame_width_support,
            width_axis=width_axis,
            height_axis=height_axis,
        )
        polygon = (
            top_geometry.line.intersection(start_geometry.line),
            top_geometry.line.intersection(end_geometry.line),
            bottom_geometry.line.intersection(end_geometry.line),
            bottom_geometry.line.intersection(start_geometry.line),
        )
        if (
            any(
                not math.isfinite(value)
                for point in polygon
                for value in point
            )
            or abs(signed_area(polygon)) <= _EPSILON
        ):
            raise ValueError("fixed template frame polygon is degenerate")
        frames.append(
            TemplateFrame(
                lane_ordinal=ordinal + 1,
                top=top_geometry,
                bottom=bottom_geometry,
                start=start_geometry,
                end=end_geometry,
                canonical_source_polygon=polygon,
            )
        )
    realized_geometry_identity = (
        cross_fit.height_projection_basis.value,
        cross_fit.line_projection_basis.value,
        tuple(
            (
                frame.lane_ordinal,
                *tuple(
                    (
                        boundary.canonical_position_px.hex(),
                        boundary.full_position_interval_px.minimum.hex(),
                        boundary.full_position_interval_px.maximum.hex(),
                        tuple(map(str, boundary.position_observation_ids)),
                    )
                    for boundary in (
                        frame.start,
                        frame.end,
                        frame.top,
                        frame.bottom,
                    )
                ),
            )
            for frame in frames
        ),
    )
    terminal_stock_protections = tuple(item for item in terminal_stock_protections
                                       if item.matches_selected_inner(sequence_fit))
    identity = placement_id or run_local_id(
        "template-placement",
        lane_id,
        template.template_id,
        source_scan_geometry.geometry_id,
        realized_geometry_identity,
        *(() if not native_support_connections else
          (tuple(item.connection_id for item in native_support_connections),)),
        *(() if not terminal_stock_protections else (terminal_stock_protections,)),
    )
    return FormatPlacement(
        placement_id=identity,
        lane_id=lane_id,
        frame_spec=frame_spec,
        output_slot_count=template.count,
        source_scan_geometry=source_scan_geometry,
        sequence_fit=sequence_fit,
        global_lattice_authority=global_lattice_authority,
        cross_fit=cross_fit,
        photo_frame_measurement_scope=photo_frame_measurement_scope,
        native_support_connections=native_support_connections,
        terminal_stock_protections=terminal_stock_protections,
        width_axis=width_axis,
        height_axis=height_axis,
        width_authority_px=width_authority_px,
        height_authority_px=height_authority_px,
        enclosing_support_aperture_authority=(
            derive_enclosing_support_aperture_authority(cross_fit)
        ),
        frames=tuple(frames),
    )


def _intersects(left: FiniteInterval, right: FiniteInterval) -> bool:
    return (
        max(left.minimum, right.minimum)
        <= min(left.maximum, right.maximum) + _EPSILON
    )
