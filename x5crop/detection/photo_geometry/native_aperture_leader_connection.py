"""Connect a registered film leader and its scene through bounded original RGB."""

from dataclasses import dataclass
from hashlib import sha256
import math

import numpy as np
from scipy.ndimage import label

from ...domain import Box, FiniteInterval, ObservationId
from ..evidence.content_occupancy_model import CONTENT_OCCUPANCY_MEASUREMENT_SPEC as CONTENT
from .model import (
    BoundaryAxis, BoundaryEvidenceState, BoundaryRole,
    PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC, SPATIAL_SUPPORT_REGION_COUNT, spatial_support_region_index,
)
from .native_aperture_terminals import NativeTerminalSceneWitness, TerminalReadPlan
from .native_compartment_work import NativeCompartmentStage
from .native_exterior_cross_support import NATIVE_CODE, _signed_flank_contrast
from .native_film_material import _distance
from .native_photo_material_membership import _pack
from .native_source_material_reference import _measure_reference_front
from .observation_types import BoundaryEdgeMeasurementBasis, SeparatorMaterialPolarity
from .template_photo_support import native_sequence_projection


_ARITHMETIC_GUARD = 1.e-7
_DIRECT_BASES = (
    BoundaryEdgeMeasurementBasis.DIRECT_TRACE, BoundaryEdgeMeasurementBasis.DIRECT_WITH_AGGREGATE,
)


@dataclass(frozen=True, slots=True)
class NativeLeaderFaceRead:
    trace: int
    exterior_last: int
    outer_peak_id: ObservationId
    aperture_peak_id: ObservationId
    outer_query_id: str
    aperture_query_id: str
    aperture_position_px: FiniteInterval
    outer_response_rows: tuple[int, ...]
    aperture_response_rows: tuple[int, ...]
    stock_rows: tuple[int, int]
    outer_profile_rgb: tuple[tuple[int, int, int], ...]
    aperture_profile_rgb: tuple[tuple[int, int, int], ...]


@dataclass(frozen=True, slots=True)
class NativeLeaderStockFaceLink:
    trace: int
    from_exterior_face: bool
    native_response_row: int
    stock_component_pixel: tuple[int, int]


@dataclass(frozen=True, slots=True)
class CapturedNativeComponent:
    bounds: Box
    mask: str
    mask_sha256: str
    ray_anchors: tuple[tuple[int, int], ...]
    original_scene_witnesses: tuple[NativeTerminalSceneWitness, ...] = ()


@dataclass(frozen=True, slots=True)
class NativeLeadingApertureConnection:
    source_id: str
    query_id: str
    leader_band_id: ObservationId
    donor_band_id: ObservationId
    divider_material_id: ObservationId
    exterior_reference: tuple[tuple[int, int, int], tuple[int, int, int]]
    exterior_read_interval: tuple[int, int]
    rail_width: int
    faces: tuple[NativeLeaderFaceRead, ...]
    stock_color: tuple[int, int, int]
    stock_low: tuple[int, int, int]
    stock_high: tuple[int, int, int]
    stock_column_bounds: tuple[tuple[int, int], ...]
    stock: CapturedNativeComponent
    stock_face_links: tuple[NativeLeaderStockFaceLink, ...]
    scene_plane_indices: tuple[int, ...]
    scene: CapturedNativeComponent
    leader_cell_median_rgb: tuple[tuple[float, float, float], ...]


@dataclass(frozen=True, slots=True)
class NativeLeaderExterior:
    source_id: str
    query_id: str
    side_increasing: bool
    rgb_minimum: tuple[int, int, int]
    rgb_maximum: tuple[int, int, int]
    normal_read_interval: tuple[int, int]
    trace_rail_depth: int
    original_exterior_rows: tuple[tuple[int, int], ...]


