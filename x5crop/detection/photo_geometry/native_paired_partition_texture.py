"""Test raw texture in measured film compartments, with independent guards at scan ends."""

from dataclasses import dataclass, replace
import math

import numpy as np

from ...domain import FiniteInterval, ObservationId
from .model import (
    NATIVE_CODE, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC, SPATIAL_SUPPORT_REGION_COUNT,
    independent_spatial_support_count, spatial_support_region_index,
)
from .native_aperture_raster import _scene_candidate_cells
from .native_clipped_optical_ordinals import _read_rgb, _rgb_bytes
from .native_compartment_work import NativeCompartmentStage as Stage
from .native_exterior_contrast import outward_stock_contacts
from .native_film_material import _distance, paired_stock_color_planes
from .native_guarded_divider_scenes import _verified_texture
from .native_guarded_scene_rays import GuardedSceneRay, _interior_scene_plan, _read_scene_ray, separated_scene_rays
from .native_optical_compartments import optical_compartment_kernels
from .native_paired_exterior import projected_texture
from .native_paired_terminal import PairedTerminalRead, measure_paired_terminals
from .native_projected_band import ProjectedBandRead, measure_projected_band
from .native_projected_ends import ProjectedEndRead, measure_projected_ends
from .native_projected_height import ProjectedHeightRead, measure_projected_height
from .native_projected_scene import ConnectedSceneRead, measure_connected_scene
from .native_projected_width import ProjectedWidthRead, measure_projected_width
from .native_projected_wall import WallScene, projected_wall_scenes
from .observation_types import BoundaryEdgeMeasurementBasis as Basis


@dataclass(frozen=True, slots=True)
class PairedScanEnd:
    original_profiles: str
    exterior_edge: ObservationId | None
    signed_depths: tuple[tuple[int, int], ...]

    def __post_init__(self):
        if (not self.original_profiles or (self.exterior_edge is None) != (not self.signed_depths)
                or any(not 0 < a <= b for a, b in self.signed_depths)):
            raise ValueError("partition texture lost the complete signed scan end")


def _scan_end(profiles, high, lattice, edges, raw, length, lower, upper, kernels):
    """Match the first departure from scanner background to one signed original edge."""
    local, broad, gap = kernels
    depths = {}
    for t, pixels in zip(lattice, profiles, strict=True):
        exterior = np.all((pixels >= lower) & (pixels <= upper), axis=1)
        n = int(np.argmax(~exterior))
        if n < broad + gap or n + broad + 2*gap > len(pixels):
            return None, ()
        center = len(pixels) - n
        cuts = outward_stock_contacts(pixels[::-1], local, broad, gap, cut_limits=(center-gap, center+gap))
        # The actual exterior on this trace must dominate the complete
        # inner core in every channel, even if another rail is darker.
        if not cuts.size:
            return None, ()
        # A measured transition may contain several signed steps. Keep
        # the whole envelope, including the original scanner departure.
        depths[t] = (min(n, len(pixels)-int(cuts[-1])), max(n, len(pixels)-int(cuts[0])))
    matches = []
    for edge in edges:
        if (edge.polarity != (1 if high else -1) or edge.measurement_basis != Basis.DIRECT_TRACE
                or edge.physical_line_region is None or edge.sequence_connection_constraint is not None
                or independent_spatial_support_count(lattice, edge.trace_coordinates_px) != SPATIAL_SUPPORT_REGION_COUNT):
            continue
        points = tuple(raw.get(key) for key in edge.transition_ids)
        if (any(p is None or p.polarity != edge.polarity or p.trace_coordinate_px not in depths
                or p.transition_id != identity for identity, p in zip(edge.transition_ids, points, strict=True))
                or tuple(p.trace_coordinate_px for p in points) != edge.trace_coordinates_px):
            continue
        for point in points:
            near, far = depths[point.trace_coordinate_px]
            a, b = (length-far, length-near) if high else (near, far)
            interval = point.physical_position_interval_px
            if not (interval.contains(a-.5) and interval.contains(b-.5)):
                break
        else:
            matches.append(edge.observation_id)
    return (matches[0], tuple(depths.values())) if len(matches) == 1 else (None, ())


