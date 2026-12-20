"""Protect every visible row when complete Frame scopes disagree about the aperture."""

import math

import numpy as np

from ...domain import Box, EvidenceState, FiniteInterval
from .model import BoundaryAxis, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC
from .native_compartment_work import NativeCompartmentStage as Stage
from .native_optical_compartments import (
    optical_compartment_rail_connections, optical_compartment_rail_plan, optical_terminal_columns,
    optical_terminal_limits, reserve_optical_compartment_rails, reserve_optical_compartment_terminals,
)
from .native_optical_exterior import _signed_cuts, replay_optical_signed_cuts
from .native_scoped_optical_coverage import NeighboringExterior, ScopedOpticalCoverage
from .native_strip_scan import strip_background, strip_prefixes
from .output_model import OutputBoundaryUse
from .template_cross_model import CrossFailureKind, CrossFitStatus
from .template_direct_role_authority import DirectRoleAuthorityBasis
from .template_family_membership import MembershipState
from .template_model import SequenceBindingUse, SourceFrameWidthAuthorityBasis


def neighboring_context_supported(phase, width, context, placement, originals):
    """A visible band supplies no height, aspect ratio, direct role or frame identity."""
    from .template_output import template_direct_use_budget_assessment

    fit = phase.best
    cross = context.competition
    source = context.initial_source_scan_geometry
    height = source.height_state
    direct = phase.direct_role_binding_authority
    inference = fit.frame_width_inference
    if (fit.template.direction != 1 or fit != placement.sequence_fit or not originals
            or len(originals) != fit.template.count or len(originals) != placement.output_slot_count
            or width is None or width.state != EvidenceState.SUPPORTED
            or width.basis != SourceFrameWidthAuthorityBasis.DIRECT_LATTICE_CLOSURE
            or width.width_px is None
            or inference is None or inference.state != EvidenceState.SUPPORTED or 0 not in inference.inferred_role_indices
            or inference.authority_id != width.authority_id or inference.authority_basis != width.basis
            or direct is None or direct.aperture_domain_required_role_indices
            or not {1, 2*fit.template.count-1}.issubset(
                fact.role_index for fact in direct.facts if fact.state == EvidenceState.SUPPORTED
                and DirectRoleAuthorityBasis.SOURCE_WIDE_EDGE in fact.bases)
            or placement.photo_frame_measurement_scope is not None
            or placement.source_scan_geometry != source or context.source_scan_geometry != source
            or height.observation_ids or height.observed_normalized_extent is not None
            or context.cross_input.fixed_height_px != height.extent_projection_px()
            or context.cross_input.canonical_fixed_height_px != height.extent_projection_px().center
            or not context.membership_projection_complete or not context.local_refinements_closed
            or context.membership_state != MembershipState.COMPLETE
            or any(state != MembershipState.COMPLETE for state in context.membership_scope_states)
            or cross.status != CrossFitStatus.UNRESOLVED or cross.failure_kind != CrossFailureKind.PAIR_SUPPORT_UNAVAILABLE
            or cross.best != placement.cross_fit or placement.cross_fit.boundary_use != OutputBoundaryUse.APERTURE_PAIR
            or cross.aperture_aspect_ratio_authority.state != EvidenceState.SUPPORTED
            or placement.enclosing_support_aperture_authority.state == EvidenceState.CONTRADICTED):
        return False
    extent = originals[0].source_extent
    box = Box(0, 0, extent.width, extent.height)
    return all(item.source_extent == extent and item.sampling_authority_box == box and item.source_authority_supported
        and item.lane_id == placement.lane_id and item.lane_ordinal == i and item.native_compartment_protection is None
        and item.fixed_size == source.fixed_output_size
        and all(-.5 <= x <= extent.width-.5 and -.5 <= y <= extent.height-.5 for x, y in item.mandatory_source_footprint)
        and template_direct_use_budget_assessment(placement, item).state == EvidenceState.SUPPORTED
        for i, item in enumerate(originals, 1))


