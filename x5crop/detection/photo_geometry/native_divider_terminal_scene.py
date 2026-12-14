"""Register interior scene cells behind an exposed edge of a stock partition."""

from dataclasses import dataclass
import math

import numpy as np
from scipy.ndimage import label

from ...domain import Box, FiniteInterval
from .model import (
    BoundaryEvidenceState, BoundaryRole, NATIVE_CODE, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC,
    SPATIAL_SUPPORT_REGION_COUNT, spatial_support_region_index,
)
from .native_aperture_raster import _scene_candidate_cells
from .native_compartment_work import NativeCompartmentStage
from .native_photo_exterior_front import (
    PhotoExteriorCell, PhotoExteriorPlan, PhotoExteriorRay, PhotoExteriorRgbProfile,
    _exterior_geometry, _palette_limits, _rgb_profiles,
)
from .native_photo_material_membership import _pack, _unpack
from .observation_types import BoundaryEdgeMeasurementBasis


@dataclass(frozen=True, slots=True)
class DividerTerminalSceneRead:
    plan: PhotoExteriorPlan
    profiles: tuple[PhotoExteriorRgbProfile, ...]
    exterior_hex: str | None
    scene_hex: str | None
    confirmed: tuple[PhotoExteriorCell, ...]


def _terminal_plan(shape, query, edges, positions, raw, cells, part, reach, source_id, reverse):
    normal, width = shape
    traces = query.trace_positions_px
    scale = query.boundary_axis_scale_px_per_mm.maximum
    gap = SPEC.transition_gap_px(scale)
    window = SPEC.broad_material_window_px(scale)
    radius = (SPEC.local_window_px(query.trace_axis_scale_px_per_mm.maximum) - 1) // 2
    left, right = traces[0] - radius, traces[-1] + radius + 1
    if not 0 <= left < right <= width:
        return None

    def oriented(interval):
        if not reverse:
            return interval
        return FiniteInterval(normal - 1 - interval.maximum, normal - 1 - interval.minimum)

    # No fit selects the end, its rays or the locations of the scene probes.
    candidates = []
    for edge in edges:
        if (edge.measurement_basis != BoundaryEdgeMeasurementBasis.DIRECT_TRACE
                or edge.evidence_state != BoundaryEvidenceState.SUPPORT
                or edge.physical_line_region is None or edge.full_direction_interval_degrees is None
                or edge.sequence_connection_constraint is not None
                or edge.polarity != (1 if reverse else -1)
                or len(edge.transition_ids) != len(traces)
                or oriented(edge.effective_full_position_interval_px).maximum > reach
                or any(key not in positions or key not in raw or raw[key].peak_source is None
                       or raw[key].polarity != edge.polarity for key in edge.transition_ids)
                or len({raw[key].query_id for key in edge.transition_ids}) != 1):
            continue
        rays = tuple(sorted((PhotoExteriorRay(key, positions[key][0], oriented(positions[key][1]))
                             for key in edge.transition_ids), key=lambda ray: ray.trace))
        if tuple(ray.trace for ray in rays) == traces:
            candidates.append((edge.observation_id, rays))
    if len(candidates) != 1:
        return None
    identity, rays = candidates[0]
    if min(ray.position.minimum for ray in rays) <= gap + 1:
        return None
    first = math.ceil(max(ray.position.maximum for ray in rays)) + gap
    last = min(math.floor(reach), normal)
    nearest = [last + 1] * SPATIAL_SUPPORT_REGION_COUNT
    occupied = []
    for index in part.witness_indices:
        parent, box = cells[index]
        if reverse:
            box = Box(box.left, normal - box.bottom, box.right, normal - box.top)
        if first <= box.top < box.bottom <= last and left <= box.left < box.right <= right:
            region = spatial_support_region_index(traces, (box.left + box.right - 1) / 2)
            nearest[region] = min(nearest[region], box.bottom)
            occupied.append(PhotoExteriorCell(parent, box, region))
    past = max(first + window, *nearest)
    if past > last:
        return None
    return PhotoExteriorPlan(source_id, query.lane_id, identity, BoundaryRole.END if reverse else BoundaryRole.START,
        raw[rays[0].transition_id].query_id, normal, Box(left, 0, right, past), radius, gap, window, rays,
        tuple(cell for cell in occupied if cell.oriented_box.bottom <= past))


