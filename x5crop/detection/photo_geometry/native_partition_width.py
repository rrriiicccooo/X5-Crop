"""Independent source widths between signed scan-wide stock-to-photo transitions."""

from dataclasses import dataclass, replace
from itertools import product

import numpy as np

from ...domain import FiniteInterval, ObservationId
from .model import NATIVE_CODE, SPATIAL_SUPPORT_REGION_COUNT, spatial_support_region_index
from .native_clipped_optical_ordinals import _read_rgb, _rgb_bytes
from .native_compartment_work import NativeCompartmentStage
from .native_contact_separator import (
    _observe_stock_color, reserve_spectral_contact_core, spectral_contact_core_preflight,
)
from .native_film_material import _distance
from .native_optical_compartments import OpticalStockCorePlan, optical_stock_wall
from .native_stock_partition import _stock_trace_sampling, _twice_stripe_medians
from .template_frame_width import DirectFrameWidthObservation, NativeCompartmentWidthEvidence


@dataclass(frozen=True, slots=True)
class PartitionFaceRead:
    first: int
    past: int
    original_rgb_hex: str
    transition_rows: tuple[int | None, ...]
    position_px: FiniteInterval | None


@dataclass(frozen=True, slots=True)
class PartitionWidthRead:
    faces: tuple[PartitionFaceRead, ...]
    evidence: NativeCompartmentWidthEvidence | None

    def __post_init__(self):
        if (len(self.faces) > 4 or any(f.first < 0 or f.past <= f.first or not f.original_rgb_hex for f in self.faces)
                or any(a.past >= b.first for a, b in zip(self.faces, self.faces[1:]))
                or self.evidence is not None and (len(self.faces) != 4 or len(self.evidence.pairs) != 2
                    or len(self.evidence.separator_material_ids) != 4 or any(f.position_px is None for f in self.faces))):
            raise ValueError("partition width requires four ordered disjoint original cuts")


