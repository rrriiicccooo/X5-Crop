"""Connect an independently assigned photo sequence to the stock and both scanner rails."""

from dataclasses import dataclass, replace
import math

from ...domain import FiniteInterval, ObservationId
from .line_observations import PhysicalLineRegion
from .model import BoundaryEvidenceState, SPATIAL_SUPPORT_REGION_COUNT, independent_spatial_support_count
from .native_clipped_optical_ordinals import _read_rgb, _rgb_bytes
from .native_compartment_work import NativeCompartmentStage as Stage
from .native_contact_separator import _observe_stock_color, reserve_spectral_contact_core, spectral_contact_core_preflight
from .native_material_compartments import NativeMaterialPartition
from .native_optical_compartments import (
    OpticalStockCorePlan, optical_compartment_intervals, optical_compartment_rail_connections,
    optical_compartment_rail_plan, optical_stock_wall, optical_terminal_columns, optical_terminal_limits,
    reserve_optical_compartment_prefixes, reserve_optical_compartment_terminals,
)
from .native_optical_exterior import (
    _original_prefix_lengths, _signed_cuts, replay_optical_prefix_lengths, replay_optical_signed_cuts,
)
from .native_reserved_leader import (
    ReservedStockPrefix, confirmed_picture_sequence, measure_picture_extremes, measure_reserved_prefix,
)
from .native_scan_sections import ConnectedRailCells, ScanSection, scan_sections
from .native_bracketed_size import BracketedPhotoSize, measure_bracketed_size
from .native_scoped_optical_coverage import _normal_interval
from .native_separator_face_extension import _original_face
from .native_stock_partition import stock_divider_core_interval
from .observation_types import BoundaryEdgeMeasurementBasis


@dataclass(frozen=True, slots=True)
class InteriorStockAnchor:
    """Source registration after counting a separately reserved leader slot."""

    ordinal: int
    observation_id: ObservationId
    polarity: int
    transition_ids: tuple[ObservationId, ...]
    region: PhysicalLineRegion


def _interior_anchors(parts, spans, edges, raw, traces, work):
    """Bind raw points to real compartments before using any candidate fit."""
    if len(parts) < 4 or len(spans) != len(parts)+1:
        return ()
    samples = sum(len(e.transition_ids) for e in edges)
    sites = len(parts)*(1+len(traces)+len(edges)+samples)
    retain = 4096+512*len(edges)+128*samples
    visits, peak = 8192+128*sites, retain+16384+256*(len(traces)+samples)
    if (visits > work.remaining_visits or peak > work.remaining_bytes
            or not work.reserve(Stage.STOCK_OPTICAL_PLAN, visits, peak, retain=retain)):
        return ()
    # A direct edge may have acquired a material constraint afterwards.
    # Only its original same-query traces can register it, never the aggregate.
    bases = (BoundaryEdgeMeasurementBasis.DIRECT_TRACE, BoundaryEdgeMeasurementBasis.DIRECT_WITH_AGGREGATE)
    result = []
    for part in parts[1:-1]:
        # The physical partition still begins at the first visible photograph.
        # Neither the extra exposure nor its shared contact can be an anchor.
        region = dict(part.original_trace_bounds)
        extent = spans[part.ordinal]
        if not part.witness_indices or tuple(region) != traces:
            continue
        for edge in edges:
            span = edge.effective_full_position_interval_px
            if (edge.measurement_basis not in bases
                    or edge.evidence_state != BoundaryEvidenceState.SUPPORT
                    or edge.physical_line_region is None or edge.sequence_connection_constraint is not None
                    or not extent.minimum <= span.minimum <= span.maximum <= extent.maximum
                    or not edge.transition_ids or len(set(edge.transition_ids)) != len(edge.transition_ids)):
                continue
            face = _original_face(edge, raw)
            if face is not None and all(r.trace_px in region and
                    region[r.trace_px].minimum <= r.position_px.minimum <= r.position_px.maximum
                    <= region[r.trace_px].maximum for r in face.rays):
                result.append(InteriorStockAnchor(part.ordinal+1, edge.observation_id, edge.polarity,
                                                  edge.transition_ids, edge.physical_line_region))
    return tuple(result)


