"""Associate unchanged role observations with independently measured original scene ordinals."""

from dataclasses import dataclass
from functools import cached_property

from ...domain import Box, FiniteInterval, ObservationId
from .model import PHOTO_BOUNDARY_MEASUREMENT_SPEC, SPATIAL_SUPPORT_REGION_COUNT
from .native_guarded_scene_rays import (
    GuardedSceneRay, original_role_intervals, refute_same_trace_scene_role, refuted_same_trace_compartment_sites,
)
from .native_material_compartments import (
    NativeCompartmentRoleRefutation, NativeMaterialCompartment, refute_material_compartment_role,
)
from .native_overlap_partner import NativeOverlapPartnerExclusion
from .native_scan_end_model import ScanEndFaces
from .native_tapered_terminal import StockEndFace, TransverseEndLimit, exterior_conflict
from .native_paired_roles import (
    DividerScenePair, InteriorSceneSideRead, PairedScannerBoundary, divider_span_conflict, interior_width_conflict,
    registered_exterior_conflict,
)
from .native_terminal_content import (
    NativeSceneRoleRefutation, NativeTerminalContent, project_role_at_cell, raw_role_projection_regions,
    refute_terminal_role,
)
from .observation_types import BoundaryEdgeMeasurementBasis


def ordinal_role_check_work(role_count, trace_count):
    """Bound original and projected geometry checks for one phase record."""
    return role_count * (32 + 80 * trace_count)


def local_binding_partition(phase_input):
    """Only the measured phase source can veto a newly selected local role."""
    domain = None if phase_input is None else phase_input.source_domain
    roles = None if domain is None else domain.native_ordinal_roles
    if roles is None or phase_input.scale_px_per_mm is None:
        return None, None
    return roles, PHOTO_BOUNDARY_MEASUREMENT_SPEC.local_window_px(phase_input.scale_px_per_mm.maximum) // 2


def divider_scope_work(record_count, observation_count, observation_limit, role_count, trace_count, *, prior_members=0):
    # The original pass can be followed by one adjacency-constrained pass.
    following_records = observation_limit * max(6, role_count)
    # A short strip can also have a separately projected two-band hypothesis.
    # Recheck each terminal at most once, including original and projected variants.
    prior_records = 2 * prior_members
    # At most two retained fits per phase pass and one after an independent
    # width read. A local role may be tried in a separator and in its frame.
    selected = 2 * (2 + 2 + 1)
    scans = record_count + following_records + prior_records + selected
    visits = scans * ordinal_role_check_work(role_count, trace_count)
    visits += selected * (observation_count + role_count)
    temporary = 8192 + 128 * observation_count + 72 * max(record_count, following_records)
    return visits, temporary