def _terminal_reads(source, shape, lattice, query, template, edges, raw, exterior, work, scratch, replay):
    kernels = optical_compartment_kernels(query)
    _, broad, gap = kernels
    margin = max(template.gap_prior_px.maximum, template.pitch_px.maximum-template.frame_width_px.minimum)
    depth = math.ceil(margin) + broad + 2*gap
    if 2*depth >= shape[0]:
        return ()
    sites = 2*len(lattice)*depth
    atoms = sum(len(e.transition_ids) for e in edges)
    keep = 8192 + 12*sites + 1024*len(lattice)
    cost = 8192 + 256*sites + 512*(len(edges)*len(lattice)+atoms)
    if not work.reserve(Stage.STOCK_OPTICAL_TERMINALS, cost,
                        scratch + keep + 256*(sites+atoms+len(edges)), retain=keep):
        return ()
    if source is None and (replay is None or len(replay.ends) != 2):
        raise ValueError("paired partition lost the registered exterior rays")
    lower, upper = exterior
    result = []
    for high in (False, True):
        if source is None:
            encoded = replay.ends[int(high)].original_profiles
            profiles = _read_rgb(encoded, (len(lattice), depth))
        else:
            profiles = (source[::-1] if high else source)[:depth, lattice].transpose(1, 0, 2)
            encoded = _rgb_bytes(profiles)
        edge, depths = _scan_end(profiles, high, lattice, edges, raw, shape[0], lower, upper, kernels)
        result.append(PairedScanEnd(encoded, edge, depths))
    return tuple(result)


