"""Distinguish the two roles of one measured edge on a one-exposure scan."""

from dataclasses import dataclass
import math

import numpy as np

from ...domain import Box, FiniteInterval, ObservationId
from ..evidence.content_occupancy import _two_dimensional_structure
from ..evidence.content_occupancy_model import CONTENT_OCCUPANCY_MEASUREMENT_SPEC as CONTENT
from .model import (
    BoundaryRole, NATIVE_CODE, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC, SPATIAL_SUPPORT_REGION_COUNT,
    spatial_support_region_index,
)
from .native_aperture_raster import _scene_candidate_cells
from .native_clipped_optical_ordinals import _read_rgb, _rgb_bytes
from .native_compartment_work import NativeCompartmentStage
from .native_contact_separator import exact_exterior_anchor
from .native_contact_separator_model import NativeContactExteriorAnchor
from .native_exterior_contrast import outward_stock_contacts
from .native_material_compartments import NativeMaterialCompartment, NativeMaterialPartition
from .native_optical_compartments import optical_compartment_kernels
from .native_ordinal_role_evidence import NativeOrdinalRoleEvidence
from .native_photo_material_membership import _native_luma
from .native_separator_face_extension import _original_face
from .observation_types import BoundaryEdgeMeasurementBasis


@dataclass(frozen=True, slots=True)
class SingleSceneRead:
    edge_id: ObservationId
    scene_after: bool
    uniform_interval: tuple[int, int]
    trace_rgb_hex: str
    textures: tuple[tuple[ObservationId, Box, str], ...]
    transverse_rgb_hex: str = ""
    exterior_anchors: tuple[NativeContactExteriorAnchor, ...] = ()

    def __post_init__(self):
        anchors = self.exterior_anchors
        if anchors and (not self.transverse_rgb_hex or len(anchors) != 2
                or anchors[0].trace_px >= anchors[1].trace_px
                or anchors[0].exterior_rgb != anchors[1].exterior_rgb):
            raise ValueError("single exposure lost its two original exterior contacts")


def _scene_columns(occupancy, query, length):
    """Find the outermost columns supported by three distinct original components."""
    columns = {}
    for parent, box in _scene_candidate_cells(occupancy, (), query, source_limits=(0, length)):
        region = spatial_support_region_index(query.trace_positions_px, (box.left + box.right - 1) / 2)
        groups = columns.setdefault((box.top, box.bottom), ({}, {}, {}))
        groups[region].setdefault(parent, box)
    confirmed = []
    for interval, groups in columns.items():
        # A triple exists iff every pair covers >=2 parents and the union covers >=3.
        if (all(groups) and all(len(groups[i].keys() | groups[i-1].keys()) >= 2 for i in range(3))
                and len(set().union(*groups)) >= 3):
            confirmed.append(interval)
    if len(confirmed) < 2:
        return ()
    result = []
    for span in (min(confirmed), max(confirmed)):
        groups = columns[span]
        # Three distinct choices per region suffice for a matching of size three.
        a, b, c = (tuple(group)[:3] for group in groups)
        parents = next((x, y, z) for x in a for y in b for z in c if len({x, y, z}) == 3)
        result.extend((parent, group[parent]) for parent, group in zip(parents, groups, strict=True))
    return tuple(result) if len({key for key, _ in result}) == len(result) else ()


def _uniform_span(rgb, minimum):
    """Require one constant stretch at least as long as the widest allowed photo."""
    if minimum < 2 or len(rgb) < minimum:
        return None
    same = np.all(rgb == rgb[:, :1], axis=(1, 2))
    changes = np.flatnonzero(np.any(rgb[1:, 0] != rgb[:-1, 0], axis=1) | ~same[1:] | ~same[:-1]) + 1
    cuts = np.concatenate(([0], changes, [len(rgb)]))
    found = np.flatnonzero(np.diff(cuts) >= minimum)
    if len(found) != 1:
        return None
    index = found[0]
    return int(cuts[index]), int(cuts[index + 1])


def _contact(face, rgb, span, after, gap, window):
    """Keep the original peak and interval. Test the measured sides independently."""
    low, high = span
    color = rgb[low, 0].astype(np.int32)
    for i, ray in enumerate(face.rays):
        position = ray.position_px
        if after:
            if not position.minimum - window <= high - .5 <= position.maximum:
                return False
            first = math.ceil(position.maximum) + gap
        else:
            if not position.minimum <= low - .5 <= position.maximum + window:
                return False
            first = math.floor(position.minimum) - gap + 1 - window
        if (first < 0 or first + window > len(rgb)
                or not np.all(rgb[first:first + window, i] > color + NATIVE_CODE)):
            return False
    return True


