"""Bound a terminal photo by a transverse cut of registered stock, independent of peak sign."""

from dataclasses import dataclass
import math

import numpy as np
from scipy.ndimage import label

from ...domain import FiniteInterval
from .model import NATIVE_CODE
from .native_clipped_optical_ordinals import _read_rgb, _rgb_bytes
from .native_compartment_work import NativeCompartmentStage as Stage
from .native_film_material import _distance
from .native_material_compartments import NativeCompartmentRoleRefutation
from .native_paired_exterior import _coordinates
from .native_partition_anchor import _reference_range, reference_range_from_peaks
from .native_tapered_terminal import TransverseEndLimit, _direct
from .template_model import SequenceBindingUse


@dataclass(frozen=True, slots=True)
class InteriorEndRead:
    high: bool
    original_rgb_hex: str
    local_limit: TransverseEndLimit | None
    stock_depth: tuple[int, int] | None

    @property
    def edge_id(self):
        return None if self.local_limit is None else self.local_limit.edge_id

    def __post_init__(self):
        if (type(self.high) is not bool or not self.original_rgb_hex or len(self.original_rgb_hex) % 12
                or self.local_limit is not None and not isinstance(self.local_limit, TransverseEndLimit)
                or (self.edge_id is None) != (self.stock_depth is None)
                or self.stock_depth is not None and (self.local_limit.high != self.high
                    or type(self.stock_depth) is not tuple or len(self.stock_depth) != 2
                    or any(type(d) is not int for d in self.stock_depth)
                    or not 0 < self.stock_depth[0] < self.stock_depth[1])):
            raise ValueError("an interior end cut must retain its original side, pixels and complete stock depth")


def _stock_cut(pixels, traces, center, rails, planes, kernels):
    """Measure the first common band. Depth increases inward from the original scanner end."""
    local, broad, step = kernels
    radius = local//2
    width = traces[-1]-traces[0]+1
    middle = center-traces[0]
    core = pixels[:, radius:radius+width]
    colors = _coordinates(core)
    exterior = np.all((colors >= rails[0]) & (colors <= rails[1]), axis=1).reshape(core.shape[:2])
    first = (~exterior).argmax(axis=0)
    outer = int(first.max())
    if (first.min() < broad+step or np.max(np.abs(np.diff(first))) > step
            or outer-first.min() > broad or outer+3*broad+step > len(pixels)):
        return None
    for n, floor in ((local, rails[2]), (broad, rails[3])):
        prefix = core[first[:, None]-step-1-np.arange(n), np.arange(width)[:, None]]
        if np.any(prefix.mean(axis=1) < floor):
            return None

    # Every original ray, the reference, and a full lattice at the original
    # sampling step. No missing or failed cell can be bridged.
    columns = sorted(set(range(0, width, step)) | {t-traces[0] for t in traces} | {middle})
    low = math.ceil(outer/step)*step
    past = (outer+2*broad)//step*step
    if past-low < local:
        return None
    count = (past-low)//step
    samples = np.stack([pixels[low:past, x:x+2*radius+1] for x in columns])
    medians = np.median(samples.reshape(len(columns), count, -1, 3), axis=2)
    stock = _distance(medians.reshape(-1, 3), planes).reshape(len(columns), count) == 0
    runs = np.flatnonzero(np.diff(np.r_[False, stock.all(axis=0), False])).reshape(-1, 2)
    if len(runs) != 1:
        return None
    start, stop = (low+int(i)*step for i in runs[0])
    if (start > outer+local or stop == past or not local <= stop-start <= broad
            or exterior[start:stop].any()):
        return None

    # At original resolution a single four-connected component must span
    # the whole transverse field and meet that common band in every column.
    # Evaluate every plane, with no repaired or interpolated pixels.
    mask = np.empty((broad, width), dtype=bool)
    for i, row in enumerate(core[start:start+broad]):
        mask[i] = _distance(row, planes) == 0
    ids, _ = label(mask)
    through = np.intersect1d(ids[:, 0], ids[:, -1])
    through = through[through != 0]
    if len(through) != 1:
        return None
    body = ids == through[0]
    if (not body[:stop-start].any(axis=0).all() or np.any(body & exterior[start:start+broad])):
        return None
    # The reference itself must be solid for an entire local kernel. Both
    # wings must independently support every row and every column.
    site = slice(middle-step, middle+step+1)
    cut = body[stop-start-local:stop-start, site]
    if (not cut[:, step].all() or np.any(2*cut.sum(axis=0) <= local)
            or any(np.any(2*wing.sum(axis=1) <= step) for wing in (cut[:, :step], cut[:, step+1:]))):
        return None
    base = np.median(core[stop-local:stop, site], axis=(0, 1))
    for n, ceiling in ((local, rails[2]), (broad, rails[3])):
        patch = core[stop+step:stop+step+n, site]
        color = np.median(patch, axis=(0, 1))
        if (np.any(color >= ceiling) or np.any(patch.mean(axis=(0, 1)) >= ceiling)
                or np.any(color <= base+NATIVE_CODE) or _distance(color, planes) <= NATIVE_CODE):
            return None
    return first, (start, stop)


