"""Check the direction of a registered pair locally. Never extend the stock across an unmeasured row."""

from dataclasses import dataclass
import math

import numpy as np
from scipy.ndimage import label

from ...domain import FiniteInterval, ObservationId
from .model import BoundaryEvidenceState, NATIVE_CODE, SPATIAL_SUPPORT_REGION_COUNT, spatial_support_region_index
from .native_clipped_optical_ordinals import _read_rgb, _rgb_bytes
from .native_compartment_work import NativeCompartmentStage as Stage
from .native_film_material import _distance, _strict_interior_windows
from .native_paired_exterior import _coordinates
from .observation_types import BoundaryEdgeMeasurementBasis as Basis, SeparatorMaterialRegionState
from .template_model import SeparatorRelation, SequenceBindingUse


@dataclass(frozen=True, slots=True)
class TaperedFaceRead:
    direct_pair: tuple[ObservationId, ObservationId]
    traces: tuple[int, ...]
    rgb_hex: tuple[str, ...]
    confirmed: bool

    def __post_init__(self):
        if (len(set(self.direct_pair)) != 2 or len(self.direct_pair) != 2 or not all(self.direct_pair)
                or len(self.traces) < SPATIAL_SUPPORT_REGION_COUNT or len(self.rgb_hex) != len(self.traces)
                or self.traces != tuple(sorted(set(self.traces))) or not all(self.rgb_hex)):
            raise ValueError("partial divider lost its ordered pair or its original strips")


@dataclass(frozen=True, slots=True)
class ReversedFaceConflict:
    role_index: int
    observation_id: ObservationId
    divider_ordinal: int
    direct_pair: tuple[ObservationId, ObservationId]
    band_ids: tuple[ObservationId, ObservationId]

    def __post_init__(self):
        i = self.role_index-(2*self.divider_ordinal-1)
        if (self.divider_ordinal < 1 or i not in (0, 1) or len(self.direct_pair) != 2 or len(self.band_ids) != 2
                or not all((*self.direct_pair, *self.band_ids)) or len(set((*self.direct_pair, *self.band_ids))) != 4
                or self.observation_id != self.direct_pair[1-i]):
            raise ValueError("only the other registered face of the same divider can contradict a binding")


def _isolated_pair(bands, records, edges, raw):
    direct, aggregate = records
    if (direct.material_support_region_count < SPATIAL_SUPPORT_REGION_COUNT-1
            or aggregate.material_support_region_count != SPATIAL_SUPPORT_REGION_COUNT
            or any(b.evidence_state != BoundaryEvidenceState.SUPPORT
                   or any(r.state == SeparatorMaterialRegionState.MATERIAL_NON_UNIFORM for r in b.material_regions)
                   for b in records)):
        return False
    pair = (direct.left_edge_observation_id, direct.right_edge_observation_id)
    ids = {*pair, aggregate.left_edge_observation_id, aggregate.right_edge_observation_id}
    if (len(ids) != 4 or any(edges[k].observation_id != k
                            or edges[k].evidence_state != BoundaryEvidenceState.SUPPORT for k in ids)
            or any(edges[k].measurement_basis != Basis.DIRECT_TRACE or edges[k].raw_evidence_group_id is not None
                   for k in pair)):
        return False
    # Only the direct component must be isolated. The aggregate component
    # may have other pairings. It is a veto, never a source of role authority.
    if any(b.observation_id != direct.observation_id and (
            b.left_edge_observation_id in pair or b.right_edge_observation_id in pair) for b in bands):
        return False
    peaks = set()
    for key in pair:
        edge = edges[key]
        region = edge.physical_line_region
        if region is None or not edge.transition_ids:
            return False
        for identity in edge.transition_ids:
            if identity in peaks or identity not in raw:
                return False
            peaks.add(identity)
            original = raw[identity]
            joint = region.project(original.trace_coordinate_px)
            interval = original.physical_position_interval_px
            if joint.minimum < interval.minimum-1e-7 or joint.maximum > interval.maximum+1e-7:
                return False
    return not any(peaks.intersection(e.transition_ids) for k, e in edges.items() if k not in pair)


