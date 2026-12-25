"""Corroborate a width-inferred end without making it a phase anchor."""

from dataclasses import dataclass
import math

from ...domain import EvidenceState, FiniteInterval
from .measurement_model import BroadMaterialTraceObservation, MaterialBackgroundSide
from .model import (
    PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC, SPATIAL_SUPPORT_REGION_COUNT,
    PositionSource, independent_spatial_support_count,
)
from .robust_line_fit import physical_line_region_in_slopes


@dataclass(frozen=True, slots=True)
class InferredContact:
    # Both faces of the same internal gap. Preserve even unpaired local
    # observations. Do not promote a fitted line to a new observation ID.
    high: bool
    samples: tuple[BroadMaterialTraceObservation, ...]


def signed_broad_contact(t):
    side = MaterialBackgroundSide.RIGHT if t.polarity < 0 else MaterialBackgroundSide.LEFT
    return (t.native_broad_luma and t.background_side == side
            and t.polarity*(t.right_texture_mean-t.left_texture_mean) > 0
            and t.polarity*(t.right_tone_mean-t.left_tone_mean) > 0
            and t.window_scales_mm == (SPEC.local_window_mm, SPEC.broad_material_window_mm))


def _contacts(samples, high, cross, local):
    """Require a common straight edge and a darker stock interval seen from both photos."""
    if (not samples or len({t.transition_id for t in samples}) != len(samples)
            or len({t.query_id for t in samples}) != 1):
        return None
    left, right = {}, {}
    for t in samples:
        sides = left if t.polarity < 0 else right
        sides.setdefault(t.trace_coordinate_px, []).append(t)
    # A trace is counted once, and only if even its closest opposing
    # transitions enclose stock. One ray or a dark minimum cannot suffice.
    pairs = []
    for trace in left.keys() & right.keys():
        a = max(left[trace], key=lambda t: t.physical_position_interval_px.maximum)
        b = min(right[trace], key=lambda t: t.physical_position_interval_px.minimum)
        if (a.query_id == b.query_id
                and a.physical_position_interval_px.maximum + local <= b.physical_position_interval_px.minimum
                and max(a.right_tone_mean, b.left_tone_mean) < min(a.left_tone_mean, b.right_tone_mean)):
            pairs.append(trace)
    rays = left if high else right
    ordered = sorted(rays)
    ordinals = [rays[t][0].trace_ordinal for t in ordered]
    domain = (cross.minimum, cross.maximum)
    if (any(s.trace_ordinal != ordinal for t, ordinal in zip(ordered, ordinals, strict=True) for s in rays[t])
            or any(not 1 <= b-a <= 1+SPEC.maximum_missing_lattice_steps for a, b in zip(ordinals, ordinals[1:]))
            or independent_spatial_support_count(domain, pairs) < 2
            or independent_spatial_support_count(domain, tuple(rays)) != SPATIAL_SUPPORT_REGION_COUNT):
        return None
    # The union hull at each transverse coordinate preserves all aliases.
    # Use every measured transverse coordinate; no inlier or peak selection.
    intervals = tuple((t, FiniteInterval(min(v.physical_position_interval_px.minimum for v in rays[t]),
                                         max(v.physical_position_interval_px.maximum for v in rays[t])))
                      for t in ordered)
    slope = math.tan(math.radians(SPEC.maximum_measurable_line_angle_degrees))
    region = physical_line_region_in_slopes(intervals, FiniteInterval(-slope, slope), cross.center)
    if region is None:
        return None
    bounds = (*(v for _, v in intervals), region.project(cross.minimum), region.project(cross.maximum))
    return region.project(cross.center), FiniteInterval(min(v.minimum for v in bounds), max(v.maximum for v in bounds))


