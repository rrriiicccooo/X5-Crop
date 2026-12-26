"""Balance a photograph within its own registered transport constraints.

A supported proposal keeps its original cycle. Before the final content check,
registered ends may locate their own photograph. An inferred end needs
separate source corroboration and retains its full aperture envelope.
"""

from dataclasses import dataclass, replace

from ...domain import EvidenceState, FiniteInterval, ObservationId
from .inferred_contact import (
    InferredContact, TransportBracket, confirm_inferred_end, contact_samples, stock_corridor,
)
from .model import BoundaryAxis, BoundaryRole, PositionSource
from .native_terminal_stock_protection import TerminalStockProtection, terminal_stock_protections
from .output_model import SequenceProjectionConstraintBasis, fixed_output_coverage, visible_mandatory_footprint
from .template_model import SeparatorRelation, SequenceBindingUse, SourceFrameWidthAuthorityBasis
from .template_photo_support import full_line_projection, native_sequence_projection


@dataclass(frozen=True, slots=True)
class MeasuredTransportPair:
    start_id: ObservationId | None
    end_id: ObservationId | None
    start_px: FiniteInterval
    end_px: FiniteInterval
    member_ids: tuple[str, ...]
    cycle_px: float
    original_span_px: FiniteInterval
    start_fit_px: FiniteInterval
    end_fit_px: FiniteInterval
    contact: InferredContact | None = None
    exterior: TerminalStockProtection | None = None
    corroborating_ordinals: tuple[int, ...] = ()
    bracket: TransportBracket | None = None
    guarded_contacts: tuple[tuple[ObservationId, ...], ...] = ()

    def protected_span(self, window):
        k = int(window.width_axis == BoundaryAxis.Y)
        polygon = visible_mandatory_footprint(window.mandatory_source_footprint, window.source_extent)
        own = _span(polygon, k)
        return FiniteInterval(min(own.minimum, self.start_px.minimum, self.end_px.minimum),
                              max(own.maximum, self.start_px.maximum, self.end_px.maximum))

    def balanced_span(self, window, target):
        """Reduce the wider side only when both independent centre predictions agree."""
        original = self.original_span_px
        protected = self.protected_span(window)
        low, high = protected.minimum, protected.maximum
        if not original.minimum <= low < high <= original.maximum:
            return None
        left, right = original.minimum, original.maximum
        if self.cycle_px and self.contact is None and self.bracket is None:
            # First isolate the portion needed by this measured slot, keeping
            # the centre wherever protection permits. No second image crop.
            width = max(target, protected.width)
            if width >= min(original.width, self.cycle_px):
                return None
            left = min(low, max(left, high-width, original.center-width/2))
            right = min(right, max(high, left+width))
        first, last = (self.start_fit_px, self.end_fit_px)[::window.sequence_direction]
        physical = window.fixed_size.frame_width_px
        # Twice the centre predicted from each end using the shared aperture.
        # Their hull also contains every midpoint of the two fitted ends.
        lower = min(2*first.minimum+physical, 2*last.minimum-physical)
        upper = max(2*first.maximum+physical, 2*last.maximum-physical)
        if self.bracket is not None:
            # With one anchor, reduce a known imbalance first. With two
            # inferred ends the strip gives clearance, not a new centre.
            minimum = max(target, self.bracket.peer_width_px.maximum, physical)
            if right-left <= minimum:
                return None
            if self.start_id is not None or self.end_id is not None:
                if left+right < lower:
                    left = min(low, lower-right, right-minimum)
                elif left+right > upper:
                    right = max(high, upper-left, left+minimum)
            trim = max(0., min(low-left, right-high, (right-left-minimum)/2))
            return FiniteInterval(left+trim, right-trim)
        minimum = physical
        if self.exterior is not None:
            # Only when the verified exterior is still the wider side,
            # do not spend optional raster padding on the opposite end.
            # Both measured projections and the full physical width remain.
            if protected.width >= physical:
                if self.exterior.increasing and low + high > upper:
                    left = low
                elif not self.exterior.increasing and low + high < lower:
                    right = high
        if self.contact is not None:
            # Never cut on the directly observed side of a one-ended
            # inference. The original raster target is also a lower bound.
            minimum = max(physical, target)
            if not (left+right > upper if self.contact.high else left+right < lower):
                return None
        if left+right < lower:
            left = min(low, lower-right, right-minimum)
        elif left+right > upper:
            right = max(high, upper-left, left+minimum)
        if right-left < minimum or left < original.minimum or right > original.maximum:
            return None
        return FiniteInterval(left, right)

    def covers(self, window, cycle):
        if self.guarded_contacts:
            if (cycle or self.bracket is not None or self.contact is not None or self.exterior is not None
                    or self.corroborating_ordinals or len(self.guarded_contacts) != 2
                    or not all(self.guarded_contacts) or window.lane_ordinal < 2
                    or not set(self.guarded_contacts[0]).isdisjoint(self.guarded_contacts[1])
                    or tuple(group[0] for group in self.guarded_contacts) != (self.start_id, self.end_id)):
                return False
        if self.corroborating_ordinals and (not cycle or self.contact is not None or self.exterior is not None
                or len(self.corroborating_ordinals) != 2 or window.lane_ordinal in self.corroborating_ordinals
                or not 0 < self.corroborating_ordinals[0] < self.corroborating_ordinals[1]):
            return False
        a, b = (self.start_px, self.end_px)[::window.sequence_direction]
        k = int(window.width_axis == BoundaryAxis.Y)
        length = _span(window.required_source_footprint, k)
        absent = tuple(x is None for x in (self.start_id, self.end_id))[::window.sequence_direction]
        if self.exterior is not None:
            end = self.exterior.role == BoundaryRole.END
            verified = (self.exterior.interface_stock_limit_px is not None
                        or cycle and self.exterior.full_width_stock_limit_px is not None)
            if (not verified or any(absent)
                    or self.exterior.inner_edge_id != (self.end_id if end else self.start_id)
                    or self.exterior.direction != window.sequence_direction
                    or self.exterior.lane_id != window.lane_id or self.exterior.width_axis != window.width_axis):
                return False
        if self.bracket is not None:
            if (not cycle or not any(absent) or self.exterior is not None or self.contact is not None
                    or self.corroborating_ordinals or window.lane_ordinal < 2
                    or self.start_id in self.bracket.neighbor_ids or self.end_id in self.bracket.neighbor_ids):
                return False
        elif self.contact is None:
            if any(absent):
                return False
        elif (not cycle or absent != (not self.contact.high, self.contact.high)
              or not self.contact.samples):
            return False
        return (self.cycle_px == cycle and (self.start_id != self.end_id or self.bracket is not None)
                and self.member_ids == tuple(member.geometry_id for member in window.member_budgets)
                and length.width == window.joint_spans_px[0]
                and length.minimum <= a.minimum <= a.maximum < b.minimum <= b.maximum <= length.maximum
                and window.fixed_size.frame_width_px <= window.joint_spans_px[0] < self.original_span_px.width
                and (cycle == 0 or window.joint_spans_px[0] < cycle)
                and self.original_span_px.minimum <= length.minimum < length.maximum <= self.original_span_px.maximum
                and window.requested_source_footprint == window.required_source_footprint
                and window.guard.length is None and window.guard.cross is None
                and not window.saturation_facts and window.terminal_pair is None
                and window.raster_source_footprint is None and window.veto_position_basis is None)


