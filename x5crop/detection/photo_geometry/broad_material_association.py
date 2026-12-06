"""Exact, bounded raw-peak association on a registered broad trace lattice."""

from __future__ import annotations

from dataclasses import dataclass
import math

from ...domain import ObservationId
from .cross_height_transition_measurement import spatial_region_trace_ordinals
from .measurement_model import BroadMaterialTraceObservation, PhotoBoundaryMeasurementQuery
from .measurement_points import TransitionPoint
from .model import PHOTO_BOUNDARY_MEASUREMENT_SPEC, PhotoBoundaryMeasurementSpec, spatial_support_region_index
from .physical_trace_association import (
    PhysicalAssociationState,
    PhysicalAssociationWork,
    associate_physical_trace_peaks,
)

BroadAssociationState = PhysicalAssociationState
BroadAssociationWork = PhysicalAssociationWork


@dataclass(frozen=True)
class BroadAssociationResult:
    state: BroadAssociationState
    input_transition_ids: tuple[ObservationId, ...]
    queried_traces: tuple[int, ...]
    reference_trace_px: float
    paths: tuple[tuple[ObservationId, ...], ...]
    work: BroadAssociationWork
    failure_reason: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.state, BroadAssociationState) or not isinstance(self.work, BroadAssociationWork):
            raise TypeError("broad association requires typed state and work")
        if (not isinstance(self.input_transition_ids, tuple)
                or any(not isinstance(identity, ObservationId) for identity in self.input_transition_ids)
                or tuple(sorted(set(self.input_transition_ids), key=str)) != self.input_transition_ids
                or not isinstance(self.queried_traces, tuple) or not self.queried_traces
                or any(type(trace) is not int for trace in self.queried_traces)
                or tuple(sorted(set(self.queried_traces))) != self.queried_traces
                or not math.isfinite(self.reference_trace_px)):
            raise ValueError("broad association input identity is invalid")
        inputs = set(self.input_transition_ids)
        if (not isinstance(self.paths, tuple)
                or any(not isinstance(path, tuple) or not path
                       or any(not isinstance(identity, ObservationId) for identity in path)
                       or len(set(path)) != len(path) or not set(path).issubset(inputs)
                       for path in self.paths)
                or tuple(sorted(set(self.paths), key=lambda path: tuple(map(str, path)))) != self.paths):
            raise ValueError("broad association paths changed input identities")
        if self.state == BroadAssociationState.BOUND_EXCEEDED:
            if self.paths or not isinstance(self.failure_reason, str) or not self.failure_reason:
                raise ValueError("bounded broad association cannot retain partial paths")
        elif self.failure_reason is not None:
            raise ValueError("complete broad association cannot retain a failure")
        p, t = len(inputs), len(self.queried_traces)
        work = self.work
        if (work.charged_work > 5 * p * p
                or work.seed_count > p
                or work.peak_search_depth > min(p, t)
                or work.peak_completed_path_count > p
                or len(self.paths) > work.peak_completed_path_count
                or work.peak_point_reference_count > 2 * p * t + 2 * t
                or work.peak_polygon_vertex_count > min(p, t) * (2 * t + 4) + 4 * t + 10
                or work.quota_region_check_count > 3 * (
                    work.seed_count + work.extension_attempt_count + work.created_path_count
                )):
            raise ValueError("broad association work exceeds its input bounds")

    @property
    def temporary_numeric_bytes(self) -> int:
        """Bound solver numeric/index storage, not Python heap or process RSS."""
        return (16 * self.work.peak_polygon_vertex_count
                + 8 * self.work.peak_point_reference_count
                + 64 * len(self.input_transition_ids) + 80 * len(self.queried_traces))

    def validate_query(
        self, query: PhotoBoundaryMeasurementQuery,
        observations: tuple[BroadMaterialTraceObservation, ...],
    ) -> None:
        if (self.input_transition_ids != tuple(sorted((raw.transition_id for raw in observations), key=str))
                or self.queried_traces != query.trace_positions_px
                or self.reference_trace_px != (query.trace_positions_px[0] + query.trace_positions_px[-1]) / 2):
            raise ValueError("broad association changed registered input identity")
        by_id = {raw.transition_id: raw for raw in observations}
        regions = spatial_region_trace_ordinals(self.queried_traces)
        for path in self.paths:
            raw = tuple(by_id[identity] for identity in path)
            ordinals = tuple(item.trace_ordinal for item in raw)
            if (tuple(sorted(set(ordinals))) != ordinals
                    or len({(item.polarity, item.background_side) for item in raw}) != 1
                    or not regions
                    or any(sum(ordinal in region for ordinal in ordinals) <= len(region) // 2
                           for region in regions)):
                raise ValueError("broad association path lost registered material support")


