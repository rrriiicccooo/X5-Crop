"""Identify connected scanner background without changing photo identity.

Only an exact source-colour run from the perimeter can be outside the
film. A clipped highlight, a textureless patch or a fitted line alone
cannot show where film starts. No photo identity or H comes from this.
"""

from dataclasses import dataclass, replace
import math

import cv2
import numpy as np

from ...domain import Box
from ...geometry.convex import clip_convex_polygon_to_bounds
from .model import BoundaryAxis, NATIVE_CODE, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC
from .output_model import CommonOutputFootprint, OutputBoundaryUse, fixed_output_coverage, measured_output_coverage


_PROFILE = np.dtype([("depth", "<u4"), ("level", "<u2", (5,))])


@dataclass(frozen=True, slots=True)
class RasterExteriorPlan:
    lane_id: str
    width_axis: BoundaryAxis
    length: int
    height: int
    slots: int
    member_count: int
    depth: int
    gap: int
    local: int
    tilt: int
    padding_high: bool | None = None
    opposite_probes: tuple[tuple[int, int, int], ...] = ()

    def __post_init__(self):
        if (not self.lane_id or not isinstance(self.width_axis, BoundaryAxis)
                or any(type(v) is not int or v < 1 for v in (
                    self.length, self.height, self.slots, self.member_count, self.depth, self.gap, self.local, self.tilt))
                or self.member_count < self.slots or self.length < 5*self.local + 2*self.gap
                or self.slots < 2 or self.depth <= self.gap or self.depth + self.local + self.gap >= self.height
                or self.local < self.gap or self.tilt != math.ceil(
                    self.height*math.tan(math.radians(SPEC.maximum_measurable_line_angle_degrees)))):
            raise ValueError("invalid whole-axis exterior measurement plan")
        if ((self.padding_high is None and self.opposite_probes) or self.padding_high is not None and (
                type(self.padding_high) is not bool or len(self.opposite_probes) != self.slots
                or any(not (0 <= a < b <= self.length and 0 <= y < self.height)
                       or any(type(v) is not int for v in (a, b, y)) for a, b, y in self.opposite_probes))):
            raise ValueError("scanner margin lost an opposite window probe")

    @property
    def visits(self):
        # Exact RGB prefix, full end swaths, two signed flanks, opposite
        # edge, monotone interval joins and the bounded member ledger.
        # The two-rail path reads 3 channels into one exact-match mask,
        # packs each column once, finds its first zero and checks that cell.
        prefix = (12*self.length*self.depth if self.padding_high is None else
                  8*self.length*self.depth + 16*sum(b-a for a, b, _ in self.opposite_probes))
        return (8192 + prefix + 32*self.gap*self.height
                + 384*self.length + 8192*self.slots + 512*self.member_count)

    @property
    def temporary_bytes(self):
        return (65536 + 8*self.length*self.depth + 384*self.length
                + 32*self.gap*self.height + 16384*self.slots + 2048*self.member_count)


@dataclass(frozen=True, slots=True)
class RasterExteriorRead:
    plan: RasterExteriorPlan
    available_visits: int
    live_bytes: int
    maximum_bytes: int
    exterior_rgb: tuple[int, int, int] | None = None
    high: bool | None = None
    profiles_hex: str = ""

    @property
    def peak_bytes(self):
        return self.live_bytes + self.plan.temporary_bytes

    def __post_init__(self):
        if (not isinstance(self.plan, RasterExteriorPlan) or not isinstance(self.profiles_hex, str)
                or any(type(v) is not int or v < 0 for v in (self.live_bytes, self.maximum_bytes, self.available_visits))
                or self.plan.visits > self.available_visits or self.peak_bytes > self.maximum_bytes
                or (self.exterior_rgb is None) != (self.high is None)
                or self.high is not None and self.plan.padding_high not in (None, self.high)
                or len(self.profiles_hex) != (0 if self.high is None else self.plan.length * 2 * _PROFILE.itemsize)
                or self.high is not None and (type(self.high) is not bool
                    or not isinstance(self.exterior_rgb, tuple) or len(self.exterior_rgb) != 3
                    or not all(type(c) is int and 65535-NATIVE_CODE <= c <= 65535 for c in self.exterior_rgb)
                    or bytes.fromhex(self.profiles_hex).hex() != self.profiles_hex)):
            raise ValueError("invalid original scanner exterior or work reserve")


