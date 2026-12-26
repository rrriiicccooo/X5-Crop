"""Measure the photo-facing edge of film stock joined to a different terminal material."""

from dataclasses import dataclass, replace
import math

import numpy as np
from scipy.ndimage import label

from ...domain import FiniteInterval, ObservationId
from .model import BoundaryRole, NATIVE_CODE, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC
from .native_compartment_work import NativeCompartmentStage
from .native_film_material import _distance
from .native_separator_face_extension import _original_face
from .observation_types import BoundaryEdgeMeasurementBasis, BoundaryEdgeObservation
from .physical_identity import physical_fact_id
from .robust_line_fit import physical_line_region


@dataclass(frozen=True, slots=True)
class TerminalMaterialInterfaceRay:
    trace_px: int
    original_marker_id: ObservationId
    connected_stock_px: FiniteInterval
    photo_face_px: FiniteInterval
    marker_face_px: FiniteInterval


@dataclass(frozen=True, slots=True)
class TerminalMaterialInterface:
    band_id: ObservationId
    marker_edge_id: ObservationId
    increasing_side: bool
    original_window: tuple[int, int]
    original_window_rgb_hex: str
    connected_wall_px: FiniteInterval
    rays: tuple[TerminalMaterialInterfaceRay, ...]
    stock_limit_px: float | None = None


def _stock_limit(wall, rays, plan, work):
    """Keep the whole separating wall and a broad kernel beyond it on the marker side."""
    from .native_exterior_strip import _opening

    local, broad, gap = plan.axis_kernels
    length, width = plan.source_shape
    span = wall.support
    first, past = math.ceil(span.minimum), math.ceil(span.maximum)
    a, b = first-wall.first, past-wall.first
    if (not 0 <= a < b <= len(wall.material) or wall.material.shape[1] != width
            or span.minimum != first-.5 or span.maximum != past-.5 or b-a < local
            or len(rays) < 2):
        return None
    sites = (b-a)*width
    visits, memory = 8192+384*sites+512*len(rays), 16384+96*sites+1024*len(rays)
    if (visits > work.remaining_visits or memory > work.remaining_bytes
            or not work.reserve(NativeCompartmentStage.STOCK_OPTICAL_BRIDGE_RECHECK, visits, memory, retain=512)):
        return None
    # The two rail contacts alone need not have a broad common path.
    if not _opening(wall.material[a:b], first, (), local, gap):
        return None
    traces = tuple(r.trace_px for r in rays)
    steps = tuple(y-x for x, y in zip(traces, traces[1:]))
    if min(steps) <= 0 or traces[0] < 0 or traces[-1] >= width:
        return None
    distance = max(traces[0]+.5, width-.5-traces[-1], max(steps)/2)
    drift = math.ceil(distance*math.tan(math.radians(SPEC.maximum_measurable_line_angle_degrees)))
    for ray in rays:
        if not (ray.connected_stock_px.minimum <= span.minimum < span.maximum <= ray.connected_stock_px.maximum):
            return None
        left, right = (ray.photo_face_px, ray.marker_face_px)[::1 if plan.increasing_side else -1]
        if left.maximum+drift+gap >= span.minimum or right.minimum-drift-gap <= span.maximum:
            return None
    if plan.increasing_side:
        limit = span.maximum+broad+gap
        return limit if limit < min(r.marker_face_px.minimum for r in rays)-drift and limit < length-.5 else None
    limit = span.minimum-broad-gap
    return limit if limit > max(r.marker_face_px.maximum for r in rays)+drift and limit > -.5 else None


def terminal_material_photo_edge(interface, source_id, query, reference_trace):
    role = BoundaryRole.END if interface.increasing_side else BoundaryRole.START
    observed = tuple((float(ray.trace_px), ray.photo_face_px) for ray in interface.rays)
    identity = ObservationId(physical_fact_id("native-terminal-interface",source_id,query.query_id,
                                            interface.band_id,interface.marker_edge_id))
    return measured_terminal_photo_edge(identity, role, observed, reference_trace)


