"""Verify where a registered source ray passes through a measured photo."""

from bisect import bisect_left
from dataclasses import dataclass
import math

import numpy as np

from ...domain import Box, FiniteInterval, ObservationId
from .model import NATIVE_CODE, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC, spatial_support_region_index
from .native_compartment_work import NativeCompartmentStage
from .native_film_material import _distance


@dataclass(frozen=True, slots=True)
class GuardedSceneRay:
    ordinal: int
    trace: int
    scene_parent_id: ObservationId
    cell: Box
    region: int
    original_rgb_hex: str
    separate_from_stock: bool


@dataclass(frozen=True, slots=True)
class NativeSameTraceSceneConflict:
    scene: GuardedSceneRay
    transition_ids: tuple[ObservationId, ...]
    native_position_px: FiniteInterval


@dataclass(frozen=True, slots=True)
class NativeSameTraceSceneRoleRefutation:
    role_index: int
    observation_id: ObservationId
    conflicts: tuple[NativeSameTraceSceneConflict, ...]

    def __post_init__(self):
        if (self.role_index < 0 or not isinstance(self.observation_id, ObservationId)
                or tuple(item.scene.region for item in self.conflicts) != (0, 1, 2)
                or any(not item.scene.separate_from_stock or not item.transition_ids for item in self.conflicts)):
            raise ValueError("same-ray role refutation requires three independent original scene reads")


def separated_scene_rays(rays, count, maximum_width, transverse, guard, *, reverse=False):
    """Even the widest tilted photo cannot contain two consecutive whole witnesses."""
    slope = math.tan(math.radians(SPEC.maximum_measurable_line_angle_degrees))
    limit = maximum_width + 2 * (transverse * slope + guard) + 1e-7
    groups = [[] for _ in range(count)]
    for ray in rays:
        if not ray.separate_from_stock or not 1 <= ray.ordinal <= count:
            return ()
        groups[ray.ordinal-1].append(ray)
    past = math.inf if reverse else -math.inf
    chain = []
    for group in reversed(groups) if reverse else groups:
        # Leave the most room for each following witness in the direction of travel.
        if reverse:
            first = max((r for r in group if past - r.cell.bottom > limit),
                        key=lambda r: r.cell.top, default=None)
        else:
            first = min((r for r in group if r.cell.top - past > limit),
                        key=lambda r: r.cell.bottom, default=None)
        if first is None:
            return ()
        past = first.cell.top if reverse else first.cell.bottom
        chain.append(first)
    if reverse:
        chain.reverse()
    return tuple(chain) if len({r.scene_parent_id for r in chain}) == count else ()


def _plan_scene_rays(compartments, cells, traces):
    rows = []
    for part in compartments:
        by_trace = {}
        for index in part.witness_indices:
            box, _, parent = cells[index]
            for trace in traces[bisect_left(traces, box.left):bisect_left(traces, box.right)]:
                near, far = by_trace.setdefault(trace, [None, None])
                if near is None or box.bottom < near[0].bottom:
                    by_trace[trace][0] = box, parent
                if far is None or box.top > far[0].top:
                    by_trace[trace][1] = box, parent
        for trace, pair in sorted(by_trace.items()):
            region = spatial_support_region_index(traces, trace)
            rows.extend((part.ordinal, trace, parent, box, region) for box, parent in dict.fromkeys(pair))
    return tuple(rows)


@dataclass(frozen=True, slots=True)
class DarkSurround:
    """Upper limits of a measured dark exterior, including its native guard."""
    ceiling: np.ndarray


def _read_scene_ray(rgb, planes, exterior_floor, short, long):
    if len(rgb) < long:
        return False
    if isinstance(exterior_floor, DarkSurround):
        if not np.all(rgb > exterior_floor.ceiling):
            return False
    elif not np.all(rgb < exterior_floor):
        return False
    if any(np.min(_distance(rgb, hull)) <= NATIVE_CODE for hull in planes):
        return False
    for width in (short, long):
        windows = np.lib.stride_tricks.sliding_window_view(rgb, width, axis=0)
        medians = np.median(windows, axis=-1)
        if any(np.min(_distance(medians, hull)) <= NATIVE_CODE for hull in planes):
            return False
    return True


def measure_guarded_scene_rays(pixels, query, partition, cells, stock, faces, terminals, dividers, work, *, replay=None):
    """Measure fixed inside cells with actual RGB on the original trace itself."""
    if faces is None or any(reference is None for reference in faces.references):
        return ()
    traces = query.trace_positions_px
    if not traces:
        return ()
    parts = partition.compartments
    planning = 4096 + 128 * (len(cells) * (len(traces) + 1) + len(parts) * len(traces))
    scratch = 4096 + 512 * len(parts) * len(traces)
    stage = NativeCompartmentStage.GUARDED_SCENE_RAYS
    if (planning > work.remaining_visits or scratch > work.remaining_bytes
            or not work.reserve(stage, planning, scratch)):
        return ()
    plan = _plan_scene_rays(parts, cells, traces)
    exterior = (*(terminal.exterior.rgb_minimum for terminal in terminals),
                *(join.exterior_rgb_minimum for divider in dividers for join in divider.joins))
    return _measure_scene_plan(pixels, query, plan, (stock, *faces.references), exterior, work, scratch, replay)


