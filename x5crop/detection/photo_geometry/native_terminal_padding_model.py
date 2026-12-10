"""Typed original-pixel evidence at a real TIFF terminal side."""

from __future__ import annotations

from dataclasses import dataclass
import math

from ...domain import Box, FiniteInterval, WorkspaceExtent
from ..evidence.content_occupancy_model import CONTENT_OCCUPANCY_MEASUREMENT_SPEC as CONTENT
from .model import BoundaryAxis, spatial_support_region_index


@dataclass(frozen=True, slots=True)
class NativeTerminalTexture:
    region: int
    polarity: int
    component_box: Box
    component_mask: str
    texture_cell: Box
    texture_signal_codes: float
    texture_second_fraction: float

    def __post_init__(self) -> None:
        if (
            type(self.region) is not int or self.region not in (0, 1, 2)
            or type(self.polarity) is not int or self.polarity not in (-1, 1)
            or not self.component_box.valid() or not self.texture_cell.valid()
            or len(self.component_mask) != 2 * ((self.component_box.width * self.component_box.height + 7) // 8)
            or not math.isfinite(self.texture_signal_codes)
            or self.texture_signal_codes < CONTENT.minimum_internal_gradient_signal_codes
            or not CONTENT.minimum_second_eigenvalue_fraction <= self.texture_second_fraction <= 1.0
        ):
            raise ValueError("terminal texture does not retain its measured signed component")


@dataclass(frozen=True, slots=True)
class NativeSourceTerminalPadding:
    increasing_side: bool
    pad_rgb: tuple[int, int, int]
    transition_px: FiniteInterval
    interior_trace_interval_px: FiniteInterval
    suffix_length_counts: tuple[tuple[int, int], ...]
    texture: tuple[NativeTerminalTexture, ...]

    def __post_init__(self) -> None:
        lengths = tuple(length for length, _ in self.suffix_length_counts)
        regions = tuple(item.region for item in self.texture)
        if (
            type(self.increasing_side) is not bool
            or len(self.pad_rgb) != 3 or any(type(code) is not int or not 0 <= code <= 65535 for code in self.pad_rgb)
            or not lengths or lengths != tuple(sorted(set(lengths)))
            or any(type(length) is not int or type(count) is not int or not 0 < length or not 0 < count
                   for length, count in self.suffix_length_counts)
            or sum(count for _, count in self.suffix_length_counts) != self.interior_trace_interval_px.width + 1
            or len(regions) < 2 or regions != tuple(sorted(set(regions)))
        ):
            raise ValueError("terminal padding lost its native trailing fill or independent texture regions")

    @property
    def retained_byte_bound(self) -> int:
        return 4096 + 128 * len(self.suffix_length_counts) + sum(
            1024 + len(item.component_mask) for item in self.texture
        )


@dataclass(frozen=True, slots=True)
class NativeSourceTerminalWork:
    source_id: str
    query_id: str
    source_extent: WorkspaceExtent
    width_axis: BoundaryAxis
    normal_step: int
    trace_step: int
    maximum_value_visits: int
    maximum_temporary_bytes: int
    persistent_input_bytes: int
    measured_sides: tuple[bool, ...]
    padding: tuple[NativeSourceTerminalPadding, ...]

    def __post_init__(self) -> None:
        occupied_sides = tuple(item.increasing_side for item in self.padding)
        if (
            not self.source_id or not self.query_id or not isinstance(self.width_axis, BoundaryAxis)
            or self.normal_step < CONTENT.internal_subcells_per_axis
            or self.trace_step < CONTENT.internal_subcells_per_axis
            or self.normal_length < 2 * self.depth
            or self.measured_sides != tuple(sorted(set(self.measured_sides)))
            or any(type(side) is not bool for side in self.measured_sides)
            or occupied_sides != tuple(sorted(set(occupied_sides)))
            or not set(occupied_sides).issubset(self.measured_sides)
            or self.value_visit_bound > self.maximum_value_visits
            or self.source_peak_bytes > self.maximum_temporary_bytes
        ):
            raise ValueError("terminal padding work changed the original source reservation")

    @property
    def normal_length(self) -> int:
        return self.source_extent.width if self.width_axis == BoundaryAxis.X else self.source_extent.height

    @property
    def trace_length(self) -> int:
        return self.source_extent.height if self.width_axis == BoundaryAxis.X else self.source_extent.width

    @property
    def depth(self) -> int:
        return 16 * self.normal_step

    @property
    def retained_byte_bound(self) -> int:
        return 4096 + sum(item.retained_byte_bound for item in self.padding)

    @property
    def value_visit_bound(self) -> int:
        return 16 * self.trace_length + len(self.measured_sides) * 256 * self.depth * self.trace_length

    @property
    def source_peak_bytes(self) -> int:
        return (self.persistent_input_bytes + self.retained_byte_bound + (
            128 * self.depth * self.trace_length + 65536 if self.measured_sides else 16 * self.trace_length
        ))


def padded_front_interval(length: int, depth: int, first: int, last: int, increasing: bool) -> FiniteInterval:
    limits = (length - depth + first - .5, length - depth + last - .5)
    if not increasing:
        limits = tuple(sorted(length - 1 - coordinate for coordinate in limits))
    return FiniteInterval(*limits)


def validate_terminal_padding_measurement(work: NativeSourceTerminalWork) -> None:
    """Replay suffix/front ranges and each captured signed texture connection."""
    import numpy as np
    from scipy.ndimage import label
    from .native_photo_material_membership import _unpack

    for padding in work.padding:
        support = padding.interior_trace_interval_px
        if not (0 < support.minimum < support.maximum < work.trace_length - 1):
            raise ValueError("terminal padding has an invalid original transverse span")
        first = work.depth - padding.suffix_length_counts[-1][0]
        last = work.depth - padding.suffix_length_counts[0][0]
        if (first < work.normal_step or last - first > work.normal_step
                or work.depth - last < CONTENT.internal_subcells_per_axis
                or padding.transition_px != padded_front_interval(
                    work.normal_length, work.depth, first, last, padding.increasing_side)):
            raise ValueError("terminal padding changed the complete observed fill front")
        for witness in padding.texture:
            box, cell = witness.component_box, witness.texture_cell
            if (
                not support.minimum <= box.left < box.right <= support.maximum + 1
                or not 0 <= box.top <= first - work.normal_step < box.bottom == first
                or not support.minimum <= cell.left < cell.right <= support.maximum + 1
                or not 0 <= cell.top < cell.bottom <= first
                or cell.width != work.trace_step or cell.height != work.normal_step
            ):
                raise ValueError("terminal texture left the observed native interior")
            mask = _unpack(witness.component_mask, (box.height, box.width))
            _, count = label(mask)
            active = np.flatnonzero(mask[-1])
            reference_span = (support.minimum, support.maximum)
            overlap = (
                slice(max(0, cell.top - box.top), min(box.height, cell.bottom - box.top)),
                slice(max(0, cell.left - box.left), min(box.width, cell.right - box.left)),
            )
            if (
                count != 1 or not len(active)
                or not np.any(mask[first - work.normal_step - box.top])
                or cell.left >= box.right or cell.right <= box.left
                or cell.top >= box.bottom or cell.bottom <= box.top
                or not np.any(mask[overlap])
                or any(spatial_support_region_index(reference_span, int(column) + box.left) != witness.region
                       for column in active)
            ):
                raise ValueError("terminal texture does not reach the recorded pad front within its original region")
