"""Plan from a partial pair, then measure each divider using only the colors of the others."""

from dataclasses import dataclass
import math

import numpy as np

from ...domain import ObservationId
from .model import (
    BoundaryEvidenceState, BoundaryRole, MINIMUM_INDEPENDENT_SUPPORT_REGIONS, NATIVE_CODE,
    PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC, independent_spatial_support_count,
)
from .native_clipped_optical_ordinals import _read_rgb, _rgb_bytes
from .native_compartment_work import NativeCompartmentStage as Stage
from .native_contact_separator import _observe_stock_color, reserve_spectral_contact_core, spectral_contact_core_preflight
from .native_film_material import _distance, paired_stock_color_planes, twice_rgb_medians
from .native_guarded_scene_rays import GuardedSceneRay
from .native_neighboring_stock import StockRailAnchor, measure_stock_chains
from .native_optical_compartments import OpticalStockCorePlan, optical_compartment_kernels, optical_stock_wall
from .native_ordinal_role_evidence import NativeOrdinalRoleEvidence
from .native_partition_scene_inventory import measure_partition_scene_inventory
from .native_profile_front import ProfileFront
from .native_profile_height import ProfileChordRead, ProfileHeightRead, measure_profile_height
from .native_profile_scan import ProfileScanRead, measure_profile_scan
from .native_profile_segment import StockSegment, dark_stock_wall, measure_profile_segment
from .native_profile_surround import SurroundRead, measure_surround
from .native_profile_tail import measure_profile_tail
from .native_profile_width import ProfileWidthRead, measure_profile_width, width_controls
from .native_raster_guarded_partition import guarded_direct_positions
from .native_stock_partition import _stock_trace_sampling, stock_registration_bounds, stock_stripe_medians
from .observation_types import BoundaryEdgeMeasurementBasis as Basis


@dataclass(frozen=True, slots=True)
class ProfileSeed:
    edge_id: ObservationId
    opposing_ids: tuple[ObservationId, ...]
    rising_peaks: tuple[ObservationId, ...]
    first: int
    past: int

    def __post_init__(self):
        if (not self.edge_id or not self.opposing_ids or not self.rising_peaks or self.first >= self.past
                or self.edge_id in self.opposing_ids or len(set(self.opposing_ids)) != len(self.opposing_ids)
                or len(set(self.rising_peaks)) != len(self.rising_peaks)):
            raise ValueError("profile registration requires the original peaks on both sides")


