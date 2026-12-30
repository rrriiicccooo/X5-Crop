"""Bound the entire visible film between independently connected stock walls."""

from dataclasses import dataclass
import math

import numpy as np

from ...domain import FiniteInterval
from .model import NATIVE_CODE, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC
from .native_compartment_work import NativeCompartmentStage as Stage
from .native_registered_contacts import contact_extent
from .native_scan_sections import ScanSection, scan_sections
from .native_separated_coverage import _visible


@dataclass(frozen=True, slots=True)
class PairedScanLimits:
    """Longitudinal limits of the two exposures with four independently signed faces."""

    first_ordinal: int
    lengths: tuple[FiniteInterval, FiniteInterval]

    def apply(self, frames):
        i = self.first_ordinal-1
        if not 0 < i < len(frames)-2 or len(self.lengths) != 2:
            raise ValueError("paired limits require two consecutive interior exposures")
        result = list(frames)
        for j, span in enumerate(self.lengths, i):
            original, cross = frames[j]
            if not original.minimum <= span.minimum < span.maximum <= original.maximum:
                raise ValueError("paired contact left the original scan")
            result[j] = (span, cross)
        if any(a.minimum >= b.minimum or a.maximum >= b.maximum
               for (a, _), (b, _) in zip(result, result[1:])):
            raise ValueError("paired contact changed the order of exposures")
        return tuple(result)


@dataclass(frozen=True, slots=True)
class InteriorScanRead:
    exterior_depths_hex: str
    terminal_rgb_hex: str = ""
    grid_limits: tuple[FiniteInterval, ...] = ()
    transverse: FiniteInterval | None = None
    guard: int = 0
    frame_extents: tuple[tuple[FiniteInterval, FiniteInterval], ...] = ()
    paired_limits: PairedScanLimits | None = None
    sections: tuple[ScanSection, ...] = ()

    def __post_init__(self):
        if self.frame_extents and (self.grid_limits or self.transverse is not None or self.guard <= 0
                or not self.terminal_rgb_hex or any(not a.minimum < b.minimum < a.maximum < b.maximum
                    for (a, _), (b, _) in zip(self.frame_extents, self.frame_extents[1:]))):
            raise ValueError("transverse scan must preserve both sides of every separating wall")
        if self.paired_limits is not None:
            self.paired_limits.apply(self.frame_extents)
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


def _terminal_transition(rows, broad, local):
    # Independently retain the very first departure, including a scanner
    # fringe which may return to white. Every channel must leave the
    # scanner within one local footprint, then stay out for a broad one.
    for row in rows:
        first = int(np.argmax(np.min(row, axis=1) < 65535-NATIVE_CODE))
        clear = np.max(row, axis=1) < 65535-2*NATIVE_CODE
        start = int(clear.argmax())
        if (first < broad or not first <= start <= first+local or start+broad > len(row)
                or not clear[start:start+broad].all()):
            return False
    return True


def _frame_extents(bounds, walls, table, width, gap, minimum):
    # Give the entire contact to BOTH photos. Cover the full departure
    # from white in each compartment, including the maximum tilt of a
    # boundary across the scanner. No interpolation across blank pixels.
    tilt = math.ceil(width*math.tan(math.radians(SPEC.maximum_measurable_line_angle_degrees)))
    frames = []
    for i, span in enumerate(bounds):
        lo = min(span.minimum, walls[i-1].support.minimum) if i else span.minimum
        hi = max(span.maximum, walls[i].support.maximum) if i < len(walls) else span.maximum
        if hi-lo < minimum or lo < -.5 or hi > len(table)-.5:
            return ()
        first = max(0, math.floor(lo+.5)-tilt-gap)
        past = min(len(table), math.ceil(hi+.5)+tilt+gap)
        left, right = map(int, table[first:past].min(axis=0))
        if left+right >= width or min(left, right) <= gap:
            return ()
        frames.append((FiniteInterval(lo, hi), FiniteInterval(left-.5-gap, width-.5-right+gap)))
    if any(not a.minimum < b.minimum < a.maximum < b.maximum
           for (a, _), (b, _) in zip(frames, frames[1:])):
        return ()
    return tuple(frames)


def trim_measured_excess(original, protected, start, end):
    # At the common sensor midline the midpoint of both position ranges
    # minimises the worst opposing-margin difference. Use it only to cap
    # removal on the wider side, never to move a protected edge.
    excess = original.minimum+original.maximum-start.center-end.center
    if excess > 0:
        return FiniteInterval(original.minimum, max(protected.maximum, original.maximum-excess))
    return FiniteInterval(min(protected.minimum, original.minimum-excess), original.maximum)


