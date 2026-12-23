"""Identify the photo-facing rise at a complete wall ahead of a reserved exposure."""

from dataclasses import dataclass
import math

import numpy as np

from ...domain import FiniteInterval, ObservationId
from .model import SPATIAL_SUPPORT_REGION_COUNT, spatial_support_region_index
from .native_clipped_optical_ordinals import _read_rgb, _rgb_bytes
from .native_compartment_work import NativeCompartmentStage as Stage
from .native_material_compartments import NativeCompartmentRoleRefutation
from .native_partition_anchor import _reference_range
from .native_profile_width import _bands, _connected_control, _first_rise, _supported
from .native_tapered_terminal import _direct
from .template_model import ContactRelation, SeparatorRelation, SequenceBindingUse


@dataclass(frozen=True, slots=True)
class DividerSideSite:
    role_index: int
    trace: int
    cut: int
    original_rgb_hex: str
    confirmed: bool

    def __post_init__(self):
        if (self.role_index not in (1, 2) or min(self.trace, self.cut) <= 0 or not self.original_rgb_hex
                or len(self.original_rgb_hex) % 12 or type(self.confirmed) is not bool):
            raise ValueError("a divider side needs its original full-color patch")


@dataclass(frozen=True, slots=True)
class InteriorDividerRead:
    added: tuple[DividerSideSite, ...]
    rising_id: ObservationId | None

    def __post_init__(self):
        keys = tuple((s.trace, s.role_index) for s in self.added)
        if (keys != tuple(sorted(set(keys)))
                or self.rising_id is not None and (not self.rising_id
                    or sum(s.role_index == 1 and s.confirmed for s in self.added) < SPATIAL_SUPPORT_REGION_COUNT)):
            raise ValueError("a directed stock crossing requires independent opposite-side image sites")


def _common_rise(traces, sites, edges, raw, support):
    # A broad image on the far side alone cannot identify a gap. The
    # near side needs its own positive response in every spatial region.
    near = {spatial_support_region_index(traces, s.trace) for s in sites if s.role_index == 1 and s.confirmed}
    far = {s.trace: s for s in sites if s.role_index == 2 and s.confirmed}
    if len(near) != SPATIAL_SUPPORT_REGION_COUNT or set(far) != set(traces):
        return None
    choices = []
    for identity, edge in edges.items():
        if (edge.observation_id != identity or not _direct(edge, True)
                or edge.trace_coordinates_px != traces or len(edge.transition_ids) != len(traces)
                or len(set(edge.transition_ids)) != len(traces)):
            continue
        parents = set()
        for t, key in zip(traces, edge.transition_ids, strict=True):
            peak = raw.get(key)
            if (peak is None or peak.transition_id != key or peak.trace_coordinate_px != t
                    or peak.polarity != 1 or not peak.query_id or peak.physical_position_interval_px is None):
                break
            domain = peak.physical_position_interval_px
            line = edge.physical_line_region.project(t)
            if (domain.minimum <= support.maximum or not domain.contains(far[t].cut-.5)
                    or line.minimum < domain.minimum-1e-7 or line.maximum > domain.maximum+1e-7):
                break
            parents.add(peak.query_id)
        else:
            if len(parents) == 1:
                choices.append(edge)
    if len(choices) != 1:
        return None
    chosen = choices[0]
    peaks = set(chosen.transition_ids)
    if any(not peaks.isdisjoint(e.transition_ids) for e in edges.values() if e is not chosen):
        return None
    return chosen.observation_id


