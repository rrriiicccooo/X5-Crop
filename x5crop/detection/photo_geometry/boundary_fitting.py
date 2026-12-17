"""Robust format-role boundary fitting from one tracked observation family."""

from __future__ import annotations

from dataclasses import dataclass
import math

import numpy as np

from ...domain import EvidenceState, FiniteInterval, ObservationId, PositiveInterval
from ..robust_statistics import measurement_mad, measurement_median
from .measurement_points import TransitionPoint
from .model import (
    BoundaryAxis,
    BoundaryRole,
    MINIMUM_INDEPENDENT_SUPPORT_REGIONS,
    PHOTO_BOUNDARY_MEASUREMENT_SPEC,
    SPATIAL_SUPPORT_REGION_COUNT,
    PhotoBoundaryMeasurementSpec,
    independent_spatial_support_count,
)
from .measurement_model import PhotoBoundaryMeasurementSet
from .line_observations import (
    BoundaryFamilyFitReceipt,
    ConstrainedLineFitReceipt,
    PhotoBoundaryObservation,
    SourceCoordinateLine,
)
from .robust_line_fit import (
    LINE_REGION_ARITHMETIC_EPSILON_PX,
    TransitionLineFit,
    fit_complete_transition_line,
    fit_transition_line,
    physical_line_region,
    physical_slope_interval,
)
from .trace_support import (
    PIXEL_CENTER_HALF_EXTENT_PX,
    continuous_trace_support_fraction,
    source_spanning_continuous_trace_support,
)
from .physical_identity import physical_observation_id


def _source_line(
    boundary_axis: BoundaryAxis,
    source_axis_long: BoundaryAxis,
    slope: float,
    intercept: float,
    support: FiniteInterval,
) -> SourceCoordinateLine:
    norm = math.hypot(1.0, slope)
    if boundary_axis == BoundaryAxis.X:
        return SourceCoordinateLine(
            normal_x=1.0 / norm,
            normal_y=-slope / norm,
            offset_px=intercept / norm,
            support_projection_px=support,
            source_axis_long=source_axis_long,
        )
    return SourceCoordinateLine(
        normal_x=-slope / norm,
        normal_y=1.0 / norm,
        offset_px=intercept / norm,
        support_projection_px=support,
        source_axis_long=source_axis_long,
    )


def _canonical_rotation_degrees(
    source_axis_long: BoundaryAxis,
    slope: float,
) -> float:
    """Return the rotation-equivalent strip angle in source coordinates."""

    if source_axis_long not in {BoundaryAxis.X, BoundaryAxis.Y}:
        raise ValueError("source long axis is invalid")
    return math.degrees(math.atan(slope))


class BoundaryTransitionIndex:
    """Borrow one measured peak pool, preserving its order for every union fit."""

    def __init__(self, measurement):
        self.measurement = measurement
        self.entries = {peak.transition_id: (i, peak) for i, peak in enumerate(measurement.transitions)}
        if len(self.entries) != len(measurement.transitions):
            raise ValueError("indexed boundary measurement repeats a transition")

    def select(self, measurement, ids, *, source_order):
        if measurement is not self.measurement:
            raise ValueError("boundary index changed its measured pool")
        entries = [self.entries[key] for key in ids if key in self.entries]
        if source_order:
            entries.sort(key=lambda entry: entry[0])
        return tuple(point for _, point in entries)


