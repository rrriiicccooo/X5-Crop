"""Solve the delivered source windows from physical obligations, before CandidateGate."""

import math
from dataclasses import dataclass, replace
from itertools import groupby

from ...domain import Box, EvidenceState, FiniteInterval, WorkspaceExtent
from ...geometry.convex import ConvexPolygon, clip_convex_polygon_to_bounds
from .aperture_height_margin import ApertureHeightMargin, measured_height_windows, reserve_phase_runout
from .inferred_contact import registered_contacts
from .measured_transport import (
    AnchoredWidthReserve, ApertureMargin, MeasuredTransportPair, PairedWidthMargin, SeparatedMargin,
    measured_transport_windows, paired_width_windows,
)
from .model import BoundaryAxis
from .native_terminal_balance import TerminalPair
from .template_partition_delivery import PartitionEndMargin
from .output_model import (
    CommonOutputFootprint, DirectUseBudgetAssessment, FootprintSaturationFact,
    common_window_basis, fixed_output_coverage, fixed_output_rectangle,
    native_window_preference, sampling_authority_bounds, visible_mandatory_footprint, visible_spans,
)
from .source_geometry import SourceFixedOutputSize
from .template_output import _saturation_facts


@dataclass(frozen=True, slots=True)
class WindowGuard:
    """Additional source intervals in physical film order. No clipping permission."""
    length: FiniteInterval | None = None
    cross: FiniteInterval | None = None

    def include(self, length=None, cross=None):
        def union(a, b):
            if a is None or b is None:
                return a or b
            return FiniteInterval(min(a.minimum, b.minimum), max(a.maximum, b.maximum))
        return WindowGuard(union(self.length, length), union(self.cross, cross))

    def axes(self, axis):
        return (self.length, self.cross) if axis == BoundaryAxis.X else (self.cross, self.length)

    def covered(self, polygon, axis):
        return all(interval is None or min(values) <= interval.minimum <= interval.maximum <= max(values)
                   for interval, values in zip(self.axes(axis), zip(*polygon), strict=True))

    def include_visible(self, row):
        visible = visible_mandatory_footprint(row.mandatory_source_footprint, row.source_extent)
        k = int(row.width_axis == BoundaryAxis.Y)
        def extent(j):
            return FiniteInterval(min(p[j] for p in visible), max(p[j] for p in visible))
        bounds = self.include(extent(k), extent(1-k))
        x, y = bounds.axes(row.width_axis)
        return ((x.minimum, y.minimum), (x.maximum, y.minimum),
                (x.maximum, y.maximum), (x.minimum, y.maximum))


def _dimensions(size, width, height, target, prior, axis, requirement):
    dimensions = size.composition_dimensions(width, height, target)
    if prior is None:
        return dimensions
    if not height < prior.width <= size.maximum_height_px or prior.width <= size.output_height_px:
        raise ValueError("shared strip height lost the original overrun")
    # An already narrow long side is never filled out after a cross-axis correction.
    prior_width = size.composition_dimensions(width, prior.width, target)[0]
    # First compute the reduction that needs no position evidence.
    cross = tuple(p[int(axis == BoundaryAxis.X)] for p in requirement)
    trim = min(min(cross) - prior.minimum, prior.maximum - max(cross))
    if trim < 0:
        raise ValueError("strip measurement escaped the original cross interval")
    return min(dimensions[0], prior_width), max(dimensions[1], prior.width - 2 * trim)


def _strip_balance(members, axis, prior, protection, height, target):
    """Use only background already cleared across the whole original strip window.

    The carrier limits free space. Only unanimous member locations
    may prefer a side. Never pass the nearest predicted centre or move the
    opposite window edge.
    """
    low, high = prior.center-height/2, prior.center+height/2
    left, right = min(p[axis] for p in protection)-low, high-max(p[axis] for p in protection)
    if not members or height-target < 1 or max(left, right) < 1:
        return 0
    for m in members:
        for corners in (m.envelope.canonical_source_footprint, m.envelope.feasible_source_footprint):
            positions = [p[axis] for p in corners]
            delta = min(positions)+max(positions)-2*prior.center
            left, right = min(left, delta), min(right, -delta)
    return math.floor(max(0., min(left, height-target))) - math.floor(max(0., min(right, height-target)))


