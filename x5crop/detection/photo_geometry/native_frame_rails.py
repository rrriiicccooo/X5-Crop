"""Measure source-side aperture evidence without fitting a photo template."""

from dataclasses import dataclass
import math

import numpy as np
from scipy.ndimage import label

from ...domain import FiniteInterval, ObservationId
from .model import (BoundaryAxis, BoundaryEvidenceState, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC,
                    independent_spatial_support_count)
from .native_exterior_cross_support import NATIVE_CODE, _signed_flank_contrast
from .observation_types import BoundaryEdgeMeasurementBasis, BoundaryEdgeObservation, SeparatorMaterialPolarity
from .robust_line_fit import physical_line_region


@dataclass(frozen=True, slots=True)
class FrameRailParent:
    edge: BoundaryEdgeObservation
    raw_positions: tuple[tuple[int, FiniteInterval], ...]

    def __post_init__(self):
        if (not isinstance(self.edge,BoundaryEdgeObservation)
                or tuple(trace for trace,_ in self.raw_positions)!=self.edge.trace_coordinates_px):
            raise ValueError('native Frame rail changed its original edge traces')


@dataclass(frozen=True, slots=True)
class FrameRailPlan:
    band_id: ObservationId
    query_id: str
    width_axis: BoundaryAxis
    trace_interval: tuple[int, int]
    coordinate_interval: tuple[int, int]
    stride: int
    kernels: tuple[int, int]
    traces: tuple[int, ...]
    parents: tuple[FrameRailParent, FrameRailParent]
    directionless_target: ObservationId | None
    screen_partial_pair: bool = False

    def __post_init__(self):
        low,high = self.trace_interval
        first,past = self.coordinate_interval
        small,large = self.kernels
        if (not self.query_id or not isinstance(self.width_axis,BoundaryAxis)
                or not 0<=low<high or not 0<=first<past
                or self.stride<=0 or (high-low)%self.stride or not 0<small<large
                or past-first<=2*large or not self.traces or not low<=self.traces[0]<self.traces[-1]<high
                or tuple(sorted(set(self.traces)))!=self.traces
                or tuple(parent.edge.polarity for parent in self.parents)!=(-1,1)
                or any(not set(parent.edge.trace_coordinates_px).issubset(self.traces) for parent in self.parents)
                or tuple(parent.edge.observation_id for parent in self.parents
                         if parent.edge.full_direction_interval_degrees is None)
                   != (() if self.directionless_target is None else (self.directionless_target,))
                or type(self.screen_partial_pair) is not bool
                or self.screen_partial_pair and self.directionless_target is not None):
            raise ValueError('native Frame rail changed its registered source window or raw families')

    @property
    def tile_count(self):
        first, past = self.trace_interval
        return (past-first)//self.stride

    @property
    def coordinate_count(self):
        first, past = self.coordinate_interval
        return past-first

    @property
    def value_visit_bound(self):
        probes = len(self.traces) if self.screen_partial_pair else 0
        return self.value_bound(self.tile_count, probes)

    def value_bound(self, tile_count, probe_count):
        sites = tile_count * self.stride * self.coordinate_count
        return 160 * sites + 128 * (len(self.traces)+1)**2 + 8192 + 256 * probe_count * self.coordinate_count

    @property
    def temporary_byte_bound(self):
        sites = self.tile_count * self.stride * self.coordinate_count
        return 80 * sites + 65536


@dataclass(frozen=True, slots=True)
class FrameRailSamplingEnclosure:
    band_id: ObservationId
    observation_id: ObservationId
    position_px: FiniteInterval
    direction_degrees: FiniteInterval


@dataclass(frozen=True, slots=True)
class FrameRailPartialContact:
    band_id: ObservationId
    observation_id: ObservationId
    other_observation_id: ObservationId
    trace_extent_px: FiniteInterval


@dataclass(frozen=True, slots=True)
class FrameRailRead:
    plan: FrameRailPlan
    twice_median_rgb_hex: str
    proof: FrameRailSamplingEnclosure | FrameRailPartialContact | None
    rejected_probe_traces: tuple[int, ...] = ()

    @property
    def value_visit_bound(self):
        if not self.rejected_probe_traces:
            return self.plan.value_visit_bound
        tiles = {_trace_tile(self.plan, trace) for trace in self.rejected_probe_traces}
        return self.plan.value_bound(len(tiles), len(self.rejected_probe_traces))

    @property
    def retained_byte_bound(self):
        return 8192 + len(self.twice_median_rgb_hex) + 512 * sum(len(parent.raw_positions)
                                                               for parent in self.plan.parents)


