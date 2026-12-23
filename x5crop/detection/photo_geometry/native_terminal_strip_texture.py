"""Confirm separate scenes on both sides of every stock wall when a terminal photo is short."""

from dataclasses import dataclass, replace
import math

import numpy as np

from ...domain import FiniteInterval, ObservationId
from .model import BoundaryEvidenceState, NATIVE_CODE, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC, SPATIAL_SUPPORT_REGION_COUNT
from .native_aperture_raster import _scene_candidate_cells
from .native_clipped_optical_ordinals import _read_rgb, _rgb_bytes
from .native_compartment_work import NativeCompartmentStage as Stage
from .native_guarded_divider_scenes import _scene_structure
from .native_guarded_scene_rays import DarkSurround, GuardedSceneRay, _interior_scene_plan, _read_scene_ray
from .native_paired_partition_texture import _outside_stock, _stock_envelopes, _uncertain_colors
from .native_raster_strip_texture import _distinct_scenes, _parents
from .native_terminal_cross import TransverseStrip, transverse_strips
from .observation_types import BoundaryEdgeMeasurementBasis as Basis, BoundaryEdgeObservation


@dataclass(frozen=True, slots=True)
class TerminalMaterialLine:
    edge: BoundaryEdgeObservation
    query_id: str
    positions: tuple[FiniteInterval, ...]

    def __post_init__(self):
        e = self.edge
        if (not self.query_id or not self.positions or e.measurement_basis != Basis.BROAD_MATERIAL_TRACE
                or len(self.positions) != len(e.trace_coordinates_px) or len(self.positions) != len(e.transition_ids)
                or tuple(sorted(set(e.trace_coordinates_px))) != e.trace_coordinates_px
                or len(set(e.transition_ids)) != len(self.positions) or e.sequence_connection_constraint is not None
                or e.physical_line_region is None or e.full_direction_interval_degrees is None
                or e.aggregate_support_id is not None or e.native_broad_supports or e.added_regional_tone_role is not None
                or e.evidence_state != BoundaryEvidenceState.SUPPORT or e.polarity not in (-1, 1)):
            raise ValueError("material counterproof requires the complete original broad line")


@dataclass(frozen=True, slots=True)
class TerminalStripTexture:
    original_cells: tuple[str, ...]
    confirmed: tuple[GuardedSceneRay, ...] = ()
    chain: tuple[ObservationId, ...] = ()
    scene_parents: tuple[ObservationId, ...] = ()
    material_lines: tuple[TerminalMaterialLine, ...] = ()
    transverse: tuple[TransverseStrip, ...] = ()

    def __post_init__(self):
        if not self.original_cells or len(self.confirmed) > len(self.original_cells):
            raise ValueError("short terminal strip lost its original scene cells")
        if not self.chain and not self.confirmed and not self.scene_parents and not self.material_lines and not self.transverse:
            return
        n = len(self.chain)
        selected = {r.scene_parent_id: r.ordinal for r in self.confirmed}
        if (n < 3 or len(selected) != len(self.confirmed) or len({r.cell for r in self.confirmed}) != len(selected)
                or len({line.edge.observation_id for line in self.material_lines}) != len(self.material_lines)
                or any(not r.separate_from_stock or not r.cell.left <= r.trace < r.cell.right for r in self.confirmed)
                or any(selected.get(key) != i for i, key in enumerate(self.chain, 1))
                or len(self.scene_parents) != n * SPATIAL_SUPPORT_REGION_COUNT
                or self.scene_parents != _parents(self.confirmed, n)):
            raise ValueError("short terminal strip needs distinct scenes in every region and an ordered chain")


