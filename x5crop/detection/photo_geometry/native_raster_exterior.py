"""Identify connected scanner background without changing photo identity.

Use an exact perimeter colour or two registered optical rails. A
clipped highlight, a textureless patch or a fitted line alone
cannot show where film starts. No photo identity or H comes from this.
"""

from dataclasses import dataclass, replace
import math

import cv2
import numpy as np

from ...domain import Box, FiniteInterval
from ...geometry.convex import clip_convex_polygon_to_bounds
from .model import BoundaryAxis, BoundaryRole, NATIVE_CODE, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC
from .native_anchored_margin import (
    AnchoredMarginPlan, anchored_limits, anchored_margin_plan, read_anchored_margins,
)
from .native_enclosing_margin import (
    EnclosingMarginPlan, enclosing_margin_plan, enclosing_trims, read_enclosing_profiles,
)
from .native_optical_margin import (
    OpticalMarginPlan, OpticalMarginRead, optical_margin_limits, optical_margin_plan, read_optical_margin,
)
from .native_registered_margin import (
    RegisteredMarginPlan, read_registered_profiles, registered_margin_plan, registered_masks,
    registered_material_windows, registered_windows,
)
from .native_scoped_optical_coverage import ConnectedOpticalRails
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
    common_trace_count: int = 0

    def __post_init__(self):
        if (not self.lane_id or not isinstance(self.width_axis, BoundaryAxis)
                or any(type(v) is not int or v < 1 for v in (
                    self.length, self.height, self.slots, self.member_count, self.depth, self.gap, self.local, self.tilt))
                or self.member_count < self.slots or self.length < 5*self.local + 2*self.gap
                or self.slots < 2 or self.depth <= self.gap or self.depth + self.local + self.gap >= self.height
                or self.local < self.gap or self.tilt != math.ceil(
                    self.height*math.tan(math.radians(SPEC.maximum_measurable_line_angle_degrees)))):
            raise ValueError("invalid whole-axis exterior measurement plan")
        if (type(self.common_trace_count) is not int or self.common_trace_count < 0
                or (self.padding_high is None and (self.opposite_probes or self.common_trace_count))
                or self.padding_high is not None and (
                type(self.padding_high) is not bool or len(self.opposite_probes) != self.slots
                or any(not (0 <= a < b <= self.length and 0 <= y < self.height)
                       or any(type(v) is not int for v in (a, b, y)) for a, b, y in self.opposite_probes))):
            raise ValueError("scanner margin lost an opposite window probe")

    @property
    def rail_depth(self):
        return 0 if self.padding_high is None else min(self.depth, 2*self.local+self.gap)

    @property
    def visits(self):
        # Exact RGB prefix, full end swaths, two signed flanks, opposite
        # edge, monotone interval joins and the bounded member ledger.
        # The two-rail path reads 3 channels into one exact-match mask,
        # packs each column once, finds its first zero and checks that cell.
        prefix = (12*self.length*self.depth if self.padding_high is None else
                  8*self.length*self.depth + 16*sum(b-a for a, b, _ in self.opposite_probes))
        return (8192 + prefix + 32*self.gap*self.height + 16*self.length*self.rail_depth
                + 64*self.slots*self.common_trace_count
                + 384*self.length + 8192*self.slots + 512*self.member_count)

    @property
    def temporary_bytes(self):
        return (65536 + 8*self.length*self.depth + 384*self.length
                + 32*self.gap*self.height + 16384*self.slots + 2048*self.member_count)


