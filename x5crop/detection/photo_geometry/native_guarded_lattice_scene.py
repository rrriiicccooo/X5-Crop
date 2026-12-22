"""Check historical roles against independently measured original scene rays."""

from dataclasses import dataclass, replace
import math

from ...domain import Box, FiniteInterval, ObservationId
from .model import PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC, SPATIAL_SUPPORT_REGION_COUNT
from .native_guarded_scene_rays import GuardedSceneRay
from .observation_types import BoundaryEdgeMeasurementBasis
from .template_model import SequenceBindingUse


@dataclass(frozen=True, slots=True)
class GuardedModelSceneWitness:
    scene: GuardedSceneRay
    projected_role_px: FiniteInterval


@dataclass(frozen=True, slots=True)
class GuardedUnboundRoleRefutation:
    role_index: int
    direction: int
    guard_px: int
    anchor_ids: tuple[ObservationId, ...]
    variant_count: int
    witnesses: tuple[GuardedModelSceneWitness, ...]

    def __post_init__(self):
        increasing = bool(self.role_index % 2) == (self.direction > 0)
        if (self.role_index < 0 or self.direction not in (-1, 1) or self.guard_px <= 0
                or self.variant_count <= 0 or not self.anchor_ids
                or tuple(sorted(set(self.anchor_ids), key=str)) != self.anchor_ids
                or any(not isinstance(identity, ObservationId) for identity in self.anchor_ids)
                or tuple(item.scene.region for item in self.witnesses) != tuple(range(SPATIAL_SUPPORT_REGION_COUNT))
                or len({item.scene.ordinal for item in self.witnesses}) != 1
                or any(not item.scene.separate_from_stock or not _side_excludes_scene(
                    increasing, item.scene, item.projected_role_px, self.guard_px) for item in self.witnesses)):
            raise ValueError("unbound lattice refutation requires the complete original three-region scene witness")


@dataclass(frozen=True, slots=True)
class GuardedBoundRoleRefutation:
    role_index: int
    direction: int
    guard_px: int
    observation_id: ObservationId
    transition_ids: tuple[ObservationId, ...]
    variant_count: int
    witnesses: tuple[GuardedModelSceneWitness, ...]
    joint_witnesses: tuple[GuardedModelSceneWitness, ...] = ()

    def __post_init__(self):
        increasing = bool(self.role_index % 2) == (self.direction > 0)
        if (self.role_index < 0 or self.direction not in (-1, 1) or self.guard_px <= 0
                or self.variant_count <= 0 or not isinstance(self.observation_id, ObservationId)
                or not self.transition_ids or len(set(self.transition_ids)) != len(self.transition_ids)
                or any(not isinstance(identity, ObservationId) for identity in self.transition_ids)
                or tuple(item.scene.region for item in self.witnesses) != tuple(range(SPATIAL_SUPPORT_REGION_COUNT))
                or len({item.scene.ordinal for item in self.witnesses}) != 1
                or len({item.scene.scene_parent_id for item in self.witnesses}) != SPATIAL_SUPPORT_REGION_COUNT
                or len({item.scene.trace for item in self.witnesses}) != SPATIAL_SUPPORT_REGION_COUNT
                or any(not item.scene.separate_from_stock or not _side_excludes_scene(
                    increasing, item.scene, item.projected_role_px, self.guard_px) for item in self.witnesses)):
            raise ValueError("bound role requires native transitions and three original scene witnesses")
        if self.joint_witnesses:
            all_six = self.witnesses + self.joint_witnesses
            if (tuple(w.scene.region for w in self.joint_witnesses) != tuple(range(SPATIAL_SUPPORT_REGION_COUNT))
                    or not _disjoint_columns(all_six)
                    or any(w.scene.ordinal != self.witnesses[0].scene.ordinal or not w.scene.separate_from_stock
                           or not _side_excludes_scene(increasing, w.scene, w.projected_role_px, self.guard_px)
                           for w in self.joint_witnesses)):
                raise ValueError("joint line test needs two disjoint original scene cells in every region")


