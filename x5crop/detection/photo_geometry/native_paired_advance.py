"""Measure compensating changes in two adjacent advances, without binding a face."""

from dataclasses import dataclass

from ...domain import FiniteInterval, ObservationId


@dataclass(frozen=True, slots=True)
class PairedAdvance:
    """Conditional Grid limits. The aggregated read is a veto, never another anchor."""

    slot = 1
    entry_id: ObservationId
    aggregate_end_id: ObservationId
    band_ids: tuple[ObservationId, ...]
    face_ids: tuple[ObservationId, ...]
    positions: tuple[FiniteInterval, ...]
    first: FiniteInterval
    second: FiniteInterval
    difference: FiniteInterval
    traces: tuple[int, ...]
    reference: float

    def __post_init__(self):
        ids = (self.entry_id, self.aggregate_end_id, *self.band_ids, *self.face_ids)
        if (len(self.band_ids) != 4 or len(self.face_ids) != 4 or len(set(ids)) != len(ids)
                or not all(isinstance(k, ObservationId) for k in ids) or len(self.positions) != 4
                or any(x.width <= 0 for x in self.positions)
                or self.positions[1].maximum >= self.positions[2].minimum
                or self.first.minimum <= 0 or self.second.minimum <= 0 or self.difference.minimum <= 0
                or self.difference.minimum < self.second.minimum-self.first.maximum
                or self.difference.maximum > self.second.maximum-self.first.minimum
                or len(self.traces) < 3 or self.traces != tuple(sorted(set(self.traces)))
                or not self.traces[0] < self.reference < self.traces[-1]):
            raise ValueError("paired Grid advances lost a signed face or a common measurement")

    @property
    def shift(self):
        # The two displacements sum to zero. Only the unbound slot moves.
        return FiniteInterval(-self.difference.maximum/2, -self.difference.minimum/2)

    @property
    def width(self):
        _, start, end, _ = self.positions
        return FiniteInterval(end.minimum-start.maximum, end.maximum-start.minimum)

    def delta_bounds(self, bounds):
        # Reuse the two nominal delta columns, with equal and opposite
        # displacements. No other slot has a local displacement from this read.
        shift = self.shift
        return (*bounds[:3], (shift.minimum, shift.maximum), (-shift.maximum, -shift.minimum), *bounds[5:])

    def constraints(self, roles):
        # Role expressions all have one common source origin. Both the
        # representative solve and the full output projection consume these rows.
        yield from zip(roles[1:5], self.positions, strict=True)
        expr = type(roles[0])
        for a, b, interval in ((1, 2, self.first), (3, 4, self.second)):
            yield expr(roles[b].coefficients-roles[a].coefficients, 0.), interval
        row = roles[0].coefficients.copy()
        row[:] = 0.
        row[3:5] = 1.
        yield expr(row, 0.), FiniteInterval.exact(0.)

    def permits(self, positions, width, pitch):
        a, b, c, d, e = positions[:5]
        return (all(span.contains(point, epsilon=1e-7)
                    for span, point in zip(self.positions, positions[1:5], strict=True))
                and self.first.contains(c-b, epsilon=1e-7)
                and self.second.contains(e-d, epsilon=1e-7)
                and self.difference.contains((e-d)-(c-b), epsilon=1e-7)
                and abs(e-a-2*pitch) <= 1e-7 and abs(b-a-width) <= 1e-7 and abs(d-c-width) <= 1e-7)

    def admits_projection(self, rank, retained):
        return rank == 3 and {0, 4}.issubset(retained) and not {1, 2, 3}.intersection(retained)

    def matches(self, fit, relations, *, before_projection=False):
        from .template_model import SeparatorRelation, SequenceBindingUse
        roles = fit.role_bindings
        return (fit.template.direction == 1 and len(roles) >= 8 and len(relations)+1 == fit.template.count
                and all(isinstance(r, SeparatorRelation) and r.is_measured == (j >= 2)
                        for j, r in enumerate(relations))
                and not any(roles[2:4])
                and (roles[1] is None or before_projection and roles[1].observation_id == self.aggregate_end_id)
                and all(roles[i] is not None
                    and roles[i].use == SequenceBindingUse.PHASE_ANCHOR
                    and roles[i].observation_id == key for i, key in ((0, self.entry_id), (4, self.face_ids[3])))
                and roles[4].full_position_interval_px == self.positions[3]
                and not set(self.face_ids[:3]).intersection(fit.binding_observation_ids))