@dataclass(frozen=True, slots=True)
class DirectPhotoWindow:
    geometry_id: str
    lane_id: str
    lane_ordinal: int
    width_axis: BoundaryAxis
    sequence_direction: int
    fixed_size: SourceFixedOutputSize
    joint_spans_px: tuple[float, float]
    source_extent: WorkspaceExtent
    sampling_authority_box: Box
    mandatory_source_footprint: ConvexPolygon
    guard: WindowGuard
    requested_source_footprint: ConvexPolygon
    required_source_footprint: ConvexPolygon
    saturation_facts: tuple[FootprintSaturationFact, ...]
    coverage: DirectUseBudgetAssessment
    member_budgets: tuple[DirectUseBudgetAssessment, ...]
    veto_position_basis: ConvexPolygon | None = None
    terminal_pair: TerminalPair | None = None
    raster_source_footprint: ConvexPolygon | None = None
    measured_transport: (MeasuredTransportPair | AnchoredWidthReserve | SeparatedMargin | ApertureMargin
                         | PairedWidthMargin | PartitionEndMargin | None) = None
    field_source_footprint: ConvexPolygon | None = None
    prior_strip_normal_px: FiniteInterval | None = None
    paired_rail_trim_px: tuple[int, int] | None = None
    aperture_height: ApertureHeightMargin | None = None
    strip_balance_px: int = 0

    def __post_init__(self):
        if type(self.strip_balance_px) is not int or self.strip_balance_px and (
                self.prior_strip_normal_px is None or self.field_source_footprint or self.veto_position_basis
                or self.raster_source_footprint or self.guard.cross or self.saturation_facts or self.aperture_height
                or self.terminal_pair or self.requested_source_footprint != self.required_source_footprint):
            raise ValueError("strip balance requires the original registered two-sided measurement")

    def reserve_length(self, low, high):
        """Lock existing longitudinal slack only. Never move the window or clip a prior obligation."""
        axis = int(self.width_axis == BoundaryAxis.Y)
        prior = [point[axis] for point in self.mandatory_source_footprint]
        available = [point[axis] for point in self.required_source_footprint]
        a, b = min(prior), max(prior)
        start, end = min(a, max(min(available), low)), max(b, min(max(available), high))
        if start == a and end == b:
            return self
        return replace(self, guard=self.guard.include(length=FiniteInterval(start, end)))

    def registered_strip_dimensions(self, target):
        """Reconstruct an independent rail correction from its original scanner envelope."""
        prior = self.prior_strip_normal_px
        field = self.field_source_footprint
        if prior is None or field is None:
            return None
        k = int(self.width_axis == BoundaryAxis.Y)
        x, y = zip(*field)
        longitudinal, cross = (y, x) if k else (x, y)
        outer = min(longitudinal), max(longitudinal)
        inner = [p[1-k] for p in self.required_source_footprint]
        low, high = min(inner), max(inner)
        a, b = low - prior.minimum, prior.maximum - high
        bounds = ((low, outer[0], high, outer[1]) if k else (outer[0], low, outer[1], high))
        if (self.measured_transport or self.aperture_height or self.saturation_facts or self.guard.cross
                or self.terminal_pair or self.veto_position_basis or self.raster_source_footprint
                or self.required_source_footprint != self.requested_source_footprint
                or prior != FiniteInterval(min(cross), max(cross)) or prior.width > self.fixed_size.maximum_height_px
                or min(a, b) < 0 or not a+b or not float(a).is_integer() or not float(b).is_integer()
                or high-low < self.fixed_size.output_height_px
                or clip_convex_polygon_to_bounds(field, bounds) != self.mandatory_source_footprint):
            raise ValueError("registered scanner correction lost an original side or protected corner")
        width = self.fixed_size.composition_dimensions(outer[1]-outer[0], prior.width, target)[0]
        return width, high-low

    def before_rail_trim(self):
        """Rebuild the full-axis geometry used by the original transport proof."""
        if self.paired_rail_trim_px is None:
            return self
        k = int(self.width_axis == BoundaryAxis.Y)
        height = self.source_extent.width if k else self.source_extent.height
        a, b = self.paired_rail_trim_px
        low, high = a-.5, height-.5-b
        prior = self.raster_source_footprint
        if (any(type(n) is not int or n < 0 for n in (a, b)) or not 0 < a+b < height
                or prior is None or height <= self.fixed_size.output_height_px
                or high-low < raster_target(self)[1] or self.joint_spans_px[1] != high-low
                or self.required_source_footprint != self.requested_source_footprint
                or self.guard.cross is not None or self.saturation_facts or self.terminal_pair is not None
                or self.prior_strip_normal_px is not None or self.field_source_footprint is not None
                or self.veto_position_basis is not None
                or {p[1-k] for p in self.required_source_footprint} != {low, high}
                or min(p[1-k] for p in prior) != -.5 or max(p[1-k] for p in prior) != height-.5):
            raise ValueError("paired exterior changed the original full-axis obligation")
        start, end = min(p[k] for p in prior), max(p[k] for p in prior)
        bounds = (start, low, end, high) if not k else (low, start, high, end)
        if clip_convex_polygon_to_bounds(prior, bounds) != self.mandatory_source_footprint:
            raise ValueError("paired exterior changed the protected material")
        original = tuple(tuple(x if j == k else (-.5 if x == low else height-.5) for j, x in enumerate(p))
                         for p in self.required_source_footprint)
        return replace(self, mandatory_source_footprint=prior, raster_source_footprint=None, paired_rail_trim_px=None,
                       requested_source_footprint=original, required_source_footprint=original,
                       joint_spans_px=(self.joint_spans_px[0], float(height)))

    def expected_dimensions(self, cycle, target):
        """Reconstruct local limits without trusting the requested size or centre."""
        registered = self.registered_strip_dimensions(target)
        if registered is not None:
            if cycle:
                raise ValueError("registered scanner correction acquired an inferred cycle")
            return registered
        if self.paired_rail_trim_px is not None:
            prior = self.before_rail_trim()
            if cycle or prior.expected_dimensions(cycle, target) != prior.joint_spans_px:
                raise ValueError("paired exterior changed the original transport or height allowance")
            return prior.joint_spans_px[0], prior.joint_spans_px[1]-sum(self.paired_rail_trim_px)
        requirement = (self.mandatory_source_footprint if self.guard == WindowGuard()
                       else self.guard.include_visible(self))
        if self.measured_transport is not None and self.field_source_footprint is not None:
            requirement = self.field_source_footprint
        w, h = visible_spans(requirement, self.source_extent, self.width_axis,
                             basis=self.veto_position_basis)
        dimensions = _dimensions(self.fixed_size, max(cycle, w), h, target, self.prior_strip_normal_px,
                                 self.width_axis, requirement)
        if self.strip_balance_px:
            prior = self.prior_strip_normal_px
            cross = [p[int(self.width_axis == BoundaryAxis.X)] for p in self.required_source_footprint]
            height = dimensions[1]-abs(self.strip_balance_px)
            if (height < target[1] or min(cross) <= prior.minimum or max(cross) >= prior.maximum
                    or not math.isclose(min(cross)+max(cross), 2*prior.center+self.strip_balance_px,
                                        rel_tol=0., abs_tol=1.e-8)):
                raise ValueError("strip balance changed the protected side or the original raster allowance")
            dimensions = dimensions[0], height
        if self.aperture_height is not None:
            proof = self.aperture_height
            if (cycle or not proof.covers(self)
                    or not math.isclose(dimensions[1], proof.original_normal_px.width, rel_tol=0., abs_tol=1.e-8)):
                raise ValueError("paired aperture lost the original cross-axis allocation")
            dimensions = dimensions[0], self.joint_spans_px[1]
        if self.measured_transport is not None:
            proof = self.measured_transport
            span = proof.balanced_span(self, target[0])
            coordinates = tuple(p[int(self.width_axis == BoundaryAxis.Y)] for p in self.required_source_footprint)
            if ((cycle and dimensions[0] != cycle) or not proof.covers(self, cycle)
                    or not math.isclose(proof.original_span_px.width, dimensions[0], rel_tol=0., abs_tol=1e-8)
                    or span != FiniteInterval(min(coordinates), max(coordinates))):
                raise ValueError("measured transport lost its original span or registered endpoints")
            return span.width, dimensions[1]
        return dimensions

    @property
    def supported(self):
        return (all(f.source_boundary for f in self.saturation_facts)
                and (self.aperture_height is None or self.aperture_height.covers(self))
                and self.guard.covered(self.required_source_footprint, self.width_axis)
                and self.coverage.state == EvidenceState.SUPPORTED
                and bool(self.member_budgets)
                and all(b.state == EvidenceState.SUPPORTED for b in self.member_budgets))


