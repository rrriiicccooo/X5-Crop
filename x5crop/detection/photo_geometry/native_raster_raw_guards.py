"""Plan bounded native stock reads from the complete registered raw faces."""

from collections import defaultdict
from dataclasses import dataclass, replace
import math

from ...domain import FiniteInterval, ObservationId
from .model import (
    BoundaryRole, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC, QueryPurpose, SPATIAL_SUPPORT_REGION_COUNT,
    independent_spatial_support_count,
)
from .observation_types import BoundaryEdgeMeasurementBasis
from .native_compartment_work import NativeCompartmentStage


@dataclass(frozen=True, slots=True)
class RawDividerGuard:
    left_ids: tuple[ObservationId, ...]
    right_ids: tuple[ObservationId, ...]
    read_interval: tuple[int, int]
    trace_guards: tuple[tuple[int, int, int], ...]
    alternative_trace_guards: tuple[tuple[int, int, int], ...] = ()
    supplemental_transition_ids: tuple[ObservationId, ...] = ()


@dataclass(frozen=True, slots=True)
class RawExteriorFace:
    observation_id: ObservationId
    original_transition_ids: tuple[ObservationId, ...]
    supplemental_transition_ids: tuple[ObservationId, ...]
    exact_front_samples: tuple[tuple[int, int, ObservationId], ...]


def associate_raw_exterior_faces(edges, measurements, traces, coordinates, *, increasing):
    """Associate actual TIFF contacts to unchanged peaks in the same registered query."""
    direct_bases = (BoundaryEdgeMeasurementBasis.DIRECT_TRACE, BoundaryEdgeMeasurementBasis.DIRECT_WITH_AGGREGATE)
    windows = tuple(measurement for measurement in measurements if measurement.coverage.complete
                    and measurement.query.purpose == QueryPurpose.SEQUENCE_ANCHOR_WINDOW
                    and measurement.query.trace_positions_px == traces)
    direct = tuple(point for measurement in windows for point in measurement.transitions)
    broad = tuple(point for measurement in windows for point in measurement.broad_material_transitions)
    records = {point.transition_id: point for point in (*direct, *broad)}
    original = defaultdict(list)
    for is_broad, collection in ((False, direct), (True, broad)):
        for point in collection:
            if not point.physical_position_interval_px.contains(float(coordinates[point.trace_coordinate_px])
                    + (-.5 if increasing else .5)):
                continue
            original[(point.query_id, point.trace_coordinate_px, point.polarity, is_broad)].append(point)
    result = []
    for edge in edges:
        pixels = tuple(records.get(identity) for identity in edge.transition_ids)
        is_broad = edge.measurement_basis == BoundaryEdgeMeasurementBasis.BROAD_MATERIAL_TRACE
        if (not pixels or (not is_broad and edge.measurement_basis not in direct_bases)
                or not edge.qualified_anchor_roles or any(point is None for point in pixels)):
            continue
        queries = {p.query_id for p in pixels}
        if len(queries) != 1:
            continue
        query, = queries
        owned = {p.trace_coordinate_px:p for p in pixels}
        if independent_spatial_support_count(traces, tuple(sorted(owned))) != SPATIAL_SUPPORT_REGION_COUNT:
            continue
        samples, supplement = [], []
        for trace in traces:
            choices = original.get((query, trace, edge.polarity, is_broad), ())
            direct_point = owned.get(trace)
            if direct_point is not None:
                if direct_point not in choices:
                    break
                point = direct_point
            elif len(choices) == 1 and not original.get((query, trace, -edge.polarity, is_broad)):
                point, = choices
                supplement.append(point.transition_id)
            else:
                break
            samples.append((trace, int(coordinates[trace]), point.transition_id))
        if len(samples) == len(traces):
            result.append(RawExteriorFace(edge.observation_id, edge.transition_ids, tuple(supplement), tuple(samples)))
    return tuple(result)


def _literal_guard(left, right, raw_by_edge, traces, *, maximum_gap, source_limits, minimum_regions):
    left_raw, right_raw = raw_by_edge[left], raw_by_edge[right]
    shared = tuple(trace for trace in traces if trace in left_raw and trace in right_raw)
    if independent_spatial_support_count(traces, shared) < minimum_regions:
        return None
    starts = tuple(math.floor(left_raw[trace].maximum) + 1 for trace in shared)
    stops = tuple(math.ceil(right_raw[trace].minimum) for trace in shared)
    if any(not 2 <= stop - start <= maximum_gap for start, stop in zip(starts, stops, strict=True)):
        return None
    first = math.floor(min(row.minimum for row in left_raw.values()))
    past = math.ceil(max(row.maximum for row in right_raw.values()))
    if not source_limits[0] < first < past < source_limits[1]:
        return None
    return RawDividerGuard((left,), (right,), (first, past), tuple(zip(shared, starts, stops, strict=True)))


