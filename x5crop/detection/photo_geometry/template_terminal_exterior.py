"""Retain scanner edges as protection when their proposed aperture height is physically contradicted."""

from dataclasses import dataclass, replace

from ...domain import EvidenceState, FiniteInterval, ObservationId
from .model import BoundaryRole, SPATIAL_SUPPORT_REGION_COUNT
from .native_guarded_leader import GuardedLeaderSequence, _measured_hull, shared_width_domain
from .native_guarded_terminal_exterior import TerminalRailContact
from .output_model import OutputBoundaryUse
from .source_geometry import SourceScanGeometry
from .template_cross_model import CrossEvidence, CrossFitStatus
from .template_family_membership import MembershipState


def _scanner_binding(binding, observations, increasing, guard):
    """Compare in the original trace coordinate, never at the fitted centre."""
    if (binding.role != (BoundaryRole.BOTTOM if increasing else BoundaryRole.TOP)
            or binding.evidence != CrossEvidence.DIRECT or not binding.role_authorized
            or len(binding.trace_position_intervals_px) != len(binding.trace_coordinates_px)
            or len(set(binding.trace_coordinates_px)) != len(binding.trace_coordinates_px)
            or binding.independent_support_region_count != SPATIAL_SUPPORT_REGION_COUNT):
        return False
    domains = dict(zip(binding.trace_coordinates_px, binding.trace_position_intervals_px, strict=True))
    paired = 0
    for row in observations:
        domain = domains.get(row.trace)
        if domain is None or not any(domain.contains(cut) for cut in row.scanner_cuts_px):
            return False
        inner = row.inner_position_px
        if inner is None:
            continue
        paired += 1
        outer = min(row.scanner_cuts_px) if increasing else max(row.scanner_cuts_px)
        if increasing:
            if min(outer, domain.minimum) <= inner.maximum + guard:
                return False
        elif max(outer, domain.maximum) >= inner.minimum - guard:
            return False
    return paired > len(observations)//2


@dataclass(frozen=True)
class TerminalCrossProtection:
    leader: GuardedLeaderSequence
    exterior_edge_id: ObservationId
    contacts: tuple[tuple[TerminalRailContact, ...], tuple[TerminalRailContact, ...]]
    guard_px: int
    intervals: tuple[tuple[FiniteInterval, FiniteInterval], ...]
    height_observation_ids: tuple[ObservationId, ObservationId]
    measured_height_px: FiniteInterval
    output_source: SourceScanGeometry

    @property
    def cost_bytes(self):
        return 8192 + 2048*len(self.intervals) + sum(512+64*len(row.scanner_cuts_px)
                                                   for side in self.contacts for row in side)

    def matches_source(self, guarded):
        e = guarded.terminal_exterior
        h = guarded.terminal_rim_height
        front = guarded.terminal_reads[-1].front
        return (e is not None and not e.literal_budget_limited and h is not None
                and (self.leader.source_id, self.leader.lane_id, self.leader.width_axis, self.leader.source_shape)
                    == (guarded.source_id, guarded.lane_id, guarded.width_axis, guarded.source_shape)
                and self.leader == guarded.measured_leader and self.intervals == e.intervals
                and self.contacts == e.contacts and self.guard_px == e.guard_px
                and self.height_observation_ids == h.observation_ids and self.measured_height_px == h.measured_height_px
                and front.relative_read.associated_edges == (self.exterior_edge_id,))

    def matches_context(self, context):
        initial = context.initial_source_scan_geometry
        pair = context.competition.best
        if (not _separated(context, self.contacts, self.guard_px, self.measured_height_px)
                or len(self.intervals) != context.cross_input.template.count
                or len(self.leader.frames) != len(self.intervals)
                or len(self.height_observation_ids) != 2 or len(set(self.height_observation_ids)) != 2
                or self.output_source.geometry_id in (initial.geometry_id, context.source_scan_geometry.geometry_id)
                or not set(pair.bound_observation_ids).isdisjoint(self.height_observation_ids)
                or not all(isinstance(key, ObservationId) for key in self.height_observation_ids)):
            return False
        expected = _measured_source(initial, self.measured_height_px, self.height_observation_ids)
        return replace(expected, geometry_id=self.output_source.geometry_id) == self.output_source

    def preserves_anchors(self, *fits):
        return all(not any(fit.role_bindings[:-1]) and fit.role_bindings[-1] is not None
                   and fit.role_bindings[-1].observation_id == self.exterior_edge_id
                   and not fit.adjacency_relations and fit.template.direction == 1
                   and fit.template.count == len(self.intervals) for fit in fits if fit is not None)

    def supports_fit(self, fit):
        # An unobserved Grid prefix must be followed by its own measured
        # exterior anchor. An observed role is never trimmed to a compartment.
        return (self.preserves_anchors(fit) and fit.calibrated_nominal_grid_fit_state is not None
                and shared_width_domain(self.leader.frames, fit.template.frame_width_px, fit.template.pitch_px)
                    is not None)

    def cover(self, placement, originals):
        from .template_output import _rebuild_protected_window
        from .model import BoundaryAxis
        from ...domain import Box

        if (not self.supports_fit(placement.sequence_fit) or placement.source_scan_geometry != self.output_source
                or placement.lane_id != self.leader.lane_id or placement.width_axis != self.leader.width_axis
                or len(originals) != len(self.intervals)
                or placement.cross_fit.boundary_use != OutputBoundaryUse.APERTURE_PAIR):
            return ()
        axis = int(placement.width_axis == BoundaryAxis.Y)
        extent = originals[0].source_extent
        shape = (extent.height, extent.width) if axis else (extent.width, extent.height)
        if shape != self.leader.source_shape:
            return ()
        result = []
        for i, (frame, original, measured, (long, short)) in enumerate(zip(
                placement.frames, originals, self.leader.frames, self.intervals, strict=True)):
            if (original.source_extent != extent or original.sampling_authority_box != Box(0, 0, extent.width, extent.height)
                    or original.native_compartment_protection is not None
                    or not -.5 <= long.minimum <= measured.protection.minimum < measured.protection.maximum <= long.maximum <= shape[0]-.5
                    or not -.5 <= short.minimum <= measured.transverse.minimum < measured.transverse.maximum <= short.maximum <= shape[1]-.5
                    or any(not -.5 <= p[axis] <= shape[0]-.5 for p in original.mandatory_source_footprint)):
                return ()
            # Retain the full previous Cross envelope. Bound only unobserved
            # Grid propagation beyond the independently measured rising face.
            evidence = replace(measured, protection=long, transverse=short)
            mandatory = _measured_hull(original, evidence, axis, grid_only=i+1 < len(originals), minimum_start=long.minimum)
            result.append(_rebuild_protected_window(placement, None, frame, original, mandatory))
        return tuple(result)


