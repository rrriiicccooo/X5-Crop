"""Bounded direct enclosing-support pairing for fixed-H cross geometry."""

from __future__ import annotations

from bisect import bisect_left
from dataclasses import dataclass
from enum import Enum
import math
from typing import Sequence

from ...domain import EvidenceState, FiniteInterval
from ...formats import OUTPUT_PROTECTION_SPEC
from .interval_math import (
    midpoint as _midpoint_interval,
    subtract as _subtract,
)
from .model import (
    BoundaryRole,
    SPATIAL_SUPPORT_REGION_COUNT,
    independent_spatial_support_count,
)
from .output_model import SharedStripDirection
from .template_cross_geometry import (
    direction_closure as _direction_closure,
    shared_direction_for as _direction_for,
)
from .template_cross_model import (
    CrossLongitudinalProjectionAuthority,
    CrossRoleBinding,
    EnclosingSupportPair,
)
from .template_cross_longitudinal import assess_cross_longitudinal_projection
from .template_model import TemplateSpec
from .template_coarse_sides import close_coarse_side_bindings


class SupportFitStatus(str, Enum):
    RESOLVED = "resolved"
    UNRESOLVED = "unresolved"
    BOUND_EXCEEDED = "bound_exceeded"


@dataclass(frozen=True)
class EnclosingSupportCandidate:
    top_binding: CrossRoleBinding
    bottom_binding: CrossRoleBinding
    selected_direction: SharedStripDirection
    pair: EnclosingSupportPair
    shared_trace_support_count: int
    independent_support_region_count: int
    longitudinal_projection_authority: CrossLongitudinalProjectionAuthority


@dataclass(frozen=True)
class SupportFitCompetition:
    best: EnclosingSupportCandidate | None
    runner_up: EnclosingSupportCandidate | None
    status: SupportFitStatus
    reason: str | None
    evaluated_candidate_count: int
    candidates: tuple[EnclosingSupportCandidate, ...] = ()

    def __post_init__(self) -> None:
        if (
            self.evaluated_candidate_count < 0
            or (
                self.status == SupportFitStatus.RESOLVED
                and (self.best is None or self.runner_up is not None)
            )
            or (
                self.status == SupportFitStatus.BOUND_EXCEEDED
                and (self.best is not None or self.runner_up is not None)
            )
            or (self.reason is not None and not self.reason)
        ):
            raise ValueError("enclosing-support competition is invalid")


def _can_support_enclosure(
    binding: CrossRoleBinding, domain_groups: tuple[tuple[FiniteInterval, ...], ...],
) -> bool:
    if not binding.trace_position_intervals_px:
        return False
    if binding.effective_source_spanning_continuous:
        return True
    traces = binding.trace_coordinates_px
    return (bool(domain_groups) and binding.independent_support_region_count >= SPATIAL_SUPPORT_REGION_COUNT
            and all(traces[0] <= domains[0].minimum and traces[-1] >= domains[-1].maximum
                    for domains in domain_groups))