def _connected_traces(rgb, span, face, after, traces, first, past, gap, window, broad):
    """Each successive pair of positions needs a common lit ray in each original region."""
    if after:
        starts = tuple(math.ceil(ray.position_px.maximum) + gap for ray in face.rays)
        low, high = min(starts), past
        if max(starts) + window > first:
            return False
    else:
        starts = tuple(math.floor(ray.position_px.minimum) - gap for ray in face.rays)
        low, high = first, max(starts) + 1
        if min(starts) - window + 1 < past:
            return False
    if high - low < max(2, broad):
        return False
    body = rgb[low:high]
    floor = rgb[span[0], 0].astype(np.int32)
    active = np.all(body > floor + NATIVE_CODE, axis=2)
    if not np.all(np.any(active[1:] & active[:-1], axis=1)):
        return False
    # Even at shadow detail, every region must remain distinct from the
    # exact uniform field on a common ray across every adjacent pair.
    above = np.all(body > floor, axis=2)
    linked = above[1:] & above[:-1]
    regions = np.array([spatial_support_region_index(traces, t) for t in traces])
    # Check the mean signal of every registered broad material window as
    # well. A few nonzero codes cannot establish continuity in a region.
    sums = np.empty((len(body) + 1, len(traces), 3), dtype=np.int64)
    sums[0] = 0
    np.cumsum(body, axis=0, dtype=np.int64, out=sums[1:])
    lit = np.all(sums[broad:] - sums[:-broad] > broad * (floor + NATIVE_CODE), axis=2)
    return all(np.all(np.any(support[:, regions == region], axis=1))
               for region in range(SPATIAL_SUPPORT_REGION_COUNT) for support in (linked, lit))


