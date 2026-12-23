"""Output obligations for a stock seam that disappears before the end of the scan."""

from ...domain import EvidenceState, FiniteInterval
from .model import BoundaryAxis, BoundaryRole, SPATIAL_SUPPORT_REGION_COUNT
from .native_closing_field import ClosingFieldProtection
from .native_wall_contacts import output_intervals
from .output_model import OutputBoundaryUse
from .source_geometry import SourceScanGeometry
from .template_adjacency_coverage import AdjacencyCoverageState
from .template_adjacency_topology import AdjacencyContinuityFailureKind, AdjacencyContinuityKind
from .template_cross_model import (
    CrossFailureKind, CrossFitStatus, CrossHeightInferenceBasis, CrossLongitudinalProjectionFailureKind,
)
from .template_family_membership import MembershipState
from .template_local_protection import _copied, observed_extent
from .template_model import SeparatorRelation, SequenceBindingUse, SourceFrameWidthAuthorityBasis
from .template_photo_support import native_sequence_projection


def _inside(outer, inner):
    return outer is not None and inner is not None and outer.minimum <= inner.minimum <= inner.maximum <= outer.maximum


def closing_continuity(scan, phase, adjacency):
    """Keep the signed gap unresolved. Only the two matching photos may share its full envelope."""
    from .template_phase_refinement import conditional_phase_support_failure

    if (not isinstance(scan, ClosingFieldProtection) or adjacency.state != EvidenceState.UNAVAILABLE
            or adjacency.registered_role_associations or adjacency.fit != phase.best
            or adjacency.direct_role_authority.state != EvidenceState.SUPPORTED
            or phase.adjacency_continuity_observations != adjacency.continuity
            or len(adjacency.continuity)+1 != len(scan.intervals)
            or len(adjacency.coverage) != len(adjacency.continuity)
            or len(phase.adjacency_observation_coverage) != len(adjacency.continuity)
            or any(x.state != AdjacencyCoverageState.COMPLETE
                   for group in (adjacency.coverage, phase.adjacency_observation_coverage) for x in group)
            or conditional_phase_support_failure(phase) is not None):
        return False
    a = scan.advance
    i = a.slot
    seam = adjacency.continuity[i]
    if (seam.relation_ordinal != i+1 or seam.kind != AdjacencyContinuityKind.UNRESOLVED
            or seam.failure_kind != AdjacencyContinuityFailureKind.SIGNED_GAP_CROSSES_ZERO
            or seam.state != EvidenceState.UNAVAILABLE or not seam.covering_query_ids
            or seam.separator_band_observation_ids != (a.band_ids[1],)
            or (seam.end_observation_id, seam.next_start_observation_id) != a.face_ids[2:]
            or not _inside(scan.shared, seam.required_interval_px)
            or any(x.relation_ordinal != j+1 or j != i and x.state != EvidenceState.SUPPORTED
                   for j, x in enumerate(adjacency.continuity))):
        return False
    end, start = a.positions[2:]
    gap = seam.signed_gap_interval_px
    return (gap is not None and gap.minimum <= start.minimum-end.maximum <= 0
            and gap.maximum >= start.maximum-end.minimum > 0
            and seam.canonical_signed_gap_px is not None and gap.contains(seam.canonical_signed_gap_px)
            and all(x.minimum <= scan.shared.minimum < scan.shared.maximum <= x.maximum
                    for x, _ in scan.intervals[i:i+2]))


