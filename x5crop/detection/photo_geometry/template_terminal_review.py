"""Independent terminal frame evidence for equally supported, shifted Review proposals."""

from dataclasses import dataclass
from itertools import chain
import math

from ...domain import Box, FiniteInterval, ObservationId
from .model import (
    BoundaryAxis, BoundaryEvidenceState, BoundaryRole, MINIMUM_INDEPENDENT_SUPPORT_REGIONS,
    PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC, SPATIAL_SUPPORT_REGION_COUNT, independent_spatial_support_count,
)
from .observation_types import SeparatorMaterialPolarity


@dataclass(frozen=True, slots=True)
class TerminalFrameReview:
    """A preference between existing proposals. Grants no boundary or output authority."""

    frame_ordinal: int
    query_id: str
    inner_band_id: ObservationId
    outer_band_id: ObservationId
    near_edge_id: ObservationId
    far_edge_id: ObservationId
    exterior_edge_id: ObservationId
    shared_width_px: FiniteInterval
    interior_transition_ids: tuple[ObservationId, ...]

    def __post_init__(self):
        ids = (self.inner_band_id, self.outer_band_id, self.near_edge_id, self.far_edge_id,
               self.exterior_edge_id, *self.interior_transition_ids)
        if (type(self.frame_ordinal) is not int or self.frame_ordinal < 1
                or not isinstance(self.query_id, str) or not self.query_id
                or not isinstance(self.shared_width_px, FiniteInterval) or self.shared_width_px.minimum <= 0
                or not isinstance(self.interior_transition_ids, tuple)
                or len(self.interior_transition_ids) < SPATIAL_SUPPORT_REGION_COUNT
                or not all(isinstance(key, ObservationId) for key in ids) or len(set(ids)) != len(ids)):
            raise ValueError("invalid terminal Review evidence")

    def matches_open_end(self, fit) -> bool:
        bindings = fit.role_bindings if self.frame_ordinal > 1 else fit.role_bindings[::-1]
        return not any(bindings[-2:]) and bindings[-3] is not None


def _along(edge, direction):
    interval = edge.effective_full_position_interval_px
    if direction == 1:
        return interval.minimum, interval.maximum
    return -interval.maximum, -interval.minimum


def _shared_width(frames, width, pitch, direction):
    """Intersect start and end corridors at one W with independently variable advances."""
    lo, hi = width.minimum, width.maximum
    a, b, c, d = -math.inf, math.inf, -math.inf, math.inf
    for opening, closing in frames:
        # At a fixed width the reachable starts are [a,b] intersect [c-W,d-W].
        # Propagating the pitch interval preserves those two coefficients.
        a, b = a + pitch.minimum, b + pitch.maximum
        c, d = c + pitch.minimum, d + pitch.maximum
        if opening is not None:
            left, right = _along(opening, direction)
            a, b = max(a, left), min(b, right)
        if closing is not None:
            left, right = _along(closing, direction)
            c, d = max(c, left), min(d, right)
        lo, hi = max(lo, c - b), min(hi, d - a)
        if a > b or c > d or lo > hi:
            return None
    return FiniteInterval(lo, hi)


def _texture_and_faces(measurements, edges, direction):
    near, far, exterior = edges
    wanted = {identity for edge in edges for identity in edge.transition_ids}
    if any(not edge.transition_ids for edge in edges) or len(wanted) != sum(len(edge.transition_ids) for edge in edges):
        return None
    lower, upper = _along(near, direction)[1], _along(far, direction)[0]
    for measurement in measurements:
        query = measurement.query
        traces = query.trace_positions_px
        if (not traces or exterior.trace_coordinates_px != traces or any(
                independent_spatial_support_count(traces, edge.trace_coordinates_px) != SPATIAL_SUPPORT_REGION_COUNT
                for edge in edges)):
            continue
        raw = {t.transition_id: t for t in chain(measurement.transitions, measurement.cross_height_transitions)
               if t.transition_id in wanted}
        if raw.keys() != wanted:
            continue
        for edge in edges:
            original = tuple(raw[key] for key in edge.transition_ids)
            if (not original or tuple(t.trace_coordinate_px for t in original) != edge.trace_coordinates_px
                    or any(t.polarity != edge.polarity or t.query_id != query.query_id
                           or edge.polarity * (t.right_tone_mean - t.left_tone_mean) <= 0 for t in original)):
                return None
        # The complete flanks of the texture peak must lie strictly inside
        # the measured photograph, separate from both boundary responses.
        scale = query.boundary_axis_scale_px_per_mm.maximum
        guard = SPEC.broad_material_window_px(scale) + SPEC.transition_gap_px(scale)
        by_trace = {}
        for t in measurement.transitions:
            if (t.transition_id in wanted or t.query_id != query.query_id or not t.polarity
                    or t.gradient_z < SPEC.gradient_z_minimum
                    or t.texture_z < SPEC.tone_or_texture_z_minimum):
                continue
            x, y = t.physical_position_interval_px.minimum, t.physical_position_interval_px.maximum
            if direction < 0:
                x, y = -y, -x
            if lower + guard < x and y < upper - guard:
                by_trace.setdefault(t.trace_coordinate_px, t.transition_id)
        if all(t in by_trace for t in traces):
            return query.query_id, tuple(by_trace[t] for t in traces)
    return None


