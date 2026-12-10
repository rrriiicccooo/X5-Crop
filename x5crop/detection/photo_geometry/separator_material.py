"""Physical material authority for directly visible separator bands."""

from __future__ import annotations

import math

from ...domain import FiniteInterval
from ..robust_statistics import REGISTERED_UINT8_QUANTIZATION_STEP
from .model import (
    BoundaryEvidenceState,
    MINIMUM_INDEPENDENT_SUPPORT_REGIONS,
    SPATIAL_SUPPORT_REGION_COUNT,
)
from .observation_types import (
    SeparatorBandObservation,
    SeparatorMaterialRegionObservation,
    SeparatorMaterialRegionState,
)


def classify_separator_material_region(
    material_contrast_interval: FiniteInterval,
    core_texture_interval: FiniteInterval,
) -> SeparatorMaterialRegionState:
    """Classify one independent material region without a fitted score."""

    if (
        material_contrast_interval.minimum
        <= REGISTERED_UINT8_QUANTIZATION_STEP
    ):
        return SeparatorMaterialRegionState.TONE_UNRESOLVED
    if (
        material_contrast_interval.minimum
        <= core_texture_interval.maximum
        + REGISTERED_UINT8_QUANTIZATION_STEP
    ):
        return SeparatorMaterialRegionState.MATERIAL_NON_UNIFORM
    return SeparatorMaterialRegionState.SUPPORTED


def repeated_separator_material_supported(
    regions: tuple[SeparatorMaterialRegionObservation, ...],
) -> bool:
    """Return whether one oriented material state repeats independently.

    Tone polarity and within-core texture must close in the same region; two
    regions cannot contribute different channels to manufacture one band.
    Three supported regions are required later for source-wide role authority.
    """

    supported_regions = {
        region.region_index
        for region in regions
        if region.state == SeparatorMaterialRegionState.SUPPORTED
    }
    return len(supported_regions) >= MINIMUM_INDEPENDENT_SUPPORT_REGIONS


def separator_full_gap_interval(
    end_position_px: FiniteInterval,
    start_position_px: FiniteInterval,
    direction: int,
    registered_gap_px: FiniteInterval,
) -> FiniteInterval:
    """Protect the full native coordinates of one retained material pair.

    The registered band's statistical width can classify material and supply
    a representative. It cannot delete positions still admitted by its own
    original native endpoints. Callers keep the existing role/identity checks
    and must refuse positive topology if this full hull includes zero.
    """
    if (type(direction) is not int or direction not in (-1, 1)
            or any(not isinstance(value, FiniteInterval)
                   for value in (end_position_px, start_position_px, registered_gap_px))):
        raise TypeError('separator gap requires oriented complete native intervals')
    if direction > 0:
        low = start_position_px.minimum - end_position_px.maximum
        high = start_position_px.maximum - end_position_px.minimum
    else:
        low = end_position_px.minimum - start_position_px.maximum
        high = end_position_px.maximum - start_position_px.minimum
    return FiniteInterval(min(low, registered_gap_px.minimum),
                          max(high, registered_gap_px.maximum))


def registered_separator_signed_gap(
    end_position_px: FiniteInterval,
    start_position_px: FiniteInterval,
    direction: int,
    band: SeparatorBandObservation,
) -> FiniteInterval:
    """Consume a whole-lane pair proof only after the original roles match."""
    independent = separator_full_gap_interval(end_position_px,start_position_px,direction,band.gap_interval_px)
    bound = band.native_gap_bound
    return independent if bound is None else bound.at_reference_px


def normal_separator_material_bands(
    bands: tuple[SeparatorBandObservation, ...],
    *,
    maximum_material_gap_px: float,
) -> tuple[SeparatorBandObservation, ...]:
    """Return bands allowed to establish one normal adjacency.

    Wider material remains registered evidence.  It may contradict or refine
    an adjacency whose roles were established independently, but it cannot
    create phase, ordinal mapping, or direct-role authority for itself.
    """

    if (
        not math.isfinite(maximum_material_gap_px)
        or maximum_material_gap_px < 0.0
    ):
        raise ValueError("normal separator gap limit must be finite")
    return tuple(
        band
        for band in bands
        if (
            band.evidence_state == BoundaryEvidenceState.SUPPORT
            and band.gap_interval_px.minimum <= maximum_material_gap_px
        )
    )


def normal_separator_material_conflicts(
    bands: tuple[SeparatorBandObservation, ...],
    *,
    maximum_material_gap_px: float,
) -> tuple[SeparatorBandObservation, ...]:
    """Return source-wide normal-gap pairs whose material stays unresolved."""

    if (
        not math.isfinite(maximum_material_gap_px)
        or maximum_material_gap_px < 0.0
    ):
        raise ValueError("normal separator gap limit must be finite")
    return tuple(
        band
        for band in bands
        if (
            len(band.material_regions) == SPATIAL_SUPPORT_REGION_COUNT
            and band.evidence_state == BoundaryEvidenceState.CONTRADICTION
            and band.gap_interval_px.minimum <= maximum_material_gap_px
        )
    )
