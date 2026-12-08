"""Project complete registered coherent measurements onto native role hints.

This consumes only original observations and raw measurement parents.  It
does not create coordinates, pair photos, assign ordinals, or select a fit.
"""

from collections import Counter, defaultdict
from dataclasses import replace

from ...domain import EvidenceState
from .coherent_boundary_roles import (
    PreparedCoherentTraceLattice,
    coherent_background_supported_sides,
    coherent_trace_side_majorities,
)
from .measurement_model import NATIVE_BACKGROUND_TEXTURE_QUANTUM
from .model import (
    BoundaryRole, PHOTO_BOUNDARY_MEASUREMENT_SPEC, SPATIAL_SUPPORT_REGION_COUNT,
)
from .observation_types import BoundaryEdgeMeasurementBasis


def coherent_role_projection_bounds(observations, raw_count, trace_count, peak_group_count=0):
    """Full lookup/verification allowance and separate retained/scratch bytes.

    The caller pays its length-only planning pass before computing this bound.
    Identity indexing, raw lookups, two role votes and typed verification use
    the complete original set; run-local names do not grant a free cache hit.
    """
    edges = len(observations)
    references = sum(len(edge.transition_ids) for edge in observations)
    work = (256 + 128*(raw_count+edges+references+trace_count)*max(1, raw_count.bit_length())
            + 128*trace_count*trace_count
            + 128*edges*trace_count*max(1, trace_count.bit_length()))
    retained = 4096*edges
    scratch = 4096 + 128*raw_count + 4096*edges + 256*trace_count
    if peak_group_count:
        # The same-query peak join sorts G original groups and visits P raw
        # points. Each group has at most two adjacent peers.
        work += 128 * (raw_count + peak_group_count + references) * max(1, peak_group_count.bit_length())
        scratch += 256 * (raw_count + peak_group_count + references)
    return work, retained, scratch


def _shares_balanced_derivative_operand(left, right, left_group, right_group):
    left_peak, right_peak = left.peak_source, right.peak_source
    source = left_group.source
    return (
        left_group.complete and right_group.complete
        and left_group.selection_basis == right_group.selection_basis == 'gradient'
        and source == right_group.source
        and left_group.measurement_domain_px == right_group.measurement_domain_px
        and left_peak.polarity != 0 and left_peak.polarity == -right_peak.polarity
        and right_peak.source_coordinate_px - left_peak.source_coordinate_px == 2 * source.gap_px - 1
        and left.gradient_z == right.gradient_z >= source.gradient_z_minimum
    )


def _exterior_texture_side(left, right, source):
    left_texture = left.native_background_texture
    right_texture = right.native_background_texture
    if (left_texture is None or right_texture is None
            or left_texture.coherent_state != EvidenceState.SUPPORTED
            or right_texture.coherent_state != EvidenceState.SUPPORTED):
        return 0
    for texture in (left_texture, right_texture):
        query = texture.query
        if (query.gap_px != source.gap_px or query.window_px != source.window_px
                or query.boundary_axis != source.boundary_axis
                or query.source_extent != source.source_extent):
            return 0
    quantum = NATIVE_BACKGROUND_TEXTURE_QUANTUM
    if (left_texture.coherent_left_texture_mean + quantum < right_texture.coherent_right_texture_mean
            and left_texture.left_texture_mean + quantum < right_texture.right_texture_mean):
        return -1
    if (right_texture.coherent_right_texture_mean + quantum < left_texture.coherent_left_texture_mean
            and right_texture.right_texture_mean + quantum < left_texture.left_texture_mean):
        return 1
    return 0


