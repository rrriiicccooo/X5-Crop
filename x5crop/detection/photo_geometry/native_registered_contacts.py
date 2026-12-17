"""Locate the first photo contact from each stock wall and each signed scanner end."""

from dataclasses import dataclass
import math

import numpy as np

from ...domain import FiniteInterval, ObservationId
from .model import (
    NATIVE_CODE, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC, SPATIAL_SUPPORT_REGION_COUNT,
    spatial_support_region_index,
)
from .native_compartment_work import NativeCompartmentStage as Stage
from .native_film_material import _distance
from .native_stock_partition import _stock_trace_sampling, _twice_stripe_medians
from .native_transverse_contact import TransverseContact
from .robust_line_fit import physical_line_region
from .template_frame_width import DirectFrameWidthObservation, NativeCompartmentWidthEvidence
from .template_model import SeparatorRelation


@dataclass(frozen=True, slots=True)
class RegisteredStripContacts:
    additional_medians_hex: str
    contacts: tuple[TransverseContact, ...] = ()
    evidence: NativeCompartmentWidthEvidence | None = None

    def __post_init__(self):
        if (not self.additional_medians_hex or len(self.additional_medians_hex) % 24
                or len(self.contacts) not in (0, 4)
                or self.evidence is not None and (len(self.contacts) != 4 or len(self.evidence.pairs) != 2
                    or len(self.evidence.separator_material_ids) != 4)):
            raise ValueError("registered widths require four complete independent stock fronts")


def _departure(row, stock, small, broad, limit, scanner, gap):
    """Walk inward. A dark strip before the first stock run cannot measure the aperture."""
    start = 0
    color = None
    if scanner is not None:
        lo, hi = scanner
        dark = np.flatnonzero((row <= limit).all(axis=1))
        if not dark.size or not lo <= dark[0] <= hi:
            return None
        start = int(dark[0])
        # Through the first complete film run retain the entire plate and
        # fringe. An earlier non-stock rise is never skipped for a later one.
        if len(row)-start < small:
            return None
        find = np.flatnonzero(np.lib.stride_tricks.sliding_window_view(stock[start:], small).all(axis=1))
        if not find.size:
            return None
        if find[0]:
            # A clipped, constant dark plateau can precede the stock.
            # It may have a single mixed bin at either end, never a
            # sustained rise. This cannot remove any pixels from the scan.
            prefix = row[start:start+int(find[0])]
            if len(prefix) < broad+2:
                return None
            plateau = prefix[1]
            if np.count_nonzero(plateau == 0) < 2 or np.any(plateau > limit):
                return None
            if np.any(prefix[1:1+broad] != plateau):
                return None
            color = tuple(plateau)
            changed = np.flatnonzero((np.abs(prefix[1:]-plateau) > NATIVE_CODE).any(axis=1)
                                     | ((prefix[1:] == 0).sum(axis=1) < 2))
            stop = int(changed[0])+1 if changed.size else len(prefix)
            if (stop <= broad or len(prefix)-stop > broad or np.any(prefix[stop+1:] > limit)
                    or stop < len(prefix) and np.all(prefix[stop] > limit)):
                return None
        start += int(find[0])
    outside = np.flatnonzero(~stock[start:])
    if not outside.size or outside[0] < small:
        return None
    k = start+int(outside[0])
    if k+broad > len(row) or 2*stock[k:k+small].sum() >= small:
        return None
    film = row[k-small:k]
    photo = row[k:k+small]
    for n in (small, broad):
        if np.any(row[k:k+n].mean(axis=0)-film.mean(axis=0) <= NATIVE_CODE):
            return None
    # Require the adjacent-bin jump and completely disjoint near-side
    # colors for independent support. Retain weaker contacts in the hull.
    separated = photo.min(axis=0)-film.max(axis=0) > NATIVE_CODE
    step = np.any(np.diff(row[k-gap-1:k+gap+1], axis=0) > NATIVE_CODE, axis=0)
    return k, separated & step, color


