"""Independent first exits from connected film on the original sequence rays."""

from dataclasses import dataclass
import math

import numpy as np

from ...domain import FiniteInterval, ObservationId
from .model import (
    PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC, SPATIAL_SUPPORT_REGION_COUNT, spatial_support_region_index,
)
from .native_compartment_work import NativeCompartmentStage as Stage
from .native_film_material import _distance
from .native_registered_contacts import _departure, profile_batches
from .native_stock_partition import _stock_trace_sampling
from .native_strip_binding import StripFaceBinding, bind_strip_face, opposite_role, prepare_strip_bindings
from .native_transverse_contact import TransverseContact
from .robust_line_fit import physical_line_region


@dataclass(frozen=True, slots=True)
class StripDeparture:
    role_index: int
    contact_id: ObservationId
    contact: TransverseContact


@dataclass(frozen=True, slots=True)
class StripDepartureRead:
    additional_medians_hex: str
    faces: tuple[StripDeparture, ...]
    bindings: tuple[StripFaceBinding, ...] = ()

    def __post_init__(self):
        roles = tuple(f.role_index for f in self.faces)
        if (not self.additional_medians_hex or len(self.additional_medians_hex) % 24
                or roles != tuple(sorted(set(roles))) or any(r < 1 for r in roles)
                or len({f.contact_id for f in self.faces}) != len(roles)):
            raise ValueError("strip departures require an ordered, non-repeated set of measured faces")
        supported = {f.role_index: f.contact_id for f in self.faces}
        bound = tuple(b.role_index for b in self.bindings)
        if (bound != tuple(sorted(set(bound))) or set(bound) & set(roles)
                or len({b.edge_id for b in self.bindings}) != len(bound)
                or any(supported.get(opposite_role(b.role_index)) != b.partner_contact_id for b in self.bindings)):
            raise ValueError("strip face must have one opposite recorded departure on its own wall")


def _attached_run(stock, wall, trace, first, step, radii):
    """The same unbroken two-scale run must meet the unpatched wall on this ray."""
    low, high = wall.original_stock_columns
    if trace-radii[1] < low or trace+radii[1] >= high:
        return None
    start = math.ceil(wall.first/step)-first
    stop = (wall.first+len(wall.material))//step-first
    hits = np.flatnonzero(np.diff(stock.all(axis=0), prepend=False, append=False))
    runs = [(a, b) for a, b in zip(hits[::2], hits[1::2], strict=True) if a < stop and b > start]
    if len(runs) != 1:
        return None
    a, b = runs[0]
    left = (max(a, start)+first)*step-wall.first
    right = (min(b, stop)+first)*step-wall.first
    if left >= right:
        return None
    # The very same whole bin needs original film at the trace and a
    # majority of the connected component in both transverse footprints.
    rows = wall.material[left:right]
    common = rows[:, trace].reshape(-1, step).any(axis=1)
    for r in radii:
        area = step*(2*r+1)
        patch = rows[:, trace-r:trace+r+1].reshape(-1, area)
        common &= 2*patch.sum(axis=1) > area
    return (int(a), int(b)) if common.any() else None


def _front(block, mask, runs, traces, first, step, small, broad, radius, reference, end, corridor,
           *, common_channels=None):
    """Keep even a weak departure in the envelope. It can never contradict an anchor."""
    sites, spans, strong, constraints = [], [], [], []
    regions = [0]*SPATIAL_SUPPORT_REGION_COUNT
    pad = (small+1)*step
    for i, (trace, (a, b)) in enumerate(zip(traces, runs, strict=True)):
        rows = block[:, i, :b][:, ::-1] if end else block[:, i, a:]
        masks = mask[:, i, :b][:, ::-1] if end else mask[:, i, a:]
        channels = np.ones(3, dtype=bool)
        picks = []
        for row, stock in zip(rows, masks, strict=True):
            outside = np.flatnonzero(~stock)
            if not outside.size or outside[0] < small or outside[0]+broad > len(row):
                return None
            k = int(outside[0])
            picks.append((first+(b-k if end else a+k))*step)
            if common_channels is not None and stock[k:k+broad].any():
                return None
            # A second sustained film run in the near shoulder makes this
            # a split response. Do not skip it or vote through the split.
            if np.lib.stride_tricks.sliding_window_view(stock[k:k+broad], small).all(axis=1).any():
                channels[:] = False
            reading = _departure(row, stock, small, broad, None, None, 1)
            if reading is None:
                channels[:] = False
            else:
                channels &= reading[1]
        left, right = min(picks), max(picks)
        if right-left > step:
            return None
        if common_channels is not None:
            common_channels &= channels
            if common_channels.sum() < 2:
                return None
        # A weak or split ray cannot localize the face. Keep the whole
        # searched corridor on it. Only a fully signed ray can veto an edge.
        span = (FiniteInterval(left-.5-pad, right-.5+pad) if channels.sum() >= 2
                else corridor)
        sites.append(tuple(sorted(set(picks))))
        spans.append(span)
        constraints.extend((x, span) for x in (trace-radius-.5, trace+radius+.5))
        if channels.sum() >= 2:
            regions[spatial_support_region_index(traces, trace)] += 1
        if channels.all():
            strong.append(trace)
    if min(regions) < 2 or len({spatial_support_region_index(traces, t) for t in strong}) != len(regions):
        return None
    slope = math.tan(math.radians(SPEC.maximum_measurable_line_angle_degrees))
    region = physical_line_region(tuple(constraints), slope, reference)
    return None if region is None else TransverseContact(tuple(sites), tuple(spans), tuple(strong), region)


