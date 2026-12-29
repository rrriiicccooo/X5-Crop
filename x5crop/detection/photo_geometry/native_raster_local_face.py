"""Check an existing local line against each raw ray from a connected stock wall."""

from dataclasses import dataclass
import math

import numpy as np

from ...domain import ObservationId
from .line_observations import PhysicalLineRegion
from .model import (
    BoundaryEvidenceState, MINIMUM_INDEPENDENT_SUPPORT_REGIONS, SPATIAL_SUPPORT_REGION_COUNT,
    independent_spatial_support_count,
)
from .native_aperture_raster import _material_bands
from .native_compartment_work import NativeCompartmentStage as Stage
from .native_divider_stock_face import _cuts
from .observation_types import BoundaryEdgeMeasurementBasis as Edge, SeparatorBandMeasurementBasis as Band
from .robust_line_fit import intersect_physical_line_regions


@dataclass(frozen=True, slots=True)
class RasterLocalFaceRead:
    role_index: int
    edge_id: ObservationId
    partner_id: ObservationId
    band_id: ObservationId
    anchor_query_id: str
    raw_ids: tuple[ObservationId, ...]
    source_range: tuple[int, int]
    original_rgb_hex: str
    # A failed ray has no cut. Keep every failure and the exact tested line.
    ray_cuts: tuple[int | None, ...]

    @property
    def complete(self):
        return bool(self.raw_ids) and len(self.ray_cuts) == len(self.raw_ids) and None not in self.ray_cuts


def _observed_cuts(rows, points, edge, first, past, increasing, kernels):
    """Check the pre-existing slope. Never search the observed cuts for another fit."""
    slope = -math.tan(math.radians(edge.canonical_direction_degrees))
    candidate = PhysicalLineRegion(edge.reference_trace_px, ((edge.canonical_position_px, slope),))
    if intersect_physical_line_regions(edge.physical_line_region, candidate) is None:
        return (None,) * len(points)
    result = []
    for row, point in zip(rows, points, strict=True):
        position = edge.canonical_position_px + slope * (point.trace_coordinate_px - edge.reference_trace_px)
        cut = math.floor(position) + 1
        interval = point.physical_position_interval_px
        offset = cut - first if increasing else past - cut
        if (interval.contains(position) and interval.contains(cut - .5)
                and _cuts(row if increasing else row[::-1], kernels, offset, offset)):
            result.append(cut)
        else:
            result.append(None)
    return tuple(result)


def _registered_pairs(walls, template, query, bands, edges, raw):
    traces = query.trace_positions_px
    if independent_spatial_support_count(traces, traces) != SPATIAL_SUPPORT_REGION_COUNT:
        return
    maximum = max(template.gap_prior_px.maximum, template.pitch_px.maximum - template.frame_width_px.minimum)
    by_wall = {}
    for band in _material_bands(bands):
        if (band.measurement_basis != Band.DIRECT_TRACE
                or band.material_support_region_count < MINIMUM_INDEPENDENT_SUPPORT_REGIONS
                or not 0 < band.gap_interval_px.minimum <= band.gap_interval_px.maximum <= maximum):
            continue
        left, right = (edges.get(key) for key in (band.left_edge_observation_id, band.right_edge_observation_id))
        if (left is None or right is None or (left.polarity, right.polarity) != (-1, 1)
                or any(e.evidence_state != BoundaryEvidenceState.SUPPORT or e.measurement_basis != Edge.DIRECT_TRACE
                       or not 0 < len(e.transition_ids) <= len(traces)
                       or e.sequence_connection_constraint is not None for e in (left, right))):
            continue
        hits = tuple(i for i, wall in enumerate(walls)
                     if left.full_position_interval_px.maximum < wall.contact.normal_interval[0] - .5
                     and right.full_position_interval_px.minimum > wall.contact.normal_interval[1] - .5)
        if len(hits) == 1:
            by_wall.setdefault(hits[0], []).append((band, left, right))
    for index, wall in enumerate(walls):
        pairs = by_wall.get(index, ())
        contact = wall.contact
        if len(pairs) != 1 or contact.clipped or contact.narrow_exterior:
            continue
        (band, left, right), = pairs
        anchor_ids = {raw[key].query_id for e in (left, right) for key in e.transition_ids}
        if len(anchor_ids) != 1:
            continue
        center = sum(contact.normal_interval) // 2
        j = center - contact.normal_interval[0]
        _, prefix, tail = contact.depths[j]
        # The tested stock pixel must precede any extension to a scanner edge.
        width = wall.material.shape[1]
        low, high = (sum(contact.second_exterior_depths[j]) if contact.second_exterior_depths else 0), width - prefix - tail
        if contact.raster_increasing:
            low, high = width - high, width - low
        if not all(low <= trace < high and wall.material[center - wall.first, trace] for trace in traces):
            continue
        yield index, band, left, right, center


