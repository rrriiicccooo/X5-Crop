"""Measure full source widths between independently connected stock walls."""

from dataclasses import dataclass

from ...domain import FiniteInterval, ObservationId
from .model import (
    BoundaryRole, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC, SPATIAL_SUPPORT_REGION_COUNT,
    independent_spatial_support_count,
)
from .native_aperture_compartments import _source_width_pairs
from .native_aperture_raster import _read_face_references
from .native_compartment_work import NativeCompartmentStage
from .native_film_material import NativeFilmMaterialReference
from .native_material_direct_rails import extend_measured_material_at_traces
from .native_material_face_connection import NativeMaterialFaceConnection, observe_native_material_face_connection
from .observation_types import AggregateEdgeResolutionKind as ResolutionKind, BoundaryEdgeMeasurementBasis as Basis
from .template_frame_width import NativeCompartmentWidthEvidence


@dataclass(frozen=True, slots=True)
class GuardedDividerWidthRead:
    references: tuple[NativeFilmMaterialReference | None, ...]
    faces: tuple[NativeMaterialFaceConnection | None, ...]
    evidence: NativeCompartmentWidthEvidence | None


def _registered_face(identities, role, polarity, edges, resolutions, traces):
    originals = tuple(edges[identity] for identity in identities
                      if edges[identity].polarity == polarity and role in edges[identity].qualified_anchor_roles
                      and edges[identity].measurement_basis in (Basis.DIRECT_TRACE, Basis.DIRECT_WITH_AGGREGATE))
    if not originals:
        return None
    direct = max(originals, key=lambda edge: len(edge.transition_ids))
    own_raw = frozenset(direct.transition_ids)
    extent = direct.effective_full_position_interval_px
    if (direct.physical_line_region is None or direct.full_direction_interval_degrees is None
            or independent_spatial_support_count(traces, direct.trace_coordinates_px) != SPATIAL_SUPPORT_REGION_COUNT
            or any(edge != direct and (edge.raw_evidence_group_id is None
                or edge.raw_evidence_group_id != direct.raw_evidence_group_id
                or not frozenset(edge.transition_ids) < own_raw
                or not extent.contains(edge.effective_full_position_interval_px.minimum)
                or not extent.contains(edge.effective_full_position_interval_px.maximum)) for edge in originals)):
        return None

    own_traces = frozenset(direct.trace_coordinates_px)
    aliases = {edge.observation_id for edge in originals}
    peers = []
    for identity in identities:
        peer, resolution = edges[identity], resolutions.get(identity)
        if (resolution is None or peer.polarity != polarity or role not in peer.qualified_anchor_roles
                or peer.physical_line_region is None or peer.full_direction_interval_degrees is None):
            continue
        unique = (resolution.final_edge_observation_id == direct.observation_id
                  and resolution.compatible_existing_edge_ids == (direct.observation_id,))
        peer_traces = frozenset(peer.trace_coordinates_px)
        contained_aliases = (resolution.kind == ResolutionKind.AMBIGUOUS_EXISTING_MATCH
                             and frozenset(resolution.compatible_existing_edge_ids) == aliases)
        if peer.measurement_basis == Basis.CROSS_HEIGHT_AGGREGATE:
            if not unique or not peer_traces <= own_traces:
                continue
        elif peer.measurement_basis != Basis.BROAD_MATERIAL_TRACE or not (unique or contained_aliases):
            continue
        # Favor corroboration of the original rays before reading any extra
        # rays. All rays named by the selected families must pass the read.
        peers.append((len(peer_traces - own_traces), -len(peer_traces & own_traces), str(identity), peer))
    return (direct, min(peers)[-1]) if peers else None


