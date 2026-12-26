"""Connect independently measured source terminals to the original photo compartments."""

from dataclasses import dataclass, replace
import math

import numpy as np
from scipy.ndimage import label, maximum_filter1d

from ...domain import Box, FiniteInterval, ObservationId
from .model import BoundaryAxis, BoundaryRole
from .observation_types import BoundaryEdgeObservation
from .native_aperture_raster import _read_stock, _scene_cells, stock_reference_fits
from .native_compartment_work import NativeCompartmentStage, NativeCompartmentWork
from .native_compartment_output import OpticalOrdinalOutputProtection
from .native_exterior_contrast import outward_stock_contact_tests
from .native_film_material import NativeFilmMaterialReference, NativeFilmMaterialRegistration
from .native_material_compartments import NativeMaterialPartition, observe_material_partition
from .native_optical_compartments import (
    OpticalStockCoreRead, observe_optical_stock_walls, optical_compartment_kernels, optical_compartment_rail_plan,
    reserve_optical_compartment_plan, reserve_optical_compartment_rails,
)
from .native_optical_exterior import OpticalExteriorPlan, _signed_cuts, connected_rail_ranges
from .native_optical_terminal_pair import (
    OpticalPairedTerminalRead, paired_optical_terminal_geometry, paired_inner_contact_positions,
    paired_optical_terminal_limit, paired_optical_terminal_plans,
)
from .native_raster_guarded_partition import guarded_stock_donors
from .native_terminal_stock_protection import TerminalStockProtection
from .native_terminal_material_interface import (
    TerminalMaterialInterface, distinct_terminal_marker, observe_terminal_material_interface,
)
from .physical_identity import physical_fact_id


@dataclass(frozen=True, slots=True)
class OpticalApertureOrdinalRead:
    work: NativeCompartmentWork
    query_id: str
    width_axis: BoundaryAxis
    donor_band_id: ObservationId
    stock_reference: NativeFilmMaterialReference
    strip_terminals: tuple[OpticalPairedTerminalRead, OpticalPairedTerminalRead]
    stripes_rgb_hex: str
    wall_reads: tuple[tuple[OpticalStockCoreRead, ...], ...]
    original_rail_plan: OpticalExteriorPlan
    rail_rgb_medians: tuple[tuple[str, ...], tuple[str, ...]]
    terminal_scene_cells: tuple[tuple[Box, ObservationId], ...]
    original_scene_colors: tuple[tuple[Box, ObservationId, tuple[float, float, float]], ...]
    original_scene_cells: tuple[tuple[Box, int, ObservationId], ...]
    visible_source_span: FiniteInterval
    partition: NativeMaterialPartition
    direction: int = 1
    terminal_interfaces: tuple[TerminalMaterialInterface, ...] = ()
    interface_photo_edges: tuple[tuple[TerminalMaterialInterface, BoundaryEdgeObservation], ...] = ()
    film_registration: NativeFilmMaterialRegistration | None = None
    film_reference_trace_px: float = 0.0
    output_protection: OpticalOrdinalOutputProtection | None = None

    @property
    def stock_medians_hex(self):
        return self.stripes_rgb_hex

    @property
    def stock_reads(self):
        return self.wall_reads

    @property
    def source_shape(self):
        return self.strip_terminals[0].plan.source_shape

    @property
    def positions_by_transition(self):
        positions = {} if self.film_registration is None else {
            point.transition_id:(point.trace_coordinate_px,point.physical_position_interval_px)
            for view in self.film_registration.views for point in view.broad_material_transitions}
        for interface,edge in self.interface_photo_edges:
            positions.update((identity,(ray.trace_px,ray.photo_face_px))
                             for identity,ray in zip(edge.transition_ids,interface.rays,strict=True))
        return positions


def _interface_limit(interface, visible):
    limit = interface.stock_limit_px
    if limit is not None and visible.minimum < limit < visible.maximum:
        return limit
    return None


