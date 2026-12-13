"""Measure the two end photos of an independently connected stock partition."""

from dataclasses import replace
import math

import numpy as np

from .model import PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC, SPATIAL_SUPPORT_REGION_COUNT
from .native_aperture_compartments import _source_width_pairs
from .native_aperture_raster import _scene_candidate_cells, stock_reference_sampling
from .native_clipped_optical_ordinals import _read_rgb
from .native_compartment_work import NativeCompartmentStage as Stage
from .native_film_material import NativeFilmMaterialReference, _distance, _sample_interior_windows, paired_stock_color_planes
from .native_guarded_divider_width import GuardedDividerWidthRead, measure_registered_wall_faces
from .observation_types import BoundaryEdgeMeasurementBasis as Basis
from .robust_line_fit import intersect_physical_line_regions, physical_line_region
from .template_frame_width import NativeCompartmentWidthEvidence


def _terminal_pair(attempt, candidates, edges, traces):
    """Bind all signed contacts and each original scene witness to this end compartment."""
    plan = attempt.plan
    if plan.recovery is not None or attempt.original_exterior_mask_hex or attempt.original_clipped_exterior_rgb_hex:
        return None
    face = plan.inner_face
    edge = edges.get(face.observation_id)
    if (edge is None or edge.physical_line_region is None or edge.full_direction_interval_degrees is None
            or edge.measurement_basis not in (Basis.DIRECT_TRACE, Basis.DIRECT_WITH_AGGREGATE)
            or edge.polarity != face.polarity or face.polarity != (-1 if plan.increasing else 1)
            or tuple(ray.trace_px for ray in face.rays) != traces
            or {ray.transition_id for ray in face.rays} != set(edge.transition_ids)):
        return None
    confirmed = tuple(read.evidence for read in attempt.stock_reads if read.evidence is not None)
    if not confirmed:
        return None
    region = edge.physical_line_region
    cap = math.tan(math.radians(SPEC.maximum_measurable_line_angle_degrees))
    for proof in confirmed:
        contacts = proof.attached_inner_contacts
        if (len(proof.scene_components) != 1 or tuple(t for t, _ in contacts) != traces
                or len(proof.original_scene_ids) != SPATIAL_SUPPORT_REGION_COUNT):
            return None
        signed = physical_line_region(contacts, cap, region.reference_trace_px)
        if signed is None:
            return None
        region = intersect_physical_line_regions(region, signed)
        if region is None:
            return None
        if len(proof.attached_scene_boxes) != len(proof.original_scene_ids):
            return None
        for region_index, (parent, box) in enumerate(zip(proof.original_scene_ids, proof.attached_scene_boxes, strict=True)):
            if (parent, box) not in candidates or not any(cell.spatial_region == region_index
                    and cell.content_observation_id == parent and cell.box == box for cell in plan.scene_cells):
                return None
    return edge.observation_id, plan.outer_material_id


def _wall_pair(index, increasing, wall, extent, traces, edges, resolutions, maximum_gap):
    """Only an unambiguous cross-height registration can name the interior face."""
    sign = -1 if increasing else 1
    options = []
    for match in resolutions:
        identity = match.final_edge_observation_id
        if identity is None or match.compatible_existing_edge_ids != (identity,):
            continue
        direct, peer = edges[identity], edges[match.support_observation_id]
        if (direct.measurement_basis not in (Basis.DIRECT_TRACE, Basis.DIRECT_WITH_AGGREGATE)
                or peer.measurement_basis != Basis.CROSS_HEIGHT_AGGREGATE
                or direct.trace_coordinates_px != traces or not set(peer.trace_coordinates_px).issubset(traces)
                or any(row.polarity != sign or row.physical_line_region is None
                       or row.full_direction_interval_degrees is None for row in (direct, peer))):
            continue
        bounds = direct.effective_full_position_interval_px
        gap = wall.first - bounds.maximum if increasing else bounds.minimum - (wall.first + len(wall.material))
        if 0 < gap <= maximum_gap and extent.contains(bounds.minimum) and extent.contains(bounds.maximum):
            options.append((index, increasing, direct, peer))
    return options[0] if len(options) == 1 else None


