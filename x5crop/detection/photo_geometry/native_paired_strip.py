"""Check a complete series of native dark pairs next to the measured end of a long leader."""

from dataclasses import dataclass, replace
import math

import numpy as np

from ...domain import Box, FiniteInterval, ObservationId
from .model import (
    NATIVE_CODE, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC, SPATIAL_SUPPORT_REGION_COUNT,
    independent_spatial_support_count, spatial_support_region_index,
)
from .native_aperture_raster import _material_bands, _scene_candidate_cells
from .native_compartment_work import NativeCompartmentStage
from .native_literal_stock import plan_literal_leader
from .native_separator_face_extension import _original_face
from .observation_types import BoundaryEdgeMeasurementBasis as Edge, SeparatorBandMeasurementBasis as Band


@dataclass(frozen=True, slots=True)
class TerminalSceneRibbon:
    """A transverse continuation of one original parent. It never supplies a second texture vote."""
    parent: ObservationId
    origin: Box
    target: Box
    trace: int
    rgb_hex: str

    def __post_init__(self):
        a, b = self.origin, self.target
        width = max(a.right, b.right) - min(a.left, b.left)
        if (not a.valid() or not b.valid() or (a.top, a.bottom, a.width) != (b.top, b.bottom, b.width)
                or width <= 2*a.width or not b.left <= self.trace < b.right
                or len(self.rgb_hex) != 12*width*a.height):
            raise ValueError("terminal scene lost its complete original ribbon")


def _ribbon_plan(cells, traces, cores, width, transverse, guard):
    """Only a missing outer region next to an end wall may be checked, never a missing picture."""
    reach = width - transverse * math.tan(math.radians(SPEC.maximum_measurable_line_angle_degrees)) - guard
    plan = []
    for high, (start, stop) in ((False, cores[0]), (True, cores[-1])):
        inner = [(parent, b, spatial_support_region_index(traces, (b.left+b.right-1)/2))
                 for parent, b in cells if (b.top >= stop if high else b.bottom <= start)]
        missing = set(range(SPATIAL_SUPPORT_REGION_COUNT)) - {region for _, _, region in inner}
        if not missing:
            continue
        if len(missing) != 1 or 1 in missing:
            return None
        region = missing.pop()
        group = [t for t in traces if spatial_support_region_index(traces, t) == region]
        if not group:
            return None
        trace = min(group, key=lambda t: abs(2*t-group[0]-group[-1]))
        choices = [(parent, b) for parent, b, r in inner if r == 1 and
                   (b.bottom <= start+reach if high else b.top >= stop-reach)]
        choices.sort(key=lambda row: (abs(row[1].left+row[1].right-1-2*trace), row[1].top, row[1].left))
        selected = []
        for parent, b in choices:
            if (any(parent == key or not (b.bottom <= box.top or b.top >= box.bottom)
                    for key, box, _, _ in selected) or min(b.width, b.height) < guard):
                continue
            left = trace-b.width//2
            target = Box(left, b.top, left+b.width, b.bottom)
            if (traces[0] <= left < target.right <= traces[-1] and abs(b.left-left) > b.width
                    and all(spatial_support_region_index(traces, t) == region for t in (left, target.right-1))):
                selected.append((parent, b, target, trace))
            if len(selected) == 2:
                break
        if len(selected) != 2:
            return None
        plan.extend(selected)
    return tuple(plan) if len({key for key, *_ in plan}) == len(plan) else None