@dataclass(frozen=True, slots=True)
class NativeLeadingRasterTerminal:
    observation_id: ObservationId
    proof: NativeLeadingApertureConnection

    @property
    def role(self):
        return BoundaryRole.START

    @property
    def exterior(self):
        low, high = self.proof.exterior_reference
        return NativeLeaderExterior(
            self.proof.source_id, self.proof.query_id, False, low, high, self.proof.exterior_read_interval,
            self.proof.rail_width, tuple((face.trace, face.exterior_last) for face in self.proof.faces),
        )

    @property
    def scene_witnesses(self):
        return self.proof.scene.original_scene_witnesses

    @property
    def aperture_inner_limit(self):
        return max(face.aperture_position_px.maximum for face in self.proof.faces)


def registered_leading_band(query, bands, edges, raw, polarity_source, *, maximum_material_gap):
    """Find an original long band capable of touching the low-side raster."""
    depth = 24 * max(CONTENT.internal_subcells_per_axis,
                     math.floor(query.boundary_axis_scale_px_per_mm.minimum * CONTENT.cell_extent_mm))
    eligible = []
    for band in bands:
        if band.gap_interval_px.minimum <= maximum_material_gap:
            continue
        original = _original_faces(query, band, edges, raw, polarity_source)
        if original is not None and all(
                row.physical_position_interval_px.maximum < depth - 1 for row in original[0][1]):
            eligible.append(band)
    return eligible[0] if len(eligible) == 1 else None


def _original_faces(query, band, edges, raw, polarity_source):
    if (polarity_source is None or polarity_source.normalization_baseline is None
            or polarity_source.normalization_baseline.query != query
            or band.evidence_state != BoundaryEvidenceState.SUPPORT
            or band.material_polarity != SeparatorMaterialPolarity.DARK
            or band.material_support_region_count != SPATIAL_SUPPORT_REGION_COUNT):
        return None
    # The normalization baseline owns the lattice, whereas a direct peak can
    # belong to a separate registered anchor-window read on that lattice.
    parents = {point.transition_id: point
               for measurement in polarity_source.measurements
               if (measurement.query.lane_id, measurement.query.boundary_axis,
                   measurement.query.trace_positions_px, measurement.query.trace_axis_scale_px_per_mm) ==
                  (query.lane_id, query.boundary_axis, query.trace_positions_px, query.trace_axis_scale_px_per_mm)
               for point in measurement.transitions}
    result = []
    for identity, role in ((band.left_edge_observation_id, BoundaryRole.END),
                           (band.right_edge_observation_id, BoundaryRole.START)):
        edge = edges.get(identity)
        if (edge is None or role not in edge.qualified_anchor_roles or edge.measurement_basis not in _DIRECT_BASES
                or edge.full_direction_interval_degrees is None or edge.physical_line_region is None
                or not set(edge.transition_ids).issubset(band.transition_ids)):
            return None
        points = tuple(raw.get(key) for key in edge.transition_ids)
        if any(point is None or parents.get(point.transition_id) != point for point in points):
            return None
        points = tuple(sorted(points, key=lambda point: point.trace_coordinate_px))
        if tuple(point.trace_coordinate_px for point in points) != query.trace_positions_px:
            return None
        result.append((edge, points))
    return tuple(result)


def _project_read(edge, trace):
    return native_sequence_projection(
        edge.effective_full_position_interval_px,
        edge.full_direction_interval_degrees, edge.reference_trace_px,
        edge.physical_line_region, FiniteInterval.exact(trace),
    )


def _cube(planes, reference):
    """Keep only colors that satisfy every relaxed native stock support plane."""
    samples = np.array([code for core in reference.cores for code in core.transverse_median_rgb])
    median = np.median(samples, axis=0)
    center = samples[np.argmin(np.abs(samples-median).sum(axis=1))]
    normals = planes[:, :3]
    norms = np.abs(normals).sum(axis=1)
    bound = planes[:, 3] - NATIVE_CODE * norms
    radius = min((-(normals @ center + bound) - _ARITHMETIC_GUARD) / norms)
    if radius < 0:
        return None
    low = np.maximum(0, np.ceil(center-radius)).astype(np.uint16)
    high = np.minimum(65535, np.floor(center+radius)).astype(np.uint16)
    return center, low, high