def _members(row):
    return row.members if isinstance(row, CommonOutputFootprint) else (row,)


def _range(polygon, k):
    values = tuple(p[k] for p in polygon)
    return min(values), max(values)


def _scanner_columns(w, k, length, clearance):
    a, b = _range(w.required_source_footprint, k)
    return max(0, math.ceil(a-.5)-clearance), min(length, math.floor(b+.5)+1+clearance)


def _padding_plan(phase, composition, rows, scale):
    """Choose a single search side. The search preference never licenses a cut."""
    if (phase is None or not phase.native_witness_ranges or phase.composition is not composition
            or phase.output_footprints != tuple(rows) or composition.inferred_cycle_px
            or len(phase.native_witness_ranges) != len(rows)
            or any(r is None for r in phase.native_witness_ranges)):
        return None
    head = composition.windows[0]
    extent = head.source_extent
    k = int(head.width_axis == BoundaryAxis.Y)
    length, height = (extent.width, extent.height)[::1-2*k]
    gap, local = SPEC.transition_gap_px(scale), SPEC.local_window_px(scale)
    tilt = math.ceil(height*math.tan(math.radians(SPEC.maximum_measurable_line_angle_degrees)))
    depth = math.ceil((height-head.fixed_size.frame_height_px)/2)
    if depth <= gap or depth + local + gap >= height or length < 5*local + 2*gap:
        return None
    authority = Box(0, 0, extent.width, extent.height)
    probes = []
    high = None
    optional = False
    for i, (w, row) in enumerate(zip(composition.windows, rows, strict=True), 1):
        if (w.geometry_id != row.geometry_id or w.lane_ordinal != i or w.lane_id != head.lane_id
                or w.source_extent != extent or w.width_axis != head.width_axis or w.fixed_size != head.fixed_size
                or w.sampling_authority_box != authority or w.mandatory_source_footprint != row.mandatory_source_footprint
                or w.required_source_footprint != w.requested_source_footprint or w.saturation_facts
                or w.guard.cross is not None or w.veto_position_basis is not None or w.terminal_pair is not None
                or w.raster_source_footprint is not None or w.field_source_footprint is not None
                or w.measured_transport is not None or not row.members or row.enclosing_veto_indices
                or any(m.envelope.boundary_use != OutputBoundaryUse.APERTURE_PAIR
                       or m.raster_axis_long_start_px is not None or m.sampling_authority_box != authority
                       for m in row.members)):
            return None
        lo, hi = _range(w.required_source_footprint, 1-k)
        shift = lo+hi-(height-1)
        if abs(shift) <= 2*gap or high is not None and high != (shift > 0):
            return None
        high = shift > 0
        left, right = _range(w.mandatory_source_footprint, 1-k)
        span = phase.native_witness_ranges[i-1]
        room = hi-max(right, span.maximum) if high else min(left, span.minimum)-lo
        start = height-.5-hi if high else lo+.5
        optional |= min(room, depth-start-gap, hi-lo-w.fixed_size.frame_height_px) >= 1
        probes.append((*_scanner_columns(w, k, length, tilt+gap), math.floor(lo) if high else math.ceil(hi)))
    if not optional or any(not 0 <= t < height for a, b, t in probes):
        return None
    return RasterExteriorPlan(head.lane_id, head.width_axis, length, height, len(rows),
        sum(len(r.members) for r in rows), depth, gap, local, tilt, high, tuple(probes))


