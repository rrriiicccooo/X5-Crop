"""Condition both registered projections on an independently closed physical strip."""

import math

from ...domain import Box, EvidenceState, FiniteInterval
from .model import BoundaryAxis, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC
from .output_model import OutputBoundaryUse
from .template_cross_model import CrossFailureKind, CrossFitStatus, CrossHeightInferenceBasis
from .template_family_membership import MembershipState
from .template_model import SeparatorRelation, SourceFrameWidthAuthorityBasis as WidthBasis
from .template_photo_support import native_sequence_projection


def projected_supports(scan, phase, context, width):
    fit, direct = phase.best, phase.direct_role_binding_authority
    c = context.competition
    choices = c.best, c.runner_up
    ratio = c.aperture_aspect_ratio_authority
    h = context.source_scan_geometry.height_state.extent_projection_px()
    # Missing hypotheses are covered by the entire visible strip. The two
    # recorded pairs must still be reprojected, including all raw readings.
    return (bool(scan.crossings) and fit.template.direction == 1 and fit.template.count == len(scan.intervals)
            and fit.template == context.cross_input.template
            and width is not None and width.state == EvidenceState.SUPPORTED and width.matches_placement(fit)
            and width.basis in (WidthBasis.INDEPENDENT_COMPLETE_FRAMES, WidthBasis.CONNECTED_COMPLETE_FRAMES,
                                WidthBasis.RECONCILED_DIRECT_CONSTRAINTS)
            and direct is not None and direct.state == EvidenceState.SUPPORTED
            and not direct.aperture_domain_required_role_indices
            and direct.supported_role_indices == tuple(i for i, b in enumerate(fit.role_bindings) if b)
            and len(fit.adjacency_relations) == fit.template.count-1
            and all(isinstance(r, SeparatorRelation) and r.relation_ordinal == i
                    and (not r.is_measured or r.signed_gap_interval_px.minimum > 0.)
                    for i, r in enumerate(fit.adjacency_relations, 1))
            and context.terminal_protection is None and context.local_refinements_closed
            and context.source_scan_geometry == context.initial_source_scan_geometry
            and not context.output_source_geometry.height_state.observation_ids
            and set(scan.height_ids).isdisjoint(width.observation_ids)
            and h.minimum <= scan.height.minimum < scan.height.maximum <= h.maximum
            and ratio.state == EvidenceState.SUPPORTED and not ratio.blocks_cross_resolution
            and ratio.width_authority_basis == width.basis and ratio.width_observation_ids == width.observation_ids
            and ratio.effective_height_px == h
            and all(p.width_px.contains(context.output_source_geometry.fixed_output_size.frame_width_px)
                    for p in scan.measured.pairs)
            and bool(context.membership_scope_states) and all(
                s in (MembershipState.COMPLETE, MembershipState.SEARCH_BOUND_EXCEEDED)
                for s in (context.membership_state, *context.membership_scope_states))
            and c.status == CrossFitStatus.UNRESOLVED
            and c.failure_kind == CrossFailureKind.LONGITUDINAL_PROJECTION_AUTHORITY_UNAVAILABLE
            and not c.enclosing_output_members and not c.guarded_vetoes
            and all(f is not None and f.boundary_use == OutputBoundaryUse.APERTURE_PAIR
                    and not f.conditional_family_ids and f.measurement_scope_id is None
                    and set(scan.height_ids).isdisjoint(f.bound_observation_ids)
                    and (f.direct_pair or f.single_side_inferred and len(f.direct_bindings) == 1
                         and f.height_inference_basis == CrossHeightInferenceBasis.APERTURE_ASPECT_RATIO)
                    for f in choices))