@dataclass(frozen=True)
class NativeOrdinalRoleEvidence:
    direction: int
    compartments: tuple[NativeMaterialCompartment, ...]
    original_witnesses: tuple[tuple[Box, int], ...]
    original_scene_parents: tuple[ObservationId, ...]
    raw_position_records: tuple[tuple[ObservationId, int, FiniteInterval], ...]
    certified_material_edge_ids: tuple[ObservationId, ...] = ()
    terminal_content: NativeTerminalContent | None = None
    allow_scene_role_refutation: bool = True
    verified_terminal_scenes: tuple[tuple[int, Box, ObservationId], ...] = ()
    complete_optical_compartments: bool = False
    original_scene_rays: tuple[GuardedSceneRay, ...] = ()
    overlap_partner_exclusions: tuple[NativeOverlapPartnerExclusion, ...] = ()
    require_all_terminal_regions: bool = False
    paired_stock_faces: tuple[tuple[int, ObservationId, ObservationId, ObservationId], ...] = ()
    wide_stock_faces: tuple[tuple[int, ObservationId, ObservationId, ObservationId], ...] = ()
    single_scene_contact: tuple[ObservationId, bool] | None = None
    raster_local_roles: tuple[tuple[int, ObservationId], ...] = ()
    terminal_strip_spans: tuple[tuple[int, int], ...] = ()
    paired_scanner_boundaries: tuple[PairedScannerBoundary, ...] = ()
    paired_scene_parents: tuple[ObservationId, ...] = ()
    divider_scene_pairs: tuple[DividerScenePair, ...] = ()
    connected_scene_sides: tuple[InteriorSceneSideRead, ...] = ()
    scan_end_faces: ScanEndFaces | None = None
    reserved_prefix: bool = False
    profile_scene_faces: tuple[tuple[int, Box, ObservationId], ...] = ()
    partial_stock_ordinal: int | None = None
    tapered_face_order: tuple[int, ObservationId, ObservationId] | None = None
    stock_end_faces: tuple[StockEndFace, ...] = ()
    clear_wall_traces: tuple[tuple[int, int, FiniteInterval], ...] = ()
    reserved_interior: int | None = None
    transverse_end_limit: TransverseEndLimit | None = None

    def __post_init__(self):
        if self.transverse_end_limit is not None and (
                self.reserved_interior is None or not isinstance(self.transverse_end_limit, TransverseEndLimit)
                or any(self.positions_by_transition.get(p) != (t, x)
                       for p, t, x in self.transverse_end_limit.peaks)):
            raise ValueError("a transverse terminal veto must belong to its measured interior order")
        if self.reserved_interior is not None and (
                type(self.reserved_interior) is not int or self.direction != 1 or self.reserved_prefix
                or self.allow_scene_role_refutation or self.complete_optical_compartments
                or not 1 < self.reserved_interior < len(self.compartments)
                or any(c.ordinal != i or {self.original_witnesses[k][1] for k in c.witness_indices}
                       != (set() if i == self.reserved_interior else set(range(SPATIAL_SUPPORT_REGION_COUNT)))
                       for i, c in enumerate(self.compartments, 1))):
            raise ValueError("an interior slot needs its original position and no borrowed scene")
        if self.clear_wall_traces:
            keys = tuple((index, t) for index, t, _ in self.clear_wall_traces)
            if (self.direction != 1 or self.allow_scene_role_refutation or len(self.compartments) < 4
                    or keys != tuple(sorted(set(keys))) or keys[0][0] < 1
                    or keys[-1][0] >= 2*len(self.compartments)-1):
                raise ValueError("a clear trace requires an ordered interior material wall")
            original = tuple(dict(p.original_trace_bounds) for p in self.compartments)
            for index, t, span in self.clear_wall_traces:
                full = original[index//2].get(t)
                if (full is None or not full.minimum <= span.minimum < span.maximum <= full.maximum
                        or (span.minimum != full.minimum if index % 2 else span.maximum != full.maximum)):
                    raise ValueError("a local wall can only distinguish its own side on an original trace")
        if self.stock_end_faces and (self.tapered_face_order is None
                or len(set(r.high for r in self.stock_end_faces)) != len(self.stock_end_faces)):
            raise ValueError("each original scanner end requires the verified photo order")
        if self.tapered_face_order is not None:
            ordinal, left, right = self.tapered_face_order
            if (self.direction != 1 or self.allow_scene_role_refutation or self.partial_stock_ordinal is not None
                    or len(self.compartments) < 4 or not 1 <= ordinal < len(self.compartments)
                    or not isinstance(left, ObservationId) or not isinstance(right, ObservationId) or left == right):
                raise ValueError("a local veto requires two distinct measured faces of this seam")
        if self.partial_stock_ordinal is not None and (
                self.direction != 1 or self.allow_scene_role_refutation or self.scan_end_faces is not None
                or not 2 <= self.partial_stock_ordinal <= len(self.compartments)-2):
            raise ValueError("partial stock requires a measured divider on each side")
        if self.profile_scene_faces:
            indices = tuple(i for i, _, _ in self.profile_scene_faces)
            if (self.direction != 1 or self.allow_scene_role_refutation or len(self.compartments) < 4
                    or indices != tuple(sorted(set(indices))) or not 0 < indices[0] <= indices[-1] < 2*len(self.compartments)-1
                    or len({p for _, _, p in self.profile_scene_faces}) != len(indices)
                    or any(not b.valid() or not isinstance(p, ObservationId) for _, b, p in self.profile_scene_faces)):
                raise ValueError("each profile scene must face one inner divider with its own parent")
        if self.reserved_prefix and (self.direction != 1 or self.allow_scene_role_refutation
                or len(self.compartments) < 4 or self.compartments[0].witness_indices
                or any({self.original_witnesses[i][1] for i in part.witness_indices}
                       != set(range(SPATIAL_SUPPORT_REGION_COUNT)) for part in self.compartments[1:])):
            raise ValueError('an unobserved prefix cannot supply a scene or displace measured photos')
        if self.scan_end_faces is not None and (not self.connected_scene_sides or self.direction != 1
                or len(self.scan_end_faces.photo_start_ids) != len(self.compartments)):
            raise ValueError('scanner truncation requires complete positive photo scenes')
        if self.connected_scene_sides and (self.allow_scene_role_refutation or self.divider_scene_pairs
                or self.verified_terminal_scenes or self.complete_optical_compartments
                or len(self.compartments) < 3
                or tuple((s.ordinal, s.increasing_side) for s in self.connected_scene_sides)
                    != tuple((p.ordinal, high) for p in self.compartments for high in (False, True))
                or any(len(s.witnesses) != SPATIAL_SUPPORT_REGION_COUNT for s in self.connected_scene_sides)):
            raise ValueError("connected scenes require both original sides of every photo")
        ordinals = tuple(pair.divider for pair in self.divider_scene_pairs)
        if ordinals and (ordinals != tuple(sorted(set(ordinals))) or ordinals[-1] >= len(self.compartments)
                         or self.allow_scene_role_refutation):
            raise ValueError("two-sided scene evidence requires distinct original stock walls")
        if (len(self.paired_scanner_boundaries) > 2
                or len({b.high for b in self.paired_scanner_boundaries}) != len(self.paired_scanner_boundaries)):
            raise ValueError("stock crossing requires at most one verified scanner edge per end")
        parents = self.paired_scene_parents
        if parents and (len(parents) != len(self.compartments) * SPATIAL_SUPPORT_REGION_COUNT
                or len(set(parents)) != len(parents) or not all(isinstance(p, ObservationId) for p in parents)):
            raise ValueError("paired partition needs three distinct original scene identities per photo")

    @cached_property
    def excluded_overlap_keys(self):
        return frozenset(proof.key for proof in self.overlap_partner_exclusions)

    @property
    def optical_grid_limits(self):
        if not self.complete_optical_compartments:
            return ()
        return tuple(part.source_normal_extent_px for part in self.compartments[::self.direction])

    @cached_property
    def positions_by_transition(self):
        return {identity: (trace, position) for identity, trace, position in self.raw_position_records}

    @cached_property
    def _scene_ray_index(self):
        grouped = {}
        limits = {}
        for row in self.original_scene_rays:
            grouped.setdefault(row.ordinal, []).append(row)
            if row.separate_from_stock:
                first, last = limits.get(row.ordinal, (row.cell.bottom, row.cell.top))
                limits[row.ordinal] = min(first, row.cell.bottom), max(last, row.cell.top)
        return grouped, limits

    @property
    def scene_rays_by_ordinal(self):
        return self._scene_ray_index[0]

    @property
    def scene_ray_frontiers(self):
        return self._scene_ray_index[1]

    @cached_property
    def _wall_limits(self):
        limits = {}
        for role, trace, span in self.clear_wall_traces:
            limits.setdefault(role, {})[trace] = span
        return limits

    def raw_positions_for(self, edge):
        return {trace: position for identity in edge.transition_ids
                if (row := self.positions_by_transition.get(identity)) is not None
                for trace, position in (row,)}

    @cached_property
    def _profile_sites(self):
        return {i: (box, parent) for i, box, parent in self.profile_scene_faces}

    def _profile_conflict(self, index, edge, bindings, guard, *, local=False, variants=()):
        site = self._profile_sites.get(index)
        if (site is None or guard <= 0 or edge.measurement_basis != BoundaryEdgeMeasurementBasis.DIRECT_TRACE
                or self.tapered_face_order is not None and not any(
                    site[0].left <= t < site[0].right for t in edge.trace_coordinates_px)
                or edge.raw_evidence_group_id is not None or edge.sequence_connection_constraint is not None
                or edge.physical_line_region is None or not edge.transition_ids
                or len(edge.transition_ids) != len(edge.trace_coordinates_px)
                or any(b.line_evidence is None or b.line_evidence.sequence_connection_constraint is not None
                       or b.line_evidence.physical_position_offset_px != FiniteInterval.exact(0.)
                       or b.line_evidence.physical_line_region != edge.physical_line_region for b in bindings)):
            return None
        if self.tapered_face_order is not None:
            from .template_model import SequenceBindingUse
            if (not local and (not variants or any(b.use != SequenceBindingUse.PHASE_ANCHOR for b in bindings))
                    or any(b.line_evidence.observation_id != edge.observation_id
                           or b.line_evidence.reference_trace_px != edge.reference_trace_px for b in bindings)):
                return None
        # A local proposal denotes only this *line*. Every peak must
        # register on it. The peaks remain available to other hypotheses.
        for key, trace in zip(edge.transition_ids, edge.trace_coordinates_px, strict=True):
            row = self.positions_by_transition.get(key)
            if row is None or row[0] != trace:
                return None
            span = edge.physical_line_region.project(trace)
            if span.maximum < row[1].minimum-1e-7 or span.minimum > row[1].maximum+1e-7:
                return None
        # Disproving a historical assignment also needs the full extent
        # of every original peak, not just their common fitted line.
        models = () if self.tapered_face_order is None else tuple(f.model_full_role_intervals_px[index] for f in variants)
        return self.scene_role_conflict(index, edge, bindings, (site,), bool(index % 2),
            guard=guard+1e-7, include_original_peaks=not local, model_bounds=models)

    def contradicts_local_binding(self, template, index, edge, binding, guard):
        """A later local completion cannot place a raw edge across its original stock wall."""
        if (self.reserved_prefix or edge is None or guard is None or template.direction != self.direction
                or template.count != len(self.compartments) or edge.observation_id != binding.observation_id):
            return False
        if self.reserved_interior is not None:
            return (self.transverse_end_limit is not None
                    and self.transverse_end_limit.excludes_local(self, index, edge, binding, guard))
        if self.tapered_face_order is not None:
            from .native_tapered_faces import reversed_raw_face
            if reversed_raw_face(self.tapered_face_order, index, edge, binding):
                return True
            if exterior_conflict(self.stock_end_faces, self.compartments, index, edge, (binding,), guard):
                return True
        if self.profile_scene_faces and self._profile_conflict(index, edge, (binding,), guard, local=True):
            return True
        return refute_material_compartment_role(
            self.compartments, self.direction, index, edge, self.raw_positions_for(edge), (binding,),
            native_transition_guard_px=guard, certified_material_edge_ids=self.certified_material_edge_ids,
            wall_limits=self._wall_limits.get(index) if self.clear_wall_traces else None,
        ) is not None

    @cached_property
    def extreme_scene_witnesses(self):
        frontiers = []
        for part in self.compartments:
            groups = tuple(tuple(index for index in part.witness_indices if self.original_witnesses[index][1] == region)
                           for region in range(SPATIAL_SUPPORT_REGION_COUNT))
            starting = tuple(min(items, key=lambda index: self.original_witnesses[index][0].bottom) for items in groups)
            ending = tuple(max(items, key=lambda index: self.original_witnesses[index][0].top) for items in groups)
            frontiers.append((starting, ending))
        return tuple(frontiers)

    def scene_role_conflict(self, role_index, edge, shapes, witnesses, source_increasing, *, require_all=False, guard=0,
                            include_original_peaks=False, model_bounds=()):
        regions = raw_role_projection_regions(edge, shapes)
        if not regions:
            return None
        if include_original_peaks:
            peaks = tuple(self.positions_by_transition.get(key) for key in edge.transition_ids)
            if (not peaks or any(raw is None for raw in peaks) or edge.sequence_connection_constraint is not None
                    or tuple(r[0] for r in peaks) != edge.trace_coordinates_px
                    or any(b.line_evidence.sequence_connection_constraint is not None
                           or b.line_evidence.physical_position_offset_px != FiniteInterval.exact(0.)
                           or b.line_evidence.physical_line_region != edge.physical_line_region for b in shapes)):
                return None
            angle = FiniteInterval(min(r[1].minimum for r in regions), max(r[1].maximum for r in regions))
            regions += tuple((pos, angle, trace, None) for trace, pos in peaks)
            regions += tuple((pos, angle, edge.reference_trace_px, None) for pos in model_bounds)
        conflict = None
        for box, parent in witnesses:
            interval = project_role_at_cell(regions, box)
            if (interval.maximum + guard < box.top-.5 if source_increasing else interval.minimum - guard > box.bottom-.5):
                if conflict is None:
                    conflict = NativeSceneRoleRefutation(role_index, edge.observation_id, parent, box, interval)
                if not require_all:
                    return conflict
            elif require_all:
                return None
        return conflict

    def permits_prefix_order(self, variants):
        from .template_model import ContactRelation, OverlapRelation

        return all(f.pitch_fit.pitch_interval_px.minimum >= f.template.pitch_px.minimum - 1e-7
                   and not any(isinstance(r, OverlapRelation) or r.relation_ordinal == f.template.count-1
                               and (isinstance(r, ContactRelation) or r.delta_interval_px.minimum < 0)
                               for r in f.adjacency_relations) for f in variants)

    def role_conflicts(self, variants, edges, *, transition_guard_px, work_limit, unowned_roles=(),
                       target_role_indices=None, interior_scene_sides=(), confirmed_divider_faces=None,
                       check_measured_trace_domains=False, paired_terminal_partition=False):
        # The two probes in a long dark region bound no individual edge.
        # Only the independently verified orders can contradict a binding.
        if self.reserved_interior is not None:
            return (), 0
        if not variants or any(fit.template.direction != self.direction
                               or fit.template.count != len(self.compartments) for fit in variants):
            return (), 0
        spent = 0
        if self.reserved_prefix:
            # A local contact or overlap at the last seam need not advance by
            # the minimum pitch. It must be tested without this order proof.
            spent = sum(1+len(f.adjacency_relations) for f in variants)
            if spent > work_limit:
                return (), 0
            if not self.permits_prefix_order(variants):
                return (), spent
        for index in range(2 * len(self.compartments)):
            if index in unowned_roles or target_role_indices is not None and index not in target_role_indices:
                continue
            per_role = 4 + len(variants) + len(interior_scene_sides)
            if per_role > work_limit - spent:
                break
            spent += per_role
            shapes = tuple(fit.role_bindings[index] for fit in variants)
            identity = None if shapes[0] is None else shapes[0].observation_id
            if self.single_scene_contact is not None:
                contact, scene_after = self.single_scene_contact
                if len(self.compartments) != 1 or not self.allow_scene_role_refutation and (
                        contact != identity or scene_after != (bool(index % 2) == (self.direction > 0))):
                    continue
            if identity is None or any(shape is None or shape.observation_id != identity for shape in shapes):
                continue
            edge = edges.get(identity)
            if (self.single_scene_contact is not None and edge is not None
                    and edge.measurement_basis != BoundaryEdgeMeasurementBasis.DIRECT_TRACE):
                continue
            if edge is None or not (edge.measurement_basis in (
                    BoundaryEdgeMeasurementBasis.DIRECT_TRACE, BoundaryEdgeMeasurementBasis.DIRECT_WITH_AGGREGATE)
                    or edge.measurement_basis == BoundaryEdgeMeasurementBasis.NATIVE_FILM_MATERIAL
                    and identity in self.certified_material_edge_ids):
                continue
            position = index // 2
            if self.stock_end_faces and index in (0, 2*len(self.compartments)-1):
                vertices = 0 if edge.physical_line_region is None else len(edge.physical_line_region.vertices)
                cost = (256+32*vertices)*(2+len(variants))
                if cost > work_limit-spent:
                    break
                spent += cost
                conflict = exterior_conflict(self.stock_end_faces, self.compartments, index,
                                             edge, shapes, transition_guard_px, variants)
                if conflict is not None:
                    return (conflict,), spent
            part = self.compartments[position if self.direction > 0 else -position-1]
            rays = self.scene_rays_by_ordinal.get(part.ordinal, ())
            if ((rays or paired_terminal_partition or self.scan_end_faces is not None)
                    and edge.measurement_basis == BoundaryEdgeMeasurementBasis.DIRECT_TRACE
                    and edge.full_direction_interval_degrees is None and edge.sequence_connection_constraint is None
                    and all(binding.line_evidence is None for binding in shapes)):
                cost = 32 * (len(rays) + len(part.original_trace_bounds) + len(edge.transition_ids) + len(shapes))
                if cost > work_limit - spent:
                    break
                spent += cost
                original = original_role_intervals(edge, self.positions_by_transition, shapes)
                if rays:
                    fact = refute_same_trace_scene_role(index, identity, self.direction, rays, original, transition_guard_px)
                    if fact is not None:
                        return (fact,), spent
                # A certified barrier bounds its own trace even when no
                # separate RGB scene ray was read at that location.
                if rays or (len(original) == len(edge.trace_coordinates_px)
                            and sum(len(ids) for ids, _ in original.values()) == len(edge.transition_ids)):
                    outside = refuted_same_trace_compartment_sites(part.original_trace_bounds, original, transition_guard_px)
                    if outside is not None:
                        return (NativeCompartmentRoleRefutation(index, identity, *outside),), spent
            face = None if confirmed_divider_faces is None else confirmed_divider_faces.get(index)
            if face is not None and not face[1].contains(edge.canonical_position_px):
                traces = self.raw_positions_for(edge)
                cost = len(traces) * (12 * (2 + len(shapes)))
                if cost > work_limit - spent:
                    break
                spent += cost
                conflict = refute_material_compartment_role(self.compartments, self.direction, index, edge,
                    traces, shapes, native_transition_guard_px=transition_guard_px,
                    certified_material_edge_ids=self.certified_material_edge_ids, confirmed_face=face)
                if conflict is not None:
                    return (conflict,), spent
            inside = part.source_normal_extent_px.contains(edge.canonical_position_px)
            if (inside and self.profile_scene_faces and index in self._profile_sites
                    and edge.measurement_basis == BoundaryEdgeMeasurementBasis.DIRECT_TRACE):
                cost = 64*(2+len(shapes)+len(edge.transition_ids))
                if cost > work_limit-spent:
                    break
                spent += cost
                conflict = self._profile_conflict(index, edge, shapes, transition_guard_px, variants=variants)
                if conflict is not None:
                    return (conflict,), spent
            if (inside and self.connected_scene_sides
                    and edge.measurement_basis == BoundaryEdgeMeasurementBasis.DIRECT_TRACE):
                increasing = bool(index % 2) == (self.direction > 0)
                side = self.connected_scene_sides[2 * (part.ordinal - 1) + int(increasing)]
                cost = 32 * SPATIAL_SUPPORT_REGION_COUNT * (2 + len(shapes) + len(edge.transition_ids))
                if cost > work_limit - spent:
                    break
                spent += cost
                cells = tuple((self.original_witnesses[i][0], self.original_scene_parents[i])
                              for i in side.witnesses)
                conflict = self.scene_role_conflict(index, edge, shapes, cells, increasing,
                    require_all=True, guard=transition_guard_px, include_original_peaks=True)
                if conflict is not None:
                    return (conflict,), spent
            if inside and self.divider_scene_pairs and edge.measurement_basis == BoundaryEdgeMeasurementBasis.DIRECT_TRACE:
                increasing = bool(index % 2) == (self.direction > 0)
                cost = 16*len(self.divider_scene_pairs) + 32*SPATIAL_SUPPORT_REGION_COUNT*(
                    2+len(shapes)+len(edge.transition_ids))
                if cost > work_limit-spent:
                    break
                spent += cost
                for pair in self.divider_scene_pairs:
                    if part.ordinal not in (pair.divider, pair.divider+1):
                        continue
                    before = part.ordinal == pair.divider
                    witnesses = pair.before if before else pair.after
                    if before == increasing:
                        conflict = self.scene_role_conflict(index, edge, shapes, witnesses, increasing,
                            require_all=True, guard=transition_guard_px, include_original_peaks=True)
                    elif target_role_indices is None and not unowned_roles:
                        conflict, charged = divider_span_conflict(self, variants, edges, edge, index, witnesses,
                            transition_guard_px, work_limit-spent)
                        spent += charged
                    else:
                        continue
                    if conflict is not None:
                        return (conflict,), spent
            if (inside
                    and (self.allow_scene_role_refutation or self.verified_terminal_scenes or interior_scene_sides)):
                source_increasing = bool(index % 2) == (self.direction > 0)
                interior = None if not interior_scene_sides else next((side for side in interior_scene_sides
                    if (side.ordinal, side.increasing_side) == (part.ordinal, source_increasing)), None)
                if interior is not None:
                    witnesses = tuple((self.original_witnesses[at][0], self.original_scene_parents[at])
                                      for at in interior.witnesses)
                    cost = 16 * len(witnesses) * (2 + len(shapes))
                    if cost > work_limit - spent:
                        break
                    spent += cost
                    conflict = self.scene_role_conflict(index, edge, shapes, witnesses, source_increasing,
                                                         require_all=True)
                    if conflict is not None:
                        return (conflict,), spent
                if self.allow_scene_role_refutation:
                    indexes = self.extreme_scene_witnesses[part.ordinal-1][int(source_increasing)]
                    witnesses = tuple((self.original_witnesses[witness][0], self.original_scene_parents[witness])
                                      for witness in indexes)
                else:
                    witnesses = tuple((box, parent) for ordinal, box, parent in self.verified_terminal_scenes
                                      if ordinal == part.ordinal)
                needed = tuple((box, parent) for box, parent in witnesses
                    if (edge.canonical_position_px < box.top-.5
                        if source_increasing else edge.canonical_position_px > box.bottom-.5))
                if needed and (not self.require_all_terminal_regions or
                        len(needed) == len(witnesses) == SPATIAL_SUPPORT_REGION_COUNT):
                    scene_cost = 16 * len(needed) * (2 + len(shapes))
                    if scene_cost > work_limit - spent:
                        break
                    spent += scene_cost
                    scene_conflict = self.scene_role_conflict(index, edge, shapes, needed, source_increasing,
                                                              require_all=self.require_all_terminal_regions)
                    if scene_conflict is not None:
                        return (scene_conflict,), spent
                terminal = self.terminal_content
                if (terminal is not None and part.ordinal == terminal.ordinal
                        and bool(index % 2) == (terminal.increasing_side == (self.direction > 0))
                        and any(edge.canonical_position_px < cell.box.top-.5 if terminal.increasing_side
                                else edge.canonical_position_px > cell.box.bottom-.5 for cell in terminal.cells)):
                    cost = 16 * len(terminal.cells) * (2 + len(shapes))
                    if cost > work_limit - spent:
                        break
                    spent += cost
                    observed_texture = refute_terminal_role(terminal, index, edge, shapes)
                    if observed_texture is not None:
                        return (observed_texture,), spent
            if inside and not check_measured_trace_domains:
                continue
            limits = self._wall_limits.get(index) if self.clear_wall_traces else None
            if limits:
                from .template_model import SequenceBindingUse

                if any(b.use != SequenceBindingUse.PHASE_ANCHOR for b in shapes):
                    limits = None
            traces = self.raw_positions_for(edge)
            if not traces:
                continue
            # Each role compares the full native state at each of its raw
            # trace coordinates, including all recorded geometry variants.
            per_trace = (24 if limits else 12) * (2 + len(shapes))
            cost = len(traces) * per_trace
            if cost > work_limit - spent:
                break
            spent += cost
            fact = refute_material_compartment_role(self.compartments, self.direction, index, edge, traces,
                shapes, native_transition_guard_px=transition_guard_px,
                certified_material_edge_ids=self.certified_material_edge_ids, wall_limits=limits,
                model_positions=tuple(f.model_full_role_intervals_px[index] for f in variants) if limits else ())
            if fact is not None:
                return (fact,), spent
        # Check additional stock evidence only with the remaining budget.
        # Targeted/retired bindings cannot stand in for the full member.
        if target_role_indices is not None or unowned_roles:
            return (), spent
        if self.paired_scanner_boundaries:
            conflict, charge = registered_exterior_conflict(
                self.paired_scanner_boundaries, variants, edges, work_limit=work_limit-spent)
            spent += charge
            if conflict is not None:
                return (conflict,), spent
        conflicts, charge = self.interior_width_conflicts(variants, edges,
            transition_guard_px=transition_guard_px, work_limit=work_limit-spent)
        return conflicts, spent + charge

    def interior_width_conflicts(self, variants, edges, *, transition_guard_px, work_limit, raster_height=None,
                                 stock_flanks=(), separate_raster_cells=False, strip_order=None, entry=None,
                                 projected=None):
        """Only complete variants with unshared scene identities may refute a one-sided anchor."""
        spent = 0
        if (self.paired_scene_parents or strip_order is not None) and variants:
            for index in range(1 if entry is not None else 2, 2 * len(self.compartments) - 2):
                if spent + 8 > work_limit:
                    break
                spent += 8
                binding = variants[0].role_bindings[index]
                if binding is None or variants[0].role_bindings[index ^ 1] is not None:
                    continue
                edge = edges.get(binding.observation_id)
                if edge is None:
                    continue
                conflict, charge = interior_width_conflict(self, variants, edge, index,
                    guard=transition_guard_px, work_limit=work_limit-spent, raster_height=raster_height,
                    stock_flanks=stock_flanks, separate_raster_cells=separate_raster_cells, strip_order=strip_order,
                    entry=entry if index == 1 else None, projected=projected)
                spent += charge
                if conflict is not None:
                    return (conflict,), spent
        return (), spent

    def refute_removed_faces(self, fits, removed, edges, *, transition_guard_px, work_limit, first_scene=None):
        """Refute each retired raw face without eliminating its surviving branch."""
        observed = []
        spent = 0
        for role, identity in sorted(removed, key=lambda item: (item[0], str(item[1]))):
            variants = tuple(fit for fit in fits if fit.role_bindings[role] is not None
                             and fit.role_bindings[role].observation_id == identity)
            conflicts, charged = self.role_conflicts(variants, edges,
                transition_guard_px=transition_guard_px, work_limit=work_limit-spent, target_role_indices=(role,))
            observed.extend(conflicts)
            spent += charged
            if not conflicts and role == 1 and first_scene is not None:
                from .native_first_strip_scene import refute_retired_end
                retired, charged = refute_retired_end(first_scene, self, variants, edges.get(identity),
                                                       transition_guard_px, work_limit-spent)
                spent += charged
                if retired is not None:
                    observed.append(retired)
        return tuple(observed), spent