@dataclass(frozen=True, slots=True)
class ClosingAdvance:
    """A conditional displacement of one interior photo. The second gap may close."""
    slot: int
    band_ids: tuple[ObservationId, ...]
    face_ids: tuple[ObservationId, ...]
    positions: tuple[FiniteInterval, ...]
    traces: tuple[int, ...]
    ray_differences: tuple[FiniteInterval, ...]
    reference: float

    def __post_init__(self):
        ids = self.band_ids+self.face_ids
        if (self.slot < 2 or len(self.band_ids) != 3 or len(self.face_ids) != 4
                or not all(isinstance(k, ObservationId) for k in ids) or len(set(ids)) != len(ids)
                or len(self.positions) != 4 or any(p.width <= 0 for p in self.positions)
                or self.width.minimum <= 0 or self.second.minimum > 0 or self.second.maximum <= 0
                or self.first.minimum <= self.second.maximum or len(self.traces) < 3
                or self.traces != tuple(sorted(set(self.traces))) or not self.traces[0] < self.reference < self.traces[-1]
                or len(self.ray_differences) != len(self.traces) or any(d.minimum <= 0 for d in self.ray_differences)):
            raise ValueError("closing advance lost the wide wall, closing pair or common ray order")

    def _distance(self, index):
        a, b = self.positions[index:index+2]
        return FiniteInterval(b.minimum-a.maximum, b.maximum-a.minimum)

    @property
    def first(self):
        return self._distance(0)

    @property
    def width(self):
        return self._distance(1)

    @property
    def second(self):
        return self._distance(2)

    @property
    def shift(self):
        # Keep the entire marginal domain, including a possible negative
        # second gap. The common-ray comparison supplies order, never a vote.
        first, second = self.first, self.second
        difference = FiniteInterval(first.minimum-second.maximum, first.maximum-second.minimum)
        extent = _hull((difference, *self.ray_differences))
        return FiniteInterval(extent.minimum/2, extent.maximum/2)

    def delta_bounds(self, bounds):
        i = self.slot+2
        shift = self.shift
        return (*bounds[:i], (shift.minimum, shift.maximum), (-shift.maximum, -shift.minimum), *bounds[i+2:])

    def constraints(self, roles):
        i = 2*self.slot-1
        yield from zip(roles[i:i+4], self.positions, strict=True)
        row = roles[0].coefficients.copy()
        row[:] = 0.
        row[self.slot+2:self.slot+4] = 1.
        yield type(roles[0])(row, 0.), FiniteInterval.exact(0.)

    def permits(self, positions, width, pitch):
        i = 2*self.slot-1
        a, b, c, d = positions[i:i+4]
        return (all(span.contains(point, epsilon=1e-7)
                    for span, point in zip(self.positions, (a, b, c, d), strict=True))
                and abs(c-b-width) <= 1e-7 and abs(d-a+width-2*pitch) <= 1e-7
                and self.shift.contains(b-a+width-pitch, epsilon=1e-7))

    def admits_projection(self, rank, retained):
        i = 2*self.slot-1
        return rank == 3 and {i, i+2, i+3}.issubset(retained)

    def matches_relations(self, relations):
        from .template_model import SeparatorRelation
        return (len(relations) > self.slot and all(isinstance(r, SeparatorRelation)
                and r.relation_ordinal == j and (not r.is_measured or j not in (self.slot, self.slot+1))
                for j, r in enumerate(relations, 1)))

    def matches(self, fit, relations, *, before_projection=False):
        from .template_model import SequenceBindingUse
        i = 2*self.slot-1
        roles = fit.role_bindings
        if (fit.template.direction != 1 or self.slot+1 >= fit.template.count
                or not before_projection and (not self.matches_relations(relations)
                    or len(relations)+1 != fit.template.count)):
            return False
        for j, key in enumerate(self.face_ids):
            b = roles[i+j]
            if j == 1:
                # Local refinement keeps its own observations. Check its
                # actual result separately before consuming this limit.
                if b is not None and (before_projection or b.use != SequenceBindingUse.LOCAL_REFINEMENT):
                    return False
            elif (b is None or b.use != SequenceBindingUse.PHASE_ANCHOR or b.observation_id != key
                  or b.full_position_interval_px != self.positions[j]):
                return False
        return not before_projection or not any(
            b and b.observation_id in self.face_ids for b in (*roles[:i], *roles[i+4:]))

    def confirms_local_start(self, fit):
        from .template_model import SequenceBindingUse
        i = 2*self.slot
        b = fit.role_bindings[i]
        return (b is not None and b.observation_id == self.face_ids[1]
                and b.use == SequenceBindingUse.LOCAL_REFINEMENT
                and b.full_position_interval_px == self.positions[1]
                and all(j == i or other is None or other.observation_id != b.observation_id
                        for j, other in enumerate(fit.role_bindings)))