def _paired_exterior_votes(measurements, observations):
    """Use the two outside kernels when opposite gradients reuse a sample.

    The registered gradient at x uses I[x+gap-1] - I[x-gap].  Exactly
    balanced opposite responses at that separation cancel the shared sample.
    Both original texture kernels on the outside exclude it.  They supply
    one direction vote on the existing measured edge.
    """
    ownership = Counter(raw_id for edge in observations for raw_id in edge.transition_ids)
    votes = {}
    for measurement in measurements:
        groups = measurement.peak_source_groups
        if not groups or any(group.split_gradient_reversals for group in groups):
            continue
        # The complete capture includes groups that provided no selected raw
        # transition. Those groups must still block apparent adjacency.
        def peak_key(group):
            return group.source.trace_coordinate_px, group.candidate_peak_coordinates_px[0]

        coordinates = Counter(map(peak_key, groups))
        groups = sorted(groups, key=peak_key)
        points = defaultdict(list)
        for point in measurement.transitions:
            if point.peak_source is not None:
                points[point.peak_source.group_id].append(point)
        pairs = []
        peers = Counter()
        for left_group, right_group in zip(groups, groups[1:]):
            if (left_group.source.trace_coordinate_px != right_group.source.trace_coordinate_px
                    or coordinates[peak_key(left_group)] != 1
                    or coordinates[peak_key(right_group)] != 1):
                continue
            left_members = points.get(left_group.primitive_id, ())
            right_members = points.get(right_group.primitive_id, ())
            if len(left_members) != 1 or len(right_members) != 1:
                continue
            left, right = left_members[0], right_members[0]
            if _shares_balanced_derivative_operand(left, right, left_group, right_group):
                pairs.append((left, right, left_group.source))
                peers.update((left.transition_id, right.transition_id))
        for left, right, source in pairs:
            left_id, right_id = left.transition_id, right.transition_id
            if peers[left_id] != 1 or peers[right_id] != 1:
                continue
            if ownership[left_id] + ownership[right_id] != 1:
                continue
            anchor = left if ownership[left_id] else right
            if max(anchor.tone_z, anchor.texture_z) < PHOTO_BOUNDARY_MEASUREMENT_SPEC.tone_or_texture_z_minimum:
                continue
            votes[anchor.transition_id] = _exterior_texture_side(left, right, source)
    return votes


def project_coherent_sequence_roles(observations, raw_by_id, trace_lattice, *, measurements=()):
    """Keep old roles and add only independently complete coherent hints."""
    lattice = tuple(sorted(set(trace_lattice)))
    if len(lattice) < SPATIAL_SUPPORT_REGION_COUNT:
        return tuple(observations)
    prepared_lattice = PreparedCoherentTraceLattice.from_traces(lattice)
    registered = frozenset(lattice)
    paired_votes = _paired_exterior_votes(measurements, observations) if measurements else {}
    results = []
    for edge in observations:
        if (
            edge.measurement_basis != BoundaryEdgeMeasurementBasis.DIRECT_TRACE
            or edge.physical_line_region is None
            or not set(edge.trace_coordinates_px).issubset(registered)
        ):
            results.append(edge)
            continue
        points = tuple(raw_by_id.get(identity) for identity in edge.transition_ids)
        excluded_sides = tuple(
            direction
            for role, direction in (
                (BoundaryRole.START, -1),
                (BoundaryRole.END, 1),
            )
            if role in edge.qualified_anchor_roles
        )
        additions = coherent_background_supported_sides(
            trace_lattice=prepared_lattice,
            edge_trace_coordinates=edge.trace_coordinates_px,
            points=points,
            physical_line_region=edge.physical_line_region,
            excluded_sides=excluded_sides,
        )
        if (not additions and len(excluded_sides) == 1 and paired_votes
                and all(point is not None for point in points)):
            directions = {}
            for point in points:
                directions.setdefault(point.trace_coordinate_px, set()).add(
                    paired_votes.get(point.transition_id, 0)
                )
            additions = coherent_trace_side_majorities(
                prepared_lattice, edge.trace_coordinates_px, directions, excluded_sides,
            )
        if not additions:
            results.append(edge)
            continue
        role_additions = tuple(
            role
            for role, direction in (
                (BoundaryRole.START, -1),
                (BoundaryRole.END, 1),
            )
            if direction in additions
        )
        roles = tuple(
            role
            for role in (BoundaryRole.START, BoundaryRole.END)
            if role in edge.qualified_anchor_roles or role in role_additions
        )
        results.append(replace(edge, qualified_anchor_roles=roles) if additions else edge)
    return tuple(results)
