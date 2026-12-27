"""Check optional scanner margins between two measured separator contacts.

A strip can drift across the scan centre. Use the two original contacts
only to select a side and bound a narrow read. Every removed pixel must
connect back to the measured exterior, with the opposite film edge intact.
"""

from dataclasses import dataclass
import math

import cv2
import numpy as np

from ...domain import Box
from .model import BoundaryAxis, NATIVE_CODE, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC
from .native_contact_separator_model import NativeContactExteriorAnchor
from .output_model import OutputBoundaryUse


_PROFILE = np.dtype([("first", "<u4"), ("opposite", "<u4"), ("levels", "<u2", (4,))])


@dataclass(frozen=True, slots=True)
class AnchoredMarginProbe:
    index: int
    high: bool
    first: int
    past: int
    near: tuple[int, int]
    far: tuple[int, int]
    anchors: tuple[NativeContactExteriorAnchor, NativeContactExteriorAnchor]

    @property
    def columns(self):
        return self.past-self.first

    def oriented(self, anchor):
        return anchor.prefix_lengths[::-1] if self.high else anchor.prefix_lengths


@dataclass(frozen=True, slots=True)
class AnchoredMarginPlan:
    lane_id: str
    width_axis: BoundaryAxis
    length: int
    height: int
    slots: int
    member_count: int
    local: int
    gap: int
    probes: tuple[AnchoredMarginProbe, ...]

    def __post_init__(self):
        if (not self.lane_id or not isinstance(self.width_axis, BoundaryAxis)
                or any(type(n) is not int or n < 1 for n in (
                    self.length, self.height, self.slots, self.member_count, self.local, self.gap))
                or self.member_count < self.slots or self.gap >= self.local or not self.probes
                or tuple(p.index for p in self.probes) != tuple(sorted({p.index for p in self.probes}))):
            raise ValueError("invalid registered scanner margin plan")
        for p in self.probes:
            if (type(p.high) is not bool or any(type(i) is not int for i in (
                    p.index, p.first, p.past, *p.near, *p.far)) or not 0 < p.index < self.slots-1
                    or not 0 <= p.first <= p.anchors[0].trace_px < p.anchors[1].trace_px < p.past <= self.length
                    or p.columns < 3*self.local or p.near[1]+self.local+self.gap+p.far[1] >= self.height
                    or any(a.exterior_rgb != self.color for a in p.anchors)
                    or min(self.color) < 65535-NATIVE_CODE
                    or any(not 0 <= start < p.oriented(a)[side] < end
                           for side, (start, end) in enumerate((p.near, p.far))
                           for a in p.anchors)):
                raise ValueError("scanner margin lost its two registered contacts")

    @property
    def color(self):
        return self.probes[0].anchors[0].exterior_rgb

    @property
    def columns(self):
        return sum(p.columns for p in self.probes)

    @property
    def visits(self):
        # Two disjoint native bands. Each uses one three-channel comparison,
        # a byte mask in trace order, first mismatch and its endpoint check.
        cells = sum(p.columns*(b-a) for p in self.probes for a, b in (p.near, p.far))
        return 8192 + 10*cells + 384*self.columns + 8192*self.slots + 512*self.member_count

    @property
    def temporary_bytes(self):
        peak = max(p.columns*(b-a) for p in self.probes for a, b in (p.near, p.far))
        return 65536 + 8*peak + 384*self.columns + 16384*self.slots + 2048*self.member_count

    def validate(self, encoded):
        if (not isinstance(encoded, str) or len(encoded) not in (0, self.columns*2*_PROFILE.itemsize)
                or bytes.fromhex(encoded).hex() != encoded):
            raise ValueError("invalid anchored scanner profiles")


def _span(points, axis):
    return min(p[axis] for p in points), max(p[axis] for p in points)


