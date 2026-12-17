"""Conditional output over the full measured film when a leading slot lacks visible texture."""

from dataclasses import dataclass

from ...domain import EvidenceState, FiniteInterval, ObservationId
from .model import BoundaryAxis
from .native_separated_coverage import FullScanProtection
from .output_model import OutputBoundaryUse
from .template_cross_model import CrossFailureKind, CrossFitStatus
from .template_family_membership import MembershipState
from .physical_identity import physical_fact_id
from .source_geometry import SourceScanGeometry
from .template_frame_width import (
    NativeCompartmentWidthEvidence, SourceFrameWidthAuthority, SourceFrameWidthAuthorityFailureKind,
    SourceFrameWidthAuthorityPlacementScope,
)
from .template_model import ContactRelation, SeparatorRelation, SequenceBindingUse, SourceFrameWidthAuthorityBasis


def _terminal_inside(binding, span, normal):
    """Preserve every sloped state of the original far edge, including a replaced binding."""
    line = binding.line_evidence
    if (line is None or line.physical_line_region is None or line.sequence_connection_constraint is not None
            or binding.observation_id != line.observation_id):
        return False
    offset = line.physical_position_offset_px
    for t in (normal.minimum, normal.maximum):
        domain = line.physical_line_region.project(t)
        if not (span.minimum <= domain.minimum+offset.minimum <= domain.maximum+offset.maximum <= span.maximum):
            return False
    position = binding.full_position_interval_px
    return span.minimum <= position.minimum <= position.maximum <= span.maximum


