"""Measure complete photo compartments on a film strip with variable scan exterior."""

from dataclasses import dataclass, replace
from itertools import groupby

import numpy as np
from scipy.ndimage import label

from ...domain import Box, FiniteInterval, ObservationId
from .model import BoundaryAxis, NATIVE_CODE, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC
from .native_aperture_raster import _scene_cells
from .native_compartment_work import NativeCompartmentStage, NativeCompartmentWork
from .native_contact_separator import (
    _both_rails_reach_exterior, _complete_stock_core, _observe_stock_color,
    observed_stock_rail_contacts, reserve_spectral_contact_core, spectral_contact_core_preflight,
)
from .native_contact_separator_model import NativeContactExteriorAnchor, NativeOpticalRailSide
from .native_material_compartments import (
    NativeMaterialPartition, observe_material_partition, observe_material_side_bridge,
)
from .native_material_direct_rails import GuardedRasterColorRead
from .native_optical_exterior import (
    OpticalExteriorObservation, OpticalExteriorPlan, _original_prefix_lengths, _signed_cuts, _trace_window,
    connected_rail_ranges, optical_frame_protection,
)
from .native_optical_stock_origin import OpticalStockOriginRead, anchored_stock_origin_wall, observe_optical_stock_origin
from .native_optical_terminal_collar import OpticalTerminalCollarRead, measure_optical_terminal_collar
from .native_photo_material_membership import _pack
from .native_stock_partition import _stock_interval_registration, stock_divider_core_interval


@dataclass(frozen=True, slots=True)
class OpticalStockCorePlan:
    source_shape: tuple[int, int]
    core_interval: tuple[int, int]
    original_trace_positions: tuple[int, ...]
    short_kernel: int
    exterior_kernels: tuple[int, int, int]


@dataclass(frozen=True, slots=True)
class OpticalStockCoreRead:
    original_rail_rgb_hex: str
    core_stock_color: GuardedRasterColorRead


@dataclass(slots=True)
class _OpticalWall:
    first: int
    material: np.ndarray
    support: FiniteInterval
    sides: tuple[NativeOpticalRailSide, NativeOpticalRailSide]
    exact_anchor: NativeContactExteriorAnchor | None = None
    original_stock_columns: tuple[int, int] = (0, 0)


@dataclass(frozen=True, slots=True)
class NativeOpticalCompartmentProtection:
    source_id: str
    lane_id: str
    query_id: str
    donor_band_id: ObservationId
    stock_medians_hex: str
    stock_reads: tuple[tuple[OpticalStockCoreRead, ...], ...]
    optical_median_blocks: tuple[tuple[str, ...], tuple[str, ...]]
    terminal_column_rgb_hex: tuple[str, str]
    original_scene_colors: tuple[tuple[Box, ObservationId, tuple[float, float, float]], ...]
    partition: NativeMaterialPartition
    exterior: OpticalExteriorObservation
    exterior_prefix_masks: tuple[tuple[str, ...], tuple[str, ...]]
    photo_intervals: tuple[tuple[FiniteInterval, FiniteInterval], ...]
    stock_origin: OpticalStockOriginRead | None = None
    terminal_collar: OpticalTerminalCollarRead | None = None
    topology: "OpticalStockTopology | None" = None

    def __post_init__(self):
        plan = self.exterior.plan
        if (not self.query_id or (self.source_id, self.lane_id, self.donor_band_id)
                != (plan.source_id, plan.lane_id, plan.contact_id)
                or self.stock_origin is not None and self.stock_origin.plan.band_id != self.donor_band_id
                or self.topology is not None and (self.stock_origin != self.topology.origins.origin
                    or self.terminal_collar is not None
                    or self.topology.columns.normal_intervals != tuple(normal for _, normal in self.photo_intervals))
                or len(self.partition.compartments) != len(self.photo_intervals)
                or len(self.stock_reads) < len(self.photo_intervals) - 1
                or any(not 1 <= len(reads) <= 3 for reads in self.stock_reads)
                or tuple(_trace_window(long) for long, _ in self.photo_intervals) != plan.protected_trace_windows
                or any(len(item.intersected_ordinals) > 1 for item in self.partition.unassigned)):
            raise ValueError("optical photo protection lost its complete original source or compartments")