def _separated(context, contacts, guard, height):
    competition = context.competition
    pair = competition.best
    initial = context.initial_source_scan_geometry
    if (guard <= 0 or len(contacts) != 2 or not all(contacts) or context.local_refinements_closed
            or tuple(t.trace for t in contacts[0]) != tuple(t.trace for t in contacts[1])
            or any(b.trace <= a.trace for a, b in zip(contacts[0], contacts[0][1:]))
            or initial.height_state.observation_ids or competition.status != CrossFitStatus.RESOLVED
            or competition.runner_up is not None or pair is None or not pair.direct_pair
            or len(pair.direct_bindings) != 2 or pair.boundary_use != OutputBoundaryUse.APERTURE_PAIR
            or pair.height_compatibility_px is None or pair.height_compatibility_px.minimum <= height.maximum
            or competition.aperture_aspect_ratio_authority.state != EvidenceState.UNAVAILABLE
            or competition.aperture_aspect_ratio_authority.blocks_cross_resolution
            or not context.membership_projection_complete or context.membership_state != MembershipState.COMPLETE
            or not context.membership_scope_states or any(s != MembershipState.COMPLETE for s in context.membership_scope_states)):
        return False
    paired = tuple(i for i, (top, bottom) in enumerate(zip(*contacts, strict=True))
                   if top.inner_position_px is not None and bottom.inner_position_px is not None)
    n = len(contacts[0])
    if (len(paired) <= n//2 or len({i*SPATIAL_SUPPORT_REGION_COUNT//n for i in paired})
            != SPATIAL_SUPPORT_REGION_COUNT):
        return False
    solvers = context.solver_top_observation_ids, context.solver_bottom_observation_ids
    return all(solvers[i].count(binding.observation_id) == 1
               and binding.observation_id not in solvers[1-i]
               and context.registration_observation_ids.count(binding.observation_id) == 1
               and _scanner_binding(binding, rows, bool(i), guard)
               for i, (binding, rows) in enumerate(zip(pair.direct_bindings, contacts, strict=True)))


def _measured_source(initial, height, ids):
    return SourceScanGeometry.from_axis_states(initial.frame_spec, initial.width_state,
        initial.height_state.intersect_observed_extent(height, observation_ids=ids),
        scale_authority=initial.scale_authority)


def terminal_cross_cost(guarded, context):
    rays = sum(1+len(row.scanner_cuts_px) for group in guarded.terminal_exterior.contacts for row in group)
    coordinates = (sum(len(b.trace_coordinates_px) for b in context.competition.best.direct_bindings)
                   + len(context.registration_observation_ids) + len(context.solver_top_observation_ids)
                   + len(context.solver_bottom_observation_ids))
    n = len(guarded.measured_leader.frames)
    return 8192 + 256*(rays+coordinates+n), 16384 + 4096*n + 1024*(rays+coordinates)


def terminal_cross_protection(guarded, context, fit):
    exterior = guarded.terminal_exterior
    height = guarded.terminal_rim_height
    if (exterior.literal_budget_limited or exterior.common_width_px is None or exterior.aligned_width_px is None
            or exterior.pitch_px != FiniteInterval(fit.template.pitch_px.minimum, fit.template.pitch_px.maximum)
            or not _separated(
            context, exterior.contacts, exterior.guard_px, height.measured_height_px)):
        return None
    outer, = guarded.terminal_reads[-1].front.relative_read.associated_edges
    initial = context.initial_source_scan_geometry
    source = _measured_source(initial, height.measured_height_px, height.observation_ids)
    protection = TerminalCrossProtection(guarded.measured_leader, outer, exterior.contacts, exterior.guard_px,
        exterior.intervals, height.observation_ids, height.measured_height_px, source)
    return protection if protection.supports_fit(fit) else None
