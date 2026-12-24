"""Identify the connected scanner exterior of a whole-axis raster proof.

Only an exact source-colour run from the perimeter can be outside the
film. A clipped highlight, a textureless patch or a fitted line alone
cannot show where film starts. No photo identity or H comes from this.
"""

from dataclasses import dataclass, replace
import math

import numpy as np

from ...domain import Box
from ...geometry.convex import clip_convex_polygon_to_bounds
from .model import BoundaryAxis, NATIVE_CODE, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC
from .output_model import CommonOutputFootprint, measured_output_coverage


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

    def __post_init__(self):
        if (not self.lane_id or not isinstance(self.width_axis, BoundaryAxis)
                or any(type(v) is not int or v < 1 for v in (
                    self.length, self.height, self.slots, self.member_count, self.depth, self.gap, self.local, self.tilt))
                or self.member_count < self.slots or self.length < 5*self.local + 2*self.gap
                or self.slots < 2 or self.depth <= self.gap or self.depth + self.local + self.gap >= self.height
                or self.local < self.gap or self.tilt != math.ceil(
                    self.height*math.tan(math.radians(SPEC.maximum_measurable_line_angle_degrees)))):
            raise ValueError("invalid whole-axis exterior measurement plan")

    @property
    def visits(self):
        # Exact RGB prefix, full end swaths, two signed flanks, opposite
        # edge, monotone interval joins and the bounded member ledger.
        return (8192 + 12*self.length*self.depth + 32*self.gap*self.height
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


def raster_exterior_plan(composition, rows, scale):
    """Only the raster substitute for missing Cross coverage may be refined."""
    if (composition is None or not composition.supported or len(rows) < 2
            or len(rows) != len(composition.windows)):
        return None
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
    if low == high:
        return reserve
    pixels = source[::-1] if high else source
    # Avoid a full RGB boolean temporary and never skip a single noisy channel.
    patch = pixels[:plan.depth]
    mismatch = patch[:, :, 0] != color[0]
    for j in (1, 2):
        mismatch |= patch[:, :, j] != color[j]
    depth = mismatch.argmax(axis=0)
    depth[~mismatch.any(axis=0)] = plan.depth
    columns = np.arange(plan.length)
    table = np.empty(plan.length, dtype=_PROFILE)
    table["depth"] = depth
    for j, offset in enumerate((gap, 2*gap, plan.local, plan.local+gap)):
        table["level"][:, j] = pixels[depth+offset, columns].max(axis=1)
    table["level"][:, 4] = pixels[-1].max(axis=1)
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
        limit = int(depth[start:end].min()) - plan.gap
        if limit <= 0:
            continue
        lo = max(first+local, start)
        hi = min(past-local, end)
        if (hi-lo < 3*local or depth[lo:hi].max() == plan.depth
                or np.max(np.abs(np.diff(depth[lo:hi]))) > local):
            continue
        # A continuous perimeter must turn into film on every local
        # interval, with material also reaching the opposite scan side.
        # A highlight through either flank withholds this slot.
        if not supported[lo:hi-local+1].all():
            continue
        if not all(2*int(part.sum()) > len(part) for part in np.array_split(dark[lo:hi, 4], 3)):
            continue
        yield i, limit


def compose_raster_material(original, rows, read, scale):
    """Recheck each original member on the full visible material interval."""
    if read is None:
        return original
    plan = raster_exterior_plan(original, rows, scale)
    if plan is None or plan != read.plan:
        raise ValueError("raster exterior does not describe all original whole-axis members")
    k = int(plan.width_axis == BoundaryAxis.Y)
    windows = list(original.windows)
    for i, cut in _trim_depths(original, read):
        w, row = windows[i], rows[i]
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


def measure_raster_exterior(original, rows, lane, rgb, qualification, frame, complete, complete_live):
    plan = raster_exterior_plan(original, rows, lane.source_scan_geometry.scale_authority.height_axis_px_per_mm.maximum)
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