def _scene_planes(planes):
    # Each positive excursion is already a complete native non-stock proof.
    # Use opposite axis normals plus the ordinary luminance direction to
    # cover chromatic and brightness departures without rescanning all planes.
    normals = planes[:, :3]
    directions = (np.array((.2126,.7152,.0722)), *np.eye(3), *(-np.eye(3)))
    unit = normals / np.linalg.norm(normals, axis=1)[:, None]
    return tuple(dict.fromkeys(int(np.argmax(unit @ direction)) for direction in directions))


def _profile_response_rows(profile, start, stop, planes, *, local, broad, gap, into_leader):
    first = start - broad
    stock = _distance(profile, planes) <= 0
    responses = tuple(_signed_flank_contrast(profile[:, None], kernel)[:,0]
                      for kernel in (local,broad))
    matching = []
    for row in range(start,stop):
        offset = row-first
        before = stock[offset-local:offset-gap]
        after = stock[offset+gap:offset+local]
        if into_leader:
            tones_match = not before.any()
        else:
            tones_match = before.all() and not after.any()
        if tones_match and all(np.all((response[offset-kernel] if into_leader else -response[offset-kernel]) > NATIVE_CODE)
                                for kernel,response in zip((local,broad),responses,strict=True)):
            matching.append(row)
    return tuple(matching)


def _response_rows(pixels, point, trace, radius, planes, *, local, broad, gap, into_leader):
    interval = point.physical_position_interval_px
    start, stop = math.ceil(interval.minimum), math.floor(interval.maximum) + 1
    first, past = start - broad, stop + broad
    if not 0 <= first < start < stop < past <= pixels.shape[0]:
        return (), ()
    profile = np.median(pixels[first:past, trace-radius:trace+radius+1], axis=1)
    rows = _profile_response_rows(profile, start, stop, planes, local=local, broad=broad, gap=gap,
                                  into_leader=into_leader)
    return rows, tuple(tuple(map(int, color)) for color in profile)


def _occupied_cells(occupancy, query, bounds):
    result = []
    for item in occupancy.observations:
        for original in item.source_cells:
            box = original if query.boundary_axis == BoundaryAxis.Y else Box(
                original.top,original.left,original.bottom,original.right)
            if (bounds.left <= box.left < box.right <= bounds.right
                    and bounds.top <= box.top < box.bottom <= bounds.bottom):
                region = spatial_support_region_index(query.trace_positions_px, (box.left+box.right-1)/2)
                result.append(NativeTerminalSceneWitness(item.observation_id,box,region))
    return tuple(result)


def _capture(bounds, mask, anchors, witnesses=()):
    encoded = _pack(mask)
    return CapturedNativeComponent(bounds,encoded,sha256(bytes.fromhex(encoded)).hexdigest(),anchors,witnesses)


def _stock_connections(mask, bounds, faces, *, radius, gap, broad):
    components, _ = label(mask)
    attachment = []
    for face in faces:
        left = face.trace - radius - bounds.left
        right = face.trace + radius + 1 - bounds.left
        for row in (face.stock_rows[0],face.stock_rows[1]-1):
            attachment.append((row,left,right))
    candidates = set.intersection(*(
        set(components[row-bounds.top,left:right]) - {0} for row,left,right in attachment
    ))
    if len(candidates) != 1:
        return None
    identity, = candidates
    ray_anchors = tuple(
        (bounds.left + left + int(np.flatnonzero(components[row-bounds.top,left:right] == identity)[0]),row)
        for row,left,right in attachment
    )
    links = []
    for face in faces:
        left = face.trace - radius - bounds.left
        right = face.trace + radius + 1 - bounds.left
        for facing_exterior, rows, direction in (
                (True,face.outer_response_rows,1),(False,face.aperture_response_rows,-1)):
            for row in rows:
                first,past = sorted((row+direction*gap,row+direction*broad))
                first,past = max(bounds.top,first),min(bounds.bottom,past)
                hits = np.argwhere(components[first-bounds.top:past-bounds.top,left:right] == identity)
                if hits.size:
                    y,x = map(int,hits[0])
                    links.append(NativeLeaderStockFaceLink(
                        face.trace,facing_exterior,row,(x+left+bounds.left,y+first)))
                    break
            else:
                return None
    return ray_anchors, tuple(links)