@dataclass(frozen=True, slots=True)
class OpticalCompartmentAttempt:
    work: NativeCompartmentWork
    protection: NativeOpticalCompartmentProtection | None

    def __post_init__(self):
        proof = self.protection
        if (proof is None) != (self.work.retained_bytes == 0) or proof is not None and (
                self.work.source_id != proof.source_id or self.work.lane_id != proof.lane_id):
            raise ValueError("optical compartment protection changed its source work")


def optical_compartment_kernels(query):
    scale = query.trace_axis_scale_px_per_mm.maximum
    local = SPEC.local_window_px(scale)
    return local, SPEC.broad_material_window_px(scale), SPEC.transition_gap_px(scale)


def reserve_optical_compartment_plan(query, count, work):
    work_bound = 4096 + 256 * (count + len(query.trace_positions_px))
    return work.reserve(NativeCompartmentStage.STOCK_OPTICAL_PLAN, work_bound, work_bound)


def optical_stock_core_plans(query, shape, span, kernels):
    short = SPEC.transition_gap_px(query.boundary_axis_scale_px_per_mm.maximum)
    center = stock_divider_core_interval(query, span)
    width = center[1] - center[0]
    first, past = span
    intervals = dict.fromkeys((center, (first, first + width), (past - width, past)))
    return tuple(OpticalStockCorePlan(shape, interval, query.trace_positions_px, short, kernels)
                 for interval in intervals)


def _bridge_column(rgb, stock, side, upper, kernels):
    local, broad, gap = kernels
    material = np.flatnonzero(stock)
    if not material.size:
        return None
    edge = int(material[0])
    exterior = np.all((rgb >= side.outward_rgb_minimum) & (rgb <= upper), axis=1)
    outside_end = int(np.argmin(exterior))
    if not 0 < outside_end <= edge:
        return None
    if outside_end == edge:
        return edge
    near, far = side.outer_depths
    bridge = observe_material_side_bridge(
        rgb, np.arange(len(exterior)) < outside_end, stock,
        FiniteInterval(near - 2 * gap, far + 2 * gap), short_kernel=local, long_kernel=broad,
    )
    return edge if bridge is not None else None


def _opaque_contact(raw, material, side, cuts, maximum, kernels):
    """Bind a literal opaque strip to one signed exterior cut and the original stock."""
    local, broad, gap = kernels
    present = np.flatnonzero(material)
    if not present.size:
        return None
    edge = int(present[0])
    exterior = np.all((raw >= side.outward_rgb_minimum) & (raw <= maximum), axis=1)
    end = int(np.argmin(exterior))
    if not 0 < end < edge or edge - end > local:
        return None
    zero = np.flatnonzero(~raw[end:edge].any(axis=1))
    if len(zero) < gap or int(zero[-1] - zero[0]) + 1 != len(zero):
        return None
    first, past = end + int(zero[0]), end + int(zero[-1]) + 1
    if (first not in cuts or first <= end or past >= edge
            or not np.any((raw[first - 1] > NATIVE_CODE) & (raw[past] > NATIVE_CODE))
            or np.any(raw[past:edge].max(axis=0).astype(np.int32) + NATIVE_CODE >= side.outward_rgb_minimum)):
        return None
    # The outer cut stays where the original flanks put it. The measured
    # inner endpoint supplies a second contact, never an extra stock pixel.
    bridge = observe_material_side_bridge(
        raw, np.arange(len(raw)) < end, material, FiniteInterval(int(min(cuts)) - 2 * gap, past + 2 * gap),
        short_kernel=local, long_kernel=broad)
    return None if bridge is None else (first, past, edge)


