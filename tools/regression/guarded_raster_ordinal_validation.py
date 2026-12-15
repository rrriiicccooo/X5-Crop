"""Replay recorded source ordinal evidence without inferred photo boundaries."""

from dataclasses import replace
from itertools import groupby
from types import SimpleNamespace

import numpy as np
from scipy.ndimage import label

from x5crop.detection.evidence.content_occupancy_model import ContentOccupancyObservationSet
from x5crop.detection.photo_geometry.model import BoundaryAxis, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC, spatial_support_region_index
from x5crop.detection.photo_geometry.native_aperture_raster import (
    _material_bands, _read_stock, _scene_candidate_cells, reserve_scene_color_reads, reserve_scene_inventory,
)
from x5crop.detection.photo_geometry.native_compartment_work import NativeCompartmentStage
from x5crop.detection.photo_geometry.native_connected_stock_face import connected_stock_face
from x5crop.detection.photo_geometry.native_curved_aperture import observe_curved_aperture, validate_curved_aperture_attempt
from x5crop.detection.photo_geometry.native_exterior_cross_support import NATIVE_CODE
from x5crop.detection.photo_geometry.native_guarded_exterior import (
    GuardedMeasuredTerminalFront, guarded_exterior_edge_plans, guarded_exterior_read, reserve_guarded_exterior_read,
)
from x5crop.detection.photo_geometry.native_guarded_material_faces import (
    guarded_face_core_inputs, guarded_face_identity, guarded_material_face_plans, measure_guarded_raster_width,
    observe_guarded_material_faces,
)
from x5crop.detection.photo_geometry.native_guarded_raster_height import measure_guarded_raster_height
from x5crop.detection.photo_geometry.native_guarded_terminal_height import measure_guarded_terminal_height
from x5crop.detection.photo_geometry.native_guarded_terminal_exterior import measure_terminal_exterior
from x5crop.detection.photo_geometry.native_guarded_scene_rays import measure_guarded_scene_rays
from x5crop.detection.photo_geometry.native_guarded_source_protection import measure_guarded_source_protection
from x5crop.detection.photo_geometry.native_guarded_leader import measure_guarded_leader
from x5crop.detection.photo_geometry.native_guarded_terminal_width import measure_guarded_terminal_width
from x5crop.detection.photo_geometry.native_material_compartments import observe_material_partition
from x5crop.detection.photo_geometry.native_material_direct_rails import (
    extend_measured_material_at_traces,
    guarded_color_filter_facets, guarded_color_stripes, reserve_guarded_color_boundary,
    reserve_guarded_color_filter, reserve_guarded_color_raster,
)
from x5crop.detection.photo_geometry.native_material_face_connection import (
    observe_native_material_face_connection, verify_guarded_optical_face,
)
from x5crop.detection.photo_geometry.native_photo_material_membership import _unpack
from x5crop.detection.photo_geometry.native_stock_color_index import (
    reserve_stock_index, reserve_stock_interior, stock_blue_limits, stock_index_box, stock_interior,
)
from x5crop.detection.photo_geometry.native_raster_guarded_partition import (
    GuardedRasterOrdinalEvidence, _bind_terminal_front, _original_pairs, _raw_aliases,
    _terminal_content_interval, _terminal_plans, _terminal_scene,
    guarded_direct_positions, guarded_dividers_between_fronts, guarded_exterior_reconciliation_needed,
    guarded_interior_donors, guarded_planning_bounds, guarded_roster_admitted, guarded_scene_limits, guarded_stock_donors,
    reconcile_guarded_dividers,
    reserve_guarded_ordinal_membership, reserve_guarded_palettes, reserve_guarded_terminal_front, reserve_guarded_terminal_scene,
)
from x5crop.detection.photo_geometry.native_raster_raw_guards import (
    guarded_divider_hits_original_intervals, plan_raw_divider_guards, attach_registered_face_peers,
)
from x5crop.run_local_identity import source_identity_scope

from .native_compartment_validation import (
    _RasterWorkReplay, _face_region, _planned_stage, _registered_raster_inputs, _replay_prior_exterior_work,
    _replay_stock_work, _validate_raster_join,
)


