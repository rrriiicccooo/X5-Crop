"""Independently measured photograph ordinals from TIFF exterior and raw stock guards."""

from dataclasses import dataclass, replace
from functools import cached_property
import math

import numpy as np
from scipy.ndimage import label

from ...domain import Box, FiniteInterval, ObservationId
from ..evidence.content_occupancy_model import CONTENT_OCCUPANCY_MEASUREMENT_SPEC as CONTENT
from .model import BoundaryAxis, NATIVE_CODE, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC, spatial_support_region_index
from .native_aperture_raster import RasterDividerPlan, _material_bands, _read_stock, _scene_cells
from .native_aperture_terminals import NativeTerminalSceneWitness, TerminalReadPlan, _scene_witnesses
from .native_compartment_work import NativeCompartmentStage
from .native_curved_aperture import CurvedApertureAttempt, observe_curved_aperture
from .native_film_material import NativeFilmMaterialReference
from .native_guarded_exterior import GuardedMeasuredTerminalFront, GuardedSourceExterior, observe_guarded_exterior_read
from .native_guarded_material_faces import (
    GuardedMaterialFaceRead, measure_guarded_raster_width, observe_guarded_material_faces,
)
from .native_guarded_raster_height import GuardedRasterHeightRead, measure_guarded_raster_height
from .native_guarded_terminal_width import measure_guarded_terminal_width
from .native_guarded_terminal_height import measure_guarded_terminal_height
from .native_guarded_terminal_exterior import TerminalExteriorCoverage, measure_terminal_exterior
from .native_guarded_scene_rays import GuardedSceneRay, measure_guarded_scene_rays
from .native_guarded_source_protection import GuardedSourceProtection, measure_guarded_source_protection
from .native_guarded_leader import GuardedLeaderSequence, measure_guarded_leader
from .native_material_compartments import NativeMaterialPartition, observe_material_partition
from .native_material_direct_rails import GuardedRasterColorRead, NativeMaterialRasterJoin, observe_guarded_raster_divider
from .native_ordinal_role_evidence import NativeOrdinalRoleEvidence
from .native_photo_material_membership import _pack
from .native_raster_raw_guards import (
    RawDividerGuard, RawExteriorFace, associate_raw_exterior_faces, plan_original_single_face_guard, plan_raw_divider_guards,
    guarded_divider_hits_original_intervals, attach_registered_face_peers,
)
from .native_source_material_reference import (
    capture_source_exterior_rgb, source_exterior_front_coordinates, source_exterior_palette,
)
from .native_stock_color_index import reserve_stock_index, stock_blue_limits
from .observation_types import NativeSourceExteriorSupport
from .template_frame_width import NativeCompartmentWidthEvidence


@dataclass(frozen=True, slots=True)
class GuardedRasterTerminalFront:
    plan: TerminalReadPlan
    exterior: NativeSourceExteriorSupport
    original_faces: tuple[RawExteriorFace, ...]
    exterior_mask_hex: str

    def __post_init__(self):
        if (not self.original_faces or self.exterior.exact_front_samples != self.original_faces[0].exact_front_samples
                or self.plan.normal_interval != self.exterior.normal_read_interval
                or self.plan.exterior_rail_width != self.exterior.trace_rail_depth
                or self.plan.increasing_side != self.exterior.side_increasing):
            raise ValueError('guarded terminal lost its original source face and read')

    @property
    def contacts(self):
        return tuple((trace, position) for trace, position, _ in self.exterior.exact_front_samples)


@dataclass(frozen=True, slots=True)
class GuardedRasterTerminal:
    front: GuardedRasterTerminalFront | GuardedMeasuredTerminalFront
    read_interval: tuple[int, int]
    scene_witnesses: tuple[NativeTerminalSceneWitness, ...]
    inward_read: str

    def __post_init__(self):
        first, past = self.read_interval
        if (not 0 <= first < past or {witness.spatial_region for witness in self.scene_witnesses} != {0, 1, 2}
                or any(not first <= witness.box.top < witness.box.bottom <= past
                       for witness in self.scene_witnesses)):
            raise ValueError('guarded terminal content left its original pixels')

    @property
    def exterior(self):
        return self.front.exterior


