"""Conditional output over the full measured film when a leading slot lacks visible texture."""

from dataclasses import dataclass

from ...domain import EvidenceState, FiniteInterval, ObservationId
from .model import BoundaryAxis
from .native_interior_scan import PairedScanLimits
from .native_separated_coverage import FullScanProtection
from .output_model import OutputBoundaryUse
from .template_cross_model import CrossFailureKind, CrossFitStatus, CrossHeightInferenceBasis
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


def anchored_grid_span(fit, i, model, *, end_index):
    """Bound an unobserved endpoint by its same-side physical Grid anchor.

    This is an outer bound of sequence_feasible_system. With no local
    advances the phase and W cancel between any two like-oriented faces.
    Never apply it to a native observation or to a statistical pitch fit.
    """
    grid = fit.calibrated_nominal_grid_fit_state
    if (grid is None or fit.role_bindings[i] is not None or fit.adjacency_relations
            or fit.template.direction != 1 or fit.phase_lattice_fit.direction != 1):
        return model
    if (not 0 < end_index < len(fit.role_bindings) or not end_index % 2
            or grid.phase_anchor_role_indices != (0, end_index) or grid.retained_direct_constraint_rank != 2):
        return model
    index = end_index if i % 2 else 0
    binding = fit.role_bindings[index]
    if (binding is None or binding.use != SequenceBindingUse.PHASE_ANCHOR
            or binding.observation_id != grid.phase_anchor_observation_ids[i % 2]):
        return None
    anchor = binding.full_position_interval_px
    delta = fit.template.roles[i].slot_index - fit.template.roles[index].slot_index
    pitch = fit.pitch_fit.pitch_interval_px
    a, b = sorted((delta*pitch.minimum, delta*pitch.maximum))
    lower = max(model.minimum, anchor.minimum+a-1e-7)
    upper = min(model.maximum, anchor.maximum+b+1e-7)
    if not lower <= fit.model_role_positions_px[i] <= upper:
        return None
    return FiniteInterval(lower, upper)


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

    def member_intervals(self, fits, holdout=None):
        if holdout is not None:
            return ()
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
        return _calibrate_partition(self, source, fit, prior, SourceFrameWidthAuthorityBasis.MEASURED_PARTITION)


