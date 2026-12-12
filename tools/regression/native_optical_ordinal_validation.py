"""Recheck joined optical strip ends and photo ordinals from recorded source reads."""

from dataclasses import replace
import math

import numpy as np

from x5crop.detection.evidence.content_occupancy_model import ContentOccupancyObservationSet
from x5crop.detection.photo_geometry.model import BoundaryAxis, QueryPurpose
from x5crop.detection.photo_geometry.native_compartment_work import NativeCompartmentStage
from x5crop.detection.photo_geometry.native_film_material import (
    NativeMaterialExteriorTrace, _sample_interior_windows, film_material_radii, native_film_material_bands,
    prepare_film_material_stripes, register_film_material_stripes,
)
from x5crop.detection.photo_geometry.native_material_compartments import observe_material_partition
from x5crop.detection.photo_geometry.native_optical_aperture_ordinals import (
    _terminal_wall_indexes, _terminal_witnesses, associate_paired_optical_bands, connect_paired_optical_terminals,
    paired_source_visible_span, paired_terminal_stock_reference, prepare_optical_ordinal_output_protection,
)
from x5crop.detection.photo_geometry.native_optical_compartments import (
    optical_compartment_rail_plan, reserve_optical_compartment_plan, reserve_optical_compartment_rails,
)
from x5crop.detection.photo_geometry.native_optical_exterior import replay_optical_signed_cuts
from x5crop.detection.photo_geometry.native_optical_terminal_pair import (
    paired_optical_terminal_geometry, paired_optical_terminal_plans,
)
from x5crop.detection.photo_geometry.native_terminal_material_interface import (
    distinct_terminal_marker, terminal_interface_window, terminal_material_interface_geometry,
    terminal_material_photo_edge,
)
from x5crop.detection.photo_geometry.observation_types import SeparatorBandMeasurementBasis, SeparatorBandObservation
from x5crop.report.read_models import typed_read_model
from x5crop.run_local_identity import source_identity_scope

from .native_compartment_validation import _RasterWorkReplay, _registered_raster_inputs, _replay_stock_work
from .native_optical_compartment_validation import _replay_scenes, _replay_walls
from .phase_output_validation import assert_replayed_facts


def _decode_original_rgb(encoded, shape):
    if len(encoded) != 4*math.prod(shape) or encoded.strip('0123456789abcdef'):
        raise ValueError('optical strip lost its original RGB read')
    return np.frombuffer(bytes.fromhex(encoded),dtype='<u2').reshape(shape).astype(np.uint16,copy=False)


def _window_cores(rgb, normal_start, windows, radius):
    local = tuple((left,right,trace,first-normal_start,past-normal_start)
                  for left,right,trace,first,past in windows)
    if any(not 0 <= first < past <= len(rgb) for _,_,_,first,past in local):
        raise ValueError('optical terminal color estimate escaped its measured source window')
    cores = _sample_interior_windows(rgb,local,radius)
    return tuple(replace(item,coordinate_range=(first,past))
                 for item,(_,_,_,first,past) in zip(cores,windows,strict=True))


def _replay_budget(evidence, receipt):
    if evidence.work != receipt:
        raise ValueError('optical strip did not use its original source allowance')
    work = _RasterWorkReplay(receipt)
    retained = 0
    while work.next is not None and work.next.stage != NativeCompartmentStage.STOCK_OPTICAL_PLAN:
        step = work.next
        work.reserve(step.stage,step.value_visit_bound,step.live_byte_bound-retained,
                     retain=step.new_retained_byte_bound)
        retained += step.new_retained_byte_bound
    return work


def _replay_terminals(evidence, inputs, edges, points, shape, count, work):
    query = inputs.query
    reserve_optical_compartment_plan(query,count,work)
    plans = paired_optical_terminal_plans(evidence.work.source_id,shape,query,edges,inputs.bands,
                                         points,inputs.maximum_gap)
    plans = tuple(sorted(plans,key=lambda plan:plan.increasing_side))
    if (tuple(plan.increasing_side for plan in plans)!=(False,True)
            or plans!=tuple(item.plan for item in evidence.strip_terminals)):
        raise ValueError('optical strip changed its original terminal pairs')
    bands = {band.observation_id:band for band in inputs.bands}
    replay_inputs = replace_input_points(inputs,points)
    donor = paired_terminal_stock_reference(inputs.bands,plans,shape,edges,points,query,work.budget)
    if donor is None or donor.observation_id!=evidence.donor_band_id:
        raise ValueError('optical strip borrowed a different independently measured film stock')
    _replay_stock_work(donor,evidence.stock_reference,0,evidence,replay_inputs,work,NativeCompartmentStage.BARRIER_REFERENCE)
    for plan,record in zip(plans,evidence.strip_terminals,strict=True):
        _replay_stock_work(bands[plan.band_id],record.reference,0,evidence,replay_inputs,work,
                           NativeCompartmentStage.BARRIER_REFERENCE)
    if sum(distinct_terminal_marker(item.reference,evidence.stock_reference)
           for item in evidence.strip_terminals)!=1:
        raise ValueError('optical strip changed its independently distinct terminal colors')
    originals = {}
    for plan,record in zip(plans,evidence.strip_terminals,strict=True):
        first,past = plan.source_read_interval
        rgb = _decode_original_rgb(record.original_rgb_hex,(past-first,shape[1],3))
        windows = tuple((item.left_id,item.right_id,item.trace,*item.coordinate_range) for item in record.reference.cores)
        if _window_cores(rgb,first,windows,0)!=record.reference.cores:
            raise ValueError('optical terminal calibration changed its original material samples')
        replayed = paired_optical_terminal_geometry(rgb,plan,query,edges,points,record.reference,work)
        if replayed!=record:
            raise ValueError('optical terminal did not replay its connected native faces')
        originals[record.plan.band_id] = rgb
    return originals