@dataclass(frozen=True, slots=True)
class ProfileStockRead:
    seed: ProfileSeed
    earlier_rgb_hex: str
    bands: tuple[tuple[int, int], ...]
    original_cells: tuple[str, ...]
    chains: tuple[tuple[GuardedSceneRay, ...], ...]
    reverse_chains: tuple[tuple[GuardedSceneRay, ...], ...]
    anchors: tuple[StockRailAnchor, ...]
    fronts: tuple[tuple[ProfileFront, ...], ...]
    width: ProfileWidthRead | None = None
    height: ProfileHeightRead | ProfileChordRead | None = None
    scan: ProfileScanRead | None = None
    second_seed: ProfileSeed | None = None
    segment: StockSegment | None = None
    surround: SurroundRead | None = None

    def __post_init__(self):
        n = len(self.bands)+1+int(self.segment is not None)
        controls = width_controls(n, None if self.segment is None else self.segment.ordinal)
        width_roles = tuple(i for ordinal, _ in controls for i in (2*ordinal-2, 2*ordinal-1))
        if self.surround is not None:
            scan = self.surround.protection
            if (self.segment is None or self.scan is not None or not isinstance(self.height, ProfileChordRead)
                    or self.height.measured_height_px is None or self.segment.connected_depths is None
                    or scan is not None and (len(self.surround.borders) != 4 or len(scan.intervals) != n
                        or scan.height_ids != self.height.observation_ids or scan.height != self.height.measured_height_px
                        or (scan.partial_ordinal, scan.departure) != (self.segment.ordinal, self.segment.departure)
                        or tuple(w for j, w in enumerate(scan.walls, 1) if j != scan.partial_ordinal)
                            != tuple(w.support for w in self.anchors))):
                raise ValueError("dark scan lost its original walls, partial read or height")
        orders = (*self.chains, *self.reverse_chains)
        sites = tuple(r for row in orders for r in row) + tuple(f.origin for row in self.fronts for f in row)
        if (n < 4 or len(self.anchors) != len(self.bands) or len(self.original_cells) < len(sites)
                or (self.second_seed is None) != (self.segment is None)
                or self.segment is not None and (
                    not self.earlier_rgb_hex or len(self.segment.cores) != len(self.bands)
                    or self.seed.edge_id == self.second_seed.edge_id
                    or not self.seed.past < self.second_seed.first
                    or any(not a <= seed.first < seed.past <= b for seed, (a, b) in zip(
                        (self.seed, self.second_seed), self.bands[self.segment.ordinal-2:self.segment.ordinal], strict=True))
                    or any(not a <= x < y <= b for (a, b), (x, y) in zip(self.bands, self.segment.cores, strict=True)))
                or any(a >= b for a, b in self.bands)
                or any(b >= c for (_, b), (c, _) in zip(self.bands, self.bands[1:]))
                or any(len(w.sides) != 2 or not a-.5 <= w.support.minimum < w.support.maximum <= b-.5
                       for (a, b), w in zip(self.bands, self.anchors, strict=True))
                or sum(a <= self.seed.first < self.seed.past <= b for a, b in self.bands) != 1
                or len(self.chains) != 2 or len(self.reverse_chains) != 2
                or any(tuple(r.ordinal for r in row) != tuple(range(1, n+1)) for row in orders)
                or self.width is not None and (not controls or any(s.role_index not in width_roles for s in self.width.sites))
                or self.height is not None and (self.width is None or self.width.evidence is None
                    or isinstance(self.height, ProfileChordRead) != (self.segment is not None))
                or self.scan is not None and (self.segment is not None or self.height is None or self.height.measured_height_px is None
                    or not 1 <= len(self.scan.borders) <= 4 or self.scan.protection is not None and (
                        len(self.scan.borders) != 4 or self.scan.protection.walls != tuple(a.support for a in self.anchors)
                        or self.scan.protection.height_ids != self.height.observation_ids
                        or self.scan.protection.height != self.height.measured_height_px))
                or self.scan is not None and self.scan.tail is not None and (
                    len(self.scan.borders) != 4 or self.scan.protection is not None
                    or self.scan.tail.protection is not None and (
                        self.scan.tail.protection.walls != tuple(a.support for a in self.anchors)
                        or self.scan.tail.protection.measured != self.width.evidence
                        or self.scan.tail.protection.height_ids != self.height.observation_ids
                        or self.scan.tail.protection.height != self.height.measured_height_px))
                or len(self.fronts) != n
                or any(len(row) > 2 or any(f.origin.ordinal != i or f.high != (i == 1 or j == 1)
                       or i == n and f.high or i == 1 and j for j, f in enumerate(row))
                       for i, row in enumerate(self.fronts, 1))
                or len({r.cell for r in sites}) != len(sites)
                or len({r.scene_parent_id for r in sites if r.separate_from_stock}) != len(sites)):
            raise ValueError("profile measurements need every wall and two independent photo orders")