@dataclass(frozen=True, slots=True)
class PairedPartitionTexture:
    ends: tuple[PairedScanEnd, ...]
    original_cells: tuple[str, ...]
    confirmed: tuple[GuardedSceneRay, ...]
    links: tuple[str, ...] = ()
    terminal_reads: tuple[PairedTerminalRead, ...] = ()
    regional_chains: tuple[tuple[int, ...], ...] = ()
    projected_chain: tuple[ObservationId, ...] = ()
    strip_samples: tuple[str, ...] = ()
    strip_chains: tuple[tuple[ObservationId, ...], ...] = ()
    strip_chain_sites: tuple[tuple[int, ...], ...] = ()
    projected_ends: ProjectedEndRead | None = None
    projected_height: ProjectedHeightRead | None = None
    projected_band: ProjectedBandRead | None = None
    projected_width: ProjectedWidthRead | None = None
    connected_scene: ConnectedSceneRead | None = None
    wall_scenes: tuple[tuple[WallScene, ...], ...] = ()

    def __post_init__(self):
        additional = self.projected_ends
        if self.wall_scenes and (self.connected_scene is None or not self.connected_scene.sites
                or self.projected_width is None or self.projected_width.evidence is None
                or len(self.wall_scenes) != 2*len(self.projected_chain)
                or self.wall_scenes[0] or self.wall_scenes[-1] or not any(self.wall_scenes)):
            raise ValueError("wall scenes require the original width, end and registered divider order")
        if self.connected_scene is not None:
            read = self.connected_scene
            if (additional is None or not additional.chains or additional.high != read.high
                    or self.projected_band is None or self.projected_band.columns is None):
                raise ValueError("a transverse scene requires both end orders and a continuous field")
            anchor = additional.chains[1][-1 if read.high else 0]
            if (any(r.scene_parent_id != anchor.scene_parent_id for r in read.sites)
                    or read.field.top != anchor.cell.top or read.field.bottom != anchor.cell.bottom
                    or not read.field.left <= anchor.cell.left < anchor.cell.right <= read.field.right):
                raise ValueError("a transverse scene cannot move the measured cell or change its parent")
        if self.projected_width is not None:
            band = self.projected_band
            if (band is None or band.columns is None
                    or any(s.role_index >= 2*len(self.projected_chain)-2 for s in self.projected_width.sites)):
                raise ValueError("width needs a measured band and interior faces")
            for high, group in enumerate(self.projected_width.terminal_sites):
                ordinal = len(self.projected_chain) if high else 1
                if any(i >= len(self.confirmed) for i in group):
                    raise ValueError("terminal patch not present in original inventory")
                for region, i in enumerate(group):
                    ray = self.confirmed[i]
                    b = ray.cell
                    if (ray.ordinal != ordinal or ray.region != region or not ray.separate_from_stock
                            or not band.columns[0] <= b.top < b.bottom <= band.columns[1]
                            or not band.transverse.minimum <= b.left-.5 < b.right-.5 <= band.transverse.maximum):
                        raise ValueError("terminal patch lost its measured ordinal or band")
        if self.projected_band is not None and (
                self.projected_height is None or self.projected_height.measured_height_px is None):
            raise ValueError("a projected band needs an independent inner height")
        if self.projected_height is not None and (additional is None or not additional.chains or any(
                not 1 < a.physical_ordinal < len(self.projected_chain) for a in self.projected_height.rim.attempts)):
            raise ValueError("inner height requires both projected orders and enclosed photos")
        if self.projected_band is not None and self.projected_band.columns is not None and not (
                self.projected_band.covers(additional.chains, self.projected_height.measured_height_px)):
            raise ValueError("the measured transverse band must cover both full photo orders")
        if additional is not None and (not self.projected_chain or len(self.ends) != 2
                or self.ends[int(additional.high)].exterior_edge is not None
                or self.ends[int(not additional.high)].exterior_edge is None):
            raise ValueError("a follow-up read needs exactly one unregistered scanner end")
        if (len(self.ends) not in (0, 2) or not (self.original_cells or self.ends)
                or len(self.confirmed) > len(self.original_cells) + len(self.strip_samples)
                or len(self.links) > len(self.original_cells)
                or any(not ray.separate_from_stock for ray in self.confirmed)
                or len({r.high for r in self.terminal_reads}) != len(self.terminal_reads)
                or any(len(self.ends) != 2 or r.exterior_edge_id != self.ends[int(r.high)].exterior_edge
                       or not self.confirmed for r in self.terminal_reads)):
            raise ValueError("partition texture lost its measured cell or stock separation")
        if self.strip_chain_sites and (len(self.strip_chain_sites) != 2 or len(self.strip_chains) != 2
                or any(len(indices) != len(row) or any(type(i) is not int or not 0 <= i < len(self.confirmed)
                       or self.confirmed[i].scene_parent_id != key for i, key in zip(indices, row, strict=True))
                       for indices, row in zip(self.strip_chain_sites, self.strip_chains, strict=True))):
            raise ValueError("ordered texture changed an original scene cell")
        if self.strip_samples or self.strip_chains:
            if (not self.strip_samples or self.ends or self.links or self.regional_chains or self.projected_chain
                    or not self.strip_chains and len(self.confirmed) > len(self.original_cells)
                    or self.terminal_reads or not self.original_cells):
                raise ValueError("signed strip samples cannot replace a scanner contact or an existing sequence")
            if self.strip_chains:
                keys = tuple(parent for chain in self.strip_chains for parent in chain)
                owners = {r.scene_parent_id: (r.ordinal, r.region) for r in self.confirmed}
                if (len(self.strip_chains) != 2 or len(self.strip_chains[0]) < 3
                        or any(not isinstance(key, ObservationId) for key in keys)
                        or len(set(keys)) != len(keys)
                        or any(len(row) != len(self.strip_chains[0]) or any(
                            parent not in owners or owners[parent][0] != i
                            for i, parent in enumerate(row, 1)) for row in self.strip_chains)
                        or any(owners[r.scene_parent_id] != (r.ordinal, r.region) for r in self.confirmed)):
                    raise ValueError("signed strip order requires two complete independent sets of original cells")
        if self.projected_chain:
            from .native_raster_strip_texture import _parents

            count = len(self.projected_chain)
            by_parent = {r.scene_parent_id: r.ordinal for r in self.confirmed}
            if (count < 3 or len(self.ends) != 2 or all(e.exterior_edge is not None for e in self.ends)
                    or self.regional_chains or self.terminal_reads or self.links
                    or len(by_parent) != len(self.confirmed)
                    or len({r.cell for r in self.confirmed}) != len(by_parent)
                    or any(not r.cell.left <= r.trace < r.cell.right for r in self.confirmed)
                    or any(by_parent.get(key) != i for i, key in enumerate(self.projected_chain, 1))
                    or not _parents(self.confirmed, count)):
                raise ValueError("projected photo order lost separate scenes or acquired scanner authority")
            if additional is not None and additional.chains:
                first, second = additional.chains
                original = {r.scene_parent_id: r for r in self.confirmed}
                if (first != tuple(original[key] for key in self.projected_chain)
                        or any(r != original.get(r.scene_parent_id) for r in second[1:-1])
                        or any(r.scene_parent_id in original for r in (second[0], second[-1]))
                        or additional.exterior_id == self.ends[int(not additional.high)].exterior_edge):
                    raise ValueError("independent order changed an original cell or reused an endpoint")
        if self.regional_chains:
            count = len(self.regional_chains[0])
            if (count < 3 or len(self.ends) != 2 or all(end.exterior_edge is not None for end in self.ends)
                    or self.links or self.terminal_reads or len(self.regional_chains) != 2 * SPATIAL_SUPPORT_REGION_COUNT
                    or any(len(row) != count or any(type(k) is not int or not 0 <= k < len(self.confirmed)
                           or self.confirmed[k].ordinal != j or self.confirmed[k].region != i // 2
                           for j, k in enumerate(row, 1)) for i, row in enumerate(self.regional_chains))):
                raise ValueError("terminal photo witnesses lost their separate regional chains")
            owners = {}
            for row in self.regional_chains:
                for k in row:
                    r = self.confirmed[k]
                    if owners.setdefault(r.scene_parent_id, (r.ordinal, r.region)) != (r.ordinal, r.region):
                        raise ValueError("terminal photo chains reused a scene for different regions or photos")

    @property
    def chain_length(self):
        return len(self.regional_chains[0] if self.regional_chains else self.projected_chain)

    @property
    def bound_rays(self):
        if not self.regional_chains:
            return self.confirmed
        # Only the inward-most complete chain endpoint in each region is used.
        last = len(self.regional_chains[0])
        endpoints = {row[0] for row in self.regional_chains[1::2]} | {row[-1] for row in self.regional_chains[::2]}
        return tuple(r for i, r in enumerate(self.confirmed) if 1 < r.ordinal < last or i in endpoints)