@dataclass(frozen=True, slots=True)
class RasterExteriorRead:
    plan: RasterExteriorPlan | AnchoredMarginPlan | OpticalMarginPlan | RegisteredMarginPlan | EnclosingMarginPlan
    available_visits: int
    live_bytes: int
    maximum_bytes: int
    exterior_rgb: tuple[int, int, int] | None = None
    high: bool | None = None
    profiles_hex: str = ""
    rail_runs_hex: str = ""
    optical: OpticalMarginRead | None = None

    @property
    def peak_bytes(self):
        return self.live_bytes + self.plan.temporary_bytes

    def __post_init__(self):
        if (not isinstance(self.plan, (RasterExteriorPlan, AnchoredMarginPlan, OpticalMarginPlan,
                                      RegisteredMarginPlan, EnclosingMarginPlan))
                or not isinstance(self.profiles_hex, str)
                or not isinstance(self.rail_runs_hex, str)
                or any(type(v) is not int or v < 0 for v in (self.live_bytes, self.maximum_bytes, self.available_visits))
                or self.plan.visits > self.available_visits or self.peak_bytes > self.maximum_bytes):
            raise ValueError("invalid scanner exterior work reserve")
        if isinstance(self.plan, OpticalMarginPlan):
            if (self.exterior_rgb is not None or self.high is not None or self.profiles_hex or self.rail_runs_hex
                    or self.optical is not None and not isinstance(self.optical, OpticalMarginRead)):
                raise ValueError("paired optical contacts cannot use a single-colour exterior")
            return
        if self.optical is not None:
            raise ValueError("optical exterior observation requires its original paired contacts")
        if isinstance(self.plan, (RegisteredMarginPlan, EnclosingMarginPlan)):
            if (self.exterior_rgb is not None or self.high is not None or self.rail_runs_hex
                    or self.profiles_hex.strip("0123456789abcdef")
                    or len(self.profiles_hex) not in (0, self.plan.profile_hex_length)):
                raise ValueError("registered exterior lost its source profiles")
            return
        if isinstance(self.plan, AnchoredMarginPlan):
            if self.exterior_rgb is not None or self.high is not None or self.rail_runs_hex:
                raise ValueError("local scanner margins cannot use a whole-strip profile")
            self.plan.validate(self.profiles_hex)
            return
        if ((self.exterior_rgb is None) != (self.high is None)
                or self.high is not None and self.plan.padding_high not in (None, self.high)
                or len(self.profiles_hex) != (0 if self.high is None else self.plan.length * 2 * _PROFILE.itemsize)
                or len(self.rail_runs_hex) != (16*self.plan.length if self.high is not None and self.plan.rail_depth else 0)
                or bytes.fromhex(self.rail_runs_hex).hex() != self.rail_runs_hex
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


def _global_family(common, composition, rows):
    """Only the resolved original set, with its delivered longitudinal guard."""
    from .direct_composition import reserve_inferred_sides

    if (not common.budget_supported or common.output_footprints != tuple(rows)
            or common.photo_frame_cross is not None or common.frame_member_indices or common.enclosing_member_indices
            or common.native_photo_output_size_proof is not None or common.exterior_cross_stage is not None
            or not common.composition.supported or common.composition.inferred_cycle_px):
        return False
    # Compare with the very same longitudinal guard used for delivery. It
    # changes no short-axis ray and must not suppress the whole strip's read.
    baseline = reserve_inferred_sides(common, common.composition)
    return all(w == base or w.measured_transport is not None
               for w, base in zip(composition.windows, baseline.windows, strict=True))


def _global_trace_count(common):
    """The ordinary padding path requires independently measured aperture pairs."""
    from .template_cross_model import CrossEvidence

    count = 0
    for member in common.placements:
        fit = member.cross_fit
        if (not fit.direct_pair or fit.inferred_bindings or len(fit.direct_bindings) != 2
                or {b.role for b in fit.direct_bindings} != {BoundaryRole.TOP, BoundaryRole.BOTTOM}):
            return 0
        for binding in fit.direct_bindings:
            if (not binding.role_authorized or binding.evidence != CrossEvidence.DIRECT
                    or not binding.trace_coordinates_px
                    or len(binding.trace_coordinates_px) != len(binding.trace_position_intervals_px)):
                return 0
            count += len(binding.trace_coordinates_px)
    return count


def _global_witnesses(common, row, plan, index):
    """Keep all local measured contacts, even outside the fitted envelope."""
    start, end, _ = plan.opposite_probes[index]
    k = int(plan.width_axis == BoundaryAxis.X)
    low, high = math.inf, -math.inf
    seen = set()
    for placement, member in zip(common.placements, row.members, strict=True):
        for polygon in (member.envelope.canonical_source_footprint, member.envelope.feasible_source_footprint):
            a, b = _range(polygon, k)
            low, high = min(low, a), max(high, b)
        for binding in placement.cross_fit.direct_bindings:
            for x, span in zip(binding.trace_coordinates_px, binding.trace_position_intervals_px, strict=True):
                if start <= x < end:
                    seen.add(binding.role)
                    low = min(low, span.minimum-plan.gap)
                    high = max(high, span.maximum+plan.gap)
    return FiniteInterval(low, high) if len(seen) == 2 else None


def _padding_plan(phase, composition, rows, scale, common):
    """Choose a single search side. The search preference never licenses a cut."""
    if composition.inferred_cycle_px:
        return None
    count = 0
    if common is not None:
        if phase is not None or not _global_family(common, composition, rows):
            return None
        if rows[0].members and rows[0].members[0].envelope.boundary_use == OutputBoundaryUse.ENCLOSING_SUPPORT_PAIR:
            return enclosing_margin_plan(common, composition, rows, scale)
        count = _global_trace_count(common)
        if not count:
            return None
    elif (phase is None or not phase.native_witness_ranges or phase.composition is not composition
            or phase.output_footprints != tuple(rows)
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
                or (phase is None and w.guard.cross is not None)
                or w.veto_position_basis is not None or w.terminal_pair is not None
                or w.raster_source_footprint is not None or w.field_source_footprint is not None
                or (w.measured_transport is not None and common is None) or not row.members or row.enclosing_veto_indices
                or any(m.envelope.boundary_use != OutputBoundaryUse.APERTURE_PAIR
                       or m.raster_axis_long_start_px is not None or m.sampling_authority_box != authority
                       for m in row.members)):
            return None
        lo, hi = _range(w.required_source_footprint, 1-k)
        shift = lo+hi-(height-1)
        if abs(shift) <= 2*gap or high is not None and high != (shift > 0):
            return None
        high = shift > 0
        witnesses = phase.native_witness_ranges[i-1] if phase is not None else None
        left, right = _padding_limits(w, k, witnesses)
        room = hi-right if high else left-lo
        start = height-.5-hi if high else lo+.5
        optional |= w.measured_transport is None and min(room, depth-start-gap, hi-lo-w.fixed_size.frame_height_px) >= 1
        probes.append((*_scanner_columns(w, k, length, tilt+gap), math.floor(lo) if high else math.ceil(hi)))
    if not optional or any(not 0 <= t < height for a, b, t in probes):
        return None
    return RasterExteriorPlan(head.lane_id, head.width_axis, length, height, len(rows),
        sum(len(r.members) for r in rows), depth, gap, local, tilt, high, tuple(probes), count)


def raster_exterior_plan(composition, rows, scale, *, phase=None, common=None, native=None):
    """Whole-axis coverage and optional padding use disjoint read contracts."""
    if (composition is None or not composition.supported or len(rows) < 2
            or len(rows) != len(composition.windows)):
        return None
    if common is None and getattr(phase, "anchored_witness_ranges", ()):
        return anchored_margin_plan(phase, composition, rows, scale)
    if common is not None or phase is not None and phase.native_witness_ranges:
        return _padding_plan(phase, composition, rows, scale, common)
    if phase is None and native is not None and isinstance(native[0], ConnectedOpticalRails):
        return registered_margin_plan(composition, rows, native)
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
    projected = True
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
                or any(m.sampling_authority_box != authority
                       or _range(m.mandatory_source_footprint, 1-k) != full for m in _members(row))):
            return None
        projected &= all(m.raster_axis_long_start_px is not None for m in _members(row))
    tilt = math.ceil(height*math.tan(math.radians(SPEC.maximum_measurable_line_angle_degrees)))
    members = sum(len(_members(row)) for row in rows)
    if (not composition.inferred_cycle_px and (phase is not None and projected or phase is None and native is not None)
            and all(not w.saturation_facts and w.required_source_footprint == w.requested_source_footprint
                    and w.measured_transport is None and w.field_source_footprint is None
                    and w.prior_strip_normal_px is None for w in composition.windows)):
        windows = tuple(_scanner_columns(w, k, length, tilt+gap) for w in composition.windows)
        optical = optical_margin_plan(phase, native, rows, length, height, windows, members)
        if optical is not None:
            return optical
    if not projected:
        return None
    return RasterExteriorPlan(head.lane_id, head.width_axis, length, height, len(rows), members,
                              depth, gap, local, tilt)