def _full_material_lines(query, measurements, edges, work):
    """Only the original two-scale response at every native trace can contradict a terminal binding."""
    traces = query.trace_positions_px
    items = sum(len(m.broad_material_transitions) for m in measurements)
    inputs = sum(1 + len(e.transition_ids) for e in edges)
    keep = 4096 + 256*inputs
    if not work.reserve(Stage.MATERIAL_FACE_PLAN, 8192 + 128*(items+inputs+len(measurements)*len(traces)),
                        keep + 16384 + 512*(items+inputs), retain=keep):
        return ()
    peaks = {}
    for measurement in measurements:
        q = measurement.query
        if (measurement.coverage.complete and q.trace_positions_px == traces
                and q.lane_id == query.lane_id and q.boundary_axis == query.boundary_axis
                and q.boundary_axis_scale_px_per_mm == query.boundary_axis_scale_px_per_mm
                and q.trace_axis_scale_px_per_mm == query.trace_axis_scale_px_per_mm):
            for point in measurement.broad_material_transitions:
                if point.query_id == measurement.query.query_id and point.native_broad_luma:
                    if point.transition_id in peaks:
                        return ()
                    peaks[point.transition_id] = point
    lines = []
    for edge in edges:
        if (edge.measurement_basis != Basis.BROAD_MATERIAL_TRACE or edge.trace_coordinates_px != traces
                or edge.evidence_state != BoundaryEvidenceState.SUPPORT or edge.polarity not in (-1, 1)
                or edge.sequence_connection_constraint is not None or edge.physical_line_region is None
                or edge.full_direction_interval_degrees is None or edge.aggregate_support_id is not None
                or edge.native_broad_supports or edge.added_regional_tone_role is not None):
            continue
        rows = tuple(peaks.get(key) for key in edge.transition_ids)
        if (not rows or any(r is None or r.polarity != edge.polarity for r in rows)
                or len({r.query_id for r in rows}) != 1 or tuple(r.trace_coordinate_px for r in rows) != traces):
            continue
        lines.append(TerminalMaterialLine(edge, rows[0].query_id, tuple(r.physical_position_interval_px for r in rows)))
    return tuple(lines)


def _separate_photos(samples, rays, count, width, transverse, guard):
    sequence = projected_scene_sequence(rays, count, width, transverse, guard)
    return TerminalStripTexture(samples, *sequence) if sequence else TerminalStripTexture(samples)


def projected_scene_chain(rays, count, width, transverse, guard, *, reverse=False, interior=None):
    """Find one ordered set of disjoint measured cells after full angular projection."""
    angle = math.radians(SPEC.maximum_measurable_line_angle_degrees)
    slope = math.tan(angle)
    maximum = width.maximum / math.cos(angle)
    groups = [[] for _ in range(count)]
    for r in rays:
        box = r.cell
        if not (1 <= r.ordinal <= count and 0 <= box.left <= r.trace < box.right <= transverse
                and r.separate_from_stock):
            return ()
        # Project the entire closed pixel cell to the common midline.
        # Each side may independently take either extreme angle.
        delta = max(abs(box.left - transverse*.5), abs(box.right - transverse*.5))*slope + guard
        if reverse:
            groups[count-r.ordinal].append((-box.bottom-delta, -box.top+delta, r))
        else:
            groups[r.ordinal-1].append((box.top-delta, box.bottom+delta, r))
    end = -math.inf
    chosen = {}
    for j, group in enumerate(groups):
        required = maximum
        if interior is not None:
            if not 1 < interior.ordinal < count or interior.maximum_gap_px <= 0:
                return ()
            skipped = count+1-interior.ordinal if reverse else interior.ordinal
            if j+1 == skipped:
                if group:
                    return ()
                continue
            if j == skipped:
                # Even two complete photos separated by the largest allowed
                # gap cannot cover these two real cells. Preserve the slot.
                required += maximum+interior.maximum_gap_px/math.cos(angle)
        candidate = min((row for row in group if row[0]-end > required+1e-7),
                        key=lambda row: row[1], default=None)
        if candidate is None:
            return ()
        _, end, scene = candidate
        if scene.scene_parent_id in chosen:
            return ()
        chosen[scene.scene_parent_id] = scene
    return tuple(reversed(chosen.values())) if reverse else tuple(chosen.values())