def replace_input_points(inputs, points):
    from types import SimpleNamespace

    return SimpleNamespace(query=inputs.query,source_edges=inputs.source_edges,points=points)


def _replay_interface(evidence, inputs, edges, points, walls, removed, read_window, work):
    marker_found = tuple((index,evidence.strip_terminals[0 if index==0 else 1])
        for index in removed if distinct_terminal_marker(evidence.strip_terminals[0 if index==0 else 1].reference,
                                                       evidence.stock_reference))
    if len(marker_found)!=1 or len(evidence.terminal_interfaces)!=1:
        raise ValueError('optical strip lost its independently distinct terminal material')
    ((index, marker),) = marker_found
    (captured,) = evidence.terminal_interfaces
    first,past = terminal_interface_window(marker.plan,marker.stock_support,inputs.maximum_gap)
    query = inputs.query
    gap = marker.plan.axis_kernels[2]
    stripes = _decode_original_rgb(captured.original_window_rgb_hex,
        (len(query.trace_positions_px),past-first,2*gap+1,3))
    native_first,native_past = marker.plan.source_read_interval
    lower,upper = max(first,native_first),min(past,native_past)
    original = read_window(marker)
    for stripe,trace in zip(stripes,query.trace_positions_px,strict=True):
        if not lower < upper or not np.array_equal(stripe[lower-first:upper-first],
            original[lower-native_first:upper-native_first,trace-gap:trace+gap+1]):
            raise ValueError('terminal material and optical contour used different original pixels')
    replayed = terminal_material_interface_geometry(query,marker,walls[index],evidence.stock_reference,
        edges[marker.plan.interior_edge_id],points,inputs.maximum_gap,work,read_stripes=lambda:stripes)
    if replayed!=captured:
        raise ValueError('terminal material contact did not replay its separate photo-facing edge')
    return captured


def _replay_film_registration(evidence, inputs, edges, points, interface, read_window, work):
    record = evidence.film_registration
    if record is None:
        raise ValueError('optical ordinal has no original film-face measurements')
    donor = evidence.strip_terminals[0 if interface.increasing_side else 1]
    exterior = NativeMaterialExteriorTrace(donor.plan.band_id, donor.side_increasing,donor.exterior_trace_cuts)
    band = next(item for item in inputs.bands if item.observation_id==exterior.band_id)
    query = inputs.query
    shape = evidence.source_shape
    narrow,wide = film_material_radii(query)
    captures = dict(record.original_median_stripes)
    if tuple(captures)!=tuple(radius for radius,_ in record.original_median_stripes) or narrow not in captures:
        raise ValueError('optical film-face measurement lost its original median stripes')
    physical = read_window(donor)
    first,past = donor.plan.source_read_interval

    def prepare(radius,views):
        if radius not in captures:
            return None
        rows = _decode_original_rgb(captures[radius],(len(query.trace_positions_px),shape[0],3))
        for row,trace in zip(rows,query.trace_positions_px,strict=True):
            local = np.median(physical[:,trace-radius:trace+radius+1],axis=1)
            if not np.array_equal(row[first:past],local):
                raise ValueError('film-face stripe changed its calibration terminal RGB')
        return prepare_film_material_stripes(query,shape,band,edges,points,radius,wide,views,work,
            read_cores=lambda windows:_window_cores(physical,first,windows,radius),read_medians=lambda:rows)

    sequence = tuple(item for item in inputs.measurements if item.query.purpose==QueryPurpose.SEQUENCE_ANCHOR_WINDOW)
    return register_film_material_stripes(evidence.work.source_id,band.observation_id,exterior,query,sequence,
        evidence.film_reference_trace_px,*shape,prepare,capture=True)