def _prepare_boundary_points(
    measurement_set: PhotoBoundaryMeasurementSet,
    *,
    transition_ids: tuple[ObservationId, ...],
    role: BoundaryRole,
    support_interval_px: FiniteInterval | None,
    minimum_independent_support_regions: int,
    spec: PhotoBoundaryMeasurementSpec,
    transition_index: BoundaryTransitionIndex | None = None,
) -> tuple[tuple[TransitionPoint, ...], tuple[int, ...]] | None:
    """Check the one registered raw family before either numerical estimate."""

    if role not in {BoundaryRole.TOP, BoundaryRole.BOTTOM}:
        raise ValueError("format-role line requires top or bottom role")
    if not 1 <= minimum_independent_support_regions <= SPATIAL_SUPPORT_REGION_COUNT:
        raise ValueError("format-role support-region requirement is invalid")
    if (
        measurement_set.state != EvidenceState.SUPPORTED
        or not measurement_set.coverage.complete
        or not transition_ids
        or len(set(transition_ids)) != len(transition_ids)
    ):
        return None
    requested = {str(identity) for identity in transition_ids}
    queried_traces = tuple(
        trace
        for trace in measurement_set.query.trace_positions_px
        if support_interval_px is None
        or support_interval_px.contains(
            float(trace), epsilon=PIXEL_CENTER_HALF_EXTENT_PX
        )
    )
    queried_set = set(queried_traces)
    pool = (measurement_set.transitions if transition_index is None else
            transition_index.select(measurement_set, transition_ids, source_order=True))
    transitions = tuple(
        transition
        for transition in pool
        if str(transition.transition_id) in requested
        and transition.trace_coordinate_px in queried_set
    )
    if {str(item.transition_id) for item in transitions} != requested:
        return None
    if not queried_traces:
        return None
    points = tuple(
        TransitionPoint(
            transition=transition,
            trace=float(transition.trace_coordinate_px),
            coordinate=transition.coordinate_px,
        )
        for transition in transitions
    )
    minimum_support = 2
    if (
        len({point.trace for point in points}) < minimum_support
        or independent_spatial_support_count(
            queried_traces,
            tuple(point.trace for point in points),
        )
        < minimum_independent_support_regions
    ):
        return None
    if (
        float(np.mean([point.transition.gradient_z for point in points]))
        < spec.gradient_z_minimum
        or float(
            np.mean(
                [
                    max(
                        point.transition.tone_z,
                        point.transition.texture_z,
                    )
                    for point in points
                ]
            )
        )
        < spec.tone_or_texture_z_minimum
    ):
        return None
    return points, queried_traces


def fit_format_bound_boundary_observation(
    measurement_set: PhotoBoundaryMeasurementSet,
    *,
    transition_ids: tuple[ObservationId, ...],
    role: BoundaryRole,
    source_axis_long: BoundaryAxis,
    boundary_axis_scale_px_per_mm: PositiveInterval,
    support_interval_px: FiniteInterval | None = None,
    minimum_independent_support_regions: int = (
        MINIMUM_INDEPENDENT_SUPPORT_REGIONS
    ),
    spec: PhotoBoundaryMeasurementSpec = PHOTO_BOUNDARY_MEASUREMENT_SPEC,
) -> PhotoBoundaryObservation | None:
    """Fit one robust line from transitions bound to one fixed-format role.

    This is deliberately not a line-family search.  The observation owner
    binds one tracked run first; this function then estimates the sole raw
    line supported by that run.  Adding an unrelated transition therefore
    cannot create another slope candidate or move this observation.
    """

    prepared = _prepare_boundary_points(
        measurement_set, transition_ids=transition_ids, role=role,
        support_interval_px=support_interval_px,
        minimum_independent_support_regions=minimum_independent_support_regions,
        spec=spec,
    )
    if prepared is None:
        return None
    points, queried_traces = prepared
    fitted = fit_transition_line(points, boundary_axis_scale_px_per_mm.maximum, spec)
    return _observe_boundary_fit(
        fitted,
        measurement_set=measurement_set,
        queried_traces=queried_traces,
        role=role,
        source_axis_long=source_axis_long,
        boundary_axis_scale_px_per_mm=boundary_axis_scale_px_per_mm,
        minimum_independent_support_regions=minimum_independent_support_regions,
        spec=spec,
    )


@dataclass(frozen=True)
class _BoundaryFamilyInputs:
    measurement: PhotoBoundaryMeasurementSet
    points: tuple[TransitionPoint, ...]
    queried_traces: tuple[int, ...]
    role: BoundaryRole
    source_axis_long: BoundaryAxis
    boundary_scale: PositiveInterval
    spec: PhotoBoundaryMeasurementSpec


@dataclass(frozen=True)
class BoundaryFamilyFit:
    canonical_observation: PhotoBoundaryObservation | None
    receipt: BoundaryFamilyFitReceipt
    inputs: _BoundaryFamilyInputs | None
    robust_line: TransitionLineFit | None


