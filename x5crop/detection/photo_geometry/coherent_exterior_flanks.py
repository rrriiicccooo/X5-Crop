"""Original texture measurements outside both sides of a native transition."""

from __future__ import annotations

from dataclasses import dataclass
import math

from ...domain import EvidenceState, ObservationId
from .coherent_boundary_roles import PreparedCoherentTraceLattice, coherent_trace_side_majorities
from .measurement_model import NATIVE_BACKGROUND_TEXTURE_QUANTUM
from .model import BoundaryAxis, BoundaryRole, PHOTO_BOUNDARY_MEASUREMENT_SPEC
from .native_coherent_texture import paired_native_texture_profiles, paired_profile_peak_bytes, paired_profile_value_visits


@dataclass(frozen=True)
class OutsideTexturePair:
    transition_id: ObservationId
    query_id: str
    intervals: tuple[tuple[int, int], tuple[int, int]] | None
    left: tuple[float, float] | None
    right: tuple[float, float] | None

    def __post_init__(self) -> None:
        if (not isinstance(self.transition_id, ObservationId)
                or type(self.query_id) is not str or not self.query_id
                or (self.left is None) != (self.right is None)
                or (self.intervals is None) != (self.left is None)
                or any(not isinstance(values, tuple) or len(values) != 2
                       or any(type(value) is not float or not math.isfinite(value) or value < 0.0
                              for value in values)
                       for values in (self.left, self.right) if values is not None)):
            raise ValueError('extra texture requires two complete measurements from its original raw')
        if self.intervals is not None:
            if (not isinstance(self.intervals, tuple) or len(self.intervals) != 2
                    or any(not isinstance(interval, tuple) or len(interval) != 2
                           or any(type(v) is not int for v in interval)
                           or not 0 <= interval[0] < interval[1] for interval in self.intervals)
                    or self.intervals[0][1] > self.intervals[1][0]):
                raise ValueError('extra texture lost its separate source intervals')

    @property
    def preference(self) -> int:
        if self.left is None:
            return 0
        q = NATIVE_BACKGROUND_TEXTURE_QUANTUM
        if all(a + q < b for a, b in zip(self.left, self.right, strict=True)):
            return -1
        if all(b + q < a for a, b in zip(self.left, self.right, strict=True)):
            return 1
        return 0


def planned_pairs(raw_by_id, originals, role_proposals):
    """Measure every distinct original peak behind an added opposite role."""
    identities = {identity for original in _opposite_role_edges(originals, role_proposals)
                  for identity in original.transition_ids}
    return tuple(raw_by_id[identity] for identity in sorted(identities, key=str))


def _opposite_role_edges(originals, proposals):
    return (original for original, proposal in zip(originals, proposals, strict=True)
            if len(original.qualified_anchor_roles) == 1 and len(proposal.qualified_anchor_roles) == 2)


def planning_work(originals, proposals):
    references = sum(len(edge.transition_ids) for edge in _opposite_role_edges(originals, proposals))
    if not references:
        return 0, 0
    # Plan, verify, and replay the complete raw identity order.
    return (3 * (128 + 48 * references * max(1, references.bit_length())),
            4096 + 128 * references + 64 * len(originals))


def _geometry(point):
    fact = point.native_background_texture
    if fact is None or fact.coherent_state != EvidenceState.SUPPORTED:
        return None
    q = fact.query
    interval = point.physical_position_interval_px
    slope = math.tan(math.radians(PHOTO_BOUNDARY_MEASUREMENT_SPEC.maximum_measurable_line_angle_degrees))
    # Protect the full interval over the transverse width of the texture kernel.
    radius_guard = math.ceil(slope * q.trace_radius_px)
    left = math.ceil(interval.minimum) - 1 - radius_guard - q.gap_px
    right = math.floor(interval.maximum) + 1 + radius_guard + q.gap_px
    near, far = ((q.source_extent.width, q.source_extent.height) if q.boundary_axis == BoundaryAxis.X
                 else (q.source_extent.height, q.source_extent.width))
    if (left < q.window_px or right+q.window_px >= near
            or q.trace_coordinate_px-q.trace_radius_px < 0 or q.trace_coordinate_px+q.trace_radius_px >= far):
        return None
    return q, ((left - q.window_px, left + 1), (right, right + q.window_px + 1))


def work_bounds(points):
    """Reserve both original outside flanks before the first read."""
    work = scratch = 0
    for point in points:
        geometry = _geometry(point)
        if geometry is None:
            continue
        q, _ = geometry
        height, width = q.window_px + 1, 2 * q.trace_radius_px + 1
        work += 2 * (paired_profile_value_visits(height, width, q.gap_px) + 4 * height)
        scratch = max(scratch, paired_profile_peak_bytes(height, width, q.gap_px))
    return work + 512 * len(points), 384 * len(points), scratch + 4096


def measure_pairs(points, field):
    pairs = []
    for point in points:
        geometry = _geometry(point)
        if geometry is None:
            pairs.append(OutsideTexturePair(point.transition_id, point.query_id, None, None, None))
            continue
        q, intervals = geometry
        if q.source_extent != field.source_extent:
            raise ValueError('outside texture crossed its registered source extent')
        pixels = field.source_rgb if q.boundary_axis == BoundaryAxis.Y else field.source_rgb.transpose(1, 0, 2)
        first = q.trace_coordinate_px - q.trace_radius_px
        last = q.trace_coordinate_px + q.trace_radius_px + 1
        values = []
        for start, stop in intervals:
            original, coherent = paired_native_texture_profiles(pixels[start:stop, first:last], q.gap_px)
            if coherent is None:
                raise ValueError('measured outside texture lost its complete coherent extent')
            values.append((float(original.mean()), float(coherent.mean())))
            del original, coherent
        pairs.append(OutsideTexturePair(point.transition_id, point.query_id, intervals, *values))
    return tuple(pairs)


def verify_opposite_proposals(originals, role_proposals, raw_by_id, lattice, pairs):
    """Retire a proposed opposite role only after a complete outside contradiction."""
    requested = planned_pairs(raw_by_id, originals, role_proposals)
    if tuple(pair.transition_id for pair in pairs) != tuple(point.transition_id for point in requested):
        raise ValueError('opposite-role texture proof lost a complete original request')
    for point, pair in zip(requested, pairs, strict=True):
        geometry = _geometry(point)
        if pair.query_id != point.query_id or pair.intervals != (None if geometry is None else geometry[1]):
            raise ValueError('opposite-role texture proof changed the original source footprint')
    if not pairs:
        return role_proposals
    by_id = {pair.transition_id: pair for pair in pairs}
    trace_lattice = PreparedCoherentTraceLattice.from_traces(lattice)
    edges = []
    for original, proposal in zip(originals, role_proposals, strict=True):
        if len(original.qualified_anchor_roles) != 1 or len(proposal.qualified_anchor_roles) != 2:
            edges.append(proposal)
            continue
        if any(by_id[identity].left is None for identity in original.transition_ids):
            edges.append(proposal)
            continue
        directions = {}
        for identity in original.transition_ids:
            directions.setdefault(raw_by_id[identity].trace_coordinate_px, set()).add(by_id[identity].preference)
        original_side = -1 if original.qualified_anchor_roles == (BoundaryRole.START,) else 1
        verified = coherent_trace_side_majorities(trace_lattice, original.trace_coordinates_px, directions, ())
        edges.append(original if original_side in verified else proposal)
    return tuple(edges)
