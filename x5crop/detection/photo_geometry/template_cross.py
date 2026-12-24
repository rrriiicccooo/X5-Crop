"""Orchestrate bounded fixed-height short-axis template fitting."""

from __future__ import annotations

from bisect import bisect_left
from dataclasses import dataclass, replace
from heapq import nsmallest
import math
from ...domain import EvidenceState, FiniteInterval, ObservationId
from .interval_math import (
    add as _add,
    midpoint as _midpoint_interval,
)
from .model import (
    BoundaryRole,
)
from .output_model import OutputBoundaryUse
from .native_scan_rail_height import ScanRailWitness, scanner_pair_matches
from .source_geometry import SourceScanGeometry
from .template_cross_candidates import (
    _Candidate,
    _covers_template_domains,
    _direct_candidate,
    _fit_from_group,
    _group_candidates,
    _single_candidate,
)
from .template_cross_review import (
    IndependentReviewCrossPreparation,
    retained_single_side_candidates,
    statistical_pair_height_compatible,
)
from .template_cross_model import (
    CrossEvidence,
    CrossFailureKind,
    CrossFit,
    CrossFitCompetition,
    CrossFitGroup,
    CrossHeightInferenceBasis,
    CrossHeightProjectionBasis,
    CrossLineProjectionBasis,
    CrossLongitudinalProjectionBasis,
    CrossPairSupportMode,
    CrossRetainedProposalBasis,
    CrossRoleBinding,
    CrossFitStatus,
    CrossWinnerBasis,
    CrossSearchReceipt,
    TemplateCrossInput,
)
from .template_cross_support import (
    SupportFitStatus,
    fit_enclosing_support,
    support_permission_view,
)
from .template_cross_longitudinal import CrossBindingDomainCoverage
from .template_aspect_ratio import (
    consume_aperture_aspect_ratio_for_cross,
    reconcile_direct_aperture_height,
    require_aperture_aspect_ratio_for_cross,
)
from .template_aspect_ratio_model import ApertureAspectRatioFailureKind


def resolved_cross_aperture_authority(authority, best):
    """Rebuild H permission from this input and its frozen numeric winner."""
    if best.direct_pair:
        if (best.boundary_use == OutputBoundaryUse.APERTURE_PAIR
                and not best.conditional_family_ids and best.height_compatibility_px is not None):
            return reconcile_direct_aperture_height(authority, best.height_compatibility_px)
    elif (best.height_inference_basis == CrossHeightInferenceBasis.APERTURE_ASPECT_RATIO
            and not best.conditional_family_ids):
        return consume_aperture_aspect_ratio_for_cross(authority)
    return authority


def calibrate_source_frame_height(
    source_geometry: SourceScanGeometry,
    competition: CrossFitCompetition,
    scan_rail_witness: ScanRailWitness | None = None,
) -> SourceScanGeometry:
    """Narrow source H only from one selected direct aperture pair."""

    fit = competition.best
    if (
        competition.status != CrossFitStatus.RESOLVED
        or fit is None
        or not fit.direct_pair
        or fit.boundary_use != OutputBoundaryUse.APERTURE_PAIR
    ):
        return source_geometry
    observation_ids = fit.bound_observation_ids
    if len(observation_ids) != 2:
        return source_geometry
    height_state = source_geometry.height_state.intersect_observed_extent(
        fit.height_compatibility_px,
        observation_ids=observation_ids,
    )
    if (scan_rail_witness is not None and competition.runner_up is None
            and not source_geometry.height_state.observation_ids
            and not competition.aperture_aspect_ratio_authority.consumed_for_cross_inference
            and scanner_pair_matches(fit, scan_rail_witness)):
        return source_geometry
    return SourceScanGeometry.from_axis_states(
        source_geometry.frame_spec,
        source_geometry.width_state,
        height_state,
        scale_authority=source_geometry.scale_authority,
    )


def _review_pair_presentations(
    groups: tuple[CrossFitGroup, ...],
    best: CrossFit | None,
    runner: CrossFit | None,
    retained_basis: CrossRetainedProposalBasis | None,
    fixed_height: FiniteInterval,
) -> tuple[CrossFit | None, CrossFit | None, CrossRetainedProposalBasis | None]:
    """Retain statistical-H compatible pairs only after physical resolution fails.

    This reads already materialized groups, leaves their complete physical
    states intact, and performs no fit or support search. At most two Review
    positions change; statistical compatibility cannot remove a competitor.
    """
    pair_bases = {
        CrossRetainedProposalBasis.OUTERMOST_ADMISSIBLE_REGISTERED_ROLE_PAIR,
        CrossRetainedProposalBasis.STATISTICAL_HEIGHT_PRIORITY_REGISTERED_ROLE_PAIR,
    }
    original = best, runner, retained_basis
    if best is None or runner is None or retained_basis not in pair_bases | {None}:
        return original

    def direct_pair(fit: CrossFit) -> bool:
        return (fit.direct_pair and fit.boundary_use == OutputBoundaryUse.APERTURE_PAIR
                and len(fit.direct_bindings) == 2
                and all(binding.evidence == CrossEvidence.DIRECT for binding in fit.direct_bindings))

    def compatible(fit: CrossFit) -> bool:
        if not direct_pair(fit):
            return False
        top = next(binding for binding in fit.direct_bindings if binding.role == BoundaryRole.TOP)
        bottom = next(binding for binding in fit.direct_bindings if binding.role == BoundaryRole.BOTTOM)
        return statistical_pair_height_compatible(top, bottom, fixed_height)

    # Keep the original support class. Unowned groups cannot displace an
    # independently supported presentation merely by matching a nominal H.
    independent = any(group.independently_supported for group in groups)
    preferred = nsmallest(2, (
        (not compatible(group.fit), index, group.fit)
        for index, group in enumerate(groups)
        if direct_pair(group.fit) and (not independent or group.independently_supported)
    ), key=lambda item: item[:2])
    retained_conditional = next((fit for fit in (best, runner) if fit.conditional_family_ids), None)
    if (len(preferred) == 2 and retained_conditional is not None
            and not any(item[2].conditional_family_ids for item in preferred)):
        # The conditional view must still expose its existing family proposal;
        # two canonical presentations cannot consume that independent slot.
        preferred[1] = (not compatible(retained_conditional), -1, retained_conditional)
    if (len(preferred) != 2
            or tuple(item[0] for item in preferred) >= (not compatible(best), not compatible(runner))):
        return original
    fits = tuple(item[2] for item in preferred)
    if retained_basis is not None:
        fits = tuple(replace(fit,
            line_projection_basis=CrossLineProjectionBasis.RETAINED_REVIEW_STATISTICAL_FIT,
            height_projection_basis=CrossHeightProjectionBasis.COMPLETE_PHYSICAL_INTERVAL,
        ) for fit in fits)
        retained_basis = CrossRetainedProposalBasis.STATISTICAL_HEIGHT_PRIORITY_REGISTERED_ROLE_PAIR
    return fits[0], fits[1], retained_basis


