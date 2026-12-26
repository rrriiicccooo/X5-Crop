"""Check every recorded position against the two independently measured interior photos."""

from dataclasses import dataclass
import math

from ...domain import Box, FiniteInterval, ObservationId
from .model import (
    BoundaryAxis, BoundaryEvidenceState, MINIMUM_INDEPENDENT_SUPPORT_REGIONS,
    PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC, independent_spatial_support_count,
)
from .native_guarded_lattice_scene import _anchor_positions, _angular_envelope, _role_transfer, project_cell_box
from .native_partition_anchor import _reference_range
from .native_projected_width import beyond_neighbor
from .native_projected_wall import WallScene, refute_wall_scene
from .observation_types import BoundaryEdgeMeasurementBasis as Basis
from .template_model import ContactRelation, SequenceBindingUse


@dataclass(frozen=True, slots=True)
class InteriorPairConflict:
    role_index: int
    direction: int
    anchor_ids: tuple[ObservationId, ...]
    measured_id: ObservationId
    contact: FiniteInterval
    projected: FiniteInterval
    guard_px: int
    opposite_anchor: ObservationId | None = None

    def __post_init__(self):
        if (self.role_index < 2 or self.direction not in (-1, 1) or self.guard_px <= 0 or not self.anchor_ids
                or tuple(sorted(set(self.anchor_ids), key=str)) != self.anchor_ids
                or not self.measured_id or self.measured_id in self.anchor_ids
                or self.opposite_anchor is not None and self.opposite_anchor not in self.anchor_ids
                or not _inside_photo(self.role_index, self.direction, self.projected, self.contact, self.guard_px)):
            raise ValueError("a phase must cut into the independently measured interior photo")


def _inside_photo(index, direction, model, contact, guard):
    increasing = bool(index % 2) == (direction > 0)
    if increasing:
        return model.maximum+guard+1e-7 < contact.minimum
    return model.minimum-guard-1e-7 > contact.maximum


def _registered(fits, raw, edges, reference, *, isolated_role=None, position_roles=None, aggregates=None):
    plans = []
    slope = math.tan(math.radians(SPEC.maximum_measurable_line_angle_degrees))
    for version, fit in enumerate(fits):
        group = []
        for index, binding in enumerate(fit.role_bindings):
            if binding is None:
                continue
            edge = edges.get(binding.observation_id)
            # Refinements of other photos cannot supply a position for a
            # single measured anchor. Still include their full angular veto.
            angular_only = (isolated_role is not None and index//2 != isolated_role//2
                            and binding.use == SequenceBindingUse.LOCAL_REFINEMENT)
            regional = None if not aggregates else aggregates.get(binding.observation_id)
            if (edge is None or edge.measurement_basis not in (
                        Basis.DIRECT_TRACE, Basis.DIRECT_WITH_AGGREGATE, Basis.CROSS_HEIGHT_AGGREGATE)
                    or edge.reference_trace_px != reference or edge.physical_line_region is None
                    or edge.physical_line_region.reference_trace_px != reference
                    or edge.full_direction_interval_degrees is None or not edge.transition_ids
                    or not angular_only and (edge.sequence_connection_constraint is not None
                        or not regional and (edge.measurement_basis == Basis.CROSS_HEIGHT_AGGREGATE
                                             or any(k not in raw for k in edge.transition_ids)))):
                return None
            # Keep every binding validation and angular veto. A transverse
            # projection consumes positions of its own persistent role only.
            needed = position_roles is None or index in position_roles[version]
            originals = _anchor_positions(edge, binding, raw, include_positions=needed)
            if originals is None:
                return None
            locations, tangent = originals
            if needed and regional:
                locations.extend(regional)
            positions, slopes = zip(*edge.physical_line_region.vertices, strict=True)
            if needed:
                locations.append((reference, FiniteInterval(min(positions), max(positions))))
                if edge.position_protection_interval_px is not None:
                    locations.append((reference, edge.position_protection_interval_px))
            offset_lo = offset_hi = 0.
            line = binding.line_evidence
            if line is not None:
                if (line.reference_trace_px != reference
                        or not angular_only and line.sequence_connection_constraint is not None
                        or line.physical_line_region != edge.physical_line_region
                        or line.observation_id != edge.observation_id):
                    return None
                offset_lo = min(0., line.physical_position_offset_px.minimum)
                offset_hi = max(0., line.physical_position_offset_px.maximum)
                angle = max(abs(line.fit_direction_interval_degrees.minimum),
                            abs(line.fit_direction_interval_degrees.maximum))
                if angle >= 90:
                    return None
                tangent = max(tangent, math.tan(math.radians(angle)))
            slope = max(slope, tangent, *map(abs, slopes))
            if not angular_only:
                group.append((index, locations, offset_lo, offset_hi))
        if not group or not any(fit.role_bindings[k].use == SequenceBindingUse.PHASE_ANCHOR for k, *_ in group):
            return None
        plans.append(group)
    return plans, slope