def _opaque_contact_run(plan, rgb, stock, sides, maximum, rows, contacts, work):
    """Require the same literal band along a complete run; the other side closes normally."""
    sites = len(rows) * rgb.shape[1]
    visits, temporary = 4096 + 512 * sites, 16384 + 128 * sites
    if (visits > work.remaining_visits or temporary > work.remaining_bytes
            or not work.reserve(NativeCompartmentStage.STOCK_OPTICAL_BRIDGE_RECHECK, visits, temporary)):
        return ()
    depths = {row: pair for row, _, _, pair in contacts if row in rows}
    for index, step in enumerate((1, -1)):
        run = []
        previous = None
        for row in rows:
            raw, material = rgb[row, ::step], stock[row, ::step]
            measured = _opaque_contact(raw, material, sides[index], depths[row][index],
                                       maximum, plan.exterior_kernels)
            if measured is None or measured[:2] != previous:
                run.clear()
            if measured is None:
                continue
            previous = measured[:2]
            other = _bridge_column(raw[::-1], material[::-1], sides[1-index], maximum, plan.exterior_kernels)
            if other is None:
                run.clear()
                continue
            before, after = (measured[2], other)[::step]
            run.append((row, before, after))
            if len(run) == plan.short_kernel:
                return tuple(run)
    return ()


def _ridge_contact(raw, component, classified, side, maximum, kernels):
    """Two directly observed pieces of stock separated by one thin, spectrally distinct line."""
    _, _, gap = kernels
    # Keep the original two-scale optical bridge to the outer piece. No
    # original image pixel gets a stock label from this side test.
    start = _bridge_column(raw, classified, side, maximum, kernels)
    if start is None:
        return None
    inside = np.flatnonzero(component)
    if not inside.size:
        return None
    end = int(inside[0])
    if not gap < end-start <= kernels[0] or end+gap > len(raw) or not component[end:end+gap].all():
        return None
    missing = np.flatnonzero(~classified[start:end])
    if (not 0 < len(missing) <= gap or int(missing[0]) < gap
            or int(missing[0])+len(missing) != end-start):
        return None
    first = start + int(missing[0])
    return _ridge_channels(raw, first, end, gap, side)


def _ridge_channels(raw, first, end, gap, side):
    band = raw[first:end].astype(np.int32)
    # Every original ridge pixel is below the scanner and above every
    # sample on both stock flanks in the same channel.
    if np.any(band + NATIVE_CODE >= side.outward_rgb_minimum):
        return None
    high = np.maximum(raw[first-gap:first].max(axis=0), raw[end:end+gap].max(axis=0)).astype(np.int32)
    channels = tuple(int(c) for c in np.flatnonzero(band.min(axis=0) > high + NATIVE_CODE))
    return (first, end, channels) if channels else None


def _ridge_depths(stock, rows, kernels, work):
    # The same original component is tested from each end. A valid ridge
    # starts before its first stock pixel. A bridge can read at most one
    # broad flank beyond that pixel. Empty rays cannot supply either test.
    sites = len(rows)*stock.shape[1]
    if not rows or not work.reserve(NativeCompartmentStage.STOCK_OPTICAL_BRIDGE_RECHECK,
                                    4096+8*sites, 8192+4*sites+64*len(rows)):
        return ()
    extent = stock[rows.start:rows.stop]
    return tuple(min(stock.shape[1], int(extent[:, ::step].argmax(axis=1).max())+max(kernels)+1)
                 for step in (1, -1))


def _ridge_run(plan, rgb, stock, classified, sides, maximum, rows, work):
    """Require a continuous same-channel ridge at one scanner rail and ordinary contact at the other."""
    depths = _ridge_depths(stock, rows, plan.exterior_kernels, work)
    if not depths:
        return ()
    sites = len(rows)*sum(depths)
    visits, temporary = 8192 + 512*sites, 16384 + 128*sites
    if not work.reserve(NativeCompartmentStage.STOCK_OPTICAL_BRIDGE_RECHECK, visits, temporary):
        return ()
    for index, step in enumerate((1, -1)):
        runs = [[], [], []]
        confirmed = None
        for row in rows:
            raw, material = rgb[row, ::step], stock[row, ::step]
            near, far = depths[::step]
            ridge = _ridge_contact(raw[:near], material[:near], classified[row, ::step][:near],
                                   sides[index], maximum, plan.exterior_kernels)
            other = None if ridge is None else _bridge_column(raw[::-1][:far], material[::-1][:far],
                                                              sides[1-index], maximum, plan.exterior_kernels)
            if confirmed is not None:
                # The first complete kernel fixes the side and channel.
                # Keep measuring that same connected ridge until its first
                # break. An unvisited column would otherwise be open film.
                run = runs[confirmed]
                if (other is None or confirmed not in ridge[2]
                        or max(run[-1][1], ridge[0]) >= min(run[-1][2], ridge[1])):
                    break
                run.append((row, ridge[0], ridge[1], other))
                continue
            for channel, run in enumerate(runs):
                if other is None or channel not in ridge[2]:
                    run.clear()
                    continue
                first, end, _ = ridge
                if run and max(run[-1][1], first) >= min(run[-1][2], end):
                    run.clear()
                run.append((row, first, end, other))
                if len(run) >= plan.short_kernel:
                    confirmed = channel
                    break
        if confirmed is not None:
            return tuple((r, inner, far) if not index else (r, far, inner)
                         for r, _, inner, far in runs[confirmed])
    return ()


