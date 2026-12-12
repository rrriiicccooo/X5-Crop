"""Recover original signed rays for a terminal whose inner face was aggregated."""

from dataclasses import dataclass
import math

from ...domain import ObservationId
from .line_observations import PhysicalLineRegion
from .measurement_model import PhotoBoundaryTransition
from .model import BoundaryEvidenceState, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC, SPATIAL_SUPPORT_REGION_COUNT
from .native_contact_photo_span import PhotoSpanFace
from .native_separator_face_extension import StockFrontRay
from .observation_types import BoundaryEdgeMeasurementBasis, SeparatorBandMeasurementBasis, SeparatorMaterialPolarity
from .robust_line_fit import intersect_physical_line_regions, physical_line_region


@dataclass(frozen=True, slots=True)
class TerminalSignedFaceRegistration:
    original_band_id: ObservationId
    original_edge_id: ObservationId
    original_ray: StockFrontRay
    replacement_ray: StockFrontRay
    original_region: PhysicalLineRegion
    aggregate_region: PhysicalLineRegion


def _ray(point):
    return StockFrontRay(point.transition_id, point.trace_coordinate_px, point.physical_position_interval_px)


def recover_registered_terminal_face(query, inner, outer, edges, raw, bands, signed_rays, *, increasing):
    """Retain one same-query signed alternative already registered by the original measurements."""
    position = inner.physical_line_region
    if (position is None or inner.measurement_basis != BoundaryEdgeMeasurementBasis.CROSS_HEIGHT_AGGREGATE
            or outer.trace_coordinates_px != query.trace_positions_px):
        return None
    sign = -1 if increasing else 1
    originals = []
    for band in bands:
        if (band.measurement_basis != SeparatorBandMeasurementBasis.DIRECT_TRACE
                or band.evidence_state != BoundaryEvidenceState.SUPPORT
                or band.material_polarity != SeparatorMaterialPolarity.DARK
                or band.material_support_region_count != SPATIAL_SUPPORT_REGION_COUNT):
            continue
        inside, outside = ((band.left_edge_observation_id, band.right_edge_observation_id) if increasing else
                           (band.right_edge_observation_id, band.left_edge_observation_id))
        if outside != outer.observation_id:
            continue
        original = edges.get(inside)
        if (original is None or original.polarity != sign or original.physical_line_region is None
                or original.trace_coordinates_px != query.trace_positions_px):
            continue
        originals.append((band, original))
    if len(originals) != 1:
        return None
    (band, original), = originals
    if intersect_physical_line_regions(original.physical_line_region, position) is None:
        return None
    points = tuple(raw.get(identity) for identity in original.transition_ids)
    if (not all(isinstance(point, PhotoBoundaryTransition) for point in points)
            or tuple(point.trace_coordinate_px for point in points) != query.trace_positions_px
            or len({point.query_id for point in points}) != 1):
        return None
    inconsistent = tuple(point for point in points if point.polarity != sign)
    if len(inconsistent) != 1 or SPEC.maximum_missing_lattice_steps < 1:
        return None
    wrong, = inconsistent
    guard = position.project(wrong.trace_coordinate_px)
    old = wrong.physical_position_interval_px
    choices = []
    for point in signed_rays.get((wrong.query_id, wrong.trace_coordinate_px, sign), ()):
        interval = point.physical_position_interval_px
        if (max(guard.minimum, interval.minimum) <= min(guard.maximum, interval.maximum)
                and (interval.maximum < old.minimum or old.maximum < interval.minimum)):
            choices.append(point)
    if len(choices) != 1:
        return None
    replacement, = choices
    recovered = tuple(replacement if item == wrong else item for item in points)
    limit = math.tan(math.radians(SPEC.maximum_measurable_line_angle_degrees))
    measured = physical_line_region(tuple((item.trace_coordinate_px, item.physical_position_interval_px)
                                          for item in recovered), limit, inner.reference_trace_px)
    if measured is None or intersect_physical_line_regions(measured, position) is None:
        return None
    plan = TerminalSignedFaceRegistration(band.observation_id, original.observation_id,
        _ray(wrong), _ray(replacement), original.physical_line_region, position)
    return PhotoSpanFace(inner.observation_id, sign, tuple(map(_ray, recovered))), plan


def terminal_face_recovery_count(outer_material, edges, measurements, bands):
    direct_dark_faces = {identity for band in bands
        if band.measurement_basis == SeparatorBandMeasurementBasis.DIRECT_TRACE
        and band.evidence_state == BoundaryEvidenceState.SUPPORT
        and band.material_polarity == SeparatorMaterialPolarity.DARK
        and band.material_support_region_count == SPATIAL_SUPPORT_REGION_COUNT
        for identity in (band.left_edge_observation_id, band.right_edge_observation_id)}
    if not any(boundary.exterior_edge_observation_id in direct_dark_faces
               and boundary.material_polarities == (SeparatorMaterialPolarity.DARK,)
               and boundary.independent_support_region_count == SPATIAL_SUPPORT_REGION_COUNT
               and (edge := edges.get(boundary.boundary_edge_observation_id)) is not None
               and edge.measurement_basis == BoundaryEdgeMeasurementBasis.CROSS_HEIGHT_AGGREGATE
               for boundary in outer_material):
        return 0
    return sum(len(measurement.transitions) for measurement in measurements if measurement.coverage.complete)


def index_terminal_face_recovery_rays(measurements):
    indexed = {}
    for measurement in measurements:
        if measurement.coverage.complete:
            for point in measurement.transitions:
                key = (point.query_id, point.trace_coordinate_px, point.polarity)
                indexed.setdefault(key, []).append(point)
    return indexed
