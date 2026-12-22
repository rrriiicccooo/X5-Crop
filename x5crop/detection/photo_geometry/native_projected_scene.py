"""Follow one verified end patch across the strip without assigning it a second parent."""

from dataclasses import dataclass

import numpy as np
from scipy.ndimage import label

from ...domain import Box, ObservationId
from .model import (NATIVE_CODE, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC,
                    SPATIAL_SUPPORT_REGION_COUNT, spatial_support_region_index)
from .native_clipped_optical_ordinals import _read_rgb, _rgb_bytes
from .native_compartment_work import NativeCompartmentStage as Stage
from .native_film_material import _distance
from .native_paired_exterior import _coordinates


@dataclass(frozen=True, slots=True)
class ConnectedSceneSite:
    trace: int
    scene_parent_id: ObservationId
    cell: Box


@dataclass(frozen=True, slots=True)
class ConnectedSceneRead:
    high: bool
    field: Box
    original_rgb_hex: str
    sites: tuple[ConnectedSceneSite, ...] = ()

    def __post_init__(self):
        traces = tuple(r.trace for r in self.sites)
        b = self.field
        if (type(self.high) is not bool or len(self.original_rgb_hex) != 12*b.width*b.height
                or traces != tuple(sorted(set(traces)))
                or self.sites and (len(self.sites) < SPATIAL_SUPPORT_REGION_COUNT
                    or len({r.scene_parent_id for r in self.sites}) != 1)
                or any(not b.left <= r.cell.left <= r.trace < r.cell.right <= b.right
                       or not b.top <= r.cell.top < r.cell.bottom <= b.bottom for r in self.sites)):
            raise ValueError("transverse detail must retain one original parent and field")


def _connected_sites(positive, field, anchor, traces, size, high):
    # Connected *starts* of fully positive rectangles. Even a one-pixel
    # hole in a narrow bridge must break the link, without filling it.
    depth, width = size
    b = anchor.cell
    x, y = b.top-field.top, b.left-field.left
    if (min(depth, width) < 2 or b.height < depth or b.width < width
            or not positive[x:x+b.height, y:y+b.width].all()):
        return ()
    vertical = np.lib.stride_tricks.sliding_window_view(positive, depth, axis=0).all(axis=-1)
    squares = np.lib.stride_tricks.sliding_window_view(vertical, width, axis=1).all(axis=-1)
    ids, _ = label(squares)
    key = ids[x, y]
    if not key:
        return ()
    output = []
    regions = set()
    for t in traces:
        first = t-width//2
        if not field.left <= first < first+width <= field.right:
            continue
        choices = np.flatnonzero(ids[:, first-field.left] == key)
        if not len(choices):
            continue
        top = field.top+int(choices[-1 if high else 0])
        output.append(ConnectedSceneSite(t, anchor.scene_parent_id, Box(first, top, first+width, top+depth)))
        regions.add(spatial_support_region_index(traces, t))
    return tuple(output) if len(regions) == SPATIAL_SUPPORT_REGION_COUNT else ()


def measure_connected_scene(source, query, texture, planes, stock, limits, work, replay):
    end, band = texture.projected_ends, texture.projected_band
    if (end is None or not end.chains or band is None or band.columns is None
            or end.exterior_id is None or not end.signed_depths):
        return None
    high = end.high
    ray = end.chains[1][-1 if high else 0]
    b = ray.cell
    traces = query.trace_positions_px
    depth = SPEC.transition_gap_px(query.boundary_axis_scale_px_per_mm.maximum)
    radius = SPEC.transition_gap_px(query.trace_axis_scale_px_per_mm.maximum)//2
    width = 2*radius+1
    if (not traces or b.height < depth or b.width < width or min(depth, width) < 2
            or not traces[0]-radius <= b.left < b.right <= traces[-1]+radius+1
            or not band.transverse.minimum <= traces[0]-radius-.5
            or not traces[-1]+radius+.5 <= band.transverse.maximum
            or not band.columns[0] <= b.top < b.bottom <= band.columns[1]):
        return None
    field = Box(traces[0]-radius, b.top, traces[-1]+radius+1, b.bottom)
    n = field.height*field.width
    facets = sum(map(len, planes))
    keep = 8192+12*n+512*len(traces)
    visits = 16384+(512+32*facets+32*(depth+width))*n+256*len(traces)*(1+b.height)
    peak = 65536+keep+512*n+32*max(map(len, planes))*field.width
    if not work.reserve(Stage.INTERIOR_SCENE_READ, visits, peak, retain=keep):
        return None
    if source is None and replay is None:
        raise ValueError("missing complete terminal field")
    rgb = (_read_rgb(replay.original_rgb_hex, (field.height, field.width)) if source is None
           else source[field.top:field.bottom, field.left:field.right])
    if _rgb_bytes(rgb[:, b.left-field.left:b.right-field.left]) != end.end_samples[int(high)]:
        raise ValueError("terminal field changed the registered two-dimensional patch")
    positive = scene_mask(rgb, planes, stock, limits)
    sites = _connected_sites(positive, field, ray, traces, (depth, width), high)
    return ConnectedSceneRead(high, field, _rgb_bytes(rgb), sites)


def scene_mask(rgb, planes, stock, limits):
    """Require each pixel to be distinct from every stock and scanner control."""
    low, upper, local, broad = limits
    coordinates = _coordinates(rgb)
    positive = np.any((coordinates < low) | (coordinates > upper), axis=1).reshape(rgb.shape[:2])
    positive &= np.any(rgb > stock+NATIVE_CODE, axis=2) & np.all(rgb < np.minimum(local, broad), axis=2)
    for row, pixels in zip(positive, rgb, strict=True):
        for hull in planes:
            row &= _distance(pixels, hull) > NATIVE_CODE
    return positive
