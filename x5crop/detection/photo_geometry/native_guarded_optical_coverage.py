"""Measure the full visible protection of guarded source compartments."""

from dataclasses import dataclass

from ...domain import FiniteInterval
from .native_optical_compartments import optical_compartment_intervals, reserve_optical_compartment_prefixes
from .native_optical_exterior import _original_prefix_lengths, replay_optical_prefix_lengths
from .native_scoped_optical_coverage import _normal_interval


@dataclass(frozen=True, slots=True)
class GuardedOpticalCoverage:
    intervals: tuple[tuple[FiniteInterval, FiniteInterval], ...]
    prefix_masks: tuple[tuple[str, ...], tuple[str, ...]]


def measure_guarded_optical_coverage(source, rails, depths, partition, terminals, scenes, rim, work, *, replay=None):
    if (terminals is None or terminals.source_limits is None or scenes is None
            or rim is None or rim.measured_height_px is None
            or {side.ordinal for side in scenes.supported_sides} != {part.ordinal for part in partition.compartments}):
        return None
    plan, spans = optical_compartment_intervals(rails.plan, partition, terminals.source_limits)
    if not reserve_optical_compartment_prefixes(plan, work):
        return None
    if replay is None:
        if source is None:
            raise ValueError('guarded photo coverage lost its original scanner pixels')
        image = source.transpose(1, 0, 2)
        rows = ([], [])
        prefixes = tuple(_original_prefix_lengths(image, rail, plan.exterior_rgb_maximum,
            plan.protected_trace_windows, bool(side), observed_masks=rows[side]) for side, rail in enumerate(plan.rails))
        masks = tuple(tuple(group) for group in rows)
    else:
        masks = replay.prefix_masks
        prefixes = tuple(replay_optical_prefix_lengths(group, rail, plan)
                         for group, rail in zip(masks, plan.rails, strict=True))
    normal = tuple(_normal_interval(plan, depths, prefixes, window) for window in plan.protected_trace_windows)
    return GuardedOpticalCoverage(tuple(zip(spans, normal, strict=True)), masks)