def anchored_margin_plan(phase, composition, rows, scale):
    """Rejoin every separator to its original physical gap, in scan order."""
    evidence = phase.compartments
    optics = evidence.connected_optical
    n = len(rows)
    if (optics is None or composition is not phase.composition or tuple(rows) != phase.output_footprints
            or composition.inferred_cycle_px or phase.delivery_composition is not composition
            or len(evidence.partition.compartments) != n or evidence.partition.unassigned
            or len(phase.anchored_witness_ranges) != n or any(r is None for r in phase.anchored_witness_ranges)):
        return None
    compartments = tuple(p.source_normal_extent_px for p in evidence.partition.compartments)
    anchors = optics.exact_exterior_anchors
    if (n < 3 or len(anchors) != n-1 or len({a.exterior_rgb for a in anchors}) != 1
            or min(anchors[0].exterior_rgb) < 65535-NATIVE_CODE
            or any(not left.maximum < a.trace_px < right.minimum
                   for a, left, right in zip(anchors, compartments[:-1], compartments[1:], strict=True))):
        return None
    head = composition.windows[0]
    length, height = evidence.source_shape
    k = int(evidence.width_axis == BoundaryAxis.Y)
    extent = head.source_extent
    authority = Box(0, 0, extent.width, extent.height)
    if (evidence.source_shape != (extent.width, extent.height)[::1-2*k] or head.lane_id != evidence.lane_id
            or head.width_axis != evidence.width_axis or head.sequence_direction != evidence.direction):
        return None
    gap, local = SPEC.transition_gap_px(scale), SPEC.local_window_px(scale)
    tilt = math.ceil(height*math.tan(math.radians(SPEC.maximum_measurable_line_angle_degrees)))
    probes = []
    for i, (w, row) in enumerate(zip(composition.windows, rows, strict=True)):
        if (w.lane_ordinal != i+1 or w.geometry_id != row.geometry_id or w.lane_id != head.lane_id
                or w.fixed_size != head.fixed_size or w.width_axis != head.width_axis or w.source_extent != extent
                or w.sequence_direction != evidence.direction or w.sampling_authority_box != authority
                or w.mandatory_source_footprint != row.mandatory_source_footprint
                or w.measured_transport is not None or w.terminal_pair is not None
                or w.raster_source_footprint is not None or w.field_source_footprint is not None
                or not row.members or row.enclosing_veto_indices or w.veto_position_basis is not None
                or any(m.envelope.boundary_use != OutputBoundaryUse.APERTURE_PAIR
                       or m.sampling_authority_box != authority or m.raster_axis_long_start_px is not None
                       for m in row.members)):
            return None
        if (i in (0, n-1) or w.guard.cross is not None or w.saturation_facts
                or w.requested_source_footprint != w.required_source_footprint):
            continue
        j = i if evidence.direction > 0 else n-1-i
        pair = anchors[j-1:j+1]
        a, b = _span(w.required_source_footprint, 1-k)
        delta = a+b-(height-1)
        centers = [low-high for low, high in (r.prefix_lengths for r in pair)]
        if min(centers)-2*gap <= delta <= max(centers)+2*gap:
            continue
        high = delta > max(centers)
        witnesses = phase.anchored_witness_ranges[i]
        low, upper = _span(w.mandatory_source_footprint, 1-k)
        room = b-max(upper, witnesses.maximum) if high else min(low, witnesses.minimum)-a
        if room < 1 or b-a < w.fixed_size.frame_height_px+1:
            continue
        x, y = _span(w.required_source_footprint, k)
        first = max(0, min(math.ceil(x-.5)-tilt-gap, pair[0].trace_px))
        past = min(length, max(math.floor(y+.5)+1+tilt+gap, pair[1].trace_px+1))
        near, far = (tuple(r.prefix_lengths[side] for r in pair) for side in (int(high), int(not high)))
        # Include every touched pixel cell and a connected exterior ribbon
        # outside the original window, even for an exact half-pixel contact.
        distance = height-.5-b if high else a+.5
        outside = min(math.ceil(distance-1)-gap, min(near)-local-gap)
        front = outside, max(near)+local+gap
        back = min(far)-local-gap, max(far)+local+gap
        if (outside < 0 or back[0] < 0 or past-first < 3*local or local <= gap
                or front[1]+local+gap+back[1] >= height):
            continue
        probes.append(AnchoredMarginProbe(i, high, first, past, front, back, pair))
    if not probes:
        return None
    return AnchoredMarginPlan(head.lane_id, evidence.width_axis, length, height, n,
                              sum(len(r.members) for r in rows), local, gap, tuple(probes))