def _regional_chains(rays, count, maximum_width, transverse, guard):
    """A complete sequence in each disjoint region, independent of a scanner endpoint."""
    indexes = {r: i for i, r in enumerate(rays)}
    used = {}
    result = []
    for region in range(SPATIAL_SUPPORT_REGION_COUNT):
        local = tuple(ray for ray in rays if ray.region == region)
        for reverse in (False, True):
            chain = separated_scene_rays(local, count, maximum_width, transverse, guard, reverse=reverse)
            if not chain or any(used.setdefault(r.scene_parent_id, (region, r.ordinal)) != (region, r.ordinal)
                                for r in chain):
                return ()
            result.append(tuple(indexes[r] for r in chain))
    return tuple(result)


def _wall_side_cells(inventory, cells, traces, width, transverse, guard):
    """Never read a partial cell or extend the sampling band beyond the nearest photo."""
    parts = inventory.geometry.compartments
    if (inventory.shared_wall_cells or inventory.geometry.unassigned or len(parts) < 3
            or any(part.source_normal_extent_px.width < width for part in parts)):
        return ()
    reach = width - transverse * math.tan(math.radians(SPEC.maximum_measurable_line_angle_degrees)) - guard
    if reach <= 0:
        return ()
    first, last = parts[0], parts[-1]
    a, b = first.source_normal_extent_px.maximum, last.source_normal_extent_px.minimum
    windows = []
    for part, span in ((first, FiniteInterval(a - reach, a)), (last, FiniteInterval(b, b + reach))):
        witnesses = tuple(i for i in part.witness_indices
                          if span.minimum <= cells[i][1].top - .5 < cells[i][1].bottom - .5 <= span.maximum)
        windows.append(replace(part, source_normal_extent_px=span, witness_indices=witnesses))
    return _interior_scene_plan(windows, cells, traces, both_extremes=True)


