"""Replay bounded original divider measurements and their source ordinals."""

from types import SimpleNamespace

import numpy as np

from x5crop.detection.evidence.content_occupancy_model import ContentOccupancyObservationSet
from x5crop.detection.photo_geometry.aggregate_edge_support import placement_sequence_edges_with_material_support
from x5crop.detection.photo_geometry.model import (
    BoundaryAxis, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC,
)
from x5crop.detection.photo_geometry.native_aperture_raster import (
    _scene_candidate_cells, reserve_scene_color_reads, reserve_scene_inventory,
)
from x5crop.detection.photo_geometry.native_clipped_optical_ordinals import (
    _read_rgb as read_optical_rgb, clipped_optical_terminal_plan, measure_clipped_optical_compartments,
)
from x5crop.detection.photo_geometry.native_compartment_work import NativeCompartmentBudget, NativeCompartmentStage, NativeCompartmentWork
from x5crop.detection.photo_geometry.native_divider_ordinal import (
    DividerOrdinalMeasurement, divider_stock_trace_intervals, match_divider_stock_runs,
    measure_divider_barrier, measure_divider_ordinals,
    plan_divider_stock, reserve_divider_ordinal_plan, source_divider_plans,
)
from x5crop.detection.photo_geometry.native_film_material import paired_stock_color_planes
from x5crop.detection.photo_geometry.native_material_compartments import observe_material_partition
from x5crop.detection.photo_geometry.native_ordinal_role_evidence import NativeOrdinalRoleEvidence
from x5crop.detection.photo_geometry.native_connected_divider_ordinals import measure_connected_divider_ordinals
from x5crop.detection.photo_geometry.template_phase_membership import PhaseCompetitionScope
from x5crop.detection.photo_geometry.native_raster_guarded_partition import guarded_direct_positions, reserve_guarded_ordinal_membership
from x5crop.detection.photo_geometry.native_stock_partition import reserve_stock_interval_registration, stock_candidate_runs
from x5crop.detection.photo_geometry.observation_types import SeparatorBandMeasurementBasis
from x5crop.detection.photo_geometry.sequence_connections import SequenceConnectionEvidence, apply_sequence_connections
from x5crop.io.tiff import read_tiff

from .native_compartment_validation import _RasterWorkReplay, _registered_raster_inputs
from .native_optical_compartment_validation import replay_measured_scene_cells
from .native_scanner_stock_validation import _raw_rgb


def _read_source_inputs(lane, measurement, *, read_proof):
    data = _registered_raster_inputs(None,lane,read_proof)
    original = data.polarity_source.measurements
    aggregate_bases = (SeparatorBandMeasurementBasis.CROSS_HEIGHT_AGGREGATE,
                       SeparatorBandMeasurementBasis.BROAD_MATERIAL_TRACE)
    edges = placement_sequence_edges_with_material_support(data.sequence_edges,
        tuple(band for band in data.bands if band.measurement_basis in aggregate_bases),())
    connections = lane['sequence_connections']
    if connections is not None:
        edges = apply_sequence_connections(edges,read_proof(connections,SequenceConnectionEvidence))
    sources = {item.observation_id:item for item in (*edges,*data.cross_edges,*data.broad_edges)}
    occupancy, = tuple(read_proof(row,ContentOccupancyObservationSet)
                       for row in lane['native_raster_content'] if row['lane_id']==lane['lane_id'])
    extent = measurement['source_extent']
    shape = ((extent['width'],extent['height']) if data.query.boundary_axis==BoundaryAxis.X
             else (extent['height'],extent['width']))
    return data,original,edges,sources,occupancy,shape


def _replay_scene_colors(proof, shape, occupancy, query, planes, work):
    reserve_scene_inventory(work,occupancy.occupied_cell_count)
    expected = _scene_candidate_cells(occupancy,(),query,source_limits=(0,shape[0]))
    reserve_scene_color_reads(work,expected,len(planes),record_colors=True)
    return replay_measured_scene_cells(expected,proof.original_scene_colors,query,planes)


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