def measure_closing_advance(shape, query, gap, bands, edges, raw, work):
    """Reuse the identified donor immediately before the observed interruption."""
    from .model import BoundaryEvidenceState, BoundaryRole, SPATIAL_SUPPORT_REGION_COUNT, spatial_support_region_index
    from .native_compartment_work import NativeCompartmentStage as Stage
    from .native_divider_ordinal import _signed_stock_pair
    from .native_film_material import _strict_interior_windows
    from .observation_types import BoundaryEdgeMeasurementBasis as Edge, SeparatorBandMeasurementBasis as Band

    if gap.closing is None or gap.ordinal < 3:
        return None
    source = gap.closing.reference
    wall = gap.ordinal-2
    donor_id = source.band_ids[wall]
    if donor_id is None:
        return None
    traces = query.trace_positions_px
    units = 1+len(traces)+len(bands)+sum(len(b.transition_ids) for b in bands)
    if not work.reserve(Stage.STOCK_STRIP_PROFILE, 8192+256*units*(1+len(traces)),
                        16384+1024*units, retain=4096+256*len(traces)):
        return None
    lookup = {b.observation_id: b for b in bands}
    ids = (donor_id, *gap.band_ids)
    if len(ids) != 3 or any(k not in lookup for k in ids):
        return None
    donor, closing, aggregate = (lookup[k] for k in ids)
    if (aggregate.measurement_basis != Band.CROSS_HEIGHT_AGGREGATE
            or not _signed_stock_pair(donor, edges, raw, query)
            or any(b.evidence_state != BoundaryEvidenceState.SUPPORT
                   or b.material_support_region_count != SPATIAL_SUPPORT_REGION_COUNT
                   for b in (donor, closing, aggregate))):
        return None
    faces = tuple(k for b in (donor, closing) for k in (b.left_edge_observation_id, b.right_edge_observation_id))
    reference = (shape[1]-1)*.5
    if (len(set(faces)) != 4 or any(k not in edges for k in faces)
            or any(b.observation_id != donor_id and (b.left_edge_observation_id in faces[:2]
                or b.right_edge_observation_id in faces[:2]) for b in bands)
            or edges[faces[1]].qualified_anchor_roles != (BoundaryRole.START,)):
        return None
    # The two closing faces must already be anchors of the *same* member.
    # This read never dismisses a different pairing of either observation.
    for k, sign in zip(faces, (-1, 1, -1, 1), strict=True):
        e = edges[k]
        if (e.measurement_basis != Edge.DIRECT_TRACE or e.polarity != sign or e.reference_trace_px != reference
                or e.evidence_state != BoundaryEvidenceState.SUPPORT or e.raw_evidence_group_id is not None
                or e.sequence_connection_constraint is not None or e.physical_line_region is None
                or e.effective_full_position_interval_px != e.full_position_interval_px):
            return None
    if any(b.measurement_basis != Band.DIRECT_TRACE for b in (donor, closing)):
        return None
    pairs = tuple(_strict_interior_windows(shape, b, edges, raw, 0) for b in (donor, closing))
    windows = {t: (a, z) for t, a, z in source.windows[wall]}
    if (any(not rows or len(rows)*2 != len(b.transition_ids)
            or {k for a, z, *_ in rows for k in (a, z)} != set(b.transition_ids)
            for b, rows in zip((donor, closing), pairs, strict=True))
            or len({raw[k].query_id for b in (donor, closing, aggregate) for k in b.transition_ids}) != 1
            or any(t not in windows or not a <= windows[t][0] < windows[t][1] <= z
                   for _, _, t, a, z in pairs[0])):
        return None
    wide, narrow = (_gaps(rows, raw) for rows in pairs)
    compared = advance_difference(narrow, wide, reference)
    if (not compared or tuple(sorted(wide)) != traces or len(narrow) != len(pairs[1])
            or gap.closing.missing_trace not in narrow
            or len({spatial_support_region_index(traces, t) for t in compared[1]}) != SPATIAL_SUPPORT_REGION_COUNT):
        return None
    positions = tuple(edges[k].full_position_interval_px for k in faces)
    a, b, c, d = positions
    if (any(p.width <= 0 for p in positions) or b.maximum >= c.minimum or d.minimum > c.maximum
            or d.maximum <= c.minimum or b.minimum-a.maximum <= d.maximum-c.minimum):
        return None
    differences = tuple(FiniteInterval(wide[t].minimum-narrow[t].maximum, wide[t].maximum-narrow[t].minimum)
                        for t in compared[1])
    return ClosingAdvance(gap.ordinal-1, ids, faces, positions, compared[1], differences, reference)