def _stock_envelopes(query, shape, stock, cores, blocks, work, *, previous_live_bytes=0,
                     strip=None, original=None, measured_hull=None, reference_groups=()):
    """The original narrow-band reads and both transverse scales use the same confirmed donor."""
    windows = stock.normal_windows
    if not windows:
        return None
    if reference_groups:
        if (strip is not None or len(reference_groups) != len(cores)
                or tuple(w for group in reference_groups for w in group) != windows
                or any(not group or any(not a <= x < y <= b for _, x, y in group)
                       for (a, b), group in zip(cores, reference_groups, strict=True))):
            return None
        groups = list(enumerate(reference_groups))
    else:
        selected = tuple(i for i, (first, past) in enumerate(cores)
                         if all(first <= low < high <= past for _, low, high in windows))
        if len(selected) != 1:
            return None
        groups = [(selected[0], windows)]
    if strip is not None:
        groups.extend((i, rows) for i, rows in enumerate(strip.windows) if rows and i != selected[0])
        windows = tuple(item for _, rows in groups for item in rows)
    scale = query.trace_axis_scale_px_per_mm.maximum
    radii = (SPEC.local_window_px(scale)-1)//2, (SPEC.broad_material_window_px(scale)-1)//2
    if radii[0] >= radii[1] or any(not radii[1] <= t < shape[1]-radii[1] for t, _, _ in windows):
        return None
    n = sum(high-low for _, low, high in windows)
    sites = sum(cores[i][1]-cores[i][0] for i, _ in groups)*shape[1]
    visits = 8192 + 32*sites + 128*n*n + 64*n*sum(2*r+1 for r in radii)
    memory = 8192 + 32*sites + 65536*n + 128*(2*radii[1]+1)*n
    if not work.reserve(Stage.FILM_REFERENCE, visits, memory+previous_live_bytes):
        return None
    parts = []
    for index, rows in groups:
        first, past = cores[index]
        pixels = _read_rgb(blocks[index], (past-first, shape[1]))
        parts.extend((pixels[a-first:b-first], t) for t, a, b in rows)
    raw = np.concatenate([part[:, t] for part, t in parts])
    reference = _read_rgb(stock.original_rgb_hex, (n,)) if strip is None else original
    if not np.array_equal(raw, reference):
        raise ValueError("partition texture changed its original film sample")
    planes = [np.asarray(stock.planes) if strip is None else measured_hull]
    ceiling = raw.astype(np.int32).max(axis=0)
    for radius in radii:
        medians = np.concatenate([np.median(part[:, t-radius:t+radius+1], axis=1) for part, t in parts])
        hull = paired_stock_color_planes(medians)
        if not hull:
            return None
        planes.append(np.asarray(hull))
        ceiling = np.maximum(ceiling, medians.max(axis=0))
    return tuple(planes), raw.astype(np.int32).max(axis=0) + NATIVE_CODE, ceiling + 2*NATIVE_CODE


def _texture_plan(inventory, cells, lattice, ends, template, length, guard):
    parts = inventory.geometry.compartments
    interior = parts[1:-1]
    if (len(ends) != 2 or any(end.exterior_edge is None for end in ends)
            or ends[0].exterior_edge == ends[1].exterior_edge):
        return _interior_scene_plan(interior, cells, lattice), ()
    # The outer scanner contact does not measure the aperture. Restrict
    # end cells to the inner width of one photo from the adjoining wall.
    head = max(past for _, past in ends[0].signed_depths) + guard - .5
    tail = length - max(past for _, past in ends[1].signed_depths) - guard - .5
    first = parts[0].source_normal_extent_px.maximum
    last = parts[-1].source_normal_extent_px.minimum
    width = template.frame_width_px
    if not all(width.minimum <= span <= template.pitch_px.maximum
               for span in (first-head, tail-last)):
        return _interior_scene_plan(interior, cells, lattice), ()
    start = replace(parts[0], witness_indices=tuple(i for i in parts[0].witness_indices
                    if cells[i][1].top-.5 >= max(head, first-width.minimum)))
    end = replace(parts[-1], witness_indices=tuple(i for i in parts[-1].witness_indices
                  if cells[i][1].bottom-.5 <= min(tail, last+width.minimum)))
    inside = _interior_scene_plan((start, *interior, end), cells, lattice)
    # In the outer strips, read both extremes on each original ray.
    # These cells need a separate uninterrupted link to an inner observation.
    outside = []
    for part, inner in ((parts[0], start), (parts[-1], end)):
        excluded = set(inner.witness_indices)
        by_trace = {}
        for i in part.witness_indices:
            parent, box = cells[i]
            if i in excluded or box.top-.5 < head or box.bottom-.5 > tail:
                continue
            # A cell crossing the inner limit belongs to neither sample
            # set. Do not use that cell to stand in for the outer strip.
            if ((part.ordinal == 1 and box.bottom-.5 > first-width.minimum)
                    or (part.ordinal != 1 and box.top-.5 < last+width.minimum)):
                continue
            for t in lattice:
                if not box.left <= t < box.right:
                    continue
                pair = by_trace.setdefault(t, [i, i])
                if box.top < cells[pair[0]][1].top:
                    pair[0] = i
                if box.bottom > cells[pair[1]][1].bottom:
                    pair[1] = i
        for trace, pair in sorted(by_trace.items()):
            for i in dict.fromkeys(pair):
                parent, box = cells[i]
                outside.append((part.ordinal, trace, parent, box, spatial_support_region_index(lattice, trace)))
    return inside, tuple(outside)