def _plans(pairs, template, traces, raw):
    for index, band, left, right, center in pairs:
        for increasing, edge, peer in ((False, left, right), (True, right, left)):
            start = increasing == (template.direction > 0)
            # This evidence supplies a missing local role only. A registered
            # opposite role needs separate resolution before any such use.
            if (edge.qualified_anchor_roles or edge.physical_line_region is None
                    or edge.canonical_direction_degrees is None or edge.trace_coordinates_px != traces):
                continue
            points = tuple(raw[key] for key in edge.transition_ids)
            if (tuple(point.trace_coordinate_px for point in points) != traces
                    or any(point.polarity != edge.polarity for point in points)):
                continue
            ordinal = index + 1 if template.direction > 0 else template.count - index - 1
            yield index, 2 * ordinal - int(not start), band, edge, peer, points, center, increasing


def measure_raster_local_faces(source, shape, query, template, walls, cores, colors, bands, edges, raw,
                               kernels, work, *, replay=None, registered_pairs=None):
    """Offer a measured face only as an additional local role in its own compartment."""
    n = len(walls)
    t = len(query.trace_positions_px)
    size = (1 + n + 2 * t) * len(bands) + n * (1 + t) + sum(len(wall.contact.depths) for wall in walls)
    scratch = 16384 + 512 * size
    if not work.reserve(Stage.MATERIAL_FACE_PLAN, 8192 + 256 * size, scratch):
        return ()
    measured = []
    reach = kernels[1] + kernels[2]
    pairs = tuple(_registered_pairs(walls, template, query, bands, edges, raw))
    if registered_pairs is not None:
        registered_pairs.extend(pairs)
    for i, role, band, edge, peer, points, center, increasing in _plans(pairs, template, query.trace_positions_px, raw):
        low = math.ceil(min(p.physical_position_interval_px.minimum for p in points) + .5)
        high = math.floor(max(p.physical_position_interval_px.maximum for p in points) + .5)
        first, past = (center, high + reach) if increasing else (low - reach, center + 1)
        # Only the fixed projected cut needs two complete flanks. _cuts
        # rejects any missing pixel on either side of that exact location.
        if not 0 <= first <= low <= high <= past <= shape[0] or past - first < 2 * reach:
            continue
        pixels = t * (past - first)
        lines = len(edge.physical_line_region.vertices)
        retain = 4096 + 16 * pixels + 512 * t
        if not work.reserve(Stage.MATERIAL_FACE_SAMPLE, 8192 + 512 * pixels + 256 * (1 + lines)**2,
                            scratch + retain + 256 * pixels + 512 * lines, retain=retain):
            break
        if replay is None:
            rows = source[first:past, np.asarray(query.trace_positions_px)].transpose(1, 0, 2)
            encoded = np.asarray(rows, dtype='<u2').tobytes().hex()
        else:
            if len(measured) >= len(replay):
                raise ValueError("missing paid raster face")
            encoded = replay[len(measured)].original_rgb_hex
            if len(encoded) != 12 * pixels or encoded.strip('0123456789abcdef'):
                raise ValueError("invalid raster face RGB16")
            rows = np.frombuffer(bytes.fromhex(encoded), dtype='<u2').reshape(t, past - first, 3)
        start, stop = cores[i]
        if not start <= center < stop:
            raise ValueError('raster face has no shared column with its stock wall')
        for point, row in zip(points, rows, strict=True):
            for x in range(max(first, start), min(past, stop)):
                offset = 12 * ((x - start) * shape[1] + point.trace_coordinate_px)
                if colors[i][offset:offset + 12] != np.asarray(row[x-first], dtype='<u2').tobytes().hex():
                    raise ValueError('raster face disagrees with original stock wall')
        cuts = _observed_cuts(rows, points, edge, first, past, increasing, kernels)
        measured.append(RasterLocalFaceRead(role, edge.observation_id, peer.observation_id, band.observation_id,
            points[0].query_id, edge.transition_ids, (first, past), encoded, cuts))
        del rows, row
    if replay is not None and tuple(measured) != replay:
        raise ValueError('raster face changed its ordinal, original rays or measured cuts')
    return tuple(measured)