@dataclass(frozen=True, slots=True)
class LiteralStockCoverage:
    scanner_id: ObservationId
    first_photo_id: ObservationId
    stock_span: tuple[int, int]
    head_core: tuple[int, int]
    head_rgb_hex: str
    divider_intervals: tuple[tuple[int, int], ...]
    signed_full_edges: tuple[ObservationId, ...]
    rail_medians: tuple[tuple[str, ...], tuple[str, ...]] = ((), ())
    terminal_columns: tuple[str, ...] = ()
    prefix_masks: tuple[tuple[str, ...], tuple[str, ...]] = ((), ())
    intervals: tuple[tuple[FiniteInterval, FiniteInterval], ...] = ()
    reserved: ReservedStockPrefix | None = None
    measured_size: BracketedPhotoSize | None = None
    sections: tuple[ScanSection | None, ...] = ()
    interior_anchors: tuple[InteriorStockAnchor, ...] = ()

    def __post_init__(self):
        first, past = self.head_core
        if (not self.scanner_id or not self.first_photo_id or self.scanner_id == self.first_photo_id
                or not 0 < self.stock_span[0] <= first < past <= self.stock_span[1]
                or not self.head_rgb_hex or len(self.divider_intervals) < 2
                or self.scanner_id not in self.signed_full_edges
                or len(set(self.signed_full_edges)) != len(self.signed_full_edges)
                or any(a[1] >= b[0] or b[0] >= b[1] for a, b in zip(
                    (self.stock_span, *self.divider_intervals[:-1]), self.divider_intervals, strict=True))
                or bool(self.intervals) != all(self.prefix_masks)
                or self.measured_size is not None and self.reserved is None
                or self.interior_anchors and (not self.sections or self.reserved is None
                    or len({a.observation_id for a in self.interior_anchors}) != len(self.interior_anchors)
                    or any(not 2 < a.ordinal < len(self.intervals) or a.polarity not in (-1, 1)
                           or not a.transition_ids for a in self.interior_anchors))
                or self.sections and (self.measured_size is None or self.measured_size.rim is None
                    or self.measured_size.rim.measured_height_px is None or len(self.sections) != len(self.intervals)
                    or any(self.sections[:2]) or self.sections[-1] is not None or not any(self.sections[2:-1]))
                or self.intervals and (not all(self.rail_medians) or len(self.terminal_columns) != 2
                    or len(self.intervals) != 1 + len(self.divider_intervals) + int(self.reserved is not None))
                or self.reserved is not None and (not self.intervals
                    or self.reserved.last_start_id not in self.signed_full_edges
                    or self.reserved.last_start_id in (self.scanner_id, self.first_photo_id)
                    or self.reserved.last_start_px.minimum <= self.divider_intervals[-1][1]-.5
                    or self.intervals[-1][0].maximum != self.reserved.scan_limits[1]-.5
                    or self.intervals[0][0].maximum < self.stock_span[1]-.5)):
            raise ValueError('literal film coverage lost the leader, divider sequence or scan exterior')


@dataclass(frozen=True, slots=True)
class LiteralStockPartition:
    source_id: str
    query_id: str
    direction: int
    partition: NativeMaterialPartition
    raw_positions: tuple[tuple[ObservationId, int, FiniteInterval], ...]
    coverage: LiteralStockCoverage

    @property
    def divider_intervals(self):
        return self.coverage.divider_intervals


def literal_stock_partition(divider):
    optical = None if divider is None else divider.connected_optical
    if (optical is None or optical.literal_coverage is None or not optical.literal_coverage.intervals
            or optical.literal_coverage.reserved is not None
            or divider.partition.unassigned or len(optical.ordered_literal_origins) != 1
            or len(optical.literal_coverage.intervals) != len(divider.partition.compartments)):
        return None
    return LiteralStockPartition(divider.source_id, divider.query_id, divider.roles.direction,
        divider.partition, divider.roles.raw_position_records, optical.literal_coverage)


