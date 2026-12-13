"""Bind an already selected photo sequence to independently measured optical compartments."""

from dataclasses import dataclass
import math

import numpy as np
from scipy.ndimage import binary_erosion, label

from ...domain import Box, FiniteInterval, ObservationId
from .model import NATIVE_CODE, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC, SPATIAL_SUPPORT_REGION_COUNT
from .native_compartment_work import NativeCompartmentStage
from .native_material_compartments import NativeMaterialPartition
from .native_guarded_scene_aperture import (
    GuardedSceneApertureFace, GuardedSceneApertureRead, _ray_edge_interval, _scene_reaches,
)
from .native_optical_column_proof import OpticalColumnProof, measure_optical_column_proof
from .native_optical_stock_origin import SignedStockOriginBatch
from .native_signed_stock_front import SignedStockFrontRead
from .observation_types import BoundaryEvidenceState, SeparatorBandMeasurementBasis, SeparatorMaterialPolarity


@dataclass(frozen=True, slots=True)
class OpticalStockTopology:
    origins: SignedStockOriginBatch
    front: SignedStockFrontRead | None
    columns: OpticalColumnProof
    divider_intervals: tuple[tuple[int, int], ...]
    raw_positions: tuple[tuple[ObservationId, int, FiniteInterval], ...]
    aperture_reads: tuple[GuardedSceneApertureRead, ...]

    def __post_init__(self):
        if (self.origins.origin is None or not self.divider_intervals
                or not self.raw_positions or len(self.columns.normal_intervals) != 1 + len(self.divider_intervals)
                or any(not 0 < start < stop for start, stop in self.divider_intervals)
                or any(a[1] >= b[0] for a, b in zip(self.divider_intervals, self.divider_intervals[1:]))
                or any(read.face is None for read in self.aperture_reads)):
            raise ValueError("optical topology requires the original signed stock and all measured photo sides")


@dataclass(frozen=True, slots=True)
class OpticalStockPartition:
    source_id: str
    query_id: str
    direction: int
    partition: NativeMaterialPartition
    topology: OpticalStockTopology

    @property
    def raw_positions(self):
        return self.topology.raw_positions

    @property
    def divider_intervals(self):
        return self.topology.divider_intervals


def optical_stock_partition(proof, direction):
    if proof is None or proof.topology is None:
        return None
    return OpticalStockPartition(proof.source_id, proof.query_id, direction, proof.partition, proof.topology)


def _component(pixels, box, witnesses, stock, scanner):
    """One connected photo must contain whole original occupied cells in all three regions."""
    signal = np.any(pixels > stock, axis=2) & np.any(pixels < scanner, axis=2)
    roots, _ = label(signal)
    regions = {}
    for cell, region, _ in witnesses:
        if not (box.top <= cell.top < cell.bottom <= box.bottom and box.left <= cell.left < cell.right <= box.right):
            continue
        area = roots[cell.top-box.top:cell.bottom-box.top, cell.left-box.left:cell.right-box.left]
        root = int(area[0, 0])
        if root and np.all(area == root):
            regions.setdefault(root, set()).add(region)
    complete = [key for key, zones in regions.items() if len(zones) == SPATIAL_SUPPORT_REGION_COUNT]
    if len(complete) != 1:
        return None
    return binary_erosion(roots == complete[0], structure=np.ones((3, 3), dtype=bool))


