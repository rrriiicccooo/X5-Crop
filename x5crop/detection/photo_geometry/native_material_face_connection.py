"""Bind two raw edge families to the same independently closed film face."""

from dataclasses import dataclass, replace
import math

import numpy as np
from scipy.ndimage import label

from ...domain import FiniteInterval, ObservationId
from ...run_local_identity import run_local_id
from .line_observations import PhysicalLineRegion
from .model import (
    MINIMUM_INDEPENDENT_SUPPORT_REGIONS, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC,
    SPATIAL_SUPPORT_REGION_COUNT, independent_spatial_support_count,
)
from .native_exterior_cross_support import NATIVE_CODE
from .native_film_material import _distance
from .robust_line_fit import intersect_physical_line_regions, physical_line_region_in_slopes
from .template_photo_support import native_sequence_projection


@dataclass(frozen=True, slots=True)
class NativeMaterialFaceSample:
    trace: int
    source_transition_ids: tuple[ObservationId, ...]
    observed_center_px: FiniteInterval
    minimum_signed_material_contrast_codes: float


@dataclass(frozen=True, slots=True)
class NativeMaterialFaceConnection:
    material_group_id: ObservationId
    original_edge_id: ObservationId
    material_edge_id: ObservationId
    increasing_side_dark: bool
    shared_native_region: PhysicalLineRegion
    samples: tuple[NativeMaterialFaceSample, ...]


@dataclass(slots=True)
class ExtendedMaterialCore:
    first_row: int
    mask: np.ndarray


def extend_material_core(pixels, barrier, edge_families, reference_planes, *, work_budget):
    """Grow measured support by color and actual connectivity inside original face limits."""
    width = pixels.shape[1]
    trace = FiniteInterval(-.5, width - .5)
    faces = tuple(native_sequence_projection(edge.effective_full_position_interval_px,
        edge.full_direction_interval_degrees, edge.reference_trace_px, edge.physical_line_region, trace)
        for edge in edge_families)
    first = math.floor(min(face.minimum for face in faces))
    stop = math.ceil(max(face.maximum for face in faces)) + 1
    if not 0 < first <= barrier.plan.first_row < barrier.plan.past_row <= stop < pixels.shape[0]:
        return None
    planes = np.asarray(reference_planes)
    sites = (stop-first)*width
    visits = (24 + 16*len(planes))*sites
    from .native_compartment_work import NativeCompartmentStage
    if not work_budget.reserve(NativeCompartmentStage.MATERIAL_FACE_CORE, visits,
            24 * sites + 24 * (stop - first) * min(32, width) * len(planes), retain=sites):
        return None
    values = pixels[first:stop]
    raw_same = np.empty(values.shape[:2], dtype=np.bool_)
    for x0 in range(0, width, 32):
        x1 = min(width, x0+32)
        raw_same[:, x0:x1] = _distance(values[:, x0:x1], planes) <= 0.0
    labelled, _ = label(raw_same)
    original = labelled[barrier.plan.first_row-first:barrier.plan.past_row-first]
    matches = np.unique(original[barrier.material_mask])
    if len(matches) != 1 or not matches[0]:
        return None
    return ExtendedMaterialCore(first, labelled == matches[0])


def _original_face_intersection(first, second):
    if first.physical_line_region is None or second.physical_line_region is None:
        return None
    region = intersect_physical_line_regions(first.physical_line_region, second.physical_line_region)
    for edge in (first, second):
        connection = edge.sequence_connection_constraint
        if region is not None and connection is not None:
            region = intersect_physical_line_regions(region, connection.original_physical_line_region)
    return region


def _edge_points(edge, transitions):
    originals = tuple(transitions.get(identity) for identity in edge.transition_ids)
    if not originals or any(point is None for point in originals):
        return {}
    by_trace = {point.trace_coordinate_px: point for point in originals}
    return by_trace if len(by_trace) == len(originals) else {}


def _observed_face(pixel_view, material_core, trace, positions, references, windows, gap, *, increasing_side_dark):
    first, stop = math.ceil(positions.minimum), math.floor(positions.maximum)+1
    before_after = max(windows) + gap
    radius_max = max(radius for radius, _ in references)
    if (not before_after <= first < stop <= len(pixel_view)-before_after
            or not radius_max <= trace < pixel_view.shape[1] - radius_max):
        return None
    begin, end = first - before_after, stop + before_after
    direction = 1 if increasing_side_dark else -1
    location = material_core.first_row
    mask = material_core.mask
    narrow = min(radius for radius, _ in references)
    measured = {}
    for radius, planes in references:
        samples = np.median(pixel_view[begin:end, trace-radius:trace+radius+1], axis=1)
        accepted = {}
        for y in range(first, stop):
            center = y - begin
            near = tuple(np.median(samples[center-gap-window:center-gap], axis=0) for window in windows)
            far = tuple(np.median(samples[center+gap:center+gap+window], axis=0) for window in windows)
            dark, photo = (far, near) if increasing_side_dark else (near, far)
            dark_dist = _distance(np.asarray(dark), planes)
            light_dist = _distance(np.asarray(photo), planes)
            if not (np.all(dark_dist <= NATIVE_CODE) and np.all(light_dist - dark_dist > NATIVE_CODE)):
                continue
            a, b = sorted((y + direction*gap, y + direction*(gap + min(windows))))
            a, b = max(0, a-location), min(b-location, len(mask))
            if a < b and mask[a:b, trace-narrow:trace+narrow+1].any():
                accepted[y] = float((light_dist - dark_dist).min())
        measured[radius] = accepted
    centers = sorted(set.intersection(*(set(hits) for hits in measured.values())))
    if not centers or centers[-1] - centers[0] + 1 != len(centers):
        return None
    return (FiniteInterval(centers[0]-.5, centers[-1]+.5),
            min(hits[center] for center in centers for hits in measured.values()))