def _prefer_enclosed_review_pair(result: CrossFitCompetition) -> CrossFitCompetition:
    """Use the observed outer faces to order two tied statistical presentations only."""
    first, other = result.best, result.runner_up
    if (result.status != CrossFitStatus.UNRESOLVED
            or result.failure_kind != CrossFailureKind.NON_EQUIVALENT_FITS
            or result.retained_proposal_basis
            != CrossRetainedProposalBasis.STATISTICAL_HEIGHT_PRIORITY_REGISTERED_ROLE_PAIR
            or first is None or other is None or not result.support_output_eligible
            or not result.enclosing_support_fits or first.lane_reference_trace_px != other.lane_reference_trace_px):
        return result
    for fit in (first, other):
        if (not fit.direct_pair or fit.conditional_family_ids
                or fit.boundary_use != OutputBoundaryUse.APERTURE_PAIR
                or fit.line_projection_basis != CrossLineProjectionBasis.RETAINED_REVIEW_STATISTICAL_FIT
                or len(fit.direct_bindings) != 2
                or any(b.evidence != CrossEvidence.DIRECT for b in fit.direct_bindings)):
            return result
        top, bottom = sorted(fit.direct_bindings, key=lambda b: b.role != BoundaryRole.TOP)
        if not statistical_pair_height_compatible(top, bottom, fit.fixed_height_px):
            return result
    # Only compare measured outer faces. The fixed-H projection centred
    # between them does not measure the scanner boundary.
    above = below = True
    canonical = False
    for enclosure in result.enclosing_support_fits:
        canonical |= not enclosure.conditional_family_ids
        pair = enclosure.enclosing_support_pair
        if (pair is None or pair.reference_trace_px != first.lane_reference_trace_px
                or other.top_fit_interval_px.minimum <= pair.top_full_interval_px.maximum
                or other.bottom_fit_interval_px.maximum >= pair.bottom_full_interval_px.minimum):
            return result
        above &= first.top_fit_interval_px.maximum < pair.top_full_interval_px.minimum
        below &= first.bottom_fit_interval_px.minimum > pair.bottom_full_interval_px.maximum
    if not canonical or not (above or below):
        return result
    return replace(result, best=other, runner_up=first,
                   retained_proposal_basis=CrossRetainedProposalBasis.ENCLOSED_STATISTICAL_ROLE_PAIR)


def _retain_single_side_review(
    result: CrossFitCompetition, inputs: TemplateCrossInput, pairs: _CrossPairPool,
) -> CrossFitCompetition:
    """Use existing Review positions after both physical views have completed.

    A full-domain pair remains a physical competitor even when its statistical
    height does not match. This preference only retains alternative single-side
    geometry; it neither excludes those pairs nor grants a winner.
    """
    if (result.status != CrossFitStatus.UNRESOLVED or result.best is None
            or not result.best.direct_pair
            or result.best.boundary_use != OutputBoundaryUse.APERTURE_PAIR
            or result.failure_kind not in {
                CrossFailureKind.NON_EQUIVALENT_FITS,
                CrossFailureKind.INDEPENDENT_SUPPORT_UNAVAILABLE,
                CrossFailureKind.LONGITUDINAL_PROJECTION_AUTHORITY_UNAVAILABLE,
            }
            or not inputs.review_support_domain_groups_px):
        return result
    # A presentation may be replaced only when its complete original physical
    # record remains in the canonical ledger. IDs alone are not equivalence.
    for presented in (result.best, result.runner_up):
        if presented is None:
            continue
        original = replace(presented,
            line_projection_basis=CrossLineProjectionBasis.COMPLETE_PHYSICAL_DIRECTION,
            height_projection_basis=CrossHeightProjectionBasis.COMPLETE_PHYSICAL_INTERVAL)
        if not any(original == group.fit for group in result.fit_groups):
            return result
    canonical_pairs = tuple(candidate for candidate in pairs.candidates
        if not _conditional_candidate(candidate)
        and candidate.top.evidence == CrossEvidence.DIRECT
        and candidate.bottom.evidence == CrossEvidence.DIRECT)
    if not canonical_pairs or any(statistical_pair_height_compatible(
            candidate.top, candidate.bottom, inputs.fixed_height_px,
    ) for candidate in canonical_pairs):
        return result
    remaining = inputs.maximum_evaluated_fits - result.receipt.evaluated_fit_count
    if remaining <= 0:
        return result
    top = tuple(binding for binding in inputs.top_bindings if not binding.conditional_family_ids)
    bottom = tuple(binding for binding in inputs.bottom_bindings if not binding.conditional_family_ids)
    candidates, retained_basis = retained_single_side_candidates(inputs, top, bottom)
    # This optional step publishes no partial prefix and spends no fit when
    # the remaining shared budget cannot contain its complete recipe set.
    if (not candidates or len(candidates) > remaining
            or any(candidate.top.fit_direction_interval_degrees is None for candidate in candidates)):
        return result
    traces = inputs.registered_trace_coordinates_px or tuple(sorted({
        trace for binding in (*top, *bottom) for trace in binding.trace_coordinates_px
    }))
    fits = []
    for candidate in candidates:
        fit = _fit_from_group((candidate,), template=inputs.template,
            lane_reference_trace_px=inputs.lane_reference_trace_px,
            registered_trace_coordinates_px=traces,
            longitudinal_support_domain_groups_px=inputs.longitudinal_support_domain_groups_px)
        if any(old.top_full_interval_px == fit.top_full_interval_px
               and old.bottom_full_interval_px == fit.bottom_full_interval_px for old in fits):
            continue
        fits.append(replace(fit,
            line_projection_basis=CrossLineProjectionBasis.RETAINED_REVIEW_STATISTICAL_FIT,
            height_projection_basis=CrossHeightProjectionBasis.RETAINED_REVIEW_CANONICAL_HEIGHT))
    receipt = replace(result.receipt,
        evaluated_fit_count=result.receipt.evaluated_fit_count + len(candidates),
        single_side_inference_count=result.receipt.single_side_inference_count + len(fits))
    receipt.validate_bounds()
    return replace(result, best=fits[0], runner_up=fits[1] if len(fits) > 1 else result.best,
        retained_proposal_basis=retained_basis, receipt=receipt)


def _receipt(
    *,
    inputs: TemplateCrossInput,
    registered_top_runs: int,
    registered_bottom_runs: int,
    fitted_observations: int,
    compatible_pairs: int,
    single_side_inferences: int,
    evaluated_fits: int,
) -> CrossSearchReceipt:
    return CrossSearchReceipt(
        registered_top_run_count=registered_top_runs,
        registered_bottom_run_count=registered_bottom_runs,
        fitted_observation_count=fitted_observations,
        compatible_pair_count=compatible_pairs,
        single_side_inference_count=single_side_inferences,
        evaluated_fit_count=evaluated_fits,
        registered_run_bound_per_role=(
            inputs.maximum_registered_runs_per_role
        ),
        fitted_observation_bound=inputs.maximum_fitted_observations,
        compatible_pair_bound=inputs.maximum_compatible_pairs,
        evaluated_fit_bound=inputs.maximum_evaluated_fits,
        coarse_side_registration=inputs.coarse_side_registration,
    )


@dataclass(frozen=True)
class _CrossPairPool:
    candidates: tuple[_Candidate, ...]
    failures: frozenset[CrossFailureKind]
    canonical_failures: frozenset[CrossFailureKind]


def _conditional_candidate(candidate: _Candidate) -> bool:
    return bool(candidate.top.conditional_family_ids or candidate.bottom.conditional_family_ids)


