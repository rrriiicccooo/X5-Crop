"""Close optical photo compartments when opaque material reaches one TIFF end."""

from dataclasses import dataclass, replace
import math
import re

import numpy as np

from ...domain import Box, FiniteInterval, ObservationId
from .model import NATIVE_CODE, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC
from .native_aperture_leader_connection import _occupied_cells
from .native_aperture_raster import (
    _scene_candidate_cells, _scene_cells, reserve_scene_color_reads, reserve_scene_inventory,
    stock_reference_sampling,
)
from .native_compartment_work import NativeCompartmentStage
from .native_contact_photo_span import PhotoSpanFace
from .native_contact_separator import (
    NativeContactSeparatorPlan, _complete_stock_core, _observe_spectral_color, _observe_stock_color,
    _same_stock_full_core, reserve_spectral_contact_core, reserve_spectral_contact_local, source_contact_scenes,
    spectral_contact_core_preflight, spectral_contact_local_preflight,
)
from .native_film_material import NativeFilmMaterialReference, _sample_interior_windows, paired_stock_color_planes
from .native_material_compartments import observe_material_partition
from .native_optical_compartments import (
    OpticalStockCorePlan, measured_compartment_normal_intervals, optical_compartment_intervals,
    optical_compartment_kernels, optical_compartment_rail_plan, optical_stock_wall,
    reserve_optical_compartment_prefixes, reserve_optical_compartment_rails,
)
from .native_optical_exterior import (
    OpticalExteriorObservation, _original_prefix_lengths, _signed_cuts, connected_rail_ranges,
    replay_optical_prefix_lengths, replay_optical_signed_cuts,
)
from .native_ordinal_role_evidence import NativeOrdinalRoleEvidence
from .native_photo_material_membership import _pack, _unpack
from .native_raster_guarded_partition import (
    GuardedRasterTerminalFront, _bind_terminal_front, _terminal_plans, guarded_direct_positions,
    guarded_stock_donors, reserve_guarded_ordinal_membership, reserve_guarded_terminal_front,
)
from .native_separator_face_extension import _original_face
from .native_single_aperture import earlier_aperture_cannot_be_complete
from .native_source_material_reference import capture_source_exterior_rgb, source_exterior_front_coordinates
from .native_stock_partition import _stock_interval_registration, reserve_stock_interval_registration, stock_candidate_runs
from .observation_types import BoundaryEdgeMeasurementBasis, BoundaryEvidenceState, SeparatorMaterialPolarity


@dataclass(frozen=True, slots=True)
class ClippedOpticalCompartmentRead:
    source_end_rgb_hex: str
    opaque_face_id: ObservationId
    opaque_rail_rgb_hex: str
    opaque_prefix_mask_hex: str
    scanner_front: GuardedRasterTerminalFront
    stock_band_id: ObservationId
    stock: NativeFilmMaterialReference
    stripe_medians_hex: str
    divider_rgb_hex: tuple[str, ...]
    scene_attachment_rgb_hex: str
    optical_median_blocks: tuple[tuple[str, ...], tuple[str, ...]]
    scanner_terminal_rgb_hex: str
    exterior: OpticalExteriorObservation
    exterior_prefix_masks: tuple[tuple[str, ...], tuple[str, ...]]
    photo_intervals: tuple[tuple[FiniteInterval, FiniteInterval], ...]
    original_edge_extents: tuple[tuple[ObservationId, FiniteInterval], ...]

    def required_native_aperture_positions(self, fit):
        extents = dict(self.original_edge_extents)
        bindings = fit.role_bindings
        if any(binding is not None and binding.observation_id not in extents for binding in bindings):
            return None
        return tuple(tuple(extents[binding.observation_id] for binding in bindings[index:index + 2]
                           if binding is not None) for index in range(0, len(bindings), 2))


def _registered_edge_extents(edges, roles, work):
    count = sum(len(edge.transition_ids) for edge in edges)
    retain = 4096 + 128 * len(edges)
    temporary = 4096 + 128 * len(roles.raw_position_records) + 32 * count
    if not work.reserve(NativeCompartmentStage.SOURCE_MEMBERSHIP, 8192 + 64 * count,
                        temporary + retain, retain=retain):
        return None
    extents = []
    for edge in edges:
        positions = roles.raw_positions_for(edge)
        if positions and len(positions) == len(edge.transition_ids) and tuple(sorted(positions)) == edge.trace_coordinates_px:
            extents.append((edge.observation_id, FiniteInterval(min(interval.minimum for interval in positions.values()),
                                                              max(interval.maximum for interval in positions.values()))))
    return tuple(extents)