def projected_scene_sequence(rays, count, width, transverse, guard):
    """Use a single ordered chain and a separate full-raster span test for every adjacent pair."""
    selected = projected_scene_chain(rays, count, width, transverse, guard)
    if not selected:
        return ()
    chosen = {r.scene_parent_id: r for r in selected}
    angle = math.radians(SPEC.maximum_measurable_line_angle_degrees)
    slope = math.tan(angle)
    maximum = width.maximum / math.cos(angle)
    chain = tuple(chosen)
    # One occupied parent may span several regions. It supplies at most one
    # original patch, even if several different direct reads confirm texture.
    for r in sorted(rays, key=lambda item: (item.cell.top, item.trace)):
        chosen.setdefault(r.scene_parent_id, r)
    unique = tuple(chosen.values())
    parents = _distinct_scenes(unique, count, maximum + 2*(transverse*slope+guard))
    if not parents or len({r.cell for r in unique}) != len(unique):
        return ()
    return unique, chain, parents


def _screen_cells(source, plan, inventory, planes, stock_limit, exterior, query, work, scratch, replay):
    previous = {(box, parent): color for box, parent, color in inventory.original_medians}
    return _screen_batch(source, plan, previous, planes, stock_limit, exterior, query, work, scratch,
                         None if replay is None else replay.original_cells, require_complete=False)


def _screen_batch(source, plan, previous, planes, stock_limit, exterior, query, work, scratch, saved,
                  *, require_complete=True, rail_limits=None):
    """Pay the cheap whole-patch checks once, then reserve the complete surviving color tests."""
    if not plan:
        return None
    dark = isinstance(exterior, DarkSurround)
    sizes = tuple(b.width*b.height for _, _, _, b, _ in plan)
    facets = sum(map(len, planes))
    scale = query.boundary_axis_scale_px_per_mm.maximum
    short, guard = SPEC.transition_gap_px(scale), SPEC.local_window_px(scale)//2
    keep = 8192 + 2048*len(plan) + 12*(sum(sizes)+sum(b.height for _, _, _, b, _ in plan))
    cost = 8192 + (8192 + 64*facets)*len(plan) + 512*sum(sizes)
    memory = scratch + keep + 4096*facets + (512+32*facets+32*guard)*max(sizes)
    if not work.reserve(Stage.INTERIOR_SCENE_READ, cost, memory, retain=keep):
        return None
    if source is None and (saved is None or len(saved) != len(plan)):
        raise ValueError("terminal strip lost the complete original cell plan")
    samples, pending = [], []
    visits = 0
    for i, (_, _, parent, box, _) in enumerate(plan):
        if source is None:
            encoded = saved[i]
            patch = _read_rgb(encoded, (box.height, box.width))
        else:
            patch = source[box.top:box.bottom, box.left:box.right]
            encoded = _rgb_bytes(patch)
        samples.append(encoded)
        prior = previous.get((box, parent))
        screened = np.all(np.any(patch > stock_limit, axis=2)) and (
            np.all(np.any(patch > exterior.ceiling, axis=2)) if dark else np.all(np.any(patch < exterior, axis=2)))
        if not screened and prior is None:
            continue
        median = np.median(patch.reshape(-1, 3), axis=0)
        if prior is not None and not np.array_equal(median, prior):
            raise ValueError("terminal scene disagrees with its earlier original median")
        if screened and rail_limits is not None:
            from .native_paired_exterior import _outside_rails
            screened = _outside_rails(patch, median, rail_limits)
        if screened and _scene_structure(patch, median, planes[0]):
            pending.append(i)
            visits += 96*len(planes)*sizes[i] + (256+96*facets+64*guard)*box.height
    rays = []
    # Retain unresolved colors for the entire batch, never partial approvals.
    live = memory-keep + sum(2048 + len(planes)*(512 + 8*sizes[i]) for i in pending)
    if pending and not work.reserve(Stage.INTERIOR_SCENE_READ, visits, live):
        return None if require_complete else (tuple(samples), [])
    screened_cells = []
    full = 0
    for i in pending:
        _, trace, _, box, _ = plan[i]
        patch = _read_rgb(samples[i], (box.height, box.width))
        column = patch[:, trace-box.left]
        if _read_scene_ray(column, planes, exterior, short, guard):
            residuals = tuple(_uncertain_colors(patch, planes))
            full += sum(32 * len(values) * len(hull) for values, hull in residuals)
            screened_cells.append((i, _rgb_bytes(column), residuals))
    if full and not work.reserve(Stage.INTERIOR_SCENE_READ, full, live):
        return None if require_complete else (tuple(samples), [])
    for i, encoded_column, residuals in screened_cells:
        ordinal, trace, parent, box, region = plan[i]
        if _outside_stock(residuals):
            rays.append(GuardedSceneRay(ordinal, trace, parent, box, region, encoded_column, True))
    return tuple(samples), rays


