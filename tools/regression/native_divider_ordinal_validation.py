"""Replay bounded original divider measurements and their source ordinals."""

from dataclasses import replace
from types import SimpleNamespace
import math

import numpy as np

from x5crop.detection.evidence.content_occupancy_model import ContentOccupancyObservationSet
from x5crop.detection.photo_geometry.aggregate_edge_support import placement_sequence_edges_with_material_support
from x5crop.detection.photo_geometry.model import (
    BoundaryAxis, NATIVE_CODE, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC,
)
from x5crop.detection.photo_geometry.native_aperture_raster import stock_reference_sampling
from x5crop.detection.photo_geometry.native_clipped_optical_ordinals import (
    _read_rgb as read_optical_rgb, clipped_optical_terminal_plan, measure_clipped_optical_compartments,
)
from x5crop.detection.photo_geometry.native_compartment_work import NativeCompartmentBudget, NativeCompartmentStage, NativeCompartmentWork
from x5crop.detection.photo_geometry.native_divider_ordinal import (
    DividerOrdinalMeasurement, divider_stock_limits, divider_stock_trace_intervals, match_divider_stock_runs,
    complete_registered_sequence, divider_reference_bands, measure_divider_barrier, measure_divider_ordinals,
    plan_divider_stock, registered_stock_attached, reserve_divider_ordinal_plan, source_divider_plans,
)
from x5crop.detection.photo_geometry.native_divider_leader import entrance_confirmed, entrance_contact, entrance_plan
from x5crop.detection.photo_geometry.native_divider_terminal_scene import measure_divider_terminal_scenes
from x5crop.detection.photo_geometry.native_divider_stock_face import measure_stock_faces
from x5crop.detection.photo_geometry.native_single_scene import measure_single_scene
from x5crop.detection.photo_geometry.native_film_material import _distance, paired_stock_color_planes
from x5crop.detection.photo_geometry.native_guarded_divider_width import guarded_wall_id, guarded_width_evidence
from x5crop.detection.photo_geometry.native_partition_scene_inventory import measure_partition_scene_inventory
from x5crop.detection.photo_geometry.native_material_direct_rails import extend_measured_material_at_traces
from x5crop.detection.photo_geometry.native_material_face_connection import observe_native_material_face_connection
from x5crop.detection.photo_geometry.native_ordinal_role_evidence import NativeOrdinalRoleEvidence
from x5crop.detection.photo_geometry.native_connected_divider_ordinals import (
    GuardedDividerEvidenceWork, measure_connected_divider_ordinals,
)
from x5crop.detection.photo_geometry.native_overlap_partner import measure_overlap_exclusions
from x5crop.detection.photo_geometry.template_overlap import OverlapEdgePairObservation
from x5crop.detection.photo_geometry.template_phase_membership import PhaseCompetitionScope
from x5crop.detection.photo_geometry.native_raster_guarded_partition import guarded_direct_positions, reserve_guarded_ordinal_membership
from x5crop.detection.photo_geometry.native_terminal_stock_faces import NativeTerminalStockFaces
from x5crop.detection.photo_geometry.native_stock_partition import (
    _stock_trace_sampling, reserve_stock_interval_registration, stock_candidate_runs,
)
from x5crop.detection.photo_geometry.native_strip_registration import (
    missing_stock_windows, register_strip_windows, shared_width_possible, unbound_stock_confirmed, unbound_stock_windows,
)
from x5crop.detection.photo_geometry.observation_types import SeparatorBandMeasurementBasis
from x5crop.detection.photo_geometry.sequence_connections import SequenceConnectionEvidence, apply_sequence_connections
from x5crop.io.tiff import read_tiff

from .native_compartment_validation import (
    _RasterWorkReplay, _available_stage, _face_region, _planned_stage, _registered_raster_inputs, _replay_stock_work,
)
from .native_optical_compartment_validation import replay_measured_scene_cells
from .native_scanner_stock_validation import _raw_rgb


