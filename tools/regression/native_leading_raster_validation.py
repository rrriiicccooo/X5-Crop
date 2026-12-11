"""Rebuild the two native terminal reads used around a measured film leader."""

from hashlib import sha256
import math

import numpy as np
from scipy.ndimage import label

from x5crop.domain import Box
from x5crop.detection.photo_geometry.model import (
    BoundaryRole, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC, SPATIAL_SUPPORT_REGION_COUNT,
)
from x5crop.detection.photo_geometry.native_aperture_leader_connection import (
    _cube, _occupied_cells, _original_faces, _profile_response_rows, _project_read, _scene_connections,
    _scene_planes, _stock_connections,
)
from x5crop.detection.photo_geometry.native_aperture_terminals import _scene_witnesses, _terminal_candidates
from x5crop.detection.photo_geometry.native_compartment_work import NativeCompartmentStage
from x5crop.detection.photo_geometry.native_exterior_cross_support import NATIVE_CODE
from x5crop.detection.photo_geometry.native_film_material import _distance
from x5crop.detection.photo_geometry.native_photo_material_membership import _unpack


def _exact_terminal_samples(candidates, points, traces, rows, limits, *, half_pixel):
    matches = []
    for edge in candidates:
        specific = tuple(points.get(identity) for identity in edge.transition_ids)
        if any(point is None for point in specific):
            continue
        by_trace = {point.trace_coordinate_px: point for point in specific}
        if tuple(sorted(by_trace)) != traces:
            continue
        if all(limits[0] < row < limits[1] - 1
               and by_trace[trace].physical_position_interval_px.contains(row - half_pixel)
               for trace, row in zip(traces, rows, strict=True)):
            samples = tuple((trace, row, by_trace[trace].transition_id) for trace, row in zip(traces, rows, strict=True))
            matches.append((edge.observation_id, samples))
    return tuple(matches)


def replay_mixed_terminal_start(evidence, inputs, content, work, *, depth, rail):
    """Replay preflight and the original inward-end read before divider planning."""
    _, right = evidence.raster_measurement.terminals
    normal, transverse = evidence.source_shape
    query = inputs.query
    traces = query.trace_positions_px
    low_limits, high_limits = (0, depth), (normal - depth, normal)
    low = _terminal_candidates(inputs.sequence_edges, BoundaryRole.START, low_limits, traces)
    high = _terminal_candidates(inputs.sequence_edges, BoundaryRole.END, high_limits, traces)
    sites = depth * transverse
    visits = 96 * sites + 128 * content.occupied_cell_count
    if low and high:
        raise ValueError("native leader does not follow the registered bare-terminal preflight")

    reserve = 8192 + (sites + 3) // 4 + 64 * len(traces)
    work.reserve(NativeCompartmentStage.SOURCE_EXTERIOR, visits, visits + reserve, retain=reserve)
    exterior = right.exterior
    rows = tuple(row for _, row, _ in exterior.exact_front_samples)
    if (exterior.normal_read_interval != high_limits or exterior.trace_rail_depth != rail
            or not _exterior_codes(exterior.rgb_minimum, exterior.rgb_maximum)
            or len(rows) != len(traces)
            or _exact_terminal_samples(high, inputs.points, traces, rows, high_limits, half_pixel=.5)
            != ((right.observation_id, exterior.exact_front_samples),)):
        raise ValueError("native inward terminal lost its unique original half-pixel interface")

    for trace, _, identity in exterior.exact_front_samples:
        if evidence.positions_by_transition.get(identity) != (trace, inputs.points[identity].physical_position_interval_px):
            raise ValueError("native inward terminal changed its original registered peak")

    _validate_inward_scene(evidence, right, query, content, high_limits)


def _exterior_codes(low, high):
    return all(0 <= one <= two <= 65535 and two - one <= NATIVE_CODE
               for one, two in zip(low, high, strict=True))


def _captured_mask(encoded, checksum, shape):
    mask = _unpack(encoded, shape)
    if sha256(bytes.fromhex(encoded)).hexdigest() != checksum:
        raise ValueError("native terminal mask changed after its original measurement")
    return mask


