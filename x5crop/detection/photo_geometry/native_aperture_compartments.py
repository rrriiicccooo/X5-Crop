"""Associate original scene observations with separately measured film dividers."""

from dataclasses import dataclass, replace
from functools import cached_property

from scipy.spatial import ConvexHull, QhullError

from ...domain import Box, FiniteInterval, ObservationId
from .model import (
    BoundaryAxis, BoundaryRole, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC, SPATIAL_SUPPORT_REGION_COUNT,
    independent_spatial_support_count,
)
from .native_compartment_work import NativeCompartmentStage
from .native_material_barriers import (
    NativeMaterialBarrierSide, NativeMaterialSideAnchor, observe_material_barrier, plan_material_barrier,
)
from .native_material_compartments import (
    NativeMaterialCompartment, observe_material_compartments, refute_material_compartment_role,
)
from .native_material_direct_rails import NativeApertureRasterMeasurement
from .native_material_face_connection import (
    NativeMaterialFaceConnection, extend_material_core, extend_native_material_band_membership,
    observe_native_material_face_connection,
)
from .observation_types import BoundaryEdgeMeasurementBasis
from .native_film_material import _strict_interior_samples
from .native_aperture_scene import _observed_strip_roles
from .template_frame_width import (
    DirectFrameWidthObservation, NativeCompartmentWidthEvidence, independent_frame_width_pairs,
)
from .template_native_grid_association import NativeCompartmentGridBound
from .template_nominal_grid_model import NativeNominalGridTerminalLimit
from .native_terminal_content import (
    NativeSceneRoleRefutation, NativeTerminalContent, measure_native_terminal_content,
    project_role_at_cell, raw_role_projection_regions, refute_terminal_role,
)