def _enumerate_cross_pairs(inputs: TemplateCrossInput) -> _CrossPairPool:
    """Construct each interval-compatible pair once for both permission views."""

    candidates: list[_Candidate] = []
    failures: set[CrossFailureKind] = set()
    canonical_failures: set[CrossFailureKind] = set()
    stock = frozenset(inputs.stock_cross_traces)
    domain_coverage = CrossBindingDomainCoverage(
        (*inputs.top_bindings, *inputs.bottom_bindings), inputs.longitudinal_support_domain_groups_px,
        stock_cross_traces=stock)
    ordered_top = tuple(sorted(inputs.top_bindings, key=lambda item: (
        item.full_interval_px.minimum, str(item.observation_id),
    )))
    ordered_bottom = tuple(sorted(inputs.bottom_bindings, key=lambda item: (
        item.full_interval_px.minimum, str(item.observation_id),
    )))
    starts = tuple(item.full_interval_px.minimum for item in ordered_bottom)
    prefix_max: list[float] = []
    running = -math.inf
    for item in ordered_bottom:
        running = max(running, item.full_interval_px.maximum)
        prefix_max.append(running)
    for top in ordered_top:
        expected = _add(top.full_interval_px, inputs.fixed_height_px)
        index = bisect_left(prefix_max, expected.minimum)
        while index < len(ordered_bottom) and starts[index] <= expected.maximum:
            bottom = ordered_bottom[index]
            candidate, failure = _direct_candidate(
                top, bottom, fixed_height=inputs.fixed_height_px,
                canonical_height_px=float(inputs.canonical_fixed_height_px),
                minimum_shared_trace_support=inputs.minimum_shared_trace_support,
                longitudinal_support_domain_groups_px=inputs.longitudinal_support_domain_groups_px,
                source_direction=inputs.source_direction,
                binding_domain_coverage=domain_coverage,
                stock_cross_traces=stock,
                photo_frame_measurement_scope=inputs.photo_frame_measurement_scope,
            )
            if failure is not None:
                failures.add(failure)
                if not top.conditional_family_ids and not bottom.conditional_family_ids:
                    canonical_failures.add(failure)
            if candidate is not None:
                candidates.append(candidate)
                if len(candidates) > inputs.maximum_compatible_pairs:
                    return _CrossPairPool(tuple(candidates), frozenset(failures), frozenset(canonical_failures))
            index += 1
    return _CrossPairPool(tuple(candidates), frozenset(failures), frozenset(canonical_failures))


def _enclosing_support_cross_fit(inputs: TemplateCrossInput, candidate) -> CrossFit:
    midpoint = _midpoint_interval(
        candidate.top_binding.full_interval_px,
        candidate.bottom_binding.full_interval_px,
    )
    center = midpoint.center
    canonical_height = float(inputs.canonical_fixed_height_px)
    top_canonical = center - canonical_height / 2.0
    bottom_canonical = center + canonical_height / 2.0
    top_full = FiniteInterval(
        center - inputs.fixed_height_px.maximum / 2.0,
        center - inputs.fixed_height_px.minimum / 2.0,
    )
    bottom_full = FiniteInterval(
        center + inputs.fixed_height_px.minimum / 2.0,
        center + inputs.fixed_height_px.maximum / 2.0,
    )
    direction = candidate.selected_direction
    return CrossFit(
        template_id=inputs.template.template_id,
        lane_reference_trace_px=inputs.lane_reference_trace_px,
        fixed_height_px=inputs.fixed_height_px,
        top_canonical_px=top_canonical,
        bottom_canonical_px=bottom_canonical,
        top_fit_interval_px=FiniteInterval.exact(top_canonical),
        bottom_fit_interval_px=FiniteInterval.exact(bottom_canonical),
        top_full_interval_px=top_full,
        bottom_full_interval_px=bottom_full,
        direct_bindings=(candidate.top_binding, candidate.bottom_binding),
        inferred_bindings=(),
        selected_direction=direction,
        direct_pair=True,
        shared_trace_support_count=candidate.shared_trace_support_count,
        continuous_support_fraction=min(
            candidate.top_binding.continuous_support_fraction,
            candidate.bottom_binding.continuous_support_fraction,
        ),
        residual_sum_px=(
            candidate.top_binding.fit_residual_px
            + candidate.bottom_binding.fit_residual_px
        ),
        boundary_use=OutputBoundaryUse.ENCLOSING_SUPPORT_PAIR,
        pair_support_mode=None,
        height_projection_basis=(
            CrossHeightProjectionBasis.COMPLETE_PHYSICAL_INTERVAL
        ),
        line_projection_basis=(
            CrossLineProjectionBasis.COMPLETE_PHYSICAL_DIRECTION
        ),
        enclosing_support_pair=candidate.pair,
        height_compatibility_px=inputs.fixed_height_px,
        shift_interval_px=top_full,
        parallel_direction_interval_degrees=(
            direction.full_angle_interval_degrees
        ),
        direction_provenance_ids=direction.selected_observation_ids,
        direct_provenance_ids=(
            candidate.top_binding.observation_id,
            candidate.bottom_binding.observation_id,
        ),
        independent_support_region_count=(
            candidate.independent_support_region_count
        ),
        longitudinal_projection_authority=(
            candidate.longitudinal_projection_authority
        ),
    )


def fit_template_cross(
    inputs: TemplateCrossInput, *, coarse_geometry_preparation=None,
    independent_review_preparation: IndependentReviewCrossPreparation | None = None,
) -> CrossFitCompetition:
    """Fit one fixed-H short-axis template with bounded interval search."""

    if not isinstance(inputs, TemplateCrossInput):
        raise TypeError("fit_template_cross requires TemplateCrossInput")
    if independent_review_preparation is not None:
        if coarse_geometry_preparation is not None:
            raise ValueError("independent Review cannot reuse a separate coarse search")
        return independent_review_preparation.fit(inputs, _fit_template_cross)
    return _fit_template_cross(inputs, coarse_geometry_preparation=coarse_geometry_preparation)