def _linked_texture(source, inside, outside, stock_ceiling, scanner_floor, guard, work, scratch, replay):
    """Require the entire original ribbon between two verified patches to stay in the scene."""
    table = {}
    for sample in inside:
        table.setdefault((sample.ordinal, sample.trace), []).append(sample)
    plan = []
    for ray in outside:
        options = table.get((ray.ordinal, ray.trace), ())
        if not options:
            continue
        core = min(options, key=lambda item: abs(item.cell.top-ray.cell.top))
        a, b = sorted((ray.cell, core.cell), key=lambda box: box.top)
        left, right = max(a.left, b.left), min(a.right, b.right)
        if (core.scene_parent_id == ray.scene_parent_id or right-left < 2*guard+1
                or not left <= ray.trace < right or a.bottom > b.top):
            continue
        plan.append((ray, a.bottom, b.top, left, right))
    if not plan:
        return (), ()
    sizes = tuple((past-first)*(right-left) for _, first, past, left, right in plan)
    keep = 8192 + 512*len(plan) + 12*sum(sizes)
    if not work.reserve(Stage.INTERIOR_SCENE_READ, 8192 + 128*sum(sizes) + 512*len(plan),
                        scratch + keep + 128*max(sizes), retain=keep):
        return (), ()
    if source is None and len(replay) != len(plan):
        raise ValueError("terminal scene lost its original connecting strips")
    originals, attached = [], []
    for i, (ray, first, past, left, right) in enumerate(plan):
        if source is None:
            encoded = replay[i]
            strip = _read_rgb(encoded, (past-first, right-left))
        else:
            strip = source[first:past, left:right]
            encoded = _rgb_bytes(strip)
        originals.append(encoded)
        if np.all(np.any(strip > stock_ceiling, axis=2)) and np.all(np.any(strip < scanner_floor, axis=2)):
            attached.append(ray)
    return tuple(originals), tuple(attached)


def _texture_supported(patch, column, color, planes, stock_limit, scanner_limit, short, long):
    # Every pixel must lie outside the measured scanner box. On the
    # registered ray require separation in all channels at both scales.
    return (_verified_texture(patch, color, planes[0], stock_limit, scanner_limit)
            and _separated_texture(patch, column, planes, scanner_limit, short, long))


def _separated_texture(patch, column, planes, scanner_limit, short, long):
    if not _read_scene_ray(column, planes, scanner_limit, short, long):
        return False
    return _outside_stock(_uncertain_colors(patch, planes))


def _uncertain_colors(patch, planes):
    """Collect only pixels not already separated by a subset of the same hull."""
    values = patch.reshape(-1, 3)
    for hull in planes:
        subset = hull[np.argmax(hull[:, :3], axis=0)]
        uncertain = _distance(values, subset) <= 2 * NATIVE_CODE
        if np.any(uncertain):
            yield values[uncertain], hull


def _outside_stock(residuals):
    return all(np.min(_distance(values, hull)) > NATIVE_CODE for values, hull in residuals)