def _disjoint_columns(items):
    cells = sorted((w.scene.cell.left, w.scene.cell.right) for w in items)
    return (len({w.scene.scene_parent_id for w in items}) == len(items)
            and len({w.scene.trace for w in items}) == len(items)
            and all(a[1] <= b[0] for a, b in zip(cells, cells[1:])))


def _side_excludes_scene(increasing, scene, interval, guard):
    arithmetic_allowance = 1e-8
    return (interval.maximum + guard + arithmetic_allowance < scene.cell.top - .5 if increasing else
            interval.minimum - guard - arithmetic_allowance > scene.cell.bottom - .5)


def _scaled(bounds, factor):
    low, high = bounds.minimum * factor, bounds.maximum * factor
    return min(low, high), max(low, high)


def _role_transfer(fit, anchor_index, role_index, width):
    direction = fit.template.direction
    anchor_slot, anchor_side = divmod(anchor_index, 2)
    role_slot, role_side = divmod(role_index, 2)
    pitch_hint = fit.pitch_fit.pitch_interval_px
    pitch = FiniteInterval(min(pitch_hint.minimum, fit.template.pitch_px.minimum),
                           max(pitch_hint.maximum, fit.template.pitch_px.maximum))
    pitch_shift = _scaled(pitch, direction * (role_slot - anchor_slot))
    width_shift = _scaled(width, direction * (role_side - anchor_side))
    first, past = sorted((anchor_slot, role_slot))
    delta_sign = direction if role_slot >= anchor_slot else -direction
    corrections = tuple(_scaled(relation.delta_interval_px, delta_sign)
                        for relation in fit.adjacency_relations[first:past])
    return FiniteInterval(math.fsum((pitch_shift[0], width_shift[0], *(item[0] for item in corrections))),
                          math.fsum((pitch_shift[1], width_shift[1], *(item[1] for item in corrections))))


def _anchor_positions(edge, binding, raw, *, include_positions=True):
    boxes = []
    if include_positions:
        boxes.extend(((edge.reference_trace_px, edge.full_position_interval_px),
                      (edge.reference_trace_px, edge.effective_full_position_interval_px),
                      (edge.reference_trace_px, binding.full_position_interval_px)))
        boxes.extend(row for identity in edge.transition_ids if (row := raw.get(identity)) is not None)
    maximum_slope = 0.
    angles = edge.full_direction_interval_degrees
    if angles is not None:
        limit = max(abs(angles.minimum), abs(angles.maximum))
        if limit >= 90.:
            return None
        maximum_slope = math.tan(math.radians(limit))
    line = binding.line_evidence
    if line is not None:
        offset = line.physical_position_offset_px
        if include_positions:
            boxes.append((line.reference_trace_px, FiniteInterval(
                binding.full_position_interval_px.minimum + min(0., offset.minimum),
                binding.full_position_interval_px.maximum + max(0., offset.maximum))))
        region = line.effective_physical_line_region
        if region is not None:
            positions, slopes = zip(*region.vertices, strict=True)
            maximum_slope = max(maximum_slope, *map(abs, slopes))
            if include_positions:
                boxes.append((region.reference_trace_px, FiniteInterval(min(positions) + min(0., offset.minimum),
                                                                        max(positions) + max(0., offset.maximum))))
    return boxes, maximum_slope


def _angular_envelope(positions, slope):
    """Project the union of all position boxes and all slopes in ±slope."""
    low_minus, low_plus, high_minus, high_plus = math.inf, math.inf, -math.inf, -math.inf
    for reference, interval in positions:
        shift = slope * reference
        low_minus = min(low_minus, interval.minimum - shift)
        low_plus = min(low_plus, interval.minimum + shift)
        high_minus = max(high_minus, interval.maximum - shift)
        high_plus = max(high_plus, interval.maximum + shift)
    return low_minus, low_plus, high_minus, high_plus


def project_cell_box(envelope, slope, box):
    left, right = slope * (box.left - .5), slope * (box.right - .5)
    low_minus, low_plus, high_minus, high_plus = envelope
    return FiniteInterval(min(low_minus + left, low_plus - right),
                          max(high_minus + right, high_plus - left))