def _replay_guard_divider(saved, front, traces, width, short_kernel, long_kernel, planes, work, *, indexed=False):
    first, past = saved.plan.read_interval
    shape = (past-first, width)
    possible = _unpack(saved.color_read.possible_mask_hex, shape)
    length = past-first
    reserve_guarded_color_filter(work, length, width, len(planes), len(guarded_color_filter_facets(planes)))
    interior = None
    saved_interior = getattr(saved, "certified_interior_hex", None)
    if indexed != (saved_interior is not None):
        raise ValueError("guarded material lost its paid original interior mask")
    if indexed:
        reserve_stock_interior(work, length * width)
        interior = _unpack(saved_interior, shape)
    stripes = guarded_color_stripes(possible, interior=interior)
    temporary = reserve_guarded_color_raster(work, length, width, len(planes), long_kernel, stripes)
    by_start = {low: (high, active) for low, high, active in stripes}
    columns = saved.color_read.numerical_boundary_columns
    if tuple(sorted(set(columns))) != columns or any(
            low not in by_start or not by_start[low][1].any() for low in columns):
        raise ValueError('guarded material changed its original color classification blocks')
    for low in columns:
        reserve_guarded_color_boundary(work, length, by_start[low][0]-low, len(planes), temporary)
    measured = _unpack(saved.color_read.classified_mask_hex, shape)
    material = _unpack(saved.material_mask_hex, shape)
    if np.any(measured & ~possible) or interior is not None and np.any(interior & ~measured):
        raise ValueError('guarded material left its necessary original color region')
    components, _ = label(measured)
    choices = set.intersection(*(set(map(int, components[:, trace])) for trace in traces)) - {0}
    if (len(choices) != 1 or not np.array_equal(material, components == next(iter(choices)))
            or any(not material[low-first:high-first, trace].any() for trace, low, high in saved.plan.trace_guards)
            or not guarded_divider_hits_original_intervals(material, saved.plan)):
        raise ValueError('guarded material lost a unique complete registered stock component')
    for join, terminal in zip(saved.joins, front, strict=True):
        _validate_raster_join(join, material, first, terminal, short_kernel=short_kernel, long_kernel=long_kernel)
    barrier = material.copy()
    left, right = saved.joins
    barrier[left.original_coordinate-first, :int(left.transverse_bridge_px.maximum)+1] = True
    barrier[right.original_coordinate-first, int(right.transverse_bridge_px.minimum+.5):] = True
    return first, barrier


def _replay_guarded_terminal_scene(terminal, divider, query, content, source_shape, work):
    normal, transverse = source_shape
    front = terminal.front
    interval = _terminal_content_interval(front, divider, query, content, normal)
    if interval is None or interval != terminal.read_interval:
        raise ValueError('guarded terminal changed its original scene window')
    first, past = interval
    reserve_guarded_terminal_scene(work, interval, transverse, content.occupied_cell_count)
    body = _unpack(terminal.inward_read, (past - first, transverse))
    if _terminal_scene(body, front, interval, query, content) != terminal.scene_witnesses:
        raise ValueError('guarded terminal changed its connected original scene')


def _replay_guarded_scene_cells(colors, content, terminals, query, planes, work):
    reserve_scene_inventory(work, content.occupied_cell_count)
    cells = _scene_candidate_cells(content, terminals, query, source_limits=guarded_scene_limits(terminals))
    if tuple((parent, box) for box, parent, _ in colors) != cells:
        raise ValueError('guarded ordinals changed the original content cell inventory')
    reserve_scene_color_reads(work, cells, len(planes), record_colors=True)
    traces = query.trace_positions_px
    normals = planes[:, :3]
    offsets = planes[:, 3] - NATIVE_CODE * np.abs(normals).sum(axis=1)
    expected_cells = []
    for box, parent, rgb in colors:
        if not all(0 <= code <= 65535 and 2 * code == int(2 * code) for code in rgb):
            raise ValueError('guarded cell color is outside native sample precision')
        if np.max(np.asarray(rgb) @ normals.T + offsets) > 0:
            region = spatial_support_region_index(traces, (box.left + box.right - 1) / 2)
            expected_cells.append((box, region, parent))
    return tuple(expected_cells)


