"""Corroborate a width-inferred end without making it a phase anchor."""

from dataclasses import dataclass
import math

from ...domain import EvidenceState, FiniteInterval, ObservationId
from .measurement_model import BroadMaterialTraceObservation, MaterialBackgroundSide, PhotoBoundaryMeasurementSet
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


@dataclass(frozen=True, slots=True)
class TransportBracket:
    """Two measured stock corridors and the two complete frames bordering this slot."""
    low_transition_ids: tuple[ObservationId, ...]
    high_transition_ids: tuple[ObservationId, ...]
    neighbor_ids: tuple[ObservationId, ...]
    peer_width_px: FiniteInterval

    def __post_init__(self):
        ids = self.low_transition_ids + self.high_transition_ids
        if (not self.low_transition_ids or not self.high_transition_ids or len(set(ids)) != len(ids)
                or len(self.neighbor_ids) != 4 or len(set(self.neighbor_ids)) != 4
                or self.peer_width_px.minimum <= 0):
            raise ValueError("a bracket needs two separate internal gaps and two complete neighbors")


def signed_broad_contact(t):
    side = MaterialBackgroundSide.RIGHT if t.polarity < 0 else MaterialBackgroundSide.LEFT
    return (t.native_broad_luma and t.background_side == side
            and t.polarity*(t.right_texture_mean-t.left_texture_mean) > 0
            and t.polarity*(t.right_tone_mean-t.left_tone_mean) > 0
            and t.window_scales_mm == (SPEC.local_window_mm, SPEC.broad_material_window_mm))


def _supported_rays(rays, domain):
    ordered = sorted(rays)
    ordinals = [rays[t][0].trace_ordinal for t in ordered]
    return (independent_spatial_support_count(domain, ordered) == SPATIAL_SUPPORT_REGION_COUNT
            and all(s.trace_ordinal == ordinal for t, ordinal in zip(ordered, ordinals, strict=True)
                    for s in rays[t])
            and all(1 <= b-a <= 1+SPEC.maximum_missing_lattice_steps for a, b in zip(ordinals, ordinals[1:])))


def _contact_rays(samples, high, cross, local, *, continuous_pair=False):
    """Check opposite signed transitions and keep every registered peak on each side."""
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
    domain = (cross.minimum, cross.maximum)

    own, other = (left, right) if high else (right, left)
    if not _supported_rays(own, domain) or independent_spatial_support_count(domain, pairs) < 2:
        return None
    if continuous_pair:
        # A bracket needs both flanks at every shared station, over all three
        # regions. Do not bridge failed tests with a line through other rows.
        if (not _supported_rays(other, domain) or len(pairs) != len(left.keys() & right.keys())
                or independent_spatial_support_count(domain, pairs) != SPATIAL_SUPPORT_REGION_COUNT
                or any(len({v.trace_ordinal for v in (*left[t], *right[t])}) != 1 for t in pairs)):
            return None
    return own, other, sorted(pairs)


def aperture_contacts(samples, bounds, neighbors, cross, width, scale):
    """Check both photo faces on the same rays, with a separate test across each gap.

    A bound only identifies the registered slot to check. Never intersect
    a peak with it or choose the most convenient peak on a trace.
    """
    faces, groups, limits = [], [], []
    gap = SPEC.transition_gap_px(scale)
    slope = math.tan(math.radians(SPEC.maximum_measurable_line_angle_degrees))
    for high, (bound, neighbor) in enumerate(zip(bounds, neighbors, strict=True)):
        sign = -1 if high else 1
        rays, selected = {}, []
        for t in samples:
            if not cross.contains(t.trace_coordinate_px) or not signed_broad_contact(t):
                continue
            span = bound if t.polarity == sign else neighbor
            peak = t.physical_position_interval_px
            if span is None or peak.maximum < span.minimum or peak.minimum > span.maximum:
                continue
            selected.append(t)
            if t.polarity == sign:
                rays.setdefault(t.trace_coordinate_px, []).append(t)
        if len({t.query_id for t in selected}) != 1:
            return None
        if neighbor is not None:
            if _contact_rays(selected, high, cross, SPEC.local_window_px(scale), continuous_pair=True) is None:
                return None
        elif not _supported_rays(rays, (cross.minimum, cross.maximum)):
            return None
        ordered = sorted(rays)
        reach = max(ordered[0]-cross.minimum, cross.maximum-ordered[-1],
                    max(b-a for a, b in zip(ordered, ordered[1:]))/2)
        guard = gap + math.ceil(reach*slope)
        peaks = [t.physical_position_interval_px for group in rays.values() for t in group]
        limits.append(FiniteInterval(min(bound.minimum-gap, min(p.minimum for p in peaks)-guard),
                                     max(bound.maximum+gap, max(p.maximum for p in peaks)+guard)))
        groups.append(tuple(t.transition_id for t in selected))
        faces.append(rays)
    low, high = faces
    shared = sorted(low.keys() & high.keys())
    ids = groups[0]+groups[1]
    if (len(set(ids)) != len(ids) or limits[0].maximum >= limits[1].minimum
            or independent_spatial_support_count((cross.minimum, cross.maximum), shared) != SPATIAL_SUPPORT_REGION_COUNT):
        return None
    # A curved face need not fit a single straight line. A common aperture
    # width must still be possible across *all* paired stations.
    minimum, maximum = width.minimum, width.maximum
    for x in shared:
        a = [t.physical_position_interval_px for t in low[x]]
        b = [t.physical_position_interval_px for t in high[x]]
        minimum = max(minimum, min(p.minimum for p in b)-max(p.maximum for p in a))
        maximum = min(maximum, max(p.maximum for p in b)-min(p.minimum for p in a))
    if minimum > maximum:
        return None
    return tuple(limits), tuple(groups)


