"""Bound a native photo's protection with a full-source material compartment."""

from dataclasses import dataclass, replace

from ...domain import Box, FiniteInterval, WorkspaceExtent
from ...formats import OUTPUT_PROTECTION_SPEC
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


@dataclass(frozen=True, slots=True)
class NativeCompartmentFixedWindow:
    """A fixed long-axis position within the source, protecting the entire photo."""

    long_start_px: FiniteInterval

    def __post_init__(self):
        if not isinstance(self.long_start_px, FiniteInterval):
            raise ValueError("measured compartment window requires an original start interval")

    @classmethod
    def within_clear_bounds(cls, bounds, width_axis, fixed_size, mandatory):
        if bounds is None:
            return None
        long_index = int(width_axis == BoundaryAxis.Y)
        positions = tuple(point[long_index] for point in mandatory)
        width = fixed_size.width_for_span(max(positions)-min(positions))
        first = max(bounds.minimum, max(positions) - width)
        past = min(bounds.maximum - width, min(positions))
        return cls(FiniteInterval(first, past)) if first <= past else None

    def preferred_center(self, width_axis, fixed_size, mandatory):
        long_index = int(width_axis == BoundaryAxis.Y)
        short = tuple(point[1 - long_index] for point in mandatory)
        short_center = (min(short) + max(short)) * .5
        long = tuple(point[long_index] for point in mandatory)
        long_center = self.long_start_px.center + fixed_size.width_for_span(max(long)-min(long)) * .5
        return (short_center, long_center) if long_index else (long_center, short_center)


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


def cover_registered_optical_compartments(placement, outputs, intervals, projection, native_aperture_intervals):
    """Cover all measured source photos and preserve independent direct requirements."""
    from .output_model import BoundaryProtectionFact, fixed_output_rectangle, sampling_authority_bounds
    from .template_output import _canonical_boundaries, _enclosing_support_aperture_risk, _expansion_px, _saturation_facts
    from .template_raster_axis_coverage import fixed_compartment_window_starts

    fit = placement.sequence_fit
    state = fit.calibrated_nominal_grid_fit_state
    if (not outputs or len(outputs) != len(intervals) or len(outputs) != placement.output_slot_count
            or len(outputs) != len(native_aperture_intervals)
            or projection.placement_id != placement.placement_id
            or len(projection.frame_states) != len(outputs) or placement.photo_frame_measurement_scope is not None
            or state is None or state.optical_compartment_limits != tuple(long for long, _ in intervals[::fit.template.direction])):
        return ()
    axis = placement.width_axis
    index = int(axis == BoundaryAxis.Y)
    extent = outputs[0].source_extent
    shape = (extent.width, extent.height) if index == 0 else (extent.height, extent.width)
    authority = Box(0, 0, extent.width, extent.height)
    if (any(left[0].maximum >= right[0].minimum for left, right in zip(intervals, intervals[1:]))
            or any(not -.5 <= long.minimum < long.maximum <= shape[0] - .5
                   or not -.5 <= short.minimum < short.maximum <= shape[1] - .5 for long, short in intervals)
            or any(output.sampling_authority_box != authority or output.source_extent != extent
                   or output.native_compartment_protection is not None or output.raster_axis_long_start_px is not None
                   or output.compartment_window is not None or output.envelope.projection_id != projection.projection_id
                   for output in outputs)):
        return ()
    direction = fit.template.direction
    ordered = outputs[::direction]
    mandatory_polygons = []
    for original, (long, short) in zip(ordered, intervals, strict=True):
        start = 2 * (original.lane_ordinal - 1)
        independent = (*native_aperture_intervals[original.lane_ordinal - 1],
                       *(binding.full_position_interval_px for binding in fit.role_bindings[start:start + 2]
                         if binding is not None))
        canonical = original.envelope.canonical_source_footprint
        if (any(not long.contains(point[index], epsilon=1e-8) for point in canonical)
                or any(not (long.contains(item.minimum) and long.contains(item.maximum)) for item in independent)):
            return ()
        enclosed = bound_native_compartment_output(original.mandatory_source_footprint, canonical,
            lane_id=original.lane_id, lane_ordinal=original.lane_ordinal, width_axis=axis, source_extent=extent,
            independent_aperture_positions=independent, native_interval=long)
        base = original.mandatory_source_footprint if enclosed is None else enclosed.bounded_mandatory
        rectangle = tuple((normal, coordinate) if index else (coordinate, normal)
                          for coordinate in (long.minimum, long.maximum) for normal in (short.minimum, short.maximum))
        mandatory_polygons.append(convex_hull((*base, *rectangle)))
    protected = tuple(FiniteInterval(min(point[index] for point in polygon), max(point[index] for point in polygon))
                      for polygon in mandatory_polygons)
    starts = fixed_compartment_window_starts(tuple(long for long, _ in intervals), protected,
                                             outputs[0].fixed_size, shape[0])
    if starts is None:
        return ()
    windows = []
    for frame, original, mandatory, start in zip(placement.frames[::direction], ordered, mandatory_polygons, starts,
                                                  strict=True):
        fixed = NativeCompartmentFixedWindow(start)
        requested = fixed_output_rectangle(original.fixed_size, axis, mandatory, extent,
                    preferred_center=fixed.preferred_center(axis, original.fixed_size, mandatory))
        saturation = _saturation_facts(requested, mandatory, authority, extent)
        required = (clip_convex_polygon_to_bounds(requested, sampling_authority_bounds(authority, extent))
                    if saturation and all(fact.source_boundary for fact in saturation) else requested)
        boundaries = _canonical_boundaries(frame)
        protections = tuple(BoundaryProtectionFact(fact.role, fact.measurement_expansion_px,
            fact.local_boundary_residual_px, _expansion_px(boundaries[fact.role], mandatory))
            for fact in original.boundary_protections)
        windows.append(replace(original, mandatory_source_footprint=mandatory, requested_source_footprint=requested,
            required_source_footprint=required, boundary_protections=protections, saturation_facts=saturation,
            enclosing_support_aperture_risk=_enclosing_support_aperture_risk(placement, frame, projection, requested=requested),
            compartment_window=fixed))
    return tuple(windows[::direction])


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


