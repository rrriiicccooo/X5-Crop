"""Construct and group bounded short-axis physical fit candidates."""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Sequence

from ...domain import EvidenceState, FiniteInterval
from .interval_math import (
    add as _add,
    intersect as _intersect,
    subtract as _subtract,
)
from .model import (
    BoundaryRole,
    MINIMUM_INDEPENDENT_SUPPORT_REGIONS,
    SPATIAL_SUPPORT_REGION_COUNT,
    independent_spatial_support_count,
)
from .output_model import OutputBoundaryUse, SharedStripDirection
from .template_cross_geometry import (
    direction_closure as _direction_closure,
    shared_direction_for as _direction_for,
    shared_trace_coordinates as _shared_trace_coordinates,
    single_direction_ready as _single_direction_ready,
)
from .template_cross_model import (
    CrossEvidence,
    CrossFailureKind,
    CrossFit,
    CrossHeightInferenceBasis,
    CrossHeightProjectionBasis,
    CrossLineProjectionBasis,
    CrossLongitudinalProjectionAuthority,
    CrossLongitudinalProjectionBasis,
    CrossPairSupportMode,
    CrossRoleBinding,
)
from .template_cross_longitudinal import (
    CrossBindingDomainCoverage,
    assess_cross_longitudinal_projection,
    covered_template_domain_ordinals,
    covers_all_template_domains,
    photo_domain_traces,
)
from .template_model import TemplateSpec
from .template_photo_frame_measurement import PhotoFrameMeasurementScope
from .template_native_cross_direction_model import IndependentNativeCrossDirectionProof
from .template_native_cross_directions import build_independent_native_cross_direction_proof


@dataclass(frozen=True)
class _Candidate:
    top: CrossRoleBinding
    bottom: CrossRoleBinding
    direct_pair: bool
    shared_support: int
    continuous_support: float
    residual: float
    height_compatibility: FiniteInterval
    canonical_height_px: float
    shift_interval: FiniteInterval
    direction_interval: FiniteInterval | None
    direction_ready: bool
    support_trace_coordinates_px: tuple[int, ...]
    authority_trace_coordinates_px: tuple[int, ...]
    pair_support_mode: CrossPairSupportMode | None
    height_inference_basis: CrossHeightInferenceBasis | None
    longitudinal_projection_authority: CrossLongitudinalProjectionAuthority
    top_full_override: FiniteInterval | None = None
    bottom_full_override: FiniteInterval | None = None
    source_direction: SharedStripDirection | None = None
    independent_native_direction_proof: IndependentNativeCrossDirectionProof | None = None


def _fits_source_direction(
    binding: CrossRoleBinding,
    source_direction: SharedStripDirection,
) -> bool:
    """Use fitted local slope for membership, full slope only for safety."""

    return (
        binding.fit_direction_interval_degrees is not None
        and _intersect(
            binding.fit_direction_interval_degrees,
            source_direction.observed_angle_interval_degrees,
        )
        is not None
    )