def measured_terminal_photo_edge(identity, role, observed, reference_trace, *, polarity=None):
    cap = math.tan(math.radians(SPEC.maximum_measurable_line_angle_degrees))
    region = physical_line_region(observed, cap, reference_trace)
    if region is None:
        return None
    positions, slopes = zip(*region.vertices, strict=True)
    canonical_position = math.fsum(positions)/len(positions)
    canonical_slope = math.fsum(slopes)/len(slopes)
    position = region.project(reference_trace)
    direction = FiniteInterval(math.degrees(math.atan(-max(slopes))), math.degrees(math.atan(-min(slopes))))
    residual = max(abs(interval.center-canonical_position-canonical_slope*(trace-reference_trace))
                   for trace,interval in observed)
    return BoundaryEdgeObservation(ObservationId(physical_fact_id("native-stock-photo-edge",identity,role)), str(identity),
        position, reference_trace, canonical_position, position, position,
        tuple(ObservationId(physical_fact_id("native-stock-photo-ray",identity,role,int(trace)))
              for trace,_ in observed),
        tuple(int(trace) for trace,_ in observed),
        (-1 if role == BoundaryRole.END else 1) if polarity is None else polarity, 1., 1.,
        residual, math.degrees(math.atan(-canonical_slope)), direction, direction,
        BoundaryEdgeMeasurementBasis.NATIVE_FILM_MATERIAL, qualified_anchor_roles=(role,),
        physical_line_region=region, native_terminal_interface_id=identity)


def _positive_contacts(profile, cuts, kernels, first_planes, second_planes):
    local, broad, gap = kernels
    photo = np.ones(len(cuts), dtype=bool)
    material = np.ones(len(cuts), dtype=bool)
    for width in (local, broad):
        inward = np.stack([np.median(profile[x-gap-width:x-gap], axis=0) for x in cuts])
        outward = np.stack([np.median(profile[x+gap:x+gap+width], axis=0) for x in cuts])
        dark = np.all(inward - outward > NATIVE_CODE, axis=1)
        inward_stock = _distance(inward, first_planes) == 0
        outward_stock = _distance(outward, first_planes) == 0
        inward_marker = _distance(inward, second_planes) == 0
        outward_marker = _distance(outward, second_planes) == 0
        photo &= dark & outward_stock & ~inward_stock & ~inward_marker & ~outward_marker
        material &= dark & inward_stock & outward_marker & ~outward_stock & ~inward_marker
    return photo, material


def _runs(row, gap):
    indices = np.flatnonzero(np.diff(row, prepend=False, append=False))
    spans = []
    for low, high in zip(indices[::2], indices[1::2], strict=True):
        if spans and low - spans[-1][1] <= gap:
            spans[-1] = (spans[-1][0], int(high))
        else:
            spans.append((int(low), int(high)))
    return tuple(spans)


def attached_stock_run(stripe, planes, anchor_first, anchor_last, gap, minimum_span):
    rooted, _ = label(_distance(stripe, planes) == 0)
    anchors = set(rooted[anchor_first:anchor_last, gap]) - {0}
    if len(anchors) != 1:
        return None
    root, = anchors
    owned = tuple((left,right) for left,right in _runs(rooted[:, gap] == root, gap)
                  if left < anchor_last and anchor_first < right and right-left > minimum_span)
    return owned[0] if len(owned)==1 else None


def distinct_terminal_marker(terminal_reference, stock_reference):
    stock = np.asarray([rgb for core in stock_reference.cores for rgb in core.transverse_median_rgb])
    terminal_rgb = np.asarray([rgb for core in terminal_reference.cores for rgb in core.transverse_median_rgb])
    return bool(np.any(np.min(stock,axis=0)-np.max(terminal_rgb,axis=0)>2*NATIVE_CODE))


def terminal_interface_window(plan, stock_support, maximum_gap):
    first,past = plan.source_read_interval
    if plan.increasing_side:
        first = max(0, math.floor(stock_support.minimum-maximum_gap))
    else:
        past = min(plan.source_shape[0], math.ceil(stock_support.maximum+maximum_gap))
    return first,past


def observe_terminal_material_interface(source, query, terminal, wall, stock_reference, marker_edge,
                                        transitions, maximum_gap, work):
    """Require a separate photo/stock and stock/marker contact on every original ray."""
    gap = terminal.plan.axis_kernels[2]
    first,past = terminal_interface_window(terminal.plan,terminal.stock_support,maximum_gap)
    return terminal_material_interface_geometry(query,terminal,wall,stock_reference,marker_edge,transitions,
        maximum_gap,work,read_stripes=lambda: (source[first:past,trace-gap:trace+gap+1]
                                              for trace in query.trace_positions_px))


