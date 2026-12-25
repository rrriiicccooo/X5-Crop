"""Two independent interior exposures adjoining a registered stock reference."""

from dataclasses import dataclass
import math

import numpy as np

from ...domain import FiniteInterval, ObservationId
from .model import (
    NATIVE_CODE, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC, SPATIAL_SUPPORT_REGION_COUNT,
    spatial_support_region_index,
)
from .native_aperture_rim import NativeRimHeightRead
from .native_compartment_work import NativeCompartmentStage as Stage
from .native_film_material import _distance
from .native_interior_scan import InteriorScanRead, measure_interior_scan
from .native_opposite_stock_rim import OppositeRimRead, _opposite
from .native_separated_rim import measure_enclosed_height
from .native_stock_partition import _stock_trace_sampling, _twice_stripe_medians
from .native_stripe_face import _step_channels
from .native_stripe_width import _width
from .native_transverse_contact import TransverseContactRead, connected_stock_rows, measure_transverse_contacts
from .robust_line_fit import physical_line_region
from .template_frame_width import NativeCompartmentWidthEvidence


@dataclass(frozen=True, slots=True)
class InteriorFront:
    cuts: tuple[int, ...]
    three_channel_traces: tuple[int, ...]
    position: FiniteInterval


@dataclass(frozen=True, slots=True)
class InteriorPairRead:
    first_ordinal: int
    additional_medians_hex: str
    fronts: tuple[InteriorFront, ...] = ()
    evidence: NativeCompartmentWidthEvidence | None = None
    rim: NativeRimHeightRead | None = None
    opposite_rims: tuple[OppositeRimRead, ...] = ()
    scan: InteriorScanRead | None = None
    transverse: TransverseContactRead | None = None
    adjoining_rim: NativeRimHeightRead | None = None

    @property
    def measured_transverse_rim(self):
        if self.transverse is None or self.scan is None or not self.scan.frame_extents:
            return None
        return self.adjoining_rim or self.rim

    def __post_init__(self):
        if self.adjoining_rim is not None:
            rim = self.adjoining_rim
            if (self.transverse is None or not self.fronts or self.rim is None or self.rim.measured_height_px is not None
                    or len(rim.attempts) != 1 or rim.attempts[0].physical_ordinal != self.first_ordinal+1
                    or rim.attempts[0].measured_height_px != rim.measured_height_px
                    or len(set(rim.observation_ids)) != (0 if rim.measured_height_px is None else 2)):
                raise ValueError("adjoining photo lost its own signed transverse measurements")
        size = self.adjoining_rim or self.rim
        if self.transverse is not None and (self.additional_medians_hex or self.fronts and (
                len(self.transverse.contacts) != len(self.fronts)
                or any(_transverse_front(item) != front for item, front in zip(
                    self.transverse.contacts, self.fronts, strict=True)))):
            raise ValueError("interior proof changed its registered transverse contours")
        if (self.first_ordinal < 2 or (self.evidence is None) != (not self.fronts)
                or self.scan is not None and (size is None or size.measured_height_px is None
                    or self.transverse is None and (len(self.opposite_rims) != 2
                        or any(r.face is None for r in self.opposite_rims) or self.scan.frame_extents)
                    or self.transverse is not None and self.scan.grid_limits)
                or self.opposite_rims and (not self.fronts or tuple(r.high for r in self.opposite_rims)
                    != tuple(sorted({r.high for r in self.opposite_rims})))
                or self.rim is not None and (not self.fronts or len(self.rim.attempts) != 1
                    or self.rim.attempts[0].physical_ordinal != self.first_ordinal
                    or self.rim.attempts[0].measured_height_px != self.rim.measured_height_px
                    or len(set(self.rim.observation_ids)) != (0 if self.rim.measured_height_px is None else 2))
                or self.fronts and (len(self.fronts) != 4 or len(self.evidence.pairs) != 2
                    or len({len(f.cuts) for f in self.fronts}) != 1
                    or any(not f.cuts or not f.three_channel_traces for f in self.fronts)
                    or any(a.position.maximum >= b.position.minimum for a, b in zip(self.fronts, self.fronts[1:])))):
            raise ValueError("interior widths require four separate stock contacts")