def _registered_edges(data, lane, read_proof, outer=()):
    aggregate_bases = (SeparatorBandMeasurementBasis.CROSS_HEIGHT_AGGREGATE,
                       SeparatorBandMeasurementBasis.BROAD_MATERIAL_TRACE)
    edges = placement_sequence_edges_with_material_support(data.sequence_edges,
        tuple(band for band in data.bands if band.measurement_basis in aggregate_bases), outer)
    connections = lane['sequence_connections']
    if connections is not None:
        edges = apply_sequence_connections(edges,read_proof(connections,SequenceConnectionEvidence))
    return edges


def raster_placement_edges(lane, direction, read_proof):
    """Replay placement registration independently of the raw baseline used for peak identity."""
    from x5crop.detection.photo_geometry.outer_material import observe_outer_material_boundaries
    from x5crop.detection.photo_geometry.template_direct_role_authority import intrinsic_direct_role_authority_bases

    data = _registered_raster_inputs(None, lane, read_proof)
    outer = observe_outer_material_boundaries(data.raw_bands, (*data.cross_resolutions, *data.broad_resolutions),
        data.sequence_edges, direction=direction, maximum_material_width_px=data.maximum_gap,
        intrinsic_authority_edge_ids=frozenset(intrinsic_direct_role_authority_bases(
            data.sequence_edges, data.polarity_source.measurements)))
    return _registered_edges(data, lane, read_proof, outer)


def _read_source_inputs(lane, measurement, *, read_proof):
    data = _registered_raster_inputs(None,lane,read_proof)
    original = data.polarity_source.measurements
    edges = _registered_edges(data, lane, read_proof)
    sources = {item.observation_id:item for item in (*edges,*data.cross_edges,*data.broad_edges)}
    occupancy, = tuple(read_proof(row,ContentOccupancyObservationSet)
                       for row in lane['native_raster_content'] if row['lane_id']==lane['lane_id'])
    extent = measurement['source_extent']
    shape = ((extent['width'],extent['height']) if data.query.boundary_axis==BoundaryAxis.X
             else (extent['height'],extent['width']))
    return data,original,edges,sources,occupancy,shape


def _replay_paid_face(work, link, paid_core, pixels, query, group, increasing, direct, peer, edges, raw, references):
    face_work = _planned_stage(observe_native_material_face_connection, pixels, None, group, direct, peer,
                              raw, references, query, increasing_side_dark=increasing)
    paid_face = (paid_core and face_work is not None and face_work[1] <= work.remaining_visits
                 and face_work[2] <= work.remaining_bytes and _available_stage(face_work, work.parent))
    if paid_face:
        stage, visits, temporary, retained = face_work
        work.reserve(stage, visits, temporary, retain=retained)
    if link is not None:
        points = {identity: (raw[identity].trace_coordinate_px, raw[identity].physical_position_interval_px)
                  for identity in (*direct.transition_ids, *peer.transition_ids) if identity in raw}
        if (not paid_face or (link.material_group_id, link.increasing_side_dark,
                link.original_edge_id, link.material_edge_id) != (group, increasing, direct.observation_id,
                                                                  peer.observation_id)
                or any(not math.isfinite(sample.minimum_signed_material_contrast_codes)
                       or sample.minimum_signed_material_contrast_codes <= NATIVE_CODE for sample in link.samples)
                or _face_region(link, edges, points, query.trace_positions_px) != link.shared_native_region):
            raise ValueError('guarded divider changed its original raw face or signed material support')


def _replay_paid_core(work, pixels, wall, edges, planes, traces, radius):
    core_work = _planned_stage(extend_measured_material_at_traces, pixels, wall, edges,
                             planes, traces, radius=radius)
    if core_work is None:
        return False
    stage, visits, temporary, retained = core_work
    return work.reserve(stage, visits, temporary, retain=retained)


