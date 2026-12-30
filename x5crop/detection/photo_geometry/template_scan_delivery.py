"""Remove only independently verified excess from the delivered photo.

The acquisition proofs stay whole. They still own registration, the full
longitudinal projections and every original member's eligibility.
"""

from dataclasses import replace
import math

from ...domain import Box, FiniteInterval
from ...geometry.convex import clip_convex_polygon_to_bounds
from .model import BoundaryAxis, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC
from .native_closing_field import ClosingFieldProtection
from .native_exterior_strip import ExteriorStripProtection
from .native_interior_field import InteriorFieldProtection
from .native_profile_scan import ProfileScanProtection
from .native_profile_tail import TailScanProtection
from .native_scan_sections import section_storage
from .native_strip_scan import StripScanProtection
from .output_model import measured_output_coverage
from .template_bracketed_output import BracketedProtection, InteriorScanProtection
from .template_strip_output import strip_scan


def _read(evidence):
    optical = evidence.connected_optical
    if optical is None or evidence.roles.direction != 1:
        return None, ()
    scan = strip_scan(evidence)
    if isinstance(scan, StripScanProtection):
        return scan, optical.strip_scan.sections
    if isinstance(scan, ExteriorStripProtection):
        return scan, optical.exterior_strip.sections
    if isinstance(scan, ClosingFieldProtection):
        return scan, optical.tapered_stock.closing_field.sections
    if isinstance(scan, InteriorFieldProtection):
        return scan, optical.interior_order.field.sections
    if isinstance(scan, (ProfileScanProtection, TailScanProtection)):
        return scan, optical.profile_stock.scan.sections
    if (scan is None and optical.literal_coverage is not None and optical.literal_coverage.sections):
        scan = BracketedProtection.from_divider(evidence)
        if scan is not None:
            return scan, optical.literal_coverage.sections
    if scan is None and evidence.interior_size is not None and optical.interior_pair.transverse is None:
        scan = InteriorScanProtection.from_divider(evidence)
        if scan is not None:
            return scan, evidence.interior_size.scan.sections
    return None, ()


class _Witnesses:
    """Collect the exact boxes while the original ordinal proof checks them."""

    def __init__(self, scan, sections):
        self.scan = scan
        self.sections = sections
        self.ranges = [[s.material.minimum, s.material.maximum] if s is not None
                       else [scan.intervals[i][1].minimum, scan.intervals[i][1].maximum]
                       for i, s in enumerate(sections)]
        self.ends = [math.inf, -math.inf]
        self.remaining = 0

    def include(self, ordinal, box):
        row = self.ranges[ordinal-1]
        row[0] = min(row[0], box.left-.5)
        row[1] = max(row[1], box.right-.5)
        if ordinal == 1:
            self.ends[0] = min(self.ends[0], box.top-.5)
        if ordinal == len(self.sections):
            self.ends[1] = max(self.ends[1], box.bottom-.5)

    def freeze(self):
        return self.scan, self.sections, tuple(FiniteInterval(*r) for r in self.ranges), self.remaining, tuple(self.ends)


def section_witnesses(evidence):
    scan, sections = _read(evidence)
    if (scan is not None and sections and len(sections) == len(scan.intervals) == len(evidence.partition.compartments)
            and scan.source_shape == evidence.source_shape):
        return _Witnesses(scan, sections)
    return None


def _span(points, axis):
    values = tuple(p[axis] for p in points)
    return FiniteInterval(min(values), max(values))


def _closing_tracks(context):
    # The full-field check already proved that the alternative local lines
    # are on the scanner exterior. Keep each actual response in every
    # section it can touch. Never localize an aperture line by this rule.
    best, other = context.competition.best, context.competition.runner_up
    for b in best.direct_bindings + other.direct_bindings:
        yield from zip(b.trace_coordinates_px, b.trace_position_intervals_px, strict=True)


