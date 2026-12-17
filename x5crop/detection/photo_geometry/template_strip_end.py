"""Verify that a bound ending and a material measurement used the same native peaks."""

from dataclasses import dataclass

from ...domain import EvidenceState, FiniteInterval, ObservationId
from .model import BoundaryEvidenceState, BoundaryRole, SPATIAL_SUPPORT_REGION_COUNT, independent_spatial_support_count
from .observation_types import BoundaryEdgeMeasurementBasis, SeparatorBandMeasurementBasis, SeparatorMaterialPolarity
from .separator_material import separator_full_gap_interval
from .native_compartment_work import NativeCompartmentStage as Stage


@dataclass(frozen=True, slots=True)
class NestedStripEnd:
    """One existing dark wall, with a separately bound subset of its left peaks."""

    ordinal: int
    query_id: str
    band_id: ObservationId
    measured_end: ObservationId
    bound_end: ObservationId
    next_start: ObservationId
    raw_gap_px: FiniteInterval
    full_gap_px: FiniteInterval
    canonical_gap_px: float

    def __post_init__(self):
        keys = (self.band_id, self.measured_end, self.bound_end, self.next_start)
        if (type(self.ordinal) is not int or self.ordinal < 2 or not self.query_id or len(set(keys)) != 4
                or any(not isinstance(k, ObservationId) for k in keys) or self.raw_gap_px.minimum <= 0.
                or self.full_gap_px.minimum <= 0. or not self.full_gap_px.contains(self.canonical_gap_px)):
            raise ValueError("nested strip end lost its independent observations or positive gap")

    def supports(self, fit, direct, queries):
        from .template_direct_role_authority import DirectRoleAuthorityBasis
        if (self.query_id not in queries or fit.template.direction != 1 or direct is None
                or not 1 < self.ordinal < fit.template.count or self.measured_end in fit.bound_observation_ids):
            return False
        roles = {fact.role_index: fact for fact in direct.facts}
        for index, key in enumerate((self.bound_end, self.next_start), 2*self.ordinal-1):
            fact = roles.get(index)
            b = fit.role_bindings[index]
            if (fact is None or b is None or fact.observation_id != key or b.observation_id != key
                    or fact.state != EvidenceState.SUPPORTED or DirectRoleAuthorityBasis.SOURCE_WIDE_EDGE not in fact.bases
                    or b.line_evidence is None or b.line_evidence.sequence_connection_constraint is not None
                    or b.line_evidence.physical_position_offset_px != FiniteInterval.exact(0.)):
                return False
        left, right = fit.role_bindings[2*self.ordinal-1:2*self.ordinal+1]
        return (left.binding_support_id != right.binding_support_id
                and separator_full_gap_interval(left.full_position_interval_px, right.full_position_interval_px,
                                                1, self.full_gap_px) == self.full_gap_px)

    def matches(self, relation):
        return (relation.relation_ordinal == self.ordinal and relation.separator_band_observation_id == self.band_id
                and relation.end_edge_observation_id == self.bound_end
                and relation.next_start_edge_observation_id == self.next_start
                and relation.signed_gap_interval_px == self.full_gap_px
                and relation.canonical_signed_gap_px is not None
                and abs(relation.canonical_signed_gap_px-self.canonical_gap_px) <= 1.e-9)


def nested_end_cost(edges, bands, measurements, traces):
    return (1024+32*(len(edges)+len(bands)+len(measurements))+256*traces
            + 4*sum(len(m.transitions) for m in measurements))


def register_nested_ends(strip, edges, bands, measurements, roles, work):
    """Each ordered wall is checked once per source, before any member uses it."""
    if strip is None or not roles.compartments:
        return ()
    n = 1+len(strip.band_ids)+len(edges)+len(bands)+len(measurements)
    if not work.reserve(Stage.MATERIAL_FACE_PLAN, 4096+64*n, 8192+512*n):
        return ()
    by_id = {e.observation_id: e for e in edges}
    by_band = {b.observation_id: b for b in bands}
    if len(by_id) != len(edges) or len(by_band) != len(bands):
        return ()
    groups = {}
    for edge in edges:
        if edge.raw_evidence_group_id is not None:
            groups.setdefault(edge.raw_evidence_group_id, []).append(edge)
    found = []
    for ordinal, key in enumerate(strip.band_ids, 1):
        band = by_band.get(key)
        parent = None if band is None else by_id.get(band.left_edge_observation_id)
        if parent is None or not 1 < ordinal < len(strip.band_ids):
            continue
        group = groups.get(parent.raw_evidence_group_id, ())
        if len(group) != 2:
            continue
        subset = group[0] if group[1] is parent else group[1]
        sites = max(len(roles.compartments[0].original_trace_bounds),
                    sum(len(e.transition_ids) for e in group), len(band.transition_ids))
        cost = nested_end_cost(edges, bands, measurements, sites)
        if not work.reserve(Stage.MATERIAL_FACE_WIDTH, cost, 16384+1024*n+2048*sites, retain=1024):
            return ()
        link = measure_nested_end((ordinal, subset, band), edges, bands, measurements, roles)
        if link is not None:
            found.append(link)
    return tuple(found)