class _GuardedReadReplay:
    def __init__(self, work):
        self.work = work

    @property
    def source_id(self):
        return self.work.budget.source_id

    @property
    def lane_id(self):
        return self.work.budget.lane_id

    @property
    def exhausted(self):
        return self.work.budget.exhausted

    @property
    def remaining_visits(self):
        return self.work.budget.remaining_visits

    @property
    def remaining_bytes(self):
        return self.work.budget.remaining_bytes

    def reserve(self, stage, visits, temporary, *, retain=0):
        budget = self.work.budget
        if visits > budget.remaining_visits or temporary > budget.remaining_bytes:
            return budget.reserve(stage, visits, temporary, retain=retain)
        return self.work.reserve(stage, visits, temporary, retain=retain)

    def planned(self, planned):
        if planned is None:
            return False
        stage, visits, temporary, retained = planned
        return self.reserve(stage, visits, temporary, retain=retained)


def _validate_guarded_faces(evidence, inputs, donor, resolutions, work, source_pixels):
    replay = _GuardedReadReplay(work)
    edges, raw, query = inputs.source_edges, inputs.points, inputs.query
    measured = any(isinstance(terminal.front, GuardedMeasuredTerminalFront) for terminal in evidence.terminal_reads)
    if source_pixels is not None:
        # Recreate all attempts, including failed cores, against the actual
        # TIFF. A legal line region does not verify a recorded RGB contrast.
        with source_identity_scope():
            actual = observe_guarded_material_faces(source_pixels, query, evidence.divider_reads, donor,
                evidence.stock_reference, edges, raw, resolutions, direction=evidence.direction, budget=replay,
                allow_cross_material=measured)
        if actual != evidence.face_read:
            raise ValueError('guarded material faces changed the original TIFF connections or contrast')
        return
    plans = guarded_material_face_plans(evidence.divider_reads, edges, resolutions, evidence.direction, budget=replay,
        allow_cross_material=measured, traces=query.trace_positions_px)
    read = evidence.face_read
    if not plans:
        if read is not None:
            raise ValueError("guarded material faces have no registered original aliases")
        return
    if read is None or read.plans != plans:
        raise ValueError("guarded material faces changed the complete original alias plan")
    scale = query.trace_axis_scale_px_per_mm.maximum
    radii = (SPEC.local_window_px(scale) - 1) // 2, (SPEC.broad_material_window_px(scale) - 1) // 2
    for reference, radius in zip(read.references, radii, strict=True):
        before = work.index
        _replay_stock_work(donor, reference, radius, evidence, inputs, replay, NativeCompartmentStage.FILM_REFERENCE)
        if reference is not None and before == work.index:
            raise ValueError("guarded material faces acquired an unpaid stock reference")

    observed = iter(read.divider_attempts)
    if all(reference is not None for reference in read.references) and radii[0] < radii[1]:
        pixels = SimpleNamespace(shape=evidence.source_shape)
        traces = query.trace_positions_px
        positions = {identity: (point.trace_coordinate_px, point.physical_position_interval_px)
                     for identity, point in raw.items()}
        with source_identity_scope():
            for ordinal, grouped in groupby(plans, key=lambda plan: plan.divider_ordinal):
                if replay.exhausted:
                    break
                grouped = tuple(grouped)
                divider = evidence.divider_reads[ordinal - 1]
                core_inputs = guarded_face_core_inputs(divider, grouped, edges, pixels.shape[1], budget=replay)
                if core_inputs is None:
                    break
                parent, families = core_inputs
                paid = replay.planned(_planned_stage(extend_measured_material_at_traces, pixels, parent,
                    families, evidence.stock_reference.planes, traces, radius=radii[0]))
                attempt = next(observed, None)
                if (attempt is None or attempt.divider_ordinal != ordinal
                        or attempt.core_connected and not paid):
                    raise ValueError("guarded material face changed or omitted its original connected-component read")
                links = iter(attempt.observations)
                strips = iter(attempt.connected_rgb_hex)
                missing = object()
                if attempt.core_connected:
                    identity = guarded_face_identity(query, divider)
                    for plan in grouped:
                        if replay.exhausted:
                            break
                        original, broad = edges[plan.original_edge_id], edges[plan.broad_edge_id]
                        if bool(divider.plan.left_ids) != bool(divider.plan.right_ids):
                            stored = next(strips, missing)
                            link = next(links, missing)
                            if stored is missing or link is missing:
                                raise ValueError("guarded divider omitted an original connected face strip")
                            expected = connected_stock_face(None, parent, identity, original, broad, raw,
                                read.references, query, plan.increasing_side_dark, replay, stored=stored)
                            if (expected != (link, stored) or link is not None
                                    and _face_region(link, edges, positions, traces) != link.shared_native_region):
                                raise ValueError("guarded divider changed its connected stock face or signed RGB")
                            continue
                        paid = replay.planned(_planned_stage(observe_native_material_face_connection,
                            pixels, None, identity, original, broad, raw, read.references, query,
                            increasing_side_dark=plan.increasing_side_dark, guarded_divider=parent))
                        link = next(links, missing)
                        if link is missing:
                            raise ValueError("guarded material face omitted an attempted raw read")
                        if link is None:
                            continue
                        optical_reads = sum(item.optical_read is not None for item in link.samples)
                        if optical_reads and (optical_reads > SPEC.maximum_missing_lattice_steps
                                or tuple(item.trace for item in link.samples) != traces):
                            raise ValueError("guarded optical samples require the complete original rays")

                        def verify_optical(sample, position, region):
                            return verify_guarded_optical_face(sample, parent, position, region,
                                read.references, query, increasing_side_dark=plan.increasing_side_dark)

                        if (not paid or (link.original_edge_id, link.material_edge_id,
                                link.increasing_side_dark, link.material_group_id) !=
                                (plan.original_edge_id, plan.broad_edge_id, plan.increasing_side_dark, identity)
                                or _face_region(link, edges, positions, traces,
                                                verify_optical=verify_optical) != link.shared_native_region):
                            raise ValueError("guarded material face changed its paid original signed RGB association")
                if next(links, missing) is not missing or next(strips, missing) is not missing:
                    raise ValueError("guarded material face added an observation outside its attempted plan")
    if next(observed, None) is not None:
        raise ValueError("guarded material faces added an unmeasured divider")