def _strip_plan(shape, records, edges, raw, guard, broad, gap):
    groups = {}
    for index, band in enumerate(records):
        for left, right, trace, start, stop in _strict_interior_windows(shape, band, edges, raw, 0):
            a = raw[left].physical_position_interval_px
            b = raw[right].physical_position_interval_px
            groups.setdefault(trace, []).append((index, start, stop, a, b))
    plans = []
    low = gap.cores[gap.ordinal-2][1] if gap.ordinal > 1 else 0
    high = gap.cores[gap.ordinal-1][0] if gap.ordinal <= len(gap.cores) else shape[0]
    for t, rows in sorted(groups.items()):
        first = math.ceil(min(a.minimum for _, _, _, a, _ in rows))-guard-broad
        past = math.floor(max(b.maximum for _, _, _, _, b in rows))+1+guard+broad
        if (not low <= first < past <= high or not guard <= t < shape[1]-guard
                or plans and t-plans[-1][0] <= 2*guard):
            return ()
        plans.append((t, first, past, rows))
    return tuple(plans)


def _strip_support(rgb, first, rows, hull, kernels, rails):
    """All strict cores in a strip must touch one real four-connected component."""
    local, broad, guard = kernels
    minimum, maximum, local_limit, broad_limit = rails
    stock = _distance(rgb.reshape(-1, 3), hull).reshape(rgb.shape[:2]) == 0
    labels, _ = label(stock)
    root = None
    strong = []
    for index, start, stop, a, b in rows:
        ids = set(labels[start-first:stop-first, guard])-{0}
        if len(ids) != 1 or root is not None and root not in ids:
            return None
        root = ids.pop()
        core = np.median(rgb[start-first:stop-first, guard], axis=0)
        if _distance(core, hull) != 0:
            return None
        before = math.ceil(a.minimum)-first-guard
        after = math.floor(b.maximum)+1-first+guard
        # Both windows lie entirely beyond the original peak domains.
        sides = (rgb[before-broad:before][::-1], rgb[after:after+broad])
        medians = np.stack([np.median(side[:n], axis=0) for side in sides for n in (local, broad)])
        means = np.stack([np.mean(side[:n], axis=0) for side in sides for n in (local, broad)])
        colors = _coordinates(means)
        if (np.any(medians <= core+NATIVE_CODE) or np.any(means[::2] >= local_limit)
                or np.any(means[1::2] >= broad_limit)
                or np.any(np.all((colors >= minimum) & (colors <= maximum), axis=1))):
            return None
        if np.all(_distance(medians.reshape(-1, 3), hull) > NATIVE_CODE):
            strong.append(index)
    component = labels == root
    if not component.all(axis=1).any() or np.any(component.sum(axis=0) < 2*guard):
        return None
    left = first+component.argmax(axis=0)-.5
    right = first+len(rgb)-component[::-1].argmax(axis=0)-.5
    for _, _, _, a, b in rows:
        if (left.min() < a.minimum-guard or left.max() > a.maximum+guard
                or right.min() < b.minimum-guard or right.max() > b.maximum+guard):
            return None
    return tuple(strong)