def _direct_candidate(
    top: CrossRoleBinding,
    bottom: CrossRoleBinding,
    *,
    fixed_height: FiniteInterval,
    canonical_height_px: float,
    minimum_shared_trace_support: int,
    longitudinal_support_domain_groups_px: tuple[tuple[FiniteInterval, ...], ...] = (),
    source_direction: SharedStripDirection | None = None,
    binding_domain_coverage: CrossBindingDomainCoverage | None = None,
    stock_cross_traces: frozenset[int] = frozenset(),
    photo_frame_measurement_scope: PhotoFrameMeasurementScope | None = None,
) -> tuple[_Candidate | None, CrossFailureKind | None]:
    # Aperture coordinates require photo-boundary role authority on both
    # sides. Role-unknown material/holder lines belong to the separate
    # enclosing-support owner even when their span happens to match H.
    if not top.has_aperture_role_authority or not bottom.has_aperture_role_authority:
        return None, CrossFailureKind.DIRECT_ROLE_AUTHORITY_UNAVAILABLE
    expected_bottom = _add(top.full_interval_px, fixed_height)
    if _intersect(bottom.full_interval_px, expected_bottom) is None:
        return None, CrossFailureKind.FIXED_HEIGHT_INCOMPATIBLE
    height = _intersect(fixed_height, _subtract(bottom.full_interval_px, top.full_interval_px))
    shift = _intersect(top.full_interval_px, _subtract(bottom.full_interval_px, fixed_height))
    if height is None or shift is None:
        return None, CrossFailureKind.FIXED_HEIGHT_INCOMPATIBLE
    if (binding_domain_coverage is not None
            and binding_domain_coverage.domain_groups is not longitudinal_support_domain_groups_px
            and binding_domain_coverage.domain_groups != longitudinal_support_domain_groups_px):
        raise ValueError("Cross domain coverage belongs to different template domains")
    if binding_domain_coverage is not None and binding_domain_coverage.stock_cross_traces != stock_cross_traces:
        raise ValueError("Cross domain coverage belongs to different stock cuts")

    def covers_domains(binding: CrossRoleBinding) -> bool:
        if binding_domain_coverage is not None:
            return binding_domain_coverage.covers_all(binding)
        return covers_all_template_domains(photo_domain_traces(binding.trace_coordinates_px, stock_cross_traces),
                                           longitudinal_support_domain_groups_px)

    def covers_group(binding: CrossRoleBinding, index: int, domains: tuple[FiniteInterval, ...]) -> bool:
        if binding_domain_coverage is not None:
            return binding_domain_coverage.for_binding(binding)[index]
        return covers_all_template_domains(photo_domain_traces(binding.trace_coordinates_px, stock_cross_traces),
                                           (domains,))

    support_traces = _shared_trace_coordinates(top, bottom)
    combined_traces = tuple(
        sorted(
            set(top.trace_coordinates_px).union(
                bottom.trace_coordinates_px
            )
        )
    )
    # Keep the measured pair, original peak set and direction fit. An actual
    # inter-photo stock cut cannot establish longitudinal photo coverage,
    # or turn a shared pair into a new complementary assignment.
    combined_traces = photo_domain_traces(combined_traces, stock_cross_traces)
    if len(support_traces) >= minimum_shared_trace_support:
        shared_photo_traces = photo_domain_traces(support_traces, stock_cross_traces)
        pair_support_mode = CrossPairSupportMode.SHARED_TRACES
        # Each candidate must independently close the local pair before its
        # non-shared traces can contribute to full-extent authority. Different
        # candidates are alternative domains, never additional support votes.
        def permits_combined_traces(index: int, domains: tuple[FiniteInterval, ...]) -> bool:
            shared_domain_count = len(
                covered_template_domain_ordinals(shared_photo_traces, domains)
            )
            return shared_domain_count >= min(
                SPATIAL_SUPPORT_REGION_COUNT, len(domains)
            ) or (
                shared_domain_count >= min(
                    MINIMUM_INDEPENDENT_SUPPORT_REGIONS, len(domains)
                )
                and (
                    covers_group(top, index, domains)
                    or covers_group(bottom, index, domains)
                )
            )

        authority_traces = (
            combined_traces
            if len(shared_photo_traces) >= minimum_shared_trace_support and all(
                permits_combined_traces(index, domains)
                for index, domains in enumerate(longitudinal_support_domain_groups_px)
            )
            else shared_photo_traces
        )
    else:
        authority_traces = combined_traces
        if (
            top.evidence != CrossEvidence.DIRECT
            or bottom.evidence != CrossEvidence.DIRECT
            or not top.has_independent_spatial_support
            or not bottom.has_independent_spatial_support
            or not covers_all_template_domains(
                authority_traces, longitudinal_support_domain_groups_px
            )
        ):
            return None, CrossFailureKind.PAIR_SUPPORT_UNAVAILABLE
        pair_support_mode = CrossPairSupportMode.COMPLEMENTARY_DOMAINS
        support_traces = ()
    projection_authority = assess_cross_longitudinal_projection(
        supporting_observation_ids=(
            top.observation_id,
            bottom.observation_id,
        ),
        trace_coordinates_px=authority_traces,
        domain_groups=longitudinal_support_domain_groups_px,
        source_spanning_continuous=(
            top.effective_source_spanning_continuous
            and bottom.effective_source_spanning_continuous
        )
        or (
            top.effective_source_spanning_continuous
            and covers_domains(bottom)
        )
        or (
            bottom.effective_source_spanning_continuous
            and covers_domains(top)
        ),
    )
    if photo_frame_measurement_scope is not None and not isinstance(
            photo_frame_measurement_scope, PhotoFrameMeasurementScope):
        raise TypeError('local pair direction requires its typed original photo scope')
    independent_photo_pair = photo_frame_measurement_scope is not None and all(
        binding.measurement_scope_id == photo_frame_measurement_scope.scope_id
        and binding.independent_support_region_count == SPATIAL_SUPPORT_REGION_COUNT
        and binding.effective_source_spanning_continuous
        and binding.effective_physical_line_region is not None
        for binding in (top, bottom))
    independent_direction_proof = None
    if source_direction is None or independent_photo_pair:
        # The complete local scope owns membership in this photo. Its two
        # native sides close their own measured direction, including the
        # existing full-direction treatment of locally bent strips. A coarse
        # whole-strip statistical angle is not an additional local measurement.
        direction, direction_ready, contradiction = _direction_closure(
            top,
            bottom,
        )
        if contradiction:
            # A scoped aperture has two separately measured native edges.
            # Keep every native state and prove their full visible Frame
            # order rather than manufacture a common direction. Enclosing
            # support and unscoped pairs retain their shared-slope contract.
            independent_direction_proof = build_independent_native_cross_direction_proof(
                top, bottom, photo_frame_measurement_scope,
            )
            if independent_direction_proof is None:
                return None, CrossFailureKind.DIRECTION_INCOMPATIBLE
            direction = None
            direction_ready = True
    else:
        if any(
            not _fits_source_direction(item, source_direction)
            for item in (top, bottom)
        ):
            return None, CrossFailureKind.DIRECTION_INCOMPATIBLE
        # The whole-strip observation validates that both local fragments
        # belong to the same strip and bounds their local cross relation.
        # It never owns cosmetic output deskew; small local departures remain
        # a straight-model residual instead of entering the coarse fit.
        direction = source_direction.observed_angle_interval_degrees
        direction_ready = True
    return (
        _Candidate(
            top=top,
            bottom=bottom,
            direct_pair=True,
            shared_support=0,
            continuous_support=min(
                top.continuous_support_fraction,
                bottom.continuous_support_fraction,
            ),
            residual=top.fit_residual_px + bottom.fit_residual_px,
            height_compatibility=height,
            canonical_height_px=canonical_height_px,
            shift_interval=shift,
            direction_interval=direction,
            direction_ready=direction_ready,
            support_trace_coordinates_px=support_traces,
            authority_trace_coordinates_px=authority_traces,
            pair_support_mode=pair_support_mode,
            height_inference_basis=None,
            longitudinal_projection_authority=projection_authority,
            source_direction=None,
            independent_native_direction_proof=independent_direction_proof,
        ),
        None,
    )


