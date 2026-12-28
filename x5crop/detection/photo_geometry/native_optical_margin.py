"""Bound whole-axis replacement coverage with the two physical film rails.

The signed cuts belong to already registered optical walls. They constrain the
direction of a correction. Only a continuous prefix from the original source
edge, ending before every measured contact, can supply the actual pixels.
"""

from dataclasses import dataclass
import math

import numpy as np

from ...domain import FiniteInterval, ObservationId
from .model import BoundaryAxis, NATIVE_CODE, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC, SPATIAL_SUPPORT_REGION_COUNT
from .native_contact_separator_model import NativeOpticalRailSide
from .native_optical_exterior import (
    OpticalExteriorPlan, _signed_cuts, _terminal_range, connected_rail_ranges,
    read_optical_prefixes, replay_optical_signed_cuts,
)
from .native_photo_material_membership import _pack, _unpack


@dataclass(frozen=True, slots=True)
class OpticalMarginPlan:
    rail: OpticalExteriorPlan
    anchors: tuple[tuple[FiniteInterval, tuple[NativeOpticalRailSide, NativeOpticalRailSide]], ...]
    windows: tuple[tuple[int, int], ...]
    member_count: int
    terminal_limits: tuple[tuple[NativeOpticalRailSide, NativeOpticalRailSide], ...]
    trace_count: int

    def __post_init__(self):
        rail = self.rail
        short, long, gap = rail.kernels
        if (not 0 < gap < short < long or sum(rail.row_counts) >= self.height
                or not 0 <= round(rail.stock_traces.center) < rail.cell_count * rail.cell_stride
                or len(self.terminal_limits) not in (0, 2) or len(self.windows) < 2
                or type(self.trace_count) is not int or self.trace_count < 0
                or type(self.member_count) is not int or self.member_count < len(self.windows)
                or (self.reused and self.anchors)
                or (not self.reused and (not self.anchors or len(self.anchors) != len(self.windows)-2))
                or rail.required_photo_traces.width <= 0
                or any(not 0 <= a < b <= self.length for a, b in self.windows)
                or any(side.prefix_depth <= gap for sides in self.contacts for side in sides)):
            raise ValueError("invalid optical exterior contacts or source windows")

    @property
    def reused(self):
        return bool(self.terminal_limits)

    @property
    def contacts(self):
        return (self.rail.rails, *(sides for _, sides in self.anchors), *self.terminal_limits)

    @property
    def lane_id(self):
        return self.rail.lane_id

    @property
    def width_axis(self):
        return self.rail.width_axis

    @property
    def length(self):
        return self.rail.source_trace_length

    @property
    def height(self):
        return self.rail.source_normal_length

    @property
    def visits(self):
        # One full-trace pass on each side, including bends, plus two end swaths.
        return (self.rail.rail_value_visit_bound + 32*self.height*self.rail.kernels[2]
                + 16*self.length*sum(s.prefix_depth for s in self.rail.rails)
                + 384*self.length + 8192*len(self.windows) + 2048*self.member_count + 64*self.trace_count)

    @property
    def temporary_bytes(self):
        return (self.rail.temporary_byte_bound + 64*self.rail.cell_count*sum(self.rail.row_counts)
                + 384*self.length + 16384*len(self.windows) + 4096*self.member_count)


@dataclass(frozen=True, slots=True)
class OpticalMarginRead:
    ends: tuple[tuple[tuple[int, int, int], tuple[int, int, int]], ...]
    signed_masks: tuple[str, str]
    prefixes: tuple[str, str]


def _phase_rails(phase, rows, length, height):
    from .native_divider_ordinal import DividerOrdinalMeasurement

    field = phase.compartments
    if (not isinstance(field, DividerOrdinalMeasurement) or field.registered_scan is None
            or field.source_shape != (length, height) or len(field.dividers) != len(rows)-1
            or len(field.dividers) < 2 or phase.proof.guarded_enclosing is not None
            or phase.output_footprints != tuple(rows)):
        return None
    kernels = field.dividers[0].plan.exterior_kernels
    if any(not d.used_optical_rails or len(d.optical_sides) != 2
           or d.plan.exterior_kernels != kernels for d in field.dividers):
        return None
    contacts = tuple((FiniteInterval(*d.plan.core_interval), d.optical_sides) for d in field.dividers)
    if any(a.maximum >= b.minimum for (a, _), (b, _) in zip(contacts, contacts[1:])):
        return None
    span, sides = contacts[0]
    rails = OpticalExteriorPlan(field.source_id, field.lane_id, field.width_axis, ObservationId(field.query_id),
        height, length, span, FiniteInterval(span.center, contacts[-1][0].center), (), kernels, sides, 0)
    return rails, contacts[1:], ()