def validate_divider_ordinals_report(lane,measurement,compiled,*,read_proof):
    raw=lane.get('native_divider_ordinals')
    work_value=lane['native_divider_work']
    work_data=None if work_value is None else read_proof(work_value,NativeCompartmentWork)
    if work_data is not None and (
            (work_data.source_id,work_data.lane_id)!=(measurement['source_id'],lane['lane_id'])
            or work_data.maximum_temporary_bytes != compiled.pixel_bounds.max_peak_temporary_bytes
            or work_data.available_value_visits > compiled.pixel_bounds.max_pixel_queries):
        raise ValueError('divider measurement borrowed another lane or source allowance')
    if raw is None:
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
    budget=_RasterWorkReplay(work_data)
    reserve_divider_ordinal_plan(data.query,edges,data.points,data.raw_bands,budget)
    optical = proof.clipped_optical
    if optical is not None:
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
    source_plans = source_divider_plans(data.query, shape, edges, data.points, template.gap_prior_px.maximum)
    connected = proof.connected_optical
    resolutions = (*data.cross_resolutions, *data.broad_resolutions)
    if connected is not None:
        if len(source_plans) >= template.count - 1:
            raise ValueError('connected divider proof replaced a complete registered divider plan')
        measured = measure_connected_divider_ordinals(None, shape, data.query, occupancy, edges, data.points,
            original, template, budget, all_edges=all_edges, bands=data.raw_bands, resolutions=resolutions,
            replay=connected, replay_scene_colors=replay_measured_scene_cells,
            original_scene_colors=proof.original_scene_colors)
        if measured != (connected, proof.original_scene_colors, proof.partition, proof.roles):
            raise ValueError('connected divider proof changed its original stock wall or ordinal association')
        return _finish_replay(proof, budget, work_data, lane, read_proof)
    selected=plan_divider_stock(shape,data.query,all_edges,data.points,data.raw_bands,template.gap_prior_px.maximum,budget)
    stock=proof.stock
    if selected!=(stock.band_id,stock.sample_radius,stock.normal_windows):
        raise ValueError('divider reference changed its original dark stock read plan')
    samples=sum((past-first)*(2*stock.sample_radius+1) for _,first,past in stock.normal_windows)
    rgb = _raw_rgb(stock.original_rgb_hex,(samples,1))
    if paired_stock_color_planes(rgb.reshape(-1,3).astype(float))!=stock.planes:
        raise ValueError('divider reference changed its original full RGB color hull')
    intervals = divider_stock_trace_intervals(data.query, shape, source_plans, template.gap_prior_px.maximum)
    reserve_stock_interval_registration(shape,data.query,stock,budget,row_intervals=intervals)
    short=SPEC.transition_gap_px(data.query.boundary_axis_scale_px_per_mm.maximum)
    runs=stock_candidate_runs(data.query,shape,stock,proof.stripe_medians_hex,minimum_length=2*short,
                             row_intervals=intervals)
    plans = match_divider_stock_runs(source_plans, runs, template.gap_prior_px.maximum)
    if (len(plans)!=template.count-1 or plans!=tuple((read.original_face_ids,read.plan) for read in proof.dividers)):
        raise ValueError('divider ordinal proof changed its original ordered read zones')
    masks=[]
    planes=np.asarray(stock.planes)
    for recorded in proof.dividers:
        first,past=recorded.plan.core_interval
        original_rgb=_raw_rgb(recorded.original_rgb_hex,(past-first,shape[1]))
        read=measure_divider_barrier(original_rgb,recorded.plan,recorded.original_face_ids,planes,data.query,budget)
        if read is None or read[0]!=recorded:
            raise ValueError('divider proof changed a literal original rail or material bridge')
        masks.append((first,read[1]))
    cells=_replay_scene_colors(proof,shape,occupancy,data.query,planes,budget)
    witnesses=tuple((box,region) for box,region,_ in cells)
    partition=observe_material_partition(shape,tuple(masks),data.query.trace_positions_px,witnesses,trace_guard_px=1,
        expected_photo_count=template.count,work_budget=budget)
    if (partition!=proof.partition or any(len(item.intersected_ordinals)>1 for item in partition.unassigned)):
        raise ValueError('divider proof changed its measured compartment or original scene association')
    positions=guarded_direct_positions(edges,original)
    reserve_guarded_ordinal_membership(budget,cells,positions)
    roles=NativeOrdinalRoleEvidence(template.direction,partition.compartments,witnesses,
        tuple(parent for _,_,parent in cells),positions,allow_scene_role_refutation=False)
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
        resolutions=(*data.cross_resolutions, *data.broad_resolutions))
    if measured!=proof or tuple(budget.steps)!=work.steps[:-1]:
        raise ValueError('divider ordinals do not reproduce from the original TIFF')
    raw_qualification = lane['primary_output_qualification']
    raw_evidence = None if raw_qualification is None else raw_qualification['evidence']
    if raw_evidence is not None and raw_evidence['scoped_optical_attempt'] is not None:
        from x5crop.detection.photo_geometry.template_current_output import CurrentOutputQualification
        from .native_scoped_optical_validation import validate_scoped_optical_attempt

        qualification = read_proof(raw_qualification, CurrentOutputQualification)
        validate_scoped_optical_attempt(qualification.evidence, proof, lane,
                                        read_proof=read_proof, original_rgb=rgb)