def measure_entry_divider(source, shape, query, template, plan, walls, blocks, rows, kernels, rails,
                          width, edges, raw, work, replay):
    local, wide, step = kernels
    traces = query.trace_positions_px
    wall = walls[0]
    lo, hi = wall.original_stock_columns
    narrow, radius = local//2, (wide-1)//2
    small, broad = math.ceil(local/step), math.ceil(wide/step)
    span = math.ceil((template.pitch_px.maximum-template.frame_width_px.minimum)/step)+broad
    center = sum(plan.cores[0])//(2*step)
    start = math.ceil((wall.support.minimum+.5)/step)*step
    stop = math.floor((wall.support.maximum+.5)/step)*step
    if (not lo <= traces[0]-radius < traces[-1]+radius < hi or center-span+1 < 0
            or not wall.first <= start < stop <= wall.first+len(wall.material) or stop-start < local):
        return None
    n = len(traces)
    area = sum(b-a for a, b in plan.cores)
    pixels = (area+2*span*step)*(2*radius+1)
    peaks = sum(1+len(e.transition_ids)+(0 if e.physical_line_region is None
                else len(e.physical_line_region.vertices)) for e in edges.values())
    retain = 8192+2*n*(1024+12*broad*step*(2*radius+1))
    scratch = 65536+32*area*shape[1]+256*pixels+256*(n+peaks)
    if not work.reserve(Stage.MATERIAL_FACE_PLAN, 8192+128*(area*shape[1]+n*(pixels+peaks+n)),
                        scratch+retain, retain=retain):
        return None
    bins = tuple((math.ceil(a/step), b//step) for a, b in plan.cores)
    base = np.concatenate([rows[:, a:b] for a, b in bins], axis=1)*.5
    colors = tuple(source[a:b] if source is not None else _read_rgb(code, (b-a, shape[1]))
                   for code, (a, b) in zip(blocks, plan.cores, strict=True))
    # Only read a new patch if this very cut is absent from the width
    # measurement. A failed width check stays failed.
    known = {s.trace: s for s in width.sites if s.role_index == 2}
    added = []
    attached = True
    for j, t in enumerate(traces):
        sl = slice(t-radius, t+radius+1)
        contact = wall.material[start-wall.first:stop-wall.first, sl]
        if not _connected_control(contact, narrow, step):
            attached = False
        reference = np.concatenate([block[a*step-first:b*step-first, sl]
            for block, (a, b), (first, _) in zip(colors, bins, plan.cores, strict=True)])
        bands = tuple(_bands(reference, narrow, step))
        for direction in (-1, 1):
            if direction > 0 and t in known:
                continue
            points = center+direction*np.arange(span)
            k = _first_rise(rows[j, points]*.5, base[j], small, broad)
            if k is None:
                continue
            cut = (int(points[k])+int(direction < 0))*step
            first = cut-broad*step if direction < 0 else cut
            if not (0 <= first < first+broad*step <= plan.cores[0][0] if direction < 0
                    else plan.cores[0][1] <= first < first+broad*step <= plan.cores[1][0]):
                continue
            if source is None:
                if replay is None or len(added) >= len(replay.added):
                    raise ValueError("entry divider lost a scheduled original read")
                patch = _read_rgb(replay.added[len(added)].original_rgb_hex, (broad*step, 2*radius+1))
            else:
                patch = source[first:first+broad*step, sl]
            ok = _supported(patch[::direction], bands, rows[j, points[k:k+broad]], small, narrow, step, rails)
            added.append(DividerSideSite(1 if direction < 0 else 2, t, cut, _rgb_bytes(patch), bool(ok)))
    key = _common_rise(traces, (*known.values(), *added), edges, raw, wall.support) if attached else None
    return InteriorDividerRead(tuple(added), key)


def _unchanged_entry(fit, key):
    binding = fit.role_bindings[1]
    if binding is None or binding.use != SequenceBindingUse.PHASE_ANCHOR or binding.observation_id != key:
        return False
    for relation in fit.adjacency_relations:
        if isinstance(relation, SeparatorRelation):
            if relation.is_measured and (relation.relation_ordinal == 1 or key in relation.observation_ids):
                return False
        elif isinstance(relation, ContactRelation) and relation.relation_ordinal == 1:
            peer = fit.role_bindings[2]
            if (peer is None or peer.observation_id != key or peer.use != SequenceBindingUse.PHASE_ANCHOR
                    or relation.shared_edge_observation_id != key):
                return False
        else:
            return False
    return True


def entry_conflict(order, roles, fits, edges, guard, limit):
    read = None if order.size is None else order.size.entry
    if read is None or read.rising_id is None or not fits or not math.isfinite(guard) or guard <= 0:
        return None, 0
    key = read.rising_id
    binding = fits[0].role_bindings[1]
    if binding is None or binding.observation_id != key:
        return None, 0
    edge = edges.get(key)
    if edge is None or not _direct(edge, True):
        return None, 0
    n = len(edge.transition_ids)
    cost = 128*(1+n*n+len(edge.physical_line_region.vertices)
                +len(fits)*(len(roles.compartments)+n*n))
    if cost > limit:
        return None, 0
    if edge.observation_id != key or any(not _unchanged_entry(f, key) for f in fits):
        return None, cost
    full = _reference_range(roles, edge, fits, 1)
    if full is None:
        return None, cost
    shared = tuple(f for f in fits if any(isinstance(r, ContactRelation) for r in f.adjacency_relations))
    if shared:
        peer = _reference_range(roles, edge, shared, 2)
        if peer is None:
            return None, cost
        full = FiniteInterval(min(full.minimum, peer.minimum), max(full.maximum, peer.maximum))
    stop = order.anchors[0].support.maximum
    low = roles.compartments[0].source_normal_extent_px.minimum
    if low >= stop or full.minimum-guard <= stop+1e-7:
        return None, cost
    return NativeCompartmentRoleRefutation(1, key, round(edge.reference_trace_px),
                                            full, FiniteInterval(low, stop)), cost
