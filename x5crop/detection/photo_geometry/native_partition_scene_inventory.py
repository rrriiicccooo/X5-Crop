"""Classify geometric uncertainty in a complete original scene inventory."""

from dataclasses import dataclass, replace

from ...domain import Box, FiniteInterval, ObservationId
from .model import SPATIAL_SUPPORT_REGION_COUNT, spatial_support_region_index
from .native_aperture_raster import (
    _measure_scene_cells, _scene_candidate_cells, reserve_scene_color_reads, reserve_scene_inventory,
)
from .native_compartment_work import NativeCompartmentStage
from .native_material_compartments import NativeMaterialPartition, observe_material_partition
from .native_transverse_strip import MatchedStockCell, matched_region_cell


@dataclass(frozen=True, slots=True)
class NativePartitionSceneRead:
    geometry: NativeMaterialPartition
    representative_indices: tuple[tuple[int, ...], ...]
    measured_indices: tuple[int, ...]
    original_medians: tuple[tuple[Box, ObservationId, tuple[float, float, float]], ...]
    shared_wall_cells: tuple[tuple[int, int], ...] = ()
    matched_cell: MatchedStockCell | None = None


def _scene_representatives(geometry, cells, footprints, traces, reserved=None):
    regions = range(SPATIAL_SUPPORT_REGION_COUNT)
    trace_groups = tuple(tuple(trace for trace in traces if spatial_support_region_index(traces, trace) == region)
                         for region in regions)
    if not all(trace_groups):
        return ()
    centers = tuple(sum(group) / len(group) for group in trace_groups)
    result = []
    for part in geometry.compartments:
        if part.ordinal == reserved:
            result.extend(() for _ in regions)
            continue
        position = part.source_normal_extent_px.center
        by_region = tuple([] for _ in regions)
        for index in part.witness_indices:
            box = cells[index][1]
            region = footprints[index][1]
            order = abs((box.top + box.bottom - 1) / 2 - position), abs((box.left + box.right - 1) / 2 - centers[region])
            best = by_region[region]
            best.append((*order, index))
            best.sort()
            del best[SPATIAL_SUPPORT_REGION_COUNT:]
        if not all(by_region):
            return ()
        result.extend(tuple(row[-1] for row in group) for group in by_region)
    return tuple(result)


def _shared_wall_cells(geometry, cells, verified, barriers, work, partial=None):
    """A cell touching one wall and one open side is uncertain for both photos."""
    size = len(geometry.unassigned)
    count = len(barriers)
    visits = 4096 + 64 * size * (1 + count) + 128 * sum(len(p.original_trace_bounds) for p in geometry.compartments)
    retained = 4096 + 512 * (size + count) + 128 * sum(len(p.original_trace_bounds) for p in geometry.compartments)
    if not work.reserve(NativeCompartmentStage.APERTURE_COMPONENTS, visits, 2 * retained, retain=retained):
        return None
    shared = []
    for row in geometry.unassigned:
        if cells[row.witness_index] not in verified:
            continue
        box = cells[row.witness_index][1]
        touched = tuple(i for i, (first, mask) in enumerate(barriers, 1)
                        if box.top < first + len(mask) and first < box.bottom)
        if partial is not None:
            if not touched and row.intersected_ordinals == (partial.ordinal, partial.ordinal+1):
                shared.append((row.witness_index, partial.ordinal))
                continue
            touched = tuple(i+int(i >= partial.ordinal) for i in touched)
        if (len(touched) != 1 or len(row.intersected_ordinals) != 1
                or row.intersected_ordinals[0] not in (touched[0], touched[0] + 1)):
            return None
        shared.append((row.witness_index, touched[0]))
    return tuple(shared)