def paired_terminal_stock_protections(evidence, direction):
    if evidence is None:
        return ()
    measured_span = evidence.visible_source_span
    values = []
    for terminal in evidence.strip_terminals:
        plan = terminal.plan
        increasing = plan.increasing_side
        role = BoundaryRole.END if increasing == (direction > 0) else BoundaryRole.START
        matched = next(((interface, edge) for interface, edge in evidence.interface_photo_edges
                        if interface.band_id == plan.band_id), None)
        bounds = (tuple(interval for _, interval in terminal.interior_front_px)
                  if matched is None else tuple(ray.photo_face_px for ray in matched[0].rays))
        needed = (FiniteInterval(min(item.minimum for item in bounds), measured_span.maximum)
                  if increasing else FiniteInterval(measured_span.minimum, max(item.maximum for item in bounds)))
        values.append(TerminalStockProtection(evidence.work.source_id, evidence.work.lane_id, evidence.query_id,
            evidence.width_axis, direction, role, plan.band_id,
            plan.interior_edge_id if matched is None else matched[1].observation_id,
            plan.exterior_edge_id, needed, None if matched is None else matched[0].marker_edge_id,
            interface_stock_limit_px=None if matched is None else _interface_limit(matched[0], needed)))
    return tuple(values)


def associate_paired_optical_bands(evidence, edges, bands, direction):
    """Give registered physical material faces the same measured source ordinal."""
    parts = evidence.partition.compartments
    walls = tuple((left.source_normal_extent_px.maximum, right.source_normal_extent_px.minimum)
                  for left, right in zip(parts[:-1], parts[1:], strict=True))
    source_ends = (-.5, evidence.original_rail_plan.source_normal_length - .5)
    matched = []
    for band in bands:
        left, right = (edges[band.left_edge_observation_id], edges[band.right_edge_observation_id])
        if left.physical_line_region is None or right.physical_line_region is None:
            continue
        left_limit = max(left.physical_line_region.project(trace).maximum for trace in source_ends)
        right_limit = min(right.physical_line_region.project(trace).minimum for trace in source_ends)
        possible = tuple(index for index, (minimum, maximum) in enumerate(walls, 1)
                         if left_limit < minimum < maximum < right_limit)
        if len(possible) != 1:
            continue
        index, = possible
        ordinal = index if direction > 0 else len(parts) - index
        identity = ObservationId(physical_fact_id("optical-source-divider", evidence.work.source_id,
                                                evidence.query_id, index, walls[index - 1]))
        matched.append(replace(band, native_material_separator_position=(ordinal, len(parts), direction),
            native_registered_compartment_group_id=identity if band.native_film_material_group_id is None else None))
    return tuple(matched)


def optical_ordinal_output_protection(evidence, edges, bands):
    """Intersect original photo ownership with independently measured facing edges."""
    if not evidence.interface_photo_edges:
        return None
    direction = evidence.direction
    plan = evidence.original_rail_plan
    partition = evidence.partition.compartments
    count = len(partition)
    sides = []
    for ordinal in range(1, count):
        position = ordinal if direction > 0 else count-ordinal
        members = tuple(band for band in bands
                        if band.native_material_separator_position == (position, count, direction))
        if not members:
            return None
        faces = (tuple(edges[band.left_edge_observation_id] for band in members),
                 tuple(edges[band.right_edge_observation_id] for band in members))
        full = tuple(tuple(edge.physical_line_region.project(trace)
                           for edge in side for trace in (-.5, plan.source_normal_length-.5)) for side in faces)
        ending = max(interval.maximum for interval in full[0])
        starting = min(interval.minimum for interval in full[1])
        if not (ending < partition[ordinal-1].source_normal_extent_px.maximum
                < partition[ordinal].source_normal_extent_px.minimum < starting):
            return None
        sides.append((ending, starting))
    starts = (evidence.visible_source_span.minimum, *(starting for _,starting in sides))
    ends = (*(ending for ending,_ in sides), evidence.visible_source_span.maximum)
    intervals = []
    witnesses = []
    for photo, first, last in zip(partition, starts, ends, strict=True):
        boxes = tuple(evidence.original_scene_cells[index][0] for index in photo.witness_indices)
        witnesses.append(FiniteInterval(min(box.top-.5 for box in boxes), max(box.bottom-.5 for box in boxes)))
        low = min(first, witnesses[-1].minimum)
        high = max(last, witnesses[-1].maximum)
        interval = FiniteInterval(low,high)
        if not (photo.source_normal_extent_px.contains(low) and photo.source_normal_extent_px.contains(high)):
            return None
        intervals.append(interval)
    return OpticalOrdinalOutputProtection(evidence.work.source_id, evidence.work.lane_id, evidence.query_id,
        evidence.width_axis, (plan.source_trace_length, plan.source_normal_length), direction, tuple(intervals),
        FiniteInterval(witnesses[0].minimum, witnesses[-1].maximum))


