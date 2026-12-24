"""Remove optional space inside a measured separator at a scan end.

Use the registered, native traces in place. Tone, gradient and two-axis
texture describe the same rays, never three independent observations.
"""

from dataclasses import dataclass, replace
import math

from ...domain import ObservationId
from .measurement_model import PhotoBoundaryTransition
from .model import (
    BoundaryAxis, BoundaryEvidenceState, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC,
    SPATIAL_SUPPORT_REGION_COUNT, independent_spatial_support_count,
)
from .observation_types import (
    BoundaryEdgeMeasurementBasis, BoundaryEdgeObservation, SeparatorBandMeasurementBasis,
    SeparatorMaterialPolarity,
)
from .output_model import CommonOutputFootprint, fixed_output_coverage, visible_mandatory_footprint


@dataclass(frozen=True, slots=True)
class TerminalPair:
    """Views of the registered pair, ordered by source coordinate, not slot."""
    band_id: ObservationId
    left: BoundaryEdgeObservation
    right: BoundaryEdgeObservation
    samples: tuple[PhotoBoundaryTransition, ...]


def _span(points, axis):
    values = tuple(p[axis] for p in points)
    return min(values), max(values)


def _visible(window):
    return visible_mandatory_footprint(window.mandatory_source_footprint, window.source_extent)


def _signed(sample, edge, background_side, window):
    native = sample.native_background_texture
    if (native is None or native.query.source_extent != window.source_extent
            or native.query.boundary_axis != window.width_axis
            or sample.polarity != edge.polarity
            or sample.gradient_z < SPEC.gradient_z_minimum
            or edge.polarity * (sample.right_tone_mean - sample.left_tone_mean) <= sample.local_noise
            or max(sample.tone_z, sample.texture_z) < SPEC.tone_or_texture_z_minimum
            or native.coherent_background_preference_side != background_side):
        return False
    # Compare the actual native peak to the line *at this ray*. A fit at
    # the centre alone cannot authorize either end of a sloping interface.
    slope = -math.tan(math.radians(edge.canonical_direction_degrees))
    location = edge.canonical_position_px + slope * (sample.trace_coordinate_px - edge.reference_trace_px)
    return sample.physical_position_interval_px.contains(location)


def _corridor(pair, band, left, right, k):
    if (band.measurement_basis != SeparatorBandMeasurementBasis.DIRECT_TRACE
            or band.evidence_state != BoundaryEvidenceState.SUPPORT
            or band.material_support_region_count != SPATIAL_SUPPORT_REGION_COUNT
            or band.material_contrast_interval.minimum <= 0
            or band.gap_interval_px.minimum <= 0):
        return None
    first, last = pair.left, pair.right
    if ((first.observation_id, last.observation_id) !=
            (band.left_edge_observation_id, band.right_edge_observation_id)
            or tuple(s.transition_id for s in pair.samples) != band.transition_ids):
        return None
    sign = 1 if band.material_polarity == SeparatorMaterialPolarity.DARK else -1
    if (first.polarity, last.polarity) != (-sign, sign):
        return None
    rays = []
    bounds = []
    cross = _span(_visible(left) + _visible(right), 1-k)
    for edge, window, side in ((first, left, 1), (last, right, -1)):
        if (edge.measurement_basis != BoundaryEdgeMeasurementBasis.DIRECT_TRACE
                or edge.evidence_state != BoundaryEvidenceState.SUPPORT
                or edge.physical_line_region is None or edge.canonical_direction_degrees is None):
            return None
        ids = frozenset(edge.transition_ids)
        samples = tuple(s for s in pair.samples if s.transition_id in ids)
        by_trace = {s.trace_coordinate_px: s for s in samples}
        if not samples or len(by_trace) != len(samples):
            return None
        rays.append({t for t, s in by_trace.items() if _signed(s, edge, side, window)})
        # All physical states and all registered peaks constrain trimming,
        # including the weak rays. Never discard their uncertainty.
        intervals = (edge.effective_full_position_interval_px,
                     *(edge.physical_line_region.project(t) for t in cross),
                     *(s.physical_position_interval_px for s in samples))
        low, high = min(v.minimum for v in intervals), max(v.maximum for v in intervals)
        a, b = _span(_visible(window), k)
        if not a <= edge.canonical_position_px <= b:
            return None
        bounds.append((low, high))
    if independent_spatial_support_count(cross, tuple(rays[0] & rays[1])) != SPATIAL_SUPPORT_REGION_COUNT:
        return None
    return bounds[0][1], bounds[1][0]