def _rgb_bytes(pixels):
    return np.asarray(pixels, dtype="<u2").tobytes().hex()


_LOWER_HEX = re.compile("[0-9a-f]*")


def _validate_rgb(encoded, shape):
    size = math.prod(shape) * 3
    if type(encoded) is not str or len(encoded) != 4 * size or _LOWER_HEX.fullmatch(encoded) is None:
        raise ValueError("optical compartment lost registered original RGB")


def _read_rgb(encoded, shape):
    _validate_rgb(encoded, shape)
    return np.frombuffer(bytes.fromhex(encoded), dtype="<u2").reshape(*shape, 3)


def clipped_optical_terminal_plan(source_end_rgb, shape, query, occupancy, edges, raw, template):
    opaque = np.all(source_end_rgb <= NATIVE_CODE, axis=(1, 2))
    if opaque.sum() != 1:
        return None
    high_end = bool(opaque[1])
    toward_photo = -1 if high_end else 1
    traces = query.trace_positions_px
    direct_bases = (BoundaryEdgeMeasurementBasis.DIRECT_TRACE, BoundaryEdgeMeasurementBasis.DIRECT_WITH_AGGREGATE)
    faces = (edge for edge in edges if edge.polarity == toward_photo and edge.trace_coordinates_px == traces
             and edge.measurement_basis in direct_bases and edge.qualified_anchor_roles)
    face = min(faces, key=lambda edge: toward_photo * edge.canonical_position_px, default=None)
    measured = None if face is None else _original_face(face, raw)
    if measured is None:
        return None
    scale = query.boundary_axis_scale_px_per_mm.maximum
    short, wide = SPEC.transition_gap_px(scale), SPEC.broad_material_window_px(scale)
    if high_end:
        past = math.ceil(max(ray.position_px.maximum for ray in measured.rays)) + 1
        core = (past - wide, past)
        prefix = (past, shape[0])
    else:
        first = math.floor(min(ray.position_px.minimum for ray in measured.rays))
        core = (first, first + wide)
        prefix = (0, first)
    near, far = prefix
    if (not 0 <= core[0] < core[1] <= shape[0] or far - near < wide
            or not earlier_aperture_cannot_be_complete(far - near + wide, shape[1], scale, template.frame_width_px)
            or _occupied_cells(occupancy, query, Box(traces[0], near, traces[-1] + 1, far))):
        return None
    plans = _terminal_plans(query, shape[0])
    if not plans:
        return None
    return (measured, OpticalStockCorePlan(shape, core, traces, short, optical_compartment_kernels(query)),
            prefix, plans[0 if high_end else 1])


def _opaque_prefix(source, encoded, box, work):
    sites = box.width * box.height
    retained = 4096 + (sites + 3) // 4
    if not work.reserve(NativeCompartmentStage.STOCK_OPTICAL_COLLAR_READ, 24 * sites,
                        24 * sites + retained, retain=retained):
        return None
    if source is not None:
        mask = np.all(source[box.top:box.bottom, box.left:box.right] <= NATIVE_CODE, axis=2)
        encoded = _pack(mask)
    else:
        mask = _unpack(encoded, (box.height, box.width))
    # An enclosed isolated pixel cannot break the opaque material. Keep
    # every non-opaque region with a neighbor or a route to the boundary.
    if (not (mask[0].all() and mask[-1].all() and mask[:, 0].all() and mask[:, -1].all())
            or np.any(~(mask[1:] | mask[:-1])) or np.any(~(mask[:, 1:] | mask[:, :-1]))
            or np.any(~(mask[1:, 1:] | mask[:-1, :-1])) or np.any(~(mask[1:, :-1] | mask[:-1, 1:]))):
        return None
    return encoded