def fit_boundary_family(
    measurement_set: PhotoBoundaryMeasurementSet,
    *,
    transition_ids: tuple[ObservationId, ...],
    role: BoundaryRole,
    source_axis_long: BoundaryAxis,
    boundary_axis_scale_px_per_mm: PositiveInterval,
    spec: PhotoBoundaryMeasurementSpec = PHOTO_BOUNDARY_MEASUREMENT_SPEC,
    transition_index: BoundaryTransitionIndex | None = None,
) -> BoundaryFamilyFit:
    """Evaluate the original canonical rule once for a complete raw union."""
    minimum_independent_support_regions = MINIMUM_INDEPENDENT_SUPPORT_REGIONS
    prepared = _prepare_boundary_points(
        measurement_set, transition_ids=transition_ids, role=role,
        support_interval_px=None,
        minimum_independent_support_regions=minimum_independent_support_regions,
        spec=spec, transition_index=transition_index,
    )
    if prepared is None:
        return BoundaryFamilyFit(
            None, BoundaryFamilyFitReceipt(None, (), None), None, None,
        )
    points, queried_traces = prepared
    fitted = fit_transition_line(points, boundary_axis_scale_px_per_mm.maximum, spec)
    original = _observe_boundary_fit(
        fitted,
        measurement_set=measurement_set,
        queried_traces=queried_traces,
        role=role,
        source_axis_long=source_axis_long,
        boundary_axis_scale_px_per_mm=boundary_axis_scale_px_per_mm,
        minimum_independent_support_regions=minimum_independent_support_regions,
        spec=spec,
    )
    retained = () if original is None else original.transition_ids
    canonical = original if set(retained) == set(transition_ids) else None
    receipt = BoundaryFamilyFitReceipt(fitted.receipt, retained, None)
    if canonical is not None:
        # Complete canonical families never enter the conditional recovery
        # body. Their raw observations and receipt are the retained result;
        # fitted arrays and prepared point buffers have no later consumer.
        return BoundaryFamilyFit(canonical, receipt, None, None)
    return BoundaryFamilyFit(
        None,
        receipt,
        _BoundaryFamilyInputs(
            measurement_set, points, queried_traces, role, source_axis_long,
            boundary_axis_scale_px_per_mm, spec,
        ),
        fitted,
    )


def complete_boundary_family_proposal(
    family: BoundaryFamilyFit,
) -> tuple[PhotoBoundaryObservation | None, BoundaryFamilyFitReceipt]:
    """Add only a conditional estimate after canonical inputs are frozen.

    Original fitting and qualification are reused. Physical feasibility and
    finite-precision optimization do not establish canonical family identity.
    """
    return _complete_boundary_observation(family)


def fit_registered_native_path(
    measurement_set: PhotoBoundaryMeasurementSet,
    *,
    transition_ids: tuple[ObservationId, ...],
    original: PhotoBoundaryObservation,
    source_axis_long: BoundaryAxis,
    boundary_axis_scale_px_per_mm: PositiveInterval,
) -> tuple[PhotoBoundaryObservation | None, BoundaryFamilyFitReceipt]:
    """Reuse the original run receipt and fit its complete measured path once."""
    spec = PHOTO_BOUNDARY_MEASUREMENT_SPEC
    receipt = BoundaryFamilyFitReceipt(original.fit_receipt, original.transition_ids, None)
    if not set(original.transition_ids) < set(transition_ids):
        raise ValueError("native path must strictly contain its original retained run")
    prepared = _prepare_boundary_points(
        measurement_set, transition_ids=transition_ids, role=original.role,
        support_interval_px=None,
        minimum_independent_support_regions=SPATIAL_SUPPORT_REGION_COUNT, spec=spec,
    )
    if prepared is None:
        return None, receipt
    points, queried_traces = prepared
    inputs = _BoundaryFamilyInputs(measurement_set, points, queried_traces, original.role,
                                   source_axis_long, boundary_axis_scale_px_per_mm, spec)
    return _complete_boundary_observation(
        BoundaryFamilyFit(None, receipt, inputs, None), exact_raw_intervals=True)