def _interior_scene_plan(parts, cells, traces, *, both_extremes=False):
    """Keep the outermost cell per eighth, optionally sampling both limits of each interval."""
    plan = []
    for part in parts:
        extent = part.source_normal_extent_px
        choices = {}
        for index in part.witness_indices:
            _, box = cells[index]
            bucket = int(8 * ((box.top + box.bottom - 1) * .5 - extent.minimum)
                         / (extent.maximum - extent.minimum))
            for trace in traces[bisect_left(traces, box.left):bisect_left(traces, box.right)]:
                key = (trace, bucket)
                pair = choices.setdefault(key, [index, index])
                if box.bottom < cells[pair[0]][1].bottom:
                    pair[0] = index
                if box.top > cells[pair[1]][1].top:
                    pair[1] = index
        for (trace, bucket), (first, last) in sorted(choices.items()):
            indices = (first, last) if both_extremes and first != last else (first if bucket < 4 else last,)
            for index in indices:
                parent, box = cells[index]
                plan.append((part.ordinal, trace, parent, box, spatial_support_region_index(traces, trace)))
    return tuple(plan)


def measure_partition_scene_rays(pixels, query, inventory, occupancy, shape, stock, width, anchors, work, replay):
    """Only the interior components between two measured stock walls supply these rays."""
    from .native_aperture_raster import _scene_candidate_cells

    parts = inventory.geometry.compartments
    if (width is None or width.evidence is None or not width.references or len(parts) < 3
            or len(anchors) != len(parts)-1 or len({item.exterior_rgb for item in anchors}) != 1):
        return ()
    n = occupancy.occupied_cell_count
    traces = query.trace_positions_px
    visits = 8192 + 128 * (n * (len(traces) + 2) + len(parts) * len(traces))
    scratch = 8192 + 512 * n + 4096 * len(parts) * len(traces)
    if not work.reserve(NativeCompartmentStage.GUARDED_SCENE_RAYS, visits, scratch):
        return ()
    cells = _scene_candidate_cells(occupancy, (), query, source_limits=(0, shape[0]))
    # Same indexed raw inventory that defined the full partition. Only
    # wholly assigned cells enter its per-component witness indices.
    plan = _interior_scene_plan(parts[1:-1], cells, traces)
    return _measure_scene_plan(pixels, query, plan, (stock, *width.references),
                               (anchors[0].exterior_rgb,), work, scratch, replay)


def _scene_samples(rgb, short, long):
    return (rgb, *(np.median(np.lib.stride_tricks.sliding_window_view(rgb, width, axis=0), axis=-1)
                   for width in (short, long)))


def _separation_index(rows, planes, exterior_floor, short, long):
    """A single facet may prove the maximum is above the threshold.

    Try the three most positive axial normals in each original hull. Use
    a full extra native code as a numerical guard on this cheap proof.
    Anything else must pay for the original maximum over every facet.
    """
    samples, owners = [], []
    supported = np.zeros(len(rows), dtype=bool)
    for i, rgb in enumerate(rows):
        if len(rgb) < long or not np.all(rgb < exterior_floor):
            continue
        supported[i] = True
        for values in _scene_samples(rgb, short, long):
            samples.append(values)
            owners.extend([i] * len(values))
    if not samples:
        return supported, (), 0
    values = np.concatenate(samples)
    owners = np.asarray(owners)
    pending = []
    visits = 0
    for hull in planes:
        subset = hull[np.argmax(hull[:, :3], axis=0)]
        unknown = ~(_distance(values, subset) > 2 * NATIVE_CODE)
        if np.any(unknown):
            pending.append((hull, values[unknown], owners[unknown]))
            visits += 32 * len(hull) * len(pending[-1][1])
    return supported, pending, visits


def _complete_separation(supported, pending):
    for hull, values, owners in pending:
        for i in range(0, len(values), 64):
            failed = _distance(values[i:i+64], hull) <= NATIVE_CODE
            supported[owners[i:i+64][failed]] = False
    return supported