def _contacts(samples, high, cross, local):
    witness = _contact_rays(samples, high, cross, local)
    return None if witness is None else _fit_contact(witness[0], cross)


def registered_separator_contacts(samples, bounds, projections, cross, local):
    """Check both faces of an already bound separator at the original trace positions."""
    selected = []
    rays = {}
    for t in samples:
        side = int(t.polarity > 0)
        span, interval = bounds[side], t.physical_position_interval_px
        trace = t.trace_coordinate_px
        if (span.minimum > interval.maximum or interval.minimum > span.maximum
                or not cross.contains(trace) or not signed_broad_contact(t)):
            continue
        if trace not in rays:
            rays[trace] = projections(trace)
        face = rays[trace][side]
        if face.minimum <= interval.maximum and interval.minimum <= face.maximum:
            selected.append(t)
    if _contact_rays(selected, True, cross, local, continuous_pair=True) is None:
        return ()
    return tuple(selected)


def _fit_contact(rays, cross):
    # The union hull at each transverse coordinate preserves all aliases.
    # Use every measured transverse coordinate; no inlier or peak selection.
    intervals = tuple((t, FiniteInterval(min(v.physical_position_interval_px.minimum for v in rays[t]),
                                         max(v.physical_position_interval_px.maximum for v in rays[t])))
                      for t in sorted(rays))
    slope = math.tan(math.radians(SPEC.maximum_measurable_line_angle_degrees))
    region = physical_line_region_in_slopes(intervals, FiniteInterval(-slope, slope), cross.center)
    if region is None:
        return None
    bounds = (*(v for _, v in intervals), region.project(cross.minimum), region.project(cross.maximum))
    return region.project(cross.center), FiniteInterval(min(v.minimum for v in bounds), max(v.maximum for v in bounds))


def contact_samples(fit, index, left, right, cross, source):
    # The template limits the search, never the resulting contact fit.
    reach = fit.template.pitch_px.maximum - fit.template.frame_width_px.minimum
    if reach <= 0:
        return ()

    def matches(t):
        edge = left if t.polarity < 0 else right
        interval, physical = edge.full_position_interval_px, t.physical_position_interval_px
        return (cross.contains(t.trace_coordinate_px)
                and abs(t.canonical_coordinate_px-edge.canonical_position_px) <= reach
                and interval.minimum <= physical.maximum and physical.minimum <= interval.maximum
                and signed_broad_contact(t))
    return tuple(t for t in source(index, left, right, reach) if matches(t))