def measure_terminal_ribbons(source, shape, query, template, occupancy, cores, walls, colors, hull, work, replay):
    from .native_clipped_optical_ordinals import _read_rgb, _rgb_bytes
    from .native_guarded_divider_scenes import _verified_texture

    traces = query.trace_positions_px
    n = occupancy.occupied_cell_count
    scratch = 16384 + 1024*(n+len(traces)+len(walls))
    cost = 8192 + 256*(n*(1+n.bit_length()+len(traces)) + len(walls)+len(colors))
    if not work.reserve(NativeCompartmentStage.INTERIOR_SCENE_PLAN, cost, scratch):
        return None
    cells = _scene_candidate_cells(occupancy, (), query, source_limits=(0, shape[0]))
    guard = SPEC.local_window_px(query.boundary_axis_scale_px_per_mm.maximum)//2
    plan = _ribbon_plan(cells, traces, cores, template.frame_width_px.minimum, shape[1], guard)
    if plan is None:
        return None
    if source is None and (replay is None or len(replay.ribbons) != len(plan)):
        raise ValueError("terminal ribbon schedule changed")
    if not plan:
        return ()
    sites = sum((abs(b.left-t.left)+b.width)*b.height for _, b, t, _ in plan)
    keep = 8192 + 2048*len(plan) + 12*sites
    visits = 8192 + 256*sites + sum(8192+512*b.width*b.height+128*len(hull) for _, b, _, _ in plan)
    if not work.reserve(NativeCompartmentStage.INTERIOR_SCENE_READ, visits,
                        scratch+keep+128*sites+4096*len(hull), retain=keep):
        return None
    ceiling = colors.max(axis=0).astype(np.int32) + 2*NATIVE_CODE
    floor = np.min([side.outward_rgb_minimum for wall in walls for side in wall.sides], axis=0).astype(np.int32)
    floor -= 2*NATIVE_CODE
    result = []
    for index, (parent, b, t, trace) in enumerate(plan):
        left, right = min(b.left, t.left), max(b.right, t.right)
        if source is None:
            encoded = replay.ribbons[index].rgb_hex
            pixels = _read_rgb(encoded, (b.height, right-left))
        else:
            pixels = source[b.top:b.bottom, left:right]
            encoded = _rgb_bytes(pixels)
        patch = pixels[:, b.left-left:b.right-left]
        # The same raw channel must exclude every scanner rail over the entire rectangle.
        if (not np.all(pixels > ceiling) or not np.any(np.all(pixels < floor, axis=(0, 1)))
                or not _verified_texture(patch, np.median(patch, axis=(0, 1)), hull, ceiling, floor)):
            return None
        result.append(TerminalSceneRibbon(parent, b, t, trace, encoded))
    if source is None and tuple(result) != replay.ribbons:
        raise ValueError("terminal ribbon left its original parent or registered trace")
    return tuple(result)


@dataclass(frozen=True, slots=True)
class PairedStripRead:
    """A complete original set of signed pairs. Only the raw walls can establish separation."""
    leader_ids: tuple[ObservationId, ObservationId]
    zero_rgb_region: Box
    aggregate_ids: tuple[ObservationId, ...]
    band_ids: tuple[ObservationId, ...]
    runs: tuple[tuple[int, int], ...]
    probes: tuple[tuple[int, int], ...]
    cores: tuple[tuple[int, int], ...]
    windows: tuple[tuple[tuple[int, int, int], ...], ...]
    additional_rgb_hex: str
    ribbons: tuple[TerminalSceneRibbon, ...] = ()

    @property
    def extensions(self):
        return tuple((r.parent, r.target) for r in self.ribbons)

    def valid_scene_cells(self, inventory, cells):
        from .native_clipped_optical_ordinals import _read_rgb

        parents = {r.parent: r for r in self.ribbons}
        if (len({key for _, _, key in cells}) != len(cells)
                or any(key in parents and box != parents[key].target for box, _, key in cells)):
            return False
        for box, parent, color in inventory.original_medians:
            item = parents.get(parent)
            if item is None:
                continue
            a, b = item.origin, item.target
            first = min(a.left, b.left)
            patch = _read_rgb(item.rgb_hex, (a.height, max(a.right, b.right)-first))
            if box != b or not np.array_equal(np.median(patch[:, b.left-first:b.right-first], axis=(0, 1)), color):
                return False
        return True

    def __post_init__(self):
        if (not self.runs or not self.zero_rgb_region.valid() or self.zero_rgb_region.bottom > self.runs[0][0]
                or any(a >= b for a, b in self.runs)
                or any(a[1] >= b[0] for a, b in zip(self.runs, self.runs[1:]))
                or len(set(self.leader_ids)) != 2 or len(self.aggregate_ids) != len(self.band_ids)
                or len(set(self.aggregate_ids+self.band_ids)) != 2*len(self.band_ids)
                or len(self.runs) != len(self.band_ids)+1 or len(self.band_ids) < 2
                or not len(self.band_ids) == len(self.probes) == len(self.cores) == len(self.windows)
                or not self.additional_rgb_hex or sum(bool(w) for w in self.windows) < 2
                or len(self.ribbons) not in (0, 2, 4) or len({r.parent for r in self.ribbons}) != len(self.ribbons)
                or any(a[1] >= b[0] for a, b in zip(self.cores, self.cores[1:]))
                or any(not u <= a < b <= v or any(not u <= start < end <= v for _, start, end in ws)
                       for (u, v), (a, b), ws in zip(self.cores, self.probes, self.windows, strict=True))):
            raise ValueError("signed probes require each original band and every separate donor")


