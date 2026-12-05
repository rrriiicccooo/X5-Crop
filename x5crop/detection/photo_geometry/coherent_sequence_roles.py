"""Project complete registered coherent measurements onto native role hints.

This consumes only original observations and raw measurement parents.  It
does not create coordinates, pair photos, assign ordinals, or select a fit.
"""

from dataclasses import replace

from ...domain import EvidenceState
from .measurement_model import NativeBackgroundTexture
from .model import (
    BoundaryRole, MINIMUM_INDEPENDENT_SUPPORT_REGIONS, PHOTO_BOUNDARY_MEASUREMENT_SPEC,
    SPATIAL_SUPPORT_REGION_COUNT, spatial_support_region_index,
)
from .observation_types import BoundaryEdgeMeasurementBasis
from .trace_support import source_spanning_continuous_trace_support, trace_support_is_one_connected_run


def coherent_role_projection_bounds(observations, raw_count, trace_count):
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
    return work, retained, scratch


def project_coherent_sequence_roles(observations, raw_by_id, trace_lattice):
    """Keep old roles and add only independently complete coherent hints."""
    lattice = tuple(sorted(set(trace_lattice)))
    if len(lattice) < SPATIAL_SUPPORT_REGION_COUNT:
        return tuple(observations)
    regions = {trace: spatial_support_region_index(lattice, trace) for trace in lattice}
    registered = frozenset(lattice)
    spec = PHOTO_BOUNDARY_MEASUREMENT_SPEC
    results = []
    for edge in observations:
        if (edge.measurement_basis != BoundaryEdgeMeasurementBasis.DIRECT_TRACE
                or edge.physical_line_region is None
                or not set(edge.trace_coordinates_px).issubset(registered)):
            results.append(edge)
            continue
        points = tuple(raw_by_id.get(identity) for identity in edge.transition_ids)
        if (not points or any(point is None for point in points)
                or any(point.gradient_z < spec.gradient_z_minimum
                       or max(point.tone_z, point.texture_z) < spec.tone_or_texture_z_minimum
                       for point in points)):
            results.append(edge)
            continue
        native = tuple(getattr(point, 'native_background_texture', None) for point in points)
        if any(not isinstance(value, NativeBackgroundTexture)
               or value.coherent_state != EvidenceState.SUPPORTED for value in native):
            results.append(edge)
            continue
        directions = {}
        for point, value in zip(points, native, strict=True):
            directions.setdefault(point.trace_coordinate_px, set()).add(value.coherent_background_preference_side)
        # Repeated parents on one trace never become independent votes.  A
        # disagreement remains unknown rather than selecting either alias.
        if (set(directions) != set(edge.trace_coordinates_px)
                or any(len(values) != 1 for values in directions.values())):
            results.append(edge)
            continue
        # Every registered row remains in both denominators. A row missing
        # from this native line is unknown, never an extra favorable vote.
        votes = {trace: next(iter(directions[trace])) if trace in directions else 0
                 for trace in lattice}
        additions = []
        for role, direction in ((BoundaryRole.START, -1), (BoundaryRole.END, 1)):
            if role in edge.qualified_anchor_roles:
                continue
            if 2*sum(value == direction for value in votes.values()) <= len(votes):
                continue
            independent = 0
            for region in range(SPATIAL_SUPPORT_REGION_COUNT):
                members = tuple(value for trace, value in votes.items() if regions[trace] == region)
                independent += bool(members and 2*sum(value == direction for value in members) > len(members))
            if independent >= MINIMUM_INDEPENDENT_SUPPORT_REGIONS:
                additions.append(role)
        if additions and not (
            source_spanning_continuous_trace_support(lattice, edge.trace_coordinates_px, spec=spec)
            and trace_support_is_one_connected_run(lattice, edge.trace_coordinates_px, spec=spec)
        ):
            results.append(edge)
            continue
        roles = tuple(role for role in (BoundaryRole.START, BoundaryRole.END)
                      if role in edge.qualified_anchor_roles or role in additions)
        results.append(replace(edge, qualified_anchor_roles=roles) if additions else edge)
    return tuple(results)