def stock_corridor(samples, high, cross, peer, scale, *, fit_center):
    """Bound a possibly curved face against the measured neighbor, without fitting a new edge."""
    local = SPEC.local_window_px(scale)
    # The neighbor has an independent line. Require both signed transitions
    # and the dark strip between them on every shared ray.
    witness = _contact_rays(samples, high, cross, local, continuous_pair=True)
    if witness is None:
        return None
    rays, opposite, common = witness
    adjacent = _fit_contact(opposite, cross)
    if adjacent is None or adjacent[1].minimum > peer.maximum or adjacent[1].maximum < peer.minimum:
        return None
    ordinals = [rays[t][0].trace_ordinal for t in common]
    if any(b-a > 1+SPEC.maximum_missing_lattice_steps for a, b in zip(ordinals, ordinals[1:])):
        return None
    distance = max(common[0]-cross.minimum, cross.maximum-common[-1],
                   max(b-a for a, b in zip(common, common[1:]))/2)
    drift = math.ceil(distance*math.tan(math.radians(SPEC.maximum_measurable_line_angle_degrees)))
    guard = drift+SPEC.transition_gap_px(scale)
    # Include every same-side peak, also unmatched ones. The worst two
    # flanks must still leave a full local kernel of film between them.
    intervals = tuple(t.physical_position_interval_px for group in rays.values() for t in group)
    low, upper = min(v.minimum for v in intervals)-guard, max(v.maximum for v in intervals)+guard
    boundary = (min(peer.minimum, adjacent[1].minimum)-guard if high
                else max(peer.maximum, adjacent[1].maximum)+guard)
    face = _fit_contact(rays, cross) if fit_center else None
    if fit_center and face is None:
        return None
    if face is not None:
        low, upper = min(low, face[1].minimum), max(upper, face[1].maximum)
    if (upper+local > boundary if high else boundary+local > low):
        return None
    return FiniteInterval(low, upper), None if face is None else face[0]


def displaced_stock(samples, high, cross, peer, limit, scale):
    """Test a registered separation beyond a predicted face, without relocating that face.

    The anchored neighbor fixes the outside of the search. Look all the
    way from it to the physical search limit, including peaks outside the
    estimated position. Even a weak intervening peak can veto clearance.
    """
    lo, hi = (limit, peer.maximum) if high else (peer.minimum, limit)
    selected, unresolved = [], []
    for t in samples:
        v = t.physical_position_interval_px
        if not cross.contains(t.trace_coordinate_px) or v.maximum < lo or v.minimum > hi:
            continue
        adjacent = t.polarity == (1 if high else -1)
        on_peer = v.maximum >= peer.minimum and v.minimum <= peer.maximum
        if signed_broad_contact(t) and (not adjacent or on_peer):
            selected.append(t)
        elif not (adjacent and on_peer):
            unresolved.append(v)
    result = stock_corridor(selected, high, cross, peer, scale, fit_center=False)
    if result is None:
        return None
    flank, _ = result
    if any((v.maximum >= flank.maximum if high else v.minimum <= flank.minimum) for v in unresolved):
        return None
    return flank, tuple(t.transition_id for t in selected)


def sequence_edge_identity(edge):
    # Cross members can have different display-line reference traces. The
    # original evidence and its own reference trace must still agree in full.
    return (edge.role, edge.position_source, edge.position_observation_ids, edge.canonical_position_px,
            edge.full_position_interval_px, edge.named_position_inference, edge.line_evidence)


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

    identity = sequence_edge_identity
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
    left, right = (own, peer) if high else (peer, own)
    samples = contact_samples(fit, index, left, right, cross, source)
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
    polarity = lane.sequence_polarity_views
    if (polarity is None or polarity.source is None
            or polarity.source.measurements != lane.phase_input.sequence_measurement_sets):
        return None
    return contacts_from_measurements(polarity.source.measurements)


@dataclass(frozen=True, slots=True)
class RegisteredContacts:
    measurements: tuple[PhotoBoundaryMeasurementSet, ...]

    def across(self, cross):
        """Keep weak peaks and full physical intervals, including off-centre peaks."""
        for batch in self.measurements:
            for t in batch.broad_material_transitions:
                if cross.contains(t.trace_coordinate_px):
                    yield t

    def __call__(self, index, left, right, reach):
        """Read only registered metadata from queries that reach either end."""
        lo = min(left.canonical_position_px, right.canonical_position_px)-reach
        hi = max(left.canonical_position_px, right.canonical_position_px)+reach
        for batch in self.measurements:
            if not any(r.minimum <= hi and r.maximum >= lo for r in batch.query.search_intervals_px):
                continue
            for t in batch.broad_material_transitions:
                if lo <= t.canonical_coordinate_px <= hi:
                    yield t


def contacts_from_measurements(measurements):
    return RegisteredContacts(measurements)