def _read_opaque_wall(source, replay, plan, work):
    low, high = plan.core_interval
    shape = (high - low, plan.source_shape[1])
    sites = math.prod(shape)
    if not work.reserve(NativeCompartmentStage.STOCK_OPTICAL_COLLAR_READ, 24 * sites,
                        4096 + 32 * sites, retain=12 * sites):
        return None, None
    rgb = source[low:high] if source is not None else _read_rgb(replay.opaque_rail_rgb_hex, shape)
    wall = optical_stock_wall(plan, rgb, np.all(rgb <= NATIVE_CODE, axis=2), work, include_exact_rails=True)
    return wall, _rgb_bytes(rgb) if replay is None else replay.opaque_rail_rgb_hex


def _scanner_front(source_id, source, query, plan, shape, edges, measurements, replay, work):
    if not reserve_guarded_terminal_front(work, plan, shape[1], len(query.trace_positions_px), 0):
        return None, None
    if source is not None:
        captured = capture_source_exterior_rgb(source, plan)
    else:
        front = replay.scanner_front
        low, high = plan.normal_interval
        mask = _unpack(front.exterior_mask_hex, (high - low, shape[1]))
        captured = (front.exterior.rgb_minimum, front.exterior.rgb_maximum, mask)
    front = None if captured is None else _bind_terminal_front(source_id, query, plan, captured, edges, measurements)
    if not isinstance(front, GuardedRasterTerminalFront):
        return None, None
    coordinates = source_exterior_front_coordinates(captured[2], plan)
    # Include everything up to the nearest fully clear original raster row.
    limit = int(coordinates.max() if plan.increasing_side else coordinates.min() + 1)
    return front, limit


def _scanner_stock_reference(source, shape, query, all_edges, raw, bands, front, template, replay, work):
    low, high = front.plan.normal_interval
    last_contact = (min if front.plan.increasing_side else max)(position for _, position in front.contacts)
    maximum_gap = template.gap_prior_px.maximum
    eligible = []
    for band in guarded_stock_donors(bands):
        if (band.material_polarity != SeparatorMaterialPolarity.DARK or band.evidence_state != BoundaryEvidenceState.SUPPORT
                or not 0 < band.gap_interval_px.minimum <= band.gap_interval_px.maximum <= maximum_gap):
            continue
        planned = stock_reference_sampling(shape, band, all_edges, raw, query.trace_positions_px, 0)
        if planned is None:
            continue
        windows = planned[0]
        if (all(low <= first < past <= high for _, _, _, first, past in windows)
                and all(0 < (last_contact - first if front.plan.increasing_side else past - last_contact)
                        <= maximum_gap for _, _, _, first, past in windows)
                and all(past <= last_contact if front.plan.increasing_side else first > last_contact
                        for _, _, _, first, past in windows)):
            eligible.append((band.observation_id, planned))
    if len(eligible) != 1:
        return None, None
    band_id, (windows, visits, temporary, retained) = eligible[0]
    if not work.reserve(NativeCompartmentStage.BARRIER_REFERENCE, visits, temporary, retain=retained):
        return None, None
    if replay is None:
        cores = _sample_interior_windows(source, windows, 0)
    else:
        cores = replay.stock.cores
        if tuple((core.left_id, core.right_id, core.trace, *core.coordinate_range) for core in cores) != windows:
            return None, None
        if any(len(core.transverse_median_rgb) != core.coordinate_range[1] - core.coordinate_range[0]
               or any(len(color) != 3 or any(not 0 <= code <= 65535 for code in color)
                      for color in core.transverse_median_rgb) for core in cores):
            return None, None
    planes = paired_stock_color_planes(np.asarray([color for core in cores for color in core.transverse_median_rgb], float))
    return (band_id, NativeFilmMaterialReference(0, cores, planes)) if planes else (None, None)


def _bounded_partition(partition, limits):
    outer = FiniteInterval(limits[0] - .5, limits[1] - .5)

    def intersect(interval):
        return FiniteInterval(max(interval.minimum, outer.minimum), min(interval.maximum, outer.maximum))

    if any(part.source_normal_extent_px.minimum >= outer.maximum or part.source_normal_extent_px.maximum <= outer.minimum
           or any(interval.minimum >= outer.maximum or interval.maximum <= outer.minimum
                  for _, interval in part.original_trace_bounds) for part in partition.compartments):
        return None
    return replace(partition, compartments=tuple(replace(part,
        source_normal_extent_px=intersect(part.source_normal_extent_px),
        original_trace_bounds=tuple((trace, intersect(interval)) for trace, interval in part.original_trace_bounds))
        for part in partition.compartments))