def validate_guarded_raster_ordinal(evidence, inputs, content, actual_work, *, source_id, ordered_shape, compiled,
                                   direction, count, rim_source=None):
    query, measurements = inputs.query, inputs.measurements
    edges, raw = tuple(inputs.source_edges.values()), inputs.points
    resolutions = (*inputs.cross_resolutions, *inputs.broad_resolutions)
    if ((evidence.source_id, evidence.lane_id, evidence.width_axis, evidence.source_shape, evidence.direction)
            != (source_id, query.lane_id, query.boundary_axis, ordered_shape, direction)
            or actual_work is None or actual_work.retained_bytes == 0):
        raise ValueError('guarded ordinals borrowed another TIFF or original scope')
    work = _RasterWorkReplay(actual_work)
    _replay_prior_exterior_work(evidence, inputs, work)
    normal, transverse = ordered_shape
    traces = query.trace_positions_px
    plans = _terminal_plans(query, normal)
    reserve_guarded_palettes(work, plans, transverse)
    registered = _material_bands(inputs.raw_bands)
    original_bands = registered
    metadata, map_bytes = guarded_planning_bounds(inputs.sequence_edges, inputs.cross_edges, inputs.broad_edges,
                                                  registered, resolutions, measurements, len(traces))
    work.reserve(NativeCompartmentStage.GUARDED_PARTITION_PLAN, metadata, map_bytes, retain=map_bytes)
    full, local = _original_pairs(registered)
    guards = plan_raw_divider_guards(edges, full, raw, traces, source_limits=(-.5, normal-.5),
        direction=direction, maximum_gap=inputs.maximum_gap, local_pairs=local, aliases=_raw_aliases(resolutions),
        alternative_budget=_GuardedReadReplay(work))
    if (not guarded_roster_admitted(guards, plans, count)
            or tuple(read.front.plan for read in evidence.terminal_reads) != plans):
        raise ValueError('guarded ordinals lost their complete registered raw windows')
    may_reconcile = guarded_exterior_reconciliation_needed(guards, plans)
    fronts = tuple(terminal.front for terminal in evidence.terminal_reads)
    for terminal in evidence.terminal_reads:
        front = terminal.front
        reserve_guarded_terminal_front(work, front.plan, transverse, len(traces), metadata, palette_prepaid=True)
        a,b = front.plan.normal_interval
        mask = _unpack(front.exterior_mask_hex, (b-a,transverse))
        expected = _bind_terminal_front(source_id,query,front.plan,
            (front.exterior.rgb_minimum,front.exterior.rgb_maximum,mask),edges,measurements,
            allow_measured_contact=may_reconcile)
        if isinstance(expected, GuardedMeasuredTerminalFront) and isinstance(front, GuardedMeasuredTerminalFront):
            if expected != replace(front, relative_read=None):
                raise ValueError('guarded front lost its measured source contacts')
            relative_plans = guarded_exterior_edge_plans(expected, query, inputs.sequence_edges, raw)
            read = front.relative_read
            if (read is not None) != bool(relative_plans):
                raise ValueError('guarded front changed its required original RGB read')
            if read is not None:
                reserve_guarded_exterior_read(work, expected, relative_plans, transverse)
                if guarded_exterior_read(expected, query, relative_plans, read.rgb_hex, mask) != read:
                    raise ValueError('guarded front changed the original exterior association')
        elif expected != front:
            raise ValueError('guarded front lost its complete source component or original signed peaks')
    if len(guards) != count-1 or any(isinstance(front, GuardedMeasuredTerminalFront) for front in fronts):
        guards = reconcile_guarded_dividers(guards, fronts, query, inputs.sequence_edges, raw, ordered_shape,
                                           count=count, maximum_gap=inputs.maximum_gap)
        registered = guarded_interior_donors(registered, guards)
        guards = attach_registered_face_peers(guards, inputs.source_edges, resolutions, raw, traces, _GuardedReadReplay(work))
    if (len(guards) != count-1 or tuple(read.plan for read in evidence.divider_reads) != guards
            or not guarded_dividers_between_fronts(guards, fronts)):
        raise ValueError('guarded divider left its measured source exteriors')
    attempts = evidence.stock_band_attempts
    donors = guarded_stock_donors(registered)[:len(attempts)]
    if tuple(band.observation_id for band in donors) != attempts:
        raise ValueError('guarded ordinal lost the complete original ordered stock donors')
    source_pixels = None if rim_source is None else rim_source.transpose(1, 0, 2)
    for band in donors:
        reference = evidence.stock_reference if band.observation_id == evidence.stock_band_id else None
        if source_pixels is None:
            _replay_stock_work(band, reference, 0, evidence, inputs, work, NativeCompartmentStage.BARRIER_REFERENCE)
        elif _read_stock(source_pixels, band, inputs.source_edges, raw, traces, 0,
                         NativeCompartmentStage.BARRIER_REFERENCE, _GuardedReadReplay(work)) != reference:
            raise ValueError('guarded divider stock reference changed its original TIFF pixels')
    scale = query.trace_axis_scale_px_per_mm.maximum
    short_kernel,long_kernel = SPEC.transition_gap_px(scale),SPEC.local_window_px(scale)//2
    planes = np.asarray(evidence.stock_reference.planes)
    box = reserve_stock_index(work, guards, transverse, evidence.stock_reference)
    barriers = tuple(_replay_guard_divider(divider,evidence.terminal_reads,traces,transverse,
        short_kernel,long_kernel,planes,work,indexed=box is not None) for divider in evidence.divider_reads)
    for terminal, divider in zip(evidence.terminal_reads,(evidence.divider_reads[0],evidence.divider_reads[-1]),strict=True):
        _replay_guarded_terminal_scene(terminal, divider, query, content, ordered_shape, work)
    expected_cells = _replay_guarded_scene_cells(
        evidence.original_cell_colors, content, evidence.terminal_reads, query, planes, work)
    if expected_cells != evidence.original_content_cells:
        raise ValueError('guarded ordinals changed the original non-stock scene cells')
    partition = observe_material_partition(ordered_shape,barriers,traces,
        tuple((box,region) for box,region,_ in expected_cells),trace_guard_px=1,expected_photo_count=count,work_budget=work)
    if partition != evidence.partition:
        raise ValueError('guarded source ordinals changed compartment membership or unassigned cells')
    positions = guarded_direct_positions(inputs.sequence_edges, measurements)
    if positions != evidence.original_direct_positions:
        raise ValueError('guarded source ordinals changed the complete original role peak coordinates')
    reserve_guarded_ordinal_membership(work, expected_cells, positions)
    _validate_guarded_faces(evidence, inputs, donors[-1], resolutions, work, source_pixels)
    width = measure_guarded_raster_width(source_id, query, evidence.divider_reads, evidence.face_read,
        inputs.source_edges, direction, inputs.physical_width, _GuardedReadReplay(work))
    if evidence.width_evidence != width:
        raise ValueError('guarded source widths changed their complete original faces and material groups')
    if isinstance(fronts[0], GuardedMeasuredTerminalFront):
        if source_pixels is None:
            validate_curved_aperture_attempt(evidence.leading_aperture, query, evidence.terminal_reads[0],
                evidence.divider_reads[0], content, transverse, work=_GuardedReadReplay(work))
        elif observe_curved_aperture(source_pixels, query, evidence.terminal_reads[0], evidence.divider_reads[0],
                                     content, work=_GuardedReadReplay(work)) != evidence.leading_aperture:
            raise ValueError('curved aperture changed the original TIFF contact or opaque lead')
    scene_rays = measure_guarded_scene_rays(None, query, evidence.partition, expected_cells,
        evidence.stock_reference, evidence.face_read, evidence.terminal_reads, evidence.divider_reads,
        _GuardedReadReplay(work), replay=evidence.original_scene_rays)
    if scene_rays != evidence.original_scene_rays:
        raise ValueError('guarded source ordinals changed their original scene rays')
    height = measure_guarded_raster_height(rim_source, evidence, query,
        compiled.projected_queries.cross_trace_positions_px, compiled.template_spec, _GuardedReadReplay(work),
        replay=None if rim_source is not None else evidence.aperture_rim_height)
    if height != evidence.aperture_rim_height:
        raise ValueError('guarded source ordinals changed their independent height')
    if height is not None and height.measured_height_px is not None:
        protection = measure_guarded_source_protection(source_pixels, evidence, query, inputs.source_edges,
            inputs.points, _GuardedReadReplay(work), replay=evidence.source_protection if source_pixels is None else None)
        if protection != evidence.source_protection:
            raise ValueError('guarded source ordinals changed the exact source exterior or protected photo interval')
    else:
        leader = measure_guarded_leader(evidence, query, inputs.source_edges, inputs.points, _GuardedReadReplay(work))
        if leader != evidence.measured_leader:
            raise ValueError('guarded leader changed the original wall, aperture or content bounds')
        terminal = measure_guarded_terminal_width(evidence, query, inputs.source_edges, inputs.points,
            original_bands, inputs.physical_width, _GuardedReadReplay(work))
        if terminal != evidence.terminal_width_evidence:
            raise ValueError('guarded terminal widths changed the original two independent photos')
        last_height = measure_guarded_terminal_height(rim_source, evidence, query, inputs.source_edges,
            compiled.projected_queries.cross_trace_positions_px, compiled.template_spec, _GuardedReadReplay(work),
            replay=evidence.terminal_rim_height if rim_source is None else None)
        if last_height != evidence.terminal_rim_height:
            raise ValueError('guarded terminal height changed the original rails, paired contacts or height')
        coverage = measure_terminal_exterior(rim_source, evidence, query, compiled.template_spec,
            inputs.source_edges, _GuardedReadReplay(work), replay=evidence.terminal_exterior if rim_source is None else None)
        if coverage != evidence.terminal_exterior:
            raise ValueError('guarded terminal exterior changed the original scanner cuts or visible film')
    if work.index != len(work.steps) or work.budget.retained_bytes != actual_work.retained_bytes:
        raise ValueError('guarded source ordinals lost or repeated an original source stage')