def _reduce(window, row, k, inner, replacement, pair):
    requested = tuple(tuple(replacement if j == k and x == inner else x for j, x in enumerate(p))
                      for p in window.requested_source_footprint)
    a, b = _span(requested, k)
    members = row.members if isinstance(row, CommonOutputFootprint) else (row,)
    budgets = tuple(fixed_output_coverage(m, requested=requested) for m in members)
    trial = replace(window, requested_source_footprint=requested, required_source_footprint=requested,
                    joint_spans_px=(b-a, window.joint_spans_px[1]), member_budgets=budgets,
                    coverage=fixed_output_coverage(row, requested=requested), terminal_pair=pair)
    return trial if trial.supported else window


def balance_terminal_windows(plan, rows, relations, bands, scale, get_pair):
    """At most two terminal joins, no image reads, no new interpretation.

    Reuse the immutable query ledger. Each join scans the two edge ID
    lists and the band's shared peaks once, and projects only the two
    extremes of their visible transverse support.
    """
    if plan is None or not plan.supported or len(rows) < 2 or len(rows) != len(plan.windows):
        return plan
    windows = list(plan.windows)
    head = windows[0]
    k = int(head.width_axis == BoundaryAxis.Y)
    length = (head.source_extent.width, head.source_extent.height)[k]
    direction = head.sequence_direction
    reserve = SPEC.broad_material_window_px(scale)
    if any(w.lane_id != head.lane_id or w.sequence_direction != direction
           or w.geometry_id != row.geometry_id for w, row in zip(windows, rows, strict=True)):
        return plan
    for index, ordinal in ((0, 1), (len(rows)-1, len(rows)-1)):
        window = windows[index]
        high = (index != 0) == (direction > 0)
        if (window.saturation_facts or window.guard.length is not None or window.guard.cross is not None
                or window.veto_position_basis is not None
                or window.required_source_footprint != window.requested_source_footprint):
            continue
        low, upper = _span(window.requested_source_footprint, k)
        outer, inner = (upper, low) if high else (low, upper)
        if outer != (length-.5 if high else -.5):
            continue
        a, b = _span(_visible(window), k)
        extra, opposite = (a-low, upper-b) if high else (upper-b, a-low)
        if extra <= max(reserve, opposite):
            continue
        relation = next((r for r in relations if r.relation_ordinal == ordinal), None)
        bid = getattr(relation, "separator_band_observation_id", None)
        band = next((s for s in bands if s.observation_id == bid), None)
        if (band is None or relation.signed_gap_interval_px is None or relation.signed_gap_interval_px.minimum <= 0
                or (relation.end_edge_observation_id, relation.next_start_edge_observation_id)[::direction]
                != (band.left_edge_observation_id, band.right_edge_observation_id)):
            continue
        left, right = windows[ordinal-1:ordinal+1][::direction]
        lmax, rmin = _span(_visible(left), k)[1], _span(_visible(right), k)[0]
        if not lmax <= inner <= rmin:
            continue
        pair = get_pair(index, band)
        if pair is None or pair.band_id != bid:
            continue
        corridor = _corridor(pair, band, left, right, k)
        if corridor is None or not corridor[0] <= inner <= corridor[1]:
            continue
        # Keep the visible end fixed, never pad its opposite to balance.
        minimum = max(plan.inferred_cycle_px, window.fixed_size.frame_width_px)
        margin = max(reserve, opposite)
        if high:
            new = min(outer-minimum, min(a, corridor[1])-margin)
            if outer-new < minimum:
                new = math.nextafter(new, inner)
            if new <= inner:
                continue
        else:
            new = max(outer+minimum, max(b, corridor[0])+margin)
            if new-outer < minimum:
                new = math.nextafter(new, inner)
            if new >= inner:
                continue
        if abs(new-outer) < minimum:
            continue
        windows[index] = _reduce(window, rows[index], k, inner, new, pair)
    if all(w is old for w, old in zip(windows, plan.windows, strict=True)):
        return plan
    return plan.from_windows(plan.inferred_cycle_px, tuple(windows))


def balance_registered_ends(plan, rows, lane):
    def get_pair(_index, band):
        ids = band.left_edge_observation_id, band.right_edge_observation_id
        edges = {e.observation_id: e for e in lane.sequence_edges if e.observation_id in ids}
        samples = tuple(lane.transition_by_id.get(str(t)) for t in band.transition_ids)
        if len(edges) != 2 or not all(isinstance(t, PhotoBoundaryTransition) for t in samples):
            return None
        return TerminalPair(band.observation_id, edges[ids[0]], edges[ids[1]], samples)

    return balance_terminal_windows(plan, rows, lane.phase_competition.best.adjacency_relations,
        lane.separator_bands, lane.source_scan_geometry.scale_authority.width_axis_px_per_mm.maximum, get_pair)
