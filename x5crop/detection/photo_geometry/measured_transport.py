"""Balance a photograph within its own registered transport constraints.

A supported proposal keeps its original cycle. Before the final content check,
registered ends may locate their own photograph. An inferred end needs
separate source corroboration and retains its full aperture envelope.
An anchor with independent widths alone can release only symmetric padding.
An interior estimate can lose a single margin only with an independently
measured separation and complete protection of both estimated ends.
"""

from dataclasses import dataclass, replace
import math

from ...domain import EvidenceState, FiniteInterval, ObservationId
from .inferred_contact import (
    InferredContact, TransportBracket, aperture_contacts, confirm_inferred_end, contact_samples, displaced_stock, signed_broad_contact,
    registered_separator_contacts, sequence_edge_identity, stock_corridor,
)
from .model import BoundaryAxis, BoundaryRole, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC, PositionSource
from .native_terminal_stock_protection import TerminalStockProtection, terminal_stock_protections
from .output_model import (
    SequenceProjectionConstraintBasis, fixed_output_coverage, measured_output_coverage, visible_mandatory_footprint,
)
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

    def direct_covers(self, window):
        """Only a literal pair without a cycle may share its full projections."""
        return (self.contact is None and self.exterior is None and self.bracket is None
                and not self.corroborating_ordinals and not self.guarded_contacts
                and self.covers(window, 0.))

    def protected_span(self, window):
        k = int(window.width_axis == BoundaryAxis.Y)
        polygon = visible_mandatory_footprint(window.field_source_footprint or window.mandatory_source_footprint,
                                              window.source_extent)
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
        if self.exterior is not None and (self.cycle_px or self.exterior.interface_stock_limit_px is not None):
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
        if window.field_source_footprint is not None:
            # Start from the unmodified transport result, even if it spent
            # less than the full cycle. Never move the opposite side.
            face = self.exterior
            if face is None or face.scanner_limit_px is None:
                return None
            limit = face.scanner_limit_px
            if face.increasing:
                trim = math.floor(min(right-limit, right+left-upper, right-left-physical))
                if trim < 1:
                    return None
                right -= trim
            else:
                trim = math.floor(min(limit-left, lower-right-left, right-left-physical))
                if trim < 1:
                    return None
                left += trim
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
        field = window.field_source_footprint
        if field is not None:
            if (self.exterior is None or self.exterior.scanner_limit_px is None
                    or _scanner_domain(field, k, self.exterior) != window.mandatory_source_footprint
                    or self.balanced_span(window, window.fixed_size.raster_target(
                        window.source_extent.width if not k else window.source_extent.height)[0]) != length):
                return False
        if self.exterior is not None:
            end = self.exterior.role == BoundaryRole.END
            verified = (field is not None or self.exterior.interface_stock_limit_px is not None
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


@dataclass(frozen=True, slots=True)
class AnchoredWidthReserve:
    """A single measured end bounds a whole aperture, never a second measured end."""

    anchor_id: ObservationId
    anchor_is_start: bool
    anchor_px: FiniteInterval
    width_px: FiniteInterval
    guard_px: int
    peer_ordinals: tuple[int, ...]
    peer_ids: tuple[ObservationId, ...]
    member_ids: tuple[str, ...]
    cycle_px: float
    original_span_px: FiniteInterval
    separator_id: ObservationId | None = None
    paired_transition_ids: tuple[ObservationId, ...] = ()

    def balanced_span(self, window, target):
        k = int(window.width_axis == BoundaryAxis.Y)
        own = _span(window.mandatory_source_footprint, k)
        low, high = self.anchor_px.minimum, self.anchor_px.maximum
        if self.anchor_is_start == (window.sequence_direction > 0):
            high += self.width_px.maximum
        else:
            low -= self.width_px.maximum
        left, right = self.original_span_px.minimum, self.original_span_px.maximum
        # No centre estimate from an unobserved end. Keep both extreme
        # aperture positions and trim the same whole pixels on each side.
        trim = math.floor(min(min(low-self.guard_px, own.minimum)-left,
                              right-max(high+self.guard_px, own.maximum),
                              (right-left-max(target, self.width_px.maximum))/2))
        return FiniteInterval(left+trim, right-trim) if trim > 0 else None

    def covers(self, window, cycle):
        if self.separator_id is not None or self.paired_transition_ids:
            adjacent = window.lane_ordinal + (-1 if self.anchor_is_start else 1)
            if (self.separator_id is None or adjacent not in self.peer_ordinals
                    or not self.paired_transition_ids
                    or len(set(self.paired_transition_ids)) != len(self.paired_transition_ids)):
                return False
        return (len(self.peer_ordinals) >= 2 and window.lane_ordinal not in self.peer_ordinals
                and self.peer_ordinals == tuple(sorted(set(self.peer_ordinals))) and self.peer_ordinals[0] > 0
                and len(self.peer_ids) == 2*len(self.peer_ordinals) == len(set(self.peer_ids))
                and self.anchor_id not in self.peer_ids
                and _reserve_covers(self, window, cycle))


def _reserve_covers(proof, window, cycle):
    k = int(window.width_axis == BoundaryAxis.Y)
    length = window.source_extent.width if k == 0 else window.source_extent.height
    target = window.fixed_size.raster_target(length)[0]
    limits = proof.balanced_span(window, target)
    return (limits is not None and cycle == proof.cycle_px > 0 and type(proof.guard_px) is int and proof.guard_px > 0
            and math.isclose(proof.original_span_px.width, cycle, rel_tol=0., abs_tol=1e-8)
            and proof.width_px.minimum > 0 and proof.width_px.contains(window.fixed_size.frame_width_px)
            and proof.member_ids == tuple(m.geometry_id for m in window.member_budgets)
            and limits == _span(window.required_source_footprint, k)
            and target <= limits.width == window.joint_spans_px[0] < cycle
            and window.requested_source_footprint == window.required_source_footprint
            and window.guard.length is None and window.guard.cross is None and not window.saturation_facts
            and window.terminal_pair is None and window.veto_position_basis is None
            and window.raster_source_footprint is None and window.field_source_footprint is None)


@dataclass(frozen=True, slots=True)
class SeparatedMargin:
    """One wider margin corroborated by both faces of the adjacent stock."""

    high: bool
    low_edge_px: FiniteInterval
    high_edge_px: FiniteInterval
    flank_px: FiniteInterval
    width_px: FiniteInterval
    guard_px: int
    peer_ids: tuple[ObservationId, ObservationId]
    transition_ids: tuple[ObservationId, ...]
    member_ids: tuple[str, ...]
    cycle_px: float
    original_span_px: FiniteInterval

    def balanced_span(self, window, target):
        # Keep both full predicted intervals. The independent stock reading
        # limits how far to balance, never replaces an inferred boundary.
        k = int(window.width_axis == BoundaryAxis.Y)
        protected = _span(window.mandatory_source_footprint, k)
        low, high = self.low_edge_px, self.high_edge_px
        left, right = self.original_span_px.minimum, self.original_span_px.maximum
        g = self.guard_px
        if not (left+g <= low.minimum and low.maximum < high.minimum and high.maximum <= right-g
                and left <= protected.minimum and protected.maximum <= right):
            return None
        if self.high:
            if not low.maximum < self.flank_px.minimum <= self.flank_px.maximum < high.minimum-g:
                return None
            space = right-max(high.maximum+g, protected.maximum)
            imbalance = left+right-low.maximum-self.flank_px.maximum-g
        else:
            if not low.maximum+g < self.flank_px.minimum <= self.flank_px.maximum < high.minimum:
                return None
            space = min(low.minimum-g, protected.minimum)-left
            imbalance = self.flank_px.minimum+high.minimum-g-left-right
        trim = math.floor(min(space, imbalance, right-left-max(target, self.width_px.maximum)))
        if trim <= 0:
            return None
        return FiniteInterval(left, right-trim) if self.high else FiniteInterval(left+trim, right)

    def covers(self, window, cycle):
        return (type(self.high) is bool and window.lane_ordinal > 1
                and len(self.peer_ids) == len(set(self.peer_ids)) == 2
                and bool(self.transition_ids) and len(set(self.transition_ids)) == len(self.transition_ids)
                and _reserve_covers(self, window, cycle))


@dataclass(frozen=True, slots=True)
class ApertureMargin:
    """A symmetric reduction corroborated at both ends, without a new location."""
    peer_ordinal: int
    peer_ids: tuple[ObservationId, ObservationId]
    contact_ids: tuple[tuple[ObservationId, ...], tuple[ObservationId, ...]]
    limits_px: FiniteInterval
    width_px: FiniteInterval
    guard_px: int
    member_ids: tuple[str, ...]
    cycle_px: float
    original_span_px: FiniteInterval

    def balanced_span(self, window, target):
        protected = _span(window.mandatory_source_footprint, int(window.width_axis == BoundaryAxis.Y))
        original = self.original_span_px
        left = min(protected.minimum, self.limits_px.minimum)
        right = max(protected.maximum, self.limits_px.maximum)
        shift = math.floor(min(left-original.minimum, original.maximum-right,
                               (original.width-max(target, self.width_px.maximum))/2))
        if shift > 0:
            return FiniteInterval(original.minimum+shift, original.maximum-shift)
        return None

    def covers(self, window, cycle):
        ids = self.contact_ids[0]+self.contact_ids[1]
        return (self.peer_ordinal > 0 and abs(self.peer_ordinal-window.lane_ordinal) > 1
                and len(set(self.peer_ids)) == 2 and all(self.contact_ids) and len(set(ids)) == len(ids)
                and self.limits_px.width >= self.width_px.minimum and _reserve_covers(self, window, cycle))


@dataclass(frozen=True, slots=True)
class PairedWidthMargin:
    """No inferred cycle. Both measured ends must independently leave room for a full aperture."""
    original_span_px: FiniteInterval
    start_px: FiniteInterval
    end_px: FiniteInterval
    common_width_px: FiniteInterval
    maximum_width_px: float
    guard_px: int
    peer_ordinal: int
    anchor_ids: tuple[ObservationId, ...]
    member_ids: tuple[str, ...]
    cycle_px: float = 0.
    original_cross_guard_px: FiniteInterval | None = None
    flanking_separator_ids: tuple[ObservationId, ...] = ()
    prior_transport: MeasuredTransportPair | None = None

    def protection(self, window):
        first, last = (self.start_px, self.end_px)[::window.sequence_direction]
        protected = _span(window.mandatory_source_footprint, int(window.width_axis == BoundaryAxis.Y))
        width = self.maximum_width_px
        low = min(protected.minimum, first.minimum, last.minimum-width) - self.guard_px
        high = max(protected.maximum, last.maximum, first.maximum+width) + self.guard_px
        return low, high

    def balanced_span(self, window, target):
        low, high = self.protection(window)
        source = self.original_span_px
        prior = self.prior_transport
        if prior is not None:
            # Replay the one-sided correction from the original allocation.
            # Its anchors and both full projections must still hold after
            # the independent width proof removes symmetric space.
            if (not prior.direct_covers(window) or prior.original_span_px != source
                    or (prior.start_id, prior.end_id) != self.anchor_ids[:2]
                    or not self.start_px.minimum <= prior.start_px.minimum <= prior.start_px.maximum <= self.start_px.maximum
                    or not self.end_px.minimum <= prior.end_px.minimum <= prior.end_px.maximum <= self.end_px.maximum):
                return None
            source = prior.balanced_span(window, None)
            if source is None or source.width >= self.original_span_px.width:
                return None
        trim = math.floor(min(low-source.minimum, source.maximum-high, (source.width-self.maximum_width_px)/2))
        if trim > 0:
            return FiniteInterval(source.minimum+trim, source.maximum-trim)
        return None

    def covers(self, window, cycle):
        first, last = (self.start_px, self.end_px)[::window.sequence_direction]
        k = int(window.width_axis == BoundaryAxis.Y)
        actual = _span(window.required_source_footprint, k)
        separators = self.flanking_separator_ids
        if type(self.peer_ordinal) is not int or self.peer_ordinal < 1:
            return False
        if separators:
            if (self.peer_ordinal != window.lane_ordinal-1 or len(self.anchor_ids) != 6
                    or len(separators) != 2 or len(set(self.anchor_ids+separators)) != 8):
                return False
        elif (abs(self.peer_ordinal-window.lane_ordinal) <= 1
              or len(set(self.anchor_ids)) != 4 or len(self.anchor_ids) != 4):
            return False
        return (cycle == self.cycle_px == 0 and type(self.guard_px) is int and self.guard_px > 0
                and self.member_ids == tuple(b.geometry_id for b in window.member_budgets)
                and first.maximum < last.minimum and self.common_width_px.minimum > 0
                and last.minimum-first.maximum <= self.common_width_px.minimum
                and self.common_width_px.maximum <= last.maximum-first.minimum
                and max(window.fixed_size.frame_width_px, self.common_width_px.maximum)
                <= self.maximum_width_px <= actual.width == window.joint_spans_px[0]
                and actual == self.balanced_span(window, None)
                and window.requested_source_footprint == window.required_source_footprint
                and self.original_cross_guard_px == window.guard.cross
                and _plain_window(window))


def _plain_window(w):
    return (not w.saturation_facts and not w.guard.length
            and w.guard.covered(w.required_source_footprint, w.width_axis)
            and not w.veto_position_basis and not w.terminal_pair
            and not w.field_source_footprint and not w.raster_source_footprint
            and not w.paired_rail_trim_px and not w.prior_strip_normal_px)


def _registered_pair(fit, row, w, placements, members, index):
    width = fit.frame_width_inference
    if width is not None and any(j in width.validation_only_role_indices for j in (2*index, 2*index+1)):
        return None
    pair = fit.role_bindings[2*index:2*index+2]
    groups = _independent_groups(pair)
    if (len(pair) != 2 or not groups or any(b.use != SequenceBindingUse.PHASE_ANCHOR for b in pair)
            or pair[0].line_evidence.reference_trace_px != pair[1].line_evidence.reference_trace_px
            or row.geometry_id != w.geometry_id or row.mandatory_source_footprint != w.mandatory_source_footprint
            or row.compartment_window or w.veto_position_basis or not placements
            or w.sequence_direction != fit.template.direction or w.lane_ordinal != index+1
            or len(members) != len(placements)
            or tuple(m.geometry_id for m in members) != tuple(b.geometry_id for b in w.member_budgets)):
        return None
    for p, m in zip(placements, members, strict=True):
        scope = p.photo_frame_measurement_scope
        if (p.sequence_fit != fit or p.native_support_protections or p.native_support_connections
                or scope and scope.domain.frame_ordinal != index+1
                or m.compartment_window or m.raster_axis_long_start_px is not None
                or m.native_compartment_protection or m.balanced_review_width
                or m.width_axis != w.width_axis or m.sequence_direction != w.sequence_direction
                or m.source_extent != w.source_extent or m.lane_id != w.lane_id
                or m.sampling_authority_box != w.sampling_authority_box or not _same_frame(p, m, index, pair)):
            return None
    return pair, groups


def _flanking_widths(fit, pairs, index):
    """Check each end against the complete photo across the *other* separator.

    Facing edges can share a stock band. Never count either edge of that
    band as independent corroboration of the other edge.
    """
    if index-1 not in pairs or index+1 not in pairs:
        return None
    before, left, _, _ = pairs[index-1]
    pair = pairs[index][0]
    after, right, _, _ = pairs[index+1]
    if (not left.isdisjoint(right)
            or not left.isdisjoint(_independent_groups(pair[1:]))
            or not right.isdisjoint(_independent_groups(pair[:1]))
            or len({b.line_evidence.reference_trace_px for b in before+pair+after}) != 1):
        return None
    bands = []
    for link, a, b in zip(fit.adjacency_relations[index-1:index+1], (before[1], pair[1]),
                          (pair[0], after[0]), strict=True):
        band = link.separator_band_observation_id
        if (link.signed_gap_interval_px is None or link.signed_gap_interval_px.minimum <= 0
                or (link.end_edge_observation_id, link.next_start_edge_observation_id) != (a.observation_id, b.observation_id)
                or band not in _independent_groups((a,)) or band not in _independent_groups((b,))):
            return None
        bands.append(band)
    ids = tuple(b.observation_id for b in pair+before+after)
    if len(set(ids+tuple(bands))) != 8:
        return None
    return ids, tuple(bands)


def paired_width_windows(owner, rows, plan):
    """Confirm W on disjoint photographs. Never spend the width intersection as protection."""
    from .template_common_output import CommonHOutput
    from .template_placement import FormatPlacement

    if (plan is None or plan.inferred_cycle_px or len(rows) < 3 or len(rows) != len(plan.windows)
            or not isinstance(owner, (CommonHOutput, FormatPlacement)) or not plan.supported
            or owner.output_slot_count != len(rows)
            or any(w.lane_id != owner.lane_id or w.fixed_size != rows[0].fixed_size
                   or w.source_extent != rows[0].source_extent or w.width_axis != rows[0].width_axis
                   for w in plan.windows)):
        return plan
    fit = owner.sequence_fit
    if (len(fit.adjacency_relations) != len(rows)-1
            or any(not isinstance(r, SeparatorRelation) or r.relation_ordinal != i
                   for i, r in enumerate(fit.adjacency_relations, 1))):
        return plan
    common = isinstance(owner, CommonHOutput)
    if common and not owner.budget_supported:
        return plan
    stage = owner.exterior_cross_stage if common else None
    # An exterior correction belongs to its recorded slots. It cannot
    # qualify a width witness or prevent two unrelated slots corroborating W.
    exterior = set(stage.applied_frame_ordinals + stage.reused_carrier_frame_ordinals) if stage else set()
    bounds = [fit.template.frame_width_px, fit.pitch_fit.frame_width_px]
    if fit.frame_width_inference is not None and fit.frame_width_inference.state == EvidenceState.SUPPORTED:
        bounds.append(fit.frame_width_inference.width_px)
    low, high = max(v.minimum for v in bounds), min(v.maximum for v in bounds)
    maximum = max(rows[0].fixed_size.frame_width_px, *(v.maximum for v in bounds))
    pairs = {}
    for index, (row, w) in enumerate(zip(rows, plan.windows, strict=True)):
        if index+1 in exterior:
            continue
        if common:
            placements = (tuple(owner.placements[j] for j in owner.frame_member_indices[index])
                          if owner.frame_member_indices else owner.placements)
            members = row.members
        else:
            placements, members = (owner,), (row,)
        registered = _registered_pair(fit, row, w, placements, members, index)
        if registered is None:
            continue
        pair, groups = registered
        a, b = (edge.full_position_interval_px for edge in pair[::w.sequence_direction])
        low, high = max(low, b.minimum-a.maximum), min(high, b.maximum-a.minimum)
        if low > high:
            return plan
        pairs[index] = pair, groups, members, placements[0].source_scan_geometry
    if len(pairs) < 2:
        return plan
    width = FiniteInterval(low, high)
    revised = list(plan.windows)
    for index, (pair, groups, members, source) in pairs.items():
        w = plan.windows[index]
        if (not _plain_window(w) or w.joint_spans_px[0] <= maximum
                or w.required_source_footprint != w.requested_source_footprint):
            continue
        prior = w.measured_transport
        k = int(w.width_axis == BoundaryAxis.Y)
        span = _span(w.required_source_footprint, k)
        if prior is not None:
            if (not isinstance(prior, MeasuredTransportPair) or not prior.direct_covers(w)
                    or prior.balanced_span(w, None) != span):
                continue
            span = prior.original_span_px
        peer = next((j for j, (edges, other, _, _) in pairs.items()
                     if abs(j-index) > 1 and groups.isdisjoint(other)
                     and pair[0].line_evidence.reference_trace_px == edges[0].line_evidence.reference_trace_px), None)
        if peer is None:
            witnesses = _flanking_widths(fit, pairs, index)
            if witnesses is None:
                continue
            ids, separators = witnesses
            peer = index-1
        else:
            ids = tuple(b.observation_id for b in pair+pairs[peer][0])
            separators = ()
        # Project both ends over the original height, even if a separate
        # cross-axis proof has already removed optional space.
        cross = (w.aperture_height.original_normal_px if w.aperture_height is not None
                 else _span(w.required_source_footprint, 1-k))
        projected = tuple(_extent(b, cross) for b in pair)
        projected = tuple(FiniteInterval(min(e.minimum, b.full_position_interval_px.minimum),
                                         max(e.maximum, b.full_position_interval_px.maximum))
                          for e, b in zip(projected, pair, strict=True))
        gap = SPEC.transition_gap_px(source.scale_authority.width_axis_px_per_mm.maximum)
        proof = PairedWidthMargin(span, *projected, width, maximum, gap, peer+1, ids,
                                  tuple(m.geometry_id for m in members), original_cross_guard_px=w.guard.cross,
                                  flanking_separator_ids=separators, prior_transport=prior)
        revised[index] = _balanced_window(rows[index], w, members, proof, None)
        if revised[index] is w and w.aperture_height is None and prior is None:
            revised[index] = w.reserve_length(*proof.protection(w))
    if all(a is b for a, b in zip(revised, plan.windows, strict=True)):
        return plan
    return plan.from_windows(0., tuple(revised))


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


def _peer_width(fit, index, direct, *, all_support=False):
    """Recompute complete widths without the target photo."""
    width = fit.frame_width_inference
    if (width is None or width.state != EvidenceState.SUPPORTED
            or width.authority_basis not in (SourceFrameWidthAuthorityBasis.INDEPENDENT_COMPLETE_FRAMES,
                                              SourceFrameWidthAuthorityBasis.RECONCILED_DIRECT_CONSTRAINTS)
            or len(width.supporting_frame_ordinals) < 2
            or (not all_support and not {index, index+2}.issubset(width.supporting_frame_ordinals))
            or index+1 in width.supporting_frame_ordinals
            or any(not isinstance(r, SeparatorRelation) and index-1 <= r.relation_ordinal <= index+2
                   for r in fit.adjacency_relations)):
        return None
    direction = fit.template.direction
    ids = set(width.observation_ids)
    groups = _independent_groups(direct)
    peers = []
    intervals = []
    ordinals = width.supporting_frame_ordinals if all_support else (index, index+2)
    for ordinal in ordinals:
        j = ordinal-1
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


def _same_grid(owner, placements, indices):
    """Every supporting frame must have the same original grid and bindings on every member."""
    fit = owner.sequence_fit
    for j in indices:
        if not 0 <= j < len(owner.output_footprints):
            return False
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
            return False
    return True


def _matches_shift(fit, placements, index, missing, anchor):
    from .template_placement import _advance, _shift_sequence_line_evidence

    offset = fit.pitch_fit.frame_width_px
    sign = fit.template.direction * (1 if missing else -1)
    predicted = _advance(anchor.full_position_interval_px, offset, sign)
    shifted = _shift_sequence_line_evidence(anchor.line_evidence, offset, sign)
    for p in placements:
        frame = p.frames[index]
        edge = frame.end if missing else frame.start
        if (edge.full_position_interval_px != predicted or edge.line_evidence != shifted
                or edge.position_observation_ids != tuple(fit.bound_observation_ids)):
            return False
    return True


def _anchored_reserve(owner, placements, index, missing, anchor, bound, original, cycle, scale, contacts, target):
    """Release only optional space beyond the entire physically allowed width."""
    fit = owner.sequence_fit
    if (owner.frame_member_indices or fit.template.direction != original.sequence_direction
            or anchor.use != SequenceBindingUse.PHASE_ANCHOR):
        return None
    evidence = _peer_width(fit, index, (anchor,), all_support=True)
    if evidence is None:
        return None
    peers, measured = evidence
    width = fit.frame_width_inference
    role = 2*index+missing
    if (role not in width.inferred_role_indices or role in width.validation_only_role_indices
            or anchor.observation_id not in width.observation_ids
            or not _same_grid(owner, placements, (index, *(j-1 for j in width.supporting_frame_ordinals)))):
        return None
    offset = fit.pitch_fit.frame_width_px
    if (offset.minimum != width.width_px.minimum or offset.maximum != width.width_px.maximum
            or not _matches_shift(fit, placements, index, missing, anchor)):
        return None
    possible = fit.template.frame_width_px
    aperture = FiniteInterval(min(possible.minimum, measured.minimum), max(possible.maximum, measured.maximum))
    proof = AnchoredWidthReserve(anchor.observation_id, bool(missing), bound, aperture,
        SPEC.transition_gap_px(scale), width.supporting_frame_ordinals, tuple(b.observation_id for b in peers),
        tuple(m.geometry_id for m in owner.output_footprints[index].members), cycle,
        _span(original.required_source_footprint, int(original.width_axis == BoundaryAxis.Y)))
    return _clear_reserve(proof, placements[0].frames[index], index, original, contacts, target)


def _clear_reserve(proof, frame, index, original, contacts, target):
    span = proof.balanced_span(original, target)
    if span is None:
        return None
    # The missing edge is not an observed contact. Check the entire strip
    # being removed, even beyond the narrower correlated width interval.
    # Keep a transition guard at the new cut. At the old limit include
    # every original source cell touched, even with a centre outside.
    gap = proof.guard_px
    outside = proof.original_span_px
    cross = _span(original.required_source_footprint, int(original.width_axis == BoundaryAxis.X))
    # A peak centred just outside the rejected strip can still touch it.
    # Traverse the registered source ledger without a centre-based cutoff.
    length = original.source_extent.width if original.width_axis == BoundaryAxis.X else original.source_extent.height
    inferred_high = proof.anchor_is_start == (original.sequence_direction > 0)
    for high, edge in enumerate((frame.start, frame.end)[::original.sequence_direction]):
        inferred = bool(high) == inferred_high
        if inferred or proof.separator_id is not None:
            strip = (FiniteInterval(span.maximum-gap, math.floor(outside.maximum+.5)+.5) if high
                     else FiniteInterval(math.ceil(outside.minimum-.5)-.5, span.minimum+gap))
            if _unresolved_contact(contacts(index, edge, edge, length), 1 if high else -1, strip, cross):
                return None
    return proof


def _registered_slot(owner, j):
    """Replay the entire original group of this slot, never the target's group by proxy."""
    placements = (tuple(owner.placements[k] for k in owner.frame_member_indices[j])
                  if owner.frame_member_indices else owner.placements)
    return bool(placements) and _same_grid(owner, placements, (j,))


def _registered_edges(owner, index):
    """Resolve a slot from its own complete member list, including inferred positions."""
    if not _registered_slot(owner, index):
        return None
    indices = owner.frame_member_indices[index] if owner.frame_member_indices else range(len(owner.placements))
    frames = [owner.placements[i].frames[index] for i in indices]
    first = frames[0]
    identity = sequence_edge_identity(first.start), sequence_edge_identity(first.end)
    if any(identity != (sequence_edge_identity(f.start), sequence_edge_identity(f.end)) for f in frames[1:]):
        return None
    return first.start, first.end


def _raw_limits(samples, current, gap, low, high):
    """Even an unclassified signed peak touching a source pixel can veto its removal."""
    start = math.ceil(current.minimum-.5)-.5
    end = math.floor(current.maximum+.5)+.5
    for t in samples:
        v = t.physical_position_interval_px
        if v.maximum < start or v.minimum > end:
            continue
        if t.polarity > 0:
            low = min(low, v.minimum-gap)
        else:
            high = max(high, v.maximum+gap)
    return low, high


def reserve_inferred_contacts(owner, index, w, contacts):
    """A cycle predicts an exposure, not an observed face. Preserve signed peaks on each inferred side."""
    if (w.measured_transport or w.saturation_facts or w.prior_strip_normal_px or w.terminal_pair
            or w.field_source_footprint or w.raster_source_footprint
            or w.requested_source_footprint != w.required_source_footprint):
        return w
    group = owner.frame_member_indices[index] if owner.frame_member_indices else range(len(owner.placements))
    frames = (owner.placements[j].frames[index] for j in group)
    left = right = False
    for frame in frames:
        a, b = (frame.start, frame.end)[::w.sequence_direction]
        left |= a.position_source == PositionSource.INFERRED_SEQUENCE
        right |= b.position_source == PositionSource.INFERRED_SEQUENCE
    if not (left or right):
        return w
    k = int(w.width_axis == BoundaryAxis.Y)
    current = _span(w.required_source_footprint, k)
    cross = _span(w.required_source_footprint, 1-k)
    gap = SPEC.transition_gap_px(owner.source_scan_geometry.scale_authority.width_axis_px_per_mm.maximum)
    low, high = _raw_limits(contacts.across(cross), current, gap, math.inf, -math.inf)
    return w.reserve_length(low if left else math.inf, high if right else -math.inf)


def _width_reference(owner, index, width):
    """A nonadjacent, fully observed frame checks the common calibration independently."""
    fit = owner.sequence_fit
    used = set()
    for b in fit.role_bindings[2*index:2*index+2]:
        if b is None:
            continue
        group = {b.observation_id, b.evidence_group_id, b.binding_support_id, *b.correlated_binding_group_ids}
        if not used.isdisjoint(group) or b.use != SequenceBindingUse.PHASE_ANCHOR:
            return None
        if b.line_evidence is not None and not _independent_groups((b,)):
            return None
        used.update(group)
    for j in range(len(owner.output_footprints)):
        if abs(index-j) <= 1:
            continue
        pair = fit.role_bindings[2*j:2*j+2]
        groups = _independent_groups(pair)
        if (not groups or not groups.isdisjoint(used) or any(b.use != SequenceBindingUse.PHASE_ANCHOR for b in pair)
                or pair[0].line_evidence.reference_trace_px != pair[1].line_evidence.reference_trace_px):
            continue
        a, b = (v.full_position_interval_px for v in pair[::fit.template.direction])
        low, high = b.minimum-a.maximum, b.maximum-a.minimum
        if 0 < low <= width <= high and _registered_slot(owner, j):
            return j+1, tuple(b.observation_id for b in pair), FiniteInterval(low, high)
    return None


def _aperture_margin(owner, placements, index, window, cycle, contacts):
    """Retain the full registered positions, the calibrated W envelope and all rival peaks."""
    fit = owner.sequence_fit
    count = len(owner.output_footprints)
    direction = window.sequence_direction
    k = int(window.width_axis == BoundaryAxis.Y)
    if (not cycle or window.joint_spans_px[0] != cycle or contacts is None or count < 3
            or direction != fit.template.direction or window.prior_strip_normal_px is not None
            or window.field_source_footprint is not None or window.raster_source_footprint is not None
            or window.terminal_pair is not None or window.guard.length is not None or window.guard.cross is not None
            or window.veto_position_basis is not None or window.saturation_facts
            or window.required_source_footprint != window.requested_source_footprint):
        return None
    row = owner.output_footprints[index]
    roles = (2*index, 2*index+1)
    width = fit.frame_width_inference
    if (row.compartment_window is not None or any(m.compartment_window is not None
            or m.raster_axis_long_start_px is not None or m.native_compartment_protection is not None
            or m.balanced_review_width for m in row.members)
            or width is not None and any(j in width.validation_only_role_indices for j in roles)):
        return None
    registered = _registered_edges(owner, index)
    if registered is None:
        return None
    edges = registered[::direction]
    scale = placements[0].source_scan_geometry.scale_authority.width_axis_px_per_mm.maximum
    gap = SPEC.transition_gap_px(scale)
    current = _span(window.required_source_footprint, k)
    cross = _span(window.required_source_footprint, 1-k)
    bounds = tuple(e.full_position_interval_px for e in edges)
    if (bounds[0].minimum <= current.minimum+gap or bounds[1].maximum >= current.maximum-gap
            or bounds[0].maximum >= bounds[1].minimum):
        return None
    reference = _width_reference(owner, index, window.fixed_size.frame_width_px)
    if reference is None:
        return None
    peer_ordinal, peer_ids, reference_width = reference
    allowed = [fit.template.frame_width_px, fit.pitch_fit.frame_width_px, reference_width]
    if width is not None and width.state == EvidenceState.SUPPORTED:
        allowed.append(width.width_px)
    lower, upper = max(v.minimum for v in allowed), min(v.maximum for v in allowed)
    if lower > upper:
        return None
    neighbors = []
    for high in (False, True):
        j = index + (direction if high else -direction)
        if not 0 <= j < count:
            neighbors.append(None)
            continue
        relations = [r for r in fit.adjacency_relations if r.relation_ordinal == max(index, j)]
        peer = _registered_edges(owner, j)
        if len(relations) != 1 or not isinstance(relations[0], SeparatorRelation) or peer is None:
            return None
        neighbor = peer[0] if j > index else peer[1]
        neighbors.append(neighbor.full_position_interval_px)
    length = window.source_extent.height if k else window.source_extent.width
    samples = tuple(t for t in contacts(index, *edges, length) if cross.contains(t.trace_coordinate_px))
    observed = aperture_contacts(samples, bounds, neighbors, cross, FiniteInterval(lower, upper), scale)
    if observed is None:
        return None
    limits, groups = observed
    # Never use these contacts to replace a model interval or to promote a
    # validation-only edge. Even a weak peak in a discarded strip is a veto.
    aperture = FiniteInterval(min(a.minimum for a in allowed), max(a.maximum for a in allowed))
    low, high = limits[0].minimum, limits[1].maximum
    for side, edge in enumerate(edges):
        if edge.line_evidence is not None:
            extent = _extent(edge, cross)
            low, high = min(low, extent.minimum-gap), max(high, extent.maximum+gap)
            if edges[1-side].position_source == PositionSource.INFERRED_SEQUENCE:
                if side:
                    low = min(low, extent.minimum-aperture.maximum-gap)
                else:
                    high = max(high, extent.maximum+aperture.maximum+gap)
    low, high = _raw_limits(samples, current, gap, low, high)
    return ApertureMargin(peer_ordinal, peer_ids, groups, FiniteInterval(low, high), aperture, gap,
                          tuple(m.geometry_id for m in row.members), cycle, current)


def _paired_widths(owner, index, neighbor, anchor, physical):
    """A complete neighbor locates the shared gap. A separate pair checks the aperture."""
    fit = owner.sequence_fit
    width = fit.frame_width_inference
    local = anchor.use == SequenceBindingUse.LOCAL_REFINEMENT
    if local and (width.state != EvidenceState.SUPPORTED or anchor.observation_id in width.observation_ids
                  or index+1 in width.supporting_frame_ordinals):
        return None
    groups = _independent_groups((anchor,))
    bounds = [fit.template.frame_width_px, fit.pitch_fit.frame_width_px]
    if width.state == EvidenceState.SUPPORTED:
        bounds.append(width.width_px)
    ordinals, ids = [], []
    independent = False
    for j in range(len(owner.output_footprints)):
        if j == index:
            continue
        pair = fit.role_bindings[2*j:2*j+2]
        support = _independent_groups(pair)
        if not support or any(b.use != SequenceBindingUse.PHASE_ANCHOR for b in pair):
            continue
        if local and (j+1 not in width.supporting_frame_ordinals
                      or any(b.observation_id not in width.observation_ids for b in pair)):
            continue
        if (any(b.line_evidence.reference_trace_px != anchor.line_evidence.reference_trace_px for b in pair)
                or not _registered_slot(owner, j)):
            return None
        lo, hi = (b.full_position_interval_px for b in pair[::fit.template.direction])
        if not 0 < hi.minimum-lo.maximum <= physical <= hi.maximum-lo.minimum:
            return None
        bounds.append(FiniteInterval(hi.minimum-lo.maximum, hi.maximum-lo.minimum))
        ordinals.append(j+1)
        ids.extend(b.observation_id for b in pair)
        # The two faces of the registered separator are one location.
        # Never count its neighbor as the independent reference.
        if j != neighbor and groups.isdisjoint(support):
            independent = True
    if (neighbor+1 not in ordinals or not independent or anchor.observation_id in ids
            or len(ids) != len(set(ids))):
        return None
    return (tuple(ordinals), tuple(ids),
            FiniteInterval(min(b.minimum for b in bounds), max(b.maximum for b in bounds)))


def _paired_reserve(owner, placements, index, missing, anchor, original, cycle, scale, contacts, target):
    """Bound optional transport space from a measured join without locating the hidden end."""
    fit = owner.sequence_fit
    width = fit.frame_width_inference
    direction = fit.template.direction
    neighbor = index-1 if missing else index+1
    role = 2*index+missing
    if (direction != original.sequence_direction or not 0 <= neighbor < len(owner.output_footprints)
            or fit.role_bindings[2*index+1-missing] != anchor or fit.role_bindings[role] is not None
            or width is None or role not in width.inferred_role_indices or role in width.validation_only_role_indices
            or not _same_grid(owner, placements, (index,))
            or not _matches_shift(fit, placements, index, missing, anchor)):
        return None
    ordinal = max(index, neighbor)
    relations = [r for r in fit.adjacency_relations if r.relation_ordinal == ordinal]
    if len(relations) != 1 or not isinstance(relations[0], SeparatorRelation):
        return None
    relation = relations[0]
    pair = fit.role_bindings[2*ordinal-1:2*ordinal+1]
    if (relation.signed_gap_interval_px is None or relation.signed_gap_interval_px.minimum <= 0
            or any(b is None or relation.separator_band_observation_id not in _independent_groups((b,))
                   for b in pair)
            or (relation.end_edge_observation_id, relation.next_start_edge_observation_id)
               != tuple(b.observation_id for b in pair)):
        return None
    witnesses = _paired_widths(owner, index, neighbor, anchor, original.fixed_size.frame_width_px)
    if witnesses is None:
        return None
    ordinals, peer_ids, aperture = witnesses
    k = int(original.width_axis == BoundaryAxis.Y)
    adjacent = owner.output_footprints[neighbor]
    cross = _span(original.required_source_footprint + adjacent.mandatory_source_footprint, 1-k)
    ordered = pair[::direction]
    left, right = (_extent(b, cross) for b in ordered)
    local = SPEC.local_window_px(scale)
    if left.maximum+local > right.minimum:
        return None
    # Match native peaks to the full physical line on their own rays.
    # Keep the entire peak, including the portion outside the fitted line.
    def projections(trace):
        point = FiniteInterval.exact(trace)
        return tuple(_extent(b, point) for b in ordered)
    length = original.source_extent.height if k else original.source_extent.width
    frame = placements[0].frames[index]
    direct = frame.start if missing else frame.end
    samples = registered_separator_contacts(contacts(index, direct, direct, length), (left, right),
                                            projections, cross, local)
    if not samples:
        return None
    last = max(left.maximum, *(s.physical_position_interval_px.maximum for s in samples if s.polarity < 0))
    first = min(right.minimum, *(s.physical_position_interval_px.minimum for s in samples if s.polarity > 0))
    if last+local > first:
        return None
    low_side = bool(missing) == (direction > 0)
    bound = right if low_side else left
    limits = [bound, *(s.physical_position_interval_px for s in samples if (s.polarity > 0) == low_side)]
    full = FiniteInterval(min(v.minimum for v in limits), max(v.maximum for v in limits))
    proof = AnchoredWidthReserve(anchor.observation_id, bool(missing), full, aperture,
        SPEC.transition_gap_px(scale), ordinals, peer_ids,
        tuple(m.geometry_id for m in owner.output_footprints[index].members), cycle,
        _span(original.required_source_footprint, k), relation.separator_band_observation_id,
        tuple(t.transition_id for t in samples))
    return _clear_reserve(proof, frame, index, original, contacts, target)


def _unresolved_contact(samples, sign, strip, cross):
    for sample in samples:
        interval = sample.physical_position_interval_px
        if (sample.polarity == -sign and cross.contains(sample.trace_coordinate_px)
                and interval.minimum <= strip.maximum and interval.maximum >= strip.minimum
                and signed_broad_contact(sample)):
            return True
    return False


def _bracketed_edges(owner, placements, index, bindings, direct, cross, contacts, scale):
    fit = owner.sequence_fit
    if not 0 < index < len(owner.output_footprints)-1 or owner.frame_member_indices:
        return None
    evidence = _peer_width(fit, index, direct)
    if evidence is None:
        return None
    peers, width = evidence
    if not _same_grid(owner, placements, (index-1, index, index+1)):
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


def _separated_margin(owner, placements, index, original, cycle, target, cross, contacts, scale):
    """An unusually long separation may explain one side of an interior slot."""
    fit = owner.sequence_fit
    direction = fit.template.direction
    reach = fit.template.pitch_px.maximum-fit.template.frame_width_px.minimum
    if (owner.frame_member_indices or not 0 < index < len(owner.output_footprints)-1
            or direction != original.sequence_direction or reach <= 0
            or not _same_grid(owner, placements, (index,))):
        return None
    frame = placements[0].frames[index]
    edges = (frame.start, frame.end)
    if any(e.line_evidence is not None for e in edges):
        return None
    for p in placements[1:]:
        other = p.frames[index]
        for a, b in zip(edges, (other.start, other.end), strict=True):
            if (b.line_evidence is not None or b.position_observation_ids != a.position_observation_ids
                    or b.full_position_interval_px != a.full_position_interval_px
                    or b.canonical_position_px != a.canonical_position_px
                    or b.named_position_inference != a.named_position_inference):
                return None
    k = int(original.width_axis == BoundaryAxis.Y)
    current = _span(original.required_source_footprint, k)
    length = original.source_extent.width if not k else original.source_extent.height
    gap = SPEC.transition_gap_px(scale)
    aperture = fit.template.frame_width_px
    width = FiniteInterval(aperture.minimum, aperture.maximum)
    bounds = tuple(e.full_position_interval_px for e in edges[::direction])
    if bounds[0].minimum < current.minimum+gap or bounds[1].maximum > current.maximum-gap:
        return None
    result = None
    for side, edge in enumerate(edges):
        j = index+(-1, 1)[side]
        pair = fit.role_bindings[2*j:2*j+2]
        adjacent = [r for r in fit.adjacency_relations if r.relation_ordinal == index+side]
        if (len(adjacent) != 1 or not isinstance(adjacent[0], SeparatorRelation)
                or len(pair) != 2 or not _independent_groups(pair)
                or any(b.use != SequenceBindingUse.PHASE_ANCHOR for b in pair)
                or not _same_grid(owner, placements, (j,))):
            continue
        a, b = (_extent(t, cross) for t in pair[::direction])
        physical = original.fixed_size.frame_width_px
        if a.maximum >= b.minimum or not b.minimum-a.maximum <= physical <= b.maximum-a.minimum:
            continue
        high = bool(side) == (direction > 0)
        peer = a if high else b
        # The search must cover every original pixel cell that can be
        # dropped, including peaks whose centres are outside that range.
        if high:
            if peer.maximum < math.floor(current.maximum+.5)+.5 or peer.minimum <= bounds[1].maximum:
                continue
        elif peer.minimum > math.ceil(current.minimum-.5)-.5 or peer.maximum >= bounds[0].minimum:
            continue
        limit = edge.canonical_position_px + (-reach if high else reach)
        stock = displaced_stock(contacts(index, edge, edge, length), high, cross, peer, limit, scale)
        if stock is None:
            continue
        flank, ids = stock
        proof = SeparatedMargin(high, *bounds, flank, width, gap, tuple(t.observation_id for t in pair), ids,
            tuple(m.geometry_id for m in owner.output_footprints[index].members), cycle, current)
        if proof.balanced_span(original, target) is not None:
            if result is not None:
                return None
            result = proof
    return result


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
        if cycle and len(direct) == 1:
            scale = placements[0].source_scan_geometry.scale_authority.width_axis_px_per_mm.maximum
            reserve = _paired_reserve(owner, placements, index, bindings.index(None), direct[0], original,
                                      cycle, scale, contacts, target)
            return original if reserve is None else _balanced_window(row, original, members, reserve, target)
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
            reserve = _separated_margin(owner, placements, index, original, cycle, target, cross, contacts, scale)
            return original if reserve is None else _balanced_window(row, original, members, reserve, target)
    if len(direct) == 1 and bracket is None:
        missing = bindings.index(None)
        result = confirm_inferred_end(owner, placements, index, missing, cross, edges[0], contacts, scale)
        if result is None:
            reserve = _anchored_reserve(owner, placements, index, missing, direct[0], edges[0],
                                        original, cycle, scale, contacts, target)
            if reserve is None:
                reserve = _paired_reserve(owner, placements, index, missing, direct[0], original,
                                          cycle, scale, contacts, target)
            return original if reserve is None else _balanced_window(row, original, members, reserve, target)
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
                          or item.scanner_guard_px is not None and item.matches_selected_inner(fit)
                          or item.interface_stock_limit_px is not None and item.matches_selected_inner(fit))
                      and item.at_frame(index+1, len(placements[0].frames)))
        if len(faces) == 1 and all(faces[0] in terminal_stock_protections(p)
                                   and faces[0].applies_to_placement(p) for p in placements):
            exterior = faces[0]
    proof = MeasuredTransportPair(*ids, *edges, tuple(m.geometry_id for m in members),
                                  cycle, current, *centers, contact, exterior, peers, bracket)
    if exterior is not None and exterior.scanner_guard_px is not None:
        trial = _scanner_window(row, original, members, proof, target)
        if trial is not None:
            return trial
        if not cycle:
            proof = replace(proof, exterior=None)
    return _balanced_window(row, original, members, proof, target)