@dataclass(frozen=True, slots=True)
class GuardedRasterDivider:
    plan: RawDividerGuard
    material_mask_hex: str
    joins: tuple[NativeMaterialRasterJoin, NativeMaterialRasterJoin]
    color_read: GuardedRasterColorRead
    certified_interior_hex: str | None = None

    def __post_init__(self):
        first, past = self.plan.read_interval
        if (tuple(join.side_increasing for join in self.joins) != (False, True)
                or any(not first <= join.original_coordinate < past for join in self.joins)):
            raise ValueError('guarded divider left the source rails or registered raw read')


@dataclass(frozen=True)
class GuardedRasterOrdinalEvidence:
    source_id: str
    lane_id: str
    width_axis: BoundaryAxis
    source_shape: tuple[int, int]
    terminal_reads: tuple[GuardedRasterTerminal, GuardedRasterTerminal]
    divider_reads: tuple[GuardedRasterDivider, ...]
    stock_band_attempts: tuple[ObservationId, ...]
    stock_reference: NativeFilmMaterialReference
    original_cell_colors: tuple[tuple[Box, ObservationId, tuple[float, float, float]], ...]
    original_content_cells: tuple[tuple[Box, int, ObservationId], ...]
    partition: NativeMaterialPartition
    direction: int
    original_direct_positions: tuple[tuple[ObservationId, int, FiniteInterval], ...]
    face_read: GuardedMaterialFaceRead | None = None
    leading_aperture: CurvedApertureAttempt | None = None
    width_evidence: NativeCompartmentWidthEvidence | None = None
    original_scene_rays: tuple[GuardedSceneRay, ...] = ()
    aperture_rim_height: GuardedRasterHeightRead | None = None
    source_protection: GuardedSourceProtection | None = None
    measured_leader: GuardedLeaderSequence | None = None
    terminal_width_evidence: NativeCompartmentWidthEvidence | None = None
    terminal_rim_height: GuardedRasterHeightRead | None = None
    terminal_exterior: TerminalExteriorCoverage | None = None

    def __post_init__(self):
        parts = self.partition.compartments
        leader = self.measured_leader
        terminal = self.terminal_width_evidence
        if self.terminal_exterior is not None and (
                not isinstance(self.terminal_exterior, TerminalExteriorCoverage)
                or self.terminal_rim_height is None or self.terminal_rim_height.measured_height_px is None
                or len(self.terminal_exterior.intervals) != len(parts) or self.source_protection is not None):
            raise ValueError('terminal exterior lost the independently measured compartments')
        if self.terminal_rim_height is not None and (
                terminal is None or not isinstance(self.terminal_rim_height, GuardedRasterHeightRead)
                or len(self.terminal_rim_height.attempts) != 1
                or self.terminal_rim_height.attempts[0].physical_ordinal != len(parts)):
            raise ValueError('terminal aperture height lost its original width or photo ordinal')
        if terminal is not None and (
                not isinstance(terminal, NativeCompartmentWidthEvidence)
                or leader is None or self.width_evidence is not None or len(self.divider_reads) < 2
                or (terminal.source_id, terminal.lane_id) != (self.source_id, self.lane_id)
                or len(terminal.pairs) != 2):
            raise ValueError('guarded terminal widths lost the two separate outside photos')
        if leader is not None and (
                self.leading_aperture is None or self.leading_aperture.read is None or self.direction != 1
                or self.source_protection is not None or len(leader.frames) != len(parts)
                or self.aperture_rim_height is not None and self.aperture_rim_height.measured_height_px is not None
                or (leader.source_id, leader.lane_id, leader.width_axis, leader.source_shape)
                != (self.source_id, self.lane_id, self.width_axis, self.source_shape)):
            raise ValueError('guarded leader changed the ordered source or acquired output authority')
        labels = tuple(index for part in parts for index in part.witness_indices)
        unassigned = tuple(item.witness_index for item in self.partition.unassigned)
        if (not self.source_id or not self.lane_id or len(parts) != len(self.divider_reads)+1
                or self.direction not in (-1, 1)
                or not self.stock_band_attempts or len(set(self.stock_band_attempts)) != len(self.stock_band_attempts)
                or any(len(item.intersected_ordinals) > 1 for item in self.partition.unassigned)
                or tuple(end.front.plan.increasing_side for end in self.terminal_reads) != (False, True)
                or self.leading_aperture is not None and not isinstance(self.terminal_reads[0].front,
                                                                       GuardedMeasuredTerminalFront)
                or any(end.exterior.source_id != self.source_id for end in self.terminal_reads)
                or self.width_evidence is not None and (
                    self.face_read is None
                    or not isinstance(self.width_evidence, NativeCompartmentWidthEvidence)
                    or (self.width_evidence.source_id, self.width_evidence.lane_id) != (self.source_id, self.lane_id))
                or self.aperture_rim_height is not None and self.face_read is None
                or self.source_protection is not None and (
                    self.aperture_rim_height is None or self.aperture_rim_height.measured_height_px is None
                    or not isinstance(self.source_protection, GuardedSourceProtection)
                    or len(self.source_protection.photos) != len(parts)
                    or (self.source_protection.source_id, self.source_protection.lane_id,
                        self.source_protection.query_id, self.source_protection.width_axis,
                        self.source_protection.source_shape, self.source_protection.direction)
                    != (self.source_id, self.lane_id, self.terminal_reads[0].exterior.query_id,
                        self.width_axis, self.source_shape, self.direction))
                or sorted((*labels, *unassigned)) != list(range(len(self.original_content_cells)))
                or tuple(part.ordinal for part in parts) != tuple(range(1, len(parts) + 1))):
            raise ValueError('guarded source ordinals lost a registered original witness or divider')
        # The source protection pass already reserves and visits every original
        # cell. Bind that containment to the immutable evidence once. Downstream
        # windows need only prove containment of each complete bounding box.
        if self.source_protection is not None or self.terminal_exterior is not None:
            intervals = (self.source_protection.source_order_intervals if self.terminal_exterior is None
                         else self.terminal_exterior.intervals)
            for part, (normal, transverse) in zip(parts, intervals, strict=True):
                for index in part.witness_indices:
                    box = self.original_content_cells[index][0]
                    if not (normal.minimum <= box.top - .5 and box.bottom - .5 <= normal.maximum
                            and transverse.minimum <= box.left - .5 and box.right - .5 <= transverse.maximum):
                        raise ValueError('guarded source protection lost an assigned original cell')
            if self.terminal_exterior is not None:
                gap = self.terminal_exterior.guard_px
                for entry in self.partition.unassigned:
                    box = self.original_content_cells[entry.witness_index][0]
                    owners = {part.ordinal for part in parts
                              if part.source_normal_extent_px.minimum-gap <= box.bottom-.5
                              and box.top-.5 <= part.source_normal_extent_px.maximum+gap}
                    if not owners:
                        raise ValueError('terminal exterior lost an original scene cell')
                    for ordinal in owners.union(entry.intersected_ordinals):
                        normal, transverse = intervals[ordinal-1]
                        if not (normal.minimum <= box.top-.5 and box.bottom-.5 <= normal.maximum
                                and transverse.minimum <= box.left-.5 and box.right-.5 <= transverse.maximum):
                            raise ValueError('terminal exterior lost a possible photo assignment')

    @property
    def stock_band_id(self):
        return self.stock_band_attempts[-1]

    @cached_property
    def confirmed_divider_faces(self):
        from .native_guarded_material_faces import confirmed_raster_faces

        parts = self.partition.compartments
        traces = tuple(t for t, _ in parts[0].original_trace_bounds)
        if self.width_evidence is None or any(tuple(t for t, _ in part.original_trace_bounds) != traces
                                              for part in parts):
            return {}
        return confirmed_raster_faces(self.face_read, self.divider_reads, self.direction, traces)

    @cached_property
    def ordinal_roles(self):
        cells = self.original_content_cells
        aperture = None if self.leading_aperture is None else self.leading_aperture.read
        return NativeOrdinalRoleEvidence(self.direction, self.partition.compartments,
            tuple((box, region) for box, region, _ in cells),
            tuple(parent for _, _, parent in cells), self.original_direct_positions,
            allow_scene_role_refutation=all(isinstance(end.front, GuardedRasterTerminalFront)
                                            for end in self.terminal_reads),
            verified_terminal_scenes=(() if aperture is None else tuple(
                (1, item.box, item.content_observation_id) for item in aperture.scene_witnesses)),
            original_scene_rays=self.original_scene_rays)


    @cached_property
    def restorable_roles(self):
        return (frozenset() if self.face_read is None else
                self.face_read.roles(len(self.partition.compartments), self.direction))

    @cached_property
    def material_face_role_ids(self):
        if self.face_read is None:
            return {}
        ordinary_fronts = all(isinstance(end.front, GuardedRasterTerminalFront) for end in self.terminal_reads)
        traces = tuple(trace for trace, _ in self.partition.compartments[0].original_trace_bounds) if ordinary_fronts else ()
        return self.face_read.role_face_ids(len(self.partition.compartments), self.direction, complete_traces=traces)


