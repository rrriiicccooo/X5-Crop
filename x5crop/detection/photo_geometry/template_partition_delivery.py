"""Deduct only the space before a fully registered terminal compartment.

A connected stock cut is a witness to separation. It is neither a new
photo boundary nor an observation of the end hidden by the scanner.
"""

from dataclasses import dataclass
import math

from ...domain import FiniteInterval
from .model import BoundaryAxis
from .output_model import visible_mandatory_footprint


def _span(polygon, axis):
    values = [p[axis] for p in polygon]
    return FiniteInterval(min(values), max(values))


@dataclass(frozen=True, slots=True)
class PartitionEndMargin:
    """A one-sided common window, always in increasing source coordinates."""

    divider_ordinal: int
    member_ids: tuple[str, ...]
    original_span_px: FiniteInterval
    compartment_px: FiniteInterval
    stock_traces: tuple[int, ...]
    gap_px: int
    earliest_position_px: float
    minimum_center_sum_px: float

    @property
    def cycle_px(self):
        return 0.

    def __post_init__(self):
        if (type(self.divider_ordinal) is not int or self.divider_ordinal < 2
                or type(self.gap_px) is not int or self.gap_px <= 0
                or not self.member_ids or len(set(self.member_ids)) != len(self.member_ids)
                or not self.stock_traces or any(type(t) is not int for t in self.stock_traces)
                or not math.isfinite(self.earliest_position_px) or not math.isfinite(self.minimum_center_sum_px)
                or self.original_span_px.maximum != self.compartment_px.maximum
                or not self.original_span_px.minimum < self.compartment_px.minimum
                or not self.compartment_px.minimum <= min(self.stock_traces)
                or max(self.stock_traces) >= self.compartment_px.maximum):
            raise ValueError("terminal margin lost the complete source compartment or stock cut")

    def balanced_span(self, window, target):
        k = int(window.width_axis == BoundaryAxis.Y)
        length = (window.source_extent.width, window.source_extent.height)[k]
        original = self.original_span_px
        if original.maximum != length-.5:
            return None
        mandatory = _span(visible_mandatory_footprint(window.mandatory_source_footprint, window.source_extent), k)
        # Charge whole pixels against every bound. Never move the source
        # end, the transverse edges or the centre past any member's centre.
        edge = min(self.compartment_px.minimum-self.gap_px, self.earliest_position_px,
                   mandatory.minimum, self.minimum_center_sum_px-original.maximum,
                   original.maximum-window.fixed_size.frame_width_px)
        shift = math.floor(edge-original.minimum)
        if shift < 1 or original.minimum+shift > edge:
            return None
        return FiniteInterval(original.minimum+shift, original.maximum)

    def covers(self, window, cycle):
        k = int(window.width_axis == BoundaryAxis.Y)
        expected = self.balanced_span(window, None)
        return (not cycle and expected is not None and window.requested_source_footprint == window.required_source_footprint
                and window.lane_ordinal == (self.divider_ordinal+1 if window.sequence_direction == 1 else 1)
                and tuple(b.geometry_id for b in window.member_budgets) == self.member_ids
                and expected == _span(window.required_source_footprint, k)
                and window.fixed_size.frame_width_px <= expected.width == window.joint_spans_px[0]
                and window.guard.length is None and window.guard.cross is None and not window.saturation_facts
                and window.terminal_pair is None and window.veto_position_basis is None
                and window.raster_source_footprint is None and window.field_source_footprint is None)


