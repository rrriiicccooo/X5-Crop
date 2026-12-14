"""Use directly paired end-photo contacts to test weak global Cross assignments."""

from .model import PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC
from .robust_line_fit import LINE_REGION_ARITHMETIC_EPSILON_PX
from .template_cross_model import CrossEvidence
from .template_family_membership import (
    MembershipAnchorPolicy, MembershipState, RimMembershipReduction, project_rim_groups,
)


def _collision_traces(observation, contacts, clearance, radius):
    # Positions are in trace order. Transition IDs are separately canonicalized
    # by identity, so never zip them with these coordinates.
    hits = []
    for x, position in zip(observation.trace_coordinates_px, observation.trace_position_intervals_px, strict=True):
        if x not in contacts:
            continue
        top, bottom = contacts[x]
        if top.maximum + clearance < position.minimum and position.maximum < bottom.minimum - clearance:
            hits.append(x)
    return tuple(hits) if hits and hits[-1] - hits[0] > 2 * radius else ()


def _plan(scopes, original_count, ray_count):
    # Borrow registered intervals and scope identities. Include both projected
    # lists during validation, incidence bit sets, sorting and lookup indices.
    groups = sum(len(scope.maximal_member_groups) for scope in scopes)
    atoms = sum(scope.atom_count for scope in scopes)
    slots = sum(len(g) for scope in scopes for g in scope.maximal_member_groups)
    words = (groups + 29) // 30
    return (scopes[-1].identity_plan.retained_scope_prefix_bytes + scopes[-1].retained_bytes
            + 16384 + 512 * (ray_count + original_count + groups) + 64 * slots
            + (512 + 40 * words + 16 * ray_count) * (atoms + 4))


def measured_rim_reduction(divider, scopes, original_ids, registered, scale, cross_traces):
    """Only an original paired ray in the same independently measured terminal photo can veto."""
    optical = None if divider is None else divider.connected_optical
    if optical is None or not scopes or any(scope.state != MembershipState.COMPLETE
            or scope.anchor_policy != MembershipAnchorPolicy.FIXED_ALL for scope in scopes):
        return None
    height, width = optical.terminal_height, optical.terminal_width
    if (height is None or height.measured_height_px is None or width is None or width.evidence is None
            or not width.references or (width.evidence.source_id, width.evidence.lane_id)
            != (divider.source_id, divider.lane_id)):
        return None
    attempt, = (row for row in height.attempts if row.height_px is not None)
    peak = _plan(scopes, len(original_ids), len(attempt.rays))
    if peak > max(scope.cache_temporary_bytes for scope in scopes):
        return None
    traces = tuple(ray.trace for ray in attempt.rays)
    if (attempt.physical_ordinal not in (1, len(divider.partition.compartments))
            or not traces or tuple(t for t in cross_traces if traces[0] <= t <= traces[-1]) != traces):
        return None
    contacts = {ray.trace: (ray.top.contact.position_px, ray.bottom.contact.position_px)
                for ray in attempt.rays if ray.top.contact is not None and ray.bottom.contact is not None
                and not ray.top.budget_limited and not ray.bottom.budget_limited}
    radius = max(ref.radius_px for ref in width.references)
    # Expand the measured rim by its line uncertainty and require one full
    # transition gap of scene beyond it, even after the raw fit allowance.
    clearance = (SPEC.inlier_minimum_threshold_mm * scale + 2 * SPEC.transition_gap_px(scale)
                 + LINE_REGION_ARITHMETIC_EPSILON_PX)
    wanted = {key for scope in scopes for group in scope.maximal_member_groups for key in group}
    wanted.intersection_update(original_ids)
    weak = {b.observation_id for side in (registered.top_bindings, registered.bottom_bindings) for b in side
            if b.observation_id in wanted and b.evidence == CrossEvidence.DIRECT
            and b.independent_support_region_count == 1 and not b.role_authorized}
    collisions = []
    for row in registered.observations:
        if row.observation_id not in weak or row.independent_support_region_count != 1:
            continue
        hits = _collision_traces(row, contacts, clearance, radius)
        if hits:
            collisions.append((row.observation_id, hits))
    if not collisions:
        return None
    groups = project_rim_groups(scopes, {key for key, _ in collisions})
    return RimMembershipReduction(divider.source_id, divider.lane_id, divider.query_id, attempt.physical_ordinal,
                                  height.observation_ids, tuple(sorted(collisions, key=lambda pair: str(pair[0]))),
                                  groups, peak)


def validate_rim_membership(registered, divider, plan):
    receipt = None if registered is None else registered.membership_receipt
    if receipt is None or receipt.rim_reduction is None:
        return
    if (divider is None or divider.lane_id != plan.lane_id
            or receipt.rim_reduction != measured_rim_reduction(
                divider, receipt.scopes, receipt.original_observation_ids, registered,
                plan.scale_authority.height_axis_px_per_mm.maximum, plan.projected_queries.cross_trace_positions_px)):
        raise ValueError('Cross membership lost its original paired terminal contacts')