def raster_exterior_plan(composition, rows, scale, *, phase=None):
    """Whole-axis coverage and optional padding use disjoint read contracts."""
    if (composition is None or not composition.supported or len(rows) < 2
            or len(rows) != len(composition.windows)):
        return None
    if phase is not None and phase.native_witness_ranges:
        return _padding_plan(phase, composition, rows, scale)
    head = composition.windows[0]
    extent = head.source_extent
    k = int(head.width_axis == BoundaryAxis.Y)
    length, height = (extent.width, extent.height)[::1-2*k]
    gap, local = SPEC.transition_gap_px(scale), SPEC.local_window_px(scale)
    depth = math.ceil(height - head.fixed_size.frame_height_px)
    if depth <= gap or depth + local + gap >= height or length < 5*local + 2*gap:
        return None
    full = (-.5, height-.5)
    authority = Box(0, 0, extent.width, extent.height)
    for ordinal, (w, row) in enumerate(zip(composition.windows, rows, strict=True), 1):
        if (w.geometry_id != row.geometry_id or w.lane_id != head.lane_id or w.lane_ordinal != ordinal
                or w.source_extent != extent or w.fixed_size != head.fixed_size
                or w.mandatory_source_footprint != row.mandatory_source_footprint
                or w.sampling_authority_box != authority or w.width_axis != head.width_axis
                or w.guard.cross is not None or w.veto_position_basis is not None
                or w.terminal_pair is not None or w.raster_source_footprint is not None
                or _range(w.required_source_footprint, 1-k) != full
                or _range(w.mandatory_source_footprint, 1-k) != full
                or _range(w.requested_source_footprint, k) != _range(w.required_source_footprint, k)
                or any(m.raster_axis_long_start_px is None or m.sampling_authority_box != authority
                       or _range(m.mandatory_source_footprint, 1-k) != full for m in _members(row))):
            return None
    tilt = math.ceil(height*math.tan(math.radians(SPEC.maximum_measurable_line_angle_degrees)))
    members = sum(len(_members(row)) for row in rows)
    return RasterExteriorPlan(head.lane_id, head.width_axis, length, height, len(rows), members,
                              depth, gap, local, tilt)


def read_raster_exterior(rgb, reserve):
    """One bounded original read. The first departure always ends a prefix."""
    if reserve.high is not None:
        raise ValueError("scanner exterior must start with an unused work reserve")
    plan = reserve.plan
    source = rgb if plan.width_axis == BoundaryAxis.X else rgb.transpose(1, 0, 2)
    if source.shape != (plan.height, plan.length, 3) or source.dtype != np.uint16:
        raise ValueError("raster exterior requires native RGB and its registered extent")
    color = source[0, 0]
    gap = plan.gap
    if (int(color.min()) < 65535-NATIVE_CODE or not np.all(source[:, :gap] == color)
            or not np.all(source[:, -gap:] == color)):
        return reserve
    low, high = bool(np.all(source[0] == color)), bool(np.all(source[-1] == color))
    if plan.padding_high is None:
        if low == high:
            return reserve
        pixels = source[::-1] if high else source
        patch = pixels[:plan.depth]
        mismatch = patch[:, :, 0] != color[0]
        for j in (1, 2):
            mismatch |= patch[:, :, j] != color[j]
        depth = mismatch.argmax(axis=0)
        depth[~mismatch.any(axis=0)] = plan.depth
    else:
        if not low or not high or not rgb.flags.c_contiguous:
            return reserve
        high = plan.padding_high
        pixels = source[::-1] if high else source
        # Keep OpenCV in the native row order. Only the byte mask is
        # transposed/reversed, never an RGB image.
        patch = source[-plan.depth:] if high else source[:plan.depth]
        vertical = plan.width_axis == BoundaryAxis.Y
        key = tuple(map(int, color))
        mask = cv2.inRange(patch.transpose(1, 0, 2) if vertical else patch, key, key)
        by_column = mask if vertical else mask.T
        packed = np.ascontiguousarray(by_column[:, ::-1] if high else by_column)
        depth = packed.argmin(axis=1)
        depth[packed[np.arange(plan.length), depth] != 0] = plan.depth
    columns = np.arange(plan.length)
    table = np.empty(plan.length, dtype=_PROFILE)
    table["depth"] = depth
    for j, offset in enumerate((gap, 2*gap, plan.local, plan.local+gap)):
        table["level"][:, j] = pixels[depth+offset, columns].max(axis=1)
    opposite = table["level"][:, 4]
    if plan.padding_high is None:
        opposite[:] = pixels[-1].max(axis=1)
    else:
        opposite.fill(max(color))
        owned = np.zeros(plan.length, dtype=bool)
        for a, b, t in plan.opposite_probes:
            peak = source[t, a:b].max(axis=1)
            opposite[a:b] = np.where(owned[a:b], np.maximum(opposite[a:b], peak), peak)
            owned[a:b] = True
    return replace(reserve, exterior_rgb=tuple(map(int, color)), high=high, profiles_hex=table.tobytes().hex())


