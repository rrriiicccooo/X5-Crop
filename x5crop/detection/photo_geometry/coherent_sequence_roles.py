"""Project complete registered coherent measurements onto native role hints.

This consumes only original observations and raw measurement parents.  It
does not create coordinates, pair photos, assign ordinals, or select a fit.
"""

from dataclasses import replace

from .coherent_boundary_roles import (
    PreparedCoherentTraceLattice,
    coherent_background_supported_sides,
)
from .model import BoundaryRole, SPATIAL_SUPPORT_REGION_COUNT
from .observation_types import BoundaryEdgeMeasurementBasis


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
    prepared_lattice = PreparedCoherentTraceLattice.from_traces(lattice)
    registered = frozenset(lattice)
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