def guarded_direct_positions(sequence_edges, measurements):
    original = {point.transition_id: point for measurement in measurements
                if measurement.coverage.complete for point in measurement.transitions}
    identities = {identity for edge in sequence_edges for identity in edge.transition_ids}
    return tuple((key, original[key].trace_coordinate_px, original[key].physical_position_interval_px)
                 for key in sorted(original.keys() & identities, key=str))


def _terminal_plans(query, normal):
    step, rail = (max(CONTENT.internal_subcells_per_axis, math.floor(axis.minimum * CONTENT.cell_extent_mm))
                  for axis in (query.boundary_axis_scale_px_per_mm, query.trace_axis_scale_px_per_mm))
    depth = 24 * step
    if 2 * depth >= normal:
        return ()
    return TerminalReadPlan(False, (0, depth), rail), TerminalReadPlan(True, (normal-depth, normal), rail)


def _bind_terminal_front(source_id, query, plan, capture, observations, measurements, *, allow_measured_contact=False):
    lower, upper, mask = capture
    positions = source_exterior_front_coordinates(mask, plan)
    if positions is None:
        return None
    variation = sum(b-a > NATIVE_CODE for a, b in zip(lower, upper, strict=True))
    faces = () if variation else associate_raw_exterior_faces(
        observations, measurements, query.trace_positions_px, positions, increasing=plan.increasing_side)
    if not faces:
        if not allow_measured_contact or variation > 1:
            return None
        low, high = plan.normal_interval
        contacts = tuple((trace, int(positions[trace])) for trace in query.trace_positions_px)
        if not all(low < position < high - 1 for _, position in contacts):
            return None
        exterior = GuardedSourceExterior(source_id, query.query_id, plan.increasing_side, lower, upper)
        return GuardedMeasuredTerminalFront(plan, exterior, contacts, _pack(mask))
    exterior = NativeSourceExteriorSupport(source_id, query.query_id, plan.increasing_side, lower, upper,
        plan.normal_interval, plan.exterior_rail_width, faces[0].exact_front_samples)
    return GuardedRasterTerminalFront(plan, exterior, faces, _pack(mask))


