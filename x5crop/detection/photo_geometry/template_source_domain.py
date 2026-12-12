"""Registered canonical source domain for terminal phase admission."""

from __future__ import annotations

from dataclasses import dataclass

from ...domain import Box, FiniteInterval, ObservationId, WorkspaceExtent
from .axis_layout import axis_interval
from .measurement_model import PhotoBoundaryMeasurementSet
from .model import AuthoritySide, BoundaryAxis
from .native_ordinal_role_evidence import NativeOrdinalRoleEvidence
from .native_terminal_padding_model import NativeSourceTerminalPadding
from .native_terminal_stock_protection import TerminalStockProtection
from .observation_types import BoundaryEdgeObservation, SeparatorBandObservation
from .output_model import sampling_authority_bounds, source_boundary_sides
from .template_model import SequenceFit


@dataclass(frozen=True)
class PhaseSourceDomain:
    """TIFF and lane identity, without coordinate or clipping authority."""

    lane_id: str
    sampling_authority_box: Box
    source_extent: WorkspaceExtent
    width_axis: BoundaryAxis
    terminal_padding: tuple[NativeSourceTerminalPadding, ...] = ()
    interior_start_boundaries: tuple[ObservationId, ...] = ()
    terminal_stock_protections: tuple[TerminalStockProtection, ...] = ()
    complete_aperture_roles: tuple[ObservationId, ...] = ()
    native_ordinal_roles: NativeOrdinalRoleEvidence | None = None

    def __post_init__(self) -> None:
        if (
            not isinstance(self.lane_id, str)
            or not self.lane_id
            or not isinstance(self.width_axis, BoundaryAxis)
        ):
            raise ValueError("phase source domain identity is invalid")
        if not isinstance(self.sampling_authority_box, Box):
            raise TypeError("phase source domain requires a sampling box")
        if not isinstance(self.source_extent, WorkspaceExtent) or any(
            type(value) is not int
            for value in (self.source_extent.width, self.source_extent.height)
        ):
            raise ValueError("phase source domain requires canonical integer dimensions")
        if (not isinstance(self.terminal_padding, tuple)
                or any(not isinstance(item, NativeSourceTerminalPadding) for item in self.terminal_padding)
                or self.terminal_padding and self.sampling_authority_box != Box(
                    0, 0, self.source_extent.width, self.source_extent.height)):
            raise ValueError("terminal padding needs the complete true TIFF domain")
        if (not isinstance(self.interior_start_boundaries, tuple)
                or any(not isinstance(item, ObservationId) for item in self.interior_start_boundaries)
                or tuple(sorted(set(self.interior_start_boundaries), key=str)) != self.interior_start_boundaries
                or self.interior_start_boundaries and self.sampling_authority_box != Box(
                    0, 0, self.source_extent.width, self.source_extent.height)):
            raise ValueError('leading photo role counterevidence requires its complete original source')
        if (any(not isinstance(item, TerminalStockProtection)
                or item.lane_id != self.lane_id or item.width_axis != self.width_axis
                for item in self.terminal_stock_protections)
                or len({item.role for item in self.terminal_stock_protections}) != len(self.terminal_stock_protections)
                or self.terminal_stock_protections and self.sampling_authority_box != Box(
                    0, 0, self.source_extent.width, self.source_extent.height)):
            raise ValueError("terminal stock protection requires its complete original source")
        if (not isinstance(self.complete_aperture_roles, tuple)
                or self.complete_aperture_roles and (
                    len(self.complete_aperture_roles) != 2 or len(set(self.complete_aperture_roles)) != 2
                    or any(not isinstance(item, ObservationId) for item in self.complete_aperture_roles)
                    or self.sampling_authority_box != Box(0, 0, self.source_extent.width, self.source_extent.height))):
            raise ValueError("complete aperture roles require two distinct native edges on the original TIFF")
        if self.native_ordinal_roles is not None and (
                not isinstance(self.native_ordinal_roles, NativeOrdinalRoleEvidence)
                or self.sampling_authority_box != Box(0,0,self.source_extent.width,self.source_extent.height)):
            raise ValueError("measured native ordinals require the complete original TIFF domain")
        source_boundary_sides(self.sampling_authority_box, self.source_extent)

    def validate_registration(
        self,
        holder_span_px: FiniteInterval | None,
        measurement_sets: tuple[PhotoBoundaryMeasurementSet, ...],
    ) -> None:
        if any(
            not isinstance(item, PhotoBoundaryMeasurementSet)
            for item in measurement_sets
        ):
            raise TypeError("phase source domain requires typed measurement sets")
        if holder_span_px != axis_interval(
            self.sampling_authority_box,
            self.width_axis,
        ):
            raise ValueError("phase holder span differs from its canonical source domain")
        if any(
            item.query.lane_id != self.lane_id
            or item.query.boundary_axis != self.width_axis
            for item in measurement_sets
        ):
            raise ValueError("phase queries differ from their canonical source domain")


