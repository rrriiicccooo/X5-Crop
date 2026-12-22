"""Close the end of a measured film band at the raster, preserving both sides of every stock wall."""

from dataclasses import dataclass

import numpy as np

from ...domain import FiniteInterval, ObservationId
from .model import BoundaryAxis, NATIVE_CODE
from .native_clipped_optical_ordinals import _read_rgb
from .native_compartment_work import NativeCompartmentStage as Stage
from .native_photo_material_membership import _pack, _unpack
from .native_separated_coverage import FullScanProtection
from .native_strip_scan import strip_background
from .template_frame_width import NativeCompartmentWidthEvidence


@dataclass(frozen=True, slots=True)
class ProjectedScanProtection(FullScanProtection):
    source_id: str
    lane_id: str
    width_axis: BoundaryAxis
    source_shape: tuple[int, int]
    intervals: tuple[tuple[FiniteInterval, FiniteInterval], ...]
    walls: tuple[FiniteInterval, ...]
    height_ids: tuple[ObservationId, ...]
    height: FiniteInterval
    measured: NativeCompartmentWidthEvidence
    cut_indices: tuple[int, ...]
    scanner_edge: ObservationId
    guard: int

    def __post_init__(self):
        length, normal = self.source_shape
        if ((self.source_id, self.lane_id) != (self.measured.source_id, self.measured.lane_id)
                or not isinstance(self.width_axis, BoundaryAxis) or self.guard <= 0
                or len(self.height_ids) != 2 or len({self.scanner_edge, *self.height_ids}) != 3
                or any(not isinstance(k, ObservationId) for k in (self.scanner_edge, *self.height_ids))
                or self.scanner_edge in self.measured.separator_material_ids
                or not set(self.height_ids).isdisjoint(self.measured.separator_material_ids)
                or not self.cut_indices or self.cut_indices != tuple(sorted(set(self.cut_indices)))
                or min(self.cut_indices) < 0 or len(self.walls) < 3 or len(self.intervals) != len(self.walls)+1
                or not 0 < self.height.minimum < self.height.maximum <= self.intervals[0][1].width
                or any(not -.5 < x.minimum < x.maximum < length-.5
                       or not -.5 < y.minimum < y.maximum < normal-.5 or y != self.intervals[0][1]
                       for x, y in self.intervals)
                or any(not a.minimum < w.minimum == b.minimum < a.maximum == w.maximum < b.maximum
                       for (a, _), (b, _), w in zip(self.intervals[:-1], self.intervals[1:], self.walls, strict=True))):
            raise ValueError("projected scan lost its source, independent dimensions, or shared stock walls")


@dataclass(frozen=True, slots=True)
class ProjectedScanRead:
    exterior_hex: str
    protection: ProjectedScanProtection | None = None


def _outside(rgb, low, high):
    return np.all((rgb >= low) & (rgb <= high), axis=-1)


def _terminal(mask, band, length, traces, depths, gap, broad):
    # Coordinates run from the outermost source pixel inward. Account for
    # every departure, including isolated pixels, outside the paired field.
    depth, normal = mask.shape
    if (not 0 < depth < length or length-depth > band.columns[1]-broad
            or not traces or len(traces) != len(depths) or traces != tuple(sorted(set(traces)))
            or traces[0] < 0 or traces[-1] >= normal or not 0 < gap < broad):
        return None
    first = np.where(mask.all(axis=0), depth, mask.argmin(axis=0))
    if any(not a <= first[t] <= b for t, (a, b) in zip(traces, depths, strict=True)):
        return None
    sites = np.flatnonzero(first < depth)
    if (not sites.size or sites[0] > traces[0] or sites[-1] < traces[-1]
            or sites[0]-gap-.5 < band.transverse.minimum or sites[-1]+gap+.5 > band.transverse.maximum
            or first.min() < broad+2*gap):
        return None
    # The end of the field may precede the last non-background pixel.
    # Keep the larger extent and the transition guard, never clip a line.
    return max(band.columns[1], length-int(first.min()))+gap-.5