def _aperture_read(source, edge, partner, ordinal, increasing, span, depths, plan, witnesses, raw,
                   stock, scanner, work, previous):
    from .native_clipped_optical_ordinals import _read_rgb, _rgb_bytes

    # The nearest third is fixed by the measured compartment alone. No
    # fitted edge, preferred placement or selected Cross can pick its depth.
    start, stop = math.ceil(span.minimum + .5), math.floor(span.maximum + .5)
    depth = (stop - start) // SPATIAL_SUPPORT_REGION_COUNT
    if depth <= 0:
        return None
    if increasing:
        start = stop - depth
    else:
        stop = start + depth
    tile = slice(start // plan.cell_stride, (stop - 1) // plan.cell_stride + 1)
    kernel, guard = plan.kernels[1:]
    low = int(depths[0][tile].max()) + guard
    high = plan.source_normal_length - int(depths[1][tile].max()) - guard
    if not low < edge.trace_coordinates_px[0] <= edge.trace_coordinates_px[-1] < high:
        return None
    box = Box(low, start, high, stop)
    sites = box.width * box.height
    rays = tuple(raw.get(identity) for identity in edge.transition_ids)
    if (not rays or any(ray is None for ray in rays)
            or tuple(ray.trace_coordinate_px for ray in rays) != edge.trace_coordinates_px):
        return None
    retain = 4096 + 12 * sites + 512 * len(rays)
    ray_sites = (kernel + 1) * 2 * kernel
    if not work.reserve(NativeCompartmentStage.STOCK_OPTICAL_SCENE_APERTURE,
            8192 + 192 * sites + len(rays) * (256 + 48 * ray_sites),
            retain + 48 * sites + 128 * ray_sites, retain=retain):
        return None
    if source is None:
        if previous is None or previous.source_box != box:
            raise ValueError("partial aperture lost its measured original compartment")
        encoded = previous.original_rgb_hex
        pixels = _read_rgb(encoded, (box.height, box.width))
    else:
        pixels = source[start:stop, low:high]
        encoded = _rgb_bytes(pixels)
    core = _component(pixels, box, witnesses, stock, scanner)
    if core is None:
        return None
    slope = math.tan(math.radians(SPEC.maximum_measurable_line_angle_degrees))
    contacts = tuple(_scene_reaches(core, box, point.trace_coordinate_px,
        _ray_edge_interval(edge, point.physical_position_interval_px, point.trace_coordinate_px),
        increasing, kernel, slope) for point in rays)
    if any(contact is None for contact in contacts):
        return None
    face = GuardedSceneApertureFace(edge.observation_id, partner.observation_id, ordinal, increasing, contacts)
    return GuardedSceneApertureRead(box, encoded, face)


def optical_role_inputs(polarity):
    original = polarity.coherent_role_projection
    if original is None:
        original = polarity.baseline_observations
    return original, tuple(batch for batch in polarity.source.measurements if batch.coverage.complete)


def measure_optical_topology(source, origins, front, walls, exterior, spans, witnesses, depths, polarity, bands,
                             fit, direct, work, *, replay=None):
    """Keep every original role and use only complete, separately measured material walls."""
    from .native_raster_guarded_partition import guarded_direct_positions

    plan = exterior.plan
    if (direct is None or fit is None or not origins.origin or len(walls) + 1 != fit.template.count
            or len(spans) != fit.template.count or not polarity or not polarity.source):
        return None
    original, measurements = optical_role_inputs(polarity)
    required = direct.aperture_domain_required_role_indices
    size = sum(len(m.transitions) for m in measurements) + sum(len(e.transition_ids) for e in original)
    stock_count = origins.origin.plan.sample_count
    retain = 8192 + 256 * (size + len(walls))
    planning = 8192 + 256 * (size + len(walls) + len(original) + stock_count
        + (len(required) + 1) * (len(bands) + len(witnesses) + plan.cell_count))
    if not work.reserve(NativeCompartmentStage.STOCK_OPTICAL_SCENE_APERTURE, planning,
                        planning + retain, retain=retain):
        return None
    positions = guarded_direct_positions(original, measurements)
    if not positions:
        return None
    ids = {edge.observation_id:edge for edge in original}
    raw = {point.transition_id:point for m in measurements for point in m.transitions}
    intervals = tuple((wall.first, wall.first + len(wall.material)) for wall in walls)
    sample = np.frombuffer(bytes.fromhex(origins.origin.sample_rgb_hex), dtype='<u2').reshape(-1, 3)
    stock = sample.max(axis=0).astype(np.int32) + NATIVE_CODE
    scanner = np.min(np.asarray([side.outward_rgb_minimum for side in plan.rails], dtype=np.int32), axis=0) - NATIVE_CODE
    reads = []
    for role in required:
        opposite = role + (1 if role % 2 else -1)
        own = fit.role_bindings[role]
        peer = fit.role_bindings[opposite] if 0 <= opposite < len(fit.role_bindings) else None
        if own is None or peer is None:
            return None
        edge, partner = ids.get(own.observation_id), ids.get(peer.observation_id)
        if edge is None or partner is None:
            return None
        increasing = bool(role % 2) == (fit.template.direction > 0)
        ordinal = role // 2 + 1 if fit.template.direction > 0 else fit.template.count - role // 2
        left, right = (edge, partner) if increasing else (partner, edge)
        selected = [band for band in bands if band.observation_id == own.evidence_group_id
            and band.evidence_state == BoundaryEvidenceState.SUPPORT
            and band.material_polarity == SeparatorMaterialPolarity.DARK
            and band.measurement_basis == SeparatorBandMeasurementBasis.DIRECT_TRACE
            and band.material_support_region_count == SPATIAL_SUPPORT_REGION_COUNT - 1
            and (band.left_edge_observation_id, band.right_edge_observation_id) ==
                (left.observation_id, right.observation_id)]
        if len(selected) != 1 or left.polarity != -1 or right.polarity != 1:
            return None
        wall = intervals[ordinal - 1 if increasing else ordinal - 2]
        if not (left.canonical_position_px < wall[0] < wall[1] <= right.canonical_position_px):
            return None
        previous = None if replay is None or len(reads) >= len(replay.aperture_reads) else replay.aperture_reads[len(reads)]
        read = _aperture_read(source, edge, partner, ordinal, increasing, spans[ordinal-1], depths, plan,
                              witnesses, raw, stock, scanner, work, previous)
        if read is None:
            return None
        reads.append(read)
    columns = measure_optical_column_proof(None if source is None else source.transpose(1, 0, 2), exterior, work,
                                            replay=None if replay is None else replay.columns)
    if columns is None:
        return None
    result = OpticalStockTopology(origins, front, columns, intervals, positions, tuple(reads))
    if replay is not None and result != replay:
        raise ValueError("optical topology changed an original wall, role or photo measurement")
    return result