def _member_limits(member, item, index, scan):
    if (member.output_footprints[index] != item or not member.optical_original_outputs
            or item.envelope.lane_ordinal != index+1):
        return None
    original = member.optical_original_outputs[index]
    if (original.envelope != item.envelope or original.geometry_id != item.geometry_id
            or original.sampling_authority_box != item.sampling_authority_box
            or original.raster_axis_long_start_px is not None or original.native_compartment_protection is not None):
        return None
    points = original.mandatory_source_footprint + original.envelope.canonical_source_footprint
    k = int(item.width_axis == BoundaryAxis.X)
    values = [p[k] for p in points]
    if isinstance(scan, (InteriorScanProtection, BracketedProtection)):
        if member.bracketed_protection != scan:
            return None
        if isinstance(scan, BracketedProtection):
            values.extend(p[k] for p in original.envelope.feasible_source_footprint)
    else:
        proof = member.strip_protection
        if proof is None or proof.scan != scan:
            return None
        if not isinstance(scan, ClosingFieldProtection):
            obligations = proof.enclosing_mandatory or proof.alternate_mandatory
            values.extend(p[k] for p in obligations[index])
    return FiniteInterval(min(values), max(values))


def _reductions(current, protected, floor, centers=()):
    """A paired measurement can justify an imbalance. Otherwise keep the centre."""
    available = current.width-floor
    left, right = protected.minimum-current.minimum, current.maximum-protected.maximum
    if available <= 0 or min(left, right) < 0:
        return 0, 0
    a = b = 0
    if centers:
        twice = current.minimum+current.maximum
        a = math.floor(min(left, available, max(0., min(c.minimum for c in centers)-twice)))
        b = math.floor(min(right, available, max(0., twice-max(c.maximum for c in centers))))
    equal = math.floor(min(left-a, right-b, (available-a-b)/2))
    return a+equal, b+equal


def _rim_axes(read, scan, members):
    """A bias estimate only. No new entitlement to remove a single pixel."""
    if read is None or read.observation_ids != scan.height_ids or read.measured_height_px != scan.height:
        return ()
    attempts = [a for a in read.attempts if a.measured_height_px is not None]
    if (len(attempts) != 1 or attempts[0].measured_height_px != scan.height
            or any(s.conflict for s in attempts[0].spectra)):
        return ()
    attempt = attempts[0]
    span = scan.intervals[attempt.physical_ordinal-1][0]
    rays = attempt.original_rays + attempt.supplemental_rays
    if (not any(r.top.contact and r.bottom.contact for r in rays)
            or any(not span.contains(r.trace) or r.top.budget_limited or r.bottom.budget_limited for r in rays)):
        return ()
    directions = [m.cross_context.competition.best.direct_bindings[0].full_direction_interval_degrees
                  for m in members]
    if not directions or any(d is None for d in directions):
        return ()
    # Reconstruct the very same transverse kernels used by measure_strip_rim.
    # The closing field's guard belongs to the longitudinal wall scan.
    scales = {m.cross_context.output_source_geometry.scale_authority.height_axis_px_per_mm.maximum
              for m in members}
    if len(scales) != 1:
        return ()
    scale = scales.pop()
    gap = SPEC.transition_gap_px(scale)
    radius = (SPEC.broad_material_window_px(scale)-1)//2 + .5
    # Over all observed rim contacts (even unpaired) and the entire hull of
    # the qualified directions, extrema occur at the two slope endpoints.
    axes = []
    for degrees in (min(d.minimum for d in directions), max(d.maximum for d in directions)):
        slope = math.tan(math.radians(degrees))
        uncertainty = gap + radius*abs(slope)
        low, high = -2*uncertainty, 2*uncertainty
        for side in ('top', 'bottom'):
            measured = [(r.trace, c.position_px) for r in rays if (c := getattr(r, side).contact) is not None]
            low += min(v.minimum-t*slope for t, v in measured)
            high += max(v.maximum-t*slope for t, v in measured)
        axes.append((2*slope, low, high, 2*max(0., scan.guard-uncertainty)))
    return tuple(axes)


