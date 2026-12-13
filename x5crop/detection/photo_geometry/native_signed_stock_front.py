"""Bind a coloured stock wall to the original, continuously signed TIFF end."""

from dataclasses import dataclass
from hashlib import sha256

import numpy as np
from scipy.ndimage import label

from ...domain import ObservationId
from .model import BoundaryRole, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC
from .native_compartment_work import NativeCompartmentStage
from .native_film_material import _distance
from .native_optical_terminal_collar import _opaque_terminal_contact, _oriented_interval, _TerminalCollarPlan
from .native_separator_face_extension import _original_face
from .native_stock_front_model import StockFrontRay
from .observation_types import BoundaryEdgeMeasurementBasis


@dataclass(frozen=True, slots=True)
class SignedStockFrontRead:
    """An end classification only. The entire strip still belongs to the exterior photo's protection."""

    source_id: str
    lane_id: str
    query_id: str
    source_shape: tuple[int, int]
    increasing_side: bool
    source_edge_id: ObservationId
    original_rays: tuple[StockFrontRay, ...]
    support_interval: tuple[int, int]
    read_depth: int
    original_rgb_hex: str
    original_rgb_sha256: str


def _plan_front(rail, walls, limits, witnesses, query, polarity, work):
    length, transverse = rail.source_trace_length, rail.source_normal_length
    if (work.exhausted or len(walls) < 2 or not 0 <= limits[0] < limits[1] <= length
            or rail.source_id != work.source_id or query.lane_id != rail.lane_id
            or query.boundary_axis != rail.width_axis or polarity is None or polarity.source is None
            or polarity.source.normalization_baseline is None or polarity.source.normalization_baseline.query != query):
        return None
    scale = query.boundary_axis_scale_px_per_mm.maximum
    local, broad, gap = SPEC.local_window_px(scale), SPEC.broad_material_window_px(scale), SPEC.transition_gap_px(scale)
    native = polarity.coherent_role_projection
    if native is None:
        native = polarity.baseline_observations
    traces = query.trace_positions_px
    batches = polarity.source.measurements
    points = sum(len(batch.transitions) for batch in batches)
    visits = 8192 + 64 * (len(witnesses) + len(batches) + points) + 128 * len(native) * (1 + len(traces))
    memory = 16384 + 256 * points + 1024 * len(traces)
    if not work.reserve(NativeCompartmentStage.STOCK_OPTICAL_COLLAR_PLAN, visits, memory):
        return None
    if (not 0 < gap < local < broad or not traces or tuple(sorted(set(traces))) != traces
            or not 0 <= traces[0] < traces[-1] < transverse):
        return None

    ends = []
    for reverse, wall, start in ((False, walls[0], limits[0]), (True, walls[-1], length - limits[1])):
        support = _oriented_interval(wall.support, length, reverse)
        near, past = round(support.minimum + .5), round(support.maximum + .5)
        if 0 < near - start <= 2 * broad:
            ends.append((reverse, wall, start, near, past))
    if len(ends) != 1:
        return None
    reverse, wall, start, near, past = ends[0]
    if (not near < past <= start + 2 * broad or past + 2 * broad > length
            or any((length - box.bottom if reverse else box.top) < past for box, _, _ in witnesses)):
        return None
    role = BoundaryRole.END if reverse else BoundaryRole.START
    raw = {point.transition_id: point for batch in batches if batch.coverage.complete for point in batch.transitions}
    selected = None
    for edge in native:
        if (edge.measurement_basis != BoundaryEdgeMeasurementBasis.DIRECT_TRACE
                or edge.qualified_anchor_roles != (role,) or edge.polarity != (1 if reverse else -1)
                or edge.trace_coordinates_px != traces or edge.physical_line_region is None):
            continue
        position = _oriented_interval(edge.effective_full_position_interval_px, length, reverse)
        if not start - broad <= position.minimum < position.maximum < past:
            continue
        face = _original_face(edge, raw)
        if face is None:
            continue
        if selected is not None:
            return None
        intervals = tuple(_oriented_interval(ray.position_px, length, reverse) for ray in face.rays)
        collar = _TerminalCollarPlan(reverse, edge.observation_id, 0, past + 2 * broad, start, past, traces,
                                     intervals, (local, broad, gap))
        selected = collar, wall, (length - past, length - near) if reverse else (near, past), face.rays
    return selected


def _reserve_front(collar, transverse, facets, work):
    width = collar.trace_positions[-1] - collar.trace_positions[0] + 1
    sites = collar.past * transverse
    retained = 8192 + 512 * len(collar.trace_positions) + 12 * sites
    # Full original RGB and signed contour, plus all colour planes in bounded column blocks.
    visits = 8192 + 512 * sites + (64 + 16 * facets) * collar.rim * width
    scratch = 65536 + 64 * sites + 32 * facets * collar.rim * min(width, 32)
    return work.reserve(NativeCompartmentStage.STOCK_OPTICAL_COLLAR_READ, visits, retained + scratch, retain=retained)