def _stock_references(donor, shape, query, edges, raw, cores, encoded, work):
    # Use the registered terminal donor, but only its original core inside
    # a third wall, disjoint from both measured end dividers.
    scale = query.trace_axis_scale_px_per_mm.maximum
    radii = (SPEC.local_window_px(scale)-1)//2, (SPEC.broad_material_window_px(scale)-1)//2
    planned = tuple(stock_reference_sampling(shape, donor, edges, raw, query.trace_positions_px, r) for r in radii)
    if radii[0] >= radii[1] or any(p is None for p in planned) or planned[0][0] != planned[1][0]:
        return ()
    windows = planned[0][0]
    options = tuple(i for i, (first, past) in enumerate(cores) if 0 < i < len(cores)-1
                    and all(low <= first < past <= high for _, _, _, low, high in windows))
    if len(options) != 1:
        return ()
    index, = options
    first, past = cores[index]
    local = tuple((left, right, trace, 0, past-first) for left, right, trace, _, _ in windows)
    count = (past-first) * len(local)
    sites = (past-first) * shape[1]
    visits = 2 * 64 * count**2 + 24 * sum(2*r+1 for r in radii) * count + 32 * sites
    retained = 8192 + 2048 * count
    temporary = retained + 64 * (sites + (2*radii[1]+1)*count)
    if not work.reserve(Stage.FILM_REFERENCE, visits, temporary, retain=retained):
        return ()
    rgb = _read_rgb(encoded[index], (past-first, shape[1]))
    references = []
    for radius in radii:
        samples = tuple(replace(core, coordinate_range=(first, past))
                        for core in _sample_interior_windows(rgb, local, radius))
        hull = paired_stock_color_planes(np.asarray([v for row in samples for v in row.transverse_median_rgb], dtype=float))
        if not hull:
            return ()
        references.append(NativeFilmMaterialReference(radius, samples, hull))
    return tuple(references)


def _end_width(source_id, query, template, ends, faces, edges):
    if len(faces) != 2 or any(face is None or tuple(s.trace for s in face.samples) != query.trace_positions_px
                              for face in faces):
        return None
    inside = tuple((face.original_edge_id, face.material_group_id) for face in faces)
    contacts = (ends[0], inside[0], inside[1], ends[1])
    groups = tuple(group for _, group in contacts)
    if len(set(groups)) != 4 or len({key for key, _ in contacts}) != 4:
        return None
    raw = [set(edges[key].transition_ids) for key, _ in contacts]
    for index, face in enumerate(faces, 1):
        raw[index].update(key for sample in face.samples for key in sample.source_transition_ids)
    if not all(raw) or any(not ids.isdisjoint(other) for i, ids in enumerate(raw) for other in raw[i+1:]):
        return None
    ordered = contacts[::template.direction]
    roles = tuple(({key: group}, {end: last}) for (key, group), (end, last)
                  in zip(ordered[::2], ordered[1::2], strict=True))
    pairs = _source_width_pairs(roles, edges, template.direction, template.frame_width_px)
    return NativeCompartmentWidthEvidence(source_id, query.lane_id, groups, pairs) if pairs else None