def _rail_runs(source, plan, color):
    """Contiguous dark material measured outward from both ends of the physical H band."""
    vertical = plan.width_axis == BoundaryAxis.Y
    ceiling = (min(map(int, color))-2*NATIVE_CODE-1,)*3
    runs = np.empty((2, plan.length), dtype="<u4")
    a, b = plan.depth-plan.rail_depth, plan.depth
    for i, patch in enumerate((source[a:b], source[plan.height-b:plan.height-a])):
        mask = cv2.inRange(patch.transpose(1, 0, 2) if vertical else patch, (0, 0, 0), ceiling)
        by_column = mask if vertical else mask.T
        ordered = np.ascontiguousarray(by_column if i else by_column[:, ::-1])
        lengths = ordered.argmin(axis=1)
        lengths[ordered[np.arange(plan.length), lengths] != 0] = plan.rail_depth
        runs[i] = lengths
    return runs.tobytes().hex()


def read_raster_exterior(rgb, reserve, *, original_medians=None, original_masks=None):
    """One bounded original read. The first departure always ends a prefix."""
    if reserve.high is not None or reserve.profiles_hex or reserve.optical is not None:
        raise ValueError("scanner exterior must start with an unused work reserve")
    plan = reserve.plan
    source = rgb if plan.width_axis == BoundaryAxis.X else rgb.transpose(1, 0, 2)
    if source.shape != (plan.height, plan.length, 3) or source.dtype != np.uint16:
        raise ValueError("raster exterior requires native RGB and its registered extent")
    if isinstance(plan, OpticalMarginPlan):
        return replace(reserve, optical=read_optical_margin(source, plan, original_medians))
    if isinstance(plan, RegisteredMarginPlan):
        return replace(reserve, profiles_hex=read_registered_profiles(source, plan, original_masks))
    if isinstance(plan, EnclosingMarginPlan):
        return replace(reserve, profiles_hex=read_enclosing_profiles(source, plan))
    if isinstance(plan, AnchoredMarginPlan):
        if not rgb.flags.c_contiguous:
            return reserve
        return replace(reserve, profiles_hex=read_anchored_margins(source, plan))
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
        del packed, by_column, mask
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
    rails = _rail_runs(source, plan, color) if plan.rail_depth else ""
    return replace(reserve, exterior_rgb=tuple(map(int, color)), high=high,
                   profiles_hex=table.tobytes().hex(), rail_runs_hex=rails)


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
    rails = None
    if plan.rail_depth:
        rails = np.frombuffer(bytes.fromhex(read.rail_runs_hex), dtype="<u4").reshape(2, plan.length).astype(np.int64)
        if np.any(rails > plan.rail_depth) or np.any(depth + rails[int(read.high)] > plan.depth):
            raise ValueError("material contact crossed the exact scanner prefix")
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
        if hi-lo < 3*local or depth[lo:hi].max() == plan.depth or w.measured_transport is not None:
            continue
        if not supported[lo:hi-local+1].all():
            continue
        # A discontinuous fringe is never the film line. Both inner
        # contacts must then be complete, unsaturated and continuous
        # through every column. Neither can increase the prefix limit.
        if plan.common_trace_count or np.max(np.abs(np.diff(depth[lo:hi]))) > local:
            if rails is None:
                continue
            pair = rails[:, lo:hi]
            if (pair.min() < plan.gap or pair.max() == plan.rail_depth
                    or np.max(np.abs(np.diff(pair, axis=1))) > local):
                continue
            # The two inner contact bands must still lie inside the crop.
            # Stop before its centre crosses ANY measured midline.
            lower, upper = _range(w.required_source_footprint, 1-k)
            if lower > plan.depth-plan.gap-.5 or upper < plan.height-plan.depth+plan.gap-.5:
                continue
            midlines = pair[1]-pair[0]
            shift = lower+upper-(plan.height-1)
            balanced = (plan.height-.5-upper+shift-int(midlines.max()) if read.high
                        else lower+.5+int(midlines.min())-shift)
            limit = min(limit, balanced)
        if not plan.common_trace_count and not all(
                2*int(part.sum()) > len(part) for part in np.array_split(dark[lo:hi, 4], 3)):
            continue
        yield i, limit


