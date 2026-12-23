"""Check a rejected scanner/inner-line height against independent, whole-film observations."""

from ...domain import EvidenceState, FiniteInterval
from .model import BoundaryAxis, BoundaryRole, SPATIAL_SUPPORT_REGION_COUNT
from .output_model import OutputBoundaryUse
from .template_cross_model import CrossEvidence, CrossFitStatus, CrossHeightProjectionBasis, CrossLineProjectionBasis
from .template_family_membership import MembershipState
from .template_local_protection import _copied, observed_extent
from .template_model import SeparatorRelation, SequenceBindingUse, SourceFrameWidthAuthorityBasis
from .template_photo_support import native_sequence_projection


def _outside(scan, pair, side):
    """The local side misses actual picture on the sized photo, the other follows the scanner."""
    inner = pair.direct_bindings[side]
    outer = pair.direct_bindings[1-side]
    if (inner.evidence != CrossEvidence.TEMPLATE_LOCAL_REFINEMENT or outer.evidence != CrossEvidence.DIRECT
            or inner.physical_line_region is not None or outer.physical_line_region is None
            or not inner.trace_coordinates_px or inner.full_direction_interval_degrees is None
            or outer.full_direction_interval_degrees is None):
        return False
    domain = scan.intervals[1][0]
    if not min(inner.trace_coordinates_px) < domain.minimum < domain.maximum < max(inner.trace_coordinates_px):
        return False
    local = native_sequence_projection(inner.full_interval_px, inner.full_direction_interval_degrees,
                                       pair.lane_reference_trace_px, None, domain)
    spans = (local, inner.full_interval_px, *inner.trace_position_intervals_px)
    if side:
        if max(p.maximum for p in spans)+scan.guard >= scan.inside.maximum:
            return False
    elif min(p.minimum for p in spans)-scan.guard <= scan.inside.minimum:
        return False
    cuts = dict(zip(outer.trace_coordinates_px, outer.trace_position_intervals_px, strict=True))
    return all(t in cuts and cuts[t].contains(a if side else b) for t, a, b in scan.cuts)


def separated_side(scan, context):
    """Keep the complete membership and the open refinement. Neither votes for the new size."""
    c = context.competition
    pair = c.best
    initial = context.initial_source_scan_geometry
    if (context.terminal_protection is not None or context.local_refinements_closed
            or not context.membership_projection_complete or context.membership_state != MembershipState.COMPLETE
            or not context.membership_scope_states or any(
                state != MembershipState.COMPLETE for state in context.membership_scope_states)
            or c.status != CrossFitStatus.RESOLVED or c.runner_up is not None or pair is None or not pair.direct_pair
            or len(pair.direct_bindings) != 2 or pair.boundary_use != OutputBoundaryUse.APERTURE_PAIR
            or pair.line_projection_basis != CrossLineProjectionBasis.COMPLETE_PHYSICAL_DIRECTION
            or pair.height_projection_basis != CrossHeightProjectionBasis.COMPLETE_PHYSICAL_INTERVAL
            or pair.longitudinal_projection_authority.state != EvidenceState.SUPPORTED
            or pair.height_compatibility_px is None or pair.measurement_scope_id is not None
            or c.aperture_aspect_ratio_authority.blocks_cross_resolution or initial.height_state.observation_ids
            or c.aperture_aspect_ratio_authority.effective_height_px != initial.height_state.extent_projection_px()
            or not set(scan.height_ids).isdisjoint(pair.bound_observation_ids)
            or set(pair.bound_observation_ids) != set(context.source_scan_geometry.height_state.observation_ids)
            or initial.width_state != context.source_scan_geometry.width_state):
        return None
    solvers = context.solver_top_observation_ids, context.solver_bottom_observation_ids
    for i, b in enumerate(pair.direct_bindings):
        if (b.role != (BoundaryRole.TOP, BoundaryRole.BOTTOM)[i] or not b.role_authorized or b.conditional_family_ids
                or b.independent_support_region_count != SPATIAL_SUPPORT_REGION_COUNT
                or not b.trace_coordinates_px or len(set(b.trace_coordinates_px)) != len(b.trace_coordinates_px)
                or len(b.trace_coordinates_px) != len(b.trace_position_intervals_px)
                or solvers[i].count(b.observation_id) != 1 or b.observation_id in solvers[1-i]
                or context.registration_observation_ids.count(b.observation_id) != 1):
            return None
    return next((i for i in (0, 1) if _outside(scan, pair, i)), None)