def _connected_cells(plan, outside, scene):
    geometry = _exterior_geometry(outside, plan)
    if geometry is None:
        return ()
    # Connectivity is stricter for the scene than for the exterior. Every
    # witness must reach the very same four-connected, non-stock component.
    body, _ = label(scene & ~outside)
    left = plan.read_box.left
    traces = tuple(ray.trace for ray in plan.rays)
    by_region = [set() for _ in range(SPATIAL_SUPPORT_REGION_COUNT)]
    for ray in plan.rays:
        first = math.ceil(ray.position.maximum) + plan.gap
        column = body[first:first + plan.window, ray.trace - left]
        by_region[spatial_support_region_index(traces, ray.trace)].update(set(column) - {0})
    common = set.intersection(*by_region)
    if len(common) != 1:
        return ()
    identity, = common
    selected = {}
    for cell in geometry[1]:
        box = cell.oriented_box
        if np.all(body[box.top:box.bottom, box.left - left:box.right - left] == identity):
            previous = selected.get(cell.spatial_region)
            if previous is None or box.bottom < previous.oriented_box.bottom:
                selected[cell.spatial_region] = cell
    if (len(selected) != SPATIAL_SUPPORT_REGION_COUNT
            or len({cell.content_observation_id for cell in selected.values()}) != len(selected)):
        return ()
    return tuple(selected[i] for i in range(len(selected)))