def neighboring_scopes_complete(frame, domains):
    from .template_photo_frame_collection import PhotoFrameCrossFailureKind, PhotoFrameInterpretationScope

    n = len(domains)
    if (frame.interpretation_scope != PhotoFrameInterpretationScope.RESOLVED_PHASE
            or frame.failure_kind != PhotoFrameCrossFailureKind.MEMBER_AUTHORITY_UNAVAILABLE
            or len(frame.registrations) != n or len(frame.assessments) != n
            or tuple(d.frame_ordinal for d in domains) != tuple(range(1, n+1))):
        return False
    for registration, assessment in zip(frame.registrations, frame.assessments, strict=True):
        membership = registration.registered.membership_receipt
        cross = assessment.competition
        if (membership is None or membership.state != MembershipState.COMPLETE
                or any(scope.state != MembershipState.COMPLETE for scope in membership.scopes)
                or cross is None or cross.aperture_aspect_ratio_authority.blocks_cross_resolution
                or cross.status != CrossFitStatus.RESOLVED and (
                    cross.status != CrossFitStatus.UNRESOLVED or cross.failure_kind not in (
                        CrossFailureKind.PHYSICAL_GROUP_UNAVAILABLE, CrossFailureKind.NON_EQUIVALENT_FITS,
                        CrossFailureKind.PAIR_SUPPORT_UNAVAILABLE))):
            return False
    return True


def reserve_neighboring_scope(domains, cell_count, work):
    n = len(domains)
    # The final veto can contain at most one row per occupied source cell.
    size = 8192+4096*n+16*cell_count
    return work.reserve(Stage.STOCK_OPTICAL_PLAN, 8192+4096*n+128*n*n+128*cell_count,
                        2*size+256*cell_count, retain=size)


def _end_bounds(binding):
    line = binding.line_evidence
    original = line.physical_line_region.project(line.reference_trace_px)
    return FiniteInterval(min(original.minimum+line.physical_position_offset_px.minimum,
                              binding.full_position_interval_px.minimum),
                          max(original.maximum+line.physical_position_offset_px.maximum,
                              binding.full_position_interval_px.maximum))


def preceding_clearance(end, prior, width, index, mask, boundary, guard):
    """Refute first-photo ownership of the entire inward veto support, never a component by ID."""
    if (end is None or end.use != SequenceBindingUse.PHASE_ANCHOR or end.line_evidence is None
            or end.line_evidence.physical_line_region is None or end.line_evidence.sequence_connection_constraint is not None
            or guard <= 0 or not mask.any()):
        return None
    line = end.line_evidence
    ref = line.reference_trace_px
    angle = math.radians(SPEC.maximum_measurable_line_angle_degrees)
    earliest = _end_bounds(end).minimum - max(prior.maximum, width.maximum)/math.cos(angle)
    # The complete transverse cell and the full inward content support,
    # including the half-pixel cell exterior, must precede every possible start.
    reach = np.maximum(abs(index.coordinate_minimum[mask]-.5-ref), abs(index.coordinate_maximum[mask]+.5-ref))
    inside = boundary[mask]+index.support_depth_px[mask]+.5
    clearance = float(np.min(earliest - reach*math.tan(angle) - guard - inside))
    return clearance if clearance > 1e-7 else None


def _ordered_intervals(divider, fit, width, domains, originals, band, terminal, guard):
    # The first compartment may also contain a preceding, unrequested partial
    # exposure. Its interior end and the last frame end must both be real anchors.
    n = fit.template.count
    bindings = fit.role_bindings
    parts = divider.partition.compartments
    if (len(parts) != n or len(domains) != n or len(originals) != n or len(bindings) != 2*n
            or bindings[0] is not None or any(b is None or b.use != SequenceBindingUse.PHASE_ANCHOR
                or b.line_evidence is None or b.line_evidence.physical_line_region is None
                for b in (bindings[1], bindings[-1]))):
        return ()
    length, normal = divider.source_shape
    axis = int(divider.width_axis == BoundaryAxis.Y)
    angle = math.radians(SPEC.maximum_measurable_line_angle_degrees)

    def drift(binding):
        trace = binding.line_evidence.reference_trace_px
        return max(abs(trace+.5), abs(normal-.5-trace))*math.tan(angle)

    maximum = max(fit.template.frame_width_px.maximum, width.width_px.maximum)
    start = _end_bounds(bindings[1]).minimum-drift(bindings[1])-maximum/math.cos(angle)
    stop = _end_bounds(bindings[-1]).maximum+drift(bindings[-1])
    if not terminal[0]-.5 < start < stop < length-.5 or terminal[1]-.5 > stop:
        return ()
    chains = divider.connected_optical.neighboring_stock.chains
    intervals = []
    for i, (part, domain, original) in enumerate(zip(parts, domains, originals, strict=True)):
        left, right = domain.projected_boundaries_px
        span = part.source_normal_extent_px
        low = min(start, left.minimum) if i == 0 else span.minimum
        high = max(stop, right.maximum) if i == n-1 else span.maximum
        if (part.ordinal != i+1 or not -.5 < low < high < length-.5
                or any(b is not None and (b.full_position_interval_px.maximum < span.minimum
                        or b.full_position_interval_px.minimum > span.maximum)
                       for b in bindings[2*i:2*i+2])
                or any(not low <= row[i].cell.top-.5 < row[i].cell.bottom-.5 <= high
                       or not band.minimum <= row[i].cell.left-.5 < row[i].cell.right-.5 <= band.maximum
                       for row in chains)):
            return ()
        # Include the original tilted corners even where their propagation
        # extends past a measured wall. Never clip them to the native domain.
        points = [p[axis] for p in original.mandatory_source_footprint]
        protected = FiniteInterval(min(low-guard, min(points)), max(high+guard, max(points)))
        if not -.5 <= protected.minimum < protected.maximum <= length-.5:
            return ()
        intervals.append((protected, band))
    return tuple(intervals)


