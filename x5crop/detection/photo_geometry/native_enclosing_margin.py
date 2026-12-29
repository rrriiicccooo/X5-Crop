"""Check the scanner fringe of a complete family of enclosing supports.

A literal exterior can bound the outward extrapolation, never a raw contact
or a feasible corner. Only the directly authorized pair locates the film.
"""

from dataclasses import dataclass
import math
from statistics import median

import numpy as np

from ...domain import Box, FiniteInterval
from .model import (
    BoundaryAxis, BoundaryRole, NATIVE_CODE, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC,
    SPATIAL_SUPPORT_REGION_COUNT, independent_spatial_support_count, spatial_support_region_index,
)
from .native_registered_margin import _span, _trims
from .output_model import OutputBoundaryUse
from .template_cross_model import CrossEvidence


@dataclass(frozen=True, slots=True)
class EnclosingProbe:
    ordinal: int
    columns: tuple[int, int]
    anchors: tuple[tuple[int, FiniteInterval, FiniteInterval], ...]
    room: tuple[int, int]
    center_shift: int


@dataclass(frozen=True, slots=True)
class EnclosingMarginPlan:
    lane_id: str
    width_axis: BoundaryAxis
    length: int
    height: int
    gap: int
    depths: tuple[int, int]
    traces: int
    members: int
    probes: tuple[EnclosingProbe, ...]

    def __post_init__(self):
        ids = tuple(p.ordinal for p in self.probes)
        if (not self.lane_id or not isinstance(self.width_axis, BoundaryAxis) or not self.probes
                or len(self.depths) != 2 or ids != tuple(sorted(set(ids)))
                or min(ids) < 1 or min(self.gap, self.traces, self.members) < 1
                or min(self.depths) <= self.gap or sum(self.depths)+2*self.gap >= self.height
                or self.length <= 2*self.gap):
            raise ValueError("enclosing supports lost their scanner extent")
        for p in self.probes:
            a, b = p.columns
            ts = tuple(t for t, _, _ in p.anchors)
            if (len(ts) < SPATIAL_SUPPORT_REGION_COUNT or ts != tuple(sorted(set(ts)))
                    or not 0 <= a <= ts[0] < ts[-1] < b <= self.length
                    or len(p.room) != 2 or not 0 <= min(p.room) <= max(p.room) < self.height or not any(p.room)):
                raise ValueError("enclosing support lost a registered contact")

    @property
    def visits(self):
        # Complete perimeter, both first changes, signed inner bands,
        # ordered local traces and the original per-member budgets.
        return (8192 + 32*self.gap*self.height + self.length*(16*sum(self.depths)+64*self.gap+512)
                + sum(16384+256*self.traces+32*self.gap*(p.columns[1]-p.columns[0]) for p in self.probes)
                + 8192*self.members)

    @property
    def temporary_bytes(self):
        return (65536 + 8*self.gap*self.height + self.length*(16*max(self.depths)+512) + 4096*self.members
                + 1024*self.traces*(1+len(self.probes)))

    @property
    def profile_hex_length(self):
        return (3+2*self.length+2*len(self.probes))*8


def _agreement(shifts):
    if min(shifts) > 0:
        return math.floor(min(shifts))
    if max(shifts) < 0:
        return math.ceil(max(shifts))
    return 0