def _candidate(
    top: CrossRoleBinding,
    bottom: CrossRoleBinding,
    *,
    template: TemplateSpec,
    fixed_height: FiniteInterval,
    canonical_height_px: float,
    reference_trace_px: float,
    registered_traces: tuple[int, ...],
    minimum_shared_trace_support: int,
    longitudinal_support_domain_groups_px: tuple[tuple[FiniteInterval, ...], ...],
    coarse_geometry_preparation=None,
) -> EnclosingSupportCandidate | None:
    if top.role != BoundaryRole.TOP or bottom.role != BoundaryRole.BOTTOM:
        return None
    if top.coarse_side_fact is not None or bottom.coarse_side_fact is not None:
        closed = close_coarse_side_bindings(top, bottom,
            fixed_height=FiniteInterval.exact(canonical_height_px), reference_trace_px=reference_trace_px,
            geometry_preparation=coarse_geometry_preparation)
        if closed is None:
            return None
        registered_traces = top.coarse_side_fact.query.trace_positions_px
        top, bottom = closed
    # A pre-closed coarse pair cannot be detached. Background-side role
    # evidence does not prohibit a line from enclosing the photo; the complete
    # pair below must independently prove support geometry and extent.
    if (top.enclosing_pair_id is None) != (bottom.enclosing_pair_id is None):
        return None
    if (
        top.enclosing_pair_id is not None
        and top.enclosing_pair_id != bottom.enclosing_pair_id
    ):
        return None
    if not all(_can_support_enclosure(binding, longitudinal_support_domain_groups_px)
               for binding in (top, bottom)):
        return None
    # Boundary use belongs to the selected pair, not permanently to either
    # raw line.  A line that can authorize an aperture may also serve as one
    # side of a directly observed enclosing rectangle.  When this path wins,
    # both sides are uniformly ENCLOSING_SUPPORT_PAIR;
    # no output ever mixes aperture and support semantics edge by edge.
    top_by_trace = dict(
        zip(
            top.trace_coordinates_px,
            top.trace_position_intervals_px,
            strict=True,
        )
    )
    bottom_by_trace = dict(
        zip(
            bottom.trace_coordinates_px,
            bottom.trace_position_intervals_px,
            strict=True,
        )
    )
    traces = tuple(sorted(set(top_by_trace).intersection(bottom_by_trace)))
    if len(traces) < minimum_shared_trace_support:
        return None
    direction_interval, direction_ready, contradiction = _direction_closure(
        top,
        bottom,
    )
    if contradiction or not direction_ready:
        return None
    direction = _direction_for(
        (top, bottom),
        parallel_interval=direction_interval,
    )
    if direction is None:
        return None
    independent_regions = min(
        SPATIAL_SUPPORT_REGION_COUNT,
        independent_spatial_support_count(registered_traces, traces),
    )
    source_spanning = top.effective_source_spanning_continuous and bottom.effective_source_spanning_continuous
    # A material/holder support may become the output boundary itself, so a
    # two-region local fragment cannot be extrapolated across the strip merely
    # because its trace coordinates happen to touch three template domains.
    directly_continuous = (
        top.independent_support_region_count >= SPATIAL_SUPPORT_REGION_COUNT
        and bottom.independent_support_region_count
        >= SPATIAL_SUPPORT_REGION_COUNT
    )
    projection_authority = assess_cross_longitudinal_projection(
        supporting_observation_ids=(
            top.observation_id,
            bottom.observation_id,
        ),
        trace_coordinates_px=traces,
        domain_groups=longitudinal_support_domain_groups_px,
        source_spanning_continuous=source_spanning,
    )
    connected = (
        directly_continuous
        and independent_regions >= SPATIAL_SUPPORT_REGION_COUNT
        and projection_authority.state == EvidenceState.SUPPORTED
    )
    if not source_spanning and not connected:
        return None
    midpoint = _midpoint_interval(top.full_interval_px, bottom.full_interval_px)
    span = _subtract(bottom.full_interval_px, top.full_interval_px)
    # The broad physical-H interval is search compatibility, not the
    # aperture/support classifier. An enclosing pair is usable only when it
    # directly contains canonical H and stays within the explicit 1.1H limit.
    if (
        span.minimum <= canonical_height_px
        or span.maximum
        > OUTPUT_PROTECTION_SPEC.maximum_enclosing_support_height_ratio
        * canonical_height_px
    ):
        return None
    aperture_center = midpoint.center
    aperture_top = aperture_center - canonical_height_px / 2.0
    aperture_bottom = aperture_center + canonical_height_px / 2.0
    if (
        top.full_interval_px.minimum > aperture_top + 1.0e-9
        or bottom.full_interval_px.maximum < aperture_bottom - 1.0e-9
    ):
        return None

    def straight_residual(
        binding: CrossRoleBinding,
        intervals: dict[int, FiniteInterval],
    ) -> float:
        slope = math.tan(
            math.radians(direction.canonical_angle_degrees)
        )
        reference = binding.full_interval_px.center
        return max(
            (
                max(
                    interval.minimum
                    - (
                        reference
                        + slope * (float(trace) - reference_trace_px)
                    ),
                    0.0,
                    (
                        reference
                        + slope * (float(trace) - reference_trace_px)
                    )
                    - interval.maximum,
                )
                for trace, interval in intervals.items()
            ),
            default=0.0,
        )

    pair = EnclosingSupportPair(
        top_canonical_px=top.full_interval_px.center,
        bottom_canonical_px=bottom.full_interval_px.center,
        top_full_interval_px=top.full_interval_px,
        bottom_full_interval_px=bottom.full_interval_px,
        top_provenance_ids=(top.observation_id,),
        bottom_provenance_ids=(bottom.observation_id,),
        observed_span_px=span,
        reference_trace_px=reference_trace_px,
        top_trace_coordinates_px=top.trace_coordinates_px,
        bottom_trace_coordinates_px=bottom.trace_coordinates_px,
        top_trace_intervals_px=top.trace_position_intervals_px,
        bottom_trace_intervals_px=bottom.trace_position_intervals_px,
        top_straight_model_residual_px=straight_residual(
            top,
            top_by_trace,
        ),
        bottom_straight_model_residual_px=straight_residual(
            bottom,
            bottom_by_trace,
        ),
    )
    return EnclosingSupportCandidate(
        top_binding=top,
        bottom_binding=bottom,
        selected_direction=direction,
        pair=pair,
        shared_trace_support_count=len(traces),
        independent_support_region_count=independent_regions,
        longitudinal_projection_authority=projection_authority,
    )


