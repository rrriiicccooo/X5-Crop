"""Verify excess optical protection on the original, registered scanner rails."""

from dataclasses import dataclass, replace
import math

import numpy as np

from ...domain import Box, FiniteInterval
from ...geometry.convex import clip_convex_polygon_to_bounds
from .model import BoundaryAxis, NATIVE_CODE, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC
from .native_exterior_contrast import literal_return_limit, outward_stock_contact_tests
from .native_optical_exterior import (
    _original_prefix_lengths, _signed_cuts, connected_rail_ranges, replay_optical_signed_cuts,
)
from .native_photo_material_membership import _unpack
from .native_registered_end import RegisteredTurn, read_turn, registered_turn, turn_trims
from .native_scoped_optical_coverage import ConnectedOpticalRails, _unpack_connected_depths
from .output_model import OutputBoundaryUse, measured_output_coverage


# uint32 per column: literal prefix, original grouped veto, signed depth,
# first unresolved literal cut and a common attached contact (both or neither).
_FIELDS = 5


def primary_exterior_parent(proof, ordinal, stock, divider):
    """Use only the rail pair belonging to this placement's original coverage."""
    if ordinal is not None:
        return ordinal, proof
    if proof is None or not proof.optical_original_outputs:
        return None
    if proof.optical_attempt is not None:
        stock = proof.optical_attempt.protection
    elif not proof.guarded_optical_intervals:
        stock = None
    if stock is not None:
        if proof.guarded_optical_intervals and proof.guarded_optical_intervals != stock.photo_intervals:
            return None
        exterior = stock.exterior
        return ConnectedOpticalRails(exterior.plan, exterior.first_connected_cuts_hex), proof
    if divider is None or divider.connected_optical is None:
        return None
    read = divider.connected_optical
    if read.connected_rails is None or read.scan_end is not None:
        return None
    if proof.guarded_optical_intervals:
        if (read.whole_photo_coverage is None
                or read.whole_photo_coverage.intervals != proof.guarded_optical_intervals):
            return None
    elif (proof.scoped_optical_attempt is None or proof.scoped_optical_attempt.coverage is None
          or proof.scoped_optical_attempt.coverage.neighboring is not None):
        return None
    return read.connected_rails, proof


def registered_masks(lane, proof, plan):
    """Use the original masks when retained, otherwise the paid native medians."""
    rail = plan.rails.plan
    stock = (proof.optical_attempt.protection if proof.optical_attempt is not None
             else lane.optical_stock_topology if proof.guarded_optical_intervals else None)
    if stock is not None:
        return tuple(_unpack(data, (rows, rail.cell_count)) for data, rows in
                     zip(stock.exterior.signed_cut_masks_hex, rail.row_counts, strict=True))
    medians = lane.native_divider_ordinals.connected_optical.optical_median_blocks
    return tuple(replay_optical_signed_cuts(data, rail, rows)
                 for data, rows in zip(medians, rail.row_counts, strict=True))