def _validate_inward_scene(evidence, terminal, query, content, limits):
    read = terminal.inward_read
    scale = query.boundary_axis_scale_px_per_mm.maximum
    gap, window = SPEC.transition_gap_px(scale), SPEC.local_window_px(scale)
    if (read.gap_px, read.window_px) != (gap, window):
        raise ValueError("native inward terminal changed its registered RGB windows")

    start, end = limits
    first_trace, *_, last_trace = query.trace_positions_px
    mask = _captured_mask(read.foreground_mask, read.foreground_sha256, (end - start, evidence.source_shape[1]))
    if mask[:, :first_trace].any() or mask[:, last_trace + 1:].any():
        raise ValueError("native inward terminal widened its original trace-bounded scene")
    windows = []
    for trace, row, _ in terminal.exterior.exact_front_samples:
        if (row - window < start or row - window >= row - gap or not mask[row - start - 1, trace]
                or mask[row - start:, trace].any()):
            raise ValueError("native inward terminal lost the foreground-to-exterior pixel interface")
        windows.append((trace, row - window - start, row - gap - start))
    components, _ = label(mask)
    shared = set.intersection(*(set(components[first:past, trace]) - {0} for trace, first, past in windows))
    if len(shared) != 1:
        raise ValueError("native inward terminal lost its shared source scene")
    identity, = shared
    anchors = tuple((trace, start + first + int(np.flatnonzero(components[first:past, trace] == identity)[-1]))
                    for trace, first, past in windows)
    witnesses = _scene_witnesses(content, components, identity, query=query, first_row=start, increasing=True)
    if anchors != read.trace_anchors or witnesses != terminal.scene_witnesses:
        raise ValueError("native inward terminal changed its original scene anchors or independent cells")
    _validate_witness_extents(witnesses, evidence.compartments[-1].source_normal_extent_px)


def _validate_witness_extents(witnesses, extent):
    if any(not extent.contains(witness.box.top - .5) or not extent.contains(witness.box.bottom - .5)
           for witness in witnesses):
        raise ValueError("native terminal borrowed scene cells outside its measured compartment")


def _response_rows(profile_rgb, point, normal, planes, *, local, broad, gap, into_leader):
    interval = point.physical_position_interval_px
    start, stop = math.ceil(interval.minimum), math.floor(interval.maximum) + 1
    first, past = start - broad, stop + broad
    if (not 0 <= first < start < stop < past <= normal or len(profile_rgb) != past - first
            or any(not 0 <= code <= 65535 for row in profile_rgb for code in row)):
        raise ValueError("native leader lost an original guarded RGB profile")
    return _profile_response_rows(np.asarray(profile_rgb, dtype=float), start, stop, planes,
                                  local=local, broad=broad, gap=gap, into_leader=into_leader)


def _validate_leader_faces(saved, original, exterior_depth, normal, planes, *, local, broad, gap):
    (_, outer), (_, aperture) = original
    if len(saved.faces) != len(outer):
        raise ValueError("native leader changed the complete original face lattice")
    for face, exterior_point, scene_point in zip(saved.faces, outer, aperture, strict=True):
        exterior_peak = exterior_point.physical_position_interval_px
        aperture_peak = scene_point.physical_position_interval_px
        stock = (math.ceil(exterior_peak.maximum) + broad + gap, math.floor(aperture_peak.minimum) - broad - gap)
        if ((face.trace, face.outer_peak_id, face.aperture_peak_id, face.outer_query_id,
             face.aperture_query_id, face.aperture_position_px, face.stock_rows)
                != (exterior_point.trace_coordinate_px, exterior_point.transition_id, scene_point.transition_id,
                    exterior_point.query_id, scene_point.query_id, aperture_peak, stock)
                or not 0 < face.exterior_last < exterior_depth - 1 or stock[0] >= stock[1]):
            raise ValueError("native leader borrowed an original registered face or guarded stock interval")
        outer_rows = _response_rows(face.outer_profile_rgb, exterior_point, normal, planes,
                                    local=local, broad=broad, gap=gap, into_leader=True)
        aperture_rows = _response_rows(face.aperture_profile_rgb, scene_point, normal, planes,
                                       local=local, broad=broad, gap=gap, into_leader=False)
        if (not outer_rows or not aperture_rows or face.outer_response_rows != outer_rows
                or face.aperture_response_rows != aperture_rows
                or not any(abs((face.exterior_last + .5) - row) <= broad for row in outer_rows)):
            raise ValueError("native leader changed its two-scale original RGB response or exterior interface")