@dataclass(frozen=True, slots=True)
class BracketedProtection(FullScanProtection):
    source_id: str
    lane_id: str
    width_axis: BoundaryAxis
    source_shape: tuple[int, int]
    intervals: tuple[tuple[FiniteInterval, FiniteInterval], ...]
    measured: NativeCompartmentWidthEvidence
    width_ordinals: tuple[int, int]
    height_ids: tuple[ObservationId, ObservationId]
    height: FiniteInterval
    scanner_id: ObservationId
    entry_px: FiniteInterval
    first_photo_id: ObservationId
    last_start_id: ObservationId
    scanner_exit_id: ObservationId

    @staticmethod
    def cost(role_count):
        # Includes the two independent width pairs and all seven earlier
        # role projections, both for planning and for certificate replay.
        return 8192 + 1024*role_count

    def __post_init__(self):
        a, b = self.width_ordinals
        if ((self.source_id, self.lane_id) != (self.measured.source_id, self.measured.lane_id)
                or not 2 < a < b-1 or b != len(self.intervals) or len(self.measured.pairs) != 2
                or len(set(self.height_ids)) != 2 or self.height.minimum <= 0
                or len({self.scanner_id, self.first_photo_id, self.last_start_id, self.scanner_exit_id}) != 4
                or any(not -.5 <= x.minimum < x.maximum <= self.source_shape[0]-.5
                    or not -.5 <= y.minimum < y.maximum <= self.source_shape[1]-.5
                    or y != self.intervals[0][1] for x, y in self.intervals)
                or any(l.maximum >= r.minimum for (l, _), (r, _) in zip(self.intervals[1:], self.intervals[2:]))):
            raise ValueError("bracketed output lost a measured size or ordered exposure")

    @classmethod
    def from_divider(cls, divider):
        size = None if divider is None else divider.bracketed_size
        if size is None or divider.roles.direction != 1 or not divider.roles.reserved_prefix:
            return None
        coverage = divider.connected_optical.literal_coverage
        prefix = coverage.reserved
        if prefix.scanner_entry_px is None or prefix.scanner_entry_px.minimum < -.5:
            return None
        return cls(divider.source_id, divider.lane_id, divider.width_axis, divider.source_shape, coverage.intervals,
                   size.width, tuple(f.ordinal for f in size.faces), size.rim.observation_ids, size.rim.measured_height_px,
                   coverage.scanner_id, prefix.scanner_entry_px, coverage.first_photo_id, prefix.last_start_id,
                   prefix.scanner_exit_id)

    def matches_fit(self, fit, *, complete):
        if fit.template.direction != 1 or fit.template.count != len(self.intervals):
            return False
        roles = fit.role_bindings
        # Reserve the leading slot from either the scanner interface or
        # the first photo's shared contact. Neither is an independent W.
        if (roles[2] is None or roles[2].observation_id != self.first_photo_id
                or roles[2].use != SequenceBindingUse.PHASE_ANCHOR
                or not ((roles[0] is not None and roles[0].observation_id == self.scanner_id and roles[1] is None)
                        or (roles[0] is None and roles[1] is not None and roles[1].observation_id == self.first_photo_id
                            and any(isinstance(r, ContactRelation) and r.relation_ordinal == 1
                                    and r.shared_edge_observation_id == self.first_photo_id
                                    for r in fit.adjacency_relations)))):
            return False
        if any(not isinstance(r, SeparatorRelation) and not (isinstance(r, ContactRelation)
               and r.relation_ordinal == 1 and r.shared_edge_observation_id == self.first_photo_id)
               for r in fit.adjacency_relations):
            return False
        if complete and (roles[-2] is None or roles[-2].observation_id != self.last_start_id):
            return False
        for i, (span, _) in enumerate(self.intervals):
            pair = roles[2*i:2*i+2]
            if complete and not any(pair):
                return False
            for item in pair:
                if item is None:
                    continue
                if (item.observation_id == self.scanner_exit_id or not span.contains(item.canonical_position_px)
                        or item.observation_id == self.scanner_id and i != 0
                        or item.observation_id == self.first_photo_id and i > 1):
                    return False
        return True

    @staticmethod
    def history(producer, initial, local, snapshot, propagation, final):
        return (producer.input_fit, producer.projected_fit, None if initial is None else initial.projected_fit,
                local, None if snapshot is None else snapshot.checked_fit,
                None if propagation is None else propagation.input_fit,
                None if propagation is None else propagation.output_fit, final)

    @staticmethod
    def terminal_cost(fits):
        roles = (fit.role_bindings[-1] for fit in fits if fit is not None)
        return 1024 + 128*sum(len(item.line_evidence.physical_line_region.vertices) for item in roles
            if item and item.line_evidence and item.line_evidence.physical_line_region)

    def member_intervals(self, fits):
        final = fits[-1]
        if not self.matches_fit(final, complete=True):
            return ()
        spans = list(self.intervals)
        has_end = False
        entry, normal = spans[0]
        spans[0] = FiniteInterval(min(entry.minimum, self.entry_px.minimum), entry.maximum), normal
        for fit in fits:
            if fit is None:
                continue
            if not self.matches_fit(fit, complete=False):
                return ()
            for index, binding in enumerate(fit.role_bindings):
                if binding is None:
                    continue
                i = index//2
                span, normal = spans[i]
                original = binding.full_position_interval_px
                if index == len(fit.role_bindings)-1:
                    if not _terminal_inside(binding, *self.intervals[-1]):
                        return ()
                    has_end = True
                elif (final.role_bindings[index] is None
                        or final.role_bindings[index].observation_id != binding.observation_id):
                    return ()
                low, high = min(span.minimum, original.minimum), max(span.maximum, original.maximum)
                if not -.5 <= low < high <= self.source_shape[0]-.5:
                    return ()
                spans[i] = FiniteInterval(low, high), normal
        return tuple(spans) if has_end else ()

    def supports(self, context, width, fit):
        if (context is None or context.terminal_protection is not None or width is None
                or width.partition_width != self.measured or width.supporting_frame_ordinals != self.width_ordinals
                or not width.matches_placement(fit) or not self.matches_fit(fit, complete=True)):
            return False
        cross = context.competition
        geometry = context.source_scan_geometry
        h = geometry.height_state.extent_projection_px()
        return (context.initial_source_scan_geometry == geometry and context.cross_input.template == fit.template
                and self.height.minimum >= h.minimum and self.height.maximum <= h.maximum
                and context.membership_projection_complete and context.local_refinements_closed
                and context.membership_state == MembershipState.COMPLETE and bool(context.membership_scope_states)
                and all(s == MembershipState.COMPLETE for s in context.membership_scope_states)
                and cross.status == CrossFitStatus.UNRESOLVED
                and cross.failure_kind == CrossFailureKind.NON_EQUIVALENT_FITS
                and not cross.enclosing_output_members and not cross.guarded_vetoes
                and not cross.aperture_aspect_ratio_authority.blocks_cross_resolution
                # Neither local pair is extrapolated as the boundary of a
                # different photograph. The entire measured strip is protected.
                and all(pair is not None and pair.direct_pair and len(pair.direct_bindings) == 2
                        and len(set(pair.bound_observation_ids)) == 2
                        and pair.boundary_use == OutputBoundaryUse.APERTURE_PAIR
                        and pair.longitudinal_projection_authority.state != EvidenceState.CONTRADICTED
                        for pair in (cross.best, cross.runner_up)))

    def calibrate(self, source, fit, prior):
        if not self.matches_fit(fit, complete=True):
            return None
        if prior.state == EvidenceState.SUPPORTED:
            if (prior.basis != SourceFrameWidthAuthorityBasis.DIRECT_LATTICE_CLOSURE or not prior.matches_placement(fit)
                    or prior.width_px != source.width_state.extent_projection_px()
                    or prior.observation_ids != source.width_state.observation_ids):
                return None
        elif (prior.state != EvidenceState.UNAVAILABLE or source.width_state.observation_ids
                or prior.failure_kind != SourceFrameWidthAuthorityFailureKind.SOURCE_WIDTH_CLOSURE_UNAVAILABLE):
            return None
        pairs = self.measured.pairs
        extent = FiniteInterval(min(p.width_px.minimum for p in pairs), max(p.width_px.maximum for p in pairs))
        ids = tuple(sorted((i for p in pairs for i in (p.start_observation_id, p.end_observation_id)), key=str))
        initial = SourceScanGeometry.create(source.frame_spec, scale_authority=source.scale_authority)
        if (extent.minimum < source.width_state.extent_projection_px().minimum-1e-8
                or extent.maximum > source.width_state.extent_projection_px().maximum+1e-8):
            return None
        state = initial.width_state.intersect_observed_extent(extent, observation_ids=ids)
        calibrated = SourceScanGeometry.from_axis_states(source.frame_spec, state, source.height_state,
                                                         scale_authority=source.scale_authority)
        canonical = calibrated.fixed_output_size.frame_width_px
        pitch = fit.pitch_fit.frame_width_px
        if not all(p.width_px.contains(canonical) for p in pairs) or not pitch.minimum <= canonical <= pitch.maximum:
            return None
        anchors = tuple(b.observation_id if b and b.use == SequenceBindingUse.PHASE_ANCHOR else None
                        for b in fit.role_bindings)
        slot = fit.phase_lattice_fit.integer_slot_offset
        identity = physical_fact_id("source-frame-width-authority", fit.template.template_id,
            slot, anchors, prior.authority_id, self.measured, self.width_ordinals)
        return calibrated, SourceFrameWidthAuthority(identity, EvidenceState.SUPPORTED,
            SourceFrameWidthAuthorityPlacementScope.RETAINED_UNRESOLVED_PROPOSAL, slot, anchors, (None,)*len(anchors),
            SourceFrameWidthAuthorityBasis.MEASURED_PARTITION, self.width_ordinals, (), state.extent_projection_px(), canonical, ids,
            None, None, partition_width=self.measured)