def _component_ridge(plan, rgb, stock, classified, sides, maximum, rows, work):
    """Keep actual stock paths around holes on the exterior side of a thin optical ridge."""
    visits, temporary = 8192 + 768*stock.size, 16384 + 128*stock.size
    if (visits > work.remaining_visits or temporary > work.remaining_bytes
            or not work.reserve(NativeCompartmentStage.STOCK_OPTICAL_BRIDGE_RECHECK, visits, temporary)):
        return None
    roots, _ = label(classified)
    local, _, gap = plan.exterior_kernels
    for index, step in enumerate((1, -1)):
        limit = (plan.original_trace_positions[0] if not index else
                 stock.shape[1]-1-plan.original_trace_positions[-1])
        oriented = roots[:, ::step]
        # Demand a unique outer component through the entire measured strip.
        # A disconnected speck on the same ray cannot supply a flank.
        candidates = (set(oriented[0, :limit]) & set(oriented[-1, :limit])) - set(oriented[:, limit]) - {0}
        if len(candidates) != 1:
            continue
        outer = oriented == candidates.pop()
        starts = outer.argmax(axis=1)
        ends = stock.shape[1] - outer[:, ::-1].argmax(axis=1)
        inner = stock[:, ::step]
        runs = [[], [], []]
        for row in rows:
            raw = rgb[row, ::step]
            a, b, c = int(starts[row]), int(ends[row]), int(inner[row].argmax())
            ridge = other = None
            if (a+gap <= b < c <= min(a+local, len(raw)-gap) and c-b <= gap
                    and not classified[row, ::step][b:c].any()):
                ridge = _ridge_channels(raw, b, c, gap, sides[index])
            if (ridge is not None and _bridge_column(raw, outer[row], sides[index], maximum,
                                                      plan.exterior_kernels) is not None):
                other = _bridge_column(raw[::-1], inner[row, ::-1], sides[1-index], maximum, plan.exterior_kernels)
            for channel, run in enumerate(runs):
                if other is None or channel not in ridge[2]:
                    run.clear()
                    continue
                if run and max(run[-1][2], b) >= min(run[-1][3], c):
                    run.clear()
                run.append((row, a, b, c, other))
                if len(run) == plan.short_kernel:
                    # One transition guard on either side. Verify every
                    # endpoint in this neighborhood without filling holes.
                    lo = max(0, run[0][0]-plan.short_kernel)
                    hi = min(len(stock), row+1+plan.short_kernel)
                    connected, _ = label(outer[lo:hi])
                    root = connected[row-lo, a]
                    if root and all(connected[r-lo, x] == connected[r-lo, y-1] == root
                                    and inner[lo:hi, z:z+gap].any(axis=0).all() for r, x, y, z, _ in run):
                        mask = stock.copy()
                        view = mask[:, ::step]
                        view[lo:hi] |= connected == root
                        for r, x, y, z, far in run:
                            view[r, :x] = True
                            view[r, y:z] = True
                            view[r, stock.shape[1]-far:] = True
                        before, after = (max(r[3] for r in run), max(r[4] for r in run))[::step]
                        return mask, run[0][0], row, before, stock.shape[1]-after
                    # Rechecking overlapping windows would defeat the work bound.
                    return None
    return None