def _measured_row(placement, frame, original, mandatory, *, measured_size=None):
    from .output_model import BoundaryProtectionFact
    from .template_output import _canonical_boundaries, _expansion_px, _fixed_source_window

    requested, required, saturation = _fixed_source_window(placement, frame, mandatory, original.source_extent,
                                                          original.sampling_authority_box)
    boundaries = _canonical_boundaries(frame)
    protections = tuple(BoundaryProtectionFact(fact.role, fact.measurement_expansion_px,
        fact.local_boundary_residual_px, _expansion_px(boundaries[fact.role], mandatory))
        for fact in original.boundary_protections)
    return replace(original, native_compartment_protection=None, fixed_size=measured_size or original.fixed_size,
        mandatory_source_footprint=mandatory, requested_source_footprint=requested,
        required_source_footprint=required, saturation_facts=saturation, boundary_protections=protections)


def _cover_measured_intervals(placement, outputs, intervals):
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
        bound = original.native_compartment_protection
        parent = original.mandatory_source_footprint
        if bound is not None:
            if (bound.native_interval != long or original.lane_ordinal not in (1, len(outputs))
                    or not bound.independent_aperture_positions):
                return ()
            # Only propagated length is bounded. Keep the complete original
            # short-axis extent, even at a tilted corner beyond the end wall.
            corners = []
            for point in bound.original_mandatory:
                value = min(long.maximum, max(long.minimum, point[axis_index]))
                corners.append((point[0], value) if axis_index else (value, point[1]))
            parent = (*parent, *corners)
        mandatory = convex_hull((*parent, *rectangle))
        rebuilt.append(_measured_row(placement, frame, original, mandatory))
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
    scene_span: FiniteInterval

    def __post_init__(self):
        if (not self.source_id or not self.lane_id or not self.query_id or self.direction not in (-1,1)
                or not isinstance(self.width_axis,BoundaryAxis)
                or len(self.source_shape)!=2 or any(type(value) is not int or value<=0 for value in self.source_shape)
                or len(self.long_intervals)<2
                or not self.long_intervals[0].contains(self.scene_span.minimum)
                or not self.long_intervals[-1].contains(self.scene_span.maximum)
                or any(not -.5<=item.minimum<item.maximum<=self.source_shape[0]-.5 for item in self.long_intervals)
                or any(left.maximum>=right.minimum for left,right in zip(self.long_intervals,self.long_intervals[1:]))):
            raise ValueError("optical protection requires ordered, disjoint source photo intervals")

    def for_placement(self, placement):
        """Only a registered photo face may replace the exterior beyond the stock wall."""
        from .native_terminal_stock_protection import terminal_stock_protections

        intervals = list(self.long_intervals)
        for item in terminal_stock_protections(placement):
            limit = item.interface_stock_limit_px
            if (limit is None or item.query_id != self.query_id or item.source_id != self.source_id
                    or item.lane_id != self.lane_id or item.width_axis != self.width_axis
                    or not item.applies_to_placement(placement)):
                continue
            if item.increasing and intervals[-1].contains(limit):
                intervals[-1] = FiniteInterval(intervals[-1].minimum, max(self.scene_span.maximum, limit))
            elif not item.increasing and intervals[0].contains(limit):
                intervals[0] = FiniteInterval(min(self.scene_span.minimum, limit), intervals[0].maximum)
        return replace(self, long_intervals=tuple(intervals)) if tuple(intervals) != self.long_intervals else self


