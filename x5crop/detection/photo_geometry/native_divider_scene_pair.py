"""Read independent three-region photo texture immediately before and after original stock walls."""

from dataclasses import dataclass, replace

import numpy as np

from ...domain import FiniteInterval
from .model import (
    BoundaryEvidenceState, MINIMUM_INDEPENDENT_SUPPORT_REGIONS, NATIVE_CODE,
    PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC, SPATIAL_SUPPORT_REGION_COUNT, spatial_support_region_index,
)
from .native_aperture_raster import _scene_candidate_cells
from .native_clipped_optical_ordinals import _read_rgb, _rgb_bytes
from .native_compartment_work import NativeCompartmentStage
from .native_film_material import _distance
from .native_guarded_divider_scenes import InteriorSceneCellRead, _verified_texture
from .native_paired_roles import DividerScenePair
from .observation_types import SeparatorBandMeasurementBasis, SeparatorMaterialPolarity
from .template_photo_support import native_sequence_projection
from .template_measurement_plan_model import MAX_CROSS_PAIRS


@dataclass(frozen=True, slots=True)
class DividerSceneRead:
    divider: int
    reads: tuple[InteriorSceneCellRead, ...]
    pair: DividerScenePair | None


def _candidates(edge, before, part, cells, traces, guard, reach):
    extent = FiniteInterval(traces[0]-.5, traces[-1]+.5)
    original = edge.effective_full_position_interval_px
    extra = edge.position_protection_interval_px or original
    limits = FiniteInterval(min(original.minimum, extra.minimum, edge.full_position_interval_px.minimum),
                            max(original.maximum, extra.maximum, edge.full_position_interval_px.maximum))
    span = native_sequence_projection(limits, edge.full_direction_interval_degrees,
                                      edge.reference_trace_px, edge.physical_line_region, extent)
    groups = tuple([] for _ in range(SPATIAL_SUPPORT_REGION_COUNT))
    for i in part.witness_indices:
        _, box = cells[i]
        if not traces[0] <= box.left < box.right <= traces[-1]+1:
            continue
        depth = span.minimum - (box.bottom-.5) if before else box.top-.5 - span.maximum
        if guard <= depth and depth + box.height <= reach:
            region = spatial_support_region_index(traces, (box.left+box.right-1)*.5)
            groups[region].append((depth, i))
    return tuple(tuple(i for _, i in sorted(group)) for group in groups)


def _positive_scene(pixels, stock, scanner, planes):
    # Every pixel has to leave the shared RGB hull, brighten relative to
    # material in its own column and remain below both exterior rails.
    median = np.median(pixels.reshape(-1, 3), axis=0)
    return (np.all(pixels < scanner) and _verified_texture(pixels, median, planes, stock, scanner)
            and np.all(_distance(pixels.reshape(-1, 3).astype(float), planes) > NATIVE_CODE))