def _span(polygon, k):
    return FiniteInterval(min(p[k] for p in polygon), max(p[k] for p in polygon))


def _independent_groups(bindings):
    if not bindings or any(b is None
            or b.line_evidence is None or b.line_evidence.physical_line_region is None
            or b.line_evidence.physical_position_offset_px != FiniteInterval.exact(0.)
            or b.line_evidence.sequence_connection_constraint is not None for b in bindings):
        return set()
    groups = tuple({b.observation_id, b.evidence_group_id, b.binding_support_id,
                    *b.correlated_binding_group_ids} for b in bindings)
    return set().union(*groups) if len(groups) == 1 or groups[0].isdisjoint(groups[1]) else set()


def _corroborating_ordinals(fit, index, placements):
    """A local pair may locate its own frame only if already qualified for physical W."""
    width = fit.frame_width_inference
    if (width is None or width.state != EvidenceState.SUPPORTED
            or width.authority_basis != SourceFrameWidthAuthorityBasis.INDEPENDENT_COMPLETE_FRAMES
            or index+1 not in width.supporting_frame_ordinals
            or any(p.sequence_fit.frame_width_inference != width or p.sequence_fit.role_bindings != fit.role_bindings
                   for p in placements)):
        return ()
    ids = set(width.observation_ids)

    def groups(ordinal):
        j = 2*(ordinal-1)
        pair = fit.role_bindings[j:j+2]
        if len(pair) != 2 or any(b is None or b.observation_id not in ids for b in pair):
            return set()
        return _independent_groups(pair)

    # Keep a disjoint pair of other complete frames. In particular two
    # sides of one separator cannot corroborate each other.
    used = groups(index+1)
    if not used:
        return ()
    peers = []
    for ordinal in width.supporting_frame_ordinals:
        observed = groups(ordinal)
        if observed and used.isdisjoint(observed):
            used.update(observed)
            peers.append(ordinal)
            if len(peers) == 2:
                return tuple(peers)
    return ()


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
        if binding is None:
            if edge.role != role or edge.position_source != PositionSource.INFERRED_SEQUENCE:
                return False
            continue
        if (edge.role != role or edge.position_source != PositionSource.OBSERVED_TRANSITION
                or edge.position_observation_ids != (binding.observation_id,)
                or edge.line_evidence != binding.line_evidence
                or edge.canonical_position_px != binding.canonical_position_px
                or edge.full_position_interval_px != binding.full_position_interval_px):
            return False
    return True