def _strip_scene_chains(rays, count, width, transverse, guard, *, retain_cells=False):
    """Two parent-disjoint ordered sequences, with a separate whole-raster check per gap."""
    from .native_raster_strip_texture import separate_adjacent_scenes
    from .native_terminal_strip_texture import projected_scene_chain

    if count < 3:
        return ()
    regions = [set() for _ in range(count)]
    owners = {}
    for r in rays:
        site = r.ordinal, r.region
        if (not 1 <= r.ordinal <= count or not 0 <= r.region < SPATIAL_SUPPORT_REGION_COUNT
                or not r.separate_from_stock or owners.setdefault(r.scene_parent_id, site) != site):
            return ()
        regions[r.ordinal-1].add(r.region)
    if (any(len(group) != SPATIAL_SUPPORT_REGION_COUNT for group in regions[1:-1])
            or min(len(regions[0]), len(regions[-1])) < 2
            or max(len(regions[0]), len(regions[-1])) != SPATIAL_SUPPORT_REGION_COUNT):
        return ()
    angle = math.radians(SPEC.maximum_measurable_line_angle_degrees)
    span = width.maximum / math.cos(angle) + 2 * (transverse * math.tan(angle) + guard)
    if not separate_adjacent_scenes(rays, count, span):
        return ()
    first = projected_scene_chain(rays, count, width, transverse, guard)
    if not first:
        return ()
    used = {r.scene_parent_id for r in first}
    remaining = (r for r in rays if r.scene_parent_id not in used)
    second = projected_scene_chain(remaining, count, width, transverse, guard)
    if not second or any(a.trace == b.trace or not (
            a.cell.right <= b.cell.left or b.cell.right <= a.cell.left
            or a.cell.bottom <= b.cell.top or b.cell.bottom <= a.cell.top)
            for a, b in zip(first, second, strict=True)):
        return ()
    if retain_cells:
        return first, second
    return tuple(tuple(r.scene_parent_id for r in row) for row in (first, second))