def _complete_rows(source, profile, first, past, traces, step, radius, replay):
    """The original intersection skipped every trace after its first failed bin."""
    rows = profile.copy()
    pieces = []
    cursor = 0
    for t, stripe in zip(traces, rows, strict=True):
        missing = np.flatnonzero(stripe[:, 0] > 2*65535)
        n = len(missing)
        if not n:
            continue
        if source is None:
            piece = '' if replay is None else replay.additional_medians_hex[cursor:cursor+24*n]
            if len(piece) != 24*n or piece.strip("0123456789abcdef"):
                raise ValueError("incomplete interior stock contact record")
            medians = np.frombuffer(bytes.fromhex(piece), dtype='<u4').reshape(n, 3)
        else:
            locations = (first+missing[:, None])*step + np.arange(step)
            medians = _twice_stripe_medians(source[locations, t-radius:t+radius+1], n, step, 2*radius+1)
            pieces.append(medians.tobytes().hex())
        stripe[missing] = medians
        cursor += 24*n
    if (rows.shape != (len(traces), past-first, 3) or np.any(rows > 2*65535)
            or source is None and (replay is None or cursor != len(replay.additional_medians_hex))):
        raise ValueError("interior contact changed its original lattice")
    return rows*.5, ''.join(pieces) if source is not None else replay.additional_medians_hex


def _front(rows, mask, start, high, traces, reference, radius, step, small, broad, planes, exterior):
    # Walk out from the wall. No switching to a stronger peak or a later island.
    cuts, signed, constraints = [], [], []
    regions = [0]*SPATIAL_SUPPORT_REGION_COUNT
    for trace, colors, covered in zip(traces, rows, mask, strict=True):
        row, inside = (colors, covered) if high else (colors[::-1], covered[::-1])
        nonstock = np.flatnonzero(~inside)
        if not nonstock.size:
            return None
        k = int(nonstock[-1])+1
        if k < broad+1 or k+broad+1 > len(row) or inside[k-small:k].any():
            return None
        channels = _step_channels(row, k, small, broad)
        if not channels:
            return None
        photo = np.array([np.median(row[k-n:k], axis=0) for n in (small, broad)])
        distinct = photo < exterior - NATIVE_CODE
        if not distinct[0].all() or not distinct[1].any() or np.any(_distance(photo, planes) <= NATIVE_CODE):
            return None
        if channels == 0b111 and distinct.all():
            signed.append(trace)
            regions[spatial_support_region_index(traces, trace)] += 1
        cut = (start + (k if high else len(row)-k))*step
        cuts.append(cut)
        # The full local kernel in both directions, even on single-channel rays.
        box = FiniteInterval(cut-.5-small*step, cut-.5+small*step)
        constraints.extend((t, box) for t in (trace-radius-.5, trace+radius+.5))
    slope = math.tan(math.radians(SPEC.maximum_measurable_line_angle_degrees))
    if min(regions) < 2 or physical_line_region(tuple(constraints), slope, reference) is None:
        return None
    position = FiniteInterval(min(cuts)-.5-small*step, max(cuts)-.5+small*step)
    return InteriorFront(tuple(cuts), tuple(signed), position)


