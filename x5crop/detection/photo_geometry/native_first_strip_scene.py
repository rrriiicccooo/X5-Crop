"""Check a retired ending against connected scene pixels before the first signed wall."""

from dataclasses import dataclass
import math

import numpy as np

from ...domain import Box, FiniteInterval, ObservationId
from .model import BoundaryEvidenceState, BoundaryRole, NATIVE_CODE, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC
from .model import SPATIAL_SUPPORT_REGION_COUNT, independent_spatial_support_count
from .native_clipped_optical_ordinals import _read_rgb, _rgb_bytes
from .native_compartment_work import NativeCompartmentStage as Stage
from .native_guarded_scene_aperture import _scene_root
from .observation_types import BoundaryEdgeMeasurementBasis
from .template_model import SequenceBindingUse
from .template_photo_support import native_sequence_projection


@dataclass(frozen=True, slots=True)
class FirstStripScene:
    source_box: Box
    original_rgb_hex: str
    parents: tuple[ObservationId, ...]
    band_id: ObservationId
    traces: tuple[int, ...]
    confirmed: bool

    def __post_init__(self):
        if (len(self.parents) != SPATIAL_SUPPORT_REGION_COUNT or len(set(self.parents)) != len(self.parents)
                or not self.traces or tuple(sorted(set(self.traces))) != self.traces or not self.band_id
                or type(self.confirmed) is not bool
                or len(self.original_rgb_hex) != 12*self.source_box.width*self.source_box.height):
            raise ValueError("strip scene lost its original pixels, ordered probes or separate parents")


@dataclass(frozen=True, slots=True)
class RetiredSceneEnd:
    role_index: int
    observation_id: ObservationId
    band_id: ObservationId
    original_extent: FiniteInterval
    scene_before_px: float
    guard_px: int

    def __post_init__(self):
        if (self.role_index != 1 or not self.observation_id or not self.band_id or self.guard_px <= 0
                or self.band_id == self.observation_id or not math.isfinite(self.scene_before_px)
                or self.original_extent.maximum+2*self.guard_px+1e-7 >= self.scene_before_px):
            raise ValueError("retired first ending must cut into its own connected picture")


def _partial_end(edge, traces):
    return (edge.measurement_basis == BoundaryEdgeMeasurementBasis.DIRECT_TRACE and edge.polarity == -1
            and edge.evidence_state == BoundaryEvidenceState.SUPPORT and edge.qualified_anchor_roles == (BoundaryRole.END,)
            and edge.sequence_connection_constraint is None and edge.physical_line_region is not None
            and edge.full_direction_interval_degrees is not None and len(edge.trace_coordinates_px) <= len(traces)
            and independent_spatial_support_count(traces, edge.trace_coordinates_px) == SPATIAL_SUPPORT_REGION_COUNT-1)


def _reaches_probe(core, box, traces, local, gap):
    # A complete local run and a transverse step, on every original
    # trace and on both integer neighbours of the line reference.
    if core is None or box.height < local+2:
        return False
    for t in traces:
        i = t-box.left
        if (i <= gap or i+gap+1 >= box.width or not core[-1-local:-1, i].all()
                or not core[-2, i-gap:i+gap+1].all()):
            return False
    return True