def _strip_scene_order(source, query, shape, template, cores, ribbons, inventory, cells, lattice, initial, texture,
                       planes, stock_limit, scanner, work, scratch, replay, *, interleaved):
    from .native_guarded_scene_rays import _interior_scene_plan
    from .native_terminal_strip_texture import _screen_batch

    parts = inventory.geometry.compartments
    count = len(parts)
    width = template.frame_width_px
    guard = SPEC.local_window_px(query.boundary_axis_scale_px_per_mm.maximum)//2
    reach = width.minimum - shape[1]*math.tan(math.radians(SPEC.maximum_measurable_line_angle_degrees)) - guard
    if (reach <= 0 or count < 3 or count != template.count or len(cores) != count-1
            or template.direction != 1 or not texture.confirmed):
        return texture
    # Two ends per eighth and per trace, plus the first pass and original inventory.
    n = len(cells)+len(ribbons)
    limit = 16*count*len(lattice)
    size = n + limit + len(initial) + (n if interleaved else 0)
    held = 8192 + 512*count
    live = scratch + 16384 + 1024*size
    if not work.reserve(NativeCompartmentStage.INTERIOR_SCENE_PLAN,
                        8192+256*size*(1+len(lattice)+size.bit_length()), live+held, retain=held):
        return texture
    walls = [list(core) for core in cores]
    for index, wall in inventory.shared_wall_cells:
        if not 0 <= index < len(cells) or not 1 <= wall < count:
            return texture
        b = cells[index][1]
        span = walls[wall-1]
        span[0], span[1] = min(span[0], b.top), max(span[1], b.bottom)
    # A continuation verifies the partition, never a second texture site.
    excluded = {link.parent for link in ribbons}
    if interleaved:
        excluded.update(cells[i][0] for i, _ in inventory.shared_wall_cells)

    def inside(ordinal, parent, box):
        return (parent not in excluded
                and (ordinal == 1 or box.top-guard > walls[ordinal-2][1])
                and (ordinal == count or box.bottom+guard < walls[ordinal-1][0]))

    windows = []
    for part in (parts[0], parts[-1]):
        extent = part.source_normal_extent_px
        a, b = ((extent.maximum-reach, extent.maximum) if part.ordinal == 1
                else (extent.minimum, extent.minimum+reach))
        indices = tuple(i for i in part.witness_indices if i < len(cells) and cells[i][0] not in excluded
                        and a <= cells[i][1].top-.5 < cells[i][1].bottom-.5 <= b)
        windows.append(replace(part, source_normal_extent_px=FiniteInterval(a, b), witness_indices=indices))
    if interleaved:
        # Inner cells have already been paid. At each unregistered scan end
        # measure the centre of every complete original cell in the safe band.
        full = []
        for part in windows:
            for i in part.witness_indices:
                parent, box = cells[i]
                t = (box.left+box.right-1)//2
                full.append((part.ordinal, t, parent, box, spatial_support_region_index(lattice, t)))
    else:
        full = _interior_scene_plan((windows[0], *parts[1:-1], windows[1]), cells, lattice, both_extremes=True)
    paid = set(initial)
    plan = tuple(row for row in full if row not in paid and inside(row[0], row[2], row[3]))
    if not plan:
        return texture
    previous = {(box, parent): color for box, parent, color in inventory.original_medians}
    saved = None if replay is None else replay.strip_samples
    reads = _screen_batch(source, plan, previous, planes, stock_limit, scanner, query, work, live, saved,
                          require_complete=False)
    if reads is None:
        return texture
    samples, extra = reads
    rays = tuple(r for r in (*texture.confirmed, *extra) if inside(r.ordinal, r.scene_parent_id, r.cell))
    if interleaved:
        from .native_raster_strip_texture import _parents
        paths = _strip_scene_chains(rays, count, width, shape[1], guard, retain_cells=True)
        if not paths or not _parents(rays, count):
            return replace(texture, strip_samples=samples)
        # A parent can cover several cells. Bind the actual whole cell
        # selected by each angular projection, not just its parent ID.
        # Preserve separately verified interior cells for the ordinary
        # three-region check. Only the guarded subset can establish order.
        measured = tuple(r for r in (*texture.confirmed, *extra) if r.scene_parent_id not in excluded)
        owners = {}
        if any(owners.setdefault(r.scene_parent_id, (r.ordinal, r.region)) != (r.ordinal, r.region)
               for r in measured):
            return replace(texture, strip_samples=samples)
        sites = {r: i for i, r in enumerate(measured)}
        return replace(texture, strip_samples=samples, confirmed=measured,
                       strip_chains=tuple(tuple(r.scene_parent_id for r in row) for row in paths),
                       strip_chain_sites=tuple(tuple(sites[r] for r in row) for row in paths))
    chains = _strip_scene_chains(rays, count, width, shape[1], guard)
    return replace(texture, strip_samples=samples, strip_chains=chains,
                   confirmed=rays if chains else texture.confirmed)