def measure_terminal_partition_width(source, shape, query, template, occupancy, scene, terminals, walls, cores,
                                     encoded, bands, edges, raw, resolutions, planes, work, *, saved=None,
                                     replay_faces=None):
    if terminals is None or len(walls) < 3 or len(terminals.paired_source_references) != 2:
        return None
    traces = query.trace_positions_px
    count = occupancy.occupied_cell_count
    rows = len(edges) + len(bands) + len(resolutions) + sum(len(row.plan.scene_cells) for row in terminals.attempts)
    temporary = 65536 + 768 * count + 512 * rows
    if not work.reserve(Stage.MATERIAL_FACE_PLAN, 65536 + 256*count + 128*rows*(1+len(traces)), temporary):
        return None
    attempts = sorted((row for row in terminals.attempts if row.supported), key=lambda row: row.plan.increasing)
    if (len(attempts) != 2 or tuple(row.plan.increasing for row in attempts) != (False, True)
            or any((row.plan.source_id, row.plan.query_id, row.plan.lane_id, row.plan.direction,
                       row.plan.source_shape, row.plan.width_axis) != (
                           work.source_id, query.query_id, query.lane_id, template.direction, shape, query.boundary_axis)
                   for row in attempts)
            or tuple((row.plan.increasing, row.plan.outer_face.observation_id) for row in attempts) !=
               tuple((ref.plan.increasing_side, ref.plan.outer_edge_id) for ref in terminals.paired_source_references)):
        return None
    donor = next((band for band in bands if band.observation_id == terminals.donor_band_id), None)
    if donor is None:
        return None
    cells = _scene_candidate_cells(occupancy, (), query, source_limits=(0, shape[0]))
    ends, plans = [], []
    for attempt, part, i in zip(attempts, scene.geometry.compartments[::len(walls)], (0, len(walls)-1), strict=True):
        low, high = walls[i].original_stock_columns
        radius = (SPEC.local_window_px(query.trace_axis_scale_px_per_mm.maximum) - 1) // 2
        if not low <= traces[0] - radius < traces[-1] + radius < high:
            return None
        pair = _terminal_pair(attempt, {cells[k] for k in part.witness_indices}, edges, traces)
        plan = _wall_pair(i, not attempt.plan.increasing, walls[i], part.source_normal_extent_px, traces,
                          edges, resolutions, template.gap_prior_px.maximum)
        if pair is None or plan is None:
            return None
        ends.append(pair)
        plans.append(plan)
    del cells
    references = _stock_references(donor, shape, query, edges, raw, cores, encoded, work)
    if not references:
        return None
    if source is not None:
        faces = measure_registered_wall_faces(source, walls, query, plans, raw, planes, references, work)
    else:
        if saved is None or saved.references != references:
            raise ValueError('terminal source width lost the original two-scale wall reference')
        faces = replay_faces(saved, shape, walls, query, plans, edges, raw, planes, work)
    return GuardedDividerWidthRead(references, faces, _end_width(work.source_id, query, template, ends, faces, edges))


def terminal_photo_witnesses(width, terminals, count):
    """Use only the same measured end scenes accepted by the independent width read."""
    if width is None or width.evidence is None:
        return ()
    result = []
    for attempt in terminals.attempts:
        if not attempt.supported:
            continue
        ordinal = count if attempt.plan.increasing else 1
        confirmed = tuple(read.evidence for read in attempt.stock_reads if read.evidence is not None)
        first = confirmed[0]
        if any((other.original_scene_ids, other.attached_scene_boxes) !=
               (first.original_scene_ids, first.attached_scene_boxes) for other in confirmed[1:]):
            return ()
        result.extend((ordinal, box, parent) for parent, box in
                      zip(first.original_scene_ids, first.attached_scene_boxes, strict=True))
    return tuple(result)


def _terminal_core(plan, traces):
    left, right = plan.inner_face, plan.outer_face
    if not plan.increasing:
        left, right = right, left
    if any(tuple(ray.trace_px for ray in face.rays) != traces for face in (left, right)):
        return None
    low = math.floor(max(ray.position_px.maximum for ray in left.rays)) + 1
    high = math.ceil(min(ray.position_px.minimum for ray in right.rays))
    if high-low < plan.short_kernel:
        return None
    return (low, low+plan.short_kernel) if plan.increasing else (high-plan.short_kernel, high)