def _face(colors, traces, bounds, reach, step, small, broad, planes, limit, reference, high, scan):
    slope = math.tan(math.radians(SPEC.maximum_measurable_line_angle_degrees))
    mask = _distance(colors, planes) == 0
    start, past = bounds
    supported = [0]*SPATIAL_SUPPORT_REGION_COUNT
    full, sites, constraints = [], [], []
    colors_seen = set()
    pad = (small+1)*step
    for i, trace in enumerate(traces):
        picks = []
        common = np.ones(3, dtype=bool)
        for j in range(2):
            cut = _departure(colors[j, i], mask[j, i], small, broad, limit,
                             None if scan is None else scan[i], 1)
            if cut is None:
                return None
            k, strong, color = cut
            colors_seen.add(color)
            common &= strong
            picks.append((past-k if high else start+k)*step)
        lo, hi = min(picks), max(picks)
        if hi-lo > step:
            return None
        interval = FiniteInterval(lo-.5-pad, hi-.5+pad)
        sites.append(tuple(sorted(set(picks))))
        group = spatial_support_region_index(traces, trace)
        if common.sum() >= 2:
            supported[group] += 1
        if common.all():
            full.append(trace)
        constraints.extend((x, interval) for x in (trace-reach-.5, trace+reach+.5))
    if (len(colors_seen) != 1 or min(supported) < 2 or len({spatial_support_region_index(traces, t) for t in full})
            != SPATIAL_SUPPORT_REGION_COUNT):
        return None
    region = physical_line_region(tuple(constraints), slope, reference)
    if region is None:
        return None
    return TransverseContact(tuple(sites), tuple(span for _, span in constraints[::2]), tuple(full), region)


def contact_extent(contact, transverse):
    spans = (*contact.trace_intervals, contact.region.project(-.5), contact.region.project(transverse-.5))
    return FiniteInterval(min(s.minimum for s in spans), max(s.maximum for s in spans))


def independent_end_relations(fit, walls, high):
    """A remote measured gap must retain its own registered pair, away from this end."""
    if not fit.adjacency_relations:
        return True
    if len(fit.adjacency_relations) != len(walls):
        return False
    adjacent = len(walls) if high else 1
    for i, (relation, wall) in enumerate(zip(fit.adjacency_relations, walls, strict=True), 1):
        if not isinstance(relation, SeparatorRelation) or relation.relation_ordinal != i:
            return False
        if relation.is_measured:
            pair = relation.end_edge_observation_id, relation.next_start_edge_observation_id
            if i == adjacent or pair not in wall.original_face_pairs or relation.signed_gap_interval_px.minimum <= 0:
                return False
    return True


@dataclass(frozen=True, slots=True)
class RegisteredEntryConflict:
    scanner_id: ObservationId
    width_ids: tuple[ObservationId, ...]
    guard_px: int
    exterior_end_px: float
    measured_entry: FiniteInterval
    measured_exit: FiniteInterval
    latest_entry_px: float
    latest_exit_px: float

    def __post_init__(self):
        if (not isinstance(self.scanner_id, ObservationId) or len(self.width_ids) != 4
                or len(set(self.width_ids)) != 4 or self.scanner_id in self.width_ids
                or any(not isinstance(x, ObservationId) for x in self.width_ids) or self.guard_px <= 0
                or not all(map(math.isfinite, (self.latest_entry_px, self.latest_exit_px, self.exterior_end_px)))
                or not self.latest_entry_px + self.guard_px + 1e-7 <
                    min(self.exterior_end_px, self.measured_entry.minimum)
                or not self.latest_exit_px + self.guard_px + 1e-7 < self.measured_exit.minimum
                or self.measured_entry.maximum >= self.measured_exit.minimum):
            raise ValueError("entry conflict requires separate scanner and photo measurements on both faces")