def guarded_dividers_between_fronts(guards, fronts):
    low = max(position for _, position in fronts[0].contacts)
    high = min(position for _, position in fronts[-1].contacts)
    return bool(guards) and low < guards[0].read_interval[0] and guards[-1].read_interval[1] < high


def _ordered_guards(guards):
    return bool(guards) and all(guard is not None for guard in guards) and all(
        left.read_interval[1] < right.read_interval[0] for left, right in zip(guards, guards[1:]))


def guarded_exterior_reconciliation_needed(guards, plans):
    """Offer a raw retry only where a registered guard can straddle the source end."""
    return any(
        guard.read_interval[0] < plans[0].normal_interval[1] or guard.read_interval[1] > plans[1].normal_interval[0]
        for guard in guards)


def guarded_roster_admitted(guards, plans, count):
    if not _ordered_guards(guards):
        return False
    excess = len(guards) - count + 1
    if excess == 0:
        return True
    terminal_candidates = sum((
        guards[0].read_interval[0] < plans[0].normal_interval[1],
        guards[-1].read_interval[1] > plans[-1].normal_interval[0],
    ))
    return 0 < excess <= terminal_candidates


def _exterior_faces(front):
    if isinstance(front, GuardedRasterTerminalFront):
        return frozenset(item.observation_id for item in front.original_faces)
    return frozenset() if front.relative_read is None else frozenset(front.relative_read.associated_edges)