def nested_end_site(fit, divider, bands, *, retired_first=False):
    """Only an empty interior frame following an already measured ending can need a second identity."""
    empty = tuple(i for i, b in enumerate(fit.role_bindings) if b is None and not (i == 1 and retired_first))
    if (len(empty) != 2 or empty[1] != empty[0]+1 or empty[0] % 2 or fit.template.direction != 1
            or not 4 <= empty[0] <= len(fit.role_bindings)-6 or divider.signed_strip_order is None):
        return None
    ordinal = empty[0]//2
    ids = divider.connected_optical.paired_strip.band_ids
    if len(ids)+1 != fit.template.count:
        return None
    band = next((b for b in bands if b.observation_id == ids[ordinal-1]), None)
    end = fit.role_bindings[empty[0]-1]
    if (band is None or end.observation_id == band.left_edge_observation_id
            or band.left_edge_observation_id in fit.bound_observation_ids):
        return None
    return next((link for link in divider.connected_optical.nested_ends if link.ordinal == ordinal
                 and link.bound_end == end.observation_id and link.band_id == band.observation_id
                 and (link.measured_end, link.next_start) ==
                 (band.left_edge_observation_id, band.right_edge_observation_id)), None)


def _extent(*edges):
    spans = [v for edge in edges for v in (edge.effective_full_position_interval_px,
             edge.position_protection_interval_px) if v is not None]
    return FiniteInterval(min(x.minimum for x in spans), max(x.maximum for x in spans))


def measure_nested_end(site, edges, bands, measurements, roles):
    ordinal, binding, band = site
    if (band.evidence_state != BoundaryEvidenceState.SUPPORT or band.native_gap_bound is not None
            or band.measurement_basis != SeparatorBandMeasurementBasis.DIRECT_TRACE
            or band.material_polarity != SeparatorMaterialPolarity.DARK or band.gap_interval_px.minimum <= 0.):
        return None
    by_id = {e.observation_id: e for e in edges}
    subset = by_id.get(binding.observation_id)
    parent, start = by_id.get(band.left_edge_observation_id), by_id.get(band.right_edge_observation_id)
    if (len(by_id) != len(edges) or not subset or not parent or not start
            or subset.raw_evidence_group_id is None or start.raw_evidence_group_id is not None
            or {e.observation_id for e in edges if e.raw_evidence_group_id == subset.raw_evidence_group_id}
               != {parent.observation_id, subset.observation_id}
            or (band.left_run_id, band.right_run_id) != (parent.run_id, start.run_id)
            or any(b is not band and start.observation_id in (b.left_edge_observation_id, b.right_edge_observation_id)
                   and (b.left_edge_observation_id in (parent.observation_id, subset.observation_id)
                     or b.right_edge_observation_id in (parent.observation_id, subset.observation_id)) for b in bands)):
        return None
    peaks = set()
    for edge, polarity, role in ((subset, -1, BoundaryRole.END), (parent, -1, BoundaryRole.END),
                                  (start, 1, BoundaryRole.START)):
        if (edge.measurement_basis != BoundaryEdgeMeasurementBasis.DIRECT_TRACE or edge.polarity != polarity
                or edge.evidence_state != BoundaryEvidenceState.SUPPORT or edge.qualified_anchor_roles != (role,)
                or edge.sequence_connection_constraint is not None or edge.physical_line_region is None
                or edge.full_direction_interval_degrees is None or edge.reference_trace_px != subset.reference_trace_px
                or len(edge.trace_coordinates_px) != len(edge.transition_ids)
                or len(set(edge.trace_coordinates_px)) != len(edge.transition_ids)):
            return None
        peaks.update(edge.transition_ids)
    if not set(subset.transition_ids) < set(parent.transition_ids):
        return None
    # Keep the raw measurements in their own query. A covering corridor
    # from another registration is not evidence for this pair of faces.
    rows = {}
    query = None
    for group in measurements:
        for point in group.transitions:
            if point.transition_id not in peaks:
                continue
            if (not group.coverage.complete or point.transition_id in rows or point.query_id != group.query.query_id
                    or query is not None and query is not group.query
                    or roles.positions_by_transition.get(point.transition_id)
                        != (point.trace_coordinate_px, point.physical_position_interval_px)):
                return None
            rows[point.transition_id] = point
            query = group.query
    if query is None or len(rows) != len(peaks):
        return None
    for edge in (subset, parent, start):
        if (independent_spatial_support_count(query.trace_positions_px, edge.trace_coordinates_px)
                != SPATIAL_SUPPORT_REGION_COUNT
                or any(rows[key].trace_coordinate_px != t or rows[key].polarity != edge.polarity
                       for key, t in zip(edge.transition_ids, edge.trace_coordinates_px, strict=True))):
            return None
    right = dict(zip(start.trace_coordinates_px, start.transition_ids, strict=True))
    common = set(parent.trace_coordinates_px)
    if (not common <= right.keys() or len(band.transition_ids) != 2*len(common)
            or set(band.transition_ids) != set(parent.transition_ids) | {right[t] for t in common}):
        return None
    # Even the broadest raw envelope across all original traces must separate.
    left_raw = [rows[key].physical_position_interval_px for key in parent.transition_ids]
    right_raw = [rows[key].physical_position_interval_px for key in start.transition_ids]
    low = min(x.minimum for x in right_raw)-max(x.maximum for x in left_raw)
    high = max(x.maximum for x in right_raw)-min(x.minimum for x in left_raw)
    gap = separator_full_gap_interval(_extent(parent, subset), _extent(start), 1, band.gap_interval_px)
    if low <= 0. or gap.minimum <= 0.:
        return None
    return NestedStripEnd(ordinal, query.query_id, band.observation_id, parent.observation_id, subset.observation_id,
                          start.observation_id, FiniteInterval(low, high), gap, band.gap_interval_px.center)