def optical_stock_wall(plan, rgb, classified, work, *, include_exact_rails=False, full_stock_out=None,
                       retain_connected_contacts=False, original_ray_windows=(), ordinal_raster_contact=False,
                       require_complete_ray_windows=False, recheck_optical_contacts=False, paired_ridge=False,
                       component_ridge=False):
    sites = classified.size
    original_ray_sites = sum(max(0, min(past, plan.core_interval[1]) - max(first, plan.core_interval[0]))
                             for _, first, past in original_ray_windows)
    if not work.reserve(NativeCompartmentStage.STOCK_OPTICAL_BRIDGE,
                        4096 + 320 * sites + 4 * original_ray_sites + 16 * len(original_ray_windows),
                        8192 + 72 * sites, retain=sites):
        return None
    stock = _complete_stock_core(plan, classified)
    if stock is None:
        return None
    # Test the original stock component before extending the partition into
    # the independently measured exterior at its two scanner contacts.
    start, stop = plan.core_interval
    for trace, first, past in original_ray_windows:
        left, right = max(start, first), min(stop, past)
        if (left >= right or not 0 <= trace < stock.shape[1]
                or not stock[left - start:right - start, trace].any()):
            return None
        if require_complete_ray_windows and ((left, right) != (first, past)
                or not stock[left - start:right - start, trace].all()):
            return None
    contacts = (observed_stock_rail_contacts(plan, rgb, stock, retain_depths=True)
                if retain_connected_contacts else None)
    witness = _both_rails_reach_exterior(
        plan, rgb, stock, include_optical_limits=include_exact_rails, observed_contacts=contacts)
    if witness is None or not witness[2]:
        # Reuse the paid component only if it spans both scan edges without
        # extension. This does not imply that either optical rail was found.
        if full_stock_out is not None and stock[:, 0].all() and stock[:, -1].all():
            full_stock_out.append(stock)
            if not ordinal_raster_contact:
                return None
        if ordinal_raster_contact:
            from .native_raster_divider_contact import measure_raster_divider
            raster = measure_raster_divider(plan, rgb, stock, work)
            if raster is not None:
                return raster
        elif not recheck_optical_contacts:
            return None
        # A wider search is only a measurement schedule. Require exactly the
        # same exterior, two signed flanks and every intervening RGB response
        # as for the first attempt. Do not infer a rail at a clipped edge.
        visits, temporary = 4096 + 512 * sites, 16384 + 128 * sites
        if (visits > work.remaining_visits or temporary > work.remaining_bytes
                or not work.reserve(NativeCompartmentStage.STOCK_OPTICAL_BRIDGE_RECHECK, visits, temporary)):
            return None
        contacts = observed_stock_rail_contacts(plan, rgb, stock, retain_depths=True, check_bridge=True)
        witness = _both_rails_reach_exterior(plan, rgb, stock, include_optical_limits=include_exact_rails,
                                            observed_contacts=contacts)
        if witness is None or not witness[2]:
            return None
    extent, exact_anchor, sides = witness
    maximum = tuple(min(65535, max(codes) + NATIVE_CODE)
                    for codes in zip(*(side.outward_rgb_maximum for side in sides), strict=True))
    first = plan.core_interval[0]
    patched = stock.copy()
    closed = []
    original_low, original_high = 0, stock.shape[1]
    rows = range(round(extent.minimum + .5) - first, round(extent.maximum + .5) - first)
    def attach(row):
        nonlocal original_low, original_high
        raw = rgb[row]
        material = stock[row]
        before = _bridge_column(raw, material, sides[0], maximum, plan.exterior_kernels)
        after = _bridge_column(raw[::-1], material[::-1], sides[1], maximum, plan.exterior_kernels)
        if before is not None and after is not None:
            patched[row, :before] = True
            patched[row, len(raw) - after:] = True
            original_low = max(original_low, before)
            original_high = min(original_high, len(raw) - after)
            return True
        return False

    for row in rows:
        if attach(row):
            closed.append(row)
    for _, group in groupby(enumerate(closed), key=lambda entry: entry[1] - entry[0]):
        joined = tuple(row for _, row in group)
        if len(joined) >= plan.short_kernel:
            if contacts is not None:
                gap = plan.exterior_kernels[2]
                for row, _, _, depths in contacts:
                    if row not in rows and all(
                            np.any((positions >= side.outer_depths[0] - gap)
                                   & (positions <= side.outer_depths[1] + gap))
                            for positions, side in zip(depths, sides, strict=True)):
                        attach(row)
            return _OpticalWall(first, patched, FiniteInterval(first + joined[0] - .5, first + joined[-1] + .5),
                                sides, exact_anchor, (original_low, original_high))
    if component_ridge and require_complete_ray_windows and recheck_optical_contacts and contacts is not None:
        bridge = _component_ridge(plan, rgb, stock, classified, sides, maximum, rows, work)
        if bridge is not None:
            mask, a, b, lo, hi = bridge
            return _OpticalWall(first, mask, FiniteInterval(first+a-.5, first+b+.5), sides, exact_anchor, (lo, hi))
    if require_complete_ray_windows and ordinal_raster_contact and contacts is not None:
        band = (_ridge_run(plan, rgb, stock, classified, sides, maximum, rows, work) if paired_ridge
                else _opaque_contact_run(plan, rgb, stock, sides, maximum, rows, contacts, work))
        if band:
            for row, before, after in band:
                patched[row, :before] = True
                patched[row, stock.shape[1] - after:] = True
                original_low = max(original_low, before)
                original_high = min(original_high, stock.shape[1] - after)
            return _OpticalWall(first, patched, FiniteInterval(first + band[0][0] - .5, first + band[-1][0] + .5),
                                sides, exact_anchor, (original_low, original_high))
    return None