def _peer_width(fit, index, direct):
    """Recompute both complete neighboring widths without the target photo."""
    width = fit.frame_width_inference
    if (width is None or width.state != EvidenceState.SUPPORTED
            or width.authority_basis not in (SourceFrameWidthAuthorityBasis.INDEPENDENT_COMPLETE_FRAMES,
                                              SourceFrameWidthAuthorityBasis.RECONCILED_DIRECT_CONSTRAINTS)
            or not {index, index+2}.issubset(width.supporting_frame_ordinals)
            or index+1 in width.supporting_frame_ordinals
            or any(not isinstance(r, SeparatorRelation) and index-1 <= r.relation_ordinal <= index+2
                   for r in fit.adjacency_relations)):
        return None
    direction = fit.template.direction
    ids = set(width.observation_ids)
    groups = _independent_groups(direct)
    peers = []
    intervals = []
    for j in (index-1, index+1):
        pair = fit.role_bindings[2*j:2*j+2]
        if len(pair) != 2:
            return None
        observed = _independent_groups(pair)
        if (not observed or not groups.isdisjoint(observed)
                or any(b.use != SequenceBindingUse.PHASE_ANCHOR or b.observation_id not in ids for b in pair)):
            return None
        groups.update(observed)
        peers.extend(pair)
        first, last = (b.full_position_interval_px for b in pair[::direction])
        if (last.minimum <= first.maximum or last.minimum-first.maximum > width.width_px.minimum
                or last.maximum-first.minimum < width.width_px.maximum):
            return None
        intervals.append(FiniteInterval(last.minimum-first.maximum, last.maximum-first.minimum))
    if len({b.line_evidence.reference_trace_px for b in (*direct, *peers)}) != 1:
        return None
    # Keep the hull of the independent measurements, not the narrower W
    # derived using the target's own anchor in the joint lattice.
    return tuple(peers), FiniteInterval(min(i.minimum for i in intervals), max(i.maximum for i in intervals))


