"""Measure a scanner-truncated strip after an opaque leader and a complete stock sequence."""

import math

import numpy as np

from ...domain import FiniteInterval
from .model import (
    BoundaryEvidenceState, NATIVE_CODE, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC,
    SPATIAL_SUPPORT_REGION_COUNT, independent_spatial_support_count,
)
from .native_clipped_optical_ordinals import _read_rgb, _rgb_bytes
from .native_compartment_work import NativeCompartmentStage
from .native_scan_end_model import ScanEndFaces, ScanEndRead
from .observation_types import BoundaryEdgeMeasurementBasis


def scan_end_cores(shape, template, runs, stripes, traces, windows, ordinary, kernels, work):
    """Schedule full-width reads only. A dark run alone never identifies stock."""
    length, _ = shape
    _, broad, step = kernels
    count = template.count
    width = template.frame_width_px.minimum
    if (count < 3 or template.direction != 1 or len(runs) != count or len(ordinary) != count or not windows
            or runs[0][0] < width or runs[-1][0] + width <= length
            or runs[-2][1] + width > length
            or any(not broad + 2*step <= b-a <= template.gap_prior_px.maximum for a, b in runs)
            or any(d - a <= width or c - b > template.pitch_px.maximum
                   for (a, b), (c, d) in zip(runs, runs[1:]))):
        return ()
    size = (broad + step - 1) // step
    sites = len(traces) * (length // step)
    if not work.reserve(NativeCompartmentStage.STOCK_STRIP_PROFILE,
                        8192 + (128 + 8*size)*sites, 16384 + 128*sites + 512*count, retain=512*count):
        return ()
    profile = np.frombuffer(bytes.fromhex(stripes), dtype='<u4').reshape(len(traces), length // step, 3)
    result = []
    attached = 0
    for (first, past), original in zip(runs, ordinary, strict=True):
        if all(first <= a < b <= past for _, a, b in windows):
            attached += 1
            result.append(original)
            continue
        # The rolling integral uses the complete transverse median in each
        # channel. Ambiguous minima have no unique original read location.
        selection = profile[:, first//step + 1:past//step - 1]
        if selection.shape[1] < size:
            return ()
        curve = np.median(selection, axis=0).sum(axis=1)
        costs = np.convolve(curve, np.ones(size), 'valid')
        minima = np.flatnonzero(costs == costs.min())
        if len(minima) != 1:
            return ()
        start = first + (1 + int(minima[0]))*step
        result.append((start, start + size*step))
    return tuple(result) if attached == 1 else ()


def _fronts(shape, query, template, runs, cores, edges, raw, kernels):
    short, broad, gap = kernels
    traces = query.trace_positions_px
    limit = SPEC.local_window_px(query.boundary_axis_scale_px_per_mm.maximum)
    starts = [[] for _ in cores]
    entrance, opaque_end, exit_front = [], [], []
    for edge in edges:
        if (edge.measurement_basis != BoundaryEdgeMeasurementBasis.DIRECT_TRACE
                or edge.evidence_state != BoundaryEvidenceState.SUPPORT or not edge.qualified_anchor_roles
                or edge.sequence_connection_constraint is not None
                or independent_spatial_support_count(traces, edge.trace_coordinates_px) != SPATIAL_SUPPORT_REGION_COUNT):
            continue
        y = edge.canonical_position_px
        if edge.trace_coordinates_px == traces and edge.polarity == -1 and y < template.gap_prior_px.maximum:
            entrance.append(edge)
        elif edge.trace_coordinates_px == traces and edge.polarity == 1 and y > shape[0] - template.gap_prior_px.maximum:
            exit_front.append(edge)
        elif edge.polarity == 1:
            if runs[0][0] - limit <= y < cores[0][0] - limit:
                opaque_end.append(edge)
            if edge.physical_line_region is not None and edge.full_direction_interval_degrees is not None:
                for group, (_, past) in zip(starts, runs, strict=True):
                    if abs(y - past) <= broad + limit:
                        group.append(edge)
    groups = (entrance, opaque_end, *starts, exit_front)
    if any(len(group) != 1 for group in groups):
        return None
    faces = tuple(group[0] for group in groups)
    if len({face.observation_id for face in faces}) != len(faces):
        return None
    spans, rays = [], []
    for edge in faces:
        points = tuple(raw.get(k) for k in edge.transition_ids)
        if (not points or any(point is None for point in points)
                or tuple(p.trace_coordinate_px for p in points) != edge.trace_coordinates_px
                or len({p.query_id for p in points}) != 1):
            return None
        intervals = [edge.effective_full_position_interval_px, edge.full_position_interval_px]
        if edge.position_protection_interval_px is not None:
            intervals.append(edge.position_protection_interval_px)
        for point in points:
            pos = point.physical_position_interval_px
            intervals.append(pos)
            left = math.floor(pos.minimum) - gap
            right = math.ceil(pos.maximum) + gap
            if left < gap or right + gap > shape[0]:
                return None
            rays.append((edge.observation_id, point.trace_coordinate_px, left, right, edge.polarity))
        spans.append(FiniteInterval(min(i.minimum for i in intervals), max(i.maximum for i in intervals)))
    first = math.ceil(spans[0].maximum) + gap
    past = math.floor(spans[1].minimum) - gap
    tail = math.ceil(spans[-1].maximum) + gap
    front = math.floor(spans[0].minimum) - gap
    guard = limit // 2
    if (front < gap or tail + short > shape[0] or past - first < template.frame_width_px.minimum
            or any(a.maximum >= b.minimum for a, b in zip(spans, spans[1:]))
            or spans[1].maximum + gap >= cores[0][0] or spans[-1].minimum <= spans[-2].maximum
            or any(bound.minimum < core[0] - guard or bound.maximum >= shape[0]
                   for bound, core in zip(spans[2:-1], cores, strict=True))):
        return None
    measured = ScanEndFaces(shape, faces[0].observation_id, faces[1].observation_id,
        tuple(edge.observation_id for edge in faces[2:-1]), faces[-1].observation_id, cores, tuple(spans[2:-1]),
        (first, past), guard)
    if not measured.clips_last_photo(template):
        return None
    return measured, (front, first, past, tail), rays


def _signed_faces(pixels, rays, length, kernels):
    """Every registered ray must have a common signed channel at both available scales."""
    short, broad, gap = kernels
    index = 0
    if not rays:
        return False
    previous = None
    for key, _, left, right, sign in rays:
        before, after = min(left, broad), min(length - right, broad)
        a = pixels[index:index+before]
        b = pixels[index+before:index+before+after]
        index += before + after
        if min(before, after) < gap:
            return False
        if key != previous:
            supported = np.ones(3, dtype=bool)
            previous = key
        for size in (short, broad):
            supported &= sign * (np.median(b[:size], axis=0) - np.median(a[-size:], axis=0)) > NATIVE_CODE
        if not supported.any():
            return False
    return index == len(pixels)


def measure_scan_end(source, shape, query, template, runs, cores, edges, raw, kernels, work, replay):
    length, across = shape
    traces = query.trace_positions_px
    count = len(edges)
    size = sum(len(edge.transition_ids) for edge in edges)
    if not work.reserve(NativeCompartmentStage.STOCK_OPTICAL_PLAN,
            8192 + 128*size + (128 + 32*template.count)*count, 16384 + 512*(size + count)):
        return None
    plan = _fronts(shape, query, template, runs, cores, edges, raw, kernels)
    if plan is None:
        return None
    faces, (front, first, past, tail), rays = plan
    broad = kernels[1]
    samples = sum(min(left, broad) + min(length - right, broad) for _, _, left, right, _ in rays)
    exterior = (front + length - tail)*across
    retained = 16384 + 32*(samples + exterior + past-first)
    sites = (past-first)*(traces[-1]-traces[0]+1)
    if not work.reserve(NativeCompartmentStage.STOCK_OPTICAL_TERMINALS,
            8192 + 512*samples + 32*(sites+exterior), retained + 32768 + 128*(samples+exterior+past-first),
            retain=retained):
        return None
    if source is not None:
        entrance = source[:front]
        exit_rgb = source[tail:]
        maxima = source[first:past, traces[0]:traces[-1]+1].max(axis=1)
        pixels = np.concatenate([row for _, x, left, right, _ in rays for row in (
            source[max(0, left-broad):left, x], source[right:right+broad, x])])
    else:
        if replay is None:
            raise ValueError('scan sequence lost its original terminal samples')
        entrance = _read_rgb(replay.entrance_rgb_hex, (front, across))
        exit_rgb = _read_rgb(replay.exit_rgb_hex, (length-tail, across))
        maxima = _read_rgb(replay.opaque_row_maxima_hex, (past-first,))
        pixels = _read_rgb(replay.front_rgb_hex, (samples,))
    # The leader alone says nothing about blank slots. A complete sequence
    # still requires both positive scene fronts per slot and connected walls.
    if (np.any(maxima > NATIVE_CODE) or np.any(exit_rgb < 65535-NATIVE_CODE)
            or np.count_nonzero(entrance.min(axis=(0, 1)) >= 65535-NATIVE_CODE) < 2
            or not _signed_faces(pixels, rays, length, kernels)):
        return None
    return ScanEndRead(faces, _rgb_bytes(pixels), _rgb_bytes(maxima), _rgb_bytes(entrance), _rgb_bytes(exit_rgb),
                       '' if replay is None else replay.leader_rgb_hex)