def _all_inside(intervals, roles, texture, cuts):
    def inside(ordinal, box):
        x, y = intervals[ordinal-1]
        return (x.minimum <= box.top-.5 < box.bottom-.5 <= x.maximum
                and y.minimum <= box.left-.5 < box.right-.5 <= y.maximum)

    if not cuts or not set(cuts) < set(roles.compartments[0].witness_indices):
        return False
    for part in roles.compartments:
        if not part.witness_indices or any(not inside(part.ordinal, roles.original_witnesses[i][0])
                                           for i in part.witness_indices if i not in cuts):
            return False
    return (all(inside(r.ordinal, r.cell) for r in texture.confirmed)
            and all(inside(r.ordinal, r.cell) for row in texture.projected_ends.chains for r in row)
            and all(inside(s.role_index//2+1, s.positive) for s in texture.projected_width.sites
                    if s.positive is not None)
            and all(inside(len(intervals), p.cell) for p in texture.connected_scene.sites))


def measure_projected_scan(source, shape, query, template, walls, roles, texture, kernels, work, replay):
    band = getattr(texture, "projected_band", None)
    if (band is None or band.head is None or not band.head.cut_indices
            or texture.projected_width is None or texture.projected_width.evidence is None
            or texture.connected_scene is None or not texture.connected_scene.high or not texture.connected_scene.sites
            or template.direction != 1 or len(walls)+1 != template.count
            or len(roles.compartments) != template.count):
        return None
    end = texture.projected_ends
    traces = query.trace_positions_px
    lattice = tuple(sorted((*traces, *((a+b)//2 for a, b in zip(traces, traces[1:]) if b-a > 1))))
    n = len(lattice)
    if not n:
        return None
    encoded = texture.ends[1].original_profiles
    initial = len(encoded)//(12*n)
    extra = len(end.extra_profiles)//(12*n)
    length, normal = shape
    depth = initial+extra
    local, broad, gap = kernels
    if (not end.high or len(end.signed_depths) != n or not 0 < initial < depth < length
            or not band.columns[0] <= length-depth <= band.columns[1]-broad):
        return None
    count = (len(roles.original_witnesses)+len(texture.confirmed)+len(texture.projected_width.sites)
             +n+template.count)
    area = depth*normal
    keep = 32768+area+4096*template.count
    visits = 16384+64*area+128*n*depth+512*count*(1+template.count)
    if not work.reserve(Stage.STOCK_OPTICAL_TERMINALS, visits, keep+65536+64*area+2048*count, retain=keep):
        return None
    if source is None and replay is None:
        raise ValueError("missing original terminal background mask")
    floor, ceiling, _ = strip_background(walls)
    low = np.asarray(floor, dtype=np.int32)-NATIVE_CODE
    upper = np.asarray(ceiling, dtype=np.int32)
    mask = (_unpack(replay.exterior_hex, (depth, normal)) if source is None
            else _outside(source[::-1][:depth], low, upper))
    # Verify the common pixels against every initial and supplementary
    # signed ray. Neither mask alone can substitute for these RGB profiles.
    for start, data, size in ((0, encoded, initial), (initial, end.extra_profiles, extra)):
        rgb = _read_rgb(data, (n, size))
        if not np.array_equal(mask[start:start+size, lattice].T, _outside(rgb, low, upper)):
            raise ValueError("terminal background changed an original signed ray")
    raw = _pack(mask)
    stop = _terminal(mask, band, length, lattice, end.signed_depths, gap, broad)
    if stop is None or stop >= length-.5:
        return ProjectedScanRead(raw)
    spans = tuple(FiniteInterval(w.first-.5, w.first+len(w.material)-.5) for w in walls)
    starts = (band.head.core[0]-.5, *(w.minimum for w in spans))
    ends = (*(w.maximum for w in spans), stop)
    if any(b-a < template.frame_width_px.minimum for a, b in zip(starts, ends, strict=True)):
        return ProjectedScanRead(raw)
    intervals = tuple((FiniteInterval(a, b), band.transverse) for a, b in zip(starts, ends, strict=True))
    cuts = band.head.cut_indices
    if not _all_inside(intervals, roles, texture, cuts):
        return ProjectedScanRead(raw)
    height = texture.projected_height
    return ProjectedScanRead(raw, ProjectedScanProtection(work.source_id, query.lane_id, query.boundary_axis,
        shape, intervals, spans, height.observation_ids, height.measured_height_px,
        texture.projected_width.evidence, cuts, end.exterior_id, local//2))