def _scene_exterior(source, replay, shape, query, reads, rgb):
    """Join the two original texture columns to both edges of the scanner background."""
    traces = query.trace_positions_px
    n = SPATIAL_SUPPORT_REGION_COUNT
    columns = tuple((box.top + box.bottom - 1) // 2 for _, box, _ in reads[::n])
    rows = source[list(columns)] if source is not None else _read_rgb(replay.transverse_rgb_hex, (2, shape[1]))
    encoded = _rgb_bytes(rows)
    if not np.array_equal(rows[:, traces], rgb[list(columns)]):
        raise ValueError("single exposure changed the original crossing pixels")
    kernels = optical_compartment_kernels(query)
    anchors = []
    for i, (x, row) in enumerate(zip(columns, rows, strict=True)):
        for _, box, saved in reads[n*i:n*(i+1)]:
            patch = _read_rgb(saved, (box.height, box.width))
            if not np.array_equal(row[box.left:box.right], patch[x - box.top]):
                raise ValueError("single exposure changed its original transverse texture")
        cuts = tuple(outward_stock_contacts(ray, *kernels, cut_limits=(len(ray) - depth, len(ray)))
                     for ray, depth in ((row[::-1], min(traces)), (row, len(row) - max(traces) - 1)))
        anchor = exact_exterior_anchor(x, row, cuts, kernels[1])
        if anchor is None or anchors and anchor.exterior_rgb != anchors[0].exterior_rgb:
            return encoded, ()
        anchors.append(anchor)
    return encoded, tuple(anchors)


def measure_single_scene(source, shape, query, occupancy, edges, raw, template, work, *, replay=None):
    """Refute incompatible roles only. Never measure W, H or a crop here."""
    traces = query.trace_positions_px
    if (template.count != 1 or not traces or occupancy is None or occupancy.lane_id != query.lane_id
            or len({spatial_support_region_index(traces, t) for t in traces}) != SPATIAL_SUPPORT_REGION_COUNT):
        return None
    candidates = tuple(face for edge in edges
        if edge.measurement_basis == BoundaryEdgeMeasurementBasis.DIRECT_TRACE
        and edge.trace_coordinates_px == traces and edge.physical_line_region is not None
        and edge.full_direction_interval_degrees is not None and edge.polarity in (-1, 1)
        and set(edge.qualified_anchor_roles) == {BoundaryRole.START, BoundaryRole.END}
        if (face := _original_face(edge, raw)) is not None
        and all(raw[key].peak_source is not None for key in edge.transition_ids))
    if not candidates:
        return None
    length = shape[0]
    count = occupancy.occupied_cell_count
    if not work.reserve(NativeCompartmentStage.APERTURE_SCENES, 16384 + 512 * count,
                        16384 + 2048 * count, retain=8192):
        return None
    selected = _scene_columns(occupancy, query, length)
    if not selected:
        return None
    first, past = selected[0][1].top, selected[-1][1].bottom
    width = template.frame_width_px
    # Schedule only when the two independent texture columns span a
    # potential photo except for at most one gap allowance at either end.
    if not width.minimum - 2 * template.gap_prior_px.maximum <= past - first <= width.maximum:
        return None
    scale = query.boundary_axis_scale_px_per_mm.maximum
    gap, window = SPEC.transition_gap_px(scale), SPEC.local_window_px(scale)
    pixels = length * len(traces)
    area = sum(box.width * box.height for _, box in selected)
    retained = 8192 + 12 * (pixels + area)
    if not work.reserve(NativeCompartmentStage.TERMINAL_CONTENT,
            8192 + 128 * pixels + 512 * area + 64 * len(candidates) * len(traces) * window,
            retained + 65536 + 128 * pixels + 256 * area, retain=retained):
        return None
    if source is None:
        if replay is None or len(replay.textures) != len(selected):
            raise ValueError("single exposure lost its original source evidence")
        rgb = _read_rgb(replay.trace_rgb_hex, (length, len(traces)))
    else:
        rgb = source[:, traces]
    span = _uniform_span(rgb, math.ceil(width.maximum))
    if span is None:
        return None
    low, high = span
    if high <= first:
        after = True
    elif past <= low:
        after = False
    else:
        return None
    contacts = tuple(face for face in candidates if _contact(face, rgb, span, after, gap, window)
        and all(past - .5 - ray.position_px.maximum <= width.maximum if after
                else ray.position_px.minimum - (first - .5) <= width.maximum for ray in face.rays))
    if len(contacts) != 1:
        return None
    face, = contacts
    reads = []
    for index, (parent, box) in enumerate(selected):
        if source is None and replay.textures[index][:2] != (parent, box):
            raise ValueError("single exposure changed the original texture cells")
        patch = (source[box.top:box.bottom, box.left:box.right] if source is not None
                 else _read_rgb(replay.textures[index][2], (box.height, box.width)))
        signal, fraction = _two_dimensional_structure(_native_luma(patch), np.asarray((0, box.width)),
            np.asarray((0, box.height)), spec=CONTENT)
        if (signal.item() < CONTENT.minimum_internal_gradient_signal_codes
                or fraction.item() < CONTENT.minimum_second_eigenvalue_fraction):
            return None
        reads.append((parent, box, _rgb_bytes(patch)))
    transverse, anchors = "", ()
    sites = 2 * shape[1]
    keep = 4096 + 12 * sites
    if (work.reserve(NativeCompartmentStage.SOURCE_EXTERIOR, 8192 + 128 * pixels + 512 * sites + 64 * area,
            keep + 65536 + 128 * pixels + 512 * sites + 32 * area, retain=keep)
            and _connected_traces(rgb, span, face, after, traces, first, past, gap, window,
                                  SPEC.broad_material_window_px(scale))):
        transverse, anchors = _scene_exterior(source, replay, shape, query, reads, rgb)
    measured = SingleSceneRead(face.observation_id, after, span, _rgb_bytes(rgb), tuple(reads), transverse, anchors)
    # One user-confirmed exposure, no internal wall and no truncated source domain.
    extent = FiniteInterval(-.5, length - .5)
    photo = NativeMaterialCompartment(1, extent, tuple((trace, extent) for trace in traces), tuple(range(len(reads))))
    near = selected[:SPATIAL_SUPPORT_REGION_COUNT] if after else selected[-SPATIAL_SUPPORT_REGION_COUNT:]
    roles = NativeOrdinalRoleEvidence(template.direction, (photo,),
        tuple((box, i % SPATIAL_SUPPORT_REGION_COUNT) for i, (_, box) in enumerate(selected)),
        tuple(key for key, _ in selected), (), allow_scene_role_refutation=bool(anchors),
        verified_terminal_scenes=tuple((1, box, key) for key, box in near), require_all_terminal_regions=True,
        single_scene_contact=(face.observation_id, after))
    return measured, NativeMaterialPartition((photo,), ()), roles