def _paired_seed(shape, query, template, edges, all_edges, raw, measurements, local, guard, work, *, paired=False):
    # A partial observation may locate a transverse read, never establish a
    # missing transition. Include every closer rise, even in a very narrow gap.
    traces = query.trace_positions_px
    width = template.frame_width_px.minimum
    gap = template.pitch_px.maximum-width
    count = sum(1+len(m.transitions)+len(m.query.trace_positions_px) for m in measurements)
    size = count + len(raw) + len(edges) + len(traces)
    size += sum(1+len(e.transition_ids)+(len(e.physical_line_region.vertices) if e.physical_line_region else 0)
                for e in all_edges.values())
    live = 16384+768*size
    if not work.reserve(Stage.STOCK_STRIP_PROFILE, 8192+256*size, live):
        return None
    groups = {m.query.query_id: m for m in measurements if m.coverage.complete
              and m.query.lane_id == query.lane_id and m.query.boundary_axis == query.boundary_axis
              and m.query.trace_positions_px == traces and m.query.trace_axis_scale_px_per_mm == query.trace_axis_scale_px_per_mm
              and m.query.boundary_axis_scale_px_per_mm == query.boundary_axis_scale_px_per_mm}
    seeds = []
    for edge in edges:
        if (edge.evidence_state != BoundaryEvidenceState.SUPPORT or edge.polarity != -1
                or edge.measurement_basis not in (Basis.DIRECT_TRACE, Basis.DIRECT_WITH_AGGREGATE)
                or edge.qualified_anchor_roles != (BoundaryRole.END,) or edge.sequence_connection_constraint is not None
                or edge.raw_evidence_group_id is not None or edge.physical_line_region is None
                or not width <= edge.canonical_position_px <= shape[0]-width or not edge.transition_ids
                or len(edge.transition_ids) > len(traces)):
            continue
        points = tuple(raw.get(k) for k in edge.transition_ids)
        if (any(p is None or p.polarity != -1 or p.left_tone_mean <= p.right_tone_mean for p in points)
                or len({p.query_id for p in points}) != 1 or points[0].query_id not in groups):
            continue
        group = groups[points[0].query_id]
        if not work.reserve(Stage.STOCK_STRIP_PROFILE, 4096+64*size*(1+len(traces)), live):
            return None
        left = {p.trace_coordinate_px: p for p in points}
        if (len(left) != len(points) or tuple(left) != edge.trace_coordinates_px or not left.keys() <= set(traces)
                or tuple(p.transition_id for p in points) != edge.transition_ids
                or len([p for p in group.transitions if left.get(p.trace_coordinate_px) == p]) != len(points)):
            continue
        rises = []
        for p in group.transitions:
            a = left.get(p.trace_coordinate_px)
            if (a is not None and p.query_id == a.query_id and p.polarity == 1 and p.left_tone_mean < p.right_tone_mean
                    and 0 < p.physical_position_interval_px.minimum-a.physical_position_interval_px.maximum
                    and p.physical_position_interval_px.maximum-a.physical_position_interval_px.minimum <= gap):
                rises.append(p)
        sites = {p.trace_coordinate_px for p in rises}
        if independent_spatial_support_count(traces, tuple(sites)) < MINIMUM_INDEPENDENT_SUPPORT_REGIONS:
            continue
        opposite = tuple(e for e in all_edges.values() if e.polarity == 1
                         and e.evidence_state == BoundaryEvidenceState.SUPPORT
                         and e.qualified_anchor_roles == (BoundaryRole.START,) and e.physical_line_region is not None
                         and 0 < e.canonical_position_px-edge.canonical_position_px <= gap
                         and any(k in raw and raw[k].query_id == group.query.query_id and raw[k].polarity == 1
                                 for k in e.transition_ids))
        if not opposite:
            continue
        lower = max(max(p.physical_position_interval_px.maximum, edge.physical_line_region.project(t).maximum)
                    for t, p in left.items())
        upper = min(p.physical_position_interval_px.minimum for p in rises)
        if edge.aggregate_support_id is not None:
            aggregate = all_edges.get(edge.aggregate_support_id)
            if (aggregate is None or aggregate.physical_line_region is None or aggregate.polarity != -1
                    or aggregate.evidence_state != BoundaryEvidenceState.SUPPORT or not aggregate.trace_coordinates_px):
                continue
            lower = max(lower, *(aggregate.physical_line_region.project(t).maximum
                                 for t in aggregate.trace_coordinates_px))
        for e in opposite:
            # Only project at measured sites, never extend a short opposite
            # line to an unobserved part of the strip.
            upper = min(upper, *(e.physical_line_region.project(t).minimum for t in e.trace_coordinates_px))
        first, past = math.ceil(lower)+guard, math.floor(upper)+1-guard
        if not width <= first <= past-local <= shape[0]-width-local:
            continue
        if len(seeds) == 1+int(paired):
            return None
        seeds.append(ProfileSeed(edge.observation_id, tuple(e.observation_id for e in opposite),
                                 tuple(p.transition_id for p in rises), first, past))
    if paired:
        return tuple(sorted(seeds, key=lambda s: s.first)) if len(seeds) == 2 else None
    return seeds[0] if seeds else None