def exterior_obligations(scan, context):
    """Require both local tracks wholly in the measured scanner exterior, at every original site."""
    c = context.competition
    first, other = c.best, c.runner_up
    if (first is None or other is None or not first.single_side_inferred or len(first.direct_bindings) != 1
            or first.height_inference_basis != CrossHeightInferenceBasis.APERTURE_ASPECT_RATIO
            or first.direct_bindings[0].independent_support_region_count != SPATIAL_SUPPORT_REGION_COUNT
            or first.longitudinal_projection_authority.state != EvidenceState.SUPPORTED
            or not other.direct_pair or len(other.direct_bindings) != 2
            or other.longitudinal_projection_authority.failure_kind
            != CrossLongitudinalProjectionFailureKind.INDEPENDENT_DOMAIN_SUPPORT_UNAVAILABLE
            or tuple(b.role for b in other.direct_bindings) != (BoundaryRole.TOP, BoundaryRole.BOTTOM)
            or any(f.boundary_use != OutputBoundaryUse.APERTURE_PAIR or f.conditional_family_ids
                   or f.measurement_scope_id is not None or not _inside(f.height_compatibility_px, scan.height)
                   for f in (first, other))):
        return None
    cuts = {t: (lo, hi) for t, lo, hi in scan.cuts}
    solvers = context.solver_top_observation_ids, context.solver_bottom_observation_ids
    band = scan.intervals[0][1]
    low, high = band.minimum, band.maximum
    bindings = first.direct_bindings+other.direct_bindings
    if len({b.observation_id for b in bindings}) != 3:
        return None
    for i, b in enumerate(bindings):
        side = int(b.role == BoundaryRole.BOTTOM)
        if (b.observation_id in scan.height_ids or b.role not in (BoundaryRole.TOP, BoundaryRole.BOTTOM)
                or context.registration_observation_ids.count(b.observation_id) != 1
                or solvers[side].count(b.observation_id) != 1 or b.observation_id in solvers[1-side]
                or not b.trace_coordinates_px or len(set(b.trace_coordinates_px)) != len(b.trace_coordinates_px)
                or len(b.trace_coordinates_px) != len(b.trace_position_intervals_px)
                or i and (not b.role_authorized or b.independent_support_region_count < 2)):
            return None
        for t, span in zip(b.trace_coordinates_px, b.trace_position_intervals_px, strict=True):
            if i and (t not in cuts or (span.minimum <= cuts[t][1] if side else span.maximum >= cuts[t][0])):
                return None
            low, high = min(low, span.minimum), max(high, span.maximum)
    return FiniteInterval(low, high) if -.5 < low < high < scan.source_shape[1]-.5 else None


def closing_source(scan, source):
    """Combine the two independent width families once. Require the original W to admit the result."""
    before = source.width_state
    original = before.extent_projection_px()
    pairs = scan.measured.pairs
    spans = (original, *(p.width_px for p in pairs))
    extent = FiniteInterval(min(x.minimum for x in spans), max(x.maximum for x in spans))
    ids = tuple(sorted(set(before.observation_ids+scan.measured.separator_material_ids), key=str))
    physical = SourceScanGeometry.create(source.frame_spec, scale_authority=source.scale_authority)
    width = physical.width_state.intersect_observed_extent(extent, observation_ids=ids)
    height = source.height_state.intersect_observed_extent(scan.height, observation_ids=scan.height_ids)
    combined = SourceScanGeometry.from_axis_states(source.frame_spec, width, height, scale_authority=source.scale_authority)
    if (not before.observation_ids or any(not x.contains(combined.fixed_output_size.frame_width_px)
            or not x.contains(source.fixed_output_size.frame_width_px) for x in spans)):
        raise ValueError("the registered width and the independent stock measurements disagree")
    return combined


def closing_windows(scan, measured, originals, intervals):
    """The protected rectangle contains the entire original hull. Form the final window just once."""
    from .native_compartment_output import _measured_row

    if len(originals) != len(intervals) or measured.width_axis != scan.width_axis:
        return ()
    rows = []
    for frame, row, (x, y) in zip(measured.frames, originals, intervals, strict=True):
        if scan.width_axis == BoundaryAxis.Y:
            x, y = y, x
        if (not -.5 < x.minimum < x.maximum < row.source_extent.width-.5
                or not -.5 < y.minimum < y.maximum < row.source_extent.height-.5
                or any(not x.contains(a) or not y.contains(b)
                       for a, b in row.mandatory_source_footprint+row.envelope.canonical_source_footprint)):
            return ()
        rectangle = ((x.minimum, y.minimum), (x.maximum, y.minimum),
                     (x.maximum, y.maximum), (x.minimum, y.maximum))
        rows.append(_measured_row(measured, frame, row, rectangle,
                                   measured_size=measured.source_scan_geometry.fixed_output_size))
    return tuple(rows)


