"""Independent widths of the two outside photos around distinct measured material walls."""

import math

import numpy as np

from ...domain import FiniteInterval
from .broad_material_transition_measurement import broad_material_trace_support_qualified
from .model import NATIVE_CODE, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC
from .native_compartment_work import NativeCompartmentStage
from .native_film_material import _distance
from .observation_types import BoundaryEdgeMeasurementBasis, SeparatorBandMeasurementBasis
from .sequence_raw_groups import raw_identity_roots
from .template_frame_width import DirectFrameWidthObservation, NativeCompartmentWidthEvidence


_DIRECT = (BoundaryEdgeMeasurementBasis.DIRECT_TRACE, BoundaryEdgeMeasurementBasis.DIRECT_WITH_AGGREGATE)


def _head_matches(edge, contacts, traces, raw):
    if edge.measurement_basis not in _DIRECT or edge.polarity != 1:
        return False
    positions = []
    for key in edge.transition_ids:
        point = raw.get(key)
        if point is None or point.polarity != 1:
            return False
        contact = contacts.get(point.trace_coordinate_px)
        interval = point.physical_position_interval_px
        if contact is None or contact.minimum > interval.maximum or contact.maximum < interval.minimum:
            return False
        positions.append(point.trace_coordinate_px)
    return (tuple(positions) == tuple(sorted(set(positions))) and set(positions).issubset(traces)
            and broad_material_trace_support_qualified(traces, positions))


def _tail_matches(front, edge, traces, raw, reference, kernels):
    """Keep every signed raw point. Check stock and the inward scene on the same original rays."""
    first, past = front.plan.normal_interval
    read = front.relative_read
    if (edge.measurement_basis not in _DIRECT or edge.polarity != -1
            or len(edge.transition_ids) != len(traces) or tuple(x for x, _ in front.contacts) != traces
            or len(read.positions) != len(traces)):
        return False
    rgb = np.frombuffer(bytes.fromhex(read.rgb_hex), dtype='<u2').reshape(past-first, len(traces), 3)
    planes = np.asarray(reference.planes)
    short, broad, guard = kernels
    paired = []
    for index, (trace, key, outside) in enumerate(zip(traces, edge.transition_ids, read.positions, strict=True)):
        point = raw.get(key)
        if point is None or point.trace_coordinate_px != trace or point.polarity != -1:
            return False
        interval = point.physical_position_interval_px
        stop = math.floor(interval.minimum + .5) - guard - first
        lo = math.ceil(interval.maximum + .5) + guard - first
        hi = outside - guard - first
        if not (broad <= stop < lo <= hi - broad and hi < len(rgb)):
            return False
        scene = True
        for width in (short, broad):
            begin = (lo + hi - width) // 2
            core = rgb[begin:begin+width, index].mean(axis=0)
            photo = rgb[stop-width:stop, index].mean(axis=0)
            if _distance(core, planes) > 0:
                return False
            scene &= _distance(photo, planes) > 0 and photo.mean() > core.mean() + NATIVE_CODE
        if scene:
            paired.append(trace)
    return (len(traces) - len(paired) <= SPEC.maximum_missing_lattice_steps
            and broad_material_trace_support_qualified(traces, paired))


def _wall(guarded, role, traces):
    count = len(guarded.partition.compartments)
    read = guarded.face_read
    registered = read.roles(count, guarded.direction)
    matches = [(plan, face) for plan, face in read.connected_faces
               if plan.role_index(count, guarded.direction) == role
               and (role, plan.original_edge_id) in registered]
    if len(matches) != 1:
        return None
    plan, face = matches[0]
    if tuple(sample.trace for sample in face.samples) != traces:
        return None
    return face


def _width_pair(start, end, left_group, right_group, physical, *, curve=None):
    left, right = start.effective_full_position_interval_px, end.effective_full_position_interval_px
    if curve is not None:
        left = FiniteInterval(min(left.minimum, curve.minimum), max(left.maximum, curve.maximum))
    low, high = max(physical.minimum, right.minimum-left.maximum), min(physical.maximum, right.maximum-left.minimum)
    if not 0 < low <= high:
        return None
    return DirectFrameWidthObservation(start.observation_id, end.observation_id,
                                       left_group, right_group, FiniteInterval(low, high))


