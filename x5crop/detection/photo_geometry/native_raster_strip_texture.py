"""Positive photo texture behind stock walls reaching the TIFF edge."""

from bisect import bisect_left
from dataclasses import dataclass, replace
import math

import numpy as np

from ...domain import FiniteInterval, ObservationId
from .model import (NATIVE_CODE, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC,
                    SPATIAL_SUPPORT_REGION_COUNT, spatial_support_region_index)
from .native_aperture_raster import _scene_candidate_cells
from .native_aperture_rim import NativeRimHeightRead
from .native_clipped_optical_ordinals import _read_rgb, _rgb_bytes
from .native_compartment_work import NativeCompartmentStage as Stage
from .native_guarded_scene_rays import GuardedSceneRay
from .native_paired_partition_texture import _stock_envelopes, _texture_cells
from .native_raster_divider_contact import coherent_raster_contacts
from .native_raster_rim_height import measure_raster_rim_height
from .native_raster_scene_neighborhood import SceneNeighborhood, supplement_raster_scenes
from .native_raster_stock_flanks import StockFlankRead, measure_stock_flanks
from .native_scanner_stock_partition import ScannerStockPartitionRead, read_stock_ends
from .native_signed_stripe_plan import SignedStripePlan
from .native_terminal_rim_measurement import TerminalRimHeightRead, measure_terminal_rims


@dataclass(frozen=True, slots=True)
class RasterStripTexture:
    edge_rgb_hex: str
    ends: ScannerStockPartitionRead | None = None
    original_cells: tuple[str, ...] = ()
    confirmed: tuple[GuardedSceneRay, ...] = ()
    scene_parents: tuple[ObservationId, ...] = ()
    rim_height: NativeRimHeightRead | TerminalRimHeightRead | None = None
    stock_flanks: tuple[StockFlankRead, ...] = ()
    signed_plan: SignedStripePlan | None = None
    neighborhoods: tuple[SceneNeighborhood, ...] = ()

    def __post_init__(self):
        if self.stock_flanks and (not self.scene_parents or not self.ends
                or len({(f.ordinal, f.high) for f in self.stock_flanks}) != len(self.stock_flanks)
                or any(f.ordinal >= len(self.ends.photo_limits) for f in self.stock_flanks)):
            raise ValueError("film contacts require a unique side of a verified interior photo")
        if self.rim_height is not None and (not self.scene_parents
                or not isinstance(self.rim_height, (NativeRimHeightRead, TerminalRimHeightRead))
                or isinstance(self.rim_height, TerminalRimHeightRead) and self.signed_plan is None):
            raise ValueError("raster height requires the complete measured scene partition")
        extra = tuple((row.selected, row.selected_id) for row in self.neighborhoods if row.selected is not None)
        if (self.neighborhoods and (self.signed_plan is None or not self.original_cells)
                or extra and tuple((r.cell, r.scene_parent_id) for r in self.confirmed[-len(extra):]) != extra
                or self.signed_plan is not None and self.ends and self.ends.shared_contacts):
            raise ValueError("direct stock contacts lost their original scene neighborhoods")
        if (not self.edge_rgb_hex or self.original_cells and (not self.ends or not self.ends.photo_limits)
                or len(self.confirmed) > len(self.original_cells) + len(extra)
                or len({r.scene_parent_id for r in self.confirmed}) != len(self.confirmed)
                or any(not r.separate_from_stock for r in self.confirmed)
                or self.scene_parents and (not self.confirmed or not self.ends
                    or not self.ends.shared_contacts and self.signed_plan is None
                    or len(self.scene_parents) != SPATIAL_SUPPORT_REGION_COUNT * len(self.ends.photo_limits)
                    or self.scene_parents != _parents(self.confirmed, len(self.ends.photo_limits)))):
            raise ValueError("clipped stock lost its measured scanner edge, ends or original photo scenes")