def _terminal(fit, at_end, observations, bands, measurements, length):
    order = 1 if at_end else -1
    step = fit.template.direction * order
    bindings = fit.role_bindings[::order]
    if any(bindings[-2:]) or bindings[-3] is None:
        return None
    prior = bindings[-3].observation_id
    outer, inner = [], []
    lower, upper = (-.5, length - .5) if step > 0 else (.5 - length, .5)
    width, pitch = fit.template.frame_width_px, fit.template.pitch_px
    for band in bands:
        if (band.evidence_state != BoundaryEvidenceState.SUPPORT
                or band.material_polarity != SeparatorMaterialPolarity.DARK
                or band.material_support_region_count < MINIMUM_INDEPENDENT_SUPPORT_REGIONS
                or not 0 < band.gap_interval_px.minimum <= band.gap_interval_px.maximum <= pitch.maximum - width.minimum):
            continue
        first, second = (band.left_edge_observation_id, band.right_edge_observation_id)[::step]
        if first == prior:
            inner.append((band.observation_id, second))
        if band.material_support_region_count == SPATIAL_SUPPORT_REGION_COUNT and second in observations:
            low, high = _along(observations[second], step)
            if upper - width.minimum < low <= high <= upper:
                outer.append((band.observation_id, first, second))
    if len(inner) != 1 or len(outer) != 1:
        return None
    (inner_band, near_id), = inner
    (outer_band, far_id, exterior_id), = outer
    ids = near_id, far_id, exterior_id
    if (inner_band == outer_band or len(set(ids)) != 3 or any(key not in observations for key in ids)
            or any(b is not None and (b.observation_id not in observations or b.observation_id in ids)
                   for b in bindings)):
        return None
    near, far, exterior = edges = tuple(observations[key] for key in ids)
    roles = (BoundaryRole.START, BoundaryRole.END) if at_end else (BoundaryRole.END, BoundaryRole.START)
    if any(edge.physical_line_region is None or edge.polarity != sign
           or edge.evidence_state != BoundaryEvidenceState.SUPPORT or role not in edge.qualified_anchor_roles
           for edge, sign, role in zip((observations[prior], *edges), (-step, step, -step, step),
                                       (roles[1], *roles, roles[0]), strict=True)):
        return None
    if not (lower <= _along(observations[prior], step)[1] < _along(near, step)[0]
            and _along(near, step)[1] < _along(far, step)[0] and _along(far, step)[1] < _along(exterior, step)[0]):
        return None
    # Only check correspondence. Fitted coordinates never replace a measurement.
    for edge, model in zip((near, far), fit.model_full_role_intervals_px[::order][-2:], strict=True):
        low, high = _along(edge, 1)
        if high < model.minimum or low > model.maximum:
            return None
    sequence = tuple(observations[b.observation_id] if b else None for b in bindings[:-2]) + (near, far)
    common = _shared_width(zip(sequence[::2], sequence[1::2], strict=True), width, pitch, step)
    if common is None:
        return None
    scene = _texture_and_faces(measurements, edges, step)
    if scene is None:
        return None
    query_id, texture = scene
    return TerminalFrameReview(fit.template.count if at_end else 1, query_id, inner_band, outer_band,
                               near_id, far_id, exterior_id, common, texture)


def terminal_review_order(first, second, domain, observations, bands, measurements):
    """Return the uniquely evidenced end of a one-slot tie, and charged work and peak."""
    from .template_measurement_plan_model import MAXIMUM_PEAK_TEMPORARY_FIXED_ALLOWANCE_BYTES, MAX_WORK_UNITS

    if (first is None or second is None or domain is None or not measurements or not bands
            or first.template != second.template or first.template.count < 2
            or first.adjacency_relations or second.adjacency_relations
            or first.pitch_fit != second.pitch_fit or first.residual_sum_px != second.residual_sum_px
            or first.phase_support_coverage != second.phase_support_coverage
            or domain.native_ordinal_roles or domain.complete_aperture_roles or domain.terminal_padding
            or domain.terminal_stock_protections or domain.interior_start_boundaries):
        return None, 0, 0
    extent = domain.source_extent
    if domain.sampling_authority_box != Box(0, 0, extent.width, extent.height):
        return None, 0, 0

    def shifted(a, b):
        return (not any(a.role_bindings[-2:] + b.role_bindings[:2])
                and a.role_bindings[:-2] == b.role_bindings[2:] and any(a.role_bindings))

    if shifted(first, second):
        last, initial = first, second
    elif shifted(second, first):
        last, initial = second, first
    else:
        return None, 0, 0
    trace_count = sum(len(m.query.trace_positions_px) for m in measurements)
    points = sum(len(m.transitions) + len(m.cross_height_transitions) for m in measurements)
    size = len(observations) + len(bands) + len(first.role_bindings)
    work = 4096 + 256 * size + 512 * trace_count + 96 * points
    peak = 16384 + 512 * size + 4096 * trace_count
    if work > MAX_WORK_UNITS or peak > MAXIMUM_PEAK_TEMPORARY_FIXED_ALLOWANCE_BYTES:
        return None, 0, 0
    if any(m.query.lane_id != domain.lane_id or m.query.boundary_axis != domain.width_axis for m in measurements):
        return None, work, peak
    length = extent.width if domain.width_axis == BoundaryAxis.X else extent.height
    edges = {e.observation_id: e for e in observations}
    if len(edges) != len(observations):
        return None, work, peak
    end = _terminal(last, True, edges, bands, measurements, length)
    start = _terminal(initial, False, edges, bands, measurements, length)
    return (None if end and start else end or start), work, peak