def _rim_centers(section, long, axes, current):
    if not axes or section.scanner_center_sum is None:
        return ()
    # Keep the coarse direction veto. Only the amount on an already
    # unanimous side can be established by the actual rim footprint.
    twice = current.minimum+current.maximum
    centers = [section.scanner_center_sum]
    for slope, low, high, padding in axes:
        for t in (long.minimum, long.maximum):
            a, b = low+t*slope, high+t*slope
            if a-padding <= twice <= b+padding:
                return ()
            centers.append(FiniteInterval(a, b))
    return tuple(centers)


def _terminal_span(w, members, long, current, terminal):
    """Trim only beyond the scanner, all joint evidence and every photo centre."""
    if w.guard.length is not None or w.sequence_direction != 1:
        return long
    k = int(w.width_axis == BoundaryAxis.Y)
    if long != _span(w.mandatory_source_footprint, k):
        return long
    i = w.lane_ordinal-1
    high = i != 0
    sign = 1 if high else -1
    # Both camera-axis obligations and all original scene witnesses are
    # already in terminal. Keep the complete pre-scan member polygons too.
    outer = long.maximum if high else long.minimum
    allowance = min(sign*(outer-terminal), long.width-w.fixed_size.frame_width_px)
    for member in members:
        original = member.optical_original_outputs[i]
        for polygon in (original.mandatory_source_footprint, original.envelope.canonical_source_footprint,
                        original.envelope.feasible_source_footprint):
            span = _span(polygon, k)
            allowance = min(allowance, long.maximum-span.maximum if high else span.minimum-long.minimum,
                            sign*(long.minimum+long.maximum-span.minimum-span.maximum))
    shift = math.floor(allowance)
    if shift < 1:
        return long
    revised = (FiniteInterval(long.minimum, long.maximum-shift) if high
               else FiniteInterval(long.minimum+shift, long.maximum))
    target = w.fixed_size.raster_target((w.source_extent.width, w.source_extent.height)[k])
    if (sign*(outer-(revised.maximum if high else revised.minimum)) > allowance
            or w.fixed_size.composition_dimensions(revised.width, current.width, target) != (revised.width, current.width)):
        return long
    return revised


def _local_window(w, row, members, scan, section, axes, limits, terminal=None):
    if section is None:
        return w
    i = w.lane_ordinal-1
    k = int(w.width_axis == BoundaryAxis.Y)
    length, normal = scan.source_shape
    if (w.geometry_id != row.geometry_id or w.saturation_facts or w.guard.cross is not None
            or w.veto_position_basis is not None or row.enclosing_veto_indices
            or w.raster_source_footprint is not None or w.field_source_footprint is not None
            or w.measured_transport is not None or w.terminal_pair is not None
            or w.required_source_footprint != w.requested_source_footprint
            or w.mandatory_source_footprint != row.mandatory_source_footprint
            or w.sampling_authority_box != Box(0, 0, w.source_extent.width, w.source_extent.height)
            or len(members) != len(row.members) or not members):
        return w
    long = _span(w.required_source_footprint, k)
    current = _span(w.required_source_footprint, 1-k)
    full = scan.intervals[i][1]
    local = section.material
    if (not section.covers(long, length) or section.past > length
            or not -.5 < full.minimum <= local.minimum < local.maximum <= full.maximum < normal-.5
            or current != _span(w.mandatory_source_footprint, 1-k)):
        return w
    low, high = limits.minimum, limits.maximum
    profile = isinstance(scan, (ProfileScanProtection, TailScanProtection)) and section.scanner_center_sum is not None
    centers = [section.scanner_center_sum] if profile else list(_rim_centers(section, long, axes, current))
    for member, item in zip(members, row.members, strict=True):
        bounds = _member_limits(member, item, i, scan)
        if bounds is None:
            return w
        low, high = min(low, bounds.minimum), max(high, bounds.maximum)
        if profile:
            # The scanner supplies the direction. Each actual member can
            # veto it, even if its obligations are inside the joint union.
            contour = _span(item.envelope.canonical_source_footprint, 1-k)
            nominal = contour.minimum+contour.maximum
            center = bounds.minimum+bounds.maximum
            centers.append(FiniteInterval(min(nominal, center-2*scan.guard),
                                          max(nominal, center+2*scan.guard)))
    # Keep the longitudinal endpoints exactly. Re-running the area allocator
    # could put the saved space on the other axis or move adjacent slots.
    x, y = w.fixed_size.raster_target(length)
    floor = max(y, scan.height.maximum)
    if w.joint_spans_px[0] < x:
        floor = max(floor, w.fixed_size.output_width_px*w.fixed_size.output_height_px/w.joint_spans_px[0])
    a, b = _reductions(current, FiniteInterval(low, high), floor, centers)
    if a or b:
        start, end = current.minimum+a, current.maximum-b
        if end-start < floor:
            return w
        return measured_material_window(w, row, 1-k, current, start, end)
    if terminal is None or not isinstance(scan, InteriorScanProtection) or i not in (0, len(scan.intervals)-1):
        return w
    revised = _terminal_span(w, members, long, current, terminal)
    if revised == long:
        return w
    return measured_material_window(w, row, k, long, revised.minimum, revised.maximum)