def _parents(rays, count):
    parents = {}
    for ray in rays:
        parents.setdefault((ray.ordinal, ray.region), ray.scene_parent_id)
    keys = tuple((i, k) for i in range(1, count+1) for k in range(SPATIAL_SUPPORT_REGION_COUNT))
    if set(parents) != set(keys) or len(set(parents.values())) != len(keys):
        return ()
    return tuple(parents[k] for k in keys)


def shared_photo_extents(ends):
    """Every clipped contact stays in both neighboring domains, including for width counterproofs."""
    extents = list(ends.photo_limits)
    for i, band in ends.shared_contacts:
        if (not 1 <= i < len(extents) or not extents[i-1].maximum <= band.minimum
                < band.maximum <= extents[i].minimum):
            return ()
        extents[i-1] = FiniteInterval(extents[i-1].minimum, band.maximum)
        extents[i] = FiniteInterval(band.minimum, extents[i].maximum)
    return tuple(extents)


def _central_cells(parts, cells, traces, extents, reach):
    """Use only whole cells inside the intersection of all placements of a minimum-width photo."""
    plan = []
    regions = {t: spatial_support_region_index(traces, t) for t in traces}
    for part, span in zip(parts, extents, strict=True):
        groups = {}
        for index in part.witness_indices:
            parent, box = cells[index]
            if not span.maximum-reach < box.top-.5 < box.bottom-.5 < span.minimum+reach:
                continue
            j = bisect_left(traces, box.left)
            if j == len(traces) or traces[j] >= box.right:
                continue
            t = traces[j]
            sample = (part.ordinal, t, parent, box, regions[t])
            best = groups.setdefault(t, {})
            for key, value in enumerate((box.top, abs((box.bottom+box.top-1)*.5-span.center), -box.bottom)):
                if key not in best or value < best[key][0]:
                    best[key] = value, sample
        for t in sorted(groups):
            plan.extend(dict.fromkeys(sample for _, sample in groups[t].values()))
    return tuple(plan)


def separate_adjacent_scenes(rays, count, maximum_span):
    """Each adjacent pair has whole positive cells too far apart to belong to one tilted photo."""
    first = [math.inf] * count
    last = [-math.inf] * count
    for r in rays:
        i = r.ordinal-1
        first[i] = min(first[i], r.cell.bottom)
        last[i] = max(last[i], r.cell.top)
    return all(b-a > maximum_span + 1e-7 for a, b in zip(first, last[1:]))


def _distinct_scenes(rays, count, maximum_span):
    parents = _parents(rays, count)
    return parents if parents and separate_adjacent_scenes(rays, count, maximum_span) else ()


