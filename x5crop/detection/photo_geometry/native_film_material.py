"""Recover film-material transitions from registered native RGB samples."""

from dataclasses import dataclass, replace
import math
from statistics import median

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view
from scipy.spatial import ConvexHull, QhullError

from ...domain import EvidenceState, FiniteInterval, ObservationId
from ...run_local_identity import run_local_id
from .broad_material_association import BroadAssociationResult, BroadAssociationState, associate_registered_broad_material
from .broad_material_transition_measurement import broad_material_trace_support_qualified, measure_broad_material_transitions
from .measurement_model import BroadMaterialTraceObservation, PhotoBoundaryCoverageReceipt, PhotoBoundaryMeasurementQuery
from .model import BoundaryAxis, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC, independent_spatial_support_count, spatial_support_region_index
from .native_compartment_work import NativeCompartmentStage
from .native_exterior_cross_support import NATIVE_CODE
from .observation_types import (
    BoundaryEdgeMeasurementBasis, BoundaryEdgeObservation, NativeSourceExteriorSupport,
    SeparatorBandMeasurementBasis, SeparatorBandObservation, SeparatorMaterialPolarity,
    SeparatorMaterialRegionObservation, SeparatorMaterialRegionState,
)
from .observations import build_sequence_edge_observations
from .profile_adapters import sequence_profile_from_regions
from .registered_measurement import _slice_trace_measurement
from .registered_transition_measurement import broad_material_trace_measurement, measure_trace, positive_mad_z
from .separator_observations import separator_interior_core_bounds
from .separator_material import classify_separator_material_region
from .sequence_edge_families import merge_sequence_edge_families
from .template_photo_support import native_sequence_projection
from .transition_tracking import track_broad_material_transition_regions


@dataclass(frozen=True, slots=True)
class NativeFilmMaterialCore:
    left_id: ObservationId
    right_id: ObservationId
    trace: int
    coordinate_range: tuple[int, int]
    transverse_median_rgb: tuple[tuple[int, int, int], ...]


@dataclass(frozen=True, slots=True)
class NativeFilmMaterialView:
    query: PhotoBoundaryMeasurementQuery
    coverage: PhotoBoundaryCoverageReceipt
    radius_px: int
    broad_material_transitions: tuple[BroadMaterialTraceObservation, ...]
    broad_material_association: BroadAssociationResult | None
    retained_polarities: tuple[int, ...]
    state: EvidenceState = EvidenceState.SUPPORTED


@dataclass(frozen=True, slots=True)
class NativeFilmMaterialReference:
    radius_px: int
    cores: tuple[NativeFilmMaterialCore, ...]
    planes: tuple[tuple[float, ...], ...]


@dataclass(frozen=True, slots=True)
class NativeFilmMaterialInteriorRead:
    trace: int
    left_id: ObservationId
    right_id: ObservationId
    coordinate_range: tuple[int, int]
    distances_mean: tuple[float, float]
    distances_texture: tuple[float, float]
    photo_flank_distances: tuple[float, float]
    compatible: bool


@dataclass(frozen=True, slots=True)
class NativeFilmMaterialPair:
    query_id: str
    left: BoundaryEdgeObservation
    right: BoundaryEdgeObservation
    observations: tuple[NativeFilmMaterialInteriorRead, ...]
    state: EvidenceState
    signed_native_gap_px: FiniteInterval
    source_exterior: bool


@dataclass(frozen=True, slots=True)
class NativeFilmMaterialSharedCore:
    group_id: ObservationId
    query_id: str
    ordered_edge_pairs: tuple[tuple[ObservationId, ObservationId], ...]
    traces: tuple[tuple[int, tuple[int, int], tuple[tuple[int, float], ...]], ...]


@dataclass(frozen=True, slots=True)
class NativeMaterialExteriorTrace:
    band_id: ObservationId
    side_increasing: bool
    exterior_trace_cuts: tuple[tuple[int, tuple[int, ...]], ...]