@dataclass(frozen=True, slots=True)
class RegisteredMarginPlan:
    rails: ConnectedOpticalRails
    # One-based ordinal, expanded trace domain and two limiting exterior depths.
    requests: tuple[tuple[int, int, int, int, int], ...]
    trace_count: int
    # Signed difference of the two removable depths, in physical scan order.
    balance_px: tuple[int, ...]
    turns: tuple[RegisteredTurn, ...] = ()

    def __post_init__(self):
        rail = self.rails.plan
        if (not (self.requests or self.turns) or self.trace_count <= 0 or sum(rail.row_counts) >= self.height
                or len(self.balance_px) != len(self.requests)
                or any(type(x) is not int or abs(x) >= self.height for x in self.balance_px)
                or any(i < 1 or not 0 <= a < b <= rail.cell_count*rail.cell_stride or min(u, v) <= 0
                       or u+v >= self.height for i, a, b, u, v in self.requests)
                or any(i >= j for (i, *_), (j, *_) in zip(self.requests, self.requests[1:]))):
            raise ValueError("registered exterior lost its original rail domains")
        ids = [t.ordinal for t in self.turns]
        if (len(ids) > 2 or ids != sorted(set(ids)) or set(ids).intersection(i for i, *_ in self.requests)
                or len({t.high for t in self.turns}) != len(ids)
                or any(type(t.high) is not bool or t.ordinal < 1 or t.high != (t.ordinal > 1)
                       or any(type(v) is not int for v in (t.ordinal, t.first, t.past, t.correction))
                       or not 0 < abs(t.correction) < self.height
                       or not 0 <= t.first < t.past-1 < rail.cell_count
                       or not rail.kernels[2] <= b-a <= self.height
                       for t in self.turns for a, b in (t.open_range(rail),))):
            raise ValueError("registered turns require distinct terminal photo domains")

    @property
    def lane_id(self):
        return self.rails.plan.lane_id

    @property
    def width_axis(self):
        return self.rails.plan.width_axis

    @property
    def length(self):
        return self.rails.plan.source_trace_length

    @property
    def height(self):
        return self.rails.plan.source_normal_length

    @property
    def profile_hex_length(self):
        return (2*self.length*_FIELDS + sum(t.words(self.rails.plan) for t in self.turns))*8

    @property
    def visits(self):
        rail = self.rails.plan
        _, broad, gap = rail.kernels
        columns = sum(b-a for _, a, b, _, _ in self.requests)
        return (rail.rail_value_visit_bound + 64*self.trace_count + 512*self.length
                + 128*rail.cell_count*sum(rail.row_counts) + 16384*len(self.requests)
                + columns*(96*sum(rail.row_counts)+1024*(broad+2*gap+1))
                + 256*len(self.requests)*rail.cell_stride*sum(rail.row_counts)
                + sum(t.visits(rail) for t in self.turns))

    @property
    def temporary_bytes(self):
        rail = self.rails.plan
        return (rail.temporary_byte_bound + 768*self.length + 8192*len(self.requests)
                + 512*rail.cell_stride*sum(rail.row_counts) + 64*sum(t.words(rail) for t in self.turns))


def _span(points, k):
    return FiniteInterval(min(p[k] for p in points), max(p[k] for p in points))


def _raw_ranges(proof):
    from .native_composition_extent import _sources

    yield from (s.trace_position_intervals_px for s in _sources(proof.placement))
    other = proof.cross_context.competition.runner_up
    if other is not None:
        for edge in other.direct_bindings:
            for s in (edge, edge.native_continuity_constraint, edge.coarse_native_constraint):
                if s is not None:
                    yield s.trace_position_intervals_px


def _balance(current, earlier, connected, height, cells):
    """Use one paired observation per cell, never one vote per repeated column."""
    top, bottom = (c[cells].astype(np.int64) for c in connected)
    rail = float(np.median(top - bottom)) + height - 1 - 2 * current.center
    original = 2 * (earlier.center - current.center)
    if rail * original <= 0:
        return 0
    return math.trunc(math.copysign(min(abs(rail), abs(original)), rail))