def frame_rail_plans(bands, by_id, raw, query, trace_interval, coordinate_length):
    """Compile one source read per missing physical fact in an original dark separator."""
    stride = SPEC.local_window_px(query.trace_axis_scale_px_per_mm.maximum)
    scale = query.boundary_axis_scale_px_per_mm.maximum
    short, long = SPEC.transition_gap_px(scale), SPEC.local_window_px(scale)
    low, high = trace_interval
    high = low + (high-low)//stride*stride
    traces = query.trace_positions_px
    if (not 0 <= low < high or not 0 < short < long
            or not low <= traces[0] < traces[-1] < high):
        return ()
    reads = []
    directionless = set()
    for band in bands:
        if (band.evidence_state != BoundaryEvidenceState.SUPPORT
                or band.material_polarity != SeparatorMaterialPolarity.DARK
                or band.material_support_region_count not in (2,3)):
            continue
        left, right = (by_id.get(key) for key in (band.left_edge_observation_id, band.right_edge_observation_id))
        if (left is None or right is None or (left.polarity,right.polarity) != (-1,1)
                or any(edge.measurement_basis not in (BoundaryEdgeMeasurementBasis.DIRECT_TRACE,
                                                      BoundaryEdgeMeasurementBasis.DIRECT_WITH_AGGREGATE)
                       or not edge.qualified_anchor_roles for edge in (left,right))):
            continue
        edges = (left,right)
        regions = tuple(independent_spatial_support_count(traces,edge.trace_coordinates_px) for edge in edges)
        missing = tuple(edge for edge in edges if edge.full_direction_interval_degrees is None)
        if missing:
            if (len(missing)!=1 or regions!=(3,3) or band.material_support_region_count!=3
                    or missing[0].observation_id in directionless):
                continue
            bounds = _directionless_interval(missing[0], low, high)
        else:
            if (band.material_support_region_count!=2 or set(regions)!={2,3}
                    or any(edge.physical_line_region is None for edge in edges)):
                continue
            bounds = _paired_interval(edges, low, high)
        if bounds is None:
            continue
        first, past = math.floor(bounds.minimum)-long, math.ceil(bounds.maximum)+long
        if not 0 <= first < past <= coordinate_length or past-first<=2*long:
            continue
        parents = []
        for edge in edges:
            selected = tuple(raw.get(key) for key in edge.transition_ids)
            if (any(p is None or p.polarity!=edge.polarity for p in selected)
                    or len({p.query_id for p in selected})!=1
                    or tuple(p.trace_coordinate_px for p in selected)!=edge.trace_coordinates_px
                    or not set(edge.trace_coordinates_px).issubset(traces)):
                break
            parents.append(FrameRailParent(edge, tuple((p.trace_coordinate_px,p.physical_position_interval_px)
                                                       for p in selected)))
        if len(parents)==len(edges):
            target = None if not missing else missing[0].observation_id
            reads.append(FrameRailPlan(band.observation_id,query.query_id,query.boundary_axis,(low,high),(first,past),
                                       stride,(short,long),traces,tuple(parents),target))
            if target is not None:
                directionless.add(target)
    return tuple(reads)


def _maximum_slope():
    return math.tan(math.radians(SPEC.maximum_measurable_line_angle_degrees))


def _directionless_interval(edge, first, past):
    extra = _maximum_slope()*max(abs(edge.reference_trace_px-row) for row in (first,past-1))
    pos = edge.full_position_interval_px
    return FiniteInterval(pos.minimum-extra,pos.maximum+extra)


def _paired_interval(edges, first, past):
    extents = tuple(tuple(edge.physical_line_region.project(trace) for trace in (first-.5,past-.5)) for edge in edges)
    if any(a.maximum>=b.minimum for a,b in zip(*extents,strict=True)):
        return None
    return FiniteInterval(min(row.minimum for rows in extents for row in rows)-1,
                          max(row.maximum for rows in extents for row in rows)+1)


def _trace_tile(plan, trace):
    return (trace-plan.trace_interval[0])//plan.stride


def _anchored_rail(plan, parent, responses, x, y):
    edge = parent.edge
    if plan.directionless_target is not None:
        margin = _maximum_slope()*np.abs(y-edge.reference_trace_px)
        bounds = edge.full_position_interval_px
        low, high = bounds.minimum-margin, bounds.maximum+margin
    else:
        projected = tuple(edge.physical_line_region.project(float(trace)) for trace in y)
        low = np.asarray([value.minimum for value in projected])
        high = np.asarray([value.maximum for value in projected])
    mask = (x[:,None]>=low)&(x[:,None]<=high)
    for response in responses:
        mask &= np.all(-edge.polarity*response>=NATIVE_CODE,axis=2)
    labels,_ = label(mask)
    anchors = tuple(set(labels[(x>=interval.minimum)&(x<=interval.maximum),_trace_tile(plan,trace)])-{0}
                    for trace,interval in parent.raw_positions)
    matches = set.intersection(*anchors)
    return labels==next(iter(matches)) if len(matches)==1 else None


