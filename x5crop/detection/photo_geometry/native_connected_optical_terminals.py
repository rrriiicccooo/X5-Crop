"""Bind a measured source terminal to the scanner field on connected rails."""

from dataclasses import dataclass, replace

import numpy as np
from scipy.ndimage import label

from ...domain import FiniteInterval, ObservationId
from .model import PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC
from .native_clipped_optical_ordinals import _read_rgb
from .native_compartment_work import NativeCompartmentStage
from .native_contact_photo_span import _face_component_pairs
from .native_optical_compartments import (
    optical_terminal_columns, optical_terminal_limits, reserve_optical_compartment_terminals,
)
from .native_photo_material_membership import _unpack


@dataclass(frozen=True, slots=True)
class ConnectedTerminalExteriorFace:
    stock_boundary_id: ObservationId
    exterior_edge_id: ObservationId
    source_exterior_px: float
    original_trace_fronts: tuple[tuple[int, float], ...]


@dataclass(frozen=True, slots=True)
class ConnectedOpticalTerminalRead:
    original_column_codes: tuple[str, str]
    source_limits: tuple[int, int] | None
    exterior_faces: tuple[ConnectedTerminalExteriorFace, ...]


def _terminal_face(attempt, rails, limits, query, work):
    plan = attempt.plan
    scan = rails.plan
    if (not attempt.supported or attempt.full_exterior is not None or attempt.original_clipped_exterior_rgb_hex
            or plan.narrow_band
            or (plan.source_id, plan.lane_id, plan.query_id, plan.width_axis) != (
                scan.source_id, scan.lane_id, query.query_id, scan.width_axis)):
        return None
    first, past = plan.outer_read_interval
    normal, transverse = plan.source_shape
    if ((normal, transverse) != (scan.source_trace_length, scan.source_normal_length)
            or (past != normal if plan.increasing else first != 0)
            or tuple(ray.trace_px for ray in plan.outer_face.rays) != query.trace_positions_px):
        return None
    read = next(item for item in attempt.stock_reads if item.evidence is not None)
    evidence = read.evidence
    traces = query.trace_positions_px
    sites = (past - first) * len(traces)
    box = plan.source_box
    material_sites = box.width * box.height
    visits = 4096 + 32 * sites + 128 * material_sites
    retained = 4096 + 128 * len(traces)
    if not work.reserve(NativeCompartmentStage.STOCK_OPTICAL_TERMINAL_ATTACH, visits,
                        retained + 64 * sites + 96 * material_sites, retain=retained):
        return None
    rgb = _read_rgb(attempt.original_outer_rgb_hex, (len(traces), past - first))
    outward = rgb if plan.increasing else rgb[:, ::-1]
    lowest = np.min(tuple(side.outward_rgb_minimum for side in scan.rails), axis=0)
    highest = scan.exterior_rgb_maximum
    exterior = np.all((outward >= lowest) & (outward <= highest), axis=2)
    scale = query.boundary_axis_scale_px_per_mm.maximum
    lengths = np.argmax(~exterior[:, ::-1], axis=1)
    if not np.all(lengths >= SPEC.broad_material_window_px(scale)):
        return None
    positions = (past - lengths if plan.increasing else first + lengths) - .5
    full_front = limits[int(plan.increasing)] - .5
    if np.any(positions > full_front if plan.increasing else positions < full_front):
        return None
    if any(not ray.position_px.contains(position) for ray, position in zip(plan.outer_face.rays, positions, strict=True)):
        return None

    material = _unpack(read.material_mask_hex, (box.height, box.width))
    raw = np.frombuffer(bytes.fromhex(attempt.original_face_medians_hex), dtype='<u4')
    medians = raw.reshape(box.height, box.width // plan.stride, 3).astype(np.float64) / 2.0
    stock, _ = label(material)
    adjacent, _ = label(~material)
    signed = _face_component_pairs(plan, plan.outer_face, medians, stock, adjacent)
    inside = dict(evidence.measured_inner_contacts)
    outside = dict(signed.get((evidence.stock_component, evidence.exterior_component), ()))
    for trace, position in zip(traces, positions, strict=True):
        inner, outer = inside.get(trace), outside.get(trace)
        if (inner is None or outer is None or not outer.contains(position)
                or (outer.minimum - inner.maximum if plan.increasing else inner.minimum - outer.maximum)
                    <= plan.short_kernel):
            return None
    return ConnectedTerminalExteriorFace(plan.outer_material_id, plan.outer_face.observation_id,
        full_front, tuple((trace, float(position)) for trace, position in zip(traces, positions, strict=True)))


def measure_connected_optical_terminals(source, rails, contacts, terminal_stock, query, work, *, replay=None):
    if not reserve_optical_compartment_terminals(rails.plan, contacts, work):
        return None
    if source is None and replay is None:
        raise ValueError('connected optical terminals lost their original TIFF fields')
    codes = (replay.original_column_codes if replay is not None else
             optical_terminal_columns(source.transpose(1, 0, 2), contacts))
    actual = optical_terminal_limits(rails.plan, contacts, codes)
    limits = None if actual is None else actual[0]
    faces = []
    if limits is not None and terminal_stock is not None:
        for attempt in terminal_stock.attempts:
            measured = _terminal_face(attempt, rails, limits, query, work)
            if measured is not None:
                faces.append(measured)
    return ConnectedOpticalTerminalRead(codes, limits, tuple(faces))


def apply_connected_exterior_terminals(protections, exterior, variants, *, work_limit):
    if exterior is None or not exterior.exterior_faces:
        return protections, 0
    bound = 8 * (len(exterior.exterior_faces) + len(protections) *
                 (1 + sum(len(fit.role_bindings) for fit in variants)))
    if bound > work_limit:
        return protections, 0
    by_role = {(face.stock_boundary_id, face.exterior_edge_id): face.source_exterior_px
               for face in exterior.exterior_faces}
    original_offset = FiniteInterval.exact(0.0)
    result = []
    for item in protections:
        position = by_role.get((item.stock_boundary_id, item.exterior_edge_id))
        if (item.terminal_exterior_px is None and position is not None
                and item.required_source_normal_px.contains(position)):
            role_ids = (item.inner_edge_id, item.exterior_edge_id)
            used = (binding for fit in variants for binding in fit.role_bindings
                    if binding is not None and binding.observation_id in role_ids)
            if all(binding.line_evidence is not None and binding.line_evidence.physical_position_offset_px
                   == original_offset for binding in used):
                item = replace(item, terminal_exterior_px=position)
        result.append(item)
    return tuple(result), bound
