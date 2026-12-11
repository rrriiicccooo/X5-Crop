"""Measure a leading aperture alternative beyond a separate native dark plate."""

import math

import numpy as np
from scipy.ndimage import label
from scipy.spatial import ConvexHull, QhullError

from ...domain import FiniteInterval, ObservationId
from ...run_local_identity import run_local_id
from .broad_material_transition_measurement import broad_material_trace_support_qualified
from .interval_math import intersect
from .model import BoundaryAxis, BoundaryEvidenceState, BoundaryRole
from .model import PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC
from .model import SPATIAL_SUPPORT_REGION_COUNT
from .native_exterior_cross_support import NATIVE_CODE
from .observation_types import (
    BoundaryEdgeMeasurementBasis,
    NativeLeadingMaterialSupport,
    NativeLeadingMaterialTrace,
    OuterMaterialBoundaryObservation,
)
from .trace_support import source_spanning_continuous_trace_support


def _by_trace(edge, points):
    return {
        points[str(identity)].trace_coordinate_px: points[str(identity)]
        for identity in edge.transition_ids
    }


def _oriented(position, direction, normal_length):
    if direction > 0:
        return position
    return FiniteInterval(
        normal_length - 1 - position.maximum,
        normal_length - 1 - position.minimum,
    )


def _union(intervals):
    return FiniteInterval(
        min(interval.minimum for interval in intervals),
        max(interval.maximum for interval in intervals),
    )


def _rgb_rows(profile, windows):
    return tuple(
        tuple(map(float, np.median(profile[first:stop], axis=0)))
        for first, stop in windows
    )


def _face_windows(outer_position, inner_position, gap, windows, normal_length):
    a = math.floor(outer_position.minimum) - gap
    b = math.ceil(outer_position.maximum) + gap
    c = math.floor(inner_position.minimum) - gap
    d = math.ceil(inner_position.maximum) + gap
    largest = max(windows)
    # Two disjoint short reference windows are required.  A longer probe may
    # share some interior rows while staying entirely inside the same material.
    if (a - largest < 0 or d + largest > normal_length
            or c - b < max(2 * min(windows), largest)):
        return None
    return (
        tuple((a - n, a) for n in windows),
        tuple((b, b + n) for n in windows),
        tuple((c - n, c) for n in windows),
        tuple((d, d + n) for n in windows),
    )


def _distances(rgb, planes):
    normals = planes[:, :3]
    offset = planes[:, 3] - NATIVE_CODE * np.abs(normals).sum(axis=1)
    return tuple(map(float, np.max(np.array(rgb) @ normals.T + offset, axis=1)))


def _positive_faces(distances):
    outside, first_inner, last_inner, inside = distances
    return (
        min(outside) > 0.0 and max(first_inner) <= 0.0
        and max(last_inner) <= 0.0 and min(inside) > 0.0
    )


def _native_plate_front(pixels, traces, radius, row_range):
    first, last = row_range
    left, right = traces[0] - radius, traces[-1] + radius + 1
    page = pixels[first:last, left:right]
    components, _ = label((page <= NATIVE_CODE).all(axis=2))
    connected = components == components[0, 0]
    if components[0, 0] == 0 or not connected[0].all():
        return {}
    exits = np.argmax(~connected, axis=0)
    fronts = {}
    for trace in traces:
        columns = range(trace - radius - left, trace + radius - left + 1)
        if any(exits[x] == 0 or connected[exits[x]:, x].any() for x in columns):
            continue
        fronts[trace] = FiniteInterval(
            first + int(min(exits[x] for x in columns)) - 0.5,
            first + int(max(exits[x] for x in columns)) + 0.5,
        )
    return fronts


def _registered_leading_plate_faces(observations, direct_bands, traces, direction):
    faces = tuple(sorted((
        edge for edge in observations
        if edge.measurement_basis == BoundaryEdgeMeasurementBasis.DIRECT_TRACE
        and broad_material_trace_support_qualified(traces, edge.trace_coordinates_px)
        and source_spanning_continuous_trace_support(traces, edge.trace_coordinates_px, spec=SPEC)
    ), key=lambda edge: direction * edge.canonical_position_px))
    if len(faces) < 2:
        return None
    first, last = faces[:2]
    if (BoundaryRole.END not in first.qualified_anchor_roles
            or BoundaryRole.START not in last.qualified_anchor_roles
            or intersect(first.effective_full_position_interval_px, last.effective_full_position_interval_px) is not None
            or len(faces) > 2 and intersect(
                last.effective_full_position_interval_px, faces[2].effective_full_position_interval_px,
            ) is not None):
        return None
    native_pair = (first.observation_id, last.observation_id)
    if direction < 0:
        native_pair = native_pair[::-1]
    matches = tuple(band for band in direct_bands
        if band.evidence_state == BoundaryEvidenceState.SUPPORT
        and band.material_support_region_count == SPATIAL_SUPPORT_REGION_COUNT
        and (band.left_edge_observation_id, band.right_edge_observation_id) == native_pair)
    if len(matches) > 1:
        return None
    return (None if not matches else matches[0]), first, last