def optical_compartment_rail_plan(shape, axis, source_id, lane_id, donor_band_id, walls, kernels):
    length, normal = shape
    contact = walls[0]
    required = FiniteInterval(contact.support.center, walls[-1].support.center)
    return OpticalExteriorPlan(source_id, lane_id, axis, donor_band_id, normal, length, contact.support,
                               required, (), kernels, contact.sides,
                               2 * (max(side.outer_depths[1] for side in contact.sides)
                                    + 2 * (kernels[1] + kernels[2])))


def reserve_optical_compartment_rails(plan, work):
    retained = 8192 + sum(13 * rows * plan.cell_count + 8 * plan.cell_count for rows in plan.row_counts)
    return work.reserve(NativeCompartmentStage.STOCK_OPTICAL_RAILS,
                        plan.rail_value_visit_bound, plan.temporary_byte_bound + retained, retain=retained)


def optical_compartment_rail_connections(plan, walls, masks):
    anchors = tuple((wall.support, wall.sides) for wall in walls[1:])
    connected = connected_rail_ranges(plan, masks, additional_anchors=anchors)
    if connected is None:
        return None
    (first, past), cuts = connected
    return (first * plan.cell_stride, (past + 1) * plan.cell_stride), cuts


def reserve_optical_compartment_terminals(plan, contacts, work):
    first, past = contacts
    columns = first + plan.source_trace_length - past
    if not first or past >= plan.source_trace_length or columns > plan.maximum_terminal_columns:
        return False
    retained = 4096 + 24 * columns
    return work.reserve(NativeCompartmentStage.STOCK_OPTICAL_TERMINALS,
                        columns * plan.terminal_value_visit_rate, 32768 + 64 * columns, retain=retained)


def optical_terminal_columns(pixels, contacts):
    first, past = contacts
    windows = (pixels[:, :first], pixels[:, past:])
    return tuple(np.stack((block.min(axis=0), block.max(axis=0)), axis=1).astype("<u2").tobytes().hex()
                 for block in windows)


def optical_terminal_limits(plan, contacts, codes):
    first, past = contacts
    minimum = tuple(min(values) for values in zip(*(side.outward_rgb_minimum for side in plan.rails), strict=True))
    maximum = plan.exterior_rgb_maximum
    width = plan.source_trace_length
    runs, ranges = [], []
    for size, reverse, encoded in zip((first, width - past), (False, True), codes, strict=True):
        if len(encoded) != size * 24 or encoded.strip('0123456789abcdef'):
            return None
        colors = np.frombuffer(bytes.fromhex(encoded), dtype="<u2").reshape(size, 2, 3)
        if np.any(colors[:, 0] > colors[:, 1]):
            return None
        if reverse:
            colors = colors[::-1]
        exterior = np.all((colors[:, 0] >= minimum) & (colors[:, 1] <= maximum), axis=1)
        run = size if exterior.all() else int(exterior.argmin())
        if run < plan.kernels[0] or size - run >= plan.cell_stride:
            return None
        runs.append(run)
        ranges.append((tuple(map(int, colors[:run, 0].min(axis=0))),
                       tuple(map(int, colors[:run, 1].max(axis=0)))))
    return (runs[0], width - runs[1]), tuple(ranges)