def fit_enclosing_support(
    *,
    template: TemplateSpec,
    fixed_height: FiniteInterval,
    canonical_height_px: float,
    reference_trace_px: float,
    top_bindings: Sequence[CrossRoleBinding],
    bottom_bindings: Sequence[CrossRoleBinding],
    registered_trace_coordinates_px: tuple[int, ...],
    longitudinal_support_domain_groups_px: tuple[tuple[FiniteInterval, ...], ...],
    minimum_shared_trace_support: int,
    maximum_evaluated_candidates: int,
    coarse_geometry_preparation=None,
) -> SupportFitCompetition:
    """Run a bounded support-pair sweep and retain discrete alternatives."""

    if maximum_evaluated_candidates < 0:
        raise ValueError("enclosing-support evaluation bound cannot be negative")
    if not top_bindings or not bottom_bindings:
        return SupportFitCompetition(
            None,
            None,
            SupportFitStatus.UNRESOLVED,
            "no two-sided support",
            0,
        )
    def ordered_sides(bindings):
        # A raw coarse side gets its final traces only after paired closure.
        eligible = (
            binding for binding in bindings
            if binding.coarse_side_fact is not None
            or _can_support_enclosure(binding, longitudinal_support_domain_groups_px)
        )
        return tuple(sorted(eligible, key=lambda item: (item.full_interval_px.minimum, str(item.observation_id))))

    ordered_top = ordered_sides(top_bindings)
    ordered_bottom = ordered_sides(bottom_bindings)
    starts = tuple(item.full_interval_px.minimum for item in ordered_bottom)
    prefix_max: list[float] = []
    running = -math.inf
    for item in ordered_bottom:
        running = max(running, item.full_interval_px.maximum)
        prefix_max.append(running)
    support_bound = (
        OUTPUT_PROTECTION_SPEC.maximum_enclosing_support_height_ratio
        * canonical_height_px
    )
    candidates: list[EnclosingSupportCandidate] = []
    attempted = 0
    for top in ordered_top:
        # Raw native sides have not yet shared their physical slope domain.
        # Pair closure may narrow either position interval, so pruning here
        # must retain every potentially compatible span. The complete proof
        # below still enforces the original full-interval containment bound.
        if top.coarse_side_fact is not None:
            lower = top.full_interval_px.minimum + canonical_height_px
            upper = top.full_interval_px.maximum + support_bound
        else:
            lower = top.full_interval_px.maximum + canonical_height_px
            upper = top.full_interval_px.minimum + support_bound
        if lower > upper:
            continue
        index = bisect_left(prefix_max, lower)
        while index < len(ordered_bottom) and starts[index] <= upper:
            if attempted >= maximum_evaluated_candidates:
                return SupportFitCompetition(None, None, SupportFitStatus.BOUND_EXCEEDED,
                    "enclosing-support evaluated-fit bound exceeded", attempted)
            attempted += 1
            candidate = _candidate(
                top,
                ordered_bottom[index],
                template=template,
                fixed_height=fixed_height,
                canonical_height_px=canonical_height_px,
                reference_trace_px=reference_trace_px,
                registered_traces=registered_trace_coordinates_px,
                minimum_shared_trace_support=minimum_shared_trace_support,
                longitudinal_support_domain_groups_px=longitudinal_support_domain_groups_px,
                coarse_geometry_preparation=coarse_geometry_preparation,
            )
            if candidate is not None:
                candidates.append(candidate)
            index += 1
    ordered = tuple(
        sorted(
            candidates,
            key=lambda item: (
                item.pair.top_canonical_px,
                str(item.pair.top_provenance_ids[0]),
                str(item.pair.bottom_provenance_ids[0]),
            ),
        )
    )
    if len(ordered) == 1:
        return SupportFitCompetition(
            ordered[0],
            None,
            SupportFitStatus.RESOLVED,
            None,
            attempted,
            ordered,
        )
    if ordered:
        return SupportFitCompetition(
            ordered[0],
            ordered[1] if len(ordered) > 1 else None,
            SupportFitStatus.UNRESOLVED,
            "multiple enclosing support pairs remain",
            attempted,
            ordered,
        )
    return SupportFitCompetition(
        None,
        None,
        SupportFitStatus.UNRESOLVED,
        "no enclosing support pair",
        attempted,
    )