def _nested_bands(brightness, limit, local, step):
    """Three nested, closed ranges on the brightest trace. A merge loses identity."""
    required = 2*(local+step)
    previous = []
    for delta in (2, 1, 0):
        mask = brightness <= limit-6*delta*NATIVE_CODE
        changes = np.flatnonzero(np.diff(mask, prepend=False, append=False)).tolist()
        current = []
        cursor = 0
        for a, b in zip(changes[::2], changes[1::2], strict=True):
            if (b-a)*step < required:
                continue
            while cursor < len(previous) and previous[cursor][1] <= a:
                cursor += 1
            core = None
            if delta == 2:
                core = (a, b)
            elif (cursor < len(previous) and a <= previous[cursor][0] and previous[cursor][1] <= b
                    and (cursor+1 == len(previous) or previous[cursor+1][0] >= b)):
                core = previous[cursor][2]
            current.append((a, b, core))
        previous = current
    return previous


def _profile_bands(rgb, seed, template, length, local, step, *, skipped=0):
    width = template.frame_width_px.minimum
    gap = template.pitch_px.maximum-width
    if gap <= 0 or not 0 <= seed.first <= seed.past-local <= rgb.shape[1]*step-local:
        return ()
    start = (seed.first+seed.past-local)//2
    ceiling = int(rgb[:, start//step:math.ceil((start+local)/step)].max())
    # The stored median is twice the native value. The brightest channel
    # bounds the mean RGB of every sampled row in the reference window.
    brightness = rgb.sum(axis=2).max(axis=0).astype(np.int64)
    radius = math.ceil(gap/step)
    bands = []
    for a, b, core in _nested_bands(brightness, 3*ceiling, local, step):
        if (not core or (b-a)*step > gap or not width <= a*step < b*step <= length-width
                or a < radius or b+radius > len(brightness)):
            continue
        x = sum(core)*step//2
        inside = brightness[(x-local-step)//step:math.ceil((x+local+step)/step)]
        ends = brightness[a-radius:a], brightness[b:b+radius]
        if all(np.median(side) > inside.max()+6*NATIVE_CODE for side in ends):
            bands.append((core[0]*step, core[1]*step))
    if (len(bands)+1+bool(skipped) != template.count or sum(a <= seed.first < seed.past <= b for a, b in bands) != 1
            or any(a[1] >= b[0] for a, b in zip(bands, bands[1:]))
            or any(not template.pitch_px.minimum <= (sum(b)-sum(a))*.5/(1+(i == skipped)) <= template.pitch_px.maximum
                   for i, (a, b) in enumerate(zip(bands, bands[1:]), 2))):
        return ()
    return tuple(bands)


def _interrupted_bands(rgb, seeds, template, length, local, step, runs):
    """Both thresholds and the stock registration must agree. They share one original curve."""
    if len(seeds) != 2 or len(runs) != template.count-2 or len(runs) < 3:
        return ()
    width = template.frame_width_px.minimum
    pairs = [i for i, (a, b) in enumerate(zip(runs, runs[1:]), 2) if b[0]-a[1] >= 2*width]
    if len(pairs) != 1 or runs[0][0] < width or runs[-1][1] > length-width:
        return ()
    i = pairs[0]
    if any(not a <= seed.first < seed.past <= b
           for seed, (a, b) in zip(seeds, runs[i-2:i], strict=True)):
        return ()
    measurements = tuple(_profile_bands(rgb, seed, template, length, local, step, skipped=i) for seed in seeds)
    if not all(measurements):
        return ()
    bands = tuple((max(a, c, e), min(b, d, f))
                  for (a, b), (c, d), (e, f) in zip(runs, *measurements, strict=True))
    if (any(b-a < 2*(local+step) for a, b in bands)
            or any(not a <= seed.first < seed.past <= b
                   for seed, (a, b) in zip(seeds, bands[i-2:i], strict=True))):
        return ()
    return bands, i


def _read_profiles(source, shape, query, work, replay, earlier):
    _, _, count = _stock_trace_sampling(query, shape)
    traces = query.trace_positions_px
    if earlier is None:
        visits, memory, keep = stock_registration_bounds(shape, query, 0, None)
        if not work.reserve(Stage.STOCK_STRIPE_PLAN, visits, memory, retain=keep):
            return None
    size = count*len(traces)
    if not work.reserve(Stage.STOCK_STRIP_PROFILE, 8192+512*size, 16384+256*size+512*count):
        return None
    if earlier is not None or source is None:
        encoded = earlier if earlier is not None else replay.stripe_medians_hex
        if len(encoded) != 24*size or encoded.strip("0123456789abcdef"):
            raise ValueError("profile must cover the entire original strip")
        rgb = np.frombuffer(bytes.fromhex(encoded), dtype='<u4').reshape(len(traces), count, 3)
        if np.any(rgb > 2*65535):
            raise ValueError("invalid twice-median sample")
    else:
        rgb = stock_stripe_medians(source, query, None)
        encoded = rgb.tobytes().hex()
    return rgb, encoded


def _check_profile_core(pixels, core, profile, traces, local, step):
    # Recompute every complete bin shared with the full profile. It is
    # the same observation and cannot vote twice or change on replay.
    a, b = core
    first, past = math.ceil(a/step), b//step
    radius = local//2
    for i, t in enumerate(traces):
        stripe = pixels[first*step-a:past*step-a, t-radius:t+radius+1]
        actual = twice_rgb_medians(stripe, past-first, step, 2*radius+1)
        if not np.array_equal(actual, profile[i, first:past]):
            raise ValueError("wall pixels disagree with the original full strip")


def _observed_walls(source, shape, query, bands, kernels, profile, work, replay, verify_stock_mask, *,
                    dark_surround=False):
    """A band cannot supply the colors used to find its own connected component."""
    local, _, step = kernels
    traces = query.trace_positions_px
    n = len(bands)
    length = n*len(traces)*local
    area = (2*local+2*step)*shape[1]
    keep = 16384+2048*n+512*length+12*n*area
    if not work.reserve(Stage.BARRIER_REFERENCE, 16384+64*(n+1)*length**2+128*area*n,
                        keep+65536*length+128*area, retain=keep):
        return None
    midpoints = tuple((a+b)//2 for a, b in bands)
    cores = tuple((x-local-step, x+local+step) for x in midpoints)
    groups = tuple(tuple((t, x-local//2, x-local//2+local) for t in traces) for x in midpoints)
    blocks = []
    colors = []
    for index, ((a, b), windows) in enumerate(zip(cores, groups, strict=True)):
        pixels = source[a:b] if source is not None else _read_rgb(replay.divider_rgb_hex[index], (b-a, shape[1]))
        _check_profile_core(pixels, (a, b), profile, traces, local, step)
        blocks.append(pixels)
        colors.append(np.concatenate([pixels[first-a:past-a, t] for t, first, past in windows]))
    walls = []
    for i, (core, windows, pixels) in enumerate(zip(cores, groups, blocks, strict=True)):
        other = np.concatenate(colors[:i]+colors[i+1:])
        planes = paired_stock_color_planes(other.astype(float))
        if not planes:
            return None
        hull = np.asarray(planes)
        _, lo, hi = windows[0]
        patch = profile[:, lo//step:math.ceil(hi/step)]
        if (not work.reserve(Stage.STOCK_STRIP_PROFILE, 8192+64*patch.size*len(hull), 8192+32*patch.size*len(hull))
                or np.any(_distance(patch.reshape(-1, 3)*.5, hull) > 0)):
            return None
        plan = OpticalStockCorePlan(shape, core, traces, step, kernels)
        if not spectral_contact_core_preflight(plan, hull, work):
            return None
        held = reserve_spectral_contact_core(plan, work)
        classified, _ = _observe_stock_color(pixels, hull, work, held)
        if classified is None:
            return None
        if verify_stock_mask is not None:
            verify_stock_mask(pixels, hull, classified)
        wall = (dark_stock_wall(plan, pixels, classified, windows, work) if dark_surround else
                optical_stock_wall(plan, pixels, classified, work, include_exact_rails=True,
                                   retain_connected_contacts=True, original_ray_windows=windows))
        if wall is None:
            return None
        walls.append(wall)
    # The combined hull is used only to veto possible stock in a picture.
    reference = np.concatenate(colors)
    combined = paired_stock_color_planes(reference.astype(float))
    if not combined:
        return None
    return (cores, tuple(walls), tuple(_rgb_bytes(b) for b in blocks), groups, reference, combined)


def measure_profile_stock(source, shape, query, occupancy, edges, all_edges, raw, measurements,
                          template, work, replay, replay_colors, verify_stock_mask, *, earlier=None, earlier_rgb="",
                          cross_traces=(), separated_runs=()):
    from .native_connected_divider_ordinals import ConnectedDividerOrdinalRead, DividerOpticalStockRead

    if template.direction != 1 or template.count < 4 or work.exhausted or _stock_trace_sampling(query, shape) is None:
        return None
    kernels = optical_compartment_kernels(query)
    local, _, guard = kernels
    scale = query.boundary_axis_scale_px_per_mm.maximum
    if (SPEC.transition_gap_px(scale) != guard or SPEC.local_window_px(scale) != local
            or any(b-a <= 2*(local//2) for a, b in zip(query.trace_positions_px, query.trace_positions_px[1:]))):
        return None
    seed = _paired_seed(shape, query, template, edges, all_edges, raw, measurements, local, guard, work,
                        paired=bool(separated_runs))
    if seed is None:
        return None
    profiles = _read_profiles(source, shape, query, work, replay, earlier)
    if profiles is None:
        return None
    rgb, encoded = profiles
    second = segment = None
    if separated_runs:
        n = len(separated_runs)
        if not work.reserve(Stage.STOCK_STRIP_PROFILE, 8192+256*rgb.size+1024*n,
                            16384+128*rgb.size+2048*n, retain=8192+1024*n):
            return None
        schedule = _interrupted_bands(rgb, seed, template, shape[0], local, guard, separated_runs)
        if not schedule:
            return None
        bands, missing = schedule
        seed, second = seed
    else:
        bands = _profile_bands(rgb, seed, template, shape[0], local, guard)
    if not bands or replay is not None and len(replay.divider_rgb_hex) != len(bands):
        return None
    measured = _observed_walls(source, shape, query, bands, kernels, rgb, work, replay, verify_stock_mask,
                               dark_surround=bool(separated_runs))
    if measured is None:
        return None
    cores, walls, blocks, groups, reference, planes = measured
    if separated_runs:
        segment = measure_profile_segment(source, shape, query, template, cores, missing, edges, raw, measurements,
            rgb, np.asarray(planes), kernels, work, None if replay is None else replay.profile_stock.segment,
            verify_stock_mask)
        if segment is None:
            return None
    stock = DividerOpticalStockRead(seed.edge_id, tuple(w for group in groups for w in group),
                                   _rgb_bytes(reference), planes)
    scene = measure_partition_scene_inventory(source, shape, tuple((w.first, w.material) for w in walls),
        occupancy, query, np.asarray(planes), template, work, replay=None if replay is None else replay.bounded_scene_read,
        replay_colors=replay_colors, retain_wall_contacts=True, partial=segment)
    if scene is None:
        return None
    inventory, cells, partition = scene
    width = template.frame_width_px.minimum
    starts = (cores[0][0]-width, *(b for _, b in cores))
    stops = (*(a for a, _ in cores), cores[-1][1]+width)
    if segment is not None:
        i = segment.ordinal
        starts = (*starts[:i], segment.shared.maximum+.5, *starts[i:])
        stops = (*stops[:i-1], segment.shared.minimum+.5, *stops[i-1:])
    windows = tuple((a+local//2, b-local//2) for a, b in zip(starts, stops, strict=True))
    order = measure_stock_chains(source, shape, query, occupancy, template, stock, cores, walls, blocks,
        inventory, kernels, work, None if replay is None else replay.profile_stock, windows,
        reference_groups=groups, dark_surround=segment is not None)
    if order is None:
        return None
    measured_width = None
    height = None
    if not partition.unassigned and not inventory.shared_wall_cells:
        measured_width = measure_profile_width(source, shape, query, template, cores, walls, blocks, rgb, kernels,
            order.rail_limits, work, None if replay is None else replay.profile_stock.width,
            missing=None if segment is None else segment.ordinal)
    if measured_width is not None:
        height = measure_profile_height(source, shape, query, template, partition, cross_traces, walls, blocks,
            np.asarray(planes), kernels, order.rail_limits, measured_width, work,
            None if replay is None else replay.profile_stock.height, dark_surround=segment is not None)
    prior_scan = None if replay is None else replay.profile_stock.scan

    def read_tail(floor, entry, sides):
        return measure_profile_tail(source, shape, query, template, walls, blocks, rgb, np.asarray(planes), kernels,
            order, partition, cells, measured_width, height, floor, entry, sides, work,
            None if prior_scan is None else prior_scan.tail, verify_stock_mask)

    # A separate physical closure is useful only if the scanner can hold
    # another full photo after the last user-confirmed slot.
    room = shape[0]-cores[-1][1] > template.pitch_px.maximum+template.frame_width_px.maximum
    scan = surround = None
    if segment is None:
        scan = measure_profile_scan(source, shape, query, template, walls, height, kernels, work, prior_scan,
                                    read_tail=read_tail if room else None)
    else:
        surround = measure_surround(source, shape, query, template, walls, blocks, segment, height, kernels, work,
                                    None if replay is None else replay.profile_stock.surround)
    read = ProfileStockRead(seed, earlier_rgb, bands, order.samples, order.chains, order.reverse, order.anchors,
                            order.fronts, measured_width, height, scan, second, segment, surround)
    faces = tuple((2*i+int(f.high), f.tip or f.origin.cell, f.origin.scene_parent_id)
                  for i, row in enumerate(read.fronts) for f in row)
    roles = NativeOrdinalRoleEvidence(template.direction, partition.compartments,
        tuple((box, region) for box, region, _ in cells), tuple(parent for _, _, parent in cells),
        guarded_direct_positions(edges, measurements), allow_scene_role_refutation=False,
        profile_scene_faces=faces if not partition.unassigned and not inventory.shared_wall_cells else (),
        partial_stock_ordinal=None if segment is None else segment.ordinal)
    optical = ConnectedDividerOrdinalRead(stock, encoded, blocks, ((), ()), None,
        bounded_scene_read=inventory, profile_stock=read)
    return optical, (), partition, roles
