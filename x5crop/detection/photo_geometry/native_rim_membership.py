"""Check weak global Cross assignments against measured photo contacts or scene cells."""

import math

from .model import BoundaryRole, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC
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
    # project_rim_groups exhausts one scope's generator before building the
    # next incidence map. All projected groups and collisions remain live.
    incidence = max((512 + 40 * ((len(s.maximal_member_groups) + 29) // 30)) * (s.atom_count + 4)
                    for s in scopes)
    return (scopes[-1].identity_plan.retained_scope_prefix_bytes + scopes[-1].retained_bytes
            + 16384 + 512 * (ray_count + original_count + groups) + 64 * slots
            + incidence + 256 * len(scopes) + 16 * ray_count * (atoms + 4))


def _weak_observations(scopes, original_ids, registered):
    wanted = {key for scope in scopes for group in scope.maximal_member_groups for key in group}
    wanted.intersection_update(original_ids)
    wanted.difference_update(key for scope in scopes for key in scope.anchor_observation_ids)
    weak = {b.observation_id for side in (registered.top_bindings, registered.bottom_bindings) for b in side
            if b.observation_id in wanted and b.evidence == CrossEvidence.DIRECT
            and b.independent_support_region_count == 1 and not b.role_authorized}
    return (row for row in registered.observations if row.observation_id in weak and row.independent_support_region_count == 1)


def _scene_collision(row, cells, clearance):
    # Each line admitted by the membership oracle satisfies *all* its peak
    # intervals with one slope. The extreme two therefore bracket the line
    # at every intermediate trace. Outside them keep the full slope limit.
    slope = math.tan(math.radians(SPEC.maximum_measurable_line_angle_degrees))
    traces = row.trace_coordinates_px
    positions = row.trace_position_intervals_px
    if (row.role not in (BoundaryRole.TOP, BoundaryRole.BOTTOM) or len(traces) < 2
            or len(traces) != len(positions) or any(a >= b for a, b in zip(traces, traces[1:]))):
        return ()
    low, high = traces[0], traces[-1]
    bottom = row.role == BoundaryRole.BOTTOM
    # Orient both roles so a larger value cuts deeper into the photo.
    start, stop = (-positions[0].maximum, -positions[-1].maximum) if bottom else (
        positions[0].minimum, positions[-1].minimum)

    def inward_limit(trace):
        if trace <= low:
            return start - slope * (low - trace)
        if trace >= high:
            return stop - slope * (trace - high)
        return ((high - trace) * start + (trace - low) * stop) / (high - low)

    first = None
    for cell in cells:
        if cell.high_side != bottom:
            continue
        box = cell.box
        # In strip coordinates the trace axis is top..bottom. For each
        # possible straight line its minimum over the box is at one end.
        inward = min(inward_limit(box.top - .5), inward_limit(box.bottom - .5))
        if inward - clearance <= (.5 - box.left if bottom else box.right - .5):
            continue
        if first is None:
            first = cell
        elif first.box.bottom < box.top:
            return (first.trace, cell.trace)
    return ()


def _partition_reduction(divider, scopes, original_ids, registered, cross_traces, clearance, scene):
    if not scene.cross_cells or not divider.roles.connected_scene_sides:
        return None
    peak = _plan(scopes, len(original_ids), 2)
    peak += 128 * (len(cross_traces) + len(scene.cross_cells))
    if peak > max(scope.cache_temporary_bytes for scope in scopes):
        return None
    cells = tuple(c for c in scene.cross_cells if c.confirmed)
    lattice = frozenset(cross_traces)
    if (not cells or any(c.trace not in lattice or c.box.top + (c.box.bottom - c.box.top) // 2 != c.trace
                         or c.box.bottom - c.box.top != c.box.right - c.box.left for c in cells)
            or len({(c.trace, c.high_side) for c in cells}) != len(cells)):
        return None
    return _cell_reduction(divider, scopes, original_ids, registered, clearance, cells, peak)


def _strip_reduction(divider, scopes, original_ids, registered, cross_traces, clearance, texture):
    if not texture.chain or not texture.transverse or len(texture.chain) != len(divider.partition.compartments):
        return None
    strips = texture.transverse
    count = sum(len(s.contacts) for s in strips)
    peak = _plan(scopes, len(original_ids), 2) + 128*(len(cross_traces)+len(strips)+count)
    if not count or peak > max(scope.cache_temporary_bytes for scope in scopes):
        return None
    lattice = frozenset(cross_traces)
    if (any(s.trace not in lattice or not 1 < s.ordinal < len(texture.chain) for s in strips)
            or len({(s.trace, s.high_side) for s in strips}) != len(strips)):
        return None
    cells = tuple(sorted((c for s in strips for c in s.contacts), key=lambda c: c.box.top))
    return _cell_reduction(divider, scopes, original_ids, registered, clearance, cells, peak)


def _cell_reduction(divider, scopes, original_ids, registered, clearance, cells, peak):
    collisions = []
    for row in _weak_observations(scopes, original_ids, registered):
        hits = _scene_collision(row, cells, clearance)
        if hits:
            collisions.append((row.observation_id, hits))
    if not collisions:
        return None
    groups = project_rim_groups(scopes, {key for key, _ in collisions})
    return RimMembershipReduction(divider.source_id, divider.lane_id, divider.query_id, None, (),
                                  tuple(sorted(collisions, key=lambda pair: str(pair[0]))), groups, peak)


def _uniform_end_reduction(divider, scopes, original_ids, registered, cross_traces, clearance):
    texture = getattr(divider, 'separated_scenes', None)
    if texture is None or not texture.uniform_ends or not texture.chain or not texture.regional.chains:
        return None
    peak = _plan(scopes, len(original_ids), 2) + 128*(len(cross_traces)+len(texture.uniform_ends))
    if peak > max(scope.cache_temporary_bytes for scope in scopes):
        return None
    lattice = frozenset(cross_traces)
    # A continuous rail may constrain an enclosing boundary even outside
    # the photos. This test only concerns isolated, unqualified fragments.
    protected = {b.observation_id for side in (registered.top_bindings, registered.bottom_bindings) for b in side
                 if b.role_authorized or b.source_spanning_continuous or b.enclosing_pair_id is not None
                 or b.coarse_native_constraint is not None or b.native_continuity_constraint is not None
                 or b.coarse_side_fact is not None or b.coarse_side_track is not None
                 or b.photo_domain_support is not None or b.coherent_role_support is not None}
    collisions = []
    for row in _weak_observations(scopes, original_ids, registered):
        traces = row.trace_coordinates_px
        if (row.observation_id not in protected and all(t in lattice for t in traces)
                and any(end.contains(row, clearance) for end in texture.uniform_ends)):
            collisions.append((row.observation_id, (traces[0], traces[-1])))
    if not collisions:
        return None
    groups = project_rim_groups(scopes, {key for key, _ in collisions})
    return RimMembershipReduction(divider.source_id, divider.lane_id, divider.query_id, None, (),
                                  tuple(sorted(collisions, key=lambda pair: str(pair[0]))), groups, peak)


def measured_rim_reduction(divider, scopes, original_ids, registered, scale, cross_traces):
    """Entire membership must be known before testing weak optional atoms."""
    optical = None if divider is None else divider.connected_optical
    if divider is None or not scopes or any(scope.state != MembershipState.COMPLETE
            or scope.anchor_policy != MembershipAnchorPolicy.FIXED_ALL for scope in scopes):
        return None
    clearance = (SPEC.inlier_minimum_threshold_mm * scale + 2 * SPEC.transition_gap_px(scale)
                 + LINE_REGION_ARITHMETIC_EPSILON_PX)
    if optical is None:
        return _uniform_end_reduction(divider, scopes, original_ids, registered, cross_traces, clearance)
    scene = getattr(optical, 'partition_scenes', None)
    if scene is not None:
        return _partition_reduction(divider, scopes, original_ids, registered, cross_traces, clearance, scene)
    texture = getattr(optical, 'terminal_texture', None)
    if texture is not None and texture.transverse:
        return _strip_reduction(divider, scopes, original_ids, registered, cross_traces, clearance, texture)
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
    collisions = []
    for row in _weak_observations(scopes, original_ids, registered):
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
        raise ValueError('Cross membership lost its original paired contacts or partition scenes')