def _trim_depths(composition, read):
    plan = read.plan
    if read.high is None:
        return
    table = np.frombuffer(bytes.fromhex(read.profiles_hex), dtype=_PROFILE)
    depth = table["depth"].astype(np.int64)
    if len(depth) != plan.length or np.any((depth < 1) | (depth > plan.depth)):
        raise ValueError("registered exterior left its permitted original read")
    film = np.flatnonzero(depth < plan.depth)
    if not len(film):
        return
    first, past = int(film[0]), int(film[-1])+1
    if first < plan.gap or past > plan.length-plan.gap:
        raise ValueError("the exterior does not reach the two full-width scanner ends")
    # Keep both end turns in the depth bound. Signed support comes from
    # inside the strip, beyond the turning kernel of either end.
    local = plan.local
    level = table["level"]
    for end in (level[:plan.gap], level[-plan.gap:]):
        if not np.all(end == max(read.exterior_rgb)):
            raise ValueError("scanner end profiles must match the full exterior colour")
    dark = level < min(read.exterior_rgb) - 2*NATIVE_CODE
    # A short fringe may return to the original scanner colour. Require
    # two successive dark contacts at one scale. The farther scale can
    # support the direction but never move the first departure inward.
    signed = (dark[:, 0] & dark[:, 1]) | (dark[:, 2] & dark[:, 3])
    accumulated = np.concatenate(([0], np.cumsum(signed)))
    supported = (accumulated[local:] - accumulated[:-local])*2 > local
    k = int(plan.width_axis == BoundaryAxis.Y)
    for i, w in enumerate(composition.windows):
        a, b = _range(w.required_source_footprint, k)
        start = max(0, math.floor(a+.5)-plan.tilt-plan.gap)
        end = min(plan.length, math.ceil(b+.5)+plan.tilt+plan.gap)
        if plan.opposite_probes:
            start, end, _ = plan.opposite_probes[i]
        limit = int(depth[start:end].min()) - plan.gap
        if limit <= 0:
            continue
        lo = max(first+local, start)
        hi = min(past-local, end)
        if (hi-lo < 3*local or depth[lo:hi].max() == plan.depth
                or np.max(np.abs(np.diff(depth[lo:hi]))) > local):
            continue
        # A continuous perimeter must turn into film on every local
        # interval, with material also reaching the opposite edge.
        # A highlight through either flank withholds this slot.
        if not supported[lo:hi-local+1].all():
            continue
        if not all(2*int(part.sum()) > len(part) for part in np.array_split(dark[lo:hi, 4], 3)):
            continue
        yield i, limit


def _remove_padding(w, row, plan, limit, witnesses):
    """Leave every original obligation and the opposite window edge intact."""
    k = int(plan.width_axis == BoundaryAxis.Y)
    low, high = _range(w.required_source_footprint, 1-k)
    a, b = _range(w.mandatory_source_footprint, 1-k)
    a, b = min(a, witnesses.minimum), max(b, witnesses.maximum)
    if plan.padding_high:
        slack = min(high-b, high-(plan.height-.5-limit))
    else:
        slack = min(a-low, limit-.5-low)
    physical = w.fixed_size.frame_height_px
    if w.joint_spans_px[0] < w.fixed_size.raster_target(plan.length)[0]:
        physical = max(physical, w.fixed_size.output_width_px*w.fixed_size.output_height_px/w.joint_spans_px[0])
    trim = math.floor(min(slack, high-low-physical))
    if trim <= 0:
        return w
    edge = high if plan.padding_high else low
    replacement = high-trim if plan.padding_high else low+trim
    requested = tuple(tuple(replacement if j != k and x == edge else x for j, x in enumerate(p))
                      for p in w.required_source_footprint)
    start, end = _range(requested, 1-k)
    if start > a or end < b or end-start < physical:
        return w
    trial = replace(w, raster_source_footprint=w.mandatory_source_footprint,
                    requested_source_footprint=requested, required_source_footprint=requested,
                    joint_spans_px=(w.joint_spans_px[0], end-start), coverage=fixed_output_coverage(row, requested=requested),
                    member_budgets=tuple(fixed_output_coverage(m, requested=requested) for m in row.members))
    return trial if trial.supported else w


