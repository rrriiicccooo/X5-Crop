"""Measure two real photos ahead of an unobserved position, without using the latter as a ruler."""

from dataclasses import dataclass
import math

import numpy as np

from .native_compartment_work import NativeCompartmentStage as Stage
from .native_film_material import twice_rgb_medians
from .native_interior_divider import InteriorDividerRead, measure_entry_divider
from .native_profile_height import ProfileHeightRead, measure_profile_height
from .native_profile_width import ProfileWidthRead, measure_profile_width
from .native_stock_partition import _stock_trace_sampling, intersect_stock_stripes
from .native_sustained_stock import stripe_workspace


@dataclass(frozen=True, slots=True)
class InteriorSizeRead:
    extra_medians_hex: str
    width: ProfileWidthRead | None
    height: ProfileHeightRead | None
    entry: InteriorDividerRead | None = None

    def __post_init__(self):
        if (self.entry is not None and not self.complete
                or len(self.extra_medians_hex) % 24 or self.height is not None
                and (self.width is None or self.width.evidence is None)
                or self.width is not None and (
                    any(s.role_index not in (2, 3, 4, 5) for s in self.width.sites)
                    or self.width.evidence is not None and tuple(self.width.sites[i].role_index
                        for i, _ in self.width.witnesses) != (2, 3, 4, 5))):
            raise ValueError("interior size requires two distinct enclosed photos and four ordered faces")

    @property
    def complete(self):
        return self.height is not None and self.height.measured_height_px is not None


def _face_rows(cores, controls, kernels, template, count):
    """All control colours, the four width profiles and the opposite side of the first wall."""
    _, broad, step = kernels
    span = math.ceil((template.pitch_px.maximum-template.frame_width_px.minimum)/step)+math.ceil(broad/step)
    requested = np.zeros(count, dtype=bool)
    for first, past in cores:
        requested[math.ceil(first/step):past//step] = True
    center = sum(cores[0])//(2*step)
    if center-span+1 >= 0:
        requested[center-span+1:center+1] = True
    for _, left in controls:
        for high in (False, True):
            a, b = cores[left+int(high)]
            center = (a+b)//(2*step)
            start, end = (center-span+1, center+1) if high else (center, center+span)
            if not 0 <= start < end <= count:
                return None
            requested[start:end] = True
    return requested


def _complete_profile(source, shape, query, template, stock, plan, kernels, intervals, encoded, minimum, work, replay):
    sampling = _stock_trace_sampling(query, shape)
    if sampling is None or len(intervals) != 1 or sampling[:2] != (kernels[0]//2, kernels[2]):
        return None
    radius, step, count = sampling
    first, past = intervals[0]
    rgb = stripe_workspace(query, ((0, count),), work)
    if rgb is None:
        return None
    # The original intersection stops a row at its first non-stock
    # observation. Decode the paid prefix and only measure the absent rays.
    restored = intersect_stock_stripes(None, shape, query, stock, work, minimum_length=minimum,
        row_intervals=intervals, replay=encoded, trace_medians=rgb[:, first:past])
    if restored is None or restored[0] != plan.runs:
        return None
    n = count*len(query.trace_positions_px)
    scratch = 16384+64*n
    if not work.reserve(Stage.STOCK_STRIPE_PLAN, 8192+128*(n+len(plan.cores)), scratch):
        return None
    wanted = _face_rows(plan.cores, plan.width_controls, kernels, template, count)
    if wanted is None:
        return None
    missing = wanted & (rgb[:, :, 0] > 2*65535)
    total = int(missing.sum())
    width = 2*radius+1
    retain = 8192+24*total
    if not work.reserve(Stage.STOCK_STRIPE_PLAN, 8192+64*n+total*(128+64*step*width),
                        scratch+retain+total*(128+64*step*width), retain=retain):
        return None
    if source is None:
        if replay is None or len(replay.extra_medians_hex) != 24*total:
            raise ValueError("missing interior width profile")
        extra = np.frombuffer(bytes.fromhex(replay.extra_medians_hex), dtype='<u4').reshape(total, 3)
        if np.any(extra > 2*65535):
            raise ValueError("invalid original median")
        rgb[missing] = extra
    else:
        for j, trace in enumerate(query.trace_positions_px):
            rows = np.flatnonzero(missing[j])
            if rows.size:
                patch = source[rows[:, None]*step+np.arange(step), trace-radius:trace+radius+1]
                rgb[j, rows] = twice_rgb_medians(patch, len(rows), step, width)
    return rgb, rgb[missing].astype('<u4', copy=False).tobytes().hex()


def measure_interior_size(source, shape, query, template, stock, plan, walls, fields, partition, inventory,
                          kernels, rails, traces, hull, intervals, encoded, minimum, work, replay, *, edges, raw):
    if not plan.width_controls or not traces:
        return None
    if (len(fields) != len(plan.cores) or len(walls) != len(fields)
            or any(rgb.shape != (b-a, shape[1], 3) or rgb.dtype != np.uint16
                   or wall.first != a or len(wall.material) != b-a
                   for (a, b), rgb, wall in zip(plan.cores, fields, walls, strict=True))):
        raise ValueError("interior controls lost their original wall fields")
    if not work.reserve(Stage.MATERIAL_FACE_PLAN, 4096+128*(len(partition.unassigned)+len(inventory.shared_wall_cells)),
                        8192):
        return None
    if (any(wall in (1, 2, 3) for _, wall in inventory.shared_wall_cells)
            or any(i in (2, 3) for row in partition.unassigned for i in row.intersected_ordinals)):
        return None
    profile = _complete_profile(source, shape, query, template, stock, plan, kernels,
                                intervals, encoded, minimum, work, replay)
    if profile is None:
        return None
    rows, extra = profile
    width = measure_profile_width(source, shape, query, template, plan.cores, walls, fields, rows, kernels,
        rails, work, None if replay is None else replay.width, interior=plan)
    height = measure_profile_height(source, shape, query, template, partition, traces, walls, fields, hull, kernels,
        rails, width, work, None if replay is None else replay.height, interior=plan)
    entry = None
    if height is not None and height.measured_height_px is not None:
        entry = measure_entry_divider(source, shape, query, template, plan, walls, fields, rows, kernels,
            rails, width, edges, raw, work, None if replay is None else replay.entry)
    result = InteriorSizeRead(extra, width, height, entry)
    if source is None and result != replay:
        raise ValueError("interior measurement changed its source profiles, positions or height")
    return result