def _scanner_domain(polygon, k, face):
    """Bound only the outward tail. Keep the complete transverse hull and all four corners."""
    x, y = _span(polygon, 0), _span(polygon, 1)
    lo, hi = [x.minimum, y.minimum], [x.maximum, y.maximum]
    limit = face.scanner_limit_px
    if limit is None or not lo[k] < limit < hi[k]:
        return None
    (hi if face.increasing else lo)[k] = limit
    return ((lo[0], lo[1]), (hi[0], lo[1]), (hi[0], hi[1]), (lo[0], hi[1]))


def _scanner_window(row, original, members, proof, target):
    """Only a separately verified scanner exterior may restrict the stock projection."""
    k = int(original.width_axis == BoundaryAxis.Y)
    face = proof.exterior
    high = face.increasing
    front = face.terminal_exterior_px
    gap = face.scanner_guard_px
    if original.field_source_footprint is not None or row.mandatory_source_footprint != original.mandatory_source_footprint:
        return None
    # The source outside a lane or a clipped frame is not scanner evidence.
    axis_length = original.source_extent.height if k else original.source_extent.width
    original_span = _span(original.mandatory_source_footprint, k)
    if not -.5 <= original_span.minimum < original_span.maximum <= axis_length-.5:
        return None

    def inside(span):
        return span.maximum+gap < front if high else span.minimum-gap > front

    if not inside(proof.start_px) or not inside(proof.end_px):
        return None
    domains = []
    for member in members:
        positions = member.envelope.canonical_source_footprint, member.envelope.feasible_source_footprint
        if member.sampling_authority_box != original.sampling_authority_box or not all(
                inside(_span(p, k)) for p in positions):
            return None
        domain = _scanner_domain(member.mandatory_source_footprint, k, face)
        if domain is None:
            return None
        domains.append(domain)
    protected = _scanner_domain(original.mandatory_source_footprint, k, face)
    if protected is None:
        return None
    basis = replace(original, field_source_footprint=original.mandatory_source_footprint,
                    mandatory_source_footprint=protected)
    result = _balanced_window(row, basis, members, proof, target, domains=domains)
    return None if result is basis else result