@dataclass(frozen=True, slots=True)
class SourceComposition:
    """Width and height are diagnostics of the two maxima, never a crop size."""
    width_px: float
    height_px: float
    inferred_cycle_px: float
    windows: tuple[DirectPhotoWindow, ...]

    @property
    def supported(self):
        return bool(self.windows) and all(
            w.supported and (w.joint_spans_px[0] >= self.inferred_cycle_px if w.measured_transport is None
                             else w.measured_transport.covers(w.before_rail_trim(), self.inferred_cycle_px))
            for w in self.windows)

    @classmethod
    def from_windows(cls, cycle, windows):
        return cls(max(w.joint_spans_px[0] for w in windows),
                   max(w.joint_spans_px[1] for w in windows), cycle, windows)


def raster_target(row):
    source = row.source_extent
    return row.fixed_size.raster_target(source.width if row.width_axis == BoundaryAxis.X else source.height)


def inferred_cycle(fit):
    """For a wholly inferred interior, retain a full transport cycle across the phase interval.

    A rigid Grid centre cannot itself locate either face. This reserve can
    only restrict trimming. It supplies neither an edge nor an ordinal.
    """
    from .template_model import SequenceBindingUse
    bindings = fit.role_bindings
    if not any(a is None and b is None for a, b in zip(bindings[2:-2:2], bindings[3:-2:2], strict=True)):
        return 0.
    # Reserve the widest aperture and the registered minimum transport
    # gap. Any optional additional gap is not photo width. Add the resolution
    # of the best independently observed phase reference, not its uncertainty
    # extrapolated back across the strip. Every projected corner is still
    # checked separately. No direct anchor means no measured resolution.
    resolution = min((b.full_position_interval_px.width for b in bindings
                      if b is not None and b.use == SequenceBindingUse.PHASE_ANCHOR),
                     default=fit.phase_lattice_fit.absolute_phase_interval_px.width)
    gap = fit.template.nominal_gap_px
    return fit.template.frame_width_px.maximum + (gap.minimum if gap is not None else 0.) + resolution


