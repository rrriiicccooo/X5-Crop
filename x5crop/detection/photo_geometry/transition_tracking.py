"""Connect registered transitions into finite physical edge runs."""

from __future__ import annotations

from bisect import bisect_left, bisect_right
from collections import defaultdict
from collections.abc import Callable, Sequence
from dataclasses import dataclass
import math
from statistics import median

from ...domain import EvidenceState, FiniteInterval, PositiveInterval
from .measurement_points import TransitionPoint
from .trace_support import (
    PIXEL_CENTER_HALF_EXTENT_PX,
    continuous_trace_support_fraction,
)
from .model import (
    MINIMUM_INDEPENDENT_SUPPORT_REGIONS,
    PHOTO_BOUNDARY_MEASUREMENT_SPEC,
    SPATIAL_SUPPORT_REGION_COUNT,
    PhotoBoundaryMeasurementSpec,
    independent_spatial_support_count,
)
from .measurement_model import PhotoBoundaryMeasurementSet, transition_background_preference_side
from .cross_height_transition_measurement import spatial_region_trace_ordinals
from .broad_material_transition_measurement import broad_material_trace_support_qualified
from .broad_material_association import BroadAssociationState
from .line_observations import (
    SideTransitionRegion,
    TransitionRegionMeasurementBasis,
)
from .physical_identity import physical_observation_id
from .robust_line_fit import physical_line_region


@dataclass
class _SideTrack:
    points: list[TransitionPoint]
    last_trace_index: int


def _coordinate_window(
    coordinates: Sequence[float], coordinate: float, distance_limit: float,
) -> range:
    """Conservatively index a sorted trace; the original distance test is final."""
    # Expand the radius before endpoint arithmetic: C - radius can cancel, so
    # moving only that endpoint by one ULP would not cover subtraction rounding.
    radius = math.nextafter(distance_limit, math.inf)
    lower = math.nextafter(coordinate - radius, -math.inf)
    upper = math.nextafter(coordinate + radius, math.inf)
    return range(
        bisect_left(coordinates, lower),
        bisect_right(coordinates, upper),
    )


def _unique_nearest(
    distances: list[tuple[float, int]],
    tie_tolerance_px: float,
) -> int | None:
    if not distances:
        return None
    ordered = sorted(distances)
    if (
        len(ordered) > 1
        and ordered[1][0] - ordered[0][0] <= tie_tolerance_px
    ):
        return None
    return ordered[0][1]


def provisional_cross_projection_interval(
    coordinate_interval_px: FiniteInterval,
    *,
    trace_coordinate_px: float,
    reference_trace_px: float,
    maximum_angle_degrees: float,
    numeric_uncertainty_px: float,
) -> FiniteInterval:
    """Project one per-trace run before the shared direction is known."""

    if (
        not math.isfinite(trace_coordinate_px)
        or not math.isfinite(reference_trace_px)
        or not math.isfinite(maximum_angle_degrees)
        or not 0.0 <= maximum_angle_degrees < 90.0
        or not math.isfinite(numeric_uncertainty_px)
        or numeric_uncertainty_px < 0.0
    ):
        raise ValueError("provisional cross projection is invalid")
    allowance = (
        abs(trace_coordinate_px - reference_trace_px)
        * math.tan(math.radians(maximum_angle_degrees))
        + numeric_uncertainty_px
    )
    return FiniteInterval(
        coordinate_interval_px.minimum - allowance,
        coordinate_interval_px.maximum + allowance,
    )


