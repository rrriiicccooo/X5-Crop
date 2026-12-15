"""Confirm the original scanner exterior across a complete terminal partition."""

from dataclasses import dataclass
import math

from ...domain import FiniteInterval
from .model import BoundaryAxis, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC
from .native_compartment_work import NativeCompartmentStage
from .native_optical_exterior import decode_optical_prefixes, read_optical_prefixes
from .native_partition_exterior import PartitionExteriorPlan, PartitionExteriorSide, replay_partition_exterior


@dataclass(frozen=True, slots=True)
class TerminalPartitionCoverage:
    intervals: tuple[tuple[FiniteInterval, FiniteInterval], ...]
    # Per compartment, two exact scanner masks ordered from the TIFF outside inward.
    masks: tuple[tuple[tuple[str, ...], tuple[str, ...]], ...]


def _plans(shape, partition, terminals, anchors, gap, normal_guard):
    parts = partition.compartments
    if (partition.unassigned or len(parts) < 3 or len(anchors) != len(parts) - 1
            or not terminals or len(terminals.attempts) != 2):
        return ()
    fronts = {}
    for item in terminals.attempts:
        front = None if item.full_exterior is None else item.full_exterior.measured_front
        if not item.supported or front is None or item.plan.source_shape != shape:
            return ()
        fronts[item.plan.increasing] = front
    if (len(fronts) != 2 or len({a.exterior_rgb for a in anchors} | {f[0] for f in fronts.values()}) != 1):
        return ()
    first = fronts[False][1] - gap
    last = fronts[True][1] + gap
    if not -.5 <= first < last <= shape[0] - .5:
        return ()
    for before, anchor, after in zip(parts[:-1], anchors, parts[1:], strict=True):
        if not before.source_normal_extent_px.maximum < anchor.trace_px < after.source_normal_extent_px.minimum:
            return ()
    plans = []
    for i, part in enumerate(parts):
        extent = part.source_normal_extent_px
        selected = anchors[max(0, i-1):i+1]
        # Include both bordering stock columns, even outside the protected
        # interval. No measurement or padding is shared across a missing wall.
        start = math.floor(first + .5) if i == 0 else anchors[i-1].trace_px
        stop = math.ceil(last + .5) if i == len(anchors) else anchors[i].trace_px + 1
        sides = tuple(PartitionExteriorSide(max(a.prefix_lengths[j] for a in selected) + 1,
                        tuple((a.trace_px, a.prefix_lengths[j]) for a in selected)) for j in range(2))
        if (sum(s.row_count for s in sides) >= shape[1]
                or not start-.5 <= max(first, extent.minimum) < min(last, extent.maximum) <= stop-.5):
            return ()
        span = FiniteInterval(max(first, extent.minimum), min(last, extent.maximum))
        plans.append(PartitionExteriorPlan(shape[1], (start, stop), span, fronts[False][0], normal_guard, sides))
    return tuple(plans)


def _observe(source, plan, saved):
    first, past = plan.source_trace_interval
    n = past - first
    if saved is not None and len(saved) != 2:
        raise ValueError('terminal exterior requires both original sides')
    masks, vectors = [], []
    for side, spec in enumerate(plan.sides):
        if saved is None:
            if source is None:
                raise ValueError('terminal coverage lost its paid original masks')
            group = []
            lengths = read_optical_prefixes(source[first:past].transpose(1, 0, 2), plan.exterior_rgb, plan.exterior_rgb,
                                            spec.row_count, ((0, n),), bool(side), observed_masks=group)
        else:
            group = saved[side]
            lengths = decode_optical_prefixes(group, n, spec.row_count, ((0, n),))
        masks.append(tuple(group))
        vectors.append(lengths.tobytes().hex())
    # Shared exterior contract rechecks every anchor depth, rejects empty
    # runs, and protects inward from the shortest run on each side.
    observation = replay_partition_exterior(plan, tuple(vectors))
    return tuple(masks), None if observation is None else observation.protected_normal_interval_px


def measure_terminal_coverage(source, shape, query, partition, terminals, anchors, work, *, replay=None):
    count = len(partition.compartments)
    if not work.reserve(NativeCompartmentStage.STOCK_OPTICAL_PLAN, 4096 + count * 512, 8192 + 4096 * count):
        return None
    plans = _plans(shape, partition, terminals, anchors,
                   SPEC.transition_gap_px(query.boundary_axis_scale_px_per_mm.maximum),
                   SPEC.transition_gap_px(query.trace_axis_scale_px_per_mm.maximum))
    if not plans:
        return None
    sites = sum((plan.source_trace_interval[1] - plan.source_trace_interval[0])
                * sum(side.row_count for side in plan.sides) for plan in plans)
    columns = sum(p.source_trace_interval[1] - p.source_trace_interval[0] for p in plans)
    visits = (10 if query.boundary_axis == BoundaryAxis.X else 16) * sites + 64 * columns + 512 * count
    retained = 8192 + 4096 * count + 8 * columns + (sites + 3) // 4
    temporary = retained + 65536 + 4096 * count + 48 * shape[1] * 64 + 128 * shape[0]
    if not work.reserve(NativeCompartmentStage.STOCK_OPTICAL_PREFIX, visits, temporary, retain=retained):
        return None
    if replay is not None and len(replay.masks) != count:
        raise ValueError('terminal coverage lost a complete compartment')
    measured = tuple(_observe(source, plan, None if replay is None else replay.masks[i])
                     for i, plan in enumerate(plans))
    normal = tuple(row[1] for row in measured)
    intervals = () if None in normal else tuple((plan.protected_trace_interval_px, height)
                                                for plan, height in zip(plans, normal, strict=True))
    return TerminalPartitionCoverage(intervals, tuple(row[0] for row in measured))