def _evidence(common):
    raw, anchors = [], []
    for placement in common.placements:
        fit = placement.cross_fit
        if (fit.boundary_use != OutputBoundaryUse.ENCLOSING_SUPPORT_PAIR or not fit.direct_pair
                or fit.inferred_bindings or len(fit.direct_bindings) != 2
                or placement.native_support_connections or placement.native_support_protections):
            return None
        if {b.role for b in fit.direct_bindings} != {BoundaryRole.TOP, BoundaryRole.BOTTOM}:
            return None
        pair = {}
        for binding in fit.direct_bindings:
            if (binding.evidence != CrossEvidence.DIRECT or not binding.source_spanning_continuous
                    or not binding.trace_coordinates_px
                    or binding.conditional_family_ids
                    or binding.independent_support_region_count < SPATIAL_SUPPORT_REGION_COUNT):
                return None
            for source in (binding, binding.coarse_native_constraint, binding.native_continuity_constraint):
                if source is not None:
                    raw.extend((binding.role, t, span) for t, span in zip(
                        source.trace_coordinates_px, source.trace_position_intervals_px, strict=True))
            if binding.role_authorized and binding.effective_physical_line_region is not None:
                pair[binding.role] = dict(zip(binding.trace_coordinates_px, binding.trace_position_intervals_px, strict=True))
        if BoundaryRole.TOP in pair and BoundaryRole.BOTTOM in pair:
            top, bottom = pair[BoundaryRole.TOP], pair[BoundaryRole.BOTTOM]
            anchors.append(tuple((t, top[t], bottom[t]) for t in sorted(top.keys() & bottom.keys())))
    # No choosing between incompatible references. All members keep veto power.
    if not anchors or not anchors[0] or any(item != anchors[0] for item in anchors):
        return None
    return raw, anchors[0]


def enclosing_margin_plan(common, composition, rows, scale):
    head = composition.windows[0]
    axis = int(head.width_axis == BoundaryAxis.Y)
    extent = head.source_extent
    authority = Box(0, 0, extent.width, extent.height)
    length, height = (extent.width, extent.height)[::1-2*axis]
    evidence = _evidence(common)
    if evidence is None:
        return None
    raw, anchors = evidence
    gap = SPEC.transition_gap_px(scale)
    reach = gap + math.ceil(height*math.tan(math.radians(SPEC.maximum_measurable_line_angle_degrees)))
    depths = (math.ceil(max(s.maximum for role, _, s in raw if role == BoundaryRole.TOP))+gap,
              math.ceil(height-1-min(s.minimum for role, _, s in raw if role == BoundaryRole.BOTTOM))+gap)
    if (min(depths) <= gap or sum(depths)+2*gap >= height or length <= 2*gap
            or any(not 0 <= t < length for _, t, _ in raw)):
        return None
    probes = []
    for i, (w, row) in enumerate(zip(composition.windows, rows, strict=True), 1):
        if (row.geometry_id != w.geometry_id or w.lane_ordinal != i or w.lane_id != head.lane_id
                or w.width_axis != head.width_axis or w.fixed_size != head.fixed_size or w.source_extent != extent
                or w.sampling_authority_box != authority or w.mandatory_source_footprint != row.mandatory_source_footprint
                or row.source_extent != extent or row.sampling_authority_box != authority
                or row.width_axis != head.width_axis or row.sequence_direction != w.sequence_direction
                or row.enclosing_veto_indices or len(row.members) != len(common.placements)
                or any(m.sampling_authority_box != authority or m.raster_axis_long_start_px is not None
                       or m.envelope.boundary_use != OutputBoundaryUse.ENCLOSING_SUPPORT_PAIR
                       or m.native_compartment_protection or m.compartment_window for m in row.members)):
            return None
        if (w.saturation_facts or w.guard.cross or w.terminal_pair or w.veto_position_basis or w.aperture_height
                or w.raster_source_footprint or w.field_source_footprint or w.prior_strip_normal_px
                or w.measured_transport or w.required_source_footprint != w.requested_source_footprint):
            continue
        normal = _span(w.required_source_footprint, 1-axis)
        surplus = math.floor(normal.width-w.fixed_size.output_height_px)
        if (surplus < 1 or normal != _span(w.mandatory_source_footprint, 1-axis)
                or normal.width > w.fixed_size.maximum_height_px or normal.minimum <= -.5 or normal.maximum >= height-.5):
            continue
        trace = _span(w.required_source_footprint, axis)
        a, b = max(0, math.ceil(trace.minimum-.5)-reach), min(length, math.floor(trace.maximum+.5)+1+reach)
        local = tuple(q for q in anchors if trace.contains(q[0]))
        sites = tuple(t for t, _, _ in local)
        if independent_spatial_support_count((trace.minimum, trace.maximum), sites) < SPATIAL_SUPPORT_REGION_COUNT:
            continue
        spans = [s for _, t, s in raw if a <= t < b]
        low, high = min(s.minimum for s in spans)-gap, max(s.maximum for s in spans)+gap
        shifts = []
        for m in row.members:
            for poly in (m.envelope.canonical_source_footprint, m.envelope.feasible_source_footprint):
                span = _span(poly, 1-axis)
                low, high = min(low, span.minimum), max(high, span.maximum)
            shifts.append(2*(_span(m.envelope.canonical_source_footprint, 1-axis).center-normal.center))
        room = tuple(max(0, min(surplus, math.floor(v))) for v in (low-normal.minimum, normal.maximum-high))
        shift = _agreement(shifts)
        if any(_trims(room, surplus, shift)):
            probes.append(EnclosingProbe(i, (a, b), local, room, shift))
    if probes:
        return EnclosingMarginPlan(head.lane_id, head.width_axis, length, height, gap, depths,
                                   len(raw), sum(len(r.members) for r in rows), tuple(probes))
    return None