@dataclass(frozen=True, slots=True)
class NativeFilmMaterialRegistration:
    source_id: str
    band_id: ObservationId
    exterior: NativeSourceExteriorSupport | NativeMaterialExteriorTrace
    references: tuple[NativeFilmMaterialReference, ...]
    views: tuple[NativeFilmMaterialView, ...]
    pairs: tuple[NativeFilmMaterialPair, ...]
    shared_cores: tuple[NativeFilmMaterialSharedCore, ...]
    original_median_stripes: tuple[tuple[int, str], ...] = ()


def _strict_interior_windows(shape, band, edges, transitions, radius):
    original = frozenset(band.transition_ids)
    pair = tuple(edges.get(identity) for identity in (band.left_edge_observation_id, band.right_edge_observation_id))
    if any(edge is None for edge in pair):
        return ()
    left, right = (
        {point.trace_coordinate_px: point for identity in edge.transition_ids
         if identity in original and (point := transitions.get(str(identity))) is not None}
        for edge in pair
    )
    windows = []
    for trace in sorted(left.keys() & right.keys()):
        first, last = separator_interior_core_bounds(left[trace], right[trace])
        if not 0 <= first < last - 1 < shape[0] or not radius <= trace < shape[1] - radius:
            continue
        windows.append((left[trace].transition_id, right[trace].transition_id, trace, first, last))
    return tuple(windows)


def twice_rgb_medians(stripe, rows, step, width):
    """Exact channel medians for consecutive, equally sized uint16 cells."""
    count = step * width
    channels = stripe.reshape(rows, step, width, 3).transpose(0, 3, 1, 2)
    values = np.array(channels, copy=True, order="C").reshape(rows, 3, count)
    middle = count // 2
    if count % 2:
        values.partition(middle, axis=-1)
        medians = np.multiply(values[..., middle], 2, dtype=np.uint32)
    else:
        values.partition((middle - 1, middle), axis=-1)
        medians = np.add(values[..., middle - 1], values[..., middle], dtype=np.uint32)
    return medians.astype("<u4", copy=False)


def _sample_interior_windows(pixels, windows, radius):
    cores = []
    for left, right, trace, first, last in windows:
        values = np.median(pixels[first:last, trace-radius:trace+radius+1], axis=1)
        cores.append(NativeFilmMaterialCore(left,right,trace,
            (first,last), tuple(tuple(map(int,color)) for color in values)))
    return tuple(cores)


def _strict_interior_samples(pixels, band, edges, transitions, radius):
    return _sample_interior_windows(pixels,
        _strict_interior_windows(pixels.shape[:2], band, edges, transitions, radius), radius)


def paired_stock_color_planes(colors):
    """Build the exact measured RGB hull of a verified two-face stock sample."""
    if not len(colors):
        return ()
    if np.all(colors == colors[0]):
        axes = np.eye(3)
        # Opposite half-spaces describe a measured point without introducing
        # any additional color tolerance.
        normals = np.vstack((axes, -axes))
        offsets = np.concatenate((-colors[0], colors[0]))
        return tuple(tuple(map(float, plane)) for plane in np.column_stack((normals, offsets)))
    try:
        return tuple(tuple(map(float, row)) for row in ConvexHull(colors).equations)
    except (ValueError, QhullError):
        return ()


def _distance(rgb, planes):
    normals = planes[:, :3]
    offset = planes[:, 3] - NATIVE_CODE * np.abs(normals).sum(axis=1)
    return np.maximum(0.0, (rgb @ normals.T + offset).max(axis=-1))


