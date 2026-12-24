"""Protect all visible short-axis pixels under independently ordered long edges."""

from dataclasses import dataclass, replace
from functools import cached_property
import math

from ...domain import Box, EvidenceState, FiniteInterval, WorkspaceExtent
from ...formats import OUTPUT_PROTECTION_SPEC
from .source_geometry import SourceFixedOutputSize
from ...geometry.convex import clip_convex_polygon_to_bounds, convex_hull
from .line_observations import SourceCoordinateLine
from .model import BoundaryAxis, BoundaryRole
from .output_model import (
    BoundaryProtectionFact, OutputBoundaryUse, OutputFootprint,
    fixed_output_rectangle, raster_axis_window_center, sampling_authority_bounds,
)
from .template_adjacency_topology import AdjacencyContinuityKind
from .template_output import _canonical_boundaries, _line_expansion_px, _saturation_facts, _sequence_line_extent
from .template_placement import FormatPlacement, PositionSource


@dataclass(frozen=True, slots=True)
class ScannerStockAxisInput:
    measured_photo_limits: tuple[FiniteInterval, ...]
    original_long_protection: tuple[FiniteInterval, ...]
    original_vertex_counts: tuple[int, ...]
    shared_contacts: tuple[tuple[int, FiniteInterval], ...] = ()

    def __post_init__(self):
        if (len(self.original_vertex_counts) != len(self.original_long_protection)
                or any(type(count) is not int or count < 3 for count in self.original_vertex_counts)):
            raise ValueError("scanner stock needs the vertices of every original footprint")


@dataclass(frozen=True)
class RasterAxisCoverage:
    """All visible long-axis requirements and independently bounded fixed windows."""

    source_extent: WorkspaceExtent
    required_long_intervals_px: tuple[FiniteInterval, ...]
    requested_long_start_intervals_px: tuple[FiniteInterval, ...]
    scanner_stock: ScannerStockAxisInput | None = None

    def __post_init__(self):
        if (not isinstance(self.source_extent, WorkspaceExtent)
                or not self.required_long_intervals_px
                or len(self.required_long_intervals_px) != len(self.requested_long_start_intervals_px)):
            raise ValueError("whole-axis protection lacks its complete source and slot set")


def _native_extent(boundary, short_axis):
    evidence = boundary.line_evidence
    if (boundary.position_source != PositionSource.OBSERVED_TRANSITION
            or evidence is None or evidence.effective_physical_line_region is None
            or evidence.physical_position_offset_px != FiniteInterval.exact(0.0)):
        return None
    try:
        result, _ = _sequence_line_extent(boundary, short_axis, boundary.full_position_interval_px)
    except ValueError:
        return None
    connection = evidence.sequence_connection_constraint
    if connection is not None:
        raw = connection.raw_position_interval_px
        return FiniteInterval(min(raw.minimum, result.minimum), max(raw.maximum, result.maximum))
    return result


def _shift_by_width(interval, width, sign):
    if sign > 0:
        return FiniteInterval(interval.minimum + width.minimum, interval.maximum + width.maximum)
    return FiniteInterval(interval.minimum - width.maximum, interval.maximum - width.minimum)


def raster_axis_coverage_bounds(placement, *, scanner_stock=None):
    if scanner_stock is not None:
        # Single pass over each mandatory polygon, including replay. Each
        # vertex supplies one scalar and two comparisons. Projection of the
        # four corners and all budget checks remain per-frame costs.
        count = len(placement.frames)
        if len(scanner_stock.original_vertex_counts) != count:
            raise ValueError("scanner stock lost a mandatory footprint")
        vertices = sum(scanner_stock.original_vertex_counts)
        return 4096 + 4096 * count + 32 * vertices, 8192 + 4096 * count + 256 * vertices
    vertices = []
    for frame in placement.frames:
        for boundary in (frame.start, frame.end):
            evidence = boundary.line_evidence
            region = None if evidence is None else evidence.effective_physical_line_region
            vertices.append(0 if region is None else len(region.vertices))
    return (4096 + 1024 * len(vertices) + 256 * sum((count + 1) ** 2 for count in vertices),
            8192 + 4096 * len(placement.frames) + 256 * (max(vertices, default=0) + 1))