def measure_raster_strip_texture(source, shape, query, occupancy, inventory, partition, contacts, cores, blocks,
                                 stock, template, work, *, cross_traces=(), kernels=None, signed_plan=None, replay=None):
    """Bind history to measured interior scenes only. Never supply a terminal role or a crop limit."""
    count = template.count
    parts = inventory.geometry.compartments
    if (len(contacts) != count-1 or len(parts) != count or len(partition.compartments) != count
            or partition.unassigned or inventory.shared_wall_cells or not coherent_raster_contacts(contacts)
            or any(c.narrow_exterior or c.second_exterior_depths for c in contacts)
            or (signed_plan is None) != any(c.clipped for c in contacts)
            or any(a.source_normal_extent_px != b.source_normal_extent_px
                   for a, b in zip(parts, partition.compartments, strict=True))):
        return None

    length, transverse = shape
    palette = contacts[0].opposite_exterior_rgb
    keep = 8192 + 12*length + 1024*count
    if not work.reserve(Stage.SCANNER_STOCK_WALLS, 8192 + 64*length + 1024*count,
                        keep + 32*length, retain=keep):
        return None
    if source is None:
        if replay is None:
            raise ValueError("clipped stock lost its original continuous scanner edge")
        edge = _read_rgb(replay.edge_rgb_hex, (length,))
    else:
        if source.dtype != np.uint16 or source.shape != (length, transverse, 3):
            raise ValueError("clipped stock requires the complete original RGB raster")
        edge = source[:, 0 if contacts[0].raster_increasing else -1]
    result = RasterStripTexture(_rgb_bytes(edge), signed_plan=signed_plan)
    if not np.all(edge == palette):
        return result

    width = template.frame_width_px
    ends = read_stock_ends(source, query, shape, partition, contacts, palette, width.minimum, work,
        replay=None if replay is None else replay.ends, continuous_edge=0 if contacts[0].raster_increasing else -1)
    result = replace(result, ends=ends)
    if ends is None or not ends.photo_limits:
        return result
    extents = shared_photo_extents(ends)
    if not extents or any(not width.minimum <= s.width <= template.pitch_px.maximum for s in extents):
        return result

    traces = query.trace_positions_px
    n, k = occupancy.occupied_cell_count, len(traces)
    plan_cost = 8192 + 128*n*(k+2) + 4096*count*k + 256*len(stock.normal_windows)
    scratch = 16384 + 1024*n + 32768*count*k + 4096*len(stock.planes)
    if not work.reserve(Stage.GUARDED_SCENE_RAYS, plan_cost, scratch):
        return result
    samples = _stock_envelopes(query, shape, stock, cores, blocks, work)
    if samples is None:
        return result
    planes, stock_limit, _ = samples
    scratch += 256*sum(map(len, planes[1:]))
    scale = query.boundary_axis_scale_px_per_mm.maximum
    offset = transverse*math.tan(math.radians(SPEC.maximum_measurable_line_angle_degrees)) + SPEC.local_window_px(scale)//2
    cells = _scene_candidate_cells(occupancy, (), query, source_limits=(0, length))
    plan = _central_cells(parts, cells, traces, extents, width.minimum-offset)
    if len({row[0] for row in plan}) != count:
        return result
    scanner = np.asarray(palette, dtype=np.int32) - NATIVE_CODE
    read = _texture_cells(source, query, inventory, plan, (), planes, stock_limit, scanner, work, scratch, replay)
    if read is None:
        return result
    original, verified, _ = read
    unique = {}
    for ray in verified:
        unique.setdefault(ray.scene_parent_id, ray)
    rays = tuple(unique.values())
    registered = rays
    separation = width.maximum + 2*offset
    parents = _distinct_scenes(rays, count, separation)
    neighborhoods = ()
    if signed_plan is not None and not parents:
        neighborhoods, extra = supplement_raster_scenes(source, shape, query, inventory, cells, extents,
            width.minimum-offset, separation, rays, planes, stock_limit, scanner, work, scratch,
            None if replay is None else replay.neighborhoods)
        rays += extra
        parents = _distinct_scenes(rays, count, separation)
    rim = None
    saved = None if replay is None else replay.rim_height
    terminal = saved if isinstance(saved, TerminalRimHeightRead) else None
    if parents and cross_traces and kernels is not None:
        rim = measure_raster_rim_height(source, query, transverse, cross_traces, extents, width.minimum-offset,
            template, contacts[0], planes, kernels, work, replay=saved if terminal is None else terminal.interior)
    flanks = ()
    if parents and kernels is not None:
        flanks = measure_stock_flanks(source, shape, contacts, cores, blocks, registered, traces, kernels, planes,
            stock_limit, scanner, work, replay=None if replay is None else replay.stock_flanks)
    if signed_plan is not None and rim is not None:
        rim = measure_terminal_rims(source, query, transverse, cross_traces, extents, width.minimum-offset,
            template, contacts, cores, blocks, planes, kernels, work, rim, terminal)
    return replace(result, original_cells=original, confirmed=rays, scene_parents=parents, rim_height=rim,
                   stock_flanks=flanks, neighborhoods=neighborhoods)