def _balanced_window(row, original, members, proof, target, *, domains=None):
    k = int(original.width_axis == BoundaryAxis.Y)
    current = proof.original_span_px
    if isinstance(proof, PairedWidthMargin) and proof.prior_transport is not None:
        current = _span(original.requested_source_footprint, k)
    span = proof.balanced_span(original, target)
    if span is None or span.width >= current.width:
        return original
    requested = tuple(tuple(v if axis != k else (span.minimum if v == current.minimum else span.maximum)
                      for axis, v in enumerate(vertex)) for vertex in original.requested_source_footprint)
    if domains is None:
        budgets = tuple(fixed_output_coverage(m, requested=requested) for m in members)
        coverage = fixed_output_coverage(row, requested=requested)
    else:
        budgets = tuple(measured_output_coverage(m, requested, domain)
                        for m, domain in zip(members, domains, strict=True))
        coverage = measured_output_coverage(row, requested, original.mandatory_source_footprint)
    trial = replace(original, joint_spans_px=(span.width, original.joint_spans_px[1]),
                    required_source_footprint=requested, requested_source_footprint=requested,
                    coverage=coverage, member_budgets=budgets, measured_transport=proof)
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
        revised = _measured_window(owner, row, members, placements, i, original,
                                   plan.inferred_cycle_px, target, contacts)
        if revised is original and not primary and plan.inferred_cycle_px and contacts is not None:
            proof = _aperture_margin(owner, placements, i, original, plan.inferred_cycle_px, contacts)
            if proof is not None:
                revised = _balanced_window(row, original, members, proof, target)
        windows.append(revised)
    if all(old is new for old, new in zip(plan.windows, windows, strict=True)):
        return plan
    return plan.from_windows(plan.inferred_cycle_px, tuple(windows))