def _project(index, fits, plans, reference, width, slope, transverse):
    # The target's recorded intervals and every original anchor projection
    # are alternatives. Do not propagate another role's inferred model as
    # a new observation (it already contains a correlated width and pitch).
    options = []
    for fit, group in zip(fits, plans, strict=True):
        options.append((reference, fit.model_full_role_intervals_px[index]))
        for anchor, locations, lo, hi in group:
            delta = _role_transfer(fit, anchor, index, width)
            options.extend((trace, FiniteInterval(span.minimum+delta.minimum+lo, span.maximum+delta.maximum+hi))
                           for trace, span in locations)
    # All contacts bracket the same midline. Enclose the two central
    # pixel footprints for an even raster, the central pixel otherwise.
    return project_cell_box(_angular_envelope(options, slope), slope,
                            Box((transverse-1)//2, 0, transverse//2+1, 1))


def _opposite_limit(divider, fits, edges, index, width):
    """One persistent full-height anchor cannot move past the physical width of its photo."""
    other = index ^ 1
    binding = fits[0].role_bindings[other]
    if (binding is None or binding.use != SequenceBindingUse.PHASE_ANCHOR
            or any(f.adjacency_relations or f.role_bindings[other] != binding for f in fits)):
        return None
    edge = edges[binding.observation_id]
    traces = tuple(t for t, _ in divider.roles.compartments[0].original_trace_bounds)
    if (edge.measurement_basis != Basis.DIRECT_TRACE or edge.trace_coordinates_px != traces
            or max(abs(edge.full_direction_interval_degrees.minimum), abs(edge.full_direction_interval_degrees.maximum))
               > SPEC.maximum_measurable_line_angle_degrees):
        return None
    bounds = _reference_range(divider.roles, edge, fits, other)
    if bounds is None:
        return None
    # Test the largest possible width, regardless of the predicted position
    # of the other edge. The recorded binding must still hold at every stage.
    reach = width.maximum/math.cos(math.radians(SPEC.maximum_measurable_line_angle_degrees))
    return binding.observation_id, FiniteInterval(bounds.minimum-reach, bounds.maximum+reach)


@dataclass(frozen=True, slots=True)
class InteriorGapConflict:
    relation_ordinal: int
    shared_id: ObservationId
    contact_id: ObservationId
    high: bool
    outer_id: ObservationId
    inner_id: ObservationId
    outer: FiniteInterval
    inner: FiniteInterval
    shared: FiniteInterval
    guard_px: int

    def __post_init__(self):
        low, high = (self.inner, self.outer) if self.high else (self.outer, self.inner)
        if (self.relation_ordinal < 1 or len({self.contact_id, self.shared_id, self.outer_id, self.inner_id}) != 4
                or self.guard_px <= 0 or low.maximum + 2*self.guard_px >= high.minimum
                or not _misses_opposite(self.high, self.shared, self.outer, self.guard_px)):
            raise ValueError("a shared edge cannot coincide with two separated material contacts")


def _misses_opposite(high, shared, outer, guard):
    if high:
        return shared.maximum + guard + 1e-7 < outer.minimum
    return shared.minimum - guard - 1e-7 > outer.maximum


def _shared_gap(divider, pair, fits, edges, guard):
    n = len(divider.roles.compartments)
    for reading in pair.opposite_rims:
        face = reading.face
        if face is None:
            continue
        ordinal = pair.first_ordinal+(1 if face.high else -1)
        relation = ordinal if divider.direction > 0 else n-ordinal
        if len(fits[0].adjacency_relations) < relation:
            continue
        contact = fits[0].adjacency_relations[relation-1]
        if not isinstance(contact, ContactRelation):
            continue
        key = contact.shared_edge_observation_id
        edge = edges.get(key)
        if (edge is None or edge.measurement_basis != Basis.DIRECT_TRACE
                or any(len(f.adjacency_relations) < relation or f.adjacency_relations[relation-1] != contact
                       for f in fits)):
            continue
        indices = 2*relation-1, 2*relation
        if any(b is None or b.observation_id != key or b.use != SequenceBindingUse.PHASE_ANCHOR
               for f in fits for i in indices for b in (f.role_bindings[i],)):
            continue
        intervals = tuple(_reference_range(divider.roles, edge, fits, i) for i in indices)
        if None in intervals:
            continue
        shared = FiniteInterval(min(s.minimum for s in intervals), max(s.maximum for s in intervals))
        k = -1 if face.high else 0
        if (_misses_opposite(face.high, shared, face.position, guard)
                and _misses_opposite(face.high, pair.fronts[k].position, face.position, 2*guard)):
            return InteriorGapConflict(relation, key, contact.contact_observation_id, face.high, face.observation_id,
                pair.evidence.separator_material_ids[k], face.position, pair.fronts[k].position, shared, guard)
    return None


def pair_scratch(divider):
    n = len(divider.roles.compartments)
    traces = len(divider.roles.compartments[0].original_trace_bounds)
    return 32768 + 1024*(traces+32)*4*n


def _possible(fits, index, contact, guard, direction, reach):
    # A full projection contains each variant's own model interval.
    # A width check contains every recorded location of the persistent
    # opposite anchor. Filter only when both proofs are already impossible.
    if all(_inside_photo(index, direction, f.model_full_role_intervals_px[index], contact, guard)
           for f in fits):
        return True
    other = index ^ 1
    for fit in fits:
        binding = fit.role_bindings[other]
        if fit.adjacency_relations or binding is None or binding.use != SequenceBindingUse.PHASE_ANCHOR:
            return False
        span = fit.model_full_role_intervals_px[other]
        if not _inside_photo(index, direction, FiniteInterval(span.minimum-reach, span.maximum+reach), contact, guard):
            return False
    return True


def _registration_sites(anchors, edges):
    if not anchors or any(b.observation_id not in edges for b in anchors):
        return 0
    return sum(24+len(edges[b.observation_id].transition_ids)
                +(len(edges[b.observation_id].physical_line_region.vertices)
                  if edges[b.observation_id].physical_line_region is not None else 0)
                +(len(b.line_evidence.effective_physical_line_region.vertices)
                  if b.line_evidence is not None and b.line_evidence.effective_physical_line_region is not None else 0)
                for b in anchors)


@dataclass(frozen=True, slots=True)
class TransverseCellConflict:
    role_index: int
    direction: int
    observation_id: ObservationId
    scene_id: ObservationId
    cell: Box
    projection: FiniteInterval
    maximum_span_px: float
    guard_px: int
    wall_scene: WallScene | None = None
    forcing_traces: tuple[int, ...] = ()

    def __post_init__(self):
        if (self.role_index < 0 or self.direction not in (-1, 1) or not self.observation_id
                or not self.scene_id or self.scene_id == self.observation_id or not self.cell.valid()
                or self.wall_scene is not None and (self.wall_scene.cell != self.cell
                    or self.wall_scene.scene_parent_id != self.scene_id)
                or self.forcing_traces and (self.wall_scene is None or self.wall_scene.trace not in self.forcing_traces
                    or len(self.forcing_traces) < MINIMUM_INDEPENDENT_SUPPORT_REGIONS
                    or self.forcing_traces != tuple(sorted(set(self.forcing_traces))))
                or not math.isfinite(self.maximum_span_px) or self.maximum_span_px <= 0 or self.guard_px <= 0
                or not _misses_cell(self.role_index, self.direction, self.cell, self.projection,
                                    self.maximum_span_px, self.guard_px)):
            raise ValueError("recorded photo edge can still cover the measured scene cell")


@dataclass(frozen=True, slots=True)
class InteriorProfileConflict:
    """The registered layout misses the same inward face of both measured controls."""
    role_index: int
    observation_id: ObservationId
    end: bool
    measured: tuple[FiniteInterval, FiniteInterval]
    projected: tuple[FiniteInterval, FiniteInterval]
    guard_px: int

    def __post_init__(self):
        if (self.role_index < 0 or 2 <= self.role_index < 6 or not self.observation_id
                or type(self.end) is not bool or self.guard_px <= 0
                or len(self.measured) != 2 or len(self.projected) != 2
                or self.measured[0].maximum >= self.measured[1].minimum
                or not _misses_profiles(self.end, self.measured, self.projected, self.guard_px)):
            raise ValueError("a control photo still fits its registered layout")


def _misses_profiles(end, measured, projected, guard):
    # Only the inward, witnessed side of each interval is a counterexample.
    # A long run's far limit never proves an unseen boundary.
    return all((model.maximum + 2*guard + 1e-7 < read.minimum if end
                else model.minimum - 2*guard - 1e-7 > read.maximum)
               for read, model in zip(measured, projected, strict=True))


def _profile_layout_conflict(order, divider, fits, edges, guard, limit):
    size = order.size
    if size is None or not size.complete:
        return None, 0
    count = len(divider.roles.compartments)
    work = 64*count*len(fits)
    if work > limit:
        return None, 0
    evidence = size.width.evidence
    if (evidence.source_id != divider.source_id or evidence.lane_id != divider.lane_id
            or any(f.adjacency_relations or any(f.role_bindings[2:6]) for f in fits)):
        return None, work
    # Every model survives in the full envelope. A single model capable
    # of covering either face vetoes that direction before registration.
    sides = []
    for end in (False, True):
        measured = size.width.positions[int(end)::2]
        if (measured[0].maximum < measured[1].minimum
                and all(_misses_profiles(end, measured, f.model_full_role_intervals_px[2+int(end):6:2], guard)
                        for f in fits)):
            sides.append(end)
    if not sides:
        return None, work
    # Test a sparse nominal layout only. The two controls have no assigned
    # coordinates in any variant. At least one original anchor must persist.
    fixed = next(((i, b.observation_id) for i, b in enumerate(fits[0].role_bindings)
                  if b and all((row := f.role_bindings[i]) is not None
                      and row.use == SequenceBindingUse.PHASE_ANCHOR
                      and row.observation_id == b.observation_id for f in fits)), None)
    if fixed is None:
        return None, work
    anchors = tuple(b for f in fits for b in f.role_bindings if b is not None)
    sites = _registration_sites(anchors, edges)
    charge = (256+384*len(sides))*sites
    if not sites or work+charge > limit or 32768+1536*sites > pair_scratch(divider):
        return None, work
    work += charge
    transverse = divider.source_shape[1]
    reference = (transverse-1)*.5
    registered = _registered(fits, divider.roles.positions_by_transition, edges, reference)
    if registered is None:
        return None, work
    plans, slope = registered
    widths = tuple(w for f in fits for w in (f.pitch_fit.frame_width_px, f.template.frame_width_px))
    width = FiniteInterval(min(w.minimum for w in widths), max(w.maximum for w in widths))
    pitch = max(max(f.pitch_fit.pitch_interval_px.maximum, f.template.pitch_px.maximum) for f in fits)
    # Include even the largest possible normal-to-scan expansion of the
    # entire strip, on BOTH sides of each all-anchor projection.
    pad = ((count-1)*pitch+width.maximum)*(math.hypot(1., slope)-1.)
    for end in sides:
        measured = size.width.positions[int(end)::2]
        projected = []
        for role in (2+int(end), 4+int(end)):
            span = _project(role, fits, plans, reference, width, slope, transverse)
            projected.append(FiniteInterval(span.minimum-pad, span.maximum+pad))
        if _misses_profiles(end, measured, projected, guard):
            return InteriorProfileConflict(*fixed, end, measured, tuple(projected), guard), work
    return None, work


def _misses_cell(index, direction, box, projection, maximum, guard):
    # A cell only proves that some scene lies in its footprint. Include
    # the whole pixel cell, both transition guards and the widest photo.
    high = bool(index % 2) == (direction > 0)
    lo = box.top-.5 - (0. if high else maximum) - 2*guard
    hi = box.bottom-.5 + (maximum if high else 0.) + 2*guard
    return projection.maximum + 1e-7 < lo or projection.minimum - 1e-7 > hi


def _single_wall_anchor(fits, candidates, extensions):
    if not extensions or sum(b is not None for b in fits[0].role_bindings) != 1:
        return None
    index = candidates[0][0]
    if (any(i != index for i, _, _ in candidates)
            or not any(any(r is site for site in extensions[index//2]) for _, _, r in candidates)
            or any(f.adjacency_relations or any(b and b.use != SequenceBindingUse.LOCAL_REFINEMENT
                for i, b in enumerate(f.role_bindings) if i != index) for f in fits)):
        return None
    return index


def _wall_witnesses(group, edge, roles):
    if (not group or edge is None or edge.measurement_basis != Basis.DIRECT_TRACE
            or len(edge.trace_coordinates_px) != len(edge.transition_ids)):
        return ()
    raw = roles.positions_by_transition
    if any(k not in raw or raw[k][0] != t for k, t in zip(
            edge.transition_ids, edge.trace_coordinates_px, strict=True)):
        return ()
    return tuple(r for r in group if r.verified and r.trace in edge.trace_coordinates_px)


def _original_envelope(edge, fits, index, raw):
    # These same unshifted peaks and model ranges occur in every successful
    # registration below. Offsets include zero and the final slope can only
    # grow. A single possible overlap is enough to skip the full rebuild.
    reference = edge.reference_trace_px
    def positions():
        yield reference, edge.full_position_interval_px
        for key in edge.transition_ids:
            if key in raw:
                yield raw[key]
        for fit in fits:
            yield reference, fit.model_full_role_intervals_px[index]
    slope = math.tan(math.radians(SPEC.maximum_measurable_line_angle_degrees))
    return _angular_envelope(positions(), slope), slope


def _may_miss_projected_cell(edge, fits, index, ray, raw, direction, reach, guard, *, prepared=None):
    bounds, slope = prepared if prepared is not None else _original_envelope(edge, fits, index, raw)
    projection = project_cell_box(bounds, slope, ray.cell)
    return _misses_cell(index, direction, ray.cell, projection, reach, guard)


def refute_transverse_cell(divider, fits, edges, guard, limit, *, measurements=()):
    conflict, work = _chain_conflict(divider, fits, edges, guard, limit, measurements)
    if conflict is not None:
        return conflict, work
    conflict, charge = refute_wall_scene(divider, fits, edges, guard, limit-work)
    return conflict, work+charge


def _chain_conflict(divider, fits, edges, guard, limit, measurements=()):
    """Use the independent ordered chains only against a persistent measured edge."""
    optical = divider.connected_optical
    if not fits or guard <= 0:
        return None, 0
    taper = getattr(optical, 'tapered_stock', None)
    profile = getattr(optical, 'profile_stock', None)
    projected = getattr(optical, 'projected_end_chains', ())
    interior = getattr(optical, 'interior_order', None)
    chains = (taper.chains if taper is not None
              else interior.chains if interior is not None
              else profile.chains if profile is not None
              else optical.sustained_stock.chains if optical.transverse_shoulders and optical.sustained_stock
              else projected if projected
              else optical.interleaved_chains)
    if not chains:
        return None, 0
    count = len(divider.roles.compartments)
    direction = divider.direction
    extensions = () if taper is None else taper.wall_scenes
    work = (768 if profile is not None else 512 if taper is not None or interior is not None else 256)*count*len(fits)
    if extensions:
        work += 256*count*len(fits)+64*sum(len(edges[b.observation_id].transition_ids)
            for i, b in enumerate(fits[0].role_bindings) if b and i//2 < len(extensions)
            and extensions[i//2] and b.observation_id in edges)
    if work > limit:
        return None, 0
    if (direction != divider.roles.direction or extensions and (direction != 1 or len(extensions) != count)
            or len(chains) != 2 or any(len(row) != count-int(interior is not None) for row in chains)
            or interior is not None and (interior.plan.ordinal != divider.roles.reserved_interior
                                         or not interior.plan.applies_to(fits))
            or any(f.template.direction != direction or f.template.count != count for f in fits)):
        return None, work
    if interior is not None:
        from .native_interior_order import refute_observed_wall
        conflict, charge = refute_observed_wall(interior, divider.roles, fits, edges, guard, limit-work,
                                                divider.source_shape[0])
        work += charge
        if conflict is not None:
            return conflict, work
    width = max(max(f.template.frame_width_px.maximum, f.pitch_fit.frame_width_px.maximum) for f in fits)
    reach = width/math.cos(math.radians(SPEC.maximum_measurable_line_angle_degrees))
    texture = getattr(optical, 'paired_texture', None) if projected and chains is projected else None
    measured = getattr(texture, 'projected_width', None)
    scene = getattr(texture, 'connected_scene', None)
    ends = {}
    if (direction == 1 and measured is not None and measured.evidence is not None
            and measured.evidence.source_id == divider.source_id and measured.evidence.lane_id == divider.lane_id):
        for high, group in enumerate(measured.terminal_sites):
            if not group:
                continue
            index = 2*count-2 if high else 1
            if not fits[0].role_bindings[index]:
                continue
            charge = 64*(count+len(group)*(1+len(fits)))
            if work+charge > limit:
                return None, work
            work += charge
            face = next((f for f in measured.faces if f.ordinal == (count-1 if high else 2)), None)
            if face is not None:
                ends[index] = (face, tuple(texture.confirmed[i] for i in group))
    candidates = []
    for index, binding in enumerate(fits[0].role_bindings):
        if binding is None or any(f.role_bindings[index] is None
                or f.role_bindings[index].use != SequenceBindingUse.PHASE_ANCHOR
                or f.role_bindings[index].observation_id != binding.observation_id for f in fits):
            continue
        ordinal = index//2 if direction > 0 else count-1-index//2
        if interior is not None and ordinal+1 == interior.plan.ordinal:
            continue
        site = ordinal-int(interior is not None and ordinal+1 > interior.plan.ordinal)
        extra = () if taper is None else taper.flanks[ordinal]
        if interior is not None:
            # Each direction must supply a complete pair. If either cell
            # already fits one model interval, avoid registering this pair.
            for order in (interior.chains, interior.reverse):
                if all(_misses_cell(index, direction, row[site].cell, f.model_full_role_intervals_px[index],
                                    reach, guard) for row in order for f in fits):
                    candidates.extend((index, binding.observation_id, row[site]) for row in order)
            continue
        if profile is not None:
            if 0 < ordinal < count-1:
                extra += tuple(f.origin for f in profile.fronts[ordinal])
            extra += tuple(row[ordinal] for row in profile.reverse_chains)
        if extensions:
            extra += _wall_witnesses(extensions[ordinal], edges.get(binding.observation_id), divider.roles)
        if index in ends:
            extra += ends[index][1]
        if scene is not None and direction == 1 and index == (2*count-1 if scene.high else 0):
            charge = 64*len(scene.sites)*(1+len(fits))
            if work+charge > limit:
                return None, work
            work += charge
            extra += scene.sites
        prepared = None
        for ray in (chains[0][site], chains[1][site], *extra):
            if all(_misses_cell(index, direction, ray.cell, f.model_full_role_intervals_px[index],
                                reach, guard) for f in fits):
                if projected:
                    edge = edges.get(binding.observation_id)
                    if edge is None:
                        continue
                    charge = 64*(1+len(edge.transition_ids)+len(fits)) if prepared is None else 64
                    if work+charge > limit:
                        return None, work
                    work += charge
                    raw = divider.roles.positions_by_transition
                    if prepared is None:
                        prepared = _original_envelope(edge, fits, index, raw)
                    if not _may_miss_projected_cell(edge, fits, index, ray, raw, direction, reach, guard,
                                                    prepared=prepared):
                        continue
                candidates.append((index, binding.observation_id, ray))
    if not candidates:
        if interior is not None:
            conflict, charge = _profile_layout_conflict(interior, divider, fits, edges, guard, limit-work)
            return conflict, work+charge
        return None, work
    anchors = tuple(b for f in fits for b in f.role_bindings if b is not None)
    sites = _registration_sites(anchors, edges)
    if not sites:
        return None, work
    # Register and enclose each anchor once, even when several original
    # cells challenge the same role. Project the entire envelope at each cell.
    roles = frozenset(i for i, _, _ in candidates)
    # An unchanged binding has identical native positions and offsets.
    # Each version still contributes its own model interval and slope.
    needed = (roles, *(frozenset(i for i in roles if f.role_bindings[i] != fits[0].role_bindings[i])
                       for f in fits[1:]))
    located = _registration_sites(tuple(f.role_bindings[i] for f, group in zip(fits, needed, strict=True)
                                        for i in group), edges)
    # Unchanged anchors keep only an empty position list and their model
    # row. The angular check visits every original vertex one edge at a time.
    live = sites if interior is None else (located+2*len(anchors)
        + max(_registration_sites((b,), edges) for b in anchors))
    if 32768+512*live > pair_scratch(divider):
        return None, work
    cost = 32*(sites-located)+256*located+128*len(candidates)
    aggregates = {}
    if interior is not None and measurements:
        from .native_partition_anchor import _aggregate_positions
        regional = {b.observation_id for b in anchors
                    if edges[b.observation_id].measurement_basis == Basis.CROSS_HEIGHT_AGGREGATE}
        if regional:
            # One regional peak covers all contributing rays. The raw
            # interval is never assigned to the representative trace alone.
            traces = tuple(t for t, _ in divider.roles.compartments[0].original_trace_bounds)
            charge = (64*len(regional)*sum(len(m.cross_height_transitions)+len(m.query.trace_positions_px)
                                          for m in measurements)
                      + 256*len(anchors)*len(traces))
            if work+cost+charge > limit or 32768+512*(live+2*len(anchors)*len(traces)) > pair_scratch(divider):
                return None, work
            work += charge
            for key in regional:
                edge = edges[key]
                rows = _aggregate_positions(edge, measurements)
                if (not rows or tuple(t for t, _ in rows) != traces or edge.observation_id != key
                        or edge.native_broad_supports or edge.raw_evidence_group_id is not None
                        or edge.added_regional_tone_role is not None):
                    return None, work
                aggregates[key] = rows
    if work+cost > limit:
        return None, work
    work += cost
    reference = (divider.source_shape[1]-1)*.5
    isolated = _single_wall_anchor(fits, candidates, extensions)
    registered = _registered(fits, divider.roles.positions_by_transition, edges, reference,
                             isolated_role=isolated, position_roles=needed, aggregates=aggregates)
    if registered is None:
        return None, work
    plans, slope = registered
    reach = width * math.hypot(1., slope)
    locations = {i: [] for i, _, _ in candidates}
    for f, group in zip(fits, plans, strict=True):
        for i, positions, lo, hi in group:
            if i in locations:
                locations[i].append((reference, f.model_full_role_intervals_px[i]))
                locations[i].extend((t, FiniteInterval(span.minimum+lo, span.maximum+hi)) for t, span in positions)
    envelopes = {i: _angular_envelope(group, slope) for i, group in locations.items()}
    regional = {}
    interior_hits = set()
    for index, identity, ray in candidates:
        projection = project_cell_box(envelopes[index], slope, ray.cell)
        if _misses_cell(index, direction, ray.cell, projection, reach, guard):
            if interior is not None:
                # Both distinct orders from the same direction must fail.
                site = index//2-int(index//2+1 > interior.plan.ordinal)
                key = index, any(ray is row[site] for row in interior.chains)
                if key not in interior_hits:
                    interior_hits.add(key)
                    continue
            conflict = TransverseCellConflict(index, direction, identity, ray.scene_parent_id, ray.cell,
                                              projection, reach, guard)
            if index not in ends or not any(ray is r for r in ends[index][1]):
                return conflict, work
            regional.setdefault(index, []).append(conflict)
    for index, hits in regional.items():
        face, rays = ends[index]
        if (len(hits) >= MINIMUM_INDEPENDENT_SUPPORT_REGIONS
                and all(beyond_neighbor(index != 1, face, ray.cell, divider.source_shape[1],
                                        reach, slope, guard) for ray in rays)):
            return hits[0], work
    return None, work


@dataclass(frozen=True, slots=True)
class TransverseContactConflict:
    role_index: int
    observation_id: ObservationId
    contact_id: ObservationId
    original_extent: FiniteInterval
    contact_extent: FiniteInterval
    guard_px: int
    strip_wall_ordinal: int | None = None

    def __post_init__(self):
        first = 2 if self.strip_wall_ordinal is None else 1
        if (self.role_index < first or not self.observation_id or not self.contact_id
                or self.observation_id == self.contact_id or self.guard_px <= 0
                or not _disjoint(self.original_extent, self.contact_extent, self.guard_px)
                or self.strip_wall_ordinal is not None and (
                    type(self.strip_wall_ordinal) is not int or self.strip_wall_ordinal != (self.role_index+1)//2
                    or not _inward(self.role_index, self.original_extent, self.contact_extent, self.guard_px))):
            raise ValueError("a registered position can still coincide with its measured photo contact")


def _inward(index, original, contact, guard):
    return (original.maximum + 2*guard + 1e-7 < contact.minimum if index % 2
            else original.minimum - 2*guard - 1e-7 > contact.maximum)


def _disjoint(original, contact, guard):
    return (original.maximum + 2*guard + 1e-7 < contact.minimum
            or contact.maximum + 2*guard + 1e-7 < original.minimum)


def _extent(ranges):
    return FiniteInterval(min(r.minimum for r in ranges), max(r.maximum for r in ranges))


def refute_strip_departure(divider, fits, edges, guard, limit):
    optical = divider.connected_optical
    count = len(divider.roles.compartments)
    if (not fits or guard <= 0 or divider.direction != 1 or divider.roles.direction != 1
            or optical is None or optical.strip_departures is None or optical.paired_texture is None
            or len(optical.paired_texture.strip_chains) != 2):
        return None, 0
    cost = 64*(count+len(fits)+1)
    if cost > limit:
        return None, 0
    if (any(len(row) != count for row in optical.paired_texture.strip_chains)
            or any(f.template.direction != 1 or f.template.count != count or f.adjacency_relations for f in fits)):
        return None, cost
    # Each final comparison includes the first model and the measured
    # region at its reference. An overlap here already rules out a veto.
    contacts = []
    end = getattr(optical, 'strip_end', None)
    last = () if end is None or end.face is None else (end.face,)
    for face in optical.strip_departures.faces + last:
        i = face.role_index
        if i < 1 or i > 2*count-2+len(last) or fits[0].role_bindings[i] is None:
            continue
        line = face.contact.region
        charge = 32+8*len(line.vertices)
        if cost+charge > limit:
            return None, cost
        cost += charge
        if _inward(i, fits[0].model_full_role_intervals_px[i], line.project(line.reference_trace_px), guard):
            contacts.append((i, face.contact_id, face.contact))
    if not contacts:
        return None, cost
    conflict, charge = _check_contacts(divider, fits, edges, guard, limit-cost, contacts, strip=True)
    return conflict, cost+charge


def _contact_conflict(divider, fits, edges, guard, limit):
    pair = divider.connected_optical.interior_pair
    contacts = tuple((2*(pair.first_ordinal-1)+k, pair.evidence.separator_material_ids[k], c)
                     for k, c in enumerate(pair.transverse.contacts))
    return _check_contacts(divider, fits, edges, guard, limit, contacts, strip=False)


def _check_contacts(divider, fits, edges, guard, limit, contacts, *, strip):
    """Only a persistent original edge can contradict a signed physical face.

    Compare at the shared reference and on every actual ray. Each domain
    includes its original unsolved intervals as well as the complete region.
    No extrapolation of a two-ray observation is needed to rule out a match.
    """
    count = len(divider.roles.compartments)
    traces = tuple(t for t, _ in divider.roles.compartments[0].original_trace_bounds)
    reference = (divider.source_shape[1]-1)*.5
    raw = divider.roles.positions_by_transition
    work = (64*(len(traces)+len(contacts)+len(fits)) if strip else 128*(len(traces)+len(fits)*count))
    if work > limit:
        return None, 0
    if not contacts or guard <= 0:
        return None, work
    for role, contact_id, contact in contacts:
        index = role if divider.direction > 0 else 2*count-1-role
        first = fits[0].role_bindings[index]
        if first is None:
            continue
        key = first.observation_id
        edge = edges.get(key)
        if (edge is None or edge.measurement_basis != Basis.DIRECT_TRACE or edge.observation_id != key
                or edge.reference_trace_px != reference or contact.region.reference_trace_px != reference
                or edge.physical_line_region is None or edge.sequence_connection_constraint is not None
                or edge.physical_line_region.reference_trace_px != reference or not edge.transition_ids
                or len(edge.transition_ids) != len(edge.trace_coordinates_px)
                or len(edge.transition_ids) > len(traces) or len(contact.sites) != len(traces)):
            continue
        if strip and edge.evidence_state != BoundaryEvidenceState.SUPPORT:
            continue
        sites = len(edge.transition_ids)
        vertices = len(contact.region.vertices) + len(edge.physical_line_region.vertices)
        # Affine extrema occur at the outer pixel limits. Every trace
        # still contributes its own independent raw and contact interval.
        cost = 32*(16+len(fits)*(8+vertices)+4*len(traces)+3*vertices+12*sites)
        if work+cost > limit or 32768+512*(vertices+sites) > pair_scratch(divider):
            return None, work
        work += cost
        if strip:
            if index == 2*count-1:
                # Only the independently closed terminal has continuous
                # image paths all the way to the opposite stock contact.
                # Compare every peak, even outside these paths.
                end = divider.connected_optical.strip_end
                if end is None or end.face is None or end.face.contact_id != contact_id or end.face.contact != contact:
                    continue
                paths = set(end.through_traces).intersection(contact.three_channel_traces)
                supported = tuple(t for t in edge.trace_coordinates_px if t in paths)
                if 2*len(supported) <= sites:
                    continue
            else:
                supported = edge.trace_coordinates_px
                if not set(supported).issubset(contact.three_channel_traces):
                    continue
            if independent_spatial_support_count(traces, supported) < MINIMUM_INDEPENDENT_SUPPORT_REGIONS:
                continue
        bindings = tuple(f.role_bindings[index] for f in fits)
        if any(b is None or b.use != SequenceBindingUse.PHASE_ANCHOR or b.observation_id != key
               or b.line_evidence is None or b.line_evidence.observation_id != key
               or b.line_evidence.reference_trace_px != reference
               or b.line_evidence.sequence_connection_constraint is not None
               or b.line_evidence.physical_line_region != edge.physical_line_region
               or b.line_evidence.physical_position_offset_px != FiniteInterval.exact(0.)
               for b in bindings):
            continue
        rays = tuple(raw.get(t) for t in edge.transition_ids)
        by_trace = dict(zip(traces, contact.trace_intervals, strict=True))
        if (any(r is None or r[0] not in by_trace for r in rays)
                or tuple(r[0] for r in rays) != edge.trace_coordinates_px
                or len(set(edge.trace_coordinates_px)) != len(rays)):
            continue
        original = [edge.full_position_interval_px, edge.effective_full_position_interval_px,
                    edge.physical_line_region.project(reference)]
        if edge.position_protection_interval_px is not None:
            original.append(edge.position_protection_interval_px)
        original.extend(b.full_position_interval_px for b in bindings)
        original.extend(f.model_full_role_intervals_px[index] for f in fits)
        measured = [contact.region.project(reference)]
        for x in (min(edge.trace_coordinates_px)-.5, max(edge.trace_coordinates_px)+.5):
            original.append(edge.physical_line_region.project(x))
            measured.append(contact.region.project(x))
        for t, span in rays:
            original.append(span)
            measured.append(by_trace[t])
        actual, face = _extent(original), _extent(measured)
        if strip and not _inward(index, actual, face, guard):
            continue
        if _disjoint(actual, face, guard):
            return TransverseContactConflict(index, key, contact_id, actual, face, guard,
                                             (index+1)//2 if strip else None), work
    return None, work


def refute_interior_pair(divider, fits, edges, guard, limit):
    pair = divider.connected_optical.interior_pair
    count = len(divider.roles.compartments)
    direction = divider.direction
    if pair is None or pair.evidence is None or not fits:
        return None, 0
    work = 256*count*len(fits)
    if work > limit:
        return None, 0
    if any(f.template.direction != direction or f.template.count != count for f in fits):
        return None, work
    if pair.transverse is not None:
        conflict, charged = _contact_conflict(divider, fits, edges, guard, limit-work)
        return conflict, work+charged
    values = (*(r.width_px for r in pair.evidence.pairs), *(f.template.frame_width_px for f in fits),
              *(f.pitch_fit.frame_width_px for f in fits))
    width = FiniteInterval(min(w.minimum for w in values), max(w.maximum for w in values))
    reach = width.maximum/math.cos(math.radians(SPEC.maximum_measurable_line_angle_degrees))
    pending = []
    for k, face in enumerate(pair.fronts):
        role = 2*(pair.first_ordinal-1)+k
        index = role if direction > 0 else 2*count-1-role
        if _possible(fits, index, face.position, guard, direction, reach):
            pending.append((k, index, face))
    shared = bool(pair.opposite_rims and fits[0].adjacency_relations)
    if not pending and not shared:
        return None, work
    anchors = tuple(b for f in fits for b in f.role_bindings if b is not None)
    sites = _registration_sites(anchors, edges)
    if not sites:
        return None, work
    traces = len(divider.roles.compartments[0].original_trace_bounds)
    cost = 128*(sites+count*len(anchors)+(5 if shared else 1)*traces**2)
    if work+cost > limit or 32768+512*sites > pair_scratch(divider):
        return None, work
    work += cost
    transverse = divider.source_shape[1]
    reference = (transverse-1)*.5
    registered = _registered(fits, divider.roles.positions_by_transition, edges, reference)
    if registered is None:
        return None, work
    plans, slope = registered
    if shared:
        conflict = _shared_gap(divider, pair, fits, edges, guard)
        if conflict is not None:
            return conflict, work
    keys = tuple(sorted({b.observation_id for b in anchors}, key=str))
    for k, index, face in pending:
        envelope = _project(index, fits, plans, reference, width, slope, transverse)
        if _inside_photo(index, direction, envelope, face.position, guard):
            return InteriorPairConflict(index, direction, keys, pair.evidence.separator_material_ids[k],
                                        face.position, envelope, guard), work
        opposite = _opposite_limit(divider, fits, edges, index, width)
        if opposite is not None and _inside_photo(index, direction, opposite[1], face.position, guard):
            return InteriorPairConflict(index, direction, keys, pair.evidence.separator_material_ids[k],
                                        face.position, opposite[1], guard, opposite[0]), work
    return None, work


def covers_interior_pair(proof, divider, *, windows=None, field=None):
    """Keep the original source extents and all independent scene cells in the shared windows."""
    pair = divider.connected_optical.interior_pair
    outputs = (proof.common_outputs if windows is None else windows)[::divider.direction]
    if len(outputs) != len(divider.roles.compartments):
        return False
    shared = {}
    if divider.partition.unassigned:
        optical = divider.connected_optical
        if (pair.measured_transverse_rim is None or optical.bounded_scene_read is None
                or len(optical.bounded_scene_read.shared_wall_cells) != len(divider.partition.unassigned)):
            return False
        for pending, (_, wall) in zip(divider.partition.unassigned, optical.bounded_scene_read.shared_wall_cells,
                                      strict=True):
            if (not 1 <= wall < len(outputs) or pending.intersected_ordinals not in ((wall,), (wall+1,))
                    or not 0 <= pending.witness_index < len(divider.roles.original_witnesses)):
                return False
            box, _ = divider.roles.original_witnesses[pending.witness_index]
            first, past = optical.sustained_stock.cores[wall-1]
            if not (box.top < past and first < box.bottom):
                return False
            for index in (wall-1, wall):
                shared.setdefault(index, []).append(box)
    axis = int(divider.width_axis == BoundaryAxis.Y)
    for i, output in enumerate(outputs):
        polygon = output.required_source_footprint
        if polygon != output.requested_source_footprint:
            return False
        long, short = zip(*((p[axis], p[1-axis]) for p in polygon), strict=True)
        if len(polygon) != 4 or set(zip(long, short)) != {
                (x, y) for x in (min(long), max(long)) for y in (min(short), max(short))}:
            return False
        cells = (chain[i].cell for chain in divider.connected_optical.sustained_stock.chains)
        for box in (*cells, *shared.get(i, ())):
            if (box.top-.5 < min(long) or box.bottom-.5 > max(long)
                    or box.left-.5 < min(short) or box.right-.5 > max(short)):
                return False
            if field is not None:
                field.include(i+1, box)
        k = i-(pair.first_ordinal-1)
        for reading in pair.opposite_rims:
            face = reading.face
            if face is not None and (k == -1 and not face.high and max(long) < face.position.maximum
                                     or k == 2 and face.high and min(long) > face.position.minimum):
                return False
        if k in (0, 1) and (min(long) > pair.fronts[2*k].position.minimum
                            or max(long) < pair.fronts[2*k+1].position.maximum):
            return False
        if k in (0, 1) and pair.transverse is not None:
            for face in pair.transverse.contacts[2*k:2*k+2]:
                for t in (min(short), max(short)):
                    span = face.region.project(t)
                    if min(long) > span.minimum or max(long) < span.maximum:
                        return False
    return True