def _primary_rails(native, rows):
    if native is None:
        return None
    field, proof = native
    if (field is None or proof is None or proof.optical_ordinal_protection is None
            or proof.optical_ordinal_protection != field.output_protection
            or proof.outputs != tuple(rows) or len(proof.optical_original_outputs) != len(rows)
            or field.partition.unassigned or len(field.partition.compartments) != len(rows)):
        return None
    # The parent has already proved both turns, including any local attachment
    # outside the regular grid. They may now restrict, never extend, the read.
    return field.original_rail_plan, (), tuple(t.optic_rails for t in field.strip_terminals)


def optical_margin_plan(phase, native, rows, length, height, windows, member_count):
    from .native_composition_extent import _sources

    if height <= rows[0].fixed_size.output_height_px:
        return None
    pair = (_phase_rails(phase, rows, length, height) if phase is not None else _primary_rails(native, rows))
    if pair is None:
        return None
    rail, anchors, terminals = pair
    if (rail.source_trace_length != length or rail.source_normal_length != height
            or rail.width_axis != rows[0].width_axis or rail.lane_id != rows[0].lane_id
            or sum(rail.row_counts) >= height
            or any(side.prefix_depth <= rail.kernels[2] for pair in (
                rail.rails, *(sides for _, sides in anchors), *terminals) for side in pair)):
        return None
    placements = phase.placements if phase is not None else (native[1].placement,)
    traces = sum(len(s.trace_position_intervals_px) for p in placements for s in _sources(p))
    return OpticalMarginPlan(rail, anchors, windows, member_count, terminals, traces)


def _optical_bounds(plan, ends):
    """Both full-depth source ends must be brighter than the measured outer stock."""
    if len(ends) != 2:
        return None
    gap = plan.rail.kernels[2]
    result = []
    for side in (0, 1):
        contacts = [rails[side] for rails in plan.contacts]
        floor = tuple(max(v) for v in zip(*(r.outward_rgb_minimum for r in contacts), strict=True))
        if any(max(a) < 65535-NATIVE_CODE or any(not low <= lo <= hi <= 65535
               for low, lo, hi in zip(floor, a, b, strict=True)) for a, b in ends):
            return None
        # The ends can raise the ceiling only. They cannot relax the observed floor.
        ceiling = tuple(min(65535, max(v)+NATIVE_CODE) for v in zip(
            plan.rail.rails[side].outward_rgb_maximum, *(b for _, b in ends), strict=True))
        depth = min(r.prefix_depth for r in contacts)
        if depth <= gap:
            return None
        result.append((floor, ceiling, depth))
    return result


def _connected(plan, masks):
    rail = plan.rail
    connected = connected_rail_ranges(rail, masks, additional_anchors=plan.anchors)
    if connected is None:
        return None
    # A pair seen only between the central walls cannot locate either end.
    reach = math.ceil(plan.height*math.tan(math.radians(SPEC.maximum_measurable_line_angle_degrees)))
    for cuts, n in zip(connected[1], rail.row_counts, strict=True):
        cells = np.flatnonzero(cuts < n)
        if (cells[0]*rail.cell_stride > reach + rail.kernels[2]
                or plan.length-(cells[-1]+1)*rail.cell_stride > reach + rail.kernels[2]):
            return None
    return connected[1]


def read_optical_margin(source, plan, original_medians=None):
    rail = plan.rail
    gap = rail.kernels[2]
    ends = (_terminal_range(source, 0, gap), _terminal_range(source, plan.length-gap, plan.length))
    limits = _optical_bounds(plan, ends)
    if limits is None:
        return None
    # During detection use the already paid-for native medians. The independent
    # source audit deliberately reconstructs both sets of rays from the TIFF.
    masks = tuple(_signed_cuts(source[::-1] if side else source, rail, n) if original_medians is None
                  else replay_optical_signed_cuts(original_medians[side], rail, n)
                  for side, n in enumerate(rail.row_counts))
    if _connected(plan, masks) is None:
        return None
    prefixes = tuple(read_optical_prefixes(source, low, high, n, ((0, plan.length),), bool(side)).tobytes().hex()
                     for side, (low, high, n) in enumerate(limits))
    return OpticalMarginRead(ends, tuple(_pack(m) for m in masks), prefixes)


