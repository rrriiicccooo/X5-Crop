"""Independent native proof that a proposed shared edge belongs to one separator face."""

from dataclasses import dataclass, replace
from itertools import groupby
import math

import numpy as np
from scipy.ndimage import label

from ...domain import Box, FiniteInterval, ObservationId
from .model import (
    BoundaryAxis, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC, SPATIAL_SUPPORT_REGION_COUNT,
    independent_spatial_support_count,
)
from .native_aperture_leader_connection import _occupied_cells
from .native_aperture_terminals import NativeTerminalSceneWitness
from .native_compartment_work import NativeCompartmentStage
from .native_contact_photo_span import PhotoSpanFace, _face_ray_contacts
from .native_contact_separator_model import NativeContactExteriorAnchor, NativeContactSeparatorRefutation
from .native_contact_source_faces import (
    NativeContactFaceSample, observe_source_contact_face, source_contact_face_visit_bound, source_contact_scenes,
)
from .native_exterior_contrast import outward_stock_contacts
from .native_film_material import NativeFilmMaterialReference
from .native_material_direct_rails import (
    GuardedRasterColorRead, guarded_color_filter_cost, guarded_color_filter_facets, guarded_stock_color_masks,
)
from .native_photo_material_membership import _pack
from .native_separator_face_extension import _original_face


@dataclass(frozen=True, slots=True)
class NativeContactSeparatorPlan:
    source_id: str
    lane_id: str
    query_id: str
    contact_id: ObservationId
    source_shape: tuple[int, int]
    width_axis: BoundaryAxis
    shared_face: PhotoSpanFace
    left_faces: tuple[PhotoSpanFace, ...]
    right_faces: tuple[PhotoSpanFace, ...]
    original_trace_positions: tuple[int, ...]
    core_interval: tuple[int, int]
    source_box: Box
    stride: int
    short_kernel: int
    long_kernel: int
    exterior_kernels: tuple[int, int, int]
    scene_cells: tuple[NativeTerminalSceneWitness, ...]
    measure_source_faces: bool = False
    scene_cell_bound: int = 0
    face_value_visit_bound: int = 0


@dataclass(frozen=True, slots=True)
class NativeContactSeparatorRead:
    plan: NativeContactSeparatorPlan
    reference: NativeFilmMaterialReference
    original_face_medians_hex: str
    local_stock_color: GuardedRasterColorRead | None
    core_stock_color: GuardedRasterColorRead | None
    original_rail_rgb_hex: str
    refutation: NativeContactSeparatorRefutation | None
    source_face_samples: tuple[tuple[NativeContactFaceSample, ...], tuple[NativeContactFaceSample, ...]] | None = None


def _faces_share_source_query(faces, raw):
    return len({raw[ray.transition_id].query_id for face in faces for ray in face.rays}) == 1


def _core_between_faces(left, right, guard):
    first = math.ceil(max(ray.position_px.maximum for face in left for ray in face.rays)) + guard
    past = math.floor(min(ray.position_px.minimum for face in right for ray in face.rays)) - guard + 1
    return (first, past) if past - first >= guard else None


def _full_trace_face_group(candidates, traces):
    complete = tuple(face for face in candidates if tuple(ray.trace_px for ray in face.rays) == traces)
    if complete:
        return complete
    covered = {ray.trace_px for candidate in candidates for ray in candidate.rays}
    return tuple(candidates) if covered == set(traces) else ()


def _nearest_scene_cells(cells, increasing):
    result = []
    ordered = sorted(cells, key=lambda item: (-item.box.bottom if increasing else item.box.top,
                                              item.box.left, item.box.right))
    for region in range(SPATIAL_SUPPORT_REGION_COUNT):
        identities = {}
        for item in ordered:
            if item.spatial_region == region:
                identities.setdefault(item.content_observation_id, item)
                if len(identities) == SPATIAL_SUPPORT_REGION_COUNT:
                    break
        if not identities:
            return ()
        result.extend(identities.values())
    return tuple(result)