def measured_material_window(w, row, axis, current, start, end, *, registered=False, seam=False):
    """Restrict one axis to measured material, retaining the full field for replay."""
    if not current.minimum <= start < end <= current.maximum:
        return w
    requested = tuple(tuple(t if j != axis else start if t == current.minimum else end
                            for j, t in enumerate(p)) for p in w.required_source_footprint)
    def protect(item):
        if seam:
            from .native_signed_seam import project_seam

            # Reapply the already proved rail limit before projecting the
            # seam. No part of this proof can shrink the transverse range.
            outer = _span(w.required_source_footprint, 1-axis)
            box = ((outer.minimum, current.minimum, outer.maximum, current.maximum) if axis else
                   (current.minimum, outer.minimum, current.maximum, outer.maximum))
            points = clip_convex_polygon_to_bounds(item.mandatory_source_footprint, box)
            limits = ((outer.minimum, start, outer.maximum, end) if axis else
                      (start, outer.minimum, end, outer.maximum))
            return project_seam(points, limits, axis)
        span = _span(item.mandatory_source_footprint, 1-axis)
        limits = ((span.minimum, start, span.maximum, end) if axis else
                  (start, span.minimum, end, span.maximum))
        return clip_convex_polygon_to_bounds(item.mandatory_source_footprint, limits)

    mandatory = protect(row)
    spans = list(w.joint_spans_px)
    spans[0 if axis == int(w.width_axis == BoundaryAxis.Y) else 1] = end-start
    budget = measured_output_coverage(row, requested, mandatory)
    members = (tuple(measured_output_coverage(o, requested, protect(o)) for o in row.members)
               if hasattr(row, "members") else (budget,))
    trial = replace(w, field_source_footprint=w.field_source_footprint or w.mandatory_source_footprint,
                    prior_strip_normal_px=current if registered else None,
                    mandatory_source_footprint=mandatory, requested_source_footprint=requested,
                    required_source_footprint=requested, joint_spans_px=tuple(spans),
                    coverage=budget, member_budgets=members)
    return trial if trial.supported else w


def _peak_limits(sections, limits, tracks):
    # Distinct measurements of the same ray may disagree. The union keeps
    # both. A peak with no possible local owner remains on the whole strip.
    bounds = [[v.minimum, v.maximum] for v in limits]
    for t, span in tracks:
        owners = [i for i, s in enumerate(sections) if s is not None and s.first-.5 <= t <= s.past-.5]
        for i in owners or range(len(bounds)):
            row = bounds[i]
            row[0] = min(row[0], span.minimum)
            row[1] = max(row[1], span.maximum)
    return tuple(FiniteInterval(*v) for v in bounds)