def _bracketed_edges(owner, placements, index, bindings, direct, cross, contacts, scale):
    fit = owner.sequence_fit
    if not 0 < index < len(owner.output_footprints)-1 or owner.frame_member_indices:
        return None
    evidence = _peer_width(fit, index, direct)
    if evidence is None:
        return None
    peers, width = evidence
    # All three slots must use the very same original lattice and binding
    # identities. Different display reference lines on the Cross axis are OK.
    for j in (index-1, index, index+1):
        row = owner.output_footprints[j]
        selected = fit.role_bindings[2*j:2*j+2]
        if (len(row.members) != len(placements) or row.enclosing_veto_indices
                or any(p.sequence_fit != fit or p.global_lattice_authority is None
                       or p.global_lattice_authority.state != EvidenceState.SUPPORTED
                       or m.envelope.sequence_constraint_basis != SequenceProjectionConstraintBasis.GLOBAL_LATTICE_AUTHORITY
                       or m.envelope.global_lattice_constraint_ids != tuple(
                           c.constraint_id for c in p.global_lattice_authority.constraints)
                       or not _same_frame(p, m, j, selected)
                       for p, m in zip(placements, row.members, strict=True))):
            return None
    frames = placements[0].frames
    frame = frames[index]
    direction = fit.template.direction
    edges, gaps, centers = [], [], []
    for side, (own, other, peer) in enumerate(((frame.start, frames[index-1].end, peers[1]),
                                               (frame.end, frames[index+1].start, peers[2]))):
        high = bool(side) == (direction > 0)
        left, right = (own, other) if high else (other, own)
        samples = contact_samples(fit, index, left, right, cross, contacts)
        corridor = stock_corridor(samples, high, cross, _extent(peer, cross), scale,
                                  fit_center=bool(direct) and bindings[side] is None)
        if corridor is None:
            return None
        measured, center = corridor
        gaps.append(tuple(t.transition_id for t in samples))
        spans = [measured]
        for p in placements:
            e = (p.frames[index].start, p.frames[index].end)[side]
            if (e.canonical_position_px != own.canonical_position_px or e.line_evidence != own.line_evidence
                    or e.full_position_interval_px != own.full_position_interval_px
                    or e.named_position_inference != own.named_position_inference):
                return None
            spans.append(e.full_position_interval_px)
        if bindings[side] is not None:
            spans.append(_extent(bindings[side], cross))
        elif direct:
            if (2*index+side not in fit.frame_width_inference.inferred_role_indices
                    or own.line_evidence is None or own.line_evidence.observation_id != direct[0].observation_id):
                return None
            anchor = _extent(direct[0], cross)
            predicted = (FiniteInterval(anchor.minimum+width.minimum, anchor.maximum+width.maximum)
                         if high else FiniteInterval(anchor.minimum-width.maximum, anchor.maximum-width.minimum))
            if center.minimum > predicted.maximum or center.maximum < predicted.minimum:
                return None
            spans.append(predicted)
        elif own.line_evidence is not None:
            return None
        edges.append(FiniteInterval(min(s.minimum for s in spans), max(s.maximum for s in spans)))
        centers.append(center or measured)
    if not set(gaps[0]).isdisjoint(gaps[1]):
        return None
    return TransportBracket(*gaps[::direction], tuple(b.observation_id for b in peers), width), edges, centers