def _validate_leader_stock(saved, column_bounds, bounds, content, query, planes, work, *, radius, gap, broad):
    sites = bounds.width * bounds.height
    work.reserve(NativeCompartmentStage.LEADING_MATERIAL, 40 * sites + 64 * content.occupied_cell_count,
                 24 * sites + 384 * content.occupied_cell_count, retain=(sites + 3) // 4 + 8192)
    stock = saved.stock
    if (stock.bounds != bounds or saved.stock_column_bounds != column_bounds or stock.original_scene_witnesses
            or any(not bounds.top <= row < bounds.bottom for face in saved.faces for row in (
                face.stock_rows[0], face.stock_rows[1] - 1))):
        raise ValueError("native leader stock changed its source bounds")
    mask = _captured_mask(stock.mask, stock.mask_sha256, (bounds.height, bounds.width))
    rows = np.arange(bounds.top, bounds.bottom)[:, None]
    starts, stops = np.asarray(column_bounds).T
    if np.any(mask & ((rows < starts) | (rows >= stops))):
        raise ValueError("native leader stock borrowed pixels outside the measured original faces")
    if _stock_connections(mask, bounds, saved.faces, radius=radius, gap=gap, broad=broad) != (
            stock.ray_anchors, saved.stock_face_links):
        raise ValueError("native leader lost the connected stock behind its original faces")

    cells = tuple(cell for cell in _occupied_cells(content, query, bounds) if all(
        first <= cell.box.top < cell.box.bottom <= past
        for first, past in column_bounds[cell.box.left - bounds.left:cell.box.right - bounds.left]
    ))
    areas = tuple(cell.box.width * cell.box.height for cell in cells)
    retained = 4096 + 192 * len(cells)
    work.reserve(NativeCompartmentStage.LEADING_MATERIAL, 96 * sum(areas) + (16 + 32 * len(planes)) * len(cells),
                 128 * max(areas, default=1) + retained, retain=retained)
    colors = saved.leader_cell_median_rgb
    if (len(colors) != len(cells)
            or any(not 0 <= code <= 65535 or code * 2 != int(code * 2) or area % 2 and code != int(code)
                   for color, area in zip(colors, areas, strict=True) for code in color)
            or any(_distance(np.asarray(color), planes) > 0 for color in colors)):
        raise ValueError("native leader lost the original colors of its independently occupied stock cells")


def _validate_leader_scene(saved, normal, content, query, aperture, photo_limit, extent, planes, work, *, gap, local):
    first_trace, *_, last_trace = query.trace_positions_px
    start = math.floor(min(point.physical_position_interval_px.minimum for point in aperture))
    guarded = math.ceil(max(point.physical_position_interval_px.maximum for point in aperture))
    if not 0 <= start < guarded < photo_limit <= normal:
        raise ValueError("native leader lost its separately guarded original photo aperture")
    cells = _occupied_cells(content, query, Box(first_trace, guarded, last_trace + 1, photo_limit))
    reached = tuple(min((cell.box.bottom for cell in cells if cell.spatial_region == region), default=None)
                    for region in range(SPATIAL_SUPPORT_REGION_COUNT))
    if any(row is None for row in reached):
        raise ValueError("native leader scene lost original occupied cells in an independent region")
    past = max(max(reached), max(face.aperture_response_rows[-1] + local for face in saved.faces))
    bounds = Box(first_trace, start, last_trace + 1, past)
    facets = _scene_planes(planes)
    capture = saved.scene
    if (past > photo_limit or capture.bounds != bounds or saved.scene_plane_indices != facets
            or min(face.aperture_response_rows[0] + gap for face in saved.faces) < start):
        raise ValueError("native leader scene changed its original read bounds or stock plane selection")
    sites = bounds.width * bounds.height
    rows_per_read = min(32, bounds.height)
    work.reserve(NativeCompartmentStage.APERTURE_SCENES, (64 + 16 * len(facets)) * sites + 128 * content.occupied_cell_count,
                 24 * sites + 32 * bounds.width * rows_per_read * (len(facets) + 8) + 4096, retain=(sites + 3) // 4 + 8192)
    mask = _captured_mask(capture.mask, capture.mask_sha256, (bounds.height, bounds.width))
    observed = _scene_connections(mask, bounds, saved.faces, tuple(cell for cell in cells if cell.box.bottom <= past),
                                  gap=gap, local=local)
    if observed != (capture.ray_anchors, capture.original_scene_witnesses):
        raise ValueError("native leader lost the common inward scene or its original occupied cells")
    _validate_witness_extents(capture.original_scene_witnesses, extent)


def replay_leading_connection(evidence, inputs, leader, content, work, *, depth, rail):
    raster = evidence.raster_measurement
    terminal = raster.terminals[0]
    saved = terminal.proof
    divider = raster.dividers[0]
    donor = raster.donor_attempts[-1]
    normal, transverse = evidence.source_shape
    query = inputs.query
    traces = query.trace_positions_px
    original = _original_faces(query, leader, inputs.source_edges, inputs.points, inputs.polarity_source)
    scale = query.boundary_axis_scale_px_per_mm.maximum
    local, broad, gap = SPEC.local_window_px(scale), SPEC.broad_material_window_px(scale), SPEC.transition_gap_px(scale)
    radius = (SPEC.broad_material_window_px(query.trace_axis_scale_px_per_mm.maximum) - 1) // 2
    low, high = saved.exterior_reference
    photo_limit = divider.read_interval[0]
    if (original is None or saved.source_id != evidence.source_id or saved.query_id != query.query_id
            or saved.leader_band_id != leader.observation_id or saved.donor_band_id != donor.band.observation_id
            or saved.divider_material_id != divider.material_id or terminal.observation_id != original[1][0].observation_id
            or saved.exterior_read_interval != (0, depth) or saved.rail_width != rail or not _exterior_codes(low, high)
            or not 0 < rail <= traces[0] - radius or not traces[-1] + radius < transverse - rail
            or not depth < photo_limit < normal
            or tuple(join.side_increasing for join in divider.joins) != (False, True)
            or any(any(a > d + NATIVE_CODE or c > b + NATIVE_CODE for a, b, c, d in zip(
                join.exterior_rgb_minimum, join.exterior_rgb_maximum, low, high, strict=True)) for join in divider.joins)):
        raise ValueError("native leader changed its source, registered stock, or independently measured exterior")

    sites = depth * transverse
    work.reserve(NativeCompartmentStage.SOURCE_EXTERIOR, 96 * sites, 96 * sites + 8192, retain=8192)
    (outer_edge, outer), (aperture_edge, aperture) = original
    reference = donor.reference
    planes = np.asarray(reference.planes)
    color_rows = sum(len(core.transverse_median_rgb) for core in reference.cores)
    left, right = traces[0] - radius, traces[-1] + radius + 1
    vertices = len(outer_edge.physical_line_region.vertices) + len(aperture_edge.physical_line_region.vertices)
    profile_rows = sum(2 * broad + 1 + math.ceil(p.physical_position_interval_px.width) for p in (*outer, *aperture))
    retained = 65536 + 192 * profile_rows
    work.reserve(NativeCompartmentStage.LEADING_MATERIAL,
                 128 * color_rows + 32 * (right - left) * (vertices + 1)
                 + profile_rows * (16 + 128 * (2 * radius + 1) + 32 * len(planes)),
                 retained + 128 * color_rows + 64 * (right - left) + 64 * profile_rows * (2 * radius + 1 + len(planes)),
                 retain=retained)
    colors = _cube(planes, reference)
    if colors is None or tuple(tuple(map(int, color)) for color in colors) != (saved.stock_color, saved.stock_low, saved.stock_high):
        raise ValueError("native leader changed the colors proved by its independent internal stock donor")
    _validate_leader_faces(saved, original, depth, normal, planes, local=local, broad=broad, gap=gap)
    column_bounds = tuple((math.ceil(_project_read(outer_edge, trace).maximum) + 1,
                           math.floor(_project_read(aperture_edge, trace).minimum) - 1) for trace in range(left, right))
    start, stop = min(first for first, _ in column_bounds), max(past for _, past in column_bounds)
    if not 0 <= start < stop <= normal:
        raise ValueError("native leader stock left its source raster")
    _validate_leader_stock(saved, column_bounds, Box(left, start, right, stop), content, query, planes, work,
                           radius=radius, gap=gap, broad=broad)
    _validate_leader_scene(saved, normal, content, query, aperture, photo_limit,
                           evidence.compartments[0].source_normal_extent_px, planes, work, gap=gap, local=local)