def _scene_contact_box(occupancy, query, normal, transverse, left_faces, right_faces, maximum_gap):
    traces = query.trace_positions_px
    stride = SPEC.local_window_px(query.trace_axis_scale_px_per_mm.maximum)
    long = SPEC.local_window_px(query.boundary_axis_scale_px_per_mm.maximum)
    left_scope = math.floor(min(ray.position_px.minimum for face in left_faces for ray in face.rays))
    right_scope = math.ceil(max(ray.position_px.maximum for face in right_faces for ray in face.rays))
    search_depth = math.ceil(maximum_gap) + 2 * long
    search_low = max(0, left_scope - search_depth)
    search_high = min(normal, right_scope + search_depth)
    left_cells = _occupied_cells(occupancy, query, Box(traces[0], search_low, traces[-1], left_scope - long))
    right_cells = _occupied_cells(occupancy, query, Box(traces[0], right_scope + long, traces[-1], search_high))
    nearest_left = _nearest_scene_cells(left_cells, True)
    nearest_right = _nearest_scene_cells(right_cells, False)
    if not nearest_left or not nearest_right:
        return None
    left = traces[0] // stride * stride
    right = (traces[-1] // stride + 1) * stride
    if right > transverse:
        return None
    top = min(cell.box.top for cell in nearest_left)
    bottom = max(cell.box.bottom for cell in nearest_right)
    return Box(left, top, right, bottom), tuple(cell for cell in (*left_cells, *right_cells)
                                               if top <= cell.box.top and cell.box.bottom <= bottom)


def native_contact_separator_plans(source_id, query, source_shape, contacts, edges, broad_edges, raw,
                                   occupancy, maximum_gap, minimum_photo_width=0):
    normal, transverse = source_shape
    traces = query.trace_positions_px
    scale = query.boundary_axis_scale_px_per_mm.maximum
    trace_scale = query.trace_axis_scale_px_per_mm.maximum
    short, long, stride = SPEC.transition_gap_px(scale), SPEC.local_window_px(scale), SPEC.local_window_px(trace_scale)
    broad = tuple((edge, face) for edge in broad_edges
                  if independent_spatial_support_count(traces, edge.trace_coordinates_px) == SPATIAL_SUPPORT_REGION_COUNT
                  and set(edge.trace_coordinates_px).issubset(traces) and
                  (face := _original_face(edge, raw)) is not None)
    exterior_kernels = (SPEC.local_window_px(trace_scale), SPEC.broad_material_window_px(trace_scale),
                        SPEC.transition_gap_px(trace_scale))
    supplemental = []
    for contact in contacts:
        shared = edges.get(contact.physical_edge_id)
        if shared is None or shared.polarity not in (-1, 1):
            continue
        face = _original_face(shared, raw)
        if face is None:
            continue
        physical = shared.effective_full_position_interval_px
        near, other = [], []
        for edge, candidate in broad:
            if not _faces_share_source_query((face, candidate), raw):
                continue
            location = edge.effective_full_position_interval_px
            if max(physical.minimum, location.minimum) <= min(physical.maximum, location.maximum):
                if edge.polarity == shared.polarity:
                    near.append(candidate)
            elif (edge.polarity == -shared.polarity
                  and 0 < -shared.polarity * (edge.canonical_position_px - shared.canonical_position_px) <= maximum_gap):
                other.append(candidate)
        near, full_other = (_full_trace_face_group(side, traces) for side in (near, other))
        measure_source_faces = False
        if not full_other and minimum_photo_width > 0 and tuple(ray.trace_px for ray in face.rays) == traces:
            present = {ray.trace_px for item in other for ray in item.rays}
            measure_source_faces = (0 < len(set(traces) - present) <= SPEC.maximum_missing_lattice_steps
                and independent_spatial_support_count(traces, tuple(sorted(present))) == SPATIAL_SUPPORT_REGION_COUNT)
        other = tuple(other) if measure_source_faces else full_other
        if not near or not other:
            continue
        left, right = (near, other) if shared.polarity < 0 else (other, near)
        core = _core_between_faces(left, right, short)
        if core is None:
            continue
        if measure_source_faces:
            core = core[0], core[0] + short
        scene_depth = max(maximum_gap, minimum_photo_width / 2) if measure_source_faces else maximum_gap
        window = _scene_contact_box(occupancy, query, normal, transverse, left, right, scene_depth)
        if window is None:
            continue
        box, cells = window
        if not box.valid() or not box.top < core[0] < core[1] < box.bottom:
            continue
        plan = NativeContactSeparatorPlan(source_id, query.lane_id, query.query_id, contact.observation_id,
            source_shape, query.boundary_axis, face, left, right, traces, core, box, stride, short, long,
            exterior_kernels, cells, measure_source_faces, occupancy.occupied_cell_count if measure_source_faces else 0)
        if measure_source_faces:
            supplemental.append(replace(plan, face_value_visit_bound=source_contact_face_visit_bound(plan, maximum_gap)))
        else:
            yield plan
    yield from supplemental


def reserve_contact_stock_color(work, length, width, facets, stripes, held_bytes):
    sites = sum(int(np.count_nonzero(rows)) * (high - low) for low, high, rows in stripes)
    temporary = held_bytes + 32 * facets * length * min(width, 32)
    if not work.reserve(NativeCompartmentStage.CONTACT_STOCK_COLOR, 16 * facets * sites, temporary):
        return None
    return temporary


def _observe_stock_color(window, planes, work, held_bytes):
    masks = guarded_stock_color_masks(window, planes, work_budget=work,
        reserve_raster=lambda length, width, facets, stripes:
            reserve_contact_stock_color(work, length, width, facets, stripes, held_bytes), held_bytes=held_bytes)
    if masks is None:
        return None, None
    possible, classified, boundary_columns = masks
    return classified, GuardedRasterColorRead(_pack(possible), _pack(classified), boundary_columns)


def _stock_side_scenes(plan, faces, median, stock, scenes):
    by_stock = []
    for face in faces:
        supported = tuple((trace, pairs) for trace, pairs in _face_ray_contacts(plan, face, median, stock, scenes)
                          if pairs)
        if len(face.rays) - len(supported) > SPEC.maximum_missing_lattice_steps:
            return {}
        traces = tuple(trace for trace, _ in supported)
        if independent_spatial_support_count(plan.original_trace_positions, traces) != SPATIAL_SUPPORT_REGION_COUNT:
            return {}
        indices = tuple(plan.original_trace_positions.index(trace) for trace in traces)
        if any(right - left > SPEC.maximum_missing_lattice_steps + 1
               for left, right in zip(indices, indices[1:])):
            return {}
        roots = set.intersection(*({root for root, _ in pairs} for _, pairs in supported))
        by_stock.append({root: {scene for _, pairs in supported for film, scene in pairs if film == root}
                         for root in roots})
    return {root: set.union(*(item[root] for item in by_stock))
            for root in set.intersection(*(set(item) for item in by_stock))}


def _scene_witness_ids(components, coverage):
    regions = {}
    for component in sorted(components):
        for region, identity in coverage.get(component, {}).items():
            regions.setdefault(region, identity)
    if len(regions) != SPATIAL_SUPPORT_REGION_COUNT:
        return ()
    return tuple(regions[region] for region in range(SPATIAL_SUPPORT_REGION_COUNT))


def _distinct_scene_faces(plan, median, material):
    stock, _ = label(material)
    scenes, _ = label(~material)
    candidate_left, candidate_right = (_stock_side_scenes(plan, faces, median, stock, scenes)
                                       for faces in (plan.left_faces, plan.right_faces))
    roots = candidate_left.keys() & candidate_right.keys()
    if len(roots) != 1:
        return None
    root, = roots
    original_stock = stock == root
    # The independently attached stock component separates the two scenes.
    # Isolated pixels of the same color still belong to the visible image.
    scenes, _ = label(~original_stock)
    stock = np.where(original_stock, root, 0)
    shared = tuple(pairs for _, pairs in _face_ray_contacts(plan, plan.shared_face, median, stock, scenes))
    left, right = (_stock_side_scenes(plan, faces, median, stock, scenes)
                   for faces in (plan.left_faces, plan.right_faces))
    box = plan.source_box
    before, after = left.get(root, set()), right.get(root, set())
    if before & after:
        return None
    shared_scenes = before if plan.shared_face.polarity < 0 else after
    if not all(any((root, scene) in pairs for scene in shared_scenes) for pairs in shared):
        return None
    before_coverage, after_coverage = {}, {}
    first, past = plan.core_interval
    for witness in plan.scene_cells:
        cell = witness.box
        view = scenes[cell.top - box.top:cell.bottom - box.top, cell.left - box.left:cell.right - box.left]
        component = int(view[0, 0])
        if component and np.all(view == component):
            if cell.bottom <= first:
                coverage = before_coverage
            elif cell.top >= past:
                coverage = after_coverage
            else:
                continue
            coverage.setdefault(component, {}).setdefault(witness.spatial_region, witness.content_observation_id)
    before_ids = _scene_witness_ids(before, before_coverage)
    after_ids = _scene_witness_ids(after, after_coverage)
    if not before_ids or not after_ids or set(before_ids) & set(after_ids):
        return None
    return original_stock, (before_ids, after_ids)


def _same_stock_full_core(plan, local, core):
    axes = plan.original_trace_positions
    components, _ = label(core)
    roots = set.intersection(*(set(components[:, axis]) for axis in axes)) - {0}
    if len(roots) != 1:
        return None
    component = components == roots.pop()
    box = plan.source_box
    low, high = plan.core_interval
    local_core = local[low - box.top:high - box.top]
    if any(not np.all(local_core[component[:, axis], axis - box.left]) for axis in axes):
        return None
    return component


def _exact_exterior_anchor(plan, index, profile, cuts):
    if not np.array_equal(profile[0], profile[-1]):
        return None
    outside = np.all(profile == profile[0], axis=1)
    inside = np.flatnonzero(~outside)
    if not inside.size:
        return None
    prefix = int(inside[0]), len(profile) - 1 - int(inside[-1])
    # The exact exterior may stop before the optically measured stock. Keep
    # every intervening RGB code. The prefix must end on the measured
    # outward flank of that same material contact.
    broad = plan.exterior_kernels[1]
    for length, signed in zip(prefix, cuts, strict=True):
        outward = len(profile) - length - signed
        if not np.any((0 <= outward) & (outward <= broad)):
            return None
    return NativeContactExteriorAnchor(plan.core_interval[0] + index, tuple(map(int, profile[0])), prefix)


def _both_rails_reach_exterior(plan, rgb, component):
    local, broad, gap = plan.exterior_kernels
    transverse = plan.source_shape[1]
    rows = []
    for index, (profile, stock) in enumerate(zip(rgb, component, strict=True)):
        positions = np.flatnonzero(stock)
        if not positions.size or not broad + gap < positions[0] < transverse // 2 <= positions[-1] < transverse - broad - gap:
            continue
        ends = transverse - int(positions[0]), int(positions[-1]) + 1
        cuts = tuple(cut[np.abs(cut - end) <= gap] for ray, end in zip((profile[::-1], profile), ends, strict=True)
                     for cut in (outward_stock_contacts(ray, local, broad, gap),))
        if all(item.size for item in cuts):
            rows.append((index, _exact_exterior_anchor(plan, index, profile, cuts)))
    for _, samples in groupby(enumerate(rows), key=lambda row: row[1][0] - row[0]):
        run = tuple(row for _, row in samples)
        if len(run) >= plan.short_kernel:
            first = plan.core_interval[0]
            interval = FiniteInterval(first + run[0][0] - .5, first + run[-1][0] + .5)
            anchors = tuple(anchor for _, anchor in run if anchor is not None)
            same_exterior = len({anchor.exterior_rgb for anchor in anchors}) == 1
            selected = anchors[len(anchors) // 2] if same_exterior and len(anchors) >= plan.short_kernel else None
            return interval, selected
    return None


def _separator_read_cost(plan):
    box = plan.source_box
    first, past = plan.core_interval
    exterior_sites = (past - first) * plan.source_shape[1]
    sites = exterior_sites + box.width * box.height
    retained = 4096 + 12 * exterior_sites + (sites + 1) // 2 + 24 * box.height * (box.width // plan.stride)
    held_bytes = 64 * sites
    if plan.measure_source_faces:
        retained += 256 * plan.scene_cell_bound + 128 * plan.long_kernel * len(plan.original_trace_positions)
    # Local visits also cover the second scene labeling against the attached stock.
    return (256 * (sites + exterior_sites) + 32 * box.width * box.height + plan.face_value_visit_bound,
            held_bytes, retained)


def contact_separator_read_fits(work, plan, planes):
    """A complete attempt fits even when both filters admit every native pixel."""
    visits, held, retained = _separator_read_cost(plan)
    facets, filters = len(planes), len(guarded_color_filter_facets(planes))
    box = plan.source_box
    normal_first, normal_past = plan.core_interval
    peak = held
    for length, width in ((box.height, box.width), (normal_past - normal_first, plan.source_shape[1])):
        cost, temporary = guarded_color_filter_cost(length, width, facets, filters)
        visits += cost + 32 * facets * length * width
        peak = max(peak, held + temporary, held + 32 * facets * length * min(width, 32))
    return visits <= work.remaining_visits and peak + retained <= work.remaining_bytes


def admit_contact_separator_read(work, plan, planes, query, occupancy, minimum_photo_width):
    if not contact_separator_read_fits(work, plan, planes):
        return None
    if not plan.measure_source_faces:
        return plan
    box = plan.source_box
    depth = math.ceil(minimum_photo_width / 2)
    low = max(0, math.floor(min(ray.position_px.minimum for face in plan.left_faces for ray in face.rays)) - depth)
    high = min(plan.source_shape[0], math.ceil(max(ray.position_px.maximum for face in plan.right_faces
                                                  for ray in face.rays)) + depth)
    low, high = min(low, box.top), max(high, box.bottom)
    available = max(box.top - low, high - box.bottom)

    def expanded(distance):
        return replace(plan, source_box=Box(box.left, max(low, box.top - distance), box.right,
                                            min(high, box.bottom + distance)))

    lower, upper = 0, available
    while lower < upper:
        middle = (lower + upper + 1) // 2
        if contact_separator_read_fits(work, expanded(middle), planes):
            lower = middle
        else:
            upper = middle - 1
    admitted = expanded(lower)
    traces = query.trace_positions_px
    witnesses = _occupied_cells(occupancy, query, Box(traces[0], admitted.source_box.top,
                                                     traces[-1], admitted.source_box.bottom))
    return replace(admitted, scene_cells=witnesses)


def reserve_contact_separator_read(work, plan):
    visits, held_bytes, retained = _separator_read_cost(plan)
    if not work.reserve(NativeCompartmentStage.CONTACT_STOCK_READ, visits, held_bytes + retained, retain=retained):
        return None
    return held_bytes


def reserve_contact_separator_plan(work, query, contacts, sequence_edges, broad_edges, parents, occupancy):
    point_count = sum(len(item.transitions) + len(item.broad_material_transitions) for item in parents)
    edge_count = len(sequence_edges) + len(broad_edges)
    size = occupancy.occupied_cell_count
    pair_visits = len(contacts) * len(broad_edges) * len(query.trace_positions_px)
    return work.reserve(NativeCompartmentStage.CONTACT_STOCK_PLAN,
        4096 + 64 * point_count + 256 * (edge_count + pair_visits) + 256 * size * len(contacts),
        8192 + 128 * point_count + 256 * edge_count + 256 * size * len(contacts), retain=4096)


def observe_native_contact_separators(field, query, contacts, sequence_edges, broad_edges, measurements,
                                      occupancy, reference, maximum_gap, work, *, minimum_photo_width=0):
    if (not contacts or not broad_edges or occupancy is None or reference is None or work.exhausted
            or field.source_rgb.dtype != np.uint16):
        return ()
    parents = tuple(item for item in measurements if item.coverage.complete)
    if not reserve_contact_separator_plan(work, query, contacts, sequence_edges, broad_edges, parents, occupancy):
        return ()
    raw = {point.transition_id: point for parent in parents
           for point in (*parent.transitions, *parent.broad_material_transitions)}
    edges = {edge.observation_id: edge for edge in sequence_edges}
    source = field.source_rgb if query.boundary_axis == BoundaryAxis.Y else field.source_rgb.transpose(1, 0, 2)
    plans = native_contact_separator_plans(field.source_id, query, source.shape[:2], contacts, edges,
                                           broad_edges, raw, occupancy, maximum_gap, minimum_photo_width)
    planes = np.asarray(reference.planes)
    reads = []
    for proposed in plans:
        if work.exhausted:
            break
        plan = admit_contact_separator_read(work, proposed, planes, query, occupancy, minimum_photo_width)
        if plan is None:
            if proposed.measure_source_faces:
                continue
            break
        box = plan.source_box
        first, past = plan.core_interval
        held_bytes = reserve_contact_separator_read(work, plan)
        if held_bytes is None:
            break
        original = source[box.top:box.bottom, box.left:box.right]
        median = (None if plan.measure_source_faces else
                  np.median(original.reshape(box.height, box.width // plan.stride, plan.stride, 3), axis=2))
        classified, local_color = _observe_stock_color(original, planes, work, held_bytes)
        face_samples = None
        if classified is None:
            linked = None
        elif plan.measure_source_faces:
            connected = source_contact_scenes(plan, classified)
            linked = None
            if connected is not None:
                stock, scenes, body_ids, witnesses = connected
                measured = tuple(observe_source_contact_face(plan, original, stock, scenes, body, side, maximum_gap)
                                 for side, body in zip((-1, 1), body_ids, strict=True))
                if all(measured):
                    linked, face_samples = (stock, witnesses), measured
        else:
            linked = _distinct_scene_faces(plan, median, classified)
        exterior_hex = ''
        core_color = None
        proof = None
        if linked is not None:
            local, witnesses = linked
            native_core = source[first:past]
            exterior_hex = np.asarray(native_core, dtype='<u2').tobytes().hex()
            core, core_color = _observe_stock_color(native_core, planes, work, held_bytes)
            component = None if core is None else _same_stock_full_core(plan, local, core)
            if component is not None:
                continuation = _both_rails_reach_exterior(plan, native_core, component)
                if continuation is not None:
                    interval, anchor = continuation
                    proof = NativeContactSeparatorRefutation(plan.source_id, plan.lane_id, plan.query_id, plan.contact_id,
                        plan.shared_face.observation_id, tuple(face.observation_id for face in plan.left_faces),
                        tuple(face.observation_id for face in plan.right_faces), interval, witnesses, anchor)
        medians = '' if median is None else np.asarray(2 * median, dtype='<u4').tobytes().hex()
        reads.append(NativeContactSeparatorRead(plan, reference, medians, local_color, core_color, exterior_hex, proof,
                                               face_samples))
    return tuple(reads)