def _maximum_coverage_intervals(
    intervals: tuple[FiniteInterval, ...],
) -> tuple[
    int,
    tuple[tuple[frozenset[int], FiniteInterval], ...],
]:
    if not intervals:
        return 0, ()
    endpoints = sorted(
        {
            value
            for interval in intervals
            for value in (interval.minimum, interval.maximum)
        }
    )
    probes = list(endpoints)
    for left, right in zip(endpoints, endpoints[1:]):
        midpoint = (left + right) / 2.0
        if math.isfinite(midpoint):
            probes.append(midpoint)
    probes.sort()

    # Index the exact closed test used by FiniteInterval.contains. Only probe
    # positions where the support changes can produce a different alternative.
    epsilon = 1.0e-12
    entering = defaultdict(list)
    leaving = defaultdict(list)
    for index, interval in enumerate(intervals):
        first = bisect_left(probes, interval.minimum - epsilon)
        past = bisect_right(probes, interval.maximum + epsilon)
        if first < past:
            entering[first].append(index)
            leaving[past].append(index)
    active: set[int] = set()
    subsets: set[frozenset[int]] = set()
    maximum = 0
    for position in sorted(entering.keys() | leaving.keys()):
        active.difference_update(leaving.get(position, ()))
        active.update(entering.get(position, ()))
        count = len(active)
        if count > maximum:
            maximum = count
            subsets.clear()
        if count == maximum and count:
            # Match the original insertion order for tied numeric extrema.
            subsets.add(frozenset(index for index in sorted(active)))
    best_subsets = tuple(
        sorted(
            subsets,
            key=lambda subset: tuple(sorted(subset)),
        )
    )
    alternatives = tuple(
        (
            subset,
            FiniteInterval(
                max(intervals[index].minimum for index in subset),
                min(intervals[index].maximum for index in subset),
            ),
        )
        for subset in best_subsets
        if subset
    )
    return maximum, alternatives