def _replay_guarded_width(read, shape, walls, donor, query, template, plans, edges, raw, planes, work):
    if read is None or len(read.references) != 2:
        raise ValueError('guarded divider width lost its original two-scale donor')
    scale = query.trace_axis_scale_px_per_mm.maximum
    radii = (SPEC.local_window_px(scale) - 1) // 2, (SPEC.broad_material_window_px(scale) - 1) // 2
    inputs = SimpleNamespace(query=query, source_edges=edges, points=raw)
    for radius, reference in zip(radii, read.references, strict=True):
        sampling = stock_reference_sampling(shape, donor, edges, raw, query.trace_positions_px, radius)
        if sampling is None or sampling[1] > work.remaining_visits or sampling[2] > work.remaining_bytes:
            if reference is not None:
                raise ValueError('guarded divider width used an unpaid stock reference')
            continue
        _replay_stock_work(donor, reference, radius, SimpleNamespace(source_shape=shape), inputs, work,
                           NativeCompartmentStage.FILM_REFERENCE)
    if any(item is None for item in read.references) or radii[0] >= radii[1]:
        if read.faces or read.evidence is not None:
            raise ValueError('guarded divider width lacks two independent material scales')
        return read
    _replay_wall_faces(read, shape, walls, query, plans, edges, raw, planes, work)
    if read.evidence != guarded_width_evidence(work.source_id, query, template, plans, read.faces, edges):
        raise ValueError('guarded divider width changed its independent source envelope')
    return read


def _replay_wall_faces(read, shape, walls, query, plans, edges, raw, planes, work):
    if len(plans) != len(read.faces):
        raise ValueError('guarded divider width omitted a planned raw face')
    pixels = SimpleNamespace(shape=shape)
    traces = query.trace_positions_px
    for (index, increasing, direct, peer), link in zip(plans, read.faces, strict=True):
        group = guarded_wall_id(query, index)
        paid = _replay_paid_core(work, pixels, walls[index], (direct, peer), planes, traces, read.references[0].radius_px)
        _replay_paid_face(work, link, paid, pixels, query, group, increasing, direct, peer, edges, raw, read.references)
    return read.faces


def _replay_guarded_band(read, shape, walls, query, donor, plans, width, edges, raw, planes, work):
    index = plans[0][0]
    material = guarded_wall_id(query, index)
    if read is None or (read.band_id, read.stock_wall_index, read.material_id) != (donor.observation_id, index, material):
        raise ValueError('guarded divider changed its original stock band')
    missing = tuple(edge for _, _, direct, peer, own in plans if own is None for edge in (direct, peer))
    pixels = SimpleNamespace(shape=shape)
    paid = bool(missing) and _replay_paid_core(work, pixels, walls[index], missing, planes,
                                           query.trace_positions_px, width.references[0].radius_px)
    for (_, increasing, direct, peer, own), face in zip(plans, read.original_faces, strict=True):
        if own is None:
            _replay_paid_face(work, face, paid, pixels, query, material, increasing, direct, peer, edges, raw, width.references)
        elif face != own:
            raise ValueError('guarded stock band changed its existing original face')
    return read


def _validate_committed_roles(proof, lane, *, read_proof):
    # Older scope records may predate the measurement. Every scope that
    # consumes it must consume this exact original physical partition.
    bound = tuple(row for row in lane['phase_competition_scopes']
                  if row['source_domain'] is not None and row['source_domain']['native_ordinal_roles'] is not None)
    roles = tuple(read_proof(row, PhaseCompetitionScope).source_domain.native_ordinal_roles for row in bound)
    if (proof is None and roles or proof is not None and (not roles or any(item!=proof.roles for item in roles))):
        raise ValueError('phase scopes changed their original native divider ordinals')


def _finish_replay(proof, budget, work_data, lane, read_proof):
    scan = budget.next
    if scan is None or scan.stage != NativeCompartmentStage.SOURCE_MEMBERSHIP or scan.new_retained_byte_bound:
        raise ValueError('divider proof has no paid source role check')
    budget.reserve(NativeCompartmentStage.SOURCE_MEMBERSHIP, scan.value_visit_bound,
                   scan.live_byte_bound - budget.budget.retained_bytes)
    if budget.next is not None or work_data.retained_bytes != budget.budget.retained_bytes:
        raise ValueError('divider proof changed its complete work cursor')
    _validate_committed_roles(proof, lane, read_proof=read_proof)
    return proof


def _remaining_scope_work(work_data):
    final = work_data.steps[-1]
    if final.stage != NativeCompartmentStage.SOURCE_MEMBERSHIP or final.new_retained_byte_bound:
        raise ValueError('divider proof has no paid source role check')
    return final.value_visit_bound, final.live_byte_bound - work_data.retained_bytes