def _wide_range(local, left, right, broad):
    """Bound all possible first departures without picking a particular run."""
    # A run touching a whole bin of this wall must end no later than
    # the first non-stock bin beyond either side on that same ray.
    if not local[:, left:right].any(axis=1).all():
        return None
    before = np.where(~local[:, :left], np.arange(left)+1, 0).max(axis=1)
    after = np.where(~local[:, right:], np.arange(right, local.shape[1]), local.shape[1]).min(axis=1)
    # Include the other kernel's allowed one-bin offset and its full
    # shoulder. A more distant departure cannot pass the scale check.
    return max(0, int(before.min())-broad-1), min(local.shape[1], int(after.max())+broad+1)


def _spectral_contact(block, wall, spectra, runs, traces, first, step, small, broad, radii,
                      reference, end, corridor, *, original):
    """Require both scales to leave the same original stock run, with no return."""
    signed = np.stack([_distance(rows, plane) == 0 for rows, plane in zip(block, spectra, strict=True)])
    cores = []
    for i, (trace, (a, b)) in enumerate(zip(traces, runs, strict=True)):
        core = _attached_run(signed[:, i], wall, trace, first, step, radii)
        if core is None or not a <= core[0] < core[1] <= b or core[1]-core[0] < small:
            return None
        # A jointly signed first exit at the original scale is a competing
        # measurement even when a different ray prevented a complete face.
        if core != (a, b) or not np.array_equal(original[:, i], signed[:, i]):
            colors = block[:, i, :b][:, ::-1] if end else block[:, i, a:]
            masks = original[:, i, :b][:, ::-1] if end else original[:, i, a:]
            pair = [_departure(row, stock, small, broad, None, None, 1)
                    for row, stock in zip(colors, masks, strict=True)]
            if (all(p is not None for p in pair) and abs(pair[0][0]-pair[1][0]) <= 1
                    and (pair[0][1] & pair[1][1]).sum() >= 2):
                # Compare each kernel in absolute bin coordinates. A common
                # run endpoint alone can hide a disagreement on the other scale.
                other = signed[:, i, :core[1]][:, ::-1] if end else signed[:, i, core[0]:]
                for reading, new in zip(pair, other, strict=True):
                    outside = np.flatnonzero(~new)
                    prior = b-reading[0] if end else a+reading[0]
                    if not outside.size or abs(prior-(core[1]-outside[0] if end else core[0]+outside[0])) > 1:
                        return None
        cores.append(core)
    common = np.ones(3, dtype=bool)
    contact = _front(block, signed, cores, traces, first, step, small, broad, radii[1],
                     reference, end, corridor, common_channels=common)
    if contact is None:
        return None
    return contact, tuple(map(int, np.flatnonzero(common)))