def read_enclosing_profiles(source, plan):
    color = source[0, 0]
    g = plan.gap
    if min(color) < 65535-NATIVE_CODE or any(not np.all(patch == color) for patch in
            (source[:, :g], source[:, -g:], source[:g], source[-g:])):
        return ""
    records = [color]
    for view, depth in zip((source, source[::-1]), plan.depths, strict=True):
        band = view[:depth+1]
        different = band[:, :, 0] != color[0]
        for i in (1, 2):
            different |= band[:, :, i] != color[i]
        change = different.argmax(axis=0)
        change[~different.any(axis=0)] = depth+1
        records.append(change)
        records.append([view[depth:depth+g, p.anchors[0][0]:p.anchors[-1][0]+1].max() for p in plan.probes])
    return np.concatenate(records).astype('<u4').tobytes().hex()


def enclosing_trims(original, plan, encoded):
    if not encoded:
        return {}
    if len(encoded) != plan.profile_hex_length or encoded.strip("0123456789abcdef"):
        raise ValueError("invalid scanner margin profiles")
    words = np.frombuffer(bytes.fromhex(encoded), '<u4').astype(np.int64)
    color = words[:3]
    rows = words[3:].reshape(2, -1)
    contacts, levels = rows[:, :plan.length], rows[:, plan.length:]
    g = plan.gap
    if (min(color) < 65535-NATIVE_CODE or max(color) > 65535 or levels.max() > 65535
            or any(row.min() < g or row.max() > d+1 or (row[:g] != d+1).any() or (row[-g:] != d+1).any()
                   for row, d in zip(contacts, plan.depths, strict=True))):
        raise ValueError("scanner margin left its measured perimeter")
    trims = {}
    for j, p in enumerate(plan.probes):
        if levels[:, j].max() >= min(color)-2*NATIVE_CODE:
            continue
        first, last = p.anchors[0][0], p.anchors[-1][0]
        if any(row[first:last+1].max() > d for row, d in zip(contacts, plan.depths, strict=True)):
            raise ValueError("continuous material band lost its original contact")
        w = original.windows[p.ordinal-1]
        if w.measured_transport is not None or w.aperture_height is not None:
            continue
        k = int(plan.width_axis == BoundaryAxis.X)
        normal = _span(w.required_source_footprint, k)
        trace = _span(w.required_source_footprint, 1-k)
        shifts = [[] for _ in range(SPATIAL_SUPPORT_REGION_COUNT)]
        for t, upper, lower in p.anchors:
            top, bottom = int(contacts[0, t]), plan.height-1-int(contacts[1, t])
            if upper.contains(top) and lower.contains(bottom):
                sector = spatial_support_region_index((trace.minimum, trace.maximum), t)
                shifts[sector].append(top+bottom-2*normal.center)
        if not all(shifts):
            continue
        bias = _agreement([p.center_shift, *(median(z) for z in shifts)])
        balance = max(0, bias-2*g) if bias > 0 else min(0, bias+2*g)
        start = normal.minimum+.5, plan.height-.5-normal.maximum
        a, b = p.columns
        available = tuple(max(0, min(room, math.floor(int(row[a:b].min())-g-offset)))
                          for row, offset, room in zip(contacts, start, p.room, strict=True))
        trims[p.ordinal] = _trims(available, math.floor(normal.width-w.fixed_size.output_height_px), balance)
    return trims