def prepare_optical_ordinal_output_protection(evidence, edges, bands, work):
    scene_cells = len(evidence.original_scene_cells)
    count = len(evidence.partition.compartments)
    edge_count = len(edges)
    band_count = len(bands)
    retained = 4352 + 256*count
    visits = 8192 + 32*scene_cells + 128*(band_count+edge_count)*count
    scratch = 8192 + 16*scene_cells + 128*(band_count+edge_count) + 256*count
    if not work.reserve(NativeCompartmentStage.STOCK_OPTICAL_ORDINAL_OUTPUT,visits,scratch+retained,retain=retained):
        return None
    return optical_ordinal_output_protection(evidence,edges,bands)


def paired_terminal_stock_reference(bands, terminal_plans, source_shape, edges, raw, query, work):
    terminal_ids = {item.band_id for item in terminal_plans}
    donors = guarded_stock_donors(tuple(band for band in bands if band.observation_id not in terminal_ids))
    donor = next((band for band in donors
                  if stock_reference_fits(source_shape, band, edges, raw, query.trace_positions_px, 0, work)), None)
    return donor


def _terminal_wall_indexes(walls, terminals, count):
    terminal_indexes = []
    for index, terminal in ((0, terminals[0]), (len(walls) - 1, terminals[1])):
        outer = terminal.exterior_front_px
        inner = tuple(interval for _, interval in terminal.interior_front_px)
        start, stop = terminal.plan.stock_interval
        reserve = stop - start + terminal.plan.axis_kernels[2]
        support = walls[index].support
        if terminal.plan.increasing_side:
            close = min(item.minimum for item in inner) - reserve <= support.minimum < support.maximum <= outer.maximum
        else:
            close = outer.minimum <= support.minimum < support.maximum <= max(item.maximum for item in inner) + reserve
        if close:
            terminal_indexes.append(index)
    if len(walls) - len(terminal_indexes) != count - 1:
        return None
    return tuple(terminal_indexes)


def _terminal_witnesses(read_window, scenes, edges, removed, walls, terminals, work):
    material_contacts = []
    claimed = set()
    for index in removed:
        read = terminals[0 if index == 0 else 1]
        if index == 0:
            nearby = tuple((box, parent) for box, _, parent in scenes if box.top < walls[index].support.minimum)
        else:
            nearby = tuple((box, parent) for box, _, parent in scenes if box.bottom > walls[index].support.maximum)
        if not nearby:
            continue
        first, past = read.plan.source_read_interval
        interior = edges[read.plan.interior_edge_id]
        original = read_window(read)
        planes = np.asarray(read.reference.planes)
        traces = {trace for box, _ in nearby for trace in range(box.left, box.right)}
        sites = (past - first) * len(traces)
        if not work.reserve(NativeCompartmentStage.STOCK_OPTICAL_COLLAR_READ,
                            sites * (256 + 16 * len(planes)), 8192 + 48 * sites, retain=4096 + 128 * len(nearby)):
            return None
        measured = {trace: paired_inner_contact_positions(read.plan, interior, original, planes, trace)
                    for trace in traces}
        for box, parent in nearby:
            if not all(np.any((measured[trace] >= box.top - .5) & (measured[trace] <= box.bottom - .5))
                       for trace in range(box.left, box.right)):
                return None
            if (box, parent) not in claimed:
                claimed.add((box, parent))
                material_contacts.append((box, parent))
    return tuple(material_contacts)


def paired_source_visible_span(read_window, terminals):
    normal = terminals[0].plan.source_shape[0]
    limits = []
    for terminal, default in zip(terminals, (-.5, normal - .5), strict=True):
        original = read_window(terminal)
        guards = tuple(limit for sample in terminals
                       if (limit := paired_optical_terminal_limit(original, terminal, sample)) is not None)
        if guards:
            conservative = max(guards) if terminal.plan.increasing_side else min(guards)
            limits.append(conservative)
        else:
            limits.append(default)
    return None if limits[0] >= limits[1] else FiniteInterval(*limits)