def _basis(row):
    if isinstance(row, CommonOutputFootprint):
        return common_window_basis(row.members, row.mandatory_source_footprint, row.enclosing_veto_indices)
    return row.mandatory_source_footprint


def _lane_centers(rows, widths):
    """Balance each disjoint compartment within its own source domain."""
    from .template_raster_axis_coverage import fixed_compartment_window_starts

    if not all(r.compartment_window is not None or (
            not isinstance(r, CommonOutputFootprint) and r.raster_axis_long_start_px is not None)
            for r in rows):
        return (None,) * len(rows)
    first = rows[0]
    k = int(first.width_axis == BoundaryAxis.Y)
    length = (first.source_extent.width, first.source_extent.height)[k]
    order = first.sequence_direction
    spans = []
    for row in rows[::order]:
        points = visible_mandatory_footprint(row.mandatory_source_footprint, row.source_extent)
        spans.append(FiniteInterval(min(p[k] for p in points), max(p[k] for p in points)))
    starts = fixed_compartment_window_starts(spans, spans, widths[::order], length)
    if starts is None:
        return (None,) * len(rows)
    return tuple(s.center + width / 2 for s, width in zip(starts[::order], widths, strict=True))


def _window(row, basis, dimensions, long_center, guard, prior=None):
    source, authority = row.source_extent, row.sampling_authority_box
    common = isinstance(row, CommonOutputFootprint)
    members = row.members if common else (row,)
    preferred = None
    if long_center is not None:
        k = int(row.width_axis == BoundaryAxis.Y)
        cross = tuple(p[1-k] for p in basis)
        preferred = (long_center, (min(cross) + max(cross)) / 2)[::1-2*k]
    elif not common:
        preferred = native_window_preference(
            row.envelope.canonical_source_footprint, basis, row.width_axis,
            balance_width=row.balanced_review_width,
        )
    balance = 0
    if prior is not None:
        k = int(row.width_axis == BoundaryAxis.Y)
        x, y = preferred or tuple((min(v) + max(v)) / 2 for v in zip(*basis, strict=True))
        if common and not row.enclosing_veto_indices and guard.cross is None:
            balance = _strip_balance(members, 1-k, prior, basis, dimensions[1], raster_target(row)[1])
            dimensions = dimensions[0], dimensions[1]-abs(balance)
        center = prior.center + balance/2
        preferred = (x, center) if not k else (center, y)
    requested = fixed_output_rectangle(row.fixed_size, row.width_axis, basis, source,
                                       preferred_center=preferred, joint_size=dimensions)
    mandatory = row.mandatory_source_footprint
    saturation = _saturation_facts(requested, mandatory, authority, source)
    required = (clip_convex_polygon_to_bounds(requested, sampling_authority_bounds(authority, source))
                if saturation and all(f.source_boundary for f in saturation) else requested)
    budgets = tuple(fixed_output_coverage(member, requested=requested) for member in members)
    coverage = fixed_output_coverage(row, requested=requested) if common else budgets[0]
    return DirectPhotoWindow(row.geometry_id, row.lane_id, row.lane_ordinal, row.width_axis,
        row.sequence_direction, row.fixed_size, dimensions, source, authority, mandatory, guard, requested,
        required, saturation, coverage, budgets, basis if common and row.enclosing_veto_indices else None,
        prior_strip_normal_px=prior, strip_balance_px=balance)