def literal_role_position(fit, role, extent, stock):
    """Distinguish a material-centre protection from the original signed face it protects."""
    from .template_model import SeparatorRelation

    own = fit.role_bindings[role]
    full = own.full_position_interval_px
    if extent.contains(full.minimum) and extent.contains(full.maximum):
        return full
    ordinal = (role+1)//2
    if not 1 <= ordinal < fit.template.count or fit.template.direction != 1:
        return None
    relation = next((r for r in fit.adjacency_relations if r.relation_ordinal == ordinal), None)
    if (not isinstance(relation, SeparatorRelation) or not relation.is_measured
            or relation.signed_gap_interval_px.minimum <= 0):
        return None
    end, start = fit.role_bindings[2*ordinal-1:2*ordinal+1]
    if (end is None or start is None or end.evidence_group_id != start.evidence_group_id
            or (end.observation_id, start.observation_id, end.evidence_group_id) != (
                relation.end_edge_observation_id, relation.next_start_edge_observation_id,
                relation.separator_band_observation_id)):
        return None
    pair = []
    for binding in (end, start):
        line = binding.line_evidence
        if (line is None or line.physical_line_region is None or line.observation_id != binding.observation_id
                or line.sequence_connection_constraint is not None
                or line.physical_position_offset_px != FiniteInterval.exact(0.)):
            return None
        pair.append(line.physical_line_region.project(line.reference_trace_px))
    left, right = pair
    first, past = stock.divider_intervals[ordinal-1]
    if not (left.maximum < first-.5 < past-.5 < right.minimum
            and end.full_position_interval_px.maximum <= past-.5
            and start.full_position_interval_px.minimum >= first-.5):
        return None
    # No modification to full_position_interval_px or the original output hull.
    return left if role % 2 else right


def plan_literal_leader(query, edges, raw, template, work):
    """Only open the head of the stripe scan for two independently signed physical fronts."""
    traces = query.trace_positions_px
    size = len(edges) * (len(traces)+1+len(edges).bit_length()) + sum(len(e.transition_ids) for e in edges)
    if (template.count < 3 or template.direction != 1 or not traces
            or not work.reserve(Stage.STOCK_OPTICAL_PLAN, 8192+256*size, 16384+512*size)):
        return None
    candidates, signed = [], []
    lattice = frozenset(traces)
    for edge in edges:
        if (edge.measurement_basis != BoundaryEdgeMeasurementBasis.DIRECT_TRACE
                or edge.evidence_state != BoundaryEvidenceState.SUPPORT or edge.physical_line_region is None
                or edge.sequence_connection_constraint is not None or edge.polarity not in (-1, 1)
                or not set(edge.trace_coordinates_px).issubset(lattice)
                or len(edge.trace_coordinates_px) <= len(traces)//2
                or independent_spatial_support_count(traces, edge.trace_coordinates_px) != SPATIAL_SUPPORT_REGION_COUNT):
            continue
        face = _original_face(edge, raw)
        if face is not None:
            candidates.append((edge.canonical_position_px, face))
            if edge.trace_coordinates_px == traces:
                signed.append(edge.observation_id)
    if len(candidates) < 2:
        return None
    candidates.sort(key=lambda item: item[0])
    (_, outside), (_, inside) = candidates[:2]
    if ((outside.polarity, inside.polarity) != (-1, 1)
            or tuple(ray.trace_px for ray in outside.rays) != traces
            or len({r.transition_id for face in (outside, inside) for r in face.rays})
                != len(outside.rays) + len(inside.rays)):
        return None
    start = max(r.position_px.maximum for r in outside.rays)
    stop = min(r.position_px.minimum for r in inside.rays)
    if (not 0 < start < stop - template.frame_width_px.minimum
            or len(set(signed)) != len(signed)
            or len(candidates) > 2 and candidates[2][0] <= max(r.position_px.maximum for r in inside.rays)):
        return None
    return outside, inside, start, stop, tuple(signed)