def support_permission_view(competition, *, canonical_only):
    """Reduce permissions and one-to-one sharp/native correlation, without re-fitting."""
    if competition.status == SupportFitStatus.BOUND_EXCEEDED:
        return competition
    candidates = tuple(item for item in competition.candidates
        if not canonical_only or not (item.top_binding.conditional_family_ids
                                      or item.bottom_binding.conditional_family_ids))
    # Production registration admits exactly one pre-closed sharp coarse pair.
    # Overlap is not transitive: a wide sharp interval must never collapse two
    # different native explanations. Keep every raw candidate in the ledger.
    sharp = tuple(item for item in candidates
        if item.top_binding.enclosing_pair_id is not None
        and item.top_binding.coarse_side_fact is None
        and item.bottom_binding.coarse_side_fact is None)
    representatives = candidates
    if len(sharp) == 1:
        anchor = sharp[0]
        matches = tuple(item for item in candidates
            if item.top_binding.coarse_side_fact is not None
            and item.bottom_binding.coarse_side_fact is not None
            and all(max(left.minimum, right.minimum) <= min(left.maximum, right.maximum)
                for left, right in (
                    (anchor.top_binding.full_interval_px, item.top_binding.full_interval_px),
                    (anchor.bottom_binding.full_interval_px, item.bottom_binding.full_interval_px),
                    (anchor.top_binding.full_direction_interval_degrees, item.top_binding.full_direction_interval_degrees),
                    (anchor.bottom_binding.full_direction_interval_degrees, item.bottom_binding.full_direction_interval_degrees),
                    (anchor.pair.observed_span_px, item.pair.observed_span_px))))
        if len(matches) == 1:
            representatives = tuple(item for item in candidates if item is not matches[0])
    return SupportFitCompetition(
        representatives[0] if representatives else None,
        representatives[1] if len(representatives) > 1 else None,
        SupportFitStatus.RESOLVED if len(representatives) == 1 else SupportFitStatus.UNRESOLVED,
        None if len(representatives) == 1 else "multiple enclosing support pairs remain" if representatives else "no enclosing support pair",
        competition.evaluated_candidate_count, candidates)