def partition_delivery(selection, remaining):
    """Use the original partition, two width measurements and independent stock link."""
    from .measured_transport import _balanced_window

    original = selection.composition
    evidence = selection.compartments
    rows = selection.output_footprints
    n = len(rows)
    if n < 3 or original.inferred_cycle_px or evidence.partition.unassigned:
        return original
    optical = evidence.connected_optical
    scenes = optical.partition_scenes
    if (scenes is None or not scenes.stock_reads or not evidence.roles.connected_scene_sides
            or optical.connected_rails is None or scenes.width_read is None
            or scenes.width_read.evidence is None or len(scenes.width_read.faces) != 4
            or selection.proof.source_size_proof.measured_compartment_width != scenes.width_read.evidence):
        return original
    direction = evidence.roles.direction
    i = n-1 if direction == 1 else 0
    w, row = original.windows[i], rows[i]
    members = row.members
    if (w.sequence_direction != direction or w.geometry_id != row.geometry_id or w.saturation_facts
            or w.measured_transport is not None or w.terminal_pair is not None
            or w.raster_source_footprint is not None or w.field_source_footprint is not None
            or w.guard.length is not None or w.guard.cross is not None or w.veto_position_basis is not None
            or w.requested_source_footprint != w.required_source_footprint or row.enclosing_veto_indices
            or not members or len(members) != len(selection.placements)):
        return original
    k = int(w.width_axis == BoundaryAxis.Y)
    span = _span(w.required_source_footprint, k)
    previous, last = evidence.partition.compartments[-2:]
    whole = last.source_normal_extent_px
    if (last.ordinal != n or previous.ordinal != n-1 or whole.maximum != evidence.source_shape[0]-.5
            or span.maximum != whole.maximum or span.minimum >= whole.minimum
            or previous.source_normal_extent_px.maximum >= whole.minimum):
        return original
    history = selection.proof.members
    reads = len(scenes.stock_reads)
    work = 4096 + 512*n + 1024*len(members) + 32*(len(history)+reads)
    if work > remaining:
        return original
    vertices = len(w.mandatory_source_footprint) + sum(
        len(m.envelope.canonical_source_footprint) + len(m.envelope.feasible_source_footprint)
        + len(m.mandatory_source_footprint) for m in members)
    # The retained history still exists. Reuse only the released scratch
    # of one member, never the full proof's peak or the sum of all peaks.
    scratch = 16384 + 512*n + 2048*len(members) + 64*(vertices+reads)
    if (work + 32*vertices > remaining
            or scratch > max((p.work.peak_temporary_bytes for p in history), default=0)
            or not original.supported):
        return original
    cuts = tuple(r for r in scenes.stock_reads if r.divider_ordinal == n-1)
    if not cuts or not all(r.connected and r.link_rgb_hex and r.cut_rgb_hex for r in cuts):
        return original
    traces = tuple(r.trace for r in cuts)
    local, _, gap = optical.connected_rails.plan.kernels
    first, past = min(traces)-local//2-.5, max(traces)-local//2+local-.5
    if (first < whole.minimum or past >= whole.maximum
            or scenes.width_read.faces[-1].position_px.maximum >= first):
        return original
    prior = original.windows[i-direction]
    if _span(prior.required_source_footprint, k).maximum > first:
        return original
    earliest, center = math.inf, math.inf
    for placement, member in zip(selection.placements, members, strict=True):
        if (member.envelope.placement_id != placement.placement_id or member.envelope.lane_ordinal != i+1
                or member.compartment_window is not None or member.raster_axis_long_start_px is not None):
            return original
        canonical = _span(member.envelope.canonical_source_footprint, k)
        feasible = _span(member.envelope.feasible_source_footprint, k)
        frame = placement.frames[i]
        edge = frame.start if direction == 1 else frame.end
        if (frame.lane_ordinal != i+1 or min(canonical.minimum, feasible.minimum) <= past
                or edge.canonical_position_px <= past):
            return original
        earliest = min(earliest, feasible.minimum, canonical.minimum,
                       edge.full_position_interval_px.minimum, _span(member.mandatory_source_footprint, k).minimum)
        center = min(center, canonical.minimum+canonical.maximum,
                     frame.start.canonical_position_px+frame.end.canonical_position_px)
    margin = PartitionEndMargin(n-1, tuple(m.geometry_id for m in members), span, whole, traces, gap, earliest, center)
    trial = _balanced_window(row, w, members, margin, w.fixed_size.frame_width_px)
    if trial is w:
        return original
    windows = list(original.windows)
    windows[i] = trial
    # The width read always measures the first two complete source
    # compartments. Keep their own signed faces, never the other photo's
    # centre or width. The terminal compartment is a separate obligation.
    faces = scenes.width_read.faces
    for j, (start, end) in enumerate(zip(faces[::2], faces[1::2], strict=True)):
        index = j if direction == 1 else n-1-j
        prior = windows[index]
        if (prior.lane_ordinal == index+1 and prior.sequence_direction == direction
                and not prior.saturation_facts and prior.measured_transport is None
                and prior.required_source_footprint == prior.requested_source_footprint):
            windows[index] = prior.reserve_length(start.position_px.minimum-gap, end.position_px.maximum+gap)
    return original.from_windows(0., tuple(windows))