def measure_divider_scene_pairs(source, query, occupancy, inventory, records, masks, bands, edges, raw,
                                planes, reach, roles, work, *, replay=()):
    from .native_divider_ordinal import _signed_stock_pair

    geometry = inventory.geometry
    traces = query.trace_positions_px
    if (not records or not traces or len(records)+1 != len(geometry.compartments)
            or inventory.shared_wall_cells or not all(d.used_optical_rails for d in records)):
        return (), roles
    n = occupancy.occupied_cell_count
    neighbors = len(records)*(len(traces)+1)
    scale = (len(bands)+1)*(len(traces)+1) + neighbors
    scratch = 16384 + 512*scale + 768*n
    visits = 8192 + 128*scale + (256+32*n.bit_length())*n
    if not work.reserve(NativeCompartmentStage.INTERIOR_SCENE_PLAN, visits, scratch):
        return (), roles
    signed = {(band.left_edge_observation_id, band.right_edge_observation_id) for band in bands
              if band.measurement_basis == SeparatorBandMeasurementBasis.DIRECT_TRACE
              and band.material_polarity == SeparatorMaterialPolarity.DARK
              and band.evidence_state == BoundaryEvidenceState.SUPPORT
              and band.material_support_region_count >= MINIMUM_INDEPENDENT_SUPPORT_REGIONS
              and 0 < band.gap_interval_px.minimum <= band.gap_interval_px.maximum <= reach
              and _signed_stock_pair(band, edges, raw, query)}
    if not signed:
        return (), roles
    # At most two half-plane clips of the existing bounded joint polygon per
    # member. Reserve them even when later texture or Cross checks fail.
    if not work.reserve(NativeCompartmentStage.INTERIOR_SCENE_PLAN,
                        MAX_CROSS_PAIRS*(4096+64*len(records)), scratch+32768):
        return (), roles
    # The inventory reads every cell touching a wall first. None of those
    # cells may remain untested or supply a positive scene on either side.
    measured = set(inventory.measured_indices)
    if any(item.witness_index not in measured for item in geometry.unassigned):
        return (), roles
    length, across = records[0].plan.source_shape
    cells = _scene_candidate_cells(occupancy, (), query, source_limits=(0, length))
    guard = SPEC.transition_gap_px(query.boundary_axis_scale_px_per_mm.maximum)
    medians = {(box, key): value for box, key, value in inventory.original_medians}
    results = []
    for ordinal, (record, (_, mask)) in enumerate(zip(records, masks, strict=True), 1):
        if len(record.original_face_pairs) != 1 or record.original_face_pairs[0] not in signed:
            continue
        pair, = record.original_face_pairs
        if any(edges[key].full_direction_interval_degrees is None or edges[key].physical_line_region is None
               or edges[key].sequence_connection_constraint is not None for key in pair):
            continue
        groups = tuple(group for offset, key in enumerate(pair)
                       for group in _candidates(edges[key], offset == 0, geometry.compartments[ordinal-1+offset],
                                                cells, traces, guard, reach))
        if not all(groups):
            continue
        first, past = record.plan.core_interval
        sites = (past-first)*across
        memory = scratch + 16384 + 32*sites + 128*across
        if not work.reserve(NativeCompartmentStage.INTERIOR_SCENE_PLAN, 8192 + 64*sites, memory, retain=4096):
            break
        rgb = source[first:past] if source is not None else _read_rgb(record.original_rgb_hex, (past-first, across))
        scanner = rgb[:, (0, -1)].min(axis=(0, 1)).astype(np.int32) - NATIVE_CODE
        ceiling = np.where(mask[:, :, None], rgb, 0).max(axis=0).astype(np.int32) + NATIVE_CODE
        covered = np.any(mask, axis=0)
        del rgb
        saved = replay[len(results)].reads if len(results) < len(replay) else ()
        selected, reads = [], []
        exhausted = False
        for group in groups:
            for i in group:
                parent, box = cells[i]
                columns = slice(box.left, box.right)
                if not np.all(covered[columns]):
                    continue
                pixels = box.width * box.height
                retained = 512 + 12*pixels
                charge = 4096 + (512+24*len(planes))*pixels
                space = memory + retained + pixels*(256+32*len(planes))
                if not work.reserve(NativeCompartmentStage.INTERIOR_SCENE_READ, charge, space, retain=retained):
                    exhausted = True
                    break
                if source is not None:
                    patch = source[box.top:box.bottom, columns]
                else:
                    if len(reads) >= len(saved) or saved[len(reads)].witness_index != i:
                        raise ValueError("divider scene changed the ordered original cells")
                    patch = _read_rgb(saved[len(reads)].original_rgb_hex, (box.height, box.width))
                reads.append(InteriorSceneCellRead(i, _rgb_bytes(patch)))
                original = medians.get((box, parent))
                if original is not None and not np.array_equal(np.median(patch.reshape(-1, 3), axis=0), original):
                    raise ValueError("divider scene disagrees with original cell color")
                if _positive_scene(patch, ceiling[columns], scanner, planes):
                    selected.append((box, parent))
                    break
            else:
                break
            if exhausted:
                break
        confirmed = None
        size = SPATIAL_SUPPORT_REGION_COUNT
        if len(selected) == 2*size and len({key for _, key in selected}) == len(selected):
            confirmed = DividerScenePair(ordinal, pair, tuple(selected[:size]), tuple(selected[size:]))
        results.append(DividerSceneRead(ordinal, tuple(reads), confirmed))
        if exhausted:
            break
    if source is None and tuple(results) != replay:
        raise ValueError("divider scenes changed their original two-sided support")
    pairs = tuple(r.pair for r in results if r.pair is not None)
    return tuple(results), replace(roles, divider_scene_pairs=pairs)
