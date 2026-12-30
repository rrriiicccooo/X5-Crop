"""Condition unresolved transverse fits on an independently measured entire visible strip."""

from dataclasses import dataclass, replace

from ...domain import EvidenceState, FiniteInterval
from .model import BoundaryAxis, BoundaryRole, MINIMUM_INDEPENDENT_SUPPORT_REGIONS
from .native_exterior_strip import ExteriorStripProtection
from .native_profile_scan import ProfileScanProtection
from .native_profile_surround import SurroundProtection
from .native_profile_tail import TailScanProtection
from .native_projected_scan import ProjectedScanProtection
from .native_strip_scan import StripScanProtection
from .native_tapered_scan import TaperedScanProtection
from .native_interior_field import InteriorFieldProtection
from .native_interior_scan import trim_measured_excess
from .native_closing_field import ClosingFieldProtection
from .native_wall_contacts import divided_contacts, output_intervals
from .native_seam_coverage import seam_sides
from .output_model import OutputBoundaryUse
from .template_cross_model import (
    CrossEvidence, CrossFailureKind, CrossFitStatus, CrossHeightInferenceBasis, CrossLongitudinalProjectionFailureKind,
)
from .template_family_membership import MembershipState
from .template_local_protection import (
    LocalCoordinateProof, local_coordinate_proofs, observed_extent, stock_prediction_guards,
)
from .template_model import SeparatorRelation, SequenceBindingUse, SourceFrameWidthAuthorityBasis
from .template_photo_support import native_sequence_projection


def strip_scan(divider):
    optical = getattr(divider, 'connected_optical', None)
    order = getattr(optical, "interior_order", None)
    if getattr(order, "field", None) is not None:
        return order.field.protection
    read = getattr(optical, 'strip_scan', None) or getattr(optical, 'exterior_strip', None)
    if getattr(optical, "tapered_stock", None) is not None:
        read = optical.tapered_stock.scan or getattr(optical.tapered_stock, 'closing_field', None)
    if getattr(optical, "profile_stock", None) is not None:
        surround = getattr(optical.profile_stock, "surround", None)
        if surround is not None:
            return surround.protection
        read = optical.profile_stock.scan
        if read is not None and read.tail is not None:
            return read.tail.protection
    if read is None and has_projected_scan(divider) and optical.projected_scan.protection.crossings:
        return optical.projected_scan.protection
    return None if read is None else read.protection