def plan_guarded_divider_width(guards, walls, query, template, edges, resolutions, work):
    if len(guards) < 4:
        return ()
    rows = sum(len(guard.left_ids) + len(guard.right_ids) for guard in guards)
    visits = 4096 + 128 * len(resolutions) + 64 * (rows + 1)**2 * len(query.trace_positions_px)
    temporary = 4096 + 256 * (rows + len(resolutions))
    if not work.reserve(NativeCompartmentStage.MATERIAL_FACE_PLAN, visits, temporary):
        return ()
    registrations = {row.support_observation_id: row for row in resolutions}
    traces = query.trace_positions_px
    scale = query.trace_axis_scale_px_per_mm.maximum
    radius = (SPEC.local_window_px(scale) - 1) // 2
    low_role, high_role = ((BoundaryRole.END, BoundaryRole.START) if template.direction > 0 else
                           (BoundaryRole.START, BoundaryRole.END))
    by_wall = []
    for index, (guard, wall) in enumerate(zip(guards, walls, strict=True)):
        low, high = wall.original_stock_columns
        if not low <= traces[0] - radius <= traces[-1] + radius < high:
            by_wall.append((None, None))
            continue
        left = _registered_face(guard.left_ids, low_role, -1, edges, registrations, traces)
        right = _registered_face(guard.right_ids, high_role, 1, edges, registrations, traces)
        by_wall.append((None if left is None else (index, True, *left),
                        None if right is None else (index, False, *right)))
    photos = tuple((right, left) for (_, right), (left, _) in zip(by_wall, by_wall[1:])
                   if right is not None and left is not None)
    # Two photos separated by distinct physical walls suffice. Source order
    # determines which reads to attempt, before seeing a width or a crop.
    return next(((*first, *second) for index, first in enumerate(photos)
                 for second in photos[index + 1:] if first[1][0] < second[0][0]), ())


def guarded_wall_key(query_id, index):
    return ObservationId(f"{query_id}:guarded-stock-wall:{index}")


def guarded_wall_id(query, index):
    return guarded_wall_key(query.query_id, index)


def guarded_width_role_faces(width, guards, query_id, direction, count):
    """Locate each of the four signed original faces in its entire wall read."""
    if width is None or width.evidence is None or len(guards) != count - 1:
        return {}
    wall_indices = {guarded_wall_key(query_id, index): index for index in range(len(guards))}
    roles = {}
    for face in width.faces:
        index = wall_indices.get(face.material_group_id)
        if index is None:
            return {}
        guard = guards[index]
        originals = guard.left_ids if face.increasing_side_dark else guard.right_ids
        if face.original_edge_id not in originals or face.material_edge_id not in originals:
            return {}
        role = 2 * (index + 1) - int(face.increasing_side_dark)
        if direction < 0:
            role = 2 * count - 1 - role
        first, past = guard.read_interval
        roles[role] = (face.original_edge_id, FiniteInterval(first - .5, past - .5),
                       frozenset(sample.trace for sample in face.samples))
    return roles if len(roles) == len(width.faces) else {}


def guarded_width_evidence(source_id, query, template, plans, faces, edges):
    if not faces or any(face is None for face in faces):
        return None
    raw = tuple({identity for sample in face.samples for identity in sample.source_transition_ids} for face in faces)
    if any(not group.isdisjoint(other) for index, group in enumerate(raw) for other in raw[index + 1:]):
        return None
    material = tuple(guarded_wall_id(query, plan[0]) for plan in plans)
    roles = []
    for first, last in zip(faces[::2], faces[1::2], strict=True):
        start, end = (first, last) if template.direction > 0 else (last, first)
        roles.append(({start.original_edge_id: start.material_group_id}, {end.original_edge_id: end.material_group_id}))
    pairs = _source_width_pairs(roles, edges, template.direction, template.frame_width_px)
    return NativeCompartmentWidthEvidence(source_id, query.lane_id, material, pairs) if pairs else None


def measure_guarded_divider_width(source, walls, donor, query, template, plans, edges, raw, planes, work):
    radii, references = _read_face_references(source, query, donor, edges, raw, work)
    if any(item is None for item in references) or radii[0] >= radii[1]:
        return GuardedDividerWidthRead(references, (), None)
    faces = measure_registered_wall_faces(source, walls, query, plans, raw, planes, references, work)
    return GuardedDividerWidthRead(references, faces,
        guarded_width_evidence(work.source_id, query, template, plans, faces, edges))


def measure_registered_wall_faces(source, walls, query, plans, raw, planes, references, work):
    faces = []
    for index, increasing, direct, peer in plans:
        core = extend_measured_material_at_traces(source, walls[index], (direct, peer), planes,
            query.trace_positions_px, radius=references[0].radius_px, work_budget=work)
        face = None if core is None else observe_native_material_face_connection(source, core,
            guarded_wall_id(query, index), direct, peer, raw, references, query,
            increasing_side_dark=increasing, work_budget=work)
        faces.append(face)
    return tuple(faces)
