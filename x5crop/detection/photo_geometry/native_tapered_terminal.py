"""Identify the scanner-facing side of continuous stock without locating a hidden photo edge."""

from dataclasses import dataclass, replace
import math

import numpy as np
from scipy.ndimage import label

from ...domain import Box, FiniteInterval, ObservationId
from .line_observations import PhysicalLineRegion
from .model import BoundaryEvidenceState, NATIVE_CODE, SPATIAL_SUPPORT_REGION_COUNT
from .native_compartment_work import NativeCompartmentStage as Stage
from .native_film_material import _distance
from .native_material_compartments import NativeCompartmentRoleRefutation
from .native_material_direct_rails import evaluate_guarded_stock_color, prepare_guarded_stock_color
from .native_stock_photo_contact import StockPhotoContact, measure_photo_contact
from .native_terminal_content import project_role_at_cell, raw_role_projection_regions
from .observation_types import BoundaryEdgeMeasurementBasis as Basis
from .template_model import SequenceBindingUse


@dataclass(frozen=True, slots=True)
class StockEndFace:
    high: bool
    edge_id: ObservationId
    stock: Box
    photo_contact: StockPhotoContact | None = None

    def __post_init__(self):
        if (not isinstance(self.edge_id, ObservationId) or not self.stock.valid()
                or self.photo_contact is not None and self.photo_contact.line.observation_id == self.edge_id):
            raise ValueError("an exterior face requires a registered edge and solid original stock")


@dataclass(frozen=True, slots=True)
class StockEndRead:
    high: bool
    edge_id: ObservationId
    rgb_hex: str
    face: StockEndFace | None

    def __post_init__(self):
        if not self.rgb_hex or (self.face and (self.face.edge_id != self.edge_id or self.face.high != self.high)):
            raise ValueError("the scan end must retain the original side and identity")


def _direct(edge, high):
    return (edge.evidence_state == BoundaryEvidenceState.SUPPORT and edge.polarity == (1 if high else -1)
            and edge.measurement_basis == Basis.DIRECT_TRACE and edge.raw_evidence_group_id is None
            and edge.sequence_connection_constraint is None and edge.physical_line_region is not None
            and edge.full_direction_interval_degrees is not None)


@dataclass(frozen=True, slots=True)
class TransverseEndLimit:
    """A veto for a new local line only. A prior anchor needs its complete model history."""
    high: bool
    edge_id: ObservationId
    trace: int
    stock_limit: float
    native: FiniteInterval
    region: PhysicalLineRegion
    peaks: tuple[tuple[ObservationId, int, FiniteInterval], ...]

    def __post_init__(self):
        if (type(self.high) is not bool or not isinstance(self.edge_id, ObservationId)
                or type(self.trace) is not int or not math.isfinite(self.stock_limit)
                or not isinstance(self.native, FiniteInterval) or not isinstance(self.region, PhysicalLineRegion)
                or type(self.peaks) is not tuple or len(self.peaks) < 4
                or any(not isinstance(p, ObservationId) or type(t) is not int or not isinstance(x, FiniteInterval)
                       for p, t, x in self.peaks)
                or len({p for p, _, _ in self.peaks}) != len(self.peaks)
                or tuple(t for _, t, _ in self.peaks) != tuple(sorted({t for _, t, _ in self.peaks}))
                or not self.peaks[1][1]+.5 < self.trace < self.peaks[-2][1]-.5):
            raise ValueError("the transverse stock limit needs the complete original edge")

    def excludes_local(self, roles, index, edge, binding, guard):
        if (index != (2*len(roles.compartments)-1 if self.high else 0)
                or binding.use != SequenceBindingUse.LOCAL_REFINEMENT or binding.observation_id != self.edge_id
                or edge.observation_id != self.edge_id or edge.reference_trace_px != self.trace
                or edge.physical_line_region != self.region
                or not _direct(edge, self.high) or not math.isfinite(guard) or guard <= 0
                or edge.transition_ids != tuple(p for p, _, _ in self.peaks)
                or edge.trace_coordinates_px != tuple(t for _, t, _ in self.peaks)
                or any(roles.positions_by_transition.get(p) != (t, x) for p, t, x in self.peaks)):
            return False
        line = binding.line_evidence
        if (line is None or line.observation_id != self.edge_id or line.reference_trace_px != self.trace
                or line.sequence_connection_constraint is not None or line.physical_line_region != edge.physical_line_region
                or line.physical_position_offset_px != FiniteInterval.exact(0.)):
            return False
        spans = [self.native, binding.full_position_interval_px, edge.full_position_interval_px,
                 edge.effective_full_position_interval_px]
        if edge.position_protection_interval_px is not None:
            spans.append(edge.position_protection_interval_px)
        if self.high:
            return min(p.minimum for p in spans)-guard > self.stock_limit+1e-7
        return max(p.maximum for p in spans)+guard < self.stock_limit-1e-7