def reconcile_guarded_dividers(guards, fronts, query, original, raw, source_shape, *, count, maximum_gap):
    low, high = (_exterior_faces(front) for front in fronts)
    low_overlap = tuple(guard for guard in guards if low.intersection(guard.left_ids))
    high_overlap = tuple(guard for guard in guards if high.intersection(guard.right_ids))
    if (len(low_overlap) > 1 or len(high_overlap) > 1
            or low_overlap and low_overlap[0] != guards[0]
            or high_overlap and high_overlap[0] != guards[-1]
            or low_overlap and low_overlap == high_overlap):
        return ()
    for overlap, front in zip((low_overlap, high_overlap), fronts, strict=True):
        if overlap:
            first, past = overlap[0].read_interval
            if not any(first <= position < past for _, position in front.contacts):
                return ()
    paired = tuple(guard for guard in guards if guard not in low_overlap and guard not in high_overlap)
    if len(paired) == len(guards):
        return ()
    if len(paired) == count-1:
        return paired if guarded_dividers_between_fronts(paired, fronts) else ()
    observed = low | high | frozenset(identity for guard in guards for identity in (*guard.left_ids, *guard.right_ids))
    missing = []
    for edge in original:
        if edge.observation_id in observed:
            continue
        guard = plan_original_single_face_guard(edge, query, raw, source_shape, maximum_gap=maximum_gap)
        if guard is not None and guarded_dividers_between_fronts((guard,), fronts) and all(
                guard.read_interval[1] < row.read_interval[0] or row.read_interval[1] < guard.read_interval[0]
                for row in paired):
            missing.append(guard)
    result = tuple(sorted((*paired, *missing), key=lambda guard: guard.read_interval))
    return result if len(result) == count-1 and _ordered_guards(result) else ()


def guarded_interior_donors(bands, guards):
    return tuple(band for band in bands if any(band.left_edge_observation_id in guard.left_ids
        and band.right_edge_observation_id in guard.right_ids for guard in guards))


def guarded_scene_limits(terminals):
    start, end = terminals
    return max(position for _, position in start.front.contacts), min(position for _, position in end.front.contacts) - .5


def _terminal_content_interval(front, divider, query, occupancy, normal):
    positions = tuple(position for _, position in front.contacts)
    left, right = divider.plan.read_interval
    high = front.plan.increasing_side
    low, stop = (right, min(positions)) if high else (max(positions), left)
    traces = query.trace_positions_px
    candidates = [[] for _ in range(3)]
    for observation in occupancy.observations:
        for cell in observation.source_cells:
            if query.boundary_axis == BoundaryAxis.X:
                cell = Box(cell.top, cell.left, cell.bottom, cell.right)
            if low <= cell.top < cell.bottom <= stop and traces[0] <= cell.left < cell.right <= traces[-1]+1:
                region = spatial_support_region_index(traces, (cell.left + cell.right - 1) / 2)
                candidates[region].append(cell)
    if not all(candidates):
        return None
    initial_low, initial_past = front.plan.normal_interval
    if high:
        start = min(initial_low, *(max(cell.top for cell in cells) for cells in candidates))
        return (start, normal) if start > left else None
    finish = max(initial_past, *(min(cell.bottom for cell in cells) for cells in candidates))
    return (0, finish) if finish < right else None


def _terminal_scene(mask, front, interval, query, occupancy):
    first, stop = interval
    traces = query.trace_positions_px
    if np.any(mask[:, :traces[0]]) or np.any(mask[:, traces[-1]+1:]):
        return ()
    components, _ = label(mask)
    scale = query.boundary_axis_scale_px_per_mm.maximum
    kernel, gap = SPEC.local_window_px(scale), SPEC.transition_gap_px(scale)
    high = front.plan.increasing_side
    anchors = []
    contacts = front.contacts
    if isinstance(front, GuardedMeasuredTerminalFront) and front.relative_read is not None and front.relative_read.positions:
        contacts = tuple((trace, position) for (trace, _), position in zip(contacts, front.relative_read.positions, strict=True))
    for trace, position in contacts:
        low, past = (position-kernel, position-gap) if high else (position+gap, position+kernel)
        if not first <= low < past <= stop:
            return ()
        anchors.append(set(components[low-first:past-first, trace]) - {0})
    shared = set.intersection(*anchors)
    return () if len(shared) != 1 else _scene_witnesses(occupancy, components, next(iter(shared)),
        query=query, first_row=first, increasing=high)


def _observe_terminal_scene(pixels, front, divider, query, occupancy, budget):
    interval = _terminal_content_interval(front, divider, query, occupancy, pixels.shape[0])
    if interval is None:
        return None
    first, past = interval
    if not reserve_guarded_terminal_scene(budget, interval, pixels.shape[1], occupancy.occupied_cell_count):
        return None
    region = pixels[first:past]
    lower, upper = front.exterior.rgb_minimum, front.exterior.rgb_maximum
    inside = ~np.all((region >= lower) & (region <= upper), axis=2)
    traces = query.trace_positions_px
    inside[:, :traces[0]] = False
    inside[:, traces[-1]+1:] = False
    witnesses = _terminal_scene(inside, front, interval, query, occupancy)
    if not witnesses:
        return None
    return GuardedRasterTerminal(front, interval, witnesses, _pack(inside))