def _original_terminal_attachment(plan, cuts, terminal, read_window, work):
    first, past = terminal.plan.source_read_interval
    low = math.ceil(terminal.stock_support.minimum)
    high = math.floor(terminal.stock_support.maximum) + 1
    stride = plan.cell_stride
    anchor = round(terminal.stock_support.center) // stride
    cells = tuple(cell for cell in range(max(0, anchor - 1), min(plan.cell_count, anchor + 2))
                  if all(ray[cell] < rows for ray, rows in zip(cuts, plan.row_counts, strict=True)))
    if not cells:
        return False
    offsets = tuple(index * stride // 4 for index in (1, 2, 3))
    traces = tuple(x for cell in cells for offset in offsets if first <= (x := cell * stride + offset) < past)
    if not traces:
        return False
    start = min(low, *traces)
    stop = max(high, traces[-1] + 1)
    sites = (stop - start) * plan.source_normal_length
    if not work.reserve(NativeCompartmentStage.STOCK_OPTICAL_COLLAR_READ, 832 * sites, 128 * sites):
        return False
    if not first <= start < stop <= past:
        return False
    pixels = read_window(terminal)[start-first:stop-first].transpose(1, 0, 2)
    profiles = pixels[::-1], pixels
    gap = plan.kernels[2]
    passing = []
    for profile, rows, depth, side in zip(profiles, plan.row_counts, cuts,
                                        terminal.optic_rails, strict=True):
        locations, hits = outward_stock_contact_tests(profile, *plan.kernels,
                                                      cut_limits=(len(profile) - rows + 1, len(profile)))
        at = len(profile) - locations
        native = np.zeros((rows, stop - start), dtype=bool)
        native[at] = hits
        components, _ = label(maximum_filter1d(native, size=2 * gap + 1, axis=0, mode="constant"),
                              structure=np.ones((3, 3), dtype=bool))
        near, far = side.outer_depths
        window = np.s_[max(0, near - gap):min(rows, far + gap + 1), low - start:high - start]
        valid, candidate = native[window], components[window]
        roots = []
        for root in np.unique(candidate[valid]):
            supported = np.any((candidate == root) & valid, axis=0)
            ends = np.flatnonzero(np.diff(supported, prepend=False, append=False))
            if np.any(ends[1::2] - ends[::2] >= gap):
                roots.append(root)
        agreed = set()
        for root in roots:
            raw = native & (components == root)
            for cell in cells:
                for offset in offsets:
                    x = cell * stride + offset
                    if not start <= x < stop:
                        continue
                    target = int(depth[cell])
                    row = slice(max(0, target - gap), min(rows, target + gap + 1))
                    reach = slice(min(x, low) - start, max(x + 1, high) - start)
                    if raw[row, x - start].any() and raw[:, reach].any(axis=0).all():
                        agreed.add(cell)
                        break
        passing.append(agreed)
    return bool(set.intersection(*passing))


def connect_paired_optical_terminals(plan, masks, walls, terminals, read_window, work):
    wall_anchors = tuple((wall.support, wall.sides) for wall in walls[1:])
    earlier = connected_rail_ranges(plan, masks, additional_anchors=wall_anchors)
    if earlier is None:
        return False
    _, cuts = earlier
    for read in terminals:
        candidate = (read.stock_support, read.optic_rails)
        if (connected_rail_ranges(plan, masks, additional_anchors=(*wall_anchors, candidate)) is None
                and not _original_terminal_attachment(plan, cuts, read, read_window, work)):
            return False
    return True


def observe_optical_aperture_ordinals(field, query, occupancy, edges, bands, raw, maximum_gap, count, work):
    axis = query.boundary_axis
    original = field.source_rgb if axis == BoundaryAxis.X else field.source_rgb.transpose(1, 0, 2)
    source = original.transpose(1, 0, 2)
    shape = source.shape[:2]
    if (source.dtype != np.uint16 or count < 2 or occupancy is None or occupancy.lane_id != query.lane_id
            or not reserve_optical_compartment_plan(query, count, work)):
        return None
    plans = tuple(sorted(paired_optical_terminal_plans(field.source_id, shape, query, edges, bands, raw, maximum_gap),
                         key=lambda plan:plan.increasing_side))
    if tuple(plan.increasing_side for plan in plans) != (False, True):
        return None
    donor = paired_terminal_stock_reference(bands, plans, shape, edges, raw, query, work)
    if donor is None:
        return None
    reference = _read_stock(source, donor, edges, raw, query.trace_positions_px, 0,
                            NativeCompartmentStage.BARRIER_REFERENCE, work)
    if reference is None:
        return None
    by_band = {band.observation_id:band for band in bands}
    terminal_references = tuple(_read_stock(source,by_band[plan.band_id],edges,raw,query.trace_positions_px,0,
        NativeCompartmentStage.BARRIER_REFERENCE,work) for plan in plans)
    if any(item is None for item in terminal_references):
        return None
    marked = tuple(plan for plan,measured in zip(plans,terminal_references,strict=True)
                   if distinct_terminal_marker(measured,reference))
    if len(marked)!=1:
        return None
    terminals = tuple(paired_optical_terminal_geometry(source[slice(*plan.source_read_interval)],plan,query,
        edges,raw,measured,work) for plan,measured in zip(plans,terminal_references,strict=True))
    if any(item is None for item in terminals):
        return None
    kernels = optical_compartment_kernels(query)
    measured = observe_optical_stock_walls(source, query, reference, count, kernels, work)
    if measured is None:
        return None
    medians, reads, walls = measured
    if not count - 1 <= len(walls) <= count + 1:
        return None
    removed = _terminal_wall_indexes(walls, terminals, count)
    if removed is None:
        return None
    plan = optical_compartment_rail_plan(shape, axis, field.source_id, query.lane_id, donor.observation_id, walls, kernels)
    if not reserve_optical_compartment_rails(plan, work):
        return None
    rail_rgb = ([], [])
    masks = tuple(_signed_cuts(side, plan, rows, observed_medians=data)
                  for side, rows, data in zip((original, original[::-1]), plan.row_counts, rail_rgb, strict=True))
    def read_window(terminal):
        first,past = terminal.plan.source_read_interval
        return source[first:past]
    if not connect_paired_optical_terminals(plan, masks, walls, terminals, read_window, work):
        return None
    terminal_span = paired_source_visible_span(read_window, terminals)
    if terminal_span is None:
        return None
    marker_candidates = tuple((index, terminals[0 if index==0 else 1]) for index in removed
                              if terminals[0 if index==0 else 1].plan==marked[0])
    if len(marker_candidates) != 1:
        return None
    ((index, marker),) = marker_candidates
    interface = observe_terminal_material_interface(source, query, marker, walls[index], reference,
        edges[marker.plan.interior_edge_id], raw, maximum_gap, work)
    if interface is None:
        return None
    colors = []
    limits = (math.ceil(terminal_span.minimum), math.ceil(terminal_span.maximum))
    scenes = _scene_cells(source, occupancy, (), query, np.asarray(reference.planes),
        work_budget=work, record_colors=colors, source_limits=limits)
    touched = _terminal_witnesses(read_window, scenes, edges, removed, walls, terminals, work)
    if touched is None:
        return None
    terminal_cells = set(touched)
    witnesses = tuple((box, region, parent) for box, region, parent in scenes if (box, parent) not in terminal_cells)
    partition = observe_material_partition(shape, tuple((wall.first, wall.material) for index, wall in enumerate(walls)
        if index not in removed), query.trace_positions_px, tuple((box, region) for box, region, _ in witnesses),
        trace_guard_px=1, expected_photo_count=count, work_budget=work)
    if partition is None or partition.unassigned:
        return None
    return OpticalApertureOrdinalRead(work.work(work.retained_bytes), query.query_id, axis,
        donor.observation_id, reference, terminals, medians, reads, plan, tuple(map(tuple, rail_rgb)),
        touched, tuple(colors), witnesses, terminal_span, partition, terminal_interfaces=(interface,))
