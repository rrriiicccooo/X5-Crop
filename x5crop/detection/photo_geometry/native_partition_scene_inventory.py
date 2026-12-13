"""Classify geometric uncertainty in a complete original scene inventory."""

from dataclasses import dataclass, replace

from ...domain import Box, ObservationId
from .model import SPATIAL_SUPPORT_REGION_COUNT, spatial_support_region_index
from .native_aperture_raster import (
    _measure_scene_cells, _scene_candidate_cells, reserve_scene_color_reads, reserve_scene_inventory,
)
from .native_compartment_work import NativeCompartmentStage
from .native_material_compartments import NativeMaterialPartition, observe_material_partition


@dataclass(frozen=True, slots=True)
class NativePartitionSceneRead:
    geometry: NativeMaterialPartition
    representative_indices: tuple[tuple[int, ...], ...]
    measured_indices: tuple[int, ...]
    original_medians: tuple[tuple[Box, ObservationId, tuple[float, float, float]], ...]


def _scene_representatives(geometry, cells, footprints, traces):
    regions = range(SPATIAL_SUPPORT_REGION_COUNT)
    trace_groups = tuple(tuple(trace for trace in traces if spatial_support_region_index(traces, trace) == region)
                         for region in regions)
    if not all(trace_groups):
        return ()
    centers = tuple(sum(group) / len(group) for group in trace_groups)
    result = []
    for part in geometry.compartments:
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


def _retain_measured_scenes(geometry, cells, indices, observed, work):
    """Restrict scene witnesses in the already classified original components."""
    visits = 8192 + 96 * len(cells)
    memory = 8192 + 128 * len(observed) + 512 * len(geometry.compartments)
    if not work.reserve(NativeCompartmentStage.APERTURE_COMPONENTS, visits, memory, retain=memory):
        return None
    source_indices = {cells[index]: index for index in indices}
    positions = {source_indices[parent, box]: index for index, (box, _, parent) in enumerate(observed)}
    if any(item.witness_index in positions for item in geometry.unassigned):
        return None
    parts = []
    expected = set(range(SPATIAL_SUPPORT_REGION_COUNT))
    for part in geometry.compartments:
        retained = tuple(sorted(positions[index] for index in part.witness_indices if index in positions))
        if {observed[index][1] for index in retained} != expected:
            return None
        parts.append(replace(part, witness_indices=retained))
    return NativeMaterialPartition(tuple(parts), ())


def measure_partition_scene_inventory(source, shape, barriers, occupancy, query, planes, template, work, *,
                                      replay=None, replay_colors=None):
    """Read all uncertain cells and confirm independent scenes within each proved compartment."""
    if not reserve_scene_inventory(work, occupancy.occupied_cell_count, retain_inventory=True):
        return None
    cells = _scene_candidate_cells(occupancy, (), query, source_limits=(0, shape[0]))
    traces = query.trace_positions_px
    count = template.count
    footprints = tuple((box, spatial_support_region_index(traces, (box.left + box.right - 1) / 2))
                       for _, box in cells)
    geometry = observe_material_partition(shape, barriers, traces, footprints,
        trace_guard_px=1, expected_photo_count=count, work_budget=work)
    if geometry is None:
        return None
    visits = 8192 + 128 * len(cells) + 4096 * count
    memory = 8192 + 16 * len(cells) + 2048 * count
    if not work.reserve(NativeCompartmentStage.APERTURE_SCENES, visits, memory, retain=memory):
        return None
    representatives = _scene_representatives(geometry, cells, footprints, traces)
    if not representatives:
        return None
    ambiguous = {row.witness_index for row in geometry.unassigned}
    first = tuple(sorted(ambiguous | {bank[0] for bank in representatives}))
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
    extra = tuple(sorted({index for bank in representatives if cells[bank[0]] not in verified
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
    if any(cells[index] in verified for index in ambiguous):
        return None
    missing = {divmod(i, SPATIAL_SUPPORT_REGION_COUNT) for i, bank in enumerate(representatives)
               if not any(cells[index] in verified for index in bank)}
    if missing:
        visits = 4096 + 64 * len(cells)
        memory = 4096 + 96 * len(cells)
        if not work.reserve(NativeCompartmentStage.APERTURE_SCENES, visits, memory, retain=16 * len(cells)):
            return None
        measured = set(indices)
        remaining = tuple(index for i, part in enumerate(geometry.compartments) for index in part.witness_indices
                          if index not in measured and (i, footprints[index][1]) in missing)
        if not remaining:
            return None
        observed += original_read(remaining)
        indices += remaining
        if len(colors) != len(indices):
            return None
    partition = _retain_measured_scenes(geometry, cells, indices, observed, work)
    if partition is None:
        return None
    recorded = NativePartitionSceneRead(geometry, representatives, indices, tuple(colors))
    if source is None and recorded != replay:
        raise ValueError("native stock partition changed its original RGB scheduling or geometry")
    return recorded, observed, partition