def _plan(high, length, traces, width, edges, raw):
    # Select on acquisition and sign only. In particular do not choose
    # the strongest peak or the endpoint of a proposed arrangement.
    def depth(x):
        return length-1-x if high else x

    rows = [e for e in edges.values() if _direct(e, high) and e.trace_coordinates_px == traces
            and 0 < depth(e.canonical_position_px) < width]
    if len(rows) != 1:
        return None
    edge = rows[0]
    keys = edge.transition_ids
    if (len(keys) != len(traces) or len(set(keys)) != len(keys)
            or edges.get(edge.observation_id) is not edge
            or any(not set(keys).isdisjoint(other.transition_ids) for other in edges.values() if other is not edge)):
        return None
    peaks = []
    query = None
    for t, key in zip(traces, keys, strict=True):
        p = raw.get(key)
        if (p is None or p.transition_id != key or p.trace_coordinate_px != t or p.polarity != edge.polarity
                or p.physical_position_interval_px is None
                or not p.query_id or query is not None and p.query_id != query):
            return None
        query = p.query_id
        area = p.physical_position_interval_px
        line = edge.physical_line_region.project(t)
        if line.minimum < area.minimum-1e-7 or line.maximum > area.maximum+1e-7:
            return None
        lo, hi = sorted((depth(area.minimum), depth(area.maximum)))
        peak = depth(p.canonical_coordinate_px)
        if not 0 < lo <= peak <= hi < width:
            return None
        peaks.append((t-traces[0], lo, peak, hi))
    return edge.observation_id, peaks


def _barrier(pixels, start, stop, hull, rails, kernels, peaks, work, memory):
    """One component must cut every transverse column. Never fill a missing pixel."""
    from .native_paired_exterior import _coordinates

    local, broad, g = kernels
    width = pixels.shape[1]
    prepared = prepare_guarded_stock_color(pixels[start:stop], hull, work_budget=work, held_bytes=memory)
    if prepared is None:
        return None
    possible, *parameters = prepared
    visits = 16*len(hull)*int(np.count_nonzero(possible))
    if not work.reserve(Stage.TERMINAL_STOCK_COLOR, visits, memory):
        return None
    exterior = np.ones((stop, width), dtype=bool)
    stock = np.zeros((stop, width), dtype=bool)
    for i in range(0, stop, local):
        j = min(stop, i+local)
        colors = _coordinates(pixels[i:j])
        exterior[i:j] = np.all((colors >= rails[0]) & (colors <= rails[1]), axis=1).reshape(j-i, width)
        if j > start:
            k = max(i, start)
            # Keep the original full-width block for exact re-evaluation
            # near a floating-point boundary, including the partial first block.
            active = possible[k-start:j-start]
            result = evaluate_guarded_stock_color(pixels[k:j], (active, *parameters), ((0, width, active),),
                                                  work_budget=work, temporary=memory)
            if result is None:
                return None
            stock[k:j] = result[1]
    first = (~exterior).argmax(axis=0)
    if first.min() < max(start, broad+g) or np.any(abs(np.diff(first)) > g):
        return None
    # A four-connected component reaching both sides visits every intervening column.
    ids, _ = label(stock)
    across = np.intersect1d(ids[:, 0], ids[:, -1])
    across = across[across != 0]
    if len(across) != 1:
        return None
    body = ids == across[0]
    outer, inner = body.argmax(axis=0), stop-body[::-1].argmax(axis=0)
    if (inner.max()+g+broad > stop or (body & exterior).any() or body.sum(axis=0).min() < 2*g
            or (outer < first).any() or (outer-first).max() > local):
        return None
    # Disconnected flecks between traces cannot contribute to the barrier.
    # A second contact on a measured peak's support invalidates its identity.
    earlier = stock & (np.arange(stop)[:, None] < outer)
    if any(earlier[:, max(0, t-g):t+g+1].any() for t, *_ in peaks):
        return None
    for n, floor in ((local, rails[2]), (broad, rails[3])):
        ends = pixels[first[:, None]-g-1-np.arange(n), np.arange(width)[:, None]]
        if np.any(ends.mean(axis=1) < floor):
            return None
    return first, outer, inner, body


