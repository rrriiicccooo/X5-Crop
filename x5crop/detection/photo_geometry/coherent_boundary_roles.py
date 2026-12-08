"""Shared native coherent-background side support for boundary roles.

The caller supplies the complete registered trace lattice and the original
parents for one measured edge.  This module only evaluates the side votes; it
does not infer photo identity, placement, ordinals, or any candidate geometry.
"""

from dataclasses import dataclass

from ...domain import EvidenceState
from .measurement_model import NativeBackgroundTexture
from .model import (
    MINIMUM_INDEPENDENT_SUPPORT_REGIONS,
    PHOTO_BOUNDARY_MEASUREMENT_SPEC,
    SPATIAL_SUPPORT_REGION_COUNT,
    spatial_support_region_index,
)
from .trace_support import (
    source_spanning_continuous_trace_support,
    trace_support_is_one_connected_run,
)


@dataclass(frozen=True)
class PreparedCoherentTraceLattice:
    """Immutable region mapping for one complete registered trace lattice."""

    traces: tuple[int, ...]
    region_indices: tuple[int, ...]

    @classmethod
    def from_traces(cls, traces) -> "PreparedCoherentTraceLattice":
        canonical = tuple(traces)
        if len(canonical) < SPATIAL_SUPPORT_REGION_COUNT:
            raise ValueError("coherent trace lattice has insufficient support rows")
        regions = tuple(
            spatial_support_region_index(canonical, trace) for trace in canonical
        )
        return cls(canonical, regions)

    def __post_init__(self) -> None:
        if (
            not isinstance(self.traces, tuple)
            or not isinstance(self.region_indices, tuple)
            or len(self.traces) < SPATIAL_SUPPORT_REGION_COUNT
            or any(type(trace) is not int for trace in self.traces)
            or tuple(sorted(set(self.traces))) != self.traces
            or len(self.region_indices) != len(self.traces)
            or any(type(region) is not int for region in self.region_indices)
        ):
            raise ValueError("coherent trace lattice must be a canonical tuple")
        expected = tuple(
            spatial_support_region_index(self.traces, trace) for trace in self.traces
        )
        if self.region_indices != expected:
            raise ValueError("coherent trace lattice region mapping is not canonical")


def coherent_background_supported_sides(
    *,
    trace_lattice: PreparedCoherentTraceLattice,
    edge_trace_coordinates,
    points,
    physical_line_region,
    excluded_sides=(),
) -> tuple[int, ...]:
    """Return independently supported coherent-background directions.

    ``trace_lattice`` is the caller's already canonicalized, complete
    registered lattice prepared once for its batch.  Every lattice row remains
    in the vote denominator; an absent edge trace contributes an unknown
    (zero) vote.  Parent aliases on one trace are one vote only, and
    disagreement makes the whole edge unusable.  A returned direction is a
    support hint only and carries no photo or ordinal authority.
    """

    if not isinstance(trace_lattice, PreparedCoherentTraceLattice):
        raise TypeError("coherent side support requires a prepared trace lattice")
    if physical_line_region is None:
        return ()
    lattice = trace_lattice.traces
    registered = set(lattice)
    if not set(edge_trace_coordinates).issubset(registered):
        return ()
    if not points or any(point is None for point in points):
        return ()

    spec = PHOTO_BOUNDARY_MEASUREMENT_SPEC
    if any(
        point.gradient_z < spec.gradient_z_minimum
        or max(point.tone_z, point.texture_z) < spec.tone_or_texture_z_minimum
        for point in points
    ):
        return ()

    native = tuple(
        getattr(point, "native_background_texture", None) for point in points
    )
    if any(
        not isinstance(value, NativeBackgroundTexture)
        or value.coherent_state != EvidenceState.SUPPORTED
        for value in native
    ):
        return ()

    directions = {}
    for point, value in zip(points, native, strict=True):
        directions.setdefault(point.trace_coordinate_px, set()).add(
            value.coherent_background_preference_side
        )
    return coherent_trace_side_majorities(
        trace_lattice, edge_trace_coordinates, directions, excluded_sides,
    )


def coherent_trace_side_majorities(
    trace_lattice, edge_trace_coordinates, directions, excluded_sides,
) -> tuple[int, ...]:
    """Apply the original complete-lattice test to registered row votes."""
    # Repeated parents on one trace never become independent votes.  A
    # disagreement rejects new support for the whole edge; it is not a
    # per-row unknown vote.
    if (
        set(directions) != set(edge_trace_coordinates)
        or any(len(values) != 1 for values in directions.values())
    ):
        return ()

    # Every registered row remains in both denominators.  A row missing from
    # this native line is unknown, never an extra favorable vote.
    lattice = trace_lattice.traces
    votes = tuple(
        next(iter(directions[trace])) if trace in directions else 0
        for trace in lattice
    )
    excluded = set(excluded_sides)
    additions = []
    for direction in (-1, 1):
        if direction in excluded:
            continue
        if 2 * sum(value == direction for value in votes) <= len(votes):
            continue
        independent = 0
        for region in range(SPATIAL_SUPPORT_REGION_COUNT):
            members = tuple(
                value
                for value, region_index in zip(
                    votes,
                    trace_lattice.region_indices,
                    strict=True,
                )
                if region_index == region
            )
            independent += bool(
                members
                and 2 * sum(value == direction for value in members) > len(members)
            )
        if independent >= MINIMUM_INDEPENDENT_SUPPORT_REGIONS:
            additions.append(direction)

    # Source spanning and one-run continuity are only needed for a genuinely
    # new side.  Existing role hints do not trigger an additional proof.
    if additions and not (
        source_spanning_continuous_trace_support(
            lattice,
            edge_trace_coordinates,
            spec=PHOTO_BOUNDARY_MEASUREMENT_SPEC,
        )
        and trace_support_is_one_connected_run(
            lattice,
            edge_trace_coordinates,
            spec=PHOTO_BOUNDARY_MEASUREMENT_SPEC,
        )
    ):
        return ()
    return tuple(additions)