def _verify_wall_mask(rgb, hull, classified):
    """Validate every indexed and residual pixel against all original facets."""
    for first in range(0, rgb.shape[1], 32):
        stripe = slice(first, first + 32)
        if not np.array_equal(classified[:, stripe], _distance(rgb[:, stripe], hull) == 0):
            raise ValueError('original wall stock index changed a full-facet classification')


def _original_terminal_stock(lane, read_proof):
    value = lane.get('native_terminal_stock_faces')
    return None if value is None else read_proof(value, NativeTerminalStockFaces)


def _original_overlaps(lane, read_proof):
    return tuple(read_proof(item, OverlapEdgePairObservation) for item in lane['overlap_edge_pair_observations'])


def validate_divider_ordinals_report(lane,measurement,compiled,*,read_proof,independent_order=None):
    raw=lane.get('native_divider_ordinals')
    work_value=lane['native_divider_work']
    work_data=None if work_value is None else read_proof(work_value,NativeCompartmentWork)
    if work_data is not None and (
            (work_data.source_id,work_data.lane_id)!=(measurement['source_id'],lane['lane_id'])
            or work_data.maximum_temporary_bytes != compiled.pixel_bounds.max_peak_temporary_bytes
            or work_data.available_value_visits > compiled.pixel_bounds.max_pixel_queries):
        raise ValueError('divider measurement borrowed another lane or source allowance')
    if raw is None:
        if independent_order is not None:
            raise ValueError('withheld pitch requires independent stock partitions')
        if work_data is not None and work_data.retained_bytes:
            raise ValueError('failed divider measurement exposes retained source authority')
        _validate_committed_roles(None,lane,read_proof=read_proof)
        return None
    proof=read_proof(raw,DividerOrdinalMeasurement)
    data,original,edges,all_edges,occupancy,shape=_read_source_inputs(lane,measurement,read_proof=read_proof)
    if ((proof.source_id,proof.lane_id,proof.query_id,proof.width_axis,proof.source_shape)
            !=(measurement['source_id'],lane['lane_id'],data.query.query_id,data.query.boundary_axis,shape)
            or work_data is None or not work_data.retained_bytes):
        raise ValueError('divider ordinal proof changed its original source or work')
    template=compiled.template_spec
    if independent_order is not None:
        from x5crop.detection.photo_geometry.template_partition_order import partition_order_agrees
        if not partition_order_agrees(*independent_order, proof, edges):
            raise ValueError('broad phase lost independent terminal and partition order')
    budget=_RasterWorkReplay(work_data)
    resolutions = (*data.cross_resolutions, *data.broad_resolutions)
    reserve_divider_ordinal_plan(data.query, edges, data.points, data.raw_bands, budget, resolutions=resolutions)
    if template.count == 1:
        single = measure_single_scene(None, shape, data.query, occupancy, edges, data.points, template,
            GuardedDividerEvidenceWork(budget, *_remaining_scope_work(work_data)), replay=proof.single_scene)
        if single != (proof.single_scene, proof.partition, proof.roles):
            raise ValueError('single exposure changed its original contact or scene')
        return _finish_replay(proof, budget, work_data, lane, read_proof)
    source_plans, registered = source_divider_plans(data.query, shape, edges, data.points,
        template.gap_prior_px.maximum, raw_bands=data.raw_bands, resolutions=resolutions)
    optical = proof.clipped_optical
    if optical is not None:
        if complete_registered_sequence(source_plans, registered, template.count):
            raise ValueError("terminal clipping bypassed a complete original stock plan")
        ends = read_optical_rgb(optical.source_end_rgb_hex, (2, len(data.query.trace_positions_px)))
        source_plan = clipped_optical_terminal_plan(ends, shape, data.query, occupancy, edges, data.points, template)
        if source_plan is None:
            raise ValueError('optical compartment lost its registered opaque TIFF end')
        measured = measure_clipped_optical_compartments(None, ends, source_plan, shape, data.query, occupancy, edges,
            all_edges, data.points, data.raw_bands, original, template, budget, replay=optical,
            replay_scene_colors=replay_measured_scene_cells, original_scene_colors=proof.original_scene_colors)
        if measured != (optical, proof.original_scene_colors, proof.partition, proof.roles):
            raise ValueError('clipped optical compartments changed their complete original photo association')
        return _finish_replay(proof, budget, work_data, lane, read_proof)
    connected = proof.connected_optical
    donors = divider_reference_bands(source_plans, registered, data.raw_bands,
                                     template.gap_prior_px.maximum, template.count)
    if connected is not None:
        if donors is not None:
            raise ValueError('connected divider proof replaced a complete registered divider plan')
        measured = measure_connected_divider_ordinals(None, shape, data.query, occupancy, edges, data.points,
            original, template, budget, all_edges=all_edges, bands=data.raw_bands, resolutions=resolutions,
            replay=connected, replay_scene_colors=replay_measured_scene_cells,
            replay_scene_rays=proof.roles.original_scene_rays,
            original_scene_colors=proof.original_scene_colors, replay_width=_replay_guarded_width,
            scope_work=_remaining_scope_work(work_data), terminal_stock=_original_terminal_stock(lane, read_proof),
            cross_traces=compiled.projected_queries.cross_trace_positions_px, replay_band=_replay_guarded_band,
            replay_wall_faces=_replay_wall_faces, verify_stock_mask=_verify_wall_mask)
        if measured != (connected, proof.original_scene_colors, proof.partition, proof.roles):
            raise ValueError('connected divider proof changed its original stock wall or ordinal association')
        return _finish_replay(proof, budget, work_data, lane, read_proof)
    if donors is None:
        raise ValueError('pair-based divider proof lacks a planned stock reference')
    entrance = entrance_plan(source_plans, data.raw_bands, resolutions, all_edges, template.gap_prior_px.maximum)
    intervals = divider_stock_trace_intervals(data.query, shape, source_plans, template.gap_prior_px.maximum,
                                              entrance=entrance)
    requests = missing_stock_windows(data.query, shape, edges, data.points, data.raw_bands, resolutions,
                                     source_plans, template.gap_prior_px.maximum)
    extra = () if registered else unbound_stock_windows(data.query, shape, all_edges, data.points, data.raw_bands,
        resolutions, source_plans + requests, template.gap_prior_px.maximum, budget)
    requests += tuple((item.pair, item.plan) for item in extra)
    if requests:
        intervals = ((0, _stock_trace_sampling(data.query, shape)[2]),)
    selected = plan_divider_stock(shape, data.query, all_edges, data.points, donors, budget,
                                  minimum_width=template.frame_width_px.minimum,
                                  intervals=intervals, registered=registered)
    stock=proof.stock
    if selected!=(stock.band_id,stock.sample_radius,stock.normal_windows):
        raise ValueError('divider reference changed its original dark stock read plan')
    samples=sum((past-first)*(2*stock.sample_radius+1) for _,first,past in stock.normal_windows)
    rgb = _raw_rgb(stock.original_rgb_hex,(samples,1))
    if paired_stock_color_planes(rgb.reshape(-1,3).astype(float))!=stock.planes:
        raise ValueError('divider reference changed its original full RGB color hull')
    reserve_stock_interval_registration(shape,data.query,stock,budget,row_intervals=intervals)
    short=SPEC.transition_gap_px(data.query.boundary_axis_scale_px_per_mm.maximum)
    runs=stock_candidate_runs(data.query,shape,stock,proof.stripe_medians_hex,minimum_length=2*short,
                             row_intervals=intervals)
    source_plans = register_strip_windows(data.query, shape, template, proof.stripe_medians_hex,
                                          source_plans, requests, budget)
    local = SPEC.local_window_px(data.query.boundary_axis_scale_px_per_mm.maximum)
    plans = match_divider_stock_runs(source_plans, runs, template.gap_prior_px.maximum, local)
    contact = entrance_contact(entrance, data.query, runs, proof.stripe_medians_hex, intervals, plans, template, budget)
    if contact is not None:
        plans = plans[1:]
    if (len(plans) != template.count - 1 or requests and not shared_width_possible(plans, template)
            or not registered_stock_attached(registered, plans, runs, stock)
            or plans != tuple((read.original_face_pairs, read.plan) for read in proof.dividers)):
        raise ValueError('divider ordinal proof changed its original ordered read zones')
    masks=[]
    planes=np.asarray(stock.planes)
    limits = divider_stock_limits(budget, plans, shape[1], rgb.reshape(-1, 3), planes)
    for recorded in proof.dividers:
        first,past=recorded.plan.core_interval
        original_rgb=_raw_rgb(recorded.original_rgb_hex,(past-first,shape[1]))
        read = measure_divider_barrier(original_rgb, recorded.plan, recorded.original_face_pairs, planes,
                                       data.query, budget, limits, verify_stock_mask=_verify_wall_mask)
        if read is None or read[0]!=recorded:
            raise ValueError('divider proof changed a literal original rail or material bridge')
        masks.append((first,read[1]))
    if not unbound_stock_confirmed(extra, proof.dividers):
        raise ValueError('unbound divider read lacks its own complete raw stock barrier')
    scene_read = measure_partition_scene_inventory(None, shape, tuple(masks), occupancy, data.query, planes,
        template, budget, replay=proof.paired_scenes, replay_colors=replay_measured_scene_cells)
    if scene_read is None or scene_read[2] != proof.partition:
        raise ValueError('divider proof changed its measured compartment or original scene association')
    _, cells, partition = scene_read
    if not entrance_confirmed(contact, proof.dividers, cells, partition):
        raise ValueError("divider proof lost the scanner entrance or its independent scene witnesses")
    witnesses=tuple((box,region) for box,region,_ in cells)
    positions=guarded_direct_positions(edges,original)
    reserve_guarded_ordinal_membership(budget,cells,positions)
    roles=NativeOrdinalRoleEvidence(template.direction,partition.compartments,witnesses,
        tuple(parent for _,_,parent in cells),positions,allow_scene_role_refutation=False)
    terminal_reads, terminal_cells = measure_divider_terminal_scenes(None, shape, data.query, edges, data.points,
        roles, occupancy, proof.paired_scenes.geometry, template.gap_prior_px.maximum, rgb,
        GuardedDividerEvidenceWork(budget, *_remaining_scope_work(work_data)), replay=proof.terminal_scenes,
        terminal_stock=_original_terminal_stock(lane, read_proof))
    if terminal_reads != proof.terminal_scenes:
        raise ValueError('divider proof changed terminal scenes or their work')
    roles = replace(roles, verified_terminal_scenes=terminal_cells, require_all_terminal_regions=bool(terminal_cells))
    exclusions = measure_overlap_exclusions(_original_overlaps(lane, read_proof), edges, proof.dividers, roles,
        data.query, shape[1], GuardedDividerEvidenceWork(budget, *_remaining_scope_work(work_data)))
    roles = replace(roles, overlap_partner_exclusions=exclusions)
    faces, roles = measure_stock_faces(None, proof.dividers, registered, all_edges, data.points, roles, data.query,
                                      GuardedDividerEvidenceWork(budget, *_remaining_scope_work(work_data)),
                                      replay=proof.stock_faces, unbound=extra)
    if faces != proof.stock_faces:
        raise ValueError("divider faces changed the paid RGB rows or the common cut")
    from x5crop.detection.photo_geometry.native_divider_scene_pair import measure_divider_scene_pairs
    from x5crop.detection.photo_geometry.native_separated_partition import measure_separated_partition

    scenes, roles = measure_divider_scene_pairs(None, data.query, occupancy, proof.paired_scenes,
        proof.dividers, masks, data.raw_bands, all_edges, data.points, planes, template.gap_prior_px.maximum, roles,
        GuardedDividerEvidenceWork(budget, *_remaining_scope_work(work_data)), replay=proof.divider_scenes)
    if scenes != proof.divider_scenes:
        raise ValueError("divider proof changed its original two-sided scenes")
    separated, roles = measure_separated_partition(None, shape, data.query, occupancy, proof.paired_scenes,
        proof.dividers, stock, template, edges, data.points, roles,
        GuardedDividerEvidenceWork(budget, *_remaining_scope_work(work_data)), replay=proof.separated_scenes,
        stripe_medians=proof.stripe_medians_hex, masks=masks, measurements=original,
        cross_traces=compiled.projected_queries.cross_trace_positions_px, limits=limits, verify_stock_mask=_verify_wall_mask)
    if separated != proof.separated_scenes:
        raise ValueError("divider proof changed the original separated scenes or their spacing")
    from x5crop.detection.photo_geometry.native_registered_strip import measure_registered_strip

    strip = measure_registered_strip(None, shape, data.query, occupancy, proof.paired_scenes, proof.dividers,
        stock, template, roles, terminal_reads, compiled.projected_queries.cross_trace_positions_px,
        GuardedDividerEvidenceWork(budget, *_remaining_scope_work(work_data)), intervals=intervals,
        medians=proof.stripe_medians_hex, edges=edges, replay=proof.registered_strip)
    if strip != proof.registered_strip:
        raise ValueError("registered strip changed its scanner samples, scene chains or rim")
    if roles!=proof.roles:
        raise ValueError('divider proof changed the registered original role evidence')
    return _finish_replay(proof, budget, work_data, lane, read_proof)


