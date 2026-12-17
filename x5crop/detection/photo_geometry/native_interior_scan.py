"""Bound the entire visible film between independently connected stock walls."""

from dataclasses import dataclass

import numpy as np

from ...domain import FiniteInterval
from .model import NATIVE_CODE, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC
from .native_compartment_work import NativeCompartmentStage as Stage
from .native_separated_coverage import _visible


@dataclass(frozen=True, slots=True)
class InteriorScanRead:
    exterior_depths_hex: str
    terminal_rgb_hex: str = ""
    grid_limits: tuple[FiniteInterval, ...] = ()
    transverse: FiniteInterval | None = None
    guard: int = 0

    def __post_init__(self):
        if (bool(self.grid_limits) != (self.transverse is not None)
                or self.grid_limits and (not self.terminal_rgb_hex or self.guard <= 0
                    or any(a.maximum >= b.minimum for a, b in zip(self.grid_limits, self.grid_limits[1:])))):
            raise ValueError("interior scan lost the film ends or a separating wall")


def _depths(source):
    # Only the outermost native white code on ALL channels can be
    # scanner exterior. Never look beyond a first departure, even a hole
    # just one pixel wide. This does not estimate an aperture or H.
    length, width = source.shape[:2]
    depths = np.empty((length, 2), dtype='<u4')
    for start in range(0, length, 64):
        pixels = source[start:start+64]
        mask = pixels[..., 0] < 65535-NATIVE_CODE
        for c in (1, 2):
            mask |= pixels[..., c] < 65535-NATIVE_CODE
        target = depths[start:start+len(mask)]
        target[:, 0] = mask.argmax(axis=1)
        target[:, 1] = mask[:, ::-1].argmax(axis=1)
        target[~mask.any(axis=1)] = width
    return depths.tobytes().hex()


def _terminal_faces(rows, broad, local, gap):
    saturated = np.min(rows, axis=2) >= 65535-NATIVE_CODE
    for row, exterior in zip(rows, saturated, strict=True):
        first = int((~exterior).argmax())
        if first < broad or first+gap+broad > len(row):
            return False
        for k in (local, broad):
            film = row[first+gap:first+gap+k]
            if 2*np.count_nonzero(np.max(film, axis=1) < 65535-2*NATIVE_CODE) <= k:
                return False
    return True


def measure_interior_scan(source, shape, query, template, walls, scene, work, saved):
    parts = scene.compartments
    length, width = shape
    if (scene.unassigned or len(parts) != len(walls)+1
            or any(p.ordinal != i or not p.witness_indices for i, p in enumerate(parts, 1))):
        return None
    scale = query.boundary_axis_scale_px_per_mm.maximum
    broad, local, gap = SPEC.broad_material_window_px(scale), SPEC.local_window_px(scale), SPEC.transition_gap_px(scale)
    keep = 8192+32*length+512*len(parts)
    temp = 65536+1024*width+128*length
    if not work.reserve(Stage.STOCK_OPTICAL_PREFIX, 32*length*width+512*length, keep+temp, retain=keep):
        return None
    if source is None and saved is None:
        raise ValueError("interior scan lost the complete exterior measurement")
    depths = _depths(source) if source is not None else saved.exterior_depths_hex
    read = InteriorScanRead(depths)
    box = _visible(depths, length, width, 0, broad)
    if (box is None or min(box.top, length-box.bottom) < broad or box.bottom-box.top < broad*2
            or box.top-.5-gap >= parts[0].source_normal_extent_px.maximum
            or box.bottom-.5+gap <= parts[-1].source_normal_extent_px.minimum):
        return read
    # At each contact require a common, saturated prefix inside the
    # independently measured scanner rail. Preserve its entire fringe.
    table = np.frombuffer(bytes.fromhex(depths), dtype='<u4').reshape(length, 2)
    for wall in walls:
        lo, hi = int(wall.support.minimum+.5), int(wall.support.maximum+.5)
        if not box.top < lo < hi < box.bottom or hi-lo < local:
            return read
        for i, side in enumerate(wall.sides):
            values = table[lo:hi, i]
            if (side.prefix_depth <= broad or min(side.outward_rgb_maximum) < 65535-NATIVE_CODE
                    or values.min() < side.prefix_depth-broad or values.max() > side.outer_depths[1]):
                return read
    # Verify both end transitions along every original trace. Read the
    # entire terminal prefix; never start a search inside a proposed frame.
    traces = query.trace_positions_px
    sizes = (box.top+2*broad, length-box.bottom+2*broad)
    cells = sum(sizes)*len(traces)
    keep = 8192+24*cells
    if (max(sizes) >= length or not work.reserve(Stage.STOCK_OPTICAL_TERMINALS,
            8192+128*cells, keep+65536+64*cells, retain=keep)):
        return read
    if source is None:
        data = saved.terminal_rgb_hex
        if len(data) != 12*cells or data.strip('0123456789abcdef'):
            raise ValueError("incomplete original scanner terminal measurements")
    else:
        data = ''.join(field[:count, traces].transpose(1, 0, 2).astype('<u2', copy=False).tobytes().hex()
                       for field, count in zip((source, source[::-1]), sizes, strict=True))
    read = InteriorScanRead(depths, data)
    cursor = 0
    for count in sizes:
        end = cursor+12*count*len(traces)
        rows = np.frombuffer(bytes.fromhex(data[cursor:end]), dtype='<u2').reshape(len(traces), count, 3)
        if not _terminal_faces(rows, broad, local, gap):
            return read
        cursor = end
    bounds = [part.source_normal_extent_px for part in parts]
    bounds[0] = FiniteInterval(box.top-.5-gap, bounds[0].maximum)
    bounds[-1] = FiniteInterval(bounds[-1].minimum, box.bottom-.5+gap)
    if (any(b.maximum-b.minimum < template.frame_width_px.minimum for b in bounds)
            or any(a.maximum >= b.minimum for a, b in zip(bounds, bounds[1:]))):
        return read
    return InteriorScanRead(depths, data, tuple(bounds), FiniteInterval(box.left-.5-gap, box.right-.5+gap), gap)