def _single_candidate(
    binding: CrossRoleBinding,
    *,
    fixed_height: FiniteInterval,
    canonical_height_px: float,
    height_inference_basis: CrossHeightInferenceBasis,
    source_direction: SharedStripDirection | None = None,
    longitudinal_support_domain_groups_px: tuple[tuple[FiniteInterval, ...], ...] = (),
    stock_cross_traces: frozenset[int] = frozenset(),
) -> _Candidate | None:
    # A single edge needs independent spatial support and direct direction.
    # It must additionally span the complete registered domain before its
    # coordinate can own placement.  A direct,
    # role-authorized binding with a direct trace in every selected frame
    # domain is a separate bounded authority.  The canonical longitudinal
    # owner distinguishes that complete-domain fact from generic independent
    # support; neither may be substituted for the other.
    if not isinstance(height_inference_basis, CrossHeightInferenceBasis):
        raise TypeError("single-side cross needs a typed H inference basis")
    projection_authority = assess_cross_longitudinal_projection(
        supporting_observation_ids=(binding.observation_id,),
        trace_coordinates_px=photo_domain_traces(binding.trace_coordinates_px, stock_cross_traces),
        domain_groups=longitudinal_support_domain_groups_px,
        source_spanning_continuous=binding.effective_source_spanning_continuous,
        require_complete_template_domains=True,
    )
    complete_domain_exception = (
        binding.has_independent_spatial_support
        and projection_authority.basis
        == CrossLongitudinalProjectionBasis.COMPLETE_TEMPLATE_DOMAINS
        and projection_authority.template_domain_count
        >= SPATIAL_SUPPORT_REGION_COUNT
    )
    if (
        not binding.has_aperture_role_authority
        or (
            binding.output_support_region_count
            < SPATIAL_SUPPORT_REGION_COUNT
            and not complete_domain_exception
        )
        or (
            source_direction is None
            and not _single_direction_ready(binding)
        )
        or (
            source_direction is not None
            and not _fits_source_direction(binding, source_direction)
        )
        or (
            projection_authority.state != EvidenceState.SUPPORTED
        )
    ):
        return None
    return _single_candidate_geometry(
        binding,
        fixed_height=fixed_height,
        canonical_height_px=canonical_height_px,
        height_inference_basis=height_inference_basis,
        longitudinal_projection_authority=projection_authority,
        source_direction=source_direction,
    )