def _fit_template_cross(inputs, *, coarse_geometry_preparation=None):
    top = inputs.top_bindings
    bottom = inputs.bottom_bindings
    if any(item.role != BoundaryRole.TOP for item in top):
        raise ValueError("top registration contains a non-top role")
    if any(item.role != BoundaryRole.BOTTOM for item in bottom):
        raise ValueError("bottom registration contains a non-bottom role")
    all_ids = tuple(item.observation_id for item in (*top, *bottom))
    if len(set(all_ids)) != len(all_ids):
        raise ValueError("cross observation registered more than once")
    registered_top_runs = max(
        int(inputs.registered_top_run_count),
        len({item.run_id for item in top if not item.conditional_family_ids
             and item.coarse_side_fact is None and item.enclosing_pair_id is None}),
    )
    registered_bottom_runs = max(
        int(inputs.registered_bottom_run_count),
        len({item.run_id for item in bottom if not item.conditional_family_ids
             and item.coarse_side_fact is None and item.enclosing_pair_id is None}),
    )
    fitted_observations = max(
        int(inputs.fitted_observation_count),
        len(all_ids),
    )
    aspect_ratio_authority = inputs.aperture_aspect_ratio_authority
    empty_receipt = lambda: _receipt(
        inputs=inputs,
        registered_top_runs=registered_top_runs,
        registered_bottom_runs=registered_bottom_runs,
        fitted_observations=fitted_observations,
        compatible_pairs=0,
        single_side_inferences=0,
        evaluated_fits=0,
    )
    if (
        registered_top_runs > inputs.maximum_registered_runs_per_role
        or registered_bottom_runs > inputs.maximum_registered_runs_per_role
        or fitted_observations > inputs.maximum_fitted_observations
        or (inputs.coarse_side_registration is not None
            and inputs.coarse_side_registration.bound_exceeded)
        or inputs.coherent_role_work_bound_exceeded
    ):
        return CrossFitCompetition(
            template_id=inputs.template.template_id,
            best=None,
            runner_up=None,
            status=CrossFitStatus.BOUND_EXCEEDED,
            winner_basis=None,
            reason="cross registration bound exceeded",
            failure_kind=CrossFailureKind.REGISTRATION_BOUND_EXCEEDED,
            receipt=empty_receipt(),
            aperture_aspect_ratio_authority=aspect_ratio_authority,
        )
    if not top and not bottom:
        return CrossFitCompetition(
            template_id=inputs.template.template_id,
            best=None,
            runner_up=None,
            status=CrossFitStatus.UNRESOLVED,
            winner_basis=None,
            reason="cross fit requires top or bottom direct evidence",
            failure_kind=CrossFailureKind.DIRECT_EVIDENCE_UNAVAILABLE,
            receipt=empty_receipt(),
            aperture_aspect_ratio_authority=aspect_ratio_authority,
        )
    pairs = _enumerate_cross_pairs(inputs)
    if len(pairs.candidates) > inputs.maximum_compatible_pairs:
        return CrossFitCompetition(
            template_id=inputs.template.template_id, best=None, runner_up=None,
            status=CrossFitStatus.BOUND_EXCEEDED, winner_basis=None,
            reason="cross compatible-pair bound exceeded",
            failure_kind=CrossFailureKind.COMPATIBLE_PAIR_BOUND_EXCEEDED,
            receipt=replace(empty_receipt(), compatible_pair_count=len(pairs.candidates)),
            aperture_aspect_ratio_authority=aspect_ratio_authority,
        )
    support_pool = []

    def support_search(available, canonical_only):
        charged = 0
        if not support_pool:
            result = fit_enclosing_support(
                template=inputs.template, fixed_height=inputs.fixed_height_px,
                canonical_height_px=float(inputs.canonical_fixed_height_px),
                reference_trace_px=inputs.lane_reference_trace_px,
                top_bindings=inputs.top_bindings, bottom_bindings=inputs.bottom_bindings,
                registered_trace_coordinates_px=inputs.registered_trace_coordinates_px or tuple(sorted({
                    trace for binding in (*inputs.top_bindings, *inputs.bottom_bindings)
                    for trace in binding.trace_coordinates_px})),
                longitudinal_support_domain_groups_px=inputs.longitudinal_support_domain_groups_px,
                minimum_shared_trace_support=inputs.minimum_shared_trace_support,
                maximum_evaluated_candidates=max(0, available),
                coarse_geometry_preparation=coarse_geometry_preparation,
            )
            support_pool.append(result)
            charged = result.evaluated_candidate_count
        return support_permission_view(support_pool[0], canonical_only=canonical_only), charged

    def with_support_ledger(result):
        if result.status == CrossFitStatus.BOUND_EXCEEDED:
            return result
        if support_pool:
            result = replace(result, support_pair_bindings=tuple(
                (item.top_binding, item.bottom_binding) for item in support_pool[0].candidates),
                enclosing_support_fits=tuple(_enclosing_support_cross_fit(inputs, item)
                    for item in support_pool[0].candidates))
        return _prefer_enclosed_review_pair(_retain_single_side_review(result, inputs, pairs))

    canonical = _select_cross_competition(inputs, pairs, empty_receipt(), canonical_only=True,
                                         support_search=support_search)

    if canonical.status == CrossFitStatus.BOUND_EXCEEDED or not any(
        item.conditional_family_ids for item in (*top, *bottom)
    ):
        return with_support_ledger(canonical)
    proposed = _select_cross_competition(inputs, pairs, empty_receipt(), canonical_only=False,
        support_search=support_search, prior_evaluated=canonical.receipt.evaluated_fit_count)
    receipt = replace(
        canonical.receipt,
        compatible_pair_count=len(pairs.candidates),
        single_side_inference_count=(canonical.receipt.single_side_inference_count
                                     + proposed.receipt.single_side_inference_count),
        evaluated_fit_count=(canonical.receipt.evaluated_fit_count
                             + proposed.receipt.evaluated_fit_count),
    )
    if proposed.status == CrossFitStatus.BOUND_EXCEEDED or receipt.evaluated_fit_count > receipt.evaluated_fit_bound:
        return CrossFitCompetition(
            template_id=inputs.template.template_id, best=None, runner_up=None,
            status=CrossFitStatus.BOUND_EXCEEDED, winner_basis=None,
            reason="cross evaluated-fit bound exceeded",
            failure_kind=CrossFailureKind.EVALUATED_FIT_BOUND_EXCEEDED,
            receipt=receipt, aperture_aspect_ratio_authority=aspect_ratio_authority,
        )
    fit = next((item for item in (proposed.best, proposed.runner_up)
                if item is not None and item.conditional_family_ids), None)
    return with_support_ledger(replace(
        canonical, receipt=receipt, conditional_proposal=fit,
        conditional_fit_groups=proposed.conditional_fit_groups,
        conditional_proposal_failure_kind=(
            CrossFailureKind.FAMILY_ASSIGNMENT_UNRESOLVED if fit is not None else
            proposed.failure_kind or CrossFailureKind.PHYSICAL_GROUP_UNAVAILABLE
        ),
    ))


