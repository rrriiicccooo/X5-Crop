"""Rule out conditional overlap roles against an independent original stock partition."""

from dataclasses import dataclass

from ...domain import FiniteInterval, ObservationId
from .model import PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC
from .native_compartment_work import NativeCompartmentStage
from .observation_types import BoundaryEdgeMeasurementBasis
from .template_photo_support import native_sequence_projection


@dataclass(frozen=True, slots=True)
class NativeOverlapPartnerExclusion:
    pair_id: ObservationId
    bound_id: ObservationId
    partner_id: ObservationId
    partner_role_index: int
    original_envelope_px: FiniteInterval
    guarded_photo_px: FiniteInterval

    def __post_init__(self):
        if (not all(isinstance(item, ObservationId) for item in (self.pair_id, self.bound_id, self.partner_id))
                or self.bound_id == self.partner_id or type(self.partner_role_index) is not int
                or self.partner_role_index < 1
                or not isinstance(self.original_envelope_px, FiniteInterval)
                or not isinstance(self.guarded_photo_px, FiniteInterval)
                or not (self.original_envelope_px.maximum < self.guarded_photo_px.minimum
                        or self.original_envelope_px.minimum > self.guarded_photo_px.maximum)):
            raise ValueError("an unbound overlap partner must miss the entire protected photo domain")

    @property
    def key(self):
        return self.pair_id, self.bound_id, self.partner_id, self.partner_role_index


def _original_envelope(edge, positions, transverse):
    # Unbound means no fitted variant. An alias, a connection or a missing
    # original measurement would require its own additional protection.
    if (edge.measurement_basis != BoundaryEdgeMeasurementBasis.DIRECT_TRACE
            or edge.raw_evidence_group_id is not None or edge.sequence_connection_constraint is not None
            or edge.native_broad_supports or edge.aggregate_support_id is not None
            or edge.native_terminal_interface_id is not None or edge.full_direction_interval_degrees is None
            or edge.physical_line_region is None or not edge.transition_ids):
        return None
    raw = tuple(positions.get(identity) for identity in edge.transition_ids)
    if (any(row is None for row in raw) or len(raw) != len(set(edge.trace_coordinates_px))
            or len(raw) != len(edge.trace_coordinates_px)
            or {row[0] for row in raw} != set(edge.trace_coordinates_px)):
        return None
    readings = [edge.full_position_interval_px, edge.effective_full_position_interval_px]
    readings.extend(row[1] for row in raw)
    if edge.position_protection_interval_px is not None:
        readings.append(edge.position_protection_interval_px)
    positions_px = FiniteInterval(min(row.minimum for row in readings), max(row.maximum for row in readings))
    direction = edge.full_direction_interval_degrees
    angle = max(SPEC.maximum_measurable_line_angle_degrees, abs(direction.minimum), abs(direction.maximum))
    return native_sequence_projection(positions_px, FiniteInterval(-angle, angle), edge.reference_trace_px,
                                      edge.physical_line_region, FiniteInterval(-.5, transverse - .5))


def measure_overlap_exclusions(pairs, edges, walls, roles, query, transverse, work):
    """One paid registration per complete partition, before candidate-specific lookups."""
    if (not pairs or not walls or len(walls) != len(roles.compartments) - 1
            or not all(wall.used_optical_rails and wall.exterior_anchor is not None for wall in walls)):
        return ()
    count = len(roles.compartments)
    cells = 2 * len(pairs) * (count - 1)
    rows = len(roles.raw_position_records) + sum(len(edge.transition_ids) + (
        len(edge.physical_line_region.vertices) if edge.physical_line_region else 0) for edge in edges)
    visits = 8192 + 256 * (rows + len(edges) + cells)
    retained = 4096 + 512 * cells
    temporary = retained + 256 * (rows + len(edges)) + 8192
    if visits > work.remaining_visits or temporary > work.remaining_bytes:
        return ()
    if not work.reserve(NativeCompartmentStage.SOURCE_MEMBERSHIP, visits, temporary, retain=retained):
        return ()
    endpoints = {identity for pair in pairs for identity in pair.supporting_observation_ids}
    envelopes = {edge.observation_id: _original_envelope(edge, roles.positions_by_transition, transverse)
                 for edge in edges if edge.observation_id in endpoints}
    guard = SPEC.local_window_px(query.boundary_axis_scale_px_per_mm.maximum) // 2
    ordered = roles.compartments[::roles.direction]
    exclusions = []
    for pair in pairs:
        end, start = pair.supporting_observation_ids
        for ordinal in range(1, count):
            for bound, partner, index in ((end, start, 2 * ordinal), (start, end, 2 * ordinal - 1)):
                envelope = envelopes.get(partner)
                if envelope is None:
                    continue
                photo = ordered[index // 2].source_normal_extent_px
                reach = FiniteInterval(photo.minimum - guard, photo.maximum + guard)
                if envelope.maximum < reach.minimum or reach.maximum < envelope.minimum:
                    exclusions.append(NativeOverlapPartnerExclusion(
                        pair.observation_id, bound, partner, index, envelope, reach))
    return tuple(exclusions)
