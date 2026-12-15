"""Observe a common original cut from an unextended stock barrier to the adjacent scene."""

from dataclasses import dataclass, replace
import math

import numpy as np

from ...domain import ObservationId
from .line_observations import PhysicalLineRegion
from .model import BoundaryEvidenceState, MINIMUM_INDEPENDENT_SUPPORT_REGIONS, NATIVE_CODE
from .native_compartment_work import NativeCompartmentStage
from .native_exterior_contrast import outward_stock_contacts
from .observation_types import BoundaryEdgeMeasurementBasis, SeparatorBandMeasurementBasis
from .physical_identity import physical_fact_id
from .robust_line_fit import intersect_physical_line_regions


@dataclass(frozen=True, slots=True)
class DividerStockFaceRead:
    face_id: ObservationId
    role_index: int
    edge_id: ObservationId
    partner_id: ObservationId
    anchor_query_id: str
    raw_ids: tuple[ObservationId, ...]
    source_range: tuple[int, int]
    original_rgb_hex: str
    common_cuts: tuple[int, ...]


def _cuts(ray, kernels, low, high):
    short, long, gap = kernels
    cuts = outward_stock_contacts(ray, short, long, gap, cut_limits=(low, high))
    # Require the entire path back to the independently classified stock wall,
    # including every pixel on the dark side of the measured gap.
    if not cuts.size:
        return ()
    darkest = np.minimum.accumulate(ray[::-1], axis=0)[::-1]
    brightest = np.maximum.accumulate(ray, axis=0)
    passed = np.all(np.subtract(darkest[cuts + gap], brightest[cuts - gap - 1],
                                dtype=np.int32) > NATIVE_CODE, axis=1)
    return tuple(map(int, cuts[passed]))


def _common_native_cuts(rows, intervals, kernels, edge, first, past, increasing):
    common = None
    for ray, interval in zip(rows, intervals, strict=True):
        low = math.ceil(interval.minimum + .5)
        high = math.floor(interval.maximum + .5)
        if increasing:
            cuts = {first + cut for cut in _cuts(ray, kernels, low - first, high - first)}
        else:
            cuts = {past - cut for cut in _cuts(ray[::-1], kernels, past - high, past - low)}
        common = cuts if common is None else common.intersection(cuts)
        if not common:
            return ()
    original = edge.physical_line_region
    return tuple(cut for cut in sorted(common) if intersect_physical_line_regions(
        original, PhysicalLineRegion(original.reference_trace_px, ((cut - .5, 0.),))) is not None)


def measure_stock_faces(source, records, registered, edges, raw, roles, query, work, *, replay=None):
    pairs = dict(registered)
    plans = ((i, read.original_face_pairs[0], read.plan, read.original_rgb_hex)
             for i, read in enumerate(records, 1)
             if read.full_stock_barrier and len(read.original_face_pairs) == 1 and read.original_face_pairs[0] in pairs)
    return _measure_faces(source, plans, edges, raw, roles, query, work, replay)


def measure_interior_stock_faces(source, shape, walls, cores, colors, template, kernels, bands, edges, raw, roles,
                                 query, work, *, replay=None):
    """Register conditional pairs strictly inside the two independently measured end frames."""
    from .native_aperture_raster import _material_bands
    from .native_optical_compartments import OpticalStockCorePlan

    n, traces = len(walls), query.trace_positions_px
    size = (n + 2 * len(traces) + 1) * len(bands) + n * (1 + len(traces))
    scratch = 16384 + 512 * size
    if not work.reserve(NativeCompartmentStage.MATERIAL_FACE_PLAN, 8192 + 256 * size, scratch):
        return (), roles
    by_wall = {}
    maximum = max(template.gap_prior_px.maximum, template.pitch_px.maximum - template.frame_width_px.minimum)
    for band in _material_bands(bands):
        if (band.measurement_basis != SeparatorBandMeasurementBasis.DIRECT_TRACE
                or band.material_support_region_count < MINIMUM_INDEPENDENT_SUPPORT_REGIONS
                or not 0 < band.gap_interval_px.minimum <= band.gap_interval_px.maximum <= maximum):
            continue
        pair = band.left_edge_observation_id, band.right_edge_observation_id
        left, right = (edges[key] for key in pair)
        if ((left.polarity, right.polarity) != (-1, 1)
                or any(e.evidence_state != BoundaryEvidenceState.SUPPORT or e.sequence_connection_constraint is not None
                       or e.measurement_basis not in (BoundaryEdgeMeasurementBasis.DIRECT_TRACE,
                                                     BoundaryEdgeMeasurementBasis.DIRECT_WITH_AGGREGATE)
                       for e in (left, right))):
            continue
        hits = [i for i, (start, stop) in enumerate(cores)
                if left.effective_full_position_interval_px.maximum < start - .5
                and right.effective_full_position_interval_px.minimum > stop - .5]
        if len(hits) == 1:
            by_wall.setdefault(hits[0], []).append(pair)
    plans = []
    for i in range(1, n - 1):
        if len(by_wall.get(i, ())) != 1:
            continue
        wall = walls[i]
        x = wall.exact_anchor.trace_px
        low, high = wall.original_stock_columns
        if (not cores[i][0] <= x < cores[i][1] or not wall.support.contains(x)
                or not all(low <= t < high and wall.material[x - wall.first, t] for t in traces)):
            continue
        pair, = by_wall[i]
        if any(any(raw[key].polarity != edges[edge].polarity for key in edges[edge].transition_ids) for edge in pair):
            continue
        plan = OpticalStockCorePlan(shape, cores[i], traces, kernels[0], kernels)
        plans.append((i + 1, pair, plan, colors[i]))
    return _measure_faces(source, plans, edges, raw, roles, query, work, replay, scratch=scratch)