def plan_raster_axis_coverage(placement: FormatPlacement, phase, source_extent: WorkspaceExtent):
    """Close both aperture axes using registered long edges and the actual raster."""
    fit = placement.sequence_fit
    template = fit.template
    source = placement.source_scan_geometry
    size = source.fixed_output_size
    short_length = source_extent.height if placement.width_axis == BoundaryAxis.X else source_extent.width
    long_length = source_extent.width if placement.width_axis == BoundaryAxis.X else source_extent.height
    direct = phase.direct_role_binding_authority
    nominal = phase.calibrated_nominal_grid_evidence
    outer = phase.outer_frame_observation_authority
    if (fit != phase.best
            or nominal is not None and (nominal.state != EvidenceState.SUPPORTED
                or nominal.inferred_adjacency_ordinals or nominal.unobserved_frame_ordinals)
            or placement.cross_fit.boundary_use != OutputBoundaryUse.APERTURE_PAIR
            or placement.photo_frame_measurement_scope is not None
            or template.count < 2 or direct is None or direct.state != EvidenceState.SUPPORTED
            or outer is None or outer.state != EvidenceState.SUPPORTED
            or template.frame_height_px is None
            or min(size.maximum_height_px, template.frame_height_px.minimum * OUTPUT_PROTECTION_SPEC.maximum_protected_span_ratio)
                < short_length
            or len(phase.adjacency_continuity_observations) != template.count - 1
            or any(item.kind != AdjacencyContinuityKind.SEPARATOR_MATERIAL
                   or item.state != EvidenceState.SUPPORTED
                   for item in phase.adjacency_continuity_observations)):
        return None
    if any(not fact.has_width_independent_coordinate_authority for fact in direct.facts):
        return None
    if not all(fit.role_bindings[1:-1]) or not direct.facts:
        return None
    if len({fact.observation_id for fact in direct.facts}) != len(direct.facts):
        return None

    short_axis = FiniteInterval(-0.5, short_length - 0.5)
    direction = template.direction
    extents = []
    for frame in placement.frames:
        start, end = (_native_extent(boundary, short_axis) for boundary in (frame.start, frame.end))
        if start is None:
            if frame.lane_ordinal != 1 or end is None or fit.role_bindings[0] is not None:
                return None
            start = _shift_by_width(end, template.frame_width_px, -direction)
        if end is None:
            if frame.lane_ordinal != template.count or fit.role_bindings[-1] is not None:
                return None
            end = _shift_by_width(start, template.frame_width_px, direction)
        left, right = (start, end) if direction > 0 else (end, start)
        if left.maximum >= right.minimum:
            return None
        extent = FiniteInterval(left.minimum - 0.5, right.maximum + 0.5)
        for guard in placement.terminal_stock_protections:
            if guard.at_frame(frame.lane_ordinal, placement.output_slot_count):
                outer = guard.required_source_normal_px
                extent = FiniteInterval(min(extent.minimum, outer.minimum - .5),
                                        max(extent.maximum, outer.maximum + .5))
        if extent.minimum < -0.5 or extent.maximum > long_length - 0.5:
            return None
        extents.append(extent)

    ordered = tuple(extents) if direction > 0 else tuple(reversed(extents))
    starts = raster_long_window_starts(ordered, size.width_for_span(max(x.width for x in ordered)), long_length)
    if starts is None:
        starts = fixed_compartment_window_starts(ordered, ordered, size, long_length)
        if starts is None:
            return None
    return RasterAxisCoverage(source_extent, tuple(extents), starts if direction > 0 else starts[::-1])


def raster_long_window_starts(ordered, requested_width, source_length):
    """Reserve both neighbors through source pixel-cell boundaries."""
    # One shared cut for both adjacent windows. Rounding independently
    # around two different limits can include the same source pixel twice.
    cuts = [-0.5]
    for left, right in zip(ordered, ordered[1:]):
        lower = math.ceil(max(left.maximum, cuts[-1] + requested_width) + 0.5) - 0.5
        upper = math.floor(right.minimum + 0.5) - 0.5
        if lower > upper:
            return None
        cuts.append(lower)
    cuts.append(source_length - 0.5)
    starts = []
    for index, extent in enumerate(ordered):
        lower = max(cuts[index], extent.maximum - requested_width)
        upper = min(extent.minimum, cuts[index + 1] - requested_width)
        if lower > upper:
            return None
        starts.append(FiniteInterval(lower, upper))
    return tuple(starts)


