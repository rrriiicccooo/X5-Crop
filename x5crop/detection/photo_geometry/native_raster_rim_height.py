"""Measure opposing stock/scene edges within an independently identified raster compartment."""

from dataclasses import dataclass
import math

import numpy as np

from ...domain import ObservationId
from .model import NATIVE_CODE, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC
from .native_aperture_rim import (
    NativeRimHeightAttempt, NativeRimHeightRead, _paired_rim_height, _RimConnectionWorkBound,
    _read_rim_contact, _rim_material, native_rim_rgb_profiles,
)
from .native_clipped_optical_ordinals import _read_rgb, _rgb_bytes
from .native_compartment_work import NativeCompartmentStage as Stage
from .native_film_material import _distance
from .native_rim_types import NativeRimRayPair, NativeRimRead
from .native_stock_raster_boundary import _scanner_stock_contact


@dataclass(frozen=True, slots=True)
class _RimPlan:
    length: int
    depth: int
    kernels: tuple[int, int, int]
    scanner_increasing: bool
    scanner_rgb: tuple[int, int, int]


def _stock_run(column, scanner, plan, planes):
    """Find only the first stock body touching this edge. Raw gaps still need an RGB connection."""
    local, _, gap = plan.kernels
    mask = _distance(column, planes) == 0.
    first = 0
    if scanner:
        first = _scanner_stock_contact(column, mask, plan.scanner_rgb, plan.kernels, continuous_edge=True)
        if not first:
            return None
    if not mask[first:first+gap].all():
        return None
    runs = np.flatnonzero(np.diff(np.r_[False, mask, False])).reshape(-1, 2)
    past = first
    for start, stop in runs:
        if start > past + gap:
            break
        if stop-start >= gap:
            past = int(stop)
    if local <= past <= plan.depth-local:
        return first, past
    return None


def _read_edge(pixels, trace, increasing, plan, references, work, saved):
    local, _, gap = plan.kernels
    depth = plan.depth
    raw = references[0][1]
    keep = 4096 + 12*depth
    if not work.reserve(Stage.STOCK_OPTICAL_RIM, 4096 + depth*(128 + 32*len(raw)),
                        keep + (192 + 16*len(raw))*depth, retain=keep):
        return NativeRimRead('', '', None, budget_limited=True)
    if pixels is None:
        if saved is None:
            raise ValueError("raster height lost its original column")
        column = _read_rgb(saved.original_column_hex, (depth,))
    else:
        oriented = pixels[:, ::-1] if increasing else pixels
        column = oriented[trace, :depth]
    column_hex = _rgb_bytes(column)
    scanner = increasing == plan.scanner_increasing
    run = _stock_run(column, scanner, plan, raw)
    if run is None:
        return NativeRimRead(column_hex, '', None)

    first, high = run
    rows = high + local
    radius = references[-1][0]
    sites = rows*(2*radius+1)
    facets = sum(len(planes) for _, planes in references)
    keep = 4096 + 12*sites
    visits = 8192 + 160*sites + 32*facets*rows + 128*(2*gap+1)*(local+facets)
    temporary = keep + 96*sites + 16*facets*rows
    if not work.reserve(Stage.STOCK_OPTICAL_RIM, visits, temporary, retain=keep):
        return NativeRimRead(column_hex, '', None, budget_limited=True)
    if pixels is None:
        patch = _read_rgb(saved.original_patch_hex, (rows, 2*radius+1))
        if not np.array_equal(column[:rows], patch[:, radius]):
            raise ValueError("raster height changed its measured central ray")
    else:
        patch = oriented[trace-radius:trace+radius+1, :rows].transpose(1, 0, 2)
    patch_hex = _rgb_bytes(patch)
    profiles = native_rim_rgb_profiles(patch, references)
    stock = _rim_material(profiles, references)

    def component_labels():
        from scipy.ndimage import label

        if not work.reserve(Stage.STOCK_OPTICAL_RIM_CONNECTION, (96+32*facets)*sites,
                            temporary + (96+16*max(len(p) for _, p in references))*sites):
            raise _RimConnectionWorkBound
        mask = _rim_material((patch,)*len(references), references)
        return label(mask, structure=np.ones((3, 3), dtype=np.uint8))[0]

    contact = None
    if scanner or stock[:gap].all():
        try:
            contact = _read_rim_contact(0, first, profiles, stock, radius, references, plan.kernels,
                component_labels, increasing, plan.length, original_ray=column[:rows],
                scanner_floor=np.asarray(plan.scanner_rgb, dtype=np.int32)-NATIVE_CODE)
        except _RimConnectionWorkBound:
            return NativeRimRead(column_hex, patch_hex, None, budget_limited=True)
    if contact is not None and (abs(contact.material_run[0]-first) > gap
                                or abs(contact.material_run[1]-high) > gap):
        contact = None
    return NativeRimRead(column_hex, patch_hex, contact)


