"""Original exterior protection for a source terminal with two measured faces."""

from dataclasses import dataclass

from ...domain import FiniteInterval, ObservationId
from .model import BoundaryAxis, BoundaryRole


@dataclass(frozen=True, slots=True)
class TerminalStockProtection:
    source_id: str
    lane_id: str
    query_id: str
    width_axis: BoundaryAxis
    direction: int
    role: BoundaryRole
    stock_boundary_id: ObservationId
    inner_edge_id: ObservationId
    exterior_edge_id: ObservationId
    required_source_normal_px: FiniteInterval
    stock_interface_edge_id: ObservationId | None = None

    def __post_init__(self):
        identities = (self.stock_boundary_id, self.inner_edge_id, self.exterior_edge_id,
                      *(() if self.stock_interface_edge_id is None else (self.stock_interface_edge_id,)))
        if (not self.source_id or not self.lane_id or not self.query_id
                or not isinstance(self.width_axis, BoundaryAxis) or self.direction not in (-1, 1)
                or self.role not in (BoundaryRole.START, BoundaryRole.END)
                or len(set(identities)) != len(identities)
                or any(not isinstance(value, ObservationId) for value in identities)
                or not isinstance(self.required_source_normal_px, FiniteInterval)):
            raise ValueError("terminal stock protection lost its original side and optical faces")

    def at_frame(self, ordinal, frame_count):
        return ordinal == (1 if self.role == BoundaryRole.START else frame_count)

    def _matches(self, fit, identity):
        binding = fit.role_bindings[0 if self.role == BoundaryRole.START else -1]
        return fit.template.direction == self.direction and binding is not None and binding.observation_id == identity

    def matches_selected_inner(self, fit):
        return self._matches(fit, self.inner_edge_id)

    def rejects_selected_outer(self, fit):
        return (self._matches(fit, self.exterior_edge_id)
                or self.stock_interface_edge_id is not None and self._matches(fit, self.stock_interface_edge_id))


def terminal_stock_protections(owner):
    return getattr(owner, "terminal_stock_protections", ())