def _retained_grid_candidate(
    binding: CrossRoleBinding,
    *,
    fixed_height: FiniteInterval,
    canonical_height_px: float,
    height_inference_basis: CrossHeightInferenceBasis,
    source_direction: SharedStripDirection | None,
    longitudinal_support_domain_groups_px: tuple[tuple[FiniteInterval, ...], ...] = (),
) -> _Candidate | None:
    """Build one proposal-only cross Grid from a registered role hypothesis.

    The caller has already established that ordinary cross authority failed.
    This helper deliberately does not promote role, local support, or direction
    to authority.  The shared strip direction supplies the model direction when
    available; otherwise the registered hypothesis retains its own bounded line
    direction.  The registered role contributes its native coordinate at the
    reference trace, and the fit must remain unresolved downstream.
    """

    if not isinstance(height_inference_basis, CrossHeightInferenceBasis):
        raise TypeError("retained cross Grid needs a typed H inference basis")
    if binding.evidence != CrossEvidence.DIRECT or (
        source_direction is None
        and (
            binding.canonical_direction_degrees is None
            or binding.full_direction_interval_degrees is None
        )
    ):
        return None
    return _single_candidate_geometry(
        binding,
        fixed_height=fixed_height,
        canonical_height_px=canonical_height_px,
        height_inference_basis=height_inference_basis,
        longitudinal_projection_authority=(
            assess_cross_longitudinal_projection(
                supporting_observation_ids=(binding.observation_id,),
                trace_coordinates_px=binding.trace_coordinates_px,
                domain_groups=longitudinal_support_domain_groups_px,
                source_spanning_continuous=(
                    binding.effective_source_spanning_continuous
                ),
                require_complete_template_domains=True,
            )
        ),
        source_direction=source_direction,
    )


