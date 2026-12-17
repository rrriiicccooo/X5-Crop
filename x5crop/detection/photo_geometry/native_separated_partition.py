"""Prove distinct scene identities between stock walls even with spare film at an end."""

from dataclasses import dataclass, replace

import numpy as np

from ...domain import FiniteInterval, ObservationId
from .model import NATIVE_CODE, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC
from .native_aperture_raster import _scene_candidate_cells
from .native_aperture_rim import NativeRimHeightRead
from .native_clipped_optical_ordinals import _read_rgb, _rgb_bytes
from .native_compartment_work import NativeCompartmentStage as Stage
from .native_film_material import paired_stock_color_planes
from .native_guarded_scene_rays import GuardedSceneRay, _interior_scene_plan, separated_scene_rays
from .native_paired_partition_texture import PairedScanEnd, _terminal_reads, _texture_cells
from .native_paired_roles import paired_scene_parents
from .native_separated_regions import SeparatedRegionRead, read_separated_regions
from .native_separated_contact import TerminalSceneLink
from .native_separated_coverage import SeparatedScan, measure_separated_scan
from .native_uniform_scan_end import UniformScanEnd


@dataclass(frozen=True, slots=True)
class SeparatedPartitionRead:
    ends: tuple[PairedScanEnd, ...]
    donor_rgb_hex: str = ""
    original_cells: tuple[str, ...] = ()
    confirmed: tuple[GuardedSceneRay, ...] = ()
    chain: tuple[ObservationId, ...] = ()
    regional: SeparatedRegionRead | None = None
    uniform_ends: tuple[UniformScanEnd, ...] = ()
    links: tuple[TerminalSceneLink, ...] = ()
    rim: NativeRimHeightRead | None = None
    scan: SeparatedScan | None = None

    @property
    def measured_width(self):
        return self.links[0].width if len(self.links) == 1 else None

    def __post_init__(self):
        if self.scan is not None and (self.rim is None or self.rim.measured_height_px is None):
            raise ValueError("separated scan lacks its measured height")
        if self.rim is not None and self.measured_width is None:
            raise ValueError("measured height lost its independent photo scopes")
        if self.uniform_ends and (self.regional is None or not self.regional.chains or len(self.ends) != 2
                or len({u.high for u in self.uniform_ends}) != len(self.uniform_ends)
                or any(u.edge_id != self.ends[int(u.high)].exterior_edge for u in self.uniform_ends)):
            raise ValueError("a uniform terminal field needs the complete measured photo sequence")
        if self.links:
            if (len({r.high for r in self.links}) != len(self.links)
                    or not {r.high for r in self.links} <= {u.high for u in self.uniform_ends}
                    or any(r.ordinal != (len(self.chain) if link.high else 1) for link in self.links
                           for r in link.anchors)):
                raise ValueError("a terminal link must belong to its measured spare-film end")
            parents = (*self.chain, *(r.scene_parent_id for c in (*self.regional.chains, self.regional.leading)
                                      for r in c), *(r.scene_parent_id for link in self.links for r in link.anchors),
                       *(link.continuation.ray.scene_parent_id for link in self.links if link.continuation))
            if len(set(parents)) != len(parents):
                raise ValueError("terminal links must preserve separate scene identities")
        if self.regional is not None and (not self.chain or self.regional.chains and (
                len(self.regional.chains[0]) != len(self.chain)
                or set(self.chain).intersection(r.scene_parent_id for c in (*self.regional.chains, self.regional.leading)
                                             for r in c))):
            raise ValueError("additional regional reads must preserve the original full chain")
        if (len(self.ends) != 2 or len(self.confirmed) > len(self.original_cells)
                or self.original_cells and not self.donor_rgb_hex
                or any(not ray.separate_from_stock for ray in self.confirmed)
                or self.chain and (len(self.chain) < 3 or len(set(self.chain)) != len(self.chain)
                    or any(end.exterior_edge is None for end in self.ends)
                    or self.ends[0].exterior_edge == self.ends[1].exterior_edge
                    or not set(enumerate(self.chain, 1)) <= {(r.ordinal, r.scene_parent_id) for r in self.confirmed})):
            raise ValueError("separate photos require distinct original scenes and two measured scanner ends")


