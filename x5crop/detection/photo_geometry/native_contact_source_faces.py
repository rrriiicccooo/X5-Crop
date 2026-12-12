"""Read the actual faces on either side of a connected piece of stock."""

from dataclasses import dataclass, replace
import math

import numpy as np
from scipy.ndimage import label

from ...domain import Box
from .broad_material_transition_measurement import broad_material_trace_support_qualified
from .model import NATIVE_CODE, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC, SPATIAL_SUPPORT_REGION_COUNT


@dataclass(frozen=True, slots=True)
class NativeContactFaceSample:
    registered_trace_px: int
    measured_trace_px: int
    cut_px: int
    original_rgb_hex: str


def source_contact_scenes(plan, classified):
    """Keep one piece of stock and the original occupied bodies on each side."""
    box = plan.source_box
    low, high = plan.core_interval
    band = slice(low - box.top, high - box.top)
    components, _ = label(classified[band])
    choices = set.intersection(*(set(components[:, trace - box.left])
                                 for trace in plan.original_trace_positions)) - {0}
    if len(choices) != 1:
        return None
    labels, _ = label(classified)
    root = int(labels[band][components == next(iter(choices))][0])
    stock = labels == root
    scenes, _ = label(~stock)
    by_side = ({}, {})
    for witness in plan.scene_cells:
        cell = witness.box
        side = 0 if cell.bottom <= low else 1 if cell.top >= high else None
        if side is None:
            continue
        patch = scenes[cell.top - box.top:cell.bottom - box.top, cell.left - box.left:cell.right - box.left]
        scene = int(patch[0, 0])
        if scene and np.all(patch == scene):
            by_side[side].setdefault(scene, {}).setdefault(witness.spatial_region, witness.content_observation_id)
    qualified = tuple(tuple((scene, tuple(witnesses[region] for region in range(SPATIAL_SUPPORT_REGION_COUNT)))
                      for scene, witnesses in side.items() if len(witnesses) == SPATIAL_SUPPORT_REGION_COUNT)
                      for side in by_side)
    if any(len(item) != 1 for item in qualified):
        return None
    (before, before_ids), (after, after_ids) = (item[0] for item in qualified)
    if before == after or set(before_ids) & set(after_ids):
        return None
    return stock, scenes, (before, after), (before_ids, after_ids)


def _face_search_intervals(plan, trace, side, maximum_gap):
    registered_faces = plan.left_faces if side < 0 else plan.right_faces
    faces = (plan.shared_face,) if side == plan.shared_face.polarity else registered_faces
    intervals = tuple(ray.position_px for face in faces for ray in face.rays if ray.trace_px == trace)
    if not intervals and faces != registered_faces:
        intervals = tuple(ray.position_px for face in registered_faces for ray in face.rays if ray.trace_px == trace)
    low, high = plan.core_interval
    if intervals:
        begin = math.ceil(min(interval.minimum for interval in intervals) + .5)
        end = math.floor(max(interval.maximum for interval in intervals) + .5)
    else:
        begin, end = (math.ceil(low - maximum_gap), low) if side < 0 else (high, math.floor(high + maximum_gap))
    begin = max(begin, plan.source_box.top + plan.long_kernel)
    end = min(end, plan.source_box.bottom - plan.long_kernel)
    if side < 0:
        end = min(end, low)
    else:
        begin = max(begin, high)
    return tuple(cut for cut in range(begin, end + 1)
                 if not intervals or any(interval.contains(cut - .5) for interval in intervals))