@dataclass(frozen=True, slots=True)
class InteriorScanProtection(FullScanProtection):
    """Allow a local Cross pair only with independently protected full film."""

    source_id: str
    lane_id: str
    width_axis: BoundaryAxis
    source_shape: tuple[int, int]
    intervals: tuple[tuple[FiniteInterval, FiniteInterval], ...]
    measured: NativeCompartmentWidthEvidence
    width_ordinals: tuple[int, int]
    height_ids: tuple[ObservationId, ObservationId]
    height: FiniteInterval
    limits: tuple[FiniteInterval, ...]
    guard: int

    history = staticmethod(BracketedProtection.history)

    def __post_init__(self):
        a, b = self.width_ordinals
        if ((self.source_id, self.lane_id) != (self.measured.source_id, self.measured.lane_id)
                or not 1 < a < b < len(self.limits) or b != a+1 or len(self.measured.pairs) != 2
                or self.guard <= 0 or len(set(self.height_ids)) != 2 or self.height.minimum <= 0
                or len(self.intervals) != len(self.limits)
                or any(x.maximum >= y.minimum for x, y in zip(self.limits, self.limits[1:]))
                or any(not -.5 <= x.minimum <= limit.minimum < limit.maximum <= x.maximum <= self.source_shape[0]-.5
                    or not -.5 <= y.minimum < y.maximum <= self.source_shape[1]-.5 or y != self.intervals[0][1]
                    for (x, y), limit in zip(self.intervals, self.limits, strict=True))):
            raise ValueError("incomplete interior full-scan protection")

    @classmethod
    def from_divider(cls, divider):
        pair = getattr(divider, "interior_size", None)
        if (pair is None or pair.scan is None or not pair.scan.grid_limits or divider.direction != 1
                or divider.partition.unassigned or any(not p.witness_indices for p in divider.partition.compartments)):
            return None
        scan = pair.scan
        a = pair.first_ordinal
        if len(scan.grid_limits) != len(divider.partition.compartments) or not 1 < a < len(scan.grid_limits)-1:
            return None
        spans = []
        for i, x in enumerate(scan.grid_limits):
            limits = [x]
            if i in (a-1, a):
                start = 2*(i-a+1)
                limits.extend(f.position for f in pair.fronts[start:start+2])
            for r in pair.opposite_rims:
                if i == (a+1 if r.high else a-2):
                    limits.append(r.face.position)
            lo, hi = min(t.minimum for t in limits), max(t.maximum for t in limits)
            spans.append((FiniteInterval(lo-scan.guard, hi+scan.guard), scan.transverse))
        return cls(divider.source_id, divider.lane_id, divider.width_axis, divider.source_shape, tuple(spans),
                   pair.evidence, (a, a+1), pair.rim.observation_ids, pair.rim.measured_height_px,
                   scan.grid_limits, scan.guard)

    def matches_fit(self, fit, *, complete):
        grid = fit.calibrated_nominal_grid_fit_state
        a, b = self.width_ordinals
        return (fit.template.direction == 1 and fit.template.count == len(self.intervals)
                and grid is not None and grid.optical_compartment_limits == self.limits
                and grid.retained_direct_constraint_rank == 2
                and grid.phase_anchor_role_indices in ((2*a-2, 2*b-2), (2*a-1, 2*b-1))
                and tuple(i for i, r in enumerate(fit.role_bindings) if r is not None) == grid.phase_anchor_role_indices
                and all(isinstance(r, SeparatorRelation) and not r.is_measured for r in fit.adjacency_relations))

    def calibrate(self, source, fit, prior):
        if prior.state != EvidenceState.UNAVAILABLE:
            return None
        return _calibrate_partition(self, source, fit, prior, SourceFrameWidthAuthorityBasis.MEASURED_INTERIOR_PAIR)

    def supports(self, context, width, fit):
        if (context is None or context.terminal_protection is not None or width is None
                or width.basis != SourceFrameWidthAuthorityBasis.MEASURED_INTERIOR_PAIR
                or width.partition_width != self.measured or width.supporting_frame_ordinals != self.width_ordinals
                or not width.matches_placement(fit) or not self.matches_fit(fit, complete=True)):
            return False
        cross = context.competition
        pair = cross.best
        geometry = context.source_scan_geometry
        h = geometry.height_state.extent_projection_px()
        return (context.initial_source_scan_geometry == geometry and context.cross_input.template == fit.template
                and h.minimum <= self.height.minimum < self.height.maximum <= h.maximum
                and context.membership_projection_complete and context.local_refinements_closed
                and context.membership_state == MembershipState.COMPLETE and bool(context.membership_scope_states)
                and all(s == MembershipState.COMPLETE for s in context.membership_scope_states)
                and cross.status == CrossFitStatus.UNRESOLVED
                and cross.failure_kind == CrossFailureKind.LONGITUDINAL_PROJECTION_AUTHORITY_UNAVAILABLE
                and not cross.enclosing_output_members and not cross.guarded_vetoes
                and not cross.aperture_aspect_ratio_authority.blocks_cross_resolution
                and cross.runner_up is None and pair is not None and pair.direct_pair
                and len(pair.direct_bindings) == 2 and len(set(pair.bound_observation_ids)) == 2
                and set(self.height_ids).isdisjoint(pair.bound_observation_ids)
                and pair.boundary_use == OutputBoundaryUse.APERTURE_PAIR
                and pair.longitudinal_projection_authority.state == EvidenceState.UNAVAILABLE)

    @staticmethod
    def terminal_cost(fits):
        return 2048 + 256*sum(len(f.role_bindings) for f in fits if f is not None)

    def member_intervals(self, fits, holdout):
        from .template_material_pair import InteriorMaterialHoldout

        if (not isinstance(holdout, InteriorMaterialHoldout) or holdout.grid_limits != self.limits
                or fits[1] is not None or fits[2] is None or not holdout.independently_positioned(fits[2])
                or not self.matches_fit(fits[-1], complete=True)):
            return ()
        # The original candidate failed before it had an eligible projection.
        # Retain all its actual bindings and both disputed faces. An empty
        # slot is located by the two independent scene chains and stock walls.
        bounds = list(self.intervals)
        original = tuple((i, b.observation_id) for i, b in enumerate(fits[0].role_bindings) if b is not None)
        if original != tuple((i, key) for i, key, _ in holdout.registered):
            return ()
        return self._include_history(bounds, fits, holdout, holdout.registered)

    def terminal_delivery_intervals(self, fits, holdout):
        """Use only after the member passed with all independent projections."""
        first, last = holdout.registered[0], holdout.registered[-1]
        a, b = holdout.terminal_support
        # No inward-facing side of a terminal or internal registration changes.
        start = (first[0], first[1], FiniteInterval(a.minimum, first[2].maximum))
        end = (last[0], last[1], FiniteInterval(last[2].minimum, b.maximum))
        return self._include_history(list(self.intervals), fits, holdout,
                                     (start, *holdout.registered[1:-1], end))

    def _include_history(self, bounds, fits, holdout, registered):
        def include(i, span):
            x, y = bounds[i//2]
            bounds[i//2] = FiniteInterval(min(x.minimum, span.minimum-self.guard),
                                         max(x.maximum, span.maximum+self.guard)), y

        for i, _, span in registered:
            include(i, span)
        for i, binding in enumerate(fits[0].role_bindings):
            if binding is None:
                prediction = fits[0].model_full_role_intervals_px[i]
                limit = self.limits[i//2]
                lo, hi = max(prediction.minimum, limit.minimum), min(prediction.maximum, limit.maximum)
                if lo > hi:
                    return ()
                include(i, FiniteInterval(lo, hi))
        for _, span in holdout.edges:
            include(holdout.held_role, span)
        for fit in fits[2:]:
            if fit is None:
                continue
            if not self.matches_fit(fit, complete=True):
                return ()
            for i, span in enumerate(fit.model_full_role_intervals_px):
                include(i, span)
        if any(not -.5 <= x.minimum < x.maximum <= self.source_shape[0]-.5 for x, _ in bounds):
            return ()
        return tuple(bounds)


@dataclass(frozen=True, slots=True)
class TransverseScanProtection(FullScanProtection):
    """Protect the whole visible raster of each ordinal, including both faces of shared contacts."""

    source_id: str
    lane_id: str
    width_axis: BoundaryAxis
    source_shape: tuple[int, int]
    frame_extents: tuple[tuple[FiniteInterval, FiniteInterval], ...]
    measured: NativeCompartmentWidthEvidence
    width_ordinals: tuple[int, int]
    height_ids: tuple[ObservationId, ObservationId]
    height: FiniteInterval
    guard: int
    paired_limits: PairedScanLimits | None = None

    @property
    def intervals(self):
        return self.frame_extents if self.paired_limits is None else self.paired_limits.apply(self.frame_extents)

    history = staticmethod(BracketedProtection.history)

    @staticmethod
    def terminal_cost(fits):
        vertices = sum(len(b.line_evidence.physical_line_region.vertices) for fit in fits if fit is not None
                       for b in fit.role_bindings if b and b.line_evidence and b.line_evidence.physical_line_region)
        return InteriorScanProtection.terminal_cost(fits) + 128*vertices

    def __post_init__(self):
        a, b = self.width_ordinals
        if ((self.source_id, self.lane_id) != (self.measured.source_id, self.measured.lane_id)
                or not 1 < a < b < len(self.frame_extents) or b != a+1 or len(self.measured.pairs) != 2
                or self.paired_limits is not None and self.paired_limits.first_ordinal != a
                or self.guard <= 0 or len(set(self.height_ids)) != 2 or self.height.minimum <= 0
                or not set(self.height_ids).isdisjoint(self.measured.separator_material_ids)
                or any(not -.5 <= x.minimum < x.maximum <= self.source_shape[0]-.5
                       or not -.5 <= y.minimum < y.maximum <= self.source_shape[1]-.5 for x, y in self.frame_extents)
                or any(not x.minimum < y.minimum < x.maximum < y.maximum
                       for (x, _), (y, _) in zip(self.frame_extents, self.frame_extents[1:]))):
            raise ValueError("transverse scan lost an independent photo or a shared wall")
        if self.paired_limits is not None:
            self.paired_limits.apply(self.frame_extents)

    @classmethod
    def from_divider(cls, divider):
        pair = getattr(divider, "transverse_size", None)
        if pair is None:
            return None
        rim, scan = pair.measured_transverse_rim, pair.scan
        a = pair.first_ordinal
        return cls(divider.source_id, divider.lane_id, divider.width_axis, divider.source_shape, scan.frame_extents,
                   pair.evidence, (a, a+1), rim.observation_ids, rim.measured_height_px, scan.guard, scan.paired_limits)

    def matches_fit(self, fit, *, complete):
        grid = fit.calibrated_nominal_grid_fit_state
        ends = (0, 2*len(self.frame_extents)-1)
        return (fit.template.direction == 1 and fit.template.count == len(self.frame_extents)
                and all(isinstance(r, SeparatorRelation) and not r.is_measured for r in fit.adjacency_relations)
                and (not complete or grid is not None and grid.retained_direct_constraint_rank == 2
                     and grid.phase_anchor_role_indices == ends
                     and tuple(i for i, r in enumerate(fit.role_bindings) if r is not None) == ends))

    def calibrate(self, source, fit, prior):
        if prior.state != EvidenceState.UNAVAILABLE:
            return None
        return _calibrate_partition(self, source, fit, prior, SourceFrameWidthAuthorityBasis.MEASURED_TRANSVERSE_PAIR)

    def supports(self, context, width, fit):
        if (context is None or context.terminal_protection is not None or width is None
                or width.basis != SourceFrameWidthAuthorityBasis.MEASURED_TRANSVERSE_PAIR
                or width.partition_width != self.measured or width.supporting_frame_ordinals != self.width_ordinals
                or not width.matches_placement(fit) or not self.matches_fit(fit, complete=True)):
            return False
        cross = context.competition
        pair = cross.best
        geometry = context.source_scan_geometry
        h = geometry.height_state.extent_projection_px()
        return (context.initial_source_scan_geometry == geometry and context.cross_input.template == fit.template
                and h.minimum <= self.height.minimum < self.height.maximum <= h.maximum
                and context.membership_projection_complete and context.membership_state == MembershipState.COMPLETE
                and all(s == MembershipState.COMPLETE for s in context.membership_scope_states)
                and cross.status == CrossFitStatus.RESOLVED and cross.runner_up is None
                and not cross.enclosing_output_members and not cross.guarded_vetoes
                and not cross.aperture_aspect_ratio_authority.blocks_cross_resolution
                and pair is not None and pair.single_side_inferred and len(pair.direct_bindings) == 1
                and pair.height_inference_basis == CrossHeightInferenceBasis.APERTURE_ASPECT_RATIO
                and cross.aperture_aspect_ratio_authority.state == EvidenceState.SUPPORTED
                and cross.aperture_aspect_ratio_authority.width_authority_basis == width.basis
                and cross.aperture_aspect_ratio_authority.width_observation_ids == width.observation_ids
                and cross.aperture_aspect_ratio_authority.effective_height_px == h
                and pair.boundary_use == OutputBoundaryUse.APERTURE_PAIR
                and set(self.height_ids).isdisjoint(pair.bound_observation_ids)
                and pair.longitudinal_projection_authority.state == EvidenceState.SUPPORTED)

    def member_intervals(self, fits, holdout=None):
        if holdout is not None or not self.matches_fit(fits[-1], complete=True):
            return ()
        spans = list(self.intervals)
        for fit in fits:
            if fit is None:
                continue
            if not self.matches_fit(fit, complete=False):
                return ()
            for i, (binding, model) in enumerate(zip(fit.role_bindings, fit.model_full_role_intervals_px, strict=True)):
                x, y = spans[i//2]
                model = anchored_grid_span(fit, i, model, end_index=len(fit.role_bindings)-1)
                if model is None:
                    return ()
                limits = [model]
                if binding is not None:
                    line = binding.line_evidence
                    if (line is None or line.physical_line_region is None
                            or line.observation_id != binding.observation_id or line.sequence_connection_constraint):
                        return ()
                    limits.append(binding.full_position_interval_px)
                    for t in (y.minimum, y.maximum):
                        region = line.physical_line_region.project(t)
                        offset = line.physical_position_offset_px
                        limits.append(FiniteInterval(region.minimum+offset.minimum, region.maximum+offset.maximum))
                low = min(x.minimum, min(t.minimum for t in limits)-self.guard)
                high = max(x.maximum, max(t.maximum for t in limits)+self.guard)
                if not -.5 <= low < high <= self.source_shape[0]-.5:
                    return ()
                spans[i//2] = FiniteInterval(low, high), y
        return tuple(spans)


@dataclass(frozen=True, slots=True)
class RegisteredEndWidth:
    measured: NativeCompartmentWidthEvidence
    width_ordinals: tuple[int, int]
    fronts: tuple[FiniteInterval, ...]
    limits: tuple[FiniteInterval, ...]
    pairs: tuple[tuple[tuple[ObservationId, ObservationId], ...], ...]
    transverse: FiniteInterval

    @classmethod
    def from_divider(cls, divider):
        from .native_registered_contacts import contact_extent

        scan = getattr(divider, 'registered_scan', None)
        if scan is None:
            return None
        limits = scan.ends.photo_limits
        faces = tuple(contact_extent(c, divider.source_shape[1]) for c in scan.fronts.contacts)
        if (len(faces) != 4 or len(limits) < 3 or len(divider.dividers)+1 != len(limits)
                or any(not span.minimum <= a.minimum < a.maximum < b.minimum < b.maximum <= span.maximum
                       for span, a, b in ((limits[0], *faces[:2]), (limits[-1], *faces[2:])))):
            return None
        return cls(scan.fronts.evidence, (1, len(limits)), faces, limits,
                   tuple(w.original_face_pairs for w in divider.dividers), FiniteInterval(-.5, divider.source_shape[1]-.5))

    @staticmethod
    def history_cost(fits):
        return 32*sum(len(b.line_evidence.physical_line_region.vertices)
                      for fit in fits if fit is not None for b in fit.role_bindings
                      if b and b.line_evidence and b.line_evidence.physical_line_region)

    def contains_history(self, fits):
        """Retain every original measured corner, even when local refinement replaced its binding."""
        from .template_photo_support import full_line_projection

        for fit in fits:
            if fit is None:
                continue
            if not self.matches_fit(fit, complete=False):
                return False
            for i, b in enumerate(fit.role_bindings):
                if b is None:
                    continue
                line = b.line_evidence
                if line is None or line.physical_line_region is None or line.observation_id != b.observation_id:
                    return False
                limit = self.limits[i//2]
                fit_extent = full_line_projection(line.fit_position_interval_px, line.fit_direction_interval_degrees,
                                                  line.reference_trace_px, self.transverse)
                if not limit.minimum <= fit_extent.minimum <= fit_extent.maximum <= limit.maximum:
                    return False
                connection = line.sequence_connection_constraint
                if connection is not None:
                    guard = connection.position_protection_interval_px
                    if not limit.minimum <= guard.minimum <= guard.maximum <= limit.maximum:
                        return False
                # Connection clips the original joint region. Cover the entire parent, not just that subset.
                offset = line.physical_position_offset_px
                for t in (self.transverse.minimum, self.transverse.maximum):
                    p = line.physical_line_region.project(t)
                    if not limit.minimum <= p.minimum+offset.minimum <= p.maximum+offset.maximum <= limit.maximum:
                        return False
        return True

    def matches_fit(self, fit, *, complete):
        roles = fit.role_bindings
        if (fit.template.count != len(self.limits) or fit.template.direction != 1
                or complete and (not fit.phase_anchor_observation_ids
                    or any(a is None and b is None for a, b in zip(roles[::2], roles[1::2], strict=True)))
                or any(b and not self.limits[i//2].minimum <= b.full_position_interval_px.minimum
                       <= b.full_position_interval_px.maximum <= self.limits[i//2].maximum
                       for i, b in enumerate(roles))):
            return False
        for b, face in zip((*roles[:2], *roles[-2:]), self.fronts, strict=True):
            if b and (b.full_position_interval_px.minimum > face.maximum
                      or b.full_position_interval_px.maximum < face.minimum):
                return False
        if fit.adjacency_relations and len(fit.adjacency_relations) != len(self.pairs):
            return False
        for i, relation in enumerate(fit.adjacency_relations, 1):
            if not isinstance(relation, SeparatorRelation) or relation.relation_ordinal != i:
                return False
            if relation.is_measured:
                ids = relation.end_edge_observation_id, relation.next_start_edge_observation_id
                if (ids not in self.pairs[i-1] or relation.signed_gap_interval_px.minimum <= 0
                        or ids != tuple(b.observation_id for b in roles[2*i-1:2*i+1] if b)):
                    return False
        return True

    def calibrate(self, source, fit, prior):
        return _calibrate_partition(self, source, fit, prior, SourceFrameWidthAuthorityBasis.MEASURED_REGISTERED_ENDS)


def partition_protection(divider):
    return (TransverseScanProtection.from_divider(divider) or InteriorScanProtection.from_divider(divider)
            or BracketedProtection.from_divider(divider))


def _calibrate_partition(plan, source, fit, prior, basis):
    if not plan.matches_fit(fit, complete=True):
        return None
    if prior.state == EvidenceState.SUPPORTED:
        if (prior.basis != SourceFrameWidthAuthorityBasis.DIRECT_LATTICE_CLOSURE or not prior.matches_placement(fit)
                or prior.width_px != source.width_state.extent_projection_px()
                or prior.observation_ids != source.width_state.observation_ids):
            return None
    elif (prior.state != EvidenceState.UNAVAILABLE or source.width_state.observation_ids
            or prior.failure_kind != SourceFrameWidthAuthorityFailureKind.SOURCE_WIDTH_CLOSURE_UNAVAILABLE):
        return None
    pairs = plan.measured.pairs
    extent = FiniteInterval(min(p.width_px.minimum for p in pairs), max(p.width_px.maximum for p in pairs))
    ids = tuple(sorted((i for p in pairs for i in (p.start_observation_id, p.end_observation_id)), key=str))
    initial = SourceScanGeometry.create(source.frame_spec, scale_authority=source.scale_authority)
    original = source.width_state.extent_projection_px()
    if basis == SourceFrameWidthAuthorityBasis.MEASURED_REGISTERED_ENDS and prior.state == EvidenceState.SUPPORTED:
        # This independent pair must preserve the entire earlier lattice
        # interval. Never narrow or take an intersection to make it fit.
        if (original.minimum < extent.minimum-1e-8 or original.maximum > extent.maximum+1e-8
                or not all(p.width_px.contains(prior.canonical_width_px) for p in pairs)):
            return None
    elif extent.minimum < original.minimum-1e-8 or extent.maximum > original.maximum+1e-8:
        return None
    state = initial.width_state.intersect_observed_extent(extent, observation_ids=ids)
    calibrated = SourceScanGeometry.from_axis_states(source.frame_spec, state, source.height_state,
                                                     scale_authority=source.scale_authority)
    canonical = calibrated.fixed_output_size.frame_width_px
    pitch = fit.pitch_fit.frame_width_px
    if (not original.contains(canonical, epsilon=1e-8) or not all(p.width_px.contains(canonical) for p in pairs)
            or not pitch.minimum <= canonical <= pitch.maximum):
        return None
    anchors = tuple(b.observation_id if b and b.use == SequenceBindingUse.PHASE_ANCHOR else None
                    for b in fit.role_bindings)
    slot = fit.phase_lattice_fit.integer_slot_offset
    identity = physical_fact_id("source-frame-width-authority", fit.template.template_id,
        slot, anchors, prior.authority_id, plan.measured, plan.width_ordinals)
    return calibrated, SourceFrameWidthAuthority(identity, EvidenceState.SUPPORTED,
        SourceFrameWidthAuthorityPlacementScope.RETAINED_UNRESOLVED_PROPOSAL, slot, anchors, (None,)*len(anchors),
        basis, plan.width_ordinals, (), state.extent_projection_px(), canonical, ids,
        None, None, partition_width=plan.measured)
