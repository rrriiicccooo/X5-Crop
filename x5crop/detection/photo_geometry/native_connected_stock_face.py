"""Measure the registered face of a single-sided divider along its connected flank."""

import math

import numpy as np
from scipy.ndimage import label

from ...domain import FiniteInterval
from .model import PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC, SPATIAL_SUPPORT_REGION_COUNT, independent_spatial_support_count
from .native_compartment_work import NativeCompartmentStage
from .native_contact_spectral_faces import spectral_face_contrast
from .native_material_face_connection import (
    NativeMaterialFaceConnection, NativeMaterialFaceSample, _edge_points, _original_face_intersection,
)
from .robust_line_fit import intersect_physical_line_regions, physical_line_region_in_slopes


def connected_guard_cuts(mask, traces, gap, increasing_side_dark):
    """Every column must cross into the same open component exactly once."""
    height, width = mask.shape
    if not traces or not gap <= traces[0] <= traces[-1] < width-gap:
        return ()
    # Scan from photo toward stock. A hole surrounded by stock has no
    # connection to this flank and cannot be the end of the photo.
    stock = mask if increasing_side_dark else mask[::-1]
    components, _ = label(~stock)
    root = components[0, traces[0]]
    if (not root or np.any(components[-1] == root)
            or not np.all(components[0, traces[0]-gap:traces[-1]+gap+1] == root)):
        return ()
    cuts = []
    for trace in traces:
        columns = slice(trace-gap, trace+gap+1)
        attached = components[:, columns] == root
        exits = attached[:-1] & stock[1:, columns]
        if not np.all(exits.sum(axis=0) == 1):
            return ()
        positions = exits.argmax(axis=0) + 1
        if not increasing_side_dark:
            positions = height - positions
        if np.max(np.abs(np.diff(positions))) > 1:
            return ()
        cuts.append(tuple(map(int, positions)))
    return tuple(cuts)


def _signed_strip(mask, trace, cuts, rgb, planes, gap, radius, dark):
    # The whole connected boundary determines the envelope. Contrast only
    # corroborates its polarity, never selects a more favorable coordinate.
    strengths = []
    for index, cut in enumerate(cuts):
        x = trace-gap+index
        before, after = mask[cut-gap:cut, x], mask[cut:cut+gap, x]
        film, scene = (after, before) if dark else (before, after)
        if film.all() and not scene.any():
            values = tuple(spectral_face_contrast(rgb[index], gap, radius, hull, -1 if dark else 1)
                           for hull in planes)
            if all(value is not None for value in values):
                strengths.append(min(values))
    return min(strengths) if strengths else None


def connected_stock_face(pixels, guard, group, direct, peer, raw, references, query, dark, budget, *, stored=None):
    """Rebuild the complete contact, including every original cut and both spectral scales."""
    scale = query.boundary_axis_scale_px_per_mm.maximum
    gap, radius = SPEC.transition_gap_px(scale), SPEC.local_window_px(scale)//2
    traces = query.trace_positions_px
    sites = guard.material.size
    columns = len(traces)*(2*gap+1)
    facets = sum(len(r.planes) for r in references)
    retained = 8192 + columns*24*radius + 1024*len(traces)
    visits = 4096 + 64*sites + columns*(4096 + 512*radius + 512*facets)
    scratch = retained + 64*sites + 256*columns*radius + 256*facets
    if (not 0 < gap < radius or len(references) != 2
            or not budget.reserve(NativeCompartmentStage.MATERIAL_FACE_SAMPLE, visits, scratch, retain=retained)):
        return None, ''
    region = _original_face_intersection(direct, peer)
    first, second = _edge_points(direct, raw), _edge_points(peer, raw)
    if (region is None or tuple(sorted(first)) != traces or not second.keys() <= first.keys()
            or independent_spatial_support_count(traces, tuple(sorted(second))) != SPATIAL_SUPPORT_REGION_COUNT):
        return None, ''
    cuts = connected_guard_cuts(guard.material, traces, gap, dark)
    if not cuts or any(min(row) < radius or max(row)+radius > len(guard.material) for row in cuts):
        return None, ''
    if pixels is None:
        if not isinstance(stored, str) or len(stored) != columns*24*radius:
            raise ValueError('connected stock face lost its original spectral strip')
        samples = np.frombuffer(bytes.fromhex(stored), dtype='<u2').reshape(len(traces), 2*gap+1, 2*radius, 3)
    else:
        samples = np.asarray([[pixels[guard.first+cut-radius:guard.first+cut+radius, trace-gap+j]
                               for j, cut in enumerate(row)] for trace, row in zip(traces, cuts, strict=True)], dtype='<u2')
    encoded = samples.tobytes().hex()
    planes = tuple(np.asarray(r.planes) for r in references)
    result = []
    for trace, row, strip in zip(traces, cuts, samples, strict=True):
        original = (first[trace], second[trace]) if trace in second else (first[trace],)
        measured = FiniteInterval(guard.first+min(row)-1., float(guard.first+max(row)))
        if any(measured.minimum < math.ceil(point.physical_position_interval_px.minimum)-.5
               or measured.maximum > math.floor(point.physical_position_interval_px.maximum)+.5
               for point in original):
            return None, encoded
        contrast = _signed_strip(guard.material, trace, row, strip, planes, gap, radius, dark)
        if contrast is None:
            return None, encoded
        slopes = [vertex[1] for vertex in region.vertices]
        ray = physical_line_region_in_slopes(((float(trace), measured),),
            FiniteInterval(min(slopes), max(slopes)), region.reference_trace_px)
        region = None if ray is None else intersect_physical_line_regions(region, ray)
        if region is None:
            return None, encoded
        result.append(NativeMaterialFaceSample(trace, tuple(p.transition_id for p in original), measured, contrast))
    return NativeMaterialFaceConnection(group, direct.observation_id, peer.observation_id,
                                        dark, region, tuple(result)), encoded