def _optical_scanner_limit(source, plan, rails, front, replay, work):
    first_rail, last_rail = rails
    length, stride = plan.source_trace_length, plan.cell_stride
    increasing = front.plan.increasing_side
    first, past = ((last_rail + 1) * stride, length) if increasing else (0, first_rail * stride)
    count = past - first
    retained = 4096 + 24 * count
    if (not 0 < count <= plan.maximum_terminal_columns
            or not work.reserve(NativeCompartmentStage.STOCK_OPTICAL_TERMINALS,
                                count * plan.terminal_value_visit_rate, retained + 64 * count, retain=retained)):
        return None, None
    if replay is None:
        rgb = source[first:past]
        extrema = np.stack((rgb.min(axis=1), rgb.max(axis=1)), axis=1).astype("<u2")
        terminal_rgb = extrema.tobytes().hex()
    else:
        terminal_rgb = replay.scanner_terminal_rgb_hex
        extrema = _read_rgb(terminal_rgb, (count, 2))
    if np.any(extrema[:, 0] > extrema[:, 1]):
        return None, None
    minimum = tuple(min(pair) for pair in zip(*(rail.outward_rgb_minimum for rail in plan.rails), strict=True))
    clear = np.all((extrema[:, 0] >= minimum) & (extrema[:, 1] <= plan.exterior_rgb_maximum), axis=1)
    ordered = clear[::-1] if increasing else clear
    run = count if ordered.all() else int(ordered.argmin())
    limit = past - run if increasing else first + run
    if (run < plan.kernels[0] or count - run >= stride
            or any(not (limit - stride <= position <= limit if increasing else limit - 1 <= position < limit + stride)
                   for _, position in front.contacts)):
        return None, None
    return limit, terminal_rgb