def _material_trace_from_medians(median_rgb, interval, scale, planes):
    distance = _distance(median_rgb, planes)
    trace = measure_trace(np.zeros(distance.size,dtype=np.uint8),interval,scale,SPEC)
    coords = trace.coordinates
    measured = broad_material_trace_measurement(distance,np.abs(np.diff(distance)),coords,scale,SPEC,intensity_quantum=1.)
    gap = SPEC.transition_gap_px(scale)
    possible = np.flatnonzero(measured.supported & (measured.background_side != 0))
    for window_mm in (SPEC.local_window_mm,SPEC.broad_material_window_mm):
        window = math.ceil(window_mm*scale)
        if window > len(distance):
            return trace, distance, median_rgb
        if not possible.size:
            continue
        windows = sliding_window_view(median_rgb, window, axis=0)
        positions = coords[possible]
        before_idx = np.clip(positions - gap - window, 0, len(windows) - 1)
        after_idx = np.clip(positions + gap, 0, len(windows) - 1)
        needed = np.zeros(len(windows), dtype=bool)
        needed[before_idx] = needed[after_idx] = True
        # Keep the full row layout for color-plane arithmetic. Only surviving
        # cuts read these medians, so unreferenced windows need no partition.
        flank_medians = np.zeros((len(windows), median_rgb.shape[1]), dtype=np.float64)
        flank_medians[needed] = np.median(windows[needed], axis=-1, overwrite_input=True)
        flank_distances = _distance(flank_medians, planes)
        before, after = flank_distances[before_idx], flank_distances[after_idx]
        material_left = measured.background_side[possible] < 0
        possible = possible[np.where(material_left, (before == 0.0) & (after > NATIVE_CODE),
                                     (after == 0.0) & (before > NATIVE_CODE))]
    supported = np.zeros_like(measured.supported)
    supported[possible] = True
    z = positive_mad_z(np.where(supported,measured.contrast_lower_bound,0.),minimum_scale=1.)
    return replace(trace,broad_material=replace(measured,supported=supported,contrast_z=z)), distance, median_rgb


def _measure_view(trace_set, radius, original, allowed_polarities):
    query = original.query
    measured = tuple(_slice_trace_measurement(data,interval)
                     for data,interval in zip(trace_set,query.search_intervals_px,strict=True))
    raw, _ = measure_broad_material_transitions(query,measured)
    spatial_guard = radius*math.tan(math.radians(SPEC.maximum_measurable_line_angle_degrees))
    raw = tuple(replace(item,transition_id=ObservationId(run_local_id("native-film-material-trace",query.query_id,
        radius,item.trace_coordinate_px,item.localization_interval_px.minimum.hex(),item.localization_interval_px.maximum.hex(),
        item.physical_position_interval_px.minimum.hex(),item.physical_position_interval_px.maximum.hex(),item.polarity)),
        physical_position_interval_px=FiniteInterval(item.physical_position_interval_px.minimum-spatial_guard,
                                                     item.physical_position_interval_px.maximum+spatial_guard))
        for item in raw)
    association = associate_registered_broad_material(query,raw)
    return NativeFilmMaterialView(query,original.coverage,radius,raw,association,allowed_polarities)


def _present_polarities(view):
    if view.broad_material_association is None or view.broad_material_association.state != BroadAssociationState.COMPLETE:
        return frozenset()
    by_id = {p.transition_id:p.polarity for p in view.broad_material_transitions}
    return frozenset(by_id[path[0]] for path in view.broad_material_association.paths)


def _enclosed_material_reads(left, right, left_view, right_view, source_distances):
    original = tuple({item.transition_id:item for item in v.broad_material_transitions}
                     for v in (left_view,right_view))
    by_trace = tuple({p.trace_coordinate_px:p for p in (sources[identity] for identity in edge.transition_ids)}
                     for sources,edge in zip(original,(left,right),strict=True))
    traces = left_view.query.trace_positions_px
    for index, trace in enumerate(traces):
        end, start = (points.get(trace) for points in by_trace)
        if end is None or start is None:
            continue
        first, last = separator_interior_core_bounds(end,start)
        observed = tuple(source_distances[v.radius_px][index][first:last] for v in (left_view,right_view))
        if last-first<2 or any(len(samples)!=last-first for samples in observed):
            continue
        means = tuple(float(np.mean(samples)) for samples in observed)
        texture = tuple(float(np.mean(np.abs(np.diff(samples)))) for samples in observed)
        flank_distances = end.left_tone_mean, start.right_tone_mean
        compatible = all(photo-inside > max(NATIVE_CODE,variation)
                         for photo,inside,variation in zip(flank_distances,means,texture,strict=True))
        yield NativeFilmMaterialInteriorRead(trace,end.transition_id,start.transition_id,(first,last),
                                            means,texture,flank_distances,compatible)