def measured_partition_roles(source):
    from .native_divider_ordinal import DividerOrdinalMeasurement
    return source.bound_scene_roles if isinstance(source, DividerOrdinalMeasurement) else source.ordinal_roles


def guarded_bound_role_witnesses(guarded, index, variants, edge, rays, guard):
    """Enclose every raw peak, correlated line, binding and model, in the original image."""
    roles = measured_partition_roles(guarded)
    raw = roles.positions_by_transition
    separate = getattr(guarded, 'separated_scenes', None)
    optical = getattr(guarded, 'connected_optical', None)
    if edge.measurement_basis == BoundaryEdgeMeasurementBasis.BROAD_MATERIAL_TRACE:
        terminal = getattr(optical, 'terminal_texture', None)
        if (terminal is None or not terminal.chain or index not in (1, 2*len(roles.compartments)-2)
                or any(v.adjacency_relations or len(v.bound_observation_ids) != 1 for v in variants)):
            return ()
        original = next((line for line in terminal.material_lines if line.edge == edge), None)
        if original is None:
            return ()
        raw = dict(zip(edge.transition_ids, zip(edge.trace_coordinates_px, original.positions, strict=True), strict=True))
    if (not edge.transition_ids or any(identity not in raw for identity in edge.transition_ids)
            or len(set(edge.transition_ids)) != len(edge.transition_ids)
            or {raw[t][0] for t in edge.transition_ids} != set(edge.trace_coordinates_px)):
        return ()
    bounds = bound_role_envelope(guarded.source_shape[1], index, variants, edge,
                                 [raw[identity] for identity in edge.transition_ids])
    if not bounds:
        return ()
    envelope, slope, offset_lo, offset_hi = bounds
    increasing = bool(index % 2) == (roles.direction > 0)
    registered = getattr(guarded, 'registered_texture', None)
    bounded_ends = separate is not None or registered is not None or optical is not None and (
        optical.paired_texture is not None and (
            optical.paired_texture.regional_chains or optical.paired_texture.projected_chain
            or getattr(optical.paired_texture, 'strip_chains', ()))
        or getattr(optical, 'terminal_texture', None) and optical.terminal_texture.chain)
    if bounded_ends and index in (0, 2 * len(roles.compartments) - 1):
        if separate is not None and (separate.regional is None or not separate.regional.chains):
            return ()
        # An outward binding must also leave too little room for the narrowest
        # complete frame between this edge and the measured stock wall. Never
        # use the unregistered end of the scan as a limit.
        extent = roles.compartments[-1 if increasing else 0].source_normal_extent_px
        far = project_cell_box(envelope, slope, Box(0, 0, guarded.source_shape[1], 1))
        span = (far.maximum + offset_hi - extent.minimum if increasing
                else extent.maximum - far.minimum - offset_lo)
        adjacent = any(f.adjacency_relations for f in variants)
        if registered is not None:
            from .native_registered_contacts import contact_extent, independent_end_relations

            # The first signed departure from the *opposite* wall is
            # independent of the near-end scene patches. A complete photo
            # must still fit across its central one or two sensor columns.
            fronts = guarded.registered_strip.fronts
            if fronts is not None and fronts.evidence is not None:
                transverse = guarded.source_shape[1]
                middle = Box((transverse-1)//2, 0, transverse//2+1, 1)
                bound = project_cell_box(envelope, slope, middle)
                other = contact_extent(fronts.contacts[2 if increasing else 1], transverse)
                adjacent = any(not independent_end_relations(f, guarded.dividers, increasing) for f in variants)
                span = (bound.maximum+offset_hi-other.minimum if increasing
                        else other.maximum-bound.minimum-offset_lo)
                rays = tuple(r for r in rays if (r.cell.top-.5 > other.maximum+guard if increasing
                             else r.cell.bottom-.5 < other.minimum-guard))
        if adjacent or any(span + guard + 1e-7 >= f.template.frame_width_px.minimum for f in variants):
            return ()
    selected = {}
    if separate is not None and separate.links:
        # A connected start strip cannot disprove an outer end. Conversely the
        # two-cell continuation is only licensed for the full minimum-width test.
        adjacent = any(v.adjacency_relations for v in variants)
        reject = {r for link in separate.links for r in link.probes if increasing == link.high or adjacent}
        reject.update(link.continuation.ray for link in separate.links if link.continuation is not None
                      and (increasing != link.high or index not in (0, 2*len(roles.compartments)-1)))
        rays = tuple(r for r in rays if r not in reject)
    for scene in rays:
        if scene.region in selected or not scene.separate_from_stock:
            continue
        projected = project_cell_box(envelope, slope, scene.cell)
        projected = FiniteInterval(projected.minimum + offset_lo, projected.maximum + offset_hi)
        if _side_excludes_scene(increasing, scene, projected, guard):
            selected[scene.region] = GuardedModelSceneWitness(scene, projected)
    if (len(selected) != SPATIAL_SUPPORT_REGION_COUNT
            or len({item.scene.scene_parent_id for item in selected.values()}) != SPATIAL_SUPPORT_REGION_COUNT
            or len({item.scene.trace for item in selected.values()}) != SPATIAL_SUPPORT_REGION_COUNT):
        return ()
    return tuple(selected[i] for i in sorted(selected))


def bound_role_envelope(transverse, index, variants, edge, options):
    """Include every originating trace and every registered model at both reference positions."""
    bounds = _bound_role_terms(transverse, index, variants, edge, options)
    if not bounds:
        return ()
    measured, offset_lo, offset_hi = bounds
    slope = max(math.tan(math.radians(SPEC.maximum_measurable_line_angle_degrees)), measured)
    return _angular_envelope(options, slope), slope, offset_lo, offset_hi


def _bound_role_terms(transverse, index, variants, edge, options):
    options.append((edge.reference_trace_px, edge.full_position_interval_px))
    if edge.position_protection_interval_px is not None:
        options.append((edge.reference_trace_px, edge.position_protection_interval_px))
    positions, slopes = zip(*edge.physical_line_region.vertices, strict=True)
    options.append((edge.reference_trace_px, FiniteInterval(min(positions), max(positions))))
    angle = max(abs(edge.full_direction_interval_degrees.minimum), abs(edge.full_direction_interval_degrees.maximum))
    offset_lo = offset_hi = 0.
    for fit in variants:
        binding = fit.role_bindings[index]
        if binding is None or binding.observation_id != edge.observation_id:
            return ()
        line = binding.line_evidence
        if (line is None or line.observation_id != edge.observation_id
                or line.reference_trace_px != edge.reference_trace_px or line.sequence_connection_constraint is not None
                or line.physical_line_region != edge.physical_line_region):
            return ()
        angle = max(angle, abs(line.fit_direction_interval_degrees.minimum),
                    abs(line.fit_direction_interval_degrees.maximum))
        offset_lo = min(offset_lo, line.physical_position_offset_px.minimum)
        offset_hi = max(offset_hi, line.physical_position_offset_px.maximum)
        options.append((line.reference_trace_px, binding.full_position_interval_px))
        for reference in (edge.reference_trace_px, (transverse - 1) * .5):
            options.append((reference, fit.model_full_role_intervals_px[index]))
    if angle >= 90:
        return ()
    slope = max(math.tan(math.radians(angle)), *map(abs, slopes))
    return slope, offset_lo, offset_hi


def _both_signs_excluded(options, slope, items, increasing, guard):
    """A single edge can tilt either way, but cannot switch sign between cells."""
    for origin, span in options:
        for signed in (-slope, slope):
            count = 0
            for item in items:
                cell = item.scene.cell
                a = signed * (cell.left - .5 - origin)
                b = signed * (cell.right - .5 - origin)
                projected = FiniteInterval(span.minimum + min(0., a, b), span.maximum + max(0., a, b))
                if _side_excludes_scene(increasing, item.scene, projected, guard):
                    count += 1
                    if count == 2:
                        break
            if count < 2:
                return False
    return True


def registered_joint_witnesses(divider, index, variants, edge, guard):
    """Keep the full tilt range for each origin, including every raw transition."""
    if getattr(divider, 'registered_texture', None) is None or not variants:
        return ()
    strip = divider.registered_strip
    roles = divider.bound_scene_roles
    count = len(roles.compartments)
    if (not 2 <= index < 2*count-2 or roles.direction != 1 or strip.fronts is None
            or strip.fronts.evidence is None or strip.rim is None or strip.rim.measured_height_px is None
            or edge.measurement_basis != BoundaryEdgeMeasurementBasis.DIRECT_TRACE
            or edge.full_direction_interval_degrees is None or edge.sequence_connection_constraint is not None
            or edge.physical_line_region is None or not edge.transition_ids
            or len(set(edge.transition_ids)) != len(edge.transition_ids)
            or any(v.adjacency_relations or v.template.direction != 1 or v.template.count != count
                   or v.role_bindings[index] is None or v.role_bindings[index].use != SequenceBindingUse.PHASE_ANCHOR
                   for v in variants)):
        return ()
    raw = roles.positions_by_transition
    if any(t not in raw for t in edge.transition_ids):
        return ()
    options = [raw[t] for t in edge.transition_ids]
    if {x for x, _ in options} != set(edge.trace_coordinates_px):
        return ()
    terms = _bound_role_terms(divider.source_shape[1], index, variants, edge, options)
    if not terms or terms[1:] != (0., 0.):
        return ()
    measured = terms[0]
    slope = max(math.tan(math.radians(SPEC.maximum_measurable_line_angle_degrees)), measured)
    options = tuple((x, FiniteInterval(p.minimum-.5, p.maximum+.5)) for x, p in options)
    envelope = _angular_envelope(options, measured)
    increasing = bool(index % 2)
    selected = [[] for _ in range(SPATIAL_SUPPORT_REGION_COUNT)]
    for scene in roles.scene_rays_by_ordinal.get(index//2 + 1, ()):
        if not scene.separate_from_stock:
            continue
        projected = project_cell_box(envelope, measured, scene.cell)
        if not _side_excludes_scene(increasing, scene, projected, guard):
            continue
        group = selected[scene.region]
        group.append(GuardedModelSceneWitness(scene, projected))
        group.sort(key=lambda w: -w.scene.cell.top if increasing else w.scene.cell.bottom)
        del group[2:]
    if any(len(group) != 2 for group in selected):
        return ()
    first, second = zip(*selected, strict=True)
    items = first + second
    if not _disjoint_columns(items) or not _both_signs_excluded(options, slope, items, increasing, guard):
        return ()
    return first, second


def _registered_direct_parent(edge, baseline):
    """Only a support tag may differ. Do not remove a wider envelope or an added role."""
    original = None
    for candidate in baseline:
        if candidate.observation_id == edge.observation_id:
            if original is not None:
                return None
            original = candidate
    if (original is None or original.measurement_basis != BoundaryEdgeMeasurementBasis.DIRECT_TRACE
            or original.aggregate_support_id is not None or original.added_regional_tone_role is not None
            or original.native_broad_supports):
        return None
    untagged = replace(edge, measurement_basis=BoundaryEdgeMeasurementBasis.DIRECT_TRACE,
                       aggregate_support_id=None)
    return original if untagged == original else None


def refute_guarded_bound_roles(guarded, variants, edges, *, transition_guard_px, work_limit, baseline=()):
    roles = measured_partition_roles(guarded)
    if not variants or not roles.original_scene_rays:
        return None, 0
    spent = 4 * len(variants)
    if spent > work_limit:
        return None, 0
    count = len(guarded.partition.compartments)
    if any(fit.template.direction != roles.direction or fit.template.count != count for fit in variants):
        return None, spent
    if getattr(roles, 'reserved_prefix', False):
        if spent+len(variants)*count > work_limit:
            return None, spent
        spent += len(variants)*count
        if not roles.permits_prefix_order(variants):
            return None, spent
    for index, binding in enumerate(variants[0].role_bindings):
        if spent + 8 > work_limit:
            break
        spent += 8
        if binding is None:
            continue
        ordinal = index // 2 + 1 if roles.direction > 0 else count - index // 2
        edge = edges.get(binding.observation_id)
        frontier = roles.scene_ray_frontiers.get(ordinal)
        if (frontier is None or edge is None
                or edge.full_direction_interval_degrees is None or edge.sequence_connection_constraint is not None
                or edge.physical_line_region is None):
            continue
        tagged = edge.measurement_basis == BoundaryEdgeMeasurementBasis.DIRECT_WITH_AGGREGATE
        broad = edge.measurement_basis == BoundaryEdgeMeasurementBasis.BROAD_MATERIAL_TRACE
        if tagged:
            if (not baseline or edge.aggregate_support_id is None or edge.added_regional_tone_role is not None
                    or edge.native_broad_supports):
                continue
        elif broad:
            optical = getattr(guarded, 'connected_optical', None)
            if getattr(optical, 'terminal_texture', None) is None or index not in (1, 2*count-2):
                continue
        elif edge.measurement_basis != BoundaryEdgeMeasurementBasis.DIRECT_TRACE:
            continue
        increasing = bool(index % 2) == (roles.direction > 0)
        base = edge.full_position_interval_px
        if (base.maximum + transition_guard_px >= frontier[1] - .5 if increasing
                else base.minimum - transition_guard_px <= frontier[0] - .5):
            continue
        rays = roles.scene_rays_by_ordinal[ordinal]
        cost = 32 * (len(rays) + len(edge.transition_ids) + len(edge.trace_coordinates_px)
                     + (1 + len(variants)) * (12 + len(edge.physical_line_region.vertices)))
        if getattr(guarded, 'registered_texture', None) is not None and index in (0, 2*count-1):
            contacts = guarded.registered_strip.fronts
            if contacts is not None and contacts.evidence is not None:
                cost += 256*(len(rays)+sum(len(t.region.vertices)+len(t.sites) for t in contacts.contacts)
                             + len(variants)*sum(1+len(w.original_face_pairs) for w in guarded.dividers))
        if tagged:
            cost += 4 * len(baseline) + 128 + 16 * (len(edge.transition_ids) + len(edge.trace_coordinates_px)
                                                   + len(edge.physical_line_region.vertices))
        if broad:
            cost += 128 * (len(optical.terminal_texture.material_lines) + len(edge.transition_ids)
                           + count*len(variants) + len(edge.physical_line_region.vertices))
        if cost > work_limit - spent:
            break
        spent += cost
        if tagged:
            edge = _registered_direct_parent(edge, baseline)
            if edge is None:
                continue
        witnesses = guarded_bound_role_witnesses(guarded, index, variants, edge, rays, transition_guard_px)
        if witnesses:
            return GuardedBoundRoleRefutation(index, roles.direction, transition_guard_px,
                edge.observation_id, edge.transition_ids, len(variants), witnesses), spent
        if getattr(guarded, 'registered_texture', None) is not None and 2 <= index < 2*count-2:
            extra = 256*len(rays) + 1024*(len(edge.transition_ids) + 4*len(variants)
                                        + len(edge.physical_line_region.vertices) + 8)
            if extra > work_limit-spent:
                break
            spent += extra
            joint = registered_joint_witnesses(guarded, index, variants, edge, transition_guard_px)
            if joint:
                return GuardedBoundRoleRefutation(index, roles.direction, transition_guard_px,
                    edge.observation_id, edge.transition_ids, len(variants), *joint), spent
    return None, spent


def refute_authorized_guarded_model_roles(guarded, variants, edges, *, transition_guard_px, work_limit):
    """Check whole unbound slots across every saved variant of one member."""
    if (guarded is None or guarded.width_evidence is None or not guarded.original_scene_rays or not variants
            or any(fit.template.direction != guarded.direction
                   or fit.template.count != len(guarded.partition.compartments) for fit in variants)):
        return None, 0
    count = len(variants[0].role_bindings)
    preliminary = 4 * count * (1 + len(variants)) + 4 * len(guarded.original_scene_rays)
    if preliminary > work_limit:
        return None, 0
    spent = preliminary
    unbound = tuple(index for index in range(0, count, 2)
                    if all(fit.role_bindings[index] is None and fit.role_bindings[index+1] is None for fit in variants))
    if not unbound:
        return None, spent
    anchors = tuple(tuple((index, binding, edges.get(binding.observation_id))
                          for index, binding in enumerate(fit.role_bindings) if binding is not None)
                    for fit in variants)
    if any(not group or not any(binding.use == SequenceBindingUse.PHASE_ANCHOR for _, binding, _ in group)
           or any(edge is None for _, _, edge in group) for group in anchors):
        return None, spent
    width_values = (*(row.width_px for row in guarded.width_evidence.pairs),
                    *(fit.template.frame_width_px for fit in variants),
                    *(fit.pitch_fit.frame_width_px for fit in variants))
    width = FiniteInterval(min(row.minimum for row in width_values), max(row.maximum for row in width_values))
    ordinal_roles = guarded.ordinal_roles
    original = ordinal_roles.positions_by_transition
    variant_references = tuple(tuple(dict.fromkeys(((guarded.source_shape[1] - 1) * .5,
        *(edge.reference_trace_px for _, _, edge in group)))) for group in anchors)
    anchor_ids = tuple(sorted({binding.observation_id for group in anchors for _, binding, _ in group}, key=str))
    anchor_positions_bound = sum(16 + len(edge.transition_ids)
        + (0 if binding.line_evidence is None or binding.line_evidence.effective_physical_line_region is None else
           len(binding.line_evidence.effective_physical_line_region.vertices))
        for group in anchors for _, binding, edge in group)
    slope = math.tan(math.radians(SPEC.maximum_measurable_line_angle_degrees))
    prepare_work = 16 * anchor_positions_bound
    if spent + prepare_work > work_limit:
        return None, spent
    spent += prepare_work
    prepared = tuple(tuple(_anchor_positions(edge, binding, original) for _, binding, edge in group)
                     for group in anchors)
    if any(item is None for group in prepared for item in group):
        return None, spent
    slope = max(slope, *(item[1] for group in prepared for item in group))
    for start in unbound:
        ordinal = start // 2 + 1
        if guarded.direction < 0:
            ordinal = count // 2 + 1 - ordinal
        rays = ordinal_roles.scene_rays_by_ordinal.get(ordinal, ())
        if not rays:
            continue
        for role_index in (start, start + 1):
            screening = 16 * (sum(map(len, variant_references)) + len(rays))
            if spent + screening > work_limit:
                return None, spent
            spent += screening
            increasing = bool(role_index % 2) == (guarded.direction > 0)
            options = [(reference, fit.model_full_role_intervals_px[role_index])
                       for fit, references in zip(variants, variant_references, strict=True) for reference in references]
            model = _angular_envelope(options, slope)
            possible = tuple(scene for scene in rays if scene.separate_from_stock and _side_excludes_scene(
                increasing, scene, project_cell_box(model, slope, scene.cell), transition_guard_px))
            if len({scene.region for scene in possible}) != SPATIAL_SUPPORT_REGION_COUNT:
                continue
            projection = 16 * (anchor_positions_bound + len(possible) + count * sum(map(len, anchors)))
            if spent + projection > work_limit:
                return None, spent
            spent += projection
            for fit, group, positions in zip(variants, anchors, prepared, strict=True):
                for (index, _, _), (locations, _) in zip(group, positions, strict=True):
                    offset = _role_transfer(fit, index, role_index, width)
                    options.extend((reference, FiniteInterval(location.minimum + offset.minimum,
                        location.maximum + offset.maximum)) for reference, location in locations)
            envelope = _angular_envelope(options, slope)
            selected = {}
            for scene in possible:
                overbound = project_cell_box(envelope, slope, scene.cell)
                if scene.region not in selected and _side_excludes_scene(increasing, scene, overbound, transition_guard_px):
                    selected[scene.region] = GuardedModelSceneWitness(scene, overbound)
                    if len(selected) == SPATIAL_SUPPORT_REGION_COUNT:
                        return GuardedUnboundRoleRefutation(role_index, guarded.direction, transition_guard_px,
                            anchor_ids, len(variants), tuple(selected[region] for region in sorted(selected))), spent
    return None, spent
