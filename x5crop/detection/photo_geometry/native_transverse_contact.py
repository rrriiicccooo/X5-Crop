"""Independent two-scale stock contacts for exposures containing dark image regions."""

from dataclasses import dataclass
import math

import numpy as np

from ...domain import FiniteInterval
from .line_observations import PhysicalLineRegion
from .model import (
    NATIVE_CODE, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC, SPATIAL_SUPPORT_REGION_COUNT,
    spatial_support_region_index,
)
from .native_compartment_work import NativeCompartmentStage as Stage
from .native_film_material import _distance
from .native_stock_partition import _twice_stripe_medians
from .native_stripe_face import _step_channels
from .robust_line_fit import physical_line_region


@dataclass(frozen=True, slots=True)
class TransverseContact:
    # Keep the entire set of supported bin boundaries on each original trace.
    sites: tuple[tuple[int, ...], ...]
    trace_intervals: tuple[FiniteInterval, ...]
    three_channel_traces: tuple[int, ...]
    region: PhysicalLineRegion

    def __post_init__(self):
        if (not self.sites or not self.three_channel_traces or len(self.sites) != len(self.trace_intervals)
                or any(not r or tuple(sorted(set(r))) != r or not span.contains(r[0]-.5)
                       or not span.contains(r[-1]-.5)
                       for r, span in zip(self.sites, self.trace_intervals, strict=True))):
            raise ValueError("transverse contact requires every ordered signed site")


@dataclass(frozen=True, slots=True)
class TransverseContactRead:
    broad_medians_hex: str
    contacts: tuple[TransverseContact, ...]

    def __post_init__(self):
        if (not self.broad_medians_hex or len(self.broad_medians_hex) % 24
                or len(self.contacts) not in (0, 4)):
            raise ValueError("transverse contact needs the complete double-width read")


def _paths(distance, start, step, width):
    """Require two distinct uninterrupted original paths, without choosing the best ones."""
    paths = []
    for index, line in enumerate(distance):
        cuts = np.flatnonzero(np.diff(line > NATIVE_CODE, prepend=False, append=False))
        runs = [(int(a), int(b)) for a, b in zip(cuts[::2], cuts[1::2], strict=True)
                if (b-a)*step >= width.minimum]
        if not runs:
            continue
        if len(runs) != 1 or (runs[0][1]-runs[0][0])*step > width.maximum:
            return ()
        a, b = runs[0]
        paths.append((index, start+a, start+b))
    return tuple(paths) if len(paths) >= 2 else ()


def _jump(rows, k, small, broad):
    # A single bright channel is insufficient. The same two channels
    # must step at one site for both physical widths and both trace radii.
    jump = rows[:, k-1] - rows[:, k]
    for n in (small, broad):
        delta = rows[:, k-1-n:k-1].mean(axis=1) - rows[:, k+1:k+1+n].mean(axis=1)
        if np.any(delta <= 0) or np.any(delta.mean(axis=1) <= NATIVE_CODE):
            return False
        jump = np.minimum(jump, delta)
    return np.count_nonzero(jump.min(axis=0) > NATIVE_CODE) >= 2


def _contact(traces, both, wide_stock, limits, paths, high, first, reference, step, small, broad, slope):
    sites, three, constraints = [], [], []
    regions = [0] * SPATIAL_SUPPORT_REGION_COUNT
    # A complete local kernel plus the full transition gap. The gap
    # also encloses the trace-radius displacement at the slope limit.
    pad = (small+1)*step
    anchors = {row: a if not high else b for row, a, b in paths}
    for i, trace in enumerate(traces):
        view, stock = both[:, i], wide_stock[i]
        if not high:
            view, stock = view[:, ::-1], stock[::-1]
        supported = []
        channels = 0
        for k in range(broad+1, len(stock)-broad):
            cut = first + (k if high else len(stock)-k)
            # From one bin beyond the transition to the original wall
            # the local profile must remain stock, including the wide window.
            if ((cut+1 < limits[i] if high else cut-1 > limits[i])
                    or not stock[k+1:k+1+broad].all() or not _jump(view, k, small, broad)):
                continue
            signed = _step_channels(view[0], k, small, broad) & _step_channels(view[1], k, small, broad)
            channels = max(channels, signed.bit_count())
            supported.append(cut*step)
        if not supported or i in anchors and channels < 2:
            return None
        if channels >= 2:
            regions[spatial_support_region_index(traces, trace)] += 1
        if channels == 3:
            three.append(trace)
        sites.append(tuple(sorted(supported)))
        low, upper = min(supported), max(supported)
        if i in anchors:
            low, upper = min(low, anchors[i]*step), max(upper, anchors[i]*step)
        constraints.append((trace, FiniteInterval(low-.5-pad, upper-.5+pad)))
    if (min(regions) < 2 or len({spatial_support_region_index(traces, trace) for trace in three})
            != SPATIAL_SUPPORT_REGION_COUNT):
        return None
    region = physical_line_region(tuple(constraints), slope, reference)
    if region is None:
        return None
    return TransverseContact(tuple(sites), tuple(r for _, r in constraints), tuple(three), region)


