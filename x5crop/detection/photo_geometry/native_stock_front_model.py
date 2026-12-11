"""Original trace geometry shared by signed stock fronts."""

from dataclasses import dataclass

from ...domain import FiniteInterval, ObservationId


@dataclass(frozen=True, slots=True)
class StockFrontRay:
    transition_id: ObservationId
    trace_px: int
    position_px: FiniteInterval