def _contain_contour_centers(centers, rows, widths, prior_lengths):
    """Use recovered space on the measured side without padding the opposite side."""
    k = int(rows[0].width_axis == BoundaryAxis.Y)
    for i, (row, prior) in enumerate(zip(rows, prior_lengths, strict=True)):
        if prior is None:
            continue
        if row.enclosing_veto_indices:
            continue
        points = visible_mandatory_footprint(row.mandatory_source_footprint, row.source_extent)
        low, high = min(p[k] for p in points), max(p[k] for p in points)
        old_low = min(prior.minimum, low)
        old_high = max(prior.maximum, high)
        if (low, high) == (old_low, old_high):
            continue
        half = widths[i]/2
        if old_high-old_low <= widths[i]:
            centers[i] = (old_low+old_high)/2
        else:
            centers[i] = min(old_high-half, max(old_low+half, (low+high)/2))


def compose_source(rows, cycle=0., *, guards=None, prior_lengths=(), prior_normals=None):
    """Share calibration across lanes. Protect every live interpretation of each slot."""
    if not rows:
        return None
    first = rows[0]
    size = first.fixed_size
    if any(row.fixed_size != size or row.width_axis != first.width_axis or row.source_extent != first.source_extent
           for row in rows):
        raise ValueError("source composition mixed different physical calibrations")
    if guards is None:
        guards = (WindowGuard(),) * len(rows)
    requirements = tuple(r.mandatory_source_footprint if guard == WindowGuard() else guard.include_visible(r)
                         for r, guard in zip(rows, guards, strict=True))
    bases = tuple(_basis(r) if isinstance(r, CommonOutputFootprint) and r.enclosing_veto_indices else req
                  for r, req in zip(rows, requirements, strict=True))
    spans = tuple(visible_spans(req, r.source_extent, r.width_axis, basis=b)
                  for r, req, b in zip(rows, requirements, bases, strict=True))
    target = raster_target(first)
    if prior_normals is None:
        prior_normals = (None,) * len(rows)
    dimensions = tuple(_dimensions(size, max(cycle, w), h, target, prior, first.width_axis, req)
                       for (w, h), prior, req in zip(spans, prior_normals, requirements, strict=True))
    centers = []
    for _, lane in groupby(rows, key=lambda r: r.lane_id):
        group = tuple(lane)
        start = len(centers)
        widths = tuple(w for w, _ in dimensions[start:start+len(group)])
        centers.extend(_lane_centers(group, widths))
    if prior_lengths:
        _contain_contour_centers(centers, rows, tuple(w for w, _ in dimensions), prior_lengths)
    return SourceComposition.from_windows(cycle, tuple(
        _window(r, b, dims, c, g, prior)
        for r, b, dims, c, g, prior in zip(rows, bases, dimensions, centers, guards, prior_normals, strict=True)))