def _scene_connections(mask, bounds, faces, cells, *, gap, local):
    components, _ = label(mask)
    support = []
    for face in faces:
        x = face.trace-bounds.left
        rows = tuple(sorted({row for position in face.aperture_response_rows
                             for row in range(position+gap,position+local)}))
        support.append({int(components[row-bounds.top,x]) for row in rows} - {0})
    identities = set.intersection(*support)
    accepted = []
    for identity in sorted(identities):
        retained = {}
        for witness in cells:
            box = witness.box
            scores = components[box.top-bounds.top:box.bottom-bounds.top,box.left-bounds.left:box.right-bounds.left]
            if np.all(scores == identity):
                key = (box.top,box.bottom,box.left,box.right,str(witness.content_observation_id))
                prior = retained.get(witness.spatial_region)
                if prior is None or key < prior[0]:
                    retained[witness.spatial_region] = key,witness
        if len(retained) != SPATIAL_SUPPORT_REGION_COUNT:
            continue
        anchors = tuple((face.trace,min(
            row for position in face.aperture_response_rows for row in range(position+gap,position+local)
            if components[row-bounds.top,face.trace-bounds.left] == identity
        )) for face in faces)
        accepted.append((anchors,tuple(retained[region][1] for region in range(SPATIAL_SUPPORT_REGION_COUNT))))
    return accepted[0] if len(accepted) == 1 else None