def validate_guarded_raster_summary(evidence, work, lane, measurement, extent, compiled, *, read_proof, rim_source=None):
    inputs = _registered_raster_inputs(evidence, lane, read_proof)
    raw_content = lane.get('native_raster_content')
    if not isinstance(raw_content, list) or any(not isinstance(row, dict) for row in raw_content):
        raise ValueError('guarded source ordinals lost the original content ledger')
    matching = [row for row in raw_content if row.get('lane_id') == lane['lane_id']]
    if len(matching) != 1:
        raise ValueError('guarded source ordinals lost their uniquely registered content lane')
    content = read_proof(matching[0], ContentOccupancyObservationSet)
    ordered_shape = ((extent.width, extent.height) if measurement['layout'] == 'horizontal'
                     else (extent.height, extent.width))
    spec = lane['template_spec']
    validate_guarded_raster_ordinal(evidence, inputs, content, work, source_id=measurement['source_id'],
        ordered_shape=ordered_shape, compiled=compiled, direction=spec['direction'], count=spec['count'],
        rim_source=rim_source)


def _validate_indexed_colors(evidence, pixels):
    from x5crop.detection.photo_geometry.native_film_material import _distance
    from x5crop.detection.photo_geometry.native_material_direct_rails import _GUARDED_COLOR_TILE_WIDTH

    indexed = any(d.certified_interior_hex is not None for d in evidence.divider_reads)
    if not indexed and not any(bool(d.plan.left_ids) != bool(d.plan.right_ids) for d in evidence.divider_reads):
        return
    ref = evidence.stock_reference
    planes = np.asarray(ref.planes)
    limits = stock_blue_limits(planes, stock_index_box(ref)) if indexed else None
    indices = guarded_color_filter_facets(planes)
    normals = planes[:, :3]
    bias = planes[:, 3] - NATIVE_CODE * np.abs(normals).sum(axis=1)
    guard = 16 * np.finfo(float).eps * (np.abs(bias) + 65535 * np.abs(normals).sum(axis=1))
    for d in evidence.divider_reads:
        first, past = d.plan.read_interval
        source = pixels[first:past]
        shape = source.shape[:2]
        possible = _unpack(d.color_read.possible_mask_hex, shape)
        measured = _unpack(d.color_read.classified_mask_hex, shape)
        if indexed and not np.array_equal(_unpack(d.certified_interior_hex, shape), stock_interior(source, limits) & possible):
            raise ValueError('guarded interior changed its original donor or pixel keys')
        for start in range(0, shape[1], _GUARDED_COLOR_TILE_WIDTH):
            tile = slice(start, start + _GUARDED_COLOR_TILE_WIDTH)
            rgb = source[:, tile]
            expected = np.all(rgb @ normals[indices].T + bias[indices] <= guard[indices], axis=-1)
            if (not np.array_equal(expected, possible[:, tile])
                    or not np.array_equal(_distance(rgb, planes) == 0, measured[:, tile])):
                raise ValueError('guarded material disagrees with the full original TIFF facet test')