def observe_native_leading_material(
    field, query, direct_bands, observations, points, *, direction,
    maximum_material_width_px, work_budget,
):
    """Keep the original dark face and every independently tested inner edge."""
    if field.source_rgb.dtype != np.uint16:
        return ()
    pixels = field.source_rgb
    if query.boundary_axis == BoundaryAxis.X:
        pixels = pixels.transpose(1, 0, 2)
    if direction < 0:
        pixels = pixels[::-1]
    normal_length, trace_length = pixels.shape[:2]
    traces = query.trace_positions_px
    if not traces:
        return ()
    normal_scale = query.boundary_axis_scale_px_per_mm.maximum
    trace_scale = query.trace_axis_scale_px_per_mm.maximum
    radius = (SPEC.local_window_px(trace_scale) - 1) // 2
    windows = (SPEC.local_window_px(normal_scale), SPEC.broad_material_window_px(normal_scale))
    gap = SPEC.transition_gap_px(normal_scale)
    if traces[0] < radius or traces[-1] + radius >= trace_length:
        return ()

    by_id = {edge.observation_id: edge for edge in observations}
    plate_faces = _registered_leading_plate_faces(observations, direct_bands, traces, direction)
    if plate_faces is None:
        return ()
    band, first, exterior = plate_faces
    outer_full = _oriented(exterior.effective_full_position_interval_px, direction, normal_length)
    gaps = {}
    for edge in observations:
        if (edge.measurement_basis not in (
                BoundaryEdgeMeasurementBasis.BROAD_MATERIAL_TRACE,
                BoundaryEdgeMeasurementBasis.DIRECT_TRACE,
                BoundaryEdgeMeasurementBasis.DIRECT_WITH_AGGREGATE,
            )
                or BoundaryRole.START not in edge.qualified_anchor_roles
                or not source_spanning_continuous_trace_support(traces, edge.trace_coordinates_px, spec=SPEC)):
            continue
        inner_full = _oriented(edge.effective_full_position_interval_px, direction, normal_length)
        signed_gap = FiniteInterval(inner_full.minimum - outer_full.maximum, inner_full.maximum - outer_full.minimum)
        if 2 * windows[0] <= signed_gap.minimum <= signed_gap.maximum <= maximum_material_width_px:
            gaps[edge.observation_id] = signed_gap
    if not gaps:
        return ()

    begin_raw = _by_trace(first, points)
    exterior_raw = _by_trace(exterior, points)
    broad_raws = {identity: _by_trace(by_id[identity], points) for identity in gaps}
    plans = {}
    all_x = {trace for group in broad_raws.values() for trace in group}
    old_band_ids = None if band is None else frozenset(band.transition_ids)
    for trace in sorted(begin_raw.keys() & exterior_raw.keys()):
        low, high = begin_raw[trace], exterior_raw[trace]
        if old_band_ids is not None and (low.transition_id not in old_band_ids or high.transition_id not in old_band_ids):
            continue
        lo = _oriented(low.physical_position_interval_px, direction, normal_length)
        hi = _oriented(high.physical_position_interval_px, direction, normal_length)
        a, b = math.floor(lo.maximum) + 1, math.ceil(hi.minimum)
        if not 0 <= a < b - 1 < normal_length:
            continue
        plans[trace] = (a, b)
    if not broad_material_trace_support_qualified(traces, tuple(plans)):
        return ()
    front_read = (
        min(b for _, b in plans.values()) - max(windows) - gap,
        math.ceil(outer_full.maximum) + 2 * max(windows) + gap,
    )
    if not 0 <= front_read[0] < front_read[1] <= normal_length:
        return ()
    # Admit the full planned raster and metadata before reading either.
    core_values = sum(b - a for a, b in plans.values()) * (2 * radius + 1) * 3
    wide_sample_values = len(all_x) * (2 * radius + 1) * 3 * normal_length
    front_area = (front_read[1] - front_read[0]) * (traces[-1] - traces[0] + 2 * radius + 1)
    readings = len(gaps) * len(all_x)
    from .native_compartment_work import NativeCompartmentStage
    if not work_budget.reserve(NativeCompartmentStage.LEADING_MATERIAL,
            8 * core_values + 64 * wide_sample_values + 32768 * readings + 64 * front_area,
            64 * normal_length + 8192 * readings + 32 * front_area,
            retain=8192 + 4096 * readings):
        return ()

    plate_traces = []
    for trace, (a, b) in plans.items():
        material = pixels[a:b, trace - radius:trace + radius + 1]
        low_value, high_value = int(material.min()), int(material.max())
        if high_value > NATIVE_CODE:
            return ()
        plate_traces.append((trace, begin_raw[trace].transition_id, exterior_raw[trace].transition_id,
                             (a, b), low_value, high_value))
    fronts = _native_plate_front(pixels, traces, radius, front_read)
    if (not broad_material_trace_support_qualified(traces, tuple(fronts))
            or any(trace not in fronts or intersect(
                _oriented(point.physical_position_interval_px, direction, normal_length),
                fronts[trace],
            ) is None for trace, point in exterior_raw.items())):
        return ()

    profiles = {}
    positions = {}
    common_cores = {}
    for trace in sorted(all_x):
        if trace not in fronts:
            continue
        recorded = exterior_raw.get(trace)
        outer_position = fronts[trace] if recorded is None else _oriented(
            recorded.physical_position_interval_px, direction, normal_length,
        )
        inner_position = _union(tuple(
            _oriented(group[trace].physical_position_interval_px, direction, normal_length)
            for group in broad_raws.values() if trace in group
        ))
        faces = _face_windows(outer_position, inner_position, gap, windows, normal_length)
        if faces is None:
            continue
        profile = np.median(pixels[:, trace - radius:trace + radius + 1], axis=1)
        profiles[trace] = profile
        positions[trace] = outer_position
        core_windows = (faces[1][0], faces[2][0])
        common_cores[trace] = (core_windows, _rgb_rows(profile, core_windows))
    if not broad_material_trace_support_qualified(traces, tuple(common_cores)):
        return ()
    planes_by_trace = {}
    for trace in common_cores:
        reference = [color for other_trace, (_, colors) in common_cores.items() if other_trace != trace for color in colors]
        try:
            planes_by_trace[trace] = ConvexHull(reference).equations
        except (ValueError, QhullError):
            return ()

    associated_ids = tuple(sorted(gaps, key=str))
    band_id = None if band is None else band.observation_id
    plate_ids = (first.observation_id, exterior.observation_id)
    group_id = ObservationId(run_local_id("native-leading-material", band_id or plate_ids, associated_ids))
    authorities = []
    for identity in associated_ids:
        readings = []
        accepted = []
        for trace, point in sorted(broad_raws[identity].items()):
            if trace not in profiles:
                continue
            outer_position = positions[trace]
            inner_position = _oriented(point.physical_position_interval_px, direction, normal_length)
            faces = _face_windows(outer_position, inner_position, gap, windows, normal_length)
            if faces is None:
                continue
            rgb = tuple(_rgb_rows(profiles[trace], face) for face in faces)
            planes = planes_by_trace[trace]
            distances = tuple(_distances(values, planes) for values in rgb)
            if _positive_faces(distances):
                accepted.append(trace)
            core_windows, core_rgb = common_cores[trace]
            recorded = exterior_raw.get(trace)
            readings.append(NativeLeadingMaterialTrace(
                trace, None if recorded is None else recorded.transition_id, point.transition_id,
                None if recorded is None else recorded.physical_position_interval_px,
                _oriented(fronts[trace], direction, normal_length), point.physical_position_interval_px,
                core_windows, core_rgb, tuple(tuple(map(float, plane)) for plane in planes), rgb, distances,
            ))
        paired = tuple(accepted)
        if (not broad_material_trace_support_qualified(traces, paired)
                or not source_spanning_continuous_trace_support(traces, paired, spec=SPEC)):
            continue
        support = NativeLeadingMaterialSupport(
            field.source_id, query.query_id, band_id, plate_ids, direction, normal_length, radius, windows,
            tuple(plate_traces), front_read,
            tuple((trace, _oriented(front, direction, normal_length)) for trace, front in fronts.items()),
            associated_ids, tuple(readings), paired,
        )
        authorities.append(OuterMaterialBoundaryObservation(
            ObservationId(run_local_id("outer-material-boundary", group_id, identity)),
            group_id, BoundaryRole.START, identity, exterior.observation_id, (), (), (),
            gaps[identity], SPATIAL_SUPPORT_REGION_COUNT, True, native_leading_material=support,
        ))
    return tuple(authorities)
