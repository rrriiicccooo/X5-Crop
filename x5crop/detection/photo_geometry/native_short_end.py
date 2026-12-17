"""Independent width measurements and the entire visible domain of a short end photo."""

from dataclasses import dataclass

from ...domain import FiniteInterval, ObservationId
from .model import BoundaryAxis, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC
from .native_compartment_work import NativeCompartmentStage as Stage
from .native_partition_exterior import (
    PartitionExteriorRead, exact_exterior_columns, observe_partition_exterior, replay_partition_exterior,
)
from .native_stripe_face import _same_line
from .native_stripe_width import _extent, _joint_line, _width
from .template_frame_width import NativeCompartmentWidthEvidence


@dataclass(frozen=True, slots=True)
class ShortEndDomain:
    source_id: str
    lane_id: str
    shape: tuple[int, int]
    axis: BoundaryAxis
    direction: int
    count: int
    high: bool
    opposite_edge: ObservationId
    longitudinal: FiniteInterval
    transverse: FiniteInterval
    compartments: tuple[FiniteInterval, ...]
    walls: tuple[tuple[int, int], ...]
    width_positions: tuple[FiniteInterval, ...]
    width: NativeCompartmentWidthEvidence

    @property
    def missing_role(self):
        return 2*self.count-1 if self.high == (self.direction > 0) else 0

    def __post_init__(self):
        n, h = self.shape
        if (self.direction not in (-1, 1) or self.count < 5 or not self.opposite_edge
                or len(self.compartments) != self.count or len(self.walls) != self.count-1
                or self.compartments[-1 if self.high else 0] != self.longitudinal
                or any(a.maximum >= b.minimum for a, b in zip(self.compartments, self.compartments[1:]))
                or (self.width.source_id, self.width.lane_id) != (self.source_id, self.lane_id)
                or len(self.width_positions) != 4 or len(self.width.pairs) != 2
                or any(a.maximum >= b.minimum for a, b in zip(self.width_positions, self.width_positions[1:]))
                or not -.5 <= self.longitudinal.minimum < self.longitudinal.maximum <= n-.5
                or (self.longitudinal.maximum != n-.5 if self.high else self.longitudinal.minimum != -.5)
                or not -.5 <= self.transverse.minimum < self.transverse.maximum <= h-.5
                or any(p.width_px.minimum != b.minimum-a.maximum or p.width_px.maximum > b.maximum-a.minimum
                       for p, a, b in zip(self.width.pairs, self.width_positions[::2], self.width_positions[1::2], strict=True))):
            raise ValueError("short end lost its independent full exposures or actual scan domain")


@dataclass(frozen=True, slots=True)
class ShortEndRead:
    contacts: tuple[tuple[tuple[int, int, FiniteInterval], ...], ...]
    exterior: PartitionExteriorRead
    domain: ShortEndDomain | None

    def __post_init__(self):
        observed = self.exterior.observation
        if (len(self.contacts) != 5 or any(not c for c in self.contacts)
                or (observed is None) != (self.domain is None)
                or observed is not None and (
                    self.domain.transverse != observed.protected_normal_interval_px
                    or self.domain.longitudinal != observed.plan.protected_trace_interval_px
                    or self.domain.width_positions != tuple(_extent(c) for c in self.contacts[1:]))):
            raise ValueError("short end lost a signed wall or its two original scan prefixes")


def measure_short_end(source, shape, query, template, partition, anchors, plans, edges, registered, radius, work,
                      scratch, replay, spans):
    """Use both outermost complete interior photos. Never use the incomplete photo to set W."""
    count = template.count
    if (count < 5 or partition.unassigned or len(anchors) != count-1
            or any(not p.witness_indices for p in partition.compartments)):
        return None
    parts = partition.compartments
    short = [i for i, p in enumerate(parts) if p.source_normal_extent_px.width < template.frame_width_px.minimum]
    if short not in ([0], [count-1]):
        return None
    high = short[0] != 0
    # Physical order throughout, including reverse template directions.
    end = (count-1, False) if high else (1, True)
    keys = (end, (1, False), (2, True), (count-2, False), (count-1, True))
    table = {(i, after): c for i, after, c in plans}
    if not all(key in table for key in keys):
        return None
    contacts = tuple(table[key] for key in keys)
    n = len(query.trace_positions_px)
    ref = (shape[1]-1)*.5
    if (len(contacts[0]) != n or any(not c[0][0]+radius+.5 < ref < c[-1][0]-radius-.5 for c in contacts[1:])):
        return None
    span = parts[short[0]].source_normal_extent_px
    guard = SPEC.transition_gap_px(query.trace_axis_scale_px_per_mm.maximum)
    exterior = exact_exterior_columns(anchors, span, shape, guard)
    if exterior is None:
        return None
    # All pixels of every stripe, not the centers alone, must admit one line.
    vertices = sum(len(e.physical_line_region.vertices) for e in edges if e.physical_line_region is not None)
    visits = 8192 + 128*n*(vertices+(4*n+1)*len(edges)) + 4*512*n*(4*n+1)
    if not work.reserve(Stage.MATERIAL_FACE_PLAN, visits, scratch + 8192 + 1024*(n+vertices)):
        return None
    matches = [e for e in edges if e.polarity == (1 if high else -1) and e.physical_line_region is not None
               and _same_line(e.physical_line_region, contacts[0], radius)]
    if len(matches) != 1 or not all(_joint_line({0: c}, ref, radius) for c in contacts[1:]):
        return None
    edge, = matches
    if (edge.trace_coordinates_px != query.trace_positions_px or len(edge.transition_ids) != n
            or any(key not in registered or registered[key].polarity != edge.polarity
                   or registered[key].trace_coordinate_px != t
                   or not interval.contains(registered[key].canonical_coordinate_px)
                   for key, (t, _, interval) in zip(edge.transition_ids, contacts[0], strict=True))):
        return None
    positions = tuple(_extent(c) for c in contacts[1:])
    ids = tuple(ObservationId(f"{query.query_id}:stock-front:{i}:{int(after)}") for i, after in keys[1:])
    width = _width(ids[:2], ids[2:], positions, query, template, work.source_id)
    if width is None:
        return None
    first, past = exterior.source_trace_interval
    keep = 16384 + 16*(past-first) + 512*sum(map(len, contacts))
    if not work.reserve(Stage.INTERIOR_SCENE_READ, exterior.value_visit_bound,
                        scratch + keep + exterior.temporary_byte_bound, retain=keep):
        return None
    if source is None:
        if replay is None or replay.exterior.plan != exterior:
            raise ValueError("missing short-end scan columns")
        prior = replay.exterior.observation
        observed = None if prior is None else replay_partition_exterior(exterior, prior.original_prefix_lengths_hex)
    else:
        observed = observe_partition_exterior(source.transpose(1, 0, 2), exterior)
    read = PartitionExteriorRead(short[0]+1, end[0], exterior, observed)
    domain = None if observed is None else ShortEndDomain(work.source_id, query.lane_id, shape, query.boundary_axis,
        template.direction, count, high, edge.observation_id, span, observed.protected_normal_interval_px,
        tuple(p.source_normal_extent_px for p in parts), spans, positions, width)
    return ShortEndRead(contacts, read, domain)