def _verify_exterior_rays(front, pixels):
    if not isinstance(front, GuardedMeasuredTerminalFront) or front.relative_read is None:
        return
    first, past = front.plan.normal_interval
    traces = tuple(trace for trace, _ in front.contacts)
    expected = pixels[first:past, traces].astype('<u2', copy=False).tobytes().hex()
    if front.relative_read.rgb_hex != expected:
        raise ValueError('guarded exterior rays changed their original TIFF pixels')


def validate_guarded_source_pixels(source, lane, measurement, extent, compiled, *, read_proof):
    from x5crop.detection.photo_geometry.native_clipped_optical_ordinals import _rgb_bytes
    from x5crop.detection.photo_geometry.native_compartment_work import NativeCompartmentWork
    from x5crop.io.tiff import read_tiff

    evidence = read_proof(lane["guarded_raster_ordinals"], GuardedRasterOrdinalEvidence)
    pixels, _, _ = read_tiff(source)
    if evidence.width_axis == BoundaryAxis.X:
        pixels = pixels.transpose(1, 0, 2)
    if pixels.shape[:2] != evidence.source_shape:
        raise ValueError("guarded original scene rays left the source extent")
    for terminal in evidence.terminal_reads:
        _verify_exterior_rays(terminal.front, pixels)
    _validate_indexed_colors(evidence, pixels)
    colors = {(box, parent): color for box, parent, color in evidence.original_cell_colors}
    for ray in evidence.original_scene_rays:
        box = ray.cell
        actual = pixels[box.top:box.bottom, box.left:box.right]
        if (_rgb_bytes(pixels[box.top:box.bottom, ray.trace]) != ray.original_rgb_hex
                or colors.get((box, ray.scene_parent_id)) != tuple(np.median(actual.reshape(-1, 3), axis=0))):
            raise ValueError("guarded scene ray did not replay the original TIFF pixels")
    if evidence.aperture_rim_height is not None or evidence.terminal_rim_height is not None or (evidence.face_read is not None
            and any(attempt.connected_rgb_hex for attempt in evidence.face_read.divider_attempts)):
        work = read_proof(lane["native_compartment_work"], NativeCompartmentWork)
        validate_guarded_raster_summary(evidence, work, lane, measurement, extent, compiled,
            read_proof=read_proof, rim_source=pixels.transpose(1, 0, 2))