def _native_positive_gap(left,right,trace_length):
    if left.physical_line_region is None or right.physical_line_region is None:
        return None
    across = []
    for trace in (-0.5,trace_length-0.5):
        a=left.physical_line_region.project(trace)
        b=right.physical_line_region.project(trace)
        across.append(FiniteInterval(b.minimum-a.maximum,b.maximum-a.minimum))
    gap=FiniteInterval(min(a.minimum for a in across),max(a.maximum for a in across))
    return gap if gap.minimum>0.0 else None


def _matches_material_exterior(edge, view, exterior):
    raw = {p.transition_id:p for p in view.broad_material_transitions}
    if isinstance(exterior, NativeMaterialExteriorTrace):
        positions = dict(exterior.exterior_trace_cuts)
        # A physically possible scanner-facing face cannot become an
        # independently verified internal separator.
        return all(any(raw[point].physical_position_interval_px.contains(position - .5)
                       for position in positions.get(raw[point].trace_coordinate_px, ()))
                   for point in edge.transition_ids)
    exact = {trace:position for trace,position,_ in exterior.exact_front_samples}
    return all(raw[point].trace_coordinate_px in exact
        and raw[point].physical_position_interval_px.contains(exact[raw[point].trace_coordinate_px])
        for point in edge.transition_ids)


def registered_material_view_edges(view, reference_trace_px, source_length):
    transitions = {str(p.transition_id):p for p in view.broad_material_transitions}
    scale = view.query.boundary_axis_scale_px_per_mm
    regions = track_broad_material_transition_regions((view,),reference_trace_px=reference_trace_px,
                                                      boundary_axis_scale_px_per_mm=scale)
    profile = sequence_profile_from_regions(regions,coordinate_count=source_length,transition_by_id=transitions)
    profile = merge_sequence_edge_families(profile,transitions,reference_trace_px=reference_trace_px,
                                           boundary_axis_scale_px_per_mm=scale)
    edges = build_sequence_edge_observations(profile,transitions,
        queried_trace_coordinates_px=view.query.trace_positions_px,reference_trace_px=reference_trace_px,
        boundary_axis_scale_px_per_mm=scale,measurement_basis=BoundaryEdgeMeasurementBasis.BROAD_MATERIAL_TRACE)
    return tuple(edge for edge in edges if edge.polarity in view.retained_polarities and edge.qualified_anchor_roles)


def _registered_material_pairs(views, source_distances, reference_trace_px, source_length,trace_length,exterior):
    by_query = {}
    for view in views:
        by_query.setdefault(view.query.query_id,[]).extend(
            (edge,view) for edge in registered_material_view_edges(view, reference_trace_px, source_length))
    comparisons = []
    for query_id, edges in by_query.items():
        for left,left_view in edges:
            if left.polarity!=-1:
                continue
            for right,right_view in edges:
                if right.polarity!=1:
                    continue
                gap=_native_positive_gap(left,right,trace_length)
                if gap is None:
                    continue
                reads = tuple(_enclosed_material_reads(left,right,left_view,right_view,source_distances))
                state = (EvidenceState.SUPPORTED if broad_material_trace_support_qualified(
                    left_view.query.trace_positions_px,tuple(p.trace for p in reads if p.compatible))
                    else EvidenceState.UNAVAILABLE)
                exterior_edge,exterior_view=(right,right_view) if exterior.side_increasing else (left,left_view)
                source_exterior=_matches_material_exterior(exterior_edge,exterior_view,exterior)
                comparisons.append(NativeFilmMaterialPair(query_id,left,right,reads,state,gap,source_exterior))
    return tuple(comparisons)