@dataclass(frozen=True, slots=True)
class TailWidth:
    scan: TailScanProtection

    @classmethod
    def from_divider(cls, divider):
        scan = strip_scan(divider)
        if not isinstance(scan, TailScanProtection):
            return None
        if ((scan.source_id, scan.lane_id, scan.width_axis, scan.source_shape)
                != (divider.source_id, divider.lane_id, divider.width_axis, divider.source_shape)
                or divider.direction != 1 or divider.width_evidence != scan.measured):
            return None
        return cls(scan)

    @property
    def measured(self):
        return self.scan.measured

    @property
    def width_ordinals(self):
        return self.scan.width_ordinals

    def matches_fit(self, fit, *, complete):
        grid = fit.calibrated_nominal_grid_fit_state
        active = tuple(i for i, b in enumerate(fit.role_bindings) if b is not None)
        return (complete and grid is not None and grid.retained_direct_constraint_rank == 2
                and not grid.optical_compartment_limits and not grid.terminal_limit
                and fit.template.direction == fit.phase_lattice_fit.direction == 1
                and fit.template.count == len(self.scan.intervals) and not fit.adjacency_relations
                and active == grid.phase_anchor_role_indices
                and active in tuple((0, 2*i-1) for i in self.width_ordinals)
                and tuple(fit.role_bindings[i].observation_id for i in active) == grid.phase_anchor_observation_ids
                and all(fit.role_bindings[i].use == SequenceBindingUse.PHASE_ANCHOR
                        and self.scan.intervals[i//2][0].contains(fit.role_bindings[i].canonical_position_px)
                        for i in active))

    def calibrate(self, source, fit, prior):
        from .template_bracketed_output import _calibrate_partition

        if prior.state != EvidenceState.UNAVAILABLE:
            return None
        return _calibrate_partition(self, source, fit, prior, SourceFrameWidthAuthorityBasis.MEASURED_PROFILE_PAIR)


def is_enclosing_strip(scan):
    return isinstance(scan, (ExteriorStripProtection, ProfileScanProtection))


def has_projected_scan(divider):
    optical = getattr(divider, 'connected_optical', None)
    scan = getattr(getattr(optical, 'projected_scan', None), 'protection', None)
    return (isinstance(scan, ProjectedScanProtection) and not divider.partition.unassigned
            and (scan.source_id, scan.lane_id, scan.width_axis, scan.source_shape)
                == (divider.source_id, divider.lane_id, divider.width_axis, divider.source_shape)
            and len(scan.intervals) == len(divider.roles.compartments) and divider.direction == 1)


def independent_strip_height(divider):
    """An interrupted band or reserved position can supply size, never an output interval."""
    optical = getattr(divider, 'connected_optical', None)
    order = getattr(optical, 'interior_order', None)
    if order is not None:
        if (order.size is None or not order.size.complete or divider.direction != 1
                or order.plan.ordinal != divider.roles.reserved_interior
                or len(order.plan.spans)+1 != len(divider.roles.compartments)
                or divider.width_evidence != order.size.width.evidence):
            return None
        return order.size.height
    stock = getattr(optical, 'tapered_stock', None)
    rim = getattr(stock, 'closing_rim', None)
    if (rim is None or rim.measured_height_px is None or stock.gap.closing is None
            or divider.direction != 1 or len(stock.gap.cores)+2 != len(divider.roles.compartments)):
        return None
    return rim


def strip_review_only(divider, common, authority):
    from .template_photo_frame_collection import PhotoFrameInterpretationScope

    # A supported height on the retained Review subset cannot qualify
    # its failed windows or preempt the independent *complete* proof.
    return (common is not None and common.photo_frame_cross is not None
            and common.photo_frame_cross.interpretation_scope == PhotoFrameInterpretationScope.RETAINED_BEST_REVIEW
            and authority is not None and common.placement_id == authority.placement_id and not common.budget_supported
            and (authority.state == EvidenceState.UNAVAILABLE and isinstance(strip_scan(divider), StripScanProtection)
                 or authority.state == EvidenceState.SUPPORTED and (
                     has_projected_scan(divider) or independent_strip_height(divider) is not None)))


def strip_witnesses_covered(scan, divider, *, field=None):
    intervals = output_intervals(scan)
    single = {}
    if isinstance(scan, (ClosingFieldProtection, TaperedScanProtection)):
        optical = divider.connected_optical
        stock = optical.tapered_stock
        if stock is None:
            return False
        single = seam_sides(scan, divider, stock)

    def contains(ordinal, box):
        if not 1 <= ordinal <= len(scan.intervals):
            return False
        x, y = intervals[ordinal-1]
        if not (x.minimum <= box.top-.5 < box.bottom-.5 <= x.maximum
                and y.minimum <= box.left-.5 < box.right-.5 <= y.maximum):
            return False
        if field is not None:
            field.include(ordinal, box)
        return True

    # A witness touching a wall may lack an ordinal. It is never a vote.
    # Include it on every side it could touch, or decline this scan.
    for item in divider.partition.unassigned:
        if not item.intersected_ordinals or not all(
                contains(i, divider.roles.original_witnesses[item.witness_index][0])
                for i in item.intersected_ordinals if single.get(item.witness_index, i) == i):
            return False
    if isinstance(scan, (ClosingFieldProtection, TaperedScanProtection)):
        divided = divided_contacts(scan, divider, stock)
        if isinstance(scan, ClosingFieldProtection) or divided:
            shared = optical.bounded_scene_read.shared_wall_cells
            if (len(shared) != len(divider.partition.unassigned)
                    or not all(contains(i, divider.roles.original_witnesses[item.witness_index][0])
                               for (_, wall), item in zip(shared, divider.partition.unassigned, strict=True)
                               for i in (wall, wall+1) if wall not in divided
                               and single.get(item.witness_index, i) == i)):
                return False
    if isinstance(scan, ClosingFieldProtection):
        return (stock.closing_field.protection == scan and scan.measured == divider.width_evidence
                and all(contains(r.ordinal, r.cell) for chain in stock.chains+stock.flanks for r in chain))
    if isinstance(scan, InteriorFieldProtection):
        optical = divider.connected_optical
        order = optical.interior_order
        shared = optical.bounded_scene_read.shared_wall_cells
        return (order.field.protection == scan and scan.reserved == divider.roles.reserved_interior
                and len(shared) == len(divider.partition.unassigned)
                and all(contains(i, divider.roles.original_witnesses[item.witness_index][0])
                        for (_, wall), item in zip(shared, divider.partition.unassigned, strict=True)
                        for i in (wall, wall+1))
                and all(contains(r.ordinal, r.cell) for chain in order.chains+order.reverse for r in chain))
    if isinstance(scan, ProjectedScanProtection):
        from .native_projected_scan import _all_inside

        texture = divider.connected_optical.paired_texture
        return (scan == divider.connected_optical.projected_scan.protection and bool(scan.crossings)
                and scan.crossings == texture.projected_band.crossings
                and _all_inside(scan.intervals, divider.roles, texture, scan.cut_indices))
    if isinstance(scan, TaperedScanProtection):
        return (stock.face_order is not None
                and stock.scan is not None and stock.scan.protection == scan
                and all(contains(r.ordinal, r.cell) for chain in (*stock.chains, *stock.flanks) for r in chain)
                and all(contains(f.origin.ordinal, f.origin.cell) and contains(f.origin.ordinal, f.outside)
                        for row in stock.wall_scenes for f in row if f.verified))
    if isinstance(scan, (ProfileScanProtection, TailScanProtection, SurroundProtection)):
        profile = divider.connected_optical.profile_stock
        return (not divider.partition.unassigned
                and all(contains(r.ordinal, r.cell) for chain in (*profile.chains, *profile.reverse_chains)
                        for r in chain)
                and all(contains(f.origin.ordinal, f.origin.cell) and (not f.tip or contains(f.origin.ordinal, f.tip))
                        for row in profile.fronts for f in row))
    texture = divider.strip_width_order if isinstance(scan, ExteriorStripProtection) else divider.signed_strip_order
    return texture is not None and all(contains(r.ordinal, r.cell) for r in texture.confirmed)


def strip_work(history, context, scan):
    bound = [b for fit in history if fit is not None for b in fit.role_bindings if b]
    vertices = sum(len(b.line_evidence.physical_line_region.vertices) for b in bound
                   if b.line_evidence and b.line_evidence.physical_line_region)
    roles = len(history[-1].role_bindings)
    contacts = 0
    if isinstance(scan, (ClosingFieldProtection, TaperedScanProtection)):
        count = len(scan.contact_divisions)+int(scan.visible_seam is not None)
        if count:
            contacts = 128*(len(scan.intervals)+count)
    if isinstance(scan, ClosingFieldProtection):
        rays = sum(len(b.trace_coordinates_px) for pair in (context.competition.best, context.competition.runner_up)
                   if pair for b in pair.direct_bindings)
        return (8192+contacts+128*(rays+len(scan.cuts)+len(context.membership_scope_states)
                +len(context.registration_observation_ids)+len(context.solver_top_observation_ids)
                +len(context.solver_bottom_observation_ids))+128*roles*len(history)+64*vertices
                +64*len(bound)*(1+len(history)))
    if isinstance(scan, InteriorFieldProtection):
        pair = context.competition.best
        rays = sum(len(b.trace_coordinates_px) for b in pair.direct_bindings) if pair else 0
        return (8192+128*(rays+len(scan.cuts)+len(context.membership_scope_states)
                +len(context.registration_observation_ids)+len(context.solver_top_observation_ids)
                +len(context.solver_bottom_observation_ids))+256*roles*len(history)+64*vertices
                +128*len(bound)*(1+len(history)))
    if isinstance(scan, ProjectedScanProtection):
        rays = sum(len(b.trace_coordinates_px) for f in (context.competition.best, context.competition.runner_up)
                   if f for b in f.direct_bindings)
        return (4096+32*len(scan.original_positions)+64*roles*len(history)+128*len(bound)
                +32*vertices+32*rays+64*len(context.membership_scope_states))
    if is_enclosing_strip(scan) or isinstance(scan, (TailScanProtection, SurroundProtection, TaperedScanProtection)):
        dense = sum(len(b.line_evidence.sequence_connection_constraint.trace_coordinates_px)
                    for b in bound if b.line_evidence and b.line_evidence.sequence_connection_constraint)
        # Include both passes even if no immutable connection is shared.
        models = 128*roles*len(history) if not isinstance(scan, ExteriorStripProtection) else 0
        if isinstance(scan, TailScanProtection):
            models += 128*roles*len(history)
        if isinstance(scan, TaperedScanProtection):
            models += 8192 + contacts + 512*roles*len(history) + 64*vertices + 32*roles*(scan.guard+16)
            other = context.competition.runner_up
            if other is not None:
                models += 256*(roles+sum(len(b.trace_coordinates_px) for b in other.direct_bindings))
            # The connection producer already verified the joint physical
            # region. Visit its actual vertices and every localization tail.
            models += 16*dense + 128*sum(1+len(b.line_evidence.effective_physical_line_region.vertices)
                for b in bound if b.line_evidence and b.line_evidence.sequence_connection_constraint)
        return (8192+models+512*roles+256*len(bound)+64*vertices+16*dense+64*len(context.membership_scope_states))
    return (4096+256*roles+48*len(bound)+8*vertices+32*len(context.membership_scope_states)
            +32*sum(len(a.supported_edges) for a in scan.apertures))


def strip_history(member, initial, local, snapshot, propagation, completion, final):
    from .template_bracketed_output import BracketedProtection

    history = BracketedProtection.history(member, initial, local, snapshot, propagation, final)
    if completion is not None:
        history = (*history[:-1], completion.propagation.input_fit, completion.propagation.output_fit, final)
    return history


def _ordered_faces(scan, fit, direct):
    bindings = fit.role_bindings
    if (fit.template.direction != 1 or fit.template.count != len(scan.intervals) or not all(bindings)
            or (bindings[0].observation_id, bindings[-1].observation_id) != scan.terminals
            or len(fit.adjacency_relations) != len(scan.bands)
            or len(set(b.observation_id for b in bindings)) != len(bindings)
            or direct is None or direct.state != EvidenceState.SUPPORTED
            or direct.supported_role_indices != tuple(range(len(bindings)))):
        return False
    for i, rel in enumerate(fit.adjacency_relations, 1):
        if (not isinstance(rel, SeparatorRelation) or not rel.is_measured or rel.relation_ordinal != i
                or rel.signed_gap_interval_px.minimum <= 0 or rel.separator_band_observation_id != scan.bands[i-1]
                or rel.end_edge_observation_id != bindings[2*i-1].observation_id
                or rel.next_start_edge_observation_id != bindings[2*i].observation_id):
            return False
    for i in direct.aperture_domain_required_role_indices:
        binding = bindings[i]
        line = binding.line_evidence
        fact = direct.facts[i]
        if (line is None or line.physical_line_region is None or line.sequence_connection_constraint is not None
                or line.physical_position_offset_px != FiniteInterval(0., 0.) or fact.observation_id != binding.observation_id
                or fact.lane_ordinal != i//2+1 or i in (0, len(bindings)-1)):
            return False
        ap = next((a for a in scan.apertures if a.ordinal == fact.lane_ordinal), None)
        if ap is None or (fact.observation_id, fact.trace_coordinates_px) not in ap.supported_edges:
            return False
        for trace in fact.trace_coordinates_px:
            interval = FiniteInterval(trace-.5, trace+.5)
            position = native_sequence_projection(binding.full_position_interval_px, line.fit_direction_interval_degrees,
                line.reference_trace_px, line.physical_line_region, interval)
            if (not ap.guaranteed.minimum <= interval.minimum <= interval.maximum <= ap.guaranteed.maximum
                    or not ap.length.minimum <= position.minimum <= position.maximum <= ap.length.maximum):
                return False
    return True


def _exterior_supports(scan, phase, context, width):
    """Protect every possible transverse location without claiming the fit search closed."""
    c, fit = context.competition, phase.best
    direct = phase.direct_role_binding_authority
    pair = c.best
    bindings = fit.role_bindings
    if (width is None or width.state != EvidenceState.SUPPORTED or not width.matches_placement(fit)
            or fit.template.direction != 1 or fit.template.count != len(scan.intervals)
            or direct is None or direct.state != EvidenceState.SUPPORTED or direct.aperture_domain_required_role_indices
            or direct.supported_role_indices != tuple(i for i, b in enumerate(bindings) if b)
            or context.terminal_protection is not None
            or context.source_scan_geometry != context.initial_source_scan_geometry
            or not context.membership_scope_states
            or c.status != CrossFitStatus.RESOLVED or c.runner_up is not None or c.failure_kind is not None
            or c.enclosing_output_members or c.guarded_vetoes or c.aperture_aspect_ratio_authority.blocks_cross_resolution
            or pair is None or not pair.direct_pair or pair.boundary_use != OutputBoundaryUse.ENCLOSING_SUPPORT_PAIR
            or pair.conditional_family_ids or pair.measurement_scope_id is not None
            or pair.longitudinal_projection_authority.state != EvidenceState.SUPPORTED):
        return False
    if isinstance(scan, ProfileScanProtection):
        # Leave the individual refinement ambiguity intact. The measured
        # strip must protect every possible visible completion together.
        return (width.basis in (SourceFrameWidthAuthorityBasis.DIRECT_LATTICE_CLOSURE,
                                SourceFrameWidthAuthorityBasis.INDEPENDENT_COMPLETE_FRAMES,
                                SourceFrameWidthAuthorityBasis.RECONCILED_DIRECT_CONSTRAINTS)
                and context.membership_state == MembershipState.COMPLETE and context.membership_projection_complete
                and all(s == MembershipState.COMPLETE for s in context.membership_scope_states)
                and bindings[0] is not None and bindings[-1] is not None and any(bindings[2:-2])
                and all(b is None or scan.intervals[i//2][0].contains(b.canonical_position_px)
                        for i, b in enumerate(bindings)))
    if (width.basis not in (SourceFrameWidthAuthorityBasis.INDEPENDENT_COMPLETE_FRAMES,
                            SourceFrameWidthAuthorityBasis.RECONCILED_DIRECT_CONSTRAINTS)
            or not all(bindings[0:-2:2]) or not bindings[1] or not bindings[-3]
            or bindings[0].line_evidence is None or bindings[0].line_evidence.sequence_connection_constraint is None
            or not bindings[0].line_evidence.sequence_connection_constraint.raw_position_interval_px.contains(
                scan.entry.maximum)
            or not context.local_refinements_closed or context.membership_state != MembershipState.SEARCH_BOUND_EXCEEDED
            or any(s not in (MembershipState.COMPLETE, MembershipState.SEARCH_BOUND_EXCEEDED)
                   for s in context.membership_scope_states)):
        return False
    # A measured gap flanking a uniquely divided wall must itself place the
    # two original faces on the correct sides of that wall.
    for j in scan.divided_walls:
        rel = next((r for r in fit.adjacency_relations if r.relation_ordinal == j), None)
        left, right = bindings[2*j-1:2*j+1]
        wall = scan.walls[j-1]
        if (not isinstance(rel, SeparatorRelation) or not rel.is_measured or rel.signed_gap_interval_px.minimum <= 0
                or not left or not right or left.observation_id != rel.end_edge_observation_id
                or right.observation_id != rel.next_start_edge_observation_id
                or not left.canonical_position_px < wall.minimum < wall.maximum < right.canonical_position_px):
            return False
    return all(not b or scan.intervals[i//2][0].contains(b.canonical_position_px)
               for i, b in enumerate(bindings))


def _surround_anchors(scan, fit, width, context):
    # The local line is never projected as a global aperture edge. Both
    # recorded alternatives remain obligations under the full measured film.
    bindings = fit.role_bindings
    grid = fit.calibrated_nominal_grid_fit_state
    k = 2*scan.partial_ordinal-1
    return (width.basis == SourceFrameWidthAuthorityBasis.DIRECT_LATTICE_CLOSURE
            and fit.template.direction == 1 and fit.template.count == len(scan.intervals)
            and len(bindings) == 2*fit.template.count
            and grid is not None and grid.retained_direct_constraint_rank == 3
            and not grid.optical_compartment_limits and not grid.terminal_limit
            and grid.phase_anchor_role_indices == tuple(i for i, b in enumerate(bindings) if b)
            and grid.phase_anchor_observation_ids == tuple(b.observation_id for b in bindings if b)
            and bindings[k] is not None and bindings[k].observation_id == scan.departure
            and bindings[k+1] is None and bindings[-1] is not None
            and all(not b or (b.use == SequenceBindingUse.PHASE_ANCHOR
                     and scan.intervals[i//2][0].contains(b.canonical_position_px))
                    for i, b in enumerate(bindings))
            and context.local_refinements_closed
            and context.competition.failure_kind == CrossFailureKind.PAIR_SUPPORT_UNAVAILABLE)


def _covered_side(scan, fit):
    projection = fit.longitudinal_projection_authority
    if projection.state == EvidenceState.SUPPORTED:
        return True
    # A local side retains its own role, independent spatial measurements
    # and budget. Only the separate full scan can protect the unseen ends.
    binding, = fit.direct_bindings
    return (isinstance(scan, SurroundProtection)
            and projection.state == EvidenceState.UNAVAILABLE
            and projection.failure_kind == CrossLongitudinalProjectionFailureKind.COMPLETE_TEMPLATE_DOMAIN_SUPPORT_UNAVAILABLE
            and binding.role_authorized and binding.has_independent_spatial_support
            and projection.supporting_observation_ids == (binding.observation_id,)
            and projection.template_domain_count == len(scan.intervals)
            and len(projection.supported_domain_ordinals_by_candidate) == 1
            and len(projection.supported_domain_ordinals_by_candidate[0]) >= projection.required_independent_domain_count)


def _opposed_supports(scan, phase, context, width):
    """Two opposed, singly measured sides must each retain their own aperture."""
    fit, direct = phase.best, phase.direct_role_binding_authority
    cross = context.competition
    choices = cross.best, cross.runner_up
    geometry = context.source_scan_geometry
    h = geometry.height_state.extent_projection_px()
    ratio = cross.aperture_aspect_ratio_authority
    if width is None or width.state != EvidenceState.SUPPORTED or not width.matches_placement(fit):
        return False
    surround = isinstance(scan, SurroundProtection)
    if surround:
        if not _surround_anchors(scan, fit, width, context):
            return False
    elif not (width.basis == SourceFrameWidthAuthorityBasis.MEASURED_PROFILE_PAIR
              and width.partition_width == scan.measured and width.supporting_frame_ordinals == scan.width_ordinals
              and TailWidth(scan).matches_fit(fit, complete=True)
              and cross.failure_kind == CrossFailureKind.PHYSICAL_GROUP_UNAVAILABLE):
        return False
    return (direct is not None and direct.state == EvidenceState.SUPPORTED
            and not direct.aperture_domain_required_role_indices
            and direct.supported_role_indices == fit.calibrated_nominal_grid_fit_state.phase_anchor_role_indices
            and context.terminal_protection is None and context.initial_source_scan_geometry == geometry
            and context.cross_input.template == fit.template
            and h.minimum <= scan.height.minimum < scan.height.maximum <= h.maximum
            and context.membership_projection_complete and context.membership_state == MembershipState.COMPLETE
            and bool(context.membership_scope_states)
            and all(s == MembershipState.COMPLETE for s in context.membership_scope_states)
            and cross.status == CrossFitStatus.UNRESOLVED
            and not cross.enclosing_output_members and not cross.guarded_vetoes
            and ratio.state == EvidenceState.SUPPORTED and not ratio.blocks_cross_resolution
            and ratio.width_authority_basis == width.basis and ratio.width_observation_ids == width.observation_ids
            and ratio.effective_height_px == h
            and all(f is not None and f.single_side_inferred and len(f.direct_bindings) == 1
                    and f.boundary_use == OutputBoundaryUse.APERTURE_PAIR
                    and f.height_inference_basis == CrossHeightInferenceBasis.APERTURE_ASPECT_RATIO
                    and not f.conditional_family_ids and f.measurement_scope_id is None
                    and _covered_side(scan, f)
                    and set(scan.height_ids).isdisjoint(f.bound_observation_ids) for f in choices)
            and {f.direct_bindings[0].role for f in choices} == {BoundaryRole.TOP, BoundaryRole.BOTTOM}
            and set(cross.best.bound_observation_ids).isdisjoint(cross.runner_up.bound_observation_ids))


def _tapered_supports(scan, phase, context, width):
    """A full visible scan can cover missing Cross fits, never a missing photo identity."""
    fit = phase.best
    direct = phase.direct_role_binding_authority
    if (fit.template.direction != 1 or fit.template.count != len(scan.intervals)
            or context.output_source_geometry.fixed_output_size.maximum_width_px > scan.maximum_width_px
            or width.basis not in (SourceFrameWidthAuthorityBasis.RECONCILED_DIRECT_CONSTRAINTS,
                                   SourceFrameWidthAuthorityBasis.INDEPENDENT_COMPLETE_FRAMES)
            or direct is None or direct.state != EvidenceState.SUPPORTED or direct.aperture_domain_required_role_indices
            or direct.supported_role_indices != tuple(i for i, b in enumerate(fit.role_bindings) if b)
            or len(fit.adjacency_relations)+1 != len(scan.intervals)
            or fit.template.frame_height_px is None
            or not fit.template.frame_height_px.minimum <= scan.height.minimum < scan.height.maximum <= fit.template.frame_height_px.maximum):
        return False
    return (set(scan.height_ids).isdisjoint(width.observation_ids)
            and all(b is None or b.observation_id not in scan.terminals for b in fit.role_bindings)
            and all(isinstance(r, SeparatorRelation) and r.relation_ordinal == i
                    and (not r.is_measured or r.signed_gap_interval_px.minimum > 0)
                    for i, r in enumerate(fit.adjacency_relations, 1))
            and all(set(scan.height_ids).isdisjoint(f.bound_observation_ids)
                    for f in (context.competition.best, context.competition.runner_up)))


def strip_supports(scan, phase, context, width):
    if isinstance(scan, ClosingFieldProtection):
        from .template_closing_field import closing_supports

        return closing_supports(scan, phase, context, width)
    if isinstance(scan, InteriorFieldProtection):
        from .template_interior_field import field_supports

        return field_supports(scan, phase, context, width)
    if isinstance(scan, ProjectedScanProtection):
        from .template_projected_output import projected_supports

        return projected_supports(scan, phase, context, width)
    if isinstance(scan, (TailScanProtection, SurroundProtection)):
        return _opposed_supports(scan, phase, context, width)
    if is_enclosing_strip(scan):
        return _exterior_supports(scan, phase, context, width)
    c = context.competition
    # Keep the incomplete registration as such. No inference from the number
    # or ranking of fitted pairs is used to bound the possible visible film.
    return (width is not None and width.state == EvidenceState.SUPPORTED
            and width.matches_placement(phase.best)
            and context.terminal_protection is None and context.local_refinements_closed
            and context.source_scan_geometry == context.initial_source_scan_geometry
            and context.membership_state in (MembershipState.COMPLETE, MembershipState.SEARCH_BOUND_EXCEEDED)
            and bool(context.membership_scope_states) and all(
                s in (MembershipState.COMPLETE, MembershipState.SEARCH_BOUND_EXCEEDED) for s in context.membership_scope_states)
            and c.status == CrossFitStatus.UNRESOLVED and c.failure_kind == CrossFailureKind.NON_EQUIVALENT_FITS
            and not c.aperture_aspect_ratio_authority.blocks_cross_resolution
            and not c.enclosing_output_members and not c.guarded_vetoes
            and all(f and f.direct_pair and f.boundary_use == OutputBoundaryUse.APERTURE_PAIR
                    and not f.conditional_family_ids and f.measurement_scope_id is None for f in (c.best, c.runner_up))
            and (_tapered_supports(scan, phase, context, width) if isinstance(scan, TaperedScanProtection)
                 else width.basis == SourceFrameWidthAuthorityBasis.INDEPENDENT_COMPLETE_FRAMES
                 and _ordered_faces(scan, phase.best, phase.direct_role_binding_authority)))


def strip_history_protection(scan, history, refuted, propagation, phase, width, association, context=None):
    if isinstance(scan, ClosingFieldProtection):
        from .template_closing_field import closing_history

        spans = () if refuted or context is None else closing_history(scan, history, association, context)
        if spans and scan.visible_seam is not None:
            spans = scan.visible_seam.preserve_adjacency(spans, phase)
        return spans, ()
    if isinstance(scan, InteriorFieldProtection):
        from .template_interior_field import field_history

        return (() if refuted else field_history(scan, history, association)), ()
    if isinstance(scan, ProjectedScanProtection):
        from .template_projected_output import projected_history

        return (() if refuted else projected_history(scan, history)), ()
    local = (local_coordinate_proofs(history, propagation, phase, width, association)
             if isinstance(scan, TaperedScanProtection) else ())
    if local:
        local = stock_prediction_guards(scan, local, propagation.input_fit, propagation.output_fit)
    spans = _strip_history_bounds(scan, history, refuted, local)
    if spans and isinstance(scan, TaperedScanProtection) and scan.visible_seam is not None:
        spans = scan.visible_seam.preserve_adjacency(spans, phase)
    return spans, local


def strip_history_bounds(scan, history, refuted):
    return _strip_history_bounds(scan, history, refuted, ())


def _strip_history_bounds(scan, history, refuted, local):
    from .template_bracketed_output import anchored_grid_span

    # A superseded, unbound Grid coordinate is not a measured endpoint.
    # Every actual binding must either be independently refuted in its
    # original role or preserved, including its entire tilted line family.
    final = history[-1]
    local_roles = {p.role_index: p for p in local}
    retired = {(x.role_index, x.observation_id) for x in refuted}
    exterior = isinstance(scan, ExteriorStripProtection)
    tapered = isinstance(scan, TaperedScanProtection)
    tail = isinstance(scan, TailScanProtection)
    tail_width = TailWidth(scan) if tail else None
    profile = isinstance(scan, (ProfileScanProtection, TailScanProtection, SurroundProtection))
    retain_retired = tail or tapered or isinstance(scan, SurroundProtection)
    if is_enclosing_strip(scan) and retired:
        return ()
    extents = [[x.minimum, x.maximum] for x, _ in output_intervals(scan)]
    original_grid = [v.copy() for v in extents] if tail else None
    t = FiniteInterval(-.5, scan.source_shape[1]-.5) if profile or tapered else scan.intervals[0][1]
    guard = scan.guard if profile or tapered else 0
    seen = set()
    for fit in history:
        if fit is None:
            continue
        if fit.template != final.template or len(fit.role_bindings) != len(final.role_bindings):
            return ()
        if profile or tapered:
            # Keep every calibrated prediction and all bound endpoints. A
            # free, pre-Grid prediction on a short roll must share its own
            # measured compartment. No native or output polygon is clipped.
            spans = fit.model_full_role_intervals_px
            if len(spans) != 2*len(extents):
                return ()
            # Select the anchors independently for each historical model.
            # The observing inner frame can differ between two live fits.
            end_index = None
            if tail and any(fit.role_bindings) and tail_width.matches_fit(fit, complete=True):
                end_index = fit.calibrated_nominal_grid_fit_state.phase_anchor_role_indices[1]
            for i, span in enumerate(spans):
                model_guard = None
                if tapered and fit.role_bindings[i] is None:
                    # A prediction has no measured position. Both actual
                    # projections and every earlier binding are kept below.
                    continue
                if tapered and fit is not final and i in local_roles:
                    # Only the independently reconstructed copy of the
                    # unbound marginal has no physical endpoint of its own.
                    span = observed_extent(fit, i)
                    if fit.calibrated_nominal_grid_fit_state is None:
                        model_guard = local_roles[i].stock_guard
                if end_index is not None and i >= 2 and fit.role_bindings[i] is None:
                    low, high = original_grid[i//2]
                    low, high = min(low, span.minimum-guard), max(high, span.maximum+guard)
                    if not -.5 < low < high < scan.source_shape[0]-.5:
                        return ()
                    original_grid[i//2] = [low, high]
                    span = anchored_grid_span(fit, i, span, end_index=end_index)
                    if span is None:
                        return ()
                elif tail and not fit.role_bindings[i] and fit.calibrated_nominal_grid_fit_state is None:
                    limit = scan.intervals[i//2][0]
                    lower, upper = max(span.minimum, limit.minimum), min(span.maximum, limit.maximum)
                    if (fit.adjacency_relations or fit.phase_lattice_fit.direction != 1
                            or not lower <= fit.model_role_positions_px[i] <= upper):
                        return ()
                    span = FiniteInterval(lower, upper)
                low, high = extents[i//2]
                if model_guard is not None:
                    # Never change the native guard, or the new Grid or output
                    # projection. Only the old model's own pad can be stock.
                    native = fit.role_bindings[i].full_position_interval_px
                    low = min(low, span.minimum, native.minimum-guard, model_guard.minimum)
                    high = max(high, span.maximum, native.maximum+guard, model_guard.maximum)
                else:
                    low, high = min(low, span.minimum-guard), max(high, span.maximum+guard)
                if not -.5 < low < high < scan.source_shape[0]-.5:
                    return ()
                extents[i//2] = [low, high]
        for i, b in enumerate(fit.role_bindings):
            if b is None or not retain_retired and (i, b.observation_id) in retired:
                continue
            if (i, id(b)) in seen:
                continue
            seen.add((i, id(b)))
            line = b.line_evidence
            current = final.role_bindings[i]
            if (line is None or line.physical_line_region is None
                    or line.physical_position_offset_px != FiniteInterval(0., 0.)
                    or line.observation_id != b.observation_id):
                return ()
            if tapered:
                # Even a removed role must match the physical photo and
                # keeps its raw protection. A new identity cannot take its place.
                if (not scan.intervals[i//2][0].contains(b.canonical_position_px)
                        or b.observation_id in scan.terminals
                        or current is not None and current.observation_id != b.observation_id):
                    return ()
            elif retain_retired and current is None and (i, b.observation_id) in retired:
                # A refuted role never votes. Even here we preserve its
                # entire raw line projection as an additional obligation.
                if not scan.intervals[i//2][0].contains(b.canonical_position_px):
                    return ()
            elif current is None or current.observation_id != b.observation_id:
                # Only a retired outer edge may remain unbound. The independent
                # end contact must match it and its full projection is retained.
                if (not exterior or current is not None or i != len(final.role_bindings)-1
                        or not scan.exit.contains(b.canonical_position_px)):
                    return ()
            low, high = extents[i//2]
            p = b.full_position_interval_px
            connection = line.sequence_connection_constraint
            if connection is not None and tapered:
                if connection.original_physical_line_region != line.physical_line_region:
                    return ()
                raw = connection.raw_position_interval_px
                low, high = min(low, raw.minimum), max(high, raw.maximum)
            elif connection is not None:
                # Same rule as the original placement: the connection's
                # statistical search span is not a displacement. Keep all raw
                # intervals, the original physical family and the full fit.
                if (not exterior or i != 0 or scan.entry.maximum > b.canonical_position_px
                        or not connection.raw_position_interval_px.contains(scan.entry.minimum)):
                    return ()
                raw = connection.raw_position_interval_px
                low, high = min(low, raw.minimum), max(high, raw.maximum)
                p = line.fit_position_interval_px
            q = native_sequence_projection(p, line.fit_direction_interval_degrees, line.reference_trace_px,
                                           line.physical_line_region, t)
            if tapered and connection is not None:
                # Keep both full-raster line families and all localization
                # tails. Only the extra measurement kernel needs a trace site.
                low, high = min(low, q.minimum), max(high, q.maximum)
                dense = connection.localization_enclosure_intervals_px or connection.trace_position_intervals_px
                protected = connection.position_protection_interval_px
                low = min(low, min(protected.minimum, min(span.minimum for span in dense))-guard)
                high = max(high, max(protected.maximum, max(span.maximum for span in dense))+guard)
                args = p, line.fit_direction_interval_degrees, line.reference_trace_px, line.effective_physical_line_region
                q = native_sequence_projection(*args, t)
                low, high = min(low, q.minimum), max(high, q.maximum)
                band = scan.intervals[i//2][1]
                traces = connection.trace_coordinates_px
                if band.minimum <= traces[0]-.5 and traces[-1]+.5 <= band.maximum:
                    q = native_sequence_projection(*args, band)
            low, high = min(low, min(p.minimum, q.minimum)-guard), max(high, max(p.maximum, q.maximum)+guard)
            if not -.5 < low < high < scan.source_shape[0]-.5:
                return ()
            extents[i//2] = [low, high]
    if tail:
        # Only two measured walls can indicate excess. Keep the first slot
        # and the complete union of native lines, raw guards and prior fits.
        walls = (*scan.walls, scan.terminal)
        for j in range(1, len(extents)):
            low, high = extents[j]
            a, b = original_grid[j]
            original = FiniteInterval(min(low, a), max(high, b))
            limited = trim_measured_excess(original, FiniteInterval(low, high), walls[j-1], walls[j])
            extents[j] = [limited.minimum, limited.maximum]
    return tuple(FiniteInterval(*e) for e in extents)


def enclosing_obligations(scan, placement, originals):
    if (not is_enclosing_strip(scan)
            or placement.enclosing_support_aperture_authority.state != EvidenceState.SUPPORTED
            or placement.native_support_connections or placement.native_support_protections
            or placement.photo_frame_measurement_scope is not None):
        return ()
    return tuple(o.mandatory_source_footprint for o in originals)


def strip_output_source(scan, source, *, context=None):
    """Consume independent strip measurements and preserve the original Cross source for replay."""
    if isinstance(scan, ClosingFieldProtection):
        from .template_closing_field import closing_source

        return closing_source(scan, source)
    if isinstance(scan, InteriorFieldProtection):
        from .template_interior_field import separated_side

        if context is None or context.output_source_geometry != source or separated_side(scan, context) is None:
            raise ValueError("a local Cross height can only be superseded by its own original scanner evidence")
        source = context.initial_source_scan_geometry
    elif not isinstance(scan, (TaperedScanProtection, ProjectedScanProtection)):
        return source
    from .source_geometry import SourceScanGeometry

    height = source.height_state.intersect_observed_extent(scan.height, observation_ids=scan.height_ids)
    return SourceScanGeometry.from_axis_states(source.frame_spec, source.width_state, height,
                                               scale_authority=source.scale_authority)


def strip_original_placement(scan, placement, context):
    """Keep the pre-measurement size for replay of both original projections."""
    if not isinstance(scan, (TaperedScanProtection, ProjectedScanProtection, InteriorFieldProtection, ClosingFieldProtection)):
        return placement
    return replace(placement, source_scan_geometry=context.output_source_geometry)


def measured_strip_windows(scan, placement, originals, *, replay_source=None, intervals=(), context=None):
    """Rebuild candidate windows with the independent measured height, preserving both parent projections."""
    if not isinstance(scan, (TaperedScanProtection, ProjectedScanProtection, InteriorFieldProtection, ClosingFieldProtection)):
        return placement, originals
    from .template_output import _fixed_source_window, template_direct_use_budget_assessment

    before = placement.source_scan_geometry
    if (placement.cross_fit.boundary_use != OutputBoundaryUse.APERTURE_PAIR
            or before.height_state.observation_ids and not isinstance(scan, InteriorFieldProtection)
            or len(originals) != len(scan.intervals)
            or any(o.fixed_size != before.fixed_output_size or o.enclosing_support_aperture_risk is not None
                   or o.native_compartment_protection is not None or o.compartment_window is not None
                   or o.balanced_review_width for o in originals)):
        return placement, ()
    if isinstance(scan, InteriorFieldProtection):
        from .template_interior_field import original_field_obligations

        if context is None or not original_field_obligations(scan, originals, context):
            return placement, ()
    source = strip_output_source(scan, before, context=context)
    if replay_source is not None:
        # Geometry IDs are assigned inside a source-local identity scope.
        # Restore a recorded name only after checking both physical states.
        if replace(source, geometry_id=replay_source.geometry_id) != replay_source:
            raise ValueError("strip replay changed the measured source geometry")
        source = replay_source
    measured = replace(placement, source_scan_geometry=source)
    if isinstance(scan, ClosingFieldProtection):
        from .template_closing_field import closing_windows

        rows = closing_windows(scan, measured, originals, intervals)
        budgets = tuple(template_direct_use_budget_assessment(measured, row) for row in rows)
        return measured, rows if scan.preserves_originals(measured, rows, budgets) else ()
    if isinstance(scan, ProjectedScanProtection):
        from .template_projected_output import condition_projected_rows

        rows = condition_projected_rows(scan, placement, originals, measured, intervals)
        budgets = tuple(template_direct_use_budget_assessment(measured, row) for row in rows)
        return measured, rows if scan.preserves_originals(measured, rows, budgets) else ()
    rows = []
    for frame, row in zip(measured.frames, originals, strict=True):
        requested, required, facts = _fixed_source_window(measured, frame, row.mandatory_source_footprint,
                                                         row.source_extent, row.sampling_authority_box)
        rows.append(replace(row, fixed_size=source.fixed_output_size, requested_source_footprint=requested,
                            required_source_footprint=required, saturation_facts=facts))
    budgets = tuple(template_direct_use_budget_assessment(measured, row) for row in rows)
    return measured, tuple(rows) if scan.preserves_originals(measured, rows, budgets) else ()


def covered_strip_rows(scan, measured, resized, intervals):
    from .native_compartment_output import _cover_measured_intervals

    if not intervals or not resized:
        return ()
    if isinstance(scan, (ProjectedScanProtection, ClosingFieldProtection)):
        return resized
    return _cover_measured_intervals(measured, resized, intervals)


def strip_prior_supported(scan, placement, originals, budgets, intervals):
    if isinstance(scan, ProjectedScanProtection):
        from .template_projected_output import projected_originals

        return (len(budgets) == len(originals)
                and all(row.geometry_id == budget.geometry_id and row.envelope.boundary_use == budget.boundary_use
                        for row, budget in zip(originals, budgets, strict=True))
                and projected_originals(scan, placement, originals, intervals))
    return scan.preserves_originals(placement, originals, budgets)


def alternative_obligations(scan, placement, originals, context, *, intervals=()):
    """Reproject the other recorded pair without changing either original H or W."""
    from .template_output import (
        _output_footprint_from_geometry, joint_placement_envelope, template_direct_use_budget_assessment,
    )
    from .template_placement import compose_format_placement
    from .template_feasible_geometry import project_format_placement

    if (placement.native_support_connections or placement.native_support_protections
            or placement.photo_frame_measurement_scope is not None):
        return ()
    if is_enclosing_strip(scan):
        return ()
    if isinstance(scan, ClosingFieldProtection):
        from .template_closing_field import exterior_obligations

        band = exterior_obligations(scan, context)
        if band is None:
            return ()
        # A local pair entirely on scanner background cannot extrapolate a
        # photo across the roll. Preserve all of its actual trace readings.
        axis = int(scan.width_axis == BoundaryAxis.Y)
        return tuple(row.mandatory_source_footprint+tuple((t, y) if not axis else (y, t)
                     for y in (band.minimum, band.maximum) for t in (x.minimum, x.maximum))
                     for row, (x, _) in zip(originals, output_intervals(scan), strict=True))
    if isinstance(scan, InteriorFieldProtection):
        from .template_interior_field import original_field_obligations

        return original_field_obligations(scan, originals, context)
    alternate = compose_format_placement(lane_id=placement.lane_id, frame_spec=placement.frame_spec,
        source_scan_geometry=placement.source_scan_geometry, sequence_fit=placement.sequence_fit,
        global_lattice_authority=placement.global_lattice_authority, cross_fit=context.competition.runner_up,
        width_axis=placement.width_axis, height_axis=placement.height_axis,
        width_authority_px=placement.width_authority_px, height_authority_px=placement.height_authority_px,
        terminal_stock_protections=placement.terminal_stock_protections,
        template=placement.sequence_fit.template, placement_id=placement.placement_id+":alternate")
    if alternate.enclosing_support_aperture_authority.state == EvidenceState.CONTRADICTED:
        return ()
    projected = project_format_placement(alternate)
    rows = tuple(_output_footprint_from_geometry(alternate, projected, frame=frame,
        envelope=joint_placement_envelope(alternate, projected, frame.lane_ordinal),
        source_extent=row.source_extent, authority=row.sampling_authority_box,
        authority_profile_id=row.authority_profile_id) for frame, row in zip(alternate.frames, originals, strict=True))
    budgets = tuple(template_direct_use_budget_assessment(alternate, row) for row in rows)
    if (not strip_prior_supported(scan, alternate, rows, budgets, intervals)
            or not measured_strip_windows(scan, alternate, rows, intervals=intervals)[1]):
        return ()
    return tuple(row.mandatory_source_footprint for row in rows)


def distant_cross_extrapolations(scan, context, alternate):
    """Find whole windows outside the alternate pair's measured trace span.

    The four connected borders provide a per-column exterior certificate for
    every possible window. Only a remote extrapolation into that exterior is
    eligible. Keep the full alternate projection for provenance and replay.
    """
    if (not isinstance(scan, TaperedScanProtection) or len(alternate) != len(scan.intervals)
            or context is None or not context.local_refinements_closed):
        return ()
    pair = context.competition.runner_up
    if (pair is None or not pair.direct_pair or pair.boundary_use != OutputBoundaryUse.APERTURE_PAIR
            or pair.conditional_family_ids or pair.measurement_scope_id is not None
            or len(pair.direct_bindings) != 2
            or {b.role for b in pair.direct_bindings} != {BoundaryRole.TOP, BoundaryRole.BOTTOM}):
        return ()
    spans = []
    traces = []
    for binding in pair.direct_bindings:
        if (binding.evidence != CrossEvidence.DIRECT or not binding.role_authorized
                or binding.independent_support_region_count < MINIMUM_INDEPENDENT_SUPPORT_REGIONS
                or not binding.trace_coordinates_px or not binding.trace_position_intervals_px
                or len(binding.trace_position_intervals_px) != len(binding.trace_coordinates_px)):
            return ()
        traces.extend(binding.trace_coordinates_px)
        spans.extend((binding.full_interval_px, *binding.trace_position_intervals_px))
    first, last = min(traces)-.5, max(traces)+.5
    low, high = min(v.minimum for v in spans), max(v.maximum for v in spans)
    axis = int(scan.width_axis == BoundaryAxis.Y)
    guard = scan.guard
    result = []
    for i, (points, (_, y), (a, b)) in enumerate(zip(
            alternate, scan.intervals, scan.column_ranges, strict=True), 1):
        if (not points or not (last+guard < a-.5 or first-guard > b-.5)
                or low-guard < y.minimum or high+guard > y.maximum
                or any(not a-.5 <= p[axis] <= b-.5 for p in points)):
            continue
        start, stop = min(p[1-axis] for p in points), max(p[1-axis] for p in points)
        if (-.5 <= start < y.maximum and y.minimum < stop <= scan.source_shape[1]-.5
                and (start < y.minimum-guard or stop > y.maximum+guard)):
            result.append(i)
    return tuple(result)


@dataclass(frozen=True, slots=True)
class StripMemberProtection:
    scan: (StripScanProtection | ExteriorStripProtection | ProfileScanProtection | TailScanProtection
           | SurroundProtection | TaperedScanProtection | ProjectedScanProtection | InteriorFieldProtection
           | ClosingFieldProtection)
    original_lengths: tuple[FiniteInterval, ...]
    alternate_mandatory: tuple[tuple[tuple[float, float], ...], ...]
    enclosing_mandatory: tuple[tuple[tuple[float, float], ...], ...] = ()
    local_coordinates: tuple[LocalCoordinateProof, ...] = ()
    transverse: FiniteInterval | None = None
    distant_cross_ordinals: tuple[int, ...] = ()

    def __post_init__(self):
        if self.distant_cross_ordinals and (
                not isinstance(self.scan, TaperedScanProtection)
                or self.distant_cross_ordinals != tuple(sorted(set(self.distant_cross_ordinals)))
                or any(type(i) is not int or not 1 <= i <= len(self.scan.intervals)
                       for i in self.distant_cross_ordinals)):
            raise ValueError("remote alternate Cross requires the complete measured scanner windows")
        if self.transverse is not None and not isinstance(self.scan, ProjectedScanProtection):
            raise ValueError("only the closed projected scan registers all transverse peaks")
        if self.local_coordinates and (not isinstance(self.scan, TaperedScanProtection)
                or tuple(p.role_index for p in self.local_coordinates)
                   != tuple(sorted({p.role_index for p in self.local_coordinates}))
                or any(not 0 <= p.role_index < 2*len(self.scan.intervals) for p in self.local_coordinates)):
            raise ValueError("local coordinate proof lost its ordered original strip")

    @property
    def intervals(self):
        axis = int(self.scan.width_axis == BoundaryAxis.Y)
        result = []
        exterior = is_enclosing_strip(self.scan)
        obligations = self.enclosing_mandatory if exterior else self.alternate_mandatory
        if ((self.alternate_mandatory if exterior else self.enclosing_mandatory)
                or not len(self.original_lengths) == len(obligations) == len(self.scan.intervals)):
            return ()
        if isinstance(self.scan, ProjectedScanProtection):
            band = self.scan.intervals[0][1]
            terminal = dict(self.scan.original_positions).get(self.scan.scanner_edge)
            if (self.transverse is None or not self.scan.crossings or any(not points for points in obligations)
                    or terminal is None or terminal.maximum > self.original_lengths[-1].maximum
                    or terminal.minimum < self.original_lengths[-1].minimum
                    or self.transverse.minimum > band.minimum or self.transverse.maximum < band.maximum
                    or any(x.minimum > cell.minimum or x.maximum < cell.maximum
                           for x, cell in zip(self.original_lengths, self.scan.chambers, strict=True))):
                return ()
            return tuple((x, self.transverse) for x in self.original_lengths)
        distant = frozenset(self.distant_cross_ordinals)
        for (x, y), history, points in zip(output_intervals(self.scan), self.original_lengths,
                                          obligations, strict=True):
            if not points or not history.minimum <= x.minimum < x.maximum <= history.maximum:
                return ()
            long = [p[axis] for p in points]
            short = [p[1-axis] for p in points]
            low, high = min(short), max(short)
            if len(result)+1 in distant:
                # The entire scanner band and a further local half-kernel
                # stay protected. The primary polygon is added unmodified.
                low = max(low, y.minimum-self.scan.guard)
                high = min(high, y.maximum+self.scan.guard)
            result.append((FiniteInterval(min(history.minimum, min(long)), max(history.maximum, max(long))),
                           FiniteInterval(min(y.minimum, low), max(y.maximum, high))))
        if isinstance(self.scan, SurroundProtection) and any(
                x.minimum < d.minimum or x.maximum > d.maximum
                for (x, _), d in zip(result, self.scan.domains, strict=True)):
            return ()
        return tuple(result)