def _photo_side(pixels, barrier, peaks, rays, high, length, first_trace, hull, rails, kernels):
    from .native_clipped_optical_ordinals import _rgb_bytes

    local, broad, g = kernels
    first, outer, inner, body = barrier
    # Test each original peak against the exterior transition and the
    # rise into the photo. The latter is a veto, not a new photo edge.
    for i, lo, peak, hi in peaks:
        if not lo <= first[i]-.5 <= peak <= outer[i]+.5 <= hi:
            return False
        base = np.median(pixels[:len(body), i][body[:, i]], axis=0)
        start = inner[i]+g
        for n, ceiling in ((local, rails[2]), (broad, rails[3])):
            patch = pixels[start:start+n, max(0, i-g):i+g+1]
            tone = np.median(patch, axis=(0, 1))
            if (np.any(patch.mean(axis=(0, 1)) >= ceiling) or np.any(tone >= ceiling)
                    or np.count_nonzero(tone > base+NATIVE_CODE) < 2 or tone.sum() <= base.sum()+NATIVE_CODE
                    or _distance(tone, hull) <= NATIVE_CODE):
                return False
    # The farthest stock pixel in each column precedes the entire cell,
    # so both cells have an unobstructed path to the same interior.
    for ray in rays:
        b = ray.cell
        a, z = (length-b.bottom, length-b.top) if high else (b.top, b.bottom)
        if (not first_trace <= b.left < b.right <= first_trace+len(first)
                or not b.left <= ray.trace < b.right
                or a < inner[b.left-first_trace:b.right-first_trace].max()+g):
            return False
        strip = pixels[a:z, ray.trace-first_trace]
        if _rgb_bytes(strip[::-1] if high else strip) != ray.original_rgb_hex:
            return False
    return True


def _face(high, identity, length, first_trace, center, kernels, barrier, *, whole_kernel=False):
    g = kernels[2]
    body = barrier[-1]
    left, right = math.floor(center)-g, math.ceil(center)+g+1
    if left < first_trace or right > first_trace+body.shape[1]:
        return None
    solid = body[:, left-first_trace:right-first_trace].all(axis=1)
    # Retain only a whole, uninterrupted cross-section. The gap between
    # the raw projected domain and its inner end is checked per variant.
    spans = np.flatnonzero(np.diff(np.r_[False, solid, False])).reshape(-1, 2)
    minimum = max(kernels[0], 2*g) if whole_kernel else 2*g
    spans = spans[spans[:, 1]-spans[:, 0] >= minimum]
    if len(spans) != 1:
        return None
    a, b = map(int, spans[0])
    if high:
        a, b = length-b, length-a
    return StockEndFace(high, identity, Box(left, a, right, b))