def _face_plan(bounds, shape, kernels, reserved):
    """Only the leading two complete exposures, each followed by a measured wall."""
    local, broad, step = kernels
    if len(bounds) < 3 or local % step or broad % step:
        return ()
    cuts = []
    for box in (item.extent for item in bounds[:2]):
        before = (box.top // step - 1) * step
        after = ((box.bottom + step-1) // step + 1) * step
        # Use the full broad contact window, stopping before any registered
        # wall or calibration pixels. A partial local kernel is never enough.
        low = max([0, before-broad, *(b for a, b in reserved if a < before)])
        high = min([shape[0], after+broad, *(a for a, b in reserved if b > after)])
        cuts.extend((((low+step-1)//step*step, before), (after, high//step*step)))
    if (any(b-a < local for a, b in cuts)
            or any(b+6*broad >= c for (_, b), (c, _) in zip(cuts, cuts[1:]))):
        return ()
    return tuple(cuts)


def _signed_rows(stripes, first, past, high, kernels, planes, ceiling, exterior):
    """Do not jump over a weak transition to reach a brighter one."""
    local, broad, step = kernels
    n, m, depth = local // step, broad // step, (past-first) // step
    a = first // step
    window = stripes[:, a-3*m:a+depth, :][:, ::-1, :] if high else stripes[:, a:a+depth+3*m, :]
    if window.shape[1] != 3*m+depth:
        return ()
    colors = window * .5
    stock = (_distance(colors.reshape(-1, 3), planes) == 0).reshape(colors.shape[:2])
    if not stock[:, :depth].all():
        return ()
    result = []
    for row, mask in zip(colors, stock, strict=True):
        k = int(np.argmax(~mask))
        if k < depth or k >= depth+2*m:
            result.append(None)
            continue
        signed = True
        for size in (n, m):
            scene = np.median(row[k:k+size], axis=0)
            if not (np.all(scene > ceiling + NATIVE_CODE) and np.all(scene < exterior - NATIVE_CODE)):
                signed = False
        # Use the whole inner kernel, not a threshold midpoint.
        result.append((past-(k+n)*step if high else first+(k+n)*step) if signed else None)
    return tuple(result)


def _position(rows, traces, reference, radius, first, past, high):
    """Every bracket bounds the same reference without extrapolating a tilted face."""
    seen = [(t, y) for t, y in zip(traces, rows, strict=True) if y is not None]
    regions = [spatial_support_region_index(traces, t) for t, _ in seen]
    if (2 * len(seen) <= len(traces)
            or any(regions.count(r) < 2 for r in range(SPATIAL_SUPPORT_REGION_COUNT))):
        return None
    left = [(t, y) for t, y in seen if t+radius+.5 < reference]
    right = [(t, y) for t, y in seen if t-radius-.5 > reference]
    if min(len(left), len(right)) < 2:
        return None
    limit = None
    for (t, a), (u, b) in product(left, right):
        for r, s in product((-radius-.5, radius+.5), repeat=2):
            x, y = t+r, u+s
            value = ((y-reference)*a + (reference-x)*b) / (y-x) - .5
            if limit is None or (value < limit if high else value > limit):
                limit = value
    return FiniteInterval(limit, past-.5) if high else FiniteInterval(first-.5, limit)


def _width_pairs(faces, query, template, source_id):
    if (len(faces) != 4 or any(f.position_px is None for f in faces)
            or any(a.past >= b.first for a, b in zip(faces, faces[1:]))):
        return None
    physical = template.frame_width_px
    pairs = []
    material = []
    for a, b in zip(faces[::2], faces[1::2], strict=True):
        width_lo = b.position_px.minimum - a.position_px.maximum
        width_hi = b.position_px.maximum - a.position_px.minimum
        if (width_lo <= physical.minimum or width_lo > physical.maximum or width_hi <= width_lo
                or a.past >= b.first):
            return None
        ids = tuple(ObservationId(f"{query.query_id}:transverse-face:{f.first}") for f in (a, b))
        material.extend(ids)
        start, end = ids[::template.direction]
        pairs.append(DirectFrameWidthObservation(start, end, start, end,
            FiniteInterval(width_lo, min(width_hi, physical.maximum))))
    if max(p.width_px.minimum for p in pairs) > min(p.width_px.maximum for p in pairs):
        return None
    return NativeCompartmentWidthEvidence(source_id, query.lane_id, tuple(material), tuple(pairs))


def measure_partition_width(source, shape, query, template, walls, bounds, kernels, stock, planes,
                            medians, colors, work, *, replay=None):
    """Stripe contrast schedules a new full optical measurement, never a grant on its own."""
    _, broad, step = kernels
    traces = query.trace_positions_px
    sampling = _stock_trace_sampling(query, shape)
    if (sampling is None or sampling[1] != step or len(bounds) != template.count
            or len(walls) != template.count-1 or not walls
            or len(medians) != 24 * len(traces) * sampling[2]):
        return None
    radius, _, rows = sampling
    n = len(traces)
    length = n * rows
    samples = n * 4*broad // step
    visits = (16384 + 16 * length + 512 * n**2 + 64 * len(colors) + 256 * len(walls)
              + 4 * samples * (512 + 32 * len(planes) + 64 * broad + 64 * (2*radius+1)*step))
    scratch = (32768 + 16 * length + 256 * n**2 + 64 * len(colors) + 512 * len(walls)
               + samples * (512 + 32 * len(planes) + 64 * (2*radius+1)*step))
    retained = 8192 + 1024 * n
    if not work.reserve(NativeCompartmentStage.INTERIOR_SCENE_PLAN, visits, scratch+retained, retain=retained):
        return None
    work = replace(work, scope_temporary_bytes=work.scope_temporary_bytes + scratch)
    if (any(w.exact_anchor is None for w in walls)
            or any(a+2*radius >= b for a, b in zip(traces, traces[1:]))):
        return None
    reserved = tuple((a, b) for _, a, b in stock.normal_windows) + tuple(
        (wall.first, wall.first+len(wall.material)) for wall in walls)
    cuts = _face_plan(bounds, shape, kernels, reserved)
    if not cuts:
        return None
    exterior = walls[0].exact_anchor.exterior_rgb
    if any(w.exact_anchor.exterior_rgb != exterior for w in walls):
        return None
    ceiling = colors.astype(float).max(axis=0)
    stripes = np.frombuffer(bytes.fromhex(medians), dtype='<u4').reshape(n, rows, 3)
    faces = []
    for index, (first, past) in enumerate(cuts):
        depth = past-first
        high = bool(index % 2)
        signed = _signed_rows(stripes, first, past, high, kernels, planes, ceiling, np.asarray(exterior, dtype=float))
        if not signed:
            break
        position = _position(signed, traces, (shape[1]-1)*.5, radius, first, past, high)
        if position is None:
            break
        plan = OpticalStockCorePlan(shape, (first, past), traces, step, kernels)
        if (not spectral_contact_core_preflight(plan, planes, work)
                or not work.reserve(NativeCompartmentStage.INTERIOR_SCENE_READ,
                    4096 + 16 * shape[1] * depth, scratch + 128 * shape[1] * depth)):
            break
        held = reserve_spectral_contact_core(plan, work)
        if source is not None:
            rgb = source[first:past]
        else:
            if (replay is None or index >= len(replay.faces)
                    or (replay.faces[index].first, replay.faces[index].past) != (first, past)):
                raise ValueError("partition width lost its original cut")
            rgb = _read_rgb(replay.faces[index].original_rgb_hex, (depth, shape[1]))
        for j, trace in enumerate(traces):
            median = _twice_stripe_medians(rgb[:, trace-radius:trace+radius+1], depth//step, step, 2*radius+1)
            if not np.array_equal(median, stripes[j, first//step:past//step]):
                raise ValueError("partition width changed a registered stripe")
        classified, _ = _observe_stock_color(rgb, planes, work, held)
        cut = None if classified is None else optical_stock_wall(plan, rgb, classified, work,
            include_exact_rails=True, retain_connected_contacts=True)
        if (cut is None or cut.exact_anchor is None or cut.exact_anchor.exterior_rgb != exterior
                or not cut.original_stock_columns[0] <= traces[0]-radius <= traces[-1]+radius < cut.original_stock_columns[1]
                or not cut.material[cut.exact_anchor.trace_px-first, traces].all()
                or not cut.material[:, (shape[1]-1)//2:shape[1]//2+1].all()):
            position = None
        faces.append(PartitionFaceRead(first, past, _rgb_bytes(rgb), signed, position))
        del cut, classified, rgb
        if position is None:
            break
    evidence = _width_pairs(faces, query, template, work.source_id)
    return PartitionWidthRead(tuple(faces), evidence)