def scanner_stock_axis_input(outputs, photo_limits, width_axis, *, shared_contacts=()):
    axis = int(width_axis == BoundaryAxis.Y)
    spans, counts = [], []
    for output in outputs:
        polygon = output.mandatory_source_footprint
        lower, upper = math.inf, -math.inf
        for point in polygon:
            value = point[axis]
            if value < lower:
                lower = value
            if value > upper:
                upper = value
        spans.append(FiniteInterval(lower, upper))
        counts.append(len(polygon))
    return ScannerStockAxisInput(photo_limits, tuple(spans), tuple(counts), shared_contacts)


def plan_scanner_stock_axis_coverage(placement, phase, source_extent, measured):
    """Keep all original requirements and the full scanned height of every photo."""
    source = placement.source_scan_geometry
    size = source.fixed_output_size
    fit = placement.sequence_fit
    direction = fit.template.direction
    count = placement.output_slot_count
    short_length = source_extent.height if placement.width_axis == BoundaryAxis.X else source_extent.width
    long_length = source_extent.width if placement.width_axis == BoundaryAxis.X else source_extent.height
    height = source.height_state.extent_projection_px()
    if (fit != phase.best or count != fit.template.count or not isinstance(measured, ScannerStockAxisInput)
            or placement.cross_fit.boundary_use != OutputBoundaryUse.APERTURE_PAIR
            or placement.photo_frame_measurement_scope is not None
            or min(size.maximum_height_px, height.minimum * OUTPUT_PROTECTION_SPEC.maximum_protected_span_ratio) < short_length):
        return None
    visible = measured.measured_photo_limits
    requirements = measured.original_long_protection[::direction]
    source_maximum = long_length - .5
    if (not len(requirements) == len(visible) == count
            or any(not -.5 <= interval.minimum < interval.maximum <= source_maximum for interval in visible)
            or any(a.maximum >= b.minimum for a, b in zip(visible, visible[1:]))):
        return None
    protected = tuple(FiniteInterval(max(-.5, min(actual.minimum, original.minimum)),
                                    min(source_maximum, max(actual.maximum, original.maximum)))
                      for actual, original in zip(visible, requirements, strict=True))
    if measured.shared_contacts:
        # A clipped short-side transition can split the original component
        # but provides no crop limit. Preserve every such pixel in both crops.
        expanded = list(protected)
        for ordinal, band in measured.shared_contacts:
            if (not 1 <= ordinal < count or not visible[ordinal - 1].maximum <= band.minimum
                    < band.maximum <= visible[ordinal].minimum):
                return None
            left, right = expanded[ordinal - 1:ordinal + 1]
            expanded[ordinal - 1] = FiniteInterval(left.minimum, max(left.maximum, band.maximum))
            expanded[ordinal] = FiniteInterval(min(right.minimum, band.minimum), right.maximum)
        protected = tuple(expanded)
    starts = fixed_compartment_window_starts(visible, protected, size, long_length)
    if starts is None:
        return None
    return RasterAxisCoverage(source_extent, protected[::direction], starts[::direction], measured)


def fixed_compartment_window_starts(visible, protected, width, long_length):
    """Locate each protected span using calibrated, common or per-slot widths."""
    if len(visible) != len(protected) or any(a.maximum >= b.minimum for a, b in zip(visible, visible[1:])):
        return None
    starts = []
    source_maximum = long_length - .5
    sizing = width
    for index, own in enumerate(protected):
        if isinstance(sizing, SourceFixedOutputSize):
            width = sizing.width_for_span(own.width)
        else:
            width = sizing[index] if isinstance(sizing, tuple) else sizing
        previous_end = -.5 if index == 0 else visible[index - 1].maximum
        next_start = source_maximum if index == len(visible) - 1 else visible[index + 1].minimum
        left = previous_end if index == 0 else math.ceil(previous_end + 1.)
        right = next_start if index == len(visible) - 1 else math.floor(next_start - 1.)
        # For an exact fit the start is measured. A subtraction round trip
        # can put the derived lower limit one ULP beyond that very start.
        first = own.minimum if width == own.width else own.maximum - width
        lower = max(left, first)
        upper = min(own.minimum, right - width)
        if lower <= upper:
            starts.append(FiniteInterval(lower, upper))
            continue
        # Only the border may include a neighboring photo. Independent
        # ownership must already separate the complete protected photos.
        if not previous_end <= own.minimum <= own.maximum <= next_start:
            return None
        lower = max(-.5, first)
        upper = min(own.minimum, source_maximum - width)
        if lower > upper:
            return None
        # When the clear span is too narrow, starting between its two
        # limiting offsets keeps its entire usable span inside the crop.
        near, far = sorted((left, right - width))
        starts.append(FiniteInterval(max(lower, min(near, upper)),
                                     max(lower, min(far, upper))))
    return tuple(starts)