def _track_transition_regions(
    measurement_sets: tuple[PhotoBoundaryMeasurementSet, ...],
    *,
    reference_trace_px: float,
    boundary_axis_scale_px_per_mm: PositiveInterval,
    support_interval_px: FiniteInterval | None = None,
    minimum_independent_support_regions: int = (
        MINIMUM_INDEPENDENT_SUPPORT_REGIONS
    ),
    spec: PhotoBoundaryMeasurementSpec = PHOTO_BOUNDARY_MEASUREMENT_SPEC,
    measurement_basis: TransitionRegionMeasurementBasis,
    _direct_polarity: int | None = None,
    _charge: Callable[[int], None] | None = None,
) -> tuple[SideTransitionRegion, ...]:
    """Track one typed transition source without assigning boundary roles.

    Sequence edges remain source/lane observations and therefore request two
    independent support regions here.  Top/bottom measurement may request one
    region: a local continuous segment is its minimum observation unit, while
    the cross-edge-family owner later proves repetition in a second region.
    """

    if _charge is not None and not callable(_charge):
        raise TypeError("transition tracking charge must be callable")
    if _direct_polarity is not None and (
        type(_direct_polarity) is not int
        or _direct_polarity not in {-1, 1}
    ):
        raise ValueError("direct transition polarity must be exactly -1 or +1")
    if (
        _direct_polarity is not None
        and measurement_basis != TransitionRegionMeasurementBasis.DIRECT_TRACE
    ):
        raise ValueError("direct polarity filtering requires direct traces")

    def charge(units: int) -> None:
        if _charge is not None:
            _charge(units)

    if _charge is not None:
        input_count = len(measurement_sets)
        for measurement in measurement_sets:
            input_count += len(measurement.query.trace_positions_px)
            input_count += len(
                measurement.transitions
                if measurement_basis
                == TransitionRegionMeasurementBasis.DIRECT_TRACE
                else measurement.cross_height_transitions
                if measurement_basis
                == TransitionRegionMeasurementBasis.CROSS_HEIGHT_AGGREGATE
                else measurement.broad_material_transitions
            )
        charge(64 * max(1, input_count))

    if (
        not 1
        <= minimum_independent_support_regions
        <= SPATIAL_SUPPORT_REGION_COUNT
        or any(
        item.state != EvidenceState.SUPPORTED or not item.coverage.complete
        for item in measurement_sets
        )
    ):
        return ()
    transition_by_id = {
        str(transition.transition_id): transition
        for item in measurement_sets
        for transition in (
            item.transitions
            if measurement_basis
            == TransitionRegionMeasurementBasis.DIRECT_TRACE
            else item.cross_height_transitions
            if measurement_basis
            == TransitionRegionMeasurementBasis.CROSS_HEIGHT_AGGREGATE
            else item.broad_material_transitions
        )
    }
    if _charge is not None:
        transition_count = len(transition_by_id)
        charge(
            32 * transition_count * max(1, transition_count.bit_length())
            + 64
        )
    transitions = tuple(
        sorted(
            (
                transition
                for transition in transition_by_id.values()
                if (
                    measurement_basis
                    != TransitionRegionMeasurementBasis.CROSS_HEIGHT_AGGREGATE
                    or transition.polarity != 0
                )
                and (
                    _direct_polarity is None
                    or transition.polarity == _direct_polarity
                )
                if support_interval_px is None
                or support_interval_px.contains(
                    float(transition.trace_coordinate_px),
                    epsilon=PIXEL_CENTER_HALF_EXTENT_PX,
                )
            ),
            key=lambda item: (
                item.trace_coordinate_px,
                item.coordinate_px,
                str(item.transition_id),
            ),
        )
    )
    if measurement_basis == TransitionRegionMeasurementBasis.CROSS_HEIGHT_AGGREGATE:
        if _charge is not None:
            charge(64 * max(1, len(measurement_sets)))
        trace_lattices = {
            item.query.trace_positions_px for item in measurement_sets
        }
        if len(trace_lattices) != 1:
            return ()
        lattice = next(iter(trace_lattices))
        regions = spatial_region_trace_ordinals(lattice)
        if not regions:
            return ()
        source_traces = tuple(
            lattice[region[len(region) // 2]] for region in regions
        )
    else:
        source_traces = tuple(
            sorted(
                {
                    trace
                    for item in measurement_sets
                    for trace in item.query.trace_positions_px
                }
            )
        )
    if _charge is not None:
        charge(64 * max(1, len(source_traces)))
    queried_traces = tuple(
        trace
        for trace in source_traces
        if support_interval_px is None
        or support_interval_px.contains(
            float(trace), epsilon=PIXEL_CENTER_HALF_EXTENT_PX
        )
    )
    if not transitions or not queried_traces:
        return ()
    if _charge is not None:
        charge(64 * max(1, len(queried_traces)))
    trace_to_index = {
        trace: index for index, trace in enumerate(queried_traces)
    }
    if _charge is not None:
        charge(64 * max(1, len(transitions)))
    by_trace: dict[int, list[TransitionPoint]] = defaultdict(list)
    for transition in transitions:
        by_trace[transition.trace_coordinate_px].append(
            TransitionPoint(
                transition=transition,
                trace=float(transition.trace_coordinate_px),
                coordinate=transition.coordinate_px,
            )
        )
    tie_tolerance = spec.paired_sampling_uncertainty_px
    connection_px = spec.line_connection_allowance_px(
        boundary_axis_scale_px_per_mm.maximum
    )
    maximum_slope = math.tan(
        math.radians(spec.maximum_measurable_line_angle_degrees)
    )

    if measurement_basis == TransitionRegionMeasurementBasis.BROAD_MATERIAL_TRACE:
        completed = []
        for measurement in measurement_sets:
            charge(64)
            association = measurement.broad_material_association
            if association is None:
                continue
            if association.state != BroadAssociationState.COMPLETE:
                return ()
            for path in association.paths:
                charge(64 * max(1, len(path)))
                points = [
                    TransitionPoint(
                        transition_by_id[str(identity)],
                        float(transition_by_id[str(identity)].trace_coordinate_px),
                        transition_by_id[str(identity)].coordinate_px,
                    )
                    for identity in path
                    if transition_by_id[str(identity)].trace_coordinate_px in trace_to_index
                ]
                if points:
                    completed.append(_SideTrack(points, trace_to_index[int(points[-1].trace)]))
    else:
        is_direct_trace = measurement_basis == TransitionRegionMeasurementBasis.DIRECT_TRACE

        active: list[_SideTrack] = []
        completed: list[_SideTrack] = []
        for trace in queried_traces:
            charge(64)
            trace_index = trace_to_index[trace]
            # Grouping the original (trace, coordinate, ID) order preserves
            # the point order and all duplicate-coordinate tie positions.
            current = by_trace.get(trace, ())
            if _charge is not None:
                current_count = len(current)
                charge(
                    32 * current_count
                    * max(1, current_count.bit_length())
                    + 64
                )
            coordinates = tuple(point.coordinate for point in current)
            eligible: list[_SideTrack] = []
            charge(64 * max(1, len(active)))
            for track in active:
                if (
                    trace_index - track.last_trace_index
                    <= spec.maximum_missing_lattice_steps + 1
                ):
                    eligible.append(track)
                else:
                    completed.append(track)
            active = eligible
            connected_points: set[int] = set()
            if _charge is not None:
                active_count = len(active)
                charge(
                    64 * max(1, active_count)
                    + 32
                    * active_count
                    * max(1, active_count.bit_length())
                    + 64
                )
            gaps = tuple(
                sorted(
                    {
                        trace_index - track.last_trace_index
                        for track in active
                    }
                )
            )
            # A contiguous track owns the first reciprocal-nearest opportunity.
            # A track using the single permitted missing step may only consume a
            # transition left unmatched by the contiguous class.  This prevents
            # one ambiguous fork from leaving an older ghost track that blocks
            # the same physical edge on every later trace.
            for gap in gaps:
                charge(64 * max(1, len(active)))
                track_indices = tuple(
                    index
                    for index, track in enumerate(active)
                    if trace_index - track.last_trace_index == gap
                )
                proposed_by_point: dict[int, list[tuple[float, int]]] = (
                    defaultdict(list)
                )
                nearest_by_track: dict[int, int | None] = {}
                for track_index in track_indices:
                    if _charge is not None:
                        charge(
                            16 + 4 * max(1, len(current).bit_length())
                        )
                    track = active[track_index]
                    last = track.points[-1]
                    allowance = (
                        abs(float(trace) - last.trace) * maximum_slope
                        + connection_px
                    )
                    distance_limit = allowance + 1.0e-12
                    candidate_range = _coordinate_window(
                        coordinates, last.coordinate, distance_limit,
                    )
                    if _charge is not None:
                        charge(64 * max(1, len(candidate_range)))
                    distances = [
                        (distance, point_index)
                        for point_index in candidate_range
                        if point_index not in connected_points
                        and (
                            is_direct_trace
                            or current[point_index].transition.polarity
                            == last.transition.polarity
                        )
                        and (
                            distance := abs(
                                coordinates[point_index] - last.coordinate
                            )
                        )
                        <= distance_limit
                    ]
                    if _charge is not None:
                        distance_count = len(distances)
                        charge(
                            32 * distance_count
                            * max(1, distance_count.bit_length())
                            + 64
                        )
                    nearest = _unique_nearest(distances, tie_tolerance)
                    nearest_by_track[track_index] = nearest
                    if nearest is not None:
                        distance = abs(
                            coordinates[nearest] - last.coordinate
                        )
                        proposed_by_point[nearest].append(
                            (distance, track_index)
                        )
                if _charge is not None:
                    proposal_count = sum(
                        len(proposals)
                        for proposals in proposed_by_point.values()
                    )
                    charge(
                        64 * max(1, proposal_count)
                        + 32
                        * proposal_count
                        * max(1, proposal_count.bit_length())
                        + 64
                    )
                nearest_track_by_point = {
                    point_index: _unique_nearest(proposals, tie_tolerance)
                    for point_index, proposals in proposed_by_point.items()
                }
                charge(64 * max(1, len(track_indices)))
                for track_index in track_indices:
                    point_index = nearest_by_track[track_index]
                    if (
                        point_index is not None
                        and nearest_track_by_point.get(point_index)
                        == track_index
                    ):
                        active[track_index].points.append(current[point_index])
                        active[track_index].last_trace_index = trace_index
                        connected_points.add(point_index)
            charge(64 * max(1, len(current)))
            for point_index, point in enumerate(current):
                if point_index not in connected_points:
                    active.append(_SideTrack([point], trace_index))
            still_active: list[_SideTrack] = []
            for track in active:
                if (
                    trace_index - track.last_trace_index
                    <= spec.maximum_missing_lattice_steps
                ):
                    still_active.append(track)
                else:
                    completed.append(track)
            active = still_active
        charge(64 * max(1, len(active)))
        completed.extend(active)

    # One local segment needs at least two distinct traces.  Repeated support
    # belongs to the later physical-family owner; it must not be demanded here
    # when top/bottom can be temporarily hidden by picture content or gaps.
    minimum_support = max(2, minimum_independent_support_regions)
    trace_extent = (queried_traces[0], queried_traces[-1])
    regions: dict[tuple[str, ...], SideTransitionRegion] = {}
    for track in completed:
        if _charge is not None:
            point_count = len(track.points)
            charge(
                64 * max(1, point_count)
                + 32 * point_count * max(1, point_count.bit_length())
                + 64
            )
        charge(64 * max(1, len(track.points)))
        if len(track.points) < minimum_support:
            continue
        points = tuple(
            sorted(
                track.points,
                key=lambda item: (
                    item.trace,
                    item.coordinate,
                    str(item.transition.transition_id),
                ),
            )
        )
        traces = tuple(point.trace for point in points)
        independent_regions = independent_spatial_support_count(
            trace_extent,
            traces,
        )
        if (
            len(set(traces)) < minimum_support
            or independent_regions < minimum_independent_support_regions
            or (
                measurement_basis == TransitionRegionMeasurementBasis.BROAD_MATERIAL_TRACE
                and not broad_material_trace_support_qualified(queried_traces, traces)
            )
        ):
            continue
        mean_gradient_z = (
            sum(point.transition.gradient_z for point in points)
            / len(points)
        )
        mean_tone_or_texture_z = (
            sum(
                max(point.transition.tone_z, point.transition.texture_z)
                for point in points
            )
            / len(points)
        )
        if measurement_basis == (
            TransitionRegionMeasurementBasis.BROAD_MATERIAL_TRACE
        ):
            qualified_strength = (
                independent_regions == SPATIAL_SUPPORT_REGION_COUNT
                and mean_tone_or_texture_z
                >= spec.tone_or_texture_z_minimum
            )
        else:
            qualified_strength = (
                mean_gradient_z >= spec.gradient_z_minimum
                and mean_tone_or_texture_z
                >= spec.tone_or_texture_z_minimum
            )
        if not qualified_strength:
            continue
        if measurement_basis == TransitionRegionMeasurementBasis.BROAD_MATERIAL_TRACE:
            # Association already proved this complete raw family feasible.
            # Localization peaks may curve within wide physical intervals;
            # maximum localization coverage cannot discard those raw facts or
            # turn a competing family into a shorter, more convenient one.
            charge(128 * max(1, len(points)) + 64)
            physical = physical_line_region(
                tuple((point.trace, point.transition.physical_position_interval_px)
                      for point in points),
                maximum_slope,
                reference_trace_px,
            )
            if physical is None:
                continue
            alternatives = ((frozenset(range(len(points))),
                             physical.project(reference_trace_px)),)
        else:
            charge(64 * max(1, len(points)))
            projected = tuple(
                provisional_cross_projection_interval(
                    point.transition.localization_interval_px,
                    trace_coordinate_px=point.trace,
                    reference_trace_px=reference_trace_px,
                    maximum_angle_degrees=(
                        spec.maximum_measurable_line_angle_degrees
                    ),
                    numeric_uncertainty_px=connection_px,
                )
                for point in points
            )
            charge(512 + 128 * len(projected) * len(projected))
            coverage, alternatives = _maximum_coverage_intervals(projected)
            if coverage < minimum_support or not alternatives:
                continue
        # Preserve every equal maximum-coverage line as a distinct physical
        # alternative.  Template fitting may resolve it with W, H, ordinal and
        # the other axis; lexical order may not choose one here.
        for selected_indices, position in alternatives:
            charge(64 * max(1, len(selected_indices)))
            selected = tuple(points[index] for index in sorted(selected_indices))
            selected_traces = tuple(point.trace for point in selected)
            independent_count = independent_spatial_support_count(
                queried_traces,
                selected_traces,
            )
            if (
                independent_count < minimum_independent_support_regions
                or (
                    measurement_basis == TransitionRegionMeasurementBasis.BROAD_MATERIAL_TRACE
                    and not broad_material_trace_support_qualified(queried_traces, selected_traces)
                )
            ):
                continue
            if _charge is not None:
                transition_count = len(selected)
                charge(
                    32
                    * transition_count
                    * max(1, transition_count.bit_length())
                    + 64
                )
            transition_ids = tuple(
                sorted(
                    (point.transition.transition_id for point in selected),
                    key=str,
                )
            )
            signature = tuple(map(str, transition_ids))
            charge(64 * max(1, len(selected)))
            centers = tuple(float(point.coordinate) for point in selected)
            center = median(centers)
            residual = median(abs(position - center) for position in centers)
            if _direct_polarity is None:
                region_id = physical_observation_id(
                    "side-region", *(str(item) for item in transition_ids)
                )
            else:
                region_id = physical_observation_id(
                    "sequence-polarity-region",
                    _direct_polarity,
                    *(str(item) for item in transition_ids),
                )
            regions[signature] = SideTransitionRegion(
                region_id=str(region_id),
                position_interval_px=position,
                transition_ids=transition_ids,
                trace_support_count=len(selected),
                queried_trace_count=len(queried_traces),
                independent_support_region_count=independent_count,
                continuous_support_fraction=continuous_trace_support_fraction(
                    queried_traces,
                    selected_traces,
                    spec=spec,
                ),
                fit_residual_px=residual,
                mean_gradient_z=sum(
                    point.transition.gradient_z for point in selected
                )
                / len(selected),
                mean_tone_or_texture_z=sum(
                    max(point.transition.tone_z, point.transition.texture_z)
                    for point in selected
                )
                / len(selected),
                left_background_preference_fraction=(
                    sum(
                        transition_background_preference_side(point.transition) < 0
                        for point in selected
                    )
                    / len(selected)
                ),
                right_background_preference_fraction=(
                    sum(
                        transition_background_preference_side(point.transition) > 0
                        for point in selected
                    )
                    / len(selected)
                ),
                ambiguous=False,
                measurement_basis=measurement_basis,
            )
    if _charge is not None:
        region_count = len(regions)
        charge(
            32 * region_count * max(1, region_count.bit_length())
            + 64
        )
    return tuple(
        sorted(
            regions.values(),
            key=lambda item: (
                item.position_interval_px.center,
                item.region_id,
            ),
        )
    )


def track_side_transition_regions(
    measurement_sets: tuple[PhotoBoundaryMeasurementSet, ...],
    *,
    reference_trace_px: float,
    boundary_axis_scale_px_per_mm: PositiveInterval,
    support_interval_px: FiniteInterval | None = None,
    minimum_independent_support_regions: int = (
        MINIMUM_INDEPENDENT_SUPPORT_REGIONS
    ),
    spec: PhotoBoundaryMeasurementSpec = PHOTO_BOUNDARY_MEASUREMENT_SPEC,
) -> tuple[SideTransitionRegion, ...]:
    """Track direct single-trace transitions into physical segments."""

    return _track_transition_regions(
        measurement_sets,
        reference_trace_px=reference_trace_px,
        boundary_axis_scale_px_per_mm=boundary_axis_scale_px_per_mm,
        support_interval_px=support_interval_px,
        minimum_independent_support_regions=(
            minimum_independent_support_regions
        ),
        spec=spec,
        measurement_basis=TransitionRegionMeasurementBasis.DIRECT_TRACE,
    )


def track_cross_height_transition_regions(
    measurement_sets: tuple[PhotoBoundaryMeasurementSet, ...],
    *,
    reference_trace_px: float,
    boundary_axis_scale_px_per_mm: PositiveInterval,
    spec: PhotoBoundaryMeasurementSpec = PHOTO_BOUNDARY_MEASUREMENT_SPEC,
) -> tuple[SideTransitionRegion, ...]:
    """Require all three fixed height regions for one weak joint line."""

    return _track_transition_regions(
        measurement_sets,
        reference_trace_px=reference_trace_px,
        boundary_axis_scale_px_per_mm=boundary_axis_scale_px_per_mm,
        support_interval_px=None,
        minimum_independent_support_regions=SPATIAL_SUPPORT_REGION_COUNT,
        spec=spec,
        measurement_basis=(
            TransitionRegionMeasurementBasis.CROSS_HEIGHT_AGGREGATE
        ),
    )


def track_broad_material_transition_regions(
    measurement_sets: tuple[PhotoBoundaryMeasurementSet, ...],
    *,
    reference_trace_px: float,
    boundary_axis_scale_px_per_mm: PositiveInterval,
    spec: PhotoBoundaryMeasurementSpec = PHOTO_BOUNDARY_MEASUREMENT_SPEC,
) -> tuple[SideTransitionRegion, ...]:
    """Consume each query's recorded association without merging lattices."""

    return tuple(
        region
        for measurement in measurement_sets
        for region in _track_transition_regions(
            (measurement,),
            reference_trace_px=reference_trace_px,
            boundary_axis_scale_px_per_mm=boundary_axis_scale_px_per_mm,
            support_interval_px=None,
            minimum_independent_support_regions=SPATIAL_SUPPORT_REGION_COUNT,
            spec=spec,
            measurement_basis=TransitionRegionMeasurementBasis.BROAD_MATERIAL_TRACE,
        )
    )