def _measure_scene_plan(pixels, query, plan, references, exterior, work, scratch, replay):
    from .native_clipped_optical_ordinals import _read_rgb, _rgb_bytes

    if not plan:
        return ()
    stage = NativeCompartmentStage.GUARDED_SCENE_RAYS
    facets = sum(len(reference.planes) for reference in references)
    scale = query.boundary_axis_scale_px_per_mm.maximum
    short, long = SPEC.transition_gap_px(scale), SPEC.local_window_px(scale)//2
    lengths = tuple(box.height for _, _, _, box, _ in plan)
    keep = 4096 + 512 * len(plan) + 12 * sum(lengths)
    visits = 8192 + (208 + 96 * facets + 64 * long) * sum(lengths)
    memory = scratch + keep + (256 + 32 * facets + 32 * long) * max(lengths)
    indexed = 8192 + 64 * facets + (512 + 288 * len(references) + 64 * long) * sum(lengths)
    temporary = memory + 4096 * facets + 512 * len(references) * sum(lengths) + 512 * len(plan)
    use_index = (len(references) == 3 and all(len(reference.planes) for reference in references)
                 and visits > indexed and indexed + 96 * facets * sum(lengths) <= work.remaining_visits
                 and temporary <= work.remaining_bytes)
    if use_index:
        visits, memory = indexed, temporary
    if visits > work.remaining_visits or memory > work.remaining_bytes or not work.reserve(stage, visits, memory, retain=keep):
        return ()
    rows, colors, states = [], [], []
    planes = tuple(np.asarray(reference.planes) for reference in references)
    exterior_floor = np.min(np.asarray(exterior, dtype=np.int32), axis=0) - NATIVE_CODE
    saved = (None,) * len(plan) if pixels is not None else replay
    for (ordinal, trace, parent, box, region), row in zip(plan, saved, strict=True):
        if pixels is None:
            rgb = _read_rgb(row.original_rgb_hex, (box.height,))
            encoded = row.original_rgb_hex
        else:
            rgb = pixels[box.top:box.bottom, trace]
            encoded = _rgb_bytes(rgb)
        if use_index:
            rows.append(rgb)
        else:
            states.append(_read_scene_ray(rgb, planes, exterior_floor, short, long))
        colors.append(encoded)
    if use_index:
        supported, pending, visits = _separation_index(rows, planes, exterior_floor, short, long)
        if visits and not work.reserve(stage, visits, memory - keep):
            raise ValueError('scene ray remainder exceeded its prepaid all-facet bound')
        states = _complete_separation(supported, pending)
    result = tuple(GuardedSceneRay(*item, encoded, bool(state))
                   for item, encoded, state in zip(plan, colors, states, strict=True))
    if pixels is None and result != replay:
        raise ValueError("guarded original scene replay changed its paid RGB rays")
    return result


def original_role_intervals(edge, original_positions, variants):
    """Retain literal original ray positions plus the complete recorded role ranges."""
    original = {}
    for identity in edge.transition_ids:
        if (point := original_positions.get(identity)) is not None and point[0] in edge.trace_coordinates_px:
            original.setdefault(point[0], []).append((identity, point[1]))
    retained = (edge.effective_full_position_interval_px, *(binding.full_position_interval_px for binding in variants))
    if edge.position_protection_interval_px is not None:
        retained += (edge.position_protection_interval_px,)
    low, high = min(row.minimum for row in retained), max(row.maximum for row in retained)
    return {trace: (tuple(identity for identity, _ in atoms),
                    FiniteInterval(min(low, *(position.minimum for _, position in atoms)),
                                   max(high, *(position.maximum for _, position in atoms))))
            for trace, atoms in original.items()}


def refute_same_trace_scene_role(role_index, identity, direction, readings, original, guard):
    """A literal raw observation cannot bound its photo inside certified scene pixels."""
    source_increasing = bool(role_index % 2) == (direction > 0)
    extremes = {}
    for scene in readings:
        if scene.separate_from_stock and scene.region not in extremes and (row := original.get(scene.trace)):
            transitions, native = row
            if (native.maximum + guard < scene.cell.top - .5 if source_increasing
                    else native.minimum - guard > scene.cell.bottom - .5):
                extremes[scene.region] = NativeSameTraceSceneConflict(scene, transitions, native)
    if len(extremes) == 3:
        return NativeSameTraceSceneRoleRefutation(role_index, identity, tuple(extremes[i] for i in range(3)))
    return None


def refuted_same_trace_compartment_sites(bounds, original, guard):
    """Use the actual compartment slice where the native ray was measured."""
    traces = tuple(trace for trace, _ in bounds)
    sides = (set(), set())
    conflicts = [None, None]
    for trace, part in bounds:
        row = original.get(trace)
        if row is None:
            continue
        _, native = row
        possible = FiniteInterval(part.minimum - guard, part.maximum + guard)
        if native.maximum < possible.minimum:
            side = 0
        elif possible.maximum < native.minimum:
            side = 1
        else:
            continue
        sides[side].add(spatial_support_region_index(traces, trace))
        if conflicts[side] is None:
            conflicts[side] = trace, native, possible
    return next((fact for fact, regions in zip(conflicts, sides, strict=True) if len(regions) == 3), None)
