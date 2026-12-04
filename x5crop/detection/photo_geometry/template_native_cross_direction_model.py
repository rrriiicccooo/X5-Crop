"""Small records for two separately measured native Cross directions.

The marker owns no shared angle, height, role, selection or output permission.
Its parent bindings and original measurement scope remain the evidence owners.
"""

from __future__ import annotations

from dataclasses import dataclass
import math

from ...domain import FiniteInterval, ObservationId, WorkspaceExtent
from .model import BoundaryAxis


@dataclass(frozen=True)
class IndependentNativeCrossDirectionProof:
    """Conservative, ordered full-Frame bands of two native measured edges.

    Fingerprints bind the complete original/effective geometry without retaining
    another copy of raw intervals or joint vertices. Construction validates only
    this small record; consumers must replay its parents through the helper.
    """

    measurement_scope_id: str
    frame_ordinal: int
    source_extent: WorkspaceExtent
    width_axis: BoundaryAxis
    sequence_span_px: FiniteInterval
    lane_reference_trace_px: float
    top_observation_id: ObservationId
    bottom_observation_id: ObservationId
    top_position_hull_px: FiniteInterval
    bottom_position_hull_px: FiniteInterval
    top_geometry_fingerprint: str
    bottom_geometry_fingerprint: str

    def __post_init__(self) -> None:
        if not isinstance(self.measurement_scope_id, str) or not self.measurement_scope_id:
            raise ValueError("independent native directions require a measurement scope")
        if type(self.frame_ordinal) is not int or self.frame_ordinal <= 0:
            raise ValueError("independent native directions require a positive Frame ordinal")
        if (not isinstance(self.source_extent, WorkspaceExtent)
                or type(self.source_extent.width) is not int
                or type(self.source_extent.height) is not int
                or not isinstance(self.width_axis, BoundaryAxis)):
            raise TypeError("independent native directions require typed source axes")
        if any(not isinstance(interval, FiniteInterval) for interval in (
                self.sequence_span_px, self.top_position_hull_px, self.bottom_position_hull_px)):
            raise TypeError("independent native direction bands must be finite intervals")
        source_length = (self.source_extent.width if self.width_axis == BoundaryAxis.X
                         else self.source_extent.height)
        if (self.sequence_span_px.width <= 0.0
                or self.sequence_span_px.minimum < -0.5
                or self.sequence_span_px.maximum > source_length - 0.5):
            raise ValueError("independent native direction span leaves the actual source")
        if (isinstance(self.lane_reference_trace_px, bool)
                or not isinstance(self.lane_reference_trace_px, (int, float))
                or not math.isfinite(self.lane_reference_trace_px)):
            raise ValueError("independent native directions require a finite reference trace")
        if (not isinstance(self.top_observation_id, ObservationId)
                or not isinstance(self.bottom_observation_id, ObservationId)
                or self.top_observation_id == self.bottom_observation_id):
            raise ValueError("independent native directions require two distinct native IDs")
        if self.top_position_hull_px.maximum >= self.bottom_position_hull_px.minimum:
            raise ValueError("independent native direction bands must be strictly ordered")
        for fingerprint in (self.top_geometry_fingerprint, self.bottom_geometry_fingerprint):
            if (not isinstance(fingerprint, str) or len(fingerprint) != 64
                    or any(character not in "0123456789abcdef" for character in fingerprint)):
                raise ValueError("independent native geometry fingerprints must be SHA-256 hex")


@dataclass(frozen=True)
class IndependentNativeCrossDirectionWorkBound:
    """Conservative metadata reservation for one build or binding replay.

    The caller charges this to its existing Frame/Cross work and storage pools.
    Original bindings, raw bodies and identity strings are borrowed, not copied.
    """

    value_visit_bound: int
    retained_byte_bound: int
    peak_temporary_byte_bound: int

    def __post_init__(self) -> None:
        if any(type(value) is not int or value < 0 for value in (
                self.value_visit_bound, self.retained_byte_bound, self.peak_temporary_byte_bound)):
            raise ValueError("independent native direction work bounds must be nonnegative integers")