def projected_history(scan, history):
    """Keep each measured peak. Only propagation beyond a separator can be contradicted."""
    cells = scan.chambers
    if not cells or not history or history[-1] is None:
        return ()
    template = history[-1].template
    spans = dict(scan.original_positions)
    bounds = list(cells)
    terminal = spans.get(scan.scanner_edge)
    if terminal is None or terminal.minimum < cells[-1].minimum:
        return ()
    # The scanner contact is a measured source fact even in a history
    # whose last photographic edge was inferred.
    bounds[-1] = FiniteInterval(cells[-1].minimum, max(cells[-1].maximum, terminal.maximum))
    transverse = scan.intervals[0][1]
    seen = set()
    for fit in history:
        if fit is None:
            continue
        if (fit.template != template or fit.template.direction != 1 or fit.template.count != len(cells)
                or any(not isinstance(r, SeparatorRelation) for r in fit.adjacency_relations)):
            return ()
        for i, (b, model) in enumerate(zip(fit.role_bindings, fit.model_full_role_intervals_px, strict=True)):
            k = i//2
            cell = cells[k]
            if model.maximum < cell.minimum or model.minimum > cell.maximum:
                return ()
            if b is None or (i, id(b)) in seen:
                continue
            seen.add((i, id(b)))
            line = b.line_evidence
            raw = spans.get(b.observation_id)
            if (line is None or raw is None or line.observation_id != b.observation_id
                    or line.physical_line_region is None or line.sequence_connection_constraint is not None
                    or line.physical_position_offset_px != FiniteInterval.exact(0.)
                    or line.reference_trace_px != (scan.source_shape[1]-1)*.5
                    or max(abs(line.fit_direction_interval_degrees.minimum), abs(line.fit_direction_interval_degrees.maximum))
                       > SPEC.maximum_measurable_line_angle_degrees+1e-7
                    or any(abs(s) > math.tan(math.radians(SPEC.maximum_measurable_line_angle_degrees))+1e-7
                           for _, s in line.physical_line_region.vertices)
                    or not cell.contains(b.canonical_position_px)):
                return ()
            original = native_sequence_projection(b.full_position_interval_px, line.fit_direction_interval_degrees,
                line.reference_trace_px, line.physical_line_region, transverse)
            if (original.maximum < cell.minimum or original.minimum > cell.maximum
                    or raw.minimum < cell.minimum or raw.maximum > cell.maximum and (
                        i != len(fit.role_bindings)-1 or b.observation_id != scan.scanner_edge)):
                return ()
            # Retain actual scanner transitions even in the exterior.
            bounds[k] = FiniteInterval(min(bounds[k].minimum, raw.minimum), max(bounds[k].maximum, raw.maximum))
    return tuple(bounds)


def projected_transverse(scan, context):
    """Every raw interval is kept, including readings made before the first photo."""
    band = scan.intervals[0][1]
    values = [band]
    for fit in (context.competition.best, context.competition.runner_up):
        if fit is None or not fit.direct_bindings:
            return None
        for b in fit.direct_bindings:
            if not b.trace_coordinates_px or len(b.trace_coordinates_px) != len(b.trace_position_intervals_px):
                return None
            values.extend(b.trace_position_intervals_px)
            values.append(b.full_interval_px)
    return FiniteInterval(min(v.minimum for v in values), max(v.maximum for v in values))


def projected_originals(scan, placement, originals, intervals):
    """Prove the scan bounds apply to every slot before conditioning any uncertainty."""
    axis = int(placement.width_axis == BoundaryAxis.Y)
    n, normal = scan.source_shape
    w, h = (normal, n) if axis else (n, normal)
    if (placement.width_axis != scan.width_axis or placement.lane_id != scan.lane_id
            or placement.sequence_fit.template.direction != 1 or placement.sequence_fit.template.count != len(originals)
            or not len(originals) == len(intervals) == len(scan.intervals) or not scan.crossings):
        return False
    for i, (o, (x, y), cell) in enumerate(zip(originals, intervals, scan.chambers, strict=True), 1):
        if (not o.source_authority_supported or o.saturation_facts or o.compartment_window is not None
                or o.native_compartment_protection is not None or o.balanced_review_width
                or o.enclosing_support_aperture_risk is not None or o.sampling_authority_box != Box(0, 0, w, h)
                or o.fixed_size != placement.source_scan_geometry.fixed_output_size
                or o.width_axis != scan.width_axis or o.sequence_direction != 1
                or o.envelope.lane_id != scan.lane_id or o.envelope.placement_id != placement.placement_id or o.lane_ordinal != i
                or (o.source_extent.width, o.source_extent.height) != (w, h)
                or not -.5 < x.minimum <= cell.minimum < cell.maximum <= x.maximum < n-.5
                or not -.5 < y.minimum <= scan.intervals[i-1][1].minimum < scan.intervals[i-1][1].maximum <= y.maximum < normal-.5
                or any(not cell.contains(p[axis]) or not scan.intervals[i-1][1].contains(p[1-axis])
                       for p in o.envelope.canonical_source_footprint)
                or any(not -.5 <= p[axis] <= n-.5 or not -.5 <= p[1-axis] <= normal-.5
                       for p in o.mandatory_source_footprint)):
            return False
    return True


def condition_projected_rows(scan, placement, originals, measured, intervals):
    """Keep the unconditioned projections in the ledger. Rebuild the feasible part and protect the whole cell."""
    from .native_compartment_output import _measured_row

    if not projected_originals(scan, placement, originals, intervals):
        return ()
    rows = []
    for frame, row, (x, y) in zip(measured.frames, originals, intervals, strict=True):
        if scan.width_axis == BoundaryAxis.Y:
            x, y = y, x
        # The full Cartesian product contains every point of either
        # projection on the physically admissible side of all four limits.
        rectangle = ((x.minimum, y.minimum), (x.maximum, y.minimum),
                     (x.maximum, y.maximum), (x.minimum, y.maximum))
        rows.append(_measured_row(measured, frame, row, rectangle, measured_size=measured.source_scan_geometry.fixed_output_size))
    return tuple(rows)