def _single_candidate_geometry(
    binding: CrossRoleBinding,
    *,
    fixed_height: FiniteInterval,
    canonical_height_px: float,
    height_inference_basis: CrossHeightInferenceBasis,
    longitudinal_projection_authority: CrossLongitudinalProjectionAuthority,
    source_direction: SharedStripDirection | None,
) -> _Candidate:
    """Materialize the one canonical single-role fixed-H geometry."""

    if binding.role == BoundaryRole.TOP:
        top = binding
        bottom = binding
        top_full = binding.full_interval_px
        bottom_full = _add(
            top_full,
            fixed_height,
        )
    else:
        top = binding
        bottom = binding
        bottom_full = binding.full_interval_px
        top_full = _subtract(
            bottom_full,
            fixed_height,
        )
    shift = top_full
    return _Candidate(
        top=top,
        bottom=bottom,
        direct_pair=False,
        shared_support=0,
        continuous_support=binding.continuous_support_fraction,
        residual=binding.fit_residual_px,
        height_compatibility=fixed_height,
        canonical_height_px=canonical_height_px,
        shift_interval=shift,
        direction_interval=(
            source_direction.full_angle_interval_degrees
            if source_direction is not None
            else binding.full_direction_interval_degrees
        ),
        direction_ready=True,
        support_trace_coordinates_px=binding.trace_coordinates_px,
        authority_trace_coordinates_px=binding.trace_coordinates_px,
        pair_support_mode=None,
        height_inference_basis=height_inference_basis,
        longitudinal_projection_authority=(
            longitudinal_projection_authority
        ),
        top_full_override=top_full,
        bottom_full_override=bottom_full,
        source_direction=source_direction,
    )


def _covers_template_domains(
    binding: CrossRoleBinding,
    domains: tuple[tuple[FiniteInterval, ...], ...],
    stock_cross_traces: frozenset[int] = frozenset(),
) -> bool:
    """Whether one authorized role is direct in every Frame domain."""

    return (
        binding.has_aperture_role_authority
        and binding.has_independent_spatial_support
        and covers_all_template_domains(photo_domain_traces(binding.trace_coordinates_px, stock_cross_traces), domains)
    )