def common_exterior(walls):
    if len(walls) < 2 or any(not w.used_optical_rails or w.exterior_anchor is None for w in walls):
        return None
    colors = {w.exterior_anchor.exterior_rgb for w in walls}
    return next(iter(colors)) if len(colors) == 1 else None


def _scene_chain(rays, count, maximum_width, transverse, guard):
    return tuple(r.scene_parent_id for r in separated_scene_rays(rays, count, maximum_width, transverse, guard))


def _sampling_regions(parts, ends, length, template, gap):
    """Limit the search near the first and last wall. These are never aperture limits."""
    if (len(ends) != 2 or any(e.exterior_edge is None for e in ends)
            or ends[0].exterior_edge == ends[1].exterior_edge):
        return ()
    head = max(past for _, past in ends[0].signed_depths) + gap - .5
    tail = length - max(past for _, past in ends[1].signed_depths) - gap - .5
    first = parts[0].source_normal_extent_px.maximum
    last = parts[-1].source_normal_extent_px.minimum
    width = template.frame_width_px.minimum
    if (min(first-head, tail-last) < width or max(first-head, tail-last) <= template.pitch_px.maximum
            or any(p.source_normal_extent_px.width < width for p in parts[1:-1])):
        return ()
    return (FiniteInterval(first-width, first), *(p.source_normal_extent_px for p in parts[1:-1]),
            FiniteInterval(last, last+width))


def _donor(source, shape, query, stock, work, scratch, replay, *, point_reference=False):
    """Re-read a wider ribbon around the same donor, checking the full overlapping RGB."""
    scale = query.trace_axis_scale_px_per_mm.maximum
    inner = (SPEC.local_window_px(scale)-1)//2
    outer = (SPEC.broad_material_window_px(scale)-1)//2
    windows = stock.normal_windows
    if (stock.sample_radius != (0 if point_reference else inner) or inner >= outer or not windows
            or any(not outer <= t < shape[1]-outer or not 0 <= a < b <= shape[0] for t, a, b in windows)):
        return "", (), None
    rows = sum(b-a for _, a, b in windows)
    sites = rows*(2*outer+1)
    keep = 8192 + 12*sites
    if not work.reserve(Stage.FILM_REFERENCE, 8192 + 128*rows*rows + 256*sites,
                        scratch + keep + 65536*rows + 256*sites, retain=keep):
        return "", (), None
    if source is None:
        if replay is None:
            raise ValueError("separated photo scenes lost their original color reference")
        encoded = replay.donor_rgb_hex
        pixels = _read_rgb(encoded, (rows, 2*outer+1))
    else:
        pixels = np.concatenate([source[a:b, t-outer:t+outer+1] for t, a, b in windows])
        encoded = _rgb_bytes(pixels)
    center = pixels[:, outer-inner:outer+inner+1]
    original = center[:, inner:inner+1] if point_reference else center
    if not np.array_equal(original, _read_rgb(stock.original_rgb_hex, original.shape[:2])):
        raise ValueError("separated photo scenes changed their measured film donor")
    planes = [np.asarray(stock.planes)]
    for sample in (center, pixels):
        hull = paired_stock_color_planes(np.median(sample, axis=1))
        if not hull:
            return encoded, (), None
        planes.append(np.asarray(hull))
    return encoded, tuple(planes), original.max(axis=(0, 1)).astype(np.int32) + NATIVE_CODE


