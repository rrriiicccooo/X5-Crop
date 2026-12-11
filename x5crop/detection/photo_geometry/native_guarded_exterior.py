"""Keep observed TIFF exterior separate from photograph boundaries."""

from dataclasses import dataclass

import numpy as np

from ...domain import ObservationId
from .model import NATIVE_CODE, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC
from .native_aperture_terminals import TerminalReadPlan
from .native_compartment_work import NativeCompartmentStage
from .observation_types import BoundaryEdgeMeasurementBasis


@dataclass(frozen=True, slots=True)
class GuardedSourceExterior:
    source_id: str
    query_id: str
    side_increasing: bool
    rgb_minimum: tuple[int, int, int]
    rgb_maximum: tuple[int, int, int]

    def __post_init__(self):
        if (not self.source_id or not self.query_id or type(self.side_increasing) is not bool
                or len(self.rgb_minimum) != 3 or len(self.rgb_maximum) != 3
                or any(type(low) is not int or type(high) is not int or not 0 <= low <= high <= 65535
                       for low, high in zip(self.rgb_minimum, self.rgb_maximum, strict=True))
                or sum(high - low <= NATIVE_CODE
                       for low, high in zip(self.rgb_minimum, self.rgb_maximum, strict=True)) < 2):
            raise ValueError("guarded exterior lost its measured source palette")


@dataclass(frozen=True, slots=True)
class GuardedExteriorRead:
    rgb_hex: str
    associated_edges: tuple[ObservationId, ...]
    positions: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class GuardedMeasuredTerminalFront:
    plan: TerminalReadPlan
    exterior: GuardedSourceExterior
    contacts: tuple[tuple[int, int], ...]
    exterior_mask_hex: str
    relative_read: GuardedExteriorRead | None = None

    def __post_init__(self):
        first, past = self.plan.normal_interval
        traces = tuple(trace for trace, _ in self.contacts)
        if (self.plan.increasing_side != self.exterior.side_increasing or not traces
                or traces != tuple(sorted(set(traces)))
                or any(not first < position < past-1 for _, position in self.contacts)):
            raise ValueError("guarded exterior lost its measured raster contacts")


def guarded_exterior_edge_plans(front, query, edges, raw):
    """Only compare complete originally signed families near their own exterior."""
    bases = (BoundaryEdgeMeasurementBasis.DIRECT_TRACE, BoundaryEdgeMeasurementBasis.DIRECT_WITH_AGGREGATE)
    sign = 1 if front.plan.increasing_side else -1
    scale = query.boundary_axis_scale_px_per_mm.maximum
    reach = 2 * SPEC.broad_material_window_px(scale) + SPEC.transition_gap_px(scale)
    plans = []
    for edge in edges:
        if (edge.polarity != sign or edge.measurement_basis not in bases
                or len(edge.transition_ids) != len(front.contacts)):
            continue
        points = tuple(raw.get(identity) for identity in edge.transition_ids)
        if any(point is None or point.polarity != sign for point in points) or len({p.query_id for p in points}) != 1:
            continue
        positions = {point.trace_coordinate_px: point.physical_position_interval_px for point in points}
        for trace, position in front.contacts:
            interval = positions.get(trace)
            if interval is None or not interval.minimum - reach <= position <= interval.maximum + reach:
                break
        else:
            plans.append((edge.observation_id, tuple(positions[trace] for trace, _ in front.contacts)))
    return tuple(plans)


def reserve_guarded_exterior_read(work, front, plans, transverse):
    first, past = front.plan.normal_interval
    locations = (past - first) * len(front.contacts)
    retained = 4096 + 24 * locations + 64 * len(front.contacts) + 128 * len(plans)
    return work.reserve(NativeCompartmentStage.SOURCE_EXTERIOR,
        96 * locations + 64 * len(plans) * len(front.contacts),
        retained + 128 * locations + (past - first) * transverse, retain=retained)


def _exterior_trace_position(profile, contact, plan, *, windows, gap):
    """Find the original contact leading straight into the observed plate."""
    low, high = plan.normal_interval
    if plan.increasing_side:
        start = contact - low
    else:
        profile = profile[::-1]
        start = high - 1 - contact
    exterior = profile[start:]
    lower, upper = exterior.min(axis=0), exterior.max(axis=0)
    stable = np.all((profile[:start] >= lower - NATIVE_CODE) & (profile[:start] <= upper + NATIVE_CODE), axis=1)
    discontinuities = np.flatnonzero(~stable)
    if not discontinuities.size:
        return None
    interface = int(discontinuities[-1])
    largest = windows[-1]
    if start - interface > 2 * largest + gap + 1 or not largest + gap <= interface < len(profile) - largest - gap:
        return None
    for size in windows:
        inward = profile[interface-gap-size+1:interface-gap+1].mean(axis=0)
        outward = profile[interface+gap+1:interface+gap+size+1].mean(axis=0)
        if not np.all(outward - inward - (upper - lower) > NATIVE_CODE):
            return None
    return low + interface + 1 if plan.increasing_side else high - interface - 2


def guarded_exterior_read(front, query, plans, rgb_hex, mask):
    """Replay the signed optical contact from stored uint16 source pixels."""
    first, past = front.plan.normal_interval
    traces = tuple(trace for trace, _ in front.contacts)
    original = np.frombuffer(bytes.fromhex(rgb_hex), dtype="<u2").reshape(past - first, len(traces), 3)
    lower, upper = front.exterior.rgb_minimum, front.exterior.rgb_maximum
    color = np.all((original >= lower) & (original <= upper), axis=2)
    if not front.plan.increasing_side:
        color = color[::-1]
    if not np.array_equal(color, mask[:, traces]):
        raise ValueError("guarded exterior RGB did not belong to the recorded source rays")
    scale = query.boundary_axis_scale_px_per_mm.maximum
    gap = SPEC.transition_gap_px(scale)
    windows = SPEC.local_window_px(scale), SPEC.broad_material_window_px(scale)
    positions = tuple(_exterior_trace_position(profile, contact, front.plan, windows=windows, gap=gap)
        for profile, (_, contact) in zip(original.astype(np.int32).transpose(1, 0, 2), front.contacts, strict=True))
    if any(position is None for position in positions):
        return GuardedExteriorRead(rgb_hex, (), ())
    shift = -.5 if front.plan.increasing_side else .5
    associated = tuple(identity for identity, intervals in plans if all(
        interval.contains(position + shift) for position, interval in zip(positions, intervals, strict=True)))
    return GuardedExteriorRead(rgb_hex, associated, positions)


def observe_guarded_exterior_read(pixels, front, query, edges, raw, mask, work):
    plans = guarded_exterior_edge_plans(front, query, edges, raw)
    if not plans or not reserve_guarded_exterior_read(work, front, plans, pixels.shape[1]):
        return None
    first, past = front.plan.normal_interval
    traces = tuple(trace for trace, _ in front.contacts)
    rgb = pixels[first:past, traces].astype("<u2", copy=False).tobytes().hex()
    return guarded_exterior_read(front, query, plans, rgb, mask)