def compose_raster_material(original, rows, read, scale, *, phase=None):
    """Recheck each original member on the full visible material interval."""
    if read is None:
        return original
    plan = raster_exterior_plan(original, rows, scale, phase=phase)
    if plan is None or plan != read.plan:
        raise ValueError("scanner exterior does not describe all original members and probes")
    k = int(plan.width_axis == BoundaryAxis.Y)
    windows = list(original.windows)
    for i, cut in _trim_depths(original, read):
        w, row = windows[i], rows[i]
        if plan.padding_high is not None:
            windows[i] = _remove_padding(w, row, plan, cut, phase.native_witness_ranges[i])
            continue
        if plan.height-cut < w.fixed_size.frame_height_px:
            continue
        low, high = (-.5, plan.height-.5-cut) if read.high else (cut-.5, plan.height-.5)

        def protect(item):
            start, end = _range(item.mandatory_source_footprint, k)
            bounds = (start, low, end, high) if not k else (low, start, high, end)
            return clip_convex_polygon_to_bounds(item.mandatory_source_footprint, bounds)

        # The long position is unchanged. No measured aperture, terminal,
        # guard or source overflow is discarded. Keep the original separately.
        requested = tuple(tuple(x if j == k else (low if x == -.5 else high)
                                for j, x in enumerate(p)) for p in w.required_source_footprint)

        def budget(item):
            return measured_output_coverage(item, requested, protect(item))

        trial = replace(w, mandatory_source_footprint=protect(row),
            raster_source_footprint=w.mandatory_source_footprint,
            requested_source_footprint=requested, required_source_footprint=requested, saturation_facts=(),
            joint_spans_px=(w.joint_spans_px[0], high-low), coverage=budget(row),
            member_budgets=tuple(budget(m) for m in _members(row)))
        if trial.supported:
            windows[i] = trial
    return original.from_windows(original.inferred_cycle_px, tuple(windows))


def measure_raster_exterior(original, rows, lane, rgb, qualification, frame, complete, complete_live, *, phase=None):
    plan = raster_exterior_plan(original, rows, lane.source_scan_geometry.scale_authority.height_axis_px_per_mm.maximum,
                                phase=phase)
    if plan is None:
        return None
    reserve = raster_exterior_reserve(plan, lane, qualification, frame,
        0 if complete is None else complete_live + complete.peak_temporary_bytes)
    return None if reserve is None else read_raster_exterior(rgb, reserve)


def raster_exterior_reserve(plan, lane, qualification, frame, complete_peak):
    from .template_runtime_model import (
        current_output_parent_live_temporary_bytes, current_output_retained_byte_bound,
        photo_frame_post_gate_retained_byte_bound,
    )
    limits = lane.measurement_plan.pixel_bounds
    work = lane.measurement_work
    visits = limits.max_pixel_queries - work.pixel_query_count - work.peak_source_value_visit_bound
    if frame is not None:
        visits -= frame.work.source_value_visit_bound
    evidence = qualification.evidence
    for stage in (qualification.scanner_stock_attempt,
                  None if evidence is None else evidence.optical_attempt,
                  None if evidence is None else evidence.scoped_optical_attempt):
        if stage is not None:
            visits -= stage.work.value_visit_bound
    live = (current_output_parent_live_temporary_bytes(lane) + current_output_retained_byte_bound(lane, qualification)
            + photo_frame_post_gate_retained_byte_bound(frame, None))
    live = max(live, complete_peak)
    if plan.visits > visits or live + plan.temporary_bytes > limits.max_peak_temporary_bytes:
        return None
    return RasterExteriorRead(plan, visits, live, limits.max_peak_temporary_bytes)