def common_raster_starts(plans, width, axis, direction):
    """Prefer a clear border using the complete union and the newly measured common width."""
    head = plans[0]
    extent, stock = head.source_extent, head.scanner_stock
    if (stock is None or direction not in (-1, 1)
            or any(p.source_extent != extent or p.scanner_stock is None
                   or p.scanner_stock.measured_photo_limits != stock.measured_photo_limits
                   or p.scanner_stock.shared_contacts != stock.shared_contacts for p in plans)):
        raise ValueError("common raster window lost the original photo partition")
    length = extent.width if axis == BoundaryAxis.X else extent.height
    union = tuple(FiniteInterval(min(r.minimum for r in slot), max(r.maximum for r in slot))
                  for slot in zip(*(p.required_long_intervals_px for p in plans), strict=True))
    starts = fixed_compartment_window_starts(stock.measured_photo_limits, union[::direction], width, length)
    if starts is None:
        raise ValueError("common raster window cannot cover all original obligations at the fixed width")
    return starts[::direction]


@dataclass(frozen=True)
class RasterAxisProjection:
    """One immutable set of projection operands per member, never shared between candidates."""

    original_outputs: tuple[OutputFootprint, ...]
    coverage: RasterAxisCoverage
    lines: tuple[tuple[SourceCoordinateLine, ...], ...]

    @cached_property
    def projected(self):
        return tuple(project_raster_lines(lines, raw, self.coverage)
                     for lines, raw in zip(self.lines, self.original_outputs, strict=True))

    def matches_projection(self, placement, outputs):
        return (len(self.lines) == len(self.original_outputs) == len(placement.frames)
                and all(raw.raster_axis_long_start_px is None and raw.width_axis == placement.width_axis
                        and raw.lane_ordinal == frame.lane_ordinal and raw.envelope.placement_id == placement.placement_id
                        and lines == raster_projection_lines(frame)
                        for raw, lines, frame in zip(self.original_outputs, self.lines, placement.frames, strict=True))
                and self.projected == outputs)


def raster_projection_lines(frame):
    return tuple(boundary.line for boundary in _canonical_boundaries(frame).values())


def raster_axis_output_footprint(placement, original: OutputFootprint, proof: RasterAxisCoverage):
    if placement.width_axis != original.width_axis:
        raise ValueError("whole-axis protection changed its source axis")
    return project_raster_lines(raster_projection_lines(placement.frames[original.lane_ordinal - 1]), original, proof)


def project_raster_lines(lines, original: OutputFootprint, proof: RasterAxisCoverage):
    """Use the existing fixed crop and saturation contract for the raster proof."""
    source = proof.source_extent
    if (source != original.source_extent or original.sampling_authority_box != Box(0, 0, source.width, source.height)):
        raise ValueError("whole-axis protection requires the actual full-source lane")
    index = original.lane_ordinal - 1
    own, start = proof.required_long_intervals_px[index], proof.requested_long_start_intervals_px[index]
    cross_length = source.height if original.width_axis == BoundaryAxis.X else source.width
    corners = ((own.minimum, -0.5), (own.maximum, -0.5),
               (own.maximum, cross_length - 0.5), (own.minimum, cross_length - 0.5))
    if original.width_axis == BoundaryAxis.Y:
        corners = tuple((short, long) for long, short in corners)
    mandatory = convex_hull(corners)
    requested = fixed_output_rectangle(original.fixed_size, original.width_axis, mandatory, source,
        preferred_center=raster_axis_window_center(original.fixed_size, original.width_axis, source, start, mandatory))
    saturation = _saturation_facts(requested, mandatory, original.sampling_authority_box, source)
    if any(not fact.source_boundary for fact in saturation):
        raise ValueError("whole-axis protection reached an internal lane edge")
    required = clip_convex_polygon_to_bounds(requested, sampling_authority_bounds(original.sampling_authority_box, source))
    protections = []
    for role, line in zip((BoundaryRole.START, BoundaryRole.END, BoundaryRole.TOP, BoundaryRole.BOTTOM),
                          lines, strict=True):
        expansion = _line_expansion_px(role, line, mandatory)
        protections.append(BoundaryProtectionFact(role, expansion, 0.0, expansion))
    return replace(original, mandatory_source_footprint=mandatory, requested_source_footprint=requested,
        required_source_footprint=required, boundary_protections=tuple(protections),
        saturation_facts=saturation, raster_axis_long_start_px=start)