def _attached_scenes(source, shape, query, occupancy, wall, classified, planes, cells, part, replay, work):
    short, wide, gap = optical_compartment_kernels(query)
    # The first registered optical material wall is already paid for. Find
    # the original bodies separated by that same stock in a local read.
    low, high = wall.first, wall.first + len(wall.material)
    depth = high - low
    traces = query.trace_positions_px
    box = Box(traces[0] // short * short, low - depth, (traces[-1] // short + 1) * short, high + depth)
    if not 0 <= box.top < box.bottom <= shape[0] or box.right > shape[1]:
        return (), None
    witnesses = _occupied_cells(occupancy, query, Box(traces[0], box.top, traces[-1] + 1, box.bottom))
    plan = NativeContactSeparatorPlan(work.source_id, query.lane_id, query.query_id,
        ObservationId("optical-divider-scene"), shape, query.boundary_axis,
        PhotoSpanFace(ObservationId("optical-divider-scene"), -1, ()), (), (), traces,
        (low, high), box, short, gap, wide, (short, wide, gap), witnesses)
    sites = box.width * box.height
    if not work.reserve(NativeCompartmentStage.STOCK_OPTICAL_COLLAR_READ, 12 * sites,
                        24 * sites, retain=12 * sites):
        return (), None
    if not spectral_contact_local_preflight(plan, planes, work):
        return (), None
    held = reserve_spectral_contact_local(plan, work)
    original = (source[box.top:box.bottom, box.left:box.right] if replay is None
                else _read_rgb(replay.scene_attachment_rgb_hex, (box.height, box.width)))
    material, _ = _observe_spectral_color(plan, original, planes, classified, work, held)
    bodies = None if material is None else source_contact_scenes(plan, material)
    if bodies is None or _same_stock_full_core(plan, bodies[0], classified) is None:
        return (), None
    _, labels, roots, _ = bodies
    earlier = part.source_normal_extent_px.maximum < high - .5
    groups = ([], [], [])
    for index in part.witness_indices:
        cell, region, parent = cells[index]
        if (box.left <= cell.left < cell.right <= box.right and box.top <= cell.top < cell.bottom <= box.bottom
                and (cell.bottom <= low if earlier else cell.top >= high)):
            patch = labels[cell.top - box.top:cell.bottom - box.top, cell.left - box.left:cell.right - box.left]
            if (patch == roots[0 if earlier else 1]).all():
                groups[region].append((cell, parent))
    if not all(groups):
        return (), None
    attachments = tuple((part.ordinal, *min(group, key=lambda pair: -pair[0].bottom if earlier else pair[0].top))
                        for group in groups)
    return attachments, _rgb_bytes(original) if replay is None else replay.scene_attachment_rgb_hex


def measure_clipped_optical_compartments(source, source_end_rgb, plan, shape, query, occupancy, edges, all_edges,
                                        raw, bands, measurements, template, work, *, replay=None,
                                        replay_scene_colors=None, original_scene_colors=()):
    face, opaque_plan, prefix, terminal_plan = plan
    traces = query.trace_positions_px
    opaque, opaque_rgb = _read_opaque_wall(source, replay, opaque_plan, work)
    if opaque is None:
        return None
    opaque_mask = _opaque_prefix(source, None if replay is None else replay.opaque_prefix_mask_hex,
                                 Box(traces[0], prefix[0], traces[-1] + 1, prefix[1]), work)
    if opaque_mask is None:
        return None
    front, scanner_limit = _scanner_front(work.source_id, source, query, terminal_plan, shape, edges, measurements,
                                         replay, work)
    if front is None:
        return None
    band_id, stock = _scanner_stock_reference(source, shape, query, all_edges, raw, bands, front, template, replay, work)
    if stock is None:
        return None
    short = opaque_plan.short_kernel
    if replay is None:
        seed = _stock_interval_registration(source, query, stock, work, minimum_length=2 * short)
        if seed is None:
            return None
        runs, stripe_medians = seed
    else:
        stripe_medians = replay.stripe_medians_hex
        if not reserve_stock_interval_registration(shape, query, stock, work):
            return None
        runs = stock_candidate_runs(query, shape, stock, stripe_medians, minimum_length=2 * short)
    low_end = terminal_plan.increasing_side
    opaque_limit = round((opaque.support.minimum if low_end else opaque.support.maximum) + .5)
    limits = (opaque_limit, scanner_limit) if low_end else (scanner_limit, opaque_limit)
    width = template.frame_width_px.minimum
    intervals = tuple((low + short, high - short) for low, high in runs
                      if limits[0] - .5 + width <= low < high <= limits[1] - width and high - low > 2 * short)
    if (len(intervals) != template.count - 1 or replay is not None and len(replay.divider_rgb_hex) != len(intervals)):
        return None
    planes = np.asarray(stock.planes)
    divider_rgbs, walls = [], []
    near_index = 0 if low_end else len(intervals) - 1
    attached_core = None
    for index, interval in enumerate(intervals):
        low, high = interval
        core = replace(opaque_plan, core_interval=interval)
        if not spectral_contact_core_preflight(core, planes, work):
            return None
        held = reserve_spectral_contact_core(core, work)
        rgb = source[low:high] if replay is None else _read_rgb(replay.divider_rgb_hex[index], (high - low, shape[1]))
        classified, _ = _observe_stock_color(rgb, planes, work, held)
        wall = None if classified is None else optical_stock_wall(core, rgb, classified, work,
            include_exact_rails=True, retain_connected_contacts=True)
        if wall is None:
            return None
        if index == near_index:
            attached_core = _complete_stock_core(core, classified)
            if attached_core is None:
                return None
        walls.append(wall)
        divider_rgbs.append(_rgb_bytes(rgb) if replay is None else replay.divider_rgb_hex[index])
    rail_plan = optical_compartment_rail_plan(shape, query.boundary_axis, work.source_id, query.lane_id,
                                             band_id, walls, opaque_plan.exterior_kernels)
    if not reserve_optical_compartment_rails(rail_plan, work):
        return None
    if replay is None:
        pixels = source.transpose(1, 0, 2)
        medians = ([], [])
        masks = tuple(_signed_cuts(side, rail_plan, rows, observed_medians=record)
                      for side, rows, record in zip((pixels, pixels[::-1]), rail_plan.row_counts, medians, strict=True))
    else:
        medians = replay.optical_median_blocks
        masks = tuple(replay_optical_signed_cuts(record, rail_plan, rows)
                      for rows, record in zip(rail_plan.row_counts, medians, strict=True))
    anchors = tuple((wall.support, wall.sides) for wall in (*walls[1:], opaque))
    attached = connected_rail_ranges(rail_plan, masks, additional_anchors=anchors)
    if attached is None:
        return None
    (first_rail, last_rail), cuts = attached
    if (low_end and first_rail != 0 or not low_end and last_rail != rail_plan.cell_count - 1):
        return None
    scanner_limit, terminal_rgb = _optical_scanner_limit(source, rail_plan, (first_rail, last_rail), front, replay, work)
    if scanner_limit is None:
        return None
    limits = (opaque_limit, scanner_limit) if low_end else (scanner_limit, opaque_limit)
    if any(not (limits[0] + width <= low - short < high + short <= limits[1] - width) for low, high in intervals):
        return None
    colors = []
    if replay is None:
        cells = _scene_cells(source, occupancy, (), query, planes, work_budget=work, source_limits=limits,
                             record_colors=colors)
    else:
        reserve_scene_inventory(work, occupancy.occupied_cell_count)
        inventory = _scene_candidate_cells(occupancy, (), query, source_limits=limits)
        reserve_scene_color_reads(work, inventory, len(planes), record_colors=True)
        cells = replay_scene_colors(inventory, original_scene_colors, query, planes)
        colors = original_scene_colors
    witnesses = tuple((box, region) for box, region, _ in cells)
    partition = observe_material_partition(shape, tuple((wall.first, wall.material) for wall in walls), traces,
        witnesses, trace_guard_px=1, expected_photo_count=template.count, work_budget=work)
    if partition is None or partition.unassigned:
        return None
    partition = _bounded_partition(partition, limits)
    if partition is None:
        return None
    terminal_part = partition.compartments[0 if low_end else -1]
    scenes, scene_rgb = _attached_scenes(source, shape, query, occupancy, walls[near_index], attached_core,
                                         planes, cells, terminal_part, replay, work)
    if not scenes:
        return None
    rail_plan, spans = optical_compartment_intervals(rail_plan, partition, limits)
    if not reserve_optical_compartment_prefixes(rail_plan, work):
        return None
    if replay is None:
        prefix_masks = ([], [])
        prefixes = tuple(_original_prefix_lengths(pixels, side, rail_plan.exterior_rgb_maximum,
                          rail_plan.protected_trace_windows, reverse, observed_masks=record)
                         for reverse, side, record in zip((False, True), rail_plan.rails, prefix_masks, strict=True))
    else:
        prefix_masks = replay.exterior_prefix_masks
        prefixes = tuple(replay_optical_prefix_lengths(record, side, rail_plan)
                         for side, record in zip(rail_plan.rails, prefix_masks, strict=True))
    exterior = OpticalExteriorObservation(rail_plan, tuple(_pack(mask) for mask in masks),
        tuple(cut.tobytes().hex() for cut in cuts), tuple(prefix.tobytes().hex() for prefix in prefixes),
        ((front.exterior.rgb_minimum, front.exterior.rgb_maximum),))
    photo_intervals = measured_compartment_normal_intervals(exterior, spans)
    positions = guarded_direct_positions(edges, measurements)
    if photo_intervals is None or not reserve_guarded_ordinal_membership(work, cells, positions):
        return None
    roles = NativeOrdinalRoleEvidence(template.direction, partition.compartments, witnesses,
        tuple(parent for _, _, parent in cells), positions, allow_scene_role_refutation=False,
        verified_terminal_scenes=scenes, complete_optical_compartments=True)
    edge_extents = _registered_edge_extents(edges, roles, work)
    if not edge_extents:
        return None
    return (ClippedOpticalCompartmentRead(_rgb_bytes(source_end_rgb), face.observation_id, opaque_rgb, opaque_mask,
                front, band_id, stock, stripe_medians, tuple(divider_rgbs), scene_rgb, tuple(map(tuple, medians)), terminal_rgb,
                exterior, tuple(map(tuple, prefix_masks)), photo_intervals, edge_extents), tuple(colors), partition, roles)