def registered_entry_conflict(divider, variants, guard, work_limit):
    """Test a wholly inferred leading slot against two faces and the actual scanner background."""
    if not variants or getattr(divider, 'registered_texture', None) is None:
        return None, 0
    strip = divider.registered_strip
    if (strip.fronts is None or strip.fronts.evidence is None or strip.rim is None
            or strip.rim.measured_height_px is None):
        return None, 0
    first, second = strip.fronts.contacts[:2]
    scanner = divider.terminal_scenes[0]
    count = len(divider.dividers)+1
    work = 1024 + 128*(len(scanner.profiles) + sum(len(c.trace_intervals)+len(c.region.vertices)
        for c in (first, second)) + len(variants)*(count+sum(len(w.original_face_pairs) for w in divider.dividers)))
    if work > work_limit:
        return None, 0
    height = divider.source_shape[1]
    center = (height-1)*.5
    slope = math.tan(math.radians(SPEC.maximum_measurable_line_angle_degrees))
    stretch = math.hypot(1., slope)
    exterior = min(len(p.outer_rows) for p in scanner.profiles)-.5
    entry, end = (contact_extent(c, height) for c in (first, second))
    widths = strip.fronts.evidence
    # A negative cycle offset starts before the source origin for *every*
    # legal period. Allow even the limiting origin, the full format tilt
    # and half a pixel. The measured W belongs to this same first photo.
    start_max = (height*.5)*slope + .5
    end_max = max(p.width_px.maximum for p in widths.pairs) * stretch + .5*(1+slope)
    for fit in variants:
        phase = fit.phase_lattice_fit
        if (fit.template.count != count or fit.template.direction != 1 or phase.direction != 1
                or phase.authority.cycle_origin_px != 0. or phase.integer_slot_offset >= 0
                or fit.role_bindings[:2] != (None, None) or not fit.phase_anchor_observation_ids
                or any(b is not None and (b.line_evidence is None or b.line_evidence.reference_trace_px != center)
                       for b in fit.role_bindings)
                or not independent_end_relations(fit, divider.dividers, False)):
            return None, work
        outer, inner = fit.model_full_role_intervals_px[:2]
        latest = max(phase.absolute_phase_interval_px.maximum, outer.maximum)
        if latest >= -.5:
            return None, work
        widest = max(fit.template.frame_width_px.maximum, fit.pitch_fit.frame_width_px.maximum)
        end_max = max(end_max, max(inner.maximum, latest + widest*stretch) + .5*(1+slope))
    if (start_max + guard + 1e-7 >= min(exterior, entry.minimum)
            or end_max + guard + 1e-7 >= end.minimum):
        return None, work
    return RegisteredEntryConflict(scanner.plan.observation_id, widths.separator_material_ids, guard, exterior,
                                   entry, end, start_max, end_max), work


def _independent_widths(contacts, transverse, physical, query, source_id):
    extents = tuple(contact_extent(c, transverse) for c in contacts)
    if any(a.maximum >= b.minimum for a, b in zip(extents, extents[1:])):
        return None
    ids = tuple(ObservationId(f"{query.query_id}:registered-front:{i}") for i in range(4))
    pairs = []
    for i in (0, 2):
        a, b = extents[i:i+2]
        lo, hi = max(physical.minimum, b.minimum-a.maximum), min(physical.maximum, b.maximum-a.minimum)
        if not 0 < lo < hi:
            return None
        pairs.append(DirectFrameWidthObservation(ids[i], ids[i+1], ids[i], ids[i+1], FiniteInterval(lo, hi)))
    if max(p.width_px.minimum for p in pairs) > min(p.width_px.maximum for p in pairs):
        return None
    return NativeCompartmentWidthEvidence(source_id, query.lane_id, ids, tuple(pairs))


def _profiles(source, ranges, step, traces, radii, intervals, original, saved):
    """Use each registered local stripe once. Fill only unobserved bins from source."""
    n = len(traces)
    length = sum(b-a for a, b in intervals)
    previous = np.frombuffer(bytes.fromhex(original), dtype='<u4').reshape(n, length, 3)
    return profile_batches(source, ranges, step, traces, radii, intervals, previous, saved)