def _pair(rows, first, centers, query, template, source_id, radius, step, reference, planes, exterior,
          ordinal, chains):
    traces = query.trace_positions_px
    scale = query.boundary_axis_scale_px_per_mm.maximum
    small = math.ceil(SPEC.local_window_px(scale)/step)
    broad = math.ceil(SPEC.broad_material_window_px(scale)/step)
    distance = _distance(rows, planes)
    mask = distance == 0
    faces, ids = [], []
    for index, (lo, hi) in enumerate(zip(centers, centers[1:])):
        span = slice(lo-first, hi-first)
        for high in (False, True):
            # Both sides of the central wall are separate, non-overlapping reads.
            face = _front(rows[:, span], mask[:, span], lo, high, traces, reference, radius, step,
                          small, broad, planes, exterior)
            if face is None:
                return (), None
            ids.append(ObservationId(f"{query.query_id}:stock-exit:{lo}:{hi}:{int(high)}"))
            faces.append(face)
        left, right = faces[-2:]
        if (left.position.maximum >= right.position.minimum
                or any(r.cell.top-.5 <= left.position.maximum or r.cell.bottom-.5 >= right.position.minimum
                       for chain in chains for r in (chain[ordinal+index-1],))):
            return (), None
        # Require an uninterrupted photo-side path all the way between the two contacts.
        if not any(np.all(d[a//step-first:b//step-first] > NATIVE_CODE)
                   for d, a, b in zip(distance, left.cuts, right.cuts, strict=True)):
            return (), None
    evidence = _width(tuple(ids[:2]), tuple(ids[2:]), tuple(f.position for f in faces), query, template, source_id)
    return (tuple(faces), evidence) if evidence is not None else ((), None)


def _opposite_rims(source, profile, base, traces, query, sustained, ordinal, faces, walls, step, radius, planes,
                   exterior, reference, work, saved):
    scale = query.boundary_axis_scale_px_per_mm.maximum
    small = math.ceil(SPEC.local_window_px(scale)/step)
    broad = math.ceil(SPEC.broad_material_window_px(scale)/step)
    if not 0 < small < broad or not work.reserve(
            Stage.MATERIAL_FACE_PLAN, 512+32*len(sustained.runs), 4096+128*len(sustained.runs)):
        return ()
    window = 2*broad+1
    results = []
    # The photo width and the two contacts are the same observations:
    # hold them once, only read the unobserved side of each outer wall.
    for high in (False, True):
        i = ordinal if high else ordinal-2
        a, b = sustained.cores[i]
        runs = [(x, y) for x, y in sustained.runs if x <= a < b <= y]
        if len(runs) != 1 or min(a, b) < 0 or a % step or b % step or b-a < broad*step:
            continue
        start, stop = runs[0]
        edge = stop if high else start
        # Complete broad kernel inside the core, rounding the centre away
        # from the disputed edge. Every intermediate bin must be stock.
        inset = ((b-a)//step-broad+1)//2
        distance = ((edge-b if high else a-edge)//step)+inset
        count = distance+broad
        first = edge//step-(count if high else window)
        past = edge//step+(window if high else count)
        if (edge % step or count < window or not base <= first < past <= base+profile.shape[1]):
            continue
        size = len(traces)*(past-first)
        sites = step*(2*radius+1)
        keep = 8192+24*size+512*len(traces)
        visits = 16384+size*(256+64*sites+32*len(planes))+2048*len(traces)*(len(traces)+broad*broad)
        temp = 65536+64*size*(8+sites+len(planes))+512*len(traces)**2
        if not work.reserve(Stage.MATERIAL_FACE_PLAN, visits, keep+temp, retain=keep):
            continue
        previous = next((r for r in saved if r.high == high), None)
        rows, extra = _complete_rows(source, profile[:, first-base:past-base], first, past, traces, step, radius, previous)
        face = faces[-1 if high else 0].position
        opposite = _opposite(rows, traces, edge, high, window+distance, planes, exterior, radius, step,
                             small, broad, reference, face, ObservationId(f"{query.query_id}:opposite:{i}:{edge}"))
        if opposite is not None:
            left, right = (face, opposite.position) if high else (opposite.position, face)
            support = walls[i].support
            if (min(right.minimum, support.maximum)-max(left.maximum, support.minimum) < small*step
                    or any(r.cell.top-.5 <= right.maximum if high else r.cell.bottom-.5 >= left.minimum
                           for chain in sustained.chains for r in (chain[i+int(high)],))):
                opposite = None
        results.append(OppositeRimRead(high, extra, opposite))
        del rows
    return tuple(results)


def _transverse_front(contact):
    # cuts retain the first supported site for indexing. The full set of
    # alternatives, never that representative, determines the width.
    return InteriorFront(tuple(row[0] for row in contact.sites), contact.three_channel_traces,
                         contact.region.project(contact.region.reference_trace_px))


def _transverse_width(read, ordinal, chains, centers, query, template, source_id):
    if not read.contacts:
        return (), None
    faces = tuple(map(_transverse_front, read.contacts))
    if any(a.position.maximum >= b.position.minimum for a, b in zip(faces, faces[1:])):
        return (), None
    for index in (0, 1):
        left, right = read.contacts[2*index:2*index+2]
        for chain in chains:
            box = chain[ordinal+index-1].cell
            if any(box.top-.5 <= left.region.project(t).maximum or box.bottom-.5 >= right.region.project(t).minimum
                   for t in (box.left-.5, box.right-.5)):
                return (), None
    ids = tuple(ObservationId(f"{query.query_id}:transverse-contact:{a}:{b}:{high}")
                for a, b in zip(centers, centers[1:]) for high in (0, 1))
    evidence = _width(ids[:2], ids[2:], tuple(f.position for f in faces), query, template, source_id)
    return (faces, evidence) if evidence is not None else ((), None)


def _consistent_chords(rim, adjoining, gap):
    # An incomplete first photo cannot calibrate H. A complete ray pair
    # on it can still contradict the other photo's measured size.
    if adjoining is None:
        return rim.measured_height_px is not None
    extent = adjoining.measured_height_px
    if extent is None:
        return False
    attempt, = rim.attempts
    for ray in (*attempt.original_rays, *attempt.supplemental_rays):
        if ray.top.contact and ray.bottom.contact:
            a, b = ray.top.contact.position_px, ray.bottom.contact.position_px
            if (b.minimum-a.maximum-2*gap > extent.maximum
                    or b.maximum-a.minimum+2*gap < extent.minimum):
                return False
    return True


def measure_interior_pair(source, shape, query, template, stock, walls, sustained, profile, base, work,
                          cross_traces, *, scene=None, transverse=False, replay=None):
    sampling = _stock_trace_sampling(query, shape)
    if (sampling is None or profile is None or len(walls) < 3 or not stock.normal_windows
            or len(walls) != len(sustained.cores) or len(walls)+1 != template.count):
        return None
    radius, step, _ = sampling
    spans = sustained.cores
    low = min(a for _, a, _ in stock.normal_windows)
    high = max(b for _, _, b in stock.normal_windows)
    donors = [i for i, (a, b) in enumerate(spans) if a <= low < high <= b]
    if len(donors) != 1 or not 0 < donors[0] < len(walls)-1:
        return None
    i, = donors
    # Only bins entirely inside the two-sided optical support can start a scan.
    left, donor, right = walls[i-1:i+2]
    centers = (math.ceil((left.support.minimum+.5)/step),
               math.floor((donor.support.minimum+donor.support.maximum+1)/(2*step)),
               math.floor((right.support.maximum+.5)/step))
    first, _, past = centers
    traces = query.trace_positions_px
    reference = (shape[1]-1)*.5
    if (not base <= first < centers[1] < past <= base+profile.shape[1] or len(traces) < 2*SPATIAL_SUPPORT_REGION_COUNT
            or not traces[0]+radius+.5 < reference < traces[-1]-radius-.5
            or any(a+2*radius >= b for a, b in zip(traces, traces[1:]))):
        return None
    count = len(traces)
    sites = count*(past-first)
    facets = len(stock.planes)
    width = step*(2*radius+1)
    broad = math.ceil(SPEC.broad_material_window_px(query.boundary_axis_scale_px_per_mm.maximum)/step)
    keep = 16384 + 24*sites + 2048*count
    temp = 65536 + 512*count**2 + 64*sites*(8+facets+width)
    visits = (16384 + 128*len(stock.normal_windows) + 2048*count*(count+broad**2)
              + sites*(128+32*facets+64*width))
    if not work.reserve(Stage.MATERIAL_FACE_PLAN, visits, keep+temp, retain=keep):
        return None
    for wall in (left, donor, right):
        a, b = wall.original_stock_columns
        lo = math.ceil((wall.support.minimum+.5)/step)
        hi = math.floor((wall.support.maximum+.5)/step)
        if (a > traces[0]-radius or b <= traces[-1]+radius or lo >= hi
                or lo*step < wall.first or hi*step > wall.first+len(wall.material)):
            return None
        if transverse:
            outer = (SPEC.broad_material_window_px(query.trace_axis_scale_px_per_mm.maximum)-1)//2
            if not connected_stock_rows(wall, traces, step, radius, outer, broad, work):
                return None
            continue
        # Every stripe must touch the component. Check the majority at
        # both measurement scales over every complete sliding window.
        columns = np.asarray(traces)[:, None]+np.arange(-radius, radius+1)
        contact = wall.material[lo*step-wall.first:hi*step-wall.first, columns]
        votes = contact.reshape(hi-lo, step, count, 2*radius+1).sum(axis=(1, 3))
        if hi-lo < broad or not votes.all():
            return None
        small = math.ceil(SPEC.local_window_px(query.boundary_axis_scale_px_per_mm.maximum)/step)
        for length in (small, broad):
            sums = np.lib.stride_tricks.sliding_window_view(votes, length, axis=0).sum(axis=-1)
            if np.any(2*sums <= width*length):
                return None
    rows, extra = _complete_rows(source, profile[:, first-base:past-base], first, past, traces, step, radius, replay)
    exterior = np.min([s.outward_rgb_minimum for w in walls[i-1:i+2] for s in w.sides], axis=0).astype(float)
    reading = None
    if transverse:
        reading = measure_transverse_contacts(source, rows, first, centers, query, template, step, reference,
            np.asarray(stock.planes), exterior, work, None if replay is None else replay.transverse)
        if reading is None:
            return None
        faces, evidence = _transverse_width(reading, i+1, sustained.chains, centers, query, template, work.source_id)
    else:
        faces, evidence = _pair(rows, first, centers, query, template, work.source_id, radius, step, reference,
                                np.asarray(stock.planes), exterior, i+1, sustained.chains)
    if evidence is None:
        return InteriorPairRead(i+1, extra, transverse=reading)
    del rows
    if not transverse:
        del contact, votes, sums
    sides = tuple(s for w in walls for s in w.sides)
    ceiling = tuple(max(values) for values in zip(*(s.outward_rgb_maximum for s in sides), strict=True))
    span = FiniteInterval(faces[0].position.minimum, faces[1].position.maximum)
    rim = measure_enclosed_height(source, shape, query, template, cross_traces, i+1, span, sides, ceiling,
        np.asarray(stock.planes), work, None if replay is None else replay.rim, interior=True)
    opposite = _opposite_rims(source, profile, base, traces, query, sustained, i+1, faces, walls, step, radius,
        np.asarray(stock.planes), exterior, reference, work, () if replay is None else replay.opposite_rims)
    scan = adjoining = None
    if transverse and scene is not None and rim is not None:
        if rim.measured_height_px is None:
            span = FiniteInterval(faces[2].position.minimum, faces[3].position.maximum)
            adjoining = measure_enclosed_height(source, shape, query, template, cross_traces, i+2, span, sides, ceiling,
                np.asarray(stock.planes), work, None if replay is None else replay.adjoining_rim,
                interior=True, transverse=True)
        gap = SPEC.transition_gap_px(query.trace_axis_scale_px_per_mm.maximum)
        if _consistent_chords(rim, adjoining, gap):
            scan = measure_interior_scan(source, shape, query, template, walls, scene, work,
                                         None if replay is None else replay.scan, transverse=True,
                                         first_ordinal=i+1, contacts=reading.contacts)
    elif (scene is not None and rim is not None and rim.measured_height_px is not None
            and len(opposite) == 2 and all(r.face is not None for r in opposite)):
        scan = measure_interior_scan(source, shape, query, template, walls, scene, work,
                                     None if replay is None else replay.scan)
    return InteriorPairRead(i+1, extra, faces, evidence, rim, opposite, scan, reading, adjoining)