def plan_original_single_face_guard(edge, query, raw, source_shape, *, maximum_gap):
    """Keep the entire original face and read the side expected to contain stock."""
    from .template_photo_support import native_sequence_projection

    if (edge.measurement_basis not in (BoundaryEdgeMeasurementBasis.DIRECT_TRACE,
                                       BoundaryEdgeMeasurementBasis.DIRECT_WITH_AGGREGATE)
            or edge.polarity not in (-1, 1) or edge.physical_line_region is None
            or edge.full_direction_interval_degrees is None):
        return None
    points = tuple(raw.get(identity) for identity in edge.transition_ids)
    traces = query.trace_positions_px
    if (len(points) != len(traces) or any(point is None or point.polarity != edge.polarity for point in points)
            or len({point.query_id for point in points}) != 1):
        return None
    positions = {point.trace_coordinate_px: point.physical_position_interval_px for point in points}
    if tuple(sorted(positions)) != traces:
        return None
    window = min(math.floor(maximum_gap), SPEC.broad_material_window_px(query.boundary_axis_scale_px_per_mm.maximum))
    normal, transverse = source_shape
    # This read needs one enclosing interval, not a separate cut in every
    # column. Include both ends of the complete native transverse domain.
    boundary = native_sequence_projection(
        edge.effective_full_position_interval_px, edge.full_direction_interval_degrees,
        edge.reference_trace_px, edge.physical_line_region, FiniteInterval(0., float(transverse - 1)),
    )
    first = math.floor(boundary.minimum) - 2 * window
    past = math.ceil(boundary.maximum) + 2 * window + 1
    if window < 2 or not 0 < first < past < normal:
        return None
    enters_stock = edge.polarity < 0
    identity = (edge.observation_id,)
    left, right = (identity, ()) if enters_stock else ((), identity)
    guards = tuple((trace, math.floor(positions[trace].minimum) - (0 if enters_stock else window),
                    math.ceil(positions[trace].maximum) + (window if enters_stock else 0)) for trace in traces)
    return RawDividerGuard(left, right, (first, past), guards)


def attach_registered_face_peers(guards, edges, resolutions, raw, traces, budget):
    singles = sum(bool(g.left_ids) != bool(g.right_ids) for g in guards)
    if not singles:
        return guards
    count = singles*(len(resolutions)+1)
    visits, storage = 4096+128*count*(len(traces)+1), 8192+256*count
    if not budget.reserve(NativeCompartmentStage.MATERIAL_FACE_PLAN, visits, storage, retain=storage):
        return ()
    return tuple(registered_single_face_peers(g, edges, resolutions, raw) for g in guards)


def registered_single_face_peers(guard, edges, resolutions, raw):
    """Attach corroborating original measurements, without changing any sampled position."""
    if bool(guard.left_ids) == bool(guard.right_ids) or len(guard.left_ids + guard.right_ids) != 1:
        return guard
    identity, = guard.left_ids or guard.right_ids
    direct = edges[identity]
    rows = {raw[key].trace_coordinate_px: raw[key] for key in direct.transition_ids}
    accepted = set()
    for row in resolutions:
        if row.final_edge_observation_id != identity or row.compatible_existing_edge_ids != (identity,):
            continue
        peer = edges[row.support_observation_id]
        if (peer.polarity != direct.polarity or not peer.transition_ids
                or peer.measurement_basis not in (BoundaryEdgeMeasurementBasis.BROAD_MATERIAL_TRACE,
                                                  BoundaryEdgeMeasurementBasis.CROSS_HEIGHT_AGGREGATE)
                or peer.physical_line_region is None or peer.full_direction_interval_degrees is None):
            continue
        for key in peer.transition_ids:
            point = raw.get(key)
            parent = None if point is None else rows.get(point.trace_coordinate_px)
            if (parent is None or parent.query_id != point.query_id or point.polarity != direct.polarity
                    or point.physical_position_interval_px.maximum < parent.physical_position_interval_px.minimum
                    or point.physical_position_interval_px.minimum > parent.physical_position_interval_px.maximum):
                break
        else:
            accepted.add(peer.observation_id)
    if not accepted:
        return guard
    ids = (identity, *sorted(accepted, key=str))
    return replace(guard, left_ids=ids) if guard.left_ids else replace(guard, right_ids=ids)