def associate_registered_broad_material(
    query: PhotoBoundaryMeasurementQuery,
    observations: tuple[BroadMaterialTraceObservation, ...],
    spec: PhotoBoundaryMeasurementSpec = PHOTO_BOUNDARY_MEASUREMENT_SPEC,
) -> BroadAssociationResult | None:
    if not observations:
        return None
    return associate_broad_material(
        tuple(TransitionPoint(raw, float(raw.trace_coordinate_px), raw.coordinate_px) for raw in observations),
        query.trace_positions_px,
        reference_trace_px=(query.trace_positions_px[0] + query.trace_positions_px[-1]) / 2,
        connection_px=spec.line_connection_allowance_px(query.boundary_axis_scale_px_per_mm.maximum),
        maximum_slope=math.tan(math.radians(spec.maximum_measurable_line_angle_degrees)),
        maximum_missing_lattice_steps=spec.maximum_missing_lattice_steps,
    )


def broad_family_sources_supported(
    identities, association_paths, source_regions,
) -> bool:
    """Certify a native path subset or the complete existing region union.

    Geometry, one peak per trace and regional support remain caller-owned.
    A family cannot splice arbitrary pieces of mutually exclusive paths.
    """
    wanted = frozenset(identities)
    paths = tuple(frozenset(path) for path in association_paths)
    if not wanted:
        return False
    if any(wanted.issubset(path) for path in paths):
        return True
    parents = tuple(frozenset(region) for region in source_regions
                    if region and frozenset(region).issubset(wanted))
    return (len(parents) >= 2 and frozenset().union(*parents) == wanted
            and all(any(parent.issubset(path) for path in paths) for parent in parents))


def associate_broad_material(
    points: tuple[TransitionPoint, ...],
    queried_traces: tuple[int, ...],
    *,
    reference_trace_px: float,
    connection_px: float,
    maximum_slope: float,
    maximum_missing_lattice_steps: int,
) -> BroadAssociationResult:
    """Validate real Broad observations and delegate the numeric search.

    The shared owner never grants material authority.  This wrapper keeps the
    existing Broad input contract and converts only the typed numeric receipt
    back to the public Broad result; the original TransitionPoint objects are
    passed through without copying.
    """
    if (not isinstance(points, tuple) or not isinstance(queried_traces, tuple)
            or not queried_traces or any(type(trace) is not int for trace in queried_traces)
            or tuple(sorted(set(queried_traces))) != queried_traces
            or not math.isfinite(reference_trace_px)
            or not math.isfinite(connection_px) or connection_px < 0.0
            or not math.isfinite(maximum_slope) or maximum_slope < 0.0
            or type(maximum_missing_lattice_steps) is not int
            or maximum_missing_lattice_steps < 0):
        raise ValueError("broad association requires a registered lattice and finite bounds")
    for point in points:
        if (not isinstance(point, TransitionPoint)
                or not isinstance(point.transition, BroadMaterialTraceObservation)):
            raise TypeError("broad association requires actual typed broad peaks")
        raw = point.transition
        raw.__post_init__()
        if (not isinstance(raw.transition_id, ObservationId)
                or not math.isfinite(point.trace) or not math.isfinite(point.coordinate)
                or point.trace != raw.trace_coordinate_px or point.coordinate != raw.coordinate_px
                or type(raw.trace_ordinal) is not int
                or not 0 <= raw.trace_ordinal < len(queried_traces)
                or queried_traces[raw.trace_ordinal] != point.trace
                or raw.spatial_region_index != spatial_support_region_index(queried_traces, point.trace)):
            raise ValueError("broad peak leaves its registered trace identity")
    identities = tuple(sorted((point.transition.transition_id for point in points), key=str))
    if len(set(identities)) != len(points) or len({point.transition.query_id for point in points}) > 1:
        raise ValueError("broad association requires unique peaks from one query")
    # The shared owner creates its own identity tuple. Do not retain a second
    # P-entry numeric/index buffer throughout the unchanged bounded search.
    del identities
    physical = associate_physical_trace_peaks(
        points,
        queried_traces,
        reference_trace_px=reference_trace_px,
        connection_px=connection_px,
        maximum_slope=maximum_slope,
        maximum_missing_lattice_steps=maximum_missing_lattice_steps,
    )
    return BroadAssociationResult(
        physical.state,
        physical.input_transition_ids,
        physical.queried_traces,
        physical.reference_trace_px,
        physical.paths,
        physical.work,
        physical.failure_reason,
    )
