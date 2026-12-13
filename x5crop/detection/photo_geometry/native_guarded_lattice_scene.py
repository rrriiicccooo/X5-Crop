"""Refute an unbound model side with independent original scene rays."""

from dataclasses import dataclass
import math

from ...domain import FiniteInterval, ObservationId
from .model import PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC, SPATIAL_SUPPORT_REGION_COUNT
from .native_guarded_scene_rays import GuardedSceneRay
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


def _anchor_positions(edge, binding, raw):
    boxes = [(edge.reference_trace_px, edge.full_position_interval_px),
             (edge.reference_trace_px, edge.effective_full_position_interval_px),
             (edge.reference_trace_px, binding.full_position_interval_px)]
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
        boxes.append((line.reference_trace_px, FiniteInterval(
            binding.full_position_interval_px.minimum + min(0., offset.minimum),
            binding.full_position_interval_px.maximum + max(0., offset.maximum))))
        region = line.effective_physical_line_region
        if region is not None:
            positions, slopes = zip(*region.vertices, strict=True)
            maximum_slope = max(maximum_slope, *map(abs, slopes))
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


def _projected_cell(envelope, slope, scene):
    left, right = slope * (scene.cell.left - .5), slope * (scene.cell.right - .5)
    low_minus, low_plus, high_minus, high_plus = envelope
    return FiniteInterval(min(low_minus + left, low_plus - right),
                          max(high_minus + right, high_plus - left))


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
                increasing, scene, _projected_cell(model, slope, scene), transition_guard_px))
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
                overbound = _projected_cell(envelope, slope, scene)
                if scene.region not in selected and _side_excludes_scene(increasing, scene, overbound, transition_guard_px):
                    selected[scene.region] = GuardedModelSceneWitness(scene, overbound)
                    if len(selected) == SPATIAL_SUPPORT_REGION_COUNT:
                        return GuardedUnboundRoleRefutation(role_index, guarded.direction, transition_guard_px,
                            anchor_ids, len(variants), tuple(selected[region] for region in sorted(selected))), spent
    return None, spent