def _contact_columns(plan, trace):
    first = max(plan.source_box.left, trace - plan.stride // 2)
    past = min(plan.source_box.right, trace + plan.stride // 2 + 1)
    return range(first, past)


def source_contact_face_visit_bound(plan, maximum_gap):
    box = plan.source_box
    full = replace(plan, source_box=Box(box.left, 0, box.right, plan.source_shape[0]))
    cuts = sum(len(_face_search_intervals(full, trace, side, maximum_gap)) * len(_contact_columns(full, trace))
               for side in (-1, 1) for trace in plan.original_trace_positions)
    return 8192 + cuts * (64 + 24 * (plan.short_kernel + plan.long_kernel))


def _flank_attached(stock, scenes, scene, cut, column, side, short):
    lower, upper = slice(cut - short, cut), slice(cut, cut + short)
    inside, outside = (upper, lower) if side < 0 else (lower, upper)
    return stock[inside, column].all() and np.all(scenes[outside, column] == scene)


def _full_native_sign(rgb, short, long, side):
    for kernel in (short, long):
        lower, upper = rgb[long - kernel:long], rgb[long:long + kernel]
        transition = side * (upper.sum(axis=0, dtype=np.int64) - lower.sum(axis=0, dtype=np.int64))
        if np.any(transition <= kernel * NATIVE_CODE):
            return False
    return True


def _source_contact_face_support(plan, side, samples):
    measured = tuple(sample.registered_trace_px for sample in samples)
    traces = plan.original_trace_positions
    if measured == traces:
        return True
    if side == plan.shared_face.polarity or not broad_material_trace_support_qualified(traces, measured):
        return False
    # The opposite face already has an original position on every trace.
    # In a few isolated tiles the signed RGB contrast cannot be repeated.
    # Keep those original positions and use only the observed sign elsewhere
    # to corroborate the continuous stock between the two original faces.
    registered = plan.left_faces if side < 0 else plan.right_faces
    if {ray.trace_px for face in registered for ray in face.rays} != set(traces):
        return False
    present = set(measured)
    ranks = tuple(index for index, trace in enumerate(traces) if trace in present)
    maximum = SPEC.maximum_missing_lattice_steps
    return (len(ranks) == len(measured) and tuple(trace for trace in traces if trace in present) == measured
            and ranks[0] <= maximum and len(traces) - 1 - ranks[-1] <= maximum
            and all(after - before <= maximum + 1 for before, after in zip(ranks, ranks[1:])))


def observe_source_contact_face(plan, window, stock, scenes, scene, side, maximum_gap):
    box = plan.source_box
    short, long = plan.short_kernel, plan.long_kernel
    samples = []
    for trace in plan.original_trace_positions:
        for cut in _face_search_intervals(plan, trace, side, maximum_gap):
            row = cut - box.top
            for coordinate in _contact_columns(plan, trace):
                column = coordinate - box.left
                if not _flank_attached(stock, scenes, scene, row, column, side, short):
                    continue
                original = window[row-long:row+long, column]
                if _full_native_sign(original, short, long, side):
                    saved = np.asarray(original, dtype='<u2').tobytes().hex()
                    samples.append(NativeContactFaceSample(trace, coordinate, cut, saved))
                    break
            else:
                continue
            break
    return tuple(samples) if _source_contact_face_support(plan, side, samples) else ()


def verify_source_contact_face(plan, stock, scenes, scene, side, maximum_gap, samples):
    box = plan.source_box
    short, long = plan.short_kernel, plan.long_kernel
    if not _source_contact_face_support(plan, side, samples):
        return False
    for sample in samples:
        trace, cut, coordinate = sample.registered_trace_px, sample.cut_px, sample.measured_trace_px
        if (cut not in _face_search_intervals(plan, trace, side, maximum_gap)
                or coordinate not in _contact_columns(plan, trace)
                or not _flank_attached(stock, scenes, scene, cut - box.top, coordinate - box.left, side, short)):
            return False
        encoded = sample.original_rgb_hex
        if len(encoded) != 24 * long or encoded.strip('0123456789abcdef'):
            return False
        rgb = np.frombuffer(bytes.fromhex(encoded), dtype='<u2').reshape(2 * long, 3)
        if not _full_native_sign(rgb, short, long, side):
            return False
    return True