def measure_stock_ends(source, shape, query, width, edges, raw, stock, rails, kernels, chains, work, replay,
                       *, measurements=(), interior=None):
    from .native_clipped_optical_ordinals import _read_rgb, _rgb_bytes

    length, transverse = shape
    traces = query.trace_positions_px
    local, broad, g = kernels
    if interior is not None:
        if (measurements or interior.size is None or not interior.size.complete
                or chains != interior.chains or len(interior.reverse) != 2):
            return ()
    if (len(traces) < SPATIAL_SUPPORT_REGION_COUNT or tuple(sorted(set(traces))) != traces
            or not 0 <= traces[0] < traces[-1] < transverse or not 0 < g < local < broad
            or len(chains) != 2 or not all(chains)):
        return ()
    columns = traces[-1]-traces[0]+1
    units = len(edges)+len(traces)+sum(len(e.transition_ids) + (
        0 if not e.physical_line_region else len(e.physical_line_region.vertices)) for e in edges.values())
    scratch = 32768+512*units
    if not work.reserve(Stage.TERMINAL_STOCK_PLAN, 8192+128*units*(1+len(traces)), scratch):
        return ()
    hull = np.asarray(stock.planes)
    saved = {} if replay is None else {r.high: r for r in replay.terminals}
    reads = []
    for high in (False, True):
        plan = _plan(high, length, traces, width, edges, raw)
        if plan is None:
            continue
        identity, peaks = plan
        rays = tuple(chain[-1 if high else 0] for chain in chains)
        start = math.floor(min(p[1] for p in peaks))-g
        stop = math.ceil(max(p[3] for p in peaks))+2*broad
        if interior is not None:
            # Allow a whole strip of base before requiring the rise. The
            # first connected component and every original signed peak
            # still have to agree, in all four independent photo orders.
            stop += math.ceil(interior.plan.maximum_gap_px)
            rays += tuple(chain[-1 if high else 0] for chain in interior.reverse)
        past = max(stop, *(length-r.cell.top if high else r.cell.bottom for r in rays))
        if (start < broad+g or not stop <= past < width or past > length
                or any(not r.separate_from_stock for r in rays)
                or rays[0].scene_parent_id == rays[1].scene_parent_id):
            continue
        area = past*columns
        cost = 8192+128*area+160*(stop-start)*columns
        cost += 256*broad*(columns+(2*g+1)*len(traces))+128*len(hull)*len(traces)
        keep = 8192+12*area
        memory = scratch+keep+64*area+(256+32*len(hull))*local*columns+128*broad*columns
        if not work.reserve(Stage.TERMINAL_STOCK_COLOR, cost, memory, retain=keep):
            break
        if source is None:
            if high not in saved or saved[high].edge_id != identity:
                raise ValueError("missing registered original scan end")
            pixels = _read_rgb(saved[high].rgb_hex, (past, columns))
        else:
            pixels = (source[::-1] if high else source)[:past, traces[0]:traces[-1]+1]
        barrier = _barrier(pixels, start, stop, hull, rails, kernels, peaks, work, memory)
        face = None
        if barrier is not None and _photo_side(pixels, barrier, peaks, rays, high, length, traces[0], hull, rails, kernels):
            face = _face(high, identity, length, traces[0], (transverse-1)*.5, kernels, barrier,
                         whole_kernel=interior is not None)
            if face is not None and measurements:
                contact = measure_photo_contact(face, pixels, length, barrier, query, measurements, edges, raw,
                                                rays, hull, rails, kernels, work, memory)
                if contact is not None:
                    face = replace(face, photo_contact=contact)
        reads.append(StockEndRead(high, identity, _rgb_bytes(pixels), face))
    return tuple(reads)


def exterior_conflict(faces, parts, index, edge, bindings, guard, variants=()):
    """Reject the same unmoved outer face only, retaining all native and model margins."""
    if not faces or not bindings or guard is None or guard <= 0 or index not in (0, 2*len(parts)-1):
        return None
    high = index != 0
    face = next((r for r in faces if r.high == high and r.edge_id == edge.observation_id), None)
    if (face is None or not _direct(edge, high) or any(b is None or b.line_evidence is None
            or variants and b.use != SequenceBindingUse.PHASE_ANCHOR
            or b.line_evidence.observation_id != face.edge_id or b.line_evidence.reference_trace_px != edge.reference_trace_px
            or b.line_evidence.physical_line_region != edge.physical_line_region
            or b.line_evidence.physical_position_offset_px != FiniteInterval.exact(0.)
            or b.line_evidence.sequence_connection_constraint is not None for b in bindings)):
        return None
    regions = raw_role_projection_regions(edge, bindings)
    if not regions:
        return None
    angle = FiniteInterval(min(r[1].minimum for r in regions), max(r[1].maximum for r in regions))
    regions += tuple((f.model_full_role_intervals_px[index], angle, edge.reference_trace_px, None) for f in variants)
    solid = face.stock
    span = project_role_at_cell(regions, solid)
    domain = parts[-1 if high else 0].source_normal_extent_px
    if high and span.minimum-guard > solid.top-.5+1e-7 and domain.minimum < solid.top-.5:
        inside = FiniteInterval(domain.minimum, solid.top-.5)
    elif not high and span.maximum+guard < solid.bottom-.5-1e-7 and domain.maximum > solid.bottom-.5:
        inside = FiniteInterval(solid.bottom-.5, domain.maximum)
    else:
        return None
    return NativeCompartmentRoleRefutation(index, face.edge_id, (solid.left+solid.right-1)//2, span, inside)