def measure_neighboring_coverage(pixels, divider, domains, fit, width, outputs, work, *, replay=None):
    """Require signed, connected rails AND a continuous exterior prefix in every TIFF column."""
    read = divider.connected_optical
    stock = read.neighboring_stock
    anchors = stock.anchors
    length, normal = divider.source_shape
    extent = outputs[0].source_extent
    shape = (extent.width, extent.height) if divider.width_axis == BoundaryAxis.X else (extent.height, extent.width)
    if (shape != divider.source_shape or divider.lane_id != outputs[0].lane_id
            or (work.source_id, work.lane_id) != (divider.source_id, divider.lane_id)
            or pixels is not None and (pixels.shape != (normal, length, 3) or pixels.dtype != np.uint16)
            or len(stock.plan.selected)+1 != len(outputs) or fit.template.direction != 1):
        return None
    plan = optical_compartment_rail_plan(shape, divider.width_axis, divider.source_id, divider.lane_id,
                                         read.stock.observation_id, anchors, stock.kernels)
    if (sum(plan.row_counts) >= normal or plan.cell_count < 3
            or any(not 0 <= round(a.support.center) < plan.cell_count*plan.cell_stride for a in anchors)
            or not reserve_optical_compartment_rails(plan, work)):
        return None
    saved = None if replay is None else replay.neighboring
    groups, masks = [], []
    for i, rows in enumerate(plan.row_counts):
        if pixels is None:
            blocks = saved.rail_blocks[i]
            mask = replay_optical_signed_cuts(blocks, plan, rows)
        else:
            blocks = []
            mask = _signed_cuts(pixels[::-1] if i else pixels, plan, rows, observed_medians=blocks)
        groups.append(tuple(blocks))
        masks.append(mask)
    connected = optical_compartment_rail_connections(plan, anchors, masks)
    if connected is None:
        return None
    contacts, cuts = connected
    first, past = (v//plan.cell_stride for v in contacts)
    if (any(np.any(c[first:past] >= rows) for c, rows in zip(cuts, plan.row_counts, strict=True))
            or not reserve_optical_compartment_terminals(plan, contacts, work)):
        return None
    columns = saved.terminal_columns if pixels is None else optical_terminal_columns(pixels, contacts)
    limits = optical_terminal_limits(plan, contacts, columns)
    if limits is None:
        return None
    floor, ceiling, depth = strip_background(anchors)
    sites = length*sum(depth)
    keep = 16384+sites+64*length
    if not work.reserve(Stage.STOCK_OPTICAL_PREFIX, 16384+16*sites+64*length,
                        keep+plan.temporary_byte_bound+64*length, retain=keep):
        return None
    guard = plan.kernels[2]
    shallow = tuple(int(c[first:past].min()) for c in cuts)
    prefixes, inset = strip_prefixes(pixels, length, floor, ceiling, depth, 0, length, shallow, guard,
                                     None if replay is None else replay.prefix_masks)
    if min(inset) <= 0 or sum(inset) >= normal:
        return None
    band = FiniteInterval(inset[0]-.5, normal-.5-inset[1])
    intervals = _ordered_intervals(divider, fit, width, domains, outputs, band, limits[0], guard)
    if not intervals:
        return None
    exterior = NeighboringExterior(tuple(groups), columns, band, guard)
    return ScopedOpticalCoverage(intervals, prefixes, (), exterior)
