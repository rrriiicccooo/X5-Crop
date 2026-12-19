"""Recorded literal source reads shared by the aperture measurement owners."""

from dataclasses import dataclass

from ...domain import FiniteInterval


@dataclass(frozen=True, slots=True)
class NativeApertureRimContact:
    position_px: FiniteInterval
    material_run: tuple[int, int]
    unclassified_rows: tuple[tuple[int, int], ...]
    minimum_signed_contrast: float


@dataclass(frozen=True, slots=True)
class RimSpectrum:
    trace: int
    high: bool
    rising_channels: tuple[int, ...]
    bright_channel: int | None
    spectral_contact: NativeApertureRimContact
    original_contact: NativeApertureRimContact | None
    conflict: bool


@dataclass(frozen=True, slots=True)
class NativeRimRead:
    original_column_hex: str
    original_patch_hex: str
    contact: NativeApertureRimContact | None
    budget_limited: bool = False


@dataclass(frozen=True, slots=True)
class LiteralRailRead:
    increasing_side: bool
    coordinate: int
    original_rgb_hex: str


@dataclass(frozen=True, slots=True)
class NativeRimRayPair:
    trace: int
    top: NativeRimRead
    bottom: NativeRimRead
