"""Prove a partial separator's trace domain against its own original photo."""

from dataclasses import dataclass
import math

import numpy as np
from scipy.ndimage import binary_erosion, label

from ...domain import Box, FiniteInterval, ObservationId
from .model import (
    NATIVE_CODE, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC, SPATIAL_SUPPORT_REGION_COUNT,
    independent_spatial_support_count,
)
from .native_clipped_optical_ordinals import _read_rgb, _rgb_bytes
from .native_compartment_work import NativeCompartmentStage
from .observation_types import BoundaryEdgeMeasurementBasis, BoundaryEvidenceState, SeparatorBandMeasurementBasis
from .template_photo_support import native_sequence_projection


@dataclass(frozen=True, slots=True)
class GuardedSceneApertureRay:
    trace: int
    original_edge_px: FiniteInterval
    top_scene: tuple[int, int]
    bottom_scene: tuple[int, int]


@dataclass(frozen=True, slots=True)
class GuardedSceneApertureFace:
    edge_id: ObservationId
    partner_id: ObservationId
    physical_ordinal: int
    increasing_side: bool
    rays: tuple[GuardedSceneApertureRay, ...]

    def __post_init__(self):
        traces = tuple(ray.trace for ray in self.rays)
        if (not self.edge_id or not self.partner_id or self.edge_id == self.partner_id or self.physical_ordinal < 1
                or not traces or traces != tuple(sorted(set(traces)))
                or any(not ray.top_scene[1] < ray.trace < ray.bottom_scene[1] for ray in self.rays)):
            raise ValueError('scene aperture requires ordered original traces and both scene flanks')


@dataclass(frozen=True, slots=True)
class GuardedSceneApertureRead:
    source_box: Box
    original_rgb_hex: str
    face: GuardedSceneApertureFace | None


def _ray_edge_interval(edge, original, trace):
    domain = FiniteInterval(trace - .5, trace + .5)
    projected = native_sequence_projection(edge.effective_full_position_interval_px, edge.full_direction_interval_degrees,
        edge.reference_trace_px, edge.physical_line_region, domain)
    return FiniteInterval(min(projected.minimum, original.minimum), max(projected.maximum, original.maximum))