def terminal_material_interface_geometry(query, terminal, wall, stock_reference, marker_edge, transitions,
                                         maximum_gap, work, *, read_stripes):
    interface = _measure_contacts(query, terminal, wall, stock_reference, marker_edge, transitions,
                                  maximum_gap, work, read_stripes=read_stripes)
    if interface is None:
        return None
    # Release the stripe profiles before charging the full-width connectivity check.
    limit = _stock_limit(wall, interface.rays, terminal.plan, work)
    return interface if limit is None else replace(interface, stock_limit_px=limit)


def _measure_contacts(query, terminal, wall, stock_reference, marker_edge, transitions,
                      maximum_gap, work, *, read_stripes):
    plan = terminal.plan
    normal_length, transverse = plan.source_shape
    increasing = plan.increasing_side
    local, broad, gap = plan.axis_kernels
    first,last = source_window = terminal_interface_window(plan,terminal.stock_support,maximum_gap)
    marker_face = _original_face(marker_edge, transitions)
    if (marker_face is None or not query.trace_positions_px
            or marker_edge.trace_coordinates_px != query.trace_positions_px
            or query.trace_positions_px[0] < gap or query.trace_positions_px[-1] + gap >= transverse):
        return None
    local_origin = first if increasing else normal_length - last
    def coordinates(values):
        return values if increasing else normal_length - 1 - values
    wall_first, wall_last = sorted(coordinates(np.asarray((wall.support.minimum, wall.support.maximum))))
    anchor_first = math.ceil(wall_first) - local_origin
    anchor_last = math.floor(wall_last) + 1 - local_origin
    if not broad+gap < anchor_first < anchor_last < last-first-broad-gap:
        return None
    stock_planes, marker_planes = (np.asarray(reference.planes)
        for reference in (stock_reference, terminal.reference))
    width = 2*gap + 1
    sample_count = len(query.trace_positions_px)*width*(last-first)
    retained = 8192 + 12*sample_count
    fit_values = (64 + 32*len(stock_planes))*sample_count
    row_count = len(query.trace_positions_px)
    flank_values = 2048*(local+broad+len(stock_planes)+len(marker_planes))*row_count+96*(row_count+1)**2
    if not work.reserve(NativeCompartmentStage.STOCK_OPTICAL_COLLAR_READ,
                        fit_values + flank_values,
                        64*sample_count + 32*width*(last-first)*len(stock_planes)+retained, retain=retained):
        return None
    def interval(low, high):
        values = coordinates(local_origin + np.asarray((low, high)) - .5)
        return FiniteInterval(*sorted(map(float, values)))
    rays, strips = [], []
    for ray, original in zip(marker_face.rays,read_stripes(),strict=True):
        trace = ray.trace_px
        physical = ray.position_px
        stripe = original if increasing else original[::-1]
        strips.append(original)
        owned = attached_stock_run(stripe, stock_planes, anchor_first, anchor_last, gap, broad+gap)
        if owned is None:
            return None
        left,right = owned
        profile = np.median(stripe, axis=1)
        photo_slots, marker_slots = tuple(
            np.arange(max(broad+gap, point-local), min(len(stripe)-broad-gap, point+local+1))
            for point in (left, right))
        if not photo_slots.size or not marker_slots.size:
            return None
        photo, _ = _positive_contacts(profile, photo_slots, plan.axis_kernels, stock_planes, marker_planes)
        _, material = _positive_contacts(profile, marker_slots, plan.axis_kernels, stock_planes, marker_planes)
        photo_cuts = photo_slots[photo]
        marker_cuts = marker_slots[material]
        if not photo_cuts.size or not marker_cuts.size:
            return None
        photo_px = interval(int(photo_cuts[0]), int(photo_cuts[-1]))
        marker_px = interval(int(marker_cuts[0]), int(marker_cuts[-1]))
        if not any(physical.contains(float(coordinates(local_origin + x - .5))) for x in marker_cuts):
            return None
        rays.append(TerminalMaterialInterfaceRay(trace, ray.transition_id, interval(left, right), photo_px, marker_px))
    if tuple(row.trace_px for row in rays) != query.trace_positions_px:
        return None
    return TerminalMaterialInterface(plan.band_id, marker_edge.observation_id, increasing, source_window,
        np.asarray(strips, dtype='<u2').tobytes().hex(), wall.support, tuple(rays))
