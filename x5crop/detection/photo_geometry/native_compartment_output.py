"""Bound a native photo's protection with a full-source material compartment."""

from dataclasses import dataclass, replace

from ...domain import Box, FiniteInterval, WorkspaceExtent
from .model import BoundaryAxis
from ...geometry.convex import clip_convex_polygon_to_bounds, convex_hull


@dataclass(frozen=True, slots=True)
class NativeCompartmentOutputProtection:
    lane_id: str
    lane_ordinal: int
    width_axis: BoundaryAxis
    source_extent: WorkspaceExtent
    native_interval: FiniteInterval
    independent_aperture_positions: tuple[FiniteInterval, ...]
    original_mandatory: tuple[tuple[float, float], ...]
    bounded_mandatory: tuple[tuple[float, float], ...]

    def __post_init__(self):
        if (not self.lane_id or self.lane_ordinal < 1 or not isinstance(self.width_axis, BoundaryAxis)
                or not isinstance(self.source_extent, WorkspaceExtent)
                or not isinstance(self.native_interval, FiniteInterval)
                or len(self.original_mandatory) < 3 or len(self.bounded_mandatory) < 3
                or any(not isinstance(interval, FiniteInterval) for interval in self.independent_aperture_positions)
                or self.original_mandatory == self.bounded_mandatory):
            raise ValueError('photo compartment protection requires distinct native and measured geometries')


def bound_native_compartment_output(original, canonical, *, lane_id, lane_ordinal, width_axis,
                                    source_extent, independent_aperture_positions, native_interval):
    """Restrict propagated uncertainty while preserving the visible fit and its raw boundaries."""
    from .output_model import visible_mandatory_footprint
    visible = visible_mandatory_footprint(canonical, source_extent)
    long_axis = 0 if width_axis == BoundaryAxis.X else 1
    short_axis = 1 - long_axis
    if (not visible or any(not native_interval.contains(point[long_axis]) for point in visible)
            or any(not (native_interval.contains(interval.minimum) and native_interval.contains(interval.maximum))
                   for interval in independent_aperture_positions)):
        return None
    short_positions = tuple(point[short_axis] for point in original)
    short_min, short_max = min(short_positions), max(short_positions)
    if long_axis == 0:
        bounds = (native_interval.minimum, short_min, native_interval.maximum, short_max)
    else:
        bounds = (short_min, native_interval.minimum, short_max, native_interval.maximum)
    protected = clip_convex_polygon_to_bounds(original, bounds)
    if len(protected) < 3 or protected == original:
        return None
    return NativeCompartmentOutputProtection(lane_id, lane_ordinal, width_axis, source_extent,
        native_interval, independent_aperture_positions, original, protected)


def cover_optical_compartments(placement, outputs, protection):
    """Cover each optically bounded compartment and the original output requirements."""
    if protection is None or not outputs:
        return ()
    plan = protection.exterior.plan
    axis = placement.width_axis
    extent = outputs[0].source_extent
    shape = (extent.width, extent.height) if axis == BoundaryAxis.X else (extent.height, extent.width)
    axis_index = int(axis == BoundaryAxis.Y)
    if (plan.width_axis != axis or protection.lane_id != placement.lane_id
            or (plan.source_trace_length, plan.source_normal_length) != shape
            or placement.photo_frame_measurement_scope is not None
            or not len(outputs) == len(protection.photo_intervals) == len(placement.frames)
            or any(output.source_extent != extent or output.native_compartment_protection is not None
                   or output.raster_axis_long_start_px is not None
                   or output.sampling_authority_box != Box(0, 0, extent.width, extent.height) for output in outputs)):
        return ()
    intervals = protection.photo_intervals
    collar = protection.terminal_collar
    if collar is not None:
        terminal = collar.protected_extent_px
        long = intervals[-1 if collar.increasing_side else 0][0]
        known = [point[axis_index] for output in outputs for point in output.envelope.canonical_source_footprint]
        if (terminal.width >= placement.sequence_fit.template.frame_width_px.minimum
                or not (long.contains(terminal.minimum) and long.contains(terminal.maximum))
                or (max(known) > terminal.minimum if collar.increasing_side else min(known) < terminal.maximum)):
            return ()
    return _cover_measured_intervals(placement, outputs, intervals)