def clear_wall_traces(read, partition, witnesses, gap, guard):
    """Local counterevidence only. Keep every shared cell in both output obligations."""
    if not read.shared_wall_cells:
        return ()
    neighbors = {}
    for (_, wall), pending in zip(read.shared_wall_cells, partition.unassigned, strict=True):
        if wall == gap.ordinal:
            continue
        if (len(pending.intersected_ordinals) != 1
                or pending.intersected_ordinals[0] not in (wall, wall+1)):
            raise ValueError("a wall contact must retain its original component")
        neighbors.setdefault(wall, []).append(witnesses[pending.witness_index][0])
    limits = []
    for wall, boxes in sorted(neighbors.items()):
        for ordinal in (wall, wall+1):
            if ordinal in (gap.ordinal, gap.ordinal+1):
                continue
            original = read.geometry.compartments[ordinal-1]
            protected = partition.compartments[ordinal-1]
            for (t, raw), (trace, full) in zip(
                    original.original_trace_bounds, protected.original_trace_bounds, strict=True):
                if (t != trace or not full.minimum <= raw.minimum <= raw.maximum <= full.maximum
                        or original.ordinal != ordinal or protected.ordinal != ordinal):
                    raise ValueError("a shared wall lost its original trace or protection")
                if any(box.left <= t+guard and t-guard < box.right for box in boxes):
                    continue
                # Keep the opposite side unchanged, including unrelated contacts.
                bound = (FiniteInterval(full.minimum, raw.maximum) if ordinal == wall
                         else FiniteInterval(raw.minimum, full.maximum))
                if bound != full:
                    limits.append((2*wall-1 if ordinal == wall else 2*wall, t, bound))
    return tuple(limits)


def _retain_measured_scenes(geometry, cells, indices, observed, work, shared=(), *, reserved=None):
    """Restrict scene witnesses in the already classified original components."""
    visits = 8192 + 96 * len(cells)
    memory = 8192 + 128 * len(observed) + 512 * len(geometry.compartments)
    if not work.reserve(NativeCompartmentStage.APERTURE_COMPONENTS, visits, memory, retain=memory):
        return None
    source_indices = {cells[index]: index for index in indices}
    positions = {source_indices[parent, box]: index for index, (box, _, parent) in enumerate(observed)}
    unassigned = tuple(replace(item, witness_index=positions[item.witness_index])
                       for item in geometry.unassigned if item.witness_index in positions)
    if len(unassigned) != len(shared):
        return None
    margins = {}
    for index, wall in shared:
        box = cells[index][1]
        for ordinal in (wall, wall + 1):
            margins.setdefault(ordinal, []).extend((box.top - .5, box.bottom - .5))
    parts = []
    expected = set(range(SPATIAL_SUPPORT_REGION_COUNT))
    for part in geometry.compartments:
        retained = tuple(sorted(positions[index] for index in part.witness_indices if index in positions))
        if {observed[index][1] for index in retained} != (set() if part.ordinal == reserved else expected):
            return None
        if part.ordinal in margins:
            lower, upper = min(margins[part.ordinal]), max(margins[part.ordinal])
            def enclose(bound):
                return FiniteInterval(min(lower, bound.minimum), max(upper, bound.maximum))
            part = replace(part, source_normal_extent_px=enclose(part.source_normal_extent_px),
                           original_trace_bounds=tuple((t, enclose(bound)) for t, bound in part.original_trace_bounds))
        parts.append(replace(part, witness_indices=retained))
    return NativeMaterialPartition(tuple(parts), unassigned)