def _reserved_limits(sections, limits, coverage, members, remaining, capacity):
    """Preserve both alternative rail fits and every reserved-prefix scene cell."""
    rays = coverage.reserved.scene_rays
    n = len(sections)
    remaining -= 64*len(rays)+1024*len(members)
    capacity -= 4096*n+1024*len(members)
    if not rays or any(sections[:2]) or sections[-1] is not None or min(remaining, capacity) < 0:
        return None
    sources = []
    for member in members:
        cross = member.cross_context.competition
        for fit in (cross.best, cross.runner_up):
            for edge in fit.direct_bindings:
                sources.extend(s for s in (edge, edge.coarse_native_constraint, edge.native_continuity_constraint)
                               if s is not None)
    count = sum(len(s.trace_coordinates_px) for s in sources)
    if not count or (128+32*n)*count > remaining or 256*count > capacity:
        return None
    tracks = {p for s in sources for p in zip(s.trace_coordinates_px, s.trace_position_intervals_px, strict=True)}
    retained = list(_peak_limits(sections, limits, tracks))
    for ray in rays:
        i = ray.ordinal-1
        if not 1 <= i < n:
            return None
        span = retained[i]
        retained[i] = FiniteInterval(min(span.minimum, ray.cell.left-.5), max(span.maximum, ray.cell.right-.5))
    return tuple(retained), remaining-(128+32*n)*count


def _seam_window(w, row, members, scan, limit):
    """Only remove agreed extrapolation, without shifting or growing any other side."""
    if (w.geometry_id != row.geometry_id or w.sequence_direction != 1 or w.saturation_facts
            or w.guard.length or w.guard.cross or w.terminal_pair or w.measured_transport
            or w.veto_position_basis or w.raster_source_footprint or w.prior_strip_normal_px
            or w.aperture_height or w.paired_rail_trim_px or w.strip_balance_px
            or row.enclosing_veto_indices or w.requested_source_footprint != w.required_source_footprint
            or (w.field_source_footprint or w.mandatory_source_footprint) != row.mandatory_source_footprint
            or w.sampling_authority_box != Box(0, 0, w.source_extent.width, w.source_extent.height)):
        return w
    k = int(w.width_axis == BoundaryAxis.Y)
    i = w.lane_ordinal-1
    long = _span(w.required_source_footprint, k)
    if long != _span(row.mandatory_source_footprint, k):
        return w
    low, bound = limit
    sign = 1 if low else -1
    target = w.fixed_size.raster_target((w.source_extent.width, w.source_extent.height)[k])
    allowance = min(long.width-target[0], sign*(bound-(long.minimum if low else long.maximum)))
    for member, item in zip(members, row.members, strict=True):
        if _member_limits(member, item, i, scan) is None:
            return w
        for polygon in (item.envelope.canonical_source_footprint, item.envelope.feasible_source_footprint):
            extent = _span(polygon, k)
            allowance = min(allowance, 2*sign*(extent.center-long.center))
    shift = math.floor(allowance)
    if shift < 1:
        return w
    a, b = (long.minimum+shift, long.maximum) if low else (long.minimum, long.maximum-shift)
    h = w.joint_spans_px[1]
    if ((a > bound if low else b < bound)
            or w.fixed_size.composition_dimensions(b-a, h, target) != (b-a, h)):
        return w
    return measured_material_window(w, row, k, long, a, b, seam=True)


def _terminal_limits(proof, scan, ends):
    # The outer scan intervals contain even isolated non-background pixels
    # and both transition guards. Do not substitute a fitted film outline.
    if not all(map(math.isfinite, ends)):
        return {}
    low, high = ends
    producers = (p for scope in proof.scopes for p in scope.members)
    for member, producer in zip(proof.members, producers, strict=True):
        if member.physical_refutation is not None:
            continue
        initial = member.initial_projection
        if member.bracketed_protection != scan or initial is None or initial.protected_pair is None:
            return {}
        fits = scan.history(producer, initial, member.local_fit, member.projection_snapshot,
                            member.adjacency_propagation, member.phase_assessment.best)
        bounds = scan.terminal_delivery_intervals(fits, initial.protected_pair)
        if not bounds:
            return {}
        low = min(low, bounds[0][0].minimum)
        high = max(high, bounds[-1][0].maximum)
    return {1: low, len(scan.intervals): high}


