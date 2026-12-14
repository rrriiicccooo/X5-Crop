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
from .native_material_compartments import NativeMaterialCompartment, NativeMaterialPartition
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


def measure_single_scene(source, shape, query, occupancy, edges, raw, template, work, *, replay=None):
    """Only refute the opposite role of the contacted edge. Never measure W, H or a crop here."""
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
    measured = SingleSceneRead(face.observation_id, after, span, _rgb_bytes(rgb), tuple(reads))
    # One user-confirmed exposure, no internal wall and no truncated source domain.
    extent = FiniteInterval(-.5, length - .5)
    photo = NativeMaterialCompartment(1, extent, tuple((trace, extent) for trace in traces), tuple(range(len(reads))))
    near = selected[:SPATIAL_SUPPORT_REGION_COUNT] if after else selected[-SPATIAL_SUPPORT_REGION_COUNT:]
    roles = NativeOrdinalRoleEvidence(template.direction, (photo,),
        tuple((box, i % SPATIAL_SUPPORT_REGION_COUNT) for i, (_, box) in enumerate(selected)),
        tuple(key for key, _ in selected), (), allow_scene_role_refutation=False,
        verified_terminal_scenes=tuple((1, box, key) for key, box in near), require_all_terminal_regions=True,
        single_scene_contact=(face.observation_id, after))
    return measured, NativeMaterialPartition((photo,), ()), roles