def measure_partition_scene_inventory(source, shape, barriers, occupancy, query, planes, template, work, *,
                                      replay=None, replay_colors=None, retain_wall_contacts=False,
                                      include_wall_midpoints=False, separate_leader=False, matched_stock=None,
                                      extensions=(), partial=None, reserved=None):
    """Read all uncertain cells and confirm independent scenes within each proved compartment."""
    if not reserve_scene_inventory(work, occupancy.occupied_cell_count + len(extensions), retain_inventory=True):
        return None
    cells = _scene_candidate_cells(occupancy, (), query, source_limits=(0, shape[0])) + extensions
    traces = query.trace_positions_px
    # The reserved leader is measured separately. It gets neither an invented
    # positive scene nor permission to supply the first picture's witnesses.
    count = template.count - int(separate_leader)
    footprints = tuple((box, spatial_support_region_index(traces, (box.left + box.right - 1) / 2))
                       for _, box in cells)
    # Project the actual material mask at every additional texture site.
    # Never interpolate wall positions or add transitions to the query.
    wall_traces = traces
    if include_wall_midpoints:
        wall_traces = tuple(sorted((*traces, *((a+b)//2 for a, b in zip(traces, traces[1:]) if b-a > 1))))
    geometry = observe_material_partition(shape, barriers, wall_traces, footprints,
        trace_guard_px=1, expected_photo_count=count-int(partial is not None), work_budget=work)
    if geometry is not None and partial is not None:
        from .native_tapered_stock import split_tapered_interval
        geometry = split_tapered_interval(geometry, partial, cells, shape[1], work)
    if geometry is None:
        return None
    visits = 8192 + 128 * len(cells) + 4096 * count
    memory = 8192 + 16 * len(cells) + 2048 * count
    if not work.reserve(NativeCompartmentStage.APERTURE_SCENES, visits, memory, retain=memory):
        return None
    if reserved is not None and (not 1 < reserved < count or separate_leader or partial is not None
                                 or extensions or matched_stock is not None):
        return None
    representatives = _scene_representatives(geometry, cells, footprints, traces, reserved)
    if not representatives:
        return None
    ambiguous = {row.witness_index for row in geometry.unassigned}
    # A possible unobserved inner photo has no positive scene requirement.
    # Read all its occupied cells. Any confirmed scene vetoes this proof.
    inner = set() if reserved is None else set(geometry.compartments[reserved-1].witness_indices)
    first = tuple(sorted(ambiguous | inner | {bank[0] for bank in representatives if bank}))
    colors = []

    def original_read(indices):
        expected = tuple(cells[index] for index in indices)
        if source is not None:
            return _measure_scene_cells(source, expected, traces, planes, work_budget=work, record_colors=colors)
        if not reserve_scene_color_reads(work, expected, len(planes), record_colors=True):
            return ()
        records = replay.original_medians[len(colors):len(colors)+len(expected)]
        colors.extend(records)
        return replay_colors(expected, records, query, planes)

    observed = original_read(first)
    if len(colors) != len(first):
        return None
    verified = {(parent, box) for box, _, parent in observed}
    extra = tuple(sorted({index for bank in representatives if bank and cells[bank[0]] not in verified
                          for index in bank[1:]}))
    if extra:
        observed += original_read(extra)
    if len(colors) != len(first) + len(extra):
        return None
    indices = (*first, *extra)
    # A long strip of blank stock can cover the centre of an entire
    # compartment. Finish only the unsupported photo/region pairs, without
    # moving their borders, re-reading a cell or choosing a template.
    verified.update((parent, box) for box, _, parent in observed)
    shared = ()
    if any(cells[index] in verified for index in ambiguous):
        if not retain_wall_contacts:
            return None
        shared = _shared_wall_cells(geometry, cells, verified, barriers, work, partial)
        if not shared:
            return None
    missing = {divmod(i, SPATIAL_SUPPORT_REGION_COUNT) for i, bank in enumerate(representatives)
               if bank and not any(cells[index] in verified for index in bank)}
    matched = None
    if missing:
        visits = 4096 + 64 * len(cells)
        memory = 4096 + 96 * len(cells)
        if not work.reserve(NativeCompartmentStage.APERTURE_SCENES, visits, memory, retain=16 * len(cells)):
            return None
        measured = set(indices)
        remaining = tuple(index for i, part in enumerate(geometry.compartments) for index in part.witness_indices
                          if index not in measured and (i, footprints[index][1]) in missing)
        if not remaining and matched_stock is None:
            return None
        if remaining:
            observed += original_read(remaining)
        indices += remaining
        if len(colors) != len(indices):
            return None
        if matched_stock is not None:
            matched = matched_region_cell(source, query, geometry, cells, indices, colors, observed,
                matched_stock, work, None if replay is None else replay.matched_cell)
            if matched is not None:
                observed += ((matched.box, matched.region, matched.parent),)
    if reserved is not None and any(wall in (reserved-1, reserved) for _, wall in shared):
        return None
    partition = _retain_measured_scenes(geometry, cells, indices, observed, work, shared, reserved=reserved)
    if partition is None:
        return None
    recorded = NativePartitionSceneRead(geometry, representatives, indices, tuple(colors), shared, matched)
    if source is None and recorded != replay:
        raise ValueError("native stock partition changed its original RGB scheduling or geometry")
    return recorded, observed, partition