def validate_optical_ordinals(evidence, lane, measurement, plan, receipt, *, extent, read_proof):
    inputs = _registered_raster_inputs(evidence,lane,read_proof,optical=True)
    shape = evidence.source_shape
    query = inputs.query
    count = plan.template_spec.count
    directions = (plan.template_spec.direction,evidence.direction)
    if (evidence.query_id!=query.query_id or evidence.width_axis!=query.boundary_axis
            or directions[0]!=directions[1] or evidence.work.source_id!=measurement['source_id']
            or lane['lane_id']!=query.lane_id):
        raise ValueError('optical strip borrowed another source, direction or query')
    expected_shape = ((extent.width,extent.height) if query.boundary_axis==BoundaryAxis.X else
                      (extent.height,extent.width))
    if shape!=expected_shape or evidence.film_reference_trace_px!=inputs.polarity_source.reference_trace_px:
        raise ValueError('optical strip changed its original source dimensions')
    content, = tuple(read_proof(row,ContentOccupancyObservationSet) for row in lane['native_raster_content']
                     if row['lane_id']==lane['lane_id'])
    work = _replay_budget(evidence,receipt)
    edges = {edge.observation_id:edge for edge in inputs.sequence_edges}
    points = {point.transition_id:point for parent in inputs.polarity_source.measurements
              if parent.coverage.complete for point in parent.transitions}
    raw = _replay_terminals(evidence,inputs,edges,points,shape,count,work)

    def read_window(terminal):
        return raw[terminal.plan.band_id]

    walls,kernels = _replay_walls(evidence,query,shape,evidence.stock_reference,count,work,paired_terminals=True)
    removed = _terminal_wall_indexes(walls,evidence.strip_terminals,count)
    if removed is None:
        raise ValueError('optical strip changed its independent photo dividers')
    rails = optical_compartment_rail_plan(shape,evidence.width_axis,evidence.work.source_id,
        query.lane_id,evidence.donor_band_id,walls,kernels)
    if rails!=evidence.original_rail_plan:
        raise ValueError('optical strip changed the two original rail plans')
    reserve_optical_compartment_rails(rails,work)
    masks = tuple(replay_optical_signed_cuts(rgb,rails,length)
                  for rgb,length in zip(evidence.rail_rgb_medians,rails.row_counts,strict=True))
    if not connect_paired_optical_terminals(rails,masks,walls,evidence.strip_terminals,read_window,work):
        raise ValueError('original film dividers changed their connected pair of exterior rails')
    visible = paired_source_visible_span(read_window,evidence.strip_terminals)
    if visible is None or visible!=evidence.visible_source_span:
        raise ValueError('optical strip changed its protected terminal extent')
    interface = _replay_interface(evidence,inputs,edges,points,walls,removed,read_window,work)
    limits = math.ceil(visible.minimum),math.ceil(visible.maximum)
    scenes = _replay_scenes(evidence,content,query,limits,np.asarray(evidence.stock_reference.planes),work)
    touched = _terminal_witnesses(read_window,scenes,edges,removed,walls,evidence.strip_terminals,work)
    if touched is None or touched!=evidence.terminal_scene_cells:
        raise ValueError('optical strip changed its original material interface cells')
    masked = set(touched)
    witnesses = tuple((box,region,parent) for box,region,parent in scenes if (box,parent) not in masked)
    partition = observe_material_partition(shape,
        tuple((wall.first,wall.material) for index,wall in enumerate(walls) if index not in removed),
        query.trace_positions_px,tuple((box,region) for box,region,_ in witnesses),trace_guard_px=1,
        expected_photo_count=count,work_budget=work)
    if partition is None or partition.unassigned or partition!=evidence.partition or witnesses!=evidence.original_scene_cells:
        raise ValueError('optical strip changed its complete original photo ordinal map')
    with source_identity_scope(reserved_ids=edges):
        film = _replay_film_registration(evidence,inputs,edges,points,interface,read_window,work)
        faces,bands = native_film_material_bands(film)
        expected = associate_paired_optical_bands(evidence,{edge.observation_id:edge for edge in faces},
                                                 bands,evidence.direction)
        end = terminal_material_photo_edge(interface,evidence.work.source_id,query,evidence.film_reference_trace_px)
    if (film is None or end is None or len(evidence.interface_photo_edges)!=1
            or evidence.interface_photo_edges[0][0]!=interface):
        raise ValueError('optical strip lost its original film registration, terminal authority or work')
    recorded = tuple(read_proof(row,SeparatorBandObservation) for row in lane['separator_bands']
                    if row['measurement_basis']=='native_film_material')
    recorded_edges,_ = native_film_material_bands(evidence.film_registration)
    expected_names = {band.observation_id for band in expected}
    if len(expected_names)!=len(recorded):
        raise ValueError('optical strip lost a measured interior pair')
    def ordered(bands):
        return tuple(sorted(bands,key=lambda row:(row.native_material_separator_position,row.gap_interval_px.minimum)))
    assert_replayed_facts(typed_read_model((film,end,ordered(expected))),
        typed_read_model((evidence.film_registration,evidence.interface_photo_edges[0][1],ordered(recorded))),
        preserved_ids=edges,
        additional_allocated_prefixes=('boundary-edge','native-film-material-trace','native-film-separator',
                                       'native-film-shared-material','optical-source-divider','side-region'))
    protection = prepare_optical_ordinal_output_protection(evidence,
        {edge.observation_id:edge for edge in recorded_edges},recorded,work)
    if protection!=evidence.output_protection or work.index!=len(receipt.steps):
        raise ValueError('optical strip lost its original bound windows or paid work')
    return protection
