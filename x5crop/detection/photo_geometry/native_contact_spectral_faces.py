"""Verify separate scene flanks on one independently measured film stock."""

from dataclasses import dataclass

import numpy as np
from scipy.ndimage import label

from .broad_material_transition_measurement import broad_material_trace_support_qualified
from .model import NATIVE_CODE, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC
from .native_contact_source_faces import (
    NativeContactFaceSample, _contact_columns, _face_search_intervals,
)
from .native_film_material import _distance


@dataclass(frozen=True, slots=True)
class SpectralContactSites:
    trace: int
    first_column: int
    stock: np.ndarray
    scenes: np.ndarray


def _spectral_sites(plan, stock, scenes, trace):
    columns = _contact_columns(plan, trace)
    left, right = columns.start - plan.source_box.left, columns.stop - plan.source_box.left
    stripe, _ = label(stock[:, left:right])
    first, past = (cut - plan.source_box.top for cut in plan.core_interval)
    near = stripe[first:past, trace - columns.start]
    components = set(map(int, near)) - {0}
    if len(components) != 1:
        return None
    root, = components
    return SpectralContactSites(trace, columns.start, stripe == root, scenes[:, left:right])


def _flank_counts(mask):
    running = np.empty((mask.shape[0] + 1, mask.shape[1]), dtype=np.intp)
    running[0] = 0
    np.cumsum(mask, axis=0, dtype=np.intp, out=running[1:])
    return running


def _attached_cuts(plan, sites, scene, side, search_depth_px):
    cuts = _face_search_intervals(plan, sites.trace, side, search_depth_px)
    if not cuts:
        return np.empty((0, 2), dtype=np.intp)
    rows = np.asarray(cuts, dtype=np.intp) - plan.source_box.top
    short = plan.short_kernel
    stock = _flank_counts(sites.stock)
    photo = _flank_counts(sites.scenes == scene)
    first, second = (photo, stock) if side < 0 else (stock, photo)
    attached = ((first[rows] - first[rows-short] == short)
                & (second[rows+short] - second[rows] == short))
    possible_cuts, columns = np.nonzero(attached)
    return np.column_stack((rows[possible_cuts] + plan.source_box.top, columns + sites.first_column))


def _spectral_transition(rgb, short, long, planes, side):
    return spectral_face_contrast(rgb, short, long, planes, side) is not None


def spectral_face_contrast(rgb, short, long, planes, side):
    contrast = float("inf")
    for kernel in (short, long):
        left, right = np.median(rgb[long-kernel:long], axis=0), np.median(rgb[long:long+kernel], axis=0)
        stock, photo = (right, left) if side < 0 else (left, right)
        distance = _distance(np.stack((stock, photo)), planes)
        if distance[0] != 0.0 or distance[1] <= NATIVE_CODE:
            return None
        contrast = min(contrast, float(distance[1]))
    return contrast


def spectral_contact_candidates(plan, stock, scenes, scene_ids, search_depth_px):
    """Enumerate literal source reads where both original flanks touch their bodies."""
    sides = ([], [])
    for trace in plan.original_trace_positions:
        sites = _spectral_sites(plan, stock, scenes, trace)
        for results, side, scene in zip(sides, (-1, 1), scene_ids, strict=True):
            cuts = (np.empty((0, 2), dtype=np.intp) if sites is None
                    else _attached_cuts(plan, sites, scene, side, search_depth_px))
            results.append((trace, cuts))
    return tuple(tuple(items) for items in sides)


def _has_spectral_coverage(plan, selected):
    before, after = tuple({sample.registered_trace_px for sample in side} for side in selected)
    shared = before if plan.shared_face.polarity < 0 else after
    original = plan.original_trace_positions
    paired = tuple(trace for trace in original if trace in before and trace in after)
    return (shared == set(original) and len(original) - len(paired) <= SPEC.maximum_missing_lattice_steps
            and broad_material_trace_support_qualified(original, paired))


def measure_spectral_contact_faces(plan, window, candidate_sites, planes):
    """Retain original RGB at the first compatible contact on each actual ray."""
    box = plan.source_box
    short, long = plan.short_kernel, plan.long_kernel
    found = []
    for side, traces in zip((-1, 1), candidate_sites, strict=True):
        samples = []
        for trace, candidates in traces:
            for candidate in candidates:
                cut, coordinate = map(int, candidate)
                row, column = cut - box.top, coordinate - box.left
                rgb = window[row-long:row+long, column]
                if _spectral_transition(rgb, short, long, planes, side):
                    samples.append(NativeContactFaceSample(trace, coordinate, cut,
                        np.asarray(rgb, dtype="<u2").tobytes().hex()))
                    break
        found.append(tuple(samples))
    selected = tuple(found)
    return selected if _has_spectral_coverage(plan, selected) else None


def verify_spectral_contact_faces(plan, candidate_sites, planes, selected):
    """Recheck the exact signed cut and the common native stock component."""
    if len(selected) != 2 or not _has_spectral_coverage(plan, selected):
        return False
    short, long = plan.short_kernel, plan.long_kernel
    for side, candidates, samples in zip((-1, 1), candidate_sites, selected, strict=True):
        traces = tuple(sample.registered_trace_px for sample in samples)
        if traces != tuple(sorted(set(traces))):
            return False
        by_trace = dict(candidates)
        for sample in samples:
            at_trace = by_trace.get(sample.registered_trace_px)
            if (at_trace is None or not np.any(np.all(at_trace == (sample.cut_px, sample.measured_trace_px), axis=1))
                    or len(sample.original_rgb_hex) != 24 * long
                    or sample.original_rgb_hex.strip("0123456789abcdef")):
                return False
            rgb = np.frombuffer(bytes.fromhex(sample.original_rgb_hex), dtype="<u2").reshape(2 * long, 3)
            if not _spectral_transition(rgb, short, long, planes, side):
                return False
    return True