def _sampling_enclosure(plan, edge, rail, x):
    slope = _maximum_slope()
    margin = plan.kernels[0]+.5+(plan.stride-1)*slope
    limits = []
    for trace in plan.traces:
        coordinates = x[rail[:,_trace_tile(plan,trace)]]
        if not coordinates.size:
            return None
        limits.append((trace,FiniteInterval(float(coordinates[0])-margin,float(coordinates[-1])+margin)))
    envelope = physical_line_region(tuple(limits),slope,edge.reference_trace_px)
    if envelope is None:
        return None
    angles = tuple(-math.degrees(math.atan(s)) for _,s in envelope.vertices)
    measured = envelope.project(edge.reference_trace_px)
    full = edge.full_position_interval_px
    return FrameRailSamplingEnclosure(plan.band_id,edge.observation_id,
        FiniteInterval(min(full.minimum,measured.minimum),max(full.maximum,measured.maximum)),
        FiniteInterval(min(angles),max(angles)))


def _paired_contact(plan, rails, values, x):
    left,right = (parent.edge for parent in plan.parents)
    smaller = min((left,right),key=lambda edge:independent_spatial_support_count(plan.traces,edge.trace_coordinates_px))
    other = right if smaller is left else left
    raw_tiles = tuple(_trace_tile(plan,t) for t in smaller.trace_coordinates_px)
    shared = set(left.trace_coordinates_px)&set(right.trace_coordinates_px)
    donor_tiles = {_trace_tile(plan,t) for t in shared}
    if independent_spatial_support_count(plan.traces,tuple(shared))<2:
        return None
    first = plan.coordinate_interval[0]
    short,long = plan.kernels
    dark_spans = []
    donors = []
    contrast = np.zeros(plan.tile_count,dtype=bool)
    for index in np.flatnonzero(rails[0].any(axis=0)&rails[1].any(axis=0)):
        near,far = tuple(x[rail[:,index]] for rail in rails)
        a,b = math.ceil(near[-1])-first+short, math.floor(far[0])-first-short
        left_stop,right_first = math.floor(near[0])-first, math.ceil(far[-1])-first
        if not short<=left_stop<a<b<right_first<=len(values)-short or b-a<=2*long:
            continue
        middle=(a+b)//2
        if index in donor_tiles:
            donors.append(values[middle-short:middle+short+1,index])
        dark_spans.append((index,a,b))
        stock_upper = values[a:b,index].max(axis=0)
        inner_left = np.median(values[left_stop-short:left_stop,index],axis=0)
        inner_right = np.median(values[right_first:right_first+short,index],axis=0)
        contrast[index] = bool(np.all(np.minimum(inner_left,inner_right)-stock_upper>NATIVE_CODE))
    if len(donors)!=len(donor_tiles):
        return None
    samples = np.concatenate(donors)
    minimum,maximum = samples.min(axis=0),samples.max(axis=0)
    stock_mask = np.zeros(values.shape[:2],dtype=bool)
    for index,a,b in dark_spans:
        stock = values[a:b,index]
        stock_mask[a:b,index] = np.all((stock>=minimum-NATIVE_CODE)&(stock<=maximum+NATIVE_CODE),axis=1)
    components,_ = label(stock_mask)
    matches = set.intersection(*(set(components[:,index])-{0} for index in donor_tiles))
    if len(matches)!=1:
        return None
    observed = contrast & (components==next(iter(matches))).any(axis=0)
    first, last = raw_tiles[0],raw_tiles[-1]
    if not np.all(observed[first:last+1]):
        return None
    before, = np.nonzero(~observed[:first])
    after, = np.nonzero(~observed[last+1:])
    start = 0 if not before.size else int(before[-1])+1
    stop = len(observed) if not after.size else last+1+int(after[0])
    origin = plan.trace_interval[0]-.5
    return FrameRailPartialContact(plan.band_id,smaller.observation_id,other.observation_id,
        FiniteInterval(origin+start*plan.stride,origin+stop*plan.stride))


def _rail_coordinates(plan):
    first,_ = plan.coordinate_interval
    long = plan.kernels[-1]
    return first+long-.5+np.arange(plan.coordinate_count-2*long+1)


def _rail_responses(plan, values):
    long = plan.kernels[-1]
    return tuple(_signed_flank_contrast(values,kernel)[long-kernel:len(values)-long-kernel+1]
                 for kernel in plan.kernels)


def _evaluate_frame_rail(plan, values):
    x = _rail_coordinates(plan)
    y = plan.trace_interval[0]+(plan.stride-1)/2+plan.stride*np.arange(plan.tile_count)
    responses = _rail_responses(plan, values)
    parents = plan.parents if plan.directionless_target is None else tuple(parent for parent in plan.parents
                                                 if parent.edge.observation_id==plan.directionless_target)
    rails = tuple(_anchored_rail(plan,parent,responses,x,y) for parent in parents)
    if any(rail is None for rail in rails):
        return None
    return (_sampling_enclosure(plan,parents[0].edge,rails[0],x) if len(rails)==1
            else _paired_contact(plan,rails,values,x))