def measure_separated_partition(source, shape, query, occupancy, inventory, walls, stock, template,
                               edges, raw, roles, work, *, stripe_medians, masks, measurements, cross_traces,
                               limits, verify_stock_mask=None, replay=None):
    """Only a complete original chain can prompt further checks of already bound roles."""
    geometry = inventory.geometry
    parts = geometry.compartments
    count = len(parts)
    if (count < 3 or count != template.count or len(walls) != count-1 or inventory.shared_wall_cells
            or stock.sample_radius != (SPEC.local_window_px(query.trace_axis_scale_px_per_mm.maximum)-1)//2
            or geometry.unassigned or any(a.source_normal_extent_px != b.source_normal_extent_px
                for a, b in zip(parts, roles.compartments, strict=True))
            or max(parts[0].source_normal_extent_px.width, parts[-1].source_normal_extent_px.width)
            <= template.pitch_px.maximum):
        return None, roles
    exterior = common_exterior(walls)
    if exterior is None:
        return None, roles
    traces = query.trace_positions_px
    n, k = occupancy.occupied_cell_count, len(traces)
    planning = 8192 + 256*(n*(2*k+1) + 16*count*k + len(stock.normal_windows) + len(edges))
    scratch = 16384 + 1024*n + 32768*count*k + 4096*len(stock.planes)
    if not work.reserve(Stage.GUARDED_SCENE_RAYS, planning, scratch):
        return None, roles
    middle = tuple((a+b)//2 for a, b in zip(traces, traces[1:]) if b-a > 1)
    lattice = tuple(sorted((*traces, *middle)))
    scanner = np.asarray(exterior, dtype=np.int32)
    scanner_limits = (scanner-NATIVE_CODE, scanner+NATIVE_CODE)
    ends = _terminal_reads(source, shape, lattice, query, template, edges, raw, scanner_limits, work, scratch, replay)
    if not ends:
        return None, roles
    result = SeparatedPartitionRead(ends)
    scale = query.boundary_axis_scale_px_per_mm.maximum
    regions = _sampling_regions(parts, ends, shape[0], template, SPEC.transition_gap_px(scale))
    if not regions:
        return result, roles
    cells = _scene_candidate_cells(occupancy, (), query, source_limits=(0, shape[0]))
    # Sampling changes neither the original material partition nor its protected extents.
    selected = tuple(replace(part, source_normal_extent_px=span, witness_indices=tuple(
        i for i in part.witness_indices if cells[i][1].top-.5 >= span.minimum
        and cells[i][1].bottom-.5 <= span.maximum)) for part, span in zip(parts, regions, strict=True))
    plan = _interior_scene_plan(selected, cells, traces, both_extremes=True)
    if len({row[0] for row in plan}) != count:
        return result, roles
    encoded, planes, stock_limit = _donor(source, shape, query, stock, work, scratch, replay)
    result = replace(result, donor_rgb_hex=encoded)
    if not planes:
        return result, roles
    scratch += 256*sum(map(len, planes[1:]))
    read = _texture_cells(source, query, inventory, plan, (), planes, stock_limit, scanner_limits[0], work, scratch, replay)
    if read is None:
        return result, roles
    samples, confirmed, _ = read
    result = replace(result, original_cells=samples, confirmed=tuple(confirmed))
    parents = paired_scene_parents(result, parts)
    if not parents:
        return result, roles
    chain = _scene_chain(confirmed, count, template.frame_width_px.maximum, shape[1], SPEC.local_window_px(scale)//2)
    if not chain:
        return result, roles
    result = replace(result, chain=chain)
    if edges and all(e.reference_trace_px == (shape[1]-1)*.5 for e in edges):
        result = read_separated_regions(source, shape, query, inventory, selected, cells, plan, result,
            parents, template, (planes, stock_limit, scanner_limits[0]), work, scratch, replay,
            edges=edges, raw=raw, stock=stock, stripe_medians=stripe_medians, masks=masks, walls=walls,
            measurements=measurements, cross_traces=cross_traces)
        scan = measure_separated_scan(source, shape, query, template, result, walls, roles, planes[0], stock_limit,
                                      work, None if replay is None else replay.scan, limits, verify_stock_mask)
        result = replace(result, scan=scan)
    return result, replace(roles, paired_scene_parents=parents)
