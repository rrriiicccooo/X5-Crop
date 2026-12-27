"""Original exterior protection for a source terminal with two measured faces."""

from dataclasses import dataclass
import math

from ...domain import EvidenceState, FiniteInterval, ObservationId
from .line_observations import PhysicalLineRegion
from .model import BoundaryAxis, BoundaryRole
from .robust_line_fit import intersect_physical_line_regions


@dataclass(frozen=True, slots=True)
class TerminalFaceConflict:
    original_edge_id: ObservationId
    original_region: PhysicalLineRegion
    measured_region: PhysicalLineRegion

    def __post_init__(self):
        if (not isinstance(self.original_edge_id,ObservationId)
                or intersect_physical_line_regions(self.original_region,self.measured_region) is not None):
            raise ValueError("terminal face conflict requires disjoint original and measured line regions")

    def matches(self, binding):
        return (binding is not None and binding.observation_id == self.original_edge_id
                and binding.line_evidence is not None
                and binding.line_evidence.physical_line_region == self.original_region
                and binding.line_evidence.physical_position_offset_px == FiniteInterval.exact(0.0))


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
    terminal_exterior_px: float | None = None
    incompatible_inner: TerminalFaceConflict | None = None
    full_width_stock_limit_px: float | None = None
    interface_stock_limit_px: float | None = None
    scanner_guard_px: int | None = None

    def __post_init__(self):
        if self.incompatible_inner is not None and not isinstance(self.incompatible_inner,TerminalFaceConflict):
            raise ValueError("terminal protection requires the original typed coordinate conflict")
        conflict_edge = None if self.incompatible_inner is None else self.incompatible_inner.original_edge_id
        identities = (self.stock_boundary_id, self.inner_edge_id, self.exterior_edge_id,
                      *(item for item in (self.stock_interface_edge_id,conflict_edge)
                        if item is not None))
        if (not self.source_id or not self.lane_id or not self.query_id
                or not isinstance(self.width_axis, BoundaryAxis) or self.direction not in (-1, 1)
                or self.role not in (BoundaryRole.START, BoundaryRole.END)
                or len(set(identities)) != len(identities)
                or any(not isinstance(value, ObservationId) for value in identities)
                or not isinstance(self.required_source_normal_px, FiniteInterval)
                or self.terminal_exterior_px is not None and (not math.isfinite(self.terminal_exterior_px)
                    or not self.required_source_normal_px.contains(self.terminal_exterior_px))):
            raise ValueError("terminal stock protection lost its original side and optical faces")
        limit = self.full_width_stock_limit_px
        if limit is not None:
            front = self.terminal_exterior_px
            bounds = self.required_source_normal_px
            if (front is None or self.incompatible_inner is not None or self.stock_interface_edge_id is not None
                    or not math.isfinite(limit)
                    or not (front < limit < bounds.maximum if self.increasing else bounds.minimum < limit < front)):
                raise ValueError("full-width exterior must preserve the transition on the original stock side")
        gap = self.scanner_guard_px
        if gap is not None and (type(gap) is not int or gap <= 0 or limit is None
                                or abs(limit-self.terminal_exterior_px) <= gap):
            raise ValueError("scanner clearance must lie strictly inside the original full-width guard")
        face = self.interface_stock_limit_px
        if face is not None and (self.stock_interface_edge_id is None or limit is not None
                or self.incompatible_inner is not None or self.terminal_exterior_px is not None
                or not self.required_source_normal_px.minimum < face < self.required_source_normal_px.maximum):
            raise ValueError("stock wall must separate the measured photo and the terminal material")

    @property
    def increasing(self):
        return (self.role == BoundaryRole.END) == (self.direction == 1)

    @property
    def scanner_limit_px(self):
        """For verified delivery only. Registration and admission keep the entire outer face."""
        if self.scanner_guard_px is None:
            return None
        return self.terminal_exterior_px + (self.scanner_guard_px if self.increasing else -self.scanner_guard_px)

    @property
    def output_normal_px(self):
        """Keep the original hull for role and registration checks."""
        bounds = self.required_source_normal_px
        limit = self.full_width_stock_limit_px
        if limit is None:
            limit = self.interface_stock_limit_px
        if limit is None:
            return bounds
        return (FiniteInterval(bounds.minimum, limit) if self.increasing
                else FiniteInterval(limit, bounds.maximum))

    def applies_to_projection(self, cross):
        if self.full_width_stock_limit_px is None and self.interface_stock_limit_px is None:
            return False
        from .template_cross_model import CrossLineProjectionBasis

        # Raster substitution can cover an unresolved Cross, but it cannot
        # promote a statistical direction to a physical endpoint projection.
        return (cross.line_projection_basis == CrossLineProjectionBasis.COMPLETE_PHYSICAL_DIRECTION
                and cross.longitudinal_projection_authority is not None
                and cross.longitudinal_projection_authority.state == EvidenceState.SUPPORTED)

    def applies_to_placement(self, placement):
        return self.applies_to_projection(placement.cross_fit) and (
            self.interface_stock_limit_px is None or self.matches_selected_inner(placement.sequence_fit))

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

    def rejects_incompatible_inner(self, fit):
        binding = fit.role_bindings[0 if self.role == BoundaryRole.START else -1]
        return (fit.template.direction == self.direction and self.incompatible_inner is not None
                and self.incompatible_inner.matches(binding))


@dataclass(frozen=True, slots=True)
class TerminalStockRoleRefutation:
    role_index: int
    observation_id: ObservationId
    terminal: TerminalStockProtection


def terminal_stock_role_conflicts(protections, variants, *, work_limit):
    """Use the independently closed TIFF end for stable raw role assignments."""
    if not protections or not variants:
        return (), 0
    count = variants[0].template.count
    direction = variants[0].template.direction
    if any((fit.template.count, fit.template.direction) != (count, direction) for fit in variants):
        return (), 0
    spent = 0
    for terminal in protections:
        if terminal.direction != direction:
            continue
        actual = 0 if terminal.role == BoundaryRole.START else 2 * count - 1
        if terminal.incompatible_inner is not None:
            cost = 4 + len(variants)
            if cost > work_limit - spent:
                return (), spent
            spent += cost
            if all(terminal.rejects_incompatible_inner(fit) for fit in variants):
                return (TerminalStockRoleRefutation(actual,terminal.incompatible_inner.original_edge_id,terminal),), spent
        if terminal.terminal_exterior_px is None:
            continue
        for index, bound in enumerate(variants[0].role_bindings):
            cost = 4 + len(variants)
            if cost > work_limit - spent:
                return (), spent
            spent += cost
            if bound is None:
                continue
            identity = bound.observation_id
            invalid = (identity == terminal.exterior_edge_id
                       or identity == terminal.inner_edge_id and index != actual)
            if invalid and all(fit.role_bindings[index] is not None
                               and fit.role_bindings[index].observation_id == identity for fit in variants[1:]):
                return (TerminalStockRoleRefutation(index, identity, terminal),), spent
    return (), spent


def terminal_stock_protections(owner):
    return getattr(owner, "terminal_stock_protections", ())
