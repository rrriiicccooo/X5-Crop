"""Apply a strip's inferred transport reserve only where it is still needed.

A supported proposal keeps its original cycle. Before the final content check,
two independently registered anchors may locate their own photograph. No
inferred endpoint or another frame's measurement can take their place.
"""

from dataclasses import dataclass, replace

from ...domain import FiniteInterval, ObservationId
from .model import BoundaryAxis, BoundaryRole, PositionSource
from .output_model import fixed_output_coverage, visible_mandatory_footprint
from .template_model import SequenceBindingUse
from .template_photo_support import native_sequence_projection


@dataclass(frozen=True, slots=True)
class MeasuredTransportPair:
    start_id: ObservationId
    end_id: ObservationId
    start_px: FiniteInterval
    end_px: FiniteInterval
    member_ids: tuple[str, ...]
    cycle_px: float

    def protected_span(self, window):
        k = int(window.width_axis == BoundaryAxis.Y)
        polygon = visible_mandatory_footprint(window.mandatory_source_footprint, window.source_extent)
        own = _span(polygon, k)
        return FiniteInterval(min(own.minimum, self.start_px.minimum, self.end_px.minimum),
                              max(own.maximum, self.start_px.maximum, self.end_px.maximum))

    def covers(self, window, cycle):
        a, b = (self.start_px, self.end_px)[::window.sequence_direction]
        k = int(window.width_axis == BoundaryAxis.Y)
        length = _span(window.required_source_footprint, k)
        return (self.cycle_px == cycle and self.start_id != self.end_id
                and self.member_ids == tuple(member.geometry_id for member in window.member_budgets)
                and length.minimum <= a.minimum <= a.maximum < b.minimum <= b.maximum <= length.maximum
                and window.fixed_size.frame_width_px <= window.joint_spans_px[0] < cycle
                and window.guard.length is None and window.guard.cross is None
                and not window.saturation_facts and window.terminal_pair is None
                and window.raster_source_footprint is None and window.veto_position_basis is None)


def _span(polygon, k):
    return FiniteInterval(min(p[k] for p in polygon), max(p[k] for p in polygon))


def _independent_bindings(bindings):
    if len(bindings) != 2 or any(b is None or b.use != SequenceBindingUse.PHASE_ANCHOR
            or b.line_evidence is None or b.line_evidence.physical_line_region is None
            or b.line_evidence.physical_position_offset_px != FiniteInterval.exact(0.)
            or b.line_evidence.sequence_connection_constraint is not None for b in bindings):
        return False
    groups = tuple({b.observation_id, b.evidence_group_id, b.binding_support_id,
                    *b.correlated_binding_group_ids} for b in bindings)
    return groups[0].isdisjoint(groups[1])


def _extent(binding, cross):
    line = binding.line_evidence
    return native_sequence_projection(binding.full_position_interval_px, line.fit_direction_interval_degrees,
                                      line.reference_trace_px, line.physical_line_region, cross)


def _same_frame(placement, member, index, bindings):
    if (member.envelope.placement_id != placement.placement_id
            or member.envelope.lane_ordinal != index+1 or len(placement.frames) <= index):
        return False
    frame = placement.frames[index]
    registered = placement.sequence_fit.role_bindings[2*index:2*index+2]
    if frame.lane_ordinal != index+1 or registered != bindings:
        return False
    for role, edge, binding in zip((BoundaryRole.START, BoundaryRole.END), (frame.start, frame.end),
                                    bindings, strict=True):
        if (edge.role != role or edge.position_source != PositionSource.OBSERVED_TRANSITION
                or edge.position_observation_ids != (binding.observation_id,)
                or edge.line_evidence != binding.line_evidence
                or edge.canonical_position_px != binding.canonical_position_px
                or edge.full_position_interval_px != binding.full_position_interval_px):
            return False
    return True


def _measured_window(common, index, original, cycle, target):
    row = common.output_footprints[index]
    bindings = common.sequence_fit.role_bindings[2*index:2*index+2]
    if (original.joint_spans_px[0] != cycle or original.saturation_facts
            or original.required_source_footprint != original.requested_source_footprint
            or original.guard.length is not None or original.guard.cross is not None
            or original.veto_position_basis is not None or row.compartment_window is not None
            or original.terminal_pair is not None or original.raster_source_footprint is not None
            or not _independent_bindings(bindings)):
        return original
    indices = common.frame_member_indices[index] if common.frame_member_indices else range(len(common.placements))
    if (not row.members or len(indices) != len(row.members) or any(
            not _same_frame(common.placements[j], m, index, bindings)
            for j, m in zip(indices, row.members, strict=True))):
        return original
    k = int(original.width_axis == BoundaryAxis.Y)
    cross = _span(original.required_source_footprint, 1-k)
    edges = tuple(_extent(b, cross) for b in bindings)
    a, b = edges[::original.sequence_direction]
    aperture = common.sequence_fit.template.frame_width_px
    if (a.maximum >= b.minimum or b.maximum-a.minimum < aperture.minimum
            or b.minimum-a.maximum > aperture.maximum):
        return original
    current = _span(original.required_source_footprint, k)
    proof = MeasuredTransportPair(bindings[0].observation_id, bindings[1].observation_id, *edges,
                                  tuple(m.geometry_id for m in row.members), cycle)
    span = proof.protected_span(original)
    lo, hi = span.minimum, span.maximum
    width = max(target, hi-lo)
    if not current.minimum <= lo < hi <= current.maximum or width >= min(current.width, cycle):
        return original
    # Preserve the short side and the original centre wherever possible.
    # Only remove optional space, never add it back on an opposite side.
    left = max(current.minimum, hi-width, min(lo, current.center-width/2))
    right = min(current.maximum, max(hi, left+width))
    left = min(left, lo)
    if right-left < original.fixed_size.frame_width_px:
        return original
    requested = tuple(tuple(v if axis != k else (left if v == current.minimum else right)
                      for axis, v in enumerate(vertex)) for vertex in original.requested_source_footprint)
    budgets = tuple(fixed_output_coverage(m, requested=requested) for m in row.members)
    trial = replace(original, joint_spans_px=(width, original.joint_spans_px[1]),
                    required_source_footprint=requested, requested_source_footprint=requested,
                    coverage=fixed_output_coverage(row, requested=requested), member_budgets=budgets,
                    measured_transport=proof)
    return trial if trial.supported and proof.covers(trial, cycle) else original


def measured_transport_windows(common, plan):
    if (plan is None or plan.inferred_cycle_px <= 0 or not common.budget_supported or not plan.supported
            or len(common.output_footprints) != len(plan.windows)):
        return plan
    head = plan.windows[0]
    length = head.source_extent.width if head.width_axis == BoundaryAxis.X else head.source_extent.height
    target = head.fixed_size.raster_target(length)[0]
    if target >= plan.inferred_cycle_px:
        return plan
    windows = tuple(_measured_window(common, i, w, plan.inferred_cycle_px, target)
                    for i, w in enumerate(plan.windows))
    if all(old is new for old, new in zip(plan.windows, windows, strict=True)):
        return plan
    return plan.from_windows(plan.inferred_cycle_px, windows)