def _trims(available, surplus, balance):
    """Keep the symmetric reduction and spend extra clearance only on the wider side."""
    both = min(*available, surplus // 2)
    trims = [both, both]
    side = int(balance < 0)
    trims[side] += min(abs(balance), available[side] - both, surplus - 2 * both)
    return tuple(trims)


def _additional_trims(initial, verified, surplus, balance):
    """New evidence on the opposite side must not undo an existing correction."""
    a, b = _trims(initial, surplus, balance)
    extra = verified[0]-a, verified[1]-b
    left, right = _trims(extra, surplus-a-b, balance-a+b)
    return a+left, b+right


def registered_margin_plan(composition, rows, native):
    """Only the added scanner envelope can change, after independent qualification."""
    rails, proof = native
    plan = rails.plan
    length, height = plan.source_trace_length, plan.source_normal_length
    gap = plan.kernels[2]
    k = int(plan.width_axis == BoundaryAxis.Y)
    extent = (length, height) if not k else (height, length)
    originals = proof.optical_original_outputs
    if (composition.inferred_cycle_px or proof.outputs != tuple(rows) or len(originals) != len(rows)
            or proof.placement.width_axis != plan.width_axis or proof.placement.lane_id != plan.lane_id
            or proof.placement.output_slot_count != len(rows) or proof.measured_optical_windows is not None
            or proof.optical_ordinal_protection is not None or sum(plan.row_counts) >= height
            or proof.placement.cross_fit.boundary_use != OutputBoundaryUse.APERTURE_PAIR):
        return None
    # Don't localize a peak just because it is distant. Keep the entire measured
    # interval from either explanation, even on the other end of the strip.
    lo, hi, count = math.inf, -math.inf, 0
    for group in _raw_ranges(proof):
        for r in group:
            lo, hi, count = min(lo, r.minimum-gap), max(hi, r.maximum+gap), count+1
    if not count:
        return None
    tilt = math.ceil(height*math.tan(math.radians(SPEC.maximum_measurable_line_angle_degrees)))+gap
    requests = []
    balances = []
    turns = []
    cuts = _unpack_connected_depths(rails)
    for i, (original, row, w) in enumerate(zip(originals, rows, composition.windows, strict=True), 1):
        if (row.geometry_id != w.geometry_id or row.geometry_id != original.geometry_id
                or row.envelope != original.envelope or row.lane_ordinal != i or w.lane_ordinal != i
                or row.sequence_direction != 1 or w.sequence_direction != 1 or row.width_axis != plan.width_axis
                or w.width_axis != plan.width_axis or row.lane_id != plan.lane_id or w.lane_id != plan.lane_id
                or original.source_extent != row.source_extent or row.source_extent != w.source_extent
                or (w.source_extent.width, w.source_extent.height) != extent
                or row.fixed_size != w.fixed_size or original.fixed_size != row.fixed_size
                or w.sampling_authority_box != row.sampling_authority_box
                or row.sampling_authority_box != Box(0, 0, *extent)
                or row.sampling_authority_box != original.sampling_authority_box
                or w.mandatory_source_footprint != row.mandatory_source_footprint
                or row.raster_axis_long_start_px is not None or original.native_compartment_protection is not None
                or w.guard.cross is not None or w.veto_position_basis or w.terminal_pair or w.saturation_facts
                or w.raster_source_footprint or w.field_source_footprint or w.prior_strip_normal_px
                or w.measured_transport or w.aperture_height or w.requested_source_footprint != w.required_source_footprint):
            return None
        current = _span(w.required_source_footprint, 1-k)
        if (current.width <= w.fixed_size.output_height_px or current != _span(w.mandatory_source_footprint, 1-k)
                or current.width > w.fixed_size.maximum_height_px
                or current.minimum <= -.5 or current.maximum >= height-.5):
            continue
        long = _span(w.required_source_footprint, k)
        a, b = math.ceil(long.minimum-.5)-tilt, math.floor(long.maximum+.5)+1+tilt
        mandatory = _span(original.mandatory_source_footprint + original.envelope.canonical_source_footprint
                          + original.envelope.feasible_source_footprint, 1-k)
        room = min(lo, mandatory.minimum)-current.minimum, current.maximum-max(hi, mandatory.maximum)
        surplus = math.floor(current.width-w.fixed_size.output_height_px)
        cells = slice(a//plan.cell_stride, (b-1)//plan.cell_stride+1)
        starts = (current.minimum+.5, height-.5-current.maximum)
        earlier = _span(original.mandatory_source_footprint, 1-k)
        if (not 0 <= a < b <= plan.cell_count*plan.cell_stride
                or any(c[cells].max() >= limit for c, limit in zip(cuts, plan.row_counts, strict=True))):
            if long.minimum > -.5 and long.maximum < length-.5 and w.guard.length is None:
                turn = registered_turn(plan, cuts, i, len(rows), a, b, current, earlier, room, surplus)
                if turn is not None:
                    turns.append(turn)
            continue
        # A subpixel limit is not a registered scanner cut. Retain that
        # edge verbatim without suppressing the opposite rail's own read.
        allowance = tuple(max(0, math.floor(min(space, int(c[cells].min())-gap-start, surplus)))
                          if float(start).is_integer() else 0
                          for c, start, space in zip(cuts, starts, room, strict=True))
        balance = _balance(current, earlier, cuts, height, cells)
        if any(_trims(allowance, surplus, balance)):
            requests.append((i, a, b, *(math.floor(n)+m+gap for n, m in zip(starts, allowance, strict=True))))
            balances.append(balance)
    if requests or turns:
        return RegisteredMarginPlan(rails, tuple(requests), count, tuple(balances), tuple(turns))
    return None


def _signed_depths(rgb, anchor, kernels, component):
    """The scalar literal prefix test, batched at a single registered depth."""
    short, broad, gap = kernels
    center = len(rgb)-anchor
    cuts, valid = outward_stock_contact_tests(rgb, short, broad, gap, cut_limits=(center-gap, center+gap))
    if not len(cuts):
        return np.zeros(rgb.shape[1], dtype=np.int32)
    last = np.where(valid, cuts[:, None], -1).max(axis=0)
    depths = np.where(last < 0, 0, np.minimum(anchor, len(rgb)-last-gap))
    # A literal contact can be displaced from the shallow lip. The same
    # connected component, not another nearby dark band, must reach it.
    missing = last < 0
    if missing.any() and component[anchor+gap+1:anchor+short+1].any():
        cuts, valid = outward_stock_contact_tests(rgb[:, missing], short, broad, gap,
            cut_limits=(center-short, center-gap-1))
        actual = len(rgb)-cuts
        if len(cuts):
            supported = valid & component[actual, None]
            depths[missing] = np.where(supported.any(axis=0), anchor, 0)
    return depths


def _first_unresolved(pixels, masks, connected, stride, gap):
    """Keep every earlier signed step unless the original rays turn back up.

    A return between two disjoint transition windows can veto an earlier
    shading response. It cannot certify the material or any removed column.
    """
    first = np.where(masks.any(axis=0), masks.argmax(axis=0), 0)
    offsets = np.arange(1, 4)*stride//4
    for cell in np.flatnonzero((first < connected) & (connected < len(masks))):
        end = int(connected[cell])
        start = int(first[cell])
        # Recheck the very same three rays as the signed scan. Each channel
        # must rise by more than one native code, on the same two windows.
        if end-start < 2*gap:
            continue
        original = pixels[start:end, cell*stride+offsets]
        median = np.median(original, axis=1).astype(np.int64)
        sums = np.zeros((len(median)+1, 3), dtype=np.int64)
        np.cumsum(median, axis=0, out=sums[1:])
        blocks = sums[gap:]-sums[:-gap]
        returns = np.flatnonzero(np.all(blocks[gap:]-blocks[:-gap] > gap*NATIVE_CODE, axis=1))
        if len(returns):
            after = start+int(returns[-1])+1
            first[cell] = after + int(masks[after:end+1, cell].argmax())
    return first


def _literal_cell(pixels, grouped, first, end, kernels, component):
    """Recheck one unresolved cell, without assigning any new photo edge."""
    short, broad, gap = kernels
    n = len(pixels)
    if not broad+gap <= first <= end-2*gap or end+gap >= n:
        return None
    cuts, valid = outward_stock_contact_tests(
        pixels[::-1], short, broad, gap, cut_limits=(n-end-gap, n-broad-gap))
    depths = n-cuts
    # Every column must have the same signed transition in the component
    # already connected to the measured stock. A nearby dark stripe is not it.
    common = depths[(depths >= end) & component[depths] & valid.all(axis=1)]
    if not len(common):
        return None

    # The median can mix different columns in each RGB channel. Keep every
    # earlier literal response, including those not seen on the median.
    # A response can only be refuted by a return on that very same ray.
    limit = literal_return_limit(pixels, end, gap, depths, valid)
    # An earlier grouped response that cannot be reproduced at its own
    # depth has no literal disproof. Missing data cannot move it inwards.
    veto = (depths >= first) & grouped[depths] & ~valid.any(axis=1)
    limit = int(depths[veto].min(initial=limit))
    if limit == first:
        return None
    # Match the ordinary per-column check at the registered cut, even
    # when a different depth confirmed the shared component above.
    near = depths >= end-gap
    signed = np.where(valid[near], depths[near, None], n).min(axis=0)-gap
    return limit, int(common.min()), signed


def _blocked_cells(needed, first, connected, stride, gap, cap):
    """One pass for overlapping requests. No favourable prefix on overflow."""
    depth = needed[:len(first)*stride].reshape(-1, stride).max(axis=1)
    cells = np.flatnonzero((first > 0) & (first < depth) & (first.astype(np.int64)+2*gap <= connected))
    return set(map(int, cells)) if len(cells) <= cap else set()


def read_registered_profiles(source, plan, masks=None):
    """Read only obstructing rays once, including their entire exterior suffix."""
    rail = plan.rails.plan
    stride = rail.cell_stride
    windows = tuple((a, b) for _, a, b, _, _ in plan.requests)
    table = np.zeros((2, plan.length, _FIELDS), dtype='<u4')
    pair = _unpack_connected_depths(plan.rails)
    observed = masks if masks is not None else tuple(_signed_cuts(rgb, rail, n)
        for rgb, n in zip((source, source[::-1]), rail.row_counts, strict=True))
    components = []
    joined = connected_rail_ranges(rail, observed, components=components)
    if joined is None or any(not np.array_equal(a, b) for a, b in zip(joined[1], pair, strict=True)):
        raise ValueError("registered margin lost its original optical rail pair")
    turns = {}
    for side, (wall, connected, n) in enumerate(zip(rail.rails, pair, rail.row_counts, strict=True)):
        needed = np.zeros(plan.length, dtype=np.int32)
        for _, a, b, top, bottom in plan.requests:
            np.maximum(needed[a:b], bottom if side else top, out=needed[a:b])
        pixels = source[::-1] if side else source
        first = _first_unresolved(pixels, observed[side], connected, stride, rail.kernels[2])
        for turn in plan.turns:
            if turn.side == side:
                turns[turn.ordinal] = read_turn(source, rail, turn, connected, first, components[side])
        blocked = _blocked_cells(needed, first, connected, stride, rail.kernels[2], len(plan.requests))
        original = _original_prefix_lengths(source, wall, rail.exterior_rgb_maximum, windows, bool(side))
        table[side, :, 0] = original
        for cell in np.flatnonzero(needed[:rail.cell_count*stride].reshape(-1, stride).any(axis=1)):
            start = int(cell)*stride
            region = slice(start, start+stride)
            depth = int(connected[cell])
            table[side, region, 1] = first[cell]
            if cell in blocked:
                result = _literal_cell(pixels[:n, region], observed[side][:, cell], int(first[cell]),
                                       depth, rail.kernels, components[side][:, cell])
                if result is not None:
                    limit, anchor, signed = result
                    table[side, region, 2] = signed
                    table[side, region, 3:] = limit, anchor
                    continue
            idx = start + np.flatnonzero((needed[region] > original[region]) & (original[region] < first[cell]))
            if len(idx):
                table[side, idx, 2] = _signed_depths(pixels[:n, idx][::-1], depth, rail.kernels,
                                                   components[side][:, cell])
    return table.tobytes().hex() + ''.join(turns[t.ordinal].hex() for t in plan.turns)


def _validate_literal_cells(plan, data, connected, side):
    rail = plan.rails.plan
    stride = rail.cell_stride
    broad, gap = rail.kernels[1:]
    used = np.flatnonzero(data[:, 3:].any(axis=1))
    if not len(used):
        return
    needed = np.zeros(plan.length, dtype=np.int32)
    for _, a, b, top, bottom in plan.requests:
        np.maximum(needed[a:b], bottom if side else top, out=needed[a:b])
    first = data[:rail.cell_count*stride:stride, 1]
    blocked = _blocked_cells(needed, first, connected, stride, gap, len(plan.requests))
    cells = set(map(int, used//stride))
    if not cells <= blocked or len(used) != len(cells)*stride:
        raise ValueError("literal review requires a complete, obstructing rail cell")
    for cell in cells:
        row = data[cell*stride:(cell+1)*stride]
        early, limit, anchor = map(int, row[0, [1, 3, 4]])
        end = int(connected[cell])
        if (min(early, limit) < broad+gap or early == limit or limit > end
                or not end <= anchor <= end+gap or anchor > rail.row_counts[side]-broad-gap
                or np.any(row[:, [1, 3, 4]] != (early, limit, anchor))
                or row[:, 2].min() < end-2*gap or row[:, 2].max() > anchor-gap):
            raise ValueError("literal review lost a signed ray or the common stock contact")


def registered_windows(original, rows, plan, encoded):
    rail = plan.rails.plan
    if len(encoded) != plan.profile_hex_length or encoded.strip('0123456789abcdef'):
        raise ValueError("registered exterior lost its literal profiles")
    words = np.frombuffer(bytes.fromhex(encoded), dtype='<u4')
    offset = 2*plan.length*_FIELDS
    table = words[:offset].reshape(2, plan.length, _FIELDS)
    gap = rail.kernels[2]
    k = int(plan.width_axis == BoundaryAxis.Y)
    windows = list(original.windows)
    cuts = _unpack_connected_depths(plan.rails)
    for side, connected in enumerate(cuts):
        _validate_literal_cells(plan, table[side], connected, side)
    trims = {}
    for turn in plan.turns:
        past = offset+turn.words(rail)
        prior = _span(windows[turn.ordinal-1].required_source_footprint, 1-k)
        trims[turn.ordinal] = turn_trims(rail, turn, cuts[turn.side], prior, words[offset:past])
        offset = past
    for (j, a, b, top, bottom), balance in zip(plan.requests, plan.balance_px, strict=True):
        w = windows[j-1]
        prior = _span(w.required_source_footprint, 1-k)
        initial, available = [], []
        for side, start, goal in ((0, prior.minimum+.5, top), (1, plan.height-.5-prior.maximum, bottom)):
            prefix, first, signed, literal, _ = table[side, a:b].T
            connected = cuts[side][np.arange(a, b)//rail.cell_stride]
            if (np.any(prefix > rail.rails[side].prefix_depth) or np.any(first > connected)
                    or np.any(signed > connected) or not first.all()):
                raise ValueError("literal scanner margin escaped its optical rail")
            clear = min(goal, int(np.minimum(np.where(literal, literal, first), np.maximum(prefix, signed)).min()))
            # A newly discovered earlier cut applies to both steps.
            initial.append(max(0, math.floor(min(clear, int(first.min()))-start-gap)))
            available.append(max(0, math.floor(clear-start-gap)))
        trims[j] = _additional_trims(
            initial, available, math.floor(prior.width-w.fixed_size.output_height_px), balance)
    for j, (top_trim, bottom_trim) in trims.items():
        if not (top_trim or bottom_trim):
            continue
        row, w = rows[j-1], windows[j-1]
        prior = _span(w.required_source_footprint, 1-k)
        low, high = prior.minimum+top_trim, prior.maximum-bottom_trim
        long = _span(w.mandatory_source_footprint, k)
        bounds = (long.minimum, low, long.maximum, high) if not k else (low, long.minimum, high, long.maximum)
        material = clip_convex_polygon_to_bounds(w.mandatory_source_footprint, bounds)
        requested = tuple(tuple(t if axis == k else low if t == prior.minimum else high
                                for axis, t in enumerate(point)) for point in w.required_source_footprint)
        budget = measured_output_coverage(row, requested, material)
        trial = replace(w, mandatory_source_footprint=material, requested_source_footprint=requested,
                        field_source_footprint=w.mandatory_source_footprint, prior_strip_normal_px=prior,
                        joint_spans_px=(w.joint_spans_px[0], high-low), required_source_footprint=requested,
                        coverage=budget, member_budgets=(budget,))
        target = w.fixed_size.raster_target(plan.length)
        if trial.supported and trial.expected_dimensions(0., target) == trial.joint_spans_px:
            windows[j-1] = trial
    return original.from_windows(0., tuple(windows))