def paired_grid_advance(divider, fit, relations):
    optical = None if divider is None else divider.connected_optical
    stock = getattr(optical, "tapered_stock", None)
    advance = None if stock is None else stock.paired_advance
    if (advance is None or fit.template.count != len(stock.scan.protection.intervals)
            or fit.template.direction != divider.roles.direction or divider.roles.optical_grid_limits
            or not advance.matches(fit, relations, before_projection=True)):
        return None
    return advance


def _hull(spans):
    return FiniteInterval(min(s.minimum for s in spans), max(s.maximum for s in spans))


def _gaps(rows, raw):
    by_trace = {}
    for left, right, t, *_ in rows:
        a, b = raw[left].physical_position_interval_px, raw[right].physical_position_interval_px
        if a.maximum >= b.minimum:
            return {}
        span = FiniteInterval(b.minimum-a.maximum, b.maximum-a.minimum)
        by_trace[t] = _hull((span, by_trace.get(t, span)))
    return by_trace


def advance_difference(first, second, reference):
    """Subtract on the same ray before taking the hull. No gap may change sign."""
    common = tuple(sorted(first.keys() & second.keys()))
    if (not common or not common[0] < reference < common[-1]
            or any(second[t].minimum <= first[t].maximum for t in common)):
        return None
    span = _hull(tuple(FiniteInterval(second[t].minimum-first[t].maximum,
                                     second[t].maximum-first[t].minimum) for t in common))
    return span, common