def closing_supports(scan, phase, context, width):
    fit = phase.best
    direct, nominal = phase.direct_role_binding_authority, phase.calibrated_nominal_grid_evidence
    k = scan.advance.slot
    c = context.competition
    ratio = c.aperture_aspect_ratio_authority
    source = context.output_source_geometry
    h = source.height_state.extent_projection_px()
    if (fit.template.direction != 1 or fit.template.count != len(scan.intervals)
            or fit.template != context.cross_input.template
            or width is None or width.state != EvidenceState.SUPPORTED or not width.matches_placement(fit)
            or width.basis not in (SourceFrameWidthAuthorityBasis.RECONCILED_DIRECT_CONSTRAINTS,
                                   SourceFrameWidthAuthorityBasis.INDEPENDENT_COMPLETE_FRAMES)
            or direct is None or direct.state != EvidenceState.SUPPORTED or direct.aperture_domain_required_role_indices
            or direct.supported_role_indices != tuple(i for i, b in enumerate(fit.role_bindings) if b)
            or nominal is None or nominal.state != EvidenceState.SUPPORTED
            or any(not isinstance(r, SeparatorRelation) or r.is_measured and (
                r.relation_ordinal == k+1 or r.signed_gap_interval_px.minimum <= 0) for r in fit.adjacency_relations)
            or context.terminal_protection is not None or not context.local_refinements_closed
            or source != context.initial_source_scan_geometry or source.height_state.observation_ids
            or not set(scan.height_ids).isdisjoint(width.observation_ids) or not _inside(h, scan.height)
            or ratio.state != EvidenceState.SUPPORTED or ratio.blocks_cross_resolution
            or ratio.width_authority_basis != width.basis or ratio.width_observation_ids != width.observation_ids
            or ratio.effective_height_px != h or not context.membership_scope_states
            or any(s not in (MembershipState.COMPLETE, MembershipState.SEARCH_BOUND_EXCEEDED)
                   for s in (context.membership_state, *context.membership_scope_states))
            or c.status != CrossFitStatus.UNRESOLVED or c.failure_kind != CrossFailureKind.NON_EQUIVALENT_FITS
            or c.enclosing_output_members or c.guarded_vetoes or exterior_obligations(scan, context) is None):
        return False
    return all(b is not None and b.observation_id == key and b.full_position_interval_px == domain
               for b, key, domain in zip(fit.role_bindings[2*k-1:2*k+3], scan.advance.face_ids,
                                         scan.advance.positions, strict=True))


def _local_copy(history, v, i, binding):
    if binding.use != SequenceBindingUse.LOCAL_REFINEMENT:
        return False
    for prior in history:
        if prior is v:
            break
        if (prior is not None and prior.role_bindings[i] is None and prior.pitch_fit == v.pitch_fit
                and prior.phase_lattice_fit == v.phase_lattice_fit and prior.adjacency_relations == v.adjacency_relations
                and prior.model_role_positions_px == v.model_role_positions_px
                and _copied(v, i, binding, prior.model_full_role_intervals_px[i], prior.model_role_intervals_px[i])):
            return True
    return False


def closing_history(scan, history, association, context):
    """Keep every measured binding, including retired anchors. Never promote a search range to a reading."""
    fit = history[-1]
    if association is None or association.state != EvidenceState.SUPPORTED:
        return ()
    spans = [x for x, _ in output_intervals(scan)]
    full = FiniteInterval(-.5, scan.source_shape[1]-.5)
    band = exterior_obligations(scan, context)
    if band is None:
        return ()
    owners = {}
    for v in history:
        if v is None:
            continue
        if v.template != fit.template or len(v.role_bindings) != 2*len(spans):
            return ()
        for i, b in enumerate(v.role_bindings):
            if b is None:
                continue
            line, key = b.line_evidence, b.observation_id
            final = fit.role_bindings[i]
            if (not scan.intervals[i//2][0].contains(b.canonical_position_px)
                    or final is not None and final.observation_id != key or owners.setdefault(key, i) != i
                    or line is None or line.physical_line_region is None or line.observation_id != key
                    or line.sequence_connection_constraint is not None or line.physical_position_offset_px != FiniteInterval.exact(0.)
                    or line.reference_trace_px != scan.advance.reference):
                return ()
            raw = b.full_position_interval_px
            args = raw, line.fit_direction_interval_degrees, line.reference_trace_px, line.physical_line_region
            original = native_sequence_projection(*args, full)
            visible = native_sequence_projection(*args, band)
            # A copied unbound marginal still keeps its actual representative.
            # The kernel belongs to observed pixels, not a synthetic Grid center.
            model = observed_extent(v, i) if _local_copy(history, v, i, b) else v.model_full_role_intervals_px[i]
            before = spans[i//2]
            low = min(before.minimum, model.minimum, original.minimum, min(visible.minimum, raw.minimum)-scan.guard)
            high = max(before.maximum, model.maximum, original.maximum, max(visible.maximum, raw.maximum)+scan.guard)
            if not -.5 < low < high < scan.source_shape[0]-.5:
                return ()
            spans[i//2] = FiniteInterval(low, high)
    return tuple(spans)