def compose_phase(proof, evidence):
    """Carry the exact same terminal and superseded stripe obligations into placement."""
    from .native_aperture_compartments import NativeApertureCompartmentEvidence
    from .native_stripe_width import stripe_guard_intervals
    from .template_bracketed_output import TransverseScanProtection
    from .template_phase_output import DividerOrdinalMeasurement

    rows = proof.common_outputs
    guards = [WindowGuard() for _ in rows]
    prior_lengths = ()
    for member in proof.members:
        if member.physical_refutation is not None:
            continue
        scan = member.bracketed_protection
        if not prior_lengths and isinstance(scan, TransverseScanProtection) and scan.paired_limits is not None:
            prior_lengths = tuple(x if x != y else None for (x, _), (y, _) in
                                  zip(scan.frame_extents, scan.intervals, strict=True))
        end = member.short_end_protection
        if end is None:
            continue
        domain = end.domain
        for i, span in enumerate(end.spans):
            index = i if domain.direction == 1 else len(rows)-1-i
            cross = domain.transverse if i == (len(rows)-1 if domain.high else 0) else None
            guards[index] = guards[index].include(span, cross)
            if i in (1, len(rows)-2):
                a, b = domain.width_positions[:2] if i == 1 else domain.width_positions[2:]
                guards[index] = guards[index].include(FiniteInterval(a.minimum, b.maximum))
    if isinstance(evidence, DividerOrdinalMeasurement) and evidence.stripe_width_ready:
        for spans in stripe_guard_intervals(proof, evidence.direction):
            for i, span in enumerate(spans[::evidence.direction]):
                guards[i] = guards[i].include(span)
    guarded = proof.guarded_enclosing
    if guarded is not None:
        coverage = guarded.coverage
        prior_lengths = tuple(p.prior_normal_interval_px for p in coverage.photos[::coverage.direction])
    plan = compose_source(rows, guards=guards, prior_lengths=prior_lengths)
    if (guarded is None and isinstance(evidence, NativeApertureCompartmentEvidence)
            and (evidence.width_evidence is not None or evidence.raster_measurement is not None)
            and all(m.raster_axis_long_start_px is None for r in rows for m in r.members)
            and plan is not None and plan.supported):
        return reserve_phase_runout(proof, plan)
    return plan


def _companion_reserve(frame, direction, maximum_width):
    """Keep the physical width hypothesis at the observed parent's reference trace."""
    from .template_placement import PositionSource

    left, right = (frame.start, frame.end)[::direction]
    for inferred, parent, low in ((left, right, True), (right, left, False)):
        direct = parent.line_evidence
        derived = inferred.line_evidence
        if (inferred.position_source != PositionSource.INFERRED_SEQUENCE
                or parent.position_source != PositionSource.OBSERVED_TRANSITION
                or direct is None or derived is None or direct.observation_id != derived.observation_id
                or direct.reference_trace_px != derived.reference_trace_px
                or direct.physical_position_offset_px != FiniteInterval.exact(0.)):
            continue
        positions = parent.full_position_interval_px
        return (low, positions.minimum - maximum_width if low else positions.maximum + maximum_width)
    return None