def _complete_boundary_observation(
    family: BoundaryFamilyFit, *, exact_raw_intervals: bool = False,
) -> tuple[PhotoBoundaryObservation | None, BoundaryFamilyFitReceipt]:
    inputs = family.inputs
    if family.canonical_observation is not None or inputs is None:
        return None, family.receipt
    evaluation = fit_complete_transition_line(
        inputs.points, inputs.boundary_scale.maximum, inputs.spec,
        initial_fit=family.robust_line,
        exact_raw_intervals=exact_raw_intervals,
    )
    receipt = BoundaryFamilyFitReceipt(
        family.receipt.robust_fit_receipt,
        family.receipt.robust_retained_transition_ids,
        evaluation,
    )
    solution = evaluation.solution
    if solution is None:
        return None, receipt
    residuals = np.asarray(solution.residuals, dtype=np.float64)
    residuals.flags.writeable = False
    conditional_fit = TransitionLineFit(
        slope=solution.slope, intercept=solution.intercept,
        residuals=residuals, selected_points=inputs.points,
        receipt=ConstrainedLineFitReceipt(
            method="physical_constraint_huber",
            cost=solution.cost, optimality_gap=solution.optimality_gap,
            work=evaluation.work,
        ),
    )
    conditional = _observe_boundary_fit(
        conditional_fit,
        measurement_set=inputs.measurement,
        queried_traces=inputs.queried_traces,
        role=inputs.role,
        source_axis_long=inputs.source_axis_long,
        boundary_axis_scale_px_per_mm=inputs.boundary_scale,
        minimum_independent_support_regions=MINIMUM_INDEPENDENT_SUPPORT_REGIONS,
        spec=inputs.spec,
        complete_union=True,
        exact_native_path=exact_raw_intervals,
    )
    expected = {point.transition.transition_id for point in inputs.points}
    if conditional is None or set(conditional.transition_ids) != expected:
        raise ValueError("verified complete-family fit lost a raw transition")
    return conditional, receipt