def field_delivery(selection, field):
    original = selection.composition
    evidence, proof = selection.compartments, selection.proof
    scan, sections, limits, remaining, ends = field
    n = len(sections)
    if (not original.supported or original.inferred_cycle_px or n != len(original.windows)
            or any(w.lane_ordinal != i for i, w in enumerate(original.windows, 1))):
        return original
    work = 4096 + 512*n + (64+256*n)*len(proof.common_member_keys)
    if work > remaining:
        return original
    members = selection._section_members
    if (not members or tuple((m.scope_id, m.record_ordinal) for m in members) != proof.common_member_keys):
        return original
    vertices = sum(len(o.mandatory_source_footprint) + len(o.envelope.canonical_source_footprint)
                   for m in members for o in m.optical_original_outputs)
    if isinstance(scan, BracketedProtection):
        vertices += sum(len(o.envelope.feasible_source_footprint) for m in members for o in m.optical_original_outputs)
    vertices += sum(len(o.mandatory_source_footprint) for row in proof.common_outputs for o in row.members)
    work += 16*vertices
    space = 16384 + 4096*n + 2048*n*len(members) + 128*vertices
    capacity = section_storage(scan.source_shape[0], n)
    axes = ()
    if isinstance(scan, ClosingFieldProtection):
        samples = sum(len(b.trace_coordinates_px) for m in members
                      for fit in (m.cross_context.competition.best, m.cross_context.competition.runner_up)
                      for b in fit.direct_bindings)
        rim = evidence.connected_optical.tapered_stock.closing_rim
        rays = (0 if rim is None else sum(len(a.original_rays)+len(a.supplemental_rays)
                                          + len(a.spectra) + n for a in rim.attempts))
        work += 16*samples + 64*rays + 32*len(members) + 64*n
        space += 256*(samples+rays)
        if work > remaining or space > capacity:
            return original
        tracks = {p for m in members for p in _closing_tracks(m.cross_context)}
        work += 16*n*len(tracks)
        if work > remaining:
            return original
        limits = _peak_limits(sections, limits, tracks)
        axes = _rim_axes(rim, scan, members)
    if work > remaining or space > capacity:
        return original
    seams = {}
    if isinstance(scan, BracketedProtection):
        from .native_signed_seam import reserved_seam_limits

        reserved = _reserved_limits(sections, limits, evidence.connected_optical.literal_coverage,
                                    members, remaining-work, capacity-space)
        if reserved is None:
            return original
        limits, available = reserved
        seams = reserved_seam_limits(evidence, members, available-256*vertices, capacity-space-256*vertices)
    terminals = {}
    if isinstance(scan, InteriorScanProtection):
        # At most eight history stages, each with 2n bindings. A failed
        # reservation cannot suppress the existing transverse scan proof.
        extra = 4096 + 64*len(proof.members) + (4096+4096*n)*len(members) + 32*vertices
        if work+extra <= remaining and space+16384+2048*n <= capacity:
            terminals = _terminal_limits(proof, scan, ends)
    windows = tuple(_local_window(w, row, members, scan, s, axes, span, terminals.get(w.lane_ordinal))
                    for w, row, s, span in zip(original.windows, proof.common_outputs, sections, limits, strict=True))
    if seams:
        windows = tuple(_seam_window(w, proof.common_outputs[i], members, scan, seams[i]) if i in seams else w
                        for i, w in enumerate(windows))
    if all(a is b for a, b in zip(windows, original.windows, strict=True)):
        return original
    return original.from_windows(0., windows)