def _measured_window(owner, row, members, placements, index, original, cycle, target, contacts):
    fit = owner.sequence_fit
    bindings = fit.role_bindings[2*index:2*index+2]
    direct = tuple(b for b in bindings if b is not None)
    if ((cycle and original.joint_spans_px[0] != cycle) or original.saturation_facts
            or original.required_source_footprint != original.requested_source_footprint
            or original.guard.length is not None or original.guard.cross is not None
            or original.veto_position_basis is not None or row.compartment_window is not None
            or original.terminal_pair is not None or original.raster_source_footprint is not None
            or len(bindings) != 2 or (direct and not _independent_groups(direct))
            or (len(direct) < 2 and (not cycle or contacts is None))):
        return original
    if (not members or len(placements) != len(members) or any(
            m.compartment_window is not None or m.raster_axis_long_start_px is not None
            or m.native_compartment_protection is not None or m.balanced_review_width
            or not _same_frame(p, m, index, bindings) for p, m in zip(placements, members, strict=True))):
        return original
    peers = ()
    if any(b.use != SequenceBindingUse.PHASE_ANCHOR for b in direct):
        if not cycle or len(direct) != 2:
            return original
        peers = _corroborating_ordinals(fit, index, placements)
        if not peers:
            return original
    k = int(original.width_axis == BoundaryAxis.Y)
    cross = _span(original.required_source_footprint, 1-k)
    edges = [_extent(b, cross) for b in direct]
    # Use fits only to decide which way to balance. Full marginal and
    # joint projected uncertainty still constrain both sides.
    centers = [full_line_projection(x.fit_position_interval_px,
        x.line_evidence.fit_direction_interval_degrees, x.line_evidence.reference_trace_px,
        FiniteInterval.exact(cross.center)) for x in direct]
    contact = None
    bracket = None
    if len(direct) < 2:
        scale = placements[0].source_scan_geometry.scale_authority.width_axis_px_per_mm.maximum
        paired = _bracketed_edges(owner, placements, index, bindings, direct, cross, contacts, scale)
        if paired is not None:
            bracket, edges, fitted = paired
            if direct:
                fitted[bindings.index(direct[0])] = centers[0]
            centers = fitted
        elif not direct:
            return original
    if len(direct) == 1 and bracket is None:
        missing = bindings.index(None)
        result = confirm_inferred_end(owner, placements, index, missing, cross, edges[0], contacts, scale)
        if result is None:
            return original
        contact, middle, bound = result
        edges.insert(missing, bound)
        centers.insert(missing, middle)
    a, b = edges[::original.sequence_direction]
    aperture = fit.template.frame_width_px
    if (a.maximum >= b.minimum or b.maximum-a.minimum < aperture.minimum
            or b.minimum-a.maximum > aperture.maximum):
        return original
    current = _span(original.required_source_footprint, k)
    ids = tuple(None if x is None else x.observation_id for x in bindings)
    exterior = None
    if contact is None and not peers and bracket is None:
        faces = tuple(item for item in terminal_stock_protections(placements[0])
                      if (cycle and item.full_width_stock_limit_px is not None
                          or item.interface_stock_limit_px is not None and item.matches_selected_inner(fit))
                      and item.at_frame(index+1, len(placements[0].frames)))
        if len(faces) == 1 and all(faces[0] in terminal_stock_protections(p)
                                   and faces[0].applies_to_placement(p) for p in placements):
            exterior = faces[0]
    proof = MeasuredTransportPair(*ids, *edges, tuple(m.geometry_id for m in members),
                                  cycle, current, *centers, contact, exterior, peers, bracket)
    return _balanced_window(row, original, members, proof, target)


def _balanced_window(row, original, members, proof, target):
    k = int(original.width_axis == BoundaryAxis.Y)
    current = proof.original_span_px
    span = proof.balanced_span(original, target)
    if span is None or span.width >= current.width:
        return original
    requested = tuple(tuple(v if axis != k else (span.minimum if v == current.minimum else span.maximum)
                      for axis, v in enumerate(vertex)) for vertex in original.requested_source_footprint)
    budgets = tuple(fixed_output_coverage(m, requested=requested) for m in members)
    trial = replace(original, joint_spans_px=(span.width, original.joint_spans_px[1]),
                    required_source_footprint=requested, requested_source_footprint=requested,
                    coverage=fixed_output_coverage(row, requested=requested), member_budgets=budgets,
                    measured_transport=proof)
    return trial if trial.supported and proof.covers(trial, proof.cycle_px) else original


