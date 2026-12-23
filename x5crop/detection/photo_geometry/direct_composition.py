"""Solve the delivered source windows from physical obligations, before CandidateGate."""

from dataclasses import dataclass
from itertools import groupby

from ...domain import Box, EvidenceState, FiniteInterval, WorkspaceExtent
from ...geometry.convex import ConvexPolygon, clip_convex_polygon_to_bounds
from .model import BoundaryAxis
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

    @property
    def supported(self):
        return (all(f.source_boundary for f in self.saturation_facts)
                and self.guard.covered(self.required_source_footprint, self.width_axis)
                and self.coverage.state == EvidenceState.SUPPORTED
                and bool(self.member_budgets)
                and all(b.state == EvidenceState.SUPPORTED for b in self.member_budgets))


@dataclass(frozen=True, slots=True)
class SourceComposition:
    width_px: float
    height_px: float
    inferred_cycle_px: float
    windows: tuple[DirectPhotoWindow, ...]

    @property
    def supported(self):
        return (self.width_px >= self.inferred_cycle_px and bool(self.windows)
                and all(w.supported for w in self.windows))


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


def _lane_centers(rows, width):
    """Use clear space between disjoint measured compartments when it exists."""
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
    starts = fixed_compartment_window_starts(spans, spans, width, length)
    if starts is None:
        return (None,) * len(rows)
    return tuple(s.center + width / 2 for s in starts[::order])


def _window(row, basis, dimensions, long_center, guard):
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
        required, saturation, coverage, budgets)


def compose_source(rows, cycle=0., *, guards=None):
    """All slots and lanes share one W/H. The two axes may need different reserves."""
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
    width, height = size.composition_dimensions(max(cycle, max(s[0] for s in spans)), max(s[1] for s in spans))
    centers = tuple(center for _, lane in groupby(rows, key=lambda r: r.lane_id)
                    for center in _lane_centers(tuple(lane), width))
    return SourceComposition(width, height, cycle, tuple(
        _window(r, b, (width, height), c, g) for r, b, c, g in zip(rows, bases, centers, guards, strict=True)))


def compose_phase(proof, evidence):
    """Carry the exact same terminal and superseded stripe obligations into placement."""
    from .native_stripe_width import stripe_guard_intervals
    from .template_phase_output import DividerOrdinalMeasurement

    rows = proof.common_outputs
    guards = [WindowGuard() for _ in rows]
    for member in proof.members:
        end = member.short_end_protection
        if member.physical_refutation is not None or end is None:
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
    return compose_source(rows, guards=guards)


def compose_selected(lanes):
    from .template_common_output import CommonHOutput
    from .template_phase_output import CommonPhaseOutput

    if len(lanes) == 1 and lanes[0].output_footprints:
        lane = lanes[0]
        target = lane.selected_placement
        if isinstance(target, (CommonHOutput, CommonPhaseOutput)):
            return target.composition
        return lane.placement_proposal.composition
    rows = tuple(row for lane in lanes for row in lane.output_footprints)
    cycle = max((inferred_cycle(lane.selected_placement.sequence_fit) for lane in lanes
                 if isinstance(lane.selected_placement, CommonHOutput)), default=0.)
    return compose_source(rows, cycle)