def _independent_parents(edges, head, first, last, band):
    # Include all aliases before looking up the four parents. A third view
    # can share different peaks with both, even if the two sets are disjoint.
    originals = tuple(edges.values())
    roots = raw_identity_roots(originals, include_registered_groups=True)
    by_edge = {edge.observation_id: root for root, edge in zip(roots, originals, strict=True)}
    by_peak = {key: root for root, edge in zip(roots, originals, strict=True) for key in edge.transition_ids}
    def wall_parents(face):
        return ((face.original_edge_id, face.material_edge_id),
                tuple(key for sample in face.samples for key in sample.source_transition_ids))

    groups = (((head.observation_id,), ()), wall_parents(first), wall_parents(last),
              ((band.left_edge_observation_id, band.right_edge_observation_id), band.transition_ids))
    used = set()
    for identities, peaks in groups:
        if any(key not in by_edge for key in identities) or any(key not in by_peak for key in peaks):
            return False
        parents = {by_edge[key] for key in identities} | {by_peak[key] for key in peaks}
        if not parents.isdisjoint(used):
            return False
        used.update(parents)
    return True


def measure_guarded_terminal_width(guarded, query, edges, raw, bands, physical, work):
    """Never count the two sides of a single divider, or the scanner edge, as two widths."""
    leader = guarded.measured_leader
    if (leader is None or guarded.width_evidence is not None or guarded.direction != 1
            or len(guarded.divider_reads) < 2 or guarded.face_read is None):
        return None
    front = guarded.terminal_reads[-1].front
    read = getattr(front, 'relative_read', None)
    if read is None or len(read.associated_edges) != 1 or guarded.stock_reference.radius_px != 0:
        return None
    traces = query.trace_positions_px
    columns = guarded.leading_aperture.read.source_column_intervals
    plans = len(guarded.face_read.plans)
    inventory = len(edges) + len(bands) + len(columns) + plans + len(traces)
    if not work.reserve(NativeCompartmentStage.MATERIAL_FACE_WIDTH, 4096 + 256*inventory,
                        8192 + 512*inventory):
        return None
    total = sum(len(edge.transition_ids) for edge in edges.values())
    samples = (front.plan.normal_interval[1] - front.plan.normal_interval[0]) * len(traces)
    facets = len(guarded.stock_reference.planes)
    size = total + samples + plans*len(traces) + facets + inventory
    if not work.reserve(NativeCompartmentStage.MATERIAL_FACE_WIDTH,
                        8192 + 512*size + 256*facets*len(traces), 32768 + 512*size, retain=8192):
        return None
    outer, = read.associated_edges
    terminal = [band for band in bands if band.right_edge_observation_id == outer]
    if len(terminal) != 1 or terminal[0].measurement_basis != SeparatorBandMeasurementBasis.DIRECT_TRACE:
        return None
    band, = terminal
    contacts = dict(columns)
    heads = [edge for edge in edges.values() if _head_matches(edge, contacts, traces, raw)]
    tail = edges.get(band.left_edge_observation_id)
    scale = query.boundary_axis_scale_px_per_mm.maximum
    kernels = SPEC.local_window_px(scale), SPEC.broad_material_window_px(scale), SPEC.transition_gap_px(scale)
    if (len(heads) != 1 or tail is None or band.gap_interval_px.minimum <= 0
            or not set(tail.transition_ids).issubset(band.transition_ids)
            or not _tail_matches(front, tail, traces, raw, guarded.stock_reference, kernels)):
        return None
    head, = heads
    first = _wall(guarded, 1, traces)
    last = _wall(guarded, 2*len(guarded.divider_reads), traces)
    if first is None or last is None:
        return None
    end, start = edges.get(first.original_edge_id), edges.get(last.original_edge_id)
    if (end is None or start is None or end.polarity != -1 or start.polarity != 1
            or len({head.observation_id, end.observation_id, start.observation_id, tail.observation_id, outer}) != 5):
        return None
    groups = (head.observation_id, first.material_group_id, last.material_group_id, band.observation_id)
    if len(set(groups)) != 4 or not _independent_parents(edges, head, first, last, band):
        return None
    left = _width_pair(head, end, *groups[:2], physical, curve=leader.frames[0].start)
    right = _width_pair(start, tail, *groups[2:], physical)
    if (left is None or right is None or left.width_px.minimum > right.width_px.maximum
            or right.width_px.minimum > left.width_px.maximum):
        return None
    return NativeCompartmentWidthEvidence(guarded.source_id, guarded.lane_id, groups, (left, right))