def _combine_group(group, raw_by_edge, traces, *, maximum_gap, original_rows=None, source_queries=None,
                   alternative_budget=None):
    left_ids = tuple(sorted({identity for guard in group for identity in guard.left_ids}))
    right_ids = tuple(sorted({identity for guard in group for identity in guard.right_ids}))
    by_side = []
    for identities in (left_ids, right_ids):
        positions = defaultdict(list)
        for identity in identities:
            for trace, row in raw_by_edge[identity].items():
                positions[trace].append(row)
        by_side.append(positions)
    left, right = by_side
    shared = tuple(trace for trace in traces if trace in left and trace in right)
    if independent_spatial_support_count(traces, shared) != SPATIAL_SUPPORT_REGION_COUNT:
        return None
    starts = tuple(math.floor(max(interval.maximum for interval in left[trace])) + 1 for trace in shared)
    stops = tuple(math.ceil(min(interval.minimum for interval in right[trace])) for trace in shared)
    first = min(item.read_interval[0] for item in group)
    past = max(item.read_interval[1] for item in group)
    if any(not 2 <= stop - start <= maximum_gap for start, stop in zip(starts, stops, strict=True)):
        if original_rows is None:
            return None
        queries = frozenset(query for identity in left_ids for query in source_queries[identity]) & frozenset(
            query for identity in right_ids for query in source_queries[identity])
        literal, supplements = _alternative_trace_guards(
            group, left, right, traces, original_rows, queries, first, past, maximum_gap, alternative_budget)
        if not literal:
            return None
        by_trace = defaultdict(list)
        for trace, low, high in literal:
            by_trace[trace].append((low, high))
        hulls = tuple((trace, min(low for low, _ in intervals), max(high for _, high in intervals))
                      for trace, intervals in by_trace.items())
        return RawDividerGuard(left_ids, right_ids, (first, past), hulls, literal, supplements)
    return RawDividerGuard(left_ids, right_ids, (first, past), tuple(zip(shared, starts, stops, strict=True)))


def _alternative_trace_guards(group, left, right, traces, original_rows, queries, first, past, maximum_gap, budget):
    intervals = tuple(region for item in group for region in item.trace_guards)
    covered = {trace for trace, _, _ in intervals}
    missing = tuple(trace for trace in traces if trace not in covered)
    if len(missing) > SPEC.maximum_missing_lattice_steps:
        return (), ()
    supplemental = []
    for trace in missing:
        left_rows, right_rows = left.get(trace, ()), right.get(trace, ())
        if bool(left_rows) == bool(right_rows):
            return (), ()
        missing_left = not left_rows
        peers = original_rows.get((trace, -1 if missing_left else 1), ())
        supplemental.append((trace, missing_left, peers, right_rows if missing_left else left_rows))
    window_count = len(intervals) + sum(len(peers) * len(present) for _, _, peers, present in supplemental)
    retained = 4096 + 128 * (window_count + len(traces))
    if not budget.reserve(NativeCompartmentStage.GUARDED_PARTITION_PLAN,
                          4096 + 256 * (window_count + len(traces)), retained, retain=retained):
        return (), ()
    literal = defaultdict(set)
    supplements = set()
    for trace, low, high in intervals:
        literal[trace].add((low, high))
    for trace, missing_left, peers, present_rows in supplemental:
        for point in peers:
            if point.query_id not in queries:
                continue
            for present in present_rows:
                missing = point.physical_position_interval_px
                before, after = (missing, present) if missing_left else (present, missing)
                low, high = math.floor(before.maximum) + 1, math.ceil(after.minimum)
                if first <= low < high <= past and 2 <= high-low <= maximum_gap:
                    literal[trace].add((low, high))
                    supplements.add(point.transition_id)
        if not literal[trace]:
            return (), ()
    return (tuple((trace, low, high) for trace in traces for low, high in sorted(literal[trace])),
            tuple(sorted(supplements, key=str)))


def guarded_divider_hits_original_intervals(material, guard):
    """Check each original trace against its separate permitted windows."""
    if not guard.alternative_trace_guards:
        return True
    first = guard.read_interval[0]
    hits = {trace for trace, low, high in guard.alternative_trace_guards
            if material[low-first:high-first, trace].any()}
    return hits == {trace for trace, _, _ in guard.trace_guards}