def measure_paired_interiors(source, shape, query, template, occupancy, strip, stock, colors, hull, walls, blocks,
                             inventory, work, replay, *, transverse_cores=()):
    """Reuse the original interior plan. No terminal continuations are texture witnesses."""
    from .native_guarded_scene_rays import _interior_scene_plan
    from .native_paired_partition_texture import PairedPartitionTexture, _stock_envelopes
    from .native_terminal_strip_texture import _screen_cells

    n, traces = occupancy.occupied_cell_count, query.trace_positions_px
    count = len(walls)+1
    size = n*(2*len(traces)+1) + count*len(traces) + len(walls)*len(stock.normal_windows)
    scratch = 16384 + 768*n + 32768*count*len(traces) + 4096*len(hull)
    if not work.reserve(NativeCompartmentStage.GUARDED_SCENE_RAYS, 8192+256*size, scratch):
        return None
    cores = strip.cores if strip is not None else transverse_cores
    ribbons = strip.ribbons if strip is not None else ()
    samples = _stock_envelopes(query, shape, stock, cores, blocks, work, strip=strip,
        original=colors, measured_hull=hull)
    if samples is None:
        return None
    planes, stock_limit, _ = samples
    cells = _scene_candidate_cells(occupancy, (), query, source_limits=(0, shape[0]))
    lattice = tuple(sorted((*traces, *((a+b)//2 for a, b in zip(traces, traces[1:]) if b-a > 1))))
    plan = _interior_scene_plan(inventory.geometry.compartments[1:-1], cells, lattice)
    scanner = np.min([s.outward_rgb_minimum for wall in walls for s in wall.sides], axis=0) - NATIVE_CODE
    reads = _screen_cells(source, plan, inventory, planes, stock_limit, scanner, query, work,
                          scratch+256*sum(map(len, planes[1:])), replay)
    if reads is None:
        return None
    originals, confirmed = reads
    texture = PairedPartitionTexture((), originals, tuple(confirmed))
    measured = _strip_scene_order(source, query, shape, template, cores, ribbons, inventory, cells, lattice, plan,
                                 texture, planes, stock_limit, scanner, work, scratch+256*sum(map(len, planes[1:])),
                                 replay, interleaved=strip is None)
    # The single literal donor is also the reference on both transverse
    # scales. A mixture of stock bands cannot stand in for that reference.
    if strip is None and measured is not None and measured.strip_chains:
        retained = 4096+256*sum(map(len, planes[1:]))
        if work.reserve(NativeCompartmentStage.STOCK_OPTICAL_RIM_PLAN, 4096, retained, retain=retained):
            return measured, planes[1:]
    return measured, ()


def complete_paired_strip(source, shape, query, template, candidates, edges, sequence, raw, measurements, donors,
                          runs, stripe_intervals, medians, stock, colors, maximum_gap, work, replay):
    """Schedule each dark band once. Never choose a subset, invent a wall, or retry a color donor."""
    from .native_clipped_optical_ordinals import _read_rgb, _rgb_bytes
    from .native_film_material import _distance, paired_stock_color_planes
    from .native_stripe_face import registered_stripe_points

    count = template.count
    if (len(runs) != count or not 2 <= len(donors) < count or len(stripe_intervals) != 1
            or template.direction != 1 or len(candidates) < 2*(count-1)):
        return None
    leader = plan_literal_leader(query, sequence, raw, template, work)
    if leader is None:
        return None
    outer, inner, before, after, _ = leader
    if (tuple(r.trace_px for r in inner.rays) != query.trace_positions_px
            or any(r.position_px.minimum > runs[0][1]-.5 or r.position_px.maximum < runs[0][0]-.5 for r in inner.rays)):
        return None
    scale = query.boundary_axis_scale_px_per_mm.maximum
    local, gap = SPEC.local_window_px(scale), SPEC.transition_gap_px(scale)
    traces = query.trace_positions_px
    n = len(candidates) + sum(len(b.transition_ids) for b in candidates)
    n += sum(len(e.transition_ids) for e in edges.values())
    n += sum(len(m.transitions)+1+len(m.query.trace_positions_px) for m in measurements)
    samples = sum(end-start for _, windows in donors for _, start, end in windows)
    facets = len(stock.planes)
    length = len(medians)
    keep = 8192 + 512*(count+len(runs)) + 256*count*len(traces) + 512*samples
    charges = 16384 + 256*(n+count**2) + 4*length + 64*samples**2
    charges += 128*samples*(1+facets) + 32*len(traces)*count*(2*local//gap+4)*(facets+1)
    space = 16384 + 512*(n+count) + 4*length + 65536*samples + 512*facets*local*len(traces)
    if not work.reserve(NativeCompartmentStage.STOCK_STRIP_PROFILE, charges, keep+space, retain=keep):
        return None
    width = template.frame_width_px.minimum
    start, stop = stripe_intervals[0]
    profiles = np.frombuffer(bytes.fromhex(medians), dtype="<u4").reshape(len(traces), stop-start, 3)
    hull = np.asarray(stock.planes)
    groups = {band.observation_id: windows for band, windows in donors}
    # No dark threshold or guessed leader length. Every channel of the whole
    # original rectangle between both measured fronts must be exactly zero.
    radius = SPEC.local_window_px(query.trace_axis_scale_px_per_mm.maximum)//2
    blank = Box(traces[0]-radius, math.ceil(before+.5), traces[-1]+radius+1, math.floor(after+.5))
    if (blank.height < width or blank.left < 0 or blank.right > shape[1] or blank.bottom > runs[0][0]
            or not work.reserve(NativeCompartmentStage.STOCK_STRIP_PROFILE, 4096+8*blank.width*blank.height,
                                space+65536)):
        return None
    if source is None:
        if replay is None or blank != replay.zero_rgb_region:
            raise ValueError("opaque interior changed its original source coverage")
    elif source[blank.top:blank.bottom, blank.left:blank.right].any():
        return None
    lo, hi = max(0, math.ceil((before+.5)/gap)-start), min(stop-start, math.floor((after+.5)/gap)-start)
    if (hi-lo)*gap < width or profiles[:, lo:hi].any():
        return None
    aggregate = []
    readings = []
    used = {outer.observation_id, inner.observation_id}
    peaks = {r.transition_id for face in (outer, inner) for r in face.rays}
    registered = registered_stripe_points(query, measurements)
    if any(registered.get(t) != raw[t] for t in peaks):
        return None
    for band in _material_bands(candidates):
        left, right = edges.get(band.left_edge_observation_id), edges.get(band.right_edge_observation_id)
        if left is None or right is None:
            return None
        a, b = left.canonical_position_px, right.canonical_position_px
        if band.measurement_basis == Band.CROSS_HEIGHT_AGGREGATE:
            if (left.polarity, right.polarity) != (-1, 1) or not 0 < b-a <= maximum_gap:
                return None
            aggregate.append(((a+b)*.5, band.observation_id))
            continue
        if (band.measurement_basis != Band.DIRECT_TRACE or (left.polarity, right.polarity) != (-1, 1)
                or not 0 < band.gap_interval_px.minimum <= band.gap_interval_px.maximum <= maximum_gap
                or not width <= a < b <= shape[0] - width or b-a > maximum_gap
                or len(readings) >= count-1):
            return None
        for edge in (left, right):
            if (edge.measurement_basis not in (Edge.DIRECT_TRACE, Edge.DIRECT_WITH_AGGREGATE)
                    or edge.physical_line_region is None or edge.observation_id in used
                    or _original_face(edge, raw) is None or not peaks.isdisjoint(edge.transition_ids)
                    or any(registered.get(t) != raw[t] for t in edge.transition_ids)):
                return None
            used.add(edge.observation_id)
            peaks.update(edge.transition_ids)
        mid = round((a+b)*.5)
        low, high = mid-local, mid+local
        windows = groups.get(band.observation_id, ())
        if windows:
            low = min(low, min(s for _, s, _ in windows))
            high = max(high, max(e for _, _, e in windows))
        if not width <= low-gap < high+gap <= shape[0]-width or high-low > maximum_gap:
            return None
        first, past = math.ceil((mid-local)/gap)-start, (mid+local)//gap-start
        if not 0 <= first < past <= stop-start:
            return None
        supported = (_distance(profiles[:, first:past]*.5, hull) == 0).any(axis=1)
        hits = tuple(t for t, ok in zip(traces, supported, strict=True) if ok)
        if independent_spatial_support_count(traces, hits) != SPATIAL_SUPPORT_REGION_COUNT:
            return None
        readings.append(((low, high), band.observation_id, windows, mid))
    if len(readings) != count-1 or sum(bool(row[2]) for row in readings) != len(donors):
        return None
    readings.sort()
    aggregate.sort()
    if len(aggregate) != len(readings):
        return None
    for (low, high), (_, _, _, mid), (other, _) in zip(runs[1:], readings, aggregate, strict=True):
        if not low < mid < high or not low < other < high or abs(other-mid) > gap:
            return None
    centers = tuple(r[3] for r in readings)
    if any(not template.pitch_px.minimum <= b-a <= template.pitch_px.maximum for a, b in zip(centers, centers[1:])):
        return None
    probes, ids, windows, _ = zip(*readings, strict=True)
    cores = tuple((a-gap, b+gap) for a, b in probes)
    if any(a[1] >= b[0] for a, b in zip(cores, cores[1:])):
        return None
    extra = tuple(p for key, rows in zip(ids, windows, strict=True) if key != stock.observation_id for p in rows)
    if source is None:
        if replay is None:
            raise ValueError("missing signed stock color evidence")
        encoded = replay.additional_rgb_hex
        pixels = _read_rgb(encoded, (samples-len(colors),))
    else:
        pixels = np.concatenate([source[a:b, t] for t, a, b in extra])
        encoded = _rgb_bytes(pixels)
    together = np.concatenate((colors, pixels))
    combined = paired_stock_color_planes(together.astype(float))
    if not combined or np.any(together <= NATIVE_CODE):
        return None
    read = PairedStripRead((outer.observation_id, inner.observation_id), blank, tuple(key for _, key in aggregate),
                           ids, runs, probes, cores, windows, encoded)
    return read, together, np.asarray(combined)
