"""Check a partial direct edge against the missing strips of its own through wall."""

from dataclasses import dataclass
import math

import numpy as np

from ...domain import FiniteInterval, ObservationId
from .model import BoundaryEvidenceState, BoundaryRole, SPATIAL_SUPPORT_REGION_COUNT, independent_spatial_support_count
from .native_compartment_work import NativeCompartmentStage as Stage
from .native_divider_stock_face import _cuts
from .observation_types import BoundaryEdgeMeasurementBasis, SeparatorBandMeasurementBasis
from .physical_identity import physical_fact_id
from .robust_line_fit import physical_line_alternative_work_bound, propagate_physical_line_alternatives


@dataclass(frozen=True, slots=True)
class WallContinuation:
    role_index: int
    edge_id: ObservationId
    partner_id: ObservationId
    band_id: ObservationId
    peak_ids: tuple[ObservationId, ...]
    traces: tuple[int, ...]
    source_range: tuple[int, int]
    radius: int
    original_rgb_hex: str
    cuts: tuple[tuple[int, ...], ...]
    face_id: ObservationId | None


def _continuous_witness(original, peaks, missing):
    """The convex hull is only a necessary constraint. Check an actual line inside every run."""
    rows = []
    for point in peaks:
        trace = point.trace_coordinate_px
        span = point.physical_position_interval_px
        if trace in missing:
            cuts = missing[trace]
            if not cuts:
                return False
            span = FiniteInterval(cuts[0]-.5, cuts[-1]-.5)
        rows.append((trace, (span,)))
    region, _, _ = propagate_physical_line_alternatives(original, tuple(rows))
    if region is None or not missing or not missing.keys() <= {p.trace_coordinate_px for p in peaks}:
        return False
    # A convex combination of the joint vertices is a single witness, not
    # a replacement line. Both neighboring pixel cuts must really exist.
    x, slope = np.mean(region.vertices, axis=0)
    for trace, cuts in missing.items():
        cut = x+slope*(trace-region.reference_trace_px)+.5
        # Reject an isolated pixel even if the witness is exactly integral.
        low, high = math.floor(cut), math.ceil(cut)
        if low not in cuts or high not in cuts or low == high and low-1 not in cuts and low+1 not in cuts:
            return False
    return True


def _registered_peaks(edge, peer, raw, measurements, traces):
    anchor = raw[edge.transition_ids[0]].query_id
    sets = [m for m in measurements if m.query.query_id == anchor and m.query.trace_positions_px == traces]
    if len(sets) != 1:
        return ()
    for e in (edge, peer):
        if len(e.transition_ids) != len(e.trace_coordinates_px):
            return ()
        for key, t in zip(e.transition_ids, e.trace_coordinates_px, strict=True):
            peak = raw[key]
            if (peak.query_id != anchor or peak.polarity != e.polarity or peak.peak_source is None
                    or peak.trace_coordinate_px != t or t not in traces):
                return ()
    spans = {t: edge.physical_line_region.project(t) for t in traces}
    hits = {}
    for point in sets[0].transitions:
        t = point.trace_coordinate_px
        if t not in spans or point.polarity != edge.polarity:
            continue
        span = point.physical_position_interval_px
        if span.minimum <= spans[t].maximum and span.maximum >= spans[t].minimum:
            if t in hits or point.query_id != anchor or point.peak_source is None:
                return ()
            hits[t] = point
    if len(hits) != len(traces) or tuple(hits[t].transition_id for t in edge.trace_coordinates_px) != edge.transition_ids:
        return ()
    return tuple(hits[t] for t in traces)