def _connected_front(rgb, collar, wall, support, planes):
    traces = collar.trace_positions
    first, stop = traces[0], traces[-1] + 1
    low, high = wall.original_stock_columns
    if not low <= first < stop <= high:
        return False
    start, end = support
    if not wall.first <= start < end <= wall.first + len(wall.material):
        return False
    original = wall.material[start-wall.first:end-wall.first, first:stop]
    if collar.increasing_side:
        original = original[::-1]
    stock = np.empty((collar.rim, stop-first), dtype=bool)
    for low in range(first, stop, 32):
        high = min(low + 32, stop)
        stock[:, low-first:high-first] = _distance(rgb[:collar.rim, low:high], planes) == 0
    # Only overlap with actual wall stock on the registered rays can select a
    # component. Exterior fill and another disconnected dark patch cannot.
    components, _ = label(stock)
    overlap = components[-len(original):]
    roots = set.intersection(*(set(overlap[original[:, i-first], i-first]) for i in traces)) - {0}
    if len(roots) != 1:
        return False
    connected = components == roots.pop()
    if not connected.any(axis=0).all():
        return False
    footprint = np.zeros(rgb.shape[:2], dtype=bool)
    footprint[:collar.rim, first:stop] = connected
    contour = _opaque_terminal_contact(rgb, footprint, collar)
    if contour is None:
        return False
    local, _, gap = collar.kernels
    entry = connected.argmax(axis=0)
    coordinates = np.arange(len(rgb))
    if not np.all((contour[:, first:stop] & (np.abs(coordinates[:, None] - entry) <= local)).any(axis=0)):
        return False
    for trace, interval in zip(traces, collar.trace_intervals, strict=True):
        positions = np.flatnonzero(contour[:, trace])
        if not ((positions - .5 >= interval.minimum) & (positions - .5 <= interval.maximum)
                & (np.abs(positions - entry[trace-first]) <= gap)).any():
            return False
    return True


def measure_signed_stock_front(source, rail, walls, limits, witnesses, query, polarity, planes, work, *, replay=None):
    """Read a signed terminal front or replay it from the same charged original measurements."""
    plan = _plan_front(rail, walls, limits, witnesses, query, polarity, work)
    if plan is None or planes.ndim != 2 or planes.shape[1] != 4 or not len(planes):
        return None
    collar, wall, support, rays = plan
    shape = rail.source_trace_length, rail.source_normal_length
    if not _reserve_front(collar, shape[1], len(planes), work):
        return None
    if source is None:
        if (not isinstance(replay, SignedStockFrontRead) or not isinstance(replay.original_rgb_hex, str)
                or len(replay.original_rgb_hex) != 12 * collar.past * shape[1]
                or replay.original_rgb_hex.strip("0123456789abcdef")):
            raise ValueError("signed stock front lost its original terminal pixels")
        encoded = replay.original_rgb_hex
        raw = bytes.fromhex(encoded)
        rgb = np.frombuffer(raw, dtype="<u2").reshape(collar.past, shape[1], 3)
    else:
        if source.shape != (*shape, 3) or source.dtype != np.uint16 or replay is not None:
            raise ValueError("signed stock front requires its exact original source")
        rgb = (source[::-1] if collar.increasing_side else source)[:collar.past]
        raw = np.asarray(rgb, dtype="<u2").tobytes()
        encoded = raw.hex()
    read = SignedStockFrontRead(rail.source_id, rail.lane_id, query.query_id, shape, collar.increasing_side,
                                collar.source_edge_id, rays, support, collar.past, encoded, sha256(raw).hexdigest())
    if replay is not None and read != replay:
        raise ValueError("signed stock front changed its original source, face, wall or pixels")
    if not _connected_front(rgb, collar, wall, support, planes):
        return None
    return read


def validate_signed_stock_front_pixels(source, read):
    """Verify the complete paid terminal slab against the original long-axis-first TIFF."""
    if (not isinstance(read, SignedStockFrontRead) or source.shape != (*read.source_shape, 3)
            or source.dtype != np.uint16 or not 0 < read.read_depth <= len(source)):
        raise ValueError("signed stock front does not belong to this original source")
    slab = (source[::-1] if read.increasing_side else source)[:read.read_depth]
    raw = np.asarray(slab, dtype="<u2").tobytes()
    if raw.hex() != read.original_rgb_hex or sha256(raw).hexdigest() != read.original_rgb_sha256:
        raise ValueError("signed stock front differs from the original TIFF")