def confirm_inferred_end(common, placements, index, role, cross, anchor, source, scale):
    """Validate an interior contact against the unchanged strip and the adjacent slot."""
    fit = common.sequence_fit
    width = fit.frame_width_inference
    step = 1 if role else -1
    neighbor = index+step
    if (not 0 <= neighbor < len(fit.role_bindings)//2
            or width is None or width.state != EvidenceState.SUPPORTED
            or 2*index+role not in width.inferred_role_indices
            or len(width.supporting_frame_ordinals) < 2 or index+1 in width.supporting_frame_ordinals):
        return None
    high = step*fit.template.direction > 0

    def ends(p):
        frame, other = p.frames[index], p.frames[neighbor]
        return ((frame.end, other.start) if role else (frame.start, other.end))

    def identity(edge):
        # Cross members have different support spans and thus different
        # display-line reference traces. Their original sequence evidence
        # (including its own reference trace) must agree in full.
        return (edge.role, edge.position_source, edge.position_observation_ids, edge.canonical_position_px,
                edge.full_position_interval_px, edge.named_position_inference, edge.line_evidence)

    own, peer = ends(placements[0])
    line = own.line_evidence
    adjacent = common.output_footprints[neighbor].members
    indices = (common.frame_member_indices[neighbor] if common.frame_member_indices
               else range(len(common.placements)))
    if not adjacent or len(adjacent) != len(indices):
        return None
    for member, k in zip(adjacent, indices, strict=True):
        placement = common.placements[k]
        if (member.envelope.placement_id != placement.placement_id
                or member.envelope.lane_ordinal != neighbor+1 or placement.frames[neighbor].lane_ordinal != neighbor+1
                or identity(ends(placement)[1]) != identity(peer)):
            return None
    if (own.position_source != PositionSource.INFERRED_SEQUENCE or line is None
            or line.observation_id != fit.role_bindings[2*index+1-role].observation_id
            or any(p.sequence_fit.frame_width_inference != width
                   or tuple(map(identity, ends(p))) != (identity(own), identity(peer)) for p in placements)):
        return None
    # Source probes already paid by the original sequence measurements.
    # The target interval orients the search, never the subsequent line fit.
    reach = fit.template.pitch_px.maximum - fit.template.frame_width_px.minimum
    if reach <= 0:
        return None
    left, right = (own, peer) if high else (peer, own)

    def matches(t):
        edge = left if t.polarity < 0 else right
        interval, physical = edge.full_position_interval_px, t.physical_position_interval_px
        return (cross.contains(t.trace_coordinate_px)
                and abs(t.canonical_coordinate_px-edge.canonical_position_px) <= reach
                and interval.minimum <= physical.maximum and physical.minimum <= interval.maximum
                and signed_broad_contact(t))
    samples = tuple(t for t in source(index, left, right, reach) if matches(t))
    contact = _contacts(samples, high, cross, SPEC.local_window_px(scale))
    if contact is None:
        return None
    middle, measured = contact
    # Keep even the largest aperture allowed by the original physical
    # template. A local fit can restrict the trim but cannot shrink that bound.
    w = fit.template.frame_width_px
    first, last = ((anchor.minimum+w.minimum, anchor.maximum+w.maximum) if high else
                   (anchor.minimum-w.maximum, anchor.maximum-w.minimum))
    if first > middle.maximum or last < middle.minimum:
        return None
    full = FiniteInterval(min(first, measured.minimum, own.full_position_interval_px.minimum),
                          max(last, measured.maximum, own.full_position_interval_px.maximum))
    return InferredContact(high, samples), middle, full


def registered_contacts(lane):
    """Read only registered metadata from queries that reach either end."""
    def read(index, left, right, reach):
        lo = min(left.canonical_position_px, right.canonical_position_px)-reach
        hi = max(left.canonical_position_px, right.canonical_position_px)+reach
        for batch in lane.phase_input.sequence_measurement_sets:
            if not any(r.minimum <= hi and r.maximum >= lo for r in batch.query.search_intervals_px):
                continue
            for t in batch.broad_material_transitions:
                if lo <= t.canonical_coordinate_px <= hi:
                    yield t
    return read