def _padding_limits(w, k, witnesses):
    low, high = _range(w.mandatory_source_footprint, 1-k)
    for span in (witnesses, w.guard.cross):
        if span is not None:
            low, high = min(low, span.minimum), max(high, span.maximum)
    return low, high


def _remove_padding(w, row, plan, limit, witnesses, padding_high):
    """Leave every original obligation and the opposite window edge intact."""
    k = int(plan.width_axis == BoundaryAxis.Y)
    low, high = _range(w.required_source_footprint, 1-k)
    a, b = _padding_limits(w, k, witnesses)
    if padding_high:
        slack = min(high-b, high-(plan.height-.5-limit))
    else:
        slack = min(a-low, limit-.5-low)
    physical = w.fixed_size.frame_height_px
    if w.joint_spans_px[0] < w.fixed_size.raster_target(plan.length)[0]:
        physical = max(physical, w.fixed_size.output_width_px*w.fixed_size.output_height_px/w.joint_spans_px[0])
    trim = math.floor(min(slack, high-low-physical))
    if trim <= 0:
        return w
    edge = high if padding_high else low
    replacement = high-trim if padding_high else low+trim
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


def compose_raster_material(original, rows, read, scale, *, phase=None, common=None, native=None):
    """Recheck each original member on the full visible material interval."""
    if read is None:
        return original
    plan = raster_exterior_plan(original, rows, scale, phase=phase, common=common, native=native)
    if plan is None or plan != read.plan:
        raise ValueError("scanner exterior does not describe all original members and probes")
    if common is not None:
        from .direct_composition import measured_aperture_windows

        # The exterior pass owns only the short axis. Rebuild the ordinary
        # aperture obligations on the full original height, even when no
        # requested column proves removable or a different slot is trimmed.
        original = measured_aperture_windows(common, rows, original)
    if isinstance(plan, RegisteredMarginPlan):
        return registered_windows(original, rows, plan, read.profiles_hex)
    if isinstance(plan, EnclosingMarginPlan):
        trims = enclosing_trims(original, plan, read.profiles_hex)
        return registered_material_windows(original, rows, plan, trims)
    k = int(plan.width_axis == BoundaryAxis.Y)
    windows = list(original.windows)
    if isinstance(plan, AnchoredMarginPlan):
        for i, high, cut in anchored_limits(original, plan, read.profiles_hex):
            windows[i] = _remove_padding(windows[i], rows[i], plan, cut, phase.anchored_witness_ranges[i], high)
        return original.from_windows(original.inferred_cycle_px, tuple(windows))
    if isinstance(plan, OpticalMarginPlan):
        if plan.reused:
            from .measured_transport import measured_transport_windows
            parent = measured_transport_windows(native[1].placement, original, primary_rows=tuple(rows))
            windows = list(parent.windows)
        limits = optical_margin_limits(plan, read.optical, phase, native, rows)
    elif plan.padding_high is not None:
        for i, cut in _trim_depths(original, read):
            witnesses = (phase.native_witness_ranges[i] if common is None
                         else _global_witnesses(common, rows[i], plan, i))
            if witnesses is not None:
                windows[i] = _remove_padding(windows[i], rows[i], plan, cut, witnesses, plan.padding_high)
        return original.from_windows(original.inferred_cycle_px, tuple(windows))
    else:
        limits = ((i, -.5, plan.height-.5-cut) if read.high else (i, cut-.5, plan.height-.5)
                  for i, cut in _trim_depths(original, read))
    for i, low, high in limits:
        w, row = windows[i], rows[i]
        paired = isinstance(plan, OpticalMarginPlan)
        if high-low < w.fixed_size.frame_height_px or w.measured_transport is not None and not paired:
            continue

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
            paired_rail_trim_px=(int(low+.5), int(plan.height-.5-high)) if paired else None,
            requested_source_footprint=requested, required_source_footprint=requested, saturation_facts=(),
            joint_spans_px=(w.joint_spans_px[0], high-low), coverage=budget(row),
            member_budgets=tuple(budget(m) for m in _members(row)))
        if paired and trial.expected_dimensions(0., w.fixed_size.raster_target(plan.length)) != trial.joint_spans_px:
            raise ValueError("paired exterior did not preserve the original width")
        if trial.supported:
            windows[i] = trial
    if isinstance(plan, OpticalMarginPlan) and plan.reused:
        from .native_compartment_output import _optical_windows_clear
        proof = native[1]
        if not _optical_windows_clear(windows, proof.optical_ordinal_protection.for_placement(proof.placement)):
            return parent
    return original.from_windows(original.inferred_cycle_px, tuple(windows))


