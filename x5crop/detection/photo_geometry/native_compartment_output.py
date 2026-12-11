"""Bound a native photo's protection with a full-source material compartment."""

from dataclasses import dataclass

from ...domain import FiniteInterval, WorkspaceExtent
from .model import BoundaryAxis
from ...geometry.convex import clip_convex_polygon_to_bounds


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