def _run(patch, vertical, reverse, low, high):
    # Present native RGB strides to OpenCV. Only reorder the byte mask.
    mask = cv2.inRange(patch.transpose(1, 0, 2) if vertical else patch, low, high)
    columns = mask if vertical else mask.T
    ordered = np.ascontiguousarray(columns[:, ::-1] if reverse else columns)
    length = ordered.argmin(axis=1)
    length[ordered[np.arange(len(length)), length] != 0] = ordered.shape[1]
    return length


def read_anchored_margins(source, plan):
    vertical = plan.width_axis == BoundaryAxis.Y
    dark = (min(plan.color)-2*NATIVE_CODE-1,)*3
    table = np.empty(plan.columns, dtype=_PROFILE)
    start = 0
    for p in plan.probes:
        view = source[:, p.first:p.past]
        lo, hi = p.near
        first = _run(view[-hi:plan.height-lo] if p.high else view[lo:hi], vertical, p.high,
                     plan.color, plan.color)+lo
        lo, hi = p.far
        # Read back out from the inner material. The run start bounds
        # the first departure, even if the opposite fringe is irregular.
        back = hi-_run(view[lo:hi] if p.high else view[-hi:plan.height-lo], vertical, p.high,
                       (0, 0, 0), dark)
        block = table[start:start+p.columns]
        block["first"], block["opposite"] = first, back
        near = view[::-1] if p.high else view
        columns = np.arange(p.columns)
        for j, step in enumerate((plan.gap, 2*plan.gap, plan.local, plan.local+plan.gap)):
            block["levels"][:, j] = near[first+step, columns].max(axis=1)
        start += p.columns
    return table.tobytes().hex()


def anchored_limits(composition, plan, encoded):
    """Only the proved wider side loses space. Every column can veto the move."""
    if not encoded:
        return
    table = np.frombuffer(bytes.fromhex(encoded), dtype=_PROFILE)
    k = int(plan.width_axis == BoundaryAxis.X)
    start = 0
    for p in plan.probes:
        block = table[start:start+p.columns]
        start += p.columns
        first = block["first"].astype(np.int64)
        far = block["opposite"].astype(np.int64)
        window = composition.windows[p.index]
        if (first.min() < p.near[0]+plan.gap or first.max() >= p.near[1]
                or far.min() <= p.far[0] or far.max() > p.far[1]-plan.gap
                or np.abs(np.diff(first)).max() > plan.local or np.abs(np.diff(far)).max() > plan.local
                or plan.height-int((first+far).max()) < window.fixed_size.frame_height_px):
            continue
        if any((first[r.trace_px-p.first], far[r.trace_px-p.first]) != p.oriented(r)
               for r in p.anchors):
            continue
        dark = block["levels"] < min(plan.color)-2*NATIVE_CODE
        if not ((dark[:, 0] & dark[:, 1]) | (dark[:, 2] & dark[:, 3])).all():
            continue
        low, high = _span(window.required_source_footprint, k)
        shift = low+high-(plan.height-1)
        impact = int((first-far).min())-2*plan.gap + (shift if p.high else -shift)
        distance = plan.height-.5-high if p.high else low+.5
        limit = min(int(first.min())-plan.gap, distance+impact)
        if limit >= distance+1:
            yield p.index, p.high, limit