def reserve_guarded_terminal_scene(budget, interval, transverse, occupied_count):
    first, past = interval
    sites = (past - first) * transverse
    retained = 8192 + (sites + 3) // 4
    visits = 96 * sites + 256 * occupied_count
    # Four-neighbor labeling gives non-adjacent provisional labels. Charge
    # the full label array and both old and grown merge tables at peak, not
    # the number of passes used for the value-visit bound.
    temporary = 24 * sites + 64 * max(past - first, transverse) + 65536 + 256 * occupied_count
    return budget.reserve(NativeCompartmentStage.SOURCE_EXTERIOR, visits, temporary + retained, retain=retained)


def _palette_visits(plan, transverse):
    first, past = plan.normal_interval
    # Two RGB reductions over both side strips and the entire TIFF end row.
    return 128 + 6 * (2 * (past - first) * plan.exterior_rail_width + transverse)


def reserve_guarded_palettes(budget, plans, transverse):
    visits = sum(_palette_visits(plan, transverse) for plan in plans)
    return budget.reserve(NativeCompartmentStage.SOURCE_EXTERIOR, visits, 16384, retain=2048)


def guarded_terminal_palettes(pixels, plans, budget):
    """Reject a varying exterior before allocating either full terminal mask."""
    if not reserve_guarded_palettes(budget, plans, pixels.shape[1]):
        return None
    palettes = tuple(source_exterior_palette(pixels, plan) for plan in plans)
    if any(sum(b-a > NATIVE_CODE for a, b in zip(low, high, strict=True)) > 1 for low, high in palettes):
        return None
    return palettes


def reserve_guarded_terminal_front(budget, plan, transverse, trace_count, planning, *, palette_prepaid=False):
    first, past = plan.normal_interval
    sites = (past-first)*transverse
    retained = 16384 + (sites+3)//4 + 1024 * trace_count
    prepaid = _palette_visits(plan, transverse) if palette_prepaid else 0
    return budget.reserve(NativeCompartmentStage.SOURCE_EXTERIOR,
        96*sites + planning - prepaid, 96*sites + retained, retain=retained)


def guarded_stock_donors(bands):
    return tuple(sorted((band for band in bands if band.material_support_region_count == 3),
                        key=lambda band: (-band.material_contrast_interval.minimum, str(band.observation_id))))


def _reference_stock(pixels, query, bands, edges, raw, budget):
    attempts = []
    for donor in guarded_stock_donors(bands):
        attempts.append(donor.observation_id)
        reference = _read_stock(pixels, donor, edges, raw, query.trace_positions_px, 0,
            NativeCompartmentStage.BARRIER_REFERENCE, budget)
        if reference is not None:
            return tuple(attempts), reference
        if budget.exhausted:
            break
    return None


def _original_pairs(bands):
    full = tuple((band.left_edge_observation_id, band.right_edge_observation_id)
                 for band in bands if band.material_support_region_count == 3)
    local = tuple((band.left_edge_observation_id, band.right_edge_observation_id)
                  for band in bands if band.material_support_region_count < 3)
    return full, local


def _raw_aliases(resolutions):
    aliases = {}
    for item in resolutions:
        support = item.support_observation_id
        for original in item.compatible_existing_edge_ids:
            aliases.setdefault(original, set()).add(support)
            aliases.setdefault(support, set()).add(original)
    return aliases


def guarded_planning_bounds(sequence_edges, cross_edges, broad_edges, bands, resolutions, measurements, trace_count):
    edge_count = len(sequence_edges) + len(cross_edges) + len(broad_edges)
    rows = sum(len(m.transitions) + len(m.cross_height_transitions) + len(m.broad_material_transitions) for m in measurements)
    # One quadratic pass over observed pairs plus the capped local and alias
    # alternatives. The per-pair reserve covers each original trace.
    visits = 8192 + 128 * (rows + len(resolutions)) + 64 * (edge_count + len(bands) + 1)**2 * trace_count
    memory = 8192 + 512 * (rows + edge_count + len(resolutions) + len(bands)) + 128 * edge_count**2
    return visits, memory


def reserve_guarded_ordinal_membership(budget, cells, positions):
    storage = 8192 + 256 * (len(cells) + len(positions))
    return budget.reserve(NativeCompartmentStage.SOURCE_MEMBERSHIP, storage, storage, retain=storage)