def validate_divider_ordinals_source_pixels(source,lane,measurement,compiled,*,read_proof):
    raw=lane.get('native_divider_ordinals')
    if raw is None:
        return
    proof=read_proof(raw,DividerOrdinalMeasurement)
    work=read_proof(lane['native_divider_work'],NativeCompartmentWork)
    data,original,edges,all_edges,occupancy,_=_read_source_inputs(lane,measurement,read_proof=read_proof)
    rgb,_,_=read_tiff(source)
    budget=NativeCompartmentBudget(work.source_id,work.lane_id,available_value_visits=work.available_value_visits,
        persistent_input_bytes=work.persistent_input_bytes,maximum_temporary_bytes=work.maximum_temporary_bytes)
    measured=measure_divider_ordinals(SimpleNamespace(source_id=work.source_id,source_rgb=rgb),data.query,occupancy,
        edges,all_edges,data.points,data.raw_bands,original,compiled.template_spec,budget,
        resolutions=(*data.cross_resolutions, *data.broad_resolutions), scope_work=_remaining_scope_work(work),
        overlap_pairs=_original_overlaps(lane, read_proof),
        terminal_stock=_original_terminal_stock(lane, read_proof), cross_traces=compiled.projected_queries.cross_trace_positions_px)
    if measured!=proof or tuple(budget.steps)!=work.steps[:-1]:
        raise ValueError('divider ordinals do not reproduce from the original TIFF')
    common = lane['common_h_output']
    if common is not None and common['photo_frame_cross'] is None and common['exterior_cross_stage'] is not None:
        from x5crop.detection.photo_geometry.native_partition_exterior import observe_partition_exterior
        from x5crop.detection.photo_geometry.template_common_output import CommonHOutput

        stage = read_proof(common, CommonHOutput).exterior_cross_stage
        pixels = rgb if proof.width_axis == BoundaryAxis.X else rgb.transpose(1, 0, 2)
        if any(observe_partition_exterior(pixels, read.plan) != read.observation for read in stage.reads):
            raise ValueError('global common exterior does not reproduce from the original TIFF')
    raw_qualification = lane['primary_output_qualification']
    if raw_qualification is not None and (attempt := raw_qualification['scanner_stock_attempt']) is not None:
        from x5crop.detection.photo_geometry.native_clipped_optical_ordinals import _rgb_bytes

        pixels = rgb if proof.width_axis == BoundaryAxis.Y else rgb.transpose(1, 0, 2)
        for extension in attempt['proof']['extensions']:
            pair, = (p for p in proof.connected_optical.raster_stock_pairs if p.index == extension['index'])
            first, past = pair.core
            low, high = pair.interval
            if tuple(extension['original_rgb_hex']) != (_rgb_bytes(pixels[low:first]), _rgb_bytes(pixels[past:high])):
                raise ValueError('stock extension changed the original scanner pixels')
    raw_evidence = None if raw_qualification is None else raw_qualification['evidence']
    if raw_evidence is not None and raw_evidence['scoped_optical_attempt'] is not None:
        from x5crop.detection.photo_geometry.template_current_output import CurrentOutputQualification
        from .native_scoped_optical_validation import validate_scoped_optical_attempt

        qualification = read_proof(raw_qualification, CurrentOutputQualification)
        validate_scoped_optical_attempt(qualification.evidence, proof, lane,
                                        read_proof=read_proof, original_rgb=rgb)