def measure_paired_advance(shape, query, stock, gap, walls, faces, terminals, scan, bands, edges, raw, work):
    """Require an entrance, a verified interrupted seam and the adjacent stock supplier."""
    from .model import SPATIAL_SUPPORT_REGION_COUNT, spatial_support_region_index
    from .native_aperture_raster import _material_bands
    from .native_compartment_work import NativeCompartmentStage as Stage
    from .native_divider_ordinal import _signed_stock_pair
    from .native_film_material import _strict_interior_windows
    from .native_tapered_faces import _isolated_pair
    from .native_tapered_stock import _registered_rays
    from .observation_types import SeparatorBandMeasurementBasis as Basis

    if (gap.ordinal != 1 or scan is None or scan.protection is None or not faces or not faces.confirmed
            or len(terminals) != 2 or terminals[0].high or not terminals[0].face
            or not terminals[0].face.photo_contact or not walls or not stock.normal_windows):
        return None
    traces = query.trace_positions_px
    units = (1+len(traces)+len(bands)+len(edges)+sum(len(b.transition_ids) for b in bands)
             + sum(len(e.transition_ids) for e in edges.values()) + sum(b-a for _, a, b in stock.normal_windows))
    if not work.reserve(Stage.STOCK_STRIP_PROFILE, 8192+256*units*(1+len(traces)),
                        16384+1024*units, retain=4096+128*len(traces)):
        return None
    supported = _material_bands(bands)
    partial = tuple(b for k in gap.band_ids for b in supported if b.observation_id == k)
    start, past = gap.cores[0]
    wall = walls[0]
    if (len(partial) != 2 or (partial[0].left_edge_observation_id, partial[0].right_edge_observation_id) != faces.direct_pair
            or start != wall.first or past-start != len(wall.material)
            or tuple(t for t, _, _ in stock.normal_windows) != traces
            or any(not start <= a < z <= past or not wall.material[a-start:z-start, t].all()
                   for t, a, z in stock.normal_windows)):
        return None
    adjacent = tuple(b for b in supported if b.left_edge_observation_id in edges
                     and b.right_edge_observation_id in edges
                     and edges[b.left_edge_observation_id].canonical_position_px < start
                     and edges[b.right_edge_observation_id].canonical_position_px >= past)
    adjacent = tuple(sorted(adjacent, key=lambda b: b.measurement_basis != Basis.DIRECT_TRACE))
    if (tuple(b.measurement_basis for b in adjacent) != (Basis.DIRECT_TRACE, Basis.CROSS_HEIGHT_AGGREGATE)
            or adjacent[0].left_edge_observation_id != stock.observation_id
            or not _signed_stock_pair(adjacent[0], edges, raw, query)
            or not _isolated_pair(bands, adjacent, edges, raw)):
        return None
    rows = _registered_rays(shape, query, adjacent, edges, raw, work)
    windows = {t: (a, z) for t, a, z in stock.normal_windows}
    if (not rows or any(not a <= windows[t][0] < windows[t][1] <= z for _, _, t, a, z in rows)
            or len({raw[k].query_id for b in (*partial, *adjacent) for k in b.transition_ids}) != 1):
        return None
    direct = (*faces.direct_pair, stock.observation_id, adjacent[0].right_edge_observation_id)
    reference = edges[direct[0]].reference_trace_px
    if (len(set(direct)) != 4 or any(edges[k].reference_trace_px != reference for k in direct)
            or terminals[0].face.photo_contact.line.reference_trace_px != reference):
        return None
    first = _gaps(tuple(r for b in partial for r in _strict_interior_windows(shape, b, edges, raw, 0)), raw)
    second = _gaps(rows, raw)
    diff = advance_difference(first, second, reference)
    if (diff is None or tuple(sorted(first)) != faces.traces or tuple(sorted(second)) != traces
            or len({spatial_support_region_index(traces, t) for t in diff[1]}) != SPATIAL_SUPPORT_REGION_COUNT):
        return None
    # Both readings must also admit the direct physical line family at
    # the common reference. A fit statistic alone cannot establish order.
    positions = tuple(edges[k].full_position_interval_px for k in direct)
    if positions[1].maximum >= positions[2].minimum:
        return None
    joint = tuple(edges[k].physical_line_region.project(reference) for k in direct)
    for i, rays in ((0, first), (2, second)):
        a, b = joint[i:i+2]
        extent = _hull(rays.values())
        if not extent.minimum <= b.minimum-a.maximum <= b.maximum-a.minimum <= extent.maximum:
            return None
    if (joint[3].minimum-joint[2].maximum-(joint[1].maximum-joint[0].minimum) < diff[0].minimum
            or joint[3].maximum-joint[2].minimum-(joint[1].minimum-joint[0].maximum) > diff[0].maximum):
        return None
    return PairedAdvance(terminals[0].face.photo_contact.line.observation_id, partial[1].left_edge_observation_id,
                         tuple(b.observation_id for b in (*partial, *adjacent)), direct, positions,
                         _hull(first.values()), _hull(second.values()), diff[0], diff[1], reference)