def _texture_cells(source, query, inventory, inner, outer, planes, stock_limit, scanner_limit, work, scratch, replay,
                   *, measured=None):
    """Read the paid cells and check any previous observation of the same original patch."""
    plan = inner + outer
    facet_count = sum(map(len, planes))
    scale = query.boundary_axis_scale_px_per_mm.maximum
    short, long = SPEC.transition_gap_px(scale), SPEC.local_window_px(scale)//2
    areas = tuple(box.width * box.height for _, _, _, box, _ in plan)
    lengths = sum(box.height for _, _, _, box, _ in plan)
    keep = 8192 + 2048*len(plan) + 12*(sum(areas)+lengths)
    visits = 8192 + (8192+64*len(planes[0]))*len(plan) + 512*sum(areas)
    memory = scratch + keep + 4096*facet_count + (512 + 32*facet_count + 32*long)*max(areas)
    if not work.reserve(Stage.INTERIOR_SCENE_READ, visits, memory, retain=keep):
        return None
    if source is None and (replay is None or len(replay.original_cells) != len(plan)):
        raise ValueError("paired photo partition lost its paid texture reads")
    if measured is None:
        measured = {(box, parent): color for box, parent, color in inventory.original_medians}
    samples, pending = [], []
    for i, (ordinal, trace, parent, box, region) in enumerate(plan):
        if source is None:
            encoded = replay.original_cells[i]
            patch = _read_rgb(encoded, (box.height, box.width))
        else:
            patch = source[box.top:box.bottom, box.left:box.right]
            encoded = _rgb_bytes(patch)
        samples.append(encoded)
        median = np.median(patch.reshape(-1, 3), axis=0)
        if not np.array_equal(median, measured.get((box, parent), median)):
            raise ValueError("partition texture disagrees with a registered original cell")
        column = patch[:, trace-box.left]
        # The original ray must clear the scanner floor at every pixel.
        # Keep even rejected samples for the separate joint-colour check.
        if (len(column) >= long and np.all(column < scanner_limit)
                and _verified_texture(patch, median, planes[0], stock_limit, scanner_limit)):
            pending.append(i)
    visits = sum((32+32*facet_count)*areas[i]+(256+96*facet_count+64*long)*plan[i][3].height
                 for i in pending)
    if pending and not work.reserve(Stage.INTERIOR_SCENE_READ, visits, memory-keep):
        return None
    confirmed, candidates = [], []
    for i in pending:
        ordinal, trace, parent, box, region = plan[i]
        patch = (_read_rgb(samples[i], (box.height, box.width)) if source is None
                 else source[box.top:box.bottom, box.left:box.right])
        column = patch[:, trace-box.left]
        if _separated_texture(patch, column, planes, scanner_limit, short, long):
            target = confirmed if i < len(inner) else candidates
            target.append(GuardedSceneRay(ordinal, trace, parent, box, region, _rgb_bytes(column), True))
    return tuple(samples), confirmed, candidates