def measure_first_strip_scene(source, shape, query, strip, texture, stock, walls, edges, work, saved):
    if strip is None or len(texture.strip_chains) != 2 or not walls or not strip.probes:
        return None
    n = len(texture.confirmed)+len(stock)+len(walls)+len(edges)*(1+len(query.trace_positions_px))
    if not work.reserve(Stage.STOCK_OPTICAL_SCENE_APERTURE, 8192+128*n, 16384+256*n):
        return None
    past = strip.probes[0][0]
    local, broad, gap = (f(query.boundary_axis_scale_px_per_mm.maximum)
                         for f in (SPEC.local_window_px, SPEC.broad_material_window_px, SPEC.transition_gap_px))
    transverse = SPEC.broad_material_window_px(query.trace_axis_scale_px_per_mm.maximum)
    pad = (transverse-1)//2
    original = query.trace_positions_px
    if not (0 < gap < pad and original and any(e.canonical_position_px < past and _partial_end(e, original)
                                                for e in edges)):
        return None
    nearest = {}
    for ray in texture.confirmed:
        if ray.ordinal != 1 or not ray.separate_from_stock or ray.cell.bottom > past:
            continue
        if ray.region not in nearest or ray.cell.top > nearest[ray.region].cell.top:
            nearest[ray.region] = ray
    if set(nearest) != set(range(SPATIAL_SUPPORT_REGION_COUNT)):
        return None
    selected = tuple(nearest[k] for k in range(SPATIAL_SUPPORT_REGION_COUNT))
    boxes = tuple(r.cell for r in selected)
    parents = tuple(r.scene_parent_id for r in selected)
    pre = min(b.top for b in boxes)-broad
    left, right = original[0]-pad, original[-1]+pad+1
    wall = walls[0]
    low, high = wall.original_stock_columns
    if (len(set(parents)) != len(parents) or not 0 <= pre < wall.first <= past <= wall.first+len(wall.material)
            or not 0 <= low <= left < right <= high <= shape[1]
            or any(not left <= b.left < b.right <= right for b in boxes)):
        return None
    box = Box(left, pre, right, past)
    sites = box.width*box.height
    keep = 4096+12*sites
    if not work.reserve(Stage.STOCK_OPTICAL_SCENE_APERTURE, 8192+224*sites, keep+96*sites+16384, retain=keep):
        return None
    if source is None:
        if saved is None or saved.source_box != box:
            raise ValueError("first scene changed its original image rectangle")
        pixels = _read_rgb(saved.original_rgb_hex, (box.height, box.width))
    else:
        pixels = source[pre:past, left:right]
    film = np.max(stock, axis=0).astype(np.int32)+NATIVE_CODE
    scanner = np.min([side.outward_rgb_minimum for w in walls for side in w.sides], axis=0).astype(np.int32)-NATIVE_CODE
    # Ignore every pixel in or behind the original barrier. Do not
    # include a piece of the following frame in the connected component.
    excluded = np.zeros(pixels.shape[:2], dtype=bool)
    excluded[wall.first-pre:] = np.maximum.accumulate(wall.material[:past-wall.first, left:right], axis=0)
    core = _scene_root(pixels, box, boxes, film, scanner, excluded=excluded)
    traces = tuple(sorted(set((*original, (shape[1]-1)//2, shape[1]//2))))
    return FirstStripScene(box, _rgb_bytes(pixels), parents, strip.band_ids[0], traces,
                           _reaches_probe(core, box, traces, local, gap))


def refute_retired_end(scene, roles, variants, edge, guard, limit):
    """Only the removed obligation may be retired, never the member."""
    if scene is None or not scene.confirmed or not variants or edge is None or guard <= 0 or roles.direction != 1:
        return None, 0
    traces = tuple(t for t, _ in roles.compartments[0].original_trace_bounds)
    vertices = 0 if edge.physical_line_region is None else len(edge.physical_line_region.vertices)
    cost = 1024+64*(len(variants)+1)*(1+vertices+len(traces)+len(edge.transition_ids))
    if cost > limit:
        return None, 0
    if (not _partial_end(edge, traces) or set(scene.traces) != set((*traces, math.floor(edge.reference_trace_px),
            math.ceil(edge.reference_trace_px))) or not set(edge.trace_coordinates_px) <= set(traces)
            or tuple(sorted(set(edge.trace_coordinates_px))) != edge.trace_coordinates_px
            or len(edge.transition_ids) != len(edge.trace_coordinates_px)
            or edge.physical_line_region.reference_trace_px != edge.reference_trace_px):
        return None, cost
    domain = FiniteInterval(edge.trace_coordinates_px[0]-.5, edge.trace_coordinates_px[-1]+.5)
    spans = [edge.full_position_interval_px, edge.effective_full_position_interval_px]
    if edge.position_protection_interval_px is not None:
        spans.append(edge.position_protection_interval_px)
    spans.append(native_sequence_projection(edge.effective_full_position_interval_px,
        edge.full_direction_interval_degrees, edge.reference_trace_px, edge.physical_line_region, domain))
    for key, trace in zip(edge.transition_ids, edge.trace_coordinates_px, strict=True):
        point = roles.positions_by_transition.get(key)
        if point is None or point[0] != trace:
            return None, cost
        spans.append(point[1])
    for fit in variants:
        binding = fit.role_bindings[1]
        if (fit.template.direction != 1 or fit.template.count != len(roles.compartments)
                or binding is None or binding.observation_id != edge.observation_id
                or binding.use != SequenceBindingUse.PHASE_ANCHOR or binding.line_evidence is None):
            return None, cost
        line = binding.line_evidence
        if (line.observation_id != edge.observation_id or line.sequence_connection_constraint is not None
                or line.reference_trace_px != edge.reference_trace_px or line.physical_line_region != edge.physical_line_region
                or line.physical_position_offset_px != FiniteInterval.exact(0.)):
            return None, cost
        spans.extend((fit.model_full_role_intervals_px[1], binding.full_position_interval_px,
                      native_sequence_projection(binding.full_position_interval_px, line.fit_direction_interval_degrees,
                                                 line.reference_trace_px, line.physical_line_region, domain)))
    extent = FiniteInterval(min(v.minimum for v in spans), max(v.maximum for v in spans))
    before = scene.source_box.bottom-2.5
    if extent.maximum+2*guard+1.e-7 >= before:
        return None, cost
    return RetiredSceneEnd(1, edge.observation_id, scene.band_id, extent, before, guard), cost
