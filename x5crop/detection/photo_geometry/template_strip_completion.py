"""Verify an interior frame between two independently registered stock walls."""

from ...domain import FiniteInterval
from .native_material_compartments import refute_material_compartment_role
from .native_ordinal_role_evidence import ordinal_role_check_work
from .observation_types import BoundaryEdgeMeasurementBasis
from .template_direct_role_authority import DirectRoleAuthorityBasis
from .template_model import SeparatorRelation, SequenceBindingUse, template_role_refinement_radius_px
from .template_phase_observations import local_role_binding
from .template_phase_projection import attach_compartment_local_roles, candidate_projection_work_bound


def _locked_anchor(bindings, edge, role, intrinsic):
    """An explicit three-region phase anchor cannot leave via the unavailable-role projection."""
    first = bindings[0]
    if (first is None or first.use != SequenceBindingUse.PHASE_ANCHOR or edge is None
            or first.observation_id != edge.observation_id
            or edge.measurement_basis != BoundaryEdgeMeasurementBasis.DIRECT_TRACE
            or DirectRoleAuthorityBasis.SOURCE_WIDE_EDGE not in intrinsic.get(edge.observation_id, ())
            or role not in edge.qualified_anchor_roles or edge.sequence_connection_constraint is not None
            or edge.physical_line_region is None or edge.full_direction_interval_degrees is None):
        return False
    line = first.line_evidence
    return (line is not None and line.physical_position_offset_px == FiniteInterval.exact(0.)
            and line.sequence_connection_constraint is None
            and line.observation_id == edge.observation_id and line.reference_trace_px == edge.reference_trace_px
            and line.physical_line_region == edge.physical_line_region
            and line.fit_direction_interval_degrees == edge.fit_direction_interval_degrees
            and line.fit_position_interval_px == first.fit_position_interval_px == edge.fit_position_interval_px
            and first.full_position_interval_px == edge.effective_full_position_interval_px
            and first.canonical_position_px == edge.canonical_position_px
            and all(other == first for other in bindings[1:]))