def _observe_boundary_fit(
    fitted: TransitionLineFit,
    *,
    measurement_set: PhotoBoundaryMeasurementSet,
    queried_traces: tuple[int, ...],
    role: BoundaryRole,
    source_axis_long: BoundaryAxis,
    boundary_axis_scale_px_per_mm: PositiveInterval,
    minimum_independent_support_regions: int,
    spec: PhotoBoundaryMeasurementSpec,
    complete_union: bool = False,
    exact_native_path: bool = False,
) -> PhotoBoundaryObservation | None:
    """Materialize the same measurement uncertainty for either representative."""
    minimum_support = 2
    slope = fitted.slope
    intercept = fitted.intercept
    residuals = fitted.residuals
    selected = fitted.selected_points
    angle = _canonical_rotation_degrees(source_axis_long, slope)
    if abs(angle) > spec.maximum_measurable_line_angle_degrees + 1.0e-9:
        return None
    # A shared physical edge must pass through every retained transition's
    # measured position interval.  The sole extra allowance is the named
    # small continuous-bend contract; it does not grow when unrelated image
    # lines contaminate the corridor.
    inlier_threshold = 0.0 if exact_native_path else (
        spec.inlier_minimum_threshold_mm
        * boundary_axis_scale_px_per_mm.maximum
    )
    predicted = np.asarray(
        [slope * point.trace + intercept for point in selected],
        dtype=np.float64,
    )
    interval_distance = np.asarray(
        [
            max(
                point.transition.physical_position_interval_px.minimum
                - value,
                0.0,
                value
                - point.transition.physical_position_interval_px.maximum,
            )
            for point, value in zip(selected, predicted, strict=True)
        ],
        dtype=np.float64,
    )
    inlier_mask = interval_distance <= inlier_threshold
    if complete_union:
        # Use exactly the numerical kernel's closed-interval arithmetic;
        # subtracting a distance first can disagree at a closed endpoint.
        inlier_mask = np.asarray([
            FiniteInterval(
                point.transition.physical_position_interval_px.minimum - inlier_threshold,
                point.transition.physical_position_interval_px.maximum + inlier_threshold,
            ).contains(value, epsilon=LINE_REGION_ARITHMETIC_EPSILON_PX)
            for point, value in zip(selected, predicted, strict=True)
        ], dtype=np.bool_)
    if complete_union and not bool(np.all(inlier_mask)):
        return None
    if int(np.count_nonzero(inlier_mask)) < minimum_support:
        return None
    inliers = tuple(
        point
        for point, keep in zip(selected, inlier_mask, strict=True)
        if bool(keep)
    )
    inlier_residuals = residuals[inlier_mask]
    traces = tuple(sorted(point.trace for point in inliers))
    independent_regions = independent_spatial_support_count(
        queried_traces,
        traces,
    )
    if independent_regions < minimum_independent_support_regions:
        return None
    continuity = continuous_trace_support_fraction(
        queried_traces,
        traces,
        spec=spec,
    )
    location_uncertainty = (
        measurement_mad(inlier_residuals)
        / math.sqrt(len(inliers))
        + spec.transition_coordinate_sampling_uncertainty_px
    )
    support = FiniteInterval(min(traces), max(traces))
    line = _source_line(
        measurement_set.query.boundary_axis,
        source_axis_long,
        slope,
        intercept,
        support,
    )
    normalized_uncertainty = location_uncertainty / math.hypot(1.0, slope)
    transition_width_uncertainty = measurement_median(np.asarray(
        [point.transition.localization_interval_px.width / 2.0 for point in inliers], dtype=np.float64))
    fit_residual = measurement_median(np.abs(inlier_residuals))
    fit_angle_uncertainty = math.degrees(
        math.atan2(
            spec.angle_endpoint_uncertainty_multiplier
            * location_uncertainty,
            max(spec.paired_sampling_uncertainty_px, support.width),
        )
    )
    full_angle_uncertainty = math.degrees(
        math.atan2(
            spec.angle_endpoint_uncertainty_multiplier
            * (
                location_uncertainty
                + fit_residual
                + transition_width_uncertainty
            ),
            max(spec.paired_sampling_uncertainty_px, support.width),
        )
    )
    maximum_slope = math.tan(
        math.radians(spec.maximum_measurable_line_angle_degrees)
    )
    physical_slope = physical_slope_interval(inliers, maximum_slope)
    # Keep the joint physical states alongside their direction marginal. The
    # statistical location band cannot substitute for the physical intercept.
    physical_region = physical_line_region(
        tuple((point.trace, point.transition.physical_position_interval_px)
              for point in sorted(inliers, key=lambda item: item.trace)),
        maximum_slope,
        support.center,
    )
    statistical_fit_angle = FiniteInterval(
        angle - fit_angle_uncertainty,
        angle + fit_angle_uncertainty,
    )
    residual_angle = FiniteInterval(
        angle - full_angle_uncertainty,
        angle + full_angle_uncertainty,
    )
    physical_angle = (
        None
        if physical_slope is None
        else FiniteInterval(
            math.degrees(math.atan(physical_slope.minimum)),
            math.degrees(math.atan(physical_slope.maximum)),
        )
    )
    # The robust fit supplies a representative statistical interval.  The
    # transition extents independently supply the complete physically
    # feasible direction interval.  A small continuous departure that makes
    # the exact straight-line intersection empty retains the residual-based
    # measurement interval; it is never repaired by a placement prior.
    full_angle = residual_angle
    if physical_angle is not None:
        full_angle = FiniteInterval(
            min(physical_angle.minimum, statistical_fit_angle.minimum),
            max(physical_angle.maximum, statistical_fit_angle.maximum),
        )
    selected_ids = tuple(
        sorted((point.transition.transition_id for point in inliers), key=str)
    )
    observation_kind = "format-role-bound-line"
    if complete_union:
        observation_kind = "native-photo-path-line" if exact_native_path else "constrained-family-line"
    observation_id = physical_observation_id(
        observation_kind,
        role.value,
        *(str(identity) for identity in selected_ids),
    )
    return PhotoBoundaryObservation(
        observation_id=observation_id,
        role=role,
        line=line,
        offset_interval_px=FiniteInterval(
            line.offset_px - normalized_uncertainty,
            line.offset_px + normalized_uncertainty,
        ),
        fit_residual_px=fit_residual,
        angle_interval_degrees=full_angle,
        trace_support_count=len(inliers),
        queried_trace_count=len(queried_traces),
        independent_support_region_count=independent_regions,
        continuous_support_fraction=continuity,
        transition_ids=selected_ids,
        fit_receipt=fitted.receipt,
        left_background_preference_fraction=(
            sum(
                point.transition.background_preference_side < 0
                for point in inliers
            )
            / len(inliers)
        ),
        right_background_preference_fraction=(
            sum(
                point.transition.background_preference_side > 0
                for point in inliers
            )
            / len(inliers)
        ),
        fit_angle_interval_degrees=statistical_fit_angle,
        source_spanning_continuous=(
            source_spanning_continuous_trace_support(
                queried_traces,
                traces,
                spec=spec,
            )
        ),
        trace_coordinates_px=tuple(
            int(point.transition.trace_coordinate_px)
            for point in sorted(inliers, key=lambda item: item.trace)
        ),
        trace_position_intervals_px=tuple(
            point.transition.physical_position_interval_px
            for point in sorted(inliers, key=lambda item: item.trace)
        ),
        physical_line_region=physical_region,
    )
