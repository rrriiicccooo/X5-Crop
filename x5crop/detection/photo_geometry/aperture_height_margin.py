"""Use two independently sampled photo apertures to spend optional cross-axis space."""

from dataclasses import dataclass, replace
import math

from ...domain import FiniteInterval
from .model import (
    BoundaryAxis, BoundaryRole, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC,
    SPATIAL_SUPPORT_REGION_COUNT, independent_spatial_support_count,
)
from .output_model import CommonOutputFootprint, OutputBoundaryUse, fixed_output_coverage
from .template_cross_model import (
    CrossEvidence, CrossHeightProjectionBasis, CrossLineProjectionBasis, CrossPairSupportMode,
)


def _span(points, axis):
    values = tuple(p[axis] for p in points)
    return FiniteInterval(min(values), max(values))


def _common(a, b):
    low, high = max(a.minimum, b.minimum), min(a.maximum, b.maximum)
    return FiniteInterval(low, high) if low <= high else None


def _independent_length(w):
    """Only a direct pair measured on the full original height can coexist with H."""
    from .measured_transport import MeasuredTransportPair, PairedWidthMargin

    pair = w.measured_transport
    if isinstance(pair, PairedWidthMargin):
        return pair.covers(w, 0.)
    return (pair is None or isinstance(pair, MeasuredTransportPair)
            and pair.contact is None and pair.exterior is None and pair.bracket is None
            and not pair.corroborating_ordinals and not pair.guarded_contacts
            and pair.covers(w, 0.))


@dataclass(frozen=True, slots=True)
class ApertureHeightMargin:
    """A second photo can confirm H, never set this photo's centre or protection."""
    original_normal_px: FiniteInterval
    protected_normal_px: FiniteInterval
    member_ids: tuple[str, ...]
    peer_ordinal: int
    common_height_px: FiniteInterval
    maximum_height_px: float
    original_length_guard_px: FiniteInterval | None = None

    def trim(self):
        outer, keep = self.original_normal_px, self.protected_normal_px
        return math.floor(min(keep.minimum-outer.minimum, outer.maximum-keep.maximum,
                              (outer.width-self.maximum_height_px)/2))

    def covers(self, w):
        axis = int(w.width_axis == BoundaryAxis.X)
        normal = _span(w.required_source_footprint, axis)
        mandatory = _span(w.mandatory_source_footprint, axis)
        origin = self.original_normal_px
        count = self.trim()
        return (count > 0 and normal.minimum == origin.minimum+count and normal.maximum == origin.maximum-count
                and self.protected_normal_px.minimum <= mandatory.minimum <= mandatory.maximum
                <= self.protected_normal_px.maximum
                and self.member_ids == tuple(b.geometry_id for b in w.member_budgets)
                and type(self.peer_ordinal) is int and 0 < self.peer_ordinal != w.lane_ordinal
                and self.common_height_px.minimum > 0
                and max(self.common_height_px.maximum, w.fixed_size.frame_height_px) <= self.maximum_height_px
                <= normal.width == w.joint_spans_px[1]
                and w.required_source_footprint == w.requested_source_footprint
                and not w.saturation_facts and w.guard.cross is None
                and self.original_length_guard_px == w.guard.length
                and w.guard.covered(w.required_source_footprint, w.width_axis)
                and w.terminal_pair is None and _independent_length(w) and w.veto_position_basis is None
                and w.field_source_footprint is None and w.raster_source_footprint is None
                and w.prior_strip_normal_px is None and w.paired_rail_trim_px is None)


@dataclass(frozen=True, slots=True)
class _Aperture:
    stations: FiniteInterval
    height: FiniteInterval
    maximum: float
    protected: FiniteInterval


def _station_padding(paired, length, gap):
    """Bound every point up to the next midpoint, including the two outer ends."""
    slope = math.tan(math.radians(SPEC.maximum_measurable_line_angle_degrees))
    pads = {}
    for i, t in enumerate(paired):
        left = (t-paired[i-1])/2 if i else t-length.minimum
        right = (paired[i+1]-t)/2 if i+1 < len(paired) else length.maximum-t
        pads[t] = gap + math.ceil(max(left, right)*slope)
    return pads