def _protected_ranges(phase, native, rows, normal, gap):
    """Keep all pre-substitution polygons and actual raw intervals, including weak roles."""
    from .native_composition_extent import _sources

    if phase is None:
        _, proof = native
        members = ((proof.placement, proof.optical_original_outputs),)
    else:
        active = tuple(m for m in phase.proof.members if m.physical_refutation is None)
        if (tuple((m.scope_id, m.record_ordinal) for m in active) != phase.proof.common_member_keys
                or any(m.raster_protection is None for m in active)):
            return
        members = tuple((m.placement, m.raster_protection.original_outputs) for m in active)
    if not members or any(len(originals) != len(rows) for _, originals in members):
        return
    low, high = math.inf, -math.inf
    for placement, _ in members:
        for source in _sources(placement):
            for span in source.trace_position_intervals_px:
                low, high = min(low, span.minimum-gap), max(high, span.maximum+gap)
    for i in range(len(rows)):
        a, b = low, high
        for _, originals in members:
            row = originals[i]
            for polygon in (row.mandatory_source_footprint, row.envelope.canonical_source_footprint,
                            row.envelope.feasible_source_footprint):
                a = min(a, min(p[normal] for p in polygon))
                b = max(b, max(p[normal] for p in polygon))
        yield a, b


def _trims(available, differences, excess, gap):
    """Spend a consistent imbalance first. Never shift beyond the nearest paired centre."""
    left, right = available
    tilt = 2*gap
    a = min(left, excess, max(0, int(differences.min())-tilt))
    b = min(right, excess, max(0, -int(differences.max())-tilt))
    both = min(left-a, right-b, (excess-a-b)//2)
    return a+both, b+both


def optical_margin_limits(plan, observation, phase, native, rows):
    if observation is None:
        return
    rail = plan.rail
    gap = rail.kernels[2]
    limits = _optical_bounds(plan, observation.ends)
    masks = tuple(_unpack(data, (n, rail.cell_count))
                  for data, n in zip(observation.signed_masks, rail.row_counts, strict=True))
    pair = _connected(plan, masks)
    if pair is None or limits is None:
        raise ValueError("optical margin lost a stock contact or an open scanner end")
    traces = []
    for data, (_, _, depth) in zip(observation.prefixes, limits, strict=True):
        if len(data) != plan.length*8 or data.strip("0123456789abcdef"):
            raise ValueError("optical margin lost original column prefixes")
        values = np.frombuffer(bytes.fromhex(data), dtype="<u4")
        if values.max() > depth:
            raise ValueError("optical margin passed its registered contact")
        traces.append(values)
    upper, lower = pair
    # A disconnected earlier transition has no authority to locate the film,
    # but it still stops the removable exterior.
    first = tuple(np.where(m.any(axis=0), m.argmax(axis=0), n)
                  for m, n in zip(masks, rail.row_counts, strict=True))
    normal = int(plan.width_axis == BoundaryAxis.X)
    protected = _protected_ranges(phase, native, rows, normal, gap)
    for i, (lo, hi) in enumerate(protected):
        start, end = plan.windows[i]
        cells = slice(start//rail.cell_stride, math.ceil(end/rail.cell_stride))
        a, b = upper[cells], lower[cells]
        valid = (a < rail.row_counts[0]) & (b < rail.row_counts[1])
        if np.count_nonzero(valid) < SPATIAL_SUPPORT_REGION_COUNT:
            continue
        shift = a[valid].astype(np.int64)-b[valid]
        spans = (lo+.5, plan.height-.5-hi)
        available = tuple(max(0, min(math.floor(space), int(values[start:end].min())-gap,
                                     int(cuts[cells].min())-gap))
                          for space, values, cuts in zip(spans, traces, first, strict=True))
        target = rows[i].fixed_size.raster_target(plan.length)[1]
        low, high = _trims(available, shift, plan.height-math.ceil(target), gap)
        if low or high:
            yield i, low-.5, plan.height-.5-high