def _read_terminal(plan, pixels, stock_upper, saved, work, planning_bytes):
    box = plan.read_box
    if pixels is None:
        if saved is None or saved.plan != plan or len(saved.profiles) != len(plan.rays):
            raise ValueError('terminal scene changed its original ray plan')
        profiles = saved.profiles
        for ray, profile in zip(plan.rays, profiles, strict=True):
            if (len(profile.outer_rows) != math.floor(ray.position.minimum) - plan.gap
                    or len(profile.inner_rows) != plan.window
                    or any(len(row) != 3 or any(type(c) is not int or not 0 <= c <= 65535 for c in row)
                           for row in (*profile.outer_rows, *profile.inner_rows))):
                raise ValueError('terminal scene changed its RGB profiles')
    else:
        original = pixels[:box.bottom, box.left:box.right]
        profiles = _rgb_profiles(original, plan)
    limits = _palette_limits(profiles)
    if (limits is None or limits[0] != 1 or max(limits[1]) < 65535 - NATIVE_CODE
            or np.any(limits[2] <= stock_upper)):
        return DividerTerminalSceneRead(plan, profiles, None, None, ())
    # A stock-only inward profile never schedules a full raster mask.
    retained = 8192 + 512 * len(plan.occupied_cells) + 4 * ((box.width * box.height + 7) // 8)
    dense_visits = 512 * box.width * box.height + 192 * len(plan.occupied_cells)
    if not work.reserve(NativeCompartmentStage.TERMINAL_CONTENT, dense_visits,
                        planning_bytes + 128 * box.width * box.height + retained, retain=retained):
        return DividerTerminalSceneRead(plan, profiles, None, None, ())
    _, outer, inner = limits
    if pixels is None:
        outside = _unpack(saved.exterior_hex, (box.height, box.width))
        scene = _unpack(saved.scene_hex, (box.height, box.width))
    else:
        original = original.astype(np.int32)
        # The midpoint only checks the sign change inside each original
        # transition. It cannot narrow the coordinate or exclude source pixels.
        outside = np.all(2 * original >= outer + inner, axis=2)
        scene = np.all((original > stock_upper) & (original < outer - NATIVE_CODE), axis=2)
    confirmed = _connected_cells(plan, outside, scene)
    return DividerTerminalSceneRead(plan, profiles, _pack(outside), _pack(scene), confirmed)


def _attached_terminal_scenes(attempts, source_id, shape, query, direction, cells, part, reverse):
    """Reassociate a paid terminal component only with its exact original compartment."""
    same_end = tuple(row for row in attempts if row.supported and row.plan.increasing == reverse)
    if len(same_end) != 1:
        return ()
    row, = same_end
    plan = row.plan
    if ((plan.source_id, plan.query_id, plan.lane_id, plan.source_shape, plan.width_axis, plan.direction)
            != (source_id, query.query_id, query.lane_id, shape, query.boundary_axis, direction)
            or plan.role != (BoundaryRole.END if reverse == (direction > 0) else BoundaryRole.START)
            or plan.recovery is not None or row.full_exterior is None
            or row.original_exterior_mask_hex or row.original_clipped_exterior_rgb_hex):
        return ()
    members = {cells[i] for i in part.witness_indices}
    registered = {(cell.content_observation_id, cell.box, cell.spatial_region) for cell in plan.scene_cells}
    confirmed = ()
    for item in row.stock_reads:
        proof = item.evidence
        if proof is None:
            continue
        if (len(proof.scene_components) != 1 or len(proof.attached_scene_boxes) != SPATIAL_SUPPORT_REGION_COUNT
                or len(proof.original_scene_ids) != SPATIAL_SUPPORT_REGION_COUNT
                or len(set(proof.original_scene_ids)) != SPATIAL_SUPPORT_REGION_COUNT):
            return ()
        current = []
        for region, (parent, box) in enumerate(zip(proof.original_scene_ids, proof.attached_scene_boxes, strict=True)):
            if ((parent, box) not in members or (parent, box, region) not in registered
                    or spatial_support_region_index(query.trace_positions_px, (box.left + box.right - 1) / 2) != region):
                return ()
            current.append((part.ordinal, box, parent))
        if confirmed and tuple(current) != confirmed:
            return ()
        confirmed = tuple(current)
    return confirmed


def measure_divider_terminal_scenes(source, shape, query, edges, raw, roles, occupancy, geometry, reach,
                                    stock, work, *, replay=(), terminal_stock=None):
    """Retain independent terminal witnesses only inside their actual compartment."""
    count = occupancy.occupied_cell_count
    planning = 8192 + 256 * count + 512 * len(edges) * len(query.trace_positions_px) + 16 * stock.size
    memory = 8192 + 768 * count + 512 * len(roles.raw_position_records) + 8 * stock.size
    attempts = () if terminal_stock is None else terminal_stock.attempts
    if attempts:
        items = sum(1 + len(row.plan.scene_cells) + len(row.stock_reads) for row in attempts)
        planning += 256 * (items + count)
        memory += 512 * (items + count)
    if not work.reserve(NativeCompartmentStage.TERMINAL_CONTENT, planning, memory):
        return (), ()
    cells = _scene_candidate_cells(occupancy, (), query, source_limits=(0, shape[0]))
    upper = stock.reshape(-1, 3).max(axis=0).astype(np.int32) + NATIVE_CODE
    reads, evidence = [], []
    for reverse in (False, True):
        part = geometry.compartments[-1 if reverse else 0]
        plan = _terminal_plan(shape, query, edges, roles.positions_by_transition, raw, cells,
                              part, reach, work.source_id, reverse)
        if plan is None:
            if attempts:
                evidence.extend(_attached_terminal_scenes(attempts, work.source_id, shape, query, roles.direction,
                                                          cells, part, reverse))
            continue
        retained = 8192 + 512 * len(plan.occupied_cells) + 384 * plan.profile_row_count
        samples = (2 * plan.radius + 1) * plan.profile_row_count
        if not work.reserve(NativeCompartmentStage.TERMINAL_CONTENT, 64 * samples,
                            64 * samples + retained + memory, retain=retained):
            continue
        saved = replay[len(reads)] if len(reads) < len(replay) else None
        pixels = source if source is None or not reverse else source[::-1]
        read = _read_terminal(plan, pixels, upper, saved, work, memory)
        reads.append(read)
        for cell in read.confirmed:
            box = cell.oriented_box
            if reverse:
                box = Box(box.left, shape[0] - box.bottom, box.right, shape[0] - box.top)
            evidence.append((part.ordinal, box, cell.content_observation_id))
    if source is None and tuple(reads) != replay:
        raise ValueError('terminal scene changed its original connected witnesses')
    return tuple(reads), tuple(evidence)