def _shared_material_cores(pairs,views,references,source_medians):
    groups={}
    query_by_id={view.query.query_id:view.query for view in views}
    for pair in pairs:
        if pair.state==EvidenceState.SUPPORTED:
            groups.setdefault(pair.query_id,[]).append(pair)
    cores=[]
    for query_id,members in groups.items():
        if len(members)<2:
            continue
        ends={p.left.observation_id:p.left for p in members}
        starts={p.right.observation_id:p.right for p in members}
        if not ends.keys().isdisjoint(starts):
            continue
        query=query_by_id[query_id]
        radii={view.radius_px for view in views if view.query.query_id==query_id}
        planes={ref.radius_px:np.array(ref.planes) for ref in references if ref.radius_px in radii}
        windows=tuple(math.ceil(w*query.boundary_axis_scale_px_per_mm.maximum)
                      for w in (SPEC.local_window_mm,SPEC.broad_material_window_mm))
        readings=[]
        for index,trace in enumerate(query.trace_positions_px):
            point=FiniteInterval.exact(trace)

            def location(edge):
                return native_sequence_projection(edge.effective_full_position_interval_px,edge.full_direction_interval_degrees,
                    edge.reference_trace_px,edge.physical_line_region,point)

            first=math.floor(max(location(edge).maximum for edge in ends.values()))+1
            last=math.ceil(min(location(edge).minimum for edge in starts.values()))
            if last-first<windows[-1] or first<0 or last>len(source_medians[min(radii)][index]):
                break
            by_radius=[]
            for radius,hull in planes.items():
                values=source_medians[radius][index][first:last]
                bound=max(float(np.max(_distance(
                    np.median(sliding_window_view(values,window,axis=0),axis=-1),hull))) for window in windows)
                by_radius.append((radius,bound))
            readings.append((trace,(first,last),tuple(by_radius)))
        supported=tuple(t for t,_,parts in readings if all(bound<=NATIVE_CODE for _,bound in parts))
        if len(readings)!=len(query.trace_positions_px) or not broad_material_trace_support_qualified(query.trace_positions_px,supported):
            continue
        edge_pairs=tuple(sorted({(p.left.observation_id,p.right.observation_id) for p in members}))
        group_id=ObservationId(run_local_id("native-film-shared-material",query_id,edge_pairs))
        cores.append(NativeFilmMaterialSharedCore(group_id,query_id,edge_pairs,tuple(readings)))
    return tuple(cores)


def observe_native_film_material(field, baseline, sequence_windows, bands, observations,
                                 transitions, outer_materials, *, reference_trace_px, work_budget,
                                 directed_terminal=None):
    """Use only measured exterior material, the original detector queries, and native pixels."""
    anchored = tuple(item for item in outer_materials if item.native_source_exterior is not None)
    if directed_terminal is None:
        if len(anchored) != 1:
            return None
        (anchor,) = anchored
        (band_id,) = anchor.supporting_band_observation_ids
        exterior = anchor.native_source_exterior
    else:
        band_id = directed_terminal.band_id
        exterior = directed_terminal
    band = next((b for b in bands if b.observation_id == band_id),None)
    if band is None:
        return None
    query = baseline.query
    pixels = (field.source_rgb if query.boundary_axis == BoundaryAxis.Y else field.source_rgb.transpose(1,0,2))
    narrow, wide = film_material_radii(query)
    traces = query.trace_positions_px
    normal_length = pixels.shape[0]
    if not traces or narrow < 1 or wide < narrow or traces[0] < wide or traces[-1] + wide >= pixels.shape[1]:
        return None
    by_id = {edge.observation_id:edge for edge in observations}
    def prepare(radius, view_count):
        return prepare_film_material_stripes(query, pixels.shape[:2], band, by_id, transitions, radius, wide,
            view_count, work_budget, read_cores=lambda windows: _sample_interior_windows(pixels, windows, radius),
            read_medians=lambda: (np.median(pixels[:,trace-radius:trace+radius+1],axis=1) for trace in traces))

    return register_film_material_stripes(field.source_id, band_id, exterior, query, sequence_windows,
        reference_trace_px, normal_length, pixels.shape[1], prepare, capture=directed_terminal is not None)