def _measure_set(pixels, traces, plan, references, work, previous):
    if pixels is None and (previous is None or tuple(row.trace for row in previous) != traces):
        raise ValueError("raster height changed its complete registered measurement")
    rays = []
    for index, trace in enumerate(traces):
        saved = (None, None) if pixels is not None else (previous[index].top, previous[index].bottom)
        top, bottom = (_read_edge(pixels, trace, bool(side), plan, references, work, item)
                       for side, item in enumerate(saved))
        rays.append(NativeRimRayPair(trace, top, bottom))
    return tuple(rays)


def _fit(rays, template, plan):
    if any(r.top.budget_limited or r.bottom.budget_limited for r in rays):
        return None
    return _paired_rim_height(rays, tuple(r.trace for r in rays), template, plan, require_unpaired_consistency=True)


def measure_raster_rim_height(pixels, query, transverse, cross_traces, extents, reach, template, contact,
                              planes, kernels, work, *, replay=None):
    """Read all internal compartments. A single missing pair can trigger one full half-step grid."""
    prior = template.frame_height_px
    local, broad, gap = kernels
    radii = (0, (local-1)//2, (broad-1)//2)
    if (prior is None or not cross_traces or not 0 < gap <= radii[1] < radii[2]
            or len(extents) < 3 or len(planes) != len(radii)):
        return None
    depth = math.ceil(transverse-prior.minimum) + broad
    if depth < 2*local or 2*depth >= transverse:
        return None
    n, count = len(cross_traces), len(extents)
    visits = 8192 + 128*n*count
    keep = 8192 + 2048*(count+2*n)
    if not work.reserve(Stage.STOCK_OPTICAL_RIM_PLAN, visits, keep+8192+2048*n, retain=keep):
        return None
    plan = _RimPlan(transverse, depth, kernels, not contact.raster_increasing, contact.opposite_exterior_rgb)
    references = tuple(zip(radii, planes, strict=True))
    attempts = []
    limited = False
    prior_reads = iter(replay.attempts if replay is not None else ())
    for ordinal, extent in enumerate(extents[1:-1], 2):
        traces = tuple(t for t in cross_traces if extent.maximum-reach < t-radii[2]-.5
                       and t+radii[2]+.5 < extent.minimum+reach)
        if len(traces) < 2*SPEC.maximum_missing_lattice_steps + 3:
            continue
        # Reserve both line fits before taking any contact in this compartment.
        k = len(traces)
        if not work.reserve(Stage.STOCK_OPTICAL_RIM_PLAN, 4096+256*(k*k+(2*k-1)**2), 8192+2048*k):
            return NativeRimHeightRead(tuple(attempts), (), None)
        old = next(prior_reads, None)
        if pixels is None and (old is None or old.physical_ordinal != ordinal):
            raise ValueError("raster height lost an interior photo")
        original = _measure_set(pixels, traces, plan, references, work, None if old is None else old.original_rays)
        height = _fit(original, template, plan)
        extra = ()
        missing = sum(r.top.contact is None or r.bottom.contact is None for r in original)
        if (height is None and missing == SPEC.maximum_missing_lattice_steps
                and not any(r.top.budget_limited or r.bottom.budget_limited for r in original)
                and all(b-a >= 2 for a, b in zip(traces, traces[1:]))):
            midpoints = tuple((a+b)//2 for a, b in zip(traces, traces[1:]))
            extra = _measure_set(pixels, midpoints, plan, references, work,
                                 None if old is None else old.supplemental_rays)
            height = _fit(tuple(sorted((*original, *extra), key=lambda r: r.trace)), template, plan)
        limited |= any(r.top.budget_limited or r.bottom.budget_limited for r in (*original, *extra))
        attempts.append(NativeRimHeightAttempt(ordinal, original, height, extra))
    qualified = tuple(a for a in attempts if a.measured_height_px is not None)
    ids, height = (), None
    if not limited and len(qualified) == 1:
        chosen, = qualified
        ids = tuple(ObservationId(f'{query.query_id}:raster-rim:{chosen.physical_ordinal}:{side}')
                    for side in ('top', 'bottom'))
        height = chosen.measured_height_px
    result = NativeRimHeightRead(tuple(attempts), ids, height)
    if pixels is None and result != replay:
        raise ValueError("raster height changed its measured contacts, scope or supporting observations")
    return result