def _fit_from_candidate(
    candidate: _Candidate,
    *,
    template: TemplateSpec,
    lane_reference_trace_px: float,
) -> CrossFit:
    top = candidate.top
    bottom = candidate.bottom
    inferred_evidence = {
        CrossHeightInferenceBasis.APERTURE_ASPECT_RATIO: (
            CrossEvidence.ASPECT_RATIO_HEIGHT_INFERRED
        ),
        CrossHeightInferenceBasis.CALIBRATED_FORMAT_HEIGHT: (
            CrossEvidence.CALIBRATED_FORMAT_HEIGHT_INFERRED
        ),
    }
    if candidate.direct_pair:
        top_fit = top.fit_interval_px
        bottom_fit = bottom.fit_interval_px
        top_full = top.full_interval_px
        bottom_full = bottom.full_interval_px
        target_top = top_fit.center
        target_bottom = bottom_fit.center
        height = min(
            max(
                target_bottom - target_top,
                candidate.height_compatibility.minimum,
            ),
            candidate.height_compatibility.maximum,
        )
        feasible_top = _intersect(
            top_full,
            _subtract(bottom_full, FiniteInterval.exact(height)),
        )
        if feasible_top is None:
            raise AssertionError("direct cross pair lost its fixed-height closure")
        top_canonical = min(
            max((target_top + target_bottom - height) / 2.0, feasible_top.minimum),
            feasible_top.maximum,
        )
        bottom_canonical = top_canonical + height
        direct = (top, bottom)
        inferred: tuple[CrossRoleBinding, ...] = ()
    elif top.role == BoundaryRole.TOP:
        inferred_height = FiniteInterval.exact(candidate.canonical_height_px)
        top_full = candidate.top_full_override or top.full_interval_px
        bottom_full = (
            candidate.bottom_full_override
            if candidate.bottom_full_override is not None
            else _add(top.full_interval_px, inferred_height)
        )
        top_fit = _intersect(top.fit_interval_px, top_full) or FiniteInterval.exact(
            candidate.shift_interval.center
        )
        bottom_fit = _add(top.fit_interval_px, inferred_height)
        bottom_fit = _intersect(bottom_fit, bottom_full) or FiniteInterval.exact(
            candidate.shift_interval.center + candidate.height_compatibility.center
        )
        direct = (top,)
        inferred = (
            CrossRoleBinding(
                role=BoundaryRole.BOTTOM,
                run_id=f"inferred:{top.run_id}:bottom",
                observation_id=top.observation_id,
                coordinate_interval_px=_add(top.coordinate_interval_px, inferred_height),
                trace_coordinates_px=top.trace_coordinates_px,
                support_fraction=top.support_fraction,
                continuous_support_fraction=top.continuous_support_fraction,
                fit_residual_px=top.fit_residual_px,
                fit_interval_px=bottom_fit,
                full_interval_px=bottom_full,
                canonical_direction_degrees=top.canonical_direction_degrees,
                fit_direction_interval_degrees=(
                    top.fit_direction_interval_degrees
                ),
                full_direction_interval_degrees=top.full_direction_interval_degrees,
                evidence=inferred_evidence[candidate.height_inference_basis],
                source_observation_ids=(top.observation_id,),
                independent_support_region_count=top.independent_support_region_count,
                source_spanning_continuous=top.source_spanning_continuous,
                role_authorized=top.has_aperture_role_authority,
                measurement_scope_id=top.measurement_scope_id,
            ),
        )
    else:
        inferred_height = FiniteInterval.exact(candidate.canonical_height_px)
        bottom_full = (
            candidate.bottom_full_override
            if candidate.bottom_full_override is not None
            else bottom.full_interval_px
        )
        top_full = (
            candidate.top_full_override
            or _subtract(bottom.full_interval_px, inferred_height)
        )
        bottom_fit = _intersect(bottom.fit_interval_px, bottom_full) or FiniteInterval.exact(
            candidate.shift_interval.center + candidate.height_compatibility.center
        )
        top_fit = _subtract(bottom.fit_interval_px, inferred_height)
        top_fit = _intersect(top_fit, top_full) or FiniteInterval.exact(
            candidate.shift_interval.center
        )
        direct = (bottom,)
        inferred = (
            CrossRoleBinding(
                role=BoundaryRole.TOP,
                run_id=f"inferred:{bottom.run_id}:top",
                observation_id=bottom.observation_id,
                coordinate_interval_px=_subtract(bottom.coordinate_interval_px, inferred_height),
                trace_coordinates_px=bottom.trace_coordinates_px,
                support_fraction=bottom.support_fraction,
                continuous_support_fraction=bottom.continuous_support_fraction,
                fit_residual_px=bottom.fit_residual_px,
                fit_interval_px=top_fit,
                full_interval_px=top_full,
                canonical_direction_degrees=bottom.canonical_direction_degrees,
                fit_direction_interval_degrees=(
                    bottom.fit_direction_interval_degrees
                ),
                full_direction_interval_degrees=bottom.full_direction_interval_degrees,
                evidence=inferred_evidence[candidate.height_inference_basis],
                source_observation_ids=(bottom.observation_id,),
                independent_support_region_count=bottom.independent_support_region_count,
                source_spanning_continuous=bottom.source_spanning_continuous,
                role_authorized=bottom.has_aperture_role_authority,
                measurement_scope_id=bottom.measurement_scope_id,
            ),
        )
    if not candidate.direct_pair:
        top_canonical = candidate.shift_interval.center
        bottom_canonical = top_canonical + candidate.canonical_height_px
    selected_direction = (
        None if candidate.independent_native_direction_proof is not None
        else candidate.source_direction or _direction_for(
            direct, parallel_interval=candidate.direction_interval,
        )
    )
    return CrossFit(
        template_id=template.template_id,
        lane_reference_trace_px=lane_reference_trace_px,
        fixed_height_px=candidate.height_compatibility,
        top_canonical_px=top_canonical,
        bottom_canonical_px=bottom_canonical,
        top_fit_interval_px=top_fit,
        bottom_fit_interval_px=bottom_fit,
        top_full_interval_px=top_full,
        bottom_full_interval_px=bottom_full,
        direct_bindings=direct,
        inferred_bindings=inferred,
        selected_direction=selected_direction,
        direct_pair=candidate.direct_pair,
        shared_trace_support_count=candidate.shared_support,
        continuous_support_fraction=candidate.continuous_support,
        residual_sum_px=candidate.residual,
        boundary_use=OutputBoundaryUse.APERTURE_PAIR,
        pair_support_mode=candidate.pair_support_mode,
        height_projection_basis=(
            CrossHeightProjectionBasis.COMPLETE_PHYSICAL_INTERVAL
        ),
        line_projection_basis=(
            CrossLineProjectionBasis.COMPLETE_PHYSICAL_DIRECTION
        ),
        height_compatibility_px=candidate.height_compatibility,
        shift_interval_px=candidate.shift_interval,
        parallel_direction_interval_degrees=candidate.direction_interval,
        direction_provenance_ids=(selected_direction.selected_observation_ids if selected_direction is not None else ()),
        single_side_inferred=not candidate.direct_pair,
        height_inference_basis=candidate.height_inference_basis,
        independent_support_region_count=candidate.shared_support,
        longitudinal_projection_authority=(
            candidate.longitudinal_projection_authority
        ),
        independent_native_direction_proof=candidate.independent_native_direction_proof,
    )