def cover_optical_ordinal_output(placement, outputs, protection):
    """Protect the complete sampled short axis, fitting between the neighboring apertures."""
    if not isinstance(protection, OpticalOrdinalOutputProtection) or not outputs:
        return ()
    extent = outputs[0].source_extent
    axis = placement.width_axis
    shape = (extent.width, extent.height) if axis == BoundaryAxis.X else (extent.height, extent.width)
    height = placement.source_scan_geometry.height_state.extent_projection_px()
    if (protection.lane_id != placement.lane_id or protection.width_axis != axis
            or protection.source_shape != shape
            or protection.direction != placement.sequence_fit.template.direction
            or len(outputs) != len(protection.long_intervals) or len(outputs)!=placement.output_slot_count
            or placement.photo_frame_measurement_scope is not None
            or height.minimum * OUTPUT_PROTECTION_SPEC.maximum_protected_span_ratio < shape[1]
            or any(output.sampling_authority_box != Box(0, 0, extent.width, extent.height) for output in outputs)):
        return ()
    short = FiniteInterval(-.5, shape[1]-.5)
    protection = protection.for_placement(placement)
    covered = _cover_measured_intervals(placement, outputs, tuple((long, short) for long in protection.long_intervals))
    if not covered or not _optical_windows_clear(covered, protection):
        return ()
    # Recheck the actual delivered windows, including the final compartment centres.
    from .direct_composition import compose_source
    return covered if _optical_windows_clear(compose_source(covered).windows, protection) else ()


def _optical_windows_clear(outputs, protection):
    axis_index = int(protection.width_axis == BoundaryAxis.Y)
    ordered = outputs[::protection.direction]
    for left, right, a, b in zip(ordered[:-1], ordered[1:],
            protection.long_intervals[:-1], protection.long_intervals[1:], strict=True):
        if (max(point[axis_index] for point in left.required_source_footprint) >= b.minimum-.5
                or min(point[axis_index] for point in right.required_source_footprint) <= a.maximum+.5):
            return False
    return True
