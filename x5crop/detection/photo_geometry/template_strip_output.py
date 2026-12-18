"""Condition unresolved transverse fits on an independently measured entire visible strip."""

from dataclasses import dataclass

from ...domain import EvidenceState, FiniteInterval
from .model import BoundaryAxis
from .native_strip_scan import StripScanProtection
from .output_model import OutputBoundaryUse
from .template_cross_model import CrossFailureKind, CrossFitStatus
from .template_family_membership import MembershipState
from .template_model import SeparatorRelation, SourceFrameWidthAuthorityBasis
from .template_photo_support import native_sequence_projection


def strip_scan(divider):
    optical = getattr(divider, 'connected_optical', None)
    read = getattr(optical, 'strip_scan', None)
    return None if read is None else read.protection


def strip_review_only(divider, common, authority):
    from .template_photo_frame_collection import PhotoFrameInterpretationScope

    return (strip_scan(divider) is not None and common is not None and common.photo_frame_cross is not None
            and common.photo_frame_cross.interpretation_scope == PhotoFrameInterpretationScope.RETAINED_BEST_REVIEW
            and authority is not None and authority.state == EvidenceState.UNAVAILABLE
            and common.placement_id == authority.placement_id and not common.budget_supported)


def strip_witnesses_covered(scan, divider):
    def contains(ordinal, box):
        if not 1 <= ordinal <= len(scan.intervals):
            return False
        x, y = scan.intervals[ordinal-1]
        return (x.minimum <= box.top-.5 < box.bottom-.5 <= x.maximum
                and y.minimum <= box.left-.5 < box.right-.5 <= y.maximum)

    # A witness touching a wall may lack an ordinal. It is never a vote.
    # Include it on every side it could touch, or decline this scan.
    for item in divider.partition.unassigned:
        if not item.intersected_ordinals or not all(
                contains(i, divider.roles.original_witnesses[item.witness_index][0])
                for i in item.intersected_ordinals):
            return False
    return all(contains(r.ordinal, r.cell) for r in divider.signed_strip_order.confirmed)


def strip_work(history, context, scan):
    bound = [b for fit in history if fit is not None for b in fit.role_bindings if b]
    vertices = sum(len(b.line_evidence.physical_line_region.vertices) for b in bound
                   if b.line_evidence and b.line_evidence.physical_line_region)
    roles = len(history[-1].role_bindings)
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


def strip_supports(scan, phase, context, width):
    c = context.competition
    # Keep the incomplete registration as such. No inference from the number
    # or ranking of fitted pairs is used to bound the possible visible film.
    return (width is not None and width.state == EvidenceState.SUPPORTED
            and width.basis == SourceFrameWidthAuthorityBasis.INDEPENDENT_COMPLETE_FRAMES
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
            and _ordered_faces(scan, phase.best, phase.direct_role_binding_authority))


def strip_history_bounds(scan, history, refuted):
    # A superseded, unbound Grid coordinate is not a measured endpoint.
    # Every actual binding must either be independently refuted in its
    # original role or preserved, including its entire tilted line family.
    final = history[-1]
    retired = {(x.role_index, x.observation_id) for x in refuted}
    extents = [[x.minimum, x.maximum] for x, _ in scan.intervals]
    t = scan.intervals[0][1]
    for fit in history:
        if fit is None:
            continue
        if fit.template != final.template or len(fit.role_bindings) != len(final.role_bindings):
            return ()
        for i, b in enumerate(fit.role_bindings):
            if b is None or (i, b.observation_id) in retired:
                continue
            line = b.line_evidence
            if (b.observation_id != final.role_bindings[i].observation_id or line is None
                    or line.physical_line_region is None or line.sequence_connection_constraint is not None
                    or line.physical_position_offset_px != FiniteInterval(0., 0.)
                    or line.observation_id != b.observation_id):
                return ()
            low, high = extents[i//2]
            p = b.full_position_interval_px
            q = native_sequence_projection(p, line.fit_direction_interval_degrees, line.reference_trace_px,
                                           line.physical_line_region, t)
            low, high = min(low, p.minimum, q.minimum), max(high, p.maximum, q.maximum)
            if not -.5 < low < high < scan.source_shape[0]-.5:
                return ()
            extents[i//2] = [low, high]
    return tuple(FiniteInterval(*e) for e in extents)


def alternative_obligations(scan, placement, originals, context):
    """Reproject the other recorded pair without changing either original H or W."""
    from .template_output import (
        _output_footprint_from_geometry, joint_placement_envelope, template_direct_use_budget_assessment,
    )
    from .template_placement import compose_format_placement
    from .template_feasible_geometry import project_format_placement

    if (placement.native_support_connections or placement.native_support_protections
            or placement.photo_frame_measurement_scope is not None):
        return ()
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
    if not scan.preserves_originals(alternate, rows, budgets):
        return ()
    return tuple(row.mandatory_source_footprint for row in rows)


@dataclass(frozen=True, slots=True)
class StripMemberProtection:
    scan: StripScanProtection
    original_lengths: tuple[FiniteInterval, ...]
    alternate_mandatory: tuple[tuple[tuple[float, float], ...], ...]

    @property
    def intervals(self):
        axis = int(self.scan.width_axis == BoundaryAxis.Y)
        result = []
        if not len(self.original_lengths) == len(self.alternate_mandatory) == len(self.scan.intervals):
            return ()
        for (x, y), history, points in zip(self.scan.intervals, self.original_lengths,
                                          self.alternate_mandatory, strict=True):
            if not points or not history.minimum <= x.minimum < x.maximum <= history.maximum:
                return ()
            long = [p[axis] for p in points]
            short = [p[1-axis] for p in points]
            result.append((FiniteInterval(min(history.minimum, min(long)), max(history.maximum, max(long))),
                           FiniteInterval(min(y.minimum, min(short)), max(y.maximum, max(short)))))
        return tuple(result)