def optical_compartment_intervals(plan, partition, limits):
    first, past = limits
    spans = tuple(FiniteInterval(max(first - .5, part.source_normal_extent_px.minimum),
                                 min(past - .5, part.source_normal_extent_px.maximum))
                  for part in partition.compartments)
    return replace(plan, protected_trace_windows=tuple(map(_trace_window, spans))), spans


def reserve_optical_compartment_prefixes(plan, work):
    visits = plan.rail_value_visit_bound - replace(plan, protected_trace_windows=()).rail_value_visit_bound
    width = sum(past - first for first, past in plan.protected_trace_windows)
    sites = width * sum(side.prefix_depth for side in plan.rails)
    retained = 8192 + 16 * plan.source_trace_length + (sites + 3) // 4 + 4096 * len(plan.protected_trace_windows)
    return work.reserve(NativeCompartmentStage.STOCK_OPTICAL_PREFIX,
                        visits + 2 * sites + 512 * len(plan.protected_trace_windows),
                        plan.temporary_byte_bound + retained, retain=retained)


def measured_compartment_normal_intervals(exterior, spans):
    guard = exterior.plan.kernels[2]
    bounds = tuple(optical_frame_protection(exterior, span, guard) for span in spans)
    if any(item is None for item in bounds):
        return None
    return tuple((span, item.protected_normal_interval_px) for span, item in zip(spans, bounds, strict=True))


def observe_optical_stock_walls(source, query, reference, count, kernels, work, *, stock_origin=None):
    narrow = 2 * SPEC.transition_gap_px(query.boundary_axis_scale_px_per_mm.maximum)
    seed = _stock_interval_registration(source, query, reference, work, minimum_length=narrow)
    if seed is None:
        return None
    candidates, median_codes = seed
    if not count - 1 <= len(candidates) <= 2 * count:
        return None
    planes = np.asarray(reference.planes)
    reads, walls = [], []
    donor_wall_closed = stock_origin is None
    for span in candidates:
        band_reads = []
        for core_plan in optical_stock_core_plans(query, source.shape[:2], span, kernels):
            if not spectral_contact_core_preflight(core_plan, planes, work):
                return None
            held = reserve_spectral_contact_core(core_plan, work)
            low, high = core_plan.core_interval
            original = source[low:high]
            classified, saved = _observe_stock_color(original, planes, work, held)
            if classified is None:
                return None
            band_reads.append(OpticalStockCoreRead(np.asarray(original, dtype="<u2").tobytes().hex(), saved))
            wall = optical_stock_wall(core_plan, original, classified, work)
            if work.exhausted:
                return None
            if wall is not None:
                walls.append(wall)
                if not donor_wall_closed:
                    donor_wall_closed = anchored_stock_origin_wall(stock_origin, span, core_plan.core_interval)
                break
        reads.append(tuple(band_reads))
    return (median_codes, tuple(reads), walls) if donor_wall_closed else None