def source_clipped_terminal_roles(
    fit: SequenceFit,
    domain: PhaseSourceDomain,
) -> tuple[int, ...] | None:
    """Return true source-clipped terminals, or None for invalid lane geometry.

    An empty tuple is valid geometry without source clipping. Coordinates are
    read unchanged; this classification grants no role or placement authority.
    The scan visits at most R coordinates of one already fitted candidate.
    """

    if not isinstance(domain, PhaseSourceDomain):
        raise TypeError("terminal source classification requires a typed domain")
    positions = fit.model_role_positions_px
    bounds = sampling_authority_bounds(
        domain.sampling_authority_box,
        domain.source_extent,
    )
    sides = source_boundary_sides(
        domain.sampling_authority_box,
        domain.source_extent,
    )
    low, high = (
        (bounds[0], bounds[2])
        if domain.width_axis == BoundaryAxis.X
        else (bounds[1], bounds[3])
    )
    low_side, high_side = (
        (AuthoritySide.LEFT, AuthoritySide.RIGHT)
        if domain.width_axis == BoundaryAxis.X
        else (AuthoritySide.TOP, AuthoritySide.BOTTOM)
    )
    if any(not low <= position <= high for position in positions[1:-1]):
        return None
    low_terminal = 0 if fit.template.direction == 1 else len(positions) - 1
    high_terminal = len(positions) - 1 - low_terminal
    clipped = []
    for index in (0, len(positions) - 1):
        if positions[index] < low:
            if index != low_terminal or low_side not in sides:
                return None
            clipped.append(index)
        if positions[index] > high:
            if index != high_terminal or high_side not in sides:
                return None
            clipped.append(index)
    if any(
        fit.template.direction * (end - start) <= 0.0
        or min(max(start, end), high) <= max(min(start, end), low)
        for start, end in zip(positions[::2], positions[1::2], strict=True)
    ):
        return None
    return tuple(clipped)


@dataclass(frozen=True, slots=True)
class PaddedTerminalAdmission:
    terminal_role_index: int
    native_edges: tuple[BoundaryEdgeObservation, ...]
    separator_bands: tuple[SeparatorBandObservation, ...]
    physical_end_px: FiniteInterval


def prove_projected_padded_terminal(
    original, projected, direct_authority, domain, observations, separator_bands,
) -> PaddedTerminalAdmission | None:
    """Verify the same clipped role with independent native frame widths."""
    if not domain.terminal_padding:
        return None
    roles = source_clipped_terminal_roles(original, domain)
    if not roles or len(roles) != 1 or source_clipped_terminal_roles(projected, domain) != roles:
        return None
    terminal, = roles
    if original.role_bindings[terminal] is not None or projected.role_bindings[terminal] is not None:
        return None
    from .template_frame_width import (
        _complete_frame_width_observations, connected_frame_width_chains, independent_frame_width_pairs,
    )
    from .template_photo_support import full_native_sequence_projection

    # The same independently observed boundaries must survive the projection.
    facts = {fact.role_index: fact for fact in direct_authority.facts
             if fact.has_topology_independent_coordinate_authority}
    if len(facts) != len(original.role_bindings) - 1 or any(
        original.role_bindings[i] is None or projected.role_bindings[i] is None
        or original.role_bindings[i].observation_id != fact.observation_id
        or projected.role_bindings[i].observation_id != fact.observation_id
        for i, fact in facts.items()
    ):
        return None
    edges_by_id = {edge.observation_id: edge for edge in observations}
    if any(fact.observation_id not in edges_by_id for fact in facts.values()):
        return None
    native_edges = tuple(edges_by_id[facts[index].observation_id] for index in sorted(facts))
    if len({edge.observation_id for edge in native_edges}) != len(native_edges):
        return None
    pairs, incomplete = _complete_frame_width_observations(
        projected, direct_authority, native_edges, None,
    )
    if incomplete or len(pairs) < 2:
        return None
    chains = ()
    if not independent_frame_width_pairs(tuple(pair for _, pair in pairs)):
        chains = connected_frame_width_chains(projected, pairs, native_edges, separator_bands)
        if not chains:
            return None
    chain_bands = {relation.separator_band_observation_id for relation in projected.adjacency_relations
                   if relation.relation_ordinal in chains}
    native_bands = tuple(band for band in separator_bands if band.observation_id in chain_bands)
    pair_ordinals = tuple(ordinal for ordinal, _ in pairs)
    adjacent = 2 if terminal == 0 else len(projected.role_bindings) // 2 - 1
    if adjacent not in pair_ordinals:
        return None
    opposite = 1 if terminal == 0 else terminal - 1
    edge_id = facts[opposite].observation_id
    edge = edges_by_id[edge_id]
    if edge.physical_line_region is None:
        return None
    # Use the most conservative observed width of all complete frames without
    # assigning a coordinate to the white pad or the unavailable photo end.
    edge_domain = full_native_sequence_projection(
        edge.effective_full_position_interval_px, edge.full_direction_interval_degrees,
        edge.reference_trace_px, edge.physical_line_region, domain.source_extent, domain.width_axis,
    )
    width_minimum = min(pair.width_px.minimum for _, pair in pairs)
    width_maximum = max(pair.width_px.maximum for _, pair in pairs)
    normal_extent = domain.source_extent.width if domain.width_axis == BoundaryAxis.X else domain.source_extent.height
    increasing_side = projected.model_role_positions_px[terminal] > normal_extent - .5
    if not any(padding.increasing_side == increasing_side for padding in domain.terminal_padding):
        return None
    if increasing_side:
        end = FiniteInterval(edge_domain.minimum + width_minimum, edge_domain.maximum + width_maximum)
        if end.minimum <= normal_extent - .5:
            return None
    else:
        end = FiniteInterval(edge_domain.minimum - width_maximum, edge_domain.maximum - width_minimum)
        if end.maximum >= -.5:
            return None
    return PaddedTerminalAdmission(terminal, native_edges, native_bands, end)