def observe_guarded_raster_ordinal(field, query, content, sequence_edges, raw_bands, cross_edges, broad_edges,
        resolutions, measurements, *, template, cross_traces, budget, prior_exterior=()):
    """Close photographed regions before attributing a role to a candidate."""
    count, direction, maximum_gap = template.count, template.direction, template.gap_prior_px.maximum
    if content is None or count < 2 or field.source_rgb.dtype != np.uint16:
        return None
    pixels = field.source_rgb if query.boundary_axis == BoundaryAxis.Y else field.source_rgb.transpose(1, 0, 2)
    normal, transverse = pixels.shape[:2]
    plans = _terminal_plans(query, normal)
    traces = query.trace_positions_px
    if not plans or not traces or not plans[0].exterior_rail_width <= traces[0] < traces[-1] < transverse - plans[0].exterior_rail_width:
        return None
    bands = _material_bands(raw_bands)
    original_bands = bands
    full, local = _original_pairs(bands)
    if not full:
        return None
    palettes = guarded_terminal_palettes(pixels, plans, budget)
    if palettes is None:
        return None
    metadata, map_bytes = guarded_planning_bounds(sequence_edges, cross_edges, broad_edges, bands, resolutions,
                                                  measurements, len(traces))
    if not budget.reserve(NativeCompartmentStage.GUARDED_PARTITION_PLAN, metadata, map_bytes, retain=map_bytes):
        return None
    edges = {edge.observation_id:edge for edge in sequence_edges}
    for edge in (*cross_edges, *broad_edges):
        edges.setdefault(edge.observation_id, edge)
    raw = {point.transition_id:point for m in measurements for point in (
        *m.transitions, *m.cross_height_transitions, *m.broad_material_transitions)}
    guards = plan_raw_divider_guards(tuple(edges.values()), full, raw, traces, source_limits=(-.5, normal-.5),
        direction=direction, maximum_gap=maximum_gap, local_pairs=local, aliases=_raw_aliases(resolutions),
        alternative_budget=budget)
    if not guarded_roster_admitted(guards, plans, count):
        return None
    if prior_exterior:
        low, high = (end.plan.outer_edge_id for end in prior_exterior)
        interior = tuple(guard for guard in guards if low not in guard.left_ids and high not in guard.right_ids)
        if len(interior) < count - 1:
            known = {key for guard in guards for key in (*guard.left_ids, *guard.right_ids)}
            singles = (plan_original_single_face_guard(edge, query, raw, pixels.shape[:2], maximum_gap=maximum_gap)
                       for edge in sequence_edges if edge.observation_id not in known)
            available = sum(1 for extra in singles if extra is not None and all(
                extra.read_interval[1] < row.read_interval[0] or row.read_interval[1] < extra.read_interval[0]
                for row in interior))
            if len(interior) + available < count - 1:
                return None
    reconcile_exterior = guarded_exterior_reconciliation_needed(guards, plans)
    fronts = []
    source_id = field.source_id
    for plan, palette in zip(plans, palettes, strict=True):
        if not reserve_guarded_terminal_front(budget, plan, transverse, len(traces), metadata, palette_prepaid=True):
            return None
        capture = capture_source_exterior_rgb(pixels, plan, allow_measured_variation=reconcile_exterior, palette=palette)
        if capture is None:
            return None
        front = _bind_terminal_front(source_id, query, plan, capture, tuple(edges.values()), measurements,
                                     allow_measured_contact=reconcile_exterior)
        if front is None:
            return None
        if isinstance(front, GuardedMeasuredTerminalFront):
            front = replace(front, relative_read=observe_guarded_exterior_read(
                pixels, front, query, sequence_edges, raw, capture[2], budget))
            if budget.exhausted:
                return None
        fronts.append(front)
        del capture
    if len(guards) != count-1 or any(isinstance(front, GuardedMeasuredTerminalFront) for front in fronts):
        guards = reconcile_guarded_dividers(guards, fronts, query, sequence_edges, raw, pixels.shape[:2],
                                           count=count, maximum_gap=maximum_gap)
        if not guards:
            return None
        bands = guarded_interior_donors(bands, guards)
        guards = attach_registered_face_peers(guards, edges, resolutions, raw, traces, budget)
        if not guards:
            return None
    elif not guarded_dividers_between_fronts(guards, fronts):
        return None
    stock = _reference_stock(pixels, query, bands, edges, raw, budget)
    if stock is None:
        return None
    donors, reference = stock
    planes = np.asarray(reference.planes)
    scale = query.trace_axis_scale_px_per_mm.maximum
    short_kernel, long_kernel = SPEC.transition_gap_px(scale), SPEC.local_window_px(scale)//2
    certificates, masks = [], []
    box = reserve_stock_index(budget, guards, transverse, reference)
    stock_limits = stock_blue_limits(planes, box) if box is not None else None
    for guard in guards:
        first, past = guard.read_interval
        region = RasterDividerPlan(first, past, (first,)*transverse, (past,)*transverse, (), None)
        divider = observe_guarded_raster_divider(pixels, region, planes, traces, guard.trace_guards,
            short_kernel=short_kernel, long_kernel=long_kernel, work_budget=budget, stock_limits=stock_limits)
        if (divider is None or not guarded_divider_hits_original_intervals(divider.material, guard)
                or any(not join.matches_exterior(end.exterior) for join, end in zip(divider.joins, fronts, strict=True))):
            return None
        certificates.append(GuardedRasterDivider(guard, _pack(divider.material), divider.joins,
                                                 divider.guarded_color_read, divider.certified_interior_hex))
        masks.append((divider.first, divider.mask))
    terminals = tuple(_observe_terminal_scene(pixels, front, divider, query, content, budget)
                      for front, divider in zip(fronts, (certificates[0], certificates[-1]), strict=True))
    if any(terminal is None for terminal in terminals):
        return None
    colors = []
    cells = _scene_cells(pixels, content, terminals, query, planes, work_budget=budget, record_colors=colors,
                         source_limits=guarded_scene_limits(terminals))
    proof = observe_material_partition(pixels.shape[:2], tuple(masks), traces, tuple((box, region) for box, region, _ in cells),
        trace_guard_px=1, expected_photo_count=count, work_budget=budget)
    if proof is None or budget.exhausted or any(len(item.intersected_ordinals) > 1 for item in proof.unassigned):
        return None
    positions = guarded_direct_positions(sequence_edges, measurements)
    if not reserve_guarded_ordinal_membership(budget, cells, positions):
        return None
    donor = next(band for band in bands if band.observation_id == donors[-1])
    face_read = observe_guarded_material_faces(pixels, query, tuple(certificates), donor, reference, edges, raw,
        resolutions, direction=direction, budget=budget, allow_cross_material=any(
            isinstance(front, GuardedMeasuredTerminalFront) for front in fronts))
    width = measure_guarded_raster_width(source_id, query, tuple(certificates),
        face_read, edges, direction, template.frame_width_px, budget)
    aperture = (observe_curved_aperture(pixels, query, terminals[0], certificates[0], content, work=budget)
                if isinstance(terminals[0].front, GuardedMeasuredTerminalFront) else None)
    scene_rays = measure_guarded_scene_rays(pixels, query, proof, cells, reference, face_read, terminals,
                                           tuple(certificates), budget)
    evidence = GuardedRasterOrdinalEvidence(source_id, query.lane_id, query.boundary_axis, pixels.shape[:2], terminals,
        tuple(certificates), donors, reference, tuple(colors), cells, proof, direction, positions, face_read, aperture,
        width, scene_rays)
    rim = measure_guarded_raster_height(pixels.transpose(1, 0, 2), evidence, query, cross_traces, template, budget)
    evidence = replace(evidence, aperture_rim_height=rim)
    if rim is None or rim.measured_height_px is None:
        evidence = replace(evidence, measured_leader=measure_guarded_leader(evidence, query, edges, raw, budget))
        terminal = measure_guarded_terminal_width(evidence, query, edges, raw, original_bands,
                                                  template.frame_width_px, budget)
        if terminal is None:
            return evidence
        evidence = replace(evidence, terminal_width_evidence=terminal)
        height = measure_guarded_terminal_height(pixels.transpose(1, 0, 2), evidence, query, edges, cross_traces,
                                                 template, budget)
        evidence = replace(evidence, terminal_rim_height=height)
        exterior = measure_terminal_exterior(pixels.transpose(1, 0, 2), evidence, query, template, edges, budget)
        return replace(evidence, terminal_exterior=exterior)
    protection = measure_guarded_source_protection(pixels, evidence, query, edges, raw, budget)
    return replace(evidence, source_protection=protection)
