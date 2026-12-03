"""Bounded Review recipes from unchanged registered Cross observations."""

from __future__ import annotations

from ...domain import EvidenceState, FiniteInterval
from .model import SPATIAL_SUPPORT_REGION_COUNT
from .template_cross_candidates import _Candidate, _retained_grid_candidate
from .template_cross_longitudinal import covers_all_template_domains
from .template_cross_model import (
    CrossEvidence, CrossHeightInferenceBasis, CrossRetainedProposalBasis,
    CrossRoleBinding, TemplateCrossInput,
)


def statistical_pair_height_compatible(
    top: CrossRoleBinding, bottom: CrossRoleBinding, height: FiniteInterval,
) -> bool:
    """A Review ordering fact, never a physical exclusion or authority."""
    return (bottom.fit_interval_px.minimum - top.fit_interval_px.maximum <= height.maximum
            and bottom.fit_interval_px.maximum - top.fit_interval_px.minimum >= height.minimum)


def retained_single_side_candidates(
    inputs: TemplateCrossInput,
    top: tuple[CrossRoleBinding, ...],
    bottom: tuple[CrossRoleBinding, ...],
) -> tuple[tuple[_Candidate, ...], CrossRetainedProposalBasis | None]:
    """Use the existing single-side recipe without filtering physical pairs."""
    authority = inputs.aperture_aspect_ratio_authority
    inferred = authority.effective_height_px if authority.state == EvidenceState.SUPPORTED else None
    height = inputs.fixed_height_px if inferred is None else inferred
    canonical_height = (float(inputs.canonical_fixed_height_px) if inferred is None
                        else authority.canonical_height_px)
    basis = (CrossHeightInferenceBasis.CALIBRATED_FORMAT_HEIGHT if inferred is None
             else CrossHeightInferenceBasis.APERTURE_ASPECT_RATIO)
    proposal_top = tuple(
        sorted(
            (
                item
                for item in top
                if item.has_aperture_role_authority
                and item.evidence == CrossEvidence.DIRECT
            ),
            key=lambda item: (
                item.full_interval_px.minimum,
                item.full_interval_px.maximum,
                str(item.observation_id),
            ),
        )
    )
    proposal_bottom = tuple(
        sorted(
            (
                item
                for item in bottom
                if item.has_aperture_role_authority
                and item.evidence == CrossEvidence.DIRECT
            ),
            key=lambda item: (
                -item.full_interval_px.maximum,
                -item.full_interval_px.minimum,
                str(item.observation_id),
            ),
        )
    )
    # Complete registered support in every retained raw Frame is relevant
    # to a source-wide Review proposal even when aperture-role permission
    # is absent. This context never enters a projection-authority owner.
    def has_complete_review_support(item: CrossRoleBinding) -> bool:
        return (
            item.evidence == CrossEvidence.DIRECT
            and item.coarse_side_fact is None
            and item.enclosing_pair_id is None
            and (inputs.source_direction is not None or (
                item.canonical_direction_degrees is not None
                and item.full_direction_interval_degrees is not None
            ))
            and (item.has_aperture_role_authority or (
                item.independent_support_region_count >= SPATIAL_SUPPORT_REGION_COUNT
            ))
            and covers_all_template_domains(
                item.trace_coordinates_px, inputs.review_support_domain_groups_px
            )
        )

    contextual_top = tuple(item for item in top if has_complete_review_support(item))
    contextual_bottom = tuple(item for item in bottom if has_complete_review_support(item))
    use_context = bool(contextual_top or contextual_bottom)
    if use_context:
        proposal_top = tuple(sorted(contextual_top, key=lambda item: (
            not item.has_aperture_role_authority,
            item.full_interval_px.minimum,
            item.full_interval_px.maximum,
            str(item.observation_id),
        )))
        proposal_bottom = tuple(sorted(contextual_bottom, key=lambda item: (
            not item.has_aperture_role_authority,
            -item.full_interval_px.maximum,
            -item.full_interval_px.minimum,
            str(item.observation_id),
        )))
    anchors: list[CrossRoleBinding] = []
    retained_basis = (
        CrossRetainedProposalBasis
        .CALIBRATED_HEIGHT_FROM_OUTERMOST_REGISTERED_ROLE
    )
    if proposal_top:
        anchors.append(proposal_top[0])
    if proposal_bottom:
        anchors.append(proposal_bottom[0])
    if len(anchors) < 2:
        remaining = (
            proposal_top[1:]
            if proposal_top
            else proposal_bottom[1:]
        )
        anchors.extend(remaining[: 2 - len(anchors)])
    if use_context:
        retained_basis = (
            CrossRetainedProposalBasis
            .CALIBRATED_HEIGHT_FROM_COMPLETE_REVIEW_SUPPORT
        )

    if not anchors:
        # A role-specific registered query may produce a stable physical
        # line while background-sidedness is unavailable, for example
        # where one aperture side leaves the TIFF.  Three independent
        # support regions plus bounded direction may position a Review
        # proposal, but never grant aperture-role or candidate authority.
        hypothesis_top = tuple(
            sorted(
                (
                    item
                    for item in top
                    if not item.has_aperture_role_authority
                    and item.coarse_side_fact is None
                    and item.evidence == CrossEvidence.DIRECT
                    and item.independent_support_region_count
                    >= SPATIAL_SUPPORT_REGION_COUNT
                ),
                key=lambda item: (
                    item.full_interval_px.minimum,
                    item.full_interval_px.maximum,
                    str(item.observation_id),
                ),
            )
        )
        hypothesis_bottom = tuple(
            sorted(
                (
                    item
                    for item in bottom
                    if not item.has_aperture_role_authority
                    and item.coarse_side_fact is None
                    and item.evidence == CrossEvidence.DIRECT
                    and item.independent_support_region_count
                    >= SPATIAL_SUPPORT_REGION_COUNT
                ),
                key=lambda item: (
                    -item.full_interval_px.maximum,
                    -item.full_interval_px.minimum,
                    str(item.observation_id),
                ),
            )
        )
        if hypothesis_top:
            anchors.append(hypothesis_top[0])
        if hypothesis_bottom:
            anchors.append(hypothesis_bottom[0])
        if anchors:
            retained_basis = (
                CrossRetainedProposalBasis
                .CALIBRATED_HEIGHT_FROM_REGISTERED_ROLE_HYPOTHESIS
            )


    candidates = tuple(candidate for anchor in anchors if (candidate := _retained_grid_candidate(
        anchor, fixed_height=height, canonical_height_px=canonical_height,
        height_inference_basis=basis, source_direction=inputs.source_direction,
        longitudinal_support_domain_groups_px=inputs.longitudinal_support_domain_groups_px,
    )) is not None)
    return candidates, retained_basis if candidates else None