def _face_pair(placement, length, interior, maximum):
    from .template_photo_frame_height import frame_binding_projection

    fit = placement.cross_fit
    if (not fit.direct_pair or fit.boundary_use != OutputBoundaryUse.APERTURE_PAIR
            or fit.pair_support_mode != CrossPairSupportMode.SHARED_TRACES
            or fit.height_projection_basis != CrossHeightProjectionBasis.COMPLETE_PHYSICAL_INTERVAL
            or fit.line_projection_basis != CrossLineProjectionBasis.COMPLETE_PHYSICAL_DIRECTION
            or len(fit.direct_bindings) != 2 or placement.native_support_protections
            or placement.native_support_connections):
        return None
    top, bottom = fit.direct_bindings
    if top.role == BoundaryRole.BOTTOM:
        top, bottom = bottom, top
    if ((top.role, bottom.role) != (BoundaryRole.TOP, BoundaryRole.BOTTOM)
            or top.observation_id == bottom.observation_id
            or any(b.evidence != CrossEvidence.DIRECT or not b.role_authorized
                   or b.physical_line_region is None or b.full_direction_interval_degrees is None
                   or b.conditional_family_ids or b.coarse_native_constraint or b.native_continuity_constraint
                   or not b.trace_position_intervals_px for b in (top, bottom))):
        return None

    def raw(b):
        return {trace: interval for trace, interval in zip(
            b.trace_coordinates_px, b.trace_position_intervals_px, strict=True) if length.contains(trace)}

    first, last = raw(top), raw(bottom)
    source = placement.source_scan_geometry
    radius = SPEC.local_window_px(source.scale_authority.width_axis_px_per_mm.maximum)
    paired = [t for t in first if t in last and interior.minimum <= t-radius and t+radius <= interior.maximum]
    if independent_spatial_support_count((interior.minimum, interior.maximum), paired) != SPATIAL_SUPPORT_REGION_COUNT:
        return None
    height = source.height_state.extent_projection_px()
    maximum = max(maximum, height.maximum)
    for t in paired:
        # Corresponding rays constrain the same height. No intercept or
        # straight-line fit is allowed to replace their original intervals.
        if first[t].maximum >= last[t].minimum:
            return None
        height = _common(height, FiniteInterval(last[t].minimum-first[t].maximum, last[t].maximum-first[t].minimum))
        if height is None:
            return None

    # Only paired interior stations divide the window. All other raw traces
    # retain the largest allowance, even when close to a paired station.
    gap = SPEC.transition_gap_px(source.scale_authority.height_axis_px_per_mm.maximum)
    pads = _station_padding(paired, length, gap)
    largest = max(pads.values())
    low, high = (frame_binding_projection(b, fit.lane_reference_trace_px, length) for b in (top, bottom))
    if low.maximum >= high.minimum:
        return None
    protection = FiniteInterval(min(low.minimum-gap, min(v.minimum-pads.get(t, largest) for t, v in first.items())),
                                max(high.maximum+gap, max(v.maximum+pads.get(t, largest) for t, v in last.items())))
    return _Aperture(FiniteInterval(paired[0]-radius, paired[-1]+radius), height, maximum, protection)


def _interior(frame, direction, normal):
    """Only use stations inside the original slot, including the tilted ends."""
    from .template_output import _sequence_line_extent

    start, end = (frame.start, frame.end)[::direction]
    left = _sequence_line_extent(start, normal, None)[0] or start.full_position_interval_px
    right = _sequence_line_extent(end, normal, None)[0] or end.full_position_interval_px
    a = max(left.maximum, start.full_position_interval_px.maximum)
    b = min(right.minimum, end.full_position_interval_px.minimum)
    return FiniteInterval(a, b) if a < b else None


def _slot(row, w, placements, maximum):
    if (w.geometry_id != row.geometry_id or w.mandatory_source_footprint != row.mandatory_source_footprint
            or w.saturation_facts or w.guard.cross or w.veto_position_basis
            or not w.guard.covered(w.required_source_footprint, w.width_axis)
            or w.raster_source_footprint or w.field_source_footprint or w.prior_strip_normal_px
            or w.requested_source_footprint != w.required_source_footprint):
        return None
    members = row.members if isinstance(row, CommonOutputFootprint) else (row,)
    axis = int(w.width_axis == BoundaryAxis.Y)
    length = _span(w.required_source_footprint, axis)
    # Neither axis may use the other's reduction to discard observations.
    if w.measured_transport is not None and _independent_length(w):
        length = w.measured_transport.original_span_px
    normal = _span(w.required_source_footprint, 1-axis)
    interior = length
    if (not members or len(members) != len(placements)
            or tuple(m.geometry_id for m in members) != tuple(b.geometry_id for b in w.member_budgets)):
        return None
    for m, p in zip(members, placements, strict=True):
        if (m.envelope.placement_id != p.placement_id or m.envelope.lane_ordinal != w.lane_ordinal
                or m.width_axis != w.width_axis or m.sequence_direction != w.sequence_direction
                or m.source_extent != w.source_extent or m.lane_id != w.lane_id
                or m.compartment_window or m.native_compartment_protection or m.raster_axis_long_start_px
                or m.sampling_authority_box != w.sampling_authority_box):
            return None
        frame = p.frames[w.lane_ordinal-1]
        scope = p.photo_frame_measurement_scope
        if frame.lane_ordinal != w.lane_ordinal or (scope and scope.domain.frame_ordinal != frame.lane_ordinal):
            return None
        span = _interior(frame, w.sequence_direction, normal)
        interior = _common(interior, span) if span else None
        if interior is None:
            return None
    mandatory = _span(row.mandatory_source_footprint, 1-axis)
    gap = SPEC.transition_gap_px(placements[0].source_scan_geometry.scale_authority.height_axis_px_per_mm.maximum)
    low, high = mandatory.minimum-gap, mandatory.maximum+gap
    start, end = length.maximum, length.minimum
    height = None
    for p, m in zip(placements, members, strict=True):
        face = _face_pair(p, length, interior, maximum)
        if face is None:
            return None
        height = face.height if height is None else _common(height, face.height)
        if height is None:
            return None
        maximum = max(maximum, face.maximum)
        start, end = min(start, face.stations.minimum), max(end, face.stations.maximum)
        feasible = _span(m.envelope.feasible_source_footprint, 1-axis)
        low = min(low, face.protected.minimum, feasible.minimum-gap)
        high = max(high, face.protected.maximum, feasible.maximum+gap)
    return _Aperture(FiniteInterval(start, end), height, maximum, FiniteInterval(low, high))