def measure_paired_partition_texture(source, shape, query, occupancy, inventory, walls, cores,
                                     blocks, stock, work, *, template, edges, raw, all_edges, bands, cross_traces=(),
                                     replay=None, head_reader=None):
    """Read and replay independent positive texture. Never infer a boundary from an empty cell."""
    parts = inventory.geometry.compartments
    if (len(parts) < 3 or len(walls) != len(parts)-1 or any(len(w.sides) != 2 for w in walls)):
        return None
    n, k = occupancy.occupied_cell_count, len(query.trace_positions_px)
    planning = 8192 + 256*(n*(2*k+1) + len(parts)*k + len(walls)*len(stock.normal_windows) + len(edges))
    scratch = 16384 + 768*n + 32768*len(parts)*k + 4096*len(stock.planes)
    if not work.reserve(Stage.GUARDED_SCENE_RAYS, planning, scratch):
        return None
    samples = _stock_envelopes(query, shape, stock, cores, blocks, work)
    if samples is None:
        return None
    planes, stock_limit, stock_ceiling = samples
    scratch += 256*sum(map(len, planes[1:]))
    if scratch > work.remaining_bytes:
        return None
    cells = _scene_candidate_cells(occupancy, (), query, source_limits=(0, shape[0]))
    # A half-step is a new read on the same source, not an independent vote.
    traces = query.trace_positions_px
    middle = tuple((a+b)//2 for a, b in zip(traces, traces[1:]) if b-a > 1)
    lattice = tuple(sorted((*traces, *middle)))
    sides = tuple(side for wall in walls for side in wall.sides)
    scanner_limit = np.min([side.outward_rgb_minimum for side in sides], axis=0) - NATIVE_CODE
    upper = np.max([side.outward_rgb_maximum for side in sides], axis=0) + NATIVE_CODE
    ends = _terminal_reads(source, shape, lattice, query, template, edges, raw,
                           (scanner_limit, upper), work, scratch, replay)
    guard = SPEC.transition_gap_px(query.boundary_axis_scale_px_per_mm.maximum)
    inner, outer = _texture_plan(inventory, cells, lattice, ends, template, shape[0], guard)
    # When an optical end cannot be registered, the terminal portion of the
    # compartment is not an aperture. Keep only witnesses demonstrably
    # separate from every adjacent photograph in complete regional chains.
    regional = len(ends) == 2 and any(end.exterior_edge is None for end in ends)
    if regional:
        half = SPEC.local_window_px(query.boundary_axis_scale_px_per_mm.maximum) // 2
        count = len(parts)
        size = n + 32 * k * count
        retained = 4096 + 1024 * count
        if work.reserve(Stage.INTERIOR_SCENE_PLAN, 8192 + 256 * size,
                        scratch + retained + 1024 * size, retain=retained):
            outer = _wall_side_cells(inventory, cells, traces, template.frame_width_px.minimum, shape[1], half)
            scratch += 1024 * size
    if not inner and not outer:
        return PairedPartitionTexture(ends, (), ()) if ends else None
    reads = _texture_cells(source, query, inventory, inner, outer, planes, stock_limit, scanner_limit,
                           work, scratch, replay)
    if reads is None:
        return PairedPartitionTexture(ends, (), ()) if ends else None
    samples, confirmed, candidates = reads
    if regional:
        verified = (*confirmed, *candidates)
        chains = _regional_chains(verified, count, template.frame_width_px.maximum, shape[1], half) if candidates else ()
        result = PairedPartitionTexture(ends, samples, verified if chains else tuple(confirmed), regional_chains=chains)
        if (not verified and outer and len(parts) == template.count and edges
                and all(e.reference_trace_px == (shape[1]-1)*.5 for e in edges)):
            sequence = projected_texture(query, shape, walls, blocks, inner+outer, samples, planes,
                                         stock_limit, template.frame_width_px, work, scratch)
            if sequence:
                selected, chain, _, limits = sequence
                result = PairedPartitionTexture(ends, samples, selected, projected_chain=chain)
                extended = measure_projected_ends(source, shape, query, lattice, result, inner+outer, cells,
                    inventory, (scanner_limit, upper), optical_compartment_kernels(query), template.frame_width_px,
                    edges, raw, planes, stock_limit, limits, work, scratch,
                    None if replay is None else replay.projected_ends)
                if extended is not None:
                    result = replace(result, projected_ends=extended)
                    if extended.chains:
                        height = measure_projected_height(source, shape, query, template, cross_traces,
                            inventory.geometry, walls, planes, stock_limit, limits, work, scratch,
                            None if replay is None else replay.projected_height)
                        saved = None if replay is None else replay.projected_band
                        band = measure_projected_band(source, shape, query, walls, extended.chains, height, work,
                                                      saved, head_reader=head_reader, texture=result)
                        result = replace(result, projected_height=height, projected_band=band)
                        width = measure_projected_width(source, shape, query, template, result, walls, blocks,
                            planes, stock_limit, limits, work, None if replay is None else replay.projected_width)
                        result = replace(result, projected_width=width)
                        scene = measure_connected_scene(source, query, result, planes, stock_limit, limits, work,
                            None if replay is None else replay.connected_scene)
                        result = replace(result, connected_scene=scene)
                        if scene is not None and scene.sites and width is not None and width.evidence is not None:
                            sites = projected_wall_scenes(query, template, result, walls, inner+outer,
                                                          planes, stock_limit, limits, work)
                            result = replace(result, wall_scenes=sites)
        if source is None and result != replay:
            raise ValueError("original strip lost a regional scene or separation chain")
        return result
    links, attached = _linked_texture(source, confirmed, candidates, stock_ceiling, scanner_limit,
                                      guard, work, scratch, () if replay is None else replay.links)
    observations = (*confirmed, *attached)
    terminals = measure_paired_terminals(source, shape, query, lattice, len(parts), ends, observations, all_edges,
        bands, raw, stock, work, scratch, replay=() if replay is None else replay.terminal_reads)
    result = PairedPartitionTexture(ends, samples, observations, links, terminals)
    if source is None and result != replay:
        raise ValueError("paired photo partition changed its complete texture evidence")
    return result