def _scene_reaches(cored, box, trace, edge_interval, increasing, kernel, angle):
    near = max(box.left, trace - kernel // 2)
    far = min(box.right, trace + kernel // 2 + 1)
    if increasing:
        first = max(box.top, math.ceil(edge_interval.maximum) - 2 * kernel)
        past = min(box.bottom, math.floor(edge_interval.minimum) - 1)
        if first >= past:
            # A wide uncertainty band can empty the original local search.
            # Look on the known photo side of the nearest possible edge.
            first = max(box.top, math.ceil(edge_interval.minimum) - 2 * kernel)
    else:
        first = max(box.top, math.ceil(edge_interval.maximum) + 1)
        past = min(box.bottom, math.floor(edge_interval.minimum) + 2 * kernel)
        if first >= past:
            past = min(box.bottom, math.floor(edge_interval.maximum) + 2 * kernel)
    if first >= past or near >= far:
        return None
    positions, coordinates = np.nonzero(cored[first-box.top:past-box.top, near-box.left:far-box.left])
    if not len(positions):
        return None
    x = positions + first
    y = coordinates + near
    # Both searches use the farthest reach over the full unchanged interval.
    displacement = np.maximum(x + .5 - edge_interval.minimum, edge_interval.maximum - (x - .5)) * angle
    upper = y + .5 + displacement
    lower = y - .5 - displacement
    top, bottom = int(np.argmin(upper)), int(np.argmax(lower))
    if upper[top] > trace - .5 or lower[bottom] < trace + .5:
        return None
    return GuardedSceneApertureRay(trace, edge_interval, (int(x[top]), int(y[top])), (int(x[bottom]), int(y[bottom])))


def _scene_root(pixels, box, witnesses, stock_limit, scanner_limit, *, excluded=None):
    # Both classes are already anchored on the same TIFF. Use the same
    # pixel eligibility as the signed scene cells, then require one actual
    # component across all three independently verified original cells.
    signal = np.any(pixels > stock_limit, axis=2) & np.any(pixels < scanner_limit, axis=2)
    if excluded is not None:
        signal &= ~excluded
    labels, _ = label(signal)
    root = None
    for witness in witnesses:
        labels_at_scene = labels[witness.top-box.top:witness.bottom-box.top,
                                 witness.left-box.left:witness.right-box.left]
        previous = int(labels_at_scene[0, 0])
        if not previous or root is not None and root != previous or not np.all(labels_at_scene == previous):
            return None
        root = previous
    return binary_erosion(labels == root, structure=np.ones((3, 3), dtype=bool))


def measure_guarded_scene_apertures(source, query, guards, roles, scenes, coverage, stock_rgb, rails, depths,
                                    edges, bands, work, *, replay=None):
    if coverage is None:
        return ()
    planned = len(guards) * len(bands)
    if not work.reserve(NativeCompartmentStage.STOCK_OPTICAL_SCENE_APERTURE, 4096 + 128*planned,
                        4096 + 256*len(bands)):
        return ()
    traces = query.trace_positions_px
    sides = {(item.ordinal, item.increasing_side): item for item in scenes.supported_sides}
    plan = rails.plan
    kernel, guard = plan.kernels[1:]
    stock_limit = stock_rgb.max(axis=0).astype(np.int32) + NATIVE_CODE
    scanner_limit = np.min(tuple(side.outward_rgb_minimum for side in plan.rails), axis=0) - NATIVE_CODE
    angle = math.tan(math.radians(SPEC.maximum_measurable_line_angle_degrees))
    original = iter(()) if replay is None else iter(replay)
    result = []

    def observe(edge, partner, ordinal, increasing):
        scene = sides.get((ordinal, increasing))
        if scene is None:
            return
        witnesses = tuple(roles.original_witnesses[index][0] for index in scene.witnesses)
        span, _ = coverage.intervals[ordinal - 1]
        first, past = math.ceil(span.minimum + .5), math.floor(span.maximum + .5)
        if increasing:
            first = max(first, min(box.top for box in witnesses) - kernel)
        else:
            past = min(past, max(box.bottom for box in witnesses) + kernel)
        if first >= past:
            return
        tile = slice(first // plan.cell_stride, (past - 1) // plan.cell_stride + 1)
        near = int(depths[0][tile].max()) + guard
        far = plan.source_normal_length - int(depths[1][tile].max()) - guard
        if not all(first <= b.top < b.bottom <= past and near <= b.left < b.right <= far for b in witnesses):
            return
        if not near < edge.trace_coordinates_px[0] <= edge.trace_coordinates_px[-1] < far:
            return
        raw = roles.raw_positions_for(edge)
        if tuple(sorted(raw)) != edge.trace_coordinates_px:
            return
        box = Box(near, first, far, past)
        sites = box.width * box.height
        retained = 4096 + 12 * sites + 512 * len(raw)
        if not work.reserve(NativeCompartmentStage.STOCK_OPTICAL_SCENE_APERTURE, 8192 + 192 * sites,
                            retained + 48 * sites, retain=retained):
            return
        if replay is None:
            pixels = source[box.top:box.bottom, box.left:box.right]
            encoded = _rgb_bytes(pixels)
        else:
            saved = next(original, None)
            if saved is None or saved.source_box != box:
                raise ValueError('guarded aperture moved its original paired photo read')
            encoded = saved.original_rgb_hex
            pixels = _read_rgb(encoded, (box.height, box.width))
        core = _scene_root(pixels, box, witnesses, stock_limit, scanner_limit)
        rays = () if core is None else tuple(_scene_reaches(core, box, trace,
            _ray_edge_interval(edge, raw[trace], trace), increasing, kernel, angle) for trace in edge.trace_coordinates_px)
        face = (GuardedSceneApertureFace(edge.observation_id, partner.observation_id, ordinal, increasing, rays)
                if rays and all(ray is not None for ray in rays) else None)
        result.append(GuardedSceneApertureRead(box, encoded, face))

    bands = tuple(band for band in bands if band.evidence_state == BoundaryEvidenceState.SUPPORT
                  and band.measurement_basis == SeparatorBandMeasurementBasis.DIRECT_TRACE
                  and band.material_support_region_count == SPATIAL_SUPPORT_REGION_COUNT - 1)
    for wall, divider in enumerate(guards, 1):
        attempted = set()
        for band in bands:
            if (band.left_edge_observation_id not in divider.left_ids
                    or band.right_edge_observation_id not in divider.right_ids):
                continue
            left, right = (edges[identity] for identity in (band.left_edge_observation_id, band.right_edge_observation_id))
            original_pair = (left.observation_id, right.observation_id)
            if left.polarity != -1 or right.polarity != 1 or original_pair in attempted:
                continue
            attempted.add(original_pair)
            for edge, partner, ordinal, increasing in ((left, right, wall, True), (right, left, wall+1, False)):
                if (edge.measurement_basis in (BoundaryEdgeMeasurementBasis.DIRECT_TRACE, BoundaryEdgeMeasurementBasis.DIRECT_WITH_AGGREGATE)
                        and edge.physical_line_region is not None and edge.full_direction_interval_degrees is not None
                        and independent_spatial_support_count(traces, edge.trace_coordinates_px) == SPATIAL_SUPPORT_REGION_COUNT - 1):
                    observe(edge, partner, ordinal, increasing)
    if replay is not None and next(original, None) is not None:
        raise ValueError('guarded aperture retained an unplanned source measurement')
    return tuple(result)


def guarded_scene_aperture_supports(fit, direct, faces):
    """Check literal scene reach for every original trace of each partial role."""
    if direct is None or not faces:
        return False
    required = direct.aperture_domain_required_role_indices
    if not required or len(required) != len(faces):
        return False
    facts = {fact.role_index: fact for fact in direct.facts}
    slope = math.tan(math.radians(SPEC.maximum_measurable_line_angle_degrees))
    for role, face in zip(required, faces, strict=True):
        ordinal = role // 2 + 1 if fit.template.direction > 0 else fit.template.count - role // 2
        increasing = bool(role % 2) == (fit.template.direction > 0)
        own = fit.role_bindings[role]
        adjacent = role + (1 if role % 2 else -1)
        other = fit.role_bindings[adjacent] if 0 <= adjacent < len(fit.role_bindings) else None
        if (own is None or own.line_evidence is None or other is None or other.line_evidence is None
                or own.line_evidence.physical_position_offset_px != FiniteInterval(0., 0.)
                or other.line_evidence.physical_position_offset_px != FiniteInterval(0., 0.)
                or (face.edge_id, face.partner_id, face.physical_ordinal, face.increasing_side)
                   != (own.observation_id, other.observation_id, ordinal, increasing)
                or tuple(ray.trace for ray in face.rays) != facts[role].trace_coordinates_px):
            return False
        line = own.line_evidence
        for ray in face.rays:
            extent = native_sequence_projection(own.full_position_interval_px, line.fit_direction_interval_degrees,
                line.reference_trace_px, line.physical_line_region, FiniteInterval(ray.trace -.5, ray.trace + .5))
            a, b = min(extent.minimum, ray.original_edge_px.minimum), max(extent.maximum, ray.original_edge_px.maximum)
            top_x, top_y = ray.top_scene
            bot_x, bot_y = ray.bottom_scene
            if ((max(top_x, bot_x) + .5 >= a if increasing else min(top_x, bot_x) - .5 <= b)
                    or top_y + .5 + slope * max(top_x + .5 - a, b - (top_x - .5)) > ray.trace - .5
                    or bot_y - .5 - slope * max(bot_x + .5 - a, b - (bot_x - .5)) < ray.trace + .5):
                return False
    return True