def _reduce(row, w, proof):
    trim = proof.trim()
    if trim <= 0:
        return w
    axis = int(w.width_axis == BoundaryAxis.X)
    start = proof.original_normal_px.minimum
    requested = tuple(tuple(x if j != axis else x+trim if x == start else x-trim
                            for j, x in enumerate(point)) for point in w.requested_source_footprint)
    members = row.members if isinstance(row, CommonOutputFootprint) else (row,)
    budgets = tuple(fixed_output_coverage(m, requested=requested) for m in members)
    trial = replace(w, requested_source_footprint=requested, required_source_footprint=requested,
                    joint_spans_px=(w.joint_spans_px[0], _span(requested, axis).width),
                    coverage=budgets[0] if row is members[0] else fixed_output_coverage(row, requested=requested),
                    member_budgets=budgets, aperture_height=proof)
    return trial if trial.supported else w


def _unobserved_reserve(binding, length, gap, *, partial=False):
    """A measured interval can veto a reduction without supplying a new local edge."""
    traces = binding.trace_coordinates_px
    angles = binding.full_direction_interval_degrees
    if (binding.evidence != CrossEvidence.DIRECT or not binding.has_aperture_role_authority
            or not traces or angles is None or binding.native_continuity_constraint or binding.coarse_native_constraint
            or not (partial or max(traces) < length.minimum or min(traces) > length.maximum)):
        return None
    slopes = tuple(math.tan(math.radians(v)) for v in (angles.minimum, angles.maximum))
    low = binding.role == BoundaryRole.TOP
    outward = min if low else max
    return outward((position.minimum if low else position.maximum) + slope * (x - trace)
                   for trace, position in zip(traces, binding.trace_position_intervals_px, strict=True)
                   for x in (length.minimum, length.maximum) for slope in slopes) + (-gap if low else gap)


def _reserve_extrapolated_sides(owner, plan):
    """Carry observed runout into the already allocated side, without adding crop authority."""
    fit = owner.cross_fit
    if (not fit.direct_pair or fit.boundary_use != OutputBoundaryUse.APERTURE_PAIR
            or fit.line_projection_basis != CrossLineProjectionBasis.COMPLETE_PHYSICAL_DIRECTION
            or owner.native_support_protections or owner.native_support_connections):
        return plan
    scale = owner.source_scan_geometry.scale_authority.height_axis_px_per_mm.maximum
    return _reserve_runout(plan, fit.direct_bindings, scale)


def reserve_phase_runout(proof, plan):
    """Partial traces cannot certify either extrapolation or the gaps between stations."""
    bindings = []
    scale = 0.
    for member in proof.members:
        if member.physical_refutation is not None:
            continue
        p = member.placement
        fit = p.cross_fit
        if (fit.boundary_use == OutputBoundaryUse.APERTURE_PAIR
                and fit.line_projection_basis == CrossLineProjectionBasis.COMPLETE_PHYSICAL_DIRECTION):
            scale = max(scale, p.source_scan_geometry.scale_authority.height_axis_px_per_mm.maximum)
            bindings.extend(b for b in fit.direct_bindings
                            if not b.source_spanning_continuous and b.physical_line_region is None)
    if not bindings:
        return plan
    return _reserve_runout(plan, bindings, scale, partial=True)