def plan_raw_divider_guards(edges, original_pairs, raw, traces, *, source_limits, direction, maximum_gap,
                            local_pairs=(), aliases=None, alternative_budget=None):
    """Retain every compatible raw face in each continuous stock search window."""
    by_id = {edge.observation_id: edge for edge in edges}
    raw_by_edge = {}
    source_queries = {} if alternative_budget is not None else None
    for edge in edges:
        points = tuple(raw.get(identity) for identity in edge.transition_ids)
        if not points or any(point is None for point in points):
            continue
        rows = {point.trace_coordinate_px: point.physical_position_interval_px for point in points}
        if len(rows) == len(points):
            raw_by_edge[edge.observation_id] = rows
            if source_queries is not None:
                source_queries[edge.observation_id] = frozenset(point.query_id for point in points)
    original_rows = None
    if alternative_budget is not None:
        original_rows = defaultdict(list)
        for point in raw.values():
            original_rows[(point.trace_coordinate_px, point.polarity)].append(point)
    left_role, right_role = (BoundaryRole.END, BoundaryRole.START) if direction > 0 else (
        BoundaryRole.START, BoundaryRole.END)
    broad = tuple(edge for edge in edges if edge.observation_id in raw_by_edge
                  and edge.measurement_basis == BoundaryEdgeMeasurementBasis.BROAD_MATERIAL_TRACE)
    raw_pairs = {(left.observation_id, right.observation_id) for left in broad for right in broad
                 if left.polarity == -1 and right.polarity == 1
                 and left_role in left.qualified_anchor_roles and right_role in right.qualified_anchor_roles
                 and 0 < right.canonical_position_px - left.canonical_position_px <= maximum_gap}
    raw_pairs.update(original_pairs)
    planned = tuple(guard for a, b in sorted(raw_pairs) if a in raw_by_edge and b in raw_by_edge
                    and by_id[a].polarity == -1 and by_id[b].polarity == 1
                    if (guard := _literal_guard(a, b, raw_by_edge, traces, maximum_gap=maximum_gap,
                        source_limits=source_limits, minimum_regions=SPATIAL_SUPPORT_REGION_COUNT)) is not None)
    ordered = sorted(planned, key=lambda guard: guard.read_interval)
    clusters = []
    current_past = 0
    for guard in ordered:
        start, stop = guard.read_interval
        if start >= current_past:
            clusters.append([])
        clusters[-1].append(guard)
        current_past = max(current_past, stop)
    # A local pair can contribute to an existing bounded read, but never
    # creates its own source divider. The source pixels must close the join.
    partial = tuple(guard for a, b in local_pairs if a in raw_by_edge and b in raw_by_edge
                    and by_id[a].polarity == -1 and by_id[b].polarity == 1
                    if (guard := _literal_guard(a, b, raw_by_edge, traces, maximum_gap=maximum_gap,
                                                source_limits=source_limits, minimum_regions=1)) is not None)
    remaining_alternatives = 4 * (len(by_id) + len(original_pairs) + len(local_pairs) + 1)**2
    remaining_alternatives -= len(clusters) * len(partial)
    if remaining_alternatives < 0:
        return ()
    final = []
    for cluster in clusters:
        first = min(guard.read_interval[0] for guard in cluster)
        past = max(guard.read_interval[1] for guard in cluster)
        cluster.extend(guard for guard in partial if guard.read_interval[0] < past and first < guard.read_interval[1])
        if aliases:
            relevant = tuple((left, right) for guard in cluster for left in guard.left_ids for right in guard.right_ids)
            extended = set()
            for left, right in relevant:
                left_ids = {left} | aliases.get(left, set())
                right_ids = {right} | aliases.get(right, set())
                remaining_alternatives -= len(left_ids) * len(right_ids)
                if remaining_alternatives < 0:
                    return ()
                extended.update((a, b) for a in left_ids for b in right_ids)
            cluster.extend(guard for a, b in sorted(extended) if a in raw_by_edge and b in raw_by_edge
                           and by_id[a].polarity == -1 and by_id[b].polarity == 1
                           if (guard := _literal_guard(a, b, raw_by_edge, traces, maximum_gap=maximum_gap,
                                                       source_limits=source_limits, minimum_regions=1)) is not None)
        final.append(_combine_group(cluster, raw_by_edge, traces, maximum_gap=maximum_gap,
                                    original_rows=original_rows, source_queries=source_queries,
                                    alternative_budget=alternative_budget))
    return tuple(final)