def _select_cross_competition(
    inputs: TemplateCrossInput,
    pairs: _CrossPairPool,
    registration: CrossSearchReceipt,
    *,
    canonical_only: bool,
    support_search,
    prior_evaluated: int = 0,
) -> CrossFitCompetition:
    """Select from one measured pool under explicit family permissions."""

    stock = frozenset(inputs.stock_cross_traces)
    top = tuple(item for item in inputs.top_bindings
                if not canonical_only or not item.conditional_family_ids)
    bottom = tuple(item for item in inputs.bottom_bindings
                   if not canonical_only or not item.conditional_family_ids)
    registered_top_runs = registration.registered_top_run_count
    registered_bottom_runs = registration.registered_bottom_run_count
    fitted_observations = registration.fitted_observation_count
    aspect_ratio_authority = inputs.aperture_aspect_ratio_authority
    if not top and not bottom:
        return CrossFitCompetition(
            template_id=inputs.template.template_id, best=None, runner_up=None,
            status=CrossFitStatus.UNRESOLVED, winner_basis=None,
            reason="cross fit requires top or bottom direct evidence",
            failure_kind=CrossFailureKind.DIRECT_EVIDENCE_UNAVAILABLE,
            receipt=registration, aperture_aspect_ratio_authority=aspect_ratio_authority,
        )
    fixed_height = inputs.fixed_height_px
    assert isinstance(fixed_height, FiniteInterval)
    inferred_height = (
        aspect_ratio_authority.effective_height_px
        if aspect_ratio_authority.state == EvidenceState.SUPPORTED
        else None
    )
    inferred_canonical_height = (
        aspect_ratio_authority.canonical_height_px
        if inferred_height is not None
        else None
    )

    def inferred_candidate(binding):
        height = fixed_height if inferred_height is None else inferred_height
        canonical_height = (
            inferred_canonical_height
            if inferred_canonical_height is not None
            else float(inputs.canonical_fixed_height_px)
        )
        basis = (
            CrossHeightInferenceBasis.APERTURE_ASPECT_RATIO
            if inferred_height is not None
            else CrossHeightInferenceBasis.CALIBRATED_FORMAT_HEIGHT
        )
        return _single_candidate(
            binding,
            fixed_height=height,
            canonical_height_px=canonical_height,
            source_direction=inputs.source_direction,
            longitudinal_support_domain_groups_px=(
                inputs.longitudinal_support_domain_groups_px
            ),
            height_inference_basis=basis,
            stock_cross_traces=stock,
        )
    registered_trace_coordinates = (
        inputs.registered_trace_coordinates_px
        or tuple(
            sorted(
                {
                    trace
                    for binding in (*top, *bottom)
                    for trace in binding.trace_coordinates_px
                }
            )
        )
    )

    singleton_fits: dict[_Candidate, CrossFit] = {}

    def singleton_fit(candidate: _Candidate) -> CrossFit:
        """Reuse only this view's exactly identical complete singleton group."""
        if candidate not in singleton_fits:
            singleton_fits[candidate] = _fit_from_group(
                (candidate,), template=inputs.template,
                lane_reference_trace_px=inputs.lane_reference_trace_px,
                registered_trace_coordinates_px=registered_trace_coordinates,
                longitudinal_support_domain_groups_px=inputs.longitudinal_support_domain_groups_px,
            )
        return singleton_fits[candidate]

    def retained_cross_proposal_fits(available: int) -> tuple[
        tuple[CrossFit, ...],
        CrossRetainedProposalBasis | None,
        int,
        bool,
    ]:
        """Retain one bounded proposal and runner without granting authority."""

        canonical_height = (float(inputs.canonical_fixed_height_px)
                            if inferred_canonical_height is None else inferred_canonical_height)

        registered_pair_candidates = tuple(
            nsmallest(
                2,
                (
                    candidate
                    for candidate in direct_candidates
                    if candidate.top.evidence == CrossEvidence.DIRECT
                    and candidate.bottom.evidence == CrossEvidence.DIRECT
                ),
                key=lambda candidate: (
                    # The low-side direct aperture role is the conservative
                    # Cross anchor for an unresolved Review proposal. Local
                    # pairs farther inside the film remain runners and
                    # counterevidence; a short parallel fragment cannot
                    # reposition the complete proposal.
                    candidate.top.fit_interval_px.minimum,
                    candidate.top.fit_interval_px.maximum,
                    abs(
                        candidate.bottom.fit_interval_px.center
                        - candidate.top.fit_interval_px.center
                        - canonical_height
                    ),
                    (
                        math.inf
                        if candidate.top.fit_direction_interval_degrees is None
                        or candidate.bottom.fit_direction_interval_degrees is None
                        else abs(
                            candidate.top.fit_direction_interval_degrees.center
                            - candidate.bottom.fit_direction_interval_degrees.center
                        )
                    ),
                    str(candidate.top.observation_id),
                    str(candidate.bottom.observation_id),
                ),
            )
        )
        if registered_pair_candidates:
            retained_pairs = registered_pair_candidates
            added = sum(candidate not in singleton_fits for candidate in retained_pairs)
            if added > available:
                return (), None, 0, True
            return (
                tuple(singleton_fit(candidate) for candidate in retained_pairs),
                CrossRetainedProposalBasis
                .OUTERMOST_ADMISSIBLE_REGISTERED_ROLE_PAIR,
                added,
                False,
            )

        fits: list[CrossFit] = []
        added = 0
        single_candidates, retained_basis = retained_single_side_candidates(inputs, top, bottom)
        for candidate in single_candidates:
            if candidate not in singleton_fits:
                if added >= available:
                    return (), None, added, True
                added += 1
            fit = singleton_fit(candidate)
            if any(
                existing.top_full_interval_px == fit.top_full_interval_px
                and existing.bottom_full_interval_px
                == fit.bottom_full_interval_px
                for existing in fits
            ):
                continue
            fits.append(fit)
        return (
            tuple(fits),
            retained_basis if fits else None,
            added,
            False,
        )

    enclosing_support_fit: CrossFit | None = None
    support_competition = None
    support_checked = False
    support_receipt_accounted = False
    support_new_work = 0
    fit_groups: tuple[CrossFitGroup, ...] = ()

    def complete_resolution(best, runner, receipt, winner_basis, authority):
        conditional = bool(best.conditional_family_ids)
        return CrossFitCompetition(
            template_id=inputs.template.template_id,
            best=best, runner_up=runner,
            status=CrossFitStatus.UNRESOLVED if conditional else CrossFitStatus.RESOLVED,
            winner_basis=None if conditional else winner_basis,
            reason="Cross geometry depends on a conditional family assignment" if conditional else None,
            failure_kind=CrossFailureKind.FAMILY_ASSIGNMENT_UNRESOLVED if conditional else None,
            receipt=receipt, aperture_aspect_ratio_authority=authority,
            fit_groups=fit_groups if canonical_only else (),
            conditional_fit_groups=fit_groups if not canonical_only else (),
        )

    def unique_enclosing_support(available) -> CrossFit | None:
        nonlocal enclosing_support_fit, support_competition, support_checked, support_new_work
        if support_checked:
            return enclosing_support_fit
        support_checked = True
        competition, support_new_work = support_search(available, canonical_only)
        support_competition = competition
        if competition.status != SupportFitStatus.RESOLVED or competition.best is None:
            return None
        candidate = competition.best
        enclosing_support_fit = _enclosing_support_cross_fit(inputs, candidate)
        return enclosing_support_fit

    def support_resolution(
        receipt: CrossSearchReceipt,
    ) -> tuple[CrossFitCompetition | None, CrossSearchReceipt]:
        nonlocal support_receipt_accounted
        support_fit = unique_enclosing_support(
            inputs.maximum_evaluated_fits - prior_evaluated - receipt.evaluated_fit_count)
        evaluated = (
            0
            if support_competition is None or support_receipt_accounted
            else support_new_work
        )
        support_receipt_accounted = True
        receipt = replace(
            receipt,
            evaluated_fit_count=receipt.evaluated_fit_count + evaluated,
        )
        if (
            support_competition is not None
            and support_competition.status == SupportFitStatus.BOUND_EXCEEDED
        ) or receipt.evaluated_fit_count > receipt.evaluated_fit_bound:
            return (
                CrossFitCompetition(
                    template_id=inputs.template.template_id,
                    best=None,
                    runner_up=None,
                    status=CrossFitStatus.BOUND_EXCEEDED,
                    winner_basis=None,
                    reason="cross evaluated-fit bound exceeded",
                    failure_kind=(
                        CrossFailureKind.EVALUATED_FIT_BOUND_EXCEEDED
                    ),
                    receipt=receipt,
                    aperture_aspect_ratio_authority=aspect_ratio_authority,
                ),
                receipt,
            )
        receipt.validate_bounds()
        if support_fit is None:
            return None, receipt
        return (
            complete_resolution(
                support_fit, None, receipt,
                CrossWinnerBasis.UNIQUE_ENCLOSING_SUPPORT,
                inputs.aperture_aspect_ratio_authority,
            ),
            receipt,
        )

    def unresolved(
        receipt: CrossSearchReceipt,
        reason: str,
        failure_kind: CrossFailureKind,
        *,
        best: CrossFit | None = None,
        runner_up: CrossFit | None = None,
        retained_proposal_basis: CrossRetainedProposalBasis | None = None,
    ) -> CrossFitCompetition:
        support_result, receipt = support_resolution(receipt)
        if support_result is not None:
            return support_result
        best, runner_up, retained_proposal_basis = _review_pair_presentations(
            fit_groups, best, runner_up, retained_proposal_basis, inputs.fixed_height_px,
        )
        return CrossFitCompetition(
            template_id=inputs.template.template_id,
            best=best,
            runner_up=runner_up,
            status=CrossFitStatus.UNRESOLVED,
            winner_basis=None,
            reason=reason,
            failure_kind=failure_kind,
            receipt=receipt,
            retained_proposal_basis=retained_proposal_basis,
            support_output_eligible=(canonical_only and support_competition is not None
                and support_competition.status != SupportFitStatus.BOUND_EXCEEDED),
            aperture_aspect_ratio_authority=aspect_ratio_authority,
            fit_groups=fit_groups if canonical_only else (),
            conditional_fit_groups=fit_groups if not canonical_only else (),
        )

    required_support_regions = inputs.minimum_shared_trace_support
    direct_candidates = [
        item for item in pairs.candidates
        if not canonical_only or not _conditional_candidate(item)
    ]
    candidates: list[_Candidate] = []
    compatible_pairs = len(direct_candidates)
    pair_failure_kinds = set(pairs.canonical_failures if canonical_only else pairs.failures)

    def has_template_pair_authority(candidate: _Candidate) -> bool:
        return (
            candidate.top.has_aperture_role_authority
            and candidate.bottom.has_aperture_role_authority
            and candidate.top.has_independent_spatial_support
            and candidate.bottom.has_independent_spatial_support
            and candidate.longitudinal_projection_authority.state
            == EvidenceState.SUPPORTED
            and (
                not (
                    candidate.top.effective_source_spanning_continuous
                    or candidate.bottom.effective_source_spanning_continuous
                )
                or candidate.pair_support_mode == CrossPairSupportMode.SHARED_TRACES
                or candidate.longitudinal_projection_authority.basis
                == CrossLongitudinalProjectionBasis.SOURCE_SPANNING_CONTINUOUS
            )
        )

    # A template-wide pair cannot obtain authority by ignoring a strictly
    # farther-out direct role that closes against the same opposite boundary.
    # The farther-out observation remains a negative veto when it lacks global
    # pair authority; when both pairs are globally complete, both remain legal
    # placements and ordinary competition keeps them unresolved.
    outward_contested_pair_ids: set[
        tuple[ObservationId, ObservationId]
    ] = set()
    minimum_local_top_maximum_by_bottom: dict[ObservationId, float] = {}
    maximum_local_bottom_minimum_by_top: dict[ObservationId, float] = {}
    for candidate in direct_candidates:
        if (
            candidate.top.conditional_family_ids
            or candidate.bottom.conditional_family_ids
            or has_template_pair_authority(candidate)
        ):
            continue
        bottom_id = candidate.bottom.observation_id
        top_id = candidate.top.observation_id
        minimum_local_top_maximum_by_bottom[bottom_id] = min(
            minimum_local_top_maximum_by_bottom.get(bottom_id, math.inf),
            candidate.top.full_interval_px.maximum,
        )
        maximum_local_bottom_minimum_by_top[top_id] = max(
            maximum_local_bottom_minimum_by_top.get(top_id, -math.inf),
            candidate.bottom.full_interval_px.minimum,
        )
    for candidate in direct_candidates:
        if not has_template_pair_authority(candidate):
            continue
        top_counter = minimum_local_top_maximum_by_bottom.get(
            candidate.bottom.observation_id,
            math.inf,
        )
        bottom_counter = maximum_local_bottom_minimum_by_top.get(
            candidate.top.observation_id,
            -math.inf,
        )
        if (
            top_counter < candidate.top.full_interval_px.minimum - 1.0e-9
            or bottom_counter
            > candidate.bottom.full_interval_px.maximum + 1.0e-9
        ):
            outward_contested_pair_ids.add(
                (
                    candidate.top.observation_id,
                    candidate.bottom.observation_id,
                )
            )
    spanning_top = tuple(
        item
        for item in top
        if item.has_aperture_role_authority and item.has_independent_spatial_support
        and item.effective_source_spanning_continuous
    )
    spanning_bottom = tuple(
        item
        for item in bottom
        if item.has_aperture_role_authority and item.has_independent_spatial_support
        and item.effective_source_spanning_continuous
    )
    template_spanning_top = tuple(
        item
        for item in top
        if item.has_aperture_role_authority
        and _covers_template_domains(
            item,
            inputs.longitudinal_support_domain_groups_px,
            stock,
        )
    )
    template_spanning_bottom = tuple(
        item
        for item in bottom
        if item.has_aperture_role_authority
        and _covers_template_domains(
            item,
            inputs.longitudinal_support_domain_groups_px,
            stock,
        )
    )
    role_authorized_direct_pairs = tuple(
        candidate
        for candidate in direct_candidates
        if has_template_pair_authority(candidate)
        and (
            candidate.top.observation_id,
            candidate.bottom.observation_id,
        )
        not in outward_contested_pair_ids
    )
    if spanning_top and spanning_bottom:
        # When both physical roles have source-spanning evidence, fragments do
        # not own either placement coordinate.  Only the two-sided spanning
        # closure may authorize a direct fixed-H placement.
        spanning_pairs = [
            item
            for item in direct_candidates
            if item.top.effective_source_spanning_continuous
            and item.bottom.effective_source_spanning_continuous
        ]
        candidates = spanning_pairs
    elif bool(spanning_top) != bool(spanning_bottom):
        # Source-spanning support must not erase a shared pair that already
        # closed the original independent-domain and longitudinal contracts.
        # Otherwise the opposite needs its own complete domain coverage;
        # a merely local closure cannot replace fixed-H inference.
        spanning = spanning_top or spanning_bottom
        spanning_ids = {item.observation_id for item in spanning}
        all_spanning_pairs = [
            candidate
            for candidate in direct_candidates
            if candidate.top.observation_id in spanning_ids
            or candidate.bottom.observation_id in spanning_ids
        ]
        complete_spanning_pairs = [
            candidate
            for candidate in all_spanning_pairs
            if has_template_pair_authority(candidate)
        ]
        candidates = (
            complete_spanning_pairs
            if complete_spanning_pairs
            else [
                candidate
                for item in spanning
                if (candidate := inferred_candidate(item)) is not None
            ]
        )
    elif role_authorized_direct_pairs:
        candidates = list(role_authorized_direct_pairs)
    elif template_spanning_top or template_spanning_bottom:
        # A role-authorized side with a direct trace in every selected frame
        # domain owns one template-wide side track even when it does not reach
        # the raw lane-domain endpoints.  When at least three selected domains
        # are present, this per-domain registered-lattice fact can authorize
        # fixed-H inference even when the aggregate support ledger reports only
        # two regions; ordinary local two-region fragments still use the
        # generic threshold.
        # Opposite local fragments can validate a direct closure, but cannot
        # create competing placements.  If both roles cover the complete
        # template, retain only their direct pairs; otherwise fixed H infers
        # the missing side.
        owner_ids = {
            item.observation_id
            for item in (*template_spanning_top, *template_spanning_bottom)
        }
        both_roles_span = bool(template_spanning_top and template_spanning_bottom)
        owner_pairs = [
            candidate
            for candidate in direct_candidates
            if candidate.top.observation_id in owner_ids
            and candidate.bottom.observation_id in owner_ids
        ]
        if both_roles_span and owner_pairs:
            candidates = owner_pairs
        else:
            candidates = [
                candidate
                for item in (*template_spanning_top, *template_spanning_bottom)
                if (candidate := inferred_candidate(
                    item,
                )) is not None
            ]
    elif direct_candidates:
        candidates = list(direct_candidates)
    elif not top or not bottom:
        one_sided = top if top else bottom
        candidates = [
            candidate
            for item in one_sided
            if (candidate := inferred_candidate(item))
            is not None
        ]
    single_count = sum(not item.direct_pair for item in candidates)
    receipt = _receipt(
        inputs=inputs,
        registered_top_runs=registered_top_runs,
        registered_bottom_runs=registered_bottom_runs,
        fitted_observations=fitted_observations,
        compatible_pairs=compatible_pairs,
        single_side_inferences=single_count,
        evaluated_fits=len(candidates),
    )
    if len(candidates) > inputs.maximum_evaluated_fits - prior_evaluated:
        return CrossFitCompetition(
            template_id=inputs.template.template_id,
            best=None,
            runner_up=None,
            status=CrossFitStatus.BOUND_EXCEEDED,
            winner_basis=None,
            reason="cross evaluated-fit bound exceeded",
            failure_kind=CrossFailureKind.EVALUATED_FIT_BOUND_EXCEEDED,
            receipt=receipt,
            aperture_aspect_ratio_authority=aspect_ratio_authority,
        )
    receipt.validate_bounds()

    def unresolved_with_retained_proposal(
        reason: str,
        failure_kind: CrossFailureKind,
        *,
        fallback_best: CrossFit | None = None,
        fallback_runner: CrossFit | None = None,
    ) -> CrossFitCompetition:
        """Keep local hypotheses as counterevidence, not proposal geometry."""

        (
            retained_fits,
            retained_basis,
            added_evaluation_count,
            retained_bound_exceeded,
        ) = retained_cross_proposal_fits(max(0, inputs.maximum_evaluated_fits
                                           - prior_evaluated - receipt.evaluated_fit_count))
        if retained_bound_exceeded:
            return CrossFitCompetition(
                template_id=inputs.template.template_id, best=None, runner_up=None,
                status=CrossFitStatus.BOUND_EXCEEDED, winner_basis=None,
                reason="cross evaluated-fit bound exceeded",
                failure_kind=CrossFailureKind.EVALUATED_FIT_BOUND_EXCEEDED,
                receipt=replace(receipt, evaluated_fit_count=receipt.evaluated_fit_count + added_evaluation_count),
                aperture_aspect_ratio_authority=aspect_ratio_authority,
            )
        if not retained_fits:
            return unresolved(
                receipt,
                reason,
                failure_kind,
                best=fallback_best,
                runner_up=fallback_runner,
            )
        retained_receipt = replace(
            receipt,
            single_side_inference_count=(
                receipt.single_side_inference_count
                + sum(item.single_side_inferred for item in retained_fits)
            ),
            evaluated_fit_count=(
                receipt.evaluated_fit_count + added_evaluation_count
            ),
        )
        if (
            retained_receipt.evaluated_fit_count
            > retained_receipt.evaluated_fit_bound - prior_evaluated
        ):
            return CrossFitCompetition(
                template_id=inputs.template.template_id,
                best=None,
                runner_up=None,
                status=CrossFitStatus.BOUND_EXCEEDED,
                winner_basis=None,
                reason="cross evaluated-fit bound exceeded",
                failure_kind=CrossFailureKind.EVALUATED_FIT_BOUND_EXCEEDED,
                receipt=retained_receipt,
                aperture_aspect_ratio_authority=aspect_ratio_authority,
            )
        retained_receipt.validate_bounds()
        retained_fits = tuple(
            replace(
                item,
                line_projection_basis=(
                    CrossLineProjectionBasis
                    .RETAINED_REVIEW_STATISTICAL_FIT
                ),
                height_projection_basis=(
                    CrossHeightProjectionBasis
                    .RETAINED_REVIEW_CANONICAL_HEIGHT
                    if item.single_side_inferred
                    else CrossHeightProjectionBasis
                    .COMPLETE_PHYSICAL_INTERVAL
                ),
            )
            for item in retained_fits
        )
        retained_best = retained_fits[0]
        retained_runner = next(
            (
                item
                for item in (
                    *retained_fits[1:],
                    fallback_best,
                    fallback_runner,
                )
                if item is not None
                and (
                    item.top_full_interval_px
                    != retained_best.top_full_interval_px
                    or item.bottom_full_interval_px
                    != retained_best.bottom_full_interval_px
                    or item.bound_observation_ids
                    != retained_best.bound_observation_ids
                )
            ),
            None,
        )
        return unresolved(
            retained_receipt,
            reason,
            failure_kind,
            best=retained_best,
            runner_up=retained_runner,
            retained_proposal_basis=retained_basis,
        )

    if not candidates:
        if outward_contested_pair_ids:
            failure_kind = CrossFailureKind.OUTWARD_ROLE_COUNTEREVIDENCE
            reason = "direct cross role has strictly outward counterevidence"
        elif direct_candidates:
            failure_kind = CrossFailureKind.PHYSICAL_GROUP_UNAVAILABLE
            reason = "direct cross evidence lacks one admissible physical group"
        elif top and bottom:
            failure_kind = next(
                (
                    kind
                    for kind in (
                        CrossFailureKind.PAIR_SUPPORT_UNAVAILABLE,
                        CrossFailureKind.DIRECTION_INCOMPATIBLE,
                        CrossFailureKind.DIRECT_ROLE_AUTHORITY_UNAVAILABLE,
                        CrossFailureKind.FIXED_HEIGHT_INCOMPATIBLE,
                    )
                    if kind in pair_failure_kinds
                ),
                CrossFailureKind.FIXED_HEIGHT_INCOMPATIBLE,
            )
            reason = {
                CrossFailureKind.PAIR_SUPPORT_UNAVAILABLE: (
                    "direct top/bottom pair lacks shared or complete-domain support"
                ),
                CrossFailureKind.DIRECTION_INCOMPATIBLE: (
                    "direct top/bottom directions are incompatible"
                ),
                CrossFailureKind.DIRECT_ROLE_AUTHORITY_UNAVAILABLE: (
                    "direct top/bottom pair lacks role authority"
                ),
                CrossFailureKind.FIXED_HEIGHT_INCOMPATIBLE: (
                    "direct top/bottom evidence contradicts fixed height"
                ),
            }[failure_kind]
        elif any(
            not item.has_aperture_role_authority for item in (*top, *bottom)
        ):
            failure_kind = CrossFailureKind.DIRECT_ROLE_AUTHORITY_UNAVAILABLE
            reason = "registered cross role lacks direct boundary authority"
        else:
            failure_kind = CrossFailureKind.INDEPENDENT_SUPPORT_UNAVAILABLE
            reason = "single-side evidence lacks independent support or direction"
        if failure_kind in {
            CrossFailureKind.FIXED_HEIGHT_INCOMPATIBLE,
            CrossFailureKind.OUTWARD_ROLE_COUNTEREVIDENCE,
        }:
            return unresolved(receipt, reason, failure_kind)
        return unresolved_with_retained_proposal(reason, failure_kind)

    # A unique two-sided enclosing support is stronger output authority than
    # a one-sided aperture whose opposite edge is only format-inferred. The
    # two boundary uses remain distinct and are never mixed.
    if all(not item.direct_pair for item in candidates):
        support_result, receipt = support_resolution(receipt)
        if support_result is not None:
            return support_result

    # Direction is never inferred from the template.  A complete directional
    # candidate wins over a candidate whose direction interval is unavailable;
    # if none is complete, retain evidence but refuse resolution.
    ready = tuple(item for item in candidates if item.direction_ready)
    if ready:
        candidates = list(ready)

    direct_candidates_for_selection = tuple(item for item in candidates if item.direct_pair)
    if direct_candidates_for_selection:
        candidates = list(direct_candidates_for_selection)
    groups = _group_candidates(candidates)
    representative_fits = tuple(
        _fit_from_group(
            group,
            template=inputs.template,
            lane_reference_trace_px=inputs.lane_reference_trace_px,
            registered_trace_coordinates_px=registered_trace_coordinates,
            longitudinal_support_domain_groups_px=(
                inputs.longitudinal_support_domain_groups_px
            ),
        )
        for group in groups
    )
    singleton_fits.update((group[0], fit) for group, fit in zip(groups, representative_fits, strict=True)
                          if len(group) == 1)

    def direct_pair_id(
        item: CrossFit,
    ) -> tuple[ObservationId, ObservationId] | None:
        if not item.direct_pair or len(item.direct_bindings) != 2:
            return None
        top_binding = next(
            binding
            for binding in item.direct_bindings
            if binding.role == BoundaryRole.TOP
        )
        bottom_binding = next(
            binding
            for binding in item.direct_bindings
            if binding.role == BoundaryRole.BOTTOM
        )
        return (
            top_binding.observation_id,
            bottom_binding.observation_id,
        )

    # Selection and the outward-counterevidence index consume the same pair
    # proof. A rejected local complementary pair cannot masquerade as a global
    # alternative merely because its union borrows one source-spanning side.
    authorized_pair_ids = {
        (candidate.top.observation_id, candidate.bottom.observation_id)
        for candidate in role_authorized_direct_pairs
    }

    authoritative = tuple(
        item
        for item in representative_fits
        if (
            direct_pair_id(item) in authorized_pair_ids
            or (
                not item.direct_pair
                and all(binding.has_independent_spatial_support for binding in item.direct_bindings)
                and item.longitudinal_projection_authority.state
                == EvidenceState.SUPPORTED
                and item.independent_support_region_count
                >= required_support_regions
            )
        )
    )
    authoritative_group_ids = {
        (item.direct_pair, item.bound_observation_ids) for item in authoritative
    }
    fit_groups = tuple(
        CrossFitGroup(item, (item.direct_pair, item.bound_observation_ids) in authoritative_group_ids)
        for item in representative_fits
    )
    ordered_fits = authoritative or representative_fits
    best = ordered_fits[0] if ordered_fits else None
    runner = ordered_fits[1] if len(ordered_fits) > 1 else None
    if best is None:
        return unresolved(
            receipt,
            "cross fit has no physical group",
            CrossFailureKind.PHYSICAL_GROUP_UNAVAILABLE,
        )
    if outward_contested_pair_ids and not authoritative:
        return unresolved(
            receipt,
            "direct cross role has strictly outward counterevidence",
            CrossFailureKind.OUTWARD_ROLE_COUNTEREVIDENCE,
            best=best,
            runner_up=runner,
        )
    if len(authoritative) > 1:
        return unresolved(
            receipt,
            "non-equivalent cross fits remain",
            CrossFailureKind.NON_EQUIVALENT_FITS,
            best=best,
            runner_up=runner,
        )
    if not authoritative and len(groups) > 1:
        return unresolved_with_retained_proposal(
            "non-equivalent cross fits remain",
            CrossFailureKind.NON_EQUIVALENT_FITS,
            fallback_best=best,
            fallback_runner=runner,
        )
    if not authoritative:
        if any(
            item.longitudinal_projection_authority.state
            != EvidenceState.SUPPORTED
            for item in representative_fits
        ):
            return unresolved_with_retained_proposal(
                "cross support does not bracket the selected template extent",
                CrossFailureKind
                .LONGITUDINAL_PROJECTION_AUTHORITY_UNAVAILABLE,
                fallback_best=best,
                fallback_runner=runner,
            )
        return unresolved_with_retained_proposal(
            "cross fit lacks independent spatial support",
            CrossFailureKind.INDEPENDENT_SUPPORT_UNAVAILABLE,
            fallback_best=best,
            fallback_runner=runner,
        )
    if not best.has_complete_direction_authority:
        return unresolved(
            receipt,
            "cross direction unavailable",
            CrossFailureKind.DIRECTION_UNAVAILABLE,
            best=best,
            runner_up=runner,
        )
    if (
        best.height_inference_basis
        == CrossHeightInferenceBasis.CALIBRATED_FORMAT_HEIGHT
        and aspect_ratio_authority.state == EvidenceState.CONTRADICTED
    ):
        blocked_aspect_ratio = require_aperture_aspect_ratio_for_cross(
            aspect_ratio_authority
        )
        return CrossFitCompetition(
            template_id=inputs.template.template_id,
            best=best,
            runner_up=runner,
            status=CrossFitStatus.UNRESOLVED,
            winner_basis=None,
            reason=blocked_aspect_ratio.failure_detail,
            failure_kind=CrossFailureKind.APERTURE_ASPECT_RATIO_CONFLICT,
            receipt=receipt,
            support_output_eligible=(canonical_only and support_checked
                and support_competition is not None
                and support_competition.status != SupportFitStatus.BOUND_EXCEEDED),
            aperture_aspect_ratio_authority=blocked_aspect_ratio,
            fit_groups=fit_groups if canonical_only else (),
            conditional_fit_groups=fit_groups if not canonical_only else (),
        )
    resolved_aspect_ratio_authority = resolved_cross_aperture_authority(aspect_ratio_authority, best)
    if best.direct_pair:
        # The independently selected aperture owns its measured H. Enclosing
        # the nominal H with the same lines does not revoke that role or turn
        # the measured height back into a nominal centered-photo hypothesis.
        if (
            best.boundary_use == OutputBoundaryUse.APERTURE_PAIR
            and not best.conditional_family_ids
            and best.height_compatibility_px is not None
        ):
            if (
                resolved_aspect_ratio_authority.failure_kind
                == ApertureAspectRatioFailureKind.DIRECT_CONFLICT
            ):
                return CrossFitCompetition(
                    template_id=inputs.template.template_id,
                    best=best,
                    runner_up=runner,
                    status=CrossFitStatus.UNRESOLVED,
                    winner_basis=None,
                    reason=resolved_aspect_ratio_authority.failure_detail,
                    failure_kind=(
                        CrossFailureKind.APERTURE_ASPECT_RATIO_CONFLICT
                    ),
                    receipt=receipt,
                    aperture_aspect_ratio_authority=(
                        resolved_aspect_ratio_authority
                    ),
                    fit_groups=fit_groups if canonical_only else (),
                    conditional_fit_groups=fit_groups if not canonical_only else (),
                )
    return complete_resolution(
        best, runner, receipt, CrossWinnerBasis.ONLY_AUTHORITATIVE_FIT,
        resolved_aspect_ratio_authority,
    )