def measure_raster_exterior(original, rows, lane, rgb, qualification, frame, complete, complete_live, *,
                            phase=None, common=None, native=None):
    plan = raster_exterior_plan(original, rows, lane.source_scan_geometry.scale_authority.height_axis_px_per_mm.maximum,
                                phase=phase, common=common, native=native)
    if plan is None:
        return None
    reserve = raster_exterior_reserve(plan, lane, qualification, frame,
        0 if complete is None else complete_live + complete.peak_temporary_bytes, common=common)
    if reserve is None:
        return None
    medians = native[0].rail_rgb_medians if isinstance(plan, OpticalMarginPlan) and plan.reused else None
    masks = registered_masks(lane, native[1], plan) if isinstance(plan, RegisteredMarginPlan) else None
    return read_raster_exterior(rgb, reserve, original_medians=medians, original_masks=masks)


def raster_exterior_reserve(plan, lane, qualification, frame, complete_peak, *, common=None):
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
    shared = isinstance(plan, EnclosingMarginPlan) or (
        isinstance(plan, RasterExteriorPlan) and plan.common_trace_count > 0)
    if common is not None:
        from .template_global_common_size import global_common_retained_byte_bound

        if frame is not None or complete_peak or not shared:
            return None
        live += global_common_retained_byte_bound(common)
    elif shared:
        return None
    live = max(live, complete_peak)
    if plan.visits > visits or live + plan.temporary_bytes > limits.max_peak_temporary_bytes:
        return None
    return RasterExteriorRead(plan, visits, live, limits.max_peak_temporary_bytes)