def measure_native_leading_connection(
    pixels, *, source_id, query, leader_band, donor_band, reference, divider, edges, raw, polarity_source, content,
    work_budget,
):
    """Measure a low-side film leader. Nothing here grants crop or role authority."""
    original = _original_faces(query, leader_band, edges, raw, polarity_source)
    if (original is None or pixels.ndim != 3 or pixels.shape[2] != 3 or pixels.dtype != np.uint16
            or source_id != work_budget.source_id or content.lane_id != query.lane_id
            or tuple(join.side_increasing for join in divider.joins) != (False,True)
            or not reference.cores or not {identity for core in reference.cores for identity in (
                core.left_id,core.right_id)}.issubset(donor_band.transition_ids)):
        return None
    (outer_edge, outer), (aperture_edge, aperture) = original
    normal, transverse = pixels.shape[:2]
    traces = query.trace_positions_px
    scale = query.boundary_axis_scale_px_per_mm.maximum
    transverse_scale = query.trace_axis_scale_px_per_mm.maximum
    local, broad, gap = SPEC.local_window_px(scale),SPEC.broad_material_window_px(scale),SPEC.transition_gap_px(scale)
    radius = (SPEC.broad_material_window_px(transverse_scale)-1)//2
    depth = 24*max(CONTENT.internal_subcells_per_axis,math.floor(
        query.boundary_axis_scale_px_per_mm.minimum*CONTENT.cell_extent_mm))
    rail = max(CONTENT.internal_subcells_per_axis,math.floor(
        query.trace_axis_scale_px_per_mm.minimum*CONTENT.cell_extent_mm))
    if not (0 < rail <= traces[0]-radius
            and traces[-1]+radius < transverse-rail and depth < divider.read_interval[0] < normal
            and all(point.physical_position_interval_px.maximum < depth-1 for point in outer)):
        return None
    sites = depth*transverse
    if not work_budget.reserve(NativeCompartmentStage.SOURCE_EXTERIOR,96*sites,96*sites+8192,retain=8192):
        return None
    exterior = _measure_reference_front(pixels,TerminalReadPlan(False,(0,depth),rail))
    if exterior is None:
        return None
    exterior_low, exterior_high, front = exterior
    if any(any(low > original_high + NATIVE_CODE or original_low > high + NATIVE_CODE
               for low,high,original_low,original_high in zip(
                   join.exterior_rgb_minimum,join.exterior_rgb_maximum,exterior_low,exterior_high,strict=True))
           for join in divider.joins):
        return None

    planes = np.asarray(reference.planes)
    color_rows = sum(len(core.transverse_median_rgb) for core in reference.cores)
    left, right = traces[0]-radius,traces[-1]+radius+1
    vertices = len(outer_edge.physical_line_region.vertices)+len(aperture_edge.physical_line_region.vertices)
    profile_rows = sum(2*broad+1+math.ceil(point.physical_position_interval_px.width) for point in (*outer,*aperture))
    profile_retained = 65536 + 192 * profile_rows
    if not work_budget.reserve(
            NativeCompartmentStage.LEADING_MATERIAL,
            128*color_rows+32*(right-left)*(vertices+1)+profile_rows*(16+128*(2*radius+1)+32*len(planes)),
            profile_retained+128*color_rows+64*(right-left)+64*profile_rows*(2*radius+1+len(planes)),
            retain=profile_retained):
        return None
    luminance_cube = _cube(planes,reference)
    if luminance_cube is None:
        return None
    representative, stock_low, stock_high = luminance_cube
    faces = []
    for trace, exterior_point, scene_point in zip(traces,outer,aperture,strict=True):
        outer_rows, outer_profile = _response_rows(pixels, exterior_point, trace, radius, planes,
            local=local, broad=broad, gap=gap, into_leader=True)
        aperture_rows, aperture_profile = _response_rows(pixels, scene_point, trace, radius, planes,
            local=local, broad=broad, gap=gap, into_leader=False)
        outer_last = int(front[trace])
        stock = (math.ceil(exterior_point.physical_position_interval_px.maximum)+broad+gap,
                 math.floor(scene_point.physical_position_interval_px.minimum)-broad-gap)
        if (not 0 < outer_last < depth-1 or not outer_rows or not aperture_rows
                or not stock[0] < stock[1]
                or not any(abs((outer_last+.5)-row) <= broad for row in outer_rows)):
            return None
        faces.append(NativeLeaderFaceRead(
            trace,outer_last,exterior_point.transition_id,scene_point.transition_id,
            exterior_point.query_id,scene_point.query_id,scene_point.physical_position_interval_px,
            outer_rows,aperture_rows,stock,outer_profile,aperture_profile,
        ))

    column_bounds = tuple((math.ceil(_project_read(outer_edge,x).maximum)+1,
                           math.floor(_project_read(aperture_edge,x).minimum)-1) for x in range(left,right))
    start = min(begin for begin,_ in column_bounds)
    stop = max(end for _,end in column_bounds)
    if not 0 <= start < stop <= normal:
        return None
    stock_bounds = Box(left,start,right,stop)
    stock_sites = stock_bounds.width*stock_bounds.height
    if not work_budget.reserve(NativeCompartmentStage.LEADING_MATERIAL,40*stock_sites+64*content.occupied_cell_count,
                               24*stock_sites+384*content.occupied_cell_count,retain=(stock_sites+3)//4+8192):
        return None
    stock_pixels = pixels[start:stop,left:right]
    stock_mask = np.ones(stock_pixels.shape[:2],dtype=bool)
    for channel in range(3):
        stock_mask &= ((stock_pixels[:,:,channel] >= stock_low[channel])
                       & (stock_pixels[:,:,channel] <= stock_high[channel]))
    for column,(begin,end) in enumerate(column_bounds):
        stock_mask[:max(0,begin-start),column] = False
        stock_mask[max(0,end-start):,column] = False
    connection = _stock_connections(stock_mask,stock_bounds,faces,radius=radius,gap=gap,broad=broad)
    if connection is None:
        return None
    stock_anchors, stock_links = connection
    stock_capture = _capture(stock_bounds,stock_mask,stock_anchors)
    del stock_mask

    # Existing independently measured occupancy cannot be explained away by
    # a blank leader when it lands wholly in the guarded native dark strip.
    leader_cells = tuple(cell for cell in _occupied_cells(content,query,stock_bounds) if all(
        start_y <= cell.box.top < cell.box.bottom <= stop_y
        for start_y,stop_y in column_bounds[cell.box.left-left:cell.box.right-left]
    ))
    occupancy_sites = sum(cell.box.width*cell.box.height for cell in leader_cells)
    cell_retained = 4096 + 192 * len(leader_cells)
    if not work_budget.reserve(NativeCompartmentStage.LEADING_MATERIAL,
            96*occupancy_sites+(16+32*len(planes))*len(leader_cells),
            128*max((cell.box.width*cell.box.height for cell in leader_cells),default=1)+cell_retained,
            retain=cell_retained):
        return None
    leader_colors = []
    for cell in leader_cells:
        box = cell.box
        color = np.median(pixels[box.top:box.bottom,box.left:box.right].reshape(-1,3),axis=0)
        if _distance(color,planes) > 0:
            return None
        leader_colors.append(tuple(map(float, color)))

    photo_begin = math.floor(min(point.physical_position_interval_px.minimum for point in aperture))
    guarded = math.ceil(max(point.physical_position_interval_px.maximum for point in aperture))
    photo_limit = divider.read_interval[0]
    if not photo_begin < guarded < photo_limit:
        return None
    complete_cells = _occupied_cells(content,query,Box(traces[0],guarded,traces[-1]+1,photo_limit))
    reached = tuple(min((cell.box.bottom for cell in complete_cells if cell.spatial_region == region),default=None)
                    for region in range(SPATIAL_SUPPORT_REGION_COUNT))
    if any(row is None for row in reached):
        return None
    photo_stop = max(max(reached),max(face.aperture_response_rows[-1]+local for face in faces))
    if photo_stop > photo_limit:
        return None
    scene_bounds = Box(traces[0],photo_begin,traces[-1]+1,photo_stop)
    scene_cells = tuple(cell for cell in complete_cells if cell.box.bottom <= photo_stop)
    facets = _scene_planes(planes)
    scene_sites = scene_bounds.width*scene_bounds.height
    group_rows = min(32,scene_bounds.height)
    if not work_budget.reserve(
            NativeCompartmentStage.APERTURE_SCENES, (64+16*len(facets))*scene_sites+128*content.occupied_cell_count,
            24*scene_sites+32*scene_bounds.width*group_rows*(len(facets)+8)+4096,retain=(scene_sites+3)//4+8192):
        return None
    scene_rgb = pixels[photo_begin:photo_stop,traces[0]:traces[-1]+1]
    seen = np.zeros(scene_rgb.shape[:2],dtype=bool)
    lower = np.asarray(exterior_low,dtype=int)-NATIVE_CODE
    upper = np.asarray(exterior_high,dtype=int)+NATIVE_CODE
    test = planes[list(facets)]
    vectors = test[:,:3]
    offsets = test[:,3]-NATIVE_CODE*np.abs(vectors).sum(axis=1)
    for first in range(0,scene_rgb.shape[0],group_rows):
        read = scene_rgb[first:first+group_rows]
        qualifies = ((read @ vectors.T + offsets) > _ARITHMETIC_GUARD).any(axis=2)
        distinct = ((read < lower) | (read > upper)).any(axis=2)
        seen[first:first+len(read)] = qualifies & distinct
    scene = _scene_connections(seen,scene_bounds,faces,scene_cells,gap=gap,local=local)
    if scene is None:
        return None
    anchors, witnesses = scene
    return NativeLeadingApertureConnection(
        source_id,query.query_id,leader_band.observation_id,donor_band.observation_id,divider.material_id,
        (exterior_low,exterior_high),(0,depth),rail,tuple(faces),tuple(map(int,representative)),
        tuple(map(int,stock_low)),tuple(map(int,stock_high)),column_bounds,
        stock_capture,stock_links,facets,_capture(scene_bounds,seen,anchors,witnesses),tuple(leader_colors),
    )