def _paired_limits(frames, parts, traces, ordinal, contacts, width, gap, minimum, work):
    """Separate stock used to prove a connection from pixels owned by either exposure."""
    if len(contacts) != 4 or not 1 < ordinal < len(frames)-1 or len(traces) < 2:
        return None
    units = len(frames)+len(traces)+sum(len(c.region.vertices) for c in contacts)
    visits, memory = 8192+512*units, 16384+1024*units
    if (visits > work.remaining_visits or memory > work.remaining_bytes
            or not work.reserve(Stage.STOCK_OPTICAL_ORDINAL_OUTPUT, visits, memory, retain=4096)):
        return None
    steps = tuple(b-a for a, b in zip(traces, traces[1:]))
    if (traces[0] < 0 or traces[-1] >= width or min(steps) <= 0
            or any(len(c.trace_intervals) != len(traces) for c in contacts)):
        return None
    # Keep every signed alternative and the full line domain at both sensor ends.
    faces = tuple(contact_extent(c, width) for c in contacts)
    if any(a.maximum+2*gap >= b.minimum for a, b in zip(faces, faces[1:])):
        return None
    slope = math.tan(math.radians(SPEC.maximum_measurable_line_angle_degrees))
    lengths = []
    for offset in (0, 1):
        i = ordinal-1+offset
        part = parts[i]
        original, cross = frames[i]
        if (part.ordinal != i+1 or len(part.original_trace_bounds) != len(traces)
                or any(t != u for (t, _), u in zip(part.original_trace_bounds, traces, strict=True))):
            return None
        # Keep the entire connected compartment, including shared cells on BOTH
        # sides. Allow full tilt across every unsampled tail and between traces.
        distance = max(traces[0]-cross.minimum, cross.maximum-traces[-1], max(steps)/2)
        drift = math.ceil(distance*slope)
        bounds = (part.source_normal_extent_px, *(b for _, b in part.original_trace_bounds))
        lo = min(faces[2*offset].minimum-drift, *(b.minimum for b in bounds))
        hi = max(faces[2*offset+1].maximum+drift, *(b.maximum for b in bounds))
        if lo < original.minimum or hi > original.maximum or hi-lo < minimum:
            return None
        protected = FiniteInterval(max(original.minimum, lo-gap), min(original.maximum, hi+gap))
        start, end = (c.region.project((width-1)/2) for c in contacts[2*offset:2*offset+2])
        lengths.append(trim_measured_excess(original, protected, start, end))
    if (lengths[0].minimum >= lengths[1].minimum or lengths[0].maximum >= lengths[1].maximum
            or all(span == frames[ordinal-1+i][0] for i, span in enumerate(lengths))):
        return None
    return PairedScanLimits(ordinal, tuple(lengths))


def measure_interior_scan(source, shape, query, template, walls, scene, work, saved, *,
                          transverse=False, first_ordinal=0, contacts=()):
    parts = scene.compartments
    length, width = shape
    if (scene.unassigned and not transverse or len(parts) != len(walls)+1
            or any(p.ordinal != i or not p.witness_indices for i, p in enumerate(parts, 1))):
        return None
    scale = query.boundary_axis_scale_px_per_mm.maximum
    broad, local, gap = SPEC.broad_material_window_px(scale), SPEC.local_window_px(scale), SPEC.transition_gap_px(scale)
    keep = 8192+32*length+512*len(parts)
    temp = 65536+1024*width+128*length
    extra = (128*len(parts)*length + 8192) if transverse else 0
    if not work.reserve(Stage.STOCK_OPTICAL_PREFIX, 32*length*width+512*length+extra, keep+temp, retain=keep):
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
        if transverse:
            # A contact can occupy only part of the stock core. Check
            # every original column of the core, not that subset alone.
            if not wall.first <= lo < hi <= wall.first+len(wall.material):
                return read
            lo, hi = wall.first, wall.first+len(wall.material)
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
    tail = 2*broad
    if transverse:
        # A slanted terminal can leave the outermost trace before the others.
        tail += local+math.ceil(width*math.tan(math.radians(SPEC.maximum_measurable_line_angle_degrees)))
    sizes = (box.top+tail, length-box.bottom+tail)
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
        if not (_terminal_transition(rows, broad, local) if transverse else _terminal_faces(rows, broad, local, gap)):
            return read
        cursor = end
    bounds = [part.source_normal_extent_px for part in parts]
    bounds[0] = FiniteInterval(box.top-.5-gap, bounds[0].maximum)
    bounds[-1] = FiniteInterval(bounds[-1].minimum, box.bottom-.5+gap)
    if transverse:
        extents = _frame_extents(bounds, walls, table, width, gap, template.frame_width_px.minimum)
        if not extents:
            return read
        limits = _paired_limits(extents, parts, traces, first_ordinal, contacts, width, gap,
                                template.frame_width_px.minimum, work)
        return InteriorScanRead(depths, data, guard=gap, frame_extents=extents, paired_limits=limits)
    if (any(b.maximum-b.minimum < template.frame_width_px.minimum for b in bounds)
            or any(a.maximum >= b.minimum for a, b in zip(bounds, bounds[1:]))):
        return read
    shared = tuple(FiniteInterval(min(span.minimum, walls[i-1].support.minimum) if i else span.minimum,
                                  max(span.maximum, walls[i].support.maximum) if i < len(walls) else span.maximum)
                   for i, span in enumerate(bounds))
    sections = scan_sections(work, template, shape, shared, tuple(table.T), gap)
    return InteriorScanRead(depths, data, tuple(bounds), FiniteInterval(box.left-.5-gap, box.right-.5+gap),
                            gap, sections=sections)