def measure_strip_departures(source, shape, query, walls, intervals, medians, planes, maximum_gap, work, saved,
                             *, spectra=(), edges=(), raw=None, measurements=(), bands=()):
    """Read each missing bin once. Neither the read plan nor the contacts use a fit."""
    sampling = _stock_trace_sampling(query, shape)
    if sampling is None or len(walls) < 2:
        return None
    local, step, count = sampling
    traces = query.trace_positions_px
    scale = query.boundary_axis_scale_px_per_mm.maximum
    small = math.ceil(SPEC.local_window_px(scale)/step)
    broad = math.ceil(SPEC.broad_material_window_px(scale)/step)
    radius = (SPEC.broad_material_window_px(query.trace_axis_scale_px_per_mm.maximum)-1)//2
    reach = math.ceil(maximum_gap/step)+broad
    n, m = len(traces), len(walls)
    if not work.reserve(Stage.MATERIAL_FACE_PLAN, 8192+256*(n+m), 16384+1024*(n+m)):
        return None
    probes = tuple((wall.first//step-reach, math.ceil((wall.first+len(wall.material))/step)+reach)
                   for wall in walls)
    if (not 1 < small < broad or not 0 < local < radius or traces[0] < radius or traces[-1]+radius >= shape[1]
            or any(a+2*radius >= b for a, b in zip(traces, traces[1:]))
            or len(intervals) != 1
            or not 0 <= intervals[0][0] <= probes[0][0] < probes[-1][1] <= intervals[0][1] <= count
            or any(a[1] > b[0] for a, b in zip(probes, probes[1:]))):
        return None
    base, stop = intervals[0]
    total = n*sum(b-a for a, b in probes)
    planning = 8192+4*len(medians)+total*(256+48*len(planes))
    peak = 32768+16*len(medians)+128*total*(len(planes)+8)
    if not work.reserve(Stage.MATERIAL_FACE_PLAN, planning, peak):
        return None
    previous = np.frombuffer(bytes.fromhex(medians), dtype='<u4').reshape(n, stop-base, 3)
    planned = []
    for j, (wall, (a, b)) in enumerate(zip(walls, probes, strict=True)):
        local_mask = _distance(previous[:, a-base:b-base]*.5, planes) == 0
        limits = _wide_range(local_mask, math.ceil(wall.first/step)-a, (wall.first+len(wall.material))//step-a, broad)
        if limits:
            planned.append((j, (a+limits[0], a+limits[1])))
    if not planned:
        return None
    ranges = tuple(r for _, r in planned)
    bins = 2*n*sum(b-a for a, b in ranges)
    sites = (bins//2)*step*(2*radius+1)
    stripe = max(b-a for a, b in ranges)*step*(2*radius+1)
    keep = 32768+24*bins+16384*n*m
    scratch = 65536+16*len(medians)+128*stripe+128*bins*(len(planes)+8)+512*n*n
    visits = 32768+64*sites+bins*(512+48*len(planes))+8192*m*n*n
    if not work.reserve(Stage.MATERIAL_FACE_WIDTH, visits, keep+scratch, retain=keep):
        return None
    radii = local, radius
    batches, encoded = profile_batches(source, ranges, step, traces, radii, intervals, previous, saved)
    registered = prepare_strip_bindings(work, query, measurements, edges, bands, spectra,
                                        bins, sites, len(planned), scratch)
    faces = []
    bindings = []
    for (j, (first, _)), block in zip(planned, batches, strict=True):
        wall = walls[j]
        mask = _distance(block, planes) == 0
        runs = tuple(_attached_run(mask[:, i], wall, t, first, step, radii) for i, t in enumerate(traces))
        if any(run is None or run[1]-run[0] < small for run in runs):
            continue
        corridor = FiniteInterval(probes[j][0]*step-.5, probes[j][1]*step-.5)
        before = len(faces)
        for role in (2*j+1, 2*j+2):
            face = _front(block, mask, runs, traces, first, step, small, broad, radius, (shape[1]-1)*.5,
                          bool(role % 2), corridor)
            if face is not None:
                key = ObservationId(f"{query.query_id}:strip-departure:{role}")
                faces.append(StripDeparture(role, key, face))
        if registered and len(faces) == before+1:
            partner = faces[-1]
            role = opposite_role(partner.role_index)
            result = _spectral_contact(block, wall, spectra, runs, traces, first, step, small, broad, radii,
                                       (shape[1]-1)*.5, bool(role % 2), corridor, original=mask)
            if result is not None:
                bound = bind_strip_face(query, role, *result, partner, edges, bands, raw, registered, radius)
                if bound is not None:
                    bindings.append(bound)
    if len({b.edge_id for b in bindings}) != len(bindings):
        bindings.clear()
    return StripDepartureRead(encoded, tuple(faces), tuple(bindings))