def _measure(source, shape, query, wall, colors, ordinal, kernels, band, edge, peer, peaks, work, replay, index):
    _, broad, guard = kernels
    radius = (broad-1)//2
    length, height = shape
    high = edge.polarity > 0
    role = 2*ordinal-int(not high)
    first, past = wall.first, wall.first+len(wall.material)
    missing = tuple(p for p in peaks if p.trace_coordinate_px not in edge.trace_coordinates_px)
    traces = tuple(p.trace_coordinate_px for p in missing)
    low, stop = wall.original_stock_columns
    if (not traces or radius <= 0 or low > traces[0]-radius or traces[-1]+radius >= stop
            or any(a+2*radius >= b for a, b in zip(query.trace_positions_px, query.trace_positions_px[1:]))):
        return None
    # Read the full registered response on each missing strip. Only the
    # independent stock core determines the dark end of each ray.
    left = first if high else min(first, math.floor(min(p.physical_position_interval_px.minimum
        for p in missing))-broad-guard)
    right = past if not high else max(past, math.ceil(max(p.physical_position_interval_px.maximum
        for p in missing))+broad+guard+1)
    if not 0 <= left < right <= length:
        return None
    pixels = len(traces)*(right-left)*(2*radius+1)
    retained = 8192+16*pixels+512*len(peaks)+128*len(traces)*(right-left)
    line_work = physical_line_alternative_work_bound(len(edge.physical_line_region.vertices), (1,)*len(peaks))
    if not work.reserve(Stage.MATERIAL_FACE_SAMPLE, 8192+512*pixels+line_work,
                        retained+256*pixels+1024*len(peaks), retain=retained):
        return None
    if replay is None:
        strips = np.stack([source[left:right, t-radius:t+radius+1] for t in traces])
    else:
        if index >= len(replay) or len(replay[index].original_rgb_hex) != 12*pixels:
            raise ValueError("missing original through-wall continuation")
        strips = np.frombuffer(bytes.fromhex(replay[index].original_rgb_hex), dtype="<u2").reshape(
            len(traces), right-left, 2*radius+1, 3)
    contacts = {}
    for point, strip in zip(missing, strips, strict=True):
        t = point.trace_coordinate_px
        offsets = (12*(i*height+t-radius) for i in range(past-first))
        core = "".join(colors[pos:pos+12*(2*radius+1)] for pos in offsets)
        if np.asarray(strip[first-left:past-left], dtype="<u2").tobytes().hex() != core:
            raise ValueError("continuation changed its original stock wall")
        columns = np.flatnonzero(wall.material[:, t-radius:t+radius+1].all(axis=1))
        contacts[t] = ()
        if not columns.size:
            continue
        limit = first+int(columns[0] if high else columns[-1]+1)
        ray = np.median(strip, axis=1).astype(np.uint16)
        span = point.physical_position_interval_px
        a, b = math.ceil(span.minimum+.5), math.floor(span.maximum+.5)
        if high:
            contacts[t] = tuple(limit+k for k in _cuts(ray[limit-left:], kernels, a-limit, b-limit))
        else:
            contacts[t] = tuple(sorted(limit-k for k in _cuts(ray[:limit-left][::-1], kernels, limit-b, limit-a)))
    ids = tuple(p.transition_id for p in peaks)
    cuts = tuple(contacts.values())
    face = None
    if _continuous_witness(edge.physical_line_region, peaks, contacts):
        face = ObservationId(physical_fact_id("continuous-wall-face", work.source_id, query.query_id,
            peaks[0].query_id, role, edge.observation_id, peer.observation_id, band.observation_id, ids, traces, cuts))
    return WallContinuation(role, edge.observation_id, peer.observation_id, band.observation_id, ids,
        traces, (left, right), radius, np.asarray(strips, dtype="<u2").tobytes().hex(), cuts, face)


def measure_wall_continuations(source, shape, query, gap, walls, colors, kernels, bands, edges,
                               raw, measurements, work, replay):
    """Require one signed direct pair straddling a continuous registered stock column."""
    traces = query.trace_positions_px
    units = 1+sum(len(m.transitions) for m in measurements)+sum(len(w.material) for w in walls)
    size = units+len(bands)*(1+len(traces))
    area = sum(w.material.size for w in walls)
    if not work.reserve(Stage.MATERIAL_FACE_PLAN, 8192+64*size*(1+len(walls))+8*area, 16384+256*size):
        return ()
    pairs = []
    for band in bands:
        if (band.measurement_basis != SeparatorBandMeasurementBasis.DIRECT_TRACE
                or band.evidence_state != BoundaryEvidenceState.SUPPORT or band.gap_interval_px.minimum <= 0
                or band.material_support_region_count < SPATIAL_SUPPORT_REGION_COUNT-1):
            continue
        a, b = edges[band.left_edge_observation_id], edges[band.right_edge_observation_id]
        if (a.polarity, b.polarity) == (-1, 1):
            pairs.append((band, a, b))
    reads = []
    for j, wall in enumerate(walls):
        ordinal = j+1+int(j+1 >= gap.ordinal)
        columns = np.flatnonzero(wall.material[:, traces[0]:traces[-1]+1].all(axis=1))+wall.first
        hits = [(band, a, b) for band, a, b in pairs if np.any(
            (columns > a.effective_full_position_interval_px.maximum)
            & (columns < b.effective_full_position_interval_px.minimum))]
        if len(hits) != 1:
            continue
        band, left, right = hits[0]
        if any(e.measurement_basis != BoundaryEdgeMeasurementBasis.DIRECT_TRACE or not e.transition_ids
               or e.physical_line_region is None or e.sequence_connection_constraint is not None
               or e.raw_evidence_group_id is not None or e.evidence_state != BoundaryEvidenceState.SUPPORT
               or e.qualified_anchor_roles != (role,) for e, role in ((left, BoundaryRole.END), (right, BoundaryRole.START))):
            continue
        for edge, peer in ((left, right), (right, left)):
            if (independent_spatial_support_count(traces, edge.trace_coordinates_px) != SPATIAL_SUPPORT_REGION_COUNT-1
                    or independent_spatial_support_count(traces, peer.trace_coordinates_px) != SPATIAL_SUPPORT_REGION_COUNT):
                continue
            peaks = _registered_peaks(edge, peer, raw, measurements, traces)
            if peaks:
                read = _measure(source, shape, query, wall, colors[j], ordinal, kernels, band, edge, peer,
                                peaks, work, replay, len(reads))
                if read is not None:
                    reads.append(read)
    return tuple(reads)