def original_field_obligations(scan, originals, context):
    side = separated_side(scan, context)
    if side is None or len(originals) != len(scan.intervals):
        return ()
    axis = int(scan.width_axis == BoundaryAxis.X)
    points = [p[axis] for p in originals[1].mandatory_source_footprint]
    if not points or (max(points)+scan.guard >= scan.inside.maximum if side else
                      min(points)-scan.guard <= scan.inside.minimum):
        return ()
    return tuple(row.mandatory_source_footprint for row in originals)


def field_supports(scan, phase, context, width):
    fit = phase.best
    direct = phase.direct_role_binding_authority
    i = 2*(scan.reserved-1)
    return (separated_side(scan, context) is not None and width is not None
            and width.state == EvidenceState.SUPPORTED and width.matches_placement(fit)
            and width.basis in (SourceFrameWidthAuthorityBasis.RECONCILED_DIRECT_CONSTRAINTS,
                                SourceFrameWidthAuthorityBasis.INDEPENDENT_COMPLETE_FRAMES)
            and fit.template.direction == 1 and fit.template.count == len(scan.intervals)
            and context.cross_input.template == fit.template and fit.template.frame_height_px is not None
            and fit.template.frame_height_px.minimum <= scan.height.minimum < scan.height.maximum <= fit.template.frame_height_px.maximum
            and not any(fit.role_bindings[i:i+2]) and all((fit.role_bindings[i-1], fit.role_bindings[i+2]))
            and all(fit.role_bindings[2:6]) and direct is not None and direct.state == EvidenceState.SUPPORTED
            and not direct.aperture_domain_required_role_indices
            and direct.supported_role_indices == tuple(j for j, b in enumerate(fit.role_bindings) if b)
            and all(isinstance(r, SeparatorRelation) and (not r.is_measured or r.signed_gap_interval_px.minimum > 0)
                    for r in fit.adjacency_relations))


def _copied_then_removed(history, fit, i, binding):
    """The measured line was retained, its unbound search interval was never an observation."""
    if (binding.use != SequenceBindingUse.LOCAL_REFINEMENT or history[-1].role_bindings[i] is not None
            or not history[0] or not (original := history[0].role_bindings[i])
            or original.use != SequenceBindingUse.PHASE_ANCHOR
            or original.observation_id != binding.observation_id or original.line_evidence != binding.line_evidence):
        return False
    for prior in history:
        if prior is fit:
            break
        if (prior is not None and prior.role_bindings[i] is None
                and prior.pitch_fit == fit.pitch_fit and prior.phase_lattice_fit == fit.phase_lattice_fit
                and prior.adjacency_relations == fit.adjacency_relations
                and prior.model_role_positions_px == fit.model_role_positions_px
                and _copied(fit, i, binding, prior.model_full_role_intervals_px[i], prior.model_role_intervals_px[i])):
            return True
    return False


def field_history(scan, history, association):
    target = scan.reserved
    if (association is None or not {target-1, target}.issubset(
            f.relation_ordinal for f in association.facts if f.state == EvidenceState.SUPPORTED
            and f.signed_gap_interval_px is not None and f.signed_gap_interval_px.minimum > 0)):
        return ()
    bounds = [x for x, _ in scan.intervals]
    band = FiniteInterval(-.5, scan.source_shape[1]-.5)
    owners = {}
    for fit in history:
        if fit is None:
            continue
        if (fit.template != history[-1].template or len(fit.role_bindings) != 2*len(bounds)
                or any(fit.role_bindings[2*target-2:2*target])):
            return ()
        for i, binding in enumerate(fit.role_bindings):
            if binding is None:
                continue
            key, line = binding.observation_id, binding.line_evidence
            if (owners.setdefault(key, i) != i or key in scan.terminals or line is None
                    or line.physical_line_region is None or line.observation_id != key
                    or line.sequence_connection_constraint is not None
                    or line.physical_position_offset_px != FiniteInterval.exact(0.)
                    or not scan.intervals[i//2][0].contains(binding.canonical_position_px)):
                return ()
            raw = binding.full_position_interval_px
            projection = native_sequence_projection(raw, line.fit_direction_interval_degrees, line.reference_trace_px,
                                                     line.physical_line_region, band)
            model = (observed_extent(fit, i) if _copied_then_removed(history, fit, i, binding)
                     else fit.model_full_role_intervals_px[i])
            before = bounds[i//2]
            lo = min(before.minimum, min(raw.minimum, projection.minimum, model.minimum)-scan.guard)
            hi = max(before.maximum, max(raw.maximum, projection.maximum, model.maximum)+scan.guard)
            if not -.5 < lo < hi < scan.source_shape[0]-.5:
                return ()
            bounds[i//2] = FiniteInterval(lo, hi)
    return tuple(bounds)