def measure_literal_coverage(source, shape, query, kernels, leader, runs, walls, cores, stock, hull, partition,
                             roles, work, *, replay=None, prefix_inputs=None):
    """Keep failed reads too. A stripe run only schedules a full new stock crossing and two rail tracks."""
    if (leader is None or partition.unassigned or len(walls) < 2 or len(walls)+1 != len(partition.compartments)
            or any(not hasattr(wall, 'sides') for wall in walls)):
        return None
    outside, inside, start, stop, signed = leader
    short, broad, gap = kernels
    count = len(partition.compartments)
    size = len(roles.raw_position_records) + len(roles.original_witnesses) + len(runs) + len(signed)
    # Includes both possible finalization passes, all role lookups and interval checks.
    keep = 8192 + 1024*count + 64*len(signed)
    if not work.reserve(Stage.STOCK_OPTICAL_PLAN, 8192+512*(count+1)*(size+count),
                        keep + 16384+512*(size+count), retain=keep):
        return None
    if any({roles.original_witnesses[i][1] for i in part.witness_indices} != set(range(SPATIAL_SUPPORT_REGION_COUNT))
           for part in partition.compartments):
        return None
    matches = [(a, b) for a, b in runs if 0 < a-.5 <= start < stop <= b-.5 < walls[0].first-.5]
    if len(matches) != 1:
        return None
    span, = matches
    # Read an entire original core before the earliest possible photo front.
    # Do not use the estimated pitch, current placement or a requested window.
    past = math.floor(stop+.5)-broad-gap
    left, right = stock_divider_core_interval(query, (0, past))
    size = right-left
    first = past-size
    if (first <= start+gap or size < short
            or any(roles.original_witnesses[i][0].top < past for i in partition.compartments[0].witness_indices)):
        return None
    core = OpticalStockCorePlan(shape, (first, past), query.trace_positions_px, short, kernels)
    if not spectral_contact_core_preflight(core, hull, work):
        return None
    held = reserve_spectral_contact_core(core, work)
    if source is None and replay is None:
        raise ValueError('literal stock scan omitted its original head crossing')
    rgb = source[first:past] if source is not None else _read_rgb(replay.head_rgb_hex, (size, shape[1]))
    result = LiteralStockCoverage(outside.observation_id, inside.observation_id, span, (first, past),
                                  _rgb_bytes(rgb), tuple(cores), signed)
    classified, _ = _observe_stock_color(rgb, hull, work, held)
    if classified is None:
        return result
    head = optical_stock_wall(core, rgb, classified, work, include_exact_rails=True, retain_connected_contacts=True)
    if head is None or any(not head.original_stock_columns[0] <= t < head.original_stock_columns[1]
                           for t in query.trace_positions_px):
        return result
    sequence = (head, *walls)
    plan = optical_compartment_rail_plan(shape, query.boundary_axis, work.source_id, query.lane_id,
                                        stock.observation_id, sequence, kernels)
    # Seven original rays per tile, keeping the three original quartile sites.
    # Fit one connected component per side through every stock crossing.
    sites = plan.cell_count * sum(plan.row_counts)
    retain = 16384 + 16*sites + 256*len(sequence)
    if (plan.cell_stride < 8 or plan.cell_count < 3 or sum(plan.row_counts) >= shape[1]
            or not work.reserve(Stage.STOCK_OPTICAL_RAILS, plan.rail_value_visit_bound + 512*sites,
                plan.temporary_byte_bound + 128*sites + retain, retain=retain)):
        return result
    if source is not None:
        pixels = source.transpose(1, 0, 2)
        medians = ([], [])
        masks = tuple(_signed_cuts(side, plan, rows, observed_medians=record, subdivisions=8)
            for side, rows, record in zip((pixels, pixels[::-1]), plan.row_counts, medians, strict=True))
    else:
        medians = replay.rail_medians
        masks = tuple(replay_optical_signed_cuts(record, plan, rows)
            for record, rows in zip(medians, plan.row_counts, strict=True))
    result = replace(result, rail_medians=tuple(map(tuple, medians)))
    connection = optical_compartment_rail_connections(plan, sequence, masks)
    if connection is None:
        return result
    contacts, cuts = connection
    original_first = contacts[0]
    if prefix_inputs is not None:
        contacts = (original_first + plan.cell_stride, contacts[1])
    if not reserve_optical_compartment_terminals(plan, contacts, work):
        return result
    codes = optical_terminal_columns(pixels, contacts) if source is not None else replay.terminal_columns
    result = replace(result, terminal_columns=codes)
    measured = optical_terminal_limits(plan, contacts, codes)
    if measured is None:
        return result
    (low, high), _ = measured
    scan_start = low if prefix_inputs is None else original_first
    if not (scan_start-.5 <= min(r.position_px.minimum for r in outside.rays) and high > cores[-1][1]
            and all(roles.original_witnesses[i][0].bottom <= high for i in partition.compartments[-1].witness_indices)):
        return result
    # Keep the entire leading core and all columns through the far scanner end.
    plan, spans = optical_compartment_intervals(plan, partition, (first, high))
    reserved = None
    if prefix_inputs is not None:
        template, edges, raw, measurements, profile, occupancy, geometry, cross_traces, stock_colors = prefix_inputs
        if (not 0 < original_first <= low <= start or low-gap < original_first
                or not high < contacts[1]+plan.cell_stride
                or len(runs) != len(walls)+1 or span != runs[0]
                or any(s.maximum-s.minimum >= 2*template.frame_width_px.minimum for s in spans)):
            return result
        reserved = measure_reserved_prefix(source, shape, query, template, edges, raw, measurements, hull,
            walls[-1], profile, (low, high), plan, work, None if replay is None else replay.reserved)
        if reserved is None or reserved.last_start_id not in signed:
            return result
        rays = measure_picture_extremes(source, shape, occupancy, query, stock, plan, geometry, past, work,
            None if replay is None else replay.reserved.scene_rays)
        if not confirmed_picture_sequence(rays, template, shape, reserved, work):
            return result
        entry = next(e for e in edges if e.observation_id == outside.observation_id)
        if entry.physical_line_region is None:
            return result
        bounds = (entry.full_position_interval_px, entry.effective_full_position_interval_px,
                  *(r.position_px for r in outside.rays),
                  *(entry.physical_line_region.project(t) for t in (-.5, shape[1]-.5)))
        entry_span = FiniteInterval(min(p.minimum for p in bounds), max(p.maximum for p in bounds))
        reserved = replace(reserved, scene_rays=rays, scanner_entry_px=entry_span)
        # Both slots keep the unresolved interface, including all original
        # peak intervals. A dark prefix has no observed exposure end of its own.
        edge = next(e for e in edges if e.observation_id == inside.observation_id)
        if edge.physical_line_region is None:
            return result
        ceiling = max(span[1]-.5, *(r.position_px.maximum for r in inside.rays),
                      *(edge.physical_line_region.project(t).maximum for t in (-.5, shape[1]-.5)))
        if ceiling >= walls[0].first-.5:
            return result
        spans = (FiniteInterval(low-gap-.5, ceiling), *spans)
        # Cover every column, including the interiors of the stock walls.
        # Beyond the two terminals the full columns are already exterior.
        plan = replace(plan, protected_trace_windows=((low-gap, high),))
    if not reserve_optical_compartment_prefixes(plan, work):
        return result
    if source is not None:
        records = ([], [])
        prefixes = tuple(_original_prefix_lengths(pixels, rail, plan.exterior_rgb_maximum,
            plan.protected_trace_windows, reverse, observed_masks=record)
            for reverse, rail, record in zip((False, True), plan.rails, records, strict=True))
    else:
        records = replay.prefix_masks
        prefixes = tuple(replay_optical_prefix_lengths(record, rail, plan)
            for record, rail in zip(records, plan.rails, strict=True))
    if reserved is None:
        intervals = tuple((span, _normal_interval(plan, cuts, prefixes, window))
                          for span, window in zip(spans, plan.protected_trace_windows, strict=True))
    else:
        normal = _normal_interval(plan, cuts, prefixes, plan.protected_trace_windows[0])
        intervals = tuple((span, normal) for span in spans)
    result = replace(result, prefix_masks=tuple(map(tuple, records)), intervals=intervals, reserved=reserved)
    if reserved is None:
        return result
    size = measure_bracketed_size(source, shape, query, template, cross_traces, plan, hull, stock_colors, result, work,
                                  None if replay is None else replay.measured_size)
    sections = ()
    if size is not None and size.rim is not None and size.rim.measured_height_px is not None:
        # Both sides must reach the entire tile. The outermost tile on each
        # end can be a bend where only one of the rails remains connected.
        stride = plan.cell_stride
        rails = ConnectedRailCells(original_first+stride, contacts[1]-stride, stride, cuts)
        measured = scan_sections(work, template, shape, spans, prefixes, gap, joined=(0, 1), rails=rails)
        # The missing divider and the last photo retain the whole scan.
        if any(measured[2:-1]):
            sections = (None, None, *measured[2:-1], None)
    anchors = (_interior_anchors(partition.compartments, spans, edges, raw, query.trace_positions_px, work)
               if sections else ())
    return replace(result, measured_size=size, sections=sections, interior_anchors=anchors)