def _guarded_window(row, original, part, contacts, gap):
    """All registered cuts and every member must agree about the wider end."""
    if (not all(contacts) or not set(contacts[0]).isdisjoint(contacts[1])
            or original.saturation_facts or row.enclosing_veto_indices
            or original.requested_source_footprint != original.required_source_footprint
            or original.guard.length is not None or original.guard.cross is not None
            or original.veto_position_basis is not None or original.raster_source_footprint is not None
            or original.measured_transport is not None or original.terminal_pair is not None):
        return original
    k = int(row.width_axis == BoundaryAxis.Y)
    current = _span(original.required_source_footprint, k)
    members = row.members
    intervals = tuple(b for _, b in part.original_trace_bounds)
    if not intervals or not members:
        return original
    canonical = tuple(_span(m.envelope.canonical_source_footprint, k) for m in members)
    bounds = []
    for end in ('minimum', 'maximum'):
        measured = [getattr(b, end) for b in intervals]
        positions = [getattr(b, end) for b in canonical]
        bounds.append(FiniteInterval(min(min(measured)-gap, min(positions)),
                                     max(max(measured)+gap, max(positions))))
    direction = row.sequence_direction
    anchors = contacts[::direction]
    edges = bounds[::direction]
    pair = MeasuredTransportPair(anchors[0][0], anchors[1][0], *edges, tuple(m.geometry_id for m in members),
                                 0., current, *edges, guarded_contacts=anchors)
    return _balanced_window(row, original, members, pair, row.fixed_size.frame_width_px)


def guarded_delivery(plan, rows, coverage, parts):
    """Use a certified pair of internal dividers only after full phase qualification."""
    if not plan.supported or plan.inferred_cycle_px:
        return plan
    contour = {(r.divider_ordinal, r.increasing_side_dark): r.matching_edge_ids
               for r in coverage.contour_reads if r.protected_limit_px is not None
               and r.clipped_trace_cut is None and not r.opposite_response_ids}
    windows = list(plan.windows)
    direction = coverage.direction
    for i, (photo, part) in enumerate(zip(coverage.photos, parts, strict=True)):
        if i == 0 or i == len(parts)-1:
            continue
        groups = tuple(tuple(dict.fromkeys(e for pair in face.complete_face_pairs for e in pair))
                       if face is not None else contour.get((i+int(dark), dark), ())
                       for dark, face in ((False, photo.left_face), (True, photo.right_face)))
        j = i if direction == 1 else len(parts)-1-i
        windows[j] = _guarded_window(rows[j], windows[j], part, groups, coverage.guard_px)
    return (plan if all(a is b for a, b in zip(windows, plan.windows, strict=True))
            else plan.from_windows(0., tuple(windows)))


def measured_transport_windows(owner, plan, *, primary_rows=None, contacts=None):
    primary = primary_rows is not None
    rows = primary_rows if primary else owner.output_footprints
    if (plan is None or not plan.supported or len(rows) != len(plan.windows)
            or (not primary and not owner.budget_supported)):
        return plan
    head = plan.windows[0]
    length = head.source_extent.width if head.width_axis == BoundaryAxis.X else head.source_extent.height
    target = head.fixed_size.raster_target(length)[0]
    if plan.inferred_cycle_px and target >= plan.inferred_cycle_px:
        return plan
    windows = []
    for i, (row, original) in enumerate(zip(rows, plan.windows, strict=True)):
        if primary:
            members, placements = (row,), (owner,)
        else:
            members = row.members
            placements = (tuple(owner.placements[j] for j in owner.frame_member_indices[i])
                          if owner.frame_member_indices else owner.placements)
        windows.append(_measured_window(owner, row, members, placements, i, original,
                                        plan.inferred_cycle_px, target, contacts))
    if all(old is new for old, new in zip(plan.windows, windows, strict=True)):
        return plan
    return plan.from_windows(plan.inferred_cycle_px, tuple(windows))
