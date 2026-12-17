"""Test the portion beyond every measured photo for continuous, clipped scan color."""

from dataclasses import dataclass
import math

import numpy as np

from ...domain import Box, ObservationId
from .model import BoundaryRole, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC
from .native_clipped_optical_ordinals import _read_rgb
from .native_compartment_work import NativeCompartmentStage as Stage


@dataclass(frozen=True, slots=True)
class UniformScanEnd:
    edge_id: ObservationId
    high: bool
    box: Box
    radius: int
    rgb: tuple[int, int, int]

    def __post_init__(self):
        if (not isinstance(self.edge_id, ObservationId) or self.radius < 1 or len(self.rgb) != 3
                or min(self.rgb) != 0 or max(self.rgb) > 65535
                or min(self.box.width, self.box.height) <= 2*self.radius):
            raise ValueError("uniform scan end requires a clipped original color and full terminal strip")

    def contains(self, observation, clearance):
        """Both ends of every original trace kernel must be outside all photos."""
        traces = observation.trace_coordinates_px
        positions = observation.trace_position_intervals_px
        if (observation.role not in (BoundaryRole.TOP, BoundaryRole.BOTTOM) or len(traces) < 2
                or len(traces) != len(positions) or any(a >= b for a, b in zip(traces, traces[1:]))
                or traces[-1]-traces[0] <= 2*self.radius
                or traces[0]-self.radius < self.box.top or traces[-1]+self.radius >= self.box.bottom):
            return False
        # The entire direct response is at the side of the verified blank
        # interior. Nothing touching the interior is reclassified.
        if observation.role == BoundaryRole.TOP:
            return all(p.maximum + clearance < self.box.left-.5 for p in positions)
        return all(p.minimum - clearance > self.box.right-.5 for p in positions)


def measure_uniform_end(source, shape, query, texture, width, scanner, work, scratch, saved):
    """The user count is already occupied by three separately verified complete chains."""
    chains = texture.regional.chains
    count = len(texture.chain)
    traces = query.trace_positions_px
    scale = query.boundary_axis_scale_px_per_mm.maximum
    broad = SPEC.broad_material_window_px(scale)
    guard = SPEC.local_window_px(scale)//2
    gap = SPEC.transition_gap_px(scale)
    angle = math.radians(SPEC.maximum_measurable_line_angle_degrees)
    reach = width.maximum/math.cos(angle) + 2*(shape[1]*math.tan(angle)+guard) + 1e-7
    if not chains:
        return ()
    size = len(texture.confirmed) + len(texture.regional.leading) + count*len(chains)
    if not work.reserve(Stage.STOCK_OPTICAL_TERMINALS, 4096+64*(size+len(traces)),
                        scratch+4096+128*size):
        return ()
    rows = (*texture.confirmed, *texture.regional.leading, *(r for c in chains for r in c))
    # Use the outermost of *all* readings, not the shortest admissible extent.
    low = math.floor(min(r.cell.top for r in rows if r.ordinal == 1)-reach)
    high = math.ceil(max(r.cell.bottom for r in rows if r.ordinal == count)+reach)
    result = []
    for index, end in enumerate(texture.ends):
        depth = max(past for _, past in end.signed_depths)+gap
        start, stop = (high, shape[0]-depth) if index else (depth, low)
        if stop-start <= max(width.maximum, 2*broad):
            continue
        box = Box(traces[0], start, traces[-1]+1, stop)
        n = len(end.signed_depths)
        profile_length = len(end.original_profiles)//(12*n)
        if profile_length-depth < broad or profile_length-depth > box.height or box.width <= 2*broad:
            continue
        # The saved full-width sample and original end profiles must agree
        # over their entire overlap, including intermediate trace positions.
        keep = 4096
        if not work.reserve(Stage.STOCK_OPTICAL_TERMINALS, 8192+128*profile_length*n+16*box.height*box.width,
                scratch+keep+128*(size+profile_length*n)+16*box.width*box.height, retain=keep):
            return ()
        profiles = _read_rgb(end.original_profiles, (n, profile_length))
        sample = profiles[0, -1]
        if (sample.min() or not np.all(sample < scanner) or not np.all(profiles[:, depth:] == sample)):
            continue
        item = UniformScanEnd(end.exterior_edge, bool(index), box, broad, tuple(map(int, sample)))
        if source is None:
            if item not in saved:
                continue
        elif not np.all(source[start:stop, box.left:box.right] == sample):
            continue
        result.append(item)
    return tuple(result)
