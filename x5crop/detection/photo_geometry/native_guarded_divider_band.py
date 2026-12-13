"""Close the two original photo faces of the measured stock donor."""

from dataclasses import dataclass, replace

from ...domain import ObservationId
from .model import BoundaryRole, SPATIAL_SUPPORT_REGION_COUNT
from .native_compartment_work import NativeCompartmentStage
from .native_guarded_divider_width import _registered_face, guarded_wall_id
from .native_material_direct_rails import extend_measured_material_at_traces
from .native_material_face_connection import NativeMaterialFaceConnection, observe_native_material_face_connection


@dataclass(frozen=True, slots=True)
class GuardedStockBandRead:
    band_id: ObservationId
    stock_wall_index: int
    material_id: ObservationId
    original_faces: tuple[NativeMaterialFaceConnection | None, NativeMaterialFaceConnection | None]


def plan_guarded_stock_band(query, template, guards, walls, donor, edges, resolutions, width, work):
    if width is None or width.evidence is None or donor.material_support_region_count != SPATIAL_SUPPORT_REGION_COUNT:
        return ()
    index_set = tuple(index for index, guard in enumerate(guards)
                      if donor.left_edge_observation_id in guard.left_ids and donor.right_edge_observation_id in guard.right_ids)
    if len(index_set) != 1:
        return ()
    index, = index_set
    guard = guards[index]
    count = len(guard.left_ids) + len(guard.right_ids)
    if not work.reserve(NativeCompartmentStage.MATERIAL_FACE_PLAN,
                        4096 + 128 * len(resolutions) + 128 * (count+1)**2 * len(query.trace_positions_px),
                        4096 + 256 * (count+len(resolutions))):
        return ()
    references = width.references
    traces = query.trace_positions_px
    first, past = walls[index].original_stock_columns
    radius = references[0].radius_px
    if not first <= traces[0]-radius <= traces[-1]+radius < past:
        return ()
    records = {r.support_observation_id: r for r in resolutions}
    left_role, right_role = ((BoundaryRole.END, BoundaryRole.START) if template.direction > 0 else
                             (BoundaryRole.START, BoundaryRole.END))
    left = _registered_face(guard.left_ids, left_role, -1, edges, records, traces)
    right = _registered_face(guard.right_ids, right_role, 1, edges, records, traces)
    if (left is None or right is None or (left[0].observation_id, right[0].observation_id)
            != (donor.left_edge_observation_id, donor.right_edge_observation_id)):
        return ()
    material = guarded_wall_id(query, index)
    faces = {(face.original_edge_id, face.material_edge_id, face.increasing_side_dark): face for face in width.faces
             if face is not None and face.material_group_id == material}
    return tuple((index, increasing, direct, peer,
                  faces.get((direct.observation_id, peer.observation_id, increasing)))
                 for increasing, (direct, peer) in ((True, left), (False, right)))


def measure_guarded_stock_band(source, walls, query, donor, plans, width, raw, planes, work):
    index = plans[0][0]
    material = guarded_wall_id(query, index)
    missing = tuple(edge for _, _, direct, peer, own in plans if own is None for edge in (direct, peer))
    core = (None if not missing else extend_measured_material_at_traces(source, walls[index], missing, planes,
        query.trace_positions_px, radius=width.references[0].radius_px, work_budget=work))
    links = tuple(own if own is not None else None if core is None else observe_native_material_face_connection(
        source, core, material, direct, peer, raw, width.references, query,
        increasing_side_dark=increasing, work_budget=work) for _, increasing, direct, peer, own in plans)
    return GuardedStockBandRead(donor.observation_id, index, material, links)


def install_guarded_stock_band(bands, read, count, direction):
    if read is None or any(face is None for face in read.original_faces):
        return bands
    left, right = read.original_faces
    native = read.stock_wall_index + 1 if direction > 0 else count - 1 - read.stock_wall_index
    result = []
    for band in bands:
        if (band.observation_id == read.band_id and (band.left_edge_observation_id, band.right_edge_observation_id)
                == (left.original_edge_id, right.original_edge_id)
                and band.native_film_material_group_id is None and band.native_registered_compartment_group_id is None):
            band = replace(band, native_registered_compartment_group_id=read.material_id,
                native_material_separator_position=(native, count, direction))
        result.append(band)
    return tuple(result)


def missing_guarded_band_role(fit, bands, identity):
    band = next((item for item in bands if item.observation_id == identity), None)
    if band is None or band.native_material_separator_position is None:
        return ()
    ordinal, count, direction = band.native_material_separator_position
    if (count, direction) != (fit.template.count, fit.template.direction):
        return ()
    end, start = ((band.left_edge_observation_id, band.right_edge_observation_id) if direction > 0 else
                  (band.right_edge_observation_id, band.left_edge_observation_id))
    roles = (2*ordinal-1, 2*ordinal)
    for (missing, present), (missing_id, present_id) in ((roles, (end, start)), (roles[::-1], (start, end))):
        own = fit.role_bindings[present]
        if (fit.role_bindings[missing] is None and own is not None and own.observation_id == present_id
                and own.line_evidence is not None and own.line_evidence.physical_position_offset_px.width == 0.0
                and own.line_evidence.physical_position_offset_px.minimum == 0.0):
            return ((missing, missing_id),)
    return ()