def connected_stock_rows(wall, traces, step, local_radius, broad_radius, broad, work):
    """Verify both kernels against the original component, never a patched exterior."""
    low, high = wall.original_stock_columns
    size = len(wall.material)
    if (not 0 < local_radius < broad_radius or low > traces[0]-broad_radius
            or high <= traces[-1]+broad_radius or size < broad*step or wall.first % step or size % step):
        return False
    sites = size*len(traces)*(2*broad_radius+1)
    if not work.reserve(Stage.MATERIAL_FACE_PLAN, 8192+64*sites, 16384+32*sites):
        return False
    for radius in (local_radius, broad_radius):
        columns = np.asarray(traces)[:, None]+np.arange(-radius, radius+1)
        contact = wall.material[:, columns].reshape(size//step, step, len(traces), 2*radius+1)
        if np.any(2*contact.sum(axis=(1, 3)) <= step*(2*radius+1)):
            return False
    return True


def transverse_profile(query, intervals, encoded, work):
    if len(intervals) != 1:
        return None
    first, past = intervals[0]
    count = len(query.trace_positions_px)
    size = count*(past-first)
    keep = 4096 + 12*size
    if size <= 0 or not work.reserve(Stage.STOCK_STRIPE_PLAN, 4096 + 32*size, keep, retain=keep):
        return None
    if len(encoded) != 24*size:
        raise ValueError("transverse stock profile lost its measured rows")
    return np.frombuffer(bytes.fromhex(encoded), dtype="<u4").reshape(count, past-first, 3)


def measure_transverse_contacts(source, rows, first, centers, query, template, step, reference,
                                planes, exterior, work, saved):
    traces = query.trace_positions_px
    scale = query.boundary_axis_scale_px_per_mm.maximum
    small = math.ceil(SPEC.local_window_px(scale)/step)
    broad = math.ceil(SPEC.broad_material_window_px(scale)/step)
    radius = (SPEC.broad_material_window_px(query.trace_axis_scale_px_per_mm.maximum)-1)//2
    slope = math.tan(math.radians(SPEC.maximum_measurable_line_angle_degrees))
    n = len(traces)
    if (not 0 < small < broad or (radius+.5)*slope > step
            or traces[0] < radius or traces[-1]+radius > 2*reference
            or any(b-a <= 2*radius for a, b in zip(traces, traces[1:]))):
        return None
    distance = _distance(rows, planes)
    scans = []
    for lo, hi in zip(centers, centers[1:]):
        block = distance[:, lo-first:hi-first]
        paths = _paths(block, lo, step, template.frame_width_px)
        if not paths:
            return None
        for high in (False, True):
            edges = [p[2 if high else 1] for p in paths]
            if max(edges)-min(edges) > small:
                return None
            # Every trace takes the same interval, including the support
            # of both averaging kernels. The four reads must be disjoint.
            a, b = min(edges)-small-broad-1, max(edges)+small+broad+1
            if a < first or b > first+rows.shape[1] or scans and a < scans[-1][1]:
                return None
            limits = []
            for line in block:
                outside = np.flatnonzero(line != 0)
                if not outside.size:
                    return None
                limits.append(lo + int(outside[-1]+1 if high else outside[0]))
            scans.append((a, b, limits, paths, high))
    del distance, block
    bins = n*sum(b-a for a, b, *_ in scans)
    samples = bins*step*(2*radius+1)
    keep = 16384 + 64*bins + 4096*n
    temp = 65536 + 512*n*n + 64*rows.size + 64*samples + 128*bins*(8+len(planes))
    visits = 16384 + 2048*n*n + 64*samples + bins*(4096+512*broad+32*len(planes))
    if not work.reserve(Stage.MATERIAL_FACE_SAMPLE, visits, keep+temp, retain=keep):
        return None
    if source is None:
        if saved is None or len(saved.broad_medians_hex) != 24*bins:
            raise ValueError("transverse face lost its original broad medians")
        encoded = saved.broad_medians_hex
        wide = np.frombuffer(bytes.fromhex(encoded), dtype='<u4').reshape(bins, 3)
        if np.any(wide > 2*65535):
            raise ValueError("invalid transverse stock reading")
    else:
        wide = np.concatenate([_twice_stripe_medians(source[a*step:b*step, t-radius:t+radius+1],
                    b-a, step, 2*radius+1) for a, b, *_ in scans for t in traces])
        encoded = wide.tobytes().hex()
    cursor, contacts = 0, []
    for a, b, limits, paths, high in scans:
        end = cursor+n*(b-a)
        block = wide[cursor:end].reshape(n, b-a, 3)*.5
        both = np.stack((rows[:, a-first:b-first], block))
        if np.any(both >= exterior-NATIVE_CODE):
            return TransverseContactRead(encoded, ())
        observed = _contact(traces, both, _distance(block, planes) == 0, limits, paths, high, a,
                            reference, step, small, broad, slope)
        if observed is None:
            return TransverseContactRead(encoded, ())
        contacts.append(observed)
        cursor = end
    return TransverseContactRead(encoded, tuple(contacts))