def _measure_faces(source, plans, edges, raw, roles, query, work, replay, *, scratch=0):
    measured, facts = [], []
    count = len(roles.compartments)
    for index, pair, plan, original_rgb_hex in plans:
        native = index if roles.direction > 0 else count - index
        for increasing, edge_id, partner in ((False, *pair), (True, *pair[::-1])):
            edge = edges[edge_id]
            sign = 1 if increasing else -1
            if (edge.polarity != sign or edge.measurement_basis != BoundaryEdgeMeasurementBasis.DIRECT_TRACE
                    or edge.physical_line_region is None or edge.trace_coordinates_px != query.trace_positions_px
                    or len(edge.transition_ids) != len(query.trace_positions_px)):
                continue
            points = tuple(raw[identity] for identity in edge.transition_ids)
            # The partition's query is the source baseline. Both direct
            # edges must come from one anchor window on that same lattice.
            if not points or not edges[partner].transition_ids:
                continue
            anchor = points[0].query_id
            if (tuple(point.trace_coordinate_px for point in points) != query.trace_positions_px
                    or any(point.polarity != sign or point.query_id != anchor for point in points)
                    or any(raw[key].query_id != anchor for key in edges[partner].transition_ids)):
                continue
            intervals = tuple(point.physical_position_interval_px for point in points)
            short, long, gap = plan.exterior_kernels
            low = math.ceil(min(item.minimum for item in intervals) + .5)
            high = math.floor(max(item.maximum for item in intervals) + .5)
            start, stop = plan.core_interval
            first, past = (start, high + long + gap) if increasing else (low - long - gap, stop)
            if not (0 <= first <= low - long - gap and high + long + gap <= past <= plan.source_shape[0]
                    and (stop <= low - gap if increasing else start >= high + gap)):
                continue
            role = 2 * native - int(increasing != (roles.direction > 0))
            pixels = len(points) * (past - first)
            lines = len(edge.physical_line_region.vertices)
            retained = 4096 + 16 * pixels + 256 * len(points) + 128 * (high - low + 1)
            if not work.reserve(NativeCompartmentStage.MATERIAL_FACE_SAMPLE,
                    8192 + 256 * pixels + 128 * (high - low + 1) * (1 + lines)**2,
                    scratch + retained + 256 * pixels + 512 * lines, retain=retained):
                continue
            if replay is not None:
                if len(measured) >= len(replay):
                    raise ValueError("divider face omitted a paid original ray set")
                saved = replay[len(measured)].original_rgb_hex
                if len(saved) != 12 * pixels or saved.strip("0123456789abcdef"):
                    raise ValueError("divider face lost the original RGB16 samples")
                rows = np.frombuffer(bytes.fromhex(saved), dtype="<u2").reshape(len(points), past - first, 3)
            else:
                rows = source[first:past, np.asarray(query.trace_positions_px)].transpose(1, 0, 2)
            # Bind each ray to the independently measured stock core, even
            # when the report is replayed without access to the full TIFF.
            for trace, row in zip(query.trace_positions_px, rows, strict=True):
                offsets = (12 * (i * plan.source_shape[1] + trace) for i in range(stop - start))
                core = "".join(original_rgb_hex[offset:offset + 12] for offset in offsets)
                if core != np.asarray(row[start - first:stop - first], dtype="<u2").tobytes().hex():
                    raise ValueError("divider face RGB does not match the registered stock barrier")
            cuts = _common_native_cuts(rows, intervals, plan.exterior_kernels, edge, first, past, increasing)
            identity = ObservationId(physical_fact_id(
                "stock-divider-face", work.source_id, query.query_id, anchor, index, role, edge_id, partner,
                edge.transition_ids, cuts,
            ))
            measured.append(DividerStockFaceRead(
                identity, role, edge_id, partner, anchor, edge.transition_ids, (first, past),
                np.asarray(rows, dtype="<u2").tobytes().hex(), cuts,
            ))
            if cuts:
                facts.append((role, edge_id, partner, identity))
    return tuple(measured), replace(roles, paired_stock_faces=tuple(facts))