def _group_candidates(candidates: Sequence[_Candidate]) -> tuple[tuple[_Candidate, ...], ...]:
    groups: dict[tuple[bool, object, object], list[_Candidate]] = {}
    for candidate in candidates:
        key = (
            candidate.direct_pair,
            candidate.top.observation_id,
            candidate.bottom.observation_id,
        )
        groups.setdefault(key, []).append(candidate)
    return tuple(tuple(group) for group in groups.values())


def _fit_from_group(
    group: Sequence[_Candidate],
    *,
    template: TemplateSpec,
    lane_reference_trace_px: float,
    registered_trace_coordinates_px: tuple[int, ...],
    longitudinal_support_domain_groups_px: tuple[tuple[FiniteInterval, ...], ...],
) -> CrossFit:
    """Collapse one continuous physical group without hulling alternatives."""

    def support_region_count(traces: tuple[int, ...]) -> int:
        count = independent_spatial_support_count(
            registered_trace_coordinates_px,
            traces,
        )
        count = max(
            count,
            min(
                (
                    len(covered_template_domain_ordinals(traces, domains))
                    for domains in longitudinal_support_domain_groups_px
                ),
                default=0,
            ),
        )
        if all(binding.photo_domain_support is not None for binding in direct):
            count = max(count, SPATIAL_SUPPORT_REGION_COUNT)
        return min(SPATIAL_SUPPORT_REGION_COUNT, count)

    role_authorized_group = tuple(
        candidate
        for candidate in group
        if candidate.direct_pair
        and candidate.top.has_aperture_role_authority
        and candidate.bottom.has_aperture_role_authority
        and candidate.top.has_independent_spatial_support
        and candidate.bottom.has_independent_spatial_support
        and candidate.longitudinal_projection_authority.state
        == EvidenceState.SUPPORTED
    )
    if role_authorized_group:
        group = role_authorized_group

    representative = _fit_from_candidate(
        group[0],
        template=template,
        lane_reference_trace_px=lane_reference_trace_px,
    )

    candidate = group[0]
    if any(
        item.direct_pair != candidate.direct_pair
        or item.top.observation_id != candidate.top.observation_id
        or item.bottom.observation_id != candidate.bottom.observation_id
        or item.height_inference_basis != candidate.height_inference_basis
        for item in group[1:]
    ):
        raise AssertionError("cross group merged distinct physical bindings")
    direct = (
        (candidate.top, candidate.bottom)
        if candidate.direct_pair
        else (candidate.top,)
    )
    support_traces = tuple(
        sorted(
            {
                trace
                for item in group
                for trace in item.support_trace_coordinates_px
            }
        )
    )
    authorities = {
        item.longitudinal_projection_authority for item in group
    }
    if len(authorities) != 1:
        raise AssertionError("cross group merged projection authorities")
    authority = next(iter(authorities))
    return replace(
        representative,
        shared_trace_support_count=len(support_traces),
        continuous_support_fraction=min(item.continuous_support for item in group),
        residual_sum_px=max(item.residual for item in group),
        direct_provenance_ids=tuple(item.observation_id for item in direct),
        independent_support_region_count=support_region_count(
            tuple(
                sorted(
                    {
                        trace
                        for item in group
                        for trace in item.authority_trace_coordinates_px
                    }
                )
            )
        ),
        longitudinal_projection_authority=authority,
    )
