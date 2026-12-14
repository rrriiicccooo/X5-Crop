"""Distinguish the film entrance from an internal separator using original RGB traces."""

import numpy as np

from ...domain import EvidenceState
from .model import BoundaryEvidenceState, NATIVE_CODE, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC, SPATIAL_SUPPORT_REGION_COUNT
from .native_aperture_raster import _material_bands
from .native_compartment_work import NativeCompartmentStage
from .observation_types import SeparatorBandMeasurementBasis as Basis, SeparatorMaterialPolarity


def _aliases(resolutions):
    return {item.support_observation_id: item.final_edge_observation_id for item in resolutions
            if item.state == EvidenceState.SUPPORTED and item.final_edge_observation_id is not None
            and item.compatible_existing_edge_ids == (item.final_edge_observation_id,)}


def registered_stock_pairs(bands, resolutions, maximum_gap):
    """An aggregate can schedule a read. It never completes a direct observation."""
    aliases = _aliases(resolutions)
    material = tuple(band for band in _material_bands(bands)
                     if 0 < band.gap_interval_px.minimum <= band.gap_interval_px.maximum <= maximum_gap)
    partial = {(band.left_edge_observation_id, band.right_edge_observation_id) for band in material
               if band.measurement_basis == Basis.DIRECT_TRACE
               and band.material_support_region_count == SPATIAL_SUPPORT_REGION_COUNT - 1}
    pairs = {}
    for band in material:
        if (band.measurement_basis != Basis.CROSS_HEIGHT_AGGREGATE
                or band.material_support_region_count != SPATIAL_SUPPORT_REGION_COUNT):
            continue
        pair = aliases.get(band.left_edge_observation_id), aliases.get(band.right_edge_observation_id)
        if pair in partial:
            pairs[pair] = None if pair in pairs else band
    return {pair: band for pair, band in pairs.items() if band is not None}


def entrance_plan(plans, bands, resolutions, edges, maximum_gap):
    """An independently registered long dark band must end on the same inward face."""
    if not plans:
        return None
    pair = plans[0][0]
    aliases = _aliases(resolutions)
    direct = tuple(b for b in bands if b.measurement_basis == Basis.DIRECT_TRACE
                   and (b.left_edge_observation_id, b.right_edge_observation_id) == pair)
    if (len(direct) != 1 or direct[0].material_polarity != SeparatorMaterialPolarity.DARK
            or direct[0].evidence_state != BoundaryEvidenceState.CONTRADICTION
            or direct[0].material_support_region_count != 0):
        return None
    leaders = tuple(b for b in _material_bands(bands) if b.measurement_basis == Basis.CROSS_HEIGHT_AGGREGATE
                    and b.material_support_region_count == SPATIAL_SUPPORT_REGION_COUNT
                    and b.gap_interval_px.minimum > maximum_gap and aliases.get(b.right_edge_observation_id) == pair[1])
    if len(leaders) != 1:
        return None
    leader, = leaders
    outer = edges[leader.left_edge_observation_id]
    inner = edges[leader.right_edge_observation_id]
    if (outer.polarity, inner.polarity) != (-1, 1) or outer.full_position_interval_px.maximum >= maximum_gap:
        return None
    return (pair, outer.full_position_interval_px, edges[pair[0]].full_position_interval_px,
            edges[pair[1]].full_position_interval_px, inner.full_position_interval_px)


def entrance_contact(plan, query, runs, medians, intervals, matched, template, work):
    """Check a complete monotone scanner front, a uniform plateau and its registered splice."""
    if (plan is None or len(matched) != template.count or len(runs) < template.count + 1
            or intervals[0][0] or matched[0][0] != (plan[0],)):
        return None
    _, front, join, direct, inner = plan
    (start, end), (a, b) = runs[:2]
    scale = query.boundary_axis_scale_px_per_mm.maximum
    broad = SPEC.broad_material_window_px(scale)
    step = SPEC.transition_gap_px(scale)
    low, high = matched[0][1].core_interval
    if (not (0 < start < end < a <= low < high <= b <= intervals[0][1] * step)
            or not front.minimum <= start <= front.maximum
            or end - start <= template.gap_prior_px.maximum
            or a - end > broad or not join.minimum <= end <= a <= join.maximum
            or not direct.minimum <= b <= direct.maximum or not inner.minimum <= b <= inner.maximum
            or b >= template.frame_width_px.minimum):
        return None
    rows = sum(past - first for first, past in intervals)
    traces = len(query.trace_positions_px)
    if not work.reserve(NativeCompartmentStage.STOCK_ENTRANCE,
                        4096 + 96 * rows * traces, 8192 + 64 * rows * traces):
        return None
    rgb = np.frombuffer(bytes.fromhex(medians), dtype='<u4').reshape(traces, rows, 3)
    prefix = rgb[:, :start // step + 1]
    exterior = prefix[0, 0]
    solid = rgb[:, start // step:end // step]
    # Medians are stored at twice the original precision. The scanner
    # background must also occur on every independently measured wall.
    if (not np.all(prefix[:, 0] == exterior) or np.any(exterior % 2)
            or not np.all(prefix[:, 1:] <= prefix[:, :-1])
            or not np.all(solid == solid[0, 0]) or not np.all(exterior > solid[0, 0] + 2 * NATIVE_CODE)):
        return None
    return b, tuple(map(int, exterior // 2))


def entrance_confirmed(contact, records, cells, partition):
    if contact is None:
        return True
    end, color = contact
    return (len(records) >= 2 and all(item.exterior_anchor is not None
            and item.exterior_anchor.exterior_rgb == color for item in records)
            and all(cells[i][0].top >= end for i in partition.compartments[0].witness_indices))