def _terminal_wall(attempt, query, kernels, work):
    """Confirm the innermost strip of terminal stock against its original connected component."""
    from scipy.ndimage import label
    from .native_contact_separator import _complete_stock_core
    from .native_optical_compartments import OpticalStockCorePlan, optical_stock_wall
    from .native_photo_material_membership import _unpack
    from .native_terminal_exterior_prefix import terminal_exterior_read_interval

    plan = attempt.plan
    exterior = attempt.full_exterior
    if exterior is None or exterior.measured_front is None:
        return None
    traces = query.trace_positions_px
    core = _terminal_core(plan, traces)
    interval = terminal_exterior_read_interval(plan, query.boundary_axis_scale_px_per_mm.maximum)
    reads = tuple(read for read in attempt.stock_reads if read.evidence is not None and read.reference.radius_px == 0)
    if core is None or interval is None or len(reads) != 1:
        return None
    first, past = core
    start, stop = interval
    box = plan.source_box
    if not (start <= first < past <= stop and box.top <= first < past <= box.bottom):
        return None
    read, = reads
    transverse = plan.source_shape[1]
    sites = (past-first)*transverse
    original = (stop-start)*transverse
    retained = box.height*box.width
    facets = len(read.reference.planes)
    visits = 4096 + 24*original + 64*retained + (160 + 16*facets)*sites
    scratch = 65536 + 24*original + 48*retained + 64*sites + 32*facets*min(32, transverse)*(past-first)
    if not work.reserve(Stage.STOCK_OPTICAL_RIM_PLAN, visits, scratch):
        return None
    rgb = _read_rgb(exterior.original_rgb_hex, (stop-start, transverse))[first-start:past-start].copy()
    planes = np.asarray(read.reference.planes)
    classified = np.empty(rgb.shape[:2], dtype=bool)
    for x in range(0, transverse, 32):
        classified[:, x:x+32] = _distance(rgb[:, x:x+32], planes) == 0
    rail = OpticalStockCorePlan(plan.source_shape, core, traces, plan.short_kernel, kernels)
    connected = _complete_stock_core(rail, classified)
    if connected is None:
        return None
    mask = _unpack(read.material_mask_hex, (box.height, box.width))
    overlap = slice(first-box.top, past-box.top)
    inside = slice(box.left, box.right)
    if (not np.array_equal(mask[overlap], classified[:, inside]) or
            set(label(mask)[0][overlap][connected[:, inside]]) != {read.evidence.stock_component}):
        return None
    del mask, connected
    wall = optical_stock_wall(rail, rgb, classified, work, include_exact_rails=True, retain_connected_contacts=True)
    if wall is None or wall.exact_anchor is None or wall.exact_anchor.exterior_rgb != exterior.measured_front[0]:
        return None
    return wall


def measure_terminal_partition_height(source, shape, query, template, cross_traces, terminals, walls,
                                      width, edges, planes, work, *, replay=None):
    from .native_guarded_raster_height import measure_signed_rim_scopes, measured_rail_span
    from .native_optical_compartments import optical_compartment_kernels
    from .native_optical_exterior import OpticalExteriorPlan
    from ...domain import FiniteInterval

    if width is None or width.evidence is None:
        return None
    planning = 4096 + 128 * (len(cross_traces) + len(query.trace_positions_px) + len(terminals.attempts))
    if not work.reserve(Stage.STOCK_OPTICAL_RIM_PLAN, planning, planning + 16384):
        return None
    pixels = None if source is None else source.transpose(1, 0, 2)
    kernels = optical_compartment_kernels(query)
    scopes = []
    for attempt in terminals.attempts:
        if not attempt.supported:
            continue
        high = attempt.plan.increasing
        divider = walls[-1 if high else 0]
        if divider.exact_anchor is None:
            continue
        end = _terminal_wall(attempt, query, kernels, work)
        if end is None or divider.exact_anchor.exterior_rgb != end.exact_anchor.exterior_rgb:
            continue
        inner = edges[attempt.plan.inner_face.observation_id].effective_full_position_interval_px
        middle = edges[width.faces[int(high)].original_edge_id].effective_full_position_interval_px
        if high:
            scopes.append((template.count, math.ceil(middle.maximum), math.floor(inner.minimum), divider, end))
        else:
            scopes.append((1, math.ceil(inner.maximum), math.floor(middle.minimum), end, divider))
    if not scopes:
        return None

    def read_side(before, after, side, previous):
        low, high = before.exact_anchor.trace_px, after.exact_anchor.trace_px
        span = FiniteInterval(low, high)
        rails = (before.sides[side], after.sides[side])
        plan = OpticalExteriorPlan(work.source_id, query.lane_id, query.boundary_axis, terminals.donor_band_id,
            shape[1], shape[0], span, span, (), kernels, rails, 0)
        return measured_rail_span(pixels, plan, low, high, side, work, previous, ('', ''))

    return measure_signed_rim_scopes(pixels, query, cross_traces, template, work, scopes, read_side,
                                     width.references, planes, kernels, replay)