def film_material_radii(query):
    trace_scale = query.trace_axis_scale_px_per_mm.maximum
    return ((SPEC.local_window_px(trace_scale)-1)//2,
            (math.ceil(SPEC.broad_material_window_mm*trace_scale)-1)//2)


def prepare_film_material_stripes(query, shape, band, edges, transitions, radius, wide, view_count, work,
                                 *, read_cores, read_medians):
    traces = query.trace_positions_px
    scale = query.boundary_axis_scale_px_per_mm.maximum
    windows = SPEC.local_window_px(scale), SPEC.broad_material_window_px(scale)
    native_windows = _strict_interior_windows(shape, band, edges, transitions, radius)
    if independent_spatial_support_count(traces, tuple(item[2] for item in native_windows)) != 3:
        return None
    reference_rows = sum(last - first for _, _, _, first, last in native_windows)
    if not 4 <= reference_rows <= 4 * (2 * wide + 1) * len(traces):
        return None
    reference_bytes = 4096 + 1024 * reference_rows
    if not work.reserve(NativeCompartmentStage.FILM_REFERENCE,
            24 * (2 * radius + 1) * reference_rows + 64 * reference_rows**2,
            reference_bytes + 64 * (2 * radius + 1) * reference_rows, retain=reference_bytes):
        return None
    cores = read_cores(native_windows)
    rgb = np.array([value for core in cores for value in core.transverse_median_rgb], dtype=np.float64)
    try:
        planes = ConvexHull(rgb).equations
    except (ValueError, QhullError):
        return None
    normal_length = shape[0]
    stripe_values = 3 * (2 * radius + 1 + sum(windows))
    trace_sites = len(traces) * normal_length
    visits = trace_sites * (8 * stripe_values + 3 * (16 * len(planes) + 24) + 192 + 64 * view_count)
    retained = 8192 + 4096 * len(traces) * view_count + 32 * trace_sites
    scratch = normal_length * (512 * len(traces) + 64 * (stripe_values + len(planes)))
    if not work.reserve(NativeCompartmentStage.FILM_MATERIAL, visits, scratch + retained, retain=retained):
        return None
    measured = tuple(_material_trace_from_medians(median_rgb,interval,scale,planes)
                     for median_rgb,interval in zip(read_medians(),query.search_intervals_px,strict=True))
    reference = NativeFilmMaterialReference(radius,cores,tuple(tuple(map(float,row)) for row in planes))
    trace_data,distances,medians = zip(*measured,strict=True)
    return reference,trace_data,distances,medians


def register_film_material_stripes(source_id, band_id, exterior, query, sequence_windows,
                                   reference_trace_px, normal_length, trace_length, prepare, *, capture):
    traces = query.trace_positions_px
    narrow, wide = film_material_radii(query)

    prepared = prepare(narrow, sum(item.coverage.complete for item in sequence_windows))
    if prepared is None:
        return None
    reference,measured,distances,medians = prepared
    views = tuple(_measure_view(measured,narrow,item,(-1,1)) for item in sequence_windows if item.coverage.complete)
    references = (reference,)
    source_distances = {narrow:distances}
    source_medians = {narrow:medians}
    del prepared, measured
    supplement = []
    for view,original in zip(views,(item for item in sequence_windows if item.coverage.complete),strict=True):
        polarities = _present_polarities(view)
        if len(polarities)!=1:
            continue
        (present,) = polarities
        traces_from_other_side = tuple(raw.trace_coordinate_px for raw in view.broad_material_transitions
                                       if raw.polarity==-present)
        if independent_spatial_support_count(traces,traces_from_other_side)>=2:
            supplement.append((original,-present))
    if supplement and wide>narrow:
        added = prepare(wide, len(supplement))
        if added is not None:
            reference,wide_traces,distances,medians = added
            references += (reference,)
            views += tuple(_measure_view(wide_traces,wide,original,(polarity,)) for original,polarity in supplement)
            source_distances[wide] = distances
            source_medians[wide] = medians
    pairs = _registered_material_pairs(views,source_distances,reference_trace_px,normal_length,trace_length, exterior)
    shared = _shared_material_cores(pairs,views,references,source_medians)
    captured = tuple((radius,np.asarray(samples,dtype='<u2').tobytes().hex())
                     for radius,samples in source_medians.items()) if capture else ()
    return NativeFilmMaterialRegistration(source_id,band_id,exterior,references,views,pairs,shared,captured)


def native_film_material_bands(registration):
    """Make photographed-strip material alternatives from complete native evidence."""
    if registration is None:
        return (), ()
    edges = {}
    bands = []
    queries = {view.query.query_id:view.query for view in registration.views}
    group_by_edges = {edge_ids:core for core in registration.shared_cores for edge_ids in core.ordered_edge_pairs}
    for pair in registration.pairs:
        if pair.state != EvidenceState.SUPPORTED or pair.source_exterior:
            continue
        left, right = pair.left,pair.right
        traces = queries[pair.query_id].trace_positions_px
        def regular_readings():
            for obs in pair.observations:
                contrast = min(flank-measured for flank,measured in zip(
                    obs.photo_flank_distances,obs.distances_mean,strict=True))
                yield obs.trace,contrast,max(obs.distances_texture)

        def classify(samples):
            grouped = {i:[] for i in range(3)}
            for trace,contrast,texture in samples:
                grouped[spatial_support_region_index(traces,trace)].append((contrast/NATIVE_CODE,texture/NATIVE_CODE))
            if not all(grouped.values()) or not broad_material_trace_support_qualified(traces,tuple(t for t,_,_ in samples)):
                return (), ()
            regions=[]
            for region, readings in grouped.items():
                contrast,texture=zip(*readings,strict=True)
                contrast_interval=FiniteInterval(min(contrast),max(contrast))
                texture_interval=FiniteInterval(min(texture),max(texture))
                state=classify_separator_material_region(contrast_interval,texture_interval)
                if state!=SeparatorMaterialRegionState.SUPPORTED:
                    return (), ()
                regions.append(SeparatorMaterialRegionObservation(region,len(readings),contrast_interval,texture_interval,state))
            return tuple(regions),tuple(reading for group in grouped.values() for reading in group)

        regions,readings=classify(tuple(regular_readings()))
        shared = group_by_edges.get((left.observation_id,right.observation_id))
        used_shared = False
        if not regions and shared is not None:
            core_bounds={t:max(upper for _,upper in readings) for t,_,readings in shared.traces}
            samples=tuple((obs.trace,min(obs.photo_flank_distances)-core_bounds[obs.trace],core_bounds[obs.trace])
                for obs in pair.observations if obs.compatible and core_bounds[obs.trace]<=NATIVE_CODE)
            regions,readings=classify(samples)
            used_shared=bool(regions)
        if not regions:
            continue
        gap=FiniteInterval(right.fit_position_interval_px.minimum-left.fit_position_interval_px.maximum,
                           right.fit_position_interval_px.maximum-left.fit_position_interval_px.minimum)
        if gap.minimum<=0:
            continue
        contrast,texture=zip(*readings,strict=True)
        identity=ObservationId(run_local_id("native-film-separator",left.observation_id,right.observation_id,pair.query_id))
        band=SeparatorBandObservation(identity,left.observation_id,right.observation_id,left.run_id,right.run_id,
            SeparatorBandMeasurementBasis.NATIVE_FILM_MATERIAL,SeparatorMaterialPolarity.DARK,gap,
            tuple(sorted({p for read in pair.observations for p in (read.left_id,read.right_id)})),
            len(regions),min(left.continuous_support_fraction,right.continuous_support_fraction),
            median(contrast),FiniteInterval(min(contrast),max(contrast)),
            median(texture),FiniteInterval(min(texture),max(texture)),tuple(regions),
            native_film_material_group_id=None if shared is None else shared.group_id,
            native_film_material_shared_core_used=used_shared)
        bands.append(band)
        for item in (left,right):
            edges.setdefault(item.observation_id,replace(item,measurement_basis=BoundaryEdgeMeasurementBasis.NATIVE_FILM_MATERIAL))
    return tuple(edges.values()),tuple(bands)