def measure_optical_compartments(field, query, occupancy, reference, donor_band_id, count, work, *,
                                 polarity=None, bands=(), topology_phase=None):
    def finish(protection=None):
        receipt = work.work(0 if protection is None else work.retained_bytes)
        return None if receipt is None else OpticalCompartmentAttempt(receipt, protection)

    axis = query.boundary_axis
    rgb = field.source_rgb if axis == BoundaryAxis.X else field.source_rgb.transpose(1, 0, 2)
    source = rgb.transpose(1, 0, 2)
    kernels = optical_compartment_kernels(query)
    if (count < 2 or rgb.dtype != np.uint16 or not 0 < kernels[2] < kernels[0] < kernels[1]
            or occupancy.lane_id != query.lane_id):
        return None
    if not reserve_optical_compartment_plan(query, count, work):
        return None
    stock_origin = origins = front = None
    if topology_phase is not None:
        from .native_optical_stock_origin import measure_signed_stock_origins
        if reference is not None or donor_band_id is not None:
            raise ValueError("optical adjacency cannot borrow a stock donor")
        origins = measure_signed_stock_origins(rgb, query, polarity, bands, work)
        if origins is None or origins.origin is None:
            return finish()
        stock_origin = reference = origins.origin
        donor_band_id = reference.plan.band_id
    elif reference is None:
        stock_origin = observe_optical_stock_origin(rgb, query, polarity, bands, work)
        if stock_origin is None:
            return finish()
        reference, donor_band_id = stock_origin, stock_origin.plan.band_id
    if not reference.planes:
        return finish()
    measured = observe_optical_stock_walls(source, query, reference, count, kernels, work, stock_origin=stock_origin)
    if measured is None:
        return finish()
    median_codes, reads, walls = measured
    if not count - 1 <= len(walls) <= count:
        return finish()
    plan = optical_compartment_rail_plan(source.shape[:2], axis, field.source_id, query.lane_id,
                                       donor_band_id, walls, kernels)
    if not reserve_optical_compartment_rails(plan, work):
        return finish()
    medians = ([], [])
    masks = tuple(_signed_cuts(side, plan, rows, observed_medians=original)
                  for side, rows, original in zip((rgb, rgb[::-1]), plan.row_counts, medians, strict=True))
    rails = optical_compartment_rail_connections(plan, walls, masks)
    if rails is None or not reserve_optical_compartment_terminals(plan, rails[0], work):
        return finish()
    contacts, cuts = rails
    terminal_codes = optical_terminal_columns(rgb, contacts)
    terminals = optical_terminal_limits(plan, contacts, terminal_codes)
    if terminals is None:
        return finish()
    limits, exterior_rgb = terminals
    colors = []
    planes = np.asarray(reference.planes)
    witnesses = _scene_cells(source, occupancy, (), query, planes, work_budget=work, record_colors=colors,
                             source_limits=limits)
    collar = None
    if len(walls) == count and origins is not None:
        from .native_signed_stock_front import measure_signed_stock_front
        front = measure_signed_stock_front(source, plan, walls, limits, witnesses, query, polarity, planes, work)
        if front is None:
            return finish()
        walls = walls[:-1] if front.increasing_side else walls[1:]
    elif len(walls) == count:
        collar = measure_optical_terminal_collar(source, plan, walls, masks, contacts, limits, witnesses, query,
                                                 polarity, work)
        if collar is None:
            return finish()
        # Retain this material measurement and its shared rails. The terminal
        # zone now stays entirely inside the outermost protected crop.
        walls = walls[:-1] if collar.increasing_side else walls[1:]
    partition = observe_material_partition(source.shape[:2], tuple((wall.first, wall.material) for wall in walls),
        query.trace_positions_px, tuple((box, region) for box, region, _ in witnesses), trace_guard_px=1,
        expected_photo_count=count, work_budget=work)
    if partition is None or any(len(item.intersected_ordinals) > 1 for item in partition.unassigned):
        return finish()
    plan, spans = optical_compartment_intervals(plan, partition, limits)
    if not reserve_optical_compartment_prefixes(plan, work):
        return finish()
    prefix_masks = ([], [])
    prefixes = tuple(_original_prefix_lengths(rgb, side, plan.exterior_rgb_maximum,
        plan.protected_trace_windows, reverse, observed_masks=original)
        for reverse, side, original in zip((False, True), plan.rails, prefix_masks, strict=True))
    exterior = OpticalExteriorObservation(plan, tuple(_pack(mask) for mask in masks),
        tuple(cut.tobytes().hex() for cut in cuts), tuple(prefix.tobytes().hex() for prefix in prefixes), exterior_rgb)
    topology = None
    if origins is not None:
        from .native_optical_topology import measure_optical_topology

        topology = measure_optical_topology(source, origins, front, walls, exterior, spans, witnesses, cuts,
            polarity, bands, topology_phase.best, topology_phase.direct_role_binding_authority, work)
        if topology is None:
            return finish()
        intervals = tuple(zip(spans, topology.columns.normal_intervals, strict=True))
    else:
        intervals = measured_compartment_normal_intervals(exterior, spans)
    if intervals is None:
        return finish()
    return finish(NativeOpticalCompartmentProtection(field.source_id, query.lane_id, query.query_id, donor_band_id,
        median_codes, tuple(reads), tuple(map(tuple, medians)), terminal_codes, tuple(colors), partition,
        exterior, tuple(map(tuple, prefix_masks)), intervals, stock_origin, collar, topology))