def _registered_end(high, length, traces, center, edges, raw, first):
    # Position only. An original peak of the opposite sign cannot supply
    # a signed photo edge. The stock cut above is a separate measurement.
    choices = []
    for key, edge in edges.items():
        if (key != edge.observation_id or not _direct(edge, high) or edge.reference_trace_px != center
                or edge.trace_coordinates_px != traces or len(edge.transition_ids) != len(traces)
                or len(set(edge.transition_ids)) != len(traces)):
            continue
        parents = set()
        for t, identity in zip(traces, edge.transition_ids, strict=True):
            p = raw.get(identity)
            if (p is None or p.transition_id != identity or not p.query_id or p.trace_coordinate_px != t
                    or p.physical_position_interval_px is None):
                break
            depth = int(first[t-traces[0]])
            x = (length-depth if high else depth)-.5
            region = edge.physical_line_region.project(t)
            area = p.physical_position_interval_px
            if (not area.contains(x) or not area.contains(p.canonical_coordinate_px)
                    or region.minimum < area.minimum-1e-7 or region.maximum > area.maximum+1e-7):
                break
            parents.add(p.query_id)
        else:
            if len(parents) == 1:
                choices.append(key)
    if len(choices) != 1:
        return None
    key = choices[0]
    peaks = set(edges[key].transition_ids)
    return key if all(k == key or peaks.isdisjoint(e.transition_ids) for k, e in edges.items()) else None


def measure_interior_end(source, shape, query, order, edges, raw, stock, rails, kernels, work, replay):
    # One end already has its own complete signed stock-to-picture proof.
    # Never replace a failed original colour read with a second attempt.
    if len(order.terminals) != 1 or order.terminals[0].face is None:
        return None
    high = not order.terminals[0].high
    local, broad, step = kernels
    radius = local//2
    length, normal = shape
    traces = query.trace_positions_px
    center = normal//2
    depth = math.ceil(order.plan.maximum_gap_px)
    if (normal % 2 == 0 or not 0 < step < radius < local < broad or not 0 < depth < length
            or len(traces) < 4 or tuple(sorted(set(traces))) != traces
            or not radius <= traces[0] < center-step < center+step < traces[-1] < normal-radius):
        return None
    for chain in order.chains+order.reverse:
        ray = chain[-1 if high else 0]
        if (length-ray.cell.bottom if high else ray.cell.top) < depth:
            return None
    width = traces[-1]-traces[0]+1
    area = depth*(width+2*radius)
    facets = len(stock.planes)
    cells = (math.ceil(width/step)+len(traces)+1)*math.ceil(2*broad/step)
    samples = cells*step*(2*radius+1)
    units = sum(1+len(e.transition_ids)+(0 if e.physical_line_region is None
                else len(e.physical_line_region.vertices)) for e in edges.values())
    cost = 8192+64*(area+samples)+128*(broad*width+units*(1+len(traces)))+16*facets*(cells+broad*width+2)
    cost += 128*(1+len(traces)**2)
    keep = 8192+12*area+512*len(traces)
    scratch = 65536+96*area+64*samples+32*facets*(cells+width+1)+512*units
    if not work.reserve(Stage.TERMINAL_STOCK_COLOR, cost, scratch+keep, retain=keep):
        return None
    if source is None:
        if replay is None or replay.high != high:
            raise ValueError("missing the transverse terminal stock measurement")
        pixels = _read_rgb(replay.original_rgb_hex, (depth, width+2*radius))
    else:
        pixels = (source[::-1] if high else source)[:depth, traces[0]-radius:traces[-1]+radius+1]
    result = _stock_cut(pixels, traces, center, rails, np.asarray(stock.planes), kernels)
    key = None if result is None else _registered_end(high, length, traces, center, edges, raw, result[0])
    limit = None
    if key is not None:
        edge = edges[key]
        peaks = tuple((p, raw[p].trace_coordinate_px, raw[p].physical_position_interval_px)
                      for p in edge.transition_ids)
        native = reference_range_from_peaks(edge, tuple((t, x) for _, t, x in peaks))
        if native is not None:
            boundary = (length-result[1][1] if high else result[1][1])-.5
            limit = TransverseEndLimit(high, key, center, boundary, native, edge.physical_line_region, peaks)
    read = InteriorEndRead(high, _rgb_bytes(pixels), limit, None if limit is None else result[1])
    if source is None and read != replay:
        raise ValueError("terminal stock cut changed its recorded extent or original peak identity")
    return read


def interior_end_conflict(read, roles, fits, edges, guard, limit, length):
    if read is None or read.edge_id is None or not fits or not math.isfinite(guard) or guard <= 0:
        return None, 0
    index = len(fits[0].role_bindings)-1 if read.high else 0
    key = read.edge_id
    original = fits[0].role_bindings[index]
    if original is None or original.observation_id != key or original.use != SequenceBindingUse.PHASE_ANCHOR:
        return None, 0
    edge = edges.get(key)
    if edge is None or edge.observation_id != key or not _direct(edge, read.high):
        return None, 0
    scan = 128*len(fits)
    if scan > limit:
        return None, 0
    if any((b := f.role_bindings[index]) is None or b.use != SequenceBindingUse.PHASE_ANCHOR
           or b.observation_id != key for f in fits):
        return None, scan
    n = len(edge.transition_ids)
    cost = scan+128*(1+n*n+len(edge.physical_line_region.vertices))
    if cost > limit:
        return None, scan
    full = _reference_range(roles, edge, fits, index)
    if full is None:
        return None, cost
    domain = roles.compartments[-1 if read.high else 0].source_normal_extent_px
    stop = read.stock_depth[1]
    x = (length-stop if read.high else stop)-.5
    if read.high and full.minimum-guard > x+1e-7 and domain.minimum < x:
        inside = FiniteInterval(domain.minimum, x)
    elif not read.high and full.maximum+guard < x-1e-7 and domain.maximum > x:
        inside = FiniteInterval(x, domain.maximum)
    else:
        return None, cost
    return NativeCompartmentRoleRefutation(index, key, int(edge.reference_trace_px), full, inside), cost
