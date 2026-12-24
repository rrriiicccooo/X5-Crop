"""Recheck paired stock samples and a connected separator that ends inside the scan."""

from dataclasses import dataclass

import numpy as np
from scipy import ndimage

from ...domain import FiniteInterval, ObservationId
from .model import SPATIAL_SUPPORT_REGION_COUNT, spatial_support_region_index
from .native_clipped_optical_ordinals import _read_rgb, _rgb_bytes
from .native_compartment_work import NativeCompartmentStage as Stage
from .native_film_material import _distance, paired_stock_color_planes
from .native_stock_partition import reserve_stock_interval_registration, stock_candidate_runs
from .native_strip_registration import paired_stock_probes


@dataclass(frozen=True, slots=True)
class PairedStockReference:
    band_ids: tuple[ObservationId | None, ...]
    windows: tuple[tuple[tuple[int, int, int], ...], ...]
    extra_rgb_hex: str
    planes: tuple[tuple[float, ...], ...]

    def __post_init__(self):
        ids = [k for k in self.band_ids if k is not None]
        if (len(ids) < 2 or len(set(ids)) != len(ids) or len(self.band_ids) != len(self.windows)
                or any((k is None) != (not group) for k, group in zip(self.band_ids, self.windows))
                or not self.extra_rgb_hex or not self.planes):
            raise ValueError("each paired sample must have its own original wall")


@dataclass(frozen=True, slots=True)
class ClosingStockContact:
    reference: PairedStockReference
    original_rgb_hex: str
    trace_extent: tuple[int, int]
    missing_trace: int
    material_extent: FiniteInterval

    def __post_init__(self):
        lo, hi = self.trace_extent
        if (not self.original_rgb_hex or not 0 <= lo < hi or lo <= self.missing_trace <= hi
                or self.material_extent.minimum < -.5 or self.material_extent.width < 1):
            raise ValueError("the measured component must stop before the unresolved trace")


def paired_reference(source, shape, query, donors, runs, stock, colors, intervals, medians,
                     minimum_length, search_radius, maximum_gap, local, short, work, replay):
    """Keep the first search. Every preselected donor must be inside a different measured run and core."""
    count = len(runs)
    if not 2 <= len(donors) <= count or len(intervals) != 1:
        return None
    units = count + sum(1+len(group) for _, group in donors)
    if not work.reserve(Stage.STOCK_STRIP_PROFILE, 8192+128*units*(count+1), 16384+1024*units):
        return None
    cores = paired_stock_probes(runs, stock.normal_windows, local, short)
    if not cores or len(cores) != count:
        return None
    ids, groups = [None]*count, [()]*count
    for band, windows in donors:
        hits = [i for i, ((a, b), (c, d)) in enumerate(zip(runs, cores, strict=True))
                if all(max(a, c) <= x < y <= min(b, d) for _, x, y in windows)]
        if len(hits) != 1 or ids[hits[0]] is not None:
            return None
        ids[hits[0]], groups[hits[0]] = band.observation_id, windows
    first = ids.index(stock.observation_id)
    extra = tuple(w for i, group in enumerate(groups) if i != first for w in group)
    n = sum(y-x for _, x, y in extra)
    size = n + len(colors)
    keep = 8192+512*(units+size)
    if not work.reserve(Stage.BARRIER_REFERENCE, 8192+128*size+64*size**2, keep+65536*size, retain=keep):
        return None
    if source is None:
        if replay is None or replay.gap.closing is None:
            raise ValueError("missing paired partial stock samples")
        values = _read_rgb(replay.gap.closing.reference.extra_rgb_hex, (n,))
    else:
        values = np.concatenate([source[x:y, t] for t, x, y in extra])
    all_colors = np.concatenate((colors, values))
    planes = paired_stock_color_planes(all_colors.astype(float))
    if not planes:
        return None
    reference = PairedStockReference(tuple(ids), tuple(groups), _rgb_bytes(values), planes)
    if not reserve_stock_interval_registration(shape, query, reference, work, row_intervals=intervals):
        return None
    checked = stock_candidate_runs(query, shape, reference, medians, minimum_length=minimum_length,
                                   row_intervals=intervals, trace_search_radius=search_radius)
    if len(checked) != count or any(
            not (c <= a < b <= d and d-c <= maximum_gap)
            for (a, b), (c, d) in zip(runs, checked, strict=True)):
        return None
    return reference, all_colors


def closing_contact(source, query, rows, records, values, reference, broad, work, replay):
    """Require one actual four-connected component, observed in three regions, with one open end."""
    traces = query.trace_positions_px
    start = min(a for _, _, _, a, _ in rows)-broad
    stop = max(b for _, _, _, _, b in rows)+broad
    lo, hi = min(r[2] for r in rows), max(r[2] for r in rows)
    if (lo, hi) != (traces[0], traces[-1]) or start < 0:
        return None
    area = (stop-start)*(hi-lo+1)
    facets = len(reference.planes)
    keep = 8192+12*area
    if not work.reserve(Stage.STOCK_STRIP_PROFILE, 8192+(260+64*facets)*area,
                        keep+(512+32*facets)*area, retain=keep):
        return None
    if source is None:
        if replay is None or replay.gap.closing is None:
            raise ValueError("missing closing stock component")
        rgb = _read_rgb(replay.gap.closing.original_rgb_hex, (stop-start, hi-lo+1))
    else:
        rgb = source[start:stop, lo:hi+1]
        if rgb.shape != (stop-start, hi-lo+1, 3):
            return None
    hull = np.asarray(reference.planes)
    mask = _distance(rgb.reshape(-1, 3), hull).reshape(rgb.shape[:2]) == 0
    components, _ = ndimage.label(mask)
    regions = [set(), set()]
    offset, identity = 0, None
    missing = set()
    direct = set(records[0].transition_ids)
    for left, _, t, a, b in rows:
        patch = rgb[a-start:b-start, t-lo]
        if not np.array_equal(patch, values[offset:offset+b-a]):
            raise ValueError("partial stock component changed an original interior")
        offset += b-a
        labels = components[a-start:b-start, t-lo]
        if not np.any(labels):
            if left not in direct or t not in (lo, hi):
                return None
            missing.add(t)
            continue
        if identity is None:
            identity = labels[0]
        if not identity or np.any(labels != identity) or _distance(np.median(patch, axis=0)[None], hull)[0]:
            return None
        regions[int(left not in direct)].add(spatial_support_region_index(traces, t))
    if len(missing) != 1 or any(len(g) != SPATIAL_SUPPORT_REGION_COUNT for g in regions):
        return None
    component = components == identity
    if component[0].any() or component[-1].any():
        return None
    columns = np.flatnonzero(component.any(axis=0))+lo
    extent = int(columns[0]), int(columns[-1])
    absent, = missing
    if extent[0] <= absent <= extent[1]:
        return None
    sites = np.flatnonzero(component.any(axis=1))+start
    material = FiniteInterval(int(sites[0])-.5, int(sites[-1])+.5)
    return ClosingStockContact(reference, _rgb_bytes(rgb), extent, absent, material)
