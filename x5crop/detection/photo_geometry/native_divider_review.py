"""Compare existing Review windows with the cells of a connected film partition."""

from dataclasses import dataclass

from ...domain import Box
from .model import BoundaryAxis, SPATIAL_SUPPORT_REGION_COUNT
from .native_compartment_work import NativeCompartmentStage


@dataclass(frozen=True, slots=True)
class DividerSceneBounds:
    # In strip coordinates, top and bottom run along the film.
    extent: Box
    first_complete_end: int
    last_complete_start: int

    def __post_init__(self):
        if (not self.extent.valid()
                or not self.extent.top < self.first_complete_end <= self.extent.bottom
                or not self.extent.top <= self.last_complete_start < self.extent.bottom):
            raise ValueError("invalid extent of a connected photo scene")


def divider_scene_bounds(partition, witnesses, work):
    """Keep the extremes of every assigned cell and require all transverse regions."""
    n = len(partition.compartments)
    retained = 4096 + 1024 * n
    if (n < 2 or partition.unassigned or not work.reserve(NativeCompartmentStage.DIVIDER_SCENE_BOUNDS,
            8192 + 64 * len(witnesses) + 4096 * n, retained + 8192, retain=retained)):
        return ()
    result = []
    for part in partition.compartments:
        if not part.witness_indices:
            return ()
        first = witnesses[part.witness_indices[0]][0]
        left, top, right, bottom = first.left, first.top, first.right, first.bottom
        ends = [None] * SPATIAL_SUPPORT_REGION_COUNT
        starts = [None] * SPATIAL_SUPPORT_REGION_COUNT
        for index in part.witness_indices:
            box, region = witnesses[index]
            if not 0 <= region < len(ends) or not box.valid():
                return ()
            left, top = min(left, box.left), min(top, box.top)
            right, bottom = max(right, box.right), max(bottom, box.bottom)
            if ends[region] is None or box.bottom < ends[region]:
                ends[region] = box.bottom
            if starts[region] is None or box.top > starts[region]:
                starts[region] = box.top
        if None in ends:
            return ()
        result.append(DividerSceneBounds(Box(left, top, right, bottom), max(ends), min(starts)))
    return tuple(result)


def _visible_rectangle(output, axis):
    points = output.required_source_footprint
    if len(points) != 4:
        return None
    x, y = zip(*points, strict=True)
    left, right, top, bottom = min(x), max(x), min(y), max(y)
    if (left >= right or top >= bottom
            or set(points) != {(left, top), (right, top), (right, bottom), (left, bottom)}):
        return None
    return (left, top, right, bottom) if axis == BoundaryAxis.Y else (top, left, bottom, right)


def divider_prefers_runner(divider, primary, runner):
    """Review order only. No new window, exclusion, score or selection authority."""
    optical = divider.connected_optical
    if (optical is None or optical.connected_rails is None or not optical.scene_bounds
            or divider.partition.unassigned or len(primary) != len(runner)
            or len(primary) != len(optical.scene_bounds) or len(primary) != len(divider.partition.compartments)):
        return False
    direction = divider.roles.direction
    axis = divider.width_axis
    long_side, short_side = divider.source_shape
    width, height = (short_side, long_side) if axis == BoundaryAxis.Y else (long_side, short_side)
    missed = False
    for i, (old, new, bounds) in enumerate(zip(primary, runner, optical.scene_bounds[::direction], strict=True), 1):
        if (old.fixed_size != new.fixed_size or old.source_extent != new.source_extent
                or (old.source_extent.width, old.source_extent.height) != (width, height)
                or old.fixed_size != primary[0].fixed_size
                or old.authority_profile_id != new.authority_profile_id
                or old.sampling_authority_box != new.sampling_authority_box
                or any(o.lane_ordinal != i or o.lane_id != divider.lane_id or o.width_axis != axis
                       or o.sequence_direction != direction or o.saturation_facts for o in (old, new))):
            return False
        before, after = _visible_rectangle(old, axis), _visible_rectangle(new, axis)
        if before is None or after is None:
            return False
        box = bounds.extent
        if not (after[0] <= box.left - .5 and after[1] <= box.top - .5
                and after[2] >= box.right - .5 and after[3] >= box.bottom - .5):
            return False
        # At least one whole original cell in every region must lie beyond
        # the same longitudinal side of this particular photograph.
        missed |= before[1] >= bounds.first_complete_end - .5 or before[3] <= bounds.last_complete_start - .5
    return missed