def _cover_measured_intervals(placement, outputs, intervals):
    from .output_model import BoundaryProtectionFact
    from .template_output import _canonical_boundaries, _expansion_px, _fixed_source_window

    axis_index = int(placement.width_axis == BoundaryAxis.Y)
    extent = outputs[0].source_extent
    shape = (extent.width, extent.height) if axis_index == 0 else (extent.height, extent.width)
    if placement.sequence_fit.template.direction < 0:
        intervals = intervals[::-1]
    rebuilt = []
    for frame, original, (long, normal) in zip(placement.frames, outputs, intervals, strict=True):
        if (not -.5 <= long.minimum < long.maximum <= shape[0] - .5
                or not -.5 <= normal.minimum < normal.maximum <= shape[1] - .5
                or any(not long.contains(point[axis_index]) for point in original.envelope.canonical_source_footprint)):
            return ()
        rectangle = ((left, y) if axis_index == 0 else (y, left)
                     for left in (long.minimum, long.maximum) for y in (normal.minimum, normal.maximum))
        mandatory = convex_hull((*original.mandatory_source_footprint, *rectangle))
        requested, required, saturation = _fixed_source_window(placement, frame, mandatory, extent,
                                                              original.sampling_authority_box)
        boundaries = _canonical_boundaries(frame)
        protections = tuple(BoundaryProtectionFact(fact.role, fact.measurement_expansion_px,
            fact.local_boundary_residual_px, _expansion_px(boundaries[fact.role], mandatory))
            for fact in original.boundary_protections)
        rebuilt.append(replace(original, mandatory_source_footprint=mandatory, requested_source_footprint=requested,
            required_source_footprint=required, saturation_facts=saturation, boundary_protections=protections))
    return tuple(rebuilt)


@dataclass(frozen=True, slots=True)
class OpticalOrdinalOutputProtection:
    source_id: str
    lane_id: str
    query_id: str
    width_axis: BoundaryAxis
    source_shape: tuple[int, int]
    direction: int
    long_intervals: tuple[FiniteInterval, ...]

    def __post_init__(self):
        if (not self.source_id or not self.lane_id or not self.query_id or self.direction not in (-1,1)
                or not isinstance(self.width_axis,BoundaryAxis)
                or len(self.source_shape)!=2 or any(type(value) is not int or value<=0 for value in self.source_shape)
                or len(self.long_intervals)<2
                or any(not -.5<=item.minimum<item.maximum<=self.source_shape[0]-.5 for item in self.long_intervals)
                or any(left.maximum>=right.minimum for left,right in zip(self.long_intervals,self.long_intervals[1:]))):
            raise ValueError("optical protection requires ordered, disjoint source photo intervals")


def cover_optical_ordinal_output(placement, outputs, protection):
    """Protect the complete sampled short axis, fitting between the neighboring apertures."""
    if not isinstance(protection, OpticalOrdinalOutputProtection) or not outputs:
        return ()
    extent = outputs[0].source_extent
    axis = placement.width_axis
    shape = (extent.width, extent.height) if axis == BoundaryAxis.X else (extent.height, extent.width)
    size = placement.source_scan_geometry.fixed_output_size
    height = placement.source_scan_geometry.height_state.extent_projection_px()
    if (protection.lane_id != placement.lane_id or protection.width_axis != axis
            or protection.source_shape != shape
            or protection.direction != placement.sequence_fit.template.direction
            or len(outputs) != len(protection.long_intervals) or len(outputs)!=placement.output_slot_count
            or placement.photo_frame_measurement_scope is not None
            or height.minimum * (1 + 2 * size.margin_ratio_per_side) < shape[1]
            or any(output.sampling_authority_box != Box(0, 0, extent.width, extent.height) for output in outputs)):
        return ()
    short = FiniteInterval(-.5, shape[1]-.5)
    covered = _cover_measured_intervals(placement, outputs, tuple((long, short) for long in protection.long_intervals))
    if not covered:
        return ()
    axis_index = int(axis == BoundaryAxis.Y)
    ordered = covered[::protection.direction]
    for left, right, a, b in zip(ordered[:-1], ordered[1:],
            protection.long_intervals[:-1], protection.long_intervals[1:], strict=True):
        if (max(point[axis_index] for point in left.required_source_footprint) >= b.minimum-.5
                or min(point[axis_index] for point in right.required_source_footprint) <= a.maximum+.5):
            return ()
    return covered