def profile_batches(source, ranges, step, traces, radii, intervals, previous, saved):
    n = len(traces)
    pieces, batches = [], []
    cursor = 0
    for first, past in ranges:
        block = np.empty((2, n, past-first, 3), dtype='<u4')
        known = np.zeros((2, past-first), dtype=bool)
        offset = 0
        for a, b in intervals:
            lo, hi = max(first, a), min(past, b)
            if lo < hi:
                block[0, :, lo-first:hi-first] = previous[:, offset+lo-a:offset+hi-a]
                known[0, lo-first:hi-first] = True
            offset += b-a
        for i, radius in enumerate(radii):
            changes = np.flatnonzero(np.diff(~known[i], prepend=False, append=False))
            for x, y in zip(changes[::2], changes[1::2], strict=True):
                rows = int(y-x)
                size = 24*n*rows
                if source is None:
                    encoded = "" if saved is None else saved.additional_medians_hex[cursor:cursor+size]
                    if len(encoded) != size or encoded.strip("0123456789abcdef"):
                        raise ValueError("registered contact lost its original stripe")
                    part = np.frombuffer(bytes.fromhex(encoded), dtype='<u4').reshape(n, rows, 3)
                    if np.any(part > 2*65535):
                        raise ValueError("invalid registered stock median")
                    block[i, :, x:y] = part
                else:
                    for j, t in enumerate(traces):
                        strip = source[(first+x)*step:(first+y)*step, t-radius:t+radius+1]
                        block[i, j, x:y] = _twice_stripe_medians(strip, rows, step, 2*radius+1)
                    encoded = block[i, :, x:y].tobytes().hex()
                pieces.append(encoded)
                cursor += size
        batches.append(block*.5)
    return batches, ''.join(pieces)


def measure_registered_contacts(source, shape, query, template, walls, ends, intervals, original,
                                planes, limit, work, saved):
    local, step, count = _stock_trace_sampling(query, shape)
    scale = query.boundary_axis_scale_px_per_mm.maximum
    small = math.ceil(SPEC.local_window_px(scale)/step)
    broad = math.ceil(SPEC.broad_material_window_px(scale)/step)
    radius = (SPEC.broad_material_window_px(query.trace_axis_scale_px_per_mm.maximum)-1)//2
    traces = query.trace_positions_px
    reach = math.ceil(template.gap_prior_px.maximum/step)+broad
    left = walls[0].plan.core_interval[1]//step
    right = math.ceil(walls[-1].plan.core_interval[0]/step)
    ranges = ((0, reach), (left-reach, left), (right, right+reach), (count-reach, count))
    if (not 1 < small < broad or not 0 < local < radius or traces[0] < radius or traces[-1]+radius >= shape[1]
            or any(b-a <= 2*radius for a, b in zip(traces, traces[1:]))
            or any(a[1] >= b[0] for a, b in zip(ranges, ranges[1:]))
            or (left-1)*step < walls[0].plan.core_interval[0] or (right+1)*step > walls[-1].plan.core_interval[1]):
        return None
    n = len(traces)
    bins = 8*n*reach
    sites = bins*step*(2*radius+1)
    keep = 32768+24*bins+16384*n
    # _profiles partitions a single trace in one range at a time. The
    # completed medians remain live, the raw stripe buffers do not.
    stripe = reach*step*(2*radius+1)
    scratch = 65536+16*len(original)+128*stripe+128*bins*(len(planes)+8)+512*n*n
    visits = 32768+64*sites+bins*(512+48*len(planes))+8192*n*n+4*len(original)
    if not work.reserve(Stage.MATERIAL_FACE_WIDTH, visits, keep+scratch, retain=keep):
        return None
    batches, encoded = _profiles(source, ranges, step, traces, (local, radius), intervals, original, saved)
    faces = []
    for i, (bounds, batch) in enumerate(zip(ranges, batches, strict=True)):
        high = i%2 == 1
        scan = None
        if i in (0, 3):
            tail = shape[0]-count*step if high else 0
            scan = tuple((math.floor((r.position.minimum-tail)/step)-1,
                          math.ceil((r.position.maximum-tail)/step)+1) for r in ends[int(high)].plan.rays)
        face = _face(batch[:, :, ::-1] if high else batch, traces, bounds, radius, step, small, broad,
                     planes, limit, (shape[1]-1)*.5, high, scan)
        if face is None:
            return RegisteredStripContacts(encoded)
        faces.append(face)
    evidence = _independent_widths(faces, shape[1], template.frame_width_px, query, work.source_id)
    return RegisteredStripContacts(encoded, tuple(faces), evidence)