def measure_terminal_strip_texture(source, shape, query, occupancy, inventory, partition, anchors,
                                   stock, cores, blocks, template, work, *, edges, measurements, cross_traces=(), replay=None):
    """Never assign a missing outer boundary or turn a stock run into a width measurement."""
    parts = inventory.geometry.compartments
    count = len(parts)
    width = template.frame_width_px
    if (count < 3 or count != template.count or len(anchors) != count-1
            or len({a.exterior_rgb for a in anchors}) != 1 or inventory.shared_wall_cells or partition.unassigned
            or tuple(p.source_normal_extent_px for p in parts)
                != tuple(p.source_normal_extent_px for p in partition.compartments)
            or tuple(i for i, p in enumerate(parts) if p.source_normal_extent_px.width < width.minimum)
                not in ((0,), (count-1,))):
        return None
    n, k = occupancy.occupied_cell_count, len(query.trace_positions_px)
    sites = 32*k*count
    cost = 8192 + 256*(n*(2*k+1) + sites*(1+sites.bit_length()) + len(cores)*len(stock.normal_windows) + len(edges))
    scratch = 16384 + 1024*n + 2048*sites + 4096*len(stock.planes)
    if not work.reserve(Stage.GUARDED_SCENE_RAYS, cost, scratch):
        return None
    if not edges or any(e.reference_trace_px != (shape[1]-1)*.5 for e in edges):
        return None
    colors = _stock_envelopes(query, shape, stock, cores, blocks, work)
    if colors is None:
        return None
    planes, stock_limit, _ = colors
    exterior = np.asarray(anchors[0].exterior_rgb, dtype=np.int32) - NATIVE_CODE
    lattice = tuple(t for t, _ in parts[0].original_trace_bounds)
    if (not 3 <= len(lattice) < 2*k or not set(query.trace_positions_px).issubset(lattice)
            or any(tuple(t for t, _ in p.original_trace_bounds) != lattice for p in parts[1:])):
        return None
    cells = _scene_candidate_cells(occupancy, (), query, source_limits=(0, shape[0]))
    plan = _interior_scene_plan(parts, cells, lattice, both_extremes=True)
    reads = _screen_cells(source, plan, inventory, planes, stock_limit, exterior, query, work, scratch, replay)
    if reads is None:
        return None
    guard = SPEC.local_window_px(query.boundary_axis_scale_px_per_mm.maximum)//2
    result = _separate_photos(*reads, count, width, shape[1], guard)
    if not result.chain:
        return result
    del reads, cells, plan, colors
    lines = _full_material_lines(query, measurements, edges, work)
    transverse = transverse_strips(source, shape, query, parts, cross_traces, planes[0], stock_limit,
                                   exterior, work, scratch, None if replay is None else replay.transverse)
    return replace(result, material_lines=lines, transverse=transverse)