def _reserve_runout(plan, bindings, scale, *, partial=False):
    axis = int(plan.windows[0].width_axis == BoundaryAxis.Y)
    gap = SPEC.transition_gap_px(scale)
    windows = list(plan.windows)
    for i, w in enumerate(plan.windows):
        if (w.saturation_facts or w.guard.cross or w.measured_transport
                or w.raster_source_footprint or w.field_source_footprint or w.prior_strip_normal_px
                or w.veto_position_basis or w.requested_source_footprint != w.required_source_footprint):
            continue
        length = _span(w.required_source_footprint, axis)
        available = _span(w.required_source_footprint, 1-axis)
        original = _span(w.mandatory_source_footprint, 1-axis)
        if original == available:
            continue
        low, high = original.minimum, original.maximum
        for binding in bindings:
            limit = _unobserved_reserve(binding, length, gap, partial=partial)
            if limit is None:
                continue
            # Uncertainty beyond the available reserve locks this whole side.
            # Never clip or replace any original measured requirement.
            if binding.role == BoundaryRole.TOP:
                low = min(low, max(available.minimum, limit))
            elif binding.role == BoundaryRole.BOTTOM:
                high = max(high, min(available.maximum, limit))
        if low < original.minimum or high > original.maximum:
            windows[i] = replace(w, guard=w.guard.include(cross=FiniteInterval(low, high)))
    return plan.from_windows(plan.inferred_cycle_px, tuple(windows))


def measured_height_windows(owner, rows, plan):
    """Replay already registered heights once per member. No new placement or pixel query."""
    from .template_common_output import CommonHOutput
    from .template_placement import FormatPlacement

    if (plan is None or plan.inferred_cycle_px or len(rows) < 2 or len(rows) != len(plan.windows)
            or not isinstance(owner, (CommonHOutput, FormatPlacement)) or not plan.supported
            or len(rows) != owner.output_slot_count
            or any(w.aperture_height is not None or w.lane_id != owner.lane_id or w.lane_ordinal != i
                   or w.source_extent != rows[0].source_extent or w.width_axis != rows[0].width_axis
                   or w.fixed_size != rows[0].fixed_size or w.sequence_direction != rows[0].sequence_direction
                   for i, w in enumerate(plan.windows, 1))):
        return plan
    maximum = rows[0].fixed_size.frame_height_px
    exterior = set()
    if isinstance(owner, CommonHOutput):
        if (owner.photo_frame_cross is None or not owner.budget_supported
                or len(owner.frame_member_indices) != len(rows)):
            return plan
        stage = owner.exterior_cross_stage
        if stage is not None:
            # Corrected slots neither grant nor consume independent H clearance.
            exterior.update(stage.applied_frame_ordinals)
            exterior.update(stage.reused_carrier_frame_ordinals)
        groups = [tuple(owner.placements[i] for i in indices) for indices in owner.frame_member_indices]
        if owner.native_photo_output_size_proof is not None:
            maximum = max(maximum, owner.native_photo_output_size_proof.height_hull_px.maximum)
    else:
        plan = _reserve_extrapolated_sides(owner, plan)
        groups = [(owner,)]*len(rows)
    pairs = [None if w.lane_ordinal in exterior else _slot(row, w, ps, maximum)
             for row, w, ps in zip(rows, plan.windows, groups, strict=True)]
    return _confirmed_windows(rows, plan, pairs)


def _confirmed_windows(rows, plan, pairs):
    # Every usable measurement must agree before picking an independent
    # witness. The intersection is a check only. Never spend its narrower H.
    valid = [(i, pair) for i, pair in enumerate(pairs) if pair is not None]
    if len(valid) < 2:
        return plan
    height = valid[0][1].height
    for _, pair in valid[1:]:
        height = _common(height, pair.height)
        if height is None:
            return plan
    low = min(valid, key=lambda item: item[1].stations.maximum)
    high = max(valid, key=lambda item: item[1].stations.minimum)
    revised = list(plan.windows)
    for i, (w, own) in enumerate(zip(plan.windows, pairs, strict=True)):
        if own is None or w.terminal_pair or not _independent_length(w):
            continue
        for j, peer in (low, high):
            if _common(own.stations, peer.stations) is not None:
                continue
            proof = ApertureHeightMargin(_span(w.required_source_footprint, int(w.width_axis == BoundaryAxis.X)),
                own.protected, tuple(b.geometry_id for b in w.member_budgets), plan.windows[j].lane_ordinal,
                height, own.maximum, original_length_guard_px=w.guard.length)
            revised[i] = _reduce(rows[i], w, proof)
            break
    if all(a is b for a, b in zip(revised, plan.windows, strict=True)):
        return plan
    return plan.from_windows(0., tuple(revised))