def fixed_strip_conflict(original, projected, roles, edges, intrinsic, guard, limit):
    """Test only unmodified raw anchors before any conditional local fit is constructed."""
    fits = (original,) if projected is None else (original, projected)
    plan = 64+16*len(original.role_bindings)
    if plan > limit:
        return (), 0
    if (roles.allow_scene_role_refutation or roles.reserved_prefix or roles.single_scene_contact is not None
            or guard is None or guard <= 0
            or original.template.count != len(roles.compartments)
            or original.template.direction != roles.direction
            or any(f.template != original.template for f in fits)):
        return (), plan
    spent = plan
    for index, binding in enumerate(original.role_bindings):
        if binding is None or binding.use != SequenceBindingUse.PHASE_ANCHOR:
            continue
        edge = edges.get(binding.observation_id)
        if edge is None or edge.physical_line_region is None:
            continue
        part = roles.compartments[index//2 if roles.direction == 1 else -1-index//2]
        if part.source_normal_extent_px.contains(edge.canonical_position_px):
            continue
        charge = 32+8*(len(edge.physical_line_region.vertices)+len(edge.transition_ids))
        if spent+charge > limit:
            break
        spent += charge
        bindings = tuple(f.role_bindings[index] for f in fits)
        if not _locked_anchor(bindings, edge, original.template.roles[index].role, intrinsic):
            continue
        traces = roles.raw_positions_for(edge)
        if not traces:
            continue
        cost = 12*(2+len(bindings))*len(traces)
        if spent+cost > limit:
            break
        spent += cost
        conflict = refute_material_compartment_role(roles.compartments, roles.direction, index, edge, traces,
            bindings, native_transition_guard_px=guard)
        if conflict is not None:
            return (conflict,), spent
    return (), spent


def strip_plan_cost(fit, divider, bands):
    return 1024 + 64*(len(fit.role_bindings)+len(bands)+len(divider.partition.unassigned))


def strip_recovery_cost(fit, edge_count, band_count, registered, traces):
    refit = candidate_projection_work_bound(fit, edge_count, band_count)
    return refit + 2*registered + 16*(edge_count+2*band_count) + ordinal_role_check_work(3, traces), refit


def strip_recovery_plan(fit, divider, bands, retired, *, nested_end=None, first_end=None):
    """Require both ordered pairs, including the faces already bound to each neighbour."""
    if (len(retired) > 1 or fit.template.direction != 1 or divider.signed_strip_order is None
            or divider.roles.direction != 1 or fit.frame_width_inference is not None):
        return None
    strip = divider.connected_optical.paired_strip
    keys = strip.band_ids
    roles = fit.role_bindings
    if len(keys)+1 != fit.template.count:
        return None
    prefix = ()
    if first_end is not None:
        # The retired face supplies no replacement. Require the original
        # pair's START in the very next slot and keep any existing END.
        band = next((b for b in bands if b.observation_id == first_end.band_id), None)
        if (len(keys) < 4 or band is None or first_end.band_id != keys[0]
                or retired != {(1, first_end.observation_id)} or first_end.observation_id in fit.bound_observation_ids
                or first_end.observation_id == band.left_edge_observation_id or band.gap_interval_px.minimum <= 0
                or roles[0] is None or roles[2] is None or roles[2].observation_id != band.right_edge_observation_id
                or roles[1] is not None and roles[1].observation_id != band.left_edge_observation_id):
            return None
        if roles[1] is None:
            prefix = ((1, band.left_edge_observation_id),)
        retired = ()
    if retired:
        index, wrong = next(iter(retired))
        # The other face of this same wall must already occupy the
        # rejected role. Never replace any retained binding.
        if (fit.calibrated_nominal_grid_fit_state is None or not 0 < index < len(roles)-1
                or roles[index] is None or wrong in fit.bound_observation_ids):
            return None
        other = index+1 if index % 2 else index-1
        first = other - other % 2
        if roles[first:first+2] != (None, None):
            return None
    else:
        # Exactly one incomplete photo. The two opposing edges must
        # already be independently present before this local pass.
        slots = {i//2 for i, b in enumerate(roles) if b is None and not (prefix and i == 1)}
        if len(slots) != 1:
            return None
        first = 2*next(iter(slots))
    if not 4 <= first <= len(roles)-6:
        return None
    slot = first//2
    if any(not cell.intersected_ordinals or any(slot <= i <= slot+2 for i in cell.intersected_ordinals)
           for cell in divider.partition.unassigned):
        return None
    by_id = {b.observation_id: b for b in bands}
    if len(by_id) != len(bands) or any(k not in by_id for k in keys):
        return None
    previous, left, right, following = (by_id[k] for k in keys[slot-2:slot+2])
    outer = ((first-2, previous.right_edge_observation_id), (first+3, following.left_edge_observation_id))
    if any(roles[i] is None or roles[i].observation_id != k for i, k in outer):
        return None
    ids = (left.left_edge_observation_id, left.right_edge_observation_id,
           right.left_edge_observation_id, right.right_edge_observation_id)
    if nested_end is not None:
        if (retired or nested_end.ordinal != slot or left.observation_id != nested_end.band_id
                or ids[:2] != (nested_end.measured_end, nested_end.next_start)
                or roles[first-1] is None or roles[first:first+2] != (None, None)):
            return None
        ids = (nested_end.bound_end, *ids[1:])
    if (len(set(ids)) != 4 or retired and ids[other-first+1] != wrong
            or any(roles[i] is not None and roles[i].observation_id != key for i, key in enumerate(ids, first-1))
            or any(b.gap_interval_px.minimum <= 0 for b in (left, right))):
        return None
    wanted = tuple((i, k) for i, k in enumerate(ids, first-1) if roles[i] is None)
    if (retired and len(wanted) != 3 or any(k in fit.bound_observation_ids for _, k in wanted)):
        return None
    if first_end is not None and (slot <= 2 or len(wanted) != 2 or prefix and (
            prefix[0][1] in fit.bound_observation_ids or prefix[0][1] in ids)):
        return None
    return (left.observation_id, right.observation_id), prefix+wanted


def recover_strip_faces(fit, wanted, inputs, preparation, partition, guard):
    """Consume the same raw facts, envelopes and source vetoes as ordinary local refinement."""
    facts, _, _ = preparation.local_facts_for(fit, inputs.observations, inputs.separator_bands)
    by_id = {item.observation_id: item for item in facts}
    edges, _ = preparation.local_registered_edges()
    bindings = list(fit.role_bindings)
    corridor = template_role_refinement_radius_px(fit.pitch_fit.canonical_pitch_px)
    for role, key in wanted:
        edge, fact = edges.get(key), by_id.get(key)
        if (edge is None or fact is None or fact.line_evidence is None
                or edge.polarity != (-1 if role % 2 else 1)
                or edge.physical_line_region is None or edge.physical_line_region != fact.line_evidence.physical_line_region
                or abs(fact.coordinate_px-fit.model_role_positions_px[role]) > corridor):
            return None
        binding = local_role_binding(fact)
        if partition.contradicts_local_binding(fit.template, role, edge, binding, guard):
            return None
        bindings[role] = binding
    # Both neighbours and the recovered frame must be possible with the
    # original physical format. No favourable subset of observed sides.
    first = wanted[len(wanted)//2][0]//2 - 1
    width = fit.template.frame_width_px
    extra = (0, 2) if wanted[0][0] == 1 else ()
    for i in (*extra, *range(2*first, 2*first+6, 2)):
        a, b = bindings[i:i+2]
        if (a is None or b is None or a.binding_support_id == b.binding_support_id
                or a.observation_id not in edges or b.observation_id not in edges):
            return None
        x, y = (edges[v.observation_id].effective_full_position_interval_px for v in (a, b))
        if y.maximum-x.minimum < width.minimum or y.minimum-x.maximum > width.maximum:
            return None
    completed, recovered = attach_compartment_local_roles(fit, bindings, wanted)
    return completed if recovered == wanted else None


def measured_strip_faces(keys, roles, relations, *, first_band_id=None):
    """Require both newly measured relations and the actual recovered identities."""
    measured = {r.separator_band_observation_id: r for r in relations
                if isinstance(r, SeparatorRelation) and r.is_measured and r.signed_gap_interval_px.minimum > 0}
    if not all(key in measured for key in keys):
        return False
    left, right = (measured[key] for key in keys)
    if first_band_id is not None:
        initial = measured.get(first_band_id)
        if initial is None or initial.relation_ordinal != 1 or left.relation_ordinal <= 2:
            return False
        if roles and roles[0][0] == 1:
            if roles[0][1] != initial.end_edge_observation_id:
                return False
            roles = roles[1:]
    if left.relation_ordinal+1 != right.relation_ordinal:
        return False
    ids = (left.end_edge_observation_id, left.next_start_edge_observation_id,
           right.end_edge_observation_id, right.next_start_edge_observation_id)
    items = tuple(enumerate(ids, 2*left.relation_ordinal-1))
    return tuple(roles) in (items[:3], items[1:], items[1:3], items[1:2], items[2:3])