@dataclass(frozen=True)
class NativeApertureCompartmentEvidence:
    source_id: str
    lane_id: str
    ordered_material_ids: tuple[ObservationId, ...]
    barrier_reads: tuple[tuple[int, int], ...]
    native_side_bridges: tuple[tuple[tuple[NativeMaterialBarrierSide, ...], tuple[NativeMaterialBarrierSide, ...]], ...]
    compartments: tuple[NativeMaterialCompartment, ...]
    width_axis: BoundaryAxis
    direction: int
    source_shape: tuple[int, int]
    original_witnesses: tuple[tuple[Box, int], ...]
    raw_position_records: tuple[tuple[ObservationId, int, FiniteInterval], ...]
    certified_material_edge_ids: tuple[ObservationId, ...]
    terminal_content: NativeTerminalContent | None
    original_scene_parents: tuple[ObservationId, ...]
    width_evidence: NativeCompartmentWidthEvidence | None
    face_connections: tuple[NativeMaterialFaceConnection, ...]
    aperture_scene_id: ObservationId
    raster_measurement: NativeApertureRasterMeasurement | None = None

    def __post_init__(self) -> None:
        normal, transverse = self.source_shape
        count = len(self.compartments)
        if (not self.source_id or not self.lane_id or not isinstance(self.aperture_scene_id, ObservationId)
                or not isinstance(self.width_axis, BoundaryAxis) or type(self.direction) is not int
                or self.direction not in {-1, 1} or not 1 < normal or not 1 < transverse or count < 2
                or len(self.ordered_material_ids) != count - 1
                or len(set(self.ordered_material_ids)) != count - 1
                or len(self.native_side_bridges) != count - 1 or len(self.barrier_reads) != count - 1
                or any(not isinstance(identity, ObservationId) for identity in self.ordered_material_ids)
                or len(self.original_scene_parents) != len(self.original_witnesses)
                or any(not isinstance(parent, ObservationId) for parent in self.original_scene_parents)):
            raise ValueError("native aperture evidence lost its source or complete ordinal scope")
        stop = 0
        raster = self.raster_measurement
        if raster is not None and (
            not isinstance(raster,NativeApertureRasterMeasurement) or raster.source_id!=self.source_id
            or tuple(item.material_id for item in raster.dividers)!=self.ordered_material_ids
            or tuple(item.read_interval for item in raster.dividers)!=self.barrier_reads
            or any(len(item.material_mask_hex) != 2*((transverse*(bounds[1]-bounds[0])+7)//8)
                   for item,bounds in zip(raster.dividers,self.barrier_reads,strict=True))
            or any(not -.5 <= join.transverse_bridge_px.minimum < join.transverse_bridge_px.maximum <= transverse-.5
                   for divider in raster.dividers for join in divider.joins)
        ):
            raise ValueError("raster aperture evidence changed its source divider reads")
        for (first, past), sides in zip(self.barrier_reads, self.native_side_bridges, strict=True):
            if (not stop < first < past < normal or len(sides) != 2
                    or (any(not side for side in sides) if raster is None else any(sides))
                    or any(not first <= bridge.anchor.trace < past
                           for side in sides for bridge in side)):
                raise ValueError("native aperture divider lost its original exterior joints")
            stop = past
        if any(not (0 <= box.left < box.right <= transverse and 0 <= box.top < box.bottom <= normal
                    and region in range(SPATIAL_SUPPORT_REGION_COUNT)) for box, region in self.original_witnesses):
            raise ValueError("native aperture witness leaves the original raster")
        witness_indices = tuple(index for part in self.compartments for index in part.witness_indices)
        if (tuple(part.ordinal for part in self.compartments) != tuple(range(1, count + 1))
                or sorted(witness_indices) != list(range(len(self.original_witnesses)))
                or any({self.original_witnesses[index][1] for index in part.witness_indices}
                         != set(range(SPATIAL_SUPPORT_REGION_COUNT))
                       or not -.5 <= part.source_normal_extent_px.minimum < part.source_normal_extent_px.maximum <= normal - .5
                       for part in self.compartments)):
            raise ValueError("native aperture evidence lost its complete original witness partition")
        raw_ids = tuple(identity for identity, _, _ in self.raw_position_records)
        if (tuple(sorted(set(raw_ids), key=str)) != raw_ids
                or any(not isinstance(identity, ObservationId) or not 0 <= trace < transverse
                       or not isinstance(position, FiniteInterval) for identity, trace, position in self.raw_position_records)
                or self.width_evidence is not None and (
                    self.width_evidence.source_id != self.source_id or self.width_evidence.lane_id != self.lane_id
                    or self.width_evidence.separator_material_ids != self.ordered_material_ids)
                or any(connection.material_group_id not in self.ordered_material_ids
                       or connection.material_edge_id not in self.certified_material_edge_ids
                       for connection in self.face_connections)):
            raise ValueError("native aperture evidence borrowed an unregistered raw position, width, or material face")

    @cached_property
    def positions_by_transition(self):
        return {identity: (trace, position) for identity, trace, position in self.raw_position_records}

    def raw_positions_for(self, edge):
        return {trace: position for identity in edge.transition_ids
                if (row := self.positions_by_transition.get(identity)) is not None
                for trace, position in (row,)}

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

    def _scene_role_conflict(self, role_index, edge, shapes, indexes, source_increasing):
        regions = raw_role_projection_regions(edge, shapes)
        if not regions:
            return None
        for index in indexes:
            box = self.original_witnesses[index][0]
            interval = project_role_at_cell(regions, box)
            if (interval.maximum < box.top-.5 if source_increasing else interval.minimum > box.bottom-.5):
                return NativeSceneRoleRefutation(role_index, edge.observation_id,
                    self.original_scene_parents[index], box, interval)
        return None

    def output_limits(self, *, lane_id, fit, source_extent, direct, edges, lane_ordinal):
        if source_extent is None or lane_id != self.lane_id or fit.template.direction != self.direction:
            return None
        shape = ((source_extent.height, source_extent.width) if self.width_axis == BoundaryAxis.Y
                 else (source_extent.width, source_extent.height))
        if shape != self.source_shape or fit.template.count != len(self.compartments):
            return None
        photo = self.compartments[lane_ordinal-1 if self.direction > 0 else -lane_ordinal]
        role_indices = (2 * (lane_ordinal - 1), 2 * lane_ordinal - 1)
        owned = () if direct is None else tuple(fact for fact in direct.facts
            if fact.role_index in role_indices and fact.has_topology_independent_coordinate_authority)
        original = []
        for fact in owned:
            edge = edges.get(fact.observation_id)
            if edge is None or not edge.transition_ids:
                return None
            positions = self.raw_positions_for(edge)
            if len(positions) != len(edge.transition_ids):
                return None
            original.extend(positions.values())
        return photo.source_normal_extent_px, tuple(original)

    def role_conflicts(self, variants, edges, *, transition_guard_px, work_limit, unowned_roles=(),
                       target_role_indices=None):
        if not variants or any(fit.template.direction != self.direction
                               or fit.template.count != len(self.compartments) for fit in variants):
            return (), 0
        spent = 0
        for index in range(2 * len(self.compartments)):
            if index in unowned_roles or target_role_indices is not None and index not in target_role_indices:
                continue
            per_role = 4 + len(variants)
            if per_role > work_limit - spent:
                break
            spent += per_role
            shapes = tuple(fit.role_bindings[index] for fit in variants)
            identity = None if shapes[0] is None else shapes[0].observation_id
            if identity is None or any(shape is None or shape.observation_id != identity for shape in shapes):
                continue
            edge = edges.get(identity)
            if edge is None or not (edge.measurement_basis in (
                    BoundaryEdgeMeasurementBasis.DIRECT_TRACE, BoundaryEdgeMeasurementBasis.DIRECT_WITH_AGGREGATE)
                    or edge.measurement_basis == BoundaryEdgeMeasurementBasis.NATIVE_FILM_MATERIAL
                    and identity in self.certified_material_edge_ids):
                continue
            position = index // 2
            part = self.compartments[position if self.direction > 0 else -position-1]
            if part.source_normal_extent_px.contains(edge.canonical_position_px):
                source_increasing = bool(index % 2) == (self.direction > 0)
                indexes = self.extreme_scene_witnesses[part.ordinal-1][int(source_increasing)]
                needed = tuple(witness for witness in indexes
                    if (edge.canonical_position_px < self.original_witnesses[witness][0].top-.5
                        if source_increasing else edge.canonical_position_px > self.original_witnesses[witness][0].bottom-.5))
                if needed:
                    scene_cost = 16 * len(needed) * (2 + len(shapes))
                    if scene_cost > work_limit - spent:
                        break
                    spent += scene_cost
                    scene_conflict = self._scene_role_conflict(index, edge, shapes, needed, source_increasing)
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
                continue
            traces = self.raw_positions_for(edge)
            if not traces:
                continue
            # Each role compares the full native state at each of its raw
            # trace coordinates, including all recorded geometry variants.
            per_trace = 12 * (2 + len(shapes))
            cost = len(traces) * per_trace
            if cost > work_limit - spent:
                break
            spent += cost
            fact = refute_material_compartment_role(self.compartments, self.direction, index, edge, traces,
                shapes, native_transition_guard_px=transition_guard_px,
                certified_material_edge_ids=self.certified_material_edge_ids)
            if fact is not None:
                return (fact,), spent
        return (), spent

    def refute_removed_faces(self, fits, removed, edges, *, transition_guard_px, work_limit):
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
        return tuple(observed), spent

    def qualification_bands(self, bands, edges):
        """Carry only source-closed ordinal and face facts into conditional evaluation."""
        by_id = {edge.observation_id: edge for edge in edges}
        added = extend_native_material_band_membership(bands, by_id, self.face_connections)
        ordered = self.ordered_material_ids if self.direction > 0 else self.ordered_material_ids[::-1]
        indexes = {identity: index for index, identity in enumerate(ordered, 1)}
        count = len(self.compartments)
        if self.raster_measurement is None:
            return tuple(replace(band,native_material_separator_position=(indexes[band.native_film_material_group_id],
                         count,self.direction)) if band.native_film_material_group_id in indexes else band
                         for band in (*bands,*added))
        verified = {divider.registered_band_id:divider for divider in self.raster_measurement.dividers
                    if divider.registered_band_id is not None}
        result = []
        for band in bands:
            evidence = verified.get(band.observation_id)
            if evidence is not None:
                if (band.left_edge_observation_id,band.right_edge_observation_id)!=evidence.observation_ids:
                    raise ValueError("raster divider changed the original separator faces")
                band=replace(band,native_registered_compartment_group_id=evidence.material_id,
                    native_material_separator_position=(indexes[evidence.material_id],count,self.direction))
            result.append(band)
        return tuple(result)

    def grid_role_bounds(self, fit):
        if fit.template.direction != self.direction or fit.template.count != len(self.compartments):
            return ()
        ordered = self.compartments if self.direction > 0 else self.compartments[::-1]
        material = self.ordered_material_ids if self.direction > 0 else self.ordered_material_ids[::-1]
        values = []
        for ordinal, (identity, before, after) in enumerate(zip(material, ordered[:-1], ordered[1:], strict=True), 1):
            left, right = before.source_normal_extent_px, after.source_normal_extent_px
            before_limit, after_limit = ((left.maximum, -right.minimum) if self.direction > 0
                                         else (-left.minimum, right.maximum))
            values.extend((NativeCompartmentGridBound(2*ordinal-1, identity, before_limit),
                           NativeCompartmentGridBound(2*ordinal, identity, after_limit)))
        return tuple(values)

    def terminal_grid_limit(self, fit, outer_boundaries):
        if (fit.template.direction != self.direction or fit.template.count != len(self.compartments)
                or fit.calibrated_nominal_grid_fit_state is None or fit.role_bindings[-1] is not None):
            return None
        increasing = self.direction > 0
        for boundary in outer_boundaries:
            native = boundary.native_source_exterior
            if (boundary.role != BoundaryRole.END or boundary.native_aperture_scene_id != self.aperture_scene_id
                    or native is None or native.source_id != self.source_id or native.side_increasing != increasing):
                continue
            low, high = native.normal_read_interval
            touches_source = high == self.source_shape[0] if increasing else low == 0
            if touches_source:
                return NativeNominalGridTerminalLimit(native.source_id, native.query_id, boundary.observation_id,
                    len(fit.role_bindings) - 1, self.direction, high - 0.5 if increasing else low - 0.5)
        return None


def _original_side_anchors(bindings, parents, measurement):
    transitions = {item.transition_id: item for item in measurement.transitions}
    anchors = []
    if not measurement.coverage.complete:
        return ()
    for binding in bindings:
        if (not binding.role_authorized or not binding.source_spanning_continuous
                or binding.conditional_family_ids
                or binding.independent_support_region_count != SPATIAL_SUPPORT_REGION_COUNT):
            continue
        parent = parents.get(binding.observation_id)
        if parent is None or not parent.transition_ids:
            continue
        support_by_trace = dict(zip(parent.trace_coordinates_px, parent.trace_position_intervals_px, strict=True))
        for identity in parent.transition_ids:
            raw = transitions.get(identity)
            if raw is None or raw.trace_coordinate_px not in support_by_trace:
                continue
            trace = raw.trace_coordinate_px
            support = support_by_trace[trace]
            position = raw.physical_position_interval_px
            low, high = max(position.minimum, support.minimum), min(position.maximum, support.maximum)
            if low < high:
                anchors.append(NativeMaterialSideAnchor(parent.observation_id, identity, trace, FiniteInterval(low, high)))
    return tuple(anchors)


def _source_width_pairs(roles, edges, direction, physical_width):
    """Measure all original pairs of each separately delineated photo."""
    result = []
    for starts, ends in roles:
        for start_id, start_group in sorted(starts.items(), key=lambda item: str(item[0])):
            for end_id, end_group in sorted(ends.items(), key=lambda item: str(item[0])):
                low_id, high_id = (start_id, end_id) if direction > 0 else (end_id, start_id)
                low = edges[low_id].effective_full_position_interval_px
                high = edges[high_id].effective_full_position_interval_px
                width_lo = max(physical_width.minimum, high.minimum - low.maximum)
                width_hi = min(physical_width.maximum, high.maximum - low.minimum)
                if not 0 < width_lo <= width_hi or start_group == end_group:
                    return ()
                result.append(DirectFrameWidthObservation(start_id, end_id, start_group, end_group,
                    FiniteInterval(width_lo, width_hi)))
    return tuple(result) if independent_frame_width_pairs(tuple(result)) else ()


def _same_material_faces(source, shared, plans, barriers, edges, references, query, color_planes,
                         raw_transitions, *, work_budget):
    if len(references) < 2:
        return ()
    direct = tuple(edge for edge in edges.values() if edge.measurement_basis in (
        BoundaryEdgeMeasurementBasis.DIRECT_TRACE, BoundaryEdgeMeasurementBasis.DIRECT_WITH_AGGREGATE))
    connections = []
    for (group, _), barrier in zip(plans, barriers, strict=True):
        members = shared[group]
        ends = frozenset(band.left_edge_observation_id for band in members)
        starts = frozenset(band.right_edge_observation_id for band in members)
        unique = tuple(edges[identity] for identity in sorted(ends | starts, key=str))
        core = extend_material_core(source, barrier, unique, color_planes, work_budget=work_budget)
        if core is None:
            continue
        for increasing_side_dark, face_ids in ((True, ends), (False, starts)):
            for face_id in sorted(face_ids, key=str):
                other = edges[face_id]
                for original in direct:
                    proof = observe_native_material_face_connection(source, core, group,
                        original, other, raw_transitions, references, query,
                        increasing_side_dark=increasing_side_dark, work_budget=work_budget)
                    if proof is not None:
                        connections.append(proof)
    return tuple(connections)


def close_native_aperture_compartments(field, scene, material, bands, edges, cross, *,
                                       top, bottom, transitions, outer_boundaries, physical_width,
                                       work_budget):
    if (scene is None or material is None or not material.references
            or not scene.source_id == field.source_id == material.source_id):
        return None
    source = field.source_rgb if scene.width_axis == BoundaryAxis.Y else field.source_rgb.transpose(1, 0, 2)
    parents = {row.observation_id: row for row in cross.observations}
    anchors = (_original_side_anchors(cross.top_bindings, parents, top),
               _original_side_anchors(cross.bottom_bindings, parents, bottom))
    if any(not rows for rows in anchors):
        return None
    shared = {}
    for band in bands:
        if band.native_film_material_group_id is not None:
            shared.setdefault(band.native_film_material_group_id, []).append(band)
    if not shared or len(shared) != len(scene.scenes) - 1:
        return None

    edge_by_id = {item.observation_id: item for item in edges}
    donor = next((band for band in bands if band.observation_id == material.band_id), None)
    if donor is None:
        return None
    # Each barrier pixel is classified against original, unmixed donor pixels.
    # The transverse median used to locate film faces has a different domain.
    donor_capacity = source.shape[0] * len(scene.trace_positions_px)
    if not work_budget.reserve(NativeCompartmentStage.BARRIER_REFERENCE, 16 * donor_capacity,
            64 * donor_capacity + 4096):
        return None
    donor_pixels = _strict_interior_samples(source, donor, edge_by_id, transitions, radius=0)
    colors = tuple(color for row in donor_pixels for color in row.transverse_median_rgb)
    if (independent_spatial_support_count(scene.trace_positions_px, tuple(row.trace for row in donor_pixels))
            != SPATIAL_SUPPORT_REGION_COUNT or len(colors) < 4):
        return None
    try:
        planes = ConvexHull(colors).equations
    except (QhullError, ValueError):
        return None
    cross_scale = top.query.boundary_axis_scale_px_per_mm.maximum
    short_kernel = SPEC.transition_gap_px(cross_scale)
    long_kernel = SPEC.local_window_px(cross_scale) // 2
    plans = []
    for identity, members in shared.items():
        left = tuple(edge_by_id[key] for key in sorted({band.left_edge_observation_id for band in members}))
        right = tuple(edge_by_id[key] for key in sorted({band.right_edge_observation_id for band in members}))
        plan = plan_material_barrier(source.shape[:2], left, right, anchors,
            short_kernel=short_kernel, long_kernel=long_kernel, exterior_reference_columns=2 * (short_kernel + 1),
            work_budget=work_budget)
        if plan is None:
            return None
        plans.append((identity, plan))
    plans.sort(key=lambda item: item[1].first_row)
    barriers = []
    for _, plan in plans:
        barrier = observe_material_barrier(source, plan, planes, scene.trace_positions_px,
            work_budget=work_budget)
        if barrier is None:
            return None
        barriers.append(barrier)

    original_cells = tuple(cell for part in scene.scenes for cell in part.candidate_independent_cells)
    cells = tuple((cell.source_box, cell.transverse_region) for cell in original_cells)
    if scene.width_axis == BoundaryAxis.X:
        cells = tuple((Box(box.top, box.left, box.bottom, box.right), region) for box, region in cells)
    compartments = observe_material_compartments(source.shape[:2],
        tuple((barrier.plan.first_row, barrier.mask) for barrier in barriers), scene.trace_positions_px, cells,
        trace_guard_px=1, expected_photo_count=len(scene.scenes), work_budget=work_budget)
    if not compartments:
        return None
    terminal = material.exterior
    query = material.views[0].query
    end_compartment = compartments[-1] if terminal.side_increasing else compartments[0]
    terminal_content = measure_native_terminal_content(source, barriers, terminal, end_compartment, cells,
        trace_positions=scene.trace_positions_px, normal_scale=query.boundary_axis_scale_px_per_mm.minimum,
        transverse_scale=query.trace_axis_scale_px_per_mm.minimum, work_budget=work_budget)
    transition_count = len(transitions) + sum(len(view.broad_material_transitions) for view in material.views)
    ledgers = sum(len(edge.transition_ids) for edge in edges)
    face_checks = len(edges) * sum(len(members) for members in shared.values())
    width_pairs_bound = sum(len(part.native_start_ids) * len(part.native_end_ids) for part in scene.scenes)
    retained = 8192 + 384 * (transition_count + width_pairs_bound) + 96 * (len(cells) + ledgers)
    if not work_budget.reserve(NativeCompartmentStage.SOURCE_MEMBERSHIP,
            128 * (transition_count + ledgers + width_pairs_bound) + 2048 * face_checks,
            retained + 96 * face_checks, retain=retained):
        return None
    raw_source = {point.transition_id: point for point in transitions.values()}
    for view in material.views:
        raw_source.update((point.transition_id, point) for point in view.broad_material_transitions)
    raw_records = tuple((identity, raw_source[identity].trace_coordinate_px,
        raw_source[identity].physical_position_interval_px) for identity in sorted({
            identity for edge in edges for identity in edge.transition_ids if identity in raw_source}))
    certified_edges = tuple(sorted({identity for members in shared.values() for band in members
                                    for identity in (band.left_edge_observation_id, band.right_edge_observation_id)}))
    roles = _observed_strip_roles(outer_boundaries, bands, material, edge_by_id, scene.direction)
    width_pairs = _source_width_pairs(roles, edge_by_id, scene.direction, physical_width)
    width_evidence = (None if not width_pairs else NativeCompartmentWidthEvidence(field.source_id,
        scene.lane_id, tuple(key for key, _ in plans), width_pairs))
    face_connections = _same_material_faces(source, shared, plans, barriers, edge_by_id,
        material.references, query, planes, raw_source, work_budget=work_budget)
    if work_budget.exhausted:
        return None
    return NativeApertureCompartmentEvidence(field.source_id, scene.lane_id,
        tuple(key for key, _ in plans), tuple((plan.first_row, plan.past_row) for _, plan in plans),
        tuple(barrier.sides for barrier in barriers), compartments, scene.width_axis, scene.direction,
        source.shape[:2], cells, raw_records, certified_edges, terminal_content,
        tuple(cell.content_observation_id for cell in original_cells), width_evidence, face_connections, scene.observation_id)