def reserve_inferred_sides(owner, plan, *, measured=None, contacts=None):
    """Protect existing reserve before spending optional space on a common output.

    An inferred edge and its observed parent share one line. The fitted pitch
    narrows the correlated width, but gives no second observation of that side.
    Reproject from the parent once, never add that width to the inferred edge.
    """
    if plan is None or not plan.supported:
        return plan
    windows = list((measured or plan).windows)
    for i, w in enumerate(plan.windows):
        if (w.saturation_facts or w.veto_position_basis or w.prior_strip_normal_px
                or w.requested_source_footprint != w.required_source_footprint):
            continue
        axis = int(w.width_axis == BoundaryAxis.Y)
        visible = [p[axis] for p in w.required_source_footprint]
        prior = [p[axis] for p in w.mandatory_source_footprint]
        a, b = min(prior), max(prior)
        if a == min(visible) and b == max(visible):
            continue
        group = owner.frame_member_indices[i] if owner.frame_member_indices else range(len(owner.placements))
        # A complete bracket already includes the original intervals of
        # both adjacent photos, measured independently of this slot.
        transport = windows[i].measured_transport
        bracket = (transport.bracket if isinstance(transport, MeasuredTransportPair)
                   and transport.covers(windows[i], plan.inferred_cycle_px) else None)
        for index in group:
            placement = owner.placements[index]
            template = placement.sequence_fit.template
            width = bracket.peer_width_px if bracket is not None else template.frame_width_px
            reserve = _companion_reserve(placement.frames[i], template.direction, width.maximum)
            if reserve is not None:
                low, value = reserve
                if low:
                    a = min(a, max(min(visible), value))
                else:
                    b = max(b, min(max(visible), value))
        if a < min(prior) or b > max(prior):
            guard = w.guard.include(length=FiniteInterval(a, b))
            # An independently narrowed window can survive only if the
            # entire additional interval still lies inside that same slot.
            if windows[i].measured_transport and guard.covered(windows[i].required_source_footprint, w.width_axis):
                continue
            windows[i] = replace(w, guard=guard)
    if plan.inferred_cycle_px and contacts is not None:
        from .measured_transport import reserve_inferred_contacts

        for i, w in enumerate(windows):
            windows[i] = reserve_inferred_contacts(owner, i, w, contacts)
    return plan.from_windows(plan.inferred_cycle_px, tuple(windows))


def measured_aperture_windows(owner, rows, plan):
    # Both axes use the initial rectangle for their projections.
    return paired_width_windows(owner, rows, measured_height_windows(owner, rows, plan))


def compose_selected(lanes):
    from .template_common_output import CommonHOutput
    from .template_phase_output import CommonPhaseOutput
    from .template_placement import FormatPlacement

    if len(lanes) == 1 and lanes[0].output_footprints:
        lane = lanes[0]
        target = lane.selected_placement
        primary = (isinstance(target, FormatPlacement) and lane.primary_output_qualification is not None
                   and lane.primary_output_qualification.state == EvidenceState.SUPPORTED)
        if lane.terminal_composition is not None:
            if tuple(w.geometry_id for w in lane.terminal_composition.windows) != tuple(
                    row.geometry_id for row in lane.output_footprints):
                raise ValueError("end balance changed the selected photo identities")
            plan = lane.terminal_composition
        else:
            plan = (target.delivery_composition(registered_contacts(lane.prepared)) if isinstance(target, CommonHOutput)
                    else target.composition if isinstance(target, CommonPhaseOutput)
                    else lane.placement_proposal.composition)
        if lane.raster_exterior is not None:
            from .native_raster_exterior import compose_raster_material
            from .native_registered_margin import primary_exterior_parent

            return compose_raster_material(plan, lane.output_footprints, lane.raster_exterior,
                lane.prepared.source_scan_geometry.scale_authority.height_axis_px_per_mm.maximum,
                phase=target if isinstance(target, CommonPhaseOutput) else None,
                common=target if isinstance(target, CommonHOutput) else None,
                native=primary_exterior_parent(lane.primary_output_qualification.evidence,
                    lane.prepared.native_optical_ordinals, lane.prepared.optical_stock_topology,
                    lane.prepared.native_divider_ordinals)
                if primary else None)
        if isinstance(target, CommonPhaseOutput):
            return target.delivery_composition
        if primary and lane.terminal_composition is None:
            plan = measured_transport_windows(target, plan, primary_rows=lane.output_footprints)
        if isinstance(target, CommonHOutput) or primary:
            return measured_aperture_windows(target, lane.output_footprints, plan)
        return plan
    rows = tuple(row for lane in lanes for row in lane.output_footprints)
    cycle = max((inferred_cycle(lane.selected_placement.sequence_fit) for lane in lanes
                 if isinstance(lane.selected_placement, CommonHOutput)), default=0.)
    return compose_source(rows, cycle)