def observe_native_material_face_connection(pixels, barrier, group_id, original, material_edge, transitions,
                                            references, query, *, increasing_side_dark, work_budget):
    """Measure a full common raw line without replacing either original family."""
    region = _original_face_intersection(original, material_edge)
    if region is None or len(references) < 2:
        return None
    originals, peers = _edge_points(original, transitions), _edge_points(material_edge, transitions)
    traces = tuple(sorted(originals.keys() | peers.keys()))
    comparable = tuple(sorted(originals.keys() & peers.keys()))
    if (not originals or not peers
            or independent_spatial_support_count(query.trace_positions_px, comparable) < MINIMUM_INDEPENDENT_SUPPORT_REGIONS
            or independent_spatial_support_count(query.trace_positions_px, traces) != SPATIAL_SUPPORT_REGION_COUNT):
        return None
    scale = query.boundary_axis_scale_px_per_mm.maximum
    gap = SPEC.transition_gap_px(scale)
    windows = SPEC.local_window_px(scale), SPEC.broad_material_window_px(scale)
    color_references = tuple((item.radius_px, np.asarray(item.planes)) for item in references)
    ranges = []
    for trace in traces:
        raw = tuple(family[trace] for family in (originals, peers) if trace in family)
        first = max(point.physical_position_interval_px.minimum for point in raw)
        last = min(point.physical_position_interval_px.maximum for point in raw)
        if first > last:
            return None
        ranges.append((trace, raw, FiniteInterval(first, last)))
    visits = sum(64 * (1 + math.ceil(interval.width)) * (max(windows) + gap)
        * sum(2*radius + 1 + len(planes) for radius, planes in color_references) for _, _, interval in ranges)
    from .native_compartment_work import NativeCompartmentStage
    retained = 4096 + 512 * len(ranges)
    samples = 1 + max(math.ceil(interval.width) for _, _, interval in ranges) + 2 * (max(windows) + gap)
    reserve = retained + 64 * samples * sum(2 * radius + 1 + len(planes) for radius, planes in color_references)
    if not work_budget.reserve(NativeCompartmentStage.MATERIAL_FACE_SAMPLE, visits, reserve, retain=retained):
        return None
    results = []
    for trace, raw, interval in ranges:
        fit = _observed_face(pixels, barrier, trace, interval, color_references, windows, gap,
                            increasing_side_dark=increasing_side_dark)
        if fit is None:
            return None
        observed, contrast = fit
        slope = FiniteInterval(min(vertex[1] for vertex in region.vertices), max(vertex[1] for vertex in region.vertices))
        ray = physical_line_region_in_slopes(((float(trace), observed),), slope, region.reference_trace_px)
        region = None if ray is None else intersect_physical_line_regions(region, ray)
        if region is None:
            return None
        results.append(NativeMaterialFaceSample(trace, tuple(point.transition_id for point in raw), observed, contrast))
    return NativeMaterialFaceConnection(group_id, original.observation_id, material_edge.observation_id,
        increasing_side_dark, region, tuple(results))


def extend_native_material_band_membership(bands, edges, face_connections):
    """Keep a measured same-face route through its own original raw edge."""
    identities = {(band.left_edge_observation_id, band.right_edge_observation_id) for band in bands}
    added = []
    parents = {}
    for band in bands:
        parents.setdefault(band.native_film_material_group_id, []).append(band)
    for link in face_connections:
        for donor in parents.get(link.material_group_id, ()):
            left_id, right_id = donor.left_edge_observation_id, donor.right_edge_observation_id
            if link.increasing_side_dark and link.material_edge_id == left_id:
                left_id = link.original_edge_id
            elif not link.increasing_side_dark and link.material_edge_id == right_id:
                right_id = link.original_edge_id
            else:
                continue
            key = left_id, right_id
            if key in identities:
                continue
            left, right = edges[left_id], edges[right_id]
            left_position, right_position = left.effective_full_position_interval_px, right.effective_full_position_interval_px
            lo = right_position.minimum - left_position.maximum
            hi = right_position.maximum - left_position.minimum
            if lo <= 0:
                continue
            source_traces = frozenset(identity for sample in link.samples for identity in sample.source_transition_ids)
            # The donor's optical material statistics continue to describe
            # this very component. The new raw role keeps its own measured IDs.
            chosen = (source_traces | frozenset(donor.transition_ids)).intersection(
                frozenset(left.transition_ids) | frozenset(right.transition_ids))
            if not chosen.intersection(left.transition_ids) or not chosen.intersection(right.transition_ids):
                continue
            identity = ObservationId(run_local_id('native-film-connected-face-band', *key, link.material_group_id))
            added.append(replace(donor, observation_id=identity,
                left_edge_observation_id=left_id, right_edge_observation_id=right_id,
                left_run_id=left.run_id, right_run_id=right.run_id, gap_interval_px=FiniteInterval(lo, hi),
                transition_ids=tuple(sorted(chosen, key=str)),
                continuous_support_fraction=min(left.continuous_support_fraction, right.continuous_support_fraction)))
            identities.add(key)
    return tuple(added)