def measure_tapered_faces(source, shape, query, gap, bands, edges, raw, kernels, stock, rails, work, replay):
    """The two descriptions share one read. A weak ray cannot provide regional support."""
    _, broad, guard = kernels
    units = len(query.trace_positions_px)+len(bands)+sum(len(b.transition_ids) for b in bands)
    units += sum(1+len(e.transition_ids)+(len(e.physical_line_region.vertices)
                 if e.physical_line_region is not None else 0) for e in edges.values())
    live = 16384+1024*units
    if not work.reserve(Stage.STOCK_STRIP_PROFILE, 8192+256*units*(1+len(query.trace_positions_px)), live):
        return None
    by_id = {b.observation_id: b for b in bands}
    if len(by_id) != len(bands):
        return None
    records = tuple(by_id[k] for k in gap.band_ids)
    if not _isolated_pair(bands, records, edges, raw):
        return None
    plans = _strip_plan(shape, records, edges, raw, guard, broad, gap)
    if not plans or tuple(t for t, *_ in plans) != tuple(t for t, _ in gap.paired_bounds):
        return None
    areas = [(past-first)*(2*guard+1) for _, first, past, _ in plans]
    keep = 8192+512*len(plans)+12*sum(areas)
    facets = len(stock.planes)
    cost = 8192+(1024+64*facets)*sum(areas)
    if not work.reserve(Stage.STOCK_STRIP_PROFILE, cost, live+keep+(512+32*facets)*max(areas), retain=keep):
        return None
    if source is None and (replay is None or len(replay.rgb_hex) != len(plans)):
        raise ValueError("missing original partial divider strips")
    samples, original = [], [[], []]
    regions = [set(), set()]
    valid = True
    hull = np.asarray(stock.planes)
    for j, (t, first, past, rows) in enumerate(plans):
        rgb = (_read_rgb(replay.rgb_hex[j], (past-first, 2*guard+1)) if source is None
               else source[first:past, t-guard:t+guard+1])
        samples.append(_rgb_bytes(rgb))
        for index, start, stop, _, _ in rows:
            original[index].append(_rgb_bytes(rgb[start-first:stop-first, guard]))
        measured = _strip_support(rgb, first, rows, hull, kernels, rails)
        if measured is None:
            valid = False
        else:
            for index in measured:
                regions[index].add(spatial_support_region_index(query.trace_positions_px, t))
    if ''.join(original[0]+original[1]) != gap.original_rgb_hex:
        raise ValueError("repeated peak interiors disagree with the original native pixels")
    pair = records[0].left_edge_observation_id, records[0].right_edge_observation_id
    return TaperedFaceRead(pair, tuple(t for t, *_ in plans), tuple(samples),
                           valid and all(len(r) == SPATIAL_SUPPORT_REGION_COUNT for r in regions))


def reversed_raw_face(order, index, edge, binding):
    """Veto one unchanged measurement on its opposite side, never a geometric prediction."""
    ordinal, left, right = order
    side = index-(2*ordinal-1)
    if side not in (0, 1) or edge is None or binding is None:
        return False
    key = (right, left)[side]
    line = binding.line_evidence
    return (edge.observation_id == binding.observation_id == key
            and edge.evidence_state == BoundaryEvidenceState.SUPPORT
            and edge.measurement_basis == Basis.DIRECT_TRACE and edge.raw_evidence_group_id is None
            and edge.polarity == 1-2*side and edge.sequence_connection_constraint is None
            and line is not None and line.observation_id == key
            and edge.physical_line_region is not None and line.physical_line_region == edge.physical_line_region
            and line.physical_position_offset_px == FiniteInterval.exact(0.)
            and line.sequence_connection_constraint is None)


def _unmeasured_seam(fit, ordinal, pair):
    # A projection can add nominal zero-delta rows for the whole strip
    # when one unrelated separator becomes measured. They carry no peaks.
    return all(isinstance(r, SeparatorRelation) and (not r.is_measured
               or r.relation_ordinal != ordinal and set(pair).isdisjoint(r.observation_ids))
               for r in fit.adjacency_relations)


def refute_reversed_face(divider, fits, edges, limit):
    """Contradict an unchanged raw identity, never a predicted coordinate or a local refinement."""
    taper = divider.connected_optical.tapered_stock
    if not fits or taper is None or taper.faces is None or not taper.faces.confirmed:
        return None, 0
    pair = taper.faces.direct_pair
    ordinal = taper.gap.ordinal
    vertices = sum(len(edges[k].physical_line_region.vertices) for k in pair
                   if k in edges and edges[k].physical_line_region is not None)
    cost = (512+16*vertices)*len(fits)+128*sum(len(edges[k].transition_ids) for k in pair if k in edges)
    cost += sum(32*len(f.adjacency_relations) for f in fits)
    if cost > limit:
        return None, 0
    if (divider.direction != 1 or any(f.template.direction != 1 or f.template.count != len(taper.chains[0])
            or not _unmeasured_seam(f, ordinal, pair) for f in fits)):
        return None, cost
    for i, key in enumerate(reversed(pair)):
        index = 2*ordinal-1+i
        edge = edges.get(key)
        bindings = tuple(f.role_bindings[index] for f in fits)
        if any(not reversed_raw_face((ordinal, *pair), index, edge, b)
               or b.use != SequenceBindingUse.PHASE_ANCHOR for b in bindings):
            continue
        return ReversedFaceConflict(index, key, ordinal, pair, taper.gap.band_ids), cost
    return None, cost