def _paired_probe_order(plan):
    left, right = (dict(parent.raw_positions) for parent in plan.parents)
    return tuple(sorted(((trace, (left[trace], right[trace])) for trace in left.keys() & right.keys()),
                        key=lambda item: (item[1][1].maximum - item[1][0].minimum, item[0])))


def _paired_probe_can_close(plan, trace, intervals, values, coordinates):
    tile = _trace_tile(plan, trace)
    center = plan.trace_interval[0] + tile * plan.stride + (plan.stride - 1) / 2
    responses = _rail_responses(plan, values)
    matches = []
    for parent, interval in zip(plan.parents, intervals, strict=True):
        region = parent.edge.physical_line_region.project(center)
        possible = (coordinates >= max(region.minimum, interval.minimum)) & (coordinates <= min(region.maximum, interval.maximum))
        for response in responses:
            possible &= np.all(-parent.edge.polarity * response >= NATIVE_CODE, axis=1)
        matches.append(coordinates[possible])
    left, right = matches
    short, long = plan.kernels
    # A full rail must hit both original faces on the donor tile. Its dark
    # core cannot be wider than the outermost compatible signed positions.
    return bool(left.size and right.size and math.floor(right[-1]) - math.ceil(left[0]) > 2 * (short + long))


def observe_frame_rail(field,plan):
    source = field.source_rgb if plan.width_axis==BoundaryAxis.X else field.source_rgb.transpose(1,0,2)
    low,high = plan.trace_interval
    first,past = plan.coordinate_interval
    pixels = source[low:high,first:past].reshape(plan.tile_count,plan.stride,past-first,3)
    paid = {}
    if plan.screen_partial_pair:
        coordinates = _rail_coordinates(plan)
        checked = []
        for trace, intervals in _paired_probe_order(plan):
            tile = _trace_tile(plan, trace)
            if tile not in paid:
                paid[tile] = np.median(pixels[tile], axis=0)
            checked.append(trace)
            if not _paired_probe_can_close(plan, trace, intervals, paid[tile], coordinates):
                prefix = np.stack(tuple(paid.values()), axis=1)
                saved = np.asarray(2*prefix, dtype='<u4').tobytes().hex()
                return FrameRailRead(plan, saved, None, tuple(checked))

    if paid:
        values = np.empty((plan.coordinate_count, plan.tile_count, 3), dtype=np.float64)
        first_tile = 0
        for tile in sorted(paid):
            if first_tile < tile:
                values[:, first_tile:tile] = np.median(pixels[first_tile:tile], axis=1).transpose(1, 0, 2)
            values[:, tile] = paid[tile]
            first_tile = tile + 1
        if first_tile < plan.tile_count:
            values[:, first_tile:] = np.median(pixels[first_tile:], axis=1).transpose(1, 0, 2)
    else:
        values = np.median(pixels, axis=1).transpose(1, 0, 2)
    saved = np.asarray(2*values,dtype='<u4').tobytes().hex()
    return FrameRailRead(plan,saved,_evaluate_frame_rail(plan,values))


def validate_frame_rail_read(read,plan):
    rejected = read.rejected_probe_traces
    if rejected:
        order = _paired_probe_order(plan)[:len(rejected)]
        if (not plan.screen_partial_pair or read.proof is not None
                or rejected != tuple(trace for trace, _ in order)):
            raise ValueError('native Frame rail changed its rejected original probes')
        tiles = tuple(dict.fromkeys(_trace_tile(plan, trace) for trace in rejected))
    else:
        tiles = range(plan.tile_count)
    if read.plan!=plan or len(read.twice_median_rgb_hex)!=24*plan.coordinate_count*len(tiles):
        raise ValueError('native Frame rail changed its registered window or sampling lattice')
    codes = np.frombuffer(bytes.fromhex(read.twice_median_rgb_hex),dtype='<u4')
    if np.any(codes>131070):
        raise ValueError('native Frame rail samples left original 16-bit precision')
    values = codes.reshape(plan.coordinate_count,len(tiles),3)*.5
    if rejected:
        coordinates = _rail_coordinates(plan)
        results = tuple(_paired_probe_can_close(plan, trace, intervals,
            values[:, tiles.index(_trace_tile(plan, trace))], coordinates) for trace, intervals in order)
        if results != (True,) * (len(rejected)-1) + (False,):
            raise ValueError('native Frame rail lost its original probe counterevidence')
        return
    if read.proof!=_evaluate_frame_rail(plan,values):
        raise ValueError('native Frame rail changed its source-side aperture evidence')
